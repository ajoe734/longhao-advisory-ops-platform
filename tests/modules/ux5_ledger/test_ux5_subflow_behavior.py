"""UC-15-A, B, C, E and F through the mounted M14 and payables HTTP routes.

Cases already proven by other suites are cited in ux5-subflow-behavior.md, not repeated.
Tests named ``test_fixed_`` each began as a strict xfail for one gap in that document. A broken
setup still raises something other than AssertionError.
"""
from collections import Counter
from contextlib import contextmanager
from dataclasses import fields, replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from modules.aml_cft import plugin as aml_plugin
from modules.finance_control import plugin
from modules.finance_control.domain import canonical_hash
from modules.finance_control.ports import RefundProviderResult, SettlementLine
from modules.finance_control.repository import StoreState
from tests.modules.finance_control.conftest import (
    RECOGNITION_POLICY_VERSION, TAX_CODE, TAX_MAPPING_VERSION, Decimal, invoice_body, money,
)
from tests.modules.payables.test_commands import Case

MAKER, CHECKER = "finance-operator", "finance-checker"
PSP, REFUNDS, ERP = "payment-adapter", "refund-service", "accounting-adapter"
JAN, FEB = ("2026-01-01", "2026-02-01"), ("2026-02-01", "2026-03-01")
RUNS, ITEMS, EXPORTS = "/finance/revenue-runs", "/finance/reconciliation-items", "/finance/accounting-exports"
IMPORTS, INTENTS, CLOSES = "/finance/settlement-imports", "/finance/payment-intents", "/finance/period-closes"
PAYABLES = "/finance/payables"


class BrokenSetup(Exception):
    """Keeps a failing precondition from being counted as a reproduced gap."""


def ok(response, status=None):
    if not response.is_success or (status and response.status_code != status):
        raise BrokenSetup(response.status_code, response.text)
    return response.json()


def problem(response, status, code):
    assert (response.status_code, response.json().get("code")) == (status, code), response.text


def send(client, actor, method, path, body=None, *, version=None, key=None):
    headers = {"Authorization": PERSONAS_BY_KEY[actor].authorization}
    if method != "GET":
        headers["Idempotency-Key"] = key or str(uuid4())
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    return client.request(method, "/api/v1" + path, json=body, headers=headers)


