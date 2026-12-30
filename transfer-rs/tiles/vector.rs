// Any clipped stencil is handled by the scalar sampler, including -1 < x < 0.
// Both calibration and the full raster share exactly the same projection.
#[inline(always)]
unsafe fn inside4(f: Frame, m: &Map, xx: v128, yy: v128) -> Option<[v128; 4]> {
    let mut ax = f32x4_sub(xx, f32x4_splat(6.));
    let mut ay = f32x4_sub(yy, f32x4_splat(6.));
    if m.radial != 0. {
        let rx = f32x4_sub(xx, f32x4_splat((N - 1) as f32 / 2.));
        let ry = f32x4_sub(yy, f32x4_splat((M - 1) as f32 / 2.));
        let d = f32x4_mul(
            f32x4_sub(
                f32x4_sub(f32x4_splat((DX * DX + DY * DY) * 0.25), f32x4_mul(rx, rx)),
                f32x4_mul(ry, ry),
            ),
            f32x4_splat(m.radial),
        );
        ax = f32x4_add(ax, f32x4_mul(rx, d));
        ay = f32x4_add(ay, f32x4_mul(ry, d));
    }
    let mul = |v, t| f32x4_mul(v, f32x4_splat(t));
    let one = f32x4_splat(1.);
    let s = f32x4_div(one, f32x4_add(f32x4_add(one, mul(ax, m.g)), mul(ay, m.h)));
    let axis = |j: usize| {
        let v = f32x4_add(
            f32x4_add(mul(ax, m.u[j]), mul(ay, m.v[j])),
            f32x4_splat(m.w[j]),
        );
        i32x4_trunc_sat_f32x4(mul(f32x4_mul(v, s), 64.))
    };
    let a = axis(0);
    let b = axis(1);
    let outside = v128_or(
        u32x4_ge(a, i32x4_splat((f.w - 1) * 64)),
        u32x4_ge(b, i32x4_splat((f.h - 1) * 64)),
    );
    if v128_any_true(outside) {
        return None;
    }
    let offsets = i32x4_shl(
        i32x4_add(
            u32x4_shr(a, 6),
            i32x4_mul(u32x4_shr(b, 6), i32x4_splat(f.w)),
        ),
        2,
    );
    let px = v128_and(a, i32x4_splat(63));
    let py = v128_and(b, i32x4_splat(63));
    // One 32-bit lane holds the two 16-bit horizontal weights.
    // dx,dy <= 63 so no subproduct exceeds 4096 and the low half
    // never carries or borrows from the upper half.
    let horizontal = i32x4_add(i32x4_splat(64), i32x4_mul(px, i32x4_splat(65535)));
    let bottom = i32x4_mul(horizontal, py);
    let top = i32x4_sub(i32x4_shl(horizontal, 6), bottom);
    let mut pix = [i32x4_splat(0); 4];
    macro_rules! sample {
        ($j:expr) => {{
            let offset = i32x4_extract_lane::<$j>(offsets) as usize;
            let ptr = IMAGE.as_ptr().add(offset);
            let twice = |ptr, coeff| {
                let p = v128_load64_zero(ptr as *const u64);
                let ordered = i8x16_shuffle::<0, 8, 4, 8, 1, 8, 5, 8, 2, 8, 6, 8, 3, 8, 7, 8>(p, p);
                i32x4_dot_i16x8(ordered, i32x4_shuffle::<$j, $j, $j, $j>(coeff, coeff))
            };
            let sum = i32x4_add(twice(ptr, top), twice(ptr.add(f.w as usize * 4), bottom));
            pix[$j] = i32x4_shr(i32x4_add(sum, i32x4_splat(2048)), 12);
        }};
    }
    sample!(0);
    sample!(1);
    sample!(2);
    sample!(3);

    Some(pix)
}

