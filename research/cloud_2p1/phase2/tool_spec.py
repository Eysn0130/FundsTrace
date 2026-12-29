"""Unscored direct contracts for real evidence tools, without inference or financial grants.

These are programmatic reads. Only the separate live wire can demonstrate that
a particular reviewer requested and received one of them.
"""
import sys

from . import composition, fresh, intake
from .engine import require


def denied(kind, action):
    try:
        action()
    except kind:
        return
    raise ValueError("unauthorized read")


def column(client):
    from app.services.decisions import evidence, evidence_import, import_queue as queue
    from . import fixtures, adversaries
    data, = fixtures.carriers("direction", adversaries.precise(503101)).bodies
    case = intake.new_case(client)
    view = intake.preview(client,case,data,"deposit.csv")
    uid = view["import_id"]
    layout = queue._layout(case, uid, view)
    plan, _ = queue.plan(case, uid, view, layout=layout)
    item, = [v for v in plan if v[1][2] == "C3" and "direction" in v[3]["fields"]]
    _, (member,header,_), columns, scope, _ = item
    binding = queue._region_binding(case, uid, scope)
    binding["columns"] = [3]
    last = binding["region_last_row"]
    require(last == 17 and max(scope["sample_rows"]) < last, "no held-out tail")
    balance = evidence_import.TOOLS["direction_balance"]
    require(evidence_import.TOOLS["column_profile"].run(binding, {"column":3}).text, "no profile")
    finding = balance.run(binding, {"column":3})
    require(finding.text and isinstance(finding.numbers,dict), "missing direction reading")
    for field, changed in (("source_sha256","0"*64), ("region_last_row",last-1), ("case_id",case+1)):
        denied(evidence.Unavailable, lambda: balance.run({**binding,field:changed},{"column":3}))

    def active(grant):
        if grant != binding or not queue._live(case, uid, binding["preview_revision"], binding["source_sha256"]):
            raise evidence.Unavailable("stale")

    cell = queue._column_tool(binding, {3}, active, layout[4][member, header], scope["sample_rows"])
    target = {"column":3,"row":last}
    got = cell.run(binding,target)
    exact = data.decode().splitlines()[-1].split(",")[2]
    require(isinstance(got,evidence.OriginalCells) and got.cited == ((member,1,3),(member,last,3))
            and exact in got.text and not got.truncated, "incomplete late cell")
    denied(evidence_import.ArgumentError,lambda: cell.run(binding,{**target,"row":last+1}))
    denied(evidence_import.ArgumentError,lambda: cell.run(binding,{**target,"column":4}))
    denied(evidence.Unavailable,lambda: cell.run({**binding,"case_id":case+1},target))
    print("column profile, whole balance, last original, wrong source, region, case and target passed", flush=True)


def query(scope, current, expected):
    from app.services import case_database_review as reader
    from app.services.decisions import evidence
    tools = reader.for_question(scope,current)
    schema, select = (tools[k] for k in (reader.SCHEMA_TOOL,reader.QUERY_TOOL))
    args = {"sql":"SELECT flow_no FROM ledger_rows ORDER BY flow_no"}
    require(select.run(scope,args).numbers.get("refused") == 1, "schema required")
    denied(evidence.Unavailable,lambda: schema.run({**scope,"case_id":scope["case_id"]+1},{}))
    require("ledger_rows" in schema.run(scope,{}).text, "missing schema")
    rows = select.run(scope,args)
    require(not rows.truncated and rows.numbers["rows"] == rows.numbers["listed"] == expected, "incomplete query")
    print("scoped schema and query",expected,"rows",flush=True)
    return lambda: schema.run(scope,{})


def verified(client, kind):
    from app import db, analysis_snapshot, mirror_pairs
    from app.services.decisions import evidence, evidence_pair, evidence_trace, trace_route
    from . import fixtures, adversaries, observe, material
    from .inventory import inventory,check_flows

    source = (fixtures.carriers("issuer",adversaries.wide(604727,4,2)[0])
              if kind == "issuer" else observe.development()["window"])
    case = intake.new_case(client)
    books = tuple(intake.register(client,case,raw,f"book{n}.csv",window=(kind=="window"))
                  for n,raw in enumerate(source.bodies))
    registered = inventory(case,books)
    if kind == "window":
        require(intake.automatic_owner(case,registered.cells[0,3][1]), "wrong tool scope")
    revision = analysis_snapshot.revision(case)

    def current():
        return revision == analysis_snapshot.revision(case) and registered == inventory(case,books)

    scope = dict(case_id=case,analysis_revision=revision)
    ids = [str(registered.by_position[p]) for p in sorted(registered.by_position)]
    if kind == "issuer":
        scope.update(member_ids=ids, group_key=mirror_pairs.group_key(ids), policy=mirror_pairs.POLICY)
        q = material._pair(case, books, current, revision, registered)
        originals = evidence_pair.TOOLS["compare_cells"]
        rival = evidence_pair.TOOLS["same_amount_rivals"]
        payer = next(i for i in range(1,len(ids)+1) if f"R{i}" not in q.targets)
        for code in q.targets:
            found = originals.run(scope, {"record":payer,"other":int(code[1:])})
            require(found.cited and not found.truncated, "two-sided cell comparison")
        deny = lambda: originals.run(scope,{"record":payer,"other":len(ids)+1})
        denied(evidence_pair.ArgumentError,deny)
        run = lambda: rival.run(scope,{"record":payer,"window":"3days"})
        group = run()
        require(all(f"R{i}" in group.text for i in range(1,len(ids)+1)) and not group.truncated,
                "incomplete rivals")
        require(q.coverage["rivals"] == len(ids)-1, "presentation lost rival")
    else:
        scope.update(anchor_id=ids[1], record_ids=ids[2:])
        q = material._window(case, books, current, revision, registered)
        table = check_flows(case,registered,"window")
        rows = [table[int(i)] for i in ids[1:]]
        def proof():
            if current():
                window = trace_route._originals(case,revision,rows)
                result, failure = trace_route._assess(case,window.rows,window.verdicts)
                return result,window,failure
        tool = evidence_trace.route_bounds(proof)
        run = lambda: tool.run(scope,{})
        result = run()
        require(result.cited and not result.truncated and result.numbers["listed"] ==
                result.numbers["outflows"] == q.coverage["targets"] == len(ids)-2, "incomplete route")
        denied(evidence_trace.ArgumentError,lambda: tool.run(scope,{"record":0}))
        for name in ("window_outflows","balance_recount"):
            require(evidence_trace.TOOLS[name].run(scope,{"window":"day"}).cited, "no window citations")
    print("material",kind,len(q.body),q.coverage,flush=True)
    later = query(scope,current,len(ids))
    require(q.active() and all(not db.q_raw(f"select 1 from {t} where case_id=?", [case])
            for t in ("mirror_decisions","trace_requests","trace_judgments")), "unexpected write")
    intake.checked(books[0].withdraw(client))
    for call in (run,later):
        denied(evidence.Unavailable,call)
    require(not q.active(), "obsolete question still active")
    print(kind,"real tools and stale-grant denial passed",flush=True)


if __name__ == "__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    folder = composition.create()
    print("live tool contracts",folder.name,flush=True)
    with composition.application(folder,policy="observe") as client:
        for kind in (sys.argv[1:] or ["column","window","issuer"]):
            require(kind in ("column","window","issuer"),"domain")
            print("start",kind,flush=True)
            if kind == "column":
                column(client)
            else:
                verified(client,kind)
