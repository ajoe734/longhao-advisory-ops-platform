"""UC-09-A to C and UC-10-A to C through the assembled application.

Business state only changes through HTTP requests, signed callbacks and the background workers. Stores
are read, never written. Holding snapshots, the statement provider, the message provider and identities
are the synthetic adapters: a test changes what the *source* answers, never the platform record of it.
The twenty cases and the tests that already covered some of them are in ux5-member-subflow-behavior.md.

A ``product_gap`` test states what the design requires and fails today. Only ``SpecGap`` counts as that
gap, so a broken setup or an unexpected pass fails the suite.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
import hmac
import json
from secrets import token_bytes
from time import sleep
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
import pytest

from longhao_platform import synthetic_seed
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import PlatformError, utc_now
from modules.contracts_entitlements import plugin as contracts_plugin
from modules.legendflow_delivery.ports import IntegrationKey, SendOutcome
from modules.member_portfolio.service import (
    AGGREGATE, ANALYSIS, EVENT, POLICY_SHA256, POLICY_VERSION, REPORTING, portfolio_ref,
)
from modules.pantheon_intake.domain import wire_time
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_decision import CASES, action, event_from, identity, post_event
from qa.test_ux_v4_member_portfolio import scenario  # noqa: F401
from qa.test_ux_v4_research import publish_decision
from tests.modules.contracts_entitlements.termination import termination_request
from tests.modules.decision.test_ux5_shared_research_support import CustomResearchSeeder, _support_payload
from test_ux5_execution_outcome_http import case  # noqa: F401

MEMBER, OTHER_MEMBER = qa.MEMBER, "member-b"
ADVISOR, SUPERVISOR = qa.ADVISOR, qa.SUPERVISOR
SHARED_SERVICE = "RESEARCH_ACCESS"
DISPATCH = "M09.dispatch"
RECEIPTS = "/api/v1/webhooks/message-receipts"


class SpecGap(AssertionError):
    """The product does not yet do what the design requires."""


def product_gap(number, reason):
    if hasattr(contracts_plugin, "MemberPortfolioEventConsumer"):
        return lambda test: test
    return pytest.mark.xfail(strict=True, raises=SpecGap, reason=f"{number} {reason}")


def required(met, actual):
    if not met:
        raise SpecGap(actual)


@pytest.fixture(autouse=True)
def decisions_in_memory(monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")


class Portfolio:
    """One member with an effective dedicated contract, and the staff who serve it."""

    def __init__(self, scenario, monkeypatch):
        self.seeder, self.runtime, self.config, self.entry = scenario
        self.client, self.world = self.seeder.client, self.seeder.world
        self.patch = monkeypatch
        self.route = qa.workspace(self.entry)
        self.sample = event_from(self.client, "member")
        self.sent, self.reply_lost = [], False
        self.provider = self.seeder.service("M09", "channel_send")
        send = self.provider.send

        def counted(channel, destination, key, content):
            self.sent.append(key)
            return SendOutcome("timeout") if self.reply_lost else send(channel, destination, key, content)

        monkeypatch.setattr(self.provider, "send", counted)
        self.receipts = IntegrationKey(f"member-{uuid4()}", self.world.tenant_id, token_bytes(32), "legendflow")
        self.seeder.service("M09", "integration_keys").register(self.receipts)

    # ---- Requests

    def post(self, actor, path, body, *, version=None, key=None):
        headers = {**qa.auth(actor), "Idempotency-Key": key or str(uuid4())}
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return self.client.post(f"/api/v1{path}", json=body, headers=headers)

    def get(self, actor, path="", *, status=200):
        response = self.client.get(f"/api/v1{path or self.route}", headers=qa.auth(actor))
        assert response.status_code == status, response.text
        return response.json()

    def view(self, actor=SUPERVISOR):
        return self.get(actor)

    def version(self):
        return self.view()["version"]

    def consent(self, *scopes, actor=MEMBER, version=None, **options):
        return self.post(actor, f"{self.route}/authorization", {
            "scopes": list(scopes), "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256,
        }, version=version or self.version(), **options)

    def source(self, **fields):
        return qa.source_for(self.seeder, self.entry, **fields)

    def bind(self, source, *, actor=SUPERVISOR, version=None, **options):
        return self.post(actor, f"{self.route}/portfolio", {
            "source_snapshot_id": str(source.id), "advisor_id": self.seeder.actor(ADVISOR),
        }, version=version or self.version(), **options)

    def refresh(self, **fields):
        """A newer snapshot from the authorized source, bound by the supervisor."""
        ok(self.bind(self.source(**{"observed_at": utc_now(), **fields})))
        return self.binding()

    def activate(self, **fields):
        ok(self.consent(ANALYSIS, REPORTING))
        ok(self.bind(self.source(**fields)))
        assert self.view()["status"] == "active"
        return self.binding()

    def change_profile(self):
        path = f"/customers/{self.entry['customer_id']}"
        current = self.seeder.call("cms-operator", "GET", path)
        self.seeder.call("cms-operator", "PATCH", path, {"display_name": "合成更新後會員甲"}, etag=current.etag)

    def terminate(self):
        path, now = f"/contracts/{self.entry['contract_id']}", wire_time(utc_now())
        version = self.get("contract-operator", path)["version"]
        request = termination_request(
            self.seeder, self.entry["customer_id"], self.entry["contract_id"],
            requested_at=now, effective_at=now, reason_code="customer_request",
            refund_evaluation_required=False,
        )
        ended = ok(self.post("contract-operator", f"{path}/termination", request, version=version))
        assert ended.json()["state"] == "terminated"

    def binding(self):
        ref = self.view()["member_portfolio_ref"]
        return ref and qa.get_binding(self.seeder, ref)

    # ---- Private decisions, from the signed intake route to the member's own report

    def event(self, binding, **changes):
        event, owner = deepcopy(self.sample), str(binding.customer_id)
        event["event_id"], event["decided_at"] = str(uuid4()), wire_time(utc_now())
        event["portfolio"].update(portfolio_ref=str(binding.member_portfolio_ref), owner_ref=owner,
                                  agent_ref=binding.agent_ref, agent_ref_version="1")
        proof = self.seeder.asset(f"decision {event['event_id']}", classification="customer_confidential",
                                  customer_id=owner)
        event["evidence"] = [{"asset_id": proof.asset_id, "sha256": proof.sha256}]
        event.update(changes)
        return event

    def receive(self, event):
        accepted = post_event(self.client, event)
        assert accepted.status_code == 202 and accepted.json()["status"] == "accepted", accepted.text
        return self.decision(accepted.json()["decision_case_id"])

    def decision(self, case_id, actor="analyst"):
        response = self.client.get(f"{CASES}/{case_id}", headers=identity(actor))
        assert response.status_code == 200, response.text
        return response

    def act(self, record, name, actor="analyst", **fields):
        return ok(action(self.client, self.decision(record.json()["id"], actor), name, actor=actor, **fields))

    def publish(self, record, shared_report=None):
        """Research, two reviews, the analyst's own signature and the automatic publication."""
        if "take" in self.decision(record.json()["id"]).json()["allowed_actions"]:
            self.act(record, "take")
        if shared_report:
            self.act(record, "link_research", report_version_id=shared_report)
        else:
            self.act(record, "supplement")
        assigned = self.act(record, "assign_research", "research-supervisor",
                            analyst_id=self.seeder.actor("analyst"))
        formal = publish_decision(self.client, self.world, assigned.json(), qa.SYNTHETIC_MEMBER_SERVICE_CODE)
        publication, = (row for row in self.get("service-agent", "/publications")["items"]
                        if row["report_version_id"] == formal["id"])
        return formal, publication

    @contextmanager
    def sending_paused(self):
        """The message worker does not run, so a published advice stays queued."""
        with self.patch.context() as patch:
            patch.setattr(self.world, "workers", [row for row in self.world.workers if row[0] != DISPATCH])
            yield

    def delivery(self, publication):
        row, = (row for row in self.get("delivery-operator", "/deliveries")["items"]
                if row["publication_id"] == publication["id"])
        return row

    def receipt(self, delivery, status, occurred_at=None):
        """The message provider signs each later stage of the original delivery."""
        body = json.dumps({
            "event_id": str(uuid4()), "delivery_id": delivery["id"], "provider_status": status,
            "provider_message_ref": delivery["provider_message_ref"], "provider_receipt_asset_id": str(uuid4()),
            "provider_occurred_at": wire_time(occurred_at or utc_now()),
        }).encode()
        stamp, nonce = str(int(utc_now().timestamp())), uuid4().hex
        material = f"{stamp}\n{nonce}\nPOST\n{RECEIPTS}\n{sha256(body).hexdigest()}".encode()
        saved = ok(self.client.post(RECEIPTS, content=body, headers={
            "X-Integration-Key-Id": self.receipts.key_id, "X-Webhook-Timestamp": stamp, "X-Webhook-Nonce": nonce,
            "X-Webhook-Signature": hmac.new(self.receipts.secret, material, sha256).hexdigest(),
            "Idempotency-Key": f"receipt:{uuid4()}", "Content-Type": "application/json",
        }))
        assert saved.json()["status"] == "accepted", saved.text

    def workspace_decision(self, record, formal, publication, binding):
        """Stand-in for the missing feed (G12): the M02 read model row, copied from the real records."""
        event = record.json()["event"]
        if self.world.service("M02", "member_portfolio_consumer") is not None:
            assert any(row["decision_id"] == event["event_id"] and row["publication_id"] == publication["id"]
                       for row in self.view(MEMBER)["decisions"])
            return f"{self.route}/decisions/{event['event_id']}"
        qa.decision_for(
            self.seeder, binding, id=UUID(event["event_id"]), decision_at=datetime.fromisoformat(event["decided_at"]),
            research_kind="supplemental", report_version_id=UUID(formal["id"]), publication_id=UUID(publication["id"]),
            published_at=datetime.fromisoformat(publication["published_at"]),
        )
        return f"{self.route}/decisions/{event['event_id']}"

    def feed(self, actor=MEMBER):
        return {row["publication_id"] for row in self.get(actor, "/member/feed")["items"]}

    def can_read(self, report_version_id, actor=MEMBER):
        response = self.client.get(f"/api/v1/member/reports/{report_version_id}/access", headers=qa.auth(actor))
        assert response.status_code in (200, 403), response.text
        assert response.status_code == 200 or response.json()["code"] == "report_access_not_entitled"
        return response.status_code == 200

    # ---- Other services and effects

    def other_member(self):
        """Another member of the same dedicated service."""
        return synthetic_seed.onboard_customer(
            self.seeder, self.config, OTHER_MEMBER, "合成親帶會員乙", "+886900000102")

    def shared_research(self, **scope):
        """The same member also holds an independent contract for the shared research library."""
        with self.patch.context() as patch:
            patch.setattr(synthetic_seed, "SERVICE_CODE", SHARED_SERVICE)
            config = synthetic_seed.seed_configuration(self.seeder)
            contract = synthetic_seed.onboard_customer(
                self.seeder, config, MEMBER, "合成親帶會員甲", "+886900000101")
            author = CustomResearchSeeder(
                self.client, self.world, support_payload=_support_payload(utc_now(), **scope),
                **({"report_type": "exit", "recommendation_action": "exit"} if scope.get("direction") == "short" else {}),
            )
            report = synthetic_seed.publish_research(author)
        assert contract["customer_id"] == self.entry["customer_id"]
        return contract["contract_id"], report["report_version_id"]

    def services(self):
        rows = self.get("contract-operator", f"/customers/{self.entry['customer_id']}/entitlements")["items"]
        return {(row["contract_id"], row["service_code"]): row["state"] for row in rows}

    def saved(self):
        """The stored workspace, for reading only."""
        row = self.runtime.store.aggregate(UUID(self.world.tenant_id), AGGREGATE, UUID(self.entry["contract_id"]))
        return deepcopy(row.state) if row else None

    def footprint(self):
        modules, inbox = self.world.modules, self.seeder.service("M05", "delivery_decisions").repository.snapshot()
        workspaces = self.get(SUPERVISOR, qa.BASE)["items"]
        return Counter({
            "references": len({row["member_portfolio_ref"] for row in workspaces} - {None}),
            "bindings": len((self.saved() or {}).get("source_history", ())),
            "audits": len(self.runtime.store.audits()),
            "events": sum(row.event_type == EVENT for row in self.runtime.store.outbox()),
            "cases": len(inbox.cases),
            "publications": len(modules["M08"].repository.snapshot().publications),
            "signatures": len(modules["M07"].repository.snapshot().signatures),
            "deliveries": len(modules["M09"].repository.snapshot().deliveries),
            "sent": len(self.sent),
            "follow_ups": (len(modules["M10"].repository.snapshot().opportunities)
                           + len(modules["M10"].repository.snapshot().work_items)
                           + len(modules["M13"].repository.snapshot().cases)),
        })

    @contextmanager
    def adds(self, **expected):
        """The block adds exactly these rows and nothing else."""
        before = self.footprint()
        yield
        after = self.footprint()
        assert {name: after[name] - before[name] for name in after if after[name] != before[name]} == expected


