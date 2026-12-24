"""UC-21-F. Synthetic projections, real command bus, atomic store and event validation."""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from threading import Barrier
from uuid import UUID, uuid4

import pytest

from longhao_platform.bus import CommandBus
from longhao_platform.contracts import ROOT, EventCatalog, EventDefinition
from longhao_platform.store import InMemoryAtomicStore
from longhao_platform.types import Command, PlatformError, Principal, utc_now
from modules.recovery.vendor import AGGREGATE, COMMAND, EVENT, VendorGovernance
from modules.recovery.vendor_ports import ExitReceipt, Terms, VendorScope


@pytest.fixture
def catalog(tmp_path):
    schema = json.loads((ROOT / "events/schemas/operations.recovery_recorded.v1.schema.json").read_text())
    schema.pop("$id")
    schema["title"] = EVENT
    fields = schema["properties"]
    fields["event_type"]["const"] = EVENT
    fields["aggregate_type"]["const"] = AGGREGATE
    fields["payload"] = {
        "type": "object", "additionalProperties": False, "required": ["action", "status"],
        "properties": {
            "action": {"enum": ["submit", "approve", "begin_exit", "check_exit"]},
            "status": {"enum": ["pending", "review", "approved", "exiting", "exited"]},
        },
    }
    path = tmp_path / "vendor-proposal.json"
    path.write_text(json.dumps(schema))
    return EventCatalog([EventDefinition(EVENT, "1.0.0", "M14", (), AGGREGATE, "internal", path)])


class Synthetic:
    def __init__(self):
        self.source = VendorScope(
            tenant_id=uuid4(), engagement_id=uuid4(), vendor_id=uuid4(), service_id=uuid4(),
            version=1, contract_version_id=uuid4(), purpose="fixture_analysis",
            data_classes=("demo_metrics",), access_scope=("demo_read",),
            cost="1250.00", currency="TWD", synthetic=True,
        )
        self.evaluate()
        self.grants = set()
        self.receipts = {}
        self.lookups = []
        self.external_actions = []

    def evaluate(self, **changes):
        scope = self.source
        self.terms = replace(Terms(
            scope.tenant_id, scope.engagement_id, scope.digest, uuid4(), uuid4(),
            responsibility=True, service_level=True, data_use=True, exit=True, incident=True,
        ), **changes)

    def allowed(self, actor, uid, action):
        return (actor, uid, action) in self.grants

    def scope(self, tenant_id, uid):
        return self.source

    def assessment(self, tenant_id, uid, scope_digest):
        return self.terms

    def lookup(self, tenant_id, uid, operation_id):
        self.lookups.append((tenant_id, uid, operation_id))
        receipt = self.receipts.get(operation_id)
        if isinstance(receipt, Exception):
            raise receipt
        return receipt

    def __getattr__(self, name):
        # Any other provider call (open, revoke, notify, pay, etc.) is forbidden.
        if name.startswith("_"):
            raise AttributeError(name)
        self.external_actions.append(name)
        raise AssertionError(name)


