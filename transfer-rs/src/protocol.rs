//! Wire-compatible with the mini-program's FTPrism (FTF3, big endian).
use crate::adaptive::{self, Mode};
use miniz_oxide::deflate::core::{
    compress, create_comp_flags_from_zip_params, deflate_flags::TDEFL_FILTER_MATCHES,
    CompressorOxide, TDEFLFlush, TDEFLStatus,
};

pub const LIMIT: usize = 15 * 1024 * 1024;
const _: () = assert!(LIMIT < 1 << 24);
pub const MAX_NAME: usize = 120;
const HEADER: usize = 25;
pub(super) const BLOCK: usize = 1728;
const GROUP: usize = 24;
pub const PROFILE: usize = 34;
pub const PACKET: usize = HEADER + MAX_NAME + PROFILE + BLOCK + 4;
const FLAG: u16 = 0x8000;

pub fn valid_name(name: &[u8]) -> bool {
    let Ok(value) = std::str::from_utf8(name) else {
        return false;
    };
    let Some((stem, extension)) = value.rsplit_once('.') else {
        return false;
    };
    !stem.is_empty()
        && name.len() <= MAX_NAME
        && !value.chars().any(|c| {
            matches!(c, '\0'..='\u{1f}' | '\u{7f}' | '\u{202a}'..='\u{202e}' |
            '\u{2066}'..='\u{2069}' | '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|')
        })
        && [
            "txt", "csv", "pdf", "png", "jpg", "jpeg", "docx", "xlsx", "zip", "7z", "rar", "tar",
            "tgz", "gz", "tbz", "tbz2", "bz2", "txz", "xz",
        ]
        .iter()
        .any(|allowed| extension.eq_ignore_ascii_case(allowed))
}

fn crc32(input: &[u8]) -> u32 {
    // Slicing by eight shortens the dependency chain on large source buffers.
    const TABLE: [[u32; 256]; 8] = {
        let mut table = [[0; 256]; 8];
        let mut i = 0;
        while i < 256 {
            let mut value = i as u32;
            let mut j = 0;
            while j < 8 {
                value = (value >> 1) ^ if value & 1 == 1 { 0xedb88320 } else { 0 };
                j += 1;
            }
            table[0][i] = value;
            i += 1;
        }
        let mut row = 1;
        while row < 8 {
            let mut i = 0;
            while i < 256 {
                let prev = table[row - 1][i];
                table[row][i] = table[0][prev as u8 as usize] ^ (prev >> 8);
                i += 1;
            }
            row += 1;
        }
        table
    };
    let mut crc = u32::MAX;
    let mut chunks = input.chunks_exact(8);
    for b in &mut chunks {
        let low = crc ^ u32::from_le_bytes([b[0], b[1], b[2], b[3]]);
        crc = TABLE[7][low as u8 as usize]
            ^ TABLE[6][(low >> 8) as u8 as usize]
            ^ TABLE[5][(low >> 16) as u8 as usize]
            ^ TABLE[4][(low >> 24) as usize]
            ^ TABLE[3][b[4] as usize]
            ^ TABLE[2][b[5] as usize]
            ^ TABLE[1][b[6] as usize]
            ^ TABLE[0][b[7] as usize];
    }
    for &byte in chunks.remainder() {
        crc = (crc >> 8) ^ TABLE[0][(crc as u8 ^ byte) as usize];
    }
    !crc
}

#[derive(Clone, Copy, Debug)]
pub struct Plan {
    pub count: usize,
    pub screens: usize,
    groups: usize,
    base: usize,
    extra: usize,
    parity: usize,
    step: usize,
}

impl Plan {
    fn new(bytes: usize) -> Self {
        debug_assert!((1..=LIMIT).contains(&bytes));
        let blocks = bytes.div_ceil(BLOCK);
        let groups = blocks.div_ceil(GROUP);
        let parity = if blocks == 1 {
            0
        } else {
            blocks.div_ceil(4 * groups).max(2)
        };
        let count = blocks + groups * parity;
        // Match the receiver's interleaver, including the two short lanes
        // at the end of a pass. Rotation avoids locking to one sampling rate.
        let mut step = 0;
        if groups >= 3 {
            while step < (groups - 3).max(1) {
                let span = groups - step;
                if [2, 3, 5, 7, 11].iter().all(|d| !span.is_multiple_of(*d)) {
                    break;
                }
                step += 1;
            }
        }
        Self {
            count,
            screens: count.div_ceil(3),
            groups,
            base: blocks / groups,
            extra: blocks % groups,
            parity,
            step,
        }
    }