// Four crosses in adjacent target rows. Each luminance is rounded after
// bilinear interpolation, just as in gray(f.sample(...)). A clipped point
// sends the entire group through the scalar score without partial writes.
fn crosses4(f: Frame, m: &Map, x: f32, y: f32) -> Option<i32> {
    let ys = f32x4_add(f32x4_splat(y), f32x4(0., 20., 40., 60.));
    let mut sum = i32x4_splat(255);
    let w = i16x8(1, 2, 1, 0, 1, 2, 1, 0);
    for (dx, dy, sign) in [
        (0., 0., -2),
        (-1., 0., 1),
        (0., -1., 1),
        (1., 0., 1),
        (0., 1., 1),
        (-2., 0., -1),
        (0., -2., -1),
        (2., 0., -1),
        (0., 2., -1),
    ] {
        let pix = unsafe { inside4(f, m, f32x4_splat(x + dx), f32x4_add(ys, f32x4_splat(dy))) }?;
        let a = i32x4_dot_i16x8(i16x8_narrow_i32x4(pix[0], pix[1]), w);
        let b = i32x4_dot_i16x8(i16x8_narrow_i32x4(pix[2], pix[3]), w);
        let lum = i32x4_shr(
            i32x4_add(
                i32x4_shuffle::<0, 2, 4, 6>(a, b),
                i32x4_shuffle::<1, 3, 5, 7>(a, b),
            ),
            2,
        );
        sum = i32x4_add(sum, i32x4_mul(lum, i32x4_splat(sign)));
    }
    Some(
        i32x4_extract_lane::<0>(sum)
            + i32x4_extract_lane::<1>(sum)
            + i32x4_extract_lane::<2>(sum)
            + i32x4_extract_lane::<3>(sum),
    )
}
#[inline(always)]
unsafe fn four(f: Frame, m: &Map, x: usize, y: usize) {
    let xx = f32x4_add(f32x4_splat(x as f32), f32x4(0., 1., 2., 3.));
    let yy = f32x4_splat(y as f32);
    let k = y * N + x;
    let Some(pix) = inside4(f, m, xx, yy) else {
        SATURATED = true;
        for j in 0..4 {
            let q = f.sample(m.point((x + j) as f32, y as f32));
            SAMPLES[k + j] = q;
            for c in 0..3 {
                PIX[c][PAD + k + j] = q[c]
            }
        }
        return;
    };
    let p01 = i16x8_narrow_i32x4(pix[0], pix[1]);
    let p23 = i16x8_narrow_i32x4(pix[2], pix[3]);
    v128_store64_lane::<0>(
        i16x8_shuffle::<0, 4, 8, 12, 0, 0, 0, 0>(p01, p23),
        PIX[0].as_mut_ptr().add(PAD + k).cast(),
    );
    v128_store64_lane::<0>(
        i16x8_shuffle::<1, 5, 9, 13, 0, 0, 0, 0>(p01, p23),
        PIX[1].as_mut_ptr().add(PAD + k).cast(),
    );
    v128_store64_lane::<0>(
        i16x8_shuffle::<2, 6, 10, 14, 0, 0, 0, 0>(p01, p23),
        PIX[2].as_mut_ptr().add(PAD + k).cast(),
    );
    let ptr = SAMPLES.as_mut_ptr().add(k);
    // k is a multiple of four and at most N*M-4. Write precisely 12 i16 values.
    v128_store(
        ptr.cast(),
        i16x8_shuffle::<0, 1, 2, 4, 5, 6, 8, 9>(p01, p23),
    );
    v128_store64_lane::<0>(
        i16x8_shuffle::<2, 4, 5, 6, 0, 0, 0, 0>(p23, p23),
        ptr.add(2).cast::<i16>().add(2).cast(),
    );
}

