"""V10 trusted host. One complete registered disagreement, no labels or writes."""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys

from ablate import Experiment
from driver import Client, binding, scope
from duel import Foreign
from flow import investigation, parse, stamp
from harness import inventory, terminal
from lane_live import NS, RUNTIME, Denied, hashed, live, seal, stat, until
import qcpu_plan as plan
from readback import Evidence
from score import CARRIED, gate
from worker import (CLOCK, FIRST, QWEN, Server, check, choice, death_signal, decode,
                    encode, owner, sha)
from workloads import blind

FIRST_SCOPE = scope(81, case=2)
REVIEW = scope(82, case=2)
EXE = Path('/lab/ft25-qcpu')
BOUND = 2 << 20
PLAN = plan.pin(plan.register())
VERSION = 'ft25-qwen-cpu/1'
CALLBACK = ('pid','request','bytes','response','raw','start_ns','end_ns','budget','usage')
SAFE = ('mixed or empty answer','unapproved call','unexpected tool','missing source',
        'incomplete','unapproved DSH wire','CLI timeout','CLI failed','CLI deadline',
        'deadline','timeout','health','readiness','wrong page receipt','investigation format',
        'preflight deadline','unauthorized prefix','rendered prompt usage','completion usage',
        'blind answer','first disagreement','ownership','review delivery','review parser',
        'load','protocol','profile','flags','owner','socket','socket_owner','wrong_profile',
        'stale','wrong_executable','pressure','memory','cpu','frame','unbound','source',
        'original','pair','callback','usage','mixed','shape','tool','args','termination',
        'accounting','evidence','delivery','serialization','registration','clock','socket',
        'server','incomplete arm','receipt','model','id','delta','answer','undelivered',
        'fields','prompt','content','scope','readback','trailing','chunk','sse','unframed','choices',
        'denied','retired','missing_call','late','load deadline','alternate exited')


def reason(exc):
    if isinstance(exc, TimeoutError):
        return 'timeout'
    if isinstance(exc, (ValueError,Denied)) and str(exc) in SAFE:
        return str(exc)
    if isinstance(exc, (BrokenPipeError, ChildProcessError)):
        return 'lost'
    if isinstance(exc, OSError):
        return 'system'
    return 'unclassified'


def permission(hello, grant):
    return seal([VERSION,PLAN,plan.SUPERVISOR,hello['boot'],hello['binary'],hello['profile'],
                 QWEN,binding(grant['binding']['scope']),grant['binding']['source'],
                 hashed(grant['packet']),grant['pair'],grant['issued_ns'],grant['origin_ns'],grant['first_ns']])


def prepare(hello, packet, first, origin, done, now):
    check(len(packet.encode()) == 752 and hashed(packet) == plan.PACKET
          and hashed(decode(packet)['state']) == plan.SOURCE, 'source')
    check(origin < done <= now < origin+180*NS, 'clock')
    grant = dict(binding=dict(scope=REVIEW, source=plan.SOURCE, purpose='pair', runtime=RUNTIME),
                 packet=packet, pair=seal(first), origin_ns=origin, first_ns=done, issued_ns=now)
    grant['binding']['permission'] = permission(hello,grant)
    return grant