class Desk:
    """One synthetic finance desk. Only counts and stored history are read from the repository."""

    def __init__(self, client, runtime):
        self.client, self.runtime = client, runtime
        self.world = existing_world(runtime)
        self.m14 = self.world.modules["M14"]
        self.tenant = self.world.tenant_id
        self.m14.services["tax_mappings"].approve(self.tenant, TAX_CODE, TAX_MAPPING_VERSION)

    @property
    def state(self):
        return self.m14.repository.snapshot()

    def asset(self, label="evidence"):
        return self.world.register_asset(f"synthetic {label} {uuid4()}")

    def get(self, path, actor=CHECKER):
        return ok(send(self.client, actor, "GET", path), 200)

    def post(self, path, body, actor=MAKER, **kwargs):
        return send(self.client, actor, "POST", path, body, **kwargs)

    @contextmanager
    def adds(self, **expected):
        """The exact number of rows added to every stored collection, including audit and outbox."""
        before = self.state
        yield
        after = self.state
        sizes = {f.name: len(getattr(after, f.name)) - len(getattr(before, f.name))
                 for f in fields(StoreState) if hasattr(getattr(after, f.name), "__len__")}
        assert {name: size for name, size in sizes.items() if size} == expected

    @contextmanager
    def refuses(self, status, code):
        """Nothing but a denial audit may change, whichever layer refused."""
        before, answers = self.state, []
        yield answers.append
        after = self.state
        [response] = answers
        problem(response, status, code)
        extra = after.audit_events[len(before.audit_events):]
        assert [row.outcome for row in extra] in ([], ["denied"])
        assert replace(after, audit_events=before.audit_events) == before

    # ---- contract, receivable, receipt --------------------------------------
    def event(self, name, kind, uid, payload, sequence=1):
        at = "2026-01-01T00:00:00Z"
        result = self.m14.consumer.consume({
            "event_id": str(uuid4()), "event_type": name, "schema_version": "1.0.0", "tenant_id": self.tenant,
            "producer": "M02", "aggregate_type": kind, "aggregate_id": uid, "aggregate_version": sequence,
            "sequence_no": sequence, "occurred_at": at, "emitted_at": at, "correlation_id": str(uuid4()),
            "causation_id": None, "idempotency_key": str(uuid4()), "classification": "customer_confidential",
            "payload_sha256": canonical_hash(payload), "payload": payload})
        if result.result_code != "applied":
            raise BrokenSetup(result)

    def effective(self, deal):
        self.event("contract.effective", "contract", deal.contract, {
            "contract_id": deal.contract, "customer_id": deal.customer, "effective_at": "2025-12-01T00:00:00Z",
            "service_starts_at": "2026-01-01T00:00:00Z", "service_ends_at": "2027-01-01T00:00:00Z"})

    def terminated(self, deal, at):
        self.event("contract.terminated", "contract", deal.contract, {
            "contract_id": deal.contract, "customer_id": deal.customer, "terminated_at": at,
            "refund_evaluation_required": True}, sequence=2)

    def bill(self, *periods, untaxed="1000", tax="50", effective=True):
        deal = SimpleNamespace(application=str(uuid4()), contract=str(uuid4()), customer=str(uuid4()))
        self.event("application.company_decided", "application", deal.application, {
            "application_id": deal.application, "acceptance_id": str(uuid4()), "decision": "accept",
            "contract_id": deal.contract})
        if effective:
            self.effective(deal)
        body = invoice_body(customer_id=deal.customer, contract_id=deal.contract, contract_service_id=str(uuid4()),
                            untaxed=untaxed, tax=tax)
        body["lines"] = [{**body["lines"][0], "service_period_start": start, "service_period_end": end}
                         for start, end in periods]
        deal.invoice = ok(self.post("/finance/invoices", body), 201)
        deal.request = {"application_id": deal.application, "invoice_id": deal.invoice["id"],
                        "amount": deal.invoice["total_amount"], "method": "card", "return_route": "application_progress"}
        deal.intent = ok(self.post(INTENTS, deal.request), 201)["id"]
        deal.ref = f"synthetic-{deal.intent}"
        return deal

    def callback(self, deal, amount=None, **extra):
        return {"event_id": str(uuid4()), "provider_transaction_ref": deal.ref, "payment_intent_id": deal.intent,
                "status": "paid", "amount": money(amount) if amount else deal.invoice["total_amount"],
                "provider_occurred_at": "2026-01-02T00:00:00Z",
                "evidence_asset_id": self.asset("receipt").asset_id, **extra}

    def notify(self, body, actor=PSP, **kwargs):
        return self.post("/webhooks/payments", body, actor, **kwargs)

    def paid(self, *periods, **kwargs):
        deal = self.bill(*(periods or (JAN,)), **kwargs)
        if "M04" in self.world.modules:
            self.world.service("M04", "applications").register(self.tenant, deal.application, deal.customer)
        if ok(self.notify(self.callback(deal)))["status"] != "accepted":
            raise BrokenSetup("receipt")
        return deal

    def statement(self, *lines, day="2026-01-05"):
        """A PSP file of (transaction ref, gross, bank line). The fee is always 30."""
        asset = self.asset("statement")
        rows = [SettlementLine(ref, Decimal(gross), Decimal("30"), Decimal(gross) - 30, "TWD", bank)
                for ref, gross, bank in lines]
        self.m14.services["statements"].register(self.tenant, asset.asset_id, asset.sha256, rows)
        total = sum(row.gross_amount for row in rows)
        return {"provider": "synthetic_payment_provider", "batch_ref": f"batch-{asset.asset_id}",
                "settlement_date": day, "statement_asset_id": asset.asset_id, "statement_sha256": asset.sha256,
                "declared_gross": money(str(total)), "declared_fee": money(str(30 * len(rows))),
                "declared_net": money(str(total - 30 * len(rows))), "declared_count": len(rows),
                "format_version": "settlement-csv-v1"}

    def trace(self, deal):
        return self.get(f"/finance/payments/{deal.intent}/trace")

    def items(self):
        return self.get(ITEMS)["items"]

    def resolve(self, item, decision, actor=CHECKER, *, payment=None, version=None, reason="synthetic_review"):
        body = {"decision": decision, "reason_code": reason, "evidence_asset_id": self.asset("review").asset_id}
        if payment:
            body["payment_id"] = payment
        return self.post(f"{ITEMS}/{item['id']}/resolution", body, actor, version=version or item["version"])

    # ---- recognition, close and export --------------------------------------
    def calculate(self, period=JAN, cutoff=None, policy=RECOGNITION_POLICY_VERSION, **kwargs):
        return self.post(RUNS, {"period_start": period[0], "period_end": period[1], "dry_run": False,
                                "cutoff_at": cutoff or f"{period[1]}T00:00:00Z",
                                "recognition_policy_version": policy}, **kwargs)

    def review(self, run, decision="approve"):
        return self.post(f"{RUNS}/{run['id']}/approval", {
            "decision": decision, "calculation_manifest_sha256": run["calculation_manifest_sha256"],
            "reason_code": "synthetic_review", "review_evidence_id": self.asset("review").asset_id,
        }, CHECKER, version=run["version"])

    def posted(self, *args, **kwargs):
        run = ok(self.review(ok(self.calculate(*args, **kwargs), 202)), 200)
        if run["state"] != "posted":
            raise BrokenSetup(run)
        return run

    def export(self, journals, period=JAN, actor=MAKER, **kwargs):
        return self.post(EXPORTS, {
            "period_start": period[0], "period_end": period[1], "journal_ids": journals, "export_format": "json_v1",
            "account_mapping_version": "synthetic-accounts", "tax_mapping_version": TAX_MAPPING_VERSION}, actor, **kwargs)

    def acknowledge(self, export, status, accepted=(), rejected=(), actor=ERP, **changes):
        body = {"event_id": str(uuid4()), "external_batch_ref": f"erp-{export['id']}", "status": status,
                "export_sha256": export["export_sha256"], "accepted_journal_ids": list(accepted),
                "rejected_journal_ids": list(rejected), "rejection_evidence_asset_id": None, **changes}
        return body, self.post(f"{EXPORTS}/{export['id']}/acknowledgement", body, actor)

    def close(self, period=JAN):
        [row] = [row for row in self.get(CLOSES)["items"] if row["close_key"] == ":".join(period)]
        return row

    def totals(self, period=JAN):
        return self.get(f"{CLOSES}/{':'.join(period)}")

    def sign_off(self, view=None, actor=CHECKER):
        """The checker's approval of the control totals, with a stated reason for every ledger left open."""
        view = view or self.totals()
        return self.post(f"{CLOSES}/{view['close_key']}/approval", {
            "control_sha256": view["control_sha256"], "reason_code": "synthetic_review",
            "review_evidence_id": self.asset("close review").asset_id,
            "disclosures": [{"ledger": row["ledger"], "treatment": "disclosed_open", "reason_code": "synthetic_open_item"}
                            for row in view["ledgers"] if row["status"] != "clear"]}, actor)

    def settled(self, deal):
        """The bank has paid the receipt out, so nothing about it is still open in its month."""
        gross = deal.invoice["total_amount"]["amount"]
        if ok(self.post(IMPORTS, self.statement((deal.ref, gross, f"bank-{deal.intent}"))))["state"] != "matched":
            raise BrokenSetup("settlement")

    def closed(self, run):
        export = ok(self.export(run["journal_ids"]), 202)
        ok(self.acknowledge(export, "accepted", run["journal_ids"])[1], 202)
        ok(self.sign_off(), 200)
        if self.close()["state"] != "closed":
            raise BrokenSetup(self.close())
        return export

    def refund(self, deal, *, amount="100", recognition=None):
        """A previewed request that is still waiting for its independent approval."""
        share = {"unearned_amount": money("0"), "earned_reversal_amount": money("0"), "tax_adjustment_amount": money("0")}
        share["earned_reversal_amount" if recognition else "unearned_amount"] = money(amount)
        body = {"customer_id": deal.customer, "contract_id": deal.contract, "original_payment_id": deal.intent,
                "reason_code": "synthetic_refund", "requested_amount": money(amount),
                "calculation_policy_version": "synthetic-refund-v1",
                "customer_request_evidence_id": self.asset("refund request").asset_id,
                "allocations": [{"invoice_line_ref": deal.invoice["lines"][0]["invoice_line_id"],
                                 "recognition_id": recognition, **share}]}
        preview = ok(self.post("/finance/refunds/preview", body), 200)
        return ok(self.post("/finance/refunds", {**body, "preview_sha256": preview["preview_sha256"]}), 201)


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")


