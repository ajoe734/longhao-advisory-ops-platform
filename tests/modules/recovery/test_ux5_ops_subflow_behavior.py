"""UC-21-C to G, one normal and two exception cases each, from the formal entry points.

C, D, E and F run through the bootstrapped platform and its HTTP routes. G runs the drill
command, and restores the M09 PostgreSQL store into a second database. All data, providers
and evidence are synthetic. Product gaps found while writing these cases are not asserted as
correct here. ux5-ops-subflow-behavior.md lists them with a runnable reproduction.
"""
import json
import re
import subprocess
import sys
from dataclasses import replace
from unittest.mock import Mock
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from longhao_platform.contracts import ROOT
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.synthetic_seed import Seeder, iso, run
from longhao_platform.types import utc_now
from modules.finance_control.ports import RefundProviderResult
from modules.legendflow_delivery.domain import ActorContext, ForbiddenError
from modules.legendflow_delivery.ports import FakeChannelSendPort, SendOutcome
from modules.recovery.privacy_ports import Receipt as PrivacyReceipt
from modules.recovery.security_incident_ports import Evidence, Receipt as IncidentReceipt
from modules.recovery.vendor_ports import ExitReceipt
from qa.test_ux_v4_recovery import act, get, platform
from scripts import recovery_drill as drill
from test_ux5_governance_composition import (
    CHECKER, CONTRACT, INCIDENT, OWNER, PRIVACY, REVIEWER, VENDOR, auth, local_state,
    post, official_config, sources,
)
from test_ux5_restore_drill import archive

# The M09 PostgreSQL fixtures import their own conftest by its bare name.
with pytest.MonkeyPatch.context() as patch:
    patch.syspath_prepend(str(ROOT / "tests/modules/legendflow_delivery"))
    patch.delitem(sys.modules, "conftest", raising=False)
    import test_ux5_persistent_composition as m09
cluster, pg = m09.cluster, m09.pg

OUTSIDER = "sales"
SERVICE = "service-agent"
VERIFIER = "platform-admin"  # A second person verifies the repair, not the one who contained it.
OPERATOR, FINANCE_CHECKER = "finance-operator", "finance-checker"


# ---- UC-21-C ----------------------------------------------------------------


class Refund:
    """One approved refund whose provider call timed out."""

    def __init__(self, client, world):
        self.client, self.world = client, world
        self.summary = run(client, world)
        self.uid = self.summary["finance"]["refund_id"]
        self.seed = Seeder(client, world)
        self.provider = world.service("M14", "refund_provider")
        self.key = f"synthetic-refund:{self.uid}"
        self.provider.register(self.key, "timeout")
        self.path = f"/finance/refunds/{self.uid}"
        original = self.seed.call(OPERATOR, "GET", self.path)
        approved = self.seed.call(FINANCE_CHECKER, "POST", self.path + "/approval", {
            "decision": "approve", "reason_code": "synthetic_approval",
        }, etag=original.etag)
        self.amount = approved.body["approved_amount"]
        self.payment = original.body["original_payment_id"]
        self.execute("not_submitted")

    def execute(self, last_status):
        result = self.seed.call("refund-service", "POST", self.path + "/execution", {
            "approval_record_id": self.uid, "original_payment_id": self.payment,
            "provider_idempotency_key": self.key, "last_provider_status": last_status,
        }, etag=self.seed.call(OPERATOR, "GET", self.path).etag)
        assert result.body["state"] == "reconciliation_required"

    def read(self, who=OPERATOR):
        response = get(self.client, "refund", self.uid, who)
        assert response.status_code == 200, response.text
        return response

    def act(self, seen, who, action="query_original", **options):
        response = act(self.client, "refund", seen, who, action, **options)
        assert response.status_code == 200, response.text
        assert response.json()["version"] == seen.json()["version"] + 1
        assert self.read(who).json()["timeline"] == response.json()["timeline"]
        return response

    def refuse(self, seen, who, status, action="query_original", **options):
        before = self.read().json()
        response = act(self.client, "refund", seen, who, action, **options)
        assert response.status_code == status and "timeline" not in response.json(), response.text
        after = self.read().json()
        assert (after["version"], after["timeline"]) == (before["version"], before["timeline"])

    def request_again(self, amount):
        """Another refund request against the same payment."""
        customer = self.summary["customers"][0]
        zero = {"amount": "0.00", "currency": "TWD"}
        value = {"amount": amount, "currency": "TWD"}
        evidence = self.seed.asset("synthetic refund request", customer_id=customer["customer_id"])
        return self.client.post("/api/v1/finance/refunds", json={
            "customer_id": customer["customer_id"], "contract_id": customer["contract_id"],
            "original_payment_id": self.payment, "case_id": self.summary["service_cases"][0]["case_id"],
            "reason_code": "service_start_dispute", "requested_amount": value,
            "allocations": [{"invoice_line_ref": customer["invoice_line_id"], "recognition_id": None,
                             "unearned_amount": value, "earned_reversal_amount": zero, "tax_adjustment_amount": zero}],
            "calculation_policy_version": "refund-policy-2026.11", "customer_request_evidence_id": evidence.asset_id,
        }, headers={**auth(SERVICE), "Idempotency-Key": f"again:{uuid4()}"})

    def confirm(self, times=1):
        """The provider's verified callback for the original request."""
        body = {
            "event_id": str(uuid4()), "refund_id": self.uid, "provider_refund_ref": "synthetic-original",
            "status": "confirmed", "amount": self.amount, "provider_occurred_at": iso(utc_now()),
            "evidence_asset_id": self.seed.asset("synthetic refund callback").asset_id,
        }
        for _ in range(times):
            self.seed.call("payment-adapter", "POST", "/webhooks/refunds", body)
    def entitlements(self):
        rows = self.world.modules["M02"].repository.snapshot().entitlements.values()
        return {row.id: (row.contract_id, row.status, row.valid_until) for row in rows}

    def journals(self):
        state = self.world.modules["M14"].repository.snapshot()
        return sum(row.source_id == self.uid for row in state.journals.values())


