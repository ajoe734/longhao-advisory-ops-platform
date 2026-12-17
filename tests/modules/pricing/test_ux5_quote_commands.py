"""UC-13-C/E with synthetic authorities and separate connections to a real SQLite file."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
import sqlite3
from threading import Barrier
from uuid import UUID, uuid4

import pytest

from longhao_platform.types import Command, PlatformError, Principal
from modules.pricing.commands import QuoteCommands, QuoteScope
from modules.pricing.quotes import FixedTerms, VerifiedPolicy, VerifiedReceipt, VerifiedReview
from modules.pricing.repository import SQLiteQuoteRepository


START = datetime(2026, 12, 18, tzinfo=UTC)
END = START + timedelta(days=3)
TERMS = FixedTerms(
    service_code="synthetic", service_scope="每月服務檢視", offer_version="offer-2",
    package_version_id="package-4", tax_mapping_version="tax-3", amount="1200.00",
    currency="TWD", billing_interval="year", service_start=date(2027, 1, 1),
    service_end=date(2028, 1, 1), relationship="next_term", start_condition="次期生效",
    withdrawal_condition="成立前可撤回", valid_from=START, valid_until=END,
)
TENANT, QUOTE = uuid4(), uuid4()
SALES = Principal(uuid4(), TENANT, "maker", frozenset({"sales"}))
CHECKER = Principal(uuid4(), TENANT, "reviewer", frozenset({"sales_supervisor"}))
OPS = Principal(uuid4(), TENANT, "operator", frozenset({"contract_operator"}))
ADAPTER = Principal(uuid4(), TENANT, "provider", frozenset({"legendflow_adapter"}), "service")


def command(name, version, **payload):
    return Command(name, "fixed_quote", QUOTE, version, str(uuid4()), payload)


CREATE = command("create_quote", 0, opportunity_id="opportunity", terms_ref="terms-1")
REVIEW = command("decide_quote", 1, evidence_id="review")
ACCEPT = command("receive_quote_receipt", 2, evidence_id="accept")
REVISE = command("revise_quote", 3, terms_ref="terms-2")


class Sources:
    """Only upstream lookups are synthetic. Never derive evidence from a requested digest."""
    def __init__(self):
        self.now = START
        self.binding = QuoteScope(str(TENANT), "opportunity", "customer", "contract", SALES.actor_id)
        self.policy = VerifiedPolicy(
            tenant_id=str(TENANT), service_code=TERMS.service_code, offer_version=TERMS.offer_version,
            version=1, evidence_id="company", effective_from=START, valid_until=END + timedelta(days=1),
        )
        self.terms = {"terms-1": TERMS, "terms-2": replace(TERMS, amount="1350.00")}
        self.reviews = {}
        self.receipts = {}
        self.denied = set()

    def scope(self, principal, operation, quote_id, opportunity_id):
        if operation not in self.denied and opportunity_id == self.binding.opportunity_id:
            return self.binding

    def fixed_terms(self, scope, terms_ref):
        return self.terms.get(terms_ref)

    def current_policy(self, scope, terms):
        return self.policy

    def verified_review(self, principal, snapshot, evidence_id):
        return self.reviews.get(evidence_id)

    def verified_receipt(self, principal, snapshot, approval, evidence_id):
        return self.receipts.get(evidence_id)


@pytest.fixture
def sources():
    return Sources()


@pytest.fixture
def path(tmp_path):
    return tmp_path / "quotes.sqlite3"


def open_commands(path, sources):
    return QuoteCommands(SQLiteQuoteRepository(path), sources, clock=lambda: sources.now)


@pytest.fixture
def service(path, sources):
    return open_commands(path, sources)


@pytest.fixture
def draft(service, sources):
    result = service.execute(CREATE, SALES)
    quote = service.get(SALES, QUOTE)
    assert result.version == quote.version == 1
    sources.reviews["review"] = VerifiedReview(
        quote_digest=quote.snapshot.digest, evidence_id="review", actor_id=str(CHECKER.actor_id),
        authority_ref="synthetic-band", action="approve", decided_at=START, reason="internal cost floor",
    )
    return quote


@pytest.fixture
def approved(service, sources, draft):
    assert service.execute(REVIEW, CHECKER).version == 2
    q = draft.snapshot
    sources.receipts["accept"] = VerifiedReceipt(
        tenant_id=q.tenant_id, customer_id=q.customer_id, quote_digest=q.digest,
        approval_id="review", evidence_id="accept", outcome="accepted", occurred_at=START,
    )
    return service.get(SALES, QUOTE)


def counts(path):
    with closing(sqlite3.connect(path)) as db:
        return tuple(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("quote_head", "quote_history", "quote_command", "quote_audit", "quote_outbox"))


def test_two_connections_only_one_decision_wins(path, sources, draft):
    sources.reviews["second"] = replace(sources.reviews["review"], evidence_id="second",
                                        action="return", reason="capacity")
    barrier = Barrier(2)

    def decide(cmd):
        handler = open_commands(path, sources)
        barrier.wait(timeout=5)
        try:
            return handler.execute(cmd, CHECKER)
        except PlatformError as exc:
            assert exc.status == 412
            return None

    with ThreadPoolExecutor(2) as pool:
        commands = (REVIEW, command("decide_quote", 1, evidence_id="second"))
        results = list(pool.map(decide, commands))
    assert results.count(None) == 1
    reopened = open_commands(path, sources)
    current = reopened.get(SALES, QUOTE)
    assert current.version == 2 and reopened.get(SALES, QUOTE, version=1) == draft
    assert current.review == sources.reviews[commands[results.index(None) ^ 1].payload["evidence_id"]]
    assert counts(path) == (1, 2, 2, 2, 2)


def test_restart_history_and_original_result(path, service, sources, draft, approved):
    result = service.execute(ACCEPT, ADAPTER)
    accepted = service.get(SALES, QUOTE)
    assert service.accepted_for_application(OPS, QUOTE, expected_version=3).consent == sources.receipts["accept"]
    service.execute(REVISE, SALES)
    sources.receipts.clear()
    reopened = open_commands(path, sources)
    assert [reopened.get(SALES, QUOTE, version=i) for i in (1, 2, 3)] == [draft, approved, accepted]
    latest = reopened.get(SALES, QUOTE)
    assert latest.version == 4 and latest.snapshot.number == 2 and latest.snapshot.terms.amount == "1350.00"
    assert latest.receipts == () and latest.review is None
    assert reopened.accepted_for_application(OPS, QUOTE, expected_version=4) is None
    replay = reopened.execute(replace(ACCEPT, correlation_id=uuid4()), ADAPTER)
    assert replay == replace(result, replayed=True)
    assert counts(path) == (1, 4, 4, 4, 4)


@pytest.mark.parametrize("table", ["quote_head", "quote_history", "quote_command", "quote_audit", "quote_outbox"])
def test_each_write_failure_rolls_back_acceptance(table, path, sources, approved):
    operation = "UPDATE" if table == "quote_head" else "INSERT"
    with closing(sqlite3.connect(path)) as db:
        db.execute(f"CREATE TRIGGER fail AFTER {operation} ON {table} BEGIN SELECT RAISE(ABORT, 'fault'); END")
    with pytest.raises(sqlite3.IntegrityError, match="fault"):
        open_commands(path, sources).execute(ACCEPT, ADAPTER)
    assert counts(path) == (1, 2, 2, 2, 2)
    assert open_commands(path, sources).get(SALES, QUOTE) == approved
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TRIGGER fail")
    assert not open_commands(path, sources).execute(ACCEPT, ADAPTER).replayed
    assert counts(path) == (1, 3, 3, 3, 3)