@pytest.fixture
def portfolio(decisions_in_memory, scenario, monkeypatch):  # noqa: F811
    return Portfolio(scenario, monkeypatch)


def ok(response):
    assert response.status_code in (200, 201, 202), response.text
    return response


def entry_of(code):
    """The event fields of a new position, for the instrument the shared research covers."""
    instrument = {"market": "TWSE", "instrument_code": code}
    return {"instrument": instrument, "after": [{"instrument": instrument, "weight_pct": "8"}]}


def refused(response, status, code):
    assert (response.status_code, response.json().get("code")) == (status, code), response.text


# ---- UC-09-A ------------------------------------------------------------------


def test_uc09_a_n01_one_reference_receives_decisions_and_an_analyst_still_has_to_act(portfolio):
    p = portfolio
    start = p.view()
    assert (start["status"], start["member_portfolio_ref"]) == ("authorization_required", None)
    for actor in ("sales", "analyst"):
        p.get(actor, p.route, status=403)
    with p.adds(audits=1, events=1):
        ok(p.consent(ANALYSIS, REPORTING))
    assert p.view()["status"] == "source_required"
    source = p.source()
    unqualified = {"source_snapshot_id": str(source.id), "advisor_id": p.seeder.actor("analyst")}
    refused(p.post(SUPERVISOR, f"{p.route}/portfolio", unqualified, version=p.version()),
            422, "MEMBER_ADVISOR_NOT_AUTHORIZED")
    with p.adds(references=1, bindings=1, audits=1, events=1):
        ok(p.bind(source))
    assert [(str(row.actor_id), row.action) for row in p.runtime.store.audits()] == [
        (p.seeder.actor(MEMBER), "set_member_portfolio_authorization"),
        (p.seeder.actor(SUPERVISOR), "bind_member_portfolio_source"),
    ]

    # The reference belongs to this member, this contract and this advisor.
    binding, shown = p.binding(), p.view(ADVISOR)
    assert shown["status"] == "active" and shown["portfolio"]["source_as_of"] == wire_time(source.observed_at)
    assert (str(binding.member_id), str(binding.contract_id), str(binding.customer_id)) == (
        p.seeder.actor(MEMBER), p.entry["contract_id"], p.entry["customer_id"])
    p.get(qa.OTHER_ADVISOR, p.route, status=404)

    # A decision only opens a case. Nothing is signed, published or sent before the analyst works on it.
    with p.adds(cases=1):
        record = p.receive(p.event(binding))
        assert record.json()["state"] == "received"
        refused(action(p.client, record, "take", actor="sales"), 403, "DECISION_ACCESS_DENIED")
        assert p.act(record, "take").json()["state"] == "opened"


