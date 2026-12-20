from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from modules.aml_cft.domain import ActorContext, ConflictError, UnauthorizedError, ValidationError, canonical_hash, wire_time
from modules.aml_cft.http import M04Controller, ROUTES
from modules.aml_cft.ports import FakeApplicationAccess, FakeEvidenceStore, FakeScreeningProvider
from modules.aml_cft.repository import InMemoryRepository
from modules.aml_cft.service import AmlCftService
from workers.tasks.aml_cft.consumer import AmlEventConsumer
from workers.tasks.aml_cft.tasks import LocalEventBus, OutboxPublisher, ScreeningDispatchWorker

from conftest import (
    APPLICATION_A,
    CUSTOMER_A,
    EVIDENCE_1,
    NOW,
    TENANT,
    declaration_body,
    screening_callback,
    screening_request,
    webhook_headers,
)


ROOT = Path(__file__).resolve().parents[3]


def test_all_m04_openapi_operations_have_http_routes():
    assert {operation for _, _, operation in ROUTES} == {
        "submit_aml_declaration", "start_aml_screening", "receive_aml_screening", "list_aml_cases",
        "get_aml_case", "add_aml_case_action", "decide_aml_case", "get_business_clearance",
        "list_aml_check_statuses", "refer_third_party_payment",
        "get_aml_filing", "command_aml_filing",
    }


def test_controller_returns_etag_problem_and_replay_headers(m04, officer):
    controller = M04Controller(m04["service"])
    body = screening_request()
    first = controller.handle("start_aml_screening", officer, body=body, headers={"Idempotency-Key": "controller-key-001"})
    replay = controller.handle("start_aml_screening", officer, body=body, headers={"Idempotency-Key": "controller-key-001"})
    missing_if_match = controller.handle(
        "decide_aml_case", officer, path={"aml_case_id": str(uuid4())},
        body={"decision": "approve", "risk_level": "low", "reason_code": "x", "restricted_evidence_ids": [EVIDENCE_1]},
        headers={"Idempotency-Key": "controller-key-002"},
    )
    assert first.status == 202 and first.headers["ETag"] == '"1"'
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert missing_if_match.status == 403  # role check runs before the If-Match precondition
    assert missing_if_match.headers["Content-Type"] == "application/problem+json"


def test_controller_requires_if_match_for_supervisor_decision(m04, officer, supervisor):
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="ctl-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    service.receive_aml_screening(adapter, screening_callback(screening["id"], "possible_match", event_id=str(uuid4())), idempotency_key="ctl-callback-001", **webhook_headers())
    case_id = service.list_aml_cases(officer).data["items"][0]["id"]
    controller = M04Controller(service)
    missing = controller.handle(
        "decide_aml_case", supervisor, path={"aml_case_id": case_id},
        body={"decision": "approve", "risk_level": "low", "reason_code": "x", "restricted_evidence_ids": [EVIDENCE_1]},
        headers={"Idempotency-Key": "ctl-decide-001"},
    )
    assert missing.status == 428
    assert missing.body["code"] == "precondition_required"


def test_m04_producer_envelopes_validate_against_shared_json_schemas(m04, officer):
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="contract-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    service.receive_aml_screening(adapter, screening_callback(screening["id"], "possible_match", event_id=str(uuid4())), idempotency_key="contract-callback-001", **webhook_headers())
    snapshot = m04["repository"].snapshot()
    event_types = {event.event_type for event in snapshot.outbox.values()}
    assert event_types == {"aml.case_changed", "business_clearance.changed"}
    for event in snapshot.outbox.values():
        schema_path = ROOT / "events" / "schemas" / f"{event.event_type}.v1.schema.json"
        schema = __import__("json").loads(schema_path.read_text(encoding="utf-8"))
        errors = list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(event.envelope()))
        assert errors == [], [error.message for error in errors]


