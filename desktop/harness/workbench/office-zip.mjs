// The zip container of Word, Excel and PowerPoint files, written and read back with Node alone.
import { crc32, deflateRawSync, inflateRawSync } from 'node:zlib';

const LIMIT = 120 * 1024 * 1024;

/** parts: Map or entries of [name, string | Buffer]. */
export function zip(parts) {
  const files = [], central = [];
  let offset = 0;
  for (const [name, content] of parts) {
    const data = Buffer.from(content), packed = deflateRawSync(data), label = Buffer.from(name);
    const common = Buffer.alloc(26);
    // Version 2.0, UTF-8 names, deflate, 1980-01-01: the same content always gives the same bytes.
    common.writeUInt16LE(20, 0); common.writeUInt16LE(0x800, 2); common.writeUInt16LE(8, 4); common.writeUInt16LE(0, 6); common.writeUInt16LE(33, 8);
    common.writeUInt32LE(crc32(data), 10); common.writeUInt32LE(packed.length, 14); common.writeUInt32LE(data.length, 18); common.writeUInt16LE(label.length, 22);
    files.push(Buffer.from('PK\x03\x04'), common, label, packed);
    const rest = Buffer.alloc(14);
    rest.writeUInt32LE(offset, 10);
    central.push(Buffer.from('PK\x01\x02\x14\x00', 'latin1'), common, rest, label);
    offset += 30 + label.length + packed.length;
  }
  const list = Buffer.concat(central), end = Buffer.alloc(22), count = central.length / 4;
  end.write('PK\x05\x06', 'latin1');
  end.writeUInt16LE(count, 8); end.writeUInt16LE(count, 10); end.writeUInt32LE(list.length, 12); end.writeUInt32LE(offset, 16);
  return Buffer.concat([...files, list, end]);
}

// Sound as far as anyone here can tell, only not of a kind or size that is read.
const unread = () => Object.assign(Error('zip not read'), {unread:true});

/** Map of name to Buffer. Throws on anything that is not a whole, plain zip; `unread` on one that may well be. */
export function unzip(bytes, limit = LIMIT) {
  bytes = Buffer.from(bytes.buffer ?? bytes, bytes.byteOffset ?? 0, bytes.byteLength);
  const end = bytes.lastIndexOf('PK\x05\x06', undefined, 'latin1');
  if (end < 0) throw Error('not a zip');
  const parts = new Map(), count = bytes.readUInt16LE(end + 10);
  let at = bytes.readUInt32LE(end + 16), total = 0;
  if (count === 0xffff || at === 0xffffffff) throw unread();
  for (let left = count; left > 0; left--) {
    if (bytes.readUInt32LE(at) !== 0x02014b50) throw Error('damaged zip');
    const method = bytes.readUInt16LE(at + 10), crc = bytes.readUInt32LE(at + 16), packed = bytes.readUInt32LE(at + 20), size = bytes.readUInt32LE(at + 24);
    const names = bytes.readUInt16LE(at + 28), local = bytes.readUInt32LE(at + 42);
    const name = bytes.toString('utf8', at + 46, at + 46 + names);
    total += size;
    if (total > limit || parts.size > 10_000 || bytes.readUInt16LE(at + 8) & 1 || ![0, 8].includes(method)) throw unread();
    const start = local + 30 + bytes.readUInt16LE(local + 26) + bytes.readUInt16LE(local + 28), raw = bytes.subarray(start, start + packed);
    const data = method === 8 ? inflateRawSync(raw, {maxOutputLength: Math.max(size, 1)}) : raw;
    if (data.length !== size || crc32(data) !== crc) throw Error('damaged zip');
    if (!name.endsWith('/')) parts.set(name, data);
    at += 46 + names + bytes.readUInt16LE(at + 30) + bytes.readUInt16LE(at + 32);
  }
  return parts;
}