@pytest.fixture
def refund(platform):
    return Refund(*platform)


def test_c_n01_an_unknown_refund_finishes_from_its_original_without_a_second_effect(refund):
    entitlements = refund.entitlements()
    unknown = refund.read()
    assert unknown.json()["state"] == "unknown" and unknown.json()["related_id"] == refund.payment
    assert unknown.json()["correlation_id"] and unknown.json()["last_receipt"]["kind"] == "attempt"
    for who in (OUTSIDER, "platform-admin", "refund-service"):
        refund.refuse(unknown, who, 403)

    refund.provider.register(refund.key, RefundProviderResult("confirmed", "synthetic-original", utc_now()))
    found = refund.act(unknown, OPERATOR)
    # An observation is not the receipt. Only the verified callback completes the refund.
    assert found.json()["last_lookup"]["state"] == "succeeded" and found.json()["state"] == "unknown"
    handed = refund.act(found, OPERATOR, "handoff", reason="provider_confirmation_required")
    assert handed.json()["responsible_role"] == "finance_checker"
    checked = refund.act(handed, FINANCE_CHECKER)
    assert refund.journals() == 0
    refund.confirm(times=2)

    done = refund.read().json()
    assert done["state"] == "succeeded" and done["last_receipt"]["kind"] == "callback"
    assert done["allowed_actions"] == [] and done["timeline"] == checked.json()["timeline"]
    assert [(step["action"], step["actor_role"]) for step in done["timeline"]] == [
        ("query_original", "finance_operator"), ("handoff", "finance_operator"), ("query_original", "finance_checker"),
    ]
    refund.refuse(checked, FINANCE_CHECKER, 409)
    assert refund.provider.submit_calls == [refund.key] and refund.journals() == 1
    assert refund.entitlements() == entitlements


def test_c_e01_an_unavailable_result_stays_unknown_and_keeps_its_amount_blocked(refund, monkeypatch):
    def held():
        # 36,000 was paid and 3,000 of it has an unknown result.
        response = refund.request_again("33000.01")
        assert response.status_code == 409 and response.json()["code"] == "refund_amount_exceeds_payment"

    def unavailable(key):
        raise TimeoutError("synthetic provider timeout")

    current = refund.read()
    held()
    with monkeypatch.context() as patch:
        patch.setattr(refund.provider, "query", unavailable)
        current = refund.act(current, OPERATOR)
    assert current.json()["last_lookup"]["unavailable"] is True
    current = refund.act(current, OPERATOR)
    current = refund.act(current, OPERATOR, "handoff", reason="provider_confirmation_required")
    current = refund.act(current, FINANCE_CHECKER)
    assert [step["observation"] for step in current.json()["timeline"]] == ["unknown", "unknown", None, "unknown"]
    assert current.json()["state"] == "unknown" and current.json()["domain_state"] == "reconciliation_required"
    assert current.json()["allowed_actions"] == ["query_original"]
    held()
    # A caller's wrong claim that nothing was sent still looks the original up instead of paying again.
    refund.execute("confirmed_absent")
    assert refund.provider.submit_calls == [refund.key] and refund.journals() == 0

    refund.confirm()
    done = refund.read()
    assert done.json()["state"] == "succeeded" and done.json()["timeline"] == current.json()["timeline"]
    held()
    assert refund.provider.submit_calls == [refund.key] and refund.journals() == 1