unsafe fn hard(avg: &Means) {
    hard_raster(avg);
    scatter(0)
}
unsafe fn hard_raster(avg: &Means) {
    let mut limit = [[0i16; N + 16]; 3];
    let mut prev = M;
    for y in BAND * (M / 3)..(BAND + 1) * (M / 3) {
        if y / 20 != prev {
            prev = y / 20;
            for c in 0..3 {
                for x in 0..TILES_X {
                    limit[c][x * 20..x * 20 + 20].fill(avg[prev * TILES_X + x][c] as i16)
                }
            }
        }
        for x in (0..N).step_by(8) {
            let k = y * N + x;
            let criterion = |c: usize, v: i16| {
                let channel = v128_load(PIX[c].as_ptr().add(k + PAD).cast());
                v128_and(
                    i16x8_ge(channel, v128_load(limit[c].as_ptr().add(x).cast())),
                    i16x8_splat(v),
                )
            };
            let output = v128_or(criterion(0, 4), v128_or(criterion(1, 2), criterion(2, 1)));
            v128_store64_lane::<0>(
                i8x16_narrow_i16x8(output, output),
                FOUND.as_mut_ptr().add(k).cast(),
            );
        }
    }
}
#[cfg(target_feature = "simd128")]
use core::arch::wasm32::*;
#[cfg(all(not(target_feature = "simd128"), ft_full_scalar))]
use crate::lanes::*;
const PAD: usize = N * 2 + 8;
const COUNT: usize = N * M + PAD * 2;
static mut PIX: [[i16; COUNT]; 3] = [[0; COUNT]; 3];
static mut GUIDE: [u8; COUNT] = [0; COUNT];
static mut FOUND: [u8; COUNT] = [0; COUNT];

