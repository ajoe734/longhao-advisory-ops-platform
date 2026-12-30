"""S13.1 to S13.3 through the platform host: real M10 opportunities, M02 contracts and UC-04 applications.

Only what the company or a provider owns is synthetic: policy, plan and quote originals, decisions,
capacity readings, assessment inputs, the plan store and the delivery provider. No amount or
threshold here is company policy.

ux5-workspace-browser.mjs drives the same ``Desk`` over stdio, inside a copy that has
pricing-host.patch applied:

    python tests/modules/pricing/test_ux5_workspace_host.py assemble <new directory>
    python tests/modules/pricing/test_ux5_workspace_host.py serve [--listen]
"""
from base64 import b64encode
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import cycle
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import ROOT, PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import CommandResult, PlatformError, utc_now
from modules.pricing.assessment_service import AssessmentGrant, AssessmentSnapshot, DisclosurePolicy, SourceRef
from modules.pricing.host import (
    ApprovalBand, PricingCase, PricingSources, TermsOriginal, install_pricing, plan_id_for, quote_id_for,
)
from modules.pricing.plan_repository import PlanChange
from modules.pricing.plans import VerifiedAvailability, VerifiedDecision, _months_after
from modules.pricing.quotes import FixedTerms, VerifiedPolicy, VerifiedReceipt, VerifiedReview
from modules.pricing.repository import SQLiteQuoteRepository
from qa.test_ux_v4_compliance import CompanyAuthorityFixture
from qa.test_ux_v4_matching import TwoTenantAuthenticator
from qa.test_ux_v4_subscriptions import SubscriptionSeeder
from test_ux5_plan_versions import KINDS, TERMS as PLAN_TERMS, basis
from test_ux5_value_assessment import EVIDENCE, ORIGINAL, PROPOSAL


REPO = Path(__file__).resolve().parents[3]
PATCH = "project/ux-v5-evidence/UX5-PRICING/pricing-host.patch"
SALES, OTHER, CHECKER, OPS, ADAPTER = "sales", "sales-2", "sales-supervisor", "contract-operator", "legendflow-adapter"
MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)
# The terms UC-04 sells today for the member's own service. Only a quote with the same terms matches an application.
RENEWAL = {"relationship": "next_term", "offer_version": "ux4-fixed-standard_member-1", "tax_mapping_version": "tax-2026",
           "service_scope": "共用模型訊號與標準會員服務"}
INTERNAL = ("合成內部理由", "synthetic-band", "synthetic-policy", "draft-v3", "expected_contribution", "retention")


def principal(persona):
    return PERSONAS_BY_KEY[persona].principal()


class PlanBooks:
    """Storage stand-in. PostgresPlanRepository has its own hosted suite."""

    def __init__(self):
        self.plans, self.changes, self.receipts, self.down = {}, {}, {}, False

    @contextmanager
    def read(self, actor, plan_id):
        if self.down:
            raise PlatformError(503, "PLAN_PERSISTENCE_UNAVAILABLE", retryable=True)
        key = (str(actor.tenant_id), str(plan_id))
        yield SimpleNamespace(load=lambda version=None: self.plans.get(key),
                              history=lambda: tuple(self.changes.get(key, ())))

    def write(self, actor, cmd, apply):
        key, seen = (str(actor.tenant_id), str(cmd.aggregate_id)), (cmd.name, cmd.idempotency_key)

        def save(plan, status):
            # A control names the version it acts on, as in PostgresPlanRepository.save.
            control = next((c for c in plan.controls if c.evidence_id == cmd.payload.get("evidence_id")), None)
            last = plan.contracted(control.version_digest).snapshot if control else plan.releases[-1].snapshot
            self.plans[key] = plan
            self.changes.setdefault(key, []).append(PlanChange(
                plan.version, last.number, cmd.name, actor.actor_id, cmd.payload.get("evidence_id"), plan.updated_at))
            self.receipts[seen] = CommandResult(cmd.aggregate_id, plan.version, {
                "number": last.number, "digest": last.digest, "status": status}, (uuid4(),))
            return self.receipts[seen]

        def replay():
            return seen in self.receipts and replace(self.receipts[seen], replayed=True)

        with self.read(actor, cmd.aggregate_id) as tx:
            return apply(SimpleNamespace(load=tx.load, replay=replay, save=save))


class Provider:
    def __init__(self):
        self.sent, self.lookups, self.lost = {}, [], False
        self.attempts = []

    def send_once(self, key, customer, document):
        self.attempts.append(key)  # The worker catches exceptions. Count even a rejected duplicate.
        assert key not in self.sent
        self.sent[key] = (customer, document)
        if self.lost:
            raise TimeoutError()
        return "sent"

    def lookup(self, key):
        self.lookups.append(key)
        return "unknown" if self.lost or key not in self.sent else "sent"


class Company:
    """The company's own registers. A test files an original here, then a person acts on it over HTTP."""

    def __init__(self, tenant):
        self.tenant, self.offset = tenant, timedelta()
        self.contents, self.plan_decisions, self.plan_inbox, self.load = {}, {}, {}, {}
        self.policies, self.bands, self.cleared = {}, {}, {}
        self.terms, self.reviews, self.receipts, self.inbox = {}, {}, {}, {}
        self.assessments, self.applications, self.unreadable = {}, {}, set()

    def now(self):
        return utc_now() + self.offset

    # S13.1
    def allowed(self, actor, plan_id, operation):
        return str(actor.tenant_id) == self.tenant

    def content(self, actor, plan_id, ref):
        terms = self.contents[ref]
        kinds = [k for k in KINDS if k != "capacity" or terms.capacity_limit]
        return terms, tuple(basis(terms, k, tenant_id=self.tenant, plan_id=str(plan_id),
                                  effective_from=self.now() - DAY, valid_until=self.now() + 400 * DAY) for k in kinds)

    def decision(self, actor, plan, ref):
        return self.plan_decisions.get(ref)

    def availability(self, plan):
        release = plan.current(self.now())
        code = plan.releases[-1].snapshot.terms.service_code
        if release is None or code in self.unreadable:
            return None
        v = release.snapshot
        return VerifiedAvailability(**{
            "tenant_id": v.tenant_id, "plan_id": v.plan_id, "version_digest": v.digest, "evidence_id": str(uuid4()),
            "basis_ids": tuple(b.evidence_id for b in v.bases), "committed": 1, "overloaded": False,
            # Taken when asked, like a live system. It is always later than the request itself.
            "observed_at": self.now(), "valid_until": self.now() + MINUTE, **self.load.get(code, {})})

    # S13.3
    def fixed_terms(self, scope, ref):
        return self.terms.get(ref)

    def current_policy(self, scope, terms):
        return self.policies.get((terms.service_code, terms.offer_version))

    def band(self, tenant, terms):
        return self.bands.get(terms.service_code)

    def verified_review(self, actor, snapshot, ref):
        return self.reviews.get(ref)

    def verified_receipt(self, actor, snapshot, approval, ref):
        return self.receipts.get(ref)

    def cleared_refusals(self, case):
        return self.cleared.get(case.opportunity_id, frozenset())

    def pending_terms(self, actor, scope, snapshot):
        return tuple(self.inbox.get(("terms", scope.opportunity_id), ()))

    def pending_review(self, actor, snapshot):
        return self.inbox.get(("review", snapshot.digest))

    def application_for(self, *key):
        return self.applications.get(key)


class PlanDesk:
    def __init__(self, company):
        self.company = company
        for name in ("allowed", "content", "decision", "availability"):
            setattr(self, name, getattr(company, name))

    def pending(self, actor, plan_id, service_code, plan):
        operation, ref, role = self.company.plan_inbox.get(service_code, (None, None, None))
        return (operation, ref) if operation and role in actor.roles else None


class Assessments:
    def __init__(self, company):
        self.company = company

    def current(self, actor, case_id):
        case = self.company.assessments.get(str(case_id))
        if case is None:
            return None
        return AssessmentGrant(
            principal=actor, owner_actor_id=principal(case["owner"]).actor_id, identity_scope="scope-" + actor.subject,
            revision=case["revision"], save_allowed=True, ref=self.ref(case_id, case),
            disclosure_policy=DisclosurePolicy(
                version=1, approved=True, effective_from=EVIDENCE.as_of, valid_until=EVIDENCE.as_of + 400 * DAY))

    def ref(self, case_id, case):
        return SourceRef(tenant_id=UUID(self.company.tenant), case_id=case_id, customer_id=UUID(case["customer"]),
                         source_version=case["revision"], as_of=EVIDENCE.as_of)

    def load(self, ref):
        case = self.company.assessments[str(ref.case_id)]
        if case["state"] == "unknown":
            return None
        better = replace(PROPOSAL, retention_probability=Decimal("0.9"))
        return AssessmentSnapshot(
            ref=ref, original=ORIGINAL, proposal=PROPOSAL if case["state"] == "declining" else better,
            evidence=replace(EVIDENCE, purpose="other") if case["state"] == "restricted" else EVIDENCE,
            policy_version="draft-v3")


class ExistingApplication(SubscriptionSeeder):
    """Runs the seed's own signature, KYC, AML and company acceptance on an application that already exists."""

    def __init__(self, desk, application):
        super().__init__(desk.client, desk.world)
        self.originals = {"/customers": desk.member["customer_id"], "/applications": application}

    def call(self, persona, method, path, body=None, **options):
        if method == "POST" and path in self.originals:
            return SimpleNamespace(body={"id": self.originals[path]})
        return super().call(persona, method, path, body, **options)


