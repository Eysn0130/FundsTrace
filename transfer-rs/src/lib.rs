//! A single active file per isolated WebAssembly instance. No file, network,
//! clock or random-number imports. The caller supplies the eight-byte id.
mod adaptive;
mod protocol;
use adaptive::Mode;

use protocol::{valid_name, File, LIMIT, MAX_NAME, PACKET, PROFILE};
use qrcodegen::{Mask, QrCode, QrCodeEcc, QrSegment, Version};
use std::cell::RefCell;
use std::ptr;

const VERSION: u8 = 36;
const TICKET_VERSION: u8 = 4;
const SIDE: usize = 17 + 4 * VERSION as usize;
const TOKEN: usize = 43;
const PROFILE_TEXT: usize = 46;
const PROFILE_CODE: usize = 6 + PROFILE_TEXT;
const TICKET_CODE: usize = 5 + TOKEN + 1 + PROFILE_TEXT;
const PAIR_CODE: usize = 5 + TOKEN + 1 + TOKEN + 1 + 64;
const PAIR_PROFILE: usize = PAIR_CODE + 1 + PROFILE_TEXT;
const BATCH_CODE: usize = 6 + TOKEN + 1 + 64 + 1 + 1;
const BATCH_PROFILE: usize = BATCH_CODE + 1 + PROFILE_TEXT;
fn base64url(s: &[u8]) -> bool {
    s.iter()
        .all(|b| b.is_ascii_alphanumeric() || matches!(*b, b'_' | b'-'))
}

fn lower_hex(s: &[u8]) -> bool {
    s.iter().all(|b| b.is_ascii_digit() || matches!(*b, b'a'..=b'f'))
}

const PART_BYTES: usize = 8 * 1024 * 1024;
const BATCH_LIMIT: usize = 80 * 1024 * 1024;

// This envelope only exists in the optical transport. The normal file
// picker and validate() must never accept a .partN file as a document.
fn valid_part(name: &[u8], payload: &[u8]) -> bool {
    // FTB4-<session>-<original sha256>-<original size in hex>.part<N>
    if !matches!(name.len(), 101 | 102)
        || !name.starts_with(b"FTB4-")
        || !lower_hex(&name[5..21])
        || name[21] != b'-'
        || !lower_hex(&name[22..86])
        || name[86] != b'-'
        || !lower_hex(&name[87..95])
        || &name[95..100] != b".part"
    {
        return false;
    }
    let index = match &name[100..] {
        [digit @ b'1'..=b'9'] => usize::from(*digit - b'0'),
        b"10" => 10,
        _ => return false,
    };
    let Ok(hex) = std::str::from_utf8(&name[87..95]) else {
        return false;
    };
    let Ok(size) = usize::from_str_radix(hex, 16) else {
        return false;
    };
    let start = (index - 1) * PART_BYTES;
    if size <= LIMIT || size > BATCH_LIMIT || start >= size {
        return false;
    }
    // Length-prefixed document name, 32 raw digest bytes, exact part.
    // The receiver verifies the digest before appending and after reassembly.
    let Some(&n) = payload.first() else {
        return false;
    };
    let end = 1 + usize::from(n);
    payload.len() == end + 32 + PART_BYTES.min(size - start) && valid_name(&payload[1..end])
}

fn valid_tagged(message: &[u8]) -> bool {
    match message.len() {
        PROFILE_CODE => message.starts_with(b"FTPC1:") && base64url(&message[6..]),
        TICKET_CODE => {
            message.starts_with(b"FTX1:")
                && message[5 + TOKEN] == b':'
                && base64url(&message[5..5 + TOKEN])
                && base64url(&message[6 + TOKEN..])
        }
        BATCH_CODE | BATCH_PROFILE => {
            // FTX4:M<ticket>:<sha256>:<count>[:<profile>]
            message.starts_with(b"FTX4:M")
                && base64url(&message[6..49])
                && message[49] == b':'
                && lower_hex(&message[50..114])
                && message[114] == b':'
                && matches!(message[115], b'1'..=b'3')
                && (message.len() == BATCH_CODE
                    || (message[BATCH_CODE] == b':' && base64url(&message[BATCH_CODE + 1..])))
        }
        122 | 166 | 169 | 213 => {
            // FTX3:Z + 7 hex bytes (original size), SHA-256, one or two tickets, optional profile.
            let pair = matches!(message.len(), 166 | 213);
            let end = if pair { 166 } else { 122 };
            let len = &message[6..13];
            message.starts_with(b"FTX3:Z")
                && lower_hex(len) && len > b"0000000" && len <= b"2000000"
                && message[13] == b':' && lower_hex(&message[14..78]) && message[78] == b':'
                && base64url(&message[79..122])
                && (!pair || (message[122] == b':' && base64url(&message[123..166])
                    && message[79..122] != message[123..166] && len > b"0a00000"))
                && (message.len() == end || (message[end] == b':' && base64url(&message[end+1..])))
        }
        PAIR_CODE | PAIR_PROFILE => {
            let t1 = &message[5..48];
            let t2 = &message[49..92];
            message.starts_with(b"FTX2:")
                && message[48] == b':'
                && message[92] == b':'
                && t1 != t2
                && base64url(t1)
                && base64url(t2)
                && lower_hex(&message[93..PAIR_CODE])
                && (message.len() == PAIR_CODE
                    || (message[PAIR_CODE] == b':' && base64url(&message[PAIR_CODE + 1..])))
        }
        _ => false,
    }
}

const STABLE_VERSION: u8 = 14;
const SEGMENT: usize = 240;
const PREFIX: usize = 39;
const TEXT_MAX: usize = PREFIX + SEGMENT / 3 * 4;
const _: () = assert!(PACKET.div_ceil(SEGMENT) <= 9 && TEXT_MAX <= 362);

fn segment_count(bytes: usize) -> usize {
    let n = bytes.div_ceil(SEGMENT);
    n + usize::from(n > 1)
}

// Keep the packet order intact. For a signed rotation d, a fixed camera
// advances by total - d ticks relative to packet contents between passes.
// Prefer short rotations, forward on a tie. Very short loops prioritize
// strides shorter than the loop itself (plus 2 and 3 for fast sampling).
fn stable_rotation(total: usize) -> usize {
    const PRIMES: [usize; 8] = [2, 3, 5, 7, 11, 13, 17, 19];
    for distance in 1..total {
        for forward in [true, false] {
            let period = if forward {
                total - distance
            } else {
                total + distance
            };
            if PRIMES.iter().all(|&p| (p >= total && p > 3) || period % p != 0) {
                return if forward { distance } else { total - distance };
            }
        }
    }
    // One screen only. For any larger loop, distance=total-1 gives period 1.
    0
}

fn stable_slot(index: usize, pass: usize, total: usize) -> Option<usize> {
    if index >= total {
        return None;
    }
    let shift = stable_rotation(total);
    // Restart the rotation sequence after a prime number of passes. Without
    // this break, cyclic wrap can lock a short loop to a sparse camera even
    // if its nominal period is coprime to the sampling interval. Use 29 if
    // pass 22 already starts at zero, avoiding a repeated first screen.
    // Reduce pass *before* multiplication: at most 28 * 102446 on wasm32.
    let cycle = if total == 2 {
        2
    } else if (22 * shift) % total == 0 {
        29
    } else {
        23
    };
    Some((index + (pass % cycle) * shift) % total)
}

// V14 colour mode carries three ordinary FTS1 slices. A cycle length
// coprime to 2, 3 and 5 walks every screen phase on cameras that sample
// every second, third, fourth, fifth or sixth visual exposure. Pad with
// valid repeats only; never advertise a new logical packet for padding.
fn tricolor_screens(total: usize) -> usize {
    if total <= 1 {
        return total;
    }
    let mut screens = total.div_ceil(3).max(2);
    while screens % 2 == 0 || screens % 3 == 0 || screens % 5 == 0 {
        screens += 1;
    }
    screens
}

// Six complete passes preserve the initial fast paths for cameras
// sampling every 1..=6 ticks. Repeat a few valid grids at the end so
// the complete colour sequence cannot lock to any stride in 1..=19.
fn tricolor_period(screens: usize) -> usize {
    let mut period = screens * 7;
    while [3, 5, 7, 11, 13, 17, 19].iter().any(|p| period % p == 0) {
        period -= 2;
    }
    period
}

