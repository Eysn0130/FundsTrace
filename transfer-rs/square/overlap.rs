// Every physical column in this strip is independently protected.
// Keep sensor samples only. Never borrow decoded bytes from another frame.
// One optional retry, after the ordinary solver, on verified neighbours.
// No additional host calls, heap allocations or full camera copies.
const STRIP: usize = N * (M / 3);
static mut OLD: [[i16; STRIP * 3]; 3] = [[0; STRIP * 3]; 3];
// These are reset at band entry. A fresh zero-guide fit on this frame
// is independent of the recovery pixels and equal to fitting again.
static mut FIT: Option<Coeff> = None;
static mut ELIGIBLE: bool = false;
static mut RESCUED: u32 = 0;
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_rescued")]
pub unsafe fn rescued() -> u32 {
    RESCUED
}
unsafe fn remember(refs: u32) {
    for id in 0..3 {
        if refs >> (3 * id) & 7 == 7 {
            let start = id * STRIP;
            for c in 0..3 {
                OLD[c][start..start + STRIP]
                    .copy_from_slice(&PIX[c][PAD + start..PAD + start + STRIP]);
            }
        }
    }
}
// Regression of new on old luma in nine spatial cells. Fit a plane to
// approximate the row readout and screen scan-out. A low-variance input,
// identical exposure, or implausible slope is not a repair candidate.
// Fixed probe positions depend only on the local cell and its index.
// Keep the exact original luma sequence without a runtime modulo per probe.
const PROBE_ORDER: [[u16; 144]; 3] = {
    let mut table = [[0u16; 144]; 3];
    let mut v = 0;
    while v < 3 {
        let mut j = 0;
        while j < 144 {
            let y = v * (LENGTH / 3) + (j * 61 + v * 19) % (LENGTH / 3);
            table[v][j] = (y * 48 + (j * 17 + j / 7) % 16) as u16;
            j += 1;
        }
        v += 1;
    }
    table
};
unsafe fn slope() -> Option<[f32; 3]> {
    let map = &MAP2[BAND];
    let mut sums = [0f32; 3];
    let mut w = 0;
    for v in 0..3 {
        for u in 0..3 {
            let mut a = 0i32;
            let mut d = 0i32;
            let mut aa = 0i32;
            let mut ad = 0i32;
            // ELIGIBLE excludes saturated samples. 144 * 1020 * 1020
            // fits i32. Widen before the final covariance products only.
            for &idx in &PROBE_ORDER[v] {
                let i = map[idx as usize + u * 16] as usize;
                let q = SAMPLES[i];
                let x = (OLD[0][i] + OLD[1][i] * 2 + OLD[2][i]) as i32;
                let z = (q[0] + q[1] * 2 + q[2]) as i32;
                a += x;
                d += z;
                aa += x * x;
                ad += x * z;
            }
            let (a, d, aa, ad) = (a as i64, d as i64, aa as i64, ad as i64);
            let norm = aa * 144 - a * a;
            if norm < 144 * 144 * 40 * 40 {
                return None;
            }
            let ratio = (ad * 144 - a * d) as f32 / norm as f32;
            if ratio > 0.08 {
                w += 1
            }
            sums[0] += ratio;
            sums[1] += ratio * (u as f32 - 1.);
            sums[2] += ratio * (v as f32 - 1.);
        }
    }
    let m = [sums[0] / 9., sums[1] / 6., sums[2] / 6.];
    // Outer columns can have stronger correlation from repeated headers.
    // Allow their single retry up to the Q6 inverse's supported range.
    // This is only a work gate. CRC, addressing and all RS checks remain.
    let max_old = if ORIENT & (1 << BAND) != 0 {
        0.58
    } else {
        0.63
    };
    if w < 4 || m[0] < 0.20 || m[0] > max_old || m[1].abs() + m[2].abs() > 0.43 {
        return None;
    }
    Some(m)
}

