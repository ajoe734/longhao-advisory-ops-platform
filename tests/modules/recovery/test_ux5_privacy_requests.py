"""UC-21-E through the real CommandBus, atomic store and an isolated proposal catalog."""
import json
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID, uuid4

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
        receipt = self.receipts.get(operation_id)
        if isinstance(receipt, TimeoutError):
            raise receipt
        return receipt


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

    def operations(self):
        return self.core.view(self.owner, self.uid)["operations"]

    def observation(self, operation, status, **overrides):
        key = UUID(operation["operation_id"])
        receipt = Receipt(self.tenant, self.uid, key, status, uuid4(), datetime.now(timezone.utc))
        self.source.receipts[key] = replace(receipt, **overrides)
        return self.command("lookup", operation_id=str(key))

    def confirm(self, operation, status="confirmed", **fields):
        return self.core.execute(self.observation(operation, status, **fields), self.owner)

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


def test_supplement_in_place_then_access_and_secure_response(case):
    original = case.source.original
    case.change(verified_subject_id=uuid4(), scope=(), channel_id=None)
    case.act("receive")
    incomplete = case.core.view(case.owner, case.uid)
    assert incomplete["status"] == "needs_supplement"
    assert incomplete["missing"] == ["identity", "scope", "secure_channel"]
    case.reject(case.command("process"), case.owner, 409, "PRIVACY_SUPPLEMENT_REQUIRED")
    case.reject(case.command("refresh", verified=True), case.owner, 422, "PRIVACY_INPUT_INVALID")
    case.change(verified_subject_id=original.subject_id, channel_id=original.channel_id)
    case.act("refresh")
    assert case.core.view(case.owner, case.uid)["missing"] == ["scope"]
    case.reject(case.command("reply"), case.owner, 409, "PRIVACY_SUPPLEMENT_REQUIRED")
    case.change(scope=original.scope, received_at=datetime.now(timezone.utc))
    case.reject(case.command("refresh"), case.owner, 412, "PRIVACY_ORIGIN_CHANGED")
    case.source.original = original
    assert case.act("refresh").response["status"] == "ready"
    case.act("assess")
    case.act("approve", **case.target())
    case.act("process")
    work, = case.operations()
    assert work["kind"] == "prepare_access" and work["version_id"] == str(original.scope[0].version_id)
    case.confirm(work)
    case.act("reply")
    reply = case.operations()[-1]
    assert reply["kind"] == "secure_reply"
    assert case.confirm(reply, "sent").response["status"] == "reply_pending"
    assert case.core.case_view(case.service, case.uid)["customer_result"] is None
    assert case.confirm(reply, "delivered").response["status"] == "responded"
    case_view = case.core.case_view(case.service, case.uid)
    assert case_view["received_at"] == incomplete["received_at"] == "2026-12-01T08:00:00Z"
    assert case_view["customer_result"] == {
        "outcome": "processed", "items": [{"category": "contact", "action": "prepare_access", "reason": "permitted"}],
    }
    assert len(case.record().state["history"]) == len(case.store.audits()) == len(case.store.outbox()) == 10


def test_correction_requires_a_distinct_version_and_preserves_advice(case):
    advice = replace(case.source.item, category="advice", version_id=uuid4(), purpose="evidence")
    case.change(kind="correct", correction_sha256="a" * 64, scope=(case.source.item, advice))
    case.approve()
    decisions = case.core.view(case.maker, case.uid)["decisions"]
    assert [(i["category"], i["action"]) for i in decisions] == [("advice", "retain"), ("contact", "append_version")]
    case.act("process")
    work, = case.operations()
    for invalid in (None, case.source.item.version_id):
        command = case.observation(work, "confirmed", new_version_id=invalid)
        case.reject(command, case.owner, 409, "PRIVACY_NEW_VERSION_REQUIRED")
    new = uuid4()
    assert case.confirm(work, new_version_id=new).response["status"] == "reply_ready"
    done, = case.operations()
    assert done["version_id"] == str(case.source.item.version_id)
    assert done["observations"][0]["new_version_id"] == str(new)
    assert case.record().state["plans"][0]["material"]["items"][0]["version_id"] == str(advice.version_id)


