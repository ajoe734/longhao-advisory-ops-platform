"""M06 agora_review on a disposable PostgreSQL 16+ cluster: restart, replay, isolation and rollback.

Real migrations, the M06 proposal and this card's proposal; no environment DSN
is read. Service, consumer, draft automation and workers are the production
classes. Servant, diff and webhook secrets are the module's local fakes. A
missing PostgreSQL toolchain is a failure, never a skip.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import fields, replace
from datetime import timedelta
import multiprocessing
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
import pytest

from conftest import (
    ANALYST, ANALYST_2, CANDIDATE_A, CANDIDATE_B, CASE_A, CASE_B, CONTENT_V4, NOW, OTHER_TENANT, REPLACEMENT_CANDIDATE,
    REVIEWER, SERVANT_ACTOR, SUPERVISOR, TENANT, WEBHOOK_KEY_ID, WEBHOOK_SECRET, FixedClock, artifact_ref,
    candidate_superseded_envelope, candidate_validated_envelope, evidence_ref, webhook_request,
)
import test_round2_review_regressions as round2
import test_uat as uat
from modules.agora_review import postgres_repository as adapter
from modules.agora_review.automation import AgoraDraftAutomationService, LocalDraftAssistant
from modules.agora_review.domain import (
    ActorContext, ConflictError, DomainError, ForbiddenError, NotFoundError, PreconditionRequiredError, StaleVersionError,
    ValidationError,
)
from modules.agora_review.ports import FakeArtifactDiff, FakeServant, StaticWebhookSecretStore
from modules.agora_review.postgres_repository import (
    AgoraReviewNotPersistable, AgoraReviewPersistenceUnavailable, PostgresAgoraReviewRepository,
)
from modules.agora_review.repository import InMemoryRepository, StoreState
from modules.agora_review.service import _WEBHOOK_NONCE_TTL_SECONDS, AgoraReviewService
from workers.tasks.agora_review.consumer import M06EventConsumer
from workers.tasks.agora_review.tasks import LocalEventBus, OutboxPublisher, ServantDispatchPublisher

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [
    *sorted((DB / "migrations").glob("*.sql")), DB / "proposals/M06/001_agora_review.sql",
    DB / "proposals/ux-v5/research/agora-review-persistence.sql",
]
ASSET = "60000000-0000-0000-0000-000000000001"
APPEND_ONLY = {"draft_run", "draft_review", "command_response"}
NEW_TABLES = APPEND_ONLY | {"candidate_projection", "event_receipt", "webhook_nonce"}


def _actor(role, actor, tenant=TENANT, principal="staff"):
    return ActorContext(tenant, actor, frozenset({role}), principal_type=principal)


BOSS = _actor("research_supervisor", SUPERVISOR)
ME = _actor("analyst", ANALYST)
SERVANT = _actor("servant_adapter", SERVANT_ACTOR, principal="service")


# ---- cluster -----------------------------------------------------------


@contextmanager
def _cluster():
    # Same isolated fixture mode as the sibling UX5-DELIVERY-DEV-9 tests.
    with TemporaryDirectory(prefix="m06-") as root:
        try:
            import pgserver
        except ImportError:
            bins = [p.parent for p in Path("/usr/lib/postgresql").glob("*/bin/initdb") if int(p.parents[1].name) >= 16]
            if not bins or os.geteuid() == 0:
                pytest.fail("NOT RUN: requires a disposable PostgreSQL 16+ binary or the pgserver package")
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


def _seed_tenant(db, tenant):
    """Upstream rows M06 references but never writes: actors, assets and M05 candidates."""
    def insert(table, **data):
        data = {"tenant_id": tenant, **data}
        db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, data)),
            sql.SQL(",").join([sql.Placeholder()] * len(data)),
        ), list(data.values()))

    db.execute("INSERT INTO core.tenant(id, code) VALUES (%s, %s)", (tenant, tenant))
    for actor in (ANALYST, ANALYST_2, REVIEWER, SUPERVISOR, SERVANT_ACTOR):
        insert("core.actor", id=actor, subject_ref=actor, display_label="synthetic",
               actor_type="service" if actor == SERVANT_ACTOR else "human")
    policy = str(uuid4())
    insert("core.retention_policy", id=policy, policy_code="SYNTHETIC", policy_version=1, trigger_event="controlled_event")
    for number in range(1, 21):
        asset = f"60000000-0000-0000-0000-{number:012}"
        insert("core.object_asset", id=asset, storage_key=asset, object_version="1", sha256="e" * 64, byte_length=1,
               media_type="application/json", classification="internal", key_ref="synthetic", retention_policy_id=policy)
    # UC-06 pagination uses six distinct upstream candidates.
    for number in range(1, 7):
        candidate = f"30000000-0000-0000-0000-{number:012}"
        insert("research.candidate", id=candidate, producer="synthetic", external_candidate_id=candidate, external_version=1,
               origin="persona_autonomous", persona_ref="synthetic", pool_ref="synthetic", artifact_ref=candidate,
               content_sha256="a" * 64, snapshot_asset_id=ASSET, source_occurred_at=NOW, received_at=NOW,
               lineage=Jsonb({}), status="ready")


@pytest.fixture(scope="module")
def cluster():
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            db.execute("ALTER SYSTEM SET fsync = off")  # Disposable data; only speeds up the clones.
            db.execute("SELECT pg_reload_conf()")
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            db.execute("CREATE ROLE fixture_m06 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m06")
            db.execute("CREATE ROLE wrong_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
            db.execute("CREATE ROLE too_powerful LOGIN NOSUPERUSER NOBYPASSRLS CREATEDB IN ROLE longhao_m06")
            for tenant in (TENANT, OTHER_TENANT):
                _seed_tenant(db, tenant)
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "m06_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(db=db, dsn=make_conninfo(uri, user="fixture_m06", dbname=name), admin_dsn=make_conninfo(uri, dbname=name))


# ---- application -------------------------------------------------------


def _repository(dsn, tenant=TENANT):
    return PostgresAgoraReviewRepository(dsn, tenant, receipt_retention=timedelta(days=7))


def _app(dsn, tenant=TENANT, *, at=NOW):
    """A complete M06 process: nothing is shared with any earlier one."""
    repository, servant, diff, clock = _repository(dsn, tenant), FakeServant(), FakeArtifactDiff(), FixedClock(at)
    service = AgoraReviewService(
        repository, servant, diff, StaticWebhookSecretStore({WEBHOOK_KEY_ID: WEBHOOK_SECRET}), clock=clock,
    )
    return SimpleNamespace(
        repository=repository, service=service, servant=servant, diff=diff, clock=clock,
        consumer=M06EventConsumer(repository, clock=clock),
    )


def _assign(app, *, version=1, key="assign:key-1", assignee=ANALYST, actor=BOSS, case=CASE_A):
    return app.service.assign_review_case(
        actor, case, {"assignee_id": assignee, "reason_code": "workload_balance"}, expected_version=version, idempotency_key=key,
    )


def _converse(app, *, version=2, key="converse:key-1", existing=None, purpose="revision", actor=ME, case=CASE_A, candidate=CANDIDATE_A):
    body = {"candidate_id": candidate, "artifact_ref": artifact_ref(candidate), "existing_conversation_ref": existing,
            "allowed_evidence_refs": [evidence_ref()], "purpose": purpose}
    return app.service.open_servant_conversation(actor, case, body, expected_version=version, idempotency_key=key)


def _revise(app, conversation, *, version=3, key="revise:key-1", instructions="請補充目標價估算依據。", actor=ME, case=CASE_A):
    body = {"conversation_id": conversation["id"], "base_artifact_ref": artifact_ref(), "base_content_sha256": "a" * 64,
            "instructions": instructions, "required_evidence_refs": [evidence_ref()], "requested_output": "revised_report"}
    return app.service.request_servant_revision(actor, case, body, expected_version=version, idempotency_key=key)


def _callback_body(conversation, revision, **changes):
    return {
        "event_id": "50000000-0000-0000-0000-000000000001", "revision_id": revision["id"],
        "conversation_ref": conversation["external_conversation_ref"], "base_artifact_ref": artifact_ref(),
        "result_artifact_ref": {"system": "agora", "external_id": "artifact-v4", "kind": "revised_report", "version": "4"},
        "result_content_sha256": CONTENT_V4, "status": "completed", "completed_at": "2026-11-23T02:00:00Z",
        "transcript_snapshot_asset_id": ASSET, **changes,
    }


def _callback(app, body, *, key="callback:key-1", nonce=None, actor=SERVANT):
    return app.service.receive_servant_revision(
        actor, body, idempotency_key=key, webhook=webhook_request(body, nonce=nonce, now=app.clock.value),
    )


def _requested(app):
    """An assigned case with an open conversation and one requested revision (case version 4)."""
    assert app.consumer.consume(candidate_validated_envelope()).result_code == "case_created"
    _assign(app)
    conversation = _converse(app).data
    return conversation, _revise(app, conversation).data


def _counts(pg):
    """case, conversation, revision, result, outbox, audit, command receipt, event receipt, nonce."""
    return pg.db.execute("""
        SELECT (SELECT count(*) FROM review.case_file), (SELECT count(*) FROM review.conversation),
               (SELECT count(*) FROM review.revision_request), (SELECT count(*) FROM review.revision_result),
               (SELECT count(*) FROM core.outbox), (SELECT count(*) FROM core.audit_event),
               (SELECT count(*) FROM review.command_response), (SELECT count(*) FROM review.event_receipt),
               (SELECT count(*) FROM review.webhook_nonce)
    """).fetchone()


def _denied(pg):
    return pg.db.execute(
        "SELECT action, redacted_changes->>'reason_code' FROM core.audit_event WHERE outcome='denied' ORDER BY created_at"
    ).fetchall()


def _spawn(*calls):
    """Runs each call in its own new OS process, one after the other."""
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        results = [pool.submit(*call).result() for call in calls]
    assert len({pid for pid, _ in results} | {os.getpid()}) == len(calls) + 1
    return [value for _, value in results]


def _snapshot_process(dsn):
    return os.getpid(), _repository(dsn).snapshot()


def _together(actions):
    """Runs every action at once, each on its own thread; returns values or domain error codes."""
    barrier = Barrier(len(actions))

    def run(action):
        barrier.wait(timeout=10)
        try:
            return action()
        except DomainError as exc:
            return exc.code

    with ThreadPoolExecutor(len(actions)) as pool:
        return list(pool.map(run, actions))


@contextmanager
def _m06(dsn, tenant):
    with psycopg.connect(dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m06")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
        yield db


# ---- the module's existing behaviour, on PostgreSQL --------------------

# Their setup cannot exist in PostgreSQL. Cases below cover the same rules.
_IN_MEMORY_ONLY = {
    # Read state.audit_events, which M06 may only INSERT.
    "test_uat_m06_006_conversation_scope_cannot_cross_case_or_tenant",
    "test_f5_quarantined_callback_produces_exactly_one_rejected_audit",
    # Seeds an outbox row whose id is not a UUID.
    "test_f4_outbox_worker_reclaims_an_expired_lease",
    # Force a status without a new version, which would leave a stale ETag valid.
    "test_f3_closed_case_rejects_new_revision_requests",
    "test_f3_ready_to_sign_case_rejects_opening_a_new_conversation",
    "test_f3_inactive_conversation_cannot_be_reused",
}
_EXISTING = [
    value for module in (uat, round2) for name, value in vars(module).items()
    if name.startswith("test_") and name not in _IN_MEMORY_ONLY
]


@pytest.mark.parametrize("case", _EXISTING, ids=lambda case: case.__name__)
def test_existing_behaviour_is_unchanged_on_postgresql(pg, request, monkeypatch, case):
    fixtures = {"m06": vars(_app(pg.dsn)), "monkeypatch": monkeypatch}
    names = case.__code__.co_varnames[:case.__code__.co_argcount]
    if "foreign_m06" in names:
        fixtures["foreign_m06"] = vars(_app(pg.dsn, OTHER_TENANT))
    case(**{name: fixtures[name] if name in fixtures else request.getfixturevalue(name) for name in names})


# ---- schema and access -------------------------------------------------


def test_new_tables_force_rls_with_least_privilege(pg):
    rows = pg.db.execute(
        "SELECT relname, relrowsecurity AND relforcerowsecurity, has_table_privilege('longhao_m06', oid, 'SELECT') "
        "AND has_table_privilege('longhao_m06', oid, 'INSERT'), has_table_privilege('longhao_m06', oid, 'UPDATE'), "
        "has_table_privilege('longhao_m06', oid, 'DELETE'), has_table_privilege('longhao_m07', oid, 'SELECT') "
        "FROM pg_class WHERE relnamespace='review'::regnamespace AND relname = ANY(%s)", (list(NEW_TABLES),),
    ).fetchall()
    assert {row[0] for row in rows} == NEW_TABLES
    updatable = {"candidate_projection", "event_receipt"}
    assert all(row[1:] == (True, True, row[0] in updatable, row[0] == "webhook_nonce", False) for row in rows)


def test_unavailable_database_role_or_grant_fails_closed_without_a_memory_fallback(pg):
    for dsn in (make_conninfo(pg.dsn, user="wrong_module"), make_conninfo(pg.dsn, user="too_powerful"), pg.admin_dsn,
                "postgresql://secret@127.0.0.1:1/none"):
        with pytest.raises(RuntimeError) as caught:
            _repository(dsn)
        assert "secret" not in str(caught.value) and caught.value.__cause__ is None
    app = _app(pg.dsn)
    app.consumer.consume(candidate_validated_envelope())
    before = _counts(pg)
    for revoke, grant in (
        ("REVOKE longhao_m06 FROM fixture_m06", "GRANT longhao_m06 TO fixture_m06"),
        ("REVOKE DELETE ON review.webhook_nonce FROM longhao_m06", "GRANT DELETE ON review.webhook_nonce TO longhao_m06"),
        ("ALTER TABLE review.case_file NO FORCE ROW LEVEL SECURITY", "ALTER TABLE review.case_file FORCE ROW LEVEL SECURITY"),
        ("ALTER ROLE fixture_m06 NOLOGIN", "ALTER ROLE fixture_m06 LOGIN"),
    ):
        pg.db.execute(revoke)
        try:
            for action in (app.repository.snapshot, lambda: _assign(app), lambda: app.service.get_review_case(ME, CASE_A),
                           lambda: app.consumer.consume(candidate_validated_envelope(CANDIDATE_B, CASE_B))):
                with pytest.raises(AgoraReviewPersistenceUnavailable) as caught:
                    action()
                assert (caught.value.status, caught.value.retryable) == (503, True)
        finally:
            pg.db.execute(grant)
    # Nothing was kept anywhere: the same command is still the first one.
    assert _counts(pg) == before
    assert _assign(app).idempotency_replayed is False


def test_repository_keeps_the_existing_contract_and_production_guard(pg):
    repository, real = _repository(pg.dsn), SimpleNamespace(is_fake=False)
    assert PostgresAgoraReviewRepository.is_fake is False and InMemoryRepository.is_fake is True
    assert {"atomic", "read", "snapshot"} <= set(dir(repository))
    AgoraReviewService(repository, real, real, real, environment="production")
    with pytest.raises(RuntimeError):
        AgoraReviewService(InMemoryRepository(), real, real, real, environment="production")
    for arguments in ((pg.dsn, TENANT, timedelta()), (pg.dsn, TENANT, None), ("", TENANT, timedelta(1)), (pg.dsn, "x", timedelta(1))):
        with pytest.raises(RuntimeError):
            PostgresAgoraReviewRepository(*arguments[:2], receipt_retention=arguments[2])


def test_every_state_collection_and_field_is_mapped():
    mapped = {*adapter._TABLES, "audit_events", "idempotency", "webhook_nonces"}
    assert mapped == {f.name for f in fields(StoreState)}
    for table in adapter._TABLES.values():
        assert set(table.columns) == {f.name for f in fields(table.model)}


# ---- restart and replay ------------------------------------------------


def _complete_process(dsn):
    app = _app(dsn)
    conversation, revision = _requested(app)
    app.diff.register("a" * 64, CONTENT_V4, ("目標價由 100 調整為 120",))
    body = _callback_body(conversation, revision)
    received = _callback(app, body)
    responses = [_assign(app), _converse(app), _revise(app, conversation), received]
    return os.getpid(), (conversation, revision, body, responses, app.repository.snapshot())


def _replay_process(dsn):
    app = _app(dsn, at=NOW + timedelta(hours=1))
    state = app.repository.snapshot()
    (conversation,), (revision,) = state.conversations.values(), state.revisions.values()
    conversation, revision = conversation.to_api([]), revision.to_api([])
    responses = [
        _assign(app), _converse(app), _revise(app, conversation), _callback(app, _callback_body(conversation, revision)),
    ]
    return os.getpid(), (responses, app.servant.received_conversation_payloads)


def test_restart_readback_replays_original_receipt_and_etag(pg):
    ((conversation, revision, body, responses, written),) = _spawn((_complete_process, pg.dsn))
    before = _counts(pg)
    restored, (replayed, servant_calls), after = _spawn(
        (_snapshot_process, pg.dsn), (_replay_process, pg.dsn), (_snapshot_process, pg.dsn),
    )
    assert restored == written

    case = restored.cases[TENANT, CASE_A]
    assert (case.status, case.version, case.assignee_id, case.updated_at) == ("reviewing", 5, ANALYST, NOW)
    stored = restored.revisions[TENANT, revision["id"]]
    assert (stored.status, stored.version, stored.revision_no) == ("completed", 2, 1)
    assert stored.instructions == "請補充目標價估算依據。" and stored.result_artifact_ref == body["result_artifact_ref"]
    (result,) = restored.revision_results.values()
    assert (result.request_id, result.artifact_ref) == (revision["id"], body["result_artifact_ref"])
    assert result.significant_diff and result.diff_summary == ["目標價由 100 調整為 120"]
    assert restored.conversations[TENANT, conversation["id"]].external_conversation_id == "conv-converse:key-1"
    assert [event.sequence_no for event in restored.outbox.values()] == [1, 2]

    # A new process returns the original bodies and ETags, although the case has moved on.
    assert replayed == [replace(response, idempotency_replayed=True) for response in responses]
    assert [response.etag for response in replayed] == ['"2"', '"1"', '"1"', '"2"']
    assert servant_calls == {}
    # Only the callback's fresh nonce is new; no audit, outbox or receipt row.
    assert _counts(pg) == (*before[:8], 1) and after.webhook_nonces != written.webhook_nonces
    assert replace(after, webhook_nonces=written.webhook_nonces) == written
    # Other modules can read the shared ledger, so it holds a locator and no research content.
    ledger = pg.db.execute("SELECT operation, redacted_response FROM core.idempotency_record").fetchall()
    assert dict(ledger)["request_servant_revision"] == {"id": revision["id"], "version": 1}
    assert dict(ledger)["receive_servant_revision"].keys() == {"receipt_id", "event_id"}


def test_reused_key_with_other_content_conflicts_after_restart(pg):
    conversation, revision = _requested(_app(pg.dsn))
    _callback(_app(pg.dsn), _callback_body(conversation, revision))
    restarted, state, before = _app(pg.dsn), _repository(pg.dsn).snapshot(), _counts(pg)
    failed = _callback_body(conversation, revision, status="failed")
    for action in (
        lambda: _assign(restarted, assignee=ANALYST_2), lambda: _converse(restarted, purpose="review"),
        lambda: _revise(restarted, conversation, instructions="改寫全文"), lambda: _callback(restarted, failed),
    ):
        with pytest.raises(ConflictError) as caught:
            action()
        assert caught.value.code == "idempotency_conflict"
    # The conversation's first transaction runs before _audit_failure applies, as in memory.
    assert _denied(pg) == [(f"m06.{name}", "idempotency_conflict") for name in (
        "assign_review_case", "request_servant_revision", "receive_servant_revision")]
    assert _counts(pg) == (*before[:5], before[5] + 3, *before[6:8], before[8] + 1)
    assert replace(restarted.repository.snapshot(), webhook_nonces=state.webhook_nonces) == state


def test_missing_and_stale_versions_keep_their_errors_after_restart(pg):
    conversation, _ = _requested(_app(pg.dsn))
    restarted, before = _app(pg.dsn), _counts(pg)
    for action in (
        lambda version: _assign(restarted, version=version, key="assign:stale"),
        lambda version: _converse(restarted, version=version, key="converse:stale"),
        lambda version: _revise(restarted, conversation, version=version, key="revise:stale"),
    ):
        with pytest.raises(StaleVersionError) as caught:
            action(3)
        assert (caught.value.code, caught.value.status, caught.value.current_version) == ("stale_version", 412, 4)
        with pytest.raises(PreconditionRequiredError):
            action(None)
    assert restarted.servant.received_conversation_payloads == {}
    # A refused key is not consumed: it works once the version is right.
    assert _counts(pg) == (*before[:5], before[5] + 4, *before[6:])
    assert _revise(restarted, conversation, version=4, key="revise:stale").status == 202


def test_reused_conversation_keeps_its_version_and_etag(pg):
    app = _app(pg.dsn)
    conversation, _ = _requested(app)
    app.clock.advance(60)
    again = _converse(app, version=4, key="converse:reuse", existing=conversation["external_conversation_ref"])
    stored = _repository(pg.dsn).snapshot().conversations[TENANT, conversation["id"]]
    assert (again.data["id"], again.etag) == (conversation["id"], '"1"')
    assert (stored.version, stored.updated_at, stored.last_synced_at) == (1, NOW, NOW + timedelta(seconds=60))


def test_rework_supersede_and_draft_records_survive_restart(pg):
    app = _app(pg.dsn)
    conversation, revision = _requested(app)
    failed = {"status": "failed", "result_artifact_ref": None, "result_content_sha256": None}
    _callback(app, _callback_body(conversation, revision, **failed))
    app.clock.advance(5)
    retry = _revise(app, conversation, version=4, key="revise:retry").data
    drafts = AgoraDraftAutomationService(app.repository, LocalDraftAssistant())
    draft = drafts.draft_revision(ME, CASE_A, ["差異一"], [str(uuid4()), str(uuid4())])
    review = drafts.record_review(ME, draft.id, action="modified", reason_code="clarified", adopted_text="採用文字")
    # M06 subscribes to part of the M05 stream, so its consumer accepts jumps and does
    # not defer events today. The deferred receipt is written directly.
    deferred = candidate_validated_envelope(CANDIDATE_B, CASE_B, sequence=3)
    receipt = app.consumer._receipt(deferred, "retry", "sequence_gap", None)
    app.repository.atomic(lambda state: state.inbox.update({(TENANT, "M06", "M05", deferred["event_id"]): receipt}))
    assert app.consumer.consume(candidate_superseded_envelope(sequence=2)).result_code == "case_marked_stale"
    written = app.repository.snapshot()

    (restored,) = _spawn((_snapshot_process, pg.dsn))
    assert restored == written
    first, second = (restored.revisions[TENANT, item["id"]] for item in (revision, retry))
    assert (first.status, first.last_error_code, first.attempt_count) == ("failed", "servant_revision_failed", 1)
    assert (second.status, second.retry_of_revision_id) == ("requested", revision["id"])
    assert restored.cases[TENANT, CASE_A].stale and restored.candidates[TENANT, CANDIDATE_A].superseded_by == REPLACEMENT_CANDIDATE
    assert restored.automation_runs[TENANT, draft.id] == draft and restored.automation_reviews[TENANT, review.id] == review
    assert {(item.status, item.result_code) for item in restored.inbox.values()} == {
        ("applied", "case_created"), ("applied", "case_marked_stale"), ("retry", "sequence_gap"),
    }
    restarted = _app(pg.dsn)
    workspace = restarted.service.get_review_case_workspace(ME, CASE_A)
    assert workspace["case"]["pending_revision_ids"] == [retry["id"]] and len(workspace["revisions"]) == 2
    # The deferred event is applied once, and an older one arriving later is ignored.
    assert [restarted.consumer.consume(deferred).status for _ in range(2)] == ["applied", "duplicate"]
    late = candidate_validated_envelope(CANDIDATE_B, str(uuid4()), sequence=2)
    assert restarted.consumer.consume(late).result_code == "stale_sequence_ignored"
    assert _repository(pg.dsn).snapshot().cases.keys() == {(TENANT, CASE_A), (TENANT, CASE_B)}


def test_research_steps_and_the_continued_case_survive_restart(pg):
    """UC-06-C and UC-06-D: returns, takeover, the replacement case and the end are read back by a new process."""
    app = _app(pg.dsn)
    assert app.consumer.consume(candidate_validated_envelope()).result_code == "case_created"
    _assign(app)

    def step(local, name, version, key=None, actor=ME, case=CASE_A):
        return local.service.record_research_step(actor, case, name, ASSET, expected_version=version, idempotency_key=key or f"step:{name}")

    assert step(app, "returned", 2).data["state"] == "revision_requested"
    assert step(app, "responded", 3).data["state"] == "under_review"
    with pytest.raises(ForbiddenError):
        step(app, "returned", 4, "step:other-analyst", actor=_actor("analyst", ANALYST_2))
    with pytest.raises(ConflictError) as early:
        app.service.continue_on_replacement(ME, CASE_A, idempotency_key="continue:early")
    assert early.value.code == "replacement_not_ready"
    assert app.consumer.consume(candidate_superseded_envelope(CANDIDATE_A, CANDIDATE_B, sequence=2)).result_code == "case_marked_stale"
    assert app.consumer.consume(candidate_validated_envelope(CANDIDATE_B, CASE_B)).result_code == "case_created"

    restarted = _app(pg.dsn)
    moved = restarted.service.continue_on_replacement(ME, CASE_A, idempotency_key="continue:key-1")
    assert (moved.data["id"], moved.data["assignee_id"], moved.data["state"]) == (CASE_B, ANALYST, "assigned")
    replay = _app(pg.dsn).service.continue_on_replacement(ME, CASE_A, idempotency_key="continue:key-1")
    assert replay.idempotency_replayed and replay.data == moved.data
    ended = step(_app(pg.dsn), "not_adopted", 2, case=CASE_B)
    assert ended.data["state"] == "rejected" and ended.data["allowed_actions"] == []
    with pytest.raises(ConflictError) as closed:
        step(_app(pg.dsn), "returned", 3, "step:late", case=CASE_B)
    assert closed.value.code == "case_terminal"
    cases = _repository(pg.dsn).snapshot().cases
    # The old case keeps its own candidate, state and history.
    assert (cases[TENANT, CASE_A].stale, cases[TENANT, CASE_A].status, cases[TENANT, CASE_A].candidate_id) == (True, "reviewing", CANDIDATE_A)


def test_terminal_cases_and_closed_conversations_stay_closed_after_restart(pg):
    conversation, _ = _requested(_app(pg.dsn))
    for version, status in ((5, "closed"), (6, "ready_to_sign")):
        pg.db.execute("UPDATE review.case_file SET status=%s", (status,))
        for action in (lambda app: _converse(app, version=version, key="converse:late"),
                       lambda app: _revise(app, conversation, version=version, key="revise:late")):
            with pytest.raises(ConflictError) as caught:
                action(_app(pg.dsn))
            assert caught.value.code == "case_terminal"
    pg.db.execute("UPDATE review.case_file SET status='reviewing'")
    pg.db.execute("UPDATE review.conversation SET status='closed'")
    for action in (lambda app: _converse(app, version=7, key="converse:late", existing=conversation["external_conversation_ref"]),
                   lambda app: _revise(app, conversation, version=7, key="revise:late")):
        with pytest.raises(ConflictError) as caught:
            action(_app(pg.dsn))
        assert caught.value.code == "conversation_not_active"


def test_outbox_lease_retry_dead_letter_and_dispatch_survive_restart(pg):
    app = _app(pg.dsn)
    _, revision = _requested(app)
    (event_id,) = (key[1] for key in app.repository.snapshot().outbox)

    def publisher(servant, attempts=2):
        repository = _repository(pg.dsn)
        return OutboxPublisher(repository, ServantDispatchPublisher(repository, servant, LocalEventBus()), max_attempts=attempts)

    def update(**values):
        def change(state):
            for name, value in values.items():
                setattr(state.outbox[TENANT, event_id], name, value)
        _repository(pg.dsn).atomic(change)

    servant = FakeServant()
    servant.fail_job(revision["id"], "timeout_after_register")
    assert publisher(servant).run_once("worker-1").retried == 1
    stored = _repository(pg.dsn).snapshot().outbox[TENANT, event_id]
    assert (stored.status, stored.attempt_count, stored.last_error_code) == ("retry", 1, "servant_revision_timeout")
    assert publisher(servant).run_once("worker-2").processed == 0  # Not due yet.
    # A worker that died with an expired lease does not strand the row.
    update(next_attempt_at=None, status="leased", lease_owner="dead-worker", lease_until=NOW - timedelta(days=1))
    assert publisher(servant).run_once("worker-2").processed == 1
    state = _repository(pg.dsn).snapshot()
    assert state.outbox[TENANT, event_id].status == "published" and state.revisions[TENANT, revision["id"]].status == "running"
    assert servant.submitted_job_count(revision["id"]) == 1 and publisher(servant).run_once("worker-3").processed == 0

    update(status="dead_letter")
    publisher(servant).redrive(TENANT, event_id, "人工複查")
    assert _repository(pg.dsn).snapshot().outbox[TENANT, event_id].status == "retry"


# ---- concurrency -------------------------------------------------------


def test_parallel_first_writes_commit_once(pg):
    app, envelope = _app(pg.dsn), candidate_validated_envelope()
    apps = [_app(pg.dsn) for _ in range(4)]
    results = _together([lambda local=local: local.consumer.consume(envelope).status for local in apps])
    assert sorted(results) == ["applied"] + ["duplicate"] * 3

    def once(action):
        responses = _together([lambda local=local: action(local) for local in apps])
        assert sorted(response.idempotency_replayed for response in responses) == [False, True, True, True]
        assert all(replace(response, idempotency_replayed=False) == replace(responses[0], idempotency_replayed=False)
                   for response in responses)
        return responses[0].data

    once(_assign)
    conversation = once(_converse)
    revision = once(lambda local: _revise(local, conversation))
    once(lambda local: _callback(local, _callback_body(conversation, revision)))
    # One row each; one audit per accepted event and command; four distinct callback nonces.
    assert _counts(pg) == (1, 1, 1, 1, 2, 5, 4, 1, 4)
    assert app.repository.snapshot().cases[TENANT, CASE_A].version == 5


def test_parallel_commands_with_different_keys_admit_one_version(pg):
    app = _app(pg.dsn)
    app.consumer.consume(candidate_validated_envelope())
    actions = [lambda key=f"assign:race-{n}", who=who: _assign(_app(pg.dsn), key=key, assignee=who).etag
               for n, who in enumerate((ANALYST, ANALYST_2))]
    assert sorted(_together(actions)) == ['"2"', "stale_version"]
    assert _denied(pg) == [("m06.assign_review_case", "stale_version")]


def test_parallel_events_of_one_case_get_distinct_outbox_sequences(pg):
    app = _app(pg.dsn)
    conversation, first = _requested(app)
    revisions = [first] + [_revise(app, conversation, version=n + 4, key=f"revise:more-{n}").data for n in range(3)]
    _together([
        lambda n=n, revision=revision: _callback(_app(pg.dsn), _callback_body(conversation, revision), key=f"callback:race-{n}")
        for n, revision in enumerate(revisions)
    ])
    events = _repository(pg.dsn).snapshot().outbox.values()
    assert sorted(event.sequence_no for event in events) == list(range(1, 9))
    assert {event.aggregate_id for event in events} == {CASE_A}


# ---- webhook nonce -----------------------------------------------------


def _nonce_process(dsn, body, nonce, key):
    try:
        return os.getpid(), _callback(_app(dsn), body, nonce=nonce, key=key).data["status"]
    except ForbiddenError as exc:
        return os.getpid(), exc.code


def test_webhook_nonce_replay_is_rejected_after_restart(pg):
    conversation, revision = _requested(_app(pg.dsn))
    body, nonce = _callback_body(conversation, revision), "nonce-before-restart-01"
    assert _spawn((_nonce_process, pg.dsn, body, nonce, "callback:key-1")) == ["accepted"]
    before = _counts(pg)
    # Neither the original key nor a new one gets past a used nonce.
    assert _spawn(
        (_nonce_process, pg.dsn, body, nonce, "callback:key-1"), (_nonce_process, pg.dsn, body, nonce, "callback:key-2"),
    ) == ["webhook_nonce_replay"] * 2
    assert _counts(pg) == before


def test_parallel_deliveries_of_one_nonce_admit_one(pg):
    conversation, revision = _requested(_app(pg.dsn))
    body = _callback_body(conversation, revision)
    results = _together([
        lambda n=n: _callback(_app(pg.dsn), body, nonce="nonce-in-parallel-01", key=f"callback:race-{n}").data["status"] for n in range(4)
    ])
    assert sorted(results) == ["accepted"] + ["webhook_nonce_replay"] * 3


def test_nonce_stays_recorded_when_the_command_after_it_fails(pg):
    _requested(_app(pg.dsn))
    body = {"event_id": "not-a-uuid"}
    with pytest.raises(ValidationError):
        _callback(_app(pg.dsn), body, nonce="nonce-of-failed-call-1")
    with pytest.raises(ForbiddenError) as caught:
        _callback(_app(pg.dsn), body, nonce="nonce-of-failed-call-1")
    assert caught.value.code == "webhook_nonce_replay"


def test_nonce_is_only_cleared_after_its_retention(pg):
    conversation, revision = _requested(_app(pg.dsn))
    body, old = _callback_body(conversation, revision), "nonce-first-delivery-1"
    _callback(_app(pg.dsn), body, nonce=old)
    edge = NOW + timedelta(seconds=_WEBHOOK_NONCE_TTL_SECONDS)

    def stored():
        return {key[2] for key in _repository(pg.dsn).snapshot().webhook_nonces}

    # Exactly at the retention limit the nonce is still there and still refused.
    _callback(_app(pg.dsn, at=edge), body, nonce="nonce-at-the-limit-001")
    assert stored() == {old, "nonce-at-the-limit-001"}
    with pytest.raises(ForbiddenError) as caught:
        _callback(_app(pg.dsn, at=edge), body, nonce=old)
    assert caught.value.code == "webhook_nonce_replay"
    _callback(_app(pg.dsn, at=edge + timedelta(microseconds=1)), body, nonce="nonce-past-the-limit-1")
    assert stored() == {"nonce-at-the-limit-001", "nonce-past-the-limit-1"}

    # The repository itself refuses to drop one early, or to drop all of them.
    for change in (lambda s: s.webhook_nonces.pop((TENANT, WEBHOOK_KEY_ID, "nonce-at-the-limit-001")), lambda s: s.webhook_nonces.clear()):
        with pytest.raises(AgoraReviewNotPersistable):
            _repository(pg.dsn).atomic(change)
    assert len(stored()) == 2


# ---- rollback and refusal audit ----------------------------------------


@pytest.mark.parametrize("table", ["core.outbox", "core.audit_event"])
def test_failed_audit_or_outbox_write_rolls_everything_back(pg, table):
    app = _app(pg.dsn)
    app.consumer.consume(candidate_validated_envelope())
    _assign(app)
    conversation = _converse(app).data
    # Fires during COMMIT, after every row was written. Sequences survive the
    # rollback, which proves the failure was reached. Refusals may still be audited.
    pg.db.execute(sql.SQL("""
        CREATE SEQUENCE review.fault_reached;
        GRANT USAGE ON SEQUENCE review.fault_reached TO longhao_m06;
        CREATE FUNCTION review.fail_commit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF to_jsonb(NEW)->>'outcome' = 'denied' THEN RETURN NULL; END IF;
            PERFORM nextval('review.fault_reached');
            RAISE EXCEPTION 'injected commit failure';
        END $$;
        CREATE CONSTRAINT TRIGGER fail_commit AFTER INSERT ON {}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION review.fail_commit();
    """).format(sql.Identifier(*table.split("."))))
    toggle = sql.SQL("ALTER TABLE {} {} TRIGGER fail_commit")

    def fails(action, reached):
        before, state = _counts(pg), app.repository.snapshot()
        with pytest.raises(AgoraReviewPersistenceUnavailable) as caught:
            action()
        assert "injected" not in str(caught.value) and caught.value.__cause__ is None
        assert pg.db.execute("SELECT last_value FROM review.fault_reached").fetchone() == (reached,)
        after = app.repository.snapshot()
        assert replace(after, webhook_nonces=state.webhook_nonces) == state
        # The refusal is a separate transaction, and it is the only new audit row.
        assert _counts(pg)[:8] == (*before[:5], before[5] + 1, *before[6:8])

    fails(lambda: _revise(app, conversation), 1)
    pg.db.execute(toggle.format(sql.Identifier(*table.split(".")), sql.SQL("DISABLE")))
    revision = _revise(app, conversation)
    assert revision.idempotency_replayed is False  # The rolled back key was never consumed.
    pg.db.execute(toggle.format(sql.Identifier(*table.split(".")), sql.SQL("ENABLE")))
    body = _callback_body(conversation, revision.data)
    fails(lambda: _callback(app, body), 2)
    pg.db.execute(toggle.format(sql.Identifier(*table.split(".")), sql.SQL("DISABLE")))
    assert _callback(app, body).data["status"] == "accepted"
    assert _denied(pg) == [(f"m06.{name}", "review_persistence_unavailable") for name in (
        "request_servant_revision", "receive_servant_revision")]


def test_refused_commands_leave_an_independent_audit_and_no_business_change(pg):
    app = _app(pg.dsn)
    conversation, revision = _requested(app)
    state, before = app.repository.snapshot(), _counts(pg)
    with pytest.raises(ForbiddenError):
        _revise(app, conversation, version=4, key="revise:other", actor=_actor("analyst", ANALYST_2))
    app.servant.fail_conversation("converse:denied", "denied")
    with pytest.raises(ForbiddenError):
        _converse(app, version=4, key="converse:denied")

    def broken(state):
        state.cases[TENANT, CASE_A].status = "closed"
        state.audit_events.clear()
        raise ConflictError("refused", code="synthetic")

    with pytest.raises(ConflictError):
        app.repository.atomic(broken)
    assert _repository(pg.dsn).snapshot() == state
    assert _counts(pg) == (*before[:5], before[5] + 2, *before[6:])
    assert _denied(pg) == [
        ("m06.request_servant_revision", "not_assigned_reviewer"),
        ("m06.open_servant_conversation", "servant_conversation_denied"),
    ]
    # A quarantined callback is a recorded outcome, audited once as rejected.
    foreign = _callback_body(conversation, revision, conversation_ref={"system": "agora", "external_id": "x", "kind": "servant_conversation"})
    assert _callback(app, foreign).data["status"] == "quarantined"
    assert _denied(pg)[2:] == [("m06.receive_servant_revision", "revision_scope_violation")]


def test_conversation_call_runs_outside_the_transaction_and_is_revalidated(pg):
    app = _app(pg.dsn)
    app.consumer.consume(candidate_validated_envelope())
    _assign(app)
    opened, before = app.servant.open_conversation, _counts(pg)

    def reassigned_meanwhile(key, payload):
        # Takes the same tenant lock, so it would time out if the caller still held it.
        _assign(_app(pg.dsn), version=2, key="assign:meanwhile", assignee=ANALYST)
        return opened(key, payload)

    app.servant.open_conversation = reassigned_meanwhile
    with pytest.raises(StaleVersionError):
        _converse(app)
    assert _counts(pg)[:2] == before[:2] and _denied(pg) == [("m06.open_servant_conversation", "stale_version")]
    app.servant.open_conversation = opened
    assert _converse(app, version=3).status == 201


# ---- values the schema cannot hold -------------------------------------


def test_unmappable_state_is_refused_and_rolled_back(pg):
    app = _app(pg.dsn)
    conversation, revision = _requested(app)
    before, state = _counts(pg), app.repository.snapshot()
    case_key, revision_key = (TENANT, CASE_A), (TENANT, revision["id"])

    def dropped_field(s):
        s.cases[case_key].content_sha256 = "f" * 64
        s.cases[case_key].version += 1

    def skipped_version(s):
        s.cases[case_key].priority = "urgent"
        s.cases[case_key].version += 2

    def rewritten_request(s):
        s.revisions[revision_key].instructions = "改寫"
        s.revisions[revision_key].version += 1

    def deleted_case(s):
        s.cases.clear()

    def deleted_event(s):
        s.outbox.clear()

    def receipt_error(s):
        receipt = next(iter(s.idempotency.values()))
        s.idempotency[TENANT, ANALYST, receipt.operation, "error:key"] = replace(receipt, key="error:key", error=ConflictError("x"))

    def rewritten_receipt(s):
        next(iter(s.idempotency.values())).response_status = 500

    def foreign_model(s):
        s.automation_runs[TENANT, str(uuid4())] = object()

    def naive_time(s):
        s.cases[case_key].updated_at = NOW.replace(tzinfo=None) + timedelta(hours=1)
        s.cases[case_key].version += 1

    for change in (dropped_field, skipped_version, rewritten_request, deleted_case, deleted_event, receipt_error,
                   rewritten_receipt, foreign_model, naive_time):
        with pytest.raises(AgoraReviewNotPersistable):
            app.repository.atomic(change)
        assert _counts(pg) == before and app.repository.snapshot() == state, change.__name__


def test_database_refuses_to_rewrite_review_evidence(pg):
    app = _app(pg.dsn)
    conversation, revision = _requested(app)
    _callback(app, _callback_body(conversation, revision))
    with _m06(pg.dsn, TENANT) as db:
        for statement in (
            "UPDATE review.case_file SET content_sha256=repeat('f', 64)", "UPDATE review.conversation SET purpose='review'",
            "UPDATE review.revision_request SET instructions='x'", "UPDATE review.revision_result SET diff_summary='[]'",
            "UPDATE review.candidate_projection SET validation_result='x'", "UPDATE review.event_receipt SET payload_sha256=repeat('f', 64)",
        ):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(statement)
        for statement in ("UPDATE review.command_response SET response='{}'", "DELETE FROM review.revision_result",
                          "UPDATE review.webhook_nonce SET seen_at=now()", "SELECT * FROM core.audit_event"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(statement)


def test_missing_upstream_rows_and_unstorable_text_are_not_reported_as_an_outage(pg):
    app = _app(pg.dsn)
    conversation, revision = _requested(app)
    state = app.repository.snapshot()
    unknown = _callback_body(conversation, revision, transcript_snapshot_asset_id=str(uuid4()))
    with pytest.raises(ConflictError) as caught:
        _callback(app, unknown)
    assert (caught.value.code, caught.value.retryable) == ("review_evidence_rejected", False)
    with pytest.raises(ValidationError) as caught:
        _revise(app, conversation, version=4, key="revise:nul", instructions="a\x00b")
    assert caught.value.code == "review_value_not_storable"
    assert replace(app.repository.snapshot(), webhook_nonces={}) == state
    assert [reason for _, reason in _denied(pg)] == ["review_evidence_rejected", "review_value_not_storable"]


def test_rows_from_before_the_proposal_are_refused_not_guessed(pg):
    pg.db.execute(
        "INSERT INTO review.case_file(tenant_id, id, candidate_id, priority) VALUES (%s, %s, %s, 'normal')", (TENANT, CASE_A, CANDIDATE_A),
    )
    with pytest.raises(AgoraReviewNotPersistable):
        _repository(pg.dsn).snapshot()
    assert _repository(pg.dsn, OTHER_TENANT).snapshot() == StoreState()


def test_outbox_key_reused_by_another_analyst_is_a_conflict(pg):
    app, other = _app(pg.dsn), _actor("analyst", ANALYST_2)
    _requested(app)
    app.consumer.consume(candidate_validated_envelope(CANDIDATE_B, CASE_B))
    _assign(app, key="assign:key-2", assignee=ANALYST_2, case=CASE_B)
    conversation = _converse(app, key="converse:key-2", actor=other, case=CASE_B, candidate=CANDIDATE_B).data
    body = {"conversation_id": conversation["id"], "base_artifact_ref": artifact_ref(CANDIDATE_B), "base_content_sha256": "a" * 64,
            "instructions": "補充", "required_evidence_refs": [], "requested_output": "revised_report"}
    request = lambda key: app.service.request_servant_revision(other, CASE_B, body, expected_version=3, idempotency_key=key)  # noqa: E731
    with pytest.raises(ConflictError) as caught:
        request("revise:key-1")
    assert caught.value.code == "outbox_idempotency_conflict"
    assert request("revise:key-2").status == 202


# ---- isolation ---------------------------------------------------------


def test_cross_tenant_access_is_refused_by_service_repository_and_rls(pg):
    app, other = _app(pg.dsn), _app(pg.dsn, OTHER_TENANT)
    conversation, revision = _requested(app)
    body = _callback_body(conversation, revision)
    _callback(app, body)
    drafts = AgoraDraftAutomationService(app.repository, LocalDraftAssistant())
    drafts.record_review(ME, drafts.draft_revision(ME, CASE_A, [], []).id, action="rejected", reason_code="unused")
    state, before = app.repository.snapshot(), _counts(pg)
    foreign_analyst, foreign_boss = _actor("analyst", ANALYST, OTHER_TENANT), _actor("research_supervisor", SUPERVISOR, OTHER_TENANT)
    assert other.repository.snapshot() == StoreState()
    for service in (app.service, other.service):
        with pytest.raises(NotFoundError):
            service.get_review_case(foreign_analyst, CASE_A)
    with pytest.raises(NotFoundError):
        _assign(other, version=5, key="assign:foreign", actor=foreign_boss)
    # A repository bound to one tenant never writes for another, even its audit or nonce.
    for action in (
        lambda: _assign(app, version=5, key="assign:foreign", actor=foreign_boss),
        lambda: app.service.list_review_cases(foreign_analyst),
        lambda: _callback(app, body, actor=_actor("servant_adapter", SERVANT_ACTOR, OTHER_TENANT, "service")),
        lambda: other.consumer.consume(candidate_validated_envelope()),
        lambda: AgoraDraftAutomationService(other.repository, LocalDraftAssistant()).draft_revision(ME, CASE_A, [], []),
    ):
        with pytest.raises(ForbiddenError) as caught:
            action()
        assert caught.value.code == "tenant_scope_mismatch"
    assert app.repository.snapshot() == state
    assert _counts(pg) == (*before[:5], before[5] + 1, *before[6:])  # The other tenant's own refused command.

    # No WHERE tenant_id here: exercise the policies independently of Python filters.
    tables = [f"review.{name}" for name in (*NEW_TABLES, "case_file", "conversation", "revision_request", "revision_result")]
    for tenant, visible in ((OTHER_TENANT, False), (TENANT, True)):
        with _m06(pg.dsn, tenant) as db:
            for table in (*tables, "core.outbox", "core.idempotency_record"):
                count = db.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(*table.split(".")))).fetchone()[0]
                assert (count > 0) is visible, table
    with _m06(pg.dsn, OTHER_TENANT) as db:
        assert db.execute("UPDATE review.case_file SET status='closed'").rowcount == 0
        assert db.execute("DELETE FROM review.webhook_nonce").rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("INSERT INTO review.webhook_nonce VALUES (%s, 'key', 'nonce', now())", (TENANT,))


def test_same_flow_in_two_tenants_stays_separate(pg):
    _requested(_app(pg.dsn))
    app, boss = _app(pg.dsn, OTHER_TENANT), _actor("research_supervisor", SUPERVISOR, OTHER_TENANT)
    app.consumer.consume(candidate_validated_envelope(tenant=OTHER_TENANT))
    assert _assign(app, actor=boss).idempotency_replayed is False  # Same key, actor and case ids as the first tenant.
    assert _converse(app, actor=_actor("analyst", ANALYST, OTHER_TENANT)).status == 201
    assert {key[0] for key in app.repository.snapshot().cases} == {OTHER_TENANT}
    assert _repository(pg.dsn).snapshot().cases[TENANT, CASE_A].version == 4


def test_snapshot_does_not_mix_commits_between_tables(pg, monkeypatch):
    app = _app(pg.dsn)
    conversation, _ = _requested(app)
    writer, execute, done = _app(pg.dsn), psycopg.Connection.execute, []

    def interleave(connection, query, *args, **kwargs):
        cursor = execute(connection, query, *args, **kwargs)
        text = query.as_string(connection) if isinstance(query, sql.Composable) else str(query)
        if 'FROM "review"."case_file" WHERE' in text and not done:
            done.append(True)
            _revise(writer, conversation, version=4, key="revise:interleaved")
        return cursor

    monkeypatch.setattr(psycopg.Connection, "execute", interleave)
    before, after = app.repository.snapshot(), app.repository.snapshot()
    assert done and [(s.cases[TENANT, CASE_A].version, len(s.revisions), len(s.outbox)) for s in (before, after)] == [(4, 1, 1), (5, 2, 2)]
