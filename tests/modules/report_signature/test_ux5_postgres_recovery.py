"""Real migrations + proposals in a disposable Unix socket cluster. No environment DSNs."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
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
    ADAPTER_ACTOR, ANALYST, ANALYST_B, CANDIDATE_ID, CHECKLIST_ASSET_ID, CREDENTIAL_ID, EVIDENCE_ASSET_ID, NOW,
    OTHER_CANDIDATE_ID, OTHER_TENANT, REPORT_ASSET_ID, REPORT_CONTENT_SHA256, REVIEW_CASE_ID, REVIEWER_COMPLIANCE,
    REVIEWER_PRO, REVOCATION_EVIDENCE_ASSET_ID, SIGNED_ASSET_ID, SIGNED_FILE_SHA256, SIGNER, SUPERVISOR, TENANT,
    VERIFICATION_ASSET_ID, callback_body, channel_text, freeze_body, incoming, report_create_body,
    report_version_body, review_body, signature_request_body,
)
from modules.report_signature.automation import LocalDraftAssistant, ReportDraftAssistService
from modules.report_signature.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, DomainError, ForbiddenError, IdempotencyReceipt,
    NotFoundError, StaleVersionError, canonical_hash, utc_now, wire_time,
)
from modules.report_signature.ports import (
    FakeCandidateLineage, FakeQualificationRegistry, FakeReviewCaseDirectory, QualifiedCredential,
    SignatureSessionHandle,
)
from modules.report_signature.postgres_repository import PostgresReportSignatureRepository, _comparable
from modules.report_signature.repository import InMemoryRepository
from modules.report_signature.service import ReportSignatureService, _CommandReceipt
from workers.tasks.report_signature.consumer import M07EventConsumer
from workers.tasks.report_signature.tasks import LocalEventBus, OutboxPublisher, SignatureExpiryReconciler

ROOT = Path(__file__).resolve().parents[3]
DB = ROOT / "database"
PROPOSALS = [
    DB / "proposals/M07/001_report_signature.sql",
    DB / "proposals/ux-v5/research/report-signature-persistence.sql",
]
# The worker modules' fixed service identities; audit rows need real actors.
SYSTEM_ACTORS = ["00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"]
HUMANS = [ANALYST, ANALYST_B, REVIEWER_PRO, REVIEWER_COMPLIANCE, SIGNER, SUPERVISOR]
NEW_TABLES = {
    "superseded_candidate", "draft_assist_run", "consumer_receipt", "command_response", "signature_request_origin",
}


# ---- disposable cluster ----------------------------------------------------


@contextmanager
def _cluster():
    # Same isolated fixture mode as tests/modules/decision/test_ux5_postgres_recovery.py.
    with TemporaryDirectory(prefix="m07-") as root:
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


def _seed(db, tenant):
    """The M05/M06/M14 rows the baseline foreign keys of report.* point at."""
    policy = str(uuid4())
    db.execute("INSERT INTO core.tenant(id, code) VALUES (%s, %s)", (tenant, tenant))
    for actor in [*HUMANS, ADAPTER_ACTOR, *SYSTEM_ACTORS]:
        db.execute(
            "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) "
            "VALUES (%s, %s, %s, %s, 'synthetic')",
            (tenant, actor, actor, "human" if actor in HUMANS else "service"),
        )
    db.execute(
        "INSERT INTO core.retention_policy(tenant_id, id, policy_code, policy_version, trigger_event) "
        "VALUES (%s, %s, 'SYNTHETIC', 1, 'controlled_event')", (tenant, policy),
    )
    db.execute(
        "INSERT INTO core.staff_credential(tenant_id, id, actor_id, credential_type, verification_ref, valid_from) "
        "VALUES (%s, %s, %s, 'analyst', 'synthetic://qualification', '2026-01-01T00:00:00Z')",
        (tenant, CREDENTIAL_ID, SIGNER),
    )
    digests = {REPORT_ASSET_ID: REPORT_CONTENT_SHA256, SIGNED_ASSET_ID: SIGNED_FILE_SHA256}
    for asset in (REPORT_ASSET_ID, EVIDENCE_ASSET_ID, CHECKLIST_ASSET_ID, SIGNED_ASSET_ID, VERIFICATION_ASSET_ID,
                  REVOCATION_EVIDENCE_ASSET_ID):
        _put_asset(db, tenant, asset, digests.get(asset, "a" * 64))
    for candidate in (CANDIDATE_ID, OTHER_CANDIDATE_ID):
        db.execute(
            "INSERT INTO research.candidate(tenant_id, id, producer, external_candidate_id, external_version, origin, "
            "artifact_ref, content_sha256, snapshot_asset_id, source_occurred_at, received_at, lineage) "
            "VALUES (%s, %s, 'synthetic', %s, 1, 'analyst_requested', 'synthetic://candidate', %s, %s, now(), now(), '{}')",
            (tenant, candidate, candidate, "a" * 64, EVIDENCE_ASSET_ID),
        )
    db.execute(
        "INSERT INTO review.case_file(tenant_id, id, candidate_id, priority) VALUES (%s, %s, %s, 'normal')",
        (tenant, REVIEW_CASE_ID, CANDIDATE_ID),
    )


def _put_asset(db, tenant, asset, digest):
    db.execute(
        "INSERT INTO core.object_asset(tenant_id, id, storage_key, object_version, sha256, byte_length, media_type, "
        "classification, key_ref, retention_policy_id) SELECT %s, %s, %s, 'v1', %s, 1, 'application/json', 'internal', "
        "'synthetic-not-a-key', id FROM core.retention_policy WHERE tenant_id=%s",
        (tenant, asset, f"synthetic/{asset}", digest, tenant),
    )


@pytest.fixture(scope="module")
def cluster():
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for path in [*sorted((DB / "migrations").glob("*.sql")), *PROPOSALS]:
                db.execute(path.read_text())
            db.execute("CREATE ROLE fixture_m07 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m07")
            db.execute("CREATE ROLE wrong_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m08")
            for tenant in (TENANT, OTHER_TENANT):
                _seed(db, tenant)
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "m07_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(db=db, dsn=make_conninfo(uri, user="fixture_m07", dbname=name))


# ---- synthetic collaborators; only the repository is under test -------------


class _Clock:
    """Strictly increasing, inside the synthetic report's validity window."""

    def __init__(self, offset: int = 0) -> None:
        self.value = NOW + timedelta(seconds=offset)

    def __call__(self) -> datetime:
        self.value += timedelta(microseconds=1001)
        return self.value


