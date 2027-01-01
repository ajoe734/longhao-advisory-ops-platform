"""UC-13-A to E through compose_pricing and the mounted HTTP routes, beside a real synthetic world.

Cases already proven elsewhere are cited in ux5-pricing-subflow-behavior.md, not repeated.
Tests marked ``gap`` assert the specified result and fail today for that reason only: a
broken setup raises something other than AssertionError, and a fixed product turns the
strict xfail into a failure so the marker has to be removed.
Every price, policy, plan, approval and receipt here is synthetic. None is company policy.
"""
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
import json
import sqlite3
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.types import CommandResult
from test_ux5_plan_versions import decision
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from modules.pricing.assessment_service import DisclosurePolicy
from modules.pricing.commands import QuoteScope
from modules.pricing.composition import compose_pricing
from modules.pricing.plans import _months_after
from modules.pricing.quotes import VerifiedPolicy, VerifiedReceipt, VerifiedReview
from modules.pricing.repository import SQLiteQuoteRepository
from qa.test_ux_v4_compliance import CompanyAuthorityFixture
from qa.test_ux_v4_matching import TwoTenantAuthenticator
from qa.test_ux_v4_subscriptions import SubscriptionSeeder
from test_ux5_assessment_authority import EVIDENCE, GRANT, REF, SNAPSHOT, FakeAuthority, FakeSource
from test_ux5_plan_versions import (
    HOUR, KINDS, LIVE, NOW, QUOTE_TERMS, TERMS as PLAN_TERMS, Plan, basis, blocked, decide, reading, submit,
)
from test_ux5_quote_commands import Sources, application_service


SALES, OTHER_SALES, CHECKER = "sales", "sales-2", "sales-supervisor"
OPS, ADAPTER = "contract-operator", "legendflow-adapter"
QUOTES = "/pricing/quotes"
END = QUOTE_TERMS.valid_until


def gap(reason):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


class BrokenSetup(Exception):
    """Keeps a failing precondition from being counted as a reproduced gap."""


def ok(response, status=None):
    if not response.is_success or (status and response.status_code != status):
        raise BrokenSetup(response.status_code, response.text)
    return response.json()


def actor_id(persona):
    return PERSONAS_BY_KEY[persona].principal().actor_id


def active(host, terms=PLAN_TERMS):
    """An approved plan of the quote's own tenant."""
    tenant = host.world.tenant_id
    return decide(submit(Plan.draft(
        tenant_id=tenant, plan_id="plan-a", terms=terms, maker_id="maker-a", now=NOW,
        bases=tuple(basis(terms, kind, tenant_id=tenant) for kind in KINDS))))


class Originals(Sources):
    """The server-side originals, including the plan every sale step must pass."""

    def __init__(self):
        super().__init__()
        self.now = LIVE
        self.terms = {"terms-1": QUOTE_TERMS, "terms-2": replace(QUOTE_TERMS, amount="1350.00")}
        self.service_plan, self.availability = None, {}
        self.contact_allowed = True

    store = None
    active_codes = frozenset()
    progress = None

    def sale_rights(self, scope, terms):
        return self.contact_allowed, self.active_codes

    def allowed(self, actor, uid, operation):
        return True

    def content(self, actor, uid, ref):
        return PLAN_TERMS, tuple(basis(PLAN_TERMS, k, tenant_id=str(actor.tenant_id), plan_id=str(uid))
                                 for k in KINDS)

    def decision(self, actor, plan, ref):
        return decision(plan, ref, self.now, actor_id=str(actor.actor_id), evidence_id=ref)

    def plan_availability(self, plan):
        return reading(plan, self.now, **self.availability)

    def plan(self, scope, terms):
        plan = self.store.load() if self.store else self.service_plan
        return plan, plan and reading(plan, self.now, **self.availability)


def preceding_service_end(host, contract_id):
    """Read the effective contract's latest service end from the trusted M02 repository."""
    contract = host.world.modules["M02"].repository.snapshot().contracts.get((host.world.tenant_id, contract_id))
    if contract is None or contract.status != "effective":
        return None
    ends = [datetime.fromisoformat(row["ends_at"].replace("Z", "+00:00"))
            for row in contract.terms_snapshot.get("service_windows", ())]
    return max(ends) if ends else None