fn tricolor_slots(index: usize, pass: usize, total: usize) -> Option<[usize; 3]> {
    let screens = tricolor_screens(total);
    if index >= screens {
        return None;
    }
    let period = tricolor_period(screens);
    // Reduce pass before multiplication, then widen because the product
    // can exceed 32 bits for large files. The caller still counts the
    // original short passes, and need not know about the phase break.
    let tick = (((pass % period) as u64 * screens as u64 + index as u64) % period as u64) as usize;
    let round = tick / screens;
    let phase = (round + round / 3) % 3;
    let slot = |lane: usize| ((tick % screens) * 3 + (lane + phase) % 3) % total;
    Some([slot(0), slot(1), slot(2)])
}

fn stable_text(packet: &[u8], index: usize, sub: usize, text: &mut [u8; TEXT_MAX]) -> usize {
    const HEX: &[u8] = b"0123456789abcdef";
    const BASE64: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut pos = 5;
    text[..pos].copy_from_slice(b"FTS1:");
    for bytes in [
        &packet[4..12],
        &(index as u16).to_be_bytes(),
        &(packet.len() as u16).to_be_bytes(),
        &packet[packet.len() - 4..],
    ] {
        for &b in bytes {
            text[pos] = HEX[(b >> 4) as usize];
            text[pos + 1] = HEX[(b & 15) as usize];
            pos += 2;
        }
    }
    text[pos] = b'0' + sub as u8;
    text[pos + 1] = b':';
    pos += 2;
    let mut repair = [0u8; SEGMENT];
    let data = if sub == packet.len().div_ceil(SEGMENT) {
        for chunk in packet.chunks(SEGMENT) {
            for (slot, &b) in repair.iter_mut().zip(chunk) {
                *slot ^= b;
            }
        }
        &repair[..]
    } else {
        &packet[sub * SEGMENT..packet.len().min((sub + 1) * SEGMENT)]
    };
    for chunk in data.chunks(3) {
        let a = chunk[0];
        let b = chunk.get(1).copied().unwrap_or_default();
        let c = chunk.get(2).copied().unwrap_or_default();
        text[pos] = BASE64[(a >> 2) as usize];
        text[pos + 1] = BASE64[((a & 3) << 4 | b >> 4) as usize];
        text[pos + 2] = if chunk.len() > 1 {
            BASE64[((b & 15) << 2 | c >> 6) as usize]
        } else {
            b'='
        };
        text[pos + 3] = if chunk.len() > 2 {
            BASE64[(c & 63) as usize]
        } else {
            b'='
        };
        pos += 4;
    }
    repair.fill(0);
    pos
}

// Only reorder existing FTS1 subframes. Use short groups so the first
// recoverable packets do not have to wait for the end of a large file.
fn data_prefix(ends: &[usize], data: &[usize]) -> Vec<[usize; 3]> {
    if data.len() < 3 {
        return Vec::new();
    }
    let range = |i: usize| {
        let start = if i == 0 { 0 } else { ends[i - 1] };
        (start, ends[i] - start)
    };
    let mut screens = Vec::with_capacity(data.len() * 3);
    for group in data.chunks(12) {
        let mut order = [0; 12];
        for (dst, src) in (0..3)
            .flat_map(|i| group.iter().skip(i).step_by(3))
            .enumerate()
        {
            order[dst] = *src;
        }
        let mut repairs = Vec::with_capacity(group.len());
        let mut triples = order[..group.len()].chunks_exact(3);
        for (phase, triple) in triples.by_ref().enumerate() {
            let rows: [_; 3] = std::array::from_fn(|i| range(triple[i]));
            let depth = rows.iter().map(|r| r.1).max().unwrap() - 1;
            for (base, length) in rows {
                repairs.push(base + depth % length);
            }
            // Full FTF3 packets have 8 data slices and one local repair.
            // Short packets may end earlier, including a single slice.
            for j in 0..depth {
                let mut strip: [usize; 3] = std::array::from_fn(|lane| {
                    let (base, length) = rows[lane];
                    base + ((j + lane * 2) % depth) % length
                });
                strip.rotate_left((phase + j) % 3);
                screens.push(strip);
            }
        }
        repairs.sort_unstable();
        for triple in repairs.chunks_exact(3) {
            screens.push([triple[0], triple[1], triple[2]]);
        }
        let mut tail = Vec::new();
        for i in triples.remainder() {
            let (base, length) = range(*i);
            tail.extend(base..base + length);
        }
        for slots in tail.chunks(3) {
            screens.push(std::array::from_fn(|i| slots[i % slots.len()]));
        }
    }
    screens
}

// Follow the fast pass with repair packets, then spread the data over
// different times and colours. The original loss-tolerant cycle is always
// reachable. No requested slot depends on an acknowledgment from the phone.
fn interleaved(ends: &[usize], data: &[usize], parity: &[usize]) -> Vec<[usize; 3]> {
    let mut out = data_prefix(ends, data);
    if out.is_empty() {
        return out;
    }
    let first = out.len();
    let slot = |packet: usize, index: usize| {
        let start = if packet == 0 { 0 } else { ends[packet - 1] };
        start + index % (ends[packet] - start)
    };
    let mut repair = Vec::new();
    let mut triples = parity.chunks_exact(3);
    for group in triples.by_ref() {
        // All outer repair packets have the full FTF3 block length.
        let n = ends[group[0]] - slot(group[0], 0);
        for i in 0..n {
            repair.push(std::array::from_fn(|k| {
                let lane = (k + i) % 3;
                slot(group[lane], i + 2 * lane)
            }));
        }
    }
    for &p in triples.remainder() {
        for i in (slot(p, 0)..ends[p]).step_by(3) {
            repair.push(std::array::from_fn(|k| (i + k).min(ends[p] - 1)));
        }
    }
    // 13 is prime. Use the reverse permutation for multiples of 13.
    let step = if first % 13 == 0 { first - 1 } else { 13 };
    for j in 0..first {
        let mut row = out[(j * step + 7) % first];
        row.rotate_left(1);
        repair.push(row);
    }
    let period = tricolor_screens(*ends.last().unwrap());
    // Pad only with real slots from different columns of the packet list.
    let third = ends.len() / 3;
    for j in 1..=period.saturating_sub(repair.len()) {
        repair.push(std::array::from_fn(|k| {
            let lane = (k + j) % 3;
            let packet = lane * third + j % third;
            slot(packet, (packet + 3 * lane) % 9)
        }));
    }
    out.extend_from_slice(&repair);
    for i in 0..repair.len() {
        let mut row = repair[(i + 10) % repair.len()];
        row.rotate_left(1);
        out.push(row);
    }
    out
}

struct Engine {
    comparison: Option<Mode>,
    may_offer: bool,
    first: Option<Vec<[usize; 3]>>,
    // Exclusive stable screen ends, allocated only in stable mode.
    ends: Vec<usize>,
    input: Box<[u8]>,
    name: [u8; MAX_NAME],
    id: [u8; 8],
    profile: [u8; PROFILE],
    wire: Box<[u8]>,
    file: Option<File>,
    pixels: Box<[u8]>,
    side: usize,
}

thread_local! {
    static ENGINE:RefCell<Engine>=RefCell::new(Engine {
        input:vec![0;LIMIT].into_boxed_slice(),
        name:[0;MAX_NAME],
        ends:Vec::new(),
        comparison:None,
        may_offer:false,
        first:None,
        id:[0;8],
        profile:[0;PROFILE],
        wire:Box::default(),
        file:None,
        pixels:vec![0;SIDE*SIDE].into_boxed_slice(),
        side:0,
    });
}

// Version 36-M holds 1914 data codewords. Each FTF3 packet uses exactly
// one byte segment. Pack its 4-bit mode, 16-bit count, bytes and 4-bit
// terminator directly instead of building and then copying bit vectors.
// qrcodegen still performs QR error correction, placement and masking.
fn file_qr(payload: &[u8]) -> QrCode {
    const CAPACITY: usize = 1914;
    const _: () = assert!(PACKET + 3 == CAPACITY);
    let mut words = [0u8; CAPACITY];
    words[0] = 0x40;
    words[1] = (payload.len() >> 4) as u8;
    let mut carry = (payload.len() as u8) << 4;
    for (out, &byte) in words[2..].iter_mut().zip(payload) {
        *out = carry | (byte >> 4);
        carry = byte << 4;
    }
    words[payload.len() + 2] = carry;
    for (i, word) in words[payload.len() + 3..].iter_mut().enumerate() {
        *word = if i % 2 == 0 { 0xec } else { 0x11 };
    }
    QrCode::encode_codewords(
        Version::new(VERSION),
        QrCodeEcc::Medium,
        &words,
        Some(Mask::new(3)),
    )
}

