"""UC-21-D synthetic projections on the real bus, store and schema validator."""
import json
from dataclasses import replace
from datetime import timedelta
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
        self.grant(self.owner, "view", "investigation", "assess", "contain", "preserve", "verify", "lookup")
        self.grant(self.checker, "approve", "view")
        self.store = InMemoryAtomicStore(catalog)
        self.bus = CommandBus(self.store)
        self.core = SecurityIncidents(self.bus, self.source, self.source, access=self.source)

    def grant(self, actor, *actions):
        self.source.grants.update((actor, self.uid, action) for action in actions)

    def row(self):
        return self.store.aggregate(self.tenant, AGGREGATE, self.uid)

    def view(self):
        return self.core.view(self.owner, self.uid)

    def snapshot(self):
        return self.row(), self.store.audits(), self.store.outbox()

    def command(self, action, **fields):
        row = self.row()
        if action == "lookup":
            fields.setdefault("operation_id", str(self.source.facts.notices[0].operation_id))
        if action in ("assess", "approve"):
            fields.setdefault("digest", self.source.facts.digest)
        return Command(COMMAND, AGGREGATE, self.uid, row.version if row else 0,
                       f"fixture:{uuid4()}", {"action": action, **fields})

    def act(self, action, **fields):
        actor = self.checker if action == "approve" else self.owner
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
        actor = self.checker if action == "approve" else self.owner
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

    def lookup(self):
        return self.act("lookup")


@pytest.fixture
def case(catalog):
    fixture = Case(catalog)
    yield fixture
    assert fixture.source.external_calls == []
