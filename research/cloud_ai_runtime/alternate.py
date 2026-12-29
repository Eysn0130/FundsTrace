"""Run one foreign CPU engine in a disposable namespace. No threshold or Rust credit."""
import hashlib
from pathlib import Path
import select
import subprocess
import sys
import tarfile
from ikbuild import private
import stage
from stage_challengers import IK,MRS
from worker import CLOCK,EMBED,QWEN,check,decode,encode,sha
from harness import inventory
from workloads import DOCS,blind,foreground,retrieve


def command(root,engine,role):
    check(role in (QWEN,EMBED),'role')
    folder=root/'upstream'
    manifest=next(x for x in stage.manifest() if x['id']==role)
    weight=root/(role+'.gguf')
    stage.verify(weight,manifest['bytes'],manifest['sha256'])
    base=Path(__file__).resolve().parent
    cmd=private()+['--ro-bind',weight,'/models/'+weight.name]
    if engine in ('mistral','mrs-unseeded','mrs-bf16','mrs-f16'):
        exe=folder/'mistralrs'
        stage.verify(folder/'mistral.tar.gz',36346799,MRS)
        with tarfile.open(folder/'mistral.tar.gz') as tf:
            check(exe.read_bytes()==tf.extractfile('mistralrs').read(),'binary changed')
        tag='mistral.rs v0.9.5 CPU'
    elif engine in ('ik','ik-no-cache'):
        exe=folder/'ik-build/bin/llama-server'
        token=decode((folder/'ik-build/server.json').read_bytes())
        check(token['source']==IK,'wrong source')
        stage.verify(exe,token['bytes'],token['sha256'])
        tag='ik_llama.cpp '+IK
    else:
        raise ValueError('engine')
    check(not exe.is_symlink(),'symlink')
    for file in ['alt_inside.py','worker.py','stage.py']:
        cmd.extend(['--ro-bind',base/file,'/'+file])
    cmd+=['--ro-bind',exe,'/server','--chdir','/tmp','/usr/bin/python3','-B','/alt_inside.py',engine,role]
    return cmd,dict(engine=tag,worker_sha=sha(exe.read_bytes()),weight=manifest['sha256'],role=role)


def trial(root,engine,role,inputs,path):
    if role==QWEN:
        inventory(root)
    packets=decode(Path(inputs).read_bytes())
    cmd,identity=command(root,engine,role)
    identity['startup']=engine
    with Path(path).open('x') as f, Path(str(path)+'.diagnostic').open('xb') as diagnostic:
        def log(**data):
            print(encode(data),file=f,flush=True)
        log(identity=identity)
        proc=subprocess.Popen(cmd,env={},stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=diagnostic)
        def read(timeout):
            check(select.select([proc.stdout],[],[],timeout)[0],'challenger timeout')
            line=proc.stdout.readline(32<<20)
            check(line.endswith(b'\n'),'challenger stopped')
            return decode(line)
        try:
            t=CLOCK()
            info=read(145)
            log(ready=info)
            check(len(info['models'])==1,'model registry')
            events=[]
            def ask(body):
                remaining=240-(CLOCK()-start)/1e9
                check(remaining>0,'deadline')
                proc.stdin.write((encode(dict(body=body,timeout=remaining))+'\n').encode())
                proc.stdin.flush()
                r=read(remaining)
                check(r['request']==sha(body.encode()) and r['response']==sha(r['raw'].encode())
                      and r['pid']==info['pid'],'provenance')
                events.append({k:v for k,v in r.items() if k!='raw'})
                log(wire=events[-1])
                check(r['status']==200,'incompatible HTTP '+str(r['status']))
                return r
            if role==EMBED:
                start=CLOCK()
                log(retrieval=retrieve(ask))
            else:
                for kind,g in [('blind',blind(packets[0])),('front',foreground(DOCS[0]))]:
                    start=CLOCK()
                    try:
                        result=g.run(root,ask,240)
                        log(stage=kind,result=result)
                    except Exception as e:
                        log(stage=kind,failure=str(e)[:128],methods=g.methods)
                        break
            log(elapsed_ms=(CLOCK()-t)/1e6)
        except Exception as exc:
            log(failure=str(exc)[:128])
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            log(exit=proc.returncode)


if __name__=='__main__':
    trial(Path(sys.argv[1]),*sys.argv[2:])