def test_uc09_a_e01_without_consent_nothing_starts_and_the_same_contract_continues_after_it(portfolio):
    p = portfolio
    source, services = p.source(), p.services()
    claimed = SimpleNamespace(
        member_portfolio_ref=portfolio_ref(UUID(p.world.tenant_id), UUID(p.entry["contract_id"])),
        customer_id=p.entry["customer_id"], agent_ref=source.agent_ref,
    )
    with p.adds():
        refused(p.bind(source), 409, "MEMBER_AUTHORIZATION_REQUIRED")
        # Nobody can consent for the member.
        refused(p.consent(ANALYSIS, actor=SUPERVISOR), 403, "MEMBER_ACTION_FORBIDDEN")
        refused(p.consent(ANALYSIS, actor=OTHER_MEMBER), 404, "MEMBER_WORKSPACE_NOT_FOUND")
        refused(post_event(p.client, p.event(claimed)), 409, "DECISION_MEMBER_BINDING_MISSING")
    assert p.view()["status"] == "authorization_required"
    assert p.services() == services == {(p.entry["contract_id"], qa.SYNTHETIC_MEMBER_SERVICE_CODE): "active"}

    with p.adds(references=1, bindings=1, audits=2, events=2):
        ok(p.consent(ANALYSIS))
        ok(p.bind(source))
    assert p.view()["status"] == "active" and p.binding().member_portfolio_ref == claimed.member_portfolio_ref
    with p.adds(cases=1):
        p.receive(p.event(p.binding()))


@pytest.mark.parametrize("arrived", [True, False], ids=["created_but_the_reply_was_lost", "never_arrived"])
def test_uc09_a_e02_a_lost_reply_is_settled_by_the_original_request(portfolio, arrived):
    p = portfolio
    ok(p.consent(ANALYSIS, REPORTING))
    source, version, key = p.source(), p.version(), "bind-lost-reply-001"
    request = p.client.request

    def lost(*args, **kwargs):
        p.client.request = request
        if arrived:
            ok(request(*args, **kwargs))
        raise httpx.ReadTimeout("the reply never came back")

    created = {"references": 1, "bindings": 1, "audits": 1, "events": 1}
    with p.adds(**(created if arrived else {})):
        p.client.request = lost
        with pytest.raises(httpx.ReadTimeout):
            p.bind(source, version=version, key=key)

    # Only the original request settles it. It is created now, or answered from its own receipt.
    with p.adds(**({} if arrived else created)):
        settled = ok(p.bind(source, version=version, key=key))
    assert settled.headers["Idempotency-Replayed"] == str(arrived).lower()
    binding = p.binding()
    assert p.view()["portfolio"]["source_snapshot_id"] == str(source.id) == str(binding.source_snapshot_id)

    with p.adds():
        assert ok(p.bind(source, version=version, key=key)).json() == settled.json()
        # A blind second attempt, changed content under the same key, or another role creates nothing.
        refused(p.bind(source, version=version), 412, "STALE_AGGREGATE_VERSION")
        refused(p.bind(p.source(), version=version, key=key), 409, "IDEMPOTENCY_PAYLOAD_CONFLICT")
        for actor in (ADVISOR, MEMBER, "contract-operator"):
            refused(p.bind(source, actor=actor), 403, "MEMBER_ACTION_FORBIDDEN")
        p.get(OTHER_MEMBER, p.route, status=404)
    assert p.binding() == binding
    # The one reference is the working one.
    with p.adds(cases=1):
        assert p.receive(p.event(binding)).json()["member_binding"]["customer_id"] == p.entry["customer_id"]


def test_uc09_a_n01_gap_the_contract_operator_sees_the_activation_status(portfolio):
    p = portfolio
    assert p.view()["status"] == "authorization_required"
    response = p.client.get(f"/api/v1{p.route}", headers=qa.auth("contract-operator"))
    required(response.status_code == 200, (response.status_code, response.json().get("code")))


def test_uc09_a_n01_gap_an_external_reference_belongs_to_one_member(portfolio):
    p = portfolio
    first = p.activate()
    p.entry = p.other_member()
    p.route = qa.workspace(p.entry)
    ok(p.consent(ANALYSIS, actor=OTHER_MEMBER))
    response = p.bind(p.source(agent_ref=first.agent_ref))
    second = p.binding()
    required(response.status_code == 409 and second is None,
             (response.status_code, second and (second.agent_ref, second.customer_id != first.customer_id)))


def test_uc09_a_e01_gap_a_member_can_decline_and_the_choice_is_kept(portfolio):
    p = portfolio
    response = p.consent()
    required(response.status_code == 200 and p.view(MEMBER)["authorization_history"],
             (response.status_code, response.json().get("code")))


def test_uc09_a_e02_gap_an_external_reference_request_can_be_traced(portfolio):
    p = portfolio
    ok(p.consent(ANALYSIS))
    before = p.view()
    assert (before["status"], before["member_portfolio_ref"]) == ("source_required", None)
    path = f"{p.route}/reference-requests"
    applied = p.post(SUPERVISOR, path, {"advisor_id": p.seeder.actor(ADVISOR)}, version=before["version"])
    original = p.client.get(f"/api/v1{path}", headers=qa.auth(SUPERVISOR))
    after = p.view()
    required(applied.status_code in (200, 201, 202) and original.status_code == 200
             and after["status"] != before["status"],
             {"apply": applied.status_code, "query": original.status_code, "status": after["status"],
              "allowed_actions": after["allowed_actions"]})


# ---- UC-09-B ------------------------------------------------------------------


def test_uc09_b_n01_stale_data_stops_only_the_private_advice_and_nothing_old_returns(portfolio):
    p = portfolio
    shared_contract, shared_report = p.shared_research()
    services = p.services()
    expiring = p.source(valid_until=utc_now() + timedelta(seconds=6))
    ok(p.consent(ANALYSIS, REPORTING))
    ok(p.bind(expiring))
    old = p.binding()
    open_case = p.receive(p.event(old))
    p.act(open_case, "take")
    sleep(max(0, (expiring.valid_until - utc_now()).total_seconds()) + 0.05)

    # The member still sees which snapshot and time it was, never an empty holding or another source.
    stale = p.view(MEMBER)
    assert stale["status"] == "source_stale" and stale["decisions"] == []
    assert stale["portfolio"]["source_snapshot_id"] == str(expiring.id)
    assert stale["portfolio"]["source_valid_until"] == wire_time(expiring.valid_until)
    missed = p.event(old)
    with p.adds():
        refused(post_event(p.client, missed), 409, "DECISION_MEMBER_BINDING_MISSING")
        assert action(p.client, p.decision(open_case.json()["id"]), "supplement").status_code == 409
        refused(p.bind(p.source(), actor=ADVISOR), 403, "MEMBER_ACTION_FORBIDDEN")
    assert p.services() == services and services[shared_contract, SHARED_SERVICE] == "active"
    assert p.can_read(shared_report)

    # Newer data restores new decisions only. The missed one and the open one stay stopped.
    with p.adds(bindings=1, audits=1, events=1):
        renewed = p.refresh()
        p.world.tick()
        refused(post_event(p.client, missed), 409, "DECISION_MEMBER_BINDING_INACTIVE")
        assert action(p.client, p.decision(open_case.json()["id"]), "supplement").status_code == 409
    assert renewed.member_portfolio_ref == old.member_portfolio_ref
    history = p.view(MEMBER)["source_history"]
    assert [row["source_snapshot_id"] for row in history] == [str(expiring.id), str(renewed.source_snapshot_id)]
    assert history[0] == stale["portfolio"]
    with p.adds(cases=1):
        p.receive(p.event(renewed))


