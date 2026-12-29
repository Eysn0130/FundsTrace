"""Run M22's real two-session local tool and citation test at a documented lease boundary."""
from pathlib import Path
import subprocess
import time

from lease_wave import WAVE_NS,write
from transport_v1 import PUBLISHED,check,decode,sha
import isolate


def join(root,out,mode,first,child):
    request=out/'released'
    while child.poll() is None and not request.exists():
        try:
            child.wait(.1)
        except subprocess.TimeoutExpired:
            pass
    check(child.poll() is None and request.exists() and request==request.resolve()
          and request.stat().st_size<512,'missing lease boundary')
    raw=request.read_bytes()
    event=decode(raw)
    at=time.monotonic_ns()
    check(event['case']==first and event['request']==PUBLISHED[first][1] and
          0<event['arrived']<event['released']<=at<event['arrived']+WAVE_NS,'wrong ticket')
    service=out.with_name(out.name+'_front')
    # An independently unshared network and PID tree, no access to the
    # application process, second-arm evidence, answers or history.
    stat=Path('/sys/fs/cgroup/memory.stat').read_text()
    memory={k:int(v) for k,v in map(str.split,stat.splitlines())}
    used=memory['anon']+memory['kernel']
    check(used<4*1024**3,'foreground capacity')
    isolate.run(root,service,'live',mode,'grounded','0')
    pin=decode((service/'pin').read_bytes())
    # No answer, label or correctness signal participates in scheduling.
    check(pin['meter']['survivors']==pin['meter']['exit']==0 and
          pin['args']==[mode,'grounded','0'] and pin['program']=='live' and
          pin['receipts']==sha((service/'receipts').read_bytes()),
          'unsettled foreground')
    finished=time.monotonic_ns()
    check(child.poll() is None and finished<event['arrived']+WAVE_NS,'expired workload')
    # The application sees no foreground model output, just a release.
    write(out/'resume',dict(ticket=sha(raw),completed=True,finished=finished))
    return dict(scheduled_at=at,charged_bytes=used,front=service.name,pin=sha((service/'pin').read_bytes()),
                foreground_complete=finished,receipt=sha((service/'receipts').read_bytes()))


def harness(root,out,mode,first,args,log):
    with subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,env={},stdin=subprocess.DEVNULL) as child:
        try:
            stamp=join(root,out,mode,first,child)
            check(child.wait(timeout=5400)==0,'review incomplete')
            return stamp
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=20)
