"""Publish the existing campaign receipts while retaining physical positions for trace targets.

This is an encoding and readback adapter. No new score, truth, trial, inference
or application write. The original verifier still consumes the original bytes.
"""
from argparse import ArgumentParser
from copy import deepcopy
import json

from .. import composition, fixtures, fresh, freeze, regression, results
from ..engine import require
from ..fresh import binary,digest
from . import data,guard

PUBLIC = data.HERE/"route_positions.json"
PHASE = data.HERE.parent
SCORES = PHASE/"regression.json"
SCHEMA = "ft2-physical-route-receipts/1"


def emitted(obj):
    return (json.dumps(obj,sort_keys=True,ensure_ascii=False,indent=2,allow_nan=False)+"\n").encode()


def location(ids,value,reverse):
    # Row 1 headings, row 2 opening posting, row 3 principal, then debits.
    require(len(ids)==len(set(ids)) and len(ids)>=2, "invalid observation census")
    if reverse:
        require(type(value) is int and 4<=value<=len(ids)+2, "unknown target row")
        return ids[value-3]
    require(type(value) is str and value in ids[1:], "unregistered debit")
    return ids.index(value)+3


def convert(original,*,reverse):
    batch = deepcopy(original)
    expected = freeze.checked()["groups"]
    books = fixtures.inputs()
    require(set(batch)==set(results.PARTS["routes"]),"wrong tracing groups")
    old,new = ("row","id") if reverse else ("id","row")
    for group,all_rows in batch.items():
        require(sorted(all_rows)==expected[group]["all"],"changed population")
        for key,record in all_rows.items():
            if record["status"]=="withheld":
                require(not set(record) & {"targets","selected"},"action on unresolved window")
                continue
            require(record["status"]=="supported","unknown status")
            origin = fixtures.carriers(group,books[group][key])
            require(record["sources"]==[digest(origin.bodies[0])]
                    and digest(binary([origin.ids,origin.manifest]))==record["manifest_sha256"],
                    "different physical origin")
            for target in record["targets"]:
                require(set(target)=={old,"amount","bounds"},"different transfer shape")
                target[new] = location(origin.ids,target.pop(old),reverse)
            positions = [t[new] for t in record["targets"]]
            selected = [location(origin.ids,s,reverse) for s in record["selected"]]
            require(len(positions)==len(set(positions)) and len(selected)==len(set(selected))
                    and set(selected)<=set(positions),"duplicate or excluded observation")
            record["selected"] = selected
    return batch


def encode(batch):
    results.validate("routes",batch)
    encoded = convert(batch,reverse=False)
    payload = dict(schema=SCHEMA,rows=encoded,canonical=digest(emitted(batch)),synthetic_only=True,
                   production=False,activation=False)
    require(binary(decode(payload))==binary(batch),"non-reversible route receipt")
    return payload


def decode(payload):
    require(set(payload)=={"schema","rows","canonical","synthetic_only","production","activation"}
            and payload["schema"]==SCHEMA and payload["synthetic_only"] is True
            and payload["production"] is payload["activation"] is False,"unregistered publication")
    batch = convert(payload["rows"],reverse=True)
    require(digest(emitted(batch))==payload["canonical"],"changed route receipt")
    results.validate("routes",batch)
    return batch


def save(path,content):
    require(path in {PHASE/"issuer.json",PHASE/"routes.json",PUBLIC,SCORES}
            and path.resolve()==path and not path.is_symlink(),"wrong destination")
    if not path.exists():
        with path.open("xb") as f:
            f.write(content)
    require(path.read_bytes()==content,"existing receipt differs")


def read(folder,*,record=False):
    mode,batch,last = regression.local(folder)
    require((folder/"verified.json").read_bytes()==binary(batch),"noncanonical store")
    numbers = regression.verified(mode,batch,last)
    path = PHASE/(mode+".json")
    published = emitted(batch)
    if record and mode in {"issuer","routes"}:
        if mode=="routes":
            packed = encode(batch)
            save(PUBLIC,binary(packed))
        save(path,published)
    if path.exists():
        require(path.read_bytes()==published,"different application publication")
    return mode,dict(measures=numbers,canonical=digest(published),source=digest(binary(batch)),
                     final=last)


