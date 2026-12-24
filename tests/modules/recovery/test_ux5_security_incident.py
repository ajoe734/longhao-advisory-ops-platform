"""UC-21-D synthetic projections on the real bus, store and schema validator."""
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest

from longhao_platform.bus import CommandBus
from longhao_platform.contracts import ROOT, EventCatalog, EventDefinition
from longhao_platform.store import InMemoryAtomicStore
from longhao_platform.types import Command, PlatformError, Principal, utc_now
from modules.recovery.security_incident import AGGREGATE, COMMAND, EVENT, SecurityIncidents
from modules.recovery.security_incident_ports import Evidence, Impact, Notice, Receipt


def test_unknown_impact_cannot_close(case):
    case.source.facts = replace(case.source.facts, unresolved=("groups",))
    case.controls()
    view = case.view()
    assert view["impact"] == "unknown" and not view["complete"]
    assert view["contained"] and view["preserved"]
    case.reject(case.command("approve"), case.checker, "INCIDENT_IMPACT_UNKNOWN")
    case.reject(case.command("close"), case.owner, "INCIDENT_INPUT_INVALID")


def test_verified_repair_is_not_notification(case):
    case.approve()
    case.prove("verify", "passed")
    case.lookup()
    view = case.view()
    assert view["repair"] == "passed"
    assert view["notification"] == "unknown" and not view["complete"]


def test_scope_change_invalidates_approval(case):
    case.approve()
    case.source.facts = replace(case.source.facts, revision=2, systems=("fixture-2",))
    assert case.view()["approval"] == "stale"
    case.reject(case.command("verify"), case.owner, "INCIDENT_MATERIAL_CHANGED")
    case.reject(case.command("lookup"), case.owner, "INCIDENT_MATERIAL_CHANGED")
    case.act("assess")
    assert case.view()["approval"] == "pending" and not case.view()["complete"]
    assert len(case.row().state["revisions"]) == 2


@pytest.fixture
def catalog(tmp_path):
    schema = json.loads((ROOT / "events/schemas/operations.recovery_recorded.v1.schema.json").read_text())
    schema.pop("$id")
    schema["title"] = EVENT
    fields = schema["properties"]
    fields["event_type"]["const"] = EVENT
    fields["aggregate_type"]["const"] = AGGREGATE
    fields["payload"] = {
        "type": "object", "additionalProperties": False, "required": ["action"],
        "properties": {"action": {"enum": ["assess", "contain", "preserve", "approve", "verify", "lookup"]}},
    }
    path = tmp_path / "incident-proposal.json"
    path.write_text(json.dumps(schema))
    return EventCatalog([EventDefinition(EVENT, "1.0.0", "M14", (), AGGREGATE, "internal", path)])


class Synthetic:
    def __init__(self):
        self.facts = Impact(
            tenant_id=uuid4(), incident_id=uuid4(), revision=1, origin="monitor", detected_at=utc_now(),
            owner_id=uuid4(), severity="high", investigation_id=uuid4(), systems=("fixture-1",),
            data_classes=("fixture-class",), groups=("fixture-group",), unresolved=(),
            policy_version="demo-1", repair_sha256="b" * 64,
            notices=(Notice(uuid4(), uuid4(), "a" * 64, utc_now() + timedelta(days=1)),), synthetic=True,
        )
        self.grants = set()
        self.proofs = {}
        self.receipts = {}
        self.lookups = []
        self.external_calls = []

    def allowed(self, actor, uid, action):
        return (actor, uid, action) in self.grants

    def impact(self, tenant, uid):
        return self.facts

    def evidence(self, tenant, uid, action, version):
        return self.proofs.get((action, version))

    def lookup(self, tenant, uid, operation):
        self.lookups.append((tenant, uid, operation))
        result = self.receipts.get(operation)
        if isinstance(result, Exception):
            raise result
        return result

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        self.external_calls.append(name)
        raise AssertionError(name)