class Case:
    def __init__(self, catalog):
        self.provider = Synthetic()
        self.tenant = self.provider.source.tenant_id
        self.uid = self.provider.source.engagement_id
        self.owner = Principal(uuid4(), self.tenant, "fixture-owner", frozenset({"contract_operator"}))
        self.checker = Principal(uuid4(), self.tenant, "fixture-checker", frozenset({"compliance_supervisor"}))
        self.grant(self.owner, "submit", "begin_exit", "check_exit", "view", "eligible")
        self.grant(self.checker, "approve", "view")
        self.store = InMemoryAtomicStore(catalog)
        self.bus = CommandBus(self.store)
        self.core = VendorGovernance(self.bus, self.provider, self.provider, self.provider, access=self.provider)

    def grant(self, actor, *actions):
        for action in actions:
            self.provider.grants.add((actor, self.uid, action))

    def record(self):
        return self.store.aggregate(self.tenant, AGGREGATE, self.uid)

    def snapshot(self):
        return self.record(), self.store.audits(), self.store.outbox(), tuple(self.provider.external_actions)

    def command(self, action, **fields):
        row = self.record()
        if action == "submit":
            fields.setdefault("scope_digest", self.provider.source.digest)
        return Command(COMMAND, AGGREGATE, self.uid, row.version if row else 0,
                       f"fixture:{uuid4()}", {"action": action, **fields})

    def act(self, action, **fields):
        actor = self.checker if action == "approve" else self.owner
        cmd = self.command(action, **fields)
        _, audits, events, _ = self.snapshot()
        result = self.core.execute(cmd, actor)
        row, after, outbox, external = self.snapshot()
        assert row.version == result.version == cmd.expected_version + 1
        assert after[:-1] == audits and outbox[:-1] == events and not external
        audit, event = after[-1], outbox[-1]
        assert audit.outcome == "success" and audit.actor_id == actor.actor_id
        assert audit.tenant_id == event.tenant_id == self.tenant
        assert audit.resource_id == event.aggregate_id == self.uid
        assert audit.correlation_id == event.correlation_id == cmd.correlation_id
        assert event.aggregate_version == event.sequence_no == result.version
        assert result.event_ids == (event.event_id,)
        assert result.response == event.payload == {"action": action, "status": row.state["status"]}
        return cmd

    def reject(self, cmd, actor, code):
        row, audits, events, _ = self.snapshot()
        with pytest.raises(PlatformError) as error:
            self.core.execute(cmd, actor)
        assert error.value.code == code
        current, after, outbox, external = self.snapshot()
        assert current == row and outbox == events and not external
        if error.value.status == 403:
            assert after[:-1] == audits and after[-1].outcome == "denied"
            assert after[-1].actor_id == actor.actor_id and code in after[-1].redacted_changes
        else:
            assert after == audits

    def view(self):
        before = self.snapshot()
        result = self.core.view(self.owner, self.uid)
        assert before == self.snapshot()
        return result

    def eligible(self, target):
        before = self.snapshot()
        result = self.core.eligible(self.owner, self.uid, **target)
        assert before == self.snapshot()
        return result

    def approve(self):
        self.act("submit")
        target = self.view()["target"]
        self.act("approve", **target)
        assert self.eligible(target)
        return target

    def observe(self, item, outcome, /, **changes):
        op = UUID(item["operation_id"])
        receipt = ExitReceipt(self.tenant, self.uid, op, item["digest"], item["kind"], item["item"],
                              outcome, uuid4(), utc_now())
        self.provider.receipts[op] = replace(receipt, **changes)


@pytest.fixture
def case(catalog):
    return Case(catalog)


def test_insufficient_terms_cannot_be_approved_or_used(case):
    case.provider.evaluate(data_use=False)
    case.act("submit")
    view = case.view()
    assert view["status"] == "pending" and view["missing"] == ["data_use"]
    case.reject(case.command("approve", **view["target"]), case.checker, "VENDOR_TERMS_INSUFFICIENT")
    assert not case.eligible(view["target"])


def test_expanded_scope_does_not_inherit_approval(case):
    first = case.approve()
    case.provider.source = replace(case.provider.source, version=2, access_scope=("demo_read", "demo_export"))
    case.provider.evaluate()
    assert not case.eligible(first)
    assert case.view()["status"] == "review_required"
    case.act("submit")
    second = case.view()["target"]
    assert not case.eligible(first) and not case.eligible(second)
    case.reject(case.command("approve", **first), case.checker, "VENDOR_TARGET_MISMATCH")
    case.act("approve", **second)
    assert case.eligible(second) and not case.eligible(first)


def test_stopping_payment_is_not_exit_proof(case):
    target = case.approve()
    case.act("begin_exit")
    for item in case.view()["obligations"]:
        case.observe(item, "payment_stopped")
    case.act("check_exit")
    view = case.view()
    assert view["status"] == "exiting" and not case.eligible(target)
    assert [i["item"] for i in view["remaining"]] == ["demo_metrics", "demo_read"]
    assert len(case.provider.lookups) == 2


