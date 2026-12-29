"""Standalone device and CLI check, outside the scored 2+1 queue."""
from hashlib import sha256
import json
from time import monotonic

from .engine import require
from .linux_review import LinuxReview
from .linux_runtime import engine, WireLog


def schema(packet):
    return {"type": "object", "properties": {"choice": {"type": "string", "enum": list(packet.options)}},
            "required": ["choice"], "additionalProperties": False}


def run():
    from app.services import model_runtime
    from app.services.decisions import review
    from .. import holdout, mapping
    packet = mapping.material(next(iter(holdout.decks(seed=501821)[0].values())))
    host = LinuxReview()
    with engine(review_host=host) as runtime, runtime.lease((model_runtime.RECHECK,)) as provider, WireLog() as wire:
        provider.begin_decision()
        named = review.choice(provider, packet.text, packet.question, packet.options)
        receipt = provider.official_review_receipt
        require(not provider.first_transport and not receipt["firsts"] and receipt["native_http"] == 200
                and receipt["native_and_host_proposal_identical"] and provider.last_review_stage == "terminal_matched"
                and named in packet.options and receipt["tool_count"] == 0, "device or CLI failed")
        only, = [data for path, _, data, _ in wire.posts if path == "/v1/chat/completions"]
        request = json.loads(only)
        require(sha256(only).hexdigest() == receipt["forwarded_wire_sha256"]
                and request["json_schema"] == schema(packet) and not request.get("tools")
                and request["model"] == model_runtime.RECHECK, "unexpected blind exchange")
        event, = host.events
        require(event["reported_choice"] == named and event["exit"] == 0 and
                event["payload"] == receipt["source_prompt_sha256"], "CLI answer")
        return dict(development_seed=501821, standalone=True, role=model_runtime.RECHECK,
                    posts=wire.summary(), choice=named, event=event,
                    schema=request["json_schema"], roles=[r["role"] for r in request["messages"]],
                    stage=provider.last_review_stage, seconds=round(monotonic()-wire.started, 2))


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True, indent=2))
