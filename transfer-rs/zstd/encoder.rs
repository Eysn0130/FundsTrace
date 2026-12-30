//! One file per isolated, non-reentrant wasm32 worker instance.
//! Rust controls the frame budget, buffer ownership and compression policy.
#![no_std]
use core::arch::wasm32::{memory_grow, memory_size};

const MIB: usize = 1024 * 1024;
const FILE_LIMIT: usize = 32 * MIB;
const WIRE_LIMIT: usize = 15 * MIB;
const WORKSPACE_LIMIT: usize = 32 * MIB;
const WINDOW_LOG: u32 = 21;
// Zstd can need temporary output room before finalizing a compressed block.
// Allow one 128 KiB block plus overhead. The result still has to fit the
// original wire budget, even when the extra workspace made encoding succeed.
const BLOCK_SLACK: usize = 129 * 1024;

extern "C" {
    static __heap_base: u8;
    fn zstd_workspace(level: i32, window_log: u32) -> usize;
    fn zstd_encode(
        work: usize,
        space: usize,
        src: usize,
        len: usize,
        dst: usize,
        limit: usize,
        level: i32,
        window_log: u32,
    ) -> i32;
}

// Only this worker can enter the exports. Neither the WASM nor the linked
// C code imports callbacks. No allocator owns memory past __heap_base.
static mut RESERVED: usize = 0;
static mut OCCUPIED: usize = 0;
static mut LENGTH: usize = 0;
static mut STATUS: i32 = 0;

fn base() -> usize {
    core::ptr::addr_of!(__heap_base) as usize
}
fn reserve(bytes: usize) -> bool {
    let pages = (base() + bytes + 65535) / 65536;
    let current = memory_size::<0>();
    if pages > current && memory_grow::<0>(pages - current) == usize::MAX {
        return false;
    }
    unsafe {
        OCCUPIED = bytes;
    }
    true
}
fn reject(code: i32) -> usize {
    unsafe {
        LENGTH = 0;
        STATUS = code;
    }
    0
}

#[no_mangle]
pub extern "C" fn clear() {
    unsafe {
        if OCCUPIED != 0 {
            core::ptr::write_bytes(base() as *mut u8, 0, OCCUPIED);
        }
        RESERVED = 0;
        OCCUPIED = 0;
    }
    reject(0);
}
#[no_mangle]
pub extern "C" fn input(bytes: usize) -> usize {
    clear();
    if bytes == 0 || bytes > FILE_LIMIT {
        return reject(-1);
    }
    if !reserve(bytes) {
        return reject(-2);
    }
    unsafe {
        RESERVED = bytes;
    }
    base()
}
#[no_mangle]
pub extern "C" fn encode(bytes: usize, requested_level: i32) -> usize {
    if bytes == 0 || bytes > FILE_LIMIT || bytes != unsafe { RESERVED } {
        return reject(-1);
    }
    unsafe {
        RESERVED = 0;
    }
    if bytes < 4096 && !cfg!(optical) {
        return reject(0);
    }
    // Even a small byte saving can remove a QR screen. The optical
    // engine compares the complete plans, including the longer header.
    let limit = if cfg!(optical) {
        (bytes - 1).min(WIRE_LIMIT)
    } else if bytes > WIRE_LIMIT {
        WIRE_LIMIT
    } else {
        bytes - 1024.max((bytes * 3 + 99) / 100)
    };
    // Level 18 is reserved for offscreen precomputation. Bound both tables
    // explicitly in encoder.c. Online jobs retain their original limits.
    let level = match requested_level {
        6 => 6,
        18 if cfg!(optical) => 18,
        _ => 9,
    };
    let window = if level == 18 { 23 } else { WINDOW_LOG };
    let space = unsafe { zstd_workspace(level, window) };
    if space == 0 || space > WORKSPACE_LIMIT {
        return reject(-3);
    }
    let src = base();
    let dst = src + bytes;
    let capacity = limit + BLOCK_SLACK;
    let work = (dst + capacity + 15) & !15;
    if !reserve(work - src + space) {
        return reject(-2);
    }
    // Non-overlapping, bounded memory. A short destination is a normal
    // no-benefit outcome and never yields an incomplete compressed stream.
    let actual = unsafe { zstd_encode(work, space, src, bytes, dst, capacity, level, window) };
    if actual < 0 || actual as usize > capacity {
        return reject(-3);
    }
    if actual == 0 || actual as usize > limit {
        return reject(0);
    }
    unsafe {
        LENGTH = actual as usize;
        STATUS = 1;
    }
    dst
}
#[no_mangle]
pub extern "C" fn size() -> usize {
    unsafe { LENGTH }
}
#[no_mangle]
pub extern "C" fn status() -> i32 {
    unsafe { STATUS }
}