class Desk:
    """One running platform and the steps people take on it."""

    def __init__(self, path, *, sources=True, admin_root=None):
        self.authority = CompanyAuthorityFixture()
        # API and DOM cases must never probe another module's concurrent admin build.
        config = PlatformConfig(environment="test", admin_root=admin_root or path.parent / "no-admin")
        self.runtime = PlatformRuntime.bootstrap(config,
                                                 authenticator=TwoTenantAuthenticator(), company_approvals=self.authority)
        self.world = existing_world(self.runtime)
        self.company = c = Company(self.world.tenant_id)
        self.path, self.books, self.provider, self.quotes = path, PlanBooks(), Provider(), SQLiteQuoteRepository(path)
        assessments = Assessments(c)
        supplied = PricingSources(
            quote_repository=self.quotes, plan_repository=self.books, quotes=c, plans=PlanDesk(c),
            assessment_authority=assessments, assessment_source=assessments, delivery=self.provider,
            application_for=c.application_for, clock=c.now) if sources else None
        # With pricing-host.patch applied, create_app is the only caller of install_pricing.
        self.formal = hasattr(PlatformRuntime, "pricing_sources")
        if self.formal:
            self.runtime.pricing_sources = supplied
        else:
            install_pricing(self.runtime, supplied)
        self.app = create_app(self.runtime)
        self.client = TestClient(self.app)
        self.seed = SubscriptionSeeder(self.client, self.world)
        self.config = synthetic_seed.seed_configuration(self.seed)
        self.member = synthetic_seed.onboard_customer(self.seed, self.config, "member-a", "合成原契約會員",
                                                      "+886900008620")

    def send(self, persona, method, path, body=None, *, version=None, key=None, prefix=""):
        headers = {"Authorization": prefix + PERSONAS_BY_KEY[persona].authorization}
        if version is not None:
            headers["If-Match"] = version if isinstance(version, str) else f'"{version}"'
        if method != "GET":
            headers["Idempotency-Key"] = key or str(uuid4())
        return self.client.request(method, "/api/v1/pricing" + path, json=body, headers=headers)

    # Cases
    def case(self, name, owner=SALES, service=None, contract=None):
        """A new M10 opportunity of the contracted customer, with its own service unless one is given."""
        service = service or f"svc-{name}-{uuid4().hex[:6]}"
        row = self.seed.call(owner, "POST", "/crm/opportunities", {
            "customer_id": self.member["customer_id"], "type": "new_subscription", "service_code": service,
            "reason_code": "customer_request", "owner_id": self.seed.actor(owner),
            "due_at": synthetic_seed.iso(self.seed.now + 5 * DAY), **({"contract_id": contract} if contract else {})}).body
        return SimpleNamespace(id=row["id"], service=service, owner=owner,
                               plan=str(plan_id_for(self.world.tenant_id, service)),
                               quote=str(quote_id_for(self.world.tenant_id, row["id"])))

    def view(self, case, persona=SALES):
        reply = self.send(persona, "GET", "/workspaces/" + case.id)
        assert reply.status_code == 200, reply.text
        return reply.json()

    # S13.1
    def file_plan(self, case, operation="create_service_plan", **terms):
        ref = "plan-terms-" + uuid4().hex[:8]
        start = self.company.now() + 10 * MINUTE
        self.company.contents[ref] = replace(PLAN_TERMS, **{
            "service_code": case.service, "offer_version": "offer-" + uuid4().hex[:6], "amount": "36000.00",
            "package_version_id": self.config["package_id"], "effective_from": start, "valid_until": start + 90 * DAY,
            **terms})
        self.company.plan_inbox[case.service] = (operation, ref, "sales")

    def sign_plan(self, case, action="approve", reason=None):
        plan = self.books.plans[self.world.tenant_id, case.plan]
        release = plan.releases[-1] if action in ("approve", "return") else plan.current(self.company.now())
        ref = "plan-decision-" + uuid4().hex[:8]
        self.company.plan_decisions[ref] = VerifiedDecision(
            version_digest=release.snapshot.digest, evidence_id=ref, actor_id=str(principal(CHECKER).actor_id),
            authority_ref="synthetic-authority", action=action, decided_at=self.company.now(),
            reason=reason or (None if action == "approve" else "合成原因"),
            suspension_id=plan.controls[-1].evidence_id if action == "resume" else None)
        operation = {"approve": "decide", "return": "decide"}.get(action, action) + "_service_plan"
        self.company.plan_inbox[case.service] = (operation, ref, "sales_supervisor")

    def plan_step(self, case, persona):
        """Do what the workspace offers this person, exactly as offered."""
        row = next(r for r in self.view(case, persona)["plans"] if r["service_code"] == case.service)
        operation = row["operation"]
        body = ({} if operation == "submit_service_plan" else {"terms_ref": row["reference"]}
                if operation.split("_")[0] in ("create", "edit", "revise") else {"evidence_id": row["reference"]})
        reply = self.send(persona, "POST", f"/plans/{row['id']}/{operation}", body, version=row["version"])
        if reply.is_success:
            self.company.plan_inbox.pop(case.service, None)
        return reply

    def approved_plan(self, case, **terms):
        self.file_plan(case, **terms)
        assert self.plan_step(case, SALES).status_code == 201
        assert self.plan_step(case, SALES).json()["status"] == "pending_approval"
        self.sign_plan(case)
        assert self.plan_step(case, CHECKER).json()["status"] == "scheduled"
        self.company.offset += 11 * MINUTE
        return self.books.plans[self.world.tenant_id, case.plan]

    def member_plan(self, case):
        """The one plan of the service the member has. It outlives every clock change in this file."""
        if (self.world.tenant_id, case.plan) not in self.books.plans:
            self.approved_plan(case, **RENEWAL, valid_until=self.company.now() + 300 * DAY)

    # S13.3
    def file_terms(self, case, *, policy=True, exceeds=False, days=3, add=False, **changes):
        plan = self.books.plans[self.world.tenant_id, case.plan].current(self.company.now()).snapshot.terms
        now, start = self.company.now(), date(2027, 6, 1)
        ref = "quote-terms-" + uuid4().hex[:8]
        terms = FixedTerms(**{
            **{n: getattr(plan, n) for n in ("service_code", "service_scope", "offer_version", "package_version_id",
                                             "tax_mapping_version", "amount", "currency", "billing_interval",
                                             "relationship")},
            "service_start": start, "service_end": _months_after(start, plan.term_months),
            "start_condition": "契約生效後開始", "withdrawal_condition": "成立前可撤回",
            "valid_from": now - MINUTE, "valid_until": now + days * DAY, **changes})
        self.company.terms[ref] = TermsOriginal(
            tenant_id=self.world.tenant_id, customer_id=self.member["customer_id"], opportunity_id=case.id,
            preceding_contract_id=self.member["contract_id"], terms=terms)
        self.company.inbox["terms", case.id] = [*(self.company.inbox.get(("terms", case.id), ()) if add else ()), ref]
        key = (case.service, terms.offer_version)
        if not policy:
            self.company.policies.pop(key, None)
        else:
            self.company.policies.setdefault(key, VerifiedPolicy(
                tenant_id=self.world.tenant_id, service_code=case.service, offer_version=terms.offer_version, version=1,
                evidence_id="synthetic-policy", effective_from=now - DAY, valid_until=now + 60 * DAY))
        self.company.bands[case.service] = ApprovalBand(
            authority_ref="synthetic-band-upper" if exceeds else "synthetic-band",
            approver="上級核決者（合成）" if exceeds else "業務主管（合成）", exceeds=exceeds)
        return ref

    def stored(self, case):
        with self.quotes.read(principal(CHECKER), UUID(case.quote)) as tx:
            return tx.load()[0]

    def sign_quote(self, case, action="approve", reason="合成內部理由", band="synthetic-band", fields=()):
        ref, digest = "review-" + uuid4().hex[:8], self.stored(case).snapshot.digest
        self.company.reviews[ref] = VerifiedReview(
            quote_digest=digest, evidence_id=ref, actor_id=str(principal(CHECKER).actor_id), authority_ref=band,
            action=action, decided_at=self.company.now(), reason=reason, fields=tuple(fields))
        self.company.inbox["review", digest] = ref

    def quote_step(self, case, persona, *, option=0):
        """Do what the workspace offers this person. A salesperson picks one of the originals first."""
        quote = self.view(case, persona)["quote"]
        work = quote["options"][option]["work"] if "options" in quote else quote["work"]
        suffix, body = {
            "create_quote": ("", ("opportunity_id", "terms_ref")), "revise_quote": ("/revisions", ("terms_ref",)),
            "decide_quote": ("/decisions", ("evidence_id",)), "send_quote": ("/send", ("digest",)),
        }[work["operation"]]
        reply = self.send(persona, "POST", f"/quotes/{case.quote}{suffix}", {name: work[name] for name in body},
                          version=quote.get("current", {}).get("version", 0))
        if reply.is_success:
            self.company.inbox.pop(("terms", case.id), None)
        return reply

    def propose(self, case, persona=SALES):
        """Send the filed original directly, as a page opened before the server withdrew the offer would."""
        [ref] = self.company.inbox["terms", case.id]
        with self.quotes.read(principal(CHECKER), UUID(case.quote)) as tx:
            row = tx.load()
        if row:
            return self.send(persona, "POST", f"/quotes/{case.quote}/revisions", {"terms_ref": ref}, version=row[0].version)
        return self.send(persona, "POST", f"/quotes/{case.quote}", {"opportunity_id": case.id, "terms_ref": ref}, version=0)

    def receipt(self, case, outcome, *, quote=None, reason=None):
        """The provider posts one observation. Only the service identity may."""
        quote, ref = quote or self.stored(case), "receipt-" + uuid4().hex[:8]
        self.receipt_ref = ref
        self.company.receipts[ref] = VerifiedReceipt(
            tenant_id=self.world.tenant_id, customer_id=self.member["customer_id"], quote_digest=quote.snapshot.digest,
            approval_id=quote.review.evidence_id, evidence_id=ref, outcome=outcome, occurred_at=self.company.now(),
            customer_reason=reason)
        return self.send(ADAPTER, "POST", f"/quotes/{case.quote}/receipts", {"evidence_id": ref},
                         version=self.stored(case).version)

    def offered(self, name, *, sent=True, owner=SALES, service=None, **terms):
        case = self.case(name, owner, service)
        if (self.world.tenant_id, case.plan) not in self.books.plans:
            self.member_plan(case) if service == synthetic_seed.SERVICE_CODE else self.approved_plan(case)
        self.file_terms(case, **terms)
        assert self.quote_step(case, owner).status_code == 201
        self.sign_quote(case)
        assert self.quote_step(case, CHECKER).json()["status"] == "awaiting_customer"
        if sent:
            assert self.quote_step(case, OPS).json()["status"] == "delivery_requested"
        return case

    @contextmanager
    def stopped(self):
        """The delivery worker is down. Commands still commit."""
        workers = list(self.world.workers)
        self.world.workers[:] = [row for row in workers if row[0] != "M02.pricing_delivery"]
        try:
            yield
        finally:
            self.world.workers[:] = workers

    def renewal(self, name, **options):
        """An offer for the next term of the service the member already has. UC-04 can take this one."""
        return self.offered(name, service=synthetic_seed.SERVICE_CODE, **options)

    def establish(self, case):
        """Sign, check and accept the bound application until UC-04 creates the real contract."""
        seed = ExistingApplication(self, self.apply_for(case))
        contract = synthetic_seed.onboard_customer(seed, self.config, "member-a", "合成原契約會員", "+886900008620",
                                                   stop_after="accepted")["contract_id"]
        self.member.pop("next_application")
        return contract

    @contextmanager
    def altered(self, module, change):
        """Change another module's records for one check, then put them back."""
        repository = self.world.modules[module].repository
        original = repository.snapshot()
        try:
            repository.atomic(change)
            yield
        finally:
            repository.replace_for_test(original)

    def apply_for(self, case):
        """The member opens a real UC-04 application. SUBSCRIPTION owns recording this link."""
        if not self.member.get("next_application"):
            self.member["next_application"] = self.seed.call("member-a", "POST", "/subscriptions/applications", {
                "plan_id": "standard_member", "preceding_contract_id": self.member["contract_id"]}).body["application_id"]
        q = self.stored(case).snapshot
        self.company.applications[q.tenant_id, q.customer_id, q.opportunity_id, q.quote_id, q.digest] = (
            self.member["next_application"])
        return self.member["next_application"]

    def assess(self, case, state, revision="read-1"):
        self.company.assessments[case.id] = {"state": state, "revision": revision, "owner": case.owner,
                                             "customer": self.member["customer_id"]}

    def business(self):
        """Contract, entitlement, finance and attribution records that no quote step may change."""
        m = self.world.modules
        agreements = m["M02"].repository.snapshot()
        return (agreements.contracts, agreements.contract_services, agreements.entitlements,
                *(m[name].repository.snapshot() for name in ("M11", "M12", "M14")),
                m["M10"].repository.snapshot().conversions)


@pytest.fixture(scope="module")
def desk(tmp_path_factory):
    desk = Desk(tmp_path_factory.mktemp("host") / "quotes.sqlite3")
    with desk.client:
        yield desk
    assert not desk.world.failures


def refused(reply, status, code):
    assert (reply.status_code, reply.json()["code"]) == (status, code), reply.text
    return reply.json()


# Host


def test_without_company_sources_the_case_is_real_and_every_step_is_refused(tmp_path):
    desk = Desk(tmp_path / "quotes.sqlite3", sources=False)
    with desk.client:
        case = desk.case("bare")
        body = desk.view(case)
        assert body["case"]["preceding_contract"]["id"] == desk.member["contract_id"]
        assert body["case"]["service_code"] == case.service
        assert body["plans"] is body["assessment"] is body["quote"] is None
        assert body["unavailable"] == ["plans", "assessment", "quote"]
        assert desk.view(case, OPS)["unavailable"] == ["quote"]
        refused(desk.send(SALES, "GET", "/quotes/" + case.quote), 503, "QUOTE_AUTHORITY_UNAVAILABLE")
        refused(desk.send(SALES, "POST", "/quotes/" + case.quote, {"opportunity_id": case.id, "terms_ref": "x"},
                          version=0), 503, "QUOTE_AUTHORITY_UNAVAILABLE")
        refused(desk.send(SALES, "GET", f"/opportunities/{case.id}/assessment", version='"r"'),
                503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")


def test_missing_assessment_source_leaves_plans_and_quotes_working(tmp_path):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", admin_root=tmp_path / "no-admin"),
                                        authenticator=TwoTenantAuthenticator())
    company = Company(existing_world(runtime).tenant_id)
    host = install_pricing(runtime, PricingSources(
        quote_repository=SQLiteQuoteRepository(tmp_path / "q.sqlite3"), plan_repository=PlanBooks(), quotes=company,
        plans=PlanDesk(company)))
    assert install_pricing(runtime, None) is host
    with TestClient(create_app(runtime)) as client:
        seed = SubscriptionSeeder(client, existing_world(runtime))
        member = synthetic_seed.onboard_customer(seed, synthetic_seed.seed_configuration(seed), "member-a", "合成會員",
                                                 "+886900008621")
        row = seed.call(SALES, "POST", "/crm/opportunities", {
            "customer_id": member["customer_id"], "type": "new_subscription", "service_code": "svc",
            "reason_code": "customer_request", "owner_id": seed.actor(SALES),
            "due_at": synthetic_seed.iso(seed.now + DAY)}).body
        body = seed.call(SALES, "GET", "/pricing/workspaces/" + row["id"]).body
        assert body["unavailable"] == ["assessment"] and body["plans"] and body["quote"]