def judges(root, packet, trace):
    origin = trace['origin']
    with until(origin+180*NS), Client(root,'serial') as client:
        check(client.binary == plan.SUPERVISOR, 'server')
        client.bind(FIRST_SCOPE,'pair')
        ms = (origin+180*NS-CLOCK())//1_000_000
        check(ms>0,'deadline')
        pair = client.invoke(FIRST_SCOPE,'pair',packet,ms)
        legs = pair.pop('legs')
        trace['first'] = dict(pair=pair, model=dict(legs=legs))
        check(pair['scope_digest'] == binding(FIRST_SCOPE) and pair['rust_dispatch'] is True
              and pair['reuse'] is False and pair['input_digest'] == plan.PACKET
              and pair['id'] == 1 and set(legs) == set(FIRST), 'pair')
        votes, provenance = {}, {}
        for i,role in enumerate(FIRST,1):
            leg = legs[role]
            info, result = leg['worker'], leg['result']
            provenance[role] = live(root,client.proc.pid,info,role,4)
            check(leg['generation'] == i and info['pid'] == result['pid']
                  and result['request'] == plan.PACKET and result['bytes'] == 752
                  and result['response'] == hashed(result['raw'])
                  and origin < result['start_ns'] < result['end_ns'] <= CLOCK(), 'ownership')
            votes[role] = choice(role,packet,result['raw'])
        a,b = (votes[role] for role in FIRST)
        model = trace['first']['model']
        model.update(reason=gate(a,b),carried=gate(a,b,CARRIED),provenance=provenance)
        check(model['reason'] == model['carried'] == 'disagree', 'first disagreement')
        check(client.command('revoke',scope=FIRST_SCOPE)['ok'], 'scope')
    check(client.proc.returncode == 0 and all(not Path('/proc',str(p)).exists()
          for r in provenance.values() for p in (r['adapter'],r['worker']['pid'])), 'ownership')
    trace['first_ns'] = CLOCK()
    return votes


def limits(end):
    now = CLOCK()
    if now >= end:
        raise Denied('timeout')
    return (end-now)/NS


@contextmanager
def physical(end):
    # The stage alarm owns a fixed monotonic end, even after this inner call.
    check(signal.getitimer(signal.ITIMER_REAL)[0] > 0, 'clock')
    turn,stage = end
    signal.setitimer(signal.ITIMER_REAL,limits(min(turn,stage)))
    try:
        yield
        limits(turn)
    finally:
        signal.setitimer(signal.ITIMER_REAL,limits(stage))


def owned(root, server, profile):
    pid = server.proc.pid
    plan.exact(server.info,profile)
    check(server.proc.poll() is None and pid == server.info['pid']
          and stat(pid) == (os.getpid(),os.getpid(),server.info['birth']), 'ownership')
    owner(pid,server.port)
    folder = Path('/proc',str(pid))
    path = {'ik':'upstream/ik-build/bin','release':'b13368'}.get(profile,'b12548')
    exe = str(root/path/'llama-server')
    head = [exe,'-m' if profile == 'ik' else '--model',str(root/(QWEN+'.gguf'))]
    if profile != 'ik':
        head.extend(['--alias',QWEN])
    head.extend(['--port',str(server.port)])
    args = (folder/'cmdline').read_bytes().decode().split('\0')
    check(os.readlink(folder/'exe') == exe and args[-1] == ''
          and args[:len(head)] == head and seal(args[len(head):-1]) == plan.PARAMS[profile], 'ownership')


def launch(root, profile):
    check(profile in plan.PARAMS,'profile')
    if profile == 'ik':
        check(sha((root/'upstream/ik-build/server.json').read_bytes()) == plan.IK_RECEIPT,'server')
        return Foreign(root)
    spec = None if profile == 'stock' else Experiment('v1.2.0' if profile == 'release' else profile)
    return Server(root,QWEN,4,experiment=spec)