@contextmanager
def mounted_desk(*, with_aml):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    plugin.register(runtime)
    if with_aml:
        aml_plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        yield Desk(client, runtime)


@pytest.fixture
def desk():
    with mounted_desk(with_aml=True) as current:
        yield current


@pytest.mark.parametrize("with_aml", [False, True], ids=["M14-only", "M04-M14"])
def test_close_works_without_aml_but_refund_approval_requires_it(with_aml):
    with mounted_desk(with_aml=with_aml) as desk:
        deal = desk.paid()
        desk.settled(deal)
        desk.closed(desk.posted())
        [recognition] = desk.trace(deal)["recognitions"]
        refund = desk.refund(deal, recognition=recognition["recognition_id"])
        response = desk.post(f"/finance/refunds/{refund['id']}/approval",
                             {"decision": "approve", "reason_code": "synthetic_review"}, CHECKER, version=1)
        if with_aml:
            applications = desk.world.service("M04", "applications")
            assert applications.customer_for(desk.tenant, deal.application) == deal.customer
            ok(response, 200)
        else:
            problem(response, 503, "refund_eligibility_unavailable")


@pytest.fixture
def claims():
    """The payables routes alone, as in tests/modules/payables."""
    case = Case(PlatformConfig(environment="test"))
    with TestClient(create_app(case.runtime)) as client:
        def step(name, version, body=None, actor=MAKER):
            path = PAYABLES + ("" if name == "create" else f"/{case.uid}/{name}")
            return send(client, actor, "POST", path, {} if body is None else body, version=version)

        def through(*names):
            bodies = {"create": case.claim, "verification": case.proof}
            for version, name in enumerate(names):
                saved = ok(step(name, version, bodies.get(name), CHECKER if name == "approval" else MAKER))
            return saved

        case.client, case.step, case.through = client, step, through
        yield case


def operations(app, *words, method=None):
    """Mounted finance operations mentioning any of the words, so a gap does not depend on one route name."""
    return [f"{verb.upper()} {path}" for path, verbs in app.openapi()["paths"].items() for verb in verbs
            if "/finance/" in path and method in (None, verb.upper())
            and any(word in path.removeprefix("/api/v1") for word in words)]


@pytest.fixture(scope="module")
def platform():
    """Every discovered module, used only to list the mounted finance operations."""
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
        patch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
        return create_app(PlatformRuntime.bootstrap(PlatformConfig(environment="test")))


# ---- UC-15-A receivable, PSP and bank ---------------------------------------


def test_a_n01_a_matching_receipt_settles_itself_and_a_resent_command_adds_nothing(desk):
    deal = desk.bill(JAN)
    paid, key = desk.callback(deal), str(uuid4())
    with desk.refuses(403, "service_identity_required") as answer:
        answer(desk.notify(paid, MAKER))
    with desk.adds(webhook_receipts=1, idempotency=1, audit_events=1, outbox=1, payment_provider_index=1):
        first = desk.notify(paid, key=key)
    with desk.adds():
        again = desk.notify(paid, key=key)
    assert again.json() == first.json() and again.headers["Idempotency-Replayed"] == "true"
    with desk.adds(idempotency=1, audit_events=1):
        assert desk.notify(paid).json()["status"] == "duplicate"

    batch, key = desk.statement((deal.ref, "1050", "bank-1"), ("synthetic-stranger", "70", "bank-2")), str(uuid4())
    with desk.refuses(403, "forbidden") as answer:
        answer(desk.post(IMPORTS, batch, CHECKER))
    with desk.adds(settlement_imports=1, settlements=1, settlement_provider_index=1, reconciliation_items=1,
                   idempotency=1, audit_events=1):
        first = desk.post(IMPORTS, batch, key=key)
    assert (first.json()["matched_count"], first.json()["exception_count"]) == (1, 1)
    with desk.adds():
        again = desk.post(IMPORTS, batch, key=key)
    assert again.json() == first.json() and again.headers["Idempotency-Replayed"] == "true"

    [item] = desk.items()  # Only the difference reaches the finance queue.
    assert (item["difference_type"], item["payment_id"], item["state"]) == ("unmatched_settlement", None, "open")
    trace = desk.trace(deal)
    assert (trace["invoice"]["id"], trace["invoice"]["contract_id"]) == (deal.invoice["id"], deal.contract)
    assert trace["payment_state"] == trace["invoice"]["state"] == "paid"
    assert trace["payment_evidence_asset_id"] == paid["evidence_asset_id"]
    [settled] = trace["settlements"]
    assert settled["bank_line_ref"] == "bank-1" and settled["statement_line"]["import_id"] == first.json()["id"]
    assert settled["statement_line"]["statement_sha256"] == batch["statement_sha256"]
    assert [settled[part]["amount"] for part in ("gross", "fee", "net")] == ["1050", "30", "1020"]
    state = desk.state
    assert state.payments[desk.tenant, deal.intent].version == 2
    assert state.invoices[desk.tenant, deal.invoice["id"]].paid_amount == 1050
    # M14 reports the receipt once. It has no command or event that opens an entitlement.
    [event] = state.outbox.values()
    assert (event.event_type, event.payload["application_id"]) == ("finance.payment_confirmed", deal.application)


def test_a_e01_a_notified_receipt_waits_for_the_bank_without_charging_again(desk):
    deal = desk.paid()
    waiting = desk.trace(deal)
    assert waiting["payment_state"] == "paid" and waiting["settlements"] == []
    with desk.refuses(409, "invoice_not_payable") as answer:
        answer(desk.post(INTENTS, deal.request))
    batch = desk.statement((deal.ref, "1050", "bank-late"))
    with desk.adds(settlement_imports=1, settlements=1, settlement_provider_index=1, idempotency=1, audit_events=1):
        assert ok(desk.post(IMPORTS, batch))["state"] == "matched"
    arrived = desk.trace(deal)
    assert [row["bank_line_ref"] for row in arrived["settlements"]] == ["bank-late"]
    assert {**arrived, "settlements": []} == waiting and desk.items() == []


