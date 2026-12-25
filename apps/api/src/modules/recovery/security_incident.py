"""UC-21-D synthetic incident evidence. Completion is derived, never a command."""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID, uuid4

from longhao_platform.bus import CommandBus, HandlerSpec
from longhao_platform.types import (
    AggregateRecord, Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal, utc_now,
)

from .cases import inventory, visible
from .security_incident_ports import (
    Evidence, Impact, IncidentAccess, IncidentEvidence, IncidentReceipts, Notice, Receipt,
)


AGGREGATE = "security_incident"
COMMAND = "m14.security_incident"
EVENT = "operations.security_incident_changed"  # Local proposal only.
_FIELDS = {
    "assess": {"action", "digest"}, "contain": {"action"}, "preserve": {"action"},
    "approve": {"action", "digest"}, "verify": {"action"}, "lookup": {"action", "operation_id"},
}
_WORKBENCH_ACTIONS = tuple(sorted((*_FIELDS, "investigation", "notice")))
_OUTCOMES = {
    "contain": ("contained",), "preserve": ("preserved",), "approve": ("approved",),
    "verify": ("passed", "failed"),
}


def _hash(value: str) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _check_version(row: AggregateRecord | None, expected: int) -> None:
    if (row.version if row else 0) != expected:
        raise PlatformError(412, "STALE_AGGREGATE_VERSION")


def _action(command: Command) -> str:
    fields = command.payload
    action = fields.get("action")
    if (command.name != COMMAND or command.aggregate_type != AGGREGATE
            or not isinstance(command.aggregate_id, UUID) or type(command.expected_version) is not int
            or not isinstance(command.idempotency_key, str) or not isinstance(command.correlation_id, UUID)
            or not isinstance(action, str) or action not in _FIELDS or fields.keys() != _FIELDS[action]
            or ("digest" in fields and not _hash(fields["digest"]))
            or ("operation_id" in fields and not isinstance(fields["operation_id"], str))):
        raise PlatformError(422, "INCIDENT_INPUT_INVALID")
    return action


def _aware(value: datetime) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def _codes(items: tuple[str, ...]) -> bool:
    return (isinstance(items, tuple) and all(isinstance(x, str) and x and x == x.strip() for x in items)
            and len(set(items)) == len(items))


def _validate(facts: Impact) -> None:
    notices = facts.notices
    if (type(facts.revision) is not int or facts.revision < 1
            or facts.origin not in ("monitor", "staff", "vendor")
            or not _aware(facts.detected_at) or facts.detected_at > utc_now()
            or not isinstance(facts.investigation_id, UUID) or not isinstance(facts.owner_id, UUID)
            or not isinstance(facts.severity, str) or not facts.severity.strip()
            or any(not _codes(items) for items in (facts.systems, facts.data_classes, facts.groups, facts.unresolved))
            or not set(facts.unresolved) <= {"systems", "data_classes", "groups"}
            or (facts.policy_version is not None and not _codes((facts.policy_version,)))
            or (facts.repair_sha256 is not None and not _hash(facts.repair_sha256))):
        raise PlatformError(409, "INCIDENT_MATERIAL_INVALID")
    if notices is not None and (
            not isinstance(notices, tuple)
            or any(not isinstance(n, Notice) or not isinstance(n.operation_id, UUID)
                   or not isinstance(n.audience_id, UUID) or not _hash(n.content_sha256)
                   or (n.due_at is not None and not _aware(n.due_at)) for n in notices)
            or len({n.operation_id for n in notices}) != len(notices)):
        raise PlatformError(409, "INCIDENT_NOTICES_INVALID")


def _last(revision: dict, action: str, operation: str | None = None) -> dict | None:
    return next((item for item in reversed(revision["history"])
                 if item["action"] == action and item.get("operation_id") == operation), None)