def test_wire_responses_validate_against_openapi_1_0(m04, officer, supervisor, company_acceptor):
    specification = yaml.safe_load((ROOT / "api" / "openapi.yaml").read_text(encoding="utf-8"))
    service = m04["service"]

    def validate(name: str, value: dict):
        root_schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$ref": f"#/components/schemas/{name}",
            "components": specification["components"],
        }
        errors = list(Draft202012Validator(root_schema, format_checker=FormatChecker()).iter_errors(value))
        assert errors == [], [f"{name}: {error.json_path}: {error.message}" for error in errors]

    declaration = service.submit_aml_declaration(officer, APPLICATION_A, declaration_body(), expected_version=None, idempotency_key="wire-decl-0001").data
    validate("AmlDeclarationReceipt", declaration)

    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="wire-screen-0001").data
    validate("AmlScreening", screening)

    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    receipt = service.receive_aml_screening(adapter, screening_callback(screening["id"], "possible_match", event_id=str(uuid4())), idempotency_key="wire-callback-0001", **webhook_headers()).data
    validate("CallbackReceipt", receipt)

    cases = service.list_aml_cases(officer).data
    validate("AmlCasePage", cases)
    case_id = cases["items"][0]["id"]
    case = service.get_aml_case(officer, case_id).data
    validate("AmlCase", case)

    acted = service.add_aml_case_action(
        officer, case_id, {"action": "record_investigation", "reason_code": "x", "restricted_note_asset_id": EVIDENCE_1},
        expected_version=case["version"], idempotency_key="wire-action-0001",
    ).data
    validate("AmlCase", acted)

    decided = service.decide_aml_case(
        supervisor, case_id,
        {"decision": "approve", "risk_level": "low", "reason_code": "x", "restricted_evidence_ids": [EVIDENCE_1]},
        expected_version=acted["version"], idempotency_key="wire-decide-0001",
    ).data
    validate("BusinessClearance", decided)
    validate("BusinessClearance", service.get_business_clearance(company_acceptor, APPLICATION_A).data)

    problem = M04Controller(service).handle(
        "decide_aml_case", supervisor, path={"aml_case_id": case_id},
        body={"decision": "approve", "risk_level": "low", "reason_code": "x", "restricted_evidence_ids": [EVIDENCE_1]},
        headers={"Idempotency-Key": "wire-decide-0002", "If-Match": f'"{acted["version"] + 1}"'},
    )
    assert problem.status == 409  # case already resolved
    validate("Problem", problem.body)


def incoming(
    event_type: str, producer: str, aggregate_type: str, aggregate_id: str, sequence: int, payload: dict,
    *, classification: str = "customer_confidential",
):
    return {
        "event_id": str(uuid4()), "event_type": event_type, "schema_version": "1.0.0", "tenant_id": TENANT,
        "producer": producer, "aggregate_type": aggregate_type, "aggregate_id": aggregate_id,
        "aggregate_version": sequence, "sequence_no": sequence, "occurred_at": wire_time(NOW), "emitted_at": wire_time(NOW),
        "correlation_id": str(uuid4()), "causation_id": None, "idempotency_key": f"incoming-{sequence:08d}",
        "classification": classification, "payload_sha256": canonical_hash(payload), "payload": payload,
    }


def test_consumer_deduplicates_checks_hash_and_recovers_sequence_gap(m04, officer):
    consumer = AmlEventConsumer(m04["repository"])
    payload = {"customer_id": CUSTOMER_A, "changed_field_codes": ["identity_evidence"], "profile_evidence_ref": str(uuid4())}
    first = incoming("customer.profile_updated", "M01", "customer", CUSTOMER_A, 1, payload)
    assert consumer.consume(first).result_code == "no_refresh_needed"
    assert consumer.consume(first).status == "duplicate"

    tampered = dict(first)
    tampered["payload"] = {**payload, "changed_field_codes": ["display_name"]}
    tampered["payload_sha256"] = canonical_hash(tampered["payload"])
    with pytest.raises(ConflictError):
        consumer.consume(tampered)

    incomplete_payload = {"submission_id": str(uuid4()), "application_id": APPLICATION_A, "decision": "incomplete", "next_review_due_at": None}
    seq1 = incoming("kyc.decision_recorded", "M03", "kyc_submission", APPLICATION_A, 1, incomplete_payload)
    assert consumer.consume(seq1).status == "applied"

    decided_payload = {"submission_id": str(uuid4()), "application_id": APPLICATION_A, "decision": "approved", "next_review_due_at": None}
    # M04 does not subscribe to kyc.refresh_required, so gaps in the M03 submission
    # stream are expected: apply the newer event, ignore a later-arriving older one.
    seq3 = incoming("kyc.decision_recorded", "M03", "kyc_submission", APPLICATION_A, 3, decided_payload)
    assert consumer.consume(seq3).status == "applied"
    assert consumer.consume(seq3).status == "duplicate"
    seq2 = incoming("kyc.decision_recorded", "M03", "kyc_submission", APPLICATION_A, 2, decided_payload)
    assert consumer.consume(seq2).result_code == "stale_sequence_ignored"


