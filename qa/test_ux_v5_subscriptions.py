"""UX5-SUBSCRIPTION S04.1 work views and S04.2 decisions through the composed API, with synthetic providers.

The step-by-step UC-04 cases are in tests/modules/ux5_subscription. The 1440x900 screens are in
apps/admin/tests/subscription-layout.test.mjs.
"""
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest

from longhao_platform import synthetic_seed
from longhao_platform.synthetic_seed import iso
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.contracts_entitlements.domain import ActorContext, canonical_hash, wire_time
from modules.subscriptions.service import RECHECK_INTERVAL
from qa.test_ux_v4_matching import auth
from qa.test_ux_v4_subscriptions import APPLICATIONS, check_and_accept, model_checkout, pay, platform, response_schema, sign  # noqa: F401
from tests.modules.contracts_entitlements.termination import termination_request
from tests.modules.ux5_subscription.test_ux5_subflow_behavior import (  # noqa: F401
    ReturnCase, STD_SERVICE_CODE, _advance_clock, _monthly_renewal, _monthly_review, _unknown_activation, harness,
)

VIEWS = {"company", "external", "customer", "review", "technical", "upcoming", "settled"}


def test_contract_change_receipt_confirms_only_the_original_operator_and_contract(harness):
    h = harness
    customer, _, contract, renewal = _monthly_renewal(h)
    path = f"/contracts/{contract}"
    operator = "contract-operator"
    key = f"change-{uuid4()}"
    query = {"X-Contract-Change-Operation": "create_contract_amendment", "X-Contract-Change-Key": key}
    assert "change_receipt" not in h.call(operator, "GET", path, headers=query).body
    h.call(operator, "POST", path + "/amendments", renewal, etag='"2"', key=key, expect=(201,))
    notice = termination_request(h, customer, contract, requested_at=iso(h.now), effective_at=iso(h.now),
                                 reason_code="customer_request", refund_evaluation_required=True)
    # The two operations have independent key namespaces. Both original replies may be lost.
    h.call(operator, "POST", path + "/termination", notice, etag='"3"', key=key, expect=(200,))
    before = h.m02_state()
    assert "change_receipt" not in h.call(operator, "GET", path).body
    for operation, body, version in (("create_contract_amendment", renewal, 3), ("terminate_contract", notice, 4)):
        headers = {**query, "X-Contract-Change-Operation": operation}
        result = h.call(operator, "GET", path, headers=headers)
        assert result.body.get("change_receipt") == {
            "operation": operation, "key": key, "actor_id": str(PERSONAS_BY_KEY[operator].id),
            "contract_version": version, "request_sha256": canonical_hash({"contract_id": contract, **body}),
        }
        assert result.headers["Cache-Control"] == "no-store"
        assert result.etag == '"4"' and result.body["state"] == "terminated"
        response_schema("Contract").validate(result.body)
        h.call("member-a", "GET", path, headers=headers, expect=(403,))
        h.call("sales", "GET", path, headers=headers, expect=(403,))
        assert "change_receipt" not in h.call(operator, "GET", path, headers={
            **headers, "X-Contract-Change-Key": key + "-other",
        }).body
    other = next(row.id for row in before.contracts.values() if row.id != contract and row.customer_id == customer)
    assert "change_receipt" not in h.call(operator, "GET", f"/contracts/{other}", headers=query).body
    for invalid in ({"X-Contract-Change-Key": key}, {"X-Contract-Change-Operation": "terminate_contract"},
                    {**query, "X-Contract-Change-Operation": "decide_company_acceptance"},
                    {**query, "X-Contract-Change-Key": "bad"}):
        h.call(operator, "GET", path, headers=invalid, expect=(422,))
    after = h.m02_state()
    assert len(after.audit_events) > len(before.audit_events)
    after.audit_events = before.audit_events
    assert before == after


def cases(s, query="", persona="contract-operator", expect=(200,)):
    # SubscriptionSeeder checks every subscription reply as one case; this one is a page.
    reply = synthetic_seed.Seeder.call(s, persona, "GET", APPLICATIONS + query, expect=expect)
    if reply.status == 200:
        response_schema("SubscriptionWorkPage").validate(reply.body)
        assert set(reply.body["counts"]) == VIEWS
    return reply.body


def case(s, application):
    return next(row for row in cases(s)["items"] if row["application_id"] == application)


def decisions(s):
    return len(s.world.modules["M02"].repository.snapshot().acceptance_decisions)


