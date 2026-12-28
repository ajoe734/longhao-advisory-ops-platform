"""UC-21-C to G, one normal and two exception cases each, from the formal entry points.

C, D, E and F run through the bootstrapped platform and its HTTP routes. G runs the drill
command, restores M09 into a second database and restarts the isolated HTTP application. All data, providers
and evidence are synthetic. Product gaps found while writing these cases are not asserted as
correct here. ux5-ops-subflow-behavior.md lists them with a runnable reproduction.
"""
import json
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
import re
import subprocess
import sys
from dataclasses import replace
from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pglast import ast, parse_plpgsql, parse_sql
from pglast.stream import RawStream

from database.tools.verify_database import GOVERNANCE_SCHEMA_SQL, ROOT as DB_ROOT, numbered_migrations
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_seed import run as seed_world
from longhao_platform.synthetic_world import SyntheticWorld, existing_world, world_for
from longhao_platform.types import Command, PlatformError
from modules.recovery import drill as drill_commands, synthetic_drill
from modules.recovery.composition import (
    GovernancePorts, compose_recovery, configure_governance, configure_isolated_drills,
)
from modules.recovery.drill_ports import Targets
from modules.recovery.drill_postgres_repository import DrillPersistenceConfig, PostgresDrillRepository
from modules.recovery.postgres_repository import PostgresConfig
import test_ux5_governance_persistence as gov_mod
from test_ux5_governance_persistence import APP, OTHER, Cases, SyntheticChain, evidence, persistent

from longhao_platform.contracts import ROOT
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY, SYNTHETIC_TENANT_ID as TENANT
from longhao_platform.types import utc_now
from modules.finance_control.ports import RefundProviderResult
from modules.legendflow_delivery.domain import ActorContext, ForbiddenError
from modules.legendflow_delivery.ports import FakeChannelSendPort, SendOutcome
from modules.recovery.privacy_ports import Receipt as PrivacyReceipt
from modules.recovery.security_incident_ports import Evidence, Receipt as IncidentReceipt
from modules.recovery.vendor_ports import ExitReceipt
from qa.test_ux_v4_recovery import platform
from scripts import recovery_drill as drill
from test_ux5_governance_composition import (
    CHECKER, CONTRACT, INCIDENT, OWNER, PRIVACY, REVIEWER, VENDOR, auth, local_state,
    post, official_config, sources,
)
from test_ux5_restore_drill import archive
from ux5_refund_case import FINANCE_CHECKER, OPERATOR, Refund, SERVICE

# The M09 PostgreSQL fixtures import their own conftest by its bare name.
with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(ROOT / "tests/modules/legendflow_delivery"))
    imports.delitem(sys.modules, "conftest", raising=False)
    import test_ux5_persistent_composition as m09
cluster, pg = m09.cluster, m09.pg

OUTSIDER = "sales"
VERIFIER = "platform-admin"  # A second person verifies the repair, not the one who contained it.


# ---- UC-21-C ----------------------------------------------------------------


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
def test_g_e02_a_restored_delivery_is_checked_with_the_provider_and_never_sent_again(pg, outcome, tmp_path, monkeypatch):
    # Both databases share the journal for this provider only. The next test
    # uses a different fake with the same synthetic publication and recipient.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    channel = FakeChannelSendPort()
    channel.send = Mock(wraps=channel.send)
    channel.lookup = Mock(wraps=channel.lookup)
    key = f"{m09.PUBLICATION_X}:{m09.RECIPIENT_A1}:legendflow"
    if outcome == "timeout":
        channel.queue(key, SendOutcome("timeout"))
    live = m09._host(pg.dsn, channel_send=channel)
    live.service(environment="test").dispatch_publication(m09.TENANT, m09.PUBLICATION_X, correlation_id=str(uuid4()))
    live.dispatch_worker(environment="test").run_once("before-backup", m09.TENANT)
    channel.send.assert_called_once()
    assert channel.send.call_args.args[2] == key
    if outcome == "timeout":
        channel.lookup.assert_called_once_with("legendflow", key)
        # The provider had accepted the message although the caller only saw a timeout.
        channel.seed_accepted(key, f"synthetic-{key}")
    else:
        channel.lookup.assert_not_called()
    channel.lookup.reset_mock()
    dsn, admin = copied(pg)
    before = delivery_rows(pg.superuser_dsn)
    assert delivery_rows(admin) == before and len(before["message"]) == 1
    channel.send.side_effect = AssertionError("sent again after the restore")
    monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    restored = m09._host(dsn, channel_send=channel)
    service = restored.service(environment="test")
    summary = service.dispatch_publication(m09.TENANT, m09.PUBLICATION_X, correlation_id=str(uuid4()))
    assert (summary.created, summary.skipped_existing) == (0, 1)
    restored.clock.advance(30)
    restored.dispatch_worker(environment="test").run_once("after-restore", m09.TENANT)
    channel.send.assert_called_once()
    if outcome == "timeout":
        channel.lookup.assert_called_once_with("legendflow", key)
    else:
        channel.lookup.assert_not_called()

    message, = service.list_deliveries(staff("delivery_operator")).data["items"]
    assert message["state"] in ("accepted", "sent")
    with psycopg.connect(admin) as db:
        assert db.execute("SELECT provider_message_ref FROM delivery.message").fetchall() == [(f"synthetic-{key}",)]
    for role in ("sales", "finance_operator"):
        with pytest.raises(ForbiddenError):
            service.list_deliveries(staff(role))
    # The source keeps its own evidence. Only the restored copy moved on.
    assert delivery_rows(pg.superuser_dsn) == before


# ---- UC-21-G isolated drill migration and restart via HTTP --------------------

PROPOSAL = DB_ROOT / "proposals/ux-v5/ops"
UP = (PROPOSAL / "drill-persistence.up.sql").read_text(encoding="utf-8")
DOWN = (PROPOSAL / "drill-persistence.down.sql").read_text(encoding="utf-8")
LEDGER = "recovery.governance_revision"
KINDS = "governance_revision_aggregate_type_check"
SCHEMA = numbered_migrations()


HANDLER, SUPERVISOR, DRILL_VERIFIER = "platform-admin", "compliance-supervisor", "finance-checker"
OTHER_TENANT = UUID(int=202628)
BASE = "/api/v1/operations/recovery-drills"


def _check_drill_version(db):
    # The registered storage job pins 16. The general module suite also runs
    # these exact cases on the hosted runner's newer native PostgreSQL.
    major = db.info.server_version // 10000
    if os.environ.get("GITHUB_JOB") == "contracts-and-documentation":
        assert major >= 16
    else:
        assert major == 16, f"expected PG 16, got {db.info.server_version}"


