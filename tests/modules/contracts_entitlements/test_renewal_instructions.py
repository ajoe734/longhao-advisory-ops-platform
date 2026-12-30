"""UC-11 F-E04. The source document, one paid period and the next sale are different facts."""
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

import pytest

from modules.contracts_entitlements.domain import (
    ClearanceStatus, ConflictError, ForbiddenError, StaleVersionError, ValidationError,
    canonical_hash, new_id, wire_time,
)
from workers.tasks.contracts_entitlements.tasks import DueStartWorker, LocalEventBus, OutboxPublisher
from conftest import (
    APPLICATION_A, CUSTOMER_ACTOR, TENANT, accept_application, create_approved_package,
    customer_ctx, entitlement_service_ctx, operator_ctx, register_application, service_selection,
    set_gates, sign_application, supervisor_ctx,
)


def setup_contract(m02, *, two=False):
    package, doc = create_approved_package(m02)
    selections = [service_selection()]
    if two:
        selections.append(service_selection("monthly_addon", "500.000000", "year"))
    register_application(m02, APPLICATION_A, CUSTOMER_ACTOR, package["id"], selections=selections)
    _, _, signed = sign_application(m02, APPLICATION_A, package, doc)
    gates = dict(kyc_id=new_id(), suitability_id=new_id(), clearance_id=new_id())
    set_gates(m02, APPLICATION_A, **gates)
    contract_id = accept_application(m02, APPLICATION_A, package, signed, **gates).data["contract_id"]
    m02["service"].renewal_review_clear = lambda *args: True
    m02["service"].subscription_renewal_guard = lambda contract, selections: True
    return contract_id


def instruction(m02, cid, decision="declined", *, at=None, evidence_id=None, **overrides):
    state = m02["repository"].snapshot()
    contract = state.contracts[TENANT, cid]
    services = sorted(state.contract_services.values(), key=lambda row: row.id)
    now = at or m02["clock"]()
    body = {"decision": decision, "contract_service_ids": [row.id for row in services],
            "customer_request_evidence_id": evidence_id or new_id(), "requested_at": wire_time(now)}
    material = {
        "purpose": "renewal_instruction", "tenant_id": TENANT, "contract_id": cid,
        "customer_id": contract.customer_id, "contract_version": contract.version,
        "package_version_id": contract.package_version_id, "decision": decision,
        "requested_at": wire_time(now), "currency": contract.currency,
        "services": [{"contract_service_id": s.id, "service_chain_id": s.service_chain_id,
                      "starts_at": wire_time(s.starts_at), "ends_at": wire_time(s.ends_at),
                      "service_code": s.service_code, "amount": s.untaxed_contract_amount,
                      "terms": s.features_snapshot} for s in services],
    }
    material.update(overrides)
    m02["evidence"].add(TENANT, body["customer_request_evidence_id"], customer_id=CUSTOMER_ACTOR,
                        document_sha256=canonical_hash(material))
    return body


def send(m02, cid, body, version=1, key="notice-0001", context=None):
    return m02["service"].record_renewal_instruction(
        context or operator_ctx(), cid, body, expected_version=version, idempotency_key=key)


