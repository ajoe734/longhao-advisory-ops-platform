"""Versioned approvals, synthetic use receipts and UC-18 governance commands."""
from __future__ import annotations

import hashlib
import json
from functools import partial
from typing import Any
from uuid import UUID, uuid5

from longhao_platform.bus import HandlerSpec
from longhao_platform.types import Command, HandlerResult, PendingEvent, PlatformError, Principal, utc_now

from . import policy

MATERIAL = "compliance_material"
POLICY = "compliance_policy"
MARKETING = frozenset({"marketing"})
REVIEWER = frozenset({"compliance_reviewer"})
SUPERVISOR = frozenset({"compliance_supervisor"})
REVIEW = REVIEWER | SUPERVISOR
READERS = MARKETING | REVIEW | {"internal_auditor"}
GATE_READER = frozenset({"entitlement_service"})
SCOPE_FIELDS = ("purpose", "audience", "channel")
CREATE = "create_compliance_material"
REVISE = "revise_compliance_material"
SUBMIT = "submit_compliance_material"
DECIDE = "decide_compliance_material"
USE = "record_compliance_material_use"
PROPOSE = "propose_compliance_policy"
POLICY_DECIDE = "decide_compliance_policy"

MATERIAL_COMMANDS = {CREATE: MARKETING, REVISE: MARKETING, SUBMIT: MARKETING, DECIDE: REVIEW, USE: MARKETING}
POLICY_COMMANDS = {PROPOSE: REVIEWER, POLICY_DECIDE: SUPERVISOR}


def _at() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def _digest(data: dict[str, Any]) -> str:
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _target(rows: list[dict], body: dict) -> dict:
    revision = body["revision"]
    if revision > len(rows):
        raise PlatformError(404, "COMPLIANCE_REVISION_NOT_FOUND")
    row = rows[revision - 1]
    if row["revision_sha256"] != body["revision_sha256"]:
        raise PlatformError(409, "COMPLIANCE_REVISION_DIGEST_MISMATCH")
    return row


