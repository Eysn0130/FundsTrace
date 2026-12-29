"""Isolated Linux CPU adapter. One child process and one private socket at a time."""
import ctypes
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tarfile
import time

import stage

FIRST = ('d1-2b', 'd3-nano')
QWEN = 'qwen35-9b'
EMBED = 'qwen3-embedding-06b'
CLOCK = time.monotonic_ns


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def unique(pairs):
    d = dict(pairs)
    check(len(d) == len(pairs), 'duplicate keys')
    return d


def decode(s):
    def invalid(_):
        raise ValueError('nonfinite JSON')
    return json.loads(s, object_pairs_hook=unique, parse_constant=invalid)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def verify_server(root,build='b12548'):
    file,size,digest,_=stage.RELEASES[build]
    archive = root / file
    stage.verify(archive, size, digest)
    folder = root / build
    check(not folder.is_symlink(), 'server directory')
    names = set()
    with tarfile.open(archive) as tf:
        for member in tf:
            if member.isdir():
                continue
            path = folder / Path(member.name).name
            names.add(path.name)
            if member.issym():
                check(path.is_symlink() and os.readlink(path) == member.linkname
                      and path.resolve().parent == folder, 'library link')
            else:
                check(member.isfile() and not path.is_symlink()
                      and path.read_bytes() == tf.extractfile(member).read(), 'server integrity')
    check(names == {p.name for p in folder.iterdir()}, 'extra server files')
    return folder / 'llama-server'


def owner(pid, port):
    inodes=set()
    for f in Path(f'/proc/{pid}/fd').iterdir():
        try:
            inodes.add(os.readlink(f))
        except FileNotFoundError:
            continue
    listeners = [row.split() for row in Path(f'/proc/{pid}/net/tcp').read_text().splitlines()[1:]
                 if row.split()[1].endswith(f':{port:04X}') and row.split()[3] == '0A']
    check(len(listeners) == 1 and listeners[0][1].startswith('0100007F:')
          and 'socket:['+listeners[0][9]+']' in inodes, 'unowned endpoint')


def death_signal(parent=None):
    if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0):
        os._exit(71)
    if os.getppid()==1 or (parent is not None and os.getppid()!=parent):
        os._exit(72)


def usage(pid):
    status = Path(f'/proc/{pid}/status').read_text().splitlines()
    return int(next(s.split()[1] for s in status if s.startswith('VmHWM:')))


def validate(role, body):
    obj = decode(body)
    check(isinstance(obj, dict), 'object required')
    if role in FIRST:
        check(set(obj) == {'state','questions'} and isinstance(obj['state'],str)
              and set(obj['questions']) == {'choice'} and len(body.encode()) <= 131072, 'packet')
        q = obj['questions']['choice']
        check(set(q) == {'type','instructions','criteria'} and q['type']=='choice'
              and isinstance(q['instructions'],str) and isinstance(q['criteria'],dict)
              and len(q['criteria']) >= 2 and all(isinstance(x,str) for x in q['criteria'].values()), 'choice')
        return '/v1/systemone'
    check(obj.get('model') == role, 'alias')
    if role == EMBED:
        check(set(obj)=={'input','model'} and isinstance(obj['input'],list) and 0<len(obj['input'])<=2048
              and all(isinstance(x,str) and x for x in obj['input']), 'embedding')
        return '/v1/embeddings'
    check(role == QWEN and obj.get('stream') is True and obj.get('messages')
          and all(isinstance(m.get('content'), (str,type(None))) for m in obj['messages'])
          and obj.keys() <= {'model','messages','stream','stream_options','store','temperature',
                             'seed','cache_prompt','chat_template_kwargs','max_tokens','tools',
                             'parallel_tool_calls','json_schema','tool_choice'}
          and obj.get('parallel_tool_calls',False) is False and obj.get('store') is False
          and obj.get('stream_options')=={'include_usage':True}
          and type(obj.get('max_tokens')) is int and 0<obj['max_tokens']<=7680
          and obj.get('chat_template_kwargs')=={'enable_thinking':False}
          and obj.get('temperature')==0 and obj.get('seed')==20261122
          and type(obj.get('cache_prompt')) is bool, 'chat contract')
    return '/v1/chat/completions'