@pytest.mark.parametrize("outcome", ["returned", "deleted"])
def test_normal_flow_preserves_exact_evidence_and_closes_once(case, outcome):
    initial = case.view()
    assert (initial["status"], initial["version"]) == ("new", 0)
    case.act("submit", scope_digest=initial["scope_digest"])
    review = case.view()
    assert review["status"] == "review" and not case.eligible(review["target"])
    approval = case.act("approve", **review["target"])
    assert case.eligible(review["target"])
    assert not case.eligible({**review["target"], "revision": True})
    assert not case.eligible({**review["target"], "digest": "a" * 64})
    case.act("begin_exit")
    assert not case.eligible(review["target"])
    data, account = case.view()["remaining"]
    case.observe(data, outcome)
    case.observe(account, "revoked")
    lookup = case.act("check_exit")
    finished = case.view()
    assert (finished["status"], finished["remaining"], finished["target"]) == ("exited", [], None)
    assert not case.eligible(review["target"])
    assert [o["evidence_id"] for o in finished["obligations"]] == [
        str(r.evidence_id) for r in case.provider.receipts.values()]
    assert [o["observations"][0]["outcome"] for o in finished["obligations"]] == [outcome, "revoked"]
    row, audits, events, external = case.snapshot()
    assert row.version == len(audits) == len(events) == 4 and not external
    assert [a.prior_hash for a in audits] == [None, *(a.event_hash for a in audits[:-1])]
    assert [h["version"] for h in row.state["history"]] == [1, 2, 3, 4]
    proposal, = row.state["revisions"]
    assert proposal["scope"] == initial["scope"]
    assert proposal["assessment"]["assessment_id"] == str(case.provider.terms.assessment_id)
    assert proposal["maker"] == str(case.owner.actor_id)
    assert proposal["approval"]["actor_id"] == str(case.checker.actor_id)
    assert proposal["approval"]["digest"] == review["target"]["digest"]
    before = case.snapshot()
    for command, actor in ((approval, case.checker), (lookup, case.owner)):
        result = case.core.execute(command, actor)
        assert result.replayed and result.response == events[result.version - 1].payload
        assert result.event_ids == (events[result.version - 1].event_id,)
    assert case.snapshot() == before and len(case.provider.lookups) == 2
    assert not case.eligible(review["target"])
    for action in ("submit", "begin_exit", "check_exit"):
        case.reject(case.command(action), case.owner, "VENDOR_EXIT_LOCKED")


@pytest.mark.parametrize("control", ["responsibility", "service_level", "data_use", "exit", "incident"])
def test_missing_control_requires_fresh_assessment_and_new_approval(case, control):
    case.provider.evaluate(**{control: None})
    case.act("submit")
    first = case.view()
    assert first["missing"] == [control]
    case.reject(case.command("approve", **first["target"]), case.checker, "VENDOR_TERMS_INSUFFICIENT")
    case.provider.evaluate()
    case.reject(case.command("approve", **first["target"]), case.checker, "VENDOR_REVIEW_REQUIRED")
    target = case.approve()
    assert target["revision"] == 2 and not case.eligible(first["target"])
    assert case.record().state["revisions"][0]["assessment"] == first["assessment"]


def test_no_assessment_and_malformed_control_are_not_approval(case):
    case.provider.terms = None
    case.act("submit")
    assert len(case.view()["missing"]) == 5
    case.reject(case.command("approve", **case.view()["target"]), case.checker, "VENDOR_TERMS_INSUFFICIENT")
    case.provider.evaluate(incident=1)
    case.reject(case.command("submit"), case.owner, "VENDOR_ASSESSMENT_INVALID")


@pytest.mark.parametrize("change", [
    {"purpose": "replacement"}, {"data_classes": ("demo_metrics", "demo_logs")},
    {"access_scope": ("demo_export",)}, {"cost": "1250.01"}, {"currency": "USD"},
    {"contract_version_id": uuid4()}, {"version": 2},
])
def test_drift_before_and_after_approval(case, change):
    original = case.provider.source
    case.act("submit")
    target = case.view()["target"]
    command = case.command("approve", **target)
    case.provider.source = replace(original, **change)
    assert case.view()["target"] is None
    case.reject(command, case.checker, "VENDOR_REVIEW_REQUIRED")
    case.provider.source = original
    case.act("approve", **target)
    case.provider.source = replace(original, **change)
    assert not case.eligible(target)
    case.provider.evaluate()
    if "version" not in change:
        case.reject(case.command("submit"), case.owner, "VENDOR_SCOPE_VERSION_CONFLICT")
    case.provider.source = replace(case.provider.source, version=2)
    case.provider.evaluate()
    new = case.approve()
    assert new != target and not case.eligible(target)