class _Assets:
    """Stands in for M14 but stores rows as longhao_m07, so the real foreign keys resolve."""

    is_fake = True

    def __init__(self, dsn, tenant):
        self.dsn, self.tenant = dsn, tenant

    @contextmanager
    def _db(self):
        with psycopg.connect(self.dsn) as db:
            db.execute("SET LOCAL ROLE longhao_m07")
            db.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            yield db

    def sha256_of(self, tenant_id, asset_id):
        with self._db() as db:
            row = db.execute("SELECT sha256 FROM core.object_asset WHERE tenant_id=%s AND id=%s", (tenant_id, asset_id)).fetchone()
        return row and row[0]

    def exists(self, tenant_id, asset_id):
        return self.sha256_of(tenant_id, asset_id) is not None

    def write(self, tenant_id, payload):
        asset, digest = str(uuid4()), canonical_hash(payload)
        with self._db() as db:
            _put_asset(db, tenant_id, asset, digest)
        return asset, digest


class _Provider:
    is_fake = True

    def __init__(self, *, ttl=timedelta(hours=1), barrier=None, status="pending"):
        self.opened, self.ttl, self.barrier, self.status = [], ttl, barrier, status

    def create_session(self, *, report_version_id, bundle_sha256, signer_subject_ref):
        reference = f"synthetic-session-{uuid4()}"
        self.opened.append(reference)
        if self.barrier:
            self.barrier.wait(timeout=10)
        return SignatureSessionHandle(
            "synthetic-signature-provider", reference, f"https://signature-provider.invalid/{reference}", utc_now() + self.ttl,
        )

    def lookup(self, provider_transaction_id):
        return self.status


def _repository(dsn, tenant=TENANT):
    return PostgresReportSignatureRepository(dsn, tenant, receipt_retention=timedelta(days=7))


class _Desk:
    """One fresh process' worth of M07: new repository, new service, new provider client."""

    def __init__(self, dsn, tenant=TENANT, *, offset=0, provider=None, repository=None):
        self.repository = repository or _repository(dsn, tenant)
        self.provider = provider or _Provider()
        self.clock = _Clock(offset)
        qualifications, cases, candidates = FakeQualificationRegistry(), FakeReviewCaseDirectory(), FakeCandidateLineage()
        qualifications.register(tenant, SIGNER, CREDENTIAL_ID, QualifiedCredential(
            CREDENTIAL_ID, SIGNER, "analyst_report", datetime(2099, 1, 1, tzinfo=timezone.utc), "subject:signer",
        ))
        cases.add(tenant, REVIEW_CASE_ID)
        candidates.add(tenant, CANDIDATE_ID)
        candidates.add(tenant, OTHER_CANDIDATE_ID)
        self.service = ReportSignatureService(
            self.repository, self.provider, qualifications, _Assets(dsn, tenant), cases, candidates, clock=self.clock,
        )

        def staff(actor, role):
            return ActorContext(tenant, actor, frozenset({role}))

        self.analyst, self.signer = staff(ANALYST, "analyst"), staff(SIGNER, "analyst_signer")
        self.professional = staff(REVIEWER_PRO, "analyst_reviewer")
        self.compliance = staff(REVIEWER_COMPLIANCE, "compliance_reviewer")
        self.supervisor = staff(SUPERVISOR, "compliance_supervisor")
        self.adapter = ActorContext(tenant, ADAPTER_ACTOR, frozenset({"signature_adapter"}), "service")

    def draft(self, prefix="flow"):
        report = self.service.create_report(self.analyst, report_create_body(), idempotency_key=f"{prefix}-report").data
        return self.service.create_report_version(
            self.analyst, report["id"], report_version_body(), expected_version=1, idempotency_key=f"{prefix}-version",
        ).data

    def reviewed(self, prefix="flow"):
        version = self.draft(prefix)
        ids = [
            self.service.record_report_review(
                actor, version["id"], review_body(kind, version), expected_version=number, idempotency_key=f"{prefix}-{kind}",
            ).data["id"]
            for number, (actor, kind) in enumerate([(self.professional, "professional"), (self.compliance, "compliance")], 1)
        ]
        return version, ids

    def freeze(self, version, ids, prefix="flow"):
        return self.service.freeze_report_version(
            self.analyst, version["id"], freeze_body(version, ids), expected_version=3, idempotency_key=f"{prefix}-freeze",
        )

    def frozen(self, prefix="flow"):
        return self.freeze(*self.reviewed(prefix), prefix).data

    def sign(self, version, key="flow-sign-0001", *, expected=4, correlation_id=None):
        return self.service.request_analyst_signature(
            self.signer, version["id"], signature_request_body(version, version["required_review_ids"]),
            expected_version=expected, idempotency_key=key, correlation_id=correlation_id,
        )

    def callback(self, session, version, key="flow-callback", **changes):
        body = {**callback_body(session, version), "signed_at": wire_time(self.clock()), **changes}
        return self.service.receive_analyst_signature(self.adapter, body, idempotency_key=key)

    def revoke(self, signature_id, key="flow-revoke"):
        return self.service.revoke_signature(
            self.supervisor, signature_id,
            {"reason_code": "synthetic_error", "evidence_asset_id": REVOCATION_EVIDENCE_ASSET_ID,
             "effective_at": wire_time(NOW), "notify_recipients": False},
            expected_version=1, idempotency_key=key,
        )


