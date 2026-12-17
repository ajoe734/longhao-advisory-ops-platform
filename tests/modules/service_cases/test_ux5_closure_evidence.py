"""UX5-SERVICE-DEV｜同案服務結案證據與未完事項檢核

Covers the UC-14/S14.3 (docs/ux-v5/text/UC_14.txt, docs/ux-v5/text/S14_3.txt)
resolve/reopen entry points this candidate adds to the existing UX4-SERVICE
module:

- resolve_service_case must not fake a closure while a linked refund's
  finance_control outcome is still pending, or while the latest customer
  response delivery result is unknown (S14.3 "仍待退款／技術結果").
- An explicit refund rejection or a delivered-but-unanswered
  response is a *known* result and must remain resolvable, so rejection and
  customer-no-response keep their own distinct outcomes instead of being
  blocked alongside genuinely unknown results (S14.3 "客戶無回覆").
- reopen_service_case continues the same case row/lineage and stays
  idempotent on Idempotency-Key replay.

The refund-outcome check uses a new read-only FakeRefundOutcomes port
(apps/api/src/modules/service_cases/ports.py); this module never reads or
writes finance_control state directly, and still has no refund
approve/execute method (see test_m13_security_automation.py).
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

import pytest

from modules.service_cases.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, ServiceCase, ValidationError, canonical_hash, wire_time,
)
from modules.service_cases.ports import FakeRefundOutcomes
from workers.tasks.service_cases.tasks import LocalMessagingProvider, ResponseDispatchSender
from workers.tasks.service_cases.consumer import M13EventConsumer

from tests.modules.service_cases.conftest import (
    CHANNEL_BINDING,
    CONTEXT_EVIDENCE,
    CUSTOMER_ID,
    CUSTOMER_ID_TWO,
    INTERACTION_CONTENT_ASSET,
    NOTICE_EVIDENCE,
    NOW,
    RECEIPT_EVIDENCE,
    REOPEN_EVIDENCE,
    TENANT,
    create_case,
    draft_body,
    log_outbound_notice as _log_outbound_notice,
    receive_receipt,
)


def _resolve_body(**overrides) -> dict:
    body = {
        "resolution_code": "fixed", "resolution_summary": "問題已處理完成",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }
    body.update(overrides)
    return body


def _draft_content_sha(m13, draft) -> str:
    got = m13["service"].get_service_response_draft(
        ActorContext(TENANT, "20000000-0000-0000-0000-000000000001", frozenset({"service_agent"}), principal_type="staff"),
        draft["id"],
    ).data
    return sha256(got["text"].encode("utf-8")).hexdigest() if got["text"] else "0" * 64


def _send_response(m13, agent, agent_two, case, key_prefix: str) -> dict:
    """Drives the real draft -> approve -> send chain to produce one dispatch."""
    service = m13["service"]
    draft = service.draft_service_response(
        agent, case["id"], draft_body(), expected_version=case["version"], idempotency_key=f"{key_prefix}-draft-001",
    ).data
    sha = _draft_content_sha(m13, draft)
    approval = service.approve_service_response_draft(agent_two, draft["id"], {
        "draft_content_sha256": sha, "decision": "approve", "approval_mode": "human_reviewed",
        "template_version": "manual", "policy_version": "policy-v1", "reason_code": "ok_to_send",
        "publication_reference_ids": [], "valid_until": "2027-01-01T00:00:00Z",
    }, expected_version=1, idempotency_key=f"{key_prefix}-approve-001").data
    latest = service.get_service_case(agent, case["id"]).data
    return service.send_service_response(agent, case["id"], {
        "draft_id": draft["id"], "draft_content_sha256": approval["draft_content_sha256"],
        "channel_binding_id": CHANNEL_BINDING, "channel": "email", "approval_mode": "human_reviewed",
        "approval_id": approval["id"], "template_version": "manual", "publication_reference_ids": [],
        "valid_until": "2027-01-01T00:00:00Z",
    }, expected_version=latest["version"], idempotency_key=f"{key_prefix}-send-001").data


def _worker_send(m13, dispatch_id: str, *, failure_mode: str | None = None, max_attempts: int = 1, worker_id: str = "worker-1"):
    """Drives the real ResponseDispatchSender so the dispatch carries an
    actual response_attempts row and dispatch.provider_message_ref -- the
    only things a later receipt may legitimately match against (a receipt
    for an attempt-less dispatch, or one with the wrong ref, is quarantined
    and must not move dispatch.status; see
    receive_service_response_receipt). Returns the worker result and the
    attempt actually recorded for this dispatch, if any."""
    provider = LocalMessagingProvider()
    if failure_mode:
        provider.failure_mode = failure_mode
    sender = ResponseDispatchSender(m13["repository"], provider, max_attempts=max_attempts)
    result = sender.run_once(worker_id)
    attempt = next(
        (a for (tenant, _), a in m13["repository"].snapshot().response_attempts.items()
         if tenant == TENANT and a.response_id == dispatch_id),
        None,
    )
    return result, attempt


# ---- refund outcome gate --------------------------------------------------

def test_resolve_blocked_while_linked_refund_outcome_is_still_pending(m13, agent):
    """Before this fix resolve_service_case accepted linked_refund_id and
    marked the case "resolved" unconditionally; a refund only "approval_pending"
    in finance_control could already be reported as a completed case."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    case = create_case(service, agent, "refund-pending-create-001", category="refund").data
    refund_id = str(uuid4())
    refund_outcomes.set_status(TENANT, refund_id, "approval_pending")

    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(linked_refund_id=refund_id),
            expected_version=case["version"], idempotency_key="refund-pending-resolve-001",
        )
    assert failure.value.code == "refund_outcome_pending"

    snapshot = m13["repository"].snapshot()
    stored = snapshot.cases[(TENANT, case["id"])]
    assert stored.status != "resolved"
    assert not [r for (tenant, _), r in snapshot.case_resolutions.items() if tenant == TENANT and r.case_id == case["id"]]
    assert not [
        e for (tenant, _), e in snapshot.outbox.items()
        if tenant == TENANT and e.aggregate_id == case["id"] and e.event_type == "support.case_resolved"
    ]


def test_resolve_allowed_once_linked_refund_is_confirmed(m13, agent):
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    contract, payment = str(uuid4()), str(uuid4())
    case = create_case(service, agent, "refund-confirmed-create-001", category="refund",
                       contract_id=contract, payment_id=payment).data
    refund_id = str(uuid4())
    refund_outcomes.link(TENANT, refund_id, CUSTOMER_ID, contract, payment, case_id=case["id"])
    refund_outcomes.set_status(TENANT, refund_id, "confirmed")
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "refund-confirmed")

    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(linked_refund_id=refund_id),
        expected_version=version, idempotency_key="refund-confirmed-resolve-001",
    ).data
    assert resolved["state"] == "resolved"
    assert resolved["linked_refund_id"] == refund_id


def test_resolve_allowed_once_linked_refund_is_rejected(m13, agent):
    """An explicit rejection is a known outcome, not a pending one: UC-14-D
    distinguishes an undetermined refund result (blocks) from a determined
    rejection/failure, which stays resolvable with that outcome preserved."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    contract, payment = str(uuid4()), str(uuid4())
    case = create_case(service, agent, "refund-rejected-create-001", category="refund",
                       contract_id=contract, payment_id=payment).data
    refund_id = str(uuid4())
    refund_outcomes.link(TENANT, refund_id, CUSTOMER_ID, contract, payment, case_id=case["id"])
    refund_outcomes.set_status(TENANT, refund_id, "rejected")
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "refund-rejected")

    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(linked_refund_id=refund_id, resolution_code="refund_rejected"),
        expected_version=version, idempotency_key="refund-rejected-resolve-001",
    ).data
    assert resolved["state"] == "resolved"


def test_resolve_requires_a_configured_refund_port_when_a_refund_is_linked(m13, agent):
    """Without a wired refund-outcome adapter the service must refuse to
    guess, not silently resolve as if the refund were already settled."""
    service = m13["service"]
    assert service.refund_outcomes is None
    case = create_case(service, agent, "refund-no-port-create-001", category="refund").data

    with _unchanged(m13), pytest.raises(DependencyUnavailableError):
        service.resolve_service_case(
            agent, case["id"], _resolve_body(linked_refund_id=str(uuid4())),
            expected_version=case["version"], idempotency_key="refund-no-port-resolve-001",
        )


def test_resolve_action_hidden_and_blocked_once_a_reopened_case_refund_goes_pending_again(m13, agent):
    """Backend allowed_actions must agree with the backend gate (AGENTS.md:
    前端不能只隱藏按鈕) -- once a case is reopened and its already-linked
    refund is sent back into finance_control reconciliation, the server's own
    advertised actions must stop offering resolve_service_case, and the
    endpoint itself must still refuse it."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    contract, payment = str(uuid4()), str(uuid4())
    case = create_case(service, agent, "refund-relink-create-001", category="refund",
                       contract_id=contract, payment_id=payment).data
    refund_id = str(uuid4())
    refund_outcomes.link(TENANT, refund_id, CUSTOMER_ID, contract, payment, case_id=case["id"])
    refund_outcomes.set_status(TENANT, refund_id, "confirmed")
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "refund-relink")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(linked_refund_id=refund_id),
        expected_version=version, idempotency_key="refund-relink-resolve-001",
    ).data
    assert resolved["linked_refund_id"] == refund_id

    reopened = service.reopen_service_case(
        agent, case["id"], {"reason_code": "customer_disputes_refund_amount"},
        expected_version=resolved["version"], idempotency_key="refund-relink-reopen-001",
    ).data
    refund_outcomes.set_status(TENANT, refund_id, "reconciliation_required")

    current = service.get_service_case(agent, reopened["id"]).data
    assert "resolve_service_case" not in current["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(resolution_code="refund_reconciled"),
            expected_version=current["version"], idempotency_key="refund-relink-resolve-002",
        )
    assert failure.value.code == "refund_outcome_pending"