/// Paint the light modules into selected channels. Black is 0, white is 7.
/// The host adds four white modules on each side, at an integral pixel scale.
fn draw(pixels: &mut [u8], payload: &[u8], version: u8, channels: u8) -> Option<usize> {
    let code = if version == VERSION {
        file_qr(payload)
    } else {
        let minimum = Version::new(if version == 0 { 1 } else { version });
        let maximum = Version::new(if version == 0 { 6 } else { version });
        QrCode::encode_segments_advanced(
            &[QrSegment::make_bytes(payload)],
            QrCodeEcc::Medium,
            minimum,
            maximum,
            Some(Mask::new(3)),
            false,
        )
        .ok()?
    };
    let side = code.size() as usize;
    for (y, row) in pixels[..side * side].chunks_exact_mut(side).enumerate() {
        for (x, cell) in row.iter_mut().enumerate() {
            *cell |= u8::from(!code.get_module(x as i32, y as i32)) * channels;
        }
    }
    Some(side)
}

impl Engine {
    fn reset_frame(&mut self) {
        self.pixels.fill(0);
        self.side = 0;
    }
    fn reset_file(&mut self) {
        self.ends.clear();
        self.comparison=None;
        self.may_offer=false;
        self.first=None;
        self.reset_frame();
        if let Some(file) = self.file.as_mut() {
            file.clear();
            self.wire[..file.len].fill(0);
        }
        self.file = None;
    }
    fn clear_inputs(&mut self) {
        self.input.fill(0);
        self.name.fill(0);
        self.id.fill(0);
        self.profile.fill(0);
    }
    fn clear(&mut self) {
        self.reset_file();
        self.clear_inputs();
    }
    fn valid(&self, bytes: usize, len: usize) -> bool {
        (1..=LIMIT).contains(&bytes) && self.name.get(..len).is_some_and(valid_name)
    }
    fn prepare(&mut self, bytes: usize, len: usize, with_profile: usize) -> usize {
        self.prepare_optical(bytes, len, with_profile, None)
    }
    fn prepare_optical(
        &mut self,
        bytes: usize,
        len: usize,
        with_profile: usize,
        mode: Option<Mode>,
    ) -> usize {
        self.reset_file();
        if !self.valid(bytes, len)
            && !matches!(
                (self.name.get(..len), self.input.get(..bytes)),
                (Some(name), Some(payload)) if valid_part(name, payload)
            )
        {
            self.clear_inputs();
            return 0;
        }
        // A ticket or small file should not reserve a second 15 MiB buffer.
        if self.wire.len() < bytes {
            self.wire = vec![0; bytes].into_boxed_slice();
        }
        let raw = &self.input[..bytes];
        let name = &self.name[..len];
        let profile = (with_profile == 1).then_some(&self.profile);
        let file = match mode {
            Some(m) => File::prepare_for(raw, name, &self.id, profile, &mut self.wire, m),
            None => File::prepare(raw, name, &self.id, profile, &mut self.wire),
        };
        self.may_offer = true;
        self.comparison = mode;
        // Erase unused output even if a compressor wrote beyond its final size.
        self.wire[file.len..bytes].fill(0);
        let screens = file.plan.screens;
        self.file = Some(file);
        self.clear_inputs();
        screens
    }
    // Wire selection is immutable once a grid has been requested.
    fn offer(&mut self, n: usize, mode: Mode) -> bool {
        if !self.may_offer || self.comparison.is_some_and(|m| m != mode) {
            return false;
        }
        let Some(zstd) = self.input.get(..n) else {
            return false;
        };
        let Some(file) = self.file.as_mut() else {
            return false;
        };
        if !file.offer(zstd, &mut self.wire, mode) {
            return false;
        }
        self.first = None;
        self.ends.clear();
        self.reset_frame();
        self.may_offer = false;
        self.comparison = Some(mode);
        true
    }
    fn short(&self) -> bool {
        self.comparison.is_some() && self.file.as_ref().is_some_and(|f| f.plan.count == 1)
    }
    fn color_count(&mut self) -> usize {
        let total = self.stable_screens();
        if self.short() {
            adaptive::short_screens(total)
        } else {
            tricolor_screens(total)
        }
    }

    fn stable_screens(&mut self) -> usize {
        if self.ends.is_empty() {
            if let Some(file) = &self.file {
                let mut packet = [0; PACKET];
                let mut screens = 0;
                self.ends.reserve(file.plan.count);
                for i in 0..file.plan.count {
                    screens += segment_count(file.packet(i, &self.wire, &mut packet).len());
                    self.ends.push(screens);
                }
                packet.fill(0);
            }
        }
        self.ends.last().copied().unwrap_or_default()
    }
    fn draw_slice(&mut self, slot: usize, mask: u8) -> Option<()> {
        let i = self.ends.partition_point(|&end| end <= slot);
        let sub = slot - if i == 0 { 0 } else { self.ends[i - 1] };
        let mut packet = [0; PACKET];
        let mut text = [0; TEXT_MAX];
        let bytes = self.file.as_ref()?.packet(i, &self.wire, &mut packet);
        let n = stable_text(bytes, i, sub, &mut text);
        let side = draw(&mut self.pixels, &text[..n], STABLE_VERSION, mask);
        packet.fill(0);
        text.fill(0);
        self.side = side?;
        Some(())
    }
    fn stable_render(&mut self, index: usize, pass: usize) -> Option<*const u8> {
        self.may_offer = false;
        self.reset_frame();
        let slot = stable_slot(index, pass, self.stable_screens())?;
        self.draw_slice(slot, 7)?;
        Some(self.pixels.as_ptr())
    }
    fn tricolor_render(
        &mut self,
        index: usize,
        pass: usize,
        prioritize: bool,
    ) -> Option<*const u8> {
        self.may_offer = false;
        self.reset_frame();
        let total = self.stable_screens();
        let screens = self.color_count();
        if index >= screens {
            return None;
        }
        let slots = if self.short() {
            adaptive::short_slots(index, pass, total)?
        } else if prioritize {
            if self.first.is_none() {
                let plan = self.file.as_ref()?.plan;
                let (data, repair): (Vec<_>, Vec<_>) =
                    (0..plan.count).partition(|&i| plan.is_data(i));
                self.first = Some(interleaved(&self.ends, &data, &repair));
            }
            let first = self.first.as_ref()?;
            // The transport cursor is monotonic even when the display
            // rate changes. Continue with the complete original cycle,
            // including all outer repair packets and rotating RGB lanes.
            let tick = (pass as u64)
                .checked_mul(screens as u64)?
                .checked_add(index as u64)?;
            if tick < first.len() as u64 {
                first[tick as usize]
            } else {
                let rest = tick - first.len() as u64;
                tricolor_slots(
                    (rest % screens as u64) as usize,
                    (rest / screens as u64) as usize,
                    total,
                )?
            }
        } else {
            tricolor_slots(index, pass, total)?
        };
        if total == 1 {
            self.draw_slice(0, 7)?;
        } else {
            for (lane, slot) in slots.into_iter().enumerate() {
                self.draw_slice(slot, 4 >> lane)?;
            }
        }
        Some(self.pixels.as_ptr())
    }
    fn render(&mut self, index: usize, pass: usize, mono: usize) -> Option<*const u8> {
        self.may_offer=false;
        self.reset_frame();
        if mono > 1 {
            return None;
        }
        let file = self.file.as_ref()?;
        let channels = file.plan.channels(index, pass, mono != 0)?;
        let mut buffer = [0; PACKET];
        // For very small files two or three colour lanes may share a packet.
        for (i, &packet) in channels.iter().enumerate() {
            if channels[..i].contains(&packet) {
                continue;
            }
            let mut mask = 0;
            for (j, &other) in channels.iter().enumerate() {
                if other == packet {
                    mask |= 4 >> j;
                }
            }
            let payload = file.packet(packet, &self.wire, &mut buffer);
            draw(&mut self.pixels, payload, VERSION, mask)?;
        }
        buffer.fill(0);
        self.side = SIDE;
        Some(self.pixels.as_ptr())
    }
    fn tagged(&mut self, len: usize) -> Option<*const u8> {
        let mut message = [0u8; 213];
        if len <= message.len() {
            message[..len].copy_from_slice(&self.input[..len]);
        }
        self.clear();
        let text = message.get(..len)?;
        if !valid_tagged(text) {
            return None;
        }
        // The compact FTPC1 and FTX1 codes retain their original dimensions.
        let version = if len > TICKET_CODE { 10 } else { 0 };
        self.side = draw(&mut self.pixels, text, version, 7)?;
        message.fill(0);
        Some(self.pixels.as_ptr())
    }
    fn ticket(&mut self) -> Option<*const u8> {
        let mut message = [0; 5 + TOKEN];
        message[..5].copy_from_slice(b"FTX1:");
        message[5..].copy_from_slice(&self.input[..TOKEN]);
        self.clear();
        if !base64url(&message[5..]) {
            return None;
        }
        self.side = draw(&mut self.pixels, &message, TICKET_VERSION, 7)?;
        message.fill(0);
        Some(self.pixels.as_ptr())
    }
}