def test_c_e02_a_stale_version_never_replaces_the_newer_decision(refund):
    current = refund.act(refund.read(), OPERATOR)
    mine = refund.read(OPERATOR)
    newer = refund.act(refund.read(FINANCE_CHECKER), FINANCE_CHECKER, "handoff", reason="callback_evidence_required")
    for action in ({"action": "handoff", "reason": "domain_follow_up"}, {"action": "query_original"}):
        refund.refuse(mine, OPERATOR, 412, **action)

    reread = refund.read(OPERATOR)
    assert reread.json()["timeline"] == newer.json()["timeline"]
    decision = reread.json()["timeline"][-1]
    assert (decision["reason"], decision["actor_role"]) == ("callback_evidence_required", "finance_checker")
    assert reread.json()["allowed_actions"] == ["query_original"]
    continued = refund.act(reread, OPERATOR)
    assert continued.json()["timeline"][:-1] == newer.json()["timeline"]
    assert continued.json()["responsible_role"] == "finance_checker"

    # The refund itself completes while the operator still holds the last investigation.
    refund.confirm()
    refund.refuse(continued, OPERATOR, 409)
    done = refund.read().json()
    assert done["state"] == "succeeded" and done["timeline"] == continued.json()["timeline"]
    assert len(done["timeline"]) == len(current.json()["timeline"]) + 2
    assert refund.provider.submit_calls == [refund.key] and refund.journals() == 1


# ---- UC-21-D, E and F -------------------------------------------------------


class Desk:
    """One governance case. Every change is a POST and every result is read back with GET."""

    def __init__(self, client, store, path, reader):
        self.client, self.store, self.path, self.reader = client, store, path, reader
        self.version = 0

    def get(self, who, suffix="", **params):
        return self.client.get(self.path + suffix, headers=auth(who), params=params)

    def read(self, who=None, suffix="", **params):
        response = self.get(who or self.reader, suffix, **params)
        assert response.status_code == 200, response.text
        return response.json()

    def written(self):
        audits = [row.outcome for row in self.store.audits()]
        return self.version, audits.count("success"), len(self.store.outbox()), audits.count("denied")

    def act(self, who, action, **fields):
        before = self.written()
        response = post(self.client, self.path, auth(who), {"action": action, **fields},
                        version=self.version, key=str(uuid4()))
        assert response.status_code == 200, response.text
        self.version = response.json()["version"]
        assert [now - then for now, then in zip(self.written(), before)] == [1, 1, 1, 0]
        view = self.read()
        assert view["version"] == self.version
        return view

    def refuse(self, who, action, status, code, **fields):
        before = self.written()
        response = post(self.client, self.path, auth(who), {"action": action, **fields},
                        version=self.version, key=str(uuid4()))
        assert (response.status_code, response.json()["code"]) == (status, code), response.text
        assert [now - then for now, then in zip(self.written(), before)] == [0, 0, 0, int(status == 403)]
        if self.version:
            assert self.read()["version"] == self.version


@pytest.fixture
def desk(sources, official_config):
    runtime = sources.bootstrap(official_config)
    with TestClient(create_app(runtime)) as client:
        yield lambda path, uid, reader: Desk(client, runtime.store, f"{path}/{uid}", reader)


class Incident:
    def __init__(self, sources, desk):
        self.source = sources.incident
        self.uid = self.source.facts.incident_id
        sources.grant(REVIEWER, self.uid, "investigation", "contain", "preserve", "approve", "lookup")
        sources.grant(CHECKER, self.uid, "view", "approve")
        sources.grant(VERIFIER, self.uid, "verify")
        self.desk = desk(INCIDENT, self.uid, REVIEWER)
        self.approval = None

    def change(self, **fields):
        self.source.facts = replace(self.source.facts, **fields)

    def assess(self):
        return self.desk.act(REVIEWER, "assess", digest=self.detail()["digest"])

    def prove(self, action, outcome, who=REVIEWER):
        """The local evidence port attests this exact action, actor and version."""
        proof = Evidence(TENANT, self.uid, action, self.desk.version, self.source.facts.digest,
                         PERSONAS_BY_KEY[who].id, uuid4(), utc_now(), outcome, synthetic=True, verified=True,
                         approval_id=self.approval if action == "verify" else None)
        self.source.proofs[action, self.desk.version] = proof
        if action == "approve":
            self.approval = proof.evidence_id
            return self.desk.act(who, action, digest=self.source.facts.digest)
        return self.desk.act(who, action)

    def lookup(self, outcome=None):
        notice, = self.source.facts.notices
        if outcome:
            self.source.receipts[notice.operation_id] = IncidentReceipt(
                TENANT, self.uid, self.approval, self.source.facts.digest, notice.operation_id, notice.audience_id,
                notice.content_sha256, utc_now(), outcome, uuid4(), synthetic=True, verified=True,
            )
        return self.desk.act(REVIEWER, "lookup", operation_id=str(notice.operation_id))

    def detail(self):
        return self.desk.read(suffix="/investigation")

    def history(self, revision=-1):
        return [(row["action"], row.get("outcome")) for row in self.detail()["revisions"][revision]["history"]]


