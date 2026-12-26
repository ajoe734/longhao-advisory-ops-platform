"""UC-21-C gap G4 from the platform's HTTP routes, for all three recovery kinds.

A held version is stale once the original transaction has a newer result. All data and
providers are synthetic. ux5-remaining-gap-fix.md records the choice of gap and the result
before the fix.
"""
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_seed import Seeder, iso, publish_research, run
from longhao_platform.types import utc_now
from modules.finance_control.domain import ActorContext as FinanceActor
from modules.legendflow_delivery.ports import SendOutcome
from modules.recovery.service import RECOVERY_AGGREGATE, RECOVERY_COMMAND
from qa.test_ux_v4_recovery import DeferredSignature, _dispatch_timeout, act, get, platform

KINDS = ("signature", "delivery", "refund")
OUTSIDER = "sales"
HANDOFF = {"action": "handoff", "reason": "domain_follow_up"}
QUERY = {"action": "query_original"}
CHANGED, SUPERSEDED = "RECOVERY_SOURCE_CHANGED", "STALE_AGGREGATE_VERSION"


class Case:
    """One original whose result is open. Commands are POSTs and results are read back with GET."""

    def __init__(self, kind, client, world, uid, who, lookups, effects, fail):
        self.kind, self.client, self.world, self.uid, self.who = kind, client, world, uid, who
        self.store = client.app.state.runtime.store
        self.lookups, self.effects, self.fail = lookups, effects, fail
        self.submitted = effects()

    def read(self, who=None):
        response = get(self.client, self.kind, self.uid, who or self.who)
        assert response.status_code == 200, response.text
        assert response.headers["etag"] == f'"{response.json()["version"]}"'
        return response

    def written(self):
        return (self.store.aggregate(TENANT, RECOVERY_AGGREGATE, UUID(self.uid)), self.store.outbox(),
                dict(self.store._receipts), list(self.lookups), self.effects())

    def send(self, seen, who=None, *, key=None, **command):
        return act(self.client, self.kind, seen, who or self.who, key=key, **(command or QUERY))

    def act(self, seen, who=None, **options):
        """One accepted command writes one version, one audit record and one event."""
        audits, events, lookups = self.store.audits(), self.store.outbox(), len(self.lookups)
        response = self.send(seen, who, **options)
        assert response.status_code == 200, response.text
        action = options.get("action", "query_original")
        assert response.headers["idempotency-replayed"] == "false"
        assert response.json()["version"] == seen.json()["version"] + 1
        assert response.json()["timeline"][:-1] == seen.json()["timeline"]
        assert response.json()["timeline"][-1]["action"] == action
        *before, audit = self.store.audits()
        assert before == list(audits)
        assert (audit.outcome, audit.action, audit.actor_id) == (
            "success", RECOVERY_COMMAND, PERSONAS_BY_KEY[who or self.who].id)
        *before, event = self.store.outbox()
        assert before == list(events)
        assert (event.event_type, event.payload["action"]) == ("operations.recovery_recorded", action)
        assert event.aggregate_version == len(response.json()["timeline"])
        assert len(self.lookups) == lookups + (action == "query_original")
        assert self.effects() == self.submitted
        return response

    def refuse(self, seen, status, code, who=None, **options):
        """A refused command writes and looks up nothing, except one denial for an authority decision."""
        before, audits, current = self.written(), self.store.audits(), self.read().json()
        response = self.send(seen, who, **options)
        assert (response.status_code, response.json().get("code")) == (status, code), response.text
        assert "timeline" not in response.json()
        assert self.written() == before
        added = self.store.audits()[len(audits):]
        assert [(row.outcome, row.actor_id) for row in added] == (
            [("denied", PERSONAS_BY_KEY[who or self.who].id)] if status == 403 else [])
        after = self.read().json()
        assert (after["version"], after["timeline"]) == (current["version"], current["timeline"])


def signature(client, world, monkeypatch):
    seed = DeferredSignature(client, world)
    publish_research(seed)
    callback, headers = seed.callback
    provider = world.service("M07", "signature_provider")
    lookups = []
    monkeypatch.setattr(provider, "lookup", lambda ref: lookups.append(ref) or "pending")

    def fail():
        Seeder(client, world).call(
            "signature-adapter", "POST", "/webhooks/analyst-signatures", {**callback, "verification_result": "failed"},
            headers={**headers, "Idempotency-Key": f"failed-signature:{uuid4()}"}, expect=(202,))

    def effects():
        return len(provider._sessions), len(world.modules["M07"].repository.snapshot().signatures)

    return Case("signature", client, world, callback["signature_request_id"], "compliance-reviewer",
                lookups, effects, fail)