def _assess(revisions: list[dict], facts: Impact, actor: Principal) -> dict:
    if revisions and facts.revision <= revisions[-1]["material"]["revision"]:
        raise PlatformError(412, "INCIDENT_REVISION_CONFLICT")
    revision = {"material": facts.material(), "digest": facts.digest, "maker": str(actor.actor_id), "history": []}
    revisions.append(revision)
    return revision


def _ready(revisions: list[dict], facts: Impact, actor: Principal) -> None:
    revision = revisions[-1]
    if facts.unresolved:
        raise PlatformError(409, "INCIDENT_IMPACT_UNKNOWN")
    if not _last(revision, "contain") or not _last(revision, "preserve"):
        raise PlatformError(409, "INCIDENT_CONTROLS_REQUIRED")
    if (facts.policy_version is None or facts.repair_sha256 is None or facts.notices is None
            or any(n.due_at is None for n in facts.notices)):
        raise PlatformError(409, "INCIDENT_PLAN_PENDING")
    if str(actor.actor_id) == revision["maker"]:
        raise PlatformError(403, "INCIDENT_INDEPENDENT_APPROVAL_REQUIRED")
    # Do not reassign a previously approved original to a different package.
    used = {n["operation_id"] for r in revisions[:-1] if _last(r, "approve") for n in r["material"]["notices"]}
    if any(str(n.operation_id) in used for n in facts.notices or ()):
        raise PlatformError(409, "INCIDENT_OPERATION_REUSED")


def _verifiable(revisions: list[dict], actor: Principal) -> None:
    # A wider scope adds a revision. It does not release whoever contained an earlier one.
    contained = {item["actor_id"] for r in revisions for item in r["history"] if item["action"] == "contain"}
    if str(actor.actor_id) in contained:
        raise PlatformError(403, "INCIDENT_INDEPENDENT_VERIFICATION_REQUIRED")


def _evidence(proof: Evidence | None, facts: Impact, action: str, version: int, actor_id: UUID,
              earliest: str, approval_id: UUID | None = None) -> dict:
    if (not isinstance(proof, Evidence) or proof.synthetic is not True or proof.verified is not True
            or (proof.tenant_id, proof.incident_id) != (facts.tenant_id, facts.incident_id)
            or type(proof.expected_version) is not int or proof.expected_version != version
            or proof.digest != facts.digest or proof.actor_id != actor_id or proof.action != action
            or proof.approval_id != approval_id or proof.outcome not in _OUTCOMES[action]
            or not isinstance(proof.evidence_id, UUID) or not _aware(proof.observed_at)
            or not datetime.fromisoformat(earliest) <= proof.observed_at <= utc_now()):
        raise PlatformError(409, "INCIDENT_EVIDENCE_INVALID")
    return {"evidence_id": str(proof.evidence_id), "outcome": proof.outcome,
            "observed_at": proof.observed_at.astimezone(timezone.utc).isoformat()}


def _notice(facts: Impact, operation: str) -> Notice:
    notice = next((n for n in facts.notices or () if str(n.operation_id) == operation), None)
    if notice is None:
        raise PlatformError(409, "INCIDENT_OPERATION_MISMATCH")
    return notice


def _observe(receipt: Receipt | None, facts: Impact, notice: Notice, revision: dict, approval: dict) -> dict:
    operation = str(notice.operation_id)
    if receipt is None:
        return {"operation_id": operation, "outcome": "unknown"}
    last = next((x for x in reversed(revision["history"])
                 if x.get("operation_id") == operation and "observed_at" in x), None)
    earliest = datetime.fromisoformat((last or approval)["observed_at"])
    if (not isinstance(receipt, Receipt) or receipt.synthetic is not True or receipt.verified is not True
            or (receipt.tenant_id, receipt.incident_id) != (facts.tenant_id, facts.incident_id)
            or receipt.approval_id != UUID(approval["evidence_id"]) or receipt.digest != facts.digest
            or (receipt.operation_id, receipt.audience_id, receipt.content_sha256)
            != (notice.operation_id, notice.audience_id, notice.content_sha256)
            or receipt.outcome not in ("pending", "unknown", "sent", "failed", "returned", "delivered")
            or not isinstance(receipt.evidence_id, UUID) or not _aware(receipt.observed_at)
            or not earliest <= receipt.observed_at <= utc_now()
            or (last and earliest == receipt.observed_at and last["outcome"] != receipt.outcome)):
        raise PlatformError(409, "INCIDENT_RECEIPT_INVALID")
    return {"operation_id": operation, "outcome": receipt.outcome, "evidence_id": str(receipt.evidence_id),
            "observed_at": receipt.observed_at.astimezone(timezone.utc).isoformat()}


