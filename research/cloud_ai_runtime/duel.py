"""Matched single-slot Qwen diagnostic. The alternate never receives a Rust worker lease."""
from contextlib import closing
import os
import resource
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from harness import inventory
from worker import CLOCK,QWEN,Server,check,decode,encode,sha,stage,owner,usage,death_signal
from workloads import blind,foreground,DOCS

SOURCE='a542e96c6b4cad8965abea59b962f86bd39a7645'


class Foreign:
    # Use the same strict HTTP parser, template accounting and tool checks.
    role=QWEN
    http=Server.http
    preflight=Server.preflight
    ask=Server.ask
    close=Server.close

    def __init__(self,root):
        check(socket.if_nameindex()==[(1,'lo')],'namespace required')
        start=CLOCK()
        folder=root/'upstream/ik-build'
        exe=folder/'bin/llama-server'
        token=decode((folder/'server.json').read_bytes())
        check(token['source']==SOURCE,'source')
        stage.verify(exe,token['bytes'],token['sha256'])
        manifest=next(x for x in stage.manifest() if x['id']==QWEN)
        weight=root/(QWEN+'.gguf')
        stage.verify(weight,manifest['bytes'],manifest['sha256'])
        with socket.socket() as s:
            s.bind(('127.0.0.1',0))
            self.port=s.getsockname()[1]
        self.key=secrets.token_hex(32)
        password=Path('/tmp/ephemeral')
        with password.open('x') as f:
            print(self.key,file=f)
        args=['--alias',QWEN,'--threads','4','--threads-batch','4','--ctx-size','32768',
              '--parallel','1','--api-key-file',str(password),'--n-gpu-layers','0','--jinja',
              '--host','127.0.0.1','--webui','none','--no-slots','--cache-ram','0']
        launch=CLOCK()
        def limits(parent=os.getpid()):
            death_signal(parent)
            resource.setrlimit(resource.RLIMIT_CORE,(0,0))
            resource.setrlimit(resource.RLIMIT_AS,(13<<30,13<<30))
        self.proc=subprocess.Popen([exe,'-m',weight,'--port',str(self.port),*args],
            env={'OMP_NUM_THREADS':'4'},stdin=subprocess.DEVNULL,stdout=sys.stderr,
            preexec_fn=limits)
        try:
            while CLOCK()-launch<120_000_000_000:
                check(self.proc.poll() is None,'alternate exited')
                try:
                    with socket.create_connection(('127.0.0.1',self.port),timeout=.3):
                        pass
                    owner(self.proc.pid,self.port)
                    code,raw,_=self.http('/health',None,2)
                    if code==200:
                        break
                except OSError:
                    pass
                time.sleep(.04)
            else:
                raise TimeoutError('readiness')
            status,raw,_=self.http('/props',None,2)
            props=decode(raw)
            check(status==200 and props['model_alias']==QWEN and props['total_slots']==1
                  and props['default_generation_settings']['n_ctx']==32768,'slot or model')
            self.info=dict(pid=self.proc.pid,birth=Path(f'/proc/{self.proc.pid}/stat').read_text().split()[21],
                role=QWEN,weight=manifest['sha256'],server=token['sha256'],source=SOURCE,
                build='ik_llama.cpp',params=sha(encode(args).encode()),slots=1,context=32768,threads=4,
                verify_ms=(launch-start)/1e6,load_ms=(CLOCK()-launch)/1e6,peak_kib=usage(self.proc.pid))
        except BaseException:
            self.close()
            raise


def run(root,inputs,out,mode):
    check(socket.if_nameindex()==[(1,'lo')],'private network')
    check(mode in ('ik','b12548'),'trial')
    os.sched_setaffinity(0,sorted(os.sched_getaffinity(0))[:4])
    check(len(os.sched_getaffinity(0))==4,'cpu budget')
    inventory(root)
    packet=decode(Path(inputs).read_bytes())[0]
    with Path(out).open('x') as f:
        def save(**x):
            print(encode(x),file=f,flush=True)
        start=CLOCK()
        try:
            with closing(Foreign(root) if mode=='ik' else Server(root,QWEN)) as s:
                save(mode=mode,worker=s.info)
                for name,g,t in [('blind',blind(packet),360),('front',foreground(DOCS[0]),240)]:
                    before=CLOCK()
                    def ask(body):
                        remaining=t-(CLOCK()-before)/1e9
                        check(remaining>0,'turn budget')
                        res=s.ask(body,remaining,review=name=='blind')
                        check(res['usage']['prompt_tokens_details']['cached_tokens']==0,'unknown cache')
                        return res
                    result=g.run(root,ask,t)
                    check(result['methods'].count('tools/call')==int(name=='front'),'tool count')
                    save(phase=name,data=result)
            save(complete=True,wall_ms=(CLOCK()-start)/1e6)
        except Exception as e:
            save(complete=False,wall_ms=(CLOCK()-start)/1e6,error=str(e)[:150])
            raise


if __name__=='__main__':
    run(Path(sys.argv[1]),*sys.argv[2:])
