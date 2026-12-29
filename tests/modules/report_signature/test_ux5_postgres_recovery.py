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
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError, Principal
from modules.report_signature import plugin
from modules.report_signature.automation import LocalDraftAssistant, ReportDraftAssistService
from modules.report_signature.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, DomainError, ForbiddenError, IdempotencyReceipt,
    NotFoundError, StaleVersionError, canonical_hash, utc_now, wire_time,
)
from modules.report_signature.ports import (
    FakeCandidateLineage, FakeObjectAssetStore, FakeQualificationRegistry, FakeReviewCaseDirectory,
    FakeSignatureProvider, QualifiedCredential, SignatureSessionHandle,
)
from modules.report_signature.postgres_repository import PostgresReportSignatureRepository, _comparable
from modules.report_signature.repository import InMemoryRepository
from modules.report_signature.signing import SigningBatchChanged, SigningDesk
from modules.report_signature.service import ReportSignatureService, _CommandReceipt
from workers.tasks.report_signature import tasks as m07_tasks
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

    def create_session(self, *, report_version_id, bundle_sha256, signer_subject_ref, signature_request_id=None):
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


def test_batch_and_original_query_survive_a_restart(pg):
    """UC-07-B and UC-07-D: the frozen list and every query answer are read back by a new process."""
    desk = _Desk(pg.dsn)
    first, second = desk.frozen("batch-a"), desk.frozen("batch-b")
    items = [{name: row[name] for name in ("version", "report_content_sha256", "bundle_manifest_sha256", "required_review_ids")}
             | {"report_version_id": row["id"]} for row in (first, second)]
    body = {"items": items, "exclusions": [], "credential_id": CREDENTIAL_ID, "signing_intent_confirmed": True}
    changed = {**body, "items": [items[0], {**items[1], "bundle_manifest_sha256": "f" * 64}]}
    with pytest.raises(SigningBatchChanged) as refused:
        SigningDesk(desk.service).request_batch(desk.signer, changed, idempotency_key="batch-changed")
    assert [row["report_version_id"] for row in refused.value.items] == [second["id"]] and desk.provider.opened == []
    sent = SigningDesk(desk.service).request_batch(desk.signer, body, idempotency_key="batch-0001")
    assert [row["state"] for row in sent.data["items"]] == ["waiting", "waiting"] and len(desk.provider.opened) == 2

    later = _Desk(pg.dsn, offset=60)
    restarted = SigningDesk(later.service)
    assert restarted.batch_by_key(later.signer, "batch-0001") == sent.data
    replay = restarted.request_batch(later.signer, body, idempotency_key="batch-0001")
    assert replay.idempotency_replayed and replay.data == sent.data and later.provider.opened == []
    with pytest.raises(DomainError) as hidden:
        restarted.batch(ActorContext(TENANT, ANALYST, frozenset({"analyst_signer"})), sent.data["id"])
    assert hidden.value.status == 404

    # The first is parked as unknown. The provider's answer is recorded once and lets its own evidence settle it.
    session = next(row for row in later.repository.snapshot().signature_requests.values() if row.report_version_id == first["id"])
    later.service._flag_unknown_signature_request(later.signer, session.id, str(uuid4()), "synthetic_lost_answer")
    assert later.repository.snapshot().signature_requests[TENANT, session.id].manual_review_flagged_at is not None
    later.provider.status = "verified"
    asked = restarted.query_original(later.signer, first["id"], session.id, idempotency_key="query-0001")
    assert asked.data["result"] == "established"
    third = _Desk(pg.dsn, offset=120)
    again = SigningDesk(third.service).query_original(third.signer, first["id"], session.id, idempotency_key="query-0001")
    assert again.idempotency_replayed and again.data == asked.data
    status = SigningDesk(third.service).signature_status(third.signer, first["id"])
    assert status["state"] == "established" and [row["kind"] for row in status["attempts"][0]["receipts"]] == ["query"]
    wire = {"id": session.id, "provider_session_ref": session.provider_transaction_id}
    assert third.callback(wire, first).data["status"] == "accepted"

    # The second did not happen. Only then can it be sent again, and the first is untouched.
    second_id = next(row.id for row in third.repository.snapshot().signature_requests.values() if row.report_version_id == second["id"])
    third.provider.status = "failed"
    assert SigningDesk(third.service).query_original(third.signer, second["id"], second_id, idempotency_key="query-0002").data["result"] == "failed"
    final = SigningDesk(_Desk(pg.dsn, offset=180).service)
    assert [row["state"] for row in final.batch(third.signer, sent.data["id"])["items"]] == ["verified", "failed"]
    replay = final.request_batch(third.signer, body, idempotency_key="batch-0001")
    assert replay.idempotency_replayed and replay.data == sent.data
    counts = _counts(pg)
    assert (counts["report.signature_request"], counts["report.signature"]) == (2, 1)


def test_batch_items_keep_their_own_request_after_a_restart(pg):
    """UC-07-D: a standalone request sent in between is never read back as part of the batch, an unanswered one is."""
    desk = _Desk(pg.dsn)
    first, second, third = (desk.frozen(f"own-{name}") for name in "abc")
    items = [{name: row[name] for name in ("version", "report_content_sha256", "bundle_manifest_sha256", "required_review_ids")}
             | {"report_version_id": row["id"]} for row in (first, second, third)]
    body = {"items": items, "exclusions": [], "credential_id": CREDENTIAL_ID, "signing_intent_confirmed": True}
    other, create, calls = _Desk(pg.dsn, offset=30), desk.provider.create_session, []

    def create_session(**fields):
        calls.append(fields["signature_request_id"])
        if len(calls) == 1:
            other.sign(second, "own-standalone-001")
        else:
            raise DependencyUnavailableError("synthetic timeout")
        return create(**fields)

    desk.provider.create_session = create_session
    sent = SigningDesk(desk.service).request_batch(desk.signer, body, idempotency_key="own-batch-0001")
    expected = ["waiting", "not_sent", "unknown"]
    assert [row["state"] for row in sent.data["items"]] == expected and len(calls) == 2

    later = _Desk(pg.dsn, offset=60)
    restarted = SigningDesk(later.service)
    assert restarted.batch(later.signer, sent.data["id"]) == sent.data
    assert restarted.request_batch(later.signer, body, idempotency_key="own-batch-0001").data == sent.data and later.provider.opened == []
    stored = {str(row[0]): str(row[1]) for row in pg.db.execute("SELECT report_version_id, id FROM report.signature_request")}
    assert [stored[row["id"]] for row in (first, third)] == calls and stored[second["id"]] not in calls
    keys = {row[0] for row in pg.db.execute(
        "SELECT idempotency_key FROM core.idempotency_record WHERE operation='request_analyst_signature'")}
    assert keys == {"own-standalone-001", f"{sent.data['id']}.1", f"{sent.data['id']}.3"}  # Third records the timeout.