class Case:
    def __init__(self, catalog):
        self.source = Synthetic()
        self.tenant = self.source.facts.tenant_id
        self.uid = self.source.facts.incident_id
        self.owner = Principal(uuid4(), self.tenant, "fixture-maker", frozenset({"compliance_reviewer"}))
        self.checker = Principal(uuid4(), self.tenant, "fixture-checker", frozenset({"compliance_supervisor"}))
        self.verifier = Principal(uuid4(), self.tenant, "fixture-verifier", frozenset({"compliance_reviewer"}))
        self.grant(self.owner, "view", "investigation", "assess", "contain", "preserve", "verify", "lookup")
        self.grant(self.checker, "approve", "view")
        self.grant(self.verifier, "view", "verify")
        self.store = InMemoryAtomicStore(catalog)
        self.bus = CommandBus(self.store)
        self.core = SecurityIncidents(self.bus, self.source, self.source, access=self.source)

    def actor(self, action):
        # Whoever contained the incident cannot verify its repair, even with the grant.
        return {"approve": self.checker, "verify": self.verifier}.get(action, self.owner)

    def grant(self, actor, *actions):
        self.source.grants.update((actor, self.uid, action) for action in actions)

    def row(self):
        return self.store.aggregate(self.tenant, AGGREGATE, self.uid)

    def view(self):
        return self.core.view(self.owner, self.uid)

    def snapshot(self):
        return self.row(), self.store.audits(), self.store.outbox()

    def read_snapshot(self):
        # No public receipt reader. Compare all tenants outside the request.
        return (deepcopy(self.store._aggregates), deepcopy(self.store._receipts),
                self.store.audits(), self.store.outbox(), dict(self.source.receipts), list(self.source.lookups))

    def command(self, action, **fields):
        row = self.row()
        if action == "lookup":
            fields.setdefault("operation_id", str(self.source.facts.notices[0].operation_id))
        if action in ("assess", "approve"):
            fields.setdefault("digest", self.source.facts.digest)
        return Command(COMMAND, AGGREGATE, self.uid, row.version if row else 0,
                       f"fixture:{uuid4()}", {"action": action, **fields})

    def act(self, action, **fields):
        actor = self.actor(action)
        cmd = self.command(action, **fields)
        _, audits, events = self.snapshot()
        result = self.core.execute(cmd, actor)
        row, after, outbox = self.snapshot()
        assert row.version == result.version == cmd.expected_version + 1
        assert after[:-1] == audits and outbox[:-1] == events
        audit, event = after[-1], outbox[-1]
        assert audit.outcome == "success" and audit.actor_id == actor.actor_id
        assert audit.tenant_id == event.tenant_id == self.tenant
        assert audit.resource_id == event.aggregate_id == self.uid
        assert audit.correlation_id == event.correlation_id == cmd.correlation_id
        assert event.aggregate_version == event.sequence_no == result.version
        assert result.event_ids == (event.event_id,) and not result.replayed
        assert result.response == event.payload == {"action": action}
        return cmd

    def reject(self, cmd, actor, code):
        row, audits, events = self.snapshot()
        with pytest.raises(PlatformError) as error:
            self.core.execute(cmd, actor)
        assert error.value.code == code
        current, after, outbox = self.snapshot()
        assert current == row and outbox == events
        if error.value.status == 403:
            assert after[:-1] == audits and after[-1].outcome == "denied"
        else:
            assert after == audits

    def stage(self, action, outcome, **changes):
        actor = self.actor(action)
        version = self.row().version
        proof = Evidence(
            tenant_id=self.tenant, incident_id=self.uid, action=action, expected_version=version,
            digest=self.source.facts.digest, actor_id=actor.actor_id, evidence_id=uuid4(),
            observed_at=utc_now(), outcome=outcome, synthetic=True, verified=True,
            approval_id=self.approval.evidence_id if action == "verify" else None,
        )
        self.source.proofs[action, version] = replace(proof, **changes)
        return proof

    def prove(self, action, outcome):
        proof = self.stage(action, outcome)
        self.act(action)
        return proof

    def controls(self):
        self.act("assess")
        self.prove("contain", "contained")
        self.prove("preserve", "preserved")

    def approve(self):
        self.controls()
        self.approval = self.prove("approve", "approved")

    def receipt(self, status="delivered", *, index=0, **changes):
        notice = self.source.facts.notices[index]
        observation = Receipt(
            tenant_id=self.tenant, incident_id=self.uid, approval_id=self.approval.evidence_id,
            digest=self.source.facts.digest, operation_id=notice.operation_id, audience_id=notice.audience_id,
            content_sha256=notice.content_sha256, observed_at=utc_now(), outcome=status,
            evidence_id=uuid4(), synthetic=True, verified=True,
        )
        self.source.receipts[notice.operation_id] = replace(observation, **changes)
        return observation

    def lookup(self, index=0):
        return self.act("lookup", operation_id=str(self.source.facts.notices[index].operation_id))

    def history(self):
        return self.core.investigation(self.owner, self.uid)["revisions"][-1]["history"]


@pytest.fixture
def case(catalog):
    fixture = Case(catalog)
    yield fixture
    assert fixture.source.external_calls == []


