"""G12 of ux5-pricing-subflow-behavior.md: surface overlap, break and unknown period conflicts.

HTTP cases run through compose_pricing and create_app against the synthetic M02 contract world.
Repository parity tests run SQLite and the StandIn PostgreSQL adapter without connecting to PG.
Every price, policy, plan, approval and receipt here is synthetic. None is company policy.
"""
from contextlib import closing
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta, timezone
import json
import sqlite3
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
import pytest

from modules.pricing.commands import QuoteCommands, QuoteScope
from modules.pricing.plans import _months_after
from modules.pricing.postgres_repository import PostgresQuoteRepository
from modules.pricing.quotes import (
    PeriodConflict, VerifiedPolicy, VerifiedReceipt, VerifiedReview, assess_period_conflict,
)
from modules.pricing.repository import SQLiteQuoteRepository, _json, _restore
from test_ux5_plan_versions import HOUR, LIVE, QUOTE_TERMS
from test_ux5_pricing_subflow_behavior import (
    CHECKER, END, OPS, OTHER_SALES, SALES, case as case, current_service, host as host, ok,
    preceding_service_end, quote_member_service, tells, untouched,
)
from test_ux5_quote_commands import (
    ACCEPT, ADAPTER, CHECKER as REVIEWER, CREATE, QUOTE, REVIEW, SALES as MAKER, TENANT,
)
from test_ux5_recorded_gap_fix import Originals, StandInDatabase, SyntheticChain, plan_for


def _expected_conflict(relationship, end, start, end_new):
    if relationship == "parallel":
        return None
    if end is None:
        return {
            "status": "unknown", "relationship": relationship,
            "preceding_service_end": None, "service_start": start.isoformat(),
            "affected_start": None, "affected_end": None, "affected_days": None,
            "fee_impact": "pending_approval",
        }
    if start == end:
        return None
    if start < end:
        affected_end = min(end_new, end)
        return {
            "status": "overlap", "relationship": relationship,
            "preceding_service_end": end.isoformat(), "service_start": start.isoformat(),
            "affected_start": start.isoformat(), "affected_end": affected_end.isoformat(),
            "affected_days": (affected_end - start).days, "fee_impact": "pending_approval",
        }
    return {
        "status": "break", "relationship": relationship,
        "preceding_service_end": end.isoformat(), "service_start": start.isoformat(),
        "affected_start": end.isoformat(), "affected_end": start.isoformat(),
        "affected_days": (start - end).days, "fee_impact": "pending_approval",
    }


def _rewrite_state(path, quote_id, version, transform):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TRIGGER IF EXISTS quote_history_no_update")
        row = db.execute(
            "SELECT state FROM quote_history WHERE quote_id=? AND version=?", (quote_id, version),
        ).fetchone()
        state = json.loads(row[0])
        transform(state)
        db.execute(
            "UPDATE quote_history SET state=? WHERE quote_id=? AND version=?",
            (_json(state), quote_id, version),
        )


# Overlap and break via HTTP


@pytest.mark.parametrize("relationship", ["replace", "next_term"])
@pytest.mark.parametrize("days", [-10, -1, 1, 10], ids=["overlap-10d", "overlap-1d", "break-1d", "break-10d"])
def test_overlap_and_break_are_reported_without_blocking_approval_or_touching_side_effects(
    host, case, relationship, days,
):
    end = current_service(host)["service_end"]
    assert case.originals.binding.preceding_service_end == end
    start = end + timedelta(days=days)
    service_end = _months_after(start, 12)
    quote_member_service(case, relationship=relationship, service_start=start, service_end=service_end)
    expected = _expected_conflict(relationship, end, start, service_end)

    with untouched(host):
        created = ok(case.create(), 201)
        assert created["status"] == "pending_approval"
        assert set(created) == {"quote_id", "version", "number", "digest", "status"}
        assert case.read()["period_conflict"] == expected

        approved = ok(case.review())
        assert approved["status"] == "awaiting_customer"
        assert case.read()["period_conflict"] == expected

        preview = ok(case.preview())
        assert "period_conflict" not in preview
        assert "fee_impact" not in preview
        assert preview["service_start"] == start.isoformat()

        accepted = ok(case.receipt("accepted"))
        assert accepted["status"] == "accepted" and case.accepted()
        assert case.read()["period_conflict"] == expected


