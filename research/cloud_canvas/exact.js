'use strict';
// A DuckDB BIGINT may travel as an unquoted JSON integer. Retain the
// original decimal token on reads before the browser rounds it to a double.
// Quoted IDs, currency strings and the ordinary numeric ID path stay intact.
(()=>{
  const mayContainWideInteger=/[,:[]\s*-?\d{16,}(?=\s*[,\]}])/;
  const info=window.canvasExact={integers:0,streams:0};
  function parse(text) {
    if (!mayContainWideInteger.test(text)) return JSON.parse(text);
    return JSON.parse(text,(key,value,context)=>{
      if (typeof value!=='number' || !Number.isInteger(value) || Number.isSafeInteger(value)) return value;
      const literal=context?.source;
      if (!literal || !/^-?\d+$/.test(literal)) throw Error('流水编号精度不足，无法加载');
      info.integers++;
      return literal;
    });
  }
  const original=window.fetch;
  window.fetch=async function(input,options) {
    const response=await original.apply(this,arguments);
    if (!response.ok || !response.headers.get('Content-Type')?.includes('application/json')) return response;
    const url=new URL(input instanceof Request?input.url:input,location.href);
    if (url.origin!==location.origin ||
        !/^\/api\/(?:graph$|flows(?:\/by-ids)?$|context(?:\/|$)|track\/state$)/.test(url.pathname)) return response;
    Object.defineProperty(response,'json',{configurable:true,value:async()=>parse(await response.text())});
    return response;
  };
  function install() {
    const read=window.readGraphStream;
    window.readGraphStream=function(stream,current) {
      info.streams++;
      let rest='';
      const records=new TransformStream({
        transform(chunk,sink) {
          const joined=rest+chunk;
          let from=0, end;
          while ((end=joined.indexOf('\n',from))>=0) {
            const line=joined.slice(from,end);
            sink.enqueue(mayContainWideInteger.test(line)?JSON.stringify(parse(line))+'\n':line+'\n');
            from=end+1;
          }
          rest=joined.slice(from);
        },
        flush(sink) {if (rest) sink.enqueue(rest);} // original parser rejects a truncated record
      });
      return read.call(this,stream.pipeThrough(new TextDecoderStream('utf-8',{fatal:true}))
        .pipeThrough(records).pipeThrough(new TextEncoderStream()),current);
    };
  }
  if (window.readGraphStream) install();
  else window.addEventListener('DOMContentLoaded',install,{once:true});
})();
