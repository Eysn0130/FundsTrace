use super::*;
// Dot all three predicted channels together. Index lists are compile-time
// constants so there is no inner, interpreted loop in a scalar WASM build.
// The learned coefficients are bounded by 8192. Even a 510-step chroma
// residual at every tap fits the signed 32-bit accumulator.
#[cfg(not(ft_integer_kernel))]
macro_rules! project_three {
    ($w:expr, $x:expr; $($i:literal),+ $(,)?) => {{
        let (mut g, mut r, mut b) = (0i32, 0i32, 0i32);
        $(
            let v = $x[$i];
            g += $w[0][$i] * v;
            r += $w[1][$i] * v;
            b += $w[2][$i] * v;
        )+
        [g,r,b]
    }};
}
#[inline(always)]
#[cfg(not(ft_integer_kernel))]
pub(super) fn decisions([g, r, b]: [i32; 3]) -> u8 {
    ((g >= 0) as u8) * 2 | ((r >= 0) as u8) * 4 | (b >= 0) as u8
}
#[inline(always)]
#[cfg(not(ft_integer_kernel))]
pub(super) fn predict(w: &[i32; FEATURES], x: &[i32; FEATURES]) -> i32 {
    macro_rules! sum { ($($i:literal),+) => { 0 $(+w[$i]*x[$i])* } }
    sum!(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)
}

pub(super) mod sample {
    use super::*;
    // Assign 21 bits per channel. The sum of all non-negative interpolation
    // weights is 4096. The largest rounded lane (255*4096+2048) is < 2^20.
    // No carries are possible between colours, including the highest channel.
    #[inline(always)]
    fn expand(v: u32) -> u64 {
        let p = v as u64;
        (p & 255) | ((p & 0xff00) << 13) | ((p & 0xff0000) << 26)
    }
    #[inline(always)]
    fn mix_pixel(tl: u32, tr: u32, bl: u32, br: u32, a: u64, b: u64) -> [i16; 3] {
        let t = expand(tl) * (64 - a) + expand(tr) * a;
        let btm = expand(bl) * (64 - a) + expand(br) * a;
        let bits = t * (64 - b) + btm * b + ((1 + (1 << 21) + (1 << 42)) << 11);
        [
            ((bits >> 12) & 255) as i16,
            ((bits >> 33) & 255) as i16,
            ((bits >> 54) & 255) as i16,
        ]
    }
    #[inline(always)]
    pub(in super::super) unsafe fn scalar_at(f: Frame, q: Point) -> [i16; 3] {
        let xp = (q[0] * 64.) as i32;
        let yp = (q[1] * 64.) as i32;
        // Includes negative fractional coordinates: preserve the original
        // signed interpolation and the clipped-exposure saturation signal.
        if xp as u32 >= ((f.w - 1) * 64) as u32 || yp as u32 >= ((f.h - 1) * 64) as u32 {
            SATURATED = true;
            return f.sample(q);
        }
        let i = ((yp >> 6) * f.w + (xp >> 6)) as usize;
        // Width and height are bounded at acquire(), and position is strictly
        // interior. The lower-right pixel lies inside the current image.
        let pixels = IMAGE.as_chunks::<4>().0;
        let below = i + f.w as usize;
        mix_pixel(
            u32::from_le_bytes(pixels[i]),
            u32::from_le_bytes(pixels[i + 1]),
            u32::from_le_bytes(pixels[below]),
            u32::from_le_bytes(pixels[below + 1]),
            (xp & 63) as u64,
            (yp & 63) as u64,
        )
    }
    #[inline(always)]
    pub(in super::super) unsafe fn sample_line(f: Frame, m: &Map, y: usize) {
        let start = y * N;
        let row = &mut SAMPLES[start..start + N];
        let [red, green, blue] = &mut PIX;
        let r = &mut red[start + PAD..start + PAD + N];
        let g = &mut green[start + PAD..start + PAD + N];
        let b = &mut blue[start + PAD..start + PAD + N];
        for x in 0..N {
            let p = scalar_at(f, m.point(x as f32, y as f32));
            row[x] = p;
            r[x] = p[0];
            g[x] = p[1];
            b[x] = p[2];
        }
    }
}