def test_changed_assessment_invalidates_approval_even_if_version_unchanged(case):
    target = case.approve()
    old = case.provider.terms
    case.provider.terms = replace(old, data_use=False)
    assert not case.eligible(target)
    case.reject(case.command("submit"), case.owner, "VENDOR_ASSESSMENT_REUSED")
    case.provider.evaluate()
    assert not case.eligible(target)
    case.act("submit")
    assert not case.eligible(case.view()["target"])
    case.provider.terms = None
    assert case.view()["status"] == "review_required"


@pytest.mark.parametrize("field", ["tenant_id", "engagement_id", "scope_digest"])
def test_misplaced_assessment_is_rejected(case, field):
    case.provider.evaluate(**{field: "0" * 64 if field == "scope_digest" else uuid4()})
    case.reject(case.command("submit"), case.owner, "VENDOR_ASSESSMENT_MISMATCH")


@pytest.mark.parametrize("change", [
    {"purpose": " "}, {"version": True}, {"data_classes": ()}, {"access_scope": ("read", "read")},
    {"currency": "twd"}, {"cost": "-1"}, {"cost": 0.01}, {"contract_version_id": None},
])
def test_invalid_source_cannot_be_submitted(case, change):
    cmd = case.command("submit")
    case.provider.source = replace(case.provider.source, **change)
    case.reject(cmd, case.owner, "VENDOR_SCOPE_INVALID")


@pytest.mark.parametrize("field", ["approved", "actor_id", "tenant_id", "cost", "terms", "evidence_id", "revoked"])
def test_client_cannot_supply_facts(case, field):
    case.reject(case.command("submit", **{field: True}), case.owner, "VENDOR_INPUT_INVALID")


def test_stale_submission_and_invalid_commands(case):
    cmd = case.command("submit")
    case.provider.source = replace(case.provider.source, version=2)
    case.reject(cmd, case.owner, "VENDOR_SCOPE_CHANGED")
    case.reject(replace(cmd, expected_version=False), case.owner, "VENDOR_INPUT_INVALID")
    case.reject(replace(cmd, idempotency_key=""), case.owner, "IDEMPOTENCY_KEY_REQUIRED")
    case.reject(case.command("eligible"), case.owner, "VENDOR_INPUT_INVALID")
    case.reject(case.command("approve", revision=True, digest="0" * 64), case.checker, "VENDOR_INPUT_INVALID")


@pytest.mark.parametrize("conflict", ["maker_checker", "assessor_checker", "maker_assessor"])
def test_independent_approval_even_with_multiple_grants(case, conflict):
    if conflict == "maker_checker":
        case.checker = replace(case.owner, roles=case.owner.roles | case.checker.roles)
        case.grant(case.checker, "approve")
    else:
        actor = case.checker if conflict == "assessor_checker" else case.owner
        case.provider.evaluate(assessor_id=actor.actor_id)
    case.act("submit")
    target = case.view()["target"]
    case.reject(case.command("approve", **target), case.checker, "VENDOR_INDEPENDENT_APPROVAL_REQUIRED")
    assert not case.eligible(target)


def test_no_native_authority_no_synthetic_flag_and_no_direct_bus_replay(case):
    source = case.provider
    closed = VendorGovernance(CommandBus(case.store), source, source, source)
    cmd = case.command("submit")
    with pytest.raises(PlatformError, match="VENDOR_ACCESS_DENIED"):
        closed.execute(cmd, case.owner)
    with pytest.raises(PlatformError, match="VENDOR_ACCESS_DENIED"):
        closed.view(case.owner, case.uid)
    assert not case.record() and not case.store.outbox() and not source.external_actions
    assert [a.outcome for a in case.store.audits()] == ["denied"]
    source.source = replace(source.source, synthetic=False)
    case.reject(cmd, case.owner, "VENDOR_SYNTHETIC_ONLY")
    source.source = replace(source.source, synthetic=True)
    cmd = case.act("submit")
    row, audits, events, _ = case.snapshot()
    with pytest.raises(PlatformError, match="AUTHORIZATION_DENIED"):
        case.bus.execute(cmd, case.owner)
    assert case.record() == row and case.store.outbox() == events and not source.external_actions
    assert len(case.store.audits()) == len(audits) + 1 and case.store.audits()[-1].outcome == "denied"


