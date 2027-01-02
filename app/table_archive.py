"""Bounded bank export envelopes; no extraction and no persistent writes."""
from __future__ import annotations

from collections import Counter, deque
from contextlib import contextmanager
import codecs
import contextvars
import csv
from decimal import Decimal, localcontext
import hashlib
import io
from functools import partial
from itertools import islice
import json
import lzma
import re
from pathlib import PurePosixPath
import stat
import struct
import zipfile
import zlib

from . import direction_totals, feedback_import, table_import, table_cancellations, import_attachments, import_progress, member_readers, pdf_glyphs, pdf_tables, pdf_text_observations, rar_archive, row_readers, table_xls, unit_captions


IDENTITY_PROFILE = "funds-trace-table-archive-v1"
REFERENCE_PROFILE = "funds-trace-table-archive-v2"
PREVIOUS_PROFILE = REFERENCE_PROFILE
CANCELLATION_PROFILE = "funds-trace-table-archive-v3"
HEADER_PROFILE = "funds-trace-table-archive-v4"
LEGACY_EVIDENCE_PROFILE = "funds-trace-table-archive-v5"
EVIDENCE_PROFILE = "funds-trace-table-archive-v6"
XLS_EVIDENCE_PROFILE = "funds-trace-table-archive-v7"
MICROSECOND_PROFILE = table_import.MICROSECOND_ARCHIVE_PROFILE
MICROSECOND_XLS_PROFILE = table_import.MICROSECOND_XLS_ARCHIVE_PROFILE
HEADER_WIDTH_PROFILE = table_import.HEADER_WIDTH_ARCHIVE_PROFILE
HEADER_WIDTH_XLS_PROFILE = table_import.HEADER_WIDTH_XLS_ARCHIVE_PROFILE
GUARDED_PROFILE = table_import.GUARDED_ARCHIVE_PROFILE
GUARDED_EVIDENCE_PROFILE = table_import.GUARDED_EVIDENCE_ARCHIVE_PROFILE
GUARDED_XLS_PROFILE = table_import.GUARDED_XLS_ARCHIVE_PROFILE
PRECISE_PROFILE = table_import.PRECISE_ARCHIVE_PROFILE
PRECISE_EVIDENCE_PROFILE = table_import.PRECISE_EVIDENCE_ARCHIVE_PROFILE
PRECISE_XLS_PROFILE = table_import.PRECISE_XLS_ARCHIVE_PROFILE
REFERENCE_ROLE_PROFILE = table_import.REFERENCE_ROLE_ARCHIVE_PROFILE
REFERENCE_ROLE_EVIDENCE_PROFILE = table_import.REFERENCE_ROLE_EVIDENCE_ARCHIVE_PROFILE
REFERENCE_ROLE_XLS_PROFILE = table_import.REFERENCE_ROLE_XLS_ARCHIVE_PROFILE
OPTIONAL_REFERENCE_PROFILE = table_import.OPTIONAL_REFERENCE_ARCHIVE_PROFILE
OPTIONAL_REFERENCE_EVIDENCE_PROFILE = table_import.OPTIONAL_REFERENCE_EVIDENCE_ARCHIVE_PROFILE
OPTIONAL_REFERENCE_XLS_PROFILE = table_import.OPTIONAL_REFERENCE_XLS_ARCHIVE_PROFILE
TIME_ROLE_PROFILE = table_import.TIME_ROLE_ARCHIVE_PROFILE
TIME_ROLE_EVIDENCE_PROFILE = table_import.TIME_ROLE_EVIDENCE_ARCHIVE_PROFILE
TIME_ROLE_XLS_PROFILE = table_import.TIME_ROLE_XLS_ARCHIVE_PROFILE
ZONED_PROFILE = table_import.ZONED_ARCHIVE_PROFILE
ZONED_EVIDENCE_PROFILE = table_import.ZONED_EVIDENCE_ARCHIVE_PROFILE
ZONED_XLS_PROFILE = table_import.ZONED_XLS_ARCHIVE_PROFILE
SOURCE_CONTRACT_PROFILE = table_import.SOURCE_CONTRACT_ARCHIVE_PROFILE
SOURCE_CONTRACT_EVIDENCE_PROFILE = table_import.SOURCE_CONTRACT_EVIDENCE_ARCHIVE_PROFILE
SOURCE_CONTRACT_XLS_PROFILE = table_import.SOURCE_CONTRACT_XLS_ARCHIVE_PROFILE
SOURCE_TEXT_PROFILE = table_import.SOURCE_TEXT_ARCHIVE_PROFILE
SOURCE_TEXT_EVIDENCE_PROFILE = table_import.SOURCE_TEXT_EVIDENCE_ARCHIVE_PROFILE
SOURCE_TEXT_XLS_PROFILE = table_import.SOURCE_TEXT_XLS_ARCHIVE_PROFILE
BANK31_VARIANT_PROFILE = table_import.BANK31_VARIANT_ARCHIVE_PROFILE
BANK31_VARIANT_EVIDENCE_PROFILE = table_import.BANK31_VARIANT_EVIDENCE_ARCHIVE_PROFILE
BANK31_VARIANT_XLS_PROFILE = table_import.BANK31_VARIANT_XLS_ARCHIVE_PROFILE
POSTING_PAIR_PROFILE = table_import.POSTING_PAIR_ARCHIVE_PROFILE
POSTING_PAIR_EVIDENCE_PROFILE = table_import.POSTING_PAIR_EVIDENCE_ARCHIVE_PROFILE
POSTING_PAIR_XLS_PROFILE = table_import.POSTING_PAIR_XLS_ARCHIVE_PROFILE
SOURCE_LEDGER_PROFILE = table_import.SOURCE_LEDGER_ARCHIVE_PROFILE
SOURCE_LEDGER_EVIDENCE_PROFILE = table_import.SOURCE_LEDGER_EVIDENCE_ARCHIVE_PROFILE
SOURCE_LEDGER_XLS_PROFILE = table_import.SOURCE_LEDGER_XLS_ARCHIVE_PROFILE
XLS_EVIDENCE_PROFILES = table_import.XLS_EVIDENCE_ARCHIVE_PROFILES
AUXILIARY_SCOPE_PROFILE = table_import.AUXILIARY_SCOPE_ARCHIVE_PROFILE
AUXILIARY_SCOPE_EVIDENCE_PROFILE = table_import.AUXILIARY_SCOPE_EVIDENCE_ARCHIVE_PROFILE
AUXILIARY_SCOPE_XLS_PROFILE = table_import.AUXILIARY_SCOPE_XLS_ARCHIVE_PROFILE
NATIVE_OBSERVATION_PROFILE = table_import.NATIVE_OBSERVATION_ARCHIVE_PROFILE
NATIVE_OBSERVATION_EVIDENCE_PROFILE = table_import.NATIVE_OBSERVATION_EVIDENCE_ARCHIVE_PROFILE
NATIVE_OBSERVATION_XLS_PROFILE = table_import.NATIVE_OBSERVATION_XLS_ARCHIVE_PROFILE
UNORIENTED_PROFILE = table_import.UNORIENTED_ARCHIVE_PROFILE
UNORIENTED_EVIDENCE_PROFILE = table_import.UNORIENTED_EVIDENCE_ARCHIVE_PROFILE
UNORIENTED_XLS_PROFILE = table_import.UNORIENTED_XLS_ARCHIVE_PROFILE

NATIVE31_PROFILE = table_import.NATIVE31_ARCHIVE_PROFILE
NATIVE31_EVIDENCE_PROFILE = table_import.NATIVE31_EVIDENCE_ARCHIVE_PROFILE
NATIVE31_XLS_PROFILE = table_import.NATIVE31_XLS_ARCHIVE_PROFILE

SOURCE_OBSERVATION_PROFILE = table_import.SOURCE_OBSERVATION_ARCHIVE_PROFILE
SOURCE_OBSERVATION_EVIDENCE_PROFILE = table_import.SOURCE_OBSERVATION_EVIDENCE_ARCHIVE_PROFILE
SOURCE_OBSERVATION_XLS_PROFILE = table_import.SOURCE_OBSERVATION_XLS_ARCHIVE_PROFILE
AUXILIARY_ROWS_PROFILE = table_import.AUXILIARY_ROWS_ARCHIVE_PROFILE
AUXILIARY_ROWS_EVIDENCE_PROFILE = table_import.AUXILIARY_ROWS_EVIDENCE_ARCHIVE_PROFILE
AUXILIARY_ROWS_XLS_PROFILE = table_import.AUXILIARY_ROWS_XLS_ARCHIVE_PROFILE
BANK_SOURCE_PROFILE = table_import.BANK_SOURCE_ARCHIVE_PROFILE
BANK_SOURCE_EVIDENCE_PROFILE = table_import.BANK_SOURCE_EVIDENCE_ARCHIVE_PROFILE
BANK_SOURCE_XLS_PROFILE = table_import.BANK_SOURCE_XLS_ARCHIVE_PROFILE
TRIAL_MEMBER_PROFILE = table_import.TRIAL_MEMBER_ARCHIVE_PROFILE
PREVIOUS_BANK_SOURCE_EVIDENCE_PROFILE = table_import.PREVIOUS_BANK_SOURCE_EVIDENCE_ARCHIVE_PROFILE
PREVIOUS_BANK_SOURCE_XLS_PROFILE = table_import.PREVIOUS_BANK_SOURCE_XLS_ARCHIVE_PROFILE
BANK_SOURCE_CSV_PROFILES = table_import.BANK_SOURCE_CSV_ARCHIVE_PROFILES
EVIDENCE_PROFILES = frozenset((TRIAL_MEMBER_PROFILE, BANK_SOURCE_EVIDENCE_PROFILE, BANK_SOURCE_XLS_PROFILE, PREVIOUS_BANK_SOURCE_EVIDENCE_PROFILE, PREVIOUS_BANK_SOURCE_XLS_PROFILE, AUXILIARY_ROWS_EVIDENCE_PROFILE, AUXILIARY_ROWS_XLS_PROFILE, SOURCE_OBSERVATION_EVIDENCE_PROFILE, SOURCE_OBSERVATION_XLS_PROFILE, NATIVE31_EVIDENCE_PROFILE, NATIVE31_XLS_PROFILE, UNORIENTED_EVIDENCE_PROFILE, UNORIENTED_XLS_PROFILE, NATIVE_OBSERVATION_EVIDENCE_PROFILE, NATIVE_OBSERVATION_XLS_PROFILE, AUXILIARY_SCOPE_EVIDENCE_PROFILE, AUXILIARY_SCOPE_XLS_PROFILE, POSTING_PAIR_EVIDENCE_PROFILE, POSTING_PAIR_XLS_PROFILE, SOURCE_LEDGER_EVIDENCE_PROFILE, SOURCE_LEDGER_XLS_PROFILE, BANK31_VARIANT_EVIDENCE_PROFILE, BANK31_VARIANT_XLS_PROFILE, SOURCE_TEXT_EVIDENCE_PROFILE, SOURCE_TEXT_XLS_PROFILE, LEGACY_EVIDENCE_PROFILE, EVIDENCE_PROFILE, XLS_EVIDENCE_PROFILE,
                               MICROSECOND_PROFILE, MICROSECOND_XLS_PROFILE,
                               HEADER_WIDTH_PROFILE, HEADER_WIDTH_XLS_PROFILE,
                               GUARDED_EVIDENCE_PROFILE, GUARDED_XLS_PROFILE, PRECISE_EVIDENCE_PROFILE, PRECISE_XLS_PROFILE,
                               REFERENCE_ROLE_EVIDENCE_PROFILE, REFERENCE_ROLE_XLS_PROFILE, OPTIONAL_REFERENCE_EVIDENCE_PROFILE, OPTIONAL_REFERENCE_XLS_PROFILE, TIME_ROLE_EVIDENCE_PROFILE, TIME_ROLE_XLS_PROFILE, ZONED_EVIDENCE_PROFILE, ZONED_XLS_PROFILE, SOURCE_CONTRACT_EVIDENCE_PROFILE, SOURCE_CONTRACT_XLS_PROFILE))
PROFILE = BANK_SOURCE_PROFILE
CANCELLATION_PROFILES = frozenset((*BANK_SOURCE_CSV_PROFILES, AUXILIARY_ROWS_PROFILE, SOURCE_OBSERVATION_PROFILE, NATIVE31_PROFILE, UNORIENTED_PROFILE, NATIVE_OBSERVATION_PROFILE, AUXILIARY_SCOPE_PROFILE, POSTING_PAIR_PROFILE, SOURCE_LEDGER_PROFILE, BANK31_VARIANT_PROFILE, SOURCE_TEXT_PROFILE, CANCELLATION_PROFILE, HEADER_PROFILE, GUARDED_PROFILE, PRECISE_PROFILE, REFERENCE_ROLE_PROFILE, OPTIONAL_REFERENCE_PROFILE, TIME_ROLE_PROFILE, ZONED_PROFILE, SOURCE_CONTRACT_PROFILE, *EVIDENCE_PROFILES))
SUPPORTED_PROFILES = frozenset((POSTING_PAIR_PROFILE, IDENTITY_PROFILE, REFERENCE_PROFILE, *CANCELLATION_PROFILES))
# Explicit precedence: lexical ordering puts v10/v11 below v9.
PROFILE_PRECEDENCE = (TRIAL_MEMBER_PROFILE, BANK_SOURCE_XLS_PROFILE, BANK_SOURCE_EVIDENCE_PROFILE, BANK_SOURCE_PROFILE,
                      PREVIOUS_BANK_SOURCE_XLS_PROFILE, PREVIOUS_BANK_SOURCE_EVIDENCE_PROFILE,
                      table_import.PREVIOUS_BANK_SOURCE_ARCHIVE_PROFILE, AUXILIARY_ROWS_XLS_PROFILE, AUXILIARY_ROWS_EVIDENCE_PROFILE, AUXILIARY_ROWS_PROFILE, SOURCE_OBSERVATION_XLS_PROFILE, SOURCE_OBSERVATION_EVIDENCE_PROFILE, SOURCE_OBSERVATION_PROFILE, NATIVE31_XLS_PROFILE, NATIVE31_EVIDENCE_PROFILE, NATIVE31_PROFILE, UNORIENTED_XLS_PROFILE, UNORIENTED_EVIDENCE_PROFILE, UNORIENTED_PROFILE, NATIVE_OBSERVATION_XLS_PROFILE, NATIVE_OBSERVATION_EVIDENCE_PROFILE, NATIVE_OBSERVATION_PROFILE, AUXILIARY_SCOPE_XLS_PROFILE, AUXILIARY_SCOPE_EVIDENCE_PROFILE, AUXILIARY_SCOPE_PROFILE, POSTING_PAIR_XLS_PROFILE, POSTING_PAIR_EVIDENCE_PROFILE, POSTING_PAIR_PROFILE, SOURCE_LEDGER_XLS_PROFILE, SOURCE_LEDGER_EVIDENCE_PROFILE, SOURCE_LEDGER_PROFILE, BANK31_VARIANT_XLS_PROFILE, BANK31_VARIANT_EVIDENCE_PROFILE, BANK31_VARIANT_PROFILE, SOURCE_TEXT_XLS_PROFILE, SOURCE_TEXT_EVIDENCE_PROFILE, SOURCE_TEXT_PROFILE, SOURCE_CONTRACT_XLS_PROFILE, SOURCE_CONTRACT_EVIDENCE_PROFILE, SOURCE_CONTRACT_PROFILE, ZONED_XLS_PROFILE, ZONED_EVIDENCE_PROFILE, ZONED_PROFILE, TIME_ROLE_XLS_PROFILE, TIME_ROLE_EVIDENCE_PROFILE, TIME_ROLE_PROFILE, OPTIONAL_REFERENCE_XLS_PROFILE, OPTIONAL_REFERENCE_EVIDENCE_PROFILE, OPTIONAL_REFERENCE_PROFILE,
                      REFERENCE_ROLE_XLS_PROFILE, REFERENCE_ROLE_EVIDENCE_PROFILE, REFERENCE_ROLE_PROFILE,
                      PRECISE_XLS_PROFILE, PRECISE_EVIDENCE_PROFILE, PRECISE_PROFILE,
                      GUARDED_XLS_PROFILE, GUARDED_EVIDENCE_PROFILE, GUARDED_PROFILE,
                      HEADER_WIDTH_XLS_PROFILE, HEADER_WIDTH_PROFILE,
                      MICROSECOND_XLS_PROFILE, MICROSECOND_PROFILE, XLS_EVIDENCE_PROFILE,
                      EVIDENCE_PROFILE, LEGACY_EVIDENCE_PROFILE, HEADER_PROFILE,
                      CANCELLATION_PROFILE, REFERENCE_PROFILE, IDENTITY_PROFILE)
REFERENCE_PROFILES = frozenset((REFERENCE_PROFILE, *CANCELLATION_PROFILES))
MAX_MEMBERS = 256
EVIDENCE_MAX_MEMBERS = 2048
MAX_MEMBER_BYTES = 256 * 1024 * 1024
MAX_EXPANDED_BYTES = 512 * 1024 * 1024
MAX_RECORDS = 1_000_000
EVIDENCE_MAX_RECORDS = 2_000_000
EVIDENCE_MAX_EXPANDED_BYTES = 1024 * 1024 * 1024
MAX_DEPTH = 2
MEMBER_RETENTION_POLICY = "archive-member-retention-v1"
# Recorded per session: operating-system metadata is never read as a table (it
# is retained as a non-business attachment) and a member that cannot be read is
# retained as an unreadable member instead of failing the whole directory or
# archive. Sessions without it keep their original reading.
MEMBER_ISOLATION_POLICY = "archive-member-isolation-v1"
EMPTY_MEMBER_REASON = "空文件"
DAMAGED_CONTAINER_REASON = "压缩包损坏或不完整"
ENCRYPTED_MEMBER_REASON = "压缩包已加密，需要密码"
# Member names an isolated session reads, so it may retain them as unreadable.
ISOLATED_MEMBER_KINDS = frozenset((".csv", ".tsv", ".txt", ".dat", ".xls", ".xlsx", ".xlsm", ".et", ".html", ".htm",
                                   ".docx", ".pdf", ".zip", ".rar", ".7z"))
ENCRYPTED_ARCHIVE_MESSAGE = "压缩包已加密，需要密码；请解除密码后重新上传"
# The currency notes and defaulted members one package read reports (never stored).
UPLOAD_NOTES_KEY = "_upload_currency_notes"
# Whether one package read kept anything (a table or a document), and what it could not read.
UPLOAD_KEPT_KEY = "_upload_kept"


# The name a chosen directory is stored under; the user never named a file so.
DIRECTORY_ORIGINAL = "目录原件.zip"


def nothing_kept_message(unread):
    listed = "；".join(f"{path}（{reason}）" for path, reason in unread[:5])
    return f"压缩包或文件夹中的文件都已损坏、加密、为空或文字编码无法识别，没有可以收下的资料：{listed}"
# {member path: what became of a PDF member}: its reading's label, why it could not be
# read, or PDF_MEMBER_KEPT. The commit must find what the preview showed.
PDF_MEMBERS_KEY, PDF_MEMBER_KEPT = "_pdf_members", "kept"
# Package limits an upload may exceed as a whole and still be imported in
# batches of whole members, each batch keeping every limit.
BATCH_LIMIT_ERRORS = frozenset(("反馈包成员数超出安全处理范围", "反馈包累计展开量超出安全处理范围", "反馈包记录数超出安全处理范围"))
# Bounds on one upload split into batches: declared members and expansion.
MAX_BATCHED_MEMBERS = 4 * EVIDENCE_MAX_MEMBERS
MAX_BATCHED_EXPANDED_BYTES = 4 * EVIDENCE_MAX_EXPANDED_BYTES
# Whole-package refusals raised while reading one member; isolating them would
# change what the package as a whole is allowed to mean.
_PACKAGE_MEMBER_ERRORS = frozenset((
    "新反馈包包含需使用原规则的旧版交易表，整包未接纳；未降级解释资金记录",
    "反馈包记录数超出安全处理范围",
    # The reader was stopped or could not start: nothing is known of the file.
    pdf_glyphs.CANCELLED, pdf_glyphs.UNAVAILABLE,
))
UNREADABLE_REASON = "intake_member_unreadable"
RETENTION_DETAIL = "member_retention_policy"
INTAKE_ROLE_DETAIL = "intake_material_role"
INTAKE_DECLARED_ROLES = {"account": "account", "registry": "client", "address": "client",
                         "phone": "client", "description": "description", "settlement_bridge": "description",
                         "settlement_scope": "description", "event_reference_scope": "description",
                         "ledger_registration": "client"}
_DECLARED_SCHEMAS = {
    ("名称", "证件类型", "证件号码", "开户账号", "开户机构", "适用期间"): ("account", 6),
    ("登记主体", "证件类型", "证件号码", "登记编号"): ("registry", 4),
    ("地址用途", "地址文本", "关联主体编号", "有效起日", "有效止日"): ("address", 4),
    table_import.table_source_roles.DATED_ACCOUNT_REGISTRY: ("ledger_registration", 7),
}
_UNREADABLE_MEMBER_ERRORS = {
    "CSV编码无法安全识别",
    "CSV引号或记录结构损坏，文件未接纳",
    "反馈包辅助CSV结构损坏，整包未接纳",
    "CSV分隔符存在歧义，无法安全识别",
    "CSV已识别表头与数据列数不一致，文件未接纳",
    "Excel工作簿损坏、加密或格式不受支持",
}