def test_uc09_b_e01_both_sources_stay_on_record_and_no_older_or_pool_source_replaces_them(portfolio):
    p = portfolio
    first = p.activate()
    reported = p.source(source_kind="member_self_report", source_ref="synthetic-member-statement-02",
                        evidence_sha256=sha256(b"different holdings").hexdigest(), observed_at=utc_now())
    ok(p.bind(reported))
    pair = [(row["source_kind"], row["source_ref"], row["source_as_of"], row["source_sha256"])
            for row in p.view(ADVISOR)["source_history"]]
    assert [row[0] for row in pair] == ["authorized_member_snapshot", "member_self_report"]
    assert pair[1][1:] == (reported.source_ref, wire_time(reported.observed_at), reported.evidence_sha256)
    assert pair[0][3] != pair[1][3]
    with p.adds():
        refused(p.bind(p.source()), 409, "MEMBER_SOURCE_OUT_OF_ORDER")
        for fields in ({"source_kind": "model_pool"}, {"customer_id": uuid4()}):
            refused(p.bind(p.source(observed_at=utc_now(), **fields)), 404, "MEMBER_SOURCE_NOT_FOUND")
        refused(p.bind(p.source(observed_at=utc_now()), actor="sales"), 403, "MEMBER_ACTION_FORBIDDEN")
        refused(post_event(p.client, p.event(first, decided_at=wire_time(first.bound_at))), 409,
                "DECISION_MEMBER_BINDING_INACTIVE")
    # The reconciled snapshot is a third record. The two earlier ones are not rewritten.
    settled = p.refresh(source_ref="synthetic-reconciled-03")
    history = p.view(ADVISOR)["source_history"]
    assert [(row["source_kind"], row["source_ref"], row["source_as_of"], row["source_sha256"])
            for row in history[:2]] == pair
    assert history[2]["source_ref"] == "synthetic-reconciled-03"
    with p.adds(cases=1):
        p.receive(p.event(settled))


def test_uc09_b_e02_fresh_data_without_a_valid_consent_stays_restricted(portfolio):
    p = portfolio
    old = p.activate()
    open_case = p.receive(p.event(old))
    p.act(open_case, "take")
    p.change_profile()
    fresh = p.source(observed_at=utc_now())
    assert p.view()["status"] == "authorization_required"
    with p.adds():
        refused(p.bind(fresh), 409, "MEMBER_AUTHORIZATION_REQUIRED")
        refused(p.consent(ANALYSIS, actor=SUPERVISOR), 403, "MEMBER_ACTION_FORBIDDEN")
        refused(post_event(p.client, p.event(old)), 409, "DECISION_MEMBER_BINDING_MISSING")

    # A new consent alone is not enough either: the fresh data still has to be confirmed.
    ok(p.consent(ANALYSIS, REPORTING))
    assert p.view()["status"] == "source_required" and p.binding() is None
    ok(p.bind(fresh))
    renewed = p.binding()
    assert p.view()["status"] == "active" and renewed.authorization_id != old.authorization_id
    with p.adds():
        assert action(p.client, p.decision(open_case.json()["id"]), "supplement").status_code == 409
    with p.adds(cases=1):
        p.receive(p.event(renewed))


def let_the_source_expire(p):
    source = p.source(valid_until=utc_now() + timedelta(seconds=3))
    ok(p.consent(ANALYSIS, REPORTING))
    ok(p.bind(source))
    record = p.receive(p.event(p.binding()))
    p.act(record, "take")
    sleep(max(0, (source.valid_until - utc_now()).total_seconds()) + 0.05)
    assert p.view()["status"] == "source_stale"
    return source, record


def test_uc09_b_n01_gap_the_advisor_still_sees_the_restricted_workspace(portfolio):
    p = portfolio
    let_the_source_expire(p)
    response = p.client.get(f"/api/v1{p.route}", headers=qa.auth(ADVISOR))
    required(response.status_code == 200 and response.json()["status"] == "source_stale",
             (response.status_code, response.json().get("code")))


def test_uc09_b_n01_gap_staff_see_which_source_expired_and_when(portfolio):
    p = portfolio
    source, _ = let_the_source_expire(p)
    view = p.view()
    required(wire_time(source.valid_until) in json.dumps(view),
             {name: view[name] for name in ("status", "portfolio", "source_history")})


def test_uc09_b_n01_gap_staff_can_ask_the_member_to_update_the_data(portfolio):
    p = portfolio
    let_the_source_expire(p)
    response = p.post(SUPERVISOR, f"{p.route}/data-requests", {"reason": "合成資料已過期"}, version=p.version())
    required(response.status_code in (200, 201, 202), (response.status_code, p.view()["allowed_actions"]))


@product_gap("G7", "來源失效後，受影響的決策沒有標示")
@pytest.mark.parametrize("cause", ["source_expired", "profile_changed"])
def test_uc09_b_n01_gap_affected_decisions_are_marked_without_an_action(portfolio, cause):
    p = portfolio
    if cause == "source_expired":
        _, record = let_the_source_expire(p)
    else:
        record = p.receive(p.event(p.activate()))
        with p.sending_paused():
            p.publish(record)
            p.change_profile()
    p.world.tick()
    assert p.binding() is None
    seen = p.decision(record.json()["id"]).json()
    required(seen["source_block"], {name: seen[name] for name in ("state", "source_block", "allowed_actions")})
    assert seen["next_step"] == ("closed" if seen["state"] in {"source_expired", "source_withdrawn", "declined"} else "query_source")
    if seen["next_step"] == "query_source":
        assert "query_source" in seen["allowed_actions"]
        assert "supplement" not in seen["allowed_actions"] and "link_research" not in seen["allowed_actions"]


def test_uc09_b_e01_gap_contradicting_sources_hold_new_advice(portfolio):
    p = portfolio
    first = p.activate()
    ok(p.bind(p.source(source_kind="member_self_report", source_ref="synthetic-member-statement-02",
                       evidence_sha256=sha256(b"different holdings").hexdigest(), observed_at=first.source_as_of)))
    history = p.view(MEMBER)["source_history"]
    assert len({row["source_as_of"] for row in history}) == 1 and len({row["source_sha256"] for row in history}) == 2
    response = post_event(p.client, p.event(first))
    required(response.status_code == 409, (p.view()["status"], response.status_code))


def test_uc09_b_e02_gap_staff_see_fresh_data_that_may_not_be_used(portfolio):
    p = portfolio
    p.activate()
    p.change_profile()
    fresh = p.source(observed_at=utc_now())
    refused(p.bind(fresh), 409, "MEMBER_AUTHORIZATION_REQUIRED")
    view = p.view()
    assert view["status"] == "authorization_required"
    required(wire_time(fresh.observed_at) in json.dumps(view),
             {name: view[name] for name in ("status", "portfolio", "source_history")})


# ---- UC-09-C ------------------------------------------------------------------


