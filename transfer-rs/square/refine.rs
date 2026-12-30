// Pilot-only second pass. Learn from pilots which are known without
// looking at any original payload. A tentative decision is a regressor,
// never an output by itself. Erasure packets are not synthesized.
const SF: usize = 15;
const GROUP_WIDTH: usize = 24;
const ORIGIN: usize = N + 8;
const SIZE_S: usize = STRIP + ORIGIN * 2;
type Weights = [[i32; SF]; 3];

static mut SIGNS: [[[i16; SIZE_S]; 3]; 2] = [[[0; SIZE_S]; 3]; 2];
static mut SEEDED: bool = false;
static mut COLLECT: bool = false;
static mut BOOSTED: u32 = 0;
static mut ATTEMPT: u32 = 0;
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_boosted")]
pub unsafe fn boosted() -> u32 {
    BOOSTED
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_boosted_attempts")]
pub unsafe fn boosted_attempts() -> u32 {
    ATTEMPT
}
#[inline(always)]
fn rounded4(v: i16) -> i16 {
    (v + 2) >> 2
}
#[inline(always)]
unsafe fn training(k: usize, avg: &Means, stage: usize) -> [f32; GROUP_WIDTH] {
    let mut row = [0f32; GROUP_WIDTH];
    let t = tile(k);
    let at = ORIGIN + k - BAND * STRIP;
    let inner = at >= ORIGIN + N && at < ORIGIN + STRIP - N && k % N != 0 && k % N != N - 1;
    for c in 0..3 {
        let p = &SIGNS[stage][c];
        row[c] = (SAMPLES[k][c] as i32 - avg[t][c]) as f32;
        let lum = if inner {
            rounded4(SAMPLES[k - 1][c] + SAMPLES[k + 1][c] + SAMPLES[k - N][c] + SAMPLES[k + N][c])
        } else {
            SAMPLES[k][c]
        };
        row[3 + c] = (SAMPLES[k][c] - lum) as f32;
        row[6 + c] = p[at] as f32;
        if inner {
            row[9 + c] = rounded4(p[at - 1] + p[at + 1] + p[at - N] + p[at + N]) as f32;
            row[12 + c] =
                rounded4(p[at - N - 1] + p[at - N + 1] + p[at + N - 1] + p[at + N + 1]) as f32;
        }
    }
    row
}
// Ridge regression: one positive definite matrix and six right-hand
// sides give all three leave-self-out fits. Eliminate each output's
// own tentative center with the corresponding inverse column. The
// diagonal floor is positive even on nearly monochrome inputs.
unsafe fn learn_feedback(avg: &Means, stage: usize) -> Option<Weights> {
    let mut gram = [[f32x4_splat(0.); 5]; SF];
    for i in BITS..SPAN {
        let mut row = training(MAP[i] as usize, avg, stage);
        for c in 0..3 {
            row[SF + c] = if MASK[i] & PLANE[c] != 0 { 128. } else { -128. };
        }
        let v = core::mem::transmute::<[f32; GROUP_WIDTH], [v128; 6]>(row);
        for r in 0..SF {
            let a = f32x4_splat(row[r]);
            for j in 0..5 {
                gram[r][j] = f32x4_add(gram[r][j], f32x4_mul(a, v[j]))
            }
        }
    }
    let mut matrix = [[0f32; GROUP_WIDTH]; SF];
    for j in 0..SF {
        matrix[j][..20].copy_from_slice(&core::mem::transmute::<[v128; 5], [f32; 20]>(gram[j]));
        matrix[j][j] += 1200.;
    }
    for p in 0..3 {
        matrix[6 + p][SF + 3 + p] = 1.
    }
    for j in 0..SF {
        let a = matrix[j][j];
        if !a.is_finite() || a < 1. {
            return None;
        }
        let f = 1. / a;
        for k in j..SF + 6 {
            matrix[j][k] *= f
        }
        for i in 0..SF {
            if i != j {
                let u = matrix[i][j];
                for k in j..SF + 6 {
                    matrix[i][k] -= u * matrix[j][k]
                }
            }
        }
    }
    let mut out = [[0; SF]; 3];
    for p in 0..3 {
        let n = matrix[6 + p][SF + 3 + p];
        if !(n > 0.) {
            return None;
        }
        let f = matrix[6 + p][SF + p] / n;
        for j in 0..SF {
            if j == 6 + p {
                continue;
            }
            let c = matrix[j][SF + p] - f * matrix[j][SF + 3 + p];
            if !c.is_finite() {
                return None;
            }
            out[p][j] = (c * 256. + if c >= 0. { 0.5 } else { -0.5 }).clamp(-16384., 16384.) as i32;
        }
    }
    Some(out)
}

#[cfg(all(ft_full_scalar, not(ft_integer_kernel)))]
unsafe fn refine(avg: &Means, w: &Weights, stage: usize) {
    recover::direct_refine(avg, w, stage)
}
#[cfg(any(target_feature = "simd128", ft_integer_kernel))]
use kernels::refine;
unsafe fn try_feedback(avg: &Means, stage: usize) {
    let Some(w) = learn_feedback(avg, stage) else {
        return;
    };
    #[cfg(ft_full_scalar)]
    if stage + 1 != STEPS {
        refine(avg, &w, stage);
    }
    #[cfg(target_feature = "simd128")]
    refine(avg, &w, stage);
    FIXED = [[false; ROWS]; 3];
    // Every slot is either intact from the original decoder or the result of
    // all six independent corrections on this new projection. No combining
    // fixed rows from another attempt, exposure, part or session.
    for p in 0..3 {
        if (GOT | (SKIPPED >> (3 * BAND))) & (1 << p) != 0 {
            continue;
        }
        for r in 0..ROWS {
            let r = if ORIENT & (1 << BAND) == 0 {
                [4usize, 5, 2, 3, 0, 1][r]
            } else {
                r
            };
            let (ch, pos) = address(BAND, p, r);
            #[cfg(ft_full_scalar)]
            if stage + 1 == STEPS {
                feedback_row(avg, &w[ch], stage, ch, pos);
            }
            let row = pos * LENGTH..(pos + 1) * LENGTH;
            let data = &mut WORK[ch][row.clone()];
            if !correct(data) {
                break;
            }
            FIXED[ch][pos] = true;
            CORRECTED[ch][row].copy_from_slice(data);
        }
    }
    commit_slots();
}
unsafe fn feedback(avg: &Means) {
    if !SEEDED || SATURATED || GOT == 7 || SKIPPED >> (3 * BAND) & 7 != 0 {
        return;
    }
    let prior = GOT;
    ATTEMPT |= 1 << BAND;
    for stage in 0..STEPS {
        try_feedback(avg, stage & 1);
        if GOT == 7 {
            break;
        }
    }
    let added = (GOT & !prior) << (3 * BAND);
    RESCUED |= added;
    BOOSTED |= added;
}

const STEPS: usize = 2;

#[cfg(all(ft_full_scalar, not(ft_integer_kernel)))]
mod recover {
    use super::*;
    // Fixed point version of the reference feedback model. Only supported data
    // and pilot sites feed a following stage. The first/last row and first/last
    // column have no neighbours, matching the vector border mask exactly.
    pub(super) unsafe fn direct_refine(avg: &Means, w: &Weights, stage: usize) {
        let start = BAND * STRIP;
        let (prior, next) = SIGNS.split_at_mut(1);
        let (a, b) = if stage == 0 {
            (&prior[0], &mut next[0])
        } else {
            (&next[0], &mut prior[0])
        };
        for y in 0..M / 3 {
            let global = y + M / 3 * BAND;
            for x in 0..N {
                let k = start + y * N + x;
                let at = ORIGIN + y * N + x;
                if SUPPORT[k] == 0 {
                    for c in 0..3 {
                        b[c][at] = 0
                    }
                    continue;
                }
                let inner = x > 0 && x < N - 1 && y > 0 && y < M / 3 - 1;
                let mean = avg[global / 20 * TILES_X + x / 20];
                let mut features = [0i32; 15];
                for c in 0..3 {
                    let u = &a[c];
                    let v = &PIX[c];
                    let o = PAD + k;
                    features[c] = v[o] as i32 - mean[c];
                    features[6 + c] = u[at] as i32;
                    if inner {
                        features[3 + c] =
                            (v[o] - rounded4(v[o - 1] + v[o + 1] + v[o - N] + v[o + N])) as i32;
                        features[9 + c] =
                            rounded4(u[at - 1] + u[at + 1] + u[at - N] + u[at + N]) as i32;
                        features[12 + c] =
                            rounded4(u[at - N - 1] + u[at - N + 1] + u[at + N - 1] + u[at + N + 1])
                                as i32;
                    }
                }
                let pred = project_three!(w, features;0,1,2,3,4,5,6,7,8,9,10,11,12,13,14);
                FOUND[k] = scalar::decisions(pred);
                for p in 0..3 {
                    b[p][at] = (pred[p] >> 7).clamp(-96, 96) as i16;
                }
            }
        }
        scatter(0);
    }
}

// The final feedback pass is never a training source. Project just the
// next parity row of the next uncommitted slot, then run the same RS check.
// A failed row invalidates this attempt at this slot only. Other slots and
// the first feedback pass remain independent. A packet still needs *all*
// rows, the original address, CRC and the application-level validators.
#[cfg(ft_full_scalar)]
unsafe fn feedback_row(avg: &Means, w: &[i32; SF], stage: usize, ch: usize, row: usize) {
    let plane = PLANE[ch];
    let base = BAND * STRIP;
    let prior = &SIGNS[stage];
    let work = &mut WORK[ch][row * LENGTH..(row + 1) * LENGTH];
    for (col, dest) in work.iter_mut().enumerate() {
        let mut word = 0u8;
        for bit in 0..8 {
            let i = (col * ROWS + row) * 8 + bit;
            let k = MAP[i] as usize;
            let at = ORIGIN + k - base;
            let x = k % N;
            let inner = x > 0 && x < N - 1 && k >= base + N && k < base + STRIP - N;
            let mean = avg[LOCAL[BAND][i] as usize];
            let mut value = 0;
            for c in 0..3 {
                let u = &prior[c];
                let v = &PIX[c];
                let o = PAD + k;
                value += w[c] * (v[o] as i32 - mean[c]) + w[c + 6] * u[at] as i32;
                if inner {
                    let four = rounded4(v[o - 1] + v[o + 1] + v[o - N] + v[o + N]);
                    value += w[c + 3] * (v[o] - four) as i32;
                    value +=
                        w[c + 9] * rounded4(u[at - 1] + u[at + 1] + u[at - N] + u[at + N]) as i32;
                    value += w[c + 12]
                        * rounded4(u[at - 1 - N] + u[at + 1 - N] + u[at - 1 + N] + u[at + 1 + N])
                            as i32;
                }
            }
            word |= (((value >= 0) ^ (MASK[i] & plane != 0)) as u8) << bit;
        }
        *dest = word;
    }
}
