// Payload-independent, protocol-v1 pilot positions. The encoder zero-fills
// 11*191 - (2048+10) = 43 spare bytes per plane. After interleaving and
// whitening these form 344 known colour samples across the frame. No user
// bits, previous images, or guesses about the file format enter the fit.
const FEATURES: usize = 15;
type Means = [[i32; 3]; TILES];
type Coeff = [[i32; FEATURES]; 3];
static mut DIAG: u32 = 0;
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_diagnostics")]
pub fn diagnostics() -> u32 {
    unsafe { DIAG }
}
#[inline(always)]
fn tile(k: usize) -> usize {
    k / N / 20 * TILES_X + k % N / 20
}
unsafe fn means() -> Means {
    let mut means = [[0; 3]; TILES];
    let mut count = [0i32; TILES];
    for &pos in &MAP {
        let k = pos as usize;
        let t = tile(k);
        for j in 0..3 {
            means[t][j] += SAMPLES[k][j] as i32
        }
        count[t] += 1;
    }
    // Blend edge tiles with their neighbours: the last five grid columns
    // can have too few samples to estimate a channel midpoint reliably.
    for t in 0..TILES {
        if count[t] < 100 {
            let neighbor =
                (t / TILES_X).min(TILES_Y - 2) * TILES_X + (t % TILES_X).min(TILES_X - 2);
            for j in 0..3 {
                means[t][j] += means[neighbor][j]
            }
            count[t] += count[neighbor]
        }
    }
    for t in 0..TILES {
        for j in 0..3 {
            means[t][j] /= count[t].max(1)
        }
    }
    means
}
#[inline(always)]
unsafe fn features(k: usize, avg: &Means) -> [i32; FEATURES] {
    let c = SAMPLES[k];
    let m = avg[tile(k)];
    let mut out = [0; FEATURES];
    for j in 0..3 {
        out[j] = c[j] as i32 - m[j]
    }
    if k >= N && k < N * M - N && k % N != 0 && k % N != N - 1 {
        let (a, b, d, e) = (
            SAMPLES[k - 1],
            SAMPLES[k + 1],
            SAMPLES[k - N],
            SAMPLES[k + N],
        );
        let mut diff = [0; 3];
        for j in 0..3 {
            diff[j] = c[j] - ((a[j] + b[j] + d[j] + e[j] + 2) >> 2);
            out[6 + j] = ((b[j] - a[j]) >> 1) as i32;
            out[9 + j] = ((e[j] - d[j]) >> 1) as i32;
        }
        // Separate edge detail in luma from the wider point spread of
        // subsampled chroma. Independent spatial derivatives learn subpixel
        // offsets in each colour without three extra image warps.
        let y = yuv(diff);
        out[3] = y;
        out[4] = diff[0] as i32 - y;
        out[5] = diff[2] as i32 - y;
    }
    out
}
// A lane that has passed both RS and CRC can act as a guide for the
// remaining lanes. Training uses only the known zero-padding colours.
#[inline(always)]
fn guide(x: &mut [i32; FEATURES], mask: u32, colour: u8, base: [i32; 3]) {
    for p in 0..3 {
        if mask & (1 << p) != 0 {
            x[12 + p] = (if colour & PLANE[p] != 0 { 96 } else { -96 }) - base[p]
        }
    }
}
unsafe fn estimate(avg: &Means, mask: u32, base: &Means) -> Coeff {
    const F: usize = FEATURES;
    let mut matrix = [[0f32; F + 3]; F];
    for col in (PART + 10 - (ROWS - 1) * K)..K {
        for bit in 0..8 {
            let i = (col * ROWS + ROWS - 1) * 8 + bit;
            let mut x = features(MAP[i] as usize, avg);
            guide(&mut x, mask, MASK[i], base[tile(MAP[i] as usize)]);
            for r in 0..F {
                let v = x[r] as f32;
                for j in 0..=r {
                    matrix[r][j] += v * x[j] as f32
                }
                for p in 0..3 {
                    matrix[r][F + p] += v * if MASK[i] & PLANE[p] != 0 { 128. } else { -128. }
                }
            }
        }
    }
    for r in 0..F {
        for j in 0..r {
            matrix[j][r] = matrix[r][j]
        }
    }
    // With 344 pilots, a high diagonal loading suppressed real chroma
    // differences of only a few sensor levels. Keep a positive floor to
    // handle grey feeds and a stronger penalty on gradients and guides.
    // The recovered lanes still pass the original RS and CRC gates.
    for r in 0..F {
        matrix[r][r] += if r < 6 { 70. } else { 490. }
    }
    for j in 0..F {
        let scale = 1. / matrix[j][j];
        for k in j..F + 3 {
            matrix[j][k] *= scale
        }
        for r in 0..F {
            if r != j {
                let f = matrix[r][j];
                for k in j..F + 3 {
                    matrix[r][k] -= matrix[j][k] * f
                }
            }
        }
    }
    let mut weights = [[0; F]; 3];
    for p in 0..3 {
        for j in 0..F {
            weights[p][j] = (matrix[j][F + p] * 256.).clamp(-8192., 8192.) as i32;
        }
    }
    weights
}
// One transform per observed guide set. The common masks are constant
// inside the pixel loop so the compiler skips unavailable guides and
// avoids rescoring already validated planes. Other masks remain supported.
unsafe fn unmix(mask: u32, avg: &Means) {
    match mask {
        0 => project(0, avg),
        1 => project(1, avg),
        3 => project(3, avg),
        _ => project(mask, avg),
    }
}
#[inline(always)]
unsafe fn project(mask: u32, avg: &Means) {
    let mut base = [[0i32; 3]; TILES];
    let mut count = [0i32; TILES];
    if mask != 0 {
        for byte in 0..LANES {
            let index = (byte % ROWS) * 255 + byte / ROWS;
            let g = [WORK[0][index], WORK[1][index], WORK[2][index]];
            for bit in 0..8 {
                let i = byte * 8 + bit;
                let t = tile(MAP[i] as usize);
                count[t] += 1;
                for p in 0..3 {
                    if mask & (1 << p) != 0 {
                        let on = (MASK[i] & PLANE[p] != 0) ^ (g[p] & (1 << bit) != 0);
                        base[t][p] += if on { 96 } else { -96 }
                    }
                }
            }
        }
        for t in 0..TILES {
            if count[t] < 100 {
                let neighbor =
                    (t / TILES_X).min(TILES_Y - 2) * TILES_X + (t % TILES_X).min(TILES_X - 2);
                for j in 0..3 {
                    base[t][j] += base[neighbor][j]
                }
                count[t] += count[neighbor];
            }
        }
        for t in 0..TILES {
            for j in 0..3 {
                base[t][j] /= count[t].max(1)
            }
        }
    }
    let weights = estimate(avg, mask, &base);
    for byte in 0..LANES {
        let index = (byte % ROWS) * 255 + byte / ROWS;
        let g = [WORK[0][index], WORK[1][index], WORK[2][index]];
        let mut out = [0u8; 3];
        for bit in 0..8 {
            let i = byte * 8 + bit;
            let k = MAP[i] as usize;
            let mut x = features(k, avg);
            let mut colour = MASK[i];
            for p in 0..3 {
                if mask & (1 << p) != 0 && g[p] & (1 << bit) != 0 {
                    colour ^= PLANE[p]
                }
            }
            guide(&mut x, mask, colour, base[tile(k)]);
            for p in 0..3 {
                if mask & (1 << p) == 0 {
                    let mut z = 0;
                    for j in 0..FEATURES {
                        z += weights[p][j] * x[j]
                    }
                    let set = (z >= 0) ^ (MASK[i] & PLANE[p] != 0);
                    out[p] |= (set as u8) << bit;
                }
            }
        }
        for p in 0..3 {
            if mask & (1 << p) == 0 {
                WORK[p][index] = out[p]
            }
        }
    }
}