def test_uc09_c_n01_withdrawal_stops_every_private_use_and_nothing_else(portfolio):
    p = portfolio
    shared_contract, shared_report = p.shared_research()
    old = p.activate()
    delivered, first = p.publish(p.receive(p.event(old)))
    with p.sending_paused():
        waiting, second = p.publish(p.receive(p.event(old)))
        assert p.delivery(second)["state"] == "queued"
        open_case = p.receive(p.event(old))
        p.act(open_case, "take")
        assert p.can_read(delivered["id"]) and p.can_read(shared_report)
        services, kept = p.services(), p.saved()
        # Only the member decides. Staff cannot withdraw for them, or keep the data in use.
        for actor, status, code in ((SUPERVISOR, 403, "MEMBER_ACTION_FORBIDDEN"),
                                    (OTHER_MEMBER, 404, "MEMBER_WORKSPACE_NOT_FOUND")):
            with p.adds():
                refused(p.consent(actor=actor), status, code)
        with p.adds(audits=1, events=1):
            withdrawn = ok(p.consent())
    with p.adds():
        p.world.tick()
    audit = p.runtime.store.audits()[-1]
    assert (str(audit.actor_id), audit.action) == (p.seeder.actor(MEMBER), "set_member_portfolio_authorization")
    assert withdrawn.json()["version"] == p.version()

    # Every private use stops: binding, advisor view, new and open decisions, waiting and past private reports.
    def private_use_stopped():
        assert p.delivery(second)["state"] == "suppressed"
        assert not p.can_read(delivered["id"]) and not p.can_read(waiting["id"])
        assert p.feed().isdisjoint({first["id"], second["id"]})
        assert action(p.client, p.decision(open_case.json()["id"]), "supplement").status_code == 409

    assert p.binding() is None and p.view()["portfolio"] is None
    p.get(ADVISOR, p.route, status=404)
    with p.adds():
        refused(post_event(p.client, p.event(old)), 409, "DECISION_MEMBER_BINDING_MISSING")
    private_use_stopped()

    # The independent contract, the shared report and the evidence are untouched.
    assert p.services() == services and services[shared_contract, SHARED_SERVICE] == "active"
    assert p.can_read(shared_report)
    after = p.saved()
    assert after["source_history"] == kept["source_history"]
    assert after["authorizations"][:-1] == kept["authorizations"]
    since = datetime.fromisoformat(after["authorizations"][-1]["recorded_at"])
    assert after["authorizations"][-1]["scopes"] == [] and since <= utc_now()
    for publication in (first, second):
        assert p.get("service-agent", f"/publications/{publication['id']}")["state"] == "published"

    # A new consent and new data restart the service from now on. Nothing old is sent or reopened.
    ok(p.consent(ANALYSIS, REPORTING))
    assert p.view()["status"] == "source_required"
    renewed = p.refresh()
    with p.adds():
        p.world.tick()
        refused(post_event(p.client, p.event(renewed, decided_at=wire_time(since))), 409,
                "DECISION_MEMBER_BINDING_INACTIVE")
    private_use_stopped()
    assert renewed.member_portfolio_ref == old.member_portfolio_ref
    assert renewed.authorization_id != old.authorization_id
    with p.adds(cases=1):
        p.receive(p.event(renewed))


def test_uc09_c_e01_nobody_can_clear_the_evidence_from_the_workspace(portfolio):
    p = portfolio
    p.activate()
    ok(p.consent())
    kept, history = p.saved(), p.view(MEMBER)
    with p.adds():
        for actor in (MEMBER, SUPERVISOR, ADVISOR, "contract-operator", "platform-admin"):
            for path in ("", "/authorization", "/portfolio"):
                response = p.client.delete(f"/api/v1{p.route}{path}", headers=qa.auth(actor))
                assert response.status_code == 405, (actor, path, response.text)
    assert p.saved() == kept and p.view(MEMBER) == history
    assert [row["scopes"] for row in history["authorization_history"]] == [[REPORTING, ANALYSIS], []]
    assert len(history["source_history"]) == 1


def test_uc09_c_e02_consent_cannot_restart_a_terminated_service_but_a_new_contract_can(portfolio):
    p = portfolio
    old, old_route = p.activate(), p.route
    open_case = p.receive(p.event(old))
    p.terminate()
    kept = p.saved()
    assert p.view()["status"] == "service_inactive"
    with p.adds():
        refused(p.consent(ANALYSIS, REPORTING), 404, "MEMBER_WORKSPACE_NOT_FOUND")
        refused(p.bind(p.source(observed_at=utc_now())), 409, "MEMBER_SERVICE_INACTIVE")
        refused(post_event(p.client, p.event(old)), 409, "DECISION_MEMBER_BINDING_MISSING")
        assert action(p.client, p.decision(open_case.json()["id"]), "take").status_code == 409
    assert p.get(MEMBER, qa.BASE)["items"] == []

    # A new application and contract start a separate workspace with its own consent and data.
    p.entry = synthetic_seed.onboard_customer(p.seeder, p.config, MEMBER, "合成親帶會員甲", "+886900000101")
    p.route = qa.workspace(p.entry)
    fresh = p.view(MEMBER)
    assert p.route != old_route and (fresh["status"], fresh["authorization"]) == ("authorization_required", None)
    refused(p.bind(p.source()), 409, "MEMBER_AUTHORIZATION_REQUIRED")
    renewed = p.activate(observed_at=utc_now())
    assert renewed.member_portfolio_ref != old.member_portfolio_ref
    assert qa.get_binding(p.seeder, str(old.member_portfolio_ref)) is None
    assert p.get(SUPERVISOR, old_route)["status"] == "service_inactive"
    with p.adds(cases=1):
        p.receive(p.event(renewed))
        refused(post_event(p.client, p.event(old)), 409, "DECISION_MEMBER_BINDING_MISSING")
    p.entry = {**p.entry, "contract_id": str(old.contract_id)}
    assert p.saved() == kept


@product_gap("G9", "撤回後沒有交給契約人員評估剩餘服務")
def test_uc09_c_n01_gap_the_contract_side_is_asked_about_the_remaining_service(portfolio):
    p = portfolio
    p.activate()
    ok(p.consent())
    p.world.tick()
    waiting = {actor: p.get(actor, "/work-items")["items"] for actor in ("contract-operator", "contract-supervisor")}
    required(p.entry["contract_id"] in json.dumps(waiting), waiting)


@product_gap("G10", "資料權利案件沒有接上正式組裝，任何角色都不能受理")
def test_uc09_c_e01_gap_a_deletion_request_reaches_the_responsible_role(portfolio):
    p = portfolio
    p.activate()
    # Explicit deletion request is distinct from withdrawal (stop_use) and carries the real customer_id.
    del_resp = p.post(MEMBER, f"{p.route}/privacy-requests", {"kind": "delete", "reason": "會員明示申請刪除可刪歷史資料"}, version=p.version())
    assert del_resp.status_code == 200, del_resp.text
    p.world.tick()
    auth_version = p.view(MEMBER)["authorization"]["version"]
    target_id = str(uuid5(
        NAMESPACE_URL,
        f"longhao:privacy-handoff:{p.world.tenant_id}:{p.entry['contract_id']}:delete:{auth_version}:explicit_deletion_request"
        f":{p.entry['contract_id']}:privacy:{del_resp.json()['adoption_report_id']}",
    ))
    actors = (MEMBER, "service-agent", "compliance-reviewer", "compliance-supervisor", "platform-admin", "cms-operator")
    seen = {
        actor: p.post(actor, f"/operations/privacy-requests/{target_id}/actions", {"action": "receive"}, version=0)
        for actor in actors
    }
    for denied_actor in (MEMBER, "service-agent", "compliance-reviewer", "compliance-supervisor", "platform-admin"):
        assert seen[denied_actor].status_code == 403, (denied_actor, seen[denied_actor].status_code)
    required(
        seen["cms-operator"].status_code == 200,
        {actor: (row.status_code, row.json().get("code")) for actor, row in seen.items()},
    )
    detail = p.get("cms-operator", f"/operations/privacy-requests/{target_id}")
    assert detail["kind"] == "delete"
    assert p.entry["customer_id"] not in json.dumps(detail)
    stored = p.runtime.store.aggregate(UUID(p.world.tenant_id), "privacy_request", UUID(target_id))
    assert stored is not None
    assert stored.state["origin"]["subject_id"] == p.entry["customer_id"]
    assert stored.state["origin"]["kind"] == "delete"


# ---- UC-10-A ------------------------------------------------------------------