class Case:
    """One quote on its own opportunity. Each write goes through HTTP and remembers the reply."""

    def __init__(self, host, originals, customer, contract):
        self.host, self.originals = host, originals
        self.id, self.version, self.digest, self.approval = str(uuid4()), 0, None, None
        self.customer, self.contract = customer, contract
        self.settled = host.settled
        self.assign(SALES, str(uuid4()))

    def assign(self, owner, opportunity):
        self.opportunity = opportunity
        self.originals.binding = QuoteScope(
            self.host.world.tenant_id, opportunity, self.customer, self.contract, actor_id(owner),
            preceding_service_end=preceding_service_end(self.host, self.contract),
            cleared_refusals=self.settled,
        )

    def send(self, persona, method, path, body=None, *, version=None, key=None, prefix=""):
        headers = {"Authorization": prefix + PERSONAS_BY_KEY[persona].authorization}
        if method != "GET":
            headers["Idempotency-Key"] = key or str(uuid4())
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return self.host.client.request(method, "/api/v1" + path, json=body, headers=headers)

    def write(self, persona, suffix, body, **options):
        response = self.send(persona, "POST", f"{QUOTES}/{self.id}{suffix}", body,
                             **{"version": self.version, **options})
        if response.is_success and response.headers["idempotency-replayed"] == "false":
            self.version, self.digest = response.json()["version"], response.json()["digest"]
        return response

    def create(self, persona=SALES, terms="terms-1", **options):
        return self.write(persona, "", {"opportunity_id": self.opportunity, "terms_ref": terms}, **options)

    def revise(self, terms="terms-2", **options):
        return self.write(SALES, "/revisions", {"terms_ref": terms}, **options)

    def review(self, action="approve", reason=None, persona=CHECKER, **options):
        evidence = str(uuid4())
        self.originals.reviews[evidence] = VerifiedReview(
            quote_digest=self.digest, evidence_id=evidence, actor_id=str(actor_id(CHECKER)),
            authority_ref="synthetic-band", action=action, decided_at=self.originals.now, reason=reason)
        if action == "approve":
            self.approval = evidence
        return self.write(persona, "/decisions", {"evidence_id": evidence}, **options)

    def receipt(self, outcome, persona=ADAPTER, evidence=None, version=None, key=None, prefix="", **changes):
        evidence = evidence or str(uuid4())
        self.originals.receipts.setdefault(evidence, VerifiedReceipt(**{
            "tenant_id": self.host.world.tenant_id, "customer_id": self.customer, "quote_digest": self.digest,
            "approval_id": self.approval, "evidence_id": evidence, "outcome": outcome,
            "occurred_at": self.originals.now, **changes}))
        return self.write(persona, "/receipts", {"evidence_id": evidence}, key=key, prefix=prefix,
                          version=self.version if version is None else version)

    def read(self, version=None):
        return ok(self.send(SALES, "GET", f"{QUOTES}/{self.id}" + (f"?version={version}" if version else "")))

    def preview(self, persona=OPS):
        return self.send(persona, "GET", f"{QUOTES}/{self.id}/preview")

    def accepted(self):
        """The customer accepted this version and nothing stops UC-04 from taking it."""
        body = ok(self.send(OPS, "GET", f"{QUOTES}/{self.id}/acceptance", version=self.version))
        return body["accepted"] and "blocked" not in body

    def stored(self):
        with closing(sqlite3.connect(self.host.path)) as db:
            return tuple(db.execute(f"SELECT * FROM quote_{name} WHERE quote_id=? ORDER BY rowid",
                                    (self.id,)).fetchall()
                         for name in ("head", "history", "command", "audit", "outbox"))

    def audit(self):
        with closing(sqlite3.connect(self.host.path)) as db:
            rows = [json.loads(row[0]) for row in db.execute(
                "SELECT record FROM quote_audit WHERE quote_id=? ORDER BY sequence", (self.id,))]
        return [(row["action"], row["actor_id"], row["version"]) for row in rows]

    @contextmanager
    def refuses(self, status, code, *, clarification=False):
        """No table of this quote may change, whichever layer refused."""
        before, answers = self.stored(), []
        yield answers.append
        if clarification:
            after = self.stored()
            assert after[:3] == before[:3]
            for prior, rows in zip(before[3:], after[3:]):
                assert rows[:-1] == prior
            assert self.audit()[-1][0] == "record_clarification"
            assert after[-1][-1][4] == "pricing.clarification"
        else:
            assert self.stored() == before
        for response in answers:
            assert (response.status_code, response.json().get("code")) == (status, code), response.text

    def approved(self, **terms):
        """A quote the customer may answer now. Setup only: failures are never a reproduced gap."""
        if terms:
            self.originals.terms["terms-1"] = replace(QUOTE_TERMS, **terms)
        ok(self.create(), 201)
        ok(self.review())
        return self


class PlanStore:
    """Storage fake for HTTP, PG adapter has a separate integration suite."""
    plan = None

    def load(self):
        return self.plan

    def replay(self):
        return None

    def save(self, plan, status):
        self.plan = plan
        return CommandResult(self.uid, plan.version, {"status": status}, (uuid4(),))

    def history(self):
        return ()

    @contextmanager
    def read(self, actor, uid):
        yield self

    def write(self, actor, cmd, apply):
        self.uid = cmd.aggregate_id
        self.correlation = cmd.correlation_id
        return apply(self)


class Provider:
    def __init__(self):
        self.sent = {}

    def send_once(self, key, customer, document):
        assert key not in self.sent
        self.sent[key] = (customer, document)
        raise TimeoutError()

    def lookup(self, key):
        return "sent" if key in self.sent else "unknown"


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    """One world with an effective contract. compose_pricing runs before the app is created."""
    path = tmp_path_factory.mktemp("pricing") / "quotes.sqlite3"
    originals, authority, source = Originals(), FakeAuthority(), FakeSource()
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=TwoTenantAuthenticator(),
                                        company_approvals=CompanyAuthorityFixture())
    provider, plans = Provider(), PlanStore()
    plan_authority = SimpleNamespace(allowed=originals.allowed, decision=lambda *args: originals.decision(*args),
                                     content=lambda *args: originals.content(*args), availability=lambda *args: originals.plan_availability(*args))
    services = compose_pricing(runtime, plan_repository=plans, plan_authority=plan_authority, delivery=provider,
                    application_progress=lambda snapshot: originals.progress, quote_authority=originals, quote_repository=SQLiteQuoteRepository(path),
                    assessment_authority=authority, assessment_source=source, clock=lambda: originals.now)
    with TestClient(create_app(runtime)) as client:
        demo = SubscriptionSeeder(client, existing_world(runtime))
        member = synthetic_seed.onboard_customer(demo, synthetic_seed.seed_configuration(demo), "member-a",
                                                 "合成原契約會員", "+886900008613")
        yield SimpleNamespace(plans=plans, provider=provider, services=services, path=path, originals=originals, authority=authority, source=source, client=client,
                              demo=demo, world=demo.world, member=member)


@pytest.fixture
def case(host):
    host.plans.plan = None
    vars(host.originals).update(vars(Originals()))
    vars(host.authority).update(vars(FakeAuthority()))
    vars(host.source).update(vars(FakeSource()))
    host.originals.policy = VerifiedPolicy(
        tenant_id=host.world.tenant_id, service_code=QUOTE_TERMS.service_code,
        offer_version=QUOTE_TERMS.offer_version, version=1, evidence_id="synthetic-policy",
        effective_from=LIVE - HOUR, valid_until=END + HOUR)
    host.originals.service_plan = active(host)
    host.originals.active_codes = frozenset({current_service(host)["service_code"]})
    host.originals.progress = None
    host.originals.store = None
    # A refusal binds this customer for good. The ones earlier tests left behind count as cleared.
    with closing(sqlite3.connect(host.path)) as db:
        host.settled = frozenset(row[0] for row in db.execute(
            "SELECT evidence_id FROM quote_history WHERE operation='receive_quote_receipt'"))
    return Case(host, host.originals, host.member["customer_id"], host.member["contract_id"])