def test_stop_use_needs_service_reassessment_even_if_retention_applies(case):
    consent = replace(case.source.item, category="consent", purpose="marketing", retention="retain")
    case.change(kind="stop_use", origin="legendflow", scope=(consent,))
    case.approve()
    case.act("process")
    stop, reassess = case.operations()
    assert [stop["kind"], reassess["kind"]] == ["stop_use", "reassess_services"]
    case.confirm(stop)
    case.reject(case.command("reply"), case.owner, 409, "PRIVACY_WORK_PENDING")
    assert case.confirm(reassess).response["status"] == "reply_ready"


@pytest.mark.parametrize("invalid", [
    {"allowed": None}, {"retention": "missing"}, {"retention": None}, {"policy_version": " "}, {"basis_id": None},
])
def test_unknown_policy_never_defaults_to_clear(case, invalid):
    case.change(kind="delete", scope=(replace(case.source.item, **invalid),))
    case.act("receive")
    case.reject(case.command("assess"), case.maker, 409, "PRIVACY_POLICY_UNKNOWN")


def test_delete_conflicts_and_safe_case_projection(case):
    restricted = replace(case.source.item, category="restricted", policy_version="synthetic_AML_investigation",
                         version_id=uuid4(), basis_id=uuid4())
    hold = replace(case.source.item, category="profile", retention="hold", version_id=uuid4())
    preserve = replace(case.source.item, category="contract", retention="retain", version_id=uuid4())
    denied = replace(case.source.item, category="consent", allowed=False, version_id=uuid4())
    case.change(kind="delete", scope=(case.source.item, hold, preserve, restricted, denied))
    case.approve()
    decisions = case.core.view(case.maker, case.uid)["decisions"]
    assert {i["category"]: i["action"] for i in decisions} == {
        "contact": "deletion_preview", "profile": "retain", "contract": "retain",
        "restricted": "retain", "consent": "retain",
    }
    case.act("process")
    preview, = case.operations()
    assert (preview["kind"], preview["category"]) == ("deletion_preview", "contact")
    case.confirm(preview)
    case.act("reply")
    reply = case.operations()[-1]
    result = case.confirm(reply, "delivered")
    projection = case.core.case_view(case.service, case.uid)
    assert set(projection) == {"status", "received_at", "customer_result"}
    assert projection["customer_result"]["outcome"] == "limited"
    assert {item["category"]: item["reason"] for item in projection["customer_result"]["items"]} == {
        "contact": "schedule_pending", "contract": "preservation_required", "profile": "limited", "consent": "limited",
    }
    exposed = repr((projection, result.response, case.store.audits(), case.store.outbox())).lower()
    for sensitive in ("aml", "investigation", "restricted", "hold", str(restricted.basis_id),
                      str(case.source.original.subject_id), str(case.source.original.channel_id), "deleted"):
        assert sensitive not in exposed
    with pytest.raises(PlatformError, match="PRIVACY_ACCESS_DENIED"):
        case.core.view(case.service, case.uid)


def test_retained_only_is_a_limited_response_without_cleanup_jobs(case):
    case.change(kind="delete", scope=(replace(case.source.item, retention="retain"),))
    case.approve()
    assert case.act("process").response["status"] == "reply_ready"
    assert not case.operations()
    case.reject(case.command("process"), case.owner, 409, "PRIVACY_ALREADY_PROCESSED")
    case.act("reply")
    reply, = case.operations()
    case.confirm(reply, "delivered")
    assert case.core.case_view(case.service, case.uid)["customer_result"]["outcome"] == "limited"


@pytest.mark.parametrize("field", ["identity_evidence", "scope_evidence", "channel_id", "reply_sha256",
                                   "purpose", "version_id", "policy_version", "basis_id", "retention", "copy_ids"])