def test_a_case_always_shows_who_acts_next_until_the_website_confirms(platform):
    s, _, _, active = platform
    initial = model_checkout(platform, ["model-a"])
    application, customer = initial["application_id"], active["customer_id"]
    path = f"{APPLICATIONS}/{application}"

    def now():
        row = case(s, application)
        progress = s.call("contract-operator", "GET", path).body
        assert row["waiting_on"] == progress["waiting_on"]
        assert [item["application_id"] for item in cases(s, "?view=" + row["view"])["items"]].count(application) == 1
        # The contract the customer already has is listed at every step.
        assert [row["contract_id"] for row in progress["other_contracts"]] == [active["contract_id"]]
        return row["view"], row["waiting_on"]

    assert now() == ("customer", "customer_signature")
    assert case(s, application)["relation"] == "upgrade"
    contract = check_and_accept(s, customer, initial)
    s.world.tick()
    assert now() == ("external", "payment")
    provider = s.service("M02", "legendflow_subscriptions")
    provider.mode = "unknown"
    pay(s, customer, contract, application, "1200.00")
    assert now() == ("technical", "website")
    member = s.call("member-a", "GET", path).body
    assert member["service_period"]["starts_at"] < member["service_period"]["ends_at"]
    provider.acknowledge(s.world.tenant_id, application, tuple(member["entitlement"]["active_ids"]), ("model-a",))
    s.world.tick()
    assert now() == ("settled", None)
    assert len(provider.submissions) == 1


def test_failed_replacement_signature_does_not_show_the_returned_signature_as_verified(harness):
    h = harness
    case = ReturnCase(h, reviewed=True)
    case.send(correction_items=["customer_signature"])
    session = h.start_signature("member-a", case.customer, case.id, h.model_package_id, h.model_package_sha256).body
    h.call("signature-adapter", "POST", "/webhooks/customer-signatures", {
        "event_id": str(uuid4()), "application_id": case.id, "package_version_id": h.model_package_id,
        "document_sha256": h.model_package_sha256, "provider_session_ref": session["provider_session_ref"],
        "result": "failed",
    }, headers=h.webhook_headers("m02-signature-provider", signature="valid"))
    for actor in ("contract-operator", "member-a"):
        failed = case.progress(actor)
        assert failed["customer_signature"] == {"state": "failed", "id": None, "at": None}
        assert failed["waiting_on"] == "customer_signature" and failed["company_acceptance"] == "changes_requested"
    assert case.accept(409).body["code"] == "customer_signature_superseded"
    assert (h.world.tenant_id, case.signature) in h.m02_state().signatures
    case.signature = h.sign_application("member-a", case.customer, case.id, h.model_package_id, h.model_package_sha256)
    assert case.progress()["customer_signature"]["id"] == case.signature
    assert case.accept().body["contract_id"]


def test_signature_lookup_reports_confirmed_unsigned_without_starting_another_session(harness):
    h = harness
    member = h.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    created, _, _ = h.start_model_subscription("member-a", member, ("model-a",))
    app = created["application_id"]
    sign = "member-a", member["customer_id"], app, h.model_package_id, h.model_package_sha256
    session = h.start_signature(*sign).body
    provider = h.service("M02", "service").signature_provider
    before = h.m02_state().sessions
    for answer, expected in ((None, "unknown"), ("signed", "unknown"), ("failed", "failed"), ("expired", "expired")):
        provider.results[session["provider_session_ref"]] = answer
        for actor in ("member-a", "company-acceptor", "contract-operator"):
            seen = h.call(actor, "GET", f"/applications/{app}/customer-signature").body
            assert (seen["application_id"], seen["session"]["id"], seen["state"]) == (app, session["id"], expected)
            assert seen["provider_state"] == answer
        assert h.m02_state().sessions == before
    assert h.start_signature(*sign).body["id"] != session["id"]
    assert h.m02_state().sessions[h.world.tenant_id, session["id"]].status == "expired"


