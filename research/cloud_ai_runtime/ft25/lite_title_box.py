"""Launch a separate title-aware Lite exercise. Preserve all original probes."""
from pathlib import Path
import os
import re
import subprocess
import sys

import lite_box
from lite_box import (ADD, EMBED, HERE, LAB, P, PINNED, ROOT, SOURCE, UPSTREAM, bundle, capacity,
                      check, check_trees, decode, digest, encode, git, pressure, runtime_identity)
from title_guard import NATIVE

DRIVER = (*lite_box.DRIVER, 'title_guard.py', 'lite_title_trial.py')
APPROVED = '0cab0ee1871072a8968a0b4ad1c3e79aaea9c69b12095791578d98b0e78a1fb5'


def command(root, task, files, primary, engine):
    args = lite_box.command(root, task, files, primary, engine)
    check(args[-2:] == [HERE/'lite_trial.py', root], 'launcher changed')
    return [*args[:-2], HERE/'lite_title_trial.py', root]


def run(root, build, approval, name):
    check(build == 'build2' and approval == APPROVED and name == 'lite_title2', 'registered follow-up')
    check(root == root.resolve() and root.is_absolute() and not root.is_relative_to(ROOT)
          and re.fullmatch('lite_[a-z0-9_]{1,24}', name), 'location')
    check_trees()
    capacity(root, initial=True)
    check(not git('ls-files', '--others', '-i', '--exclude-standard', '--', 'app') and
          git('rev-parse', 'HEAD:app') == git('rev-parse', UPSTREAM+':app'), 'production drift')
    engine, layout = bundle(root/'kb', build, approval)
    primary = root/'target/release/ft-lab'
    check(digest(primary) == PINNED, 'M22 release')
    files = [P/x for x in LAB]+[HERE/x for x in ADD+DRIVER]
    observed = [*files, P/'kb_build.py', P/'kb_stage.py', HERE/'lite_box.py', Path(__file__)]
    check(not git('status', '--porcelain', '--', *[str(f.relative_to(ROOT)) for f in observed]),
          'uncommitted driver')
    task = root/'ft25'/name
    task.mkdir(mode=0o700)
    args = command(root, task, files, primary, engine)

    def versions():
        return {f.name: digest(f) for f in [*observed, primary]}

    report = dict(profile=NATIVE, name=name, source=SOURCE, approval=approval, runtime=layout,
                  code=versions(), app=git('rev-parse', UPSTREAM+':app'), checkout=git('rev-parse', 'HEAD'))
    before = pressure()
    try:
        with (task/'diagnostic').open('xb') as diag:
            result = subprocess.run(args, stdout=diag, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    env={}, timeout=1800)
        report['exit'] = result.returncode
    except subprocess.TimeoutExpired:
        report['exit'] = 'timeout'
        raise
    finally:
        report['pressure'] = {k: v-before[k] for k, v in pressure().items()}
        if (task/'meter').exists():
            report['meter'] = decode((task/'meter').read_bytes())
        if (task/'events').exists():
            report['events'] = digest(task/'events')
        report['unchanged'] = (report['code'] == versions() and runtime_identity(engine) == layout)
        with (task/'stamp').open('x') as f:
            print(encode(report), file=f)
    check(report['exit'] == report['meter']['exit'] == report['meter']['survivors'] ==
          report['pressure']['oom'] == report['pressure']['oom_kill'] == 0
          and report['unchanged'], 'unsettled engine observation')
    print(name, report['meter']['arm_wall_ms'])


if __name__ == '__main__':
    os.umask(0o077)
    run(Path(sys.argv[1]), *sys.argv[2:])
