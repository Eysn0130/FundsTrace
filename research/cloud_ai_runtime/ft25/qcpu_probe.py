"""Offline packaging check for a launch namespace. No packet, model or tool request."""
from pathlib import Path
import os
import subprocess
import sys

from lane_panel import HERE, room, write
from qcpu_plan import PARAMS, SUPERVISOR, check, encode
from worker import decode

# Use the actual mounts and guardian, replacing only the final guest invocation.
# Even a complete JSON object is unusable without its frame terminator.
CONTROL = r"""
from pathlib import Path
import os,socket,subprocess,sys
directory,root,entry,profile,binary,reference=sys.argv[1:]
sys.path.insert(0,directory)
if entry=='qcpu_live':
    import qcpu_live as guest
elif entry=='ground_live':
    import ground_live as guest
else:
    raise ValueError('entry')
from worker import check,decode,sha
from harness import inventory
check(os.getpid()==3 and os.getppid()==2 and socket.if_nameindex()==[(1,'lo')],'isolation')
os.setpgid(0,0)
r=Path(root)
inventory(r)
check(Path(guest.__file__)==Path(directory,entry+'.py'),'guest')
check(sha((r/'target/release/ft-lab').read_bytes())==reference,'reference')
check(not (Path(directory).parent/'evidence').exists() and not (r/'dev').exists(),'separation')
check(decode(Path('/lab/material').read_bytes())==dict(probe=True),'no request')
if profile=='resident':
    check(not guest.EXE.exists(),'unexpected worker')
else:
    check(sha(guest.EXE.read_bytes())==binary,'candidate')
    test=subprocess.run([guest.EXE,r,profile],env={},input=b'{}',capture_output=True,timeout=10)
    check(test.returncode==2 and test.stderr==b'','rejected')
    hello,end=map(decode,test.stdout.splitlines())
    check(hello['event']=='ready' and hello['profile']==profile and hello['binary']==binary
          and hello['reference']==reference and len(hello['boot'])==64,'launch')
    check(end==dict(event='closed',reason='frame'),'unexpected acceptance')
"""


def exercise(box,root,names):
    room(root)
    check(box.__name__ in ('qcpu_box','ground_box') and names and len(set(names))==len(names)
          and set(names)<=set(PARAMS)|({'resident'} if box.__name__=='ground_box' else set()),'plan')
    entry=box.__name__.removesuffix('_box')+'_live'
    box.identity(root,True)
    folder=root/'ft25'/('probe_'+entry)
    folder.mkdir(mode=0o700)
    material=folder/'probe'
    write(material,dict(probe=True))
    for profile in names:
        out=folder/profile
        out.mkdir(mode=0o700)
        args=box.isolate(root,profile,material,out)
        check(args[-2:]==[HERE/(entry+'.py'),root],'entry')
        args[-2:]=['-c',CONTROL,HERE,root,entry,profile,box.BINARY,SUPERVISOR]
        with (out/'diagnostic').open('xb') as stream:
            proc=subprocess.run(args,env={},stdin=subprocess.DEVNULL,stdout=stream,
                                stderr=subprocess.STDOUT,timeout=60)
        meter=decode((out/'meter').read_bytes())
        check(proc.returncode==meter['exit']==meter['immediate_survivors']==meter['survivors']==0
              and meter['sampled_servers_kib']==0,
              'isolation')
    return dict(guest=entry,profiles=names,rejected_frames=sum(k!='resident' for k in names),
                model_requests=0)


if __name__=='__main__':
    os.umask(0o077)
    import qcpu_box
    root,=sys.argv[1:]
    print(encode(exercise(qcpu_box,Path(root),list(qcpu_box.plan.PARAMS))))
