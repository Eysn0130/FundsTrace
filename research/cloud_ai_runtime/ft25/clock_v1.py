"""Read-only measurements of the stock Python gateway in the disposable diagnostic interpreter.

Keep the standard HTTP parser, limits, deadlines, socket and bytes. Only numerical timing fields,
identities and digests leave these observers. Never retain private token strings or request headers.
"""
from contextlib import ExitStack,contextmanager
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import threading
from time import monotonic


def digest(data):
    return sha256(data).hexdigest()


def seconds(t):
    return round(t,6)


def numeric(x,names):
    if not isinstance(x,dict):
        return {}
    return {k:x[k] for k in names if k in x and type(x[k]) in (int,float) and 0<=x[k]<1e12}


def inspect_identity(child):
    proc=Path('/proc')/str(child.pid)
    before=(proc/'stat').read_text().rsplit(')',1)[1].split()[19]
    if child.poll() is not None:
        raise RuntimeError('departed worker')
    return {'pid':child.pid,'born_ticks':int(before),'parent':os.getpid()}


class FrameCounts:
    """Account for partial, timed-out SSE too. A delta or chunk count is never a token count."""
    def __init__(self,send):
        self.send=send
        self.pending=b''
        self.count=0
        self.hash=sha256()
        self.flags={}
        self.sizes={k:0 for k in ('reasoning','text','tool')}
        self.last_progress=0

    def take(self,event,t):
        if not isinstance(event,dict):
            return
        usage=event.get('usage')
        if isinstance(usage,dict):
            self.flags['usage']=numeric(usage,('prompt_tokens','completion_tokens','total_tokens',
                                               'input_tokens','output_tokens'))
            self.flags['usage'].update(numeric(usage.get('prompt_tokens_details'),('cached_tokens',)))
        timings=numeric(event.get('timings'),('cache_n','prompt_n','prompt_ms','prompt_per_second',
            'predicted_n','predicted_ms','predicted_per_second','predicted_per_token_ms'))
        if timings:
            self.flags['timings']=timings
        choices=event.get('choices')
        if not isinstance(choices,list) or len(choices)!=1 or type(choices[0]) is not dict:
            return
        one=choices[0]
        if one.get('finish_reason') in ('stop','tool_calls','length','error'):
            self.flags['finish']=one['finish_reason']
        d=one.get('delta')
        if not isinstance(d,dict):
            return
        for k,value in (('reasoning',d.get('reasoning_content') or d.get('reasoning')),
                        ('text',d.get('content')),('tool',d.get('tool_calls'))):
            if value:
                self.sizes[k]+=1
                self.flags.setdefault('first_'+k+'_s',seconds(t-self.send))
                self.flags['last_delta_s']=seconds(t-self.send)

    def piece(self,b,t):
        self.count+=len(b)
        self.hash.update(b)
        self.flags.setdefault('first_chunk_s',seconds(t-self.send))
        self.flags['last_chunk_s']=seconds(t-self.send)
        lines=(self.pending+b).split(b'\n')
        self.pending=lines.pop()
        for line in lines:
            if not line.startswith(b'data:'):
                continue
            data=line[5:].strip()
            if data==b'[DONE]':
                self.flags['done']=True
                continue
            try:
                self.take(json.loads(data),t)
            except (ValueError,RecursionError):
                self.flags['unparsed_frame']=True

    def summary(self):
        return dict(**self.flags,deltas=dict(self.sizes),chunk_bytes=self.count,
                    chunk_digest=self.hash.hexdigest() if self.count else None)


