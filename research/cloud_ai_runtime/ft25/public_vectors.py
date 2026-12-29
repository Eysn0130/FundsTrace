"""Independent byte and refusal readback. No business scoring or learning."""
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys

OWNER = '28e2b28148339d70232860e573f3d1ae88afb02c'
DOC = '1c943627a3d5b0b2245c2e944a20a059f2b95af41380a75bf7742210d91cb859'
SET = '46248827e35775e2e543dbd12601dc91e907b3f13190e4c08a995d12ae01c8c6'


def require(ok):
    if not ok:
        raise ValueError('public conformance mismatch')


def sha(b):
    return hashlib.sha256(b).hexdigest()


def encode(v, *, sort=False):
    return json.dumps(v, ensure_ascii=False, allow_nan=False, sort_keys=sort,
                      separators=(',', ':')).encode()


def apply_changes(base, edits):
    docs = base['documents'].copy()
    for doc, row, col, old, new in edits:
        require(row >= 1 and col >= 1 and 0 <= doc < len(docs))
        rows = list(csv.reader(io.StringIO(docs[doc]), strict=True))
        require(rows[row - 1][col - 1] == old)
        rows[row - 1][col - 1] = new
        stream = io.StringIO(newline='')
        csv.writer(stream, lineterminator='\n').writerows(rows)
        docs[doc] = stream.getvalue()
    return dict(base, documents=docs)


def execute(binary, folder):
    doc = folder / 'SEMANTICS.md'
    controls = folder / 'semantic_vectors.json'
    raw = controls.read_bytes()
    require(sha(doc.read_bytes()) == DOC and sha(raw) == SET)
    root = json.loads(raw)
    examples = root['examples']
    known = {v['kind']: v['expect'] for v in examples if not v['changes']
             and v['event'] == 'current' and v['expect']['answer']['status'] == 'supported'}
    require(set(known) == set(root['packets']))
    proofs = [sha(encode(v['expect'] if v['event'] == 'current' else known[v['kind']]))
              for v in examples]
    exe_sha = sha(binary.read_bytes())

    def run(data):
        return subprocess.run([binary, doc, controls], input=encode(data), capture_output=True,
                              env={}, timeout=15)

    # Confirm each late refusal actually went through the prior positive
    # readback. A bad digest must fail before the expected late event.
    cuts = ('current', 'withdraw_before_release', 'change_revision',
            'deadline_at_release', 'edition_expired')
    denied = 0
    for i, example in enumerate(examples):
        if example['event'] in cuts:
            changed = proofs.copy()
            changed[i] = sha(b'corrupted digest')
            wrong = run(changed)
            require(wrong.returncode != 0 and not wrong.stdout)
            denied += 1
    observed = run(proofs)
    require(observed.returncode == 0 and sha(binary.read_bytes()) == exe_sha)
    result = json.loads(observed.stdout)
    rows = result.pop('checks')
    require(len(rows) == 18 and result == dict(
        **{k: root[k] for k in ('schema', 'operator', 'evidence_revision')},
        synthetic_only=True, production=False, activation=False, vectors=SET, adoptions=0))
    refusals = []
    passthrough = []
    for spec, row, proof in zip(examples, rows, proofs, strict=True):
        kind = spec['kind']
        packet = apply_changes(root['packets'][kind], spec['changes'])
        source = sha(encode(packet, sort=True) + b'\n')
        docs = [sha(b.encode()) for b in packet['documents']]
        sent = spec['event'] == 'current'
        expected = spec['expect']
        denial = None if sent else expected['reason']
        require(row == dict(correlation_id=spec['correlation_id'], kind=kind, event=spec['event'],
                            source=source, documents=docs, delivered=sent,
                            reason=denial, evidence_sha256=proof if sent else None))
        if sent:
            passthrough.append(expected.get('reason', expected['answer']['status']))
        else:
            require(expected['answer'] == {'status': 'withheld'})
            refusals.append(denial)
    return dict(**result, owner=OWNER, contract=DOC, executable=exe_sha,
                readback_sha256=sha(observed.stdout), attempts=len(rows),
                changes=sum(len(e['changes']) for e in examples), tamper_rejected=denied,
                opaque_examples=passthrough, runtime_denials=refusals, score=None)


if __name__ == '__main__':
    print(json.dumps(execute(*map(Path, sys.argv[1:])), indent=2))
