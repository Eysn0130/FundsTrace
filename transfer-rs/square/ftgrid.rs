// FTS4. The 212 x 212 optical square has four quiet modules on each side.
// Every one of the nine 68 x 68 regions is a separately addressed FTQ2
// symbol protected by six shortened RS(246,206) words. The unused prefix
// of each systematic word is zero, including after correction.
#![cfg_attr(not(ft_receiver), no_std)]
#![allow(static_mut_refs)]
#[cfg(not(ft_receiver))]
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}
include!("sight.rs");
const S: usize = 212;
const H: usize = 212;
const N: usize = S - 8;
const M: usize = H - 8;
const DX: f32 = (N - 13) as f32;
const DY: f32 = (M - 13) as f32;
const TILES_X: usize = N.div_ceil(20);
const TILES_Y: usize = M.div_ceil(20);
const TILES: usize = TILES_X * TILES_Y;
const _: () =
    assert!(N * M <= u16::MAX as usize && N % 12 == 0 && M % 3 == 0 && TILES < 256 && N % 20 == 4);
// The mapping is immutable until the next init. Band-specific pixel counts
// are independent of the camera or of which channels have already decoded.
static mut BCOUNTS: [[i32; TILES]; BANDS] = [[0; TILES]; BANDS];
static mut TCOUNTS: [[i32; TILES]; BANDS] = [[0; TILES]; BANDS];
static mut LOCAL: [[u8; SPAN]; BANDS] = [[0; SPAN]; BANDS];
static mut MAP2: [[u16; SPAN]; BANDS] = [[0; SPAN]; BANDS];
static mut MASK2: [[u8; SPAN]; BANDS] = [[0; SPAN]; BANDS];
static mut PAIR: [u8; TOTAL] = [0; TOTAL];
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_width")]
pub fn width() -> usize {
    S
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_height")]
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
const K: usize = 215;
const ECC: usize = 255 - K;
const ROWS: usize = 6;
const SHORT: usize = 206;
const LENGTH: usize = SHORT + ECC;
const HOLE: usize = K - SHORT;
const _: () = assert!(LENGTH + HOLE == 255 && SHORT * ROWS >= 1024 + 207 && LENGTH >= 180);
const ORIENT: u32 = 0;
const BANDS: usize = 3;
const TOTAL: usize = CAP * BANDS;
const PILOTS: usize = 384;
const SPAN: usize = BITS + PILOTS;
const MODE: u32 = 0x46545334;
const WIDE: usize = ECC / 8;
const _: () = assert!(N * M < 65536 && ECC % 8 == 0);
const _: () = assert!(SHORT * ROWS == PREFIX + 12 && ROWS == 6);

const LANES: usize = LENGTH * ROWS;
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
static mut MAP: [u16; SPAN] = [0; SPAN];
static mut MASK: [u8; SPAN] = [0; SPAN];
static mut WORK: [[u8; LANES]; 3] = [[0; LANES]; 3];
static mut SAMPLES: [[i16; 3]; N * M] = [[0; 3]; N * M];
static mut LAST: [[f32; 2]; 4] = [[0.; 2]; 4];
static mut TRACK: bool = false;
static mut LOG: [usize; 256] = [0; 256];
static mut EXP: [u8; 512] = [0; 512];
// Tables are built once. No changes to the RS polynomial or wire bytes.
// Dense field products avoid two log lookups per term on damaged rows.
#[cfg(any(target_feature = "simd128", ft_full_scalar))]
static mut HIGH: [[u8; 16]; 256] = [[0; 16]; 256];
static mut PRODUCT: [[u8; 256]; 256] = [[0; 256]; 256];
// For each parity position, the low and high nibbles each contribute
// a vector of 40 syndromes. These are fixed for RS(255,215).
static mut SYND: [[[u64; WIDE]; 32]; ECC] = [[[0; WIDE]; 32]; ECC];
static mut GEN: [u8; ECC + 1] = [0; ECC + 1];
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_image")]
pub fn image() -> *mut u8 {
    core::ptr::addr_of_mut!(IMAGE).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_input")]
pub fn input() -> *mut u8 {
    core::ptr::addr_of_mut!(PAIR).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_cells")]
pub fn cells() -> *mut u8 {
    core::ptr::addr_of_mut!(CELLS).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_points")]
pub fn points() -> *mut f32 {
    core::ptr::addr_of_mut!(POINTS).cast()
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_length")]
pub fn length() -> usize {
    unsafe { LEN }
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_reset")]
pub fn reset() {
    unsafe {
        SIGHT = UNSEEN;
        DELTA = 0;
        HAVE_MARK = 0;
        LAST_MARK = [[0; 3]; 3];
        TRACK = false;
        SKIPPED = 0;
        CORRECTED.fill([0; LANES]);
        BYTES.fill(0);
        PAIR.fill(0);
        SAMPLES.fill([0; 3]);
        #[cfg(any(target_feature = "simd128", ft_full_scalar))]
        {
            #[cfg(all(ft_full_scalar, not(ft_integer_kernel)))]
            maps::PALETTE.fill(0);
            PIX.fill([0; COUNT]);
            GUIDE.fill(0);
            FOUND.fill(0);
            end_split();
            PILOT_FIT = PilotFit::empty();
            SATURATED = false;
            OLD.fill([0; STRIP * 3]);

            SIGNS.fill([[0; SIZE_S]; 3]);
            SEEDED = false;
            COLLECT = false;
            BOOSTED = 0;
            ATTEMPT = 0;
            RESCUED = 0;
            FIT = None;
            ELIGIBLE = false;
        }
        WORK.fill([0; LANES]);
        LEN = 0;
        LAST_BEND = 0;
        retire_models();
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
static mut TABLE: [[u64; WIDE]; 256] = [[0; WIDE]; 256];
// Eight successive zero advances. Each table entry is one symbol's
// contribution at its original position in an eight-byte chunk.
static mut STRIPE: [[[u64; WIDE]; 256]; 8] = [[[0; WIDE]; 256]; 8];
// Chien probes use the same field and the same 255 nonzero points.
// Pack eight independent evaluations in each word. GF addition is XOR,
// so the low and high coefficient nibbles contribute independently.
static mut PROBES: [[[u64; 32]; 32]; ECC / 2] = [[[0; 32]; 32]; ECC / 2];
unsafe fn prepare_probes() {
    for power in 1..=ECC / 2 {
        for group in 0..32 {
            for nibble in 0..32 {
                let value = if nibble < 16 {
                    nibble
                } else {
                    (nibble - 16) << 4
                };
                let mut entries = [0u8; 8];
                for i in 0..8 {
                    entries[i] = mul(value as u8, EXP[((group * 8 + i + 1) * power) % 255]);
                }
                PROBES[power - 1][nibble][group] = u64::from_le_bytes(entries);
            }
        }
    }
}
fn remainder(b: &[u8]) -> [u8; ECC] {
    let mut w = [0u64; WIDE];
    for &v in &b[..K % 8] {
        let feedback = unsafe { &TABLE[(v ^ w[0] as u8) as usize] };
        for j in 0..WIDE - 1 {
            w[j] = (w[j] >> 8) ^ (w[j + 1] << 56) ^ feedback[j]
        }
        w[WIDE - 1] = (w[WIDE - 1] >> 8) ^ feedback[WIDE - 1];
    }
    for chunk in b[K % 8..K].chunks_exact(8) {
        let key = (w[0] ^ u64::from_le_bytes(chunk.try_into().unwrap())).to_le_bytes();
        let rows = unsafe {
            [
                &STRIPE[7][key[0] as usize],
                &STRIPE[6][key[1] as usize],
                &STRIPE[5][key[2] as usize],
                &STRIPE[4][key[3] as usize],
                &STRIPE[3][key[4] as usize],
                &STRIPE[2][key[5] as usize],
                &STRIPE[1][key[6] as usize],
                &STRIPE[0][key[7] as usize],
            ]
        };
        for j in 0..WIDE {
            w[j] = (if j + 1 < WIDE { w[j + 1] } else { 0 })
                ^ rows[0][j]
                ^ rows[1][j]
                ^ rows[2][j]
                ^ rows[3][j]
                ^ rows[4][j]
                ^ rows[5][j]
                ^ rows[6][j]
                ^ rows[7][j];
        }
    }
    let mut out = [0u8; ECC];
    for i in 0..WIDE {
        out[i * 8..i * 8 + 8].copy_from_slice(&w[i].to_le_bytes())
    }
    out
}
fn parity_full(b: &mut [u8]) {
    let p = remainder(b);
    b[K..].copy_from_slice(&p)
}
// Berlekamp-Massey, batched Chien search and Forney correction over GF(256).
// A payload-level CRC also rejects any miscorrection on frames beyond the bound.
fn correct_full(b: &mut [u8]) -> bool {
    // XOR the valid systematic codeword for this prefix. Every syndrome
    // is unchanged; the leading K zero coefficients need no evaluation.
    let mut residual = remainder(b);
    if residual == b[K..] {
        return true;
    }
    for j in 0..ECC {
        residual[j] ^= b[K + j]
    }
    let mut words = [0u64; WIDE];
    for (i, &v) in residual.iter().enumerate() {
        if v == 0 {
            continue;
        }
        let row = unsafe { &SYND[i] };
        let (lo, hi) = (&row[(v & 15) as usize], &row[16 + (v >> 4) as usize]);
        for j in 0..WIDE {
            words[j] ^= lo[j] ^ hi[j]
        }
    }
    let mut s = [0; ECC];
    for j in 0..WIDE {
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
        let first = gap;
        #[cfg(target_feature = "simd128")]
        let first = if gap + 16 <= ECC + 1 {
            // Update only the first min(16, old_degree+1) coefficients.
            // Field multiplication distributes over low and high nibbles.
            unsafe {
                let src = v128_load(old.as_ptr().cast());
                let lo = v128_load(PRODUCT[f as usize].as_ptr().cast());
                let hi = v128_load(HIGH[f as usize].as_ptr().cast());
                let p = i8x16_swizzle(lo, v128_and(src, i8x16_splat(15)));
                let q = i8x16_swizzle(hi, u8x16_shr(src, 4));
                let idx = i8x16(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15);
                let valid = i8x16_le(idx, i8x16_splat(old_degree as i8));
                let dst = c.as_mut_ptr().add(gap).cast();
                v128_store(
                    dst,
                    v128_xor(v128_load(dst), v128_and(valid, v128_xor(p, q))),
                );
            }
            first + 16
        } else {
            first
        };
        for j in first..=(gap + old_degree).min(ECC) {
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
    let mut values = [u64::from_le_bytes([c[0]; 8]); 32];
    for j in 1..=degree {
        let v = c[j];
        if v == 0 {
            continue;
        }
        let probes = unsafe { &PROBES[j - 1] };
        let lo = &probes[(v & 15) as usize];
        let hi = &probes[16 + (v >> 4) as usize];
        #[cfg(not(target_feature = "simd128"))]
        for k in 0..32 {
            values[k] ^= lo[k] ^ hi[k];
        }
        #[cfg(target_feature = "simd128")]
        unsafe {
            for k in (0..32).step_by(2) {
                let dst = values.as_mut_ptr().add(k).cast();
                let x = v128_load(lo.as_ptr().add(k).cast());
                let y = v128_load(hi.as_ptr().add(k).cast());
                v128_store(dst, v128_xor(v128_load(dst), v128_xor(x, y)));
            }
        }
    }
    // The word test can only rule out an all-nonzero group. Confirm each
    // root byte separately and omit the spare position 255.
    'roots: for (k, &v) in values.iter().enumerate() {
        if v.wrapping_sub(0x0101010101010101) & !v & 0x8080808080808080 == 0 {
            continue;
        }
        for (offset, digit) in v.to_le_bytes().into_iter().enumerate() {
            let at = k * 8 + offset;
            if digit == 0 && at < 255 {
                roots[found] = at;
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
fn parity(b: &mut [u8]) {
    let mut w = [0u8; 255];
    w[HOLE..K].copy_from_slice(&b[..SHORT]);
    parity_full(&mut w);
    b[SHORT..].copy_from_slice(&w[K..])
}
fn correct(b: &mut [u8]) -> bool {
    let mut w = [0u8; 255];
    w[HOLE..].copy_from_slice(b);
    if !correct_full(&mut w) || w[..HOLE].iter().any(|&v| v != 0) {
        return false;
    }
    b.copy_from_slice(&w[HOLE..]);
    true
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
    if noise(x as u32 * 17413 + 64) & 256 == 0 {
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
    if x == 62 || x == 102 {
        return Some(if y % 2 == 0 { 0 } else { 7 });
    }
    None
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_init")]
pub unsafe fn init() -> u32 {
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        end_split();
        SPLIT_INIT = false;
    }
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
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    for i in 0..256 {
        let mut b = [0u8; 8];
        for j in 0..8 {
            b[j] = ((i >> j) & 1) as u8
        }
        EXPAND_GUIDE[i] = u64::from_le_bytes(b);
        for k in 0..16 {
            HIGH[i][k] = PRODUCT[i][k << 4];
        }
    }
    prepare_probes();
    for pos in 0..ECC {
        for n in 0..32 {
            let x = if n < 16 {
                n as u8
            } else {
                ((n - 16) << 4) as u8
            };
            for w in 0..WIDE {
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
        for i in 0..WIDE {
            let mut row = [0; 8];
            for j in 0..8 {
                row[j] = mul(f as u8, GEN[i * 8 + j + 1])
            }
            TABLE[f][i] = u64::from_le_bytes(row)
        }
    }
    STRIPE[0] = TABLE;
    for i in 1..8 {
        for k in 0..256 {
            let a = STRIPE[i - 1][k];
            let row = TABLE[a[0] as u8 as usize];
            for j in 0..WIDE {
                STRIPE[i][k][j] =
                    (a[j] >> 8) ^ (if j + 1 < WIDE { a[j + 1] << 56 } else { 0 }) ^ row[j];
            }
        }
    }
    // Index each third separately. Keep calibration cells distributed
    // evenly across the payload, including the margins near the finders.
    let mut cursor = [[0usize; 3]; BANDS];
    TCOUNTS.fill([0; TILES]);
    BCOUNTS.fill([0; TILES]);
    let mut rng = 0x72538fa9;
    for y in 0..M {
        for x in 0..N {
            let k = (y + GUARD) * S + x + GUARD;
            if let Some(v) = fixed(x, y) {
                CELLS[k] = v;
                continue;
            }
            rng = noise(rng);
            CELLS[k] = (rng & 7) as u8;
            let id = y * 3 / M;
            let c = x * 3 / N;
            let n = cursor[id][c];
            if n >= SPAN / 3 {
                continue;
            }
            // 128 distributed pilots per region.
            let pilots = (n * (PILOTS / 3)) / (SPAN / 3);
            let i = if (n + 1) * (PILOTS / 3) / (SPAN / 3) > pilots {
                BITS + c * (PILOTS / 3) + pilots
            } else {
                let t = n - pilots;
                (t / 16) * 48 + c * 16 + t % 16
            };
            let t = tile(y * N + x);
            #[cfg(any(target_feature = "simd128", ft_full_scalar))]
            {
                SUPPORT[y * N + x] = -1;
            }
            LOCAL[id][i] = t as u8;
            TCOUNTS[id][t] += 1;
            if i < BITS {
                BCOUNTS[id][t] += 1;
            }
            MAP2[id][i] = (y * N + x) as u16;
            MASK2[id][i] = CELLS[k];
            cursor[id][c] += 1;
        }
    }
    if cursor != [[SPAN / 3; 3]; BANDS] {
        return 0;
    }
    TRACK = false;
    retire_models();
    PAIR.fill(0);
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        init_strip_crc();
        init_gather();
        SPLIT_INIT = true;
    }
    MODE
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_encode")]
pub unsafe fn encode(len: usize) -> usize {
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    end_split();
    if len != TOTAL {
        return 0;
    }
    for id in 0..BANDS {
        band(id);
        BYTES.copy_from_slice(&PAIR[id * CAP..(id + 1) * CAP]);
        if encode_band(CAP) == 0 {
            return 0;
        }
    }
    S * H
}
// Only the zero extension gap is elided. Reject any nonzero tail.
const PREFIX: usize = SHORT * ROWS - 12;
fn address(band: usize, p: usize, r: usize) -> (usize, usize) {
    if ORIENT & (1 << band) != 0 {
        (p, r)
    } else {
        (r / 2, 2 * p + r % 2)
    }
}
unsafe fn encode_band(_len: usize) -> usize {
    for p in 0..3 {
        let mut body = [0u8; ROWS * SHORT];
        let src = &BYTES[p * PART..(p + 1) * PART];
        if src[PREFIX..PART - 4].iter().any(|&x| x != 0) {
            return 0;
        }
        body[..PREFIX].copy_from_slice(&src[..PREFIX]);
        body[PREFIX..PREFIX + 4].copy_from_slice(&src[PART - 4..]);
        body[PREFIX + 4..PREFIX + 8].copy_from_slice(&[0xda, 0x5a, BAND as u8, p as u8]);
        let chk = crc(&body[..PREFIX + 8]);
        body[PREFIX + 8..].copy_from_slice(&chk.to_le_bytes());
        for r in 0..ROWS {
            let (channel, z) = address(BAND, p, r);
            let block = &mut WORK[channel][z * LENGTH..(z + 1) * LENGTH];
            block[..SHORT].copy_from_slice(&body[r * SHORT..(r + 1) * SHORT]);
            parity(block)
        }
    }
    for i in 0..BITS {
        let k = MAP[i] as usize;
        let index = (i / 8 % ROWS) * LENGTH + i / (8 * ROWS);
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
// 'mask' represents channels used as colour guides. A tile can be
// delivered independently even if the same colour in another tile fails.
static mut GOT: u32 = 0;
static mut FIXED: [[bool; ROWS]; 3] = [[false; ROWS]; 3];
static mut CORRECTED: [[u8; LANES]; 3] = [[0; LANES]; 3];
unsafe fn repair_channels(mut mask: u32) -> u32 {
    for channel in 0..3 {
        if mask & (1 << channel) != 0 {
            continue;
        }
        let mut full = true;
        for tile in 0..3 {
            for j in 0..2 {
                let r = tile * 2 + j;
                let block = &mut WORK[channel][r * LENGTH..(r + 1) * LENGTH];
                let fixed = &mut CORRECTED[channel][r * LENGTH..(r + 1) * LENGTH];
                if FIXED[channel][r] {
                    block.copy_from_slice(fixed)
                } else if correct(block) {
                    fixed.copy_from_slice(block);
                    FIXED[channel][r] = true
                } else {
                    full = false;
                    break;
                }
            }
        }
        if full {
            mask |= 1 << channel
        }
    }
    mask
}
unsafe fn unpack(mask: u32) -> u32 {
    let mask = match SHARP_MASK.take() {
        Some(recovered) => recovered,
        None => repair_channels(mask),
    };
    commit_slots();
    mask
}
unsafe fn commit_slots() {
    observe_header();
    'pkt: for p in 0..3 {
        if GOT & (1 << p) != 0 {
            continue;
        }
        let mut body = [0u8; ROWS * SHORT];
        for r in 0..ROWS {
            let (channel, z) = address(BAND, p, r);
            if !FIXED[channel][z] {
                continue 'pkt;
            }
            body[r * SHORT..(r + 1) * SHORT]
                .copy_from_slice(&CORRECTED[channel][z * LENGTH..z * LENGTH + SHORT])
        }
        if body[PREFIX + 4..PREFIX + 8] != [0xda, 0x5a, BAND as u8, p as u8]
            || crc(&body[..PREFIX + 8]).to_le_bytes() != body[PREFIX + 8..]
        {
            continue;
        }
        let slot = &mut BYTES[p * PART..(p + 1) * PART];
        slot[..PREFIX].copy_from_slice(&body[..PREFIX]);
        slot[PART - 4..].copy_from_slice(&body[PREFIX..PREFIX + 4]);
        GOT |= 1 << p;
    }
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
        #[cfg(not(target_feature = "simd128"))]
        for y in (0..self.h).step_by(6) {
            for x in (0..self.w).step_by(5) {
                h[self.lum(x, y) as usize] += 1;
                n += 1
            }
        }
        #[cfg(target_feature = "simd128")]
        for y in (0..self.h).step_by(6) {
            let start = (self.w * y * 4) as usize;
            let row = unsafe { &IMAGE[start..start + self.w as usize * 4] };
            // Eight samples, still at x=0,5,10,... on every sixth row.
            // A partial group always ends on an RGBA pixel boundary.
            let mut groups = row.chunks_exact(160);
            for block in groups.by_ref() {
                let get = |at: usize| {
                    let p = u32::from_le_bytes(block[at..at + 4].try_into().unwrap());
                    let v = (p & 255) + ((p >> 7) & 510) + ((p >> 16) & 255);
                    (v >> 2) as usize
                };
                for x in 0..8 {
                    h[get(x * 20)] += 1;
                }

                n += 8;
            }
            for p in groups.remainder().chunks(20) {
                let lum = (p[0] as usize + 2 * p[1] as usize + p[2] as usize) >> 2;
                h[lum] += 1;
                n += 1;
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
                unsafe {
                    SIGHT.contrast = (i - lo).min(255) as u8;
                }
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
    fn locate(self, nearby: Option<(Quad, f32)>) -> Option<Quad> {
        let mut candidates = [([0f32; 2], 0f32, 0usize); 24];
        let mut n = 0;
        #[cfg(not(target_feature = "simd128"))]
        let threshold = ((1024 - 4 * self.t) as u64) * 0x1_0000_0001;
        for y in (1..self.h - 1).step_by(3) {
            // Every fourth row still covers the whole field to veto competing finders.
            // Keep the exact global row phase and scan every transition on
            // each eligible row. This preserves candidate counts and the
            // final subpixel measurements, including left-edge runs.
            if let Some((ref previous, radius)) = nearby {
                if y % 12 != 1 && previous.iter().all(|p| (p[1] - y as f32).abs() > radius) {
                    continue;
                }
            }
            let mut start = [0i32; 6];
            let mut last = 0u32;
            let mut black = false;
            let mut changes = 0u32;
            let mut base = -16i32;
            loop {
                if changes == 0 {
                    base += 16;
                    if base >= self.w {
                        break;
                    }
                    let count = (self.w - base).min(16);
                    let mut flags = 0u32;
                    if count == 16 {
                        #[cfg(not(target_feature = "simd128"))]
                        {
                            // A pair of 32-bit lanes, including all RGBA values.
                            // black iff R + 2G + B < 4 * threshold.
                            let at = ((y * self.w + base) * 4) as usize;
                            let line = unsafe { &IMAGE[at..at + 64] };
                            let pair = |k: usize| {
                                let p = u64::from_le_bytes(line[k..k + 8].try_into().unwrap());
                                let r = p & 0xff_0000_00ff;
                                let g = (p >> 7) & 0x1fe_0000_01fe;
                                let b = (p >> 16) & 0xff_0000_00ff;
                                ((r + g + b + threshold) & 0x400_0000_0400) >> 10
                            };
                            let bits = pair(0)
                                | (pair(8) << 2)
                                | (pair(16) << 4)
                                | (pair(24) << 6)
                                | (pair(32) << 8)
                                | (pair(40) << 10)
                                | (pair(48) << 12)
                                | (pair(56) << 14);
                            flags = !(bits as u32 | (bits >> 31) as u32) & 0xffff;
                        }
                        #[cfg(target_feature = "simd128")]
                        {
                            let at = ((y * self.w + base) * 4) as usize;
                            let row = unsafe { IMAGE.as_ptr().add(at) };
                            // count == 16 ensures that all 64 bytes are readable.
                            flags = unsafe { finder_flags(row, self.t) };
                        }
                    } else {
                        for k in 0..count {
                            flags |= ((self.lum(base + k, y) < self.t) as u32) << k;
                        }
                    }
                    changes = (flags ^ ((flags << 1) | last)) & ((1 << count) - 1);
                    last = flags >> (count - 1);
                    if changes == 0 {
                        continue;
                    }
                }
                let x = base + changes.trailing_zeros() as i32;
                changes &= changes - 1;
                black = !black;
                start = [start[1], start[2], start[3], start[4], start[5], x];
                if black {
                    continue;
                }
                let w = x - start[0];
                if w < 20 || w > self.w.min(self.h) / 6 {
                    continue;
                }
                // Reject impossible outer-ring widths using integer math.
                // The original subpixel comparison below still handles ties.
                if (65 * (x - start[4]) - 10 * w).abs() > 3 * w {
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
        unsafe {
            SIGHT.anchors = SIGHT
                .anchors
                .max(candidates[..n].iter().filter(|k| k.2 >= 2).count().min(4) as u8);
        }
        if let Some((prior, radius)) = nearby {
            // This shortcut is only for four unambiguous finder clusters
            // well inside the search bands. Re-scan on weak, duplicate,
            // displaced or extra marks. Sorting/refinement remain unchanged.
            if n != 4 {
                return None;
            }
            let mut seen = 0;
            for (v, p, votes) in &candidates[..4] {
                if *votes < 4 {
                    return None;
                }
                let mut matched = 0;
                for (j, prev) in prior.iter().enumerate() {
                    if (v[0] - prev[0]).abs() < radius && (v[1] - prev[1]).abs() + 5. * p < radius {
                        matched |= 1 << j;
                    }
                }
                if matched == 0 || matched & (matched - 1) != 0 || seen & matched != 0 {
                    return None;
                }
                seen |= matched;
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
        if self.radial == 0. {
            let x = x - 6.;
            let y = y - 6.;
            let s = 1. / (1. + x * self.g + y * self.h);
            return [
                (self.u[0] * x + self.v[0] * y + self.w[0]) * s,
                (self.u[1] * x + self.v[1] * y + self.w[1]) * s,
            ];
        }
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
    // Every target in this search remains within [0,DX] x [0,DY]
    // including the maximum bend. With nonnegative projection and a
    // positive denominator the bilinear sampler always produces 0..255.
    // Otherwise simply omit the score bound (signed edge extrapolation).
    let bounded = 1. + (m.g * DX).min(0.) + (m.h * DY).min(0.) > 0.
        && (0..2).all(|i| (m.u[i] * DX).min(0.) + (m.v[i] * DY).min(0.) + m.w[i] >= 0.);
    // Visit zero first. Ties must still select the lowest original index.
    'bend: for step in 0..=hi - lo {
        let n = if lo <= 0 && hi >= 0 {
            if step == 0 {
                0
            } else if step <= -lo {
                lo + step - 1
            } else {
                lo + step
            }
        } else {
            lo + step
        };
        m.radial = n as f32 * (0.005 / ((N * M) as f32));
        let mut score = -n.abs() * 60;
        for a in 1..N / 20 {
            let x = (a * 20 + 2) as f32;
            #[cfg(target_feature = "simd128")]
            let mut scored = 0;
            for b in 1..M / 20 {
                #[cfg(target_feature = "simd128")]
                {
                    if b <= scored {
                        continue;
                    }
                    if b + 3 < M / 20 {
                        if let Some(s) = crosses4(f, m, x, (b * 20 + 2) as f32) {
                            score += s;
                            scored = b + 3;
                            continue;
                        }
                    }
                }
                let y = (b * 20 + 2) as f32;
                let line =
                    |j: f32| gray(f.sample(m.point(x + j, y))) + gray(f.sample(m.point(x, y + j)));
                score += 255 - 2 * gray(f.sample(m.point(x, y))) + line(-1.) + line(1.)
                    - line(-2.)
                    - line(2.);
            }
            // Each cross adds at most five differences of 255.
            let remaining = ((N / 20 - 1 - a) * (M / 20 - 1)) as i32;
            if bounded && score + remaining * 1275 < best {
                continue 'bend;
            }
        }
        if score > best || (score == best && best > 0 && n < pick) {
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
    let ratio = dist(q[0], q[3]) * DX * DX / (dist(q[0], q[1]) * DY * DY);
    unsafe {
        SIGHT.phase = SIGHT.phase.max(3);
    }
    if !(0.48..2.1).contains(&ratio) {
        return None;
    }
    for _ in 0..4 {
        let radial = calibrate(f, &mut Map::fit(q)?, unsafe { TRACK });
        let mut m = Map::fit(q)?;
        m.radial = radial;
        let mut hits = 0;
        for x in 14..N - 14 {
            if (gray(f.sample(m.point(x as f32, 0.))) < f.t) == (pilot(x) == 0) {
                hits += 1
            }
        }
        unsafe {
            SIGHT.pilots = SIGHT.pilots.max((hits * 100 / (N - 28)) as u8);
        }
        if hits > (N - 28) * 76 / 100 {
            return Some((q, m));
        }
        q.rotate_left(1)
    }
    None
}
unsafe fn sample_grid(f: Frame, m: &Map) -> bool {
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        SATURATED = false;
    }
    // A fully omitted band cannot contribute a packet. Its neighbours
    // still require two rows on each side for colour deconvolution.
    // Check both rulers on this exposure, even inside omitted bands.
    const HEIGHT: usize = M / BANDS;
    for y in 0..M {
        let row = y / HEIGHT;
        if SKIPPED != 0 && SKIPPED >> (3 * row) & 7 == 7 && (2..HEIGHT - 2).contains(&(y % HEIGHT))
        {
            for x in [62, 102] {
                SAMPLES[y * N + x] = f.sample(m.point(x as f32, y as f32));
            }
            continue;
        }
        #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
        for x in 0..N {
            SAMPLES[y * N + x] = f.sample(m.point(x as f32, y as f32));
        }
        #[cfg(ft_full_scalar)]
        sample::sample_line(f, m, y);
        #[cfg(target_feature = "simd128")]
        for x in (0..N).step_by(4) {
            four(f, m, x, y)
        }
    }
    let mut ruler = 0;
    for y in 15..M - 15 {
        if y % 20 == 2 {
            continue;
        }
        for x in [62, 102] {
            let v = SAMPLES[y * N + x];
            ruler += if (gray(v) < f.t) == (y % 2 == 0) {
                1
            } else {
                -1
            }
        }
    }
    ruler * 315 > 300 * (M as i32 - 30)
}
// Camera YUV 4:2:0 conversion blurs chroma more strongly than luminance.
// Invert a compact separable blur on chroma, preserving luminance edges.
#[inline(always)]
fn yuv(c: [i16; 3]) -> i32 {
    (77 * c[0] as i32 + 150 * c[1] as i32 + 29 * c[2] as i32 + 128) >> 8
}
include!("unmix.rs");
include!("temporal.rs");
#[cfg(any(target_feature = "simd128", ft_full_scalar))]
include!("vector.rs");
#[cfg(any(target_feature = "simd128", ft_full_scalar))]
include!("overlap.rs");
// Only the final retry writes this handoff. The module is synchronous,
// calls no host functions, and unpack consumes it immediately. The first
// passes must still preserve all channel guides for the unmix stage.
static mut SHARP_MASK: Option<u32> = None;
#[inline(always)]
unsafe fn classify_byte(strength: i32, hi: &Means, keep: u32, byte: usize) {
    let mut lanes = 0u32;
    for bit in 0..8 {
        let i = byte * 8 + bit;
        let k = MAP[i] as usize;
        let tile = LOCAL[BAND][i] as usize;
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
    let index = (byte % ROWS) * LENGTH + byte / ROWS;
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
#[inline(always)]
unsafe fn classify(strength: i32, hi: &Means, keep: u32) {
    if strength == 0 {
        for byte in 0..LANES {
            classify_byte(0, hi, keep, byte)
        }
        return;
    }
    // A failed word ends this channel within a physical region,
    // as in unpack. Other colours may still use the same sampled bytes.
    // with a fresh opportunity for every adjacent region.
    let mut complete = 7u32;
    for tile in 0..3 {
        let mut active = if ORIENT & (1 << BAND) != 0 {
            complete & !keep
        } else {
            7 ^ keep
        };
        for row in tile * 2..tile * 2 + 2 {
            let fixed = FIXED[0][row] as u32
                | ((FIXED[1][row] as u32) << 1)
                | ((FIXED[2][row] as u32) << 2);
            let needed = active & !fixed;
            if needed == 0 {
                continue;
            }
            for k in 0..LENGTH {
                #[cfg(target_feature = "simd128")]
                if sharp_byte(hi, !needed, k * ROWS + row) {
                    continue;
                }
                classify_byte(strength, hi, !needed, k * ROWS + row)
            }
            for ch in 0..3 {
                let flag = 1 << ch;
                if needed & flag == 0 {
                    continue;
                }
                let span = row * LENGTH..(row + 1) * LENGTH;
                let block = &mut WORK[ch][span.clone()];
                if correct(block) {
                    CORRECTED[ch][span].copy_from_slice(block);
                    FIXED[ch][row] = true;
                } else {
                    active &= !flag;
                    complete &= !flag;
                }
            }
        }
    }
    SHARP_MASK = Some(complete);
}
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_decode")]
pub unsafe fn decode(width: usize, height: usize) -> u32 {
    after_verified(width, height, 0)
}
include!("luminance.rs");
static mut SKIPPED: u32 = 0;
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_skipped")]
pub unsafe fn skipped() -> u32 {
    SKIPPED
}
// Compare cells only for positions the host has validated. A partial
// match may save work but can never create an acknowledgement or a byte.
// Every non-skipped packet must still pass RS, both slot CRCs and routing.
#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_after_verified")]
pub unsafe fn after_verified(width: usize, height: usize, verified: u32) -> u32 {
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        ACTIVE_JOB = None;
    }
    // Never rely on a second-old exposure. The caller normally
    // supplies only accepted locations from the immediately prior read.
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        BOOSTED = 0;
        ATTEMPT = 0;
    }
    let verified = if LEN != 0 { verified & !SKIPPED } else { 0 };
    // A recovered slot is not a clean reference for another read.
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    let verified = {
        let clean = verified & !RESCUED;
        RESCUED = 0;
        clean
    };
    SKIPPED = 0;
    PAIR.fill(0);
    // Even a one-line sensor resize invalidates the optical coordinates.
    // Never suppress packets using checks against the old sampling plane.
    if SIZE != (width, height) {
        TRACK = false;
        LAST_BEND = 0;
    }
    let mask = acquire(width, height, if TRACK { verified & 511 } else { 0 });
    BYTES.fill(0);
    LEN = if mask == 0 { 0 } else { TOTAL };
    mask
}
// Unchanged geometry-independent probe offsets. The on-screen
// addresses are still looked up using the current spatial band.
const SPREAD: [[u16; 24]; 4] = {
    let mut out = [[0; 24]; 4];
    let mut zone = 0;
    while zone < 4 {
        let mut j = 0;
        while j < 24 {
            let y = (zone / 2) * (LENGTH / 2) + (j * 53 + zone * 7) % (LENGTH / 2);
            let bit = (zone % 2) * 8 + (j * 5 + y * 3) % 8;
            out[zone][j] = (y * 48 + bit) as u16;
            j += 1;
        }
        zone += 1;
    }
    out
};
// Compare every channel at the four original probes. inside4 uses
// identical Q6 weights. Clipped groups still use the signed sampler.
#[cfg(any(target_feature = "simd128", ft_full_scalar))]
#[inline(always)]
unsafe fn differences(f: Frame, m: &Map, pos: [usize; 4]) -> [v128; 4] {
    let points = |div: bool| {
        let c = |k: usize| {
            if div {
                (pos[k] / N) as f32
            } else {
                (pos[k] % N) as f32
            }
        };
        f32x4(c(0), c(1), c(2), c(3))
    };
    let prev = |k: usize| {
        let v = SAMPLES[pos[k]];
        i32x4(v[0] as i32, v[1] as i32, v[2] as i32, 0)
    };
    let rgb = i32x4(-1, -1, -1, 0);
    if let Some(q) = inside4(f, m, points(false), points(true)) {
        let diff = |k: usize| v128_and(i32x4_abs(i32x4_sub(q[k], prev(k))), rgb);
        return [diff(0), diff(1), diff(2), diff(3)];
    }
    let diff = |k: usize| {
        let v = f.sample(m.point((pos[k] % N) as f32, (pos[k] / N) as f32));
        i32x4_abs(i32x4_sub(
            i32x4(v[0] as i32, v[1] as i32, v[2] as i32, 0),
            prev(k),
        ))
    };
    [diff(0), diff(1), diff(2), diff(3)]
}
unsafe fn same_tile(f: Frame, m: &Map, row: usize, col: usize) -> bool {
    let map = &MAP2[row];
    #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
    let sample = |k: usize| f.sample(m.point((k % N) as f32, (k / N) as f32));
    // A changing slot index rejects most fresh images immediately.
    // Keep every existing file id, ordinal and parity probe. Also test
    // the slot CRC stored in the last RS row, away from the header.
    if col == 0 || ORIENT & (1 << row) == 0 {
        let (_, z) = address(row, col, 0);
        let (_, tail) = address(row, col, ROWS - 1);
        let exact = |r: usize, b: usize| {
            let start = (b * ROWS + r) * 8;
            #[cfg(any(target_feature = "simd128", ft_full_scalar))]
            for i in [start, start + 4] {
                let [a, b, c, d] = differences(
                    f,
                    m,
                    [
                        map[i] as usize,
                        map[i + 1] as usize,
                        map[i + 2] as usize,
                        map[i + 3] as usize,
                    ],
                );
                if v128_any_true(i32x4_gt(
                    i32x4_max(i32x4_max(a, b), i32x4_max(c, d)),
                    i32x4_splat(10),
                )) {
                    return false;
                }
            }
            #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
            for &pos in &map[start..start + 8] {
                let k = pos as usize;
                let q = sample(k);
                for c in 0..3 {
                    if (SAMPLES[k][c] - q[c]).abs() > 10 {
                        return false;
                    }
                }
            }
            true
        };
        for byte in [
            7,
            11,
            6,
            8,
            9,
            10,
            16,
            17,
            18,
            19,
            20,
            21,
            22,
            23,
            SHORT,
            SHORT + 1,
            SHORT + 2,
            SHORT + 3,
            SHORT + 4,
            SHORT + 5,
            SHORT + 6,
            SHORT + 7,
        ] {
            if !exact(z, byte) {
                return false;
            }
        }
        for byte in PREFIX % SHORT..PREFIX % SHORT + 4 {
            if !exact(tail, byte) {
                return false;
            }
        }
    }
    // Agreement is still required independently in all four quadrants.
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    for zone in &SPREAD {
        let mut sums = i32x4_splat(0);
        let index = |i: usize| map[zone[i] as usize + 16 * col] as usize;
        for j in (0..24).step_by(4) {
            let [a, b, c, d] =
                differences(f, m, [index(j), index(j + 1), index(j + 2), index(j + 3)]);
            sums = i32x4_add(sums, i32x4_add(i32x4_add(a, b), i32x4_add(c, d)));
        }
        // Each term is non-negative. Compare the identical zone sum.
        if i32x4_extract_lane::<0>(sums)
            + i32x4_extract_lane::<1>(sums)
            + i32x4_extract_lane::<2>(sums)
            > 24 * 3 * 10
        {
            return false;
        }
    }
    #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
    for zone in &SPREAD {
        let mut residual = 0;
        for &offset in zone {
            let k = map[offset as usize + 16 * col] as usize;
            let q = sample(k);
            for c in 0..3 {
                residual += (SAMPLES[k][c] - q[c]).abs() as i32;
            }
            if residual > 24 * 3 * 10 {
                return false;
            }
        }
    }
    true
}
unsafe fn acquire(width: usize, height: usize, verified: u32) -> u32 {
    SIGHT = UNSEEN;
    SIGHT.phase = 1;
    DELTA = 0;
    if SIZE != (width, height) {
        HAVE_MARK = 0;
    }
    let trust = begin_exposure(verified, width, height);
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
    SIGHT.phase = 2;
    let mut located = None;
    let was_tracking = TRACK;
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
    if located.is_none() && was_tracking {
        let prior = LAST;
        let span = |k: usize| {
            let lo = prior.iter().map(|v| v[k]).fold(f32::INFINITY, f32::min);
            let hi = prior.iter().map(|v| v[k]).fold(f32::NEG_INFINITY, f32::max);
            hi - lo
        };
        // Only a large tracked symbol is eligible. Small targets and
        // ambiguous backgrounds always use the complete candidate set.
        if span(0) > width as f32 * 0.58 && span(1) > height as f32 * 0.58 {
            let radius = (pitch(prior) * 32.).clamp(55., 116.);
            let bend = LAST_BEND;
            located = f.locate(Some((prior, radius))).and_then(|q| orient(f, q));
            // Require intact alternating rulers across the interior. A
            // partial second symbol, occlusion or torn exposure may put
            // other candidates between the search bands. In that case use
            // the same full-frame decision as a cold acquisition.
            if let Some((_, ref map)) = located {
                for band in (15..M - 15).step_by(20) {
                    let mut wrong = 0;
                    for y in band..(band + 20).min(M - 15) {
                        if y % 20 == 2 {
                            continue;
                        }
                        for x in [62., 102.] {
                            let dark = gray(f.sample(map.point(x, y as f32))) < f.t;
                            wrong += (dark != (y % 2 == 0)) as i32;
                        }
                    }
                    if wrong > 6 {
                        located = None;
                        break;
                    }
                }
            }
            if located.is_none() {
                LAST_BEND = bend;
            }
        }
    }
    if located.is_none() {
        located = f.locate(None).and_then(|q| orient(f, q))
    }
    let Some((q, m)) = located else { return 0 };
    for i in 0..4 {
        POINTS[2 * i] = q[i][0];
        POINTS[2 * i + 1] = q[i][1]
    }
    SIGHT.anchors = 4;
    SIGHT.phase = 4;
    DIAG = 1 << 8;
    LAST = q;
    TRACK = true;
    if verified != 0 {
        for row in 0..3 {
            let flags = (verified >> (3 * row)) & 7;
            let mut stable = 0;
            if flags == 0 {
                continue;
            }
            if ORIENT & (1 << row) != 0 {
                // Three colour packets share the entire middle band. A
                // single changed tile rules out omitting any of them.
                if (0..3).all(|col| same_tile(f, &m, row, col)) {
                    stable = 7;
                }
            } else {
                for col in 0..3 {
                    if flags & (1 << col) != 0 && same_tile(f, &m, row, col) {
                        stable |= 1 << col;
                    }
                }
            }
            SKIPPED |= (flags & stable) << (3 * row)
        }
        if SKIPPED == 511 {
            return 0;
        }
    }
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    let refs = if SATURATED { 0 } else { verified & !SKIPPED };
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    if refs != 0 {
        remember(refs);
    }
    let rulers = sample_grid(f, &m);
    inspect_motion(f);
    if !rulers {
        SKIPPED = 0;
        return 0;
    }
    SIGHT.phase = 5;
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    if SPLIT_REQUEST && SPLIT_INIT && !SATURATED && SKIPPED & 56 == 0 {
        begin_split(trust, refs);
        return 0;
    }
    #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
    let refs = 0;
    solve_bands(trust, refs, 7)
}
unsafe fn solve_bands(trust: u32, refs: u32, which: u32) -> u32 {
    #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
    let _ = refs;
    let mut result = 0;
    for id in 0..BANDS {
        if which & (1 << id) == 0 {
            continue;
        }
        let skip = (SKIPPED >> (3 * id)) & 7;
        if skip == 7 {
            continue;
        }
        band(id);
        GOT = 0;
        FIXED = [[false; ROWS]; 3];
        #[cfg(any(target_feature = "simd128", ft_full_scalar))]
        {
            ELIGIBLE = !SATURATED && refs >> (3 * id) & 7 == 7;
            FIT = None;
        }
        decode_band(trust & (1 << id) != 0);
        let mask = GOT & !skip;
        for p in 0..3 {
            if mask & (1 << p) != 0 {
                let dst = id * CAP + p * PART;
                PAIR[dst..dst + PART].copy_from_slice(&BYTES[p * PART..(p + 1) * PART]);
            }
        }
        result |= mask << (3 * id);
    }
    result
}
unsafe fn decode_band(confirmed: bool) -> u32 {
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        // A retry may only reuse this ordinary band's untouched observations.
        // All overlap and independent attempts run outside this scope.
        STENCIL_READY = false;
        PILOT_FIT.ready = false;
        PILOT_FIT.active = true;
        COLLECT = true;
        SEEDED = false;
    }
    let result = decode_ordinary_band(confirmed);
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        PILOT_FIT.active = false;
        STENCIL_READY = false;
        PILOT_FIT.ready = false;
    }
    result
}
unsafe fn decode_ordinary_band(confirmed: bool) -> u32 {
    LEN = 0;
    BYTES.fill(0);
    let avg = means();

    let initial = project_first(&avg, confirmed);
    if initial == Some(7) {
        return 7;
    }
    let mut mask;
    let mut first = 0;
    if let Some(value) = initial {
        mask = value;
    } else {
        #[cfg(not(any(target_feature = "simd128", ft_full_scalar)))]
        classify(0, &avg, 0);
        #[cfg(any(target_feature = "simd128", ft_full_scalar))]
        hard(&avg);
        first = unpack(0);
        observe_first(false);
        DIAG |= first;
        if first == 7 {
            return 7;
        }
        mask = from_luma(first);
        if mask == 7 {
            DIAG |= (mask ^ first) << 3;
            return 7;
        }
    }
    while mask != 7 && !(mask == 0 && initial == Some(0)) {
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
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    {
        COLLECT = false;
    }
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    if GOT != 7 && ELIGIBLE {
        rescue(&avg);
    }
    #[cfg(any(target_feature = "simd128", ft_full_scalar))]
    if GOT != 7 {
        feedback(&avg);
    }
    recovered
}

#[cfg(any(target_feature = "simd128", ft_full_scalar))]
include!("strip.rs");

#[cfg(any(target_feature = "simd128", ft_full_scalar))]
include!("refine.rs");

#[cfg_attr(not(ft_receiver), no_mangle)]
#[cfg_attr(ft_receiver, export_name = "v4_located")]
pub unsafe fn located() -> u32 {
    (DIAG >> 8) & 1
}

// A normal QR fallback must not try to locate thousands of false finders
// in a known optical square. A pass is based on the four finder clusters
// and the orientation pilot on THIS image. It never accepts an equation,
// prolongs a tracker, suppresses another file decoder or advances a part.
// A mere colour or texture heuristic is not enough to exclude ordinary QR.
#[cfg(ft_receiver)]
#[export_name = "v4_is_panel"]
pub unsafe fn is_panel(width: usize, height: usize) -> u32 {
    if !(250..=4096).contains(&width) || !(250..=4096).contains(&height) || width * height > PIXELS
    {
        return 0;
    }
    // Static, synchronous and memory-exclusive like acquire. Neither
    // threshold nor locate writes scratch other than the sighting counters.
    // Discard the lens estimate on this separate route, never changing LAST.
    let state = (SIGHT, LAST_BEND, TRACK);
    SIGHT = UNSEEN;
    TRACK = false;
    let mut f = Frame {
        w: width as i32,
        h: height as i32,
        t: 128,
    };
    let ok = f.threshold() && f.locate(None).and_then(|q| orient(f, q)).is_some();
    (SIGHT, LAST_BEND, TRACK) = state;
    ok as u32
}
