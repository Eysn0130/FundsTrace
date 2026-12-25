// The upstream spreadsheet view draws text across a neighbour it takes for empty, and it takes every number for empty;
// it also cuts a number that is wider than its column. These two steps give it cells it draws as Excel does. The file,
// the formula bar and what is quoted to the conversation keep the real values.
const DIGIT=7, DRAWN_PADDING=3;
// The view keeps its padding while it scales everything else: zoomed out to 30 %, a number needs this much spare width. Below that its digits are
// 3 px high at most and cannot be read.
const ZOOM_ROOM=11;
const FALLBACK='"Helvetica Neue", Helvetica, Arial, "PingFang SC", "Hiragino Sans GB", "Heiti SC", "Microsoft YaHei", "WenQuanYi Micro Hei", sans-serif';
// The font string the view itself draws a cell with.
function fontOf(cell) {
  const family=String(cell.ff || 'Times New Roman').replace(/["']/g,'');
  return [Number(cell.it) ? 'italic' : 'normal','normal',Number(cell.bl) ? 'bold' : 'normal',
    (cell.fs ? Math.ceil(cell.fs) : 10)+'pt'].join(' ')+' '+(family.includes(' ') ? '"'+family+'"' : family)+','+FALLBACK;
}
// Width in Excel's own measure, where a digit of the default 11 pt font is 7 px. The column was sized by that measure;
// the font drawn here may be a wider substitute.
function excelWidth(text,cell) {
  let digits=0;
  for (const ch of text) digits+=/[.,:;'()\-/ ]/.test(ch) ? 0.5 : ch.charCodeAt(0)>0x2e7f ? 2 : 1;
  return digits*DIGIT*(cell.fs || 11)/11;
}
// Rounds the decimal text itself; a binary number would turn 1.005 into 1.00.
function rounded(text,places) {
  const [,sign,whole,decimals]=/^(-?)(\d+)\.(\d+)$/.exec(text);
  const digits=String(BigInt(whole+decimals.slice(0,places))+(decimals[places]>='5' ? 1n : 0n)).padStart(places+1,'0');
  return /[1-9]/.test(digits) ? sign+digits.slice(0,-places)+'.'+digits.slice(-places) : '';
}
function numberCell(cell) {
  return typeof cell?.v==='number' && cell.ct?.t!=='inlineStr' && !(cell.mc && cell.mc.rs===undefined);
}

// Part of an amount, date, account or serial number reads like another one, and CSV files hold them only as text. There
// is no telling them all apart by form, so every short text with a number in it counts; a wider column loses nothing.
const NUMERAL=/\d|[零〇壹贰貳叁參肆伍陆陸柒捌玖拾佰仟]|[一二三四五六七八九十][年月日]/;
function numberText(raw) {
  if (typeof raw!=='string' || raw.length>1000) return false;
  // Exports pad with tabs and spaces, and some write full-width digits.
  const text=raw.normalize('NFKC').trim();
  if (text.length>80 || !NUMERAL.test(text)) return false;
  return text.length<=40 || /^[!-~]+$/.test(text) || !wordy(text);
}
function wordy(text) {
  return (text.match(/\p{L}/gu)?.length || 0)>(text.match(/\p{Nd}/gu)?.length || 0);
}

// A shortened text carries its full one behind it in Unicode tag characters, which have no glyph and no width. The view
// hands on what it draws, to a copied table or to a spoken selection, without saying which cell it came from.
const TAGS=0xe0000, CARRIED=/(?<![\u{e0021}-\u{e007e}])[\u{e0021}-\u{e007e}]+$/u;
const carry=(shown,full)=>shown+[...encodeURIComponent(full)].map(ch=>String.fromCodePoint(TAGS+ch.charCodeAt(0))).join('');
// What a cell says, whatever its column has room for.
export function fullText(shown) {
  const carried=typeof shown==='string' && CARRIED.exec(shown)?.[0];
  return carried ? decodeURIComponent([...carried].map(ch=>String.fromCharCode(ch.codePointAt(0)-TAGS)).join('')) : shown;
}

export function settleSheets(sheets,measure) {
  // Only the text added below may count as carried, never one that came with the file.
  for (const {celldata} of sheets) for (const {v} of celldata || []) {
    for (const key of ['m','v']) if (typeof v?.[key]==='string') v[key]=v[key].replace(CARRIED,'');
  }
  for (const sheet of sheets) {
    const config=sheet.config ||= {}, hidden=config.colhidden || {};
    const lengthOf=c=>hidden[c]!=null ? 0 : (config.columnlen?.[c] || sheet.defaultColWidth || 73)+1;
    const span=({c,v})=>{
      if (!v.mc) return {width:lengthOf(c),columns:lengthOf(c) ? 1 : 0};
      const columns=Array.from({length:v.mc?.cs || 1},(_,i)=>lengthOf(c+i)).filter(Boolean);
      return {width:columns.reduce((n,length)=>n+length,0),columns:columns.length};
    };
    const room=item=>{
      const {width,columns}=span(item);
      // Zoomed out, the view rounds each column of a merge by itself.
      return width-1-DRAWN_PADDING-ZOOM_ROOM-2*Math.max(0,columns-1);
    };
    const numbers=[], texts=[];
    // The view turns text upwards only; every other angle is drawn level.
    const checked=item=>item.v.m && span(item).columns>0 && !(item.v.rt>0) && !Number(item.v.tr);
    for (const item of sheet.celldata || []) {
      const {v}=item;
      if (!v) continue;
      if (numberCell(v)) {
        if (checked(item)) numbers.push(item);
      } else if (numberText(v.m) && checked(item)) texts.push(item);
      else if (typeof v.v==='boolean') v.v=String(v.v);
      // A formula without a stored result, or with an empty one, still fills its cell.
      else if (v.f!==undefined && (v.v===undefined || v.v==='')) v.v=' ';
    }
    const widen=(c,lack)=>{
      while (hidden[c]!=null) c++;
      (config.columnlen ||= {})[c]=lengthOf(c)-1+Math.ceil(lack);
    };
    const filled=new Set();
    if (texts.length) for (const {r,c,v} of sheet.celldata) if (v && (v.mc || (v.v!==undefined && v.v!=='') || v.f!==undefined)) filled.add(r+'_'+c);
    // Such a text is never cut and never ###: its column takes the missing width, and it stays on one line. A heading
    // with a date in it runs on over the empty cells beside it, as in Excel, and leaves its column alone.
    for (const item of texts) {
      const {r,c,v}=item, runs=v.ct?.t==='inlineStr' && v.ct.s, left=Number(v.ht)===1;
      const lack=(runs ? runs.reduce((n,run)=>n+measure(run.v,fontOf(run)),0) : measure(left ? v.m.trimEnd() : v.m,fontOf(v)))-room(item);
      if (lack>0 && left && !runs && !v.mc && wordy(v.m)) {
        let free=0;
        for (let next=c+1;free<lack && next<c+60 && !filled.has(r+'_'+next);next++) free+=Math.max(0,lengthOf(next)-2);
        if (free>=lack) {v.tb='1';continue;}
      }
      if (lack>0) widen(c,lack);
      if (v.tb==='2') v.tb='0';
    }
    // A number that fits its column, here or by Excel's measure, keeps showing: the column takes the missing pixels.
    // Every number is held against the same width, or a long column would grow with each row.
    const drawn=numbers.map(item=>span(item).width-1);
    numbers.forEach((item,i)=>{
      const {c,v}=item, width=measure(v.m,fontOf(v)), lack=width-room(item), column=drawn[i];
      if (lack>0 && (excelWidth(v.m,v)<=column || width<=column-DRAWN_PADDING)) widen(c,lack);
    });
    const widths=numbers.map(room);
    for (const [i,item] of numbers.entries()) {
      const {v}=item, font=fontOf(v), space=widths[i];
      if (measure(v.m,font)<=space) continue;
      const full=v.m;
      let shown='';
      // Like Excel, a General number gives up decimals before it gives up showing, but never its cents, nor all that it says.
      if (v.ct?.fa==='General' && /^-?\d+\.\d+$/.test(full)) {
        for (let n=full.split('.')[1].length-1;n>=2;n--) {
          const shorter=rounded(full,n);
          const width=measure(shorter,font);
          if (shorter && width<=space+ZOOM_ROOM) {
            if (width>room(item)) widen(item.c,width-room(item));
            shown=shorter;break;
          }
        }
      }
      v.m=carry(shown || '#'.repeat(Math.max(1,Math.floor((space+ZOOM_ROOM)/measure('#',font)))),full);
    }
    for (const {v} of sheet.celldata || []) {
      if (!v || typeof v.v!=='number') continue;
      v.v=String(v.v);
      v.tb='0';
    }
  }
}
export function textMeasure() {
  const canvas=document.createElement('canvas').getContext('2d'), fonts=new Map();
  return (text,font)=>{
    let widths=fonts.get(font);
    if (!widths) fonts.set(font,widths=new Map());
    let width=0;
    for (const ch of text) {
      let w=widths.get(ch);
      if (w===undefined) {canvas.font=font;widths.set(ch,w=canvas.measureText(ch).width);}
      width+=w;
    }
    return width;
  };
}

const STYLES_LIMIT=32*1024*1024;
function crc32(bytes) {
  let crc=-1;
  for (const byte of bytes) {
    crc^=byte;
    for (let i=0;i<8;i++) crc=crc>>>1 ^ (crc & 1 ? 0xedb88320 : 0);
  }
  return ~crc>>>0;
}
// The view reads the alignment "general" as "left" and only a missing one by the kind of value. Returns the workbook
// with that word left out of its styles, for the view alone; the same bytes when there is nothing to change.
export async function withoutGeneralAlignment(bytes) {
  const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
  let end=bytes.length-22;
  while (end>=0 && end>bytes.length-65558 && view.getUint32(end,true)!==0x06054b50) end--;
  if (end<0 || view.getUint32(end,true)!==0x06054b50) return bytes;
  const count=view.getUint16(end+10,true), start=view.getUint32(end+16,true);
  if (start+view.getUint32(end+12,true)!==end) return bytes;
  const names=new TextDecoder();
  let at=start, found=-1, foundEnd=0;
  for (let i=0;i<count;i++) {
    if (at+46>end || view.getUint32(at,true)!==0x02014b50) return bytes;
    const name=view.getUint16(at+28,true);
    const next=at+46+name+view.getUint16(at+30,true)+view.getUint16(at+32,true);
    if (names.decode(bytes.subarray(at+46,at+46+name)).toLowerCase()==='xl/styles.xml') {found=at;foundEnd=next;}
    at=next;
  }
  if (found<0) return bytes;
  const method=view.getUint16(found+10,true), size=view.getUint32(found+20,true), local=view.getUint32(found+42,true);
  if (local+30>start || (method!==0 && method!==8)) return bytes;
  const from=local+30+view.getUint16(local+26,true)+view.getUint16(local+28,true);
  let data=bytes.subarray(from,from+size);
  if (method===8) {
    const chunks=[];
    let length=0;
    for (let reader=new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader(),part;!(part=await reader.read()).done;) {
      if ((length+=part.value.length)>STYLES_LIMIT) {await reader.cancel();return bytes;}
      chunks.push(part.value);
    }
    data=new Uint8Array(await new Blob(chunks).arrayBuffer());
  }
  const xml=new TextDecoder('utf-8',{fatal:true}).decode(data);
  // An alignment left without any attribute would count as none, and its text would no longer run into empty cells.
  const changed=xml.replace(/(alignment)\s+horizontal\s*=\s*(["'])general\2(\s*\/?>)/g,'$1 vertical="bottom"$3')
    .replace(/\shorizontal\s*=\s*(["'])general\1/g,'');
  if (changed===xml) return bytes;
  const styles=new TextEncoder().encode(changed), name=bytes.subarray(found+46,found+46+view.getUint16(found+28,true));
  // The new styles follow the old parts; the directory then names them in place of the old ones.
  const header=new Uint8Array(30+name.length), h=new DataView(header.buffer);
  h.setUint32(0,0x04034b50,true);h.setUint16(4,20,true);h.setUint16(6,view.getUint16(found+8,true)&0x800,true);
  h.setUint32(14,crc32(styles),true);h.setUint32(18,styles.length,true);h.setUint32(22,styles.length,true);
  h.setUint16(26,name.length,true);header.set(name,30);
  const entry=new Uint8Array(46+name.length), e=new DataView(entry.buffer);
  entry.set(bytes.subarray(found,found+46+name.length));
  e.setUint16(8,view.getUint16(found+8,true)&0x800,true);e.setUint16(10,0,true);
  e.setUint32(16,crc32(styles),true);e.setUint32(20,styles.length,true);e.setUint32(24,styles.length,true);
  e.setUint16(30,0,true);e.setUint16(32,0,true);e.setUint32(42,start,true);
  const tail=bytes.slice(end,end+22), t=new DataView(tail.buffer), directory=start+header.length+styles.length;
  const parts=[bytes.subarray(0,start),header,styles,bytes.subarray(start,found),entry,bytes.subarray(foundEnd,end)];
  t.setUint32(12,parts[3].length+entry.length+parts[5].length,true);t.setUint32(16,directory,true);t.setUint16(20,0,true);
  parts.push(tail);
  const result=new Uint8Array(parts.reduce((n,part)=>n+part.length,0));
  let offset=0;
  for (const part of parts) {result.set(part,offset);offset+=part.length;}
  return result;
}
