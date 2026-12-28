"""UX5-LEDGER: payment batches and cost records keep their rules in PostgreSQL and after a restart.

The UC-15-C, E and F cases of qa/test_ux_v5_ledger.py run again here through the same mounted routes, with
``runtime.m14_spending_storage`` set. The cases below them cover what only a database can show. The
disposable cluster is the one of tests/diagnostics/test_ux5_finance_control_persistence.py. A missing
PostgreSQL toolchain fails there, never skips. Rail, supplier master, vouchers and evidence stay synthetic.
"""
from __future__ import annotations

import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "apps/api/src"), str(ROOT), str(ROOT / "qa")]

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import errors, sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.finance_control import plugin
from modules.payables.postgres_repository import PostgresConfig
from test_ux_v5_ledger import (  # noqa: F401 (the shared cases run again on this module's ``desk``)
    CHECKER, MAKER, PAID, Desk, PaymentResult, dual_role, ok, refused,
    test_c_e01_a_lookalike_claim_is_held_until_someone_compares_it,
    test_c_e02_a_changed_account_stops_the_release_until_it_is_verified,
    test_c_e02_a_crash_after_authorization_leaves_an_instruction_to_look_up,
    test_c_e02_a_definite_failure_frees_the_claim_and_keeps_the_old_batch,
    test_c_e02_a_payment_the_rail_never_ran_is_resent_with_the_same_instruction,
    test_c_e02_an_inquiry_that_overtakes_the_submission_does_not_hide_its_result,
    test_c_e02_an_unknown_payment_is_only_looked_up, test_c_n01_a_claim_is_paid_once_and_carries_its_bank_line,
    test_c_n01_the_preparer_never_releases_money, test_c_only_approved_claims_enter_a_batch,
    test_c_roles_versions_and_tenants_are_checked_on_the_server,
    test_e_e01_missing_usage_stays_unallocated_until_a_source_or_an_approved_substitute,
    test_e_e02_a_disposal_or_deposit_refund_is_only_a_request_until_approved_with_proof,
    test_e_e02_a_returned_registration_releases_the_cost_for_the_right_record,
    test_e_n01_a_shared_cost_is_split_once_and_adds_up_to_its_source,
    test_e_n01_budget_keeps_paid_committed_and_forecast_apart,
    test_f_n01_the_close_names_open_payables_and_unpaid_approvals,
    test_lists_page_and_filter_without_leaking_other_input,
)
from tests.diagnostics.test_ux5_finance_control_persistence import apply, cluster  # noqa: F401 (fixture)

SCHEMA = ROOT / "database/proposals/ux-v5/ledger/spending-persistence.sql"
TABLES = ("finance.payable", "finance.payable_history", "finance.spending_record", "finance.spending_revision",
          "finance.payment_instruction", "finance.cost_claim", "core.idempotency_record", "core.outbox")


class Chain:
    """longhao_m14 cannot read core.audit_event. A host resolves the previous hash for it."""

    @staticmethod
    def lock_prior_hash(db, tenant):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(tenant),))
        return db.execute("SELECT core.synthetic_prior_hash()").fetchone()[0]


@pytest.fixture(scope="module")
def template(cluster):
    """The central migrations and both ledger supplements, in one database."""
    name = cluster.database("supplemented")
    tenant = PERSONAS_BY_KEY[MAKER].principal().tenant_id
    with cluster.connect(name, autocommit=True) as db:
        apply(db, SCHEMA)
        db.execute("""
            CREATE FUNCTION core.synthetic_prior_hash() RETURNS text LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog
            AS $$ SELECT event_hash FROM core.audit_event WHERE tenant_id=core.current_tenant_id()
                  ORDER BY created_at DESC, id DESC LIMIT 1 $$;
            CREATE FUNCTION core.synthetic_fault() RETURNS trigger LANGUAGE plpgsql AS
            $$ BEGIN RAISE EXCEPTION 'synthetic fault'; END $$;
        """)
        db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, 'spending') ON CONFLICT DO NOTHING", (tenant,))
        for key in (MAKER, CHECKER):
            actor = PERSONAS_BY_KEY[key].principal()
            db.execute("""
                INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label, role_codes)
                VALUES (%s, %s, %s, 'human', 'synthetic', %s)
                ON CONFLICT (tenant_id, id) DO UPDATE SET role_codes = EXCLUDED.role_codes
            """, (tenant, actor.actor_id, f"spending-{key}", Jsonb(sorted(actor.roles))))
    return name


