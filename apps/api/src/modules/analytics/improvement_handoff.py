"""UC-21-H/04. Read through AnalyticsService, delegate all writes to the owner."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal, Protocol
from uuid import UUID

from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import PlatformError, Principal
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .domain import ALL_BY_ID, CHAINS, ECON_ROLES, TAIPEI, Period, decimal_wire, is_valid_evidence_version, local_date_time, wire
from .service import AnalyticsService, _parse_filters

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
    source: str | None = Field(default=None, max_length=160, exclude_if=lambda v: v is None)
    service: str | None = Field(default=None, max_length=160, exclude_if=lambda v: v is None)
    rule_version: str | None = Field(default=None, max_length=160, exclude_if=lambda v: v is None)

    def filters(self):
        return dict(source=self.source, service=self.service, rule_version=self.rule_version)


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
    population_digest: str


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
    source: Snapshot | None = None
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
    population_digest: str | None = None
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


class Quality(Model):
    group: str | None
    metric: str
    source_version: str
    value: str
    numerator: str
    denominator: str


class Accounting(Model):
    policy_state: str
    currency: str | None
    recognized: str | None
    collected: str | None
    refunded: str | None
    commission_paid: str | None
    direct_cost: str | None
    shared_cost: str | None
    total_cost: str | None
    contribution: str | None
    statement_version: str | None
    evidence_digest: str
    gaps: tuple[str, ...]


class ComparisonPeriod(Model):
    start: str
    end: str
    as_of: str
    group: str | None
    metric_version: str
    source_version: str
    rule_versions: tuple[str, ...]
    record_ids: tuple[str, ...]
    population_digest: str
    numerator: str
    denominator: str
    accounting: Accounting | None
    quality: tuple[Quality, ...]


class ComparisonResult(Model):
    selection: Selection | None = None
    baseline: ComparisonPeriod | None = None
    followup: ComparisonPeriod | None = None
    contribution_delta: str | None = None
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
    scope: Literal["metric", "economics", "customer_results", "forecast"]
    metric: str | None = Field(default=None, max_length=120)
    group: str | None = Field(default=None, max_length=200)
    source: str | None = Field(default=None, max_length=160)
    service: str | None = Field(default=None, max_length=160)
    rule_version: str | None = Field(default=None, max_length=160)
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


def _result(receipt, digest):
    if not isinstance(receipt, Receipt) or receipt.digest != digest or not receipt.work_id.strip():
        return Result(state="unknown")
    return Result(state="confirmed", work_id=receipt.work_id)


def _invalid():
    return PlatformError(422, "IMPROVEMENT_INVALID", "請確認問題、責任、措施、目標與觀察期間。")


def _stale():
    return PlatformError(409, "IMPROVEMENT_SOURCE_CHANGED", "請重新核對來源與成熟樣本。")


def _improvement_source_roles(metric_id: str) -> frozenset[str]:
    definition = ALL_BY_ID.get(metric_id)
    if definition is None:
        return frozenset()
    if metric_id == "service_cost_per_customer":
        return definition.detail_roles & ECON_ROLES
    return definition.detail_roles


def can_access_improvements(principal: Principal, modules=None) -> bool:
    return principal.enabled and principal.actor_type == "human" and any(
        principal.roles & _improvement_source_roles(metric)
        for metric, owner in OWNERS.items() if modules is None or owner in modules
    )


def read_authorized_work(port: ImprovementWorkPort, principal: Principal, work_id: str) -> ImprovementWorkRecord:
    if not can_access_improvements(principal):
        raise PlatformError(403, "IMPROVEMENT_SOURCE_DENIED")
    work = port.read(principal, work_id)
    if (not isinstance(work, ImprovementWorkRecord) or work.tenant_id != str(principal.tenant_id)
            or work.work_id != work_id):
        raise PlatformError(404, "IMPROVEMENT_WORK_NOT_FOUND", "找不到指定的改善工作。")
    if not principal.roles & _improvement_source_roles(work.selection.metric):
        raise PlatformError(403, "IMPROVEMENT_SOURCE_DENIED", "目前身分無權比較此改善工作。")
    return work


_MONTH_RE = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$")


def _comparable_group_signature(metric_id: str, group_key: str) -> tuple[str, ...] | None:
    if not isinstance(group_key, str) or not group_key.strip():
        return None
    if metric_id in {"same_source_upgrade_rate", "rule_conversion_rate"}:
        parts = group_key.split("／")
        if len(parts) == 6 and all(p.strip() for p in parts) and _MONTH_RE.fullmatch(parts[3]):
            return (parts[0], parts[1], parts[2], parts[4], parts[5])
        return None
    if metric_id == "renewal_rate":
        parts = group_key.split("／")
        if len(parts) == 3 and all(p.strip() for p in parts) and _MONTH_RE.fullmatch(parts[1]) and parts[2].startswith("S05@"):
            return (parts[0], parts[2])
        return None
    if metric_id == "retention_rate":
        parts = group_key.split("／")
        if len(parts) == 3 and all(p.strip() for p in parts) and _MONTH_RE.fullmatch(parts[1]) and parts[2].startswith("retention-"):
            return (parts[0], parts[2])
        return None
    if metric_id == "service_cost_per_customer":
        return (group_key,) if group_key in CHAINS else None
    return (group_key,)


def _periods_comparable(b_start: date, b_end: date, f_start: date, f_end: date) -> bool:
    if (b_end - b_start) == (f_end - f_start):
        return True
    if all(d.day == 1 for d in (b_start, b_end, f_start, f_end)):
        b_months = (b_end.year * 12 + b_end.month) - (b_start.year * 12 + b_start.month)
        f_months = (f_end.year * 12 + f_end.month) - (f_start.year * 12 + f_start.month)
        return b_months == f_months
    return False


def _parse_decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        dec = Decimal(value)
    except (InvalidOperation, TypeError):
        return None
    return dec if dec.is_finite() else None


_TARGET_PATTERN = re.compile(r"^[0-9]{1,18}(\.[0-9]{1,6})?$")


def _parse_valid_target(value: str | None, unit: str) -> Decimal | None:
    if not isinstance(value, str) or not _TARGET_PATTERN.fullmatch(value):
        return None
    dec = _parse_decimal(value)
    if dec is None or dec < 0:
        return None
    if unit == "ratio" and dec > 1:
        return None
    return dec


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

    def _population(self, principal, selected, overview, metric, target, group, period, record_id=None):
        metric_id = selected.metric
        args = period.start.isoformat(), period.end.isoformat(), "module_data", wire(period.as_of)
        if (overview["period"] != period.view() or overview["mode"] != "module_data"
                or target["state"] != "complete" or target["pending"] or target["gaps"]
                or not metric["can_drill"] or not is_valid_evidence_version(metric["source_version"])):
            raise _stale()
        rows = {}
        offset = 0
        while True:
            page = self.analytics.records(principal, metric_id, *args, group, offset, 100, **selected.filters())
            if (page["metric"] != metric_id or page["gaps"] or page["total"] != target["observations"]
                    or page["source_version"] != metric["source_version"]
                    or any(page[k] != overview[k] for k in ("period", "mode", "metric_version"))):
                raise _stale()
            for row in page["records"]:
                if (not period.contains(datetime.fromisoformat(row["at"])) or row["state"] != "observed" or row["group"] != group
                        or not row["id"].strip() or row["id"] in rows):
                    raise _stale()
                if not row["sources"] or any(not is_valid_evidence_version(ref["version"]) for ref in row["sources"]):
                    raise _stale()
                rows[row["id"]] = row
            if page["next_offset"] is not None and (
                not page["records"] or page["next_offset"] != len(rows) or len(rows) >= page["total"]
            ):
                raise _stale()
            offset = page["next_offset"]
            if offset is None:
                break
        if len(rows) != target["observations"] or not rows or (record_id is not None and record_id not in rows):
            raise _stale()
        for field in ("numerator", "denominator"):
            if decimal_wire(sum(Decimal(r[field]) for r in rows.values())) != target[field]:
                raise _stale()

        # Bind the entire cohort/metric, but forward only selected evidence without navigation links.
        evidence = tuple(Reference(**{k: ref[k] for k in Reference.model_fields})
                         for ref in rows[record_id or next(iter(rows))]["sources"])
        if metric_id == "service_cost_per_customer":
            if (group not in CHAINS or set(rows) != {group}
                    or not any(ref.module == "M14" and ref.resource == "active_contract_service"
                               and ref.version == metric["source_version"] for ref in evidence)):
                raise _stale()
            rules = {overview["metric_version"]}  # computation rule, separate from statement version
        elif metric_id in M10_COHORT_METRICS:
            rules = set()
            renewal = metric_id == "renewal_rate"
            published_renewal = renewal and self.analytics.policy.contract_profile == "v4_published"
            if _comparable_group_signature(metric_id, group) is None:
                raise _stale()
            parts = group.split("／")
            for row in rows.values():
                at = datetime.fromisoformat(row["at"])
                if parts[1 if renewal else 3] != at.astimezone(TAIPEI).strftime("%Y-%m"):
                    raise _stale()
                generations = [ref for ref in row["sources"]
                               if ref["module"] == "M10" and ref["resource"] == "source_generation"]
                if not generations:
                    raise _stale()
                if renewal:
                    # S05 decisions may precede expiry. The effective rule revision is
                    # distinct from the generation's historical rule number.
                    prefix = parts[2]
                    decisions = {f"S05@{ref['version']}" for ref in row["sources"]
                                 if ref["module"] == "M10" and ref["resource"] == "source_decision"}
                    if prefix not in decisions or not any(
                        ref["module"] == "M02" and ref["resource"] == "expiring_entitlement"
                        and ref["id"] == row["id"] and datetime.fromisoformat(ref["at"]) == at
                        for ref in row["sources"]
                    ):
                        raise _stale()
                    if published_renewal:
                        # Published records expose the run number, not the revision.
                        rules.update(ref["version"] for ref in generations)
                        continue
                    revisions = [ref for ref in row["sources"]
                                 if ref["module"] == "M10" and ref["resource"] == "source_rule"]
                    if len(revisions) != 1 or revisions[0]["id"] != prefix or datetime.fromisoformat(revisions[0]["at"]) > at:
                        raise _stale()
                    versions = {revisions[0]["version"]}
                else:
                    if any(datetime.fromisoformat(ref["at"]) != at for ref in generations):
                        raise _stale()
                    versions = {ref["version"] for ref in generations}
                    prefix = f"{parts[0]}@{parts[2]}"
                if len(versions) != 1 or not next(iter(versions)).startswith(prefix + "."):
                    raise _stale()
                rules.update(versions)
            if len(rules) != 1 or (not published_renewal and selected.rule_version and selected.rule_version not in rules):
                raise _stale()
        elif metric_id == "retention_rate":
            if not all(any(ref["module"] == "M02" and ref["resource"] == "entitlement" for ref in row["sources"])
                       for row in rows.values()):
                raise _stale()
            rules = {overview["metric_version"]}
        elif metric_id == "research_basis_completeness":
            for row in rows.values():
                pairs = {(ref["module"], ref["resource"]) for ref in row["sources"]}
                if not {("M05", "decision_event"), ("M07", "report_version"), ("M08", "publication")} <= pairs:
                    raise _stale()
            rules = {overview["metric_version"]}
        elif metric_id == "automatic_reconciliation_rate":
            for row in rows.values():
                if not any(ref["module"] == "M14" and ref["resource"] == "settlement_import" for ref in row["sources"]):
                    raise _stale()
            rules = {overview["metric_version"]}
        elif metric_id in M13_QUALITY_METRICS:
            for row in rows.values():
                if not any(ref["module"] == "M13" and ref["resource"] == "service_case" for ref in row["sources"]):
                    raise _stale()
                if metric_id == "obligation_completion_rate" and Decimal(row["numerator"]) > 0:
                    if not any(ref["module"] == "M13" and ref["resource"] == "service_fulfillment" for ref in row["sources"]):
                        raise _stale()
            rules = {overview["metric_version"]}
        else:
            raise _invalid()

        # Navigation links depend on the current reader, not on population membership.
        material = {key: {**row, "sources": [
            {k: ref[k] for k in Reference.model_fields} for ref in row["sources"]
        ]} for key, row in rows.items()}
        digest = _digest(dict(tenant=str(principal.tenant_id), metric=metric_id, group=group,
                              filters=selected.filters(), period=period.view(), record_id=record_id,
                              metric_version=overview["metric_version"], source_version=metric["source_version"],
                              rows=material))
        return tuple(sorted(rows)), tuple(sorted(rules)), evidence, digest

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
        if (not principal.enabled or principal.actor_type != "human"
                or not (principal.roles & _improvement_source_roles(selected.metric))):
            raise PlatformError(403, "IMPROVEMENT_SOURCE_DENIED")

        args = selected.start, selected.end, "module_data", selected.as_of
        overview = self.analytics.view(principal, *args, **selected.filters())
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

        period = Period.parse(selected.start, selected.end, selected.as_of, self.analytics.clock())
        _, rules, evidence, population_digest = self._population(
            principal, selected, overview, metric, target, selected.group, period, selected.record_id,
        )
        data = dict(selection=selected.model_dump(), population_digest=population_digest, metric_version=overview["metric_version"],
                    source_version=metric["source_version"], rule_versions=rules,
                    value=target["value"], unit=metric["unit"], numerator=target["numerator"],
                    denominator=target["denominator"], evidence=tuple(ref.model_dump() for ref in evidence))
        fingerprint = _digest(dict(data, tenant=str(principal.tenant_id), actor=str(principal.actor_id)))
        return Snapshot(**data, fingerprint=fingerprint)

    def submit(self, principal: Principal, payload: dict, *, lookup_only: bool = False) -> Result:
        try:
            request = Request.model_validate(payload)
            start, end = date.fromisoformat(request.observe_from), date.fromisoformat(request.observe_until)
            owner = UUID(request.owner_id)
            as_of_dt = datetime.fromisoformat(request.selection.as_of.replace("Z", "+00:00"))
            if as_of_dt.tzinfo is None:
                raise ValueError("naive as_of")
            cutoff = as_of_dt.astimezone(TAIPEI).date()
        except (ValueError, OverflowError) as exc:
            raise _invalid() from exc
        definition = ALL_BY_ID.get(request.selection.metric)
        if (definition is None or OWNERS[request.selection.metric] != request.module
                or not owner.int or str(owner) != request.owner_id
                or not request.problem.strip() or not request.measure.strip()
                or not IDEMPOTENCY_PATTERN.fullmatch(request.idempotency_key)
                or start.isoformat() != request.observe_from or end.isoformat() != request.observe_until
                or start >= end or request.observe_from < request.selection.end
                or start <= cutoff or (definition.unit == "ratio" and Decimal(request.target) > 1)):
            raise _invalid()
        if (not principal.enabled or principal.actor_type != "human"
                or not (principal.roles & _improvement_source_roles(request.selection.metric))):
            raise PlatformError(403, "IMPROVEMENT_SOURCE_DENIED")
        observe_too_long = (end - start) > timedelta(days=366)
        port = self.ports.get(request.module)
        digest = _digest(request.model_dump())
        def checked_source():
            if observe_too_long:
                raise _invalid()
            source = self.preview(principal, request.selection.model_dump())
            if source.fingerprint != request.fingerprint:
                raise _stale()
            return source

        # Published v4 rejects stale new submissions before contacting the owner.
        source = checked_source() if not lookup_only and self.analytics.policy.contract_profile == "v4_published" else None
        if port is None:
            if source is None and not lookup_only:
                checked_source()
            return Result(state="not_connected")
        try:
            receipt = port.lookup(principal, Command(request=request, source=source, digest=digest))
        except (TimeoutError, ConnectionError):
            return Result(state="unknown")
        if receipt is not None or lookup_only:
            return _result(receipt, digest)
        command = Command(request=request, source=source or checked_source(), digest=digest)
        try:
            receipt = port.execute(principal, command)
        except (TimeoutError, ConnectionError):
            return Result(state="unknown")
        return _result(receipt, digest)

    def _period_evidence(self, principal, selected, overview, period, group, metric, node, record_id=None):
        ids, rules, _, digest = self._population(
            principal, selected, overview, metric, node, group, period, record_id,
        )
        quality = []
        for item in overview["metrics"]:
            if item["id"] not in M13_QUALITY_METRICS | {"retention_rate"} or not is_valid_evidence_version(item["source_version"]):
                continue
            for summary in item["groups"] or [item]:
                if summary["state"] == "complete" and not summary["pending"] and not summary["gaps"]:
                    quality.append(Quality(metric=item["id"], group=summary.get("key"),
                                           source_version=item["source_version"], value=summary["value"],
                                           numerator=summary["numerator"], denominator=summary["denominator"]))

        accounting = None
        documents = set()
        if principal.roles & ECON_ROLES:
            econ, statement, business_times = self.analytics.economics_snapshot(
                principal, period.start.isoformat(), period.end.isoformat(), "module_data", wire(period.as_of),
            )
            if any(econ[k] != overview[k] for k in ("period", "mode", "metric_version")):
                raise _stale()
            cost = next(m for m in overview["metrics"] if m["id"] == "service_cost_per_customer")
            if statement and statement != cost["source_version"]:
                raise _stale()
            entries = (*econ["entries"], *econ["allocations"])
            if len(business_times) != len(entries):
                raise _stale()
            for entry, business_at in zip(entries, business_times):
                ref = entry["source"]
                ref_at = datetime.fromisoformat(ref["at"])
                if (not is_valid_evidence_version(ref["version"])
                        or not period.contains(business_at)
                        or ref_at.tzinfo is None or ref_at > period.as_of):
                    raise _stale()
                documents.add((ref["module"], ref["resource"], ref["id"]))
            if selected.metric == "service_cost_per_customer":
                chain = next((row for row in econ["chains"] if row["id"] == group), None)
                if not chain or chain["total_cost"] != node["numerator"] or econ["currency"] != "TWD":
                    raise _stale()
            flows = econ["consolidated"]
            gaps = list(econ["gaps"])
            if econ["policy_state"] != "approved":
                gaps.append("成本分攤政策尚未核定。")
            if not is_valid_evidence_version(statement):
                gaps.append("缺少成本清冊版本。")
            if flows["refunded"] is None:
                gaps.append("退款來源不完整。")
            if flows["commission_paid"] is None:
                gaps.append("佣金成本來源不完整。")
            classified = econ["policy_state"] == "approved" and is_valid_evidence_version(statement)
            accounting = Accounting(
                policy_state=econ["policy_state"], currency=econ["currency"],
                recognized=flows["recognized"], collected=flows["collected"], refunded=flows["refunded"],
                commission_paid=flows["commission_paid"], direct_cost=econ.get("direct_cost") if classified else None,
                shared_cost=econ.get("shared_cost") if classified else None,
                total_cost=econ["total_cost"] if classified else None,
                contribution=econ["contribution"] if econ["state"] == "complete" and not gaps else None,
                statement_version=statement, gaps=tuple(gaps),
                evidence_digest=_digest(dict(tenant=str(principal.tenant_id), period=econ["period"],
                                             version=statement, metric_version=econ["metric_version"],
                                             entries=econ["entries"], allocations=econ["allocations"])),
            )
        return ComparisonPeriod(
            start=period.start.isoformat(), end=period.end.isoformat(), as_of=wire(period.as_of),
            group=group, metric_version=overview["metric_version"], source_version=metric["source_version"],
            rule_versions=rules, record_ids=ids, population_digest=digest, numerator=node["numerator"],
            denominator=node["denominator"], accounting=accounting, quality=tuple(quality),
        ), documents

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
        work = read_authorized_work(self.work_port, principal, req.work_id)
        definition = ALL_BY_ID[work.selection.metric]

        try:
            base_start = date.fromisoformat(work.selection.start)
            base_end = date.fromisoformat(work.selection.end)
            obs_from = date.fromisoformat(work.observe_from)
            obs_until = date.fromisoformat(work.observe_until)
            work_as_of_dt = datetime.fromisoformat(work.selection.as_of.replace("Z", "+00:00"))
            if work_as_of_dt.tzinfo is None:
                raise ValueError("naive work as_of")
            work_cutoff = work_as_of_dt.astimezone(TAIPEI).date()
        except (ValueError, OverflowError):
            return ComparisonResult(
                state="not_comparable", comparable=False, work_id=req.work_id,
                metric=work.selection.metric, unit=work.unit, as_of=req.as_of,
                baseline_value=work.baseline_value, target=work.target,
                reasons=("改善工作期間或快照時間格式無效，不可比較。",),
            )

        period = Period.parse(work.observe_from, work.observe_until, req.as_of, self.analytics.clock())
        as_of_dt = period.as_of
        as_of_str = wire(as_of_dt)
        early_reasons: list[str] = []
        if work.status == "cancelled":
            early_reasons.append("改善工作已取消，不可宣告改善成敗。")
        target_dec = _parse_valid_target(work.target, definition.unit)
        if target_dec is None:
            early_reasons.append("改善工作目標值格式無效或超出指標合理範圍，不可比較。")
        if (base_start >= base_end or obs_from >= obs_until or obs_from < base_end
                or obs_from <= work_cutoff
                or work_as_of_dt < local_date_time(base_end) or as_of_dt < work_as_of_dt):
            early_reasons.append("基準期或觀察期期間與快照時間無效、倒置或未結束，不可比較。")
        if as_of_dt < local_date_time(obs_until):
            if early_reasons:
                return ComparisonResult(
                    state="not_comparable", comparable=False, work_id=work.work_id,
                    metric=work.selection.metric, unit=work.unit, as_of=as_of_str,
                    baseline_value=work.baseline_value, target=work.target,
                    reasons=tuple(early_reasons),
                )
            return ComparisonResult(
                state="immature", comparable=False, work_id=work.work_id,
                metric=work.selection.metric, unit=work.unit, as_of=as_of_str,
                baseline_value=work.baseline_value, target=work.target,
                reasons=("改善觀察期尚未結束，僅供觀察、不可比較。",),
            )

        reasons: list[str] = list(early_reasons)
        policy_state: str | None = None
        if OWNERS.get(work.selection.metric) != work.module:
            reasons.append("改善工作責任模組不符，不可比較。")
        if not _periods_comparable(base_start, base_end, obs_from, obs_until):
            reasons.append("基準期與觀察期長度或整月口徑不同，不可比較。")
        if work.unit != definition.unit:
            reasons.append("指標單位與改善工作記錄不符，不可比較。")

        work_base_val = _parse_decimal(work.baseline_value)
        work_base_num = _parse_decimal(work.baseline_numerator)
        work_base_den = _parse_decimal(work.baseline_denominator)
        if None in (work_base_val, work_base_num, work_base_den):
            reasons.append("改善工作缺少有效的基準數值、分子或分母。")

        baseline_overview = self.analytics.view(
            principal, work.selection.start, work.selection.end, "module_data", work.selection.as_of, **work.selection.filters(),
        )
        followup_overview = self.analytics.view(
            principal, work.observe_from, work.observe_until, "module_data", as_of_str, **work.selection.filters(),
        )
        base_metric = next((m for m in baseline_overview["metrics"] if m["id"] == work.selection.metric), None)
        follow_metric = next((m for m in followup_overview["metrics"] if m["id"] == work.selection.metric), None)
        base_node = None
        follow_node = None
        follow_group_key: str | None = None

        if base_metric is None or follow_metric is None:
            reasons.append("目前口徑未涵蓋此指標。")
        else:
            if (baseline_overview["metric_version"] != work.metric_version
                    or followup_overview["metric_version"] != work.metric_version):
                reasons.append("指標或政策口徑版本已變更，不可直接比較。")
            if (not base_metric["source_version"] or not follow_metric["source_version"]
                    or base_metric["source_version"] != work.source_version
                    or follow_metric["source_version"] != work.source_version):
                reasons.append("來源版本與原改善工作不符或缺失，不可比較。")
            if base_metric["unit"] != work.unit or follow_metric["unit"] != work.unit:
                reasons.append("指標單位不一致，不可比較。")

            if definition.grouped:
                if not work.selection.group or not work.selection.group.strip():
                    reasons.append("分層指標缺少基準分層鍵，不可比較。")
                else:
                    base_node = next((g for g in base_metric["groups"] if g["key"] == work.selection.group), None)
                    sig = _comparable_group_signature(work.selection.metric, work.selection.group)
                    matches = [g for g in follow_metric["groups"] if sig is not None and
                               _comparable_group_signature(work.selection.metric, g["key"]) == sig]
                    if len(matches) == 1:
                        follow_node = matches[0]
                        follow_group_key = follow_node["key"]
                    else:
                        reasons.append("觀察期缺少唯一可比維度分層，避免混組，不可比較。")
            else:
                if work.selection.group is not None or base_metric["groups"] or follow_metric["groups"]:
                    reasons.append("未分組指標不得混入分層比較。")
                else:
                    base_node, follow_node = base_metric, follow_metric
                    follow_group_key = None

            if not base_node or base_node["state"] != "complete" or base_node["pending"] != 0 or base_node["gaps"]:
                reasons.append("基準期資料不完整或尚未成熟，不可比較。")
            if not follow_node or follow_node["state"] != "complete" or follow_node["pending"] != 0 or follow_node["gaps"]:
                reasons.append("觀察期資料不完整或尚未成熟，不可比較。")

            if (base_node and base_node["state"] == "complete" and base_node["pending"] == 0
                    and not base_node["gaps"] and base_metric["source_version"]):
                actual_b_val = _parse_decimal(base_node["value"])
                actual_b_num = _parse_decimal(base_node["numerator"])
                actual_b_den = _parse_decimal(base_node["denominator"])
                if (actual_b_val is None or actual_b_num is None or actual_b_den is None
                        or work_base_val != actual_b_val
                        or work_base_num != actual_b_num
                        or work_base_den != actual_b_den):
                    reasons.append("原基準快照數值、分子或分母與改善工作記錄不符，不可比較。")

        baseline = followup = None
        contribution_delta = None
        if not reasons:
            try:
                baseline, baseline_docs = self._period_evidence(
                    principal, work.selection, baseline_overview, Period(base_start, base_end, work_as_of_dt),
                    work.selection.group, base_metric, base_node, work.selection.record_id,
                )
                followup, followup_docs = self._period_evidence(
                    principal, work.selection, followup_overview, period, follow_group_key, follow_metric, follow_node,
                )
                if (baseline_docs & followup_docs or baseline.population_digest != work.population_digest
                        or baseline.rule_versions != work.rule_versions or followup.rule_versions != work.rule_versions):
                    raise _stale()
                if work.selection.metric in M10_COHORT_METRICS and set(baseline.record_ids).intersection(followup.record_ids):
                    raise _stale()
                before, after = baseline.accounting, followup.accounting
                if before and after:
                    policy_state = "approved" if before.policy_state == after.policy_state == "approved" else "TBD"
                    if (before.currency and before.currency == after.currency and before.contribution and after.contribution
                            and before.statement_version == after.statement_version):
                        contribution_delta = decimal_wire(Decimal(after.contribution) - Decimal(before.contribution))
                    if work.selection.metric == "service_cost_per_customer" and (
                        not before.statement_version or not after.statement_version or
                        policy_state != "approved" or before.total_cost is None or after.total_cost is None
                        or not before.currency or before.currency != after.currency
                    ):
                        reasons.append("成本來源不完整或分攤政策尚未核定，不可比較。")
            except PlatformError as exc:
                if exc.status not in (404, 409):
                    raise
                reasons.append("兩期母體、來源或規則版本與原改善工作不符，不可比較。")

        if reasons:
            return ComparisonResult(
                state="not_comparable", comparable=False, work_id=req.work_id,
                metric=work.selection.metric, unit=work.unit, as_of=as_of_str,
                baseline_value=work.baseline_value, target=work.target,
                policy_state=policy_state, reasons=tuple(dict.fromkeys(reasons)),
            )

        base_val = work_base_val
        follow_val = Decimal(follow_node["value"])
        delta = follow_val - base_val
        target_met = follow_val >= target_dec if definition.direction == "higher" else follow_val <= target_dec
        return ComparisonResult(
            state="comparable", comparable=True, work_id=work.work_id,
            selection=work.selection.model_copy(update={"as_of": wire(work_as_of_dt)}),
            baseline=baseline, followup=followup, contribution_delta=contribution_delta,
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

    def dispatch(self, principal: Principal, payload: dict, *, lookup_only: bool = False) -> Result:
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
            definition = ALL_BY_ID[request.metric]
            try:
                source_filter, service_filter, rule_filter = _parse_filters(
                    request.source, request.service, request.rule_version,
                )
            except PlatformError as exc:
                raise PlatformError(422, "DATA_GAP_INVALID", exc.detail) from exc
            if request.group is not None and (
                not definition.grouped or not request.group.strip() or request.group != request.group.strip()
            ):
                raise PlatformError(422, "DATA_GAP_INVALID", "請指定有效的缺口分層鍵。")
            self.analytics._context(principal, definition.detail_roles, request.start, request.end, "module_data", request.as_of)
        else:
            if any(v is not None for v in (
                request.metric, request.group, request.source, request.service, request.rule_version,
            )):
                raise PlatformError(422, "DATA_GAP_INVALID", "財務與子來源缺口派工不得指定單一指標、分層或維度篩選。")
            source_filter = service_filter = rule_filter = None
            self.analytics._context(principal, ECON_ROLES, request.start, request.end, "module_data", request.as_of)

        digest = _digest(request.model_dump())
        port = self.ports.get(request.module)
        if port is not None:
            # Recover any already-accepted receipt by key/digest before checking live gap presence.
            lookup_command = DataGapCommand(
                request=request, gaps=(), metric_version=self.analytics.policy.metric_version(), digest=digest,
            )
            try:
                receipt = port.lookup(principal, lookup_command)
            except (TimeoutError, ConnectionError):
                return Result(state="unknown")
            if receipt is not None or lookup_only:
                return _result(receipt, digest)
        elif lookup_only:
            return Result(state="not_connected")

        if request.scope == "metric":
            overview = self.analytics.view(
                principal, request.start, request.end, "module_data", request.as_of,
                source=source_filter, service=service_filter, rule_version=rule_filter,
            )
            metric = next((m for m in overview["metrics"] if m["id"] == request.metric), None)
            if metric is None or metric["state"] == "restricted":
                raise PlatformError(403, "DATA_GAP_ACCESS_DENIED", "目前身分無權派工此指標缺口。")
            if request.group is not None:
                group_row = next((g for g in metric["groups"] if g["key"] == request.group), None)
                if group_row is None:
                    raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前篩選條件下找不到該分層或沒有待補資料缺口。")
                if group_row["state"] == "restricted":
                    raise PlatformError(403, "DATA_GAP_ACCESS_DENIED", "目前身分無權派工此分層缺口。")
                gaps = list(dict.fromkeys([*metric["gaps"], *group_row["gaps"]]))
                if group_row["state"] == "unavailable" and not gaps:
                    gaps.append("指標分層來源尚未齊備。")
                if group_row["state"] != "unavailable" and not gaps:
                    raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前分層沒有待補資料缺口。")
            else:
                gaps = list(metric["gaps"])
                if metric["state"] == "unavailable" and not gaps:
                    gaps.append("指標來源尚未齊備。")
                if not gaps and metric["groups"]:
                    group_gaps = [
                        f"{g['key']}：{gap}"
                        for g in metric["groups"]
                        if g["state"] != "restricted"
                        for gap in (g["gaps"] or (["分層來源尚未齊備。"] if g["state"] == "unavailable" else []))
                    ]
                    gaps.extend(group_gaps)
                if metric["state"] != "unavailable" and not gaps:
                    raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前指標沒有待補資料缺口。")
            metric_version = overview["metric_version"]
        else:
            econ = self.analytics.economics(principal, request.start, request.end, "module_data", request.as_of)
            if request.scope == "economics":
                gaps = list(econ["gaps"])
                if econ["state"] == "complete" and not gaps:
                    raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前期間沒有待補財務或成本缺口。")
            elif request.scope == "customer_results":
                cr = econ.get("customer_results")
                if cr is None:
                    raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前分析口徑未啟用客戶實績欄位或沒有待補客戶實績缺口。")
                gaps = list(cr.get("gaps") or ())
                if cr.get("state") == "unavailable" and not gaps:
                    gaps.append("尚未接通獲授權的客戶實績來源，不得以模型池績效代替。")
                if cr.get("state") == "complete" and not gaps:
                    raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前期間已具備獲授權的客戶實績，沒有待補缺口。")
            else:
                fc = econ.get("forecast")
                if fc is None:
                    raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前分析口徑未啟用獨立預測欄位或沒有待補預測缺口。")
                gaps = list(fc.get("gaps") or ())
                if fc.get("state") == "unavailable" and not gaps:
                    gaps.append("尚未接通獨立預測來源，已實現數字不受影響。")
                if fc.get("state") == "complete" and not gaps:
                    raise PlatformError(409, "DATA_GAP_NOT_PRESENT", "目前期間已具備獨立預測來源，沒有待補缺口。")
            metric_version = econ["metric_version"]

        if port is None:
            return Result(state="not_connected")
        command = DataGapCommand(
            request=request, gaps=tuple(gaps), metric_version=metric_version, digest=digest,
        )
        try:
            receipt = port.execute(principal, command)
        except (TimeoutError, ConnectionError):
            return Result(state="unknown")
        return _result(receipt, digest)