_SPLIT_SUFFIXES = frozenset((".csv", ".tsv", ".txt", ".xlsx", ".xls"))
# Members that wait for an earlier table may keep this many bytes.
_WAITING_BYTES = 64 * 1024 * 1024
_TRANSACTION = frozenset(table_import.BANK_FEEDBACK_32_COLUMNS)
AUXILIARY_SCHEMAS = {
    "manifest": tuple("任务流水号 银行名称 主体类别 证账号码 账卡号 发送时间 反馈时间 反馈结果 入库状态 请求单号 查询结果".split()),
    "client": tuple("客户名称 证照类型 证照号码 住址地址 单位地址 联系电话 联系手机 单位电话 住宅电话 工作单位 邮箱地址 代办人姓名 代办人证件类型 代办人证件号码 国税纳税号 地税纳税号 法人代表 法人代表证件类型 法人代表证件号码 出生日期 户籍地址 客户工商执照号码".split()),
    "account": tuple("账户开户名称 开户人证件号码 交易卡号 交易账号 账号开户时间 账户余额 可用余额 币种 开户网点代码 开户网点 账户状态 炒汇标志名称 销户日期 账户类型 开户联系方式 通信地址 联系电话 代理人 代理人电话 备注 开户省份 开户城市 账号开户银行 客户代码 法人代表 客户工商执照号码 法人代表证件号码 住宅地址 邮政编码 代办人证件号码 邮箱地址 关联资金账户 地税纳税号 单位电话 代办人证件类型 住宅电话 法人代表证件类型 国税纳税号 单位地址 工作单位 销户网点 最后交易时间 账户销户银行".split()),
    "subaccount": tuple("开户账号 子账户账号 余额 可用余额 子账户类别 币种 钞汇标识 账户状态 账户序号".split()),
    "freeze": tuple("账号 冻结措施类型 冻结金额 冻结机关 冻结开始日期 冻结截止日期 措施序号 备注".split()),
}
_AUXILIARY = {frozenset(columns): role for role, columns in AUXILIARY_SCHEMAS.items()}
_SOURCE_AUXILIARY = {frozenset(names): role for role, names in [('account', ['账户开户名称', '开户人证件号码', '交易卡号', '交易账号', '账号开户时间', '账户余额', '可用余额', '币种', '开户网点代码', '开户网点', '账户状态', '钞汇标志名称', '开户人证件类型', '销户日期', '账户类型', '开户联系方式', '通信地址', '联系电话', '代理人', '代理人电话', '备注', '开户省份', '开户城市', '账号开户银行', '客户代码', '法人代表', '客户工商执照号码', '法人代表证件号码', '住宅地址', '邮政编码', '代办人证件号码', '邮箱地址', '关联资金账户', '地税纳税号', '单位电话', '代办人证件类型', '住宅电话', '法人代表证件类型', '国税纳税号', '单位地址', '工作单位', '销户网点', '最后交易时间', '账户销户银行', '任务流水号']), ('freeze', ['银行名称', '账号', '冻结措施类型', '冻结措施类型名称', '冻结金额', '冻结机关', '冻结开始日期', '冻结截止日期', '措施序号', '备注', '任务流水号', '查控主体类别']), ('client', ['客户名称', '证照类型', '证照号码', '单位地址', '联系电话', '联系手机', '单位电话', '住宅电话', '工作单位', '邮箱地址', '代办人姓名', '代办人证件类型', '代办人证件号码', '国税纳税号', '地税纳税号', '法人代表', '法人代表证件类型', '法人代表证件号码', '出生日期', '户籍地址', '客户工商执照号码']), ('subaccount', ['银行名称', '开户账号', '子账户账号', '余额', '可用余额', '子账户类别', '子账户序号', '币种', '钞汇标识', '账户状态', '账户人姓名', '账户序号', '备注']), ('client', ['开户名称', '证照类型', '证照号码', '联系电话']), ('client', ['开户名称', '证照类型', '证照号码', '住宅地址', '住宅电话']), ('manifest', ['任务流水号', '银行名称', '主体类别', '证账号码', '账卡号', '发送时间', '反馈时间', '反馈结果', '反馈非明细结果', '反馈明细结果', '入库时间', '入库状态', '请求单号', '查询结果'])]}



def _header(payload, *, delimiter=","):
    encodings = ("utf-16",) if payload.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "gb18030")
    for encoding in encodings:
        try:
            text = codecs.getincrementaldecoder(encoding)(errors="strict").decode(payload[:65536], final=False)
            row = next(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
            return [cell.strip() for cell in row], encoding
        except (UnicodeError, csv.Error, StopIteration):
            continue
    return [], None


def _auxiliary_role(header, profile):
    """Keep strict CSV eligibility and the final archive role on one grammar."""
    signature = frozenset(header)
    known_auxiliary = signature in _AUXILIARY or any(
        name != "transaction" and signature == frozenset(names)
        for name, names in feedback_import.SCHEMAS.items())
    native_observations = profile in table_import.NATIVE_OBSERVATION_PROFILES
    source_auxiliary = (profile in table_import.SOURCE_CONTRACT_PROFILES
        and signature in _SOURCE_AUXILIARY
        and not (profile in table_import.AUXILIARY_SCOPE_PROFILES and known_auxiliary)
        and not (native_observations and _SOURCE_AUXILIARY.get(signature) in {"account", "subaccount"}))
    role = (_SOURCE_AUXILIARY.get(signature) if source_auxiliary else _AUXILIARY.get(signature)) if len(header) == len(set(header)) else None
    if (profile in EVIDENCE_PROFILES or native_observations) and role is None:
        if native_observations:
            from . import evidence_resolution
            role = evidence_resolution.classify_auxiliary(header, native_observations=True)
        role = role or next((name for name, names in feedback_import.SCHEMAS.items() if name != "transaction" and signature == frozenset(names)), None)
        role = {"task": "manifest", "address": "client", "phone": "client"}.get(role, role)
    if (role is None and table_import.table_structure_reading.stated_totals_and_parties()
            and table_import.table_structure_reading.priority_material(header)):
        role = "priority"
    return role, source_auxiliary


def should_parse(source, *, native_observations=False, retain_opaque=False):
    """Only the new envelope family opts in; historical flat profiles stay put."""
    try:
        source.seek(0)
        with rar_archive.open_archive(source) as archive:
            infos = archive.infolist()
            leaves = [info for info in infos if not info.is_dir()]
            if retain_opaque and leaves and (
                    any(info.filename.lower().endswith(".pdf") for info in leaves)
                    or not any(info.filename.lower().endswith(".csv") for info in leaves)):
                return True
            if any(info.filename.lower().endswith((".xlsx", ".xls", ".txt", ".tsv")) for info in infos):
                return True
            # A member of any other kind (PDF, image, a suffixless fixed-width
            # file) is read like a directory member: retained and listed as
            # not imported, never a reason to refuse the whole package.
            if any(not info.is_dir() and not system_metadata(info.filename)
                   and PurePosixPath(info.filename).suffix.lower() not in {".csv", ".zip", ".rar"} for info in infos):
                return True
            legacy, ordinary = False, False
            unreadable = False
            for info in infos:
                if (info.filename.lower().endswith(".csv") and not info.flag_bits & 1
                        and not system_metadata(info.filename)):
                    with archive.open(info) as stream:
                        sample = stream.read(65536)
                    if retain_opaque:
                        from .services import trial_delayed_pair
                        if trial_delayed_pair.declaration_header(sample):
                            return True
                    header, _ = _header(sample)
                    legacy = legacy or frozenset(header) == frozenset(feedback_import.COLUMNS)
                    ordinary = ordinary or bool(header and frozenset(header) not in {frozenset(value) for value in feedback_import.SCHEMAS.values()})
                    # An empty or undecodable CSV is listed as not imported by the table reading.
                    unreadable = unreadable or not header
            if native_observations and legacy:
                return True
            if (ordinary or unreadable) and not legacy:
                return True
            if any(not info.is_dir() and info.filename.lower().endswith((".zip", ".rar")) for info in infos):
                return True
            for info in infos:
                if info.filename.lower().endswith(".csv") and not info.flag_bits & 1:
                    with archive.open(info) as stream:
                        header, _ = _header(stream.read(65536))
                    if len(header) == len(_TRANSACTION) and frozenset(header) == _TRANSACTION:
                        return True
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError):
        return False
    finally:
        source.seek(0)
    return False


def system_metadata(path):
    """Finder/Explorer bookkeeping files carry no statement content."""
    parts = path.split("/")
    name = parts[-1]
    return "__MACOSX" in parts[:-1] or name.startswith("._") or name.casefold() in {".ds_store", "thumbs.db"}


def encrypted(source):
    """Whether a ZIP or 7z needs a password; malformed input is left to the reader."""
    try:
        source.seek(0)
        if rar_archive.is_rar(source):
            return False
        with rar_archive.open_archive(source) as archive:
            return any(info.flag_bits & 1 for info in archive.infolist())
    except rar_archive.EncryptedArchive:
        return True
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError):
        return False
    finally:
        source.seek(0)


def leaf_readings(source):
    """The reading of every leaf, by its name and leading bytes (nested containers opened).

    A damaged or locked nested container stands as its own leaf: it is listed
    as not imported. None means the listing itself breaks a limit or rule,
    which the reading then reports for the whole upload.
    """
    try:
        source.seek(0)
        return set(_leaf_suffixes(source, peek=True))
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError):
        return None
    finally:
        source.seek(0)


def needs_directory_rules(source, readings=None):
    """A table archive with a leaf the CSV-only reading cannot take is read like a directory."""
    readings = leaf_readings(source) if readings is None else readings
    return bool(readings) and any(reading != ".csv" for reading in readings)


def member_batches(source):
    """Top-level members in archive order, packed into batches within the CSV-only limits.

    Only the listing is read. A nested container stays one member of its
    batch. The batch reading re-validates every member and limit.
    """
    source.seek(0)
    try:
        with rar_archive.open_archive(source) as archive:
            batches, current, size, total, count, names = [], [], 0, 0, 0, set()
            for info in archive.infolist():
                name = _path(info.orig_filename)
                if name in names:
                    raise table_import.TableImportError("反馈包包含重复成员路径")
                names.add(name)
                if info.flag_bits & 1:
                    raise table_import.TableImportError(ENCRYPTED_ARCHIVE_MESSAGE)
                if stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK:
                    raise table_import.TableImportError("反馈包不接受加密成员或符号链接")
                if info.is_dir():
                    continue
                if not 0 <= info.file_size <= MAX_MEMBER_BYTES:
                    raise table_import.TableImportError("反馈包单成员超出安全处理大小")
                count, total = count + 1, total + info.file_size
                if count > MAX_BATCHED_MEMBERS:
                    raise table_import.TableImportError(_batched_limit_message("members"))
                if total > MAX_BATCHED_EXPANDED_BYTES:
                    raise table_import.TableImportError(_batched_limit_message("expanded"))
                if current and (len(current) >= MAX_MEMBERS or size + info.file_size > MAX_EXPANDED_BYTES):
                    batches.append(current)
                    current, size = [], 0
                current.append(info.orig_filename)
                size += info.file_size
            return batches + [current] if current else batches
    except rar_archive.EncryptedArchive:
        raise table_import.TableImportError(ENCRYPTED_ARCHIVE_MESSAGE) from None
    except rar_archive.ArchiveLimitError as error:
        # The same limits, in the same words, whatever the archive format.
        raise table_import.TableImportError(_batched_limit_message(error.kind)) from None
    except (zipfile.BadZipFile, RuntimeError, OSError, ValueError) as error:
        if isinstance(error, table_import.TableImportError):
            raise
        raise table_import.TableImportError("反馈包读取或完整性校验失败，整包未接纳") from None
    finally:
        source.seek(0)


def _entry_limits(profile):
    """The entries and unpacked bytes one reading takes."""
    return ((EVIDENCE_MAX_MEMBERS, EVIDENCE_MAX_EXPANDED_BYTES) if profile in EVIDENCE_PROFILES
            else (MAX_MEMBERS, MAX_EXPANDED_BYTES))


def listed_over_limit(source, profile):
    """Whether the listing already shows that one reading stops at a limit and batches follow.

    It only chooses the way: every reading still counts what it opens. A listing
    that cannot be read, or leaves nothing to split, is left to the reading.
    So is a directory: one reading takes more of it than a batch holds, and
    finds paths that repeat across batches.
    """
    if profile in EVIDENCE_PROFILES:
        return False
    member_limit, expanded_limit = _entry_limits(profile)
    try:
        source.seek(0)
        with rar_archive.open_archive(source) as archive:
            entries = archive.infolist()
            sizes = [info.file_size for info in entries if not info.is_dir()]
            names = [info.filename for info in entries]
            nested = tuple(f"{name}/" for name in names if name.lower().endswith((".zip", ".rar", ".7z")))
            if nested and any(name.startswith(nested) for name in names):
                return False  # A path beside a nested archive may repeat one inside it.
            return len(sizes) > 1 and (len(entries) > member_limit or sum(sizes) > expanded_limit)
    except (zipfile.BadZipFile, RuntimeError, OSError, ValueError):
        return False
    finally:
        source.seek(0)


def write_batch(source, names, target):
    """Copy the named top-level members, bytes and paths unchanged, into a new ZIP."""
    source.seek(0)
    try:
        with rar_archive.open_archive(source, decoded_limit=MAX_BATCHED_EXPANDED_BYTES) as archive, \
                zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as output:
            members = {info.orig_filename: info for info in archive.infolist()}
            for name in names:
                info, size = members[name], 0
                entry = zipfile.ZipInfo(_path(name), date_time=(1980, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                with archive.open(info) as leaf, output.open(entry, "w") as sink:
                    while block := leaf.read(min(1024 * 1024, MAX_MEMBER_BYTES - size + 1)):
                        size += len(block)
                        if size > MAX_MEMBER_BYTES:
                            raise table_import.TableImportError("反馈包单成员超出安全处理大小")
                        sink.write(block)
                if size != info.file_size:
                    raise table_import.TableImportError("反馈包成员大小校验失败")
    except (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, RuntimeError, OSError, ValueError) as error:
        if isinstance(error, table_import.TableImportError):
            raise
        raise table_import.TableImportError("反馈包读取或完整性校验失败，整包未接纳") from None
    finally:
        source.seek(0)
    target.seek(0)


def _batched_limit_message(kind):
    if kind == "expanded":
        return f"压缩包声明展开量超过 {MAX_BATCHED_EXPANDED_BYTES // 1024 ** 3} GiB 的安全处理上限，请拆分后上传"
    return f"压缩包成员数超过 {MAX_BATCHED_MEMBERS} 个的安全处理上限，请拆分后上传"


_LIMIT_MESSAGES = {"members": "反馈包成员数超出安全处理范围", "member": "反馈包单成员超出安全处理大小",
                   "expanded": "反馈包累计展开量超出安全处理范围"}


def _open_nested(payload, decoded_limit, count_limit):
    """A nested archive decoded once and verified: (reason it cannot be read, None) or (None, archive).

    Damage and encryption are reasons to list it; a size or member limit, or
    running out of time, is not: those refuse the upload with their own message.
    """
    try:
        return None, rar_archive.SpooledArchive(io.BytesIO(payload), decoded_limit=decoded_limit,
                                                member_limit=MAX_MEMBER_BYTES, count_limit=count_limit)
    except rar_archive.EncryptedArchive:
        return ENCRYPTED_MEMBER_REASON, None
    except rar_archive.ArchiveLimitError as error:
        raise table_import.TableImportError(_LIMIT_MESSAGES[error.kind]) from None
    except rar_archive.ArchiveTimeout as error:
        raise table_import.TableImportError(str(error)) from None
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, OSError, RuntimeError, ValueError) as error:
        if isinstance(error, table_import.TableImportError):
            raise
        return DAMAGED_CONTAINER_REASON, None


class _ProfileLimit(ValueError):
    """The listing breaks a limit; the reading reports it for the whole upload."""


def _leaf_suffixes(stream, depth=0, budget=None, *, peek=False):
    # The reading is chosen for the whole upload, also when it will be split
    # into batches: list up to the batching bounds, not one reading's budget.
    budget = {"members": 0, "bytes": 0} if budget is None else budget
    with rar_archive.open_archive(stream, decoded_limit=max(MAX_BATCHED_EXPANDED_BYTES - budget["bytes"], 0)) as archive:
        names = set()
        for info in archive.infolist():
            budget["members"] += 1
            if budget["members"] > MAX_BATCHED_MEMBERS:
                raise _ProfileLimit("profile_member_limit")
            name = _path(info.orig_filename)
            if name in names or stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK:
                raise _ProfileLimit("invalid_profile_member")
            if info.flag_bits & 1:
                if depth == 0:
                    raise _ProfileLimit("invalid_profile_member")
                raise rar_archive.EncryptedArchive(ENCRYPTED_MEMBER_REASON)
            names.add(name)
            if info.is_dir() or system_metadata(name):
                continue
            if not 0 <= info.file_size <= MAX_MEMBER_BYTES:
                raise _ProfileLimit("profile_member_size_limit")
            budget["bytes"] += info.file_size
            if budget["bytes"] > MAX_BATCHED_EXPANDED_BYTES:
                raise _ProfileLimit("profile_expanded_size_limit")
            suffix = PurePosixPath(name).suffix.lower()
            if suffix in rar_archive.ARCHIVE_SUFFIXES:
                if depth >= MAX_DEPTH:
                    raise _ProfileLimit("profile_depth_limit")
                with archive.open(info) as member:
                    payload = member.read(MAX_MEMBER_BYTES + 1)
                if len(payload) != info.file_size:
                    raise ValueError("profile_member_size_mismatch")
                if suffix == ".rar" and not rar_archive.is_rar(io.BytesIO(payload)):
                    continue  # An opaque historical attachment keeps its own disposition.
                if suffix == ".7z" and not rar_archive.is_7z(io.BytesIO(payload)):
                    yield suffix
                    continue
                try:
                    nested = list(_leaf_suffixes(io.BytesIO(payload), depth + 1, budget, peek=peek))
                except _ProfileLimit:
                    raise
                except (zipfile.BadZipFile, ValueError, OSError, RuntimeError):
                    yield suffix  # A damaged or locked container is listed as one unreadable member.
                    continue
                if suffix == ".7z":
                    yield suffix  # Only the directory reading opens a nested 7z.
                yield from nested
            elif peek and suffix in table_xls.READING_NAMES:
                with archive.open(info) as leaf:
                    yield member_reading(name, leaf.read(4096))
            else:
                yield member_reading(name)


# WPS .et, HTML and DOCX tables are read behind BIFF, .xlsm as XLSX, DAT as text.
_NAMED_READINGS = {".et": ".xls", ".xlsm": ".xlsx", ".html": ".xls", ".htm": ".xls", ".docx": ".xls", ".dat": ".txt"}


def member_reading(name, head=None):
    """The reader of a leaf: by its leading bytes for a workbook name when ``head`` is given, else by its name."""
    suffix = PurePosixPath(name).suffix.lower()
    if head is not None and suffix in table_xls.READING_NAMES:
        return table_xls.detected_suffix(head, suffix)
    return _NAMED_READINGS.get(suffix, suffix)


def evidence_profile(source):
    """Opt actual XLS members into the XLS-capable profile without reading business table payloads.

    Only nested container payloads are opened to inspect their member
    metadata. The normal parser still validates every leaf and owns the public
    error. A container by itself must not upgrade historical CSV interpretation.
    """
    try:
        source.seek(0)
        if any(suffix == ".xls" for suffix in _leaf_suffixes(source)):
            return BANK_SOURCE_XLS_PROFILE
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError):
        pass  # The normal parser owns archive validation and its public error.
    finally:
        source.seek(0)
    return BANK_SOURCE_EVIDENCE_PROFILE


# {member path: its display name} where the two differ (display_name); shown, never matched.
MEMBER_NAMES_KEY = "_member_names"


