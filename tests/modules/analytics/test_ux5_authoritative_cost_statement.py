"""UC-21-H / S21.4: the cost statement is read through an explicit, injected port.

Before this card, `ModuleFacts._statement` only ever read
`world.modules["M14"].services["analytics_cost_statement"]` -- an implicit,
magic-string lookup into SyntheticWorld's internals. There was no seam for a
caller to inject a different read-only source without reaching into that
dict. These tests exercise the explicit `CostStatementPort` contract added in
`cost_statement_port.py`: an injected source is used instead of (and takes
priority over) the SyntheticWorld registry, a failing or mismatched source
never falls back to it, and the tenant/period/as_of/version gate applies
uniformly regardless of which source supplied the candidate.

The tests below also permanently reproduce the five findings from the first
review round of this card's candidate (5c1f7149):

1. `cost_statement_source or SyntheticWorldCostStatementPort(world)` silently
   defaulted to the synthetic adapter both when no source was injected and
   when an explicitly injected but falsy port was given -- replacing the
   caller's object outright and never calling its `read`. There is now no
   implicit default at all; a missing source keeps cost unknown, and a
   falsy-but-real injected port is preserved and read.
2. `matches` only checked `bool(statement.version)`, so a whitespace-only
   version passed the gate, and an incomparable `recorded_at` (e.g. naive vs
   aware) raised `TypeError` past the gate instead of being rejected.
3. Nothing constrained repeated reads of the same (tenant, period) snapshot
   to one version: `metric()` and `economy()` each called the port
   independently, so an alternating port could serve two different
   versions within what should be one consistent snapshot.
4. A matching statement with no M14 world binding returned `None` from
   `_read`, which `service.py`'s `AnalyticsService._read` then crashed on
   (`AttributeError` from `None.samples`) instead of staying an absent
   `Dataset`.
5. `economy()` labelled any injected statement `synthetic_cost_statement`
   unconditionally, so an authoritative (non-test) source with no confirmed
   allocation policy still counted a full net contribution.

Round 3 (reopened on candidate 5954f4f6) adds permanent coverage for three
further findings:

6. The per-(tenant, period) cache was a single slot: resolving a second,
   different snapshot evicted the first, so returning to it re-read the
   port and could serve a different version than already resolved; nothing
   serialized concurrent callers resolving the *same* unread snapshot
   either, so two racing reads could each call the port and disagree.
7. `policy_approved` only gated `economy()`/`_ledger`. `metric()`'s
   "service_cost_per_customer" branch -- reached by both `view()`'s summary
   and `records()`'s drill-down -- allocated and exposed per-customer cost
   from an authoritative source with no confirmed policy as if it were
   approved, and `improvement_handoff.preview()` could treat that
   allocation as a valid baseline.
8. `matches` did not bound `version` length, so a candidate whose version
   exceeded `AnalyticsSource.version`'s schema `maxLength` (160, the
   strictest field this value is ever rendered into) could pass the gate
   and later fail response validation at the drill-down entry point.

Round 4 (reopened again on candidate f8ffb75b) adds permanent coverage for
two further findings:

9. Round 3's fix bounded `_statement_cache` with an LRU so the shared,
   process-lifetime `ModuleFacts` instance (`http.py:163`) could not
   accumulate unbounded `CostStatement` payloads -- but eviction itself
   became a new hole: once a resolved snapshot's entry aged out, re-reading
   it called the port again with no record of the version already served,
   so a port whose answer had since changed could silently serve a
   different version for what callers still treat as the same snapshot.
   Raising the limit only moves the boundary; it does not remove it.
10. `matches` bounded the top-level `statement.version` but not any cost
    line's `CostInput.evidence.version`, which `_unit_cost` renders straight
    into `records()`'s and `economy()`'s responses the same way the
    top-level version reaches `view()`'s summary -- an overlong evidence
    version could pass the gate and only fail response validation
    downstream.

Round 5 (reopened again on candidate 75021808) adds permanent coverage for
one further finding:

11. Round 4's fix (finding 9) added `_statement_fingerprints` to survive
    `_statement_cache` eviction, but as a plain, never-evicted `dict` keyed
    by (tenant, period). Since `Period.as_of` defaults to "now" when a
    caller omits it, production traffic resolves a practically unique
    `Period` per request, so every successfully resolved snapshot left a
    permanent entry for the life of the shared, process-lifetime
    `ModuleFacts` instance (`http.py:163`) -- the exact unbounded growth
    `_SNAPSHOT_CACHE_LIMIT` exists to prevent, just moved to a second dict
    that bound never covered. `_statement_fingerprints` is now its own
    bounded LRU (`_FINGERPRINT_LIMIT`), evicted the same way
    `_statement_cache` is, but at a far larger limit so the finding-9
    protection still holds for any snapshot plausibly still in flight.

Round 6 (reopened again on candidate 8addc75f) adds permanent coverage for
one further finding:

12. Round 5's fix (finding 11) only moved finding 9's version-drift hole to
    a new, larger boundary: once a snapshot's fingerprint aged out of
    `_statement_fingerprints`'s own bounded LRU, `.get(snapshot)` returned
    `None` -- indistinguishable from "never resolved" -- so a re-read was
    treated as the snapshot's first resolution and whatever the port now
    answered was accepted without comparison, exactly the drift finding 9
    closed, just reachable again past `_FINGERPRINT_LIMIT` other cold
    resolutions instead of `_SNAPSHOT_CACHE_LIMIT`. Raising the limit again
    would only move the boundary once more, not remove it -- closing it
    exactly needs every evicted key remembered forever, which is the exact
    unbounded growth this class exists to avoid. `_evicted_fingerprints`
    (a fixed-size Bloom filter, `module_facts.py`) is the bounded-memory
    answer: a snapshot it flags as possibly-evicted is rejected the same
    way a version mismatch is, never silently treated as fresh.

Round 7 (reopened again on candidate dbded669) adds permanent coverage for
one further finding:

13. Round 6's fix (finding 12) marked `_evicted_fingerprints` unconditionally
    on every `_statement_fingerprints` eviction, and never cleared it. Its
    bits only ever get set, so a shared, process-lifetime `ModuleFacts`
    instance (`http.py:163`) that keeps resolving practically-unique
    `Period`s (finding 11) accumulates marks, and therefore false
    positives, without bound over its *entire* lifetime -- not just within
    one bounded window. Reproduced directly against the round 6 candidate
    with the real `_snapshot_filter_bits` (no mock, no reimplemented
    hashing): false-positive rate against a snapshot this instance never
    resolved crossed 50% at ~481k cumulative evictions and ~92% at 1M --
    not the "a handful of genuinely-fresh snapshots, rarely" the round 6
    comments and commit message claimed, but eventually nearly every
    snapshot this instance is asked about, resolved before or not.
    `_mark_fingerprint_evicted` now wholesale-clears the filter before
    marking another eviction into it would push its false-positive rate
    past a fixed ceiling (`_EVICTED_FILTER_RESET_AFTER`, solved from the
    standard Bloom filter false-positive formula), keeping that rate
    bounded for the instance's entire lifetime at the cost of also
    forgetting marks for snapshots evicted long before the clear --
    narrowly reopening, only for those, the version-drift hole finding 12
    closed.
"""
from __future__ import annotations

