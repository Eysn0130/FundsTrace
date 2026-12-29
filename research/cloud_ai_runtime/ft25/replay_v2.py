"""Run only the two named public native diagnostics. No trial selector or stored-answer path."""
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import socket
import sys

from research.cloud_2p1.phase2 import composition, observe
from research.cloud_2p1.phase2.engine import require

OUT=Path('/results')


from replay_v1 import samples, verify


def procedure_check():
    from app.services.decisions import procedures
    name='pair-correspondence'
    expected='87ea1412c726174e78e920fc3123eed14c552470e115b1727b01a40eeddbcd62'
    require(procedures.path(name)==Path('/lab/resources/review-skills')/name/'SKILL.md'
            and procedures.digest(name)==expected and procedures.DELIVERY=='host-inline-v1','procedure pin')
    body=procedures.block(name).encode('utf8')
    with (OUT/'procedure').open('x') as f:
        json.dump(dict(source=expected,block_sha256=sha256(body).hexdigest(),bytes=len(body),
                       delivery=procedures.DELIVERY),f,sort_keys=True)


def main(mode,order):
    require(socket.if_nameindex()==[(1,'lo')] and sys.version_info[:3]==(3,11,18)
            and sorted(order)==['issuer','window'] and mode in ('sources','registered','reference','pinned'),
            'private diagnostic only')
    inputs=json.loads((OUT/'sources').read_bytes())
    sys.path.insert(0,'/lab/tests')
    folder=composition.create()
    with composition.application(folder,policy='observe') as client:
        from research.cloud_2p1.phase2 import material
        from app.services.decisions import calibration, pair_group, trace_route
        require(not calibration.ENTRIES and not pair_group.MODEL_PATH and not trace_route.MODEL_PATH,
                'writable model paths')
        procedure_check()
        tasks=dict(samples(order,inputs))
        if mode=='sources':
            for key,data in tasks.items():
                with material.question(client,None,data) as q:
                    verify(q,inputs[key])
                    print(key,len(q.body),sha256(q.body).hexdigest())
            return inputs
        from research.cloud_2p1.phase2 import linux_review, linux_runtime, linux_pins
        from clock_v1 import Timeline
        require(json.loads(Path(linux_pins.__file__).with_suffix('.json').read_bytes())['server']==linux_pins.validate_llama(),
                'server pin')
        trace=Timeline(OUT,verify,inputs)
        trace.log("server_verified")
        host=linux_review.LinuxReview()
        trace.log("harness_verified")
        with ExitStack() as watcher,linux_runtime.engine(review_host=host) as runtime:
            require(runtime.status()['review']['state']=='ready','unverified review host')
            watcher.enter_context(trace.attach(runtime,host))
            if mode in ('reference','pinned'):
                from bridge_v2 import Controller
                watcher.enter_context(Controller(mode,trace,runtime,linux_pins).attach())
            for key,sample in tasks.items():
                with trace.work(key):
                    observe.register(runtime,client,folder,key,sample)
                    rec=json.loads((folder/('native-'+key+'.json')).read_bytes())
                    require(rec['request_sha256']==inputs[key]['request_sha256'] and
                            rec['sources']==sample.identity(),'missed admission')
        return dict(application=folder.name,inputs=inputs)


if __name__=='__main__':
    result=main(sys.argv[1],sys.argv[2:])
    with (OUT/'finish').open('x') as fp:
        json.dump(result,fp,sort_keys=True)
