"""Separate path ablation. Stabilize Cargo's virtual source root only."""
import argparse
import os
from pathlib import Path

import compiler_pair as pair
from compiler_pair import v1, v2


def libraries(out):
    files = (out / 'build/target/release/deps').glob('*.rlib')
    data = {p.name: v1.file(p) for p in files}
    v1.check(len(data) == 25, 'library count')
    return data


def compare(a, b):
    x, y = libraries(a), libraries(b)
    changed = sorted(n.split('-')[0] for n in x if x[n] != y.get(n))
    v1.check(set(changed) <= {'libft_lab', 'libft25_runtime'}, 'registry library drift')
    rel = 'build/target/release/ft25-runtime'
    return dict(libraries=len(x), changed=changed,
                byte_equal=(a / rel).read_bytes() == (b / rel).read_bytes())


def run(opts):
    previous = argparse.Namespace(**vars(opts))
    previous.output = opts.matrix
    previous.readback = True
    baseline = pair.run(previous)
    v1.check(v2.encode(baseline) == opts.receipts.read_bytes(), 'different comparison')
    peer = v1.inventory(opts.receipt, opts.source.resolve(), opts.adapter.resolve())
    inputs = v2.inputs(opts)
    system, _, env = pair.location(pair.ROOTS[1])
    _, repo, _ = pair.location(pair.ROOTS[0])
    block = dict(version=1, matrix=v1.file(opts.receipts), builds={})
    if not opts.readback:
        v1.check(opts.output.is_absolute() and opts.output == opts.output.resolve()
                 and not opts.output.is_relative_to(Path.cwd()) and
                 not opts.output.is_relative_to(opts.matrix), 'new external destination')
        opts.output.mkdir(mode=0o700)
    for tag in ('local', 'peer'):
        case = argparse.Namespace(**vars(opts))
        case.output = opts.output / tag
        spec = dict(inputs, mode='normalized', virtual_workdir=repo, build_environment=env)
        if tag == 'peer':
            case.toolchain = opts.matrix / 'toolchain'
            spec['toolchain'] = dict(inputs['toolchain'], **baseline['additional_toolchain'])
        if not opts.readback:
            v2.build(case, peer, spec, system)
        a, b = (opts.matrix / (tag + suffix) for suffix in ('_a', '_b'))
        block['builds'][tag] = dict(result=pair.record(case.output, spec),
                                    moved=compare(a, b), anchored=compare(a, case.output),
                                    source_only=compare(b, case.output))
    return block


if __name__ == '__main__':
    os.umask(0o077)
    p = v2.parser()
    for arg in ('previous', 'matrix', 'receipts'):
        p.add_argument('--' + arg, type=Path, required=True)
    p.add_argument('--readback', action='store_true')
    print(v2.encode(run(p.parse_args())).decode(), end='')
