"""Read a sealed V10.1 series. Preserve original stage clocks and every failed offer."""
from pathlib import Path
import sys

import qcpu_ms_box as box
import qcpu_plan as plan
from qcpu_clock import whole
from qcpu_observe import (METER, check, complete, decode, delta, encode, match, pin, prior,
                          reconcile, refused, select)


def clocks(t):
    out=[]
    for i,s in enumerate(t['stages']):
        if 'launch_ns' not in s:
            check('reason' in t and 'launch_ms' not in s and i==len(t['stages'])-1,'missing launch')
            break
        start,at=s['origin'],s['launch_ns']
        limit=min(t['origin']+1800*10**9,start+360*10**9)
        remaining=limit-at
        check(type(at) is int and start<at<t['end'],'launch time')
        match(s['launch_ms'],whole(remaining))
        methods=[x for x in t['dispatch'] if x['request'].get('command',{}).get('op')=='stage']
        method=methods[i]
        match(method['reply']['until'],limit)
        check(method['received_ns']<=at and
              (not s.get('serialized') or at<s['serialized']<limit),'launch order')
        out.append(dict(stage=s['stage'],remaining_ns=remaining,ms=s['launch_ms']))
    return out


def read(root,name,stamp,packet,proof):
    d=box.folder(root)/name
    meter=select(decode((d/'meter').read_bytes()),METER)
    raw=(d/'measurement').read_bytes()
    match(plan.digest(raw),stamp['measurement'])
    t=decode(raw)
    match(t['profile'],name[:-2])
    clock=delta(t['begin'],t['end'])
    check(clock<=meter['arm_wall_ms']+.001,'wall')
    base=dict(launches=clocks(t),position=name,profile=t['profile'],archive=pin(stamp),material=stamp['material'],
              measurement=stamp['measurement'],meter=meter,collection_ms=stamp['collection_ns']/1e6,
              host_ms=clock,pressure=select(stamp['pressure'],('max','oom','oom_kill')))
    if 'reason' in t:
        return dict(**base,**refused(t,packet))
    return dict(**base,completed=True,**complete(t,packet,proof))


def publish(root,revision):
    import qcpu_ms_verify as audit
    spec,records=box.series(root,revision)
    packets,labels,_=prior.freeze_check(root/'dev')
    material,proof=prior.original(packets[2],labels[2])
    match(material,plan.old('ft25_development_chain')['material'])
    match(reconcile(decode(packets[2])['state']),proof)
    positions=[read(root,name,r,packets[2],proof) for name,r in zip(plan.ORDER,records,strict=True)]
    report=dict(spec=spec,material=material,positions=positions,chain=pin(records[-1]),
                node=plan.NODE,harness=plan.HARNESS,original=plan.CLOSED)
    report.update(audit.recompute(report,revision))
    audit.verify(report,revision)
    return report


if __name__=='__main__':
    location,rev=sys.argv[1:]
    print(encode(publish(Path(location),rev)))
