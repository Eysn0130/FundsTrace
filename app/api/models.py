"""Explicit JSON models: identifiers and decimal amounts never use JS numbers."""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer


Identifier = Annotated[str, Field(pattern=r"^[1-9][0-9]*$")]
Amount = Annotated[str, Field(pattern=r"^-?[0-9]+\.[0-9]{2}$")]


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApiErrorDetail(ContractModel):
    code: str
    message: str


class ApiError(ContractModel):
    error: ApiErrorDetail


class Case(ContractModel):
    id: Identifier
    name: str
    created_at: str | None


class CurrencyCount(ContractModel):
    currency: str
    count: int


class CurrencyFiles(ContractModel):
    waiting: int
    answered: int


class OpenRowTotal(ContractModel):
    currency: str
    count: int
    amount: Amount | None


class CertainAmount(ContractModel):
    currency: str
    amount: Amount | None
    # Its payments, where the sum beside it states them by currency too.
    count: int | None = None


class CertainPart(ContractModel):
    cnt: int
    amount_totals: list[CertainAmount]


class Certainty(ContractModel):
    """What of a counted sum holds whichever way the open questions are answered, and what may still fall away.
    Both parts add up to it. Neither is stated while the books are being compared, or could not be."""
    state: Literal["settled", "pending", "failed"]
    confirmed: CertainPart | None
    open: CertainPart | None


class CaseListItem(Case):
    certainty: Certainty | None = None
    # Present only when asked for (with_counts).
    flow_count: int | None = None
    account_count: int | None = None
    undecided_groups: list[CurrencyCount] | None = None


class CaseList(ContractModel):
    items: list[CaseListItem]


class CaseCreate(ContractModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def nonempty_name(cls, name):
        name = name.strip()
        if not name:
            raise ValueError("案件名不能为空")
        return name


class CurrencyAmount(ContractModel):
    currency: str
    amount: Amount


class ProjectedCurrencyAmount(ContractModel):
    currency: str | None
    amount: Amount | None


class FundsAmount(ProjectedCurrencyAmount):
    lower: Amount
    upper: Amount | None


class FundsCount(ContractModel):
    lower: int
    upper: int


class FundsProjection(ContractModel):
    policy: Literal["evidence-bounded-funds-v1"]
    status: Literal["exact", "bounded", "unknown"]
    observation_count: int
    confirmed_event_count: int
    unresolved_observation_count: int
    # Later records of two-ledger mirror pairs: listed, not counted again.
    # Omitted when zero, like every other funds producer of this policy.
    folded_observation_count: int = 0
    count: FundsCount
    totals: list[FundsAmount]

    @model_serializer(mode="wrap")
    def _omit_zero_fold(self, handler):
        data = handler(self)
        if data.get("folded_observation_count") == 0:
            data.pop("folded_observation_count")
        return data


class ImportCoverage(ContractModel):
    scope: Literal["source_reported_flows"]
    unresolved_records: int
    non_monetary_records: int
    cancelled_records: int = 0
    excluded_flows: int = 0
    # Rows of the files that stand: the halves of reversal pairs found from the rows themselves, beside those
    # ``cancelled_records`` holds by a cancellation reference, and payments whose original says they did not go through.
    reversed_records: int = Field(default=0, exclude_if=lambda count: not count)
    failed_records: int = Field(default=0, exclude_if=lambda count: not count)
    # Files and sheets that were not read. Each of ``unread_file_records``, counted in unresolved_records, stands for a whole one.
    unread_files: int = Field(default=0, exclude_if=lambda count: not count)
    unread_sheets: int = Field(default=0, exclude_if=lambda count: not count)
    unread_file_records: int = Field(default=0, exclude_if=lambda count: not count)
    financial_interpretation_complete: bool


class ResolutionSummary(ContractModel):
    policy: Literal["typed-account-evidence-v1"]
    revision: str | None
    entities: int
    resolved_endpoints: int
    unresolved_endpoints: int
    conflicts: int
    auxiliary_records: int
    evidence_records: int
    note: str


class ResolutionEntity(ContractModel):
    entity_id: str
    kind: Literal["account", "card", "subaccount", "identifier"]
    account_number: str
    display_account: str
    display_basis: str = "account_number"
    display_card_tied: bool = False
    display_card_candidates: list[str] = Field(default_factory=list)
    display_card_order: str = "none"
    bank: str
    cards: list[str]
    parent_entity_id: str | None
    name_conflict: bool = False
    names: list[str]
    status: str


class ResolutionRegistry(ContractModel):
    case_id: Identifier
    resolution: ResolutionSummary | None
    entities: list[ResolutionEntity]


class EventSummary(ContractModel):
    policy: str
    revision: str
    confirmed_events: int
    confirmed_entries: int
    conflict_entries: int
    unknown_entries: int
    observed_entries: int
    reference_observations: int
    excluded_reference_entries: int
    unresolved_reference_observations: int
    confirmed_amount_totals: list[CurrencyAmount]
    complete_event_total: bool
    note: str


class SourceLedgerSummary(ContractModel):
    count: int
    unknown_effect_count: int
    zero_count: int
    paired_count: int


class CaseStats(ContractModel):
    source_ledger: SourceLedgerSummary | None = None
    funds: FundsProjection | None = None
    analysis_revision: str | None = None
    event_summary: EventSummary | None = None
    statistics_policy: Literal["typed-account-evidence-v1", "evidence-bounded-funds-v1", "source-observations-v1", "selected-transactions-v1"] | None = None
    resolution_revision: str | None = None
    resolution: ResolutionSummary | None = None
    case_id: Identifier
    flows: int | None
    accounts: int
    batches: int
    amount_total: Amount | None
    currency: str | None
    amount_totals: list[ProjectedCurrencyAmount]
    # Always sent; an omission would stay absent (exclude_unset), never read as none.
    currency_counts: list[CurrencyCount] = Field(default_factory=list)
    tmin: str | None = None
    tmax: str | None = None
    time_basis: Literal["utc", "unqualified", "mixed"] | None = None
    undecided_groups: list[CurrencyCount] | None = None
    certainty: Certainty | None = None
    # The rows among them that count nowhere because their direction is open.
    undecided_rows: list[OpenRowTotal] = Field(default_factory=list, exclude_if=lambda rows: not rows)
    # The rows the user gave a direction.
    answered_rows: int = Field(default=0, exclude_if=lambda count: not count)
    # Rows that count while their direction, or whether they count, is asked.
    counted_rows: int = Field(default=0, exclude_if=lambda count: not count)
    # The accounts of files that ask for the currency of their rows, and those the user answered for.
    currency_files: CurrencyFiles | None = Field(default=None, exclude_if=lambda value: value is None)
    # The payments two prints date a day apart whose day is asked, and those the user gave one.
    date_rows: CurrencyFiles | None = Field(default=None, exclude_if=lambda value: value is None)
    # What the originals ask of a whole table, as of its unit, and what the user said of one.
    table_questions: CurrencyFiles | None = Field(default=None, exclude_if=lambda value: value is None)
    # The files that count as they were judged beside one withdrawn since, until each is replaced or withdrawn; every
    # file with payments while their books are being compared or could not be.
    unjudged_files: int = Field(default=0, exclude_if=lambda count: not count)
    # The books are being compared: the figures may change by themselves, and are worth reading again soon.
    ledgers_pending: bool = Field(default=False, exclude_if=lambda pending: not pending)
    import_coverage: ImportCoverage | None = None


class SourceBalanceChange(ContractModel):
    status: Literal["observed", "unknown"]
    difference: Amount | None
    before: Amount | None
    after: Amount | None
    basis: str | None
    reason: str | None
    source_id: str
    previous_source_row: int | None


class SourceLedgerInfo(ContractModel):
    policy: Literal["source-ledger-observations-v1", "source-ledger-unoriented-v1", "source-ledger-unoriented-v2"]
    signed_amount: Amount
    source_direction: str
    self_account: str
    counter_account: str = ""
    counter_name: str = ""
    counter_bank: str = ""
    direction: Literal["in", "out", "unknown"]
    economic_effect: Literal["unknown", "no_movement", "paired_cancellation"]
    economic_amount: Amount | None
    reported_status: str
    balance_change: SourceBalanceChange
    source_id: str
    member_path: str
    source_row: int


class PreviewFlow(ContractModel):
    trade_no: str
    trade_time: str | None
    trade_time_wall: str | None = None
    trade_time_utc: str | None = None
    trade_time_original: str | None = None
    trade_time_offset: str | None = None
    trade_time_basis: Literal["utc", "unqualified"] = "unqualified"
    # The day of a midnight the payment's own clock cell writes out beside other clocks of its column: a screen
    # shows it. Its time of day stays unproved wherever payments are compared (time_precision.written_midnights).
    written_midnights: list[str] = Field(default_factory=list)
    payer_name: str
    payer_account: str
    payer_bank: str
    payee_name: str
    payee_account: str
    payee_bank: str
    amount: Amount
    balance: Amount | None
    currency: str
    summary: str
    channel: str
    self_account: str
    self_name: str
    source_member: str | None = None
    source_row: int | None = None
    source_record_no: int | None = None


class Flow(PreviewFlow):
    # Whether it and another payment may be one, or its own row asks something: the question is open.
    undecided: bool = Field(default=False, exclude_if=lambda undecided: not undecided)
    # What its originals write in a remark column beside the summary, each under its heading (备注：…).
    source_remarks: str = Field(default="", exclude_if=lambda text: not text)
    source_ledger: SourceLedgerInfo | None = None
    amount: Amount | None
    observation_ids: list[Identifier] = Field(default_factory=list)
    observation_count: int = 1
    granularity: Literal["confirmed_event", "unresolved_observation", "observation"] = "observation"
    event_id: str | None = None
    event_state: str = "unknown"
    # Both records of a two-ledger mirror pair present: kept or folded (light row).
    mirror_role: Literal["kept", "folded"] | None = None
    mirror_peer_id: Identifier | None = None
    # Two or more records of a same-side payment the user judged one present:
    # the kept record, or a later one (light row), and the kept record's ID.
    same_side_role: Literal["kept", "folded"] | None = None
    same_side_kept_id: Identifier | None = None
    analysis_revision: str | None = None
    payer_display_account: str = ""
    payee_display_account: str = ""
    self_display_account: str = ""
    raw_payer_account: str = ""
    raw_payee_account: str = ""
    raw_self_account: str = ""
    payer_card: str = ""
    payee_card: str = ""
    self_card: str = ""
    payer_source_account: str = ""
    payee_source_account: str = ""
    self_source_account: str = ""
    payer_card_state: str = ""
    payee_card_state: str = ""
    self_card_state: str = ""
    id: Identifier
    case_id: Identifier
    batch_id: Identifier | None


class FlowPage(ContractModel):
    funds: FundsProjection | None = None
    analysis_revision: str | None = None
    case_id: Identifier
    items: list[Flow]
    # The filtered range's transactions as currently decided; total counts listed rows.
    cnt: int | None = None
    amount_totals: list[ProjectedCurrencyAmount] | None = None
    certainty: Certainty | None = None
    total: int
    page: int
    page_size: int


class AccountIdentity(ContractModel):
    account: str
    name: str


class AccountCandidate(AccountIdentity):
    count: int


class MainAccountBasis(ContractModel):
    """Why a batch without an own column names this main account (endpoint share, F28/F29)."""
    rule: Literal["endpoint_share"]
    rows: int
    total: int
    columns: list[str]


class DetectedMainAccount(AccountIdentity):
    basis: MainAccountBasis | None = Field(default=None, exclude_if=lambda basis: basis is None)


class BadExample(ContractModel):
    row: str
    reason: str
    source_row: int | None = None


class PreviewStats(BaseModel):
    model_config = ConfigDict(extra="allow")
    total: int
    ok: int
    skipped: int
    bad_examples: list[BadExample] = Field(default_factory=list)


class FeedbackMember(ContractModel):
    member_path: str
    role: str
    sha256: str
    size_bytes: int
    encoding: str
    row_count: int


class FeedbackExample(ContractModel):
    member_path: str
    source_row: int
    reason_code: str
    details: dict[str, str] = Field(default_factory=dict)


class FeedbackSkippedMember(ContractModel):
    """A package member the reader could not read; it is listed, not imported."""
    member_path: str
    reason: str


class FeedbackSummary(ContractModel):
    profile: str
    record_total: int
    transaction_total: int
    accepted: int
    review: int
    non_monetary: int = 0
    unresolved: int = 0
    cancelled: int = 0
    excluded_flows: int = 0
    non_transaction: int
    auxiliary: int
    reason_counts: dict[str, int]
    currency_totals: dict[str, Amount]
    members: list[FeedbackMember]
    review_examples: list[FeedbackExample]
    unresolved_examples: list[FeedbackExample] = Field(default_factory=list)
    not_imported: list[FeedbackSkippedMember] = Field(default_factory=list, exclude_if=lambda members: not members)


class ImportSourceColumn(ContractModel):
    index: int
    heading: str
    label: str
    fields: list[str]
    options: list[str]
    primary: bool = False
    method: Literal["rule", "manual", ""]
    status: Literal["mapped", "preserve", "conflict"]


class ImportSourceColumnRegion(ContractModel):
    member_path: str
    header_row: int
    columns: list[ImportSourceColumn]
    source_rows: list[int]
    aligned_count: int


class ImportUnreadRegion(ContractModel):
    """The rows of a file or sheet that stand under a heading the rules do not know, beside or below what was read."""
    member_path: str
    source_row: int  # the first of them
    rows: int
    # The first and last column of a table beside the one that was read, whose own rows may count.
    columns: list[int] = Field(default_factory=list, exclude_if=lambda columns: not columns)


class ImportMemberFailure(ContractModel):
    """A directory or archive member that was retained but could not be read."""
    member_path: str
    # Plain wording; detail keeps the reader's own message when it differs.
    reason: str
    detail: str | None = Field(default=None, exclude_if=lambda detail: detail is None)
    # Source records this failure stands for (1 for a file; a sheet's rows for an unrecognised sheet).
    rows: int = 1


class ImportMemberRepeat(ContractModel):
    """A table whose bytes this case had already imported: it adds no flow."""
    member_path: str
    # The imported file it repeats, the archive that file came in (none alone or
    # in a directory), and the path of the same table in that import.
    filename: str
    archive: str | None = Field(default=None, exclude_if=lambda archive: archive is None)
    source_member: str


class ExportLimitSuspect(ContractModel):
    """An account of a member, or a whole member, whose ledger rows number exactly what an export may stop at.

    A clue only. The export stops at last_row: what may be missing is later than last_time where the rows are
    listed forward, earlier where they are listed in reverse, and either where the order cannot be told.
    """
    scope: Literal["account", "member"]
    member_path: str
    header_row: int | None
    self_account: str | None
    rows: int
    first_row: int
    last_row: int
    first_time: str | None
    last_time: str | None
    listed: Literal["forward", "reverse"] | None


class QueryLimit(ContractModel):
    """A query the bank itself says went past its limit, so the ledger here is incomplete.

    Of the account, or, where the row names none, of the file. answered_from and answered_to are the days it did
    answer for, where it says so."""
    member_path: str
    source_row: int
    self_account: str | None
    self_card: str | None
    reason: str
    answered_from: str | None
    answered_to: str | None


class DirectionAmounts(ContractModel):
    """A currency's counted money by the side of the row's own account; a side the file cannot tell is null."""
    income: Amount | None = Field(alias="in")
    out: Amount | None
    # Counted rows with no side of their own (payer and payee stated, own account not): in, out and this make the total.
    undirected: Amount | None = Field(default=None, exclude_if=lambda amount: amount is None)


class TableSummary(ContractModel):
    unsupported_attachments: int = 0
    non_business_attachments: int = 0
    profile: str
    record_total: int
    accepted: int
    cancelled: int = 0
    excluded_flows: int = 0
    effective_added: int | None = None
    unresolved: int
    non_monetary: int
    non_transaction: int
    auxiliary: int
    reason_counts: dict[str, int]
    currency_totals: dict[str, Amount]
    currency_direction_totals: dict[str, DirectionAmounts] = Field(default_factory=dict, exclude_if=lambda totals: not totals)
    members: list[FeedbackMember]
    unresolved_examples: list[FeedbackExample] = Field(default_factory=list)
    documents: list[dict[str, Any]] = Field(default_factory=list)
    mapping_evidence: list[dict[str, str]] = Field(default_factory=list)
    column_regions: list[ImportSourceColumnRegion] = Field(default_factory=list, exclude_if=lambda regions: not regions)
    # Display only: {member_path: the name as written} for archive members whose
    # raw name zip decodes as cp437 (a GBK or UTF-8 name without the UTF-8 flag).
    # member_path stays the identity every other field and request uses.
    member_names: dict[str, str] = Field(default_factory=dict, exclude_if=lambda names: not names)
    question_counts: dict[str, int] = Field(default_factory=dict, exclude_if=lambda counts: not counts,
                                            description="Counted rows with a question attached, by question.")
    member_failures: list[ImportMemberFailure] = Field(default_factory=list, exclude_if=lambda failures: not failures)
    unread_regions: list[ImportUnreadRegion] = Field(default_factory=list, exclude_if=lambda regions: not regions)
    member_repeats: list[ImportMemberRepeat] = Field(default_factory=list, exclude_if=lambda repeats: not repeats)
    # Files not read as transactions but kept as documents (PDFs, letters, other attachments).
    documents_kept: int = Field(default=0, exclude_if=lambda count: not count)
    export_limit_suspects: list[ExportLimitSuspect] = Field(default_factory=list, exclude_if=lambda found: not found)
    query_limits: list[QueryLimit] = Field(default_factory=list, exclude_if=lambda found: not found)


ReadyEvidenceRevision = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
PhysicalPosition = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]
ReadyMember = Annotated[str, Field(min_length=1, max_length=4096)]
LedgerColumnRole = Literal["self_account", "self_card", "self_name", "counter_account", "counter_card",
                           "counter_name", "payer_account", "payer_name", "payee_account", "payee_name"]