def business(host):
    """Everything a quote must not touch: contracts, entitlements, finance, CRM, credit and events."""
    subscriptions = host.world.service("M02", "subscriptions")
    return ({name: module.repository.snapshot() for name, module in host.world.modules.items()
             if hasattr(module.repository, "snapshot")},
            deepcopy((subscriptions.requests, subscriptions.records, host.world.events, host.world.failures)))


@contextmanager
def untouched(host):
    before = business(host)
    contract = before[0]["M02"].contracts[(host.world.tenant_id, host.member["contract_id"])]
    if contract.status != "effective" or not any(row.contract_id == contract.id and row.status == "active"
                                                  for row in before[0]["M02"].entitlements.values()):
        raise BrokenSetup(contract.status)
    yield
    host.world.tick()
    assert business(host) == before


def pricing_operations(host):
    return sorted((method.upper(), path.removeprefix("/api/v1"))
                  for path, item in host.client.app.openapi()["paths"].items() if "/pricing/" in path
                  for method in item)


def tells(body, *words):
    """Whether a reply has any field about the subject. The real field name is for the contract owner."""
    return any(word in name for name in body for word in words)


# UC-13-A


def test_gap_a_n01_a_plan_can_be_drafted_submitted_and_approved(host, case):
    path = "/pricing/plans/" + str(uuid4())
    case.originals.now = NOW
    case.originals.store = host.plans

    def change(actor, op, version, **body):
        return case.send(actor, "POST", path + "/" + op + "_service_plan", body, version=version)

    assert ok(change(SALES, "create", 0, terms_ref="draft"), 201)["status"] == "draft"
    assert ok(change(SALES, "submit", 1))["status"] == "pending_approval"
    assert change(SALES, "decide", 2, evidence_id="approve").status_code == 403
    case.originals.now = NOW + HOUR
    ok(change(CHECKER, "decide", 2, evidence_id="approve"))
    case.originals.now = LIVE
    assert ok(case.send(SALES, "GET", path))["status"] == "effective"
    ok(case.create(), 201)
    case.originals.availability = {"overloaded": True}
    assert ok(case.send(SALES, "GET", path))["status"] == "capacity_insufficient"
    assert ok(change(CHECKER, "suspend", 3, evidence_id="suspend"))["status"] == "suspended"
    case.originals.availability = {}
    with case.refuses(409, "QUOTE_PLAN_BLOCKED") as answer:
        answer(case.review())
    operations = pricing_operations(host)
    if ("POST", QUOTES + "/{quote_id}") not in operations:
        raise BrokenSetup(operations)
    assert [path for _, path in operations if not path.startswith((QUOTES, "/pricing/opportunities"))]


def test_gap_a_n01_a_plan_that_was_never_approved_cannot_be_quoted(case):
    case.originals.service_plan = None
    response = case.create()
    assert not response.is_success, (response.status_code, response.json()["status"])


@pytest.mark.parametrize("state", ["capacity_insufficient", "suspended"])
def test_gap_a_e03_a_plan_that_stopped_new_business_takes_no_new_quote(case, state):
    before = Case(case.host, case.originals, case.customer, case.contract)
    ok(before.create(), 201)
    case.assign(SALES, case.opportunity)
    plan = case.originals.service_plan
    if state == "suspended":
        plan = case.originals.service_plan = decide(plan, "suspend", LIVE)
    else:
        case.originals.availability = {"overloaded": True}
    try:
        blocked(plan, state, availability=case.originals.plan(None, None)[1])
    except AssertionError as exc:
        raise BrokenSetup from exc
    response = case.create()
    assert not response.is_success, (state, response.status_code, response.json()["status"])


# UC-13-B


def grant(case, *, revision="read-7", **evidence):
    """A live grant and one source snapshot for the same opportunity the quote belongs to."""
    actor = PERSONAS_BY_KEY[SALES].principal()
    ref = replace(REF, tenant_id=actor.tenant_id, case_id=UUID(case.opportunity), customer_id=UUID(case.customer))
    case.host.authority.grant = replace(GRANT, principal=actor, owner_actor_id=actor.actor_id, revision=revision,
                                        ref=ref)
    case.host.source.snapshot = replace(SNAPSHOT, ref=ref, evidence=replace(EVIDENCE, **evidence))


def assessment(case, persona=SALES, revision="read-7", method="GET"):
    return case.send(persona, method, f"/pricing/opportunities/{case.opportunity}/assessment", version=revision)


def current_service(host, **changes):
    """Fixed terms for the service the customer already has, from the contract in effect."""
    contracts = host.world.modules["M02"].repository.snapshot().contracts
    contract = contracts[(host.world.tenant_id, host.member["contract_id"])]
    [window], [selection] = contract.terms_snapshot["service_windows"], contract.service_selections
    start, end = (datetime.fromisoformat(window[name]).date() for name in ("starts_at", "ends_at"))
    return {"service_code": selection["service_code"], "service_scope": "共用模型訊號與標準會員服務",
            "package_version_id": contract.package_version_id, "tax_mapping_version": selection["tax_mapping_version"],
            "amount": selection["quoted_price"]["amount"], "service_start": start, "service_end": end, **changes}


def quote_member_service(case, **changes):
    """Policy, plan and terms approved for the member's own service. Only the rule under test can refuse."""
    terms = {"offer_version": "ux4-fixed-standard_member-1", **current_service(case.host, **changes)}
    case.originals.policy = replace(case.originals.policy, service_code=terms["service_code"],
                                    offer_version=terms["offer_version"])
    case.originals.terms["terms-1"] = quoted = replace(QUOTE_TERMS, **terms)
    plan = case.originals.service_plan = active(case.host, replace(PLAN_TERMS, **{
        name: getattr(quoted, name) for name in ("service_code", "service_scope", "offer_version", "package_version_id",
                                                 "tax_mapping_version", "amount", "relationship")}))
    try:
        plan.offer(quoted, now=LIVE, availability=reading(plan))
    except ValueError as exc:
        raise BrokenSetup(exc) from exc