    // Return the first data block of a stripe, its width and the row within it.
    fn position(self, index: usize) -> (usize, usize, usize) {
        let t = index % self.screens;
        let serial = if self.groups == 1 {
            index
        } else {
            2 * t + t.min(self.count - 2 * self.screens) + index / self.screens
        };
        let round = serial / self.groups;
        let shift = (self.base + self.parity - round) * self.step % self.groups;
        let group = (serial + self.groups - shift) % self.groups;
        let first = self.base * group + group.min(self.extra);
        let width = self.base + usize::from(group < self.extra);
        (first, width, round)
    }

    #[cfg(test)]
    pub(super) fn new_for_test(blocks: usize) -> Self {
        Self::new((blocks - 1) * BLOCK + 1)
    }

    pub(super) fn is_data(self, index: usize) -> bool {
        let (_, width, round) = self.position(index);
        round < width
    }

    pub fn channels(self, screen: usize, pass: usize, mono: bool) -> Option<[usize; 3]> {
        if mono {
            return (screen < self.count).then_some([screen; 3]);
        }
        if screen >= self.screens {
            return None;
        }
        // One extra presentation tick holds the final screen of an odd pass.
        // For stride 2/3/4 sampling, keep (period - direction) coprime to 12.
        // The first pass is unchanged. Shift an extra place on long retries
        // and sooner for two screens (stride 4 sees only every second pass).
        let n = self.screens;
        let period = n + n % 2;
        let bump = if n == 2 { 2 } else { 11 };
        let offset = (pass % n + (pass / bump) % n) % n;
        let shift = if period % 3 == 1 { n - offset } else { offset };
        let t = (screen + shift) % n;
        // Avoid tying each recovered packet to the same colour every third pass.
        let rotation = (pass % 3 + (pass / 4) % 3) % 3;
        Some(std::array::from_fn(|c| {
            let lane = (c + rotation) % 3;
            (t + lane * self.screens) % self.count
        }))
    }
}

// Cauchy coefficients 1 / ((24 + repair row) XOR column) in GF(256),
// polynomial 0x11d. The 31 possible factors share one small set of tables.
const PRODUCTS: [[u8; 256]; 32] = {
    let mut exp = [0u8; 510];
    let mut log = [0usize; 256];
    let mut i = 0;
    let mut x = 1u16;
    while i < 255 {
        exp[i] = x as u8;
        exp[i + 255] = x as u8;
        log[x as usize] = i;
        x <<= 1;
        if x & 256 != 0 {
            x ^= 0x11d;
        }
        i += 1;
    }
    let mut rows = [[0u8; 256]; 32];
    let mut factor = 1;
    while factor < 32 {
        let mut j = 1;
        while j <= 255 {
            rows[factor][j] = exp[255 - log[factor] + log[j]];
            j += 1;
        }
        factor += 1;
    }
    rows
};

fn chunk(wire: &[u8], i: usize) -> &[u8] {
    &wire[i * BLOCK..wire.len().min((i + 1) * BLOCK)]
}

// Raw RFC 1951 only. A partial stream is never usable. Reuse the destination
// for all trials and for the final pass, bounded by the original byte count.
fn deflate(raw: &[u8], wire: &mut [u8], flags: u32) -> usize {
    let mut compressor = CompressorOxide::new(flags);
    let (status, consumed, size) = compress(
        &mut compressor,
        raw,
        &mut wire[..raw.len()],
        TDEFLFlush::Finish,
    );
    if status == TDEFLStatus::Done && consumed == raw.len() && size > 0 {
        size.min(raw.len())
    } else {
        raw.len()
    }
}