// These buffers remain allocated. Recreate host typed-array views after
// exported calls because the WebAssembly allocator can grow linear memory.
#[no_mangle]
pub extern "C" fn input() -> *mut u8 {
    ENGINE.with_borrow_mut(|e| e.input.as_mut_ptr())
}
#[no_mangle]
pub extern "C" fn name() -> *mut u8 {
    ENGINE.with_borrow_mut(|e| e.name.as_mut_ptr())
}
#[no_mangle]
pub extern "C" fn id() -> *mut u8 {
    ENGINE.with_borrow_mut(|e| e.id.as_mut_ptr())
}
#[no_mangle]
pub extern "C" fn profile() -> *mut u8 {
    ENGINE.with_borrow_mut(|e| e.profile.as_mut_ptr())
}
#[no_mangle]
pub extern "C" fn tagged(len: usize) -> *const u8 {
    ENGINE.with_borrow_mut(|e| e.tagged(len).unwrap_or(ptr::null()))
}
#[no_mangle]
pub extern "C" fn validate(bytes: usize, name_len: usize) -> usize {
    ENGINE.with_borrow(|e| usize::from(e.valid(bytes, name_len)))
}
#[no_mangle]
pub extern "C" fn prepare(bytes: usize, name_len: usize, with_profile: usize) -> usize {
    ENGINE.with_borrow_mut(|e| e.prepare(bytes, name_len, with_profile))
}
#[no_mangle]
pub extern "C" fn prepare_mode(
    bytes: usize,
    name_len: usize,
    with_profile: usize,
    mode: usize,
) -> usize {
    ENGINE.with_borrow_mut(|e| {
        if let Some(m) = Mode::read(mode) {
            e.prepare_optical(bytes, name_len, with_profile, Some(m))
        } else {
            e.clear();
            0
        }
    })
}
#[no_mangle]
pub extern "C" fn offer_zstd(len: usize, mode: usize) -> usize {
    ENGINE.with_borrow_mut(|e| {
        let selected = Mode::read(mode).is_some_and(|m| e.offer(len, m));
        // The host may have filled any part of the existing input slot.
        // Do not trust an invalid declared length to bound cleanup.
        e.input.fill(0);
        usize::from(selected)
    })
}
// Inspect the Zstandard envelope without replacing the prepared raw or
// DEFLATE bytes. A grid renderer chooses only after it knows its real capacity.
// The caller still owns the candidate. No bytes leave this worker.
#[no_mangle]
pub extern "C" fn grid_zstd(len: usize) -> usize {
    ENGINE.with_borrow_mut(|e| {
        let valid = e.may_offer && e.comparison == Some(Mode::Tricolor)
            && e.file.as_ref().is_some_and(|file| {
                e.input.get(..len).is_some_and(|z| file.fits_grid(z))
            });
        e.input.fill(0);
        usize::from(valid)
    })
}
// Borrow only inside this short-lived worker. The JS caller takes an owned
// copy before clearing the preparation buffers. No serialized debug data.
#[no_mangle]
pub extern "C" fn prepared_wire() -> *const u8 {
    ENGINE.with_borrow(|e| match e.file.as_ref() {
        Some(file) if file.len > 0 && file.len <= e.wire.len() => e.wire.as_ptr(),
        _ => core::ptr::null(),
    })
}
#[no_mangle]
pub extern "C" fn wire_len() -> usize {
    ENGINE.with_borrow(|e| e.file.as_ref().map_or(0, |f| f.len))
}
#[no_mangle]
pub extern "C" fn packet_count() -> usize {
    ENGINE.with_borrow(|e| e.file.as_ref().map_or(0, |f| f.plan.count))
}
#[no_mangle]
pub extern "C" fn frame(index: usize, pass: usize, mono: usize) -> *const u8 {
    ENGINE.with_borrow_mut(|e| e.render(index, pass, mono).unwrap_or(ptr::null()))
}
#[no_mangle]
pub extern "C" fn stable_screens() -> usize {
    ENGINE.with_borrow_mut(Engine::stable_screens)
}
#[no_mangle]
pub extern "C" fn stable_frame(index: usize, pass: usize) -> *const u8 {
    ENGINE.with_borrow_mut(|e| e.stable_render(index, pass).unwrap_or(ptr::null()))
}
#[no_mangle]
pub extern "C" fn color_screens() -> usize {
    ENGINE.with_borrow_mut(Engine::color_count)
}
#[no_mangle]
pub extern "C" fn color_frame(index: usize, pass: usize) -> *const u8 {
    ENGINE.with_borrow_mut(|e| e.tricolor_render(index, pass, false).unwrap_or(ptr::null()))
}
#[no_mangle]
pub extern "C" fn data_first_frame(index: usize, pass: usize) -> *const u8 {
    ENGINE.with_borrow_mut(|e| e.tricolor_render(index, pass, true).unwrap_or(ptr::null()))
}
#[no_mangle]
pub extern "C" fn side() -> usize {
    ENGINE.with_borrow(|e| e.side)
}
#[no_mangle]
pub extern "C" fn ticket() -> *const u8 {
    ENGINE.with_borrow_mut(|e| e.ticket().unwrap_or(ptr::null()))
}
#[no_mangle]
pub extern "C" fn clear() {
    ENGINE.with_borrow_mut(Engine::clear)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn priority_pass_and_recovery_cover_partial_tail_and_interleaved_outer_repairs() {
        for blocks in [3, 4, 5, 11, 12, 13, 24, 25, 48, 49, 241, 9103] {
            let plan = protocol::Plan::new_for_test(blocks);
            let (data, repair): (Vec<_>, Vec<_>) = (0..plan.count).partition(|&i| plan.is_data(i));
            assert_eq!(data.len(), blocks);
            let mut len = 0;
            let ends: Vec<_> = (0..plan.count)
                .map(|i| {
                    len += if i == data[blocks - 1] { 8 } else { 9 };
                    len
                })
                .collect();
            let rows = interleaved(&ends, &data, &repair);
            let fast = data_prefix(&ends, &data).len();
            let recovery = (rows.len() - fast) / 2;
            for pass in 0..2 {
                let start = fast + pass * recovery;
                let mut got: Vec<_> = rows[start..start + recovery]
                    .iter()
                    .flatten()
                    .copied()
                    .collect();
                got.sort_unstable();
                got.dedup();
                assert_eq!(got, (0..len).collect::<Vec<_>>());
            }
            if blocks == 12 {
                assert_eq!((fast, recovery), (36, 47));
                assert_eq!(rows[0], [0, 29, 58]);
                assert_eq!(rows[35], [89, 98, 99]);
                assert_eq!(rows[36], [107, 118, 129]);
                assert_eq!(rows[44], [128, 115, 117]);
                assert_eq!(rows[81], [54, 99, 10]);
                assert_eq!(rows[82], [107, 20, 64]);
            }
        }
    }

    #[test]
    fn interleaved_prefix_covers_each_source_slice_without_parity_packets() {
        for count in 3..=100 {
            // Include interspersed repair packets, short tails and all
            // three possible group remainders.
            for last in [1, 3, 4, 5, 6, 7, 8, 9] {
                let mut total = 0;
                let mut data = Vec::new();
                let mut expected = Vec::new();
                let mut ends = Vec::new();
                for i in 0..count {
                    let end = total + if i + 1 == count { last } else { 9 };
                    data.push(ends.len());
                    expected.extend(total..end);
                    ends.push(end);
                    total = end;
                    if i % 4 == 1 {
                        total += 9;
                        ends.push(total);
                    }
                }
                let rows = data_prefix(&ends, &data);
                let mut actual: Vec<_> = rows.iter().flatten().copied().collect();
                actual.sort_unstable();
                actual.dedup();
                assert_eq!(actual, expected);
                if count == 12 && last == 8 {
                    assert_eq!(rows.len(), 36);
                    let hits: std::collections::HashSet<_> =
                        rows[..32].iter().flatten().copied().collect();
                    // The short packet also fits its repair slice into the first 32 screens.
                    assert_eq!(hits.len(), 32 * 3);
                }
            }
        }
        assert!(data_prefix(&[9, 18], &[0, 1]).is_empty());
    }

    #[test]
    fn accepts_supported_names_and_positive_sizes_only() {
        for name in [
            "清单.xlsx",
            "x.TxT",
            "测试.docx",
            "out.csv",
            "x.JPEG",
            "a.jpg",
            "x.pdf",
            "x.png",
            "凭证.Zip",
            "银行流水.7Z",
            "材料.RAR",
            "a.tar",
            "a.tar.gz",
            "a.tar.xz",
            "a.tar.bz2",
            "a.tgz",
            "a.txz",
            "a.tbz",
            "a.tbz2",
        ] {
            assert!(valid_name(name.as_bytes()));
        }
        for name in [
            "",
            ".txt",
            "a.exe",
            "a.zip.exe",
            "a.zip.001",
            "../a.txt",
            "a\\b.xlsx",
            "a\n.txt",
            "x\u{202e}.txt",
            "x?.txt",
        ] {
            assert!(!valid_name(name.as_bytes()));
        }
        assert!(!valid_name(b"\xff.csv"));
        let value = format!("{}.txt", "x".repeat(116));
        ENGINE.with_borrow_mut(|e| e.name.copy_from_slice(value.as_bytes()));
        assert_eq!(validate(LIMIT, MAX_NAME), 1);
        for (size, len) in [
            (LIMIT + 1, MAX_NAME),
            (0, MAX_NAME),
            (1, MAX_NAME + 1),
            (1, 0),
            (usize::MAX, usize::MAX),
        ] {
            assert_eq!(validate(size, len), 0);
        }
        clear();
    }

    fn part_name(total: usize, index: &str) -> String {
        format!("FTB4-{}-{}-{total:08x}.part{index}", "0a".repeat(8), "bf".repeat(32))
    }

    fn part_payload(title: &[u8], n: usize) -> Vec<u8> {
        let mut body = vec![0x9a; 1 + title.len() + 32 + n];
        body[0] = title.len() as u8;
        body[1..1 + title.len()].copy_from_slice(title);
        body
    }

    #[test]
    fn optical_part_limits_and_exact_tail() {
        let title = format!("{}.csv", "x".repeat(116));
        let full = part_payload(title.as_bytes(), PART_BYTES);
        for i in 1..=10 {
            let name = part_name(BATCH_LIMIT, &i.to_string());
            assert!(valid_part(name.as_bytes(), &full));
            assert!(!valid_name(name.as_bytes()));
            assert!(!valid_part(name.as_bytes(), &full[1..]));
        }
        let final_part = part_name(2 * PART_BYTES + 1, "3");
        let tail = part_payload("数据.txt".as_bytes(), 1);
        assert!(valid_part(final_part.as_bytes(), &tail));
        assert!(!valid_part(final_part.as_bytes(), &tail[..tail.len()-1]));
        assert!(!valid_part(final_part.as_bytes(), &full));
        for (n, index) in [(LIMIT, "1"), (BATCH_LIMIT + 1, "1"), (2 * PART_BYTES, "3"),
            (BATCH_LIMIT, "01"), (BATCH_LIMIT, "0"), (BATCH_LIMIT, "11")] {
            assert!(!valid_part(part_name(n, index).as_bytes(), &full));
        }
        let over = part_name(LIMIT + 1, "2");
        let rest = part_payload(b"a.csv", LIMIT + 1 - PART_BYTES);
        assert!(valid_part(over.as_bytes(), &rest));
        assert!(!valid_part(over.as_bytes(), &full));
    }

    #[test]
    fn optical_part_rejects_bad_names_sizes_and_payloads() {
        let name = part_name(2 * PART_BYTES + 5, "3");
        let body = part_payload(b"ok.csv", 5);
        assert!(valid_part(name.as_bytes(), &body));
        for i in [0, 4, 5, 20, 21, 22, 85, 86, 87, 94, 95, 96, 99, 100] {
            let mut bad = name.clone();
            bad.replace_range(i..=i, "X");
            assert!(!valid_part(bad.as_bytes(), &body));
        }
        assert!(!valid_part(name.to_ascii_uppercase().as_bytes(), &body));
        for bad in [b"".as_slice(), b"../x.csv", b"a.part2", b"unsafe.exe", b"\xff.csv"] {
            assert!(!valid_part(name.as_bytes(), &part_payload(bad, 5)));
        }
        let long = format!("{}.png", "B".repeat(117));
        assert!(!valid_part(name.as_bytes(), &part_payload(long.as_bytes(), 5)));
        for i in 0..body.len() {
            assert!(!valid_part(name.as_bytes(), &body[..i]));
        }
        let mut bad = body;
        bad[0] = 255;
        assert!(!valid_part(name.as_bytes(), &bad));
    }

    #[test]
    fn only_prepare_can_admit_a_checked_optical_envelope() {
        let name = part_name(2 * PART_BYTES + 5, "3");
        let body = part_payload(b"x.txt", 5);
        let stage = || ENGINE.with_borrow_mut(|e| {
            e.name[..name.len()].copy_from_slice(name.as_bytes());
            e.input[..body.len()].copy_from_slice(&body);
        });
        stage();
        assert_eq!(validate(body.len(), name.len()), 0);
        assert_eq!(prepare(body.len(), name.len(), 1), 1);
        assert!(!frame(0, 0, 0).is_null());
        assert_eq!(side(), 161);
        for (n, len) in [(0, name.len()), (body.len() + 1, name.len()),
            (usize::MAX, name.len()), (body.len(), usize::MAX)] {
            stage();
            assert_eq!(prepare(n, len, 0), 0);
            assert_eq!((packet_count(), side()), (0, 0));
            ENGINE.with_borrow(|e| {
                assert!(e.name.iter().chain(&e.input[..body.len()]).all(|b| *b == 0));
            });
        }
    }

    #[test]
    fn failed_preparation_and_clear_retire_previous_content() {
        ENGINE.with_borrow_mut(|e| {
            e.name[..5].copy_from_slice(b"x.txt");
            e.input[0] = 42;
            e.id.fill(7);
        });
        assert_eq!(prepare(1, 5, 0), 1);
        assert_eq!(packet_count(), 1);
        assert!(!frame(0, 0, 0).is_null());
        assert_eq!(side(), 161);
        ENGINE.with_borrow(|e| assert!(e.pixels.iter().all(|&b| b == 0 || b == 7)));
        for (i, m) in [(0, 2), (1, 0), (1, 1), (usize::MAX, 1)] {
            assert!(frame(i, 0, m).is_null());
            assert_eq!(side(), 0);
        }
        assert_eq!(prepare(LIMIT + 1, 5, 0), 0);
        assert!(frame(0, 0, 0).is_null());
        assert_eq!((wire_len(), packet_count()), (0, 0));
        clear();
        ENGINE.with_borrow(|e| {
            assert!(e
                .name
                .iter()
                .chain(&e.id)
                .chain(e.wire.iter())
                .chain(e.input.iter())
                .chain(e.pixels.iter())
                .all(|&b| b == 0));
        });
    }

    #[test]
    fn profile_is_opt_in_and_the_maximum_packet_fits_version_36() {
        let name = format!("{}.txt", "x".repeat(116));
        let run = |flag| {
            ENGINE.with_borrow_mut(|e| {
                e.name.copy_from_slice(name.as_bytes());
                e.input[..1728].fill(25);
                e.profile.fill(0xd7);
            });
            assert_eq!(prepare(1728, 120, flag), 1);
            assert_eq!((wire_len(), packet_count()), (1728, 1));
            assert!(!frame(0, 0, 0).is_null());
            assert_eq!(side(), 161);
            ENGINE.with_borrow(|e| {
                assert_eq!(e.profile, [0; PROFILE]);
                e.pixels.to_vec()
            })
        };
        let a = run(0);
        let b = run(1);
        assert!(a != b);
        assert!(run(2) == a);
        assert!(run(0) == a);
        ENGINE.with_borrow_mut(|e| e.profile.fill(0xfe));
        clear();
        ENGINE.with_borrow(|e| assert_eq!(e.profile, [0; PROFILE]));
    }

    #[test]
    fn batch_ticket_accepts_exact_counts_and_optional_profile_only() {
        let token = format!("A_-{}", "0".repeat(40));
        let hash = "0123456789abcdef".repeat(4);
        let profile = "B_".repeat(23);
        let stem = format!("FTX4:M{token}:{hash}");
        let render = |text: &str| {
            ENGINE.with_borrow_mut(|e| e.input[..text.len()].copy_from_slice(text.as_bytes()));
            let ok = !tagged(text.len()).is_null();
            ENGINE.with_borrow(|e| {
                assert!(e.input[..text.len()].iter().all(|&b| b == 0));
                assert!(e.pixels.iter().all(|&b| b == 0 || (ok && b == 7)));
            });
            assert_eq!(side(), if ok { 57 } else { 0 });
            ok
        };
        for count in 1..=3 {
            let bare = format!("{stem}:{count}");
            let linked = format!("{bare}:{profile}");
            assert_eq!((bare.len(), linked.len()), (116, 163));
            assert!(render(&bare));
            assert!(render(&linked));
            for i in [0, 4, 5, 6, 48, 49, 50, 113, 114, 115, 116, 117, 162] {
                let mut bad = linked.clone();
                bad.replace_range(i..=i, "=");
                assert!(!valid_tagged(bad.as_bytes()));
            }
        }
        for bad in [
            format!("{stem}:0"),
            format!("{stem}:4"),
            format!("{stem}:11"),
            format!("{stem}:2:"),
            format!("{stem}:1:{}", &profile[1..]),
            format!("{stem}:1:{profile}:"),
            format!("FTX4:M{token}:{}:2", hash.to_uppercase()),
            format!("FTX4:M{}:{hash}:1", &token[1..]),
            format!("FTX4:M{token}:{}:3", &hash[1..]),
            format!("FTX4:Z{token}:{hash}:2"),
            format!("FTX3:M{token}:{hash}:2"),
        ] {
            assert!(!render(&bad));
        }
    }

    #[test]
    fn stable_header_padding_and_repair_use_the_exact_ftf3_packet() {
        assert_eq!(segment_count(240), 1);
        assert_eq!(segment_count(241), 3);
        assert_eq!(segment_count(480), 3);
        assert_eq!(segment_count(PACKET), 9);
        let mut packet = [0u8; 241];
        packet[..4].copy_from_slice(b"FTF3");
        packet[4..12].copy_from_slice(&[0, 1, 2, 3, 4, 5, 6, 7]);
        packet[18..20].copy_from_slice(&0x8003u16.to_be_bytes());
        packet[237..].copy_from_slice(&[0x12, 0x34, 0x56, 0xff]);
        let mut text = [0u8; TEXT_MAX];
        assert_eq!(stable_text(&packet, 3, 0, &mut text), 359);
        assert_eq!(&text[..43], b"FTS1:0001020304050607000300f1123456ff0:RlRG");
        assert_eq!(stable_text(&packet, 3, 1, &mut text), 43);
        assert_eq!(&text[..43], b"FTS1:0001020304050607000300f1123456ff1:/w==");
        // Only byte zero of the first 240 bytes is XORed with 0xff.
        assert_eq!(stable_text(&packet, 3, 2, &mut text), 359);
        assert_eq!(&text[..43], b"FTS1:0001020304050607000300f1123456ff2:uVRG");
        assert_eq!(&text[355..], b"EjRW");
        assert_eq!(stable_text(&packet[..239], 3, 0, &mut text), 359);
        assert_eq!(&text[355..], b"EjQ=");
    }

    #[test]
    fn tricolor_cycles_walk_sparse_phases_and_survive_missing_colours() {
        assert_eq!(tricolor_screens(0), 0);
        assert_eq!(tricolor_slots(0, 0, 0), None);
        assert_eq!(tricolor_slots(0, usize::MAX, 1), Some([0, 0, 0]));
        assert_eq!(tricolor_screens(134), 47);
        // Initial passes cover each display position for strides 1..=6.
        for total in 2..=102447 {
            let screens = tricolor_screens(total);
            assert!((total.div_ceil(3)..=total.div_ceil(3) + 6).contains(&screens));
            for d in [2, 3, 5] {
                assert_ne!(screens % d, 0);
            }
            assert_eq!(tricolor_slots(screens, 0, total), None);
            assert!(tricolor_slots(screens - 1, usize::MAX, total)
                .unwrap()
                .iter()
                .all(|&slot| slot < total));
            // Every lane sees every slot in the first three passes.
            // The same exposure recurs at all camera phases within
            // one period of observations, even if two colours are lost.
            let period = tricolor_period(screens);
            assert!(period > 6 * screens && period < 7 * screens);
            for d in [2, 3, 5, 7, 11, 13, 17, 19] {
                assert_ne!(period % d, 0);
            }
        }
    }

    #[test]
    fn tricolor_recovery_at_sparse_camera_ticks() {
        for total in [3, 5, 7, 9, 10, 21, 33, 39, 57, 132, 133, 134, 135, 752] {
            let screens = tricolor_screens(total);
            let period = tricolor_period(screens);
            // Use the real chronological screen sequence, including
            // padding and offsets that cross a nominal pass boundary.
            let mut schedule = Vec::new();
            for tick in 0..period {
                let slots = tricolor_slots(tick % screens, tick / screens, total).unwrap();
                let later = tick + period;
                assert_eq!(
                    tricolor_slots(later % screens, later / screens, total),
                    Some(slots)
                );
                schedule.push(slots);
            }
            for stride in 1..=19 {
                for start in 0..stride {
                    let mut received = vec![0u8; total];
                    for sample in 0..period {
                        let tick = start + sample * stride;
                        let slots = schedule[tick % period];
                        for (lane, slot) in slots.into_iter().enumerate() {
                            received[slot] |= 1 << lane;
                        }
                        if stride <= 6 && sample + 1 == screens {
                            assert!(received.iter().all(|&mask| mask != 0));
                        }
                        if stride <= 6 && sample + 1 == 4 * screens {
                            assert!(received.iter().all(|mask| mask.count_ones() >= 2));
                        }
                    }
                    // Every slot arrived on every individual colour.
                    assert!(received.iter().all(|&mask| mask == 7));
                }
            }
        }
    }

    #[test]
    fn tricolor_planes_are_identical_to_the_same_fts1_slices_in_monochrome() {
        ENGINE.with_borrow_mut(|e| {
            e.name[..5].copy_from_slice(b"x.txt");
            for i in 0..1728 {
                e.input[i] = (i * 19) as u8;
            }
        });
        assert_eq!(prepare(1728, 5, 0), 1);
        assert_eq!(stable_screens(), 9);
        assert_eq!(color_screens(), 7);
        let copy = || ENGINE.with_borrow(|e| e.pixels[..73 * 73].to_vec());
        let mono: Vec<_> = (0..9)
            .map(|i| {
                assert!(!stable_frame(i, 0).is_null());
                copy()
            })
            .collect();
        for pass in 0..3 {
            for i in 0..7 {
                assert!(!color_frame(i, pass).is_null());
                assert_eq!(side(), 73);
                let pixels = copy();
                for lane in 0..3 {
                    let mask = 4 >> lane;
                    let slot = (3 * i + (lane + pass) % 3) % 9;
                    assert!(pixels
                        .iter()
                        .zip(&mono[slot])
                        .all(|(a, b)| a & mask == b & mask));
                }
            }
        }
        assert!(color_frame(7, 0).is_null());
        assert_eq!(side(), 0);
        ENGINE.with_borrow_mut(|e| {
            e.name[..5].copy_from_slice(b"y.txt");
            e.input[0] = 3;
        });
        assert_eq!(prepare(1, 5, 0), 1);
        assert_eq!(color_screens(), 1);
        assert!(!color_frame(0, 0).is_null());
        assert!(copy().iter().all(|&x| x == 0 || x == 7));
        clear();
        assert_eq!(color_screens(), 0);
        assert!(color_frame(0, 0).is_null());
    }

    #[test]
    fn stable_passes_are_contiguous_permutations_with_a_moving_start() {
        assert_eq!(stable_slot(0, 0, 0), None);
        for total in [1, 3, 4, 5, 8, 9, 10, 18, 31, 40, 102442] {
            for pass in [0, 1, 2, 10, 11, 12, usize::MAX] {
                let first = stable_slot(0, pass, total).unwrap();
                if pass == 0 {
                    assert_eq!(first, 0);
                } else if total > 1 {
                    assert_ne!(first, stable_slot(0, pass - 1, total).unwrap());
                }
                for i in 0..total {
                    assert_eq!(stable_slot(i, pass, total), Some((first + i) % total));
                }
                assert_eq!(stable_slot(total, pass, total), None);
            }
        }
    }

    #[test]
    fn stable_captures_every_second_third_or_fourth_frame_change_phase() {
        for total in 3..=128 {
            for stride in 2..=4 {
                for phase in 0..stride {
                    let mut seen = vec![false; total];
                    for tick in (phase..10 * total).step_by(stride) {
                        let slot = stable_slot(tick % total, tick / total, total).unwrap();
                        seen[slot] = true;
                    }
                    assert!(seen.iter().all(|&ok| ok), "{total} {stride} {phase}");
                }
            }
        }
    }

    #[test]
    fn stable_every_seventh_tick_recovers_a_packet_on_the_134_screen_loop() {
        // Eleven full data packets, one short data packet and three FTF3
        // repair packets. Each also carries one FTS1 XOR subframe.
        const TOTAL: usize = 134;
        let mut widths = [9; 15];
        widths[11] = 8;
        let mut ends = widths;
        for i in 1..ends.len() {
            ends[i] += ends[i - 1];
        }
        assert_eq!(ends[14], TOTAL);
        assert_eq!(stable_rotation(TOTAL), 3);
        for phase in 0..7 {
            let mut masks = [0u16; 15];
            let mut first = None;
            for tick in (phase..11 * TOTAL).step_by(7) {
                let slot = stable_slot(tick % TOTAL, tick / TOTAL, TOTAL).unwrap();
                let packet = ends.partition_point(|&end| end <= slot);
                let sub = slot + widths[packet] - ends[packet];
                masks[packet] |= 1 << sub;
                if masks[packet].count_ones() as usize >= widths[packet] - 1 {
                    first.get_or_insert(tick);
                }
            }
            assert!(first.is_some_and(|tick| tick < 6 * TOTAL));
            for (mask, width) in masks.iter().zip(widths) {
                assert!(mask.count_ones() as usize >= width - 1);
            }
        }
    }

    #[test]
    fn stable_large_and_short_loops_change_start_and_cover_sparse_camera_phases() {
        // Track all sampling phases in one bitset per screen. An image at
        // tick t is visible to the camera with initial phase t % stride.
        for total in (3..=134).chain([151, 259, 511, 1024, 27355, 102442]) {
            let mut starts = Vec::with_capacity(29 * 19);
            for pass in 0..29 * 19 {
                let first = stable_slot(0, pass, total).unwrap();
                assert_ne!(starts.last(), Some(&first), "total={total} pass={pass}");
                starts.push(first);
            }
            for stride in 2..=19 {
                let mut phases = vec![0u32; total];
                let mut remaining = total;
                let all = (1 << stride) - 1;
                for (pass, &first) in starts.iter().take(29 * stride).enumerate() {
                    for i in 0..total {
                        let seen = &mut phases[(first + i) % total];
                        if *seen != all {
                            *seen |= 1 << ((pass * total + i) % stride);
                            if *seen == all {
                                remaining -= 1;
                            }
                        }
                    }
                    if remaining == 0 {
                        break;
                    }
                }
                assert_eq!(remaining, 0, "total={total} stride={stride}");
            }
        }
    }

    #[test]
    fn stable_rotation_avoids_small_prime_factors_for_every_large_plan() {
        const MAX_SCREENS: usize = 11383 * 9;
        for total in 20..=MAX_SCREENS {
            let shift = stable_rotation(total);
            assert!((1..total).contains(&shift));
            let period = if shift <= total / 2 { total - shift } else { 2 * total - shift };
            for p in [2, 3, 5, 7, 11, 13, 17, 19] {
                assert_ne!(period % p, 0, "total={total} p={p}");
            }
            for pass in [u32::MAX as usize, usize::MAX] {
                let last = stable_slot(total - 1, pass, total).unwrap();
                assert!(last < total);
                assert_ne!(last, stable_slot(total - 1, pass - 1, total).unwrap());
            }
        }
    }

    #[test]
    fn stable_render_is_opt_in_and_resets_with_the_file() {
        clear();
        assert_eq!(stable_screens(), 0);
        assert!(stable_frame(0, 0).is_null());
        let name = format!("{}.txt", "x".repeat(116));
        ENGINE.with_borrow_mut(|e| {
            e.name.copy_from_slice(name.as_bytes());
            e.input[..1728].fill(42);
            e.profile.fill(0x33);
        });
        assert_eq!(prepare(1728, 120, 1), 1);
        assert_eq!(packet_count(), 1);
        assert_eq!(stable_screens(), 9);
        for index in 0..9 {
            assert!(!stable_frame(index, 0).is_null());
            assert_eq!(side(), 73);
            ENGINE.with_borrow(|e| {
                assert!(e.pixels[..73 * 73].iter().all(|&x| x == 0 || x == 7));
            });
        }
        assert!(stable_frame(9, 0).is_null());
        assert_eq!(side(), 0);
        assert!(!frame(0, 0, 0).is_null());
        assert_eq!(side(), 161);
        ENGINE.with_borrow_mut(|e| e.name[..5].copy_from_slice(b"a.txt"));
        assert_eq!(prepare(1, 5, 0), 1);
        assert_eq!(stable_screens(), 1);
        assert!(!stable_frame(0, usize::MAX).is_null());
        assert_eq!(prepare(0, 0, 0), 0);
        assert_eq!(stable_screens(), 0);
        assert_eq!(side(), 0);
        clear();
    }

    #[test]
    fn compressed_tagged_grammar_and_capacity() {
        let msg = format!("FTX3:Z2000000:{}:{}", "a".repeat(64), "A".repeat(43));
        let pair = format!("{}:{}", msg, "B".repeat(43));
        for stem in [&msg, &pair] {
            for text in [stem.clone(), format!("{}:{}", stem, "D".repeat(46))] {
                assert!(valid_tagged(text.as_bytes()));
                ENGINE.with_borrow_mut(|e| e.input[..text.len()].copy_from_slice(text.as_bytes()));
                assert!(!tagged(text.len()).is_null());
                assert_eq!(side(), 57);
                for bad in ["2000001", "0000000", "000000g"] {
                    assert!(!valid_tagged(text.replace("2000000", bad).as_bytes()));
                }
            }
        }
        assert!(!valid_tagged(pair.replace('B', "A").as_bytes()));
        assert!(!valid_tagged(pair.replace("2000000", "0a00000").as_bytes()));
    }

    #[test]
    fn tagged_rejects_unknown_grammar_and_cleans_every_exit() {
        let test = |text: &str| {
            ENGINE.with_borrow_mut(|e| e.input[..text.len()].copy_from_slice(text.as_bytes()));
            let ptr = tagged(text.len());
            ENGINE.with_borrow(|e| {
                assert!(e.input[..TICKET_CODE].iter().all(|&b| b == 0));
                assert!(e.pixels.iter().all(|&b| b == 0 || b == 7));
            });
            !ptr.is_null()
        };
        let profile = "a".repeat(46);
        let token = "_".repeat(43);
        assert!(test(&format!("FTPC1:{profile}")));
        assert_eq!(side(), 33);
        assert!(test(&format!("FTX1:{token}:{profile}")));
        assert_eq!(side(), 41);
        for text in [
            format!("FTPC1:{profile}="),
            format!("FTPC1:{}", &profile[..45]),
            format!("FTPC2:{profile}"),
            format!("FTPC1:/{}", &profile[..45]),
            format!("FTX1:{token}.{profile}"),
            format!("FTX1:{token}"),
            format!("FTX1:+{}:{profile}", &token[..42]),
            format!("FTX1:{token}:{}=", &profile[..45]),
        ] {
            assert!(!test(&text));
            assert_eq!(side(), 0);
        }
        assert!(tagged(usize::MAX).is_null());
    }

    #[test]
    fn pair_tickets_are_strict_and_use_version_10() {
        let t1 = "a".repeat(43);
        let t2 = "-".repeat(43);
        let hash = "0f".repeat(32);
        let profile = "b".repeat(46);
        let base = format!("FTX2:{t1}:{t2}:{hash}");
        let test = |text: &str| {
            ENGINE.with_borrow_mut(|e| e.input[..text.len()].copy_from_slice(text.as_bytes()));
            let ptr = tagged(text.len());
            ENGINE.with_borrow(|e| {
                assert!(e.input[..text.len()].iter().all(|&b| b == 0));
                assert!(e.pixels.iter().all(|&b| b == 0 || b == 7));
            });
            !ptr.is_null()
        };
        for valid in [base.clone(), format!("{base}:{profile}")] {
            assert!(test(&valid));
            assert_eq!(side(), 57);
        }
        for bad in [
            format!("FTX2:{t1}:{t1}:{hash}"),
            format!("FTX2:{t1}:{t2}:{}", hash.to_uppercase()),
            format!("FTX2:{t1}:{t2}:g{}", &hash[1..]),
            format!("FTX2:{t1}:+{}:{hash}", &t2[1..]),
            format!("{base}:{}=", &profile[1..]),
            format!("{base}:{}", &profile[1..]),
            format!("{base}::{profile}"),
            base.replace("FTX2:", "FTX1:"),
            base.replace(':', "."),
            base[..PAIR_CODE - 1].to_owned(),
        ] {
            assert!(!test(&bad));
            assert_eq!(side(), 0);
        }
    }

    #[test]
    fn packed_file_qr_is_module_identical_to_the_segment_encoder() {
        for size in [31, 127, 255, 256, 1023, 1781, 1877, 1909, 1910, 1911] {
            let data: Vec<u8> = (0..size).map(|i| (i * 13 + i / 256) as u8).collect();
            let reference = QrCode::encode_segments_advanced(
                &[QrSegment::make_bytes(&data)],
                QrCodeEcc::Medium,
                Version::new(VERSION),
                Version::new(VERSION),
                Some(Mask::new(3)),
                false,
            )
            .unwrap();
            let packed = file_qr(&data);
            for y in 0..reference.size() {
                for x in 0..reference.size() {
                    assert_eq!(packed.get_module(x, y), reference.get_module(x, y));
                }
            }
        }
    }

    #[test]
    fn ticket_is_restricted_to_the_fixed_token_alphabet() {
        ENGINE.with_borrow_mut(|e| e.input[..TOKEN].fill(b'_'));
        assert!(!ticket().is_null());
        assert_eq!(side(), 33);
        ENGINE.with_borrow_mut(|e| {
            e.input[..TOKEN].fill(b'a');
            e.input[TOKEN - 1] = b':';
        });
        assert!(ticket().is_null());
        assert_eq!(side(), 0);
    }
}