@pytest.mark.parametrize("amount", ["1000", "1100"], ids=["short", "over"])
def test_a_e02_a_different_amount_is_held_until_the_original_receipt_is_verified(desk, amount):
    deal = desk.bill(JAN)
    with desk.adds(webhook_receipts=1, reconciliation_items=1, idempotency=1, audit_events=1):
        assert desk.notify(desk.callback(deal, amount)).json()["status"] == "quarantined"
    [item] = desk.items()
    assert (item["difference_type"], item["payment_id"]) == ("amount_mismatch", deal.intent)
    assert (item["expected_amount"], item["actual_amount"]) == (money("1050"), money(amount))
    held = desk.trace(deal)
    assert held["payment_state"] == "pending" and held["invoice"]["state"] == "issued"
    with desk.refuses(409, "reconciliation_payment_mismatch") as answer:
        answer(desk.resolve(item, "match", payment=deal.intent))
    with desk.refuses(403, "forbidden") as answer:
        answer(desk.resolve(item, "correct_mapping", MAKER))
    with desk.adds(idempotency=1, audit_events=1):
        item = ok(desk.resolve(item, "reject", reason="await_verified_receipt"), 200)
    assert (item["state"], item["version"], item["resolved_by"]) == ("investigating", 2, None)
    with desk.refuses(412, "stale_version") as answer:
        answer(desk.resolve(item, "correct_mapping", version=1))

    # The verified receipt returns to the same intent, customer and difference.
    with desk.adds(webhook_receipts=1, idempotency=1, audit_events=1, outbox=1, payment_provider_index=1):
        assert desk.notify(desk.callback(deal)).json()["status"] == "accepted"
    done = ok(desk.resolve(item, "correct_mapping", reason="verified_receipt"), 200)
    assert (done["state"], done["version"]) == ("resolved", 3)
    assert (done["id"], done["payment_id"], done["actual_amount"]) == (item["id"], deal.intent, money(amount))
    state = desk.state
    [payment], [invoice] = state.payments.values(), state.invoices.values()
    assert (payment.status, invoice.status, invoice.paid_amount) == ("paid", "paid", 1050)
    assert payment.customer_id == invoice.customer_id == deal.customer and len(state.reconciliation_items) == 1


def test_fixed_a_n01_a_resent_batch_joins_the_original_import(desk):
    deal = desk.paid()
    batch = desk.statement((deal.ref, "1050", "bank-1"))
    ok(desk.post(IMPORTS, batch))
    ok(desk.post(IMPORTS, batch))
    seen = [row["difference_type"] for row in desk.items()], len(desk.state.settlement_imports)
    assert seen == ([], 1), seen


def test_fixed_a_n01_the_importer_cannot_decide_their_own_difference(desk, monkeypatch):
    persona = PERSONAS_BY_KEY[MAKER]
    both = replace(persona.principal(), roles=frozenset({"finance_operator", "finance_checker"}))
    monkeypatch.setitem(desk.runtime.base_authenticator._principals, persona.authorization, both)
    ok(desk.post(IMPORTS, desk.statement(("synthetic-stranger", "70", "bank-1"))))
    [item] = desk.items()
    decided = desk.resolve(item, "accept_timing", MAKER)
    assert decided.status_code == 403, (decided.status_code, decided.json().get("state"))


def test_fixed_a_e02_a_decided_difference_is_not_rewritten(desk):
    ok(desk.post(IMPORTS, desk.statement(("synthetic-stranger", "70", "bank-1"))))
    [item] = desk.items()
    item = ok(desk.resolve(item, "accept_timing"), 200)
    if item["allowed_actions"]:
        raise BrokenSetup(item)
    evidence = desk.get(f"{ITEMS}/{item['id']}/source")["resolution_evidence_asset_id"]
    again = desk.resolve(item, "reject")
    kept = desk.get(f"{ITEMS}/{item['id']}/source")["resolution_evidence_asset_id"] == evidence
    assert (again.status_code, kept) == (409, True), (again.status_code, again.json().get("state"), kept)


def test_fixed_a_e02_a_third_party_payer_is_held_for_a_restricted_check(desk):
    deal = desk.bill(JAN)
    answer = desk.notify(desk.callback(deal, payer_ref="synthetic-other-person"))
    assert answer.status_code == 202, (answer.status_code, answer.json()["detail"])


def test_fixed_a_e02_an_overpayment_can_be_handed_to_a_refund(desk):
    deal = desk.bill(JAN)
    ok(desk.notify(desk.callback(deal, "1100")))
    [item] = desk.items()
    item = ok(desk.resolve(item, "escalate", reason="overpaid"), 200)
    links = [name for name in item if "refund" in name or "case" in name]
    assert links or item["allowed_actions"], (item["state"], item["allowed_actions"], sorted(item))


# ---- UC-15-B recognition ----------------------------------------------------


def test_b_n01_service_after_a_termination_is_left_out_without_waiting_for_a_refund(desk):
    deal = desk.paid(JAN, FEB)
    desk.terminated(deal, "2026-02-01T00:00:00Z")
    january = desk.posted(JAN)
    assert (january["recognized_untaxed_total"], january["version"]) == (money("1000"), 2)
    with desk.adds(revenue_runs=1, revenue_run_key_index=1, idempotency=1, audit_events=1):
        february = ok(desk.calculate(FEB), 202)
    assert (february["entry_count"], february["exception_count"]) == (0, 1)
    assert february["recognized_untaxed_total"] == money("0")
    [left_out] = desk.get(f"/finance/revenue-runs/{february['id']}")["exceptions"]
    assert (left_out["reason_code"], left_out["service_ended_on"]) == ("contract_service_ended", "2026-02-01")
    with desk.refuses(409, "run_has_unresolved_exceptions") as answer:
        answer(desk.review(february))
    trace, state = desk.trace(deal), desk.state
    assert [row["period_start"] for row in trace["recognitions"]] == [JAN[0]] and not state.refunds
    assert trace["original_payment"] == money("2100") and trace["prepayment_remaining"] == money("1000")
    assert len(state.journals) == len(state.revenue_recognitions) == 1


