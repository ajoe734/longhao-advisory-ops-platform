"""Real migrations + proposal in a disposable Unix socket cluster. No environment DSNs."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import timedelta
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "apps/api/src") not in sys.path:
    sys.path.insert(0, str(ROOT / "apps/api/src"))

from longhao_platform.types import PlatformError, Principal, utc_now  # noqa: E402
from modules.decision.intake import DecisionIntake, PortfolioSource  # noqa: E402
from modules.decision.member_portfolio import MemberPortfolioBinding  # noqa: E402
from modules.decision.postgres_repository import (  # noqa: E402
    DecisionPersistenceUnavailable, PostgresDecisionRepository,
)
from modules.decision.repository import SQLiteDecisionRepository  # noqa: E402
from modules.decision.service import DecisionInbox  # noqa: E402
from modules.decision.source_authority import AuthorityEvent, SourceCondition  # noqa: E402
from modules.pantheon_intake.domain import canonical_hash, wire_time  # noqa: E402

DB = ROOT / "database"
TENANT = "10000000-0000-0000-0000-000000000001"
OTHER = "10000000-0000-0000-0000-000000000002"
ADAPTER_ACTOR = "20000000-0000-0000-0000-000000000005"
MEMBER_ADAPTER_ACTOR = "20000000-0000-0000-0000-000000000006"
ANALYST = "30000000-0000-0000-0000-000000000001"


class _NullAuthority:
    """No provider adapter exists yet (matches intake.py's own module docstring)."""

    def condition(self, key):
        return None

    def lookup(self, key):
        return None


def _model_source(tenant: str) -> PortfolioSource:
    return PortfolioSource(
        tenant, ADAPTER_ACTOR, "model", "MODEL-SYN-01", "AGENT-SYN-MODEL", "INVESTMENT-CO-SYN", "POOL-SYN-01",
        frozenset({ANALYST}),
    )


def _intake(tenant: str) -> DecisionIntake:
    source = _model_source(tenant)
    return DecisionIntake(
        [source], lambda source, ref: True, SimpleNamespace(lookup=lambda t, r: None), MEMBER_ADAPTER_ACTOR, {},
        source_authority=_NullAuthority(),
    )


def _event(tenant: str, source: PortfolioSource, *, event_id: str | None = None, weight: str = "8") -> dict:
    now = utc_now()
    instrument = {"market": "TWSE", "instrument_code": "2330"}
    body = {
        "schema_version": "1.0", "event_id": event_id or str(uuid4()), "event_version": 1,
        "portfolio": source.reference(), "instrument": instrument, "decision_type": "entry",
        "rationale": "UX5-DECISION-DEV-5 持久化測試用決策理由。", "data_at": wire_time(now - timedelta(hours=2)),
        "decided_at": wire_time(now - timedelta(hours=1)), "executed_at": wire_time(now - timedelta(minutes=30)),
        "research_at": None, "before": [], "after": [{"instrument": instrument, "weight_pct": weight}],
        "evidence": [{"asset_id": "asset-01", "sha256": "a" * 64}],
    }
    body["payload_sha256"] = canonical_hash(body)
    return body


def _service(repository, tenant):
    return DecisionInbox(
        _intake(tenant), lambda case, now: [], lambda case, correlation_id: (str(uuid4()), str(uuid4())),
        lambda case: [], lambda case, principal, analyst_id, key, correlation_id: None, repository=repository,
    )


def _repository(dsn, tenant):
    return PostgresDecisionRepository(dsn, tenant, receipt_retention=timedelta(days=7))


def _inbox(dsn: str, tenant: str):
    repository = _repository(dsn, tenant)
    return _service(repository, tenant), repository


def _sqlite_worker(path, event, write):
    with closing(SQLiteDecisionRepository(path)) as repository:
        if write:
            _service(repository, TENANT).ingest(TENANT, ADAPTER_ACTOR, event, "ingest:local", str(uuid4()))
        return os.getpid(), repository.has_event(TENANT, event["event_id"])


def test_sqlite_recovery_requires_the_same_local_file(tmp_path):
    event = _event(TENANT, _model_source(TENANT))
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        writer, saved = pool.submit(_sqlite_worker, tmp_path / "a.db", event, True).result()
        reader, found = pool.submit(_sqlite_worker, tmp_path / "b.db", event, False).result()
    assert writer != reader and saved and not found
    with closing(SQLiteDecisionRepository(tmp_path / "a.db")) as reopened:
        assert reopened.has_event(TENANT, event["event_id"])


@contextmanager
def _cluster():
    # Same isolated fixture mode as the sibling UX5-OPS-DEV-22/UX5-PROFILE-DEV-10 tests.
    with TemporaryDirectory(prefix="m05-") as root:
        try:
            import pgserver
        except ImportError:
            bins = [p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb")
                    if int(p.parents[1].name) >= 16]
            if not bins or os.geteuid() == 0:
                pytest.skip("requires a disposable PostgreSQL 16+ binary or the pgserver package")
            pg_bin = sorted(bins)[-1]
            data = Path(root) / "data"
            subprocess.run([pg_bin / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8"], check=True)
            ctl = [pg_bin / "pg_ctl", "-D", data, "-w"]
            subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", str(data / "log"), "start"], check=True)
            try:
                yield make_conninfo(host=root, user="postgres", dbname="postgres")
            finally:
                subprocess.run([*ctl, "-m", "fast", "stop"], check=True)
        else:
            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()


@pytest.fixture(scope="module")
def cluster():
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for migration in sorted((DB / "migrations").glob("*.sql")):
                db.execute(migration.read_text())
            db.execute((DB / "proposals/ux-v5/decision/persistence.sql").read_text())
            db.execute("CREATE ROLE fixture_m05 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m05")
            db.execute("CREATE ROLE wrong_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
            for tenant in (TENANT, OTHER):
                db.execute("INSERT INTO core.tenant(id,code) VALUES (%s,%s)", (tenant, tenant))
                for actor in (ADAPTER_ACTOR, MEMBER_ADAPTER_ACTOR, ANALYST):
                    # core.audit_event and core.idempotency_record both FK
                    # (tenant_id, actor_id) to core.actor; a real deployment
                    # already has these rows from identity bootstrap.
                    db.execute(
                        "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) "
                        "VALUES (%s, %s, %s, %s, 'synthetic')",
                        (tenant, actor, actor, "human" if actor == ANALYST else "service"),
                    )
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "m05_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    dsn = make_conninfo(uri, user="fixture_m05", dbname=name)
    with psycopg.connect(uri, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(db=db, dsn=dsn, tenant=TENANT)


def test_schema_force_rls_and_tenant_isolation_policy(cluster):
    uri, template = cluster
    with psycopg.connect(uri, dbname=template, autocommit=True) as db:
        rows = db.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relnamespace = 'research'::regnamespace "
            "AND relname IN ('decision_case', 'decision_source_quarantine', 'decision_action_response')"
        ).fetchall()
        assert {row[0] for row in rows} == {"decision_case", "decision_source_quarantine", "decision_action_response"}
        assert all(row[1] and row[2] for row in rows)
        policies = db.execute(
            "SELECT count(*) FROM pg_policies WHERE schemaname = 'research' "
            "AND tablename IN ('decision_case', 'decision_source_quarantine', 'decision_action_response') AND policyname = 'tenant_isolation'"
        ).fetchone()
        assert policies[0] == 3


def test_wrong_module_and_privileged_logins_are_rejected(pg):
    wrong_dsn = make_conninfo(pg.dsn, user="wrong_module")
    with pytest.raises(RuntimeError):
        _repository(wrong_dsn, pg.tenant)
    with pytest.raises(RuntimeError):
        _repository(pg.db.info.dsn, pg.tenant)


def test_nonprivileged_role_sees_only_its_tenant_and_rejects_foreign_write(pg):
    inbox, repository = _inbox(pg.dsn, TENANT)
    other, other_repository = _inbox(pg.dsn, OTHER)
    event = _event(TENANT, _model_source(TENANT))
    accepted, _ = inbox.ingest(TENANT, ADAPTER_ACTOR, event, "ingest:shared", str(uuid4()))
    principal = Principal(UUID(ANALYST), UUID(TENANT), "analyst", frozenset({"analyst"}))
    inbox.act(principal, accepted["decision_case_id"], {"action": "take", "reason": "接手"},
              1, "action:shared", str(uuid4()))
    _quarantine_member(inbox, TENANT)
    assert not other_repository.has_event(OTHER, event["event_id"])
    with pytest.raises(DecisionPersistenceUnavailable):
        other_repository.has_event(TENANT, event["event_id"])
    foreign, duplicate = other.ingest(OTHER, ADAPTER_ACTOR, event, "ingest:shared", str(uuid4()))
    assert not duplicate and foreign["decision_case_id"] != accepted["decision_case_id"]
    assert list(repository.snapshot().cases) == [accepted["decision_case_id"]]
    assert list(other_repository.snapshot().cases) == [foreign["decision_case_id"]]

    # No WHERE tenant_id here. Exercise the policies independently of Python filters.
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m05")
        assert db.execute("SELECT session_user, current_user, rolsuper, rolbypassrls "
                          "FROM pg_roles WHERE rolname=session_user").fetchone() == (
                              "fixture_m05", "longhao_m05", False, False)
        for tenant, case_id, counts in [(OTHER, foreign["decision_case_id"], (0, 0, 1, 1)),
                                        (TENANT, accepted["decision_case_id"], (1, 1, 3, 2))]:
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            assert db.execute("SELECT id FROM research.decision_case").fetchall() == [(UUID(case_id),)]
            assert db.execute("""
                SELECT (SELECT count(*) FROM research.decision_source_quarantine),
                       (SELECT count(*) FROM research.decision_action_response),
                       (SELECT count(*) FROM core.idempotency_record),
                       (SELECT count(*) FROM core.outbox)
            """).fetchone() == counts
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE research.decision_source_quarantine SET tenant_id=%s", (OTHER,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE research.decision_action_response SET response=response")
    assert len(repository.snapshot().source_quarantine) == 1
    assert not other_repository.snapshot().source_quarantine


def test_revoked_membership_fails_closed_on_live_repository(pg):
    inbox, repository = _inbox(pg.dsn, pg.tenant)
    event = _event(pg.tenant, _model_source(pg.tenant))
    pg.db.execute("REVOKE longhao_m05 FROM fixture_m05")
    try:
        with pytest.raises(DecisionPersistenceUnavailable):
            repository.has_event(pg.tenant, event["event_id"])
        with pytest.raises(DecisionPersistenceUnavailable):
            inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:revoked", str(uuid4()))
        assert _counts(pg) == (0, 0, 0, 0, 0)
    finally:
        pg.db.execute("GRANT longhao_m05 TO fixture_m05")
    assert not inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:revoked", str(uuid4()))[1]
    assert _counts(pg) == (1, 1, 0, 1, 1)


def test_revoked_privilege_is_rejected_without_fallback(pg):
    repository = _repository(pg.dsn, pg.tenant)
    pg.db.execute("REVOKE INSERT ON research.decision_case FROM longhao_m05")
    try:
        with pytest.raises(RuntimeError):
            _repository(pg.dsn, pg.tenant)
        with pytest.raises(DecisionPersistenceUnavailable):
            repository.snapshot()
    finally:
        pg.db.execute("GRANT INSERT ON research.decision_case TO longhao_m05")
    assert not repository.snapshot().cases


def test_snapshot_does_not_mix_commits_between_tables(pg, monkeypatch):
    inbox, repository = _inbox(pg.dsn, pg.tenant)
    event = _event(pg.tenant, _model_source(pg.tenant))
    receipt, _ = inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:snapshot", str(uuid4()))
    case_id = receipt["decision_case_id"]
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    writer, _ = _inbox(pg.dsn, pg.tenant)
    execute = psycopg.Connection.execute
    committed = []

    def interleave(connection, query, *args, **kwargs):
        cursor = execute(connection, query, *args, **kwargs)
        if str(query).startswith("SELECT state FROM research.decision_case WHERE") and not committed:
            committed.append(writer)
            writer.act(principal, case_id, {"action": "take", "reason": "接手"}, 1, "act:snapshot", str(uuid4()))
        return cursor

    monkeypatch.setattr(psycopg.Connection, "execute", interleave)
    before = repository.snapshot()
    after = repository.snapshot()
    assert committed == [writer]
    assert (before.cases[case_id].version, len(before.receipts), len(before.outbox)) == (1, 0, 1)
    assert (after.cases[case_id].version, len(after.receipts), len(after.outbox)) == (2, 1, 2)


def test_core_receipt_keeps_research_private_and_replays_the_original_version(pg):
    inbox, _ = _inbox(pg.dsn, pg.tenant)
    event = _event(pg.tenant, _model_source(pg.tenant))
    accepted, _ = inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:privacy", str(uuid4()))
    case_id = accepted["decision_case_id"]
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    command = {"action": "take", "reason": "合成研究理由"}
    first, _ = inbox.act(principal, case_id, command, 1, "act:privacy", str(uuid4()))
    inbox.act(principal, case_id, {"action": "request_evidence", "reason": "補件"}, 2, "act:later", str(uuid4()))
    restarted, _ = _inbox(pg.dsn, pg.tenant)
    assert restarted.act(principal, case_id, command, 1, "act:privacy", str(uuid4())) == (first, True)
    locator, operation, completed = pg.db.execute(
        "SELECT redacted_response,operation,completed_at FROM core.idempotency_record "
        "WHERE idempotency_key='act:privacy'"
    ).fetchone()
    assert set(locator) == {"decision_case_id", "version"}
    assert locator == {"decision_case_id": case_id, "version": 2}
    assert operation == "act_on_decision_case" and completed is not None


def test_connection_failure_raises_and_never_falls_back(pg):
    with pytest.raises(RuntimeError):
        _repository("postgresql://nobody@127.0.0.1:1/does-not-exist", pg.tenant)


def test_ingest_and_act_through_real_tables(pg):
    inbox, repository = _inbox(pg.dsn, pg.tenant)
    source = _model_source(pg.tenant)
    event = _event(pg.tenant, source)
    accepted, duplicate = inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:1", str(uuid4()))
    assert not duplicate and accepted["status"] == "accepted"
    assert repository.has_event(pg.tenant, event["event_id"])
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    value, replayed = inbox.act(
        principal, accepted["decision_case_id"], {"action": "take", "reason": "接手"}, 1, "action:1", str(uuid4()),
    )
    assert not replayed and value["state"] == "opened" and value["version"] == 2
    replay_value, replay_flag = inbox.act(
        principal, accepted["decision_case_id"], {"action": "take", "reason": "接手"}, 1, "action:1", str(uuid4()),
    )
    assert replay_flag and replay_value == value
    assert _counts(pg) == (1, 2, 1, 2, 2)


def _quarantine_member(inbox, tenant):
    event = _event(tenant, _model_source(tenant))
    event.update(
        portfolio={"kind": "member", "portfolio_ref": "MEMBER-01", "agent_ref": "TEST-01",
                   "agent_ref_version": "1", "owner_ref": str(uuid4()), "pool_ref": None},
        executed_at=None,
    )
    del event["payload_sha256"]
    event["payload_sha256"] = canonical_hash(event)
    with pytest.raises(PlatformError) as caught:
        inbox.ingest(tenant, MEMBER_ADAPTER_ACTOR, event, "ingest:member", str(uuid4()))
    assert caught.value.code == "DECISION_MEMBER_BINDING_MISSING"
    return event


def test_member_binding_recovery_resolves_only_the_original_quarantine(pg):
    inbox, repository = _inbox(pg.dsn, pg.tenant)
    event = _quarantine_member(inbox, pg.tenant)
    key = (pg.tenant, event["event_id"], event["payload_sha256"])
    pending = repository.snapshot().source_quarantine[key]
    binding = MemberPortfolioBinding(
        tenant_id=pg.tenant, member_portfolio_ref="MEMBER-01", member_id=str(uuid4()),
        customer_id=event["portfolio"]["owner_ref"], approved_agent_ref="TEST-01", approved_agent_version="1",
        authorization_id=str(uuid4()), authorization_version=2, profile_id=str(uuid4()), profile_version=3,
        entitlement_id=str(uuid4()), entitlement_version=4, authorization_active=True, entitlement_active=True,
        effective_from=utc_now() - timedelta(days=2), effective_until=None,
    )
    restarted, _ = _inbox(pg.dsn, pg.tenant)
    restarted.intake._member_lookup = SimpleNamespace(lookup=lambda tenant, ref: binding)
    accepted, duplicate = restarted.ingest(pg.tenant, MEMBER_ADAPTER_ACTOR, event, "ingest:member", str(uuid4()))
    assert not duplicate
    store = repository.snapshot()
    assert store.cases[accepted["decision_case_id"]].source.member_binding == binding
    resolved = store.source_quarantine[key]
    assert resolved["resolved_at"] and {**resolved, "resolved_at": None} == pending
    assert _counts(pg) == (1, 1, 0, 2, 1)


def test_refused_content_is_kept_corrected_and_resolved_after_restart(pg):
    inbox, repository = _inbox(pg.dsn, pg.tenant)
    other, other_repository = _inbox(pg.dsn, OTHER)
    event = _event(pg.tenant, _model_source(pg.tenant))

    def changed(**change):
        body = {name: value for name, value in {**event, **change}.items() if name != "payload_sha256" and value != "absent"}
        return {**body, "payload_sha256": canonical_hash(body)}

    company = changed(portfolio={**event["portfolio"], "owner_ref": "OTHER-COMPANY-SYN"})
    blank, absent = changed(rationale=" "), changed(rationale="absent")
    for service, sent, code in [(inbox, company, "DECISION_SOURCE_SCOPE"), (inbox, blank, "DECISION_RATIONALE_REQUIRED"),
                                (inbox, blank, "DECISION_RATIONALE_REQUIRED"), (other, blank, "DECISION_RATIONALE_REQUIRED")]:
        with pytest.raises(PlatformError) as caught:
            service.ingest(service.repository.tenant_id, ADAPTER_ACTOR, sent, "ingest:" + sent["payload_sha256"], str(uuid4()))
        assert caught.value.code == code
    refusal = PlatformError(422, "DECISION_SCHEMA_INVALID", "請核對必填欄位與格式。")
    for _ in range(2):
        inbox.keep_incomplete(pg.tenant, ADAPTER_ACTOR, absent, ["rationale"], refusal, str(uuid4()))
    pending = repository.snapshot().source_quarantine
    assert {key[2]: (row["reason_code"], row["resolved_at"]) for key, row in pending.items()} == {
        company["payload_sha256"]: ("DECISION_SOURCE_SCOPE", None),
        blank["payload_sha256"]: ("DECISION_RATIONALE_REQUIRED", None),
        absent["payload_sha256"]: ("DECISION_SCHEMA_INVALID", None),
    }
    # No case and no outbox event. Three audits here, one for the other tenant, and the key a 403 always keeps.
    assert _counts(pg) == (0, 1, 0, 4, 0)

    restarted, _ = _inbox(pg.dsn, pg.tenant)
    accepted, duplicate = restarted.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:corrected", str(uuid4()))
    store = repository.snapshot()
    assert not duplicate and list(store.cases) == [accepted["decision_case_id"]] and len(store.outbox) == 1
    assert all(row["resolved_at"] for row in store.source_quarantine.values())
    assert {key: {**row, "resolved_at": None} for key, row in store.source_quarantine.items()} == pending
    (foreign,) = other_repository.snapshot().source_quarantine.values()
    assert foreign["resolved_at"] is None


def _receive(dsn, tenant, original):
    inbox, _ = _inbox(dsn, tenant)
    accepted, _ = inbox.ingest(tenant, ADAPTER_ACTOR, original, "ingest:original", str(uuid4()))
    member = _quarantine_member(inbox, tenant)
    return os.getpid(), accepted["decision_case_id"], (tenant, member["event_id"], member["payload_sha256"])


def _conflict(dsn, tenant, resend):
    inbox, _ = _inbox(dsn, tenant)
    with pytest.raises(PlatformError) as caught:
        inbox.ingest(tenant, ADAPTER_ACTOR, resend, "ingest:resend", str(uuid4()))
    assert caught.value.code == "DECISION_HASH_CONFLICT"
    return os.getpid()


def _read_after_restart(dsn, tenant):
    return os.getpid(), _repository(dsn, tenant).snapshot()


def test_cross_process_read_preserves_case_version_conflict_and_quarantine(pg):
    original = _event(pg.tenant, _model_source(pg.tenant))
    resend = _event(pg.tenant, _model_source(pg.tenant), event_id=original["event_id"], weight="9")
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        first, case_id, key = pool.submit(_receive, pg.dsn, pg.tenant, original).result()
        second = pool.submit(_conflict, pg.dsn, pg.tenant, resend).result()
        third, store = pool.submit(_read_after_restart, pg.dsn, pg.tenant).result()
    assert len({first, second, third, os.getpid()}) == 4
    assert store == _repository(pg.dsn, pg.tenant).snapshot()
    case = store.cases[case_id]
    assert case.event == original and case.version == 2 and case.state == "received"
    (row,) = case.conflicts.values()
    assert row["event"] == resend and row["resolved_at"] is None and row["queried_at"]
    assert row["query_reason"] == "DECISION_SOURCE_NOT_FOUND" and row["query_state"] == "not_found"
    quarantine = store.source_quarantine[key]
    assert quarantine["reason_code"] == "DECISION_MEMBER_BINDING_MISSING" and quarantine["resolved_at"] is None
    assert len(store.cases) == 1 and len(store.ingest_keys) == 3 and len(store.outbox) == 2
    assert pg.db.execute("SELECT count(*) FROM core.audit_event").fetchone() == (3,)


def test_source_withdrawal_keeps_prior_block_and_original_event(pg):
    inbox, _ = _inbox(pg.dsn, pg.tenant)
    event = _event(pg.tenant, _model_source(pg.tenant))
    accepted, _ = inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:notice", str(uuid4()))
    case_id = accepted["decision_case_id"]
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    withdrawn_at = utc_now()

    class Authority(_NullAuthority):
        unavailable = True

        def condition(self, key):
            if self.unavailable:
                raise TimeoutError
            return SourceCondition(key, "withdrawn", 7, withdrawn_at)

    authority = Authority()
    inbox.intake.source_authority = authority
    for version, code in [(1, "DECISION_SOURCE_QUERY_UNKNOWN"), (2, "DECISION_SOURCE_WITHDRAWN")]:
        with pytest.raises(PlatformError) as caught:
            inbox.act(principal, case_id, {"action": "take", "reason": "接手"}, version, f"take:key{version}", str(uuid4()))
        assert caught.value.code == code
        authority.unavailable = False
    restarted, repo = _inbox(pg.dsn, pg.tenant)
    case = restarted.get_case(principal, case_id)
    assert case["event"] == event and case["version"] == 3
    assert case["state"] == "source_withdrawn" and case["allowed_actions"] == []
    assert case["source_block"]["source_version"] == 7 and case["source_block"]["source_time"] == wire_time(withdrawn_at)
    assert [row["reason_code"] for row in case["source_history"]] == ["DECISION_SOURCE_QUERY_UNKNOWN"]
    assert len(repo.snapshot().outbox) == 3 and not repo.snapshot().receipts


def test_an_adopted_version_deadline_and_requests_survive_a_restart(pg):
    inbox, _ = _inbox(pg.dsn, pg.tenant)
    source = _model_source(pg.tenant)
    event = _event(pg.tenant, source)
    accepted, _ = inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:adopt-1", str(uuid4()))
    case_id = accepted["decision_case_id"]
    analyst = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    supervisor = Principal(UUID(ANALYST), UUID(pg.tenant), "supervisor", frozenset({"research_supervisor"}))
    due = wire_time(utc_now() + timedelta(days=1))

    def act(principal, version, action, **fields):
        return inbox.act(principal, case_id, {"action": action, "reason": "合成處置", **fields}, version,
                         f"adopt:{version}", str(uuid4()))[0]

    act(analyst, 1, "take")
    act(analyst, 2, "request_evidence", items=[{"field": "risks", "data_period": "2026-11"}], due_at=due)
    act(supervisor, 3, "set_deadline", due_at=due)
    supplied = {**event, "event_version": 2, "rationale": "來源更正後的理由（合成）"}
    supplied["payload_sha256"] = canonical_hash({key: value for key, value in supplied.items() if key != "payload_sha256"})
    answered = utc_now()

    class Authority(_NullAuthority):
        def lookup(self, key):
            return AuthorityEvent(key, supplied["payload_sha256"], answered)

    inbox.intake.source_authority = Authority()
    with pytest.raises(PlatformError) as caught:
        inbox.ingest(pg.tenant, ADAPTER_ACTOR, supplied, "ingest:adopt-2", str(uuid4()))
    assert caught.value.code == "DECISION_HASH_CONFLICT"
    noted = act(supervisor, 5, "classify_anomaly", anomaly_class="entity_mismatch",
                target_payload_sha256=supplied["payload_sha256"])
    assert noted["conflict_pending"] and noted["event"] == event
    adopted = act(supervisor, 6, "adopt_version")

    restarted, repository = _inbox(pg.dsn, pg.tenant)
    case = restarted.get_case(supervisor, case_id)
    assert case == adopted and case["event"] == supplied and case["version"] == 7
    (anomaly,) = case["anomalies"]
    assert (anomaly["system_classes"], anomaly["open"]) == (["content_conflict"], False)
    assert [row["anomaly_class"] for row in anomaly["added"]] == ["entity_mismatch"]
    assert [row["event"] for row in case["superseded_versions"]] == [event]
    assert case["deadline"]["due_at"] == due and case["evidence_requests"][0]["resolved_at"]
    assert case["received_at"] == accepted["received_at"] < case["event_received_at"]
    # The indexed digest follows the adopted event, and each receipt kept its own time.
    assert pg.db.execute("SELECT payload_sha256 FROM research.decision_case WHERE id=%s", (case_id,)).fetchone() == (
        supplied["payload_sha256"],)
    times = [row[2] for row in repository.snapshot().ingest_keys.values()]
    assert len(times) == 2 and all(times)


def _counts(pg):
    # Audit is INSERT-only for M05. Observe committed rows via the fixture admin.
    return pg.db.execute("""
        SELECT (SELECT count(*) FROM research.decision_case),
               (SELECT count(*) FROM core.idempotency_record),
               (SELECT count(*) FROM research.decision_action_response),
               (SELECT count(*) FROM core.audit_event),
               (SELECT count(*) FROM core.outbox)
    """).fetchone()


def test_transaction_fault_rolls_back_at_commit_and_allows_same_key_retry(pg):
    inbox, repository = _inbox(pg.dsn, pg.tenant)
    event = _event(pg.tenant, _model_source(pg.tenant))
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    # A deferred trigger runs after the real outbox INSERT, during COMMIT.
    # Sequence advances survive transaction rollback and prove we reached it.
    pg.db.execute("""
        CREATE SEQUENCE research.fault_reached;
        GRANT USAGE ON SEQUENCE research.fault_reached TO longhao_m05;
        CREATE FUNCTION research.fail_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM nextval('research.fault_reached');
            RAISE EXCEPTION 'injected commit failure';
        END $$;
        CREATE CONSTRAINT TRIGGER fail_commit AFTER INSERT ON core.outbox
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION research.fail_outbox();
    """)

    def ingest():
        return inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:fault", str(uuid4()))

    with pytest.raises(DecisionPersistenceUnavailable):
        ingest()
    assert pg.db.execute("SELECT last_value, is_called FROM research.fault_reached").fetchone() == (1, True)
    assert _counts(pg) == (0, 0, 0, 0, 0)
    pg.db.execute("ALTER TABLE core.outbox DISABLE TRIGGER fail_commit")
    accepted, duplicate = ingest()
    assert not duplicate and _counts(pg) == (1, 1, 0, 1, 1)
    before = repository.snapshot()

    def act():
        return inbox.act(principal, accepted["decision_case_id"], {"action": "take", "reason": "接手"},
                         1, "action:fault", str(uuid4()))

    pg.db.execute("ALTER TABLE core.outbox ENABLE TRIGGER fail_commit")
    with pytest.raises(DecisionPersistenceUnavailable):
        act()
    assert pg.db.execute("SELECT last_value FROM research.fault_reached").fetchone() == (2,)
    assert _counts(pg) == (1, 1, 0, 1, 1)
    assert repository.snapshot() == before
    pg.db.execute("DROP TRIGGER fail_commit ON core.outbox")
    value, replayed = act()
    assert not replayed and value["version"] == 2 and _counts(pg) == (1, 2, 1, 2, 2)
    assert act() == (value, True) and _counts(pg) == (1, 2, 1, 2, 2)


def test_concurrent_first_ingest_has_one_case_and_one_receipt(pg):
    event = _event(pg.tenant, _model_source(pg.tenant))
    barrier = Barrier(2)

    def attempt(_):
        inbox, _repo = _inbox(pg.dsn, pg.tenant)
        barrier.wait(timeout=10)
        return inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:parallel", str(uuid4()))

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert {row["status"] for row, _ in results} == {"accepted", "duplicate"}
    assert len({row["decision_case_id"] for row, _ in results}) == 1
    assert _counts(pg) == (1, 1, 0, 1, 1)


def test_concurrent_same_key_and_body_has_one_side_effect_and_replays(pg):
    inbox, _ = _inbox(pg.dsn, pg.tenant)
    source = _model_source(pg.tenant)
    event = _event(pg.tenant, source)
    accepted, _ = inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:race", str(uuid4()))
    case_id = accepted["decision_case_id"]
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    barrier = Barrier(2)

    def attempt(_):
        local_inbox, _repo = _inbox(pg.dsn, pg.tenant)
        barrier.wait(timeout=10)
        return local_inbox.act(principal, case_id, {"action": "take", "reason": "race"}, 1, "action:race", str(uuid4()))

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, range(2)))
    values = [value for value, _replayed in results]
    replayed_flags = sorted(replayed for _value, replayed in results)
    assert values[0] == values[1]
    assert replayed_flags == [False, True]
    _, repository = _inbox(pg.dsn, pg.tenant)
    assert repository.snapshot().cases[case_id].version == 2
    assert _counts(pg) == (1, 2, 1, 2, 2)


def test_concurrent_same_key_different_body_rejects_the_mismatch(pg):
    inbox, _ = _inbox(pg.dsn, pg.tenant)
    source = _model_source(pg.tenant)
    event = _event(pg.tenant, source)
    accepted, _ = inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:mismatch", str(uuid4()))
    case_id = accepted["decision_case_id"]
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    barrier = Barrier(2)

    def attempt(reason):
        local_inbox, _repo = _inbox(pg.dsn, pg.tenant)
        barrier.wait(timeout=10)
        try:
            return local_inbox.act(principal, case_id, {"action": "take", "reason": reason}, 1, "action:mismatch", str(uuid4()))
        except PlatformError as exc:
            return exc.code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, ["接手甲", "接手乙"]))
    outcomes = [result if isinstance(result, str) else "ok" for result in results]
    assert outcomes.count("DECISION_IDEMPOTENCY_CONFLICT") == 1 and outcomes.count("ok") == 1
    _, repository = _inbox(pg.dsn, pg.tenant)
    assert repository.snapshot().cases[case_id].version == 2
    assert _counts(pg) == (1, 2, 1, 2, 2)