@pytest.fixture
def incident(sources, desk):
    return Incident(sources, desk)


def test_d_n01_containment_repair_and_notification_each_need_their_own_evidence(incident):
    desk = incident.desk
    digest = incident.source.facts.digest
    assert desk.read()["impact"] == "unknown"
    for who in (OUTSIDER, OWNER):
        desk.refuse(who, "assess", 403, "INCIDENT_ACCESS_DENIED", digest=digest)
        assert desk.get(who).status_code == desk.get(who, "/investigation").status_code == 403
    view = incident.assess()
    assert view["impact"] == "known" and not view["contained"]
    desk.refuse(REVIEWER, "contain", 409, "INCIDENT_EVIDENCE_INVALID")
    incident.prove("contain", "contained")
    desk.refuse(CHECKER, "approve", 409, "INCIDENT_CONTROLS_REQUIRED", digest=digest)
    view = incident.prove("preserve", "preserved")
    assert view["contained"] and view["preserved"] and view["approval"] == "pending"
    desk.refuse(REVIEWER, "approve", 403, "INCIDENT_INDEPENDENT_APPROVAL_REQUIRED", digest=digest)
    view = incident.prove("approve", "approved", CHECKER)
    assert view["deadline"] == "specified" and view["repair"] == "unverified"
    view = incident.prove("verify", "passed", VERIFIER)
    assert (view["repair"], view["notification"], view["complete"]) == ("passed", "unknown", False)
    view = incident.lookup("delivered")
    assert (view["repair"], view["notification"], view["complete"]) == ("passed", "delivered", True)
    assert incident.history() == [
        ("assess", None), ("contain", "contained"), ("preserve", "preserved"), ("approve", "approved"),
        ("verify", "passed"), ("lookup", "delivered"),
    ]
    # The approver reads the status only, never the restricted investigation.
    assert desk.read(CHECKER)["complete"] and desk.get(CHECKER, "/investigation").status_code == 403


def test_d_e01_an_unknown_scope_is_never_reported_as_recovered(incident):
    desk, notices = incident.desk, incident.source.facts.notices
    incident.change(unresolved=("groups",), notices=None)
    incident.assess()
    incident.prove("contain", "contained")
    view = incident.prove("preserve", "preserved")
    assert view["impact"] == "unknown" and view["contained"] and view["preserved"] and not view["complete"]
    assert view["notification"] == "pending_approval"
    first = incident.detail()
    assert first["material"]["groups"] == ["fixture-group"] and first["material"]["unresolved"] == ["groups"]
    desk.refuse(CHECKER, "approve", 409, "INCIDENT_IMPACT_UNKNOWN", digest=first["digest"])
    desk.refuse(VERIFIER, "verify", 409, "INCIDENT_APPROVAL_REQUIRED")

    incident.change(revision=2, groups=("fixture-group", "vendor-log-group"), unresolved=(), notices=notices)
    desk.refuse(CHECKER, "approve", 412, "INCIDENT_MATERIAL_CHANGED", digest=first["digest"])
    view = incident.assess()
    assert view["impact"] == "known" and not view["complete"]
    incident.prove("contain", "contained")
    incident.prove("preserve", "preserved")
    incident.prove("approve", "approved", CHECKER)
    incident.prove("verify", "passed", VERIFIER)
    assert incident.lookup("delivered")["complete"]
    final = incident.detail()
    assert final["revisions"][0] == first["revisions"][0] and len(final["revisions"]) == 2
    assert final["material"]["groups"] == ["fixture-group", "vendor-log-group"]


def test_d_e02_a_failed_repair_or_unknown_notice_stays_open_until_both_are_verified(incident):
    incident.assess()
    incident.prove("contain", "contained")
    incident.prove("preserve", "preserved")
    incident.prove("approve", "approved", CHECKER)
    notice, = incident.source.facts.notices
    view = incident.prove("verify", "failed", VERIFIER)
    assert view["repair"] == "failed" and not view["complete"]
    incident.source.receipts[notice.operation_id] = TimeoutError()
    view = incident.lookup()
    assert view["notification"] == "unknown" and not view["complete"]
    view = incident.lookup("sent")
    assert view["notification"] == "sent" and not view["complete"]
    view = incident.prove("verify", "passed", VERIFIER)
    assert view["repair"] == "passed" and view["notification"] == "sent" and not view["complete"]
    assert incident.lookup("delivered")["complete"]
    assert incident.history()[4:] == [
        ("verify", "failed"), ("lookup", "unknown"), ("lookup", "sent"), ("verify", "passed"), ("lookup", "delivered"),
    ]
    assert incident.source.lookups == [(TENANT, incident.uid, notice.operation_id)] * 3


