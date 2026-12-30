"""Isolated handshake and inheritance checks. There is no model input."""
from pathlib import Path
import os
import subprocess
import sys

import pin_panel as panel
import pin_plan as plan
from pin_plan import check, encode
from worker import decode


CONTROL=r"""
import os,subprocess,socket,sys
from pathlib import Path
directory,home,binary=sys.argv[1:]
sys.path.insert(0,directory)
import pin_live as live
import pin_plan as plan
from worker import check,decode
from lane_live import Pipe
root=Path(home)
check(os.getpid()==3 and os.getppid()==2 and socket.if_nameindex()==[(1,'lo')],'isolation')
check(not (root/'dev').exists() and not (plan.BASE/'evidence').exists(),'forbidden mounts')
check(decode(Path('/lab/material').read_bytes())==dict(probe=True),'material')
check(plan.pin(plan.contract())==live.CONTRACT,'registration')
r=subprocess.run([live.PIN,'probe'],env={},capture_output=True,timeout=20)
expected=[live.header(k) for k in plan.MASKS]+[dict(event='closed',reason=None)]
check(r.returncode==0 and not r.stderr and list(map(decode,r.stdout.splitlines()))==expected,'probe')
for k in plan.MASKS:
    with live.Placed(root,dict(policy=k,binary=binary,mode='two')) as child:
        child.hello()
        child.stop()
with Pipe(root,'two',plan.CANDIDATE) as prior:
    check('placement' not in prior.hello(),'prior')
    prior.stop()
wrong=subprocess.run([live.PIN,root,plan.BASE,'three','ambient'],env={},capture_output=True,timeout=5)
check(wrong.returncode==2 and decode(wrong.stdout)==dict(event='closed',reason='profile'),'profile')
"""


def probe(root):
    panel.room(root)
    panel.identity(root,True)
    work=root/'ft25'/'pin_probe'
    work.mkdir(mode=0o700)
    packet=work/'empty'
    out=work/'results'
    out.mkdir(mode=0o700)
    panel.write(packet,dict(probe=True))
    args=panel.isolate(root,packet,out,'far0')
    check(args[-2:]==[panel.HERE/'pin_live.py',root],'mounts')
    args[-2:]=['-c',CONTROL,panel.HERE,root,panel.BINARY]
    with (out/'diagnostic').open('xb') as log:
        proc=subprocess.run(args,env={},stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                            timeout=60)
    m=decode((out/'meter').read_bytes())
    check(proc.returncode==m['exit']==m['sampled_servers_kib']==m['immediate_survivors']==m['survivors']==0,
          'closure')
    return dict(ready=6,profile_rejected=1,policies=list(plan.MASKS),requests=0)


if __name__=='__main__':
    os.umask(0o077)
    arg,=sys.argv[1:]
    print(encode(probe(Path(arg))))