def test_contradictory_query_and_quarantined_mismatch_survive_restart(pg):
    """UC-07-B-E01: contradictory provider receipts and quarantined callbacks stay isolated in PG."""
    desk = _Desk(pg.dsn)
    first, second = desk.frozen("contra-a"), desk.frozen("contra-b")
    req1 = desk.sign(first, "contra-sign-1").data
    desk.provider.status = "verified"
    assert SigningDesk(desk.service).query_original(desk.signer, first["id"], req1["id"], idempotency_key="contra-q1").data["result"] == "established"

    restarted = _Desk(pg.dsn, offset=60, provider=_Provider(status="failed"))
    conflict = SigningDesk(restarted.service).query_original(restarted.signer, first["id"], req1["id"], idempotency_key="contra-q2")
    assert conflict.data["result"] == "unknown" and conflict.data["provider_state"] == "failed"

    third = _Desk(pg.dsn, offset=120, provider=_Provider(status="verified"))
    status1 = SigningDesk(third.service).signature_status(third.signer, first["id"])
    assert status1["state"] == "mismatch" and not status1["can_retry"] and not status1["can_query"]
    assert status1["attempts"][0]["reason_code"] == "provider_receipt_conflict"
    assert [row["result"] for row in status1["attempts"][0]["receipts"]] == ["established", "conflict"]
    assert third.repository.snapshot().versions[TENANT, first["id"]].status == "signature_pending"
    assert third.repository.snapshot().signature_requests[TENANT, req1["id"]].manual_review_flagged_at is not None
    assert third.callback(req1, first, "contra-cb-1").data["status"] == "quarantined"

    req2 = third.sign(second, "mismatch-sign-2").data
    assert third.callback(req2, second, "mismatch-cb-2", bundle_manifest_sha256="f" * 64).data["status"] == "quarantined"
    fourth = _Desk(pg.dsn, offset=180)
    status2 = SigningDesk(fourth.service).signature_status(fourth.signer, second["id"])
    assert status2["state"] == "mismatch" and not status2["can_retry"] and not status2["can_query"]
    assert fourth.repository.snapshot().versions[TENANT, second["id"]].status == "signature_pending"
    assert _counts(pg)["report.signature"] == 0


def test_common_reading_terms_are_part_of_the_stored_package(pg):
    desk = _Desk(pg.dsn)
    report = desk.service.create_report(desk.analyst, report_create_body(), idempotency_key="reading-report").data
    body = {**report_version_body(), "common_reading": {"source_distribution_ref": "SYN-REDISTRIBUTION-01"}}
    version = desk.service.create_report_version(desk.analyst, report["id"], body, expected_version=1, idempotency_key="reading-version").data
    stored = _repository(pg.dsn).snapshot().versions[TENANT, version["id"]]
    assert stored.to_api([])["common_reading"] == version["common_reading"] == stored.bundle_manifest["common_reading"]
    assert canonical_hash(stored.bundle_manifest) == version["bundle_manifest_sha256"]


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
    # Reserve moves the report to pending. Finalizing the provider session updates only the request.
    assert original.data["created_at"] < original.data["updated_at"]  # _Clock advances on each call.
    moved = {"state": "signature_pending", "version": 6, "updated_at": original.data["created_at"]}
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
    commit, calls = psycopg.Connection.commit, {"atomic": 0, "armed": False}

    def lose_acknowledgement(connection):
        commit(connection)
        if calls["armed"]:
            calls["armed"] = False
            raise psycopg.OperationalError("server closed the connection: host=secret")

    monkeypatch.setattr(psycopg.Connection, "commit", lose_acknowledgement)
    run = desk.repository.atomic

    def tracked_atomic(callback):
        calls["atomic"] += 1
        # Arm for Phase 2 (finalize) commit only, after reserve and provider session succeed.
        if calls["atomic"] == 2:
            calls["armed"] = True
        return run(callback)

    monkeypatch.setattr(desk.repository, "atomic", tracked_atomic)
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
    outcome = SignatureExpiryReconciler(_repository(pg.dsn), desk.provider, tenant_id=TENANT).run_once("worker-1")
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
        assert SignatureExpiryReconciler(_repository(pg.dsn), desk.provider, tenant_id=TENANT).run_once("worker-2").manual_review == 0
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
        tenant_id = TENANT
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
    consumer = M07EventConsumer(desk.repository, tenant_id=TENANT)
    payload = {"candidate_id": OTHER_CANDIDATE_ID, "replacement_candidate_id": CANDIDATE_ID,
               "previous_artifact_sha256": "a" * 64, "replacement_artifact_sha256": "b" * 64}
    event = incoming("research.candidate_superseded", "M05", "research_candidate", OTHER_CANDIDATE_ID, 1, payload)
    assert consumer.consume(event).result_code == "candidate_marked_superseded"
    assert M07EventConsumer(_repository(pg.dsn), tenant_id=TENANT).consume(event).status == "duplicate"
    bus = LocalEventBus()
    bus.failure_mode = "timeout"
    assert OutboxPublisher(desk.repository, bus, max_attempts=1, tenant_id=TENANT).run_once("worker-1").dead_lettered == 3
    OutboxPublisher(desk.repository, bus, tenant_id=TENANT).redrive(*next(iter(repository.snapshot().outbox)), SUPERVISOR)
    bus.failure_mode = None
    assert OutboxPublisher(desk.repository, bus, tenant_id=TENANT).run_once("worker-1").processed == 1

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
    consumer = M07EventConsumer(_repository(pg.dsn), tenant_id=TENANT)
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
    # Both callers pass pre-flight before either reserves the signature request.
    barrier = Barrier(2)
    desks = [_Desk(pg.dsn, offset=60) for _ in range(2)]

    def attempt(index):
        barrier.wait(timeout=10)
        return desks[index].sign(version)

    results = _race(2, attempt)
    wins = [item for item in results if not isinstance(item, str)]
    losses = [item for item in results if isinstance(item, str)]
    assert len(wins) >= 1 and losses in ([], ["stale_version"], ["signature_session_unconfirmed"])
    assert sum(len(desk.provider.opened) for desk in desks) == 1
    replay = _Desk(pg.dsn, offset=120).sign(version)
    assert replay.idempotency_replayed is True and replay.data == wins[0].data
    counts = _counts(pg)
    assert (counts["report.signature_request"], counts["core.idempotency_record"]) == (1, 7)  # reservation + final receipt
    assert _repository(pg.dsn).snapshot().versions[TENANT, version["id"]].version == 5