def display_name(info):
    """The member name as its writer meant it, for display only; the member path stays the raw name.

    A zip member without the UTF-8 flag (0x800) is decoded as cp437 by
    zipfile. Its Info-ZIP Unicode path field (0x7075) wins where present;
    otherwise the original bytes are decoded strictly as UTF-8, then GB18030.
    Anything else, or a name that does not decode, is shown as read.
    """
    name = info.orig_filename
    if not isinstance(info, zipfile.ZipInfo) or info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    extra = info.extra or b""
    while len(extra) >= 4:
        kind, size = struct.unpack("<HH", extra[:4])
        field, extra = extra[4:4 + size], extra[4 + size:]
        # Only a field written for this very header name (its CRC-32) names it.
        if kind == 0x7075 and size >= 5 and field[0] == 1 and struct.unpack("<I", field[1:5])[0] == zlib.crc32(raw):
            try:
                return field[5:].decode("utf-8")
            except UnicodeDecodeError:
                break
    for encoding in ("utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return name


def _path(name):
    if (not isinstance(name, str) or not name or len(name) > 4096 or "\\" in name
            or ":" in name or any(ord(c) < 32 or ord(c) == 127 for c in name)
            or name.startswith("/") or any(part in ("", ".", "..") for part in name.rstrip("/").split("/"))):
        raise table_import.TableImportError("反馈包包含不安全或不明确的成员路径")
    return name.rstrip("/")


_STANDALONE_FEEDBACK_FIELDS = {
    "phone": ("联系电话",),
    "manifest": ("任务流水号", "反馈结果", "查询结果"),
}
_PHONE_TEXT = re.compile(r"\+?[0-9()（） -]{5,30}")
_TASK_REFERENCE = re.compile(r"[A-Za-z0-9_-]{2,64}")


def _reported_feedback(role, values):
    text = values[0].strip()
    if role == "manifest":
        # Retain the original result, even negative ones, with its task.
        # The qualified task key has a nonzero serial component.
        return bool(_TASK_REFERENCE.fullmatch(text) and any(char in "123456789" for char in text)
                    and all(value.strip() for value in values[1:]))
    return bool(_PHONE_TEXT.fullmatch(text) and sum(char in "0123456789" for char in text) >= 5
                and any(char in "123456789" for char in text))


def _auxiliary(payload, path, header, encoding, role, *, evidence=False, native_observations=False, delimiter=",",
               standalone_feedback=False, checked_rows=None):
    try:
        if checked_rows is None:
            text = payload.decode(encoding, errors="strict")
            csv.field_size_limit(max(csv.field_size_limit(), table_import.MAX_FIELD))
            if table_import.table_structure_reading.bare_quotes():
                text = table_import.table_quotes.readable(text)
            if standalone_feedback:
                feedback_import._validate_csv_quotes(text, delimiter)
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
            next(reader)
        else:
            reader = iter(checked_rows)
        if standalone_feedback:
            feedback_columns = [header.index(field) for field in _STANDALONE_FEEDBACK_FIELDS[role]]
        digest = hashlib.sha256(payload).hexdigest()
        records, ended = [], False
        from . import table_contracts
        contract_details = table_contracts.compile_contract({}).details() if evidence else {}
        for position, cells in enumerate(reader, start=2):
            if len(records) >= (EVIDENCE_MAX_RECORDS if evidence else MAX_RECORDS) or any(len(cell) > table_import.MAX_FIELD for cell in cells):
                raise table_import.TableImportError("反馈包记录或字段超出安全处理范围")
            valid = len(cells) == len(header)
            reason = "auxiliary_table" if valid else "column_count_mismatch"
            disposition = "auxiliary" if valid else "unresolved"
            detail = "辅助来源资料，不生成资金流水" if valid else "辅助记录列数与表头不一致"
            # An export that drops or adds a separator in every line leaves its freeze and feedback
            # material what it is: no posting (F84). Its cells are kept, not read by column.
            # It ends where another table may begin: from there on every line waits.
            material = (not standalone_feedback and checked_rows is None
                        and role in table_import.table_structure_reading.MATERIAL_ROLES
                        and table_import.table_structure_reading.stated_totals_and_parties())
            ended = ended or material and table_import.material_ends(cells, header, role, valid)
            if ended:
                valid, reason, disposition, detail = False, "column_count_mismatch", "unresolved", "辅助记录列数与表头不一致"
            uneven = material and not valid and not ended
            if uneven:
                reason, disposition = "auxiliary_table", "auxiliary"
                detail = table_import.table_structure_reading.UNEVEN_MATERIAL_TEXT
            if standalone_feedback:
                repeated = [cell.strip() for cell in cells] == header
                if not valid or table_import._locate_header([cells], table_import.VOUCHER_REFERENCE_PROFILE)[0] is not None:
                    # A different physical region stays on the complete ordinary path.
                    return None
                if repeated:
                    disposition, reason, detail = "non_transaction", "repeated_header", "重复表头，无新增资料记录"
                else:
                    if not _reported_feedback(role, [cells[column] for column in feedback_columns]):
                        # An unproved row can be a changed header or another
                        # table. Never carry the first header's role past it.
                        return None
                    valid = True
                    disposition, reason, detail = "auxiliary", "auxiliary_table", "原报反馈资料，不生成资金流水"
            records.append({"record_no": len(records) + 1, "member_path": path, "source_row": position,
                            "record_key": table_import.record_key(path, digest, position),
                            "disposition": disposition, "reason_code": reason,
                            "details": {"sheet": "", "source_row": str(position), "source_role": role,
                                        "financial_effect": "not_a_flow" if valid or uneven else "undetermined",
                                        "reason": detail, **contract_details}})
            if valid and evidence:
                from . import evidence_resolution
                value = evidence_resolution.auxiliary_evidence(header, cells, role, native_observations=native_observations)
                if value:
                    records[-1]["details"][evidence_resolution.DETAIL_FIELD] = value
    except (UnicodeError, csv.Error, StopIteration, feedback_import.FeedbackImportError):
        raise table_import.TableImportError("反馈包辅助CSV结构损坏，整包未接纳") from None
    return {"rows": [], "records": records,
            "members": [{"member_path": path, "role": "auxiliary", "sha256": digest,
                         "size_bytes": len(payload), "encoding": encoding, "row_count": len(records)}],
            "documents": [{"member_path": path, "sheet": "", "header_row": 1, "row_count": len(records), "role": role}],
            "mapping_evidence": [], "columns": [], "mapping": {}, "mode": "B"}


def _intake_aux_role(header, role):
    for section in ("address", "phone"):
        if frozenset(header) == frozenset(feedback_import.SCHEMAS[section]):
            return section
    return role


def _declare_intake_role(part, role):
    document = part["documents"][0]
    document.update(intake_role=role, source_rows=document["row_count"] + 1)
    for record in part["records"]:
        record["details"][INTAKE_ROLE_DETAIL] = role


def _settlement_intake(payload, path, declaration):
    from .services import trial_delayed_pair

    encoding, header = declaration
    try:
        trial_delayed_pair.read_declarations(payload)
        part = _auxiliary(payload, path, header, "utf-8-sig", "description")
    except (ValueError, csv.Error):
        part = import_attachments.plan(payload, path)
        part["records"][0].update(disposition="unresolved", reason_code=trial_delayed_pair.COVERAGE_REASON,
            details={"source_role": "description", "source_row": "1", "sheet": "", "financial_effect": "undetermined",
                     "reason": "清算对应表已保留。内容受损、作用域不完整或超出核证范围，请打开原件核对。"})
        part["members"][0].update(role="auxiliary", encoding=encoding)
        part["documents"][0].update(role="description", sheet="", header_row=1)
    else:
        for record in part["records"]:
            if record["disposition"] == "auxiliary":
                record["details"]["reason"] = "独立清算对应声明，供双侧原始过账核对"
    _declare_intake_role(part, trial_delayed_pair.ROLE)
    part["documents"][0].update(columns=table_import._columns(header), header_rows=[1],
                                source_rows=max((row["source_row"] for row in part["records"]), default=1))
    return part


def _reference_scope_intake(payload, path, statement):
    role, _, verified = statement
    plan = import_attachments.plan(payload, path)
    plan["records"][0].update(disposition="auxiliary", reason_code="auxiliary_table", details={
        "source_role": "description", "source_row": "1", "sheet": "", "financial_effect": "not_a_flow",
        "reason": ("跨账簿来源范围及时间口径声明" if verified
                   else "已保留范围说明，尚缺可核证的完整作用范围、流水绑定或时间口径。"),
    })
    plan["members"][0].update(role="auxiliary", encoding="utf-8-sig")
    plan["documents"][0].update(role="description", sheet="", header_row=None)
    _declare_intake_role(plan, role)
    return plan


def _declared_intake_table(payload, path, header, encoding, delimiter):
    declared = _DECLARED_SCHEMAS.get(tuple(header))
    if declared is None or not encoding:
        return None
    role, required = declared
    try:
        reader = csv.reader(io.StringIO(table_import.table_quotes.readable(payload.decode(encoding, errors="strict")),
                                        newline=""), delimiter=delimiter, strict=True)
        next(reader)
        for row in reader:
            if len(row) != len(header) or not all(value.strip() for value in row[:required]):
                return None
            if role == "ledger_registration":
                table_import.table_source_roles.dated_account_record(row)
    except (ValueError, csv.Error, StopIteration):
        return None
    part = _auxiliary(payload, path, header, encoding, INTAKE_DECLARED_ROLES[role], delimiter=delimiter)
    _declare_intake_role(part, role)
    return part


def _original_description(payload, path, lines):
    from . import balance_chain
    from .services import trial_trace_decision

    part = import_attachments.plan(payload, path)
    record = part["records"][0]
    record.update(disposition="auxiliary", reason_code="auxiliary_table")
    record["details"] = {"source_role": "description", "source_row": "1", "sheet": "",
                         "financial_effect": "not_a_flow", "reason": "原文声明作用域的说明资料",
                         INTAKE_ROLE_DETAIL: "description"}
    # The balance meaning it states travels with the record (and the package),
    # so readers never reopen the original (balance chain veto).
    if statement := trial_trace_decision.balance_statement(payload):
        record["details"][balance_chain.STATEMENT_FIELD] = statement
        part[trial_trace_decision.MEANING_PLAN_KEY] = trial_trace_decision.MEANING_EXTRACTOR
    part["members"][0].update(role="auxiliary", encoding="utf-8-sig")
    part["documents"][0].update(role="description", sheet="", source_rows=len(lines), intake_role="description")
    return part


def _trial_narrative_note(payload, path):
    from .services import trial_pair_decision, trial_trace_decision

    if not (trial_trace_decision.intake_description(payload) or trial_pair_decision.intake_description(payload)):
        return None
    return _original_description(payload, path, payload.decode("utf-8-sig").splitlines())


def _scoped_note(payload, path):
    if len(payload) > 4096 or PurePosixPath(path).suffix.lower() != ".txt":
        return None
    try:
        lines = payload.decode("utf-8-sig", errors="strict").splitlines()
    except UnicodeError:
        return None
    if not 3 <= len(lines) <= 24 or lines[0] not in ("SYNTHETIC NOTES", "FIELD NOTES", "MATERIAL NOTES"):
        return None
    match = re.fullmatch(r"Scope: ([A-Za-z0-9][A-Za-z0-9_./-]{0,250}) only\.", lines[1])
    if not match:
        return None
    try:
        _path(match[1])
    except table_import.TableImportError:
        return None
    return _original_description(payload, path, lines)


_SUBACCOUNT_DISTINCT_FIELDS = {"子账户序号", "子账户类别", "子账户类型"}
_SUBACCOUNT_UNTYPED_HEADINGS = {"账号", "帐号", "账卡号", "帐卡号"}


def direct_subaccount_feedback(source, suffix):
    """Register the explicit source report and preserve its physical child fields."""
    if suffix != ".csv":
        return None
    source.seek(0)
    sample = source.read(65536)
    source.seek(0)
    header, encoding = _header(sample, delimiter="\t")
    names = set(header)
    if ("子账户账号" not in names or "" in names or len(names) != len(header)
            or not (names & _SUBACCOUNT_DISTINCT_FIELDS)):
        return None
    from . import evidence_resolution

    # Standalone material can retain a generic source number without claiming
    # it is an opening account. Physical labels must describe one closed area.
    canonical = evidence_resolution.classify_auxiliary(header, native_observations=True) == "subaccount"
    report_fields = (set(feedback_import.SCHEMAS["subaccount"]) | set(AUXILIARY_SCHEMAS["subaccount"])
                     | set(table_import.table_source_roles._SUBACCOUNT) | _SUBACCOUNT_UNTYPED_HEADINGS
                     | _SUBACCOUNT_DISTINCT_FIELDS)
    if not canonical and not names <= report_fields:
        return None
    payload = table_import._bytes(source)
    source.seek(0)
    text, detected = table_import._csv_text(payload)
    if encoding != detected:
        return None
    try:
        feedback_import._validate_csv_quotes(text, "\t")
        parsed = table_import._collect_rows(csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True))
    except (csv.Error, feedback_import.FeedbackImportError):
        return None
    if (len(parsed) < 2 or [cell.strip() for cell in parsed[0]] != header
            or table_import._locate_header(parsed, table_import.VOUCHER_REFERENCE_PROFILE)[0] is not None):
        return None
    body = parsed[1:]
    child = header.index("子账户账号")
    sequence = header.index("子账户序号") if "子账户序号" in names else None
    note = header.index("备注") if "备注" in names else None
    # Unproved or repeated headers cannot extend the first area's role. A
    # complete row may separately report a sequence without an account value.
    for cells in body:
        if len(cells) != len(header) or note is not None and cells[note].strip():
            return None
        if not (table_import._account_material_value(cells[child])
                or sequence is not None and table_import._account_material_value(cells[sequence])):
            return None
    profile = table_import.STANDALONE_SUBACCOUNT_PROFILE
    columns = table_import._columns(header, profile)
    plan = _auxiliary(payload, "table.csv", header, encoding, "subaccount", delimiter="\t", checked_rows=body)
    plan["documents"][0].update(columns=columns, header_rows=[1], source_rows=len(parsed))
    for record in plan["records"]:
        record["details"][table_import.SUBACCOUNT_RELATION_DETAIL] = table_import.SUBACCOUNT_MATERIAL_ONLY
        record["details"]["reason"] = "原报子账户资料，主子账号关系未获核证"
    fields = [("reported_child_account", child)]
    if sequence is not None:
        fields.append(("reported_child_sequence", sequence))
    plan["mapping_evidence"] = [
        {"member_path": "table.csv", "header_row": 1, "field": field, "column": columns[index],
         "column_index": index + 1, "candidate_count": 1, "basis": "source_subaccount_report"}
        for field, index in fields
    ]
    plan.update(profile=profile, sheet="")
    table_cancellations.refresh_stats(plan)
    return plan


_SUBACCOUNT_SOURCE_FIELDS = {
    "账号": "account", "帐号": "account", "账户号": "account",
    "开户账号": "reported_opening_account_field", "主账户账号": "reported_opening_account_field",
    "卡号": "card", "账卡号": "reported_account_or_card", "帐卡号": "reported_account_or_card",
    "子账户账号": "reported_child_account", "子账户号": "reported_child_account", "子账号": "reported_child_account",
    "序号": "reported_sequence", "账户序号": "reported_sequence", "子账户序号": "reported_child_sequence",
    "查询账号": "reported_query_account", "查询帐号": "reported_query_account", "查询账户号": "reported_query_account",
    "查询卡号": "reported_query_card", "查询账卡号": "reported_query_identifier",
    "查询用途": "reported_query_purpose", "查询类型": "reported_query_purpose", "查询对象名称": "reported_query_name",
    "备注": "remark", "说明": "remark",
}
_LEGACY_SUBACCOUNT_SOURCE_FIELDS = {
    **_SUBACCOUNT_SOURCE_FIELDS,
    "银行名称": "reported_subaccount_bank", "余额": "reported_subaccount_balance",
    "账户余额": "reported_subaccount_balance", "可用余额": "reported_subaccount_available",
    "子账户类别": "reported_subaccount_category", "子账户类型": "reported_subaccount_category",
    "币种": "reported_subaccount_currency", "钞汇标识": "reported_subaccount_cash_flag",
    "钞汇标志": "reported_subaccount_cash_flag", "账户状态": "reported_subaccount_status",
}
_SUBACCOUNT_BALANCE_FIELDS = {"reported_subaccount_balance", "reported_subaccount_available"}
_SUBACCOUNT_BALANCE_PENDING = "reported_subaccount_balance_pending"
_SUBACCOUNT_ACCOUNT_ROLES = {"account", "reported_opening_account_field"}
_SUBACCOUNT_SEQUENCE_ROLES = {"reported_sequence", "reported_child_sequence"}
_SUBACCOUNT_CONTEXT_ROLES = _SUBACCOUNT_ACCOUNT_ROLES | {"card", "reported_account_or_card",
    "reported_query_account", "reported_query_card", "reported_query_identifier"}
_SUBACCOUNT_ROW_FIELDS = _SUBACCOUNT_CONTEXT_ROLES | _SUBACCOUNT_SEQUENCE_ROLES | {"reported_child_account"}
_SUBACCOUNT_PENDING_FIELD = "reported_subaccount_field_pending"


def reported_subaccount_identifier(value):
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value) and any(c in "123456789" for c in value))


def _subaccount_field_value(role, raw):
    value = raw.strip()
    if role in _SUBACCOUNT_SEQUENCE_ROLES:
        return len(value) <= 64 and value.isascii() and value.isdecimal()
    if role in {"reported_query_purpose", "reported_query_name", "remark"}:
        return bool(value)
    if role in _SUBACCOUNT_BALANCE_FIELDS:
        amount, issue = table_import._money(value, {"factor": Decimal(1)})
        return amount is not None and not issue
    if role in {"reported_subaccount_bank", "reported_subaccount_category", "reported_subaccount_currency",
                "reported_subaccount_cash_flag", "reported_subaccount_status"}:
        return bool(value)
    if role == "reported_child_account":
        return reported_subaccount_identifier(value)
    return len(value) <= 64 and table_import._account_material_value(value)


def _has_subaccount_row_values(cells):
    return any(role in _SUBACCOUNT_ROW_FIELDS and _subaccount_field_value(role, raw) for role, raw in cells)


def _subaccount_row_reason(fields):
    reason = "各栏仅核定本原行的报告用途，主子归属待核。"
    accounts = [field["raw"] for field in fields if field["role"] in _SUBACCOUNT_ACCOUNT_ROLES and field["raw"].strip()]
    child = next((field["raw"] for field in fields if field["role"] == "reported_child_account"), "")
    if len(accounts) == 1 and child.startswith(accounts[0]) and child != accounts[0]:
        reason += "子账户号原串以本行账号原串开头。"
    if any(field["role"].startswith("reported_query_") for field in fields):
        reason += "查询栏仅表示原报查询对象或用途。"
    if any(field["role"] == "remark" and field["raw"].strip() for field in fields):
        reason += "原报说明的适用范围另行核对。"
    if any(field["role"] == _SUBACCOUNT_PENDING_FIELD for field in fields):
        reason += "标为待核的原列尚未采用，其它原报字段继续保留。"
    return reason


def valid_reported_subaccount_fields(details, *, check_report_reason=True):
    """Validate a retained row excerpt. It carries source roles only."""
    encoded = details.get("source_field_evidence")
    if not isinstance(encoded, str) or len(encoded.encode("utf-8")) > 2048:
        return False
    try:
        fields = json.loads(encoded)
    except (ValueError, RecursionError):
        return False
    if not isinstance(fields, list) or not 2 <= len(fields) <= 32:
        return False
    headings = _SUBACCOUNT_SOURCE_FIELDS if check_report_reason else _LEGACY_SUBACCOUNT_SOURCE_FIELDS
    seen, roles, originals, positions = set(), Counter(), [], {}
    for field in fields:
        if not isinstance(field, dict) or set(field) != {"role", "column", "column_index", "raw"}:
            return False
        role, column, index, raw = (field[k] for k in ("role", "column", "column_index", "raw"))
        if (not isinstance(role, str) or not isinstance(column, str) or not isinstance(raw, str)
                or type(index) is not int or not 1 <= index <= 32 or index in seen):
            return False
        declared = headings.get(column.strip())
        if declared is None:
            return False
        value_unproved = bool(raw.strip()) and not _subaccount_field_value(declared, raw)
        allowed = {declared, _SUBACCOUNT_PENDING_FIELD}
        if declared in _SUBACCOUNT_BALANCE_FIELDS and value_unproved:
            allowed = {_SUBACCOUNT_BALANCE_PENDING, _SUBACCOUNT_PENDING_FIELD}
        if role not in allowed or (role == declared and value_unproved):
            return False
        seen.add(index)
        roles[declared] += 1
        originals.append((declared, raw))
        positions[declared] = index
    if coords := details.get("subaccount_source_columns"):
        if coords != f"{positions.get('reported_opening_account_field')},{positions.get('reported_child_account')}":
            return False
    return (roles["reported_child_account"] > 0
            and _has_subaccount_row_values(originals)
            and all(roles.get(f["role"], 1) == 1 or f["role"] == "remark" for f in fields)
            and (not check_report_reason or details.get("reason") == _subaccount_row_reason(fields)))


def direct_reported_subaccount_fields(source, suffix, *, legacy_fields=False):
    if suffix != ".csv":
        return None
    source.seek(0)
    raw = source.read(65537)
    source.seek(0)
    if len(raw) > 65536:
        return None
    header, encoding = _header(raw, delimiter="\t")
    names = set(header)
    headings = _LEGACY_SUBACCOUNT_SOURCE_FIELDS if legacy_fields else _SUBACCOUNT_SOURCE_FIELDS
    columns = [(index, headings[name]) for index, name in enumerate(header) if name in headings]
    counts = Counter(role for _, role in columns)
    if (not 1 <= len(header) <= 32 or len(header) != len(names) or "" in names
            or not counts["reported_child_account"] or not (_SUBACCOUNT_CONTEXT_ROLES & counts.keys())
            or not names & (_SUBACCOUNT_DISTINCT_FIELDS | {"子账户类别名称"})):
        return None
    text, detected = table_import._csv_text(raw)
    if encoding != detected:
        return None
    try:
        feedback_import._validate_csv_quotes(text, "\t")
        rows = list(islice(csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True), 33))
    except (csv.Error, feedback_import.FeedbackImportError):
        return None
    layout_profile = table_import.VOUCHER_REFERENCE_PROFILE
    if (not 2 <= len(rows) <= 32 or [cell.strip() for cell in rows[0]] != header
            or table_import._locate_header(rows, layout_profile)[0] is not None):
        return None
    # A later header owns its own column positions. Leave mixed or unproved
    # ranges to the ordinary parser, with the complete original still intact.
    for row in rows[1:]:
        labels = [cell.strip() for cell in row]
        if (len(row) != len(header) or _auxiliary_role(labels, layout_profile)[0] is not None
                or table_import.table_source_roles.classify(labels) is not None
                or not _has_subaccount_row_values((role, row[index]) for index, role in columns)):
            return None
    candidates = table_import._candidates(header, layout_profile)
    if set(candidates) & {"amount", "income_amt", "expense_amt", "direction", "payer_account", "payee_account"}:
        return None
    children = [index for index, role in columns if role == "reported_child_account"]
    if not any(_subaccount_field_value("reported_child_account", row[index]) for row in rows[1:] for index in children):
        return None
    profile = table_import.REPORTED_SUBACCOUNT_FIELDS_PROFILE
    part = _auxiliary(raw, "table.csv", header, encoding, "subaccount", delimiter="\t", checked_rows=rows[1:])
    part["documents"][0].update(columns=table_import._columns(rows[0], profile), header_rows=[1], source_rows=len(rows))
    for row, record in zip(rows[1:], part["records"], strict=True):
        fields = []
        for index, role in columns:
            cell = row[index]
            if counts[role] > 1 and role != "remark":
                role = _SUBACCOUNT_PENDING_FIELD
            elif cell.strip() and not _subaccount_field_value(role, cell):
                role = _SUBACCOUNT_BALANCE_PENDING if role in _SUBACCOUNT_BALANCE_FIELDS else _SUBACCOUNT_PENDING_FIELD
            fields.append({"role": role, "column": rows[0][index], "column_index": index + 1, "raw": cell})
        encoded = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 2048:
            return None
        record["details"].update({table_import.SUBACCOUNT_RELATION_DETAIL: table_import.SUBACCOUNT_MATERIAL_ONLY,
                                   "source_field_evidence": encoded, "reason": _subaccount_row_reason(fields)})
    part["mapping_evidence"] = [
        {"member_path": "table.csv", "header_row": 1, "field": role, "column": header[index],
         "column_index": index + 1, "candidate_count": 1, "basis": "reported_subaccount_source_field"}
        for index, role in columns if counts[role] == 1 and any(_subaccount_field_value(role, row[index]) for row in rows[1:])
    ]
    part.update(profile=profile, sheet="")
    table_cancellations.refresh_stats(part)
    return part