def test_changed_authority_requires_a_new_decision(case, field):
    old = case.approve()
    value = {"reply_sha256": "a" * 64, "purpose": "marketing", "policy_version": "synthetic-v2",
             "retention": "hold", "copy_ids": (uuid4(),)}.get(field, uuid4())
    if hasattr(case.source.item, field):
        case.change(scope=(replace(case.source.item, **{field: value}),))
    else:
        case.change(**{field: value})
    case.reject(case.command("process"), case.owner, 412, "PRIVACY_SOURCE_CHANGED")
    case.act("assess")
    new = case.target()
    assert old["digest"] != new["digest"]
    case.reject(case.command("approve", **{**new, "digest": old["digest"]}), case.checker,
                409, "PRIVACY_TARGET_MISMATCH")
    case.act("approve", **new)
    case.act("process")
    first, second = case.record().state["plans"]
    assert first["approval"]["digest"] == old["digest"] and second["approval"]["digest"] == new["digest"]
    assert case.record().state["processed_revision"] == new["revision"]


def test_policy_or_identity_lost_after_approval(case):
    case.change(kind="delete")
    case.approve()
    original = case.source.original
    case.change(scope=(replace(case.source.item, retention="unknown"),))
    case.reject(case.command("process"), case.owner, 409, "PRIVACY_POLICY_UNKNOWN")
    case.source.original = original
    case.act("process")
    case.confirm(case.operations()[0])
    case.change(verified_subject_id=uuid4())
    case.reject(case.command("reply"), case.owner, 409, "PRIVACY_SUPPLEMENT_REQUIRED")
    assert len(case.operations()) == 1


def test_copy_and_reply_unknown_query_only_committed_operations(case):
    copy_ids = (uuid4(), uuid4())
    case.change(kind="delete", scope=(replace(case.source.item, copy_ids=copy_ids),))
    target = case.approve()
    process = case.command("process")
    case.core.execute(process, case.owner)  # lose response, read aggregate independently
    work, first, second = case.operations()
    assert {first["copy_id"], second["copy_id"]} == set(map(str, copy_ids))
    assert all(op["target"] == target for op in (work, first, second))
    case.confirm(work)
    case.confirm(first)
    key = UUID(second["operation_id"])
    case.source.receipts[key] = TimeoutError()
    lookup = case.command("lookup", operation_id=str(key))
    assert case.core.execute(lookup, case.owner).response["status"] == "processing"
    assert case.operations()[-1]["status"] == "unknown"
    before = case.effects()
    assert case.core.execute(lookup, case.owner).replayed
    assert case.core.execute(process, case.owner).replayed
    assert case.effects() == before
    assert case.source.calls.count((case.tenant, case.uid, key)) == 1
    case.reject(case.command("process"), case.owner, 409, "PRIVACY_ALREADY_PROCESSED")
    case.reject(case.command("reply"), case.owner, 409, "PRIVACY_WORK_PENDING")
    case.reject(case.command("lookup", operation_id=str(uuid4())), case.owner, 409, "PRIVACY_LOOKUP_UNAVAILABLE")
    assert case.confirm(second, "failed").response["status"] == "processing"
    assert case.confirm(second).response["status"] == "reply_ready"
    assert [o["status"] for o in case.operations()[-1]["observations"]] == ["unknown", "failed", "confirmed"]
    reply = case.command("reply")
    case.core.execute(reply, case.owner)
    original = case.operations()[-1]
    query = case.command("lookup", operation_id=original["operation_id"])
    assert case.core.execute(query, case.owner).response["status"] == "reply_pending"
    assert case.operations()[-1]["status"] == "unknown"
    assert case.core.case_view(case.service, case.uid)["customer_result"] is None
    case.reject(case.command("reply"), case.owner, 409, "PRIVACY_RECEIPT_PENDING")
    case.reject(case.command("assess"), case.maker, 409, "PRIVACY_ASSESSMENT_UNAVAILABLE")
    assert case.core.execute(reply, case.owner).replayed
    assert case.confirm(original, "sent").response["status"] == "reply_pending"
    assert case.confirm(original, "delivered").response["status"] == "responded"
    case.reject(case.command("lookup", operation_id=original["operation_id"]), case.owner,
                409, "PRIVACY_LOOKUP_UNAVAILABLE")
    assert len(case.operations()) == 4
    assert [op["operation_id"] for op in case.operations()] == [
        op["operation_id"] for op in (work, first, second, original)
    ]
    assert case.source.calls[-3:] == [(case.tenant, case.uid, UUID(original["operation_id"]))] * 3


