// A single first-open stream owns this worker. Only display strings cross
// this boundary. Keep Canvas TextMetrics and their native allocations here.
'use strict';
const context = new OffscreenCanvas(1,1).getContext('2d');
self.onmessage = ({data:{texts,font,id}}) => {
  context.font = font;
  const sizes = new Float64Array(texts.length*2);
  for (let i=0;i<texts.length;i++) {
    let advance=0, ink=0;
    for (const line of texts[i].split('\n')) {
      const m=context.measureText(line);
      advance=Math.max(advance,m.width);
      ink=Math.max(ink,m.width,(m.actualBoundingBoxLeft||0)+(m.actualBoundingBoxRight||0));
    }
    sizes[i*2]=advance;
    sizes[i*2+1]=ink;
  }
  self.postMessage({id,sizes},[sizes.buffer]);
};
