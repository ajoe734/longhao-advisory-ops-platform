"""UC-21-H/04. Read through AnalyticsService, delegate all writes to the owner."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID

from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import PlatformError, Principal
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .domain import ALL_BY_ID, CHAINS, TAIPEI, decimal_wire
from .service import AnalyticsService

OWNERS = {
    "same_source_upgrade_rate": "M10",
    "rule_conversion_rate": "M10",
    "renewal_rate": "M10",
    "retention_rate": "M10",
    "service_cost_per_customer": "M13",
    "complaint_rate": "M13",
    "first_contact_resolution_rate": "M13",
    "obligation_completion_rate": "M13",
    "research_basis_completeness": "M06",
    "automatic_reconciliation_rate": "M14",
}
M10_COHORT_METRICS = frozenset({"same_source_upgrade_rate", "rule_conversion_rate", "renewal_rate"})
M13_QUALITY_METRICS = frozenset({"complaint_rate", "first_contact_resolution_rate", "obligation_completion_rate"})


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, str_min_length=1)


class Selection(Model):
    metric: Literal[
        "same_source_upgrade_rate",
        "rule_conversion_rate",
        "renewal_rate",
        "retention_rate",
        "service_cost_per_customer",
        "complaint_rate",
        "first_contact_resolution_rate",
        "obligation_completion_rate",
        "research_basis_completeness",
        "automatic_reconciliation_rate",
    ]
    group: str | None = Field(max_length=200)
    start: str
    end: str
    as_of: str
    record_id: str


class Reference(Model):
    module: str
    resource: str
    id: str
    version: str
    at: str


class Snapshot(Model):
    selection: Selection
    metric_version: str
    source_version: str
    rule_versions: tuple[str, ...]
    value: str
    unit: str
    numerator: str
    denominator: str
    evidence: tuple[Reference, ...]
    fingerprint: str


class Request(Model):
    selection: Selection
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    module: Literal["M10", "M13", "M06", "M14"]
    owner_id: str
    problem: str = Field(max_length=1000)
    measure: str = Field(max_length=1000)
    target: str = Field(pattern=r"^[0-9]{1,18}(\.[0-9]{1,6})?$")
    observe_from: str
    observe_until: str
    expected_version: int = Field(ge=0)
    idempotency_key: str


class Command(Model):
    request: Request
    source: Snapshot
    digest: str


class Receipt(Model):
    digest: str
    work_id: str


class Result(Model):
    state: Literal["not_connected", "unknown", "confirmed"]
    work_id: str | None = None


class ImprovementWorkRecord(Model):
    work_id: str
    tenant_id: str
    module: Literal["M10", "M13", "M06", "M14"]
    owner_id: str
    selection: Selection
    baseline_value: str
    baseline_numerator: str
    baseline_denominator: str
    unit: Literal["ratio", "minutes", "TWD"]
    metric_version: str
    source_version: str
    rule_versions: tuple[str, ...]
    target: str
    observe_from: str
    observe_until: str
    status: Literal["open", "in_progress", "completed", "cancelled"] = "completed"


class ComparisonRequest(Model):
    work_id: str = Field(max_length=200)
    as_of: str | None = None


class ComparisonResult(Model):
    state: Literal["not_connected", "comparable", "immature", "not_comparable"]
    comparable: bool
    work_id: str
    metric: str | None = None
    unit: str | None = None
    as_of: str | None = None
    baseline_value: str | None = None
    followup_value: str | None = None
    delta: str | None = None
    target: str | None = None
    target_met: bool | None = None
    policy_state: str | None = None
    reasons: tuple[str, ...] = ()


class DataGapRequest(Model):
    scope: Literal["metric", "economics"]
    metric: str | None = Field(default=None, max_length=120)
    start: str
    end: str
    as_of: str
    module: Literal["M02", "M06", "M10", "M13", "M14"]
    owner_id: str
    gap_summary: str = Field(max_length=1000)
    expected_version: int = Field(ge=0)
    idempotency_key: str


class DataGapCommand(Model):
    request: DataGapRequest
    gaps: tuple[str, ...]
    metric_version: str
    digest: str


class CommandPort(Protocol):
    """Both methods authorize the principal and assignee in the target tenant.

    Lookup returns None only for definitive absence. Raise TimeoutError for
    uncertainty, PlatformError for denial, version conflict or key mismatch.
    Execute must atomically deduplicate, write, audit and enqueue the outbox.
    """

    def lookup(self, principal: Principal, command: Command) -> Receipt | None: ...
    def execute(self, principal: Principal, command: Command) -> Receipt: ...


class ImprovementWorkPort(Protocol):
    """Read-only lookup of a previously confirmed improvement work item."""

    def read(self, principal: Principal, work_id: str) -> ImprovementWorkRecord | None: ...


class DataGapCommandPort(Protocol):
    """Authorizes and records a data-gap remediation task in the owner module."""

    def lookup(self, principal: Principal, command: DataGapCommand) -> Receipt | None: ...
    def execute(self, principal: Principal, command: DataGapCommand) -> Receipt: ...


def _digest(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _invalid():
    return PlatformError(422, "IMPROVEMENT_INVALID", "請確認問題、責任、措施、目標與觀察期間。")


def _stale():
    return PlatformError(409, "IMPROVEMENT_SOURCE_CHANGED", "請重新核對來源與成熟樣本。")


class ImprovementHandoff:
    def __init__(
        self,
        analytics: AnalyticsService,
        ports: dict[str, CommandPort] | None = None,
        *,
        work_port: ImprovementWorkPort | None = None,
    ):
        self.analytics = analytics
        self.ports = dict(ports or {})
        self.work_port = work_port

    def preview(self, principal: Principal, selection: dict) -> Snapshot:
        try:
            selected = Selection.model_validate(selection)
        except ValidationError as exc:
            raise _invalid() from exc
        definition = ALL_BY_ID.get(selected.metric)
        if definition is None:
            raise _invalid()
        if definition.grouped:
            if selected.group is None or not selected.group.strip():
                raise _invalid()
        elif selected.group is not None:
            raise _invalid()

        args = selected.start, selected.end, "module_data", selected.as_of
        overview = self.analytics.view(principal, *args)
        metric = next((m for m in overview["metrics"] if m["id"] == selected.metric), None)
        if metric is None:
            raise _stale()
        if not metric["can_drill"]:
            raise PlatformError(403, "IMPROVEMENT_SOURCE_DENIED")
        if definition.grouped:
            target = next((g for g in metric["groups"] if g["key"] == selected.group), None)
        else:
            if metric["groups"]:
                raise _stale()
            target = metric
        if (overview["period"]["as_of"] != selected.as_of or not target
                or target["state"] != "complete" or not metric["source_version"]):
            raise _stale()

        rows = {}
        offset = 0
        while True:
            page = self.analytics.records(principal, selected.metric, *args, selected.group, offset, 100)
            if (page["gaps"] or page["total"] != target["observations"]
                    or page["source_version"] != metric["source_version"]
                    or any(page[k] != overview[k] for k in ("period", "mode", "metric_version"))):
                raise _stale()
            for row in page["records"]:
                if (row["state"] != "observed" or row["group"] != selected.group
                        or not row["id"].strip() or row["id"] in rows):
                    raise _stale()
                rows[row["id"]] = row
            offset = page["next_offset"]
            if offset is None:
                break
        if len(rows) != target["observations"] or selected.record_id not in rows:
            raise _stale()
        for field in ("numerator", "denominator"):
            if decimal_wire(sum(Decimal(r[field]) for r in rows.values())) != target[field]:
                raise _stale()

        # Bind the entire cohort/metric, but forward only selected evidence without navigation links.
        evidence = tuple(Reference(**{k: ref[k] for k in Reference.model_fields})
                         for ref in rows[selected.record_id]["sources"])
        if selected.metric == "service_cost_per_customer":
            if (selected.group not in CHAINS or selected.record_id != selected.group
                    or not any(ref.module == "M14" and ref.resource == "active_contract_service"
                               and ref.version == metric["source_version"] for ref in evidence)):
                raise _stale()
            rules = {overview["metric_version"]}  # computation rule, separate from statement version
        elif selected.metric in M10_COHORT_METRICS:
            rules = set()
            for row in rows.values():
                versions = {ref["version"] for ref in row["sources"]
                            if ref["module"] == "M10" and ref["resource"] == "source_generation"}
                if len(versions) != 1:
                    raise _stale()
                rules.update(versions)
            if len(rules) != 1:
                raise _stale()
        elif selected.metric == "retention_rate":
            if not all(any(ref["module"] == "M02" and ref["resource"] == "entitlement" for ref in row["sources"])
                       for row in rows.values()):
                raise _stale()
            rules = {overview["metric_version"]}
        elif selected.metric == "research_basis_completeness":
            for row in rows.values():
                pairs = {(ref["module"], ref["resource"]) for ref in row["sources"]}
                if not {("M05", "decision_event"), ("M07", "report_version"), ("M08", "publication")} <= pairs:
                    raise _stale()
            rules = {overview["metric_version"]}
        elif selected.metric == "automatic_reconciliation_rate":
            for row in rows.values():
                if not any(ref["module"] == "M14" and ref["resource"] == "settlement_import" for ref in row["sources"]):
                    raise _stale()
            rules = {overview["metric_version"]}
        elif selected.metric in M13_QUALITY_METRICS:
            for row in rows.values():
                if not any(ref["module"] == "M13" and ref["resource"] == "service_case" for ref in row["sources"]):
                    raise _stale()
                if selected.metric == "obligation_completion_rate" and Decimal(row["numerator"]) > 0:
                    if not any(ref["module"] == "M13" and ref["resource"] == "service_fulfillment" for ref in row["sources"]):
                        raise _stale()
            rules = {overview["metric_version"]}
        else:
            raise _invalid()

        data = dict(selection=selected.model_dump(), metric_version=overview["metric_version"],
                    source_version=metric["source_version"], rule_versions=tuple(sorted(rules)),
                    value=target["value"], unit=metric["unit"], numerator=target["numerator"],
                    denominator=target["denominator"], evidence=tuple(ref.model_dump() for ref in evidence))
        fingerprint = _digest(dict(data, tenant=str(principal.tenant_id), actor=str(principal.actor_id), rows=rows))
        return Snapshot(**data, fingerprint=fingerprint)

    def submit(self, principal: Principal, payload: dict) -> Result:
        try:
            request = Request.model_validate(payload)
            start, end = date.fromisoformat(request.observe_from), date.fromisoformat(request.observe_until)
            owner = UUID(request.owner_id)
        except ValueError as exc:
            raise _invalid() from exc
        if (OWNERS[request.selection.metric] != request.module or not owner.int or str(owner) != request.owner_id
                or not request.problem.strip() or not request.measure.strip()
                or not IDEMPOTENCY_PATTERN.fullmatch(request.idempotency_key)
                or start.isoformat() != request.observe_from or end.isoformat() != request.observe_until
                or start >= end or request.observe_from < request.selection.end):
            raise _invalid()
        source = self.preview(principal, request.selection.model_dump())
        if source.fingerprint != request.fingerprint:
            raise _stale()
        cutoff = datetime.fromisoformat(source.selection.as_of).astimezone(TAIPEI).date()
        if start <= cutoff or (source.unit == "ratio" and Decimal(request.target) > 1):
            raise _invalid()
        port = self.ports.get(request.module)
        if port is None:
            return Result(state="not_connected")
        command = Command(request=request, source=source, digest=_digest(request.model_dump()))
        try:
            receipt = port.lookup(principal, command)
            if receipt is None:
                receipt = port.execute(principal, command)
        except (TimeoutError, ConnectionError):
            return Result(state="unknown")
        if not isinstance(receipt, Receipt) or receipt.digest != command.digest or not receipt.work_id.strip():
            return Result(state="unknown")
        return Result(state="confirmed", work_id=receipt.work_id)

    def compare(self, principal: Principal, payload: dict) -> ComparisonResult:
        try:
            req = ComparisonRequest.model_validate(payload)
        except ValidationError as exc:
            raise _invalid() from exc
        if not principal.enabled or principal.actor_type != "human":
            raise PlatformError(403, "ANALYTICS_ACCESS_DENIED", "目前身分無權查看此經營分析資料。")
        if self.work_port is None:
            return ComparisonResult(
                state="not_connected", comparable=False, work_id=req.work_id,
                reasons=("改善工作讀取介面尚未接通。",),
            )
        work = self.work_port.read(principal, req.work_id)
        if work is None or work.tenant_id != str(principal.tenant_id):
            raise PlatformError(404, "IMPROVEMENT_WORK_NOT_FOUND", "找不到指定的改善工作。")
        definition = ALL_BY_ID.get(work.selection.metric)
        if definition is None or not principal.roles & definition.detail_roles:
            raise PlatformError(403, "IMPROVEMENT_SOURCE_DENIED", "目前身分無權比較此改善工作。")

        observe_until = date.fromisoformat(work.observe_until)
        baseline_overview = self.analytics.view(
            principal, work.selection.start, work.selection.end, "module_data", req.as_of,
        )
        as_of_str = baseline_overview["period"]["as_of"]
        as_of_day = datetime.fromisoformat(as_of_str.replace("Z", "+00:00")).astimezone(TAIPEI).date()
        if as_of_day < observe_until:
            return ComparisonResult(
                state="immature", comparable=False, work_id=work.work_id,
                metric=work.selection.metric, unit=work.unit, as_of=as_of_str,
                baseline_value=work.baseline_value, target=work.target,
                reasons=("改善觀察期尚未結束，僅供觀察、不可比較。",),
            )

        followup_overview = self.analytics.view(
            principal, work.observe_from, work.observe_until, "module_data", as_of_str,
        )
        base_metric = next((m for m in baseline_overview["metrics"] if m["id"] == work.selection.metric), None)
        follow_metric = next((m for m in followup_overview["metrics"] if m["id"] == work.selection.metric), None)
        reasons: list[str] = []
        policy_state: str | None = None
        if base_metric is None or follow_metric is None:
            reasons.append("目前口徑未涵蓋此指標。")
        else:
            if baseline_overview["metric_version"] != work.metric_version or followup_overview["metric_version"] != work.metric_version:
                reasons.append("指標口徑版本已變更，不可直接比較。")
            if not base_metric["source_version"] or not follow_metric["source_version"]:
                reasons.append("缺少來源版本，不可比較。")
            if definition.grouped:
                base_node = next((g for g in base_metric["groups"] if g["key"] == work.selection.group), None)
                follow_node = next((g for g in follow_metric["groups"] if g["key"] == work.selection.group), None)
            else:
                base_node, follow_node = base_metric, follow_metric
            if not base_node or base_node["state"] != "complete" or base_node["gaps"]:
                reasons.append("基準期資料不完整或尚未成熟，不可比較。")
            if not follow_node or follow_node["state"] != "complete" or follow_node["gaps"]:
                reasons.append("觀察期資料不完整或尚未成熟，不可比較。")
            if work.selection.metric == "service_cost_per_customer":
                econ = self.analytics.economics(principal, work.observe_from, work.observe_until, "module_data", as_of_str)
                policy_state = econ["policy_state"]
                if policy_state != "approved":
                    reasons.append("成本分攤政策尚未核定，不可比較。")
        if reasons:
            return ComparisonResult(
                state="not_comparable", comparable=False, work_id=work.work_id,
                metric=work.selection.metric, unit=work.unit, as_of=as_of_str,
                baseline_value=work.baseline_value, target=work.target,
                policy_state=policy_state, reasons=tuple(reasons),
            )
        base_val = Decimal(base_node["value"])
        follow_val = Decimal(follow_node["value"])
        delta = follow_val - base_val
        target_dec = Decimal(work.target)
        target_met = follow_val >= target_dec if work.unit == "ratio" else follow_val <= target_dec
        return ComparisonResult(
            state="comparable", comparable=True, work_id=work.work_id,
            metric=work.selection.metric, unit=work.unit, as_of=as_of_str,
            baseline_value=decimal_wire(base_val), followup_value=decimal_wire(follow_val),
            delta=decimal_wire(delta), target=decimal_wire(target_dec),
            target_met=target_met, policy_state=policy_state, reasons=(),
        )


class DataGapHandoff:
    """Dispatches remediation work when an analytics metric or economics view has gaps."""

    def __init__(self, analytics: AnalyticsService, ports: dict[str, DataGapCommandPort] | None = None):
        self.analytics = analytics
        self.ports = dict(ports or {})

    def dispatch(self, principal: Principal, payload: dict) -> Result:
        try:
            request = DataGapRequest.model_validate(payload)
            owner = UUID(request.owner_id)
        except ValueError as exc:
            raise PlatformError(422, "DATA_GAP_INVALID", "請確認資料缺口派工欄位。") from exc
        if (not owner.int or str(owner) != request.owner_id
                or not request.gap_summary.strip()
                or not IDEMPOTENCY_PATTERN.fullmatch(request.idempotency_key)):
            raise PlatformError(422, "DATA_GAP_INVALID", "請確認資料缺口派工欄位。")
        if request.scope == "metric":
            if not request.metric or request.metric not in ALL_BY_ID:
                raise PlatformError(422, "DATA_GAP_INVALID", "請指定有效的缺口指標。")
            overview = self.analytics.view(principal, request.start, request.end, "module_data", request.as_of)
            metric = next((m for m in overview["metrics"] if m["id"] == request.metric), None)
            if metric is None or metric["state"] == "restricted":
                raise PlatformError(403, "DATA_GAP_ACCESS_DENIED", "目前身分無權派工此指標缺口。")
            gaps = list(metric["gaps"])
            if metric["state"] == "unavailable" and not gaps:
                gaps.append("指標來源尚未齊備。")
            if metric["state"] != "unavailable" and not gaps:
                raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前指標沒有待補資料缺口。")
            metric_version = overview["metric_version"]
        else:
            if request.metric is not None:
                raise PlatformError(422, "DATA_GAP_INVALID", "成本缺口派工不得指定單一指標。")
            econ = self.analytics.economics(principal, request.start, request.end, "module_data", request.as_of)
            gaps = list(econ["gaps"])
            if econ["state"] == "complete" and not gaps:
                raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前期間沒有待補財務或成本缺口。")
            metric_version = econ["metric_version"]
        port = self.ports.get(request.module)
        if port is None:
            return Result(state="not_connected")
        command = DataGapCommand(
            request=request, gaps=tuple(gaps), metric_version=metric_version,
            digest=_digest(request.model_dump()),
        )
        try:
            receipt = port.lookup(principal, command)
            if receipt is None:
                receipt = port.execute(principal, command)
        except (TimeoutError, ConnectionError):
            return Result(state="unknown")
        if not isinstance(receipt, Receipt) or receipt.digest != command.digest or not receipt.work_id.strip():
            return Result(state="unknown")
        return Result(state="confirmed", work_id=receipt.work_id)
