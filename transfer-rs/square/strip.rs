// A point-in-time copy of the middle raster plus both stencil halos.
// Only public image buffers cross the host boundary. No pointers are shared.
const CENTER: u32 = 56;
const ASK: u32 = 0x36525453;
const ANSWER: u32 = 0x36525341;
const SH: usize = 32;
const STATE: usize = 128;
const HALO: usize = N * 2;
const CURRENT: usize = STRIP + 2 * HALO;
const MIN_JOB: usize = SH + STATE + CURRENT * 3 + 4;
const FULL_JOB: usize = MIN_JOB + STRIP * 3;
const REPLY: usize = SH + STATE + CAP + 4;
const _: () = assert!(FULL_JOB <= 132000 && REPLY <= 7000);

#[derive(Clone, Copy)]
struct Job {
    id: u32,
    check: u32,
    trust: u32,
    refs: u32,
    len: usize,
    edges: Option<u32>,
}
static mut ACTIVE_JOB: Option<Job> = None;
static mut SPLIT_REQUEST: bool = false;
static mut SPLIT_INIT: bool = false;
static mut NEXT_FRAME: u32 = 0;
unsafe fn end_split() {
    ACTIVE_JOB = None;
    SPLIT_REQUEST = false;
    NEXT_FRAME = NEXT_FRAME.wrapping_add(1);
}
#[inline(always)]
unsafe fn put32(at: usize, v: u32) {
    IMAGE[at..at + 4].copy_from_slice(&v.to_le_bytes());
}
#[inline(always)]
unsafe fn get32(at: usize) -> u32 {
    u32::from_le_bytes(IMAGE[at..at + 4].try_into().unwrap())
}