class StoredDesk(Desk):
    def __init__(self, client, runtime, pg):
        super().__init__(client, runtime)
        self.pg = pg

    def snapshot(self):
        return {name: self.pg.admin(sql.SQL("SELECT to_jsonb(t)::text FROM {} t ORDER BY 1").format(
            sql.Identifier(*name.split(".")))) for name in TABLES}

    def last_outcome(self):
        return self.pg.admin("SELECT outcome FROM core.audit_event ORDER BY created_at DESC, id DESC LIMIT 1")[0][0]


@pytest.fixture
def pg(cluster, template, monkeypatch):
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    name = cluster.database(template)
    clients = []

    def admin(query, params=()):
        with cluster.connect(name, autocommit=True) as db:
            cursor = db.execute(query, params)
            return cursor.fetchall() if cursor.description else []

    def process(like=None, dbname=name):
        """A new application on the same database, or on a copy of it. ``like``, the outside world, does not restart."""
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
        runtime.m14_spending_storage = PostgresConfig(
            make_conninfo(host=cluster.root, port=5432, dbname=dbname, user="fixture_m14"), Chain())
        plugin.register(runtime)
        client = TestClient(create_app(runtime))
        client.__enter__()
        clients.append(client)
        desk = StoredDesk(client, runtime, SimpleNamespace(admin=admin))
        if like is not None:
            service = desk.world.modules["M14"].services["spending"]
            desk.vouchers, desk.accounts, desk.rail = like.vouchers, like.accounts, like.rail
            service.payables.source, service.accounts, service.rail = like.vouchers, like.accounts, like.rail
        return desk

    yield SimpleNamespace(admin=admin, process=process, cluster=cluster, name=name)
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def desk(pg):
    return pg.process()


def views(desk):
    return {path: desk.get(path)["items"] for path in (
        "payables", "payment-batches", "cost-allocations", "budgets", "assets", "deposits")}


# ---- restart -------------------------------------------------------------------


def test_every_record_is_read_back_after_the_server_is_killed(desk, pg):
    first, second, third = desk.approved(), desk.approved("500.00", month=2), desk.approved("2000.00", month=3)
    desk.answers(first, PAID)
    desk.answers(second, TimeoutError("synthetic"))
    paid, unknown = desk.release(first), desk.release(second)
    ok(desk.decide("cost-allocations", ok(desk.allocation(first, "1", "2"), 201)))
    common = {"custodian_id": str(uuid4()), "reason_code": "register", "name": "合成項目"}
    ok(desk.post("assets", {**common, "payable_id": second["payable_id"], "useful_life_months": None,
                            "evidence_asset_id": desk.proof()}), 201)
    ok(desk.post("deposits", {**common, "payable_id": third["payable_id"], "maturity_date": "2027-01-01",
                              "evidence_asset_id": desk.proof()}), 201)
    ok(desk.post("budgets", {"cost_center": "research", "expense_category": "data", "period_start": "2026-01-01",
                             "period_end": "2026-12-31", "currency": "TWD", "amount": "2500.00", "reason_code": "annual",
                             "evidence_asset_id": desk.proof()}), 201)
    before = views(desk)
    assert all(before.values())
    pg.cluster.stop("immediate")
    pg.cluster.start()
    restarted = pg.process(desk)
    assert views(restarted) == before
    assert (paid["status"], unknown["status"]) == ("paid", "unknown")
    # Work goes on from what was stored, not from what a process remembered.
    desk.answers(second, PAID)
    [row] = [row for row in before["payment-batches"] if row["id"] == unknown["id"]]
    assert ok(restarted.step("payment-batches", row, "inquiry"))["status"] == "paid"
    assert len(desk.rail.submissions) == 2


