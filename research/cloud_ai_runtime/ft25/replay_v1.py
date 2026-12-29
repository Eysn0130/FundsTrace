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


def samples(order,inputs):
    from research.cloud_2p1.phase2 import fixtures, fresh
    decks={'window':fixtures.challenges.window_deck,'issuer':fixtures.challenges.issuer_deck}
    for key in order:
        tasks,_=decks[key](seed=503174)
        for sample in tasks.values():
            f=fixtures.carriers(key,sample)
            if key=='window' and f.manifest!=f.ids:
                continue
            data=fresh.Sample(f.kind,f.bodies,f.ids,f.manifest)
            require(data.identity()==inputs[key]['sources'],'physical source or manifest changed')
            yield key,data
            break
        else:
            raise ValueError('no developer input')


def verify(q,entry):
    require(q.active() and q.abstain=='DEFER' and q.threshold==0.75 and len(q.body)==entry['request_bytes']
            and sha256(q.body).hexdigest()==entry['request_sha256']
            and q.presentation()==entry['presentation'],'different native question')


def main(mode,order):
    require(socket.if_nameindex()==[(1,'lo')] and sys.version_info[:3]==(3,11,18)
            and sorted(order)==['issuer','window'] and mode in ('sources','budget','native'),
            'private diagnostic only')
    inputs=json.loads((OUT/'sources').read_bytes())
    sys.path.insert(0,'/lab/tests')
    if mode=='budget':
        from research.cloud_2p1.phase2 import budget_spec
        budget_spec.main()
        return {'budget':True}
    folder=composition.create()
    with composition.application(folder,policy='observe') as client:
        from research.cloud_2p1.phase2 import material
        from app.services.decisions import calibration, pair_group, trace_route
        require(not calibration.ENTRIES and not pair_group.MODEL_PATH and not trace_route.MODEL_PATH,
                'writable model paths')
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