def test_concurrent_different_keys_store_one_request(pg):
    version = _Desk(pg.dsn).frozen()
    barrier = Barrier(2)
    desks = [_Desk(pg.dsn, offset=60) for _ in range(2)]

    def attempt(index):
        barrier.wait(timeout=10)
        return desks[index].sign(version, f"parallel-sign-{index}")

    results = _race(2, attempt)
    assert [item for item in results if isinstance(item, str)] == ["stale_version"]
    assert sum(len(desk.provider.opened) for desk in desks) == 1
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


# ---- UX5-RESEARCH-DEV-13: plugin host, tenant workers, unknown outcome, dual-process signing ----


class _TrustedHostPorts:
    """Test-only host ports declaring is_fake=False; objects live in PostgreSQL."""

    is_fake = False

    def __init__(self, dsn: str, tenant: str = TENANT, *, ttl: timedelta = timedelta(hours=1)) -> None:
        self._assets = _Assets(dsn, tenant)
        self._opened: list[str] = []
        self._ttl = ttl
        self._status = "pending"
        self.principals = {
            ANALYST: Principal(UUID(ANALYST), UUID(TENANT), ANALYST, frozenset({"analyst"}), "human"),
            REVIEWER_PRO: Principal(UUID(REVIEWER_PRO), UUID(TENANT), REVIEWER_PRO, frozenset({"analyst_reviewer"}), "human"),
            REVIEWER_COMPLIANCE: Principal(UUID(REVIEWER_COMPLIANCE), UUID(TENANT), REVIEWER_COMPLIANCE, frozenset({"compliance_reviewer"}), "human"),
            SIGNER: Principal(UUID(SIGNER), UUID(TENANT), SIGNER, frozenset({"analyst_signer"}), "human"),
            SUPERVISOR: Principal(UUID(SUPERVISOR), UUID(TENANT), SUPERVISOR, frozenset({"compliance_supervisor"}), "human"),
            ADAPTER_ACTOR: Principal(UUID(ADAPTER_ACTOR), UUID(TENANT), ADAPTER_ACTOR, frozenset({"signature_adapter"}), "service"),
            "other_tenant": Principal(UUID(ANALYST), UUID(OTHER_TENANT), ANALYST, frozenset({"analyst"}), "human"),
            "disabled": replace(
                Principal(UUID(ANALYST), UUID(TENANT), ANALYST, frozenset({"analyst"}), "human"),
                enabled=False,
            ),
            "customer": Principal(UUID(ANALYST), UUID(TENANT), ANALYST, frozenset({"customer"}), "customer"),
        }

    def authenticate(self, request):
        principal = self.principals.get(request.headers.get("authorization"))
        if principal is None:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return principal

    def create_session(self, *, report_version_id, bundle_sha256, signer_subject_ref, signature_request_id=None):
        ref = f"host-session-{uuid4()}"
        self._opened.append(ref)
        return SignatureSessionHandle(
            "trusted-test-provider", ref, f"https://signature-provider.invalid/{ref}", utc_now() + self._ttl,
        )

    def lookup(self, provider_transaction_id):
        return self._status

    def verify(self, tenant_id, signer_id, credential_id):
        if (tenant_id, signer_id, credential_id) != (TENANT, SIGNER, CREDENTIAL_ID):
            raise ForbiddenError("signer credential is unknown or does not match", code="qualification_invalid")
        return QualifiedCredential(
            CREDENTIAL_ID, SIGNER, "analyst_report", datetime(2099, 1, 1, tzinfo=timezone.utc), "subject:signer",
        )

    def exists(self, tenant_id, asset_or_ref):
        if asset_or_ref in {REVIEW_CASE_ID, CANDIDATE_ID, OTHER_CANDIDATE_ID}:
            return True
        return self._assets.exists(tenant_id, asset_or_ref)

    def sha256_of(self, tenant_id, asset_id):
        return self._assets.sha256_of(tenant_id, asset_id)

    def write(self, tenant_id, payload):
        return self._assets.write(tenant_id, payload)

    def signing_denial(self, tenant, actor, resource, instruments, credential_id, purpose, classification, at):
        return None


def _bare_m07_runtime(ports, environment="production", synthetic=False):
    config = PlatformConfig(environment=environment, synthetic_providers=synthetic, allow_missing_modules=False)
    return PlatformRuntime.bootstrap(config, authenticator=ports, discover_modules=False)


def _refuse_m07_register(runtime) -> str:
    with pytest.raises(RuntimeError) as caught:
        plugin.register(runtime)
    assert runtime.routers == []
    return str(caught.value)


def _require_m07_host_cls():
    host_cls = getattr(plugin, "M07Host", None)
    assert host_cls is not None, "plugin.M07Host is missing"
    return host_cls


def _build_m07_host(pg, ports, *, repo=None):
    host_cls = _require_m07_host_cls()
    return host_cls(
        repository=repo if repo is not None else _repository(pg.dsn),
        signature_provider=ports,
        qualifications=ports,
        assets=ports,
        review_cases=ports,
        candidates=ports,
    )


@pytest.fixture
def no_m07_fakes(monkeypatch):
    calls: list[str] = []

    def forbidden(self, *args, **kwargs):
        calls.append(type(self).__name__)
        raise AssertionError("a configured M07 host must never build in-memory or fake components")

    for cls in (
        InMemoryRepository, FakeSignatureProvider, FakeQualificationRegistry,
        FakeObjectAssetStore, FakeReviewCaseDirectory, FakeCandidateLineage,
    ):
        monkeypatch.setattr(cls, "__init__", forbidden)
    return calls


@pytest.mark.parametrize("environment", ["development", "test"])
def test_plugin_only_explicit_synthetic_mode_uses_memory(environment):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment=environment), discover_modules=False)
    plugin.register(runtime)
    binding = existing_world(runtime).modules["M07"]
    assert len(runtime.routers) == 1 and type(binding.repository) is InMemoryRepository
    assert binding.consumer.tenant_id == existing_world(runtime).tenant_id
    assert type(binding.services["signature_provider"]) is FakeSignatureProvider


def test_plugin_unclear_provider_mode_or_missing_host_is_refused(no_m07_fakes):
    host_cls = _require_m07_host_cls()
    host = object.__new__(host_cls)
    for environment, synthetic, configured in (
        ("production", False, None), ("test", False, None), ("development", False, None), ("test", False, object()),
        ("production", True, None), ("staging", True, None), ("staging", False, host), (None, True, None),
        ("test", None, None), ("test", "true", None), ("test", 1, None), ("test", 0, host),
        ("test", True, host), ("development", True, object()),
    ):
        runtime = SimpleNamespace(
            config=SimpleNamespace(environment=environment, synthetic_providers=synthetic),
            m07_host=configured, routers=[],
        )
        assert "explicit provider mode" in _refuse_m07_register(runtime)