def test_paid_term_and_history_survive_withdrawal(m02):
    cid = setup_contract(m02)
    request = instruction(m02, cid, "authorized")
    first = send(m02, cid, request)
    assert first.data["services"][0]["auto_renew"] is True
    assert first.etag == '"2"'
    m02["payments"].set_condition(TENANT, APPLICATION_A, "confirmed")
    m02["service"].evaluate_entitlements(
        entitlement_service_ctx(), cid, {"cause_event_id": new_id(), "policy_version": "policy-v1"},
        expected_version=2, idempotency_key="payments-01")
    old = m02["repository"].snapshot()
    contract = old.contracts[TENANT, cid]
    assert contract.status == "effective"
    request = instruction(m02, cid)
    saved = send(m02, cid, request, contract.version, "withdraw-0001")
    assert saved.data["services"][0]["renewal_instruction"] == "declined"
    assert saved.data["services"][0]["auto_renew"] is False
    assert saved.data["termination_effective_at"] is None
    assert saved.data["state"] == "effective"
    assert send(m02, cid, request, contract.version, "withdraw-0001").idempotency_replayed
    with pytest.raises(ConflictError, match="different payload"):
        send(m02, cid, dict(request, decision="authorized"), contract.version, "withdraw-0001")
    now = m02["repository"].snapshot()
    assert old.entitlements == now.entitlements
    assert old.jobs == now.jobs
    assert not now.amendments
    events = [e for e in now.outbox.values() if e.event_type == "contract.renewal_instruction_recorded"]
    assert [e.payload["decision"] for e in events] == ["authorized", "declined"]
    assert all("customer_request_evidence_id" not in e.payload for e in events)
    assert len(now.renewal_instructions) == 2
    lookup = m02["service"].get_contract(operator_ctx(), cid, change_operation="record_renewal_instruction",
                                         change_key="withdraw-0001").data
    assert lookup["change_receipt"]["request_sha256"] == canonical_hash({"contract_id": cid, **request})
    assert "change_receipt" not in m02["service"].get_contract(replace(operator_ctx(), actor_id=new_id()), cid,
        change_operation="record_renewal_instruction", change_key="withdraw-0001").data
    with pytest.raises(ConflictError) as err:
        send(m02, cid, instruction(m02, cid, "authorized"), saved.data["version"], "renew-now")
    assert err.value.code == "renewal_authorization_unavailable"

    # Even a paginated read started before the cutoff must lose access on time.
    right, = old.entitlements.values()
    service = m02["service"]
    worker = DueStartWorker(m02["repository"], service)
    started = m02["clock"]()
    m02["clock"].value = right.valid_until - timedelta(microseconds=1)
    assert worker.run_once().processed == 0
    assert service.list_customer_entitlements(operator_ctx(), CUSTOMER_ACTOR).data["items"][0]["state"] == "active"
    m02["clock"].advance(microseconds=1)
    assert not service.list_customer_entitlements(
        operator_ctx(), CUSTOMER_ACTOR, state_filter="active", as_of=started).data["items"]
    assert service.list_customer_entitlements(operator_ctx(), CUSTOMER_ACTOR).data["items"][0]["state"] == "expired"
    assert worker.run_once().processed == 1
    assert worker.run_once().processed == 0
    expired = m02["repository"].snapshot()
    assert expired.entitlements[TENANT, right.id].status == "expired"
    assert expired.contracts[TENANT, cid].terminated_at is None



@pytest.mark.parametrize("changed", [{"purpose": "contract_termination"}, {"contract_id": "different"},
                                    {"decision": "authorized"}, {"contract_version": 2},
                                    {"currency": "USD"}, {"services": []}])
def test_original_request_is_bound_to_the_terms(m02, changed):
    cid = setup_contract(m02)
    with pytest.raises(ValidationError) as err:
        request = instruction(m02, cid, **changed)
        send(m02, cid, dict(request, decision="declined"))
    assert err.value.code == "renewal_notice_mismatch"
    assert not m02["repository"].snapshot().renewal_instructions


def test_denied_specialist_and_wrong_actor_paths_are_atomic(m02):
    cid = setup_contract(m02)
    request = instruction(m02, cid)
    for actor in [customer_ctx(CUSTOMER_ACTOR), supervisor_ctx(), entitlement_service_ctx()]:
        with pytest.raises(ForbiddenError):
            send(m02, cid, request, context=actor)
    with pytest.raises(StaleVersionError):
        send(m02, cid, request, version=5)
    for clear in (None, lambda *args: False):
        m02["service"].renewal_review_clear = clear
        with pytest.raises(ConflictError) as err:
            send(m02, cid, request)
        assert err.value.code == "renewal_specialist_required"
    m02["service"].renewal_review_clear = lambda *args: True
    m02["gates"].set_clearance(TENANT, APPLICATION_A, ClearanceStatus(new_id(), "pending", 2, None))
    with pytest.raises(ConflictError) as err:
        send(m02, cid, request)
    assert err.value.code == "renewal_specialist_required"
    assert not m02["repository"].snapshot().renewal_instructions


