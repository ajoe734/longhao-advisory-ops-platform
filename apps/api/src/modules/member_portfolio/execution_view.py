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


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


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
        "currency": period.currency if period else None,
        "method": current.method if current else None,
        "gaps": list(current.gaps) if current else [],
        "net_profit_minor": current.net_profit_minor if current else None,
        "change_minor": current.change_minor if current else None,
        "version": version,
        "previous_version": version - 1 if version and version > 1 else None,
        "correction_reason": current.evidence.correction_reason if current else None,
        "evidence_ref": current.evidence.evidence_sha256 if current else None,
    }