def test_consumer_rejects_wrong_schema_and_isolates_tenant(m04):
    consumer = AmlEventConsumer(m04["repository"])
    payload = {"customer_id": CUSTOMER_A, "changed_field_codes": ["identity_evidence"], "profile_evidence_ref": str(uuid4())}
    wrong_schema = incoming("customer.profile_updated", "M01", "customer", CUSTOMER_A, 1, payload)
    wrong_schema["schema_version"] = "2.0.0"
    with pytest.raises(ValidationError):
        consumer.consume(wrong_schema)

    wrong_tenant = incoming("customer.profile_updated", "M01", "customer", CUSTOMER_A, 1, payload)
    wrong_tenant["tenant_id"] = "10000000-0000-0000-0000-000000000099"
    result = consumer.consume(wrong_tenant)
    assert result.status == "applied"
    assert m04["repository"].snapshot().inbox.get((TENANT, "M04", "M01", wrong_tenant["event_id"])) is None


def test_consumer_accepts_m04s_own_aml_case_changed_event(m04):
    # R3 regression (2nd-round repeat of F4): task packet §6 lists M04 as
    # both producer and consumer of aml.case_changed; the shared example
    # fixture must be acceptable, not rejected as "unsupported_event_type".
    consumer = AmlEventConsumer(m04["repository"])
    example = json.loads((ROOT / "events" / "examples" / "aml.case_changed.v1.json").read_text(encoding="utf-8"))
    assert consumer.consume(example).status == "applied"


def test_consumer_rejects_malformed_classification_uuid_and_timestamp(m04):
    # R3 regression: _validate_envelope must enforce the exact per-event
    # classification and UUID/timestamp format, not silently accept a
    # structurally-invalid envelope as "applied" (the old _time() helper
    # was dead code and classification was never checked against the
    # event's own contract). Uses an event type that was already registered
    # before this fix (customer.profile_updated) so the malformed fields -
    # not a missing contract entry - are what the old code failed to reject.
    consumer = AmlEventConsumer(m04["repository"])
    payload = {"customer_id": CUSTOMER_A, "changed_field_codes": ["identity_evidence"], "profile_evidence_ref": str(uuid4())}
    malformed = incoming("customer.profile_updated", "M01", "customer", CUSTOMER_A, 1, payload)
    malformed.update({
        "event_id": "not-a-uuid", "tenant_id": "not-a-uuid", "aggregate_id": "not-a-uuid",
        "correlation_id": "not-a-uuid", "occurred_at": "not-a-time", "emitted_at": "not-a-time",
        "classification": "public_leaked",
    })
    with pytest.raises(ValidationError):
        consumer.consume(malformed)


def test_consumer_flags_approved_clearance_for_refresh_on_identity_change(m04, officer, supervisor):
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="consumer-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    service.receive_aml_screening(adapter, screening_callback(screening["id"], "clear", event_id=str(uuid4())), idempotency_key="consumer-callback-001", **webhook_headers())
    before = service.get_business_clearance(
        ActorContext(TENANT, "20000000-0000-0000-0000-000000000004", frozenset({"company_acceptor"}), principal_type="staff"), APPLICATION_A,
    ).data
    assert before["decision"] == "approved"

    consumer = AmlEventConsumer(m04["repository"])
    payload = {"customer_id": CUSTOMER_A, "changed_field_codes": ["identity_evidence"], "profile_evidence_ref": str(uuid4())}
    result = consumer.consume(incoming("customer.profile_updated", "M01", "customer", CUSTOMER_A, 1, payload))
    assert result.result_code.startswith("clearances_flagged_for_refresh")

    after = service.get_business_clearance(
        ActorContext(TENANT, "20000000-0000-0000-0000-000000000004", frozenset({"company_acceptor"}), principal_type="staff"), APPLICATION_A,
    ).data
    assert after["decision"] == "pending"


