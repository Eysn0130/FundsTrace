"""Private Rust client. The only input is a named, bounded physical inventory."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import subprocess

PRIVATE = Path(__file__).resolve().parents[1] / ".local" / "phase2"
BINARY = PRIVATE / "target" / "release" / "fundstrace-evidence"


def require(condition, problem):
    if not condition:
        raise ValueError(problem)


@dataclass(frozen=True)
class Original:
    data: bytes
    digest: str

    @classmethod
    def upload(cls, data):
        return cls(data, sha256(data).hexdigest())

    def fields(self):
        require(isinstance(self.data, bytes) and len(self.data) <= 2**21, "source budget")
        require(self.digest == sha256(self.data).hexdigest(), "source digest")
        return {"csv": self.data.decode("utf-8"), "sha256": self.digest}


def evaluate(kind, originals, *, ids=(), manifest=()):
    require(kind in {"issuer", "direction", "window"}, "domain")
    if kind == "issuer":
        request = dict(kind=kind, sources=[o.fields() for o in originals])
    else:
        (item,) = originals
        request = dict(kind=kind, source=item.fields())
    if kind == "window":
        request.update(ids=list(ids), manifest=list(manifest))
    raw = json.dumps(request, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    require(len(raw) <= 2**22, "request budget")
    reply = subprocess.run([str(BINARY)], input=raw, capture_output=True, timeout=15, check=True)
    response = json.loads(reply.stdout)
    require(isinstance(response, dict) and response.get("status") in {"supported", "withheld"}, "bad verifier")
    require(set(response) == ({"status", "proof"} if response["status"] == "supported"
                              else {"status", "reason"}), "incomplete proof")
    return response
