"""Restricted filing transitions. Only the service owns authorization and transactions."""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime
import re
from typing import Any

from .domain import (
    AmlCaseAction,
    AmlCaseFile,
    ConflictError,
    DependencyUnavailableError,
    FilingDecision,
    FilingDocument,
    FilingIntent,
    FilingReceipt,
    FilingRevision,
    ForbiddenError,
    NO_FILING,
    ValidationError,
    new_id,
    require_uuid,
    wire_time,
)
from .ports import EvidencePort, FilingProviderPort
from .reviews import RESOLVED_STATES


_FIELDS = {
    "draft": {"action", "content", "restricted_evidence_ids"},
    "correct": {"action", "content", "restricted_evidence_ids", "correction_of"},
    "approve": {"action", "revision", "document_sha256", "reason"},
    "return": {"action", "revision", "document_sha256", "reason"},
    "submit": {"action", "revision", "approval_sha256"},
    "no_filing": {"action", "reason", "restricted_evidence_ids"},
}


def action_for(body: dict[str, Any]) -> str:
    action = body.get("action") if isinstance(body, dict) else None
    if not isinstance(action, str) or action not in _FIELDS or set(body) != _FIELDS[action]:
        raise ValidationError("invalid filing command")
    for name in ("revision", "correction_of"):
        if name in body and (type(body[name]) is not int or body[name] < 1):
            raise ValidationError("invalid filing revision")
    for name in ("reason", "content"):
        if name in body and (not isinstance(body[name], str) or not body[name].strip()):
            raise ValidationError("non-empty filing text required", field_name=name)
    for name in ("document_sha256", "approval_sha256"):
        if name in body and not _valid_digest(body[name]):
            raise ValidationError("invalid filing digest", field_name=name)
    return action


def _valid_digest(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) is not None


def _evidence(case: AmlCaseFile, refs: list[str], store: EvidencePort) -> tuple[tuple[str, str], ...]:
    if not isinstance(refs, list) or not refs:
        raise ValidationError("filing evidence required")
    result = {}
    for value in refs:
        ref = require_uuid(value, "restricted_evidence_ids")
        if ref in result or ref not in case.restricted_evidence_ids or not store.exists(case.tenant_id, ref):
            raise ValidationError("invalid filing evidence", code="invalid_filing_evidence")
        digest = store.restricted_sha256(case.tenant_id, ref)
        if not _valid_digest(digest):
            raise ValidationError("invalid filing evidence", code="invalid_filing_evidence")
        result[ref] = digest
    return tuple(result.items())


def _draft(
    history: list[FilingRevision], case: AmlCaseFile, actor_id: str,
    body: dict[str, Any], now: datetime, evidence: EvidencePort,
) -> FilingRevision:
    current = history[-1] if history else None
    if body["action"] == "correct":
        if not current or not current.receipt or body["correction_of"] != current.document.revision:
            raise ConflictError("original receipt required", code="invalid_correction")
        parent = current.document.revision
    else:
        if current and current.intent:
            raise ConflictError("submitted revision is locked", code="filing_locked")
        # Editing a correction must keep its link through further review rounds.
        parent = current.document.correction_of if current else None
    original = history[parent - 1] if parent else None
    attachments = _evidence(case, body["restricted_evidence_ids"], evidence)
    if original and (body["content"], attachments) == (original.document.content, original.document.evidence):
        raise ConflictError("correction requires a change", code="unchanged_correction")
    document = FilingDocument(
        case.tenant_id, case.id, len(history) + 1, actor_id, now, body["content"], attachments,
        parent, original.receipt.receipt_id if original and original.receipt else None,
    )
    return FilingRevision(document, case.version + 1)


def _independent(history: list[FilingRevision], case: AmlCaseFile, actor_id: str) -> None:
    if any(row.document.maker_id == actor_id for row in history) or actor_id in case.maker_actor_ids:
        raise ForbiddenError("independent review required", code="maker_checker_violation")


def standing_no_filing(history: list[FilingRevision], decisions: list[AmlCaseAction]) -> AmlCaseAction | None:
    """The decision not to file, unless a draft was added after it."""
    return next((row for row in decisions if row.filing_revision == len(history)), None)


