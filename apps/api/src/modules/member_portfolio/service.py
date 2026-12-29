"""Member Portfolio authority. Provider references can only be read through ports."""
from __future__ import annotations

from dataclasses import replace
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
    ExternalReferenceReceipt,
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
SETTLE_REFERENCE = "settle_member_external_reference"
RECONCILE_REFERENCE = "reconcile_member_external_reference"
REQUEST_DATA_UPDATE = "request_member_data_update"
SUPPLEMENT_DATA_UPDATE = "supplement_member_data_update"
RESOLVE_DATA_UPDATE = "resolve_member_data_update"
REPORT_DISCREPANCY = "report_member_execution_discrepancy"
RESOLVE_DISCREPANCY = "resolve_member_execution_discrepancy"
RESOLVE_REVIEW = "resolve_member_remaining_review"
REQUEST_PRIVACY_DELETION = "request_member_privacy_deletion"
DEDICATED_CAPABILITY = "dedicated_member_portfolio"
SERVICE_ACTIVATION = "service_activation"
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
        "privacy_requests": [],
        "review_resolutions": [],
        "source_conflict": None,
    }


def _public_source(source: dict) -> dict:
    return {key: value for key, value in source.items() if key != "_interrupted"}


def stored_state(state: Mapping[str, Any]) -> dict:
    """Keep the original four-field aggregate until optional histories actually exist."""
    optional = {"reference_requests", "data_requests", "discrepancies", "privacy_requests", "review_resolutions", "source_conflict"}
    return {key: value for key, value in state.items() if key not in optional or value}


def _normalize_state(state: Mapping[str, Any] | None) -> dict[str, Any]:
    base = empty_state()
    if state is None:
        return base
    for key, value in state.items():
        base[key] = value
    return base


def _latest_by_id(rows: Any) -> list[dict]:
    latest: dict[str, dict] = {}
    for row in rows or ():
        latest[row["id"]] = row
    return list(latest.values())