@pytest.mark.parametrize("change", [
    {"enabled": False}, {"actor_type": "service"}, {"roles": frozenset()},
    {"roles": frozenset({"platform_admin"})}, {"tenant_id": uuid4()}, {"actor_id": uuid4()},
])
def test_reject_invalid_actor_even_on_same_key(case, change):
    cmd = case.act("submit")
    actor = replace(case.owner, **change)
    if "enabled" in change or "actor_type" in change or not actor.roles:
        case.grant(actor, "submit")
    case.reject(cmd, actor, "VENDOR_ACCESS_DENIED")


def test_removed_authority_blocks_read_replay_and_fresh_command(case):
    cmd = case.act("submit")
    target = case.view()["target"]
    approval = case.act("approve", **target)
    case.provider.grants.clear()
    case.reject(cmd, case.owner, "VENDOR_ACCESS_DENIED")
    case.reject(approval, case.checker, "VENDOR_ACCESS_DENIED")
    case.reject(case.command("begin_exit"), case.owner, "VENDOR_ACCESS_DENIED")
    before = case.snapshot()
    with pytest.raises(PlatformError, match="VENDOR_ACCESS_DENIED"):
        case.view()
    with pytest.raises(PlatformError, match="VENDOR_ACCESS_DENIED"):
        case.eligible(target)
    assert before == case.snapshot()


def test_revoked_during_assessment_rolls_back_and_same_key_can_retry(case, monkeypatch):
    case.act("submit")
    target = case.view()["target"]
    command = case.command("approve", **target)
    original = case.provider.assessment

    def revoke(*args):
        case.provider.grants.remove((case.checker, case.uid, "approve"))
        return original(*args)

    with monkeypatch.context() as patch:
        patch.setattr(case.provider, "assessment", revoke)
        case.reject(command, case.checker, "VENDOR_ACCESS_DENIED")
    case.grant(case.checker, "approve")
    assert not case.core.execute(command, case.checker).replayed
    assert case.eligible(target)
    assert [a.outcome for a in case.store.audits()] == ["success", "denied", "success"]
    assert len(case.store.outbox()) == 2 and not case.provider.external_actions


@pytest.mark.parametrize("field", ["tenant_id", "engagement_id", "service_id", "vendor_id"])
def test_misplaced_scope_cannot_reveal_receipt_or_original(case, field):
    cmd = case.act("submit")
    case.provider.source = replace(case.provider.source, **{field: uuid4()})
    case.reject(cmd, case.owner, "VENDOR_NOT_FOUND")
    before = case.snapshot()
    with pytest.raises(PlatformError, match="VENDOR_NOT_FOUND"):
        case.view()
    assert before == case.snapshot()


def test_tenant_scoped_same_actor_object_and_key(case):
    first = case.act("submit")
    tenant_a, original = case.tenant, case.record()
    tenant_b = uuid4()
    case.tenant = tenant_b
    case.owner = replace(case.owner, tenant_id=tenant_b)
    case.grant(case.owner, "submit", "view")
    case.reject(first, case.owner, "VENDOR_NOT_FOUND")
    case.provider.source = replace(case.provider.source, tenant_id=tenant_b, cost="1.00")
    case.provider.evaluate()
    second = replace(case.command("submit"), idempotency_key=first.idempotency_key)
    result = case.core.execute(second, case.owner)
    assert not result.replayed and result.version == 1
    assert case.store.aggregate(tenant_a, AGGREGATE, case.uid) == original
    assert case.view()["scope"]["cost"] == "1.00" and original.state["revisions"][0]["scope"]["cost"] == "1250.00"
    for tenant in (tenant_a, tenant_b):
        audit, = case.store.audits(tenant)
        event, = case.store.outbox(tenant)
        assert audit.tenant_id == event.tenant_id == tenant
        assert audit.prior_hash is None and event.sequence_no == 1
    before = case.snapshot()
    assert case.core.execute(second, case.owner).replayed
    assert before == case.snapshot() and not case.provider.external_actions
    case.reject(first, case.owner, "IDEMPOTENCY_PAYLOAD_CONFLICT")