def _axes(facts: Impact, revisions: list[dict], approved: bool) -> dict:
    revision = revisions[-1] if revisions else None
    current = revision is not None and revision["digest"] == facts.digest
    stale = revision is not None and (not current or (_last(revision, "approve") and not approved))
    deadline = "pending_approval"
    repair, notification = "unverified", "pending_approval"
    if approved:
        deadline = "specified" if facts.notices else "not_required"
        repair = (_last(revision, "verify") or {}).get("outcome", "unverified")
        results = {(_last(revision, "lookup", str(n.operation_id)) or {}).get("outcome", "unknown")
                   for n in facts.notices}
        notification = next(iter(results), "not_required") if len(results) <= 1 else "partial"
    contained = current and bool(_last(revision, "contain"))
    # An earlier scope stays contained when the case grows. Only the new part still needs work.
    earlier = any(_last(item, "contain") for item in revisions)
    return {
        "impact": "known" if current and not facts.unresolved else "unknown",
        "contained": contained,
        "containment": "current" if contained else "earlier_scope" if earlier else "none",
        "preserved": current and bool(_last(revision, "preserve")),
        "approval": "stale" if stale else "approved" if approved else "pending",
        "deadline": deadline, "repair": repair, "notification": notification,
        "complete": approved and repair == "passed" and notification in ("delivered", "not_required"),
    }