def test_first_payment_tracks_only_one_matching_intent_until_confirmation(harness):
    h = harness
    customer, app, signature, gates = _monthly_review(h)
    contract = h.accept_app(app, h.model_package_id, signature, gates).body["contract_id"]
    path = f"{APPLICATIONS}/{app}"

    def pending(reference):
        for actor in ("contract-operator", "member-a"):
            progress = h.call(actor, "GET", path).body
            assert progress["payment"] == {"state": "pending", "id": reference}
            assert progress["waiting_on"] == "payment" and not progress["entitlement"]["active_ids"]
        assert not h.submissions_for(app)

    # A different service on the same application cannot supply the reference.
    h.prepare_payment(customer, app, contract, total="1200.00", line_changes={"service_code": STD_SERVICE_CODE})
    pending(None)
    intent = h.prepare_payment(customer, app, contract, total="1200.00")["payment_intent_id"]
    trace = f"/finance/payments/{intent}/trace"
    h.call("contract-operator", "GET", trace, expect=(403,))
    assert h.call("finance-operator", "GET", trace).body["payment_state"] == "pending"
    pending(intent)
    h.world.tick()
    pending(intent)

    # Two plausible payments must not be resolved by insertion order.
    h.prepare_payment(customer, app, contract, total="1200.00")
    pending(None)
    before = set(h.m14_state().payments)
    h.confirm_payment(intent, "1200.00")
    h.world.tick()
    active = h.call("member-a", "GET", path).body
    assert active["payment"] == {"state": "confirmed", "id": intent}
    assert active["waiting_on"] is None and active["entitlement"]["state"] == "active"
    assert h.call("finance-operator", "GET", trace).body["payment_state"] == "paid"
    assert set(h.m14_state().payments) == before and len(h.submissions_for(app)) == 1


def test_first_payment_requires_the_invoiced_service_and_period_to_match(harness):
    h = harness
    customer, app, signature, gates = _monthly_review(h)
    contract = h.accept_app(app, h.model_package_id, signature, gates).body["contract_id"]
    path = f"{APPLICATIONS}/{app}"
    period, = h.call("contract-operator", "GET", f"/contracts/{contract}").body["services"]
    # The payer, amount and service ID match. The line itself is for different terms.
    end = date.fromisoformat(period["service_period_end"][:10])
    for mismatch in ({"service_period_end": (end + timedelta(days=1)).isoformat()},
                     {"service_code": STD_SERVICE_CODE}):
        intent = h.prepare_payment(customer, app, contract, total="1200.00", line_changes=mismatch)["payment_intent_id"]
        h.confirm_payment(intent, "1200.00")
        progress = h.call("contract-operator", "GET", path).body
        assert progress["payment"] == {"state": "received", "id": intent}
        assert progress["contract_state"] == "accepted" and progress["waiting_on"] == "payment"
        assert not progress["entitlement"]["active_ids"] and h.submissions_for(app) == []
        assert h.call("finance-operator", "GET", f"/finance/payments/{intent}/trace").body["payment_state"] == "paid"

    paid = h.pay_contract(customer, app, contract, total="1200.00")
    h.world.tick()
    activated = h.call("member-a", "GET", path).body
    assert activated["payment"] == {"state": "confirmed", "id": paid["payment_id"]}
    assert activated["contract_id"] == contract and activated["service_period"]["ends_at"] == period["service_period_end"]
    assert activated["entitlement"]["state"] == "active" and activated["waiting_on"] is None
    assert len(h.submissions_for(app)) == 1


@pytest.mark.parametrize("already_completed", [False, True])
def test_first_activation_lookup_outage_is_scheduled_without_a_premature_send(harness, monkeypatch, already_completed):
    h = harness
    provider = h.service("M02", "legendflow_subscriptions")
    lookup = provider.lookup

    def unavailable(*_):
        raise ConnectionError("synthetic lookup unavailable")

    monkeypatch.setattr(provider, "lookup", unavailable)
    member = h.onboard_active_standard("member-a", "合成會員甲", "+886900000401")
    app = member["application_id"]
    path = f"{APPLICATIONS}/{app}"
    staff = h.call("contract-operator", "GET", path).body
    first = staff["legendflow"]
    assert staff["waiting_on"] == "website" and staff["entitlement"]["state"] == "active"
    assert first["state"] == "pending" and first["event_ref"] and first["next_check_at"]
    assert first["submitted_at"] is first["last_checked_at"] is first["escalation_required_at"] is None
    assert h.call("member-a", "GET", path).body["legendflow"] == {"state": "pending", "receipt": None}
    refused = h.call("contract-operator", "POST", path + "/activation-sync/retry",
                     {"reason_code": "provider_confirmed_not_executed"}, expect=(409,))
    assert refused.body["code"] == "activation_not_submitted"
    planned = datetime.fromisoformat(first["next_check_at"])
    _advance_clock(monkeypatch, h, planned - timedelta(microseconds=1))
    h.world.tick()
    assert h.call("contract-operator", "GET", path).body["legendflow"] == first
    _advance_clock(monkeypatch, h, planned)
    h.world.tick()
    due = h.call("contract-operator", "GET", path).body["legendflow"]
    assert due == {**first, "escalation_required_at": first["next_check_at"], "next_check_at": wire_time(planned + RECHECK_INTERVAL)}
    assert not h.submissions_for(app)

    if already_completed:
        provider.acknowledge(h.world.tenant_id, app, tuple(staff["entitlement"]["active_ids"]), ("synthetic-shared-model",))
    monkeypatch.setattr(provider, "lookup", lookup)
    h.world.tick()
    h.world.tick()
    recovered = h.call("contract-operator", "GET", path).body
    result = recovered["legendflow"]
    assert result["state"] == "acknowledged" and recovered["waiting_on"] is None
    assert result["event_ref"] == first["event_ref"] and result["next_check_at"] is None
    assert result["escalation_required_at"] == first["next_check_at"]
    assert bool(result["backfilled_at"]) == already_completed
    assert bool(result["submitted_at"]) != already_completed
    assert len(h.submissions_for(app)) == (0 if already_completed else 1)


