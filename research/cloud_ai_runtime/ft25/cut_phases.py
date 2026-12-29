"""Read timing for rejected v2 runs independently from the complete-stream path."""
from pathlib import Path
import sys

from crosscheck import compare, open_run, timing
from delivery_join import chain
from metrics import trial
from publish_cut import BASE, inspect, project
from readback_v1 import POST, check, decode, encode, pin
from rejected import run


def phases(root, name):
    original = run(root, name)
    public = project(original)
    path = BASE / ('ft25_' + name + '_cut.json')
    check(path.read_bytes() == (encode(public) + '\n').encode(), 'publication mismatch')
    inspect(public)
    trial(public)
    here = root / 'ft25' / name
    application = here / 'runs' / decode((here / 'finish').read_bytes())['application']
    timeline = list(map(decode, (here / 'timeline').read_bytes().splitlines()))
    controls = [arm + '_' + name[-2:] for arm in ('registered', 'reference')]
    other = {arm: open_run(root, arm)[0] for arm in controls}
    results = {}
    for kind, row in public['cases'].items():
        actual = decode((application / ('native-' + kind + '.json')).read_bytes())
        offered = actual['two']['review']['offered']
        comparisons = {}
        for arm in controls:
            before = other[arm][kind]
            check(offered == before['two']['review']['offered'], 'changed offer')
            comparison = compare(before, actual)
            comparisons[arm] = comparison
        report = timing([e for e in timeline if e['case'] == kind], row)
        posts = [e for e in row['two']['posts'] if e['path'] == POST]
        for chat, post in zip(report['chats'], posts, strict=True):
            response = post['response']
            check(chat['request'] == post['sha256'], 'timing request')
            if 'prefix_sha256' in response:
                check(not chat['complete'] and not chat['server_counters_present'] and
                      chat['response'] == response['prefix_sha256'], 'partial response')
                chat['prefix_sha256'] = chat.pop('response')
            else:
                check(chat['complete'] and chat['response'] == response['sha256'], 'return')
        results[kind] = dict(phases=report, comparisons=comparisons,
                            tool_chain_sha256=chain(row['two'], offered))
    return dict(receipt=pin(path), cases=results, eligible_for_speedup=False, adoptions=0)


if __name__ == '__main__':
    print(encode(phases(Path(sys.argv[1]), sys.argv[2])))