def test_resolve_blocked_for_refund_case_with_no_refund_ever_linked(m13, agent):
    """Codex retry finding 1: escalating a refund case to finance without
    ever filling in linked_refund_id is "no result yet", not an exemption
    from the refund-result gate -- before this fix the gate only checked a
    refund it was explicitly told about, so omitting linked_refund_id
    entirely bypassed it."""
    service = m13["service"]
    case = create_case(service, agent, "refund-never-linked-create-001", category="refund").data
    escalated = service.escalate_service_case(agent, case["id"], {
        "target_queue": "finance", "reason_code": "customer_requested_refund", "due_at": wire_time(NOW),
        "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=case["version"], idempotency_key="refund-never-linked-escalate-001").data
    assert escalated["linked_refund_id"] is None
    assert escalated["state"] == "waiting_internal"

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=latest["version"], idempotency_key="refund-never-linked-resolve-001",
        )
    assert failure.value.code == "refund_outcome_pending"


def test_resolve_blocked_for_technical_case_with_no_customer_facing_response(m13, agent):
    """Codex retry finding 1, technical half: a technical case handed to the
    technical queue with no response ever sent has "沒有處置結果"; before
    this fix nothing checked that a technical case actually produced a
    processed customer-facing response before resolving."""
    service = m13["service"]
    case = create_case(service, agent, "technical-no-dispatch-create-001", category="technical").data
    escalated = service.escalate_service_case(agent, case["id"], {
        "target_queue": "technical", "reason_code": "repair_login_required", "due_at": wire_time(NOW),
        "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=case["version"], idempotency_key="technical-no-dispatch-escalate-001").data
    assert escalated["state"] == "waiting_internal"

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=latest["version"], idempotency_key="technical-no-dispatch-resolve-001",
        )
    assert failure.value.code == "technical_result_pending"


def test_resolve_allowed_for_confirmed_technical_case_with_notice(m13, agent, agent_two, messaging_adapter):
    service = m13["service"]
    case = create_case(service, agent, "technical-dispatch-create-001", category="technical").data
    dispatch = _send_response(m13, agent, agent_two, case, "technical-dispatch")
    _, attempt = _worker_send(m13, dispatch["id"])
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="technical-dispatch-receipt-001")

    obligation = case["id"]
    service.technical_results.set_result(TENANT, case["id"], obligation, "completed")
    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" in latest["allowed_actions"]
    version = _log_outbound_notice(m13, agent, case["id"], latest["version"], "technical-dispatch")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(resolution_code="repair_confirmed"),
        expected_version=version, idempotency_key="technical-dispatch-resolve-001",
    ).data
    assert resolved["state"] == "resolved"


def test_resolve_blocked_for_technical_case_whose_only_dispatch_was_merely_accepted(m13, agent, agent_two, messaging_adapter):
    """Codex retry finding 2 (round 5): a provider "accepted" receipt only
    confirms the message entered the provider's own send queue, not that it
    actually reached the customer -- citing it as the technical queue's
    "必要結果" previously let a case resolve as repaired with nothing ever
    delivered."""
    service = m13["service"]
    case = create_case(service, agent, "technical-accepted-only-create-001", category="technical").data
    dispatch = _send_response(m13, agent, agent_two, case, "technical-accepted-only")
    # A successful worker send alone lands the dispatch in "accepted" -- the
    # provider confirmed it only entered the send queue, nothing more.
    result, _ = _worker_send(m13, dispatch["id"])
    assert result.processed == 1

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(resolution_code="repair_confirmed"),
            expected_version=latest["version"], idempotency_key="technical-accepted-only-resolve-001",
        )
    assert failure.value.code == "technical_result_pending"


def test_resolve_blocked_for_technical_case_whose_only_dispatch_confirmed_failed(m13, agent, agent_two, messaging_adapter):
    """Codex retry finding 2 (round 5): a confirmed delivery *failure* is a
    known result, not a produced customer-facing response -- it must not
    satisfy the technical queue's own necessary-result gate either, even
    though it correctly does not count as "unknown" (UC-14-C)."""
    service = m13["service"]
    case = create_case(service, agent, "technical-failed-only-create-001", category="technical").data
    dispatch = _send_response(m13, agent, agent_two, case, "technical-failed-only")
    # A provider-rejected worker send is a genuine, terminal "failed" result.
    result, _ = _worker_send(m13, dispatch["id"], failure_mode="rejected")
    assert result.dead_lettered == 1

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(resolution_code="repair_confirmed"),
            expected_version=latest["version"], idempotency_key="technical-failed-only-resolve-001",
        )
    assert failure.value.code == "technical_result_pending"


# ---- the queue a case is handed to gates it, not only its literal category