def test_only_the_assigned_people_can_open_the_case(desk):
    case = desk.case("access")
    path = "/workspaces/" + case.id
    refused(desk.send(OTHER, "GET", path), 404, "PRICING_CASE_NOT_FOUND")
    refused(desk.send(SALES, "GET", path, prefix="qa-other-tenant "), 404, "PRICING_CASE_NOT_FOUND")
    refused(desk.send(SALES, "GET", path, prefix="qa-disabled "), 403, "PRICING_ACCESS_DENIED")
    for persona in ("member-a", "finance-operator", "platform-admin", ADAPTER):
        refused(desk.send(persona, "GET", path), 403, "PRICING_ACCESS_DENIED")
    refused(desk.send(SALES, "GET", "/workspaces/" + str(uuid4())), 404, "PRICING_CASE_NOT_FOUND")
    refused(desk.send(SALES, "GET", path + "?customer=other"), 422, "INVALID_PRICING_REFERENCE")
    assert desk.client.get("/api/v1/pricing" + path).status_code == 401
    operator = desk.view(case, OPS)
    assert operator["plans"] is operator["assessment"] is None and operator["unavailable"] == []
    assert set(operator["quote"]["allowed_actions"]) == {"preview_quote", "send_quote", "check_accepted_quote"}


def test_a_quote_id_the_opportunity_does_not_own_is_refused(desk):
    case = desk.case("binding")
    desk.approved_plan(case)
    desk.file_terms(case)
    work = desk.view(case)["quote"]["options"][0]["work"]
    refused(desk.send(SALES, "POST", f"/quotes/{uuid4()}", {"opportunity_id": case.id, "terms_ref": work["terms_ref"]},
                      version=0), 404, "QUOTE_NOT_FOUND")
    other = desk.case("foreign")
    desk.company.contents["foreign"] = replace(PLAN_TERMS, service_code=case.service)
    refused(desk.send(SALES, "POST", f"/plans/{other.plan}/create_service_plan", {"terms_ref": "foreign"}, version=0),
            409, "PLAN_SERVICE_MISMATCH")


# UC-13-A


def test_a_plan_moves_from_named_gaps_to_a_version_that_can_be_sold(desk):
    case = desk.case("plan")
    desk.file_plan(case, capacity_limit=None, capacity_source_ref=None)
    assert desk.plan_step(case, SALES).status_code == 201
    plan = desk.send(SALES, "GET", "/plans/" + case.plan).json()
    assert plan["status"] == "draft"
    assert {"capacity_limit", "capacity_source_ref", "approval.capacity"} <= set(plan["gaps"])
    assert "operation" not in next(r for r in desk.view(case)["plans"] if r["service_code"] == case.service)
    refused(desk.send(SALES, "POST", f"/plans/{case.plan}/submit_service_plan", {}, version=1), 409, "PLAN_CHANGE_INVALID")

    desk.file_plan(case, "edit_service_plan")
    assert desk.plan_step(case, SALES).json()["status"] == "draft"
    assert desk.plan_step(case, SALES).json()["status"] == "pending_approval"
    desk.sign_plan(case)
    assert "operation" not in next(r for r in desk.view(case)["plans"] if r["service_code"] == case.service)
    refused(desk.send(SALES, "POST", f"/plans/{case.plan}/decide_service_plan",
                      {"evidence_id": desk.company.plan_inbox[case.service][1]}, version=3), 403, "PLAN_ACCESS_DENIED")
    assert desk.plan_step(case, CHECKER).json()["status"] == "scheduled"
    desk.company.offset += 11 * MINUTE
    plan = desk.send(SALES, "GET", "/plans/" + case.plan).json()
    assert plan["status"] == "effective" and plan["review"]["actor_id"] == str(principal(CHECKER).actor_id)
    assert plan["capacity"]["committed"] == 1 and "gaps" not in plan

    desk.file_plan(case, "revise_service_plan", amount="39000.00")
    assert desk.plan_step(case, SALES).json()["number"] == 2
    plan = desk.send(SALES, "GET", "/plans/" + case.plan).json()
    assert plan["status"] == "draft" and plan["changes"] == ["fee"]
    # The draft has no capacity of its own. The version on sale brings its full terms and its own numbers.
    assert "capacity" not in plan and plan["terms"]["amount"] == "39000.00"
    assert (plan["selling"]["number"], plan["selling"]["status"]) == (1, "effective")
    assert plan["selling"]["terms"]["amount"] == "36000.00" and plan["selling"]["capacity"]["committed"] == 1


def test_a_full_unreadable_or_stopped_plan_takes_no_new_quote(desk):
    case = desk.case("capacity")
    desk.approved_plan(case)
    desk.file_terms(case)
    refusals = {}
    desk.company.load[case.service] = {"committed": 3, "next_available_on": date(2027, 3, 1)}
    plan = desk.send(SALES, "GET", "/plans/" + case.plan).json()
    assert plan["status"] == "capacity_insufficient" and plan["capacity"]["next_available_on"] == "2027-03-01"
    refusals["capacity_insufficient"] = refused(desk.quote_step(case, SALES), 409, "QUOTE_PLAN_BLOCKED")["detail"]
    desk.company.load.clear()
    desk.company.unreadable.add(case.service)
    assert desk.send(SALES, "GET", "/plans/" + case.plan).json()["status"] == "source_unavailable"
    refused(desk.quote_step(case, SALES), 503, "QUOTE_AUTHORITY_UNAVAILABLE")
    desk.company.unreadable.clear()
    desk.sign_plan(case, "suspend")
    assert desk.plan_step(case, CHECKER).json()["status"] == "suspended"
    refusals["suspended"] = refused(desk.quote_step(case, SALES), 409, "QUOTE_PLAN_BLOCKED")["detail"]
    assert all(detail == code for code, detail in refusals.items())
    desk.sign_plan(case, "resume")
    assert desk.plan_step(case, CHECKER).json()["status"] == "effective"
    assert desk.quote_step(case, SALES).status_code == 201


def test_a_plan_decision_names_the_version_it_acts_on(desk):
    case = desk.case("target")
    desk.approved_plan(case)
    desk.file_plan(case, "revise_service_plan", amount="39000.00")
    row = next(r for r in desk.view(case)["plans"] if r["service_code"] == case.service)
    assert (row["target"]["number"], row["target"]["amount"], row["target"]["digest"]) == (2, "39000.00", None)
    assert desk.plan_step(case, SALES).json()["number"] == 2
    sold = desk.books.plans[desk.world.tenant_id, case.plan].releases[0].snapshot
    for action, status in (("suspend", "suspended"), ("resume", "effective")):
        desk.sign_plan(case, action)
        target = next(r for r in desk.view(case, CHECKER)["plans"] if r["service_code"] == case.service)["target"]
        assert target == {"number": 1, "digest": sold.digest, "name": sold.terms.name,
                          "offer_version": sold.terms.offer_version, "amount": "36000.00", "currency": "TWD",
                          "effective_from": sold.terms.effective_from.isoformat(),
                          "valid_until": sold.terms.valid_until.isoformat()}
        reply = desk.plan_step(case, CHECKER).json()
        assert (reply["number"], reply["digest"], reply["status"]) == (1, sold.digest, status)
        plan = desk.send(CHECKER, "GET", "/plans/" + case.plan).json()
        assert (plan["number"], plan["status"]) == (2, "draft") and "review" not in plan
        assert (plan["selling"]["number"], plan["selling"]["status"]) == (1, status)
        assert plan["selling"]["review"]["actor_id"] == str(principal(CHECKER).actor_id)
    # A decision about a version this plan never had is not offered.
    desk.sign_plan(case, "suspend")
    ref = desk.company.plan_inbox[case.service][1]
    desk.company.plan_decisions[ref] = replace(desk.company.plan_decisions[ref], version_digest="0" * 64)
    assert "operation" not in next(r for r in desk.view(case, CHECKER)["plans"] if r["service_code"] == case.service)


def test_a_plan_store_failure_hides_nothing_else(desk):
    case = desk.case("outage")
    desk.books.down = True
    try:
        body = desk.view(case)
        assert body["unavailable"] == ["plans"] and body["quote"]
        refused(desk.send(SALES, "GET", "/plans/" + case.plan), 503, "PLAN_PERSISTENCE_UNAVAILABLE")
    finally:
        desk.books.down = False


# UC-13-B


def test_the_assessment_stays_inside_and_a_changed_need_keeps_the_old_snapshot(desk):
    case = desk.case("assessment")
    url = f"/opportunities/{case.id}/assessment"
    assert desk.view(case)["assessment"] == {"allowed": False}
    desk.assess(case, "declining")
    grant = desk.view(case)["assessment"]
    read = desk.send(SALES, "GET", url, version=f'"{grant["revision"]}"').json()
    assert read["result"]["delta"].startswith("-") and read["result"]["mode"] == "internal_simulation"
    saved = desk.send(SALES, "POST", url, {"choice": "original", "version": "0"}, version='"read-1"')
    assert saved.json()["version"] == 1
    refused(desk.send(SALES, "POST", url, {"choice": "trial", "version": "0"}, version='"read-1"'),
            412, "STALE_AGGREGATE_VERSION")
    desk.assess(case, "better", "read-2")
    refused(desk.send(SALES, "GET", url, version='"read-1"'), 412, "STALE_ASSESSMENT")
    read = desk.send(SALES, "GET", url, version='"read-2"').json()
    assert (read["saved_version"], read["saved_choice"]) == (1, None)
    desk.assess(case, "restricted", "read-3")
    refused(desk.send(SALES, "GET", url, version='"read-3"'), 403, "ASSESSMENT_PURPOSE_RESTRICTED")
    desk.assess(case, "unknown", "read-4")
    assert desk.send(SALES, "GET", url, version='"read-4"').json() == {"kind": "unknown"}
    refused(desk.send(OPS, "GET", url, version='"read-4"'), 403, "ASSESSMENT_ACCESS_DENIED")
    desk.company.assessments[case.id]["customer"] = str(uuid4())
    assert desk.view(case)["assessment"] == {"allowed": False}


def test_an_unapproved_policy_allows_a_trial_only_and_a_higher_band_needs_its_own_approver(desk):
    case = desk.case("policy")
    desk.approved_plan(case)
    desk.file_terms(case, policy=False)
    assert desk.view(case)["quote"]["options"][0]["policy"] == "pending"
    assert desk.quote_step(case, SALES).json()["status"] == "internal_simulation"
    desk.sign_quote(case)
    refused(desk.quote_step(case, CHECKER), 409, "QUOTE_DECISION_INVALID")
    refused(desk.send(OPS, "GET", f"/quotes/{case.quote}/preview"), 409, "QUOTE_PREVIEW_UNAVAILABLE")

    desk.file_terms(case, exceeds=True, amount="48000.00")
    assert desk.quote_step(case, SALES).json()["status"] == "pending_approval"
    desk.sign_quote(case)
    quote = desk.view(case, CHECKER)["quote"]
    assert quote["band"] == {"approver": "上級核決者（合成）", "exceeds": True} and "work" not in quote
    ref = desk.company.inbox["review", quote["current"]["digest"]]
    refused(desk.send(CHECKER, "POST", f"/quotes/{case.quote}/decisions", {"evidence_id": ref}, version=2),
            403, "QUOTE_REVIEW_UNVERIFIED")
    desk.sign_quote(case, band="synthetic-band-upper")
    assert desk.quote_step(case, CHECKER).json()["status"] == "awaiting_customer"