def test_unknown_copy_inventory_is_not_an_empty_list(case):
    case.change(kind="delete", scope=(replace(case.source.item, copy_ids=None),))
    case.act("receive")
    case.reject(case.command("assess"), case.maker, 409, "PRIVACY_COPY_SCOPE_UNKNOWN")


def test_returned_reply_reapproval_never_reprocesses_data(case):
    first = case.approve()
    case.act("process")
    work, = case.operations()
    case.confirm(work)
    case.act("reply")
    reply = case.operations()[-1]
    case.confirm(reply, "returned")
    assert case.core.view(case.owner, case.uid)["status"] == "returned"
    assert case.core.case_view(case.service, case.uid)["customer_result"] is None
    case.change(scope=(replace(case.source.item, category="profile"),))
    case.reject(case.command("assess"), case.maker, 409, "PRIVACY_PROCESSED_SCOPE_CHANGED")
    case.change(scope=(case.source.item,), reply_sha256="b" * 64)
    case.act("assess")
    case.reject(case.command("approve", **first), case.checker, 409, "PRIVACY_TARGET_MISMATCH")
    case.reject(case.command("reply"), case.owner, 409, "PRIVACY_APPROVAL_REQUIRED")
    case.act("approve", **case.target())
    case.reject(case.command("process"), case.owner, 409, "PRIVACY_ALREADY_PROCESSED")
    case.act("reply")
    assert [op["kind"] for op in case.operations()] == ["prepare_access", "secure_reply", "secure_reply"]
    _, previous, current = case.operations()
    assert previous["status"] == "returned" and previous["target"] == first
    assert current["operation_id"] != previous["operation_id"] and current["target"] == case.target()
    case.confirm(current, "delivered")
    assert case.core.case_view(case.service, case.uid)["customer_result"]["outcome"] == "processed"


def test_unrelated_or_unproven_receipts_cannot_complete_work(case):
    case.approve()
    case.act("process")
    work, = case.operations()
    for field in ("tenant_id", "request_id", "operation_id"):
        case.reject(case.observation(work, "confirmed", **{field: uuid4()}), case.owner,
                    409, "PRIVACY_RECEIPT_MISMATCH")
    case.reject(case.observation(work, "confirmed", evidence_id=None), case.owner, 409, "PRIVACY_RECEIPT_INVALID")
    case.reject(case.observation(work, "delivered"), case.owner, 409, "PRIVACY_RECEIPT_INVALID")
    case.confirm(work)
    case.act("reply")
    reply = case.operations()[-1]
    case.reject(case.observation(reply, "confirmed"), case.owner, 409, "PRIVACY_RECEIPT_INVALID")
    case.reject(case.observation(reply, "delivered", evidence_id=None), case.owner, 409, "PRIVACY_RECEIPT_INVALID")
    assert case.core.case_view(case.service, case.uid)["customer_result"] is None


