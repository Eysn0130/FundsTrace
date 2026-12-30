// Externally spaced, known pilot colours only. No training on user data.
const FEATURES: usize = 21;
type Means = [[i32; 3]; TILES];
type Coeff = [[i32; FEATURES]; 3];
static mut DIAG: u32 = 0;
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_diagnostics")]
pub fn diagnostics() -> u32 {
    unsafe { DIAG }
}
#[inline(always)]
fn tile(k: usize) -> usize {
    k / N / 20 * TILES_X + k % N / 20
}
unsafe fn means() -> Means {
    let mut means = [[0; 3]; TILES];
    let mut count = TCOUNTS[BAND];
    #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
    {
        for i in 0..SPAN {
            let k = MAP[i] as usize;
            let t = LOCAL[BAND][i] as usize;
            for j in 0..3 {
                means[t][j] += SAMPLES[k][j] as i32
            }
        }
    }
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        if !SATURATED {
            // Charge only actual mapping positions. A lane sums at most 20*3*255=15300, fitting i16.
            // The signed clipped-edge sampler takes the original i32 path.
            for ty in (BAND * (M / 3)) / 20..=((BAND + 1) * (M / 3) - 1) / 20 {
                for tx in 0..TILES_X {
                    let mut sum = [i16x8_splat(0); 3];
                    let xmin = tx * 20;
                    for y in
                        (ty * 20).max(BAND * (M / 3))..((ty + 1) * 20).min((BAND + 1) * (M / 3))
                    {
                        let at = y * N + xmin;
                        let active = (N - xmin).min(20);
                        let mask = |off: usize| {
                            let len = active.saturating_sub(off);
                            if len == 0 {
                                return i16x8_splat(0);
                            }
                            let whole = i16x8_load_extend_i8x8(SUPPORT.as_ptr().add(at + off));
                            if len >= 8 {
                                whole
                            } else {
                                v128_and(whole, i64x2(-1, 0))
                            }
                        };
                        let m0 = mask(0);
                        let m1 = mask(8);
                        let m2 = mask(16);
                        for c in 0..3 {
                            let p = PIX[c].as_ptr().add(at + PAD);
                            let a = v128_and(m0, v128_load(p.cast()));
                            let b = v128_and(m1, v128_load(p.add(8).cast()));
                            let d = v128_and(m2, v128_load(p.add(16).cast()));
                            sum[c] = i16x8_add(sum[c], i16x8_add(a, i16x8_add(b, d)));
                        }
                    }
                    for c in 0..3 {
                        let p = i32x4_extadd_pairwise_i16x8(sum[c]);
                        means[ty * TILES_X + tx][c] = i32x4_extract_lane::<0>(p)
                            + i32x4_extract_lane::<1>(p)
                            + i32x4_extract_lane::<2>(p)
                            + i32x4_extract_lane::<3>(p);
                    }
                }
            }
        } else {
            let mut sums = [i32x4_splat(0); TILES];
            for i in 0..SPAN {
                let k = MAP[i] as usize;
                let t = LOCAL[BAND][i] as usize;
                let value = if k + 1 < SAMPLES.len() {
                    i32x4_load_extend_i16x4(SAMPLES.as_ptr().add(k).cast())
                } else {
                    i32x4(
                        SAMPLES[k][0] as i32,
                        SAMPLES[k][1] as i32,
                        SAMPLES[k][2] as i32,
                        0,
                    )
                };
                sums[t] = i32x4_add(sums[t], value);
            }
            for t in 0..TILES {
                means[t] = [
                    i32x4_extract_lane::<0>(sums[t]),
                    i32x4_extract_lane::<1>(sums[t]),
                    i32x4_extract_lane::<2>(sums[t]),
                ];
            }
        }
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
        // Estimate the diagonal and two-cell blur separately. A single
        // nearest-neighbour kernel also amplifies luminance on 4:2:0
        // previews. Learn the two wider responses from this row's pilots.
        let nw = SAMPLES[k - N - 1];
        let ne = SAMPLES[k - N + 1];
        let sw = SAMPLES[k + N - 1];
        let se = SAMPLES[k + N + 1];
        let mut diag = [0i16; 3];
        for j in 0..3 {
            diag[j] = c[j] - ((nw[j] + ne[j] + sw[j] + se[j] + 2) >> 2);
        }
        let yd = yuv(diag);
        out[15] = yd;
        out[16] = diag[0] as i32 - yd;
        out[17] = diag[2] as i32 - yd;
        if k >= 2 * N && k < N * M - 2 * N && k % N > 1 && k % N < N - 2 {
            let mut far = [0i16; 3];
            for j in 0..3 {
                far[j] = c[j]
                    - ((SAMPLES[k - 2][j]
                        + SAMPLES[k + 2][j]
                        + SAMPLES[k - 2 * N][j]
                        + SAMPLES[k + 2 * N][j]
                        + 2)
                        >> 2);
            }
            let yf = yuv(far);
            out[18] = yf;
            out[19] = far[0] as i32 - yf;
            out[20] = far[2] as i32 - yf;
        }
    }
    out
}
// A channel with all corrected RS words can act as a guide for the
// remaining lanes. Training uses only known pilot colours.
#[inline(always)]
fn guide(x: &mut [i32; FEATURES], mask: u32, colour: u8, base: [i32; 3]) {
    for p in 0..3 {
        if mask & (1 << p) != 0 {
            x[12 + p] = (if colour & PLANE[p] != 0 { 96 } else { -96 }) - base[p]
        }
    }
}
#[cfg(any(target_feature = "simd128", ft_full_scalar))]
struct PilotFit {
    active: bool,
    ready: bool,
    rows: [[f32; 24]; PILOTS],
    gram: [[f32; 24]; FEATURES],
}
#[cfg(any(target_feature = "simd128", ft_full_scalar))]
impl PilotFit {
    const fn empty() -> Self {
        Self {
            active: false,
            ready: false,
            rows: [[0.; 24]; PILOTS],
            gram: [[0.; 24]; FEATURES],
        }
    }
    // For one untouched band only the three guide columns 12..15 change.
    // Luma, spatial features, pilot labels and their products stay fixed.
    // Re-evaluate their dot products in original observation order and
    // restore the lower triangle used by the ordinary elimination.
    unsafe fn guided(&self, mask: u32, base: &Means) -> [[f32; 24]; FEATURES] {
        let mut block = [[f32x4_splat(0.); 6]; 3];
        for p in 0..PILOTS {
            let mut row = self.rows[p];
            let i = BITS + p;
            let m = base[LOCAL[BAND][i] as usize];
            for c in 0..3 {
                row[12 + c] = if mask >> c & 1 == 0 {
                    0.
                } else {
                    ((if MASK[i] & PLANE[c] != 0 { 96 } else { -96 }) - m[c]) as f32
                };
            }
            let values = core::mem::transmute::<[f32; 24], [v128; 6]>(row);
            for c in 0..3 {
                if mask >> c & 1 != 0 {
                    let k = f32x4_splat(row[12 + c]);
                    for j in 0..6 {
                        block[c][j] = f32x4_add(block[c][j], f32x4_mul(k, values[j]));
                    }
                }
            }
        }
        let guides = core::mem::transmute::<[[v128; 6]; 3], [[f32; 24]; 3]>(block);
        let mut out = self.gram;
        for c in 0..3 {
            out[12 + c] = guides[c];
            for j in 15..FEATURES {
                out[j][12 + c] = guides[c][j]
            }
        }
        out
    }
}
#[cfg(any(target_feature = "simd128", ft_full_scalar))]
static mut PILOT_FIT: PilotFit = PilotFit::empty();
unsafe fn estimate(avg: &Means, mask: u32, base: &Means) -> Coeff {
    const F: usize = FEATURES;
    #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
    let mut matrix = {
        let mut matrix = [[0f32; F + 3]; F];
        for col in 0..PILOTS / 8 {
            for bit in 0..8 {
                let i = BITS + col * 8 + bit;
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
        matrix
    };
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    let mut matrix = if PILOT_FIT.active && PILOT_FIT.ready {
        PILOT_FIT.guided(mask, base)
    } else {
        // The same 384 observations and summation order as the scalar
        // solver. SIMD works along columns, never across observations.
        let empty = f32x4_splat(0.);
        let mut gram = [[empty; 6]; F];
        for i in BITS..SPAN {
            let k = MAP[i] as usize;
            let mut x = features(k, avg);
            guide(&mut x, mask, MASK[i], base[tile(k)]);
            let mut row = [0f32; 24];
            for j in 0..F {
                row[j] = x[j] as f32;
            }
            for p in 0..3 {
                row[F + p] = if MASK[i] & PLANE[p] != 0 { 128. } else { -128. };
            }
            if PILOT_FIT.active {
                PILOT_FIT.rows[i - BITS] = row;
            }
            let values = core::mem::transmute::<[f32; 24], [v128; 6]>(row);
            macro_rules! accumulate{
         ($r:expr,$($c:expr),+) => {{
            let v=f32x4_splat(row[$r]);
            $(gram[$r][$c]=f32x4_add(gram[$r][$c], f32x4_mul(v,values[$c]));)+
         }};
        }
            macro_rules! four {
         ($r:expr,$($c:expr),+) => {{
           accumulate!($r,$($c),+);accumulate!($r+1,$($c),+);
           accumulate!($r+2,$($c),+);accumulate!($r+3,$($c),+);
         }};
        }
            four!(0, 0, 5);
            four!(4, 0, 1, 5);
            four!(8, 0, 1, 2, 5);
            four!(12, 0, 1, 2, 3, 5);
            four!(16, 0, 1, 2, 3, 4, 5);
            accumulate!(20, 0, 1, 2, 3, 4, 5);
        }
        let out = core::mem::transmute::<[[v128; 6]; F], [[f32; 24]; F]>(gram);
        if PILOT_FIT.active {
            PILOT_FIT.gram = out;
            PILOT_FIT.ready = true;
        }
        out
    };
    for r in 0..F {
        for j in 0..r {
            matrix[j][r] = matrix[r][j]
        }
    }
    // With 384 pilots, a high diagonal loading suppressed real chroma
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
    let mut count = BCOUNTS[BAND];
    if mask != 0 {
        #[cfg(any(target_feature = "simd128", ft_full_scalar))]
        expand_guides(mask, &mut base);
        #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
        for byte in 0..LANES {
            let index = (byte % ROWS) * LENGTH + byte / ROWS;
            let g = [WORK[0][index], WORK[1][index], WORK[2][index]];
            for bit in 0..8 {
                let i = byte * 8 + bit;
                let t = LOCAL[BAND][i] as usize;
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
    let w = estimate(avg, mask, &base);
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    if mask == 0 && ELIGIBLE {
        FIT = Some(w);
    }
    apply_coeff(mask, avg, &base, w);
}
#[inline(always)]
unsafe fn apply_coeff(mask: u32, avg: &Means, base: &Means, weights: Coeff) {
    #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
    {
        for byte in 0..LANES {
            let index = (byte % ROWS) * LENGTH + byte / ROWS;
            let g = [WORK[0][index], WORK[1][index], WORK[2][index]];
            // The systematic pass restores these three corrected rows before
            // trying to assemble a packet. No new evidence can come from them.
            let row = byte % ROWS;
            if FIXED[0][row] && FIXED[1][row] && FIXED[2][row] {
                continue;
            }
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
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        maps(mask, avg, base, weights, 7);
    }
}