def attach_reported_subaccount_fields(source, suffix, plan):
    """Add proved original cells to the already selected source disposition."""
    projected = direct_reported_subaccount_fields(source, suffix, legacy_fields=True)
    if projected is None or plan["members"] != projected["members"]:
        return
    by_key = {record["record_key"]: record for record in projected["records"]}
    if by_key.keys() != {record["record_key"] for record in plan["records"]}:
        return
    for record in plan["records"]:
        if record["disposition"] != "auxiliary":
            continue
        fields = by_key[record["record_key"]]["details"]["source_field_evidence"]
        details = {**record["details"], "source_field_evidence": fields}
        if not valid_reported_subaccount_fields(details, check_report_reason=False):
            return
    for record in plan["records"]:
        if record["disposition"] == "auxiliary":
            record["details"]["source_field_evidence"] = by_key[record["record_key"]]["details"]["source_field_evidence"]
    current_fields = {row["field"] for row in plan["mapping_evidence"]}
    occupied_columns = {row["column_index"] for row in plan["mapping_evidence"]}
    plan["mapping_evidence"].extend(row for row in projected["mapping_evidence"]
        if row["field"] not in current_fields and row["column_index"] not in occupied_columns)


# A closed report layout with distinct, explicit actor captions. Its generic
# document-type/number pair is anchored by the following customer-name caption.
# None of these labels assert a legal party or relationship outside the source.
_REPORTED_PARTY_COLUMNS = (
    ("数据来源渠道", "source", "channel", "channel"),
    ("证件类型", "subject", "document_type", "document_type"),
    ("证件号码", "subject", "document_number", "document_number"),
    ("客户名称", "subject", "name", "name"),
    ("客户联系电话", "subject", "contact_phone", "phone"),
    ("客户联系手机号码", "subject", "mobile_phone", "phone"),
    ("代办人姓名", "agent", "name", "name"),
    ("代办人证件类型", "agent", "document_type", "document_type"),
    ("代办人证件号码", "agent", "document_number", "document_number"),
    ("客户住址地址", "subject", "residence_address", "literal_village_address"),
    ("客户住宅电话", "subject", "residence_phone", "phone"),
    ("客户工作单位", "subject", "workplace", "untyped"),
    ("客户单位地址", "subject", "workplace_address", "literal_village_address"),
    ("客户单位电话", "subject", "workplace_phone", "phone"),
    ("客户邮箱地址", "subject", "email", "email"),
    ("法人代表", "representative", "name", "name"),
    ("法人代表证件类型", "representative", "document_type", "document_type"),
    ("法人代表证件号码", "representative", "document_number", "document_number"),
)
_REPORTED_PARTY_BASIS = "literal_report_columns_only"
# The admitted channel is the literal code of this report family. It
# does not authenticate the source or any role. Other channel text needs review.
_REPORTED_PARTY_TYPES = {
    "channel": re.compile(r"核心"),
    "document_type": re.compile(r"居民身份证|身份证"),
    "document_number": re.compile(r"[0-9]{17}[0-9Xx]"),
    "name": re.compile(
        r"[王李张刘陈杨黄赵吴周徐孙马朱郑何郭高林罗梁宋谢唐许韩曹邓萧肖叶苏魏蒋田杜丁沈姜范江傅钟卢汪戴崔任陆廖姚方金邱夏谭韦贾邹石熊孟秦白侯万程黎彭董薛袁潘于余冯蔡]"
        r"[㐀-鿿]{1,2}"
    ),
    "phone": re.compile(r"[0-9]{7,15}"),
    "email": re.compile(r"[A-Za-z0-9_.+-]{1,48}@[A-Za-z0-9.-]{1,48}\.[A-Za-z]{2,12}"),
}
# An explicit actor/scope reference in an otherwise scalar contact is prose.
# It can qualify fields outside that column and must stay on the review path.
_REPORTED_PARTY_PROSE = re.compile(
    r"(?:本表|本行|按表|全[表行部]|所列|这些|上述|仅供|仅作|查询|申请人|被查人|代办人|法人代表|[不并]非|不在|不属|未报|未核)"
)


def _reported_party_scalar(kind, literal):
    rule = _REPORTED_PARTY_TYPES.get(kind)
    if rule is None or _REPORTED_PARTY_PROSE.search("".join(literal.split())):
        return False
    if rule.fullmatch(literal) is None:
        return False
    if kind == "document_number":
        return len(set(literal[:17])) > 1
    if kind == "phone":
        return any(d in "123456789" for d in literal)
    if kind == "name":
        # Reported-name syntax only; missing/qualifying text is not a name.
        given = literal[1:]
        return given[0] not in "非不无未仅本此该待查" and given not in {"未知", "不详", "暂无"}

    return True


# This grammar has no free name slots. A numbered physical locator can be
# reported as one complete field; it is not evidence that anyone lives there.
_NUMBER = r"(?:[0-9]{1,6}|[零〇一二三四五六七八九十百千]{1,8})"
_NUMBERED_LOCATION = re.compile(
    rf"(?:[东西南北中](?:区|街)|第?{_NUMBER}(?:区|街|路|巷))"
    rf"(?:第?{_NUMBER}(?:街|路|巷|段))?{_NUMBER}号(?:{_NUMBER}(?:栋|幢|单元|室))*"
)
# Shape is used only to retain a raw, qualified caption. It cannot certify
# the subject or prove that the text contains only administrative names.
# The hierarchy below may contain opaque place labels. It only qualifies a
# column-text observation. Even a complete shape never promotes it to a
# customer's address. No unbounded prefix is skipped to find an address.
_LOCATION_FRAME = re.compile(
    r"[㐀-鿿]{1,8}省[㐀-鿿]{1,8}市[㐀-鿿]{1,10}(?:区|县)"
    r"[㐀-鿿]{1,10}(?:镇|乡|街道)[㐀-鿿]{1,12}村[0-9]{1,6}号?"
)
_ACTORS = {4: "subject", 7: "agent", 16: "representative"}
_ROLE_TEXT = {"subject":"客户","agent":"代办人","representative":"法人代表"}
_ADDRESS_FIELD = 10


def _address_use(cells):
    if len(cells) < _ADDRESS_FIELD or cells[_ADDRESS_FIELD-1] == "":
        return {"use": "not_supplied", "references": []}
    text = cells[_ADDRESS_FIELD-1]
    actors = [(i, cells[i-1]) for i in _ACTORS if i <= len(cells) and cells[i-1]]
    mentions = {i for i, name in actors if name in text}
    # Explicit uncertainty whose grammatical subject is this field is not
    # uncertainty about the entire source report.
    if re.fullmatch(r"(?:本|此|该)(?:栏|格)(?:的)?(?:地址|住址)(?:尚|仍|有)?待[㐀-鿿]{1,2}[。.]?",text):
        return {"use":"field_spoken_pending","references":[]}
    if _NUMBERED_LOCATION.fullmatch(text) and not mentions:
        return {"use":"reported_under_subject_caption","references":[4]}
    # Match source-named operands, including a coordinated subject. Every
    # name, connector, predicate and address operand must consume an exact span.
    names = sorted({name for _,name in actors}, key=len, reverse=True)
    noun = "(?:"+"|".join(re.escape(name) for name in names)+")"
    statement = re.fullmatch(
        rf"(?P<subjects>{noun}(?:(?:和|与|及|、){noun})*)"
        r"(?:的住址为|的地址为|住址为|共同居住于|居住于|同住在|同住|住在|住)(?P<address>.+)", text)
    if statement:
        subject_spans = re.findall(noun,statement["subjects"])
        if "".join(subject_spans) and all(name in names for name in subject_spans):
            refs = [i for i,name in actors if name in subject_spans]
            operand = statement["address"]
            if _NUMBERED_LOCATION.fullmatch(operand):
                if len(refs)==1 and mentions==set(refs):
                    return {"use":"stated_for_"+_ACTORS[refs[0]],"references":refs}
                return {"use":"mentioned_participant_unresolved","references":sorted(mentions)}
            if _LOCATION_FRAME.fullmatch(operand) and not _REPORTED_PARTY_PROSE.search(operand):
                return {"use":"mentioned_participant_unresolved","references":sorted(mentions)}
    if _REPORTED_PARTY_PROSE.search("".join(text.split())):
        return None
    if _LOCATION_FRAME.fullmatch(text):
        return {"use": "column_text_unresolved", "references": sorted(mentions)}
    return None


def _reported_party_scope(cells,source_row):
    groups = {}
    for i, (heading,role,_,_) in enumerate(_REPORTED_PARTY_COLUMNS,1):
        state = "missing" if i > len(cells) else "blank" if cells[i-1] == "" else "present"
        groups.setdefault(role,[]).append([i,heading,state])
    return {"basis":"source_captions_and_cell_availability", "header_row":1, "source_row":source_row, "row_width":len(cells),
            "groups":groups, "residence_cell":{"column":_ADDRESS_FIELD,**_address_use(cells)}}


def _scope_reason(scope):
    residence=scope["residence_cell"]
    use=residence["use"]
    row=scope["source_row"]
    refs="、".join(f"R{row}C{i}" for i in residence["references"])
    if use == "not_supplied":
        detail="住址栏在原行未提供。"
    elif use == "reported_under_subject_caption":
        detail=f"R1C10明示客户住址，R{row}C10为完整的编号地点原串，由R{row}C4定位报告对象。"
    elif use=="field_spoken_pending":
        detail=f"R{row}C10明示本栏地址为待办对象，所述人物仍待核；其他独立原栏可逐格回查。"
    elif use.startswith("stated_for_"):
        detail=f"R{row}C10在完整原句中明指{refs}所列{_ROLE_TEXT[use[11:]]}；按这项来源陈述保留。"
    else:
        detail=f"R1C10明示客户住址栏，R{row}C10确有原文；该格内容所指人物待核。"
        if refs:
            detail+=f"本行另有可回查的所述人员位置{refs}。"
        detail+="其余原栏仍按所标角色及实际格态保留。凡需依赖本格才能核定整行主体的判断一并待核。"
    return "本表按渠道、客户、代办与代表栏目报告人员资料，原行、显式空格及物理缺位分别保留。"+detail+"仅限来源所报。"


def valid_reported_party_scope(raw, reason, source_row):
    try:
        scope=json.loads(raw)
        width=scope["row_width"]
        if (type(width) is not int or not 4 <= width <= len(_REPORTED_PARTY_COLUMNS)
                or type(scope["header_row"]) is not int or type(scope["residence_cell"]["column"]) is not int
                or type(scope["source_row"]) is not int or scope["source_row"]!=source_row):
            return False
        visible=["x"]*width
        for facts in scope["groups"].values():
            for i, _, state in facts:
                if type(i) is not int:
                    return False
                if state=="blank":
                    if not 5 <= i <= width:
                        return False
                    visible[i-1]=""
        cell=scope["residence_cell"]
        refs=cell["references"]
        if (type(refs) is not list or any(type(i) is not int or i not in _ACTORS for i in refs)
                or refs!=sorted(set(refs)) or cell["column"]!=_ADDRESS_FIELD):
            return False
        use=cell["use"]
        absent=width<_ADDRESS_FIELD or not visible[_ADDRESS_FIELD-1]
        roles={"stated_for_"+role: [i] for i,role in _ACTORS.items()}
        if (use not in {*roles,"reported_under_subject_caption","column_text_unresolved","mentioned_participant_unresolved","field_spoken_pending","not_supplied"}
                or (use=="not_supplied")!=absent or absent and refs
                or use=="reported_under_subject_caption" and refs!=[4]
                or use in roles and (refs!=roles[use] or refs[0]>width or not visible[refs[0]-1])
                or use=="mentioned_participant_unresolved" and not refs
                or use=="field_spoken_pending" and refs
                or any(i>width or not visible[i-1] for i in refs)):
            return False
        expected_groups={}
        for i,(heading,role,_,_) in enumerate(_REPORTED_PARTY_COLUMNS,1):
            status="missing" if i>width else "blank" if not visible[i-1] else "present"
            expected_groups.setdefault(role,[]).append([i,heading,status])
        expected_reason = _scope_reason(scope)
        reasons = {expected_reason}
        if use == "field_spoken_pending":
            # Earlier private v122 material recorded the same field-scoped
            # non-attribution with this exact source-only display sentence.
            reasons.add(expected_reason.replace(
                "明示本栏地址为待办对象，所述人物仍待核",
                "仅说明本栏住址有待核实"))
        return (scope=={"basis":"source_captions_and_cell_availability","header_row":1,"source_row":source_row,"row_width":width,
                 "groups":expected_groups,"residence_cell":{"column":10,"use":use,"references":refs}}
                and reason in reasons)
    except (KeyError, TypeError, IndexError, AttributeError, ValueError):
        return False


def direct_reported_subject_groups(source,suffix):
    if suffix!=".csv":
        return None
    source.seek(0)
    sample=source.read(65536)
    source.seek(0)
    header, encoding=_header(sample,delimiter="\t")
    if tuple(header)!=tuple(spec[0] for spec in _REPORTED_PARTY_COLUMNS):
        return None
    payload=table_import._bytes(source)
    source.seek(0)
    text,detected=table_import._csv_text(payload)
    if encoding!=detected:
        return None
    try:
        feedback_import._validate_csv_quotes(text,"\t")
        rows=table_import._collect_rows(csv.reader(io.StringIO(text,newline=""),delimiter="\t",strict=True))
    except (csv.Error,feedback_import.FeedbackImportError):
        return None
    if not 2 <= len(rows) <= 32 or rows[0]!=header:
        return None
    scopes=[]
    for source_row,cells in enumerate(rows[1:],2):
        if not 4<=len(cells)<=len(header):
            return None
        for i,(cell,(_,_,_,kind)) in enumerate(zip(cells,_REPORTED_PARTY_COLUMNS),1):
            if cell=="":
                if i<5:
                    return None
            elif i!=_ADDRESS_FIELD and not _reported_party_scalar(kind,cell):
                return None
        if _address_use(cells) is None:
            return None
        scopes.append(_reported_party_scope(cells,source_row))
    profile=table_import.STANDALONE_REPORTED_GROUPS_PROFILE
    columns=table_import._columns(header,profile)
    plan=_auxiliary(payload,"table.csv",header,encoding,"reported_party_fields",delimiter="\t",checked_rows=rows[1:])
    doc=plan["documents"][0]
    doc.update(columns=columns,header_rows=[1],source_rows=len(rows))
    if len(scopes)==1:
        doc["reported_party_scope"]=scopes[0]
    else:
        doc["reported_party_scopes"]=scopes
    for record,scope in zip(plan["records"],scopes,strict=True):
        record.update(disposition="auxiliary",reason_code="auxiliary_table")
        record["details"].update(financial_effect="not_a_flow",reason=_scope_reason(scope))
        record["details"][table_import.REPORTED_PARTY_GROUPS_DETAIL]=json.dumps(scope,ensure_ascii=False,separators=(",",":"))
    for i,(_,role,field,_) in enumerate(_REPORTED_PARTY_COLUMNS,1):
        # C10 mapping always denotes its caption, never the resolved beneficiary.
        key=f"reported_{role}_{field}_c{i}" if i!=_ADDRESS_FIELD else "source_caption_subject_residence_c10"
        plan["mapping_evidence"].append({"member_path":"table.csv","header_row":1,"field":key,"column":columns[i-1],
                       "column_index":i,"candidate_count":1,"basis":"literal_report_columns_only"})
    plan.update(profile=profile,sheet="")
    table_cancellations.refresh_stats(plan)
    return plan



_ADDRESS_FEEDBACK_HEADINGS = feedback_import.SCHEMAS["address"]
_ADDRESS_FEEDBACK_FIELDS = ("opening_name_column_response", "reported_document_type", "reported_document_number",
                            "reported_residence_column_text", "reported_residence_phone")
# These loose cues retain a possible report region only. A terminal short
# row needs a complete locator to rule out a shifted phone value.
_RESIDENCE_REGION = re.compile(r"省|市|自治区")
_RESIDENCE_LOCALITY = re.compile(r"区|县|乡|镇|街道|路|村|号")
_ADDRESS_TABLE_QUALIFIER = re.compile(r"本表|全表|上述|所列|各行|每行|统一|均为|仅供|仅作|一律")
RESIDENTIAL_FEEDBACK_ROLE = "reported_residential_feedback"
ADDRESS_TERMINAL_ALIGNMENT_UNRESOLVED = "column_alignment_unresolved"

# These closed clauses classify the answer that the institution wrote in C1.
# Failure to parse a clause can only produce an unverified original response.
_OPEN_EVENT = r"(?:开(?:立|设)(?:银行)?账户|办(?:理)?开户|开户)"
_NO_OPENING = re.compile(rf"(?:该客户|所查人员|该人员)?(?:在本行)?(?:尚|仍)?(?:未(?:曾|予|办理)?|没有|并未){_OPEN_EVENT}[。.]?")
_NO_NAME = re.compile(r"(?:(?:未|没有|未能)(?:给出|提供|填报|登记)(?:开户)?(?:姓名|名称)|(?:开户)?(?:姓名|名称)(?:未提供|待核|未知|不详))[。.]?")
_QUERY_REPLY = re.compile(r"(?:仅|只)(?:(?:供|作|用于|作为)?(?:查询|检索)(?:对象|申请|条件|用途)?)[。.]?")
_NAME_REASONS = {
    "empty_response":"第一格为实有空格，原件没有提供开户名称。",
    "no_opening_reported":"原答明确报告未开户。该答复没有提供肯定开户人姓名。",
    "no_name_reported":"原答说明未给出名称，原件未指明开户人。",
    "query_response":"原答将本项用于查询或检索，未给出获核的开户人名。",
    "name_form_in_column":"开户名称栏给出了姓名形式的原串；仅据此栏不能将它独立绑定为某人的开户名。",
    "unverified_response":"开户名称栏确有原答，其用途或所指待核，不能采作肯定开户名。",
    "co_referred_designation":"两处原文使用同一称谓，住宅栏陈述明确指向该称谓。重复称谓不足以确定它是自然人姓名或单位名称。",
    "source_named_person":"住宅栏的完整陈述明确把开户名称栏同一称谓称为本条所报的自然人。此处仅登记来源原说法，未作现实身份认定。",
}


def _opening_name_use(value, address, header):
    if value == "":
        return "empty_response"
    if (value in header or len(value) > 128 or not value.isprintable() or value != value.strip()
            or not any(c.isalnum() for c in value)):
        return None
    # A response prefaced with an area-wide scope is not confined to this row.
    if _QUERY_REPLY.fullmatch(value):
        return "query_response"
    if _ADDRESS_TABLE_QUALIFIER.search("".join(value.split())):
        return None
    if _NO_OPENING.fullmatch(value):
        return "no_opening_reported"
    if _NO_NAME.fullmatch(value):
        return "no_name_reported"
    if _reported_party_scalar("name",value):
        # A repeated designation can refer to a person, an organization or
        # something else. Only a statement with an explicit personal subject
        # supports a source-reported personal name. Neither opens an account.
        subject = re.fullmatch(r"(?:本条|本行记录)(?:所报|记载的)自然人(?:姓名为)?"
                               + re.escape(value) + r"的(?:住宅地址|住址)为(.+)", address)
        if subject and _NUMBERED_LOCATION.fullmatch(subject[1]):
            return "source_named_person"
        repeated = re.fullmatch(re.escape(value) + r"的(?:住址|地址)为(.+)", address)
        if repeated and _NUMBERED_LOCATION.fullmatch(repeated[1]):
            return "co_referred_designation"
        return "name_form_in_column"
    return "unverified_response"


def _name_reason(row,use):
    witness = f"R{row}C4" if use in ("co_referred_designation","source_named_person") else ""
    return f"R1C1为开户名称栏；R{row}C1{('和'+witness) if witness else ''}：{_NAME_REASONS[use]}实际开户事实另待原证。"


_COMPLETE_PHONE_REPLIES = {
    "physical_missing": "在本行物理缺位",
    "outside_material":"明示所述为另一来源的资料，与本表无关",
    "not_supplied": "是显式空格，未报内容",
    "number_form": "原文为号码形式，归属及可达性未核",
    "query_reply": "原答说明仅供查询，电话栏未给出号码",
    "no_number_reply": "原答未给出可核的号码，按原文留存",
    "reply_unverified": "确有原文，是否为电话号码及其用途待核",
}
_NO_PHONE_REPLY = re.compile(
    r"(?:电话(?:未知|不明|不详)|无(?:住宅|联系)?电话|未(?:报告|提供|登记)(?:住宅|联系)?电话)[。.]?"
)
_UNBOUNDED_PHONE_REPLIES = {"query_reply", "reply_unverified"}


def _complete_phone_use(text):
    if text == "":
        return "not_supplied"
    if _QUERY_REPLY.fullmatch(text):
        return "query_reply"
    from . import residential_scope_notes as notes
    if notes._OUTSIDE.fullmatch(text.strip()):
        return "outside_material"
    if not text.isprintable() or _ADDRESS_TABLE_QUALIFIER.search("".join(text.split())):
        return None
    if _reported_feedback("phone", (text,)):
        return "number_form"
    if _NO_PHONE_REPLY.fullmatch(text):
        return "no_number_reply"
    return "reply_unverified"