def test_unknown_keeps_known_facts_and_controls_in_history(case):
    first = replace(case.source.facts, unresolved=("groups", "data_classes"), notices=None,
                    policy_version=None, repair_sha256=None)
    case.source.facts = first
    case.controls()
    previous = case.core.investigation(case.owner, case.uid)
    assert previous["material"]["groups"] == ["fixture-group"]
    assert previous["material"]["unresolved"] == ["groups", "data_classes"]
    assert previous["deadline"] == "pending_approval"
    assert previous["material"]["notices"] is None
    case.source.facts = replace(first, revision=2, groups=("fixture-group", "extra"), unresolved=())
    case.act("assess")
    detail = case.core.investigation(case.owner, case.uid)
    assert detail["revisions"][0] == previous["revisions"][0]
    assert detail["material"]["groups"] == ["fixture-group", "extra"]
    assert detail["impact"] == "known" and not detail["contained"] and not detail["preserved"]
    assert [x["action"] for x in detail["revisions"][0]["history"]] == ["assess", "contain", "preserve"]
    case.reject(case.command("assess"), case.owner, "INCIDENT_REVISION_CONFLICT")
    case.source.facts = first
    case.reject(case.command("assess"), case.owner, "INCIDENT_REVISION_CONFLICT")


def test_normal_flow_rechecks_each_original_and_keeps_failures(case):
    first, = case.source.facts.notices
    second = replace(first, operation_id=uuid4(), audience_id=uuid4(), content_sha256="e" * 64)
    case.source.facts = replace(case.source.facts, notices=(first, second))
    case.approve()
    assert case.view()["deadline"] == "specified"
    case.prove("verify", "failed")
    case.receipt()
    case.lookup()
    assert case.view()["notification"] == "partial" and not case.view()["complete"]
    for outcome in ("pending", "failed", "returned", "sent", "delivered"):
        case.receipt(outcome, index=1)
        case.lookup(index=1)
        assert not case.view()["complete"]
    assert case.view()["notification"] == "delivered" and case.view()["repair"] == "failed"
    case.prove("verify", "passed")
    assert case.view()["complete"]
    assert [x.get("outcome") for x in case.history()] == [
        None, "contained", "preserved", "approved", "failed", "delivered", "pending",
        "failed", "returned", "sent", "delivered", "passed",
    ]
    assert case.source.lookups == [(case.tenant, case.uid, first.operation_id)] + [
        (case.tenant, case.uid, second.operation_id)] * 5
    assert len(case.store.audits()) == len(case.store.outbox()) == case.row().version == 12
    case.prove("verify", "failed")
    assert not case.view()["complete"]


@pytest.mark.parametrize("missing", ["policy_version", "repair_sha256", "notices", "due_at"])
def test_no_default_plan_or_notification_deadline(case, missing):
    facts = case.source.facts
    changes = {"notices": (replace(facts.notices[0], due_at=None),)} if missing == "due_at" else {missing: None}
    case.source.facts = replace(facts, **changes)
    case.controls()
    case.stage("approve", "approved")
    case.reject(case.command("approve"), case.checker, "INCIDENT_PLAN_PENDING")
    assert case.view()["deadline"] == "pending_approval" and not case.view()["complete"]


def test_explicit_no_notification_requires_approval_and_verified_repair(case):
    case.source.facts = replace(case.source.facts, notices=())
    case.approve()
    assert case.view()["notification"] == "not_required" and not case.view()["complete"]
    case.prove("verify", "passed")
    assert case.view()["complete"] and case.source.lookups == []


@pytest.mark.parametrize("outcome", ["unknown", "sent", "pending", "failed", "returned", "timeout"])
def test_only_delivery_can_resolve_required_notice(case, outcome):
    case.approve()
    case.prove("verify", "passed")
    op = case.source.facts.notices[0].operation_id
    if outcome == "timeout":
        case.source.receipts[op] = TimeoutError()
    else:
        case.receipt(outcome)
    case.lookup()
    assert case.view()["notification"] == ("unknown" if outcome == "timeout" else outcome)
    assert not case.view()["complete"]
    case.receipt()
    case.lookup()
    assert case.view()["complete"]
    assert case.source.lookups == [(case.tenant, case.uid, op)] * 2