def test_no_partial_duplicate_or_expired_period(m02):
    cid = setup_contract(m02, two=True)
    request = instruction(m02, cid)
    assert len(request["contract_service_ids"]) == 2
    for ids in ([new_id()], request["contract_service_ids"][:1], request["contract_service_ids"][:1] * 2):
        with pytest.raises((ConflictError, ValidationError)):
            send(m02, cid, dict(request, contract_service_ids=ids))
    first = send(m02, cid, request)
    assert [s["renewal_instruction"] for s in first.data["services"]] == ["declined", "declined"]
    assert len(m02["repository"].snapshot().renewal_instructions) == 1
    m02["clock"].advance(days=370)
    with pytest.raises(ConflictError):
        send(m02, cid, instruction(m02, cid, "authorized"), 2, "new-grant")


def test_outbox_failure_rolls_back_instruction_and_receipt(m02, monkeypatch):
    cid = setup_contract(m02)
    request = instruction(m02, cid)
    old = m02["repository"].snapshot()
    def unavailable(*args, **kwargs):
        raise RuntimeError("test outbox failure")
    monkeypatch.setattr(m02["service"], "_emit", unavailable)
    with pytest.raises(RuntimeError, match="test outbox failure"):
        send(m02, cid, request)
    assert old == m02["repository"].snapshot()


def test_original_amendment_consent_cannot_override_a_later_decline(m02):
    cid = setup_contract(m02)
    service = m02["service"]
    contract = service.get_contract(operator_ctx(), cid).data
    terms = {"contract_id": cid, "amendment_type": "renewal", "service_selections": contract["service_selections"],
             "effective_at": contract["service_ends_at"], "new_package_version_id": contract["package_version_id"]}

    def confirmation(**binding):
        asset = new_id()
        m02["evidence"].add(TENANT, asset, customer_id=CUSTOMER_ACTOR,
            document_sha256=canonical_hash({"purpose": "contract_amendment", "granted": True, **terms, **binding}))
        return asset

    def renew(asset):
        payload = {k: v for k, v in terms.items() if k != "contract_id"}
        if asset:
            payload["customer_consent_evidence_id"] = asset
        return service.create_contract_amendment(operator_ctx(), cid, payload,
                                                 expected_version=2, idempotency_key="renew-again")

    original = confirmation()
    decline = instruction(m02, cid)
    send(m02, cid, decline)
    with pytest.raises(ConflictError) as missing:
        renew(None)
    assert missing.value.code == "customer_consent_required"
    with pytest.raises(ValidationError) as old:
        renew(original)
    assert old.value.code == "customer_consent_mismatch"
    assert not m02["repository"].snapshot().amendments
    fresh = confirmation(contract_version=2, after_nonrenewal=decline["customer_request_evidence_id"])
    assert renew(fresh).status == 201
    first, second = service.get_contract(operator_ctx(), cid).data["services"]
    assert first["renewal_instruction"] == "declined" and not first["auto_renew"]
    assert second["renewal_instruction"] is None and not second["auto_renew"]
    assert second["status"] == "locked"


@pytest.mark.parametrize("blocked", ["review", "gates", "unavailable"])
def test_no_renewal_action_before_specialist_clearance(m02, blocked):
    cid = setup_contract(m02)
    service = m02["service"]
    if blocked == "review":
        service.renewal_review_clear = lambda contract: False
    elif blocked == "gates":
        m02["gates"].set_clearance(TENANT, APPLICATION_A, ClearanceStatus(new_id(), "pending", 2, None))
    else:
        def timeout(contract):
            raise TimeoutError("review unavailable")
        service.renewal_review_clear = timeout
    detail = service.get_contract(operator_ctx(), cid).data
    assert "record_renewal_instruction" not in detail["allowed_actions"]
    assert not detail["services"][0]["can_authorize_renewal"]
    with pytest.raises(ConflictError) as error:
        send(m02, cid, instruction(m02, cid))
    assert error.value.code == "renewal_specialist_required"
    assert not m02["repository"].snapshot().renewal_instructions


