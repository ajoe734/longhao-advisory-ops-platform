"""UX5-SERVICE-DEV-21: M13 G13 business-rejection auditing regressions.

All identities, contracts, assets, and providers are synthetic.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

import pytest

from longhao_platform.synthetic_seed import iso
from modules.service_cases.annual_review import AnnualReviewObligation
from modules.service_cases.domain import ActorContext, wire_time
from modules.service_cases.fulfillment import ContractServiceReference
from modules.service_cases.http import M13Controller
from modules.service_cases.service import ServiceCaseService
from qa.test_ux_v4_service import AGENT, MEMBER, detail, open_case, scenario  # noqa: F401
from tests.modules.service_cases.conftest import (
    AGENT as AGENT_ID,
    AGENT_TWO,
    CHANNEL_BINDING,
    CONTEXT_EVIDENCE,
    CUSTOMER_ID,
    CUSTOMER_ID_TWO,
    INTERACTION_CONTENT_ASSET,
    NOTICE_EVIDENCE,
    NOW,
    OTHER_TENANT,
    SUPERVISOR,
    TENANT,
    case_body,
    create_case,
    customer_context,
    draft_body,
)
from tests.modules.service_cases.test_ux5_annual_review import Obligations, event as review_event, new_fact, register as register_review
from tests.modules.service_cases.test_ux5_service_costs import Contracts
from tests.modules.service_cases.test_ux5_service_subflow_behavior import follow_up


def _non_audit(state):
    return replace(state, audit_events=[])


def _assert_single_rejection(before, after, *, tenant_id: str, actor_id: str, action: str,
                             reason_code: str, correlation_id: str, aggregate_type: str,
                             aggregate_id: str | None) -> None:
    assert _non_audit(after) == _non_audit(before)
    assert len(after.outbox) == len(before.outbox)
    added = after.audit_events[len(before.audit_events):]
    assert len(added) == 1
    entry = added[0]
    assert entry.tenant_id == tenant_id
    assert entry.actor_id == actor_id
    assert entry.action == f"m13.{action}"
    assert entry.result == "rejected"
    assert entry.reason_code == reason_code
    assert entry.correlation_id == correlation_id
    assert entry.aggregate_type == aggregate_type
    assert entry.aggregate_id == aggregate_id


def _sales_context(tenant_id: str = TENANT) -> ActorContext:
    return ActorContext(tenant_id, str(uuid4()), frozenset({"sales"}), principal_type="staff")


def _interaction_body(direction: str = "inbound") -> dict:
    return {
        "channel": "web",
        "direction": direction,
        "occurred_at": wire_time(NOW),
        "content_asset_id": INTERACTION_CONTENT_ASSET,
        "summary": "合成互動紀錄",
    }


def _resolve_body() -> dict:
    return {
        "resolution_code": "resolved_explained",
        "resolution_summary": "合成處置說明",
        "customer_notice_evidence_id": NOTICE_EVIDENCE,
    }


def test_g13_m13_pre_transaction_refusals_are_audited_with_case_identity(scenario):  # noqa: F811
    """All 5 M13 cases from DEV-20 G13 over formal HTTP /api/v1 routes."""
    s, profile = scenario
    repo = s.world.modules["M13"].repository
    opened = open_case(s, profile["customer_id"], "billing")
    case_id = opened.body["id"]
    evidence = s.asset("合成交接").asset_id
    path = f"/service-cases/{case_id}"

    cases = [
        (
            "assignment", AGENT, path + "/assignment", opened.etag,
            {"assignee_id": s.actor(AGENT), "reason_code": "self"},
            403, "forbidden", "assign_service_case", case_id,
        ),
        (
            "escalations", "sales", path + "/escalations", opened.etag,
            {"target_queue": "finance", "reason_code": "x", "due_at": iso(s.now),
             "minimum_necessary_context_asset_id": evidence},
            403, "forbidden", "escalate_service_case", case_id,
        ),
        (
            "create", "sales", "/service-cases", None,
            {"intake_channel": "web", "category": "other", "subject": "x",
             "description": "x", "priority": "normal"},
            403, "forbidden", "create_service_case", None,
        ),
        (
            "contract_service", AGENT, "/service-cases", None,
            {"customer_id": profile["customer_id"], "contract_id": profile["contract_id"],
             "contract_service_id": str(uuid4()), "service_origin": "contract_service",
             "intake_channel": "web", "category": "contract", "subject": "x",
             "description": "x", "priority": "normal"},
            409, "contract_service_unavailable", "create_service_case", None,
        ),
        (
            "contact_consent", AGENT, "/service-cases", None,
            follow_up(s, profile["customer_id"], str(uuid4())),
            409, "service_contact_consent_required", "create_service_case", None,
        ),
    ]

    for label, persona, route, etag, body, status, code, action, expected_case_id in cases:
        before = repo.snapshot()
        answer = s.call(persona, "POST", route, body, etag=etag, expect=(status,))
        assert answer.body["code"] == code, label
        after = repo.snapshot()
        _assert_single_rejection(
            before, after,
            tenant_id=s.world.tenant_id,
            actor_id=s.actor(persona),
            action=action,
            reason_code=code,
            correlation_id=answer.body["correlation_id"],
            aggregate_type="service_case",
            aggregate_id=expected_case_id,
        )
        assert after.cases[s.world.tenant_id, case_id].status == before.cases[s.world.tenant_id, case_id].status
        assert after.cases[s.world.tenant_id, case_id].version == before.cases[s.world.tenant_id, case_id].version


def test_other_m13_command_refusals_are_audited_with_identifiable_target(m13, agent, agent_two, supervisor):
    """Pre-transaction authorization refusals on every remaining M13 command."""
    service = m13["service"]
    service.annual_review_source = Obligations()
    service.service_evidence = Contracts()
    fact = new_fact()
    register_review(service, fact)

    repo = m13["repository"]
    controller = M13Controller(service)
    case = create_case(service, agent, "audit-coverage-case").data
    case_id = case["id"]
    draft = service.draft_service_response(
        agent, case_id, draft_body(), expected_version=case["version"], idempotency_key="audit-draft-001",
    ).data
    draft_sha = sha256(draft["text"].encode("utf-8")).hexdigest()
    approval_body = {
        "draft_content_sha256": draft_sha,
        "decision": "approve",
        "approval_mode": "human_reviewed",
        "template_version": "manual",
        "policy_version": "policy-v1",
        "reason_code": "checked",
        "publication_reference_ids": [],
        "valid_until": wire_time(NOW + timedelta(days=1)),
    }
    send_body = {
        "draft_id": draft["id"],
        "draft_content_sha256": draft_sha,
        "channel_binding_id": CHANNEL_BINDING,
        "channel": "email",
        "approval_mode": "human_reviewed",
        "approval_id": str(uuid4()),
        "template_version": "manual",
        "publication_reference_ids": [],
        "valid_until": wire_time(NOW + timedelta(days=1)),
    }
    sales = _sales_context()
    customer = customer_context()
    unscoped_service = ActorContext(TENANT, str(uuid4()), frozenset(), frozenset(), principal_type="service")

    attempts = [
        ("draft_service_response", sales, {"case_id": case_id}, draft_body(), '"1"', "forbidden", "service_case", case_id),
        ("send_service_response", sales, {"case_id": case_id}, send_body, '"1"', "forbidden", "service_case", case_id),
        ("approve_service_response_draft", sales, {"draft_id": draft["id"]}, approval_body, '"1"', "forbidden", "response_draft", draft["id"]),
        ("resolve_service_case", sales, {"case_id": case_id}, _resolve_body(), '"1"', "forbidden", "service_case", case_id),
        ("record_service_fulfillment", sales, {"case_id": case_id}, {
            "occurred_at": wire_time(NOW), "minutes_spent": 5, "outcome": "request_addressed", "outcome_summary": "合成",
        }, '"1"', "forbidden", "service_case", case_id),
        ("add_case_interaction", sales, {"case_id": case_id}, _interaction_body("inbound"), '"1"', "forbidden", "service_case", case_id),
        ("add_case_interaction", customer, {"case_id": case_id}, _interaction_body("internal"), '"1"', "customer_direction_forbidden", "service_case", case_id),
        ("reopen_service_case", sales, {"case_id": case_id}, {"reason_code": "again"}, '"1"', "forbidden", "service_case", case_id),
        ("update_annual_review", sales, {"case_id": case_id}, {
            "action": "scheduled", "appointment_at": wire_time(NOW + timedelta(days=1)),
        }, '"1"', "forbidden", "service_case", case_id),
        ("receive_annual_review_due", unscoped_service, {}, review_event(fact), '"3"', "forbidden", "service_case", None),
        ("create_service_case", customer, {}, case_body(customer_id=CUSTOMER_ID_TWO), None, "customer_mismatch", "service_case", None),
    ]

    for idx, (op, actor, path, body, etag, code, agg_type, agg_id) in enumerate(attempts):
        corr = str(uuid4())
        headers = {"X-Correlation-Id": corr, "Idempotency-Key": f"audit-other-{idx:03d}"}
        if etag is not None:
            headers["If-Match"] = etag
        before = repo.snapshot()
        resp = controller.handle(op, actor, path=path, body=body, headers=headers)
        assert resp.status == 403 and resp.body["code"] == code, (op, resp.body)
        _assert_single_rejection(
            before, repo.snapshot(),
            tenant_id=TENANT,
            actor_id=actor.actor_id,
            action=op,
            reason_code=code,
            correlation_id=corr,
            aggregate_type=agg_type,
            aggregate_id=agg_id,
        )

    # Post-lookup rejection on approve_service_response_draft records the owning case_id.
    corr = str(uuid4())
    before = repo.snapshot()
    resp = controller.handle(
        "approve_service_response_draft", agent, path={"draft_id": draft["id"]}, body=approval_body,
        headers={"X-Correlation-Id": corr, "Idempotency-Key": "audit-maker-checker-001", "If-Match": '"1"'},
    )
    assert resp.status == 403 and resp.body["code"] == "maker_checker_violation"
    _assert_single_rejection(
        before, repo.snapshot(),
        tenant_id=TENANT,
        actor_id=agent.actor_id,
        action="approve_service_response_draft",
        reason_code="maker_checker_violation",
        correlation_id=corr,
        aggregate_type="service_case",
        aggregate_id=case_id,
    )


def test_stale_version_and_in_transaction_conflicts_keep_rejection_audit_only(m13, agent, supervisor):
    """Stale If-Match and post-begin business conflicts roll back mutations while keeping 1 audit event."""
    service = m13["service"]
    repo = m13["repository"]
    controller = M13Controller(service)
    case = create_case(service, agent, "stale-version-case").data
    case_id = case["id"]

    stale_calls = [
        ("assign_service_case", supervisor, {"assignee_id": AGENT_ID, "reason_code": "assign"}),
        ("escalate_service_case", agent, {
            "target_queue": "finance", "reason_code": "billing_check",
            "due_at": wire_time(NOW + timedelta(days=1)), "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
        }),
        ("reopen_service_case", agent, {"reason_code": "same_problem"}),
    ]
    for idx, (op, actor, body) in enumerate(stale_calls):
        corr = str(uuid4())
        before = repo.snapshot()
        resp = controller.handle(
            op, actor, path={"case_id": case_id}, body=body,
            headers={"X-Correlation-Id": corr, "Idempotency-Key": f"stale-key-{idx:03d}", "If-Match": '"99"'},
        )
        assert resp.status == 412 and resp.body["code"] == "stale_version"
        assert resp.body["current_version"] == 1
        after = repo.snapshot()
        _assert_single_rejection(
            before, after,
            tenant_id=TENANT,
            actor_id=actor.actor_id,
            action=op,
            reason_code="stale_version",
            correlation_id=corr,
            aggregate_type="service_case",
            aggregate_id=case_id,
        )
        assert after.cases[TENANT, case_id].version == 1
        assert after.cases[TENANT, case_id].status == "new"

    # In-transaction business conflict: reopening a brand-new case.
    corr = str(uuid4())
    before = repo.snapshot()
    resp = controller.handle(
        "reopen_service_case", agent, path={"case_id": case_id}, body={"reason_code": "too_early"},
        headers={"X-Correlation-Id": corr, "Idempotency-Key": "reopen-new-001", "If-Match": '"1"'},
    )
    assert resp.status == 409 and resp.body["code"] == "case_not_resolved_or_closed"
    _assert_single_rejection(
        before, repo.snapshot(),
        tenant_id=TENANT,
        actor_id=agent.actor_id,
        action="reopen_service_case",
        reason_code="case_not_resolved_or_closed",
        correlation_id=corr,
        aggregate_type="service_case",
        aggregate_id=case_id,
    )


def test_rejected_retries_and_succeeded_replay_never_duplicate_data(m13, agent, supervisor):
    """Retrying rejected commands creates no business rows/receipts; valid replay returns original response."""
    service = m13["service"]
    repo = m13["repository"]
    controller = M13Controller(service)

    bad_create = case_body(
        category="contract",
        service_origin="contract_service",
        contract_id=str(uuid4()),
        contract_service_id=str(uuid4()),
    )
    key = "retry-rejected-create-001"
    for _ in range(2):
        corr = str(uuid4())
        before = repo.snapshot()
        resp = controller.handle(
            "create_service_case", agent, body=bad_create,
            headers={"X-Correlation-Id": corr, "Idempotency-Key": key},
        )
        assert resp.status == 409 and resp.body["code"] == "contract_service_unavailable"
        after = repo.snapshot()
        _assert_single_rejection(
            before, after,
            tenant_id=TENANT, actor_id=agent.actor_id, action="create_service_case",
            reason_code="contract_service_unavailable", correlation_id=corr,
            aggregate_type="service_case", aggregate_id=None,
        )
        assert not after.cases and not after.idempotency and not after.outbox

    # Same key succeeds once a valid command runs; replay returns same case without duplicating.
    first = controller.handle("create_service_case", agent, body=case_body(), headers={"Idempotency-Key": key})
    assert first.status == 201 and first.headers["Idempotency-Replayed"] == "false"
    created_state = repo.snapshot()
    assert len(created_state.cases) == len(created_state.idempotency) == len(created_state.outbox) == 1
    replay = controller.handle("create_service_case", agent, body=case_body(), headers={"Idempotency-Key": key})
    assert replay.status == 201 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.body["id"] == first.body["id"]
    assert repo.snapshot() == created_state

    # Rejected assign_service_case (403 then 412) leaves case unchanged; valid assign + replay commits once.
    case_id = first.body["id"]
    assign_key = "retry-assign-001"
    denied = controller.handle(
        "assign_service_case", agent, path={"case_id": case_id},
        body={"assignee_id": AGENT_ID, "reason_code": "self"},
        headers={"Idempotency-Key": assign_key, "If-Match": '"1"'},
    )
    assert denied.status == 403 and denied.body["code"] == "forbidden"
    stale = controller.handle(
        "assign_service_case", supervisor, path={"case_id": case_id},
        body={"assignee_id": AGENT_ID, "reason_code": "assign"},
        headers={"Idempotency-Key": assign_key, "If-Match": '"7"'},
    )
    assert stale.status == 412 and stale.body["code"] == "stale_version"
    assert repo.snapshot().cases[TENANT, case_id].version == 1
    assert repo.snapshot().cases[TENANT, case_id].assignee_id is None

    ok = controller.handle(
        "assign_service_case", supervisor, path={"case_id": case_id},
        body={"assignee_id": AGENT_ID, "reason_code": "assign"},
        headers={"Idempotency-Key": assign_key, "If-Match": '"1"'},
    )
    assert ok.status == 200 and ok.body["version"] == 2 and ok.body["assignee_id"] == AGENT_ID
    assigned_state = repo.snapshot()
    ok_replay = controller.handle(
        "assign_service_case", supervisor, path={"case_id": case_id},
        body={"assignee_id": AGENT_ID, "reason_code": "assign"},
        headers={"Idempotency-Key": assign_key, "If-Match": '"1"'},
    )
    assert ok_replay.status == 200 and ok_replay.headers["Idempotency-Replayed"] == "true"
    assert repo.snapshot() == assigned_state


def test_unauthorized_and_cross_tenant_refusals_do_not_leak_case_existence(m13, agent, supervisor):
    """Existing vs missing case_id yield identical problem bodies and isolate cross-tenant audit rows."""
    service = m13["service"]
    repo = m13["repository"]
    controller = M13Controller(service)
    existing = create_case(service, agent, "oracle-check-case").data["id"]
    missing = str(uuid4())
    sales = _sales_context()

    # Unauthorized staff get identical 403 bodies regardless of case existence.
    for op, actor, body in [
        ("assign_service_case", agent, {"assignee_id": AGENT_ID, "reason_code": "self"}),
        ("escalate_service_case", sales, {
            "target_queue": "finance", "reason_code": "x", "due_at": wire_time(NOW),
            "minimum_necessary_context_asset_id": CONTEXT_EVIDENCE,
        }),
    ]:
        corr = str(uuid4())
        responses = [
            controller.handle(
                op, actor, path={"case_id": cid}, body=body,
                headers={"X-Correlation-Id": corr, "Idempotency-Key": f"unauth-oracle-{idx}", "If-Match": '"1"'},
            )
            for idx, cid in enumerate((existing, missing))
        ]
        assert responses[0].status == responses[1].status == 403
        assert responses[0].body == responses[1].body
        assert existing not in str(responses[0].body)

    # Cross-tenant staff get identical 404 bodies and emit 0 audit events into the victim tenant.
    foreign_evidence = str(uuid4())
    m13["assets"].add(OTHER_TENANT, foreign_evidence)
    foreign_agent = replace(agent, tenant_id=OTHER_TENANT)
    foreign_supervisor = replace(supervisor, tenant_id=OTHER_TENANT)
    for op, actor, body in [
        ("assign_service_case", foreign_supervisor, {"assignee_id": AGENT_TWO, "reason_code": "x"}),
        ("escalate_service_case", foreign_agent, {
            "target_queue": "finance", "reason_code": "x", "due_at": wire_time(NOW),
            "minimum_necessary_context_asset_id": foreign_evidence,
        }),
        ("reopen_service_case", foreign_agent, {"reason_code": "x"}),
        ("resolve_service_case", foreign_agent, _resolve_body()),
    ]:
        corr = str(uuid4())
        victim_audits_before = [e for e in repo.snapshot().audit_events if e.tenant_id == TENANT]
        foreign_audits_before = [e for e in repo.snapshot().audit_events if e.tenant_id == OTHER_TENANT]
        responses = [
            controller.handle(
                op, actor, path={"case_id": cid}, body=body,
                headers={"X-Correlation-Id": corr, "Idempotency-Key": f"xtenant-{op}-{idx}", "If-Match": '"1"'},
            )
            for idx, cid in enumerate((existing, missing))
        ]
        assert responses[0].status == responses[1].status == 404
        assert responses[0].body == responses[1].body
        assert responses[0].body["code"] == "resource_not_found"
        assert existing not in str(responses[0].body)
        after = repo.snapshot()
        assert [e for e in after.audit_events if e.tenant_id == TENANT] == victim_audits_before
        added_foreign = [e for e in after.audit_events if e.tenant_id == OTHER_TENANT][len(foreign_audits_before):]
        assert len(added_foreign) == 2
        assert all(e.result == "rejected" and e.reason_code == "resource_not_found" for e in added_foreign)

    # Unrelated customer gets identical 404 bodies for another customer's case vs missing case.
    other_customer = customer_context(CUSTOMER_ID_TWO, CUSTOMER_ID_TWO)
    for op, body in [
        ("add_case_interaction", _interaction_body("inbound")),
        ("reopen_service_case", {"reason_code": "x"}),
    ]:
        corr = str(uuid4())
        responses = [
            controller.handle(
                op, other_customer, path={"case_id": cid}, body=body,
                headers={"X-Correlation-Id": corr, "Idempotency-Key": f"xcust-{op}-{idx}", "If-Match": '"1"'},
            )
            for idx, cid in enumerate((existing, missing))
        ]
        assert responses[0].status == responses[1].status == 404
        assert responses[0].body == responses[1].body
        assert responses[0].body["code"] == "resource_not_found"


@pytest.mark.parametrize("role", ["analyst", "compliance_reviewer"])
def test_unassigned_specialist_refusals_do_not_leak_case_existence(m13, agent, supervisor, role):
    """A specialist who cannot read a case gets the same refusal whether or not it exists."""
    service = m13["service"]
    repo = m13["repository"]
    controller = M13Controller(service)
    existing = create_case(service, agent, "specialist-oracle-case").data["id"]
    missing = str(uuid4())
    specialist = ActorContext(TENANT, str(uuid4()), frozenset({role}), principal_type="staff")
    fulfillment = {
        "occurred_at": wire_time(NOW), "minutes_spent": 5, "outcome": "request_addressed", "outcome_summary": "合成",
    }
    for op, body, code in [
        ("resolve_service_case", _resolve_body(), "case_resolution_not_authorized"),
        ("record_service_fulfillment", fulfillment, "case_fulfillment_not_authorized"),
    ]:
        corr = str(uuid4())
        bodies = []
        for idx, cid in enumerate((existing, missing)):
            before = repo.snapshot()
            resp = controller.handle(
                op, specialist, path={"case_id": cid}, body=body,
                headers={"X-Correlation-Id": corr, "Idempotency-Key": f"specialist-{op}-{idx}", "If-Match": '"1"'},
            )
            assert (resp.status, resp.body["code"]) == (403, code), (op, idx)
            _assert_single_rejection(
                before, repo.snapshot(),
                tenant_id=TENANT, actor_id=specialist.actor_id, action=op, reason_code=code,
                correlation_id=corr, aggregate_type="service_case", aggregate_id=cid,
            )
            bodies.append(resp.body)
        assert bodies[0] == bodies[1]

        # Staff who can read every case in the tenant still learn that the id is wrong.
        resp = controller.handle(
            op, supervisor, path={"case_id": missing}, body=body,
            headers={"Idempotency-Key": f"supervisor-{op}", "If-Match": '"1"'},
        )
        assert (resp.status, resp.body["code"]) == (404, "resource_not_found")


def test_missing_evidence_refusals_are_audited_with_case_identity(m13, agent):
    """An unknown evidence id is refused after a lookup, so it is audited like the other refusals."""
    service = m13["service"]
    repo = m13["repository"]
    controller = M13Controller(service)
    case_id = create_case(service, agent, "missing-evidence-case").data["id"]
    unknown = str(uuid4())
    for idx, (op, body, field) in enumerate([
        ("add_case_interaction", {**_interaction_body(), "content_asset_id": unknown}, "content_asset_id"),
        ("add_case_interaction", {**_interaction_body(), "channel": "phone", "recording_consent_evidence_id": unknown},
         "recording_consent_evidence_id"),
        ("escalate_service_case", {
            "target_queue": "finance", "reason_code": "x", "due_at": wire_time(NOW),
            "minimum_necessary_context_asset_id": unknown,
        }, "minimum_necessary_context_asset_id"),
        ("resolve_service_case", {**_resolve_body(), "customer_notice_evidence_id": unknown}, "customer_notice_evidence_id"),
    ]):
        corr = str(uuid4())
        before = repo.snapshot()
        resp = controller.handle(
            op, agent, path={"case_id": case_id}, body=body,
            headers={"X-Correlation-Id": corr, "Idempotency-Key": f"missing-evidence-{idx}", "If-Match": '"1"'},
        )
        assert (resp.status, resp.body["code"]) == (422, "evidence_not_found"), (op, resp.body)
        assert resp.body["field_errors"][0]["field"] == field
        _assert_single_rejection(
            before, repo.snapshot(),
            tenant_id=TENANT, actor_id=agent.actor_id, action=op, reason_code="evidence_not_found",
            correlation_id=corr, aggregate_type="service_case", aggregate_id=case_id,
        )


def test_unapproved_knowledge_refusals_are_audited_with_case_identity(m13, agent):
    """The approval lookup is a business decision, so its refusal is audited and still precedes the case lookup."""
    service = m13["service"]
    repo = m13["repository"]
    controller = M13Controller(service)
    case_id = create_case(service, agent, "unapproved-source-case").data["id"]
    unknown = str(uuid4())
    body = draft_body(approved_source_refs=[unknown])
    key = "unapproved-source-draft"
    corr = str(uuid4())
    refusals = []
    # The second call retries the first one; the third names a case that does not exist.
    for cid in (case_id, case_id, str(uuid4())):
        before = repo.snapshot()
        resp = controller.handle(
            "draft_service_response", agent, path={"case_id": cid}, body=body,
            headers={"X-Correlation-Id": corr, "Idempotency-Key": key, "If-Match": '"1"'},
        )
        assert (resp.status, resp.body["code"]) == (422, "source_ref_not_approved"), resp.body
        assert resp.body["field_errors"][0]["field"] == "approved_source_refs"
        _assert_single_rejection(
            before, repo.snapshot(),
            tenant_id=TENANT, actor_id=agent.actor_id, action="draft_service_response",
            reason_code="source_ref_not_approved", correlation_id=corr,
            aggregate_type="service_case", aggregate_id=cid,
        )
        refusals.append(resp.body)
    assert refusals[0] == refusals[1] == refusals[2]

    # A refusal leaves no receipt behind: the same command succeeds once the source is approved, and only once.
    m13["knowledge_base"].approve(TENANT, body["knowledge_version"], unknown)
    headers = {"Idempotency-Key": key, "If-Match": '"1"'}
    first = controller.handle("draft_service_response", agent, path={"case_id": case_id}, body=body, headers=headers)
    assert first.status == 202, first.body
    drafted = repo.snapshot()
    assert len(drafted.response_drafts) == 1
    replay = controller.handle("draft_service_response", agent, path={"case_id": case_id}, body=body, headers=headers)
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.body["id"] == first.body["id"]
    assert repo.snapshot() == drafted


def test_receipt_role_refusals_are_audited(m13, agent):
    """Only the messaging adapter may post receipts; anyone else is refused before the body is trusted."""
    repo = m13["repository"]
    controller = M13Controller(m13["service"])
    response_id = str(uuid4())
    body = {
        "event_id": str(uuid4()), "response_id": response_id, "provider_message_ref": "synthetic-ref",
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW),
        "provider_receipt_asset_id": str(uuid4()),
    }
    for payload, target in [
        (body, response_id),
        ({**body, "response_id": "not-a-uuid"}, None),
        ({}, None),
    ]:
        corr = str(uuid4())
        before = repo.snapshot()
        resp = controller.handle(
            "receive_service_response_receipt", agent, body=payload,
            headers={"X-Correlation-Id": corr, "Idempotency-Key": "receipt-wrong-role"},
        )
        assert (resp.status, resp.body["code"]) == (403, "forbidden"), resp.body
        assert response_id not in str(resp.body)
        _assert_single_rejection(
            before, repo.snapshot(),
            tenant_id=TENANT, actor_id=agent.actor_id, action="receive_service_response_receipt",
            reason_code="forbidden", correlation_id=corr,
            aggregate_type="service_response", aggregate_id=target,
        )


def test_single_unified_rejection_audit_path():
    assert hasattr(ServiceCaseService, "_record_rejection")
    assert not hasattr(ServiceCaseService, "_audit_failure")
