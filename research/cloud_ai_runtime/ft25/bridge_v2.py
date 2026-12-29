"""Private host control for the v2 opt-in experiments. No alternate provider or tool implementation."""
from contextlib import ExitStack,contextmanager
from hashlib import file_digest
import json
import os
from pathlib import Path
import select
import subprocess
import threading
from time import monotonic,monotonic_ns

from clock_v1 import digest,inspect_identity,replace


def require(test,code):
    if not test:
        raise RuntimeError(code)


def encode(item):
    return json.dumps(item,ensure_ascii=False,allow_nan=False,separators=(',',':'))


class Pipe:
    """The immutable parent creates both private pipes, never a listening service."""
    def __init__(self,mode,exe=Path('/lab/ft25-runtime')):
        require(mode in ('reference','pinned') and exe.is_absolute() and not exe.is_symlink(),'mode')
        self.mode=mode
        self.seq=0
        self.lock=threading.Lock()
        with exe.open('rb') as f:
            self.sha=file_digest(f,'sha256').hexdigest()
        self.child=subprocess.Popen([exe,mode],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                  stderr=subprocess.DEVNULL,cwd='/tmp',env={},bufsize=0,close_fds=True,start_new_session=True)
        os.set_blocking(self.child.stdin.fileno(),False)
        os.set_blocking(self.child.stdout.fileno(),False)

    def call(self,op,*,until=None,**data):
        cutoff=min(until if until is not None else float('inf'),monotonic()+2)
        raw=memoryview((encode(dict(op=op,**data))+'\n').encode())
        require(len(raw)<=4<<20,'control_message')
        if not self.lock.acquire(timeout=max(0,cutoff-monotonic())):
            raise TimeoutError('control_busy')
        try:
            proc=self.child
            require(proc.poll() is None,'control_exited')
            self.seq+=1
            while raw:
                _,ok,_=select.select([],[proc.stdin],[],max(0,cutoff-monotonic()))
                require(ok and monotonic()<cutoff,'control_write')
                n=os.write(proc.stdin.fileno(),raw)
                require(n>0,'short_send')
                raw=raw[n:]
            out=bytearray()
            while not out.endswith(b'\n'):
                ok,_,_=select.select([proc.stdout],[],[],max(0,cutoff-monotonic()))
                require(ok and monotonic()<cutoff,'control_read')
                part=os.read(proc.stdout.fileno(),65536)
                require(part and len(part)+len(out)<=4<<20,'control_closed')
                out.extend(part)
            row=json.loads(out)
            require(row.get('seq')==self.seq and monotonic()<cutoff,'control_sequence')
            if row.get('ok') is not True:
                code=row.get('code','rejected')
                require(type(code) is str and len(code)<48 and code.isidentifier(),'control_code')
                raise RuntimeError('runtime refused '+code)
            return row['result']
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            raise
        finally:
            self.lock.release()

    def close(self):
        proc=self.child
        try:
            proc.stdin.close()
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        finally:
            proc.stdout.close()
        require(proc.returncode==0,'control_failed')