def test_b_e01_a_missing_period_or_effective_date_stops_recognition_until_supplied(desk):
    template = invoice_body(customer_id=str(uuid4()), contract_id=str(uuid4()), contract_service_id=str(uuid4()))
    del template["lines"][0]["service_period_end"]
    with desk.refuses(422, "validation_failed") as answer:
        answer(desk.post("/finance/invoices", template))

    deal = desk.paid(JAN, effective=False)  # Paid on 2 January, but no effective date has arrived.
    blocked = ok(desk.calculate(), 202)
    assert (blocked["entry_count"], blocked["exception_count"]) == (0, 1)
    assert blocked["recognized_untaxed_total"] == money("0")
    with desk.refuses(409, "run_has_unresolved_exceptions") as answer:
        answer(desk.review(blocked))
    before = desk.state
    desk.effective(deal)
    with desk.adds(revenue_runs=1, revenue_run_key_index=1, idempotency=1, audit_events=1):
        recalculated = ok(desk.calculate(cutoff="2026-02-02T00:00:00Z"), 202)
    assert recalculated["id"] != blocked["id"] and recalculated["exception_count"] == 0
    with desk.adds(revenue_recognitions=1, recognition_key_index=1, journals=1, journal_number_index=1,
                   journal_source_index=1, outbox=1, idempotency=1, audit_events=1):
        posted = ok(desk.review(recalculated), 200)
    assert (posted["state"], posted["version"], posted["recognized_untaxed_total"]) == ("posted", 2, money("1000"))
    assert desk.get(f"{RUNS}/{blocked['id']}")["exception_count"] == 1
    after = desk.state
    assert after.revenue_runs[desk.tenant, blocked["id"]] == before.revenue_runs[desk.tenant, blocked["id"]]
    assert after.invoices == before.invoices and after.service_schedules == before.service_schedules


def test_b_e02_a_refund_after_the_close_adds_a_journal_and_keeps_the_closed_figures(desk):
    deal = desk.paid()
    run = desk.posted()
    export = desk.closed(run)
    closed, before = desk.close(), desk.state
    [recognition] = desk.trace(deal)["recognitions"]
    refund = desk.refund(deal, recognition=recognition["recognition_id"])
    path = f"/finance/refunds/{refund['id']}"
    approved = ok(desk.post(path + "/approval", {"decision": "approve", "reason_code": "synthetic_review"},
                            CHECKER, version=1), 200)
    desk.m14.services["refund_provider"].register("synthetic-refund-key", RefundProviderResult("confirmed", "psp-1", None))
    with desk.adds(journals=1, journal_number_index=1, journal_source_index=1, outbox=1, idempotency=1, audit_events=1):
        ok(desk.post(path + "/execution", {
            "approval_record_id": refund["id"], "original_payment_id": deal.intent, "last_provider_status": "not_submitted",
            "provider_idempotency_key": "synthetic-refund-key"}, REFUNDS, version=approved["version"]), 202)
    impact = desk.get(path + "/impact")
    assert impact["refund"]["allocations"][0]["recognition_id"] == recognition["recognition_id"]
    assert (impact["journal"]["source_type"], impact["journal"]["source_id"]) == ("refund", refund["id"])
    assert impact["journal"]["accounting_date"] >= JAN[1]
    after = desk.state
    for name in ("journals", "revenue_runs", "revenue_recognitions", "accounting_exports"):
        old, new = getattr(before, name), getattr(after, name)
        assert {key: new[key] for key in old} == old
    assert desk.close() == closed and closed["accounting_export_ids"] == [export["id"]]


def test_fixed_b_n01_an_annual_prepayment_is_not_earned_in_its_first_month(desk):
    desk.paid(("2026-01-01", "2027-01-01"), untaxed="12000", tax="600")
    run = ok(desk.calculate(), 202)
    assert Decimal(run["recognized_untaxed_total"]["amount"]) < 12000, run["recognized_untaxed_total"]


def test_b_n01_forty_days_across_two_closes_reconcile_to_the_payment(desk):
    deal = desk.paid(("2026-01-01", "2027-01-01"), untaxed="34285.71", tax="1714.29")
    january = desk.posted(JAN)
    desk.terminated(deal, "2026-02-10T00:00:00Z")
    february = desk.posted(FEB)
    # 31 days plus 9 days. Round the cumulative amount, not each month separately.
    assert january["recognized_untaxed_total"] == money("2911")
    assert february["recognized_untaxed_total"] == money("846")
    trace = desk.trace(deal)
    assert sum(Decimal(row["original_untaxed"]["amount"]) for row in trace["recognitions"]) == 3757
    assert trace["prepayment_remaining"] == february["deferred_remaining"] == money("30528.71")
    [line] = desk.get(f"{RUNS}/{february['id']}")["entries"]
    assert (line["recognized_from"], line["recognized_to"]) == ("2026-02-01", "2026-02-10")
    assert line["invoice_id"] == deal.invoice["id"]
    assert ok(desk.calculate(FEB), 202)["id"] == february["id"]
    assert len(desk.state.journals) == len(desk.state.revenue_recognitions) == 2


def test_fixed_b_n01_service_given_before_a_mid_period_termination_is_recognized(desk):
    deal = desk.paid()
    desk.terminated(deal, "2026-01-16T00:00:00Z")
    run = ok(desk.calculate(), 202)
    seen = run["recognized_untaxed_total"], run["exception_count"]
    assert Decimal(run["recognized_untaxed_total"]["amount"]) > 0, seen
    [line] = desk.get(f"/finance/revenue-runs/{run['id']}")["entries"]
    assert (line["invoice_id"], line["service_ended_on"], line["recognized_to"]) == (deal.invoice["id"], "2026-01-16", "2026-01-16")
    assert line["service_period_end"] == JAN[1]


def test_fixed_b_n01_one_terminated_contract_does_not_block_everyone_else(desk):
    ended = desk.paid(FEB)
    desk.paid(FEB)
    desk.terminated(ended, "2026-02-01T00:00:00Z")
    run = ok(desk.calculate(FEB), 202)
    if (run["entry_count"], run["exception_count"]) != (1, 1):
        raise BrokenSetup(run)
    reviewed = desk.review(run)
    assert reviewed.status_code == 200, (reviewed.status_code, reviewed.json()["code"])