def test_outbox_worker_uses_lease_bounded_retry_and_no_duplicate_publish(m04, officer):
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="worker-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    service.receive_aml_screening(adapter, screening_callback(screening["id"], "possible_match", event_id=str(uuid4())), idempotency_key="worker-callback-001", **webhook_headers())
    bus = LocalEventBus()
    bus.failure_mode = "timeout"
    publisher = OutboxPublisher(m04["repository"], bus, max_attempts=2)
    first = publisher.run_once("worker-a")
    assert first.retried == 2

    def make_due(state):
        for event in state.outbox.values():
            event.next_attempt_at = m04["clock"].value - timedelta(seconds=1)
    m04["repository"].atomic(make_due)
    bus.failure_mode = None
    second = publisher.run_once("worker-b")
    assert second.processed == 2
    assert len(bus.envelopes) == 2
    third = publisher.run_once("worker-c")
    assert third.processed == 0 and len(bus.envelopes) == 2


def test_outbox_dead_letter_query_and_safe_operator_redrive(m04, officer):
    # R4 regression (task packet §4): operators need an explicit query for
    # dead-lettered outbox rows and a redrive that only ever moves a row that
    # is actually dead_letter - not a blind re-dispatch on unknown state.
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="outbox-dl-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    service.receive_aml_screening(adapter, screening_callback(screening["id"], "possible_match", event_id=str(uuid4())), idempotency_key="outbox-dl-callback-001", **webhook_headers())
    bus = LocalEventBus()
    bus.failure_mode = "timeout"
    publisher = OutboxPublisher(m04["repository"], bus, max_attempts=1)
    result = publisher.run_once("worker-outbox-dl")
    assert result.dead_lettered == 2

    dead = publisher.dead_letters(TENANT)
    assert len(dead) == 2 and all(event.status == "dead_letter" for event in dead)

    publisher.redrive(TENANT, dead[0].event_id, operator_id="20000000-0000-0000-0000-000000000099", reason_code="confirmed_safe_to_resend")
    snapshot = m04["repository"].snapshot()
    redriven = snapshot.outbox[(TENANT, dead[0].event_id)]
    assert redriven.status == "retry" and redriven.redrive_reason == "confirmed_safe_to_resend"
    assert any(event.action == "m04.outbox_redrive" and event.result == "redriven" for event in snapshot.audit_events)

    with pytest.raises(ConflictError):  # already moved off dead_letter: no blind re-redrive
        publisher.redrive(TENANT, dead[0].event_id, operator_id="op", reason_code="duplicate_attempt")


def test_dispatch_job_dead_letter_query_and_safe_operator_redrive(m04, officer):
    # R4 regression (task packet §4): same explicit query/safe-redrive
    # contract for dispatch jobs that dead-lettered after a provider timeout.
    service = m04["service"]
    m04["provider"].failure_mode = "timeout"
    service.start_aml_screening(officer, screening_request(), idempotency_key="dispatch-dl-screen-001")
    worker = ScreeningDispatchWorker(m04["repository"], m04["provider"])
    result = worker.run_once("worker-dispatch-dl")
    assert result.manual_required == 1

    dead = worker.dead_letters(TENANT)
    assert len(dead) == 1 and dead[0].status == "dead_letter"

    worker.redrive(TENANT, dead[0].id, operator_id="20000000-0000-0000-0000-000000000099", reason_code="provider_recovered")
    snapshot = m04["repository"].snapshot()
    redriven = snapshot.jobs[(TENANT, dead[0].id)]
    assert redriven.status == "pending" and redriven.redrive_reason == "provider_recovered"
    assert any(event.action == "m04.dispatch_job_redrive" and event.result == "redriven" for event in snapshot.audit_events)

    with pytest.raises(ConflictError):  # already moved off dead_letter: no blind re-redrive
        worker.redrive(TENANT, dead[0].id, operator_id="op", reason_code="duplicate_attempt")


