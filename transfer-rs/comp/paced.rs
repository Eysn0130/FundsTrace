// One live reservation per module instance, no callbacks or host pointers.
// Save offsets only. Every row slice borrows the current input afresh.
use super::*;
use sha2::{Digest, Sha256};

const ABI: u32 = 0x46545332;
const DONE: u32 = 0x46545333;
const CRC_WINDOW: usize = 256 * 1024;
const ROW_WINDOW: usize = 512;
const BYTE_WINDOW: usize = 96 * 1024;

#[derive(Clone, Copy, Default)]
struct Span {
    at: usize,
    len: usize,
}
impl Span {
    fn save(src: &[u8], v: &[u8]) -> Option<Self> {
        if v.is_empty() {
            return Some(Self::default());
        }
        let at = (v.as_ptr() as usize).checked_sub(src.as_ptr() as usize)?;
        yes(at <= src.len() && v.len() <= src.len() - at)?;
        Some(Self { at, len: v.len() })
    }
    fn get(self, src: &[u8]) -> Option<&[u8]> {
        src.get(self.at..self.at + self.len)
    }
}
#[derive(Clone, Copy, Default)]
struct Slot {
    lanes: Span,
    kind: u8,
    body: Span,
    a: Span,
    b: Span,
    n: usize,
    k: usize,
    prev: i64,
}
impl Slot {
    fn save(src: &[u8], c: Column<'_>) -> Option<Self> {
        Some(Self {
            lanes: Span::save(src, c.lanes)?,
            kind: c.kind,
            body: Span::save(src, c.body.v)?,
            a: Span::save(src, c.a)?,
            b: Span::save(src, c.b)?,
            n: c.n,
            k: c.k,
            prev: c.prev,
        })
    }
    fn reopen(self, src: &[u8]) -> Option<Column<'_>> {
        Some(Column {
            lanes: self.lanes.get(src)?,
            kind: self.kind,
            body: Read {
                v: self.body.get(src)?,
            },
            a: self.a.get(src)?,
            b: self.b.get(src)?,
            n: self.n,
            k: self.k,
            prev: self.prev,
        })
    }
}

enum Phase {
    Envelope,
    Rows,
    Digest,
}
struct State {
    n: usize,
    bytes: usize,
    expected_crc: u32,
    phase: Phase,
    checksum: u32,
    start: usize,
    cursor: usize,
    row: usize,
    rows: usize,
    cols: usize,
    sep: u8,
    eol: &'static [u8],
    suffix: Span,
    slots: [Slot; COLUMNS],
    hash: Sha256,
}
impl State {
    fn step(&mut self, src: &[u8], out: &mut [u8], tab: &CrcTable) -> Option<u32> {
        match self.phase {
            Phase::Envelope => {
                let body = self.n - 4;
                let end = body.min(self.cursor + CRC_WINDOW);
                self.checksum = crc_update(src.get(self.cursor..end)?, self.checksum, tab);
                self.cursor = end;
                if end < body {
                    return Some(1);
                }
                yes(self.checksum == u32_at(src, body)? as u32)?;
                let mut table = [EMPTY; COLUMNS];
                let h = parse_columns(src, self.bytes, &mut table)?;
                self.rows = h.rows;
                self.cols = h.cols;
                self.sep = h.sep;
                self.eol = h.eol;
                self.start = packet_start(h.prefix)?;
                self.suffix = Span::save(src, h.suffix)?;
                out.get_mut(..h.prefix.len())?.copy_from_slice(h.prefix);
                self.cursor = h.prefix.len();
                for (slot, c) in self.slots.iter_mut().zip(&table[..self.cols]) {
                    *slot = Slot::save(src, *c)?
                }
                self.phase = Phase::Rows;
            }
            Phase::Rows => {
                let mut table = [EMPTY; COLUMNS];
                let live = &mut table[..self.cols];
                for (slot, c) in self.slots.iter().zip(live.iter_mut()) {
                    *c = slot.reopen(src)?
                }
                let mut w = Write {
                    v: out,
                    p: self.cursor,
                };
                self.row = restore_rows(
                    live,
                    &mut w,
                    self.row,
                    self.rows.min(self.row + ROW_WINDOW),
                    self.sep,
                    self.eol,
                    BYTE_WINDOW,
                )?;
                self.cursor = w.p;
                if self.row < self.rows {
                    for (slot, c) in self.slots.iter_mut().zip(live.iter()) {
                        *slot = Slot::save(src, *c)?
                    }
                } else {
                    yes(live.iter().all(|c| c.body.v.is_empty()))?;
                    w.add(self.suffix.get(src)?)?;
                    yes(w.p == self.bytes)?;
                    self.phase = Phase::Digest;
                    self.cursor = 0;
                    self.checksum = 0;
                }
            }
            Phase::Digest => {
                let end = self.bytes.min(self.cursor + BYTE_WINDOW);
                self.checksum = crc_update(out.get(self.cursor..end)?, self.checksum, tab);
                self.hash.update(out.get(self.cursor.max(self.start)..end)?);
                self.cursor = end;
                if end == self.bytes {
                    yes(self.checksum == self.expected_crc)?;
                    let digest = core::mem::take(&mut self.hash).finalize();
                    yes(digest[..] == out[self.start - 32..self.start])?;
                    return Some(DONE);
                }
            }
        }
        Some(1)
    }
}

static mut STATE: Option<State> = None;
static mut CRC: CrcTable = [[0; 256]; 16];
pub(super) fn reset() {
    unsafe { STATE = None }
}
#[no_mangle]
pub extern "C" fn verified_abi() -> u32 {
    ABI
}
#[no_mangle]
pub extern "C" fn start_verified(expected_crc: u32) -> u32 {
    unsafe {
        reset();
        let (n, bytes) = REQUEST;
        REQUEST = (0, 0);
        if n < 39 || n >= bytes || bytes > LIMIT || LIVE != n + bytes {
            return 0;
        }
        CRC = crc_table();
        STATE = Some(State {
            n,
            bytes,
            expected_crc,
            phase: Phase::Envelope,
            checksum: 0,
            start: 0,
            cursor: 0,
            row: 0,
            rows: 0,
            cols: 0,
            sep: 0,
            eol: b"",
            suffix: Span::default(),
            slots: [Slot::default(); COLUMNS],
            hash: Sha256::new(),
        });
    }
    ABI
}
#[no_mangle]
pub extern "C" fn step_verified() -> u32 {
    unsafe {
        // The private input and output are disjoint. No borrow survives
        // this call. prepare/clear permanently invalidates the checkpoint.
        let Some(s) = (&mut *ptr::addr_of_mut!(STATE)).as_mut() else {
            return 0;
        };
        if LIVE != s.n + s.bytes {
            reset();
            return 0;
        }
        let p = base() as *mut u8;
        let src = slice::from_raw_parts(p, s.n);
        let out = slice::from_raw_parts_mut(p.add(s.n), s.bytes);
        let status = s.step(src, out, &*ptr::addr_of!(CRC)).unwrap_or(0);
        if status != 1 {
            reset()
        }
        status
    }
}