def test_uc10_a_n01_a_signed_private_advice_reaches_only_its_member(portfolio):
    p = portfolio
    _, shared_report = p.shared_research()
    p.other_member()
    before = p.feed()
    binding = p.activate()
    event = p.event(binding, **entry_of("2330"))
    record = p.receive(event)
    p.act(record, "take")
    offered, = p.decision(record.json()["id"]).json()["formal_research"]
    assert offered["report_version_id"] == shared_report
    case_url = f"{CASES}/{record.json()['id']}"
    assert p.client.get(case_url, headers=identity("analyst-2")).status_code == 404
    with p.adds(publications=1, signatures=1, deliveries=1, sent=1):
        formal, publication = p.publish(record, shared_report)
    linked = p.decision(record.json()["id"]).json()["linked_research"]
    assert linked["report_version_id"] == shared_report != formal["id"]

    # The signature covers this decision and this portfolio only.
    scope = formal["decision_scope"]
    assert (scope["event_id"], scope["portfolio_ref"]) == (event["event_id"], str(binding.member_portfolio_ref))
    assert (publication["audience"]["kind"], publication["recipient_count"]) == ("member", 1)
    delivery = p.delivery(publication)
    assert (delivery["customer_id"], delivery["state"]) == (p.entry["customer_id"], "accepted")
    assert p.can_read(formal["id"]) and p.feed() == before | {publication["id"]}
    assert not p.can_read(formal["id"], OTHER_MEMBER) and p.feed(OTHER_MEMBER) == set()
    version = f"/report-versions/{formal['id']}"
    p.get("analyst", version)
    assert p.client.get(f"/api/v1{version}", headers=qa.auth("analyst-2")).status_code in (403, 404)

    # The next decision needs its own review and signature.
    with p.adds(cases=1):
        assert p.receive(p.event(binding)).json()["state"] == "received"
        p.world.tick()


def test_uc10_a_e01_research_that_no_longer_fits_cannot_be_cited(portfolio):
    p = portfolio
    _, shared_report = p.shared_research(direction="short")
    published = p.get("service-agent", "/publications")["items"]
    binding = p.activate()
    declined, record = (p.receive(p.event(binding, **entry_of("2330"))) for _ in range(2))
    with p.adds():
        for row in (declined, record):
            p.act(row, "take")
            opened = p.decision(row.json()["id"])
            assert opened.json()["formal_research"] == []
            refused(action(p.client, opened, "link_research", report_version_id=shared_report), 409,
                    "DECISION_RESEARCH_UNAVAILABLE")
            refused(action(p.client, opened, "supplement", actor="sales"), 403, "DECISION_ACCESS_DENIED")
        # The analyst can decline the decision. It ends without a report or a message.
        assert p.act(declined, "return_to_source").json()["state"] == "returned"

    # Or new research is written, reviewed and signed, with its real later time.
    with p.adds(publications=1, signatures=1, deliveries=1, sent=1):
        formal, publication = p.publish(record)
    decided = datetime.fromisoformat(record.json()["event"]["decided_at"])
    assert decided < datetime.fromisoformat(formal["created_at"]) < datetime.fromisoformat(publication["published_at"])
    assert p.decision(record.json()["id"]).json()["event"] == record.json()["event"]
    assert formal["id"] != shared_report and p.can_read(formal["id"]) and p.can_read(shared_report)
    assert [row for row in p.get("service-agent", "/publications")["items"] if row["id"] != publication["id"]] == published


def test_uc10_a_e02_a_change_before_sending_holds_the_advice_until_new_advice_is_signed(portfolio):
    p = portfolio
    record = p.receive(p.event(p.activate()))
    with p.sending_paused():
        held, first = p.publish(record)
        assert p.delivery(first)["state"] == "queued"
        p.change_profile()
    with p.adds():
        p.world.tick()
    assert p.delivery(first)["state"] == "suppressed" and p.sent == []
    assert not p.can_read(held["id"]) and p.feed() == set()
    p.get(ADVISOR, p.route, status=404)

    # The original signature stays. New consent, data and advice need a new signature, and only that one is sent.
    ok(p.consent(ANALYSIS, REPORTING))
    renewed = p.refresh()
    with p.adds():
        p.world.tick()
    with p.adds(cases=1, publications=1, signatures=1, deliveries=1, sent=1):
        formal, second = p.publish(p.receive(p.event(renewed)))
    assert p.get("service-agent", f"/publications/{first['id']}") == first
    assert second["signature_id"] != first["signature_id"]
    assert p.delivery(first)["state"] == "suppressed" and p.feed() == {second["id"]}
    assert p.can_read(formal["id"]) and not p.can_read(held["id"])


@product_gap("G23", "分析師看不到決策依據的會員資料快照")
def test_uc10_a_n01_gap_the_analyst_sees_the_member_snapshot_behind_the_decision(portfolio):
    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    p.act(record, "take")
    seen = p.decision(record.json()["id"])
    assert seen.json()["member_binding"]["profile_version"] == binding.profile_version
    p.get("analyst", p.route, status=403)
    required(str(binding.source_snapshot_id) in seen.text, sorted(seen.json()["member_binding"]))


@product_gap("G11", "不適用的共通研究直接消失，沒有標示原因")
def test_uc10_a_e01_gap_the_analyst_sees_why_the_research_does_not_fit(portfolio):
    p = portfolio
    _, shared_report = p.shared_research(direction="short")
    record = p.receive(p.event(p.activate(), **entry_of("2330")))
    p.act(record, "take")
    seen = p.decision(record.json()["id"])
    required(shared_report in seen.text, {"formal_research": seen.json()["formal_research"]})


# ---- UC-10-B ------------------------------------------------------------------


def test_uc10_b_n01_delivery_reading_adoption_and_execution_are_separate_facts(portfolio):
    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    p.reply_lost = True
    formal, publication = p.publish(record)
    p.reply_lost = False
    unknown = p.delivery(publication)
    assert (unknown["state"], unknown["accepted_at"], len(p.sent)) == ("unknown", None, 1)
    path = f"/deliveries/{unknown['id']}/reconciliation"
    with p.adds():
        p.world.tick()
        refused(p.post(ADVISOR, path, {"reason_code": "reply_lost"}, version=unknown["version"]), 403, "forbidden")
        # The unknown reply is settled by asking about the original message. It is not sent again.
        p.provider.seed_accepted(p.sent[0], "synthetic-original-message")
        ok(p.post("delivery-operator", path, {"reason_code": "reply_lost"}, version=unknown["version"]))
    accepted = p.delivery(publication)
    assert accepted["provider_message_ref"] == "synthetic-original-message"
    assert accepted["state"] == "accepted" and accepted["accepted_at"] and accepted["delivered_at"] is None
    p.receipt(accepted, "delivered")
    delivered = p.delivery(publication)
    assert delivered["state"] == "delivered" and delivered["delivered_at"] and delivered["read_at"] is None
    p.receipt(delivered, "read")
    assert p.delivery(publication)["read_at"]

    decision = p.workspace_decision(record, formal, publication, binding)

    def known(actor=ADVISOR):
        body = p.get(actor, f"{decision}/execution-outcome")
        assert body["net_profit_minor"] is None and body["gaps"] == []
        return body["adoption_status"], body["execution_status"], body["verified_execution"]

    # Reading says nothing about adoption. Declining creates no task, and only the member can report.
    assert known() == ("unknown", "unknown", None)
    with p.adds():
        refused(p.post(ADVISOR, f"{decision}/adoption-reports", {"adoption": "adopted"}, version=p.version()),
                403, "MEMBER_ACTION_FORBIDDEN")
        refused(p.post(OTHER_MEMBER, f"{decision}/adoption-reports", {"adoption": "adopted"}, version=p.version()),
                404, "MEMBER_WORKSPACE_NOT_FOUND")
    with p.adds(audits=1, events=1):
        ok(p.post(MEMBER, f"{decision}/adoption-reports", {"adoption": "not_adopted"}, version=p.version()))
        p.world.tick()
    assert known() == ("not_adopted", "unknown", None)
    with p.adds(audits=1, events=1):
        ok(p.post(MEMBER, f"{decision}/adoption-reports",
                  {"adoption": "adopted", "executed_at": wire_time(utc_now())}, version=p.version()))
    assert known() == known(MEMBER) == ("adopted", "member_reported", None)
    assert [row["adoption"] for row in p.view(MEMBER)["adoption_reports"]] == ["not_adopted", "adopted"]