@pytest.mark.parametrize("action", ["contain", "preserve"])
@pytest.mark.parametrize("changes", [
    {"tenant_id": uuid4()}, {"incident_id": uuid4()}, {"digest": "0" * 64},
    {"expected_version": 0}, {"expected_version": True}, {"actor_id": uuid4()}, {"action": "verify"},
    {"synthetic": False}, {"verified": 1}, {"evidence_id": None}, {"approval_id": uuid4()},
    {"observed_at": datetime(2000, 1, 1)}, {"observed_at": utc_now() + timedelta(days=1)},
    {"observed_at": utc_now() - timedelta(days=1)}, {"outcome": "failed"},
])
def test_controls_require_exact_verified_evidence(case, action, changes):
    case.act("assess")
    outcome = "contained" if action == "contain" else "preserved"
    case.stage(action, outcome)
    key = (action, 1)
    case.source.proofs[key] = replace(case.source.proofs[key], **changes)
    case.reject(case.command(action), case.owner, "INCIDENT_EVIDENCE_INVALID")
    assert not case.view()["contained"] and not case.view()["preserved"]


def test_cannot_skip_controls_or_repurpose_evidence(case):
    case.act("assess")
    case.reject(case.command("approve"), case.checker, "INCIDENT_CONTROLS_REQUIRED")
    proof = case.prove("contain", "contained")
    case.stage("preserve", "preserved", evidence_id=proof.evidence_id)
    case.reject(case.command("preserve"), case.owner, "INCIDENT_EVIDENCE_REUSED")
    case.reject(case.command("approve"), case.checker, "INCIDENT_CONTROLS_REQUIRED")
    case.prove("preserve", "preserved")
    case.reject(case.command("verify"), case.owner, "INCIDENT_APPROVAL_REQUIRED")
    case.reject(case.command("lookup"), case.owner, "INCIDENT_APPROVAL_REQUIRED")
    assert case.source.lookups == []


def test_maker_cannot_approve_even_with_current_grant(case):
    case.controls()
    case.grant(case.owner, "approve")
    case.stage("approve", "approved", actor_id=case.owner.actor_id)
    case.reject(case.command("approve"), case.owner, "INCIDENT_INDEPENDENT_APPROVAL_REQUIRED")
    case.reject(case.command("approve"), case.checker, "INCIDENT_EVIDENCE_INVALID")
    case.prove("approve", "approved")
    assert case.view()["approval"] == "approved"


@pytest.mark.parametrize("action,extra", [
    ("assess", {"systems": ["invented"]}), ("contain", {"verified": True}),
    ("approve", {"approved": True}), ("verify", {"outcome": "passed"}),
    ("lookup", {"evidence_id": str(uuid4())}), ("restore_all", {}), ("send", {}),
])
def test_caller_cannot_supply_facts_decisions_or_effects(case, action, extra):
    case.reject(case.command(action, **extra), case.owner, "INCIDENT_INPUT_INVALID")


@pytest.mark.parametrize("field", [
    "systems", "data_classes", "groups", "policy_version", "repair_sha256", "content_sha256",
    "audience_id", "operation_id", "due_at", "unresolved", "investigation_id",
])
def test_approval_bound_to_current_material_before_and_after(case, field):
    case.controls()
    facts = case.source.facts
    first, = facts.notices
    if field in ("content_sha256", "audience_id", "operation_id", "due_at"):
        change = {"content_sha256": "e" * 64, "audience_id": uuid4(), "operation_id": uuid4(),
                  "due_at": first.due_at + timedelta(days=1)}[field]
        drifted = replace(facts, notices=(replace(first, **{field: change}),))
    else:
        change = {"systems": ("new",), "data_classes": ("new",), "groups": ("new",), "policy_version": "demo-2",
                  "repair_sha256": "e" * 64, "unresolved": ("systems",), "investigation_id": uuid4()}[field]
        drifted = replace(facts, **{field: change})
    cmd = case.command("approve")
    case.source.facts = drifted
    case.reject(cmd, case.checker, "INCIDENT_MATERIAL_CHANGED")
    case.reject(case.command("assess"), case.owner, "INCIDENT_REVISION_CONFLICT")
    case.source.facts = facts
    case.approval = case.prove("approve", "approved")
    case.prove("verify", "passed")
    case.receipt()
    case.lookup()
    assert case.view()["complete"]
    case.source.facts = drifted
    assert case.view()["approval"] == "stale" and not case.view()["complete"]
    case.reject(case.command("verify"), case.owner, "INCIDENT_MATERIAL_CHANGED")
    case.reject(case.command("lookup"), case.owner, "INCIDENT_MATERIAL_CHANGED")
    assert len(case.source.lookups) == 1


def test_reapproval_requires_new_operations_and_new_proofs(case):
    case.approve()
    old = case.approval
    case.source.facts = replace(case.source.facts, revision=2, policy_version="updated")
    case.controls()
    case.reject(case.command("approve"), case.checker, "INCIDENT_OPERATION_REUSED")
    notice = replace(case.source.facts.notices[0], operation_id=uuid4())
    case.source.facts = replace(case.source.facts, revision=3, notices=(notice,))
    case.approve()
    case.stage("verify", "passed", approval_id=old.evidence_id)
    case.reject(case.command("verify"), case.verifier, "INCIDENT_EVIDENCE_INVALID")
    case.receipt(approval_id=old.evidence_id)
    case.reject(case.command("lookup"), case.owner, "INCIDENT_RECEIPT_INVALID")