import threading
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.analytics.cost_statement_port import MAX_VERSION_LENGTH, SyntheticWorldCostStatementPort, matches
from modules.analytics.domain import CostInput, CostStatement, Evidence, Period
from modules.analytics.improvement_handoff import ImprovementHandoff
from modules.analytics.module_facts import (
    ModuleFacts, _EVICTED_FILTER_FALSE_POSITIVE_CEILING, _EVICTED_FILTER_RESET_AFTER,
)
from modules.analytics.service import AnalyticsService
from qa.test_ux_v4_analytics import QUERY, index


METRIC = "service_cost_per_customer"
FINANCE = PERSONAS_BY_KEY["finance-operator"].principal()
TENANT = str(FINANCE.tenant_id)
CUTOFF = datetime.fromisoformat("2026-12-12T10:20:00.123456Z")
PERIOD = Period.parse(QUERY["period_start"], QUERY["period_end"], None, CUTOFF)
ARGS = QUERY["period_start"], QUERY["period_end"], "module_data", PERIOD.view()["as_of"]
CATEGORY_GAP = "期間成本來源不完整或相互衝突。"
M13_GAP = "尚缺完整成本清冊及可核對的同期有效服務戶。"
M14_LEDGER_GAP = "尚缺同期間成本及有效服務戶清冊。"
POLICY_GAP = "正式成本來源尚未取得核定分攤政策，成本與淨貢獻均維持未知。"


def bare_statement(**changes):
    """The minimal statement that clears the tenant/period/cutoff/version gate.

    Its empty category set still fails `_unit_cost`'s completeness check, so
    a successful read is distinguishable from no statement at all by gap text
    alone (CATEGORY_GAP vs M13_GAP), without seeding invoices or service members.
    """
    base = CostStatement(TENANT, PERIOD.start, PERIOD.end, CUTOFF, "explicit-port-v1", frozenset(), ())
    return replace(base, **changes)


def cost_input(version):
    """A minimal `CostInput` whose only interesting field is its evidence version."""
    evidence = Evidence("M14", "cost_input", "line-1", CUTOFF, version)
    return CostInput("line-1", CUTOFF, "ai_model", Decimal("1"), "TWD", (("guided_member", 1),), evidence)


class FakePort:
    """A read-only source that never touches SyntheticWorld -- only this object."""

    def __init__(self, result=None, *, raises=None):
        self.result = result
        self.raises = raises
        self.calls = 0

    def read(self, tenant, period):
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        return self.result


class FalsyPort(FakePort):
    """Explicitly injected but falsy in a boolean context (`__len__` == 0).

    The old `cost_statement_source or SyntheticWorldCostStatementPort(world)`
    default would silently replace this object -- never calling its `read`
    -- purely because `bool(port)` is `False`. An explicitly injected port
    must be preserved and read regardless of its own truthiness.
    """

    def __len__(self):
        return 0


