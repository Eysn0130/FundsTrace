"""Separate whole-millisecond launch contract. The outer nanosecond deadline stays binding."""
from qcpu_plan import ORDER, BASE, check, pin, register

STARTUP='21914b02112474c6b39024ad79c3cc96ebd75f8bd0cbf2ebb18b0e15744d0410'
PARENT='2fb8f77ffa451ba368aa229dad71468f171f503f2ae0d2c6ffb315b8af266199'
REGISTERED='68a00f7cf1dc9076f8cf01e4dbc7b0e8d193a314ffd2f312b71caac52c310d43'
CONTROL='ead0662969a3a9d92343cb7fd279650a1e4cd099c97739085f6a5d54c8957b93'
STUDY='ft25-qwen-launch-ms/1'
MS=1_000_000


def whole(remaining_ns):
    check(type(remaining_ns) is int and MS<=remaining_ns<=360000*MS,'deadline')
    return remaining_ns//MS


def registration():
    check(pin(register())==REGISTERED,'different design')
    return dict(schema=STUDY,parent=PARENT,startup=STARTUP,original_plan=REGISTERED,
                change='remaining_ns_floor_ms',order=ORDER,comparisons=BASE,offers=16,
                versioned=True,retries=0,replace=False,selection='original_rule_on_new_series_only',
                adoption_authority=False)


def check_startup(data):
    from pathlib import Path
    import qcpu_startup as cli
    import qcpu_first_failure as first
    from qcpu_plan import HARNESS,NODE
    from recovery_public import match
    first.public()
    check(first.RESULT==PARENT,'earlier failures')
    match(data['spec'],dict(schema='ft25-qwen-startup/1',plan=REGISTERED,node=NODE,harness=HARNESS,
          revision=first.REV,sources=cli.inputs(),controller=CONTROL,
          values=['359000','359000.0','359000.5','359999.0']+['359999.0','359000.5','359000.0','359000']))
    check(cli.sha(Path(cli.__file__).read_bytes())==CONTROL,'controller')
    for value,row in zip(data['spec']['values'],data['controls'],strict=True):
        failed=value=='359000.5'
        match(row,dict(ms=value,exchanges=4,status='cli_exit' if failed else 'first_chat_blocked',
                       exit=1 if failed else None,markers=['timeoutms'] if failed else None))
    match([data['model_calls'],data['tool_calls'],data['authority']],[0,0,False])
    return dict(whole_to_boundary=6,fractional_exits=2,offers=8,model_calls=0,tool_calls=0,
                registration=pin(registration()))


def read():
    from qcpu_plan import P,digest
    import json
    raw=(P/'evidence/ft25_qcpu_startup.json').read_bytes()
    check(digest(raw)==STARTUP,'receipt')
    value=json.loads(raw)
    check(pin(value)==STARTUP,'canonical')
    return value


if __name__=='__main__':
    from qcpu_plan import encode
    print(encode(check_startup(read())))
