// Per-band colour response only. The independent slot CRCs, RS words
// and host validation must still succeed on the current exposure.
#[derive(Clone, Copy)]
struct Model {
    coeff: Coeff,
    age: u8,
}
const EMPTY: Model = Model {
    coeff: [[0; FEATURES]; 3],
    age: 0,
};
static mut MODEL: [Model; BANDS] = [EMPTY; BANDS];
static mut SIZE: (usize, usize) = (0, 0);
static mut TRAINED: u32 = 0;

static mut REUSE: u32 = 0;
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_prediction")]
pub fn prediction() -> u32 {
    unsafe { REUSE }
}
unsafe fn retire_models() {
    SIZE = (0, 0);
    MODEL = [EMPTY; BANDS];
    TRAINED = 0;
    REUSE = 0;
}
unsafe fn begin_exposure(flags: u32, w: usize, h: usize) -> u32 {
    if flags == 0 || SIZE != (w, h) {
        retire_models();
        SIZE = (w, h);
    }
    let mut trust = 0;
    for b in 0..BANDS {
        if flags >> (3 * b) & 7 == 7 && TRAINED >> b & 1 != 0 && MODEL[b].age < 4 {
            trust |= 1 << b
        } else {
            MODEL[b] = EMPTY;
        }
    }
    TRAINED = 0;
    REUSE = 0;
    trust
}
// The affine response comes from known pilots only. Test 72 distributed
// pilots from this exposure. The threshold never validates a packet.
unsafe fn probe(avg: &Means, confirmed: bool) -> (bool, bool) {
    let mut wrong = [0; 3];
    let mut weak = [0; 3];
    for sample in 0..72 {
        let i = BITS + sample * 5;
        let k = MAP[i] as usize;
        let c = SAMPLES[k];
        let mean = avg[LOCAL[BAND][i] as usize];
        for p in 0..3 {
            let j = [1, 0, 2][p];
            if (c[j] as i32 >= mean[j]) != (MASK[i] & PLANE[p] != 0) {
                wrong[p] += 1
            }
        }
        if confirmed {
            let x = features(k, avg);
            for p in 0..3 {
                let mut z = 0;
                for j in 0..FEATURES {
                    z += MODEL[BAND].coeff[p][j] * x[j];
                }
                if MASK[i] & PLANE[p] == 0 {
                    z = -z;
                }
                if z < 8000 {
                    weak[p] += 1;
                }
            }
        }
    }
    observe_pilots(wrong);
    (
        wrong.iter().all(|v| *v >= 2),
        confirmed && weak.iter().all(|n| *n == 0),
    )
}
// Only the first row of each three-row run is tested. If even one
// succeeds, use the ordinary hard-decision path (with its original priority).
unsafe fn any_hard(avg: &Means) -> bool {
    let mut chroma = 0;
    for i in BITS..SPAN {
        let c = SAMPLES[MAP[i] as usize];
        chroma += (c[0] - c[1]).abs() as i32 + (c[2] - c[1]).abs() as i32;
    }
    if chroma <= 384 * 22 {
        return true;
    }
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    hard_raster(avg);
    for r in [0, 2, 4] {
        #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
        for k in 0..LENGTH {
            classify_byte(0, avg, 0, k * ROWS + r);
        }
        #[cfg(any(target_feature = "simd128", ft_full_scalar))]
        for i in r * LENGTH..r * LENGTH + LENGTH {
            let v = gather_word(&PICKS[BAND][i]);
            WORK[0][i] = pack_plane_byte(v >> 1);
            WORK[1][i] = pack_plane_byte(v >> 2);
            WORK[2][i] = pack_plane_byte(v);
        }
        for ch in 0..3 {
            if correct(&mut WORK[ch][r * LENGTH..(r + 1) * LENGTH]) {
                return true;
            }
        }
    }
    false
}
// A previous response is speculative. It can only commit three complete
// slots verified in this exposure. On failure, reset all row-valid bits
// and restore the ordinary solver. A *new* fit is already the reference
// solver's mask-0 result if neither hard decisions nor luma can help.
unsafe fn project_first(avg: &Means, confirmed: bool) -> Option<u32> {
    let (difficult, reuse) = probe(avg, confirmed);
    if !difficult {
        return None;
    }
    let base = [[0; 3]; TILES];
    if reuse {
        MODEL[BAND].age += 1;
        REUSE |= 1 << BAND;
    } else {
        MODEL[BAND] = Model {
            coeff: estimate(avg, 0, &base),
            age: 0,
        };
    }
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    if !reuse && ELIGIBLE {
        FIT = Some(MODEL[BAND].coeff);
    }
    apply_coeff(0, avg, &base, MODEL[BAND].coeff);
    let got = unpack(0);
    observe_first(true);
    if got == 7 && GOT == 7 {
        TRAINED |= 1 << BAND;
        REUSE |= 1 << (BAND + 8);
        DIAG |= 7 << 3;
        return Some(7);
    }
    if !reuse {
        let raw = WORK;
        if !any_hard(avg) {
            WORK = raw;
            return Some(got);
        }
    }
    FIXED = [[false; ROWS]; 3];
    GOT = 0;
    BYTES.fill(0);
    None
}
