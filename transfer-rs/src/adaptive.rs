//! Optional offer from the local compressor. Screen cost is always computed
//! from the full envelope, including the codec marker, profile and tail.
use super::{segment_count, tricolor_screens};
use crate::protocol::{Plan, BLOCK};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Mode {
    Color,
    Mono,
    Stable,
    Tricolor,
}
impl Mode {
    pub(super) fn read(value: usize) -> Option<Self> {
        match value {
            0 => Some(Self::Color),
            1 => Some(Self::Mono),
            2 => Some(Self::Stable),
            3 => Some(Self::Tricolor),
            _ => None,
        }
    }

    pub(super) fn cost(self, plan: Plan, bytes: usize, overhead: usize) -> usize {
        match self {
            Self::Color => plan.screens,
            Self::Mono => plan.count,
            Self::Stable | Self::Tricolor => {
                // Exactly one data packet can have a truncated body; all
                // Cauchy rows are full length, even beside a short tail.
                let full = segment_count(overhead + BLOCK);
                let tail = segment_count(overhead + 1 + (bytes - 1) % BLOCK);
                let slots = (plan.count - 1) * full + tail;
                match self {
                    Self::Stable => slots,
                    _ if plan.count == 1 => short_screens(slots),
                    _ => tricolor_screens(slots),
                }
            }
        }
    }
}

pub(super) fn short_screens(total: usize) -> usize {
    // A static grid is safe only if all planes repeat the same slice.
    if total <= 1 {
        total
    } else {
        total.div_ceil(3).max(2)
    }
}

// Six slots carry five source slices and one repair. The first pair
// covers all six. Each column and both short sampling strides vary even
// when a handset samples only odd or only even exposures.
const SIX: [[usize; 3]; 23] = [
    [0, 1, 2],
    [3, 4, 5],
    [1, 5, 3],
    [5, 3, 2],
    [2, 0, 1],
    [0, 3, 5],
    [4, 0, 5],
    [4, 1, 2],
    [4, 2, 3],
    [5, 3, 0],
    [1, 2, 4],
    [2, 4, 3],
    [2, 5, 0],
    [3, 2, 0],
    [5, 4, 0],
    [0, 5, 3],
    [1, 5, 2],
    [2, 0, 4],
    [3, 4, 1],
    [4, 5, 1],
    [5, 3, 1],
    [3, 1, 0],
    [2, 1, 4],
];

pub(super) fn short_slots(index: usize, pass: usize, total: usize) -> Option<[usize; 3]> {
    let screens = short_screens(total);
    if index >= screens || total > 9 || total == 2 {
        return None;
    }
    let t = ((pass % SIX.len()) * screens + index) % SIX.len();
    if total == 3 {
        return Some(std::array::from_fn(|lane| (lane + t) % 3));
    }
    if total == 6 {
        return Some(SIX[t]);
    }
    // Keep the first exposures consecutive, then rotate the channel
    // carrying each slot. 23 is coprime to all tested strides 1..=19.
    Some(std::array::from_fn(|lane| {
        (3 * (t % screens) + (lane + t / screens) % 3) % total
    }))
}

