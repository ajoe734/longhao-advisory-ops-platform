"""M08 publication, correction and withdrawal against a disposable PostgreSQL 16+ cluster.

Real migrations, the M08 proposal and this card's proposal; no environment
DSN is read. The upstream member, contract and signed report rows come from
the repository's synthetic seed and pass the baseline triggers, so the
``publication_gate`` guard is exercised for real. A missing toolchain is a
failure, never a skip.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import fields, replace
from datetime import timedelta
import json
import multiprocessing
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
import time
from types import SimpleNamespace
from unittest.mock import Mock
import urllib.error
from uuid import UUID, uuid4, uuid5

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
import pytest

from conftest import (
    ANALYST, ANALYST_REVIEWER, COMPLIANCE_REVIEWER, COMPLIANCE_SUPERVISOR, EVIDENCE_WITHDRAW, INSTRUMENT_REF, NOW,
    RESEARCH_ORIGIN_REF, SERVICE_AGENT, TENANT, FixedClock, create_series, revocation_event, signature_event, version_body,
)
from modules.publication.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError, StaleVersionError, canonical_hash,
)
from modules.publication.ports import (
    AudienceCandidate, FakeContentAssetStore, FakeEvidenceStore, FrozenAudience, EventLookupResult, LOOKUP_ACCEPTED,
    LOOKUP_CONFIRMED_NOT_SENT, LOOKUP_UNAVAILABLE, LookupUnavailableError, SignedBundle,
)
from modules.publication.postgres_repository import (
    PostgresPublicationRepository, PublicationNotPersistable, PublicationPersistenceUnavailable,
)
from modules.publication.repository import InMemoryRepository
from modules.publication.send_journal import SendJournal
from modules.publication.service import PublicationService
from workers.tasks.publication.consumer import M08EventConsumer
from workers.tasks.publication.tasks import LocalEventBus, OutboxPublisher, PublicationWorker

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [
    *sorted((DB / "migrations").glob("*.sql")), DB / "proposals/M08/001_publication.sql",
    DB / "proposals/ux-v5/delivery/publication-persistence.sql",
]
OTHER = "10000000-0000-0000-0000-000000000002"
WORKER_ACTOR = PublicationService._WORKER_ACTOR_ID
NEW_TABLES = {
    "audience_candidate", "verified_report", "revoked_signature", "entitlement_projection", "publish_job",
    "event_receipt", "command_response",
}

# ---- upstream rows -----------------------------------------------------

SEED = (DB / "seeds/001_synthetic.sql").read_text(encoding="utf-8")
UPSTREAM, M08_SEED = SEED.split("INSERT INTO publication.recommendation_series", 1)
M08_SEED = "INSERT INTO publication.recommendation_series" + M08_SEED.split("INSERT INTO delivery.message", 1)[0]
SEED_TENANT = re.search(r"core\.tenant\(id,code\) VALUES \('([0-9a-f-]{36})'", SEED).group(1)
UUID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MEMBER_TABLES = (
    "customer.customer", "customer.application", "contract.customer_signature", "kyc.submission",
    "kyc.suitability_assessment", "aml.screening", "aml.case_file", "aml.business_clearance",
    "contract.acceptance_decision", "contract.company_acceptance", "contract.contract", "contract.contract_service",
    "contract.entitlement",
)


def _seed_id(table):
    return UUID_RE.findall(re.search(rf"INSERT INTO {re.escape(table)} .*", SEED).group(0))[1]


def _seed_tenant(db, tenant):
    """Everything upstream of M08, in the seed's own statement order."""
    def remap(match):
        value = match.group(0)
        return tenant if value == SEED_TENANT else value if tenant == TENANT else str(uuid5(UUID(tenant), value))

    text = UUID_RE.sub(remap, UPSTREAM).replace("SYNTHETIC_LONGHAO", tenant).replace("SYNTHETIC_OTHER", "spare-" + tenant)
    db.execute(text + "COMMIT;")
    for actor in (ANALYST, ANALYST_REVIEWER, COMPLIANCE_SUPERVISOR, SERVICE_AGENT, COMPLIANCE_REVIEWER, WORKER_ACTOR):
        db.execute(
            "INSERT INTO core.actor(tenant_id, id, subject_ref, actor_type, display_label) VALUES (%s, %s, %s, %s, 'synthetic')",
            (tenant, actor, actor, "service" if actor == WORKER_ACTOR else "human"),
        )


def _add_member(db, number):
    """Another member with the seed member's complete accepted contract chain."""
    lines = [line for line in UPSTREAM.splitlines()
             if any(line.startswith((f"INSERT INTO {table} ", f"UPDATE {table} ")) for table in MEMBER_TABLES)]
    owned = {UUID_RE.findall(line)[1] for line in lines if line.startswith("INSERT")}
    text = UUID_RE.sub(lambda m: str(uuid5(UUID(m.group(0)), str(number))) if m.group(0) in owned else m.group(0), "\n".join(lines))
    for unique in ("fixture-customer-sign-1", "fixture-screen-1", "SYNTHETIC-C-1"):
        text = text.replace(unique, f"{unique}-{number}")
    db.execute(text.replace(SEED_TENANT, TENANT))
    return str(uuid5(UUID(_seed_id("contract.entitlement")), str(number)))


def _content_sha(rationale, tenant=TENANT):
    return canonical_hash({"tenant_id": tenant, "content": rationale})


def _sign_report(db, recommendations, *, report_version_id=None, tenant=TENANT):
    """A report M07 reviewed and signed; returns its verified-signature event."""
    def seeded(table):
        value = _seed_id(table)
        return value if tenant == TENANT else str(uuid5(UUID(tenant), value))

    report, version, request, signature = str(uuid4()), report_version_id or str(uuid4()), str(uuid4()), str(uuid4())
    asset, signer = seeded("core.object_asset"), seeded("core.actor")
    content, bundle = canonical_hash(version), canonical_hash([version, recommendations])
    minutes = lambda value: NOW - timedelta(minutes=value)  # noqa: E731
    event = signature_event(version, signature, tenant=tenant, report_content_sha256=content, bundle_manifest_sha256=bundle)
    event["aggregate_version"] = 2
    manifest = {"recommendations": [{"id": key, "content_sha256": value} for key, value in recommendations.items()]}

    def insert(table, **data):
        data = {"tenant_id": tenant, **data}
        db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(*table.split(".")), sql.SQL(",").join(map(sql.Identifier, data)),
            sql.SQL(",").join([sql.Placeholder()] * len(data)),
        ), [Jsonb(value) if isinstance(value, (dict, list)) else value for value in data.values()])

    with db.transaction():
        insert("report.report", id=report, review_case_id=seeded("review.case_file"), report_number=report,
               title="合成報告", instrument_refs=[INSTRUMENT_REF], report_type="update")
        insert("report.report_version", id=version, report_id=report, report_version_no=1,
               candidate_id=seeded("research.candidate"), content_asset_id=asset, content_sha256=content,
               bundle_sha256=bundle, bundle_manifest_asset_id=asset, bundle_manifest=manifest,
               review_policy_version="synthetic", requires_compliance_review=False, valid_from=minutes(60),
               valid_until=NOW + timedelta(hours=6), status="signature_pending", frozen_at=minutes(30))
        insert("report.review_decision", report_version_id=version, review_type="professional", decision="approved",
               reviewer_id=signer, content_sha256=content, bundle_sha256=bundle, reviewed_at=minutes(20))
        insert("report.signature_request", id=request, report_version_id=version, signer_id=signer,
               credential_id=seeded("core.staff_credential"), bundle_sha256=bundle, provider="synthetic",
               provider_transaction_id=request, requested_at=minutes(10), expires_at=NOW + timedelta(hours=1), status="verified")
        insert("report.signature", id=signature, request_id=request, report_version_id=version, signer_id=signer,
               credential_id=seeded("core.staff_credential"), content_sha256=content, bundle_sha256=bundle,
               signed_file_sha256="c" * 64, signed_asset_id=asset, verification_asset_id=asset,
               signed_at=minutes(5), verified_at=NOW)
        insert("core.outbox", **{key: value for key, value in event.items() if key != "tenant_id"} | {"idempotency_key": signature})
        db.execute("UPDATE report.report_version SET status='signed' WHERE tenant_id=%s AND id=%s", (tenant, version))
    return event


# ---- ports read from the database, so a restarted process needs no setup ----


@contextmanager
def _m08(dsn, tenant):
    with psycopg.connect(dsn) as db:
        db.execute("SET LOCAL ROLE longhao_m08")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
        yield db


