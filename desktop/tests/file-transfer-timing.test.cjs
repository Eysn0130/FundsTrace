'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const src = readFileSync(join(__dirname, '../../static/file-transfer.js'), 'utf8');

test('packed raster has exact RGBA pixels, including quiet borders and both band boundaries',()=>{
  const ctx = vm.createContext({});
  const paint = vm.runInContext(src.slice(src.indexOf('  const palette ='), src.indexOf('  // Quantise')) +
    src.slice(src.indexOf('  function inkWords('),src.indexOf('  function draw(job')) +
    '\n({paintTiles,tileInk,coreInk})',ctx);
  const cells = Uint8Array.from({length:188*353},(_,i)=>i%8);
  for(let k=1;k<=5;k++){
    const pitch=188*k, bytes=pitch*353*k*4;
    const data=new Uint8ClampedArray(bytes+8).fill(71);
    const surface={data:data.subarray(4,4+bytes)};
    paint.paintTiles(surface,cells,k);
    const ref=Buffer.alloc(bytes);
    for(let y=0;y<353*k;y++){
      const source=Math.floor(y/k);
      const ink=source>=119&&source<234?paint.coreInk:paint.tileInk;
      for(let x=0;x<pitch;x++){
        const p=4*(y*pitch+x),rgb=ink[cells[source*188+Math.floor(x/k)]];
        ref[p]=rgb[0];ref[p+1]=rgb[1];ref[p+2]=rgb[2];ref[p+3]=255;
      }
    }
    assert.deepEqual(Buffer.from(surface.data),ref);
    assert(data.subarray(0,4).every(v=>v===71)&&data.subarray(-4).every(v=>v===71));
    assert.throws(()=>paint.paintTiles(surface,cells.subarray(1),k));
  }
  cells[cells.length-1]=8;
  assert.throws(()=>paint.paintTiles({data:new Uint8ClampedArray(188*353*4)},cells,1));
});
test('a delayed animation callback protects the displayed grid without skipping queued ordinals',()=>{
  let ended=100;
  const painted=[];
  const ctx=vm.createContext({
    live:()=>true,document:{hidden:false},performance:{now:()=>ended},schedule(){},fill(){},
    draw(job,image){painted.push(image.order);job.rendered=true;},fail(){assert.fail()}
  });
  const tick=vm.runInContext(src.slice(src.indexOf('  const opticalInterval='),src.indexOf('  function schedule(job)'))+'\ntick',ctx);
  const job={tiles:true,rendered:true,lastTick:83.33,cursor:0,deadline:100,total:8,
    queue:new Map([0,1,2,3].map(order=>[order,{order,fastGrid:true}]))};
  ended=191;tick(job,100);
  assert.equal(job.deadline,241);
  ended=200;tick(job,200);
  assert.deepEqual(painted,[0]);
  ended=250;tick(job,250);
  ended=265;tick(job,265);
  assert.deepEqual(painted,[0,1]);
  ended=300;tick(job,300);
  assert.deepEqual(painted,[0,1,2]);
});

test('173-cell square protects late paints, keeps the next ordinal and resumes its 3/3/3/2 cadence',()=>{
  let finished=0;
  const painted=[];
  const ctx=vm.createContext({
    live:()=>true,document:{hidden:false},performance:{now:()=>finished},schedule(){},fill(){},
    draw(job,image){painted.push(image.order);job.rendered=true;},fail(){assert.fail()}
  });
  const tick=vm.runInContext(src.slice(src.indexOf('  const opticalInterval='),src.indexOf('  function schedule(job)'))+'\ntick',ctx);
  const job={layout:1,tiles:false,rapid:true,rendered:true,lastTick:83.33,cursor:0,deadline:100,total:20,
    queue:new Map(Array.from({length:18},(_,order)=>[order,{order,side:173,fastGrid:true}]))};
  finished=191;tick(job,100);
  assert.equal(job.deadline,241);
  finished=200;tick(job,200);
  assert.deepEqual(painted,[0]);
  const delivered=[];
  for(let j=0;j<=22;j++) {
    const now=250+j*1000/60;
    const previous=painted.length;
    finished=now+2;
    tick(job,now);
    if(painted.length!==previous)delivered.push(j);
  }
  assert.deepEqual(delivered,[0,3,6,8,11,14,17,19,22]);
  assert.deepEqual(painted,Array.from({length:10},(_,i)=>i));
});
