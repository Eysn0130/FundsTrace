from argparse import ArgumentParser
import os
import subprocess
import sys

from .. import composition,fresh
from ..engine import require
from . import currency_business as run, data, guard

PUBLIC = data.HERE/"currency_cancel.json"


def main():
    os.umask(0o077)
    parser = ArgumentParser()
    parser.add_argument("--worker",nargs=2)
    parser.add_argument("--control",action="store_true")
    args = parser.parse_args()
    if args.worker:
        require(not args.control,"conflicting command")
        folder = composition.RUNS/args.worker[0]
        run.open_test(folder,args.worker[1])
        return
    require(args.control and not PUBLIC.exists(),"public practice only")
    folder = composition.create()
    print("control",folder.name,flush=True)
    for stage in ("first","last"):
        subprocess.run([sys.executable,"-B","-u","-m",__spec__.name,"--worker",folder.name,stage],check=True)
    record = fresh.read(folder/"final.json")
    require(record==dict(cases=2,refused=10,cold_empty=2,acknowledged=1,retired=1),"incomplete control")
    print("cancel",guard.record(PUBLIC,dict(schema="ft2-currency-cancel/1",synthetic_only=True,
                    activation=False,production=False,financial_credit=0,**record)))


if __name__=="__main__":
    main()
