// Passive sighting of the existing FTP1/FTQ2 green header. No new cells,
// identifiers, camera buffers or unverified data escape from the decoder.
// These counters have no path to the RS, rank, ownership or receipt logic.
#[derive(Clone, Copy)]
struct Sight {
    contrast: u8,
    anchors: u8,
    phase: u8,
    pilots: u8,
    census: [u32; 3],
    quality: [u32; 3],
}
const UNSEEN: Sight = Sight {
    contrast: 0,
    anchors: 0,
    phase: 0,
    pilots: 0,
    census: [0; 3],
    quality: [0; 3],
};
static mut SIGHT: Sight = UNSEEN;
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_sight")]
pub unsafe fn sight() -> u32 {
    u32::from_le_bytes([SIGHT.phase, SIGHT.anchors, SIGHT.pilots, SIGHT.contrast])
}
// A band number is one-based. Zero means no internally consistent header,
// including an entirely omitted band. It is never inferred from a neighbour.
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_sight_order")]
pub unsafe fn sight_order(band: usize) -> u32 {
    SIGHT.census.get(band).copied().unwrap_or(0)
}
// Use the *already corrected* green systematic word of every spatial
// slot, even if its red/blue/second green word failed. A correction
// alone is never a receipt. FTQ2, FTP1, tile position and both 15-bit
// addresses must agree before exposing a one-based public screen index.
// The first 206 bytes include the complete diagnostic header at 0..32.
unsafe fn observe_header() {
    if SIGHT.census[BAND] != 0 {
        return;
    }
    for col in 0..3 {
        let word = 2 * col;
        if SKIPPED >> (BAND * 3 + col) & 1 != 0 || !FIXED[0][word] {
            continue;
        }
        let x = &CORRECTED[0][word * LENGTH..word * LENGTH + 32];
        let seq = u32::from_be_bytes([x[8], x[9], x[10], x[11]]);
        let index = seq.wrapping_mul(3).wrapping_add(col as u32) as u16 & 32767;
        if x[..4] == *b"FTP1"
            && x[12..16] == [70, 84, 81, 2]
            && seq % 3 == BAND as u32
            && index == u16::from_be_bytes([x[6], x[7]])
            && index == u16::from_be_bytes([x[30], x[31]]) & 32767
        {
            SIGHT.census[BAND] = 1 + (seq / 3) % 0x03ff_ffff;
            return;
        }
    }
}
// Luma differences are diagnostic only. Compare the same public grid
// coordinates after alignment, never hash the background or reuse raw
// values as evidence of global progress. Each active row has 96 probes.
static mut LAST_MARK: [[u32; 3]; 3] = [[0; 3]; 3];
static mut HAVE_MARK: u32 = 0;
static mut DELTA: u32 = 0;
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_sight_motion")]
pub unsafe fn sight_motion() -> u32 {
    DELTA
}
unsafe fn inspect_motion(f: Frame) {
    let mut measured = 0u32;
    for band in 0..3 {
        if SKIPPED >> (3 * band) & 7 == 7 {
            continue;
        }
        let mut delta = 0;
        for col in 0..3 {
            let mut mark = 0u32;
            for j in 0..32 {
                let at = SPREAD[j / 8][(j * 7) % 24] as usize + col * 16;
                let v = gray(SAMPLES[MAP2[band][at] as usize]);
                mark |= u32::from(v > f.t) << j;
            }
            delta += (mark ^ LAST_MARK[band][col]).count_ones();
            LAST_MARK[band][col] = mark;
        }
        if HAVE_MARK >> band & 1 != 0 {
            DELTA |= (1 + delta) << (8 * band);
        }
        measured |= 1 << band;
    }
    HAVE_MARK = measured;
}

// The pilots are fixed ink, independent of the payload. Report an entire
// band or no observation. Partial repeats and worker-only results do not
// acquire an invented zero error rate. Channel order is green, red, blue.
fn observe_pilots(wrong: [i32; 3]) {
    unsafe {
        if SKIPPED >> (3 * BAND) & 7 == 0 && ORIENT & (1 << BAND) == 0 {
            SIGHT.quality[BAND] =
                wrong[0] as u32 | ((wrong[1] as u32) << 7) | ((wrong[2] as u32) << 14);
        }
    }
}
unsafe fn observe_first(projected: bool) {
    if SIGHT.quality[BAND] & (1 << 30) != 0
        || SKIPPED >> (3 * BAND) & 7 != 0
        || ORIENT & (1 << BAND) != 0
    {
        return;
    }
    let mut packed = (1 << 30) | ((projected as u32) << 31);
    for column in 0..3 {
        for ch in 0..3 {
            if FIXED[ch][column * 2] && FIXED[ch][column * 2 + 1] {
                packed |= 1 << (21 + column * 3 + ch);
            }
        }
    }
    // A bit means the first pass corrected both codewords of a plane.
    // It is neither a confirmed packet nor credit towards transfer speed.
    SIGHT.quality[BAND] |= packed;
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_sight_quality")]
pub unsafe fn sight_quality(band: usize) -> u32 {
    SIGHT.quality.get(band).copied().unwrap_or_default()
}
