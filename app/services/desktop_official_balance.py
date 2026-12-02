"""Owner-approved scopes for the two official local source reviews."""
from functools import partial
import re
from threading import Lock

from . import import_ready_evidence as evidence, official_review_wire as wire
from .cases import ServiceError
from .import_verbatim_balance import LocalBalanceReview
from .import_verbatim_counterparty import LocalCounterpartyReview, _MAX_COLUMNS, _PAGE_WIDTH
from .official_review_gateway import OfficialReviewProvider
from .official_review_host import Artifact, LocalOfficialReviewHost, OfficialReviewInstall


_INSTALL_FILES = ("lock", "node", "installed_lock", "pi_package", "loader", "cli", "tsconfig")
_COMMON_FIELDS = {"case_id", "source_sha256", "member_path", "install"}


def _artifact(value, directory):
    if (type(value) is not dict or value.keys() != {"path", "sha256"}
            or not isinstance(value["path"], str) or not value["path"]
            or not isinstance(value["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", value["sha256"])):
        raise ValueError("Invalid offline review artifact")
    return Artifact(directory / value["path"], value["sha256"])


def official_provider(value, directory, endpoints, *, provider_type=OfficialReviewProvider):
    protocol = value.get("protocol", wire.CHAT)
    if not isinstance(protocol, str) or protocol not in wire.PATHS:
        raise ValueError("Invalid offline review protocol")
    install = value["install"]
    if (type(install) is not dict or install.keys() != {*_INSTALL_FILES, "revision", "pi_ai", "profile"}
            or not isinstance(install["revision"], str) or not isinstance(install["pi_ai"], str)
            or type(install["profile"]) is not list):
        raise ValueError("Invalid offline review installation")
    artifacts = {key: _artifact(install[key], directory) for key in _INSTALL_FILES}
    profile = tuple(_artifact(item, directory) for item in install["profile"])
    host = LocalOfficialReviewHost(OfficialReviewInstall(install["revision"], install["pi_ai"],
                                                        profile=profile, **artifacts))
    return partial(provider_type, endpoints, host, protocol)


class _DesktopOfficialScope:
    """Bind an owner's source approval to its first eligible ready upload only."""

    def __init__(self, value, directory, endpoints, fields, *, optional=()):
        required = _COMMON_FIELDS | fields
        if (type(value) is not dict or not required <= value.keys() <= required | {"protocol", "mode", *optional}
                or type(value["case_id"]) is not int or not 0 < value["case_id"] < 2**63
                or not isinstance(value["source_sha256"], str) or not re.fullmatch("[0-9a-f]{64}", value["source_sha256"])
                or value["member_path"] != "table.csv"):
            raise ValueError("Invalid desktop official review scope")
        mode = value.get("mode", "two_plus_one")
        if mode not in ("two_plus_one", "single_qwen"):
            raise ValueError("Invalid offline review mode")
        self._case = value["case_id"]
        self._sha256 = value["source_sha256"]
        self._member = value["member_path"]
        self._mode = mode
        self._provider = official_provider(value, directory, endpoints)
        self._grant = None
        self._lock = Lock()

    def bind_upload(self, preview):
        layout = preview.get("layout_review") or {}
        members = layout.get("members", ())
        if int(preview["case_id"]) != self._case or len(members) != 1:
            return
        [member] = members
        if (member["member_path"] != self._member or member["header_rows"] not in ([], [1])
                or not 2 <= member["source_rows"] <= 5):
            return
        with self._lock:
            if self._grant is not None:
                return
            try:
                session, _, _ = evidence._ready(self._case, preview["import_id"], layout["revision"], for_layout=True)
            except ServiceError as exc:
                if exc.code not in {"import_not_found", "ready_evidence_stale", "ready_evidence_unavailable"}:
                    raise
                return
            if session["sha256"] == self._sha256:
                self._grant = self._new_grant(preview["import_id"], layout["revision"])

    def grant_for(self, case_id, import_id, body):
        grant = self._grant
        if grant is not None and ((int(case_id), import_id, body.revision, body.member_path, body.header_row)
                                  == (grant.case_id, grant.import_id, grant.revision, grant.member_path, 1)):
            return grant
        return None


class DesktopOfficialBalanceScope(_DesktopOfficialScope):
    def __init__(self, value, directory, endpoints):
        super().__init__(value, directory, endpoints, {"columns"})
        columns = value["columns"]
        if (type(columns) is not list or not 1 <= len(columns) <= 10
                or any(type(col) is not int or col < 1 for col in columns) or columns != sorted(set(columns))):
            raise ValueError("Invalid approved balance columns")
        self._columns = tuple(columns)

    def _new_grant(self, import_id, revision):
        return LocalBalanceReview(self._case, import_id, revision, self._sha256,
                                  self._member, self._columns, self._mode, self._provider)


class DesktopOfficialCounterpartyScope(_DesktopOfficialScope):
    def __init__(self, value, directory, endpoints):
        super().__init__(value, directory, endpoints, {"column_start", "witness_pages"}, optional=("single_column_field", "ready_once"))
        self.single_column_field = value.get("single_column_field")
        if "single_column_field" in value and self.single_column_field != "counter_account":
            raise ValueError("Invalid approved counterparty column role")
        ready = value.get("ready_once")
        if "ready_once" in value and (type(ready) is not dict or ready.keys() != {"import_id", "revision"}
                or any(not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{32}", v) for v in ready.values())):
            raise ValueError("Invalid owner-bound ready import")
        self._ready = (ready["import_id"], ready["revision"]) if ready else None
        self._used = False
        starts = range(1, _MAX_COLUMNS + 1, _PAGE_WIDTH)
        start, pages = value["column_start"], value["witness_pages"]
        if (type(start) is not int or start not in starts or type(pages) is not list
                or any(type(page) is not int or page not in starts or page == start for page in pages)
                or pages != sorted(set(pages))):
            raise ValueError("Invalid approved counterparty pages")
        self._start = start
        self._pages = tuple(pages)

    def _begin_once(self):
        with self._lock:
            if self._used:
                return False
            self._used = True
            return True

    def bind_upload(self, preview):
        if self._ready is not None and (preview["import_id"], (preview.get("layout_review") or {}).get("revision")) != self._ready:
            return
        super().bind_upload(preview)

    def _new_grant(self, import_id, revision):
        return LocalCounterpartyReview(self._case, import_id, revision, self._sha256, self._member,
                                       self._start, self._mode, self._provider, allowed_witness_pages=self._pages,
                                       single_column_field=self.single_column_field,
                                       begin_once=self._begin_once if self._ready or self.single_column_field else None)

    def grant_for(self, case_id, import_id, body):
        if (body.column_start != self._start or (self.single_column_field and body.field != self.single_column_field)
                or self._ready is not None and self._ready != (import_id, body.revision)):
            return None
        if (self._ready is not None and self._grant is None and self._case == int(case_id)
                and body.member_path == self._member and body.header_row == 1):
            _, manifest, _ = evidence._ready(case_id, import_id, body.revision, for_layout=True)
            self.bind_upload({"case_id": case_id, "import_id": import_id, "layout_review": {
                "revision": body.revision, "members": [member["scope"] for member in manifest["layout_members"]]}})
        return super().grant_for(case_id, import_id, body)