@pytest.mark.parametrize("changes", [
    {"tenant_id": uuid4()}, {"incident_id": uuid4()}, {"operation_id": uuid4()}, {"audience_id": uuid4()},
    {"approval_id": uuid4()}, {"digest": "0" * 64}, {"content_sha256": "e" * 64},
    {"verified": False}, {"synthetic": 1}, {"outcome": "complete"}, {"evidence_id": None},
    {"observed_at": datetime(2000, 1, 1)}, {"observed_at": utc_now() + timedelta(days=1)},
    {"observed_at": utc_now() - timedelta(days=1)},
])
def test_reject_misplaced_or_unverified_receipt(case, changes):
    case.approve()
    case.receipt(**changes)
    case.reject(case.command("lookup"), case.owner, "INCIDENT_RECEIPT_INVALID")


def test_original_lookup_rejects_rewritten_or_older_observations(case):
    case.approve()
    case.reject(case.command("lookup", operation_id=str(uuid4())), case.owner, "INCIDENT_OPERATION_MISMATCH")
    assert not case.source.lookups
    older = case.receipt()
    current = case.receipt("sent")
    case.lookup()
    case.lookup()
    assert len(case.history()) == 6
    case.receipt(evidence_id=current.evidence_id)
    case.reject(case.command("lookup"), case.owner, "INCIDENT_EVIDENCE_REUSED")
    case.source.receipts[older.operation_id] = older
    case.reject(case.command("lookup"), case.owner, "INCIDENT_RECEIPT_INVALID")
    assert case.view()["notification"] == "sent"


def test_view_only_projects_explicit_grants_for_this_actor_tenant_and_case(case, monkeypatch):
    def unexpected_command(*args, **kwargs):
        pytest.fail("a view must not dispatch a command")

    monkeypatch.setattr(case.bus, "execute", unexpected_command)
    case.grant(case.owner, "notice", "approve", "send", "close")
    peer = replace(case.owner, actor_id=uuid4())
    foreign = replace(case.owner, tenant_id=uuid4())
    case.grant(peer, "view")
    case.grant(foreign, "view", "verify")
    original = case.source.facts
    other = uuid4()
    case.source.grants.update({(peer, other, "view"), (peer, other, "preserve")})
    before = case.read_snapshot()
    assert case.view()["allowed_actions"] == [
        "approve", "assess", "contain", "investigation", "lookup", "notice", "preserve", "verify",
    ]
    assert case.core.view(peer, case.uid)["allowed_actions"] == []
    with pytest.raises(PlatformError, match="INCIDENT_NOT_FOUND"):
        case.core.view(foreign, case.uid)
    case.source.facts = replace(original, tenant_id=foreign.tenant_id)
    assert case.core.view(foreign, case.uid)["allowed_actions"] == ["verify"]
    case.source.facts = replace(original, incident_id=other)
    assert case.core.view(peer, other)["allowed_actions"] == ["preserve"]
    assert case.read_snapshot() == before


def test_restricted_reads_never_probe_other_permissions(case, monkeypatch):
    case.approve()
    case.grant(case.owner, "notice")
    allowed = case.source.allowed
    checks = []

    def track(actor, uid, action):
        checks.append(action)
        return allowed(actor, uid, action)

    monkeypatch.setattr(case.source, "allowed", track)
    before = case.read_snapshot()
    assert "allowed_actions" not in case.core.investigation(case.owner, case.uid)
    assert set(checks) == {"investigation"}
    checks.clear()
    notice, = case.source.facts.notices
    assert case.core.approved_notice(case.owner, case.uid, notice.operation_id) == {
        "content_sha256": notice.content_sha256,
    }
    assert set(checks) == {"notice"}
    assert case.read_snapshot() == before


def test_grant_withdrawn_during_approval_recheck_is_not_offered(case, monkeypatch):
    case.approve()
    evidence = case.source.evidence
    reads = 0

    def revoke(*args):
        nonlocal reads
        reads += 1
        if reads == 2:
            case.source.grants.remove((case.owner, case.uid, "lookup"))
        return evidence(*args)

    monkeypatch.setattr(case.source, "evidence", revoke)
    before = case.read_snapshot()
    view = case.view()
    assert reads == 2 and view["approval"] == "approved"
    assert "lookup" not in view["allowed_actions"]
    assert "verify" in view["allowed_actions"]
    assert case.read_snapshot() == before