class _Assets(FakeContentAssetStore):
    def __init__(self, dsn):
        super().__init__()
        self.dsn = dsn

    def store(self, tenant_id, content):
        asset = super().store(tenant_id, content)
        with _m08(self.dsn, tenant_id) as db:
            db.execute(
                "INSERT INTO core.object_asset(tenant_id, id, storage_key, object_version, sha256, byte_length, media_type, "
                "classification, key_ref, retention_policy_id) SELECT %s, %s, %s, '1', %s, %s, 'text/plain', 'internal', "
                "'synthetic', id FROM core.retention_policy LIMIT 1",
                (tenant_id, asset.asset_id, asset.asset_id, asset.sha256, len(content)),
            )
        return asset


class _Bundles:
    is_fake = True

    def __init__(self, dsn, audience):
        self.dsn, self.audience = dsn, audience

    def verify(self, tenant_id, report_version_id, recommendation_version_id, expected_content_sha256):
        with _m08(self.dsn, tenant_id) as db:
            row = db.execute(
                "SELECT content_sha256, bundle_sha256, bundle_manifest FROM report.report_version WHERE id=%s", (report_version_id,),
            ).fetchone()
        signed = {item["id"]: item["content_sha256"] for item in row[2]["recommendations"]} if row else {}
        if recommendation_version_id not in signed:
            raise NotFoundError("not in the signed bundle")
        return SignedBundle(signed[recommendation_version_id] == expected_content_sha256, row[1], row[0], self.audience)


class _Entitlements:
    is_fake = True

    def __init__(self, dsn):
        self.dsn, self.down = dsn, False

    def resolve(self, tenant_id, instrument_ref, as_of):
        if self.down:
            raise DependencyUnavailableError("entitlements timed out", code="entitlement_resolution_timeout")
        with _m08(self.dsn, tenant_id) as db:
            rows = db.execute(
                "SELECT e.customer_id::text, e.id::text, s.contract_id::text, e.version, e.status FROM contract.entitlement e "
                "JOIN contract.contract_service s ON (s.tenant_id, s.id) = (e.tenant_id, e.contract_service_id) ORDER BY e.id",
            ).fetchall()
        return tuple(AudienceCandidate(*row[:4], row[4] == "active", f"{row[4]}_entitlement", "synthetic:1") for row in rows)


_UNSET_JOURNAL = object()


def _repository(dsn, tenant=TENANT, *, send_journal_path=_UNSET_JOURNAL, send_journal=None):
    if send_journal is not None:
        return PostgresPublicationRepository(
            dsn, tenant, receipt_retention=timedelta(days=7), send_journal=send_journal,
        )
    if send_journal_path is _UNSET_JOURNAL:
        env_path = os.environ.get("M08_TEST_SEND_JOURNAL_FILE")
        send_journal_path = Path(env_path) if env_path else None
    return PostgresPublicationRepository(
        dsn, tenant, receipt_retention=timedelta(days=7), send_journal_path=send_journal_path,
    )


def _app(dsn, tenant=TENANT, *, audience=None):
    """A complete M08 process: nothing is shared with any earlier one."""
    evidence = FakeEvidenceStore()
    evidence.add(tenant, EVIDENCE_WITHDRAW)
    repository, clock, entitlements = _repository(dsn, tenant), FixedClock(), _Entitlements(dsn)
    service = PublicationService(repository, _Assets(dsn), evidence, _Bundles(dsn, audience), entitlements, clock=clock)
    return SimpleNamespace(
        repository=repository, service=service, consumer=M08EventConsumer(service), worker=PublicationWorker(service),
        clock=clock, entitlements=entitlements,
    )


def _actor(role, actor, tenant=TENANT):
    return ActorContext(tenant, actor, frozenset({role}))


ANALYST_CONTEXT = _actor("analyst", ANALYST)
REVIEWER = _actor("analyst_reviewer", ANALYST_REVIEWER)
SUPERVISOR = _actor("compliance_supervisor", COMPLIANCE_SUPERVISOR)


def _draft(db, app, series_id, expected_version, *, supersedes=None, reports=1, tenant=TENANT):
    """Creates a version through the service; returns it with its unconsumed signature events."""
    version_id, report_id = str(uuid4()), str(uuid4())
    body = version_body(report_id, action="correction" if supersedes else "entry", supersedes=supersedes)
    covered = {version_id: _content_sha(body["rationale"], tenant)}
    events = [_sign_report(db, covered, report_version_id=report_id, tenant=tenant)]
    events += [_sign_report(db, covered, tenant=tenant) for _ in range(reports - 1)]
    body |= {"client_version_id": version_id, "supporting_report_version_ids": [event["aggregate_id"] for event in events]}
    result = app.service.create_recommendation_version(
        _actor("analyst", ANALYST, tenant), series_id, body, expected_version=expected_version, idempotency_key=f"version:{version_id}",
    )
    return result.data, events


def _publish(db, app, *, series=None, supersedes=None):
    series = series or create_series(app.service, ANALYST_CONTEXT, f"series:{uuid4()}", strategy=str(uuid4())).data
    current = app.repository.snapshot().series[TENANT, series["id"]]
    version, (event,) = _draft(db, app, series["id"], current.version, supersedes=supersedes)
    assert app.consumer.consume(event).result_code == "signature_verified_recorded:1"
    assert app.worker.run_once("worker-1").processed == 1
    state = app.repository.snapshot()
    publication = state.publications[TENANT, state.publications_by_version[TENANT, version["id"]]]
    return SimpleNamespace(series=series, version=version, event=event, publication=publication)


def _withdraw_body(reason="content_error"):
    return {"reason_code": reason, "evidence_asset_id": EVIDENCE_WITHDRAW, "notify_recipients": True, "notice_template_version": "v1"}


def _link(app, original, replacement, key="correct:key-1", *, expected_version=1):
    return app.service.link_publication_correction(
        REVIEWER, original.id,
        {"replacement_publication_id": replacement.id, "replacement_report_version_id": replacement.report_version_id,
         "reason_code": "content_error"},
        expected_version=expected_version, idempotency_key=key,
    )


# ---- cluster -----------------------------------------------------------


@contextmanager
def _cluster():
    # Same isolated fixture mode as the sibling UX5-DECISION-DEV-5 tests.
    with TemporaryDirectory(prefix="m08-") as root:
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


@pytest.fixture(scope="module")
def cluster():
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True) as db:
            assert db.info.server_version >= 160000
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            db.execute("CREATE ROLE fixture_m08 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m08")
            db.execute("CREATE ROLE wrong_module LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m10")
            for tenant in (TENANT, OTHER):
                _seed_tenant(db, tenant)
            _add_member(db, 2)
            db.execute("UPDATE contract.entitlement SET status='suspended' WHERE id=%s", (_add_member(db, 3),))
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster, tmp_path, monkeypatch):
    send_journal_path = tmp_path / "publication-send-journal.sqlite3"
    SendJournal.provision(send_journal_path)
    monkeypatch.setenv("M08_TEST_SEND_JOURNAL_FILE", str(send_journal_path))
    uri, template = cluster
    name = "m08_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True) as db:
        yield SimpleNamespace(
            db=db,
            dsn=make_conninfo(uri, user="fixture_m08", dbname=name),
            admin_dsn=make_conninfo(uri, dbname=name),
            admin_uri=uri,
            db_name=name,
            send_journal_path=send_journal_path,
        )


def _counts(pg):
    """publication, snapshot, recipient, candidate, M08 outbox, audit, command receipts, event receipts."""
    return pg.db.execute("""
        SELECT (SELECT count(*) FROM publication.publication), (SELECT count(*) FROM publication.audience_snapshot),
               (SELECT count(*) FROM publication.recipient), (SELECT count(*) FROM publication.audience_candidate),
               (SELECT count(*) FROM core.outbox WHERE producer='M08'), (SELECT count(*) FROM core.audit_event),
               (SELECT count(*) FROM publication.command_response), (SELECT count(*) FROM publication.event_receipt)
    """).fetchone()


def _spawn(*calls):
    """Runs each call in its own new OS process, one after the other."""
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as pool:
        results = [pool.submit(*call).result() for call in calls]
    assert len({pid for pid, _ in results} | {os.getpid()}) == len(calls) + 1
    return [value for _, value in results]


def _snapshot_process(dsn):
    return os.getpid(), _repository(dsn).snapshot()


def _consume_process(dsn, event):
    app = _app(dsn)
    return os.getpid(), (app.consumer.consume(event).status, app.worker.run_once("restarted").processed)


# ---- schema and access -------------------------------------------------