def test_b_n01_a_forecast_stays_inside_and_the_customer_sees_only_the_fixed_terms(host, case):
    grant(case)
    with untouched(host):
        result = ok(assessment(case))["result"]
        # A higher fee with a lower retention is worse here, and the original offer stays on record beside it.
        assert [result[side]["expected_contribution"] for side in ("original", "proposal")] == ["670.0", "450.0"]
        assert (result["delta"], result["mode"]) == ("-220.0", "internal_simulation")
        assert ok(case.create(), 201)["status"] == "pending_approval"
        assert ok(case.review(reason="續約機率 0.5，成本底線 970"))["status"] == "awaiting_customer"
        assert ok(case.preview()) == {
            "customer_id": case.customer,
            "quote_id": case.id, "version": 1, "service_code": "synthetic-advisory",
            "service_scope": "研究說明與風險討論", "fixed_price": {"amount": "1200", "currency": "TWD"},
            "billing_interval": "year", "relationship": "parallel", "service_start": "2027-01-01",
            "service_end": "2028-01-01", "start_condition": "契約生效後開始", "withdrawal_condition": "成立前可撤回",
            "valid_from": LIVE.isoformat(), "valid_until": END.isoformat(),
        }
        with case.refuses(403, "QUOTE_ACCESS_DENIED") as answer:
            answer(case.preview(SALES))
        with case.refuses(403, "ASSESSMENT_ACCESS_DENIED") as answer:
            answer(assessment(case, OPS))
        # Reading the forecast again gives the same figures. Nothing about the quote changed them.
        assert ok(assessment(case))["result"] == result


def test_b_e01_a_restricted_purpose_gives_no_figures_and_approved_terms_can_still_be_quoted(host, case):
    grant(case, purpose="other")
    with untouched(host):
        with case.refuses(404, "ASSESSMENT_NOT_FOUND") as answer:
            answer(response := assessment(case))
        assert not tells(response.json(), "result", "score", "contribution", "evidence")
        assert ok(case.create(), 201)["status"] == "pending_approval"
        grant(case, revision="read-8")
        with case.refuses(412, "STALE_ASSESSMENT") as answer:
            answer(assessment(case))
        assert ok(assessment(case, revision="read-8"))["result"]["evidence"]["purpose"] == "commercial_assessment"


def test_b_e03_without_an_approved_policy_a_quote_is_only_a_trial_until_it_is_confirmed_again(host, case):
    policy, case.originals.policy = case.originals.policy, None
    with untouched(host):
        assert ok(case.create(), 201)["status"] == "internal_simulation"
        trial = case.read()
        with case.refuses(409, "QUOTE_DECISION_INVALID") as answer:
            answer(case.review())
        with case.refuses(409, "QUOTE_PREVIEW_UNAVAILABLE") as answer:
            answer(case.preview())
        with case.refuses(409, "QUOTE_APPROVAL_REQUIRED") as answer:
            answer(case.receipt("accepted"))
        # Approving the policy later does not promote the trial that was made without it.
        case.originals.policy = policy
        with case.refuses(409, "QUOTE_DECISION_INVALID") as answer:
            answer(case.review())
        with case.refuses(409, "QUOTE_PREVIEW_UNAVAILABLE") as answer:
            answer(case.preview())
        assert not case.accepted()
        confirmed = ok(case.revise("terms-1"))
        assert (confirmed["number"], confirmed["status"]) == (2, "pending_approval")
        assert ok(case.review())["status"] == "awaiting_customer"
        assert ok(case.preview())["version"] == 2
        assert case.read(version=1) == trial
    sales, checker = str(actor_id(SALES)), str(actor_id(CHECKER))
    assert case.audit() == [("create_quote", sales, 1), ("revise_quote", sales, 2), ("decide_quote", checker, 3)]


def test_gap_b_n01_the_same_service_cannot_be_sold_again_as_an_added_one(case):
    quote_member_service(case, relationship="parallel", amount="48000.00")
    response = case.create()
    assert not response.is_success, (response.status_code, response.json()["status"])


def test_gap_b_n01_an_assessment_can_be_saved(case):
    grant(case)
    ok(assessment(case))
    url = f"/pricing/opportunities/{case.opportunity}/assessment"
    body = {"choice": "proposal", "version": "0"}
    key = str(uuid4())

    def save(data=body):
        return case.send(SALES, "POST", url, data, key=key, version="read-7")

    assert save().status_code == 403
    case.host.authority.grant = replace(case.host.authority.grant, save_allowed=True)
    response = save()
    assert response.is_success, response.status_code
    assert save().headers["idempotency-replayed"] == "true"
    assert ok(assessment(case))["saved_choice"] == "proposal"
    assert save({**body, "choice": "original"}).status_code == 409
    assert case.send(SALES, "POST", url, body, version="read-7").status_code == 412
    with closing(sqlite3.connect(case.host.path)) as db:
        [(document, event)] = db.execute("SELECT document,outbox FROM pricing_journal WHERE resource_id=?",
                                         (case.opportunity,))
        saved = json.loads(document)
        assert saved["choice"] == "proposal" and saved["ref"]["as_of"] == str(REF.as_of)
        assert saved["proposal"]["assumptions_version"] == SNAPSHOT.proposal.assumptions_version
        assert json.loads(event)["version"] == 1
        assert json.loads(event)["correlation_id"] == response.headers["X-Correlation-Id"]
        for table in ("quote_audit", "quote_outbox"):
            assert db.execute(f"SELECT count(*) FROM {table} WHERE quote_id=?", (case.opportunity,)).fetchone()[0] == 1