def test_concurrent_same_version_different_keys_one_stale(pg):
    inbox, _ = _inbox(pg.dsn, pg.tenant)
    source = _model_source(pg.tenant)
    event = _event(pg.tenant, source)
    accepted, _ = inbox.ingest(pg.tenant, ADAPTER_ACTOR, event, "ingest:stale", str(uuid4()))
    case_id = accepted["decision_case_id"]
    principal = Principal(UUID(ANALYST), UUID(pg.tenant), "analyst", frozenset({"analyst"}))
    inbox.act(principal, case_id, {"action": "take", "reason": "先手"}, 1, "action:take", str(uuid4()))
    barrier = Barrier(2)

    def attempt(body):
        local_inbox, _repo = _inbox(pg.dsn, pg.tenant)
        barrier.wait(timeout=10)
        try:
            return local_inbox.act(principal, case_id, body, 2, f"action:{body['action']}", str(uuid4()))
        except PlatformError as exc:
            return exc.code

    bodies = [
        {"action": "request_evidence", "reason": "請補證據"},
        {"action": "return_to_source", "reason": "退回來源"},
    ]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, bodies))
    outcomes = [result if isinstance(result, str) else "ok" for result in results]
    assert outcomes.count("DECISION_VERSION_STALE") == 1 and outcomes.count("ok") == 1
    _, repository = _inbox(pg.dsn, pg.tenant)
    assert repository.snapshot().cases[case_id].version == 3
    assert _counts(pg) == (1, 3, 2, 3, 3)