#[inline(always)]
unsafe fn adjacent<const ID: usize>(p: usize) -> v128 {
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
fn luma(r: v128, g: v128, b: v128) -> v128 {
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
// Overwrite only the free tail beyond the camera raster. Worker messages occupy the first
// FULL_JOB bytes. Larger rasters run without this cache. No
// more source pixels are read until the next capture. One complete pass
// writes every slot before any guided retry may use this band's vectors.
const STENCIL_BASE: usize = 4 * PIXELS - 768 * 1024;
const GROUPS: usize = N.div_ceil(8);
const _: () =
    assert!(FULL_JOB <= STENCIL_BASE && STENCIL_BASE + GROUPS * (M / 3) * 288 <= PIXELS * 4);
static mut STENCIL_READY: bool = false;
#[inline(always)]
unsafe fn maps(mask: u32, avg: &Means, base: &Means, mut weights: Coeff, cols: u32) {
    let may_write =
        mask == 0 && cols == 7 && PILOT_FIT.active && SIZE.0 * SIZE.1 <= STENCIL_BASE / 4;
    let may_read = mask != 0 && STENCIL_READY && PILOT_FIT.active;
    let z = i16x8_splat(0);
    // Fold the chroma residual into the luma weight once. The maximum
    // combined coefficient is 3*8192, which fits signed 16 bits. Products
    // accumulate in signed 32 bits. No threshold or rounding rule changes.
    let mut scale = [[z; 11]; 3];
    let mut bias = [[0i32; N + 8]; 3];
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
    // Three consecutive RS rows map to exactly one 60-cell column.
    // Skip a column only when every needed row already has a copy in
    // CORRECTED. repair_channels will restore it before using it again.
    // The fit and guide still use all pilots and recovered data.
    let mut xmin = (cols.trailing_zeros() as usize * (N / 3)) & !7;
    let mut xmax = (32 - cols.leading_zeros()) as usize * (N / 3);
    if mask != 0 {
        let mut needed = 0u32;
        for col in 0..3 {
            for p in 0..3 {
                if mask >> p & 1 == 0 && !(0..3).all(|r| FIXED[p][col * 3 + r]) {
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
// Precompute the source order in parity-row order, once per decoder.
// Rows have holes at pilots and fiducials. A swizzle covers intervals of
// up to 16 samples; wider intervals retain the exact eight named offsets.
#[derive(Clone, Copy)]
struct Gather {
    k: u16,
    wide: u16,
    shift: u64,
    mask: u64,
    start: u16,
    t: u8,
    end: u8,
}
static mut PICKS: [[Gather; LANES]; BANDS] = [[Gather {
    k: 0,
    wide: 0,
    shift: 0,
    mask: 0,
    start: 0,
    t: 0,
    end: 0,
}; LANES]; BANDS];
unsafe fn init_gather() {
    for id in 0..BANDS {
        for (index, g) in PICKS[id].iter_mut().enumerate() {
            let i = (index / 255 + index % 255 * ROWS) * 8;
            let k = MAP2[id][i];
            let end = MAP2[id][i + 7];
            debug_assert!((0..7).all(|j| MAP2[id][i + j] < MAP2[id][i + j + 1]));
            let mut off = [0u8; 8];
            for j in 0..8 {
                off[j] = MAP2[id][i + j].wrapping_sub(k) as u8
            }
            *g = Gather {
                k,
                wide: end - k,
                shift: u64::from_le_bytes(off),
                mask: u64::from_le_bytes(MASK2[id][i..i + 8].try_into().unwrap()),
                start: i as u16,
                t: LOCAL[id][i],
                end: LOCAL[id][i + 7],
            };
        }
    }
}
#[inline(always)]
unsafe fn gather_word(g: &Gather) -> u64 {
    let p = FOUND.as_ptr().add(g.k as usize);
    let raw = if g.wide == 7 {
        core::ptr::read_unaligned(p.cast::<u64>())
    } else if g.wide < 16 {
        let order = i64x2_splat(g.shift as i64);
        u64x2_extract_lane::<0>(i8x16_swizzle(v128_load(p.cast()), order))
    } else {
        let m = MAP.as_ptr().add(g.start as usize);
        let load = |j| FOUND[*m.add(j) as usize];
        u64::from_le_bytes([
            load(0),
            load(1),
            load(2),
            load(3),
            load(4),
            load(5),
            load(6),
            load(7),
        ])
    };
    raw ^ g.mask
}
#[inline(always)]
fn pack_plane_byte(bits: u64) -> u8 {
    ((bits & 0x0101_0101_0101_0101).wrapping_mul(0x0102_0408_1020_4080) >> 56) as u8
}
#[inline(never)]
unsafe fn scatter(mask: u32) {
    for (index, g) in PICKS[BAND].iter().enumerate() {
        let v = gather_word(g);
        if mask & 1 == 0 {
            WORK[0][index] = pack_plane_byte(v >> 1)
        }
        if mask & 2 == 0 {
            WORK[1][index] = pack_plane_byte(v >> 2)
        }
        if mask & 4 == 0 {
            WORK[2][index] = pack_plane_byte(v)
        }
    }
}
static mut SATURATED: bool = false;

// Membership in the immutable mapping, plus vector-read padding. No image data.
static mut SUPPORT: [i8; N * M + 8] = [0; N * M + 8];

static mut EXPAND_GUIDE: [u64; 256] = [0; 256];

// Two pairs (R,G), (B,G) per pixel. The widened sum is at most 1020.
// Read the same 16 RGBA samples, testing the original strict threshold.
#[inline(always)]
unsafe fn finder_flags(row: *const u8, threshold: i32) -> u32 {
    let flags8 = |offset: usize| {
        let a = v128_load(row.add(offset).cast());
        let b = v128_load(row.add(offset + 16).cast());
        let rg = i8x16_shuffle::<0, 1, 4, 5, 8, 9, 12, 13, 16, 17, 20, 21, 24, 25, 28, 29>(a, b);
        let bg = i8x16_shuffle::<2, 1, 6, 5, 10, 9, 14, 13, 18, 17, 22, 21, 26, 25, 30, 29>(a, b);
        let sum = i16x8_add(
            u16x8_extadd_pairwise_u8x16(rg),
            u16x8_extadd_pairwise_u8x16(bg),
        );
        i16x8_lt(sum, i16x8_splat((threshold * 4) as i16))
    };
    i8x16_bitmask(i8x16_narrow_i16x8(flags8(0), flags8(32))) as u32
}
// Eight regular cells have the same tile threshold and no missing pilots.
// Exact factorisation of (56*(diff-y) + 8*y) >> 8. On normal 8-bit
// stencils both Laplacians are in [-1020,1020], and 13*1020 fits i16.
#[inline(always)]
unsafe fn sharp_byte(hi: &Means, keep: u32, byte: usize) -> bool {
    let i = byte * 8;
    let k = MAP[i] as usize;
    if SATURATED
        || MAP[i + 7] as usize != k + 7
        || k <= N
        || k + 7 >= N * M - N
        || k % N == 0
        || k % N + 7 >= N - 1
        || LOCAL[BAND][i] != LOCAL[BAND][i + 7]
    {
        return false;
    }
    let p = PAD + k;
    let avg = hi[LOCAL[BAND][i] as usize];
    let pix = |u: usize| [adjacent::<0>(u), adjacent::<1>(u), adjacent::<2>(u)];
    let c = pix(p);
    let a = pix(p - 1);
    let b = pix(p + 1);
    let d = pix(p - N);
    let e = pix(p + N);
    let lap =
        |c, a, b, d, e| i16x8_sub(i16x8_shl(c, 2), i16x8_add(i16x8_add(a, b), i16x8_add(d, e)));
    let lum = |c: [v128; 3]| luma(c[0], c[1], c[2]);
    let y = i16x8_mul(lap(lum(c), lum(a), lum(b), lum(d), lum(e)), i16x8_splat(6));
    let mask = i16x8_load_extend_u8x8(MASK.as_ptr().add(i));
    let index = (byte % ROWS) * 255 + byte / ROWS;
    for lane in 0..3 {
        if keep & (1 << lane) != 0 {
            continue;
        }
        let j = [1, 0, 2][lane];
        let diff = lap(c[j], a[j], b[j], d[j], e[j]);
        let corr = i16x8_shr(i16x8_sub(i16x8_mul(diff, i16x8_splat(7)), y), 5);
        let high = i16x8_ge(i16x8_add(c[j], corr), i16x8_splat(avg[j] as i16));
        WORK[lane][index] =
            i16x8_bitmask(v128_xor(high, i16x8_shl(mask, [14, 13, 15][lane]))) as u8;
    }
    true
}

// A guide is reconstructed from corrected codewords. The same affine
// guide bias can be accumulated as a population count per 20x20 tile.
// The eight addresses in a byte are increasing and in one spatial column.
#[inline(always)]
unsafe fn expand_guides(mask: u32, base: &mut Means) {
    for (i, q) in PICKS[BAND].iter().enumerate() {
        let mut packed = 0u64;
        for p in 0..3 {
            if mask & (1 << p) == 0 {
                continue;
            }
            let ink = PLANE[p] as u64;
            let v =
                (q.mask & (ink * 0x0101010101010101)) ^ (EXPAND_GUIDE[WORK[p][i] as usize] * ink);
            packed |= v;
            if q.t == q.end {
                base[q.t as usize][p] += 192 * v.count_ones() as i32 - 768;
            }
        }
        let k = q.k as usize;
        let first = q.start as usize;
        if q.wide == 7 {
            GUIDE[k..k + 8].copy_from_slice(&packed.to_le_bytes());
        } else {
            for (j, v) in packed.to_le_bytes().iter().enumerate() {
                GUIDE[MAP[first + j] as usize] = *v;
            }
        }
        if q.t != q.end {
            for (j, v) in packed.to_le_bytes().iter().enumerate() {
                let cell = &mut base[LOCAL[BAND][first + j] as usize];
                for p in 0..3 {
                    if mask & (1 << p) != 0 {
                        cell[p] += if v & PLANE[p] != 0 { 96 } else { -96 }
                    }
                }
            }
        }
    }
}