def test_short_replacement_caps_overlap_end_at_new_service_end(host):
    end = current_service(host)["service_end"]
    start = end - timedelta(days=20)
    service_end = end - timedelta(days=5)
    terms = {**current_service(host), "relationship": "replace", "service_start": start, "service_end": service_end}
    quoted = replace(QUOTE_TERMS, **terms)
    conflict = assess_period_conflict(quoted, end)
    assert conflict.to_api() == {
        "status": "overlap", "relationship": "replace",
        "preceding_service_end": end.isoformat(), "service_start": start.isoformat(),
        "affected_start": start.isoformat(), "affected_end": service_end.isoformat(),
        "affected_days": 15, "fee_impact": "pending_approval",
    }
    with pytest.raises(ValueError, match="invalid overlap period record"):
        PeriodConflict(
            status="overlap", relationship="replace",
            preceding_service_end=end, service_start=start,
            affected_start=start, affected_end=end + timedelta(days=1),
            affected_days=21, fee_impact="pending_approval",
        )


# Aligned and parallel produce no false alarm


@pytest.mark.parametrize("relationship", ["replace", "next_term"])
def test_aligned_start_date_reports_no_conflict_and_follows_normal_flow(host, case, relationship):
    end = current_service(host)["service_end"]
    quote_member_service(case, relationship=relationship, service_start=end, service_end=_months_after(end, 12))
    with untouched(host):
        assert ok(case.create(), 201)["status"] == "pending_approval"
        body = case.read()
        assert "period_conflict" not in body
        assert not tells(body, "overlap", "break", "conflict", "impact")
        assert ok(case.review())["status"] == "awaiting_customer"
        assert "period_conflict" not in case.read()
        assert ok(case.preview())["service_start"] == end.isoformat()
        assert ok(case.receipt("accepted"))["status"] == "accepted" and case.accepted()
        assert "period_conflict" not in case.read()


@pytest.mark.parametrize("days", [-10, 0, 10])
@pytest.mark.parametrize("missing_end", [False, True])
def test_parallel_quote_reports_no_period_conflict(host, case, days, missing_end):
    end = current_service(host)["service_end"]
    if missing_end:
        case.originals.binding = replace(case.originals.binding, preceding_service_end=None)
    start = end + timedelta(days=days)
    quote_member_service(case, relationship="parallel", service_code="additional-service", service_start=start, service_end=_months_after(start, 12))
    assert ok(case.create(), 201)["status"] == "pending_approval"
    body = case.read()
    assert "period_conflict" not in body
    assert not tells(body, "overlap", "break", "conflict", "impact")


# Unavailable source and legacy rows


@pytest.mark.parametrize("relationship", ["replace", "next_term"])
def test_missing_preceding_contract_end_reports_unknown_not_aligned(host, case, relationship):
    end = current_service(host)["service_end"]
    case.originals.binding = replace(case.originals.binding, preceding_service_end=None)
    quote_member_service(case, relationship=relationship, service_start=end, service_end=_months_after(end, 12))
    expected = {
        "status": "unknown", "relationship": relationship,
        "preceding_service_end": None, "service_start": end.isoformat(),
        "affected_start": None, "affected_end": None, "affected_days": None,
        "fee_impact": "pending_approval",
    }
    with untouched(host):
        assert ok(case.create(), 201)["status"] == "pending_approval"
        assert case.read()["period_conflict"] == expected
        assert ok(case.review())["status"] == "awaiting_customer"
        assert case.read()["period_conflict"] == expected
        assert "period_conflict" not in ok(case.preview())
        assert ok(case.receipt("accepted"))["status"] == "accepted" and case.accepted()
        assert case.read()["period_conflict"] == expected


def test_missing_contract_id_in_m02_yields_none_from_trusted_reader(host):
    assert preceding_service_end(host, str(uuid4())) is None
    assert preceding_service_end(host, host.member["contract_id"]).date() == current_service(host)["service_end"]


@pytest.mark.parametrize(("days", "missing_end", "expected_status"), [
    (-10, False, "overlap"), (10, False, "break"), (0, False, None), (0, True, "unknown"),
])
def test_legacy_stored_row_without_period_conflict_restores_and_evaluates_on_read(
    host, case, days, missing_end, expected_status,
):
    end = current_service(host)["service_end"]
    start = end + timedelta(days=days)
    quote_member_service(case, relationship="replace", service_start=start, service_end=_months_after(start, 12))
    created = ok(case.create(), 201)
    _rewrite_state(host.path, case.id, 1, lambda state: state.pop("period_conflict", None))

    if missing_end:
        case.originals.binding = replace(case.originals.binding, preceding_service_end=None)
    body = case.read()
    assert body["digest"] == created["digest"]
    if expected_status is None:
        assert "period_conflict" not in body
    else:
        assert body["period_conflict"]["status"] == expected_status
        assert body["period_conflict"]["fee_impact"] == "pending_approval"