def test_a_resent_release_never_pays_again_even_from_another_process(desk, pg):
    payable = desk.approved()
    desk.answers(payable, PAID)
    batch = ok(desk.batch(payable), 201)
    body, key = {"decision": "approve", "reason_code": "synthetic_review"}, str(uuid4())
    done = ok(desk.step("payment-batches", batch, "approval", body, key=key))
    before = desk.snapshot()
    replay = pg.process(desk).step("payment-batches", batch, "approval", body, key=key)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json()["id"] == batch["id"]
    refused(desk.step("payment-batches", batch, "approval", {**body, "reason_code": "other"}, key=key), 409,
            "IDEMPOTENCY_PAYLOAD_CONFLICT")
    assert desk.snapshot() == before and desk.rail.submissions == [done["items"][0]["instruction_key"]]


def test_a_crash_before_the_answer_is_stored_leaves_only_an_inquiry(desk, pg, monkeypatch):
    payable = desk.approved()
    desk.answers(payable, PAID)
    batch = ok(desk.batch(payable), 201)
    key, body = str(uuid4()), {"decision": "approve", "reason_code": "synthetic_review"}
    submit = desk.rail.submit

    def paid_then_gone(*args):
        submit(*args)
        raise RuntimeError("synthetic crash after the rail accepted the payment")

    with monkeypatch.context() as crash:
        crash.setattr(desk.rail, "submit", paid_then_gone)
        with pytest.raises(RuntimeError):
            desk.step("payment-batches", batch, "approval", body, key=key)
    other = pg.process(desk)
    held = other.get(f"payment-batches/{batch['id']}")
    assert (held["status"], held["items"][0]["status"], held["items"][0]["checks"]) == ("unknown", "submitted", [])
    # The operator's client retries the lost release, tries a new batch, then asks about the original.
    assert other.step("payment-batches", batch, "approval", body, key=key).headers["idempotency-replayed"] == "true"
    refused(other.batch(payable), 409, "PAYMENT_ALREADY_INSTRUCTED")
    done = ok(other.step("payment-batches", held, "inquiry", actor=MAKER))
    assert done["status"] == "paid" and [row["action"] for row in done["items"][0]["checks"]] == ["inquiry"]
    assert desk.rail.submissions == [held["items"][0]["instruction_key"]]


# ---- the database goes back, the rail and the payment journal do not -----------------


def journal(desk):
    return desk.world.modules["M14"].services["spending"].journal


@pytest.mark.parametrize("point", ["after_result", "before_approval", "before_batch"])
def test_a_restored_database_copy_never_pays_again(desk, pg, point):
    """G17 on three physical copies of the database. The replay uses the keys and bodies of the first run."""
    payable = desk.approved()
    desk.answers(payable, PAID)
    create = {"payable_ids": [payable["payable_id"]], "planned_payment_date": "2026-04-01"}
    approve, keys = {"decision": "approve", "reason_code": "synthetic_review"}, (str(uuid4()), str(uuid4()))
    copies = {"before_batch": pg.cluster.database(pg.name)}
    batch = ok(desk.post("payment-batches", create, key=keys[0]), 201)
    copies["before_approval"] = pg.cluster.database(pg.name)
    paid = ok(desk.step("payment-batches", batch, "approval", approve, key=keys[1]))
    copies["after_result"] = pg.cluster.database(pg.name)
    restored = pg.process(desk, copies[point])
    assert journal(restored) is not journal(desk) and journal(restored).path == journal(desk).path
    again = restored.post("payment-batches", create, key=keys[0])
    assert ok(again, 201)["id"] == batch["id"]
    assert (again.headers["idempotency-replayed"] == "true") == (point != "before_batch")
    released = restored.step("payment-batches", again.json(), "approval", approve, key=keys[1])
    assert (released.headers["idempotency-replayed"] == "true") == (point == "after_result")
    view = restored.get(f"payment-batches/{batch['id']}")
    assert (view["status"], view["items"][0]["bank_line_ref"]) == ("paid", "bank-1")
    assert view["items"][0]["instruction_key"] == paid["items"][0]["instruction_key"]
    assert desk.rail.submissions == [paid["items"][0]["instruction_key"]]
    if point != "after_result":
        assert [row["action"] for row in view["items"][0]["checks"]] == ["inquiry"]