// miniz_oxide 0.8.9 stores its match probe budget in the low 12 flag bits.
// A shallow lazy search suits repeated headers. Filtering out short matches
// can save substantially more on rapidly changing numeric columns.
const LAZY: u32 = 12;
const FILTERED: u32 = 2 | TDEFL_FILTER_MATCHES;
const SAMPLE: usize = 64 * 1024;
fn strategy(raw: &[u8], wire: &mut [u8]) -> u32 {
    let fast = create_comp_flags_from_zip_params(1, 0, 0);
    if raw.len() < 4 * SAMPLE {
        return fast;
    }
    let deep = create_comp_flags_from_zip_params(6, 0, 0);
    let last = raw.len() - SAMPLE;
    // Repeated headers in a mixed export can bias the first/middle/last
    // estimate. Include both interior quarters when the windows fit disjointly.
    let offsets = [0, last / 2, last, last / 4, last * 3 / 4];
    let windows = if raw.len() >= 5 * SAMPLE { 5 } else { 3 };
    let mut score = |flags| {
        let (mut total, mut lo, mut hi) = (0, SAMPLE, 0);
        for &start in &offsets[..windows] {
            let size = deflate(&raw[start..start + SAMPLE], wire, flags);
            total += size;
            lo = lo.min(size);
            hi = hi.max(size);
        }
        (total, hi - lo)
    };
    let (lazy, spread) = score(LAZY);
    if lazy == windows * SAMPLE {
        // Even when no sample compresses, still try the entire input.
        return fast;
    }
    // A large difference in compressibility between regions makes the
    // sample total unreliable. Keep the established full-search baseline.
    if spread > SAMPLE / 8 {
        return deep;
    }
    let (filtered, _) = score(FILTERED);
    let best = lazy.min(filtered);
    if score(deep).0 < best {
        deep
    } else if filtered < lazy {
        FILTERED
    } else {
        LAZY
    }
}

#[cfg(test)]
fn pack(raw: &[u8], wire: &mut [u8]) -> (usize, Plan) {
    pack_for(raw, wire, Mode::Color, 0)
}

fn pack_for(raw: &[u8], wire: &mut [u8], mode: Mode, overhead: usize) -> (usize, Plan) {
    let original = Plan::new(raw.len());
    let original_cost = mode.cost(original, raw.len(), overhead);
    if original_cost > 1 {
        let flags = strategy(raw, wire);
        let mut size = deflate(raw, wire, flags);
        // A compressible region may lie entirely between the probes. If a
        // supposedly incompressible file actually shrinks, keep the original
        // full search rather than transmitting the lower-ratio fast trial.
        if raw.len() >= 4 * SAMPLE
            && flags == create_comp_flags_from_zip_params(1, 0, 0)
            && size < raw.len()
        {
            size = deflate(raw, wire, create_comp_flags_from_zip_params(6, 0, 0));
        }
        if size < raw.len() {
            let compressed = Plan::new(size);
            if mode.cost(compressed, size, overhead) < original_cost {
                return (size, compressed);
            }
        }
    }
    wire[..raw.len()].copy_from_slice(raw);
    (raw.len(), original)
}

pub struct File {
    pub plan: Plan,
    pub len: usize,
    header: [u8; HEADER + MAX_NAME + PROFILE],
    tagged: bool,
}

impl File {
    pub fn prepare(
        raw: &[u8],
        name: &[u8],
        id: &[u8; 8],
        profile: Option<&[u8; PROFILE]>,
        wire: &mut [u8],
    ) -> Self {
        Self::prepare_for(raw, name, id, profile, wire, Mode::Color)
    }

