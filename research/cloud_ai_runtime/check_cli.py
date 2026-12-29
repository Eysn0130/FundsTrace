"""Exercise DSH up to dispatch, then deny. No model result is credited."""
import sys
from pathlib import Path
from harness import Gate,decode


class Denied(Exception):
    pass


def deny(body):
    print('model input checked',list(decode(body)),flush=True)
    raise Denied()


def check_cli(root):
    for source in (None,'R1'):
        gate=Gate('Read the authorized page.' if source else 'Check the supplied state.',source)
        try:
            gate.run(root,deny,60)
        except Denied:
            print(gate.methods)
        else:
            raise ValueError('unexpected CLI result')


if __name__=='__main__':
    check_cli(Path(sys.argv[1]))
