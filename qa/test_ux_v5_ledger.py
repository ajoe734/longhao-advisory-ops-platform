"""UC-15-C, E and F through the mounted M14 application: supplier payment, one cost per payable, month close.

Every command goes through the mounted HTTP routes with the normal synthetic people. The rail, the
supplier master and the voucher inbox are fakes. Every successful reply is checked against its
published schema. UC-15-A, B and the export half of F are covered in
tests/modules/ux5_ledger/test_ux5_subflow_behavior.py.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import replace
from datetime import date
from decimal import Decimal
from functools import cache
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import existing_world
from modules.finance.domain import allocate
from modules.finance_control import plugin
from modules.finance.ports import PayeeAccount, PaymentResult
from modules.payables.ports import Acceptance, Money, TrialPolicy, Voucher

MAKER, CHECKER = "finance-operator", "finance-checker"
POLICY = "service_period_straight_line_v1"
PAID = PaymentResult(status="confirmed", reference="rail-1", bank_line_ref="bank-1", settled_on=date(2026, 4, 2))
JAN = "2026-01-01:2026-02-01"
API = Path(__file__).resolve().parents[1] / "api"


@cache
def contracts():
    spec = yaml.load((API / "openapi.yaml").read_text(encoding="utf-8"), getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    rows = json.loads((API / "operation-catalog.json").read_text(encoding="utf-8"))
    return [(row["method"].upper(), re.compile("/api/v1" + re.sub(r"{[^}]+}", "[^/]+", row["path"])), Draft202012Validator(
        {"$ref": "#/components/schemas/" + row["response"], "components": spec["components"]}, format_checker=FormatChecker()))
        for row in rows if row["path"].startswith("/finance/")]


def published(reply):
    if reply.is_success:
        found = [schema for method, path, schema in contracts()
                 if method == reply.request.method and path.fullmatch(reply.request.url.path)]
        assert found, reply.request.url.path
        assert any(schema.is_valid(reply.json()) for schema in found), next(found[0].iter_errors(reply.json())).message
    return reply


class Desk:
    def __init__(self, client, runtime):
        self.client, self.runtime = client, runtime
        self.world = existing_world(runtime)
        self.tenant = UUID(self.world.tenant_id)
        services = self.world.modules["M14"].services
        self.vouchers, self.accounts, self.rail = (services[name] for name in ("vouchers", "supplier_accounts", "payment_rail"))
        self.vouchers.put(TrialPolicy(tenant_id=self.tenant, approval_version="trial-1", ceiling=Money(amount="99999.00", currency="TWD"),
                                      tax_version="tax-1", tax_code="SYN-A", tax_rate="0.05"))

    def proof(self):
        return self.world.register_asset(f"synthetic evidence {uuid4()}").asset_id

    def get(self, path, actor=CHECKER, **params):
        reply = published(self.client.get("/api/v1/finance/" + path, params=params,
                                          headers={"Authorization": PERSONAS_BY_KEY[actor].authorization}))
        assert reply.status_code == 200, reply.text
        return reply.json()

    def post(self, path, body=None, actor=MAKER, *, version=0, key=None):
        return published(self.client.post("/api/v1/finance/" + path, json=body or {}, headers={
            "Authorization": PERSONAS_BY_KEY[actor].authorization, "Idempotency-Key": key or str(uuid4()),
            **({} if version is None else {"If-Match": f'"{version}"'})}))

    def snapshot(self):
        store = self.runtime.store
        return deepcopy((store._aggregates, store._receipts, store.outbox()))

    def last_outcome(self):
        return self.runtime.store.audits()[-1].outcome

    def voucher(self, untaxed="1000.00", *, supplier=None, month=1, **fields):
        amount = Decimal(untaxed)
        row = Voucher(tenant_id=self.tenant, voucher_id=uuid4(), version=1, supplier_id=supplier or uuid4(), supplier_version=1,
                      gross=Money(amount=str(amount * Decimal("1.05")), currency="TWD"), untaxed_amount=untaxed,
                      tax_amount=str(amount * Decimal("0.05")), tax_code="SYN-A", period_start=date(2026, month, 1),
                      period_end=date(2026, month, 28), expense_category="data", cost_center="research",
                      budget_cleared=True, account_verified=True, **fields)
        self.vouchers.put(row, Acceptance(tenant_id=self.tenant, acceptance_id=uuid4(), version=1, voucher_id=row.voucher_id,
                                          voucher_version=1, supplier_id=row.supplier_id, accepted=True))
        self.account(row.supplier_id)
        return row

    def account(self, supplier, version=1, verified=True, masked="****1234"):
        self.accounts.put(PayeeAccount(tenant_id=self.tenant, supplier_id=supplier, supplier_version=version,
                                       masked_account=masked, verified=verified))

    def claim(self, voucher, *steps):
        [inbox] = [row for row in self.get("payable-vouchers")["items"] if row["voucher_id"] == str(voucher.voucher_id)]
        row = ok(self.post("payables", {"voucher_id": inbox["voucher_id"], "voucher_version": 1, "purpose": "合成資料授權"}), 201)
        for step in steps:
            body = {"voucher_version": 1, "acceptance_id": inbox["acceptance"]["acceptance_id"], "acceptance_version": 1}
            row = ok(self.post(f"payables/{row['payable_id']}/{step}", body if step == "verification" else {},
                               CHECKER if step == "approval" else MAKER, version=row["version"]))
        return row

    def approved(self, *args, **kwargs):
        return self.claim(self.voucher(*args, **kwargs), "verification", "submission", "approval")

    def batch(self, *payables, **extra):
        return self.post("payment-batches", {"payable_ids": [row["payable_id"] for row in payables],
                                             "planned_payment_date": "2026-04-01", **extra})

    def step(self, path, row, name, body=None, actor=CHECKER, **kwargs):
        return self.post(f"{path}/{row['id']}/{name}", body, actor, version=kwargs.pop("version", row["version"]), **kwargs)

    def decide(self, path, row, decision="approve", actor=CHECKER, **extra):
        return self.step(path, row, "approval", {"decision": decision, "reason_code": "synthetic_review", **extra}, actor)

    def release(self, *payables):
        return ok(self.decide("payment-batches", ok(self.batch(*payables), 201)))

    def answers(self, payable, result):
        self.rail.outcomes[UUID(payable["voucher"]["supplier_id"])] = result

    def allocation(self, payable, *quantities, substitute=False, evidence=True):
        return self.post("cost-allocations", {"payable_id": payable["payable_id"], **self.method(*quantities, substitute=substitute,
                                                                                               evidence=evidence)})

    def method(self, *quantities, substitute=False, evidence=True):
        return {"basis_code": "synthetic-usage", "evidence_asset_id": self.proof() if evidence else None, "substitute": substitute,
                "shares": [{"target": f"line-{index}", "quantity": value} for index, value in enumerate(quantities)]}


def ok(reply, status=200):
    assert reply.status_code == status, reply.text
    return reply.json()


def refused(reply, status, code):
    assert (reply.status_code, reply.json().get("code")) == (status, code), reply.text
    return reply.json()


@pytest.fixture
def desk(monkeypatch):
    monkeypatch.delenv("LONGHAO_SYNTHETIC_PEOPLE_DB", raising=False)
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        yield Desk(client, runtime)


@pytest.fixture
def dual_role(desk, monkeypatch):
    """The preparer also holds the checker role, so only the separation rule can stop them."""
    persona = PERSONAS_BY_KEY[MAKER]
    both = replace(persona.principal(), roles=frozenset({"finance_operator", "finance_checker"}))
    monkeypatch.setitem(desk.runtime.base_authenticator._principals, persona.authorization, both)


# ---- UC-15-C ----------------------------------------------------------------


def test_c_n01_a_claim_is_paid_once_and_carries_its_bank_line(desk):
    payable = desk.approved()
    desk.answers(payable, PAID)
    key = str(uuid4())
    body = {"payable_ids": [payable["payable_id"]], "planned_payment_date": "2026-04-01"}
    batch = ok(desk.post("payment-batches", body, key=key), 201)
    assert (batch["status"], batch["schedule_policy_status"]) == ("review_pending", "TBD")
    assert batch["total"] == {"amount": "1050.0000", "currency": "TWD"} and batch["item_count"] == 1
    assert batch["items"][0]["masked_account"] == "****1234" and not desk.rail.submissions
    before = desk.snapshot()
    replay = desk.post("payment-batches", body, key=key)
    assert replay.headers["idempotency-replayed"] == "true" and replay.json()["id"] == batch["id"]
    assert desk.snapshot() == before

    paid = ok(desk.decide("payment-batches", batch))
    [item] = paid["items"]
    assert (paid["status"], item["status"], item["bank_line_ref"], item["settled_on"]) == ("paid", "confirmed", "bank-1", "2026-04-02")
    assert paid["prepared_by"] != paid["released_by"] and desk.rail.submissions == [item["instruction_key"]]
    view = desk.get(f"payables/{payable['payable_id']}")
    assert (view["payment_status"], view["payment_batch_id"]) == ("paid", batch["id"])
    # A paid claim leads to its original batch and is never instructed again.
    assert refused(desk.batch(payable), 409, "PAYMENT_ALREADY_INSTRUCTED")["detail"] == batch["id"]
    refused(desk.step("payment-batches", paid, "resubmission", {"payable_id": payable["payable_id"], "reason_code": "again",
                                                               "evidence_asset_id": desk.proof()}), 409, "PAYMENT_RESEND_BLOCKED")
    assert len(desk.rail.submissions) == 1


def test_c_n01_the_preparer_never_releases_money(desk, dual_role):
    batch = ok(desk.batch(desk.approved()), 201)
    before = desk.snapshot()
    refused(desk.decide("payment-batches", batch, actor=MAKER), 403, "SPENDING_SELF_APPROVAL")
    assert desk.snapshot() == before and not desk.rail.submissions
    assert desk.last_outcome() == "denied"


def test_c_roles_versions_and_tenants_are_checked_on_the_server(desk, monkeypatch):
    payable = desk.approved()
    refused(desk.post("payment-batches", {"payable_ids": [payable["payable_id"]], "planned_payment_date": "2026-04-01"}, CHECKER),
            403, "PAYABLE_ACCESS_DENIED")
    batch = ok(desk.batch(payable), 201)
    refused(desk.decide("payment-batches", batch, actor=MAKER), 403, "PAYABLE_ACCESS_DENIED")
    refused(desk.step("payment-batches", batch, "approval", {"decision": "approve", "reason_code": "x"}, version=9), 412,
            "STALE_AGGREGATE_VERSION")
    refused(desk.step("payment-batches", batch, "approval", {"decision": "approve", "reason_code": "x", "paid": True}), 422,
            "SPENDING_INPUT_INVALID")
    persona = PERSONAS_BY_KEY[CHECKER]
    monkeypatch.setitem(desk.runtime.base_authenticator._principals, persona.authorization,
                        replace(persona.principal(), tenant_id=uuid4()))
    assert desk.get("payment-batches")["items"] == []
    refused(desk.decide("payment-batches", batch), 404, "SPENDING_NOT_FOUND")
    assert not desk.rail.submissions


@pytest.mark.parametrize("answer", [TimeoutError("synthetic"), PaymentResult(status="unknown"),
                                    PaymentResult(status="confirmed", reference="accepted-only")],
                         ids=["timeout", "no result", "accepted without a bank line"])
def test_c_e02_an_unknown_payment_is_only_looked_up(desk, answer):
    payable = desk.approved()
    desk.answers(payable, answer)
    batch = desk.release(payable)
    [item] = batch["items"]
    assert (batch["status"], item["status"], item["bank_line_ref"]) == ("unknown", "unknown", None)
    assert desk.get(f"payables/{payable['payable_id']}")["payment_status"] == "unknown"
    refused(desk.batch(payable), 409, "PAYMENT_ALREADY_INSTRUCTED")
    refused(desk.decide("payment-batches", batch), 409, "SPENDING_STATE_CONFLICT")
    refused(desk.step("payment-batches", batch, "resubmission", {"payable_id": payable["payable_id"], "reason_code": "again",
                                                                "evidence_asset_id": desk.proof()}), 409, "PAYMENT_RESEND_BLOCKED")
    batch = ok(desk.step("payment-batches", batch, "inquiry", actor=MAKER))
    assert batch["status"] == "unknown" and len(desk.rail.submissions) == 1
    desk.answers(payable, PAID)
    done = ok(desk.step("payment-batches", batch, "inquiry", actor=MAKER))
    assert done["status"] == "paid" and [row["action"] for row in done["items"][0]["checks"]] == ["submit", "inquiry", "inquiry"]
    assert len(desk.rail.submissions) == 1


def test_c_e02_a_payment_the_rail_never_ran_is_resent_with_the_same_instruction(desk):
    payable = desk.approved()
    desk.answers(payable, TimeoutError("synthetic"))
    batch = desk.release(payable)
    desk.answers(payable, PaymentResult(status="not_executed"))
    batch = ok(desk.step("payment-batches", batch, "inquiry"))
    assert (batch["status"], batch["items"][0]["status"]) == ("repair_required", "not_executed")
    refused(desk.batch(payable), 409, "PAYMENT_ALREADY_INSTRUCTED")
    body = {"payable_id": payable["payable_id"], "reason_code": "rail_confirmed_no_action", "evidence_asset_id": str(uuid4())}
    refused(desk.step("payment-batches", batch, "resubmission", body), 422, "SPENDING_EVIDENCE_NOT_FOUND")
    body["evidence_asset_id"] = desk.proof()
    refused(desk.step("payment-batches", batch, "resubmission", body, MAKER), 403, "PAYABLE_ACCESS_DENIED")
    desk.answers(payable, PAID)
    done = ok(desk.step("payment-batches", batch, "resubmission", body))
    assert done["status"] == "paid" and done["items"][0]["attempts"] == 2
    assert len(desk.rail.submissions) == 2 and len(set(desk.rail.submissions)) == 1


def test_c_e02_a_crash_after_authorization_leaves_an_instruction_to_look_up(desk, monkeypatch):
    payable = desk.approved()
    batch = ok(desk.batch(payable), 201)
    service = desk.world.modules["M14"].services["spending"]
    with monkeypatch.context() as fault:
        fault.setattr(service, "_exchange", lambda *args: (_ for _ in ()).throw(RuntimeError("synthetic crash")))
        with pytest.raises(RuntimeError):
            desk.decide("payment-batches", batch)
    held = desk.get(f"payment-batches/{batch['id']}")
    assert (held["status"], held["items"][0]["status"]) == ("unknown", "submitted") and not desk.rail.submissions
    refused(desk.batch(payable), 409, "PAYMENT_ALREADY_INSTRUCTED")
    looked = ok(desk.step("payment-batches", held, "inquiry"))
    assert looked["items"][0]["status"] == "not_executed" and not desk.rail.submissions


def test_c_e02_an_inquiry_that_overtakes_the_submission_does_not_hide_its_result(desk, monkeypatch):
    payable = desk.approved()
    batch = ok(desk.batch(payable), 201)
    submit, service = desk.rail.submit, desk.world.modules["M14"].services["spending"]
    operator = PERSONAS_BY_KEY[MAKER].principal()

    def overtaken(*args):
        # The rail has not received the instruction yet, so it truthfully answers "not executed".
        # Asked through the service, because this runs inside the release request.
        early = service.execute(operator, "query_payment_batch", {}, uid=UUID(batch["id"]), expected_version=batch["version"] + 1,
                                key=str(uuid4()))
        assert early.response["items"][0]["status"] == "not_executed"
        desk.answers(payable, PAID)
        return submit(*args)

    monkeypatch.setattr(desk.rail, "submit", overtaken)
    done = ok(desk.decide("payment-batches", batch))
    assert (done["status"], done["items"][0]["bank_line_ref"]) == ("paid", "bank-1") and len(desk.rail.submissions) == 1


def test_c_e02_a_changed_account_stops_the_release_until_it_is_verified(desk):
    voucher = desk.voucher()
    payable = desk.claim(voucher, "verification", "submission", "approval")
    desk.account(voucher.supplier_id, 2, verified=False)
    refused(desk.batch(payable), 409, "PAYMENT_ACCOUNT_UNVERIFIED")
    desk.account(voucher.supplier_id)
    batch = ok(desk.batch(payable), 201)
    desk.account(voucher.supplier_id, 2, masked="****9999")
    refused(desk.decide("payment-batches", batch), 409, "PAYMENT_ACCOUNT_CHANGED")
    assert not desk.rail.submissions
    returned = ok(desk.decide("payment-batches", batch, "return"))
    assert returned["status"] == "returned" and returned["items"][0]["masked_account"] == "****1234"
    again = ok(desk.batch(payable), 201)
    assert again["items"][0]["account_changed_since_approval"] is True and again["items"][0]["masked_account"] == "****9999"


def test_c_e02_a_definite_failure_frees_the_claim_and_keeps_the_old_batch(desk):
    first, second = desk.approved(), desk.approved("500.00")
    desk.answers(first, PAID)
    desk.answers(second, PaymentResult(status="failed", reference="rail-2"))
    batch = desk.release(first, second)
    assert (batch["status"], [row["status"] for row in batch["items"]]) == ("repair_required", ["confirmed", "failed"])
    refused(desk.batch(first, second), 409, "PAYMENT_ALREADY_INSTRUCTED")
    desk.answers(second, PAID)
    assert desk.release(second)["status"] == "paid"
    assert desk.get(f"payment-batches/{batch['id']}")["items"] == batch["items"]


def test_c_e01_a_lookalike_claim_is_held_until_someone_compares_it(desk):
    supplier = uuid4()
    first = desk.approved(supplier=supplier)
    desk.answers(first, PAID)
    desk.release(first)
    second = desk.approved(supplier=supplier)
    assert second["similar_payable_ids"] == [first["payable_id"]]
    assert refused(desk.batch(second), 409, "PAYMENT_POSSIBLE_DUPLICATE")["detail"] == first["payable_id"]
    batch = ok(desk.batch(second, distinct_from=[first["payable_id"]]), 201)
    assert batch["items"][0]["distinct_from"] == [first["payable_id"]]
    other = desk.approved(supplier=supplier, month=2)
    assert other["similar_payable_ids"] == []


def test_c_only_approved_claims_enter_a_batch(desk):
    submitted = desk.claim(desk.voucher(), "verification", "submission")
    refused(desk.batch(submitted), 409, "PAYMENT_NOT_APPROVED")
    refused(desk.batch({"payable_id": str(uuid4())}), 404, "PAYABLE_NOT_FOUND")


# ---- UC-15-E ----------------------------------------------------------------


def test_e_n01_a_shared_cost_is_split_once_and_adds_up_to_its_source(desk):
    payable = desk.approved("1000.00")
    row = ok(desk.allocation(payable, "1", "1", "1"), 201)
    assert (row["status"], row["policy_status"], row["effective"]) == ("review_pending", "TBD", None)
    amounts = [share["amount"] for share in row["method"]["shares"]]
    assert amounts == ["333.34", "333.33", "333.33"] and sum(map(Decimal, amounts)) == Decimal(row["total"]["amount"])
    assert row["method"]["unallocated"] == "0" and row["method"]["unit_cost"] == "333.333333"
    assert desk.get(f"payables/{payable['payable_id']}")["cost_status"] == "pending"
    done = ok(desk.decide("cost-allocations", row))
    assert done["status"] == "approved" and done["effective"]["approved_by"] != done["effective"]["prepared_by"]
    assert desk.get(f"payables/{payable['payable_id']}")["cost_status"] == "assigned"

    refused(desk.allocation(payable, "1"), 409, "SPENDING_ALREADY_RECORDED")
    holding = {"payable_id": payable["payable_id"], "name": "合成設備", "custodian_id": str(uuid4()), "reason_code": "x",
               "evidence_asset_id": desk.proof()}
    assert refused(desk.post("assets", {**holding, "useful_life_months": None}), 409, "COST_ALREADY_RECORDED")["detail"] == "cost_allocation"
    refused(desk.post("deposits", {**holding, "maturity_date": None}), 409, "COST_ALREADY_RECORDED")


@pytest.mark.parametrize("total,weights", [("100.00", ["1", "2", "4"]), ("0.01", ["1", "1"]), ("999.999999", ["7", "11", "0", "13"])])
def test_e_n01_no_split_gains_or_loses_a_unit(total, weights):
    parts = allocate(total, [{"quantity": weight} for weight in weights])
    assert sum(map(Decimal, parts)) == Decimal(total) and all(Decimal(part) >= 0 for part in parts)


def test_e_e01_missing_usage_stays_unallocated_until_a_source_or_an_approved_substitute(desk):
    payable = desk.approved()
    row = ok(desk.allocation(payable, "3", None), 201)
    assert (row["status"], row["method"]["unit_cost"], row["method"]["unit_cost_status"]) == ("basis_missing", None, "not_computable")
    assert row["method"]["unallocated"] == "1000.00" and [share["amount"] for share in row["method"]["shares"]] == [None, None]
    refused(desk.decide("cost-allocations", row), 409, "COST_BASIS_MISSING")
    row = ok(desk.step("cost-allocations", row, "revision", desk.method("3", "1", substitute=True), MAKER))
    assert (row["status"], row["method"]["unit_cost_status"], row["method"]["method_version"]) == ("review_pending", "substitute", 2)
    approved = ok(desk.decide("cost-allocations", row))
    # Real usage arrives later. The approved split stays in force until the new one is approved.
    revised = ok(desk.step("cost-allocations", approved, "revision", desk.method("1", "1"), MAKER))
    assert revised["effective"] == approved["effective"] and revised["status"] == "review_pending"
    final = ok(desk.decide("cost-allocations", revised))
    assert final["effective"]["method_version"] == 3 and [old["method_version"] for old in final["previous_methods"]] == [1, 2]
    assert final["previous_methods"][1] == approved["method"]


def test_e_n01_budget_keeps_paid_committed_and_forecast_apart(desk):
    budget = ok(desk.post("budgets", {"cost_center": "research", "expense_category": "data", "period_start": "2026-01-01",
                                      "period_end": "2026-12-31", "currency": "TWD", "amount": "2500.00",
                                      "reason_code": "annual", "evidence_asset_id": desk.proof()}), 201)
    budget = ok(desk.decide("budgets", budget))
    paid = desk.approved("1000.00")
    desk.answers(paid, PAID)
    desk.release(paid)
    desk.approved("700.00")
    desk.claim(desk.voucher("300.00"), "verification", "submission")
    [row] = desk.get("budgets")["items"]
    assert row["position"] == {"paid": "1000.00", "committed": "700.00", "forecast": "300.00", "remaining": "800.00", "over_budget": False}

    # Over budget: nothing is paid until an independent approval raises it. The first approved figure stays.
    big = desk.approved("900.00")
    assert desk.get("budgets")["items"][0]["position"]["over_budget"] is True
    assert refused(desk.batch(big), 409, "PAYMENT_OVER_BUDGET")["detail"] == budget["id"]
    change = {"change": "adjust", "amount": "3000.00", "reason_code": "scope", "evidence_asset_id": desk.proof()}
    pending = ok(desk.step("budgets", budget, "changes", change, MAKER))
    assert (pending["status"], pending["amount"]) == ("change_pending", "2500.00")
    refused(desk.batch(big), 409, "PAYMENT_OVER_BUDGET")
    raised = ok(desk.decide("budgets", pending))
    assert (raised["original_amount"], raised["amount"]) == ("2500.00", "3000.00")
    assert (raised["events"][-1]["before"], raised["events"][-1]["after"]) == ({"amount": "2500.00"}, {"amount": "3000.00"})
    assert desk.batch(big).status_code == 201


def test_e_e02_a_disposal_or_deposit_refund_is_only_a_request_until_approved_with_proof(desk, dual_role):
    keeper, next_keeper = str(uuid4()), str(uuid4())
    common = {"custodian_id": keeper, "reason_code": "register", "evidence_asset_id": desk.proof()}
    asset = ok(desk.post("assets", {**common, "payable_id": desk.approved("1000.00")["payable_id"], "name": "合成伺服器",
                                    "useful_life_months": None}), 201)
    assert (asset["amount"], asset["depreciation_status"], asset["status"]) == ("1000.00", "policy_pending", "review_pending")
    refused(desk.decide("assets", asset, actor=MAKER), 403, "SPENDING_SELF_APPROVAL")
    asset = ok(desk.decide("assets", asset))
    asset = ok(desk.step("assets", asset, "changes", {"change": "transfer", "custodian_id": next_keeper, "reason_code": "move",
                                                      "evidence_asset_id": desk.proof()}, MAKER))
    assert asset["custodian_id"] == keeper
    asset = ok(desk.decide("assets", asset))
    assert asset["custodian_id"] == next_keeper
    asked = ok(desk.step("assets", asset, "changes", {"change": "dispose", "reason_code": "scrap",
                                                      "evidence_asset_id": desk.proof()}, MAKER))
    assert asked["status"] == "change_pending"
    refused(desk.decide("assets", asked), 409, "SPENDING_EXTERNAL_PROOF_REQUIRED")
    refused(desk.decide("assets", asked, external_proof_id=str(uuid4())), 422, "SPENDING_EVIDENCE_NOT_FOUND")
    assert desk.get("assets")["items"][0] == asked
    gone = ok(desk.decide("assets", asked, external_proof_id=desk.proof()))
    assert gone["status"] == "disposed" and gone["original_amount"] == "1000.00"
    assert [event["action"] for event in gone["events"]] == ["register", "transfer", "dispose"]

    deposit = ok(desk.post("deposits", {**common, "payable_id": desk.approved("2000.00", month=2)["payable_id"], "name": "合成營業保證金",
                                        "maturity_date": "2027-01-01"}), 201)
    deposit = ok(desk.decide("deposits", deposit))
    refused(desk.step("deposits", deposit, "changes", {"change": "return", "amount": "9999.00", "reason_code": "x",
                                                       "evidence_asset_id": desk.proof()}, MAKER), 409, "DEPOSIT_BALANCE_EXCEEDED")
    asked = ok(desk.step("deposits", deposit, "changes", {"change": "return", "amount": "600.00", "reason_code": "partial",
                                                          "evidence_asset_id": desk.proof()}, MAKER))
    assert asked["amount"] == deposit["amount"]
    turned_down = ok(desk.decide("deposits", asked, "return"))
    assert (turned_down["status"], turned_down["amount"], turned_down["pending_change"]) == ("active", deposit["amount"], None)
    asked = ok(desk.step("deposits", turned_down, "changes", {"change": "return", "amount": "600.00", "reason_code": "partial",
                                                              "evidence_asset_id": desk.proof()}, MAKER))
    left = ok(desk.decide("deposits", asked, external_proof_id=desk.proof()))
    assert (left["status"], Decimal(left["amount"]), Decimal(left["original_amount"])) == ("active", 1500, 2100)


def test_e_e02_a_returned_registration_releases_the_cost_for_the_right_record(desk):
    payable = desk.approved()
    body = {"payable_id": payable["payable_id"], "name": "合成授權", "custodian_id": str(uuid4()), "useful_life_months": 36,
            "reason_code": "register", "evidence_asset_id": desk.proof()}
    asset = ok(desk.decide("assets", ok(desk.post("assets", body), 201), "return"))
    assert asset["status"] == "returned"
    ok(desk.allocation(payable, "1"), 201)
    del body["payable_id"]
    refused(desk.step("assets", asset, "revision", body, MAKER), 409, "COST_ALREADY_RECORDED")


# ---- UC-15-F ----------------------------------------------------------------


def test_f_n01_the_close_names_open_payables_and_unpaid_approvals(desk):
    def ledgers():
        view = desk.get(f"period-closes/{JAN}")
        assert view["ledgers_not_connected"] == ["commission_payouts"]
        return {row["ledger"]: (row["status"], row["item_ids"]) for row in view["ledgers"]}

    ok(desk.post("revenue-runs", {"period_start": "2026-01-01", "period_end": "2026-02-01", "dry_run": False,
                                  "cutoff_at": "2026-02-01T00:00:00Z", "recognition_policy_version": POLICY}, version=None), 202)

    assert ledgers()["payables"] == ledgers()["accruals"] == ("clear", [])
    payable = desk.approved()
    uid = payable["payable_id"]
    desk.approved(month=2)
    assert ledgers()["payables"] == ledgers()["accruals"] == ("open", [uid])
    ok(desk.decide("cost-allocations", ok(desk.allocation(payable, "1"), 201)))
    assert (ledgers()["payables"], ledgers()["accruals"]) == (("clear", []), ("open", [uid]))
    desk.answers(payable, TimeoutError("synthetic"))
    batch = desk.release(payable)
    assert ledgers()["payables"] == ("open", [uid])  # An unknown payment is not turned into a failure or a success.
    desk.answers(payable, PAID)
    ok(desk.step("payment-batches", batch, "inquiry"))
    assert ledgers()["payables"] == ledgers()["accruals"] == ("clear", [])


def test_lists_page_and_filter_without_leaking_other_input(desk):
    rows = [desk.approved(month=month) for month in (1, 2, 3)]
    first = desk.get("payables", limit=2)
    assert [row["payable_id"] for row in first["items"]] == [rows[2]["payable_id"], rows[1]["payable_id"]]
    rest = desk.get("payables", limit=2, cursor=first["next_cursor"])
    assert [row["payable_id"] for row in rest["items"]] == [rows[0]["payable_id"]] and rest["next_cursor"] is None
    assert desk.get("payables", state="draft")["items"] == []
    for bad in ({"limit": "0"}, {"tenant_id": str(uuid4())}, {"cursor": "nope"}):
        reply = desk.client.get("/api/v1/finance/payables", params=bad, headers={"Authorization": PERSONAS_BY_KEY[CHECKER].authorization})
        assert reply.status_code == 422, bad


def annual_budget(desk):
    return ok(desk.post("budgets", {"cost_center": "research", "expense_category": "data", "period_start": "2026-01-01",
                                    "period_end": "2026-12-31", "currency": "TWD", "amount": "1500.00",
                                    "reason_code": "annual", "evidence_asset_id": desk.proof()}), 201)


@pytest.mark.parametrize("path", ["budgets", "assets", "deposits", "cost-allocations"])
def test_approval_replay_after_the_preparer_changes(desk, dual_role, monkeypatch, path):
    # A separate operator prepares the change (or the first allocation).
    persona = PERSONAS_BY_KEY[CHECKER]
    monkeypatch.setitem(desk.runtime.base_authenticator._principals, persona.authorization,
                        replace(persona.principal(), roles=frozenset({"finance_operator", "finance_checker"})))
    if path == "cost-allocations":
        pending = ok(desk.post(path, {"payable_id": desk.approved()["payable_id"], **desk.method("1")}, CHECKER), 201)
    else:
        if path == "budgets":
            row = annual_budget(desk)
            change = {"change": "adjust", "amount": "2000.00"}
        else:
            fields = {"useful_life_months": None} if path == "assets" else {"maturity_date": "2027-01-01"}
            row = ok(desk.post(path, {"custodian_id": str(uuid4()), "name": "合成資產", **fields,
                                      "payable_id": desk.approved()["payable_id"], "reason_code": "register",
                                      "evidence_asset_id": desk.proof()}), 201)
            change = ({"change": "transfer", "custodian_id": str(uuid4())} if path == "assets"
                      else {"change": "return", "amount": "100.00"})
        approved = ok(desk.decide(path, row))
        pending = ok(desk.step(path, approved, "changes", {**change, "reason_code": "update",
                                                           "evidence_asset_id": desk.proof()}, CHECKER))
    body = {"decision": "approve", "reason_code": "verified"}
    if path == "deposits":
        body["external_proof_id"] = desk.proof()
    key = str(uuid4())
    def approve(token):
        return desk.step(path, pending, "approval", body, MAKER, key=token)

    result = ok(approve(key))
    if path == "cost-allocations":
        ok(desk.step(path, result, "revision", desk.method("2"), MAKER))
    before = desk.snapshot()
    audits = len(desk.runtime.store.audits())
    replay = approve(key)
    assert ok(replay)["version"] == result["version"] and replay.headers["idempotency-replayed"] == "true"
    assert desk.snapshot() == before and len(desk.runtime.store.audits()) == audits
    refused(approve(str(uuid4())), 403, "SPENDING_SELF_APPROVAL")
    assert desk.last_outcome() == "denied"


def test_resubmission_rechecks_budget_after_another_commitment(desk):
    ok(desk.decide("budgets", annual_budget(desk)))
    payable = desk.approved()
    desk.answers(payable, PaymentResult(status="not_executed"))
    batch = desk.release(payable)
    assert batch["items"][0]["status"] == "not_executed"
    desk.approved("600.00")
    assert desk.get("budgets")["items"][0]["position"]["over_budget"]
    desk.answers(payable, PAID)
    before = desk.snapshot()
    body = {"payable_id": payable["payable_id"], "reason_code": "confirmed", "evidence_asset_id": desk.proof()}
    refused(desk.step("payment-batches", batch, "resubmission", body), 409, "PAYMENT_OVER_BUDGET")
    assert desk.snapshot() == before and len(desk.rail.submissions) == 1
