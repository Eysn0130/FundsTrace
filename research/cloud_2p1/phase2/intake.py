"""In-process client for FundsTrace's actual upload, commit, progress and withdrawal API."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import time
from uuid import uuid4

from .engine import require
from .composition import controlled


def checked(response):
    if response.status_code != 200:
        raise ValueError((response.status_code, response.text[:300]))
    return response.json()


def new_case(client):
    controlled()
    return int(checked(client.post("/api/cases", json={"name": "synthetic-" + uuid4().hex[:16]}))["id"])


def case_id(value):
    require(type(value) is int and 0 < value <= 2**31-1, "case identifier")
    return value


def validate_upload(case, data, name):
    case_id(case)
    require(isinstance(data, bytes) and 0 < len(data) <= 2**21, "source budget")
    require(isinstance(name, str) and 4 < len(name) <= 180 and name.lower().endswith(".csv")
            and name.isprintable() and not set('/\\:"') & set(name), "expected a CSV filename")


def preview(client, case, data, name):
    controlled()
    validate_upload(case, data, name)
    return checked(client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": (name, data)}))


@dataclass(frozen=True)
class Source:
    case: int
    upload: str
    batch: str
    digest: str

    def __post_init__(self):
        case_id(self.case)
        for value, pattern in ((self.upload, "[a-f0-9]{32}"), (self.digest, "[a-f0-9]{64}"),
                               (self.batch, "[1-9][0-9]{0,18}")):
            require(isinstance(value, str) and re.fullmatch(pattern, value), "source identifier")

    @property
    def url(self):
        return f"/api/v1/cases/{self.case}/imports/{self.upload}"

    def records(self, client):
        controlled()
        page = checked(client.get(self.url + "/records", params={"member_path": "table.csv",
                       "include_preview": False, "page_size": 100}))
        require(len(page["items"]) == page["total"], "incomplete journal")
        return page["items"]

    def withdraw(self, client, *, batch=None):
        controlled()
        return client.delete(f"/api/v1/cases/{self.case}/sources/{self.upload}/operation",
                             params={"expected_batch_id": batch if batch is not None else self.batch})


def window_owner(data):
    """Only a single declared owner, repeated on every physical row, can enter the automatic path."""
    header = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要"
    lines = data.decode("utf-8").splitlines()
    require(4 <= len(lines) <= 26 and lines[0] == header and b'"' not in data, "expected an original bank window")
    cells = [line.split(",") for line in lines[1:]]
    require(all(len(r) == 10 for r in cells), "incomplete rows")
    owner = cells[0][1]
    require(owner and owner == owner.strip() and all(r[1] == owner for r in cells), "competing ledger owners")
    return owner


def automatic_owner(case, account):
    """Validate both the native declaration and its effective owner. No explicit marking or aliasing."""
    controlled()
    from app import db
    with db._lock:
        for table in ("main_accounts", "effective_main_accounts"):
            if db.q_raw(f"select account,source from {table} where case_id=?", [case]) != [
                    dict(account=account, source="auto")]:
                return False
    return True


def request(view, *, window=False):
    result = dict(mode=view["mode"], mapping=view["mapping"], mark_accounts=[])
    if window:
        # No explicit markings. FundsTrace consumes self_accounts from its own detected receipt.
        del result["mark_accounts"]
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        result["ready_revision"] = ready["revision"]
    return result


def commit(client, case, view, data, timeout=240, *, window=False):
    controlled()
    from app.services import imports
    case_id(case)
    require(view.get("automatic") is True, "native preview requires confirmation")
    upload = view["import_id"]
    digest = sha256(data).hexdigest()
    session = imports._session(case, upload)
    require(int(view["case_id"]) == case and session["sha256"] == digest, "wrong original")
    require(session["stage"] == "ready" and session["mode"] == view["mode"]
            and json.loads(session["mapping_json"]) == view["mapping"], "preview changed")
    imports._source(session)
    url = f"/api/v1/cases/{case}/imports/{upload}"
    require(type(window) is bool, "window flag")
    if window:
        owner = window_owner(data)
        from app import db
        require(not db.q_raw("select 1 from main_accounts where case_id=? and (account!=? or source!='auto')",
                             [case, owner]), "another principal or manual setup")
    checked(client.post(url + "/commit", json=request(view, window=window)))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = checked(client.get(url))
        if job["stage"] == "error":
            raise ValueError(("commit failed", job.get("error_code")))
        if job["stage"] == "done":
            receipt = job["result"]
            require(receipt["source_id"] == upload and receipt["batch_id"], "misbound receipt")
            if window:
                require([a["account"] for a in receipt["main_detected"]] == [owner]
                        and automatic_owner(case, owner), "missing automatic owner on native receipt")
            return Source(case, upload, str(receipt["batch_id"]), digest)
        time.sleep(.1)
    raise TimeoutError("commit pending, inspect original job before retrying")


def register(client, case, data, name="deposit.csv", *, window=False):
    return commit(client, case, preview(client, case, data, name), data, window=window)
