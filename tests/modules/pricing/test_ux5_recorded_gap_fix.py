"""G2 of ux5-pricing-subflow-behavior.md: a quote follows the approved plan and its capacity.

HTTP cases run through compose_pricing and create_app. The storage cases run the same
commands on both repositories, with a stand-in connection for PostgreSQL that never connects.
Every plan, price, policy, approval and receipt here is synthetic. None is company policy.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
from psycopg.errors import SerializationFailure
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.types import PlatformError
from modules.pricing.commands import QuoteCommands, QuoteScope
from modules.pricing.composition import compose_pricing
from modules.pricing.plans import Plan
from modules.pricing.postgres_repository import PostgresQuoteRepository
from modules.pricing.quotes import VerifiedPolicy, VerifiedReceipt, VerifiedReview
from modules.pricing.repository import SQLiteQuoteRepository, _json, _restore
from test_ux5_assessment_authority import FakeAuthority, FakeSource
from test_ux5_plan_versions import (
    END as PLAN_END, HOUR, KINDS, LIVE, NOW, QUOTE_TERMS, TERMS as PLAN_TERMS, basis, decide, submit,
)
from test_ux5_pricing_subflow_behavior import (
    CHECKER, END, OPS, OTHER_SALES, SALES, Case, Originals, actor_id, case as case, host as host, ok, untouched,
)
from test_ux5_quote_commands import (
    ACCEPT, ADAPTER, CHECKER as REVIEWER, CREATE, OPS as OPERATOR, QUOTE, REVIEW, REVISE, SALES as MAKER, TENANT,
    check_accepted_terms_stay, command, uc04,
)


BLOCKED, UNAVAILABLE = (409, "QUOTE_PLAN_BLOCKED"), (503, "QUOTE_AUTHORITY_UNAVAILABLE")


def drafted(tenant, terms=PLAN_TERMS):
    return Plan.draft(tenant_id=str(tenant), plan_id="plan-a", terms=terms, maker_id="maker-a", now=NOW,
                      bases=tuple(basis(terms, kind, tenant_id=str(tenant)) for kind in KINDS))


def plan_for(tenant, terms=PLAN_TERMS):
    return decide(submit(drafted(tenant, terms)))


def suspend(originals):
    originals.service_plan = decide(originals.service_plan, "suspend", LIVE)


def set_plan(state, originals, tenant):
    """Put the server-side originals in one state. Return the reply the seller must get."""
    originals.service_plan, originals.availability = plan_for(tenant), {}
    if state == "missing":
        originals.service_plan = None
        return *BLOCKED, "not_found"
    if state == "another_tenant":
        originals.service_plan = plan_for(uuid4())
        return *BLOCKED, "not_found"
    if state == "pending_approval":
        originals.service_plan = submit(drafted(tenant))
        return *BLOCKED, "not_effective"
    if state == "suspended":
        suspend(originals)
        return *BLOCKED, "suspended"
    if state == "full":
        originals.availability = {"committed": PLAN_TERMS.capacity_limit}
        return *BLOCKED, "capacity_insufficient"
    if state == "overloaded":
        originals.availability = {"overloaded": True}
        return *BLOCKED, "capacity_insufficient"
    if state == "other_scope":
        originals.service_plan = plan_for(tenant, replace(PLAN_TERMS, service_scope="另一項服務"))
        return *BLOCKED, "terms_mismatch: service_scope"
    assert state == "cost_basis_revoked"
    originals.availability = {"basis_ids": tuple(
        b.evidence_id for b in originals.service_plan.releases[0].snapshot.bases if b.kind != "cost")}
    return *UNAVAILABLE, "source_unavailable"


STATES = ("missing", "another_tenant", "pending_approval", "suspended", "full", "overloaded", "other_scope",
          "cost_basis_revoked")


@pytest.fixture
def sale(host, case):
    """The case of the behaviour suite, with a plan that belongs to the same tenant as the quote."""
    case.originals.service_plan = plan_for(host.world.tenant_id)
    return case


@contextmanager
def refuses(case, status, code, detail):
    with case.refuses(status, code) as answer:
        def check(response):
            answer(response)
            assert response.json().get("detail") == detail, response.text
        yield check


def states(case):
    return [json.loads(row[-1]) for row in case.stored()[1]]


# New quotes, revisions and approvals


@pytest.mark.parametrize("state", STATES)
def test_a_plan_that_cannot_take_new_business_opens_no_quote(host, sale, state):
    reply = set_plan(state, sale.originals, host.world.tenant_id)
    key = str(uuid4())
    with untouched(host):
        for _ in range(2):  # Sending the same command again must not slip through either.
            with refuses(sale, *reply) as answer:
                answer(sale.create(key=key))
        assert not any(sale.stored())
        # A refusal consumes nothing: the same command succeeds once the plan is available.
        sale.originals.service_plan, sale.originals.availability = plan_for(host.world.tenant_id), {}
        first = sale.create(key=key)
        assert ok(first, 201)["status"] == "pending_approval"
        again = sale.create(key=key, version=0)
        assert again.headers["idempotency-replayed"] == "true" and again.json() == first.json()
    assert [len(rows) for rows in sale.stored()] == [1, 1, 1, 1, 1]


@pytest.mark.parametrize("state", ["suspended", "full", "cost_basis_revoked"])
def test_a_plan_that_stops_later_blocks_the_revision_and_the_approval(host, sale, state):
    ok(sale.create(), 201)
    reply = set_plan(state, sale.originals, host.world.tenant_id)
    for write in (sale.revise, sale.review):
        with refuses(sale, *reply) as answer:
            answer(write())
    # A reviewer can still return it, whatever the plan or its source is doing.
    assert ok(sale.review("return", "承接容量不足"))["status"] == "returned"
    set_plan("suspended", sale.originals, host.world.tenant_id)
    with refuses(sale, *BLOCKED, "suspended") as answer:
        answer(sale.revise())


# Preview and handoff


@pytest.mark.parametrize("state", STATES)
def test_an_approved_quote_that_was_not_sent_stops_with_its_plan(host, sale, state):
    ok(sale.approved().preview())
    status, code, detail = set_plan(state, sale.originals, host.world.tenant_id)
    with refuses(sale, status, "QUOTE_PREVIEW_UNAVAILABLE" if status == 409 else code, detail) as answer:
        answer(sale.preview())
    sale.originals.service_plan, sale.originals.availability = plan_for(host.world.tenant_id), {}
    ok(sale.preview())


def test_an_accepted_quote_keeps_the_answer_and_shows_the_plan_is_blocked(host, sale):
    def acceptance():
        return sale.send(OPS, "GET", f"/pricing/quotes/{sale.id}/acceptance", version=sale.version)

    with untouched(host):
        sale.approved()
        suspend(sale.originals)
        # The customer's answer is evidence. It is recorded even while the plan is stopped.
        assert ok(sale.receipt("accepted"))["status"] == "accepted"
        plain = {"quote_id": sale.id, "version": sale.version}
        stored = sale.stored()
        for state in STATES:
            status, code, detail = set_plan(state, sale.originals, host.world.tenant_id)
            reply = acceptance()
            if status == 409:
                assert ok(reply) == {**plain, "accepted": True, "status": "accepted", "blocked": detail,
                                     "application_conditions": ["application"], "contract_impact": "no_application"}
            else:
                assert (reply.status_code, reply.json()["code"], reply.json()["detail"]) == (status, code, detail)
        sale.originals.service_plan, sale.originals.availability = plan_for(host.world.tenant_id), {}
        assert ok(acceptance()) == {**plain, "accepted": True, "status": "accepted", "application_conditions": ["application"],
                                    "contract_impact": "no_application"}
        assert sale.stored() == stored and sale.read()["receipts"] == ["accepted"]


def test_a_stopped_plan_never_prevents_a_withdrawal(host, sale):
    ok(sale.approved().receipt("delivered"))
    set_plan("missing", sale.originals, host.world.tenant_id)
    assert ok(sale.review("withdraw", "承接容量不足"))["status"] == "withdrawn"
    assert not sale.accepted() and sale.read()["withdrawn"]


# One fixed version from approval to consent


def test_approval_and_consent_name_the_same_version_and_the_plan_behind_it(host, sale):
    plan = sale.originals.service_plan
    with untouched(host):
        ok(sale.create(), 201)
        ok(sale.review())
        key, before = str(uuid4()), sale.version
        first = sale.receipt("accepted", evidence="consent", key=key)
        assert ok(first)["status"] == "accepted" and sale.accepted()
        stored = sale.stored()
        # A replay reports the original result and never asks the plan again.
        suspend(sale.originals)
        again = sale.receipt("accepted", evidence="consent", key=key, version=before)
        assert again.headers["idempotency-replayed"] == "true" and again.json() == first.json()
        assert sale.stored() == stored
    [created, reviewed, accepted] = states(sale)
    evidence = {"plan_digest": plan.releases[0].snapshot.digest, "plan_version": plan.version,
                "reading_id": "reading-1"}
    assert [state["plan"] for state in (created, reviewed, accepted)] == [evidence] * 3
    assert accepted["review"]["quote_digest"] == accepted["receipts"][0]["quote_digest"] == sale.digest
    assert accepted["receipts"][0]["approval_id"] == accepted["review"]["evidence_id"]
    assert {row[4] for row in stored[1]} == {sale.digest}
    assert sale.audit() == [("create_quote", str(actor_id(SALES)), 1), ("decide_quote", str(actor_id(CHECKER)), 2),
                            ("receive_quote_receipt", str(actor_id("legendflow-adapter")), 3)]
    assert [len(rows) for rows in stored] == [1, 3, 3, 3, 3]


def test_the_approval_records_the_reading_it_relied_on(sale):
    ok(sale.create(), 201)
    sale.originals.availability = {"evidence_id": "reading-2", "committed": 2}
    ok(sale.review())
    assert [state["plan"]["reading_id"] for state in states(sale)] == ["reading-1", "reading-2"]


def test_a_new_offer_version_needs_a_new_quote_version(host, sale):
    """The approved terms name offer-1. A successor plan version never adopts them silently."""
    sale.approved()
    successor = replace(PLAN_TERMS, offer_version="offer-2", amount="1350.00", effective_from=LIVE + HOUR,
                        valid_until=PLAN_END)
    plan = sale.originals.service_plan
    plan = plan.revise(expected_version=plan.version, terms=successor, maker_id="maker-a", now=NOW + HOUR,
                       bases=tuple(basis(successor, kind, tenant_id=host.world.tenant_id) for kind in KINDS))
    sale.originals.service_plan = decide(submit(plan, NOW + HOUR), at=NOW + 2 * HOUR)
    sale.originals.now = LIVE + HOUR
    with refuses(sale, 409, "QUOTE_PREVIEW_UNAVAILABLE", "terms_mismatch: offer_version") as answer:
        answer(sale.preview())
    sale.originals.policy = replace(sale.originals.policy, offer_version="offer-2")
    sale.originals.terms["terms-2"] = replace(QUOTE_TERMS, offer_version="offer-2", amount="1350.00")
    assert ok(sale.revise())["number"] == 2
    ok(sale.review())
    assert ok(sale.preview())["fixed_price"]["amount"] == "1350.00" and not sale.accepted()
    assert ok(sale.receipt("accepted"))["status"] == "accepted" and sale.accepted()


# What an approved plan does not authorize


@pytest.mark.parametrize("terms", ["terms-1", "terms-2"], ids=["plan-fee", "another-fee"])
def test_an_approved_plan_is_not_a_policy_for_individual_quotes(sale, terms):
    policy, sale.originals.policy = sale.originals.policy, None
    assert ok(sale.create(terms=terms), 201)["status"] == "internal_simulation"
    with sale.refuses(409, "QUOTE_DECISION_INVALID") as answer:
        answer(sale.review())
    with sale.refuses(409, "QUOTE_PREVIEW_UNAVAILABLE") as answer:
        answer(sale.preview())
    with sale.refuses(409, "QUOTE_APPROVAL_REQUIRED") as answer:
        answer(sale.receipt("accepted"))
    assert not sale.accepted()
    # Another fee needs the policy and a review of that exact amount, never the plan alone.
    sale.originals.policy = policy
    assert ok(sale.revise(terms))["status"] == "pending_approval"
    assert ok(sale.review())["status"] == "awaiting_customer"


def test_role_owner_and_version_are_checked_before_the_plan_is_read(host, sale, monkeypatch):
    ok(sale.create(), 201)
    asked = []
    lookup = Originals.plan
    monkeypatch.setattr(Originals, "plan", lambda *args: asked.append(args) or lookup(*args))
    for persona in (CHECKER, OPS, "member-a", OTHER_SALES):
        with sale.refuses(403, "QUOTE_ACCESS_DENIED") as answer:
            answer(sale.write(persona, "/revisions", {"terms_ref": "terms-2"}))
    with sale.refuses(403, "QUOTE_ACCESS_DENIED") as answer:
        answer(sale.review(persona=SALES))
    with sale.refuses(403, "QUOTE_ACCESS_DENIED") as answer:
        answer(sale.preview(SALES))
    with sale.refuses(404, "QUOTE_NOT_FOUND") as answer:
        answer(sale.write(SALES, "/revisions", {"terms_ref": "terms-2"}, prefix="qa-other-tenant "))
    with sale.refuses(412, "STALE_AGGREGATE_VERSION") as answer:
        answer(sale.revise(version=7))
    assert asked == []
    ok(sale.revise())
    assert len(asked) == 1
    with sale.refuses(412, "STALE_AGGREGATE_VERSION") as answer:
        answer(sale.revise(version=1))
    assert len(asked) == 1


def test_an_expired_quote_is_still_refused_as_expired(sale):
    sale.approved()
    sale.originals.now = END
    with refuses(sale, 409, "QUOTE_PREVIEW_UNAVAILABLE", "") as answer:
        answer(sale.preview())
    with sale.refuses(409, "QUOTE_DECISION_INVALID", clarification=True) as answer:
        answer(sale.receipt("accepted"))
    assert not sale.accepted()


@pytest.mark.parametrize("answer", [None, (), (True, None)], ids=["nothing", "empty", "not-a-plan"])
def test_a_malformed_plan_answer_never_passes_as_approval(sale, monkeypatch, answer):
    ok(sale.create(), 201)
    with monkeypatch.context() as patch:
        patch.setattr(Originals, "plan", lambda *_: answer)
        for write in (sale.revise, sale.review):
            with refuses(sale, *UNAVAILABLE, "source_unavailable") as check:
                check(write())
    assert ok(sale.review())["status"] == "awaiting_customer"


def test_a_host_without_a_plan_source_is_not_composed(tmp_path, monkeypatch):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    originals = Originals()
    ports = dict(quote_authority=originals, quote_repository=SQLiteQuoteRepository(tmp_path / "quotes.sqlite3"),
                 assessment_authority=FakeAuthority(), assessment_source=FakeSource(), clock=lambda: originals.now)
    monkeypatch.setattr(originals, "plan", None, raising=False)
    with pytest.raises(PlatformError) as error:
        compose_pricing(runtime, **ports)
    assert (error.value.status, error.value.code) == UNAVAILABLE and not runtime.routers


# Both repositories


class StandInDatabase:
    """The rows the PostgreSQL adapter would commit. It checks no SQL, RLS or constraint."""

    def __init__(self):
        self.rows = {"head": {}, "history": {}, "command": {}, "audit": [], "outbox": []}
        self.binding, self.conflicts = {}, 0

    def connect(self, *_args, **_options):
        return StandInConnection(self)


class StandInConnection:
    def __init__(self, database):
        self.database = database

    def close(self):
        pass

    @contextmanager
    def transaction(self):
        self.rows, self.binding = deepcopy((self.database.rows, self.database.binding))
        yield
        if self.database.conflicts:
            self.database.conflicts -= 1
            raise SerializationFailure("synthetic conflict at commit")
        self.database.rows, self.database.binding = self.rows, self.binding

    def execute(self, query, values=()):
        text, row, count = " ".join(query.split()), None, 1
        rows = self.rows
        if text.startswith("SELECT DISTINCT r->>"):
            return []  # These synthetic histories contain no refusals.
        if text.startswith("SELECT NOT"):
            row = (True,)
        elif text.startswith("SELECT h.state::text"):
            tenant, quote_id, version = values
            head = rows["head"].get((tenant, quote_id))
            if head:
                saved = rows["history"][tenant, quote_id, version or head["version"]]
                row = (json.dumps(saved["state"]), saved["maker"], saved["digest"], *head["references"])
        elif text.startswith("INSERT INTO core.idempotency_record"):
            tenant, actor, operation, key, fingerprint = values
            count = int((tenant, key) not in rows["command"])
            if count:
                rows["command"][tenant, key] = {"fingerprint": fingerprint, "receipt": None}
        elif text.startswith("SELECT request_sha256"):
            saved = rows["command"][values]
            row = (saved["fingerprint"], json.loads(saved["receipt"]), True)
        elif text.startswith("UPDATE core.idempotency_record"):
            rows["command"][values[2], values[5]]["receipt"] = values[1]
        elif text.startswith("SELECT version FROM contract.quote"):
            row = (rows["head"][values]["version"],) if values in rows["head"] else None
        elif text.startswith("INSERT INTO contract.quote ("):
            rows["head"][values[:2]] = {"version": 1, "references": values[2:]}
            row = (1,)
        elif text.startswith("UPDATE contract.quote SET"):
            head = rows["head"][values[:2]]
            assert head["version"] == values[2]
            head["version"] += 1
            row = (head["version"],)
        elif text.startswith("INSERT INTO contract.quote_evidence_binding"):
            count = int(values[:3] not in self.binding)
            self.binding.setdefault(values[:3], values[3])
        elif text.startswith("SELECT digest FROM contract.quote_evidence_binding"):
            row = (self.binding[values],)
        elif text.startswith("INSERT INTO contract.quote_history"):
            tenant, quote_id, version, _, maker, digest, _, _, state, _ = values
            rows["history"][tenant, quote_id, version] = {"maker": maker, "digest": digest,
                                                          "state": json.loads(state)}
        elif text.startswith("INSERT INTO core.audit_event"):
            rows["audit"].append((values[3], str(values[2])))
        elif text.startswith("INSERT INTO core.outbox"):
            rows["outbox"].append(json.loads(values[9]))
        else:
            assert text.startswith(("SET ", "SELECT set_config")), text
        return SimpleNamespace(rowcount=count, fetchone=lambda: row)


class SyntheticChain:
    def lock_prior_hash(self, db, tenant_id):
        return None


@pytest.fixture
def original():
    sources = Originals()
    sources.binding = QuoteScope(str(TENANT), str(uuid4()), str(uuid4()), str(uuid4()), MAKER.actor_id)
    sources.policy = VerifiedPolicy(
        tenant_id=str(TENANT), service_code=QUOTE_TERMS.service_code, offer_version=QUOTE_TERMS.offer_version,
        version=1, evidence_id="synthetic-policy", effective_from=LIVE - HOUR, valid_until=END + HOUR)
    sources.service_plan = plan_for(TENANT)
    return sources


@pytest.fixture
def database(monkeypatch):
    database = StandInDatabase()
    monkeypatch.setattr(psycopg, "connect", database.connect)
    return database


@pytest.fixture(params=["sqlite", "postgres"])
def service(request, tmp_path, original, database):
    repository = (SQLiteQuoteRepository(tmp_path / "quotes.sqlite3") if request.param == "sqlite"
                  else PostgresQuoteRepository("dbname=synthetic", audit_chain=SyntheticChain()))
    return QuoteCommands(repository, original, clock=lambda: original.now, application_progress=uc04(original))


def create(original, **changes):
    return replace(CREATE, payload={"opportunity_id": original.binding.opportunity_id, "terms_ref": "terms-1"},
                   **changes)


def refused(function, *args, **kwargs):
    with pytest.raises(PlatformError) as error:
        function(*args, **kwargs)
    return error.value.status, error.value.code, error.value.detail


def approve(service, original, version=1):
    digest = service.get(MAKER, QUOTE).snapshot.digest
    original.reviews["review"] = VerifiedReview(
        quote_digest=digest, evidence_id="review", actor_id=str(REVIEWER.actor_id), authority_ref="synthetic-band",
        action="approve", decided_at=original.now)
    original.receipts["accept"] = VerifiedReceipt(
        tenant_id=str(TENANT), customer_id=original.binding.customer_id, quote_digest=digest, approval_id="review",
        evidence_id="accept", outcome="accepted", occurred_at=original.now)
    return service.execute(replace(REVIEW, expected_version=version), REVIEWER)


def test_both_repositories_refuse_and_continue_alike(service, original):
    for state in STATES:
        reply = set_plan(state, original, TENANT)
        assert refused(service.execute, create(original), MAKER) == reply
        assert refused(service.get, MAKER, QUOTE)[:2] == (404, "QUOTE_NOT_FOUND")
    original.service_plan, original.availability = plan_for(TENANT), {}
    assert not service.execute(create(original), MAKER).replayed
    assert approve(service, original).version == 2
    assert service.execute(ACCEPT, ADAPTER).response["status"] == "accepted"
    accepted = service.accepted_for_application(OPERATOR, QUOTE, expected_version=3)
    assert accepted.approval.quote_digest == accepted.consent.quote_digest == accepted.snapshot.digest
    quote = service.get(MAKER, QUOTE)
    plan = original.service_plan
    assert (quote.plan.plan_digest, quote.plan.plan_version, quote.plan.reading_id) == (
        plan.releases[0].snapshot.digest, plan.version, "reading-1")
    suspend(original)
    assert refused(service.accepted_for_application, OPERATOR, QUOTE, expected_version=3) == (*BLOCKED, "suspended")
    assert refused(service.preview, OPERATOR, QUOTE)[:2] == (409, "QUOTE_PREVIEW_UNAVAILABLE")
    check_accepted_terms_stay(service, original)
    assert refused(service.execute, REVISE, MAKER) == (*BLOCKED, "suspended")
    assert service.execute(ACCEPT, ADAPTER).replayed and service.get(MAKER, QUOTE) == quote


def test_postgres_adapter_keeps_nothing_from_a_refused_command(original, database):
    service = QuoteCommands(PostgresQuoteRepository("dbname=synthetic", audit_chain=SyntheticChain()), original,
                            clock=lambda: original.now)
    empty = deepcopy(database.rows)
    suspend(original)
    assert refused(service.execute, create(original), MAKER) == (*BLOCKED, "suspended")
    assert database.rows == empty
    original.service_plan = plan_for(TENANT)
    service.execute(create(original), MAKER)
    approve(service, original)
    assert [len(database.rows[name]) for name in ("head", "history", "command", "audit", "outbox")] == [1, 2, 2, 2, 2]
    assert database.rows["audit"] == [("create_quote", str(MAKER.actor_id)), ("decide_quote", str(REVIEWER.actor_id))]


def test_a_retry_after_a_conflict_reads_the_plan_again(original, database, monkeypatch):
    """The first attempt passed the gate but did not commit. Its answer must not be reused."""
    service = QuoteCommands(PostgresQuoteRepository("dbname=synthetic", audit_chain=SyntheticChain()), original,
                            clock=lambda: original.now)
    empty, database.conflicts, asked = deepcopy(database.rows), 1, []

    def suspended_after_the_first_answer(scope, terms):
        answer = Originals.plan(original, scope, terms)
        asked.append(answer)
        if len(asked) == 1:
            suspend(original)
        return answer

    monkeypatch.setattr(original, "plan", suspended_after_the_first_answer, raising=False)
    assert refused(service.execute, create(original), MAKER) == (*BLOCKED, "suspended")
    assert len(asked) == 2 and database.rows == empty


def test_a_quote_stored_without_plan_evidence_still_loads_with_the_same_digest(service, original):
    service.execute(create(original), MAKER)
    quote = service.get(MAKER, QUOTE)
    state = asdict(quote)
    del state["plan"]
    earlier = _restore(_json(state))
    assert earlier == replace(quote, plan=None) and earlier.snapshot.digest == quote.snapshot.digest