def _address_feedback_reason(scope):
    row = scope["source_row"]
    name_use = scope["opening_name_use"]
    name = _name_reason(row, name_use)
    if scope["residence_use"] == ADDRESS_TERMINAL_ALIGNMENT_UNRESOLVED and "scope_basis" not in scope:
        return (name + f"R1C4–C5 为住宅地址和住宅电话；R{row}只到物理C4。C4 原文未能排除电话左移，"
                f"本行用途待核。R{row}C1–C4 原格和 C5 物理缺位均保留。")
    if scope["residence_use"] == ADDRESS_TERMINAL_ALIGNMENT_UNRESOLVED:
        residence = f"R{row}只到物理C4。C4原文保留，地址用途待核，尚不能排除原电话落入此格。"
    elif scope["residence_use"] == "reported_under_caption":
        residence = f"R{row}C4 按住宅地址栏原报编号地点，所述人的现实住址未核。"
    elif scope["residence_use"] == "phone_form_in_address_slot":
        residence = f"R{row}C4 保留地址栏原文。其内容呈号码形式，列用途待核。"
    elif scope["states"][3] == "blank":
        residence = f"R{row}C4 是显式空格，住宅地址未报。"
    else:
        residence = f"R{row}C4 是住宅地址栏原文，正文所指主体待核。"
    if "phone_use" in scope:
        phone = _COMPLETE_PHONE_REPLIES[scope["phone_use"]]
        if scope["reported_designation_level"]=="source_designation" and scope["opening_name_use"]=="name_form_in_column":
            name=f"R{row}C1为这份反馈在开户名称栏所报的称谓，原串可回查。自然人身份与实际开户均未据此认定。"
        if scope["reported_designation_level"]=="qualified_response":
            name+=f"R{row}C1的正文用途须连同下列来源说明核对。"
    else:
        phone = {"present": "有原报内容", "blank": "是显式空格", "missing": "在本行物理缺位"}[scope["states"][4]]
    documents=f"R{row}C2–C3 为该行所报证照类型及号码。"
    if "reported_document" in scope:
        from . import reported_document_fields
        documents=reported_document_fields.reason(scope)
        if scope["opening_name_use"]=="unverified_response":
            name=f"R{row}C1的列名为开户名称。本表用此项填写列示本条反馈所指的称谓或答复；未据字面核定自然人、机构身份或真实开户。"
        if scope["residence_use"]=="column_text_unresolved":
            residence=f"R{row}C4给出本条反馈在住宅地址栏填报的内容。地址的具体适用对象、现住或注册地址用途尚无独立原证。"
    result=(f"R1C1–C5 为银行住宅联系反馈原栏。{name}{documents}"
            f"{residence}R{row}C5 住宅电话{phone}。用途限于来源反馈，身份、现住址和电话有效性未核。")
    if scope.get("scope_references"):
        citations=[]
        for n,c,lo,hi,cols,kind,quote in scope["scope_references"]:
            affected="、".join(f"R{row}C{x}" for x in cols)
            applicability=("适用行待核，可能涉及" if kind in ("scope_unverified","multiple_matching_rows","inconsistent_column","inconsistent_designation_or_column","cited_rows_not_resolved","document_value_unverified") else "指向")
            citations.append(f"R{n}C{c}[{lo+1}–{hi}]「{quote}」{applicability}{affected}")
        result+=" 来源说明："+ "；".join(citations)+"。仅相应内容或关联待核，原栏与原值均保留。"
    return result


def valid_standalone_address_scope(raw, reason, disposition, source_row, last_row, *, complete_width=False,
                                   document_reply=False, scoped_short=False):
    try:
        scope = json.loads(raw)
    except (TypeError, ValueError):
        return False
    expected = {"header_row", "source_row", "states", "residence_use", "opening_name_use",
                "designation_reference_columns", "source_reported_natural_person", "actual_account_opening"}
    scoped = complete_width or scoped_short
    if scoped:
        expected.update({"phone_use","scope_basis","scope_references","reported_designation_level"})
    if document_reply:
        if not complete_width:return False
        expected.update({"reported_document","document_columns_qualified"})
    if not isinstance(scope, dict) or set(scope) != expected:
        return False
    states = scope["states"]
    if (type(scope["header_row"]) is not int or scope["header_row"] != 1
            or type(scope["source_row"]) is not int or scope["source_row"] != source_row
            or not isinstance(states, list) or len(states) != 5 or states[0] not in ("blank","present") or (not document_reply and states[1:3] != ["present"] * 2)
            or (document_reply and any(state not in ("blank","present") for state in states[1:3]))
            or states[3] not in ("present", "blank") or states[4] not in ("present", "blank", "missing")
            or (states[4] == "missing") != (not complete_width and source_row == last_row)):
        return False
    if document_reply:
        from . import reported_document_fields
        if not reported_document_fields.valid(scope["reported_document"],states):
            return False
    if scoped:
        phone_use = scope["phone_use"]
        from . import residential_scope_notes as notes
        basis=scope["scope_basis"];refs=scope["scope_references"]
        if (not isinstance(phone_use,str) or phone_use not in _COMPLETE_PHONE_REPLIES
                or (phone_use=="not_supplied") != (states[4]=="blank")
                or (phone_use=="physical_missing") != (states[4]=="missing")
                or not notes.valid_basis(basis,number_and_type=document_reply)
                or type(refs) is not list or len(refs)>notes._MAX_LINKS):
            return False
        evidence_cells=dict(basis["notes"])
        if ((phone_use in _UNBOUNDED_PHONE_REPLIES)!=(5 in evidence_cells)
                or 5 in evidence_cells and _complete_phone_use(evidence_cells[5])!=phone_use
                or (basis["name_digest"]==notes.digest(""))!=(states[0]=="blank")
                or (basis["address_digest"]==notes.digest(""))!=(states[3]=="blank")):
            return False
        if (basis["initial_name_use"] not in _NAME_REASONS or basis["initial_residence_use"] not in
                ("reported_under_caption","column_text_unresolved","phone_form_in_address_slot","not_supplied",
                 *([ADDRESS_TERMINAL_ALIGNMENT_UNRESOLVED] if states[4]=="missing" else []))):
            return False
        if any(type(ref) is not list or len(ref)!=7 or type(ref[0]) is not int or not 2<=ref[0]<=last_row
               or type(ref[1]) is not int or ref[1] not in ((1,2,3,4,5) if document_reply else (1,4,5)) or type(ref[2]) is not int or type(ref[3]) is not int
               or not 0<=ref[2]<ref[3]<=notes._MAX_TEXT or type(ref[4]) is not list or not ref[4]
               or any(type(c) is not int or not 1<=c<=5 for c in ref[4]) or type(ref[5]) is not str
               or type(ref[6]) is not str or len(ref[6])!=ref[3]-ref[2] for ref in refs):
            return False
        if document_reply:
            if (not reported_document_fields.certified_scope(scope["reported_document"],basis,refs)
                    or scope["document_columns_qualified"]!=reported_document_fields.affected_fields(refs)):
                return False
        if notes.qualified(basis,refs)!=(scope["opening_name_use"],scope["residence_use"],scope["reported_designation_level"]):
            return False
    name_use = scope["opening_name_use"]
    if (not isinstance(name_use,str) or name_use not in _NAME_REASONS
            or scope["actual_account_opening"] != "not_established"
            or (states[0] == "blank") != (name_use == "empty_response")
            or type(scope["designation_reference_columns"]) is not list
            or any(type(i) is not int for i in scope["designation_reference_columns"])
            or scope["designation_reference_columns"] != ([1,4] if name_use in ("co_referred_designation","source_named_person") else [])
            or scope["source_reported_natural_person"] is not (name_use == "source_named_person")
            or name_use in ("co_referred_designation","source_named_person") and (states[3] != "present" or disposition != "auxiliary")):
        return False
    use = scope["residence_use"]
    if states[3] == "blank":
        allowed = ("not_supplied",) if states[4] != "missing" else ()
    else:
        allowed = ("reported_under_caption", "column_text_unresolved")
        if scoped:
            allowed += ("phone_form_in_address_slot",)
        if states[4] == "missing":
            allowed += (ADDRESS_TERMINAL_ALIGNMENT_UNRESOLVED,)
    expected_disposition = "unresolved" if use == ADDRESS_TERMINAL_ALIGNMENT_UNRESOLVED else "auxiliary"
    return use in allowed and disposition == expected_disposition and reason == _address_feedback_reason(scope)


def direct_standalone_address_feedback(source, suffix, *, profile=None):
    """Recognize a complete closed feedback report or its separately pinned short tail."""
    if suffix != ".csv":
        return None
    source.seek(0)
    header, encoding = _header(source.read(65536), delimiter="\t")
    source.seek(0)
    if tuple(header) != _ADDRESS_FEEDBACK_HEADINGS:
        return None
    payload = source.read(table_import.MAX_CSV_TAIL_SOURCE_BYTES + 1)
    source.seek(0)
    if len(payload) > table_import.MAX_CSV_TAIL_SOURCE_BYTES:
        return None
    text, decoded = table_import._csv_text(payload)
    if decoded != encoding:
        return None
    try:
        feedback_import._validate_csv_quotes(text, "\t")
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True)
        rows = table_import._collect_rows(islice(reader, table_import.MAX_CSV_TAIL_SOURCE_ROWS + 1))
    except (csv.Error, feedback_import.FeedbackImportError):
        return None
    if (not 2 <= len(rows) <= table_import.MAX_CSV_TAIL_SOURCE_ROWS or rows[0] != header
            or reader.line_num != len(rows) or len(rows[-1]) not in (4, 5)
            or any(len(cells) != 5 for cells in rows[:-1])):
        return None
    complete_width = len(rows[-1]) == 5
    scoped_short = not complete_width and profile != table_import.STANDALONE_ADDRESS_FEEDBACK_PROFILE
    scoped = complete_width or scoped_short
    selected = (table_import.STANDALONE_COMPLETE_ADDRESS_FEEDBACK_PROFILE if complete_width
                else table_import.SCOPED_SHORT_ADDRESS_FEEDBACK_PROFILE if scoped_short
                else table_import.STANDALONE_ADDRESS_FEEDBACK_PROFILE)
    document_reply = complete_width and any(
        not (_reported_party_scalar("document_type",cells[1]) and _reported_party_scalar("document_number",cells[2]))
        for cells in rows[1:])
    if document_reply:
        from . import reported_document_fields
        selected = table_import.REPORTED_DOCUMENT_FEEDBACK_PROFILE
    if profile is not None and profile != selected:
        return None

    scopes = []
    for position, cells in enumerate(rows[1:], 2):
        name, document_type, document_number, address = cells[:4]
        name_use = _opening_name_use(name,address,header)
        if name_use is None or _ADDRESS_TABLE_QUALIFIER.search("".join(address.split())):
            return None
        if document_reply:
            reported_document=reported_document_fields.response(cells)
            if reported_document is None:
                return None
        elif not (_reported_party_scalar("document_type",document_type)
                  and _reported_party_scalar("document_number",document_number)):
            return None
        numbered = bool(_NUMBERED_LOCATION.fullmatch(address))
        if len(cells) == 4:
            phone_use = "physical_missing"
            region = _RESIDENCE_REGION.search(address)
            regional_location = region is not None and _RESIDENCE_LOCALITY.search(address, region.end())
            possible_shifted_phone = scoped_short and _reported_feedback("phone", (address,))
            if not (numbered or regional_location or possible_shifted_phone):
                return None
        elif scoped:
            phone_use = _complete_phone_use(cells[4])
            if phone_use is None:
                return None
            if document_reply:
                # An unverified document does not locate a shifted address or
                # phone. An independent contact position must still be usable.
                bounded_contact=(phone_use in ("number_form","no_number_reply")
                                 or numbered or _LOCATION_FRAME.fullmatch(address)
                                 or name_use in ("co_referred_designation","source_named_person"))
                if not bounded_contact and not (reported_document["type_use"]=="personal_type_reported"
                                                and _reported_party_scalar("document_number",document_number)):
                    return None
                if _reported_feedback("phone",(address,)) and phone_use not in ("number_form","not_supplied","no_number_reply"):
                    return None
        elif cells[4] and not _reported_feedback("phone", (cells[4],)):
            return None
        if len(cells) == 4 and not (numbered or _LOCATION_FRAME.fullmatch(address)):
            use = ADDRESS_TERMINAL_ALIGNMENT_UNRESOLVED
        elif address == "":
            use = "not_supplied"
        elif numbered and name not in address:
            use = "reported_under_caption"
        elif scoped and _reported_feedback("phone", (address,)):
            use = "phone_form_in_address_slot"
        else:
            use = "column_text_unresolved"
        states = ["present" if cell != "" else "blank" for cell in cells]
        if len(cells) == 4:
            states.append("missing")
        if use == ADDRESS_TERMINAL_ALIGNMENT_UNRESOLVED and name_use in ("co_referred_designation","source_named_person"):
            name_use = "name_form_in_column"
        scope = {"header_row": 1, "source_row": position, "states": states, "residence_use": use,
                 "opening_name_use": name_use,
                 "designation_reference_columns": [1, 4] if name_use in ("co_referred_designation", "source_named_person") else [],
                 "source_reported_natural_person": name_use == "source_named_person",
                 "actual_account_opening": "not_established"}
        if scoped:
            from . import residential_scope_notes as notes
            basis=notes.local_basis(cells,name_use,use,phone_use)
            if basis is None:
                return None
            scope.update(phone_use=phone_use,scope_basis=basis)
            if document_reply:
                scope["reported_document"]=reported_document
                basis["notes"].extend(reported_document_fields.qualification_inputs(cells,reported_document))
                basis["notes"].sort(key=lambda pair:pair[0])
        scopes.append(scope)

    if scoped:
        documents=({item["source_row"]:item["reported_document"] for item in scopes} if document_reply else None)
        by_row=notes.referenced_rows({item["source_row"]:item["scope_basis"] for item in scopes},documents=documents)
        if by_row is None:
            return None
        for item in scopes:
            links=by_row[item["source_row"]]
            if document_reply:
                item["document_columns_qualified"]=reported_document_fields.affected_fields(links)
            name_use,use,designation=notes.qualified(item["scope_basis"],links)
            item.update(opening_name_use=name_use,residence_use=use,reported_designation_level=designation,
                        scope_references=links,source_reported_natural_person=name_use=="source_named_person",
                        designation_reference_columns=[1,4] if name_use in ("co_referred_designation","source_named_person") else [])
    profile = selected
    columns = table_import._columns(header, profile)
    plan = _auxiliary(payload, "table.csv", header, encoding, RESIDENTIAL_FEEDBACK_ROLE, delimiter="\t", checked_rows=rows[1:])
    plan["documents"][0].update(columns=columns, header_rows=[1], source_rows=len(rows), intake_role="address", reported_address_scopes=scopes)
    for record, scope in zip(plan["records"], scopes, strict=True):
        if scope["residence_use"] != ADDRESS_TERMINAL_ALIGNMENT_UNRESOLVED:
            record.update(disposition="auxiliary", reason_code="auxiliary_table")
            record["details"]["financial_effect"] = "not_a_flow"
        record["details"]["reason"] = _address_feedback_reason(scope)
        record["details"][table_import.REPORTED_ADDRESS_SCOPE_DETAIL] = json.dumps(scope, ensure_ascii=not scoped, separators=(",", ":"))
        if scoped and len(json.dumps(record["details"],ensure_ascii=False).encode())>8192:
            return None
    plan["mapping_evidence"] = [
        {"member_path": "table.csv", "header_row": 1, "field": field, "column": column, "column_index": index,
         "candidate_count": 1, "basis": "closed_source_feedback_schema"}
        for index, (field, column) in enumerate(zip(_ADDRESS_FEEDBACK_FIELDS, columns, strict=True), 1)
    ]
    plan.update(profile=profile, sheet="")
    table_cancellations.refresh_stats(plan)
    return plan


# Context common to bank query responses. The approval and document
# references identify the request; the balance section reports source data.
_ACCOUNT_FEEDBACK_CONTEXT = {
    "反馈单位": "原报反馈单位", "审批表": "原报审批表", "查询对象名称": "reported_query_name",
    "证件类型": "查询条件证件类型", "证件号码": "查询条件证件号码",
}
_ACCOUNT_FEEDBACK_BALANCES = {
    "子账户序号": "reported_child_sequence", "子账户类别": "reported_subaccount_category",
    "子账户账号": "reported_child_account", "币种": "source_account_currency",
    "钞汇标志": "reported_subaccount_cash_flag", "账户余额": "source_account_balance",
    "账户状态": "source_account_status", "可用余额": "source_available_balance",
}
_ACCOUNT_FEEDBACK_IDENTIFIERS = {
    "账号": "source_account_number", "卡号": "source_card_number", "银行卡号": "source_card_number",
    "账卡号": "source_account_or_card", "查询账号": "source_query_account", "查询卡号": "source_query_card",
    "子账户账号": "reported_child_account",
}
_ACCOUNT_FEEDBACK_RESULT_IDS = {"source_account_number", "source_card_number", "source_account_or_card",
                                "reported_child_account"}


def _account_feedback_identifier(field, value):
    if field in {"reported_child_account", "source_account_or_card"}:
        return reported_subaccount_identifier(value)
    return len(value) <= 64 and table_import._account_material_value(value)


def account_feedback_evidence(encoded):
    """Validate the immutable row claims shared by original lookup and case packages."""
    try:
        fields = json.loads(encoded)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(fields, list) or len(fields) > len(set(_ACCOUNT_FEEDBACK_IDENTIFIERS.values())):
        return None
    positions = {}
    roles = set()
    for entry in fields:
        if not isinstance(entry, dict) or set(entry) != {"role", "column", "column_index", "raw"}:
            return None
        role, header, column, raw = (entry[key] for key in ("role", "column", "column_index", "raw"))
        if (not isinstance(header, str) or role != _ACCOUNT_FEEDBACK_IDENTIFIERS.get(header.strip())
                or not isinstance(role, str) or role in roles or type(column) is not int
                or not 1 <= column <= len(_ACCOUNT_FEEDBACK_CONTEXT | _ACCOUNT_FEEDBACK_BALANCES |
                                         _ACCOUNT_FEEDBACK_IDENTIFIERS)
                or column in positions or not isinstance(raw, str) or len(raw) > 128
                or not _account_feedback_identifier(role, raw.strip())):
            return None
        roles.add(role)
        positions[column] = entry
    return positions


def bind_account_feedback_original(cells, encoded):
    stored = account_feedback_evidence(encoded)
    if stored is None:
        raise ValueError("账户反馈原列用途无法核对")
    roles = _ACCOUNT_FEEDBACK_IDENTIFIERS.values()
    for cell in cells:
        if entry := stored.pop(cell["column"], None):
            if (entry["column"] != cell["header"] or entry["raw"] != cell["value"]
                    or entry["role"] not in cell["fields"]):
                raise ValueError("账户反馈用途与已登记原格不一致")
        else:
            cell["fields"] = [field for field in cell["fields"] if field not in roles]
    if stored:
        raise ValueError("账户反馈用途超出已登记原行")


def account_report_holds(rows, headings, aligned, status, identifier_roles, result_roles, *, local_columns=()):
    """Keep limitations on their possible original rows and identifier columns."""
    from . import reported_account_material, source_posting_scope

    by_role = {identifier_roles[name]: column
               for column, name in enumerate(headings, 1) if name in identifier_roles}
    columns = {table_import._norm(name): by_role[role] for name, role in identifier_roles.items()
               if role in by_role}
    results = {column for role, column in by_role.items() if role in result_roles}
    last = max(aligned)
    holds = {row: set() for row in aligned}

    for row_number, row in enumerate(rows[1:], 2):
        for column, raw in enumerate(row, 1):
            text = table_import._enum(raw)
            status_here = row_number in aligned and column == status
            if status_here and reported_account_material._row_denial(text, reported_account_material.STATUS):
                holds[row_number].update(results)
                continue
            if not (_QUERY_REPLY.search(text) or reported_account_material._SCOPE_WORDS.search(text)
                    or status_here and re.search(r"[仅只][^，,；;。]*(?:查询|检索)", text)):
                continue
            if bindings := table_import._endpoint_note_bindings(
                    text, row_number, row_number not in aligned, columns, last, aligned):
                for target, target_column in bindings:
                    if target_column in results:
                        holds[target].add(target_column)
                continue

            # Reuse the existing source locality and query grammars. Only a
            # complete operand can narrow an otherwise ambiguous limitation.
            scope = source_posting_scope._SUBJECT.match(text)
            clause = text[scope.end():] if scope else text
            further_scope = source_posting_scope._SUBJECT.search(clause)
            target_rows = aligned
            if scope and not further_scope:
                scope_kind, target = source_posting_scope._subject(scope["scope"], row_number)
                if scope_kind == "row" and target in aligned:
                    target_rows = {target}
            elif (status_here or row_number in aligned and column in local_columns) and not further_scope:
                target_rows = {row_number}

            possible_columns = results
            use = _QUERY_REPLY.search(clause)
            if use and use.end() == len(clause):
                subject = clause[:use.start()].strip().removesuffix("均").strip()
                coordinate = table_import._ENDPOINT_CELL.fullmatch(scope["scope"]) if scope else None
                physical = int(coordinate[2]) if coordinate else None
                if physical is None or physical <= len(headings):
                    if subject:
                        named = [columns.get(table_import._norm(part)) for part in re.split(r"[、及和与]", subject)]
                        if all(col is not None for col in named):
                            # Conflicting position and label leave both
                            # original columns possible, not one winner.
                            possible_columns = results.intersection([*named, physical])
                    elif physical is not None:
                        possible_columns = results.intersection({physical})
                    elif not scope and row_number in aligned and column in by_role.values():
                        target_rows = {row_number}
                        possible_columns = results.intersection({column})

            for target in target_rows:
                holds[target].update(possible_columns)
    return holds