def test_a_payment_lost_mid_answer_is_found_from_an_older_copy(desk, pg, monkeypatch):
    payable = desk.approved()
    copy = pg.cluster.database(pg.name)
    desk.answers(payable, PAID)
    submit = desk.rail.submit

    def paid_then_gone(*args):
        submit(*args)
        raise RuntimeError("synthetic crash after the rail accepted the payment")

    with monkeypatch.context() as crash:
        crash.setattr(desk.rail, "submit", paid_then_gone)
        with pytest.raises(RuntimeError):
            desk.release(payable)
    restored = pg.process(desk, copy)
    # A changed account in the meantime neither receives the money nor the credit for it.
    desk.account(UUID(payable["voucher"]["supplier_id"]), 2, masked="****7799")
    found = restored.release(payable)
    assert (found["status"], found["items"][0]["masked_account"]) == ("paid", "****1234")
    assert len(desk.rail.submissions) == 1


def test_a_lost_journal_stops_payments_in_every_new_process(desk, pg):
    first, second = desk.approved(), desk.approved(month=2)
    desk.answers(first, PAID)
    desk.answers(second, PAID)
    desk.release(first)
    journal(desk).path.unlink()
    held = pg.process(desk).release(second)
    assert held["status"] == "repair_required" and held["items"][0]["checks"][-1]["reason_code"] == "payment_history_missing"
    assert len(desk.rail.submissions) == 1


@pytest.mark.parametrize("rail_remembers", [True, False])
def test_database_and_journal_rolled_back_together_send_nothing_in_lookup_mode(desk, pg, monkeypatch, tmp_path, rail_remembers):
    """Neither copy knows the payment, and a rail that dropped its history denies it. Only the operator's setting is left."""
    first = desk.approved()
    copy, old = pg.cluster.database(pg.name), tmp_path / "journal-before-payment"
    desk.answers(first, PAID)
    assert not journal(desk).entries(desk.tenant, first["payable_id"])
    shutil.copy(journal(desk).path, old)
    paid = desk.release(first)
    shutil.copy(old, journal(desk).path)
    if not rail_remembers:
        desk.rail.received.clear()
    monkeypatch.setenv("LONGHAO_SPENDING_LOOKUP_ONLY", "1")
    restored = pg.process(desk, copy)
    held = restored.release(first)
    # Counted keys: the rebuilt batch asks about the very instruction that was paid.
    assert held["items"][0]["instruction_key"] == paid["items"][0]["instruction_key"]
    assert (held["status"], held["items"][0]["bank_line_ref"]) == ("unknown" if rail_remembers else "repair_required", None)
    assert held["items"][0]["checks"][-1]["reason_code"] == (
        "payment_terms_unproven" if rail_remembers else "payment_lookup_only")
    proof = {"payable_id": first["payable_id"], "reason_code": "rail_denies", "evidence_asset_id": restored.proof()}
    refused(restored.step("payment-batches", held, "resubmission", proof), 409, "PAYMENT_RESEND_BLOCKED")
    # A restart keeps the setting, and another payable is held as well.
    second = pg.process(desk, copy)
    refused(second.step("payment-batches", held, "resubmission", proof), 409, "PAYMENT_RESEND_BLOCKED")
    other = second.approved(month=2)
    desk.answers(other, PAID)
    assert second.release(other)["items"][0]["checks"][-1]["reason_code"] == "payment_lookup_only"
    assert desk.rail.submissions == [paid["items"][0]["instruction_key"]]


# ---- two people at once ---------------------------------------------------------


def together(*calls):
    barrier = Barrier(len(calls), timeout=20)

    def run(call):
        barrier.wait()
        return call()

    with ThreadPoolExecutor(len(calls)) as pool:
        return sorted(pool.map(run, calls), key=lambda reply: reply.status_code)


def test_two_processes_release_one_batch_once(desk, pg):
    payable = desk.approved()
    desk.answers(payable, PAID)
    batch, other = ok(desk.batch(payable), 201), pg.process(desk)
    won, lost = together(lambda: desk.decide("payment-batches", batch), lambda: other.decide("payment-batches", batch))
    assert ok(won)["status"] == "paid"
    assert (lost.status_code, lost.json()["code"]) in ((412, "STALE_AGGREGATE_VERSION"), (409, "SPENDING_STATE_CONFLICT"))
    assert len(desk.rail.submissions) == 1