def _counts(pg):
    # Audit is INSERT-only for M07. Observe committed rows via the fixture admin.
    names = ("report.report", "report.report_version", "report.review_decision", "report.signature_request",
             "report.signature", "report.revocation", "core.idempotency_record", "report.command_response", "core.outbox")
    counts = {name: pg.db.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in names}
    counts["audit"] = pg.db.execute("SELECT count(*) FROM core.audit_event WHERE outcome='success'").fetchone()[0]
    return counts


# ---- schema, roles and tenant isolation --------------------------------------


def test_proposal_adds_forced_rls_and_keeps_every_baseline_guard(pg):
    rows = pg.db.execute(
        "SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity, "
        "(SELECT count(*) FROM pg_policies p WHERE p.schemaname='report' AND p.tablename=c.relname AND policyname='tenant_isolation') "
        "FROM pg_class c WHERE relnamespace='report'::regnamespace AND relkind='r'"
    ).fetchall()
    assert NEW_TABLES < {name for name, _, _ in rows}
    assert all(forced and policies == 1 for _, forced, policies in rows)
    triggers = {tuple(row) for row in pg.db.execute(
        "SELECT tgrelid::regclass::text, tgname FROM pg_trigger WHERE NOT tgisinternal AND tgenabled='O'"
    )}
    assert {
        ("report.report_version", "frozen_report_guard"), ("report.signature", "signature_gate"),
        ("report.signature", "signature_requires_outbox"), ("report.signature", "guard_row"),
        ("report.review_decision", "guard_row"), ("report.revocation", "guard_row"),
        ("report.report_version", "fixed_origin"), ("report.signature_request", "fixed_origin"),
    } <= triggers


def test_wrong_role_schema_and_configuration_are_rejected(pg):
    for dsn in (make_conninfo(pg.dsn, user="wrong_module"), pg.db.info.dsn, "", "postgresql://nobody:secret@127.0.0.1:1/none"):
        with pytest.raises(RuntimeError) as caught:
            _repository(dsn)
        assert "secret" not in str(caught.value) and caught.value.__cause__ is None
    for tenant, retention in (("not-a-tenant", timedelta(days=1)), (str(uuid4()), timedelta(days=1)), (TENANT, timedelta())):
        with pytest.raises(RuntimeError):
            PostgresReportSignatureRepository(pg.dsn, tenant, receipt_retention=retention)
    pg.db.execute("ALTER TABLE report.report_version DROP COLUMN research_intake_only")
    with pytest.raises(RuntimeError):
        _repository(pg.dsn)


def test_repository_is_real_and_accepted_by_the_production_guard_dimension(pg):
    repository = _repository(pg.dsn)
    assert repository.is_fake is False
    ports = [SimpleNamespace(is_fake=False)] * 5
    assert ReportSignatureService(repository, *ports, environment="production").repository is repository


def test_revoked_role_or_privilege_fails_closed_without_fallback(pg):
    desk = _Desk(pg.dsn)
    for revoke, grant in [
        ("REVOKE longhao_m07 FROM fixture_m07", "GRANT longhao_m07 TO fixture_m07"),
        ("REVOKE INSERT ON report.signature FROM longhao_m07", "GRANT INSERT ON report.signature TO longhao_m07"),
    ]:
        pg.db.execute(revoke)
        try:
            with pytest.raises(DependencyUnavailableError) as caught:
                desk.service.create_report(desk.analyst, report_create_body(), idempotency_key="revoked-0001")
            assert caught.value.code == "report_persistence_unavailable" and caught.value.retryable
            with pytest.raises(DependencyUnavailableError):
                desk.repository.snapshot()
        finally:
            pg.db.execute(grant)
        assert not any(_counts(pg).values())
    desk.service.create_report(desk.analyst, report_create_body(), idempotency_key="revoked-0001")


