"""Measure a private PID namespace only. Observation includes setup and cleanup."""
from pathlib import Path
import os
import resource
import socket
import subprocess
import sys
import time

from worker import CLOCK,check,encode


def pids():
    return {int(d.name) for d in Path('/proc').iterdir() if d.name.isdigit()}


def sample(peak,processes):
    total=anon=servers=0
    for pid in processes:
        try:
            lines=Path(f'/proc/{pid}/status').read_text().splitlines()
        except (FileNotFoundError,ProcessLookupError):
            continue
        fields={k:v.strip() for k,v in (line.split(':',1) for line in lines if ':' in line)}
        name=fields.get('Name','unavailable')
        kib=int(fields.get('VmRSS','0').split()[0])
        total+=kib
        anon+=int(fields.get('RssAnon','0').split()[0])
        if name=='llama-server':
            servers+=kib
        peak[name]=max(peak.get(name,0),kib)
    return total,anon,servers


def run():
    # Never scan a shared host. The launcher creates a new PID namespace.
    check(os.getpid()==2 and os.getppid()==1 and Path('/proc/1/comm').read_text().strip()=='bwrap'
          and socket.if_nameindex()==[(1,'lo')],'private guardian required')
    initial=pids()
    check(initial=={1,2},'foreign processes')
    peak={}
    count=rss=anon=native=0
    start=CLOCK()
    child=subprocess.Popen(['/usr/bin/python3','-B',*sys.argv[1:]],stdin=subprocess.DEVNULL)
    while child.poll() is None:
        a,b,c=sample(peak,pids()-initial)
        count+=1
        rss=max(rss,a)
        anon=max(anon,b)
        native=max(native,c)
        try:
            child.wait(.05)
        except subprocess.TimeoutExpired:
            continue
    elapsed=(CLOCK()-start)/1e6
    usage=resource.getrusage(resource.RUSAGE_CHILDREN)
    remaining=pids()-initial
    # The namespace guardian reaps orphans. Record any delayed cleanup.
    late=len(remaining)
    end=CLOCK()+1_000_000_000
    while remaining and CLOCK()<end:
        time.sleep(.01)
        remaining=pids()-initial
    stats=dict(arm_wall_ms=round(elapsed,3),exit=child.returncode,samples=count,
               sampled_tree_kib=rss,sampled_anon_kib=anon,sampled_servers_kib=native,
               individual_max_kib=peak,child_max_kib=usage.ru_maxrss,
               cpu_s=round(usage.ru_utime+usage.ru_stime,6),major_faults=usage.ru_majflt,
               immediate_survivors=late,survivors=len(remaining))
    with Path('/results/meter').open('x') as f:
        print(encode(stats),file=f)
    check(not remaining and child.returncode==0,'incomplete arm')


if __name__=='__main__':
    run()