def test_dispatch_timeout_never_regresses_a_screening_resolved_by_another_path(m04, officer):
    # R4 regression (§0.7 bundled minor item): _mark_manual_required must
    # guard against overwriting a screening whose state has already moved
    # past "pending" (e.g. a duplicate dispatch race), and must not publish
    # a second manual-required clearance for it.
    service = m04["service"]
    m04["provider"].failure_mode = "timeout"
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="race-screen-001").data
    worker = ScreeningDispatchWorker(m04["repository"], m04["provider"])
    leased = worker._lease("worker-race", limit=50)
    assert len(leased) == 1
    tenant_id, job_id = leased[0]

    def resolve_elsewhere(state):
        row = state.screenings[(TENANT, screening["id"])]
        row.state = "clear"
        row.version += 1
    m04["repository"].atomic(resolve_elsewhere)
    before_clearance_count = len(m04["repository"].snapshot().clearances)

    worker._mark_manual_required(tenant_id, screening["id"], job_id, "worker-race")

    snapshot = m04["repository"].snapshot()
    assert snapshot.screenings[(TENANT, screening["id"])].state == "clear"  # not regressed to "error"
    assert len(snapshot.clearances) == before_clearance_count  # no duplicate manual-required clearance
    assert next(iter(snapshot.jobs.values())).status == "dead_letter"  # the job still terminates


def test_outbox_worker_reclaims_a_lease_abandoned_by_a_dead_worker(m04, officer):
    # F4 regression: a worker that leases rows and then dies must not leave
    # them stuck in "leased" forever; a later worker must redrive them once
    # the lease has expired.
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="reclaim-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    service.receive_aml_screening(adapter, screening_callback(screening["id"], "possible_match", event_id=str(uuid4())), idempotency_key="reclaim-callback-001", **webhook_headers())
    bus = LocalEventBus()
    publisher = OutboxPublisher(m04["repository"], bus)

    leased = publisher._lease("worker-dead", limit=50)
    assert len(leased) == 2

    def expire_lease(state):
        for event in state.outbox.values():
            event.lease_until = m04["clock"].value  # the dead worker's 30s lease has elapsed
    m04["repository"].atomic(expire_lease)

    reclaimed = publisher.run_once("worker-b")
    assert reclaimed.processed == 2  # under the old bug these rows stay "leased" forever and this would be 0
    assert len(bus.envelopes) == 2
    snapshot = m04["repository"].snapshot()
    assert all(event.status == "published" for event in snapshot.outbox.values())


def test_dispatch_worker_reclaims_a_job_lease_abandoned_by_a_dead_worker(m04, officer):
    service = m04["service"]
    service.start_aml_screening(officer, screening_request(), idempotency_key="dispatch-reclaim-001")
    worker = ScreeningDispatchWorker(m04["repository"], m04["provider"])

    leased = worker._lease("worker-dead", limit=50)
    assert len(leased) == 1

    def expire_lease(state):
        for job in state.jobs.values():
            job.lease_until = m04["clock"].value
    m04["repository"].atomic(expire_lease)

    result = worker.run_once("worker-b")
    assert result.dispatched == 1
    snapshot = m04["repository"].snapshot()
    job = next(iter(snapshot.jobs.values()))
    assert job.status == "done" and job.redrive_reason == "lease_expired_redrive"


def test_receive_aml_screening_requires_valid_webhook_headers(m04, officer):
    # F5 regression: the OpenAPI-required X-Webhook-Timestamp/-Nonce and
    # X-Integration-Key-Id must actually be checked, not silently ignored.
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="webhook-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    body = screening_callback(screening["id"], "clear", event_id=str(uuid4()))

    with pytest.raises(UnauthorizedError) as missing:
        service.receive_aml_screening(adapter, body, idempotency_key="webhook-callback-missing")
    assert missing.value.status == 401

    with pytest.raises(UnauthorizedError):
        service.receive_aml_screening(
            adapter, body, idempotency_key="webhook-callback-stale",
            webhook_timestamp=str(int(NOW.timestamp()) - 301), webhook_nonce="n" * 32, integration_key_id="integration-key-01",
        )

    with pytest.raises(UnauthorizedError):
        service.receive_aml_screening(
            adapter, body, idempotency_key="webhook-callback-short-nonce",
            webhook_timestamp=str(int(NOW.timestamp())), webhook_nonce="short", integration_key_id="integration-key-01",
        )

    accepted = service.receive_aml_screening(adapter, body, idempotency_key="webhook-callback-ok", **webhook_headers())
    assert accepted.data["status"] == "accepted"


def test_controller_threads_webhook_headers_to_the_service(m04, officer):
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="webhook-ctl-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    controller = M04Controller(service)
    body = screening_callback(screening["id"], "clear", event_id=str(uuid4()))

    denied = controller.handle("receive_aml_screening", adapter, body=body, headers={"Idempotency-Key": "webhook-ctl-missing"})
    assert denied.status == 401

    accepted = controller.handle(
        "receive_aml_screening", adapter, body=body,
        headers={
            "Idempotency-Key": "webhook-ctl-ok",
            "X-Webhook-Timestamp": str(int(NOW.timestamp())),
            "X-Webhook-Nonce": "n" * 32,
            "X-Integration-Key-Id": "integration-key-01",
        },
    )
    assert accepted.status == 202


