"""Authenticated payables commands, sharing M14's platform transaction boundary."""
from __future__ import annotations

from dataclasses import replace
from typing import Callable
from uuid import UUID, uuid4

from pydantic import ValidationError

from longhao_platform.app import PlatformRuntime
from longhao_platform.bus import CommandBus, HandlerSpec
from longhao_platform.types import Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal
from modules.finance_control.domain import FINANCE_CHECKER, FINANCE_OPERATOR

from .domain import (
    AGGREGATE, APPROVE, CREATE, EVENT, SUBMIT, VERIFY, Claim, Empty, Verification,
    check_acceptance, check_policy, check_voucher, cost_status, payable_id, similar,
)
from .ports import Originals, PayableSource
from .repository import rows, snapshot


_INPUTS = {CREATE: Claim, VERIFY: Verification, SUBMIT: Empty, APPROVE: Empty}
_READERS = frozenset({FINANCE_OPERATOR, FINANCE_CHECKER})


def check_identity(actor: Principal) -> None:
    if (not isinstance(actor, Principal)
            or not isinstance(actor.actor_id, UUID) or not isinstance(actor.tenant_id, UUID)
            or not actor.subject or not isinstance(actor.roles, frozenset)):
        raise PlatformError(403, "PAYABLE_ACCESS_DENIED")


def authorize(actor: Principal, roles: frozenset[str]) -> None:
    if actor.enabled is not True or actor.actor_type != "human" or actor.roles.isdisjoint(roles):
        raise PlatformError(403, "PAYABLE_ACCESS_DENIED")


def _participant(state: dict, name: str, actor: Principal) -> None:
    actor_id = str(actor.actor_id)
    if name == APPROVE:
        if actor_id in (state["created_by"], state["submitted_by"]):
            raise PlatformError(403, "PAYABLE_SELF_APPROVAL")
    elif state["created_by"] != actor_id:
        raise PlatformError(403, "PAYABLE_MAKER_REQUIRED")