def test_plugin_discovery_reports_unconfigured_production_host_as_broken(no_m07_fakes):
    class AuthOnly:
        is_fake = False

        def authenticate(self, request):
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")

    config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=AuthOnly())
    status, = [row for row in runtime.module_statuses if row.module_id == "M07"]
    assert (status.status, status.error_code) == ("broken", "MODULE_REGISTRATION_FAILED")
    assert no_m07_fakes == []
    response = TestClient(create_app(runtime)).get(f"/api/v1/reports/{uuid4()}")
    assert response.status_code == 404


@pytest.mark.parametrize("environment", ["production", "test", "development"])
def test_plugin_m07_host_rejects_any_fake_or_untrusted_component(pg, environment):
    ports = _TrustedHostPorts(pg.dsn)
    good = _build_m07_host(pg, ports)

    class Lookalike(PostgresReportSignatureRepository):
        pass

    lookalike = Lookalike(pg.dsn, TENANT, receipt_retention=timedelta(days=7))
    invalids = (
        ("repository", InMemoryRepository()),
        ("repository", lookalike),
        ("repository", None),
        ("signature_provider", FakeSignatureProvider()),
        ("signature_provider", None),
        ("signature_provider", SimpleNamespace(is_fake=0, create_session=ports.create_session, lookup=ports.lookup)),
        ("signature_provider", SimpleNamespace(is_fake=False, create_session=ports.create_session)),
        ("qualifications", FakeQualificationRegistry()),
        ("qualifications", None),
        ("assets", FakeObjectAssetStore()),
        ("assets", SimpleNamespace(is_fake=False, exists=ports.exists)),
        ("review_cases", FakeReviewCaseDirectory()),
        ("review_cases", None),
        ("candidates", FakeCandidateLineage()),
        ("candidates", None),
        ("eligibility", SimpleNamespace(is_fake=True, signing_denial=ports.signing_denial)),
        ("eligibility", SimpleNamespace(is_fake=False)),
        ("report_access", "not-callable"),
        ("report_access", SimpleNamespace(is_fake=True, __call__=lambda *a: None)),
    )
    for name, invalid in invalids:
        runtime = _bare_m07_runtime(ports, environment)
        runtime.m07_host = replace(good, **{name: invalid})
        assert _refuse_m07_register(runtime).startswith("M07 host requires")

    # Untrusted authenticator or SyntheticAuthenticator must be refused.
    runtime = _bare_m07_runtime(ports, environment)
    runtime.m07_host = good
    runtime.authenticator = SimpleNamespace(authenticate=ports.authenticate)
    assert _refuse_m07_register(runtime).startswith("M07 host requires")

    if environment != "production":
        runtime = PlatformRuntime.bootstrap(
            PlatformConfig(environment=environment, synthetic_providers=False), discover_modules=False,
        )
        runtime.m07_host = good
        assert _refuse_m07_register(runtime).startswith("M07 host requires")

    # Valid host registers exactly one router.
    runtime = _bare_m07_runtime(ports, environment)
    runtime.m07_host = good
    plugin.register(runtime)
    assert len(runtime.routers) == 1


def test_plugin_m07_host_unavailable_database_fails_startup_without_fallback(pg, no_m07_fakes):
    ports = _TrustedHostPorts(pg.dsn)
    db_name = pg.db.info.dbname
    runtime = _bare_m07_runtime(ports)
    runtime.m07_host = _build_m07_host(pg, ports)
    plugin.register(runtime)
    client = TestClient(create_app(runtime))

    with psycopg.connect(pg.db.info.dsn, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(sql.Identifier(db_name)))
        try:
            fresh_runtime = _bare_m07_runtime(ports)
            fresh_runtime.m07_host = runtime.m07_host
            assert _refuse_m07_register(fresh_runtime) == "M07 host PostgreSQL is unavailable"
            response = client.post(
                "/api/v1/reports",
                json=report_create_body(),
                headers={"Authorization": ANALYST, "Idempotency-Key": "db-down-0001"},
            )
            assert response.status_code == 503
            assert response.json()["code"] == "report_persistence_unavailable"
            assert db_name not in response.text
        finally:
            admin.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(sql.Identifier(db_name)))

    recovered = client.post(
        "/api/v1/reports",
        json=report_create_body(),
        headers={"Authorization": ANALYST, "Idempotency-Key": "db-down-0001"},
    )
    assert recovered.status_code == 201


def test_plugin_m07_host_restart_and_tenant_isolation_over_http(pg):
    def start():
        ports = _TrustedHostPorts(pg.dsn)
        runtime = _bare_m07_runtime(ports, "production")
        runtime.m07_host = _build_m07_host(pg, ports)
        plugin.register(runtime)
        assert existing_world(runtime) is None
        return SimpleNamespace(ports=ports, client=TestClient(create_app(runtime)))

    def send(app, actor, method, path, body=None, *, key=None, version=None):
        headers = {"Authorization": actor}
        if key:
            headers["Idempotency-Key"] = key
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return app.client.request(method, "/api/v1" + path, json=body, headers=headers)

    app = start()
    report = send(app, ANALYST, "POST", "/reports", report_create_body(), key="http-rpt-0001")
    assert report.status_code == 201, report.text
    version = send(
        app, ANALYST, "POST", f"/reports/{report.json()['id']}/versions",
        {**report_version_body(), "valid_until": wire_time(utc_now() + timedelta(days=30))},
        key="http-ver-0001", version=1,
    )
    assert version.status_code == 201, version.text
    v = version.json()
    rev_pro = send(app, REVIEWER_PRO, "POST", f"/report-versions/{v['id']}/reviews", review_body("professional", v), key="http-rev-p01", version=1)
    rev_cmp = send(app, REVIEWER_COMPLIANCE, "POST", f"/report-versions/{v['id']}/reviews", review_body("compliance", v), key="http-rev-c01", version=2)
    assert rev_pro.status_code == 201 and rev_cmp.status_code == 201
    frozen = send(app, ANALYST, "POST", f"/report-versions/{v['id']}/freeze", freeze_body(v, [rev_pro.json()["id"], rev_cmp.json()["id"]]), key="http-frz-0001", version=3)
    assert frozen.status_code == 200, frozen.text
    fv = frozen.json()
    sign_body = signature_request_body(fv, fv["required_review_ids"])
    first = send(app, SIGNER, "POST", f"/report-versions/{fv['id']}/signature", sign_body, key="http-sgn-0001", version=4)
    assert first.status_code == 202 and first.headers["Idempotency-Replayed"] == "false", first.text
    assert len(app.ports._opened) == 1

    # Fresh runtime, fresh repository, fresh provider — share only PostgreSQL.
    restarted = start()
    replay = send(restarted, SIGNER, "POST", f"/report-versions/{fv['id']}/signature", sign_body, key="http-sgn-0001", version=4)
    assert replay.status_code == 202 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == first.json() and replay.headers["ETag"] == first.headers["ETag"]
    assert restarted.ports._opened == []

    # Cross-tenant, disabled, and customer callers are rejected before touching storage.
    cross = send(restarted, "other_tenant", "GET", f"/reports/{report.json()['id']}")
    assert cross.status_code == 403 and cross.json()["code"] == "TENANT_NOT_SERVED"
    for bad in ("disabled", "customer"):
        denied = send(restarted, bad, "GET", f"/reports/{report.json()['id']}")
        assert denied.status_code == 403 and denied.json()["code"] == "PRINCIPAL_NOT_ALLOWED"

    cb = send(restarted, ADAPTER_ACTOR, "POST", "/webhooks/analyst-signatures", {**callback_body(first.json(), fv), "signed_at": wire_time(utc_now())}, key="http-cb-0001")
    assert cb.status_code == 202 and cb.json()["status"] == "accepted", cb.text
    assert _counts(pg)["report.signature"] == 1


