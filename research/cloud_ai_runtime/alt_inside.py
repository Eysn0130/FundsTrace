"""Private, networkless challenger worker. Runs only the authenticated local test binary."""
import http.client
import os
from pathlib import Path
import resource
import secrets
import socket
import subprocess
import sys
import time

from worker import CLOCK,EMBED,QWEN,Server,check,decode,encode,owner,sha,usage,validate


def run(engine,role):
    check(socket.if_nameindex()==[(1,'lo')],'not isolated')
    os.sched_setaffinity(0,sorted(os.sched_getaffinity(0))[:4])
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    resource.setrlimit(resource.RLIMIT_AS,(13<<30,13<<30))
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        port=s.getsockname()[1]
    key=secrets.token_hex(32)
    weight='/models/'+role+'.gguf'
    ctx='32768' if role==QWEN else '8192'
    network=['--host','127.0.0.1','--port',str(port)]
    if engine in ('ik','ik-no-cache'):
        Path('/tmp/key').write_text(key+'\n')
        args=['/server','-m',weight,'--alias',role,'--threads','4','--ctx-size',ctx,
              '--parallel','1','--api-key-file','/tmp/key','--n-gpu-layers','0',*network]
        if engine=='ik-no-cache':
            args+=['--cache-ram','0']
        if role==EMBED:
            args+=['--embedding','--pooling','last','--batch-size','2048','--ubatch-size','2048']
        else:
            args+=['--jinja']
    else:
        check(engine in ('mistral','mrs-unseeded','mrs-bf16','mrs-f16'),'engine')
        args=['/server','serve','--cpu','--no-ui','--token-source','none','--max-seqs','1',
              '--prefix-cache-n','0','--seed','20261122',*network]
        if engine.startswith('mrs-'):
            del args[args.index('--seed'):args.index('--seed')+2]
        if engine in ('mrs-bf16','mrs-f16'):
            args+=['--dtype',engine[4:]]
        if role==EMBED:
            args+=['embedding','-m','/models','--max-model-len',ctx,'-f',Path(weight).name]
        else:
            args+=['--max-model-len',ctx,'-f',weight]
    env={'HOME':'/tmp','HF_HUB_OFFLINE':'1','RAYON_NUM_THREADS':'4','OMP_NUM_THREADS':'4',
         'TOKENIZERS_PARALLELISM':'false','LD_LIBRARY_PATH':'/libs'}
    t=CLOCK()
    proc=subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=sys.stderr,stderr=sys.stderr,env=env)
    def send(**data):
        print(encode(data),flush=True)
    # Use the standard private HTTP transport and PID check. Do not assign
    # the pinned worker identity to a challenger.
    class Transport:
        http=Server.http
    transport=Transport()
    transport.proc,transport.port,transport.key=proc,port,key
    try:
        while CLOCK()-t<120_000_000_000:
            check(proc.poll() is None,'process exit')
            try:
                with socket.create_connection(('127.0.0.1',port),timeout=.2):
                    pass
                owner(proc.pid,port)
                status,raw,_=transport.http('/v1/models',None,3)
                if status==200:
                    break
            except (OSError,http.client.HTTPException):
                pass
            time.sleep(.1)
        else:
            raise TimeoutError('not ready')
        models=[x['id'] for x in decode(raw)['data']]
        send(start_ms=(CLOCK()-t)/1e6,pid=proc.pid,models=models,peak_kib=usage(proc.pid),
             argv=sha(encode(['<port>' if x==str(port) else x for x in args]).encode()))
        for line in sys.stdin:
            req=decode(line)
            body=req['body']
            path=validate(role,body)
            begin=CLOCK()
            status,raw,first=transport.http(path,body.encode(),req['timeout'])
            end=CLOCK()
            send(status=status,request=sha(body.encode()),response=sha(raw),
                 bytes=len(body.encode()),raw=raw.decode(),ms=(end-begin)/1e6,
                 first_ms={k:(v-begin)/1e6 for k,v in first.items()},
                 start_ns=begin,end_ns=end,peak_kib=usage(proc.pid),pid=proc.pid)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__=='__main__':
    run(*sys.argv[1:])