def test_gap_b_e01_the_owner_learns_that_the_purpose_is_restricted(case):
    grant(case, purpose="other")
    assert assessment(case).status_code == 404
    policy = DisclosurePolicy(version=1, approved=True, effective_from=LIVE, valid_until=LIVE + HOUR)
    for invalid in (replace(policy, approved=False), replace(policy, version=0),
                    replace(policy, valid_until=LIVE), replace(policy, effective_from=LIVE + HOUR)):
        case.host.authority.grant = replace(case.host.authority.grant, disclosure_policy=invalid)
        assert assessment(case).status_code == 404
    case.host.authority.grant = replace(case.host.authority.grant, disclosure_policy=policy)
    restricted = assessment(case)
    assert restricted.status_code == 403 and restricted.json()["code"] == "ASSESSMENT_PURPOSE_RESTRICTED"
    case.host.authority.grant = None
    hidden = assessment(case)
    if hidden.status_code != 404:
        raise BrokenSetup(hidden.status_code, hidden.text)
    seen = [(r.status_code, r.json()["code"]) for r in (restricted, hidden)]
    assert seen[0] != seen[1], seen


# UC-13-C


def test_c_n01_delivery_and_reading_are_not_consent_and_each_step_is_recorded_once(host, case):
    with untouched(host):
        case.approved()
        for outcome in ("sent", "delivered", "read"):
            assert ok(case.receipt(outcome))["status"] == "awaiting_customer"
            assert not case.accepted()
        # Nobody can accept for the customer: not staff, not the member's own login, not another tenant.
        for persona in (SALES, CHECKER, OPS, "member-a"):
            with case.refuses(403, "QUOTE_ACCESS_DENIED") as answer:
                answer(case.receipt("accepted", persona))
        with case.refuses(404, "QUOTE_NOT_FOUND") as answer:
            answer(case.receipt("accepted", prefix="qa-other-tenant "))
        with case.refuses(412, "STALE_AGGREGATE_VERSION") as answer:
            answer(case.receipt("accepted", version=2))
        consent, key, before = str(uuid4()), str(uuid4()), case.version
        first = ok(case.receipt("accepted", evidence=consent, key=key))
        assert (first["status"], first["version"], case.accepted()) == ("accepted", before + 1, True)
        stored = case.stored()
        again = case.receipt("accepted", evidence=consent, key=key, version=before)
        assert again.headers["idempotency-replayed"] == "true" and again.json() == first
        assert case.stored() == stored
    assert case.read()["receipts"] == ["sent", "delivered", "read", "accepted"]
    sales, checker, adapter = (str(actor_id(persona)) for persona in (SALES, CHECKER, ADAPTER))
    assert case.audit() == [("create_quote", sales, 1), ("decide_quote", checker, 2),
                            *(("receive_quote_receipt", adapter, version) for version in (3, 4, 5, 6))]
    head, history, commands, audit, outbox = case.stored()
    assert (len(head), len(history), len(commands), len(audit), len(outbox)) == (1, 6, 6, 6, 6)


@pytest.mark.parametrize("why", ["replaced", "expired"])
def test_c_e02_consent_to_an_old_or_expired_version_opens_nothing_until_a_new_consent(host, case, why):
    with untouched(host):
        case.approved()
        first = {"quote_digest": case.digest, "approval_id": case.approval}
        if why == "replaced":
            ok(case.revise())
            ok(case.review())
        else:
            case.originals.now = END
        number = case.read()["number"]
        with case.refuses(409, "QUOTE_DECISION_INVALID", clarification=True) as answer:
            answer(case.receipt("accepted", **first))
        assert not case.accepted()
        old = case.read()
        if why == "expired":
            later = END + timedelta(days=5)
            case.originals.policy = replace(case.originals.policy, version=2, valid_until=later)
            case.originals.terms["terms-2"] = replace(QUOTE_TERMS, amount="1350.00", valid_from=END, valid_until=later)
            assert ok(case.revise())["number"] == number + 1
            ok(case.review())
            assert not case.accepted()
            assert case.read(version=2) == old
        # Only a new consent to the current version continues.
        assert ok(case.receipt("accepted"))["status"] == "accepted"
        assert case.accepted() and case.read()["number"] == 2


def test_c_e03_an_unknown_reply_waits_for_the_original_event_on_the_same_version(host, case):
    with untouched(host):
        case.approved()
        lookup = str(uuid4())
        assert ok(case.receipt("unknown", evidence=lookup))["status"] == "unknown"
        # A delivery notice does not settle it, and repeating the same lookup adds no event.
        assert ok(case.receipt("delivered"))["status"] == "unknown"
        history, version = len(case.stored()[1]), case.version
        assert ok(case.receipt("unknown", evidence=lookup))["version"] == version
        assert len(case.stored()[1]) == history and not case.accepted()
        assert ok(case.receipt("accepted"))["status"] == "accepted"
        assert case.accepted() and case.read()["number"] == 1
    assert case.read()["receipts"] == ["unknown", "delivered", "accepted"]


def test_gap_c_n01_an_approved_quote_can_be_sent(host, case):
    case.approved()
    ok(case.preview())
    body = {"digest": case.digest}
    key = str(uuid4())
    assert case.write(SALES, "/send", body).status_code == 403
    assert ok(case.write(OPS, "/send", body, key=key))["status"] == "delivery_requested"
    assert case.write(OPS, "/send", body, key=key, version=2).headers["idempotency-replayed"] == "true"
    assert case.write(OPS, "/send", body).status_code == 409
    args = PERSONAS_BY_KEY[OPS].principal(), UUID(case.id), case.version
    deliver = host.services.quotes.delivery_request
    with pytest.raises(TimeoutError):
        deliver(*args)
    assert deliver(*args, recover=True) == "sent"
    assert deliver(*args) == "sent"  # redelivery of the outbox event is lookup-only
    preview = ok(case.preview())
    assert preview.pop("customer_id") == case.customer
    assert host.provider.sent[case.digest] == (case.customer, preview)
    ok(case.receipt("sent"))
    assert deliver(*args, recover=True) == "sent"
    assert not case.accepted()
    writes = {path.removeprefix(QUOTES + "/{quote_id}") for method, path in pricing_operations(host)
              if method == "POST" and path.startswith(QUOTES)}
    if "/receipts" not in writes:
        raise BrokenSetup(writes)
    assert writes - {"", "/revisions", "/decisions", "/receipts"}, sorted(writes)