def test_two_processes_put_one_payable_in_one_batch(desk, pg):
    payable, other = desk.approved(), pg.process(desk)
    won, lost = together(lambda: desk.batch(payable), lambda: other.batch(payable))
    assert refused(lost, 409, "PAYMENT_ALREADY_INSTRUCTED")["detail"] == ok(won, 201)["id"]
    assert pg.admin("SELECT count(*) FROM finance.payment_instruction") == [(1,)]


def test_two_processes_record_one_cost_once(desk, pg):
    payable, other = desk.approved(), pg.process(desk)
    asset = {"payable_id": payable["payable_id"], "name": "合成設備", "custodian_id": str(uuid4()), "reason_code": "x",
             "useful_life_months": None, "evidence_asset_id": other.proof()}
    won, lost = together(lambda: desk.allocation(payable, "1"), lambda: other.post("assets", asset))
    assert won.status_code == 201
    refused(lost, 409, "COST_ALREADY_RECORDED")
    assert pg.admin("SELECT count(*) FROM finance.spending_record") == [(1,)] == pg.admin("SELECT count(*) FROM finance.cost_claim")


def test_a_stale_version_changes_nothing(desk):
    payable = desk.approved()
    batch = ok(desk.batch(payable), 201)
    allocation = ok(desk.allocation(payable, "1", None), 201)
    revised = ok(desk.step("cost-allocations", allocation, "revision", desk.method("1", "1"), MAKER))
    ok(desk.decide("payment-batches", batch, "return"))
    before = desk.snapshot()
    refused(desk.decide("payment-batches", batch), 412, "STALE_AGGREGATE_VERSION")
    refused(desk.decide("cost-allocations", {**revised, "version": allocation["version"]}), 412, "STALE_AGGREGATE_VERSION")
    assert desk.snapshot() == before and not desk.rail.submissions


# ---- what the database refuses by itself ------------------------------------------


def as_module(pg, tenant, query, params=()):
    with pg.cluster.connect(pg.name, user="fixture_m14") as db:
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
        cursor = db.execute(query, params)
        return cursor.fetchall() if cursor.description else cursor.rowcount


def test_the_database_keeps_one_live_payment_and_a_fixed_instruction(desk, pg):
    payable = desk.approved()
    batch = desk.release(payable)
    copy = """
        INSERT INTO finance.payment_instruction (tenant_id, instruction_key, batch_id, payable_id, supplier_id, supplier_version,
            masked_account, amount, currency, live, status, attempts)
        SELECT tenant_id, gen_random_uuid(), %s, payable_id, supplier_id, supplier_version, masked_account, amount + %s, currency,
            true, 'pending', 0 FROM finance.payment_instruction
    """
    # Another batch that is still open, so only the payable itself can be in the way.
    second = ok(desk.batch(desk.approved(month=2)), 201)
    as_module(pg, desk.tenant, "SELECT 1")
    with pytest.raises(errors.UniqueViolation, match="ux_m14_payment_instruction_live"):
        as_module(pg, desk.tenant, copy + " WHERE batch_id=%s", (second["id"], 0, batch["id"]))
    with pytest.raises(errors.CheckViolation, match="approved payable"):
        as_module(pg, desk.tenant, copy + " WHERE batch_id=%s", (second["id"], 1, batch["id"]))
    for change, error in (("amount = 1", errors.InsufficientPrivilege), ("live = false", errors.CheckViolation),
                          ("status = 'submitted', attempts = 2", errors.CheckViolation), ("status = 'confirmed'", errors.CheckViolation)):
        with pytest.raises(error):
            as_module(pg, desk.tenant, f"UPDATE finance.payment_instruction SET {change} WHERE batch_id=%s", (batch["id"],))
    assert desk.get(f"payment-batches/{batch['id']}") == batch


