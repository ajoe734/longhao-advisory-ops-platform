"""Commands behind S15.3 once a payable is approved: pay it once, and count its cost once.

A payment is sent outside the command that authorizes it. The authorization is stored first, so a lost
answer or a crash leaves an instruction that can only be looked up, not a second payment. The payment
journal keeps what was sent when a restore takes these records back.
"""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from itertools import count
from uuid import UUID, uuid4, uuid5

from pydantic import BaseModel, ValidationError

from longhao_platform.app import PlatformRuntime
from longhao_platform.bus import HandlerSpec
from longhao_platform.types import Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal, utc_now
from modules.finance_control.domain import FINANCE_CHECKER, FINANCE_OPERATOR
from modules.payables.domain import AGGREGATE as PAYABLE, Empty
from modules.payables.ports import Money
from modules.payables.repository import rows, snapshot
from modules.payables.service import Payables, authorize, check_identity

from .domain import (
    ALLOCATION, ASSET, BATCH, BUDGET, COST_KINDS, DEPOSIT, EVENTS, NEEDS_PROOF, Allocation, Asset, AssetChange,
    AssetFields, Batch, Budget, BudgetChange, BudgetFields, ChangeVerdict, Deposit, DepositChange, DepositFields, Method,
    Resend, Verdict, batch_status, budget_position, method_state, money, payment_of, refuse, text,
)
from .journal import Order, PaymentJournal
from .ports import EvidenceFiles, PayeeAccount, PaymentRail, SupplierAccounts

OPERATOR, CHECKER = frozenset({FINANCE_OPERATOR}), frozenset({FINANCE_CHECKER})
READERS = OPERATOR | CHECKER
_REGISTERS = {BUDGET: (Budget, BudgetFields, BudgetChange), ASSET: (Asset, AssetFields, AssetChange),
              DEPOSIT: (Deposit, DepositFields, DepositChange)}

# operation: (record, input, who may send it, whether it creates the record)
COMMANDS: dict[str, tuple[str, type[BaseModel], frozenset[str], bool]] = {
    "create_payment_batch": (BATCH, Batch, OPERATOR, True),
    "decide_payment_batch": (BATCH, Verdict, CHECKER, False),
    "query_payment_batch": (BATCH, Empty, READERS, False),
    "resend_supplier_payment": (BATCH, Resend, CHECKER, False),
    "create_cost_allocation": (ALLOCATION, Allocation, OPERATOR, True),
    "revise_cost_allocation": (ALLOCATION, Method, OPERATOR, False),
    "decide_cost_allocation": (ALLOCATION, Verdict, CHECKER, False),
    **{name: value for kind, (create, fields, change) in _REGISTERS.items() for name, value in {
        f"create_{kind}": (kind, create, OPERATOR, True),
        f"revise_{kind}": (kind, fields, OPERATOR, False),
        f"change_{kind}": (kind, change, OPERATOR, False),
        f"decide_{kind}": (kind, ChangeVerdict, CHECKER, False)}.items()},
}