# UC-13-C


def test_a_returned_quote_comes_back_as_a_new_version_and_customers_see_no_internal_reason(desk):
    case = desk.case("return")
    desk.approved_plan(case)
    desk.file_terms(case)
    assert desk.quote_step(case, SALES).status_code == 201
    refused(desk.send(SALES, "POST", f"/quotes/{case.quote}", {"opportunity_id": case.id, "terms_ref": "other"},
                      version=0), 412, "STALE_AGGREGATE_VERSION")
    desk.sign_quote(case, "return", "金額與內容不符")
    assert desk.quote_step(case, CHECKER).json()["status"] == "returned"
    assert "work" not in desk.view(case)["quote"]
    desk.file_terms(case, amount="37000.00")
    assert desk.quote_step(case, SALES).json()["number"] == 2
    read = desk.send(SALES, "GET", "/quotes/" + case.quote).json()
    assert {d["field"]: (d["before"], d["after"]) for d in read["diff"]}["amount"] == ("36000.00", "37000.00")
    assert desk.send(SALES, "GET", f"/quotes/{case.quote}?version=2").json()["reason"] == "金額與內容不符"
    desk.sign_quote(case)
    assert desk.quote_step(case, CHECKER).json()["status"] == "awaiting_customer"
    preview = desk.send(OPS, "GET", f"/quotes/{case.quote}/preview").text
    operator = json.dumps(desk.view(case, OPS), ensure_ascii=False)
    for private in INTERNAL:
        assert private not in preview and private not in operator


def test_send_reaches_the_provider_once_and_a_lost_reply_is_only_looked_up(desk):
    desk.provider.lost = True
    case = desk.offered("lost")
    digest = desk.stored(case).snapshot.digest
    assert digest in desk.provider.sent
    before = len(desk.provider.lookups)
    desk.world.tick()
    assert desk.provider.lookups[before:] and set(desk.provider.lookups[before:]) == {digest}
    desk.provider.lost = False
    desk.world.tick()
    seen = len(desk.provider.lookups)
    desk.world.tick()
    assert len(desk.provider.lookups) == seen
    assert "work" not in desk.view(case, OPS)["quote"]
    assert desk.receipt(case, "unknown").json()["status"] == "unknown"
    version = desk.stored(case).version
    assert not desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=version).json()["accepted"]
    assert desk.receipt(case, "accepted").json()["status"] == "accepted"


def test_consent_to_an_old_or_expired_version_opens_nothing(desk):
    case = desk.offered("stale")
    old = desk.stored(case)
    desk.file_terms(case, amount="35000.00")
    assert desk.quote_step(case, SALES).json()["number"] == 2
    before = desk.stored(case)
    refused(desk.receipt(case, "accepted", quote=old), 409, "QUOTE_DECISION_INVALID")
    first = desk.receipt_ref
    read = desk.send(SALES, "GET", "/quotes/" + case.quote).json()
    assert len(read["clarifications"]) == 1 and read["receipts"] == []

    def unclear():
        """What an operator can check. The customer's own document, and nothing internal."""
        view = desk.view(case, OPS)
        assert not [private for private in INTERNAL if private in json.dumps(view, ensure_ascii=False)]
        check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=desk.stored(case).version).json()
        assert check["accepted"] is False and view["quote"]["standing"]["receipts"] == []
        return [(row["reason"], row["evidence_id"], row["document"]["version"], row["document"]["fixed_price"]["amount"])
                for row in view["quote"]["standing"]["clarifications"]]

    assert unclear() == [("superseded", first, 1, "36000.00")] and desk.stored(case) == before
    desk.sign_quote(case)
    assert desk.quote_step(case, CHECKER).json()["status"] == "awaiting_customer"
    desk.company.offset += 4 * DAY
    assert desk.view(case)["quote"]["status"] == "expired"
    before = desk.stored(case)
    refused(desk.receipt(case, "accepted"), 409, "QUOTE_DECISION_INVALID")
    assert unclear() == [("superseded", first, 1, "36000.00"), ("expired", desk.receipt_ref, 2, "35000.00")]
    assert desk.stored(case) == before


# UC-13-D and E


def test_acceptance_names_the_missing_conditions_and_changes_no_business_record(desk):
    before = desk.business()
    case = desk.renewal("accepted")
    assert desk.receipt(case, "delivered").json()["status"] == "awaiting_customer"
    assert desk.receipt(case, "accepted").json()["status"] == "accepted"
    assert desk.business() == before
    assert "application_id" not in desk.view(case)["quote"]
    version = desk.stored(case).version
    check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=version).json()
    assert check["accepted"] and check["application_conditions"] == ["application"]
    application = desk.apply_for(case)
    assert desk.view(case, OPS)["quote"]["application_id"] == application
    check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=version).json()
    assert check["application_id"] == application
    assert {"signature", "company", "payment", "contract"} <= set(check["application_conditions"])
    contracts = desk.world.modules["M02"].repository.snapshot().contracts
    assert contracts.keys() == before[0].keys()


@pytest.mark.parametrize("wrong", ["service", "amount", "contract", "switched", "unreadable", "m02-service", "m01-price",
                                   "m01-repeated", "m01-quantity", "m01-customer", "m01-version", "both-repeated",
                                   "both-quantity", "m01-tenant", "m02-tenant", "m02-id", "m02-bool-quantity"])
def test_only_an_application_with_the_same_terms_is_handed_over(desk, monkeypatch, wrong):
    """The binding names a real UC-04 application each time. Something else about it does not match."""
    if wrong == "service":
        case = desk.offered("wrong-service")  # the same price, a different service
    else:
        case = desk.renewal("wrong-" + wrong, **({"amount": "37000.00"} if wrong == "amount" else {}))
    desk.receipt(case, "accepted")
    application = desk.apply_for(case)
    if wrong not in ("service", "amount"):
        assert desk.view(case, OPS)["quote"]["application_id"] == application
    if wrong == "switched":  # the binding changes while the application is being read
        answers = cycle([application, str(uuid4())])
        monkeypatch.setattr(desk.company, "applications", SimpleNamespace(get=lambda key: next(answers)))
    if wrong == "unreadable":
        def down(*args, **options):
            raise TimeoutError()
        monkeypatch.setattr(desk.world.service("M02", "subscriptions"), "progress", down)
    records, key = desk.world.service("M02", "subscriptions").records, (desk.world.tenant_id, application)
    record, [line] = records[key], records[key].selections
    half = {**line, "quantity": 2, "quoted_price": {**line["quoted_price"], "amount": "18000.00"}}
    price = {**line, "quoted_price": {**line["quoted_price"], "amount": "37000.00"}}
    selected = {"contract": {"preceding_contract_id": str(uuid4())},
                "m02-tenant": {"tenant_id": str(uuid4())}, "m02-id": {"application_id": str(uuid4())},
                "m02-bool-quantity": {"selections": ({**line, "quantity": True},)},
                "m02-service": {"selections": ({**line, "service_code": "DIFFERENT"},)},
                "both-repeated": {"selections": (line, line)}, "both-quantity": {"selections": (half,)}}.get(wrong)
    applied = {"m01-price": {"service_selections": (price,)}, "m01-repeated": {"service_selections": (line, line)},
               "m01-tenant": {"tenant_id": str(uuid4())},
               "m01-quantity": {"service_selections": ({**line, "quantity": 2},)},
               "m01-customer": {"customer_id": str(uuid4())}, "both-repeated": {"service_selections": (line, line)},
               "both-quantity": {"service_selections": (half,)}}.get(wrong, {})
    if selected:
        monkeypatch.setitem(records, key, replace(record, **selected))
    if wrong == "m01-version":  # the customer changes the application between the two reads
        read = desk.world.service("M02", "subscriptions").progress
        monkeypatch.setattr(desk.world.service("M02", "subscriptions"), "progress", lambda *args, **options: {
            **(reply := read(*args, **options)), "application_version": reply["application_version"] + 1})

    def apply(state):
        for name, value in applied.items():
            setattr(state.applications[key], name, value)

    with desk.altered("M01", apply):
        check_application_unknown(desk, case)


def check_application_unknown(desk, case):
    version = desk.stored(case).version
    check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=version).json()
    # The consent stands. Only the hand-over is unresolved, and no page links to an unverified application.
    assert check["accepted"] is True and check["application_conditions"] == ["unknown"]
    assert check["contract_impact"] == "verify_before_action" and "application_id" not in check
    for persona in (OPS, SALES):
        view = desk.view(case, persona)["quote"]
        assert view["status"] == "accepted" and "application_id" not in view
    assert "application_id" not in desk.send(SALES, "GET", "/quotes/" + case.quote).json()


def later_policy(desk, monkeypatch, read, change):
    """From its nth read on, the policy source answers late or no longer knows the policy."""
    answer, seen = desk.company.current_policy, []

    def current_policy(scope, terms):
        seen.append(terms)
        if len(seen) == read:
            if change == "expired":
                desk.company.offset += 4 * DAY
        return None if change == "gone" and len(seen) >= read else answer(scope, terms)

    monkeypatch.setattr(desk.company, "current_policy", current_policy)


@pytest.mark.parametrize("change", ["expired", "gone"])
@pytest.mark.parametrize("read", [1, 2, 3])
def test_one_reply_never_accepts_a_consent_it_calls_ended(desk, monkeypatch, change, read):
    case = scenario(desk, "accepted")
    version, offset = desk.stored(case).version, desk.company.offset
    later_policy(desk, monkeypatch, read, change)
    try:
        for _ in range(3):
            check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=version).json()
            assert check["accepted"] is (check["status"] == "accepted") is ("application_id" in check)
        assert check["status"] == {"expired": "expired", "gone": "policy_unavailable"}[change]
    finally:
        desk.company.offset = offset


def test_a_slow_application_read_cannot_hand_over_an_expired_consent(desk, monkeypatch):
    case = scenario(desk, "accepted")
    version, offset = desk.stored(case).version, desk.company.offset
    service = desk.world.service("M02", "subscriptions")
    read = service.progress

    def slow(*args, **options):
        desk.company.offset = offset + 4 * DAY
        return read(*args, **options)

    monkeypatch.setattr(service, "progress", slow)
    try:
        check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=version).json()
        assert (check["accepted"], check["status"]) == (False, "expired") and "application_id" not in check
        # The application that already exists stays visible for tracking. It authorizes nothing new.
        view = desk.view(case, OPS)["quote"]
        assert (view["status"], view["contract_impact"]) == ("expired", "application_review")
        assert view["application_id"] == desk.member["next_application"] and "work" not in view
        desk.company.offset = offset
        assert desk.send(SALES, "GET", "/quotes/" + case.quote).json()["status"] == "expired"
    finally:
        desk.company.offset = offset


def test_workspace_policy_and_status_use_the_same_read(desk, monkeypatch):
    case = scenario(desk, "accepted")
    later_policy(desk, monkeypatch, 2, "gone")
    first, second = (desk.view(case, OPS)["quote"] for _ in range(2))
    assert (first["status"], first["policy"]) == ("accepted", "approved")
    assert (second["status"], second["policy"]) == ("policy_unavailable", "pending")
    assert first["application_id"] == second["application_id"] == desk.member["next_application"]
    assert "work" not in second


