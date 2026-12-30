// One preceding, partially verified 173-cell exposure only. This cache contains
// rectified module colours, not a camera frame. It never advances the decoder
// by itself and cannot be used to sign off a layer from a different ordinal.
static mut PREVIOUS: [[i16; 3]; N * N] = [[0; 3]; N * N];
static mut ANCHOR: [u8; PART] = [0; PART];
static mut PENDING: bool = false;
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_clear_pair")]
pub unsafe fn clear_pair() {
    if PENDING {
        PREVIOUS.fill([0; 3]);
        ANCHOR.fill(0);
        PENDING = false;
    }
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_after_partial")]
pub unsafe fn after_partial(width: usize, height: usize) -> u32 {
    decode_internal(width, height, false, true)
}
fn ftq_anchor(a: &[u8], lane: usize) -> bool {
    let n = u16::from_be_bytes([a[4], a[5]]) as usize;
    let label = a[36] as usize;
    let profile = if a[30] & 128 != 0 { 34 } else { 0 };
    let slot = u16::from_be_bytes([a[6], a[7]]);
    label > 0
        && n == 25 + label + profile + 1728 + 4
        && n <= 1911
        && slot == (u16::from_be_bytes([a[30], a[31]]) & 32767)
        && a[..4] == *b"FTP1"
        && (a[12..16] == *b"FTQ\x01" || (a[12..16] == *b"FTQ\x03" && label == 120 && a[37..40]==*b"FT8"))
        && (u16::from_be_bytes([a[6], a[7]]) as u32)
            == ((u32::from_be_bytes([a[8], a[9], a[10], a[11]]) & 32767) * 3 + lane as u32) & 32767
        && crc(&a[12..8 + n]) == u32::from_be_bytes([a[8 + n], a[9 + n], a[10 + n], a[11 + n]])
        && crc(&a[..PART - 4])
            == u32::from_be_bytes([a[PART - 4], a[PART - 3], a[PART - 2], a[PART - 1]])
}
unsafe fn fold_exposure(mask: u32, join: bool) -> u32 {
    if mask == 7 || mask & 1 == 0 || LEN != CAP || !ftq_anchor(&BYTES[..PART], 0) {
        clear_pair();
        return mask;
    }
    // Refuse fusion of rolling exposures that already contain more
    // than one valid order. Keep the ordinary independently verified slots.
    for p in 1..3 {
        if (mask & (1 << p)) != 0 && BYTES[p * PART + 8..p * PART + 12] != BYTES[8..12] {
            clear_pair();
            return mask;
        }
    }
    if !join || !PENDING || BYTES[..PART] != ANCHOR[..] {
        ANCHOR.copy_from_slice(&BYTES[..PART]);
        PREVIOUS.copy_from_slice(&SAMPLES);
        PENDING = true;
        return mask;
    }
    // Only combine exposures whose independently recovered green codeword
    // agrees byte-for-byte (including part, ordinal, equation, and CRC).
    for (a, b) in SAMPLES.iter_mut().zip(PREVIOUS.iter()) {
        for j in 0..3 {
            a[j] = (a[j] + b[j] + 1) >> 1;
        }
    }
    clear_pair();
    DIAG |= 1 << 10;
    let avg = means();
    unmix(mask, &avg);
    let combined = unpack(mask);
    let mut accepted = mask;
    for p in 1..3 {
        if (combined ^ mask) & (1 << p) == 0 {
            continue;
        }
        let at = p * PART;
        let lane = &BYTES[at..at + PART];
        let end = 37 + BYTES[36] as usize + if BYTES[30] & 128 != 0 { 34 } else { 0 };
        if ftq_anchor(lane, p)
            && lane[4..6] == BYTES[4..6]
            && (lane[30] & 128) == (BYTES[30] & 128)
            && lane[8..12] == BYTES[8..12]
            && lane[16..30] == BYTES[16..30]
            && lane[32..end] == BYTES[32..end]
        {
            accepted |= 1 << p;
        } else {
            BYTES[at..at + PART].fill(0);
        }
    }
    DIAG |= (accepted ^ mask) << 11;
    accepted
}
