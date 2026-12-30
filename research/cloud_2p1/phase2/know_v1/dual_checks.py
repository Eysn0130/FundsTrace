"""Open arithmetic and publication controls. No application action or blind data."""
from argparse import ArgumentParser
from collections import Counter
import json
from random import Random
import sys

from .. import fresh
from ..engine import require
from ..fresh import binary, digest
from . import data, dual_inputs as books, dual_reader, dual_study, guard
from . import opening_history, opening_matrix_checks, opening_pair

OUTPUT = data.HERE/"dual_controls.json"


def checks():
    counts = Counter()
    seen = set()
    for seed in (310291,113381,7159):
        for kind in books.REGISTERED:
            text,expected = books.emit(Random(seed),kind,practice=True)
            require(text not in seen,"duplicate control")
            seen.add(text)
            finding = opening_pair.inspect(text.encode())
            route = "stock" if expected["baseline"] else ("opening" if expected["eligible"] else "hold")
            require(finding.route==route and finding.column==expected["column"], "control disposition")
            counts[route] += 1
            lines = [r.split(",") for r in text.splitlines()[1:]]
            require(all(r[0].startswith("2023-") for r in lines) and
                    len(lines)==(21 if kind=="nineteen" else 22) and
                    len({r[1] for r in lines})==(4 if kind=="four_values" else 5), "wrong floor")
            if route=="opening":
                proof = json.loads(finding.proof)
                require(proof["steps"]==20 and proof["amounts"]==5 and proof["rows"]==22
                        and proof["totals"]==expected["totals"],"wrong boundary proof")
                require(len(proof["signs"])==2 and len(proof["books"])==2 and
                        sorted(len(r["conflicts"]) for r in proof["signs"])==[0,2],"rival conflict count")
                disputed = [n for n,r in enumerate(lines,2) if r[2]!=r[7]]
                require(disputed==sorted(b["physical_rows"][0] for b in proof["books"]),
                        "both first movements required")
    require(counts==dict(stock=6,opening=12,hold=18),"incomplete public checks")
    public = dual_study.Study(True)
    new = dual_study.Study(False)
    require(public.root!=new.root and public.marker!=new.marker and public.start!=new.start
            and public.reference!=new.reference and public.scope!=new.scope and
            all(callable(fn) for fn in (public.verify,public.compare,opening_history.inventory,
                                        opening_history.history,dual_reader.measure)), "bad reader wiring")
    require(set(f.name for f in (public.plan,public.marker,public.metrics))==set(new.files)-set(public.files),
            "public reporting requirement")
    return dict(schema=dual_reader.PROFILE+"/controls",books=len(seen),outcomes=counts,
                matrix_denials=opening_matrix_checks.controls(),**dual_reader.FLAGS)


if __name__=="__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("--record",action="store_true")
    result = checks()
    if parser.parse_args().record:
        guard.record(OUTPUT,result)
    else:
        require(binary(result)==binary(guard.committed(OUTPUT)),"changed public controls")
    print("RESULT",digest(binary(result)))
