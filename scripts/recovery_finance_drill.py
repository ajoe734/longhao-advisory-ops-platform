"""G17. Disposable M14 PostgreSQL, synthetic commands and independent fake rails."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha256
from inspect import unwrap
import json
import os
from pathlib import Path
import shutil
import subprocess
from time import perf_counter
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from modules.crm.domain import utc_now, wire_time
from modules.finance_control.domain import ConflictError, ForbiddenError, NotFoundError
from scripts.recovery_drill import (
    DrillError, FORMAT_VERSION, SOURCES, _damage, _elapsed_ms, _require, _verify_manifest,
)
from tests.diagnostics import test_ux5_finance_control_persistence as ledger
from tests.modules.finance import test_ux5_spending_postgres as spending
from tests.modules.finance_control import test_ux5_postgres_persistence as control

DUMP, BALANCES = SOURCES["finance"]
ORIGINAL, CHANGED = "provider-key-1", "provider-key-2"


def _measure(cluster, name):
    counts, amounts, digests = {}, {}, {}
    with cluster.connect(name) as db:
        db.execute("SET LOCAL timezone = 'UTC'")
        tables = db.execute("""
            SELECT table_name, array_agg(column_name::text ORDER BY column_name) FILTER (WHERE data_type='numeric')
            FROM information_schema.columns WHERE table_schema='finance'
            GROUP BY table_name ORDER BY table_name
        """).fetchall()
        for table, columns in tables:
            totals = [sql.SQL("coalesce(sum({}),0)").format(sql.Identifier(col)) for col in columns or []]
            query = sql.SQL("SELECT {} FROM finance.{} t").format(sql.SQL(",").join([
                sql.SQL("count(*)"), sql.SQL("string_agg(to_jsonb(t)::text, E'\\n' ORDER BY to_jsonb(t)::text)"),
                *totals,
            ]), sql.Identifier(table))
            count, rows, *values = db.execute(query).fetchone()
            counts[table] = count
            digests[table] = sha256((rows or "").encode()).hexdigest()
            if columns:
                amounts[table] = dict(zip(columns, map(str, values), strict=True))
        invalid = db.execute("""
            SELECT 1 FROM finance.journal j FULL JOIN finance.journal_line l
              ON (j.tenant_id,j.id)=(l.tenant_id,l.journal_id)
            GROUP BY j.tenant_id,j.id HAVING j.id IS NULL OR count(l.id)=0
                OR sum(debit)<>sum(credit) OR sum(debit)<=0
        """).fetchone()
        _require(not invalid, "unbalanced_journal")
    return {"counts": counts, "amounts": amounts, "records_sha256": digests}


@dataclass
class Archive:
    folder: Path
    trusted: dict
    before: dict
    point: str
    backup_ms: float


def _tool(cluster, tool, *args, data=None):
    return subprocess.run([Path(cluster.ctl[0]).with_name(tool), "-h", cluster.root, "-p", "5432",
                           "-U", "postgres", "-w", *args], env=cluster.env, input=data,
                          capture_output=True, check=True).stdout


def _backup(cluster, name, label):
    folder = Path(cluster.root) / label
    folder.mkdir()
    point = wire_time(utc_now())
    before = _measure(cluster, name)
    start = perf_counter()
    dump = _tool(cluster, "pg_dump", "-Fc", name)
    _require(dump.startswith(b"PGDMP"), "invalid_dump")
    files = {DUMP: dump, BALANCES: json.dumps(before, sort_keys=True).encode()}
    trusted = {"format_version": FORMAT_VERSION,
               "sha256": {key: sha256(value).hexdigest() for key, value in files.items()}}
    for key, value in files.items():
        (folder / key).write_bytes(value)
    (folder / "manifest.json").write_text(json.dumps(trusted), encoding="utf-8")
    return Archive(folder, trusted, before, point, _elapsed_ms(start))


def _restore(cluster, archive, fault=None):
    start = perf_counter()
    if fault and fault != "restore-failed":
        _damage(archive.folder, fault, dataset="finance")
    _verify_manifest(archive.folder, archive.trusted, "finance")
    files = {}
    for key, digest in archive.trusted["sha256"].items():
        try:
            files[key] = (archive.folder / key).read_bytes()
        except FileNotFoundError:
            raise DrillError(f"missing:{key}") from None
        _require(sha256(files[key]).hexdigest() == digest, f"corrupt:{key}")
    name = "restored_" + uuid4().hex
    with cluster.connect("postgres", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            if fault == "restore-failed":
                with cluster.connect(name) as db:
                    db.execute("CREATE SCHEMA finance")
            try:
                _tool(cluster, "pg_restore", "--single-transaction", "--exit-on-error", "-d", name,
                      data=files[DUMP])
            except subprocess.CalledProcessError as error:
                with cluster.connect(name) as db:
                    _require(not db.execute("SELECT 1 FROM pg_tables WHERE schemaname IN ('core','finance')").fetchone(),
                             "partial_restore")
                if b'schema "finance" already exists' in error.stderr:
                    raise DrillError("pg_restore_schema_conflict") from None
                raise
            _require(not fault, "unexpected_restore_success")
            restored = _measure(cluster, name)
            _require(restored == archive.before == json.loads(files[BALANCES]), "restored_state_mismatch")
        except BaseException:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
            raise
    return name, {"before": archive.before, "restored": restored, "backup": archive.trusted,
                  "recovery_point_utc": archive.point, "backup_ms": archive.backup_ms,
                  "restore_and_verify_ms": _elapsed_ms(start)}


def _execute(desk, refund, key, actor=control.PAYER):
    return desk.call("execute_refund", actor, refund.id, {
        "approval_record_id": refund.id, "original_payment_id": refund.original_payment_id,
        "provider_idempotency_key": key, "last_provider_status": "not_submitted",
    }, expected_version=refund.version, key=str(uuid4()))


class Provider(ledger.FakeRefundProvider):
    def __init__(self):
        super().__init__()
        self.on_accept = None
        self.queries = []
        self.transfers = []

    def query(self, idempotency_key):
        self.queries.append(idempotency_key)
        return super().query(idempotency_key)

    def submit(self, idempotency_key, amount, currency, reference):
        result = super().submit(idempotency_key, amount, currency, reference)
        self.transfers.append((amount, currency, reference))
        if self.on_accept:
            self.on_accept()
            self.on_accept = None
        return result


def _refund_backups(pg):
    # A real foreign actor must exist for the denial audit FK.
    with pg.cluster.connect(pg.name) as db:
        db.execute("""INSERT INTO core.actor (tenant_id,id,subject_ref,actor_type,display_label,role_codes)
                      SELECT %s,id,subject_ref,actor_type,display_label,role_codes FROM core.actor
                      WHERE tenant_id=%s AND id=%s""", (control.OTHER, control.TENANT, control.WORKER))
    desk = unwrap(control.desk)(pg)
    invoice, payment = desk.paid([(1, "100", "5")], "TWD", "psp-1")
    draft = desk.call("request_refund", control.OPERATOR, desk.draft(invoice, payment, [(0, None, "40", "0", "0")]))
    uid = draft["id"]
    desk.call("approve_refund", control.REVIEWER, uid, {
        "decision": "approve", "reason_code": "ok", "evidence_asset_ids": [control.ASSET],
    }, expected_version=draft["version"])
    images = {}

    def capture(label):
        images[label] = _backup(pg.cluster, pg.name, label)

    capture("approved")
    provider = Provider()
    desk.service.refund_provider = provider
    provider.register(ORIGINAL, "timeout")
    # Rail has accepted, phase 3 has not yet recorded the timeout.
    provider.on_accept = lambda: capture("submitted")
    result = _execute(desk, desk.state.refunds[control.TENANT, uid], ORIGINAL)
    _require(result["state"] == "reconciliation_required", "timeout_expected")
    capture("reconciliation_required")
    provider.register(ORIGINAL, ledger.RefundProviderResult("confirmed", "rail-original", control.NOW))
    provider.register(CHANGED, ledger.RefundProviderResult("confirmed", "rail-second", control.NOW))
    return uid, images, provider


def _posted(cluster, name):
    with cluster.connect(name) as db:
        count, debit, credit = db.execute("""SELECT count(DISTINCT journal_id), coalesce(sum(debit),0), coalesce(sum(credit),0)
                                             FROM finance.journal_line""").fetchone()
    return {"journals": count, "debit": format(debit.normalize(), "f"), "credit": format(credit.normalize(), "f")}


def _refund_replay(cluster, name, uid, provider, point, key):
    desk = control.Durable(SimpleNamespace(cluster=cluster, name=name, admin=None))
    desk.service.refund_provider = provider
    row = desk.state.refunds[control.TENANT, uid]
    _require(row.status == point and row.provider_idempotency_key == (None if point == "approved" else ORIGINAL),
             "wrong_refund_point")
    denied = []
    for actor, error in ((replace(control.PAYER, roles=frozenset()), ForbiddenError),
                         (replace(control.PAYER, tenant_id=control.OTHER), NotFoundError)):
        try:
            _execute(desk, row, key, actor)
        except error as rejection:
            denied.append(rejection.code)
    _require(denied == ["forbidden", "resource_not_found"] and provider.queries == [ORIGINAL]
             and provider.submit_calls == [ORIGINAL], "isolation_failed")
    try:
        outcome = _execute(desk, row, key)["state"]
    except ConflictError as error:
        outcome = error.code
    _require(len(set(provider.transfers)) == 1, "refund_terms_changed")
    if key == ORIGINAL:
        _require(provider.queries == [ORIGINAL, ORIGINAL] and provider.submit_calls == [ORIGINAL]
                 and outcome == "accounting_adjusted", "refund_replay_failed")
    else:
        _require(provider.queries == provider.submit_calls == [ORIGINAL]
                 and outcome == "provider_idempotency_key_mismatch", "refund_key_not_enforced")
    entry = desk.service.refund_journal.inspect(control.TENANT, uid)
    _require(entry.provider_key == ORIGINAL and entry.provider_refund_ref == ("rail-original" if key == ORIGINAL else None),
             "refund_journal_not_independent")
    return {"outcome": outcome, "queries": provider.queries, "submissions": provider.submit_calls,
            "rejections": denied, **_posted(cluster, name)}


@contextmanager
def _cluster():
    binaries = ledger.binaries()
    _require(binaries is not None and os.geteuid() != 0 and all(
        os.access(binaries / tool, os.X_OK) for tool in ("initdb", "pg_ctl", "pg_dump", "pg_restore")
    ), "postgres_tools_required")
    with contextmanager(unwrap(ledger.cluster))() as cluster, pytest.MonkeyPatch.context() as settings:
        settings.setenv("XDG_STATE_HOME", cluster.root)
        settings.delenv("LONGHAO_SPENDING_LOOKUP_ONLY", raising=False)
        settings.delenv("LONGHAO_REFUND_LOOKUP_ONLY", raising=False)
        yield cluster, settings


def _supplier(pg, settings):
    desk = pg.process()
    payable = desk.approved()
    desk.answers(payable, spending.PAID)
    batch = spending.ok(desk.batch(payable), 201)
    journal = spending.journal(desk)
    _require(not journal.entries(desk.tenant, payable["payable_id"]), "unexpected_payment_history")
    old = journal.path.read_bytes()
    before = _backup(pg.cluster, pg.name, "before_release")
    command = str(uuid4())

    def release(process):
        return process.step("payment-batches", batch, "approval",
                            {"decision": "approve", "reason_code": "synthetic_review"}, key=command)

    paid = spending.ok(release(desk))
    instruction = paid["items"][0]["instruction_key"]
    after = _backup(pg.cluster, pg.name, "after_result")
    results = {}
    for label, archive in (("before_release", before), ("after_result", after), ("lookup_only", before)):
        name, report = _restore(pg.cluster, archive)
        if label == "lookup_only":
            journal.path.write_bytes(old)
            settings.setenv("LONGHAO_SPENDING_LOOKUP_ONLY", "1")
        restored = pg.process(desk, name)
        _require(spending.journal(restored).path == journal.path, "journal_volume_changed")
        if label == "before_release":
            spending.refused(restored.decide("payment-batches", batch, actor=spending.MAKER),
                             403, "PAYABLE_ACCESS_DENIED")
            persona = spending.PERSONAS_BY_KEY[spending.CHECKER]
            with pytest.MonkeyPatch.context() as foreign:
                foreign.setitem(restored.runtime.base_authenticator._principals, persona.authorization,
                                replace(persona.principal(), tenant_id=uuid4()))
                spending.refused(restored.decide("payment-batches", batch), 404, "SPENDING_NOT_FOUND")
        response = release(restored)
        spending.ok(response)
        view = restored.get(f"payment-batches/{batch['id']}")
        item = view["items"][0]
        _require(item["instruction_key"] == instruction and desk.rail.submissions == [instruction],
                 "supplier_duplicate_or_changed_instruction")
        replayed = response.headers["idempotency-replayed"] == "true"
        _require(replayed == (label == "after_result"), "unexpected_replay_flag")
        if label == "lookup_only":
            _require(view["status"] == "unknown" and item["checks"][-1]["reason_code"] == "payment_terms_unproven",
                     "unsafe_lookup_result")
        else:
            _require(view["status"] == "paid" and item["bank_line_ref"] == "bank-1", "missing_payment")
        if not replayed:
            _require([check["action"] for check in item["checks"]] == ["inquiry"], "expected_inquiry")
        results[label] = {"status": view["status"], "replayed": replayed, "instruction": instruction,
                          "submissions": list(desk.rail.submissions)}
        if label == "after_result":
            completed = report
    return {**completed, "supplier": results}


def _run(cluster, settings, fault):
    # The fixture prepares the live source only. All recovery targets start empty.
    template = unwrap(spending.template)(cluster)
    with contextmanager(unwrap(spending.pg))(cluster, template, settings) as pg:
        uid, images, provider = _refund_backups(pg)
        if fault:
            _restore(cluster, images["approved"], fault)
            raise DrillError("unexpected_restore_success")
        refunds = {}
        for point, image in images.items():
            refunds[point] = {}
            for mode, key in (("same", ORIGINAL), ("changed", CHANGED)):
                name, _ = _restore(cluster, image)
                # Independent retries against the same post-payment provider history. Each has its own copy of
                # the journal as it was after the payout, because a retry writes its result into it.
                own = Path(cluster.root) / f"refund_journal_{point}_{mode}"
                shutil.copytree(Path(cluster.root) / "longhao", own / "longhao")
                settings.setenv("XDG_STATE_HOME", str(own))
                try:
                    refunds[point][mode] = _refund_replay(cluster, name, uid, deepcopy(provider), point, key)
                finally:
                    settings.setenv("XDG_STATE_HOME", cluster.root)
        # Also verify the fail-closed path when both the DB and the dispatch journal are lost.
        empty_state = Path(cluster.root) / "empty_refund_state"
        empty_state.mkdir(parents=True, exist_ok=True)
        unproven_name, _ = _restore(cluster, images["approved"])
        unproven_provider = deepcopy(provider)
        settings.setenv("XDG_STATE_HOME", str(empty_state))
        try:
            unproven_desk = control.Durable(SimpleNamespace(cluster=cluster, name=unproven_name, admin=None))
            unproven_desk.service.refund_provider = unproven_provider
            unproven_row = unproven_desk.state.refunds[control.TENANT, uid]
            try:
                changed_outcome = _execute(unproven_desk, unproven_row, CHANGED)["state"]
            except ConflictError as error:
                changed_outcome = error.code
            _require(changed_outcome == "refund_reconciliation_required"
                     and unproven_provider.submit_calls == [ORIGINAL]
                     and unproven_provider.queries == [ORIGINAL, CHANGED]
                     and len(unproven_desk.state.journals) == 0,
                     "unproven_history_not_blocked")
            after_block = unproven_desk.state.refunds[control.TENANT, uid]
            _require(after_block.status == "approved" and after_block.provider_idempotency_key is None,
                     "unproven_history_mutated_refund")
            changed_submissions = list(unproven_provider.submit_calls)
            changed_queries = list(unproven_provider.queries)
            changed_posted = _posted(cluster, unproven_name)
            recovered_outcome = _execute(unproven_desk, after_block, ORIGINAL)["state"]
            _require(recovered_outcome == "accounting_adjusted"
                     and unproven_provider.submit_calls == [ORIGINAL]
                     and unproven_provider.queries == [ORIGINAL, CHANGED, ORIGINAL]
                     and len(unproven_desk.state.journals) == 1,
                     "unproven_history_not_recovered")
            unproven_history = {
                "changed_outcome": changed_outcome,
                "changed_queries": changed_queries,
                "changed_submissions": changed_submissions,
                "changed_posted": changed_posted,
                "recovered_outcome": recovered_outcome,
                "recovered_queries": list(unproven_provider.queries),
                "recovered_submissions": list(unproven_provider.submit_calls),
                "recovered_posted": _posted(cluster, unproven_name),
            }
        finally:
            settings.setenv("XDG_STATE_HOME", cluster.root)

        live = control.Durable(pg)
        live.service.refund_provider = provider
        settled = _execute(live, live.state.refunds[control.TENANT, uid], ORIGINAL)
        _require(settled["state"] == "accounting_adjusted" and provider.submit_calls == [ORIGINAL],
                 "original_refund_not_reconciled")
        duplicate_detected = any(len(row["submissions"]) > 1 for point in refunds.values() for row in point.values())
        return {"scope": "synthetic M14 PostgreSQL restore with durable refund dispatch journal",
                "refunds": refunds,
                "refund_unproven_history": unproven_history,
                "refund_duplicate_detected": duplicate_detected,
                **_supplier(pg, settings)}


def run_finance(fault=None):
    try:
        with _cluster() as (cluster, settings):
            return _run(cluster, settings, fault)
    except (psycopg.Error, subprocess.SubprocessError, AssertionError) as error:
        raise DrillError(type(error).__name__) from error
