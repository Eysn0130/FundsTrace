"""One owner-scoped pixel observation for isolated local desktop reviews."""
from base64 import b64encode
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from functools import partial
from hashlib import file_digest, sha256
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys

from PIL import Image

from .. import db
from . import desktop_model_trial as models, imports, official_review_wire as wire
from .cases import ServiceError
from .desktop_official_balance import official_provider
from .official_review_gateway import _ReviewExchange, OfficialReviewProvider
from .pdf_native_cell import READER_PYPDF_VERSION

DESCRIPTION = 'Read the authorized source cell as an image if its visible content is needed.'
LABEL = 'P1'
# The image channel is not in the 0.2.1 package. It stays on the plugin tool of
# the pinned profile below, reachable only from a private Mac source trial: the
# shipped model set has no vision projector, so no shipped model can read the
# image, and serving it over /mcp would change the tool protocol (an image
# result block and a new request shape to verify). Once the host profiles drop
# the plugin tool, the profile pin refuses this channel at trial startup.
CHANNEL = {"transport": "plugin_tool", "distribution": "mac_source_trial_only",
           "reason": "no_vision_projector_in_shipped_models"}

_SCOPE_FILE_LIMIT = 16384
_PDF_LIMIT = 32 * 1024 * 1024
_PNG_LIMIT = 45000
_PIXELS_PROFILE = {
    "package.json": "6d867668425a96c2ff83686fd34eaf3fcf83975d703f592b5cce9d716ec7d926",
    "cordis.patch.yml": "68c825ac7fdd46375341ce55eceb0ff6cf47a3cec31b8740b351ad4b6612062a",
    "stdin-task.mjs": "30a3e25af2ddaa71554fa5e9e0ffd7529f4ad065a9e5d941882469b23a906d34",
    "witness-tool.mjs": "6383023140463823577e4ca6cfed26df5afbf95f3365a51a4726057f94c5dfd7",
}


def digest(data):
    return sha256(data).hexdigest()

def denied():
    return ServiceError(409,'pdf_cell_scope_unavailable','核证范围已失效')

def source_revision(session):
    return digest(json.dumps([str(session['case_id']),session['import_id'],session['sha256'],session['stage'],
                             str(session['updated_at']),digest((session['request_json'] or '').encode())]).encode())

def _verified_executable(expected):
    executable = sys.executable
    try:
        with open(executable, "rb") as program:
            if file_digest(program, "sha256").hexdigest() == expected:
                return executable
    except OSError:
        pass
    raise ValueError("Invalid PDF reader installation")


@dataclass(frozen=True)
class CellScope:
    case: str
    source: str
    source_hash: str
    member: str
    member_hash: str
    revision: str
    page: int
    page_size: tuple[int,int]
    box: tuple[int,int,int,int]
    pixel_hash: str
    question: str
    python_sha256: str

    def fresh(self):
        with db._lock:
            try:
                session = imports._session(self.case, self.source)
                if (source_revision(session) != self.revision or session["sha256"] != self.source_hash
                        or session["source_state"] != "retained" or session["stage"] not in {"ready", "done"}
                        or session["stage"] == "ready" and session["expires_at"] <= imports._now()):
                    raise denied()
                if (session["stage"] == "done"
                        and imports._registered_original(int(self.case), self.source)["active_batch_id"] is None):
                    raise denied()
                material = imports.intake(self.case, self.source)
                if (material["stage"] not in {"ready", "done"} or not material["source_available"]
                        or not any(item["member_path"] == self.member and item["member_sha256"] == self.member_hash
                                   and item["page"] in (None, self.page) and item["status"] != "withdrawn"
                                   for item in material["items"])):
                    raise denied()
            except ServiceError as error:
                if error.status == 404:
                    raise denied() from None
                raise

    def pixels(self, label):
        self.fresh()
        if label != LABEL:
            raise denied()
        x, y, right, bottom = self.box
        if not (0 <= x < right <= self.page_size[0] and 0 <= y < bottom <= self.page_size[1]):
            raise denied()
        stream, _ = imports.get_source_member_file(self.case, self.source, self.member)
        with closing(stream):
            pdf = stream.read(_PDF_LIMIT + 1)
        if len(pdf) > _PDF_LIMIT or digest(pdf) != self.member_hash:
            raise denied()
        helper = Path(__file__).with_name("pdf_native_cell.py")
        params = [str(i) for i in (self.page, *self.page_size, *self.box)]
        try:
            executable = _verified_executable(self.python_sha256)
            result = subprocess.run([executable, "-I", "-B", str(helper), *params], input=pdf,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12, check=False)
            if result.returncode or not 0 < len(result.stdout) <= _PNG_LIMIT:
                raise denied()
            with Image.open(BytesIO(result.stdout)) as cell:
                if cell.size != (right - x, bottom - y) or cell.mode != "RGB" or digest(cell.tobytes()) != self.pixel_hash:
                    raise denied()
                size = cell.size
        except (OSError, subprocess.TimeoutExpired, ValueError):
            raise denied() from None
        self.fresh()
        return result.stdout, size

    def claim_once(self, directory):
        # One physical approval is consumed before the first forward. The
        # receipt is an empty marker and also covers repeat process startups.
        name = digest(models._json([self.case, self.source, self.source_hash, self.member, self.member_hash,
                                    self.revision, self.page, self.page_size, self.box]).encode())
        try:
            directory.mkdir(mode=0o700, exist_ok=True)
            folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                info = os.fstat(folder)
                if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise denied()
                marker = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=folder)
                os.close(marker)
            finally:
                os.close(folder)
        except FileExistsError:
            raise ServiceError(409, "pdf_cell_approval_consumed", "该原格核对授权已使用") from None
        except OSError:
            raise denied() from None