def test_activation_retry_is_bound_to_the_event_the_operator_saw(harness, monkeypatch):
    h = harness
    customer, app, contract, renewal = _monthly_renewal(h, mode="unknown")
    path = f"{APPLICATIONS}/{app}"
    first = h.call("contract-operator", "GET", path).body["legendflow"]
    h.call("contract-operator", "POST", f"/contracts/{contract}/amendments", renewal, etag='"2"')
    period = next(row for row in h.m02_state().contract_services.values()
                  if row.contract_id == contract and row.predecessor_service_id)
    h.pay_contract(customer, app, contract, total="1200.00", service_ids=(period.id,))
    _advance_clock(monkeypatch, h, period.starts_at + timedelta(seconds=1))
    h.world.tick()
    current = h.call("contract-operator", "GET", path).body
    event = current["legendflow"]["event_ref"]
    assert first["state"] == current["legendflow"]["state"] == "unknown" and first["event_ref"] != event
    provider = h.service("M02", "legendflow_subscriptions")
    scope = h.world.tenant_id, app, tuple(current["entitlement"]["active_ids"])
    provider.not_executed[scope] = "not-executed-new"
    provider.mode = "acknowledged"
    retry = path + "/activation-sync/retry"
    stale = {"reason_code": "provider_confirmed_not_executed", "event_ref": first["event_ref"]}
    latest = {**stale, "event_ref": event}
    key = f"period-retry-{uuid4()}"
    for invalid in (None, "", "x" * 129):
        h.call("contract-operator", "POST", retry, {**latest, "event_ref": invalid}, key=key, expect=(422,))
    refused = h.call("contract-operator", "POST", retry, stale, key=key, expect=(409,))
    assert refused.body["code"] == "activation_event_changed"
    assert provider.not_executed[scope] == "not-executed-new" and scope not in provider.receipts
    assert not any(row.action == "m02.retry_subscription_activation" for row in h.m02_state().audit_events)
    h.call("member-a", "POST", retry, latest, expect=(403,))
    result = h.call("contract-operator", "POST", retry, latest, key=key, expect=(202,))
    assert result.body["legendflow"]["event_ref"] == event
    assert result.body["legendflow"]["receipt"]["entitlement_ids"] == list(scope[2])
    assert h.call("contract-operator", "POST", retry, latest, key=key).headers["Idempotency-Replayed"] == "true"
    for changed in (stale, {**latest, "reason_code": "changed_reason"}, {"reason_code": latest["reason_code"]}):
        conflict = h.call("contract-operator", "POST", retry, changed, key=key, expect=(409,))
        assert conflict.body["code"] == "idempotency_conflict"
    assert len(h.submissions_for(app)) == 2
    assert [row.result for row in h.m02_state().audit_events if row.action == "m02.retry_subscription_activation"] == ["resent"]