def test_gap_c_e01_a_revision_explains_what_was_changed(case):
    ok(case.create(), 201)
    ok(case.review("return", "金額與現約不符"))
    response = case.revise("terms-1")
    assert not response.is_success or tells(case.read(), "change", "diff", "explanation"), (
        response.status_code, response.json()["status"], case.read())


def test_gap_c_e02_consent_to_an_old_version_is_left_for_clarification(case):
    case.approved()
    first = {"quote_digest": case.digest, "approval_id": case.approval}
    ok(case.revise())
    ok(case.review())
    before = case.read(), case.audit()
    refused = case.receipt("accepted", **first)
    if refused.status_code != 409:
        raise BrokenSetup(refused.status_code, refused.text)
    assert case.read()["clarifications"][0]["version"] == 2
    assert not case.accepted()
    assert (case.read(), case.audit()) != before, refused.json()["code"]
    ref = case.read()["clarifications"][0]["evidence_id"]
    assert case.receipt("accepted", evidence=ref).status_code == 409
    assert len(case.read()["clarifications"]) == 1
    case.originals.receipts[ref] = replace(case.originals.receipts[ref], quote_digest=case.digest,
                                           approval_id=case.approval)
    with case.refuses(409, "QUOTE_EVIDENCE_REUSED") as answer:
        answer(case.receipt("accepted", evidence=ref))


# UC-13-D


def test_d_n01_an_accepted_quote_changes_no_contract_receivable_revenue_or_credit(host, case):
    with untouched(host):
        case.approved()
        assert ok(case.receipt("accepted"))["status"] == "accepted" and case.accepted()
        # The reply states the customer's answer only. It never claims a contract, a payment or a service.
        assert not tells(case.read(), "contract", "effective", "paid", "revenue", "entitlement")


@gap("G9: UC-04 cannot take an accepted quote")
def test_gap_d_n01_an_accepted_quote_opens_the_original_application(host, case):
    quote_member_service(case, relationship="next_term")
    ok(case.approved().receipt("accepted"))
    if not case.accepted():
        raise BrokenSetup(case.read())
    response = case.send("member-a", "POST", "/subscriptions/applications", {
        "plan_id": "standard_member", "preceding_contract_id": case.contract,
        "accepted_quote": {"id": case.id, "version": case.version}})
    assert response.is_success, (response.status_code, response.text)


@gap("G10: finance bills a quote number as if it were a contract")
def test_gap_d_n01_a_quote_without_a_contract_cannot_be_billed(host, case):
    ok(case.approved().receipt("accepted"))
    if any(contract == case.id for _, contract in host.world.modules["M02"].repository.snapshot().contracts):
        raise BrokenSetup(case.id)
    response = case.send("finance-operator", "POST", "/finance/invoices", {
        "customer_id": case.customer, "contract_id": case.id, "invoice_date": "2026-12-25",
        "due_date": "2027-01-08", "invoice_type": "service", "lines": [{
            "contract_service_id": str(uuid4()), "service_code": QUOTE_TERMS.service_code,
            "service_period_start": "2027-01-01", "service_period_end": "2028-01-01", "quantity": 1,
            "untaxed_service_amount": {"amount": "1142.86", "currency": "TWD"},
            "tax_amount": {"amount": "57.14", "currency": "TWD"}, "tax_code": synthetic_seed.TAX_CODE,
            "tax_mapping_version": synthetic_seed.TAX_MAPPING_VERSION}]})
    assert not response.is_success, (response.status_code, response.json()["state"], response.json()["total_amount"])


def test_gap_d_e01_an_accepted_quote_lists_the_open_conditions(case):
    ok(case.approved().receipt("accepted"))
    body = ok(case.send(OPS, "GET", f"{QUOTES}/{case.id}/acceptance", version=case.version))
    if body["accepted"] is not True:
        raise BrokenSetup(body)
    assert tells(body, "application", "contract", "payment"), body
    assert body["application_conditions"] == ["application"]
    case.originals.progress = {"preceding_contract_id": "other"}
    assert case.read()["application_conditions"] == ["unknown"]


@pytest.mark.parametrize("days", [-10, 10], ids=["overlap", "break"])
def test_gap_d_e02_a_start_date_that_conflicts_with_the_contract_is_shown(host, case, days):
    end = current_service(host)["service_end"]
    start = end + timedelta(days=days)
    quote_member_service(case, relationship="replace", service_start=start, service_end=_months_after(start, 12))
    created = case.create()
    approved = case.review() if created.is_success else created
    assert not approved.is_success or tells(case.read(), "overlap", "break", "conflict", "impact"), (
        str(end), days, approved.json()["status"])


def test_gap_d_e03_lost_capacity_is_shown_on_an_accepted_quote(case):
    ok(case.approved().receipt("accepted"))
    if not case.accepted():
        raise BrokenSetup(case.read())
    case.originals.service_plan = decide(case.originals.service_plan, "suspend", LIVE)
    body = ok(case.send(OPS, "GET", f"{QUOTES}/{case.id}/acceptance", version=case.version))
    assert not body["accepted"] or tells(body, "capacity", "risk", "blocked"), body


# UC-13-E


@pytest.mark.parametrize("ending", ["rejected", "expired"])
def test_e_n01_a_refused_or_expired_offer_closes_and_the_member_keeps_the_original_service(host, case, ending):
    with untouched(host):
        case.approved()
        if ending == "rejected":
            assert ok(case.receipt("rejected"))["status"] == "rejected"
        else:
            case.originals.now = END
            with case.refuses(409, "QUOTE_DECISION_INVALID", clarification=True) as answer:
                answer(case.receipt("accepted"))
        with case.refuses(409, "QUOTE_PREVIEW_UNAVAILABLE") as answer:
            answer(case.preview())
        with case.refuses(409, "QUOTE_DECISION_INVALID") as answer:
            answer(case.review("withdraw", "已結束的提案不能再撤回"))
        assert not case.accepted()
        if ending == "rejected":
            # A later acceptance cannot overturn the refusal. Both answers stay for someone to settle.
            assert ok(case.receipt("accepted"))["status"] == "conflict"
            assert not case.accepted() and case.read()["receipts"] == ["rejected", "accepted"]