class PixelExchange(_ReviewExchange):
    # The image reply is delivered by the plugin tool only.
    tool_names = (wire.TOOL,)

    def approved_request(self,payload,protocol,prompt,pages,call,witness):
        # The gate forwards its own serialization of the body returned here, as for text reviews.
        if protocol!=wire.CHAT or tuple(pages)!=(LABEL,):return None
        expected_tool=wire._tool(protocol,pages,name=self.tool)
        expected_tool['function']['description']=DESCRIPTION
        if payload.get('tools')!=([] if call is not None else [expected_tool]):return None
        plain={**payload,'tools':[wire._tool(protocol,pages,name=self.tool)]}
        if call is not None:
            turns=payload.get('messages')
            if not isinstance(turns,list) or len(turns)!=4 or self.witness is None:return None
            encoded,size,sha=self.witness
            text=(f'Image sha256:{sha}; request preview {size[0]}x{size[1]}px. '
                  'It may be resized or re-encoded; source dimensions, format, and byte size may differ.')
            image_turn={'role':'user','content':[{'type':'text','text':'Attached image(s) from tool result:'},
                {'type':'image_url','image_url':{'url':'data:image/png;base64,'+encoded}}]}
            if turns[3]!=image_turn:return None
            expected=wire.approved_request({**plain,'messages':turns[:3]},protocol,prompt,pages,call,text,tool=self.tool)
            if expected is None:return None
            expected['messages'].append(image_turn)
            expected['tools']=[]
        else:
            expected=wire.approved_request(plain,protocol,prompt,pages,tool=self.tool)
            if expected is None:return None
            expected['tools']=[expected_tool]
        return expected if payload==expected else None

    def _witness(self,payload):
        if self.call is None or self.read_attempted or len(self.requests)!=1 or payload!={
            'page':LABEL,'tool_call_id':self.call.tool_id}:raise denied()
        self.read_attempted=True
        self._check_active()
        raw, size = self.read(LABEL)
        self._check_active()
        sha=digest(raw); encoded=b64encode(raw).decode('ascii')
        self.witness=(encoded,size,sha)
        self.tool_receipt={'call_id_sha256':digest(self.call.call_id.encode()),'png_sha256':sha,
                           'rgb_sha256':self.binding.pixel_hash,'size':list(size),'png_bytes':len(raw)}
        data = json.dumps({'page':LABEL,'width':size[0],'height':size[1],'sha256':sha,'png':encoded}).encode()
        self._check_active()
        return data

class PixelProvider(OfficialReviewProvider):
    exchange_type = PixelExchange

    def __init__(self, endpoints, host, protocol, engine_token):
        super().__init__(endpoints, host, protocol)
        self._engine_token = engine_token

    def _native_headers(self):
        return {**super()._native_headers(), "Authorization": "Bearer " + self._engine_token}


