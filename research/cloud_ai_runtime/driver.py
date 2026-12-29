"""Trusted synthetic host for the private ft-lab protocol. Never opens a port."""
import collections
import os
from pathlib import Path
import subprocess
import sys

from worker import CLOCK, FIRST, check, decode, encode, sha

CAP = {'pair':180000,'review':360000,'chat':240000,'index':600000,'lookup':240000}


def scope(session, case=1, epoch=1, **overrides):
    return dict(dict(session=session, case=case, epoch=epoch, revision=1,
                     grant=1, canvas=0, edition=1), **overrides)


def binding(s):
    return sha(encode([s[k] for k in ('session','epoch','case','revision','edition','canvas','grant')]).encode())


class Client:
    """Exclusive host control. Serialize host writes, allow many outstanding jobs."""
    def __init__(self, root, mode='serial', cache=False, stream=False, **kwargs):
        root = Path(root).resolve()
        exe = Path(os.getenv('FT_LAB_BIN', root/'target/release/ft-lab')).resolve()
        self.binary = sha(exe.read_bytes())
        self.mode, self.next_id = mode, 0
        self.ready = collections.OrderedDict()
        self.order = []
        self.inputs = {}
        self.deltas = collections.defaultdict(list)
        self.on_delta = None
        self.proc = subprocess.Popen([exe,root,mode,'scoped' if cache else 'uncached']+(['stream'] if stream else []),
            env={'PATH':os.environ['PATH']},stdin=-1, stdout=-1,**kwargs)
        self.peak, self.samples = 0, 0

    def __enter__(self):
        return self

    def __exit__(self,*_):
        try:
            self.proc.stdin.close()
            while self.proc.stdout.readline():
                pass
            check(self.proc.wait(timeout=25)==0, 'daemon exited')
        finally:
            self.proc.stdout.close()
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()

    def send(self,op,**data):
        self.proc.stdin.write((encode(dict(op=op,**data))+'\n').encode())
        self.proc.stdin.flush()

    def read(self):
        line = self.proc.stdout.readline(40<<20)
        check(line.endswith(b'\n'), 'daemon lost or frame too large')
        v = decode(line)
        check('error' not in v, 'bad host command')
        if v.get('event')=='delta':
            j=v['job']
            check(v['scope_digest']==self.inputs[j][0] and j not in self.order and v['provisional'] is True and
                  v['sequence']==len(self.deltas[j])+1,'late or missing delta')
            self.deltas[j].append((CLOCK(),v))
            if self.on_delta:
                self.on_delta(v)
            return v
        if v.get('ack')=='status':
            self.peak, self.samples = v['sampled_rss_kib'],v['samples']
        if 'id' in v:
            check(v['id'] not in self.order,'duplicate result')
            original=self.inputs.pop(v['id'])
            if v.get('status')=='ok':
                check(original==(v['scope_digest'],v['input_digest']),'command identity')
            self.order.append(v['id'])
            self.ready[v['id']] = v
        return v

    def command(self,op,**data):
        self.send(op,**data)
        while True:
            v=self.read()
            if 'id' not in v and 'event' not in v:
                check(v.get('ack')==op, 'ack mismatch')
                return v

    def bind(self,s,lane):
        check(self.command('bind',scope=s,lane=lane)['ok'], 'binding failed')

    def submit(self,s,lane,body,ms=None):
        self.next_id += 1
        self.inputs[self.next_id]=(binding(s),sha(body.encode()))
        self.send('submit',id=self.next_id,scope=s,lane=lane,body=body,
                  ms=CAP[lane] if ms is None else ms)
        return self.next_id

    def wait(self,jid):
        while jid not in self.ready:
            msg=self.read()
            check('id' in msg or msg.get('event')=='delta','unexpected ack')
        return self.ready.pop(jid)

    def invoke(self,s,lane,body,ms=None):
        v = self.wait(self.submit(s,lane,body,ms))
        check(v['status']=='ok', 'dispatch '+v['status'])
        check(v['rust_dispatch'] and v['epoch']==s['epoch'], 'issuer epoch')
        return v

    def ask(self,s,lane,role,events):
        def run(body,ms=None):
            v=self.invoke(s,lane,body,ms)
            check(set(v['legs'])=={role}, 'unexpected leg')
            r=v['legs'][role]['result']
            check(sha(r['raw'].encode())==r['response'],'output digest')
            if not v['reuse']:
                check(sha(body.encode())==r['request'],'body digest')
            events.append(dict(**{k:z for k,z in v.items() if k!='legs'},
                generation=v['legs'][role]['generation'], worker=v['legs'][role]['worker'],
                request=r['request'],response=r['response'],ms=r['ms']))
            return r
        return run

    def footprint(self):
        return dict(binary=self.binary,mode=self.mode,samples=self.samples,sampled_rss_kib=self.peak)


def run(root,inputs,output,mode):
    packets=decode(Path(inputs).read_bytes())
    with Path(output).open('x') as f:
        def log(**entry):
            print(encode(entry),file=f,flush=True)
        start=CLOCK()
        try:
            with Client(root,mode) as c:
                for i,packet in enumerate(packets):
                    issued=CLOCK() if i else start
                    s=scope(1,case=i//2+1,epoch=i+1)
                    c.bind(s,'pair')
                    row=c.wait(c.submit(s,'pair',packet))
                    log(i=i,host_pair_ms=(CLOCK()-issued)/1e6,**row)
                    check(row['status']=='ok', 'dispatch '+row['status'])
                    check(set(row['legs'])==set(FIRST), 'missing judge')
                log(workers=c.command('status'))
        finally:
            log(elapsed_ms=(CLOCK()-start)/1e6, **c.footprint())


if __name__=='__main__':
    run(*sys.argv[1:])