def test_new_tables_force_rls_with_least_privilege(pg):
    rows = pg.db.execute(
        "SELECT relname, relrowsecurity AND relforcerowsecurity, has_table_privilege('longhao_m08', oid, 'SELECT, INSERT'), "
        "has_table_privilege('longhao_m08', oid, 'UPDATE'), has_table_privilege('longhao_m08', oid, 'DELETE'), "
        "has_table_privilege('longhao_m09', oid, 'SELECT') FROM pg_class "
        "WHERE relnamespace='publication'::regnamespace AND relname = ANY(%s)", (list(NEW_TABLES),),
    ).fetchall()
    assert {row[0] for row in rows} == NEW_TABLES
    append_only = {"audience_candidate", "command_response"}
    assert all(row[1:] == (True, True, row[0] not in append_only, False, False) for row in rows)


def test_wrong_role_missing_grant_and_dead_connection_fail_closed(pg):
    for dsn in (make_conninfo(pg.dsn, user="wrong_module"), pg.admin_dsn, "postgresql://secret@127.0.0.1:1/none"):
        with pytest.raises(RuntimeError) as caught:
            _repository(dsn)
        assert "secret" not in str(caught.value) and caught.value.__cause__ is None
    app = _app(pg.dsn)
    for revoke, grant in (
        ("REVOKE longhao_m08 FROM fixture_m08", "GRANT longhao_m08 TO fixture_m08"),
        ("REVOKE UPDATE ON publication.publish_job FROM longhao_m08", "GRANT UPDATE ON publication.publish_job TO longhao_m08"),
        ("ALTER TABLE publication.recipient NO FORCE ROW LEVEL SECURITY", "ALTER TABLE publication.recipient FORCE ROW LEVEL SECURITY"),
    ):
        pg.db.execute(revoke)
        try:
            with pytest.raises(PublicationPersistenceUnavailable):
                app.repository.snapshot()
            with pytest.raises(PublicationPersistenceUnavailable) as caught:
                create_series(app.service, ANALYST_CONTEXT, "series:refused")
            assert (caught.value.status, caught.value.retryable) == (503, True)
        finally:
            pg.db.execute(grant)
    assert _counts(pg) == (0,) * 8
    assert create_series(app.service, ANALYST_CONTEXT, "series:refused").status == 201


def test_repository_keeps_the_existing_contract_and_production_guard(pg):
    repository = _repository(pg.dsn)
    assert repository.is_fake is False and InMemoryRepository.is_fake is True
    assert {"atomic", "read", "snapshot"} <= set(dir(repository))
    real = SimpleNamespace(is_fake=False)
    PublicationService(repository, real, real, real, real, environment="production")
    with pytest.raises(RuntimeError):
        PublicationService(InMemoryRepository(), real, real, real, real, environment="production")
    for retention in (timedelta(), None):
        with pytest.raises(RuntimeError):
            PostgresPublicationRepository(pg.dsn, TENANT, receipt_retention=retention)


# ---- publish and restart ----------------------------------------------


def _publish_process(dsn, admin_dsn):
    with psycopg.connect(admin_dsn, autocommit=True) as db:
        app = _app(dsn)
        series = create_series(app.service, ANALYST_CONTEXT, "series:restart").data
        version, events = _draft(db, app, series["id"], 1, reports=3)
        codes = [app.consumer.consume(event).result_code for event in events]
        # The job waits until every supporting report is signed.
        assert codes == ["signature_verified_recorded:1"] * 3
        assert app.worker.run_once("worker-1").processed == 1
        return os.getpid(), (version, events, app.repository.snapshot())


def test_restart_reads_back_the_same_version_publication_audience_and_recipients(pg):
    (version, events, written), restored = _spawn(
        (_publish_process, pg.dsn, pg.admin_dsn), (_snapshot_process, pg.dsn),
    )
    assert restored == written
    stored = restored.versions[TENANT, version["id"]]
    # Three reports in order: the first on the baseline column, the others in the support table.
    assert stored.supporting_report_version_ids == version["supporting_report_version_ids"] == [e["aggregate_id"] for e in events]
    assert stored.content_sha256 == _content_sha(f"研究依據：{events[0]['aggregate_id']}")
    assert restored.series[TENANT, stored.series_id].research_origin_ref == RESEARCH_ORIGIN_REF
    (publication,) = restored.publications.values()
    (snapshot,) = restored.snapshots.values()
    assert (publication.state, publication.version, publication.published_at) == ("published", 1, NOW)
    assert publication.report_version_id == events[0]["aggregate_id"]
    assert publication.created_from_signature_event_id == events[0]["event_id"]
    assert (publication.audience_snapshot_id, snapshot.publication_id) == (snapshot.id, publication.id)
    assert snapshot.recipient_count == publication.recipient_count == 2 and len(snapshot.candidates) == 3
    assert snapshot.reason_summary == {"suspended_entitlement": 1}
    recipients = {(r.customer_id, r.entitlement_id, r.entitlement_version) for r in restored.recipients.values()}
    assert recipients == {(c.customer_id, c.entitlement_id, c.entitlement_version) for c in snapshot.candidates if c.eligible}
    assert {r.publication_id for r in restored.recipients.values()} == {publication.id}
    # The snapshot hash still proves the restored candidates and their order.
    assert snapshot.snapshot_sha256 == canonical_hash([vars(c) for c in snapshot.candidates])


def test_member_scoped_audience_survives_restart_and_stays_readable(pg):
    customer, entitlement, contract = (_seed_id(t) for t in ("customer.customer", "contract.entitlement", "contract.contract"))
    member = AudienceCandidate(customer, entitlement, contract, 1, True, "active_entitlement", "binding:1")
    app = _app(pg.dsn, audience=FrozenAudience("member", "MEMBER-01", "d" * 64, (member,)))
    item = _publish(pg.db, app)
    restarted = _app(pg.dsn, audience=app.service.report_bundles.audience)
    stored = restarted.repository.snapshot().publications[TENANT, item.publication.id]
    assert stored == item.publication and stored.audience["kind"] == "member" and stored.audience["stopped"] == 0
    payload = item.event["payload"]
    report = SimpleNamespace(
        tenant_id=TENANT, id=payload["report_version_id"], signature_id=payload["signature_id"],
        report_content_sha256=payload["report_content_sha256"], bundle_manifest_sha256=payload["bundle_manifest_sha256"],
        valid_until=NOW + timedelta(hours=6), signed_at=NOW - timedelta(minutes=5),
        recommendation_version_ids=[item.version["id"]], source_candidate_id="40000000-0000-0000-0000-000000000001",
        audience_policy={"audience_policy_sha256": "d" * 64},
    )
    read = restarted.service.readable_publication
    assert read(report, "member", "MEMBER-01", NOW, recipient=(customer, entitlement)) == stored
    assert read(report, "member", "MEMBER-02", NOW) is None
    assert read(report, "member", "MEMBER-01", NOW, recipient=(str(uuid4()), entitlement)) is None


def test_commands_replay_the_original_response_after_restart(pg):
    app = _app(pg.dsn)
    item = _publish(pg.db, app)
    withdrawn = app.service.withdraw_publication(
        SUPERVISOR, item.publication.id, _withdraw_body(), expected_version=1, idempotency_key="withdraw:replay",
    )
    before = _counts(pg)
    restarted = _app(pg.dsn)
    again = restarted.service.withdraw_publication(
        SUPERVISOR, item.publication.id, _withdraw_body(), expected_version=1, idempotency_key="withdraw:replay",
    )
    assert again == replace(withdrawn, idempotency_replayed=True) and again.etag == '"2"'
    assert _counts(pg) == before
    with pytest.raises(ConflictError) as caught:
        restarted.service.withdraw_publication(
            SUPERVISOR, item.publication.id, _withdraw_body("other"), expected_version=1, idempotency_key="withdraw:replay",
        )
    assert caught.value.code == "idempotency_conflict"
    # Other modules can read the shared ledger, so it only holds a locator.
    assert pg.db.execute(
        "SELECT redacted_response FROM core.idempotency_record WHERE idempotency_key='withdraw:replay'"
    ).fetchone() == ({"id": item.publication.id, "version": 2},)


