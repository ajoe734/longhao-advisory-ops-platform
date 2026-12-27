"""Member Portfolio authority. Provider references can only be read through ports."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from threading import RLock
from typing import Any, Mapping
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from longhao_platform.bus import HandlerSpec
from longhao_platform.types import Command, HandlerResult, PendingEvent, PlatformError, Principal

from . import execution_view
from .outcomes import ExecutionOutcome, evaluate_execution
from .ports import (
    ADVISOR,
    CONTRACT_OPERATOR,
    CONTRACT_SUPERVISOR,
    SUPERVISOR,
    BenchmarkReferencePort,
    DeliveryStagePort,
    ExecutionEvidencePort,
    ExecutionPurpose,
    ExecutionTarget,
    ExternalReferencePort,
    MemberDecisionReference,
    MemberEligibilityPort,
    MemberInputPort,
    MemberPortfolioBinding,
    MemberPortfolioPolicy,
    MemberService,
)
from .synthetic import SyntheticExternalReferenceAdapter, SyntheticMemberInputs

MEMBER = "member"
ANALYSIS = "member_portfolio_analysis"
REPORTING = "member_execution_reporting"
COMMERCIAL = "internal_business_analysis"
POLICY_VERSION = "synthetic-member-portfolio-v1"
POLICY_TEXT = "親帶專屬投組僅使用已授權的會員資料提供建議。執行回報為會員自行提供的證據。"
POLICY_SHA256 = hashlib.sha256(POLICY_TEXT.encode()).hexdigest()
AGGREGATE = "member_portfolio_workspace"
EVENT = "member_portfolio.changed"
SET_AUTHORIZATION = "set_member_portfolio_authorization"
BIND_SOURCE = "bind_member_portfolio_source"
REPORT_ADOPTION = "report_member_portfolio_adoption"
REQUEST_REFERENCE = "request_member_external_reference"
RECONCILE_REFERENCE = "reconcile_member_external_reference"
REQUEST_DATA_UPDATE = "request_member_data_update"
REPORT_DISCREPANCY = "report_member_execution_discrepancy"
# The consent still covers the bound source. Staff may see which source it is; only `active` may use it.
SOURCE_COVERED = frozenset({"source_stale", "source_conflict", "active"})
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
    return {
        "authorizations": [],
        "portfolio": None,
        "source_history": [],
        "adoption_reports": [],
        "reference_requests": [],
        "data_requests": [],
        "discrepancies": [],
        "source_conflict": None,
    }


def _normalize_state(state: Mapping[str, Any] | None) -> dict[str, Any]:
    base = empty_state()
    if state is None:
        return base
    for key, value in state.items():
        base[key] = value
    return base


class MemberPortfolioService:
    def __init__(
        self,
        runtime: Any,
        eligibility: MemberEligibilityPort,
        inputs: MemberInputPort,
        *,
        executions: ExecutionEvidencePort | None = None,
        reference_provider: ExternalReferencePort | None = None,
        delivery_stages: DeliveryStagePort | None = None,
        benchmarks: BenchmarkReferencePort | None = None,
        policy: MemberPortfolioPolicy | None = None,
    ) -> None:
        self.runtime = runtime
        self.eligibility = eligibility
        self.inputs = inputs
        self.executions = executions
        if reference_provider is None and isinstance(inputs, SyntheticMemberInputs):
            reference_provider = SyntheticExternalReferenceAdapter()
        self.reference_provider = reference_provider
        self.delivery_stages = delivery_stages
        self.benchmarks = benchmarks
        self.policy = policy or MemberPortfolioPolicy()
        self._agent_lock = RLock()
        for name, roles, handler in (
            (SET_AUTHORIZATION, frozenset({MEMBER}), self._set_authorization),
            (BIND_SOURCE, frozenset({SUPERVISOR}), self._bind_source),
            (REPORT_ADOPTION, frozenset({MEMBER}), self._report_adoption),
            (REQUEST_REFERENCE, frozenset({SUPERVISOR}), self._request_reference),
            (RECONCILE_REFERENCE, frozenset({SUPERVISOR}), self._reconcile_reference),
            (REQUEST_DATA_UPDATE, frozenset({SUPERVISOR, ADVISOR}), self._request_data_update),
            (REPORT_DISCREPANCY, frozenset({SUPERVISOR, ADVISOR}), self._report_discrepancy),
        ):
            runtime.commands.register(HandlerSpec(name, AGGREGATE, "M02", roles, handler))

    def _read(self, tenant_id: UUID, contract_id: UUID) -> tuple[int, dict]:
        row = self.runtime.store.aggregate(tenant_id, AGGREGATE, contract_id)
        return (row.version + 1, _normalize_state(row.state)) if row else (1, empty_state())

    @staticmethod
    def _authorization(state: Mapping[str, Any]) -> dict | None:
        rows = state["authorizations"]
        return rows[-1] if rows else None

    @staticmethod
    def _latest_reference_requests(state: Mapping[str, Any]) -> list[dict]:
        """Collapse append-only reference-request transitions to the latest row per request id."""
        latest: dict[str, dict] = {}
        for row in state.get("reference_requests", ()):
            latest[row["id"]] = row
        return list(latest.values())

    @classmethod
    def _pending_reference(cls, state: Mapping[str, Any]) -> dict | None:
        for row in reversed(cls._latest_reference_requests(state)):
            if row["status"] == "pending_unknown":
                return row
        return None

    @classmethod
    def _confirmed_reference(cls, state: Mapping[str, Any]) -> dict | None:
        for row in reversed(cls._latest_reference_requests(state)):
            if row["status"] == "confirmed":
                return row
        return None

    @staticmethod
    def _active_conflict(state: Mapping[str, Any]) -> dict | None:
        conflict = state.get("source_conflict")
        if conflict is not None and conflict.get("resolved_at") is None:
            return conflict
        return None

    @staticmethod
    def _member(principal: Principal) -> bool:
        return principal.actor_type == "customer" and MEMBER in principal.roles

    @staticmethod
    def _staff(principal: Principal, role: str) -> bool:
        return principal.actor_type == "human" and role in principal.roles

    @classmethod
    def _contract_reader(cls, principal: Principal) -> bool:
        return cls._staff(principal, CONTRACT_OPERATOR) or cls._staff(principal, CONTRACT_SUPERVISOR)

    def _authorize_reader(self, principal: Principal) -> None:
        if not principal.enabled or not (
            self._member(principal)
            or self._staff(principal, ADVISOR)
            or self._staff(principal, SUPERVISOR)
            or self._contract_reader(principal)
        ):
            raise PlatformError(403, "MEMBER_WORKSPACE_FORBIDDEN")

    def _is_contract_only_reader(self, principal: Principal) -> bool:
        return (
            not self._member(principal)
            and not self._staff(principal, SUPERVISOR)
            and not self._staff(principal, ADVISOR)
            and self._contract_reader(principal)
        )

    @staticmethod
    def _service_effective(service: MemberService) -> bool:
        return (
            service.entitlement_id is not None
            and service.entitlement_version is not None
            and service.valid_until is not None
            and service.valid_until > datetime.now(timezone.utc)
        )

    def _visible_record(
        self, principal: Principal, service: MemberService,
    ) -> tuple[MemberService, int, dict, str] | None:
        """Check the reader first, then resolve visibility and content from one Profile version.

        M01 can block. Re-read M02 contract and workspace state after waiting so a
        concurrent suspension, withdrawal, or reassignment is reflected in this response.
        """
        tenant = principal.tenant_id
        member = self._member(principal)
        supervisor = self._staff(principal, SUPERVISOR)
        contract_reader = self._contract_reader(principal)

        def assigned(state: Mapping[str, Any]) -> bool:
            portfolio = state["portfolio"]
            if portfolio is not None and portfolio["advisor_id"] == str(principal.actor_id):
                return True
            pending = self._pending_reference(state)
            if pending is not None and pending.get("advisor_id") == str(principal.actor_id):
                return True
            return False

        if member:
            if self.eligibility.customer_for(tenant, principal.actor_id) != service.customer_id:
                return None
        elif not supervisor and not contract_reader:
            _, previous = self._read(tenant, service.contract_id)
            if not assigned(previous):
                return None

        profile = self.eligibility.profile_version(tenant, service.customer_id)
        current = self.eligibility.contract(tenant, service.contract_id)
        if current is None or current.customer_id != service.customer_id or current.contract_id != service.contract_id:
            return None
        version, state = self._read(tenant, current.contract_id)
        status = self._status(current, state, profile)
        if member:
            visible = status != "service_inactive"
        elif supervisor or contract_reader:
            visible = True
        else:
            visible = assigned(state) and status in SOURCE_COVERED
        return (current, version, state, status) if visible else None

    def _record(self, principal: Principal, contract_id: UUID) -> tuple[MemberService, int, dict, str]:
        self._authorize_reader(principal)
        service = self.eligibility.contract(principal.tenant_id, contract_id)
        record = self._visible_record(principal, service) if service is not None else None
        if record is None:
            raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        return record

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
        if self._pending_reference(state) is not None and (
            portfolio is None or portfolio["authorization_id"] != authorization["analysis_grant_id"]
            or portfolio["profile_version"] != profile_version
        ):
            return "mapping_pending"
        if self._confirmed_reference(state) is not None and (
            portfolio is None or portfolio["authorization_id"] != authorization["analysis_grant_id"]
            or portfolio["profile_version"] != profile_version
        ):
            return "reference_confirmed"
        if (
            portfolio is None or portfolio["authorization_id"] != authorization["analysis_grant_id"]
            or portfolio["profile_version"] != profile_version
        ):
            return "source_required"
        if self._active_conflict(state) is not None:
            return "source_conflict"
        if parse_time(portfolio["source_valid_until"]) <= datetime.now(timezone.utc):
            return "source_stale"
        return "active"

    def _binding(
        self, tenant_id: UUID, service: MemberService, state: Mapping[str, Any],
        *, profile_version: int | None = _NO_PROFILE_VERSION,
    ) -> MemberPortfolioBinding | None:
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
            UUID(portfolio["authorization_id"]), UUID(authorization["id"]), authorization["version"],
            portfolio["profile_version"], service.entitlement_id, service.entitlement_version,
            service.valid_until, UUID(portfolio["source_snapshot_id"]), parse_time(portfolio["source_as_of"]),
            parse_time(portfolio["source_valid_until"]), parse_time(portfolio["bound_at"]),
        )

    def _ensure_agent_ref_unique(
        self, tenant_id: UUID, contract_id: UUID, customer_id: UUID, agent_ref: str,
    ) -> None:
        """Enforce G2: one external agent_ref may belong to only one customer per tenant."""
        for service in self.eligibility.contracts(tenant_id):
            if service.contract_id == contract_id and service.customer_id == customer_id:
                continue
            _, other_state = self._read(tenant_id, service.contract_id)
            other_portfolio = other_state.get("portfolio")
            if (
                other_portfolio is not None
                and other_portfolio.get("agent_ref") == agent_ref
                and service.customer_id != customer_id
            ):
                raise PlatformError(409, "MEMBER_AGENT_REF_CONFLICT", "此專屬外部參照已歸屬其他會員，不可共用。")
            for req in other_state.get("reference_requests", ()):
                if (
                    req.get("status") == "confirmed"
                    and req.get("agent_ref") == agent_ref
                    and service.customer_id != customer_id
                ):
                    raise PlatformError(409, "MEMBER_AGENT_REF_CONFLICT", "此專屬外部參照已歸屬其他會員，不可共用。")

    def lookup_binding(self, tenant_id: UUID, member_portfolio_ref: UUID) -> MemberPortfolioBinding | None:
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
            record = self._visible_record(principal, service)
            if record is not None:
                rows.append(self._summary(principal.tenant_id, *record))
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

    def list_reference_requests(self, principal: Principal, contract_id: UUID) -> dict:
        _, _, state, _ = self._record(principal, contract_id)
        if self._is_contract_only_reader(principal):
            return {"contract_id": str(contract_id), "items": [
                {
                    "id": row["id"], "status": row["status"], "requested_at": row["requested_at"],
                    "resolved_at": row.get("resolved_at"),
                }
                for row in state.get("reference_requests", ())
            ]}
        return {"contract_id": str(contract_id), "items": list(state.get("reference_requests", ()))}

    def list_data_requests(self, principal: Principal, contract_id: UUID) -> dict:
        _, _, state, _ = self._record(principal, contract_id)
        if self._is_contract_only_reader(principal):
            raise PlatformError(403, "MEMBER_WORKSPACE_FORBIDDEN")
        return {"contract_id": str(contract_id), "items": list(state.get("data_requests", ()))}

    def list_discrepancies(self, principal: Principal, contract_id: UUID) -> dict:
        _, _, state, _ = self._record(principal, contract_id)
        if self._is_contract_only_reader(principal):
            raise PlatformError(403, "MEMBER_WORKSPACE_FORBIDDEN")
        return {"contract_id": str(contract_id), "items": list(state.get("discrepancies", ()))}

    @staticmethod
    def _summary(tenant_id: UUID, service: MemberService, version: int, state: Mapping[str, Any], status: str) -> dict:
        portfolio = state["portfolio"]
        return {
            "contract_id": str(service.contract_id), "customer_id": str(service.customer_id),
            "member_portfolio_ref": str(portfolio_ref(tenant_id, service.contract_id)) if portfolio else None,
            "version": version, "status": status,
        }

    def _fresh_source_notice(self, tenant_id: UUID, customer_id: UUID) -> dict | None:
        latest_fn = getattr(self.inputs, "latest_source", None)
        if not callable(latest_fn):
            return None
        latest = latest_fn(tenant_id, customer_id)
        if latest is None:
            return None
        return {
            "source_snapshot_id": str(latest.id),
            "source_kind": latest.source_kind,
            "source_ref": latest.source_ref,
            "observed_at": wire_time(latest.observed_at),
            "valid_until": wire_time(latest.valid_until),
            "usable": False,
            "reason": "authorization_required",
        }

    def detail(self, principal: Principal, contract_id: UUID) -> dict:
        service, version, state, status = self._record(principal, contract_id)
        summary = self._summary(principal.tenant_id, service, version, state, status)
        authorization = self._authorization(state)
        member = self._member(principal)
        supervisor = self._staff(principal, SUPERVISOR)
        advisor = self._staff(principal, ADVISOR)
        contract_only = self._is_contract_only_reader(principal)
        binding = self._active_binding(principal.tenant_id, service, state) if status == "active" else None
        # Contract operators see activation readiness only, never holdings or private evidence (G1).
        source_shown = (not contract_only) and (member or status in SOURCE_COVERED)
        allowed_actions: list[str] = []
        if member and (service.entitlement_id is not None or authorization is not None):
            allowed_actions.append(SET_AUTHORIZATION)
        if supervisor and status in {"source_required", "reference_confirmed", *SOURCE_COVERED}:
            allowed_actions.append(BIND_SOURCE)
        if supervisor and status == "source_required" and self._pending_reference(state) is None and self._confirmed_reference(state) is None:
            allowed_actions.append(REQUEST_REFERENCE)
        if member and binding and principal.actor_id == binding.member_id and REPORTING in authorization["scopes"]:
            allowed_actions.append(REPORT_ADOPTION)
        decisions = [] if (contract_only or binding is None) else [
            self._decision_view(ExecutionTarget(binding, row), principal, state["adoption_reports"])
            for row in self._decisions(binding) if not member or self._published_for(row, service.customer_id)
        ]
        response: dict[str, Any] = {
            **summary,
            "policy_status": self.policy.policy_status,
            "policy_version": POLICY_VERSION,
            "policy_sha256": POLICY_SHA256,
            "policy_text": POLICY_TEXT,
            "authorization": authorization,
            "authorization_history": state["authorizations"] if member else [],
            "portfolio": state["portfolio"] if source_shown else None,
            "source_history": state["source_history"] if source_shown else [],
            "entitlement_id": str(service.entitlement_id) if service.entitlement_id else None,
            "entitlement_valid_until": wire_time(service.valid_until) if service.valid_until else None,
            "decisions": decisions,
            "adoption_reports": state["adoption_reports"] if (not contract_only and (binding or member)) else [],
            "allowed_actions": allowed_actions,
        }
        # Only attach UX5 extension fields when populated so untouched v4 workspaces stay
        # strictly compliant with the unmodified OpenAPI v4 schema (additionalProperties: false).
        if not contract_only:
            pending_ref = self._pending_reference(state)
            if pending_ref is not None or state.get("reference_requests"):
                response["reference_requests"] = list(state.get("reference_requests", ()))
                if supervisor and pending_ref is not None:
                    response["allowed_actions"] = [*allowed_actions, RECONCILE_REFERENCE]
            conflict = self._active_conflict(state)
            if conflict is not None:
                response["source_conflict"] = conflict
            if status == "authorization_required" and (member or supervisor or advisor):
                fresh = self._fresh_source_notice(principal.tenant_id, service.customer_id)
                if fresh is not None:
                    response["fresh_source_notice"] = fresh
            if state.get("data_requests"):
                response["data_requests"] = list(state.get("data_requests", ()))
            if state.get("discrepancies"):
                response["discrepancies"] = list(state.get("discrepancies", ()))
        return response

    def execute(self, principal: Principal, command: Command):
        if command.name in {SET_AUTHORIZATION, REPORT_ADOPTION} and not self._member(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.name in {BIND_SOURCE, REQUEST_REFERENCE, RECONCILE_REFERENCE} and not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.name in {REQUEST_DATA_UPDATE, REPORT_DISCREPANCY} and not (
            self._staff(principal, SUPERVISOR) or self._staff(principal, ADVISOR)
        ):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.name == SET_AUTHORIZATION and not command.payload["scopes"]:
            if command.aggregate_id not in self._owned_contract_ids(principal):
                raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        else:
            self._record(principal, command.aggregate_id)
        if command.name in {BIND_SOURCE, REQUEST_REFERENCE, RECONCILE_REFERENCE}:
            with self._agent_lock:
                return self.runtime.commands.execute(command, principal)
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
        state = _normalize_state(current)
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
            if prior is None:
                # G3: record the member's explicit initial decline without blocking on missing prior grant.
                service = self._require_contract(principal, command.aggregate_id)
                profile_version = self.eligibility.profile_version(principal.tenant_id, service.customer_id)
            elif not prior["scopes"]:
                raise PlatformError(409, "AUTHORIZATION_NOT_FOUND")
            else:
                # Preserve zero eligibility/Profile reads on active-grant withdrawal.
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
        state = _normalize_state(current)
        authorization = self._authorization(state)
        profile_version = self.eligibility.profile_version(principal.tenant_id, service.customer_id)
        if service.entitlement_id is None:
            raise PlatformError(409, "MEMBER_SERVICE_INACTIVE")
        if (
            authorization is None or ANALYSIS not in authorization["scopes"]
            or authorization["profile_version"] != profile_version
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
        # G2: reject cross-member reuse of an exclusive agent_ref.
        self._ensure_agent_ref_unique(principal.tenant_id, service.contract_id, service.customer_id, source.agent_ref)
        previous = state["portfolio"]
        if previous and parse_time(previous["source_as_of"]) > source.observed_at:
            raise PlatformError(409, "MEMBER_SOURCE_OUT_OF_ORDER")
        entry = {
            "member_portfolio_ref": str(portfolio_ref(principal.tenant_id, service.contract_id)),
            "advisor_id": str(advisor), "authorization_id": authorization["analysis_grant_id"],
            "profile_version": profile_version, "agent_ref": source.agent_ref,
            "source_snapshot_id": str(source.id), "source_ref": source.source_ref, "source_kind": source.source_kind,
            "source_as_of": wire_time(source.observed_at), "source_received_at": wire_time(source.received_at),
            "source_valid_until": wire_time(source.valid_until), "source_sha256": source.evidence_sha256,
            "investment_condition_ref": source.investment_condition_ref, "bound_at": wire_time(now),
        }
        state["portfolio"] = entry
        state["source_history"].append(entry)
        # G8: same-timestamp contradicting snapshots stay on record and immediately hold new advice.
        if previous and parse_time(previous["source_as_of"]) == source.observed_at:
            if (
                previous["source_sha256"] != source.evidence_sha256
                or (
                    source.holdings_digest is not None
                    and previous.get("holdings_digest") is not None
                    and previous.get("holdings_digest") != source.holdings_digest
                )
            ):
                state["source_conflict"] = {
                    "detected_at": wire_time(now),
                    "source_as_of": wire_time(source.observed_at),
                    "source_snapshot_ids": [previous["source_snapshot_id"], str(source.id)],
                    "resolved_at": None,
                }
        elif previous and parse_time(previous["source_as_of"]) < source.observed_at:
            conflict = self._active_conflict(state)
            if conflict is not None:
                state["source_conflict"] = {
                    **conflict,
                    "resolved_at": wire_time(now),
                    "resolved_by_snapshot_id": str(source.id),
                }
        return self._outcome(state, command, "portfolio")

    def _request_reference(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G21: create a single traceable external reference request; unknown stays pending."""
        if not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        authorization = self._authorization(state)
        profile_version = self.eligibility.profile_version(principal.tenant_id, service.customer_id)
        if not self._service_effective(service):
            raise PlatformError(409, "MEMBER_SERVICE_INACTIVE")
        if (
            authorization is None or ANALYSIS not in authorization["scopes"]
            or authorization["profile_version"] != profile_version
            or authorization["policy_version"] != POLICY_VERSION
        ):
            raise PlatformError(409, "MEMBER_AUTHORIZATION_REQUIRED")
        if self._pending_reference(state) is not None:
            raise PlatformError(409, "MEMBER_REFERENCE_REQUEST_PENDING", "原建立請求結果待查，請查原請求。")
        if self._confirmed_reference(state) is not None:
            raise PlatformError(409, "MEMBER_REFERENCE_ALREADY_EXISTS", "本契約已建立專屬外部參照。")
        advisor = UUID(command.payload["advisor_id"])
        if not self.eligibility.advisor_is_authorized(principal.tenant_id, advisor):
            raise PlatformError(422, "MEMBER_ADVISOR_NOT_AUTHORIZED")
        if self.reference_provider is None:
            raise PlatformError(503, "MEMBER_REFERENCE_PROVIDER_UNAVAILABLE", retryable=True)
        request_id = uuid4()
        now = datetime.now(timezone.utc)
        record: dict[str, Any] = {
            "id": str(request_id),
            "contract_id": str(service.contract_id),
            "customer_id": str(service.customer_id),
            "advisor_id": str(advisor),
            "authorization_id": authorization["analysis_grant_id"],
            "profile_version": profile_version,
            "requested_by": str(principal.actor_id),
            "requested_at": wire_time(now),
            "status": "pending_unknown",
            "agent_ref": None,
            "provider_ref": None,
            "resolved_at": None,
        }
        try:
            receipt = self.reference_provider.create_reference(
                principal.tenant_id, service.contract_id, service.customer_id, request_id,
            )
        except OSError:
            # External system may already have created the agent; keep request_id and lock out rebuild.
            state["reference_requests"].append(record)
            return self._outcome(state, command, "portfolio", report_id=record["id"])
        if receipt.status == "mismatch" or (
            receipt.customer_id != service.customer_id or receipt.contract_id != service.contract_id
        ):
            raise PlatformError(409, "MEMBER_REFERENCE_OWNER_MISMATCH", "外部參照回執與本會員歸屬不符。")
        if receipt.status == "created":
            if not receipt.agent_ref or not 1 <= len(receipt.agent_ref) <= 160:
                raise PlatformError(503, "MEMBER_REFERENCE_PROVIDER_INVALID", retryable=True)
            self._ensure_agent_ref_unique(principal.tenant_id, service.contract_id, service.customer_id, receipt.agent_ref)
            record = {
                **record,
                "status": "confirmed",
                "agent_ref": receipt.agent_ref,
                "provider_ref": receipt.provider_ref,
                "resolved_at": wire_time(datetime.now(timezone.utc)),
            }
        elif receipt.status == "not_found":
            record = {**record, "status": "not_found", "resolved_at": wire_time(datetime.now(timezone.utc))}
        state["reference_requests"].append(record)
        return self._outcome(state, command, "portfolio", report_id=record["id"])

    def _reconcile_reference(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G21: query only the original external reference request; never create a second agent."""
        if not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        request_id = UUID(command.payload["request_id"])
        original = next(
            (row for row in reversed(state["reference_requests"]) if row["id"] == str(request_id)),
            None,
        )
        if original is None:
            raise PlatformError(404, "MEMBER_REFERENCE_REQUEST_NOT_FOUND")
        if original["status"] != "pending_unknown":
            raise PlatformError(409, "MEMBER_REFERENCE_REQUEST_SETTLED", "原建立請求已確認結果。")
        if self.reference_provider is None:
            raise PlatformError(503, "MEMBER_REFERENCE_PROVIDER_UNAVAILABLE", retryable=True)
        try:
            receipt = self.reference_provider.query_reference(
                principal.tenant_id, service.contract_id, service.customer_id, request_id,
            )
        except OSError as exc:
            raise PlatformError(503, "MEMBER_REFERENCE_PROVIDER_UNAVAILABLE", retryable=True) from exc
        if receipt.status == "mismatch" or (
            receipt.customer_id != service.customer_id or receipt.contract_id != service.contract_id
            or receipt.request_id != request_id
        ):
            raise PlatformError(409, "MEMBER_REFERENCE_OWNER_MISMATCH", "外部參照回執與原請求或會員不符。")
        now = wire_time(datetime.now(timezone.utc))
        updated = {**original}
        if receipt.status == "created":
            if not receipt.agent_ref or not 1 <= len(receipt.agent_ref) <= 160:
                raise PlatformError(503, "MEMBER_REFERENCE_PROVIDER_INVALID", retryable=True)
            self._ensure_agent_ref_unique(principal.tenant_id, service.contract_id, service.customer_id, receipt.agent_ref)
            updated.update(status="confirmed", agent_ref=receipt.agent_ref,
                           provider_ref=receipt.provider_ref, resolved_at=now)
        elif receipt.status == "not_found":
            updated.update(status="not_found", resolved_at=now)
        elif receipt.status == "pending":
            updated.update(last_checked_at=now)
        # Append-only revision so PostgreSQL & in-memory history preserve the exact transition.
        state["reference_requests"].append(updated)
        return self._outcome(state, command, "portfolio", report_id=updated["id"])

    def _request_data_update(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G6: record an auditable request asking the member to update or clarify portfolio data."""
        if not (self._staff(principal, SUPERVISOR) or self._staff(principal, ADVISOR)):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        if not self._service_effective(service):
            raise PlatformError(409, "MEMBER_SERVICE_INACTIVE")
        record = {
            "id": str(uuid4()),
            "contract_id": str(service.contract_id),
            "customer_id": str(service.customer_id),
            "reason": command.payload["reason"].strip(),
            "source_snapshot_id": command.payload.get("source_snapshot_id"),
            "requested_by": str(principal.actor_id),
            "requested_at": wire_time(datetime.now(timezone.utc)),
            "status": "requested",
        }
        state["data_requests"].append(record)
        return self._outcome(state, command, "portfolio", report_id=record["id"])

    def _report_discrepancy(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G18: record an execution/cost discrepancy without mutating original source or profit."""
        if not (self._staff(principal, SUPERVISOR) or self._staff(principal, ADVISOR)):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        binding = self._binding(principal.tenant_id, service, state)
        if binding is None:
            raise PlatformError(409, "MEMBER_AUTHORIZATION_REQUIRED")
        decision_id = command.payload["decision_id"]
        if not any(str(row.id) == decision_id for row in self._decisions(binding)):
            raise PlatformError(404, "MEMBER_DECISION_NOT_FOUND")
        record = {
            "id": str(uuid4()),
            "contract_id": str(service.contract_id),
            "decision_id": decision_id,
            "reason": command.payload["reason"].strip(),
            "evidence_ref": command.payload.get("evidence_ref"),
            "reported_by": str(principal.actor_id),
            "reported_at": wire_time(datetime.now(timezone.utc)),
            "status": "open",
        }
        state["discrepancies"].append(record)
        return self._outcome(state, command, "adoption", report_id=record["id"])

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
        if self._is_contract_only_reader(principal):
            raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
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

    @staticmethod
    def _analysis_authorized_at(state: Mapping[str, Any], authorization: Mapping[str, Any]) -> datetime:
        """Earliest timestamp of the contiguous active chain sharing this analysis_grant_id
        with both ANALYSIS and REPORTING continuously held.

        Adding or removing optional COMMERCIAL scope on the same unbroken
        reporting grant preserves its advisory start instant; any withdrawal of
        ANALYSIS or REPORTING (or profile/policy change) breaks the chain and
        never legitimizes prior facts retroactively.
        """
        grant_id = authorization.get("analysis_grant_id")
        earliest = parse_time(authorization["recorded_at"])
        if not grant_id:
            return earliest
        for row in reversed(state.get("authorizations") or ()):
            scopes = row.get("scopes") or ()
            if row.get("analysis_grant_id") != grant_id or ANALYSIS not in scopes or REPORTING not in scopes:
                break
            recorded = parse_time(row["recorded_at"])
            if recorded < earliest:
                earliest = recorded
        return earliest

    def execution_outcome(self, principal: Principal, contract_id: UUID, decision_id: UUID,
                          *, purpose: ExecutionPurpose = "service") -> ExecutionOutcome:
        """Internal read only. Service and commercial purposes are strictly separated (G16)."""
        target, version, state = self._execution_context(principal, contract_id, decision_id)
        if purpose not in ("service", COMMERCIAL) or (
            purpose == COMMERCIAL and self._member(principal)
        ):
            raise PlatformError(403, "MEMBER_PURPOSE_FORBIDDEN")
        authorization = self._authorization(state)
        if (
            purpose == COMMERCIAL
            and self.policy.require_commercial_workspace_scope
            and (authorization is None or COMMERCIAL not in authorization["scopes"])
        ):
            outcome = ExecutionOutcome(COMMERCIAL, unavailable="access_denied")
        else:
            outcome = evaluate_execution(
                target, state["adoption_reports"], reader_id=principal.actor_id, purpose=purpose,
                provider=self.executions, authorized_at=self._analysis_authorized_at(state, authorization),
                benchmarks=self.benchmarks,
            )
        # Always recheck after read so mid-read version bumps, withdrawals or suspensions cannot pass.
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

    def _decision_view(self, target: ExecutionTarget, principal: Principal, reports: list[dict]) -> dict:
        row = target.decision
        outcome = evaluate_execution(target, reports, reader_id=principal.actor_id)
        view: dict[str, Any] = {
            "decision_id": str(row.id), "decided_at": wire_time(row.decision_at),
            "research_kind": row.research_kind,
            "report_version_id": str(row.report_version_id) if row.report_version_id else None,
            "publication_id": str(row.publication_id) if row.publication_id and row.recipient_customer_id == row.customer_id else None,
            "adoption_status": outcome.adoption_status,
            "execution_status": outcome.execution_status,
        }
        if (
            self.delivery_stages is not None
            and row.publication_id is not None
            and row.recipient_customer_id == row.customer_id
        ):
            stage = self.delivery_stages.stage_for(row.tenant_id, row.publication_id, row.customer_id)
            if stage is not None:
                view.update({
                    "delivery_id": stage.delivery_id,
                    "delivery_state": stage.state,
                    "accepted_at": stage.accepted_at,
                    "delivered_at": stage.delivered_at,
                    "read_at": stage.read_at,
                })
        return view

    def _report_adoption(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        if not self._member(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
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