def test_uc10_b_e01_advice_addressed_to_someone_else_is_blocked_until_it_is_corrected(portfolio):
    p = portfolio
    other, binding = p.other_member(), p.activate()
    event = p.event(binding)
    wrong = deepcopy(event)
    wrong["portfolio"]["owner_ref"] = other["customer_id"]
    with p.adds():
        refused(post_event(p.client, wrong), 409, "DECISION_MEMBER_BINDING_MISMATCH")
    # The research supervisor sees it as an open exception.
    queue = p.client.get(CASES, headers=identity("research-supervisor")).json()["source_quarantine"]
    assert [(row["reason_code"], row["resolved_at"]) for row in queue if row["event_id"] == wrong["event_id"]] == [
        ("DECISION_MEMBER_BINDING_MISMATCH", None)]
    # The corrected address makes one case, one message and one reader. The link is not opened to others.
    with p.adds(cases=1, publications=1, signatures=1, deliveries=1, sent=1):
        formal, publication = p.publish(p.receive(event))
    assert p.delivery(publication)["customer_id"] == p.entry["customer_id"] != other["customer_id"]
    assert p.can_read(formal["id"]) and publication["id"] in p.feed()
    assert not p.can_read(formal["id"], OTHER_MEMBER) and p.feed(OTHER_MEMBER) == set()
    denied = [row for row in p.world.modules["M09"].repository.snapshot().audit_events
              if row.action == "request_member_report_access" and row.result == "denied"]
    assert [(row.actor_id, row.aggregate_id, row.reason_code) for row in denied] == [
        (p.seeder.actor(OTHER_MEMBER), formal["id"], "report_access_not_entitled")]


def test_uc10_b_e02_an_unread_advice_is_delivered_and_never_sent_again(portfolio):
    p = portfolio
    _, publication = p.publish(p.receive(p.event(p.activate())))
    p.receipt(p.delivery(publication), "delivered")
    unread = p.delivery(publication)
    assert (unread["state"], unread["read_at"], unread["last_error_code"]) == ("delivered", None, None)
    assert unread["allowed_actions"] == []
    p.get(ADVISOR, "/deliveries", status=403)
    with p.adds():
        for _ in range(3):
            p.world.tick()
    assert p.delivery(publication) == unread
    with p.adds():
        p.receipt(unread, "read")
    read = p.delivery(publication)
    assert read["read_at"] and read["delivered_at"] == unread["delivered_at"] and read["state"] == "delivered"
    assert read["attempt_count"] == unread["attempt_count"] == len(p.sent) == 1


@product_gap("G12", "已發布的建議沒有進入會員工作區，會員無法回報採納")
def test_uc10_b_n01_gap_a_published_advice_can_be_answered_by_its_member(portfolio):
    p = portfolio
    record = p.receive(p.event(p.activate()))
    _, publication = p.publish(record)
    assert p.feed() == {publication["id"]}
    response = p.post(MEMBER, f"{p.route}/decisions/{record.json()['event']['event_id']}/adoption-reports",
                      {"adoption": "adopted"}, version=p.version())
    required(response.status_code == 200,
             (response.status_code, response.json().get("code"), {"decisions": p.view(MEMBER)["decisions"]}))


@product_gap("G13", "負責顧問看不到送達與閱讀狀態")
def test_uc10_b_n01_gap_the_advisor_sees_the_delivery_stages(portfolio):
    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    formal, publication = p.publish(record)
    p.receipt(p.delivery(publication), "delivered")
    p.workspace_decision(record, formal, publication, binding)
    delivered_at = p.delivery(publication)["delivered_at"]
    row, = p.view(ADVISOR)["decisions"]
    assert delivered_at and row["publication_id"] == publication["id"]
    required(delivered_at in row.values(), sorted(row))
    assert row["delivery_version"] == p.delivery(publication)["version"]


@product_gap("G14", "負責顧問不能為明確的專業問題建立服務後續")
def test_uc10_b_n01_gap_the_advisor_can_open_a_follow_up(portfolio):
    p = portfolio
    p.activate()
    other = p.other_member()
    body = {"customer_id": p.entry["customer_id"], "intake_channel": "phone", "category": "research_question",
            "subject": "合成專業問題", "description": "會員詢問配置理由（合成）", "priority": "normal"}
    response = p.post(ADVISOR, "/service-cases", body)
    required(response.status_code == 201, (response.status_code, response.json().get("code")))
    case_id = response.json()["id"]
    # Second request for the same open research_question continues the SAME case (200).
    continued = p.post(ADVISOR, "/service-cases", body)
    assert continued.status_code == 200 and continued.json()["id"] == case_id
    # Assigned advisor can read back the case.
    assert p.get(ADVISOR, f"/service-cases/{case_id}")["id"] == case_id
    # Unassigned customer & non-research_question category MUST be rejected (403).
    assert p.post(ADVISOR, "/service-cases", {**body, "customer_id": other["customer_id"]}).status_code == 403
    assert p.post(ADVISOR, "/service-cases", {**body, "category": "other"}).status_code == 403


@product_gap("G15", "正式組裝沒有接上可信成交來源")
def test_uc10_b_e03_gap_a_verified_source_is_connected(portfolio):
    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    decision = p.workspace_decision(record, *p.publish(record), binding)
    ok(p.post(MEMBER, f"{decision}/adoption-reports", {"adoption": "adopted", "executed_at": wire_time(utc_now())},
              version=p.version()))
    seen = p.get(ADVISOR, f"{decision}/execution-outcome")
    assert (seen["execution_status"], seen["verified_execution"]) == ("member_reported", None)
    required(seen["unavailable"] != "no_provider", seen["unavailable"])
    from test_ux5_execution_outcome_http import Provider
    from modules.member_portfolio.ports import ExecutionTarget
    service = p.world.service("M02", "member_portfolio_service")
    published, = service._decisions(binding)
    provider = Provider(ExecutionTarget(binding, published), PERSONAS_BY_KEY[ADVISOR].principal())
    service.executions.register(provider.grant, provider.rows)
    verified = p.get(ADVISOR, f"{decision}/execution-outcome")
    assert verified["verified_execution"] is True and verified["version"] == 1
    assert p.get(MEMBER, f"{decision}/execution-outcome")["verified_execution"] is None


# ---- UC-10-C ------------------------------------------------------------------


def test_uc10_c_e01_missing_costs_withhold_the_total_until_the_source_completes_them(case):  # noqa: F811
    provider, complete = case.provider, case.provider.original

    def shown(actor=ADVISOR):
        return case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(actor))

    provider.rows = (replace(complete, period=replace(complete.period, costs_minor=None, historical_costs_complete=False,
                                                      net_external_flow_minor=None)),)
    partial = ok(shown()).json()
    assert partial["verified_execution"] is True and partial["gaps"] == ["cash_flow", "costs"]
    assert partial["net_profit_minor"] is None and partial["change_minor"] is None
    refused(shown(OTHER_MEMBER), 404, "MEMBER_WORKSPACE_NOT_FOUND")

    # The source's own correction completes the period. The same method then gives the total.
    supplement = replace(complete, version=2, evidence_sha256="b" * 64, previous_sha256=complete.evidence_sha256,
                         observed_at=complete.observed_at + timedelta(microseconds=1), correction_reason="costs supplied")
    provider.rows += (supplement,)
    provider.grant = replace(provider.grant, head_version=2, head_sha256=supplement.evidence_sha256)
    total = ok(shown()).json()
    assert (total["gaps"], total["net_profit_minor"], total["method"]) == ([], 700, partial["method"])
    assert (total["version"], total["previous_version"], total["change_minor"]) == (2, 1, None)
    assert (total["adoption_status"], total["execution_status"]) == ("adopted", "member_reported")