def test_restricted_information_never_leaves_investigation(case):
    viewer = Principal(uuid4(), case.tenant, "fixture-service", frozenset({"service_agent"}))
    case.grant(viewer, "view", "notice")
    case.source.facts = replace(case.source.facts, systems=("fixture-restricted",))
    notice, = case.source.facts.notices
    with pytest.raises(PlatformError, match="INCIDENT_APPROVAL_REQUIRED"):
        case.core.approved_notice(viewer, case.uid, notice.operation_id)
    case.approve()
    case.receipt()
    cmd = case.lookup()
    before = case.snapshot()
    detail = case.core.investigation(case.owner, case.uid)
    assert detail["material"]["systems"] == ["fixture-restricted"]
    with pytest.raises(PlatformError, match="INCIDENT_ACCESS_DENIED"):
        case.core.investigation(viewer, case.uid)
    with pytest.raises(PlatformError, match="INCIDENT_OPERATION_MISMATCH"):
        case.core.approved_notice(viewer, case.uid, uuid4())
    projected = case.core.view(viewer, case.uid)
    assert projected == {
        "version": 5, "impact": "known", "contained": True, "preserved": True, "approval": "approved",
        "repair": "unverified", "deadline": "specified", "notification": "delivered", "complete": False,
        "allowed_actions": ["notice"],
    }
    package = case.core.approved_notice(viewer, case.uid, notice.operation_id)
    assert package == {"content_sha256": notice.content_sha256}
    replay = case.core.execute(cmd, case.owner)
    assert replay.replayed and replay.response == {"action": "lookup"}
    for forbidden in ("fixture-restricted", str(case.source.facts.investigation_id), str(notice.audience_id),
                      str(case.approval.evidence_id), case.source.facts.digest, "fixture-class"):
        assert forbidden not in str((replay, projected, package, case.store.audits(), case.store.outbox()))
    case.source.facts = replace(case.source.facts, policy_version="new")
    with pytest.raises(PlatformError, match="INCIDENT_APPROVAL_REQUIRED"):
        case.core.approved_notice(viewer, case.uid, notice.operation_id)
    assert case.snapshot() == before


@pytest.mark.parametrize("changes", [
    {"enabled": False}, {"roles": frozenset()}, {"actor_type": "service"}, {"actor_type": "llm"},
])
def test_disabled_or_non_human_denied_even_with_grant(case, changes):
    actor = replace(case.owner, **changes)
    case.grant(actor, "assess", "view")
    case.reject(case.command("assess"), actor, "INCIDENT_ACCESS_DENIED")
    with pytest.raises(PlatformError, match="INCIDENT_ACCESS_DENIED"):
        case.core.view(actor, case.uid)


def test_default_deny_object_scope_replay_and_raw_bus(case, catalog):
    other = replace(case.owner, actor_id=uuid4())
    case.reject(case.command("assess"), other, "INCIDENT_ACCESS_DENIED")
    case.reject(replace(case.command("assess"), aggregate_id=uuid4()), case.owner, "INCIDENT_ACCESS_DENIED")
    without_access = SecurityIncidents(CommandBus(InMemoryAtomicStore(catalog)), case.source, case.source)
    with pytest.raises(PlatformError, match="INCIDENT_ACCESS_DENIED"):
        without_access.execute(case.command("assess"), case.owner)
    cmd = case.act("assess")
    case.source.grants.clear()
    case.reject(cmd, case.owner, "INCIDENT_ACCESS_DENIED")
    with pytest.raises(PlatformError, match="AUTHORIZATION_DENIED"):
        case.bus.execute(cmd, case.owner)
    assert [audit.outcome for audit in case.store.audits()[-3:]] == ["success", "denied", "denied"]
    assert len(case.store.outbox()) == case.row().version == 1


def test_same_actor_incident_and_key_isolated_by_tenant(case):
    original = case.act("assess")
    other = replace(case.owner, tenant_id=uuid4())
    case.grant(other, "assess", "view")
    case.reject(original, other, "INCIDENT_NOT_FOUND")
    with pytest.raises(PlatformError, match="INCIDENT_NOT_FOUND"):
        case.core.view(other, case.uid)
    case.source.facts = replace(case.source.facts, tenant_id=other.tenant_id, systems=("other-system",))
    result = case.core.execute(replace(original, payload={"action": "assess", "digest": case.source.facts.digest}),
                               other)
    assert not result.replayed and result.version == 1
    case.reject(original, case.owner, "INCIDENT_NOT_FOUND")
    for tenant, systems in ((other.tenant_id, ["other-system"]), (case.tenant, ["fixture-1"])):
        row = case.store.aggregate(tenant, AGGREGATE, case.uid)
        assert row.state["revisions"][0]["material"]["systems"] == systems
        assert len(case.store.audits(tenant)) == len(case.store.outbox(tenant)) == row.version == 1