class Spending:
    def __init__(self, runtime: PlatformRuntime, payables: Payables, accounts: SupplierAccounts, rail: PaymentRail,
                 evidence: EvidenceFiles, journal: PaymentJournal):
        self.payables, self.accounts, self.rail, self.evidence = payables, accounts, rail, evidence
        self.journal = journal
        self.bus = payables.bus
        # As in Payables: a stored receipt is returned before the handler runs, so entry is only through execute().
        self._dispatch = str(uuid4())
        for name, (kind, _, _, _) in COMMANDS.items():
            self.bus.register(HandlerSpec("m14." + name, kind, "M14", frozenset({self._dispatch}), self._handle))
        self.bus.register(HandlerSpec("m14.record_supplier_payment", BATCH, "M14", frozenset({self._dispatch}), self._record))
        payables.follow_up = self._follow_up

    # ---- reading -----------------------------------------------------------

    def list(self, actor: Principal, kind: str) -> list[dict]:
        check_identity(actor)
        authorize(actor, READERS)
        with snapshot(self.bus.store, actor.tenant_id):
            spending = self._spending(actor.tenant_id) if kind == BUDGET else []
            return [self._view(kind, row.aggregate_id, row.version, row.state, spending)
                    for row in reversed(rows(self.bus.store, actor.tenant_id, kind))]

    def read(self, actor: Principal, kind: str, uid: UUID) -> dict:
        check_identity(actor)
        authorize(actor, READERS)
        with snapshot(self.bus.store, actor.tenant_id):
            row = self.bus.store.aggregate(actor.tenant_id, kind, uid)
            if row is None:
                raise PlatformError(404, "SPENDING_NOT_FOUND")
            return self._view(kind, uid, row.version, row.state, self._spending(actor.tenant_id) if kind == BUDGET else [])

    def _view(self, kind: str, uid: UUID, version: int, state: dict, spending: list[dict] = ()) -> dict:
        extra = ({"status": batch_status(state)} if kind == BATCH else
                 {"position": budget_position(state, spending)} if kind == BUDGET else {})
        return {**state, **extra, "id": str(uid), "version": version}

    def _batches(self, tenant: UUID) -> list[tuple[UUID, dict]]:
        return [(row.aggregate_id, row.state) for row in rows(self.bus.store, tenant, BATCH)]

    def _spending(self, tenant: UUID) -> list[dict]:
        batches = self._batches(tenant)
        return [{"payable_id": str(row.aggregate_id), "status": row.state["status"],
                 "payment_status": payment_of(batches, str(row.aggregate_id))[0],
                 "currency": row.state["voucher"]["gross"]["currency"],
                 **{name: row.state["voucher"][name] for name in ("cost_center", "expense_category", "period_start",
                                                                  "period_end", "untaxed_amount")}}
                for row in rows(self.bus.store, tenant, PAYABLE)]

    def _cost_record(self, tenant: UUID, payable_id: UUID) -> tuple[str, dict] | None:
        """The one record that carries this payable's cost. A returned first request holds nothing."""
        for kind in COST_KINDS:
            row = self.bus.store.aggregate(tenant, kind, self._cost_id(tenant, payable_id))
            if row is not None and (row.state["status"] != "returned" or row.state.get("effective")):
                return kind, row.state
        return None

    @staticmethod
    def _cost_id(tenant: UUID, payable_id: UUID) -> UUID:
        return uuid5(tenant, f"m14.cost:{payable_id}")

    def _follow_up(self, tenant: UUID, uid: UUID) -> dict:
        status, batch = payment_of(self._batches(tenant), str(uid))
        cost = self._cost_record(tenant, uid)
        assigned = cost and (cost[1].get("effective") if cost[0] == ALLOCATION else cost[1]["approved_by"])
        return {"payment_status": status, "payment_batch_id": batch, **({"cost_status": "assigned"} if assigned else {})}

    def open_items(self, tenant: UUID, start: str, end: str) -> dict[str, list[str]]:
        """What a month close still has to explain. ``end`` is exclusive."""
        with snapshot(self.bus.store, tenant):
            return self._open_items(tenant, start, end)

    def _open_items(self, tenant: UUID, start: str, end: str) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {"payables": [], "accruals": []}
        for row in self._spending(tenant):
            if not (row["period_start"] < end and start <= row["period_end"]):
                continue
            approved, paid = row["status"] == "approved", row["payment_status"] == "paid"
            cost = self._follow_up(tenant, UUID(row["payable_id"])).get("cost_status")
            if not approved or cost != "assigned" or row["payment_status"] in ("unknown", "not_executed"):
                found["payables"].append(row["payable_id"])
            if approved and not paid:
                found["accruals"].append(row["payable_id"])
        return found

    def vouchers(self, actor: Principal, received: list) -> list[tuple]:
        """Each received original with the payable that already claims it, if any."""
        used = {row.state["voucher"]["voucher_id"]: str(row.aggregate_id)
                for row in rows(self.bus.store, actor.tenant_id, PAYABLE)}
        return [(voucher, acceptance, used.get(str(voucher.voucher_id))) for voucher, acceptance in received]

    # ---- commands ----------------------------------------------------------

    def execute(self, actor: Principal, name: str, payload: dict, *, uid: UUID | None = None, expected_version: int,
                key: str, correlation_id: UUID | None = None) -> CommandResult:
        if name not in COMMANDS or not isinstance(payload, dict):
            raise PlatformError(422, "SPENDING_COMMAND_INVALID")
        kind, shape, roles, creates = COMMANDS[name]
        check_identity(actor)
        try:
            body = shape.model_validate(payload)
        except ValidationError:
            raise PlatformError(422, "SPENDING_INPUT_INVALID") from None
        if creates != (uid is None) or creates != (expected_version == 0):
            raise PlatformError(422, "SPENDING_TARGET_INVALID")
        tenant = actor.tenant_id
        if creates:
            uid = (uuid5(tenant, f"m14.payment_batch:{actor.actor_id}:{key}") if isinstance(body, Batch) else
                   uuid5(tenant, "m14.budget:" + ":".join((body.cost_center, body.expense_category, body.currency,
                                                           str(body.period_start), str(body.period_end))))
                   if isinstance(body, Budget) else self._cost_id(tenant, body.payable_id))
        command = Command("m14." + name, kind, uid, expected_version, key, dict(payload),
                          correlation_id=correlation_id or uuid4())
        try:
            authorize(actor, roles)
            try:
                result = self._run(command, actor)
            except PlatformError as conflict:
                # The store checks receipts before versions. Only a stale new command
                # misses _handle's separation check and tenant-local existence check.
                if not creates and conflict.code == "STALE_AGGREGATE_VERSION":
                    self._separate(name, self.read(actor, kind, uid), actor)
                raise
        except PlatformError as exc:
            if exc.status == 403:
                self.bus.store.record_denial(command, actor, exc.code)
            if creates and exc.code == "STALE_AGGREGATE_VERSION":
                raise PlatformError(409, "SPENDING_ALREADY_RECORDED", str(uid)) from None
            raise
        if kind == BATCH and not creates and not result.replayed:
            self._exchange(actor, uid, name, body, command.correlation_id)
            view = self.read(actor, kind, uid)
            return replace(result, version=view["version"], response=view)
        if result.replayed or kind == BUDGET:
            return result
        return replace(result, response=self.read(actor, kind, uid))

    def _run(self, command: Command, actor: Principal) -> CommandResult:
        return self.bus.execute(command, replace(actor, roles=actor.roles | {self._dispatch}))

    def _separate(self, name: str, state: dict, actor: Principal) -> None:
        """The person who prepared something never decides it."""
        me = str(actor.actor_id)
        if name in ("decide_payment_batch", "resend_supplier_payment"):
            makers = {state["prepared_by"]}
            for item in state["items"]:
                payable = self.bus.store.aggregate(actor.tenant_id, PAYABLE, UUID(item["payable_id"])).state
                makers |= {payable["created_by"], payable["submitted_by"]}
        elif name == "decide_cost_allocation":
            makers = {state["method"]["prepared_by"]}
        elif name.startswith("decide_"):
            makers = {(state["pending_change"] or state)["prepared_by"]}
        else:
            return
        if me in makers:
            raise PlatformError(403, "SPENDING_SELF_APPROVAL")

    def _proof(self, tenant: UUID, uid: UUID) -> str:
        try:
            found = self.evidence.exists(str(tenant), str(uid))
        except OSError:
            raise PlatformError(503, "SPENDING_EVIDENCE_UNAVAILABLE", retryable=True) from None
        if not found:
            raise PlatformError(422, "SPENDING_EVIDENCE_NOT_FOUND", str(uid))
        return str(uid)

    def _handle(self, state: dict | None, command: Command, actor: Principal) -> HandlerResult:
        name = command.name.removeprefix("m14.")
        kind, shape, _, creates = COMMANDS[name]
        body = shape.model_validate(dict(command.payload))
        if not creates:
            if state is None:
                raise PlatformError(404, "SPENDING_NOT_FOUND")
            self._separate(name, state, actor)
        before = dict(state or {})
        if kind == BATCH:
            after = {"create_payment_batch": self._new_batch, "decide_payment_batch": self._release,
                     "resend_supplier_payment": self._resend}.get(name, lambda s, b, a: s)(state, body, actor)
        elif kind == ALLOCATION:
            after = self._allocation(state, body, actor)
        else:
            after = self._register(kind, name.partition("_")[0], state, body, actor)
        saved = self._saved(kind, command, before, after, name)
        if kind == BUDGET:
            # Keep the original position in the receipt even as commitments change.
            response = self._view(kind, command.aggregate_id, command.expected_version + 1, after, self._spending(actor.tenant_id))
            return replace(saved, response=response)
        return saved

    @staticmethod
    def _saved(kind: str, command: Command, before: dict, after: dict, action: str) -> HandlerResult:
        status = batch_status(after) if kind == BATCH else after["status"]
        return HandlerResult(
            after, (PendingEvent(EVENTS[kind], {"action": action, "status": status, "simulation_only": True}),),
            response={**after, "status": status, "id": str(command.aggregate_id), "version": command.expected_version + 1},
            classification="financial", changed_fields=tuple(k for k in after if k not in before or after[k] != before[k]))

    # ---- UC-15-C steps 3 and 4 ----------------------------------------------

    def _payable(self, tenant: UUID, uid: UUID) -> dict:
        row = self.bus.store.aggregate(tenant, PAYABLE, uid)
        if row is None:
            raise PlatformError(404, "PAYABLE_NOT_FOUND", str(uid))
        if row.state["status"] != "approved":
            refuse("PAYMENT_NOT_APPROVED", str(uid))
        return {**row.state, "version": row.version}

    def _account(self, tenant: UUID, supplier_id: str) -> PayeeAccount:
        try:
            account = self.accounts.current(tenant, UUID(supplier_id))
        except OSError:
            raise PlatformError(503, "PAYMENT_ACCOUNT_UNAVAILABLE", retryable=True) from None
        if (account is None or (account.tenant_id, str(account.supplier_id)) != (tenant, supplier_id) or not account.verified):
            refuse("PAYMENT_ACCOUNT_UNVERIFIED", supplier_id)
        return account

    def _within_budget(self, tenant: UUID, payable_ids: list[str]) -> None:
        spending = self._spending(tenant)
        for row in rows(self.bus.store, tenant, BUDGET):
            if row.state["approved_by"] is None:
                continue
            mine = [item for item in spending if item["payable_id"] in payable_ids]
            touched = budget_position(row.state, mine)
            if Decimal(touched["committed"]) and budget_position(row.state, spending)["over_budget"]:
                refuse("PAYMENT_OVER_BUDGET", str(row.aggregate_id))

    def _new_batch(self, _: None, body: Batch, actor: Principal) -> dict:
        tenant, batches, items = actor.tenant_id, self._batches(actor.tenant_id), []
        if len(set(body.payable_ids)) != len(body.payable_ids):
            raise PlatformError(422, "SPENDING_INPUT_INVALID")
        compared = {str(uid) for uid in body.distinct_from}
        queue = {row["payable_id"]: row for row in self.payables.list(actor)}
        for uid in body.payable_ids:
            payable = self._payable(tenant, uid)
            status, batch = payment_of(batches, str(uid))
            if status in {"paid", "in_batch", "unknown", "not_executed"}:
                refuse("PAYMENT_ALREADY_INSTRUCTED", batch or "")
            alike = set(queue[str(uid)]["similar_payable_ids"])
            if not alike <= compared:
                refuse("PAYMENT_POSSIBLE_DUPLICATE", min(alike - compared))
            key, account = self._instruction(tenant, str(uid), payable["voucher"], batches)
            items.append({
                "payable_id": str(uid), "payable_version": payable["version"], "purpose": payable["purpose"],
                "supplier_id": str(account.supplier_id), "supplier_version": account.supplier_version,
                "masked_account": account.masked_account,
                "account_changed_since_approval": account.supplier_version != payable["voucher"]["supplier_version"],
                "distinct_from": sorted(alike), "gross": payable["voucher"]["gross"],
                "instruction_key": key,
                "status": "pending", "attempts": 0, "reference": None, "bank_line_ref": None, "settled_on": None, "checks": [],
            })
        currencies = {row["gross"]["currency"] for row in items}
        if len(currencies) != 1:
            refuse("PAYMENT_MIXED_CURRENCY", status=422)
        self._within_budget(tenant, [row["payable_id"] for row in items])
        total = sum((Decimal(row["gross"]["amount"]) for row in items), Decimal(0))
        return {"status": "review_pending", "prepared_by": str(actor.actor_id), "released_by": None, "reason_code": None,
                "planned_payment_date": body.planned_payment_date.isoformat(), "schedule_policy_status": "TBD",
                "total": money(text(total), currencies.pop()), "item_count": len(items), "items": items,
                "simulation_only": True}

    def _instruction(self, tenant: UUID, payable_id: str, voucher: dict, batches: list[tuple[UUID, dict]]
                     ) -> tuple[str, PayeeAccount]:
        """The payable's next key, or the original key and account when a restore lost the batch that used it."""
        stored = {row["instruction_key"] for _, state in batches for row in state["items"] if row["payable_id"] == payable_id}
        entries = self.journal.entries(tenant, payable_id)
        held = self.journal.holding(entries)
        if held:
            account = held[0].account(tenant) or self._account(tenant, voucher["supplier_id"])
            order = Order(tenant, payable_id, held[0].key, account, Money(**voucher["gross"]))
            if (len(held) > 1 or held[0].key in stored or str(account.supplier_id) != voucher["supplier_id"]
                    or held[0].terms not in (None, order.terms)):
                refuse("PAYMENT_ALREADY_INSTRUCTED", held[0].key)
            return held[0].key, account
        # Counted, not random, so a rebuilt batch asks the rail about the key that a lost one may have used.
        used = stored | {entry.key for entry in entries}
        keys = (str(uuid5(tenant, f"m14.supplier_payment:{payable_id}:{number}")) for number in count())
        return next(key for key in keys if key not in used), self._account(tenant, voucher["supplier_id"])

    @staticmethod
    def _order(tenant: UUID, item: dict) -> Order:
        # The account that was authorized, not whatever the supplier master says by now.
        return Order(tenant, item["payable_id"], item["instruction_key"], PayeeAccount(
            tenant_id=tenant, supplier_id=UUID(item["supplier_id"]), verified=True, supplier_version=item["supplier_version"],
            masked_account=item["masked_account"]), Money(**item["gross"]))

    def _released(self, tenant: UUID) -> dict[str, dict]:
        return {row["instruction_key"]: row for _, state in self._batches(tenant) if state["released_by"]
                for row in state["items"]}

    def unrecorded(self, tenant: UUID) -> dict[str, dict]:
        """Released instructions that the journal does not know, by key."""
        released = self._released(tenant)
        missing = self.journal.missing(tenant, released)
        return {key: row for key, row in released.items() if key in missing}

    def adopt_history(self, tenant: UUID, inventory: bytes, approved_sha256: str) -> None:
        """The offline step that closes those gaps. See PaymentJournal.adopt."""
        self.journal.adopt(tenant, self._released(tenant), inventory, approved_sha256)

    def _lookups_only(self, tenant: UUID) -> str | None:
        """Why nothing may be sent now. A journal with gaps cannot show that a payment is new."""
        if self.journal.lookup_only:
            return "payment_lookup_only"
        return "payment_history_missing" if self.unrecorded(tenant) else None

    def _recheck(self, tenant: UUID, item: dict) -> None:
        self._payable(tenant, UUID(item["payable_id"]))
        if self._account(tenant, item["supplier_id"]).supplier_version != item["supplier_version"]:
            refuse("PAYMENT_ACCOUNT_CHANGED", item["supplier_id"])

    def _release(self, state: dict, body: Verdict, actor: Principal) -> dict:
        if state["status"] != "review_pending":
            refuse("SPENDING_STATE_CONFLICT")
        state["reason_code"] = body.reason_code
        if body.decision == "return":
            return {**state, "status": "returned"}
        new = []
        for item in state["items"]:
            # What the rail already has is only looked up, so its account and budget are no longer a question.
            if not self.journal.reserve(self._order(actor.tenant_id, item)):
                self._recheck(actor.tenant_id, item)
                new.append(item["payable_id"])
            item.update(status="submitted", attempts=1)
        self._within_budget(actor.tenant_id, new)
        return {**state, "status": "released", "released_by": str(actor.actor_id)}

    def _resend(self, state: dict, body: Resend, actor: Principal) -> dict:
        item = next((row for row in state["items"] if row["payable_id"] == str(body.payable_id)), None)
        if item is None:
            raise PlatformError(404, "PAYABLE_NOT_FOUND")
        # Only the rail's own statement that it never acted opens this path. Silence does not.
        if item["status"] != "not_executed":
            refuse("PAYMENT_RESEND_BLOCKED", item["status"])
        blocked = self._lookups_only(actor.tenant_id)
        if blocked or self.journal.sending(actor.tenant_id, item["payable_id"]):
            refuse("PAYMENT_RESEND_BLOCKED", blocked or "submitted")
        self._recheck(actor.tenant_id, item)
        self._within_budget(actor.tenant_id, [item["payable_id"]])
        item["checks"].append(self._check(actor, "resend", "submitted", body.reason_code,
                                          self._proof(actor.tenant_id, body.evidence_asset_id)))
        item.update(status="submitted", attempts=item["attempts"] + 1)
        return state

    @staticmethod
    def _check(actor: Principal, action: str, status: str, reason: str | None = None, evidence: str | None = None) -> dict:
        return {"at": utc_now().isoformat(timespec="seconds").replace("+00:00", "Z"), "by": str(actor.actor_id),
                "action": action, "status": status, "reason_code": reason, "evidence_asset_id": evidence}

    def _exchange(self, actor: Principal, uid: UUID, name: str, body: BaseModel, correlation: UUID) -> None:
        """Talk to the rail after the authorization is stored, then store what it said."""
        state = self.bus.store.aggregate(actor.tenant_id, BATCH, uid).state
        sending = name != "query_payment_batch"
        open_items = {"submitted", "unknown"} if sending else {"submitted", "unknown", "not_executed"}
        try:
            blocked = self._lookups_only(actor.tenant_id) if sending else None
        except PlatformError as exc:
            if exc.code != "PAYMENT_JOURNAL_UNAVAILABLE":
                raise
            blocked = "payment_journal_unavailable"
        answers = {}
        for item in state["items"]:
            if (item["status"] not in open_items
                    or isinstance(body, Resend) and item["payable_id"] != str(body.payable_id)):
                continue
            answer = self.journal.exchange(self.rail, self._order(actor.tenant_id, item), item["attempts"],
                                           send=sending and blocked is None and item["status"] == "submitted")
            settled = answer.result.status in ("confirmed", "failed")
            answers[item["payable_id"]] = {"action": answer.action, "reason_code": answer.reason or (None if settled else blocked),
                                           **answer.result.model_dump(mode="json")}
        while answers:
            version = self.bus.store.aggregate(actor.tenant_id, BATCH, uid).version
            try:
                self._run(Command("m14.record_supplier_payment", BATCH, uid, version, str(uuid4()),
                                  {"answers": answers}, correlation_id=correlation), actor)
                return
            except PlatformError as exc:
                if exc.code != "STALE_AGGREGATE_VERSION":
                    raise

    def _record(self, state: dict, command: Command, actor: Principal) -> HandlerResult:
        before = {**state, "items": [dict(row) for row in state["items"]]}
        for item in state["items"]:
            answer = command.payload["answers"].get(item["payable_id"])
            # "Not executed" is never final: an inquiry that overtakes the submission reads it too.
            if answer is None or item["status"] not in {"submitted", "unknown", "not_executed"}:
                continue
            status = answer["status"]
            # Paid means the bank line is known. An accepted instruction alone is still unknown.
            if status == "confirmed" and None in (answer["reference"], answer["bank_line_ref"], answer["settled_on"]):
                status = "unknown"
            item["checks"].append(self._check(actor, answer["action"], status, answer["reason_code"]))
            item.update(status=status, reference=answer["reference"] or item["reference"])
            if status == "confirmed":
                item.update(bank_line_ref=answer["bank_line_ref"], settled_on=answer["settled_on"])
        return self._saved(BATCH, command, before, state, "record_supplier_payment")

    # ---- UC-15-E: one cost, one record --------------------------------------

    def _claim_cost(self, tenant: UUID, payable_id: UUID, kind: str) -> dict:
        payable = self._payable(tenant, payable_id)
        held = self._cost_record(tenant, payable_id)
        if held is not None and held[0] != kind:
            refuse("COST_ALREADY_RECORDED", held[0])
        return payable["voucher"]

    def _allocation(self, state: dict | None, body: BaseModel, actor: Principal) -> dict:
        tenant, me = actor.tenant_id, str(actor.actor_id)
        if isinstance(body, Verdict):
            if state["status"] != "review_pending":
                refuse("COST_BASIS_MISSING" if state["status"] == "basis_missing" else "SPENDING_STATE_CONFLICT")
            method = {**state["method"], "reason_code": body.reason_code}
            if body.decision == "return":
                return {**state, "status": "returned", "method": method}
            method["approved_by"] = me
            return {**state, "status": "approved", "method": method, "effective": method}
        if state is None:
            voucher = self._claim_cost(tenant, body.payable_id, ALLOCATION)
            state = {"payable_id": str(body.payable_id), "policy_status": "TBD", "effective": None, "previous_methods": [],
                     "total": money(voucher["untaxed_amount"], voucher["gross"]["currency"]),
                     "period_start": voucher["period_start"], "period_end": voucher["period_end"], "simulation_only": True}
            version = 1
        else:
            self._claim_cost(tenant, UUID(state["payable_id"]), ALLOCATION)
            state["previous_methods"] = [*state["previous_methods"], state["method"]]
            version = state["method"]["method_version"] + 1
        if body.evidence_asset_id:
            self._proof(tenant, body.evidence_asset_id)
        method = method_state(body, state["total"], me, version)
        return {**state, "method": method,
                "status": "basis_missing" if method["unit_cost_status"] == "not_computable" else "review_pending"}

    def _register(self, kind: str, action: str, state: dict | None, body: BaseModel, actor: Principal) -> dict:
        tenant, me = actor.tenant_id, str(actor.actor_id)
        given = body.model_dump(mode="json")
        if action == "decide":
            return self._decide(kind, state, body, actor)
        self._proof(tenant, body.evidence_asset_id)
        if action == "change":
            if state["status"] != "active":
                refuse("SPENDING_STATE_CONFLICT")
            if kind == DEPOSIT and Decimal(body.amount) > Decimal(state["amount"]):
                refuse("DEPOSIT_BALANCE_EXCEEDED", state["amount"])
            return {**state, "status": "change_pending", "pending_change": {**given, "prepared_by": me}}
        if action == "revise":
            if state["status"] not in ("returned", "review_pending"):
                refuse("SPENDING_STATE_CONFLICT")
            if kind != BUDGET:
                self._claim_cost(tenant, UUID(state["payable_id"]), kind)
        else:
            state = {"approved_by": None, "pending_change": None, "events": [], "policy_status": "TBD", "simulation_only": True}
            if kind == BUDGET:
                state["original_amount"] = given["amount"]
            else:
                voucher = self._claim_cost(tenant, body.payable_id, kind)
                # Tax on a purchase is not part of the asset. A deposit is recoverable in full.
                amount = voucher["untaxed_amount"] if kind == ASSET else voucher["gross"]["amount"]
                state.update(original_amount=amount, amount=amount, currency=voucher["gross"]["currency"])
                if kind == ASSET:
                    state["depreciation_status"] = "policy_pending"
        after = {**state, **given, "status": "review_pending", "prepared_by": me}
        if kind == BUDGET:
            after["original_amount"] = given["amount"]
        return after

    def _decide(self, kind: str, state: dict, body: ChangeVerdict, actor: Principal) -> dict:
        me, change = str(actor.actor_id), state["pending_change"]
        if state["status"] not in ("review_pending", "change_pending"):
            refuse("SPENDING_STATE_CONFLICT")
        request = change or state
        action = change["change"] if change else "register"
        if body.decision == "approve" and action in NEEDS_PROOF and body.external_proof_id is None:
            refuse("SPENDING_EXTERNAL_PROOF_REQUIRED", action)
        proof = self._proof(actor.tenant_id, body.external_proof_id) if body.external_proof_id else None
        watched = [name for name in ("status", "amount", "custodian_id") if name in state]
        before = {name: state[name] for name in watched if name != "status"}
        after = {**state, "pending_change": None}
        if body.decision == "return":
            after["status"] = "active" if change else "returned"
        else:
            after["status"] = "active"
            if change is None:
                after["approved_by"] = me
            elif action == "adjust":
                after["amount"] = change["amount"]
            elif action == "transfer":
                after["custodian_id"] = change["custodian_id"]
            elif action == "dispose":
                after["status"] = "disposed"
            else:
                left = Decimal(state["amount"]) - Decimal(change["amount"])
                after.update(amount=text(left), status="active" if left else "refunded")
        after["events"] = [*state["events"], {
            "action": action, "decision": body.decision, "before": before,
            "after": {name: after[name] for name in watched if name != "status"}, "status": after["status"],
            "requested_by": request["prepared_by"], "request_reason_code": request["reason_code"],
            "evidence_asset_id": request["evidence_asset_id"], "decided_by": me, "reason_code": body.reason_code,
            "external_proof_id": proof, "at": self._check(actor, "", "")["at"]}]
        return after