def test_workers_and_consumer_require_explicit_tenant_and_reject_cross_tenant(pg):
    pg_repo = _repository(pg.dsn, TENANT)
    bus = LocalEventBus()
    provider = _Provider()

    # Non-fake repository requires explicit tenant_id.
    with pytest.raises(RuntimeError):
        M07EventConsumer(pg_repo)
    with pytest.raises(RuntimeError):
        OutboxPublisher(pg_repo, bus)
    with pytest.raises(RuntimeError):
        SignatureExpiryReconciler(pg_repo, provider)

    # Mismatched tenant_id against repository.tenant_id is refused at construction.
    with pytest.raises(RuntimeError):
        M07EventConsumer(pg_repo, tenant_id=OTHER_TENANT)
    with pytest.raises(RuntimeError):
        OutboxPublisher(pg_repo, bus, tenant_id=OTHER_TENANT)
    with pytest.raises(RuntimeError):
        SignatureExpiryReconciler(pg_repo, provider, tenant_id=OTHER_TENANT)

    # Cross-tenant event / run_once / redrive are rejected.
    consumer = M07EventConsumer(pg_repo, tenant_id=TENANT)
    foreign_event = incoming(
        "research.candidate_superseded", "M05", "research_candidate", CANDIDATE_ID, 1,
        {"candidate_id": CANDIDATE_ID, "replacement_candidate_id": OTHER_CANDIDATE_ID,
         "previous_artifact_sha256": "a" * 64, "replacement_artifact_sha256": "b" * 64},
    )
    foreign_event["tenant_id"] = OTHER_TENANT
    with pytest.raises(ForbiddenError) as denied_event:
        consumer.consume(foreign_event)
    assert denied_event.value.code == "tenant_mismatch"

    publisher = OutboxPublisher(pg_repo, bus, tenant_id=TENANT)
    with pytest.raises(ForbiddenError) as denied_pub:
        publisher.run_once("worker-x", tenant_id=OTHER_TENANT)
    assert denied_pub.value.code == "tenant_mismatch"
    with pytest.raises(ForbiddenError) as denied_redrive:
        publisher.redrive(OTHER_TENANT, str(uuid4()), SUPERVISOR)
    assert denied_redrive.value.code == "tenant_mismatch"

    reconciler = SignatureExpiryReconciler(pg_repo, provider, tenant_id=TENANT)
    with pytest.raises(ForbiddenError) as denied_rec:
        reconciler.run_once("worker-x", tenant_id=OTHER_TENANT)
    assert denied_rec.value.code == "tenant_mismatch"

    # On a shared InMemoryRepository containing BOTH tenants, tenant_id isolates scans.
    mem = InMemoryRepository()
    desk_a = _Desk(pg.dsn, TENANT, repository=mem, provider=_Provider(ttl=timedelta(seconds=-1)))
    desk_b = _Desk(pg.dsn, OTHER_TENANT, repository=mem, provider=_Provider(ttl=timedelta(seconds=-1)))
    va = desk_a.frozen("mem-a")
    vb = desk_b.frozen("mem-b")
    sa = desk_a.sign(va, "mem-a-sign").data
    sb = desk_b.sign(vb, "mem-b-sign").data

    pub_a = OutboxPublisher(mem, bus, tenant_id=TENANT)
    assert pub_a.run_once("worker-a").processed == 1
    assert {e.tenant_id for e in mem.snapshot().outbox.values() if e.status == "published"} == {TENANT}
    assert {e.tenant_id for e in mem.snapshot().outbox.values() if e.status == "pending"} == {OTHER_TENANT}

    rec_a = SignatureExpiryReconciler(mem, _Provider(status="pending"), tenant_id=TENANT)
    assert rec_a.run_once("worker-a").expired == 1
    snap = mem.snapshot()
    assert snap.signature_requests[(TENANT, sa["id"])].status == "expired"
    assert snap.signature_requests[(OTHER_TENANT, sb["id"])].status == "pending"


# ---- Gap 3: unknown outcome never calls provider again after restart ----


class _TimeoutCreateProvider:
    is_fake = True

    def __init__(self) -> None:
        self.create_calls = 0
        self.lookup_calls = 0

    def create_session(self, *, report_version_id, bundle_sha256, signer_subject_ref, signature_request_id=None):
        self.create_calls += 1
        raise DependencyUnavailableError("signature provider timed out", code="signature_provider_timeout")

    def lookup(self, provider_transaction_id):
        self.lookup_calls += 1
        return "verified"


def _timeout_process_one(dsn, version, correlation_id):
    provider = _TimeoutCreateProvider()
    desk = _Desk(dsn, provider=provider)
    error_code = None
    try:
        desk.sign(version, expected=4, correlation_id=correlation_id)
    except DependencyUnavailableError as exc:
        error_code = exc.code
    return os.getpid(), error_code, provider.create_calls, desk.repository.snapshot()


def _timeout_process_two(dsn, version):
    provider = _TimeoutCreateProvider()
    desk = _Desk(dsn, offset=60, provider=provider)
    snap = desk.repository.snapshot()
    (req,) = snap.signature_requests.values()
    recovery = desk.service.authorize_signature_recovery(
        desk.signer, req.id, report_version_id=version["id"], for_action=True,
    )
    retry_errors = []
    for key, expected in (("flow-sign-0001", 4), ("flow-sign-new", 5)):
        try:
            desk.sign(version, key=key, expected=expected)
        except DomainError as exc:
            retry_errors.append((exc.code, getattr(exc, "current_version", None)))
    # Backdate expires_at to ensure reconciler runs on it and does NOT call lookup or expire it.
    repo = _repository(dsn)
    reconcile = SignatureExpiryReconciler(repo, provider, tenant_id=TENANT).run_once("worker-after-timeout")
    cb = desk.callback(
        {
            "id": req.id,
            "provider_session_ref": req.provider_transaction_id or "unknown-ref",
        },
        version,
        "timeout-cb-0001",
    )
    return (
        os.getpid(), req, recovery, retry_errors,
        provider.create_calls, provider.lookup_calls, reconcile, cb.data["status"],
    )


