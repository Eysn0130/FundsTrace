// FTQ1 / FTQ2 / FTQ3. Bounded systematic binary erasure code. One instance, one owner.
// The row generator is only a reproducible packet schedule, never a secret.
#![no_std]
#![allow(static_mut_refs)]
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}
// Size the arena at compile time. The accelerator
// rejects a different ABI before exposing its memory to the host.
const SQUARE: bool = cfg!(feature = "square");
const LIMIT: usize = if SQUARE { 1984 } else { 1152 };
const _: () = assert!(LIMIT % 64 == 0);
const WORDS: usize = if SQUARE { 1024 / 8 } else { 1728 / 8 };
const MASK: usize = LIMIT / 64;
type Block = [u64; WORDS];
type Coeff = [u64; MASK];
#[cfg(feature = "volume")]
mod volume;
#[cfg(not(feature = "volume"))]
static mut DATA: [Block; LIMIT] = [[0; WORDS]; LIMIT];
#[cfg(not(feature = "volume"))]
static mut PRIMARY: Window = Window::EMPTY;
static mut BUF: [u64; CLASSIC] = [0; CLASSIC];
// One bounded reduced basis per window. A clear mixed bit denotes a unit
// vector. Multiple windows never alias one another or share a pivot.
#[derive(Clone, Copy)]
struct Window {
    k: usize,
    count: usize,
    seed: u32,
    repairs: bool,
    occupied: Coeff,
    mixed: Coeff,
    basis: [Coeff; LIMIT],
}
impl Window {
    const EMPTY: Self = Self {
        k: 0,
        count: 0,
        seed: 0,
        repairs: false,
        occupied: [0; MASK],
        mixed: [0; MASK],
        basis: [[0; MASK]; LIMIT],
    };
    fn clear(&mut self) {
        self.basis[..self.k].fill([0; MASK]);
        self.occupied.fill(0);
        self.mixed.fill(0);
        self.k = 0;
        self.count = 0;
        self.seed = 0;
        self.repairs = false;
    }
}
// The combined receiver is a single-owner arena. Protocol selection is
// explicit, never inferred from the payload size. In-flight bases cannot
// be reinterpreted. Returning the arena requires a complete reset first.
#[cfg(not(feature = "volume"))]
const FTQ1: u32 = 0x46545131;
#[cfg(not(feature = "volume"))]
const FTQ2: u32 = 0x46545132;
const CLASSIC: usize = 1728 / 8;
const TILE: usize = 1024 / 8;
const _: () = assert!(CLASSIC % 8 == 0 && TILE % 8 == 0 && LIMIT * WORDS >= 1152 * CLASSIC);
#[cfg(not(feature = "volume"))]
static mut ACTIVE: u32 = if SQUARE { FTQ2 } else { FTQ1 };
#[cfg(not(feature = "volume"))]
#[no_mangle]
pub fn abi() -> u32 {
    // WASM is synchronous and not shared between agents.
    unsafe { ACTIVE }
}
#[cfg(feature = "square")]
#[no_mangle]
pub unsafe fn select_wire(request: u32) -> u32 {
    if PRIMARY.k != 0 || PRIMARY.count != 0 || !matches!(request, FTQ1 | FTQ2) {
        return 0;
    }
    ACTIVE = request;
    request
}