def test_outbox_lease_retry_and_publish_state_survive_restart(pg):
    app = _app(pg.dsn)
    item = _publish(pg.db, app)
    bus = LocalEventBus()
    bus.failure_mode = "timeout"
    assert OutboxPublisher(app.repository, bus, clock=app.clock).run_once("outbox-1").retried == 1
    app.clock.advance(10)
    (event,) = _repository(pg.dsn).snapshot().outbox.values()
    assert (event.status, event.attempt_count, event.last_error_code) == ("retry", 1, "local_bus_timeout")
    assert event.next_attempt_at == NOW + timedelta(seconds=2)
    bus.failure_mode = None
    # The delayed original receipt is now visible; recovery completes via lookup without resending.
    bus.envelopes[event.event_id] = event.envelope()
    bus.publish = Mock(wraps=bus.publish)
    for expected in (1, 0):
        assert OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock).run_once("outbox-2").processed == expected
    bus.publish.assert_not_called()
    (envelope,) = bus.envelopes.values()
    assert envelope == event.envelope() and envelope["payload"]["publication_id"] == item.publication.id
    assert envelope["causation_id"] == item.event["event_id"]


# ---- publish once ------------------------------------------------------


def test_resent_signature_event_publishes_once_across_processes(pg):
    item = _publish(pg.db, _app(pg.dsn))
    before, state = _counts(pg), _repository(pg.dsn).snapshot()
    assert _spawn((_consume_process, pg.dsn, item.event), (_consume_process, pg.dsn, item.event)) == [("duplicate", 0)] * 2
    assert _counts(pg) == before == (1, 1, 2, 3, 1, 4, 2, 1)
    assert _repository(pg.dsn).snapshot() == state


def test_parallel_signature_events_and_workers_publish_once(pg):
    app = _app(pg.dsn)
    series = create_series(app.service, ANALYST_CONTEXT, "series:parallel").data
    version, (event,) = _draft(pg.db, app, series["id"], 1)
    apps = [_app(pg.dsn) for _ in range(4)]
    barrier = Barrier(4)

    def together(action):
        def run(local):
            barrier.wait(timeout=10)
            return action(local)
        with ThreadPoolExecutor(4) as pool:
            return list(pool.map(run, apps))

    assert sorted(together(lambda local: local.consumer.consume(event).status)) == ["applied"] + ["duplicate"] * 3
    (job,) = app.repository.snapshot().jobs.values()
    # Bypass the lease on purpose: the publish transaction itself has to hold.
    outcomes = together(lambda local: local.service.process_publish_job(job.id, TENANT, "worker"))
    assert sorted(outcome.result_code for outcome in outcomes) == ["already_published"] * 3 + ["published"]
    assert _counts(pg)[:5] == (1, 1, 2, 3, 1)
    assert list(app.repository.snapshot().publications_by_version) == [(TENANT, version["id"])]


def test_parallel_withdrawals_keep_one_result(pg):
    item = _publish(pg.db, _app(pg.dsn))
    barrier = Barrier(2)

    def attempt(key):
        app = _app(pg.dsn)
        barrier.wait(timeout=10)
        try:
            return app.service.withdraw_publication(
                SUPERVISOR, item.publication.id, _withdraw_body(), expected_version=1, idempotency_key=key,
            ).idempotency_replayed
        except StaleVersionError as exc:
            return exc.current_version

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, ["withdraw:same", "withdraw:same"])) == [False, True]
    other = _publish(pg.db, _app(pg.dsn))
    item = other
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, ["withdraw:one", "withdraw:two"])) == [False, 2]


# ---- correction, withdrawal, revocation --------------------------------


def _correct_process(dsn, original, replacement):
    return os.getpid(), _link(_app(dsn), original, replacement)


def test_correction_and_withdrawal_keep_the_original_publication_and_recipients(pg):
    app = _app(pg.dsn)
    first = _publish(pg.db, app)
    second = _publish(pg.db, app, series=first.series, supersedes=first.version["id"])
    before = app.repository.snapshot()
    linked, after = _spawn((_correct_process, pg.dsn, first.publication, second.publication), (_snapshot_process, pg.dsn))

    original, replacement = (after.publications[TENANT, item.publication.id] for item in (first, second))
    assert linked.data["correction_publication_id"] == second.publication.id and linked.etag == '"2"'
    assert original == replace(first.publication, state="corrected", version=2, correction_publication_id=second.publication.id)
    # Linking stores the reference on the replacement row without touching its version.
    assert replacement == second.publication and replacement.version == 1
    assert pg.db.execute("SELECT correction_of_id FROM publication.publication WHERE id=%s", (replacement.id,)).fetchone() == (UUID(original.id),)
    assert (after.versions, after.snapshots, after.recipients) == (before.versions, before.snapshots, before.recipients)
    affected = {r.customer_id for r in after.recipients.values() if r.publication_id == original.id}
    assert len(affected) == 2 and affected == {r.customer_id for r in after.recipients.values() if r.publication_id == replacement.id}

    app = _app(pg.dsn)
    app.clock.advance(60)
    app.service.withdraw_publication(
        REVIEWER, replacement.id, _withdraw_body("signature_issue"), expected_version=1, idempotency_key="withdraw:replacement",
    )
    (final,) = _spawn((_snapshot_process, pg.dsn))
    assert final.publications[TENANT, original.id] == original
    assert final.publications[TENANT, replacement.id] == replace(
        replacement, state="withdrawn", version=2, withdrawal_reason_code="signature_issue", updated_at=NOW + timedelta(seconds=60),
    )
    assert (final.snapshots, final.recipients) == (before.snapshots, before.recipients)
    assert sorted(event.event_type for event in final.outbox.values()) == [
        "publication.corrected", "publication.created", "publication.created", "publication.withdrawn",
    ]


def test_database_refuses_to_rewrite_published_evidence(pg):
    app = _app(pg.dsn)
    first = _publish(pg.db, app)
    second = _publish(pg.db, app, series=first.series, supersedes=first.version["id"])
    _link(app, first.publication, second.publication)
    with _m08(pg.dsn, TENANT) as db:
        for statement in (
            "UPDATE publication.publication SET correction_of_id=NULL WHERE correction_of_id IS NOT NULL",
            "UPDATE publication.publication SET correction_of_id=id, status='withdrawn' WHERE correction_of_id IS NULL",
            "UPDATE publication.publication SET recipient_count=0",
            "UPDATE publication.publish_job SET payload='{}'",
        ):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(statement)
        for statement in (
            "UPDATE publication.recipient SET eligibility_reason='x'", "UPDATE publication.audience_snapshot SET recipient_count=0",
        ):
            with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                db.execute(statement)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE publication.audience_candidate SET eligible=true")


def test_early_revocation_and_dead_letter_redrive_survive_restart(pg):
    app = _app(pg.dsn)
    series = create_series(app.service, ANALYST_CONTEXT, "series:revoked").data
    _, (event,) = _draft(pg.db, app, series["id"], 1)
    signature = event["payload"]["signature_id"]
    app.consumer.consume(revocation_event(event["aggregate_id"], signature))
    restarted = _app(pg.dsn)
    assert restarted.consumer.consume(event).status == "applied"
    assert restarted.worker.run_once("worker").dead_lettered == 1
    state = _repository(pg.dsn).snapshot()
    (job,) = state.jobs.values()
    assert (job.status, job.result_code) == ("dead_letter", "supporting_report_signature_revoked")
    assert state.verified_reports[TENANT, event["aggregate_id"]].revoked and (TENANT, signature) in state.revoked_signatures
    redriven = _app(pg.dsn).worker.redrive(TENANT, job.id, SUPERVISOR, "人工複查")
    assert redriven.status == "dead_letter" and not state.publications
    assert _repository(pg.dsn).snapshot().jobs[TENANT, job.id].redrive_reason == "人工複查"


def test_job_retry_and_event_projections_survive_restart(pg):
    app = _app(pg.dsn)
    series = create_series(app.service, ANALYST_CONTEXT, "series:retry").data
    _, (event,) = _draft(pg.db, app, series["id"], 1)
    app.consumer.consume(event)
    app.entitlements.down = True
    assert app.worker.run_once("worker").retried == 1
    payload = {
        "entitlement_id": str(uuid4()), "customer_id": str(uuid4()), "contract_id": str(uuid4()), "state": "active",
        "decision_id": str(uuid4()), "valid_until": "2027-01-01T00:00:00Z",
    }
    changed = {
        **event, "event_id": str(uuid4()), "event_type": "entitlement.changed", "producer": "M02", "aggregate_type": "entitlement",
        "aggregate_id": payload["entitlement_id"], "aggregate_version": 1, "payload": payload, "payload_sha256": canonical_hash(payload),
    }
    assert app.consumer.consume(changed).result_code == "entitlement_indexed"
    written = app.repository.snapshot()
    (restored,) = _spawn((_snapshot_process, pg.dsn))
    assert restored == written and restored.entitlements[TENANT, payload["entitlement_id"]].state == "active"
    (job,) = restored.jobs.values()
    assert (job.status, job.attempt_count, job.last_error_code) == ("retry", 1, "entitlement_resolution_timeout")
    restarted = _app(pg.dsn)
    assert restarted.worker.run_once("worker-2").processed == 0
    restarted.clock.advance(5)
    assert restarted.worker.run_once("worker-2").processed == 1