def _require_non_blank(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlatformError(422, "MEMBER_REQUEST_INVALID", f"{field_name} 不可為空白。")
    return value.strip()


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
        active_advisor_actions: bool = False,
    ) -> None:
        self.runtime = runtime
        self.review_lookup = None
        self.eligibility = eligibility
        self.inputs = inputs
        self.executions = executions
        if reference_provider is None and isinstance(inputs, SyntheticMemberInputs):
            reference_provider = SyntheticExternalReferenceAdapter()
        self.reference_provider = reference_provider
        self.delivery_stages = delivery_stages
        self.benchmarks = benchmarks
        self.policy = policy or MemberPortfolioPolicy()
        # Enable with the M02 extended action enum and M13 assignment port.
        self.active_advisor_actions = active_advisor_actions
        self._agent_lock = vars(runtime.store).setdefault("_member_agent_lock", RLock())
        for name, roles, handler in (
            (SET_AUTHORIZATION, frozenset({MEMBER}), self._set_authorization),
            (BIND_SOURCE, frozenset({SUPERVISOR}), self._bind_source),
            (REPORT_ADOPTION, frozenset({MEMBER}), self._report_adoption),
            (REQUEST_REFERENCE, frozenset({SUPERVISOR}), self._request_reference),
            (SETTLE_REFERENCE, frozenset({SUPERVISOR}), self._settle_reference),
            (RECONCILE_REFERENCE, frozenset({SUPERVISOR}), self._reconcile_reference),
            (REQUEST_DATA_UPDATE, frozenset({SUPERVISOR, ADVISOR}), self._request_data_update),
            (SUPPLEMENT_DATA_UPDATE, frozenset({MEMBER}), self._supplement_data_update),
            (RESOLVE_DATA_UPDATE, frozenset({SUPERVISOR, ADVISOR}), self._resolve_data_update),
            (REPORT_DISCREPANCY, frozenset({SUPERVISOR, ADVISOR}), self._report_discrepancy),
            (RESOLVE_DISCREPANCY, frozenset({SUPERVISOR}), self._resolve_discrepancy),
            (RESOLVE_REVIEW, frozenset({CONTRACT_OPERATOR, CONTRACT_SUPERVISOR}), self._resolve_review),
            (REQUEST_PRIVACY_DELETION, frozenset({MEMBER}), self._request_privacy_deletion),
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
        return _latest_by_id(state.get("reference_requests", ()))

    @classmethod
    def _pending_reference(cls, state: Mapping[str, Any]) -> dict | None:
        for row in reversed(cls._latest_reference_requests(state)):
            if row["status"] in {"pending_unknown", "mismatch"}:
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

    def _is_assigned(self, principal: Principal, state: Mapping[str, Any]) -> bool:
        actor = str(principal.actor_id)
        portfolio = state.get("portfolio")
        if portfolio is not None and portfolio.get("advisor_id") == actor:
            return True
        pending = self._pending_reference(state)
        if pending is not None and pending.get("advisor_id") == actor:
            return True
        confirmed = self._confirmed_reference(state)
        if confirmed is not None and confirmed.get("advisor_id") == actor and portfolio is None:
            return True
        return False

    def _can_read_portfolio_content(
        self, principal: Principal, service: MemberService, state: Mapping[str, Any], status: str,
    ) -> bool:
        if self._member(principal):
            return self.eligibility.customer_for(principal.tenant_id, principal.actor_id) == service.customer_id
        if self._staff(principal, SUPERVISOR):
            return True
        if self._staff(principal, ADVISOR):
            return (
                self._is_assigned(principal, state)
                and self.eligibility.advisor_is_authorized(principal.tenant_id, principal.actor_id)
                and status in SOURCE_COVERED
            )
        return False

    def _require_service_activation_capability(self, principal: Principal) -> None:
        gate = getattr(self.runtime, "service_capabilities", None)
        if gate is not None and not gate.permits(principal.tenant_id, DEDICATED_CAPABILITY, SERVICE_ACTIVATION):
            raise PlatformError(403, "COMPANY_CAPABILITY_NOT_APPROVED")

    @staticmethod
    def _service_key(service: MemberService) -> tuple[UUID, UUID, UUID | None, int | None, bool]:
        return (
            service.contract_id,
            service.customer_id,
            service.entitlement_id,
            service.entitlement_version,
            MemberPortfolioService._service_effective(service),
        )

    @staticmethod
    def _service_effective(service: MemberService) -> bool:
        return (
            service.entitlement_id is not None
            and service.entitlement_version is not None
            and service.valid_until is not None
            and service.valid_until > datetime.now(timezone.utc)
        )

    def _freshness_exceeded(self, source_as_of: datetime, now: datetime) -> bool:
        window = self.policy.freshness_window_seconds
        if window is None:
            return False
        return (now - source_as_of).total_seconds() > window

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

        if member:
            if self.eligibility.customer_for(tenant, principal.actor_id) != service.customer_id:
                return None
        elif not supervisor and not contract_reader:
            _, previous = self._read(tenant, service.contract_id)
            if not self._is_assigned(principal, previous):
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
            visible = self._is_assigned(principal, state) and status in SOURCE_COVERED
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
        if self._pending_reference(state) is not None:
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
        now = datetime.now(timezone.utc)
        if parse_time(portfolio["source_valid_until"]) <= now or self._freshness_exceeded(
            parse_time(portfolio["source_as_of"]), now,
        ):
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
        """Enforce G2 across active portfolios, historical bindings, and confirmed requests."""
        for service in self.eligibility.contracts(tenant_id):
            if service.customer_id == customer_id:
                continue
            _, other_state = self._read(tenant_id, service.contract_id)
            other_portfolio = other_state.get("portfolio")
            if other_portfolio is not None and other_portfolio.get("agent_ref") == agent_ref:
                raise PlatformError(409, "MEMBER_AGENT_REF_CONFLICT", "此專屬外部參照已歸屬其他會員，不可共用。")
            for historic in other_state.get("source_history", ()):
                if historic.get("agent_ref") == agent_ref:
                    raise PlatformError(409, "MEMBER_AGENT_REF_CONFLICT", "此專屬外部參照已歸屬其他會員，不可共用。")
            for req in other_state.get("reference_requests", ()):
                if req.get("status") == "confirmed" and req.get("agent_ref") == agent_ref:
                    raise PlatformError(409, "MEMBER_AGENT_REF_CONFLICT", "此專屬外部參照已歸屬其他會員，不可共用。")

    def lookup_binding(self, tenant_id: UUID, member_portfolio_ref: UUID) -> MemberPortfolioBinding | None:
        service = next((
            row for row in self.eligibility.contracts(tenant_id)
            if portfolio_ref(tenant_id, row.contract_id) == member_portfolio_ref
        ), None)
        if service is None:
            return None
        profile = self.eligibility.profile_version(tenant_id, service.customer_id)
        current = self.eligibility.contract(tenant_id, service.contract_id)
        if current is None or current.customer_id != service.customer_id:
            return None
        version, state = self._read(tenant_id, current.contract_id)
        if self._status(current, state, profile) != "active":
            return None
        authorization = self._authorization(state)
        if self.eligibility.customer_for(tenant_id, UUID(authorization["member_id"])) != current.customer_id:
            return None
        profile_after = self.eligibility.profile_version(tenant_id, current.customer_id)
        service_after = self.eligibility.contract(tenant_id, current.contract_id)
        version_after, state_after = self._read(tenant_id, current.contract_id)
        if (
            service_after is None
            or service_after != current
            or profile_after != profile
            or version_after != version
            or self._status(service_after, state_after, profile_after) != "active"
        ):
            return None
        return self._active_binding(tenant_id, service_after, state_after)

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

    @staticmethod
    def _reference_views(state):
        return [{k: v for k, v in row.items() if k != "immediate"} for row in state["reference_requests"]]

    def list_reference_requests(self, principal: Principal, contract_id: UUID) -> dict:
        service, _, state, status = self._record(principal, contract_id)
        if not self._can_read_portfolio_content(principal, service, state, status):
            return {"contract_id": str(contract_id), "items": [
                {
                    "id": row["id"], "status": row["status"], "requested_at": row["requested_at"],
                    "resolved_at": row.get("resolved_at"),
                }
                for row in state.get("reference_requests", ())
            ]}
        return {"contract_id": str(contract_id), "items": self._reference_views(state)}

    def list_data_requests(self, principal: Principal, contract_id: UUID) -> dict:
        service, _, state, status = self._record(principal, contract_id)
        if not self._can_read_portfolio_content(principal, service, state, status):
            raise PlatformError(403, "MEMBER_WORKSPACE_FORBIDDEN")
        return {"contract_id": str(contract_id), "items": list(state.get("data_requests", ()))}

    @staticmethod
    def _discrepancy_views(state):
        return [{k: v for k, v in row.items() if not k.startswith("_")} for row in state["discrepancies"]]

    def list_discrepancies(self, principal: Principal, contract_id: UUID) -> dict:
        service, _, state, status = self._record(principal, contract_id)
        if not self._can_read_portfolio_content(principal, service, state, status):
            raise PlatformError(403, "MEMBER_WORKSPACE_FORBIDDEN")
        auth = self._authorization(state)
        if status != "active" or not auth or REPORTING not in auth["scopes"]:
            raise PlatformError(403, "MEMBER_REPORTING_NOT_AUTHORIZED")
        return {"contract_id": str(contract_id), "items": self._discrepancy_views(state)}

    @staticmethod
    def _summary(tenant_id: UUID, service: MemberService, version: int, state: Mapping[str, Any], status: str) -> dict:
        portfolio = state["portfolio"]
        return {
            "contract_id": str(service.contract_id), "customer_id": str(service.customer_id),
            "member_portfolio_ref": str(portfolio_ref(tenant_id, service.contract_id)) if portfolio else None,
            "version": version, "status": status,
        }

    def _fresh_source_notice(self, tenant_id: UUID, customer_id: UUID) -> dict | None:
        """Minimal freshness metadata for unconsented staff (G22); omits snapshot/source refs."""
        latest_fn = getattr(self.inputs, "latest_source", None)
        if not callable(latest_fn):
            return None
        latest = latest_fn(tenant_id, customer_id)
        if latest is None:
            return None
        return {
            "source_kind": latest.source_kind,
            "observed_at": wire_time(latest.observed_at),
            "valid_until": wire_time(latest.valid_until),
            "usable": False,
            "reason": "authorization_required",
        }

    def detail(self, principal: Principal, contract_id: UUID) -> dict:
        for attempt in range(2):
            service, version, state, status = self._record(principal, contract_id)
            summary = self._summary(principal.tenant_id, service, version, state, status)
            authorization = self._authorization(state)
            member = self._member(principal)
            supervisor = self._staff(principal, SUPERVISOR)
            advisor = self._staff(principal, ADVISOR)
            can_read_content = self._can_read_portfolio_content(principal, service, state, status)
            binding = self._active_binding(principal.tenant_id, service, state) if status == "active" else None
            reporting_allowed = member or (authorization is not None and REPORTING in authorization["scopes"])
            source_shown = can_read_content and (member or status in SOURCE_COVERED)
            external_read_performed = False

            history = []
            live_decisions: tuple[MemberDecisionReference, ...] = ()
            decisions: list[dict[str, Any]] = []
            if can_read_content and binding is not None:
                external_read_performed = True
                raw_decisions = self._decisions(binding, state)
                projected = getattr(self.inputs, "projected_history", None)
                if projected and self.active_advisor_actions:
                    for row in projected(binding.tenant_id, binding.member_portfolio_ref):
                        if (row not in raw_decisions and row.customer_id == binding.customer_id
                                and self._published_for(row, binding.customer_id)
                                and self._decision_binding(binding, row, state) is not None):
                            history.append({
                                "decision_id": str(row.id), "publication_id": str(row.publication_id),
                                "report_version_id": str(row.report_version_id),
                                "restriction": "原發布已撤回、更正或失效，僅供查閱歷史，不得採納或追蹤。",
                            })
                live_decisions = tuple(
                    row for row in raw_decisions if not member or self._published_for(row, service.customer_id)
                )
                reports_for_view = state["adoption_reports"] if reporting_allowed else []
                if self.delivery_stages is not None and live_decisions:
                    external_read_performed = True
                decisions = [
                    self._decision_view(ExecutionTarget(binding, row), principal, reports_for_view)
                    for row in live_decisions
                ]

            allowed_actions: list[str] = []
            if member and (service.entitlement_id is not None or authorization is not None):
                allowed_actions.append(SET_AUTHORIZATION)
            pending_ref = self._pending_reference(state)
            confirmed_ref = self._confirmed_reference(state)
            if supervisor and pending_ref is None and status in {"source_required", "reference_confirmed", *SOURCE_COVERED}:
                allowed_actions.append(BIND_SOURCE)
            if supervisor and status == "source_required" and not state["portfolio"] and pending_ref is None and confirmed_ref is None:
                allowed_actions.append(REQUEST_REFERENCE)
            if supervisor and pending_ref is not None and status == "mapping_pending":
                allowed_actions.append(RECONCILE_REFERENCE)
            if (
                (supervisor or (advisor and can_read_content))
                and self._service_effective(service)
                and (status in {"source_stale", "source_conflict", "authorization_required"}
                     or (status == "active" and (supervisor or self.active_advisor_actions)))
            ):
                allowed_actions.append(REQUEST_DATA_UPDATE)
            if member and binding and live_decisions and principal.actor_id == binding.member_id and authorization and REPORTING in authorization["scopes"]:
                allowed_actions.append(REPORT_ADOPTION)
            if (
                (supervisor or (advisor and can_read_content))
                and binding is not None
                and reporting_allowed
                and any(self._published_for(row, service.customer_id) for row in live_decisions)
            ):
                allowed_actions.append(REPORT_DISCREPANCY)

            can_read_reports = bool(can_read_content and binding and authorization
                                    and REPORTING in authorization["scopes"])
            if can_read_content and any(row["status"] != "resolved" for row in _latest_by_id(state["data_requests"])):
                if member:
                    allowed_actions.append(SUPPLEMENT_DATA_UPDATE)
                elif supervisor or advisor:
                    allowed_actions.append(RESOLVE_DATA_UPDATE)
            cases = self._discrepancy_views(state) if can_read_reports else []
            if supervisor and cases:
                for item, original in zip(cases, state["discrepancies"]):
                    if item["status"] != "open":
                        continue
                    mode, _ = self._closure_path(binding, state, original, live_decisions)
                    item["closure_mode"] = mode
                    if mode != "verified":
                        item.pop("evidence_ref", None)
                        item.pop("evidence_version", None)
                        item["restriction"] = "原授權或發布已失效，禁止調閱原成交證據。請交會員主管與資料治理人員處理。"
                if any(row.get("closure_mode") in {"verified", "administrative"} for row in _latest_by_id(cases)):
                    allowed_actions.append(RESOLVE_DISCREPANCY)
            if (self.active_advisor_actions and advisor and binding and can_read_content
                    and state["portfolio"]["advisor_id"] == str(principal.actor_id)
                    and self.eligibility.advisor_is_authorized(principal.tenant_id, principal.actor_id)):
                # M13 calls _decisions(binding) without source history. Keep
                # previously delivered reports readable but gate each card.
                for row, view in zip(live_decisions, decisions, strict=True):
                    if self._published_for(row, service.customer_id):
                        view["follow_up_allowed"] = self._decision_binding(binding, row, None) is not None
                if any(view.get("follow_up_allowed") for view in decisions):
                    allowed_actions.append("open_member_follow_up")
            if self._staff(principal, "delivery_operator") and any(
                row.get("delivery_version") and row.get("delivery_state") in {"unknown", "failed"} for row in decisions
            ):
                allowed_actions.append("reconcile_delivery")

            fresh_notice: dict | None = None
            if can_read_content and status == "authorization_required" and (member or supervisor or advisor):
                external_read_performed = True
                fresh_notice = self._fresh_source_notice(principal.tenant_id, service.customer_id)

            if external_read_performed:
                fresh = self._visible_record(principal, service)
                if fresh is None:
                    raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
                fresh_service, fresh_version, fresh_state, fresh_status = fresh
                fresh_can_read = self._can_read_portfolio_content(principal, fresh_service, fresh_state, fresh_status)
                if (
                    self._service_key(fresh_service) != self._service_key(service)
                    or fresh_version != version
                    or fresh_status != status
                    or fresh_can_read != can_read_content
                ):
                    if attempt == 0:
                        continue
                    raise PlatformError(409, "MEMBER_WORKSPACE_CHANGED", "工作區於讀取期間已變更，請重試。")

            response: dict[str, Any] = {
                **summary,
                "policy_status": self.policy.policy_status,
                "policy_version": POLICY_VERSION,
                "policy_sha256": POLICY_SHA256,
                "policy_text": POLICY_TEXT,
                "authorization": authorization if can_read_content else None,
                "authorization_history": state["authorizations"] if member else [],
                "portfolio": _public_source(state["portfolio"]) if source_shown and state["portfolio"] else None,
                "source_history": [_public_source(row) for row in state["source_history"]] if source_shown else [],
                "entitlement_id": str(service.entitlement_id) if service.entitlement_id else None,
                "entitlement_valid_until": wire_time(service.valid_until) if service.valid_until else None,
                "decisions": decisions,
                "adoption_reports": state["adoption_reports"] if (
                    can_read_content and (member or (binding is not None and reporting_allowed))
                ) else [],
                "allowed_actions": allowed_actions,
            }
            if self.review_lookup and self._contract_reader(principal):
                resolved = {r["review_id"] for r in state["review_resolutions"]}
                pending = [
                    {"review_id": r.review_id, "recorded_at": r.recorded_at, "reason": r.reason,
                     "remaining_scopes": list(r.remaining_scopes)}
                    for r in self.review_lookup(principal.tenant_id)
                    if r.tenant_id == principal.tenant_id and r.contract_id == contract_id
                    and r.review_id and r.review_id not in resolved
                ]
                if pending:
                    response["remaining_reviews"] = pending
                    allowed_actions.append(RESOLVE_REVIEW)
            if history:
                response["decision_history"] = history
            if can_read_content:
                if pending_ref is not None or state.get("reference_requests"):
                    response["reference_requests"] = self._reference_views(state)
                conflict = self._active_conflict(state)
                if conflict is not None:
                    response["source_conflict"] = {k: v for k, v in conflict.items() if k != "history"}
                if fresh_notice is not None:
                    response["fresh_source_notice"] = fresh_notice
                if state.get("data_requests"):
                    response["data_requests"] = list(state.get("data_requests", ()))
                if can_read_reports and state["discrepancies"]:
                    response["discrepancies"] = cases
            return response
        raise PlatformError(409, "MEMBER_WORKSPACE_CHANGED", "工作區於讀取期間已變更，請重試。")

    def execute(self, principal: Principal, command: Command):
        if command.name in {SET_AUTHORIZATION, REPORT_ADOPTION, SUPPLEMENT_DATA_UPDATE, REQUEST_PRIVACY_DELETION} and not self._member(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.name in {BIND_SOURCE, REQUEST_REFERENCE, SETTLE_REFERENCE, RECONCILE_REFERENCE, RESOLVE_DISCREPANCY} and not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.name in {REQUEST_DATA_UPDATE, RESOLVE_DATA_UPDATE, REPORT_DISCREPANCY} and not (
            self._staff(principal, SUPERVISOR) or self._staff(principal, ADVISOR)
        ):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.name == RESOLVE_REVIEW:
            if not principal.enabled or not self._contract_reader(principal):
                raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
            return self.runtime.commands.execute(command, principal)
        if command.name == REQUEST_PRIVACY_DELETION or (command.name == SET_AUTHORIZATION and not command.payload["scopes"]):
            if command.aggregate_id not in self._owned_contract_ids(principal):
                raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        else:
            service, _, state, status = self._record(principal, command.aggregate_id)
            if (command.name == REQUEST_DATA_UPDATE and status == "active"
                    and not self._staff(principal, SUPERVISOR) and not self.active_advisor_actions):
                raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
            if command.name in {REQUEST_DATA_UPDATE, RESOLVE_DATA_UPDATE, REPORT_DISCREPANCY}:
                if not self._can_read_portfolio_content(principal, service, state, status):
                    raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.name in {REQUEST_REFERENCE, BIND_SOURCE}:
            self._require_service_activation_capability(principal)
        if command.name == REQUEST_REFERENCE:
            with self._agent_lock:
                result = self.runtime.commands.execute(command, principal)
                if not result.replayed:
                    self._dispatch_reference_creation(principal, command, result)
                # Only the immediate settlement belongs to this receipt. Later
                # reconciliations and unrelated writes must not advance its CAS.
                _, saved = self._read(principal.tenant_id, command.aggregate_id)
                if any(row["id"] == result.response["adoption_report_id"] and row.get("immediate")
                       for row in saved["reference_requests"]):
                    return replace(result, version=result.version + 1,
                                   response={**result.response, "version": result.version + 2})
                return result
        if command.name in {BIND_SOURCE, RECONCILE_REFERENCE, SETTLE_REFERENCE}:
            with self._agent_lock:
                return self.runtime.commands.execute(command, principal)
        return self.runtime.commands.execute(command, principal)

    def _check_reference_owner(self, principal, service, state, pending, *, query=False):
        tenant = principal.tenant_id
        auth = self._authorization(state)
        original = next((row for row in state["authorizations"]
                         if row["analysis_grant_id"] == pending["authorization_id"]), None)
        if (pending["customer_id"] != str(service.customer_id)
                or pending["contract_id"] != str(service.contract_id)
                or not auth or not original or original["member_id"] != auth["member_id"]
                or (not query and auth["analysis_grant_id"] != pending["authorization_id"])
                or self.eligibility.customer_for(tenant, UUID(auth["member_id"])) != service.customer_id
                or not self.eligibility.advisor_is_authorized(tenant, UUID(pending["advisor_id"]))
                or self._status(service, state, self.eligibility.profile_version(tenant, service.customer_id))
                != "mapping_pending"):
            raise PlatformError(409, "MEMBER_REFERENCE_OWNER_MISMATCH")

    def _dispatch_reference_creation(self, principal: Principal, command: Command, phase1_result: Any) -> None:
        """Phase 2 (outside DB transaction): send the already-persisted unique request_id.

        Any network/receipt failure leaves the durably persisted ``pending_unknown`` row
        intact so reconciliation queries ONLY the original request_id and never rebuilds.
        """
        if self.reference_provider is None:
            return
        request_id = UUID(phase1_result.response["adoption_report_id"])
        service = self._require_contract(principal, command.aggregate_id)
        self._require_service_activation_capability(principal)
        version, state = self._read(principal.tenant_id, command.aggregate_id)
        pending = self._pending_reference(state)
        if version != phase1_result.version + 1 or not pending or pending["id"] != str(request_id):
            raise PlatformError(409, "MEMBER_REFERENCE_REQUEST_CHANGED")
        self._check_reference_owner(principal, service, state, pending)
        # Eligibility reads can wait behind a withdrawal or a reassignment.
        if (self._require_contract(principal, command.aggregate_id) != service
                or self._read(principal.tenant_id, command.aggregate_id)[0] != version):
            raise PlatformError(409, "MEMBER_REFERENCE_REQUEST_CHANGED")
        try:
            receipt = self.reference_provider.create_reference(
                principal.tenant_id, service.contract_id, service.customer_id, request_id,
            )
        except OSError:
            return
        if not self._receipt_matches(receipt, principal.tenant_id, request_id, service.contract_id, service.customer_id):
            self._run_settle(principal, service.contract_id, phase1_result.version, request_id, "mismatch", None, None)
            raise PlatformError(409, "MEMBER_REFERENCE_OWNER_MISMATCH", "外部參照回執與本會員或原請求歸屬不符。")
        if receipt.status == "mismatch":
            self._run_settle(principal, service.contract_id, phase1_result.version, request_id, "mismatch", None, None)
            raise PlatformError(409, "MEMBER_REFERENCE_OWNER_MISMATCH", "外部參照回執與本會員歸屬不符。")
        if receipt.status == "created":
            if not receipt.agent_ref or not 1 <= len(receipt.agent_ref) <= 160:
                raise PlatformError(503, "MEMBER_REFERENCE_PROVIDER_INVALID", retryable=True)
            try:
                self._ensure_agent_ref_unique(
                    principal.tenant_id, service.contract_id, service.customer_id, receipt.agent_ref,
                )
            except PlatformError:
                self._run_settle(principal, service.contract_id, phase1_result.version, request_id, "mismatch", None, None)
                raise
            self._run_settle(
                principal, service.contract_id, phase1_result.version, request_id,
                "confirmed", receipt.agent_ref, receipt.provider_ref,
            )
        elif receipt.status == "not_found":
            self._run_settle(principal, service.contract_id, phase1_result.version, request_id, "not_found", None, None)

    def _run_settle(
        self,
        principal: Principal,
        contract_id: UUID,
        expected_version: int,
        request_id: UUID,
        status: str,
        agent_ref: str | None,
        provider_ref: str | None,
    ) -> None:
        settle_cmd = Command(
            SETTLE_REFERENCE,
            AGGREGATE,
            contract_id,
            expected_version,
            f"settle-ref:{request_id}",
            {
                "request_id": str(request_id),
                "status": status,
                "agent_ref": agent_ref,
                "provider_ref": provider_ref,
            },
            uuid4(),
        )
        self.runtime.commands.execute(settle_cmd, principal)

    @staticmethod
    def _receipt_matches(
        receipt: ExternalReferenceReceipt,
        tenant_id: UUID,
        request_id: UUID,
        contract_id: UUID,
        customer_id: UUID,
    ) -> bool:
        return (
            receipt.tenant_id == tenant_id
            and receipt.request_id == request_id
            and receipt.contract_id == contract_id
            and receipt.customer_id == customer_id
        )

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
            if not self._service_effective(service) or profile_version is None:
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

    def _current_grant_window(
        self, state: Mapping[str, Any], authorization: Mapping[str, Any],
    ) -> tuple[datetime, datetime | None]:
        """Return (current analysis_grant start instant, latest withdrawal timestamp before it)."""
        grant_id = authorization.get("analysis_grant_id")
        earliest = parse_time(authorization["recorded_at"])
        for row in reversed(state.get("authorizations") or ()):
            if row.get("analysis_grant_id") != grant_id or ANALYSIS not in (row.get("scopes") or ()):
                break
            recorded = parse_time(row["recorded_at"])
            if recorded < earliest:
                earliest = recorded
        last_withdrawal: datetime | None = None
        saw_active = False
        for row in state.get("authorizations") or ():
            if row.get("analysis_grant_id") == grant_id:
                break
            if row.get("scopes"):
                saw_active = True
            elif saw_active:
                last_withdrawal = parse_time(row["recorded_at"])
        return earliest, last_withdrawal

    def _bind_source(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        if not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        self._require_service_activation_capability(principal)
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
            raise PlatformError(409, "MEMBER_REFERENCE_REQUEST_PENDING", "原建立請求結果待查，尚未確認前不可綁定來源。")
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
            source.profile_version != profile_version
            or not source.observed_at <= source.received_at <= now < source.valid_until
            or self._freshness_exceeded(source.observed_at, now)
            or not 1 <= len(source.agent_ref) <= 160 or not 1 <= len(source.source_ref) <= 256
            or not 1 <= len(source.investment_condition_ref) <= 256
            or not re.fullmatch(r"[a-f0-9]{64}", source.evidence_sha256)
        ):
            raise PlatformError(409, "MEMBER_SOURCE_STALE_OR_UNVERIFIED")
        confirmed = self._confirmed_reference(state)
        if confirmed is not None and source.agent_ref != confirmed.get("agent_ref"):
            raise PlatformError(409, "MEMBER_REFERENCE_OWNER_MISMATCH", "來源外部參照與已確認之專屬外部參照不符。")
        # Post-withdrawal consent window: snapshots captured during withdrawal or before re-authorization cannot be bound.
        grant_start, last_withdrawal = self._current_grant_window(state, authorization)
        previous = state["portfolio"]
        if last_withdrawal is not None and (
            source.received_at < grant_start
            or (last_withdrawal <= source.observed_at < grant_start)
            or (previous is not None and source.observed_at <= parse_time(previous["source_as_of"]))
        ):
            raise PlatformError(
                409, "MEMBER_SOURCE_PRECEDES_REAUTHORIZATION",
                "撤回期間或重授權前取得之資料快照不可於重新授權後回溯使用。",
            )
        # G2: reject cross-member reuse of an exclusive agent_ref (including historical claims).
        self._ensure_agent_ref_unique(principal.tenant_id, service.contract_id, service.customer_id, source.agent_ref)
        if previous and parse_time(previous["source_as_of"]) > source.observed_at:
            raise PlatformError(409, "MEMBER_SOURCE_OUT_OF_ORDER")
        conflict = self._active_conflict(state)
        resolution_reason_raw = command.payload.get("conflict_resolution_reason")
        resolution_reason = resolution_reason_raw.strip() if isinstance(resolution_reason_raw, str) else ""
        if conflict is not None and parse_time(conflict["source_as_of"]) < source.observed_at:
            if not resolution_reason:
                raise PlatformError(
                    409, "MEMBER_SOURCE_CONFLICT_APPROVAL_REQUIRED",
                    "來源矛盾尚未經核定解除，需提供核定理由並綁定較新可信快照。",
                )
            if not (principal.roles & self.policy.conflict_resolution_roles):
                raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        entry: dict[str, Any] = {
            "member_portfolio_ref": str(portfolio_ref(principal.tenant_id, service.contract_id)),
            "advisor_id": str(advisor), "authorization_id": authorization["analysis_grant_id"],
            "profile_version": profile_version, "agent_ref": source.agent_ref,
            "source_snapshot_id": str(source.id), "source_ref": source.source_ref, "source_kind": source.source_kind,
            "source_as_of": wire_time(source.observed_at), "source_received_at": wire_time(source.received_at),
            "source_valid_until": wire_time(source.valid_until), "source_sha256": source.evidence_sha256,
            "investment_condition_ref": source.investment_condition_ref, "bound_at": wire_time(now),
        }
        if source.holdings_digest is not None:
            entry["holdings_digest"] = source.holdings_digest
        # Freeze continuity at bind time in the existing snapshot JSON. Later
        # policy changes must not undo a hold or invalidate a normal refresh.
        if previous:
            entry["_interrupted"] = (
                conflict is not None or now >= parse_time(previous["source_valid_until"])
                or self._freshness_exceeded(parse_time(previous["source_as_of"]), now)
            )
        state["portfolio"] = entry
        state["source_history"].append(entry)
        # G8: same-timestamp contradicting snapshots stay on record and immediately hold new advice.
        if previous and parse_time(previous["source_as_of"]) == source.observed_at:
            same_evidence = previous["source_sha256"] == source.evidence_sha256
            prev_digest = previous.get("holdings_digest")
            digest_differs = (
                (source.holdings_digest is not None or prev_digest is not None)
                and prev_digest != source.holdings_digest
            )
            if not same_evidence or digest_differs:
                prior = state.get("source_conflict") or {}
                history = list(prior.get("history", ()))
                if prior:
                    history.append({k: v for k, v in prior.items() if k != "history"})
                state["source_conflict"] = {
                    "history": history,
                    "detected_at": wire_time(now),
                    "source_as_of": wire_time(source.observed_at),
                    "source_snapshot_ids": [previous["source_snapshot_id"], str(source.id)],
                    "resolved_at": None,
                }
        elif conflict is not None and parse_time(conflict["source_as_of"]) < source.observed_at:
            state["source_conflict"] = {
                **conflict,
                "resolved_at": wire_time(now),
                "resolved_by": str(principal.actor_id),
                "resolved_by_snapshot_id": str(source.id),
                "resolution_reason": resolution_reason,
            }
        return self._outcome(state, command, "portfolio")

    def _request_reference(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G21 Phase 1: persist a single traceable pending_unknown request before calling provider."""
        if not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        self._require_service_activation_capability(principal)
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
        if state["portfolio"] or self._confirmed_reference(state) is not None:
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
        state["reference_requests"].append(record)
        self._check_reference_owner(principal, service, state, record)
        return self._outcome(state, command, "portfolio", report_id=record["id"])

    def _settle_reference(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G21 Phase 2: record the verified provider receipt for an already-persisted request_id."""
        if not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        request_id = command.payload["request_id"]
        original = next(
            (row for row in reversed(state["reference_requests"]) if row["id"] == request_id),
            None,
        )
        if original is None:
            raise PlatformError(404, "MEMBER_REFERENCE_REQUEST_NOT_FOUND")
        if original["status"] != "pending_unknown":
            raise PlatformError(409, "MEMBER_REFERENCE_REQUEST_SETTLED", "原建立請求已確認結果。")
        if original["contract_id"] != str(service.contract_id) or original["customer_id"] != str(service.customer_id):
            raise PlatformError(409, "MEMBER_REFERENCE_OWNER_MISMATCH", "外部參照請求與本會員歸屬不符。")
        next_status = command.payload["status"]
        if next_status not in {"confirmed", "not_found", "mismatch"}:
            raise PlatformError(422, "MEMBER_REQUEST_INVALID", "不支援的參照結算狀態。")
        updated = {
            **original,
            "status": next_status,
            "immediate": True,
            "agent_ref": command.payload.get("agent_ref") if next_status == "confirmed" else None,
            "provider_ref": command.payload.get("provider_ref") if next_status == "confirmed" else None,
            "resolved_at": None if next_status == "mismatch" else wire_time(datetime.now(timezone.utc)),
        }
        state["reference_requests"].append(updated)
        return self._outcome(state, command, "portfolio", report_id=updated["id"])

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
        if original["contract_id"] != str(service.contract_id) or original["customer_id"] != str(service.customer_id):
            raise PlatformError(409, "MEMBER_REFERENCE_OWNER_MISMATCH", "外部參照請求與本會員歸屬不符。")
        if original["status"] not in {"pending_unknown", "mismatch"}:
            raise PlatformError(409, "MEMBER_REFERENCE_REQUEST_SETTLED", "原建立請求已確認結果。")
        self._require_service_activation_capability(principal)
        self._check_reference_owner(principal, service, state, original, query=True)
        if self.reference_provider is None:
            raise PlatformError(503, "MEMBER_REFERENCE_PROVIDER_UNAVAILABLE", retryable=True)
        try:
            receipt = self.reference_provider.query_reference(
                principal.tenant_id, service.contract_id, service.customer_id, request_id,
            )
        except OSError as exc:
            raise PlatformError(503, "MEMBER_REFERENCE_PROVIDER_UNAVAILABLE", retryable=True) from exc
        if receipt.status == "mismatch" or not self._receipt_matches(
            receipt, principal.tenant_id, request_id, service.contract_id, service.customer_id,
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
            raise PlatformError(409, "MEMBER_REFERENCE_REQUEST_PENDING", retryable=True)
        else:
            raise PlatformError(503, "MEMBER_REFERENCE_PROVIDER_INVALID", retryable=True)
        state["reference_requests"].append(updated)
        return self._outcome(state, command, "portfolio", report_id=updated["id"])

    def _validate_snapshot_for_customer(
        self, tenant_id: UUID, customer_id: UUID, state: Mapping[str, Any], snapshot_id: str | None,
    ) -> str | None:
        if snapshot_id is None:
            return None
        try:
            snap_uuid = UUID(snapshot_id)
        except ValueError as exc:
            raise PlatformError(422, "MEMBER_UUID_INVALID", "source_snapshot_id 需為 UUID。") from exc
        if any(row.get("source_snapshot_id") == str(snap_uuid) for row in state.get("source_history", ())):
            return str(snap_uuid)
        source = self.inputs.source(tenant_id, snap_uuid)
        if source is None or source.tenant_id != tenant_id or source.customer_id != customer_id:
            raise PlatformError(404, "MEMBER_SOURCE_NOT_FOUND", "找不到屬於本會員的來源快照。")
        return str(snap_uuid)

    def _request_data_update(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G6: record an auditable request asking the member to update or clarify portfolio data."""
        if not (self._staff(principal, SUPERVISOR) or self._staff(principal, ADVISOR)):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        if not self._service_effective(service):
            raise PlatformError(409, "MEMBER_SERVICE_INACTIVE")
        reason = _require_non_blank(command.payload.get("reason"), "reason")
        snapshot_id = self._validate_snapshot_for_customer(
            principal.tenant_id, service.customer_id, state, command.payload.get("source_snapshot_id"),
        )
        record = {
            "id": str(uuid4()),
            "contract_id": str(service.contract_id),
            "customer_id": str(service.customer_id),
            "reason": reason,
            "source_snapshot_id": snapshot_id,
            "requested_by": str(principal.actor_id),
            "requested_at": wire_time(datetime.now(timezone.utc)),
            "status": "requested",
        }
        state["data_requests"].append(record)
        return self._outcome(state, command, "portfolio", report_id=record["id"])

    def _supplement_data_update(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G6: member replies/supplements an open data-update request."""
        if not self._member(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        req_id = command.payload["request_id"]
        original = next((row for row in reversed(state["data_requests"]) if row["id"] == req_id), None)
        if original is None:
            raise PlatformError(404, "MEMBER_DATA_REQUEST_NOT_FOUND")
        if original["status"] == "resolved":
            raise PlatformError(409, "MEMBER_DATA_REQUEST_CLOSED", "原資料更新請求已結案。")
        note = _require_non_blank(command.payload.get("note"), "note")
        snapshot_id = self._validate_snapshot_for_customer(
            principal.tenant_id, service.customer_id, state, command.payload.get("source_snapshot_id"),
        )
        updated = {
            **original,
            "status": "supplemented",
            "supplement_note": note,
            "supplemented_snapshot_id": snapshot_id,
            "supplemented_by": str(principal.actor_id),
            "supplemented_at": wire_time(datetime.now(timezone.utc)),
        }
        state["data_requests"].append(updated)
        return self._outcome(state, command, "portfolio", report_id=updated["id"])

    def _resolve_data_update(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G6: staff resolves a data-update request once reviewed/re-bound."""
        if not (self._staff(principal, SUPERVISOR) or self._staff(principal, ADVISOR)):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        req_id = command.payload["request_id"]
        original = next((row for row in reversed(state["data_requests"]) if row["id"] == req_id), None)
        if original is None:
            raise PlatformError(404, "MEMBER_DATA_REQUEST_NOT_FOUND")
        if original["status"] == "resolved":
            raise PlatformError(409, "MEMBER_DATA_REQUEST_CLOSED", "原資料更新請求已結案。")
        note = _require_non_blank(command.payload.get("resolution_note"), "resolution_note")
        resolved_snap = command.payload.get("resolved_source_snapshot_id")
        if resolved_snap is not None and not any(
            row.get("source_snapshot_id") == resolved_snap for row in state.get("source_history", ())
        ):
            raise PlatformError(404, "MEMBER_SOURCE_NOT_FOUND", "結案引用快照需為本契約已綁定之來源。")
        updated = {
            **original,
            "status": "resolved",
            "resolution_note": note,
            "resolved_source_snapshot_id": resolved_snap,
            "resolved_by": str(principal.actor_id),
            "resolved_at": wire_time(datetime.now(timezone.utc)),
        }
        state["data_requests"].append(updated)
        return self._outcome(state, command, "portfolio", report_id=updated["id"])

    def _verified_statement(self, principal, state, target, digest, version, *, optional=False):
        outcome = evaluate_execution(
            target, state["adoption_reports"], reader_id=principal.actor_id, purpose="service",
            provider=self.executions, policy=self.policy,
            authorized_at=self._analysis_authorized_at(state, self._authorization(state), purpose="service"),
        )
        if optional and outcome.current is None and digest is None and version is None:
            return None
        if outcome.current is None or ((digest is not None or version is not None) and not any(
            row.evidence.evidence_sha256 == digest and row.evidence.version == version
            for row in outcome.revisions
        )):
            raise PlatformError(409, "MEMBER_STATEMENT_EVIDENCE_MISSING")
        return outcome.current.evidence

    def _report_discrepancy(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G18: record an execution/cost discrepancy without mutating original source or profit."""
        if not (self._staff(principal, SUPERVISOR) or self._staff(principal, ADVISOR)):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        authorization = self._authorization(state)
        binding = self._binding(principal.tenant_id, service, state)
        if binding is None:
            raise PlatformError(409, "MEMBER_AUTHORIZATION_REQUIRED")
        if authorization is None or REPORTING not in authorization["scopes"]:
            raise PlatformError(409, "MEMBER_REPORTING_NOT_AUTHORIZED")
        reason = _require_non_blank(command.payload.get("reason"), "reason")
        evidence_ref = command.payload.get("evidence_ref")
        if evidence_ref is not None:
            evidence_ref = _require_non_blank(evidence_ref, "evidence_ref")
        evidence_version = command.payload.get("evidence_version")
        if evidence_version is not None and (type(evidence_version) is not int or evidence_version < 1):
            raise PlatformError(422, "MEMBER_REQUEST_INVALID", "evidence_version 需為正整數。")
        decision_id = command.payload["decision_id"]
        matched = next(
            (row for row in self._decisions(binding, state)
             if str(row.id) == decision_id and self._published_for(row, service.customer_id)),
            None,
        )
        if matched is None:
            raise PlatformError(404, "MEMBER_DECISION_NOT_FOUND")
        binding = self._decision_binding(binding, matched, state)
        head = self._verified_statement(principal, state, ExecutionTarget(binding, matched),
                                        evidence_ref, evidence_version, optional=True)
        record = {
            "_source": str(binding.source_snapshot_id),
            "_baseline": head.version if head else None,
            "_digest": head.evidence_sha256 if head else None,
            "id": str(uuid4()),
            "contract_id": str(service.contract_id),
            "decision_id": decision_id,
            "reason": reason,
            "evidence_ref": evidence_ref,
            "evidence_version": evidence_version,
            "reported_by": str(principal.actor_id),
            "reported_at": wire_time(datetime.now(timezone.utc)),
            "status": "open",
        }
        state["discrepancies"].append(record)
        return self._outcome(state, command, "adoption", report_id=record["id"])

    def _resolve_discrepancy(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G18: supervisor closes a discrepancy with verified corrected version or no-change note."""
        if not self._staff(principal, SUPERVISOR):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        service = self._require_contract(principal, command.aggregate_id)
        state = _normalize_state(current)
        disc_id = command.payload["discrepancy_id"]
        original = next((row for row in reversed(state["discrepancies"]) if row["id"] == disc_id), None)
        if original is None:
            raise PlatformError(404, "MEMBER_DISCREPANCY_NOT_FOUND")
        if original["status"] != "open":
            raise PlatformError(409, "MEMBER_DISCREPANCY_CLOSED", "原差異案件已結案。")
        resolution = command.payload["resolution"]
        if resolution not in {"resolved_corrected", "resolved_no_change"}:
            raise PlatformError(422, "MEMBER_REQUEST_INVALID", "不支援的差異結案狀態。")
        note = _require_non_blank(command.payload.get("resolution_note"), "resolution_note")
        corrected_ver = command.payload.get("corrected_evidence_version")
        authorization = self._authorization(state)
        binding = self._binding(principal.tenant_id, service, state)
        if binding is None or not authorization or REPORTING not in authorization["scopes"]:
            raise PlatformError(409, "MEMBER_REPORTING_NOT_AUTHORIZED")
        mode, target = self._closure_path(binding, state, original, self._decisions(binding, state))
        if mode == "blocked":
            raise PlatformError(409, "MEMBER_REPORTING_NOT_AUTHORIZED")
        if mode == "administrative":
            if resolution != "resolved_no_change" or corrected_ver is not None:
                raise PlatformError(409, "MEMBER_REPORTING_NOT_AUTHORIZED")
            resolution = "closed_administratively"
        else:
            baseline = original.get("_baseline", original.get("evidence_version"))
            head = self._verified_statement(principal, state, target,
                                            original.get("_digest", original.get("evidence_ref")), baseline)
            if resolution == "resolved_corrected":
                if type(corrected_ver) is not int or corrected_ver < 2:
                    raise PlatformError(422, "MEMBER_REQUEST_INVALID")
                if baseline is None or corrected_ver != head.version or corrected_ver <= baseline:
                    raise PlatformError(409, "MEMBER_CORRECTED_VERSION_MISSING")
            elif corrected_ver is not None or (baseline is not None and baseline != head.version):
                raise PlatformError(409, "MEMBER_STATEMENT_VERSION_CHANGED")
        updated = {
            **original,
            "status": resolution,
            "resolution_note": note,
            "corrected_evidence_version": corrected_ver,
            "resolved_by": str(principal.actor_id),
            "resolved_at": wire_time(datetime.now(timezone.utc)),
        }
        state["discrepancies"].append(updated)
        return self._outcome(state, command, "adoption", report_id=updated["id"])

    def _resolve_review(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        if not self._contract_reader(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        review_id = command.payload["review_id"]
        if not self.review_lookup or not any(
            row.contract_id == command.aggregate_id and row.review_id == review_id
            for row in self.review_lookup(principal.tenant_id)
        ):
            raise PlatformError(404, "MEMBER_REVIEW_NOT_FOUND")
        state = _normalize_state(current)
        if any(row["review_id"] == review_id for row in state["review_resolutions"]):
            raise PlatformError(409, "MEMBER_REVIEW_CLOSED")
        state["review_resolutions"].append({
            "review_id": review_id, "resolved_by": str(principal.actor_id),
            "resolution_note": _require_non_blank(command.payload.get("resolution_note"), "resolution_note"),
            "resolved_at": wire_time(datetime.now(timezone.utc)),
        })
        return self._outcome(state, command, "portfolio")

    def _request_privacy_deletion(self, current: dict | None, command: Command, principal: Principal) -> HandlerResult:
        """G10: explicit member data-deletion request, distinct from decline and withdrawal."""
        if not self._member(principal):
            raise PlatformError(403, "MEMBER_ACTION_FORBIDDEN")
        if command.aggregate_id not in self._owned_contract_ids(principal):
            raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        customer_id = self.eligibility.customer_for(principal.tenant_id, principal.actor_id)
        if customer_id is None:
            raise PlatformError(404, "MEMBER_WORKSPACE_NOT_FOUND")
        state = _normalize_state(current)
        kind = command.payload["kind"]
        if kind != "delete":
            raise PlatformError(422, "MEMBER_REQUEST_INVALID", "僅接受明確刪除請求。")
        reason = _require_non_blank(command.payload.get("reason"), "reason")
        record = {
            "id": str(uuid4()),
            "contract_id": str(command.aggregate_id),
            "customer_id": str(customer_id),
            "member_id": str(principal.actor_id),
            "workspace_version": command.expected_version + 1,
            "authorization_version": len(state["authorizations"]),
            "kind": "delete",
            "reason": reason,
            "requested_at": wire_time(datetime.now(timezone.utc)),
            "status": "submitted",
        }
        state["privacy_requests"].append(record)
        return self._outcome(state, command, "authorization", report_id=record["id"])

    def _closure_path(self, binding, state, original, decisions):
        # A new consent cannot authorize inspection of an earlier reporting period.
        since = self._analysis_authorized_at(state, self._authorization(state))
        matches = [row for row in decisions if str(row.id) == original["decision_id"]
                   and self._published_for(row, binding.customer_id)
                   and str(row.source_snapshot_id) == original.get("_source")]
        if len(matches) == 1 and since <= parse_time(original["reported_at"]):
            source = self._decision_binding(binding, matches[0], state)
            if source is not None:
                return "verified", ExecutionTarget(source, matches[0])
        return ("administrative" if self.policy.administrative_closure else "blocked"), None

    def _interrupted(self, source, successor, state):
        if "_interrupted" in successor:
            return successor["_interrupted"]
        # Legacy snapshots predate the continuity flag.
        bound = parse_time(successor["bound_at"])
        conflict = state.get("source_conflict") or {}
        return (
            bound >= parse_time(source["source_valid_until"])
            or self._freshness_exceeded(parse_time(source["source_as_of"]), bound)
            or any(item.get("resolved_by_snapshot_id") == successor["source_snapshot_id"]
                   for item in [conflict, *conflict.get("history", ())])
        )

    def _decision_binding(self, binding, row, state):
        if (row.tenant_id != binding.tenant_id or row.member_portfolio_ref != binding.member_portfolio_ref
                or row.customer_id != binding.customer_id or row.agent_ref != binding.agent_ref
                or row.authorization_id != binding.authorization_id or row.profile_version != binding.profile_version
                or row.decision_at > datetime.now(timezone.utc)):
            return None
        if row.source_snapshot_id == binding.source_snapshot_id:
            return binding if binding.bound_at <= row.decision_at else None
        if not state or not row.publication_id:
            return None
        history = state["source_history"]
        # Only uninterrupted refreshes preserve a previously delivered decision.
        for index in range(len(history) - 1, -1, -1):
            source = history[index]
            if index + 1 < len(history) and self._interrupted(source, history[index + 1], state):
                return None
            if (source["source_snapshot_id"] == str(row.source_snapshot_id)
                    and source["authorization_id"] == str(binding.authorization_id)
                    and source["profile_version"] == binding.profile_version
                    and source["agent_ref"] == binding.agent_ref
                    and (index + 1 == len(history) or row.decision_at < parse_time(history[index + 1]["bound_at"]))
                    and parse_time(source["bound_at"]) <= row.decision_at < parse_time(source["source_valid_until"])):
                return replace(binding, source_snapshot_id=row.source_snapshot_id,
                               source_as_of=parse_time(source["source_as_of"]),
                               source_valid_until=parse_time(source["source_valid_until"]),
                               bound_at=parse_time(source["bound_at"]))
        return None

    def _decisions(self, binding: MemberPortfolioBinding, state=None) -> tuple[MemberDecisionReference, ...]:
        return tuple(sorted((
            row for row in self.inputs.decisions(binding.tenant_id, binding.member_portfolio_ref)
            if self._decision_binding(binding, row, state) is not None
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
        service, version, state, status = self._record(principal, contract_id)
        if not self._can_read_portfolio_content(principal, service, state, status):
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
        matches = [row for row in self._decisions(binding, state) if row.id == decision_id]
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
        source = self._decision_binding(binding, matches[0], state)
        if source is None:
            raise PlatformError(404, "MEMBER_DECISION_NOT_FOUND")
        return ExecutionTarget(source, matches[0]), version, state

    @staticmethod
    def _analysis_authorized_at(
        state: Mapping[str, Any],
        authorization: Mapping[str, Any],
        *,
        purpose: ExecutionPurpose = "service",
    ) -> datetime:
        """Earliest timestamp of the contiguous active chain sharing this analysis_grant_id
        for the requested purpose.

        - ``service`` requires both ``ANALYSIS`` and ``REPORTING`` continuously held.
        - ``internal_business_analysis`` requires ``ANALYSIS``, ``REPORTING`` AND
          ``COMMERCIAL`` continuously held so facts predating commercial consent can
          never be pulled retroactively into commercial analysis.
        """
        required_scopes = {ANALYSIS, REPORTING} if purpose == "service" else {ANALYSIS, REPORTING, COMMERCIAL}
        grant_id = authorization.get("analysis_grant_id")
        earliest = parse_time(authorization["recorded_at"])
        if not grant_id:
            return earliest
        for row in reversed(state.get("authorizations") or ()):
            scopes = set(row.get("scopes") or ())
            if row.get("analysis_grant_id") != grant_id or not (required_scopes <= scopes):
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
            purpose == COMMERCIAL and (
                self._member(principal) or not (principal.roles & self.policy.commercial_analysis_roles)
            )
        ):
            raise PlatformError(403, "MEMBER_PURPOSE_FORBIDDEN")
        authorization = self._authorization(state)
        if purpose == COMMERCIAL and (authorization is None or COMMERCIAL not in authorization["scopes"]):
            outcome = ExecutionOutcome(COMMERCIAL, unavailable="access_denied")
        else:
            outcome = evaluate_execution(
                target, state["adoption_reports"], reader_id=principal.actor_id, purpose=purpose,
                provider=self.executions,
                authorized_at=self._analysis_authorized_at(state, authorization, purpose=purpose),
                benchmarks=self.benchmarks,
                policy=self.policy,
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
        outcome = evaluate_execution(target, reports, reader_id=principal.actor_id, policy=self.policy)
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
                    "delivery_version": stage.version,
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
        decision = next((row for row in self._decisions(binding, state) if str(row.id) == command.payload["decision_id"]), None)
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
            state=stored_state(state), events=(PendingEvent(EVENT, {"contract_id": str(command.aggregate_id), "change": change}),),
            response={"contract_id": str(command.aggregate_id), "version": command.expected_version + 2, "adoption_report_id": report_id},
            classification="personal", changed_fields=(change,),
        )