def choice(role, body, response):
    obj = decode(response)
    options = decode(body)['questions']['choice']['criteria']
    check(set(obj)=={'model','usage','answers'} and obj['model']==role
          and set(obj['answers'])=={'choice'}, 'role or shape')
    u = obj['usage']
    check(set(u)=={'input_tokens','output_tokens'} and type(u['input_tokens']) is int
          and 0 < u['input_tokens'] <= 8192 and type(u['output_tokens']) is int
          and u['output_tokens']==0, 'judge usage')
    a = obj['answers']['choice']
    check(set(a)=={'type','choice','probabilities','confidence'} and a['type']=='choice', 'answer shape')
    p = a['probabilities']
    check(set(p)==set(options) and all(type(x) in (float,int) and 0<=x<=1
          for x in [*p.values(),a['confidence']]) and abs(sum(p.values())-1)<1e-6, 'probabilities')
    best = max(options,key=p.get)
    n = len(p)
    conf = (p[best] if role==FIRST[0] else
            1+sum(x*math.log(x) for x in p.values() if x)/math.log(n))
    check(role in FIRST and a['choice']==best and abs(a['confidence']-conf)<1e-6, 'confidence contract')
    return a


class Provisional:
    """Group original SSE bytes at text boundaries; hold terminal and usage until validation."""
    def __init__(self,emit):
        self.emit=emit
        self.frame=bytearray()
        self.sent=0
        self.ident=None
        self.pending=None
        self.sealed=False

    def feed(self,line):
        if self.sealed:
            return
        self.frame.extend(line)
        if line in (b'\n',b'\r\n'):
            if self.pending:
                self.emit(self.pending,self.frame.decode())
                self.pending=None
                self.sent+=len(self.frame)
                self.frame.clear()
            return
        if line.rstrip(b'\r\n')==b':':
            return
        check(line.startswith(b'data:') and self.pending is None,'invalid text frame')
        data=line[5:].strip()
        if data==b'[DONE]':
            self.sealed=True
            return
        event=decode(data)
        check(event.get('model')==QWEN and type(event.get('id')) is str and event['id']
              and self.ident in (None,event['id']),'foreign stream')
        self.ident=event['id']
        parts=event.get('choices')
        if parts==[] and event.get('usage'):
            self.sealed=True
            return
        check(isinstance(parts,list) and len(parts)==1 and parts[0].get('index')==0,'stream multiplicity')
        piece=parts[0]
        delta=piece['delta']
        if piece.get('finish_reason') is not None:
            self.sealed=True
            return
        check(not event.get('usage') and delta.keys()<={'role','content'}
              and delta.get('role','assistant')=='assistant','non-text authority')
        text=delta.get('content')
        check(text is None or type(text) is str,'non-text fragment')
        self.pending=text or None