def test_fixed_b_n01_january_revenue_is_dated_in_january(desk):
    desk.paid()
    desk.posted()
    [journal] = desk.state.journals.values()
    dated = journal.accounting_date.isoformat()
    assert JAN[0] <= dated < JAN[1], dated


def test_fixed_b_n01_the_batch_and_the_receipt_show_the_same_deferred_balance(desk):
    deal = desk.paid()
    shown = desk.posted()["deferred_remaining"], desk.trace(deal)["prepayment_remaining"]
    assert shown[0] == shown[1], shown


def test_fixed_b_e01_an_unknown_policy_is_refused(desk):
    desk.paid()
    run = desk.calculate(policy="synthetic-unapproved-policy")
    reviewed = desk.review(run.json()) if run.is_success else None
    seen = run.status_code, reviewed and reviewed.json().get("state"), desk.close()["state"] if reviewed else None
    assert not run.is_success, seen


def test_fixed_b_e01_the_same_batch_is_recalculated_once_the_basis_arrives(desk):
    deal = desk.paid(effective=False)
    blocked = ok(desk.calculate(), 202)
    assert (blocked["entry_count"], blocked["exception_count"]) == (0, 1)
    desk.effective(deal)
    run = ok(desk.calculate(), 202)
    assert run["id"] != blocked["id"]
    assert (run["entry_count"], run["exception_count"]) == (1, 0)
    assert ok(desk.calculate(), 202)["id"] == run["id"]
    assert ok(desk.review(run), 200)["state"] == "posted"
    assert desk.get(f"{RUNS}/{blocked['id']}")["exception_count"] == 1
    assert len(desk.state.journals) == len(desk.state.revenue_recognitions) == 1


def test_fixed_b_e02_a_closed_period_refuses_a_late_posting(desk):
    desk.paid()
    desk.closed(desk.posted())
    desk.paid()
    late = desk.calculate(cutoff="2026-02-02T00:00:00Z")
    late = desk.review(late.json()) if late.is_success else late
    seen = late.status_code, late.json().get("state"), desk.close()["state"]
    assert not late.is_success, seen


def test_fixed_b_e02_a_correction_of_the_original_period_can_be_raised(desk):
    found = operations(desk.client.app, "correction", "adjustment", "reversal", "reopen", "restate")
    assert found, found


# ---- UC-15-C payables -------------------------------------------------------


def test_c_e02_a_changed_account_stops_the_claim_until_it_is_verified_again(claims):
    old = claims.through("create", "verification", "submission")
    changed = claims.source.voucher.model_copy(update={"version": 8, "supplier_version": 4, "account_verified": False})
    claims.source.voucher = changed
    claims.source.acceptance = claims.source.acceptance.model_copy(update={"voucher_version": 8, "version": 3})
    before = claims.snapshot()
    problem(claims.step("approval", 3, actor=CHECKER), 412, "PAYABLE_VOUCHER_CHANGED")
    assert claims.snapshot() == before
    proof = {**claims.proof, "voucher_version": 8, "acceptance_version": 3}
    held = ok(claims.step("verification", 3, proof))
    assert held["status"] == "verified" and held["voucher"]["account_verified"] is False
    before = claims.snapshot()
    problem(claims.step("submission", 4), 409, "PAYABLE_ACCOUNT_UNVERIFIED")
    problem(claims.step("approval", 4, actor=CHECKER), 409, "PAYABLE_STATE_CONFLICT")
    assert claims.snapshot() == before

    # Only the independent source can attest to the account. The claimant sends versions, not a result.
    problem(claims.step("verification", 4, {**proof, "account_verified": True}), 422, "PAYABLE_INPUT_INVALID")
    claims.source.voucher = changed.model_copy(update={"version": 9, "account_verified": True})
    claims.source.acceptance = claims.source.acceptance.model_copy(update={"voucher_version": 9, "version": 4})
    ok(claims.step("verification", 4, {**proof, "voucher_version": 9, "acceptance_version": 4}))
    ok(claims.step("submission", 5))
    done = ok(claims.step("approval", 6, actor=CHECKER))
    assert (done["status"], done["version"], done["payment_status"]) == ("approved", 7, "not_initiated")
    assert (done["voucher"]["version"], done["voucher"]["supplier_version"]) == (9, 4)
    kept = [row["voucher"]["version"] for row in done["previous_reviews"]]
    assert kept == [7, 7, 8] and done["previous_reviews"][1]["voucher"] == old["voucher"]
    assert claims.counts() == (1, 7, 7, 7)


def test_fixed_c_n01_an_approved_payable_enters_a_payment_batch(platform):
    # qa/test_ux_v5_ledger.py walks the batch itself. This keeps the operation mounted in the default composition.
    assert "POST /api/v1/finance/payment-batches" in operations(platform, "payment-batches", method="POST")


def test_fixed_c_e02_an_unknown_payment_is_looked_up_by_its_original(platform):
    found = operations(platform, "inquiry", method="POST")
    assert found == ["POST /api/v1/finance/payment-batches/{record_id}/inquiry"], found


def test_fixed_c_e01_a_second_voucher_with_the_same_supplier_amount_and_period_is_flagged(claims):
    first = claims.through("create")
    claims.source.voucher = claims.source.voucher.model_copy(update={"voucher_id": uuid4()})
    second = claims.step("create", 0, {**claims.claim, "voucher_id": str(claims.source.voucher.voucher_id)})
    assert first["payable_id"] in second.text, (second.status_code, second.json().get("status"))


# ---- UC-15-E budget, allocation, assets and deposits ------------------------


@pytest.mark.parametrize("words", [("budget",), ("allocation", "cost"), ("asset", "depreciation"), ("deposit",)],
                         ids=["budget", "allocation", "asset", "deposit"])
def test_fixed_e_n01_finance_can_classify_allocate_and_track_a_cost(platform, words):
    found = operations(platform, *words)
    assert found, found


def test_fixed_e_e01_a_payable_without_an_allocation_basis_is_marked_as_pending(claims):
    def status(view):
        """Everything the payable says about itself, apart from the copied originals and history."""
        return {name: value for name, value in view.items()
                if name not in {"voucher", "acceptance", "previous_reviews", "version"}}

    missing = claims.through("create", "verification")
    if missing["voucher"]["cost_driver"] is not None or missing["voucher"]["allocation_version"] is not None:
        raise BrokenSetup(missing["voucher"])
    claims.source.voucher = claims.source.voucher.model_copy(
        update={"version": 8, "cost_driver": "synthetic-usage", "allocation_version": 1})
    claims.source.acceptance = claims.source.acceptance.model_copy(update={"voucher_version": 8, "version": 3})
    supplied = ok(claims.step("verification", 2, {**claims.proof, "voucher_version": 8, "acceptance_version": 3}))
    assert status(missing) != status(supplied), status(missing)


