"""Read only named, published aggregates in Git. No application, private run state or reference."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from itertools import pairwise
import json
from pathlib import Path
import subprocess

BASE = "bdb6ea4567e3e54f00f3291c40e76a43e4cfded3"
ORIGINAL = "53e757aacd565097c9736a8427621f932a6ffa74"
DEVELOPMENT = "684989fb989ea63aede81f09e6a9888ba464d489"
KNOW = "7e70bb56d8c77d9329e5509cff3c0906157506dd"
PLAN = "df0516b9877dcee17f0e53aeae8db27c18caaa48"
PUBLISHED = "d065ac1e8c9d4e86d9d9bdd2af6da4cf7dbca2ae"
ROOT = Path(__file__).resolve().parents[4]
SCOPE = "research/cloud_2p1/"
K = SCOPE+"phase2/know_v1/"
DOMAINS = ("direction","issuer","window")
ARMS = ("rules","single","two")


def need(condition):
    if not condition:
        raise ValueError("inconsistent public evidence")


def same(x,y):
    need(json.dumps(x,sort_keys=True,allow_nan=False)==json.dumps(y,sort_keys=True,allow_nan=False))


def expect(row,**values):
    same({k:row[k] for k in values},values)


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT)


def history():
    commits = (BASE,"3130f1a27ec6371ccc3d827d14c996c3d9bab79a",ORIGINAL,DEVELOPMENT,KNOW,PLAN,PUBLISHED,"HEAD")
    for a,b in pairwise(commits):
        need(git("merge-base",a,b).decode().strip()==a)
    need(int(git("rev-list","--count",BASE+".."+ORIGINAL))==48)
    changed = git("diff","--name-only","--no-renames",ORIGINAL,"HEAD").decode().splitlines()
    need(all(f==SCOPE+"PROGRESS.md" or f.startswith((SCOPE+"phase2/",SCOPE+"rust/")) for f in changed))


def document(path,pin=PLAN):
    body = git("cat-file","blob",pin+":"+path)
    need(body==git("cat-file","blob","HEAD:"+path))
    return body


def receipt(name,*,pin=PLAN):
    result = json.loads(document(K+name+".json",pin),parse_float=Decimal)
    if name not in ("timing","peer_reproduction","review","registry_controls"):
        expect(result,activation=False,production=False,synthetic_only=True)
    return result


def population(regression,read):
    """Recover each priority by set difference. A correct total with swapped identities must fail."""
    phase = SCOPE+"phase2/"
    frozen = json.loads(document(phase+"positions.json"))
    expect(frozen,parent=ORIGINAL,sha256=regression["original"],positions=127,priority=33)
    old = json.loads(document(SCOPE+"evidence.json",ORIGINAL),parse_float=Decimal)
    expected_groups = set()
    for area,main,extra in (("columns","import","direction"),("issuer","pair","issuer"),
                            ("routes","trace","window")):
        if area=="routes":
            packed = read("route_positions")
            need(packed["canonical"]==regression["receipts_sha256"][area])
            results = packed["rows"]
        else:
            raw = document(phase+area+".json")
            need(sha256(raw).hexdigest()==regression["receipts_sha256"][area])
            results = json.loads(raw,parse_float=Decimal)
        need(set(results)=={main,extra})
        prior = old["scores"][main]
        expanded = old["scores"]["additional_controls"][extra]
        old_proofs = prior["proof_only"]["candidate"]
        totals = Counter()
        for group,proof,base in ((main,old_proofs,prior["application_rules"]["ids"]),
                                 (extra,expanded["proof_only"],expanded["application_complete"])):
            expected_groups.add(group)
            inventory = frozen["groups"][group]
            achieved = results[group]
            need(set(base)<=set(proof)<=set(achieved))
            expect(inventory,all=sorted(achieved),baseline=sorted(set(base)),
                   priority=sorted(set(proof)-set(base)),withheld=sorted(set(achieved)-set(proof)))
            for key,record in achieved.items():
                expect(record,status="supported" if key in proof else "withheld")
            totals.update(positions=len(achieved),previously_complete=len(base),
                          new=len(inventory["priority"]),withheld=len(inventory["withheld"]),
                          correct_autonomous=len(proof))
        expect(regression["dispositions"][area],**totals)
    need(expected_groups==set(frozen["groups"]))


def original(read=receipt):
    regression = json.loads(document(SCOPE+"phase2/regression.json"))
    need(sha256(document(SCOPE+"evidence.json",ORIGINAL)).hexdigest()==regression["original"])
    population(regression,read)
    counts,withdrawn = Counter(),0
    for domain,n,base,gains in (("columns",36,0,14),("issuer",44,2,16),("routes",47,18,3)):
        row = regression["dispositions"][domain]
        expect(row,positions=n,application_cases=n,previously_complete=base,priorities=gains,new=gains,
               supported=base+gains,correct_autonomous=base+gains,incorrect_adoptions=0,
               supported_omissions=0,withheld=n-base-gains)
        counts.update(row)
        cold = regression["final_reopen"][domain]
        expect(cold,positions=n,cases=n,empty_graphs=n,inactive_grants=True,module=domain)
        need(len(set(cold["empty_tables"]))==8)
        withdrawn += cold["withdrawn"]
    same(counts,regression["dispositions"]["total"])
    expect(counts,positions=127,new=33,correct_autonomous=53,withheld=74,external_manifest_conflicts=18)
    need(withdrawn==147)
    windows = read("exposure")
    expect(windows["census"],windows=47,missing_only=17,repeated_instead=1,other_withheld=8,supported=21)
    expect(windows["priority"],windows=3,with_prior=3,subsets=21,unique=1,ambiguous=20,
           joint_max_below_sum=3,joint_min_above_sum=3,windows_with_unforced_match=3)
    units = read("unit_exposure")
    expect(units,unknown_currency_confirmed=False,all_currency_bindings_proven=False)
    expect(units["counts"],positions=44,unknown_unit_rows=4,unknown_unit_in_CNY=4,
           still_unbound_after_first=2,folded=18,folds_with_unknown=0)
    recovered = json.loads(document(SCOPE+"phase2/recovered.json"))
    expect(recovered,initial="importing_with_committed_receipt",rows=5)
    need(len(set(recovered["checks"]))==9 and {"same_attempt","stale_withdraw","cold_empty",
         "unchanged_monetary_records","original_preserved"}<=set(recovered["checks"]))
    tail = read("physical_tools")
    expect(tail,adoptions=0,inference=False)
    positions = tail["positions"]
    same([(x["first_difference"],x["selected"]) for x in positions],[(17,3),(17,8),(None,None)])
    for item in positions:
        expect(item,rows=16,sampled=3,withdrawn=True)


def fingerprint(name,pin=PLAN):
    return sha256(document(K+name+".json",pin)).hexdigest()


def public_review(read=receipt):
    packets = read("application_paths")
    transport = document(SCOPE+"phase2/transport.json",DEVELOPMENT)
    expect(packets,new_measurements=0,transport_sha256=sha256(transport).hexdigest())
    timing = read("timing")
    need(timing["source"]==DEVELOPMENT)
    for domain,size,chats,tools,elapsed in (("issuer",1968,4,2,"1802.88"),("window",1297,6,4,"1801.70")):
        packet = packets["packets"][domain]
        expect(packet,bytes=size,authority=False)
        case = timing["cases"][domain]
        expect(case,stage="native_http_timeout",terminal=False,credits=0,direct_evidence_reads=0,
               unique_requests=tools,unique_results=tools,blind_requested=True,last_forced=True)
        sends = case["requests"]
        need(case["elapsed_s"]==Decimal(elapsed) and len(sends)>2)
        need(sum("chat" in r["path"] for r in sends)==chats and sends[0]["worker"]!=sends[1]["worker"])
        for r in sends[:2]:
            expect(r,bytes=size,sha256=packet["first_request"])

    tested = read("attempt_checks")
    vectors = read("attempt_vectors")
    expect(tested,golden=fingerprint("attempt_vectors"),join_cases=len(vectors["join"]),
           business_revision="2ddc9b69273a8044fef76da60eebcf12917d9c4b",
           runtime_revisions=["b43dd0763fad026d248b213981d9e233587ad112",
                              "bf671882bfe05ed536364ad8b1a8793dc293a8b9"])
    same(tested["v1_cases"],{k:len(vectors["v1"]) for k in DOMAINS})
    need(sum(tested["denials"].values())==582)
    aliases,attempts,chains,archives = set(),set(),set(),{}
    observations = tested["observations"]
    for row in observations:
        order = row["name"].removeprefix("reference_")
        domain = row["kind"]
        packet = packets["packets"][domain]
        expect(row,arm="two",revision="9e08472a3ef4fde3678d97d568b40ffef2abcd27",
               request_sha256=packet["first_request"],request_bytes=packet["bytes"],
               recorded_adoptions=0,measured_financial_write=None)
        need(order in ("ab","ba") and domain in ("issuer","window"))
        same(row["order"],["window","issuer"] if order=="ab" else ["issuer","window"])
        need(archives.setdefault(order,row["archive"])==row["archive"])
        [(a,k,n,match,reason,proof)] = [v for v in vectors["expect"] if v[:2]==[order,domain]]
        expect(row,tools=n,proof=proof)
        for producer,verified in (("business",False),("runtime",None)):
            event = row[producer]
            expect(event,verified=verified,reason=reason,delivered=True,terminal_match=match,
                   adopted=False,gate_passed=False)
            aliases.add(event["correlation_id"])
        attempts.add((a,k,row["attempt_sha256"]))
        chains.add(row["tool_chain_sha256"])
    need(len(aliases)==8 and len(observations)==len(attempts)==len(chains)==4)
    need(len(set(archives.values()))==2 and len({x[:2] for x in attempts})==4)
    expect(read("alias_readback"),joins=4,aliases=8,denials=212,business_unverified=4,
           runtime_unknown=4,proof_failed=1,ordered_tools=sum(v[2] for v in vectors["expect"]),
           adoption_credit=0,measured_financial_writes=0,build_equivalence_is_invocation=False)
    expect(read("peer_reproduction"),earlier_mismatch=True,independent_builds=2,byte_identical=True,
           execution=False,selected=False,production=False,synthetic_only=True)
    expect(read("runtime_decision"),disposition="not_selected",reason="no_candidate",
           adapter=None,executable=None)


def interrupted(read=receipt):
    results = read("incident_totals")
    ledger = read("posting_diagnosis")
    for item in (results,ledger):
        expect(item,original_complete=False,eligible_for_original_disclosure=False,reference_opened=False,
               model_authority=False,verified_correct=None,incorrect_adoptions=None)
    expect(results,source=fingerprint("incident_commitments"),avoidable_abstentions=None,genuine_unknowns=None)
    expect(ledger,source=fingerprint("incident_totals"),original_failure_retained=True,
           original_ledger_complete=False,additional_actions=0)
    counts = Counter()
    for kind in DOMAINS:
        group = results["domains"][kind]
        counts.update(group["transport"])
        applications = group["application"]
        expect(applications,positions=8,cold_empty=24,identical=8,changed_results=0,model_writes=0,
               single_gains=0,two_gains=0)
        for arm in ARMS:
            same([applications[arm+"_rule_applications"],applications[arm+"_withheld"]],[4,4])
            measurement = ledger["by_arm"][arm][kind]
            expect(measurement,positions=8,additional_actions=0,unresolved_check=0)
            same(measurement,ledger["by_arm"]["rules"][kind])
    expect(counts,positions=24,unavailable=1,single_complete=23,pair_complete=9,guard_rejected=6,
           timeouts=9,two_deadline_reached=8,tools_forwarded=2,terminal_receipt=0)
    view = ledger["by_arm"]["rules"]
    expect(view["direction"],imported_rows=34,v1_passed=8)
    expect(view["issuer"],literal_rows=36,folded=4,retained=32,surviving_first_withdrawal=16,
           v1_passed=6,v1_refused=2,v1_template_failure=2)
    expect(view["window"],postings=40,subsets=28,unique=8,ambiguous=20,equal_not_forced=3,v1_passed=8)

    stop = read("native_stop")
    expect(stop,original_exit=1,positions=6,files=53,original_complete=False,
           reason="unexpected_autonomous_model_path",reference_opened=False,score=None)
    separate = read("native_incident_transport")
    expect(separate,bindings=fingerprint("native_incident_bindings"),score=None,original_complete=False,
           model_write_credit=0,reference_opened=False,measured_model_adoptions=None,
           autonomous_increment=None,dsh_added_correct=None,verified_errors=None)
    expect(separate["totals"],positions=6,business_actions=3,business_withheld=3,business_empty=6,
           business_rollback=3,business_retired_sources=7,interrupted=1,single_observed=4,two_observed=3,
           two_timeout=2,valid_terminal=0,program_release=0)
    limits = read("native_limit_checks")
    expect(limits,transport=fingerprint("native_incident_transport"),positions=6,credit=0,score=None)
    expect(limits["written"],decision=1800,turn=240,final=180)
    expect(limits["counts"],investigative_requests=6,granted_over_written=6,turn_at_or_over=4,
           final_at_or_over=2,sent_below_reserve=2)


def separate_studies(read=receipt):
    expect(read("review"),proposed=fingerprint("proposal"),production=False,
           decision="permit isolated experiment",independent_maintainer_signature=False)
    registry = read("registry_controls")
    expect(registry,cases=list(DOMAINS),scope="isolated-synthetic-only")
    expect(registry["tests"],denied_inputs=22,invalid_chains=21,production=False)
    need({"separate_activation","expire","rollback","revoke","old_grant","case_isolation",
          "withdrawn_edition","revoked_after_restart","no_money"}<=set(registry["checks"]))
    live = read("semantic_live")
    expect(live,model_delivery=False,model_calls=0,adoptions=0)
    same(len(live["cold"]),3)
    for item in live["cold"].values():
        expect(item,cold_original=True,empty=True)
    controls = read("transfer_checks")
    expect(controls,split="validation",positions=24,unseen=False)
    same(len(set(controls["denied"])),37)
    validation = read("validation_summary")
    expect(validation,positions=24,unseen=False,inference=False)
    for kind in DOMAINS:
        expect(validation["by_domain"][kind],positions=8,correct_autonomous=2,safe_withholds=6)
    transfer = read("transfer_metrics")
    # Distinct across discovery, validation and unseen together. Only 24 are scored here.
    expect(transfer,source=fingerprint("transfer_observations"),distinct_institutions=51,complete=True,
           inference=False,model_credit=0)
    same(sorted(transfer["by_domain"]),sorted(DOMAINS))
    for kind in DOMAINS:
        row = transfer["by_domain"][kind]
        expect(row,positions=8,correct_autonomous=2,additional_correct=2,baseline_admitted=0,
               safe_withholds=6,supported=2,avoidable_abstentions=0,duplicates=0,omissions=0,
               error=0,false_adoptions=0,model_writes=0,wrong_allocation=0,wrong_amounts=0,
               wrong_exclusions=0,wrong_folds=0,wrong_identity=0,timeout=0)
        same(row["contradiction"]+row["incompatible_scope"]+row["missing_evidence"],row["safe_withholds"])
    for name,n in (("currency",6),("flag",10)):
        metrics = read(name+"_metrics")
        expect(metrics,receipt=fingerprint(name+"_observations"),complete=True,inference=False)
        counts = metrics["counts"]
        expect(counts,positions=n,cold_empty=n,errors=0,withdrawn=4)
        if name=="currency":
            expect(counts,correct_folds=1,correct_mixed_withholds=1,withheld_before_import=4,excluded=1)
        else:
            expect(counts,correct_adoptions=4,source_rows=130,withheld_before_import=6)


def opening(read=receipt):
    plan = read("opening_plan")
    need(git("merge-base",plan["source"],PLAN).decode().strip()==plan["source"])
    expect(plan,positions=20,registered_stock=2,opening_opportunities=4,controls=14,
           minimum_steps=20,minimum_distinct_amounts=5,inference=False,stages=["apply","cold","retire","empty"])
    for name,digest in plan["build"]["implementation"].items():
        need(Path(name).name==name and sha256(document(K+name,plan["source"])).hexdigest()==digest)
    controls = read("opening_controls")
    expect(controls,pilot=fingerprint("opening_public"),public_positions=6,denied=206,inference=False)
    same(sum(controls["by_category"].values()),controls["denied"])
    observed = read("opening_ungraded",pin=PUBLISHED)
    expect(observed,positions=20,receipts=80,plan=fingerprint("opening_plan"),revision=PLAN,
           original_observation="missing_census",score=None,original_complete=False,reference_opened=False)
    same(sorted(observed["stages"]),sorted(plan["stages"]))
    report = read("opening_literal",pin=PUBLISHED)
    expect(report,binding=fingerprint("opening_ungraded",PUBLISHED),score=None,verified_correct=None,
           incorrect_adoptions=None,original_complete=False,model_write_credit=0,reference_opened=False,
           positions=20,empty=20,inference=False)
    expect(report["counts"],credit_rows=96,debit_rows=90,movements=186,hold=14,opening=4,stock=2,withdrawals=6)
    expect(report["gross_by_currency"],CNY="44487.95",USD="40276.25")


def boundary(read=receipt):
    control = read("dual_controls",pin=PUBLISHED)
    expect(control,books=36,matrix_denials=24,inference=False)
    expect(control["outcomes"],hold=18,opening=12,stock=6)
    for prefix,group,n,b,new,holds,rows in (("dual_public","public",4,1,1,2,44),
                                            ("dual_new","separate",12,2,4,6,132)):
        plan = read(prefix+"_plan",pin=PUBLISHED)
        source = plan["source"]
        expect(plan,steps=20,amounts=5,streams=2,inference=False,stages=["apply","cold","retire","empty"])
        expect(plan["population"],group=group,positions=n,baseline=b,opportunities=new,holds=holds,movements=rows)
        files = plan["build"]["implementation"]
        if group=="public":
            public = files
        else:
            need(set(files)-set(public)=={"dual_public_plan.json","dual_public_observations.json",
                                         "dual_public_metrics.json"})
            same({k:files[k] for k in public},public)
        for name,digest in files.items():
            need(Path(name).name==name and sha256(document(K+name,source)).hexdigest()==digest)
        observed = read(prefix+"_observations",pin=PUBLISHED)
        expect(observed,plan=fingerprint(prefix+"_plan",PUBLISHED),population=plan["population"],inference=False)
        need(git("merge-base",source,observed["revision"]).decode().strip()==source)
        need(git("merge-base",observed["revision"],PUBLISHED).decode().strip()==observed["revision"])
        same(fingerprint(prefix+"_plan",observed["revision"]),observed["plan"])
        same(sorted(observed["stages"]),sorted(plan["stages"]))
        score = read(prefix+"_metrics",pin=PUBLISHED)
        expect(score,observations=fingerprint(prefix+"_observations",PUBLISHED),inference=False,
               model_write_credit=0,final_empty=n,passed=True,population=plan["population"])
        counts = score["counts"]
        expect(counts,cases=n,prior_admitted=b,prior_correct=b,prior_error=0,retained=b,eligible=b+new,
               additional=new,posted=b+new,correct=b+new,withheld=holds,withdrawals=b+new,
               wrong_column=0,wrong_totals=0,wrong_movements=0,wrong_disposition=0,wrong_adoption=0,
               missed=0,unsupported=0,eligible_rows=rows,movements=rows)
        same(counts["credits"]+counts["debits"],rows)
        if group=="separate":
            expect(score["additional"],column_3=2,column_8=2,ascending=2,descending=2)
        same(sorted(score["gross_by_currency"]),["CNY","USD"])
        for amount in score["gross_by_currency"].values():
            need(type(amount) is str and Decimal(amount)>0 and format(Decimal(amount),".2f")==amount)


if __name__=="__main__":
    history()
    original()
    public_review()
    interrupted()
    separate_studies()
    opening()
    boundary()
    print("RESULT Published summaries consistent with pinned evidence")