def test_signature_key_reservation_survives_restart(pg):
    desk = _Desk(pg.dsn)
    first, second = desk.frozen("reserve-first"), desk.frozen("reserve-second")

    def reject_other_report():
        restarted = _Desk(pg.dsn, offset=60)
        with pytest.raises(ConflictError) as refused:
            restarted.sign(second)
        assert refused.value.code == "idempotency_conflict"
        assert restarted.provider.opened == []

    def timeout(**fields):
        reject_other_report()
        raise DependencyUnavailableError("synthetic timeout", code="signature_provider_timeout")

    desk.provider.create_session = timeout
    with pytest.raises(DependencyUnavailableError) as lost:
        desk.sign(first)
    assert lost.value.code == "signature_provider_timeout"
    reject_other_report()
    assert _counts(pg)["report.signature_request"] == 1
    assert _Desk(pg.dsn, offset=120).sign(second, key="independent-sign").status == 202


def test_provider_timeout_persists_original_request_and_restart_never_calls_provider_again(pg):
    version = _Desk(pg.dsn).frozen("timeout")
    correlation_id = str(uuid4())
    spawn = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(1, mp_context=spawn, max_tasks_per_child=1) as pool:
        pid1, err_code, calls1, snap1 = pool.submit(_timeout_process_one, pg.dsn, version, correlation_id).result()
        pid2, req, recovery, retry_errors, calls2, lookups2, reconcile, cb_status = pool.submit(
            _timeout_process_two, pg.dsn, version,
        ).result()
    assert len({pid1, pid2, os.getpid()}) == 3
    assert err_code == "signature_provider_timeout" and calls1 == 1
    assert len(snap1.signature_requests) == 1
    assert req.status == "pending" and req.provider_transaction_id is None
    assert req.manual_review_flagged_at is not None
    (session,) = recovery
    assert (session.id, session.correlation_id, session.status) == (req.id, correlation_id, "pending")
    assert session.manual_review_flagged_at is not None
    assert retry_errors == [("signature_provider_timeout", None), ("report_version_not_ready_to_sign", None)]
    assert calls2 == 0 and lookups2 == 0
    assert (reconcile.expired, reconcile.manual_review) == (0, 0)
    assert cb_status == "quarantined"
    assert _counts(pg)["report.signature"] == 0


def _finalize_fail_process_one(dsn, version, correlation_id):
    desk = _Desk(dsn)
    orig_atomic = desk.repository.atomic
    calls = {"n": 0}

    def fail_on_finalize(callback):
        calls["n"] += 1
        if calls["n"] == 2:
            raise DependencyUnavailableError("commit lost before finalize", code="report_persistence_unavailable")
        return orig_atomic(callback)

    desk.repository.atomic = fail_on_finalize
    error_code = None
    try:
        desk.sign(version, expected=4, correlation_id=correlation_id)
    except DependencyUnavailableError as exc:
        error_code = exc.code
    return os.getpid(), error_code, len(desk.provider.opened), _repository(dsn).snapshot()


def _finalize_fail_process_two(dsn, version):
    provider = _TimeoutCreateProvider()
    desk = _Desk(dsn, offset=60, provider=provider)
    snap = desk.repository.snapshot()
    (req,) = snap.signature_requests.values()
    recovery = desk.service.authorize_signature_recovery(
        desk.signer, req.id, report_version_id=version["id"], for_action=True,
    )
    retry_errors = []
    for key, expected in (("flow-sign-0001", 4), ("flow-sign-new", 5)):
        try:
            desk.sign(version, key=key, expected=expected)
        except DomainError as exc:
            retry_errors.append(exc.code)
    reconcile = SignatureExpiryReconciler(_repository(dsn), provider, tenant_id=TENANT).run_once("worker-finalize-fail")
    return os.getpid(), req, recovery, retry_errors, provider.create_calls, provider.lookup_calls, reconcile


def test_finalize_failure_after_provider_call_prevents_second_provider_call_on_restart(pg):
    version = _Desk(pg.dsn).frozen("finfail")
    correlation_id = str(uuid4())
    spawn = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(1, mp_context=spawn, max_tasks_per_child=1) as pool:
        pid1, err_code, opened1, snap1 = pool.submit(_finalize_fail_process_one, pg.dsn, version, correlation_id).result()
        pid2, req, recovery, retry_errors, calls2, lookups2, reconcile = pool.submit(
            _finalize_fail_process_two, pg.dsn, version,
        ).result()
    assert len({pid1, pid2, os.getpid()}) == 3
    assert err_code == "report_persistence_unavailable" and opened1 == 1
    assert len(snap1.signature_requests) == 1
    assert req.status == "pending" and req.provider_transaction_id is None
    (session,) = recovery
    assert (session.id, session.correlation_id, session.status) == (req.id, correlation_id, "pending")
    assert retry_errors == ["signature_session_unconfirmed", "report_version_not_ready_to_sign"]
    assert calls2 == 0 and lookups2 == 0
    assert (reconcile.expired, reconcile.manual_review) == (0, 1)
    assert _repository(pg.dsn).snapshot().signature_requests[(TENANT, req.id)].manual_review_flagged_at is not None


# ---- Gap 4: dual-process concurrent signing & callbacks + restart recovery ----


def _dual_sign_worker(dsn, version, key, barrier, queue):
    desk = _Desk(dsn, offset=60)
    barrier.wait(timeout=15)
    try:
        res = desk.sign(version, key=key, expected=4)
        queue.put((os.getpid(), "ok", res.status, res.data, res.etag, len(desk.provider.opened)))
    except DomainError as exc:
        queue.put((os.getpid(), "err", exc.status, exc.code, getattr(exc, "current_version", None), len(desk.provider.opened)))


def _dual_callback_worker(dsn, session, version, key, barrier, queue):
    desk = _Desk(dsn, offset=120)
    body = {**callback_body(session, version), "signed_at": wire_time(desk.clock())}
    barrier.wait(timeout=15)
    res = desk.service.receive_analyst_signature(desk.adapter, body, idempotency_key=key)
    queue.put((os.getpid(), res.data["status"], res.data["receipt_id"], key, body))


def _verify_after_dual_process(dsn, version, original_session, cb_key, cb_body):
    provider = _TimeoutCreateProvider()
    desk = _Desk(dsn, offset=180, provider=provider)
    snap = desk.repository.snapshot()
    replay = desk.service.receive_analyst_signature(desk.adapter, cb_body, idempotency_key=cb_key)
    return os.getpid(), snap, replay.idempotency_replayed, replay.data, provider.create_calls, provider.lookup_calls


