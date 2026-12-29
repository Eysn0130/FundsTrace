"""V4-only observer for a fresh registered reference trial."""
from contextlib import contextmanager
import json
import sys

from clock_v1 import Timeline,replace
from framing_v4 import observe
from replay_v2 import OUT,main


if __name__=='__main__':
    if sys.argv[1]!='reference':
        raise ValueError('controller baseline')
    attach=Timeline.attach
    @contextmanager
    def join(trace,runtime,host):
        with attach(trace,runtime,host),observe(trace):
            yield
    with replace(Timeline,'attach',join):
        result=main('reference',sys.argv[2:])
    with (OUT/'finish').open('x') as fp:
        json.dump(result,fp,sort_keys=True)
