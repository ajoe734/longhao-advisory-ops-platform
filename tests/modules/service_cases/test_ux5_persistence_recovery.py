"""M13 restart boundary.

``test_process_local_control_loses_the_case_and_receipt`` is the control: it
proves the in-memory fake loses the case and its idempotency receipt across a
process boundary. Every other test below proves the opposite for
:class:`~modules.service_cases.postgres_repository.PostgresRepository` against
a disposable PostgreSQL 16+ (pgserver, falling back to a native
``/usr/lib/postgresql/*/bin`` toolchain) -- ``NOT RUN`` (hard pytest failure,
not a silent skip) when neither is available. All identities, sources and
channels are synthetic.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
import pytest

from modules.service_cases.automation import LocalDraftingAssistant
from modules.service_cases.domain import ActorContext, ConflictError, NotFoundError, StaleVersionError, utc_now
from modules.service_cases.postgres_repository import PostgresRepository
from modules.service_cases.ports import (
    FakeChannelBindings,
    FakeContactEvidence,
    FakeIntegrationKeys,
    FakeKnowledgeBase,
    FakeObjectAssetStore,
    FakeSuppressionRequests,
    FakeTechnicalResults,
)
from modules.service_cases.repository import InMemoryRepository
from modules.service_cases.service import ServiceCaseService
from tests.modules.service_cases.conftest import (
    AGENT, CUSTOMER_ID, MESSAGING_ADAPTER, OTHER_TENANT, SUPERVISOR, TENANT, case_body, create_case,
)
from tests.modules.service_cases.test_ux5_cost_transactions import new_service

DB = Path(__file__).resolve().parents[3] / "database"
SCHEMA = [*sorted((DB / "migrations").glob("*.sql")), DB / "proposals/ux-v5/service/persistence.sql"]
SYSTEM_ACTOR = "00000000-0000-0000-0000-000000000001"
# Fixture evidence asset and channel binding for the response-draft/approval/
# receipt chain below -- M13 only owns the response_* tables, not core.object_asset
# or delivery.channel_binding, so this seeds the minimal rows those other
# modules' real migrations require for the FK-backed columns to resolve.
FIXTURE_ASSET_ID = "40000000-0000-0000-0000-000000000010"
FIXTURE_RETENTION_POLICY_ID = "40000000-0000-0000-0000-000000000011"
FIXTURE_CHANNEL_BINDING_ID = "60000000-0000-0000-0000-000000000010"


def test_process_local_control_loses_the_case_and_receipt(m13, agent):
    key = "restart-control-001"
    first = create_case(m13["service"], agent, key)
    case_id = first.data["id"]
    receipt = TENANT, AGENT, "create_service_case", key
    before = m13["repository"].snapshot()
    assert before.idempotency[receipt].response_value == first.data
    assert (TENANT, case_id) in before.cases
    restarted = new_service({**m13, "repository": InMemoryRepository()})
    with pytest.raises(NotFoundError):
        restarted.get_service_case(agent, case_id)
    assert receipt not in restarted.repository.snapshot().idempotency
    duplicate = create_case(restarted, agent, key)
    assert not duplicate.idempotency_replayed and duplicate.data["id"] != case_id


def binaries() -> Path | None:
    try:
        import pgserver

        return Path(pgserver.__file__).parent / "pginstall" / "bin"
    except ImportError:
        pass
    paths = sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)
    return paths[0] if paths else None


@contextmanager
def _cluster():
    with TemporaryDirectory(prefix="m13-persistence-") as root:
        bindir = binaries()
        if bindir is None or not (bindir / "postgres").is_file():
            pytest.fail("NOT RUN: disposable PostgreSQL 16+ (native or pgserver) is required")
        try:
            import pgserver

            with pgserver.get_server(str(Path(root) / "data"), cleanup_mode="delete") as server:
                yield server.get_uri()
            return
        except ImportError:
            pass
        import os

        data = Path(root) / "data"
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        subprocess.run([bindir / "initdb", "-D", str(data), "-U", "postgres", "-A", "trust", "-E", "UTF8"], check=True, env=env)
        ctl = [str(bindir / "pg_ctl"), "-D", str(data), "-w"]
        subprocess.run([*ctl, "-o", f"-h '' -k {root}", "-l", str(data / "log"), "start"], check=True, env=env)
        try:
            yield make_conninfo(host=root, user="postgres", dbname="postgres")
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], check=True, env=env)


def _seed(db) -> None:
    for tenant in (TENANT, OTHER_TENANT):
        db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, %s)", (tenant, "m13-persistence-" + tenant[-4:]))
    for actor_id, kind in ((AGENT, "human"), (SUPERVISOR, "human"), (SYSTEM_ACTOR, "service"), (MESSAGING_ADAPTER, "service")):
        db.execute(
            "INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label) VALUES (%s,%s,%s,%s,'fixture')",
            (TENANT, actor_id, actor_id, kind),
        )
    db.execute("INSERT INTO customer.customer (tenant_id, id) VALUES (%s, %s)", (TENANT, CUSTOMER_ID))
    db.execute(
        "INSERT INTO core.retention_policy (tenant_id, id, policy_code, policy_version, trigger_event) VALUES (%s,%s,'m13-fixture',1,'case_opened')",
        (TENANT, FIXTURE_RETENTION_POLICY_ID),
    )
    db.execute(
        """
        INSERT INTO core.object_asset
            (tenant_id, id, storage_key, object_version, sha256, byte_length, media_type, classification, key_ref, retention_policy_id)
        VALUES (%s, %s, 'fixture/m13-response', '1', %s, 0, 'text/plain', 'internal', 'fixture-key', %s)
        """,
        (TENANT, FIXTURE_ASSET_ID, "0" * 64, FIXTURE_RETENTION_POLICY_ID),
    )
    db.execute(
        """
        INSERT INTO delivery.channel_binding
            (tenant_id, id, customer_id, channel, provider, destination_ciphertext, key_ref, destination_hmac, proof_asset_id, verified_at)
        VALUES (%s, %s, %s, 'email', 'm13-fixture-adapter', %s, 'fixture-key', %s, %s, clock_timestamp())
        """,
        (TENANT, FIXTURE_CHANNEL_BINDING_ID, CUSTOMER_ID, b"fixture", "0" * 64, FIXTURE_ASSET_ID),
    )


@pytest.fixture(scope="module")
def cluster():
    """Migrations + proposal + roles + seed, applied once per module.

    Each test clones this already-seeded database (``CREATE DATABASE ...
    TEMPLATE ...``) instead of re-running migrations per test -- the same
    isolation-without-the-startup-cost pattern used by the sibling
    UX5-DELIVERY-DEV-8 PostgreSQL test suite.
    """
    with _cluster() as uri:
        with psycopg.connect(uri, autocommit=True, row_factory=dict_row) as db:
            assert db.info.server_version >= 160000
            for path in SCHEMA:
                db.execute(path.read_text(encoding="utf-8"))
            with db.transaction():
                db.execute("CREATE ROLE fixture_m13 LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE longhao_m13")
                db.execute("CREATE ROLE fixture_unrelated LOGIN NOSUPERUSER NOBYPASSRLS")
                _seed(db)
            template = db.info.dbname
        yield uri, template


@pytest.fixture
def pg(cluster):
    uri, template = cluster
    name = "m13_" + uuid4().hex
    with psycopg.connect(uri, dbname="template1", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
    with psycopg.connect(uri, dbname=name, autocommit=True, row_factory=dict_row) as db:
        yield type("Pg", (), {
            "db": db, "dsn": make_conninfo(uri, user="fixture_m13", dbname=name),
            "unrelated_dsn": make_conninfo(uri, user="fixture_unrelated", dbname=name),
        })()


def _build_service(dsn: str) -> ServiceCaseService:
    return ServiceCaseService(
        PostgresRepository(dsn), FakeObjectAssetStore(), FakeKnowledgeBase(), FakeChannelBindings(),
        FakeSuppressionRequests(), LocalDraftingAssistant(), FakeIntegrationKeys(),
        technical_results=FakeTechnicalResults(), contact_evidence=FakeContactEvidence(), environment="test",
    )


def _agent() -> ActorContext:
    return ActorContext(TENANT, AGENT, frozenset({"service_agent"}), principal_type="staff")


def _supervisor() -> ActorContext:
    return ActorContext(TENANT, SUPERVISOR, frozenset({"service_supervisor"}), principal_type="staff")


def test_new_process_recovers_the_case_and_replays_the_idempotency_receipt(pg):
    first_process = _build_service(pg.dsn)
    agent = _agent()
    created = create_case(first_process, agent, "pg-restart-001")
    case_id = created.data["id"]

    # A brand new PostgresRepository + ServiceCaseService, nothing shared with
    # the process above except the DSN -- the actual cross-process boundary.
    restarted = _build_service(pg.dsn)
    reread = restarted.get_service_case(agent, case_id)
    assert reread.data["id"] == case_id and reread.data["version"] == created.data["version"]

    replay = create_case(restarted, agent, "pg-restart-001")
    assert replay.idempotency_replayed and replay.data == created.data


def test_new_process_recovers_the_annual_review_association_and_response_receipt(pg):
    """Reviewer finding (second round): the idempotency-receipt replay test
    above never exercises load_annual_review_index or a webhook
    ResponseReceipt (a distinct row from the idempotency receipt -- see
    service.py's response_receipts). Writes one case carrying an
    AnnualReview plus its full draft/approval/dispatch/attempt/receipt
    chain directly through repository.atomic -- the same production
    save_*/load_* methods a real command uses -- then proves a fresh
    process reads their content, version and business keys back from
    PostgreSQL.

    case.contract_id/contract_service_id are left unset: a real
    contract.contract/contract_service row is outside this card's
    write_scope (M13 only owns the response_*/annual_review_* tables), so
    the annual-review business keys (contract/obligation/cycle id, source
    version) are verified from the embedded obligation record
    (AnnualReview.original), not those FK'd case columns.
    """
    from datetime import timedelta

    from modules.service_cases.annual_review import AnnualReview
    from modules.service_cases.domain import (
        ResponseApproval, ResponseAttempt, ResponseDispatch, ResponseDraft, ResponseReceipt, ServiceCase, canonical_hash,
    )
    from modules.service_cases.repository import Scope
    from tests.modules.service_cases.test_ux5_annual_review import new_fact

    fact = new_fact(tenant=TENANT, customer=CUSTOMER_ID)
    event_id = str(uuid4())
    now = utc_now()
    case_id, draft_id, approval_id, dispatch_id, attempt_id, receipt_id = (str(uuid4()) for _ in range(6))
    content_sha256 = canonical_hash({"draft": draft_id})

    def build(state):
        case = ServiceCase(
            id=case_id, tenant_id=TENANT, case_number=f"pg-annual-{case_id[:8]}", version=1,
            created_at=now, updated_at=now, status="new", customer_id=CUSTOMER_ID, intake_channel="web",
            category="contract", subject="契約年度回顧", description="契約年度回顧義務到期", priority="normal",
            sla_policy_version="m13-fixture-v1", first_response_due_at=now + timedelta(hours=24),
            resolution_due_at=now + timedelta(hours=72), service_origin="annual_review",
            annual_review=AnnualReview(fact, event_id),
        )
        state.cases[(TENANT, case_id)] = case
        state.annual_review_cases[(TENANT, fact.contract_id, fact.obligation_id, fact.cycle_id)] = case_id

        # support.response_approval/response_dispatch carry a DB-level trigger
        # guard (0003_business_guards.sql guard_response_approval /
        # guard_response_dispatch) that cross-checks the draft's exact
        # content_sha256, so the draft must be a genuine "drafted" row, not a
        # bare "queued" placeholder.
        draft = ResponseDraft(
            id=draft_id, tenant_id=TENANT, case_id=case_id, version=1, created_at=now, updated_at=now,
            status="drafted", created_by=AGENT, knowledge_version="kb-v1", model_version="local-rules-no-llm-v1",
            prompt_version="m13-response-draft-v1", source_refs=[], text="以下為帳務與費用說明。",
            content_asset_id=FIXTURE_ASSET_ID, content_sha256=content_sha256,
        )
        state.response_drafts[(TENANT, draft_id)] = draft

        approval = ResponseApproval(
            id=approval_id, tenant_id=TENANT, draft_id=draft_id, version=1, created_at=now, updated_at=now,
            draft_content_sha256=content_sha256, decision="approve", approval_mode="human_reviewed", reviewer_id=SUPERVISOR,
            template_version="manual", policy_version="policy-v1", evidence_asset_id=FIXTURE_ASSET_ID,
            approved_at=now, valid_until=now + timedelta(days=365),
        )
        state.response_approvals[(TENANT, approval_id)] = approval

        dispatch = ResponseDispatch(
            id=dispatch_id, tenant_id=TENANT, case_id=case_id, customer_id=CUSTOMER_ID, draft_id=draft_id,
            version=1, created_at=now, updated_at=now, status="accepted", content_sha256=content_sha256,
            channel_binding_id=FIXTURE_CHANNEL_BINDING_ID, channel="email", approval_id=approval_id,
            approval_mode="human_reviewed", idempotency_key="pg-annual-receipt-dispatch-001", requested_by=AGENT,
            valid_until=now + timedelta(days=365), provider_message_ref="provider-ref-001", accepted_at=now,
        )
        state.response_dispatches[(TENANT, dispatch_id)] = dispatch

        attempt = ResponseAttempt(
            id=attempt_id, tenant_id=TENANT, response_id=dispatch_id, attempt_no=1, provider="service_messaging_adapter",
            provider_request_id="provider-ref-001", outcome="accepted", started_at=now, finished_at=now,
        )
        state.response_attempts[(TENANT, attempt_id)] = attempt

        receipt = ResponseReceipt(
            id=receipt_id, tenant_id=TENANT, response_id=dispatch_id, provider="email-adapter", event_id=event_id,
            provider_message_ref="provider-ref-001", provider_status="delivered", provider_occurred_at=now,
            received_at=now, provider_receipt_asset_id=FIXTURE_ASSET_ID,
            payload_sha256=canonical_hash({"event_id": event_id, "response_id": dispatch_id}),
            matched_attempt_id=attempt_id,
        )
        state.response_receipts[(TENANT, receipt_id)] = receipt

    first_process = _build_service(pg.dsn)
    first_process.repository.atomic(build, scope=Scope(TENANT))
    original_receipt = first_process.repository.read(
        lambda state: state.response_receipts[(TENANT, receipt_id)], scope=Scope(TENANT),
    )

    # A brand new PostgresRepository + ServiceCaseService -- the actual
    # cross-process boundary -- reads back the annual-review association and
    # the webhook ResponseReceipt, not just the case and idempotency receipt
    # covered by test_new_process_recovers_the_case_and_replays_the_idempotency_receipt.
    restarted = _build_service(pg.dsn)
    agent = _agent()
    review = restarted.get_annual_review(agent, case_id).data
    assert review["status"] == "pending" and review["event_id"] == event_id
    assert (review["contract_id"], review["contract_service_id"], review["obligation_id"], review["cycle_id"], review["source_version"]) == (
        fact.contract_id, fact.contract_service_id, fact.obligation_id, fact.cycle_id, fact.version,
    )
    case = restarted.get_service_case(agent, case_id).data
    assert case["id"] == case_id and case["version"] == 1
    assert case["service_origin"] == "annual_review" and case["customer_id"] == CUSTOMER_ID

    reread_receipt = restarted.repository.read(
        lambda state: state.response_receipts[(TENANT, receipt_id)], scope=Scope(TENANT),
    )
    assert reread_receipt == original_receipt
    assert (reread_receipt.response_id, reread_receipt.event_id, reread_receipt.provider) == (dispatch_id, event_id, "email-adapter")
    assert reread_receipt.matched_attempt_id == attempt_id and reread_receipt.version == original_receipt.version


def test_cross_tenant_read_is_rejected_after_restart(pg):
    first_process = _build_service(pg.dsn)
    agent = _agent()
    created = create_case(first_process, agent, "pg-cross-tenant-001")
    case_id = created.data["id"]

    restarted = _build_service(pg.dsn)
    other_tenant_agent = ActorContext(OTHER_TENANT, AGENT, frozenset({"service_agent"}), principal_type="staff")
    with pytest.raises(NotFoundError):
        restarted.get_service_case(other_tenant_agent, case_id)
    # The same tenant, from the same restarted process, still reads it back.
    assert restarted.get_service_case(agent, case_id).data["id"] == case_id


def test_concurrent_writers_only_one_wins_a_stale_version(pg):
    created = create_case(_build_service(pg.dsn), _agent(), "pg-cas-001")
    case_id = created.data["id"]
    supervisor = _supervisor()
    body = {"assignee_id": AGENT, "reason_code": "load_balance"}

    winner = _build_service(pg.dsn)
    winner.assign_service_case(supervisor, case_id, body, expected_version=1, idempotency_key="assign-winner")

    # A second writer loaded its working copy before the winner committed
    # (or simply replays a stale version): it must see the moved row, not a
    # silently accepted overwrite.
    loser = _build_service(pg.dsn)
    with pytest.raises((StaleVersionError, ConflictError)):
        loser.assign_service_case(supervisor, case_id, body, expected_version=1, idempotency_key="assign-loser")

    # The winning write is exactly what a fresh read-back shows.
    final = _build_service(pg.dsn).get_service_case(supervisor, case_id)
    assert final.data["version"] == 2 and final.data["assignee_id"] == AGENT


def test_failed_transaction_leaves_no_partial_commit(pg):
    service = _build_service(pg.dsn)
    agent = _agent()
    created = create_case(service, agent, "pg-rollback-001")
    case_id = created.data["id"]

    from modules.service_cases.repository import Scope

    class _Boom(Exception):
        pass

    def mutate(state):
        case = state.cases[(TENANT, case_id)]
        case.status = "triaged"
        case.version += 1
        raise _Boom("simulated failure after an in-memory mutation")

    with pytest.raises(_Boom):
        service.repository.atomic(mutate, scope=Scope(TENANT))

    # Nothing from the aborted callback reached PostgreSQL: a fresh read
    # still shows the original, un-triaged version.
    reread = _build_service(pg.dsn).get_service_case(agent, case_id)
    assert reread.data["version"] == created.data["version"] and reread.data["state"] == "new"


def test_event_replay_is_deduplicated_across_restart(pg):
    from modules.service_cases.domain import canonical_hash
    from workers.tasks.service_cases.consumer import M13EventConsumer

    envelope = {
        "event_id": "60000000-0000-0000-0000-000000000001", "event_type": "customer.created",
        "schema_version": "1.0.0", "tenant_id": TENANT, "producer": "M01", "aggregate_type": "customer",
        "aggregate_id": CUSTOMER_ID, "aggregate_version": 1, "sequence_no": 1,
        "occurred_at": "2026-12-22T00:00:00.000000Z", "emitted_at": "2026-12-22T00:00:00.000000Z",
        "correlation_id": "70000000-0000-0000-0000-000000000001", "causation_id": None,
        "idempotency_key": "ik-1", "classification": "internal",
        "payload": {"customer_id": CUSTOMER_ID, "marketing_attribution_id": None},
    }
    envelope = {**envelope, "payload_sha256": canonical_hash(envelope["payload"])}

    first = M13EventConsumer(PostgresRepository(pg.dsn)).consume(envelope)
    assert first.status == "applied"

    # A fresh consumer and repository -- the actual cross-process boundary.
    second = M13EventConsumer(PostgresRepository(pg.dsn)).consume(envelope)
    assert second.status == "duplicate" and second.result_code == first.result_code

    tampered = {**envelope, "payload": {"customer_id": CUSTOMER_ID, "marketing_attribution_id": "different"}}
    tampered["payload_sha256"] = canonical_hash(tampered["payload"])
    with pytest.raises(ConflictError):
        M13EventConsumer(PostgresRepository(pg.dsn)).consume(tampered)


def test_cost_snapshot_preserves_exact_decimal_amounts_across_restart(pg):
    from decimal import Decimal
    from datetime import timedelta

    from modules.service_cases.fulfillment import FulfillmentRef
    from modules.service_cases.ports import ActivityCost, AllocationWeight, FinanceCosts, LaborRate
    from modules.service_cases.repository import Scope

    created = create_case(_build_service(pg.dsn), _agent(), "pg-cost-001")
    case_id = created.data["id"]
    now = utc_now()
    rate = LaborRate("rate-A", 1, AGENT, now - timedelta(days=1), now, Decimal("2.255555"), True)
    target = FulfillmentRef(str(uuid4()), 1, str(uuid4()), AGENT, now - timedelta(hours=1))
    pool = ActivityCost(
        "activity-1", "source-1", 1, "policy-v1", Decimal("100.014999"),
        (AllocationWeight(target.fulfillment_id, 1, 3),), False, True,
    )
    facts = FinanceCosts(TENANT, 7, (target,), "TWD", (rate,), (pool,), True)
    revision = "a" * 64

    def write(state):
        state.cost_snapshots[(TENANT, case_id, revision)] = facts
        state.cost_finance_versions[TENANT] = 7

    writer = PostgresRepository(pg.dsn)
    writer.atomic(write, scope=Scope(TENANT))

    reread = PostgresRepository(pg.dsn).read(lambda state: state.cost_snapshots[(TENANT, case_id, revision)], scope=Scope(TENANT))
    assert reread == facts
    assert reread.rates[0].per_minute == Decimal("2.255555")
    assert reread.activities[0].amount == Decimal("100.014999")


def test_unprivileged_role_is_rejected(pg):
    with pytest.raises(RuntimeError, match="PostgreSQL role, schema or connection unavailable"):
        PostgresRepository(pg.unrelated_dsn)


def test_audit_outcome_reflects_accepted_results_not_the_literal_succeeded_string(pg, messaging_adapter):
    """Reviewer finding (second round): save_audit mapped every
    AuditEvent.result other than the literal "succeeded" string to
    outcome="denied" -- misfiling consumer.py's benign apply codes (e.g.
    "acknowledged_no_projection") and service.py's benign non-"succeeded"
    results as denied in core.audit_event. Proves a benign result still
    records outcome="success", and an actual rejection ("quarantined")
    still records outcome="denied"."""
    from hashlib import sha256
    import json

    from modules.service_cases.domain import canonical_hash, wire_time
    from tests.modules.service_cases.conftest import RECEIPT_EVIDENCE, WEBHOOK_PROVIDER, WEBHOOK_SECRET, webhook_signature
    from workers.tasks.service_cases.consumer import M13EventConsumer

    envelope = {
        "event_id": str(uuid4()), "event_type": "customer.created",
        "schema_version": "1.0.0", "tenant_id": TENANT, "producer": "M01", "aggregate_type": "customer",
        "aggregate_id": CUSTOMER_ID, "aggregate_version": 1, "sequence_no": 1,
        "occurred_at": "2026-12-22T00:00:00.000000Z", "emitted_at": "2026-12-22T00:00:00.000000Z",
        "correlation_id": str(uuid4()), "causation_id": None,
        "idempotency_key": "audit-outcome-ik-1", "classification": "internal",
        "payload": {"customer_id": CUSTOMER_ID, "marketing_attribution_id": None},
    }
    envelope = {**envelope, "payload_sha256": canonical_hash(envelope["payload"])}
    consumed = M13EventConsumer(PostgresRepository(pg.dsn)).consume(envelope)
    assert consumed.result_code == "acknowledged_no_projection"

    benign = next(pg.db.execute(
        "SELECT outcome FROM core.audit_event WHERE tenant_id=%s AND action=%s", (TENANT, "m13.consume.customer.created"),
    ))
    assert benign["outcome"] == "success"

    service = _build_service(pg.dsn)
    service.object_assets.add(TENANT, RECEIPT_EVIDENCE)
    service.integration_keys.add(TENANT, WEBHOOK_PROVIDER, WEBHOOK_SECRET)
    body = {
        "event_id": str(uuid4()), "response_id": str(uuid4()), "provider_message_ref": "no-such-attempt",
        "provider_status": "delivered", "provider_occurred_at": wire_time(utc_now()), "provider_receipt_asset_id": RECEIPT_EVIDENCE,
    }
    raw_body = json.dumps(body, sort_keys=True).encode("utf-8")
    timestamp = str(int(utc_now().timestamp()))
    nonce = sha256(b"audit-outcome-quarantine-nonce").hexdigest()
    signature = webhook_signature(WEBHOOK_SECRET, timestamp, nonce, raw_body)
    quarantined = service.receive_service_response_receipt(
        messaging_adapter, body, provider=WEBHOOK_PROVIDER, idempotency_key="audit-outcome-quarantine-001",
        webhook_timestamp=timestamp, webhook_nonce=nonce, signature=signature, raw_body=raw_body,
    ).data
    assert quarantined["status"] == "quarantined"

    denied = next(pg.db.execute(
        "SELECT outcome FROM core.audit_event WHERE tenant_id=%s AND action=%s AND resource_id=%s",
        (TENANT, "m13.receive_service_response_receipt", quarantined["receipt_id"]),
    ))
    assert denied["outcome"] == "denied"


def test_new_process_recovers_one_problem_its_corrected_time_and_the_activity_list(pg):
    """UC-14 continuity records written by real commands, read by a repository that shares nothing."""
    from decimal import Decimal

    from modules.service_cases.activities import ActivityParticipant, AttendanceRevision, ServiceActivity
    from modules.service_cases.domain import ResearchRequest
    from modules.service_cases.repository import Scope

    service, agent, supervisor = _build_service(pg.dsn), _agent(), _supervisor()

    def act(command, *args, version, who=agent, **body):
        return command(who, *args, body, expected_version=version, idempotency_key=f"pg-{uuid4()}").data

    first = create_case(service, agent, "pg-continuity-001", customer_id=CUSTOMER_ID, category="billing").data
    second = create_case(service, agent, "pg-continuity-002", customer_id=CUSTOMER_ID, category="billing").data
    third = create_case(service, agent, "pg-continuity-003", customer_id=CUSTOMER_ID, category="billing").data
    case_id = first["id"]
    saved = act(service.save_case_progress, case_id, version=1, note="已核對原帳單", next_step="等待財會",
                next_step_due_at="2027-01-05T02:00:00Z", priority="high")
    back = act(service.return_service_case, case_id, version=saved["version"], who=supervisor,
               reason_code="missing_customer_answer", note="尚未回答")
    done = act(service.record_service_fulfillment, case_id, version=back["version"], occurred_at="2026-12-01T01:00:00Z",
               minutes_spent=18, outcome="request_addressed", outcome_summary="合成行政處理")
    fixed = act(service.correct_fulfillment_time, case_id, done["id"], version=back["version"] + 1, minutes_spent=15, reason="扣除等待")
    act(service.link_original_case, third["id"], version=1, original_case_id=second["id"], reason_code="same_problem")
    act(service.link_original_case, second["id"], version=1, original_case_id=case_id, reason_code="same_problem")

    now, publication_id, activity_id = utc_now(), str(uuid4()), str(uuid4())
    pg.db.execute("SET session_replication_role = replica")  # M08 owns this row. Only its identity matters here.
    pg.db.execute(
        "INSERT INTO publication.publication (tenant_id, id, recommendation_version_id, signature_id, bundle_sha256, queued_at, expires_at)"
        " VALUES (%s, %s, gen_random_uuid(), gen_random_uuid(), %s, %s, %s)", (TENANT, publication_id, "0" * 64, now, now),
    )
    pg.db.execute("SET session_replication_role = origin")
    activity = ServiceActivity(
        activity_id, TENANT, 1, now, now, "planned", "合成說明會", now, publication_id, str(uuid4()), AGENT, Decimal("3000.5"), "TWD",
        [ActivityParticipant(CUSTOMER_ID, str(uuid4()), str(uuid4()), str(uuid4()))],
    )

    def extend(state):
        state.activities[TENANT, activity_id] = activity
        case = state.cases[TENANT, case_id]
        case.research_request = ResearchRequest("合成問題", "合成範圍", AGENT, now)
        case.replacement_publication_id, case.activity_id = publication_id, activity_id
        case.delivery_id, case.delivery_state, case.delivery_affected_at = str(uuid4()), "failed", now
        case.version += 1

    service.repository.atomic(extend, scope=Scope(TENANT))

    def attend(state):
        row = state.activities[TENANT, activity_id]
        row.participants[0].revisions.append(AttendanceRevision("attended", "declined", "依簽到", FIXTURE_ASSET_ID, None, AGENT, now))
        row.version += 1

    service.repository.atomic(attend, scope=Scope(TENANT))
    expected = service.repository.read(lambda state: state, scope=Scope(TENANT))

    restarted = _build_service(pg.dsn)
    actual = restarted.repository.read(lambda state: state, scope=Scope(TENANT))
    assert actual.cases == expected.cases and actual.activities == expected.activities
    assert actual.fulfillments == expected.fulfillments and actual.sla_events == expected.sla_events
    assert actual.activities[TENANT, activity_id].budget_amount == Decimal("3000.5")
    assert actual.activities[TENANT, activity_id].participants[0].attendance == "attended"
    context = restarted.get_service_case(agent, case_id).data["context"]
    assert (context["progress"]["next_step"], context["progress"]["next_step_due_at"]) == ("等待財會", "2027-01-05T02:00:00.000000Z")
    assert {(row["id"], row["relation"]) for row in context["related_cases"]} == {(second["id"], "joined"), (third["id"], "joined")}
    assert context["research"]["request"]["question"] == "合成問題"
    rows = restarted.list_service_fulfillments(agent, case_id).data["items"]
    assert [(row["id"], row["minutes_spent"], row["superseded_by"]) for row in rows] == [(done["id"], 18, fixed["id"]), (fixed["id"], 15, None)]
    # The database keeps one correction per entry and the joined case closed, whatever writes to it.
    with pytest.raises(psycopg.errors.CheckViolation):
        pg.db.execute("UPDATE support.case_file SET status='assigned' WHERE id=%s", (second["id"],))
    with pytest.raises(psycopg.errors.UniqueViolation):
        pg.db.execute(
            "INSERT INTO support.fulfillment (tenant_id, id, case_id, actor_id, occurred_at, recorded_at, minutes_spent, outcome,"
            " outcome_summary, source_minutes, correction_reason, corrects_id) VALUES (%s, gen_random_uuid(), %s, %s, now(), now(), 9,"
            " 'request_addressed', 'x', 18, 'x', %s)", (TENANT, case_id, AGENT, done["id"]),
        )