def test_fixed_e_e02_an_unapproved_disposal_or_deposit_change_is_kept_as_a_request(platform):
    found = operations(platform, "disposal", "deposit", "asset", method="POST")
    assert found, found


# ---- UC-15-F close and export -----------------------------------------------


def test_f_n01_a_month_closes_on_one_export_and_its_external_receipt(desk):
    deal = desk.paid()
    ok(desk.post(IMPORTS, desk.statement((deal.ref, "1050", "bank-1"))))
    draft = ok(desk.calculate(), 202)
    assert desk.close()["state"] == "revenue_pending"
    run = ok(desk.review(draft), 200)
    ready = desk.close()
    assert (ready["state"], ready["revenue_run_ids"], ready["accounting_export_ids"]) == ("ready_for_export", [run["id"]], [])

    journals = run["journal_ids"]
    with desk.refuses(403, "forbidden") as answer:
        answer(desk.export(journals, actor=CHECKER))
    with desk.adds(accounting_exports=1, export_hash_index=1, exported_journal_index=1, idempotency=1, audit_events=1):
        export = ok(desk.export(journals), 202)
    assert (export["period_start"], export["period_end"]) == JAN and export["entry_count"] == 2
    assert export["debit_total"] == export["credit_total"] == money("1000") and len(export["export_sha256"]) == 64
    assert (export["state"], export["version"], export["acknowledgement_ref"]) == ("prepared", 1, None)
    assert desk.close()["state"] == "export_pending"

    with desk.refuses(403, "service_identity_required") as answer:
        answer(desk.acknowledge(export, "accepted", journals, actor=MAKER)[1])
    with desk.refuses(409, "export_hash_mismatch") as answer:
        answer(desk.acknowledge(export, "accepted", journals, export_sha256="0" * 64)[1])
    before = desk.state
    with desk.adds(outbox=1, inbox=1, idempotency=1, audit_events=1):  # M14 also consumes its own event.
        receipt, answer = desk.acknowledge(export, "accepted", journals)
    done = ok(answer, 202)
    assert (done["state"], done["version"]) == ("acknowledged", 2)
    assert done["acknowledgement_ref"] == receipt["external_batch_ref"]
    with desk.adds(idempotency=1, audit_events=1):  # The same receipt again changes nothing.
        assert ok(desk.acknowledge(export, "accepted", journals, event_id=receipt["event_id"])[1]) == done
    assert desk.get(f"{EXPORTS}/{export['id']}") == done
    assert desk.close()["state"] == "approval_pending"
    totals = desk.totals()
    with desk.refuses(403, "forbidden") as answer:
        answer(desk.sign_off(totals, MAKER))
    with desk.adds(period_closes=1, idempotency=1, audit_events=1):
        ok(desk.sign_off(totals), 200)
    row = desk.close()
    assert (row["state"], row["accounting_export_ids"]) == ("closed", [export["id"]])
    assert desk.state.journals == before.journals and desk.state.revenue_runs == before.revenue_runs


def test_f_e01_a_difference_blocks_the_close_and_stays_on_record_after_it_is_resolved(desk):
    deal = desk.paid()
    ok(desk.post(IMPORTS, desk.statement((deal.ref, "1000", "bank-short"))))
    desk.posted()
    blocked = desk.close()
    assert (blocked["state"], blocked["unresolved_reconciliation_count"]) == ("blocked", 1)
    [item] = desk.items()
    source = desk.get(f"{ITEMS}/{item['id']}/source")
    assert (item["expected_amount"], item["actual_amount"]) == (money("1050"), money("1000"))
    assert source["original_payment"]["payment_id"] == deal.intent
    assert source["statement_line"]["bank_line_ref"] == "bank-short"
    with desk.refuses(403, "forbidden") as answer:
        answer(desk.resolve(item, "correct_mapping", MAKER))
    with desk.adds(idempotency=1, audit_events=1):
        done = ok(desk.resolve(item, "correct_mapping"), 200)
    assert (done["state"], done["version"], done["resolved_by"]) == ("resolved", 2, str(PERSONAS_BY_KEY[CHECKER].id))
    kept = desk.get(f"{ITEMS}/{item['id']}/source")
    assert kept["statement_line"] == source["statement_line"] and kept["resolution_evidence_asset_id"]
    assert (kept["item"]["expected_amount"], kept["item"]["actual_amount"]) == (money("1050"), money("1000"))
    after = desk.close()
    assert (after["state"], after["unresolved_reconciliation_count"]) == ("ready_for_export", 0)
    assert after["revenue_run_ids"] == blocked["revenue_run_ids"]


def test_f_e02_an_export_without_a_receipt_is_looked_up_and_never_duplicated(desk):
    desk.paid()
    journals = desk.posted()["journal_ids"]
    desk.paid()
    journals += desk.posted(cutoff="2026-02-02T00:00:00Z")["journal_ids"]
    key = str(uuid4())
    export = ok(desk.export(journals, key=key), 202)
    assert desk.close()["state"] == "export_pending"
    with desk.adds():
        again = desk.export(journals, key=key)
    assert again.json() == export and again.headers["Idempotency-Replayed"] == "true"
    for same in (journals, journals[:1]):
        with desk.refuses(409, "journal_already_exported") as answer:
            answer(desk.export(same))
    assert desk.get(f"{EXPORTS}/{export['id']}") == export

    # A partial answer is still not a closed month. The rest arrives for the same batch.
    partial = ok(desk.acknowledge(export, "partial", journals[:1])[1], 202)
    assert (partial["state"], partial["version"]) == ("partially_acknowledged", 2)
    assert desk.close()["state"] == "export_pending"
    late = ok(desk.acknowledge(export, "accepted", journals[1:])[1], 202)
    assert (late["id"], late["state"], late["version"]) == (export["id"], "acknowledged", 3)
    ok(desk.sign_off(), 200)
    assert late["export_sha256"] == export["export_sha256"] and desk.close()["state"] == "closed"
    assert len(desk.state.accounting_exports) == 1
    assert Counter(row.event_type for row in desk.state.outbox.values())["finance.accounting_export_acknowledged"] == 2


