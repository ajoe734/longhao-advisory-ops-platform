"""Tenant-scoped People records, versioned decisions and the signing-work policy."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
import json
import re
from threading import RLock
from typing import Callable
from uuid import uuid4

from longhao_platform.types import PlatformError, Principal

from .inputs import FIELDS, cas, invalid, object_fields, parse_details, text, timestamp, uuid
from .policy import (
    CHECKERS, CLASSIFICATION, COMPLIANCE, HR_MAKERS, POLICY, PURPOSE, SIGNING_ROLE, STAFF_READERS,
    Change, ResearchQueue, ResearchWork, StaffIdentity, StaffState, WorkAssignment, utc_now, wire,
)

SELF_REPORTS = {"trade_declaration", "conflict_disclosure"}
REVIEWER = "research_supervisor"
SIGNABLE = {"ready_to_sign", "signature_pending"}
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


@dataclass(frozen=True)
class Result:
    body: dict
    revision: int | None = None
    replayed: bool = False


class PeopleService:
    is_fake = True

    def __init__(
        self, identities: list[StaffIdentity], research: ResearchQueue, evidence_exists: Callable[[str, str], bool],
        *, clock: Callable[[], datetime] = utc_now,
    ):
        self.identities = {(str(item.principal.tenant_id), str(item.principal.actor_id)): item for item in identities}
        self.research = research
        self.evidence_exists = evidence_exists
        self.clock = clock
        self.lock = RLock()
        self._changes: dict[tuple[str, str], Change] = {}
        self._staff_revisions: dict[tuple[str, str], int] = {}
        self._work: dict[tuple[str, str], WorkAssignment] = {}
        self._receipts: dict[tuple[str, str, str, str], tuple[str, Result]] = {}

    def access_principal(self, principal: Principal) -> Principal:
        """Resolve current HR roles before shared or module-specific HTTP authorization."""
        if principal.actor_type != "human" or not principal.enabled or self._principal_key(principal) not in self.identities:
            return principal
        with self.lock:
            tenant, actor = self._principal_key(principal)
            roles, state = self._role_state(tenant, actor, self.clock(), base_roles=principal.roles)
            return replace(principal, enabled=state.employment == "active", roles=frozenset(roles))

    def list_staff(self, principal: Principal) -> Result:
        tenant, actor = self._staff_actor(principal)
        with self.lock:
            now = self.clock()
            keys = [key for key in self.identities if key[0] == tenant and (key[1] == actor or principal.roles & STAFF_READERS)]
            return Result({"items": [self._staff_summary(*key, now) for key in sorted(keys)], "policy": POLICY})

    def get_staff(self, principal: Principal, staff_id: str) -> Result:
        tenant, actor = self._staff_actor(principal)
        staff_id = uuid(staff_id, "staff_id")
        if staff_id != actor and not principal.roles & STAFF_READERS:
            raise PlatformError(404, "PEOPLE_STAFF_NOT_FOUND", "找不到人員。")
        with self.lock:
            now = self.clock()
            result = self._staff_summary(tenant, staff_id, now)
            events = [row.project() for row in self._staff_changes(tenant, staff_id)]
            actions = []
            if principal.roles & HR_MAKERS:
                actions.extend(kind for kind in FIELDS if kind not in SELF_REPORTS | {"clear_conflict"})
            if principal.roles & COMPLIANCE:
                actions.append("clear_conflict")
            if staff_id == actor:
                actions.extend(sorted(SELF_REPORTS))
            return Result({"staff": result, "history": events, "policy": POLICY, "allowed_changes": sorted(actions),
                           "can_review": bool(principal.roles & CHECKERS)}, result["revision"])

    def request_change(self, principal: Principal, staff_id: str, body: dict, expected: int | None, key: str) -> Result:
        tenant, actor = self._staff_actor(principal)
        staff_id = uuid(staff_id, "staff_id")
        body = object_fields(body, {"kind", "effective_at", "details", "reason", "evidence_id"})
        kind = text(body["kind"], "kind", 32)
        if kind not in FIELDS:
            raise invalid("不支援此人員異動")
        permitted = (staff_id == actor if kind in SELF_REPORTS else principal.roles & COMPLIANCE if kind == "clear_conflict"
                     else principal.roles & HR_MAKERS)
        if not permitted:
            raise PlatformError(403, "PEOPLE_CHANGE_DENIED", "目前身分無權提出該異動。")
        effective = timestamp(body["effective_at"], "effective_at")
        details = parse_details(kind, body["details"], effective)
        reason = text(body["reason"], "reason")
        evidence = uuid(body["evidence_id"], "evidence_id")
        if not self.evidence_exists(tenant, evidence):
            raise invalid("找不到本租戶的證據參照")

        def apply():
            now = self.clock()
            summary = self._staff_summary(tenant, staff_id, now)
            cas(summary["revision"], expected)
            if kind in SELF_REPORTS and effective > now:
                raise invalid("即時聲明不可指定為未來生效")
            if kind == "delegate" and details["delegator_id"] == staff_id:
                raise invalid("代理人及被代理人須不同")
            resource = Change(str(uuid4()), tenant, staff_id, actor, kind, effective, details, reason, evidence, now)
            self._changes[(tenant, resource.id)] = resource
            self._staff_revisions[(tenant, staff_id)] = summary["revision"] + 1
            return Result(resource.project(), resource.revision)

        return self._command(tenant, actor, "request_change", key, {"staff": staff_id, **body}, apply)

    def decide_change(self, principal: Principal, change_id: str, body: dict, expected: int | None, key: str) -> Result:
        tenant, actor = self._staff_actor(principal)
        if not principal.roles & CHECKERS:
            raise PlatformError(403, "PEOPLE_DECISION_DENIED", "需要獨立覆核職務。")
        change_id = uuid(change_id, "change_id")
        body = object_fields(body, {"decision", "reason"})
        decision = text(body["decision"], "decision", 12)
        reason = text(body["reason"], "reason")
        if decision not in {"approve", "return"}:
            raise invalid("請選擇核准或退回")

        def apply():
            change = self._changes.get((tenant, change_id))
            if change is None:
                raise PlatformError(404, "PEOPLE_CHANGE_NOT_FOUND", "找不到異動。")
            if actor in {change.maker_id, change.staff_id}:
                raise PlatformError(403, "PEOPLE_MAKER_CHECKER", "提出人及異動對象不可核准此件。")
            if change.kind in SELF_REPORTS | {"clear_conflict"} and "compliance_supervisor" not in principal.roles:
                raise PlatformError(403, "PEOPLE_DECISION_DENIED", "申報及利益衝突須由法遵主管覆核。")
            cas(change.revision, expected)
            if change.state != "requested":
                raise PlatformError(409, "PEOPLE_CHANGE_DECIDED", "此異動已有決定。")
            now = self.clock()
            if decision == "approve":
                self._validate_approval(change, now)
            change.state = "approved" if decision == "approve" else "returned"
            change.checker_id = actor
            change.decided_at = now
            change.decision_reason = reason
            change.revision += 1
            staff_key = (tenant, change.staff_id)
            self._staff_revisions[staff_key] += 1
            return Result(change.project(), change.revision)

        return self._command(tenant, actor, "decide_change", key, {"change": change_id, **body}, apply)

    def signing_denial(
        self, tenant: str, actor: str, resource: str, instruments: tuple[str, ...],
        credential_id: str | None, purpose: str, classification: str, at: datetime,
    ) -> str | None:
        """Read the live decision for both signature request and callback."""
        with self.lock:
            return self._signing_denial(tenant, actor, resource, instruments, credential_id, purpose, classification, at)

    def list_work(self, principal: Principal) -> Result:
        tenant, actor = self._staff_actor(principal)
        supervisor = REVIEWER in principal.roles
        if principal.roles.isdisjoint({REVIEWER, "analyst", SIGNING_ROLE}):
            raise PlatformError(403, "PEOPLE_WORK_DENIED", "需要研究工作區權限。")
        rows = self.research.list_for_tenant(tenant)
        with self.lock:
            now = self.clock()
            items = []
            for row in rows:
                assignment = self._work.get((tenant, row.version_id), WorkAssignment())
                if row.status in SIGNABLE and row.expires_at <= now:
                    row = replace(row, status="expired")
                if row.status not in SIGNABLE:
                    if assignment.history and (supervisor or self._participated(assignment, actor)):
                        items.append(self._work_view(tenant, row, assignment, actor, supervisor, None, now))
                    continue
                blocked = self._signing_denial(tenant, actor, row.version_id, row.instruments, None, PURPOSE, CLASSIFICATION, now)
                if supervisor or blocked is None or assignment.assignee == actor or actor in assignment.recusals:
                    items.append(self._work_view(tenant, row, assignment, actor, supervisor, blocked, now))
            return Result({"items": items, "policy": POLICY})

    def change_work(self, principal: Principal, resource: str, body: dict, expected: int | None, key: str) -> Result:
        tenant, actor = self._staff_actor(principal)
        resource = uuid(resource, "report_version_id")
        body = object_fields(body, {"action", "assignee_id", "reason", "evidence_id"}, {"assignee_id"})
        action = text(body["action"], "action", 12)
        reason = text(body["reason"], "reason")
        evidence = uuid(body["evidence_id"], "evidence_id")
        supervisor = REVIEWER in principal.roles
        if action not in {"recuse", "assign"} or (action == "assign" and not supervisor) or (
            action == "recuse" and principal.roles.isdisjoint({"analyst", SIGNING_ROLE})
        ):
            raise PlatformError(403, "PEOPLE_WORK_DENIED", "目前身分無權操作此待辦。")
        if (action == "assign") != ("assignee_id" in body):
            raise invalid("只有改派須提供承辦人")
        assignee = uuid(body["assignee_id"], "assignee_id") if action == "assign" else None
        if not self.evidence_exists(tenant, evidence):
            raise invalid("找不到本租戶的證據參照")
        # Read the owning module before taking the People lock. M07 takes its
        # repository lock before revalidating People on a verified callback.
        row = next((item for item in self.research.list_for_tenant(tenant) if item.version_id == resource), None)
        if row is None:
            raise PlatformError(404, "PEOPLE_WORK_NOT_FOUND", "找不到待辦。")

        def apply():
            now = self.clock()
            assignment = self._work.get((tenant, resource), WorkAssignment())
            cas(assignment.revision, expected)
            if row.status not in SIGNABLE or row.expires_at <= now or (action == "assign" and row.status != "ready_to_sign"):
                raise PlatformError(409, "PEOPLE_WORK_CLOSED", "待辦目前不可改派或迴避。")
            previous = assignment.assignee
            if action == "recuse":
                if previous not in {None, actor} or (previous is None and SIGNING_ROLE not in principal.roles):
                    raise PlatformError(403, "PEOPLE_WORK_DENIED", "僅可迴避本人有權處理的待辦。")
                assignment.recusals.add(actor)
                if previous == actor:
                    assignment.assignee = None
            else:
                if assignment.assignee == assignee:
                    raise PlatformError(409, "PEOPLE_WORK_ALREADY_ASSIGNED", "待辦已指派給此人。")
                blocked = self._signing_denial(tenant, assignee, resource, row.instruments, None, PURPOSE, CLASSIFICATION, now, check_assignment=False)
                if blocked:
                    raise PlatformError(409, blocked, "該承辦人目前不符合此研究待辦的授權條件。")
                assignment.assignee = assignee
            assignment.revision += 1
            assignment.history.append({"action": action, "actor_id": actor, "at": wire(now), "reason": reason,
                                       "evidence_id": evidence, "previous_assignee_id": previous,
                                       "assignee_id": assignment.assignee, "revision": assignment.revision})
            self._work[(tenant, resource)] = assignment
            blocked = self._signing_denial(tenant, actor, resource, row.instruments, None, PURPOSE, CLASSIFICATION, now)
            return Result(self._work_view(tenant, row, assignment, actor, supervisor, blocked, now), assignment.revision)

        return self._command(tenant, actor, "change_work", key, {"resource": resource, **body}, apply)

    def _validate_approval(self, change: Change, now: datetime):
        details = change.details
        if "valid_until" in details and timestamp(details["valid_until"], "valid_until") <= now:
            raise PlatformError(409, "PEOPLE_EXPIRED_BEFORE_APPROVAL", "有效期間已結束，請重提。")
        if change.kind == "delegate":
            resource = details.get("resource_id")
            roles, grantor = self._role_state(change.tenant, details["delegator_id"], now, delegate=False)
            direct = grantor.employment == "active" and (
                SIGNING_ROLE in grantor.roles or any(g.details.get("resource_id") in {None, resource}
                                                   for g in grantor.grants.values())
            )
            until = timestamp(details["valid_until"], "valid_until")
            covering_grant = any(g.details.get("resource_id") in {None, resource}
                                 and timestamp(g.details["valid_until"], "valid_until") >= until
                                 for g in grantor.grants.values())
            if SIGNING_ROLE not in roles or not direct or (SIGNING_ROLE not in grantor.roles and not covering_grant):
                raise PlatformError(409, "PEOPLE_DELEGATOR_UNAUTHORIZED", "被代理人的職權或有效期限不足。")
        if change.kind == "clear_conflict":
            original = self._changes.get((change.tenant, details["disclosure_id"]))
            if not original or original.staff_id != change.staff_id or original.kind not in SELF_REPORTS:
                raise PlatformError(404, "PEOPLE_DISCLOSURE_NOT_FOUND", "找不到同一人的原始申報。")

    def _role_state(self, tenant: str, actor: str, now: datetime, *, delegate=True, base_roles=None) -> tuple[set[str], StaffState]:
        identity = self.identities.get((tenant, actor))
        state = (StaffState(roles=set(identity.principal.roles if base_roles is None else base_roles))
                 if identity and identity.principal.enabled else StaffState(employment="unknown"))
        relevant = (change for change in self._staff_changes(tenant, actor) if change.state == "approved"
                    and self._effective_at(change) <= now)
        current = sorted(relevant, key=lambda item: (self._effective_at(item), item.decided_at, item.id))
        for change in current:
            payload = change.details
            if change.kind in {"hire", "transfer", "departure"}:
                if change.kind == "transfer" and state.employment != "active":
                    continue
                state.employment = "departed" if change.kind == "departure" else "active"
                state.roles = set(payload.get("roles", []))
                state.grants.clear()
                state.delegations.clear()
                state.qualification_managed = True
                state.reviewed_until = None
                if change.kind != "transfer":
                    state.credentials.clear()
                    state.training.clear()
            elif change.kind == "qualification":
                state.qualification_managed = True
                state.credentials[payload["credential_id"]] = timestamp(payload["valid_until"], "valid_until")
            elif change.kind == "training":
                state.training[payload["course_code"]] = timestamp(payload["valid_until"], "valid_until")
            elif change.kind == "grant":
                state.qualification_managed = True
                state.roles.discard(payload["role"])
                state.grants[change.id] = change
            elif change.kind == "delegate":
                state.qualification_managed = True
                state.delegations[change.id] = change
            elif change.kind == "revoke":
                role = payload["role"]
                state.roles.discard(role)
                state.grants = {key: item for key, item in state.grants.items() if item.details["role"] != role}
                state.delegations = {key: item for key, item in state.delegations.items() if item.details["role"] != role}
            elif change.kind == "review":
                state.reviewed_until = timestamp(payload["review_due_at"], "review_due_at")

        state.grants = {key: item for key, item in state.grants.items() if now < timestamp(item.details["valid_until"], "valid_until")}
        eligible_delegations = {}
        if delegate and state.employment == "active":
            for key, item in state.delegations.items():
                payload = item.details
                if now >= timestamp(payload["valid_until"], "valid_until"):
                    continue
                _, origin = self._role_state(tenant, payload["delegator_id"], now, delegate=False)
                if origin.employment == "active" and (
                    SIGNING_ROLE in origin.roles or any(g.details.get("resource_id") in {None, payload.get("resource_id")}
                                                       for g in origin.grants.values())
                ):
                    eligible_delegations[key] = item
        state.delegations = eligible_delegations
        expanded = state.roles | {g.details["role"] for g in (*state.grants.values(), *state.delegations.values())}
        return expanded if state.employment == "active" else set(), state

    def _signing_denial(self, tenant, actor, resource, instruments, credential_id, purpose, classification, now, *, check_assignment=True):
        if purpose != PURPOSE or classification != CLASSIFICATION:
            return "PEOPLE_SCOPE_DENIED"
        roles, state = self._role_state(tenant, actor, now)
        if state.employment != "active":
            return "PEOPLE_EMPLOYMENT_INACTIVE"
        grants = (*state.grants.values(), *state.delegations.values())
        if SIGNING_ROLE not in roles or (SIGNING_ROLE not in state.roles and not any(
            change.details.get("resource_id") in {None, resource}
            and change.details["purpose"] == purpose and change.details["classification"] == classification
            for change in grants
        )):
            return "PEOPLE_ROLE_OUT_OF_SCOPE"
        if state.reviewed_until is not None and state.reviewed_until <= now:
            return "PEOPLE_ACCESS_REVIEW_EXPIRED"
        if state.qualification_managed:
            valid = {identifier for identifier, until in state.credentials.items() if now < until}
            if not valid or (credential_id is not None and credential_id not in valid):
                return "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"
            if state.training.get(PURPOSE, now) <= now:
                return "PEOPLE_TRAINING_EXPIRED_OR_MISSING"
        events = self._staff_changes(tenant, actor)
        cleared = {change.details["disclosure_id"] for change in events if change.kind == "clear_conflict"
                   and change.state == "approved" and self._effective_at(change) <= now}
        if any(change.kind in SELF_REPORTS and change.id not in cleared and change.effective_at <= now
               and set(instruments) & set(change.details["instruments"]) for change in events):
            return "PEOPLE_INSTRUMENT_CONFLICT"
        work = self._work.get((tenant, resource))
        if work and actor in work.recusals:
            return "PEOPLE_WORK_RECUSED"
        if check_assignment and work and work.assignee is not None and work.assignee != actor:
            return "PEOPLE_WORK_ASSIGNED_ELSEWHERE"
        return None

    @staticmethod
    def _effective_at(change: Change) -> datetime:
        return max(change.effective_at, change.decided_at or change.proposed_at)

    def _work_view(
        self, tenant: str, row: ResearchWork, work: WorkAssignment, actor: str,
        supervisor: bool, blocked: str | None, now: datetime,
    ) -> dict:
        actions = []
        if supervisor and row.status == "ready_to_sign":
            actions.append("assign")
        if row.status in SIGNABLE and actor not in work.recusals and (
            work.assignee == actor or (work.assignee is None and blocked is None)
        ):
            actions.append("recuse")
        eligible = []
        if "assign" in actions:
            eligible = [
                {"staff_id": identifier, "name": person.name}
                for (owner, identifier), person in self.identities.items()
                if owner == tenant and identifier != work.assignee and not self._signing_denial(
                    tenant, identifier, row.version_id, row.instruments, None, PURPOSE, CLASSIFICATION,
                    now, check_assignment=False,
                )
            ]
        return {"tenant_id": tenant, "report_version_id": row.version_id, "title": row.title, "instruments": list(row.instruments),
                "revision": work.revision, "assignee_id": work.assignee, "state": row.status,
                "expires_at": wire(row.expires_at), "signing_block": blocked, "allowed_actions": actions, "eligible_assignees": eligible,
                "history": work.history if supervisor else [event for event in work.history if self._in_event(event, actor)]}

    @staticmethod
    def _in_event(event, actor):
        return actor in (event["actor_id"], event["assignee_id"], event["previous_assignee_id"])

    def _participated(self, work, actor):
        return work.assignee == actor or any(self._in_event(event, actor) for event in work.history)

    def _staff_summary(self, tenant: str, actor: str, now: datetime) -> dict:
        identity = self.identities.get((tenant, actor))
        if not identity:
            raise PlatformError(404, "PEOPLE_STAFF_NOT_FOUND", "找不到人員。")
        roles, state = self._role_state(tenant, actor, now)
        return {
            "staff_id": actor, "name": identity.name, "employment": state.employment,
            "roles": sorted(roles), "revision": self._staff_revisions.get((tenant, actor), 1),
            "qualification_required": state.qualification_managed, "review_due_at": wire(state.reviewed_until),
        }

    def _staff_changes(self, tenant: str, actor: str) -> list[Change]:
        return [change for change in self._changes.values() if change.tenant == tenant and change.staff_id == actor]

    def _command(self, tenant, actor, operation, key, body, apply):
        if not IDEMPOTENCY_KEY.fullmatch(key):
            raise invalid("Idempotency-Key 格式不符")
        digest = sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        index = (tenant, actor, operation, key)
        with self.lock:
            receipt = self._receipts.get(index)
            if receipt:
                if receipt[0] != digest:
                    raise PlatformError(409, "PEOPLE_IDEMPOTENCY_CONFLICT", "此重送識別碼已用於其他內容。")
                return replace(deepcopy(receipt[1]), replayed=True)
            result = deepcopy(apply())
            self._receipts[index] = (digest, result)
            return deepcopy(result)

    @staticmethod
    def _principal_key(principal: Principal) -> tuple[str, str]:
        return str(principal.tenant_id), str(principal.actor_id)

    def _staff_actor(self, principal: Principal) -> tuple[str, str]:
        key = self._principal_key(principal)
        if principal.actor_type != "human" or not principal.enabled:
            raise PlatformError(403, "PEOPLE_STAFF_REQUIRED", "此工作區只供有效人員使用。")
        return key
