"""Purpose-bound JSON-safe projection of an already-authorized ExecutionOutcome.

This module computes no authorization, source lookup or profit figure. It only
reshapes the result `MemberPortfolioService.execution_outcome` already produced
through `outcomes.evaluate_execution`, so the service/business purpose split and
the post-read version recheck stay defined in exactly one place.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from .outcomes import ExecutionOutcome

# The computation only ever reconciles a single-currency TWD account period
# (outcomes.py's _period_result flags any other value as a "valuation" gap).
# Treat that as the only legal code; anything else is source-controlled free
# text and must not reach the projection verbatim.
_LEGAL_CURRENCY_CODES = frozenset({"TWD"})


def _iso(value: datetime | None) -> str | None:
    # A naive datetime has no reliable instant: astimezone() would silently
    # reinterpret it in the host's local timezone instead of failing closed.
    if value is None or value.utcoffset() is None:
        return None
    try:
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except OverflowError:
        # The source's instant is real but its UTC equivalent falls outside
        # datetime's representable range; withhold it like any other
        # unavailable timestamp instead of aborting the whole read.
        return None


def _correction_kind(revisions: tuple) -> str | None:
    """Classify the latest correction from the structural diff against the
    prior revision only. `evidence.correction_reason` is the source's own
    free text, never sanitized upstream, and must never reach this output
    directly — a cancelled fill's id embedded in that text must not leak."""
    if len(revisions) < 2:
        return None
    current, previous = revisions[-1], revisions[-2]
    if set(current.evidence.cancelled_fill_ids) - set(previous.evidence.cancelled_fill_ids):
        return "fill_cancelled"
    # outcomes.py's active_fills is already deduped per version; comparing
    # as sets ignores ordering so a dealing change is never mistaken for a
    # pure valuation correction just because the source restated fills in a
    # different order.
    if (frozenset(current.active_fills) == frozenset(previous.active_fills)
            and previous.evidence.period != current.evidence.period):
        return "valuation_adjusted"
    return "other"


def project(decision_id: UUID, outcome: ExecutionOutcome) -> dict[str, Any]:
    """Self-reported adoption/execution and provider-verified dealing stay in
    disjoint fields; no caller can combine them into a single disclosed value.

    Omits `target`, `access` and raw `fills`/`revisions` evidence. `evidence_ref`
    exposes only the current revision's existing content hash, never the
    underlying statement.
    """
    current = outcome.current
    period = current.evidence.period if current else None
    version = current.evidence.version if current else None
    return {
        "decision_id": str(decision_id),
        "purpose": outcome.purpose,
        "unavailable": outcome.unavailable,
        # Member self-report. Independent of any provider-verified dealing below.
        "adoption_status": outcome.adoption_status,
        "execution_status": outcome.execution_status,
        "report_id": outcome.report_id,
        "reported_at": outcome.reported_at,
        "reported_execution_at": outcome.reported_execution_at,
        # Provider-verified dealing. Never promoted from, or reduced by, self-report.
        "verified_execution": outcome.verified_execution,
        "source_kind": current.evidence.source_kind if current else None,
        "observed_at": _iso(current.evidence.observed_at) if current else None,
        "period_start": _iso(period.start) if period else None,
        "period_end": _iso(period.end) if period else None,
        "currency": period.currency if period and period.currency in _LEGAL_CURRENCY_CODES else None,
        "method": current.method if current else None,
        "gaps": list(current.gaps) if current else [],
        "net_profit_minor": current.net_profit_minor if current else None,
        "change_minor": current.change_minor if current else None,
        "version": version,
        "previous_version": version - 1 if version and version > 1 else None,
        "correction_reason": _correction_kind(outcome.revisions) if current else None,
        "evidence_ref": current.evidence.evidence_sha256 if current else None,
    }
