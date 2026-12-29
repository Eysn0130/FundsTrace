"""In-process client for FundsTrace's actual upload, commit, progress and withdrawal API."""
from dataclasses import dataclass
from hashlib import sha256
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


def preview(client, case, data, name):
    controlled()
    require(isinstance(data, bytes) and len(data) <= 2**21, "source budget")
    return checked(client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": (name, data)}))


@dataclass(frozen=True)
class Source:
    case: int
    upload: str
    batch: str
    digest: str

    @property
    def url(self):
        return f"/api/v1/cases/{self.case}/imports/{self.upload}"

    def records(self, client):
        page = checked(client.get(self.url + "/records", params={"member_path": "table.csv",
                       "include_preview": False, "page_size": 100}))
        require(len(page["items"]) == page["total"], "incomplete journal")
        return page["items"]

    def withdraw(self, client, *, batch=None):
        controlled()
        return client.delete(f"/api/v1/cases/{self.case}/sources/{self.upload}/operation",
                             params={"expected_batch_id": batch if batch is not None else self.batch})


def request(view):
    result = dict(mode=view["mode"], mapping=view["mapping"], mark_accounts=[])
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        result["ready_revision"] = ready["revision"]
    return result


def commit(client, case, view, data, timeout=240):
    controlled()
    from app.services import imports
    upload = view["import_id"]
    digest = sha256(data).hexdigest()
    session = imports._session(case, upload)
    require(int(view["case_id"]) == case and session["sha256"] == digest, "wrong original")
    imports._source(session)
    url = f"/api/v1/cases/{case}/imports/{upload}"
    checked(client.post(url + "/commit", json=request(view)))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = checked(client.get(url))
        if job["stage"] == "error":
            raise ValueError(("commit failed", job.get("error_code")))
        if job["stage"] == "done":
            receipt = job["result"]
            require(receipt["source_id"] == upload and receipt["batch_id"], "misbound receipt")
            return Source(case, upload, str(receipt["batch_id"]), digest)
        time.sleep(.1)
    raise TimeoutError("commit pending, inspect original job before retrying")


def register(client, case, data, name="deposit.csv"):
    return commit(client, case, preview(client, case, data, name), data)