@pytest.mark.parametrize("changes,code", [
    ({"incident_id": uuid4()}, "INCIDENT_NOT_FOUND"), ({"origin": "vendor"}, "INCIDENT_NOT_FOUND"),
    ({"detected_at": utc_now() - timedelta(days=1)}, "INCIDENT_NOT_FOUND"),
    ({"synthetic": False}, "INCIDENT_SYNTHETIC_ONLY"),
])
def test_cannot_rebind_original_even_on_replay(case, changes, code):
    command = case.act("assess")
    case.source.facts = replace(case.source.facts, **changes)
    case.reject(command, case.owner, code)
    with pytest.raises(PlatformError, match=code):
        case.view()


@pytest.mark.parametrize("changes", [
    {"unresolved": None}, {"unresolved": ("invalid",)}, {"revision": True}, {"systems": None},
    {"groups": ("one", "one")}, {"repair_sha256": ""}, {"policy_version": " "},
    {"owner_id": None}, {"investigation_id": None}, {"detected_at": datetime(2025, 1, 1)},
])
def test_invalid_impact_cannot_be_treated_as_known(case, changes):
    cmd = case.command("assess")
    case.source.facts = replace(case.source.facts, **changes)
    case.reject(cmd, case.owner, "INCIDENT_MATERIAL_INVALID")


def test_duplicate_operations_cannot_satisfy_two_audiences(case):
    notice, = case.source.facts.notices
    case.source.facts = replace(case.source.facts, notices=(notice, replace(notice, audience_id=uuid4())))
    case.reject(case.command("assess"), case.owner, "INCIDENT_NOTICES_INVALID")


@pytest.mark.parametrize("action", ["contain", "preserve", "approve", "verify", "lookup"])
def test_revoked_at_evidence_read_rolls_back(case, action):
    if action in ("verify", "lookup"):
        case.approve()
    elif action == "approve":
        case.controls()
    else:
        case.act("assess")
    actor = case.actor(action)
    if action == "lookup":
        case.receipt()
    else:
        case.stage(action, {"contain": "contained", "preserve": "preserved", "approve": "approved",
                            "verify": "passed"}[action])
    lookup, evidence = case.source.lookup, case.source.evidence

    def revoke_after_read(*args):
        proof = lookup(*args) if action == "lookup" else evidence(*args)
        case.source.grants.discard((actor, case.uid, action))
        return proof

    if action == "lookup":
        case.source.lookup = revoke_after_read
    else:
        case.source.evidence = revoke_after_read
    case.reject(case.command(action), actor, "INCIDENT_ACCESS_DENIED")


def test_replay_and_read_recheck_authority_after_source(case):
    cmd = case.act("assess")
    calls = []

    def revoke_on_second(tenant, uid):
        calls.append(uid)
        if len(calls) == 2:
            case.source.grants.clear()
        return case.source.facts

    case.source.impact = revoke_on_second
    case.reject(cmd, case.owner, "INCIDENT_ACCESS_DENIED")
    calls.clear()
    case.grant(case.owner, "investigation")
    with pytest.raises(PlatformError, match="INCIDENT_ACCESS_DENIED"):
        case.core.investigation(case.owner, case.uid)


def test_withdrawn_decision_stops_use_but_keeps_prior_observations(case):
    case.approve()
    case.prove("verify", "passed")
    case.receipt()
    cmd = case.lookup()
    assert case.view()["complete"]
    before = case.snapshot()
    del case.source.proofs["approve", 3]
    assert case.view()["approval"] == "stale" and not case.view()["complete"]
    case.reject(case.command("verify"), case.owner, "INCIDENT_APPROVAL_REQUIRED")
    case.reject(case.command("lookup"), case.owner, "INCIDENT_APPROVAL_REQUIRED")
    replay = case.core.execute(cmd, case.owner)
    assert replay.replayed and replay.response == {"action": "lookup"}
    assert len(case.source.lookups) == 1 and case.snapshot() == before


@pytest.mark.parametrize("change", ["approval", "facts"])
def test_withdrawal_during_receipt_read_rolls_back(case, change):
    case.approve()
    observation = case.receipt()

    def drift(*args):
        if change == "approval":
            del case.source.proofs["approve", 3]
        else:
            case.source.facts = replace(case.source.facts, groups=("expanded",))
        return observation

    case.source.lookup = drift
    code = "INCIDENT_APPROVAL_REQUIRED" if change == "approval" else "INCIDENT_MATERIAL_CHANGED"
    case.reject(case.command("lookup"), case.owner, code)


