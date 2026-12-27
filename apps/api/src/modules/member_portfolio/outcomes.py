"""Read-only UC-10 evidence classification. Only self-report fields reach UX4 HTTP."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from uuid import UUID

from .ports import (
    BenchmarkReference, BenchmarkReferencePort, ExecutionAccess, ExecutionEvidencePort, ExecutionPurpose,
    ExecutionRevision, ExecutionTarget, MemberFill, MemberPortfolioPolicy, PeriodFacts,
)


_SUPPORTED_RETURN_METHODS = frozenset({"period_return_dietz_v1", "simple_opening_return_v1"})


@dataclass(frozen=True)
class AssessedRevision:
    evidence: ExecutionRevision
    active_fills: tuple[MemberFill, ...]
    gaps: tuple[str, ...]
    net_profit_minor: int | None
    change_minor: int | None
    method: str = "period_value_before_costs_v1"
    member_return_bps: int | None = None
    return_method_status: str = "TBD"


@dataclass(frozen=True)
class ExecutionOutcome:
    purpose: ExecutionPurpose
    adoption_status: str = "unknown"
    execution_status: str = "unknown"
    report_id: str | None = None
    reported_at: str | None = None
    reported_execution_at: str | None = None
    access: ExecutionAccess | None = None
    revisions: tuple[AssessedRevision, ...] = ()
    unavailable: str | None = None
    model_reference: BenchmarkReference | None = None
    pool_reference: BenchmarkReference | None = None

    @property
    def current(self) -> AssessedRevision | None:
        return self.revisions[-1] if self.revisions else None

    @property
    def verified_execution(self) -> bool | None:
        # No active evidence does not imply that the member did not execute.
        return True if self.current and self.current.active_fills else None


def _aware(value: datetime | None) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def _allowed(access: ExecutionAccess | None, target: ExecutionTarget, reader_id: UUID,
             purpose: ExecutionPurpose, now: datetime) -> bool:
    return (
        access is not None and access.target == target and access.reader_id == reader_id
        and access.purpose == purpose and isinstance(access.id, UUID) and isinstance(access.source_id, UUID)
        and _aware(access.valid_from) and _aware(access.valid_until)
        and access.valid_from <= now < access.valid_until
        and (access.revoked_at is None or (_aware(access.revoked_at) and now < access.revoked_at))
        and type(access.head_version) is int and access.head_version > 0
        and isinstance(access.head_sha256, str) and bool(re.fullmatch("[0-9a-f]{64}", access.head_sha256))
    )


def _period_result(
    period: PeriodFacts | None,
    fills: tuple[MemberFill, ...],
    earliest: datetime,
    observed_at: datetime,
    policy: MemberPortfolioPolicy | None = None,
) -> tuple[tuple[str, ...], int | None, int | None, str]:
    gaps = []
    if not fills:
        gaps.append("execution")
    if period is None:
        return (*gaps, "period", "valuation", "cash_flow", "costs"), None, None, _return_status(policy)
    if (
        period.complete is not True or not _aware(period.start) or not _aware(period.end)
        or not earliest <= period.start < period.end <= observed_at
        or any(not period.start <= fill.executed_at <= period.end for fill in fills)
    ):
        gaps.append("period")
    if (period.currency != "TWD" or type(period.opening_minor) is not int
            or type(period.closing_before_costs_minor) is not int):
        gaps.append("valuation")
    if type(period.net_external_flow_minor) is not int:
        gaps.append("cash_flow")
    if (period.historical_costs_complete is not True or type(period.costs_minor) is not int
            or period.costs_minor < 0):
        gaps.append("costs")
    status = _return_status(policy)
    if gaps:
        return tuple(gaps), None, None, status
    # The statement already reconciles all fills and cancellations. Subtract
    # period costs once, never sum statement totals once per decision or fill.
    profit = (period.closing_before_costs_minor - period.opening_minor
              - period.net_external_flow_minor - period.costs_minor)
    # Never compute or expose a member return rate unless a named governance owner
    # has explicitly approved the configured return method.
    return_bps = None
    if policy is not None and policy.return_policy_approved is True:
        if policy.return_method == "period_return_dietz_v1":
            if period.opening_minor > 0:
                denominator = period.opening_minor + max(0, period.net_external_flow_minor)
                if denominator > 0:
                    return_bps = round(profit * 10000 / denominator)
        elif policy.return_method == "simple_opening_return_v1":
            if period.opening_minor > 0:
                return_bps = round(profit * 10000 / period.opening_minor)
    return (), profit, return_bps, status


def _return_status(policy: MemberPortfolioPolicy | None) -> str:
    if (
        policy is not None
        and policy.return_policy_approved is True
        and policy.return_method in _SUPPORTED_RETURN_METHODS
    ):
        return "approved"
    return "TBD"


def _history(
    access: ExecutionAccess,
    rows: tuple[ExecutionRevision, ...],
    authorized_at: datetime,
    now: datetime,
    policy: MemberPortfolioPolicy | None = None,
) -> tuple[AssessedRevision, ...]:
    """Reject incomplete or conflicting chains instead of falling back to a favorable row."""
    if not rows or len(rows) != access.head_version or rows[-1].evidence_sha256 != access.head_sha256:
        return ()
    earliest = max(authorized_at, access.target.decision.published_at)
    results = []
    seen = set()
    previous = None
    prior_ids = set()
    cancellations = set()
    for version, row in enumerate(rows, 1):
        if (
            row.target != access.target or row.source_id != access.source_id
            or row.source_kind != "verified_member_statement"
            or type(row.version) is not int or row.version != version
            or not isinstance(row.evidence_sha256, str) or not re.fullmatch("[0-9a-f]{64}", row.evidence_sha256)
            or row.evidence_sha256 in seen
            or row.previous_sha256 != (previous.evidence_sha256 if previous else None)
            or not _aware(row.observed_at) or not earliest <= row.observed_at <= now
            or (previous and (previous.observed_at > row.observed_at or not isinstance(row.correction_reason, str)
                              or not row.correction_reason.strip()))
        ):
            return ()
        # Incomplete facts may be inspected, but evidence predating the
        # current permission must not even be included in the history.
        if row.period and any(_aware(at) and at < authorized_at for at in (row.period.start, row.period.end)):
            return ()
        seen.add(row.evidence_sha256)
        by_id = {}
        for fill in row.fills:
            if (not isinstance(fill.id, UUID) or not _aware(fill.executed_at)
                    or not earliest <= fill.executed_at <= row.observed_at):
                return ()
            if by_id.setdefault(fill.id, fill) != fill:
                return ()
        cancelled = set(row.cancelled_fill_ids)
        if not prior_ids <= by_id.keys() or not cancellations <= cancelled <= by_id.keys():
            return ()
        active = tuple(fill for key, fill in by_id.items() if key not in cancelled)
        gaps, profit, return_bps, return_status = _period_result(
            row.period, active, earliest, row.observed_at, policy=policy,
        )
        delta = None
        if previous and profit is not None and results[-1].net_profit_minor is not None:
            old = previous.period
            if (old.start, old.end) == (row.period.start, row.period.end):
                delta = profit - results[-1].net_profit_minor
        results.append(AssessedRevision(
            row, active, gaps, profit, delta,
            member_return_bps=return_bps, return_method_status=return_status,
        ))
        previous, prior_ids, cancellations = row, set(by_id), cancelled
    return tuple(results)


def evaluate_execution(target: ExecutionTarget, reports: list[dict], *, reader_id: UUID,
                       purpose: ExecutionPurpose = "service", provider: ExecutionEvidencePort | None = None,
                       authorized_at: datetime | None = None,
                       benchmarks: BenchmarkReferencePort | None = None,
                       policy: MemberPortfolioPolicy | None = None) -> ExecutionOutcome:
    """Do not consult private statements on the public self-report projection."""
    decision = target.decision
    outcome = ExecutionOutcome(purpose)
    if purpose == "service":
        latest = next((report for report in reversed(reports) if (
            report["member_id"] == str(target.binding.member_id)
            and report["decision_id"] == str(decision.id)
            and report["publication_id"] == str(decision.publication_id)
            and report["report_version_id"] == str(decision.report_version_id)
            and report["research_kind"] == decision.research_kind
        )), None)
        if latest:
            evidence = latest["execution_evidence"]
            outcome = replace(
                outcome, adoption_status=latest["adoption"], report_id=latest["id"],
                reported_at=latest["recorded_at"],
                execution_status="member_reported" if evidence else "unknown",
                reported_execution_at=evidence["executed_at"] if evidence else None,
            )
    if provider is None:
        return replace(outcome, unavailable="no_provider")
    if not _aware(authorized_at) or not _aware(decision.published_at):
        return replace(outcome, unavailable="access_denied")
    try:
        access = provider.access(target, reader_id, purpose)
        if not _allowed(access, target, reader_id, purpose, datetime.now(timezone.utc)):
            return replace(outcome, unavailable="access_denied")
        rows = provider.revisions(access)
        # A new head or revocation during I/O invalidates the entire read.
        current = provider.access(target, reader_id, purpose)
    except OSError:
        return replace(outcome, unavailable="provider_unavailable")
    now = datetime.now(timezone.utc)
    if current != access or not _allowed(current, target, reader_id, purpose, now):
        return replace(outcome, unavailable="access_denied")
    history = _history(access, rows, max(access.valid_from, authorized_at), now, policy=policy)
    if not history:
        return replace(outcome, unavailable="invalid_source" if rows else "no_source")
    model_ref = pool_ref = None
    if benchmarks is not None:
        period = history[-1].evidence.period
        try:
            model_ref, pool_ref = benchmarks.references_for(
                target, period.start if period else None, period.end if period else None,
            )
        except OSError:
            model_ref = pool_ref = None
    return replace(outcome, access=access, revisions=history, model_reference=model_ref, pool_reference=pool_ref)