def test_resolve_blocked_for_access_case_escalated_to_technical_with_no_dispatch(m13, agent):
    """Codex retry finding 2 (round 3): the technical-result gate must look
    at the queue the case is actually handed to, not only a literal category
    "technical" -- an "access" case escalated to the technical queue for a
    login repair has exactly the same "沒有處置結果" problem."""
    service = m13["service"]
    case = create_case(service, agent, "access-technical-create-001", category="access").data
    escalated = service.escalate_service_case(agent, case["id"], {
        "target_queue": "technical", "reason_code": "repair_login_required", "due_at": wire_time(NOW),
        "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=case["version"], idempotency_key="access-technical-escalate-001").data
    assert escalated["state"] == "waiting_internal"

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=latest["version"], idempotency_key="access-technical-resolve-001",
        )
    assert failure.value.code == "technical_result_pending"


def test_resolve_blocked_for_billing_case_escalated_to_finance_with_no_refund_linked(m13, agent):
    """Codex retry finding 2 (round 3) refund half: a "billing" case
    escalated to the finance queue for a requested refund has the same
    "仍待退款結果" problem as a literal category "refund" case."""
    service = m13["service"]
    case = create_case(service, agent, "billing-finance-create-001", category="billing").data
    escalated = service.escalate_service_case(agent, case["id"], {
        "target_queue": "finance", "reason_code": "customer_requested_refund", "due_at": wire_time(NOW),
        "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=case["version"], idempotency_key="billing-finance-escalate-001").data
    assert escalated["state"] == "waiting_internal"

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=latest["version"], idempotency_key="billing-finance-resolve-001",
        )
    assert failure.value.code == "refund_outcome_pending"


def test_resolve_blocked_when_the_only_processed_dispatch_predates_the_technical_escalation(m13, agent, agent_two, messaging_adapter):
    """Codex retry finding 2 (round 3): a dispatch sent *before* the case was
    even identified as needing the technical queue is not that handoff's own
    result -- escalating only after an earlier, unrelated dispatch was
    already processed must not let that old dispatch satisfy this handoff's
    own result gate."""
    service = m13["service"]
    case = create_case(service, agent, "pre-escalation-dispatch-create-001", category="access").data
    dispatch = _send_response(m13, agent, agent_two, case, "pre-escalation-dispatch")
    _worker_send(m13, dispatch["id"])
    m13["clock"].advance(60)
    latest = service.get_service_case(agent, case["id"]).data
    escalated = service.escalate_service_case(agent, case["id"], {
        "target_queue": "technical", "reason_code": "repair_login_required", "due_at": wire_time(m13["clock"]()),
        "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=latest["version"], idempotency_key="pre-escalation-dispatch-escalate-001").data

    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=escalated["version"], idempotency_key="pre-escalation-dispatch-resolve-001",
        )
    assert failure.value.code == "technical_result_pending"


def test_resolve_allowed_after_confirmation_of_the_actual_technical_escalation(m13, agent, agent_two, messaging_adapter):
    service = m13["service"]
    case = create_case(service, agent, "post-escalation-dispatch-create-001", category="access").data
    escalated = service.escalate_service_case(agent, case["id"], {
        "target_queue": "technical", "reason_code": "repair_login_required", "due_at": wire_time(NOW),
        "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=case["version"], idempotency_key="post-escalation-dispatch-escalate-001").data
    dispatch = _send_response(m13, agent, agent_two, escalated, "post-escalation-dispatch")
    _, attempt = _worker_send(m13, dispatch["id"])
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="post-escalation-dispatch-receipt-001")

    obligation = next(e.id for e in m13["repository"].snapshot().sla_events.values() if e.action == "escalated")
    service.technical_results.set_result(TENANT, case["id"], obligation, "completed")
    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" in latest["allowed_actions"]
    version = _log_outbound_notice(m13, agent, case["id"], latest["version"], "post-escalation-dispatch")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(resolution_code="repair_confirmed"),
        expected_version=version, idempotency_key="post-escalation-dispatch-resolve-001",
    ).data
    assert resolved["state"] == "resolved"


def test_resolve_stays_blocked_after_the_case_is_re_escalated_to_a_different_queue(m13, agent):
    """Codex retry finding 2 (round 4, adjacent reproduction): re-escalating
    a case away from the technical queue (e.g. to a supervisor for sign-off)
    must not erase the still-unmet technical-result obligation the first
    escalation created -- checking only the *current* escalated_queue let a
    second handoff silently clear the first one's own requirement."""
    service = m13["service"]
    case = create_case(service, agent, "re-escalate-create-001", category="access").data
    escalated = service.escalate_service_case(agent, case["id"], {
        "target_queue": "technical", "reason_code": "repair_login_required", "due_at": wire_time(NOW),
        "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=case["version"], idempotency_key="re-escalate-technical-001").data
    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]

    re_escalated = service.escalate_service_case(agent, case["id"], {
        "target_queue": "service_supervisor", "reason_code": "needs_supervisor", "due_at": wire_time(NOW),
        "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=escalated["version"], idempotency_key="re-escalate-supervisor-001").data

    latest2 = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest2["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=re_escalated["version"], idempotency_key="re-escalate-resolve-001",
        )
    assert failure.value.code == "technical_result_pending"


# ---- a linked refund cannot be substituted --------------------------------

def test_resolve_blocked_when_resolve_tries_to_substitute_a_different_refund(m13, agent):
    """Codex retry finding 2: once a case is linked to refund A, naming a
    different (even confirmed) refund B at resolve time must not silently
    swap the case onto B's result and discard A's still-pending refund."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    contract, payment = str(uuid4()), str(uuid4())
    case = create_case(service, agent, "refund-swap-create-001", category="refund",
                       contract_id=contract, payment_id=payment).data
    refund_a = str(uuid4())
    refund_outcomes.link(TENANT, refund_a, CUSTOMER_ID, contract, payment, case_id=case["id"])
    refund_outcomes.set_status(TENANT, refund_a, "confirmed")
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "refund-swap")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(linked_refund_id=refund_a),
        expected_version=version, idempotency_key="refund-swap-resolve-001",
    ).data
    reopened = service.reopen_service_case(
        agent, case["id"], {"reason_code": "customer_disputes_refund_amount"},
        expected_version=resolved["version"], idempotency_key="refund-swap-reopen-001",
    ).data
    refund_outcomes.set_status(TENANT, refund_a, "reconciliation_required")
    refund_b = str(uuid4())
    refund_outcomes.set_status(TENANT, refund_b, "confirmed")

    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(linked_refund_id=refund_b, resolution_code="refund_reconciled"),
            expected_version=reopened["version"], idempotency_key="refund-swap-resolve-002",
        )
    assert failure.value.code == "refund_already_linked"

    snapshot = m13["repository"].snapshot()
    stored = snapshot.cases[(TENANT, case["id"])]
    assert stored.linked_refund_id == refund_a
    assert stored.status != "resolved"


def test_resolve_blocked_when_refund_port_reports_an_unrecognized_status(m13, agent):
    """Codex retry finding 2: an unrecognized status string from the
    read-only refund port (not one of finance_control's known terminal or
    working states) must stay blocking by default -- the gate used a
    deny-list of known-pending states, so any other string (including a
    typo or a new upstream status this module has not been told about) fell
    through as if it were a known result."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    case = create_case(service, agent, "refund-garbage-status-create-001", category="refund").data
    refund_id = str(uuid4())
    refund_outcomes.set_status(TENANT, refund_id, "unknown")

    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(linked_refund_id=refund_id),
            expected_version=case["version"], idempotency_key="refund-garbage-status-resolve-001",
        )
    assert failure.value.code == "refund_outcome_pending"


def test_resolve_blocked_when_the_cited_refund_belongs_to_a_different_case(m13, agent):
    """Codex retry finding 3 (round 4, adjacent reproduction): linking a
    case's first refund result to a refund id that actually belongs to a
    *different* case's contract and originating payment must be refused
    outright, not accepted just because the port reports it "confirmed" --
    the same ownership test consumer.py's finance.refund_confirmed handler
    already applies before linking a refund automatically."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    contract_a, payment_a = str(uuid4()), str(uuid4())
    contract_b, payment_b = str(uuid4()), str(uuid4())
    case_a = create_case(
        service, agent, "refund-owner-a-create-001", category="refund", contract_id=contract_a, payment_id=payment_a,
    ).data
    case_b = create_case(
        service, agent, "refund-owner-b-create-001", category="refund", contract_id=contract_b, payment_id=payment_b,
    ).data
    refund_a = str(uuid4())
    refund_outcomes.set_status(TENANT, refund_a, "confirmed")
    refund_outcomes.link(TENANT, refund_a, CUSTOMER_ID, contract_a, payment_a, case_id=case_a["id"])
    version_a = _log_outbound_notice(m13, agent, case_a["id"], case_a["version"], "refund-owner-a")

    resolved_a = service.resolve_service_case(
        agent, case_a["id"], _resolve_body(linked_refund_id=refund_a),
        expected_version=version_a, idempotency_key="refund-owner-a-resolve-001",
    ).data
    assert resolved_a["linked_refund_id"] == refund_a

    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case_b["id"], _resolve_body(linked_refund_id=refund_a),
            expected_version=case_b["version"], idempotency_key="refund-owner-b-resolve-001",
        )
    assert failure.value.code == "refund_ownership_mismatch"

    snapshot = m13["repository"].snapshot()
    stored_b = snapshot.cases[(TENANT, case_b["id"])]
    assert stored_b.status != "resolved"
    assert stored_b.linked_refund_id is None


def test_resolve_blocked_when_the_cited_refund_belongs_to_a_different_customer_despite_shared_contract_and_payment(m13, agent):
    """Codex retry finding 3 (round 5): the ownership test above only
    compared contract_id/payment_id -- a refund actually belonging to a
    *different* customer who happens to share the same contract_id and
    original_payment_id string (e.g. two cases independently created with
    the same synthetic identifiers) must still be refused, not accepted
    just because contract/payment happened to match."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    contract_id, payment_id = str(uuid4()), str(uuid4())
    case_a = create_case(
        service, agent, "refund-owner-customer-a-create-001", category="refund",
        contract_id=contract_id, payment_id=payment_id,
    ).data
    case_b = create_case(
        service, agent, "refund-owner-customer-b-create-001", category="refund",
        contract_id=contract_id, payment_id=payment_id, customer_id=CUSTOMER_ID_TWO,
    ).data
    refund_a = str(uuid4())
    refund_outcomes.set_status(TENANT, refund_a, "confirmed")
    refund_outcomes.link(TENANT, refund_a, CUSTOMER_ID, contract_id, payment_id, case_id=case_a["id"])

    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case_b["id"], _resolve_body(linked_refund_id=refund_a),
            expected_version=case_b["version"], idempotency_key="refund-owner-customer-b-resolve-001",
        )
    assert failure.value.code == "refund_ownership_mismatch"

    version_a = _log_outbound_notice(m13, agent, case_a["id"], case_a["version"], "refund-owner-customer-a")
    resolved_a = service.resolve_service_case(
        agent, case_a["id"], _resolve_body(linked_refund_id=refund_a),
        expected_version=version_a, idempotency_key="refund-owner-customer-a-resolve-001",
    ).data
    assert resolved_a["linked_refund_id"] == refund_a


def test_resolve_blocked_when_the_case_has_no_contract_or_payment_to_compare_against_a_known_owned_refund(m13, agent):
    """Codex retry finding 3 (round 5): a case missing its own contract_id/
    payment_id entirely is not an exemption from the ownership check -- the
    old gate only compared ownership when the case already had *both*
    fields set, so a case with neither linked straight through to any
    refund the port reports owned by someone else."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    case = create_case(service, agent, "refund-owner-no-contract-create-001", category="refund").data
    assert case["linked_contract_id"] is None
    refund_id = str(uuid4())
    refund_outcomes.set_status(TENANT, refund_id, "confirmed")
    refund_outcomes.link(TENANT, refund_id, CUSTOMER_ID, str(uuid4()), str(uuid4()), case_id=case["id"])

    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(linked_refund_id=refund_id),
            expected_version=case["version"], idempotency_key="refund-owner-no-contract-resolve-001",
        )
    assert failure.value.code == "refund_ownership_mismatch"

    snapshot = m13["repository"].snapshot()
    stored = snapshot.cases[(TENANT, case["id"])]
    assert stored.status != "resolved"
    assert stored.linked_refund_id is None


def test_resolve_keeps_the_case_s_own_linked_refund_when_the_request_omits_it(m13, agent):
    """Codex retry finding 3 (round 4, adjacent reproduction): a case already
    linked to its refund (e.g. by the finance.refund_confirmed consumer) must
    still have that refund recorded on the resolution even when the resolve
    request itself omits linked_refund_id -- omitting it must not silently
    store null for a refund the case is already linked to."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    consumer = M13EventConsumer(m13["repository"], refund_outcomes)
    contract_id, payment_id = str(uuid4()), str(uuid4())
    case = create_case(
        service, agent, "refund-omitted-create-001", category="refund", contract_id=contract_id, payment_id=payment_id,
    ).data
    refund_id = str(uuid4())
    refund_outcomes.set_status(TENANT, refund_id, "confirmed")
    refund_outcomes.link(TENANT, refund_id, CUSTOMER_ID, contract_id, payment_id, case_id=case["id"])

    payload = {
        "refund_id": refund_id, "contract_id": contract_id, "original_payment_id": payment_id,
        "allocation_snapshot_id": str(uuid4()), "confirmed_at": wire_time(NOW),
    }
    envelope = {
        "event_id": str(uuid4()), "event_type": "finance.refund_confirmed", "schema_version": "1.0.0", "tenant_id": TENANT,
        "producer": "M14", "aggregate_type": "refund", "aggregate_id": refund_id, "aggregate_version": 1,
        "sequence_no": 1, "occurred_at": wire_time(NOW), "emitted_at": wire_time(NOW),
        "correlation_id": str(uuid4()), "causation_id": None, "idempotency_key": "refund-omitted-event-001",
        "classification": "customer_confidential", "payload_sha256": canonical_hash(payload), "payload": payload,
    }
    result = consumer.consume(envelope)
    assert result.result_code == "refund_link_confirmed:1"

    latest = service.get_service_case(agent, case["id"]).data
    assert latest["linked_refund_id"] == refund_id
    version = _log_outbound_notice(m13, agent, case["id"], latest["version"], "refund-omitted")

    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(),
        expected_version=version, idempotency_key="refund-omitted-resolve-001",
    ).data
    assert resolved["linked_refund_id"] == refund_id

    snapshot = m13["repository"].snapshot()
    resolution = next(r for (tenant, _), r in snapshot.case_resolutions.items() if tenant == TENANT and r.case_id == case["id"])
    assert resolution.linked_refund_id == refund_id


# ---- an unconfirmed-unknown dispatch cannot be masked by a newer one -----

def test_resolve_blocked_after_worker_dead_letters_an_unknown_provider_result(m13, agent, agent_two):
    """Codex retry finding 3: workers/tasks/service_cases/tasks.py's
    ResponseDispatchSender dead-letters a response whose provider result was
    never confirmed as status "failed" with last_error_code
    "provider_unknown" -- not as a genuine confirmed failure. resolve must
    still treat that the same as "unknown", not as an answerable result."""
    service = m13["service"]
    case = create_case(service, agent, "worker-unknown-create-001").data
    _send_response(m13, agent, agent_two, case, "worker-unknown")
    provider = LocalMessagingProvider()
    provider.failure_mode = "unknown"
    sender = ResponseDispatchSender(m13["repository"], provider, max_attempts=1)
    result = sender.run_once("worker-1")
    assert result.dead_lettered == 1

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=latest["version"], idempotency_key="worker-unknown-resolve-001",
        )
    assert failure.value.code == "response_outcome_unknown"


def test_resolve_stays_blocked_even_after_a_second_dispatch_is_queued(m13, agent, agent_two):
    """Codex retry finding 3: the still-unconfirmed dispatch above must not
    be bypassed just because an unrelated second response is queued
    afterwards -- checking only the most recently created dispatch let a
    fresh "queued" row mask an older one that was never actually
    confirmed."""
    service = m13["service"]
    case = create_case(service, agent, "worker-unknown-second-create-001").data
    _send_response(m13, agent, agent_two, case, "worker-unknown-second-first")
    provider = LocalMessagingProvider()
    provider.failure_mode = "unknown"
    sender = ResponseDispatchSender(m13["repository"], provider, max_attempts=3)
    result = sender.run_once("worker-1")
    assert result.retried == 1

    latest = service.get_service_case(agent, case["id"]).data
    second_draft = service.draft_service_response(
        agent, case["id"], draft_body(), expected_version=latest["version"], idempotency_key="worker-unknown-second-draft-001",
    ).data
    sha = _draft_content_sha(m13, second_draft)
    approval = service.approve_service_response_draft(agent_two, second_draft["id"], {
        "draft_content_sha256": sha, "decision": "approve", "approval_mode": "human_reviewed",
        "template_version": "manual", "policy_version": "policy-v1", "reason_code": "ok_to_send",
        "publication_reference_ids": [], "valid_until": "2027-01-01T00:00:00Z",
    }, expected_version=1, idempotency_key="worker-unknown-second-approve-001").data
    after_draft = service.get_service_case(agent, case["id"]).data
    service.send_service_response(agent, case["id"], {
        "draft_id": second_draft["id"], "draft_content_sha256": approval["draft_content_sha256"],
        "channel_binding_id": CHANNEL_BINDING, "channel": "email", "approval_mode": "human_reviewed",
        "approval_id": approval["id"], "template_version": "manual", "publication_reference_ids": [],
        "valid_until": "2027-01-01T00:00:00Z",
    }, expected_version=after_draft["version"], idempotency_key="worker-unknown-second-send-001").data

    current = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in current["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=current["version"], idempotency_key="worker-unknown-second-resolve-001",
        )
    assert failure.value.code == "response_outcome_unknown"


# ---- resolution_code must match the case's actual evidence ---------------

def test_resolve_rejects_customer_no_response_without_any_delivered_response(m13, agent):
    """Codex retry finding 4: nothing was ever delivered to the customer, so
    claiming customer_no_response (已送達，客戶無回覆) is not a result this
    case actually has."""
    service = m13["service"]
    case = create_case(service, agent, "no-response-claim-create-001").data

    with _unchanged(m13), pytest.raises(ValidationError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(resolution_code="customer_no_response"),
            expected_version=case["version"], idempotency_key="no-response-claim-resolve-001",
        )
    assert failure.value.code == "customer_no_response_unsupported"


def test_resolve_rejects_customer_no_response_once_the_customer_actually_replied(m13, agent, agent_two, messaging_adapter):
    """Codex retry finding 4: the customer did reply (an inbound interaction
    recorded after delivery), so customer_no_response misrepresents the
    actual outcome even though a response was delivered."""
    service = m13["service"]
    case = create_case(service, agent, "no-response-replied-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "no-response-replied")
    _, attempt = _worker_send(m13, dispatch["id"])
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="no-response-replied-receipt-001")
    latest = service.get_service_case(agent, case["id"]).data
    m13["clock"].advance(60)
    service.add_case_interaction(
        agent, case["id"], {
            "channel": "email", "direction": "inbound", "occurred_at": wire_time(m13["clock"]()),
            "content_asset_id": INTERACTION_CONTENT_ASSET, "summary": "客戶回覆表示已收到答覆",
        }, expected_version=latest["version"], idempotency_key="no-response-replied-interaction-001",
    )
    current = service.get_service_case(agent, case["id"]).data

    with _unchanged(m13), pytest.raises(ValidationError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(resolution_code="customer_no_response"),
            expected_version=current["version"], idempotency_key="no-response-replied-resolve-001",
        )
    assert failure.value.code == "customer_no_response_unsupported"


def test_resolve_rejects_refund_rejected_when_the_refund_is_actually_confirmed(m13, agent):
    """Codex retry finding 4: the linked refund is confirmed (paid out), not
    rejected -- storing resolution_code "refund_rejected" would misrepresent
    a successful refund as a denied one."""
    service = m13["service"]
    refund_outcomes = FakeRefundOutcomes()
    service.refund_outcomes = refund_outcomes
    contract, payment = str(uuid4()), str(uuid4())
    case = create_case(service, agent, "refund-rejected-claim-create-001", category="refund",
                       contract_id=contract, payment_id=payment).data
    refund_id = str(uuid4())
    refund_outcomes.link(TENANT, refund_id, CUSTOMER_ID, contract, payment, case_id=case["id"])
    refund_outcomes.set_status(TENANT, refund_id, "confirmed")

    with _unchanged(m13), pytest.raises(ValidationError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(linked_refund_id=refund_id, resolution_code="refund_rejected"),
            expected_version=case["version"], idempotency_key="refund-rejected-claim-resolve-001",
        )
    assert failure.value.code == "refund_rejected_unsupported"


# ---- unknown technical delivery result -----------------------------------

def test_resolve_blocked_while_latest_response_delivery_result_is_unknown(m13, agent, agent_two):
    """UC-14-C: "unknown 查原筆；只按安全條件重試" -- when the provider never
    confirms what happened to the last customer-facing response, the case
    must not be resolved as if it were answered. The "unknown" dispatch
    status is the exact value workers/tasks/service_cases/tasks.py's
    response-dispatch worker records once its lease retries are exhausted
    without a provider result; driving that worker is out of this module's
    write scope, so the real send_service_response chain is used to create
    the dispatch and only that one worker-owned field is set directly here."""
    service = m13["service"]
    case = create_case(service, agent, "dispatch-unknown-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "dispatch-unknown")

    def mark_unknown(state):
        state.response_dispatches[(TENANT, dispatch["id"])].status = "unknown"

    m13["repository"].atomic(mark_unknown)

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=latest["version"], idempotency_key="dispatch-unknown-resolve-001",
        )
    assert failure.value.code == "response_outcome_unknown"

    snapshot = m13["repository"].snapshot()
    assert not [r for (tenant, _), r in snapshot.case_resolutions.items() if tenant == TENANT and r.case_id == case["id"]]


def test_resolve_allowed_once_response_was_delivered_with_no_customer_reply(m13, agent, agent_two, messaging_adapter):
    """UC-14/S14.3 "客戶無回覆": delivered-but-unanswered is a *known* result,
    distinct from "unknown", so the case can still be resolved -- with its
    own resolution_code -- instead of being stuck open waiting for a reply
    that may never come."""
    service = m13["service"]
    case = create_case(service, agent, "dispatch-delivered-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "dispatch-delivered")
    _, attempt = _worker_send(m13, dispatch["id"])
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="dispatch-delivered-receipt-001")

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" in latest["allowed_actions"]
    version = latest["version"]
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(resolution_code="customer_no_response", customer_notice_evidence_id=RECEIPT_EVIDENCE),
        expected_version=version, idempotency_key="dispatch-delivered-resolve-001",
    ).data
    assert resolved["state"] == "resolved"


def test_resolve_allowed_after_an_explicit_delivery_failure(m13, agent, agent_two, messaging_adapter):
    """An explicit provider failure is also a known result; UC-14-C treats
    "失敗" as determinable (safe retry or closure), unlike truly "unknown"."""
    service = m13["service"]
    case = create_case(service, agent, "dispatch-failed-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "dispatch-failed")
    _, attempt = _worker_send(m13, dispatch["id"])
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "failed", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="dispatch-failed-receipt-001")

    latest = service.get_service_case(agent, case["id"]).data
    version = _log_outbound_notice(m13, agent, case["id"], latest["version"], "dispatch-failed")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(resolution_code="delivery_failed_handled"),
        expected_version=version, idempotency_key="dispatch-failed-resolve-001",
    ).data
    assert resolved["state"] == "resolved"