def delivery(client, world, monkeypatch):
    message, adapter, sends, _ = _dispatch_timeout(world, monkeypatch)
    lookups = []
    lookup = adapter.lookup
    monkeypatch.setattr(adapter, "lookup", lambda channel, key: lookups.append(key) or lookup(channel, key))
    seed = Seeder(client, world)

    def hold_retry(state):
        # The automatic retry is due two seconds after the timeout, and a rejection permits it to send again.
        job, = (row for row in state.jobs.values() if row.message_id == message.id)
        job.next_attempt_at = utc_now() + timedelta(hours=1)

    world.modules["M09"].repository.atomic(hold_retry)

    def fail():
        # Another operator settles the same delivery on its own page.
        with monkeypatch.context() as patch:
            patch.setattr(adapter, "lookup", lambda channel, key: SendOutcome("rejected", error_code="rejected"))
            row = world.modules["M09"].repository.snapshot().deliveries[str(TENANT), message.id]
            seed.call("delivery-operator", "POST", f"/deliveries/{message.id}/reconciliation",
                      {"reason_code": "provider_confirmation"}, etag=f'"{row.version}"')

    return Case("delivery", client, world, message.id, "delivery-operator", lookups, lambda: tuple(sends), fail)


def refund(client, world, monkeypatch):
    uid = run(client, world)["finance"]["refund_id"]
    seed, path, key = Seeder(client, world), f"/finance/refunds/{uid}", f"synthetic-refund:{uid}"
    provider = world.service("M14", "refund_provider")
    provider.register(key, "timeout")
    row = seed.call("finance-operator", "GET", path)
    approved = seed.call("finance-checker", "POST", path + "/approval",
                         {"decision": "approve", "reason_code": "synthetic_approval"}, etag=row.etag)

    def execute(last_status, etag):
        result = seed.call("refund-service", "POST", path + "/execution", {
            "approval_record_id": uid, "original_payment_id": row.body["original_payment_id"],
            "provider_idempotency_key": key, "last_provider_status": last_status,
        }, etag=etag)
        assert result.body["state"] == "reconciliation_required"

    def result(status):
        return {
            "event_id": str(uuid4()), "refund_id": uid, "provider_refund_ref": "synthetic-original",
            "status": status, "amount": approved.body["approved_amount"], "provider_occurred_at": iso(utc_now()),
            "evidence_asset_id": seed.asset("synthetic refund callback").asset_id,
        }

    def callback(status):
        seed.call("payment-adapter", "POST", "/webhooks/refunds", result(status))

    def fail_in_flight():
        # The test client cannot send a second request while the first is still being handled.
        adapter = PERSONAS_BY_KEY["payment-adapter"].principal()
        world.service("M14", "service").receive_refund_webhook(
            FinanceActor(str(TENANT), str(adapter.actor_id), adapter.roles, principal_type="service"),
            result("failed"), idempotency_key=f"in-flight:{uuid4()}")

    def effects():
        journals = world.modules["M14"].repository.snapshot().journals.values()
        return tuple(provider.submit_calls), sum(item.source_id == uid for item in journals)

    execute("not_submitted", approved.etag)
    lookups, query = [], provider.query
    monkeypatch.setattr(provider, "query", lambda ref: lookups.append(ref) or query(ref))
    case = Case("refund", client, world, uid, "finance-operator", lookups, effects, lambda: callback("failed"))
    case.confirm = lambda: callback("confirmed")
    case.fail_in_flight = fail_in_flight
    case.execute = lambda: execute("confirmed_absent", seed.call("finance-operator", "GET", path).etag)
    return case


@pytest.fixture
def case(request, platform, monkeypatch):
    client, world = platform
    return {"signature": signature, "delivery": delivery, "refund": refund}[request.param](client, world, monkeypatch)


every_kind = pytest.mark.parametrize("case", KINDS, indirect=True)
only_refund = pytest.mark.parametrize("case", ["refund"], indirect=True)


@every_kind
def test_a_new_result_of_the_original_makes_the_held_version_stale(case):
    held = case.act(case.read())
    assert held.json()["state"] in {"waiting", "unknown"}
    case.fail()
    for command in (HANDOFF, QUERY):
        case.refuse(held, 412, CHANGED, **command)

    # The failed result and the investigation before it are both still there to compare.
    reread = case.read()
    assert reread.json()["state"] == reread.json()["domain_state"] == "failed"
    assert reread.json()["version"] > held.json()["version"]
    assert reread.json()["timeline"] == held.json()["timeline"]
    assert reread.json()["last_lookup"] == held.json()["last_lookup"]

    handed = case.act(reread, **HANDOFF)
    assert case.read().json()["timeline"] == handed.json()["timeline"]
    assert handed.json()["state"] == "failed" and handed.json()["responsible_role"]
    checked = case.act(handed)
    assert [step["action"] for step in checked.json()["timeline"]] == ["query_original", "handoff", "query_original"]