def direct_standalone_account_feedback(source, suffix):
    if suffix != ".csv":
        return None
    from . import reported_account_material, source_column_use

    source.seek(0)
    sample = source.read(65536)
    source.seek(0)
    required = _ACCOUNT_FEEDBACK_CONTEXT.keys() | _ACCOUNT_FEEDBACK_BALANCES.keys()
    known = _ACCOUNT_FEEDBACK_CONTEXT | _ACCOUNT_FEEDBACK_BALANCES | _ACCOUNT_FEEDBACK_IDENTIFIERS
    accountable = _ACCOUNT_FEEDBACK_IDENTIFIERS.keys() - _ACCOUNT_FEEDBACK_BALANCES.keys()
    for delimiter in ("	", ","):
        headings, encoding = _header(sample, delimiter=delimiter)
        names = set(headings)
        if (len(names) == len(headings) and required <= names <= known.keys()
                and names & accountable and len(names) == len({known[name] for name in names})):
            break
    else:
        return None

    payload = source.read(table_import.MAX_CSV_TAIL_SOURCE_BYTES + 1)
    source.seek(0)
    if len(payload) > table_import.MAX_CSV_TAIL_SOURCE_BYTES:
        return None
    text, decoded = table_import._csv_text(payload)
    if encoding != decoded:
        return None
    try:
        feedback_import._validate_csv_quotes(text, delimiter)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        rows = table_import._collect_rows(islice(reader, table_import.MAX_CSV_TAIL_SOURCE_ROWS + 1))
    except (csv.Error, feedback_import.FeedbackImportError):
        return None
    if (not 2 <= len(rows) <= table_import.MAX_CSV_TAIL_SOURCE_ROWS or reader.line_num != len(rows)
            or [cell.strip() for cell in rows[0]] != headings
            or table_import._locate_header(rows[1:], table_import.VOUCHER_REFERENCE_PROFILE)[0] is not None):
        return None

    # A following short row or unbound region stays physically readable.
    # Neither can inherit the first section merely by having a similar width.
    positions = {name: i for i, name in enumerate(headings)}
    approval = positions["审批表"]
    status = positions["账户状态"]
    witnesses = [(positions[name], role) for name, role in (
        ("子账户序号", "reported_child_sequence"), ("账户余额", "reported_subaccount_balance"),
        ("可用余额", "reported_subaccount_available"),
    )]
    last = 1
    for row in rows[1:]:
        if (len(row) != len(headings)
                or not reported_account_material._valid(row[approval].strip(), "case_reference")
                or not row[approval].strip()
                or not all(_subaccount_field_value(role, row[index]) for index, role in witnesses)):
            break
        last += 1
    if last == 1:
        return None

    holds = account_report_holds(rows, headings, set(range(2, last + 1)), status + 1,
                                 _ACCOUNT_FEEDBACK_IDENTIFIERS, _ACCOUNT_FEEDBACK_RESULT_IDS)
    profile = table_import.STANDALONE_ACCOUNT_FEEDBACK_PROFILE
    plan = _auxiliary(payload, "table.csv", headings, encoding, "account", checked_rows=rows[1:])
    columns = table_import._columns(rows[0], profile)
    plan["documents"][0].update(columns=columns, header_rows=[1], source_rows=len(rows),
                                **{source_column_use.SCOPE: [1, last]})
    fields = [(index, known[name]) for index, name in enumerate(headings)]
    identifiers = [(index, role) for index, role in fields if headings[index] in _ACCOUNT_FEEDBACK_IDENTIFIERS]
    adopted = set()
    for record, row in zip(plan["records"], rows[1:], strict=True):
        details = record["details"]
        if record["source_row"] > last:
            reason = "column_count_mismatch" if len(row) != len(headings) else "account_material_scope_pending"
            record.update(disposition="unresolved", reason_code=reason)
            details.update(financial_effect="undetermined", reason="原行已保留，表区或列对应待核。")
            continue
        withheld = holds[record["source_row"]]
        evidence = [
            {"role": role, "column": rows[0][index], "column_index": index + 1, "raw": row[index]}
            for index, role in identifiers if index + 1 not in withheld
            and len(row[index]) <= 128 and _account_feedback_identifier(role, row[index].strip())
        ]
        adopted.update(entry["role"] for entry in evidence)
        details["source_field_evidence"] = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
        details["reason"] = ("本行仅按原表登记查询条件和账户反馈。"
                             + ("反馈标识用途待核，相关原格已保留。" if withheld else
                                "开户、人员归属和主子账户关系待核。"))
    identifier_roles = _ACCOUNT_FEEDBACK_IDENTIFIERS.values()
    plan["mapping_evidence"] = [
        {"member_path": "table.csv", "header_row": 1, "field": role, "column": columns[index],
         "column_index": index + 1, "candidate_count": 1, "basis": "closed_account_feedback_columns"}
        for index, role in fields if role in adopted or role not in identifier_roles
    ]
    plan.update(profile=profile, sheet="", columns=columns)
    table_cancellations.refresh_stats(plan)
    return plan


def direct_standalone_measure_feedback(source, suffix):
    if suffix != ".csv":
        return None
    from . import table_measure_feedback

    source.seek(0)
    headings, encoding = _header(source.read(65536), delimiter="\t")
    source.seek(0)
    if tuple(headings) != table_measure_feedback.HEADINGS:
        return None
    payload = source.read(table_import.MAX_CSV_TAIL_SOURCE_BYTES + 1)
    source.seek(0)
    if len(payload) > table_import.MAX_CSV_TAIL_SOURCE_BYTES:
        return None
    text, decoded = table_import._csv_text(payload)
    if decoded != encoding:
        return None
    try:
        feedback_import._validate_csv_quotes(text, "\t")
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True)
        rows = table_import._collect_rows(islice(reader, table_import.MAX_CSV_TAIL_SOURCE_ROWS + 1))
    except (csv.Error, feedback_import.FeedbackImportError):
        return None
    if (not 2 <= len(rows) <= table_import.MAX_CSV_TAIL_SOURCE_ROWS
            or rows[0] != headings or reader.line_num != len(rows)
            or any(len(row) != len(headings) or row == headings
                   or table_import._locate_header([row], table_import.VOUCHER_REFERENCE_PROFILE)[0] is not None
                   for row in rows[1:])):
        return None
    scopes = table_measure_feedback.source_scopes(rows[1:])
    if scopes is None:
        return None
    profile = table_import.STANDALONE_MEASURE_FEEDBACK_PROFILE
    plan = _auxiliary(payload, "table.csv", headings, encoding, "freeze", checked_rows=rows[1:])
    columns = table_import._columns(headings, profile)
    plan["documents"][0].update(columns=columns, header_rows=[1], source_rows=len(rows),
                                reported_measure_rows=scopes[:10])
    for record, scope in zip(plan["records"], scopes, strict=True):
        record["details"].update(reason=table_measure_feedback.reason(scope))
        record["details"][table_measure_feedback.DETAIL_FIELD] = json.dumps(scope, ensure_ascii=False, separators=(",", ":"))
        if len(json.dumps(record["details"],ensure_ascii=False).encode("utf-8")) > 8192:
            return None
    plan["mapping_evidence"] = [
        {"member_path": "table.csv", "header_row": 1, "field": role, "column": column,
         "column_index": position, "candidate_count": 1, "basis": "closed_measure_feedback_columns"}
        for position, ((_, role), column) in enumerate(zip(table_measure_feedback.COLUMNS, columns, strict=True), 1)
    ]
    plan.update(profile=profile, sheet="")
    table_cancellations.refresh_stats(plan)
    return plan


# Closed personnel report. The final columns declare optional sections for
# other parties and the request; a short physical row does not supply them.
_PERSONNEL_REPORT_COLUMNS = tuple((
    "案件编号 姓名 证件类型 身份证号 性别 出生日期 "
    "年龄 服务处所 职业 家庭住址 联系地址 行政区划 "
    "民族 婚姻状况 户号 与户主关系 籍贯 学历 "
    "联系电话 照片 单位地址 单位电话 工作单位 邮箱地址 "
    "代办人姓名 代办人证件类型 代办人证件号码 纳税人识别号 国税纳税号 地税纳税号 "
    "法人代表 法人代表证件类型 法人代表证件号码 客户工商执照号码 任务流水号 "
).split())
_PERSONNEL_REPORT_PREFIX = 10
_PERSONNEL_CASE_REFERENCE = re.compile(r"(?=[A-Za-z0-9-]{1,48}$)(?=.*[0-9])[A-Za-z0-9-]+")
_PERSONNEL_MASKED_NAME = re.compile(r"(?![未无不非待空])[㐀-鿿][*＊]{1,24}")
_PERSONNEL_MASKED_DOCUMENT = re.compile(r"(?=[0-9Xx*＊]{15,18}$)(?=.*[0-9])(?=.*[*＊])[0-9Xx*＊]+")
_PERSONNEL_MASKED_PLACE = re.compile(r"(?=(?:[*＊]*[㐀-鿿]){1,4}[*＊]*$)(?=.*[*＊])[㐀-鿿*＊]{2,28}")
_PERSONNEL_SCOPE_CHANGE = re.compile(r"检索|作为输入|另案|说明|更正|未提供")


def _personnel_area_qualification(text):
    # Whole-report and other-record changes are outside this single-record
    # material contract. A denial about the residence field itself is not.
    return bool(_ADDRESS_TABLE_QUALIFIER.search(text) or re.search(
        r"另案|另一条记录|前一条|后一条|所列(?:姓名|人员)|证件(?:栏|号码).{0,8}(?:查询|输入)|R[0-9]+C[0-9]+",text))


def _personnel_report_row(cells):
    if len(cells) != _PERSONNEL_REPORT_PREFIX:
        return False
    case, name, document_type, document, gender, birth, age, workplace, occupation, address = cells
    # This masked single-person extract supplies no evidence for the other
    # identity attributes. Never treat their unsupported text as a caption note.
    return (
        not any((document_type, gender, birth, age, occupation))
        and _PERSONNEL_CASE_REFERENCE.fullmatch(case) is not None
        and _PERSONNEL_MASKED_NAME.fullmatch(name) is not None
        and _PERSONNEL_MASKED_DOCUMENT.fullmatch(document) is not None
        and (not workplace or _PERSONNEL_MASKED_PLACE.fullmatch(workplace) is not None)
        and len(address)<=256 and (not address or address.isprintable())
        and not any(_REPORTED_PARTY_PROSE.search(value) or _PERSONNEL_SCOPE_CHANGE.search(value) for value in cells[:9])
        and not _personnel_area_qualification(address)
    )


def _personnel_source_record(cells,row):
    from . import personnel_residence
    return {"states":["present" if value else "blank" for value in cells]+["missing"]*(35-len(cells)),
            "residence":personnel_residence.read(cells[9],row)}


def _personnel_blank_text(states):
    blanks="、".join(str(i) for i,state in enumerate(states,1) if state=="blank")
    return f"本行有 {states.count('present')} 个有值原格。第 {blanks} 列原格为空。"


def _personnel_report_reason(record):
    from . import personnel_residence
    return ("本行是原表所列人员资料。案件编号按来源引用保留，姓名和身份证号保留原报遮盖。"
            + _personnel_blank_text(record["states"]) + "第 11–35 列本行未提供原格。"
            + "证件类型栏为空，不能补填证件类型。" + personnel_residence.explanation(record["residence"])
            + "不据此认定现实身份、开户或资金流水。")


def valid_personnel_record(record,reason,row):
    from . import personnel_residence
    if type(record)!=dict or set(record)!={"states","residence"} or not personnel_residence.valid(record["residence"],row):
        return False
    states=record["states"]
    if type(states)!=list or len(states)!=35 or states[10:]!=["missing"]*25:
        return False
    fixed={1:"present",2:"present",3:"blank",4:"present",5:"blank",6:"blank",7:"blank",9:"blank"}
    return (all(states[i-1]==v for i,v in fixed.items()) and states[7] in ("blank","present")
            and states[9]==("present" if record["residence"]["raw"] else "blank")
            and reason==_personnel_report_reason(record))


def personnel_report_notes(path, headers, rows):
    from . import personnel_residence
    if (tuple(headers)!=_PERSONNEL_REPORT_COLUMNS or not 1<=len(rows)<=5
            or any(n!=expected or not _personnel_report_row(cells) for expected,(n,cells) in enumerate(rows,2))):
        return []
    notes=[]
    for number,cells in rows:
        record=_personnel_source_record(cells,number)
        def note(columns,text):
            notes.append({"member_path":path,"header_row":1,"rows":[number],"columns":columns,"text":text})
        label=f"R{number}"
        note([2,25,26,27,31,32,33,35],"R1C2 是资料主体的姓名栏，"+label+"C2 保留该行原报的遮盖称谓。"
             +"原表另设代办人、法人代表和任务引用栏，本行未提供这些栏的原格。所报人员是否也是查询对象、代办人或代表，仍待原证。")
        note([1],f"{label}C1 是原表案件编号，按来源引用保留。本案与该编号的关系待核。")
        note([3,4],f"{label}C3 证件类型栏实空。{label}C4 按原表身份证号栏保留遮盖原文，具体证件、有效性和持有人另待原证。")
        if cells[7]:
            note([8],f"{label}C8 是原报服务处所栏，保留其中的遮盖文字。实际工作单位、所指处所及其与家庭住址的关系待核。")
        address=record["residence"]
        include_person=address["state"]=="source_address_statement" and address["assertions"][0]["stated_role"] in ("本行人员","本行所列人员","本人")
        note([2,10] if include_person else [10],personnel_residence.explanation(address))
        note([i for i,state in enumerate(record["states"],1) if state=="blank"],_personnel_blank_text(record["states"]))
        missing=list(range(11,36))
        note(missing,"第 11–35 列本行未提供原格。对应原表头为 "+"、".join(f"C{i}「{headers[i-1]}」" for i in missing)+"。")
    return notes


def direct_reported_personnel_feedback(source, suffix):
    if suffix != ".csv":
        return None
    source.seek(0)
    header, encoding = _header(source.read(65536), delimiter="\t")
    source.seek(0)
    if tuple(header) != _PERSONNEL_REPORT_COLUMNS:
        return None
    payload = source.read(table_import.MAX_CSV_TAIL_SOURCE_BYTES + 1)
    source.seek(0)
    if len(payload) > table_import.MAX_CSV_TAIL_SOURCE_BYTES:
        return None
    text, detected = table_import._csv_text(payload)
    if detected != encoding:
        return None
    try:
        feedback_import._validate_csv_quotes(text, "\t")
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True)
        rows = table_import._collect_rows(islice(reader, 7))
    except (csv.Error, feedback_import.FeedbackImportError):
        return None
    if not 2<=len(rows)<=6 or reader.line_num!=len(rows) or rows[0]!=header or not all(_personnel_report_row(row) for row in rows[1:]):
        return None

    profile = table_import.REPORTED_PERSONNEL_FEEDBACK_PROFILE
    columns = table_import._columns(header, profile)
    plan = _auxiliary(payload, "table.csv", header, encoding, "client", delimiter="\t", checked_rows=rows[1:])
    plan["documents"][0].update(columns=columns, header_rows=[1], source_rows=len(rows))
    from . import personnel_residence
    responses=[]
    for position,(entry,cells) in enumerate(zip(plan["records"],rows[1:],strict=True),2):
        record=_personnel_source_record(cells,position)
        entry.update(disposition="auxiliary",reason_code="auxiliary_table")
        details=entry["details"]
        details.update(financial_effect="not_a_flow",reason=_personnel_report_reason(record))
        details[personnel_residence.FIELD]=json.dumps(record,ensure_ascii=False,separators=(",",":"))
        if len(json.dumps(details,ensure_ascii=False).encode())>8192:
            return None
        responses.append(record["residence"])
    plan["documents"][0]["residence_responses"]=responses
    plan["mapping_evidence"] = [
        {"member_path":"table.csv","header_row":1,
         "field":"家庭住址栏原答" if i==10 else f"原报{columns[i-1]}",
         "column":columns[i-1],"column_index":i,"candidate_count":1,"basis":"同一人员资料表的原栏"}
        for i in range(1,_PERSONNEL_REPORT_PREFIX+1) if any(row[i-1] for row in rows[1:])
    ]
    plan.update(profile=profile, sheet="")
    table_cancellations.refresh_stats(plan)
    return plan


def direct_scoped_client_feedback(source, suffix):
    from . import client_feedback

    if suffix != ".csv":
        return None
    source.seek(0)
    header, encoding = _header(source.read(65536), delimiter="\t")
    source.seek(0)
    if not client_feedback.column_roles(header):
        return None
    payload = source.read(table_import.MAX_CSV_TAIL_SOURCE_BYTES + 1)
    source.seek(0)
    if len(payload) > table_import.MAX_CSV_TAIL_SOURCE_BYTES:
        return None
    text, detected = table_import._csv_text(payload)
    if detected != encoding:
        return None
    try:
        feedback_import._validate_csv_quotes(text, "\t")
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t", strict=True)
        rows = list(islice(reader, 3))
    except (csv.Error, feedback_import.FeedbackImportError):
        return None
    if len(rows) != 2 or reader.line_num != 2 or rows[0] != header:
        return None
    scope = client_feedback.read(header, rows[1])
    if scope is None:
        return None
    evidence = client_feedback.encode(scope)
    if len(evidence.encode("utf-8")) > client_feedback.MAX_EVIDENCE_BYTES:
        return None
    role, disposition, reason = client_feedback.outcome(scope)
    profile = table_import.SCOPED_CLIENT_FEEDBACK_PROFILE
    plan = _auxiliary(payload, "table.csv", header, encoding, role, delimiter="\t", checked_rows=rows[1:])
    [record] = plan["records"]
    record.update(disposition=disposition, reason_code=reason)
    record["details"].update(financial_effect="not_a_flow" if disposition == "auxiliary" else "undetermined",
                             reason=client_feedback.reason(scope), **{client_feedback.FIELD: evidence})
    if role == "description":
        _declare_intake_role(plan, role)
    columns = table_import._columns(header, profile)
    plan["documents"][0].update(columns=columns, header_rows=[1], source_rows=2)
    plan["mapping_evidence"] = [{"member_path": "table.csv", "header_row": 1, "field": f"source_client_{field['role']}",
                                "column": field["heading"], "column_index": field["column"], "candidate_count": 1,
                                "basis": "client_feedback_original_caption"} for field in scope["fields"]]
    plan.update(profile=profile, sheet="")
    table_cancellations.refresh_stats(plan)
    return plan


def _standalone_feedback_intake(source, sample):
    header, encoding = _header(sample, delimiter="\t")
    if len(header) != len(set(header)):
        return None
    names = set(header)
    kind = "phone" if names == set(feedback_import.SCHEMAS["phone"]) else None
    if kind is None:
        # In a task report this heading remains an opaque reference. Its
        # orthographic variant does not designate a bank account or card.
        task_names = {"账卡号" if name == "帐卡号" else name for name in names}
        if len(task_names) == len(names) and (
                task_names == set(AUXILIARY_SCHEMAS["manifest"]) or task_names == set(feedback_import.SCHEMAS["task"])):
            kind = "manifest"
    if kind is None:
        return None
    payload = table_import._bytes(source)
    part = _auxiliary(payload, "table.csv", header, encoding, kind, delimiter="\t", standalone_feedback=True)
    if not part or not part["records"]:
        source.seek(0)
        return None
    _declare_intake_role(part, kind)
    profile = table_import.STANDALONE_FEEDBACK_PROFILE
    columns = table_import._columns(header, profile)
    part["documents"][0].update(columns=columns, header_rows=[1])
    field_roles = {"联系电话": "reported_phone",
                   "任务流水号": "reported_task_reference", "反馈结果": "reported_feedback_result", "查询结果": "reported_query_result"}
    part["mapping_evidence"] = [
        {"member_path": "table.csv", "header_row": 1, "field": field_roles[label], "column": columns[index],
         "column_index": index + 1, "candidate_count": 1, "basis": "closed_source_feedback_schema"}
        for index, label in enumerate(header) if label in field_roles
    ]
    part.update(profile=profile, sheet="")
    table_cancellations.refresh_stats(part)
    return part


def direct_intake_auxiliary(source, suffix, *, narrative_decisions=False, standalone_feedback=False,
                            require_standalone_feedback=False):
    """Recognize the same closed auxiliary declarations outside a directory."""
    if suffix not in {".csv", ".tsv", ".txt"}:
        return None
    source.seek(0)
    sample = source.read(65536)
    source.seek(0)
    if standalone_feedback and suffix == ".csv":
        if part := _standalone_feedback_intake(source, sample):
            return part
    if require_standalone_feedback:
        return None
    from .services import trial_delayed_pair

    profile = table_import.VOUCHER_REFERENCE_EVIDENCE_PROFILE
    scope = trial_delayed_pair.scope_statement(sample) if suffix == ".txt" else None
    if scope is not None:
        payload = table_import._bytes(source)
        statement = trial_delayed_pair.scope_statement(payload)
        if statement is None:
            source.seek(0)
            return None
        header = []
        plan = _reference_scope_intake(payload, "table.txt", statement)
    elif narrative_decisions and suffix == ".txt" and (plan := _trial_narrative_note(sample, "table.txt")) is not None:
        header = []
    elif settlement_header := trial_delayed_pair.declaration_header(sample):
        _, header = settlement_header
        plan = _settlement_intake(table_import._bytes(source), "table.csv", settlement_header)
    else:
        if suffix != ".csv":
            return None
        header, encoding = _header(sample)
        role, source_auxiliary = _auxiliary_role(header, BANK_SOURCE_EVIDENCE_PROFILE)
        if len(header) != len(set(header)) or (role is None and tuple(header) not in _DECLARED_SCHEMAS):
            return None
        payload = table_import._bytes(source)
        if role is None:
            plan = _declared_intake_table(payload, "table.csv", header, encoding, ",")
            if plan is None:
                source.seek(0)
                return None
        else:
            plan = _auxiliary(payload, "table.csv", header, encoding, role,
                              evidence=not source_auxiliary, native_observations=True)
            intake_role = _intake_aux_role(header, role)
            if intake_role != role:
                _declare_intake_role(plan, intake_role)
    document = plan["documents"][0]
    document.update(columns=table_import._columns(header, profile), header_rows=[1] if header else [])
    document.setdefault("source_rows", document["row_count"] + 1)
    plan.update(profile=profile, sheet="")
    from . import evidence_resolution
    evidence_resolution.bind_families(plan)
    table_cancellations.refresh_stats(plan)
    return plan