class Payables:
    def __init__(self, runtime: PlatformRuntime, source: PayableSource | None, *,
                 bus: CommandBus | None = None):
        if runtime.config.environment not in {"test", "development"} or runtime.config.synthetic_providers is not True:
            raise PlatformError(500, "PAYABLE_SYNTHETIC_ONLY")
        self.source = source
        # Payment batches and cost records live beside the payable. Their owner reports them here.
        self.follow_up: Callable[[UUID, UUID], dict] = lambda tenant, uid: {}
        # Explicit injection only: a durable bus replaces the runtime's in-memory
        # bus wholesale. There is no second, parallel command path or dual write.
        # Composing twice on the same runtime must fail the same way regardless of
        # which bus backs it -- CommandBus.register() below is what enforces that.
        self.bus = bus if bus is not None else runtime.commands
        # As in M14 VendorGovernance, a receipt can be returned before the handler.
        # Require entry via execute() even for replay, never a login role alone.
        self._dispatch = str(uuid4())
        for name in _INPUTS:
            self.bus.register(HandlerSpec(name, AGGREGATE, "M14", frozenset({self._dispatch}), self._handle))

    def read(self, actor: Principal, uid: UUID) -> dict:
        check_identity(actor)
        authorize(actor, _READERS)
        with snapshot(self.bus.store, actor.tenant_id):
            row = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
            if row is None:
                raise PlatformError(404, "PAYABLE_NOT_FOUND")
            return {**self._view(actor.tenant_id, uid, row.state), **self.follow_up(actor.tenant_id, uid),
                    "payable_id": str(uid), "version": row.version}

    def list(self, actor: Principal) -> list[dict]:
        """Work queue rows, newest first."""
        check_identity(actor)
        authorize(actor, _READERS)
        with snapshot(self.bus.store, actor.tenant_id):
            return self._list(actor)

    def _list(self, actor: Principal) -> list[dict]:
        found = rows(self.bus.store, actor.tenant_id, AGGREGATE)
        return [{
            "payable_id": str(row.aggregate_id), "tenant_id": str(row.tenant_id), "version": row.version, "status": row.state["status"],
            "purpose": row.state["purpose"], "created_by": row.state["created_by"],
            **{name: row.state["voucher"][name] for name in (
                "supplier_id", "gross", "period_start", "period_end", "expense_category", "cost_center",
                "budget_cleared", "account_verified")},
            "payment_status": row.state["payment_status"], "payment_batch_id": None,
            "cost_status": cost_status(row.state["voucher"]),
            "similar_payable_ids": sorted(str(other.aggregate_id) for other in found
                                          if similar(row.state["voucher"], other.state["voucher"])),
            **self.follow_up(actor.tenant_id, row.aggregate_id),
        } for row in reversed(found)]

    def _view(self, tenant: UUID, uid: UUID, state: dict) -> dict:
        """The stored record and what other payables currently say about it. Only the record is evidence."""
        return {**state, "payment_batch_id": None, "cost_status": cost_status(state["voucher"]), "similar_payable_ids": sorted(
            str(row.aggregate_id) for row in rows(self.bus.store, tenant, AGGREGATE)
            if row.aggregate_id != uid and similar(state["voucher"], row.state["voucher"]))}

    def execute(self, actor: Principal, name: str, payload: dict, *, uid: UUID | None = None,
                expected_version: int, key: str, correlation_id: UUID | None = None) -> CommandResult:
        if (name not in _INPUTS or type(expected_version) is not int or expected_version < 0
                or not isinstance(key, str) or not isinstance(payload, dict)):
            raise PlatformError(422, "PAYABLE_COMMAND_INVALID")
        check_identity(actor)
        # Preserve the original JSON fields for the bus fingerprint. Trimming a
        # business purpose for storage must not collapse two different requests.
        payload = dict(payload)
        try:
            body = _INPUTS[name].model_validate(payload)
        except ValidationError:
            raise PlatformError(422, "PAYABLE_INPUT_INVALID") from None
        if isinstance(body, Claim):
            if uid is not None or expected_version != 0:
                raise PlatformError(422, "PAYABLE_CREATE_INVALID")
            uid = payable_id(actor.tenant_id, body.voucher_id)
        elif not isinstance(uid, UUID) or not expected_version:
            raise PlatformError(422, "PAYABLE_TARGET_INVALID")

        command = Command(name, AGGREGATE, uid, expected_version, key, payload,
                          correlation_id=correlation_id or uuid4())
        try:
            authorize(actor, frozenset({FINANCE_CHECKER if name == APPROVE else FINANCE_OPERATOR}))
            if name != CREATE:
                _participant(self.read(actor, uid), name, actor)
            result = self.bus.execute(command, replace(actor, roles=actor.roles | {self._dispatch}))
            return replace(result, response=self._view(actor.tenant_id, uid, dict(result.response)))
        except PlatformError as exc:
            if exc.status == 403:
                self.bus.store.record_denial(command, actor, exc.code)
            if name == CREATE and exc.code == "STALE_AGGREGATE_VERSION":
                raise PlatformError(409, "PAYABLE_DUPLICATE_VOUCHER", str(uid)) from None
            raise

    def _current(self, tenant: UUID, voucher_id: UUID, acceptance_id: UUID | None) -> Originals:
        if self.source is None:
            raise PlatformError(503, "PAYABLE_SOURCE_UNAVAILABLE", retryable=True)
        try:
            source = self.source.current(tenant, voucher_id, acceptance_id)
            if source is None:
                raise PlatformError(404, "PAYABLE_VOUCHER_NOT_FOUND")
            return Originals.model_validate(source)
        except OSError:
            raise PlatformError(503, "PAYABLE_SOURCE_UNAVAILABLE", retryable=True) from None
        except ValidationError:
            raise PlatformError(409, "PAYABLE_SOURCE_INVALID") from None

    def _handle(self, state: dict | None, command: Command, actor: Principal) -> HandlerResult:
        name, tenant, actor_id = command.name, actor.tenant_id, str(actor.actor_id)
        before = dict(state or {})
        if name == CREATE:
            claim = Claim.model_validate(command.payload)
            source = self._current(tenant, claim.voucher_id, None)
            voucher = check_voucher(source, tenant, claim.voucher_id, claim.voucher_version)
            state = {
                "status": "draft", "created_by": actor_id, "purpose": claim.purpose,
                "voucher": voucher.model_dump(mode="json"), "acceptance": None, "policy": None,
                "submitted_by": None, "approved_by": None, "previous_reviews": [],
                "payment_status": "not_initiated", "simulation_only": True,
            }
        else:
            if state is None:
                raise PlatformError(404, "PAYABLE_NOT_FOUND")
            _participant(state, name, actor)
            self._transition(state, command, actor)

        event = PendingEvent(EVENT, {
            "status": state["status"], "voucher_version": state["voucher"]["version"],
            "acceptance_version": state["acceptance"]["version"] if state["acceptance"] else None,
            "simulation_only": True,
        })
        return HandlerResult(
            state, (event,), response={**state, "payable_id": str(command.aggregate_id),
                                       "version": command.expected_version + 1},
            classification="financial",
            changed_fields=tuple(key for key in state if key not in before or state[key] != before[key]),
        )

    def _transition(self, state: dict, command: Command, actor: Principal) -> None:
        name = command.name
        if (state["status"] == "approved" or (name == SUBMIT and state["status"] != "verified")
                or (name == APPROVE and state["status"] != "submitted")):
            raise PlatformError(409, "PAYABLE_STATE_CONFLICT")
        prior = state["voucher"]
        if name == VERIFY:
            expected = Verification.model_validate(command.payload)
        else:
            accepted = state["acceptance"]
            expected = Verification(voucher_version=prior["version"], acceptance_id=accepted["acceptance_id"],
                                    acceptance_version=accepted["version"])

        tenant, uid = actor.tenant_id, UUID(prior["voucher_id"])
        source = self._current(tenant, uid, expected.acceptance_id)
        voucher = check_voucher(source, tenant, uid, expected.voucher_version)
        acceptance = check_acceptance(voucher, source.acceptance, expected)
        current = voucher.model_dump(mode="json")
        proof = acceptance.model_dump(mode="json")
        if (current["supplier_id"] != prior["supplier_id"] or voucher.version < prior["version"]
                or (voucher.version == prior["version"] and current != prior)):
            raise PlatformError(412, "PAYABLE_VOUCHER_CHANGED")
        previous = state["acceptance"]
        if previous and previous["acceptance_id"] == proof["acceptance_id"] and (
            proof["version"] < previous["version"] or (proof["version"] == previous["version"] and proof != previous)
        ):
            raise PlatformError(412, "PAYABLE_ACCEPTANCE_CHANGED")

        if name == VERIFY:
            # A correction keeps the old evidence and always cancels a pending submission.
            previous_review = {
                "version": command.expected_version,
                **{field: state[field] for field in ("status", "voucher", "acceptance", "policy", "submitted_by")},
            }
            state["previous_reviews"] = [*state["previous_reviews"], previous_review]
            state.update(status="verified", voucher=current, acceptance=proof, submitted_by=None, policy=None)
            return

        policy = check_policy(voucher, source.policy).model_dump(mode="json")
        if name == SUBMIT:
            state.update(status="submitted", submitted_by=str(actor.actor_id), policy=policy)
        elif policy != state["policy"]:
            raise PlatformError(412, "PAYABLE_POLICY_CHANGED")
        else:
            state.update(status="approved", approved_by=str(actor.actor_id))