# ---- rollback ----------------------------------------------------------


def test_commit_failure_rolls_back_business_rows_audit_and_outbox_together(pg):
    app = _app(pg.dsn)
    series = create_series(app.service, ANALYST_CONTEXT, "series:fault").data
    _, (event,) = _draft(pg.db, app, series["id"], 1)
    app.consumer.consume(event)
    (job,) = app.repository.snapshot().jobs.values()
    before, state = _counts(pg), app.repository.snapshot()
    # Fires during COMMIT, after every row was written. Sequences survive the
    # rollback, which proves the failure was reached.
    pg.db.execute("""
        CREATE SEQUENCE publication.fault_reached;
        GRANT USAGE ON SEQUENCE publication.fault_reached TO longhao_m08;
        CREATE FUNCTION publication.fail_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM nextval('publication.fault_reached');
            RAISE EXCEPTION 'injected commit failure';
        END $$;
        CREATE CONSTRAINT TRIGGER fail_commit AFTER INSERT ON core.outbox
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION publication.fail_outbox();
    """)
    with pytest.raises(PublicationPersistenceUnavailable) as caught:
        app.service.process_publish_job(job.id, TENANT, "worker")
    assert "injected" not in str(caught.value)
    assert _counts(pg) == before and app.repository.snapshot() == state
    pg.db.execute("ALTER TABLE core.outbox DISABLE TRIGGER fail_commit")
    outcome = app.service.process_publish_job(job.id, TENANT, "worker")
    assert outcome.status == "published" and _counts(pg)[:5] == (1, 1, 2, 3, 1)

    before, state = _counts(pg), app.repository.snapshot()

    def withdraw():
        return app.service.withdraw_publication(
            SUPERVISOR, outcome.publication_id, _withdraw_body(), expected_version=1, idempotency_key="withdraw:fault",
        )

    pg.db.execute("ALTER TABLE core.outbox ENABLE TRIGGER fail_commit")
    with pytest.raises(PublicationPersistenceUnavailable):
        withdraw()
    assert pg.db.execute("SELECT last_value FROM publication.fault_reached").fetchone() == (2,)
    assert app.repository.snapshot() == state
    # The service then records the refusal in its own transaction; no success row remains.
    assert _counts(pg) == (*before[:5], before[5] + 1, *before[6:])
    assert pg.db.execute(
        "SELECT outcome, redacted_changes->>'reason_code' FROM core.audit_event WHERE action='m08.withdraw_publication'"
    ).fetchall() == [("denied", "publication_persistence_unavailable")]
    pg.db.execute("DROP TRIGGER fail_commit ON core.outbox")
    assert withdraw().data["state"] == "withdrawn" and withdraw().idempotency_replayed


def test_baseline_publication_gate_blocks_revoked_evidence_until_the_event_arrives(pg):
    app = _app(pg.dsn)
    series = create_series(app.service, ANALYST_CONTEXT, "series:gate").data
    _, (event,) = _draft(pg.db, app, series["id"], 1)
    app.consumer.consume(event)
    valid, (later,) = _draft(pg.db, app, create_series(app.service, ANALYST_CONTEXT, "series:valid", strategy="other").data["id"], 1)
    # M07 revoked it, but the event has not reached M08 yet.
    pg.db.execute(
        "INSERT INTO report.revocation(tenant_id, signature_id, actor_id, reason_code, revoked_at) VALUES (%s, %s, %s, 'x', %s)",
        (TENANT, event["payload"]["signature_id"], _seed_id("core.actor"), NOW),
    )
    before = _counts(pg)
    with pytest.raises(ConflictError) as caught:
        app.worker.run_once("worker")
    assert caught.value.code == "publication_evidence_rejected" and _counts(pg) == before
    # The refused job keeps its lease. Once the revocation is delivered, a
    # restarted worker closes it and publishes the other recommendation.
    restarted = _app(pg.dsn)
    restarted.clock.advance(31)
    restarted.consumer.consume(revocation_event(event["aggregate_id"], event["payload"]["signature_id"]))
    restarted.consumer.consume(later)
    result = restarted.worker.run_once("restarted")
    assert (result.processed, result.dead_lettered) == (1, 1)
    assert list(restarted.repository.snapshot().publications_by_version) == [(TENANT, valid["id"])]


# ---- values the schema cannot hold -------------------------------------


def test_unmappable_state_is_refused_and_rolled_back(pg):
    app = _app(pg.dsn)
    item = _publish(pg.db, app)
    before, state = _counts(pg), app.repository.snapshot()
    key, version_key = (TENANT, item.publication.id), (TENANT, item.version["id"])

    def bundle(s):
        s.publications[key].recommendation_version_ids.append(str(uuid4()))

    def dropped_field(s):
        s.publications[key].recipient_count = 0
        s.publications[key].version += 1

    def rewritten_version(s):
        s.versions[version_key].action = "exit"

    def deleted_recipient(s):
        s.recipients.popitem()

    def receipt_error(s):
        receipt = next(iter(s.idempotency.values()))
        s.idempotency[(TENANT, ANALYST, receipt.operation, "error:key")] = replace(
            receipt, key="error:key", error=ConflictError("refused"),
        )

    def stray_index(s):
        s.publications_by_version[TENANT, str(uuid4())] = item.publication.id

    def empty_row(s):
        s.jobs[TENANT, str(uuid4())] = None

    for change in (bundle, dropped_field, rewritten_version, deleted_recipient, receipt_error, stray_index, empty_row):
        with pytest.raises(PublicationNotPersistable):
            app.repository.atomic(change)
        assert _counts(pg) == before and app.repository.snapshot() == state, change.__name__


def test_every_domain_field_is_stored_or_explicitly_derived():
    from modules.publication import postgres_repository as adapter

    derived = {table.model.__name__: set(table.derived) for table in adapter._TABLES if table.derived}
    assert derived == {
        "RecommendationSeries": {"latest_version_id"},
        "RecommendationVersion": {"supporting_report_version_ids"},
        "Publication": {"report_version_id", "recommendation_version_ids", "correction_publication_id"},
        "AudienceSnapshot": {"candidates", "reason_summary"},
        "Recipient": {"publication_id"},
    }
    for table in adapter._TABLES:
        assert set(table.columns) | table.derived == {f.name for f in fields(table.model)}


def test_rows_from_before_the_proposal_are_refused_not_guessed(pg):
    repository = _repository(pg.dsn)
    pg.db.execute(M08_SEED.replace(SEED_TENANT, TENANT))
    with pytest.raises(PublicationNotPersistable):
        repository.snapshot()
    assert _repository(pg.dsn, OTHER).snapshot().publications == {}


def test_outbox_key_reused_by_another_actor_is_a_conflict(pg):
    app = _app(pg.dsn)
    first, second = _publish(pg.db, app), _publish(pg.db, app)
    app.service.withdraw_publication(
        SUPERVISOR, first.publication.id, _withdraw_body(), expected_version=1, idempotency_key="withdraw:shared",
    )
    with pytest.raises(ConflictError) as caught:
        app.service.withdraw_publication(
            REVIEWER, second.publication.id, _withdraw_body(), expected_version=1, idempotency_key="withdraw:shared",
        )
    assert caught.value.code == "outbox_idempotency_conflict"
    assert app.repository.snapshot().publications[TENANT, second.publication.id] == second.publication
    assert app.service.withdraw_publication(
        REVIEWER, second.publication.id, _withdraw_body(), expected_version=1, idempotency_key="withdraw:another",
    ).data["state"] == "withdrawn"


# ---- isolation ---------------------------------------------------------