    pub(super) fn prepare_for(
        raw: &[u8],
        name: &[u8],
        id: &[u8; 8],
        profile: Option<&[u8; PROFILE]>,
        wire: &mut [u8],
        mode: Mode,
    ) -> Self {
        let overhead = HEADER + name.len() + usize::from(profile.is_some()) * PROFILE + 4;
        let (len, plan) = pack_for(raw, wire, mode, overhead);
        let mut header = [0; HEADER + MAX_NAME + PROFILE];
        header[..4].copy_from_slice(b"FTF3");
        header[4..12].copy_from_slice(id);
        header[12..15].copy_from_slice(&(raw.len() as u32).to_be_bytes()[1..]);
        header[15..18].copy_from_slice(&(len as u32).to_be_bytes()[1..]);
        header[20..24].copy_from_slice(&crc32(raw).to_be_bytes());
        header[24] = name.len() as u8;
        header[HEADER..HEADER + name.len()].copy_from_slice(name);
        if let Some(value) = profile {
            let start = HEADER + name.len();
            header[start..start + PROFILE].copy_from_slice(value);
        }
        Self {
            plan,
            len,
            header,
            tagged: profile.is_some(),
        }
    }

    // A non-consuming Zstandard check must enforce the same admissible
    // name and prefix growth as an ordinary in-place offer.
    pub(super) fn fits_grid(&self, data: &[u8]) -> bool {
        let raw =
            u32::from_be_bytes([0, self.header[12], self.header[13], self.header[14]]) as usize;
        let n = self.header[24] as usize;
        let title = &self.header[HEADER..HEADER + n];
        let growth = if valid_name(title) {
            3
        } else if title.starts_with(b"FTB4-") {
            2
        } else {
            return false;
        };
        data.len() < raw && n + growth <= MAX_NAME && adaptive::single_frame(data, raw)
    }

    pub(super) fn offer(&mut self, zstd: &[u8], wire: &mut [u8], mode: Mode) -> bool {
        let raw =
            u32::from_be_bytes([0, self.header[12], self.header[13], self.header[14]]) as usize;
        if zstd.len() >= self.len || !adaptive::single_frame(zstd, raw) {
            return false;
        }
        let n = self.header[24] as usize;
        let old = &self.header[HEADER..HEADER + n];
        let (skip, prefix): (usize, &[u8]) = if valid_name(old) {
            (0, b":Z:")
        } else if old.starts_with(b"FTB4-") {
            // prepare has already checked the complete multipart envelope.
            (5, b"FTB5-Z-")
        } else {
            return false;
        };
        let len = n - skip + prefix.len();
        if len > MAX_NAME {
            return false;
        }
        let profile_bytes = usize::from(self.tagged) * PROFILE;
        let overhead = HEADER + profile_bytes + 4;
        let plan = Plan::new(zstd.len());
        if mode.cost(plan, zstd.len(), overhead + len)
            >= mode.cost(self.plan, self.len, overhead + n)
        {
            return false;
        }
        // Move the name tail and profile together. The frame id, original
        // byte count, original checksum and optional profile remain intact.
        self.header.copy_within(
            HEADER + skip..HEADER + n + profile_bytes,
            HEADER + prefix.len(),
        );
        self.header[HEADER..HEADER + prefix.len()].copy_from_slice(prefix);
        self.header[24] = len as u8;
        self.header[15..18].copy_from_slice(&(zstd.len() as u32).to_be_bytes()[1..]);
        wire[..zstd.len()].copy_from_slice(zstd);
        wire[zstd.len()..self.len].fill(0);
        self.len = zstd.len();
        self.plan = plan;
        true
    }
    pub fn clear(&mut self) {
        self.header.fill(0);
    }

