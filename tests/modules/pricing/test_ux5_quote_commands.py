"""UC-13-C/E with synthetic authorities and separate connections to a real SQLite file."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
import sqlite3
from threading import Barrier
from uuid import UUID, uuid4

import pytest

from longhao_platform.types import Command, PlatformError, Principal
from modules.pricing.commands import QuoteCommands, QuoteScope
from modules.pricing.plans import VerifiedAvailability
from modules.pricing.quotes import FixedTerms, VerifiedPolicy, VerifiedReceipt, VerifiedReview
from modules.pricing.repository import SQLiteQuoteRepository
from qa.test_ux_v4_subscriptions import platform as subscription_platform
from test_ux5_plan_versions import KINDS, TERMS as PLAN_TERMS, Plan, basis, decide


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


HOUR = timedelta(hours=1)
APPLICATION = str(uuid4())


def application_service(terms):
    """One UC-04 service selection with the same terms as the quote."""
    return {"quantity": 1, "quoted_price": {"amount": terms.amount, "currency": terms.currency},
            **{name: getattr(terms, name) for name in ("service_code", "offer_version", "billing_interval",
                                                       "tax_mapping_version")}}


PLAN = replace(PLAN_TERMS, effective_from=START, valid_until=END + timedelta(days=90), **{
    name: getattr(TERMS, name) for name in ("service_code", "service_scope", "offer_version", "package_version_id",
                                            "tax_mapping_version", "amount", "relationship")})


def plan_for(tenant):
    """An approved synthetic plan for TERMS, with room for new business."""
    bases = tuple(basis(PLAN, kind, tenant_id=tenant, effective_from=START - 3 * HOUR,
                        valid_until=PLAN.valid_until + HOUR) for kind in KINDS)
    plan = Plan.draft(tenant_id=tenant, plan_id="plan-a", terms=PLAN, bases=bases, maker_id="maker",
                      now=START - 2 * HOUR)
    return decide(plan.submit(expected_version=1, actor_id="maker", now=START - 2 * HOUR), at=START - HOUR)


class Sources:
    """Only upstream lookups are synthetic. Never derive evidence from a requested digest."""
    application_ended = False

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

    def sale_rights(self, scope, terms):
        return True, frozenset()

    def fixed_terms(self, scope, terms_ref):
        return self.terms.get(terms_ref)

    def current_policy(self, scope, terms):
        return self.policy

    def plan(self, scope, terms):
        plan = plan_for(scope.tenant_id)
        version = plan.releases[0].snapshot
        return plan, VerifiedAvailability(
            tenant_id=version.tenant_id, plan_id=version.plan_id, version_digest=version.digest,
            evidence_id="reading", basis_ids=tuple(b.evidence_id for b in version.bases), committed=0,
            overloaded=False, observed_at=self.now, valid_until=self.now + HOUR)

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


def uc04(sources):
    """UC-04 knows no application for the quote, or says that the one it had has ended."""
    return lambda snapshot: _command_progress(
        snapshot, state="withdrawn", contract_id=None, contract_state=None,
        fixed_total={"amount": snapshot.terms.amount, "currency": "TWD"}) if sources.application_ended else None


def open_commands(path, sources):
    return QuoteCommands(SQLiteQuoteRepository(path), sources, clock=lambda: sources.now,
                         application_progress=uc04(sources))


def check_accepted_terms_stay(service, sources):
    """An accepted version goes back to its case. New terms wait until UC-04 has ended the original."""
    with pytest.raises(PlatformError) as error:
        service.execute(REVISE, SALES)
    assert (error.value.code, error.value.detail) == ("QUOTE_CHANGE_BLOCKED", "accepted_open")
    sources.application_ended = True


def check_unresolved_deliveries(repository, sources, approved):
    """The same steps for both databases. ``repository()`` opens one the way a new process does."""
    class Provider:
        sent, asked, lost = [], [], True

        def send_once(self, key, customer, document):
            assert key not in self.sent
            self.sent.append(key)
            if self.lost:
                raise TimeoutError()
            return "sent"

        def lookup(self, key):
            self.asked.append(key)
            return "unknown" if self.lost or key not in self.sent else "sent"

    def process():
        return QuoteCommands(repository(), sources, clock=lambda: sources.now, application_progress=uc04(sources),
                             delivery=provider)

    def pending():
        return [tuple(row) for row in repository().pending_sends(TENANT)]

    def unknown(version):
        name = f"unknown-{version}"
        sources.receipts[name] = replace(sources.receipts["accept"], evidence_id=name, outcome="unknown")
        assert process().execute(command("receive_quote_receipt", version, evidence_id=name),
                                 ADAPTER).response["status"] == "unknown"

    def held(version, reason):
        sources.reviews["stop"] = replace(
            sources.reviews["review"], evidence_id="stop", action="withdraw", reason="capacity", decided_at=sources.now,
            quote_digest=process().get(CHECKER, QUOTE).snapshot.digest)
        for cmd, actor in ((command("revise_quote", version, terms_ref="terms-2"), SALES),
                           (command("decide_quote", version, evidence_id="stop"), CHECKER)):
            with pytest.raises(PlatformError) as error:
                process().execute(cmd, actor)
            assert (error.value.code, error.value.detail) == ("QUOTE_CHANGE_BLOCKED", reason)

    provider, first = Provider(), approved.snapshot.digest
    process().execute(command("send_quote", 2, digest=first), OPS)
    unknown(3)  # The reply is reported unknown before this document was ever handed over.
    assert pending() == [(QUOTE, 4, OPS.actor_id)] and provider.sent == []
    process().deliver_pending(TENANT)
    assert provider.sent == [first] and provider.asked == []
    unknown(4)  # The newest action is no longer the send. The hand-over stays unresolved all the same.
    assert pending() == [(QUOTE, 4, OPS.actor_id)]
    process().deliver_pending(TENANT)
    assert provider.sent == [first] and provider.asked == [first]
    held(5, "reply_unknown")

    # Expiry ends consent, but cannot settle a reserved delivery. Only the original
    # digest may be looked up until the provider confirms what happened to it.
    sources.now = END
    sources.terms["terms-2"] = replace(sources.terms["terms-2"], valid_until=END + 12 * HOUR)
    held(5, "delivery_unknown")
    process().deliver_pending(TENANT)
    assert pending() == [(QUOTE, 4, OPS.actor_id)]
    assert provider.sent == [first] and provider.asked == [first, first]
    provider.lost = False
    process().deliver_pending(TENANT)
    assert pending() == [] and provider.sent == [first] and provider.asked == [first] * 3

    # A separately approved offer can start only after that confirmation.
    provider.lost = True
    second = process().execute(command("revise_quote", 5, terms_ref="terms-2"), SALES).response["digest"]
    sources.reviews["second"] = replace(sources.reviews["review"], evidence_id="second", quote_digest=second,
                                        decided_at=END)
    process().execute(command("decide_quote", 6, evidence_id="second"), CHECKER)
    process().execute(command("send_quote", 7, digest=second), OPS)
    assert pending() == [(QUOTE, 8, OPS.actor_id)]
    process().deliver_pending(TENANT)
    assert provider.sent == [first, second] and provider.asked == [first] * 3
    held(8, "delivery_unknown")
    provider.lost = False
    process().deliver_pending(TENANT)
    assert provider.sent == [first, second] and provider.asked == [first] * 3 + [second]
    assert pending() == []
    asked = len(provider.asked)
    process().deliver_pending(TENANT)
    assert len(provider.asked) == asked
    assert process().execute(command("revise_quote", 8, terms_ref="terms-2"), SALES).response["number"] == 3
    process().deliver_pending(TENANT)
    assert provider.sent == [first, second]


def test_a_document_handed_over_is_only_looked_up_until_its_result_is_known(path, sources, approved):
    check_unresolved_deliveries(lambda: SQLiteQuoteRepository(path), sources, approved)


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
    assert current.review == sources.reviews[commands[1 - results.index(None)].payload["evidence_id"]]
    assert counts(path) == (1, 2, 2, 2, 2)


def test_restart_history_and_original_result(path, service, sources, draft, approved):
    result = service.execute(ACCEPT, ADAPTER)
    accepted = service.get(SALES, QUOTE)
    assert service.accepted_for_application(OPS, QUOTE, expected_version=3).consent == sources.receipts["accept"]
    check_accepted_terms_stay(service, sources)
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


def denied(status, function, *args, **kwargs):
    with pytest.raises(PlatformError) as error:
        function(*args, **kwargs)
    assert error.value.status == status


def test_role_assignment_and_revocation_checked_before_replay(service, sources, path, approved):
    assert service.execute(CREATE, SALES).replayed
    assert service.execute(REVIEW, CHECKER).replayed
    for actor in (replace(SALES, enabled=False), replace(SALES, roles=frozenset({"platform_admin"})),
                  replace(SALES, actor_type="customer"), replace(SALES, actor_id=uuid4())):
        denied(403, service.execute, CREATE, actor)
        denied(403, service.get, actor, QUOTE, version=1)
    denied(403, service.execute, REVIEW, replace(CHECKER, actor_type="service"))
    denied(403, service.execute, ACCEPT, replace(ADAPTER, actor_type="human"))
    denied(403, service.execute, ACCEPT, SALES)
    denied(403, service.get, ADAPTER, QUOTE)
    denied(403, service.preview, SALES, QUOTE)
    sources.denied.update(("decide_quote", "read_quote", "preview_quote"))
    denied(404, service.execute, REVIEW, CHECKER)
    denied(404, service.get, CHECKER, QUOTE)
    denied(404, service.preview, OPS, QUOTE)
    sources.binding = replace(sources.binding, owner_actor_id=uuid4())
    denied(403, service.execute, CREATE, SALES)
    assert counts(path) == (1, 2, 2, 2, 2)


def test_same_ids_and_key_are_isolated_by_server_tenant(service, sources, path, approved):
    other = uuid4()
    sales = replace(SALES, tenant_id=other)
    denied(404, service.get, sales, QUOTE)
    denied(404, service.get, sales, QUOTE, version=1)
    denied(404, service.preview, replace(OPS, tenant_id=other), QUOTE)
    denied(404, service.execute, ACCEPT, replace(ADAPTER, tenant_id=other))
    denied(404, service.execute, CREATE, sales)  # upstream still returns the first tenant
    original = sources.binding
    sources.binding = replace(original, tenant_id=str(other), customer_id="other", preceding_contract_id="other")
    sources.policy = replace(sources.policy, tenant_id=str(other))
    assert not service.execute(CREATE, sales).replayed
    assert service.get(sales, QUOTE).snapshot.customer_id == "other"
    denied(404, service.get, SALES, QUOTE)
    sources.binding = original
    assert service.get(SALES, QUOTE) == approved
    assert counts(path) == (2, 3, 3, 3, 3)


@pytest.mark.parametrize("field", ["customer_id", "preceding_contract_id", "opportunity_id"])
def test_ownership_drift_blocks_history_replay_and_application(field, service, sources, approved):
    service.execute(ACCEPT, ADAPTER)
    sources.binding = replace(sources.binding, **{field: "different"})
    denied(404, service.get, SALES, QUOTE, version=1)
    denied(404, service.execute, ACCEPT, ADAPTER)
    denied(404, service.execute, REVISE, SALES)
    denied(404, service.accepted_for_application, OPS, QUOTE, expected_version=3)


def test_key_cannot_change_actor_operation_target_content_or_expected_version(service, path, approved):
    denied(409, service.execute, replace(REVIEW, payload={"evidence_id": "other"}), CHECKER)
    denied(409, service.execute, replace(REVIEW, expected_version=2), CHECKER)
    denied(409, service.execute, REVIEW, replace(CHECKER, actor_id=uuid4()))
    denied(409, service.execute, replace(ACCEPT, idempotency_key=REVIEW.idempotency_key), ADAPTER)
    denied(409, service.execute, replace(CREATE, aggregate_id=uuid4()), SALES)
    denied(412, service.execute, replace(CREATE, idempotency_key="fresh-create"), SALES)
    denied(412, service.execute, replace(REVIEW, idempotency_key="new-review"), CHECKER)
    assert service.get(SALES, QUOTE) == approved
    assert counts(path) == (1, 2, 2, 2, 2)


@pytest.mark.parametrize("field", [
    "verified", "policy", "authority_ref", "roles", "tenant_id", "customer_id", "actor_id", "outcome",
    "action", "occurred_at", "terms", "amount",
])
def test_payload_cannot_assert_authority_or_terms(field, service, path, approved):
    for cmd, actor in ((CREATE, SALES), (REVIEW, CHECKER), (ACCEPT, ADAPTER)):
        denied(422, service.execute, replace(cmd, payload={**cmd.payload, field: True}), actor)
    assert counts(path) == (1, 2, 2, 2, 2)


def test_invalid_envelope_and_unknown_document_are_not_recorded(path, service):
    denied(428, service.execute, replace(CREATE, idempotency_key=""), SALES)
    denied(422, service.execute, replace(CREATE, expected_version=False), SALES)
    denied(422, service.execute, replace(CREATE, aggregate_type="subscription"), SALES)
    denied(404, service.execute, replace(CREATE, name="approve_quote"), SALES)
    denied(422, service.execute, replace(CREATE, payload={**CREATE.payload, "terms_ref": False}), SALES)
    denied(422, service.execute, replace(CREATE, payload={**CREATE.payload, "terms_ref": "missing"}), SALES)
    assert counts(path) == (0, 0, 0, 0, 0)


def test_checker_must_be_independent_and_bound_to_verified_original(service, sources, draft):
    original = sources.reviews["review"]
    maker = replace(SALES, roles=CHECKER.roles)
    sources.reviews["review"] = replace(original, actor_id=str(maker.actor_id))
    denied(403, service.execute, REVIEW, maker)
    denied(403, service.execute, REVIEW, CHECKER)
    for bad in (None, True, replace(original, evidence_id="other")):
        sources.reviews["review"] = bad
        denied(403, service.execute, REVIEW, CHECKER)
    sources.reviews["review"] = replace(original, quote_digest="other")
    denied(409, service.execute, REVIEW, CHECKER)
    assert service.get(CHECKER, QUOTE) == draft
    sources.reviews["review"] = original
    assert not service.execute(REVIEW, CHECKER).replayed


def test_verified_receipt_requires_original_binding(service, sources, approved):
    original = sources.receipts["accept"]
    for bad in (None, True, replace(original, evidence_id="other")):
        sources.receipts["accept"] = bad
        denied(403, service.execute, ACCEPT, ADAPTER)
    for field in ("tenant_id", "customer_id", "quote_digest", "approval_id"):
        sources.receipts["accept"] = replace(original, **{field: "other"})
        denied(409, service.execute, ACCEPT, ADAPTER)
    assert service.get(SALES, QUOTE) == approved
    sources.receipts["accept"] = original
    assert not service.execute(ACCEPT, ADAPTER).replayed


def test_policy_is_current_at_decision_preview_receipt_and_recheck(service, sources, draft):
    policy = sources.policy
    sources.policy = None
    denied(409, service.execute, REVIEW, CHECKER)
    sources.policy = policy
    service.execute(REVIEW, CHECKER)
    preview = service.preview(OPS, QUOTE)
    assert preview.pop("customer_id") == "customer"
    assert preview == service.get(SALES, QUOTE).customer_preview(now=START, policy=policy)
    assert "internal cost floor" not in str(preview)
    sources.receipts["accept"] = VerifiedReceipt(
        tenant_id=str(TENANT), customer_id="customer", quote_digest=draft.snapshot.digest,
        approval_id="review", evidence_id="accept", outcome="accepted", occurred_at=START,
    )
    sources.policy = replace(policy, version=2)
    denied(409, service.preview, OPS, QUOTE)
    denied(409, service.execute, ACCEPT, ADAPTER)
    sources.policy = policy
    service.execute(ACCEPT, ADAPTER)
    sources.policy = None
    assert service.accepted_for_application(OPS, QUOTE, expected_version=3) is None
    denied(412, service.accepted_for_application, OPS, QUOTE, expected_version=2)


def test_policy_approval_needs_revision_and_return_preserves_history(service, sources):
    policy = sources.policy
    sources.policy = None
    assert service.execute(CREATE, SALES).response["status"] == "internal_simulation"
    sources.policy = policy
    denied(409, service.preview, OPS, QUOTE)
    assert service.execute(replace(REVISE, expected_version=1), SALES).response["status"] == "pending_approval"
    q = service.get(CHECKER, QUOTE)
    sources.reviews["review"] = VerifiedReview(
        quote_digest=q.snapshot.digest, evidence_id="review", actor_id=str(CHECKER.actor_id),
        authority_ref="band", action="return", decided_at=START, reason="capacity",
    )
    assert service.execute(replace(REVIEW, expected_version=2), CHECKER).response["status"] == "returned"
    denied(409, service.preview, OPS, QUOTE)
    service.execute(command("revise_quote", 3, terms_ref="terms-1"), SALES)
    assert service.get(SALES, QUOTE, version=3).review.reason == "capacity"
    assert service.get(SALES, QUOTE).snapshot.number == 3
    assert service.get(SALES, QUOTE).review is None
    assert service.get(SALES, QUOTE, version=1).snapshot.policy is None


def test_late_receipt_and_expired_consent(service, sources, approved):
    sources.now = END
    denied(409, service.execute, ACCEPT, ADAPTER)  # occurred in time but arrived too late
    denied(409, service.preview, OPS, QUOTE)
    assert service.get(SALES, QUOTE) == approved
    sources.now = END - timedelta(microseconds=1)
    service.execute(ACCEPT, ADAPTER)
    assert service.accepted_for_application(OPS, QUOTE, expected_version=3)
    sources.now = END
    assert service.accepted_for_application(OPS, QUOTE, expected_version=3) is None


def test_withdrawal_survives_reopen(path, service, sources, approved):
    sources.reviews["withdraw"] = replace(approved.review, action="withdraw", evidence_id="withdraw", reason="capacity")
    result = service.execute(command("decide_quote", 2, evidence_id="withdraw"), CHECKER)
    assert result.response["status"] == "withdrawn"
    reopened = open_commands(path, sources)
    assert reopened.get(SALES, QUOTE).withdrawal == sources.reviews["withdraw"]
    denied(409, reopened.execute, replace(ACCEPT, expected_version=3), ADAPTER)


@pytest.mark.parametrize(("first", "next_outcome", "next_id"), [
    ("accepted", "rejected", "rejection"), ("rejected", "accepted", "new-consent"),
    ("read", "accepted", "accept"),
])
def test_conflict_keeps_both_originals_even_if_old_success_is_replayed(
    first, next_outcome, next_id, path, service, sources, approved,
):
    initial = replace(sources.receipts["accept"], outcome=first)
    sources.receipts["accept"] = initial
    result = service.execute(ACCEPT, ADAPTER)
    other = replace(initial, evidence_id=next_id, outcome=next_outcome)
    sources.receipts[next_id] = other
    conflict = service.execute(command("receive_quote_receipt", 3, evidence_id=next_id), ADAPTER)
    assert conflict.response["status"] == "conflict"
    reopened = open_commands(path, sources)
    assert reopened.execute(ACCEPT, ADAPTER) == replace(result, replayed=True)
    assert reopened.get(SALES, QUOTE).receipts == (initial, other)
    assert reopened.accepted_for_application(OPS, QUOTE, expected_version=4) is None
    assert counts(path) == (1, 4, 4, 4, 4)


def test_unknown_lookup_and_identical_evidence_with_new_key(path, service, sources, approved):
    sources.receipts["lookup"] = replace(sources.receipts["accept"], evidence_id="lookup", outcome="unknown")
    original = command("receive_quote_receipt", 2, evidence_id="lookup")
    assert service.execute(original, ADAPTER).response["status"] == "unknown"
    assert service.accepted_for_application(OPS, QUOTE, expected_version=3) is None
    duplicate = command("receive_quote_receipt", 3, evidence_id="lookup")
    result = service.execute(duplicate, ADAPTER)
    assert result.version == 3 and not result.event_ids
    assert counts(path) == (1, 3, 4, 3, 3)
    service.execute(replace(ACCEPT, expected_version=3), ADAPTER)
    assert service.accepted_for_application(OPS, QUOTE, expected_version=4).consent == sources.receipts["accept"]
    assert open_commands(path, sources).execute(duplicate, ADAPTER) == replace(result, replayed=True)
    assert counts(path) == (1, 4, 5, 4, 4)


def test_cannot_rebind_used_evidence_to_revision(service, path, sources, approved):
    service.execute(ACCEPT, ADAPTER)
    check_accepted_terms_stay(service, sources)
    service.execute(REVISE, SALES)
    digest = service.get(CHECKER, QUOTE).snapshot.digest
    sources.reviews["review"] = replace(approved.review, quote_digest=digest)
    denied(409, service.execute, command("decide_quote", 4, evidence_id="review"), CHECKER)
    sources.reviews["new"] = replace(sources.reviews["review"], evidence_id="new")
    service.execute(command("decide_quote", 4, evidence_id="new"), CHECKER)
    cmd = command("receive_quote_receipt", 5, evidence_id="accept")
    denied(409, service.execute, cmd, ADAPTER)
    sources.receipts["accept"] = replace(sources.receipts["accept"], quote_digest=digest, approval_id="new")
    denied(409, service.execute, cmd, ADAPTER)
    assert counts(path) == (1, 5, 5, 6, 6)
    assert service.details(CHECKER, QUOTE)[1]["clarifications"] == [{"version": 2, "evidence_id": "accept"}]
    assert service.accepted_for_application(OPS, QUOTE, expected_version=5) is None


def test_minimal_audit_chain_and_pending_outbox_correspond_to_result(path, service, approved):
    result = service.execute(ACCEPT, ADAPTER)
    with closing(sqlite3.connect(path)) as db:
        previous = None
        for record, digest in db.execute("SELECT record, event_hash FROM quote_audit ORDER BY sequence"):
            audit = json.loads(record)
            assert audit["prior_hash"] == previous
            assert digest == sha256(record.encode()).hexdigest()
            assert "internal cost floor" not in record
            previous = digest
        assert (audit["actor_id"], audit["action"], audit["correlation_id"]) == (
            str(ADAPTER.actor_id), ACCEPT.name, str(ACCEPT.correlation_id),
        )
        event = db.execute(
            "SELECT tenant,quote_id,version,event_type,status,correlation_id,payload,payload_sha256 "
            "FROM quote_outbox WHERE event_id=?", (str(result.event_ids[0]),),
        ).fetchone()
    assert event[:6] == (str(TENANT), str(QUOTE), 3, "pricing.quote_changed", "pending", str(ACCEPT.correlation_id))
    assert sha256(event[6].encode()).hexdigest() == event[7]
    assert json.loads(event[6]) == result.response == {
        "status": "accepted", "number": 1, "digest": approved.snapshot.digest,
    }


def test_failure_and_replay_leave_existing_application_and_business_records_untouched(
    service, sources, subscription_platform,
):
    demo, _, _, active = subscription_platform
    world = demo.world
    subscriptions = world.service("M02", "subscriptions")

    def records():
        return (
            tuple(world.modules[m].repository.snapshot() for m in ("M01", "M02", "M10", "M12", "M14")),
            dict(subscriptions.requests), dict(subscriptions.records), tuple(world.events),
        )

    before = records()
    contract = active["contract_id"]
    assert before[0][1].contracts[(world.tenant_id, contract)].status == "effective"
    assert any(e.contract_id == contract and e.status == "active" for e in before[0][1].entitlements.values())
    sales, checker, adapter = (replace(actor, tenant_id=UUID(world.tenant_id)) for actor in (SALES, CHECKER, ADAPTER))
    sources.binding = replace(sources.binding, customer_id=active["customer_id"], preceding_contract_id=contract,
                              tenant_id=world.tenant_id)
    sources.policy = replace(sources.policy, tenant_id=world.tenant_id)
    digest = service.execute(CREATE, sales).response["digest"]
    sources.reviews["review"] = VerifiedReview(
        quote_digest=digest, evidence_id="review", actor_id=str(checker.actor_id),
        authority_ref="band", action="approve", decided_at=START,
    )
    service.execute(REVIEW, checker)
    denied(403, service.execute, ACCEPT, adapter)
    assert records() == before
    sources.receipts["accept"] = VerifiedReceipt(
        tenant_id=world.tenant_id, customer_id=active["customer_id"], quote_digest=digest,
        approval_id="review", evidence_id="accept", outcome="accepted", occurred_at=START,
    )
    assert service.execute(ACCEPT, adapter).response["status"] == "accepted"
    assert service.execute(ACCEPT, adapter).replayed
    assert records() == before


@pytest.mark.parametrize("change", [{"correlation_id": "untrusted text"}, {"causation_id": "untrusted text"}])
def test_only_uuid_trace_references_can_reach_audit_and_outbox(change, service, path):
    denied(422, service.execute, replace(CREATE, **change), SALES)
    assert counts(path) == (0, 0, 0, 0, 0)


def test_invalid_history_version_is_a_client_error(service, draft):
    for version in (False, 0, 2**64):
        denied(422, service.get, SALES, QUOTE, version=version)


def test_simultaneous_same_key_replays_original_event_once(path, sources):
    barrier = Barrier(2)

    def create(_):
        handler = open_commands(path, sources)
        barrier.wait(timeout=5)
        return handler.execute(CREATE, SALES)

    with ThreadPoolExecutor(2) as pool:
        first, second = sorted(pool.map(create, range(2)), key=lambda result: result.replayed)
    assert not first.replayed and second == replace(first, replayed=True)
    assert counts(path) == (1, 1, 1, 1, 1)


def test_failed_initial_insert_leaves_no_head_or_key(path, service):
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TRIGGER fail AFTER INSERT ON quote_head BEGIN SELECT RAISE(ABORT, 'fault'); END")
    with pytest.raises(sqlite3.IntegrityError, match="fault"):
        service.execute(CREATE, SALES)
    assert counts(path) == (0, 0, 0, 0, 0)
    denied(404, service.get, SALES, QUOTE)
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TRIGGER fail")
    assert not service.execute(CREATE, SALES).replayed


def test_revision_maker_is_persisted_across_assignment_change(service, path, sources, draft):
    new_owner = replace(SALES, actor_id=uuid4(), roles=frozenset({"sales", "sales_supervisor"}))
    sources.binding = replace(sources.binding, owner_actor_id=new_owner.actor_id)
    denied(403, service.execute, replace(REVISE, expected_version=1), SALES)
    result = service.execute(replace(REVISE, expected_version=1), new_owner)
    sources.binding = replace(sources.binding, owner_actor_id=SALES.actor_id)
    sources.reviews["review"] = replace(sources.reviews["review"], actor_id=str(new_owner.actor_id),
                                        quote_digest=result.response["digest"])
    reopened = open_commands(path, sources)
    denied(403, reopened.execute, replace(REVIEW, expected_version=2), new_owner)
    sources.reviews["review"] = replace(sources.reviews["review"], actor_id=str(CHECKER.actor_id))
    assert reopened.execute(replace(REVIEW, expected_version=2), CHECKER).version == 3


def test_journal_outbox_failure_rolls_back_audit_and_document(path):
    repo = SQLiteQuoteRepository(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TRIGGER fail_event BEFORE INSERT ON quote_outbox "
                   "BEGIN SELECT RAISE(ABORT, 'outbox failed'); END")
    with pytest.raises(sqlite3.IntegrityError, match="outbox failed"):
        repo.write(SALES, QUOTE, lambda tx: tx.journal.append("assessment", str(uuid4()), 0,
                                                              {"choice": "trial"}, START, uuid4()))
    with repo.read(SALES, QUOTE) as tx:
        assert tx.journal.entries("assessment") == []
    assert counts(path) == (0, 0, 0, 0, 0)


def _command_progress(snapshot, **overrides):
    base = {
        "application_id": APPLICATION, "service_selections": [application_service(snapshot.terms)],
        "preceding_contract_id": snapshot.preceding_contract_id,
        "package_version_id": snapshot.terms.package_version_id,
        "fixed_total": {"amount": "1200.00", "currency": "TWD"},
        "billing_interval": "year",
        "customer_signature": {"state": "verified"},
        "company_acceptance": "accepted",
        "checks": {"kyc": "passed", "suitability": "passed", "business_clearance": "passed"},
        "payment": {"state": "confirmed"},
        "contract_state": "effective",
        "contract_id": str(uuid4()),
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize("amount", ["1200", "1200.00", "1200.000000"])
def test_command_application_accepts_legal_equivalent_fixed_amounts(path, sources, approved, amount):
    holder = {}
    handler = QuoteCommands(
        SQLiteQuoteRepository(path),
        sources,
        clock=lambda: sources.now,
        application_progress=lambda snap: holder["value"],
    )
    handler.execute(ACCEPT, ADAPTER)
    before = counts(path)
    accepted = handler.accepted_for_application(OPS, QUOTE, expected_version=3)
    holder["value"] = _command_progress(accepted.snapshot, fixed_total={"amount": amount, "currency": "TWD"})
    assert handler.application(accepted.snapshot) == {
        "application_conditions": [],
        "contract_impact": "contract_review", "application_id": APPLICATION,
    }
    _, details = handler.details(SALES, QUOTE)
    assert details["application_conditions"] == []
    assert "contract_impact" not in details
    assert counts(path) == before


@pytest.mark.parametrize("bad_factory", [
    lambda snap: _command_progress(snap, fixed_total={"amount": "1200.000001", "currency": "TWD"}),
    lambda snap: _command_progress(snap, fixed_total={"amount": "1200.0000000", "currency": "TWD"}),
    lambda snap: _command_progress(snap, fixed_total={"amount": "1200.00", "currency": "USD"}),
    lambda snap: _command_progress(snap, billing_interval="month"),
    lambda snap: {k: v for k, v in _command_progress(snap).items() if k != "fixed_total"},
    lambda snap: _command_progress(snap, fixed_total={"amount": True, "currency": "TWD"}),
    lambda snap: _command_progress(snap, fixed_total={"amount": 1200.0, "currency": "TWD"}),
    lambda snap: _command_progress(snap, fixed_total={"amount": "NaN", "currency": "TWD"}),
    lambda snap: _command_progress(snap, fixed_total={"amount": "Infinity", "currency": "TWD"}),
    lambda snap: _command_progress(snap, fixed_total={"amount": Decimal("1200.00"), "currency": "TWD"}),
    lambda snap: ["not-a-mapping"],
    lambda snap: _command_progress(snap, application_id="application"),
    lambda snap: _command_progress(snap, service_selections=[]),
    lambda snap: _command_progress(snap, service_selections=None),
    lambda snap: _command_progress(snap, service_selections=[
        application_service(snap.terms), {**application_service(snap.terms), "service_code": "added"}]),
    *(lambda snap, name=name: _command_progress(snap, service_selections=[
        {**application_service(snap.terms), name: "other"}]) for name in application_service(TERMS)),
    lambda snap: _command_progress(snap, service_selections=[application_service(snap.terms)] * 2),
    *(lambda snap, change=change: _command_progress(snap, service_selections=[
        {**application_service(snap.terms), **change}]) for change in (
            {"quantity": 2, "quoted_price": {"amount": "600.00", "currency": "TWD"}}, {"quantity": True},
            {"quoted_price": {"amount": "1300.00", "currency": "TWD"}},
            {"quoted_price": {"amount": "1200.00", "currency": "USD"}}, {"quoted_price": {}})),
    lambda snap: _command_progress(snap, contract_id=True),
    lambda snap: _command_progress(snap, contract_id="contract-effective"),
    lambda snap: _command_progress(snap, contract_id="12345678123456781234567812345678"),
    lambda snap: _command_progress(snap, contract_id=f"{{{uuid4()}}}"),
    lambda snap: _command_progress(snap, contract_id=f"urn:uuid:{uuid4()}"),
    lambda snap: _command_progress(snap, contract_id=f"{uuid4()}\n"),
    lambda snap: _command_progress(snap, contract_id=uuid4()),
    lambda snap: _command_progress(snap, contract_id=None),
    lambda snap: _command_progress(snap, contract_state=None),
    lambda snap: _command_progress(snap, contract_state=""),
    lambda snap: _command_progress(snap, customer_signature={"state": ""}),
    lambda snap: _command_progress(snap, customer_signature={"state": "signed"}),
    lambda snap: _command_progress(snap, checks={"kyc": "", "suitability": "passed", "business_clearance": "passed"}),
    lambda snap: _command_progress(snap, checks={"kyc": "approved", "suitability": "passed", "business_clearance": "passed"}),
    lambda snap: _command_progress(snap, company_acceptance=""),
    lambda snap: _command_progress(snap, company_acceptance="approved"),
    lambda snap: _command_progress(snap, payment={"state": ""}),
    lambda snap: _command_progress(snap, payment={"state": "paid"}),
], ids=[
    "precision_diff", "exceeds_6_decimals", "currency_mismatch", "interval_mismatch",
    "missing_fixed_total", "bool_amount", "float_amount", "nan_amount",
    "infinity_amount", "decimal_amount", "non_mapping_progress", "non_uuid_application", "no_service",
    "missing_services", "extra_service", "other_quantity", "other_unit_price", "other_service", "other_offer_version",
    "other_service_interval", "other_tax_mapping", "repeated_line", "same_total_other_quantity", "bool_quantity",
    "unit_price_mismatch", "unit_currency_mismatch", "missing_unit_price", "bool_contract_id",
    "non_uuid_contract_id", "compact_hex_contract_id", "braced_contract_id", "urn_contract_id",
    "newline_contract_id", "uuid_obj_contract_id", "missing_contract_id_with_state",
    "missing_contract_state_with_id", "empty_contract_state", "empty_signature_state",
    "non_enum_signature_state", "empty_kyc_state", "non_enum_kyc_state",
    "empty_company_acceptance", "non_enum_company_acceptance", "empty_payment_state",
    "non_enum_payment_state",
])
def test_command_application_rejects_invalid_progress_without_mutating_db(path, sources, approved, bad_factory):
    holder = {}
    handler = QuoteCommands(
        SQLiteQuoteRepository(path),
        sources,
        clock=lambda: sources.now,
        application_progress=lambda snap: holder["value"],
    )
    handler.execute(ACCEPT, ADAPTER)
    before = counts(path)
    accepted = handler.accepted_for_application(OPS, QUOTE, expected_version=3)
    holder["value"] = bad_factory(accepted.snapshot)
    expected = {"application_conditions": ["unknown"], "contract_impact": "verify_before_action"}
    assert handler.application(accepted.snapshot) == expected
    _, details = handler.details(SALES, QUOTE)
    assert details["application_conditions"] == ["unknown"]
    assert "contract_impact" not in details
    assert counts(path) == before


def test_command_application_preserves_draft_null_contract_and_valid_non_final_enums(path, sources, approved):
    holder = {}
    handler = QuoteCommands(
        SQLiteQuoteRepository(path),
        sources,
        clock=lambda: sources.now,
        application_progress=lambda snap: holder["value"],
    )
    handler.execute(ACCEPT, ADAPTER)
    before = counts(path)
    accepted = handler.accepted_for_application(OPS, QUOTE, expected_version=3)
    holder["value"] = _command_progress(
        accepted.snapshot,
        customer_signature={"state": "pending"},
        checks={"kyc": "pending", "suitability": "failed", "business_clearance": "pending"},
        company_acceptance="changes_requested",
        payment={"state": "received"},
        contract_id=None,
        contract_state=None,
    )
    expected_conditions = [
        "signature", "kyc", "suitability", "business_clearance", "company", "payment", "contract",
    ]
    assert handler.application(accepted.snapshot) == {
        "application_conditions": expected_conditions,
        "contract_impact": "application_review", "application_id": APPLICATION,
    }
    _, details = handler.details(SALES, QUOTE)
    assert details["application_conditions"] == expected_conditions
    assert "contract_impact" not in details
    assert counts(path) == before