def _unreadable_member(payload, path, *, reason="该成员无法安全读入，原件已保留", policy=MEMBER_RETENTION_POLICY):
    part = import_attachments.plan(payload, path)
    record = part["records"][0]
    record.update(disposition="unresolved", reason_code=UNREADABLE_REASON)
    record["details"].update(financial_effect="undetermined", reason=reason)
    record["details"][RETENTION_DETAIL] = policy
    return part


UNADAPTED_MEMBER_REASON = "格式尚未适配，原件已保留"
_PLAIN_MEMBER_REASONS = frozenset((EMPTY_MEMBER_REASON, DAMAGED_CONTAINER_REASON, ENCRYPTED_MEMBER_REASON, UNADAPTED_MEMBER_REASON))


def archived_text(document, filename):
    """Whether a document is a text table (CSV, TSV, TXT) of a ZIP, a folder or another archive: a text file uploaded alone is
    "table.csv", and says so itself when its header is unknown."""
    path = document["member_path"]
    return not document.get("sheet") and "pdf_status" not in document and "/worksheets/" not in f"/{path}" and (
        path != "table.csv" or PurePosixPath(filename or "").suffix.lower() in (".zip", ".rar", ".7z"))


def headerless_sheet_reason(workbook, number, sheet, *, money_missing=False):
    """「网银.xls 第1张表（交易明细）：未识别表头」: the workbook, the sheet's place, and its own name when it has one. A text
    table (``number`` empty) is one file, whose path stands beside the reason: 「未识别表头」."""
    missing = "未识别到交易金额列" if money_missing else "未识别表头"
    if not number:
        return missing
    named = f"（{sheet}）" if sheet and not re.fullmatch(r"表格\d+", sheet) else ""
    return f"{PurePosixPath(workbook).name} 第{number}张表{named}：{missing}"


def plain_member_reason(reason):
    """Plain wording for why a member was not imported; the reader's own message stays the detail."""
    if reason in _PLAIN_MEMBER_REASONS or reason.endswith(("：未识别表头", "：未识别到交易金额列")):
        return reason
    if pdf_tables.NOT_IMPORTED in reason and reason != pdf_glyphs.DAMAGED:
        return reason.replace(pdf_tables.NOT_IMPORTED, "")
    if "损坏" in reason and "加密" in reason:
        return "文件损坏、加密或不是能识别的表格"
    if "密码" in reason or "加密" in reason:
        return "文件已加密，需要密码"
    if "编码" in reason:
        return "文字编码无法识别"
    if "分隔符" in reason:
        return "无法确定各列的分隔方式"
    if "超出" in reason or "超过" in reason:
        return "超出单个文件的处理上限"
    if "列数不一致" in reason:
        return "表头与数据的列数不一致"
    if any(word in reason for word in ("损坏", "不完整", "校验", "签名不符", "结构")):
        return "文件损坏或不完整，无法读取"
    if any(word in reason for word in ("表头", "缺少", "字段", "映射")):
        return "没有找到可识别的流水表头"
    return "无法作为流水表格读取"


# Plain reasons that mean nothing of the file can be kept: it is damaged,
# locked, empty, or text in an encoding that cannot be told (unreadable).
# Any other unread file is a document kept as an attachment.
FAILED_MEMBER_REASONS = frozenset((EMPTY_MEMBER_REASON, DAMAGED_CONTAINER_REASON, ENCRYPTED_MEMBER_REASON,
                                   "文件损坏、加密或不是能识别的表格", "文件已加密，需要密码", "文件损坏或不完整，无法读取",
                                   "文字编码无法识别"))
SYSTEM_METADATA_REASON = "系统元数据文件"


def member_kept(reason):
    """Whether a member that was not read is still a document worth keeping."""
    return reason != SYSTEM_METADATA_REASON and plain_member_reason(reason) not in FAILED_MEMBER_REASONS


def _note_rows(payload, suffix):
    """Rows of a text member for note reading only (never for money)."""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = payload.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        return []
    delimiter = "\t" if suffix == ".tsv" or "\t" in text.split("\n", 1)[0] else ","
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def parse(source, profile=PROFILE, *, upload_notes=None, structure_reading=False, long_numbers=True, unit_statement=None,
          source_name="", **options):
    """Parse a package; a second pass applies another member's currency note.

    A member table without a currency column keeps the CNY default only when
    no other member (an account file, a note) states a foreign currency. The
    first pass reports each member's note; when one withholds another member's
    default, the package is parsed once more with that note, inside the same
    member and byte limits.

    One batch of a larger upload passes upload_notes: the members of the whole
    upload, in its order, that state a foreign currency. The plan reports this
    package's own notes and defaulted members under UPLOAD_NOTES_KEY.

    ``structure_reading`` reads an ordinary member like the same table alone
    (table_structure_reading); trial members keep their own rules. ``source_name`` is the package's own file name.
    """
    enabled = (profile in table_import.ARCHIVE_STRUCTURE_PROFILES
               and not options.get("_trial_members") and structure_reading)
    signs = options.get("amount_sign")
    spelling = table_import.table_structure_reading.current_reversal_words(enabled, signs)
    with (table_import.table_structure_reading.reading(enabled, days=signs, reversal_spelling=spelling),
          table_import.long_number_reading.reading(long_numbers),
          table_import.unit_statement_reading.reading(unit_statement), table_import.table_structure_reading.packed_in(source_name)):
        plan = _parse_with_notes(source, profile, upload_notes=upload_notes, **options)
        unit_read = table_import.unit_statement_reading.version()
    if isinstance(plan, dict):
        plan[table_import.table_structure_reading.PLAN_FLAG] = enabled
        plan[table_import.CELL_PLAN_FLAG] = table_import.cell_reading_on()
        plan[table_import.long_number_reading.PLAN_FLAG] = bool(long_numbers)
        plan[table_import.unit_statement_reading.PLAN_FLAG] = unit_read
    return plan


_MEMBER_MAPPINGS = contextvars.ContextVar("member_mappings", default=None)
MEMBER_MAPPING = "mapped_by_user"  # on a document: the user chose the columns of this file


@contextmanager
def member_mappings(chosen):
    """Read with the columns the user chose for single files: {member_path: (mode, mapping)}; every other file is read as ever."""
    token = _MEMBER_MAPPINGS.set(chosen or None)
    try:
        yield
    finally:
        _MEMBER_MAPPINGS.reset(token)


def _mapped_by_user(path):
    """The user's (mode, mapping) for one file of the package, or None. A sheet stands for its workbook."""
    for member, chosen in (_MEMBER_MAPPINGS.get() or {}).items():
        if member == path or member.startswith(path + "/"):
            return chosen
    return None


def _check_member_mapping(part, mapping, trade_no):
    """The file must be read by exactly the columns named, or the preview is refused; nothing falls back in silence."""
    tables = [document for document in part["documents"] if document.get("header_rows")]
    if len(tables) != 1 or len(tables[0]["header_rows"]) != 1:
        raise table_import.ModelColumnError("这份文件含多张表或多段表头，请单独导入该文件后核对字段")
    read = {(entry["field"], entry["column"]) for entry in part["mapping_evidence"]}
    if trade_no and ("trade_no", trade_no) not in read:
        raise table_import.ModelColumnError("压缩包内的流水号列按原表读取，如需改选请单独导入该文件")
    if any(pair not in read for pair in mapping.items()):
        raise table_import.ModelColumnError("所选列未能用于这份文件，请单独导入该文件后核对字段")
    tables[0][MEMBER_MAPPING] = True


# Stand among the noted members of an upload for how its members write D and J; no path holds a NUL.
# 单位：万元 in a file without payments (说明.csv), as one note of the upload: the file and the unit.
UNIT_NOTE = "\0unit\0"
LETTER_NOTES = {"pair": "\0dj", "debit": "\0dc"}


@contextmanager
def _letters_elsewhere(facts):
    token = table_import.table_amount_sign.PINYIN_ELSEWHERE.set(facts)
    try:
        yield
    finally:
        table_import.table_amount_sign.PINYIN_ELSEWHERE.reset(token)


def _parse_with_notes(source, profile, upload_notes=None, **options):
    found = {"notes": {}, "defaulted": set(), "letters": {}, "units": {}}
    told_units = [tuple(note[len(UNIT_NOTE):].split("\0")) for note in upload_notes or () if note.startswith(UNIT_NOTE)]
    told = frozenset(fact for fact, note in LETTER_NOTES.items() if note in (upload_notes or ()))
    upload_notes = None if upload_notes is None else [path for path in upload_notes if path not in LETTER_NOTES.values() and not path.startswith(UNIT_NOTE)]
    with _letters_elsewhere(told), unit_captions.elsewhere(told_units):
        plan = _parse(source, profile, _collect=found, **options)
    notes = list(found["notes"]) if upload_notes is None else [
        *upload_notes, *(path for path in found["notes"] if path not in upload_notes)]
    needed = {path: next(other for other in notes if other != path)
              for path in found["defaulted"] if any(other != path for other in notes)}
    # A member that writes only D is read again as the others use the letter (table_amount_sign.pinyin_facts).
    facts = frozenset().union(told, *found["letters"].values())
    lone = [path for path, own in found["letters"].items() if "lone" in own]
    turned = bool(lone and "pair" in facts and any(facts - {"lone"} - told - found["letters"][path] for path in lone))
    units = [*told_units, *(note for note in found["units"].items() if note not in told_units)]
    collected = {"notes": [*found["notes"], *(f"{UNIT_NOTE}{path}\0{unit}" for path, unit in found["units"].items()), *(note for fact, note in LETTER_NOTES.items() if fact in facts - told)],
                 "defaulted": sorted(found["defaulted"]), "lone": lone}
    if not needed and not turned and units == told_units:
        plan[UPLOAD_NOTES_KEY] = collected
        return plan
    if plan.get("_details_pool") is not None:
        plan["_details_pool"].close()
    if plan.get("_plan_store") is not None:
        plan["_plan_store"].close()
    with _letters_elsewhere(facts if turned else told), unit_captions.elsewhere(units):
        plan = _parse(source, profile, _member_notes=needed, **options)
    plan[UPLOAD_NOTES_KEY] = collected
    return plan


def read_leaf(payload, path, suffix, *, profile, as_pdf=False, details_pool=None, books=None, member_retention=None,
              member_isolation=None, narrative_decisions=False, trial_members=False, ordinary_source_posting=False,
              transaction_status_policy=None, foreign_elsewhere=None, collect=False, amount_sign=False):
    """The plan of one table member, from its bytes and the reading settings alone.

    It knows nothing of the other members, so member_readers may run it in another process. ``found``: what the
    member states for the rest of the upload (``_parse_with_notes``). ``reason``: why it is retained unread.
    ``unread``: whether the reading failed and the member is only kept.
    """
    found, reason, unread = {}, None, False

    def leaf(part, intake=False):
        return {"part": part, "intake": intake, "found": found, "reason": reason, "unread": unread}

    try:
        if not books and member_retention == MEMBER_RETENTION_POLICY and suffix in {".csv", ".tsv", ".txt"}:
            from .services import trial_delayed_pair
            if settlement_header := trial_delayed_pair.declaration_header(payload):
                return leaf(_settlement_intake(payload, path, settlement_header), intake=True)
            if suffix == ".txt" and (statement := trial_delayed_pair.scope_statement(payload)):
                return leaf(_reference_scope_intake(payload, path, statement), intake=True)
            if (narrative_decisions and suffix == ".txt"
                    and (description := _trial_narrative_note(payload, path)) is not None):
                return leaf(description, intake=True)
        # XLS always goes through the typed BIFF reader, even
        # when its bytes resemble a recognized auxiliary CSV.
        header, encoding = (books.rows[1], books.encoding) if books else ([], None) if suffix == ".xls" else _header(payload)
        delimiter = ","
        decoded_csv = None
        if profile in table_import.SOURCE_CONTRACT_PROFILES and suffix in {".csv", ".tsv", ".txt"}:
            decoded_csv = table_import._DecodedCSV(payload, suffix, profile)
            header = [cell.strip() for cell in decoded_csv.header]
            encoding, delimiter = decoded_csv.encoding, decoded_csv.delimiter
        if (profile not in EVIDENCE_PROFILES and profile not in table_import.NATIVE_OBSERVATION_PROFILES
                and len(header) == len(feedback_import.COLUMNS)
                and frozenset(header) == frozenset(feedback_import.COLUMNS)):
            # Generic mapping cannot downgrade a verified profile's
            # cancellation/identity semantics inside a new envelope.
            raise table_import.TableImportError("新反馈包包含需使用原规则的旧版交易表，整包未接纳；未降级解释资金记录")
        native_observations = profile in table_import.NATIVE_OBSERVATION_PROFILES
        role, source_auxiliary = _auxiliary_role(header, profile)
        if member_retention == MEMBER_RETENTION_POLICY and len(header) != len(set(header)):
            role, source_auxiliary = None, False
        member_profile = (profile if profile in EVIDENCE_PROFILES or profile in {GUARDED_PROFILE, PRECISE_PROFILE, REFERENCE_ROLE_PROFILE, OPTIONAL_REFERENCE_PROFILE, TIME_ROLE_PROFILE, ZONED_PROFILE, SOURCE_CONTRACT_PROFILE, SOURCE_TEXT_PROFILE, BANK31_VARIANT_PROFILE, SOURCE_LEDGER_PROFILE, POSTING_PAIR_PROFILE, AUXILIARY_SCOPE_PROFILE, NATIVE_OBSERVATION_PROFILE, UNORIENTED_PROFILE, NATIVE31_PROFILE, SOURCE_OBSERVATION_PROFILE, AUXILIARY_ROWS_PROFILE, *BANK_SOURCE_CSV_PROFILES} else
                          table_import.ARCHIVE_MEMBER_PROFILE if profile == HEADER_PROFILE
                          else table_import.IDENTITY_PROFILE)
        if role or member_profile != profile:
            decoded_csv = None
        declared = None
        if member_retention == MEMBER_RETENTION_POLICY:
            declared = (_scoped_note(payload, path) if suffix == ".txt" else None)
            if declared is None and suffix in {".csv", ".tsv", ".txt"}:
                declared = _declared_intake_table(payload, path, header, encoding, delimiter)
        if declared is not None:
            return leaf(declared, intake=True)
        strict_pairing = (frozenset({table_import.BANK_FEEDBACK_32_COLUMNS, *(
            (frozenset(feedback_import.COLUMNS),) if profile in EVIDENCE_PROFILES or native_observations else ())})
            if profile in CANCELLATION_PROFILES and suffix == ".csv" else frozenset())

        # The reference policy reads the transaction number by its own column.
        by_hand, chosen_number = _mapped_by_user(path), None
        if by_hand is not None:
            if role:
                raise table_import.ModelColumnError("这份文件不是流水表，不能改选字段")
            chosen = dict(by_hand[1])
            if profile in REFERENCE_PROFILES:
                chosen_number = chosen.pop("trade_no", None)
            by_hand = {"mode": by_hand[0], "mapping": chosen, "_manual_mapping_evidence": True}

        def member_parse(**extra):
            return table_import.parse(
                        io.BytesIO(payload), suffix=suffix, _pdf=as_pdf,
                        profile=member_profile,
                        _ordinary_source_posting=ordinary_source_posting,
                        reference_policy=(table_import.TRANSACTION_REFERENCE_POLICY
                                          if profile in REFERENCE_PROFILES else None),
                        _details_pool=details_pool,
                        _defer_occurrence_binding=profile in EVIDENCE_PROFILES,
                        _retain_csv_format=profile in CANCELLATION_PROFILES and suffix == ".csv",
                        _trial_archive_member=trial_members and suffix in {".csv", ".xlsx"},
                        transaction_status_policy=transaction_status_policy,
                        _foreign_elsewhere=foreign_elsewhere,
                        _report_currency_notes=collect,
                        _structure_reading=table_import.table_structure_reading.active(),
                        _source_name=path.rsplit("/", 1)[-1],
                        **{"_decoded_csv": decoded_csv, "_amount_sign": amount_sign,
                           "_strict_pairing": strict_pairing, **(by_hand or {}), **extra})
        with table_import.member_scope(path), localcontext() as context:
            if profile in CANCELLATION_PROFILES:
                context.prec = max(context.prec, 50)
            part = (_auxiliary(payload, path, header, encoding, role, evidence=profile in EVIDENCE_PROFILES and not source_auxiliary,
                               native_observations=native_observations, delimiter=delimiter) if role
                    else table_import.parse(
                        io.BytesIO(payload), suffix=suffix, _pdf=as_pdf,
                        profile=member_profile,
                        _ordinary_source_posting=ordinary_source_posting,
                        reference_policy=(table_import.TRANSACTION_REFERENCE_POLICY
                                          if profile in REFERENCE_PROFILES else None),
                        _details_pool=details_pool,
                        _defer_occurrence_binding=profile in EVIDENCE_PROFILES,
                        _retain_csv_format=profile in CANCELLATION_PROFILES and suffix == ".csv",
                        _decoded_csv=decoded_csv,
                        _trial_archive_member=trial_members and suffix in {".csv", ".xlsx"},
                        transaction_status_policy=transaction_status_policy,
                        _foreign_elsewhere=foreign_elsewhere,
                        _report_currency_notes=collect,
                        _amount_sign=amount_sign, _strict_pairing=strict_pairing,
                        # Read like the same table alone (F25 reads the member's name).
                        _structure_reading=table_import.table_structure_reading.active(),
                        _long_numbers=table_import.long_number_reading.active(),
                        _source_name=path.rsplit("/", 1)[-1], **(by_hand or {})))
        if by_hand is not None:
            _check_member_mapping(part, by_hand["mapping"], chosen_number)
        if collect and not role:
            if part.pop("_currency_note", None):
                found["notes"] = True
            found["letters"] = part.pop("_pinyin", frozenset())
            if unit := part.pop("_unit_note", None):
                found["units"] = unit
            if part.pop("_default_cny", False):
                found["defaulted"] = True
        elif collect and suffix in {".csv", ".tsv", ".txt"}:
            # Auxiliary members (account lists, notes) are read whole.
            if table_import._preamble_withholds_cny(note := _note_rows(payload, suffix)):
                found["notes"] = True
            if table_import.table_structure_reading.units_beside() and (stated := unit_captions.of_notes(note)):
                found["units"] = stated[1]
        if role and profile in table_import.AUXILIARY_ROWS_ARCHIVE_PROFILES:
            part["documents"][0]["columns"] = table_import._columns(header, profile)
        if role and member_retention == MEMBER_RETENTION_POLICY:
            document = part["documents"][0]
            intake_role = _intake_aux_role(header, role)
            if intake_role != role:
                _declare_intake_role(part, intake_role)
        if profile in CANCELLATION_PROFILES and not role and suffix == ".csv":
            strict = part.get("profile") not in table_import.TRIAL_TABLE_PROFILES

            def reparse(overrides):
                with table_import.member_scope(path), localcontext() as context:
                    context.prec = max(context.prec, 50)
                    again = member_parse(_decoded_csv=None, _amount_sign_overrides=overrides)
                for key in ("_currency_note", "_default_cny", "_unit_note"):
                    again.pop(key, None)
                return again
            try:
                # B3/H1: the strict pairing reads its rows first;
                # the rows it leaves go on through the reading.
                if strict:
                    part = table_cancellations.resolve_strict(
                        part, payload, reparse, record=True,
                        allow_feedback28=profile in EVIDENCE_PROFILES or native_observations,
                        csv_format=part.get("_csv_format"))
                elif (fallback := part.pop(table_import.table_amount_sign.FALLBACK, None)) and (
                        fallback["extra"]):
                    explicit = part.get(table_import.statement_evidence.PLAN_FLAG, False)
                    interval_read = part.get(table_import.return_interval.PLAN_FLAG, False)
                    part = reparse({"direction": {**fallback["base"]["direction"], **fallback["extra"]},
                                    "status": fallback["base"]["status"]})
                    if explicit:
                        part[table_import.statement_evidence.PLAN_FLAG] = explicit
                    if interval_read:
                        part[table_import.return_interval.PLAN_FLAG] = interval_read
            finally:
                part.pop("_csv_format", None)
                part.pop(table_import.table_amount_sign.FALLBACK, None)
        else:
            part.pop("_csv_format", None)
            part.pop(table_import.table_amount_sign.FALLBACK, None)
    except table_import.ModelColumnError:
        # A frozen reading that does not fit is no damaged member.
        raise
    except table_import.TableImportError as error:
        if _mapped_by_user(path) is not None:
            # Columns that do not fit are the user's to correct; the file itself is not damaged.
            raise table_import.ModelColumnError(str(error)) from None
        unread = True
        if member_retention == MEMBER_RETENTION_POLICY and str(error) in _UNREADABLE_MEMBER_ERRORS:
            part = _unreadable_member(payload, path)
        elif member_isolation and str(error) not in _PACKAGE_MEMBER_ERRORS:
            reason = str(error)
            part = _unreadable_member(payload, path, reason=str(error), policy=member_isolation)
        else:
            raise
    return leaf(part)