class Privacy:
    def __init__(self, sources, desk):
        self.source = sources.privacy
        self.uid = self.source.original.request_id
        sources.grant(OWNER, self.uid, "refresh", "process", "lookup", "reply")
        sources.grant(REVIEWER, self.uid, "view", "assess", "approve")
        sources.grant(CHECKER, self.uid, "view", "approve")
        sources.grant(SERVICE, self.uid, "case_view")
        self.desk = desk(PRIVACY, self.uid, OWNER)

    def change(self, **fields):
        self.source.original = replace(self.source.original, **fields)

    def item(self, category, **fields):
        return replace(self.source.item, category=category, version_id=uuid4(), basis_id=uuid4(), **fields)

    def approved(self):
        view = self.desk.act(REVIEWER, "assess")
        return self.desk.act(CHECKER, "approve", **view["target"])

    def pending(self, kind, category=None):
        found, = [row for row in self.desk.read()["operations"] if row["kind"] == kind
                  and row["category"] == category and row["status"] not in ("confirmed", "delivered")]
        return UUID(found["operation_id"])

    def observe(self, operation, status=None, **fields):
        if status:
            self.source.receipts[operation] = PrivacyReceipt(
                TENANT, self.uid, operation, status, uuid4(), utc_now(), **fields)
        return self.desk.act(OWNER, "lookup", operation_id=str(operation))

    def answered(self):
        """Send the approved reply. The service case sees a result only once it is delivered."""
        assert self.desk.act(OWNER, "reply")["status"] == "reply_pending"
        reply = self.pending("secure_reply")
        assert self.observe(reply, "sent")["status"] == "reply_pending"
        assert self.case()["customer_result"] is None
        assert self.observe(reply, "delivered")["status"] == "responded"
        return self.case()

    def case(self):
        return self.desk.read(SERVICE, "/case")


@pytest.fixture
def privacy(sources, desk):
    return Privacy(sources, desk)


def test_e_n01_a_correction_adds_a_version_and_keeps_the_advice_it_was_based_on(privacy):
    desk, copy = privacy.desk, uuid4()
    contact = privacy.item("contact", copy_ids=(copy,))
    advice = privacy.item("advice", purpose="evidence")
    privacy.change(kind="correct", correction_sha256="c" * 64, scope=(contact, advice))
    for who in (OUTSIDER, SERVICE, CHECKER):
        desk.refuse(who, "receive", 403, "PRIVACY_ACCESS_DENIED")
    assert desk.act(OWNER, "receive")["status"] == "ready"
    view = desk.act(REVIEWER, "assess")
    assert {row["category"]: (row["action"], row["reason"]) for row in view["decisions"]} == {
        "contact": ("append_version", "permitted"), "advice": ("retain", "preservation_required"),
    }
    desk.refuse(OWNER, "process", 409, "PRIVACY_APPROVAL_REQUIRED")
    desk.refuse(REVIEWER, "approve", 403, "PRIVACY_ACCESS_DENIED", **view["target"])
    desk.act(CHECKER, "approve", **view["target"])
    view = desk.act(OWNER, "process")
    assert {(row["kind"], row["category"]) for row in view["operations"]} == {
        ("append_version", "contact"), ("check_copy", "contact"),
    }
    corrected = privacy.pending("append_version", "contact")
    privacy.source.receipts[corrected] = PrivacyReceipt(TENANT, privacy.uid, corrected, "confirmed", uuid4(), utc_now())
    desk.refuse(OWNER, "lookup", 409, "PRIVACY_NEW_VERSION_REQUIRED", operation_id=str(corrected))
    privacy.observe(corrected, "confirmed", new_version_id=uuid4())
    desk.refuse(OWNER, "reply", 409, "PRIVACY_WORK_PENDING")
    assert privacy.observe(privacy.pending("check_copy", "contact"), "confirmed")["status"] == "reply_ready"
    assert privacy.answered()["customer_result"] == {"outcome": "limited", "items": [
        {"category": "advice", "action": "retain", "reason": "preservation_required"},
        {"category": "contact", "action": "append_version", "reason": "permitted"},
    ]}
    # The full record stays with the privacy roles.
    assert desk.get(SERVICE).status_code == 403


def test_e_e01_an_unverified_person_or_scope_gets_no_data_until_it_is_supplemented(privacy):
    desk, original = privacy.desk, privacy.source.original
    privacy.change(verified_subject_id=uuid4(), scope=())
    view = desk.act(OWNER, "receive")
    assert view["status"] == "needs_supplement" and view["missing"] == ["identity", "scope"]
    received = view["received_at"]

    def withheld():
        desk.refuse(REVIEWER, "assess", 409, "PRIVACY_ASSESSMENT_UNAVAILABLE")
        for action in ("process", "reply"):
            desk.refuse(OWNER, action, 409, "PRIVACY_SUPPLEMENT_REQUIRED")
        view = desk.read()
        assert not view["operations"] and not view["decisions"] and view["evidence"] is None
        assert privacy.case() == {"status": "needs_supplement", "received_at": received,
                                  "missing": view["missing"], "customer_result": None}
        assert not privacy.source.calls

    withheld()
    privacy.change(scope=original.scope)
    assert desk.act(OWNER, "refresh")["missing"] == ["identity"]
    withheld()
    privacy.change(verified_subject_id=original.subject_id)
    view = desk.act(OWNER, "refresh")
    assert view["status"] == "ready" and view["missing"] == [] and view["received_at"] == received
    privacy.approved()
    desk.act(OWNER, "process")
    assert privacy.observe(privacy.pending("prepare_access", "contact"), "confirmed")["status"] == "reply_ready"
    case = privacy.answered()
    assert case["received_at"] == received and case["customer_result"]["outcome"] == "processed"


