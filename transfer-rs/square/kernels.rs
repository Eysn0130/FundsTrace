// Bounded integer projections only. No call into camera or file APIs.
// The integer-only build accelerates these two operations; the rest of
// the receiver uses the portable math. No v128 crosses this module.
use super::*;
#[cfg(ft_integer_kernel)]
use core::arch::wasm32::{
    i16x8, i16x8_add, i16x8_eq, i16x8_ge, i16x8_gt, i16x8_load_extend_i8x8, i16x8_load_extend_u8x8,
    i16x8_lt, i16x8_max, i16x8_min, i16x8_mul, i16x8_narrow_i32x4, i16x8_shl, i16x8_shr,
    i16x8_shuffle, i16x8_splat, i16x8_sub, i32x4_add, i32x4_dot_i16x8, i32x4_extmul_high_i16x8,
    i32x4_extmul_low_i16x8, i32x4_shr, i32x4_splat, i8x16_narrow_i16x8, v128, v128_and,
    v128_andnot, v128_bitselect, v128_load, v128_or, v128_store, v128_store64_lane,
};
#[inline(always)]
pub(super) unsafe fn adjacent<const ID: usize>(p: usize) -> v128 {
    let v = PIX[ID].as_ptr().add(p);
    // PIX has a two-row halo and at least eight elements of padding at
    // either end. Wrapped lanes at row boundaries are masked before use.
    v128_load(v.cast())
}
#[inline(always)]
fn laplacian(v: v128, a: v128, b: v128, c: v128, d: v128) -> v128 {
    let sum = i16x8_add(i16x8_add(a, b), i16x8_add(c, d));
    i16x8_sub(v, i16x8_shr(i16x8_add(sum, i16x8_splat(2)), 2))
}
#[inline(always)]
unsafe fn channel<const ID: usize>(pos: usize) -> [v128; 6] {
    let c = adjacent::<ID>(pos);
    let (a, b, t, d) = (
        adjacent::<ID>(pos - 1),
        adjacent::<ID>(pos + 1),
        adjacent::<ID>(pos - N),
        adjacent::<ID>(pos + N),
    );
    let diag = laplacian(
        c,
        adjacent::<ID>(pos - N - 1),
        adjacent::<ID>(pos - N + 1),
        adjacent::<ID>(pos + N - 1),
        adjacent::<ID>(pos + N + 1),
    );
    let far = laplacian(
        c,
        adjacent::<ID>(pos - 2),
        adjacent::<ID>(pos + 2),
        adjacent::<ID>(pos - 2 * N),
        adjacent::<ID>(pos + 2 * N),
    );
    [
        c,
        laplacian(c, a, b, t, d),
        i16x8_shr(i16x8_sub(b, a), 1),
        i16x8_shr(i16x8_sub(d, t), 1),
        diag,
        far,
    ]
}
#[inline(always)]
pub(super) fn luma(r: v128, g: v128, b: v128) -> v128 {
    // Split off ceil(g/2). The residual is 77*r + 22*g + 29*b +
    // 128*(1 - (g&1)). For differences in [-255,255] this is in
    // [-32640,32746]. Keep the wide path on any clipped stencil.
    if !unsafe { SATURATED } {
        let bias = v128_andnot(i16x8_splat(128), i16x8_shl(g, 7));
        let small = i16x8_add(
            i16x8_add(i16x8_mul(r, i16x8_splat(77)), i16x8_mul(b, i16x8_splat(29))),
            i16x8_add(bias, i16x8_mul(g, i16x8_splat(22))),
        );
        return i16x8_add(
            i16x8_shr(i16x8_add(g, i16x8_splat(1)), 1),
            i16x8_shr(small, 8),
        );
    }

    // Keep the three products signed and wide until the final shift.
    // The pre-shift negative response can be smaller than i16::MIN.
    let lo = i32x4_add(
        i32x4_extmul_low_i16x8(r, i16x8_splat(77)),
        i32x4_add(
            i32x4_extmul_low_i16x8(g, i16x8_splat(150)),
            i32x4_extmul_low_i16x8(b, i16x8_splat(29)),
        ),
    );
    let hi = i32x4_add(
        i32x4_extmul_high_i16x8(r, i16x8_splat(77)),
        i32x4_add(
            i32x4_extmul_high_i16x8(g, i16x8_splat(150)),
            i32x4_extmul_high_i16x8(b, i16x8_splat(29)),
        ),
    );
    i16x8_narrow_i32x4(
        i32x4_shr(i32x4_add(lo, i32x4_splat(128)), 8),
        i32x4_shr(i32x4_add(hi, i32x4_splat(128)), 8),
    )
}
#[inline(always)]
fn pair(a: v128, b: v128) -> [v128; 2] {
    [
        i16x8_shuffle::<0, 8, 1, 9, 2, 10, 3, 11>(a, b),
        i16x8_shuffle::<4, 12, 5, 13, 6, 14, 7, 15>(a, b),
    ]
}
#[inline(always)]
fn dot(sum: &mut [v128; 2], w: v128, ab: [v128; 2]) {
    sum[0] = i32x4_add(sum[0], i32x4_dot_i16x8(ab[0], w));
    sum[1] = i32x4_add(sum[1], i32x4_dot_i16x8(ab[1], w));
}
#[inline(always)]
unsafe fn save_projection(lane: usize, lo: v128, hi: v128, k: usize) {
    let at = ORIGIN + k - BAND * STRIP;
    let q = i16x8_narrow_i32x4(i32x4_shr(lo, 8), i32x4_shr(hi, 8));
    let z = i16x8_max(i16x8_splat(-128), i16x8_min(q, i16x8_splat(128)));
    let s = i16x8_max(
        i16x8_splat(-96),
        i16x8_min(i16x8_shl(z, 1), i16x8_splat(96)),
    );
    let mask = i16x8_load_extend_i8x8(SUPPORT.as_ptr().add(k));

    v128_store(
        SIGNS[0][lane].as_mut_ptr().add(at).cast(),
        v128_and(s, mask),
    );
}
#[cfg_attr(ft_integer_kernel, target_feature(enable = "simd128"))]
#[cfg_attr(not(ft_integer_kernel), inline(always))]
pub(super) unsafe fn maps(mask: u32, avg: &Means, base: &Means, mut weights: Coeff, cols: u32) {
    #[cfg(all(ft_full_scalar, not(ft_integer_kernel)))]
    if !SATURATED {
        return maps::direct_maps(mask, avg, base, weights, cols);
    }
    let store_prior = COLLECT && mask == 0 && cols == 7 && !SATURATED;
    if store_prior {
        SEEDED = true;
    }
    let may_write =
        mask == 0 && cols == 7 && PILOT_FIT.active && SIZE.0 * SIZE.1 <= STENCIL_BASE / 4;
    let may_read = mask != 0 && STENCIL_READY && PILOT_FIT.active;
    let z = i16x8_splat(0);
    // Fold the chroma residual into the luma weight once. The maximum
    // combined coefficient is 3*8192, which fits signed 16 bits. Products
    // accumulate in signed 32 bits. No threshold or rounding rule changes.
    let mut scale = [[z; 11]; 3];
    let mut bias = [[0i32; N + 24]; 3];
    let h = M / 3;
    let ymin = h * BAND;
    let ymax = ymin + h;
    let mut band_y = M;
    for p in 0..3 {
        let w = &mut weights[p];
        for v in [3, 15, 18] {
            w[v] -= w[v + 1] + w[v + 2]
        }
        for i in 0..11 {
            let (a, b) = [
                (0, 1),
                (2, 3),
                (4, 5),
                (6, 7),
                (8, 9),
                (10, 11),
                (15, 16),
                (17, 18),
                (19, 20),
                (12, 13),
                (14, 14),
            ][i];
            scale[p][i] = i32x4_splat((w[a] & 65535) | if i == 10 { 0 } else { w[b] << 16 })
        }
    }
    // Two consecutive RS rows map to exactly one 68-cell column.
    // Skip a column only when every needed row already has a copy in
    // CORRECTED. repair_channels will restore it before using it again.
    // The fit and guide still use all pilots and recovered data.
    let mut xmin = (cols.trailing_zeros() as usize * (N / 3)) & !7;
    let mut xmax = (32 - cols.leading_zeros()) as usize * (N / 3);
    if mask != 0 {
        let mut needed = 0u32;
        for col in 0..3 {
            for p in 0..3 {
                if mask >> p & 1 == 0 && !(0..2).all(|r| FIXED[p][col * 2 + r]) {
                    needed |= 1 << col;
                }
            }
        }
        if needed == 0 {
            return;
        }
        xmin = ((needed.trailing_zeros() as usize) * (N / 3)) & !7;
        xmax = (32 - needed.leading_zeros()) as usize * (N / 3);
    }
    for y in ymin..ymax {
        if y / 20 != band_y {
            band_y = y / 20;
            for p in 0..3 {
                if mask >> p & 1 != 0 {
                    continue;
                }
                for j in 0..TILES_X {
                    let t = band_y * TILES_X + j;
                    let mut v = 0;
                    for c in 0..3 {
                        v -= weights[p][c] * avg[t][c];
                        if mask >> c & 1 != 0 {
                            v -= weights[p][12 + c] * base[t][c]
                        }
                    }
                    bias[p][j * 20..j * 20 + 20].fill(v);
                }
            }
        }
        for x in (xmin..xmax).step_by(8) {
            let k = y * N + x;
            let mut sum = [[z; 2]; 3];
            for p in 0..3 {
                if mask >> p & 1 == 0 {
                    sum[p] = [
                        v128_load(bias[p].as_ptr().add(x).cast()),
                        v128_load(bias[p].as_ptr().add(x + 4).cast()),
                    ]
                }
            }
            macro_rules! add {
                ($i:expr,$v:expr) => {{
                    let pairwise = $v;
                    for p in 0..3 {
                        if mask >> p & 1 == 0 {
                            dot(&mut sum[p], scale[p][$i], pairwise)
                        }
                    }
                }};
            }

            let loc = (y - ymin) * GROUPS + x / 8;
            let cached = IMAGE
                .as_mut_ptr()
                .add(STENCIL_BASE + loc * 288)
                .cast::<v128>();
            if may_read {
                macro_rules! cached_dot {
                    ($i:expr) => {{
                        let a = [
                            v128_load(cached.add($i * 2)),
                            v128_load(cached.add($i * 2 + 1)),
                        ];
                        add!($i, a);
                    }};
                }
                cached_dot!(0);
                cached_dot!(1);
                cached_dot!(2);
                cached_dot!(3);
                cached_dot!(4);
                cached_dot!(5);
                cached_dot!(6);
                cached_dot!(7);
                cached_dot!(8);
            } else {
                let pos = k + PAD;
                let r = channel::<0>(pos);
                let g = channel::<1>(pos);
                let b = channel::<2>(pos);
                let mut val = [
                    r[0],
                    g[0],
                    b[0],
                    luma(r[1], g[1], b[1]),
                    r[1],
                    b[1],
                    r[2],
                    g[2],
                    b[2],
                    r[3],
                    g[3],
                    b[3],
                    luma(r[4], g[4], b[4]),
                    r[4],
                    b[4],
                    luma(r[5], g[5], b[5]),
                    r[5],
                    b[5],
                ];
                if x == 0 || x >= N - 12 || y < 2 || y >= M - 2 {
                    let q = i16x8(
                        x as i16,
                        x as i16 + 1,
                        x as i16 + 2,
                        x as i16 + 3,
                        x as i16 + 4,
                        x as i16 + 5,
                        x as i16 + 6,
                        x as i16 + 7,
                    );
                    let ok = if y > 0 && y < M - 1 {
                        v128_and(i16x8_gt(q, z), i16x8_lt(q, i16x8_splat((N - 1) as i16)))
                    } else {
                        z
                    };
                    let far = if y > 1 && y < M - 2 {
                        v128_and(
                            i16x8_gt(q, i16x8_splat(1)),
                            i16x8_lt(q, i16x8_splat((N - 2) as i16)),
                        )
                    } else {
                        z
                    };
                    for j in 3..15 {
                        val[j] = v128_and(val[j], ok)
                    }
                    for j in 15..18 {
                        val[j] = v128_and(val[j], far)
                    }
                }

                macro_rules! reuse {
                    ($i:expr) => {{
                        let a = pair(val[2 * $i], val[2 * $i + 1]);
                        if may_write {
                            v128_store(cached.add(2 * $i), a[0]);
                            v128_store(cached.add(2 * $i + 1), a[1]);
                        }
                        add!($i, a);
                    }};
                }
                reuse!(0);
                reuse!(1);
                reuse!(2);
                reuse!(3);
                reuse!(4);
                reuse!(5);
                reuse!(6);
                reuse!(7);
                reuse!(8);
            }
            if mask != 0 {
                let color = i16x8_load_extend_u8x8(GUIDE.as_ptr().add(k));
                let active = |i: usize| {
                    if mask >> i & 1 == 0 {
                        z
                    } else {
                        v128_bitselect(
                            i16x8_splat(-96),
                            i16x8_splat(96),
                            i16x8_eq(v128_and(color, i16x8_splat(PLANE[i] as i16)), z),
                        )
                    }
                };
                if mask & 3 != 0 {
                    add!(9, pair(active(0), active(1)))
                }
                if mask & 4 != 0 {
                    add!(10, pair(active(2), z))
                }
            }
            let mut value = z;
            for p in 0..3 {
                if mask >> p & 1 == 0 {
                    if store_prior {
                        save_projection(p, sum[p][0], sum[p][1], k);
                    }
                    let v = i16x8_narrow_i32x4(sum[p][0], sum[p][1]);
                    value = v128_or(
                        value,
                        v128_and(i16x8_ge(v, z), i16x8_splat(PLANE[p] as i16)),
                    )
                }
            }
            v128_store64_lane::<0>(
                i8x16_narrow_i16x8(value, z),
                FOUND.as_mut_ptr().add(k).cast(),
            )
        }
    }
    if may_write {
        STENCIL_READY = true;
    }
    scatter(mask)
}
#[inline(always)]
#[cfg(any(target_feature = "simd128", ft_integer_kernel))]
unsafe fn feedback_four(s: &[i16; SIZE_S], center: usize, first: usize, second: usize) -> v128 {
    // center is ORIGIN + y*N + x, x < N, y < STRIP/N. The ORIGIN
    // guard covers N+1 on both sides, plus seven trailing SIMD lanes.
    let read = |k: usize| v128_load(s.as_ptr().add(k).cast());
    let v = i16x8_add(
        i16x8_add(read(center - first), read(center + first)),
        i16x8_add(read(center - second), read(center + second)),
    );
    i16x8_shr(i16x8_add(v, i16x8_splat(2)), 2)
}
#[cfg(any(target_feature = "simd128", ft_integer_kernel))]
#[cfg_attr(ft_integer_kernel, target_feature(enable = "simd128"))]
pub(super) unsafe fn refine(avg: &Means, w: &Weights, stage: usize) {
    let z = i16x8_splat(0);
    let mut scale = [[z; 8]; 3];
    for p in 0..3 {
        for i in 0..8 {
            let a = w[p][2 * i];
            let b = if i == 7 { 0 } else { w[p][2 * i + 1] };
            scale[p][i] = i32x4_splat((a & 65535) | (b << 16));
        }
    }
    let mut band_y = M;
    let mut bias = [[0i32; N + 24]; 3];
    for y in 0..M / 3 {
        let global = y + BAND * (M / 3);
        if global / 20 != band_y {
            band_y = global / 20;
            for p in 0..3 {
                for j in 0..TILES_X {
                    let mean = avg[band_y * TILES_X + j];
                    let v = -(0..3).map(|c| w[p][c] * mean[c]).sum::<i32>();
                    bias[p][j * 20..(j + 1) * 20].fill(v);
                }
            }
        }
        for x in (0..N).step_by(8) {
            let k = global * N + x;
            let at = ORIGIN + y * N + x;
            let allowed = if y == 0 || y == M / 3 - 1 {
                z
            } else if x == 0 || x + 8 >= N {
                let cols = i16x8(
                    x as i16,
                    x as i16 + 1,
                    x as i16 + 2,
                    x as i16 + 3,
                    x as i16 + 4,
                    x as i16 + 5,
                    x as i16 + 6,
                    x as i16 + 7,
                );
                v128_and(
                    i16x8_gt(cols, z),
                    i16x8_lt(cols, i16x8_splat((N - 1) as i16)),
                )
            } else {
                i16x8_splat(-1)
            };
            let mut f = [z; 16];
            for c in 0..3 {
                let p = &SIGNS[stage][c];
                f[c] = v128_load(PIX[c].as_ptr().add(PAD + k).cast());
                let near = |n| v128_load(PIX[c].as_ptr().add(n).cast());
                let mid = PAD + k;
                let a = i16x8_add(near(mid - 1), near(mid + 1));
                let b = i16x8_add(near(mid - N), near(mid + N));
                let lum = i16x8_shr(i16x8_add(i16x8_add(a, b), i16x8_splat(2)), 2);
                f[3 + c] = v128_and(allowed, i16x8_sub(f[c], lum));
                f[6 + c] = v128_load(p.as_ptr().add(at).cast());
                f[9 + c] = v128_and(allowed, feedback_four(p, at, 1, N));
                f[12 + c] = v128_and(allowed, feedback_four(p, at, N - 1, N + 1));
            }
            let mut out = [[z; 2]; 3];
            for c in 0..3 {
                let p = bias[c].as_ptr().add(x);
                out[c] = [v128_load(p.cast()), v128_load(p.add(4).cast())];
            }
            macro_rules! pair_dot {
                ($i:expr) => {{
                    let a = pair(f[2 * $i], f[2 * $i + 1]);
                    for p in 0..3 {
                        dot(&mut out[p], scale[p][$i], a)
                    }
                }};
            }
            pair_dot!(0);
            pair_dot!(1);
            pair_dot!(2);
            pair_dot!(3);
            pair_dot!(4);
            pair_dot!(5);
            pair_dot!(6);
            pair_dot!(7);
            let support = i16x8_load_extend_i8x8(SUPPORT.as_ptr().add(k));
            let mut q = z;
            for p in 0..3 {
                let r = i16x8_narrow_i32x4(i32x4_shr(out[p][0], 7), i32x4_shr(out[p][1], 7));
                q = v128_or(q, v128_and(i16x8_ge(r, z), i16x8_splat(PLANE[p] as i16)));
                let s = i16x8_min(i16x8_max(r, i16x8_splat(-96)), i16x8_splat(96));
                v128_store(
                    SIGNS[stage ^ 1][p].as_mut_ptr().add(at).cast(),
                    v128_and(s, support),
                );
            }
            v128_store64_lane::<0>(i8x16_narrow_i16x8(q, z), FOUND.as_mut_ptr().add(k).cast());
        }
    }
    scatter(0);
}

// Independent arithmetic check. This profile uses neither vectorized
// perspective division nor float conversion for image sampling. A host
// that rejects the module or fails the fixed point check falls back before
// it can bind the camera buffer.
#[cfg(ft_integer_kernel)]
#[target_feature(enable = "simd128")]
#[no_mangle]
pub unsafe fn ft_colour_probe(k: i32) -> i32 {
    let x = (k & 1023) as i16;
    let u = i16x8(7, -9, 260, -177, -212, 149, -92, 417);
    let v = i16x8(x, 21, -11, x, 110, x, x, 18);
    let s = i32x4_dot_i16x8(u, v);
    let q = i16x8_narrow_i32x4(i32x4_shr(s, 4), i32x4_splat(0));
    let clipped = i16x8_min(i16x8_splat(125), i16x8_max(i16x8_splat(-125), q));
    let low = i8x16_narrow_i16x8(clipped, clipped);
    core::arch::wasm32::i32x4_extract_lane::<0>(low)
}
