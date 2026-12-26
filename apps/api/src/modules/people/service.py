"""Tenant-scoped People records, versioned decisions and the signing-work policy."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from hashlib import sha256
import json
import re
from typing import Callable, Mapping, Protocol, runtime_checkable
from uuid import uuid4

from longhao_platform.types import PlatformError, Principal

from .inputs import FIELDS, cas, invalid, object_fields, parse_details, text, timestamp, uuid
from .policy import (
    ACCESS_KINDS, CHECKERS, CLASSIFICATION, COMPLIANCE, HR_MAKERS, POLICY_VERSION, PURPOSE, REQUIRED_COURSES,
    SIGNING_ROLE, STAFF_READERS, SYNTHETIC_POLICIES, UNCONFIGURED, AccessPolicy,
    Change, RecoveryAccess, ResearchQueue, ResearchWork, SigningCheck, StaffIdentity, StaffState, WorkAssignment,
    utc_now, wire,
)

from .repository import Projection, Result

SELF_REPORTS = {"trade_declaration", "conflict_disclosure"}
SENSITIVE_DISCLOSURES = SELF_REPORTS | {"clear_conflict"}
REVIEWER = "research_supervisor"
SIGNABLE = {"ready_to_sign", "signature_pending"}
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


@runtime_checkable
class PeopleRepository(Protocol):
    def read(self, tenant: str) -> Projection: ...

    def command(
        self, tenant: str, actor: str, operation: str, key: str, digest: str, at: datetime,
        apply: Callable[[Projection], Result],
    ) -> Result: ...


class PeopleService:
    is_fake = True

    def __init__(
        self, identities: list[StaffIdentity], research: ResearchQueue, evidence_exists: Callable[[str, str], bool],
        *, repository: PeopleRepository, clock: Callable[[], datetime] = utc_now,
        access_policies: Mapping[str, AccessPolicy] = SYNTHETIC_POLICIES,
    ):
        self.identities = {(str(item.principal.tenant_id), str(item.principal.actor_id)): item for item in identities}
        self.research = research
        self.evidence_exists = evidence_exists
        self.clock = clock
        self.repository = repository
        self.access_policies = dict(access_policies)

    def _policy(self, tenant: str) -> AccessPolicy:
        return self.access_policies.get(tenant, UNCONFIGURED)

    def has_scoped_grant(
        self, principal: Principal, *, role: str, purpose: str, classification: str, resource_id: str,
    ) -> bool:
        """Check a live temporary grant for a concrete resource, never a global role.

        The owning module still checks object ownership and action prerequisites.
        M07 uses signing_denial for credential, conflict and assignment checks.
        """
        tenant, actor = self._staff_actor(principal)
        resource = uuid(resource_id, "resource_id")
        state = self._role_state(self.repository.read(tenant), tenant, actor, self.clock())
        return any(row.covers(role, purpose, classification, resource) for row in state.effective_access)

    def access_principal(self, principal: Principal, *, signing_resource: str | None = None) -> Principal:
        """Resolve current HR roles before shared or module-specific HTTP authorization."""
        if principal.actor_type != "human" or not principal.enabled or self._principal_key(principal) not in self.identities:
            return principal
        tenant, actor = self._principal_key(principal)
        projection = self.repository.read(tenant)
        state = self._role_state(projection, tenant, actor, self.clock(), base_roles=principal.roles)
        # A signature receipt can be replayed before M07 evaluates eligibility.
        # Only narrow access here. M07 still checks the specific credential,
        # report, assignment and conflicts when starting a new session.
        if signing_resource is not None and state.signing_required:
            denial = self._authority_denial(state, signing_resource)
            if denial:
                raise PlatformError(403, denial, "目前職權或資格不允許處理此報告的簽署。")
        return replace(principal, enabled=state.employment == "active", roles=frozenset(state.effective_roles))

    def recovery_access(self, principal: Principal) -> RecoveryAccess:
        """An active signer may investigate their own original without signing again."""
        if not principal.enabled or principal.actor_type != "human":
            return RecoveryAccess.from_roles(frozenset())
        tenant, actor = self._principal_key(principal)
        identity = self.identities.get((tenant, actor))
        if identity is None:
            return RecoveryAccess.from_roles(principal.roles)
        # The authenticated roles already exclude unqualified signers. Resolve
        # their appointment from HR, never from a prior session or receipt.
        duties = principal.roles | (identity.principal.roles & {SIGNING_ROLE})
        state = self._role_state(self.repository.read(tenant), tenant, actor, self.clock(), base_roles=duties)
        if state.employment != "active":
            return RecoveryAccess.from_roles(frozenset())
        roles = principal.roles & state.roles
        if SIGNING_ROLE in state.roles:
            return RecoveryAccess.from_roles(roles | {SIGNING_ROLE})
        resources = frozenset(
            grant.details.get("resource_id") for grant in (*state.grants.values(), *state.delegations.values())
            if grant.covers(SIGNING_ROLE, PURPOSE, CLASSIFICATION, grant.details.get("resource_id"))
        )
        return RecoveryAccess(roles | {SIGNING_ROLE} if resources else roles, resources)

    def list_staff(self, principal: Principal) -> Result:
        tenant, actor = self._staff_actor(principal)
        projection = self.repository.read(tenant)
        now = self.clock()
        roles = self._staff_roles(principal, projection, now)
        keys = [key for key in self.identities if key[0] == tenant and (key[1] == actor or roles & STAFF_READERS)]
        return Result({"items": [self._staff_summary(projection, *key, now) for key in sorted(keys)],
                       "policy": self._policy(tenant).project()})

    def get_staff(self, principal: Principal, staff_id: str) -> Result:
        tenant, actor = self._staff_actor(principal)
        staff_id = uuid(staff_id, "staff_id")
        projection = self.repository.read(tenant)
        now = self.clock()
        roles = self._staff_roles(principal, projection, now)
        if staff_id != actor and not roles & STAFF_READERS:
            raise PlatformError(404, "PEOPLE_STAFF_NOT_FOUND", "找不到人員。")
        policy = self._policy(tenant)
        state = self._role_state(projection, tenant, staff_id, now)
        result = self._staff_summary(projection, tenant, staff_id, now, state=state)
        all_changes = self._staff_changes(projection, staff_id)
        can_view_disclosures = staff_id == actor or bool(roles & COMPLIANCE)
        if can_view_disclosures:
            events = [row.project() for row in all_changes]
            redacted = False
        else:
            events = [row.project() for row in all_changes if row.kind not in SENSITIVE_DISCLOSURES]
            redacted = len(events) < len(all_changes)
        actions = []
        if roles & HR_MAKERS:
            actions.extend(kind for kind in FIELDS if kind not in SELF_REPORTS | ACCESS_KINDS | {"clear_conflict"})
            if policy.rules:
                actions.append("grant")
            if any(rule.delegable for rule in policy.rules):
                actions.append("delegate")
        if roles & COMPLIANCE:
            actions.append("clear_conflict")
        if staff_id == actor:
            actions.extend(sorted(SELF_REPORTS))
            actions.append("training")
        body = {
            "staff": result, "history": events, "allowed_changes": sorted(set(actions)),
            "policy": policy.project(include_rules=bool(roles & HR_MAKERS)),
            "effective_access": [change.id for change in state.effective_access],
            "can_review": bool(roles & CHECKERS),
        }
        if redacted:
            body["disclosures_redacted"] = True
            body["active_conflict_count"] = len(self._active_conflicts(all_changes, tenant, now))
        return Result(body, result["revision"])

    def request_change(self, principal: Principal, staff_id: str, body: dict, expected: int | None, key: str) -> Result:
        tenant, actor = self._staff_actor(principal)
        staff_id = uuid(staff_id, "staff_id")
        body = object_fields(body, {"kind", "effective_at", "details", "reason", "evidence_id", "policy_version"},
                             {"policy_version"})
        kind = text(body["kind"], "kind", 32)
        if kind not in FIELDS:
            raise invalid("不支援此人員異動")

        def authorize(projection: Projection, now: datetime):
            roles = self._staff_roles(principal, projection, now)
            permitted = (
                staff_id == actor if kind in SELF_REPORTS
                else (staff_id == actor or bool(roles & HR_MAKERS)) if kind == "training"
                else bool(roles & COMPLIANCE) if kind == "clear_conflict"
                else bool(roles & HR_MAKERS)
            )
            if not permitted:
                raise PlatformError(403, "PEOPLE_CHANGE_DENIED", "目前身分無權提出該異動。")

        authorize(self.repository.read(tenant), self.clock())
        effective = timestamp(body["effective_at"], "effective_at")
        if "policy_version" in body and kind not in ACCESS_KINDS:
            raise invalid("只有職權申請及代理可指定授權政策版本。")
        reports = self._report_scope(tenant, kind, body["details"])
        reason = text(body["reason"], "reason")
        evidence = uuid(body["evidence_id"], "evidence_id")

        def apply(projection: Projection):
            if not self.evidence_exists(tenant, evidence):
                raise invalid("找不到本租戶的證據參照")
            now = self.clock()
            authorize(projection, now)
            summary = self._staff_summary(projection, tenant, staff_id, now)
            cas(summary["revision"], expected)
            policy = self._policy(tenant)
            # Unversioned commands are pinned to the published synthetic v1,
            # never silently advanced to the currently configured version.
            if kind in ACCESS_KINDS and body.get("policy_version", POLICY_VERSION) != policy.version:
                raise PlatformError(409, "PEOPLE_POLICY_CHANGED", "授權政策已變更，請重新載入並核對範圍。")
            details = parse_details(kind, body["details"], effective, policy)
            if kind in ACCESS_KINDS:
                if reports is not None and details["resource_id"] not in reports:
                    raise invalid("報告版本不在本租戶的可用範圍。")
                if timestamp(details["valid_until"], "valid_until") <= now:
                    raise invalid("授權期限已結束。")
                if kind == "delegate" and (tenant, details["delegator_id"]) not in self.identities:
                    raise invalid("找不到本租戶的被代理人。")
            if kind in SELF_REPORTS and effective > now:
                raise invalid("即時聲明不可指定為未來生效")
            if kind == "delegate" and details["delegator_id"] == staff_id:
                raise invalid("代理人及被代理人須不同")
            self._enforce_sod(projection, tenant, staff_id, kind, details, policy, now)
            next_revision = summary["revision"] + 1
            resource = Change(str(uuid4()), tenant, staff_id, actor, kind, effective, details, reason, evidence, now,
                              policy_version=policy.version, proposed_revision=next_revision)
            projection.changes[resource.id] = resource
            projection.revisions[staff_id] = next_revision
            return Result(resource.project(), resource.revision)

        return self._command(tenant, actor, "request_change", key, {"staff": staff_id, **body}, apply, authorize)

    def decide_change(self, principal: Principal, change_id: str, body: dict, expected: int | None, key: str) -> Result:
        tenant, actor = self._staff_actor(principal)

        def authorize(projection: Projection, now: datetime):
            roles = self._staff_roles(principal, projection, now)
            if not roles & CHECKERS:
                raise PlatformError(403, "PEOPLE_DECISION_DENIED", "需要獨立覆核職務。")
            return roles

        snapshot = self.repository.read(tenant)
        authorize(snapshot, self.clock())
        change_id = uuid(change_id, "change_id")
        body = object_fields(body, {"decision", "reason"})
        decision = text(body["decision"], "decision", 12)
        reason = text(body["reason"], "reason")
        if decision not in {"approve", "return"}:
            raise invalid("請選擇核准或退回")
        proposal = snapshot.changes.get(change_id)
        reports = (self._report_scope(tenant, proposal.kind, proposal.details)
                   if proposal and decision == "approve" else None)

        def apply(projection: Projection):
            now = self.clock()
            roles = authorize(projection, now)
            change = projection.changes.get(change_id)
            if change is None:
                raise PlatformError(404, "PEOPLE_CHANGE_NOT_FOUND", "找不到異動。")
            if actor in {change.maker_id, change.staff_id}:
                raise PlatformError(403, "PEOPLE_MAKER_CHECKER", "提出人及異動對象不可核准此件。")
            if change.kind in SELF_REPORTS | {"clear_conflict"} and "compliance_supervisor" not in roles:
                raise PlatformError(403, "PEOPLE_DECISION_DENIED", "申報及利益衝突須由法遵主管覆核。")
            cas(change.revision, expected)
            if change.state != "requested":
                raise PlatformError(409, "PEOPLE_CHANGE_DECIDED", "此異動已有決定。")
            if decision == "approve":
                self._validate_approval(projection, change, now, reports)
                # The repository serializes decisions for this tenant. Proposal
                # order and random UUIDs cannot break ties between approvals.
                change.approval_order = 1 + max(item.approval_order for item in projection.changes.values())
            change.state = "approved" if decision == "approve" else "returned"
            change.checker_id = actor
            change.decided_at = now
            change.decision_reason = reason
            change.revision += 1
            projection.revisions[change.staff_id] += 1
            change.decided_revision = projection.revisions[change.staff_id]
            return Result(change.project(), change.revision)

        return self._command(tenant, actor, "decide_change", key, {"change": change_id, **body}, apply, authorize)

    def signing_denial(
        self, tenant: str, actor: str, resource: str, instruments: tuple[str, ...],
        credential_id: str | None, purpose: str, classification: str, at: datetime,
    ) -> str | None:
        """Read the live decision for both signature request and callback."""
        projection = self.repository.read(tenant)
        return self._signing_denial(projection, tenant, actor, resource, instruments, credential_id, purpose, classification, at)

    def list_work(self, principal: Principal, *, report_version_id: str | None = None) -> Result:
        tenant, actor = self._staff_actor(principal)
        if principal.roles.isdisjoint({REVIEWER, "analyst", SIGNING_ROLE}):
            raise PlatformError(403, "PEOPLE_WORK_DENIED", "需要研究工作區權限。")
        if report_version_id is not None:
            qualification = self._signing_qualification(principal, report_version_id)
            # Never include assignment history, supervisor choices or other
            # versions in the signer's projection, including on denial.
            return Result({"items": [], "policy": self._policy(tenant).project(),
                           "signing_qualification": qualification})
        rows = self.research.list_for_tenant(tenant)
        projection = self.repository.read(tenant)
        now = self.clock()
        authority = self._role_state(projection, tenant, actor, now, base_roles=principal.roles)
        roles = self._staff_roles(principal, projection, now, authority=authority)
        supervisor = REVIEWER in roles
        items = []
        for row in rows:
            if not supervisor and self._authority_denial(authority, row.version_id):
                continue
            assignment = projection.work.get(row.version_id, WorkAssignment())
            if row.status in SIGNABLE and row.expires_at <= now:
                row = replace(row, status="expired")
            if row.status not in SIGNABLE:
                if assignment.history and (supervisor or self._participated(assignment, actor)):
                    items.append(self._work_view(projection, tenant, row, assignment, actor, supervisor, None, now))
                continue
            blocked = self._signing_denial(projection, tenant, actor, row.version_id, row.instruments, None, PURPOSE,
                                           CLASSIFICATION, now, authority=authority)
            if supervisor or blocked is None or assignment.assignee == actor or actor in assignment.recusals:
                items.append(self._work_view(projection, tenant, row, assignment, actor, supervisor, blocked, now))
        return Result({"items": items, "policy": self._policy(tenant).project()})

    def _signing_check(
        self, principal: Principal, resource: str, credential_id: str | None = None,
    ) -> SigningCheck:
        tenant, actor = self._principal_key(principal)
        if (tenant, actor) not in self.identities:
            raise PlatformError(403, "PEOPLE_WORK_DENIED", "目前無權簽署此版本。")
        # Read M07 before the People snapshot. The issuer strips the signing
        # role on expiry, so resolve the appointment for a reason only. A
        # positive result always needs BOTH the issued role and live authority.
        row = self.research.signing_work(principal, resource) if SIGNING_ROLE in principal.roles else None
        projection = self.repository.read(tenant)
        now = self.clock()
        authority = self._role_state(projection, tenant, actor, now, credential_id=credential_id)
        denial = self._authority_denial(authority, resource)
        if denial and denial == authority.qualification_block:
            raise PlatformError(403, denial, "目前不符合簽署資格，請重新核對。")
        if denial or SIGNING_ROLE not in principal.roles:
            raise PlatformError(403, "PEOPLE_WORK_DENIED", "目前無權簽署此版本。")
        assignment = projection.work.get(resource)
        if row is None or row.version_id != resource or (assignment and assignment.assignee not in {None, actor}):
            raise PlatformError(404, "PEOPLE_WORK_NOT_FOUND", "找不到待辦。")
        if row.status != "ready_to_sign" or row.expires_at <= now or row.report_revision is None:
            return SigningCheck(blocking_reason="version_unavailable")
        blocked = self._signing_denial(projection, tenant, actor, resource, row.instruments, credential_id,
                                       PURPOSE, CLASSIFICATION, now, authority=authority)
        if blocked:
            return SigningCheck(blocking_reason="work_restricted")
        return SigningCheck(report_revision=row.report_revision, credentials=authority.valid_credentials(now))

    def _signing_qualification(self, principal: Principal, resource: str) -> dict:
        tenant, actor = self._principal_key(principal)
        initial = self._signing_check(principal, resource)
        if initial.blocking_reason:
            return {"qualified": False, "blocking_reason": initial.blocking_reason}
        # Only independently approved IDs are candidates. A registry rejection
        # of one ID must not hide a second valid credential for the same person.
        for identifier in sorted(initial.credentials):
            verified_until = self.research.credential_expiry(tenant, actor, identifier)
            if verified_until is None:
                continue
            # A registry lookup can span an expiry, reassignment or version
            # change. Recheck the exact credential before disclosing its ID.
            current = self._signing_check(principal, resource, identifier)
            if current.blocking_reason or current.report_revision != initial.report_revision:
                return {"qualified": False, "blocking_reason": current.blocking_reason or "version_unavailable"}
            expiry = min(current.credentials[identifier], verified_until)
            if self.clock() >= expiry:
                continue
            return {
                "tenant_id": tenant, "actor_id": actor, "report_version_id": resource,
                "report_revision": current.report_revision, "qualified": True, "blocking_reason": None,
                "credential_id": identifier, "valid_until": wire(expiry),
                "service_scope": {"role": SIGNING_ROLE, "purpose": PURPOSE,
                                  "classification": CLASSIFICATION, "resource_id": resource},
            }
        return {"qualified": False, "blocking_reason": "credential_unverified"}

    def change_work(self, principal: Principal, resource: str, body: dict, expected: int | None, key: str) -> Result:
        tenant, actor = self._staff_actor(principal)
        resource = uuid(resource, "report_version_id")
        body = object_fields(body, {"action", "assignee_id", "reason", "evidence_id"}, {"assignee_id"})
        action = text(body["action"], "action", 12)
        reason = text(body["reason"], "reason")
        evidence = uuid(body["evidence_id"], "evidence_id")
        supervisor = REVIEWER in principal.roles
        if action not in {"recuse", "assign"} or (action == "assign" and not supervisor) or (
            action == "recuse" and SIGNING_ROLE not in principal.roles
        ):
            raise PlatformError(403, "PEOPLE_WORK_DENIED", "目前身分無權操作此待辦。")
        if (action == "assign") != ("assignee_id" in body):
            raise invalid("只有改派須提供承辦人")
        assignee = uuid(body["assignee_id"], "assignee_id") if action == "assign" else None

        def authorize(projection: Projection, now: datetime):
            authority = self._role_state(projection, tenant, actor, now, base_roles=principal.roles)
            roles = self._staff_roles(principal, projection, now, authority=authority)
            if supervisor and REVIEWER not in roles:
                raise PlatformError(403, "PEOPLE_WORK_DENIED", "目前身分無權操作此待辦。")
            if action == "recuse" and self._authority_denial(authority, resource):
                raise PlatformError(403, "PEOPLE_WORK_DENIED", "僅可迴避本人有權處理的待辦。")
            return authority

        # Read the owning module before taking the People lock. M07 takes its
        # repository lock before revalidating People on a verified callback.
        row = next((item for item in self.research.list_for_tenant(tenant) if item.version_id == resource), None)
        # An appointment may have ended during that read. Recheck before a
        # potential receipt replay as well as inside the write transaction.
        authorize(self.repository.read(tenant), self.clock())

        def apply(projection: Projection):
            if row is None:
                raise PlatformError(404, "PEOPLE_WORK_NOT_FOUND", "找不到待辦。")
            if not self.evidence_exists(tenant, evidence):
                raise invalid("找不到本租戶的證據參照")
            now = self.clock()
            authority = authorize(projection, now)
            assignment = projection.work.get(resource, WorkAssignment())
            cas(assignment.revision, expected)
            if row.status not in SIGNABLE or row.expires_at <= now or (action == "assign" and row.status != "ready_to_sign"):
                raise PlatformError(409, "PEOPLE_WORK_CLOSED", "待辦目前不可改派或迴避。")
            previous = assignment.assignee
            if action == "recuse":
                blocked = self._signing_denial(projection, tenant, actor, resource, row.instruments, None, PURPOSE,
                                               CLASSIFICATION, now, authority=authority)
                if not self._can_recuse(assignment, actor, blocked):
                    raise PlatformError(403, "PEOPLE_WORK_DENIED", "僅可迴避本人有權處理的待辦。")
                assignment.recusals.add(actor)
                if previous == actor:
                    assignment.assignee = None
            else:
                if assignment.assignee == assignee:
                    raise PlatformError(409, "PEOPLE_WORK_ALREADY_ASSIGNED", "待辦已指派給此人。")
                blocked = self._signing_denial(projection, tenant, assignee, resource, row.instruments, None, PURPOSE, CLASSIFICATION, now, check_assignment=False)
                if blocked:
                    raise PlatformError(409, blocked, "該承辦人目前不符合此研究待辦的授權條件。")
                assignment.assignee = assignee
            assignment.revision += 1
            assignment.history.append({"action": action, "actor_id": actor, "at": wire(now), "reason": reason,
                                       "evidence_id": evidence, "previous_assignee_id": previous,
                                       "assignee_id": assignment.assignee, "revision": assignment.revision})
            projection.work[resource] = assignment
            blocked = self._signing_denial(projection, tenant, actor, resource, row.instruments, None, PURPOSE,
                                           CLASSIFICATION, now, authority=authority)
            return Result(self._work_view(projection, tenant, row, assignment, actor, supervisor, blocked, now), assignment.revision)

        return self._command(tenant, actor, "change_work", key, {"resource": resource, **body}, apply, authorize)

    def _report_scope(self, tenant: str, kind: str, details) -> set[str] | None:
        # M07 also calls People during signature verification. Read this port
        # before taking the People writer lock, as in change_work.
        if (kind in ACCESS_KINDS and isinstance(details, dict) and details.get("role") == SIGNING_ROLE
                and details.get("resource_id") is not None):
            return {row.version_id for row in self.research.list_for_tenant(tenant)}
        return None

    def _current_scope(self, change: Change, now: datetime) -> bool:
        policy = self._policy(change.tenant)
        end = timestamp(change.details["valid_until"], "valid_until")
        return (change.policy_version == policy.version and now < end
                and policy.allows(change.kind, change.details, change.effective_at, end))

    def _validate_approval(self, projection: Projection, change: Change, now: datetime, reports: set[str] | None):
        details = change.details
        if "valid_until" in details and timestamp(details["valid_until"], "valid_until") <= now:
            raise PlatformError(409, "PEOPLE_EXPIRED_BEFORE_APPROVAL", "有效期間已結束，請重提。")
        if change.kind in ACCESS_KINDS:
            if not self._current_scope(change, now) or (reports is not None and details["resource_id"] not in reports):
                raise PlatformError(409, "PEOPLE_POLICY_CHANGED", "政策或資源範圍已變更，請退回重提。")
        self._enforce_sod(projection, change.tenant, change.staff_id, change.kind, details,
                          self._policy(change.tenant), now)
        if change.kind == "delegate" and not self._can_delegate(projection, change, now):
            raise PlatformError(409, "PEOPLE_DELEGATOR_UNAUTHORIZED", "被代理人的職權、定期複核或有效期限不足。")
        if change.kind == "clear_conflict":
            original = projection.changes.get(details["disclosure_id"])
            if (not original or original.tenant != change.tenant
                    or original.staff_id != change.staff_id or original.kind not in SELF_REPORTS):
                raise PlatformError(404, "PEOPLE_DISCLOSURE_NOT_FOUND", "找不到同一人的原始申報。")
            if not self._disclosure_resolved(self._staff_changes(projection, change.staff_id), original, now):
                raise PlatformError(
                    409, "PEOPLE_DISCLOSURE_NOT_RESOLVED",
                    "原申報尚未核定或完成補正核定，不得解除利益衝突限制。",
                )

    def _can_delegate(self, projection: Projection, change: Change, now: datetime) -> bool:
        """Both approval and use require the original, still-live direct authority."""
        details = change.details
        origin = self._role_state(projection, change.tenant, details["delegator_id"], now, delegate=False)
        role = details["role"]
        if origin.employment != "active" or origin.review_expired:
            return False

        def existed_at_approval(source: Change) -> bool:
            if change.decided_at is None:
                return True  # Currently deciding, only live sources are considered.
            effective = self._effective_at(source)
            if effective == change.decided_at:
                return source.approval_order < change.approval_order
            return effective < change.decided_at

        # Rehire, transfer or a new grant cannot revive an earlier delegation.
        if role in origin.roles and role in origin.effective_roles:
            return origin.appointment is None or existed_at_approval(origin.appointment)
        end = timestamp(details["valid_until"], "valid_until")
        return any(
            grant.covers(role, details["purpose"], details["classification"], details.get("resource_id"))
            and existed_at_approval(grant)
            and timestamp(grant.details["valid_until"], "valid_until") >= end
            for grant in origin.effective_access
        )

    def _role_state(
        self, projection: Projection, tenant: str, actor: str, now: datetime, *,
        delegate: bool = True, base_roles: frozenset[str] | None = None, credential_id: str | None = None,
    ) -> StaffState:
        identity = self.identities.get((tenant, actor))
        if not identity or not identity.principal.enabled:
            return StaffState(employment="unknown")
        # Only M07 consumes a scoped role via the issuer. Other scoped duties
        # stay on their exact approved records, never in the global role set.
        roles = identity.principal.roles if base_roles is None else base_roles
        state = StaffState(roles=set(roles))
        if SIGNING_ROLE not in identity.principal.roles:
            state.roles.discard(SIGNING_ROLE)
        relevant = (change for change in self._staff_changes(projection, actor) if change.tenant == tenant
                    and change.state == "approved"
                    and self._effective_at(change) <= now)
        current = sorted(relevant, key=lambda item: (
            self._effective_at(item), item.decided_at, item.approval_order, item.id,
        ))
        for change in current:
            payload = change.details
            if change.kind in {"hire", "transfer", "departure"}:
                if change.kind == "transfer" and state.employment != "active":
                    continue
                state.employment = "departed" if change.kind == "departure" else "active"
                state.roles = set(payload.get("roles", []))
                state.appointment = change
                state.grants.clear()
                state.delegations.clear()
                state.reviewed_until = None
                if change.kind != "transfer":
                    state.credentials.clear()
                    state.training.clear()
            elif change.kind == "qualification":
                state.credentials[payload["credential_id"]] = timestamp(payload["valid_until"], "valid_until")
            elif change.kind == "training":
                state.training[payload["course_code"]] = timestamp(payload["valid_until"], "valid_until")
            elif change.kind == "grant":
                state.roles.discard(payload["role"])
                state.grants[change.id] = change
            elif change.kind == "delegate":
                state.delegations[change.id] = change
            elif change.kind == "revoke":
                role = payload["role"]
                target_resource = payload.get("resource_id")
                if target_resource is not None:
                    state.grants = {
                        key: item for key, item in state.grants.items()
                        if not (item.details["role"] == role and item.details.get("resource_id") == target_resource)
                    }
                    state.delegations = {
                        key: item for key, item in state.delegations.items()
                        if not (item.details["role"] == role and item.details.get("resource_id") == target_resource)
                    }
                else:
                    state.roles.discard(role)
                    state.grants = {key: item for key, item in state.grants.items() if item.details["role"] != role}
                    state.delegations = {key: item for key, item in state.delegations.items() if item.details["role"] != role}
            elif change.kind == "review":
                state.reviewed_until = timestamp(payload["review_due_at"], "review_due_at")

        state.review_expired = state.reviewed_until is not None and state.reviewed_until <= now
        state.grants = {key: item for key, item in state.grants.items() if self._current_scope(item, now)}
        state.delegations = {
            key: item for key, item in state.delegations.items()
            if delegate and state.employment == "active" and self._current_scope(item, now)
            and self._can_delegate(projection, item, now)
        }
        if state.signing_required:
            state.qualification_block = self._qualification_denial(state, now, credential_id)
        return state

    def _authority_denial(self, state: StaffState, resource: str) -> str | None:
        if state.employment != "active":
            return "PEOPLE_EMPLOYMENT_INACTIVE"
        grants = (*state.grants.values(), *state.delegations.values())
        if SIGNING_ROLE not in state.roles and not any(
            change.covers(SIGNING_ROLE, PURPOSE, CLASSIFICATION, resource) for change in grants
        ):
            return "PEOPLE_ROLE_OUT_OF_SCOPE"
        return state.qualification_block

    def _disclosure_resolved(self, events: list[Change], original: Change, now: datetime) -> bool:
        """A disclosure may be cleared only after approval, or after a subsequent approved correction."""
        if original.state == "approved":
            return original.decided_at is not None and self._effective_at(original) <= now
        if original.state != "returned" or original.decided_at is None:
            return False
        return any(
            candidate.tenant == original.tenant
            and candidate.kind == original.kind
            and candidate.state == "approved"
            and candidate.decided_at is not None
            and self._effective_at(candidate) <= now
            and (original.kind != "trade_declaration"
                 or candidate.details.get("period") == original.details.get("period"))
            and (
                candidate.proposed_revision > original.decided_revision
                if candidate.proposed_revision > 0 and original.decided_revision > 0
                else candidate.proposed_at > original.decided_at
            )
            for candidate in events
        )

    def _enforce_sod(
        self, projection: Projection, tenant: str, staff_id: str, kind: str, details: dict,
        policy: AccessPolicy, now: datetime,
    ) -> None:
        if not policy.mutually_exclusive_roles:
            return
        if kind in {"hire", "transfer"}:
            candidate = set(details["roles"])
        elif kind in ACCESS_KINDS:
            state = self._role_state(projection, tenant, staff_id, now)
            candidate = (
                state.roles
                | {item.details["role"] for item in (*state.grants.values(), *state.delegations.values())}
                | {details["role"]}
            )
        else:
            return
        if policy.sod_conflict(candidate):
            raise PlatformError(409, "PEOPLE_SOD_CONFLICT", "職務組合違反授權政策的職責分離規則。")

    def _active_conflicts(self, events: list[Change], tenant: str, now: datetime) -> list[Change]:
        by_id = {change.id: change for change in events if change.tenant == tenant and change.kind in SELF_REPORTS}
        cleared = {
            disclosure_id
            for change in events
            if change.tenant == tenant and change.kind == "clear_conflict"
            and change.state == "approved" and self._effective_at(change) <= now
            and (disclosure_id := change.details["disclosure_id"]) in by_id
            and self._disclosure_resolved(events, by_id[disclosure_id], now)
        }
        return [
            change for change in by_id.values()
            if change.id not in cleared and change.effective_at <= now and change.details.get("instruments")
        ]

    def _signing_denial(
        self, projection: Projection, tenant, actor, resource, instruments, credential_id, purpose, classification, now,
        *, check_assignment=True, authority: StaffState | None = None,
    ):
        if purpose != PURPOSE or classification != CLASSIFICATION:
            return "PEOPLE_SCOPE_DENIED"
        state = authority or self._role_state(projection, tenant, actor, now, credential_id=credential_id)
        blocked = self._authority_denial(state, resource)
        if blocked:
            return blocked
        events = self._staff_changes(projection, actor)
        if any(set(instruments) & set(change.details["instruments"])
               for change in self._active_conflicts(events, tenant, now)):
            return "PEOPLE_INSTRUMENT_CONFLICT"
        work = projection.work.get(resource)
        if work and actor in work.recusals:
            return "PEOPLE_WORK_RECUSED"
        if check_assignment and work and work.assignee is not None and work.assignee != actor:
            return "PEOPLE_WORK_ASSIGNED_ELSEWHERE"
        return None

    @staticmethod
    def _qualification_denial(state: StaffState, now: datetime, credential_id: str | None = None) -> str | None:
        valid = state.valid_credentials(now)
        if not valid or (credential_id is not None and credential_id not in valid):
            return "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"
        courses = REQUIRED_COURSES.get(SIGNING_ROLE)
        if not courses or any(state.training.get(course, now) <= now for course in courses):
            return "PEOPLE_TRAINING_EXPIRED_OR_MISSING"
        if state.reviewed_until is None:
            return "PEOPLE_ACCESS_REVIEW_MISSING"
        if state.review_expired:
            return "PEOPLE_ACCESS_REVIEW_EXPIRED"
        return None

    @staticmethod
    def _effective_at(change: Change) -> datetime:
        return max(change.effective_at, change.decided_at or change.proposed_at)

    @staticmethod
    def _can_recuse(work: WorkAssignment, actor: str, blocked: str | None) -> bool:
        if actor in work.recusals or work.assignee not in {None, actor}:
            return False
        return blocked is None or (work.assignee == actor and blocked == "PEOPLE_INSTRUMENT_CONFLICT")

    def _work_view(
        self, projection: Projection, tenant: str, row: ResearchWork, work: WorkAssignment, actor: str,
        supervisor: bool, blocked: str | None, now: datetime,
    ) -> dict:
        actions = []
        if supervisor and row.status == "ready_to_sign":
            actions.append("assign")
        if row.status in SIGNABLE and self._can_recuse(work, actor, blocked):
            actions.append("recuse")
        eligible = []
        if "assign" in actions:
            eligible = [
                {"staff_id": identifier, "name": person.name}
                for (owner, identifier), person in self.identities.items()
                if owner == tenant and identifier != work.assignee and not self._signing_denial(
                    projection, tenant, identifier, row.version_id, row.instruments, None, PURPOSE, CLASSIFICATION,
                    now, check_assignment=False,
                )
            ]
        assignee_block = (
            self._signing_denial(
                projection, tenant, work.assignee, row.version_id, row.instruments,
                None, PURPOSE, CLASSIFICATION, now, check_assignment=False,
            )
            if supervisor and work.assignee is not None and row.status in SIGNABLE
            else None
        )
        return {"tenant_id": tenant, "report_version_id": row.version_id, "title": row.title, "instruments": list(row.instruments),
                "revision": work.revision, "assignee_id": work.assignee, "state": row.status,
                "expires_at": wire(row.expires_at), "signing_block": blocked, "assignee_signing_block": assignee_block,
                "allowed_actions": actions, "eligible_assignees": eligible,
                "history": work.history if supervisor else [event for event in work.history if self._in_event(event, actor)]}

    @staticmethod
    def _in_event(event, actor):
        return actor in (event["actor_id"], event["assignee_id"], event["previous_assignee_id"])

    def _participated(self, work, actor):
        return work.assignee == actor or any(self._in_event(event, actor) for event in work.history)

    def _staff_summary(self, projection: Projection, tenant: str, actor: str, now: datetime, *,
                       state: StaffState | None = None) -> dict:
        identity = self.identities.get((tenant, actor))
        if not identity:
            raise PlatformError(404, "PEOPLE_STAFF_NOT_FOUND", "找不到人員。")
        state = state or self._role_state(projection, tenant, actor, now)
        roles = state.effective_roles
        # The HR directory also shows the original job before any qualification
        # records exist. This does not issue that role to the bearer.
        if not state.credentials and not state.training and state.reviewed_until is None:
            roles = state.roles
        return {
            "staff_id": actor, "name": identity.name, "employment": state.employment,
            "roles": sorted(roles), "revision": projection.revisions.get(actor, 1),
            "qualification_required": state.signing_required, "review_due_at": wire(state.reviewed_until),
        }

    def _staff_changes(self, projection: Projection, actor: str) -> list[Change]:
        return [change for change in projection.changes.values() if change.staff_id == actor]

    def _command(self, tenant, actor, operation, key, body, apply, authorize):
        if not IDEMPOTENCY_KEY.fullmatch(key):
            raise invalid("Idempotency-Key 格式不符")
        digest = sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        result = self.repository.command(tenant, actor, operation, key, digest, self.clock(), apply)
        if result.replayed:
            # A matching receipt skips apply after waiting for the tenant writer.
            authorize(self.repository.read(tenant), self.clock())
        return result

    @staticmethod
    def _principal_key(principal: Principal) -> tuple[str, str]:
        return str(principal.tenant_id), str(principal.actor_id)

    def _staff_actor(self, principal: Principal) -> tuple[str, str]:
        key = self._principal_key(principal)
        if principal.actor_type != "human" or not principal.enabled:
            raise PlatformError(403, "PEOPLE_STAFF_REQUIRED", "此工作區只供有效人員使用。")
        return key

    def _staff_roles(
        self, principal: Principal, projection: Projection, now: datetime, *, authority: StaffState | None = None,
    ) -> frozenset[str]:
        """Revalidate a previously resolved staff principal without adding privileges."""
        key = self._principal_key(principal)
        if key not in self.identities:
            return principal.roles  # Separate issuer tenant, as in access_principal.
        state = authority or self._role_state(projection, *key, now, base_roles=principal.roles)
        if state.employment != "active":
            raise PlatformError(403, "PEOPLE_STAFF_REQUIRED", "此工作區只供有效人員使用。")
        return principal.roles & state.effective_roles
