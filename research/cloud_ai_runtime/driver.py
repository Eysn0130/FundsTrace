"""Trusted synthetic host for the private ft-lab protocol. Never opens a port."""
import collections
import os
from pathlib import Path
import select
import subprocess
import sys
import threading

from worker import CLOCK, FIRST, check, decode, encode, sha

CAP = {'pair':180000,'review':360000,'chat':240000,'index':600000,'lookup':240000}


def scope(session, case=1, epoch=1, **overrides):
    return dict(dict(session=session, case=case, epoch=epoch, revision=1,
                     grant=1, canvas=0, edition=1), **overrides)


def tree_kib(pid):
    procs = [pid]
    total = 0
    for p in procs:
        d = Path('/proc')/str(p)
        try:
            for th in (d/'task').iterdir():
                try:
                    procs.extend(int(n) for n in (th/'children').read_text().split())
                except OSError:
                    continue
            total += int((d/'statm').read_text().split()[1])
        except (OSError, ValueError, IndexError):
            continue
    return total * os.sysconf('SC_PAGE_SIZE') // 1024


class Client:
    """Exclusive host control. Serialize host writes, allow many outstanding jobs."""
    def __init__(self, root, mode='serial', cache=False, **kwargs):
        root = Path(root).resolve()
        exe = Path(os.getenv('FT_LAB_BIN', root/'target/release/ft-lab')).resolve()
        self.binary = sha(exe.read_bytes())
        self.mode, self.next_id = mode, 0
        self.ready = collections.OrderedDict()
        self.order = []
        self.proc = subprocess.Popen([exe,root,mode]+(['scoped'] if cache else []),
            env={'PATH':os.environ['PATH']},stdin=-1, stdout=-1,**kwargs)
        self.stop = threading.Event()
        self.peak, self.samples = 0, 0
        self.thread = threading.Thread(target=self._sample,daemon=True)
        self.thread.start()

    def _sample(self):
        while not self.stop.wait(.1):
            self.peak = max(self.peak,tree_kib(self.proc.pid))
            self.samples += 1

    def __enter__(self):
        return self

    def __exit__(self,*_):
        try:
            self.proc.stdin.close()
            while self.proc.stdout.readline():
                pass
            check(self.proc.wait(timeout=25)==0, 'daemon exited')
        finally:
            self.stop.set()
            self.thread.join()
            self.proc.stdout.close()

    def send(self,op,**data):
        self.proc.stdin.write((encode(dict(op=op,**data))+'\n').encode())
        self.proc.stdin.flush()

    def read(self):
        line = self.proc.stdout.readline(40<<20)
        check(line.endswith(b'\n'), 'daemon lost or frame too large')
        v = decode(line)
        check('error' not in v, 'bad host command')
        if 'id' in v:
            check(v['id'] not in self.order,'duplicate result')
            self.order.append(v['id'])
            self.ready[v['id']] = v
        return v

    def command(self,op,**data):
        self.send(op,**data)
        while True:
            v=self.read()
            if 'id' not in v:
                check(v.get('ack')==op, 'ack mismatch')
                return v

    def bind(self,s,lane):
        check(self.command('bind',scope=s,lane=lane)['ok'], 'binding failed')

    def submit(self,s,lane,body,ms=None):
        self.next_id += 1
        self.send('submit',id=self.next_id,scope=s,lane=lane,body=body,
                  ms=CAP[lane] if ms is None else ms)
        return self.next_id

    def wait(self,jid):
        while jid not in self.ready:
            check('id' in self.read(), 'unexpected ack')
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
        return dict(binary=self.binary,mode=self.mode,samples=self.samples,tree_peak_kib=self.peak)


def run(root,inputs,output,mode):
    packets=decode(Path(inputs).read_bytes())
    with Path(output).open('x') as f:
        def log(**entry):
            print(encode(entry),file=f,flush=True)
        start=CLOCK()
        try:
            with Client(root,mode) as c:
                for i,packet in enumerate(packets):
                    s=scope(1,case=i//2+1,epoch=i+1)
                    c.bind(s,'pair')
                    row=c.wait(c.submit(s,'pair',packet))
                    log(i=i,**row)
                    check(row['status']=='ok', 'dispatch '+row['status'])
                    check(set(row['legs'])==set(FIRST), 'missing judge')
                log(workers=c.command('status'))
        finally:
            log(elapsed_ms=(CLOCK()-start)/1e6, **c.footprint())


if __name__=='__main__':
    run(*sys.argv[1:])