def test_cross_tenant_access_is_refused_by_service_repository_and_rls(pg):
    app, other = _app(pg.dsn), _app(pg.dsn, OTHER)
    item = _publish(pg.db, app)
    foreign_reviewer = _actor("compliance_supervisor", COMPLIANCE_SUPERVISOR, OTHER)
    foreign_analyst = _actor("analyst", ANALYST, OTHER)
    before = _counts(pg)
    assert not other.repository.snapshot().publications
    with pytest.raises(NotFoundError):
        other.service.get_publication(foreign_analyst, item.publication.id)
    with pytest.raises(NotFoundError):
        other.service.withdraw_publication(
            foreign_reviewer, item.publication.id, _withdraw_body(), expected_version=1, idempotency_key="withdraw:foreign",
        )
    # A repository bound to one tenant never writes for another, even its audit.
    for action in (
        lambda: create_series(app.service, foreign_analyst, "series:foreign"),
        lambda: app.service.list_publications(foreign_analyst),
        lambda: other.consumer.consume(item.event),
    ):
        with pytest.raises(ForbiddenError) as caught:
            action()
        assert caught.value.code == "tenant_scope_mismatch"
    after = _counts(pg)
    assert after == (*before[:5], before[5] + 1, *before[6:])  # the other tenant's own refused withdrawal
    assert app.repository.snapshot().publications[TENANT, item.publication.id] == item.publication

    # No WHERE tenant_id here: exercise the policies independently of Python filters.
    tables = [*NEW_TABLES - {"revoked_signature", "entitlement_projection"}, "publication", "audience_snapshot", "recipient",
              "recommendation_series", "recommendation_version"]
    for tenant, visible in ((OTHER, False), (TENANT, True)):
        with _m08(pg.dsn, tenant) as db:
            for table in tables:
                count = db.execute(sql.SQL("SELECT count(*) FROM publication.{}").format(sql.Identifier(table))).fetchone()[0]
                assert (count > 0) is visible, table
    with _m08(pg.dsn, OTHER) as db:
        assert db.execute("UPDATE publication.publication SET status='withdrawn'").rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(
                "INSERT INTO publication.revoked_signature VALUES (%s, %s, %s, %s, %s)",
                (TENANT, uuid4(), uuid4(), uuid4(), NOW),
            )


def test_same_publication_flow_in_two_tenants_stays_separate(pg):
    app = _app(pg.dsn, OTHER)
    analyst = _actor("analyst", ANALYST, OTHER)
    mine = create_series(_app(pg.dsn).service, ANALYST_CONTEXT, "series:shared").data
    theirs = create_series(app.service, analyst, "series:shared").data
    assert mine["id"] != theirs["id"]
    _, (event,) = _draft(pg.db, app, theirs["id"], 1, tenant=OTHER)
    app.consumer.consume(event)
    assert app.worker.run_once("worker").processed == 1
    assert len(app.repository.snapshot().recipients) == 1
    assert list(_repository(pg.dsn).snapshot().series) == [(TENANT, mine["id"])]
    assert not _repository(pg.dsn).snapshot().publications


def test_snapshot_does_not_mix_commits_between_tables(pg, monkeypatch):
    app = _app(pg.dsn)
    item = _publish(pg.db, app)
    writer = _app(pg.dsn)
    execute, done = psycopg.Connection.execute, []

    def interleave(connection, query, *args, **kwargs):
        cursor = execute(connection, query, *args, **kwargs)
        text = query.as_string(connection) if isinstance(query, sql.Composable) else str(query)
        if 'FROM "publication"."publication" WHERE' in text and not done:
            done.append(True)
            writer.service.withdraw_publication(
                SUPERVISOR, item.publication.id, _withdraw_body(), expected_version=1, idempotency_key="withdraw:interleaved",
            )
        return cursor

    monkeypatch.setattr(psycopg.Connection, "execute", interleave)
    before, after = app.repository.snapshot(), app.repository.snapshot()
    assert done and [(s.publications[TENANT, item.publication.id].version, len(s.outbox)) for s in (before, after)] == [(1, 1), (2, 2)]


# ---- out-of-band send journal, restore and cross-process PG16 ----------


class _SharedFileBroker:
    """SQLite-backed synthetic event bus shared across OS processes."""

    is_fake = True

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def create(cls, path: Path) -> "_SharedFileBroker":
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE envelopes (event_id TEXT PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("CREATE TABLE calls (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, event_id TEXT NOT NULL)")
        return cls(path)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        db.execute("PRAGMA busy_timeout=5000")
        return closing(db)

    def publish(self, envelope: dict) -> str:
        event_id = envelope["event_id"]
        body = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO calls (kind, event_id) VALUES ('publish', ?)", (event_id,))
            existing = db.execute("SELECT body FROM envelopes WHERE event_id=?", (event_id,)).fetchone()
            if existing is not None and existing[0] != body:
                db.execute("COMMIT")
                return "rejected"
            db.execute("INSERT INTO envelopes (event_id, body) VALUES (?, ?) ON CONFLICT(event_id) DO NOTHING", (event_id, body))
            db.execute("COMMIT")
        return "accepted"

    def lookup(self, event_id: str) -> str | EventLookupResult:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO calls (kind, event_id) VALUES ('lookup', ?)", (event_id,))
            row = db.execute("SELECT body FROM envelopes WHERE event_id=?", (event_id,)).fetchone()
            db.execute("COMMIT")
        return EventLookupResult(LOOKUP_ACCEPTED, json.loads(row[0])) if row is not None else "not_found"

    def counts(self) -> tuple[int, int]:
        with self._connect() as db:
            pub = db.execute("SELECT count(*) FROM calls WHERE kind='publish'").fetchone()[0]
            lkp = db.execute("SELECT count(*) FROM calls WHERE kind='lookup'").fetchone()[0]
        return pub, lkp


def _pg_concurrent_outbox_worker(dsn: str, journal_path: str, broker_path: str, ready_dir: str, worker_id: str):
    Path(ready_dir, f"{worker_id}.ready").write_text(str(os.getpid()), encoding="utf-8")
    deadline = time.monotonic() + 10.0
    while len(list(Path(ready_dir).glob("*.ready"))) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    repo = PostgresPublicationRepository(dsn, TENANT, receipt_retention=timedelta(days=7), send_journal_path=Path(journal_path))
    broker = _SharedFileBroker(Path(broker_path))
    clock = FixedClock()
    first = OutboxPublisher(repo, broker, clock=clock).run_once(worker_id)
    return os.getpid(), (first.processed, first.retried, first.dead_lettered, first.lease_lost)


def _clone_pg_database(admin_uri: str, source_db: str, target_db: str) -> None:
    with psycopg.connect(admin_uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()"), (source_db,))
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(target_db), sql.Identifier(source_db)))


def test_pg16_outbox_takeover_and_timeout_lookup_first_and_confirmed_resend(pg):
    # (a) In-flight lease takeover only looks up original.
    app = _app(pg.dsn)
    item = _publish(pg.db, app)
    (event,) = app.repository.snapshot().outbox.values()
    bus = Mock(spec=LocalEventBus)
    bus.lookup.side_effect = ["not_found", EventLookupResult(LOOKUP_ACCEPTED, event.envelope())]
    rival = OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock)

    def delayed_publish(envelope):
        bus.publish.side_effect = None
        bus.publish.return_value = "accepted"
        app.clock.advance(31)
        rival.run_once("rival")
        return "accepted"

    bus.publish.side_effect = delayed_publish
    assert OutboxPublisher(app.repository, bus, clock=app.clock).run_once("slow").lease_lost == 1
    assert bus.publish.call_count == 1
    app.clock.advance(2)
    assert rival.run_once("later").processed == 1
    assert bus.publish.call_count == 1 and bus.lookup.call_count == 2

    # (b) Timeout + authoritative confirmed_not_sent resends exactly once.
    item2 = _publish(pg.db, app)
    bus2 = LocalEventBus()
    bus2.publish = Mock(wraps=bus2.publish)
    bus2.lookup = Mock(wraps=bus2.lookup)
    bus2.failure_mode = "timeout"
    (event2,) = [e for e in app.repository.snapshot().outbox.values() if e.aggregate_id == item2.publication.id]
    assert OutboxPublisher(_repository(pg.dsn), bus2, clock=app.clock).run_once("t1").retried == 1
    app.clock.advance(10)
    bus2.failure_mode = None
    bus2.lookup_mode = "confirmed_not_sent"
    assert OutboxPublisher(_repository(pg.dsn), bus2, clock=app.clock).run_once("t2").processed == 1
    assert (bus2.publish.call_count, bus2.lookup.call_count) == (2, 1)
    assert app.repository.snapshot().outbox[(TENANT, event2.event_id)].status == "published"

    # (c) Timeout + lookup unavailable stops resending immediately (dead_letter).
    item3 = _publish(pg.db, app)
    bus3 = LocalEventBus()
    bus3.publish = Mock(wraps=bus3.publish)
    bus3.failure_mode = "timeout"
    (event3,) = [e for e in app.repository.snapshot().outbox.values() if e.aggregate_id == item3.publication.id]
    assert OutboxPublisher(_repository(pg.dsn), bus3, clock=app.clock).run_once("u1").retried == 1
    app.clock.advance(10)
    bus3.lookup_mode = "unavailable"
    assert OutboxPublisher(_repository(pg.dsn), bus3, clock=app.clock).run_once("u2").dead_lettered == 1
    stored3 = app.repository.snapshot().outbox[(TENANT, event3.event_id)]
    assert (stored3.status, stored3.last_error_code) == ("dead_letter", "lookup_unavailable")
    assert bus3.publish.call_count == 1