def test_activation_retry_needs_a_valid_unused_non_execution_reference(harness, monkeypatch):
    h = harness
    app, _, right = _unknown_activation(h)
    path = f"{APPLICATIONS}/{app}"
    event = h.call("contract-operator", "GET", path).body["legendflow"]["event_ref"]
    retry = path + "/activation-sync/retry"
    body = {"reason_code": "provider_confirmed_not_executed", "event_ref": event}
    provider = h.service("M02", "legendflow_subscriptions")
    scope = h.world.tenant_id, app, (right,)
    sent, submit = [], provider.submit
    monkeypatch.setattr(provider, "submit", lambda *args: (sent.append(args), submit(*args))[1])
    key = f"retry-proof-{uuid4()}"
    for ref in ("x" * 257, 42, ["bad"], "  ", "bad\x00ref", " bad ", "\tbad"):
        provider.not_executed[scope] = ref
        refused = h.call("contract-operator", "POST", retry, body, key=key, expect=(409,))
        assert refused.body["code"] == "activation_result_unknown"
        assert not sent and provider.not_executed[scope] == ref
        assert h.call("contract-operator", "GET", path).body["legendflow"]["retried_at"] is None
    provider.not_executed[scope] = "x" * 256
    result = h.call("contract-operator", "POST", retry, body, key=key, expect=(202,))
    assert result.body["legendflow"]["state"] == "unknown"
    for ref in ("x" * 256, "x" * 255 + " "):
        provider.not_executed[scope] = ref
        h.call("contract-operator", "POST", retry, body, expect=(409,))
    assert sent == [(*scope, ("model-a",))]
    assert [row.result for row in h.m02_state().audit_events if row.action == "m02.retry_subscription_activation"] == ["resent"]


@pytest.mark.parametrize("backfill", [False, True], ids=["resend", "backfill"])
def test_activation_retry_preserves_original_event_when_audit_commit_fails(harness, monkeypatch, backfill):
    h = harness
    app, _, right = _unknown_activation(h)
    tenant = h.world.tenant_id
    service = h.service("M02", "subscriptions")
    provider = h.service("M02", "legendflow_subscriptions")
    scope = tenant, app, (right,)
    actor = ActorContext(tenant, h.actor_id("contract-operator"), frozenset({"contract_operator"}))
    request = dict(key=f"audit-retry-{uuid4()}", correlation=str(uuid4()), reason="provider_confirmed_not_executed")
    original = dict(service.activations[scope])
    inputs = h.service("M03", "matching_inputs")
    handoff = service.records[tenant, app].handoff_id
    if backfill:
        provider.acknowledge(*scope, ("model-a",))
    else:
        provider.not_executed[scope] = "synthetic:not-executed"
        provider.mode = "acknowledged"

    # Run the real audit write on a working copy, then fail just before the repository commits.
    repository = h.world.modules["M02"].repository
    atomic = repository.atomic

    def fail_commit(write):
        def rollback(state):
            write(state)
            assert state.audit_events[-1].action == "m02.retry_subscription_activation"
            raise OSError("synthetic commit failure")
        return atomic(rollback)

    with monkeypatch.context() as fault:
        fault.setattr(repository, "atomic", fail_commit)
        with pytest.raises(OSError, match="synthetic commit failure"):
            service.retry_activation(actor, app, **request)
    assert not any(row.action == "m02.retry_subscription_activation" for row in h.m02_state().audit_events)
    assert service.activations[scope] == original == service.sync[tenant, app]
    assert not inputs.subscribed_portfolios(tenant, handoff)
    if not backfill:
        assert provider.not_executed[scope] == "synthetic:not-executed"
    assert not service.retry_activation(actor, app, **request)
    assert service.retry_activation(actor, app, **request)
    assert service.activations[scope]["state"] == "acknowledged"
    assert inputs.subscribed_portfolios(tenant, handoff) == {"model-a"}
    assert [row.result for row in h.m02_state().audit_events if row.action == "m02.retry_subscription_activation"] == [
        "receipt_backfilled" if backfill else "resent"]