pub(super) mod hard {
    use super::*;
    pub(in super::super) unsafe fn direct_raster(avg: &Means) {
        for y in BAND * (M / 3)..(BAND + 1) * (M / 3) {
            let row = &mut FOUND[y * N..(y + 1) * N];
            let from = PAD + y * N;
            let r = &PIX[0][from..from + N];
            let g = &PIX[1][from..from + N];
            let b = &PIX[2][from..from + N];
            for t in 0..TILES_X {
                let a = avg[y / 20 * TILES_X + t];
                for x in (20 * t)..((20 * t + 20).min(N)) {
                    row[x] = ((r[x] as i32 >= a[0]) as u8) * 4
                        | ((g[x] as i32 >= a[1]) as u8) * 2
                        | (b[x] as i32 >= a[2]) as u8;
                }
            }
        }
    }
}

#[cfg(not(ft_integer_kernel))]
pub(super) mod maps {
    use super::*;
    // Cache the current band's feature rows only in the unused tail of the
    // active WASM camera buffer, never in the caller's buffer. The projection
    // owner invalidates it at the beginning and end of every band and on any
    // partial projection. Larger rasters recompute the exact same features.
    const ROW_BYTES: usize = FEATURES * 2;
    const _: () =
        assert!(FULL_JOB <= STENCIL_BASE && STENCIL_BASE + SPAN * ROW_BYTES <= 4 * PIXELS);
    #[inline(always)]
    fn load_row(data: &[u8; ROW_BYTES]) -> [i32; FEATURES] {
        let mut x = [0; FEATURES];
        for (val, b) in x.iter_mut().zip(data.as_chunks::<2>().0) {
            *val = i16::from_le_bytes(*b) as i32;
        }
        x
    }
    #[inline(always)]
    fn save_row(data: &mut [u8; ROW_BYTES], x: &[i32; FEATURES]) {
        for (b, &val) in data.as_chunks_mut::<2>().0.iter_mut().zip(x) {
            *b = (val as i16).to_le_bytes();
        }
    }
    const SZ_EDGE: usize = N * 2;
    const SZ_BUF: usize = STRIP + SZ_EDGE * 2;
    pub(in super::super) static mut PALETTE: [u64; SZ_BUF] = [0; SZ_BUF];
    const RGB1: u64 = 0x0001_0001_0001;
    const COMPS: u64 = RGB1 * 255;
    #[inline(always)]
    fn surround(p: &[u64; SZ_BUF], k: usize, x: usize, y: usize) -> u64 {
        p[k] + RGB1 * 256 - (((p[k - x] + p[k + x] + p[k - y] + p[k + y] + 2 * RGB1) >> 2) & COMPS)
    }
    #[inline(always)]
    fn opponent(v: u64) -> [i32; 3] {
        let r = (v & 511) as i32 - 256;
        let g = ((v >> 16) & 511) as i32 - 256;
        let b = ((v >> 32) & 511) as i32 - 256;
        let lum = (r * 77 + g * 150 + b * 29 + 128) >> 8;
        [lum, r - lum, b - lum]
    }
    #[inline(always)]
    fn grad(v: u64) -> [i32; 3] {
        [
            ((v >> 1) & 255) as i32 - 128,
            ((v >> 17) & 255) as i32 - 128,
            ((v >> 33) & 255) as i32 - 128,
        ]
    }
    #[inline(always)]
    fn direct_features(p: &[u64; SZ_BUF], pos: usize, k: usize, m: [i32; 3]) -> [i32; 21] {
        let c = p[pos];
        let mut t = [0; 21];
        t[0] = (c & 255) as i32 - m[0];
        t[1] = ((c >> 16) & 255) as i32 - m[1];
        t[2] = (c >> 32) as i32 - m[2];
        let x = k % N;
        let y = k / N;
        if x != 0 && x < N - 1 && y != 0 && y < M - 1 {
            t[3..6].copy_from_slice(&opponent(surround(p, pos, 1, N)));
            t[6..9].copy_from_slice(&grad(p[pos + 1] + 256 * RGB1 - p[pos - 1]));
            t[9..12].copy_from_slice(&grad(p[pos + N] + 256 * RGB1 - p[pos - N]));
            t[15..18].copy_from_slice(&opponent(surround(p, pos, N - 1, N + 1)));
            if x >= 2 && x < N - 2 && y >= 2 && y < M - 2 {
                t[18..21].copy_from_slice(&opponent(surround(p, pos, 2, N * 2)));
            }
        }
        t
    }
    pub(in super::super) unsafe fn direct_maps(
        mask: u32,
        avg: &Means,
        base: &Means,
        weights: Coeff,
        cols: u32,
    ) {
        let save = COLLECT && mask == 0 && cols == 7 && !SATURATED;
        if save {
            SEEDED = true;
        }
        let begin = BAND * STRIP;
        let offset = begin + PAD - SZ_EDGE;
        // Source samples are unsigned interior sites whenever this path runs.
        // A clipped image stays on the exact reference implementation.
        let read = mask != 0 && STENCIL_READY && PILOT_FIT.active;
        let store =
            mask == 0 && cols == 7 && PILOT_FIT.active && SIZE.0 * SIZE.1 <= STENCIL_BASE / 4;
        if mask == 0 {
            STENCIL_READY = false;
        }
        if !read {
            for i in 0..SZ_BUF {
                PALETTE[i] = PIX[0][offset + i] as u64
                    | ((PIX[1][offset + i] as u64) << 16)
                    | ((PIX[2][offset + i] as u64) << 32)
            }
        }
        if save {
            for c in 0..3 {
                SIGNS[0][c][ORIGIN..ORIGIN + STRIP].fill(0)
            }
        }
        let rows = IMAGE[STENCIL_BASE..STENCIL_BASE + SPAN * ROW_BYTES]
            .as_chunks_mut::<ROW_BYTES>()
            .0;
        if mask == 0 {
            for ii in 0..SPAN {
                let k = MAP[ii] as usize;
                if cols != 7 && cols >> ((k % N) / (N / 3)) & 1 == 0 {
                    continue;
                }
                let at = k - begin;
                let t = LOCAL[BAND][ii] as usize;
                let x = direct_features(&PALETTE, SZ_EDGE + at, k, avg[t]);
                if store {
                    save_row(&mut rows[ii], &x);
                }
                // No guides yet. Features 12..=14 are identically zero.
                let pred = project_three!(weights, x; 0,1,2,3,4,5,6,7,8,9,10,11,15,16,17,18,19,20);
                FOUND[k] = decisions(pred);
                if save {
                    for p in 0..3 {
                        SIGNS[0][p][ORIGIN + at] = ((pred[p] >> 8) * 2).clamp(-96, 96) as i16;
                    }
                }
            }
            STENCIL_READY = store;
        } else {
            // Retain corrected words. The uncorrected channels must use the
            // exact same features, tile means and signed rounding as training.
            for row in 0..ROWS {
                let mut missing = 0;
                for p in 0..3 {
                    if mask >> p & 1 == 0 && !FIXED[p][row] {
                        missing |= 1 << p;
                    }
                }
                if missing == 0 {
                    continue;
                }
                for col in 0..LENGTH {
                    for ii in (row + col * ROWS) * 8..(row + col * ROWS + 1) * 8 {
                        let k = MAP[ii] as usize;
                        let at = k - begin;
                        let t = LOCAL[BAND][ii] as usize;
                        let mut x = if read {
                            load_row(&rows[ii])
                        } else {
                            direct_features(&PALETTE, SZ_EDGE + at, k, avg[t])
                        };
                        guide(&mut x, mask, GUIDE[k], base[t]);
                        let mut value = 0;
                        for p in 0..3 {
                            if missing >> p & 1 != 0 && predict(&weights[p], &x) >= 0 {
                                value |= PLANE[p];
                            }
                        }
                        FOUND[k] = value;
                    }
                }
            }
        }
        scatter(mask);
    }
}