def check():
    doc = json.loads(SCORES.read_bytes())
    require(SCORES.read_bytes()==emitted(doc) and set(doc["final_reopen"])==set(results.PARTS),
            "noncanonical summary or missing final stage")
    require(set(doc)=={"original","dispositions","receipts_sha256","final_reopen","units"} and
            doc["units"]=="whole column, payment group, allocation window","different comparison units")
    restored = decode(guard.committed(PUBLIC))
    counts = {}
    checks = {}
    for mode in results.PARTS:
        path = PHASE/(mode+".json")
        raw = emitted(restored) if mode=="routes" else path.read_bytes()
        checks[mode] = digest(raw)
        require(checks[mode]==doc["receipts_sha256"][mode],"publication changed")
        if path.exists():
            require(path.read_bytes()==raw,"different local application")
        counts[mode] = regression.verified(mode,json.loads(raw),doc["final_reopen"][mode])
    counts["total"] = {k:sum(entry[k] for entry in counts.values()) for k in counts["columns"]}
    require(binary(counts)==binary(doc["dispositions"]) and checks==doc["receipts_sha256"]
            and freeze.checked()["sha256"]==doc["original"] and counts["total"]["positions"]==127
            and counts["total"]["priorities"]==33,"different regression or denominators")
    if (PHASE/"routes.json").is_file():
        require(binary(regression.report(doc["final_reopen"]))==binary(doc),"original score disagrees")
    return counts


def assemble(folders):
    sealed = {}
    for mode,folder in zip(results.PARTS,folders,strict=True):
        actual,summary = read(folder)
        require(mode==actual,"wrong application store")
        sealed[mode] = summary["final"]
    report = regression.report(sealed)
    save(SCORES,emitted(report))
    return check()


def verify_coordinate_inputs():
    """Public carriers only. No application state is constructed."""
    books = fixtures.inputs()
    accepted = refused = windows = unencodable = 0
    for group in results.PARTS["routes"]:
        for key,case in books[group].items():
            book = fixtures.carriers(group,case)
            ids = book.ids
            windows += 1
            if len(set(ids))!=len(ids) or len(ids)<2:
                require(key in freeze.checked()["groups"][group]["withheld"],"unsupported coordinate omission")
                try:
                    location(ids,4,True)
                except ValueError:
                    unencodable += 1
                    continue
                raise ValueError("invented debit")
            for i,value in enumerate(ids[1:],4):
                require(location(ids,value,False)==i and location(ids,i,True)==value,"incorrect physical mapping")
                accepted += 1
            for attempt,reverse in ((ids[0],False),(1,True),(2,True),(3,True),(True,True),
                                    (len(ids)+3,True),(4.0,True),("4",True)):
                try:
                    location(ids,attempt,reverse)
                except ValueError:
                    refused += 1
                    continue
                raise ValueError("invalid target admitted")
    require(windows==47 and refused==8*(windows-unencodable),"lost public window")
    return dict(windows=windows,debits=accepted,refusals=refused,unencodable=unencodable)


def main():
    cli = ArgumentParser()
    choice = cli.add_mutually_exclusive_group()
    choice.add_argument("--store")
    choice.add_argument("--assemble",nargs=3)
    choice.add_argument("--coordinates",action="store_true")
    choice.add_argument("--restore",action="store_true")
    cli.add_argument("--record",action="store_true")
    args = cli.parse_args()
    require(not args.record or args.store,"missing verified store")
    if args.coordinates:
        result = verify_coordinate_inputs()
    elif args.store:
        mode,details = read(composition.RUNS/args.store,record=args.record)
        result = {mode:details}
    elif args.assemble:
        result = assemble([composition.RUNS/folder for folder in args.assemble])
    else:
        result = check()
        if args.restore:
            save(PHASE/"routes.json",emitted(decode(guard.committed(PUBLIC))))
            require(check()==result,"different local restoration")
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    main()