@pytest.mark.parametrize("manual", [False, True], ids=["worker", "operator"])
def test_invalid_activation_receipt_stays_unknown_until_the_original_is_verified(harness, manual):
    h = harness
    app, contract, right = _unknown_activation(h)
    path = f"{APPLICATIONS}/{app}"
    before = h.call("contract-operator", "GET", path).body
    provider = h.service("M02", "legendflow_subscriptions")
    scope = h.world.tenant_id, app, (right,)
    provider.acknowledge(*scope, ("model-a",))
    valid = provider.receipts[scope]
    retry = path + "/activation-sync/retry"
    reason = {"reason_code": "provider_confirmed_not_executed"}
    key = f"verify-receipt-{uuid4()}"
    for bad in (
        {**valid, "received_at": "2026-02-30T10:00:00Z"},
        {**valid, "received_at": "2026-12-20T10:00:00"},
        {**valid, "receipt_ref": " "}, {**valid, "receipt_ref": "x" * 161},
        {**valid, "adapter": "other"}, {**valid, "internal_note": "synthetic"},
        ["not a receipt"],
    ):
        provider.receipts[scope] = bad
        if manual:
            response = h.call("contract-operator", "POST", retry, reason, key=key, expect=(409, 202))
            assert (response.status, response.body.get("code")) == (409, "activation_result_unknown")
        else:
            h.service("M02", "subscriptions").sync_active()
        current = h.call("member-a", "GET", path).body
        assert current["legendflow"] == {"state": "unknown", "receipt": None}
        assert current["waiting_on"] == "website" and current["contract_id"] == contract
        assert current["entitlement"]["active_ids"] == [right]
        assert not h.service("M03", "matching_inputs").subscribed_portfolios(scope[0], before["handoff_id"])
        assert not any(row.action == "m02.retry_subscription_activation" for row in h.m02_state().audit_events)

    provider.receipts[scope] = valid
    if manual:
        h.call("contract-operator", "POST", retry, reason, key=key, expect=(202,))
    h.world.tick()
    recovered = h.call("contract-operator", "GET", path).body["legendflow"]
    assert recovered["state"] == "acknowledged" and recovered["receipt"] == valid
    assert recovered["backfilled_at"] and recovered["event_ref"] == before["legendflow"]["event_ref"]
    assert h.submissions_for(app) == [scope]


@pytest.mark.parametrize("manual", [False, True], ids=["worker-backfill", "operator-resend"])
def test_activation_lookup_rechecks_contract_version_even_when_right_ids_stay_active(harness, monkeypatch, manual):
    h = harness
    app, contract, right = _unknown_activation(h)
    path = f"{APPLICATIONS}/{app}"
    scope = h.world.tenant_id, app, (right,)
    provider = h.service("M02", "legendflow_subscriptions")
    if manual:
        provider.not_executed[scope] = "synthetic:original-not-executed"
        provider.mode = "acknowledged"
    else:
        provider.acknowledge(*scope, ("model-a",))
    before = h.call("contract-operator", "GET", path).body
    original = h.call("contract-operator", "GET", f"/contracts/{contract}")
    notice = termination_request(
        h, original.body["customer_id"], contract, requested_at=wire_time(h.now),
        effective_at=wire_time(h.now + timedelta(days=2)), reason_code="customer_request",
        refund_evaluation_required=True,
    )
    changes, sends = [], []
    lookup, submit = provider.lookup, provider.submit

    def concurrent_change(*args):
        receipt = lookup(*args)
        if args == scope and not changes:
            # Use the command directly so a second TestClient thread need not acquire the relay lock.
            operator = ActorContext(scope[0], h.actor_id("contract-operator"), frozenset({"contract_operator"}))
            changes.append(h.service("M02", "service").terminate_contract(
                operator, contract, notice, expected_version=original.body["version"], idempotency_key=str(uuid4()),
            ).data)
        return receipt

    monkeypatch.setattr(provider, "lookup", concurrent_change)
    monkeypatch.setattr(provider, "submit", lambda *args: (sends.append(args), submit(*args))[1])
    retry = path + "/activation-sync/retry"
    reason = {"reason_code": "provider_confirmed_not_executed"}
    key = f"recheck-version-{uuid4()}"
    if manual:
        response = h.call("contract-operator", "POST", retry, reason, key=key, expect=(202, 409))
    else:
        h.service("M02", "subscriptions").sync_active()
    assert len(changes) == 1 and changes[0]["version"] == original.body["version"] + 1
    changed = h.call("contract-operator", "GET", path).body
    assert changed["entitlement"] == before["entitlement"] == {"state": "active", "active_ids": [right]}
    assert changed["termination_effective_at"] == notice["effective_at"]
    assert sends == []
    expected = before["legendflow"].copy()
    if manual:
        # The HTTP middleware ticks the worker after the refusal. Only a fresh lookup may advance.
        assert changed["legendflow"]["last_checked_at"] >= expected["last_checked_at"]
        expected["last_checked_at"] = changed["legendflow"]["last_checked_at"]
    assert changed["legendflow"] == expected
    assert not any(row.action == "m02.retry_subscription_activation" for row in h.m02_state().audit_events)
    if manual:
        assert (response.status, response.body["code"]) == (409, "activation_not_recoverable")
        h.call("contract-operator", "POST", retry, reason, key=key, expect=(202,))
    h.world.tick()
    verified = h.call("contract-operator", "GET", path).body["legendflow"]
    assert verified["state"] == "acknowledged" and verified["event_ref"] == before["legendflow"]["event_ref"]
    assert sends == ([(*scope, ("model-a",))] if manual else [])


