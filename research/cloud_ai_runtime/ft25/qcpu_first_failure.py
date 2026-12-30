"""Read the frozen V10 startup failures. Never issue a command to a worker."""
from pathlib import Path
import sys

import qcpu_box as box
import qcpu_observe as obs
from qcpu_plan import P, ORDER, check, digest, encode, exact, old, pin
import qcpu_verify as audit
from qwen_profiles import METHODS
from recovery_public import match
from worker import FIRST, decode

REV = '7f23112d0ec2244d400a75e4a63bcdd14ab36f7e'
RESULT = '2fb8f77ffa451ba368aa229dad71468f171f503f2ae0d2c6ffb315b8af266199'


def first(row, master):
    match([row['at'],row['reason'],row['completed'],row['decision_status'],row['partial'],
           row['delivered_tools'],row['serialized_stages']],['blind','CLI failed',False,None,[],0,0])
    exact(row['worker'],row['profile'])
    a=row['first']
    match([a['disposition'],a['carried'],a['controllers_released']],['disagree','disagree',True])
    for role in FIRST:
        here=a['role_events'][role]
        prior=master['role_events'][role]
        match([here[k] for k in audit.FIRST_KEYS],[prior[k] for k in audit.FIRST_KEYS])
        match(here['output_tokens'],0)


def public():
    raw=(P/'evidence/ft25_qcpu.json').read_bytes()
    check(digest(raw)==RESULT,'failure record')
    data=decode(raw)
    audit.check_report(data,REV)
    match(data['follow_up']['profiles'],[])
    master=old('ft25_development_chain')['arms'][0]['first']
    for row in data['positions']:
        first(row,master)
    return data


def private(root,data):
    spec,records=box.series(root,REV)
    match(data['spec'],spec)
    packet=box.packet(root)
    for name,stamp,row in zip(ORDER,records,data['positions'],strict=True):
        match([row['position'],row['archive']],[name,pin(stamp)])
        raw=(box.folder(root)/name/'measurement').read_bytes()
        match(digest(raw),row['measurement'])
        t=decode(raw)
        archive=obs.Archive(t,packet)
        cmd,reply,_,_=archive.next('ready_stage','stage')
        stage,=t['stages']
        match(stage['stage'],'blind')
        match(cmd,dict(op='stage',prompt=obs.blind(packet).prompt,start_ns=stage['origin']))
        match(reply['until'],stage['origin']+360*obs.NS)
        partial=stage['partial']
        match([partial['methods'],partial['tools'],partial['events'],partial['delivered']],
              [METHODS,[],[],False])
        match([entry['path'] for entry in partial['exchange']],['/mcp']*len(METHODS))
        check(next(archive.trace,None) is None and next(archive.native,None) is None
              and archive.clock<t['unloaded']<=t['revoked']<=t['end']<reply['until'],
              'unexpected end')
    return dict(verified_positions=len(records),setup_exchanges=len(records)*len(METHODS),
                first_dispatches=0,diagnostic_available=False)


def report(data,root=None):
    rows=data['positions']
    meters=[r['meter'] for r in rows]
    return dict(revision=REV,receipt=RESULT,offers=len(rows),first_calls=2*len(rows),
                wall_ms=round(sum(m['arm_wall_ms'] for m in meters),6),
                cpu_s=round(sum(m['cpu_s'] for m in meters),6),
                pressure_events=sum(r['pressure']['max'] for r in rows),
                failures=len(rows),completed=0,correct_per_min=0,seconds_per_correct=None,
                business_verified=None,measured_financial_write=None,
                local=private(root,data) if root else None)


if __name__=='__main__':
    check(len(sys.argv) in (1,2),'arguments')
    print(encode(report(public(),Path(sys.argv[1]) if len(sys.argv)>1 else None)))
