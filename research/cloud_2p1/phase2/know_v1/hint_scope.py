"""Public diagnostic using the real preview and region reader. No answer, adoption or model request."""
from argparse import ArgumentParser
import os

from .. import compare, composition, fresh, intake
from ..engine import require
from ..fresh import binary, digest, read, save
from . import data, flag_guard, flag_walk, guard, hint_inputs as source

REGISTRY = data.ROOT/"hint-scope-v1.json"
OUTPUT = data.HERE/"hint_scope.json"
REVIEWED = ("hint_inputs.py","hint_scope.py","HINT_SCOPE.md","flag_guard.py","flag_walk.py")


def declared():
    return dict(public=source.controls(),build=digest(binary(guard.build(REVIEWED))))


def enrolled():
    authority = read(REGISTRY)
    require(guard.committed(data.HERE/"runtime_decision.json",authority["revision"])["activation"] is False
            and fresh.git("merge-base",authority["revision"],"HEAD")==authority["revision"]
            and authority["checks"]==declared(),"changed diagnostic")
    folder = composition.RUNS/authority["application"]
    composition.check(folder)
    return folder


def alternate(value):
    require(value and isinstance(value,str),"missing binding")
    return ("0" if value[0]!="0" else "1") + value[1:]


def preview():
    """One original per new case, with no re-preview or source replacement."""
    from time import monotonic
    head = guard.public_head()
    require(not REGISTRY.exists() and not OUTPUT.exists(),"one public exercise")
    authority = declared()
    folder = composition.create()
    save(REGISTRY,dict(revision=head,checks=authority,application=folder.name))
    started = monotonic()
    with composition.application(folder,policy="observe") as client:
        from app import analysis_snapshot
        compare.authorization()
        for k in source.CASES:
            raw = source.fixture(k)
            source.verify(k,raw)
            case = intake.new_case(client)
            save(folder/(k+".start"),dict(source=digest(raw),case=case))
            view = intake.preview(client,case,raw,"deposit.csv")
            save(folder/(k+".ready"),dict(view=view,revision=analysis_snapshot.revision(case)))
            flag_walk.empty(client,case)
        compare.authorization()
    save(folder/"public-ready.json",dict(cases=list(source.CASES),elapsed_s=round(monotonic()-started,3)))
    print("RESULT registrations",len(source.CASES))


def review(client,case,view,revision,k):
    from app import analysis_snapshot, db
    from app.services import imports
    from app.services.decisions import import_queue as queue
    raw = source.fixture(k)
    independent = source.verify(k,raw)
    rows = flag_guard.read(raw)
    inputs = [tuple(r[c-1] for r in rows) for c in flag_guard.FLAGS]
    uid = view["import_id"]
    live = imports._session(case,uid)
    require(live["stage"]=="ready" and live["sha256"]==digest(raw)
            and int(live["case_id"])==case and analysis_snapshot.revision(case)==revision,
            "cold preview changed")
    with imports._source(live,snapshot=True) as stream:
        require(stream.read()==raw,"changed retained original")
    finding = flag_guard.inspect(raw)
    require((finding.reason=="eligible" and finding.column is not None and finding.column==independent["unique"])
            or (finding.column is None and finding.reason!="eligible"), "unjustified admission")
    layout = queue._layout(case,uid,view)
    tasks,_ = queue.plan(case,uid,view,layout=layout) if layout else ([],[])
    questions = [s for s in tasks if s[1][2] in ("C3","C8") and "direction" in s[3]["fields"]]
    info = dict(independent=independent,prior_guard=finding.reason,permitted=finding.column,
                direction_questions=len(questions),observed=False)
    if questions:
        scope = questions[0][3]
        binding = queue._region_binding(case,uid,scope)
        require(all(binding==queue._region_binding(case,uid,v[3]) for v in questions)
                and scope["header_row"]==1 and scope["source_sha256"]==digest(raw)
                and scope["region_last_row"]==len(rows)+1, "different public scope")
        grant = scope["preview_revision"]
        require(queue._live(case,uid,grant,digest(raw)) and not queue._live(case,uid,alternate(grant),digest(raw))
                and not queue._live(case,uid,grant,alternate(digest(raw))), "unbound authority")
        region = queue._whole_region(case,uid,scope)
        require(region and tuple(region.rows)==tuple(range(2,len(rows)+2)) and not region.outside and
                [tuple(region.cells[c]) for c in flag_guard.FLAGS]==inputs,"different physical cells")
        passed = [queue._direction_refusal(region,c,require_pair=True) is None for c in flag_guard.FLAGS]
        selected,_ = queue.balance_rule(region,scope["region_fields"],imports._table_profile(layout[0]))
        require(queue._live(case,uid,grant,digest(raw)) and analysis_snapshot.revision(case)==revision,
                "evidence changed during inspection")
        info.update(observed=True,negative_bindings=2,shape_passed=passed,
                    timed=region.timed,rule_direction=selected.get("direction"))
    flag_walk.empty(client,case)
    require(not db.q_raw("select 1 from import_source_operations where case_id=?",[case]) and
            not db.q_raw("select 1 from import_column_decisions where import_id=?",[uid]),
            "unexpected persisted action")
    return info


def inspect():
    folder = enrolled()
    require(read(folder/"public-ready.json")["cases"]==list(source.CASES),"incomplete preview exercise")
    rows,subjects,uploads = {},set(),set()
    with composition.application(folder,policy="observe") as client:
        from app.services.decisions import import_queue as queue
        compare.authorization()
        require(queue.REVIEW_MEASURED is False and queue.DIRECTION_HINT_VERSION
                and queue.THRESHOLD_BASIS=="suggestion_only_unmeasured","different policy")
        for name in source.CASES:
            mark = read(folder/(name+".start"))
            record = read(folder/(name+".ready"))
            view = record["view"]
            case = intake.case_id(mark["case"])
            require(case not in subjects and view["import_id"] not in uploads and
                    mark["source"]==digest(source.fixture(name)),"wrong registration")
            rows[name] = review(client,case,view,record["revision"],name)
            subjects.add(case)
            uploads.add(view["import_id"])
        compare.authorization()
    require(len(rows)==len(subjects)==len(uploads)==8,"incomplete public population")
    return dict(schema="ft25-public-hint-scope/1",checks=declared(),positions=rows,synthetic_only=True,
                production=False,activation=False,inference=False,model_answers=0,adoptions=0,financial_batches=0)


if __name__ == "__main__":
    os.umask(0o077)
    parser = ArgumentParser()
    parser.add_argument("action",choices=("preview","record","check"))
    args = parser.parse_args()
    if args.action=="preview":
        preview()
    else:
        head = guard.public_head()
        result = inspect()
        require(guard.public_head()==head,"changed publication")
        if args.action=="record":
            guard.record(OUTPUT,result)
        else:
            require(binary(guard.committed(OUTPUT,head))==binary(result),"unmatched public audit")
        print("RESULT",digest(binary(result)))