# Timezone and calendar boundaries


@pytest.mark.parametrize(("instant", "expected_date"), [
    (datetime(2027, 12, 25, 23, 59, 59, 999999, tzinfo=UTC), date(2027, 12, 25)),
    (datetime(2027, 12, 26, 0, 0, 0, tzinfo=UTC), date(2027, 12, 26)),
    (datetime(2027, 12, 26, 7, 59, 59, 999999, tzinfo=timezone(timedelta(hours=8))), date(2027, 12, 25)),
    (datetime(2027, 12, 26, 8, 0, 0, tzinfo=timezone(timedelta(hours=8))), date(2027, 12, 26)),
    (datetime(2027, 12, 26, 0, 30, 0, tzinfo=timezone(timedelta(hours=8))), date(2027, 12, 25)),
    (datetime(2027, 12, 25, 16, 30, 0, tzinfo=UTC), date(2027, 12, 25)),
    (datetime(2027, 12, 25, 18, 59, 59, tzinfo=timezone(timedelta(hours=-5))), date(2027, 12, 25)),
    (datetime(2027, 12, 25, 19, 0, 0, tzinfo=timezone(timedelta(hours=-5))), date(2027, 12, 26)),
    (datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"), fold=0), date(2026, 11, 1)),
    (datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"), fold=1), date(2026, 11, 1)),
    (datetime(2026, 4, 5, 2, 45, tzinfo=ZoneInfo("Pacific/Chatham"), fold=0), date(2026, 4, 4)),
    (datetime(2026, 4, 5, 2, 45, tzinfo=ZoneInfo("Pacific/Chatham"), fold=1), date(2026, 4, 4)),
])
def test_timezone_and_dst_boundaries_normalize_to_utc_date(instant, expected_date):
    scope = QuoteScope("tenant", "opp", "customer", "contract", uuid4(), preceding_service_end=instant)
    assert scope.preceding_service_end == expected_date
    terms = replace(QUOTE_TERMS, relationship="replace", service_start=expected_date,
                    service_end=expected_date + timedelta(days=30))
    assert assess_period_conflict(terms, instant).status == "aligned"


def test_taipei_offset_boundary_through_http(host, case):
    end = current_service(host)["service_end"]
    taipei = timezone(timedelta(hours=8))
    just_before_utc_midnight = datetime(end.year, end.month, end.day, 7, 59, 59, 999999, tzinfo=taipei)
    exact_utc_midnight = datetime(end.year, end.month, end.day, 8, 0, 0, tzinfo=taipei)
    quote_member_service(case, relationship="replace", service_start=end, service_end=_months_after(end, 12))

    case.originals.binding = replace(case.originals.binding, preceding_service_end=just_before_utc_midnight)
    ok(case.create(), 201)
    assert case.read()["period_conflict"] == {
        "status": "break", "relationship": "replace",
        "preceding_service_end": (end - timedelta(days=1)).isoformat(), "service_start": end.isoformat(),
        "affected_start": (end - timedelta(days=1)).isoformat(), "affected_end": end.isoformat(),
        "affected_days": 1, "fee_impact": "pending_approval",
    }

    case.originals.binding = replace(case.originals.binding, preceding_service_end=exact_utc_midnight)
    ok(case.review())
    assert "period_conflict" not in case.read()
    assert case.read(version=1)["period_conflict"]["status"] == "break"


@pytest.mark.parametrize(("start", "status", "days"), [
    (date(2028, 2, 28), "overlap", 1),
    (date(2028, 2, 29), "aligned", 0),
    (date(2028, 3, 1), "break", 1),
])
def test_leap_day_boundary(start, status, days):
    end = date(2028, 2, 29)
    terms = replace(QUOTE_TERMS, relationship="next_term", service_start=start, service_end=date(2029, 2, 28))
    result = assess_period_conflict(terms, end)
    assert result.status == status and result.affected_days == days


@pytest.mark.parametrize("bad_end", [
    datetime(2027, 12, 26, 0, 0), "2027-12-26", 20271226, True, False,
])
def test_invalid_preceding_service_end_is_rejected(bad_end):
    with pytest.raises(ValueError):
        QuoteScope("tenant", "opp", "customer", "contract", uuid4(), preceding_service_end=bad_end)
    with pytest.raises(ValueError):
        assess_period_conflict(replace(QUOTE_TERMS, relationship="replace"), bad_end)


# Caller cannot spoof contract end or conflict status


@pytest.mark.parametrize("field", ["preceding_service_end", "period_conflict", "contract_end", "fee_impact"])
def test_caller_supplied_period_fields_are_rejected_with_zero_writes(case, field):
    with case.refuses(422, "INVALID_QUOTE_REFERENCES") as answer:
        answer(case.write(SALES, "", {"opportunity_id": case.opportunity, "terms_ref": "terms-1", field: "2027-01-01"}))
    ok(case.create(), 201)
    with case.refuses(422, "INVALID_QUOTE_REFERENCES") as answer:
        answer(case.write(SALES, "/revisions", {"terms_ref": "terms-2", field: "2027-01-01"}))
    with case.refuses(422, "INVALID_QUOTE_REFERENCES") as answer:
        answer(case.write(CHECKER, "/decisions", {"evidence_id": "review", field: "none"}))


# Revision, live re-check on approve, and historical immutability


def test_revision_to_aligned_preserves_prior_overlap_history(host, case):
    end = current_service(host)["service_end"]
    overlap_start = end - timedelta(days=10)
    quote_member_service(case, relationship="replace", service_start=overlap_start,
                         service_end=_months_after(overlap_start, 12))
    case.originals.terms["terms-2"] = replace(
        case.originals.terms["terms-1"], service_start=end, service_end=_months_after(end, 12),
    )

    ok(case.create(), 201)
    v1 = case.read()
    assert v1["period_conflict"]["status"] == "overlap" and v1["period_conflict"]["affected_days"] == 10

    ok(case.review("return", "請修正起日以銜接原契約"))
    v2 = case.read()
    assert v2["period_conflict"] == v1["period_conflict"]

    ok(case.revise("terms-2"))
    v3 = case.read()
    assert "period_conflict" not in v3
    assert not tells(v3, "overlap", "break", "conflict", "impact")
    assert case.read(version=1) == v1
    assert case.read(version=2) == v2


def test_approval_rechecks_live_preceding_end_without_mutating_draft_history(host, case):
    end = current_service(host)["service_end"]
    quote_member_service(case, relationship="next_term", service_start=end, service_end=_months_after(end, 12))
    ok(case.create(), 201)
    draft = case.read()
    assert "period_conflict" not in draft

    # Original contract ends 5 days earlier than expected when supervisor approves -> 5-day break
    case.originals.binding = replace(case.originals.binding, preceding_service_end=end - timedelta(days=5))
    ok(case.review())
    approved = case.read()
    assert approved["period_conflict"] == {
        "status": "break", "relationship": "next_term",
        "preceding_service_end": (end - timedelta(days=5)).isoformat(), "service_start": end.isoformat(),
        "affected_start": (end - timedelta(days=5)).isoformat(), "affected_end": end.isoformat(),
        "affected_days": 5, "fee_impact": "pending_approval",
    }
    assert case.read(version=1) == draft


# Authorization, stale version, idempotent replay


def test_authz_stale_version_and_idempotency_on_conflicting_quote(host, case):
    end = current_service(host)["service_end"]
    start = end - timedelta(days=10)
    quote_member_service(case, relationship="replace", service_start=start, service_end=_months_after(start, 12))

    key = str(uuid4())
    for persona in (OPS, "member-a", OTHER_SALES):
        with case.refuses(403, "QUOTE_ACCESS_DENIED") as answer:
            answer(case.create(persona=persona, key=key))
    with case.refuses(404, "QUOTE_NOT_FOUND") as answer:
        answer(case.create(prefix="qa-other-tenant ", key=key))

    first = ok(case.create(key=key), 201)
    stored = case.stored()
    replay = case.create(key=key, version=0)
    assert replay.status_code == 201 and replay.headers["idempotency-replayed"] == "true"
    assert replay.json() == first and case.stored() == stored

    with case.refuses(409, "IDEMPOTENCY_PAYLOAD_CONFLICT") as answer:
        answer(case.create(terms="terms-2", key=key, version=0))
    with case.refuses(412, "STALE_AGGREGATE_VERSION") as answer:
        answer(case.review(version=99))
    for persona in (OPS, "member-a", OTHER_SALES):
        with case.refuses(403, "QUOTE_ACCESS_DENIED") as answer:
            answer(case.send(persona, "GET", f"/pricing/quotes/{case.id}"))
    with case.refuses(404, "QUOTE_NOT_FOUND") as answer:
        answer(case.send(SALES, "GET", f"/pricing/quotes/{case.id}", prefix="qa-other-tenant "))
    assert case.read()["period_conflict"]["status"] == "overlap"
    assert case.stored() == stored


# Invariants on PeriodConflict


def test_period_conflict_invariants_reject_inconsistent_records():
    start, end = date(2027, 12, 20), date(2027, 12, 30)
    with pytest.raises(ValueError):
        PeriodConflict.from_record({"status": "aligned"})
    with pytest.raises(ValueError):
        PeriodConflict(status="aligned", relationship="replace", preceding_service_end=end,
                       service_start=end, affected_days=1)
    with pytest.raises(ValueError):
        PeriodConflict(status="unknown", relationship="replace", preceding_service_end=end,
                       service_start=end, fee_impact="pending_approval")
    with pytest.raises(ValueError):
        PeriodConflict(status="break", relationship="next_term", preceding_service_end=start,
                       service_start=end, affected_start=start, affected_end=end, affected_days=10,
                       fee_impact=None)
    with pytest.raises(ValueError):
        PeriodConflict(status="overlap", relationship="parallel", preceding_service_end=end,
                       service_start=start, affected_start=start, affected_end=end, affected_days=10,
                       fee_impact="pending_approval")


# SQLite and StandIn PostgreSQL adapter parity


@pytest.fixture
def pg_standin(monkeypatch):
    database = StandInDatabase()
    monkeypatch.setattr(psycopg, "connect", database.connect)
    return database


@pytest.fixture
def repo_original():
    sources = Originals()
    sources.binding = QuoteScope(
        str(TENANT), str(uuid4()), str(uuid4()), str(uuid4()), MAKER.actor_id,
        preceding_service_end=date(2027, 1, 11),
    )
    sources.policy = VerifiedPolicy(
        tenant_id=str(TENANT), service_code=QUOTE_TERMS.service_code, offer_version=QUOTE_TERMS.offer_version,
        version=1, evidence_id="synthetic-policy", effective_from=LIVE - HOUR, valid_until=END + HOUR,
    )
    sources.service_plan = plan_for(TENANT)
    return sources


@pytest.mark.parametrize(("preceding_end", "expected_status", "expected_days"), [
    (date(2027, 1, 11), "overlap", 10),
    (date(2026, 12, 22), "break", 10),
    (date(2027, 1, 1), "aligned", 0),
    (None, "unknown", None),
])
@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
def test_both_repositories_persist_and_restore_period_conflict_identically(
    backend, tmp_path, repo_original, pg_standin, preceding_end, expected_status, expected_days,
):
    repo_original.binding = replace(repo_original.binding, preceding_service_end=preceding_end)
    terms = replace(QUOTE_TERMS, relationship="replace", service_start=date(2027, 1, 1),
                    service_end=date(2028, 1, 1))
    repo_original.terms["terms-1"] = terms
    plan = plan_for(
        TENANT,
        replace(repo_original.service_plan.releases[0].snapshot.terms, relationship="replace"),
    )
    repo_original.service_plan = plan
    repository = (
        SQLiteQuoteRepository(tmp_path / "quotes.sqlite3") if backend == "sqlite"
        else PostgresQuoteRepository("dbname=synthetic", audit_chain=SyntheticChain())
    )
    service = QuoteCommands(repository, repo_original, clock=lambda: repo_original.now)
    cmd = replace(CREATE, payload={"opportunity_id": repo_original.binding.opportunity_id, "terms_ref": "terms-1"})
    service.execute(cmd, MAKER)
    loaded = service.get(MAKER, QUOTE)
    assert loaded.period_conflict.status == expected_status
    assert loaded.period_conflict.affected_days == expected_days

    # Legacy snapshot without period_conflict key still restores with identical digest
    raw = asdict(loaded)
    del raw["period_conflict"]
    restored = _restore(_json(raw))
    assert restored.period_conflict is None and restored.snapshot.digest == loaded.snapshot.digest

    # Approve and confirm conflict survives review and receipt
    repo_original.reviews["review"] = VerifiedReview(
        quote_digest=loaded.snapshot.digest, evidence_id="review", actor_id=str(REVIEWER.actor_id),
        authority_ref="synthetic-band", action="approve", decided_at=repo_original.now,
    )
    repo_original.receipts["accept"] = VerifiedReceipt(
        tenant_id=str(TENANT), customer_id=repo_original.binding.customer_id,
        quote_digest=loaded.snapshot.digest, approval_id="review",
        evidence_id="accept", outcome="accepted", occurred_at=repo_original.now,
    )
    service.execute(REVIEW, REVIEWER)
    service.execute(ACCEPT, ADAPTER)
    assert service.get(MAKER, QUOTE).period_conflict == loaded.period_conflict