@pytest.fixture(scope="module")
def drill_cluster():
    # Reuse the disposable engine launcher already used by this suite. Build
    # a separate template with the numbered schema, never the M09 proposal.
    with m09._cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            _check_drill_version(db)
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            db.execute("""
                CREATE ROLE recovery_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m14;
                CREATE ROLE drill_other_test LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10;
                CREATE FUNCTION core.synthetic_prior() RETURNS text LANGUAGE sql SECURITY DEFINER
                    SET search_path=pg_catalog AS $$
                        SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                        ORDER BY created_at DESC,id DESC LIMIT 1
                    $$;
                CREATE FUNCTION core.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'synthetic fault'; END $$;
            """)
            for tenant in (TENANT, OTHER, OTHER_TENANT):
                db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, str(tenant)))
                for name in sorted({OWNER, CONTRACT, REVIEWER, CHECKER, HANDLER, SUPERVISOR, DRILL_VERIFIER, OUTSIDER}):
                    db.execute(
                        """INSERT INTO core.actor(tenant_id,id,subject_ref,actor_type,display_label)
                           VALUES (%s,%s,%s,'human','synthetic')""",
                        (tenant, PERSONAS_BY_KEY[name].id, name),
                    )
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def database(drill_cluster, capsys):
    uri, template = drill_cluster
    name = "drill_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin_root:
        admin_root.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    db_uri = make_conninfo(uri, dbname=name)
    app_dsn = make_conninfo(uri, user=APP, dbname=name)
    with psycopg.connect(db_uri, autocommit=True) as admin:
        _check_drill_version(admin)
        with capsys.disabled():
            print(f"UX5-OPS-DEV-28 PG {admin.info.server_version} template={SCHEMA[-1].name}")
        yield db_uri, app_dsn, admin


@pytest.fixture
def drill_pg(database, tmp_path):
    admin_dsn, app_dsn, admin = database
    admin.execute(UP)
    _check_drill_version(admin)
    wrong_dsn = make_conninfo(admin_dsn, user="drill_other_test")
    return admin_dsn, app_dsn, wrong_dsn, admin, tmp_path / "batches"


def _refuse(admin, script, message):
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match=message):
        admin.execute(script)
    admin.execute("ROLLBACK")


@contextmanager
def _writer(app_dsn, tenant):
    with psycopg.connect(app_dsn) as session:
        session.execute("SET LOCAL ROLE longhao_m14")
        session.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
        yield session


def _insert_revision(db, tenant, uid, version, *, attempts=(1,), action="run", links_tenant=None):
    receipt, audit, event = uuid4(), uuid4(), uuid4()
    linked = links_tenant or tenant
    state = {"attempts": [{"attempt": n} for n in attempts]}
    response = {} if action is None else {"action": action}
    with db.transaction():
        db.execute("""
            INSERT INTO core.idempotency_record
              (tenant_id,id,actor_id,operation,idempotency_key,request_sha256,expires_at)
            VALUES (%s,%s,%s,'m14.recovery_drill',%s,repeat('a',64),'infinity')
        """, (linked, receipt, PERSONAS_BY_KEY[OWNER].id, str(receipt)))
        db.execute("""
            INSERT INTO core.audit_event
              (tenant_id,id,action,resource_type,resource_id,correlation_id,outcome,classification,occurred_at,event_hash)
            VALUES (%s,%s,'m14.recovery_drill','recovery_drill',%s,%s,'success','internal',now(),repeat('a',64))
        """, (linked, audit, uid, receipt))
        db.execute("""
            INSERT INTO core.outbox
              (tenant_id,event_id,event_type,producer,aggregate_type,aggregate_id,aggregate_version,sequence_no,
               idempotency_key,classification,payload_sha256,payload,correlation_id,occurred_at,emitted_at)
            VALUES (%s,%s,'operations.recovery_drill_changed','M14','recovery_drill',%s,%s,%s,
                    %s,'internal',repeat('a',64),%s,%s,now(),now())
        """, (linked, event, uid, version, version, str(receipt), Jsonb(response), receipt))
        db.execute("""
            INSERT INTO recovery.governance_revision
              (tenant_id,aggregate_type,aggregate_id,version,state,response,receipt_id,audit_id,event_id)
            VALUES (%s,'recovery_drill',%s,%s,%s,%s,%s,%s,%s)
        """, (tenant, uid, version, Jsonb(state), Jsonb(response), receipt, audit, event))


VALID_EXPECTED_CHECKS = {
    "record_counts": "10",
    "research_versions": "a" * 64,
    "signature_evidence": "b" * 64,
    "entitlements": "{'active': 1}",
    "deliveries": "{'sent': 1}",
    "payments_paid": "100.00",
    "refunds": "{}",
    "journal_balance": "0",
}


def _insert_batch(db, tenant, *, point_id=None, batch_sha=None, stored_sha=None,
                  expected_checks=None, synthetic=True):
    pid = point_id or uuid4()
    b_sha = batch_sha or ("a" * 64)
    s_sha = stored_sha or b_sha
    checks = VALID_EXPECTED_CHECKS if expected_checks is None else expected_checks
    db.execute("""
        INSERT INTO recovery.drill_batch
          (tenant_id,point_id,label,datasets,batch_sha256,stored_sha256,expected_checks,taken_at,synthetic)
        VALUES (%s,%s,'synthetic-batch',ARRAY['M02','M07'],%s,%s,%s,now(),%s)
    """, (tenant, pid, b_sha, s_sha, Jsonb(checks), synthetic))
    return pid, b_sha


def _insert_attempt(db, tenant, uid, attempt, *, point_id=None, batch_sha=None, synthetic=True):
    pid = point_id or uuid4()
    sha = batch_sha or ("a" * 64)
    db.execute("""
        INSERT INTO recovery.drill_attempt
          (tenant_id,drill_id,attempt,point_id,batch_sha256,synthetic,started_at)
        VALUES (%s,%s,%s,%s,%s,%s,now())
    """, (tenant, uid, attempt, pid, sha, synthetic))
    return pid, sha


def test_sql_and_plpgsql_round_trip_the_0010_constraint():
    """Offline AST comparison against the official 0010 CHECK, independent of whitespace."""
    original = parse_sql((DB_ROOT / "migrations/0010_recovery_governance.sql").read_text(encoding="utf-8"))
    column, = [col for item in original if isinstance(item.stmt, ast.CreateStmt)
               for col in item.stmt.tableElts if getattr(col, "colname", None) == "aggregate_type"]
    baseline, = [RawStream()(c.raw_expr) for c in column.constraints if c.raw_expr]

    def checks(script):
        assert parse_plpgsql(script)
        return {cmd.def_.conname: RawStream()(cmd.def_.raw_expr)
                for item in parse_sql(script) if isinstance(item.stmt, ast.AlterTableStmt)
                for cmd in item.stmt.cmds if isinstance(cmd.def_, ast.Constraint)}

    up, down = checks(UP), checks(DOWN)
    assert up["expected_0010_kinds"] == baseline == down[KINDS]
    assert up[KINDS] == down["expected_drill_kinds"] != baseline


