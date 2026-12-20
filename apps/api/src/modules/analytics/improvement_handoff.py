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

from .domain import CHAINS, TAIPEI, decimal_wire
from .service import AnalyticsService

OWNERS = {
    "same_source_upgrade_rate": "M10",
    "rule_conversion_rate": "M10",
    "renewal_rate": "M10",
    "service_cost_per_customer": "M13",
}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, str_min_length=1)


class Selection(Model):
    metric: Literal["same_source_upgrade_rate", "rule_conversion_rate", "renewal_rate", "service_cost_per_customer"]
    group: str = Field(max_length=200)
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
    module: Literal["M10", "M13"]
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


class CommandPort(Protocol):
    """Both methods authorize the principal and assignee in the target tenant.

    Lookup returns None only for definitive absence. Raise TimeoutError for
    uncertainty, PlatformError for denial, version conflict or key mismatch.
    Execute must atomically deduplicate, write, audit and enqueue the outbox.
    """

    def lookup(self, principal: Principal, command: Command) -> Receipt | None: ...
    def execute(self, principal: Principal, command: Command) -> Receipt: ...


def _digest(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _invalid():
    return PlatformError(422, "IMPROVEMENT_INVALID", "請確認問題、責任、措施、目標與觀察期間。")


def _stale():
    return PlatformError(409, "IMPROVEMENT_SOURCE_CHANGED", "請重新核對來源與成熟樣本。")


class ImprovementHandoff:
    def __init__(self, analytics: AnalyticsService, ports: dict[str, CommandPort] | None = None):
        self.analytics = analytics
        self.ports = dict(ports or {})

    def preview(self, principal: Principal, selection: dict) -> Snapshot:
        try:
            selected = Selection.model_validate(selection)
        except ValidationError as exc:
            raise _invalid() from exc
        args = selected.start, selected.end, "module_data", selected.as_of
        overview = self.analytics.view(principal, *args)
        metric = next(m for m in overview["metrics"] if m["id"] == selected.metric)
        if not metric["can_drill"]:
            raise PlatformError(403, "IMPROVEMENT_SOURCE_DENIED")
        group = next((g for g in metric["groups"] if g["key"] == selected.group), None)
        if (overview["period"]["as_of"] != selected.as_of or not group
                or group["state"] != "complete" or not metric["source_version"]):
            raise _stale()

        rows = {}
        offset = 0
        while True:
            page = self.analytics.records(principal, selected.metric, *args, selected.group, offset, 100)
            if (page["gaps"] or page["total"] != group["observations"]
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
        if len(rows) != group["observations"] or selected.record_id not in rows:
            raise _stale()
        for field in ("numerator", "denominator"):
            if decimal_wire(sum(Decimal(r[field]) for r in rows.values())) != group[field]:
                raise _stale()

        # Bind the entire cohort, but forward only selected evidence without navigation links.
        evidence = tuple(Reference(**{k: ref[k] for k in Reference.model_fields})
                         for ref in rows[selected.record_id]["sources"])
        if selected.metric == "service_cost_per_customer":
            if (selected.group not in CHAINS or selected.record_id != selected.group
                    or not any(ref.module == "M14" and ref.resource == "active_contract_service"
                               and ref.version == metric["source_version"] for ref in evidence)):
                raise _stale()
            rules = {overview["metric_version"]}  # computation rule, separate from statement version
        else:
            rules = set()
            for row in rows.values():
                versions = {ref["version"] for ref in row["sources"]
                            if ref["module"] == "M10" and ref["resource"] == "source_generation"}
                if len(versions) != 1:
                    raise _stale()
                rules.update(versions)
            if len(rules) != 1:
                raise _stale()
        data = dict(selection=selected.model_dump(), metric_version=overview["metric_version"],
                    source_version=metric["source_version"], rule_versions=tuple(sorted(rules)),
                    value=group["value"], unit=metric["unit"], numerator=group["numerator"],
                    denominator=group["denominator"], evidence=tuple(ref.model_dump() for ref in evidence))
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