def test_current_offer_is_read_after_the_local_contract_snapshot_and_never_for_the_customer(m02, monkeypatch):
    cid = setup_contract(m02)
    service = m02["service"]
    repo = m02["repository"]
    original = repo.atomic
    reading = False
    calls = []

    def track_snapshot(callback):
        nonlocal reading
        reading = True
        try:
            return original(callback)
        finally:
            reading = False

    def review(contract):
        assert not reading
        calls.append("review")
        return True

    def sale(contract, selections):
        assert not reading
        calls.append("sale")
        raise TimeoutError("catalogue unavailable")

    monkeypatch.setattr(repo, "atomic", track_snapshot)
    service.renewal_review_clear = review
    service.subscription_renewal_guard = sale
    private = service.get_contract(customer_ctx(CUSTOMER_ACTOR), cid).data
    assert "record_renewal_instruction" not in private["allowed_actions"]
    assert not private["services"][0]["can_authorize_renewal"]
    assert not calls
    detail = service.get_contract(operator_ctx(), cid).data
    assert calls == ["review", "sale"]
    assert "record_renewal_instruction" in detail["allowed_actions"]
    assert not detail["services"][0]["can_authorize_renewal"]


def test_renewal_authorization_needs_all_current_terms_and_a_fresh_read(m02):
    cid = setup_contract(m02, two=True)
    service = m02["service"]
    assert all(row["can_authorize_renewal"] for row in service.get_contract(operator_ctx(), cid).data["services"])
    receipt = send(m02, cid, instruction(m02, cid))
    assert not any(row["can_authorize_renewal"] for row in receipt.data["services"])
    assert all(row["can_authorize_renewal"] for row in service.get_contract(operator_ctx(), cid).data["services"])
    state = m02["repository"].snapshot()
    row = next(iter(state.contract_services.values()))
    row.features_snapshot = {**row.features_snapshot, "offer_version": "changed"}
    m02["repository"].replace_for_test(state)
    changed = service.get_contract(operator_ctx(), cid).data
    assert not any(row["can_authorize_renewal"] for row in changed["services"])
    with pytest.raises(ConflictError) as err:
        send(m02, cid, instruction(m02, cid, "authorized"), 2, "changed-offer")
    assert err.value.code == "subscription_terms_unavailable"


def test_authorization_offer_expires_with_approval_but_decline_stays_available(m02, monkeypatch):
    cid = setup_contract(m02)
    service = m02["service"]
    assert service.get_contract(operator_ctx(), cid).data["services"][0]["can_authorize_renewal"]
    monkeypatch.setattr(service, "_capabilities_available", lambda *args: False)
    assert not service.get_contract(operator_ctx(), cid).data["services"][0]["can_authorize_renewal"]
    with pytest.raises(ConflictError) as denied:
        send(m02, cid, instruction(m02, cid, "authorized"))
    assert denied.value.code == "renewal_authorization_unavailable"
    assert send(m02, cid, instruction(m02, cid)).data["services"][0]["renewal_instruction"] == "declined"


def test_replay_requires_a_current_operator_and_a_confirmed_unchanged_request(m02):
    cid = setup_contract(m02)
    request = instruction(m02, cid)
    saved = send(m02, cid, request)
    wrong_role = replace(operator_ctx(), roles=frozenset({"sales"}))
    with pytest.raises(ForbiddenError):
        send(m02, cid, request, context=wrong_role)
    assert send(m02, cid, request) == replace(saved, idempotency_replayed=True)
    declined = instruction(m02, cid)
    with pytest.raises(ConflictError) as denied:
        send(m02, cid, declined, 2, "notice-0002")
    assert denied.value.code == "renewal_instruction_unchanged"
    assert len(m02["repository"].snapshot().renewal_instructions) == 1