def test_e_e02_retained_data_and_unconfirmed_copies_are_never_reported_as_deleted(privacy):
    desk = privacy.desk
    contact = privacy.item("contact", copy_ids=(uuid4(),))
    contract = privacy.item("contract", retention="retain")
    restricted = privacy.item("restricted", purpose="evidence", retention="hold")
    privacy.change(kind="delete", scope=(contact, contract, restricted))
    desk.act(OWNER, "receive")
    view = privacy.approved()
    assert {row["category"]: (row["action"], row["reason"]) for row in view["decisions"]} == {
        "contact": ("deletion_preview", "schedule_pending"), "contract": ("retain", "preservation_required"),
        "restricted": ("retain", "limited"),
    }
    desk.act(OWNER, "process")
    privacy.observe(privacy.pending("deletion_preview", "contact"), "confirmed")
    copy = privacy.pending("check_copy", "contact")
    for status in (None, "failed"):
        view = privacy.observe(copy, status)
        assert view["status"] == "processing"
        assert privacy.pending("check_copy", "contact") == copy
        desk.refuse(OWNER, "reply", 409, "PRIVACY_WORK_PENDING")
        assert privacy.case()["customer_result"] is None
    assert privacy.observe(copy, "confirmed")["status"] == "reply_ready"
    case = privacy.answered()
    assert case["customer_result"] == {"outcome": "limited", "items": [
        {"category": "contact", "action": "deletion_preview", "reason": "schedule_pending"},
        {"category": "contract", "action": "retain", "reason": "preservation_required"},
    ]}
    assert "restricted" not in json.dumps(case)
    checked = next(row for row in desk.read()["operations"] if row["operation_id"] == str(copy))
    assert [row["status"] for row in checked["observations"]] == ["unknown", "failed", "confirmed"]


class Vendor:
    def __init__(self, sources, desk):
        self.source = sources.vendor
        self.uid = self.source.source.engagement_id
        sources.grant(CONTRACT, self.uid, "eligible", "approve", "begin_exit", "check_exit")
        sources.grant(CHECKER, self.uid, "view", "approve")
        self.desk = desk(VENDOR, self.uid, CONTRACT)

    def submit(self):
        return self.desk.act(CONTRACT, "submit", scope_digest=self.source.source.digest)

    def approve(self):
        return self.desk.act(CHECKER, "approve", **self.desk.read()["target"])

    def eligible(self, target):
        return self.desk.read(CONTRACT, "/eligible", **target)["eligible"]

    def settle(self, item, outcome):
        operation = UUID(item["operation_id"])
        proven = outcome in ("returned", "deleted", "revoked")
        self.source.receipts[operation] = ExitReceipt(TENANT, self.uid, operation, item["digest"], item["kind"],
                                                      item["item"], outcome, uuid4() if proven else None, utc_now())


@pytest.fixture
def vendor(sources, desk):
    return Vendor(sources, desk)


def remaining(view, kind=None):
    return [(row["kind"], row["item"]) for row in view["remaining"] if kind in (None, row["kind"])]


def test_f_n01_a_wider_scope_is_reassessed_and_exit_covers_every_approved_version(vendor):
    desk = vendor.desk
    for who in (OUTSIDER, OWNER):
        desk.refuse(who, "submit", 403, "VENDOR_ACCESS_DENIED", scope_digest=vendor.source.source.digest)
    view = vendor.submit()
    first = view["target"]
    assert view["status"] == "review" and not vendor.eligible(first)
    desk.refuse(CONTRACT, "approve", 403, "VENDOR_INDEPENDENT_APPROVAL_REQUIRED", **first)
    assert vendor.approve()["status"] == "approved" and vendor.eligible(first)

    vendor.source.source = replace(vendor.source.source, version=2, contract_version_id=uuid4(), cost="1500.00",
                                   data_classes=("demo_metrics", "demo_contacts"))
    vendor.source.evaluate()
    assert desk.read()["status"] == "review_required" and not vendor.eligible(first)
    second = vendor.submit()["target"]
    assert not vendor.eligible(second)
    vendor.approve()
    assert vendor.eligible(second) and not vendor.eligible(first)

    view = desk.act(CONTRACT, "begin_exit")
    assert view["status"] == "exiting" and not vendor.eligible(second)
    assert sorted(remaining(view)) == [("access", "demo_read")] * 2 + [
        ("data", "demo_contacts"), ("data", "demo_metrics"), ("data", "demo_metrics"),
    ]
    for item in view["remaining"]:
        vendor.settle(item, "revoked" if item["kind"] == "access" else "deleted")
    view = desk.act(CONTRACT, "check_exit")
    assert view["status"] == "exited" and not view["remaining"] and not vendor.eligible(second)
    assert all(row["evidence_id"] for row in view["obligations"])