def test_consumer_kyc_rejection_emits_aml_case_changed_and_action_key_matches_id(m04, officer):
    # F4 regression: the case_action dict key must be the same uuid as the
    # stored action's id, and annotating an open case must emit aml.case_changed
    # so M04's own case-version bump is observable like every other mutation.
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="consumer-kyc-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    service.receive_aml_screening(adapter, screening_callback(screening["id"], "possible_match", event_id=str(uuid4())), idempotency_key="consumer-kyc-callback-001", **webhook_headers())
    case_id = service.list_aml_cases(officer).data["items"][0]["id"]

    consumer = AmlEventConsumer(m04["repository"])
    before_event_ids = {event.event_id for event in m04["repository"].snapshot().outbox.values()}
    payload = {"submission_id": str(uuid4()), "application_id": APPLICATION_A, "decision": "rejected", "next_review_due_at": None}
    result = consumer.consume(incoming("kyc.decision_recorded", "M03", "kyc_submission", APPLICATION_A, 1, payload))
    assert result.result_code == "kyc_rejection_annotated"

    snapshot = m04["repository"].snapshot()
    for key, action in snapshot.case_actions.items():
        assert key == (action.tenant_id, action.id)
    new_events = [event for event in snapshot.outbox.values() if event.event_id not in before_event_ids]
    assert any(event.event_type == "aml.case_changed" and event.aggregate_id == case_id for event in new_events)


def test_consumer_profile_refresh_emits_business_clearance_changed(m04, officer):
    # F4 regression: downgrading an approved clearance for a refresh must
    # publish business_clearance.changed, not just mutate state silently.
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="consumer-refresh-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    service.receive_aml_screening(adapter, screening_callback(screening["id"], "clear", event_id=str(uuid4())), idempotency_key="consumer-refresh-callback-001", **webhook_headers())

    consumer = AmlEventConsumer(m04["repository"])
    before_event_ids = {event.event_id for event in m04["repository"].snapshot().outbox.values()}
    payload = {"customer_id": CUSTOMER_A, "changed_field_codes": ["identity_evidence"], "profile_evidence_ref": str(uuid4())}
    result = consumer.consume(incoming("customer.profile_updated", "M01", "customer", CUSTOMER_A, 1, payload))
    assert result.result_code.startswith("clearances_flagged_for_refresh")

    snapshot = m04["repository"].snapshot()
    new_events = [event for event in snapshot.outbox.values() if event.event_id not in before_event_ids]
    assert any(
        event.event_type == "business_clearance.changed" and event.payload["decision"] == "pending" for event in new_events
    )


def test_aml_case_changed_envelope_version_matches_restricted_record_version(m04, officer):
    # F4 regression: the aml.case_changed envelope's aggregate_version must be
    # the case's own version, not whatever aggregate the triggering command's
    # outcome happened to report (here, the screening's version).
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="version-screen-001").data
    adapter = ActorContext(TENANT, "20000000-0000-0000-0000-000000000006", frozenset({"aml_adapter"}), principal_type="service")
    service.receive_aml_screening(adapter, screening_callback(screening["id"], "possible_match", event_id=str(uuid4())), idempotency_key="version-callback-001", **webhook_headers())

    snapshot = m04["repository"].snapshot()
    case_event = next(event for event in snapshot.outbox.values() if event.event_type == "aml.case_changed")
    case = next(iter(snapshot.cases.values()))
    screening_row = snapshot.screenings[(TENANT, screening["id"])]
    assert screening_row.version == 2 and case.version == 1  # distinct aggregates, distinct versions
    assert case_event.aggregate_version == case.version == case_event.payload["restricted_record_version"]


def test_production_composition_refuses_fake_adapters():
    repository = InMemoryRepository()
    provider = FakeScreeningProvider()
    evidence = FakeEvidenceStore()
    application_access = FakeApplicationAccess()
    with pytest.raises(RuntimeError):
        AmlCftService(repository, provider, evidence, application_access, environment="production")