#[cfg(test)]
mod adaptive_tests {
    use super::*;

    // A Zstandard frame containing an optional literal prefix and RLE
    // blocks only. Construct the exact payload used for the source bytes.
    fn candidate(prefix: &[u8], size: usize) -> Vec<u8> {
        let mut z = vec![0x28, 0xb5, 0x2f, 0xfd, 0, 0x58];
        if !prefix.is_empty() {
            z.extend_from_slice(&((prefix.len() as u32) << 3).to_le_bytes()[..3]);
            z.extend_from_slice(prefix);
        }
        let mut n = size;
        while n > 0 {
            let len = n.min(128 * 1024);
            n -= len;
            let bits = (len as u32) << 3 | 2 | u32::from(n == 0);
            z.extend_from_slice(&bits.to_le_bytes()[..3]);
            z.push(0x55);
        }
        z
    }

    fn stage(name: &[u8], head: &[u8], body: usize) {
        ENGINE.with_borrow_mut(|e| {
            e.id.fill(0x41);
            e.profile.fill(0x27);
            e.name[..name.len()].copy_from_slice(name);
            e.input[..head.len()].copy_from_slice(head);
            e.input[head.len()..head.len() + body].fill(0x55);
        });
    }
    fn offer(b: &[u8], mode: usize) -> usize {
        ENGINE.with_borrow_mut(|e| e.input[..b.len()].copy_from_slice(b));
        let result = offer_zstd(b.len(), mode);
        ENGINE.with_borrow(|e| assert!(e.input[..b.len()].iter().all(|v| *v == 0)));
        result
    }
    fn packet() -> Vec<u8> {
        ENGINE.with_borrow(|e| {
            let mut raw = [0; PACKET];
            e.file
                .as_ref()
                .unwrap()
                .packet(0, &e.wire, &mut raw)
                .to_vec()
        })
    }