def test_older_dated_authorization_cannot_undo_a_newer_decline(m02):
    cid = setup_contract(m02)
    earlier = m02["clock"]()
    m02["clock"].advance(minutes=5)
    send(m02, cid, instruction(m02, cid))
    m02["clock"].advance(minutes=1)
    old = m02["repository"].snapshot()
    # The envelope and digest are valid for the current version but the
    # customer's instruction precedes their already recorded withdrawal.
    delayed = instruction(m02, cid, "authorized", at=earlier)
    with pytest.raises(ValidationError) as rejected:
        send(m02, cid, delayed, 2, "delayed-grant")
    assert rejected.value.code == "renewal_notice_mismatch"
    after = m02["repository"].snapshot()
    rejected_event, = after.audit_events[len(old.audit_events):]
    assert (rejected_event.result, rejected_event.reason_code) == ("rejected", rejected.value.code)
    assert after == replace(old, audit_events=[*old.audit_events, rejected_event])
    fresh = send(m02, cid, instruction(m02, cid, "authorized"), 2, "fresh-grant")
    assert fresh.data["services"][0]["auto_renew"] is True


def test_different_operators_can_reuse_a_request_key_without_sharing_an_event(m02):
    cid = setup_contract(m02)
    first, second = operator_ctx(), replace(operator_ctx(), actor_id=new_id())
    shared_key = "operator-local-1"
    grant = instruction(m02, cid, "authorized")
    send(m02, cid, grant, 1, shared_key, first)
    m02["clock"].advance(minutes=2)
    decline = instruction(m02, cid)
    send(m02, cid, decline, 2, shared_key, second)
    for actor, body, version in ((first, grant, 1), (second, decline, 2)):
        receipt = send(m02, cid, body, version, shared_key, actor)
        assert receipt.idempotency_replayed and receipt.data["version"] == version + 1
    published = [e for e in m02["repository"].snapshot().outbox.values()
                 if e.event_type == "contract.renewal_instruction_recorded"]
    assert [e.payload["decision"] for e in published] == ["authorized", "declined"]
    assert len({e.idempotency_key for e in published}) == 2
    assert [e.idempotency_key for e in published] == [
        f"renewal-instruction:{cid}:2", f"renewal-instruction:{cid}:3"]


@pytest.mark.parametrize("source", ["absent", "stopped", "timeout"])
def test_missing_or_stopped_offer_blocks_authorization_but_not_decline(m02, source):
    cid = setup_contract(m02)
    service = m02["service"]

    def unavailable(contract, selections):
        if source == "timeout":
            raise TimeoutError("catalog unavailable")
        return False

    service.subscription_renewal_guard = None if source == "absent" else unavailable
    detail = service.get_contract(operator_ctx(), cid).data
    assert "record_renewal_instruction" in detail["allowed_actions"]
    assert not detail["services"][0]["can_authorize_renewal"]
    with pytest.raises(ConflictError) as error:
        send(m02, cid, instruction(m02, cid, "authorized"))
    assert error.value.code == "subscription_terms_unavailable"
    assert not m02["repository"].snapshot().renewal_instructions
    assert send(m02, cid, instruction(m02, cid)).data["services"][0]["renewal_instruction"] == "declined"