class Server:
    def __init__(self, root, role, threads=4, *, experiment=None):
        start = CLOCK()
        check(socket.if_nameindex()==[(1,'lo')],'private network required')
        root = Path(root).resolve()
        self.role = role
        rec = next(i for i in stage.manifest() if i['id']==role)
        weight = root/(role+'.gguf')
        stage.verify(weight, rec['bytes'], rec['sha256'])
        build,slots,extra=('b12548',1,[]) if experiment is None else experiment.launch(role)
        exe = verify_server(root,build)
        check(threads in (1,2,3,4), 'threads')
        self.key = secrets.token_hex(32)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            self.port = sock.getsockname()[1]
        ctx = 32768 if role==QWEN else 8192
        args = ['--threads-batch',str(threads),'--threads','4'] if role==QWEN else ['--threads',str(threads)]
        args += ('--host 127.0.0.1 --offline --no-webui --no-slots --parallel 1 '
                 '--no-cache-prompt --cache-ram 0 --ctx-checkpoints 32 --fit off '
                 f'--ctx-size {ctx} --gpu-layers 0 --device none --log-disable').split()
        if role in FIRST:
            args += '--batch-size 8192 --ubatch-size 8192'.split()
        if role==EMBED:
            args += '--embedding --pooling last --batch-size 2048 --ubatch-size 2048'.split()
        args += extra
        if slots!=1:
            args[args.index('--parallel')+1]=str(slots)
            args[args.index('--ctx-size')+1]=str(ctx*slots)
        launch = CLOCK()
        self.proc = subprocess.Popen([exe,'--model',weight,'--alias',role,'--port',str(self.port),*args],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,cwd=exe.parent,
            env={'LLAMA_API_KEY':self.key,'LD_LIBRARY_PATH':str(exe.parent)}, preexec_fn=lambda parent=os.getpid():death_signal(parent))
        pid = self.proc.pid
        try:
            while CLOCK()-launch < 120_000_000_000:
                check(self.proc.poll() is None, 'worker exited')
                try:
                    with socket.create_connection(('127.0.0.1',self.port),timeout=.3):
                        pass
                    owner(pid,self.port)
                    status, raw, _ = self.http('/health',None,2)
                    if status==200:
                        break
                except (OSError,http.client.HTTPException):
                    pass
                time.sleep(.04)
            else:
                raise TimeoutError('health')
            status, raw, _ = self.http('/props',None,2)
            props = decode(raw)
            check(status==200 and stage.RELEASES[build][3][:9] in props['build_info']
                  and build[1:] in props['build_info']
                  and props['model_alias']==role and props['total_slots']==slots
                  and props['default_generation_settings']['n_ctx']==ctx,
                  'wrong server properties '+str([props.get('build_info'),props.get('total_slots'),
                                                   props.get('default_generation_settings',{}).get('n_ctx')]))
            if experiment is None:
                check(props['build_info']=='b12548-f8caa5ea3','unqualified build')
            self.info = dict(pid=pid,birth=Path(f'/proc/{pid}/stat').read_text().split()[21],
                role=role,weight=rec['sha256'],server=sha(exe.read_bytes()),archive=stage.RELEASES[build][2],slots=slots,
                build=props['build_info'],params=sha(encode(args).encode()),threads=threads,context=ctx,
                verify_ms=(launch-start)/1e6,load_ms=(CLOCK()-launch)/1e6,peak_kib=usage(pid))
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def http(self,path,body,timeout,emit=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port,timeout=timeout)
        try:
            conn.connect()
            check(self.proc.poll() is None, 'dead worker')
            owner(self.proc.pid,self.port)
            conn.request('POST' if body is not None else 'GET',path,body=body,
                         headers={'Authorization':'Bearer '+self.key,'Content-Type':'application/json'})
            res = conn.getresponse()
            first = {}
            limit = 131072 if path=='/v1/systemone' else 16<<20
            if path=='/v1/chat/completions' and res.status==200:
                buf = bytearray()
                provisional=Provisional(emit) if emit is not None else None
                while True:
                    line = res.readline(limit+1)
                    if not line:
                        break
                    buf.extend(line)
                    check(len(buf)<=limit,'stream too large')
                    if line.startswith(b'data:') and line[5:].strip()!=b'[DONE]':
                        for part in decode(line[5:]).get('choices',[]):
                            delta=part.get('delta',{})
                            for k in ('content','tool_calls'):
                                if delta.get(k):
                                    first.setdefault(k,CLOCK())
                    if provisional:
                        provisional.feed(line)
                raw=bytes(buf)
            else:
                expected=res.length
                raw=res.read(limit+1)
                check(len(raw)<=limit and (expected is None or expected==len(raw)), 'invalid length')
            return res.status,raw,first
        finally:
            conn.close()

    def preflight(self,x,review,timeout):
        window=16384 if review else 32768
        predict=x['max_tokens']
        texts=[]
        for m in x['messages']:
            if m.get('content'):
                texts.append(m['content'])
            for call in m.get('tool_calls',[]):
                texts.append(call['function']['name']+call['function']['arguments'])
        if 'tools' in x:
            texts.append(encode([tool['function'] for tool in x['tools']]))
        estimate=sum((len(t.encode('utf-16-le'))+6)//7 for t in texts)
        check(estimate<=window-predict-4096,'client budget')
        def post(path,data):
            status,raw,_=self.http(path,encode(data).encode(),min(timeout,10))
            check(status==200,'preflight '+path+' '+str(status))
            return decode(raw)
        def count(t,special):
            values=post('/tokenize',dict(content=t,add_special=special,parse_special=special))['tokens']
            check(isinstance(values,list) and values and all(type(i) is int for i in values),'tokenizer')
            return len(values)
        n=count('\n'.join(texts),False)
        check(n+predict+512<=window,'template budget')
        prompt=post('/apply-template',x)['prompt']
        check(isinstance(prompt,str) and prompt,'template')
        length=count(prompt,True)
        check(length+predict<=window,'rendered context')
        return dict(window=window,estimate=estimate,material=n,rendered=length,
                    prompt_sha256=sha(prompt.encode()),reserved=predict)

    def embedding_budget(self,items,timeout):
        # Match b12548 handle_embeddings_impl. Refuse the entire batch before
        # submission if any entry or the aggregate exceeds this worker profile.
        start=CLOCK()
        counts=[]
        for item in items:
            remaining=timeout-(CLOCK()-start)/1e9
            check(remaining>0,'preflight deadline')
            payload=encode(dict(content=item,add_special=True,parse_special=True))
            status,response,_=self.http('/tokenize',payload.encode(),min(10,remaining))
            check(status==200,'embedding tokenizer')
            tokens=decode(response)['tokens']
            check(isinstance(tokens,list) and 0<len(tokens)<=2048,'embedding budget')
            counts.append(len(tokens))
        check(sum(counts)<=2048,'embedding budget')
        return counts

    def ask(self,body,timeout=180,review=False,deltas=False):
        path=validate(self.role,body)
        wire=body.encode()
        extra={}
        before=CLOCK()
        if self.role==QWEN:
            extra['budget']=self.preflight(decode(body),review,timeout)
        if self.role==EMBED:
            extra['input_counts']=self.embedding_budget(decode(body)['input'],timeout)
        start=CLOCK()
        timeout-=(start-before)/1e9
        check(timeout>0,'preflight deadline')
        emit=None
        if deltas:
            check(self.role==QWEN and not review and 'tools' not in decode(body)
                  and 'json_schema' not in decode(body),'stream authority')
            request=sha(wire)
            def emit(text,fragment):
                print(encode(dict(request=request,pid=self.proc.pid,delta=text,wire_fragment=fragment)),flush=True)
        status,raw,first=self.http(path,wire,timeout,emit)
        end=CLOCK()
        check(status==200, f'HTTP {status}')
        if self.role in FIRST:
            choice(self.role,body,raw)
        if self.role==EMBED:
            obj=decode(raw)
            counts=extra['input_counts']
            check(obj['model']==EMBED and len(obj['data'])==len(counts),'embedding result')
            check(obj['usage']['prompt_tokens']==sum(counts)==obj['usage']['total_tokens'],'embedding drift')
            for index,row in enumerate(obj['data']):
                check(type(row.get('index')) is int and row['index']==index and
                      len(row['embedding'])==1024 and all(type(z) in (int,float) and math.isfinite(z)
                      for z in row['embedding']), 'embedding shape')
            extra['preflight_ms']=(start-before)/1e6
        if self.role==QWEN:
            from harness import terminal
            answer,call,u=terminal(raw.decode())
            check(type(u['prompt_tokens']) is int and u['prompt_tokens']==extra['budget']['rendered'],
                  'rendered prompt usage')
            check(type(u['completion_tokens']) is int and 0<u['completion_tokens']<=extra['budget']['reserved']
                  and u['total_tokens']==u['prompt_tokens']+u['completion_tokens'],'completion usage')
            check(decode(body)['cache_prompt'] or
                  u.get('prompt_tokens_details',{}).get('cached_tokens',0)==0,'unauthorized prefix')
            extra['answer']=answer
            extra['usage']=u
            extra['preflight_ms']=(start-before)/1e6
            for line in raw.splitlines():
                if line.startswith(b'data:') and line[5:].strip()!=b'[DONE]':
                    part=decode(line[5:])
                    if 'timings' in part:
                        extra['timings']=part['timings']
        check(end-start<=timeout*1e9,'deadline')
        return dict(start_ns=start,end_ns=end,ms=(end-start)/1e6,bytes=len(wire),request=sha(wire),
                    response=sha(raw),raw=raw.decode(),first_ms={k:(v-start)/1e6 for k,v in first.items()},
                    peak_kib=usage(self.proc.pid),pid=self.proc.pid,**extra)


if __name__=='__main__':
    death_signal()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    server=Server(sys.argv[1],sys.argv[2],int(sys.argv[3]))
    try:
        print(encode(server.info),flush=True)
        for line in sys.stdin:
            cmd=decode(line)
            try:
                result=server.ask(cmd['body'],cmd['timeout'],cmd['review'],cmd.get('deltas',False))
            except (ValueError,KeyError,IndexError,TypeError,TimeoutError) as e:
                reason=str(e)
                if isinstance(e,TimeoutError) or 'deadline' in reason:
                    failure='timeout'
                elif reason in ('embedding budget','template budget','rendered context','client budget'):
                    failure='over_budget'
                else:
                    failure='contract_refused'
                print(encode(dict(request=sha(cmd['body'].encode()),pid=server.proc.pid,
                                  failure=failure)),flush=True)
                break
            print(encode(result),flush=True)
    finally:
        server.close()