def test_pg16_outbox_restore_outside_journal_and_rebuilt_event_id_send_once(pg):
    app = _app(pg.dsn)
    series = create_series(app.service, ANALYST_CONTEXT, "series:pg-restore").data
    version, (sig_event,) = _draft(pg.db, app, series["id"], 1)

    # Backup A: before signature event is consumed (rebuilding will generate a new event_id).
    pre_sig_db = "m08_presig_" + uuid4().hex
    _clone_pg_database(pg.admin_uri, pg.db_name, pre_sig_db)

    assert app.consumer.consume(sig_event).status == "applied"
    assert app.worker.run_once("pub-1").processed == 1

    # Backup B: publication and outbox row exist, but OutboxPublisher has not sent yet.
    pre_send_db = "m08_presend_" + uuid4().hex
    _clone_pg_database(pg.admin_uri, pg.db_name, pre_send_db)

    broker = _recording_bus()
    assert OutboxPublisher(_repository(pg.dsn), broker, clock=app.clock).run_once("send-1").processed == 1
    assert (broker.publish.call_count, broker.lookup.call_count) == (1, 0)

    # Restore B (same external send journal file): queries original and never republishes.
    pre_send_dsn = make_conninfo(pg.admin_uri, user="fixture_m08", dbname=pre_send_db)
    restored_b_repo = _repository(pre_send_dsn, send_journal_path=pg.send_journal_path)
    (original_event,) = restored_b_repo.snapshot().outbox.values()
    assert OutboxPublisher(restored_b_repo, broker, clock=app.clock).run_once("send-restored").processed == 1
    assert (broker.publish.call_count, broker.lookup.call_count) == (1, 1)
    assert broker.lookup.call_args.args == (original_event.event_id,)

    # Restore A (same external send journal file): re-consuming builds new publication_id + event_id.
    pre_sig_dsn = make_conninfo(pg.admin_uri, user="fixture_m08", dbname=pre_sig_db)
    pre_sig_admin = make_conninfo(pg.admin_uri, dbname=pre_sig_db)
    with psycopg.connect(pre_sig_admin, autocommit=True):
        restored_a = _app(pre_sig_dsn)
        assert restored_a.consumer.consume(sig_event).status == "applied"
        assert restored_a.worker.run_once("pub-2").processed == 1
        (rebuilt_event,) = restored_a.repository.snapshot().outbox.values()
        assert rebuilt_event.event_id != original_event.event_id
        res = OutboxPublisher(restored_a.repository, broker, clock=restored_a.clock).run_once("send-rebuilt")
        assert (res.processed, res.dead_lettered, broker.publish.call_count) == (0, 1, 1)
        stored = restored_a.repository.snapshot().outbox[(TENANT, rebuilt_event.event_id)]
        assert (stored.status, stored.last_error_code) == ("dead_letter", "send_journal_action_conflict")


def test_pg16_outbox_missing_corrupt_or_unconfigured_journal_stops_sending_without_blocking_withdrawal(pg, tmp_path):
    app = _app(pg.dsn)
    item = _publish(pg.db, app)
    bus = _recording_bus()
    assert OutboxPublisher(app.repository, bus, clock=app.clock).run_once("initial").processed == 1

    # (a) Unconfigured repository: withdrawal persists, outbox halts with send_journal_not_configured.
    unconfigured = _repository(pg.dsn, send_journal_path=None)
    unconfigured_svc = PublicationService(
        unconfigured, _Assets(pg.dsn), FakeEvidenceStore(), _Bundles(pg.dsn, None), _Entitlements(pg.dsn), clock=app.clock,
    )
    unconfigured_svc.evidence.add(TENANT, EVIDENCE_WITHDRAW)
    wd = unconfigured_svc.withdraw_publication(
        SUPERVISOR, item.publication.id, _withdraw_body(), expected_version=1, idempotency_key="wd:unconfigured",
    )
    assert wd.data["state"] == "withdrawn"
    assert OutboxPublisher(unconfigured, bus, clock=app.clock).run_once("no-journal").dead_lettered == 1
    wd_event, = [e for e in unconfigured.snapshot().outbox.values() if e.event_type == "publication.withdrawn"]
    assert (wd_event.status, wd_event.last_error_code) == ("dead_letter", "send_journal_not_configured")
    assert bus.publish.call_count == 1

    # (b) Dropped m08_started table on physical journal file.
    item2 = _publish(pg.db, app)
    with closing(sqlite3.connect(pg.send_journal_path, isolation_level=None)) as db:
        db.execute("DROP TABLE m08_started")
    ev2, = [e for e in app.repository.snapshot().outbox.values() if e.aggregate_id == item2.publication.id]
    assert OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock).run_once("dropped").dead_lettered == 1
    st2 = app.repository.snapshot().outbox[(TENANT, ev2.event_id)]
    assert (st2.status, st2.last_error_code) == ("dead_letter", "send_journal_table_missing")
    assert bus.publish.call_count == 1

    # (c) Missing physical journal file.
    missing_repo = _repository(pg.dsn, send_journal_path=tmp_path / "missing-journal.sqlite3")
    with pg.db.transaction():
        pg.db.execute("UPDATE core.outbox SET status='pending', lease_owner=NULL, lease_until=NULL WHERE event_id=%s", (ev2.event_id,))
    assert OutboxPublisher(missing_repo, bus, clock=app.clock).run_once("missing").dead_lettered == 1
    assert missing_repo.snapshot().outbox[(TENANT, ev2.event_id)].last_error_code == "send_journal_missing"
    assert bus.publish.call_count == 1

    # (d) Corrupted physical journal file.
    corrupt_path = tmp_path / "corrupt-journal.sqlite3"
    corrupt_path.write_bytes(b"not a valid sqlite database file")
    corrupt_repo = _repository(pg.dsn, send_journal_path=corrupt_path)
    with pg.db.transaction():
        pg.db.execute("UPDATE core.outbox SET status='pending', lease_owner=NULL, lease_until=NULL WHERE event_id=%s", (ev2.event_id,))
    assert OutboxPublisher(corrupt_repo, bus, clock=app.clock).run_once("corrupt").dead_lettered == 1
    assert corrupt_repo.snapshot().outbox[(TENANT, ev2.event_id)].last_error_code == "send_journal_corrupted"
    assert bus.publish.call_count == 1


def test_pg16_cross_process_concurrent_outbox_workers_publish_once(pg, tmp_path):
    app = _app(pg.dsn)
    _publish(pg.db, app)
    broker_path = tmp_path / "shared-broker.sqlite3"
    broker = _SharedFileBroker.create(broker_path)
    ready_dir = tmp_path / "barrier"
    ready_dir.mkdir()
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=2, mp_context=ctx) as pool:
        f1 = pool.submit(_pg_concurrent_outbox_worker, pg.dsn, str(pg.send_journal_path), str(broker_path), str(ready_dir), "w1")
        f2 = pool.submit(_pg_concurrent_outbox_worker, pg.dsn, str(pg.send_journal_path), str(broker_path), str(ready_dir), "w2")
        pid1, res1 = f1.result(timeout=30)
        pid2, res2 = f2.result(timeout=30)
    assert len({pid1, pid2, os.getpid()}) == 3
    pub_calls, _ = broker.counts()
    assert pub_calls == 1
    assert res1[0] + res2[0] == 1
    (stored,) = _repository(pg.dsn).snapshot().outbox.values()
    assert stored.status == "published"


def test_pg16_f1_lookup_generic_exception_converges_without_blocking_withdrawal(pg):
    app = _app(pg.dsn)
    item = _publish(pg.db, app)
    (first_event,) = app.repository.snapshot().outbox.values()
    app.clock.advance(1)
    app.service.withdraw_publication(
        SUPERVISOR, item.publication.id, _withdraw_body(), expected_version=1, idempotency_key="wd:f1-pg",
    )
    sent = []
    bus = Mock(spec=LocalEventBus)

    def publish(env):
        sent.append(env["event_type"])
        if env["event_id"] == first_event.event_id:
            raise TimeoutError("lost")
        return "accepted"

    bus.publish.side_effect = publish
    bus.lookup.side_effect = urllib.error.URLError("refused")
    for i in range(6):
        OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock).run_once(f"pg-w{i}")
        app.clock.advance(600)
    assert sent == ["publication.created", "publication.withdrawn"]
    by_type = {e.event_type: (e.status, e.attempt_count) for e in _repository(pg.dsn).snapshot().outbox.values()}
    assert by_type == {"publication.created": ("dead_letter", 5), "publication.withdrawn": ("published", 0)}