def test_f_e01_insufficient_terms_block_access_until_a_new_assessment_is_approved(vendor):
    desk = vendor.desk
    vendor.source.evaluate(exit=None, data_use=False)
    view = vendor.submit()
    refused = view["target"], view["assessment"]
    assert view["status"] == "pending" and view["missing"] == ["data_use", "exit"]
    desk.refuse(CHECKER, "approve", 409, "VENDOR_TERMS_INSUFFICIENT", **view["target"])
    desk.refuse(CONTRACT, "begin_exit", 409, "VENDOR_NO_APPROVED_SCOPE")
    assert not vendor.eligible(view["target"])

    vendor.source.evaluate()
    assert not vendor.eligible(view["target"])
    view = vendor.submit()
    assert view["status"] == "review" and view["missing"] == [] and not vendor.eligible(view["target"])
    vendor.approve()
    assert vendor.eligible(view["target"]) and not vendor.eligible(refused[0])
    # Read only. The first assessment is kept, although no route returns it.
    kept = desk.store.aggregate(TENANT, "vendor_engagement", vendor.uid).state["revisions"][0]
    assert (kept["target"], kept["assessment"], kept["approval"]) == (*refused, None)


def test_f_e02_exit_stays_open_while_any_deletion_or_revocation_is_unproven(vendor):
    desk = vendor.desk
    target = vendor.submit()["target"]
    vendor.approve()
    view = desk.act(CONTRACT, "begin_exit")
    data, access = (next(row for row in view["remaining"] if row["kind"] == kind) for kind in ("data", "access"))
    vendor.source.receipts[UUID(access["operation_id"])] = TimeoutError()
    view = desk.act(CONTRACT, "check_exit")
    assert view["status"] == "exiting" and len(view["remaining"]) == 2
    # Stopping the payment proves neither the deletion nor the revocation.
    vendor.settle(data, "payment_stopped")
    vendor.settle(access, "revoked")
    view = desk.act(CONTRACT, "check_exit")
    assert view["status"] == "exiting" and remaining(view) == [("data", "demo_metrics")]
    assert not vendor.eligible(target)
    desk.refuse(CONTRACT, "submit", 409, "VENDOR_EXIT_LOCKED", scope_digest=vendor.source.source.digest)
    vendor.settle(data, "deleted")
    view = desk.act(CONTRACT, "check_exit")
    assert view["status"] == "exited" and view["allowed_actions"] == []
    outcomes = {row["kind"]: [seen["outcome"] for seen in row["observations"]] for row in view["obligations"]}
    assert outcomes == {"data": ["unknown", "payment_stopped", "deleted"], "access": ["unknown", "revoked"]}


# ---- UC-21-G ----------------------------------------------------------------


def drilled(capsys, *args, code=0):
    assert drill.main(list(args)) == code
    return json.loads(capsys.readouterr().out)


def test_g_n01_restored_copies_match_and_keep_permissions_without_publishing_again(capsys):
    report = drilled(capsys)
    before = report["before"]
    assert report["status"] == "passed" and before == report["restored"] == report["after_replay"]
    assert before["published"] == before["fake_publish_calls"] == report["duplicate_inbox"] == 4
    assert report["rejections"] == {
        "wrong_owner": 403, "wrong_tenant": 404, "revoked_role": 403, "changed_body": 409, "stale_version": 412,
    }
    assert report["recovery_point_utc"] and report["restore_and_verify_ms"] > 0

    people = drilled(capsys, "--source", "people")
    assert people["status"] == "passed" and people["before"] == people["restored"]
    assert people["before_revoke"]["can_recover_signature"] and people["commands_added"] == 0
    # A permission revoked before the backup is still revoked in the restored copy.
    authority = people["restored"]["authority"]
    assert authority["signing_denial"] == "PEOPLE_ROLE_OUT_OF_SCOPE" and not authority["can_recover_signature"]