def _independent(actor: Principal, maker_id: str) -> None:
    if str(actor.actor_id) == maker_id:
        raise PlatformError(403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")


def _metrics(uses: list[dict]) -> list[dict]:
    by_source: dict[str, dict] = {}
    for use in uses:
        source = use["source_ref"]
        summary = by_source.setdefault(source, {
            "source_ref": source, "uses": 0, "first_used_at": use["used_at"],
            "cost_twd_cents": 0, "opportunities": 0, "conversions": 0,
        })
        summary["uses"] += 1
        summary["last_used_at"] = use["used_at"]
        for field in ("cost_twd_cents", "opportunities", "conversions"):
            summary[field] += use[field]
    for summary in by_source.values():
        opportunities, conversions = summary["opportunities"], summary["conversions"]
        summary["conversion_rate_bps"] = (10000 * conversions) // opportunities if opportunities else None
        summary["cost_per_conversion_twd_cents"] = summary["cost_twd_cents"] // conversions if conversions else None
    return list(by_source.values())


class ComplianceService:
    def __init__(self, runtime, evidence_port):
        self.runtime = runtime
        self.store = runtime.store
        self.evidence_port = evidence_port
        material_handlers = {
            CREATE: partial(self._revise, new=True), REVISE: partial(self._revise, new=False),
            SUBMIT: self._submit, DECIDE: self._decide, USE: self._use,
        }
        for name, handler in material_handlers.items():
            runtime.commands.register(HandlerSpec(f"m14.{name}", MATERIAL, "M14", MATERIAL_COMMANDS[name], handler))
        policy_handlers = {PROPOSE: self._propose, POLICY_DECIDE: self._policy_decide}
        for name, handler in policy_handlers.items():
            runtime.commands.register(HandlerSpec(f"m14.{name}", POLICY, "M14", POLICY_COMMANDS[name], handler))

    def material_view(self, state: dict, actor: Principal) -> dict:
        current = state["versions"][-1]
        actions = []
        if MARKETING & actor.roles:
            if state["created_by"] == str(actor.actor_id) and current["state"] != "submitted":
                actions.append(REVISE)
                if current["state"] == "draft":
                    actions.append(SUBMIT)
            if state["effective_revision"] is not None:
                effective = state["versions"][state["effective_revision"] - 1]
                scope = effective["service_scope"]
                if scope == "existing_services" or policy.simulated_ready(self._policy(actor), scope):
                    actions.append(USE)
        if REVIEW & actor.roles and current["state"] == "submitted" and current["created_by"] != str(actor.actor_id):
            actions.append(DECIDE)
        if SUPERVISOR & actor.roles and state["effective_revision"] is not None:
            effective = state["versions"][state["effective_revision"] - 1]
            if effective["created_by"] != str(actor.actor_id):
                actions.append("withdraw_compliance_material")
        return {**state, "allowed_actions": actions, "metrics_by_source": _metrics(state["uses"])}

    def material(self, actor: Principal, material_id: UUID) -> dict:
        row = self.store.aggregate(actor.tenant_id, MATERIAL, material_id)
        if row is None:
            raise PlatformError(404, "COMPLIANCE_MATERIAL_NOT_FOUND")
        return self.material_view(row.state, actor)

    def queue(self, actor: Principal, cursor: UUID | None, limit: int) -> dict:
        # Successful create receipts form a stable, tenant-scoped insertion index.
        created = [row.resource_id for row in self.store.audits(actor.tenant_id)
                   if row.action == f"m14.{CREATE}" and row.outcome == "success"]
        if cursor is not None and cursor not in created:
            raise PlatformError(422, "COMPLIANCE_CURSOR_INVALID")
        start = created.index(cursor) + 1 if cursor is not None else 0
        selected = created[start:start + limit]
        items = []
        for material_id in selected:
            state = self.store.aggregate(actor.tenant_id, MATERIAL, material_id).state
            latest = state["versions"][-1]
            items.append({
                "id": state["id"], "title": latest["title"], "latest_revision": latest["revision"],
                "effective_revision": state["effective_revision"], "state": latest["state"],
            })
        return {"items": items, "next_cursor": str(selected[-1]) if start + limit < len(created) else None}

    def _policy(self, actor: Principal) -> dict:
        row = self.store.aggregate(actor.tenant_id, POLICY, actor.tenant_id)
        return row.state if row else policy.baseline()

    def policy_view(self, state: dict, actor: Principal) -> dict:
        actions = []
        if REVIEWER & actor.roles:
            actions.append(PROPOSE)
        if SUPERVISOR & actor.roles and any(
            line["versions"] and line["versions"][-1]["state"] == "submitted"
            and line["versions"][-1]["created_by"] != str(actor.actor_id) for line in state["lines"]
        ):
            actions.append(POLICY_DECIDE)
        return {**state, "service_gates": self.runtime.service_capabilities.status(actor.tenant_id), "allowed_actions": actions}

    def policies(self, actor: Principal) -> dict:
        return self.policy_view(self._policy(actor), actor)

    def _material_result(self, state: dict, actor: Principal, row: dict, action: str, use_id=None) -> HandlerResult:
        event = PendingEvent("compliance.material_changed", {
            "compliance_material_id": state["id"], "revision": row["revision"],
            "revision_sha256": row["revision_sha256"], "action": action, "use_id": use_id,
        })
        return HandlerResult(state, (event,), self.material_view(state, actor), changed_fields=(action,))

    def _revise(self, state, cmd: Command, actor: Principal, *, new: bool) -> HandlerResult:
        at = _at()
        actor_id = str(actor.actor_id)
        if new:
            state = {"id": str(cmd.aggregate_id), "tenant_id": str(actor.tenant_id), "created_by": actor_id,
                     "created_at": at, "versions": [], "uses": [], "effective_revision": None}
        else:
            if actor_id != state["created_by"]:
                raise PlatformError(403, "COMPLIANCE_MATERIAL_OWNER_REQUIRED")
            latest = state["versions"][-1]
            if latest["state"] == "submitted":
                raise PlatformError(409, "COMPLIANCE_REVIEW_IN_PROGRESS")
            if latest["state"] == "draft":
                latest["state"] = "superseded"
        fields = dict(cmd.payload)
        asset, content = self.evidence_port.get(actor, fields.pop("content_asset_id"))
        if not content.strip() or len(content) > 12000:
            raise PlatformError(422, "COMPLIANCE_MATERIAL_CONTENT_INVALID")
        revision = len(state["versions"]) + 1
        row = {
            **fields, "revision": revision,
            "revision_sha256": _digest({**fields, "revision": revision, "content_sha256": asset["sha256"]}),
            "created_by": actor_id, "created_at": at, "state": "draft", "submitted_at": None,
            "effective_at": None, "content": content, "content_evidence": asset, "decisions": [],
        }
        state["versions"].append(row)
        state.update(updated_at=at, version=cmd.expected_version + 1)
        return self._material_result(state, actor, row, "create" if new else "revise")

    def _submit(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        if str(actor.actor_id) != state["created_by"]:
            raise PlatformError(403, "COMPLIANCE_MATERIAL_OWNER_REQUIRED")
        row = _target(state["versions"], cmd.payload)
        if row is not state["versions"][-1] or row["state"] != "draft":
            raise PlatformError(409, "COMPLIANCE_DRAFT_REQUIRED")
        at = _at()
        row.update(state="submitted", submitted_at=at)
        state.update(updated_at=at, version=cmd.expected_version + 1)
        return self._material_result(state, actor, row, "submit")

    def _decision_evidence(self, cmd: Command, actor: Principal, at: str) -> dict:
        evidence, _ = self.evidence_port.get(actor, cmd.payload["evidence_asset_id"])
        return {"decision": cmd.payload["decision"], "actor_id": str(actor.actor_id), "at": at,
                "reason": cmd.payload["reason"], "evidence": evidence}

    def _decide(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        row = _target(state["versions"], cmd.payload)
        _independent(actor, row["created_by"])
        decision = cmd.payload["decision"]
        at = _at()
        if decision == "withdraw":
            self.runtime.require_roles(actor, SUPERVISOR)
            if row["revision"] != state["effective_revision"]:
                raise PlatformError(409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
            row["state"] = "withdrawn"
            state["effective_revision"] = None
        elif row is not state["versions"][-1] or row["state"] != "submitted":
            raise PlatformError(409, "COMPLIANCE_SUBMITTED_VERSION_REQUIRED")
        elif decision == "return":
            row["state"] = "returned"
        else:
            current = state["effective_revision"]
            if current is not None:
                state["versions"][current - 1]["state"] = "superseded"
            row.update(state="approved", effective_at=at)
            state["effective_revision"] = row["revision"]
        row["decisions"].append(self._decision_evidence(cmd, actor, at))
        state.update(updated_at=at, version=cmd.expected_version + 1)
        return self._material_result(state, actor, row, decision)

    def _use(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        body = cmd.payload
        row = _target(state["versions"], body)
        if row["revision"] != state["effective_revision"] or row["state"] != "approved":
            raise PlatformError(409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
        if any(body[field] != row[field] for field in SCOPE_FIELDS):
            raise PlatformError(422, "COMPLIANCE_USE_OUTSIDE_APPROVED_SCOPE")
        scope = row["service_scope"]
        policy_versions = policy.effective_references(self._policy(actor), scope)
        if scope != "existing_services" and len(policy_versions) != len(policy.DOCUMENTS):
            raise PlatformError(409, "COMPLIANCE_POLICY_REVIEW_REQUIRED")
        if body["conversions"] > body["opportunities"]:
            raise PlatformError(422, "COMPLIANCE_CONVERSION_COUNT_INVALID")
        evidence, _ = self.evidence_port.get(actor, body["evidence_asset_id"])
        approval = row["decisions"][-1]["evidence"]
        if evidence["sha256"] in {row["content_evidence"]["sha256"], approval["sha256"]} or any(
            event["evidence"]["asset_id"] == evidence["asset_id"]
            or event["evidence"]["sha256"] == evidence["sha256"] for event in state["uses"]
        ):
            raise PlatformError(409, "COMPLIANCE_USE_EVIDENCE_REUSED")
        at = _at()
        use = {key: value for key, value in body.items() if key != "evidence_asset_id"}
        use.update(
            id=str(uuid5(cmd.aggregate_id, f"synthetic-use:{evidence['asset_id']}")),
            source_ref=row["source_ref"], evidence=evidence, approval_evidence=approval, policy_versions=policy_versions,
            used_at=at, actor_id=str(actor.actor_id), mode="synthetic",
        )
        state["uses"].append(use)
        state.update(updated_at=at, version=cmd.expected_version + 1)
        return self._material_result(state, actor, row, "use", use["id"])

    def _policy_result(self, state: dict, cmd: Command, actor: Principal, row: dict, action: str) -> HandlerResult:
        # Public CAS starts at 1 for the pre-existing, immutable TBD baseline.
        state["version"] = cmd.expected_version + 2
        payload = {field: row[field] for field in ("service_scope", "document", "revision", "revision_sha256")}
        event = PendingEvent("compliance.policy_changed", {
            **payload, "compliance_policy_id": str(cmd.aggregate_id), "action": action, "company_status": "TBD",
        })
        return HandlerResult(state, (event,), self.policy_view(state, actor), changed_fields=(action,))

    @staticmethod
    def _policy_line(state: dict, body: dict) -> dict:
        return next(line for line in state["lines"] if line["service_scope"] == body["service_scope"]
                    and line["document"] == body["document"])

    def _propose(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        state = state if state is not None else policy.baseline()
        body = dict(cmd.payload)
        line = self._policy_line(state, body)
        versions = line["versions"]
        if versions and versions[-1]["state"] == "submitted":
            raise PlatformError(409, "COMPLIANCE_REVIEW_IN_PROGRESS")
        document, _ = self.evidence_port.get(actor, body.pop("document_asset_id"))
        training, _ = self.evidence_port.get(actor, body.pop("training_asset_id"))
        filing_id = body.pop("filing_receipt_asset_id")
        filing = self.evidence_port.get(actor, filing_id)[0] if filing_id else None
        revision = len(versions) + 1
        material = {
            **body, "revision": revision, "document_evidence": document,
            "training_evidence": training, "filing_receipt": filing,
        }
        row = {**material, "revision_sha256": _digest(material), "state": "submitted", "decision": None,
               "created_at": _at(), "created_by": str(actor.actor_id), "effective_at": None}
        versions.append(row)
        return self._policy_result(state, cmd, actor, row, "propose")

    def _policy_decide(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        if state is None:
            raise PlatformError(404, "COMPLIANCE_REVISION_NOT_FOUND")
        versions = self._policy_line(state, cmd.payload)["versions"]
        row = _target(versions, cmd.payload)
        _independent(actor, row["created_by"])
        if row is not versions[-1] or row["state"] != "submitted":
            raise PlatformError(409, "COMPLIANCE_SUBMITTED_VERSION_REQUIRED")
        decision = cmd.payload["decision"]
        at = _at()
        row["decision"] = self._decision_evidence(cmd, actor, at)
        if decision == "approve":
            for previous in versions[:-1]:
                if previous["state"] == "approved":
                    previous["state"] = "superseded"
            row.update(state="approved", effective_at=at)
        else:
            row["state"] = "returned"
        return self._policy_result(state, cmd, actor, row, decision)