@pytest.mark.parametrize("lookup", ["required", "condition_ref", "received_refs"])
def test_payment_timeout_blocks_authorization_but_keeps_refusal_available(m02, monkeypatch, lookup):
    cid = setup_contract(m02)
    service = m02["service"]
    assert service.get_contract(operator_ctx(), cid).data["services"][0]["can_authorize_renewal"]

    def unavailable(*args):
        raise TimeoutError("payment mirror unavailable")

    with monkeypatch.context() as outage:
        outage.setattr(m02["payments"], lookup, unavailable)
        detail = service.get_contract(operator_ctx(), cid).data
        assert "record_renewal_instruction" in detail["allowed_actions"]
        assert not detail["services"][0]["can_authorize_renewal"]
        with pytest.raises(ConflictError) as denied:
            send(m02, cid, instruction(m02, cid, "authorized"))
        assert denied.value.code == "renewal_authorization_unavailable"
        assert not m02["repository"].snapshot().renewal_instructions
        send(m02, cid, instruction(m02, cid), key="decline-outage")

    restored = service.get_contract(operator_ctx(), cid).data["services"][0]
    assert restored["renewal_instruction"] == "declined"
    assert restored["auto_renew"] is False
    assert restored["can_authorize_renewal"]


def test_contract_source_replay_after_publish_timeout(m02):
    """A retry must publish the original instructions even after termination."""
    cid = setup_contract(m02)
    service, repository, clock = m02["service"], m02["repository"], m02["clock"]
    send(m02, cid, instruction(m02, cid, "authorized"))
    m02["payments"].set_condition(TENANT, APPLICATION_A, "confirmed")
    service.evaluate_entitlements(
        entitlement_service_ctx(), cid, {"cause_event_id": new_id(), "policy_version": "policy-v1"},
        expected_version=2, idempotency_key="payments-01")
    send(m02, cid, instruction(m02, cid), version=3, key="withdraw-0001")
    bus = LocalEventBus()
    publisher = OutboxPublisher(repository, bus, clock=clock)
    bus.failure_mode = "timeout"
    before = repository.snapshot()
    assert publisher.run_once("first").retried == len(before.outbox)
    assert not bus.envelopes

    terms = {"requested_at": wire_time(clock()), "effective_at": wire_time(clock()),
             "reason_code": "customer_withdrawal", "refund_evaluation_required": True}
    evidence = new_id()
    m02["evidence"].add(TENANT, evidence, customer_id=CUSTOMER_ACTOR, document_sha256=canonical_hash(
        {"purpose": "contract_termination", "contract_id": cid, **terms}))
    service.terminate_contract(operator_ctx(), cid, {**terms, "customer_request_evidence_id": evidence},
                               expected_version=4, idempotency_key="terminate-0001")
    ended = repository.snapshot()
    bus.failure_mode = None
    clock.advance(seconds=10)
    assert publisher.run_once("replacement").processed == len(ended.outbox)
    assert publisher.run_once("again").processed == 0
    stream = [e for e in bus.envelopes.values() if e["aggregate_type"] == "contract" and e["aggregate_id"] == cid]
    assert [(e["sequence_no"], e["event_type"]) for e in stream] == [
        (1, "contract.renewal_instruction_recorded"), (2, "contract.effective"),
        (3, "contract.renewal_instruction_recorded"), (4, "contract.terminated"),
    ]
    schemas = Path(__file__).resolve().parents[3] / "events" / "schemas"
    for event in stream:
        schema = json.loads((schemas / f'{event["event_type"]}.v1.schema.json').read_text(encoding="utf-8"))
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(event)
        source = before if event["sequence_no"] < 4 else ended
        assert event == source.outbox[TENANT, event["event_id"]].envelope()
    after = repository.snapshot()
    assert after.contracts == ended.contracts
    assert after.entitlements == ended.entitlements
    assert after.renewal_instructions == ended.renewal_instructions


