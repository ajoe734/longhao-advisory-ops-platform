"""UC-21-E through the real CommandBus, atomic store and an isolated proposal catalog."""
import json
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4

import pytest

from longhao_platform.bus import CommandBus
from longhao_platform.contracts import ROOT, EventCatalog, EventDefinition
from longhao_platform.store import InMemoryAtomicStore
from longhao_platform.types import Command, PlatformError, Principal
from modules.recovery.privacy import AGGREGATE, COMMAND, EVENT, PrivacyRequests
from modules.recovery.privacy_ports import Original, Receipt, ScopeItem


@pytest.fixture
def catalog(tmp_path):
    # Preserve envelope validation. Only this test catalog knows the proposed event.
    schema = json.loads((ROOT / "events/schemas/operations.recovery_recorded.v1.schema.json").read_text())
    schema.pop("$id")
    schema["title"] = EVENT
    fields = schema["properties"]
    fields["event_type"]["const"] = EVENT
    fields["aggregate_type"]["const"] = AGGREGATE
    fields["payload"] = {
        "type": "object", "additionalProperties": False, "required": ["action", "status"],
        "properties": {
            "action": {"enum": ["receive", "refresh", "assess", "approve", "process", "reply", "lookup"]},
            "status": {"enum": ["needs_supplement", "ready", "review", "approved", "processing",
                                "reply_ready", "reply_pending", "returned", "responded"]},
        },
    }
    path = tmp_path / "proposal.json"
    path.write_text(json.dumps(schema))
    return EventCatalog([EventDefinition(EVENT, "1.0.0", "M14", (), AGGREGATE, "internal", path)])


class SyntheticSources:
    def __init__(self):
        tenant, subject = uuid4(), uuid4()
        self.item = ScopeItem("contact", "service", uuid4(), True, "clear", "synthetic-v1", uuid4(), ())
        self.original = Original(
            tenant_id=tenant, request_id=uuid4(), subject_id=subject, origin="service_case",
            received_at=datetime(2026, 12, 1, 8, tzinfo=timezone.utc), kind="access",
            verified_subject_id=subject, identity_evidence=uuid4(), scope_evidence=uuid4(),
            scope=(self.item,), channel_id=uuid4(), reply_sha256=sha256(b"safe template v1").hexdigest(),
        )
        self.granted = set()
        self.calls = []
        self.receipts = {}

    def allowed(self, actor, request_id, action):
        return (actor.tenant_id, actor.actor_id, request_id) in self.granted

    def read(self, tenant_id, request_id):
        return self.original

    def lookup(self, tenant_id, request_id, operation_id):
        self.calls.append((tenant_id, request_id, operation_id))
        return self.receipts.get(operation_id)


class Scenario:
    def __init__(self, catalog):
        self.source = SyntheticSources()
        self.tenant = self.source.original.tenant_id
        self.uid = self.source.original.request_id
        self.owner = self.actor("cms_operator")
        self.maker = self.actor("compliance_reviewer")
        self.checker = self.actor("compliance_supervisor")
        self.service = self.actor("service_agent")
        self.store = InMemoryAtomicStore(catalog)
        self.bus = CommandBus(self.store)
        self.core = PrivacyRequests(self.bus, self.source, self.source, self.source)

    def actor(self, *roles):
        actor = Principal(uuid4(), self.tenant, "synthetic", frozenset(roles))
        self.source.granted.add((self.tenant, actor.actor_id, self.uid))
        return actor

    def change(self, **fields):
        self.source.original = replace(self.source.original, **fields)

    def record(self):
        return self.store.aggregate(self.tenant, AGGREGATE, self.uid)

    def command(self, action, **fields):
        row = self.record()
        return Command(COMMAND, AGGREGATE, self.uid, row.version if row else 0,
                       f"synthetic:{uuid4()}", {"action": action, **fields})

    def act(self, action, **fields):
        actor = {"assess": self.maker, "approve": self.checker}.get(action, self.owner)
        return self.core.execute(self.command(action, **fields), actor)

    def target(self):
        return self.core.view(self.checker, self.uid)["target"]

    def approve(self):
        self.act("receive")
        self.act("assess")
        target = self.target()
        self.act("approve", **target)
        return target

    def effects(self):
        return (self.record(), [a for a in self.store.audits() if a.outcome == "success"], self.store.outbox())

    def reject(self, command, actor, status, code):
        before = self.effects()
        with pytest.raises(PlatformError) as error:
            self.core.execute(command, actor)
        assert (error.value.status, error.value.code) == (status, code)
        assert self.effects() == before


@pytest.fixture
def case(catalog):
    return Scenario(catalog)


def test_unverified_identity_cannot_receive_sensitive_reply(case):
    case.change(verified_subject_id=None, identity_evidence=None)
    case.act("receive")
    case.reject(case.command("reply"), case.owner, 409, "PRIVACY_SUPPLEMENT_REQUIRED")
    assert not case.source.calls


def test_unknown_retention_cannot_authorize_deletion(case):
    case.change(kind="delete", scope=(replace(case.source.item, retention="unknown"),))
    case.act("receive")
    case.reject(case.command("assess"), case.maker, 409, "PRIVACY_POLICY_UNKNOWN")
    assert not case.source.calls


def test_revised_scope_cannot_consume_previous_approval(case):
    old = case.approve()
    case.change(scope=(replace(case.source.item, category="profile"),), scope_evidence=uuid4())
    case.act("assess")
    assert case.target()["revision"] == old["revision"] + 1
    case.reject(case.command("process"), case.owner, 409, "PRIVACY_APPROVAL_REQUIRED")
    case.reject(case.command("approve", **old), case.checker, 409, "PRIVACY_TARGET_MISMATCH")
    assert not case.source.calls
