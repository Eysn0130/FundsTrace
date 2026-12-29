"""Private mixed-workload boundary between two independent application leases.

A foreground arrival cannot cancel or renew either decision. The trusted
holder yields at most once, after the single lease closes and before the
paired lease request, in a fresh synthetic app with no other consumers.
"""
from contextlib import contextmanager
import json
from pathlib import Path
from time import monotonic_ns,sleep

from clock_v1 import replace,digest

OUT=Path('/results')
WAVE_NS=480*10**9  # two distinct foreground turns, 240 s each


def require(ok,why):
    if not ok:
        raise ValueError(why)


def accept(raw,ticket,arrived,release,now,active,empty):
    require(type(raw) is bytes and len(raw)<1024,'resume size')
    ready=json.loads(raw)
    require(isinstance(ready,dict) and set(ready)=={'ticket','completed','finished'}
            and json.dumps(ready,sort_keys=True,separators=(',',':')).encode()==raw
            and ready['ticket']==ticket and ready['completed'] is True
            and type(ready['finished']) is int
            and 0<arrived<release<ready['finished']<=now<arrived+WAVE_NS
            and active and empty,'expired or stale')


def write(path,record):
    raw=json.dumps(record,sort_keys=True,separators=(',',':')).encode()
    require(not path.exists(),'duplicate message')
    draft=path.with_suffix('.tmp')
    with draft.open('xb') as f:
        f.write(raw)
    path.hardlink_to(draft)  # exclusive publish, never overwrite an existing release
    draft.unlink()
    return digest(raw)


@contextmanager
def wave(rt,trace,case):
    from research.cloud_2p1.phase2 import measure
    observe=measure.observe
    arrived=0
    end=None
    def waiting(runtime,question,arm):
        nonlocal arrived,end
        if trace.key!=case:
            return observe(runtime,question,arm)
        if arm=='single':
            require(not arrived,'first already running')
            arrived=monotonic_ns()
            trace.log('foreground_arrival')
            return observe(runtime,question,arm)
        require(arm=='two' and arrived and not end and rt is runtime and
                trace.provider is None and question.active(),'not a closed lease')
        with rt._state:
            require(rt._lease is None and not rt._front_active and not rt._front_loading,
                    'case busy')
            held=list(rt._processes.items())
        require(len(held)==1 and held[0][0]=='d1-2b','unexpected residency')
        rt._unload_idle()
        for role,worker in held:
            require(worker.popen.poll() is not None,'held worker')
            trace.log('stop',role=role,pid=worker.popen.pid,exit=worker.popen.poll())
        require(not rt._processes,'capacity')
        release=monotonic_ns()
        ticket=write(OUT/'released',dict(released=release,arrived=arrived,
                     case=case,request=digest(question.body)))
        trace.log('foreground_ready')
        signal=OUT/'resume'
        while not signal.exists():
            if monotonic_ns()>=arrived+WAVE_NS:
                raise TimeoutError('expired queued work')
            sleep(.10)
        require(signal.resolve()==signal and signal.stat().st_size<1024,'resume signal')
        now=monotonic_ns()
        accept(signal.read_bytes(),ticket,arrived,release,now,question.active(),not rt._processes)
        trace.log('foreground_released')
        end=now
        # The first grant has ended. The original issuer starts the independent
        # paired decision once. It alone sets every stage clock and tool grant.
        value=observe(runtime,question,arm)
        write(OUT/'wait',dict(arrived=arrived,release=release,reenter=end,returned=monotonic_ns()))
        return value
    with replace(measure,'observe',waiting):
        yield
    require(end is not None,'missing foreground wave')