def connections(trace):
    class ObservedResponse(http.client.HTTPResponse):
        link=None
        def _safe_read(self,amt):
            data=super()._safe_read(amt)
            if self.link and self.chunked and data!=b'\r\n':
                self.link.progress(data)
            return data

        def read(self,amt=None):
            if not self.link:
                return super().read(amt)
            try:
                data=super().read(amt)
            except BaseException as error:
                self.link.complete(None,type(error).__name__)
                raise
            self.link.complete(data,None)
            return data

    class ObservedConnection(http.client.HTTPConnection):
        response_class=ObservedResponse
        observed=False
        def request(self,method,url,body=None,*args,**kwargs):
            if method=='POST' and self.host=='127.0.0.1' and url in (
                    '/tokenize','/v1/systemone','/v1/chat/completions'):
                self.observed=True
                self.path=url
                self.tag=trace.next_id()
                self.meta=trace.identity(self.port)
                self.at=monotonic()
                self.frames=FrameCounts(self.at)
                payload=json.loads(body)
                extras={}
                if url.endswith('/completions'):
                    extras=dict(cache_prompt=payload.get('cache_prompt',False),
                                has_tools=bool(payload.get('tools')),schema='json_schema' in payload,
                                messages=len(payload['messages']),stream=payload['stream'],
                                **numeric(payload,('max_tokens','reasoning_budget_tokens')))
                trace.log('send',seq=self.tag,path=url,sha256=digest(body),size=len(body),**self.meta,**extras)
            try:
                return super().request(method,url,body,*args,**kwargs)
            except BaseException as error:
                if self.observed:
                    self.complete(None,type(error).__name__)
                raise

        def getresponse(self):
            try:
                r=super().getresponse()
            except BaseException as error:
                if self.observed:
                    self.complete(None,type(error).__name__)
                raise
            if self.observed:
                r.link=self
                trace.log('headers',seq=self.tag,status=r.status,chunked=r.chunked,
                          after_s=seconds(monotonic()-self.at))
            return r

        def progress(self,b):
            at=monotonic()
            self.frames.piece(b,at)
            if at-self.frames.last_progress>=60:
                self.frames.last_progress=at
                trace.log('progress',seq=self.tag,**self.frames.summary())

        def complete(self,b,error):
            at=monotonic()
            more={}
            if b is not None:
                more=dict(size=len(b),sha256=digest(b))
                if not self.path.endswith('/completions'):
                    try:
                        value=json.loads(b)
                        self.frames.take(value,at)
                        if type(value) is dict and type(value.get('tokens')) is list:
                            more['returned_tokens']=len(value['tokens'])
                    except (ValueError,RecursionError):
                        more['parse_error']=True
                elif not self.frames.count:
                    self.frames.piece(b,at)
                    more['buffered']=True
            trace.log('response',seq=self.tag,after_s=seconds(at-self.at),error=error,
                      **more,**self.frames.summary())
    return ObservedConnection


@contextmanager
def replace(obj,key,fn):
    present=key in vars(obj)
    original=getattr(obj,key)
    setattr(obj,key,fn)
    try:
        yield
    finally:
        if present:
            setattr(obj,key,original)
        else:
            delattr(obj,key)


