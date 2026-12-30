"""Read only the M92 commitment, directory names and opaque stamp digests.

An observation of the boundary never authorizes running or revealing a panel.
"""
from hashlib import sha256
import json
from pathlib import Path
import sys


COMMITMENT = '4b1dae630f33cc236b03b61620ba60c7f5123db2bd778973516ba559fa7780f0'
SPEC = Path(__file__).resolve().parents[1]/'evidence/frozen.json'


def fingerprint(data):
    return sha256(data).hexdigest()


def boundary(raw, attempted, stamps, failures):
    if fingerprint(raw) != COMMITMENT:
        raise ValueError('wrong commitment')
    arms = json.loads(raw)['arms']
    names = [f'{i:02d}_{a["mode"]}' for i, a in enumerate(arms)]
    n = len(stamps)
    if (sorted(attempted) != names[:len(attempted)] or sorted(stamps) != names[:n]
            or len(attempted) not in (n, n+1)
            or any(x not in attempted[n:] for x in failures)):
        raise ValueError('out of order')
    digests = [stamps[x] for x in names[:n]]
    if any(len(d) != 64 or any(v not in '0123456789abcdef' for v in d) for d in digests):
        raise ValueError('digest')
    return dict(commitment=COMMITMENT, registered=len(arms), started=len(attempted), sealed=n,
                unsealed=len(attempted)-n, failed_markers=len(failures),
                stamps_sha256=fingerprint(''.join(digests).encode()),
                last_stamp=digests[-1] if digests else None, observed_outcomes=None)


def observe(root):
    store = root/'fresh'
    if root != root.resolve() or store != store.resolve() or not root.is_absolute():
        raise ValueError('store')
    raw = SPEC.read_bytes()
    for file in (root/'commitment.json', store/'spec'):
        if file.is_symlink() or file.read_bytes() != raw:
            raise ValueError('wrong campaign')
    attempted, failures, stamps = [], [], {}
    for path in store.iterdir():
        if path.is_symlink():
            raise ValueError('alias')
        if path.is_dir():
            attempted.append(path.name)
        elif path.suffix == '.pinned':
            if not path.is_file() or not 0 < path.stat().st_size <= 65536:
                raise ValueError('stamp')
            stamps[path.stem] = fingerprint(path.read_bytes())
        elif path.suffix == '.failed':
            failures.append(path.stem)
    return boundary(raw, attempted, stamps, failures)


if __name__ == '__main__':
    root, = sys.argv[1:]
    print(json.dumps(observe(Path(root)), separators=(',', ':')))