def test_tenants_are_isolated_in_repository_and_by_rls(pg):
    ours, theirs = _Desk(pg.dsn), _Desk(pg.dsn, OTHER_TENANT)
    version = ours.frozen("shared")
    foreign = theirs.frozen("shared")
    session, foreign_session = ours.sign(version, "shared-sign").data, theirs.sign(foreign, "shared-sign").data
    assert session["id"] != foreign_session["id"]
    for desk, tenant, own, other in ((ours, TENANT, version, foreign), (theirs, OTHER_TENANT, foreign, version)):
        state = desk.repository.snapshot()
        assert list(state.versions) == [(tenant, own["id"])]
        assert {key[0] for key in [*state.reviews, *state.signature_requests, *state.idempotency, *state.outbox]} == {tenant}
        with pytest.raises(DomainError) as hidden:
            desk.service.get_report_version(desk.analyst, other["id"])
        assert hidden.value.status == 404

    # A context of another tenant neither reads nor writes through this repository.
    before = _counts(pg)
    with pytest.raises(ForbiddenError) as denied:
        ours.service.get_report_version(theirs.analyst, foreign["id"])
    assert denied.value.code == "tenant_mismatch"
    with pytest.raises(ForbiddenError):
        ours.repository.atomic(lambda state: state.superseded_candidates.add((OTHER_TENANT, CANDIDATE_ID)))
    assert _counts(pg) == before

    # No WHERE tenant_id here. Exercise the policies independently of Python filters.
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m07")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))
        for table in ("report", "report_version", "review_decision", "signature_request", "command_response", "signature_request_origin"):
            assert {row[0] for row in db.execute(f"SELECT DISTINCT tenant_id FROM report.{table}")} == {UUID(TENANT)}
        assert db.execute("UPDATE report.report_version SET status='withdrawn' WHERE id=%s", (foreign["id"],)).rowcount == 0
        for table in ("superseded_candidate(tenant_id, candidate_id)", "command_response(tenant_id, receipt_id)"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(f"INSERT INTO report.{table} VALUES (%s, %s)", (OTHER_TENANT, str(uuid4())))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("SELECT 1 FROM core.audit_event")


# ---- restart and unknown outcome ----------------------------------------------


def _process_one(dsn, correlation_id):
    """Create, review (with one resolved rejection), freeze, sign; the callback never arrives."""
    desk = _Desk(dsn)
    draft = desk.draft()
    ids = []
    for number, (actor, kind, decision) in enumerate([
        (desk.professional, "professional", "request_changes"), (desk.professional, "professional", "approve"),
        (desk.compliance, "compliance", "approve"),
    ], 1):
        ids.append(desk.service.record_report_review(
            actor, draft["id"], review_body(kind, draft, decision=decision), expected_version=number,
            idempotency_key=f"flow-review-{number}",
        ).data["id"])
    version = desk.service.freeze_report_version(
        desk.analyst, draft["id"], freeze_body(draft, ids[1:]), expected_version=4, idempotency_key="flow-freeze",
    ).data
    session = desk.sign(version, expected=5, correlation_id=correlation_id)
    return os.getpid(), version, ids, session, _repository(dsn).snapshot()


def _process_two(dsn, version, original):
    """Restarted while the outcome is unknown: recover the original, then settle it once."""
    desk = _Desk(dsn, offset=60)
    restarted = desk.repository.snapshot()
    replay = desk.sign(version, expected=5)
    refused = []
    for key, expected in (("flow-sign-second", 5), ("flow-sign-third", 6)):
        with pytest.raises(DomainError) as caught:
            desk.sign(version, key, expected=expected)
        refused.append(caught.value.code)
    recovery = desk.service.authorize_signature_recovery(
        desk.signer, original.data["id"], report_version_id=version["id"], for_action=True,
    )
    opened = list(desk.provider.opened)
    first = desk.callback(original.data, version)
    again = desk.callback(original.data, version, "flow-callback-again")
    return os.getpid(), restarted, replay, refused, recovery, opened, first.data, again.data


def _process_three(dsn, signature_id):
    desk = _Desk(dsn, offset=120)
    revoked = desk.revoke(signature_id)
    return os.getpid(), revoked, desk.revoke(signature_id)


def test_unknown_signature_is_recovered_across_processes_without_a_second_signature(pg):
    correlation_id = str(uuid4())
    spawn = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(1, mp_context=spawn, max_tasks_per_child=1) as pool:
        one, version, review_ids, original, written = pool.submit(_process_one, pg.dsn, correlation_id).result()
        two, restarted, replay, refused, recovery, opened, first, again = pool.submit(
            _process_two, pg.dsn, version, original).result()
        signed = _repository(pg.dsn).snapshot()
        ((_, signature_id),) = signed.signatures
        three, revoked, revoke_replay = pool.submit(_process_three, pg.dsn, signature_id).result()
    assert len({one, two, three, os.getpid()}) == 4

    # Restart: identical report, version, ordered reviews and the pending request.
    assert restarted == written
    assert [item.id for item in restarted.reviews.values()] == review_ids
    assert [item.decision for item in restarted.reviews.values()] == ["request_changes", "approve", "approve"]
    stored = restarted.versions[TENANT, version["id"]]
    # Requesting the signature moved the status on; the frozen content did not change.
    moved = {"state": "signature_pending", "version": 6, "updated_at": original.data["updated_at"]}
    assert stored.to_api([]) == {**version, "allowed_actions": [], **moved}
    assert stored.required_review_ids == review_ids[1:]
    request = restarted.signature_requests[TENANT, original.data["id"]]
    assert request.to_api([]) == original.data and request.status == "pending"

    # Unknown outcome: the original request comes back and no new session opens.
    assert replay.idempotency_replayed and (replay.data, replay.status, replay.etag) == (original.data, 202, original.etag)
    assert refused == ["stale_version", "report_version_not_ready_to_sign"] and opened == []
    (session,) = recovery
    assert (session.id, session.provider_transaction_id, session.correlation_id, session.status) == (
        original.data["id"], original.data["provider_session_ref"], correlation_id, "pending")
    assert (first["status"], again["status"]) == ("accepted", "duplicate") and first["receipt_id"] == again["receipt_id"]

    # Signed once, against exactly the frozen content.
    signature = signed.signatures[TENANT, signature_id]
    after = signed.versions[TENANT, version["id"]]
    assert (after.status, after.signature_id, after.signed_at, after.signed_file_sha256) == (
        "signed", signature.id, signature.signed_at, SIGNED_FILE_SHA256)
    assert (signature.request_id, signature.content_sha256, signature.bundle_sha256, signature.version) == (
        original.data["id"], version["report_content_sha256"], version["bundle_manifest_sha256"], 1)
    assert after.bundle_manifest == stored.bundle_manifest and after.frozen_at == stored.frozen_at

    # Revocation appends evidence and survives another restart.
    final = _repository(pg.dsn).snapshot()
    (revocation,) = final.revocations.values()
    assert not revoked.idempotency_replayed and revoke_replay.idempotency_replayed
    assert revocation.to_api() == revoked.data == revoke_replay.data and revoked.etag == revoke_replay.etag == '"2"'
    assert final.signatures[TENANT, signature_id] == replace(signature, version=2, updated_at=revocation.created_at)
    assert (TENANT, revocation.publication_withdrawal_event_id) in final.outbox
    counts = _counts(pg)
    assert (counts["report.signature_request"], counts["report.signature"], counts["report.revocation"], counts["core.outbox"]) == (1, 1, 1, 3)


def test_process_local_control_forgets_the_pending_request(pg):
    desk = _Desk(pg.dsn, repository=InMemoryRepository())
    version = desk.frozen()
    session = desk.sign(version).data
    restarted = _Desk(pg.dsn, repository=InMemoryRepository())
    with pytest.raises(NotFoundError):
        restarted.sign(version)
    with pytest.raises(NotFoundError):
        restarted.callback(session, version)


def test_lost_commit_acknowledgement_replays_the_committed_request(pg, monkeypatch):
    desk = _Desk(pg.dsn)
    version = desk.frozen()
    commit, armed = psycopg.Connection.commit, []

    def lose_acknowledgement(connection):
        commit(connection)
        if armed:
            armed.clear()
            raise psycopg.OperationalError("server closed the connection: host=secret")

    monkeypatch.setattr(psycopg.Connection, "commit", lose_acknowledgement)
    run = desk.repository.atomic
    # Arm for the command transaction only, not for the lookups before it.
    monkeypatch.setattr(desk.repository, "atomic", lambda callback: armed.append(1) or run(callback))
    with pytest.raises(DependencyUnavailableError) as unknown:
        desk.sign(version)
    assert unknown.value.code == "report_persistence_unavailable" and "secret" not in str(unknown.value)
    monkeypatch.undo()

    restarted = _Desk(pg.dsn, offset=60)
    replay = restarted.sign(version)
    assert replay.idempotency_replayed and restarted.provider.opened == []
    assert replay.data["provider_session_ref"] == desk.provider.opened[0]
    assert _counts(pg)["report.signature_request"] == 1


@pytest.mark.parametrize("status, expected", [("verified", "manual"), ("pending", "expired")])
def test_expiry_reconciliation_survives_restart(pg, status, expected):
    desk = _Desk(pg.dsn, provider=_Provider(ttl=timedelta(seconds=-1), status=status))
    version = desk.frozen()
    session = desk.sign(version).data
    outcome = SignatureExpiryReconciler(_repository(pg.dsn), desk.provider).run_once("worker-1")
    assert (outcome.manual_review, outcome.expired) == ((1, 0) if expected == "manual" else (0, 1))

    restarted = _Desk(pg.dsn, offset=60)
    state = restarted.repository.snapshot()
    request, stored = state.signature_requests[TENANT, session["id"]], state.versions[TENANT, version["id"]]
    if expected == "manual":
        # The provider knows something we do not: nobody may sign again.
        assert request.status == "pending" and request.manual_review_flagged_at and stored.status == "signature_pending"
        with pytest.raises(ConflictError):
            restarted.sign(version, "sign-again", expected=5)
        assert restarted.callback(session, version).data["status"] == "quarantined"
        assert SignatureExpiryReconciler(_repository(pg.dsn), desk.provider).run_once("worker-2").manual_review == 0
    else:
        assert (request.status, stored.status, stored.version) == ("expired", "ready_to_sign", 6)
        second = restarted.sign(version, "sign-again", expected=6).data
        assert second["id"] != session["id"]
        assert restarted.callback(session, version).data["status"] == "quarantined"
    assert _counts(pg)["report.signature"] == 0


def test_every_state_collection_reads_back_exactly_from_a_new_connection(pg):
    repository = _repository(pg.dsn)

    class Recording:
        is_fake = False
        states = []

        def read(self, callback):
            return repository.read(callback)

        def atomic(self, callback):
            def both(state):
                result = callback(state)
                self.states.append(deepcopy(state))
                return result

            result = repository.atomic(both)
            # What the service produced, not what the repository claims it wrote.
            assert _comparable(_repository(pg.dsn).snapshot()) == _comparable(self.states[-1])
            return result

    desk = _Desk(pg.dsn, repository=Recording())
    version = desk.frozen()
    session = desk.sign(version).data
    desk.callback(session, version)
    ((_, signature_id),) = repository.snapshot().signatures
    desk.revoke(signature_id)
    changed = desk.service.create_report_version(
        desk.analyst, version["report_id"],
        report_version_body(candidate_id=OTHER_CANDIDATE_ID, channels=[channel_text("修訂後的合成文案")], supersedes_version_id=version["id"]),
        expected_version=2, idempotency_key="flow-version-2", research_intake_only=True,
    ).data
    desk.service.create_report_version(
        desk.analyst, version["report_id"],
        {**report_version_body(supersedes_version_id=version["id"]), "decision_scope": {
            "decision_case_id": str(uuid4()), "event_id": str(uuid4()), "event_sha256": "b" * 64, "portfolio_kind": "model",
            "portfolio_ref": "MODEL-SYN-01", "instrument": {"market": "TWSE", "instrument_code": "2330"},
            "data_at": "2026-11-20T00:00:00Z", "decided_at": "2026-11-20T01:00:00Z"}},
        expected_version=3, idempotency_key="flow-version-3",
    )
    ReportDraftAssistService(desk.repository, LocalDraftAssistant()).suggest(
        desk.analyst, REPORT_CONTENT_SHA256, [channel_text("短"), channel_text("長" * 200, "line")], ["synthetic://source"])
    consumer = M07EventConsumer(desk.repository)
    payload = {"candidate_id": OTHER_CANDIDATE_ID, "replacement_candidate_id": CANDIDATE_ID,
               "previous_artifact_sha256": "a" * 64, "replacement_artifact_sha256": "b" * 64}
    event = incoming("research.candidate_superseded", "M05", "research_candidate", OTHER_CANDIDATE_ID, 1, payload)
    assert consumer.consume(event).result_code == "candidate_marked_superseded"
    assert M07EventConsumer(_repository(pg.dsn)).consume(event).status == "duplicate"
    bus = LocalEventBus()
    bus.failure_mode = "timeout"
    assert OutboxPublisher(desk.repository, bus, max_attempts=1).run_once("worker-1").dead_lettered == 3
    OutboxPublisher(desk.repository, bus).redrive(*next(iter(repository.snapshot().outbox)), SUPERVISOR)
    bus.failure_mode = None
    assert OutboxPublisher(desk.repository, bus).run_once("worker-1").processed == 1

    state = repository.snapshot()
    assert state.versions[TENANT, version["id"]].status == "superseded"
    assert state.reports[TENANT, version["report_id"]].current_version_id not in {version["id"], changed["id"]}
    assert state.superseded_candidates == {(TENANT, OTHER_CANDIDATE_ID)}
    assert all(getattr(state, name) for name in vars(state))
    (run,) = state.automation_runs.values()
    assert run.findings and run.status == "untrusted_draft"


def test_superseded_source_still_blocks_after_restart(pg):
    desk = _Desk(pg.dsn)
    version = desk.frozen()
    payload = {"review_case_id": REVIEW_CASE_ID, "revision_id": str(uuid4()), "candidate_id": CANDIDATE_ID,
               "result_content_sha256": "c" * 64, "stale": True}
    consumer = M07EventConsumer(_repository(pg.dsn))
    gap = incoming("review.revision_received", "M06", "review_case", REVIEW_CASE_ID, 1, payload)
    assert consumer.consume(gap).result_code == "review_marked_stale"
    restarted = _Desk(pg.dsn, offset=60)
    with pytest.raises(ConflictError) as blocked:
        restarted.sign(version)
    assert blocked.value.code == "source_candidate_superseded" and restarted.provider.opened == []


# ---- atomicity -----------------------------------------------------------------


def _fail_commits(pg):
    # A deferred trigger runs after the real outbox INSERT, during COMMIT.
    # Sequence advances survive transaction rollback and prove we reached it.
    pg.db.execute("""
        CREATE SEQUENCE report.fault_reached;
        GRANT USAGE ON SEQUENCE report.fault_reached TO longhao_m07;
        CREATE FUNCTION report.fail_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM nextval('report.fault_reached');
            RAISE EXCEPTION 'injected commit failure: secret';
        END $$;
        CREATE CONSTRAINT TRIGGER fail_commit AFTER INSERT ON core.outbox
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION report.fail_outbox();
    """)


@pytest.mark.parametrize("step", ["freeze", "callback", "revoke"])
def test_commit_failure_rolls_back_business_audit_and_outbox(pg, step):
    desk = _Desk(pg.dsn)
    version, ids = desk.reviewed()
    command = lambda: desk.freeze(version, ids)  # noqa: E731
    if step != "freeze":
        version = command().data
        session = desk.sign(version).data
        signed_at = wire_time(desk.clock())
        command = lambda: desk.callback(session, version, signed_at=signed_at)  # noqa: E731
    if step == "revoke":
        command()
        ((_, signature_id),) = desk.repository.snapshot().signatures
        command = lambda: desk.revoke(signature_id)  # noqa: E731
    before, counts = desk.repository.snapshot(), _counts(pg)
    _fail_commits(pg)
    with pytest.raises(DependencyUnavailableError) as caught:
        command()
    assert "secret" not in str(caught.value)
    assert pg.db.execute("SELECT last_value, is_called FROM report.fault_reached").fetchone() == (1, True)
    # Only the service's separate rejection audit remains; nothing of the command does.
    assert _counts(pg) == counts and _repository(pg.dsn).snapshot() == before
    assert pg.db.execute(
        "SELECT redacted_changes->>'reason_code' FROM core.audit_event WHERE outcome='denied'"
    ).fetchall() == [("report_persistence_unavailable",)]

    pg.db.execute("DROP TRIGGER fail_commit ON core.outbox")
    result = command()
    assert not result.idempotency_replayed and command().idempotency_replayed
    after = _counts(pg)
    assert after["core.outbox"] == counts["core.outbox"] + 1 and after["audit"] == counts["audit"] + 1
    assert after["core.idempotency_record"] == after["report.command_response"] == counts["core.idempotency_record"] + 1


def test_callback_exception_discards_every_change(pg):
    desk = _Desk(pg.dsn)
    version = desk.frozen()
    before, counts = desk.repository.snapshot(), _counts(pg)

    def explode(state):
        state.versions[TENANT, version["id"]].status = "withdrawn"
        state.superseded_candidates.add((TENANT, CANDIDATE_ID))
        raise TimeoutError("synthetic collaborator failure")

    with pytest.raises(TimeoutError):
        desk.repository.atomic(explode)
    assert desk.repository.snapshot() == before and _counts(pg) == counts


def test_database_signature_gate_refuses_what_the_registry_missed(pg):
    desk = _Desk(pg.dsn)
    version = desk.frozen()
    session = desk.sign(version).data
    pg.db.execute(
        "INSERT INTO core.credential_revocation(tenant_id, credential_id, revoked_by, revoked_at, reason_code) "
        "VALUES (%s, %s, %s, '2026-06-01T00:00:00Z', 'synthetic')", (TENANT, CREDENTIAL_ID, SUPERVISOR))
    before = desk.repository.snapshot()
    with pytest.raises(ConflictError) as refused:
        desk.callback(session, version)
    assert refused.value.code == "report_persistence_rejected" and not refused.value.retryable
    assert "credential gate" not in str(refused.value)
    assert desk.repository.snapshot() == before and _counts(pg)["report.signature"] == 0


def test_snapshot_does_not_mix_commits_between_tables(pg, monkeypatch):
    desk, writer = _Desk(pg.dsn), _Desk(pg.dsn, offset=60)
    version, ids = desk.reviewed()
    execute, committed = psycopg.Connection.execute, []

    def interleave(connection, query, *args, **kwargs):
        cursor = execute(connection, query, *args, **kwargs)
        if str(query).startswith("SELECT * FROM report.report_version") and not committed:
            committed.append(writer)
            writer.freeze(version, ids)
        return cursor

    monkeypatch.setattr(psycopg.Connection, "execute", interleave)
    before, after = desk.repository.snapshot(), desk.repository.snapshot()
    assert committed == [writer]
    key = (TENANT, version["id"])
    assert (before.versions[key].status, len(before.outbox), len(before.idempotency)) == ("in_review", 0, 4)
    assert (after.versions[key].status, len(after.outbox), len(after.idempotency)) == ("ready_to_sign", 1, 5)


# ---- concurrency ----------------------------------------------------------------


def _race(count, attempt):
    def guarded(index):
        try:
            return attempt(index)
        except DomainError as exc:
            return exc.code

    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(guarded, range(count)))


