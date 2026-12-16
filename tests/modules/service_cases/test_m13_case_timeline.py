from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from modules.service_cases.domain import ActorContext, ForbiddenError, NotFoundError, wire_time
from modules.service_cases.http import M13Controller
from workers.tasks.service_cases.tasks import LocalMessagingProvider, ResponseDispatchSender

from tests.modules.service_cases.conftest import (
    CHANNEL_BINDING,
    CUSTOMER_ID_TWO,
    INTERACTION_CONTENT_ASSET,
    NOW,
    OTHER_TENANT,
    RECEIPT_EVIDENCE,
    TENANT,
    case_body,
    create_case,
    customer_context,
    draft_body,
    receive_receipt,
)


ROOT = Path(__file__).resolve().parents[3]


def _approve_and_send(m13, agent, agent_two, case_id: str) -> tuple[dict, dict]:
    service = m13["service"]
    m13["clock"].advance(10)
    draft = service.draft_service_response(
        agent, case_id, draft_body(), expected_version=service.get_service_case(agent, case_id).data["version"],
        idempotency_key="timeline-draft-001",
    ).data
    m13["clock"].advance(10)
    approval = service.approve_service_response_draft(
        agent_two, draft["id"], {
            "draft_content_sha256": sha256(draft["text"].encode("utf-8")).hexdigest(),
            "decision": "approve", "approval_mode": "human_reviewed", "template_version": "manual",
            "policy_version": "policy-v1", "reason_code": "timeline_ok", "publication_reference_ids": [],
            "valid_until": "2027-01-01T00:00:00Z",
        }, expected_version=1, idempotency_key="timeline-approval-001",
    ).data
    m13["clock"].advance(10)
    dispatch = service.send_service_response(
        agent, case_id, {
            "draft_id": draft["id"], "draft_content_sha256": approval["draft_content_sha256"],
            "channel_binding_id": CHANNEL_BINDING, "channel": "email", "approval_mode": "human_reviewed",
            "approval_id": approval["id"], "template_version": "manual", "publication_reference_ids": [],
            "valid_until": "2027-01-01T00:00:00Z",
        }, expected_version=service.get_service_case(agent, case_id).data["version"],
        idempotency_key="timeline-send-001",
    ).data
    return draft, dispatch


def _validate(schema_name: str, value: dict) -> None:
    specification = yaml.safe_load((ROOT / "api" / "openapi.yaml").read_text(encoding="utf-8"))
    root_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$ref": f"#/components/schemas/{schema_name}",
        "components": specification["components"],
    }
    errors = list(Draft202012Validator(root_schema, format_checker=FormatChecker()).iter_errors(value))
    assert errors == [], [f"{schema_name}: {error.json_path}: {error.message}" for error in errors]


def test_interaction_timeline_is_time_sorted_paginated_and_customer_safe(m13, agent):
    service = m13["service"]
    case = create_case(service, agent, "timeline-interactions-case-001").data
    for key, direction, occurred_at, summary in [
        ("timeline-interaction-001", "inbound", NOW.replace(second=1), "客戶先提出問題"),
        ("timeline-interaction-002", "internal", NOW.replace(second=4), "內部調查筆記"),
        ("timeline-interaction-003", "outbound", NOW.replace(second=2), "客服已回電"),
    ]:
        service.add_case_interaction(
            agent, case["id"], {
                "channel": "email", "direction": direction, "occurred_at": wire_time(occurred_at),
                "content_asset_id": INTERACTION_CONTENT_ASSET, "summary": summary,
            }, expected_version=service.get_service_case(agent, case["id"]).data["version"], idempotency_key=key,
        )

    customer = customer_context()
    first = service.list_case_interactions(customer, case["id"], limit=1).data
    second = service.list_case_interactions(customer, case["id"], cursor=first["next_cursor"], limit=1).data
    assert first["total_estimate"] == 2
    assert first["items"][0]["summary"] == "客戶先提出問題"
    assert second["items"][0]["summary"] == "客服已回電"
    assert all(item["direction"] != "internal" for item in first["items"] + second["items"])
    assert {"content_asset_id", "recorded_by", "publication_reference_ids", "tenant_id"}.isdisjoint(first["items"][0])
    _validate("CaseInteractionTimelinePage", first)

    staff_page = service.list_case_interactions(agent, case["id"], limit=10).data
    assert [item["summary"] for item in staff_page["items"]] == ["客戶先提出問題", "客服已回電", "內部調查筆記"]
    assert staff_page["items"][2]["content_asset_id"] == INTERACTION_CONTENT_ASSET
    _validate("CaseInteractionTimelinePage", staff_page)
    via_http = M13Controller(service).handle(
        "list_case_interactions", agent, path={"case_id": case["id"]}, query={"limit": "1"},
    )
    assert via_http.status == 200
    assert via_http.body["items"] == staff_page["items"][:1]