class Review:
    """One private Rust child, one worker, no retries. Store the complete exchange privately."""
    def __init__(self,root,trace,binary):
        self.root, self.profile, self.trace = root, trace['profile'], trace
        self.live = False
        self.limit = trace['origin']+1800*NS
        self.key = None
        self.worker = None
        self.binary = binary
        self.pipe = None
        self.trail = trace.setdefault('dispatch',[])

    def __enter__(self):
        check(sha(EXE.read_bytes()) == self.binary, 'server')
        self.pipe = subprocess.Popen([EXE,self.root,self.profile], env={}, stdin=subprocess.PIPE,
             stdout=subprocess.PIPE, preexec_fn=lambda p=os.getpid():death_signal(p))
        return self

    def __exit__(self,*_):
        self.live = False
        if self.pipe.poll() is None:
            self.pipe.kill()
        self.pipe.wait(timeout=10)
        self.pipe.stdin.close()
        self.pipe.stdout.close()

    def read(self):
        line = self.pipe.stdout.readline(BOUND+1)
        check(len(line) <= BOUND and line.endswith(b'\n'),'frame')
        return decode(line)

    def exchange(self,request,event):
        limits(self.limit)
        row = dict(sent_ns=CLOCK(),request=request)
        self.trail.append(row)
        data = (encode(request)+'\n').encode()
        check(len(data) <= BOUND, 'frame')
        self.pipe.stdin.write(data)
        self.pipe.stdin.flush()
        result = self.read()
        row.update(reply=result,received_ns=CLOCK())
        if result.get('event') == 'closed':
            self.live = False
            raise Denied(result.get('reason') or 'retired')
        check(result['event']==event, 'protocol')
        limits(self.limit)
        return result

    def begin(self,packet):
        v = self.read()
        self.trace['hello'] = v
        check(v==dict(event='ready',boot=v['boot'],binary=self.binary,version=VERSION,
              plan=PLAN,profile=self.profile,reference=plan.SUPERVISOR)
              and len(v['boot'])==64,'protocol')
        grant = prepare(v,packet,self.trace['first'],self.trace['origin'],self.trace['first_ns'],CLOCK())
        key = grant['binding']['permission']
        claim = self.exchange(grant,'admit')
        check(claim['key']==key and CLOCK()<claim['until']<=CLOCK()+120*NS,'load deadline')
        self.key=key
        return claim['until']

    def attach(self,worker):
        owned(self.root,worker,self.profile)
        self.worker = worker
        self.trace['worker'] = worker.info
        ack = self.exchange(dict(key=self.key,worker=worker.info,port=worker.port),'attached')
        check(ack['pid']==worker.proc.pid,'ownership')
        self.live = True

    def active(self):
        return self.live and self.pipe.poll() is None and self.worker.proc.poll() is None and CLOCK()<self.limit

    def send(self,op,event,**fields):
        check(self.active(),'scope')
        owned(self.root,self.worker,self.profile)
        result = self.exchange(dict(key=self.key,command=dict(op=op,**fields)),event)
        check(self.trail[-1]['sent_ns']<=result['checked_ns']<=self.trail[-1]['received_ns'],'clock')
        return result

    def ask(self,gate,stage,body):
        check(gate.active() and len(gate.tools)==int(gate.delivered),'review delivery')
        delivery = ({k:gate.tools[0][k] for k in ('call_sha256','facts_sha256')}
                    if gate.delivered else None)
        permit = self.send('issue','dispatch',body=body,delivery=delivery)
        end = permit['until']
        turn = 'final' if gate.delivered else 'evidence' if gate.source else 'blind'
        check(permit['turn']==turn and body==permit['body'] and hashed(body)==permit['request']
              and end==min(stage,permit['issued_ns']+(180 if gate.delivered else 240)*NS),'protocol')
        with physical((end,stage)):
            row = dict(turn=turn, before=CLOCK(), ticket=permit['ticket'])
            self.trace['native'].append(row)
            result = self.worker.ask(permit['body'],limits(end),True)
            row.update(after=CLOCK(),event=result)
            check(result['request']==permit['request'] and result['bytes']==len(body.encode())
                  and result['response']==hashed(result['raw'])
                  and result['pid']==self.worker.proc.pid,'callback')
            text,call,usage = terminal(result['raw'])
            check(usage==result['usage'] and bool(call)==(turn=='evidence'),'review parser')
            proof = self.send('observe','observed',
                     result=dict(ticket=permit['ticket'], **{k:result[k] for k in CALLBACK}))
            check(proof['ticket']==permit['ticket'] and proof['response']==result['response']
                  and proof['payload']==(seal(call) if call else hashed(text.strip()))
                  and proof['until']==end,'receipt')
            row['released']=CLOCK()
        return result

    def stage(self,name,gate):
        record = dict(stage=name)
        self.trace['stages'].append(record)
        start = CLOCK()
        end = min(self.limit,start+360*NS)
        record['origin'] = start
        gate.active = lambda: self.active() and CLOCK()<end
        try:
            with until(end):
                control = self.send('stage','ready_stage',prompt=gate.prompt,start_ns=start)
                check(control['until']==end,'clock')
                answer = gate.run(self.root,lambda body:self.ask(gate,end,body),limits(end))
                record.update(result=answer,serialized=CLOCK())
                self.send('returned','serialized',answer=hashed(answer['answer']))
                record['received']=CLOCK()
                return answer
        finally:
            if 'received' not in record:
                record['partial'] = dict(events=gate.events,tools=gate.tools,methods=gate.methods,
                                         delivered=gate.delivered,exchange=gate.exchange)

    def close(self,receipt,responses):
        recorded=self.send('readback','recorded',record=seal(receipt),responses=responses)
        self.live=False
        check(recorded['record']==seal(receipt) and recorded['authority'] is False
              and self.read()==dict(event='closed',reason=None)
              and self.pipe.stdout.read(1)==b'' and self.pipe.wait(timeout=5)==0,'readback')