def test_uc10_c_e02_a_service_only_consent_never_opens_commercial_analysis(case):  # noqa: F811
    provider, service = case.provider, case.provider_service
    advisor, contract, decision = PERSONAS_BY_KEY[ADVISOR].principal(), case.binding.contract_id, case.decision.id
    commercial = "internal_business_analysis"
    reads = []
    provider.on_read = lambda: reads.append(provider.grant.purpose)

    def stored():
        store = case.runtime.store
        return store.aggregate(case.binding.tenant_id, AGGREGATE, contract), store.audits(), store.outbox()

    def view(actor=advisor, purpose=commercial):
        return service.execution_outcome_view(actor, contract, decision, purpose=purpose)

    before = stored()
    original = view(purpose="service")
    assert original["net_profit_minor"] == 700 and original["adoption_status"] == "adopted"
    assert reads == ["service"]

    # The consent covers the service only. The statement is not even read, and no figure or self-report leaks.
    denied = view()
    assert reads == ["service"]
    assert (denied["purpose"], denied["unavailable"]) == (commercial, "access_denied")
    assert (denied["adoption_status"], denied["execution_status"]) == ("unknown", "unknown")
    content = set(denied) - {"decision_id", "purpose", "unavailable", "adoption_status", "execution_status", "gaps"}
    assert denied["gaps"] == [] and all(denied[name] is None for name in content)
    for actor, purpose, code in (
        (PERSONAS_BY_KEY[MEMBER].principal(), commercial, "MEMBER_PURPOSE_FORBIDDEN"),
        (advisor, "marketing", "MEMBER_PURPOSE_FORBIDDEN"),
        (PERSONAS_BY_KEY["sales"].principal(), commercial, "MEMBER_WORKSPACE_FORBIDDEN"),
    ):
        with pytest.raises(PlatformError) as refusal:
            view(actor, purpose)
        assert (refusal.value.status, refusal.value.code) == (403, code)
    assert view(purpose="service") == original

    # Even with a provider commercial grant, without member workspace commercial consent it stays closed.
    served, provider.grant = provider.grant, replace(provider.grant, id=uuid4(), purpose=commercial)
    still_denied = view()
    assert still_denied["unavailable"] == "access_denied" and still_denied["net_profit_minor"] is None
    assert reads == ["service", "service"]

    # Only a separate member consent AND provider permission for that purpose opens it, with no self-report.
    consent_etag = case.s.call(qa.MEMBER, "GET", case.route).etag
    granted = qa.consent(case.s, case.route, consent_etag, scopes=(qa.ANALYSIS, qa.REPORTING, commercial))
    assert granted.status == 200
    # Bound the statement by actual post-consent reads, even on fast runners.
    post_start = utc_now()
    updated_binding = qa.get_binding(case.s, str(case.binding.member_portfolio_ref))
    old_rows = provider.rows
    comm_target = replace(provider.grant.target, binding=updated_binding)
    provider.grant = replace(provider.grant, target=comm_target)
    provider.rows = tuple(replace(r, target=comm_target) for r in old_rows)
    # Pre-commercial facts MUST be rejected (no retroactive commercial analysis).
    assert view()["unavailable"] == "invalid_source"
    # Fresh facts occurring AFTER commercial consent succeed without self-report.
    post_end = utc_now()
    assert post_start < post_end <= utc_now()
    post_row = replace(
        old_rows[0], target=comm_target, evidence_sha256="d" * 64, observed_at=post_end,
        fills=(replace(old_rows[0].fills[0], executed_at=post_start),),
        period=replace(old_rows[0].period, start=post_start, end=post_end),
    )
    provider.grant = replace(provider.grant, valid_from=post_start, head_sha256="d" * 64)
    provider.rows = (post_row,)
    allowed = view()
    assert (allowed["net_profit_minor"], allowed["evidence_ref"]) == (700, "d" * 64)
    assert allowed["adoption_status"] == "unknown" and allowed["report_id"] is None
    provider.grant = replace(provider.grant, revoked_at=utc_now())
    assert view()["net_profit_minor"] is None
    # Revoking commercial consent closes commercial analysis while keeping service reads working.
    revoked = qa.consent(case.s, case.route, granted.etag, scopes=(qa.ANALYSIS, qa.REPORTING))
    assert revoked.status == 200
    restored_binding = qa.get_binding(case.s, str(case.binding.member_portfolio_ref))
    restored_target = replace(served.target, binding=restored_binding)
    provider.grant = replace(provider.grant, revoked_at=None, target=restored_target)
    provider.rows = tuple(replace(r, target=restored_target) for r in old_rows)
    assert view()["unavailable"] == "access_denied"
    provider.grant = replace(served, target=restored_target)
    assert view(purpose="service") == original
    assert reads == ["service", "service", commercial, commercial, "service"] and stored() != before


def test_uc10_c_n01_gap_commercial_analysis_has_its_own_consent_and_entry(portfolio):
    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    decision = p.workspace_decision(record, *p.publish(record), binding)
    seen = p.get(ADVISOR, f"{decision}/execution-outcome?purpose=internal_business_analysis")["purpose"]
    consent = p.consent(ANALYSIS, REPORTING, "internal_business_analysis")
    required(consent.status_code == 200 and seen == "internal_business_analysis",
             (consent.status_code, consent.json().get("code"), {"purpose": seen}))


def test_uc10_c_n01_gap_the_result_shows_a_return_beside_the_model_and_pool(case):  # noqa: F811
    seen = ok(case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(ADVISOR))).json()
    assert (seen["net_profit_minor"], seen["gaps"]) == (700, [])
    missing = [word for word in ("return", "model", "pool") if not any(word in name for name in seen)]
    required(not missing, {"missing": missing, "fields": sorted(seen)})


def test_uc10_c_n01_gap_staff_can_report_a_data_discrepancy(portfolio):
    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    decision = p.workspace_decision(record, *p.publish(record), binding)
    response = p.post(ADVISOR, f"{decision}/discrepancies", {"reason": "合成重複成交"}, version=p.version())
    required(response.status_code in (200, 201, 202), (response.status_code, p.view(ADVISOR)["allowed_actions"]))


def test_uc10_c_e03_gap_the_original_figure_stays_beside_the_corrected_one(case):  # noqa: F811
    provider, first = case.provider, case.provider.original
    later = first.observed_at + timedelta(microseconds=1)

    def shown():
        return ok(case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(ADVISOR))).json()

    assert shown()["net_profit_minor"] == 700
    corrected = replace(first, version=2, evidence_sha256="b" * 64, previous_sha256=first.evidence_sha256,
                        observed_at=later, correction_reason="late cost and later period end",
                        period=replace(first.period, end=later, closing_before_costs_minor=9700))
    provider.rows = (first, corrected)
    provider.grant = replace(provider.grant, head_version=2, head_sha256=corrected.evidence_sha256)
    after = shown()
    assert (after["net_profit_minor"], after["version"], after["previous_version"]) == (-600, 2, 1)
    required(700 in after.values() or after["change_minor"] == -1300,
             {name: after[name] for name in ("net_profit_minor", "change_minor", "previous_version")})


@product_gap("G20", "經營指標沒有專屬服務的啟用、資料覆蓋與撤回落實")
def test_uc09_and_uc10_gap_the_dedicated_service_has_its_own_measures(portfolio):
    titles = [row["title"] for row in portfolio.get("platform-admin", "/analytics/metrics")["metrics"]]
    missing = [word for word in ("啟用", "資料覆蓋", "撤回") if not any(word in title for title in titles)]
    required(not missing, {"missing": missing, "titles": titles})