def test_timeline_reads_require_auth_and_preserve_customer_tenant_boundaries(m13, agent):
    service = m13["service"]
    case = create_case(service, agent, "timeline-read-access-001").data
    controller = M13Controller(service)
    assert controller.handle("list_case_interactions", None, path={"case_id": case["id"]}).status == 401
    assert controller.handle("list_case_responses", None, path={"case_id": case["id"]}).status == 401

    with pytest.raises(NotFoundError):
        service.list_case_interactions(customer_context(CUSTOMER_ID_TWO), case["id"])
    with pytest.raises(NotFoundError):
        service.list_case_responses(customer_context(CUSTOMER_ID_TWO), case["id"])
    with pytest.raises(NotFoundError):
        service.list_case_interactions(
            ActorContext(OTHER_TENANT, str(uuid4()), frozenset({"service_agent"})),
            case["id"],
        )
    with pytest.raises(NotFoundError):
        service.list_case_responses(
            ActorContext(OTHER_TENANT, str(uuid4()), frozenset({"service_agent"})),
            case["id"],
        )
    platform_admin = ActorContext(TENANT, str(uuid4()), frozenset({"platform_admin"}), principal_type="staff")
    with pytest.raises(ForbiddenError):
        service.list_case_interactions(platform_admin, case["id"])
    with pytest.raises(ForbiddenError):
        service.list_case_responses(platform_admin, case["id"])


def test_timeline_reads_deny_unauthorized_noncustomers_before_case_lookup(m13, agent):
    """Unauthorized non-customers must not use a 404 to enumerate case IDs."""
    case = create_case(m13["service"], agent, "timeline-reader-oracle-001").data
    controller = M13Controller(m13["service"])
    principals = {
        "platform_admin": ActorContext(TENANT, str(uuid4()), frozenset({"platform_admin"}), principal_type="staff"),
        "unprivileged_staff": ActorContext(TENANT, str(uuid4()), frozenset({"operations"}), principal_type="staff"),
        "service_principal": ActorContext(TENANT, str(uuid4()), frozenset({"service_response_service"}), principal_type="service"),
    }
    missing_case_id = str(uuid4())

    for principal in principals.values():
        for operation_id in ("list_case_interactions", "list_case_responses"):
            existing = controller.handle(operation_id, principal, path={"case_id": case["id"]})
            missing = controller.handle(operation_id, principal, path={"case_id": missing_case_id})
            assert existing.status == missing.status == 403
            assert existing.body["code"] == missing.body["code"] == "forbidden"


def test_response_timeline_exposes_internal_workflow_but_only_sent_content_to_owner(m13, agent, agent_two, messaging_adapter):
    service = m13["service"]
    case = create_case(service, agent, "timeline-responses-case-001", **case_body()).data
    draft, dispatch = _approve_and_send(m13, agent, agent_two, case["id"])

    staff_before_receipt = service.list_case_responses(agent, case["id"], limit=10).data
    assert [item["record_type"] for item in staff_before_receipt["items"]] == ["draft", "approval", "response"]
    assert staff_before_receipt["items"][-1]["channel"] == "email"
    assert staff_before_receipt["items"][-1]["response"]["state"] == "queued"
    _validate("CaseResponseTimelinePage", staff_before_receipt)
    assert service.list_case_responses(customer_context(), case["id"]).data["items"] == []

    m13["clock"].advance(10)
    provider = LocalMessagingProvider()
    sender = ResponseDispatchSender(m13["repository"], provider, max_attempts=1)
    worker_result = sender.run_once("timeline-worker-1")
    assert worker_result.processed == 1
    attempt = next(
        a for (tenant, _), a in m13["repository"].snapshot().response_attempts.items()
        if tenant == TENANT and a.response_id == dispatch["id"]
    )
    receive_receipt(m13, messaging_adapter, {
        "event_id": str(uuid4()), "response_id": dispatch["id"], "provider_message_ref": attempt.provider_request_id,
        "provider_status": "sent", "provider_occurred_at": wire_time(m13["clock"]()),
        "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }, idempotency_key="timeline-receipt-001")

    customer_page = service.list_case_responses(customer_context(), case["id"], limit=10).data
    assert customer_page["total_estimate"] == 1
    public = customer_page["items"][0]
    assert public["state"] == "sent"
    assert public["channel"] == "email"
    assert public["text"] == draft["text"]
    assert {"draft_id", "approval_id", "content_sha256", "provider_message_ref", "tenant_id"}.isdisjoint(public)
    _validate("CaseResponseTimelinePage", customer_page)
    via_http = M13Controller(service).handle(
        "list_case_responses", customer_context(), path={"case_id": case["id"]}, query={"limit": "1"},
    )
    assert via_http.status == 200
    assert via_http.body == customer_page


def test_response_timeline_paginates_as_of_for_service_supervisor(m13, agent, agent_two, supervisor):
    service = m13["service"]
    case = create_case(service, agent, "timeline-responses-page-001").data
    _approve_and_send(m13, agent, agent_two, case["id"])
    as_of = m13["clock"]()

    first = service.list_case_responses(supervisor, case["id"], limit=1, as_of=as_of).data
    second = service.list_case_responses(
        supervisor, case["id"], cursor=first["next_cursor"], limit=1, as_of=as_of,
    ).data
    third = service.list_case_responses(
        supervisor, case["id"], cursor=second["next_cursor"], limit=1, as_of=as_of,
    ).data

    assert [page["total_estimate"] for page in (first, second, third)] == [3, 3, 3]
    assert [page["as_of"] for page in (first, second, third)] == [wire_time(as_of)] * 3
    assert [page["next_cursor"] for page in (first, second, third)] == ["1", "2", None]
    assert [page["items"][0]["record_type"] for page in (first, second, third)] == ["draft", "approval", "response"]
    _validate("CaseResponseTimelinePage", first)

    before_dispatch = service.list_case_responses(
        supervisor, case["id"], limit=10, as_of=as_of - timedelta(seconds=10),
    ).data
    assert before_dispatch["as_of"] == wire_time(as_of - timedelta(seconds=10))
    assert [item["record_type"] for item in before_dispatch["items"]] == ["draft", "approval"]
