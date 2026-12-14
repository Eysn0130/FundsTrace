import os,sys,subprocess,pathlib,socket,time,json,http.client,hashlib
from pathlib import Path
d=Path(__file__).parent
sys.excepthook=lambda k,v,t:print('stopped',k.__name__,t.tb_lineno)
exe=Path(os.environ['FUNDS_TRACE_LLAMA_DIR'])/'funds-trace-llama-server.exe'
assert hashlib.sha256(exe.read_bytes()).hexdigest()=='b1819626d53ce1377b6a04903ffe8ee2f7f4327b1b01b46e2c262c23b28f80a9'
pkt=json.loads((d/'synthetic-packet.json').read_text(encoding='utf-8'))
manifest=json.loads((d.parent/'desktop/model-manifest.json').read_text())
q=next(x for x in manifest['files']if x['id']=='qwen35-4b')
model=Path(os.environ['RUNNER_TEMP'])/q['name']
with model.open('rb')as f: assert hashlib.file_digest(f,'sha256').hexdigest()==q['sha256']
with socket.socket()as s:
 s.bind(('127.0.0.1',0));port=s.getsockname()[1]
def ask(method,path,body=None):
 c=http.client.HTTPConnection('127.0.0.1',port,timeout=255)
 try:
  c.request(method,path,body,{'Content-Type':'application/json'})
  r=c.getresponse();return r.status,r.read(512000)
 finally:c.close()
p=subprocess.Popen([str(exe),'--model',str(model),'--alias','qwen35-4b','--port',str(port),'--threads',str(min(4,os.cpu_count() or 1)),*pkt['common']],cwd=exe.parent,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL)
try:
 start=time.monotonic()
 while time.monotonic()-start<120:
  assert p.poll()is None
  try:
   if ask('GET','/health')[0]==200:break
  except OSError:pass
  time.sleep(.25)
 else:raise TimeoutError()
 info=json.loads(ask('GET','/props')[1]);assert info['model_alias']=='qwen35-4b'and info['build_info'].startswith('b12548') and info['total_slots']==1
 print('threads',min(4,os.cpu_count()or 1))
 print('ready',round(time.monotonic()-start),flush=True)
 for penalty in [1.015,1.01,1,1.012,1.016,1.018,1.02,1.025,1.03,1.04,1.05,1.08,1.10,1.015]:
  a=time.monotonic();b={**pkt['body'],'repeat_penalty':penalty}
  status,answer=ask('POST',pkt['path'],json.dumps(b,ensure_ascii=False,separators=(',',':')).encode())
  assert status==200
  bits=[x['delta'].get('content','') for line in answer.splitlines()if line.startswith(b'data: {') for x in json.loads(line[5:])['choices']]
  assert all(t is None or isinstance(t,str) for t in bits)
  try:parsed=json.loads(''.join(t for t in bits if t is not None))
  except json.JSONDecodeError:parsed=None
  val=parsed.get('choice') if isinstance(parsed,dict) else None
  if val not in ('direction','NEW','NONE'):val='invalid'
  print('chunks',len(bits),bits.count(None),type(parsed).__name__,flush=True)
  print('synthetic',penalty,val,round(time.monotonic()-a,2),flush=True)
finally:
 if p.poll()is None:p.terminate()
 p.wait(timeout=30)
 print('retired',p.poll()is not None)