def test_concurrent_same_key_signature_requests_store_one_request(pg):
    version = _Desk(pg.dsn).frozen()
    # Both callers have passed every precondition before either one commits.
    barrier = Barrier(2)
    desks = [_Desk(pg.dsn, offset=60, provider=_Provider(barrier=barrier)) for _ in range(2)]
    results = _race(2, lambda index: desks[index].sign(version))
    assert results[0].data == results[1].data
    assert sorted(item.idempotency_replayed for item in results) == [False, True]
    counts = _counts(pg)
    assert (counts["report.signature_request"], counts["core.idempotency_record"]) == (1, 6)
    assert _repository(pg.dsn).snapshot().versions[TENANT, version["id"]].version == 5


def test_concurrent_different_keys_store_one_request(pg):
    version = _Desk(pg.dsn).frozen()
    barrier = Barrier(2)
    desks = [_Desk(pg.dsn, offset=60, provider=_Provider(barrier=barrier)) for _ in range(2)]
    results = _race(2, lambda index: desks[index].sign(version, f"parallel-sign-{index}"))
    assert [item for item in results if isinstance(item, str)] == ["stale_version"]
    assert _counts(pg)["report.signature_request"] == 1


def test_concurrent_same_key_freeze_and_mismatched_body(pg):
    version, ids = _Desk(pg.dsn).reviewed()
    barrier = Barrier(2)
    desks = [_Desk(pg.dsn, offset=60) for _ in range(2)]

    def attempt(index):
        barrier.wait(timeout=10)
        return desks[index].freeze(version, ids)

    results = _race(2, attempt)
    assert results[0].data == results[1].data and sorted(item.idempotency_replayed for item in results) == [False, True]
    assert _counts(pg)["core.outbox"] == 1
    with pytest.raises(ConflictError) as mismatch:
        desks[0].freeze(version, list(reversed(ids)))
    assert mismatch.value.code == "idempotency_conflict"