// For current q=(1-t)*new+t*old, recover q+(q-old)*t/(1-t).
// Clamp t to 163/256. Q6 multiplier is at most 112 and each signed
// product plus rounding fits i16. Only normal, unclipped samples qualify.
unsafe fn compensate(g: [f32; 3], left: usize, right: usize) {
    // Consume OLD in place. Each non-overlapping store saves the original
    // sample so restoration needs no extra strip. The last four lanes of
    // every row must neither fetch nor replace the next row of OLD.
    let l = STRIP * BAND + PAD;

    let delta = (g[1] * 256. / 68. * 32.) as i32;
    let mut off = [0i16; N + 8];
    for x in 0..N {
        off[x] = ((x as i32 - 102) * delta >> 5) as i16
    }
    for y in 0..M / 3 {
        let a = i16x8_splat(((g[0] + g[2] * (y as f32 - 33.5) / 22.6666667) * 256.) as i16);
        for x in (left..right).step_by(8) {
            let t = i16x8_add(a, v128_load(off.as_ptr().add(x).cast()));
            let t = i16x8_min(i16x8_max(t, i16x8_splat(0)), i16x8_splat(163));
            let k = l + y * N + x;
            let ratio = |a: v128| {
                i32x4_trunc_sat_f32x4(f32x4_div(
                    f32x4_convert_i32x4(i32x4_shl(a, 6)),
                    f32x4_convert_i32x4(i32x4_sub(i32x4_splat(256), a)),
                ))
            };
            let ratio = i16x8_narrow_i32x4(
                ratio(i32x4_extend_low_i16x8(t)),
                ratio(i32x4_extend_high_i16x8(t)),
            );
            for c in 0..3 {
                let p = PIX[c].as_mut_ptr().add(k);
                let q = v128_load(p.cast());
                let src = OLD[c].as_mut_ptr().add(k - PAD);
                let w = if x + 8 > N {
                    v128_load64_zero(src.cast())
                } else {
                    v128_load(src.cast())
                };
                let d = i16x8_sub(q, w);
                let z = i16x8_add(
                    q,
                    i16x8_shr(i16x8_add(i16x8_mul(ratio, d), i16x8_splat(32)), 6),
                );
                let z = i16x8_min(i16x8_splat(255), i16x8_max(z, i16x8_splat(0)));
                if x + 8 > N {
                    v128_store64_lane::<0>(q, src.cast());
                    v128_store64_lane::<0>(z, p.cast());
                } else {
                    v128_store(src.cast(), q);
                    v128_store(p.cast(), z);
                }
            }
        }
    }
}

unsafe fn rescue(avg: &Means) {
    let Some(v) = slope() else { return };
    let first = GOT;
    let centre = ORIENT & (1 << BAND) != 0;
    let cols = if centre { 7 } else { 7 ^ first };
    let start = PAD + BAND * STRIP;
    // Two stencil neighbours, rounded out to whole eight-lane groups.
    let left = ((cols.trailing_zeros() as usize * (N / 3)).saturating_sub(2)) & !7;
    let right = ((((32 - cols.leading_zeros()) as usize * (N / 3)) + 9) & !7).min(N);
    let base = [[0; 3]; TILES];
    let w = FIT.unwrap_or_else(|| estimate(avg, 0, &base));
    compensate(v, left, right);
    maps(0, avg, &base, w, cols);
    // Evaluate each missing slot independently. One failed codeword rules
    // out that packet, so the rest of its parity rows need no further work.
    // Near-vertical exposure gradients cover adjacent columns evenly.
    // In that case a weak blue plane can use two locally corrected
    // channels. Only enable this when the full raster was compensated.
    let guided = first == 0 && v[1].abs() < v[2].abs() && v[0] < 0.55;
    FIXED = [[false; ROWS]; 3];
    for p in 0..3 {
        if first >> p & 1 == 1 {
            continue;
        }
        // An outer slot uses all three planes at one spatial address.
        // Try the most fragile plane (blue) first. Centre slots are already
        // per-colour, so keep their original left-to-right address order.
        // No row can be omitted on the successful path.
        for r in 0..ROWS {
            let r = if centre || guided {
                r
            } else {
                [4, 5, 2, 3, 0, 1][r]
            };
            let (ch, z) = address(BAND, p, r);
            let range = z * LENGTH..z * LENGTH + LENGTH;
            let block = &mut WORK[ch][range.clone()];
            if !correct(block) {
                break;
            }
            CORRECTED[ch][range].copy_from_slice(block);
            FIXED[ch][z] = true;
        }
    }
    commit_slots();
    if guided && GOT != 7 {
        let mut missing = 0;
        for col in 0..3 {
            if (0..2).all(|ch| (0..2).all(|r| FIXED[ch][col * 2 + r]))
                && (0..2).any(|r| !FIXED[2][col * 2 + r])
            {
                missing |= 1 << col;
            }
        }
        if centre && GOT != 3 {
            missing = 0;
        }
        if missing != 0 {
            // WORK contains this exposure only. Never admit a repaired
            // payload unless all nine rows pass and the original per-slot
            // address/CRC checks succeed. Untested columns cannot commit.
            unmix(3, avg);
            for col in 0..3 {
                if missing >> col & 1 == 0 {
                    continue;
                }
                for z in 2 * col..2 * col + 2 {
                    if FIXED[2][z] {
                        continue;
                    }
                    let range = z * LENGTH..z * LENGTH + LENGTH;
                    let block = &mut WORK[2][range.clone()];
                    if !correct(block) {
                        break;
                    }
                    CORRECTED[2][range].copy_from_slice(block);
                    FIXED[2][z] = true;
                }
            }
            commit_slots();
        }
    }
    // Restore the whole strip. For a cropped column range, untouched values
    // are still in PIX, so restore only the samples actually overwritten.
    if right - left == N {
        for c in 0..3 {
            PIX[c][start..start + STRIP].copy_from_slice(&OLD[c][BAND * STRIP..(BAND + 1) * STRIP]);
        }
    } else {
        for y in 0..M / 3 {
            let off = start + y * N;
            for c in 0..3 {
                PIX[c][off + left..off + right]
                    .copy_from_slice(&OLD[c][off + left - PAD..off + right - PAD]);
            }
        }
    }
    RESCUED |= (GOT & !first) << (3 * BAND);
}
