//! FTQ3 multiplexes bounded windows over a single compressed volume. A
//! display slot addresses one equation; it cannot complete an adjacent
//! window. Only the final source block can contain implicit padding.
use super::{encode_inner, push_inner, Block, Window, BUF, LIMIT};

const MAX: usize = (15 * 1024 * 1024usize).div_ceil(1728);
const GROUPS: usize = MAX.div_ceil(LIMIT);
const _: () = assert!(MAX == 9103 && GROUPS == 8);
static mut WINDOWS: [Window; GROUPS] = [Window::EMPTY; GROUPS];
static mut DATA: [Block; MAX] = [[0; 216]; MAX];
static mut TOTAL: usize = 0;
static mut COUNT: usize = 0;
static mut GROUP_COUNT: usize = 0;

#[no_mangle]
pub fn abi() -> u32 {
    0x46545133
}

#[no_mangle]
pub fn data() -> *mut u8 {
    core::ptr::addr_of_mut!(DATA).cast()
}

// Each instance has one JS owner. These entry points are synchronous, have
// no imports or host callbacks, and the linear memory cannot be shared.
// A failed reset is also a release. The entire prior active range is scrubbed.
#[no_mangle]
pub unsafe fn reset(k: usize, seed: u32) -> usize {
    DATA[..TOTAL].fill([0; 216]);
    for w in &mut WINDOWS[..GROUP_COUNT] {
        w.clear();
    }
    BUF.fill(0);
    COUNT = 0;
    TOTAL = 0;
    GROUP_COUNT = 0;
    if k == 0 || k > MAX {
        return 0;
    }
    TOTAL = k;
    let n = k.div_ceil(LIMIT);
    GROUP_COUNT = n;
    for (group, w) in WINDOWS[..n].iter_mut().enumerate() {
        w.k = k / n + usize::from(group < k % n);
        w.seed = seed ^ ((group as u32 + 1).wrapping_mul(0x9e3779b9));
    }
    k
}

// In n screens every colour visits every window exactly once. Rotate
// between pairs of rounds to avoid locking one window to dropped frames.
// Only the row containing the source/repair boundary needs natural order,
// so the longer windows always receive their last systematic symbol first.
fn locate(i: usize, k: usize, n: usize) -> Option<(usize, usize, usize)> {
    if n == 0 || i >= 32768 {
        return None;
    }
    let round = i / (3 * n);
    let (group, row) = if round == k / (3 * n) && k % (3 * n) != 0 {
        (i % n, i / n)
    } else {
        let phase = (super::mix((round / 2) as u32) as usize % n) + (1 - n % 2) * (round % 2);
        ((i / 3 + i % 3 + phase) % n, round * 3 + i % 3)
    };
    Some((group, group * (k / n) + group.min(k % n), row))
}

#[no_mangle]
pub unsafe fn encode(i: usize) -> usize {
    let Some((g, start, row)) = locate(i, TOTAL, GROUP_COUNT) else {
        return 0;
    };
    let win = &WINDOWS[g];
    encode_inner(win, row, &DATA[start..start + win.k], &mut BUF)
}

#[no_mangle]
pub unsafe fn push(i: usize) -> i32 {
    let Some((g, start, row)) = locate(i, TOTAL, GROUP_COUNT) else {
        return -1;
    };
    let win = &mut WINDOWS[g];
    // Surplus equations from complete windows do not increase rank.
    if win.count == win.k {
        return COUNT as i32;
    }
    let before = win.count;
    let end = start + win.k;
    let n = push_inner(win, row, &mut DATA[start..end], &mut BUF);
    if n < 0 {
        return -1;
    }
    COUNT += win.count - before;
    COUNT as i32
}