    pub fn packet<'a>(&self, index: usize, wire: &[u8], out: &'a mut [u8; PACKET]) -> &'a [u8] {
        debug_assert!(index < self.plan.count);
        let wire = &wire[..self.len];
        let (first, width, round) = self.plan.position(index);
        let head = HEADER + self.header[24] as usize + if self.tagged { PROFILE } else { 0 };
        out[..head].copy_from_slice(&self.header[..head]);
        // Bit 15 is outside the packet range even at the 15 MiB limit.
        let flags = if self.tagged { FLAG } else { 0 };
        out[18..20].copy_from_slice(&(flags | index as u16).to_be_bytes());
        let end = if round < width {
            let data = chunk(wire, first + round);
            out[head..head + data.len()].copy_from_slice(data);
            head + data.len()
        } else {
            let body = &mut out[head..head + BLOCK];
            body.fill(0);
            for col in 0..width {
                let row = &PRODUCTS[(GROUP + round - width) ^ col];
                for (slot, &value) in body.iter_mut().zip(chunk(wire, first + col)) {
                    *slot ^= row[value as usize];
                }
            }
            head + BLOCK
        };
        let checksum = crc32(&out[..end]).to_be_bytes();
        out[end..end + 4].copy_from_slice(&checksum);
        &out[..end + 4]
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use miniz_oxide::inflate::decompress_to_vec;

    #[test]
    fn crc_matches_independent_bitwise_reference() {
        assert_eq!(crc32(b"123456789"), 0xcbf43926);
        let input: Vec<u8> = (0..PACKET + 8).map(|i| (i * 53 + i / 14) as u8).collect();
        for offset in 0..8 {
            for n in (0..65)
                .chain(BLOCK - 8..=BLOCK + 8)
                .chain(PACKET - 8..=PACKET)
            {
                let bytes = &input[offset..offset + n];
                let mut expected = u32::MAX;
                for &byte in bytes {
                    expected ^= byte as u32;
                    for _ in 0..8 {
                        expected = (expected >> 1) ^ if expected & 1 == 1 { 0xedb88320 } else { 0 };
                    }
                }
                assert_eq!(crc32(bytes), !expected);
            }
        }
    }

    #[test]
    fn probe_choices_roundtrip_and_mixed_content_cannot_hide_between_probes() {
        let n = 16 * SAMPLE;
        let mut x = 88123u32;
        let noise: Vec<u8> = (0..n)
            .map(|_| {
                x = x.wrapping_mul(1664525).wrapping_add(1013904223);
                (x >> 24) as u8
            })
            .collect();
        let mut mixed = noise.clone();
        mixed[2 * SAMPLE..5 * SAMPLE].fill(0);
        let mut table = String::new();
        let mut i = 0;
        while table.len() < n {
            use std::fmt::Write;
            writeln!(
                &mut table,
                "{},合成数据,{i},{},{}",
                i % 4096,
                i % 13,
                i * 13 % 13733
            )
            .unwrap();
            i += 1;
        }
        let mut wire = vec![0; n];
        assert_eq!(strategy(&table.as_bytes()[..n], &mut wire), FILTERED);
        for source in [&table.as_bytes()[..n], &mixed, &noise, &vec![31; n]] {
            let baseline = deflate(
                source,
                &mut wire,
                create_comp_flags_from_zip_params(6, 0, 0),
            );
            let (size, plan) = pack(source, &mut wire);
            assert!(size <= baseline);
            if size == n {
                assert_eq!(source, noise);
                assert_eq!(wire, source);
            } else {
                assert!(plan.screens < Plan::new(n).screens);
                assert_eq!(decompress_to_vec(&wire[..size]).unwrap(), source);
            }
        }
    }

    #[test]
    fn mixed_export_with_repeated_headers_does_not_add_screens() {
        use std::fmt::Write;
        let n = 16 * SAMPLE;
        let mut x = 88123u32;
        let mut next = || {
            x = x.wrapping_mul(1664525).wrapping_add(1013904223);
            x >> 24
        };
        let mut records = String::new();
        let mut header = String::new();
        for i in 0.. {
            if records.len() >= n {
                break;
            }
            writeln!(
                &mut records,
                "{i},2022-04-{},merchant{},{},{},{}",
                1 + next() % 30,
                next() % 19,
                next() % 30,
                next() % 62,
                i % 17
            )
            .unwrap();
            if header.len() < SAMPLE {
                writeln!(
                    &mut header,
                    "{},合成数据,{i},{},{}",
                    i % 4096,
                    i % 13,
                    i * 13 % 13733
                )
                .unwrap();
            }
        }
        let mut source = records.into_bytes();
        source.truncate(n);
        for start in [0, (n - SAMPLE) / 2, n - SAMPLE] {
            source[start..start + SAMPLE].copy_from_slice(&header.as_bytes()[..SAMPLE]);
        }
        let mut wire = vec![0; n];
        let baseline = deflate(
            &source,
            &mut wire,
            create_comp_flags_from_zip_params(6, 0, 0),
        );
        let (size, plan) = pack(&source, &mut wire);
        assert!(plan.screens <= Plan::new(baseline).screens);
        assert_eq!(decompress_to_vec(&wire[..size]).unwrap(), source);

        for start in [0, (n - SAMPLE) / 2, n - SAMPLE] {
            for byte in &mut source[start..start + SAMPLE] {
                *byte = b'0' + (next() % 10) as u8;
            }
        }
        let baseline = deflate(
            &source,
            &mut wire,
            create_comp_flags_from_zip_params(6, 0, 0),
        );
        let (size, plan) = pack(&source, &mut wire);
        assert!(plan.screens <= Plan::new(baseline).screens);
        assert_eq!(decompress_to_vec(&wire[..size]).unwrap(), source);
    }

    #[test]
    fn stable_packet_vector() {
        let mut wire = [0; 4];
        let file = File::prepare(
            &[0, 127, 128, 255],
            b"a.txt",
            &[0, 0, 0, 0, 254, 220, 186, 152],
            None,
            &mut wire,
        );
        let mut output = [0; PACKET];
        let vector = file.packet(0, &wire, &mut output);
        assert_eq!(vector,b"FTF3\x00\x00\x00\x00\xfe\xdc\xba\x98\0\0\x04\0\0\x04\0\0\x68\x68\x87\xb7\x05a.txt\x00\x7f\x80\xff\xdb\xa4\xcb\x83");
    }

    #[test]
    fn tagged_packets_preserve_name_wire_and_original_crc() {
        let mut source = vec![0; BLOCK * 25 + 1];
        let mut x = 128u32;
        for byte in &mut source {
            x = x.wrapping_mul(1664525).wrapping_add(1013904223);
            *byte = (x >> 24) as u8;
        }
        let mut wire = vec![0; source.len()];
        let name = [b'a'; MAX_NAME];
        let profile = std::array::from_fn(|i| (i * 7) as u8);
        let plain = File::prepare(&source, &name, &[3; 8], None, &mut wire);
        let tagged = File::prepare(&source, &name, &[3; 8], Some(&profile), &mut wire);
        assert_eq!(plain.len, source.len());
        assert_eq!(wire, source);
        assert_eq!(tagged.plan.count, plain.plan.count);
        assert!(Plan::new(LIMIT).count < FLAG as usize);
        let start = HEADER + MAX_NAME;
        let mut a = [0; PACKET];
        let mut b = [0; PACKET];
        let mut peak = 0;
        for i in 0..plain.plan.count {
            let old = plain.packet(i, &wire, &mut a);
            let new = tagged.packet(i, &wire, &mut b);
            peak = peak.max(new.len());
            assert_eq!(new.len(), old.len() + PROFILE);
            assert_eq!(&old[..18], &new[..18]);
            assert_eq!(&old[20..start], &new[20..start]);
            assert_eq!(u16::from_be_bytes([new[18], new[19]]), FLAG | i as u16);
            assert_eq!(&new[start..start + PROFILE], &profile);
            assert_eq!(
                &old[start..old.len() - 4],
                &new[start + PROFILE..new.len() - 4]
            );
            assert_eq!(
                &new[new.len() - 4..],
                &crc32(&new[..new.len() - 4]).to_be_bytes()
            );
        }
        assert_eq!(peak, 1911);
    }

    #[test]
    fn raw_deflate_only_when_fewer_screens() {
        let raw = vec![b'x'; LIMIT];
        let mut wire = vec![0; LIMIT];
        let (size, plan) = pack(&raw, &mut wire);
        assert!(plan.screens < Plan::new(LIMIT).screens);
        assert_eq!(decompress_to_vec(&wire[..size]).unwrap(), raw);
        let (n, p) = pack(&raw[..BLOCK], &mut wire);
        assert_eq!((n, p.screens), (BLOCK, 1));
        assert_eq!(&wire[..n], &raw[..BLOCK]);
    }

    #[test]
    fn smaller_stream_with_equal_screen_count_is_discarded() {
        let mut source = vec![0; 3200];
        let mut seed = 42u32;
        for b in &mut source[..2600] {
            seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
            *b = (seed >> 24) as u8;
        }
        let candidate = miniz_oxide::deflate::compress_to_vec(&source, 1);
        assert!(candidate.len() < source.len());
        assert_eq!(
            Plan::new(candidate.len()).screens,
            Plan::new(source.len()).screens
        );
        let mut wire = vec![0; source.len()];
        let (size, _) = pack(&source, &mut wire);
        assert_eq!(size, source.len());
        assert_eq!(source, wire);
    }

    #[test]
    fn old_limit_and_all_stripes_are_bijective() {
        assert_eq!(Plan::new(5 * 1024 * 1024).count, 3797);
        assert_eq!(Plan::new(10 * 1024 * 1024).count, 7587);
        assert_eq!(Plan::new(LIMIT).count, 11383);
        assert_eq!(Plan::new(LIMIT).screens, 3795);
        for blocks in 1..=LIMIT.div_ceil(BLOCK) {
            let plan = Plan::new((blocks - 1) * BLOCK + 1);
            let mut seen = vec![false; blocks + plan.parity * plan.groups];
            for i in 0..plan.count {
                let (first, k, round) = plan.position(i);
                assert!(round < k + plan.parity);
                let index = if round < k {
                    first + round
                } else {
                    let g = first.div_ceil(plan.base + 1);
                    let group = if first < plan.extra * (plan.base + 1) {
                        g
                    } else {
                        (first - plan.extra) / plan.base
                    };
                    blocks + group * plan.parity + round - k
                };
                assert!(!seen[index]);
                seen[index] = true;
            }
            assert!(seen.iter().all(|&b| b));
        }
    }

    #[test]
    fn offset_and_rotation_keep_passes_independent() {
        let p = Plan::new(24 * BLOCK);
        assert_eq!(p.channels(0, 0, false), Some([0, 10, 20]));
        assert_eq!(p.channels(0, 1, false), Some([19, 29, 9]));
        assert_eq!(p.channels(9, 2, false), Some([27, 7, 17]));
        assert_eq!(p.channels(10, 2, false), None);
        assert_eq!(p.channels(29, usize::MAX, true), Some([29; 3]));
        assert_eq!(p.channels(30, 0, true), None);
        assert!(p.channels(9, usize::MAX, false).is_some());
    }
}