class Controller:
    def __init__(self,mode,trace,runtime,pins):
        self.mode=mode
        self.trace=trace
        self.rt=runtime
        self.ctx=threading.local()
        config=Path(pins.__file__).with_suffix('.json').read_bytes()
        self.version=digest(config)
        server=json.loads(config)['server']
        self.install=dict(server=pins.digest(pins.SERVER),archive=server['sha256'],
                weights={r:w['sha256'] for r,w in runtime._weights.items()})
        self.session=0
        self.cases={}
        self.job=None
        self.arm=None
        self.authority=None
        self.scope=None
        self.opened=False
        self.proc=Pipe(mode)

    def signal(self,op,*,until=None,**payload):
        at=monotonic_ns()
        value=self.proc.call(op,until=until,**payload)
        elapsed=monotonic_ns()-at
        permitted=('release','pid','parent','plan','authority','revoked','placement','end','sha256',
                   'worker','params','limit','responses','delivered','response_sha256','response_bytes')
        require(set(value)<=set(permitted),'control_fields')
        if self.authority is not None:
            require(value.get('authority',value.get('revoked'))==self.authority,'control_scope')
        row=dict(op=op,case=self.trace.key,arm=self.arm,elapsed_ns=elapsed,seq=self.proc.seq,
                 at_ns=at,turn=payload.get('turn'),result=value)
        if op=='hello':
            row['executable']=self.proc.sha
        if op=='tool':
            row['receipt']=payload['receipt']
        print(encode(row),file=self.stream,flush=True)
        return value

    def worker(self,port):
        matches=[(role,w) for role,w in self.rt._processes.items() if w.port==port]
        require(len(matches)==1,'worker_port')
        role,worker=matches[0]
        live=inspect_identity(worker.popen)
        w=dict(role=role,pid=live['pid'],port=port,birth=live['born_ticks'])
        return dict(worker=w,install=dict(**self.install,build=worker.build))

    def authorize(self,port,path,body):
        provider=self.trace.provider
        until=provider.deadline
        if not self.opened:
            require(path=='/v1/systemone','not_first')
            self.end=int(provider.decision_deadline*1e9)
            self.signal('open',binding=self.job,question=self.question,end=self.end,until=until)
            self.opened=True
        require(int(provider.decision_deadline*1e9)==self.end,'budget_rebased')
        turn='first' if path=='/v1/systemone' else self.ctx.turn
        limit=int(until*1e9)
        if turn=='first':
            limit=min(limit,self.end-1620*10**9)
        state=self.worker(port)
        proof=self.signal('send',binding=self.job,turn=turn,limit=limit,
                          body=body.decode('utf8'),until=until,**state)
        require(proof['sha256']==digest(body) and proof['worker']==state['worker']
                and monotonic_ns()<limit,'control_bytes')
        return proof,until

    def http(self,old):
        parent=self
        class Guarded(old):
            permit=None

            def request(self,method,url,body=None,*args,**kwargs):
                if method=='POST' and url in ('/v1/systemone','/v1/chat/completions'):
                    require(self.host=='127.0.0.1' and self.permit is None,'target')
                    self.permit=parent.authorize(self.port,url,body)
                return super().request(method,url,body,*args,**kwargs)

            def complete(self,b,error):
                super().complete(b,error)
                if self.permit and b is not None and error is None:
                    proof,until=self.permit
                    state=parent.worker(self.port)
                    require(proof['worker']==state['worker'],'worker_exchanged')
                    ack=parent.signal('finish',binding=parent.job,until=until,
                                      sha256=proof['sha256'],response_sha256=digest(b),
                                      response_bytes=len(b),**state)
                    require(ack['worker']==proof['worker'] and ack['params']==proof['params']
                            and ack['response_sha256']==digest(b) and ack['response_bytes']==len(b)
                            and ack['sha256']==proof['sha256'],'response_identity')
        return Guarded

    @contextmanager
    def attach(self):
        from app.services import desktop_model_trial as native, official_review_gateway as gate
        from research.cloud_2p1.phase2 import measure
        with ExitStack() as undo:
            self.stream=undo.enter_context(Path('/results/rust_trace').open('x',buffering=1))
            undo.callback(self.proc.close)
            fact=self.signal('hello')
            require(fact['release']=='0.2.0' and fact['plan']==self.mode
                    and fact['pid']==self.proc.child.pid and fact['parent']==os.getpid(),'control_parent')
            observe=measure.observe
            def registered(rt,q,arm):
                entry=self.trace.inputs[self.trace.key]
                self.trace.verify(q,entry)
                self.session+=1
                self.question=digest(q.body)
                # New opaque IDs for every fresh store/case and independent lease.
                # Only the issuer can bind a live question to these IDs. The
                # registered gateway still checks q.active at the original sites.
                case=self.cases.setdefault(self.trace.key,len(self.cases)+1)
                src=digest(encode([entry['sources'],entry['presentation']]).encode())
                permission=digest(encode([self.session,arm,self.question,src,self.version]).encode())
                self.arm=arm
                scope=dict(session=self.session,case=case,revision=self.session,
                           epoch=1,grant=self.session,edition=1,canvas=0)
                self.job=dict(scope=scope,source=src,permission=permission,runtime=self.version,
                              purpose='pair' if arm=='two' else 'single')
                self.authority=self.signal('bind',binding=self.job)['authority']
                self.opened=False
                self.scope=None
                try:
                    return observe(rt,q,arm)
                finally:
                    self.signal('revoke',binding=self.job)
                    self.authority=self.job=self.scope=self.arm=None

            start=self.rt._start
            def launch(role,*args,**kwargs):
                v=self.signal('place',binding=self.job,role=role)
                placement=v['placement']
                cpus=set(placement['mask'])
                old=os.sched_getaffinity(0)
                require(cpus<=old and len(cpus)>=4 and placement['threads']==4 and
                        placement['role']==role,'disallowed_placement')
                if cpus==old:
                    return start(role,*args,**kwargs)
                require(role=='qwen35-9b' and self.mode=='pinned','placement_mode')
                # Only this launcher thread changes. Newly created llama threads
                # inherit the mask. Restore the caller even on interrupted load.
                try:
                    os.sched_setaffinity(0,cpus)
                    return start(role,*args,**kwargs)
                finally:
                    os.sched_setaffinity(0,old)

            ask=gate._ReviewExchange._ask_model
            def checked_ask(exchange,raw,approved,withdrawn,**kwargs):
                if not exchange.tools:
                    kind='blind'
                else:
                    if self.scope is None:
                        self.scope=exchange.prefix_scope
                    require(self.scope is not None and self.scope is exchange.prefix_scope,'investigation_scope')
                    kind=('early' if withdrawn=='early_answer' else 'final') if withdrawn else 'evidence'
                self.ctx.turn=kind
                try:
                    return ask(exchange,raw,approved,withdrawn,**kwargs)
                finally:
                    del self.ctx.turn

            execute=gate._ReviewExchange._run
            def checked_run(exchange,tool):
                require(self.scope is not None and self.scope is exchange.prefix_scope,'tool_scope')
                result=execute(exchange,tool)
                receipt=exchange.tool_receipt
                require(receipt and receipt['tool']==tool.name,'missing_native_receipt')
                grant=dict(name=tool.name,call_id_sha256=receipt['call_id_sha256'],
                    result_sha256=receipt['result_sha256'],
                    accepted=(receipt.get('summary') or {}).get('accepted') is True)
                require(grant['result_sha256']==digest(result.encode('utf8')),'tool_result')
                self.signal('tool',binding=self.job,receipt=grant,until=exchange.provider.deadline)
                return result

            require(native.HTTPConnection is gate.HTTPConnection,'observation_order')
            conn=self.http(native.HTTPConnection)
            for obj,k,fn in [(measure,'observe',registered),(self.rt,'_start',launch),
                    (gate._ReviewExchange,'_run',checked_run),(gate._ReviewExchange,'_ask_model',checked_ask),
                    (native,'HTTPConnection',conn),(gate,'HTTPConnection',conn)]:
                undo.enter_context(replace(obj,k,fn))
            yield