def decline(
    history: list[FilingRevision], decisions: list[AmlCaseAction], case: AmlCaseFile, actor_id: str,
    body: dict[str, Any], now: datetime, evidence: EvidencePort,
) -> AmlCaseAction:
    """Decide on the whole case not to file. Drafts and earlier decisions stay as they are.

    Only a decided case qualifies: nothing but a new draft can change its facts afterwards.
    """
    _independent(history, case, actor_id)
    if case.state not in RESOLVED_STATES:
        raise ConflictError("case is not decided yet", code="case_not_decided")
    submitted = next((row for row in reversed(history) if row.intent), None)
    if submitted and submitted.state != "accepted":
        raise ConflictError("the submitted filing is not settled", code="filing_unresolved")
    if submitted and submitted is history[-1]:
        raise ConflictError("the filing already has its receipt", code="filing_already_settled")
    if standing_no_filing(history, decisions):
        raise ConflictError("already decided not to file", code="filing_already_settled")
    refs = [ref for ref, _ in _evidence(case, body["restricted_evidence_ids"], evidence)]
    return AmlCaseAction(
        id=new_id(), tenant_id=case.tenant_id, version=1, created_at=now, updated_at=now, case_id=case.id,
        actor_id=actor_id, action_code=NO_FILING, reason_code="no_filing", restricted_note_asset_id=refs[0],
        occurred_at=now, restricted_evidence_ids=refs, reason=body["reason"], filing_revision=len(history),
        case_version=case.version + 1,
    )


def advance(
    history: list[FilingRevision], case: AmlCaseFile, actor_id: str, body: dict[str, Any],
    now: datetime, evidence: EvidencePort, provider: FilingProviderPort | None,
) -> FilingRevision:
    """Append new documents. Only the latest revision may acquire a decision or intent."""
    action = body["action"]
    if action in {"draft", "correct"}:
        history.append(_draft(history, case, actor_id, body, now, evidence))
        return history[-1]

    if not history or history[-1].document.revision != body["revision"]:
        raise ConflictError("filing revision changed", code="filing_revision_changed")
    current = history[-1]
    doc = current.document
    if current.intent:
        raise ConflictError("submitted revision is locked", code="filing_locked")
    if action in {"approve", "return"}:
        _independent(history, case, actor_id)
        if current.decision or body["document_sha256"] != doc.digest or current.case_version != case.version:
            raise ConflictError("review a fresh draft", code="filing_revision_changed")
        decision = FilingDecision(doc.digest, actor_id, now, case.version + 1, action, body["reason"])
        updated = replace(current, case_version=case.version + 1, decision=decision)
    else:
        approval = current.decision
        if (
            not approval or approval.decision != "approve" or approval.reviewer_id == doc.maker_id
            or approval.case_version != case.version or approval.document_sha256 != doc.digest
            or body["approval_sha256"] != approval.digest
        ):
            raise ConflictError("current approval required", code="filing_not_approved")
        if not provider or not provider.name.strip():
            raise DependencyUnavailableError("filing channel unavailable")
        intent = FilingIntent(case.tenant_id, new_id(), provider.name, approval.digest, actor_id, now)
        updated = replace(current, case_version=case.version + 1, intent=intent)

    if action != "return" and _evidence(case, [ref for ref, _ in doc.evidence], evidence) != doc.evidence:
        raise ConflictError("filing evidence changed", code="filing_evidence_changed")
    history[-1] = updated
    return updated


def contact_provider(
    provider: FilingProviderPort | None, row: FilingRevision, *, lookup_only: bool,
) -> FilingReceipt | None:
    """Run outside the transaction. An ambiguous response always leaves the intent pending."""
    intent = row.intent
    if not intent or not provider or provider.name != intent.provider:
        return None
    try:
        if lookup_only:
            result = provider.lookup(intent.tenant_id, intent.submission_id)
        else:
            result = provider.submit(intent, row.document)
    except (OSError, DependencyUnavailableError):
        return None
    if (
        isinstance(result, FilingReceipt) and result.tenant_id == intent.tenant_id
        and result.provider == intent.provider and result.submission_id == intent.submission_id
        and result.approval_sha256 == intent.approval_sha256
        and isinstance(result.receipt_id, str) and result.receipt_id.strip()
        and result.outcome in ("accepted", "correction_required")
    ):
        return result
    return None


def summary(row: FilingRevision) -> dict[str, Any]:
    return {
        "version": row.case_version, "revision": row.document.revision, "state": row.state,
        "document_sha256": row.document.digest,
        "approval_sha256": row.decision.digest if row.decision and row.decision.decision == "approve" else None,
        "submission_id": row.intent.submission_id if row.intent else None,
        "receipt": asdict(row.receipt) if row.receipt else None,
    }


def no_filing_summary(row: AmlCaseAction) -> dict[str, Any]:
    return {
        "version": row.case_version, "revision": row.filing_revision or None, "state": "no_filing",
        "reviewer_id": row.actor_id, "decided_at": wire_time(row.occurred_at), "reason": row.reason,
        "restricted_evidence_ids": row.restricted_evidence_ids,
    }


def detail(row: FilingRevision) -> dict[str, Any]:
    return {
        **summary(row),
        "document": {**asdict(row.document), "created_at": wire_time(row.document.created_at)},
        "decision": {**asdict(row.decision), "decided_at": wire_time(row.decision.decided_at)} if row.decision else None,
        "intent": {**asdict(row.intent), "submitted_at": wire_time(row.intent.submitted_at)} if row.intent else None,
        "received_at": wire_time(row.received_at) if row.received_at else None,
    }