@pytest.mark.parametrize("key", ["shared-01", "x" * 128], ids=["same-command-key", "max-length"])
def test_activation_and_termination_have_distinct_outbox_keys(m02, key):
    """The command key is scoped by actor and operation, the outbox key by producer."""
    cid = setup_contract(m02, two=True)
    service, repository, clock = m02["service"], m02["repository"], m02["clock"]
    m02["payments"].set_condition(TENANT, APPLICATION_A, "confirmed")
    service.evaluate_entitlements(
        entitlement_service_ctx(), cid, {"cause_event_id": new_id(), "policy_version": "policy-v1"},
        expected_version=1, idempotency_key=key)
    terms = {"requested_at": wire_time(clock()), "effective_at": wire_time(clock()),
             "reason_code": "customer_withdrawal", "refund_evaluation_required": True}
    evidence = new_id()
    m02["evidence"].add(TENANT, evidence, customer_id=CUSTOMER_ACTOR, document_sha256=canonical_hash(
        {"purpose": "contract_termination", "contract_id": cid, **terms}))
    request = {**terms, "customer_request_evidence_id": evidence}
    service.terminate_contract(operator_ctx(), cid, request, expected_version=2, idempotency_key=key)
    events = repository.snapshot().outbox
    service.terminate_contract(operator_ctx(), cid, request, expected_version=2, idempotency_key=key)
    assert repository.snapshot().outbox == events
    changes = [e.payload["state"] for e in events.values() if e.event_type == "entitlement.changed"]
    assert changes == ["active", "active", "revoked", "revoked"]
    schemas = Path(__file__).resolve().parents[3] / "events" / "schemas"
    for event in events.values():
        schema = json.loads((schemas / f"{event.event_type}.v1.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(event.envelope())
    assert len({e.idempotency_key for e in events.values()}) == len(events)


def test_renewal_routed_before_effect_to_ownership_pool(m02):
    """An instruction must fill the M11 sequence without assigning a customer."""
    from types import SimpleNamespace

    from longhao_platform.synthetic_world import SyntheticWorld
    from modules.ownership_pool.plugin import _synthetic

    world = SyntheticWorld()
    world.bind("M02", m02["repository"])
    _synthetic(SimpleNamespace(
        config=SimpleNamespace(environment="test", synthetic_providers=True),
        _synthetic_world=world,
    ))
    snapshot = world.modules["M11"].repository.snapshot
    cid = setup_contract(m02)
    send(m02, cid, instruction(m02, cid, "authorized"))
    world.relay()
    assert [(d.status, d.code) for d in world.deliveries if d.target == "M11"] == [
        ("applied", "renewal_instruction_observed"),
    ]
    assert not snapshot().contracts and not snapshot().current_assignment

    m02["payments"].set_condition(TENANT, APPLICATION_A, "confirmed")
    m02["service"].evaluate_entitlements(
        entitlement_service_ctx(), cid, {"cause_event_id": new_id(), "policy_version": "policy-v1"},
        expected_version=2, idempotency_key="payments-01")
    world.relay()
    assert not world.failures
    assert snapshot().contracts[TENANT, cid].customer_id == CUSTOMER_ACTOR
    assert not snapshot().current_assignment  # No active ownership policy in this world.


def test_consumed_renewal_evidence_cannot_be_rebound_to_another_decision(m02):
    cid = setup_contract(m02)
    grant = instruction(m02, cid, "authorized")
    send(m02, cid, grant)
    assert send(m02, cid, grant).idempotency_replayed
    before = m02["repository"].snapshot()
    # Even if the evidence provider reassigns the original ID to a matching new document.
    reused = instruction(m02, cid, evidence_id=grant["customer_request_evidence_id"])
    with pytest.raises(ValidationError) as error:
        send(m02, cid, reused, 2, "withdraw-reused")
    assert error.value.code == "renewal_notice_mismatch"
    rejected = m02["repository"].snapshot()
    assert rejected.audit_events[-1].reason_code == "renewal_notice_mismatch"
    assert replace(rejected, audit_events=rejected.audit_events[:-1]) == before
    fresh = instruction(m02, cid)
    send(m02, cid, fresh, 2, "withdraw-fresh")
    assert send(m02, cid, fresh, 2, "withdraw-fresh").idempotency_replayed
    after = m02["repository"].snapshot()
    assert len(after.renewal_instructions) == 2
    assert len(after.outbox) == len(before.outbox) + 1
