"""Unprivileged namespace entry point. Only the external collector knows truth."""
import os
from pathlib import Path
import socket
import sys
import control
import driver
from worker import check,encode

root=Path(sys.argv[1])
mode=sys.argv[2]
output=Path('/results/receipts')
check(socket.if_nameindex()==[(1,'lo')],'unexpected network')
check(not any(output.parent.iterdir()),'output contamination')
check(set(p.name for p in root.iterdir())==
      {'b12548','d1-2b.gguf','d3-nano.gguf','llama.tar.gz','target'},'ambient scratch')
check(set(p.name for p in Path(__file__).parent.iterdir())==
      {'control.py','driver.py','inside.py','worker.py','stage.py','meter.py'},'ambient lab sources')
check(os.getpid()!=1,'missing namespace guardian')
if mode=='control':
    control.run(root,'/packets',output)
elif mode=='probe':
    with driver.Client(root) as c:
        state=c.command('status')
        check(not state['workers'] and state['starts']==0,'unexpected workers')
        output.write_text(encode(state))
else:
    driver.run(root,'/packets',output,mode)
