"""UC-21-F. Synthetic projections, real command bus, atomic store and event validation."""
import json
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from longhao_platform.bus import CommandBus
from longhao_platform.contracts import ROOT, EventCatalog, EventDefinition
from longhao_platform.store import InMemoryAtomicStore
from longhao_platform.types import Command, PlatformError, Principal, utc_now
from modules.recovery.vendor import AGGREGATE, COMMAND, EVENT, VendorGovernance
from modules.recovery.vendor_ports import ExitReceipt, VendorScope, Terms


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
        return (actor.tenant_id, actor.actor_id, uid, action) in self.grants

    def scope(self, tenant_id, uid):
        return self.source

    def assessment(self, tenant_id, uid, scope_digest):
        return self.terms

    def lookup(self, tenant_id, uid, operation_id):
        self.lookups.append((tenant_id, uid, operation_id))
        return self.receipts.get(operation_id)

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
            self.provider.grants.add((actor.tenant_id, actor.actor_id, self.uid, action))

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

    def observe(self, item, outcome, **changes):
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