# ---- reopen keeps the same case lineage and stays idempotent -------------

def test_reopen_continues_the_same_case_row_and_replays_on_retry(m13, agent):
    """UC-14 "同一問題保持 case lineage": reopening must mutate the same case
    row rather than create a parallel case, and a retried reopen call with
    the same Idempotency-Key must replay instead of double-recording the SLA
    "reopened" event."""
    service = m13["service"]
    case = create_case(service, agent, "reopen-lineage-create-001").data
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "reopen-lineage")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(),
        expected_version=version, idempotency_key="reopen-lineage-resolve-001",
    ).data

    reopened = service.reopen_service_case(
        agent, case["id"], {"reason_code": "same_problem_recurred"},
        expected_version=resolved["version"], idempotency_key="reopen-lineage-reopen-001",
    ).data
    assert reopened["id"] == case["id"]

    snapshot = m13["repository"].snapshot()
    case_ids = {cid for (tenant, cid) in snapshot.cases if tenant == TENANT}
    assert case_ids == {case["id"]}

    replay = service.reopen_service_case(
        agent, case["id"], {"reason_code": "same_problem_recurred"},
        expected_version=resolved["version"], idempotency_key="reopen-lineage-reopen-001",
    )
    assert replay.idempotency_replayed is True
    assert replay.data == reopened

    snapshot = m13["repository"].snapshot()
    reopen_events = [
        e for (tenant, _), e in snapshot.sla_events.items()
        if tenant == TENANT and e.case_id == case["id"] and e.action == "reopened"
    ]
    assert len(reopen_events) == 1


# ---- customer_notice_evidence_id must cite this round's own evidence ----

def test_resolve_blocked_when_the_cited_notice_does_not_match_this_round_s_own_logged_contact(m13, agent):
    """Codex retry finding 1: a tenant asset existing at all is not proof of
    anything sent to this customer -- once the case has an actual outbound
    contact logged this round, resolve must cite *that* evidence, not an
    unrelated asset swapped in instead (the same "不可置換" principle already
    applied to a linked refund)."""
    service = m13["service"]
    case = create_case(service, agent, "notice-mismatch-create-001").data
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "notice-mismatch")

    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(customer_notice_evidence_id=CONTEXT_EVIDENCE),
            expected_version=version, idempotency_key="notice-mismatch-resolve-001",
        )
    assert failure.value.code == "customer_notice_mismatch"

    snapshot = m13["repository"].snapshot()
    stored = snapshot.cases[(TENANT, case["id"])]
    assert stored.status != "resolved"
    assert not [r for (tenant, _), r in snapshot.case_resolutions.items() if tenant == TENANT and r.case_id == case["id"]]