@every_kind
def test_a_first_command_also_needs_the_current_original(case):
    held = case.read()
    assert held.json()["timeline"] == []
    case.fail()
    case.refuse(held, 412, CHANGED)
    reread = case.read()
    assert reread.json()["version"] > held.json()["version"] and reread.json()["state"] == "failed"
    case.act(reread)


@every_kind
def test_a_retry_returns_its_first_result_after_the_original_changed(case):
    original, key = case.read(), f"lookup:{uuid4()}"
    first = case.act(original, key=key)
    case.fail()
    before, audits = case.written(), case.store.audits()
    retry = case.send(original, key=key)
    assert retry.status_code == 200 and retry.json() == first.json()
    assert retry.headers["idempotency-replayed"] == "true"
    assert case.written() == before and case.store.audits() == audits

    case.refuse(original, 412, SUPERSEDED)
    case.refuse(original, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT", key=key, **HANDOFF)
    case.refuse(case.read(), 409, "IDEMPOTENCY_PAYLOAD_CONFLICT", key=key)
    for command in (dict(QUERY, key=key), HANDOFF):
        case.refuse(original, 403, "RECOVERY_ACCESS_DENIED", who=OUTSIDER, **command)
        case.refuse(case.read(), 403, "RECOVERY_ACCESS_DENIED", who=OUTSIDER, **command)

    # The original's change and the retries never cost the case a second command.
    later = case.act(case.read(), **HANDOFF)
    assert case.send(original, key=key).json() == first.json()
    assert case.read().json()["timeline"] == later.json()["timeline"]


@only_refund
def test_a_result_that_arrives_during_the_lookup_is_shown_and_then_current(case, monkeypatch):
    provider = case.world.service("M14", "refund_provider")
    held, query = case.read(), provider.query
    with monkeypatch.context() as patch:
        patch.setattr(provider, "query", lambda key: (case.fail_in_flight(), query(key))[1])
        seen = case.act(held)
    assert seen.json()["state"] == "failed" and seen.json()["last_lookup"]["state"] == "unknown"
    assert case.read().json()["version"] == seen.json()["version"]
    case.act(seen, **HANDOFF)


@only_refund
def test_only_one_of_two_readers_of_the_changed_original_can_act(case):
    case.act(case.read())
    case.fail()
    mine, theirs = case.read(), case.read("finance-checker")
    assert mine.headers["etag"] == theirs.headers["etag"]
    decision = case.act(theirs, "finance-checker", **HANDOFF)
    for command in (HANDOFF, QUERY):
        case.refuse(mine, 412, SUPERSEDED, **command)
    assert case.read().json()["timeline"] == decision.json()["timeline"]


@only_refund
def test_an_unresolved_retry_keeps_the_version_and_a_confirmed_refund_ends_it(case):
    held = case.act(case.read())
    # The same provider key is only looked up again, and its result is still open.
    case.execute()
    assert case.effects() == case.submitted
    assert case.read().json()["version"] == held.json()["version"]
    handed = case.act(held, **HANDOFF)

    case.confirm()
    assert case.effects() == (case.submitted[0], 1)
    for command in (HANDOFF, QUERY):
        case.refuse(handed, 409, "RECOVERY_ACTION_UNAVAILABLE", **command)
    done = case.read().json()
    assert (done["state"], done["allowed_actions"]) == ("succeeded", [])
    assert done["timeline"] == handed.json()["timeline"]


@only_refund
def test_a_failure_that_an_unresolved_attempt_reopens_is_still_a_change(case, monkeypatch):
    provider = case.world.service("M14", "refund_provider")
    held, query = case.act(case.read()), provider.query
    with monkeypatch.context() as patch:
        patch.setattr(provider, "query", lambda key: (case.fail_in_flight(), query(key))[1])
        case.execute()
    assert case.effects() == case.submitted
    case.refuse(held, 412, CHANGED, **HANDOFF)
    reread = case.read()
    assert reread.json()["state"] == "unknown" and reread.json()["last_receipt"]["kind"] == "callback"
    case.act(reread, **HANDOFF)