@pytest.mark.parametrize("same_key", [True, False])
def test_simultaneous_approvals_commit_once(case, same_key):
    case.act("submit")
    target = case.view()["target"]
    first = case.command("approve", **target)
    second = first if same_key else case.command("approve", **target)
    ready = Barrier(2)

    def approve(command):
        ready.wait(timeout=5)
        try:
            return case.core.execute(command, case.checker)
        except PlatformError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(approve, [first, second]))
    if same_key:
        assert sorted(r.replayed for r in results) == [False, True]
        assert results[0].event_ids == results[1].event_ids
    else:
        error, = [r for r in results if isinstance(r, PlatformError)]
        assert (error.status, error.code) == (412, "STALE_AGGREGATE_VERSION")
    row, audits, events, external = case.snapshot()
    assert row.version == len(audits) == len(events) == 2 and not external
    assert case.eligible(target)


@pytest.mark.parametrize("missing", ["data", "access"])
def test_partial_exit_only_rechecks_unresolved_proof(case, missing):
    target = case.approve()
    case.act("begin_exit")
    remaining, confirmed = sorted(case.view()["obligations"], key=lambda o: o["kind"] != missing)
    case.observe(confirmed, "revoked" if missing == "data" else "returned")
    op = UUID(remaining["operation_id"])
    case.act("check_exit")
    assert [o["operation_id"] for o in case.view()["remaining"]] == [str(op)]
    case.provider.receipts[op] = TimeoutError()
    case.act("check_exit")
    case.observe(remaining, "failed")
    case.act("check_exit")
    assert not case.eligible(target) and case.view()["status"] == "exiting"
    case.reject(case.command("submit"), case.owner, "VENDOR_EXIT_LOCKED")
    case.reject(case.command("approve", **target), case.checker, "VENDOR_EXIT_LOCKED")
    case.observe(remaining, "deleted" if missing == "data" else "revoked")
    case.act("check_exit")
    assert case.view()["status"] == "exited" and not case.eligible(target)
    old = next(o for o in case.view()["obligations"] if o["kind"] == missing)
    assert [o["outcome"] for o in old["observations"]] == [
        "unknown", "unknown", "failed", "deleted" if missing == "data" else "revoked"]
    assert len(case.provider.lookups) == 5
    assert case.provider.lookups[2:] == [(case.tenant, case.uid, op)] * 3


def test_exit_preserves_older_exposure_after_renewal_and_pending_amendment(case):
    first = case.approve()
    case.provider.source = replace(case.provider.source, version=2, data_classes=("demo_summary",))
    case.provider.evaluate()
    second = case.approve()
    case.provider.source = replace(case.provider.source, version=3, purpose="different")
    case.provider.evaluate(incident=False)
    case.act("submit")
    case.act("begin_exit")
    items = case.view()["obligations"]
    assert [o["digest"] for o in items] == [first["digest"]] * 2 + [second["digest"]] * 2
    assert len({o["operation_id"] for o in items}) == 4
    for item in items[2:]:
        case.observe(item, "returned" if item["kind"] == "data" else "revoked")
    case.act("check_exit")
    assert [o["item"] for o in case.view()["remaining"]] == ["demo_metrics", "demo_read"]
    assert case.view()["status"] == "exiting"
    assert not case.eligible(first) and not case.eligible(second)


@pytest.mark.parametrize("field", ["tenant_id", "engagement_id", "operation_id", "digest", "kind", "item"])
def test_misplaced_second_receipt_rolls_back_first_observation(case, field):
    case.approve()
    case.act("begin_exit")
    data, account = case.view()["remaining"]
    case.observe(data, "deleted")
    wrong = {"digest": "0" * 64, "kind": "data", "item": "other"}.get(field, uuid4())
    case.observe(account, "revoked", **{field: wrong})
    case.reject(case.command("check_exit"), case.owner, "VENDOR_RECEIPT_MISMATCH")
    assert len(case.provider.lookups) == 2
    assert all(not o["observations"] for o in case.view()["remaining"])


@pytest.mark.parametrize("error", ["missing", "duplicate", "wrong_action", "before_exit", "future", "out_of_order"])
def test_invalid_proof_does_not_clear_obligations(case, error):
    case.approve()
    case.act("begin_exit")
    data, account = case.view()["remaining"]
    case.observe(data, "deleted")
    evidence = case.provider.receipts[UUID(data["operation_id"])].evidence_id
    if error in ("missing", "duplicate"):
        case.observe(account, "revoked", evidence_id=None if error == "missing" else evidence)
        code = "VENDOR_EVIDENCE_INVALID"
    elif error == "wrong_action":
        case.observe(account, "returned")
        code = "VENDOR_RECEIPT_INVALID"
    else:
        if error == "out_of_order":
            at = datetime.fromisoformat(case.record().state["exit_started_at"])
            case.observe(account, "pending")
            case.act("check_exit")
        else:
            at = utc_now() + timedelta(days=1 if error == "future" else -1)
        case.observe(account, "revoked", observed_at=at)
        code = "VENDOR_RECEIPT_TIME_INVALID"
    case.reject(case.command("check_exit"), case.owner, code)
    assert case.view()["status"] == "exiting"