@pytest.mark.parametrize("manual", [False, True], ids=["worker", "operator"])
def test_activation_expiring_during_receipt_lookup_cannot_confirm_the_old_period(harness, monkeypatch, manual):
    h = harness
    app, contract, right = _unknown_activation(h)
    path = f"{APPLICATIONS}/{app}"
    tenant = h.world.tenant_id
    handoff = h.call("contract-operator", "GET", path).body["handoff_id"]
    expiry = h.m02_state().entitlements[tenant, right].valid_until
    provider = h.service("M02", "legendflow_subscriptions")
    provider.acknowledge(tenant, app, (right,), ("model-a",))
    lookup = provider.lookup
    checked = []

    def slow_lookup(*scope):
        receipt = lookup(*scope)
        if scope == (tenant, app, (right,)):
            checked.append(scope)
            _advance_clock(monkeypatch, h, expiry)
        return receipt

    monkeypatch.setattr(provider, "lookup", slow_lookup)
    if manual:
        response = h.call("contract-operator", "POST", path + "/activation-sync/retry",
                          {"reason_code": "provider_confirmed_not_executed"}, expect=(202, 409))
        assert (response.status, response.body.get("code")) == (409, "activation_not_recoverable")
    else:
        h.world.tick()
    assert checked == [(tenant, app, (right,))]
    assert not h.service("M03", "matching_inputs").subscribed_portfolios(tenant, handoff)
    assert h.service("M02", "subscriptions").sync[tenant, app]["state"] == "unknown"
    ended = h.call("member-a", "GET", path).body
    assert ended["contract_id"] == contract and ended["entitlement"] == {"state": "expired", "active_ids": []}
    assert ended["legendflow"] == {"state": "stopped", "receipt": None}
    assert len(h.submissions_for(app)) == 1
    assert not any(row.action == "m02.retry_subscription_activation" for row in h.m02_state().audit_events)


def test_reassessment_due_blocks_the_same_service_in_the_matrix_and_the_decision_sheet(harness):
    h = harness
    review = ReturnCase(h, reviewed=True)
    assert review.progress()["checks"]["suitability"] == "passed"
    customer = h.call("cms-operator", "GET", f"/customers/{review.customer}")
    h.call("kyc-reviewer", "POST", f"/customers/{review.customer}/due-diligence-refreshes", {
        "trigger": "scheduled", "reason_code": "periodic_refresh", "form_version": "m03-kyc-form-v1",
        "due_at": wire_time(h.now + timedelta(days=30)),
    }, etag=customer.etag, expect=(201,))
    h.world.tick()
    assert review.sheet().body["suitability_status"] == "pending"
    assert review.accept(expect=422).body["code"] == "gate_not_satisfied"
    for persona in ("contract-operator", "member-a"):
        current = review.progress(persona)
        assert current["checks"]["suitability"] == "pending" and current["waiting_on"] == "suitability"
        assert current["contract_id"] is None
    approved = h.reassess(review.customer, review.id, review.gates["kyc_submission_id"])
    review.gates["suitability_assessment_id"] = approved.body["id"]
    assert review.progress()["checks"]["suitability"] == "passed"
    assert review.sheet().body["suitability_status"] == "suitable"
    assert review.accept().body["contract_id"]