def test_resolve_allowed_when_the_cited_notice_matches_this_round_s_own_logged_contact(m13, agent):
    service = m13["service"]
    case = create_case(service, agent, "notice-match-create-001").data
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "notice-match")

    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(customer_notice_evidence_id=NOTICE_EVIDENCE),
        expected_version=version, idempotency_key="notice-match-resolve-001",
    ).data
    assert resolved["state"] == "resolved"


def test_resolve_blocked_when_resolve_reuses_a_previous_round_s_notice_evidence(m13, agent):
    """Codex retry finding 1: reopening a case does not reset what counts as
    "this round's own" evidence -- citing the exact asset a previous
    resolution on this case already used would carry stale "本輪之前" proof
    into a round that needs its own result (UC-14 "同問題重開沿用原案")."""
    service = m13["service"]
    case = create_case(service, agent, "notice-stale-create-001").data
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "notice-stale")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(),
        expected_version=version, idempotency_key="notice-stale-resolve-001",
    ).data

    reopened = service.reopen_service_case(
        agent, case["id"], {"reason_code": "same_problem_recurred"},
        expected_version=resolved["version"], idempotency_key="notice-stale-reopen-001",
    ).data

    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=reopened["version"], idempotency_key="notice-stale-resolve-002",
        )
    assert failure.value.code == "customer_notice_stale"

    snapshot = m13["repository"].snapshot()
    resolutions = [r for (tenant, _), r in snapshot.case_resolutions.items() if tenant == TENANT and r.case_id == case["id"]]
    assert len(resolutions) == 1


# ---- a retried resolve after a lost response replays, writing only once --

def test_resolve_retried_with_the_same_key_and_body_after_a_lost_response_writes_only_once(m13, agent):
    """Codex retry finding 1: a client that sent resolve_service_case, never
    saw the (successful) response and retries with the identical
    Idempotency-Key and the identical body must get a clean replay of the
    original result, not a second CaseResolution/SLA/audit/outbox entry --
    the failure mode this guards against is the *previous* bug where the
    admin UI minted a brand new customer_notice_evidence_id on every retry,
    turning an identical retry into a different request body."""
    service = m13["service"]
    case = create_case(service, agent, "resolve-replay-create-001").data
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "resolve-replay")
    body = _resolve_body()
    first = service.resolve_service_case(
        agent, case["id"], body, expected_version=version, idempotency_key="resolve-replay-resolve-001",
    )
    assert first.idempotency_replayed is False
    assert first.data["state"] == "resolved"

    retry = service.resolve_service_case(
        agent, case["id"], body, expected_version=version, idempotency_key="resolve-replay-resolve-001",
    )
    assert retry.idempotency_replayed is True
    assert retry.data == first.data

    snapshot = m13["repository"].snapshot()
    resolutions = [r for (tenant, _), r in snapshot.case_resolutions.items() if tenant == TENANT and r.case_id == case["id"]]
    assert len(resolutions) == 1
    resolved_events = [
        e for (tenant, _), e in snapshot.outbox.items()
        if tenant == TENANT and e.aggregate_id == case["id"] and e.event_type == "support.case_resolved"
    ]
    assert len(resolved_events) == 1


# ---- finance.refund_confirmed attributes to the right case, never overwrites

def test_consumer_refund_confirmation_matches_by_originating_payment_not_just_shared_contract(m13, agent):
    """Codex retry finding 3: workers/tasks/service_cases/consumer.py matched
    finance.refund_confirmed to a case only by a shared contract_id, so a
    second, unrelated confirmed refund on the same contract (a different
    case's own originating payment) silently overwrote the first case's
    already-linked refund."""
    service = m13["service"]
    feed = FakeRefundOutcomes()
    consumer = M13EventConsumer(m13["repository"], feed)
    contract_id = str(uuid4())
    payment_a = str(uuid4())
    payment_b = str(uuid4())
    case_a = create_case(
        service, agent, "consumer-refund-a-create-001", category="refund", contract_id=contract_id, payment_id=payment_a,
    ).data
    case_b = create_case(
        service, agent, "consumer-refund-b-create-001", category="refund", contract_id=contract_id, payment_id=payment_b,
    ).data

    def refund_envelope(refund_id, payment_id, sequence):
        payload = {
            "refund_id": refund_id, "contract_id": contract_id, "original_payment_id": payment_id,
            "allocation_snapshot_id": str(uuid4()), "confirmed_at": wire_time(NOW),
        }
        return {
            "event_id": str(uuid4()), "event_type": "finance.refund_confirmed", "schema_version": "1.0.0", "tenant_id": TENANT,
            "producer": "M14", "aggregate_type": "refund", "aggregate_id": refund_id, "aggregate_version": 1,
            "sequence_no": sequence, "occurred_at": wire_time(NOW), "emitted_at": wire_time(NOW),
            "correlation_id": str(uuid4()), "causation_id": None, "idempotency_key": f"consumer-refund-event-{sequence:03d}",
            "classification": "customer_confidential", "payload_sha256": canonical_hash(payload), "payload": payload,
        }

    refund_a = str(uuid4())
    feed.link(TENANT, refund_a, CUSTOMER_ID, contract_id, payment_a, case_id=case_a["id"])
    feed.set_status(TENANT, refund_a, "confirmed")
    result_a = consumer.consume(refund_envelope(refund_a, payment_a, 1))
    assert result_a.result_code == "refund_link_confirmed:1"

    refund_b = str(uuid4())
    feed.link(TENANT, refund_b, CUSTOMER_ID, contract_id, payment_b, case_id=case_b["id"])
    feed.set_status(TENANT, refund_b, "confirmed")
    result_b = consumer.consume(refund_envelope(refund_b, payment_b, 1))
    assert result_b.result_code == "refund_link_confirmed:1"

    snapshot = m13["repository"].snapshot()
    assert snapshot.cases[(TENANT, case_a["id"])].linked_refund_id == refund_a
    assert snapshot.cases[(TENANT, case_b["id"])].linked_refund_id == refund_b


def test_consumer_holds_back_a_refund_link_when_a_wired_port_reports_a_different_owner(m13, agent):
    """Codex five-review finding 3 (remaining): finance.refund_confirmed's
    own payload has no customer_id, so matching by a shared contract_id/
    payment_id string alone could link the same refund to two different
    customers' cases that happen to share that contract/payment data entry.
    Omitting customer_id from the event must not be read as "cannot
    conflict, link it" -- once a RefundOutcomePort is wired, the consumer
    must use its owner() query the same way the manual resolve path's
    verified_refund already does, and hold back (not link) any
    candidate whose own customer does not match the refund's actual
    owner."""
    service = m13["service"]
    consumer = M13EventConsumer(m13["repository"])
    refund_outcomes = FakeRefundOutcomes()
    consumer.refund_outcomes = refund_outcomes
    contract_id = str(uuid4())
    payment_id = str(uuid4())
    case_a = create_case(
        service, agent, "consumer-owner-a-create-001",
        category="refund", customer_id=CUSTOMER_ID, contract_id=contract_id, payment_id=payment_id,
    ).data
    case_b = create_case(
        service, agent, "consumer-owner-b-create-001",
        category="refund", customer_id=CUSTOMER_ID_TWO, contract_id=contract_id, payment_id=payment_id,
    ).data

    refund_id = str(uuid4())
    refund_outcomes.link(TENANT, refund_id, CUSTOMER_ID, contract_id, payment_id, case_id=case_a["id"])
    refund_outcomes.set_status(TENANT, refund_id, "confirmed")
    payload = {
        "refund_id": refund_id, "contract_id": contract_id, "original_payment_id": payment_id,
        "allocation_snapshot_id": str(uuid4()), "confirmed_at": wire_time(NOW),
    }
    envelope = {
        "event_id": str(uuid4()), "event_type": "finance.refund_confirmed", "schema_version": "1.0.0", "tenant_id": TENANT,
        "producer": "M14", "aggregate_type": "refund", "aggregate_id": refund_id, "aggregate_version": 1,
        "sequence_no": 1, "occurred_at": wire_time(NOW), "emitted_at": wire_time(NOW),
        "correlation_id": str(uuid4()), "causation_id": None, "idempotency_key": "consumer-owner-event-001",
        "classification": "customer_confidential", "payload_sha256": canonical_hash(payload), "payload": payload,
    }
    result = consumer.consume(envelope)
    assert result.result_code == "refund_link_confirmed:1"

    snapshot = m13["repository"].snapshot()
    assert snapshot.cases[(TENANT, case_a["id"])].linked_refund_id == refund_id
    assert snapshot.cases[(TENANT, case_b["id"])].linked_refund_id is None


def test_consumer_without_port_leaves_both_cases_unchanged(m13, agent):
    service = m13["service"]
    consumer = M13EventConsumer(m13["repository"])
    assert consumer.refund_outcomes is None
    contract_id = str(uuid4())
    payment_id = str(uuid4())
    case_a = create_case(
        service, agent, "consumer-noport-a-create-001",
        category="refund", customer_id=CUSTOMER_ID, contract_id=contract_id, payment_id=payment_id,
    ).data
    case_b = create_case(
        service, agent, "consumer-noport-b-create-001",
        category="refund", customer_id=CUSTOMER_ID_TWO, contract_id=contract_id, payment_id=payment_id,
    ).data

    refund_id = str(uuid4())
    payload = {
        "refund_id": refund_id, "contract_id": contract_id, "original_payment_id": payment_id,
        "allocation_snapshot_id": str(uuid4()), "confirmed_at": wire_time(NOW),
    }
    envelope = {
        "event_id": str(uuid4()), "event_type": "finance.refund_confirmed", "schema_version": "1.0.0", "tenant_id": TENANT,
        "producer": "M14", "aggregate_type": "refund", "aggregate_id": refund_id, "aggregate_version": 1,
        "sequence_no": 1, "occurred_at": wire_time(NOW), "emitted_at": wire_time(NOW),
        "correlation_id": str(uuid4()), "causation_id": None, "idempotency_key": "consumer-noport-event-001",
        "classification": "customer_confidential", "payload_sha256": canonical_hash(payload), "payload": payload,
    }
    before = _writes(m13)
    assert consumer.consume(envelope).status == "retry"
    assert _writes(m13) == before


