"""Inspect the frozen application and its three public development deliveries.
Static call sites and packet evidence are distinct from invocation and adoption.
"""
import ast
from argparse import ArgumentParser
import json

from .. import compare, fresh, observe, pilots, seal, transport
from ..engine import require
from ..fresh import binary,digest
from . import data,guard,timing

REPORT = data.HERE/"application_paths.json"
CALLS = {
    "decisions/queue": {
        "_run": "transaction lock valid_for evidence authorize adopt _record"},
    "decisions/card_queue": {
        "_answer": "first_answers first_agreement with_review _investigate investigation_gate",
        "_schedule": "lookup binding paused evidence", "apply_pair_rule":"adopt", "pairing":"adopt"},
    "decisions/pair_group": {"_ask":"originals _proof _schedule _undecided"},
    "decisions/trace_route": {
        "rule_result":"_proof", "revalidate":"_proof",
        "schedule":"rule_result _assess _read _review_material _schedule publish_route route_receipt"},
    "decisions/import_queue": {
        "_item":"_whole_column _whole_region _live proof _question _column_tool with_review",
        "apply_rules":"_admit_rules _whole_region", "_admit_rules":"transaction"},
    "import_column_apply": {"apply_sync":"_source _late _rows_changed _freeze transaction commit"},
    "import_column_decision": {"_verify_assessed":"_whole_region","_verify_rule":"_whole_region"},
    "desktop_model_trial": {
        "first_answers":"_first_packet _FirstGrant single_choice _transport_receipts active",
        "_request":"_checked_response"},
    "decisions/knowledge_review": {"offer":"bind","current":"bind","read":"search wiki_page"},
    "decisions/review": {"with_review":"first_review reviewable choice review_vote"},
    "official_review_gateway": {
        "_mcp_result":"_run mcp_product_tool", "_run":"_check_active _submit",
        "receipt":"_forwarding before_request verdict_digest"},
}
FLAGS = {
    "decisions/pair_group":{"MODEL_PATH":False},
    "decisions/trace_route":{"MODEL_PATH":False},
    "decisions/card_queue":{"PAIR_MODEL_PATH":False,"_THRESHOLD":0.75},
    "decisions/import_columns":{"THRESHOLD":0.75},
    "official_review_wire":{"DECISION_SECONDS":1800,"FIRST_SECONDS":180,"REVIEW_SECONDS":360,
                            "FINAL_SECONDS":180,"TURN_SECONDS":240,"CONTEXT":16384},
    "knowledge/__init__":{"ENTRY_OPEN":True},
}


def static():
    root = fresh.ROOT/"app"/"services"
    require(not fresh.git("diff","--name-only",timing.REVISION,"--","app") and
            not fresh.git("status","--porcelain","--","app"),"production drift")
    files = {}
    count = 0
    for name in sorted(set(CALLS)|set(FLAGS)|{"decisions/calibration"}):
        source = (root/(name+".py")).read_bytes()
        tree = ast.parse(source)
        names = {e.name:e for e in ast.walk(tree) if isinstance(e,ast.FunctionDef)}
        for fn,called in CALLS.get(name,{}).items():
            targets = {getattr(c.func,"attr",getattr(c.func,"id",None)) for c in ast.walk(names[fn])
                       if isinstance(c,ast.Call)}
            require(set(called.split())<=targets,"missing call site "+name+"."+fn)
            count += len(called.split())
        for key,expected in FLAGS.get(name,{}).items():
            definition, = [v for v in tree.body if isinstance(v,ast.Assign)
                            and any(isinstance(t,ast.Name) and t.id==key for t in v.targets)]
            require(binary(ast.literal_eval(definition.value))==binary(expected),"changed policy")
        if name=="decisions/calibration":
            entry, = [v for v in tree.body if isinstance(v,ast.AnnAssign) and v.target.id=="ENTRIES"]
            require(ast.unparse(entry.value)=="_table()","calibration changed")
        files[name] = digest(source)
    return dict(product=fresh.git("rev-parse","HEAD:app"),pins=files,call_sites=count,
                flags=FLAGS,authorization=compare.authorization(),calibration_entries=0)


def packet(sample,model):
    from app.services import desktop_model_trial as subject
    seal.check_model(model,sample)
    parsed = json.loads(model["request_json"],object_pairs_hook=subject._distinct_keys)
    expected = set(model["options"])
    require(set(parsed)=={"state","questions"} and set(parsed["questions"])=={"choice"}
            and set(parsed["questions"]["choice"])=={"type","instructions","criteria"}
            and set(parsed["questions"]["choice"]["criteria"])==expected,
            "unregistered first question")
    count = 0
    for arm in ("single","two"):
        current = model[arm]
        require(not current.get("failure") and
                tuple(sorted(current["first"]))==tuple(sorted(seal.ROLES[:1 if arm=="single" else 2])),
                "missing first response")
        for role,entry in current["first"].items():
            result = json.loads(entry["response_json"],object_pairs_hook=subject._distinct_keys)
            seal.response(model,role,entry)
            require(set(result)=={"model","usage","answers"} and set(result["answers"])=={"choice"}
                    and set(result["answers"]["choice"])=={"type","choice","confidence","probabilities"}
                    and set(result["answers"]["choice"]["probabilities"])==expected,
                    "new response fields require review")
            count += 1
    scope = model["presentation"]["coverage"]
    proof = dict(first_responses=count,first_request=model["request_sha256"],
                 bytes=model["request_bytes"],choices=len(expected),rows=scope["rows"],
                 independent_model_citation=False,authority=False)
    if sample.kind=="direction":
        proof.update(shown_rows=len(scope["shown"]),shown_columns=len(scope["shown_columns"]))
    elif sample.kind=="issuer":
        proof.update(rivals=scope["rivals"])
    else:
        require(sample.kind=="window","unsupported evidence")
        proof.update(targets=scope["targets"])
    return proof


def evidence():
    saved = transport.ARCHIVE.read_bytes()
    require(digest(saved)==timing.PIN,"different evidence")
    dev = observe.development()
    cases = json.loads(saved)["cases"]
    cases["direction"] = json.loads(pilots.PUBLIC.read_bytes())["current"]["direction"]
    require(set(cases)==set(fresh.POLICY),"missing public domain")
    rows = {kind:packet(dev[kind],model) for kind,model in cases.items()}
    return dict(schema="ft2-application-review/1",original=timing.REVISION,product=static(),
                packets=rows,pilot_sha256=digest(pilots.PUBLIC.read_bytes()),transport_sha256=timing.PIN,
                synthetic_only=True,production=False,activation=False,new_measurements=0)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--record",action="store_true")
    args = cli.parse_args()
    result = evidence()
    if args.record:
        guard.record(REPORT,result)
    if REPORT.exists():
        require(binary(result)==REPORT.read_bytes(),"different product or observation")
    print("verified",digest(binary(result)))
