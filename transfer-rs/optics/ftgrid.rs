// FTGrid 1. Three independent optical planes, RS(255,191) x 11 per plane.
// Four monochrome fiducials, 49 alignment targets, timing rulers and orientation.
// Compiled directly to a single-instance WebAssembly module, no imports or heap.
#![cfg_attr(not(ft_receiver), no_std)]
#![allow(static_mut_refs)]
#[cfg(not(ft_receiver))]
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}
const S: usize = 173;
const N: usize = 165;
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
static mut CELLS: [u8; S * S] = [7; S * S];
static mut BYTES: [u8; CAP] = [0; CAP];
static mut POINTS: [f32; 8] = [0.; 8];
static mut LEN: usize = 0;
static mut MAP: [u16; BITS] = [0; BITS];
static mut MASK: [u8; BITS] = [0; BITS];
static mut WORK: [[u8; LANES]; 3] = [[0; LANES]; 3];
static mut SAMPLES: [[i16; 3]; N * N] = [[0; 3]; N * N];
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
#[cfg_attr(ft_receiver, export_name = "v1_image")]
pub fn image() -> *mut u8 {
    core::ptr::addr_of_mut!(IMAGE).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_input")]
pub fn input() -> *mut u8 {
    core::ptr::addr_of_mut!(BYTES).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_cells")]
pub fn cells() -> *mut u8 {
    core::ptr::addr_of_mut!(CELLS).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_points")]
pub fn points() -> *mut f32 {
    core::ptr::addr_of_mut!(POINTS).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_length")]
pub fn length() -> usize {
    unsafe { LEN }
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_reset")]
pub fn reset() {
    unsafe {
        TRACK = false;
        clear_pair()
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
// Berlekamp-Massey, Chien search and Vandermonde solve over GF(256).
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
    for i in 0..255 {
        let x = unsafe { EXP[i + 1] };
        let mut v = c[degree];
        for j in (0..degree).rev() {
            v = mul(v, x) ^ c[j]
        }
        if v == 0 {
            roots[found] = i;
            found += 1;
            if found == degree {
                break;
            }
        }
    }
    if found != degree {
        return false;
    }
    let mut m = [[0u8; ECC / 2]; ECC / 2];
    for j in 0..degree {
        let mut x = 1;
        let step = unsafe { EXP[254 - roots[j]] };
        for i in 0..degree {
            m[i][j] = x;
            x = mul(step, x)
        }
    }
    for i in 0..degree {
        if m[i][i] == 0 {
            return false;
        }
        let f = inv(m[i][i]);
        for k in i..degree {
            m[i][k] = mul(m[i][k], f)
        }
        s[i] = mul(s[i], f);
        for j in 0..degree {
            if j == i {
                continue;
            }
            let f = m[j][i];
            for k in i..degree {
                m[j][k] ^= mul(m[i][k], f)
            }
            s[j] ^= mul(s[i], f)
        }
    }
    for i in 0..degree {
        b[roots[i]] ^= s[i]
    }
    remainder(b) == b[K..]
}
fn crc(b: &[u8]) -> u32 {
    let mut c = 0xffff_ffffu32;
    for &x in b {
        c ^= x as u32;
        for _ in 0..8 {
            c = (c >> 1) ^ ((0u32.wrapping_sub(c & 1)) & 0xedb88320)
        }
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
    let b = y.min(N - 1 - y);
    if a < 14 && b < 14 {
        let d = a.abs_diff(6).max(b.abs_diff(6));
        return Some(if d <= 2 || d == 5 || d == 6 { 0 } else { 7 });
    }
    if y == 0 {
        return Some(pilot(x));
    }
    let dx = (x + 8) % 20;
    let dy = (y + 8) % 20;
    if (20..=144).contains(&x) && (20..=144).contains(&y) {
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
#[cfg_attr(ft_receiver, export_name = "v1_init")]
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
    let (mut rng, mut cursor) = (0x129d6e27, 0);
    for y in 0..N {
        for x in 0..N {
            let k = (y + GUARD) * S + x + GUARD;
            if let Some(v) = fixed(x, y) {
                CELLS[k] = v
            } else {
                rng = noise(rng);
                CELLS[k] = (rng & 7) as u8;
                if cursor < BITS {
                    MAP[cursor] = (y * N + x) as u16;
                    MASK[cursor] = CELLS[k];
                    cursor += 1
                }
            }
        }
    }
    if cursor != BITS {
        return 0;
    }
    TRACK = false;
    clear_pair();
    0x46544731
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_encode")]
pub unsafe fn encode(len: usize) -> usize {
    if len == 0 || len > CAP {
        return 0;
    }
    BYTES[len..].fill(0);
    for p in 0..3 {
        let mut body = [0u8; ROWS * K];
        body[..PART].copy_from_slice(&BYTES[p * PART..p * PART + PART]);
        body[PART..PART + 4].copy_from_slice(&[0xd9, 0x51, p as u8, 1]);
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
        if body[PART..PART + 4] != [0xd9, 0x51, p as u8, 1] {
            continue;
        }
        let len = u16::from_le_bytes([body[PART + 4], body[PART + 5]]) as usize;
        if len == 0 || len > CAP || (LEN != 0 && LEN != len) {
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
        let x = q[0] as i32;
        let y = q[1] as i32;
        if x < 0 || y < 0 || x + 1 >= self.w || y + 1 >= self.h {
            return [0; 3];
        }
        let i = ((y * self.w + x) * 4) as usize;
        let j = i + self.w as usize * 4;
        let a = ((q[0] - x as f32) * 64.) as i32;
        let b = ((q[1] - y as f32) * 64.) as i32;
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
            g: g / 152.,
            h: h / 152.,
            radial: 0.,
        };
        for j in 0..2 {
            map.u[j] = ((1. + g) * b[j] - a[j]) / 152.;
            map.v[j] = ((1. + h) * d[j] - a[j]) / 152.;
        }
        Some(map)
    }
    #[inline(always)]
    fn point(&self, x: f32, y: f32) -> Point {
        let cx = x - 82.;
        let cy = y - 82.;
        let d = (11552. - cx * cx - cy * cy) * self.radial;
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
    (a + b) / 608.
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
        m.radial = n as f32 * (0.005 / (165. * 165.));
        let mut score = 0;
        for a in 1..8 {
            for b in 1..8 {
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
    let radial = calibrate(f, &mut Map::fit(q)?, unsafe { TRACK });
    for _ in 0..4 {
        let mut m = Map::fit(q)?;
        m.radial = radial;
        let mut hits = 0;
        for x in 14..151 {
            if (gray(f.sample(m.point(x as f32, 0.))) < f.t) == (pilot(x) == 0) {
                hits += 1
            }
        }
        if hits > 104 {
            return Some((q, m));
        }
        q.rotate_left(1)
    }
    None
}
unsafe fn sample_grid(f: Frame, m: &Map) -> bool {
    let mut ruler = 0;
    for y in 0..N {
        for x in 0..N {
            let v = f.sample(m.point(x as f32, y as f32));
            SAMPLES[y * N + x] = v;
            if x % 20 == 2 && y % 20 != 2 && y >= 15 && y < 150 && x >= 15 && x < 150 {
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
// Eight unpacked RGB decisions fit in one scalar word. Each byte in that
// word holds a distinct position in the wire byte. All arithmetic is
// unsigned and deliberate wrapping occurs only in the bit gather.
#[inline(always)]
fn gather8(v: u64) -> u8 {
    (((v & 0x0101_0101_0101_0101).wrapping_mul(0x0102_0408_1020_4080)) >> 56) as u8
}
#[inline(always)]
unsafe fn put_word(q: usize, v: u64, keep: u32) {
    if keep & 1 == 0 {
        WORK[0][q] = gather8(v >> 1);
    }
    if keep & 2 == 0 {
        WORK[1][q] = gather8(v >> 2);
    }
    if keep & 4 == 0 {
        WORK[2][q] = gather8(v);
    }
}
#[inline(always)]
fn address(b: usize) -> usize {
    (b % ROWS) * 255 + b / ROWS
}
#[inline(always)]
fn decisions(c: [i16; 3], hi: [i32; 3]) -> u8 {
    (((c[0] as i32 >= hi[0]) as u8) << 2)
        | (((c[1] as i32 >= hi[1]) as u8) << 1)
        | ((c[2] as i32 >= hi[2]) as u8)
}
#[inline(always)]
unsafe fn classify(strength: i32, hi: &Means, keep: u32) {
    for byte in 0..LANES {
        let mut bits = 0u64;
        for bit in 0..8 {
            let i = byte * 8 + bit;
            let k = MAP[i] as usize;
            let mut c = SAMPLES[k];
            if strength != 0 && k > N && k < N * N - N && k % N > 0 && k % N < N - 1 {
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
            bits |= ((MASK[i] ^ decisions(c, hi[tile(k)])) as u64) << (bit * 8);
        }
        put_word(address(byte), bits, keep);
    }
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_decode")]
pub unsafe fn decode(width: usize, height: usize) -> u32 {
    decode_internal(width, height, false, false)
}
// The host opts in only after a full, CRC-validated FTQ triplet. Check
// just the next exposure for near-duplicates using the existing samples.
// A duplicate has no payload. A partial or torn frame never arms this path.
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v1_after_triplet")]
pub unsafe fn after_triplet(width: usize, height: usize) -> u32 {
    decode_internal(width, height, TRACK, false)
}
unsafe fn same_exposure(f: Frame, m: &Map) -> bool {
    // Each band must agree. Sample data cells, not the fixed locators.
    for band in 0..8 {
        let mut total = 0;
        for j in 0..32 {
            let i = (band * 32 + j) * BITS / 256;
            let k = MAP[i] as usize;
            let next = f.sample(m.point((k % N) as f32, (k / N) as f32));
            for c in 0..3 {
                total += (SAMPLES[k][c] - next[c]).abs() as i32;
            }
        }
        if total > 32 * 3 * 14 {
            return false;
        }
    }
    true
}
include!("exposure.rs");
include!("luminance.rs");
unsafe fn decode_internal(width: usize, height: usize, check: bool, pair: bool) -> u32 {
    if !pair {
        clear_pair()
    }
    let result = decode_single(width, height, check, pair);
    if result == 0 || result == 7 {
        clear_pair()
    }
    result
}
unsafe fn decode_single(width: usize, height: usize, check: bool, pair: bool) -> u32 {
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
    if check && same_exposure(f, &m) {
        DIAG |= 1 << 9;
        return 0;
    }
    if !sample_grid(f, &m) {
        return 0;
    }
    if pair && PENDING && SAMPLES == PREVIOUS {
        // No new sample at any cell. The next call must re-acquire.
        DIAG |= 512;
        return 0;
    }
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
    fold_exposure(recovered, pair)
}

// Like v4_is_panel, this is a routing check only, never a packet
// acknowledgement. It is called synchronously on the full camera
// frame and must not alter tracking or exposure history.
#[cfg(ft_receiver)]
#[export_name = "v1_is_panel"]
pub unsafe fn is_panel(width: usize, height: usize) -> u32 {
    if !(250..=4096).contains(&width) || !(250..=4096).contains(&height) || width * height > PIXELS
    {
        return 0;
    }
    let state = (LAST_BEND, TRACK);
    TRACK = false;
    let mut f = Frame {
        w: width as i32,
        h: height as i32,
        t: 128,
    };
    let ok = f.threshold() && f.locate().and_then(|q| orient(f, q)).is_some();
    (LAST_BEND, TRACK) = state;
    ok as u32
}
