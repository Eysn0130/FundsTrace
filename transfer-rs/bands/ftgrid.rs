// FTGrid dual-band prototype. Each band carries three independent RS(255,191) x 11 planes.
// Four shared locators. Separate bands, colour pilots and checked slots, single acquisition.
// Compiled directly to a single-instance WebAssembly module, no imports or heap.
#![cfg_attr(not(ft_receiver), no_std)]
#![allow(static_mut_refs)]
#[cfg(not(ft_receiver))]
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}
const S: usize = 181;
const H: usize = 317;
const N: usize = S - 8;
const M: usize = H - 8;
const DX: f32 = (N - 13) as f32;
const DY: f32 = (M - 13) as f32;
const TILES_X: usize = N.div_ceil(20);
const TILES_Y: usize = M.div_ceil(20);
const TILES: usize = TILES_X * TILES_Y;
static mut MAP2: [[u16; BITS]; 2] = [[0; BITS]; 2];
static mut MASK2: [[u8; BITS]; 2] = [[0; BITS]; 2];
static mut PAIR: [u8; CAP * 2] = [0; CAP * 2];
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_width")]
pub fn width() -> usize {
    S
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_height")]
pub fn height() -> usize {
    H
}
static mut BAND: usize = 0;
unsafe fn band(id: usize) {
    BAND = id;
    MAP.copy_from_slice(&MAP2[id]);
    MASK.copy_from_slice(&MASK2[id])
}
const PART: usize = 2048;
const CAP: usize = 3 * PART;
const PIXELS: usize = 1920 * 1080;
const K: usize = 191;
const ECC: usize = 255 - K;
const ROWS: usize = 11;
const LANES: usize = 255 * ROWS;
const GUARD: usize = 4;
const BITS: usize = LANES * 8;
const PLANE: [u8; 3] = [2, 4, 1]; // G,R,B
#[cfg(ft_receiver)]
use super::IMAGE;
#[cfg(not(ft_receiver))]
static mut IMAGE: [u8; PIXELS * 4] = [0; PIXELS * 4];
static mut CELLS: [u8; S * H] = [7; S * H];
static mut BYTES: [u8; CAP] = [0; CAP];
static mut POINTS: [f32; 8] = [0.; 8];
static mut LEN: usize = 0;
static mut MAP: [u16; BITS] = [0; BITS];
static mut MASK: [u8; BITS] = [0; BITS];
static mut WORK: [[u8; LANES]; 3] = [[0; LANES]; 3];
static mut SAMPLES: [[i16; 3]; N * M] = [[0; 3]; N * M];
static mut LAST: [[f32; 2]; 4] = [[0.; 2]; 4];
static mut TRACK: bool = false;
static mut LOG: [usize; 256] = [0; 256];
static mut EXP: [u8; 512] = [0; 512];
// Tables are built once. No changes to the RS polynomial or wire bytes.
// Dense field products avoid two log lookups per term on damaged rows.
static mut PRODUCT: [[u8; 256]; 256] = [[0; 256]; 256];
// For each parity position, the low and high nibbles each contribute
// a vector of 64 syndromes. These are fixed for RS(255,191).
static mut SYND: [[[u64; 8]; 32]; ECC] = [[[0; 8]; 32]; ECC];
static mut GEN: [u8; ECC + 1] = [0; ECC + 1];
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_image")]
pub fn image() -> *mut u8 {
    core::ptr::addr_of_mut!(IMAGE).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_input")]
pub fn input() -> *mut u8 {
    core::ptr::addr_of_mut!(PAIR).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_cells")]
pub fn cells() -> *mut u8 {
    core::ptr::addr_of_mut!(CELLS).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_points")]
pub fn points() -> *mut f32 {
    core::ptr::addr_of_mut!(POINTS).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_length")]
pub fn length() -> usize {
    unsafe { LEN }
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_reset")]
pub fn reset() {
    unsafe {
        TRACK = false;
        PAIR.fill(0);
        SAMPLES.fill([0; 3]);
        WORK.fill([0; LANES]);
        LEN = 0;
        LAST_BEND = 0;
    }
}
#[inline(always)]
fn mul(a: u8, b: u8) -> u8 {
    unsafe { PRODUCT[a as usize][b as usize] }
}
#[inline(always)]
fn inv(a: u8) -> u8 {
    unsafe { EXP[255 - LOG[a as usize]] }
}
// Evaluate the same systematic parity polynomial eight byte lanes at a
// time. Most complete codewords need neither syndromes nor root search.
// This also rechecks the entire codeword after correcting a damaged one.
static mut TABLE: [[u64; 8]; 256] = [[0; 8]; 256];
fn remainder(b: &[u8]) -> [u8; ECC] {
    let mut w = [0u64; 8];
    for &v in &b[..K] {
        let feedback = unsafe { &TABLE[(v ^ w[0] as u8) as usize] };
        for j in 0..7 {
            w[j] = (w[j] >> 8) ^ (w[j + 1] << 56) ^ feedback[j]
        }
        w[7] = (w[7] >> 8) ^ feedback[7];
    }
    let mut out = [0u8; ECC];
    for i in 0..8 {
        out[i * 8..i * 8 + 8].copy_from_slice(&w[i].to_le_bytes())
    }
    out
}
fn parity(b: &mut [u8]) {
    let p = remainder(b);
    b[K..].copy_from_slice(&p)
}
// Berlekamp-Massey, batched Chien search and Forney correction over GF(256).
// A payload-level CRC also rejects any miscorrection on frames beyond the bound.
fn correct(b: &mut [u8]) -> bool {
    // XOR the valid systematic codeword for this prefix. Every syndrome
    // is unchanged; the leading K zero coefficients need no evaluation.
    let mut residual = remainder(b);
    if residual == b[K..] {
        return true;
    }
    for j in 0..ECC {
        residual[j] ^= b[K + j]
    }
    let mut words = [0u64; 8];
    for (i, &v) in residual.iter().enumerate() {
        if v == 0 {
            continue;
        }
        let row = unsafe { &SYND[i] };
        let (lo, hi) = (&row[(v & 15) as usize], &row[16 + (v >> 4) as usize]);
        for j in 0..8 {
            words[j] ^= lo[j] ^ hi[j]
        }
    }
    let mut s = [0; ECC];
    for j in 0..8 {
        s[j * 8..j * 8 + 8].copy_from_slice(&words[j].to_le_bytes())
    }
    if s.iter().all(|&z| z == 0) {
        return false;
    }
    let mut c = [0u8; ECC + 1];
    c[0] = 1;
    let mut old = c;
    let mut old_degree = 0;
    let (mut degree, mut gap, mut scale) = (0usize, 1usize, 1u8);
    for n in 0..ECC {
        let mut d = s[n];
        for j in 1..=degree {
            d ^= mul(c[j], s[n - j])
        }
        if d == 0 {
            gap += 1;
            continue;
        }
        let before = c;
        let f = mul(d, scale);
        for j in gap..=(gap + old_degree).min(ECC) {
            c[j] ^= mul(f, old[j - gap])
        }
        if degree * 2 <= n {
            old_degree = degree;
            degree = n + 1 - degree;
            if degree > ECC / 2 {
                return false;
            }
            old = before;
            scale = inv(d);
            gap = 1;
        } else {
            gap += 1
        }
    }
    if degree == 0 {
        return false;
    }
    let mut roots = [0; ECC / 2];
    let mut found = 0;
    // Evaluate four independent Chien probes together; the last batch has
    // a spare element and never emits the repeated root at position 255.
    'roots: for i in (0..255).step_by(4) {
        let mut values = [c[degree]; 4];
        let x = unsafe { [EXP[i + 1], EXP[i + 2], EXP[i + 3], EXP[i + 4]] };
        for j in (0..degree).rev() {
            for k in 0..4 {
                values[k] = mul(values[k], x[k]) ^ c[j];
            }
        }
        for k in 0..4 {
            if values[k] == 0 && i + k < 255 {
                roots[found] = i + k;
                found += 1;
                if found == degree {
                    break 'roots;
                }
            }
        }
    }
    if found != degree {
        return false;
    }
    // With syndromes starting at S0, Ω = S·C (mod z^degree).
    // At z=X_i^-1, Ω(z)/(z·C'(z)) is the error magnitude. Only
    // odd powers contribute in characteristic two. Keep the final parity
    // and lane CRC checks unchanged, including on badly damaged symbols.
    let mut omega = [0u8; ECC / 2];
    for n in 0..degree {
        let mut v = s[n];
        for j in 1..=n {
            v ^= mul(c[j], s[n - j]);
        }
        omega[n] = v;
    }
    for &at in &roots[..degree] {
        let x = unsafe { EXP[at + 1] };
        let x2 = mul(x, x);
        let mut d = 0;
        for j in (0..degree).rev() {
            if j & 1 == 0 {
                d = mul(d, x2) ^ c[j + 1];
            }
        }
        d = mul(d, x);
        if d == 0 {
            return false;
        }
        let mut v = 0;
        for j in (0..degree).rev() {
            v = mul(v, x) ^ omega[j];
        }
        b[at] ^= mul(v, inv(d));
    }
    remainder(b) == b[K..]
}
const CRC_TABLE: [u32; 256] = {
    let mut table = [0; 256];
    let mut i = 0;
    while i < 256 {
        let mut c = i as u32;
        let mut n = 0;
        while n < 8 {
            c = (c >> 1) ^ ((0u32.wrapping_sub(c & 1)) & 0xedb88320);
            n += 1;
        }
        table[i] = c;
        i += 1;
    }
    table
};
fn crc(b: &[u8]) -> u32 {
    let mut c = 0xffff_ffffu32;
    for &x in b {
        c = (c >> 8) ^ CRC_TABLE[(c as u8 ^ x) as usize];
    }
    !c
}
fn noise(mut x: u32) -> u32 {
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    x
}
fn pilot(x: usize) -> u8 {
    if noise(x as u32 * 17413 + 35) & 256 == 0 {
        7
    } else {
        0
    }
}
fn fixed(x: usize, y: usize) -> Option<u8> {
    let a = x.min(N - 1 - x);
    let b = y.min(M - 1 - y);
    if a < 14 && b < 14 {
        let d = a.abs_diff(6).max(b.abs_diff(6));
        return Some(if d <= 2 || d == 5 || d == 6 { 0 } else { 7 });
    }
    if y == 0 {
        return Some(pilot(x));
    }
    let dx = (x + 8) % 20;
    let dy = (y + 8) % 20;
    if (20..N - 15).contains(&x) && (20..M - 15).contains(&y) {
        let d = dx.abs_diff(10).max(dy.abs_diff(10));
        if d <= 2 {
            return Some(if d == 1 { 7 } else { 0 });
        }
    }
    if dx == 10 {
        return Some(if y % 2 == 0 { 0 } else { 7 });
    }
    if dy == 10 {
        return Some(if x % 2 == 0 { 0 } else { 7 });
    }
    None
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_init")]
pub unsafe fn init() -> u32 {
    let mut n = 1;
    for i in 0..255 {
        EXP[i] = n as u8;
        LOG[n] = i;
        n <<= 1;
        if n > 255 {
            n ^= 0x11d
        }
    }
    for i in 255..512 {
        EXP[i] = EXP[i - 255]
    }
    for i in 1..256 {
        for j in 1..256 {
            PRODUCT[i][j] = EXP[LOG[i] + LOG[j]]
        }
    }
    for pos in 0..ECC {
        for n in 0..32 {
            let x = if n < 16 {
                n as u8
            } else {
                ((n - 16) << 4) as u8
            };
            for w in 0..8 {
                let mut octet = [0; 8];
                for j in 0..8 {
                    octet[j] = mul(x, EXP[((ECC - 1 - pos) * (8 * w + j)) % 255])
                }
                SYND[pos][n][w] = u64::from_le_bytes(octet)
            }
        }
    }
    GEN = [0; ECC + 1];
    GEN[0] = 1;
    for j in 0..ECC {
        for i in (1..=j + 1).rev() {
            GEN[i] ^= mul(EXP[j], GEN[i - 1])
        }
    }
    for f in 0..256 {
        for i in 0..8 {
            let mut row = [0; 8];
            for j in 0..8 {
                row[j] = mul(f as u8, GEN[i * 8 + j + 1])
            }
            TABLE[f][i] = u64::from_le_bytes(row)
        }
    }
    let (mut rng, mut cursor) = (0x129d6e27, [0usize; 2]);
    for y in 0..M {
        for x in 0..N {
            let k = (y + GUARD) * S + x + GUARD;
            if let Some(v) = fixed(x, y) {
                CELLS[k] = v
            } else {
                rng = noise(rng);
                CELLS[k] = (rng & 7) as u8;
                let id = (y >= M / 2) as usize;
                if cursor[id] < BITS {
                    MAP2[id][cursor[id]] = (y * N + x) as u16;
                    MASK2[id][cursor[id]] = CELLS[k];
                    cursor[id] += 1
                }
            }
        }
    }
    if cursor != [BITS; 2] {
        return 0;
    }
    TRACK = false;
    PAIR.fill(0);
    0x46544732
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_encode")]
pub unsafe fn encode(len: usize) -> usize {
    if len != CAP * 2 {
        return 0;
    }
    for id in 0..2 {
        band(id);
        BYTES.copy_from_slice(&PAIR[id * CAP..(id + 1) * CAP]);
        encode_band(CAP);
    }
    S * H
}
unsafe fn encode_band(len: usize) -> usize {
    if len == 0 || len > CAP {
        return 0;
    }
    BYTES[len..].fill(0);
    for p in 0..3 {
        let mut body = [0u8; ROWS * K];
        body[..PART].copy_from_slice(&BYTES[p * PART..p * PART + PART]);
        body[PART..PART + 4].copy_from_slice(&[0xd9, 0x51, p as u8, 2 + BAND as u8]);
        body[PART + 4..PART + 6].copy_from_slice(&(len as u16).to_le_bytes());
        let digest = crc(&body[..PART + 6]);
        body[PART + 6..PART + 10].copy_from_slice(&digest.to_le_bytes());
        for r in 0..ROWS {
            let block = &mut WORK[p][r * 255..r * 255 + 255];
            block[..K].copy_from_slice(&body[r * K..r * K + K]);
            parity(block)
        }
    }
    for i in 0..BITS {
        let k = MAP[i] as usize;
        let index = (i / 8 % ROWS) * 255 + i / (8 * ROWS);
        let mut v = MASK[i];
        for p in 0..3 {
            if WORK[p][index] & (1 << (i % 8)) != 0 {
                v ^= PLANE[p]
            }
        }
        CELLS[(k / N + GUARD) * S + k % N + GUARD] = v;
    }
    S
}
unsafe fn unpack(mut mask: u32) -> u32 {
    'lane: for p in 0..3 {
        if mask & (1 << p) != 0 {
            continue;
        }
        let mut body = [0u8; ROWS * K];
        for r in 0..ROWS {
            let b = &mut WORK[p][r * 255..r * 255 + 255];
            if !correct(b) {
                continue 'lane;
            }
            body[r * K..r * K + K].copy_from_slice(&b[..K]);
        }
        if body[PART..PART + 4] != [0xd9, 0x51, p as u8, 2 + BAND as u8] {
            continue;
        }
        let len = u16::from_le_bytes([body[PART + 4], body[PART + 5]]) as usize;
        if len != CAP {
            continue;
        }
        if crc(&body[..PART + 6]).to_le_bytes() != body[PART + 6..PART + 10] {
            continue;
        }
        LEN = len;
        BYTES[p * PART..p * PART + PART].copy_from_slice(&body[..PART]);
        mask |= 1 << p;
    }
    mask
}

type Point = [f32; 2];
type Quad = [Point; 4];
#[derive(Clone, Copy)]
struct Frame {
    w: i32,
    h: i32,
    t: i32,
}
impl Frame {
    #[inline(always)]
    fn lum(self, x: i32, y: i32) -> i32 {
        let pos = ((self.w * y + x) as usize) * 4;
        unsafe { (IMAGE[pos] as i32 + 2 * IMAGE[pos + 1] as i32 + IMAGE[pos + 2] as i32) / 4 }
    }
    fn threshold(&mut self) -> bool {
        let mut h = [0usize; 256];
        let mut n = 0;
        for y in (0..self.h).step_by(6) {
            for x in (0..self.w).step_by(5) {
                h[self.lum(x, y) as usize] += 1;
                n += 1
            }
        }
        let mut sum = 0;
        let mut lo = 0;
        for i in 0..256 {
            sum += h[i];
            if sum <= n / 100 {
                lo = i
            }
            if sum > n * 99 / 100 {
                if i - lo < 55 {
                    return false;
                }
                self.t = ((lo + i) / 2) as i32;
                return true;
            }
        }
        false
    }
    // Cross-check the 2:2:5:2:2 signature through both axes. Average the
    // six subpixel crossings, not the rounded bounding box of the ring.
    fn axis(self, u: i32, v: i32, vertical: bool, pitch: f32) -> Option<(f32, f32)> {
        let limit = if vertical { self.h } else { self.w };
        if v < 0 || v >= if vertical { self.w } else { self.h } || u < 4 || u >= limit - 4 {
            return None;
        }
        let pixel = |k| {
            if vertical {
                self.lum(v, k)
            } else {
                self.lum(k, v)
            }
        };
        let c = pixel(u);
        if c >= self.t {
            return None;
        }
        let mut out = [0f32; 6];
        for side in 0..2 {
            let dir = if side == 0 { -1 } else { 1 };
            let (mut last, mut k, mut run) = (c, u, 0);
            loop {
                k += dir;
                if k < 0 || k >= limit || k.abs_diff(u) > (pitch * 11. + 3.) as u32 {
                    return None;
                }
                let z = pixel(k);
                if (z < self.t) != (last < self.t) {
                    out[side * 3 + run] =
                        (k - dir) as f32 + dir as f32 * (self.t - last) as f32 / (z - last) as f32;
                    run += 1;
                    if run == 3 {
                        break;
                    }
                }
                last = z
            }
        }
        let p = (out[5] - out[2]) / 13.;
        if p < 1.45 || p < pitch * 0.65 || p > pitch * 1.48 {
            return None;
        }
        let center = out.iter().sum::<f32>() / 6.;
        for i in 0..3 {
            let radius = p * (2.5 + i as f32 * 2.);
            if (center - out[i] - radius).abs() > p * 0.52 + 0.35
                || (out[i + 3] - center - radius).abs() > p * 0.52 + 0.35
            {
                return None;
            }
        }
        Some((center, p))
    }
    fn refine(self, pt: Point, pitch: f32) -> Option<Point> {
        let mut q = pt;
        for j in [1, 0, 1] {
            let mut sum = 0.;
            let mut count = 0;
            let u = (q[j] + 0.5) as i32;
            for n in -3..=3 {
                let v = (q[1 - j] + n as f32 * pitch * 0.47 + 0.5) as i32;
                if let Some((value, _)) = self.axis(u, v, j == 1, pitch) {
                    sum += value;
                    count += 1
                }
            }
            if count < 3 {
                return None;
            }
            q[j] = sum / count as f32
        }
        Some(q)
    }
    fn locate(self) -> Option<Quad> {
        let mut candidates = [([0f32; 2], 0f32, 0usize); 24];
        let mut n = 0;
        for y in (1..self.h - 1).step_by(3) {
            let mut start = [0i32; 6];
            let mut black = false;
            for x in 0..self.w {
                let b = self.lum(x, y) < self.t;
                if b == black {
                    continue;
                }
                black = b;
                start.copy_within(1.., 0);
                start[5] = x;
                if b {
                    continue;
                }
                let w = x - start[0];
                if w < 20 || w > self.w.min(self.h) / 6 {
                    continue;
                }
                let p = w as f32 / 13.;
                let center = (start[0] + x - 1) as f32 * 0.5;
                if (start[1] as f32 - 0.5 - center + 4.5 * p).abs() > p * 0.6
                    || (start[2] as f32 - 0.5 - center + 2.5 * p).abs() > p * 0.6
                    || (start[3] as f32 - 0.5 - center - 2.5 * p).abs() > p * 0.6
                    || (start[4] as f32 - 0.5 - center - 4.5 * p).abs() > p * 0.6
                {
                    continue;
                }
                let Some((cy, py)) = self.axis(y, (center + 0.5) as i32, true, p) else {
                    continue;
                };
                let Some((cx, px)) = self.axis((center + 0.5) as i32, (cy + 0.5) as i32, false, py)
                else {
                    continue;
                };
                let mut j = 0;
                while j < n
                    && ((candidates[j].0[0] - cx).abs() > p * 2.
                        || (candidates[j].0[1] - cy).abs() > p * 2.)
                {
                    j += 1
                }
                if j == n {
                    if n >= candidates.len() {
                        continue;
                    }
                    n += 1
                }
                candidates[j] = ([cx, cy], (px + py) * 0.5, candidates[j].2 + 1)
            }
        }
        if n < 4 {
            return None;
        }
        let mut quad = [[0.; 2]; 4];
        let mut ctr = [0.; 2];
        for k in 0..4 {
            let mut best = k;
            for j in k + 1..n {
                if candidates[j].2 > candidates[best].2 {
                    best = j
                }
            }
            candidates.swap(k, best);
            let (v, p, _) = candidates[k];
            quad[k] = self.refine(v, p)?;
            ctr[0] += quad[k][0] * 0.25;
            ctr[1] += quad[k][1] * 0.25;
        }
        let mut sorted = [[0.; 2]; 4];
        let mut used = 0;
        for q in quad {
            let j = if q[1] < ctr[1] {
                if q[0] < ctr[0] {
                    0
                } else {
                    1
                }
            } else if q[0] > ctr[0] {
                2
            } else {
                3
            };
            sorted[j] = q;
            used |= 1 << j
        }
        if used == 15 {
            Some(sorted)
        } else {
            None
        }
    }
    #[inline(always)]
    fn sample(self, q: Point) -> [i16; 3] {
        // Integer coordinates and bilinear weights share one 6-fractional-bit
        // coordinate. Signed division preserves truncation near the top edge.
        let xp = (q[0] * 64.) as i32;
        let yp = (q[1] * 64.) as i32;
        let x = xp / 64;
        let y = yp / 64;
        if x < 0 || y < 0 || x + 1 >= self.w || y + 1 >= self.h {
            return [0; 3];
        }
        let i = ((y * self.w + x) * 4) as usize;
        let j = i + self.w as usize * 4;
        let a = xp % 64;
        let b = yp % 64;
        let mut v = [0; 3];
        for k in 0..3 {
            unsafe {
                let top = IMAGE[i + k] as i32 * (64 - a) + IMAGE[i + 4 + k] as i32 * a;
                let bottom = IMAGE[j + k] as i32 * (64 - a) + IMAGE[j + 4 + k] as i32 * a;
                v[k] = ((top * (64 - b) + bottom * b + 2048) >> 12) as i16;
            }
        }
        v
    }
}
struct Map {
    u: Point,
    v: Point,
    w: Point,
    g: f32,
    h: f32,
    radial: f32,
}
impl Map {
    fn fit([a, b, c, d]: Quad) -> Option<Self> {
        let x1 = b[0] - c[0];
        let y1 = b[1] - c[1];
        let x2 = d[0] - c[0];
        let y2 = d[1] - c[1];
        let det = x1 * y2 - x2 * y1;
        if det.abs() < 220. * 220. {
            return None;
        }
        let sx = a[0] - b[0] + c[0] - d[0];
        let sy = a[1] - b[1] + c[1] - d[1];
        let g = (sx * y2 - x2 * sy) / det;
        let h = (x1 * sy - sx * y1) / det;
        if g.abs() + h.abs() > 0.5 {
            return None;
        }
        let mut map = Self {
            u: [0.; 2],
            v: [0.; 2],
            w: a,
            g: g / DX,
            h: h / DY,
            radial: 0.,
        };
        for j in 0..2 {
            map.u[j] = ((1. + g) * b[j] - a[j]) / DX;
            map.v[j] = ((1. + h) * d[j] - a[j]) / DY;
        }
        Some(map)
    }
    #[inline(always)]
    fn point(&self, x: f32, y: f32) -> Point {
        let cx = x - (N - 1) as f32 / 2.;
        let cy = y - (M - 1) as f32 / 2.;
        let d = ((DX * DX + DY * DY) * 0.25 - cx * cx - cy * cy) * self.radial;
        let x = x - 6. + cx * d;
        let y = y - 6. + cy * d;
        let s = 1. / (1. + x * self.g + y * self.h);
        [
            (self.u[0] * x + self.v[0] * y + self.w[0]) * s,
            (self.u[1] * x + self.v[1] * y + self.w[1]) * s,
        ]
    }
}
fn gray(v: [i16; 3]) -> i32 {
    (v[0] as i32 + 2 * v[1] as i32 + v[2] as i32) / 4
}
fn pitch(q: Quad) -> f32 {
    let a = (q[0][0] - q[2][0]).abs() + (q[0][1] - q[2][1]).abs();
    let b = (q[1][0] - q[3][0]).abs() + (q[1][1] - q[3][1]).abs();
    (a + b) / (2. * (DX + DY))
}
// The projective fit is exact at the four finder centres. Fit residual
// radial distortion against the alternating cross in each 5x5 target.
// The pattern is rotation invariant. Orientation is checked separately.
static mut LAST_BEND: i32 = 0;
fn calibrate(f: Frame, m: &mut Map, tracked: bool) -> f32 {
    let mut best = 0;
    let mut coefficient = 0.;
    let (lo, hi) = unsafe {
        if tracked {
            ((LAST_BEND - 2).max(-12), (LAST_BEND + 2).min(12))
        } else {
            (-12, 12)
        }
    };
    let mut pick = 0;
    for n in lo..=hi {
        m.radial = n as f32 * (0.005 / ((N * M) as f32));
        let mut score = 0;
        for a in 1..N / 20 {
            for b in 1..M / 20 {
                let x = (a * 20 + 2) as f32;
                let y = (b * 20 + 2) as f32;
                for j in -2..=2i32 {
                    let lumi = gray(f.sample(m.point(x + j as f32, y)))
                        + gray(f.sample(m.point(x, y + j as f32)));
                    score += if j % 2 == 0 { 255 - lumi } else { lumi - 255 }
                }
            }
        }
        score -= n.abs() * 60;
        if score > best {
            best = score;
            pick = n;
            coefficient = m.radial
        }
    }
    // A moving lens can outrun the local search. A clipped maximum
    // warrants one full scan, never an unbounded retry.
    if tracked && ((pick == lo && lo > -12) || (pick == hi && hi < 12)) {
        return calibrate(f, m, false);
    }
    unsafe { LAST_BEND = pick }
    coefficient
}
fn orient(f: Frame, mut q: Quad) -> Option<(Quad, Map)> {
    let dist = |p: Point, r: Point| {
        let x = p[0] - r[0];
        let y = p[1] - r[1];
        x * x + y * y
    };
    if dist(q[0], q[1]) > dist(q[0], q[3]) {
        q.rotate_left(1)
    }
    let ratio = dist(q[0], q[3]) * DX * DX / (dist(q[0], q[1]) * DY * DY);
    if !(0.48..2.1).contains(&ratio) {
        return None;
    }
    let radial = calibrate(f, &mut Map::fit(q)?, unsafe { TRACK });
    for _ in 0..2 {
        let mut m = Map::fit(q)?;
        m.radial = radial;
        let mut hits = 0;
        for x in 14..N - 14 {
            if (gray(f.sample(m.point(x as f32, 0.))) < f.t) == (pilot(x) == 0) {
                hits += 1
            }
        }
        if hits > (N - 28) * 76 / 100 {
            return Some((q, m));
        }
        q.rotate_left(2)
    }
    None
}
unsafe fn sample_grid(f: Frame, m: &Map) -> bool {
    let mut ruler = 0;
    for y in 0..M {
        for x in 0..N {
            let v = f.sample(m.point(x as f32, y as f32));
            SAMPLES[y * N + x] = v;
            if x % 20 == 2 && y % 20 != 2 && y >= 15 && y < M - 15 && x >= 15 && x < N - 15 {
                ruler += if (gray(v) < f.t) == (y % 2 == 0) {
                    1
                } else {
                    -1
                }
            }
        }
    }
    ruler > 300
}
// Camera YUV 4:2:0 conversion blurs chroma more strongly than luminance.
// Invert a compact separable blur on chroma, preserving luminance edges.
#[inline(always)]
fn yuv(c: [i16; 3]) -> i32 {
    (77 * c[0] as i32 + 150 * c[1] as i32 + 29 * c[2] as i32 + 128) >> 8
}
include!("unmix.rs");
#[inline(always)]
unsafe fn classify(strength: i32, hi: &Means, keep: u32) {
    // Assemble the three bytes together instead of branching and writing
    // back once per random module. Broadcast B,G,R to bit 0 of separate bytes.
    for byte in 0..LANES {
        let mut lanes = 0u32;
        for bit in 0..8 {
            let i = byte * 8 + bit;
            let k = MAP[i] as usize;
            let tile = tile(k);
            let mut c = SAMPLES[k];
            if strength != 0 && k > N && k < N * M - N && k % N > 0 && k % N < N - 1 {
                let a = SAMPLES[k - 1];
                let b = SAMPLES[k + 1];
                let d = SAMPLES[k - N];
                let e = SAMPLES[k + N];
                let y = 4 * yuv(c) - yuv(a) - yuv(b) - yuv(d) - yuv(e);
                for j in 0..3 {
                    let diff = (4 * c[j] - a[j] - b[j] - d[j] - e[j]) as i32;
                    c[j] += ((strength * (diff - y) + 8 * y) >> 8) as i16;
                }
            }
            let v = MASK[i]
                ^ (((c[0] as i32 >= hi[tile][0]) as u8) << 2)
                ^ (((c[1] as i32 >= hi[tile][1]) as u8) << 1)
                ^ ((c[2] as i32 >= hi[tile][2]) as u8);
            lanes |= ((v as u32 * 0x4081) & 0x010101) << bit;
        }
        let index = (byte % ROWS) * 255 + byte / ROWS;
        if keep & 1 == 0 {
            WORK[0][index] = (lanes >> 8) as u8;
        }
        if keep & 2 == 0 {
            WORK[1][index] = (lanes >> 16) as u8;
        }
        if keep & 4 == 0 {
            WORK[2][index] = lanes as u8;
        }
    }
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_decode")]
pub unsafe fn decode(width: usize, height: usize) -> u32 {
    PAIR.fill(0);
    let mask = acquire(width, height, false);
    BYTES.fill(0);
    LEN = if mask == 0 { 0 } else { CAP * 2 };
    mask
}
include!("luminance.rs");
// Compare each strip independently. Only after both bands passed the
// FTQ1 checks may the host opt into skipping one repetitive exposure.
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v2_after_full")]
pub unsafe fn after_full(width: usize, height: usize) -> u32 {
    PAIR.fill(0);
    let mask = acquire(width, height, TRACK);
    BYTES.fill(0);
    LEN = if mask == 0 || mask == 64 { 0 } else { CAP * 2 };
    mask
}
unsafe fn duplicate(f: Frame, m: &Map) -> bool {
    for map in &MAP2 {
        for band in 0..8 {
            let mut distance = 0;
            for j in 0..32 {
                let k = map[(band * 32 + j) * BITS / 256] as usize;
                let p = f.sample(m.point((k % N) as f32, (k / N) as f32));
                for c in 0..3 {
                    distance += (SAMPLES[k][c] - p[c]).abs() as i32
                }
            }
            if distance > 32 * 3 * 11 {
                return false;
            }
        }
    }
    true
}
unsafe fn acquire(width: usize, height: usize, check: bool) -> u32 {
    DIAG = 0;
    LEN = 0;
    if width < 250 || height < 250 || width > 4096 || height > 4096 || width * height > PIXELS {
        return 0;
    }
    let mut f = Frame {
        w: width as i32,
        h: height as i32,
        t: 128,
    };
    if !f.threshold() {
        return 0;
    }
    let mut located = None;
    if TRACK {
        let p = pitch(LAST);
        let mut q = LAST;
        let mut valid = true;
        for i in 0..4 {
            if let Some(v) = f.refine(q[i], p) {
                q[i] = v
            } else {
                valid = false;
                break;
            }
        }
        if valid {
            located = orient(f, q)
        }
        TRACK = false;
    }
    if located.is_none() {
        located = f.locate().and_then(|q| orient(f, q))
    }
    let Some((q, m)) = located else { return 0 };
    for i in 0..4 {
        POINTS[2 * i] = q[i][0];
        POINTS[2 * i + 1] = q[i][1]
    }
    DIAG = 1 << 8;
    LAST = q;
    TRACK = true;
    if check && duplicate(f, &m) {
        return 64;
    }
    if !sample_grid(f, &m) {
        return 0;
    }
    let mut result = 0;
    for id in 0..2 {
        band(id);
        let mask = decode_band();
        PAIR[id * CAP..(id + 1) * CAP].copy_from_slice(&BYTES);
        result |= mask << (3 * id);
    }
    result
}
unsafe fn decode_band() -> u32 {
    LEN = 0;
    BYTES.fill(0);
    let avg = means();
    classify(0, &avg, 0);
    let first = unpack(0);
    DIAG |= first;
    if first == 7 {
        return 7;
    }
    let mut mask = from_luma(first);
    if mask == 7 {
        DIAG |= (mask ^ first) << 3;
        return 7;
    }
    while mask != 7 {
        unmix(mask, &avg);
        let improved = unpack(mask);
        if improved == mask {
            break;
        }
        mask = improved;
    }
    DIAG |= (mask ^ first) << 3;
    if mask == 7 {
        return 7;
    }
    classify(56, &avg, mask);
    let recovered = unpack(mask);
    recovered
}