#[cfg(not(feature = "volume"))]
#[inline(always)]
unsafe fn max_k() -> usize {
    if SQUARE && ACTIVE == FTQ2 {
        LIMIT
    } else {
        1152
    }
}
#[cfg(not(feature = "volume"))]
#[inline(always)]
unsafe fn clear_rows() {
    let width = if SQUARE && ACTIVE == FTQ2 {
        TILE
    } else {
        CLASSIC
    };
    DATA.as_flattened_mut()[..PRIMARY.k * width].fill(0);
}
#[no_mangle]
pub fn packet() -> *mut u8 {
    core::ptr::addr_of_mut!(BUF).cast()
}
#[cfg(not(feature = "volume"))]
#[no_mangle]
pub fn data() -> *mut u8 {
    core::ptr::addr_of_mut!(DATA).cast()
}
#[cfg(not(feature = "volume"))]
#[no_mangle]
pub unsafe fn reset(k: usize, seed: u32) -> usize {
    clear_rows();
    PRIMARY.clear();
    BUF.fill(0);
    if k == 0 || k > max_k() {
        return 0;
    }
    PRIMARY.k = k;
    PRIMARY.seed = seed;
    k
}
#[inline(always)]
fn mix(mut n: u32) -> u32 {
    n = (n ^ (n >> 16)).wrapping_mul(0x7feb352d);
    n = (n ^ (n >> 15)).wrapping_mul(0x846ca68b);
    n ^ (n >> 16)
}
fn coefficients(state: &Window, index: usize) -> Coeff {
    let mut out = [0; MASK];
    if index < state.k {
        out[index >> 6] |= 1 << (index & 63)
    } else {
        let mut n = state
            .seed
            .wrapping_add((index as u32).wrapping_mul(0xc2b2ae35));
        for x in &mut out[..state.k.div_ceil(64)] {
            n = n.wrapping_add(0x9e3779b9);
            let a = mix(n);
            n = n.wrapping_add(0x9e3779b9);
            *x = a as u64 | ((mix(n) as u64) << 32);
        }
        if state.k & 63 != 0 {
            out[state.k >> 6] &= (1u64 << (state.k & 63)) - 1;
        }
        if out.iter().all(|&a| a == 0) {
            out[0] = 1
        }
    }
    out
}
#[inline(always)]
fn bit(m: &Coeff, n: usize) -> bool {
    m[n >> 6] & (1 << (n & 63)) != 0
}
#[inline(always)]
fn xor<const W: usize>(out: &mut [u64; W], src: &[u64; W]) {
    for (a, b) in out.chunks_exact_mut(12).zip(src.chunks_exact(12)) {
        for j in 0..12 {
            a[j] ^= b[j]
        }
    }
    for j in W - W % 12..W {
        out[j] ^= src[j]
    }
}
// A received repair equation can contain hundreds of known blocks.
// Coefficients are reduced in order. Payloads are independent of pivot
// selection, so XOR eight sources into the same destination in one pass.
#[derive(Default)]
struct Batch {
    slots: [usize; 8],
    len: usize,
}
// All rows are typed as u64 arrays. as_chunks_mut returns only complete
// rows, and reset caps state.k for the selected profile. The remaining words
// in a wider arena are never exposed or indexed. BUF and DATA are
// separate statics. Neither escapes to or calls JS during an operation.
#[cfg(not(feature = "volume"))]
#[no_mangle]
pub unsafe fn encode(id: usize) -> usize {
    if SQUARE && ACTIVE == FTQ2 {
        encode_inner::<TILE>(
            &PRIMARY,
            id,
            DATA.as_flattened().as_chunks().0,
            (&mut BUF[..TILE]).try_into().unwrap(),
        )
    } else {
        encode_inner::<CLASSIC>(&PRIMARY, id, DATA.as_flattened().as_chunks().0, &mut BUF)
    }
}
#[cfg(not(feature = "volume"))]
#[no_mangle]
pub unsafe fn push(id: usize) -> i32 {
    if SQUARE && ACTIVE == FTQ2 {
        push_inner::<TILE>(
            &mut PRIMARY,
            id,
            DATA.as_flattened_mut().as_chunks_mut().0,
            (&mut BUF[..TILE]).try_into().unwrap(),
        )
    } else {
        push_inner::<CLASSIC>(
            &mut PRIMARY,
            id,
            DATA.as_flattened_mut().as_chunks_mut().0,
            &mut BUF,
        )
    }
}
impl Batch {
    #[inline(always)]
    fn add<const W: usize>(&mut self, i: usize, data: &[[u64; W]], buf: &mut [u64; W]) {
        self.slots[self.len] = i;
        self.len += 1;
        if self.len == 8 {
            let [a, b, c, d, e, f, g, h] = self.slots;
            let a = &data[a];
            let b = &data[b];
            let c = &data[c];
            let d = &data[d];
            let e = &data[e];
            let f = &data[f];
            let g = &data[g];
            let h = &data[h];
            for start in (0..W).step_by(8) {
                for j in start..start + 8 {
                    buf[j] ^= a[j] ^ b[j] ^ c[j] ^ d[j] ^ e[j] ^ f[j] ^ g[j] ^ h[j]
                }
            }
            self.len = 0;
        }
    }
    #[inline(always)]
    fn flush<const W: usize>(self, data: &[[u64; W]], buf: &mut [u64; W]) {
        for &i in &self.slots[..self.len] {
            xor(buf, &data[i]);
        }
    }
}