    #[test]
    fn grid_zstd_preserves_the_current_plan_until_the_active_renderer_has_committed() {
        let name = b"source.csv";
        let n = 169_783;
        let payload = candidate(&[], n);
        let allowed = |v: &[u8]| {
            ENGINE.with_borrow_mut(|e| e.input[..v.len()].copy_from_slice(v));
            let ok = grid_zstd(v.len());
            ENGINE.with_borrow(|e| assert!(e.input[..v.len()].iter().all(|v| *v == 0)));
            ok
        };
        stage(name, &[], n);
        assert_ne!(prepare_mode(n, name.len(), 0, 3), 0);
        let before = packet();
        let len = wire_len();
        assert_eq!(allowed(&payload), 1);
        assert_eq!(allowed(&payload[..payload.len()-1]), 0);
        assert_eq!(allowed(&candidate(&[],n-1)), 0);
        assert_eq!(grid_zstd(usize::MAX), 0);
        assert_eq!(len, wire_len());
        assert_eq!(before, packet());
        assert!(!frame(0, 0, 0).is_null());
        assert_eq!(allowed(&payload), 0);
        // An ordinary name resembling a multipart prefix still needs three
        // extra bytes. No rejection may erase or reinterpret its current plan.
        let long = format!("FTB4-{}.csv", "a".repeat(109));
        assert_eq!(long.len(), 118);
        stage(long.as_bytes(), &[], n);
        assert_ne!(prepare_mode(n, long.len(), 0, 3), 0);
        assert_eq!(allowed(&payload), 0);
        stage(name,&[],n);
        assert_ne!(prepare_mode(n,name.len(),0,2),0);
        assert_eq!(allowed(&payload),0);
        clear();
        assert_eq!(allowed(&payload),0);
    }