def test_a_refusal_closes_the_offer_for_everyone_until_a_new_request_is_verified(desk):
    before = desk.business()
    case = desk.offered("refused")
    assert desk.receipt(case, "rejected", reason="太貴").json()["status"] == "rejected"
    read = desk.send(SALES, "GET", "/quotes/" + case.quote).json()
    assert read["customer_reason"] == "太貴" and read["status"] == "rejected"
    assert desk.view(case)["case"]["preceding_contract"]["state"] == "effective"
    assert desk.business() == before

    sent, stored = len(desk.provider.sent), desk.stored(case)
    again = desk.case("again", OTHER, case.service)
    for offer, owner in ((case, SALES), (again, OTHER), (desk.case("own-again", SALES, case.service), SALES)):
        desk.file_terms(offer, amount="37000.00")
        view = desk.view(offer, owner)["quote"]
        assert view["refused"] is True and view["options"] == []
        assert refused(desk.propose(offer, owner), 409, "QUOTE_PLAN_BLOCKED")["detail"] == "contact_restricted"
    desk.world.tick()
    assert desk.stored(case) == stored and len(desk.provider.sent) == sent
    for offer, owner in ((case, SALES), (again, OTHER)):
        desk.company.cleared[offer.id] = frozenset({stored.receipts[-1].evidence_id})
        assert "refused" not in desk.view(offer, owner)["quote"]
        assert desk.quote_step(offer, owner).is_success
    assert desk.stored(case).snapshot.number == 2