def test_concurrent_callbacks_store_one_signature(pg):
    desk = _Desk(pg.dsn)
    version = desk.frozen()
    session = desk.sign(version).data
    barrier = Barrier(3)
    desks = [_Desk(pg.dsn, offset=60) for _ in range(3)]

    def attempt(index):
        barrier.wait(timeout=10)
        return desks[index].callback(session, version, f"parallel-callback-{index}").data["status"]

    assert sorted(_race(3, attempt)) == ["accepted", "duplicate", "duplicate"]
    counts = _counts(pg)
    assert (counts["report.signature"], counts["core.outbox"]) == (1, 2)


# ---- frozen content and refusals --------------------------------------------------


def test_frozen_signed_and_original_request_rows_cannot_be_rewritten(pg):
    desk = _Desk(pg.dsn)
    version = desk.frozen()
    session = desk.sign(version).data
    frozen = {
        "bundle_manifest": Jsonb({}), "content_sha256": "0" * 64, "bundle_sha256": "0" * 64, "valid_until": "2030-01-01T00:00:00Z",
        "frozen_at": "2026-01-01T00:00:00Z", "required_review_ids": [], "source_artifact_ref": Jsonb({}), "created_by": ANALYST_B,
        "research_intake_only": True, "candidate_id": OTHER_CANDIDATE_ID, "supersedes_version_id": str(uuid4()),
    }
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m07")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))

        def refused(statement, *args):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(statement, args)

        for column, value in frozen.items():
            refused(f"UPDATE report.report_version SET {column}=%s WHERE id=%s", value, version["id"])
        for column, value in {"provider_transaction_id": "other", "bundle_sha256": "0" * 64, "signer_id": ANALYST,
                              "expires_at": "2030-01-01T00:00:00Z"}.items():
            refused(f"UPDATE report.signature_request SET {column}=%s WHERE id=%s", value, session["id"])
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            db.execute("INSERT INTO report.signature_request(tenant_id, report_version_id, signer_id, credential_id, bundle_sha256, "
                       "provider, requested_at, expires_at, service_updated_at) SELECT tenant_id, report_version_id, signer_id, "
                       "credential_id, bundle_sha256, provider, now(), now(), now() FROM report.signature_request")
    desk.callback(session, version)
    ((_, signature_id),) = desk.repository.snapshot().signatures
    desk.revoke(signature_id)
    with psycopg.connect(pg.dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m07")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))
        for statement in (
            "UPDATE report.report_version SET status='ready_to_sign'", "UPDATE report.signature SET signed_at=now()",
            "UPDATE report.revocation SET reason_code='x'", "UPDATE report.review_decision SET decision='approved'",
        ):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(statement)


def _first(items):
    return next(iter(items.values()))


def _set(collection, **values):
    def change(state):
        for name, value in values.items():
            setattr(_first(getattr(state, collection)), name, value)
    return change


def _bump(collection, **values):
    """A caller that follows the version rule but edits something it may not."""
    def change(state):
        item = _first(getattr(state, collection))
        item.version += 1
        for name, value in values.items():
            setattr(item, name, value)
    return change


@pytest.mark.parametrize("change", [
    pytest.param(_bump("versions", report_content_sha256="0" * 64), id="frozen-content"),
    pytest.param(_bump("versions", channel_texts=[]), id="frozen-client-text"),
    pytest.param(_bump("versions", created_by=ANALYST_B), id="frozen-author"),
    pytest.param(_bump("versions", signature_id=str(uuid4())), id="signature-without-evidence"),
    pytest.param(_set("versions", status="withdrawn"), id="no-version-step"),
    pytest.param(_bump("reports", title="改寫"), id="report-title"),
    pytest.param(_bump("reports", current_version_id=None), id="current-version"),
    pytest.param(_bump("signature_requests", provider_transaction_id="other"), id="provider-session"),
    pytest.param(_bump("signature_requests", manual_review_flagged_at=datetime(2026, 12, 1)), id="naive-time"),
    pytest.param(_bump("reviews", decision="reject"), id="review-rewrite"),
    pytest.param(lambda state: state.reviews.clear(), id="deleted-reviews"),
    pytest.param(lambda state: state.superseded_candidates.add((TENANT, str(uuid4()).upper())), id="identifier-spelling"),
    pytest.param(lambda state: state.automation_runs.update({(TENANT, "x"): object()}), id="unknown-run-type"),
    pytest.param(lambda state: state.audit_events.clear(), id="audit-history"),
    pytest.param(lambda state: state.idempotency.update({(TENANT, ANALYST, "create_report", "plain-0001"): IdempotencyReceipt(
        TENANT, ANALYST, "create_report", "plain-0001", "a" * 64, 200, {}, None, NOW)}), id="receipt-without-target"),
])
def test_state_that_cannot_be_stored_exactly_is_refused(pg, change):
    desk = _Desk(pg.dsn)
    desk.sign(desk.frozen())
    before, counts = desk.repository.snapshot(), _counts(pg)
    with pytest.raises(ConflictError) as refused:
        desk.repository.atomic(change)
    assert refused.value.code == "report_state_not_storable"
    assert desk.repository.snapshot() == before and _counts(pg) == counts


def test_private_responses_stay_out_of_the_shared_ledger_and_errors_replay(pg):
    desk = _Desk(pg.dsn)
    version = desk.draft()
    rows = pg.db.execute("SELECT redacted_response FROM core.idempotency_record").fetchall()
    assert len(rows) == 2 and all(set(row[0]) == {"aggregate_id", "aggregate_version"} for row in rows)
    failure = StaleVersionError("resource version has changed", current_version=7)
    key = (TENANT, ANALYST, "freeze_report_version", "stored-error")
    desk.repository.atomic(lambda state: state.idempotency.update({key: _CommandReceipt(
        TENANT, ANALYST, "freeze_report_version", "stored-error", "a" * 64, 412, None, failure, NOW, 2, aggregate_id=version["id"])}))
    stored = _repository(pg.dsn).snapshot().idempotency[key].error
    assert type(stored) is StaleVersionError and vars(stored) == vars(failure)


def test_audit_outcome_and_unresolvable_reference_are_recorded(pg):
    desk = _Desk(pg.dsn)
    session = desk.sign(desk.frozen()).data
    assert desk.service.authorize_signature_recovery(desk.compliance, "not-a-uuid") == []
    rows = pg.db.execute(
        "SELECT action, outcome, resource_id::text = id::text, redacted_changes->>'aggregate_id' FROM core.audit_event "
        "WHERE action IN ('m07.recover_signature', 'm07.request_analyst_signature')").fetchall()
    assert sorted(rows) == [
        ("m07.recover_signature", "denied", True, "not-a-uuid"),
        ("m07.request_analyst_signature", "success", False, session["id"]),
    ]