#[cfg(test)]
mod adaptive_cost_tests {
    use super::*;
    use crate::{segment_count, tricolor_screens};

    #[test]
    fn screen_estimate_matches_actual_packet_lengths_for_headers_and_tails() {
        for tagged in [false, true] {
            for name_len in [5, 8, 101, 102, 103, 104, 117, 120] {
                for len in [
                    1,
                    64,
                    85,
                    240,
                    1050,
                    1727,
                    1728,
                    1729,
                    3456,
                    20494,
                    24 * BLOCK + 1,
                    47 * BLOCK + 3,
                    131 * BLOCK + 44,
                ] {
                    let plan = Plan::new(len);
                    let wire = vec![0x33; len];
                    let mut file = File {
                        header: [0; HEADER + MAX_NAME + PROFILE],
                        tagged,
                        plan,
                        len,
                    };
                    file.header[24] = name_len as u8;
                    let mut buf = [0; PACKET];
                    let slots = (0..plan.count)
                        .map(|i| segment_count(file.packet(i, &wire, &mut buf).len()))
                        .sum::<usize>();
                    let overhead = HEADER + 4 + name_len + usize::from(tagged) * PROFILE;
                    assert_eq!(Mode::Stable.cost(plan, len, overhead), slots);
                    let expected = if plan.count == 1 {
                        if slots <= 1 {
                            1
                        } else {
                            slots.div_ceil(3).max(2)
                        }
                    } else {
                        tricolor_screens(slots)
                    };
                    assert_eq!(Mode::Tricolor.cost(plan, len, overhead), expected);
                    assert_eq!(
                        Mode::Color.cost(plan, len, overhead),
                        plan.count.div_ceil(3)
                    );
                    assert_eq!(Mode::Mono.cost(plan, len, overhead), plan.count);
                }
            }
        }
    }
}