def test_an_unknown_reply_is_settled_before_the_terms_change(desk):
    case = desk.offered("unknown-reply")
    assert desk.receipt(case, "unknown").json()["status"] == "unknown"
    stored, sent = desk.stored(case), len(desk.provider.sent)
    desk.file_terms(case, amount="37000.00")
    view = desk.view(case)["quote"]
    assert view["hold"] == "reply_unknown" and view["options"] == []
    assert refused(desk.propose(case), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "reply_unknown"
    desk.sign_quote(case, "withdraw", "承接容量不足")
    assert desk.view(case, CHECKER)["quote"]["work"]["hold"] == "reply_unknown"
    assert refused(desk.quote_step(case, CHECKER), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "reply_unknown"
    assert desk.stored(case) == stored
    # The original was not accepted before it expired. Its consent can never be used, so new terms may start.
    desk.company.offset += 4 * DAY
    desk.file_terms(case, amount="37000.00")
    assert desk.quote_step(case, SALES).json()["number"] == 2
    assert len(desk.provider.sent) == sent


def test_accepted_terms_stay_while_uc04_holds_an_application(desk):
    case = desk.renewal("held")
    desk.receipt(case, "accepted")
    desk.file_terms(case, amount="35000.00")
    # Nothing was applied for yet. The accepted version still goes back to its own case.
    view = desk.view(case)["quote"]
    assert view["hold"] == "accepted_open" and view["options"] == [] and view["contract_impact"] == "no_application"
    assert refused(desk.propose(case), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "accepted_open"
    application = desk.apply_for(case)
    stored = desk.stored(case)
    view = desk.view(case)["quote"]
    assert view["hold"] == "application_open" and view["options"] == [] and view["application_id"] == application
    assert refused(desk.propose(case), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "application_open"
    assert desk.stored(case) == stored and desk.view(case)["quote"]["application_id"] == application

    # An application that cannot be verified is not the same as none.
    desk.company.applications = {key: str(uuid4()) if value == application else value
                                 for key, value in desk.company.applications.items()}
    assert refused(desk.propose(case), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "application_unknown"
    desk.apply_for(case)

    with desk.altered("M01", lambda state: setattr(state.applications[desk.world.tenant_id, application],
                                                   "state", "withdrawn")):
        assert "hold" not in desk.view(case)["quote"]
        assert desk.quote_step(case, SALES).json()["number"] == 2


@pytest.mark.parametrize("ending", ["withdrawn", "expired"])
def test_an_accepted_version_makes_room_for_new_terms_only_once_it_has_ended(desk, ending):
    case = desk.renewal("ended-" + ending)
    desk.receipt(case, "accepted")
    accepted = desk.stored(case)
    if ending == "withdrawn":
        desk.sign_quote(case, "withdraw", "客戶要求取消")
        assert desk.quote_step(case, CHECKER).json()["status"] == "withdrawn"
    else:
        desk.company.offset += 4 * DAY
    desk.file_terms(case, amount="35000.00")
    assert "hold" not in desk.view(case)["quote"]
    assert desk.quote_step(case, SALES).json()["number"] == 2
    assert desk.send(SALES, "GET", f"/quotes/{case.quote}?version={accepted.version}").json()["receipts"] == ["accepted"]


def test_a_signed_contract_is_ended_by_uc04_and_never_by_withdrawing_the_quote(desk):
    case = desk.renewal("signed")
    desk.receipt(case, "accepted")
    contract = desk.establish(case)
    contracts = desk.world.modules["M02"].repository.snapshot().contracts
    assert contracts[desk.world.tenant_id, contract].status == "accepted"
    before, stored = desk.business(), desk.stored(case)
    desk.sign_quote(case, "withdraw", "客戶要求取消")
    assert desk.view(case, CHECKER)["quote"]["work"]["hold"] == "contract_exists"
    assert refused(desk.quote_step(case, CHECKER), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "contract_exists"
    desk.file_terms(case, amount="35000.00")
    assert refused(desk.propose(case), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "contract_exists"
    assert desk.stored(case) == stored and desk.business() == before
    check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=stored.version).json()
    assert check["contract_impact"] == "contract_review" and check["application_id"]


def test_the_contact_rules_of_m10_block_a_new_offer(desk):
    case = desk.case("contact")
    desk.approved_plan(case)
    desk.file_terms(case)
    crm = desk.world.modules["M10"].repository
    original = crm.snapshot()

    def close(state):
        state.opportunities[desk.world.tenant_id, case.id].status = "lost"

    def suppress():
        desk.seed.call(CHECKER, "POST", "/crm/suppressions", {
            "customer_id": desk.member["customer_id"], "scope": "sales_contact", "reason_category": "opt_out",
            "reason_ref": desk.seed.asset("synthetic opt-out").asset_id, "expires_at": None})

    for restrict, code in ((suppress, "outreach_suppressed"), (lambda: crm.atomic(close), "opportunity_terminal")):
        try:
            restrict()
            assert desk.view(case)["case"]["contact_block"] == code
            expected = code if code == "opportunity_terminal" else "contact_restricted"
            assert refused(desk.propose(case), 409, "QUOTE_PLAN_BLOCKED")["detail"] == expected
        finally:
            crm.replace_for_test(original)
    assert desk.quote_step(case, SALES).status_code == 201


def test_a_later_contract_does_not_rebind_an_existing_quote(desk):
    case = desk.offered("later", sent=False)

    def later(state):
        new = replace(state.contracts[desk.world.tenant_id, desk.member["contract_id"]], id=str(uuid4()),
                      effective_at=utc_now() + MINUTE)
        state.contracts[desk.world.tenant_id, new.id] = new

    with desk.altered("M02", later):
        assert desk.view(case)["quote"]["current"]["quote_id"] == case.quote
        assert desk.view(case)["case"]["preceding_contract"]["id"] == desk.member["contract_id"]


# The original contract, the service and the source of the terms


@contextmanager
def moved_contract(desk, case):
    """M10 names a second contract of the same customer, with the same service and dates."""
    tenant, moved = desk.world.tenant_id, str(uuid4())

    def twin(state):
        state.contracts[tenant, moved] = replace(state.contracts[tenant, desk.member["contract_id"]], id=moved)
        for row in [s for s in state.contract_services.values() if s.contract_id == desk.member["contract_id"]]:
            extra = replace(row, id=str(uuid4()), contract_id=moved)
            state.contract_services[tenant, extra.id] = extra

    def name(state):
        state.opportunities[tenant, case.id].contract_service_id = moved

    with desk.altered("M02", twin), desk.altered("M10", name):
        yield moved


def test_a_case_moved_to_another_contract_shows_nothing_of_the_earlier_quote(desk):
    case = scenario(desk, "accepted")
    desk.sign_quote(case, "withdraw", "合成內部理由")
    stored, application = desk.stored(case), desk.view(case, OPS)["quote"]["application_id"]
    with moved_contract(desk, case) as moved:
        for persona in (OPS, SALES, CHECKER):
            view = desk.view(case, persona)
            assert view["case"]["preceding_contract"]["id"] == moved
            assert view["quote"] == {"blocked": "quote_binding_mismatch"}
            assert application not in json.dumps(view) and stored.snapshot.digest not in json.dumps(view)
        for persona, method, path in ((OPS, "GET", "/acceptance"), (OPS, "GET", "/preview"), (SALES, "GET", "")):
            refused(desk.send(persona, method, f"/quotes/{case.quote}{path}", version=stored.version), 404,
                    "QUOTE_NOT_FOUND")
    assert desk.view(case, OPS)["quote"]["application_id"] == application and desk.stored(case) == stored


def test_a_contract_named_by_m10_is_never_replaced_by_another_one(desk):
    named = desk.case("named", contract=desk.member["contract_id"])
    desk.approved_plan(named)
    desk.file_terms(named)
    assert desk.quote_step(named, SALES).status_code == 201

    foreign = str(uuid4())

    def other_customer(state):
        row = state.contracts[desk.world.tenant_id, desk.member["contract_id"]]
        state.contracts[desk.world.tenant_id, foreign] = replace(row, id=foreign, customer_id=str(uuid4()))

    with desk.altered("M02", other_customer):
        for contract in (str(uuid4()), foreign):
            case = desk.case("wrong-contract", contract=contract)
            desk.approved_plan(case)
            desk.file_terms(case)
            body = desk.view(case)
            assert body["case"]["preceding_contract"] is None
            assert body["quote"] == {"blocked": "preceding_contract_mismatch"}
            refused(desk.propose(case), 404, "QUOTE_NOT_FOUND")


def test_terms_filed_for_another_case_or_service_open_nothing(desk):
    first, second = desk.case("terms-a"), desk.case("terms-b")
    twin = desk.case("terms-a-again", service=first.service)
    desk.approved_plan(first)
    foreign = desk.file_terms(first)
    for other in (second, twin):
        desk.company.inbox["terms", other.id] = [foreign]
        assert desk.view(other)["quote"]["options"] == [{"kind": "new_service", "refused": "terms_mismatch"}]
        refused(desk.propose(other), 409, "QUOTE_TERMS_MISMATCH")
        refused(desk.send(SALES, "GET", "/quotes/" + other.quote), 404, "QUOTE_NOT_FOUND")
    # Filed for the right case, but for a service it is not about or as a next term of nothing.
    original = desk.company.terms[foreign]
    for wrong in ({"terms": replace(original.terms, relationship="next_term")}, {"customer_id": str(uuid4())},
                  {"preceding_contract_id": str(uuid4())}, {"tenant_id": str(uuid4())},
                  {"terms": replace(original.terms, service_code=second.service)}):
        desk.company.terms[foreign] = replace(original, **wrong)
        refused(desk.propose(first), 409, "QUOTE_TERMS_MISMATCH")
    desk.company.terms[foreign] = original
    assert desk.quote_step(first, SALES).status_code == 201


@pytest.mark.parametrize("ending", ["terminated", "due"])
def test_an_ended_contract_stays_readable_and_sells_nothing(desk, ending):
    case = desk.offered("ended-" + ending, sent=False)
    sent = desk.offered("ended-sent-" + ending, sent=False)
    with desk.stopped():
        assert desk.quote_step(sent, OPS).is_success
    delivered = len(desk.provider.sent)

    def end(state):
        row = state.contracts[desk.world.tenant_id, desk.member["contract_id"]]
        if ending == "terminated":
            row.status, row.terminated_at = "terminated", utc_now()
        else:  # registered earlier, and its date has now come
            row.termination_effective_at = utc_now() - MINUTE

    with desk.altered("M02", end):
        body = desk.view(case, OPS)
        assert body["case"]["preceding_contract"]["state"] == "terminated"
        assert body["quote"]["standing"]["blocked"] == "contract_not_effective"
        assert desk.send(SALES, "GET", "/quotes/" + case.quote).json()["status"] == "awaiting_customer"
        assert refused(desk.send(OPS, "GET", f"/quotes/{case.quote}/preview"), 409,
                       "QUOTE_PREVIEW_UNAVAILABLE")["detail"] == "contract_not_effective"
        assert refused(desk.quote_step(case, OPS), 409, "QUOTE_PLAN_BLOCKED")["detail"] == "contract_not_effective"
        desk.world.tick()
        assert len(desk.provider.sent) == delivered
    assert desk.quote_step(case, OPS).json()["status"] == "delivery_requested"


def test_dates_come_from_the_service_the_case_is_about(desk):
    own = desk.case("window", service=synthetic_seed.SERVICE_CODE)
    before = desk.view(own)["case"]
    assert before["quote_kind"] == "next_term" and before["preceding_contract"]["service_start"]
    new = desk.case("window-new")
    assert desk.view(new)["case"]["quote_kind"] == "new_service"

    def second_service(state):
        row = next(s for s in state.contract_services.values() if s.contract_id == desk.member["contract_id"])
        extra = replace(row, id=str(uuid4()), service_code="svc-longer", ends_at=row.ends_at + 200 * DAY)
        state.contract_services[desk.world.tenant_id, extra.id] = extra

    with desk.altered("M02", second_service):
        assert desk.view(own)["case"]["preceding_contract"] == before["preceding_contract"]
        # Two services with different ends. Nobody guesses which one a new service follows.
        assert desk.view(new)["case"]["preceding_contract"]["service_end"] is None

    early = utc_now() + 30 * DAY
    with desk.altered("M02", lambda state: setattr(state.contracts[desk.world.tenant_id, desk.member["contract_id"]],
                                                   "termination_effective_at", early)):
        contract = desk.view(own)["case"]["preceding_contract"]
        assert (contract["state"], contract["service_end"]) == ("effective", early.isoformat())


# Delivery after a restart


def restarted(desk):
    """The same databases and provider in a new process. Nothing kept in memory survives."""
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", admin_root=desk.path.parent / "no-admin"),
                                        authenticator=TwoTenantAuthenticator())
    runtime._synthetic_world = desk.world
    workers = list(desk.world.workers)
    company, assessments = desk.company, Assessments(desk.company)
    sources = PricingSources(quote_repository=SQLiteQuoteRepository(desk.path), plan_repository=desk.books,
                             quotes=company, plans=PlanDesk(company), assessment_authority=assessments,
                             assessment_source=assessments, delivery=desk.provider,
                             application_for=company.application_for, clock=company.now)
    host = install_pricing(runtime, sources)
    desk.world.workers[:] = workers
    return host


def journal(desk, case):
    with desk.quotes.read(principal(OPS), UUID(case.quote)) as tx:
        return tx.journal.entries("delivery")


def test_a_committed_send_is_delivered_by_a_new_process_exactly_once(desk):
    case = desk.offered("restart", sent=False)
    digest, key, tenant = desk.stored(case).snapshot.digest, str(uuid4()), UUID(desk.world.tenant_id)
    with desk.stopped():  # the process ends between the commit and the hand-over
        path, body = f"/quotes/{case.quote}/send", {"digest": digest}
        assert desk.send(OPS, "POST", path, body, version=2, key=key).json()["status"] == "delivery_requested"
        assert digest not in desk.provider.sent and journal(desk, case) == []
        assert desk.view(case, OPS)["quote"]["standing"]["delivery"] == "queued"
        assert desk.send(OPS, "POST", path, body, version=2, key=key).headers["idempotency-replayed"] == "true"
        assert digest not in desk.provider.sent
    restarted(desk).deliver(tenant)
    assert desk.provider.sent[digest][0] == desk.member["customer_id"]
    assert [entry.get("outcome") for entry in journal(desk, case)] == [None, "sent"]
    looked = len(desk.provider.lookups)
    for host in (restarted(desk), restarted(desk)):  # send_once refuses a second hand-over of one digest
        host.deliver(tenant)
    assert len(desk.provider.lookups) == looked
    assert desk.view(case, OPS)["quote"]["standing"]["delivery"] == "confirmed"


def test_a_reserved_send_is_only_looked_up_after_a_restart(desk):
    desk.provider.lost = True
    try:
        case = desk.offered("reserved")
        digest = desk.stored(case).snapshot.digest
        restarted(desk).deliver(UUID(desk.world.tenant_id))
        assert desk.provider.lookups[-1] == digest and len(journal(desk, case)) == 1
        assert desk.view(case, OPS)["quote"]["standing"]["delivery"] == "unconfirmed"
        answered = desk.offered("answered")
        desk.receipt(answered, "unknown")
        assert desk.view(answered, OPS)["quote"]["standing"]["delivery"] == "unconfirmed"
        desk.receipt(answered, "delivered")
        assert desk.view(answered, OPS)["quote"]["standing"]["delivery"] == "confirmed"
    finally:
        desk.provider.lost = False
    restarted(desk).deliver(UUID(desk.world.tenant_id))
    assert journal(desk, case)[-1]["outcome"] == "sent"


def test_reservation_crash_does_not_prove_receipt_or_allow_resend(desk, monkeypatch):
    with desk.stopped():
        case = desk.offered("crash")
    digest = desk.stored(case).snapshot.digest

    def crash(*args):
        raise RuntimeError("before provider call")

    with monkeypatch.context() as patch:
        patch.setattr(desk.provider, "send_once", crash)
        desk.world.tick()
    assert [entry.get("outcome") for entry in journal(desk, case)] == [None]
    for reply in (None, "unknown", "invalid"):
        monkeypatch.setattr(desk.provider, "lookup", lambda key: reply)
        desk.world.tick()
        assert desk.view(case, OPS)["quote"]["standing"]["delivery"] == "unconfirmed"
        assert digest not in desk.provider.sent
    monkeypatch.setattr(desk.company, "offset", desk.company.offset + 10 * DAY)
    desk.sign_quote(case, "withdraw", "查無交付原件")
    assert desk.view(case, CHECKER)["quote"]["work"]["hold"] == "delivery_unknown"
    assert refused(desk.quote_step(case, CHECKER), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "delivery_unknown"


def test_an_unresolved_delivery_stops_new_terms_until_the_original_is_found(desk):
    tenant, before = UUID(desk.world.tenant_id), len(desk.provider.sent)
    desk.provider.lost = True
    try:
        case = desk.offered("timeout")
        stored, digest = desk.stored(case), desk.stored(case).snapshot.digest
        assert desk.view(case, OPS)["quote"]["standing"]["delivery"] == "unconfirmed"
        desk.file_terms(case, amount="37000.00")
        view = desk.view(case)["quote"]
        assert view["hold"] == "delivery_unknown" and view["options"] == []
        assert refused(desk.propose(case), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "delivery_unknown"
        desk.sign_quote(case, "withdraw", "承接容量不足")
        assert desk.view(case, CHECKER)["quote"]["work"]["hold"] == "delivery_unknown"
        assert refused(desk.quote_step(case, CHECKER), 409, "QUOTE_CHANGE_BLOCKED")["detail"] == "delivery_unknown"
        refused(desk.send(OPS, "POST", f"/quotes/{case.quote}/send", {"digest": digest}, version=stored.version), 409,
                "QUOTE_DELIVERY_CONFLICT")
        assert desk.stored(case) == stored
        # The unknown receipt is now the newest action. The document is still looked up by its own digest.
        assert desk.receipt(case, "unknown").json()["status"] == "unknown"
        looked = desk.provider.lookups.count(digest)
        restarted(desk).deliver(tenant)
        assert desk.provider.lookups.count(digest) == looked + 1
    finally:
        desk.provider.lost = False
    for _ in range(2):
        restarted(desk).deliver(tenant)
    assert desk.provider.lookups.count(digest) == looked + 2
    assert desk.provider.attempts.count(digest) == 1
    assert [entry.get("outcome") for entry in journal(desk, case)] == [None, "sent"]
    assert len(desk.provider.sent) == before + 1
    assert desk.view(case, OPS)["quote"]["standing"]["delivery"] == "confirmed"


def test_a_receipt_before_the_hand_over_does_not_lose_the_document(desk):
    case = desk.offered("early-receipt", sent=False)
    digest, tenant = desk.stored(case).snapshot.digest, UUID(desk.world.tenant_id)
    with desk.stopped():
        assert desk.quote_step(case, OPS).is_success
        assert desk.receipt(case, "unknown").is_success
        assert digest not in desk.provider.sent
    for _ in range(2):
        restarted(desk).deliver(tenant)
    assert digest in desk.provider.sent and [e.get("outcome") for e in journal(desk, case)] == [None, "sent"]


def test_a_replaced_version_is_never_delivered_after_a_restart(desk):
    case = desk.offered("replaced", sent=False)
    digest = desk.stored(case).snapshot.digest
    with desk.stopped():
        assert desk.quote_step(case, OPS).is_success
        desk.file_terms(case, amount="35000.00")
        assert desk.quote_step(case, SALES).json()["number"] == 2
    restarted(desk).deliver(UUID(desk.world.tenant_id))
    assert digest not in desk.provider.sent and journal(desk, case) == []


# A platform without the synthetic world


def test_a_formal_platform_reports_an_unread_application_as_unknown(tmp_path):
    """No synthetic providers. M10, M02 and UC-04 answer through injected readers or not at all."""
    company = Company(str(principal(SALES).tenant_id))
    customer, contract, opportunity = (str(uuid4()) for _ in range(3))
    service = "svc-formal"
    case = SimpleNamespace(id=opportunity, service=service, owner=SALES, plan=str(plan_id_for(company.tenant, service)),
                           quote=str(quote_id_for(company.tenant, opportunity)))
    facts = PricingCase(
        tenant_id=company.tenant, opportunity_id=opportunity, customer_id=customer,
        owner_actor_id=principal(SALES).actor_id, kind="renewal", state="open", service_code=service,
        named_contract_id=contract, preceding_contract_id=contract, preceding_state="effective",
        preceding_services=frozenset({service}), preceding_service_start=utc_now() - 100 * DAY,
        preceding_service_end=utc_now() + 200 * DAY, active_services=frozenset({service}), contact_block=None)
    application = str(uuid4())
    progress = {
        "application_id": application, "application_version": 1, "state": "draft", "preceding_contract_id": contract, "package_version_id": "package-4",
        "fixed_total": {"amount": "36000.00", "currency": "TWD"}, "billing_interval": "year",
        "customer_signature": {"state": "pending"}, "company_acceptance": "pending", "payment": {"state": "pending"},
        "checks": {"kyc": "pending", "suitability": "pending", "business_clearance": "pending"},
        "contract_state": None, "contract_id": None}
    held = {"tenant_id": company.tenant, "application_id": application,
            "customer_id": customer, "package_version_id": "package-4", "preceding_contract_id": contract,
            "service_selections": [{"service_code": service, "offer_version": "offer-formal", "billing_interval": "year",
                                    "tax_mapping_version": "tax-3", "quantity": 1,
                                    "quoted_price": {"amount": "36000.00", "currency": "TWD"}}]}
    reader = SimpleNamespace(progress=lambda tenant, uid, *, customer: progress,
                             records=lambda tenant, uid: ({**held, "application_version": 1}, held))
    path, books, provider = tmp_path / "q.sqlite3", PlanBooks(), Provider()

    @contextmanager
    def platform(**sources):
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False,
                                                          admin_root=tmp_path / "no-admin"),
                                            authenticator=TwoTenantAuthenticator())
        assert existing_world(runtime) is None
        supplied = PricingSources(
            quote_repository=SQLiteQuoteRepository(path), plan_repository=books, quotes=company, plans=PlanDesk(company),
            delivery=provider, clock=company.now,
            cases=SimpleNamespace(find=lambda tenant, uid: facts), **sources)
        if hasattr(PlatformRuntime, "pricing_sources"):
            runtime.pricing_sources = supplied
        host = install_pricing(runtime, supplied)
        with TestClient(create_app(runtime)) as client:
            desk = Desk.__new__(Desk)
            desk.client, desk.company, desk.books, desk.provider = client, company, books, provider
            desk.quotes, desk.world = SQLiteQuoteRepository(path), SimpleNamespace(tenant_id=company.tenant)
            desk.config, desk.member = {"package_id": "package-4"}, {"customer_id": customer, "contract_id": contract}
            yield desk, host

    def acceptance(desk):
        reply = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=desk.stored(case).version)
        assert reply.status_code == 200, reply.text
        return reply.json()

    with platform() as (desk, host):
        desk.approved_plan(case, relationship="next_term", offer_version="offer-formal")
        desk.file_terms(case)
        assert desk.quote_step(case, SALES).status_code == 201
        desk.sign_quote(case)
        assert desk.quote_step(case, CHECKER).is_success and desk.quote_step(case, OPS).is_success
        host.deliver(UUID(company.tenant))
        assert len(provider.sent) == 1
        assert desk.receipt(case, "accepted").is_success
        # No binding source and no reader. The consent is real, the application is unknown.
        unknown = acceptance(desk)
        assert unknown["accepted"] and unknown["application_conditions"] == ["unknown"]
        assert "application_id" not in desk.view(case, OPS)["quote"]
    company.applications[company.tenant, customer, opportunity, case.quote,
                         desk.stored(case).snapshot.digest] = application
    with platform(application_for=company.application_for) as (desk, _):  # a binding, but nothing that can read it
        assert acceptance(desk) == unknown
        assert desk.view(case, OPS)["quote"]["status"] == "accepted"
    with platform(application_for=company.application_for, applications=reader) as (desk, _):
        assert acceptance(desk)["application_id"] == application
        assert desk.view(case, OPS)["quote"]["application_id"] == application
        # A reader that answers with another case or another tenant opens nothing.
        refused(desk.send(OPS, "GET", "/workspaces/" + str(uuid4())), 404, "PRICING_CASE_NOT_FOUND")
        refused(desk.send(OPS, "GET", "/workspaces/" + opportunity, prefix="qa-other-tenant "), 404,
                "PRICING_CASE_NOT_FOUND")


# What each role can see and choose


def test_a_reading_is_shown_with_its_own_version_and_only_while_it_is_valid(desk):
    case = desk.case("versions")
    desk.approved_plan(case)
    desk.company.load[case.service] = {"committed": 3, "next_available_on": date(2027, 3, 1)}
    desk.file_plan(case, "revise_service_plan", amount="39000.00", capacity_limit=100, capacity_unit="小時",
                   waitlist_rule="依需求時數排序")
    assert desk.plan_step(case, SALES).json()["number"] == 2
    plan = desk.send(SALES, "GET", "/plans/" + case.plan).json()
    selling = plan["selling"]
    assert (plan["terms"]["capacity_limit"], plan["terms"]["capacity_unit"]) == (100, "小時") and "capacity" not in plan
    assert (selling["status"], selling["capacity"]["committed"]) == ("capacity_insufficient", 3)
    assert selling["terms"]["capacity_limit"] == 3 and selling["terms"]["capacity_unit"] == PLAN_TERMS.capacity_unit
    assert selling["terms"]["waitlist_rule"] == PLAN_TERMS.waitlist_rule

    now = desk.company.now()
    for bad in ({"committed": 9, "observed_at": now - 2 * MINUTE, "valid_until": now - MINUTE},
                {"committed": 9, "version_digest": "0" * 64}, {"committed": 9, "basis_ids": ()}):
        desk.company.load[case.service] = bad
        selling = desk.send(SALES, "GET", "/plans/" + case.plan).json()["selling"]
        assert selling["status"] == "source_unavailable" and "capacity" not in selling


def test_an_operator_can_tell_every_outcome_apart_without_internal_figures(desk):
    seen = {}
    for name, status in (("awaiting", "awaiting_customer"), ("receipt-unknown", "unknown"), ("rejected", "rejected"),
                         ("expired", "expired"), ("accepted", "accepted")):
        case = scenario(desk, name)
        view = desk.view(case, OPS)
        standing = view["quote"]["standing"]
        check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=desk.stored(case).version).json()
        assert view["quote"]["status"] == check["status"] == status
        assert check["accepted"] is (name == "accepted") and standing["delivery"] == "confirmed"
        seen[name] = (status, tuple(r["outcome"] for r in standing["receipts"]), standing["customer_reason"])
        text = json.dumps([view, check], ensure_ascii=False)
        assert not [private for private in INTERNAL if private in text]
        assert "band" not in view["quote"] and "options" not in view["quote"]
    assert len(set(seen.values())) == 5 and seen["rejected"][2] == "太貴"

    # Lost capacity after the consent is an obstacle, never a missing answer.
    company = desk.company
    company.load[synthetic_seed.SERVICE_CODE] = {"committed": 3}
    try:
        check = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=desk.stored(case).version).json()
        assert (check["accepted"], check["blocked"]) == (True, "capacity_insufficient") and check["application_id"]
        assert desk.view(case, OPS)["quote"]["standing"]["blocked"] == "capacity_insufficient"
    finally:
        company.load.clear()


def test_sales_pick_one_filed_original_and_a_return_names_the_items_to_change(desk):
    case = desk.case("choice", service=synthetic_seed.SERVICE_CODE)
    desk.member_plan(case)
    keep = desk.file_terms(case)
    proposal = desk.file_terms(case, amount="38000.00", add=True)
    options = desk.view(case)["quote"]["options"]
    assert [(o["kind"], o["work"]["terms_ref"], o["work"]["document"]["fixed_price"]["amount"]) for o in options] == [
        ("next_term", keep, "36000.00"), ("next_term", proposal, "38000.00")]
    assert all(o["policy"] == "approved" and o["band"] for o in options)
    assert desk.quote_step(case, SALES, option=1).status_code == 201
    assert desk.stored(case).snapshot.terms.amount == "38000.00"

    desk.sign_quote(case, "return", "金額高於核定範圍", fields=("amount", "start_condition"))
    assert desk.view(case, CHECKER)["quote"]["work"]["fields"] == ["amount", "start_condition"]
    assert desk.quote_step(case, CHECKER).json()["status"] == "returned"
    assert desk.send(SALES, "GET", "/quotes/" + case.quote).json()["returned_fields"] == ["amount", "start_condition"]
    desk.file_terms(case, amount="37000.00")
    assert desk.view(case)["quote"]["options"][0]["unchanged"] == ["start_condition"]
    refused(desk.propose(case), 409, "QUOTE_DECISION_INVALID")  # one named item is unchanged
    desk.file_terms(case, amount="37000.00", start_condition="原約期滿次日開始")
    [option] = desk.view(case)["quote"]["options"]
    assert {d["field"]: (d["before"], d["after"]) for d in option["diff"]}["amount"] == ("38000.00", "37000.00")
    assert desk.quote_step(case, SALES).json()["number"] == 2


def test_a_changed_need_is_reported_until_the_assessment_is_saved_again(desk):
    case = desk.case("need")
    desk.assess(case, "better")
    url = f"/opportunities/{case.id}/assessment"
    assert desk.view(case)["assessment"]["stale"] is False
    desk.send(SALES, "POST", url, {"choice": "proposal", "version": "0"}, version='"read-1"')
    assert desk.view(case)["assessment"]["stale"] is False
    desk.assess(case, "better", "read-2")
    assert desk.view(case)["assessment"]["stale"] is True
    assert desk.send(SALES, "POST", url, {"choice": "original", "version": "1"}, version='"read-2"').is_success
    assert desk.view(case)["assessment"]["stale"] is False


def test_terms_never_rest_on_a_need_that_has_changed(desk):
    case = desk.case("moved-need")
    url = f"/opportunities/{case.id}/assessment"
    desk.approved_plan(case)

    def save(version, revision):
        body = {"choice": "original", "version": str(version)}
        assert desk.send(SALES, "POST", url, body, version=f'"{revision}"').is_success

    def stopped(reply):
        assert refused(reply, 409, "QUOTE_PLAN_BLOCKED")["detail"] == "need_changed"

    desk.assess(case, "better")
    save(0, "read-1")
    desk.file_terms(case)
    desk.assess(case, "better", "read-2")
    assert desk.view(case)["assessment"]["stale"] is True
    stopped(desk.propose(case))  # a page opened before the change
    refused(desk.send(SALES, "GET", "/quotes/" + case.quote), 404, "QUOTE_NOT_FOUND")
    save(1, "read-2")
    assert desk.propose(case).status_code == 201

    # The need moves again while the version waits. Saving a new assessment does not renew the old version.
    desk.sign_quote(case)
    desk.assess(case, "better", "read-3")
    stopped(desk.quote_step(case, CHECKER))
    save(2, "read-3")
    stopped(desk.quote_step(case, CHECKER))
    desk.file_terms(case)
    assert desk.propose(case).json()["number"] == 2
    desk.sign_quote(case)
    assert desk.quote_step(case, CHECKER).json()["status"] == "awaiting_customer"

    sent = len(desk.provider.sent)
    desk.assess(case, "better", "read-4")
    assert desk.view(case, OPS)["quote"]["standing"]["blocked"] == "need_changed"
    assert refused(desk.send(OPS, "GET", f"/quotes/{case.quote}/preview"), 409,
                   "QUOTE_PREVIEW_UNAVAILABLE")["detail"] == "need_changed"
    stopped(desk.quote_step(case, OPS))
    assert len(desk.provider.sent) == sent
    save(3, "read-4")
    desk.file_terms(case)
    assert desk.propose(case).json()["number"] == 3
    desk.sign_quote(case)
    assert desk.quote_step(case, CHECKER).is_success and desk.quote_step(case, OPS).is_success
    assert len(desk.provider.sent) == sent + 1
    # The customer has the document. A later change cannot undo the answer to it.
    desk.assess(case, "better", "read-5")
    assert desk.receipt(case, "accepted").json()["status"] == "accepted"
    assert desk.view(case, OPS)["quote"]["standing"]["blocked"] is None


@pytest.mark.parametrize("state", ["unknown", "restricted"])
def test_a_recorded_need_is_enough_when_no_result_can_be_assessed(desk, state):
    never = desk.case("need-" + state)
    desk.approved_plan(never)
    desk.assess(never, state)
    desk.file_terms(never)
    assert desk.view(never)["assessment"]["need_only"] is False
    assert desk.propose(never).status_code == 201

    # The saved assessment cannot be made again. The need M10 records and the approved plan take over, in the open.
    case = desk.case("need-again-" + state)
    desk.approved_plan(case)
    desk.assess(case, "better")
    assert desk.send(SALES, "POST", f"/opportunities/{case.id}/assessment", {"choice": "proposal", "version": "0"},
                     version='"read-1"').is_success
    desk.assess(case, state, "read-2")
    view = desk.view(case)["assessment"]
    assert (view["stale"], view["need_only"]) == (False, True)
    desk.file_terms(case)
    assert desk.propose(case).status_code == 201
    # The amount is the one the company filed, not the assessed proposal.
    assert desk.stored(case).snapshot.terms.amount == "36000.00" and desk.stored(case).assessment is None


def test_an_unreadable_assessment_source_is_no_permission_to_go_on(desk, monkeypatch):
    case = desk.case("need-outage")
    desk.approved_plan(case)
    desk.assess(case, "better")
    desk.send(SALES, "POST", f"/opportunities/{case.id}/assessment", {"choice": "proposal", "version": "0"},
              version='"read-1"')
    desk.file_terms(case)
    kept = desk.company.assessments.pop(case.id)
    monkeypatch.setattr(Assessments, "current", lambda *args: (_ for _ in ()).throw(TimeoutError()))
    refused(desk.propose(case), 503, "QUOTE_AUTHORITY_UNAVAILABLE")
    monkeypatch.undo()
    desk.company.assessments[case.id] = kept
    assert desk.propose(case).status_code == 201


# Steward patch


def assemble(target):
    """Copy the files Git would commit and apply the steward patch to the copy only."""
    names = subprocess.check_output(["git", "ls-files", "-coz", "--exclude-standard"], cwd=REPO).decode().split("\0")
    for name in names:
        source = REPO / name
        if name and source.is_file() and not source.is_symlink():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target / name)
    modules = REPO / "apps/admin/node_modules"
    if modules.is_dir():
        (target / "apps/admin/node_modules").symlink_to(modules.resolve())
    environment = {**os.environ, "GIT_CEILING_DIRECTORIES": str(target.parent)}
    subprocess.run(["git", "apply", PATCH], cwd=target, env=environment, check=True)
    return target


@pytest.mark.skipif(hasattr(PlatformRuntime, "pricing_sources"), reason="already running inside the assembled copy")
def test_the_same_cases_pass_from_the_formal_entry_with_the_steward_patch(tmp_path):
    copy = tmp_path / "assembled"
    copy.mkdir()
    assemble(copy)
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join((".", "apps/api/src"))}
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short",
                          "tests/modules/pricing/test_ux5_workspace_host.py"], cwd=copy, env=environment,
                         capture_output=True, text=True)
    assert run.returncode == 0, run.stdout[-6000:] + run.stderr[-2000:]
    assert " passed, 1 skipped" in run.stdout and "failed" not in run.stdout