# ---- a receipt only clears the unknown-result block when it actually matches

def test_resolve_allowed_after_a_delayed_receipt_matches_the_dead_lettered_attempt(m13, agent, agent_two, messaging_adapter):
    """Codex retry finding 4: a worker dead-letters an attempt as
    "provider_unknown"; once a receipt arrives that genuinely matches *that*
    attempt's own provider_request_id, the stale error marker must clear so
    resolve is no longer blocked by a result that has since been confirmed."""
    service = m13["service"]
    case = create_case(service, agent, "delayed-receipt-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "delayed-receipt")
    provider = LocalMessagingProvider()
    provider.failure_mode = "unknown"
    sender = ResponseDispatchSender(m13["repository"], provider, max_attempts=1)
    result = sender.run_once("worker-1")
    assert result.dead_lettered == 1

    snapshot = m13["repository"].snapshot()
    attempt = next(a for (tenant, _), a in snapshot.response_attempts.items() if tenant == TENANT and a.response_id == dispatch["id"])

    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="delayed-receipt-receipt-001")

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" in latest["allowed_actions"]
    version = _log_outbound_notice(m13, agent, case["id"], latest["version"], "delayed-receipt")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(),
        expected_version=version, idempotency_key="delayed-receipt-resolve-001",
    ).data
    assert resolved["state"] == "resolved"


def test_resolve_stays_blocked_when_the_receipt_does_not_match_the_dead_lettered_attempt(m13, agent, agent_two, messaging_adapter):
    """Codex retry finding 4: an unrelated receipt (a provider_message_ref
    that does not correspond to any of this dispatch's recorded attempts)
    must not clear the unknown-result block."""
    service = m13["service"]
    case = create_case(service, agent, "unrelated-receipt-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "unrelated-receipt")
    provider = LocalMessagingProvider()
    provider.failure_mode = "unknown"
    sender = ResponseDispatchSender(m13["repository"], provider, max_attempts=1)
    result = sender.run_once("worker-1")
    assert result.dead_lettered == 1

    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": "unrelated-ref-never-sent",
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="unrelated-receipt-receipt-001")

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    with _unchanged(m13), pytest.raises(ConflictError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(),
            expected_version=latest["version"], idempotency_key="unrelated-receipt-resolve-001",
        )
    assert failure.value.code == "response_outcome_unknown"


def test_resolve_does_not_treat_the_dispatch_as_delivered_once_a_later_matching_receipt_reports_failure(m13, agent, agent_two, messaging_adapter):
    """Codex retry finding 4 (round 4, adjacent reproduction): an unrelated
    receipt arriving first must not poison dispatch.status to "delivered" --
    that let a *later*, correctly matched receipt reporting the attempt's
    real "failed" outcome be silently discarded by _apply_receipt's own
    "never downgrade from delivered" rule, leaving the case able to claim
    customer_no_response for a response that was never actually delivered."""
    service = m13["service"]
    case = create_case(service, agent, "poisoned-receipt-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "poisoned-receipt")
    provider = LocalMessagingProvider()
    provider.failure_mode = "unknown"
    sender = ResponseDispatchSender(m13["repository"], provider, max_attempts=1)
    result = sender.run_once("worker-1")
    assert result.dead_lettered == 1

    snapshot = m13["repository"].snapshot()
    attempt = next(a for (tenant, _), a in snapshot.response_attempts.items() if tenant == TENANT and a.response_id == dispatch["id"])

    # An unrelated receipt (wrong ref, reporting "delivered") arrives first --
    # must not move dispatch.status away from its real dead-lettered outcome.
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": "unrelated-ref-never-sent",
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="poisoned-receipt-wrong-ref-001")
    mid_snapshot = m13["repository"].snapshot()
    assert mid_snapshot.response_dispatches[(TENANT, dispatch["id"])].status != "delivered"

    # The attempt's own, correctly matched receipt then reports the real outcome: failed.
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "failed", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="poisoned-receipt-true-ref-001")

    final_snapshot = m13["repository"].snapshot()
    assert final_snapshot.response_dispatches[(TENANT, dispatch["id"])].status == "failed"

    latest = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" not in latest["allowed_actions"]
    version = _log_outbound_notice(m13, agent, case["id"], latest["version"], "poisoned-receipt")
    with _unchanged(m13), pytest.raises(ValidationError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(resolution_code="customer_no_response"),
            expected_version=version, idempotency_key="poisoned-receipt-resolve-001",
        )
    assert failure.value.code == "customer_no_response_unsupported"

    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(resolution_code="fixed"),
        expected_version=version, idempotency_key="poisoned-receipt-resolve-002",
    ).data
    assert resolved["state"] == "resolved"


# ---- customer_no_response/customer_rejected must match this round's own evidence

def test_resolve_rejects_customer_no_response_when_the_reply_has_the_same_timestamp_as_delivery(m13, agent, agent_two, messaging_adapter):
    """Codex retry finding 5: an inbound interaction recorded with the exact
    same occurred_at as the delivered dispatch cannot be assumed to precede
    it -- requiring it to be *strictly* later let a same-instant reply be
    ignored."""
    service = m13["service"]
    case = create_case(service, agent, "same-instant-reply-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "same-instant-reply")
    _, attempt = _worker_send(m13, dispatch["id"])
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="same-instant-reply-receipt-001")
    latest = service.get_service_case(agent, case["id"]).data
    service.add_case_interaction(
        agent, case["id"], {
            "channel": "email", "direction": "inbound", "occurred_at": wire_time(NOW),
            "content_asset_id": INTERACTION_CONTENT_ASSET, "summary": "客戶同時間回覆",
        }, expected_version=latest["version"], idempotency_key="same-instant-reply-interaction-001",
    )
    current = service.get_service_case(agent, case["id"]).data

    with _unchanged(m13), pytest.raises(ValidationError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(resolution_code="customer_no_response"),
            expected_version=current["version"], idempotency_key="same-instant-reply-resolve-001",
        )
    assert failure.value.code == "customer_no_response_unsupported"


def test_resolve_rejects_customer_no_response_when_the_delivered_response_predates_the_reopen(m13, agent, agent_two, messaging_adapter):
    """Codex retry finding 5: a dispatch delivered in a *previous* round
    must not satisfy customer_no_response after the case is reopened --
    this round needs its own delivered result, the same "同問題重開...需要
    自己的結果" principle already applied to notice evidence."""
    service = m13["service"]
    case = create_case(service, agent, "reopened-no-response-create-001").data
    dispatch = _send_response(m13, agent, agent_two, case, "reopened-no-response")
    _, attempt = _worker_send(m13, dispatch["id"])
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="reopened-no-response-receipt-001")
    latest = service.get_service_case(agent, case["id"]).data
    version = latest["version"]
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(resolution_code="customer_no_response", customer_notice_evidence_id=RECEIPT_EVIDENCE),
        expected_version=version, idempotency_key="reopened-no-response-resolve-001",
    ).data
    assert resolved["state"] == "resolved"

    m13["clock"].advance(10)
    reopened = service.reopen_service_case(
        agent, case["id"], {"reason_code": "same_problem_recurred"},
        expected_version=resolved["version"], idempotency_key="reopened-no-response-reopen-001",
    ).data

    m13["clock"].advance(60)
    version = _log_outbound_notice(m13, agent, case["id"], reopened["version"], "reopened-no-response-round2")

    with _unchanged(m13), pytest.raises(ValidationError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(resolution_code="customer_no_response"),
            expected_version=version, idempotency_key="reopened-no-response-resolve-002",
        )
    assert failure.value.code == "customer_no_response_unsupported"


def test_resolve_rejects_customer_rejected_without_any_logged_customer_response(m13, agent):
    """Codex retry finding 5: nothing from the customer was ever logged this
    round, so claiming customer_rejected (客戶拒絕) is not a result this case
    actually has."""
    service = m13["service"]
    case = create_case(service, agent, "customer-rejected-claim-create-001").data

    with _unchanged(m13), pytest.raises(ValidationError) as failure:
        service.resolve_service_case(
            agent, case["id"], _resolve_body(resolution_code="customer_rejected"),
            expected_version=case["version"], idempotency_key="customer-rejected-claim-resolve-001",
        )
    assert failure.value.code == "customer_rejected_unsupported"


def test_resolve_allowed_for_customer_rejected_once_the_customer_actually_responded(m13, agent):
    service = m13["service"]
    case = create_case(service, agent, "customer-rejected-real-create-001").data
    reply = service.add_case_interaction(
        agent, case["id"], {
            "channel": "email", "direction": "inbound", "occurred_at": wire_time(NOW),
            "content_asset_id": INTERACTION_CONTENT_ASSET, "summary": "客戶明確表示不接受處置方案",
        }, expected_version=case["version"], idempotency_key="customer-rejected-real-interaction-001",
    )
    service.contact_evidence.attest(TENANT, case["id"], reply.data["id"], INTERACTION_CONTENT_ASSET, "customer_rejected")
    current = service.get_service_case(agent, case["id"]).data
    version = _log_outbound_notice(m13, agent, case["id"], current["version"], "customer-rejected-real")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(resolution_code="customer_rejected"),
        expected_version=version, idempotency_key="customer-rejected-real-resolve-001",
    ).data
    assert resolved["state"] == "resolved"


# ---- reopen persists its own note and evidence, not only the reason_code -