def test_the_database_keeps_one_cost_record_and_every_revision(desk, pg):
    payable = desk.approved()
    ok(desk.allocation(payable, "1"), 201)
    with pytest.raises(errors.UniqueViolation):
        as_module(pg, desk.tenant, "UPDATE finance.cost_claim SET kind='finance_asset'")
    for query in ("UPDATE finance.spending_revision SET operation='x'", "DELETE FROM finance.spending_revision"):
        with pytest.raises(errors.InsufficientPrivilege):
            as_module(pg, desk.tenant, query)
        with pytest.raises(errors.CheckViolation, match="append-only"):
            pg.admin(query)
    [(approved,)] = pg.admin("""
        SELECT jsonb_set(jsonb_set(state, '{status}', '"approved"'), '{method,approved_by}', state #> '{method,prepared_by}')
        FROM finance.spending_revision""")
    maker = PERSONAS_BY_KEY[MAKER].principal().actor_id
    with pytest.raises(errors.CheckViolation, match="spending_maker_checker"):
        pg.admin("""INSERT INTO finance.spending_revision (tenant_id, kind, record_id, version, recorded_by, operation, state)
                    SELECT tenant_id, kind, record_id, 2, %s, 'forged', %s FROM finance.spending_revision""", (maker, Jsonb(approved)))


def test_other_tenants_and_other_modules_see_nothing(desk, pg):
    ok(desk.allocation(desk.approved(), "1"), 201)
    desk.release(desk.approved(month=2))
    for table in TABLES[2:6]:
        name = sql.Identifier(*table.split("."))
        assert as_module(pg, desk.tenant, sql.SQL("SELECT 1 FROM {}").format(name))
        assert as_module(pg, uuid4(), sql.SQL("SELECT 1 FROM {}").format(name)) == []
        with pg.cluster.connect(pg.name, user="fixture_m12") as db, pytest.raises(errors.InsufficientPrivilege):
            db.execute(sql.SQL("SELECT 1 FROM {}").format(name))


# ---- failures -------------------------------------------------------------------


@pytest.mark.parametrize("table", ["finance.spending_record", "finance.spending_revision", "finance.payment_instruction",
                                   "core.idempotency_record", "core.outbox", "core.audit_event"])
def test_a_failed_write_leaves_nothing_and_the_same_command_succeeds_later(desk, pg, table):
    payable, key = desk.approved(), str(uuid4())
    body = {"payable_ids": [payable["payable_id"]], "planned_payment_date": "2026-04-01"}
    before, target = desk.snapshot(), sql.Identifier(*table.split("."))
    pg.admin(sql.SQL("CREATE TRIGGER fault AFTER INSERT ON {} FOR EACH ROW EXECUTE FUNCTION core.synthetic_fault()").format(target))
    refused(desk.post("payment-batches", body, key=key), 503, "PAYABLE_PERSISTENCE_UNAVAILABLE")
    pg.admin(sql.SQL("DROP TRIGGER fault ON {}").format(target))
    assert desk.snapshot() == before
    reply = desk.post("payment-batches", body, key=key)
    assert ok(reply, 201)["item_count"] == 1 and reply.headers["idempotency-replayed"] == "false"


def test_a_stopped_database_is_an_outage_and_not_an_empty_list(desk, pg):
    desk.batch(desk.approved())
    pg.cluster.stop("immediate")
    try:
        reply = desk.client.get("/api/v1/finance/payment-batches", headers={"Authorization": PERSONAS_BY_KEY[CHECKER].authorization})
        refused(reply, 503, "PAYABLE_PERSISTENCE_UNAVAILABLE")
    finally:
        pg.cluster.start()
    assert len(desk.get("payment-batches")["items"]) == 1


def test_a_database_without_these_tables_is_refused(desk, pg):
    pg.admin("DROP TABLE finance.cost_claim")
    reply = desk.client.get("/api/v1/finance/payables", headers={"Authorization": PERSONAS_BY_KEY[CHECKER].authorization})
    refused(reply, 503, "PAYABLE_PERSISTENCE_UNAVAILABLE")


def test_amounts_are_stored_exactly(desk, pg):
    payable = desk.approved("999.98")
    desk.batch(payable)
    [(amount, state)] = pg.admin("SELECT i.amount, r.state FROM finance.payment_instruction i JOIN finance.spending_revision r "
                                 "ON (r.tenant_id, r.record_id) = (i.tenant_id, i.batch_id)")
    assert amount == Decimal(state["total"]["amount"]) == Decimal(payable["voucher"]["gross"]["amount"])
    assert state["items"][0]["payable_id"] == str(UUID(payable["payable_id"]))