@pytest.mark.parametrize("sent", [False, True], ids=["unsent", "delivered"])
def test_e_e01_a_withdrawn_approval_stops_the_offer_and_new_terms_need_a_new_consent(host, case, sent):
    with untouched(host):
        case.approved()
        if sent:
            ok(case.receipt("delivered"))
        withdrawn = ok(case.review("withdraw", "承接容量不足"))
        assert withdrawn["status"] == "withdrawn"
        old = case.read()
        assert old["withdrawn"] and old["receipts"] == (["delivered"] if sent else [])
        with case.refuses(409, "QUOTE_PREVIEW_UNAVAILABLE") as answer:
            answer(case.preview())
        with case.refuses(409, "QUOTE_DECISION_INVALID", clarification=True) as answer:
            answer(case.receipt("accepted"))
        assert case.read()["clarifications"][0]["version"] == 2
        old = {**old, "clarifications": case.read()["clarifications"]}
        replacement = ok(case.revise())
        assert (replacement["number"], replacement["status"]) == (2, "pending_approval")
        ok(case.review())
        assert ok(case.preview())["fixed_price"]["amount"] == "1350.00" and not case.accepted()
        ok(case.receipt("accepted"))
        assert case.accepted()
        assert case.read(version=withdrawn["version"]) == old


def test_gap_e_n01_an_expired_quote_reads_as_expired(case):
    before = case.approved().read()
    case.originals.now = END
    if case.preview().status_code != 409:
        raise BrokenSetup(before)
    assert case.read()["status"] == "expired"
    assert case.read() != before, before


def test_gap_e_n01_a_refusal_keeps_the_customers_reason_or_says_none_was_given(case):
    ok(case.approved().receipt("rejected"))
    body = case.read()
    if body["receipts"] != ["rejected"]:
        raise BrokenSetup(body)
    assert body["customer_reason"] is None
    assert tells(body, "customer_reason", "refusal", "rejection", "decline"), sorted(body)


@gap("G15: the original opportunity never learns the outcome of its quote")
def test_gap_e_n01_the_original_opportunity_records_the_refusal(host, case):
    due = (host.demo.now + timedelta(days=5)).isoformat()
    created = ok(case.send(SALES, "POST", "/crm/opportunities", {
        "customer_id": case.customer, "type": "upgrade", "service_code": QUOTE_TERMS.service_code,
        "reason_code": "customer_request", "owner_id": str(actor_id(SALES)), "due_at": due}), 201)
    case.assign(SALES, created["id"])
    path = f"/crm/opportunities/{created['id']}"
    before = ok(case.send(SALES, "GET", path))
    ok(case.approved().receipt("rejected"))
    host.world.tick()
    after = ok(case.send(SALES, "GET", path))
    assert after != before, after["state"]


def test_gap_e_e01_lost_capacity_stops_an_unsent_quote(case):
    ok(case.approved().preview())
    case.originals.service_plan = decide(case.originals.service_plan, "suspend", LIVE)
    response = case.preview()
    assert not response.is_success, response.status_code


def test_gap_e_e02_withdrawing_an_accepted_quote_checks_for_a_contract(case):
    ok(case.approved().receipt("accepted"))
    response = case.review("withdraw", "客戶要求取消")
    assert tells(case.read(), "contract"), (response.status_code, response.json()["status"], sorted(case.read()))


def test_gap_e_e03_a_refused_customer_is_not_quoted_again_by_someone_else(case):
    ok(case.approved().receipt("rejected"))
    other = Case(case.host, case.originals, case.customer, case.contract)
    other.assign(OTHER_SALES, str(uuid4()))
    response = other.create(OTHER_SALES)
    assert not response.is_success, (response.status_code, response.json()["status"])


def test_live_contact_denial_blocks_approved_send_and_previews(case):
    case.approved()
    case.originals.contact_allowed = False
    with case.refuses(409, "QUOTE_PLAN_BLOCKED") as answer:
        answer(case.write(OPS, "/send", {"digest": case.digest}))
    assert case.preview().status_code == 409


def test_refusal_reason_is_an_original_and_never_an_approval_reason(case):
    ok(case.approved().receipt("rejected", customer_reason="不續約"))
    read = case.read()
    assert read["customer_reason"] == "不續約" and read["reason"] is None


def test_returned_terms_diff_and_original_can_be_traced(case):
    ok(case.create())
    ok(case.review("return", "請調整金額"))
    ok(case.revise())
    assert case.read()["changes"] == ["amount"]
    assert case.read()["diff"] == [{"field": "amount", "before": QUOTE_TERMS.amount, "after": "1350.00"}]
    assert case.read(version=2)["reason"] == "請調整金額"


def test_application_conditions_use_the_bound_progress_only(case):
    ok(case.approved().receipt("accepted"))
    case.originals.progress = {
        "application_id": str(uuid4()), "service_selections": [application_service(QUOTE_TERMS)],
        "preceding_contract_id": case.contract, "package_version_id": QUOTE_TERMS.package_version_id,
        "fixed_total": {"amount": "1200.00", "currency": "TWD"}, "billing_interval": "year",
        "customer_signature": {"state": "verified"}, "company_acceptance": "accepted",
        "checks": {"kyc": "passed", "suitability": "passed", "business_clearance": "pending"},
        "payment": {"state": "pending"}, "contract_state": "pending", "contract_id": str(uuid4()),
    }
    assert case.read()["application_conditions"] == ["business_clearance", "payment", "contract"]
    # A contract exists. UC-04 or UC-16 ends it, never a withdrawal of the quote.
    with case.refuses(409, "QUOTE_CHANGE_BLOCKED") as answer:
        answer(case.review("withdraw", "原件撤回"))
        answer(case.revise())
    assert case.accepted()
    case.originals.progress |= {"contract_state": None, "contract_id": None}
    ok(case.review("withdraw", "原件撤回"))
    assert case.read()["contract_impact"] == "application_review" and not case.accepted()