def test_pg16_f2_stale_confirmed_not_sent_across_restored_dbs(pg):
    # Two restored PG16 DBs sharing one external SendJournal.
    app = _app(pg.dsn)
    _publish(pg.db, app)
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("lost")
    bus.lookup.return_value = "not_found"
    assert OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock).run_once("first").retried == 1
    app.clock.advance(10)

    clone_db = "m08_stale_" + uuid4().hex
    _clone_pg_database(pg.admin_uri, pg.db_name, clone_db)
    clone_dsn = make_conninfo(pg.admin_uri, user="fixture_m08", dbname=clone_db)
    repo_a = _repository(pg.dsn, send_journal_path=pg.send_journal_path)
    repo_b = _repository(clone_dsn, send_journal_path=pg.send_journal_path)
    broker = []
    bus_a, bus_b = Mock(spec=LocalEventBus), Mock(spec=LocalEventBus)
    bus_b.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    bus_b.publish.side_effect = lambda env: broker.append("B") or "accepted"

    def lookup_a(_):
        OutboxPublisher(repo_b, bus_b, clock=app.clock).run_once("B")
        return LOOKUP_CONFIRMED_NOT_SENT

    bus_a.lookup.side_effect = lookup_a
    bus_a.publish.side_effect = lambda env: broker.append("A") or "accepted"
    res_a = OutboxPublisher(repo_a, bus_a, clock=app.clock).run_once("A")
    assert broker == ["B"]
    assert (res_a.processed, res_a.retried, res_a.dead_lettered) == (0, 1, 0)
    (ev_a,) = repo_a.snapshot().outbox.values()
    assert (ev_a.status, ev_a.last_error_code) == ("retry", "send_journal_claim_stale")


def test_pg16_f2_stale_confirmed_not_sent_same_db_same_worker_id(pg):
    # Same PG16 DB, same worker_id lease takeover during lookup.
    app = _app(pg.dsn)
    _publish(pg.db, app)
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("lost")
    bus.lookup.return_value = "not_found"
    assert OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock).run_once("first").retried == 1
    app.clock.advance(10)

    broker = []
    bus_a, bus_b = Mock(spec=LocalEventBus), Mock(spec=LocalEventBus)
    bus_a.publish.side_effect = lambda env: broker.append("A") or "accepted"
    a_paused, b_sending = Event(), Event()
    out_a = []

    def lookup_a(_):
        a_paused.set()
        b_sending.wait(5)
        return LOOKUP_CONFIRMED_NOT_SENT

    bus_a.lookup.side_effect = lookup_a

    def run_a():
        try:
            out_a.append(OutboxPublisher(_repository(pg.dsn), bus_a, clock=app.clock).run_once("outbox-1"))
        except Exception as exc:
            out_a.append(exc)

    thread = Thread(target=run_a)
    thread.start()
    assert a_paused.wait(5)
    app.clock.advance(31)
    bus_b.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT

    def publish_b(env):
        broker.append("B")
        b_sending.set()
        thread.join(5)
        return "accepted"

    bus_b.publish.side_effect = publish_b
    res_b = OutboxPublisher(_repository(pg.dsn), bus_b, clock=app.clock).run_once("outbox-1")
    assert broker == ["B"] and res_b.processed == 1
    assert len(out_a) == 1 and out_a[0].lease_lost == 1


def test_pg16_f3_deleted_started_claim_halts_as_contradiction(pg):
    app = _app(pg.dsn)
    _publish(pg.db, app)
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("lost")
    bus.lookup.return_value = "not_found"
    assert OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock).run_once("a").retried == 1
    app.clock.advance(10)

    with closing(sqlite3.connect(pg.send_journal_path, isolation_level=None)) as db:
        db.execute("DELETE FROM m08_started")

    lookup_before = bus.lookup.call_count
    bus.publish.side_effect = None
    bus.publish.return_value = "accepted"
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    res = OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock).run_once("b")
    assert (res.dead_lettered, res.processed, bus.publish.call_count, bus.lookup.call_count) == (1, 0, 1, lookup_before)
    (stored,) = _repository(pg.dsn).snapshot().outbox.values()
    assert (stored.status, stored.last_error_code) == ("dead_letter", "send_journal_db_contradiction")
    with closing(sqlite3.connect(pg.send_journal_path)) as db:
        assert db.execute("SELECT count(*) FROM m08_started").fetchone() == (0,)


def test_pg16_f5_transient_lock_before_first_claim_recovers(pg):
    app = _app(pg.dsn)
    _publish(pg.db, app)
    short_journal = SendJournal(file=pg.send_journal_path, lock_timeout_seconds=0.05)
    repo = _repository(pg.dsn, send_journal=short_journal)
    bus = _recording_bus()
    with closing(sqlite3.connect(pg.send_journal_path, isolation_level=None)) as db:
        db.execute("BEGIN EXCLUSIVE")
        first = OutboxPublisher(repo, bus, clock=app.clock).run_once("a")
        db.execute("ROLLBACK")
    assert (first.retried, bus.publish.call_count) == (1, 0)
    (mid,) = repo.snapshot().outbox.values()
    assert (mid.status, mid.last_error_code) == ("retry", "send_journal_locked")

    app.clock.advance(10)
    second = OutboxPublisher(repo, bus, clock=app.clock).run_once("b")
    assert (second.processed, bus.publish.call_count, bus.lookup.call_count) == (1, 1, 0)
    (done,) = repo.snapshot().outbox.values()
    assert (done.status, done.attempt_count, done.last_error_code) == ("published", 1, None)


def test_pg16_preclaim_takeover_then_lock(pg):
    app = _app(pg.dsn)
    _publish(pg.db, app)
    journal = SendJournal(file=pg.send_journal_path, lock_timeout_seconds=0.05)
    repo = _repository(pg.dsn, send_journal=journal)
    bus = Mock(spec=LocalEventBus)
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    bus.publish.return_value = "accepted"
    worker = OutboxPublisher(repo, bus, clock=app.clock)
    (event,) = repo.snapshot().outbox.values()
    assert worker._lease("stalled", 1) == [(event.tenant_id, event.event_id)]
    app.clock.advance(31)
    with closing(sqlite3.connect(pg.send_journal_path, isolation_level=None)) as db:
        db.execute("BEGIN EXCLUSIVE")
        assert worker.run_once("successor").retried == 1
        db.execute("ROLLBACK")
        assert db.execute("SELECT count(*) FROM m08_started").fetchone() == (0,)
    app.clock.advance(10)
    assert OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock).run_once("restart").processed == 1
    bus.lookup.assert_called_once_with(event.event_id)
    bus.publish.assert_called_once_with(event.envelope())


@pytest.mark.parametrize("status,attempts", [("retry", 1), ("leased", 1), ("pending", 1), ("retry", 0)])
def test_pg16_restored_attempt_without_phase_cannot_send(pg, status, attempts):
    app = _app(pg.dsn)
    _publish(pg.db, app)
    # An incomplete restored retry must never be mistaken for a new event.
    expired = status == "leased"
    cur = pg.db.execute(
        """UPDATE core.outbox SET status=%s, attempt_count=%s, last_error_code=NULL,
                  lease_owner=%s, lease_until=%s WHERE producer='M08'""",
        (status, attempts, "interrupted" if expired else None, app.clock() if expired else None),
    )
    assert cur.rowcount == 1
    bus = Mock(spec=LocalEventBus)
    bus.publish.return_value = "accepted"
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    app.clock.advance(31)
    res = OutboxPublisher(_repository(pg.dsn), bus, clock=app.clock).run_once("recovered")
    assert (res.dead_lettered, res.processed, bus.publish.call_count, bus.lookup.call_count) == (1, 0, 0, 0)
    (stored,) = _repository(pg.dsn).snapshot().outbox.values()
    assert stored.last_error_code == "send_journal_db_contradiction"
    with closing(sqlite3.connect(pg.send_journal_path)) as journal:
        assert journal.execute("SELECT count(*) FROM m08_started").fetchone() == (0,)


def _recording_bus():
    bus = LocalEventBus()
    return Mock(wraps=bus, envelopes=bus.envelopes)