@pytest.mark.parametrize("open_work", ["unsettled receipt", "refund"])
def test_fixed_f_n01_the_close_lists_every_open_ledger(desk, open_work):
    deal = desk.paid()
    settle = desk.statement((deal.ref, "1050", "bank-1"))
    if open_work == "refund":
        ok(desk.post(IMPORTS, settle))
    desk.posted()
    if open_work == "refund":
        [recognition] = desk.trace(deal)["recognitions"]
        desk.refund(deal, recognition=recognition["recognition_id"])
    row = desk.close()
    assert row["state"] != "ready_for_export", (row["state"], row["unresolved_reconciliation_count"])


def test_fixed_f_n01_a_month_with_an_unexported_journal_is_not_closed(desk):
    desk.paid()
    first = desk.posted()
    desk.paid()
    second = desk.posted(cutoff="2026-02-02T00:00:00Z")
    export = ok(desk.export(first["journal_ids"]), 202)
    ok(desk.acknowledge(export, "accepted", first["journal_ids"])[1])
    if (desk.tenant, second["journal_ids"][0]) in desk.state.exported_journal_index:
        raise BrokenSetup("exported")
    assert desk.close()["state"] != "closed", desk.close()["state"]


def test_fixed_f_n01_a_close_is_not_finished_by_its_preparer_alone(desk):
    desk.paid()
    journals = desk.posted()["journal_ids"]
    export = ok(desk.export(journals), 202)
    answer = desk.acknowledge(export, "accepted", journals)[1]  # No checker has seen the totals.
    seen = answer.status_code, answer.json().get("state"), desk.close()["state"]
    assert desk.close()["state"] != "closed", seen


def test_fixed_f_e01_a_blocked_month_cannot_be_exported(desk):
    desk.paid()
    run = desk.posted()
    ok(desk.post(IMPORTS, desk.statement(("synthetic-stranger", "70", "bank-1"))))
    if desk.close()["state"] != "blocked":
        raise BrokenSetup(desk.close())
    export = desk.export(run["journal_ids"])
    assert export.status_code == 409, (export.status_code, export.json().get("state"))


def test_fixed_f_e01_another_months_difference_does_not_block_this_month(desk):
    desk.settled(desk.paid())
    desk.posted()
    ok(desk.post(IMPORTS, desk.statement(("synthetic-stranger", "70", "bank-march"), day="2026-03-05")))
    row = desk.close()
    assert row["state"] == "ready_for_export", (row["state"], row["unresolved_reconciliation_count"])


def test_fixed_f_e01_a_returned_batch_can_be_recalculated_and_the_month_closed(desk):
    desk.settled(desk.paid())
    returned = ok(desk.review(ok(desk.calculate(), 202), "reject"), 200)
    desk.posted(cutoff="2026-02-02T00:00:00Z")
    row = desk.close()
    assert row["state"] == "ready_for_export", (returned["state"], row["state"])


def test_fixed_f_e02_a_rejected_export_can_be_sent_again(desk):
    desk.paid()
    journals = desk.posted()["journal_ids"]
    first = ok(desk.export(journals), 202)
    ok(desk.acknowledge(first, "rejected", rejected=journals)[1])
    again = desk.export(journals)
    seen = again.status_code, again.json().get("state"), again.json().get("id") == first["id"]
    assert again.is_success and again.json()["state"] == "prepared", seen


@pytest.mark.parametrize("case", ["duplicate", "blocked_previous_month", "exclusive_end"])
def test_export_rejects_invalid_journal_selection(desk, case):
    desk.paid()
    ids = desk.posted()["journal_ids"]
    if case == "blocked_previous_month":
        ok(desk.post(IMPORTS, desk.statement(("synthetic-stranger", "70", "bank-1"))))
        problem(desk.export(ids), 409, "period_close_blocked")
    period = {"duplicate": JAN, "blocked_previous_month": FEB, "exclusive_end": (JAN[0], "2026-01-31")}[case]
    with desk.refuses(422, "validation_failed") as answer:
        answer(desk.export(ids * 2 if case == "duplicate" else ids, period))


def test_close_filter_includes_payable_and_accrual(desk):
    from qa.test_ux_v5_ledger import Desk as SpendingDesk

    desk.settled(desk.paid())
    desk.posted()
    assert desk.close()["state"] == "ready_for_export"
    SpendingDesk(desk.client, desk.runtime).approved()
    assert desk.totals()["state"] == "open_items"
    assert desk.close()["state"] == "open_items"
    assert desk.get(CLOSES + "?state=open_items")["items"] == [desk.close()]
    assert desk.get(CLOSES + "?state=ready_for_export")["items"] == []


def test_zero_recognition_cannot_be_corrected_without_a_journal(desk):
    deal = desk.paid(("2026-01-01", "2027-01-01"), untaxed="100", tax="5")
    run = desk.posted(("2026-01-01", "2026-01-02"))
    assert not run["journal_ids"]
    [entry] = desk.trace(deal)["recognitions"]
    with desk.refuses(409, "correction_exceeds_original") as answer:
        answer(desk.post("/finance/period-corrections", {"recognition_id": entry["recognition_id"],
                         "amount": money("1"), "reason_code": "adjust", "evidence_asset_id": desk.asset().asset_id}))


def test_adjustment_run_is_visible_without_changing_closed_controls(desk):
    desk.settled(desk.paid())
    desk.closed(desk.posted())
    desk.settled(desk.paid())
    before = desk.totals()
    run = ok(desk.post(RUNS, {"period_start": JAN[0], "period_end": JAN[1], "dry_run": False,
                              "cutoff_at": "2026-02-02T00:00:00Z", "recognition_policy_version": RECOGNITION_POLICY_VERSION,
                              "adjustment": {"reason_code": "late", "evidence_asset_id": desk.asset().asset_id}}), 202)
    after = desk.totals()
    assert run["id"] in after["revenue_run_ids"] == desk.close()["revenue_run_ids"]
    assert after["state"] == "closed" and after["control_sha256"] == before["control_sha256"]