    #[test]
    fn single_file_and_multipart_offers_keep_source_identity_and_clear_caches() {
        let ordinary = b"sample.csv".to_vec();
        let name = format!(
            "FTB4-{}-{}-05000000.part10",
            "ab".repeat(8),
            "ef".repeat(32)
        )
        .into_bytes();
        let mut header = vec![10];
        header.extend_from_slice(&ordinary);
        header.extend_from_slice(&[0x38; 32]);
        for (original, head, marked) in [
            (ordinary.as_slice(), &[][..], b":Z:sample.csv".to_vec()),
            (
                name.as_slice(),
                header.as_slice(),
                [&b"FTB5-Z-"[..], &name[5..]].concat(),
            ),
        ] {
            stage(original, head, PART_BYTES);
            assert!(prepare_mode(PART_BYTES + head.len(), original.len(), 1, 3) > 0);
            let old = packet();
            let before = color_screens();
            let compressed = candidate(head, PART_BYTES);
            assert_eq!(offer(&compressed, 2), 0);
            assert_eq!(packet(), old);
            assert_eq!(offer(&compressed, 3), 1);
            assert!(color_screens() < before);
            assert_eq!(wire_len(), compressed.len());
            let new = packet();
            assert_eq!(&new[..15], &old[..15]);
            assert_eq!(&new[18..24], &old[18..24]);
            assert_eq!(new[24] as usize, marked.len());
            assert_eq!(&new[25..25 + marked.len()], marked);
            assert_eq!(&new[25 + marked.len()..25 + marked.len() + 34], &[0x27; 34]);
            assert_eq!(&new[25 + marked.len() + 34..new.len() - 4], &compressed);
            assert_eq!(offer(&compressed, 3), 0);
            assert_eq!(packet(), new);
            clear();
            assert_eq!(offer(&compressed, 3), 0);
            assert_eq!(color_screens(), 0);
        }
    }

