"""UC-05-B through the signed intake, staff API and SQLite transaction."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
for entry in (str(ROOT / "apps/api/src"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from longhao_platform.types import utc_now
from modules.decision.source_authority import AuthorityEvent, EventKey
from modules.decision.synthetic import SyntheticMemberPortfolioLookup
from modules.pantheon_intake.domain import canonical_hash, wire_time
from qa.test_ux_v4_decision import CASES, action, event_from, identity, platform, post_event, sample_case


def authority_record(world, event):
    key = EventKey(world.tenant_id, **event["portfolio"], event_id=event["event_id"],
                   event_version=event["event_version"])
    digest = canonical_hash({k: v for k, v in event.items() if k != "payload_sha256"})
    return AuthorityEvent(key, digest, utc_now() - timedelta(minutes=2))


@pytest.mark.parametrize("arrival", ["AB", "BA"])
@pytest.mark.parametrize("order", ["AB", "BA"])
def test_authoritative_a_is_independent_of_arrival_and_resolution(platform, arrival, order):
    client, world = platform
    original = sample_case(client, "model").json()
    event = original["event"]
    variants = {name: dict(event, event_version=2, rationale=name) for name in "AB"}
    authority = world.service("M05", "delivery_decisions").intake.source_authority
    a = authority_record(world, variants["A"])
    authority.records[a.key] = a
    for name in arrival:
        for _ in range(2):
            assert post_event(client, variants[name]).status_code == 409

    def current():
        return client.get(f"{CASES}/{original['id']}", headers=identity("research-supervisor"))

    def check():
        detail = current().json()
        assert detail["event"] == event
        rows = {r["conflicting_rationale"]: r for r in detail["conflicts"]}
        assert {name: r["query_state"] for name, r in rows.items()} == {"A": "confirmed", "B": "digest_mismatch"}
        for row in rows.values():
            assert row["authority_sha256"] == a.payload_sha256
            assert row["source_time"] == wire_time(a.source_time)
            assert row["changed_fields"] == ["event_version", "rationale"]
        return rows

    rows = check()
    for name in order:
        response = action(client, current(), "retain_original", actor="research-supervisor",
                          target_payload_sha256=rows[name]["payload_sha256"], reason="核對 " + name)
        assert response.status_code == 200
        rows = check()
        assert rows[name]["resolved_by"] == response.json()["timeline"][-1]["actor_id"]
        assert rows[name]["resolution_reason"] == "核對 " + name
    assert not current().json()["conflict_pending"]


def test_unavailable_or_wrong_authority_never_confirms_and_recovers_on_same_case(platform, monkeypatch):
    client, world = platform
    original = sample_case(client, "model")
    event = dict(original.json()["event"], event_version=2, rationale="隔離")
    authority = world.service("M05", "delivery_decisions").intake.source_authority
    answer = authority_record(world, event)

    def timeout(key):
        raise TimeoutError

    with monkeypatch.context() as patch:
        patch.setattr(authority, "lookup", timeout)
        assert post_event(client, event).status_code == 503
        pending = sample_case(client, "model")
        assert action(client, pending, "retain_original", actor="research-supervisor").status_code == 503
        assert action(client, sample_case(client, "model"), "take").status_code == 409
    for wrong in (dict(tenant_id="other"), dict(portfolio_ref="other"), dict(event_version=3), dict(event_id="other")):
        authority.records[answer.key] = replace(answer, key=replace(answer.key, **wrong))
        assert post_event(client, event).status_code == 503
        row = sample_case(client, "model").json()["conflicts"][0]
        assert row["query_state"] is row["authority_sha256"] is None
        assert row["query_reason"] == "DECISION_SOURCE_RESPONSE_INVALID"
    authority.records.clear()
    assert post_event(client, event).status_code == 409
    detail = sample_case(client, "model").json()
    assert detail["conflicts"][0]["query_state"] == "not_found" and detail["conflict_pending"]
    authority.records[answer.key] = answer
    resolved = action(client, sample_case(client, "model"), "retain_original", actor="research-supervisor")
    assert resolved.json()["id"] == original.json()["id"]
    assert resolved.json()["conflicts"][0]["query_state"] == "confirmed"
    assert action(client, resolved, "take").status_code == 200


def test_every_timeout_is_atomic_and_resolved_replay_keeps_conclusion(platform, monkeypatch):
    client, world = platform
    inbox = world.service("M05", "delivery_decisions")
    event = dict(sample_case(client, "member").json()["event"], event_version=2, rationale="異稿")
    answer = authority_record(world, event)
    inbox.intake.source_authority.records[answer.key] = answer
    assert post_event(client, event).status_code == 409
    real = SyntheticMemberPortfolioLookup.lookup

    for fail_at in (1, 2, 2):
        calls = 0

        def unstable(*args):
            nonlocal calls
            calls += 1
            if calls == fail_at:
                raise TimeoutError
            return real(*args)

        with monkeypatch.context() as patch:
            patch.setattr(SyntheticMemberPortfolioLookup, "lookup", unstable)
            before = inbox.repository.snapshot()
            old = sample_case(client, "member")
            failed = action(client, old, "retain_original", actor="research-supervisor")
            assert failed.status_code == 503 and failed.json()["retryable"]
            new = sample_case(client, "member")
            after = inbox.repository.snapshot()
            row = new.json()["conflicts"][0]
            assert row["queried_at"] and row["query_reason"] == "DECISION_SOURCE_QUERY_UNKNOWN"
            assert row["query_state"] is row["resolved_at"] is None
            assert new.headers["etag"] == f'"{old.json()["version"] + 1}"'
            assert len(new.json()["timeline"]) == len(old.json()["timeline"]) + 1
            assert len(after.audit_events) == len(before.audit_events) + 1
            assert len(after.outbox) == len(before.outbox) + 1
            change, = after.outbox.keys() - before.outbox.keys()
            assert after.outbox[change]["aggregate_version"] == new.json()["version"]
            assert after.audit_events[-1]["correlation_id"] == after.outbox[change]["correlation_id"]

    resolved = action(client, new, "retain_original", actor="research-supervisor")
    assert resolved.json()["conflicts"][0]["query_state"] == "confirmed"
    with monkeypatch.context() as patch:
        patch.setattr(SyntheticMemberPortfolioLookup, "lookup", lambda *args: pytest.fail("re-queried resolved row"))
        assert post_event(client, event).status_code == 409
        # The commands on offer depend on who reads. Everything recorded is the same.
        analyst_view = sample_case(client, "member").json()
        assert {**analyst_view, "allowed_actions": []} == {**resolved.json(), "allowed_actions": []}


@pytest.mark.parametrize("condition", ["expired", "withdrawn"])
def test_dated_authority_notice_stops_dispatch_after_reregistration(platform, condition):
    from modules.decision.source_authority import SourceCondition

    client, world = platform
    inbox = world.service("M05", "delivery_decisions")
    record = sample_case(client, "model")
    key = authority_record(world, record.json()["event"]).key
    at = utc_now() - timedelta(minutes=3)
    notice = SourceCondition(key, condition, 7, at)
    inbox.intake.source_authority.conditions[key] = notice
    assert action(client, record, "take").status_code == 409
    closed = sample_case(client, "model")
    assert closed.json()["state"] == "source_" + condition
    block = closed.json()["source_block"]
    assert block["source_time"] == wire_time(at) and block["source_version"] == 7
    assert block["event_version"] == key.event_version
    assert closed.json()["allowed_actions"] == []
    page = client.get(CASES, params={"q": key.event_id}, headers=identity()).json()
    assert page["counts"]["pending"] == 0 and page["items"][0]["source_block"] == block
    del inbox.intake.source_authority.conditions[key]
    assert action(client, closed, "take").status_code == 409
    assert sample_case(client, "model").json() == closed.json()


def test_legacy_receipt_and_quarantine_match_closed_schemas_after_sqlite_restart(platform):
    import yaml
    from jsonschema import Draft202012Validator, FormatChecker
    from modules.decision.repository import SQLiteDecisionRepository

    client, world = platform
    inbox = world.service("M05", "delivery_decisions")
    event = dict(sample_case(client, "model").json()["event"], event_version=2, rationale="異稿")
    assert post_event(client, event).status_code == 409
    pending = sample_case(client, "model")

    def resolve():
        return action(client, pending, "retain_original", actor="research-supervisor", key="original-key")

    assert resolve().status_code == 200
    bad = event_from(client, "member")
    bad["portfolio"]["portfolio_ref"] = "missing"
    assert post_event(client, bad).status_code == 409

    def legacy(store):
        for (_, _, key), (_, receipt) in store.receipts.items():
            if key == "original-key":
                receipt.pop("source_block")
                receipt.pop("source_history")
                receipt["conflicts"] = [{k: row[k] for k in (
                    "payload_sha256", "event_version", "received_at", "resolved_at",
                )} for row in receipt["conflicts"]]
        for row in store.source_quarantine.values():
            row.pop("source_time")

    inbox.repository.atomic(legacy)
    restored = SQLiteDecisionRepository(":memory:")
    inbox.repository._connection.backup(restored._connection)
    inbox.repository = restored
    replay = resolve()
    assert replay.headers["idempotency-replayed"] == "true"
    assert replay.json()["conflicts"][0]["query_state"] is None
    assert replay.json()["conflicts"][0]["resolved_by"] is None
    page = client.get(CASES, headers=identity("research-supervisor"))
    assert page.json()["source_quarantine"][0]["source_time"] is None
    schemas = yaml.safe_load((ROOT / "api/openapi.yaml").read_text())["components"]["schemas"]
    for name, response in (("DecisionCase", sample_case(client, "model")), ("DecisionCase", replay),
                           ("DecisionInboxPage", page)):
        assert response.status_code == 200
        Draft202012Validator(
            {"$ref": "#/components/schemas/" + name, "components": {"schemas": schemas}},
            format_checker=FormatChecker(),
        ).validate(response.json())


def test_outbox_write_failure_rolls_back_the_entire_verification(platform):
    import sqlite3
    from uuid import uuid4

    client, world = platform
    inbox = world.service("M05", "delivery_decisions")
    original = sample_case(client, "model").json()
    event = dict(original["event"], event_version=2, rationale="異稿")
    answer = authority_record(world, event)
    event["payload_sha256"] = answer.payload_sha256
    inbox.intake.source_authority.records[answer.key] = answer
    before = inbox.repository.snapshot()
    source = before.cases[original["id"]].source

    def refuse_outbox_insert(operation, table, column, database, trigger):
        if operation == sqlite3.SQLITE_INSERT and table == "m05_decision_outbox":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    connection = inbox.repository._connection
    connection.set_authorizer(refuse_outbox_insert)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            inbox.ingest(world.tenant_id, source.integration_actor_id, event, "rollback-key", str(uuid4()))
    finally:
        connection.set_authorizer(None)
    assert inbox.repository.snapshot() == before
    assert post_event(client, event, key="rollback-key").status_code == 409
    assert sample_case(client, "model").json()["conflicts"][0]["query_state"] == "confirmed"