def test_receipt_projection_failure_does_not_consume_key(case):
    case.approve()
    case.act("begin_exit")
    data, account = case.view()["remaining"]
    case.observe(data, "returned")
    case.provider.receipts[UUID(account["operation_id"])] = RuntimeError("fixture unavailable")
    cmd = case.command("check_exit")
    before = case.snapshot()
    with pytest.raises(RuntimeError, match="fixture unavailable"):
        case.core.execute(cmd, case.owner)
    assert case.snapshot() == before and len(case.provider.lookups) == 2
    case.observe(account, "revoked")
    result = case.core.execute(cmd, case.owner)
    assert not result.replayed and case.view()["status"] == "exited"
    row, audits, events, external = case.snapshot()
    assert row.version == len(audits) == len(events) == 4 and not external


@pytest.mark.parametrize("missing", [True, False])
def test_event_failure_leaves_no_business_write_or_receipt(case, missing):
    case.act("submit")
    cmd = case.command("approve", **case.view()["target"])
    proposal = case.store.catalog
    if missing:
        case.store.catalog = EventCatalog.load(ROOT / "events/registry.json")
        code = "EVENT_CONTRACT_NOT_REGISTERED"
    else:
        definition = proposal.get(EVENT)
        invalid = definition.schema_path.with_name("incompatible.json")
        schema = json.loads(definition.schema_path.read_text())
        schema["properties"]["payload"]["properties"]["status"] = {"const": "pending"}
        invalid.write_text(json.dumps(schema))
        case.store.catalog = EventCatalog([replace(definition, schema_path=invalid)])
        code = "EVENT_SCHEMA_VALIDATION_FAILED"
    case.reject(cmd, case.checker, code)
    assert case.view()["status"] == "review"
    case.store.catalog = proposal
    result = case.core.execute(cmd, case.checker)
    assert not result.replayed and case.view()["status"] == "approved"
    row, audits, events, external = case.snapshot()
    assert row.version == len(audits) == len(events) == 2 and not external


@pytest.mark.parametrize("action", ["approve", "eligible"])
def test_assessment_replaced_during_read_cannot_authorize_old_terms(case, monkeypatch, action):
    case.act("submit")
    target = case.view()["target"]
    if action == "eligible":
        case.act("approve", **target)
    original = case.provider.assessment

    def withdraw(*args):
        observed = original(*args)
        if observed.data_use:
            case.provider.evaluate(data_use=False)
        return observed

    monkeypatch.setattr(case.provider, "assessment", withdraw)
    if action == "approve":
        case.reject(case.command("approve", **target), case.checker, "VENDOR_REVIEW_REQUIRED")
    else:
        assert not case.eligible(target)
    assert case.view()["status"] == "review_required"


def test_scope_changes_during_approval(case, monkeypatch):
    case.act("submit")
    cmd = case.command("approve", **case.view()["target"])
    original = case.provider.assessment

    def expand(*args):
        case.provider.source = replace(case.provider.source, version=2, cost="2000.00")
        return original(*args)

    monkeypatch.setattr(case.provider, "assessment", expand)
    case.reject(cmd, case.checker, "VENDOR_SCOPE_CHANGED")


def test_revocation_during_exit_stops_remaining_reads_and_rolls_back(case, monkeypatch):
    case.approve()
    case.act("begin_exit")
    data, account = case.view()["remaining"]
    case.observe(data, "deleted")
    case.observe(account, "revoked")
    original = case.provider.lookup

    def revoke(*args):
        case.provider.grants.discard((case.owner, case.uid, "check_exit"))
        return original(*args)

    monkeypatch.setattr(case.provider, "lookup", revoke)
    case.reject(case.command("check_exit"), case.owner, "VENDOR_ACCESS_DENIED")
    assert len(case.provider.lookups) == 1
    assert len(case.view()["remaining"]) == 2