# Bridge for ux5-workspace-browser.mjs


def effective_conversion(desk, case):
    desk.receipt(case, "delivered")
    desk.receipt(case, "accepted")
    seed = ExistingApplication(desk, desk.apply_for(case))
    contract = synthetic_seed.onboard_customer(seed, desk.config, "member-a", "合成原契約會員", "+886900008620")
    desk.member.pop("next_application")
    tenant = desk.world.tenant_id
    assert desk.world.modules["M02"].repository.snapshot().contracts[tenant, contract["contract_id"]].status == "effective"

    def convert(state):
        state.opportunities[tenant, case.id].status = "converted"

    desk.world.modules["M10"].repository.atomic(convert)


def test_effective_conversion_has_no_sales_warning(tmp_path):
    desk = Desk(tmp_path / "effective.sqlite3")
    with desk.client:
        check_effective_conversion(desk)


def check_effective_conversion(desk):
    case = desk.renewal("converted")
    effective_conversion(desk, case)
    quote = desk.view(case, OPS)["quote"]
    reply = desk.send(OPS, "GET", f"/quotes/{case.quote}/acceptance", version=desk.stored(case).version).json()
    assert reply["contract_impact"] == quote["contract_impact"] == "contract_review"
    assert "blocked" not in reply and quote["standing"]["blocked"] is None