def _parse(source, profile=PROFILE, *, _stage=False, _operation_scopes=False, member_retention=None,
           pdf_member_observations=False, narrative_decisions=False, _trial_members=False,
           transaction_status_policy=None, ordinary_source_posting=False, _collect=None, _member_notes=None,
           member_isolation=None, defer_unreadable=False, amount_sign=False):
    if profile not in SUPPORTED_PROFILES:
        raise table_import.TableImportError("不支持的反馈包解析规则")
    if member_isolation not in (None, MEMBER_ISOLATION_POLICY):
        raise table_import.TableImportError("不支持的目录成员隔离规则")
    if transaction_status_policy is not None and (transaction_status_policy != table_import.TRANSACTION_STATUS_POLICY
            or profile not in table_import.PRECISE_PROFILES):
        raise table_import.TableImportError("不支持的交易状态解释规则")
    if member_retention is not None and (member_retention != MEMBER_RETENTION_POLICY or profile not in EVIDENCE_PROFILES):
        raise table_import.TableImportError("不支持的目录成员保全规则")
    from .services import book_scope
    books = book_scope.active
    if books:
        if profile != BANK_SOURCE_EVIDENCE_PROFILE:
            raise table_import.TableImportError("限定账簿的原件版本不一致")
        books.bind(source)
    replay_trial = profile == TRIAL_MEMBER_PROFILE
    trial_members = replay_trial or _trial_members and profile == BANK_SOURCE_EVIDENCE_PROFILE
    if replay_trial:
        profile = BANK_SOURCE_EVIDENCE_PROFILE
    plan = {"profile": profile, "mode": "B", "mapping": {}, "columns": [], "sheet": "",
            "rows": [], "records": [], "members": [], "documents": [], "mapping_evidence": []}
    if profile in CANCELLATION_PROFILES:
        plan.update(cancelled_rows=[], cancellations=[])
    if _stage and (profile in EVIDENCE_PROFILES or profile in {SOURCE_OBSERVATION_PROFILE, AUXILIARY_ROWS_PROFILE, *BANK_SOURCE_CSV_PROFILES}):
        from .import_staging import stage_plan
        stage_plan(plan)
    budget = {"members": 0, "bytes": 0}
    member_limit, expanded_limit = _entry_limits(profile)
    record_limit = EVIDENCE_MAX_RECORDS if profile in EVIDENCE_PROFILES else MAX_RECORDS
    seen = set()
    selected = False
    retained = {}  # member path -> why it was retained without being read
    statistics = table_cancellations.Statistics() if profile in CANCELLATION_PROFILES else None
    from .import_staging import DetailsPool, PackedDetails
    details_pool = DetailsPool() if profile in EVIDENCE_PROFILES else None
    if details_pool is not None:
        plan["_details_pool"] = details_pool

    def working_pool():
        nonlocal details_pool
        if details_pool is not None and details_pool._closed:
            details_pool = DetailsPool()
            plan["_details_pool"] = details_pool
        return details_pool

    def merge(part, prefix, family=""):
        nonlocal selected
        working_pool()
        offset = len(plan["records"])
        if offset + len(part["records"]) > record_limit:
            raise table_import.TableImportError("反馈包记录数超出安全处理范围")
        if receipt := part.get(table_import.SOURCE_POSTING_HOLDS_KEY):
            combined = plan.setdefault(table_import.SOURCE_POSTING_HOLDS_KEY, {"policy":receipt["policy"],"held":[]})
            combined["held"].extend([offset+number, reason] for number,reason in receipt["held"])
        hashes = {member["member_path"]: member["sha256"] for member in part["members"]}
        if affected := part.get(table_import.table_structure_reading.AFFECTED):
            reading = table_import.table_structure_reading.AFFECTED
            plan[reading] = sorted({*plan.get(reading, ()), *affected})
        from .services import trial_trace_decision
        if meaning := part.get(trial_trace_decision.MEANING_PLAN_KEY):
            plan[trial_trace_decision.MEANING_PLAN_KEY] = meaning
        # A member read through the long-number reading marks the whole source (F12).
        if part.get(table_import.long_number_reading.AFFECTED):
            plan[table_import.long_number_reading.AFFECTED] = True
        if questions := part.get(table_import.table_structure_reading.TOTAL_QUESTION_COUNT):
            counted = table_import.table_structure_reading.TOTAL_QUESTION_COUNT
            plan[counted] = plan.get(counted, 0) + questions
        beside = table_import.table_structure_reading.BESIDE
        for old_path, *place in part.get(beside, ()):
            plan.setdefault(beside, []).append((prefix if old_path in {"table.csv", prefix} else f"{prefix}/{old_path}", *place))
        # Rows the same-class identity reading marks, counted per member (I1).
        for field, count in (part.get(table_import.identity_complement.QUESTION_COUNTS) or {}).items():
            marks = plan.setdefault(table_import.identity_complement.QUESTION_COUNTS, {})
            marks[field] = marks.get(field, 0) + count
        if part.get("profile") in table_import.TRIAL_TABLE_PROFILES:
            family = prefix
            plan["profile"] = TRIAL_MEMBER_PROFILE
        for record in part["records"]:
            old_path = record["member_path"]
            path = prefix if old_path in {"table.csv", prefix} else f"{prefix}/{old_path}"
            record.update(record_no=offset + record["record_no"], member_path=path,
                          record_key=table_import.record_key(path, hashes[old_path], record["source_row"]))
            if part.get("profile") in table_import.TRIAL_TABLE_PROFILES:
                record["details"][table_import.TRIAL_MEMBER_PROFILE_FIELD] = part["profile"]
            for field in ("paired_record_no", "cancellation_witness_record_no"):
                if field in record["details"]:
                    record["details"][field] = str(offset + int(record["details"][field]))
            if details_pool is not None and not isinstance(record["details"], PackedDetails):
                record["details"] = details_pool.pack(record["details"])
        for kind in ("rows", "cancelled_rows"):
            posting_records = {} if kind == "rows" and profile in table_import.SOURCE_CONTRACT_PROFILES else None
            for row in part.get(kind, ()):
                record = part["records"][row["_source_row"] - 1]
                row.update(_source_row=record["record_no"], _source_sheet="", _source_row_kind=table_import.ROW_KIND,
                           _record_key=record["record_key"])
                if posting_records is not None and (repeat := row.get("_source_posting_repeat_key")):
                    # This member's bytes are fixed and its path is unique in
                    # the archive. Bind to the first retained position before
                    # its rows are encoded into the staging store.
                    key = record["member_path"], repeat
                    row["_source_posting_record_key"] = posting_records.setdefault(key, record["record_key"])
        for member in part["members"]:
            member["member_path"] = prefix if member["member_path"] in {"table.csv", prefix} else f"{prefix}/{member['member_path']}"
        for field in ("documents", "mapping_evidence"):
            for entry in part[field]:
                if entry.get("member_path"):
                    entry["member_path"] = prefix if entry["member_path"] in {"table.csv", prefix} else f"{prefix}/{entry['member_path']}"
            plan[field].extend(part[field])
        if not selected and part["columns"]:
            plan.update(mode=part["mode"], mapping=part["mapping"], columns=part["columns"])
            selected = True
        plan.setdefault("_member_families", {}).update({member["member_path"]: family for member in part["members"]})
        if statistics is not None:
            statistics.add(part)
        for field in ("rows", "records", "members"):
            plan[field].extend(part[field])
        if profile in CANCELLATION_PROFILES:
            plan["cancelled_rows"].extend(part.get("cancelled_rows", []))
            plan["cancellations"].extend({key: value + offset for key, value in pair.items()}
                                         for pair in part.get("cancellations", []))
        if "_plan_store" in plan:
            # visit() retains its previous `part` while parsing the next RHS.
            # Release the just-staged member before starting that next parser.
            for key in ("rows", "records", "cancelled_rows", "cancellations"):
                part.get(key, []).clear()
            # All note bytes now belong to the complete plan. The member's
            # packing spill need not duplicate the entire archive on disk.
            if details_pool is not None:
                plan["_plan_store"].member_note_encoded_bytes += details_pool._memory_bytes + details_pool._spool_bytes
                details_pool.close()

    readers, waiting, held = None, deque(), 0

    def begin(path, prefix, payload, suffix, as_pdf):
        """Read a table member, here or beside the others; what it holds is merged in the archive's order."""
        arguments = dict(path=path, suffix=suffix, profile=profile, as_pdf=as_pdf,
                         member_retention=member_retention, member_isolation=member_isolation,
                         narrative_decisions=narrative_decisions, trial_members=trial_members,
                         ordinary_source_posting=ordinary_source_posting,
                         transaction_status_policy=transaction_status_policy,
                         foreign_elsewhere=(_member_notes or {}).get(path), collect=_collect is not None,
                         amount_sign=amount_sign)
        job = None
        # A PDF starts a reader of its own; an archive of books is read as one.
        if readers is not None and not as_pdf and (cost := member_readers.member_cost(payload, suffix)) is not None:
            while waiting and not readers.fits(cost):
                run_first()
            if readers.fits(cost):
                job = readers.submit({**arguments, "packed": details_pool is not None}, payload, cost)

        def finish():
            try:
                answer = job.result() if job is not None else None
                if answer is not None:
                    leaf, marks = answer
                    member_readers.take_marks(marks)
                else:
                    leaf = read_leaf(payload, **arguments, details_pool=working_pool(), books=books)
                take(leaf, path, prefix, as_pdf)
            finally:
                if job is not None:
                    readers.release(job)
        in_turn(finish, job, len(payload))

    def take(leaf, path, prefix, as_pdf):
        part, found = leaf["part"], leaf["found"]
        row_readers.add(leaf.get("rows_read", ()))
        for kind in ("notes", "letters", "units"):
            if kind in found:
                _collect[kind][path] = found[kind]
        if "defaulted" in found:
            _collect["defaulted"].add(path)
        if leaf["reason"] is not None:
            retained[path] = leaf["reason"]
            if as_pdf:
                plan[PDF_MEMBERS_KEY][path] = leaf["reason"]
        if leaf["intake"]:
            merge(part, path, prefix)
            return
        if observed := part.pop(table_import.statement_evidence.PLAN_FLAG, None):
            plan[table_import.statement_evidence.PLAN_FLAG] = observed
        if interval_read := part.pop(table_import.return_interval.PLAN_FLAG, None):
            plan[table_import.return_interval.PLAN_FLAG] = interval_read
        if part.pop(table_import.BALANCE_AFFECTED, None):
            plan[table_import.BALANCE_AFFECTED] = True
        if (affected := part.pop(table_import.table_amount_sign.AFFECTED, None)) is not None:
            if table_import.table_amount_sign.earlier(amount_sign):
                plan[table_import.table_amount_sign.PLAN_VERSION] = amount_sign
            # Present: the reading read a member; True: it changed one.
            plan[table_import.table_amount_sign.AFFECTED] = (
                plan.get(table_import.table_amount_sign.AFFECTED, False) or affected)
        merge(part, path, prefix)

    def run_first():
        nonlocal held
        _, action, size = waiting.popleft()
        held -= size
        try:
            action()
        except BaseException:
            # Members after the one that fails are not read any more, as when one is read after the other.
            waiting.clear()
            raise

    def in_turn(action, job=None, size=0):
        """Run ``action`` after those of all earlier members. ``size``: the bytes it keeps until then."""
        nonlocal held
        waiting.append((job, action, size))
        held += size
        running = sum(job is not None for job, _, _ in waiting)
        while waiting and (waiting[0][0] is None or waiting[0][0].done.is_set() or held > _WAITING_BYTES
                           or running > readers.count):
            running -= waiting[0][0] is not None
            run_first()

    def keep(path, prefix, planned, payload, *args, **options):
        in_turn(lambda: merge(planned(payload, *args, **options), path, prefix), size=len(payload))

    def note(key, path, value):
        in_turn(lambda: plan.setdefault(key, {}).update({path: value}))

    @contextmanager
    def side_by_side(archive, depth):
        nonlocal readers
        if depth or books:
            yield
            return
        entries = [info for info in archive.infolist() if not info.is_dir()]
        tables = sum(PurePosixPath(info.filename).suffix.lower() in _SPLIT_SUFFIXES for info in entries)
        # A nested archive may hold several tables.
        nested = any(info.filename.lower().endswith((".zip", ".rar", ".7z")) for info in entries)
        with member_readers.for_archive(sum(info.file_size for info in entries), tables > 1 or nested) as readers:
            try:
                yield
            except Exception:
                # What is wrong with the archive comes after an earlier member's own error.
                while waiting:
                    run_first()
                raise
            while waiting:
                run_first()

    def visit(stream, prefix="", depth=0, shown_prefix=""):
        try:
            # A nested archive arrives already decoded and verified (SpooledArchive).
            with (stream if isinstance(stream, rar_archive.SpooledArchive)
                  else rar_archive.open_archive(stream, decoded_limit=max(expanded_limit - budget["bytes"], 0))) as archive, side_by_side(archive, depth):
                local = set()
                if not depth:
                    import_progress.expect(sum(info.file_size for info in archive.infolist() if not info.is_dir()), archive=True)
                for info in archive.infolist():
                    budget["members"] += 1
                    if budget["members"] > member_limit:
                        raise table_import.TableImportError("反馈包成员数超出安全处理范围")
                    # ZipInfo.filename may already truncate a NUL or normalize
                    # a platform separator. Validate the retained raw name.
                    name = _path(info.orig_filename)
                    if name in local:
                        raise table_import.TableImportError("反馈包包含重复成员路径")
                    local.add(name)
                    if info.flag_bits & 1:
                        raise table_import.TableImportError(ENCRYPTED_ARCHIVE_MESSAGE)
                    if stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK:
                        raise table_import.TableImportError("反馈包不接受加密成员或符号链接")
                    if info.is_dir():
                        continue
                    path = f"{prefix}/{name}" if prefix else name
                    shown = display_name(info).rstrip("/")
                    shown_path = f"{shown_prefix}/{shown}" if shown_prefix else shown
                    if shown_path != path:
                        note(MEMBER_NAMES_KEY, path, shown_path)
                    if path in seen:
                        raise table_import.TableImportError("反馈包成员来源位置冲突")
                    seen.add(path)
                    metadata = bool(member_isolation) and system_metadata(name)
                    if books and path != books.part:
                        continue
                    suffix = PurePosixPath(name).suffix.lower()
                    if profile not in EVIDENCE_PROFILES and suffix not in (".csv", ".zip", ".rar") and not metadata:
                        raise table_import.TableImportError("反馈包包含尚未适配的成员类型，整包未接纳")
                    if not 0 <= info.file_size <= MAX_MEMBER_BYTES:
                        raise table_import.TableImportError("反馈包单成员超出安全处理大小")
                    chunks, size = [], 0
                    with archive.open(info) as leaf:
                        while block := leaf.read(min(1024 * 1024, MAX_MEMBER_BYTES - size + 1)):
                            size += len(block)
                            budget["bytes"] += len(block)
                            if size > MAX_MEMBER_BYTES or budget["bytes"] > expanded_limit:
                                raise table_import.TableImportError("反馈包累计展开量超出安全处理范围")
                            chunks.append(block)
                    if size != info.file_size:
                        raise table_import.TableImportError("反馈包成员大小校验失败")
                    payload = b"".join(chunks)
                    # The complete, size-checked payload owns these bytes now.
                    # Keep no second chunk buffer through member interpretation.
                    chunks.clear()
                    in_turn(partial(import_progress.next_member, 0 if depth else size))
                    as_pdf = (member_isolation and not metadata and suffix in {".pdf", ".xls"} and pdf_tables.is_pdf(payload)
                              and not (pdf_member_observations or trial_members))
                    if as_pdf:
                        # A text PDF is read as its tables, as the same file alone. A session
                        # previewed before that has a profile that only keeps it.
                        as_pdf = profile in XLS_EVIDENCE_PROFILES
                        note(PDF_MEMBERS_KEY, path, pdf_tables.READING if as_pdf else PDF_MEMBER_KEPT)
                    if as_pdf:
                        note("_member_readings", path, pdf_tables.READING)
                        suffix = ".xls"
                    elif member_isolation and not metadata:
                        # A workbook is read by its leading bytes; the name stays the member path.
                        if reading := table_xls.reading_kind(io.BytesIO(payload), suffix):
                            note("_member_readings", path, reading)
                        suffix = table_xls.detected_suffix(payload, suffix)
                    if metadata:
                        # Never read as a table: retained without a flow or a failure.
                        retained[path] = SYSTEM_METADATA_REASON
                        keep(path, prefix, import_attachments.plan, payload, path, system_metadata=True)
                    elif (suffix == ".zip" or suffix == ".rar" and rar_archive.is_rar(io.BytesIO(payload))
                          or member_isolation and suffix == ".7z" and rar_archive.is_7z(io.BytesIO(payload))):
                        if depth >= MAX_DEPTH:
                            raise table_import.TableImportError("反馈包嵌套层数超出安全处理范围")
                        nested = io.BytesIO(payload)
                        if member_isolation:
                            # Decoded once and verified before anything of it is
                            # merged; read from those buffers. A damaged or locked
                            # one is retained and listed, the rest imports.
                            problem, nested = _open_nested(payload, max(expanded_limit - budget["bytes"], 0),
                                                           max(member_limit - budget["members"], 0))
                            if problem:
                                retained[path] = problem
                                keep(path, prefix, _unreadable_member, payload, path, reason=problem, policy=member_isolation)
                                nested = None
                        if nested is not None:
                            visit(nested, path, depth + 1, shown_path)
                    elif suffix == ".pdf" and pdf_member_observations and member_retention == MEMBER_RETENTION_POLICY:
                        keep(path, prefix, lambda payload, path: pdf_text_observations.archive_plan(payload, path)
                             or import_attachments.plan(payload, path), payload, path)
                    elif suffix not in (".csv", ".tsv", ".txt", ".xlsx") and not (
                            suffix == ".xls" and profile in XLS_EVIDENCE_PROFILES
                            or suffix == ".pdf" and member_isolation and not payload):
                        keep(path, prefix, import_attachments.plan, payload, path)
                    elif member_isolation and not payload:
                        retained[path] = EMPTY_MEMBER_REASON
                        keep(path, prefix, _unreadable_member, payload, path, reason=EMPTY_MEMBER_REASON, policy=member_isolation)
                    else:
                        begin(path, prefix, payload, suffix, as_pdf)
                    payload = None
        except rar_archive.EncryptedArchive:
            raise table_import.TableImportError(ENCRYPTED_ARCHIVE_MESSAGE) from None
        except rar_archive.ArchiveLimitError as error:
            # The same limit messages as the reading's own checks (batching keys on them).
            raise table_import.TableImportError(_LIMIT_MESSAGES[error.kind]) from None
        except rar_archive.ArchiveTimeout as error:
            raise table_import.TableImportError(str(error)) from None
        except (zipfile.BadZipFile, RuntimeError, OSError, ValueError) as error:
            if isinstance(error, table_import.TableImportError):
                raise
            raise table_import.TableImportError("反馈包读取或完整性校验失败，整包未接纳") from None

    try:
        try:
            source.seek(0)
            visit(source)
        finally:
            # Break the recursive function's self-cell: it also owns merge/plan,
            # which must not wait for cyclic GC after a completed or failed parse.
            visit = None
        if not plan["members"]:
            raise table_import.TableImportError("反馈包没有可处理的数据成员")
        if member_isolation:
            # Only damaged, locked, empty or system files: nothing to keep. A
            # document not yet readable (PDF, letter, image) is kept as an
            # attachment. One batch of a larger upload leaves the decision to
            # the whole upload.
            kept = [member["member_path"] for member in plan["members"]
                    if member["member_path"] not in retained or member_kept(retained[member["member_path"]])]
            unread = [(member["member_path"], retained[member["member_path"]]) for member in plan["members"]
                      if member["member_path"] in retained][:5]
            plan[UPLOAD_KEPT_KEY] = {"kept": bool(kept), "unread": unread}
            if not kept and not defer_unreadable:
                raise table_import.TableImportError(nothing_kept_message(unread))
        if replay_trial and plan["profile"] != TRIAL_MEMBER_PROFILE:
            raise table_import.TableImportError("目录叶成员与冻结解析版本不一致")
        if profile in CANCELLATION_PROFILES:
            plan["stats"] = statistics.result()
            if profile in EVIDENCE_PROFILES or profile in {SOURCE_OBSERVATION_PROFILE, AUXILIARY_ROWS_PROFILE, *BANK_SOURCE_CSV_PROFILES}:
                from . import evidence_resolution
                # Only the complete envelope knows final member positions and
                # source families. Cancellation and merge need no early binding.
                try:
                    if profile in {SOURCE_OBSERVATION_PROFILE, AUXILIARY_ROWS_PROFILE, *BANK_SOURCE_CSV_PROFILES}:
                        evidence_resolution.bind_families(plan)
                    elif _operation_scopes:
                        evidence_resolution.bind_occurrences(plan, operation_scopes=True)
                    else:
                        evidence_resolution.bind_occurrences(plan)
                except (RuntimeError, OSError, ValueError) as error:
                    if isinstance(error, table_import.TableImportError):
                        raise
                    # Deferred member validation keeps the same public failure
                    # contract it had inside visit(), and the owner closes below.
                    raise table_import.TableImportError("反馈包读取或完整性校验失败，整包未接纳") from None
            return plan
        counts = {key: 0 for key in ("accepted", "unresolved", "non_monetary", "non_transaction", "auxiliary")}
        reasons, totals, examples = {}, {}, []
        directions = direction_totals.DirectionTotals()
        for record in plan["records"]:
            counts[record["disposition"]] += 1
            reasons[record["reason_code"]] = reasons.get(record["reason_code"], 0) + 1
            if record["disposition"] == "unresolved" and len(examples) < 3:
                examples.append({"row": "来源记录", "source_row": record["record_no"], "reason": record["details"]["reason"]})
        with localcontext() as context:
            context.prec = 40
            for row in plan["rows"]:
                totals[row["currency"]] = totals.get(row["currency"], Decimal(0)) + row["amount"]
                directions.add(row, plan["records"])
        plan["stats"] = {"total": len(plan["records"]), "ok": len(plan["rows"]),
                         "skipped": len(plan["records"]) - len(plan["rows"]), "bad_examples": examples,
                         **counts, "reason_counts": reasons,
                         "currency_totals": {currency: format(amount, ".2f") for currency, amount in sorted(totals.items())},
                         "currency_direction_totals": directions.result()}
        return plan
    except BaseException:
        if details_pool is not None:
            details_pool.close()
        if plan.get("_plan_store") is not None:
            plan["_plan_store"].close()
        raise
