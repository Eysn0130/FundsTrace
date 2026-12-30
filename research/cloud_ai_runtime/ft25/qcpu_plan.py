"""V10 public design and prior controls. No labels or fixtures enter the benchmark from here."""
from hashlib import sha256
import json
from pathlib import Path

P = Path(__file__).resolve().parents[1]
M22 = '45d5ddae4a68d3425ce01b1b5a3a8c856db098af'
SUPERVISOR = '4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3'
PACKET = '2e15421af2a735a9007efcd3912f57b34af51ce9d8c9a96999a0bb802aa9d966'
SOURCE = '40bc7292dcd85241ebccdf3094bc442ce310fd91906b5a9d1eb79573d8228f04'
WEIGHT = '03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8'
NODE = 'a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01'
HARNESS = 'ec7a6f6499262e10e5b0358bb5e3d44a60c9ba446a55ef6e723e06967271bd17'
IK_RECEIPT = '321745ad657150734defdb82e81c1767944cd4b6212f823f4464e08fea49f690'
CLOSED = {
    'versions': '3a06cee8436ffb9d33dd51c4da42befe79ffb06070e4b36a96288435f2f6dfb1',
    'duels': '82f057c2b2dbd7b28518d54c270e491d118830f2b1e955260adc66341e912dc9',
    'ft25_qwen_profiles': '07f10419049405b771d5092ba06e4dd83177dd62e99f2cc434e55a93bb6e3a32',
    'ft25_development_chain': 'b759c80976221439e47cc48bbfb19936443db3d8d024ebcd28112d99b6f7ee3f',
}
SERVERS = {
    'b12548': ('b12548-f8caa5ea3',
               '522b326d16d96db471d5a9d511c7a4b43efa08ae49204205444e291080fd9720',
               'e98e27262d2406be5f0cd7681c7918ba143d1851feefc314dbbd9369aaf2dce4'),
    'b13368': ('b13368-7b923e60a',
               '83e9fb9dc312deff07f9fc13b8d1d1bba6c0f4831e0120f48ce020832ab2b006',
               '20bc773e5520fd593df1cd7f51d9845f4b7e565296fbda940db739727358ba83'),
    'ik': ('ik_llama.cpp',
           '54ab7c4b10ed9e738eba309a81f5fe4f2d7b319356b2d4b0db0c277384310106',
           'a542e96c6b4cad8965abea59b962f86bd39a7645'),
}
PARAMS = {
    'stock': '698c0b123e961b478698276920ab66e850d761beaf4a8afd540ac659be161882',
    'release': '698c0b123e961b478698276920ab66e850d761beaf4a8afd540ac659be161882',
    'ik': 'a33d325f708431d1727687609318e6381527c0c0aeeb1aec3880b3394a3bc975',
    'mmap': '37d0478394050f33d9b4c17a5f66d5e8366df8cf0fcb6d6407ac301625b5283b',
    'read': 'f23decdc58565eb6558fd7d4cbb8923fc12ce45bd0a568f46dd1793dc83a8382',
    'flash': 'e07122068f61e48438eedf94bcc91ec3135789eba24c4b150360ea9ba740f9fe',
    'q8': 'e8bfc7d8123dc851cd7080830b4cc8a460e6aa175e27fb155c8bbe2a87dc9b31',
    'q4': '772610f5a4bae455d00ccd3c7f0657a93cfb6d36db614647fb9707f91e34b5b5',
}
ORDER = [k+'_a' for k in PARAMS]+[k+'_b' for k in reversed(PARAMS)]
BASE = {k: ('flash' if k in ('q4','q8') else 'mmap' if k == 'read' else 'stock')
        for k in PARAMS if k != 'stock'}


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(raw):
    return sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, separators=(',',':'), ensure_ascii=False, allow_nan=False)


def pin(value):
    return digest((encode(value)+'\n').encode())


def old(name):
    raw = (P/'evidence'/(name+'.json')).read_bytes()
    check(digest(raw) == CLOSED[name], 'earlier evidence')
    return json.loads(raw)


def identity(profile):
    key = {'ik':'ik', 'release':'b13368'}.get(profile,'b12548')
    build,server,ref = SERVERS[key]
    kind = 'source' if key == 'ik' else 'archive'
    return dict(role='qwen35-9b', build=build, server=server, weight=WEIGHT, params=PARAMS[profile],
                threads=4, slots=1, context=32768, **{kind:ref})


def exact(worker, profile):
    check(type(worker) is dict and ('archive' if profile=='ik' else 'source') not in worker
          and all(type(worker.get(k)) is type(v) and worker[k]==v for k,v in identity(profile).items()),
          'worker drift')


def register():
    return dict(schema='ft25-qwen-cpu/1', order=ORDER, comparisons=BASE, original=CLOSED,
                reference=M22, supervisor=SUPERVISOR, harness=HARNESS, node=NODE, request=PACKET,
                source=SOURCE, ik_receipt=IK_RECEIPT, offers=16, retries=0, mode='serial',
                overall_s=1800, first_s=180, load_s=120, stage_s=360, http_s=[240,240,180],
                tool_limit=1, window=16384, threads=4, cache=False, synthetic_only=True,
                adoption_authority=False, workers={name:identity(name) for name in PARAMS})


def prior():
    chain = old('ft25_development_chain')
    m = chain['material']
    check((m['request'],m['source'],m['bytes']) == (PACKET,SOURCE,752)
          and chain['harness'] == HARNESS and chain['node'] == NODE, 'chain')
    check(len(chain['arms']) == 6, 'missing arms')
    for a in chain['arms']:
        check(a['code']['ft-lab'] == SUPERVISOR and a['first']['disposition'] == 'disagree'
              and a['decision_status'] == 'unresolved' and a['blind_consistent'] is True
              and a['final_consistent'] is True and len(a['blind']['native']) == 1
              and len(a['investigation']['native']) == 2 and len(a['investigation']['tools']) == 1,
              'chain history')
        exact(a['worker'],'stock')
    sweep = old('ft25_qwen_profiles')
    check(sweep['node'] == NODE and sweep['harness'] == HARNESS, 'CLI')
    observed = set()
    for t in sweep['sweeps'][0]['trials']:
        if t['profile'] in PARAMS:
            exact(t['worker'],t['profile'])
            observed.add(t['profile'])
    check(observed == set(PARAMS)-{'release','ik'}, 'profile history')
    variants = [t for t in old('versions')['trials'] if t['role'] == 'qwen35-9b']
    check([x['profile'] for x in variants] == ['stock','v1.2.0'], 'history order')
    for row,mode in zip(variants,('stock','release'),strict=True):
        exact(row['worker'],mode)
    duel = old('duels')
    check(duel['prompt_match'] and duel['same_answers'] and not duel['qualified'], 'previous status')
    for arm,mode in zip(duel['runs'], ('stock','ik','ik','stock'),strict=True):
        exact(arm['worker'],mode)
        check(arm['hits'] == [False,True], 'earlier outcomes')
    return dict(earlier_chain=6, profiles=len(PARAMS), earlier_duel=4, performance_credit=False)


if __name__ == '__main__':
    print(pin(register()), encode(prior()))
