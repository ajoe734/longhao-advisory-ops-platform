"""Member Portfolio authority. Provider references can only be read through ports."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Mapping
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from longhao_platform.bus import HandlerSpec
from longhao_platform.types import Command, HandlerResult, PendingEvent, PlatformError, Principal

from . import execution_view
from .outcomes import ExecutionOutcome, evaluate_execution
from .ports import (
    ADVISOR, SUPERVISOR, ExecutionEvidencePort, ExecutionPurpose, ExecutionTarget,
    MemberDecisionReference, MemberEligibilityPort, MemberInputPort, MemberPortfolioBinding, MemberService,
)

MEMBER = "member"
ANALYSIS = "member_portfolio_analysis"
REPORTING = "member_execution_reporting"
POLICY_VERSION = "synthetic-member-portfolio-v1"
POLICY_TEXT = "親帶專屬投組僅使用已授權的會員資料提供建議。執行回報為會員自行提供的證據。"
POLICY_SHA256 = hashlib.sha256(POLICY_TEXT.encode()).hexdigest()
AGGREGATE = "member_portfolio_workspace"
EVENT = "member_portfolio.changed"
SET_AUTHORIZATION = "set_member_portfolio_authorization"
BIND_SOURCE = "bind_member_portfolio_source"
REPORT_ADOPTION = "report_member_portfolio_adoption"
# The consent still covers the bound source. Staff may see which source it is; only `active` may use it.
SOURCE_COVERED = frozenset({"source_stale", "active"})
_NO_PROFILE_VERSION = object()


def wire_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed
    except (AttributeError, ValueError):
        pass
    raise PlatformError(422, "TIMESTAMP_INVALID", "回報執行時間需要包含時區。")


def portfolio_ref(tenant_id: UUID, contract_id: UUID) -> UUID:
    return uuid5(NAMESPACE_URL, f"longhao:member-portfolio:{tenant_id}:{contract_id}")


def empty_state() -> dict[str, Any]:
    return {"authorizations": [], "portfolio": None, "source_history": [], "adoption_reports": []}


class MemberPortfolioService:
    def __init__(self, runtime: Any, eligibility: MemberEligibilityPort, inputs: MemberInputPort,
                 *, executions: ExecutionEvidencePort | None = None) -> None:
        self.runtime = runtime
        self.eligibility = eligibility
        self.inputs = inputs
        self.executions = executions
        for name, role, handler in (
            (SET_AUTHORIZATION, MEMBER, self._set_authorization),
            (BIND_SOURCE, SUPERVISOR, self._bind_source),
            (REPORT_ADOPTION, MEMBER, self._report_adoption),
        ):
            runtime.commands.register(HandlerSpec(name, AGGREGATE, "M02", frozenset({role}), handler))

    def _read(self, tenant_id: UUID, contract_id: UUID) -> tuple[int, dict]:
        row = self.runtime.store.aggregate(tenant_id, AGGREGATE, contract_id)
        return (row.version + 1, row.state) if row else (1, empty_state())

    @staticmethod
    def _authorization(state: Mapping[str, Any]) -> dict | None:
        rows = state["authorizations"]
        return rows[-1] if rows else None

    @staticmethod
    def _member(principal: Principal) -> bool:
        return principal.actor_type == "customer" and MEMBER in principal.roles

    @staticmethod
    def _staff(principal: Principal, role: str) -> bool:
        return principal.actor_type == "human" and role in principal.roles

    def _authorize_reader(self, principal: Principal) -> None:
        if not principal.enabled or not (
            self._member(principal) or self._staff(principal, ADVISOR) or self._staff(principal, SUPERVISOR)
        ):
            raise PlatformError(403, "MEMBER_WORKSPACE_FORBIDDEN")

    @staticmethod
    def _service_effective(service: MemberService) -> bool:
        return (
            service.entitlement_id is not None
            and service.entitlement_version is not None
            and service.valid_until is not None
            and service.valid_until > datetime.now(timezone.utc)
        )

    def _visible_status(self, principal: Principal, service: MemberService, state: Mapping[str, Any]) -> str | None:
        """The status this reader may see, or None. Visibility and status answer from one Profile version.
        Seeing the workspace is not using the source: decisions, reports and writes still need a binding."""
        member, supervisor = self._member(principal), self._staff(principal, SUPERVISOR)
        portfolio = state["portfolio"]
        if member:
            related = self.eligibility.customer_for(principal.tenant_id, principal.actor_id) == service.customer_id
        else:
            related = supervisor or (portfolio is not None and portfolio["advisor_id"] == str(principal.actor_id))
        if not related:
            return None
        status = self._status(service, state, self.eligibility.profile_version(principal.tenant_id, service.customer_id))
        if member:
            return status if status != "service_inactive" else None
        return status if supervisor or status in SOURCE_COVERED else None

    def _record(self, principal: Principal, contract_id: UUID) -> tuple[MemberService, int, dict, str]:
        self._authorize_reader(principal)
        service = self.eligibility.contract(principal.tenant_id, contract_id)
        version, state = self._read(principal.tenant_id, contract_id)
        status = self._visible_status(principal, service, state) if service is not None else None
        if status is None:
            raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        return service, version, state, status

    def _status(self, service: MemberService, state: Mapping[str, Any], profile_version: int | None) -> str:
        """The only judgement of whether the source may be used. `source_stale` means that
        nothing but the source's own validity has lapsed; the consent still covers it."""
        authorization = self._authorization(state)
        portfolio = state["portfolio"]
        if not self._service_effective(service):
            return "service_inactive"
        if (
            authorization is None or ANALYSIS not in authorization["scopes"]
            or authorization["profile_version"] != profile_version
            or authorization["policy_version"] != POLICY_VERSION
        ):
            return "authorization_required"
        if (
            portfolio is None or portfolio["authorization_id"] != authorization["analysis_grant_id"]
            or portfolio["profile_version"] != profile_version
        ):
            return "source_required"
        if parse_time(portfolio["source_valid_until"]) <= datetime.now(timezone.utc):
            return "source_stale"
        return "active"

    def _binding(
        self, tenant_id: UUID, service: MemberService, state: Mapping[str, Any],
        *, profile_version: int | None = _NO_PROFILE_VERSION,
    ) -> MemberPortfolioBinding | None:
        # `eligibility.profile_version` is a real, lockable M01 read. Most
        # callers want it fetched here, at this call's own point in time.
        # `_execution_context`'s staleness recheck instead fetches it itself
        # *before* taking its final, authoritative M02 read and passes the
        # already-resolved value in, so nothing blocks after that last read.
        live_profile_version = (
            self.eligibility.profile_version(tenant_id, service.customer_id)
            if profile_version is _NO_PROFILE_VERSION else profile_version
        )
        if self._status(service, state, live_profile_version) != "active":
            return None
        return self._active_binding(tenant_id, service, state)

    def _active_binding(
        self, tenant_id: UUID, service: MemberService, state: Mapping[str, Any],
    ) -> MemberPortfolioBinding:
        authorization = self._authorization(state)
        portfolio = state["portfolio"]
        return MemberPortfolioBinding(
            tenant_id, portfolio_ref(tenant_id, service.contract_id), service.contract_id,
            UUID(authorization["member_id"]), service.customer_id, portfolio["agent_ref"],
            UUID(portfolio["authorization_id"]), UUID(authorization["id"]), authorization["version"], portfolio["profile_version"],
            service.entitlement_id, service.entitlement_version, service.valid_until,
            UUID(portfolio["source_snapshot_id"]), parse_time(portfolio["source_as_of"]),
            parse_time(portfolio["source_valid_until"]), parse_time(portfolio["bound_at"]),
        )

    def lookup_binding(self, tenant_id: UUID, member_portfolio_ref: UUID) -> MemberPortfolioBinding | None:
        # In the synthetic read model, derive the stable reference from the
        # contract. The SQL proposal supplies a tenant/reference index.
        service = next((
            row for row in self.eligibility.contracts(tenant_id)
            if portfolio_ref(tenant_id, row.contract_id) == member_portfolio_ref
        ), None)
        if service is None:
            return None
        _, state = self._read(tenant_id, service.contract_id)
        return self._binding(tenant_id, service, state)

    def list_workspaces(self, principal: Principal, cursor: UUID | None, limit: int) -> dict:
        self._authorize_reader(principal)
        rows = []
        for service in sorted(self.eligibility.contracts(principal.tenant_id), key=lambda row: row.contract_id):
            if cursor is not None and service.contract_id <= cursor:
                continue
            version, state = self._read(principal.tenant_id, service.contract_id)
            status = self._visible_status(principal, service, state)
            if status is not None:
                rows.append(self._summary(principal.tenant_id, service, version, state, status))
                if len(rows) > limit:
                    break
        return {"items": rows[:limit], "next_cursor": rows[limit - 1]["contract_id"] if len(rows) > limit else None}

    def _owned_contract_ids(self, principal: Principal) -> tuple[UUID, ...]:
        if not principal.enabled or not self._member(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        customer_id = self.eligibility.customer_for(principal.tenant_id, principal.actor_id)
        if customer_id is None:
            raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        return self.eligibility.owned_contract_ids(principal.tenant_id, customer_id)

    def withdrawable_authorizations(self, principal: Principal, cursor: UUID | None, limit: int) -> dict:
        rows = []
        for contract_id in sorted(self._owned_contract_ids(principal)):
            if cursor is not None and contract_id <= cursor:
                continue
            version, state = self._read(principal.tenant_id, contract_id)
            authorization = self._authorization(state)
            if not authorization or not authorization["scopes"] or authorization["member_id"] != str(principal.actor_id):
                continue
            rows.append({
                "contract_id": str(contract_id), "version": version,
                "authorization_version": authorization["version"], "scopes": authorization["scopes"],
            })
            if len(rows) > limit:
                break
        return {
            "items": rows[:limit], "next_cursor": rows[limit - 1]["contract_id"] if len(rows) > limit else None,
            "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256,
        }

    @staticmethod
    def _summary(tenant_id: UUID, service: MemberService, version: int, state: Mapping[str, Any], status: str) -> dict:
        portfolio = state["portfolio"]
        return {
            "contract_id": str(service.contract_id), "customer_id": str(service.customer_id),
            "member_portfolio_ref": str(portfolio_ref(tenant_id, service.contract_id)) if portfolio else None,
            "version": version, "status": status,
        }

    def detail(self, principal: Principal, contract_id: UUID) -> dict:
        service, version, state, status = self._record(principal, contract_id)
        summary = self._summary(principal.tenant_id, service, version, state, status)
        authorization = self._authorization(state)
        member = self._member(principal)
        binding = self._active_binding(principal.tenant_id, service, state) if status == "active" else None
        # Staff also see which source expired and when. Every use of it still requires `binding`.
        source_shown = member or status in SOURCE_COVERED
        allowed_actions = []
        if member and (service.entitlement_id is not None or authorization is not None):
            allowed_actions.append(SET_AUTHORIZATION)
        if self._staff(principal, SUPERVISOR) and status in {"source_required", *SOURCE_COVERED}:
            allowed_actions.append(BIND_SOURCE)
        if member and binding and principal.actor_id == binding.member_id and REPORTING in authorization["scopes"]:
            allowed_actions.append(REPORT_ADOPTION)
        decisions = [] if binding is None else [
            self._decision_view(ExecutionTarget(binding, row), principal, state["adoption_reports"])
            for row in self._decisions(binding) if not member or self._published_for(row, service.customer_id)
        ]
        return {
            **summary,
            "policy_status": "TBD", "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256,
            "policy_text": POLICY_TEXT,
            "authorization": authorization,
            "authorization_history": state["authorizations"] if member else [],
            "portfolio": state["portfolio"] if source_shown else None,
            "source_history": state["source_history"] if source_shown else [],
            "entitlement_id": str(service.entitlement_id) if service.entitlement_id else None,
            "entitlement_valid_until": wire_time(service.valid_until) if service.valid_until else None,
            "decisions": decisions,
            "adoption_reports": state["adoption_reports"] if binding or member else [],
            "allowed_actions": allowed_actions,
        }

    def execute(self, principal: Principal, command: Command):
        if command.name in {SET_AUTHORIZATION, REPORT_ADOPTION} and not self._member(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.name == BIND_SOURCE and not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.name == SET_AUTHORIZATION and not command.payload["scopes"]:
            if command.aggregate_id not in self._owned_contract_ids(principal):
                raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        else:
            self._record(principal, command.aggregate_id)
        return self.runtime.commands.execute(command, principal)

    def _require_contract(self, principal: Principal, contract_id: UUID) -> MemberService:
        service = self.eligibility.contract(principal.tenant_id, contract_id)
        if service is None or (
            self._member(principal)
            and self.eligibility.customer_for(principal.tenant_id, principal.actor_id) != service.customer_id
        ):
            raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        return service

    def _set_authorization(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        if not self._member(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        state = current or empty_state()
        prior = self._authorization(state)
        scopes = command.payload["scopes"]
        if prior and prior["scopes"] and prior["member_id"] != str(principal.actor_id):
            raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        if scopes:
            service = self._require_contract(principal, command.aggregate_id)
            profile_version = self.eligibility.profile_version(principal.tenant_id, service.customer_id)
            if service.entitlement_id is None or profile_version is None:
                raise PlatformError(409, "MEMBER_SERVICE_INACTIVE")
        else:
            if command.aggregate_id not in self._owned_contract_ids(principal):
                raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
            if prior is None or not prior["scopes"]:
                raise PlatformError(409, "AUTHORIZATION_NOT_FOUND")
            profile_version = prior["profile_version"]
        if command.payload["policy_version"] != POLICY_VERSION or command.payload["policy_sha256"] != POLICY_SHA256:
            raise PlatformError(409, "MEMBER_POLICY_STALE", "請重新讀取授權條款。")
        analysis_id = None
        if ANALYSIS in scopes:
            if (
                prior and prior["analysis_grant_id"] and prior["member_id"] == str(principal.actor_id)
                and prior["profile_version"] == profile_version and prior["policy_version"] == POLICY_VERSION
            ):
                analysis_id = prior["analysis_grant_id"]
            else:
                analysis_id = str(uuid4())
        state["authorizations"].append({
            "id": str(uuid4()), "version": len(state["authorizations"]) + 1, "scopes": scopes,
            "analysis_grant_id": analysis_id, "member_id": str(principal.actor_id),
            "profile_version": profile_version, "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256,
            "recorded_at": wire_time(datetime.now(timezone.utc)),
        })
        return self._outcome(state, command, "authorization")

    def _bind_source(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        if not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = current or empty_state()
        authorization = self._authorization(state)
        profile_version = self.eligibility.profile_version(principal.tenant_id, service.customer_id)
        if service.entitlement_id is None:
            raise PlatformError(409, "MEMBER_SERVICE_INACTIVE")
        if (
            authorization is None or ANALYSIS not in authorization["scopes"] or authorization["profile_version"] != profile_version
            or authorization["policy_version"] != POLICY_VERSION
        ):
            raise PlatformError(409, "MEMBER_AUTHORIZATION_REQUIRED")
        advisor = UUID(command.payload["advisor_id"])
        if not self.eligibility.advisor_is_authorized(principal.tenant_id, advisor):
            raise PlatformError(422, "MEMBER_ADVISOR_NOT_AUTHORIZED")
        source = self.inputs.source(principal.tenant_id, UUID(command.payload["source_snapshot_id"]))
        now = datetime.now(timezone.utc)
        if (
            source is None or source.tenant_id != principal.tenant_id or source.customer_id != service.customer_id
            or source.source_kind not in {"member_self_report", "authorized_member_snapshot"}
        ):
            raise PlatformError(404, "MEMBER_SOURCE_NOT_FOUND")
        if (
            source.profile_version != profile_version or not source.observed_at <= source.received_at <= now < source.valid_until
            or not 1 <= len(source.agent_ref) <= 160 or not 1 <= len(source.source_ref) <= 256
            or not 1 <= len(source.investment_condition_ref) <= 256
            or not re.fullmatch(r"[a-f0-9]{64}", source.evidence_sha256)
        ):
            raise PlatformError(409, "MEMBER_SOURCE_STALE_OR_UNVERIFIED")
        previous = state["portfolio"]
        if previous and parse_time(previous["source_as_of"]) > source.observed_at:
            raise PlatformError(409, "MEMBER_SOURCE_OUT_OF_ORDER")
        state["portfolio"] = {
            "member_portfolio_ref": str(portfolio_ref(principal.tenant_id, service.contract_id)),
            "advisor_id": str(advisor), "authorization_id": authorization["analysis_grant_id"],
            "profile_version": profile_version, "agent_ref": source.agent_ref,
            "source_snapshot_id": str(source.id), "source_ref": source.source_ref, "source_kind": source.source_kind,
            "source_as_of": wire_time(source.observed_at), "source_received_at": wire_time(source.received_at),
            "source_valid_until": wire_time(source.valid_until), "source_sha256": source.evidence_sha256,
            "investment_condition_ref": source.investment_condition_ref, "bound_at": wire_time(now),
        }
        state["source_history"].append(state["portfolio"])
        return self._outcome(state, command, "portfolio")

    def _decisions(self, binding: MemberPortfolioBinding) -> tuple[MemberDecisionReference, ...]:
        now = datetime.now(timezone.utc)
        return tuple(sorted((
            row for row in self.inputs.decisions(binding.tenant_id, binding.member_portfolio_ref)
            if row.tenant_id == binding.tenant_id and row.member_portfolio_ref == binding.member_portfolio_ref
            and row.customer_id == binding.customer_id and row.agent_ref == binding.agent_ref
            and row.authorization_id == binding.authorization_id and row.profile_version == binding.profile_version
            and row.source_snapshot_id == binding.source_snapshot_id and binding.bound_at <= row.decision_at <= now
            and (row.publication_id is None or self._published_for(row, binding.customer_id))
        ), key=lambda row: (row.decision_at, row.id), reverse=True))

    @staticmethod
    def _published_for(row: MemberDecisionReference, customer_id: UUID) -> bool:
        return (
            row.recipient_customer_id == customer_id and row.publication_id is not None
            and row.report_version_id is not None and row.research_kind in {"shared", "supplemental"}
            and row.published_at is not None and row.decision_at <= row.published_at <= datetime.now(timezone.utc)
        )

    def _execution_context(
        self, principal: Principal, contract_id: UUID, decision_id: UUID, *, confirm_fresh: bool = False,
    ) -> tuple[ExecutionTarget, int, dict]:
        service, version, state, _ = self._record(principal, contract_id)
        binding = self._binding(principal.tenant_id, service, state)
        if (
            binding is None or binding.contract_id != contract_id
            or REPORTING not in self._authorization(state)["scopes"]
            or self.eligibility.customer_for(binding.tenant_id, binding.member_id) != binding.customer_id
            or (self._member(principal) and principal.actor_id != binding.member_id)
            or (self._staff(principal, ADVISOR) and not self._staff(principal, SUPERVISOR)
                and not self.eligibility.advisor_is_authorized(binding.tenant_id, principal.actor_id))
        ):
            raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        matches = [row for row in self._decisions(binding) if row.id == decision_id]
        if confirm_fresh:
            # `_decisions` above, and `profile_version`/`eligibility.contract`/
            # `customer_for`/`advisor_is_authorized` below, all read outside
            # the M02 aggregate and can block on or race a concurrent command
            # (reauthorization, a withdrawn scope, a new adoption report, an
            # entitlement suspension). Resolve every one of them first; only
            # *then* take the authoritative M02 version/state as this
            # branch's literal last read, with nothing blocking after it, so
            # a write landing on M02 during any of the earlier blocking reads
            # still shows up in the version/scopes this call returns.
            # `profile_version` is read *before* `eligibility.contract`: it
            # is the one backed by a real lock (the M01 repository), so an
            # entitlement write (e.g. a suspension) landing while this call
            # waits on that lock must still be visible to the `contract()`
            # read taken right after it, not missed by a `service` snapshot
            # already taken earlier. Reusing this profile version in
            # `_binding` below means `_binding` needs no M01 read of its own
            # after that final M02 read -- avoiding the previous round's bug
            # (the M02 snapshot taken *before* these blocking reads, missing
            # a write landing during them) without reintroducing this
            # round's bug (ending on another M01 read *after* the snapshot,
            # missing a write landing during that read instead). The first
            # (outcome-building) call needs no such re-sync: a race during
            # its own reads is already caught by the outer staleness
            # compare, via this confirming call's version.
            profile_version = self.eligibility.profile_version(principal.tenant_id, binding.customer_id)
            service = self.eligibility.contract(principal.tenant_id, contract_id)
            if (
                service is None
                or self.eligibility.customer_for(binding.tenant_id, binding.member_id) != binding.customer_id
                or (self._staff(principal, ADVISOR) and not self._staff(principal, SUPERVISOR)
                    and not self.eligibility.advisor_is_authorized(binding.tenant_id, principal.actor_id))
            ):
                raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
            version, state = self._read(principal.tenant_id, contract_id)
            binding = self._binding(principal.tenant_id, service, state, profile_version=profile_version)
            if (
                binding is None or binding.contract_id != contract_id
                or REPORTING not in self._authorization(state)["scopes"]
                or (self._member(principal) and principal.actor_id != binding.member_id)
            ):
                raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        if len(matches) != 1 or not self._published_for(matches[0], binding.customer_id):
            raise PlatformError(404, "MEMBER_DECISION_NOT_FOUND")
        return ExecutionTarget(binding, matches[0]), version, state

    def execution_outcome(self, principal: Principal, contract_id: UUID, decision_id: UUID,
                          *, purpose: ExecutionPurpose = "service") -> ExecutionOutcome:
        """Internal read only. Neither existing workspace scope grants access to a statement."""
        target, version, state = self._execution_context(principal, contract_id, decision_id)
        if purpose not in ("service", "internal_business_analysis") or (
            purpose == "internal_business_analysis" and self._member(principal)
        ):
            raise PlatformError(403, "MEMBER_PURPOSE_FORBIDDEN")
        outcome = evaluate_execution(
            target, state["adoption_reports"], reader_id=principal.actor_id, purpose=purpose,
            provider=self.executions, authorized_at=parse_time(self._authorization(state)["recorded_at"]),
        )
        # The post-read recheck guards the self-report snapshot above just as much as a
        # provider's verified dealing: with no provider configured, `outcome` is still
        # built from `state["adoption_reports"]` captured at the first read. Always
        # rechecking -- never only when `self.executions` is configured -- stops a
        # version bump or authorization change that lands mid-read from being returned
        # as if it were still current. `confirm_fresh=True` additionally covers a write
        # landing during this recheck's own `_decisions` read (not just before it).
        current, current_version, _ = self._execution_context(
            principal, contract_id, decision_id, confirm_fresh=True,
        )
        if (current, current_version) != (target, version):
            raise PlatformError(409, "MEMBER_WORKSPACE_CHANGED")
        return outcome

    def execution_outcome_view(self, principal: Principal, contract_id: UUID, decision_id: UUID,
                               *, purpose: ExecutionPurpose = "service") -> dict:
        """Minimal JSON-safe projection. Adds no authorization, source lookup
        or computation of its own; execution_outcome above is the only path."""
        outcome = self.execution_outcome(principal, contract_id, decision_id, purpose=purpose)
        return execution_view.project(decision_id, outcome)

    @staticmethod
    def _decision_view(target: ExecutionTarget, principal: Principal, reports: list[dict]) -> dict:
        row = target.decision
        outcome = evaluate_execution(target, reports, reader_id=principal.actor_id)
        return {
            "decision_id": str(row.id), "decided_at": wire_time(row.decision_at),
            "research_kind": row.research_kind,
            "report_version_id": str(row.report_version_id) if row.report_version_id else None,
            "publication_id": str(row.publication_id) if row.publication_id and row.recipient_customer_id == row.customer_id else None,
            "adoption_status": outcome.adoption_status,
            "execution_status": outcome.execution_status,
        }

    def _report_adoption(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        if not self._member(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = current or empty_state()
        authorization = self._authorization(state)
        binding = self._binding(principal.tenant_id, service, state)
        if (
            binding is None or principal.actor_id != binding.member_id
            or authorization is None or REPORTING not in authorization["scopes"]
        ):
            raise PlatformError(409, "MEMBER_REPORTING_NOT_AUTHORIZED")
        decision = next((row for row in self._decisions(binding) if str(row.id) == command.payload["decision_id"]), None)
        if decision is None or not self._published_for(decision, service.customer_id):
            raise PlatformError(404, "MEMBER_DECISION_NOT_FOUND")
        now = datetime.now(timezone.utc)
        performed = command.payload.get("executed_at")
        evidence = None
        if performed is not None:
            executed_at = parse_time(performed)
            if command.payload["adoption"] != "adopted" or not decision.published_at <= executed_at <= now:
                raise PlatformError(422, "MEMBER_EXECUTION_TIME_INVALID")
            evidence = {"id": str(uuid4()), "source": "member_self_report", "executed_at": wire_time(executed_at)}
        report = {
            "id": str(uuid4()), "decision_id": str(decision.id), "publication_id": str(decision.publication_id),
            "adoption": command.payload["adoption"], "execution_evidence": evidence,
            "report_version_id": str(decision.report_version_id), "research_kind": decision.research_kind,
            "authorization_id": authorization["id"], "authorization_version": authorization["version"],
            "member_id": str(principal.actor_id), "recorded_at": wire_time(now),
        }
        state["adoption_reports"].append(report)
        return self._outcome(state, command, "adoption", report["id"])

    @staticmethod
    def _outcome(state: dict, command: Command, change: str, report_id: str | None = None) -> HandlerResult:
        return HandlerResult(
            state=state, events=(PendingEvent(EVENT, {"contract_id": str(command.aggregate_id), "change": change}),),
            response={"contract_id": str(command.aggregate_id), "version": command.expected_version + 2, "adoption_report_id": report_id},
            classification="personal", changed_fields=(change,),
        )