class ImportReadyScope(ContractModel):
    member_path: ReadyMember
    sheet: str
    header_row: PhysicalPosition
    header_rows: list[PhysicalPosition]
    sample_rows: list[PhysicalPosition]


class ImportReadyAccess(ContractModel):
    revision: ReadyEvidenceRevision
    all_regions_sampled: bool
    scopes: list[ImportReadyScope]


class ImportReadyReadRequest(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    header_row: PhysicalPosition
    source_rows: list[PhysicalPosition] = Field(default_factory=list, max_length=4)
    columns: list[PhysicalPosition] = Field(default_factory=list, max_length=16)


class OpeningReplyAction(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    source_row: PhysicalPosition
    observe: bool = False
    proposal: Literal["REPORTED_DESIGNATION", "NO_AFFIRMATIVE_NAME", "QUERY_ONLY", "DEFER"] | None = None


class ReportedResidenceAction(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    source_row: PhysicalPosition
    observe: bool = False
    proposal: Literal["REPORTED_CUSTOMER", "OTHER_PERSON", "DEFER"] | None = None


class SubaccountColumnAction(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    source_row: PhysicalPosition
    proposal: str | None = Field(default=None, pattern=r"^(?:C[1-9][0-9]?|DEFER)$")
    observe: bool = False
    prepare: bool = False


class ImportRecordedClockRequest(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    source_row: PhysicalPosition


class ImportReadyColumn(ContractModel):
    member_path: ReadyMember
    header_row: PhysicalPosition
    column: PhysicalPosition


class ImportReadyProposalBase(ContractModel):
    revision: ReadyEvidenceRevision
    field: LedgerColumnRole


class ImportReadyCandidate(ImportReadyProposalBase):
    action: Literal["CANDIDATE"]
    candidate_columns: list[ImportReadyColumn] = Field(min_length=1, max_length=18)


class ImportReadyDefer(ImportReadyProposalBase):
    action: Literal["DEFER"]
    candidate_columns: list[ImportReadyColumn] = Field(default_factory=list, max_length=18)


ImportReadyProposalRequest = Annotated[ImportReadyCandidate | ImportReadyDefer, Field(discriminator="action")]


class ImportReadyVerifyRequest(ContractModel):
    revision: ReadyEvidenceRevision
    field: LedgerColumnRole
    claims: list[ImportReadyColumn] = Field(min_length=1, max_length=18)


class ImportLayoutMember(ContractModel):
    member_path: ReadyMember
    sheet: str
    source_rows: PhysicalPosition
    header_rows: list[PhysicalPosition]


class ImportLayoutAccess(ContractModel):
    revision: ReadyEvidenceRevision
    members: list[ImportLayoutMember]


class ImportLayoutReadRequest(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    row_start: PhysicalPosition = 1
    column_start: PhysicalPosition = 1


class ImportColumnEvidenceRequest(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    header_row: PhysicalPosition | None = None
    column_start: PhysicalPosition = 1
    compare_columns: list[PhysicalPosition] = Field(default_factory=list, max_length=16)


class ImportReferenceTrialRequest(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    header_row: PhysicalPosition


class ImportLayoutRegion(ContractModel):
    member_path: ReadyMember
    header_row: PhysicalPosition
    last_row: PhysicalPosition
    mode: Literal["A", "B"]
    mapping: dict[str, PhysicalPosition] = Field(min_length=1, max_length=32)


class ImportLayoutTrialRequest(ContractModel):
    revision: ReadyEvidenceRevision
    regions: list[ImportLayoutRegion] = Field(min_length=1, max_length=8)


class ImportLayoutApplyRequest(ImportLayoutTrialRequest):
    confirmed: Literal[True]


AssistRef = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")]
AssistDigest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
AssistFlowId = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]


class AssistReply(ContractModel):
    packet_sha256: AssistDigest
    choice: AssistRef
    refs: list[AssistRef] = Field(default_factory=list, max_length=6)
    gap: AssistRef | None = None


class ImportAssistanceRequest(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    header_row: PhysicalPosition
    field: LedgerColumnRole
    column_start: PhysicalPosition = 1
    support_member_path: ReadyMember | None = None
    prepare_layout: bool = False
    reply: AssistReply | None = None


class ImportPostingRoleTrialRequest(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    header_row: PhysicalPosition
    field: Literal["own_direction_amount"]
    decision_mode: Literal["single_qwen"] | None = None
    source_row: PhysicalPosition | None = None


class ImportBalanceRoleClaim(ContractModel):
    column: PhysicalPosition
    source_row: PhysicalPosition
    role: Literal["own_reported_balance", "available_balance", "peer_balance"]


class ImportBalanceRoleTrialRequest(ContractModel):
    revision: ReadyEvidenceRevision
    member_path: ReadyMember
    header_row: PhysicalPosition
    field: Literal["balance"]
    candidate: ImportBalanceRoleClaim | None = None


class ImportBalanceBinding(ContractModel):
    member_path: ReadyMember
    header_row: PhysicalPosition
    column: PhysicalPosition
    source_rows: list[PhysicalPosition]
    unit_factor: str
    interpretation: Literal["own_reported_balance"]


class ImportSourceBalanceRole(ContractModel):
    member_path: ReadyMember
    header_row: PhysicalPosition
    column: PhysicalPosition
    heading: str
    source_rows: list[PhysicalPosition]
    role: Literal["own_reported_balance", "available_balance"]
    account_column: PhysicalPosition | None = None
    card_column: PhysicalPosition | None = Field(default=None, exclude_if=lambda column: column is None)
    subaccount_column: PhysicalPosition | None = None
    unit_factor: str
    book_balance_timing: Literal["unproved"]
    financial_admission: Literal[False]


ImportModelTrialRequest = Annotated[
    ImportAssistanceRequest | ImportPostingRoleTrialRequest | ImportBalanceRoleTrialRequest, Field(discriminator="field")
]


class TrialTraceLookupRequest(ContractModel):
    kind: Literal["card", "name"]
    value: Annotated[str, Field(min_length=1, max_length=128)]
    start: Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
    end: Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]


class TrialTraceBinding(ContractModel):
    lookup: TrialTraceLookupRequest
    scope_id: AssistDigest


class TrialTraceLookupSource(ContractModel):
    source_id: str
    member_path: ReadyMember
    source_row: PhysicalPosition
    sha256: AssistDigest
    member_sha256: AssistDigest
    valid_from: str
    valid_until: str


class TrialTraceLookupRow(ContractModel):
    id: AssistFlowId
    clock: str
    amount: Amount
    currency: str
    direction: Literal["in", "out"]


class TrialTraceChoice(ContractModel):
    scope_id: AssistDigest
    account: str
    name: str
    issuer: str
    ledger_id: str | None
    covers_period: bool
    proofs: list[TrialTraceLookupSource]
    rows: list[TrialTraceLookupRow]
    more_rows: bool


class TrialTraceObservationExample(ContractModel):
    source_row: PhysicalPosition
    card_suffix: str | None
    flow_id: Identifier | None
    account: str | None = Field(default=None, exclude_if=lambda value: value is None)
    clock: str | None = Field(default=None, exclude_if=lambda value: value is None)
    direction: Literal["in", "out"] | None = Field(default=None, exclude_if=lambda value: value is None)
    card_equals_account: bool | None = Field(default=None, exclude_if=lambda value: value is None)


class TrialTraceSourceObservation(ContractModel):
    source_id: str
    member_path: ReadyMember
    header_row: PhysicalPosition
    role: Literal["own_card", "query_name", "account_snapshot", "matching_card_account", "matching_registered_account"]
    match_column: PhysicalPosition
    card_column: PhysicalPosition
    matching_rows: int
    distinct_cards: int
    rows_without_full_card: int
    examples: list[TrialTraceObservationExample]
    account_column: PhysicalPosition | None = Field(default=None, exclude_if=lambda value: value is None)
    distinct_accounts: int | None = Field(default=None, exclude_if=lambda value: value is None)
    registration_columns: dict[str, PhysicalPosition] | None = Field(default=None, exclude_if=lambda value: value is None)


class TrialTraceSourceObservations(ContractModel):
    checked_sources: int
    complete: bool
    matches: list[TrialTraceSourceObservation]


class TrialTraceLookupResult(ContractModel):
    case_id: Identifier
    revision: str
    status: Literal["found", "multiple_ledgers", "scope_limited", "evidence_missing", "period_unproved", "book_unavailable", "partial_card"]
    coverage_complete: bool
    choices: list[TrialTraceChoice]
    source_observations: TrialTraceSourceObservations | None = Field(default=None, exclude_if=lambda value: value is None)


class ReviewAssistanceRequest(ContractModel):
    kind: Literal["pair", "trace_source", "trace_target"]
    review_token: ReadyEvidenceRevision
    anchor_id: AssistFlowId | None = None
    canvas_id: AssistFlowId | Literal["0"] | None = None
    group_flow_id: AssistFlowId | None = None
    group_flow_ids: list[AssistFlowId] = Field(default_factory=list, max_length=50)
    source_flow_ids: list[AssistFlowId] = Field(default_factory=list, max_length=50)
    target_flow_ids: list[AssistFlowId] = Field(default_factory=list, max_length=50)
    ledger_binding: TrialTraceBinding | None = None
    reply: AssistReply | None = None
    explain: bool = False


class ImportRuleNote(ContractModel):
    member_path: ReadyMember
    source_row: PhysicalPosition


class ImportRuleRegion(ContractModel):
    member_path: ReadyMember
    header_row: PhysicalPosition
    last_row: PhysicalPosition
    column: PhysicalPosition
    basis: Literal["scoped_own_account_alias", "source_role_statement"]
    note: ImportRuleNote | None = None
    definition: ImportRuleNote | None = Field(default=None, exclude_if=lambda definition: definition is None)


class ImportRuleLayoutEvidence(ContractModel):
    source_sha256: AssistDigest
    regions: list[ImportRuleRegion]


class ImportLayoutDecision(ImportRuleLayoutEvidence):
    origin: Literal["rule", "model_assisted"]
    packet_sha256: AssistDigest | None = None


class ImportLayoutReviewIssue(ContractModel):
    reason: Literal["use_code_wrong_scope", "use_code_missing_definition", "use_code_conflicting_definitions"]
    code: str
    member_path: ReadyMember
    header_row: PhysicalPosition
    last_row: PhysicalPosition
    notes: list[ImportRuleNote]


ReferencePolicyBasis = Literal["uniform35_source_header", "model_verified_source_columns", "rule_verified_source_columns"]


class ImportBatch(ContractModel):
    """One batch of whole members of an upload that exceeded a package limit."""
    index: int
    count: int | None = None
    original_filename: str
    original_sha256: str


class ImportPreview(ContractModel):
    source_balance_binding: ImportBalanceBinding | None = Field(default=None, exclude_if=lambda binding: binding is None)
    resolution: ResolutionSummary | None = None
    case_id: Identifier
    import_id: str
    filename: str
    mode: Literal["A", "B"]
    columns: list[str]
    mapping: dict[str, str]
    stats: PreviewStats
    preview: list[PreviewFlow]
    self_accounts_in_file: list[AccountCandidate]
    feedback: FeedbackSummary | None = None
    table_summary: TableSummary | None = None
    automatic: bool = False
    layout_model_assisted: bool = False
    # Cells of this preview sent to the background 2+1 (asked, or offered from
    # the user's earlier confirmation); left out when 0, as when the models
    # cannot answer now.
    column_questions: int = Field(default=0, ge=0, exclude_if=lambda count: not count)
    # No ready runtime: show pending positions without holding automatic imports.
    column_review_positions: int = Field(default=0, ge=0, exclude_if=lambda count: not count)
    reference_policy_available: bool = False
    reference_policy: Literal["transaction-reference-v1"] | None = None
    reference_policy_basis: ReferencePolicyBasis | None = None
    ready_evidence: ImportReadyAccess | None = None
    layout_review: ImportLayoutAccess | None = None
    layout_applied: bool = False
    layout_model_trial: bool = False
    layout_model_trial_conflict: bool = False
    layout_rule_evidence: ImportRuleLayoutEvidence | None = None
    layout_review_issue: ImportLayoutReviewIssue | None = Field(default=None, exclude_if=lambda issue: issue is None)
    batch: ImportBatch | None = Field(default=None, exclude_if=lambda batch: batch is None)
    # The remaining batches of the same upload, each already a ready import.
    next_batches: list["ImportPreview"] = Field(default_factory=list, exclude_if=lambda batches: not batches)


class IntakeMaterial(ContractModel):
    member_path: str
    member_sha256: str
    size_bytes: int
    sheet: str | None = None
    header_row: int | None = None
    last_row: int | None = None
    page: int | None = None
    source_row: int | None = None
    role: str
    status: str
    reason: str | None = None
    next_action: str
    row_count: int
    accepted: int
    auxiliary: int
    unresolved: int
    original_url: str | None = None
    records_url: str | None = None


class ImportSourceMoneyRole(ContractModel):
    role: Literal["amount", "currency", "balance", "converted_cny", "converted_usd", "converted_unspecified",
                  "transfer_in_amount", "transfer_out_amount", "other_amount", "other_currency"]
    state: Literal["located", "absent", "unproved"]
    column: PhysicalPosition | None = Field(default=None, exclude_if=lambda column: column is None)
    unit_status: Literal["not_applicable", "not_declared", "declared", "unproved"]
    declared_unit: Literal["YUAN", "CENT", "JIAO", "THOUSAND", "TEN_THOUSAND"] | None = Field(
        default=None, exclude_if=lambda unit: unit is None)
    unit_columns: list[PhysicalPosition] = Field(default_factory=list, exclude_if=lambda columns: not columns)
    value_rows: list[PhysicalPosition] = Field(default_factory=list)
    blank_rows: list[PhysicalPosition] = Field(default_factory=list)
    missing_rows: list[PhysicalPosition] = Field(default_factory=list)


class ImportSourceFieldNote(ContractModel):
    member_path: ReadyMember
    header_row: PhysicalPosition
    columns: list[PhysicalPosition]
    rows: list[PhysicalPosition] = Field(default_factory=list)
    text: str
    balance_role: ImportSourceBalanceRole | None = Field(default=None, exclude_if=lambda role: role is None)
    money_role: ImportSourceMoneyRole | None = Field(default=None, exclude_if=lambda role: role is None)


class IntakeReceipt(ContractModel):
    version: str
    case_id: Identifier
    source_id: str
    sha256: AssistDigest
    stage: str
    source_available: bool
    items: list[IntakeMaterial]
    layout_review: ImportLayoutAccess | None = Field(default=None, exclude_if=lambda value: value is None)
    source_field_notes: list[ImportSourceFieldNote] = Field(default_factory=list, exclude_if=lambda notes: not notes)


class ImportSourceColumnEdit(ContractModel):
    member_path: ReadyMember
    header_row: PhysicalPosition
    column: Annotated[int, Field(strict=True, ge=1, le=256)]
    fields: list[Literal["reported_transaction_place", "summary", "channel"]] = Field(max_length=1)
    primary: Literal["reported_transaction_place", "summary", "channel"] | None = None


class ColumnDecisionChoice(ContractModel):
    """Use one staged 2+1 column choice of this preview (`receipt_id` is its
    position). An unproved choice needs the user's confirmation in its mapping
    cell and is then the user's own choice. Only a currently eligible proof can
    enter without confirmation. A qualified summary requires a separate
    repreview with explicit `confirmed_by_user=false`. Use `rejected_by_user`
    to withdraw an eligible agreement before commit."""
    receipt_id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_.:/-]{0,199}$")]
    confirmed_by_user: bool = Field(default=False, strict=True)
    rejected_by_user: bool = Field(default=False, strict=True)


class DirectionValues(ContractModel):
    """What the user says the values of one direction column mean: only values the preview lists as open
    (`documents[].direction_values`)."""
    member_path: ReadyMember
    header_row: PhysicalPosition
    column: PhysicalPosition
    values: dict[Annotated[str, Field(min_length=1, max_length=32)], Literal["in", "out"]] = Field(min_length=1, max_length=24)


class PartyColumn(ContractModel):
    """What the user says a column no rule reads holds: the other party's account, its name, both by cell, or nobody.
    Only a column the preview lists as open (`documents[].party_columns`)."""
    member_path: ReadyMember
    header_row: PhysicalPosition
    column: PhysicalPosition
    use: Literal["account", "name", "both", "none"]


class MemberMapping(ContractModel):
    """The columns the user chose for one file of an archive, as the whole mapping of that file alone; a null
    mapping returns it to the automatic reading. Files not named keep what was chosen for them before."""
    member_path: ReadyMember
    mode: Literal["A", "B"]
    mapping: dict[str, str] | None


class RowDirection(ContractModel):
    """One original row whose direction its source leaves open, and what the user says; null takes the answer back."""
    member_path: ReadyMember
    source_row: PhysicalPosition
    direction: Literal["in", "out"] | None


class RowStatusChoice(ContractModel):
    """Whether a row counts, as the user says; ``value`` null where the row asks. ``against``: what the original, as it is
    read now, says otherwise. ``reason``: why the row asks."""
    value: Literal["counted", "not_counted"] | None
    candidates: list[Literal["counted", "not_counted"]]
    against: str | None = Field(default=None, exclude_if=lambda value: value is None)
    reason: str | None = Field(default=None, exclude_if=lambda value: value is None)


class RowParty(ContractModel):
    account: str
    name: str


class RowCell(ContractModel):
    heading: str
    raw: str


class RowDirectionItem(ContractModel):
    source_id: str
    record_no: int
    member_path: str
    source_row: int
    filename: str
    trade_time: str | None
    amount: Amount | None
    currency: str
    summary: str
    note: str
    direction: Literal["in", "out"] | None
    # Who the original names on the other side, and its cells the question rests on.
    party: RowParty
    cells: list[RowCell]
    # Where the original leaves open whether the row counts, and not its direction.
    row_status: RowStatusChoice | None = Field(default=None, exclude_if=lambda value: value is None)
    # How a row counts while it is asked about, and how many more rows of its table go by the answer.
    counted_as: Literal["in", "out"] | None = Field(default=None, exclude_if=lambda value: value is None)
    covers: int = Field(default=0, exclude_if=lambda value: not value)


class RowDirectionPage(ContractModel):
    """The rows whose direction their original leaves open, or whether they count, the ones given a direction among them."""
    case_id: Identifier
    page: int
    page_size: int
    total: int
    items: list[RowDirectionItem]


class RowDirectionsRequest(ContractModel):
    rows: list[RowDirection] = Field(min_length=1, max_length=256)


class CurrencyQuestion(ContractModel):
    """The rows of one account that a file lists without a currency; ``proven``: the currency others of its rows are proven in."""
    source_id: str
    member_path: str
    source_row: int
    filename: str
    account: str
    rows: int
    proven: str
    value: str | None


class CurrencyQuestionList(ContractModel):
    case_id: Identifier
    currencies: list[str]
    items: list[CurrencyQuestion]


class DatedRow(ContractModel):
    """A row that prints one of the days of a payment."""
    day: str
    filename: str
    source_id: str
    member_path: str
    source_row: int
    answerable: bool


class DateQuestion(ContractModel):
    """A payment two prints of its account date a day apart: the row an answer names, the day it counts on and the one given."""
    source_id: str
    member_path: str
    source_row: int
    account: str
    amount: Amount | None
    currency: str
    clock: str
    counted_as: str
    value: str | None
    days: list[DatedRow]


class DateQuestionList(ContractModel):
    case_id: Identifier
    items: list[DateQuestion]


class TableQuestionRow(ContractModel):
    source_row: int
    trade_time: str | None
    amount: Amount | None
    # The amount cell as the original writes it, of a row that does not count yet.
    printed: str | None = Field(default=None, exclude_if=lambda value: value is None)
    currency: str


class TableQuestion(ContractModel):
    """What an original asks of a table, or the user said of it: the row an answer names, why it is asked, and the first of
    the ``count`` rows it is about, as they count now."""
    source_id: str
    filename: str
    member_path: str
    sheet: str
    source_row: int
    field: Literal["unit", "orientation", "written_currency", "booked_currency", "party", "party_number"]
    reason: str
    cells: list[RowCell]
    candidates: list[str]
    value: str | None
    answerable: bool
    count: int
    rows: list[TableQuestionRow]


class TableQuestionList(ContractModel):
    case_id: Identifier
    items: list[TableQuestion]


class ImportAnswer(ContractModel):
    """What the user says of a table at the original row that asks for it; null takes it back."""
    member_path: ReadyMember
    source_row: PhysicalPosition
    field: Annotated[str, Field(min_length=1, max_length=32)]
    value: Annotated[str, Field(min_length=1, max_length=64)] | None


class ImportAnswersRequest(ContractModel):
    answers: list[ImportAnswer] = Field(min_length=1, max_length=256)
    # The one direction given holds for this many own accounts of the table that ask the same.
    accounts: Annotated[int, Field(ge=2)] | None = None


class RepreviewRequest(ContractModel):
    mode: Literal["A", "B"]
    mapping: dict[str, str]
    # Explicit caller choice for an uncataloged table layout: keep the source
    # transaction id and the voucher as separate facts instead of rejecting
    # every row whose voucher differs. Never inferred from cell values.
    reference_policy: Literal["transaction-reference-v1"] | None = None
    ready_revision: ReadyEvidenceRevision | None = None
    column_edits: list[ImportSourceColumnEdit] | None = Field(default=None, max_length=256)
    # Repreview only: a commit uses what the preview froze. One batch, one
    # preview revision: any choice that does not hold refuses the whole batch.
    column_decisions: list[ColumnDecisionChoice] | None = Field(default=None, min_length=1, max_length=64)
    # Repreview only: every value the user has given a direction, so that leaving one out withdraws it.
    direction_values: list[DirectionValues] | None = Field(default=None, max_length=64)
    # Repreview only: every open column the user has explained, so that leaving one out withdraws it.
    party_columns: list[PartyColumn] | None = Field(default=None, max_length=64)
    # Repreview only: the columns chosen for single files of an archive.
    member_mappings: list[MemberMapping] | None = Field(default=None, min_length=1, max_length=64)


class CommitRequest(RepreviewRequest):
    material_group_id: str | None = Field(default=None,pattern=r'^[0-9a-f]{32}$')
    self_accounts: list[str] = Field(default_factory=list)
    mark_accounts: list[str] | None = None

    @field_validator("self_accounts", "mark_accounts")
    @classmethod
    def account_values(cls, values):
        if values is not None and any(not value.strip() or any(c in value for c in ",，;；\t\r\n ") for value in values):
            raise ValueError("账号不得为空或包含分隔符")
        return values


class CommitStarted(ContractModel):
    case_id: Identifier
    import_id: str
    started: bool


class ImportSourceCorrection(ContractModel):
    """A former import's link moved, by this import, to the flow its row now has."""
    source_id: str
    record_no: int
    member_path: str
    source_row: int
    from_flow_id: Identifier
    to_flow_id: Identifier


class TraceSkipped(ContractModel):
    """A batch whose steps between main accounts exceed the limit is owed: the refresh draws it in chunks."""
    steps: int
    limit: int


class TraceWithdrawn(ContractModel):
    """Automatically drawn steps this batch took off the canvas: their destinations are no longer proven."""
    steps: int


class ImportAgain(ContractModel):
    """Files judged beside a withdrawn one that could not be judged again: they count as before until imported again."""
    filenames: list[str]


ImportColumnField = Literal["direction", "self_account", "self_name", "counter_account", "counter_name",
                            "trade_time", "time_part", "amount", "income_amt", "expense_amt",
                            "currency", "balance", "trade_no", "summary", "channel"]


class ImportModelMapping(ContractModel):
    field: ImportColumnField
    member_path: str
    header_row: int
    column: int
    # rule_verified: the import's balance-chain rule or its whole-column check proved the column (decided_by "rule").
    basis: Literal["model_verified", "model_agreed", "rule_verified", "manual_override"]
    model_suggested: bool
    decided_by: Literal["two_plus_one", "user_memory", "rule"]
    proof_kind: str


class ImportColumnReading(ContractModel):
    """A money unit or a day/month order this import read a column by, or the heading row it read a table by
    (no column, no value), where the original leaves it open."""
    reading: Literal["unit", "day_order", "header_row"]
    member_path: str
    header_row: int
    column: int | None
    value: str | None
    decided_by: Literal["rule"]
    proof_kind: str
    proof_version: str
    receipt_id: str
    basis: str | None = Field(default=None, exclude_if=lambda value: value is None)


class ImportResult(ContractModel):
    resolution: ResolutionSummary | None = None
    total: int
    ok: int
    skipped: int
    rows_dup: int
    batch_id: Identifier
    bad_examples: list[BadExample]
    self_accounts: list[AccountIdentity]
    self_accounts_count: int
    main_matched: list[str]
    accounts_in_batch: int
    main_detected: list[DetectedMainAccount]
    source_id: str | None = None
    feedback: FeedbackSummary | None = None
    table_summary: TableSummary | None = None
    layout_decision: ImportLayoutDecision | None = Field(default=None, exclude_if=lambda decision: decision is None)
    rows_corrected: int = Field(default=0, exclude_if=lambda count: not count)
    source_corrections: list[ImportSourceCorrection] = Field(default_factory=list, exclude_if=lambda items: not items)
    trace_skipped: TraceSkipped | None = Field(default=None, exclude_if=lambda value: value is None)
    trace_withdrawn: TraceWithdrawn | None = Field(default=None, exclude_if=lambda value: value is None)
    # One batch of an upload that exceeded a package limit: atomic on its own.
    batch: ImportBatch | None = Field(default=None, exclude_if=lambda batch: batch is None)
    # How the file, or each member, was read, as a versioned label (biff-v1, html-v2, text-v1, ...).
    reading: str | None = Field(default=None, exclude_if=lambda reading: reading is None)
    member_readings: dict[str, str] = Field(default_factory=dict, exclude_if=lambda readings: not readings)
    readings: dict[str, str] = Field(default_factory=dict, exclude_if=lambda readings: not readings,
                                     description="Session-level readings this source was read by, name to version.")
    # Column uses frozen from 2+1 into this import (codes only).
    model_mapping: list[ImportModelMapping] = Field(default_factory=list, exclude_if=lambda items: not items)
    # Units and day orders frozen into this import, and what decided them (codes only).
    column_readings: list[ImportColumnReading] = Field(default_factory=list, exclude_if=lambda items: not items)


class ImportMemberResult(ContractModel):
    member_path: str
    dispositions: dict[str, int]


class ImportJob(ContractModel):
    case_id: Identifier
    import_id: str
    # "previewing": a first preview still reading; done counts rows read, total is 0.
    stage: Literal["previewing", "parsing", "importing", "done", "error"]
    done: int
    total: int
    message: str
    # "previewing" only: an estimate (0-99) of the upload interpreted, by bytes; absent before a size is known.
    percent: int | None = Field(default=None, exclude_if=lambda percent: percent is None)
    result: ImportResult | None
    error: str | None
    error_code: str | None = None
    recoverable: bool = False
    source_available: bool = False
    resumed_after_restart: bool = False
    resumed_notice: str | None = None
    withdrawn: bool = False
    member_results: list[ImportMemberResult] = Field(default_factory=list)


class ImportSavedRequest(CommitRequest):
    reference_policy_basis: ReferencePolicyBasis | None = None


class ImportSession(ContractModel):
    case_id: Identifier
    import_id: str
    surface: Literal["v1", "legacy"]
    filename: str
    mode: Literal["A", "B"]
    mapping: dict[str, str]
    stage: Literal["ready", "parsing", "importing", "done", "error"]
    source_state: Literal["retained", "cleaned"]
    created_at: str
    expires_at: str | None
    error_code: str | None
    attempt: int
    source_available: bool
    recoverable: bool
    resumed_after_restart: bool = False
    resumed_notice: str | None = None
    upgrade_reread: bool = False
    upgrade_reverted: bool = False
    request: ImportSavedRequest | None
    result: ImportResult | None
    # A pending preview will replace this source on commit, including after reopening.
    replaces_source_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    # This import is done, but was withdrawn or replaced since: none of its rows counts any more.
    withdrawn: bool = Field(default=False, exclude_if=lambda value: not value)


class RereadFact(ContractModel):
    amount: Amount
    currency: str | None
    payer_account: str | None
    payee_account: str | None
    trade_time: str | None
    balance: Amount | None


class RereadRow(ContractModel):
    """One original row the re-read changed, named by its original (file, member, digest prefix, row)."""
    filename: str
    member_path: str
    original: str
    source_row: int
    change: Literal["added", "removed", "changed", "display", "other"]
    before: RereadFact | None
    after: RereadFact | None


class RereadCurrency(ContractModel):
    currency: str
    added: int
    removed: int
    changed: int
    added_amount: Amount
    removed_amount: Amount


class RereadSkippedSource(ContractModel):
    source_id: str
    filename: str
    reason: str
    rows: int | None = None


class RereadSummary(ContractModel):
    """``added``, ``removed``, ``changed`` and ``total`` count distinct flows, as the currency
    lines do; ``display`` and ``other`` count original rows; ``sources`` counts originals."""
    added: int
    removed: int
    changed: int
    display: int = 0
    other: int
    sources: int = 0
    total: int
    verdicts_to_confirm: int
    by_currency: list[RereadCurrency]
    rows: list[RereadRow]
    skipped_sources: list[RereadSkippedSource]
    generation: int
    completed_at_utc: str
    restored: bool = False


class RereadRevertRequest(ContractModel):
    """The particular P5 write the user reviewed, including any appended re-read."""
    expected_revision: str = Field(pattern=r"^[0-9a-f]{32}$")


class RereadApplyRequest(ContractModel):
    """``force_large``: re-read a case too large for one package member now; its package
    cannot be exported until case packages split large tables."""
    force_large: bool = False


class RereadProgress(ContractModel):
    done: int
    total: int


class RereadStatus(ContractModel):
    """Re-reading retained originals after an interpretation upgrade (P5)."""
    case_id: Identifier
    generation: int
    state: Literal["none", "pending", "running", "current", "reverted", "failed", "waiting", "review", "deferred"]
    progress: RereadProgress | None
    summary: RereadSummary | None
    message: str | None
    revert_available: bool
    revert_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    revert_blocked: str | None
    needs_review: list[RereadSkippedSource]
    queued: bool | None = None
    large: bool = False
    rereadable: int | None = None
    restoring: bool = False


class ImportSessionList(ContractModel):
    case_id: Identifier
    items: list[ImportSession]


class ImportSourceMetadata(ContractModel):
    case_id: Identifier
    source_id: str
    filename: str
    sha256: str
    size_bytes: int
    registered_at: str
    material_name: str | None
    source_available: bool
    active_batch_id: Identifier | None
    withdrawn: bool


class MirrorDecisionRequest(ContractModel):
    """A user's decision on one pending same-pair group (ticket P0-2).

    ``scope`` "group" answers the whole group (``member_ids`` lists every
    member). "pair" names one payer and one payee record of the group
    (``member_ids`` lists exactly those two), any adjacent pair, also in a
    group too large to answer as a whole. A whole-group answer to an
    oversized group (more than 64 members), and a whole-group "same" whose
    suggested pairs do not pair every member, are refused with 409
    ``mirror_pair_scope_required``. "Same" for records of unlike amounts is
    refused with ``mirror_unequal_amounts``. Other refusals name their reason:
    ``analysis_revision_stale``, ``mirror_group_changed``, and for a pair
    ``mirror_pair_sides``, ``mirror_pair_not_adjacent`` or
    ``mirror_pair_already_judged``. ``verdict`` "open" takes the standing
    answer back; without one it is refused with ``mirror_pair_not_judged``."""
    group_key: str = Field(pattern=r"^[0-9a-f]{32}$")
    # A hard bound only: whether a group can be answered as a whole (at most
    # 64 members) is checked against the stored group, after validation.
    member_ids: list[Identifier] = Field(min_length=2, max_length=4096)
    verdict: Literal["same", "separate", "open"]
    analysis_revision: str = Field(pattern=r"^[0-9a-f]{32}$")
    scope: Literal["group", "pair"] = "group"


class MirrorPairRecord(ContractModel):
    """One original record of a candidate pair. Its own ledger's serial,
    balance (a decimal string) and original file, sheet and physical row tell
    it from its neighbours; each is null when the record has none."""
    id: Identifier
    trade_time: str | None
    amount: str
    currency: str
    summary: str
    trade_no: str | None
    balance: str | None
    source_file: str | None
    source_sheet: str | None
    source_row: int | None


class MirrorPairCandidate(ContractModel):
    payer: MirrorPairRecord
    payee: MirrorPairRecord
    suggested: bool
    gap_seconds: int | None
    reference_conflict: bool
    order_conflict: bool
    judged: Literal["separate"] | None


class MirrorPairPage(ContractModel):
    """One page of a pending group's candidate pairs (open PR review 7)."""
    group_key: str
    analysis_revision: str
    anchor: Identifier | None
    total: int
    offset: int
    limit: int
    items: list[MirrorPairCandidate]


class MirrorDecisionResult(ContractModel):
    decision_id: str
    group_key: str
    verdict: Literal["same", "separate", "open"]
    analysis_revision: str


class MirrorCouplePair(ContractModel):
    """One question of a couple's card: its group, its payment and its receipt."""
    group_key: str = Field(pattern=r"^[0-9a-f]{32}$")
    payer_id: Identifier
    payee_id: Identifier


class MirrorCoupleDecisionRequest(ContractModel):
    """The user's one answer to several like questions between two books.

    ``group_key`` is the question whose card was shown, ``pairs`` those of its
    questions the answer is about. Each is stored as an answer of its own, all
    or none: ``analysis_revision_stale`` or ``mirror_group_changed`` (409)
    where anything has changed or a pair is not on that card. An answer is
    taken back pair by pair (``MirrorDecisionRequest``, "open")."""
    group_key: str = Field(pattern=r"^[0-9a-f]{32}$")
    pairs: list[MirrorCouplePair] = Field(min_length=1, max_length=2000)
    verdict: Literal["same", "separate"]
    analysis_revision: str = Field(pattern=r"^[0-9a-f]{32}$")


class MirrorCoupleDecisionResult(ContractModel):
    decisions: int
    verdict: Literal["same", "separate"]
    analysis_revision: str


class MirrorPossibleBook(ContractModel):
    account: str
    holder: str


class MirrorPossiblePair(ContractModel):
    payer_account: str
    payer: MirrorPairRecord
    payee_account: str
    payee: MirrorPairRecord


class MirrorPossibleCouple(ContractModel):
    """Two books and the pairs listed between them, ``total`` in all."""
    books: list[MirrorPossibleBook]
    total: int
    pairs: list[MirrorPossiblePair]


class MirrorPossibleList(ContractModel):
    """The pairs of a case that may be one transfer and about which nobody is asked: both rows count."""
    total: int
    couples: int
    items: list[MirrorPossibleCouple]
    analysis_revision: str


class MirrorPossiblePairChoice(ContractModel):
    payer_id: Identifier
    payee_id: Identifier


class MirrorPossibleDecisionRequest(ContractModel):
    """The user's answer about pairs of that list, each stored on its own, all or none."""
    pairs: list[MirrorPossiblePairChoice] = Field(min_length=1, max_length=200)
    verdict: Literal["same", "separate"]
    analysis_revision: str = Field(pattern=r"^[0-9a-f]{32}$")


class SameSideDecisionRequest(ContractModel):
    """A user's answer about two flows of one same-side pending group.

    Two flows of one ledger side with equal facts that no rule proves one
    payment or two: one issuer number listed on rows a row ordinal alone
    tells apart, or two spellings that may be one number (``PAY123`` beside
    ``PAY-1-23``). With ``scope`` "pair", ``member_ids`` names exactly those
    two flows: ``same`` counts them as one payment, ``separate`` closes the
    pair, ``open`` withdraws the earlier answer. With ``scope`` "group",
    ``member_ids`` names every member of the group as the client saw it:
    ``separate`` says no two of its payments are one, ``open`` withdraws the
    group's latest such answer. Refusals name their reason:
    ``analysis_revision_stale`` and ``same_side_group_changed`` (409),
    ``same_side_pair_invalid`` (422), ``same_side_pair_already_judged`` and
    ``same_side_conflict`` (409: a "same" joining flows whose numbers differ
    part by part or that the user told apart, a "separate" of flows other
    answers join; the message names those answers, to withdraw first)."""
    group_key: str = Field(pattern=r"^[0-9a-f]{32}$")
    member_ids: list[Identifier] = Field(min_length=2, max_length=100_000)
    verdict: Literal["same", "separate", "open"]
    analysis_revision: str = Field(pattern=r"^[0-9a-f]{32}$")
    scope: Literal["pair", "group"] = "pair"


class SameSideDecisionResult(ContractModel):
    decision_id: str
    group_key: str
    verdict: Literal["same", "separate", "open"]
    analysis_revision: str


class SameSideNumberCell(ContractModel):
    """An issued number or row ordinal as the original cell states it."""
    heading: str
    column: int
    value: str
    # "unnamed": a cell no heading names (review of 3beacb1, H-b), heading "无列名".
    kind: Literal["issued", "ordinal", "unnamed"]


class SameSideRecord(ContractModel):
    """One flow of a same-side pair: its facts and its first active original row."""
    id: Identifier
    trade_time: str | None
    amount: Amount
    currency: str
    summary: str
    trade_no: str | None
    balance: Amount | None
    source_file: str | None
    source_sheet: str | None
    source_row: int | None
    number_cells: list[SameSideNumberCell]


class SameSidePairCandidate(ContractModel):
    left: SameSideRecord
    right: SameSideRecord
    # same-side-pending-v8: numbers that may be one, or a row beside one
    # whose cells can no longer be read ("possible", ruling D3); a row's
    # related number naming the other's own number while the other facts
    # match only in part ("related", F47); the same numbers on rows of two files
    # that a source read through its originals does not prove one row
    # ("unproved", ruling 2026-12-04 item 1); numbers that differ, one of them
    # written on other payments too or a voucher's, and no balance ("shared").
    relation: Literal["possible", "related", "unproved", "shared"]
    # "excluded": one record is already judged the same payment as a record
    # whose number differs from the other's part by part.
    judged: Literal["same", "separate", "excluded"] | None
    # Whether this pair's own answer decides it: not a chain of other
    # answers, nor a group answer (withdrawn on the group).
    withdrawable: bool
    # Only when the two amounts differ (F47, item 3): the record whose amount
    # counts if the pair is judged one payment, kept by the smallest stable
    # content key ("other" when a standing fold keeps a third record), and
    # the exact difference of the two amounts (null across currencies).
    kept: Literal["left", "right", "other"] | None = None
    amount_difference: Amount | None = None
    # Where one table lists the same rows under two own numbers, one answer
    # (or taking it back) holds for this many rows of these two numbers. No
    # accounts: two files list them. The amounts of one side, by currency.
    covers_rows: int | None = None
    covers_accounts: list[str] | None = None
    covers_amounts: dict[str, Amount] | None = None


class SameSidePairPage(ContractModel):
    """One page of a same-side pending group's pairs."""
    group_key: str
    analysis_revision: str
    anchor: Identifier | None
    total: int
    offset: int
    limit: int
    items: list[SameSidePairCandidate]


class WithdrawnImport(ContractModel):
    case_id: Identifier
    source_id: str
    batch_id: Identifier
    trace_withdrawn: TraceWithdrawn | None = Field(default=None, exclude_if=lambda value: value is None)
    import_again: ImportAgain | None = Field(default=None, exclude_if=lambda value: value is None)


class CleanupRequest(ContractModel):
    dry_run: bool = True


class ImportIntakeFile(ContractModel):
    relative_name: str = Field(min_length=1, max_length=4096)
    size_bytes: int = Field(ge=0)
    modified_ms: int | None = Field(default=None, ge=0)


class ImportIntakeListed(ContractModel):
    position: int = Field(ge=0, le=1000000)
    name: str = Field(min_length=1, max_length=4096)
    directory: bool = False
    files: list[ImportIntakeFile] = Field(min_length=1, max_length=1000)


class ImportIntakeRequest(ContractModel):
    group_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    entries: list[ImportIntakeListed] = Field(min_length=1, max_length=1000)


class ImportIntakeBinding(ContractModel):
    import_ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(min_length=1, max_length=1000)
    automatic: bool = False


class ImportIntakeForget(ContractModel):
    entry_ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(min_length=1, max_length=1000)
    stopped: bool = False
    unreadable: bool = False


class ImportIntakeEntry(ContractModel):
    entry_id: str
    group_id: str
    position: int
    name: str
    directory: bool
    # missing: nothing was committed from it. working: its commit is still running. partial: some batches of
    # an archive were committed and the rest wait in the import records. settled: it answers in the import records.
    state: Literal["missing", "working", "partial", "settled"]
    import_ids: list[str]
    staged: bool = False
    interrupted: bool = False
    unreadable: bool = False
    files: list[ImportIntakeFile]


class ImportIntakeStored(ContractModel):
    case_id: Identifier
    entry_id: str
    ordinal: int
    stored: bool


class ImportIntakeList(ContractModel):
    case_id: Identifier
    items: list[ImportIntakeEntry]


class CleanupResult(ContractModel):
    dry_run: bool
    eligible: int
    deleted: int
    missing: int
    failed: int
    protected: int
    queued: int


class FlowSource(ContractModel):
    observation_flow_id: Identifier | None = None
    observation_amount: Amount | None = None
    observation_balance: Amount | None = None
    observation_currency: str | None = None
    observation_account: str | None = None
    source_id: str
    filename: str
    sha256: str
    size_bytes: int
    mode: Literal["A", "B"]
    mapping: dict[str, str]
    sheet: str
    row_kind: Literal["csv_record", "worksheet_row", "archive_record", "table_record", "unknown"]
    source_row: int
    parser_version: str
    disposition: Literal["imported", "duplicate"]
    origin: Literal["upload", "package"]
    imported_at: str
    source_available: bool
    member_path: str | None = None
    member_row: int | None = None
    record_details: dict[str, str] = Field(default_factory=dict)


class FlowSourceList(ContractModel):
    case_id: Identifier
    flow_id: Identifier
    items: list[FlowSource]
    # Why this record's masked, scientific-notation or differently spelled
    # number is read on the account it is (F15/F12), and what of its original
    # row the payment does not use (a clock that is not its time, another own
    # number), one sentence each.
    account_readings: list[str] = Field(default_factory=list)
    total: int
    page: int
    page_size: int


class ImportRecord(ContractModel):
    record_no: int
    member_path: str
    source_row: int
    record_key: str
    disposition: Literal["imported", "duplicate", "review", "unresolved", "non_monetary", "cancelled", "non_transaction", "auxiliary", "removed"]
    reason_code: str
    details: dict[str, str]
    flow_id: Identifier | None
    preview: PreviewFlow | None = None


class ImportRecordPage(ContractModel):
    case_id: Identifier
    source_id: str
    items: list[ImportRecord]
    total: int
    page: int
    page_size: int
    readings: dict[str, str] = Field(default_factory=dict, exclude_if=lambda readings: not readings,
                                     description="Session-level readings this source was read by, name to version.")


class ImportOriginalCell(ContractModel):
    column: int
    header: str
    value: str
    fields: list[str]
    kind: Literal['text', 'number', 'date', 'boolean', 'error', 'formula'] = 'text'
    present: bool | None = Field(default=None, exclude_if=lambda present: present is None)
    header_row: int | None = Field(default=None, exclude_if=lambda row: row is None)


class ImportReadyBinding(ContractModel):
    case_id: Identifier
    import_id: str
    sha256: str
    revision: ReadyEvidenceRevision
    parser_version: str


class ImportReadySourceRow(ContractModel):
    source_row: PhysicalPosition
    cells: list[ImportOriginalCell]


class ImportReadyEvidence(ImportReadyBinding):
    scope: ImportReadyScope
    headers: list[ImportReadySourceRow]
    rows: list[ImportReadySourceRow]


ClockResolution = Literal["day", "minute", "second", "fraction"]


class ImportClockWitness(ContractModel):
    column: PhysicalPosition
    heading: str
    raw: str | None
    kind: Literal["text", "number", "date", "boolean", "error", "formula"] | None
    finding: Literal["date", "clock", "datetime", "unresolved", "other_role", "corroborating"]
    literal_resolution: ClockResolution | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description="Precision of the raw value in this original cell. The transaction clock role is assessed separately.",
    )


class ImportRecordedClock(ImportReadyBinding):
    member_path: ReadyMember
    header_row: PhysicalPosition | None
    region_last_row: PhysicalPosition | None
    source_row: PhysicalPosition
    state: Literal["reported", "pending"]
    reason: Literal["source_clock", "date_only", "invalid_time", "conflicting_time", "missing_time",
                    "header_unproved", "role_unproved", "cell_type_unproved", "timezone_unproved"]
    value: str | None
    trade_time_precision: Literal["date", "time", "date_or_midnight"] | None
    resolution: ClockResolution | None
    witnesses: list[ImportClockWitness]


class ImportReadyProposal(ImportReadyBinding):
    field: LedgerColumnRole
    action: Literal["CANDIDATE", "DEFER"]
    candidate_columns: list[ImportReadyColumn]
    review_status: Literal["review_only"]


class ImportReadyVerdict(ImportReadyBinding):
    field: LedgerColumnRole
    evidence_status: Literal["supported", "refuted", "insufficient"]
    reason: Literal["registered_source_role", "document_number_column", "incompatible_source_role",
                    "source_role_unproven", "incomplete_source_scope"]


class ImportSourceHeader(ContractModel):
    header_row: PhysicalPosition
    last_row: PhysicalPosition


class ImportLayoutWindow(ImportReadyBinding):
    member: ImportLayoutMember
    source_header: ImportSourceHeader | None = Field(default=None, exclude_if=lambda value: value is None)
    row_start: PhysicalPosition
    column_start: PhysicalPosition
    rows: list[ImportReadySourceRow]
    more_rows: bool
    more_columns: bool


class ImportColumnCoverage(ContractModel):
    first_row: PhysicalPosition
    last_row: PhysicalPosition
    scanned_rows: int
    complete: bool
    reason: str | None


class ImportColumnSample(ContractModel):
    source_row: PhysicalPosition
    kind: str
    value: str | None
    excerpt: bool


class ImportColumnComparison(ContractModel):
    column: PhysicalPosition
    different: int
    first_difference: PhysicalPosition | None
    both_present: int
    equal_present: int
    missing_rows: int


class ImportColumnProfile(ContractModel):
    column: PhysicalPosition
    heading: str | None
    kinds: dict[str, int]
    nonempty: int
    leading_zero: int
    length_counts: dict[str, int]
    comparisons: list[ImportColumnComparison]
    samples: list[ImportColumnSample]


class ImportColumnEvidence(ImportReadyBinding):
    member_path: ReadyMember
    header_row: PhysicalPosition
    coverage: ImportColumnCoverage
    columns: list[ImportColumnProfile]


class ImportLayoutTrialRow(ContractModel):
    source_row: PhysicalPosition
    disposition: Literal["accepted", "unresolved", "non_transaction", "non_monetary", "auxiliary"]
    reason: str
    preview: PreviewFlow | None = None


class ImportLayoutTrialRegion(ContractModel):
    member_path: ReadyMember
    header_row: PhysicalPosition
    rows: list[ImportLayoutTrialRow]


class ImportLayoutTrial(ImportReadyBinding):
    review_status: Literal["review_only"]
    uncovered_present_rows: int
    regions: list[ImportLayoutTrialRegion]


class AssistRecord(ContractModel):
    id: AssistRef
    raw: dict[str, Any]
    structured: dict[str, Any]
    locator: dict[str, Any]


class AssistCandidate(ContractModel):
    id: AssistRef
    description: str
    refs: list[AssistRef]
    refuted: bool = False


class AssistGap(ContractModel):
    id: AssistRef
    description: str


class AssistSelection(ContractModel):
    status: Literal["review_only", "deferred"]
    choice: AssistRef
    refs: list[AssistRef]
    gap: AssistRef | None


class AssistancePacket(ContractModel):
    domain: Literal["import", "pair", "trace"]
    question: str
    facts: dict[str, Any]
    packet_sha256: AssistDigest
    candidates: list[AssistCandidate]
    records: list[AssistRecord]
    gaps: list[AssistGap]
    selection: AssistSelection | None = None


class ModelTrialStatus(ContractModel):
    enabled: bool
    configured: bool


class DecisionModels(ContractModel):
    """The local models behind background 2+1 decisions. `reason` explains why
    they are unavailable; the decisions then stay with rules and the user."""
    state: Literal["ready", "unavailable"]
    reason: Literal["runtime_absent", "models_missing", "insufficient_memory", "runtime_failed"] | None = None


class DecisionPosition(ContractModel):
    domain: Literal["import", "pair", "trace"]
    position: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_.:/-]{0,199}$")]


ReasonClass = Literal["improvable", "undecidable", "unfinished"]


class DecisionEnded(ContractModel):
    """A same-pair group (`group:<group_key>`) or trace step
    (`step:<canvas>:<anchor>:<target|source>`) whose background attempt ended
    without an answer: the yellow dot stays, with the program's reason and its class.
    A key whose members or canvas changed stays listed and simply matches nothing."""
    domain: Literal["pair", "trace"]
    position: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_.:/-]{0,199}$")]
    reason: str
    reason_class: ReasonClass


class DecisionStatus(ContractModel):
    """Polled while background decisions run. A changed analysis revision means
    the case's graph should be reloaded; `pending` lists the original positions
    still being decided (queued or running), in order; `ended` the same-pair
    groups and trace steps whose attempt ended without an answer. A client
    matches positions to the groups and steps the graph gives now and ignores
    the rest (a key changes with its members or canvas). Import cells are in
    the import's column decisions (`questions`). `listing` is true while the
    case's same-pair and trace questions are being listed: `busy` is then true
    and `pending` may not name them yet, so read again shortly. No domain lists its
    questions by itself in this release, so it stays false. `waiting` says what the pending
    work waits for: "conversation" (the foreground conversation has the review
    model), "write" (a large write holds the models' memory), or null when it is
    being worked on or nothing is pending."""
    analysis_revision: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    models: DecisionModels
    busy: bool
    listing: bool
    waiting: Literal["conversation", "write"] | None = None
    pending: list[DecisionPosition]
    ended: list[DecisionEnded]


class DecisionReasonClasses(ContractModel):
    """Every program reason code with its class: improvable (a rule, tool or
    material is missing), undecidable (the original cannot settle it, or has
    no unique answer), unfinished (models unavailable, out of time or budget,
    or not investigated to the end). Fixed for one program version."""
    classes: dict[str, ReasonClass]


class ImportTrialColumnCheck(ContractModel):
    column_ref: AssistRef
    finding: Literal["supported", "refuted", "unknown"]
    note_ref: AssistRef | None = None


class TrialBusinessReceipt(ContractModel):
    receipt_id: AssistDigest
    proposition: Literal["same_transaction", "conditional_range"]
    status: Literal["accepted", "pending"]
    reason: str
    refs: list[AssistRef] = Field(default_factory=list)
    evidence_window_truncated: bool = False
    event_id: str | None = None
    observations: int | None = None
    currency: str | None = None
    amount: Amount | None = None
    lower: Amount | None = None
    upper: Amount | None = None
    ledger_rows: int | None = None


class TrialReceiptSource(ContractModel):
    source_id: str
    sha256: AssistDigest


class TrialReceiptOriginal(TrialReceiptSource):
    member_path: ReadyMember
    source_row: PhysicalPosition


class TrialReceiptHistory(ContractModel):
    case_id: Identifier
    authority: Literal["historical"]
    accepted_at: str
    analysis_revision: str
    scope_sha256: AssistDigest
    receipt: TrialBusinessReceipt
    originals: list[TrialReceiptOriginal]
    source_proofs: list[TrialReceiptSource]


class ImportHeaderRoleMatch(ContractModel):
    column: PhysicalPosition
    heading: str


class ImportHeaderRole(ContractModel):
    scope: Literal["source_header_only"]
    field: Literal["counter_account", "counter_card", "counter_name"]
    member_path: ReadyMember
    header_row: PhysicalPosition
    width: PhysicalPosition
    matches: list[ImportHeaderRoleMatch]


class ModelTrialResult(ContractModel):
    state: Literal["rule", "pending", "proposal", "unavailable"]
    reason: str
    packet: AssistancePacket
    first_calls: int
    recheck_calls: int
    column_checks: list[ImportTrialColumnCheck] = Field(default_factory=list)
    receipt: TrialBusinessReceipt | None = None
    prepared_preview: ImportPreview | None = None
    explanation: str | None = None
    explanation_calls: int = 0
    explanation_model: Literal["qwen35-9b", "qwen35-4b"] | None = None
    header_role: ImportHeaderRole | None = Field(default=None, exclude_if=lambda role: role is None)
    source_balance_roles: list[ImportSourceBalanceRole] = Field(default_factory=list, exclude_if=lambda roles: not roles)


class RowDirectionChoice(ContractModel):
    """How a row stands whose direction its original leaves open, or gives by a rule the user may overrule; ``answered``: by an answer about this very row."""
    direction: Literal["in", "out"] | None
    answered: bool
    accounts: int | None = Field(default=None, exclude_if=lambda value: value is None)  # own accounts of its table one answer may settle together


class TableAccountChoice(ContractModel):
    """Whether the account printed above the row's table is the holder's own, as the user says; null where the row asks."""
    value: Literal["statement", "dealings"] | None


class ImportReviewRecord(ImportRecord):
    original: list[ImportOriginalCell] | None = None
    row_direction: RowDirectionChoice | None = Field(default=None, exclude_if=lambda value: value is None)
    table_account: TableAccountChoice | None = Field(default=None, exclude_if=lambda value: value is None)
    row_status: RowStatusChoice | None = Field(default=None, exclude_if=lambda value: value is None)


class ImportRowCompareRequest(ContractModel):
    member_path: ReadyMember
    record_nos: list[PhysicalPosition] = Field(min_length=2, max_length=2)


class ImportRowComparisonPosition(ContractModel):
    record_no: PhysicalPosition
    source_row: PhysicalPosition
    own_account_column: PhysicalPosition | None
    direction_column: PhysicalPosition | None
    direction: Literal["in", "out"] | None = Field(default=None, exclude_if=lambda value: value is None)


class ImportRowFieldDifference(ContractModel):
    column: PhysicalPosition
    heading: str


class ImportRowReferenceCompetition(ContractModel):
    column: PhysicalPosition
    first_row: PhysicalPosition
    last_row: PhysicalPosition
    other_source_rows: list[PhysicalPosition]
    other_count: int
    selected_differences: list[ImportRowFieldDifference]


class ImportRowObservationCorrespondence(ContractModel):
    own_card_column: PhysicalPosition
    counterparty_identifier_column: PhysicalPosition
    reference_column: PhysicalPosition
    status_column: PhysicalPosition
    time_column: PhysicalPosition
    amount_column: PhysicalPosition
    currency_column: PhysicalPosition
    source_reference_kind: Literal["ledger_log"] | None = Field(default=None, exclude_if=lambda value: value is None)


class ImportRowPostingComparison(ContractModel):
    opposite_directions: bool
    reciprocal_card_text: bool
    same_recorded_clock: bool
    same_currency: bool
    same_amount: bool
    same_reference: bool
    reference_text_matches: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    reference_occurrences: list[int | None] = Field(min_length=2, max_length=2)
    different_vouchers: bool = False
    columns: dict[str, PhysicalPosition]


class ImportRowAccountPairObservation(ContractModel):
    source_row: PhysicalPosition
    direction: Literal["in", "out"]
    balance_witness_rows: list[PhysicalPosition]
    whole_member_candidate_count: int


class ImportRowAccountRegistrationMatch(ContractModel):
    posting_source_row: PhysicalPosition
    source_id: str
    member_path: ReadyMember
    source_row: PhysicalPosition
    account_column: PhysicalPosition
    card_column: PhysicalPosition
    name_column: PhysicalPosition
    document_column: PhysicalPosition
    currency_column: PhysicalPosition
    opening_column: PhysicalPosition
    closing_column: PhysicalPosition
    last_transaction_column: PhysicalPosition
    branch_column: PhysicalPosition
    balance_column: PhysicalPosition
    available_column: PhysicalPosition
    card_matches: bool | None
    card_equals_account: bool
    posting_card_present: bool
    name_present: bool
    document_present: bool


class ImportRowAccountRegistrationContext(ContractModel):
    matches: list[ImportRowAccountRegistrationMatch]
    complete: bool
    source_role_only: Literal[True]
    different_name: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    different_document: bool | None = Field(default=None, exclude_if=lambda value: value is None)


class ImportRowAccountPairLead(ContractModel):
    kind: Literal["reciprocal_accounts"]
    own_account_column: PhysicalPosition
    counterparty_identifier_column: PhysicalPosition
    balance_column: PhysicalPosition
    empty_reference_columns: list[PhysicalPosition]
    observations: list[ImportRowAccountPairObservation] = Field(min_length=2, max_length=2)
    registration_context: ImportRowAccountRegistrationContext | None = Field(default=None, exclude_if=lambda value: value is None)


class ImportRowTwoLedgerRule(ContractModel):
    """The two-ledger rule that folded the two rows' records as one transfer; the user may answer two payments."""
    rule: Literal["120s", "same_day", "three_day", "mutual", "mutual_name", "mutual_later", "serial", "card", "number", "named", "both_books"]
    same_serial: bool
    statement: str


class ImportRowComparison(ContractModel):
    case_id: Identifier
    source_id: str
    member_path: ReadyMember
    scope: Literal["selected_source_rows"]
    status: Literal["excluded", "pending", "same_by_rule"]
    reason: Literal["same_ledger_same_direction", "different_ledger", "different_direction", "source_role_unproved",
                    "different_amount_currency", "other_ledger_correspondence", "source_account_text_pending",
                    "two_ledger_rule"]
    two_ledger_rule: ImportRowTwoLedgerRule | None = Field(default=None, exclude_if=lambda value: value is None)
    rows: list[ImportRowComparisonPosition]
    event_attribution: Literal["unknown"]
    selected_reference_column: PhysicalPosition | None = Field(default=None, exclude_if=lambda value: value is None)
    reference_competition: ImportRowReferenceCompetition | None = Field(default=None, exclude_if=lambda value: value is None)
    observation_correspondence: ImportRowObservationCorrespondence | None = Field(
        default=None, exclude_if=lambda value: value is None)
    posting_comparison: ImportRowPostingComparison | None = Field(default=None, exclude_if=lambda value: value is None)
    account_pair_lead: ImportRowAccountPairLead | None = Field(default=None, exclude_if=lambda value: value is None)
    alternative_correspondences: Annotated[
        list[Annotated[list[PhysicalPosition], Field(min_length=2, max_length=2)]], Field(min_length=2, max_length=2)
    ] | None = Field(default=None, exclude_if=lambda value: value is None)


class ImportReviewIssue(ContractModel):
    index: int
    record_no: int
    source_row: int
    reason_code: str


class ImportSignedAmountRow(ContractModel):
    source_row: PhysicalPosition
    raw_amount: str
    direction_marker: str


class ImportSignedAmountGroup(ContractModel):
    negative_rows: list[ImportSignedAmountRow]
    positive_rows: list[ImportSignedAmountRow]
    negative_count: int
    positive_count: int
    other_same_reference_count: int
    own_account_missing: bool


class ImportSignedAmountDirection(ContractModel):
    marker: str
    count: int


class ImportSignedAmountReview(ContractModel):
    case_id: Identifier
    source_id: str
    member_path: ReadyMember
    negative_count: int
    positive_count: int
    zero_count: int
    blank_count: int
    unreadable_count: int
    finer_than_cent_count: int
    negative_bank_field_only_count: int
    negative_directions: list[ImportSignedAmountDirection]
    candidate_group_count: int
    candidate_groups: list[ImportSignedAmountGroup]
class ImportReviewPage(ContractModel):
    case_id: Identifier
    source_id: str
    member_path: str
    view: Literal['all', 'review', 'accepted']
    counts: dict[str, int]
    items: list[ImportReviewRecord]
    total: int
    page: int
    page_size: int
    issue: ImportReviewIssue | None = None
    original_error: str | None = None


class ImportReportIntegrity(ContractModel):
    status: Literal['registered', 'unavailable', 'match', 'mismatch']
    object_name: str
    expected_sha256: str
    observed_sha256: str | None
    checked_at: str | None
    size_bytes: int


class ImportReportScope(ContractModel):
    filename: str
    member_path: str
    member_role: str
    source_sha256: str
    source_size_bytes: int
    member_sha256: str
    member_size_bytes: int | None
    member_digest_kind: Literal['bytes', 'worksheet_locator']
    parser_version: str
    imported_at: str
    material_name: str | None = None
    material_origin_name: str | None = None
    source_record_total: int | None = None


class ImportReportQuality(ContractModel):
    source_records: int
    dispositions: dict[str, int]
    linked_observations: int
    selected_transactions: int
    pending_observations: int
    unattributed_transactions: int


class ImportReportDirectional(ContractModel):
    in_count: int
    out_count: int
    in_amount: Amount | None
    out_amount: Amount | None
    net_amount: Amount | None


class ImportReportCertain(ImportReportDirectional):
    in_certainty: Certainty | None = None
    out_certainty: Certainty | None = None


class ImportReportSummary(ImportReportCertain):
    transaction_count: int
    amount: Amount | None


class ImportReportAccount(ImportReportCertain):
    account: str
    account_number: str
    account_numbers: list[str]
    names: list[str]
    cards: list[str]
    currency: str


class ImportReportAccounts(ContractModel):
    items: list[ImportReportAccount]
    total: int
    page: int
    page_size: int


class ImportReportOverview(ContractModel):
    name_count: int
    account_count: int
    number_count: int
    unnamed_account_count: int
    selected_account: ImportReportAccount | None = None


class ImportReportTimelinePage(ContractModel):
    total: int
    page: int
    page_size: int


class ImportReportPeer(ContractModel):
    account: str
    account_number: str
    names: list[str]
    count: int
    amount: Amount | None


class ImportReportPeriod(ContractModel):
    first_time: str | None
    last_time: str | None
    time_basis: Literal['utc', 'unqualified', 'mixed']


class ImportReportTimeBucket(ImportReportDirectional):
    start: str
    end: str
    time_basis: Literal['utc', 'unqualified']
    has_records: bool = True
    transaction_count: int | None = None


class ImportReportTrendScope(ContractModel):
    mode: Literal['all','selected','except']
    accounts: list[str]
    search: str = ''
    account_count: int
    available_account_count: int
    undated_transactions: int
    summary: ImportReportDirectional
    periods: list[ImportReportPeriod]


class ImportReportAccountChoice(ContractModel):
    account: str
    account_number: str
    account_numbers: list[str]
    names: list[str]
    cards: list[str]
    currency: str


class ImportReportAccountOptions(ContractModel):
    case_id: Identifier
    source_id: str
    member_path: str
    analysis_revision: str
    items: list[ImportReportAccountChoice]
    total: int
    page: int
    page_size: int


class ImportReportRelation(ImportReportDirectional, ImportReportPeriod):
    account: str
    counterparty: str
    account_number: str
    counterparty_number: str
    names: list[str]
    currency: str


class ImportReportRelations(ContractModel):
    items: list[ImportReportRelation]
    total: int
    page: int
    page_size: int


class ImportReportMethodParagraph(ContractModel):
    title: str
    text: str


class ImportReport(ContractModel):
    case_id: Identifier
    source_id: str
    member_path: str
    analysis_revision: str
    policy: Literal['import-member-funds-report-v1']
    generated_at: str
    scope: ImportReportScope
    quality: ImportReportQuality
    perspective: Literal['own_ledger', 'transaction_endpoints']
    currency: str | None
    currencies: list[str]
    account: str | None
    accounts: ImportReportAccounts
    overview: ImportReportOverview | None = None
    peer_account: str | None = None
    peer_selected_account: ImportReportAccount | None = None
    summary: ImportReportSummary
    top_in: list[ImportReportPeer]
    top_out: list[ImportReportPeer]
    timeline: list[ImportReportTimeBucket]
    timeline_grain: str
    timeline_mode: Literal['auto','day','month','year'] = 'auto'
    timeline_pagination: ImportReportTimelinePage | None = None
    timeline_scope: ImportReportTrendScope | None = None
    periods: list[ImportReportPeriod]
    relations: ImportReportRelations
    integrity: ImportReportIntegrity
    notes: list[str]
    method_paragraphs: list[ImportReportMethodParagraph] = Field(default_factory=list)


class ImportReportRecords(ImportRecordPage):
    analysis_revision: str


class ColumnUseScope(ContractModel):
    source_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    member_path: str
    header_row: int
    region_last_row: int | None
    preview_revision: str


class ColumnUseFirst(ContractModel):
    model: Literal["d1-2b", "d3-nano"]
    choice: str
    confidence_bucket: Literal["ge_0_95", "0_90_0_95", "0_75_0_90", "lt_0_75"]


class ColumnUseDecision(ContractModel):
    """A column decision or historical receipt. A staged decision is not a
    mapping, even with `admission=auto`. Automatic repreview requires a current
    program proof. Historical three-vote suggestions and unused summary offers
    after commit require confirmation. Already frozen historical choices keep
    their original receipt and may be withdrawn before import."""
    position: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_.:/-]{0,199}$")]
    kind: Literal["column_use_decision"]
    version: Literal[1]
    scope: ColumnUseScope
    field: Literal[ImportColumnField, "self_card", "counter_card"]
    column: int
    heading_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    # remembered_confirmation: the column the user confirmed under the same
    # whole heading row on this machine, offered again without a model;
    # rule_balance_chain: the import's balance-chain rule, with no model;
    # rule_column_proof: the whole-column check on a path it may take by itself, with no model.
    basis: Literal["model_header_choice", "remembered_confirmation", "rule_balance_chain", "rule_column_proof"]
    header_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None
    proof: dict[str, Any]
    admission: Literal["auto", "confirm_required"]
    # Audit evidence of an agreement, including historical votes. Not authority to apply.
    agreement: dict[str, Any] | None = None
    first: list[ColumnUseFirst]
    review: dict[str, Any] | None
    material_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    material_counts: dict[str, Any]
    runtime_revision: str | None
    gate: dict[str, str]
    # Rows of the original whose values of this column the user is shown before confirming (ColumnSuggestionValues).
    shown_rows: list[PhysicalPosition] = Field(default_factory=list, max_length=3, exclude_if=lambda rows: not rows)
    # suggested: staged beside this preview; frozen: in the import session
    # (proved, or confirmed by the user); superseded: the user remapped since.
    # The imported preview whose late suggestion this restages (import_column_apply).
    origin: dict[str, str] | None = None
    # rejected: the user withdrew the agreed column before the import.
    status: Literal["suggested", "frozen", "superseded", "rejected"] = "suggested"


class ColumnOriginalValue(ContractModel):
    source_row: PhysicalPosition
    value: str
    # The cell is longer than what is shown.
    excerpt: bool


class ColumnOriginalValues(ContractModel):
    position: str
    values: Annotated[list[ColumnOriginalValue], Field(max_length=3)]


class ColumnSuggestionValues(ContractModel):
    """The first different values the original writes in the columns asked for, on their posting rows.
    Read from the retained original on request; kept in no table, log, receipt, export or case package.
    A column that is not listed was not read this time: ask again. An empty list is final."""
    revision: str
    columns: list[ColumnOriginalValues]


class ColumnApplyRequest(ContractModel):
    """Re-read the imported source with confirmed late suggestions. Desktop clients
    send the committed ready_revision and preview_only=true, then explicitly
    confirm the replacement preview before it can replace the old batch."""
    column_decisions: Annotated[list[ColumnDecisionChoice], Field(min_length=1, max_length=64)]
    # A host acquires its write lease against the replacement's ready import ID.
    preview_only: bool = Field(default=False, strict=True)
    ready_revision: ReadyEvidenceRevision | None = None


class ColumnMappingReview(ContractModel):
    """Open a replacement for manual review only. No authority to commit or adopt."""
    manual_review: Literal[True]
    preview_only: Literal[True]
    ready_revision: ReadyEvidenceRevision


class ColumnApplyResult(ContractModel):
    """The session that replaces the source. `committed`: its import started at
    once (only the user's own confirmations); otherwise `preview` waits for the
    user's "导入", and `changed` says how its rows differ from the import's
    (rows_changed)."""
    import_id: str
    committed: bool
    preview: "ImportPreview"
    changed: list[Literal["rows_changed"]]


class ColumnQuestionState(ContractModel):
    """Where one planned background question of this preview stands, for its
    original mapping cell: `deciding` (queued, running or not yet answered;
    the cell shows the busy hint), `decided` (an answer is staged or frozen)
    or `undecided` (the attempt ended without one). Only a final unresolved
    position gets a yellow dot. Leave the mapped field blank and retain the
    source location. The question carries the program's reason code and its
    class: `improvable` (a rule, tool or material is missing), `undecidable`
    (the original cannot settle it) or `unfinished` (models unavailable, out
    of time or budget, or not investigated to the end). Cells past the
    question limit are listed (`question_limit`) and cannot be asked again in
    0.2.1. Remembered suggestions are not listed here. Reopening a committed
    receipt can show terminal questions without restoring a runnable plan."""
    position: str
    member_path: str
    header_row: int
    field: ImportColumnField | Annotated[str, Field(pattern=r"^C[1-9][0-9]*$")]
    column: Annotated[int, Field(ge=1)] | None = None
    state: Literal["deciding", "decided", "undecided"]
    reason: str | None = None
    reason_class: Literal["improvable", "undecidable", "unfinished"] | None = None


class ColumnUseDecisions(ContractModel):
    """For a completed import, planned=false means publication is still pending.
    A settled read can contain no questions. Polling never schedules a retry."""
    revision: str
    decisions: list[ColumnUseDecision]
    read_only: bool = Field(default=False, exclude_if=lambda value: not value,
                            description="Historical locations and answers only. Repreview before any new confirmation.")
    source_issue: Literal["source_changed", "source_missing"] | None = Field(
        default=None, exclude_if=lambda issue: issue is None,
        description="Only historical receipts remain available. No current field location or operation is authorized.")
    # Planned questions of this revision with no answer yet.
    pending: int = 0
    planned: bool = False
    # Runtime questions or the retained terminal locations for this committed revision.
    questions: list[ColumnQuestionState] = Field(default_factory=list)


class ColumnMemoryEntry(ContractModel):
    header_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    field: Literal["direction", "self_account", "self_name", "counter_account", "counter_name"]
    column: int
    heading_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    confirmed_at: str


class ColumnMemory(ContractModel):
    """Column uses the user confirmed on this machine, by whole heading row (digests only)."""
    entries: list[ColumnMemoryEntry]


class ColumnUseAskRequest(ContractModel):
    """The original mapping cell asks the background models again, first in line."""
    revision: Annotated[str, Field(min_length=1, max_length=64)]
    member_path: Annotated[str, Field(min_length=1, max_length=1024)]
    header_row: Annotated[int, Field(ge=1)]
    field: ImportColumnField | Annotated[str, Field(pattern=r"^C[1-9][0-9]*$")]


class ColumnUseAsked(ContractModel):
    """`queued` is false when the question is already queued or running, or
    already answered for this preview; the status route shows progress."""
    queued: bool