@pytest.mark.parametrize("persona", [SALES, OTHER])
def test_operator_with_sales_role_only_sees_assigned_internal_data(desk, monkeypatch, persona):
    case = desk.offered("dual", sent=False)
    desk.assess(case, "better")
    authenticate = desk.runtime.authenticator.authenticate

    def dual(request):
        actor = authenticate(request)
        return replace(actor, roles=frozenset({"sales", "contract_operator"}))

    monkeypatch.setattr(desk.runtime.authenticator, "authenticate", dual)
    view = desk.view(case, persona)
    quote = view["quote"]
    assigned = persona == SALES
    assert bool(view["plans"]) == bool(view["assessment"]) == ("band" in quote) == assigned
    assert ("options" in quote) == assigned
    assert set(quote["allowed_actions"]) == ({"preview_quote", "check_accepted_quote", "send_quote"}
        | ({"create_quote", "read_quote", "revise_quote"} if assigned else set()))
    assert desk.send(persona, "GET", "/quotes/" + case.quote).status_code == (200 if assigned else 403)


def test_operator_sees_actual_recipient(desk):
    case = desk.offered("recipient", sent=False)
    quote = desk.view(case, OPS)["quote"]
    preview = desk.send(OPS, "GET", f"/quotes/{case.quote}/preview").json()
    assert desk.quote_step(case, OPS).is_success
    customer, document = desk.provider.sent[desk.stored(case).snapshot.digest]
    assert preview.pop("customer_id") == quote["customer_id"] == customer == desk.member["customer_id"]
    assert preview == document


def scenario(desk, name):
    """Prepare one state with the same steps the tests above check, and return the case."""
    company = desk.company
    if name == "draft":
        case = desk.case(name)
        desk.file_plan(case, capacity_limit=None)
        desk.plan_step(case, SALES)
    elif name in ("effective", "capacity", "superseded", "outage"):
        case = desk.case(name)
        desk.approved_plan(case)
        if name == "capacity":
            company.load[case.service] = {"committed": 3, "next_available_on": date(2027, 3, 1)}
        if name == "superseded":
            company.offset += 100 * DAY
    elif name in ("trial", "band"):
        case = desk.case(name)
        desk.approved_plan(case)
        desk.file_terms(case, policy=name != "trial", exceeds=name == "band", amount="48000.00")
        desk.assess(case, "better")
    elif name in ("unknown", "declining", "restricted"):
        case = desk.case(name)
        desk.assess(case, name)
    elif name == "changed":
        case = desk.case(name)
        desk.assess(case, "better")
        desk.send(SALES, "POST", f"/opportunities/{case.id}/assessment", {"choice": "proposal", "version": "0"},
                  version='"read-1"')
        desk.assess(case, "better", "read-2")
    elif name in ("journey", "assessed"):
        case = desk.case(name)
        desk.approved_plan(case)
        desk.file_terms(case)
        if name == "assessed":
            desk.assess(case, "better")
            desk.send(SALES, "POST", f"/opportunities/{case.id}/assessment", {"choice": "original", "version": "0"},
                      version='"read-1"')
    elif name == "approved":
        case = desk.offered(name, sent=False)
    elif name in ("awaiting", "accepted", "rejected", "expired", "receipt-unknown"):
        case = (desk.renewal if name == "accepted" else desk.offered)(name)
        if name == "expired":
            desk.receipt(case, "delivered")
            company.offset += 4 * DAY
        else:
            desk.receipt(case, "delivered")
        if name == "accepted":
            desk.receipt(case, "accepted")
            desk.apply_for(case)
        if name == "rejected":
            desk.receipt(case, "rejected", reason="太貴")
        if name == "receipt-unknown":
            desk.receipt(case, "unknown")
    elif name == "refused":
        first = desk.offered(name)
        desk.receipt(first, "rejected", reason="無新增需求")
        case = desk.case(name, OTHER, first.service)
        desk.file_terms(case)
    elif name == "refused-late":
        first = desk.offered(name)
        case = desk.case(name, OTHER, first.service)
        case.first = first
        desk.file_terms(case)
    elif name == "new-plan":
        case = desk.case(name)
        desk.file_plan(case, capacity_limit=None)
    elif name == "versions":
        case = desk.case(name)
        desk.approved_plan(case)
        company.load[case.service] = {"committed": 3}
        desk.file_plan(case, "revise_service_plan", capacity_limit=100, capacity_unit="小時", waitlist_rule="依需求時數排序")
        desk.plan_step(case, SALES)
    elif name == "renewal":
        case = desk.case(name, service=synthetic_seed.SERVICE_CODE)
        desk.member_plan(case)
        desk.assess(case, "better")
        desk.file_terms(case)
        desk.file_terms(case, amount="38000.00", add=True)
    elif name == "signed":
        case = desk.renewal(name)
        effective_conversion(desk, case)
        desk.sign_quote(case, "withdraw", "客戶要求取消")
        desk.file_terms(case, amount="35000.00")
    elif name == "mismatched":
        case = desk.renewal(name, amount="37000.00")
        desk.receipt(case, "accepted")
        desk.apply_for(case)
    elif name == "wrong-contract":
        case = desk.case(name, contract=str(uuid4()))
    else:
        raise ValueError(name)
    return case


def serve(listen):
    if listen and (os.environ.get("GITHUB_ACTIONS"), os.environ.get("RUNNER_ENVIRONMENT")) != ("true", "github-hosted"):
        raise SystemExit("a listener is allowed only on a hosted runner")
    assert ROOT == REPO and hasattr(PlatformRuntime, "pricing_sources"), "run inside the assembled copy"
    with TemporaryDirectory() as folder, socket.socket() as sock:
        admin = REPO / "pricing-admin" if listen else None
        if listen:
            assert admin.resolve().parent == REPO and (admin / "index.html").is_file()
        desk = Desk(Path(folder) / "quotes.sqlite3", admin_root=admin)
        assert desk.formal
        cases, origin, server, moved = {}, "", None, None
        if listen:
            import uvicorn

            sock.bind(("127.0.0.1", 0))
            origin = "http://127.0.0.1:%d" % sock.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(desk.app, access_log=False, lifespan="off", log_level="warning"))
            Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True).start()
        books, unchanged = desk.business(), True

        def act(request):
            nonlocal books, unchanged, moved
            name = request["do"]
            if name == "scenario":
                # Preparing a signed contract changes M02 on purpose. Only what people do on screen is compared.
                unchanged = unchanged and desk.business() == books
                case = cases[request["name"]] = scenario(desk, request["name"])
                books = desk.business()
                return {"id": case.id, "customer": desk.member["customer_id"], "sent": len(desk.provider.sent)}
            case = cases.get(request.get("name"))
            if name == "http":
                reply = desk.client.request(request["method"], request["path"], headers=request["headers"],
                                            content=request.get("body"), follow_redirects=False)
                return {"status": reply.status_code, "headers": reply.headers.multi_items(),
                        "body": b64encode(reply.content).decode()}
            if name == "sign":
                desk.sign_quote(case, request.get("action", "approve"), request.get("reason", "合成內部理由"),
                                fields=request.get("fields", ()))
            elif name == "terms":
                desk.file_terms(case, **request["terms"])
            elif name == "step":  # the same case on somebody else's screen
                assert desk.quote_step(case, request["persona"]).is_success
            elif name == "clear":
                desk.company.inbox.pop(("terms", case.id), None)
                desk.company.plan_inbox.pop(case.service, None)
            elif name == "plan":
                desk.file_plan(case, request["operation"], **request.get("terms", {}))
            elif name == "sign_plan":
                desk.sign_plan(case, request["action"], request.get("reason"))
            elif name == "later":
                desk.company.offset += timedelta(**request["by"])
            elif name == "load":
                now = desk.company.now()
                desk.company.load[case.service] = {"committed": request["committed"], **(
                    {"observed_at": now - 2 * MINUTE, "valid_until": now - MINUTE} if request.get("lapsed") else
                    {"observed_at": now, "valid_until": now + timedelta(seconds=request["seconds"])}
                    if "seconds" in request else {})}
            elif name == "assess":
                desk.assess(case, request["state"], request["revision"])
            elif name == "apply":
                return {"application": desk.apply_for(case)}
            elif name == "receipt":
                assert desk.receipt(getattr(case, "first", case), request["outcome"], reason=request.get("reason")).is_success
            elif name == "consent":  # the customer answers a version that is no longer the current offer
                with desk.quotes.read(principal(CHECKER), UUID(case.quote)) as tx:
                    answered = tx.load(request["answered"])[0]
                before = desk.stored(case)
                reply = desk.receipt(case, "accepted", quote=answered)
                return {"status": reply.status_code, "code": reply.json()["code"], "advanced": desk.stored(case) != before}
            elif name == "provider":
                desk.provider.lost = request["lost"]
            elif name == "restart":  # a new process on the same databases takes over the delivery
                restarted(desk).deliver(UUID(desk.world.tenant_id))
            elif name == "contract":
                if request["moved"]:
                    moved = moved_contract(desk, case)
                    moved.__enter__()
                elif moved:
                    moved, done = None, moved
                    done.__exit__(None, None, None)
            elif name == "outage":
                desk.books.down = request["on"]
            elif name == "effects":
                return {"unchanged": unchanged and desk.business() == books, "sent": len(desk.provider.sent),
                        "attempts": desk.provider.attempts, "lookups": desk.provider.lookups,
                        "failures": len(desk.world.failures)}
            else:
                raise ValueError(name)
            return {}

        with desk.client:
            print(json.dumps({"origin": origin}), flush=True)
            for line in sys.stdin:
                print(json.dumps(act(json.loads(line)), default=str), flush=True)
        if server:
            server.should_exit = True


if __name__ == "__main__":
    if sys.argv[1] == "assemble":
        assemble(Path(sys.argv[2]).resolve())
    else:
        serve("--listen" in sys.argv)