class Timeline:
    def __init__(self,out,verify,inputs):
        self.origin=monotonic()
        self.lock=threading.Lock()
        self.ordinal=0
        self.key=self.arm=self.provider=None
        self.stream=(out/'timeline').open('x',buffering=1)
        self.verify=verify
        self.inputs=inputs

    def next_id(self):
        with self.lock:
            self.ordinal+=1
            return self.ordinal

    def log(self,kind,**data):
        with self.lock:
            t=monotonic()
            evt=dict(event=kind,case=self.key,arm=self.arm,t=seconds(t-self.origin))
            for field,name in (('decision_deadline','overall_left_s'),('deadline','stage_left_s')):
                deadline=getattr(self.provider,field,None)
                if deadline is not None:
                    evt[name]=seconds(deadline-t)
            print(json.dumps({**evt,**data},allow_nan=False,sort_keys=True,separators=(',',':')),
                  file=self.stream,flush=True)

    def identity(self,port):
        from research.cloud_2p1.phase2 import linux_runtime
        (role,p),=[(r,s) for r,s in list(self.runtime._processes.items()) if s.port==port]
        receipt=inspect_identity(p.popen)
        if not linux_runtime.owns_loopback(port,p.popen.pid):
            raise RuntimeError('worker provenance')
        node=self.host.running
        if node is not None and node.poll() is None:
            receipt['cli']=inspect_identity(node)
        return dict(role=role,port=port,**receipt)

    @contextmanager
    def work(self,key):
        self.key=key
        self.log('prepare')
        try:
            yield
        finally:
            self.log('readback_end')
            self.key=None

    @contextmanager
    def attach(self,runtime,host):
        from app.services import desktop_model_trial as native, official_review_gateway as gate
        from app.services import official_review_wire as wire
        from research.cloud_2p1.phase2 import measure,linux_runtime
        if (wire.FIRST_SECONDS,wire.REVIEW_SECONDS,wire.DECISION_SECONDS,wire.TURN_SECONDS,
            wire.FINAL_SECONDS,wire.CONTEXT)!=(180,360,1800,240,180,16384):
            raise ValueError('policy changed')
        self.runtime,self.host=runtime,host
        with ExitStack() as changes:
            orig=measure.observe
            def observation(rt,q,arm):
                self.verify(q,self.inputs[self.key])
                self.arm=arm
                self.log('arm',request_sha256=digest(q.body))
                try:
                    return orig(rt,q,arm)
                finally:
                    self.log('arm_end')
                    self.arm=self.provider=None

            lease=runtime.lease
            @contextmanager
            def leasing(roles):
                self.log('lease_request',roles=roles)
                with lease(roles) as provider:
                    self.provider=provider
                    self.log('lease')
                    yield provider

            # The actual acquire and release still run on the original Python lock.
            lock=runtime._lease_lock
            class LeaseWait:
                def acquire(this,*args,**kwargs):
                    at=monotonic()
                    value=lock.acquire(*args,**kwargs)
                    self.log('lease_wait',acquired=value,wait_ns=round((monotonic()-at)*1e9))
                    return value

                def release(this):
                    return lock.release()

            close=runtime.close
            def closing():
                active=list(runtime._processes.items())
                self.log('closing')
                close()
                for role,worker in active:
                    self.log('stop',role=role,pid=worker.popen.pid,exit=worker.popen.poll())
                self.log('closed')

            start=runtime._start
            def launching(role,*args,**kwargs):
                self.log('start',role=role)
                port=start(role,*args,**kwargs)
                identity=self.identity(port)
                p=runtime._processes[role]
                argv=p.popen.args
                options={k:argv[argv.index(k)+1] for k in ('--threads','--threads-batch',
                        '--ctx-size','--parallel','--ctx-checkpoints','--gpu-layers') if k in argv}
                self.log('ready',build=p.build,settings=options,**identity)
                return port

            stop=runtime._stop
            def stopping(role):
                process=runtime._processes.get(role)
                result=stop(role)
                if process:
                    self.log('stop',role=role,pid=process.popen.pid,exit=process.popen.poll())
                return result

            start_log=linux_runtime.WireLog.__init__
            def log_init(wirelog):
                start_log(wirelog)
                self.log('decision',offset=seconds(wirelog.started-self.origin))

            cli=host.run
            def report(material,**kwargs):
                self.log('cli_start',payload=digest(material.encode()))
                try:
                    return cli(material,**kwargs)
                finally:
                    self.log('cli_end')

            run=gate._ReviewExchange._run
            def execute(exchange,tool):
                self.log('tool_start',name=tool.name)
                try:
                    return run(exchange,tool)
                finally:
                    receipt=getattr(exchange,'tool_receipt',None) or {}
                    self.log('tool_end',name=tool.name,**{k:v for k,v in receipt.items() if k in (
                        'call_id_sha256','result_sha256','result_chars','seconds','sequence')})

            receipt=gate._ReviewExchange.receipt
            def hand_in(exchange,result):
                self.log('serialize')
                try:
                    record=receipt(exchange,result)
                except BaseException as error:
                    self.log('serialize_end',error=type(error).__name__)
                    raise
                self.log('serialize_end',error=None)
                return record

            shutdown=native._shutdown
            def deadline(sock):
                self.log('shutdown')
                return shutdown(sock)

            observer=connections(self)
            for obj,key,fn in [(measure,'observe',observation),(runtime,'lease',leasing),
                    (runtime,'_start',launching),(runtime,'_stop',stopping),
                    (runtime,'_lease_lock',LeaseWait()),(runtime,'close',closing),
                    (linux_runtime.WireLog,'__init__',log_init),(host,'run',report),
                    (gate._ReviewExchange,'_run',execute),(gate._ReviewExchange,'receipt',hand_in),
                    (native,'HTTPConnection',observer),(gate,'HTTPConnection',observer),
                    (native,'_shutdown',deadline)]:
                changes.enter_context(replace(obj,key,fn))
            self.log('verified',split=runtime._split,threads=runtime._threads,
                     batch=runtime._qwen_threads,cpus=sorted(os.sched_getaffinity(0)))
            yield