def test_prior_cases_and_receipts_survive_both_directions(database, official_config, monkeypatch):  # noqa: F811
    _, app_dsn, admin = database
    # Point test_ux5_governance_persistence.storage() to this test database's DSN.
    monkeypatch.setattr(gov_mod, "storage", lambda _root, _user=APP: PostgresConfig(app_dsn, SyntheticChain()))

    cases = Cases()
    with persistent(official_config, cases, Path("/unused")) as client:
        for root, uid, name, _, body in cases.cases:
            response = post(client, f"{root}/{uid}", auth(name), body)
            assert response.status_code == 200 and response.headers["idempotency-replayed"] == "false"
            cases.versions[uid] = 1
        before = evidence(admin)
        assert all(len(rows) == 3 for rows in before.values())

        admin.execute(UP)
        admin.execute(GOVERNANCE_SCHEMA_SQL)
        for tbl in ("recovery.drill_batch", "recovery.drill_attempt", "recovery.drill_report"):
            assert admin.execute("SELECT to_regclass(%s)", (tbl,)).fetchone()[0] is not None
        for root, uid, name, _, body in cases.cases:
            replay = post(client, f"{root}/{uid}", auth(name), body)
            assert replay.status_code == 200 and replay.headers["idempotency-replayed"] == "true"
        assert evidence(admin) == before

        admin.execute(DOWN)
        admin.execute(GOVERNANCE_SCHEMA_SQL)
        for root, uid, name, _, body in cases.cases:
            replay = post(client, f"{root}/{uid}", auth(name), body)
            assert replay.status_code == 200 and replay.headers["idempotency-replayed"] == "true"
        assert evidence(admin) == before

        for obj in ("recovery.recovery_drill_run_once", "recovery.drill_batch",
                    "recovery.drill_attempt", "recovery.drill_report"):
            assert admin.execute("SELECT to_regclass(%s)", (obj,)).fetchone() == (None,)
        with pytest.raises(psycopg.errors.CheckViolation) as error:
            _insert_revision(admin, TENANT, uuid4(), 1)
        assert error.value.diag.constraint_name == KINDS
        assert evidence(admin) == before


def test_refuse_baseline_drift_and_reinstallation(database):
    _, _, admin = database
    for change, message in (
        (f"DROP CONSTRAINT {KINDS}, ADD CONSTRAINT {KINDS} CHECK (true)", "aggregate types"),
        ("NO FORCE ROW LEVEL SECURITY", "tenant isolation"),
        ("DISABLE TRIGGER guard_revision", "linked evidence"),
        ("DISABLE TRIGGER no_truncate", "linked evidence"),
        *[(f"DROP CONSTRAINT governance_revision_tenant_id_{column}_fkey", "linked evidence")
          for column in ("receipt_id", "audit_id", "event_id")],
    ):
        _refuse(admin, UP.replace("BEGIN;", f"BEGIN; ALTER TABLE {LEDGER} {change};", 1), message)
        admin.execute(GOVERNANCE_SCHEMA_SQL)
    admin.execute(UP)
    _refuse(admin, UP, "aggregate types")
    admin.execute(DOWN)


def test_once_per_attempt_with_competing_sessions_and_downgrade_refusal(database):
    _, app_dsn, admin = database
    admin.execute(UP)
    uid = uuid4()
    barrier = Barrier(2)

    def compete(version):
        try:
            with _writer(app_dsn, TENANT) as session:
                barrier.wait(timeout=15)
                _insert_revision(session, TENANT, uid, version)
            return "stored"
        except psycopg.errors.UniqueViolation as exc:
            return exc.diag.constraint_name

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(compete, (1, 2))) == ["recovery_drill_run_once", "stored"]
    assert all(len(rows) == 1 for rows in evidence(admin).values())
    with _writer(app_dsn, TENANT) as session:
        _insert_revision(session, TENANT, uid, 3, action="verify")
        _insert_revision(session, TENANT, uid, 4, attempts=(1, 2))
    with _writer(app_dsn, OTHER) as session:
        assert session.execute(f"SELECT tenant_id FROM {LEDGER}").fetchall() == []
        _insert_revision(session, OTHER, uid, 1)
        assert session.execute(f"SELECT tenant_id FROM {LEDGER}").fetchall() == [(OTHER,)]
    before = evidence(admin)
    for invalid in ({"attempts": ()}, {"attempts": (2,)}, {"action": None}):
        with pytest.raises(psycopg.errors.CheckViolation) as error:
            _insert_revision(admin, TENANT, uuid4(), 1, **invalid)
        assert error.value.diag.constraint_name == "recovery_drill_attempt_check"
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _insert_revision(admin, TENANT, uuid4(), 1, links_tenant=OTHER)
    _refuse(admin, DOWN, "preserve existing drill evidence")
    admin.execute(GOVERNANCE_SCHEMA_SQL)
    with pytest.raises(psycopg.errors.UniqueViolation) as error:
        _insert_revision(admin, TENANT, uid, 5)
    assert error.value.diag.constraint_name == "recovery_drill_run_once"
    assert evidence(admin) == before