class SecurityIncidents:
    """Single authorized gateway. Evidence, approvals and receipts are read locally."""

    def __init__(self, bus: CommandBus, source: IncidentEvidence, receipts: IncidentReceipts,
                 *, access: IncidentAccess | None = None):
        self.bus = bus
        self.source = source
        self.receipts = receipts
        self.access = access
        # Like VendorGovernance, seal the bus entry against pre-handler receipt
        # replay. This per-instance value is never a login role or a grant.
        self._dispatch = str(uuid4())
        bus.register(HandlerSpec(COMMAND, AGGREGATE, "M14", frozenset({self._dispatch}), self._handle))

    def _allowed(self, actor: Principal, uid: UUID, action: str) -> bool:
        if (actor.enabled is not True or actor.actor_type != "human" or not actor.roles
                or not all(isinstance(x, UUID) for x in (actor.actor_id, actor.tenant_id, uid))
                or self.access is None):
            return False
        try:
            return self.access.allowed(actor, uid, action) is True
        except Exception:
            # Never forward access-provider details or treat a failed check as a grant.
            return False

    def _authorize(self, actor: Principal, uid: UUID, action: str) -> None:
        if not self._allowed(actor, uid, action):
            raise PlatformError(403, "INCIDENT_ACCESS_DENIED")

    def _facts(self, actor: Principal, uid: UUID, action: str) -> Impact:
        self._authorize(actor, uid, action)
        facts = self.source.impact(actor.tenant_id, uid)
        self._authorize(actor, uid, action)
        if not isinstance(facts, Impact) or (facts.tenant_id, facts.incident_id) != (actor.tenant_id, uid):
            raise PlatformError(404, "INCIDENT_NOT_FOUND")
        if facts.synthetic is not True:
            raise PlatformError(403, "INCIDENT_SYNTHETIC_ONLY")
        _validate(facts)
        return facts

    @staticmethod
    def _identity(facts: Impact, state: dict) -> None:
        original = state["revisions"][0]["material"]
        if (facts.origin, facts.detected_at) != (original["origin"], datetime.fromisoformat(original["detected_at"])):
            raise PlatformError(404, "INCIDENT_NOT_FOUND")

    def _preflight(self, actor: Principal, uid: UUID, action: str) -> None:
        facts = self._facts(actor, uid, action)
        row = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
        self._authorize(actor, uid, action)
        if row:
            self._identity(facts, row.state)

    def execute(self, command: Command, actor: Principal) -> CommandResult:
        command = replace(command, payload=dict(command.payload))
        action = _action(command)
        try:
            self._preflight(actor, command.aggregate_id, action)
            result = self.bus.execute(command, replace(actor, roles=actor.roles | {self._dispatch}))
            if result.replayed:
                self._preflight(actor, command.aggregate_id, action)
            return result  # Only a historical action receipt, never current eligibility.
        except PlatformError as exc:
            if exc.status == 403:
                self.bus.store.record_denial(command, actor, exc.code)
            raise

    def _live(self, facts: Impact, revision: dict, approval: dict) -> bool:
        version = approval["version"] - 1
        proof = self.source.evidence(facts.tenant_id, facts.incident_id, "approve", version)
        if proof is None:
            return False
        expected = _evidence(proof, facts, "approve", version, UUID(approval["actor_id"]),
                             revision["history"][0]["at"])
        return all(approval[k] == value for k, value in expected.items())

    def _check_material(self, actor: Principal, action: str, facts: Impact) -> None:
        if self._facts(actor, facts.incident_id, action) != facts:
            raise PlatformError(412, "INCIDENT_MATERIAL_CHANGED")

    def _recheck(self, actor: Principal, action: str, facts: Impact, revision: dict | None) -> bool:
        """Check material on both sides of the final decision read, including read-only use."""
        self._check_material(actor, action, facts)
        approval = _last(revision, "approve") if revision else None
        if not approval:
            return False
        live = self._live(facts, revision, approval)
        self._check_material(actor, action, facts)
        return live

    def _record(self, revisions: list[dict], facts: Impact, actor: Principal, command: Command,
                action: str) -> tuple[dict, dict]:
        if action == "assess":
            return _assess(revisions, facts, actor), {}
        if not revisions:
            raise PlatformError(404, "INCIDENT_NOT_FOUND")
        revision = revisions[-1]
        if revision["digest"] != facts.digest:
            raise PlatformError(412, "INCIDENT_MATERIAL_CHANGED")
        approval = _last(revision, "approve")
        if action in ("verify", "lookup"):
            if not approval or not self._live(facts, revision, approval):
                raise PlatformError(409, "INCIDENT_APPROVAL_REQUIRED")
            self._authorize(actor, facts.incident_id, action)
            if action == "verify":
                _verifiable(revisions, actor)
        elif approval or _last(revision, action):
            raise PlatformError(409, "INCIDENT_ALREADY_RECORDED")
        elif action == "approve":
            _ready(revisions, facts, actor)

        if action == "lookup":
            notice = _notice(facts, command.payload["operation_id"])
            try:
                receipt = self.receipts.lookup(facts.tenant_id, facts.incident_id, notice.operation_id)
            except TimeoutError:
                receipt = None
            details = _observe(receipt, facts, notice, revision, approval)
        else:
            version = command.expected_version
            proof = self.source.evidence(facts.tenant_id, facts.incident_id, action, version)
            details = _evidence(proof, facts, action, version, actor.actor_id, revision["history"][-1]["at"],
                                UUID(approval["evidence_id"]) if approval else None)
        if "evidence_id" in details:
            for prior in (item for r in revisions for item in r["history"]):
                if prior.get("evidence_id") == details["evidence_id"]:
                    # Repeated checks may observe the very same immutable receipt.
                    if action != "lookup" or any(prior.get(k) != v for k, v in details.items()):
                        raise PlatformError(409, "INCIDENT_EVIDENCE_REUSED")
        return revision, details

    def _handle(self, state: dict | None, command: Command, scoped: Principal) -> HandlerResult:
        actor = replace(scoped, roles=scoped.roles - {self._dispatch})
        action = _action(command)
        facts = self._facts(actor, command.aggregate_id, action)
        if "digest" in command.payload and command.payload["digest"] != facts.digest:
            raise PlatformError(412, "INCIDENT_MATERIAL_CHANGED")
        if state is None:
            state = {"revisions": []}
        else:
            self._identity(facts, state)
        revision, details = self._record(state["revisions"], facts, actor, command, action)
        revision["history"].append({
            **details, "action": action, "actor_id": str(actor.actor_id), "at": utc_now().isoformat(),
            "correlation_id": str(command.correlation_id), "version": command.expected_version + 1,
        })
        approved = self._recheck(actor, action, facts, revision)
        if action in ("approve", "verify", "lookup") and not approved:
            raise PlatformError(409, "INCIDENT_APPROVAL_REQUIRED")
        self._authorize(actor, command.aggregate_id, action)
        summary = {"action": action}
        return HandlerResult(state, (PendingEvent(EVENT, summary),), summary, changed_fields=(action,))

    def _read(self, actor: Principal, uid: UUID, action: str) -> tuple[dict, Impact, list[dict]]:
        facts = self._facts(actor, uid, action)
        row = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
        self._authorize(actor, uid, action)
        if row:
            self._identity(facts, row.state)
        version = row.version if row else 0
        revisions = row.state["revisions"] if row else []
        revision = revisions[-1] if revisions else None
        approval = _last(revision, "approve") if revision and revision["digest"] == facts.digest else None
        live = approval and self._live(facts, revision, approval)
        # Restricted reads have their own authority and never probe other actions.
        grants = []
        if action == "view":
            grants = [name for name in _WORKBENCH_ACTIONS if self._allowed(actor, uid, name)]
        approved = self._recheck(actor, action, facts, revision if live else None)
        # The store read can block. Reauthorize before releasing any case data.
        latest = self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid)
        self._authorize(actor, uid, action)
        _check_version(latest, version)
        summary = {"version": version, **_axes(facts, revisions, approved)}
        if action == "view":
            if grants:
                # A grant can disappear during either the evidence or the case read.
                grants = [name for name in grants if self._allowed(actor, uid, name)]
                self._check_material(actor, action, facts)
            # A command can commit while the projection checks are in flight.
            _check_version(self.bus.store.aggregate(actor.tenant_id, AGGREGATE, uid), version)
            summary["allowed_actions"] = grants
        return summary, facts, revisions

    def view(self, actor: Principal, uid: UUID) -> dict:
        summary, _, _ = self._read(actor, uid, "view")
        return summary

    def list(self, actor: Principal) -> dict:
        def row(uid: UUID) -> dict:
            summary, facts, _ = self._read(actor, uid, "view")
            return {"incident_id": str(uid), "origin": facts.origin, "severity": facts.severity,
                    "detected_at": facts.detected_at.astimezone(timezone.utc).isoformat(), **summary}

        result = visible(inventory(self.source, "incidents", actor.tenant_id), row, "INCIDENT_ACCESS_DENIED")
        result["items"].sort(key=lambda item: item["detected_at"], reverse=True)
        return result

    def investigation(self, actor: Principal, uid: UUID) -> dict:
        summary, facts, revisions = self._read(actor, uid, "investigation")
        return {**summary, "material": facts.material(), "digest": facts.digest, "revisions": revisions}

    def approved_notice(self, actor: Principal, uid: UUID, operation: UUID) -> dict:
        """Only the safe package reference for reconciliation, with no dispatch capability."""
        summary, facts, _ = self._read(actor, uid, "notice")
        if summary["approval"] != "approved":
            raise PlatformError(409, "INCIDENT_APPROVAL_REQUIRED")
        return {"content_sha256": _notice(facts, str(operation)).content_sha256}
