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
from uuid import UUID, uuid4

import httpx
import pytest

from longhao_platform import synthetic_seed
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import PlatformError, utc_now
from modules.member_portfolio.service import AGGREGATE, ANALYSIS, EVENT, POLICY_SHA256, POLICY_VERSION, REPORTING
from modules.pantheon_intake.domain import wire_time
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_decision import CASES, action, event_from, identity, post_event
from qa.test_ux_v4_member_portfolio import scenario  # noqa: F401
from qa.test_ux_v4_research import publish_decision
from test_ux5_execution_outcome_http import case  # noqa: F401

MEMBER, OTHER_MEMBER = qa.MEMBER, "member-b"
ADVISOR, SUPERVISOR = qa.ADVISOR, qa.SUPERVISOR
SHARED_SERVICE = "RESEARCH_ACCESS"
DISPATCH = "M09.dispatch"


class SpecGap(AssertionError):
    """The product does not yet do what the design requires."""


def product_gap(number, reason):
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
        self.sent = []
        adapter = self.seeder.service("M09", "channel_send")
        send = adapter.send

        def counted(channel, destination, key, content):
            self.sent.append(key)
            return send(channel, destination, key, content)

        monkeypatch.setattr(adapter, "send", counted)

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

    def publish(self, record):
        """Research, two reviews, the analyst's own signature and the automatic publication."""
        self.act(record, "take")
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

    def feed(self, actor=MEMBER):
        return {row["publication_id"] for row in self.get(actor, "/member/feed")["items"]}

    def can_read(self, report_version_id, actor=MEMBER):
        response = self.client.get(f"/api/v1/member/reports/{report_version_id}/access", headers=qa.auth(actor))
        assert response.status_code in (200, 403), response.text
        assert response.status_code == 200 or response.json()["code"] == "report_access_not_entitled"
        return response.status_code == 200

    # ---- Other services and effects

    def shared_research(self):
        """The same member also holds an independent contract for the shared research library."""
        with self.patch.context() as patch:
            patch.setattr(synthetic_seed, "SERVICE_CODE", SHARED_SERVICE)
            config = synthetic_seed.seed_configuration(self.seeder)
            contract = synthetic_seed.onboard_customer(
                self.seeder, config, MEMBER, "合成親帶會員甲", "+886900000101")
            report = synthetic_seed.publish_research(self.seeder)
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


def refused(response, status, code):
    assert (response.status_code, response.json().get("code")) == (status, code), response.text


# ---- UC-09-A ------------------------------------------------------------------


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


# ---- UC-10-C ------------------------------------------------------------------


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

    # Only a separate permission for that purpose opens it, and it still carries no self-report.
    served, provider.grant = provider.grant, replace(provider.grant, id=uuid4(), purpose=commercial)
    allowed = view()
    assert (allowed["net_profit_minor"], allowed["evidence_ref"]) == (700, original["evidence_ref"])
    assert allowed["adoption_status"] == "unknown" and allowed["report_id"] is None
    provider.grant = replace(provider.grant, revoked_at=utc_now())
    assert view()["net_profit_minor"] is None
    provider.grant = served
    assert view(purpose="service") == original
    assert reads == ["service", "service", commercial, "service"] and stored() == before