def test_drill_attempt_and_report_rls_immutability_and_downgrade_protection(database):
    _, app_dsn, admin = database
    admin.execute(UP)
    uid = uuid4()

    # expected_checks CHECK rejects empty, missing key, extra key, non-string value, and synthetic=false.
    with _writer(app_dsn, TENANT) as session:
        for bad_checks in (
            {},
            {k: v for k, v in VALID_EXPECTED_CHECKS.items() if k != "journal_balance"},
            {**VALID_EXPECTED_CHECKS, "extra_key": "1"},
            {**VALID_EXPECTED_CHECKS, "record_counts": 10},
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                with session.transaction():
                    _insert_batch(session, TENANT, expected_checks=bad_checks)
        with pytest.raises(psycopg.errors.CheckViolation):
            with session.transaction():
                _insert_batch(session, TENANT, synthetic=False)

    # Inserting a batch metadata row alone blocks DOWN.
    with _writer(app_dsn, TENANT) as session:
        point_id, batch_sha = _insert_batch(session, TENANT)
    _refuse(admin, DOWN, "preserve existing drill evidence")

    # Cross-tenant isolation on drill_batch.
    with _writer(app_dsn, OTHER) as session:
        assert session.execute("SELECT point_id FROM recovery.drill_batch").fetchall() == []

    # FK refuses drill_attempt without a matching drill_batch.
    with _writer(app_dsn, TENANT) as session:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insert_attempt(session, TENANT, uid, 1, point_id=uuid4(), batch_sha=batch_sha)
    with _writer(app_dsn, TENANT) as session:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            _insert_attempt(session, TENANT, uid, 1, point_id=point_id, batch_sha="b" * 64)

    # Claiming an interrupted attempt (no report, no governance_revision) blocks DOWN.
    with _writer(app_dsn, TENANT) as session:
        _insert_attempt(session, TENANT, uid, 1, point_id=point_id, batch_sha=batch_sha)

    _refuse(admin, DOWN, "preserve existing drill evidence")

    # Cross-tenant isolation on drill_attempt & non-synthetic rejection.
    with _writer(app_dsn, OTHER) as session:
        assert session.execute("SELECT drill_id FROM recovery.drill_attempt").fetchall() == []
        with pytest.raises(psycopg.errors.CheckViolation):
            _insert_attempt(session, OTHER, uid, 1, point_id=point_id, batch_sha=batch_sha, synthetic=False)

    # Composite FK binds drill_report to the exact claimed (tenant, drill, attempt, point, sha).
    with _writer(app_dsn, TENANT) as session:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            session.execute("""
                INSERT INTO recovery.drill_report
                  (tenant_id,drill_id,attempt,point_id,batch_sha256,synthetic,report)
                VALUES (%s,%s,1,%s,%s,true,%s)
            """, (TENANT, uid, point_id, "b" * 64, Jsonb({"ok": True})))

    with _writer(app_dsn, TENANT) as session:
        with pytest.raises(psycopg.errors.CheckViolation):
            session.execute("""
                INSERT INTO recovery.drill_report
                  (tenant_id,drill_id,attempt,point_id,batch_sha256,synthetic,report)
                VALUES (%s,%s,1,%s,%s,false,%s)
            """, (TENANT, uid, point_id, batch_sha, Jsonb({"ok": True})))

    with _writer(app_dsn, TENANT) as session:
        session.execute("""
            INSERT INTO recovery.drill_report
              (tenant_id,drill_id,attempt,point_id,batch_sha256,synthetic,report)
            VALUES (%s,%s,1,%s,%s,true,%s)
        """, (TENANT, uid, point_id, batch_sha, Jsonb({"ok": True})))

    # Append-only privileges: longhao_m14 cannot UPDATE or DELETE batches, attempts, or reports.
    for table in ("recovery.drill_batch", "recovery.drill_attempt", "recovery.drill_report"):
        with _writer(app_dsn, TENANT) as session:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                session.execute(f"UPDATE {table} SET batch_sha256 = repeat('c', 64)")
        with _writer(app_dsn, TENANT) as session:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                session.execute(f"DELETE FROM {table}")

    # Cross-tenant reader sees zero reports.
    with _writer(app_dsn, OTHER) as session:
        assert session.execute("SELECT drill_id FROM recovery.drill_report").fetchall() == []

    # Superuser UPDATE/DELETE also blocked by evidence mutation triggers.
    for table in ("recovery.drill_report", "recovery.drill_attempt", "recovery.drill_batch"):
        with pytest.raises(psycopg.errors.CheckViolation, match="append-only evidence"):
            admin.execute(f"DELETE FROM {table}")
    _refuse(admin, DOWN, "preserve existing drill evidence")


def _send(client, uid, who, action, *, version, key, **fields):
    return client.post(
        f"{BASE}/{uid}/actions",
        json={"action": action, **fields},
        headers={**auth(who), "If-Match": f'"{version}"', "Idempotency-Key": key},
    )


@contextmanager
def _mounted(dsn, batch_dir, *, seed=False, tenant=TENANT):
    """Mount the normal recovery router with explicitly isolated drill persistence."""
    os.environ["LONGHAO_DECISION_SQLITE_PATH"] = ":memory:"
    os.environ.pop("LONGHAO_SYNTHETIC_PEOPLE_DB", None)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    if tenant != TENANT:
        orig_auth = runtime.authenticator.authenticate
        runtime.authenticator.authenticate = lambda req: replace(orig_auth(req), tenant_id=tenant)
    world = existing_world(runtime)
    config = DrillPersistenceConfig(PostgresConfig(dsn, SyntheticChain()), Path(batch_dir))
    configure_isolated_drills(runtime, config)
    touches = []

    def forbidden(*_args, **_kwargs):
        touches.append(True)
        raise AssertionError("persistent drills must never consult runtime.store")

    for method in ("aggregate", "receipt", "execute", "record_denial"):
        setattr(runtime.store, method, forbidden)

    app = create_app(runtime)
    services = compose_recovery(runtime, world)
    source, repo = services.drills.source, services.drills.bus.store
    assert isinstance(repo, PostgresDrillRepository)
    assert not hasattr(source, "_batches")
    assert source._attempt_store is services.drills.access.authority.repository is repo
    assert services.incidents.bus is services.privacy.bus is services.vendors.bus is runtime.commands

    with TestClient(app) as client:
        if seed:
            seed_world(client, world)
            provider = world.service("M14", "refund_provider")
            provider.register("drill-payout", RefundProviderResult("confirmed", "synthetic", utc_now()))
            provider.submit("drill-payout", Decimal("1.00"), "TWD", "ref-seed")
            assert source.side_effect_counts()["payout"] == len(provider.submit_calls) > 0
        yield client, source, repo
    assert not touches


class _NoIssuer:
    def authenticate(self, request):
        raise AssertionError("composition must not issue credentials")


def _offline_config(tmp_path):
    dsn = make_conninfo(host=str(tmp_path / "absent"), dbname="unused")
    return DrillPersistenceConfig(PostgresConfig(dsn, SyntheticChain()), tmp_path / "batches")


@pytest.mark.parametrize("environment, synthetic", [("production", False), ("test", False), ("development", True)])
def test_isolated_drills_reject_non_test_or_non_synthetic_runtime(tmp_path, environment, synthetic):
    config = PlatformConfig(environment=environment, synthetic_providers=synthetic, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=None if synthetic else _NoIssuer(), discover_modules=False)
    world_for(runtime)
    persistence = _offline_config(tmp_path)
    with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
        configure_isolated_drills(runtime, persistence)
    assert not persistence.batch_dir.exists()


def test_isolated_drills_require_synthetic_issuer_and_one_explicit_binding(tmp_path, monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    config = PlatformConfig(environment="test")
    persistence = _offline_config(tmp_path)
    other = PlatformRuntime.bootstrap(config, authenticator=_NoIssuer(), discover_modules=False)
    world_for(other)
    with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
        configure_isolated_drills(other, persistence)
    runtime = PlatformRuntime.bootstrap(config)
    with pytest.raises(PlatformError, match="GOVERNANCE_PERSISTENCE_INVALID"):
        configure_isolated_drills(runtime, None)
    with monkeypatch.context() as change:
        change.setattr(runtime, "authenticator", _NoIssuer())
        with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
            configure_isolated_drills(runtime, persistence)
    with monkeypatch.context() as change:
        change.setitem(existing_world(runtime).modules["M09"].services, "channel_send", object())
        with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
            configure_isolated_drills(runtime, persistence)
    assert not persistence.batch_dir.exists()
    configure_isolated_drills(runtime, persistence)
    with pytest.raises(PlatformError, match="GOVERNANCE_RUNTIME_INVALID"):
        compose_recovery(runtime, SyntheticWorld(OTHER_TENANT))
    with pytest.raises(PlatformError, match="GOVERNANCE_ALREADY_CONFIGURED"):
        configure_governance(runtime, GovernancePorts())
    services = compose_recovery(runtime, existing_world(runtime))
    assert services.drills.source.targets(TENANT) is None
    assert services.drills.bus.store is services.drills.source._attempt_store
    assert isinstance(services.drills.bus.store, PostgresDrillRepository)
    with pytest.raises(PlatformError, match="GOVERNANCE_ALREADY_CONFIGURED"):
        configure_isolated_drills(runtime, persistence)
    assert compose_recovery(runtime, existing_world(runtime)) is services


def test_isolated_drills_missing_store_never_falls_back_to_memory(tmp_path):
    config = _offline_config(tmp_path)
    with _mounted(config.postgres.dsn, config.batch_dir) as (client, _, _):
        uid = uuid4()
        for response in (
            client.get(f"{BASE}/{uid}", headers=auth(HANDLER)),
            _send(client, uid, HANDLER, "request", version=0, key="offline-request", point_id=str(uuid4())),
        ):
            assert (response.status_code, response.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")


def _counts(admin):
    return admin.execute("""
        SELECT (SELECT count(*) FROM recovery.governance_revision WHERE aggregate_type='recovery_drill'),
               (SELECT count(*) FROM recovery.drill_batch),
               (SELECT count(*) FROM recovery.drill_attempt),
               (SELECT count(*) FROM recovery.drill_report),
               (SELECT count(*) FROM core.idempotency_record WHERE operation='m14.recovery_drill'),
               (SELECT count(*) FROM core.audit_event WHERE resource_type='recovery_drill' AND outcome='success'),
               (SELECT count(*) FROM core.outbox WHERE aggregate_type='recovery_drill')
    """).fetchone()


def _proc_interrupt_and_prepare(dsn, batch_dir):
    with _mounted(dsn, batch_dir, seed=True) as (client, source, _repo):
        point = source.points(TENANT)[1]
        before_snap = source.side_effect_snapshot()
        uid = uuid4()
        r1 = _send(client, uid, HANDLER, "request", version=0, key="p1-req-0001", point_id=str(point.point_id))
        assert r1.status_code == 200, r1.text
        digest = client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
        r2 = _send(client, uid, SUPERVISOR, "approve", version=1, key="p1-app-0001", attempt=1, digest=digest)
        assert r2.status_code == 200, r2.text
        calls = 0

        def fail_totals(_states):
            nonlocal calls
            calls += 1
            raise PlatformError(409, "DRILL_REPORT_MISSING")

        with patch.object(synthetic_drill, "_totals", side_effect=fail_totals):
            r3 = _send(client, uid, HANDLER, "run", version=2, key="p1-run-0001")
        assert (r3.status_code, r3.json()["code"]) == (409, "DRILL_REPORT_MISSING")
        assert calls == 1
        assert source.side_effect_snapshot() == before_snap
        # Return only pid and drill uid — NO batch passed across processes!
        return os.getpid(), uid


def _proc_retry_interrupted(dsn, batch_dir, uid):
    with _mounted(dsn, batch_dir) as (client, source, repo):
        before_snap = source.side_effect_snapshot()
        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(snapshot):
            nonlocal calls
            calls += 1
            return orig_totals(snapshot)

        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            same = _send(client, uid, HANDLER, "run", version=2, key="p1-run-0001")
            new = _send(client, uid, HANDLER, "run", version=2, key="p2-run-0002")
        view = client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()
        attempt = repo.get_attempt(TENANT, uid, 1)
        assert source.side_effect_snapshot() == before_snap
        return (
            os.getpid(),
            (same.status_code, same.json()["code"]),
            (new.status_code, new.json()["code"]),
            calls,
            view["status"],
            view["version"],
            attempt is not None and not attempt.outcome_known,
            repo.get_report(TENANT, uid, 1) is None,
        )


def _proc_complete_drill(dsn, batch_dir):
    with _mounted(dsn, batch_dir, seed=True) as (client, source, _repo):
        point = source.points(TENANT)[1]
        before_axes = source.side_effect_counts()
        before_snap = source.side_effect_snapshot()
        assert all(v > 0 for v in before_axes.values()), before_axes
        uid = uuid4()
        r1 = _send(client, uid, HANDLER, "request", version=0, key="g17-req-0001", point_id=str(point.point_id))
        assert r1.status_code == 200, r1.text
        digest = client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
        r2 = _send(client, uid, SUPERVISOR, "approve", version=1, key="g17-app-0001", attempt=1, digest=digest)
        assert r2.status_code == 200, r2.text
        r3 = _send(client, uid, HANDLER, "run", version=2, key="g17-run-0001")
        assert r3.status_code == 200 and r3.json()["status"] == "verifying", r3.text
        r4 = _send(client, uid, DRILL_VERIFIER, "verify", version=3, key="g17-ver-0001", accepted=True)
        assert r4.status_code == 200 and r4.json()["status"] == "verified", r4.text
        assert source.side_effect_snapshot() == before_snap
        after_axes = source.side_effect_counts()
        view = client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()
        return os.getpid(), uid, before_axes, after_axes, r3.json(), view


def _proc_replay_and_read(dsn, batch_dir, uid):
    with _mounted(dsn, batch_dir, seed=True) as (client, source, _repo):
        before_axes = source.side_effect_counts()
        assert all(value > 0 for value in before_axes.values())
        before_snap = source.side_effect_snapshot()
        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(snapshot):
            nonlocal calls
            calls += 1
            return orig_totals(snapshot)

        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            view = client.get(f"{BASE}/{uid}", headers=auth(HANDLER))
            replay = _send(client, uid, HANDLER, "run", version=2, key="g17-run-0001")
            stale = _send(client, uid, DRILL_VERIFIER, "verify", version=2, key="p2-stale-0001", accepted=True)
            unavail = _send(client, uid, HANDLER, "run", version=4, key="p2-unavail-0001")
        after_snap = source.side_effect_snapshot()
        assert after_snap == before_snap
        assert source.side_effect_counts() == before_axes
        return (
            os.getpid(),
            view.status_code,
            view.json(),
            replay.status_code,
            replay.headers.get("idempotency-replayed"),
            replay.json(),
            stale.status_code,
            unavail.status_code,
            calls,
        )


def _proc_finish_after_fault(dsn, batch_dir, uid):
    with _mounted(dsn, batch_dir) as (client, source, _repo):
        before_snap = source.side_effect_snapshot()
        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(snapshot):
            nonlocal calls
            calls += 1
            return orig_totals(snapshot)

        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            res = _send(client, uid, HANDLER, "run", version=2, key="fault-run-0001")
        assert source.side_effect_snapshot() == before_snap
        return os.getpid(), res.status_code, res.json(), calls


def _proc_run_damaged_cross_process(dsn, batch_dir, uid):
    with _mounted(dsn, batch_dir) as (client, source, _repo):
        before_snap = source.side_effect_snapshot()
        res = _send(client, uid, HANDLER, "run", version=2, key="dmg-run-0001")
        view = client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()
        assert source.side_effect_snapshot() == before_snap
        return os.getpid(), res.status_code, res.json(), view


def _spawn(fn, *args):
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        return pool.submit(fn, *args).result(timeout=120)


def test_cross_process_interruption_blocks_same_and_new_key_retries(drill_pg):
    _, app_dsn, _, admin, batch_dir = drill_pg
    pid1, uid = _spawn(_proc_interrupt_and_prepare, app_dsn, str(batch_dir))
    assert _counts(admin) == (2, 2, 1, 0, 2, 2, 2)

    pid2, same, new, calls, status, version, unknown, no_report = _spawn(
        _proc_retry_interrupted, app_dsn, str(batch_dir), uid
    )
    assert pid1 != pid2
    assert same == (409, "DRILL_REPORT_MISSING")
    assert new == (409, "DRILL_REPORT_MISSING")
    assert calls == 0
    assert (status, version) == ("approved", 2)
    assert unknown is True and no_report is True
    assert _counts(admin) == (2, 2, 1, 0, 2, 2, 2)


def test_cross_process_restart_replay_and_g17_side_effect_conservation(drill_pg):
    _, app_dsn, _, admin, batch_dir = drill_pg
    pid1, uid, before_axes, after_axes, run_body, view1 = _spawn(_proc_complete_drill, app_dsn, str(batch_dir))
    assert before_axes == after_axes
    assert view1["attempts"][-1]["target_result"] == "target_not_approved"
    assert view1["attempts"][-1]["report"]["external_effects"] == 0
    assert _counts(admin) == (4, 2, 1, 1, 4, 4, 4)

    xmin_rows = admin.execute("""
        SELECT g.xmin = a.xmin AND a.xmin = o.xmin AND o.xmin = r.xmin
        FROM recovery.governance_revision g
        JOIN core.audit_event a ON (a.tenant_id,a.id)=(g.tenant_id,g.audit_id)
        JOIN core.outbox o ON (o.tenant_id,o.event_id)=(g.tenant_id,g.event_id)
        JOIN core.idempotency_record r ON (r.tenant_id,r.id)=(g.tenant_id,g.receipt_id)
        WHERE g.tenant_id=%s AND g.aggregate_type='recovery_drill' AND g.aggregate_id=%s
    """, (TENANT, uid)).fetchall()
    assert xmin_rows == [(True,)] * 4

    pid2, v_code, view2, r_code, replayed, r_body, stale_code, unavail_code, calls = _spawn(
        _proc_replay_and_read, app_dsn, str(batch_dir), uid
    )
    assert pid1 != pid2
    assert (v_code, r_code, replayed) == (200, 200, "true")
    assert view2 == view1 and r_body == run_body
    assert (stale_code, unavail_code, calls) == (412, 409, 0)
    assert _counts(admin) == (4, 2, 1, 1, 4, 4, 4)


def test_cross_process_damaged_batch_fails_integrity_and_tampered_file_refuses_claim(drill_pg):
    _, app_dsn, _, admin, batch_dir = drill_pg
    with _mounted(app_dsn, batch_dir, seed=True) as (client, source, repo):
        damaged, sound = source.points(TENANT)
        uid = uuid4()
        assert _send(client, uid, HANDLER, "request", version=0, key="dmg-req-0001", point_id=str(damaged.point_id)).status_code == 200
        digest = client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid, SUPERVISOR, "approve", version=1, key="dmg-app-0001", attempt=1, digest=digest).status_code == 200

        uid_tamper = uuid4()
        assert _send(client, uid_tamper, HANDLER, "request", version=0, key="tmp-req-0001", point_id=str(sound.point_id)).status_code == 200
        digest_t = client.get(f"{BASE}/{uid_tamper}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid_tamper, SUPERVISOR, "approve", version=1, key="tmp-app-0001", attempt=1, digest=digest_t).status_code == 200

    # Damaged batch runs in fresh process without passing batch bytes and records batch_integrity failure.
    _, code, body, view = _spawn(_proc_run_damaged_cross_process, app_dsn, str(batch_dir), uid)
    assert code == 200 and body["status"] == "failed"
    rep = view["attempts"][-1]["report"]
    assert rep["passed"] is False
    assert [c["code"] for c in rep["checks"] if not c["passed"]] == ["batch_integrity"]

    # Tampering the stored batch file in batch_dir fails with 412 BEFORE claiming recovery.drill_attempt.
    sound_file = batch_dir / f"{TENANT}_{sound.point_id}.json"
    original = sound_file.read_bytes()
    payload = json.loads(original)
    sound_file.unlink()
    with _mounted(app_dsn, batch_dir) as (client2, _source2, repo2):
        for change in (None, {"expected": {}}, {"synthetic": False}, {"tenant_id": str(OTHER_TENANT)},
                       {"expected": {**payload["expected"], "record_counts": "999999"}}):
            if change is not None:
                sound_file.write_text(json.dumps({**payload, **change}), encoding="utf-8")
            res = _send(client2, uid_tamper, HANDLER, "run", version=2, key="tmp-run-0001")
            assert (res.status_code, res.json()["code"]) == (412, "DRILL_PLAN_CHANGED")
            assert repo2.get_attempt(TENANT, uid_tamper, 1) is None
        sound_file.write_bytes(original)
        restored = _send(client2, uid_tamper, HANDLER, "run", version=2, key="tmp-run-0001")
        assert (restored.status_code, restored.json()["status"]) == (200, "verifying")


def test_tx_failure_at_each_write_and_commit_recovers_original_report_without_rerun(drill_pg):
    _, app_dsn, _, admin, batch_dir = drill_pg
    with _mounted(app_dsn, batch_dir, seed=True) as (client, source, repo):
        point = source.points(TENANT)[1]
        uid = uuid4()
        assert _send(client, uid, HANDLER, "request", version=0, key="fault-req-0001", point_id=str(point.point_id)).status_code == 200
        digest = client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid, SUPERVISOR, "approve", version=1, key="fault-app-0001", attempt=1, digest=digest).status_code == 200

        orig_totals = synthetic_drill._totals
        calls = 0

        def count_totals(snapshot):
            nonlocal calls
            calls += 1
            return orig_totals(snapshot)

        faults = (
            ("core.audit_event", False),
            ("core.outbox", False),
            ("core.idempotency_record", False),
            ("recovery.governance_revision", False),
            ("recovery.governance_revision", True),
        )
        with patch.object(synthetic_drill, "_totals", side_effect=count_totals):
            for table, deferred in faults:
                target = sql.Identifier(*table.split("."))
                if deferred:
                    admin.execute(sql.SQL(
                        "CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON {} "
                        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()"
                    ).format(target))
                else:
                    admin.execute(sql.SQL(
                        "CREATE TRIGGER fault AFTER INSERT ON {} "
                        "FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()"
                    ).format(target))
                try:
                    res = _send(client, uid, HANDLER, "run", version=2, key="fault-run-0001")
                    assert (res.status_code, res.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE"), res.text
                    assert calls == 1
                    assert _counts(admin) == (2, 2, 1, 1, 2, 2, 2)
                    assert repo.get_report(TENANT, uid, 1) is not None
                finally:
                    admin.execute(sql.SQL("DROP TRIGGER fault ON {}").format(target))

    _, code, body, p2_calls = _spawn(_proc_finish_after_fault, app_dsn, str(batch_dir), uid)
    assert (code, body["status"], body["version"], p2_calls) == (200, "verifying", 3, 0)
    assert _counts(admin) == (3, 2, 1, 1, 3, 3, 3)


def test_authoritative_actor_disabled_and_departed_rejected_before_read_replay_and_claim(drill_pg):
    _, app_dsn, _, admin, batch_dir = drill_pg
    handler_id = PERSONAS_BY_KEY[HANDLER].id
    with _mounted(app_dsn, batch_dir, seed=True) as (client, source, repo):
        point = source.points(TENANT)[1]
        # Drill 1: completed for replay checks.
        uid_done = uuid4()
        assert _send(client, uid_done, HANDLER, "request", version=0, key="act-req-done", point_id=str(point.point_id)).status_code == 200
        d1 = client.get(f"{BASE}/{uid_done}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid_done, SUPERVISOR, "approve", version=1, key="act-app-done", attempt=1, digest=d1).status_code == 200
        assert _send(client, uid_done, HANDLER, "run", version=2, key="act-run-done").status_code == 200

        # Drill 2: approved, not yet run (must NOT be claimed when actor is disabled/departed).
        uid_pend = uuid4()
        assert _send(client, uid_pend, HANDLER, "request", version=0, key="act-req-pend", point_id=str(point.point_id)).status_code == 200
        d2 = client.get(f"{BASE}/{uid_pend}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid_pend, SUPERVISOR, "approve", version=1, key="act-app-pend", attempt=1, digest=d2).status_code == 200

        for label, sql_update in (
            ("disabled", "UPDATE core.actor SET enabled=false WHERE tenant_id=%s AND id=%s"),
            ("departed", "UPDATE core.actor SET enabled=true, departed_at=now() WHERE tenant_id=%s AND id=%s"),
        ):
            admin.execute(sql_update, (TENANT, handler_id))
            r_list = client.get(BASE, headers=auth(HANDLER))
            assert (r_list.status_code, r_list.json()["code"]) == (403, "DRILL_ACCESS_DENIED"), label
            r_view = client.get(f"{BASE}/{uid_done}", headers=auth(HANDLER))
            assert (r_view.status_code, r_view.json()["code"]) == (403, "DRILL_ACCESS_DENIED"), label
            r_replay = _send(client, uid_done, HANDLER, "run", version=2, key="act-run-done")
            assert (r_replay.status_code, r_replay.json()["code"]) == (403, "DRILL_ACCESS_DENIED"), label
            assert "idempotency-replayed" not in r_replay.headers
            r_run = _send(client, uid_pend, HANDLER, "run", version=2, key="act-run-pend")
            assert (r_run.status_code, r_run.json()["code"]) == (403, "DRILL_ACCESS_DENIED"), label
            assert repo.get_attempt(TENANT, uid_pend, 1) is None, label

            # Repository execute() itself must also refuse replay when core.actor is inactive.
            principal = PERSONAS_BY_KEY[HANDLER].principal()
            cmd = Command(drill_commands.COMMAND, drill_commands.AGGREGATE, uid_done, 2, "act-run-done", {"action": "run"})
            with repo.scope(principal, cmd):
                with pytest.raises(PlatformError, match="DRILL_ACCESS_DENIED"):
                    repo.execute(cmd, principal, producer="M14", handler=lambda *_a: None)

        # Restore active actor -> read, replay, and claim/run all work normally.
        admin.execute("UPDATE core.actor SET enabled=true, departed_at=NULL WHERE tenant_id=%s AND id=%s", (TENANT, handler_id))
        assert client.get(f"{BASE}/{uid_done}", headers=auth(HANDLER)).status_code == 200
        ok_replay = _send(client, uid_done, HANDLER, "run", version=2, key="act-run-done")
        assert ok_replay.status_code == 200 and ok_replay.headers["idempotency-replayed"] == "true"
        ok_run = _send(client, uid_pend, HANDLER, "run", version=2, key="act-run-pend")
        assert ok_run.status_code == 200 and ok_run.json()["status"] == "verifying"
        assert repo.get_attempt(TENANT, uid_pend, 1) is not None


def _approve_security_drill(client, source):
    point = source.points(TENANT)[1]
    uid = uuid4()
    request = _send(client, uid, HANDLER, "request", version=0, key="sec-req-0001", point_id=str(point.point_id))
    assert request.status_code == 200
    digest = client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
    approval = _send(client, uid, SUPERVISOR, "approve", version=1, key="sec-app-0001", attempt=1, digest=digest)
    assert approval.status_code == 200
    return uid, point


def test_security_boundaries_plan_changes_and_fail_closed(drill_pg):
    _, app_dsn, wrong_dsn, admin, batch_dir = drill_pg
    with _mounted(app_dsn, batch_dir, seed=True) as (client, source, repo):
        uid, point = _approve_security_drill(client, source)

        for who, expected in ((OUTSIDER, 403), (SUPERVISOR, 403)):
            assert _send(client, uid, who, "run", version=2, key="sec-deny-001").status_code == expected
        assert client.get(f"{BASE}/{uid}").status_code == 401
        assert _send(client, uid, HANDLER, "run", version=1, key="sec-stale-01").status_code == 412
        assert repo.get_attempt(TENANT, uid, 1) is None

        # Reused idempotency key with different payload must not claim the attempt.
        conflict = _send(client, uid, HANDLER, "run", version=2, key="sec-req-0001")
        assert conflict.status_code == 409
        assert repo.get_attempt(TENANT, uid, 1) is None

        # Plan change (targets) after approval returns 412 without claiming the attempt.
        source._approved_targets = Targets("TEST-ONLY", 60, 60)
        changed = _send(client, uid, HANDLER, "run", version=2, key="sec-run-0001")
        assert (changed.status_code, changed.json()["code"]) == (412, "DRILL_PLAN_CHANGED")
        assert repo.get_attempt(TENANT, uid, 1) is None
        source._approved_targets = None

        # Non-synthetic & wrong-tenant direct attempts are refused before touching PG.
        for bad in (replace(point, synthetic=False), replace(point, tenant_id=OTHER_TENANT)):
            with pytest.raises(PlatformError, match="DRILL_PLAN_CHANGED"):
                source.run(TENANT, uid, 1, bad)
            assert repo.get_attempt(TENANT, uid, 1) is None

    # Cross-tenant actor cannot see TENANT's drill.
    with _mounted(app_dsn, batch_dir, tenant=OTHER_TENANT) as (other_client, _, _):
        assert other_client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).status_code == 403
        assert _send(other_client, uid, HANDLER, "run", version=2, key="sec-run-0001").status_code == 403
        assert repo.get_attempt(TENANT, uid, 1) is None

    # Wrong role, privileged superuser role, and unreachable DSN all fail closed with 503.
    for bad_dsn in (wrong_dsn, admin.info.dsn, "postgresql://nobody@127.0.0.1:1/does-not-exist"):
        with _mounted(bad_dsn, batch_dir) as (bad_client, _, _):
            res = bad_client.get(f"{BASE}/{uid}", headers=auth(HANDLER))
            assert (res.status_code, res.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")

    # Losing FORCE RLS on any one drill table fails closed.
    for drifted_table in ("recovery.drill_batch", "recovery.drill_attempt", "recovery.drill_report"):
        admin.execute(f"ALTER TABLE {drifted_table} NO FORCE ROW LEVEL SECURITY")
        try:
            with _mounted(app_dsn, batch_dir) as (drifted_client, _, _):
                res = drifted_client.get(f"{BASE}/{uid}", headers=auth(HANDLER))
                assert (res.status_code, res.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")
        finally:
            admin.execute(f"ALTER TABLE {drifted_table} FORCE ROW LEVEL SECURITY")


@pytest.mark.parametrize("table", ["drill_batch", "drill_attempt", "drill_report"])
@pytest.mark.parametrize("missing", ["USING", "WITH CHECK"], ids=["missing-using", "missing-with-check"])
def test_security_boundaries_incomplete_policy_blocks_reads_and_run_until_repaired(drill_pg, table, missing):
    _, app_dsn, _, admin, batch_dir = drill_pg
    with _mounted(app_dsn, batch_dir, seed=True) as (client, source, repo):
        uid, _ = _approve_security_drill(client, source)
        before = _counts(admin)
        assert before == (2, 2, 0, 0, 2, 2, 2)
        target = sql.Identifier("recovery", table)
        using = sql.SQL("USING (tenant_id = core.current_tenant_id())")
        check = sql.SQL("WITH CHECK (tenant_id = core.current_tenant_id())")
        # Keep FORCE RLS, role, command and the other two policies intact.
        with admin.transaction():
            admin.execute(sql.SQL("DROP POLICY tenant_isolation ON {}").format(target))
            admin.execute(sql.SQL("CREATE POLICY tenant_isolation ON {} FOR ALL TO longhao_m14 {}").format(
                target, check if missing == "USING" else using))
        try:
            responses = (
                client.get(BASE, headers=auth(HANDLER)),
                client.get(f"{BASE}/{uid}", headers=auth(HANDLER)),
                _send(client, uid, HANDLER, "run", version=2, key="sec-run-0001"),
            )
            observed = [(r.status_code, r.json().get("code")) for r in responses]
            after = _counts(admin)
            assert observed == [(503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")] * 3, (observed, after)
            assert after == before
        finally:
            admin.execute(sql.SQL("ALTER POLICY tenant_isolation ON {} {} {}").format(target, using, check))

        assert repo.get_attempt(TENANT, uid, 1) is None
        assert client.get(BASE, headers=auth(HANDLER)).status_code == 200
        view = client.get(f"{BASE}/{uid}", headers=auth(HANDLER))
        assert (view.status_code, view.json()["status"], view.json()["version"]) == (200, "approved", 2)
        run = _send(client, uid, HANDLER, "run", version=2, key="sec-run-0001")
        assert (run.status_code, run.json()["status"], run.json()["version"]) == (200, "verifying", 3)
        assert run.headers["idempotency-replayed"] == "false"
        assert _counts(admin) == (3, 2, 1, 1, 3, 3, 3)


def test_concurrent_competing_run_commands(drill_pg):
    _, app_dsn, _, admin, batch_dir = drill_pg
    with _mounted(app_dsn, batch_dir, seed=True) as (left, source, _repo):
        point = source.points(TENANT)[1]
        uid = uuid4()
        assert _send(left, uid, HANDLER, "request", version=0, key="race-req-0001", point_id=str(point.point_id)).status_code == 200
        digest = left.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(left, uid, SUPERVISOR, "approve", version=1, key="race-app-0001", attempt=1, digest=digest).status_code == 200

        with _mounted(app_dsn, batch_dir) as (right, _, _):
            barrier = Barrier(2, timeout=10)

            def submit(client, key):
                barrier.wait()
                return _send(client, uid, HANDLER, "run", version=2, key=key)

            with ThreadPoolExecutor(2) as pool:
                same = list(pool.map(lambda pair: submit(*pair), ((left, "race-same-01"), (right, "race-same-01"))))
            assert [r.status_code for r in same] == [200, 200]
            assert {r.headers["idempotency-replayed"] for r in same} == {"false", "true"}
            assert same[0].json() == same[1].json()
            assert _counts(admin) == (3, 2, 1, 1, 3, 3, 3)

            uid2 = uuid4()
            assert _send(left, uid2, HANDLER, "request", version=0, key="race2-req-01", point_id=str(point.point_id)).status_code == 200
            digest2 = left.get(f"{BASE}/{uid2}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
            assert _send(left, uid2, SUPERVISOR, "approve", version=1, key="race2-app-01", attempt=1, digest=digest2).status_code == 200

            barrier2 = Barrier(2, timeout=10)

            def submit2(client, key):
                barrier2.wait()
                return _send(client, uid2, HANDLER, "run", version=2, key=key)

            with ThreadPoolExecutor(2) as pool:
                diff = list(pool.map(lambda pair: submit2(*pair), ((left, "race2-key-a1"), (right, "race2-key-b1"))))
            assert sorted(r.status_code for r in diff) == [200, 412]
            assert _counts(admin) == (6, 2, 2, 2, 6, 6, 6)


def test_claim_and_report_transaction_failures_have_distinct_retry_boundaries(drill_pg):
    _, dsn, _, admin, batch_dir = drill_pg
    with _mounted(dsn, batch_dir, seed=True) as (client, source, repo):
        uid = uuid4()
        inventory = client.get(BASE, headers=auth(HANDLER))
        assert inventory.status_code == 200
        point = inventory.json()["points"][1]
        assert _send(client, uid, HANDLER, "request", version=0, key="tx-req-1", point_id=point["point_id"]).status_code == 200
        digest = client.get(f"{BASE}/{uid}", headers=auth(HANDLER)).json()["attempts"][0]["digest"]
        assert _send(client, uid, SUPERVISOR, "approve", version=1, key="tx-app-1", attempt=1, digest=digest).status_code == 200
        before = source.side_effect_snapshot()
        with patch.object(synthetic_drill, "_totals", wraps=synthetic_drill._totals) as totals:
            for table, runs in (("drill_attempt", 0), ("drill_report", 1)):
                target = sql.Identifier("recovery", table)
                admin.execute(sql.SQL(
                    "CREATE CONSTRAINT TRIGGER fault AFTER INSERT ON {} DEFERRABLE INITIALLY DEFERRED "
                    "FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()"
                ).format(target))
                try:
                    res = _send(client, uid, HANDLER, "run", version=2, key="tx-run-1")
                    assert (res.status_code, res.json()["code"]) == (503, "GOVERNANCE_PERSISTENCE_UNAVAILABLE")
                    assert _counts(admin) == (2, 2, runs, 0, 2, 2, 2)
                    assert totals.call_count == runs
                finally:
                    admin.execute(sql.SQL("DROP TRIGGER fault ON {}").format(target))
            claimed = repo.get_attempt(TENANT, uid, 1)
            assert claimed is not None and not claimed.outcome_known
            for key in ("tx-run-1", "tx-run-2"):
                res = _send(client, uid, HANDLER, "run", version=2, key=key)
                assert (res.status_code, res.json()["code"]) == (409, "DRILL_REPORT_MISSING")
            assert totals.call_count == 1
            assert repo.get_attempt(TENANT, uid, 1) == claimed
            assert source.side_effect_snapshot() == before