def test_the_acceptor_reads_the_exact_case_and_returns_or_declines_it_traceably(platform):
    s, _, _, active = platform
    initial = model_checkout(platform, ["model-a"])
    application, customer = initial["application_id"], active["customer_id"]
    signature = sign(s, customer, initial)
    path = f"/applications/{application}/company-acceptance"
    entitlements = s.call("contract-operator", "GET", f"/customers/{customer}/entitlements").body["items"]

    # The acceptor has no M01 role, so the decision sheet has to carry everything the command names.
    s.call("company-acceptor", "GET", f"/applications/{application}", expect=(404,))
    sheet = s.call("company-acceptor", "GET", path)
    response_schema("CompanyAcceptanceReview").validate(sheet.body)
    assert sheet.etag == f'"{sheet.body["version"]}"'
    assert (sheet.body["customer_signature_id"], sheet.body["package_version_id"]) == (signature, initial["package_version_id"])
    assert sheet.body["kyc_status"] == sheet.body["business_clearance"] == "pending" and sheet.body["decisions"] == []
    for persona in ("sales", "cms-operator", "member-a"):
        s.call(persona, "GET", path, expect=(403,))
    s.call("company-acceptor", "GET", f"/applications/{uuid4()}/company-acceptance", expect=(404,))

    def decide(expect=200, persona="company-acceptor", **values):
        current = s.call("company-acceptor", "GET", path)
        body = {"package_version_id": initial["package_version_id"], "customer_signature_id": signature, "reason_code": "INTERNAL-REASON", **values}
        response_schema("CompanyAcceptanceRequest").validate(body) if expect == 200 else None
        reply = s.call(persona, "POST", path, body, etag=current.etag, expect=(expect,))
        s.world.tick()
        return reply.body

    before = decisions(s)
    gates = {"kyc_submission_id": str(uuid4()), "suitability_assessment_id": str(uuid4()), "business_clearance_id": str(uuid4()),
             "intended_effective_at": iso(s.now + timedelta(days=30)), "payment_condition_version": "payment-terms-2026.11"}
    decide(422, decision="request_changes")
    decide(422, decision="request_changes", correction_items=["aml_hit"])
    decide(422, decision="request_changes", correction_items=["suitability", "suitability"])
    decide(422, decision="reject", correction_items=["suitability"])
    decide(422, decision="reject", service_capacity="confirmed")
    assert decide(422, decision="accept", service_capacity="later_start", **gates)["code"] == "customer_consent_required"
    assert decide(422, decision="accept", service_capacity="later_start", start_consent_evidence_id=str(uuid4()), **gates)["code"] == "evidence_not_found"
    decide(403, persona="contract-operator", decision="reject")
    assert decisions(s) == before

    for items, view in ((["service_capacity"], "company"), (["suitability"], "review"), (["contract_terms", "service_capacity"], "customer")):
        assert decide(decision="request_changes", correction_items=items)["correction_items"] == items
        assert (case(s, application)["view"], case(s, application)["waiting_on"]) == (view, "correction")
    sheet = s.call("company-acceptor", "GET", path).body
    response_schema("CompanyAcceptanceReview").validate(sheet)
    assert [row["decision"] for row in sheet["decisions"]] == ["request_changes"] * 3
    seen = s.call("member-a", "GET", f"{APPLICATIONS}/{application}").body
    assert seen["company_decision"]["correction_items"] == ["contract_terms", "service_capacity"]
    assert seen["company_decision"]["reason_code"] is None and "INTERNAL-REASON" not in str(seen)

    decide(decision="reject")
    closed = s.call("contract-operator", "GET", f"{APPLICATIONS}/{application}").body
    assert (closed["company_acceptance"], closed["waiting_on"], case(s, application)["view"]) == ("rejected", None, "settled")
    assert closed["company_decision"]["reason_code"] == "INTERNAL-REASON"
    assert [row["contract_id"] for row in closed["other_contracts"]] == [active["contract_id"]]
    assert s.call("contract-operator", "GET", f"/customers/{customer}/entitlements").body["items"] == entitlements


def test_the_list_is_staff_only_and_pages_in_order(platform):
    s, _, _, active = platform
    created = []
    for _ in range(3):
        row = s.call("member-a", "POST", APPLICATIONS, {"plan_id": "standard_member", "preceding_contract_id": active["contract_id"]}).body
        created.append(row["application_id"])
        s.call("member-a", "POST", f"/applications/{row['application_id']}/withdrawal", {"reason_code": "member_declined"},
               etag=f'"{row["application_version"]}"')
    seen, cursor = [], None
    while True:
        page = cases(s, "?view=settled&limit=2" + (f"&cursor={cursor}" if cursor else ""), persona="company-acceptor")
        seen += [row["application_id"] for row in page["items"]]
        assert page["counts"]["settled"] == 3
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == created
    assert cases(s, "?view=company")["items"] == []
    assert cases(s, f"?cursor={uuid4()}", expect=(422,))["code"] == "invalid_cursor"
    cases(s, "?view=everything", expect=(422,))
    for persona in ("member-a", "sales", "finance-operator"):
        cases(s, persona=persona, expect=(403,))
    assert s.client.get("/api/v1" + APPLICATIONS, headers=auth("contract-operator", "qa-other-tenant ")).status_code == 404