def run(root,data,trace):
    packet,profile = data['packet'],data['profile']
    source = decode(packet)['state']
    options = decode(packet)['questions']['choice']['criteria']
    check(hashed(packet)==plan.PACKET and hashed(source)==plan.SOURCE and profile in plan.PARAMS,'pair')
    trace.update(profile=profile,origin=CLOCK(),native=[],stages=[],at='prepare')
    outer=trace['origin']+1800*NS
    with until(trace['origin']+180*NS):
        inventory(root)
    with closing(Evidence()) as ledger:
        ledger.bind(FIRST_SCOPE,source)
        try:
            trace.update(at='first',prepared=CLOCK())
            votes=judges(root,packet,trace)
            replies=[trace['first']['model']['legs'][role]['result']['response'] for role in FIRST]
            with Review(root,trace,data['binary']) as c:
                trace.update(at='admit',controller=CLOCK())
                with until(min(outer,trace['origin']+180*NS)):
                    deadline=c.begin(packet)
                with closing_group(root,profile,c,trace,deadline):
                    trace['at']='blind'
                    isolated=c.stage('blind',blind(packet))
                    a=decode(isolated['answer'])
                    check(not isolated['delivered'] and len(isolated['events'])==1 and set(a)=={'choice'}
                          and a['choice'] in options,'blind answer')
                    trace['at']='investigation'
                    g=investigation(packet,votes,a['choice'],'budget')
                    review=c.stage('investigation',g)
                    check(review['delivered'] and len(review['events'])==2 and len(review['tools'])==1
                          and review['tools'][0]['facts_sha256']==hashed(g.source)
                          and decode(g.source)['original']==decode(source),'review delivery')
                    trace['at']='readback'
                    with until(outer):
                        answer=parse(review['answer'],options,stamp(source))
                        trail=[e['response'] for s in trace['stages'] for e in s['result']['events']]
                        check(len(trail)==3 and c.active(),'scope')
                        receipt=ledger.record(FIRST_SCOPE,packet,answer['choice'],plan.PACKET,replies+trail)
                        check(receipt['inserted'] and receipt['status']=='unresolved','receipt')
                        c.close(receipt,trail)
                        trace['output']=dict(receipt=receipt,answer=answer,
                            blind_consistent=receipt['proof']['exact']==a['choice'],
                            elapsed_ms=(CLOCK()-trace['origin'])/1e6)
                    trace['at']='cleanup'
        finally:
            ledger.revoke(FIRST_SCOPE)
            trace['revoked']=CLOCK()
    limits(outer)
    trace['at']='complete'


@contextmanager
def closing_group(root,profile,c,trace,deadline):
    trace.update(at='load',loading=CLOCK())
    server=None
    try:
        with until(deadline):
            server=launch(root,profile)
            c.attach(server)
            trace['attached']=CLOCK()
        yield
    finally:
        c.live=False
        if server is not None:
            server.close()
            check(server.proc.poll() is not None,'ownership')
            trace['unloaded']=CLOCK()


def main(root):
    check(os.getpid()==3 and os.getppid()==2 and socket.if_nameindex()==[(1,'lo')],'ownership')
    os.setpgid(0,0)
    data=decode(Path('/lab/material').read_bytes())
    trace=dict(begin=CLOCK())
    with Path('/results/measurement').open('x') as stream:
        try:
            run(root,data,trace)
        except Exception as exc:
            trace['reason']=reason(exc)
        trace['end']=CLOCK()
        print(encode(trace),file=stream,flush=True)


if __name__=='__main__':
    main(Path(sys.argv[1]))