def test_two_processes_signing_concurrently_create_one_request_and_one_signature(pg):
    desk0 = _Desk(pg.dsn)
    version, review_ids = desk0.reviewed("dual")
    frozen = desk0.freeze(version, review_ids, "dual").data
    spawn = multiprocessing.get_context("spawn")

    # Phase A: two separate OS processes race to initiate signing on the same version.
    sign_barrier = spawn.Barrier(2)
    sign_queue = spawn.Queue()
    procs = [
        spawn.Process(target=_dual_sign_worker, args=(pg.dsn, frozen, f"dual-sign-{i}", sign_barrier, sign_queue))
        for i in range(2)
    ]
    for p in procs:
        p.start()
    sign_results = [sign_queue.get(timeout=30) for _ in range(2)]
    for p in procs:
        p.join(timeout=15)
        assert p.exitcode == 0

    pids_sign = {r[0] for r in sign_results}
    assert len(pids_sign) == 2 and os.getpid() not in pids_sign
    oks = [r for r in sign_results if r[1] == "ok"]
    errs = [r for r in sign_results if r[1] == "err"]
    assert len(oks) == 1 and len(errs) == 1
    _, _, ok_status, original_session, ok_etag, ok_opened = oks[0]
    _, _, err_status, err_code, err_current, err_opened = errs[0]
    assert (ok_status, ok_opened) == (202, 1)
    assert (err_status, err_code, err_current, err_opened) == (412, "stale_version", 5, 0)
    assert _counts(pg)["report.signature_request"] == 1

    # Phase B: two fresh OS processes race to deliver callbacks for that request.
    cb_barrier = spawn.Barrier(2)
    cb_queue = spawn.Queue()
    cb_procs = [
        spawn.Process(target=_dual_callback_worker, args=(pg.dsn, original_session, frozen, f"dual-cb-{i}", cb_barrier, cb_queue))
        for i in range(2)
    ]
    for p in cb_procs:
        p.start()
    cb_results = [cb_queue.get(timeout=30) for _ in range(2)]
    for p in cb_procs:
        p.join(timeout=15)
        assert p.exitcode == 0

    pids_cb = {r[0] for r in cb_results}
    assert len(pids_cb) == 2 and not (pids_cb & pids_sign) and os.getpid() not in pids_cb
    assert sorted(r[1] for r in cb_results) == ["accepted", "duplicate"]
    assert len({r[2] for r in cb_results}) == 1
    counts_signed = _counts(pg)
    assert (counts_signed["report.signature_request"], counts_signed["report.signature"], counts_signed["core.outbox"]) == (1, 1, 2)

    # Phase C: fresh 5th OS process reads back exact state and verifies idempotent replay adds nothing.
    winner = next(r for r in cb_results if r[1] == "accepted")
    _, _, winner_receipt_id, winner_key, winner_body = winner
    with ProcessPoolExecutor(1, mp_context=spawn, max_tasks_per_child=1) as pool:
        pid5, snap5, replayed, replay_data, calls5, lookups5 = pool.submit(
            _verify_after_dual_process, pg.dsn, frozen, original_session, winner_key, winner_body,
        ).result()
    assert pid5 not in (pids_sign | pids_cb | {os.getpid()})
    assert [r.id for r in snap5.reviews.values()] == review_ids
    assert snap5.versions[(TENANT, frozen["id"])].report_content_sha256 == frozen["report_content_sha256"]
    assert snap5.versions[(TENANT, frozen["id"])].bundle_manifest_sha256 == frozen["bundle_manifest_sha256"]
    assert replayed is True and replay_data["receipt_id"] == winner_receipt_id
    assert (calls5, lookups5) == (0, 0)
    assert _counts(pg) == counts_signed


# ---- Provider reference not stored yet: crash, early callback and worker polling ----


class _DyingProvider(_Provider):
    """The session exists at the provider, but this process dies before it can store the reference."""

    def __init__(self, queue) -> None:
        super().__init__()
        self.queue = queue

    def create_session(self, **request):
        handle = super().create_session(**request)
        self.queue.put(handle.provider_transaction_id)
        self.queue.close()
        self.queue.join_thread()
        os._exit(9)


def _die_after_provider_call(dsn, version, queue):
    _Desk(dsn, provider=_DyingProvider(queue)).sign(version)


def test_callback_after_crash_never_reopens_signing_for_a_second_session(pg):
    version = _Desk(pg.dsn).frozen("crash")
    spawn = multiprocessing.get_context("spawn")
    queue = spawn.Queue()
    process = spawn.Process(target=_die_after_provider_call, args=(pg.dsn, version, queue))
    process.start()
    reference = queue.get(timeout=30)
    process.join(timeout=15)
    assert process.exitcode == 9

    restarted = _Desk(pg.dsn, offset=60)
    (original,) = restarted.repository.snapshot().signature_requests.values()
    assert (original.status, original.provider_transaction_id, original.manual_review_flagged_at) == ("pending", None, None)
    before = _counts(pg)
    session = {"id": original.id, "provider_session_ref": reference}
    with pytest.raises(DependencyUnavailableError) as unknown:
        restarted.callback(session, version, "crash-callback")
    assert (unknown.value.code, unknown.value.retryable) == ("signature_session_unconfirmed", True)
    with pytest.raises(ConflictError):
        restarted.sign(version, "sign-after-crash", expected=5)
    state = restarted.repository.snapshot()
    pending, = state.signature_requests.values()
    assert pending.id == original.id and pending.status == "pending" and pending.provider_transaction_id is None
    assert pending.version == original.version + 1
    assert state.versions[TENANT, version["id"]].status == "signature_pending"
    for table in ("core.idempotency_record", "report.command_response"):
        before[table] += 1  # One pending provider assertion, no final callback receipt.
    assert restarted.provider.opened == [] and _counts(pg) == before

    # The abandoned reservation ends in manual reconciliation; the callback cannot close it afterwards.
    worker = SignatureExpiryReconciler(_repository(pg.dsn), restarted.provider, tenant_id=TENANT)
    assert worker.run_once("worker-1").manual_review == 1
    assert pg.db.execute(
        "SELECT redacted_changes->>'reason_code' FROM core.audit_event "
        "WHERE action='m07.signature_reconciliation.manual_review_required'").fetchall() == [("provider_session_unconfirmed",)]
    assert restarted.callback(session, version, "crash-callback").data["status"] == "quarantined"
    assert _counts(pg)["report.signature"] == 0