unsafe fn write_model() {
    let mut at = SH;
    for p in MODEL[1].coeff {
        for v in p {
            IMAGE[at..at + 2].copy_from_slice(&(v as i16).to_le_bytes());
            at += 2
        }
    }
    IMAGE[at] = MODEL[1].age;
    IMAGE[at + 1] = 0;
}
unsafe fn read_model() -> Option<Model> {
    let mut at = SH;
    let mut m = EMPTY;
    for p in &mut m.coeff {
        for v in p {
            let z = i16::from_le_bytes([IMAGE[at], IMAGE[at + 1]]) as i32;
            if !(-8192..=8192).contains(&z) {
                return None;
            }
            *v = z;
            at += 2;
        }
    }
    m.age = IMAGE[at];
    if m.age > 4 || IMAGE[at + 1] != 0 {
        return None;
    }
    Some(m)
}
unsafe fn pack_plane(src: &[i16], at: usize) {
    let mut i = 0;
    while i + 16 <= src.len() {
        let p = src.as_ptr().add(i);
        let q = u8x16_narrow_i16x8(v128_load(p.cast()), v128_load(p.add(8).cast()));
        v128_store(IMAGE.as_mut_ptr().add(at + i).cast(), q);
        i += 16;
    }
    for j in i..src.len() {
        IMAGE[at + j] = src[j] as u8
    }
}
unsafe fn load_plane(dst: &mut [i16], at: usize) {
    let mut i = 0;
    while i + 8 <= dst.len() {
        let q = i16x8_load_extend_u8x8(IMAGE.as_ptr().add(at + i));
        v128_store(dst.as_mut_ptr().add(i).cast(), q);
        i += 8;
    }
    for j in i..dst.len() {
        dst[j] = IMAGE[at + j] as i16
    }
}
unsafe fn begin_split(trust: u32, refs: u32) {
    NEXT_FRAME = NEXT_FRAME.wrapping_add(1);
    let old = refs & CENTER == CENTER;
    let len = if old { FULL_JOB } else { MIN_JOB };
    IMAGE[..SH].fill(0);
    put32(0, ASK);
    put32(4, NEXT_FRAME);
    put32(8, trust & 2);
    put32(12, if old { CENTER } else { 0 });
    write_model();
    let first = PAD + STRIP - HALO;
    for c in 0..3 {
        pack_plane(&PIX[c][first..first + CURRENT], SH + STATE + CURRENT * c);
        if old {
            pack_plane(&OLD[c][STRIP..2 * STRIP], MIN_JOB - 4 + c * STRIP);
        }
    }
    let check = strip_crc(&IMAGE[..len - 4]);
    put32(len - 4, check);
    ACTIVE_JOB = Some(Job {
        id: NEXT_FRAME,
        check,
        trust,
        refs,
        len,
        edges: None,
    });
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_prepare_lanes")]
pub unsafe fn prepare_lanes(w: usize, h: usize, verified: u32) -> i32 {
    SPLIT_REQUEST = true;
    let mask = after_verified(w, h, verified);
    SPLIT_REQUEST = false;
    if let Some(j) = ACTIVE_JOB {
        -(j.len as i32)
    } else {
        mask as i32
    }
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_solve_edges")]
pub unsafe fn solve_edges() -> u32 {
    let Some(mut job) = ACTIVE_JOB else { return 0 };
    if let Some(done) = job.edges {
        return done;
    }
    let result = solve_bands(job.trust, job.refs, 5);
    job.edges = Some(result);
    ACTIVE_JOB = Some(job);
    result
}
// On the worker each accepted request carries all relevant prior state.
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_solve_strip")]
pub unsafe fn solve_strip(n: usize) -> usize {
    if !SPLIT_INIT || ACTIVE_JOB.is_some() || !(n == MIN_JOB || n == FULL_JOB) {
        return 0;
    }
    let check = get32(n - 4);
    if get32(0) != ASK
        || check != strip_crc(&IMAGE[..n - 4])
        || IMAGE[16..SH].iter().any(|&v| v != 0)
    {
        return 0;
    }
    let id = get32(4);
    let trust = get32(8);
    let refs = get32(12);
    if trust & !2 != 0 || refs != (if n == FULL_JOB { CENTER } else { 0 }) {
        return 0;
    }
    let Some(model) = read_model() else { return 0 };
    if trust != 0 && model.age >= 4 {
        return 0;
    }
    retire_models();
    MODEL[1] = model;
    SKIPPED = 0;
    SIGHT = UNSEEN;
    RESCUED = 0;
    BOOSTED = 0;
    ATTEMPT = 0;
    SATURATED = false;
    DIAG = 0;
    LEN = 0;
    PAIR.fill(0);
    let first = STRIP - HALO;
    for c in 0..3 {
        load_plane(
            &mut PIX[c][PAD + first..PAD + first + CURRENT],
            SH + STATE + CURRENT * c,
        );
        if refs != 0 {
            load_plane(&mut OLD[c][STRIP..2 * STRIP], MIN_JOB - 4 + c * STRIP);
        }
    }
    // Interleave eight R/G/B samples into the same 24 signed words as
    // the scalar fallback. No operation crosses the two-row halo.
    let mut i = first;
    while i + 8 <= first + CURRENT {
        let at = PAD + i;
        let r = v128_load(PIX[0].as_ptr().add(at).cast());
        let g = v128_load(PIX[1].as_ptr().add(at).cast());
        let b = v128_load(PIX[2].as_ptr().add(at).cast());
        let low = i16x8_shuffle::<0, 8, 1, 9, 2, 10, 0, 0>(r, g);
        let mid = i16x8_shuffle::<3, 11, 4, 12, 5, 13, 0, 0>(r, g);
        let high = i16x8_shuffle::<13, 6, 14, 7, 15, 0, 0, 0>(r, g);
        let out = SAMPLES.as_mut_ptr().add(i).cast::<v128>();
        v128_store(out, i16x8_shuffle::<0, 1, 8, 2, 3, 9, 4, 5>(low, b));
        v128_store(
            out.add(1),
            i16x8_shuffle::<10, 0, 1, 11, 2, 3, 12, 4>(mid, b),
        );
        v128_store(
            out.add(2),
            i16x8_shuffle::<0, 13, 1, 2, 14, 3, 4, 15>(high, b),
        );
        i += 8;
    }
    for i in i..first + CURRENT {
        SAMPLES[i] = [PIX[0][PAD + i], PIX[1][PAD + i], PIX[2][PAD + i]];
    }
    let mask = solve_bands(trust, refs, 2);
    put32(0, ANSWER);
    put32(4, id);
    put32(8, check);
    put32(12, mask);
    // Pilot-only recoveries do not require an earlier verified exposure.
    // Keep them disjoint from temporal recoveries even across the bridge.
    put32(16, RESCUED | (BOOSTED << 16));
    put32(20, TRAINED);
    put32(24, REUSE);
    put32(28, (DIAG & 63) | (SIGHT.census[1] << 6));
    write_model();
    IMAGE[SH + STATE..REPLY - 4].copy_from_slice(&PAIR[CAP..2 * CAP]);
    put32(REPLY - 4, strip_crc(&IMAGE[..REPLY - 4]));
    REPLY
}
unsafe fn accept_reply(job: Job, n: usize) -> Option<u32> {
    if n != REPLY
        || get32(0) != ANSWER
        || get32(4) != job.id
        || get32(8) != job.check
        || get32(n - 4) != strip_crc(&IMAGE[..n - 4])
    {
        return None;
    }
    let mask = get32(12);
    let rescued = get32(16) & 0xffff;
    let boosted = get32(16) >> 16;
    let trained = get32(20);
    let reuse = get32(24);
    let diag = get32(28) & 63;
    let screen = get32(28) >> 6;
    if mask & !CENTER != 0
        || rescued & !mask != 0
        || trained & !2 != 0
        || reuse & !514 != 0
        || diag & !63 != 0
        || (trained != 0 && mask != CENTER)
        || trained != reuse >> 8
        || reuse & 2 & !job.trust != 0
        || boosted & !rescued != 0
        || (rescued & !boosted != 0 && job.refs & CENTER != CENTER)
    {
        return None;
    }
    let model = read_model()?;
    let payload = &IMAGE[SH + STATE..REPLY - 4];
    for c in 0..3 {
        if mask & (8 << c) == 0 && payload[c * PART..(c + 1) * PART].iter().any(|&v| v != 0) {
            return None;
        }
    }
    MODEL[1] = model;
    TRAINED |= trained;
    REUSE |= reuse;
    DIAG |= diag;
    SIGHT.census[1] = screen;
    RESCUED |= rescued;
    BOOSTED |= boosted;
    PAIR[CAP..2 * CAP].copy_from_slice(payload);
    Some(mask)
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_join_strip")]
pub unsafe fn join_strip(n: usize) -> u32 {
    if ACTIVE_JOB.is_none() {
        return 0;
    }
    let edges = solve_edges();
    let job = ACTIVE_JOB.take().unwrap();
    let mid = accept_reply(job, n).unwrap_or_else(|| solve_bands(job.trust, job.refs, 2));
    let mask = edges | mid;
    BYTES.fill(0);
    LEN = if mask != 0 { TOTAL } else { 0 };
    mask
}

// Same IEEE CRC as the scalar implementation. Derive the per-position
// contributions once and process each group in little-endian order.
static mut STRIP_CRC: [[u32; 256]; 8] = [[0; 256]; 8];
unsafe fn init_strip_crc() {
    STRIP_CRC[0] = CRC_TABLE;
    for n in 1..8 {
        for j in 0..256 {
            let c = STRIP_CRC[n - 1][j];
            STRIP_CRC[n][j] = (c >> 8) ^ CRC_TABLE[c as u8 as usize];
        }
    }
}
unsafe fn strip_crc(src: &[u8]) -> u32 {
    let mut c = u32::MAX;
    let mut groups = src.chunks_exact(8);
    for g in groups.by_ref() {
        let q = (u32::from_le_bytes(g[..4].try_into().unwrap()) ^ c).to_le_bytes();
        c = STRIP_CRC[7][q[0] as usize]
            ^ STRIP_CRC[6][q[1] as usize]
            ^ STRIP_CRC[5][q[2] as usize]
            ^ STRIP_CRC[4][q[3] as usize]
            ^ STRIP_CRC[3][g[4] as usize]
            ^ STRIP_CRC[2][g[5] as usize]
            ^ STRIP_CRC[1][g[6] as usize]
            ^ STRIP_CRC[0][g[7] as usize];
    }
    for x in groups.remainder() {
        c = (c >> 8) ^ CRC_TABLE[(c as u8 ^ *x) as usize];
    }
    !c
}