def test_reopen_persists_note_and_evidence_asset_ids_for_the_reopen_reason(m13, agent):
    """Codex retry finding 5: reopen_service_case validated note and
    evidence_asset_ids (checking the referenced assets exist) but then
    discarded both, leaving only the free-text reason_code as any record of
    why the case was reopened."""
    service = m13["service"]
    case = create_case(service, agent, "reopen-evidence-create-001").data
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "reopen-evidence")
    resolved = service.resolve_service_case(
        agent, case["id"], _resolve_body(),
        expected_version=version, idempotency_key="reopen-evidence-resolve-001",
    ).data

    reopened = service.reopen_service_case(
        agent, case["id"], {
            "reason_code": "customer_disputes_resolution", "note": "客戶來信表示退款金額仍不正確",
            "evidence_asset_ids": [REOPEN_EVIDENCE],
        },
        expected_version=resolved["version"], idempotency_key="reopen-evidence-reopen-001",
    ).data
    assert reopened["state"] == "reopened"

    snapshot = m13["repository"].snapshot()
    reopen_events = [
        e for (tenant, _), e in snapshot.sla_events.items()
        if tenant == TENANT and e.case_id == case["id"] and e.action == "reopened"
    ]
    assert len(reopen_events) == 1
    assert reopen_events[0].note == "客戶來信表示退款金額仍不正確"
    assert reopen_events[0].evidence_asset_ids == [REOPEN_EVIDENCE]


# ---- collateral fix: DependencyUnavailableError was never imported -------

def test_fulfillment_recording_reports_a_named_dependency_error_when_evidence_is_unavailable(m13, agent):
    """Regression: service.py raised DependencyUnavailableError at this call
    site without importing it from .domain, so an advisory case created
    without a wired ServiceEvidencePort failed with a bare NameError instead
    of the intended 503 dependency-unavailable response. The case is crafted
    directly in the repository (as test_m13_security_automation.py's
    "hard_block" test does) because creating one through create_service_case
    itself requires a *working* ServiceEvidencePort, which is exactly the
    dependency this test needs absent."""
    service = m13["service"]
    assert service.service_evidence is None

    def inject(state):
        contract_id = str(uuid4())
        case = ServiceCase(
            id=str(uuid4()), tenant_id=TENANT, case_number="SC-TESTFIX01", version=1,
            created_at=NOW, updated_at=NOW, status="assigned", customer_id=CUSTOMER_ID,
            intake_channel="web", category="contract", subject="advisory fulfillment regression",
            description="contract fulfillment regression probe", priority="normal",
            sla_policy_version="m13-sla-v1", first_response_due_at=NOW, resolution_due_at=NOW,
            contract_id=contract_id, service_origin="contract_service", assignee_id=agent.actor_id,
        )
        state.cases[(TENANT, case.id)] = case
        return case

    case = m13["repository"].atomic(inject)
    with _unchanged(m13), pytest.raises(DependencyUnavailableError):
        service.record_service_fulfillment(
            agent, case.id,
            {"occurred_at": wire_time(NOW), "minutes_spent": 30, "outcome": "review_completed", "outcome_summary": "regression probe"},
            expected_version=1, idempotency_key="fulfillment-no-evidence-001",
        )


@contextmanager
def _unchanged(m13):
    before = _writes(m13)
    yield
    assert _writes(m13) == before


def _writes(m13):
    snapshot = m13["repository"].snapshot()
    return (
        {k: (v.version, v.status, v.linked_refund_id) for k, v in snapshot.cases.items()},
        snapshot.case_resolutions, snapshot.outbox, snapshot.sla_events,
        [e for e in snapshot.audit_events if e.result == "succeeded" and e.action in
         {"m13.resolve_service_case", "m13.reopen_service_case"}],
    )


@pytest.mark.parametrize("entry", ["event", "first", "omitted"])
def test_sixth_review_shared_payment(m13, agent, entry):
    from tests.modules.service_cases.test_m13_contract_worker_http import incoming

    service = m13["service"]
    feed = service.refund_outcomes = FakeRefundOutcomes()
    consumer = M13EventConsumer(m13["repository"], feed)
    contract, payment, refund = (str(uuid4()) for _ in range(3))
    a, b = [
        create_case(service, agent, f"shared-create-{customer}", category="refund",
                    customer_id=customer, contract_id=contract, payment_id=payment).data
        for customer in (CUSTOMER_ID, CUSTOMER_ID_TWO)
    ]
    version = _log_outbound_notice(m13, agent, b["id"], b["version"], "shared-b")
    feed.set_status(TENANT, refund, "confirmed")
    event = incoming("finance.refund_confirmed", "M14", "refund", refund, 1, {
        "refund_id": refund, "contract_id": contract, "original_payment_id": payment,
        "allocation_snapshot_id": str(uuid4()), "confirmed_at": wire_time(NOW),
    })
    if entry == "omitted":
        feed.link(TENANT, refund, CUSTOMER_ID_TWO, contract, payment, case_id=b["id"])
        assert consumer.consume(event).result_code == "refund_link_confirmed:1"
        version += 1
        feed.link(TENANT, refund, CUSTOMER_ID, contract, payment, case_id=a["id"])

    before = _writes(m13)
    if entry == "event":
        assert consumer.consume(event).status == "retry"
    else:
        body = _resolve_body(linked_refund_id=refund) if entry == "first" else _resolve_body()
        with _unchanged(m13), pytest.raises(ConflictError, match="refund"):
            service.resolve_service_case(agent, b["id"], body, expected_version=version,
                                         idempotency_key="shared-blocked-001")
        assert "resolve_service_case" not in service.get_service_case(agent, b["id"]).data["allowed_actions"]
    assert _writes(m13) == before
    feed.link(TENANT, refund, CUSTOMER_ID_TWO, contract, payment, case_id=b["id"])
    if entry == "event":
        assert consumer.consume(event).result_code == "refund_link_confirmed:1"
        assert service.get_service_case(agent, a["id"]).data["linked_refund_id"] is None
        version += 1
    resolved = service.resolve_service_case(
        agent, b["id"], _resolve_body(linked_refund_id=refund) if entry == "first" else _resolve_body(),
        expected_version=version, idempotency_key="shared-recovered-001",
    ).data
    assert resolved["linked_refund_id"] == refund
    assert next(iter(_writes(m13)[1].values())).linked_refund_id == refund


def _escalate(m13, agent, case, queue, reason):
    return m13["service"].escalate_service_case(agent, case["id"], {
        "target_queue": queue, "reason_code": reason, "due_at": wire_time(m13["clock"]()),
        "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
    }, expected_version=case["version"], idempotency_key=f"route-{uuid4()}").data


def _blocked(m13, agent, case, code, **changes):
    with _unchanged(m13), pytest.raises((ValidationError, ConflictError, DependencyUnavailableError)) as error:
        m13["service"].resolve_service_case(
            agent, case["id"], _resolve_body(**changes), expected_version=case["version"],
            idempotency_key=f"refuse-{uuid4()}",
        )
    assert error.value.code == code


def test_sixth_review_technical_handoff(m13, agent, agent_two, messaging_adapter):
    service = m13["service"]
    case = create_case(service, agent, "technical-repair-001", category="access").data
    case = _escalate(m13, agent, case, "technical", "repair_login_required")
    case = _escalate(m13, agent, case, "service_supervisor", "needs_supervisor")
    dispatch = _send_response(m13, agent, agent_two, case, "technical-check")
    _, attempt = _worker_send(m13, dispatch["id"])
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "sent", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="technical-check-receipt")
    case = service.get_service_case(agent, case["id"]).data
    _log_outbound_notice(m13, agent, case["id"], case["version"], "repair-notice")
    case = service.get_service_case(agent, case["id"]).data
    _blocked(m13, agent, case, "technical_result_pending")
    assert "resolve_service_case" not in case["allowed_actions"]
    events = [e for e in m13["repository"].snapshot().sla_events.values() if e.action == "escalated"]
    assert events[0].reason_code == "repair_login_required"
    service.technical_results.set_result(TENANT, case["id"], events[1].id, "completed")
    _blocked(m13, agent, case, "technical_result_pending")
    service.technical_results.set_result(TENANT, case["id"], events[0].id, "completed")
    assert "resolve_service_case" in service.get_service_case(agent, case["id"]).data["allowed_actions"]
    assert service.resolve_service_case(agent, case["id"], _resolve_body(), expected_version=case["version"],
                                        idempotency_key="technical-resolve-001").data["state"] == "resolved"


def test_sixth_review_invoice_only(m13, agent):
    service = m13["service"]
    case = create_case(service, agent, "invoice-only-001").data
    case = _escalate(m13, agent, case, "finance", "invoice_copy_only")
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "invoice-copy")
    assert service.resolve_service_case(
        agent, case["id"], _resolve_body(follow_up_due_at=wire_time(NOW + timedelta(days=1))),
        expected_version=version, idempotency_key="invoice-resolve-001",
    ).data["state"] == "resolved"
    assert next(iter(m13["repository"].snapshot().case_resolutions.values())).follow_up_due_at


def _reported(m13, agent, agent_two, messaging_adapter, case, key, status="delivered",
              asset=RECEIPT_EVIDENCE, unknown=False, attempts=1):
    sent = _send_response(m13, agent, agent_two, case, key)
    _, attempt = _worker_send(m13, sent["id"], failure_mode="unknown" if unknown else None, max_attempts=attempts)
    if unknown:
        latest = m13["service"].get_service_case(agent, case["id"]).data
        _blocked(m13, agent, latest, "response_outcome_unknown", customer_notice_evidence_id=asset)
    m13["assets"].add(TENANT, asset)
    assert receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": sent["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": status, "provider_occurred_at": wire_time(m13["clock"]()), "provider_receipt_asset_id": asset,
    }, idempotency_key=f"receipt-{key}").data["status"] == "accepted"
    draft = m13["repository"].snapshot().response_drafts[TENANT, sent["draft_id"]]
    return m13["service"].get_service_case(agent, case["id"]).data, draft.content_asset_id


@pytest.mark.parametrize("attempts", [1, 3])
def test_sixth_review_matched_receipt(m13, agent, agent_two, messaging_adapter, attempts):
    service = m13["service"]
    case = create_case(service, agent, "original-receipt-case").data
    case, _ = _reported(m13, agent, agent_two, messaging_adapter, case, "matched", unknown=True, attempts=attempts)
    assert service.resolve_service_case(
        agent, case["id"], _resolve_body(customer_notice_evidence_id=RECEIPT_EVIDENCE),
        expected_version=case["version"], idempotency_key="original-receipt-resolve",
    ).data["state"] == "resolved"