class AlternatingPort:
    """Returns the next candidate on each call -- proves memoization per snapshot."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = 0

    def read(self, tenant, period):
        self.calls += 1
        return self.results[min(self.calls, len(self.results)) - 1]


def bootstrap():
    runtime = PlatformRuntime.bootstrap()
    return runtime, existing_world(runtime)


def metric_for(facts):
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    return index(service.view(FINANCE, *ARGS))[METRIC]


def assert_unknown(facts):
    metric = metric_for(facts)
    assert metric["source_version"] == "m13-fulfillment-v1"
    assert metric["gaps"] == [M13_GAP]
    assert metric["state"] == "unavailable"
    assert metric["value"] is metric["numerator"] is metric["denominator"] is None


# -- Finding 1: no implicit synthetic default; an explicit falsy port is kept --

def test_no_injected_source_keeps_cost_unknown_without_reading_anything():
    runtime, world = bootstrap()
    world.modules["M14"].services["analytics_cost_statement"] = bare_statement()
    facts = ModuleFacts(lambda: world, runtime.store)
    assert facts.cost_statement_source is None
    assert_unknown(facts)


def test_an_explicitly_injected_but_falsy_port_is_preserved_and_read_once():
    runtime, world = bootstrap()
    world.modules["M14"].services["analytics_cost_statement"] = bare_statement()
    port = FalsyPort(None)
    assert not port, "the port must be falsy for this case to be meaningful"
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    assert facts.cost_statement_source is port
    assert_unknown(facts)
    assert port.calls == 1


def test_explicit_port_is_read_even_when_the_world_registry_disagrees():
    runtime, world = bootstrap()
    world.modules["M14"].services["analytics_cost_statement"] = bare_statement(version="world-registry-v1")
    port = FakePort(bare_statement(version="explicit-port-v1"))
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    metric = metric_for(facts)
    assert metric["source_version"] == "explicit-port-v1"
    # `port` is not `SyntheticWorldCostStatementPort`, so it is an
    # authoritative source without a confirmed policy: allocation is
    # withheld (POLICY_GAP), not the unrelated category-completeness gap.
    assert metric["gaps"] == [POLICY_GAP]
    assert port.calls >= 1


def test_source_failure_keeps_cost_unknown_and_never_falls_back_to_world_registry():
    runtime, world = bootstrap()
    world.modules["M14"].services["analytics_cost_statement"] = bare_statement()
    port = FakePort(raises=ConnectionError("authoritative M14 provider unreachable"))
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    assert_unknown(facts)
    assert port.calls >= 1


@pytest.mark.parametrize("candidate", [
    lambda: bare_statement(tenant=str(uuid4())),
    lambda: bare_statement(start=PERIOD.start + timedelta(days=1)),
    lambda: bare_statement(end=PERIOD.end + timedelta(days=1)),
    lambda: bare_statement(recorded_at=CUTOFF + timedelta(microseconds=1)),
    lambda: bare_statement(version=""),
    lambda: bare_statement(version="   "),
    lambda: replace(bare_statement(), version=123),
    lambda: bare_statement(recorded_at=CUTOFF.replace(tzinfo=None)),
    lambda: bare_statement(version="v" * (MAX_VERSION_LENGTH + 1)),
    lambda: None,
], ids=["wrong-tenant", "wrong-start", "wrong-end", "later-than-as-of", "missing-version",
        "whitespace-version", "non-string-version", "incomparable-recorded-at", "overlong-version", "no-source"])
def test_mismatched_or_missing_candidate_keeps_cost_unknown(candidate):
    runtime, world = bootstrap()
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=FakePort(candidate()))
    assert_unknown(facts)


# -- Finding 2: `matches` centrally rejects blank/non-string version and incomparable time --

@pytest.mark.parametrize("candidate, ok", [
    (lambda: bare_statement(), True),
    (lambda: bare_statement(tenant=str(uuid4())), False),
    (lambda: bare_statement(start=PERIOD.start + timedelta(days=1)), False),
    (lambda: bare_statement(end=PERIOD.end + timedelta(days=1)), False),
    (lambda: bare_statement(recorded_at=CUTOFF + timedelta(microseconds=1)), False),
    (lambda: bare_statement(version=""), False),
    (lambda: bare_statement(version="   "), False),
    (lambda: replace(bare_statement(), version=123), False),
    (lambda: bare_statement(recorded_at=CUTOFF.replace(tzinfo=None)), False),
    (lambda: bare_statement(version="v" * MAX_VERSION_LENGTH), True),
    (lambda: bare_statement(version="v" * (MAX_VERSION_LENGTH + 1)), False),
    (lambda: None, False),
])
def test_matches_is_the_single_tenant_period_cutoff_version_gate(candidate, ok):
    assert matches(candidate(), TENANT, PERIOD) is ok


def test_overlong_version_never_reaches_view_records_or_economy_responses():
    """A version past `MAX_VERSION_LENGTH` must not reach any of the three
    read entry points -- not even as a `source_version` or `Evidence.version`
    that would later fail `AnalyticsSource.version`'s schema `maxLength`.
    """
    runtime, world = bootstrap()
    overlong = bare_statement(version="v" * (MAX_VERSION_LENGTH + 1))
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=FakePort(overlong))
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    overview = index(service.view(FINANCE, *ARGS))[METRIC]
    detail = service.records(FINANCE, METRIC, *ARGS, None, 0, 20)
    economics = facts.economy(TENANT, PERIOD)
    assert overview["source_version"] == detail["source_version"] == "m13-fulfillment-v1"
    assert overview["gaps"] == detail["gaps"] == [M13_GAP]
    assert economics.gaps == (M14_LEDGER_GAP,)


# -- Round 4, finding 2: `matches` also bounds the *length* of every cost
# line's evidence version --
#
# `_unit_cost` renders each `CostInput.evidence` straight into `records()`'s
# and `economy()`'s responses the same way the top-level `version` reaches
# `view()`'s summary. `matches` bounded the former's length but not the
# latter's, so a cost line with an overlong evidence version could clear the
# gate and only fail `AnalyticsSource.version`'s schema `maxLength`
# downstream. Rejecting a *blank or non-string* evidence version at this
# same gate was tried first and reverted: `service.py::period_costs`'s
# `_valid_revision` already rejects that, per cost line, with its own
# specific gap ("成本紀錄缺少截止前有效來源證據，無法分攤。"); rejecting the
# whole statement at `matches` instead replaced that specific diagnosis with
# a blanket "no statement at all" result and broke
# `test_ux5_cost_source_evidence.py::test_http_evidence_recovery_permissions_and_tenant_isolation`,
# which depends on exactly that specific gap surfacing. Length is the one
# thing `_valid_revision` does not bound, so only length is added here.

@pytest.mark.parametrize("version, ok", [
    ("v" * MAX_VERSION_LENGTH, True),
    ("v" * (MAX_VERSION_LENGTH + 1), False),
])
def test_matches_bounds_the_length_of_a_cost_evidence_version(version, ok):
    statement = replace(bare_statement(), costs=(cost_input(version),))
    assert matches(statement, TENANT, PERIOD) is ok


@pytest.mark.parametrize("version", ["", "   ", None, 123])
def test_matches_leaves_a_blank_or_non_string_cost_evidence_version_to_period_costs(version):
    """A blank/whitespace/non-string per-cost evidence version still clears
    this gate -- `period_costs` rejects it later with its own specific gap,
    not a blanket "no statement" result (see the module note above).
    """
    statement = replace(bare_statement(), costs=(cost_input(version),))
    assert matches(statement, TENANT, PERIOD) is True


def test_overlong_cost_evidence_version_never_reaches_records_or_economy_responses():
    """An overlong `CostInput.evidence.version` must not reach any read entry
    point, even though the statement's own top-level version is valid.
    """
    runtime, world = bootstrap()
    overlong = replace(bare_statement(), costs=(cost_input("v" * (MAX_VERSION_LENGTH + 1)),))
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=FakePort(overlong))
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    overview = index(service.view(FINANCE, *ARGS))[METRIC]
    detail = service.records(FINANCE, METRIC, *ARGS, None, 0, 20)
    economics = facts.economy(TENANT, PERIOD)
    assert overview["source_version"] == detail["source_version"] == "m13-fulfillment-v1"
    assert overview["gaps"] == detail["gaps"] == [M13_GAP]
    assert economics.gaps == (M14_LEDGER_GAP,)


def test_naive_recorded_at_keeps_cost_unknown_across_view_records_and_economy_without_raising():
    """A port returning a candidate with no tzinfo must not crash any read entry point."""
    runtime, world = bootstrap()
    naive = bare_statement(recorded_at=CUTOFF.replace(tzinfo=None))
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=FakePort(naive))
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    assert_unknown(facts)
    detail = service.records(FINANCE, METRIC, *ARGS, None, 0, 20)
    assert detail["gaps"] == [M13_GAP] and detail["records"] == []
    economics = facts.economy(TENANT, PERIOD)
    assert economics.gaps == (M14_LEDGER_GAP,)


# -- Finding 3: one snapshot reads the port once and never mixes a later version --

def test_one_snapshot_reads_the_port_once_and_never_mixes_a_later_version():
    v1 = bare_statement(version="port-v1")
    v2 = bare_statement(version="port-v2")
    runtime, world = bootstrap()
    port = AlternatingPort(v1, v2, v1)
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    overview = index(service.view(FINANCE, *ARGS))[METRIC]
    detail = service.records(FINANCE, METRIC, *ARGS, None, 0, 20)
    economics = facts.economy(TENANT, PERIOD)
    again = index(service.view(FINANCE, *ARGS))[METRIC]
    assert overview["source_version"] == detail["source_version"] == again["source_version"] == "port-v1"
    # `port` is not policy-approved, so all three readers withhold allocation.
    assert overview["gaps"] == detail["gaps"] == [POLICY_GAP]
    assert economics.close_state == "awaiting_policy_approval"
    # Four independent reads of the same snapshot; the port was called once.
    assert port.calls == 1


def test_a_new_snapshot_recovers_with_a_fresh_read():
    other_period = Period.parse("2027-02-01", "2027-03-01", None, CUTOFF)
    v1 = bare_statement(version="port-v1")
    v2 = CostStatement(TENANT, other_period.start, other_period.end, CUTOFF, "port-v2", frozenset(), ())
    runtime, world = bootstrap()
    port = AlternatingPort(v1, v2)
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    first = facts._statement(TENANT, PERIOD)
    again = facts._statement(TENANT, PERIOD)
    second = facts._statement(TENANT, other_period)
    assert first is again and first.version == "port-v1"
    assert second is not None and second.version == "port-v2"
    assert port.calls == 2


def test_summary_and_drilldown_share_the_injected_sources_version_at_one_snapshot():
    runtime, world = bootstrap()
    port = FakePort(bare_statement(version="explicit-port-v1"))
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    overview = index(service.view(FINANCE, *ARGS))[METRIC]
    detail = service.records(FINANCE, METRIC, *ARGS, None, 0, 20)
    assert overview["source_version"] == detail["source_version"] == "explicit-port-v1"
    assert overview["gaps"] == detail["gaps"] == [POLICY_GAP]
    # Re-reading the same snapshot is idempotent: no duplicated cost, no new candidate.
    again = index(service.view(FINANCE, *ARGS))[METRIC]
    assert again == overview
    assert port.calls == 1


def test_interleaved_snapshots_keep_their_own_cached_version():
    """Reading a second (tenant, period) snapshot must not evict the first.

    A single-slot cache (fixed by the prior round) kept only the most
    recently resolved snapshot; returning to an earlier snapshot after
    visiting a different one re-read the port and could pick up whatever
    candidate the port now serves instead of the one already resolved for
    that snapshot.
    """
    other_period = Period.parse("2027-02-01", "2027-03-01", None, CUTOFF)
    a = bare_statement(version="a-v1")
    b = CostStatement(TENANT, other_period.start, other_period.end, CUTOFF, "b-v1", frozenset(), ())
    runtime, world = bootstrap()
    port = AlternatingPort(a, b)
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    first_a = facts._statement(TENANT, PERIOD)
    first_b = facts._statement(TENANT, other_period)
    second_a = facts._statement(TENANT, PERIOD)
    second_b = facts._statement(TENANT, other_period)
    assert first_a is second_a and first_a.version == "a-v1"
    assert first_b is second_b and first_b.version == "b-v1"
    assert port.calls == 2


def test_concurrent_reads_of_one_snapshot_do_not_race_to_different_versions():
    """Two threads resolving the same unread snapshot must not each read the
    port and land on different candidates -- the second must block on the
    first and reuse its cached result.
    """
    v1 = bare_statement(version="race-v1")
    v2 = bare_statement(version="race-v2")
    started = threading.Event()
    release = threading.Event()

    class BlockingThenAlternatingPort:
        def __init__(self):
            self.calls = 0

        def read(self, tenant, period):
            self.calls += 1
            if self.calls == 1:
                started.set()
                assert release.wait(timeout=5), "the concurrent reader never reached the lock"
                return v1
            return v2

    runtime, world = bootstrap()
    port = BlockingThenAlternatingPort()
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    results = {}

    def first_read():
        results["first"] = facts._statement(TENANT, PERIOD)

    def second_read():
        assert started.wait(timeout=5), "the first reader never started"
        results["second"] = facts._statement(TENANT, PERIOD)

    first_thread = threading.Thread(target=first_read)
    second_thread = threading.Thread(target=second_read)
    first_thread.start()
    second_thread.start()
    release.set()
    first_thread.join(timeout=5)
    second_thread.join(timeout=5)
    assert not first_thread.is_alive() and not second_thread.is_alive()
    assert results["first"] is results["second"]
    assert results["first"].version == "race-v1"
    assert port.calls == 1


def test_old_snapshots_are_evicted_so_the_cache_does_not_grow_without_bound():
    """`http.py` shares one `ModuleFacts` across every request. Without a
    bound, every distinct (tenant, period) a long-lived process ever sees
    (as_of defaults to "now", so most queries are distinct) would stay
    cached forever.
    """
    runtime, world = bootstrap()
    port = FakePort(None)
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    limit = facts._SNAPSHOT_CACHE_LIMIT
    first_period = Period.parse("2030-01-01", "2030-01-02", None, CUTOFF)
    facts._statement(TENANT, first_period)
    assert port.calls == 1
    for offset in range(1, limit + 5):
        start = date(2030, 1, 1) + timedelta(days=offset)
        period = Period.parse(start.isoformat(), (start + timedelta(days=1)).isoformat(), None, CUTOFF)
        facts._statement(TENANT, period)
    # `limit + 5` other distinct snapshots were resolved since -- enough to
    # evict the first one from a bounded cache, forcing a fresh read.
    facts._statement(TENANT, first_period)
    assert port.calls == limit + 5 + 1


# -- Round 4, finding 1: the LRU's eviction boundary must not mix versions --
#
# Round 3's bound (above) fixed unbounded growth but opened a new hole:
# evicting a resolved snapshot's heavy entry, then re-reading it, called the
# port again with nothing to check the new candidate against -- a port whose
# answer drifted could silently serve a different version for what callers
# still treat as the same snapshot. Raising `_SNAPSHOT_CACHE_LIMIT` does not
# fix this: a long enough interleaving reaches any fixed capacity's boundary.

def _evict(facts, limit, period_days=2030):
    """Resolve `limit + 4` other snapshots -- enough to evict any one entry
    from a cache bounded at `limit` (mirrors the margin used above)."""
    for offset in range(1, limit + 5):
        start = date(period_days, 1, 1) + timedelta(days=offset)
        other = Period.parse(start.isoformat(), (start + timedelta(days=1)).isoformat(), None, CUTOFF)
        facts._statement(TENANT, other)


def test_eviction_boundary_rejects_a_drifted_re_read_instead_of_silently_mixing_versions():
    v1 = bare_statement(version="v1")
    v2 = bare_statement(version="v2")
    runtime, world = bootstrap()
    port = AlternatingPort(v1, v2)
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    limit = facts._SNAPSHOT_CACHE_LIMIT
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    overview = index(service.view(FINANCE, *ARGS))[METRIC]
    assert overview["source_version"] == "v1"
    # The other snapshots' candidates never match PERIOD's bounds, so they
    # resolve to None and never record a fingerprint of their own -- only
    # PERIOD's heavy cache entry is what gets evicted here.
    _evict(facts, limit)
    # The evicted snapshot is re-read; the port now answers "v2" for it.
    # Silently serving "v2" here -- as the pre-fix cache did -- would mean
    # the same (tenant, period) snapshot disagreed with its own first
    # answer. The fingerprint recorded on the first read rejects it instead.
    again = service.records(FINANCE, METRIC, *ARGS, None, 0, 20)
    assert again["source_version"] == "m13-fulfillment-v1"
    assert again["gaps"] == [M13_GAP]
    assert facts._statement(TENANT, PERIOD) is None


def test_eviction_boundary_still_recovers_when_the_re_read_matches_the_original_fingerprint():
    """Eviction alone must not permanently poison a snapshot: a port whose
    answer is genuinely stable keeps working after its heavy entry ages out.
    """
    stable = bare_statement(version="stable-v1")
    runtime, world = bootstrap()
    port = FakePort(stable)
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    limit = facts._SNAPSHOT_CACHE_LIMIT
    first = facts._statement(TENANT, PERIOD)
    assert first is not None and first.version == "stable-v1"
    _evict(facts, limit)
    again = facts._statement(TENANT, PERIOD)
    assert again is not None and again.version == "stable-v1"
    assert port.calls == 1 + (limit + 4) + 1


# -- Round 5, finding 1: `_statement_fingerprints` must be bounded too --
#
# Round 4's fix (finding 9, above) kept `_statement_fingerprints` forever to
# survive `_statement_cache` eviction -- but "forever" is exactly the
# unbounded growth `_SNAPSHOT_CACHE_LIMIT` exists to prevent, just moved to
# a second dict it never bounded. `as_of` defaults to "now", so production
# traffic resolves a practically unique `Period` per request; every one of
# those that resolved successfully left a permanent entry on the shared,
# process-lifetime `ModuleFacts` instance (`http.py:163`).

class _MatchingPort:
    """Answers every period with a statement matching it exactly -- models a
    real source that can resolve whatever snapshot it is asked for, unlike
    `FakePort`/`AlternatingPort` above whose fixed candidate only ever
    matches the one global `PERIOD`."""

    def __init__(self):
        self.calls = 0

    def read(self, tenant, period):
        self.calls += 1
        return CostStatement(tenant, period.start, period.end, period.as_of, "stable-v1", frozenset(), ())


def test_fingerprints_are_bounded_so_a_long_lived_instance_cannot_accumulate_them_without_limit():
    """`http.py` shares one `ModuleFacts` across every request, and most
    requests omit `as_of` -- each resolving a distinct `Period`. Before this
    fix, every one of those left a permanent `_statement_fingerprints`
    entry; this proves it is bounded like `_statement_cache` is.
    """
    runtime, world = bootstrap()
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=_MatchingPort())
    limit = facts._FINGERPRINT_LIMIT
    assert limit > facts._SNAPSHOT_CACHE_LIMIT
    for offset in range(limit + 50):
        period = Period(PERIOD.start, PERIOD.end, PERIOD.as_of + timedelta(microseconds=offset))
        facts._statement(TENANT, period)
    assert len(facts._statement_fingerprints) <= limit
    assert len(facts._statement_cache) <= facts._SNAPSHOT_CACHE_LIMIT


# -- Round 6, finding 1: the fingerprint LRU's own eviction boundary must
# not reopen finding 9/11's version drift --
#
# Round 5's bound (above) stopped `_statement_fingerprints` from growing
# without limit, but reaching that bound is itself an eviction: `.get(
# snapshot)` then returns `None`, indistinguishable from "never resolved".
# The old code treated that as a first resolution and accepted whatever the
# port now answered -- the exact drift finding 9 closed, just reachable
# again past `_FINGERPRINT_LIMIT` other cold resolutions instead of
# `_SNAPSHOT_CACHE_LIMIT`.

def test_fingerprint_eviction_rejects_a_drifted_re_read_instead_of_treating_it_as_a_first_resolution():
    v1 = bare_statement(version="v1")
    v2 = bare_statement(version="v2")
    runtime, world = bootstrap()
    port = AlternatingPort(v1, v2)
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    first = facts._statement(TENANT, PERIOD)
    assert first is not None and first.version == "v1"
    limit = facts._FINGERPRINT_LIMIT
    # Enough *other* snapshots, each one resolving successfully (so each
    # records its own fingerprint), to push PERIOD's fingerprint out of the
    # bounded LRU -- mirrors the margin `_evict` uses for `_statement_cache`.
    facts.cost_statement_source = _MatchingPort()
    for offset in range(limit + 10):
        other = Period(PERIOD.start, PERIOD.end, PERIOD.as_of + timedelta(microseconds=offset + 1))
        facts._statement(TENANT, other)
    assert (TENANT, PERIOD) not in facts._statement_fingerprints
    # PERIOD's heavy cache entry is long gone too (`_SNAPSHOT_CACHE_LIMIT`
    # is far smaller than `_FINGERPRINT_LIMIT`), so this re-read calls the
    # port again. The port now answers "v2" for PERIOD. Before this fix,
    # with no fingerprint on record, that looked like PERIOD's first ever
    # resolution and "v2" was accepted outright -- the same snapshot would
    # have disagreed with its own first answer ("v1"). The fix must reject
    # it instead, the same way an in-window version mismatch is rejected.
    facts.cost_statement_source = port
    second = facts._statement(TENANT, PERIOD)
    assert second is None
    # And the snapshot stays unknown through the real read path too, not
    # just via the private cache method.
    assert_unknown(facts)


def test_fingerprint_eviction_permanently_withholds_even_a_stable_sources_re_read():
    """Unlike `_statement_cache`-only eviction (round 4, above) -- where the
    surviving fingerprint lets a genuinely stable source recover -- once the
    fingerprint itself is evicted there is nothing left to confirm a re-read
    against. The Bloom filter marking that snapshot never un-marks it, so
    this instance withholds it for good rather than gamble that a later
    re-read "happens" to agree with a version it can no longer remember.
    This is a deliberate choice: reject direction (a) from the round 6
    finding -- "一律視為未知" -- over any attempt to still distinguish a
    genuinely-recovering source from a drifted one once the fingerprint is
    gone, because that distinction needs exactly the unbounded memory this
    fix exists to avoid.
    """
    stable = bare_statement(version="stable-v1")
    runtime, world = bootstrap()
    port = FakePort(stable)
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    first = facts._statement(TENANT, PERIOD)
    assert first is not None and first.version == "stable-v1"
    limit = facts._FINGERPRINT_LIMIT
    facts.cost_statement_source = _MatchingPort()
    for offset in range(limit + 10):
        other = Period(PERIOD.start, PERIOD.end, PERIOD.as_of + timedelta(microseconds=offset + 1))
        facts._statement(TENANT, other)
    assert (TENANT, PERIOD) not in facts._statement_fingerprints
    facts.cost_statement_source = port
    again = facts._statement(TENANT, PERIOD)
    assert again is None
    # Repeating the read changes nothing -- the rejection is cached and the
    # Bloom filter mark is permanent, not a one-time "first attempt after
    # eviction" penalty.
    assert facts._statement(TENANT, PERIOD) is None


# -- Round 7, finding 1: the Bloom filter itself must not saturate over a
# long-lived instance's lifetime --
#
# Round 6's fix (finding 12, above) added `_evicted_fingerprints`, a Bloom
# filter whose bits are only ever set, never cleared. Nothing capped how
# many evictions it could absorb, so a shared, process-lifetime `ModuleFacts`
# instance (`http.py:163`) that keeps resolving practically-unique `Period`s
# (finding 11) marks it more over the instance's *entire* lifetime, not just
# within one bounded window. Reproduced directly against the round 6
# candidate with the real `_snapshot_filter_bits` (no mock, no reimplemented
# hashing): false-positive rate against a snapshot never resolved by this
# instance crossed 50% at ~481k cumulative marks and ~92% at 1M. Past that
# point the filter stops being the rare, one-off conservatism the round 6
# comments and commit message claimed and starts withholding cost from
# nearly every snapshot, resolved before or not. `_mark_fingerprint_evicted`
# now wholesale-clears the filter before marking another eviction into it
# would push that rate past a fixed ceiling.

def test_evicted_fingerprint_filter_stays_bounded_across_many_more_evictions_than_one_reset_cycle():
    """Directly drives the real `_mark_fingerprint_evicted` /
    `_fingerprint_possibly_evicted` methods -- not a reimplementation of
    their hashing -- through several times `_EVICTED_FILTER_RESET_AFTER`
    marks, the scale at which the round 6 candidate's unbounded filter
    reached a false-positive rate approaching certainty. Before this fix,
    the fresh keys below would mostly read back as "maybe evicted" too.
    """
    facts = ModuleFacts(lambda: None)
    total_marks = _EVICTED_FILTER_RESET_AFTER * 3 + 777
    for i in range(total_marks):
        facts._mark_fingerprint_evicted(("evicted-key", i))
    # The reset keeps the filter's live mark count within the bound its
    # false-positive ceiling was solved for, no matter how many more marks
    # this instance's lifetime pushes through it afterwards.
    assert facts._evicted_fingerprint_count <= _EVICTED_FILTER_RESET_AFTER
    fresh_hits = sum(
        1 for j in range(2000) if facts._fingerprint_possibly_evicted(("fresh-key", j))
    )
    # The round 6 candidate's false-positive rate here was >50% once
    # cumulative marks crossed ~481k -- far below `total_marks` above. A
    # bounded filter keeps this near its configured ceiling instead.
    assert fresh_hits / 2000 <= _EVICTED_FILTER_FALSE_POSITIVE_CEILING * 10


def test_evicted_fingerprint_filter_reset_forgets_old_marks_not_just_new_ones():
    """The reset that keeps the false-positive rate bounded (above) is a
    wholesale clear, not a sliding window -- it forgets a snapshot marked
    evicted long before the reset too. This is the narrower version-drift
    exposure the fix accepts in exchange (see README.md and finding 13):
    once enough further evictions accumulate, a fingerprint evicted long
    ago can look unmarked again, rather than the filter saturating and
    treating every snapshot (fresh or not) as unmarkable forever.
    """
    facts = ModuleFacts(lambda: None)
    old_key = ("old-evicted-key", 0)
    facts._mark_fingerprint_evicted(old_key)
    assert facts._fingerprint_possibly_evicted(old_key)
    for i in range(_EVICTED_FILTER_RESET_AFTER):
        facts._mark_fingerprint_evicted(("other-key", i))
    assert not facts._fingerprint_possibly_evicted(old_key)


# -- Finding 4: a matching statement with no M14 world binding stays absent, not None --

def test_matching_statement_with_no_m14_world_binding_stays_an_absent_dataset():
    port = FakePort(bare_statement())
    facts = ModuleFacts(lambda: None, None, cost_statement_source=port)
    data = facts.metric(TENANT, METRIC, PERIOD, FINANCE)
    assert data.version == "M14-unavailable"
    assert data.samples == ()
    assert data.gaps == ("M14 尚無本租戶的可讀來源。",)


# -- Finding 5: an authoritative source without a confirmed policy withholds contribution --

def test_economy_withholds_contribution_for_a_non_synthetic_source_without_confirmed_policy():
    runtime, world = bootstrap()
    port = FakePort(bare_statement())
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    inputs = facts.economy(TENANT, PERIOD)
    assert POLICY_GAP in inputs.gaps
    assert inputs.close_state == "awaiting_policy_approval"


def test_economy_treats_the_synthetic_world_adapter_as_the_one_policy_approved_test_source():
    runtime, world = bootstrap()
    world.modules["M14"].services["analytics_cost_statement"] = bare_statement()
    port = SyntheticWorldCostStatementPort(lambda: world)
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    inputs = facts.economy(TENANT, PERIOD)
    assert POLICY_GAP not in inputs.gaps
    assert inputs.close_state == "synthetic_cost_statement"


# -- Round 3, finding 2: policy approval gates all three read entry points --
#
# The second round only withheld net contribution in economy()/_ledger. An
# authoritative (non-synthetic) source without a confirmed policy still let
# metric()'s "service_cost_per_customer" branch (reached by both view()'s
# summary and records()'s drill-down) allocate and expose per-customer cost
# as if the policy were approved, and improvement_handoff.preview() could
# then treat that allocation as a valid baseline.

def test_summary_drilldown_and_economics_all_withhold_allocation_without_confirmed_policy():
    runtime, world = bootstrap()
    port = FakePort(bare_statement())
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    overview = index(service.view(FINANCE, *ARGS))[METRIC]
    detail = service.records(FINANCE, METRIC, *ARGS, None, 0, 20)
    economics = facts.economy(TENANT, PERIOD)
    assert overview["state"] == "unavailable" and overview["gaps"] == [POLICY_GAP]
    assert overview["value"] is overview["numerator"] is overview["denominator"] is None
    assert overview["groups"] == []
    assert detail["gaps"] == [POLICY_GAP] and detail["records"] == [] and detail["total"] == 0
    assert POLICY_GAP in economics.gaps
    assert economics.close_state == "awaiting_policy_approval"
    assert economics.costs == ()
    assert port.calls == 1


def test_improvement_preview_does_not_treat_an_unapproved_policy_source_as_a_baseline():
    runtime, world = bootstrap()
    port = FakePort(bare_statement())
    facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=port)
    service = AnalyticsService(facts, facts, clock=lambda: CUTOFF)
    handoff = ImprovementHandoff(service)
    selection = dict(metric=METRIC, group="guided_member", start=ARGS[0], end=ARGS[1],
                     as_of=ARGS[3], record_id="guided_member")
    with pytest.raises(PlatformError, match="IMPROVEMENT_SOURCE_CHANGED"):
        handoff.preview(FINANCE, selection)