def test_callback_and_worker_during_the_provider_call_do_not_lose_the_signature(pg, monkeypatch):
    version = _Desk(pg.dsn).frozen("inflight")
    observed = {}

    class Inflight(_Provider):
        def create_session(self, **request):
            handle = super().create_session(**request)
            other = _Desk(pg.dsn, offset=30)
            (reserved,) = other.repository.snapshot().signature_requests.values()
            monkeypatch.setattr(m07_tasks, "utc_now", other.clock)
            observed["worker"] = SignatureExpiryReconciler(other.repository, other.provider, tenant_id=TENANT).run_once("worker-1")
            with pytest.raises(DependencyUnavailableError) as early:
                other.callback({"id": reserved.id, "provider_session_ref": handle.provider_transaction_id}, version, "early-callback")
            observed["callback"] = early.value.code
            return handle

    desk = _Desk(pg.dsn, provider=Inflight())
    session = desk.sign(version).data
    assert observed["callback"] == "signature_session_unconfirmed"
    assert (observed["worker"].manual_review, observed["worker"].expired) == (0, 0)
    redelivered = _Desk(pg.dsn, offset=60)
    assert redelivered.callback(session, version, "early-callback").data["status"] == "accepted"
    counts = _counts(pg)
    assert (counts["report.signature_request"], counts["report.signature"], len(desk.provider.opened)) == (1, 1, 1)


def test_parked_requests_do_not_starve_later_expiries(pg):
    parked = _Desk(pg.dsn, provider=_TimeoutCreateProvider())
    with pytest.raises(DependencyUnavailableError):
        parked.sign(parked.frozen("parked"), "parked-sign")
    later = _Desk(pg.dsn, offset=60, provider=_Provider(ttl=timedelta(seconds=-1)))
    session = later.sign(later.frozen("later"), "later-sign").data
    result = SignatureExpiryReconciler(_repository(pg.dsn), later.provider, tenant_id=TENANT).run_once("worker-1", limit=1)
    assert (result.expired, result.manual_review) == (1, 0)
    assert _repository(pg.dsn).snapshot().signature_requests[TENANT, session["id"]].status == "expired"


@pytest.mark.parametrize("source", ["worker", "callback"])
def test_provider_conflict_remains_fenced_across_restarts(pg, source):
    provider = _Provider(ttl=timedelta(seconds=-1), status="verified") if source == "worker" else _Provider(status="cancelled")
    first = _Desk(pg.dsn, provider=provider)
    version = first.frozen()
    session = first.sign(version).data
    if source == "worker":
        assert SignatureExpiryReconciler(first.repository, provider, tenant_id=TENANT).run_once("expiry").manual_review == 1
    else:
        cancelled = SigningDesk(first.service).query_original(
            first.signer, version["id"], session["id"], idempotency_key="cancelled-query")
        assert cancelled.data["result"] == "cancelled"

    second = _Desk(pg.dsn, offset=60, provider=_Provider(status="failed"))
    if source == "worker":
        conflict = SigningDesk(second.service).query_original(
            second.signer, version["id"], session["id"], idempotency_key="after-worker")
        assert conflict.data["result"] == "unknown"
    else:
        assert second.callback(session, version).data["status"] == "quarantined"

    third = _Desk(pg.dsn, offset=120)
    result = SigningDesk(third.service).signature_status(third.signer, version["id"])
    assert result["state"] == "mismatch" and not result["can_retry"]
    expected = third.repository.snapshot().versions[TENANT, version["id"]].version
    with pytest.raises(ConflictError) as stopped:
        third.sign(version, "retry-forbidden", expected=expected)
    assert stopped.value.code == "provider_receipt_conflict"
    counts = _counts(pg)
    assert (counts["report.signature_request"], counts["report.signature"]) == (1, 0)


@pytest.mark.parametrize("case", ["lost_failed", "lost_bundle", "worker_bundle"])
def test_manual_callback_survives_restart_before_and_after_lookup(pg, case):
    worker = case == "worker_bundle"
    provider = _Provider(ttl=timedelta(seconds=-1), status="verified") if worker else _TimeoutCreateProvider()
    first = _Desk(pg.dsn, provider=provider)
    version = first.frozen()
    if worker:
        session = first.sign(version).data
        assert SignatureExpiryReconciler(first.repository, provider, tenant_id=TENANT).run_once("expiry").manual_review == 1
    else:
        with pytest.raises(DependencyUnavailableError):
            first.sign(version)
        request, = first.repository.snapshot().signature_requests.values()
        session = {"id": request.id, "provider_session_ref": f"lost-{uuid4()}"}
    changes = {} if case == "lost_failed" else {"bundle_manifest_sha256": "f" * 64}
    assert first.callback(session, version, **changes).data["status"] == "quarantined"

    class Recovered(_Provider):
        def find_session(self, *, signature_request_id, **kwargs):
            assert signature_request_id == session["id"]
            return SignatureSessionHandle("synthetic-signature-provider", session["provider_session_ref"],
                                          "https://signature-provider.invalid/recovered", utc_now() + timedelta(hours=1))

    for index, status in enumerate(("failed" if case == "lost_failed" else "verified", "verified"), 1):
        desk = _Desk(pg.dsn, offset=60 * index, provider=Recovered(status=status))
        answer = SigningDesk(desk.service).query_original(
            desk.signer, version["id"], session["id"], idempotency_key=f"after-restart-{index}")
        assert answer.data["result"] == "unknown"
    last = _Desk(pg.dsn, offset=180)
    assert last.callback(session, version, "corrected-callback", event_id=str(uuid4())).data["status"] == "quarantined"
    assert SigningDesk(last.service).signature_status(last.signer, version["id"])["state"] == "mismatch"
    assert _counts(pg)["report.signature"] == 0


@pytest.mark.parametrize("case", ["early_digest", "early_verified", "asset_offline"])
def test_pending_success_survives_restart(pg, monkeypatch, case):
    first = _Desk(pg.dsn)
    version = first.frozen()
    make = first.provider.create_session

    def create(**fields):
        handle = make(**fields)
        wire = {"id": fields["signature_request_id"], "provider_session_ref": handle.provider_transaction_id}
        changes = {"bundle_manifest_sha256": "f" * 64} if case == "early_digest" else {}
        with pytest.raises(DependencyUnavailableError) as pending:
            first.callback(wire, version, **changes)
        assert pending.value.code == "signature_session_unconfirmed"
        return handle

    def offline(*args):
        raise DependencyUnavailableError("synthetic outage")

    if case == "asset_offline":
        session = first.sign(version).data
        monkeypatch.setattr(first.service.assets, "sha256_of", offline)
        assert first.callback(session, version).data["status"] == "quarantined"
    else:
        monkeypatch.setattr(first.provider, "create_session", create)
        session = first.sign(version).data

    second = _Desk(pg.dsn, offset=60, provider=_Provider(status="verified" if case == "early_digest" else "failed"))
    answer = SigningDesk(second.service).query_original(
        second.signer, version["id"], session["id"], idempotency_key="after-outage")
    assert answer.data["result"] == "unknown"
    third = _Desk(pg.dsn, offset=120)
    assert third.callback(session, version, "late-redelivery").data["status"] == "quarantined"
    status = SigningDesk(third.service).signature_status(third.signer, version["id"])
    assert status["state"] == "mismatch" and not status["can_retry"]
    assert _counts(pg)["report.signature"] == 0
