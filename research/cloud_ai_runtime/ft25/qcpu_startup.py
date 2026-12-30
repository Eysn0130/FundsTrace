"""Observe only the first official CLI handoff. No native listener or grant."""
import os
from pathlib import Path
import socket
import subprocess
import sys

HERE=Path(__file__).resolve().parent
P=HERE.parent
ROOT=P.parents[1]
sys.path.insert(0,str(P))
from harness import Gate, PROFILE, box, inventory
from worker import check, decode, encode, sha

HOST='7f23112d0ec2244d400a75e4a63bcdd14ab36f7e'
PLAN='68a00f7cf1dc9076f8cf01e4dbc7b0e8d193a314ffd2f312b71caac52c310d43'
FILES=('harness.py','worker.py','stage.py','meter.py','cli_box.py')
CASES=(359,359.0,359.0005,359.999)
STEPS=CASES+CASES[::-1]
METHODS=['server/discover','initialize','notifications/initialized','tools/list']
WORDS=('integer','timeoutms','streamidletimeoutms','positive','number','invalid','failed','range')
LABEL='ft25-qwen-startup/1'


def markers(msg):
    text=msg['diagnostic'].lower()
    return [word for word in WORDS if word in text]


def ready(gate,body):
    class Boundary(Exception):
        pass

    def deny(_):
        raise Boundary
    try:
        gate.chat(body,deny)
    except Boundary:
        check(gate.answer is None and gate.pending is None and not gate.events
              and not gate.tools and not gate.delivered,'unexpected action')
        return
    raise ValueError('did not stop')


def step(root,seconds):
    """Send the original launch envelope. Stop on an exit or a checked chat opening."""
    ms=seconds*1000
    gate=Gate('Synthetic startup boundary',options=['A','B'])
    process=subprocess.Popen(box(root),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL,env={})
    try:
        def send(value):
            process.stdin.write((encode(value)+'\n').encode())
            process.stdin.flush()
        send(dict(prompt=gate.prompt,front=gate.front,ms=ms))
        for _ in range(12):
            data=process.stdout.readline(1 << 20)
            check(data.endswith(b'\n'),'startup record')
            msg=decode(data)
            if 'exit' in msg:
                check(type(msg['exit']) is int and msg['exit']!=0
                      and not msg['answer'] and process.wait(timeout=5)==0,'exit')
                status='cli_exit'
                exit_code=msg['exit']
                flags=markers(msg)
                break
            if msg['path']=='/mcp':
                x=decode(msg['body'])
                check(x['method'] in METHODS,'unexpected call')
                code,response=gate.mcp(x,msg['versions'])
                send(dict(status=code,mime='application/json',body=response))
                continue
            check(msg['path']=='/v1/chat/completions','unexpected path')
            ready(gate,msg['body'])
            status='first_chat_blocked'
            exit_code=flags=None
            break
        else:
            raise ValueError('no boundary')
        check(gate.methods==METHODS and not gate.tools,'setup')
        return dict(ms=encode(ms),exchanges=len(gate.methods),status=status,
                    exit=exit_code,markers=flags)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        process.stdin.close()
        process.stdout.close()


def probe(root,index):
    check(os.getpid()==3 and os.getppid()==2 and socket.if_nameindex()==[(1,'lo')],'namespace')
    check(not (P/'evidence').exists() and not list(root.glob('*.gguf'))
          and not (root/'dev').exists(),'unexpected data')
    result=step(root,STEPS[index])
    with Path('/results/result').open('x') as out:
        print(encode(result),file=out)


def inputs():
    from lane_panel import original
    sources={}
    for name in FILES:
        data=(P/name).read_bytes()
        check(original(HOST,P/name)==data,'source')
        sources[name]=sha(data)
    return sources


def launch(root,dest,index):
    node,dsh=inventory(root)
    args=['/usr/bin/bwrap','--unshare-all','--die-with-parent','--clearenv','--new-session',
          '--setenv','PATH','/usr/bin','--setenv','PYTHONPATH',str(P),
          '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
          '--proc','/proc','--dev','/dev','--tmpfs','/tmp']
    for f in (*(P/n for n in FILES),HERE/'qcpu_startup.py',node,dsh,root/'dsh.path',PROFILE.absolute()):
        check(f==f.resolve() and f.exists(),'mount')
        args.extend(['--ro-bind',f,f])
    args+=['--bind',dest,'/results','--chdir',ROOT,'/usr/bin/python3','-B',P/'meter.py',
           HERE/'qcpu_startup.py','probe',root,str(index)]
    with (dest/'diagnostic').open('xb') as log:
        subprocess.run(args,timeout=60,stdin=subprocess.DEVNULL,stdout=log,
                       stderr=subprocess.STDOUT,env={},check=True)


def series(root,key,run):
    from lane_panel import room, write
    from qcpu_plan import HARNESS,NODE
    room(root)
    check(key in ('start1','start2','start3'),'name')
    d=root/'ft25'/key
    check(d==d.resolve(),'folder')
    spec=dict(schema=LABEL,plan=PLAN,node=NODE,harness=HARNESS,revision=HOST,sources=inputs(),
              controller=sha(Path(__file__).read_bytes()),values=[encode(x*1000) for x in STEPS])
    if run:
        d.mkdir(mode=0o700)
        write(d/'inputs',spec)
    check((d/'inputs').read_bytes()==(encode(spec)+'\n').encode(),'different spec')
    rows=[]
    for index,value in enumerate(spec['values']):
        dest=d/str(index)
        if run:
            dest.mkdir(mode=0o700)
            launch(root,dest,index)
        record=decode((dest/'result').read_bytes())
        meter=decode((dest/'meter').read_bytes())
        check(meter['exit']==meter['survivors']==meter['sampled_servers_kib']==0
              and record['ms']==value and record['exchanges']==len(METHODS),'control')
        check(set(record)=={'ms','status','markers','exit','exchanges'},'record')
        if record['status']=='first_chat_blocked':
            check(record['exit'] is record['markers'] is None,'unexpected exit')
        else:
            check(record['status']=='cli_exit' and type(record['exit']) is int and record['exit']!=0
                  and record['markers']==[k for k in WORDS if k in record['markers']],'code')
        rows.append(record)
    return dict(spec=spec,controls=rows,model_calls=0,tool_calls=0,authority=False)


if __name__=='__main__':
    os.umask(0o077)
    op,store,entry=sys.argv[1:]
    if op=='probe':
        probe(Path(store),int(entry))
    else:
        check(op in ('run','read'),'command')
        print(encode(series(Path(store),entry,op=='run')))