fn encode_inner<const W: usize>(
    state: &Window,
    id: usize,
    data: &[[u64; W]],
    buf: &mut [u64; W],
) -> usize {
    if state.k == 0 || id >= 32768 {
        return 0;
    }
    if id < state.k {
        *buf = data[id];
        return W * 8;
    }
    let m = coefficients(state, id);
    buf.fill(0);
    let mut batch = Batch::default();
    for i in 0..state.k {
        if bit(&m, i) {
            batch.add(i, data, buf)
        }
    }
    batch.flush(data, buf);
    W * 8
}
// Keep a reduced basis so reaching full rank never causes a large final solve.
// On a dependent row, reject a nonzero residual before publishing any output.
fn push_inner<const W: usize>(
    state: &mut Window,
    id: usize,
    data: &mut [[u64; W]],
    buf: &mut [u64; W],
) -> i32 {
    if state.k == 0 || id >= 32768 || state.count >= state.k {
        return -1;
    }
    if id < state.k && !state.repairs {
        if bit(&state.basis[id], id) {
            // Preserve the same dependent-row residual as a general reduction.
            xor(buf, &data[id]);
            return if buf.iter().any(|&x| x != 0) {
                -1
            } else {
                state.count as i32
            };
        }
        data[id] = *buf;
        state.basis[id] = coefficients(state, id);
        state.occupied[id >> 6] |= 1 << (id & 63);
        state.count += 1;
        return state.count as i32;
    }
    let mut batch = Batch::default();
    let mut m = coefficients(state, id);
    // Forward cancellation never touches another occupied column.
    // XOR of all selected right-hand sides is therefore independent
    // of reduction order and leaves even a dependent packet residue
    // identical to a scalar walk.
    // A reduced basis cannot introduce a new occupied pivot. Visit
    // only selected rows and remove all unit pivots one word at a time.
    let words = state.k.div_ceil(64);
    for word in 0..words {
        let mut selected = m[word] & state.occupied[word];
        while selected != 0 {
            let i = word * 64 + selected.trailing_zeros() as usize;
            selected &= selected - 1;
            if bit(&state.mixed, i) {
                xor(&mut m, &state.basis[i]);
            }
            batch.add(i, data, buf);
        }
        m[word] &= !state.occupied[word];
    }
    batch.flush(data, buf);
    let mut pivot = state.k;
    for word in 0..words {
        if m[word] != 0 {
            pivot = word * 64 + m[word].trailing_zeros() as usize;
            break;
        }
    }
    if pivot == state.k {
        return if buf.iter().any(|&x| x != 0) {
            -1
        } else {
            state.count as i32
        };
    }
    // Batch four independent destinations. The new pivot row cannot
    // alias any of these earlier rows. They are selected in strictly
    // increasing order, and all forward reads have finished.
    let mut targets = [0usize; 4];
    let mut used = 0;
    // Unit rows never contain another pivot. Non-unit pivots remain
    // in the mixed set even if subsequent elimination turns them into unit rows.
    for word in 0..pivot.div_ceil(64) {
        let mut rows = state.mixed[word];
        while rows != 0 {
            let i = word * 64 + rows.trailing_zeros() as usize;
            rows &= rows - 1;
            if i < pivot && bit(&state.basis[i], pivot) {
                xor(&mut state.basis[i], &m);
                targets[used] = i;
                used += 1;
                if used == 4 {
                    let [a, b, c, d] = targets;
                    for start in (0..W).step_by(8) {
                        for j in start..start + 8 {
                            let v = buf[j];
                            data[a][j] ^= v;
                            data[b][j] ^= v;
                            data[c][j] ^= v;
                            data[d][j] ^= v;
                        }
                    }
                    used = 0;
                }
            }
        }
    }
    for &i in &targets[..used] {
        xor(&mut data[i], buf)
    }
    state.occupied[pivot >> 6] |= 1 << (pivot & 63);
    if m.iter().map(|x| x.count_ones()).sum::<u32>() > 1 {
        state.mixed[pivot >> 6] |= 1 << (pivot & 63);
    }
    state.repairs = true;
    data[pivot] = *buf;
    state.basis[pivot] = m;
    state.count += 1;
    state.count as i32
}