// The worker owns the encoder and supplies a candidate for this exact
// prepare call. Validate its *container* without reserving a second
// decompressor. Receiver checks the expanded bytes against the original
// CRC and the part and file SHA-256 values before publishing anything.
pub(super) fn single_frame(frame: &[u8], expected: usize) -> bool {
    if frame.len() < 9 || !frame.starts_with(&[0x28, 0xb5, 0x2f, 0xfd]) {
        return false;
    }
    let flags = frame[4];
    if flags & 0x1f != 0 {
        // Same plain, dictionary-free, checksum-free frames as the bundled
        // encoder. Never accept a guessed content-length or codec fallback.
        return false;
    }
    let single = flags & 0x20 != 0;
    let mut pos = 5;
    let window = if single {
        expected
    } else {
        let wd = frame[pos];
        pos += 1;
        let log = 10 + (wd >> 3);
        if log > 25 {
            return false;
        }
        let base = 1usize << log;
        base + base / 8 * usize::from(wd & 7)
    };
    if window > 32 * 1024 * 1024 {
        return false;
    }
    let length_bytes = match flags >> 6 {
        0 => usize::from(single),
        1 => 2,
        2 => 4,
        _ => 8,
    };
    if length_bytes > 0 {
        let Some(v) = frame.get(pos..pos + length_bytes) else {
            return false;
        };
        let mut le = [0; 8];
        le[..length_bytes].copy_from_slice(v);
        let bias = if length_bytes == 2 { 256 } else { 0 };
        if u64::from_le_bytes(le).checked_add(bias) != Some(expected as u64) {
            return false;
        }
        pos += length_bytes;
    }
    let mut raw = 0;
    let mut compressed = false;
    loop {
        let Some(block) = frame.get(pos..pos + 3) else {
            return false;
        };
        let bits = u32::from_le_bytes([block[0], block[1], block[2], 0]);
        let n = (bits >> 3) as usize;
        if n > window.min(128 * 1024) {
            return false;
        }
        pos += 3;
        match (bits >> 1) & 3 {
            0 => {
                raw += n;
                pos += n;
            }
            1 => {
                raw += n;
                pos += 1;
            }
            2 if n > 0 => {
                compressed = true;
                pos += n;
            }
            _ => return false,
        }
        if raw > expected || pos > frame.len() {
            return false;
        }
        if bits & 1 != 0 {
            return pos == frame.len() && (compressed || raw == expected);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn short_cycle_recovers_from_any_fixed_stride_and_any_surviving_channel() {
        assert_eq!(short_slots(0, 0, 0), None);
        assert_eq!(short_slots(0, 0, 2), None);
        assert_eq!(short_slots(0, 0, 10), None);
        for n in [1, 3, 4, 5, 6, 7, 8, 9] {
            let len = short_screens(n);
            assert!(short_slots(len - 1, usize::MAX, n).is_some());
            assert_eq!(short_slots(len, 0, n), None);
            let read = |tick: usize| short_slots(tick % len, tick / len, n).unwrap();
            let mut first = 0u16;
            for t in 0..len {
                for v in read(t) {
                    first |= 1 << v;
                }
            }
            assert_eq!(first, (1 << n) - 1);
            let target = n.saturating_sub(1).max(1);
            for stride in 1..=19 {
                for phase in 0..23 {
                    for mask in 1u8..8 {
                        let mut seen = 0u16;
                        let bound = if n == 6 {
                            match mask.count_ones() {
                                1 => 14,
                                2 => 6,
                                _ => 4,
                            }
                        } else {
                            23
                        };
                        for i in 0..bound {
                            let row = read(phase + stride * i);
                            assert_eq!(row, read(phase + stride * i + 23));
                            for (lane, slot) in row.into_iter().enumerate() {
                                assert!(slot < n);
                                if (1 << lane) & mask != 0 {
                                    seen |= 1 << slot;
                                }
                            }
                            if seen.count_ones() as usize >= target {
                                break;
                            }
                        }
                        assert!(seen.count_ones() as usize >= target);
                    }
                }
            }
        }
        assert_eq!(short_screens(6), 2);
        assert_eq!(short_slots(0, 0, 6), Some([0, 1, 2]));
        assert_eq!(short_slots(1, 0, 6), Some([3, 4, 5]));
        assert_eq!(short_slots(0, 1, 6), Some([1, 5, 3]));
    }

    #[test]
    fn reject_truncation_dictionaries_oversize_windows_bad_lengths_and_trailing_bytes() {
        let a = [0x28, 0xb5, 0x2f, 0xfd, 0, 0x58, 0x03, 0x20, 0, 0x55]; // 1024 repeated bytes
        assert!(single_frame(&a, 1024));
        for i in 0..a.len() {
            assert!(!single_frame(&a[..i], 1024));
        }
        assert!(!single_frame(&a, 1023));
        assert!(!single_frame(&[a, a].concat(), 2048));
        for (pos, v) in [
            (0, 0),
            (4, 1),
            (4, 4),
            (4, 8),
            (4, 16),
            (5, 0xff),
            (6, 7),
            (6, 2),
            (6, 1),
        ] {
            let mut test = a;
            test[pos] = v;
            assert!(!single_frame(&test, 1024));
        }
        let explicit = [0x28, 0xb5, 0x2f, 0xfd, 0x60, 0, 3, 3, 0x20, 0, 0x55];
        assert!(single_frame(&explicit, 1024));
        assert!(!single_frame(&explicit, 1025));
    }
}