def test_sixth_review_wrong_dispatch(m13, agent, agent_two, messaging_adapter):
    case = create_case(m13["service"], agent, "wrong-dispatch-case").data
    case, _ = _reported(m13, agent, agent_two, messaging_adapter, case, "first-delivered")
    m13["clock"].advance(60)
    other = str(uuid4())
    case, draft = _reported(m13, agent, agent_two, messaging_adapter, case, "second-sent", "sent", other)
    for asset in (draft, other):
        _blocked(m13, agent, case, "customer_no_response_unsupported",
                 customer_notice_evidence_id=asset, resolution_code="customer_no_response")


@pytest.mark.parametrize("problem", ["blank", "agreement", "old_delivery", "self_report"])
def test_sixth_review_notice_claim(m13, agent, agent_two, messaging_adapter, problem):
    service = m13["service"]
    case = create_case(service, agent, "notice-claim-case").data
    if problem == "self_report":
        service.add_case_interaction(agent, case["id"], {
            "channel": "email", "direction": "outbound", "occurred_at": wire_time(NOW),
            "content_asset_id": CONTEXT_EVIDENCE, "summary": "尚未聯繫，正在核對",
        }, expected_version=case["version"], idempotency_key="self-report-001")
        case = service.get_service_case(agent, case["id"]).data
        _blocked(m13, agent, case, "customer_notice_mismatch", customer_notice_evidence_id=CONTEXT_EVIDENCE)
    if problem == "old_delivery":
        case, _ = _reported(m13, agent, agent_two, messaging_adapter, case, "old-delivered")
        version = _log_outbound_notice(m13, agent, case["id"], case["version"], "old-notice", asset=REOPEN_EVIDENCE)
        done = service.resolve_service_case(agent, case["id"], _resolve_body(customer_notice_evidence_id=REOPEN_EVIDENCE),
                                            expected_version=version, idempotency_key="old-resolution").data
        case = service.reopen_service_case(agent, case["id"], {"reason_code": "same_problem_recurred"},
                                           expected_version=done["version"], idempotency_key="same-time-reopen").data
        m13["clock"].advance(60)
    _log_outbound_notice(m13, agent, case["id"], case["version"], "claim-notice")
    case = service.get_service_case(agent, case["id"]).data
    if problem == "agreement":
        service.add_case_interaction(agent, case["id"], {
            "channel": "email", "direction": "inbound", "occurred_at": wire_time(NOW),
            "content_asset_id": INTERACTION_CONTENT_ASSET, "summary": "我同意這個處置，已恢復登入，謝謝",
        }, expected_version=case["version"], idempotency_key="agreement-reply")
        case = service.get_service_case(agent, case["id"]).data
        _blocked(m13, agent, case, "customer_rejected_unsupported", resolution_code="customer_rejected")
    if problem == "blank":
        _blocked(m13, agent, case, "validation_failed", resolution_summary="  \n ")
    if problem == "old_delivery":
        _blocked(m13, agent, case, "customer_no_response_unsupported", resolution_code="customer_no_response")
        _blocked(m13, agent, case, "customer_notice_mismatch", customer_notice_evidence_id=RECEIPT_EVIDENCE)
    assert service.resolve_service_case(agent, case["id"], _resolve_body(), expected_version=case["version"],
                                        idempotency_key="confirmed-notice").data["state"] == "resolved"


@pytest.mark.parametrize("operation", ["resolve_service_case", "reopen_service_case"])
def test_closure_controller_contract(m13, agent, supervisor, operation):
    from modules.service_cases.http import M13Controller

    service = m13["service"]
    case = create_case(service, agent, "controller-closure").data
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "controller")
    body = _resolve_body(follow_up_due_at=wire_time(NOW + timedelta(days=2)))
    if operation == "reopen_service_case":
        version = service.resolve_service_case(
            agent, case["id"], body, expected_version=version, idempotency_key="controller-first",
        ).data["version"]
        body = {"reason_code": "same_problem_recurred", "note": "修復後仍有同樣問題"}
    controller = M13Controller(service)

    def call(actor, expected=version, request=body):
        headers = {"Idempotency-Key": "controller-action"}
        if expected is not None:
            headers["If-Match"] = f'"{expected}"'
        return controller.handle(operation, actor, path={"case_id": case["id"]}, body=request, headers=headers)

    with _unchanged(m13):
        assert call(supervisor).status == 403
        assert call(agent, None).status == 428
        assert call(agent, version + 1).status == 412
    success = call(agent)
    assert success.status == 200 and success.body["id"] == case["id"]
    assert success.headers["ETag"] == f'"{version + 1}"'
    with _unchanged(m13):
        assert call(agent, None).status == 428
        replay = call(agent)
        assert replay.headers["ETag"] == success.headers["ETag"]
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert replay.body == success.body
        changed = "note" if operation == "reopen_service_case" else "resolution_summary"
        assert call(agent, request={**body, changed: "不同說明"}).status == 409
        revoked = ActorContext(TENANT, agent.actor_id, supervisor.roles, principal_type="staff")
        assert call(revoked).status == 403
    snapshot = m13["repository"].snapshot()
    assert len([a for a in snapshot.audit_events if a.result == "succeeded" and a.action == f"m13.{operation}"]) == 1
    assert len(snapshot.case_resolutions) == 1
    assert next(iter(snapshot.case_resolutions.values())).follow_up_due_at == NOW + timedelta(days=2)
    assert len([event for event in snapshot.outbox.values() if event.event_type == "support.case_resolved"]) == 1
    assert sum(event.action == "reopened" for event in snapshot.sla_events.values()) == (operation == "reopen_service_case")


def test_observation_window_and_second_dispatch_recovery(m13, agent, agent_two, messaging_adapter):
    service = m13["service"]
    case = create_case(service, agent, "observation-window").data
    case, _ = _reported(m13, agent, agent_two, messaging_adapter, case, "observation-a")
    m13["clock"].advance(60)
    second = str(uuid4())
    case, _ = _reported(m13, agent, agent_two, messaging_adapter, case, "observation-b", "sent", second)
    claim = dict(resolution_code="customer_no_response", customer_notice_evidence_id=second)
    _blocked(m13, agent, case, "customer_no_response_unsupported", **claim)
    last = list(m13["repository"].snapshot().response_attempts.values())[-1]
    assert receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": last.response_id, "provider_message_ref": last.provider_request_id,
        "provider_status": "delivered", "provider_occurred_at": wire_time(m13["clock"]()),
        "provider_receipt_asset_id": second,
    }, idempotency_key="observation-delivery").data["status"] == "accepted"
    for window in [None, timedelta(minutes=5)]:
        service.no_response_after = window
        _blocked(m13, agent, case, "customer_no_response_unsupported", **claim)
    m13["clock"].advance(300)
    service.resolve_service_case(agent, case["id"], _resolve_body(**claim),
                                 expected_version=case["version"], idempotency_key="observation-resolve")
    stored = next(iter(m13["repository"].snapshot().case_resolutions.values()))
    assert (stored.resolution_code, stored.customer_notice_evidence_id) == ("customer_no_response", second)


def test_reopened_repair_requires_fresh_result_even_at_same_time(m13, agent):
    service = m13["service"]
    case = create_case(service, agent, "reopened-repair-case", category="access").data
    case = _escalate(m13, agent, case, "technical", "repair_login_required")
    task = next(e for e in m13["repository"].snapshot().sla_events.values() if e.action == "escalated")
    service.technical_results.set_result(TENANT, case["id"], task.id, "completed")
    version = _log_outbound_notice(m13, agent, case["id"], case["version"], "original-repair")
    done = service.resolve_service_case(agent, case["id"], _resolve_body(), expected_version=version,
                                        idempotency_key="repair-first-resolution").data
    service.reopen_service_case(agent, case["id"], {"reason_code": "same_problem_recurred", "note": "登入問題復發"},
                                expected_version=done["version"], idempotency_key="repair-reopen")
    new_asset = m13["assets"].store(TENANT, "second call")
    _log_outbound_notice(m13, agent, case["id"], done["version"] + 1, "repair-again", asset=new_asset)
    case = service.get_service_case(agent, case["id"]).data
    _blocked(m13, agent, case, "technical_result_pending", customer_notice_evidence_id=new_asset)
    reopened = next(e for e in m13["repository"].snapshot().sla_events.values() if e.action == "reopened")
    service.technical_results.set_result(TENANT, case["id"], reopened.id, "completed")
    assert service.resolve_service_case(
        agent, case["id"], _resolve_body(customer_notice_evidence_id=new_asset), expected_version=case["version"],
        idempotency_key="repair-second-resolution",
    ).data["state"] == "resolved"


@pytest.mark.parametrize("status", ["unknown", "failed", "reconciliation_required", "rejected"])
def test_finance_claims_require_a_consistent_authoritative_result(m13, agent, status):
    from tests.modules.service_cases.test_m13_contract_worker_http import incoming

    service = m13["service"]
    feed = service.refund_outcomes = FakeRefundOutcomes()
    consumer = M13EventConsumer(m13["repository"], feed)
    contract, payment, refund = (str(uuid4()) for _ in range(3))
    case = create_case(service, agent, "consistent-refund", category="refund", contract_id=contract,
                       payment_id=payment).data
    _log_outbound_notice(m13, agent, case["id"], case["version"], "consistent-refund")
    case = service.get_service_case(agent, case["id"]).data
    event = incoming("finance.refund_confirmed", "M14", "refund", refund, 1, {
        "refund_id": refund, "contract_id": contract, "original_payment_id": payment,
        "allocation_snapshot_id": str(uuid4()), "confirmed_at": wire_time(NOW),
    })
    feed.link(TENANT, refund, CUSTOMER_ID, contract, payment, case_id=case["id"])
    feed.set_status(TENANT, refund, status)
    with _unchanged(m13):
        assert consumer.consume(event).status == "retry"
    _blocked(m13, agent, case, "refund_rejected_unsupported" if status == "rejected" else "refund_outcome_pending",
             linked_refund_id=refund)
    feed.set_status(TENANT, refund, "confirmed")
    assert consumer.consume(event).result_code == "refund_link_confirmed:1"
    case = service.get_service_case(agent, case["id"]).data
    assert "resolve_service_case" in case["allowed_actions"]
    assert service.resolve_service_case(agent, case["id"], _resolve_body(), expected_version=case["version"],
                                        idempotency_key="consistent-resolve").data["linked_refund_id"] == refund
