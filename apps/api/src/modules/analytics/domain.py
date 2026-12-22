"""Frame 21 metric dictionary and source contracts."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal, Protocol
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


DEFINITIONS = (
    Definition("eligible_match_rate", "合資格匹配率", "匹配完成評估", "至少一組合資格的會員 ÷ 完成有效評估的會員",
               "完成有效評估會員", "ratio", MATCHING, MATCHING),
    Definition("recommendation_acceptance_rate", "推薦接受率", "匹配建議與實際訂閱",
               "實際訂閱組合 ÷ 有效推薦組合", "有效推薦組合", "ratio", MATCHING, MATCHING, True),
    Definition("signal_processing_time", "訊號處理時間", "Decision Event／分析師確認或簽署",
               "事件到確認或簽署的總分鐘 ÷ 已完成處理事件", "已處理事件", "minutes", RESEARCH, RESEARCH),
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
               "退款請求至確認的總分鐘 ÷ 有成功回執退款", "有成功回執的退款", "minutes", FINANCE, FINANCE),
    Definition("service_cost_per_customer", "每戶服務成本", "M13 履約／服務成本與期間有效服務戶",
               "已歸集分攤的服務成本 ÷ 同期有效服務戶", "各服務鏈的同期有效服務戶", "TWD", SERVICE | FINANCE, frozenset({"service_supervisor"}) | FINANCE, True),
    Definition("audit_evidence_time", "查核取證時間", "稽核範圍與證據包就緒紀錄",
               "請求至授權可用的總分鐘 ÷ 完成取證案件", "完成取證案件", "minutes", AUDIT, AUDIT),
    Definition("unknown_resolution_time", "Unknown 未解時間", "M07 簽署、M09 交付、M14 退款／原筆一致性核對",
               "結果變成未知至一致性核對的總分鐘 ÷ 已查明案件", "查明且完成核對案件", "minutes", OPS, OPS),
)
BY_ID = {definition.id: definition for definition in DEFINITIONS}


def utc_now() -> datetime:
    return datetime.now(UTC)


def wire(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def decimal_wire(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.000001")).normalize(), "f")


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
class EconomyInput:
    ledger: tuple[LedgerRow, ...]
    costs: tuple[CostInput, ...]
    gaps: tuple[str, ...]
    complete_ledger_kinds: frozenset[str]
    close_state: str | None = None


class Facts(Protocol):
    def metric(self, tenant: str, identifier: str, period: Period, principal: Principal) -> Dataset: ...
    def economy(self, tenant: str, period: Period) -> EconomyInput: ...


@dataclass(frozen=True)
class CostStatement:
    """Period-scoped cost ledger read through `cost_statement_port.CostStatementPort`.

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
