"""Frame 21 metric dictionary and source contracts."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from longhao_platform.types import PlatformError, Principal

TAIPEI = ZoneInfo("Asia/Taipei")
ZERO = Decimal(0)
FINANCE = frozenset({"finance_operator", "finance_checker"})
MATCHING = frozenset({"suitability_reviewer"})
SALES = frozenset({"sales_supervisor", "marketing"})
RESEARCH = frozenset({"research_supervisor", "analyst_reviewer"})
DELIVERY = frozenset({"delivery_operator", "service_agent"})
AUDIT = frozenset({"internal_auditor"})
SERVICE = frozenset({"service_supervisor", "service_agent"})
OPS = FINANCE | frozenset({"delivery_operator", "analyst_reviewer"})
SCENARIOS = ("module_data", "mock_reconciliation")
CHAINS = ("online_model", "standard_advisory", "guided_member")
ECON_ROLES = FINANCE
EVIDENCE_ROLES = frozenset({"platform_admin"}) | MATCHING | FINANCE | RESEARCH | SALES | AUDIT | DELIVERY | SERVICE | OPS


@dataclass(frozen=True)
class Definition:
    id: str
    title: str
    source: str
    formula: str
    denominator_label: str
    unit: Literal["ratio", "minutes", "TWD"]
    roles: frozenset[str]
    detail_roles: frozenset[str]
    grouped: bool = False
    direction: Literal["higher", "lower"] = "higher"


DEFINITIONS = (
    Definition("eligible_match_rate", "合資格匹配率", "匹配完成評估", "至少一組合資格的會員 ÷ 完成有效評估的會員",
               "完成有效評估會員", "ratio", MATCHING, MATCHING),
    Definition("recommendation_acceptance_rate", "推薦接受率", "匹配建議與實際訂閱",
               "實際訂閱組合 ÷ 有效推薦組合", "有效推薦組合", "ratio", MATCHING, MATCHING, True),
    Definition("signal_processing_time", "訊號處理時間", "Decision Event／分析師確認或簽署",
               "事件到確認或簽署的總分鐘 ÷ 已完成處理事件", "已處理事件", "minutes", RESEARCH, RESEARCH, direction="lower"),
    Definition("research_basis_completeness", "研究依據完整率", "正式對客決策與研究版本",
               "已關聯適用正式研究的對客決策 ÷ 正式對客決策", "正式對客決策", "ratio", RESEARCH, RESEARCH),
    Definition("valid_delivery_rate", "有效交付率", "M08 受眾快照／M09 權益核對與交付回執",
               "有效權益且完成交付的會員次數 ÷ 應交付會員次數", "各發布應交付會員次數", "ratio", DELIVERY, DELIVERY),
    Definition("same_source_upgrade_rate", "同來源升級率", "M10 已成熟來源指派",
               "有效升級轉換 ÷ 同來源成熟有效指派", "成熟有效指派", "ratio", SALES, frozenset({"sales_supervisor"}), True),
    Definition("rule_conversion_rate", "規則整體成功率", "M10 版本化有效候選",
               "成熟批次成功轉換 ÷ 該版成熟有效候選", "成熟有效候選", "ratio", SALES, frozenset({"sales_supervisor"}), True),
    Definition("renewal_rate", "到期 cohort 續約率", "M02 可續約契約／M10 已成立續約",
               "有效續約件數 ÷ 全部可續約到期件數", "全部可續約到期件數", "ratio", SALES, frozenset({"sales_supervisor"}), True),
    Definition("automatic_reconciliation_rate", "對帳自動匹配率", "M14 結算匯入匹配結果",
               "自動匹配交易 ÷ 需對帳交易", "已處理的待對帳交易", "ratio", FINANCE, FINANCE),
    Definition("refund_completion_time", "退款完成時間", "M14 退款請求／外部確認",
               "退款請求至確認的總分鐘 ÷ 有成功回執退款", "有成功回執的退款", "minutes", FINANCE, FINANCE, direction="lower"),
    Definition("service_cost_per_customer", "每戶服務成本", "M13 履約／服務成本與期間有效服務戶",
               "已歸集分攤的服務成本 ÷ 同期有效服務戶", "各服務鏈的同期有效服務戶", "TWD", SERVICE | FINANCE, frozenset({"service_supervisor"}) | FINANCE, True, direction="lower"),
    Definition("audit_evidence_time", "查核取證時間", "稽核範圍與證據包就緒紀錄",
               "請求至授權可用的總分鐘 ÷ 完成取證案件", "完成取證案件", "minutes", AUDIT, AUDIT, direction="lower"),
    Definition("unknown_resolution_time", "Unknown 未解時間", "M07 簽署、M09 交付、M14 退款／原筆一致性核對",
               "結果變成未知至一致性核對的總分鐘 ÷ 已查明案件", "查明且完成核對案件", "minutes", OPS, OPS, direction="lower"),
)
BY_ID = {definition.id: definition for definition in DEFINITIONS}

EXTENDED_DEFINITIONS = (
    Definition("complaint_rate", "客訴率", "M13 服務案件", "客訴案件 ÷ 期間受理服務案件",
               "期間受理服務案件", "ratio", SERVICE, frozenset({"service_supervisor"}), direction="lower"),
    Definition("first_contact_resolution_rate", "一次解決率", "M13 已結案服務案件與重開紀錄",
               "未重開結案數 ÷ 期間已結案服務案件", "期間已結案服務案件", "ratio", SERVICE, frozenset({"service_supervisor"})),
    Definition("obligation_completion_rate", "服務義務完成率", "M13 年度回顧義務與履約紀錄",
               "已完成履約義務 ÷ 期間應履行義務", "期間應履行義務", "ratio", SERVICE, frozenset({"service_supervisor"})),
    Definition("retention_rate", "期間留存率", "M02 付費有效權益與留存觀察窗",
               "觀察期滿仍有效權益 ÷ 期初有效觀察母體", "觀察期滿可核對權益", "ratio",
               SALES | SERVICE, frozenset({"sales_supervisor", "service_supervisor"}), True),
)
ALL_DEFINITIONS = DEFINITIONS + EXTENDED_DEFINITIONS
ALL_BY_ID = {definition.id: definition for definition in ALL_DEFINITIONS}

COST_CATEGORIES = frozenset({"shared_research", "ai", "data", "labor", "fulfilment"})


@dataclass(frozen=True)
class CostClassificationPolicy:
    """Versioned direct vs shared cost classification (draft until approved)."""
    version: str = "ux5-cost-classification-draft-v1"
    approved: bool = False
    direct_categories: frozenset[str] = field(default_factory=lambda: frozenset({"fulfilment", "labor"}))
    shared_categories: frozenset[str] = field(default_factory=lambda: frozenset({"shared_research", "ai", "data"}))

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("cost classification policy version must be non-blank")
        if self.direct_categories | self.shared_categories != COST_CATEGORIES:
            raise ValueError("cost classification must partition all five cost categories")
        if self.direct_categories & self.shared_categories:
            raise ValueError("cost classification categories must be disjoint")
        if "fulfilment" not in self.direct_categories or "shared_research" not in self.shared_categories:
            raise ValueError("fulfilment must be direct and shared_research must be shared")


@dataclass(frozen=True)
class AnalyticsPolicy:
    """Immutable, versioned governance options for analytics reads.

    Default ``v4_published`` preserves compatibility with locked OpenAPI v4
    schemas and existing CI assertions. Flipping ``contract_profile`` to
    ``"ux5_extended"`` activates schema-extending UX5 fields and metrics on the
    exact same code path once shared contracts are promoted.
    """
    version: str = "ux5-analytics-policy-draft-v1"
    contract_profile: Literal["v4_published", "ux5_extended"] = "v4_published"
    renewal_minimum_sample_scope: Literal["none", "assigned_only", "all_expiring"] = "none"
    renewal_missing_rule_behavior: Literal["fail_closed", "unthresholded"] = "fail_closed"
    renewal_list_price_reference: Literal["offer_amount", "none"] = "offer_amount"
    cost_classification: CostClassificationPolicy = field(default_factory=CostClassificationPolicy)
    economics_policy_state: Literal["TBD", "approved"] = "TBD"
    retention_window_days: int = 90
    retention_policy_approved: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("analytics policy version must be non-blank")
        if self.retention_window_days <= 0:
            raise ValueError("retention_window_days must be positive")

    def metric_version(self) -> str:
        """Deterministic <=80-char version reflecting policy and cost classification."""
        if self == DEFAULT_POLICY:
            return "ux4-kpi-v2"
        payload = {
            "version": self.version,
            "contract_profile": self.contract_profile,
            "renewal_minimum_sample_scope": self.renewal_minimum_sample_scope,
            "renewal_missing_rule_behavior": self.renewal_missing_rule_behavior,
            "renewal_list_price_reference": self.renewal_list_price_reference,
            "economics_policy_state": self.economics_policy_state,
            "retention_window_days": self.retention_window_days,
            "retention_policy_approved": self.retention_policy_approved,
            "cost_classification": {
                "version": self.cost_classification.version,
                "approved": self.cost_classification.approved,
                "direct_categories": sorted(self.cost_classification.direct_categories),
                "shared_categories": sorted(self.cost_classification.shared_categories),
            },
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:8]
        prefix = f"{self.version}+{self.cost_classification.version}"
        return f"{prefix[:71]}:{digest}"


DEFAULT_POLICY = AnalyticsPolicy()
UX5_EXTENDED_POLICY = AnalyticsPolicy(version="ux5-analytics-policy-draft-v1", contract_profile="ux5_extended")

FORBIDDEN_CUSTOMER_RESULT_MODULES = frozenset({"PANTHEON", "CATALOG", "MODEL_POOL"})
FORBIDDEN_CUSTOMER_RESULT_RESOURCES = frozenset({"model_pool", "pool_performance", "catalog_snapshot"})
VERIFIED_CUSTOMER_RESULT_MODULES = frozenset({"M02", "M14", "M02_MEMBER", "CUSTODIAN"})
VERIFIED_CUSTOMER_RESULT_RESOURCES = frozenset({
    "verified_member_statement",
    "verified_customer_performance",
    "authorized_customer_result",
    "custodian_realized_statement",
})


def is_valid_currency(value: str | None) -> bool:
    return isinstance(value, str) and len(value) == 3 and value.isascii() and value.isalpha() and value == value.upper()


def is_valid_evidence_version(value: str | None) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.strip().upper() not in {"TBD", "UNKNOWN", "N/A"}


def utc_now() -> datetime:
    return datetime.now(UTC)


def wire(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


_WIRE_DECIMAL_RE = re.compile(r"^-?\d+(?:\.\d{1,6})?$")


def try_decimal_wire(value: Any) -> str | None:
    if not isinstance(value, Decimal) or not value.is_finite():
        return None
    try:
        quantized = value.quantize(Decimal("0.000001"))
        text = "0" if quantized == 0 else format(quantized.normalize(), "f")
    except (InvalidOperation, ArithmeticError, ValueError):
        return None
    if len(text) > 120 or not _WIRE_DECIMAL_RE.fullmatch(text):
        return None
    return text


def decimal_wire(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = try_decimal_wire(value)
    if text is None:
        raise ValueError("non-finite or unserializable decimal")
    return text


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    as_of: datetime

    @classmethod
    def parse(cls, start: str | None, end: str | None, as_of: str | None, now: datetime):
        if start is None and end is None:
            day = now.astimezone(TAIPEI).date()
            month_start = day.replace(day=1)
            start = month_start.isoformat()
            end = (month_start + timedelta(days=32)).replace(day=1).isoformat()
        try:
            start_day, end_day = date.fromisoformat(start), date.fromisoformat(end)
            cutoff = datetime.fromisoformat(as_of.replace("Z", "+00:00")) if as_of else now
            if (start_day.isoformat() != start or end_day.isoformat() != end
                    or cutoff.tzinfo is None or cutoff > now
                    or not timedelta(0) < end_day - start_day <= timedelta(days=366)):
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise PlatformError(422, "ANALYTICS_PERIOD_INVALID", "請選擇 366 天內的有效半開期間與已發生的快照時間。") from exc
        return cls(start_day, end_day, cutoff)

    def contains(self, at: datetime) -> bool:
        return at <= self.as_of and self.start <= at.astimezone(TAIPEI).date() < self.end

    def view(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "timezone": "Asia/Taipei",
                "as_of": wire(self.as_of)}


def local_date_time(day: date) -> datetime:
    return datetime.combine(day, time.min, TAIPEI)


@dataclass(frozen=True)
class Evidence:
    module: str
    resource: str
    id: str
    at: datetime
    version: str
    link: str | None = None
    link_roles: frozenset[str] = field(default_factory=frozenset)

    def view(self, roles: frozenset[str]) -> dict:
        return {"module": self.module, "resource": self.resource, "id": self.id, "at": wire(self.at),
                "version": self.version, "link": self.link if self.link_roles & roles else None}


@dataclass(frozen=True)
class Sample:
    id: str
    at: datetime
    numerator: Decimal
    denominator: Decimal
    evidence: tuple[Evidence, ...]
    group: str | None = None
    state: str = "observed"
    detail_roles: frozenset[str] | None = None
    minimum_sample: int = 0
    outcome: str | None = None
    context: dict[str, Any] | None = None
    source_code: str | None = None
    service_chain: str | None = None
    rule_version: str | None = None


@dataclass(frozen=True)
class Dataset:
    version: str
    samples: tuple[Sample, ...] = ()
    gaps: tuple[str, ...] = ()


@dataclass(frozen=True)
class LedgerRow:
    kind: str
    id: str
    at: datetime
    amount: Decimal
    currency: str
    evidence: Evidence
    chain: str | None = None


@dataclass(frozen=True)
class CostInput:
    id: str
    at: datetime
    category: str
    amount: Decimal
    currency: str
    weights: tuple[tuple[str, int], ...]
    evidence: Evidence


@dataclass(frozen=True)
class CustomerResultSnapshot:
    """Authorized customer realized performance input (never model pool data)."""
    tenant: str
    start: date
    end: date
    recorded_at: datetime
    purpose: str
    state: Literal["complete", "unavailable"]
    value: Decimal | None = None
    currency: str | None = None
    sources: tuple[Evidence, ...] = ()
    gaps: tuple[str, ...] = ()


class CustomerResultPort(Protocol):
    def read(self, tenant: str, period: Period, purpose: str) -> CustomerResultSnapshot | None: ...


@dataclass(frozen=True)
class ForecastSnapshot:
    """Independent forecast contribution input, separate from realized ledger."""
    tenant: str
    start: date
    end: date
    recorded_at: datetime
    state: Literal["complete", "unavailable"]
    expected_contribution: Decimal | None = None
    currency: str | None = None
    sources: tuple[Evidence, ...] = ()
    gaps: tuple[str, ...] = ()


class ForecastPort(Protocol):
    def read(self, tenant: str, period: Period) -> ForecastSnapshot | None: ...


ANNUAL_REVIEW_CANONICAL_DIGEST_V1 = "m13-annual-review-canonical-v1"


def canonical_annual_review_digest_v1(
    *,
    event_id: str,
    contract_id: str,
    obligation_id: str,
    cycle_id: str,
    due_at: datetime,
    source_version: int,
) -> str:
    """Compute the versioned canonical SHA-256 digest for M13 receive_annual_review_due."""
    if type(source_version) is not int or source_version < 1:
        raise ValueError("source_version must be a positive int")
    if not isinstance(due_at, datetime) or due_at.utcoffset() is None:
        raise ValueError("due_at must be a timezone-aware datetime")
    payload = {
        "schema_version": ANNUAL_REVIEW_CANONICAL_DIGEST_V1,
        "event_id": str(UUID(event_id)),
        "contract_id": str(UUID(contract_id)),
        "obligation_id": str(UUID(obligation_id)),
        "cycle_id": str(UUID(cycle_id)),
        "due_at": due_at.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "source_version": source_version,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class AnnualReviewReceiptEvidence:
    """Traceable M13 receipt evidence for verifying non-canonical request digests."""
    tenant: str
    event_id: str
    recorded_at: datetime
    source_version: str
    raw_payload_sha256: str
    raw_request: dict[str, Any] | None = None
    canonical_version: str | None = None
    canonical_sha256: str | None = None


class AnnualReviewReceiptPort(Protocol):
    """Read-only lookup for verifiable M13 annual review receipt evidence."""

    def read(self, tenant: str, event_id: str, raw_payload_sha256: str) -> AnnualReviewReceiptEvidence | None: ...


@dataclass(frozen=True)
class EconomyInput:
    ledger: tuple[LedgerRow, ...]
    costs: tuple[CostInput, ...]
    gaps: tuple[str, ...]
    complete_ledger_kinds: frozenset[str]
    close_state: str | None = None
    customer_results: CustomerResultSnapshot | None = None
    forecast: ForecastSnapshot | None = None
    blocked_ledger_chains: frozenset[tuple[str, str | None]] = frozenset()
    statement_version: str | None = None


class Facts(Protocol):
    def metric(self, tenant: str, identifier: str, period: Period, principal: Principal) -> Dataset: ...
    def economy(self, tenant: str, period: Period) -> EconomyInput: ...


@dataclass(frozen=True)
class CostStatement:
    """Period-scoped cost ledger read through `cost_statement_port.CostStatementPort`.

    ``version`` is the cross-period cost methodology/statement schema version
    (for example ``m14-cost-statement-v1``), NOT a per-period revision or month
    tag (such as ``stmt-2026-01``). Per-period identity belongs to
    ``(tenant, start, end)`` and individual ``CostInput.evidence.{id, version}``.
    Cross-period ``service_cost_per_customer`` comparison and
    ``contribution_delta`` require matching ``CostStatement.version`` so
    incompatible cost methodologies are never subtracted.

    Never populated by HTTP parameters. There is no implicit source: a
    caller must explicitly inject a port, and the only implementation
    available so far is the dev/test-only `SyntheticWorldCostStatementPort`.
    An authoritative M14 provider must be injected explicitly through that
    same port, not assembled from partial data.
    """
    tenant: str
    start: date
    end: date
    recorded_at: datetime
    version: str
    active_service_ids: frozenset[str]
    costs: tuple[CostInput, ...]