// Only called from a private same-session receiver while an FTQ1 or FTQ2 accelerator
// is becoming available. No on-disk state, frame or remote packet is imported.
// JS stores k compact rows in little-endian u32 words. DATA is scratch until
// the caller synchronously replaces it with the previously verified RHS.
#[cfg(feature = "square")]
fn resume_rows(
    scratch: &[Block],
    basis: &mut [Coeff],
    expected: usize,
    width: usize,
) -> Option<(Coeff, Coeff)> {
    let k = basis.len();
    if k == 0
        || k > LIMIT
        || expected == 0
        || expected >= k
        || width != k.div_ceil(32)
        || scratch.len() != k
        || width > 2 * WORDS
    {
        return None;
    }
    // The last u32 index is k*width - 1. Pairs can cross an odd row
    // boundary; never reinterpret the next row's first word as padding.
    let get = |index: usize| -> u64 {
        let unit = index / 2;
        (scratch[unit / WORDS][unit % WORDS] >> (32 * (index & 1))) & 0xffff_ffff
    };
    let mut occupied = [0u64; MASK];
    let mut mixed = [0u64; MASK];
    let mut count = 0;
    let used = k.div_ceil(64);
    for (index, row) in basis.iter_mut().enumerate() {
        row.fill(0);
        let mut lead = k;
        let mut weight = 0;
        for (col, cell) in row[..used].iter_mut().enumerate() {
            let offset = index * width + col * 2;
            let low = get(offset);
            let high = if 2 * col + 1 < width {
                get(offset + 1)
            } else {
                0
            };
            *cell = low | (high << 32);
            if *cell != 0 {
                if weight == 0 {
                    lead = 64 * col + cell.trailing_zeros() as usize;
                }
                weight += cell.count_ones();
            }
        }
        if weight == 0 {
            continue;
        }
        if lead != index || (k & 63 != 0 && row[used - 1] >> (k & 63) != 0) {
            return None;
        }
        occupied[index >> 6] |= 1 << (index & 63);
        if weight > 1 {
            mixed[index >> 6] |= 1 << (index & 63);
        }
        count += 1;
    }
    if count != expected {
        return None;
    }
    // Every nonempty row owns one pivot. A reduced row cannot touch
    // another occupied pivot. This is required by the batch XOR path.
    for (index, row) in basis.iter().enumerate() {
        if bit(&mixed, index) {
            for w in 0..used {
                let own = if w == index / 64 {
                    1 << (index & 63)
                } else {
                    0
                };
                if row[w] & occupied[w] != own {
                    return None;
                }
            }
        }
    }
    Some((occupied, mixed))
}

#[cfg(feature = "square")]
#[no_mangle]
pub unsafe fn resume_basis(k: usize, seed: u32, expected: usize, width: usize) -> u32 {
    // Only a freshly reset, non-live lease. No read before dimensions,
    // lease, current rank and seed have been checked. All arithmetic below
    // is bounded by LIMIT and the compile-time block dimensions.
    if k == 0
        || k > max_k()
        || PRIMARY.k != k
        || PRIMARY.seed != seed
        || PRIMARY.count != 0
        || expected == 0
        || expected >= k
        || width != k.div_ceil(32)
    {
        return 0;
    }
    let restored = resume_rows(&DATA[..k], &mut PRIMARY.basis[..k], expected, width);
    clear_rows();
    if let Some((occupied, mixed)) = restored {
        PRIMARY.occupied = occupied;
        PRIMARY.mixed = mixed;
        PRIMARY.repairs = mixed.iter().any(|&x| x != 0);
        PRIMARY.count = expected;
        return 0x4652_0000 | (expected as u32);
    }
    PRIMARY.basis[..k].fill([0; MASK]);
    0
}
