"""Run only inside the disposable, network-isolated native projection."""
from pathlib import Path
import os
import sys

from .. import composition, fresh
from ..engine import BINARY, PRIVATE, require

OUTPUT=Path("/results")
ROOT=Path("/lab")


def boundary():
    require(fresh.ROOT==ROOT==Path.cwd() and OUTPUT.is_dir() and os.geteuid()==os.getuid()
            and PRIVATE==ROOT/"research/cloud_2p1/.local/phase2"
            and not any((ROOT/p).exists() for p in (".git","research/cloud_2p1/evidence.json",
                "research/cloud_2p1/phase2/transport.json","research/cloud_2p1/phase2/scoring.py"))
            and not (PRIVATE/"blind").exists() and not (PRIVATE/"experiments").exists() and
            set(os.listdir("/sys/class/net") if Path("/sys/class/net").exists() else []) <= {"lo"},
            "unapproved namespace")
    interfaces=Path("/proc/net/dev").read_text().splitlines()[2:]
    require([l.split(":",1)[0].strip() for l in interfaces]==["lo"], "not private loopback")
    require((ROOT/"questions.json").is_file() and BINARY.is_file(), "incomplete projection")


def precheck():
    """No question, model call, rule change or attempted controller optimization."""
    import json
    import clock_v1, bridge_v2
    require(json.loads((ROOT/"questions.json").read_bytes())==dict(probe=True,questions=[]),"inputs in probe")
    path=composition.create()
    with composition.application(path,policy="observe") as client:
        from app.services.decisions import procedures
        from . import delivery, readiness, local_library, project_run
        from .. import material, ordinary, seal, compare, linux_pins, linux_review, linux_runtime
        require(not (ROOT/"tests").joinpath("conftest.py").exists(),"test environment")
        from app.services import official_review_wire as wire
        require((wire.FIRST_SECONDS,wire.REVIEW_SECONDS,wire.DECISION_SECONDS)==(180,360,1800),
                "limits changed")
        result=dict(subjects=list(linux_pins.entries()),authority=compare.authorization(),
                    policies=sorted(fresh.POLICY), issuer=len(procedures.block("pair-correspondence").encode()),
                    direction=len(procedures.block("import-column").encode()),
                    node=linux_pins.reviewed()["nodeSha256"],control=fresh.digest((ROOT/"ft25-runtime").read_bytes()),
                    current=fresh.digest(BINARY.read_bytes()),projection="linux-public-v1",inference=False,
                    clock=clock_v1.digest(Path(clock_v1.__file__).read_bytes()),
                    bridge=clock_v1.digest(Path(bridge_v2.__file__).read_bytes()))
        require((result["issuer"],result["direction"])==(1797,911) and
                result["subjects"]==["d1-2b","d3-nano","qwen35-9b"],"registration")
        from app.services import official_review_gateway as gate
        from contextlib import ExitStack
        host=linux_review.LinuxReview()
        trace=clock_v1.Timeline(OUTPUT,project_run.assert_question,{})
        try:
            with linux_runtime.engine(review_host=host) as runtime:
                with ExitStack() as stack:
                    stack.enter_context(project_run.evidence_clock([],clock_v1.replace))
                    stack.enter_context(trace.attach(runtime,host))
                    require(not runtime._processes and runtime.status()["review"]["state"]=="ready"
                            and host.running is None and callable(gate._ReviewExchange._run),
                            "unexpected model, process or unavailable review")
                    result["model_hashes"]={k:v["sha256"] for k,v in runtime._weights.items()}
                    result["server"]=linux_pins.digest(linux_pins.SERVER)
                    result["review_ready"]=True
                    result["models_started"]=False
        finally:
            trace.stream.close()
        print("probe",fresh.digest(fresh.binary(result)),flush=True)
    with (OUTPUT/"probe.json").open("xb") as handle:
        handle.write(fresh.binary(result))


if __name__=="__main__":
    os.umask(0o077)
    boundary()
    stage,mode=sys.argv[1:]
    if stage=="probe":
        require(mode=="registered","empty probe only")
        precheck()
    else:
        require(stage in ("measure","withdraw","empty"),"unknown experiment stage")
        from . import project_run
        project_run.run(stage,mode)
