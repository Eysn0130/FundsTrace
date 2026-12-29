"""Read-only M28 follow-up. Resolve the single omitted import in a separate namespace."""
from pathlib import Path
import runpy
import sys

from readback_v1 import check, encode, hex_digest, pin

SOURCE = Path(__file__).resolve().with_name('summary_v3.py')
M28_READER = 'ba8661b12182323fd54e03d981c32b13bf73d89b649a4bd4f9a85e13f162b9c7'


def run(root, name):
    check(SOURCE == SOURCE.resolve() and pin(SOURCE) == M28_READER, 'wrong M28 summary')
    # Execute the original file as a module, without calling its main routine.
    # Its own imports, worker checks, scoring calls and comparisons stay intact.
    reader = runpy.run_path(str(SOURCE), init_globals={'hex_digest': hex_digest})
    result = reader['run'](root, name)
    check(pin(SOURCE) == M28_READER, 'reader drift')
    return result


if __name__ == '__main__':
    print(encode(run(Path(sys.argv[1]), sys.argv[2])))