def _owner_scope(value):
    fields = {"case_id", "source_id", "source_sha256", "member_path", "member_sha256", "revision",
              "page", "page_size", "box", "pixel_sha256", "question", "engine_token", "python_sha256", "install"}
    invalid = ValueError("Invalid owner PDF cell scope")
    if (type(value) is not dict or value.keys() != fields
            or type(value["case_id"]) is not int or not 0 < value["case_id"] < 2**63
            or type(value["page"]) is not int or not 1 <= value["page"] <= 100):
        raise invalid
    for key, width in (("source_id", 32), ("source_sha256", 64), ("revision", 64), ("member_sha256", 64),
                       ("pixel_sha256", 64), ("python_sha256", 64), ("engine_token", 48)):
        if not isinstance(value[key], str) or not re.fullmatch("[0-9a-f]{%d}" % width, value[key]):
            raise invalid
    member = value["member_path"]
    if (not isinstance(member, str) or not member.lower().endswith(".pdf") or len(member.encode()) > 1024
            or any(ord(ch) < 32 or ch == "\\" for ch in member) or PurePosixPath(member).is_absolute()
            or any(piece in {"", ".", ".."} for piece in member.split("/"))):
        raise invalid
    size, box = value["page_size"], value["box"]
    if (type(size) is not list or len(size) != 2 or any(type(i) is not int or i <= 0 for i in size)
            or type(box) is not list or len(box) != 4 or any(type(i) is not int for i in box)):
        raise invalid
    width, height = size
    left, top, right, bottom = box
    if (width * height > 16000000 or not (0 <= left < right <= width and 0 <= top < bottom <= height)
            or (right - left) * (bottom - top) > 1000000):
        raise invalid
    question = value["question"]
    if not isinstance(question, str) or not question.strip() or len(question.encode()) > 4096:
        raise invalid
    return CellScope(str(value["case_id"]), value["source_id"], value["source_sha256"], member, value["member_sha256"],
                     value["revision"], value["page"], tuple(size), tuple(box), value["pixel_sha256"], question,
                     value["python_sha256"])


@dataclass
class ApprovedCell:
    scope: CellScope
    provider_for_action: Callable[[], PixelProvider] = field(repr=False)
    claimed_directory: Path
    active: Callable[[], bool] = field(repr=False)

    @classmethod
    def from_owner(cls, path, read_approval, directory, endpoints):
        value = read_approval(path, _SCOPE_FILE_LIMIT)
        scope = _owner_scope(value)
        # The host chooses the running interpreter. Approval pins it but
        # cannot supply a command, import path, or alternative decoder.
        try:
            _verified_executable(scope.python_sha256)
            if version("pypdf") != READER_PYPDF_VERSION:
                raise ValueError("Invalid PDF reader installation")
        except (OSError, PackageNotFoundError):
            raise ValueError("PDF reader is unavailable") from None

        provider_type = partial(PixelProvider, engine_token=value["engine_token"])
        provider_for_action = official_provider(value, path.parent, endpoints, provider_type=provider_type)
        installed_profile = {Path(item["path"]).name: item["sha256"] for item in value["install"]["profile"]}
        if installed_profile != _PIXELS_PROFILE:
            raise ValueError("Unapproved source-image review profile")

        def active():
            try:
                return read_approval(path, _SCOPE_FILE_LIMIT) == value
            except (OSError, ValueError, RecursionError):
                return False

        return cls(scope, provider_for_action, directory / ".pdf-cell-review-claims", active)

    def fresh(self):
        if not self.active():
            raise denied()
        self.scope.fresh()

    def observe(self, case, source):
        if (case, source) != (self.scope.case, self.scope.source):
            raise denied()
        self.fresh()
        self.scope.claim_once(self.claimed_directory)
        try:
            provider = self.provider_for_action()
            # The image exchange answers exactly one read.
            answer = provider._review(self.scope.question, [LABEL], self.scope.pixels, self.fresh, self.scope,
                                      tool_budget=1)
        except models.ProviderError:
            self.fresh()
            raise ServiceError(502, "pdf_cell_observation_unavailable", "本机图文提案未完成") from None
        self.fresh()
        if (not isinstance(answer, dict) or set(answer) != {"reading"} or type(answer["reading"]) is not str
                or not answer["reading"].strip() or len(answer["reading"]) > 96):
            raise ServiceError(422, "invalid_pixel_observation", "原答结构无法核证")
        audit = provider.official_review_receipt
        return {"proposal": answer, "image_received": audit["tool_count"] == 1,
                "scope": "read_only", "formal_adoption": False, "channel": dict(CHANNEL),
                "observation_receipt": audit}