def test_same_key_original_receipt_role_revocation_and_stale_cas(case):
    original = case.command("receive")
    case.core.execute(original, case.owner)
    case.act("assess")
    current = case.core.view(case.owner, case.uid)
    assert current["version"] == 2 and current["status"] == "review"
    before = case.effects()
    replay = case.core.execute(original, case.owner)
    assert replay.replayed and replay.version == 1 and replay.response == {"action": "receive", "status": "ready"}
    assert replay.event_ids == (case.store.outbox()[0].event_id,)
    assert case.effects() == before
    case.reject(replace(original, payload={"action": "refresh"}), case.owner, 409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
    case.reject(replace(original, idempotency_key="synthetic-stale"), case.owner, 412, "STALE_AGGREGATE_VERSION")
    case.reject(original, case.actor("cms_operator"), 412, "STALE_AGGREGATE_VERSION")
    case.reject(original, replace(case.owner, roles=case.service.roles), 403, "PRIVACY_ACCESS_DENIED")
    case.reject(original, replace(case.owner, enabled=False), 403, "PRIVACY_ACCESS_DENIED")
    case.reject(original, replace(case.owner, actor_type="service"), 403, "PRIVACY_ACCESS_DENIED")
    case.source.granted.remove((case.tenant, case.owner.actor_id, case.uid))
    case.reject(original, case.owner, 403, "PRIVACY_ACCESS_DENIED")
    with pytest.raises(PlatformError, match="AUTHORIZATION_DENIED"):
        case.bus.execute(original, case.owner)
    with pytest.raises(PlatformError, match="PRIVACY_ACCESS_DENIED"):
        case.core.view(case.owner, case.uid)
    assert case.effects() == before
    assert case.store.audits()[-1].outcome == "denied"


def test_authorization_checked_after_receipt_read(case, monkeypatch):
    case.approve()
    case.act("process")
    work, = case.operations()
    command = case.observation(work, "confirmed")
    lookup = case.source.lookup

    def revoke(*key):
        receipt = lookup(*key)
        case.source.granted.clear()
        return receipt

    monkeypatch.setattr(case.source, "lookup", revoke)
    case.reject(command, case.owner, 403, "PRIVACY_ACCESS_DENIED")
    assert case.record().state["operations"][0]["observations"] == []


def test_wrong_tenant_original_and_reassignment_do_not_expose_another_request(case):
    original = case.command("receive")
    case.core.execute(original, case.owner)
    outsider = replace(case.owner, tenant_id=uuid4())
    case.reject(original, outsider, 403, "PRIVACY_ACCESS_DENIED")
    # Even if the access adapter grants this UUID, reject a mismatched source row.
    case.source.granted.add((outsider.tenant_id, outsider.actor_id, case.uid))
    case.reject(original, outsider, 404, "PRIVACY_REQUEST_NOT_FOUND")
    with pytest.raises(PlatformError, match="PRIVACY_REQUEST_NOT_FOUND"):
        case.core.view(outsider, case.uid)
    assert not case.store.aggregate(outsider.tenant_id, AGGREGATE, case.uid)
    case.change(subject_id=uuid4())
    case.reject(case.command("refresh"), case.owner, 412, "PRIVACY_ORIGIN_CHANGED")
    with pytest.raises(PlatformError, match="PRIVACY_REQUEST_NOT_FOUND"):
        case.core.case_view(case.service, case.uid)


def test_maker_cannot_approve_even_with_two_roles(case):
    dual = case.actor("compliance_reviewer", "compliance_supervisor")
    case.act("receive")
    case.core.execute(case.command("assess"), dual)
    case.reject(case.command("approve", **case.target()), dual, 403, "PRIVACY_INDEPENDENT_APPROVAL_REQUIRED")
    case.reject(case.command("approve", **case.target()), case.owner, 403, "PRIVACY_ACCESS_DENIED")
    case.reject(case.command("approve", **{**case.target(), "revision": True}), case.checker, 422, "PRIVACY_INPUT_INVALID")
    case.reject(case.command("approve", **case.target(), override=True), case.checker, 422, "PRIVACY_INPUT_INVALID")
    case.act("approve", **case.target())
    case.reject(case.command("process"), case.service, 403, "PRIVACY_ACCESS_DENIED")


def test_missing_event_contract_aborts_state_audit_outbox_and_receipt(catalog):
    canonical = EventCatalog.load(ROOT / "events/registry.json")
    case = Scenario(canonical)
    command = case.command("receive")
    case.reject(command, case.owner, 500, "EVENT_CONTRACT_NOT_REGISTERED")
    assert case.effects() == (None, [], ())
    case.store.catalog = catalog
    result = case.core.execute(command, case.owner)
    assert not result.replayed and result.version == 1
    audit, = case.store.audits()
    event, = case.store.outbox()
    assert audit.correlation_id == event.correlation_id == command.correlation_id
    assert audit.resource_id == event.aggregate_id == case.uid
    assert audit.outcome == "success" and audit.classification == "personal"
    assert event.aggregate_version == 1 and event.event_id == result.event_ids[0]
    assert event.payload == {"action": "receive", "status": "ready"}


def test_old_receipt_must_still_belong_to_the_current_subject(case):
    command = case.command("receive")
    case.core.execute(command, case.owner)
    case.change(subject_id=uuid4())
    case.reject(command, case.owner, 404, "PRIVACY_REQUEST_NOT_FOUND")


def test_retention_with_an_external_copy_still_needs_confirmation(case):
    item = replace(case.source.item, retention="retain", copy_ids=(uuid4(),))
    case.change(kind="delete", scope=(item,))
    case.approve()
    assert case.act("process").response["status"] == "processing"
    check, = case.operations()
    assert check["kind"] == "check_copy" and check["copy_id"] == str(item.copy_ids[0])
    case.confirm(check, "unknown")
    assert case.core.case_view(case.service, case.uid)["customer_result"] is None
    assert case.confirm(check).response["status"] == "reply_ready"


def test_returned_package_requires_a_change_before_reapproval(case):
    case.approve()
    case.act("process")
    case.confirm(case.operations()[0])
    case.act("reply")
    case.confirm(case.operations()[-1], "returned")
    case.reject(case.command("assess"), case.maker, 409, "PRIVACY_REPLY_UNCHANGED")


def test_older_observation_cannot_turn_a_sent_reply_into_a_return(case):
    case.approve()
    case.act("process")
    case.confirm(case.operations()[0])
    case.act("reply")
    reply = case.operations()[-1]
    case.confirm(reply, "sent")
    old = case.observation(reply, "returned", observed_at=case.source.original.received_at)
    case.reject(old, case.owner, 409, "PRIVACY_RECEIPT_STALE")


def test_opaque_restriction_does_not_change_permitted_customer_results(case):
    restricted = replace(case.source.item, category="restricted", retention="hold", version_id=uuid4())
    case.change(scope=(case.source.item, restricted))
    case.approve()
    case.act("process")
    work, = case.operations()
    case.confirm(work)
    case.act("reply")
    case.confirm(case.operations()[-1], "delivered")
    assert case.core.case_view(case.service, case.uid)["customer_result"] == {
        "outcome": "processed", "items": [{"category": "contact", "action": "prepare_access", "reason": "permitted"}],
    }


def test_correction_payload_needs_its_own_evidence_before_review(case):
    case.change(kind="correct")
    case.act("receive")
    case.reject(case.command("assess"), case.maker, 409, "PRIVACY_CORRECTION_INCOMPLETE")


def test_actor_sees_pending_work_instead_of_a_reapproval_prompt(case):
    case.approve()
    case.act("process")
    case.reject(case.command("reply"), case.owner, 409, "PRIVACY_WORK_PENDING")
    case.confirm(case.operations()[0])
    case.act("reply")
    case.reject(case.command("reply"), case.owner, 409, "PRIVACY_RECEIPT_PENDING")


def test_correction_change_invalidates_approval_and_cannot_hide_in_reply_revision(case):
    case.change(kind="correct", correction_sha256="a" * 64)
    case.approve()
    view = case.core.view(case.checker, case.uid)
    assert view["evidence"]["correction_sha256"] == "a" * 64
    assert view["approval"]["digest"] == view["target"]["digest"]
    case.change(correction_sha256="b" * 64)
    case.reject(case.command("process"), case.owner, 412, "PRIVACY_SOURCE_CHANGED")
    case.act("assess")
    case.act("approve", **case.target())
    case.act("process")
    case.confirm(case.operations()[0], new_version_id=uuid4())
    case.change(correction_sha256="c" * 64, reply_sha256="d" * 64)
    case.reject(case.command("assess"), case.maker, 409, "PRIVACY_PROCESSED_SCOPE_CHANGED")