def test_g_e01_a_damaged_batch_is_named_and_another_recovery_point_is_verified(archive, tmp_path, capsys):
    for source in ("m10", "people"):
        for fault, name in (("corrupt-db", 0), ("missing-evidence", 1)):
            report = drilled(capsys, "--source", source, "--fault", fault, code=1)
            assert (report["status"], report["source"], report["fault"]) == ("failed", source, fault)
            assert report["reason"] == f"{fault.split('-')[0]}:{drill.SOURCES[source][name]}"
            assert "restored" not in report

    damaged, target, trusted, bus, baseline, _ = archive
    second, fresh = tmp_path / "second-backup", tmp_path / "second-restore"
    second.mkdir()
    fresh.mkdir()
    point = drill._backup(tmp_path / "source", second)
    drill._damage(damaged, "corrupt-db")
    with pytest.raises(drill.DrillError, match="corrupt:crm.sqlite3"):
        drill._restore(damaged, target, trusted)
    # The second batch cannot be passed off as the first one.
    service, asset = drill._restore(second, fresh, point)
    assert drill._measure(service.repository.snapshot(), asset, bus) == baseline
    assert (damaged / drill.DATABASE).read_bytes() == b"damaged"
    with pytest.raises(drill.DrillError, match="corrupt:crm.sqlite3"):
        drill._restore(damaged, target, trusted)


# The M09 fixture seeds publication rows without their upstream parents (_seed_upstream), so
# exactly these keys cannot be rebuilt from its dump. Any other restore error is a failure.
UNSEEDED = {
    "publication_tenant_id_recommendation_version_id_fkey", "publication_tenant_id_signature_id_fkey",
    "recipient_tenant_id_entitlement_id_fkey", "recipient_tenant_id_snapshot_id_fkey",
}


def copied(pg):
    """pg_dump of the disposable M09 database, restored into an empty second one."""
    tools = m09.binaries()
    image = subprocess.run([tools / "pg_dump", "--format=custom", "--dbname", pg.superuser_dsn],
                           capture_output=True, check=True).stdout
    name = "restored_" + uuid4().hex
    pg.db.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
    result = subprocess.run([tools / "pg_restore", "--dbname", make_conninfo(pg.superuser_dsn, dbname=name)],
                            input=image, capture_output=True)
    errors = [line for line in result.stderr.decode().splitlines() if line.startswith("pg_restore: error:")]
    assert len(errors) == len(UNSEEDED), result.stderr.decode()
    assert {re.search(r'violates foreign key constraint "(.+)"$', line)[1] for line in errors} == UNSEEDED
    return make_conninfo(pg.dsn, dbname=name), make_conninfo(pg.superuser_dsn, dbname=name)


def delivery_rows(dsn):
    with psycopg.connect(dsn, row_factory=dict_row) as db:
        return {table: db.execute(sql.SQL("SELECT to_jsonb(t)::text AS row FROM {} t ORDER BY 1").format(
                    sql.Identifier("delivery", table))).fetchall()
                for table in ("message", "attempt", "dispatch_job", "receipt")}


def staff(role):
    return ActorContext(m09.TENANT, m09.OPERATOR, frozenset({role}), principal_type="staff")


@pytest.mark.parametrize("outcome", ["accepted", "timeout"])
def test_g_e02_a_restored_delivery_is_checked_with_the_provider_and_never_sent_again(pg, outcome):
    channel = FakeChannelSendPort()
    key = f"{m09.PUBLICATION_X}:{m09.RECIPIENT_A1}:legendflow"
    if outcome == "timeout":
        channel.queue(key, SendOutcome("timeout"))
    live = m09._host(pg.dsn, channel_send=channel)
    live.service(environment="test").dispatch_publication(m09.TENANT, m09.PUBLICATION_X, correlation_id=str(uuid4()))
    live.dispatch_worker(environment="test").run_once("before-backup", m09.TENANT)
    if outcome == "timeout":
        # The provider had accepted the message although the caller only saw a timeout.
        channel.seed_accepted(key, f"synthetic-{key}")

    dsn, admin = copied(pg)
    before = delivery_rows(pg.superuser_dsn)
    assert delivery_rows(admin) == before and len(before["message"]) == 1
    channel.send = Mock(side_effect=AssertionError("sent again after the restore"))
    restored = m09._host(dsn, channel_send=channel)
    service = restored.service(environment="test")
    summary = service.dispatch_publication(m09.TENANT, m09.PUBLICATION_X, correlation_id=str(uuid4()))
    assert (summary.created, summary.skipped_existing) == (0, 1)
    restored.clock.advance(30)
    restored.dispatch_worker(environment="test").run_once("after-restore", m09.TENANT)
    channel.send.assert_not_called()

    message, = service.list_deliveries(staff("delivery_operator")).data["items"]
    assert message["state"] in ("accepted", "sent")
    with psycopg.connect(admin) as db:
        assert db.execute("SELECT provider_message_ref FROM delivery.message").fetchall() == [(f"synthetic-{key}",)]
    for role in ("sales", "finance_operator"):
        with pytest.raises(ForbiddenError):
            service.list_deliveries(staff(role))
    # The source keeps its own evidence. Only the restored copy moved on.
    assert delivery_rows(pg.superuser_dsn) == before