def test_assessment_source_change_and_rollback(case):
    grant(case)
    case.host.authority.grant = replace(case.host.authority.grant, save_allowed=True)
    url = f"/pricing/opportunities/{case.opportunity}/assessment"
    key = str(uuid4())
    data = {"choice": "trial", "version": "0"}
    assert case.send(SALES, "POST", url, data, version="old", key=key).status_code == 412
    assert ok(assessment(case))["saved_version"] == 0
    ok(case.send(SALES, "POST", url, data, version="read-7", key=key))
    case.host.authority.grant = replace(case.host.authority.grant, save_allowed=False)
    assert case.send(SALES, "POST", url, data, version="read-7", key=key).status_code == 403
    assert "saved_choice" not in ok(assessment(case))


def test_review_plan_missing_and_get_body(case):
    path = "/pricing/plans/" + str(uuid4())
    assert case.send(SALES, "POST", path + "/submit_service_plan", {}, version=1).status_code == 404
    assert case.send(SALES, "GET", path, {"bad": "body"}).status_code == 422


def test_review_plan_incomplete(case, monkeypatch):
    path = "/pricing/plans/" + str(uuid4())
    case.originals.now = NOW
    monkeypatch.setattr(case.originals, "content", lambda *args: (PLAN_TERMS, ()))
    response = case.send(SALES, "POST", path + "/create_service_plan", {"terms_ref": "draft"}, version=0)
    assert response.status_code == 201
    assert str(case.host.plans.correlation) == response.headers["X-Correlation-Id"]
    blocked = case.send(SALES, "POST", path + "/submit_service_plan", {}, version=1)
    assert blocked.status_code == 409 and "approval." in blocked.json()["detail"]


def test_review_unapproved_disclosure(case):
    grant(case, purpose="other")
    case.host.authority.grant = replace(case.host.authority.grant, disclosure_policy="draft-unapproved")
    assert assessment(case).status_code == 404


@pytest.mark.parametrize("revise", [False, True])
def test_review_withdrawn_consent(case, revise, monkeypatch):
    case.approved()
    first = {"quote_digest": case.digest, "approval_id": case.approval}
    ok(case.review("withdraw", "撤回"))
    if revise:
        ok(case.revise())
        ok(case.review())
    def strict(actor, snapshot, review, ref):
        receipt = case.originals.receipts[ref]
        return receipt if receipt.quote_digest == snapshot.digest else None
    monkeypatch.setattr(case.originals, "verified_receipt", strict)
    assert case.receipt("accepted", **first).status_code == 409
    assert case.read()["clarifications"][0]["version"] == 2
    assert not case.accepted()


def test_review_invalid_rights(case):
    case.originals.contact_allowed = 1
    assert case.create().status_code == 503
    case.originals.contact_allowed = True
    case.originals.active_codes = set()
    assert case.create().status_code == 503
    with pytest.raises(ValueError):
        replace(case.originals.binding, cleared_refusals=set())


def test_review_other_refusal_blocks_preview_and_application(case):
    case = Case(case.host, case.originals, str(uuid4()), case.contract)
    case.approved()
    binding = case.originals.binding
    other = Case(case.host, case.originals, case.customer, case.contract)
    other.assign(OTHER_SALES, str(uuid4()))
    ok(other.create(OTHER_SALES), 201)
    ok(other.review())
    evidence = str(uuid4())
    ok(other.receipt("rejected", evidence=evidence))
    case.originals.binding = binding
    assert case.preview().status_code == 409
    ok(case.receipt("accepted"))
    assert not case.accepted()
    case.originals.binding = replace(binding, cleared_refusals=frozenset({evidence}))
    assert case.accepted()


def test_review_plan_source_outage(case, monkeypatch):
    def unavailable(*args):
        raise ValueError("source failure")
    monkeypatch.setattr(case.originals, "content", unavailable)
    url = "/pricing/plans/" + str(uuid4()) + "/create_service_plan"
    assert case.send(SALES, "POST", url, {"terms_ref": "draft"}, version=0).status_code == 503


def test_review_controls_target_approved_release_under_new_draft(case, monkeypatch):
    path = "/pricing/plans/" + str(uuid4())
    case.originals.now = NOW

    def change(actor, operation, version, **payload):
        return ok(case.send(actor, "POST", path + "/" + operation + "_service_plan", payload, version=version))

    change(SALES, "create", 0, terms_ref="draft")
    change(SALES, "submit", 1)
    case.originals.now = NOW + HOUR
    change(CHECKER, "decide", 2, evidence_id="approve")
    case.originals.now = LIVE
    monkeypatch.setattr(case.originals, "content", lambda *args: (replace(PLAN_TERMS, offer_version="new-draft"), ()))
    assert change(SALES, "revise", 3, terms_ref="revision")["status"] == "draft"

    def control(actor, plan, ref):
        options = {"suspension_id": "suspend"} if ref == "resume" else {}
        return decision(plan, ref, LIVE, number=1, actor_id=str(actor.actor_id), evidence_id=ref, **options)

    monkeypatch.setattr(case.originals, "decision", control)
    monkeypatch.setattr(case.originals, "plan_availability", lambda plan: reading(plan, LIVE, number=1))
    assert change(CHECKER, "suspend", 4, evidence_id="suspend")["status"] == "suspended"
    assert change(CHECKER, "resume", 5, evidence_id="resume")["status"] == "effective"
    assert ok(case.send(SALES, "GET", path))["status"] == "draft"


def test_review_progress_value_error_is_unknown(case, monkeypatch):
    ok(case.approved().receipt("accepted"))

    def malformed(snapshot):
        raise ValueError("unreadable original")

    monkeypatch.setattr(case.host.services.quotes, "_progress", malformed)
    assert case.read()["application_conditions"] == ["unknown"]
    with case.refuses(409, "QUOTE_CHANGE_BLOCKED") as answer:
        answer(case.review("withdraw", "撤回"))