@pytest.mark.parametrize("same_key", [True, False])
def test_racing_verifications_commit_once(case, same_key):
    case.approve()
    case.stage("verify", "passed")
    first = case.command("verify")
    barrier = Barrier(2)

    def race(command):
        barrier.wait(timeout=5)
        try:
            result = case.core.execute(command, case.verifier)
        except PlatformError as error:
            return error.code
        assert result.event_ids == (case.store.outbox()[-1].event_id,)
        return "replayed" if result.replayed else "committed"

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(race, [first, first if same_key else case.command("verify")]))
    assert set(results) == {"committed", "replayed" if same_key else "STALE_AGGREGATE_VERSION"}
    assert case.row().version == len(case.store.audits()) == len(case.store.outbox()) == 5
    assert case.view()["repair"] == "passed" and not case.view()["complete"]


def test_replay_conflict_and_stale_version(case):
    cmd = case.act("assess")
    before = case.snapshot()
    replay = case.core.execute(cmd, case.owner)
    assert replay.replayed and replay.version == 1 and replay.event_ids == (before[2][0].event_id,)
    case.reject(replace(cmd, payload={"action": "contain"}), case.owner, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    case.reject(replace(cmd, idempotency_key="fixture:other"), case.owner, "STALE_AGGREGATE_VERSION")
    assert case.snapshot() == before


@pytest.mark.parametrize("missing", [True, False])
def test_event_contract_rollback_and_retry_same_key(case, catalog, missing):
    case.approve()
    case.receipt()
    cmd = case.command("lookup")
    if missing:
        case.store.catalog = EventCatalog.load(ROOT / "events/registry.json")
        error = "EVENT_CONTRACT_NOT_REGISTERED"
    else:
        definition = catalog.get(EVENT)
        wrong = ROOT / "events/schemas/operations.recovery_recorded.v1.schema.json"
        case.store.catalog = EventCatalog([replace(definition, schema_path=wrong)])
        error = "EVENT_SCHEMA_VALIDATION_FAILED"
    case.reject(cmd, case.owner, error)
    case.store.catalog = catalog
    result = case.core.execute(cmd, case.owner)
    assert not result.replayed and result.version == 5
    assert len(case.store.audits()) == len(case.store.outbox()) == 5
    assert case.view()["notification"] == "delivered"


def test_handler_failure_does_not_store_partial_state_or_receipt(case):
    case.approve()
    cmd = case.command("lookup")
    before = case.snapshot()
    case.source.receipts[case.source.facts.notices[0].operation_id] = RuntimeError("fixture-read")
    with pytest.raises(RuntimeError, match="fixture-read"):
        case.core.execute(cmd, case.owner)
    assert before == case.snapshot()
    case.receipt()
    assert not case.core.execute(cmd, case.owner).replayed
    assert len(case.store.audits()) == len(case.store.outbox()) == case.row().version == 5


@pytest.mark.parametrize("action", ["approve", "lookup", "view", "notice"])
def test_material_drift_during_approval_recheck(case, action):
    if action == "approve":
        case.controls()
        case.stage("approve", "approved")
    else:
        case.approve()
        case.prove("verify", "passed")
        case.receipt()
        case.lookup()
        case.grant(case.owner, "notice")
    calls = []
    original = case.source.evidence

    def changed(tenant, uid, kind, version):
        result = original(tenant, uid, kind, version)
        calls.append(kind)
        if calls == ["approve", "approve"]:
            case.source.facts = replace(case.source.facts, systems=("new-system",))
        return result

    case.source.evidence = changed
    before = case.snapshot()
    if action in ("approve", "lookup"):
        actor = case.checker if action == "approve" else case.owner
        case.reject(case.command(action), actor, "INCIDENT_MATERIAL_CHANGED")
    else:
        with pytest.raises(PlatformError, match="INCIDENT_MATERIAL_CHANGED"):
            if action == "view":
                case.view()
            else:
                case.core.approved_notice(case.owner, case.uid, case.source.facts.notices[0].operation_id)
    assert case.snapshot() == before


def test_conflicting_original_receipts_at_same_instant(case):
    case.approve()
    case.prove("verify", "passed")
    failed = case.receipt("failed")
    case.lookup()
    case.receipt("delivered", observed_at=failed.observed_at)
    case.reject(case.command("lookup"), case.owner, "INCIDENT_RECEIPT_INVALID")
    assert not case.view()["complete"]