    #[test]
    fn long_names_reject_marker_overflow_and_offers_cannot_mutate_rendered_ids() {
        let raw = 1024 * 1024;
        for n in [117, 118, 120] {
            let name = format!("{}.txt", "X".repeat(n - 4));
            let z = candidate(&[], raw);
            stage(name.as_bytes(), &[], raw);
            assert!(prepare(raw, n, 0) > 0);
            let old = packet();
            assert_eq!(offer(&z, 3), usize::from(n == 117));
            if n == 117 {
                assert_eq!(packet()[24], 120);
            } else {
                assert_eq!(packet(), old);
            }
            stage(name.as_bytes(), &[], raw);
            assert!(prepare_mode(raw, n, 1, 3) > 0);
            assert!(!data_first_frame(0, 0).is_null());
            assert_eq!(offer(&z, 3), 0);
        }
        assert_eq!(offer_zstd(usize::MAX, 3), 0);
        assert_eq!(prepare_mode(1, 5, 1, usize::MAX), 0);
        assert_eq!(wire_len(), 0);
    }

    #[test]
    fn same_v36_screen_can_shrink_in_v14_but_only_when_requested() {
        let raw = 1728;
        for mode in [0, 1, 2, 3] {
            stage(b"a.txt", &[], raw);
            assert_eq!(prepare_mode(raw, 5, 0, mode), 1);
            let compressed = wire_len();
            if mode < 2 {
                assert_eq!(compressed, raw);
            } else {
                assert!(compressed < raw);
                assert_eq!(color_screens(), 1);
            }
            assert_eq!(offer(&candidate(&[], raw), mode), 0);
            assert_eq!(wire_len(), compressed);
        }
        stage(b"a.txt", &[], raw);
        assert_eq!(prepare(raw, 5, 0), 1);
        assert_eq!(wire_len(), raw);
        assert_eq!(color_screens(), 7);
    }
}
