"""Versioned approvals, synthetic use receipts and UC-18 governance commands."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from datetime import datetime, timedelta
from functools import lru_cache, partial
from typing import Any, Mapping
from uuid import UUID, uuid5

import yaml
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.bus import HandlerSpec
from longhao_platform.contracts import ROOT
from longhao_platform.store import IDEMPOTENCY_PATTERN, command_fingerprint
from longhao_platform.types import (
    AggregateRecord, Command, CommandResult, HandlerResult, PendingEvent, PlatformError, Principal, utc_now,
)

from . import policy, usage_review
from .handoffs import HandoffPort, enrich_review
from .repository import repository_for
from .usage_review import approval_period, declared_period

MATERIAL = "compliance_material"
POLICY = "compliance_policy"
MARKETING = frozenset({"marketing"})
REVIEWER = frozenset({"compliance_reviewer"})
SUPERVISOR = frozenset({"compliance_supervisor"})
REVIEW = REVIEWER | SUPERVISOR
READERS = MARKETING | REVIEW | {"internal_auditor"}
# Roles named as responsible on a policy line. Each may prepare only its own document.
POLICY_OWNERS = frozenset(role for _source, _gap, role in policy.DOCUMENTS.values())
POLICY_READERS = READERS | POLICY_OWNERS
GATE_READER = frozenset({"entitlement_service"})
SCOPE_FIELDS = ("purpose", "audience", "channel")
TAIPEI = timedelta(hours=8)
CREATE = "create_compliance_material"
REVISE = "revise_compliance_material"
SUBMIT = "submit_compliance_material"
DECIDE = "decide_compliance_material"
USE = "record_compliance_material_use"
PROPOSE = "propose_compliance_policy"
POLICY_DECIDE = "decide_compliance_policy"
SUPPLEMENT = "supplement_compliance_policy"
ACTIVATE = "activate_compliance_policy"

MATERIAL_COMMANDS = {CREATE: MARKETING, REVISE: MARKETING, SUBMIT: MARKETING, DECIDE: REVIEW, USE: MARKETING}
POLICY_COMMANDS = {
    PROPOSE: REVIEWER | POLICY_OWNERS, POLICY_DECIDE: SUPERVISOR, SUPPLEMENT: REVIEWER | POLICY_OWNERS, ACTIVATE: REVIEW,
}
STOP_USE = MARKETING | REVIEW
# These answer with the usage review instead of the material.
USAGE_COMMANDS = {
    usage_review.TAKEDOWN: STOP_USE, usage_review.RECHECK: STOP_USE, usage_review.CHECK: STOP_USE,
    usage_review.VERIFY: REVIEW, usage_review.ESCALATE: REVIEW, usage_review.FILE: REVIEW,
    usage_review.CONFIRM: REVIEW, usage_review.CLOSE: REVIEW,
}
ALL_COMMANDS = {**MATERIAL_COMMANDS, **USAGE_COMMANDS, **POLICY_COMMANDS}
COMMAND_ACTORS = MARKETING | REVIEW | POLICY_OWNERS

_COMMAND_SCHEMAS = {
    CREATE: "ComplianceMaterialDraft",
    REVISE: "ComplianceMaterialDraft",
    SUBMIT: "ComplianceMaterialTarget",
    DECIDE: "ComplianceMaterialDecision",
    USE: "ComplianceMaterialUseRequest",
    PROPOSE: "CompliancePolicyProposal",
    POLICY_DECIDE: "CompliancePolicyDecision",
    SUPPLEMENT: "CompliancePolicySupplement",
    ACTIVATE: "CompliancePolicyActivation",
    usage_review.TAKEDOWN: "ComplianceUsageTakedownRequest",
    usage_review.RECHECK: "ComplianceUsageTakedownTarget",
    usage_review.VERIFY: "ComplianceUsageTakedownVerification",
    usage_review.ESCALATE: "ComplianceUsageEscalation",
    usage_review.FILE: "ComplianceUsageFilingRequest",
    usage_review.CHECK: "ComplianceUsageCheckRequest",
    usage_review.CONFIRM: "ComplianceUsageConfirmationRequest",
    usage_review.CLOSE: "ComplianceUsageClosure",
}
# Added after the first contract. A revision keeps exactly the ones it was sent with,
# so the digest of every earlier revision stays reproducible.
MATERIAL_OPTIONAL = ("claims", "disclosure", "valid_from", "valid_until")
POLICY_OPTIONAL = ("change_source", "applies", "impacts", "transition", "effective_from")


def response_status(command_name: str) -> int:
    return 201 if command_name.removeprefix("m14.") in (CREATE, REVISE, USE, PROPOSE) else 200


@lru_cache(maxsize=1)
def _components() -> dict:
    return yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))["components"]


@lru_cache
def _validator(schema_name: str) -> Draft202012Validator:
    return Draft202012Validator(
        {"$ref": f"#/components/schemas/{schema_name}", "components": _components()},
        format_checker=FormatChecker(),
    )


def command_payload(name: str, value: object) -> dict:
    # The receipt fingerprint covers the command after validation and trimming.
    error = next(_validator(_COMMAND_SCHEMAS[name]).iter_errors(value), None)
    if error is not None:
        field = ".".join(map(str, error.absolute_path)) or "$"
        raise PlatformError(422, "COMPLIANCE_INVALID_REQUEST", f"欄位 {field} 未符合契約。")
    return _trimmed(value)


def _trimmed(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise PlatformError(422, "COMPLIANCE_REQUIRED_TEXT")
        return text
    if isinstance(value, Mapping):
        return {key: _trimmed(item) for key, item in value.items()}
    return [_trimmed(item) for item in value] if isinstance(value, list) else value


def _valid_period(fields: Mapping) -> None:
    start, end = fields.get("valid_from"), fields.get("valid_until")
    if (start is None) != (end is None) or (
            start is not None and usage_review.instant(start) >= usage_review.instant(end)):
        raise PlatformError(422, "COMPLIANCE_VALIDITY_PERIOD_INVALID")


def _claims_complete(claims: list[dict]) -> None:
    if any((claim["kind"] == "performance") != (claim["performance_basis"] is not None) for claim in claims):
        raise PlatformError(422, "COMPLIANCE_CLAIM_BASIS_INVALID", "績效宣稱須註明 pool、模型或客戶實績，其他宣稱不得註明。")


def claim_gaps(versions: list[dict], row: Mapping) -> list[dict]:
    """Named claims that cannot be approved. Rewording a pool result does not make it a customer's."""
    other = {claim["source_ref"] for item in versions if item["revision"] <= row["revision"]
             for claim in item.get("claims", ()) if claim["performance_basis"] in ("pool", "model")}
    gaps = []
    for index, claim in enumerate(row.get("claims", ())):
        if claim["source_ref"] is None:
            gaps.append({"claim_index": index, "code": "source_missing"})
        elif claim["performance_basis"] == "customer_actual" and claim["source_ref"] in other:
            gaps.append({"claim_index": index, "code": "performance_basis_changed"})
    return gaps


def _at() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def _digest(data: dict[str, Any]) -> str:
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _matches_appended_revision(
    op: str, payload: dict, actor_id: str, current: list, historical: list,
) -> bool:
    # _revise and _propose append one row. Other commands advance the aggregate
    # version without changing the revision count of this material/document.
    revision = len(historical)
    if not 1 <= revision <= len(current) or (op == CREATE and revision != 1) or (op == REVISE and revision < 2):
        return False
    original = historical[-1]
    present = current[revision - 1]
    for row in (original, present):
        if (
            not isinstance(row, Mapping)
            or type(row.get("revision")) is not int
            or row["revision"] != revision
            or row.get("created_by") != actor_id
        ):
            return False
    if original.get("state") != ("submitted" if op == PROPOSE else "draft"):
        return False
    return _matches_frozen_revision(original, present, is_policy=op == PROPOSE, draft=payload)


def _recorded_at(value: Any) -> bool:
    """Accept the UTC timestamps written by _at, including whole seconds."""
    if not isinstance(value, str) or not value.endswith("Z"):
        return False
    try:
        return datetime.fromisoformat(value).isoformat().replace("+00:00", "Z") == value
    except ValueError:
        return False


def _valid_digest(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _matches_asset(evidence: Any, asset_id: Any) -> bool:
    if not isinstance(evidence, Mapping) or not isinstance(asset_id, str):
        return False
    try:
        canonical_id = str(UUID(asset_id))
    except ValueError:
        return False
    return (
        evidence.get("asset_id") == canonical_id
        and _valid_digest(evidence.get("sha256"))
        and isinstance(evidence.get("label"), str)
        and 1 <= len(evidence["label"]) <= 160
    )


def _matches_frozen_revision(
    original: Mapping, present: Mapping, *, is_policy: bool, draft: Mapping | None = None,
) -> bool:
    """Compare the immutable inputs of _revise or _propose and verify their digest."""
    if is_policy:
        names = ("service_scope", "document", "change_summary", "applicability", "system_impact", "filing_note")
        assets = {
            "document_asset_id": "document_evidence",
            "training_asset_id": "training_evidence",
            "filing_receipt_asset_id": "filing_receipt",
        }
    else:
        names = ("title", *SCOPE_FIELDS, "service_scope", "source_ref")
        assets = {"content_asset_id": "content_evidence"}

    optional = POLICY_OPTIONAL if is_policy else MATERIAL_OPTIONAL
    if any((name in original) != (name in present) for name in optional):
        return False
    names += tuple(name for name in optional if name in original)

    # Appending commands also bind the draft and asset IDs. Later commands
    # supply only the target revision and digest, checked by matches_object.
    try:
        fields = {name: original[name] for name in names}
        if draft is not None and {key: value for key, value in draft.items() if key not in assets} != fields:
            return False
        fields["revision"] = original["revision"]
        for key, name in assets.items():
            evidence = original[name]
            if evidence is None and name in policy.PREREQUISITES:
                if draft is not None and draft[key] is not None:
                    return False
            else:
                if not isinstance(evidence, Mapping) or evidence.keys() != {"asset_id", "sha256", "label"}:
                    return False
                asset_id = draft[key] if draft is not None else evidence["asset_id"]
                if not _matches_asset(evidence, asset_id):
                    return False
            fields[name] = evidence

        if not _recorded_at(original["created_at"]) or original["created_at"] != present["created_at"]:
            return False
        if any(present[key] != value for key, value in fields.items()):
            return False
        if not is_policy:
            # Material hashes include the content digest, not the asset ID or label.
            content = original["content"]
            if (
                not isinstance(content, str) or not content.strip()
                or len(content) > 12000 or present["content"] != content
            ):
                return False
            fields["content_sha256"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
            if fields.pop("content_evidence")["sha256"] != fields["content_sha256"]:
                return False
        return original["revision_sha256"] == present["revision_sha256"] == _digest(fields)
    except (KeyError, TypeError, ValueError):
        return False


def _matches_decision(
    op: str, body: dict, actor_id: str, response: Mapping, original: Mapping, present: Mapping,
) -> bool:
    decision = body.get("decision")
    outcome = {"approve": ("approved",), "return": ("returned",), "withdraw": ("withdrawn",)}
    if op == POLICY_DECIDE:
        # An approval waiting for its prerequisites has no effective time yet.
        outcome["approve"] = ("approved", "pending_effective", "not_applicable")
    if not isinstance(decision, str) or original.get("state") not in outcome.get(decision, ()):
        return False
    if op == POLICY_DECIDE:
        if decision == "withdraw" or any(
            row.get(field) != body[field] for row in (original, present) for field in ("service_scope", "document")
        ):
            return False
        entry = original.get("decision")
        current = present.get("decision")
    else:
        # A withdrawal appends to the approval. The last historical decision
        # must still occupy its original slot, even if it is no longer last.
        history, now = original.get("decisions"), present.get("decisions")
        index = 1 if decision == "withdraw" else 0
        if (
            not isinstance(history, list) or len(history) != index + 1
            or not isinstance(now, list) or len(now) <= index
        ):
            return False
        entry, current = history[index], now[index]
        if decision == "withdraw" and ("effective_revision" not in response or response["effective_revision"] is not None):
            return False
        if decision == "approve" and (
            type(response.get("effective_revision")) is not int or response["effective_revision"] != body["revision"]
        ):
            return False

    if not isinstance(entry, Mapping) or entry != current:
        return False
    at = entry.get("at")
    if any(entry.get(name) != body.get(name) for name in ("findings", "filing")):
        return False
    waiting = op == POLICY_DECIDE and original["state"] in ("pending_effective", "not_applicable")
    return (
        entry.get("decision") == decision
        and entry.get("actor_id") == actor_id
        and isinstance(entry.get("reason"), str) and entry["reason"] == body.get("reason")
        and _matches_asset(entry.get("evidence"), body.get("evidence_asset_id"))
        and _recorded_at(at)
        and (op == POLICY_DECIDE or at == response.get("updated_at"))
        and (original.get("effective_at") is None if waiting else
             decision != "approve" or at == original.get("effective_at") == present.get("effective_at"))
    )


def _valid_policy_references(scope: Any, refs: Any) -> bool:
    # Validate the frozen references, never today's effective policy versions.
    if scope == "existing_services":
        return refs == []
    if not isinstance(scope, str) or scope not in policy.SERVICES or not isinstance(refs, list):
        return False
    remaining = set(policy.DOCUMENTS)
    for ref in refs:
        if (
            not isinstance(ref, Mapping)
            or not isinstance(ref.get("document"), str) or ref["document"] not in remaining
            or type(ref.get("revision")) is not int or ref["revision"] < 1
            or not _valid_digest(ref.get("revision_sha256"))
        ):
            return False
        remaining.remove(ref["document"])
    return not remaining


def _matches_prerequisite(op: str, body: dict, actor_id: str, original: Mapping, present: Mapping) -> bool:
    """The supplement or activation this command appended, still in place on the current board."""
    if op == ACTIVATE:
        entry = original.get("activation")
        return (
            isinstance(entry, Mapping) and entry == present.get("activation") and entry.get("actor_id") == actor_id
            and entry.get("reason") == body.get("reason") and _recorded_at(entry.get("at"))
            and entry["at"] == original.get("effective_at") == present.get("effective_at")
            and _matches_asset(entry.get("evidence"), body.get("evidence_asset_id"))
        )
    history, now = original.get("supplements"), present.get("supplements")
    if not isinstance(history, list) or not history or not isinstance(now, list) or now[:len(history)] != history:
        return False
    entry = history[-1]
    return entry["actor_id"] == actor_id and entry["note"] == body.get("note") and _recorded_at(entry["at"]) and all(
        entry[name] is None if body.get(field) is None else _matches_asset(entry[name], body[field])
        for name, field in (("training_evidence", "training_asset_id"), ("filing_receipt", "filing_receipt_asset_id")))


def _matches_deviated_use(cmd: Command, actor_id: str, response: Mapping, current: Mapping) -> bool:
    """A recorded use that turned out to deviate is kept in its case and not among the qualified uses."""
    review = response.get("usage_review")
    if not isinstance(review, Mapping) or not review.get("deviations"):
        return False
    case = review["deviations"][-1]
    use = case["use"]
    kept = next((item for item in current.get(usage_review.DEVIATIONS, ()) if item["id"] == case["id"]), None)
    return (
        use is not None and kept is not None and kept["use"] == use and use["actor_id"] == actor_id
        and use["used_at"] == case["opened_at"] == response.get("updated_at")
        and _matches_asset(use["evidence"], cmd.payload.get("evidence_asset_id"))
        and all(use.get(key) == value for key, value in cmd.payload.items() if key != "evidence_asset_id")
    )


def _matches_usage_command(op: str, payload: dict, actor_id: str, response: Mapping, current: Mapping) -> bool:
    """The fact this command added must be its actor's own and still be in the current review."""
    try:
        history = usage_review.recorded_facts(op, payload, response["usage_review"])
        now = usage_review.recorded_facts(op, payload, usage_review.view(current))
    except (KeyError, TypeError, ValueError):
        return False
    return bool(history) and now[:len(history)] == history and actor_id == next(
        (history[-1][key] for key in ("requested_by", "verified_by", "actor_id") if key in history[-1]), None)


def _matches_use(
    cmd: Command, actor_id: str, response: Mapping, current_uses: Any, original: Mapping, present: Mapping,
) -> bool:
    # _use appends exactly one record. Later uses and withdrawals must not
    # displace that record or substitute another use of the same revision.
    history = response.get("uses")
    if (
        not isinstance(history, list) or not history
        or not isinstance(current_uses, list) or len(current_uses) < len(history)
    ):
        return False
    use = history[-1]
    current = current_uses[len(history) - 1]
    if not isinstance(use, Mapping) or use != current:
        return False
    body = cmd.payload
    if not _matches_asset(use.get("evidence"), body.get("evidence_asset_id")):
        return False
    use_id = str(uuid5(cmd.aggregate_id, f"synthetic-use:{use['evidence']['asset_id']}"))
    if use.get("id") != use_id or any(
        sum(isinstance(item, Mapping) and item.get("id") == use_id for item in records) != 1
        for records in (history, current_uses)
    ):
        return False

    # Python equality alone conflates JSON booleans and integer counts.
    for field, value in body.items():
        if field != "evidence_asset_id" and any(
            type(entry.get(field)) is not type(value) or entry[field] != value for entry in (use, current)
        ):
            return False
    approval = use.get("approval_evidence")
    if not isinstance(approval, Mapping) or not _matches_asset(approval, approval.get("asset_id")):
        return False
    for row, entry in ((original, use), (present, current)):
        decisions = row.get("decisions")
        if (
            not isinstance(decisions, list) or not decisions or not isinstance(decisions[0], Mapping)
            or decisions[0].get("decision") != "approve" or decisions[0].get("evidence") != approval
            or row.get("source_ref") != use.get("source_ref")
            or any(row.get(field) != body.get(field) for field in SCOPE_FIELDS)
            or row.get("service_scope") != original.get("service_scope")
            or not _valid_policy_references(row.get("service_scope"), entry.get("policy_versions"))
        ):
            return False
    return (
        original.get("state") == "approved" and type(response.get("effective_revision")) is int
        and response["effective_revision"] == body["revision"]
        and use.get("actor_id") == actor_id and use.get("mode") == "synthetic"
        and _recorded_at(use.get("used_at")) and use["used_at"] == response.get("updated_at")
        and isinstance(use.get("source_ref"), str) and bool(use["source_ref"])
    )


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


def _preparers(row: Mapping) -> set[str]:
    return {row["created_by"], *(item["actor_id"] for item in row.get("supplements", ()))}


def _metrics(uses: list[dict]) -> list[dict]:
    by_source: dict[str, dict] = {}
    contacts: dict[str, set[str]] = {}
    for use in uses:
        source = use["source_ref"]
        summary = by_source.setdefault(source, {
            "source_ref": source, "uses": 0, "first_used_at": use["used_at"],
            "cost_twd_cents": 0, "opportunities": 0, "conversions": 0,
        })
        contacts.setdefault(source, set()).update((use.get("activity") or {}).get("consent_refs", ()))
        summary["uses"] += 1
        summary["last_used_at"] = use["used_at"]
        for field in ("cost_twd_cents", "opportunities", "conversions"):
            summary[field] += use[field]
    for summary in by_source.values():
        opportunities, conversions = summary["opportunities"], summary["conversions"]
        summary["conversion_rate_bps"] = (10000 * conversions) // opportunities if opportunities else None
        summary["cost_per_conversion_twd_cents"] = summary["cost_twd_cents"] // conversions if conversions else None
        # Attendance is not consent. The same person consenting at two events counts once.
        consented = len(contacts[summary["source_ref"]])
        summary["consented_contacts"] = consented
        summary["cost_per_consented_contact_twd_cents"] = summary["cost_twd_cents"] // consented if consented else None
    return list(by_source.values())


class ComplianceService:
    def __init__(
        self, runtime, evidence_port, *, register_handlers: bool = True,
        usage_source: usage_review.UsageSourcePort | None = None,
        handoffs: HandoffPort | None = None,
    ):
        self.runtime = runtime
        self.repository = repository_for(runtime)
        self.store = self.repository.bus.store
        self.evidence_port = evidence_port
        self.usage_source = usage_source
        self.handoffs = handoffs
        if register_handlers and runtime.config.synthetic_providers:
            material_handlers = {
                CREATE: partial(self._revise, new=True), REVISE: partial(self._revise, new=False),
                SUBMIT: self._submit, DECIDE: self._decide, USE: self._use,
                usage_review.TAKEDOWN: self._request_takedown, usage_review.RECHECK: self._recheck_takedown,
                usage_review.CLOSE: self._close_deviation, usage_review.VERIFY: self._verify_takedown,
                usage_review.ESCALATE: self._escalate_case, usage_review.FILE: self._record_filing,
                usage_review.CHECK: self._recheck_use, usage_review.CONFIRM: self._confirm_use,
            }
            roles = {**MATERIAL_COMMANDS, **USAGE_COMMANDS}
            for name, handler in material_handlers.items():
                self.repository.bus.register(HandlerSpec(f"m14.{name}", MATERIAL, "M14", roles[name], handler))
            policy_handlers = {
                PROPOSE: self._propose, POLICY_DECIDE: self._policy_decide,
                SUPPLEMENT: self._supplement, ACTIVATE: self._activate,
            }
            for name, handler in policy_handlers.items():
                self.repository.bus.register(HandlerSpec(f"m14.{name}", POLICY, "M14", POLICY_COMMANDS[name], handler))

    def _current_principal(self, actor: Principal | None, roles=COMMAND_ACTORS) -> Principal:
        if actor is None or not isinstance(actor, Principal):
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        if getattr(self.runtime, "people", None) is not None:
            resolved = self.runtime.people.access_principal(actor)
            actor = Principal(
                actor_id=actor.actor_id,
                tenant_id=actor.tenant_id,
                subject=actor.subject,
                roles=actor.roles & resolved.roles,
                actor_type=actor.actor_type,
                enabled=actor.enabled and resolved.enabled,
            )
        if actor.actor_type != "human":
            raise PlatformError(403, "COMPLIANCE_PRINCIPAL_TYPE_DENIED")
        self.runtime.require_roles(actor, roles)
        return actor

    def execute(self, cmd: Command, actor: Principal) -> CommandResult:
        """Authorize the current human before the bus can return even a replay."""
        actor = self._current_principal(actor)
        if not self.runtime.config.synthetic_providers:
            raise PlatformError(503, "COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE")
        op = cmd.name.removeprefix("m14.")
        roles = ALL_COMMANDS.get(op)
        if cmd.name != f"m14.{op}" or roles is None:
            raise PlatformError(404, "COMMAND_NOT_REGISTERED")
        self.runtime.require_roles(actor, roles)
        if op in POLICY_COMMANDS and cmd.aggregate_id != actor.tenant_id:
            raise PlatformError(403, "AUTHORIZATION_DENIED")
        if (type(cmd.expected_version) is not int or cmd.expected_version < 0
                or (op == CREATE and cmd.expected_version != 0)):
            raise PlatformError(422, "INVALID_EXPECTED_VERSION")
        cmd = replace(cmd, payload=command_payload(op, cmd.payload))
        if not isinstance(cmd.idempotency_key, str) or not IDEMPOTENCY_PATTERN.fullmatch(cmd.idempotency_key):
            raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
        try:
            with self.repository.scope(actor, cmd):
                # Resolve People again after waiting for a competing transaction.
                if self._current_principal(actor, roles) != actor:
                    raise PlatformError(403, "AUTHORIZATION_DENIED")
                if op == DECIDE and cmd.payload.get("decision") == "withdraw":
                    self.runtime.require_roles(actor, SUPERVISOR)
                # The bus may replay a receipt or reject a stale version without calling the handler.
                if op in {PROPOSE, SUPPLEMENT}:
                    self._require_preparer(actor, cmd.payload["document"])
                return self.repository.bus.execute(cmd, actor)
        except PlatformError as exc:
            if exc.status == 403:
                self.store.record_denial(cmd, actor, exc.code)
            raise

    def lookup_command_receipt(
        self,
        actor: Principal | None,
        *,
        operation: str | None = None,
        aggregate_id: UUID | str | None = None,
        expected_version: int | None = None,
        idempotency_key: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Read-only lookup of a committed compliance command receipt by original proof.

        Verifies current actor/role/tenant/object eligibility before reading the
        existing idempotency receipt ledger. Never mutates state or dispatches commands.
        """
        unknown = {"kind": "unknown"}
        actor = self._current_principal(actor)
        if not isinstance(operation, str):
            return unknown
        op = operation[4:] if operation.startswith("m14.") else operation
        if op not in ALL_COMMANDS:
            return unknown

        is_policy = op in POLICY_COMMANDS
        required_roles = ALL_COMMANDS[op]
        if op == DECIDE and isinstance(payload, Mapping) and payload.get("decision") == "withdraw":
            required_roles = SUPERVISOR
        self.runtime.require_roles(actor, required_roles)
        if op in {PROPOSE, SUPPLEMENT}:
            document = payload.get("document") if isinstance(payload, Mapping) else None
            if not isinstance(document, str) or document not in policy.DOCUMENTS:
                return unknown
            self._require_preparer(actor, document)

        if isinstance(aggregate_id, UUID):
            target_id = aggregate_id
        elif isinstance(aggregate_id, str):
            try:
                target_id = UUID(aggregate_id)
            except ValueError:
                return unknown
        else:
            return unknown
        if is_policy and target_id != actor.tenant_id:
            return unknown

        if type(expected_version) is not int:
            return unknown
        if op == CREATE and expected_version != 0:
            return unknown
        if op == PROPOSE and expected_version < 0:
            return unknown
        if op not in {CREATE, PROPOSE} and expected_version < 1:
            return unknown

        if not isinstance(idempotency_key, str) or not IDEMPOTENCY_PATTERN.fullmatch(idempotency_key):
            return unknown
        if not isinstance(payload, Mapping) or len(payload) == 0:
            return unknown

        payload_dict = dict(payload)
        aggregate_type = POLICY if is_policy else MATERIAL
        lookup_cmd = Command(
            name=f"m14.{op}",
            aggregate_type=aggregate_type,
            aggregate_id=target_id,
            expected_version=expected_version,
            idempotency_key=idempotency_key,
            payload=payload_dict,
        )

        current_versions: list = []
        current_uses = None
        current_state: Mapping[str, Any] = {}

        def matches_object(state: Mapping[str, Any], version: int, *, historical: bool = False) -> bool:
            nonlocal current_versions, current_uses, current_state
            # The public policy board starts at 1 before the first command.
            if type(state.get("version")) is not int or state["version"] != version + int(is_policy):
                return False
            if is_policy:
                lines = state.get("lines")
                service_scope = payload_dict.get("service_scope")
                document = payload_dict.get("document")
                if not isinstance(lines, list) or not isinstance(service_scope, str) or not isinstance(document, str):
                    return False
                matches = [
                    item for item in lines
                    if isinstance(item, Mapping)
                    and item.get("service_scope") == service_scope
                    and item.get("document") == document
                ]
                if len(matches) != 1:
                    return False
                versions = matches[0].get("versions")
            else:
                if state.get("id") != str(target_id) or state.get("tenant_id") != str(actor.tenant_id):
                    return False
                if op in {CREATE, REVISE, SUBMIT} and state.get("created_by") != str(actor.actor_id):
                    return False
                versions = state.get("versions")
            if not isinstance(versions, list) or not 1 <= len(versions) <= version:
                return False
            if not historical:
                # Retain the detached aggregate from the same lock for comparison
                # with the receipt, including the maker of an explicit target.
                current_versions = versions
                current_uses = state.get("uses")
                current_state = state
            if op in USAGE_COMMANDS:
                # The case and its people are compared below. Reading needs only the object itself.
                return not historical or _matches_usage_command(
                    op, payload_dict, str(actor.actor_id), state, current_state)
            if op in {CREATE, REVISE, PROPOSE}:
                if historical:
                    return _matches_appended_revision(op, payload_dict, str(actor.actor_id), current_versions, versions)
                # Only an eligibility check before reading the receipt.
                return any(isinstance(row, Mapping) and row.get("created_by") == str(actor.actor_id) for row in versions)

            # A missing maker cannot establish independence. Match the immutable
            # target even after later approvals, withdrawals or revisions.
            revision = payload_dict.get("revision")
            if type(revision) is not int or not 1 <= revision <= len(versions):
                return False
            row = versions[revision - 1]
            if (
                not isinstance(row, Mapping)
                or type(row.get("revision")) is not int
                or row["revision"] != revision
                or not row.get("revision_sha256")
                or row["revision_sha256"] != payload_dict.get("revision_sha256")
                or not isinstance(row.get("created_by"), str)
                or (not is_policy and row["created_by"] != state.get("created_by"))
                or (historical and row["created_by"] != current_versions[revision - 1]["created_by"])
            ):
                return False
            try:
                maker = UUID(row["created_by"])
                if op == ACTIVATE:
                    # Both snapshots must establish independence from every preparer.
                    if not isinstance(row.get("supplements", []), list) or any(
                        not isinstance(person, str) or UUID(person) == actor.actor_id for person in _preparers(row)
                    ):
                        return False
            except (KeyError, TypeError, ValueError):
                return False
            if op in {DECIDE, POLICY_DECIDE} and maker == actor.actor_id:
                return False
            if op == SUBMIT and maker != actor.actor_id:
                return False
            if not historical:
                return True

            present = current_versions[revision - 1]
            if not _matches_frozen_revision(row, present, is_policy=is_policy):
                return False
            if op == SUBMIT:
                at = row.get("submitted_at")
                return (
                    row.get("state") == "submitted" and _recorded_at(at)
                    and at == state.get("updated_at") == present.get("submitted_at")
                )
            if op in {DECIDE, POLICY_DECIDE}:
                return _matches_decision(op, payload_dict, str(actor.actor_id), state, row, present)
            if op in {SUPPLEMENT, ACTIVATE}:
                return _matches_prerequisite(op, payload_dict, str(actor.actor_id), row, present)
            return op == USE and (
                _matches_deviated_use(lookup_cmd, str(actor.actor_id), state, current_state)
                or _matches_use(lookup_cmd, str(actor.actor_id), state, current_uses, row, present))

        def can_read_object(agg: AggregateRecord | None) -> bool:
            return (
                isinstance(agg, AggregateRecord)
                and agg.tenant_id == actor.tenant_id
                and agg.aggregate_type == aggregate_type
                and agg.aggregate_id == target_id
                and type(agg.version) is int
                and agg.version >= expected_version + 1
                and isinstance(agg.state, Mapping)
                and matches_object(agg.state, agg.version)
            )

        with self.repository.scope(actor):
            result = self.store.receipt(lookup_cmd, actor, aggregate_predicate=can_read_object)
        # Each compliance handler commits exactly one domain event.
        if (
            result is None
            or len(result.event_ids) != 1
            or not matches_object(result.response, result.version, historical=True)
        ):
            return unknown

        # The store already detached the snapshot. It cannot grant current actions.
        sanitized = {**result.response, "allowed_actions": []}
        if op in USAGE_COMMANDS:
            sanitized = {**sanitized["usage_review"], "allowed_actions": []}
        return {
            "kind": "accepted",
            "command": {
                "name": lookup_cmd.name,
                "operation": op,
                "aggregate_type": aggregate_type,
                "aggregate_id": str(target_id),
                "tenant_id": str(actor.tenant_id),
                "actor_id": str(actor.actor_id),
                "idempotency_key": idempotency_key,
                "expected_version": expected_version,
                "command_fingerprint": command_fingerprint(lookup_cmd),
                "fingerprint_basis": "canonical_command_json",
            },
            "receipt": {
                "aggregate_id": str(result.aggregate_id),
                "aggregate_version": result.version,
                "event_ids": [str(event_id) for event_id in result.event_ids],
                "replayed": True,
            },
            "result": sanitized,
        }

    def material_view(self, state: dict, actor: Principal) -> dict:
        current = state["versions"][-1]
        effective = state["effective_revision"] and state["versions"][state["effective_revision"] - 1]
        period = approval_period(effective, utc_now()) if effective else None
        actions = []
        if MARKETING & actor.roles:
            if state["created_by"] == str(actor.actor_id) and current["state"] != "submitted":
                actions.append(REVISE)
                if current["state"] == "draft" and declared_period(current):
                    actions.append(SUBMIT)
            if effective and period == "in_period" and not usage_review.blocked(state):
                scope = effective["service_scope"]
                if scope == "existing_services" or policy.simulated_ready(self._policy(actor), scope):
                    actions.append(USE)
        if REVIEW & actor.roles and current["state"] == "submitted" and current["created_by"] != str(actor.actor_id):
            actions.append(DECIDE)
        if SUPERVISOR & actor.roles and effective and effective["created_by"] != str(actor.actor_id):
            actions.append("withdraw_compliance_material")
        return {
            **usage_review.published_state(state), "allowed_actions": actions,
            "metrics_by_source": _metrics(usage_review.qualified_uses(state)),
            "approval_period": period,
            "claim_gaps": claim_gaps(state["versions"], current),
        }

    def material(self, actor: Principal, material_id: UUID) -> dict:
        actor = self._current_principal(actor, READERS)
        with self.repository.scope(actor):
            row = self.store.aggregate(actor.tenant_id, MATERIAL, material_id)
            if row is None:
                raise PlatformError(404, "COMPLIANCE_MATERIAL_NOT_FOUND")
            return self.material_view(row.state, actor)

    def material_usage(self, actor: Principal, material_id: UUID) -> dict:
        """The S18.2 projection. The published material shape carries only qualified uses."""
        actor = self._current_principal(actor, READERS)
        with self.repository.scope(actor):
            row = self.store.aggregate(actor.tenant_id, MATERIAL, material_id)
            if row is None:
                raise PlatformError(404, "COMPLIANCE_MATERIAL_NOT_FOUND")
            review = self._usage_view(row.state, actor)
        if self.handoffs is not None:
            enrich_review(self.handoffs, actor.tenant_id, review)
        return review

    @staticmethod
    def _usage_view(state: dict, actor: Principal) -> dict:
        def may(name):
            return not USAGE_COMMANDS[name].isdisjoint(actor.roles)

        return {**usage_review.view(state, str(actor.actor_id), may),
                "matched_metrics_by_source": _metrics(usage_review.matched_uses(state))}

    def queue(self, actor: Principal, cursor: UUID | None, limit: int) -> dict:
        actor = self._current_principal(actor, READERS)
        with self.repository.scope(actor):
            rows = self.repository.materials(actor.tenant_id, cursor, limit + 1)
        items = []
        for state in rows[:limit]:
            latest = state["versions"][-1]
            effective = state["effective_revision"] and state["versions"][state["effective_revision"] - 1]
            items.append({
                "id": state["id"], "title": latest["title"], "latest_revision": latest["revision"],
                "effective_revision": state["effective_revision"], "state": latest["state"],
                "approval_period": approval_period(effective, utc_now()) if effective else None,
            })
        return {"items": items, "next_cursor": items[-1]["id"] if len(rows) > limit else None}

    def _policy(self, actor: Principal) -> dict:
        row = self.store.aggregate(actor.tenant_id, POLICY, actor.tenant_id)
        return row.state if row else policy.baseline()

    def policy_view(self, state: dict, actor: Principal) -> dict:
        actions = []
        owned = [document for document in policy.DOCUMENTS if self._prepares(actor, document)]
        if owned:
            actions.append(PROPOSE)
        if SUPERVISOR & actor.roles and any(
            line["versions"] and line["versions"][-1]["state"] == "submitted"
            and line["versions"][-1]["created_by"] != str(actor.actor_id) for line in state["lines"]
        ):
            actions.append(POLICY_DECIDE)
        waiting = [(line, line["versions"][-1]) for line in state["lines"]
                   if line["versions"] and line["versions"][-1]["state"] == "pending_effective"
                   and not policy.assessment_gaps(line["versions"], line["versions"][-1])]
        if any(line["document"] in owned and policy.missing_prerequisites(row) for line, row in waiting):
            actions.append(SUPPLEMENT)
        now = utc_now()
        if REVIEW & actor.roles and any(
            policy.prerequisites_complete(row)
            and policy.due(row, now) and str(actor.actor_id) not in _preparers(row)
            for _line, row in waiting
        ):
            actions.append(ACTIVATE)
        return {
            **state, "service_gates": self.runtime.service_capabilities.status(actor.tenant_id),
            "allowed_actions": actions, "owned_documents": owned, "open_items": policy.open_items(state, now),
        }

    @staticmethod
    def _prepares(actor: Principal, document: str) -> bool:
        """The reviewer collates every document. Another responsible role prepares only its own."""
        return bool(REVIEWER & actor.roles) or policy.DOCUMENTS[document][2] in actor.roles

    def policies(self, actor: Principal) -> dict:
        actor = self._current_principal(actor, POLICY_READERS)
        with self.repository.scope(actor):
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
        _valid_period(fields)
        _claims_complete(fields.get("claims", ()))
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
        if not declared_period(row):
            raise PlatformError(409, "COMPLIANCE_APPROVAL_UNDECLARED")
        at = _at()
        row.update(state="submitted", submitted_at=at)
        state.update(updated_at=at, version=cmd.expected_version + 1)
        return self._material_result(state, actor, row, "submit")

    def _decision_evidence(self, cmd: Command, actor: Principal, at: str) -> dict:
        evidence, _ = self.evidence_port.get(actor, cmd.payload["evidence_asset_id"])
        return {"decision": cmd.payload["decision"], "actor_id": str(actor.actor_id), "at": at,
                "reason": cmd.payload["reason"], "evidence": evidence,
                **{name: cmd.payload[name] for name in ("findings", "filing") if name in cmd.payload}}

    def _decide(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        row = _target(state["versions"], cmd.payload)
        _independent(actor, row["created_by"])
        decision = cmd.payload["decision"]
        if ("findings" in cmd.payload and decision != "return") or ("filing" in cmd.payload and decision != "approve"):
            raise PlatformError(422, "COMPLIANCE_DECISION_FIELD_INVALID")
        if any(item["claim_index"] is not None and item["claim_index"] >= len(row.get("claims", ()))
               for item in cmd.payload.get("findings", ())):
            raise PlatformError(422, "COMPLIANCE_FINDING_CLAIM_NOT_FOUND")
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
            if gaps := claim_gaps(state["versions"], row):
                raise PlatformError(409, "COMPLIANCE_CLAIM_UNSUPPORTED", "未有可信依據的宣稱：" + "、".join(
                    f"第 {gap['claim_index'] + 1} 項「{row['claims'][gap['claim_index']]['text']}」" for gap in gaps))
            period = approval_period(row, utc_now())
            if period in ("undeclared", "expired"):
                raise PlatformError(409, f"COMPLIANCE_APPROVAL_{period.upper()}")
            current = state["effective_revision"]
            if current is not None:
                state["versions"][current - 1]["state"] = "superseded"
            row.update(state="approved", effective_at=at)
            state["effective_revision"] = row["revision"]
        row["decisions"].append(self._decision_evidence(cmd, actor, at))
        if decision == "withdraw":
            # The withdrawal itself always succeeds. What it leaves live becomes tracked work.
            usage_review.open_withdrawal(state, row, at)
        state.update(updated_at=at, version=cmd.expected_version + 1)
        return self._material_result(state, actor, row, decision)

    def _read_source(self, operation: str, *args):
        try:
            return getattr(self.usage_source, operation)(*args)
        except Exception:
            # An outage is neither a missing publication nor an unknown takedown.
            raise PlatformError(503, "COMPLIANCE_USAGE_SOURCE_UNAVAILABLE", retryable=True) from None

    def _activity(self, row: dict, activity: dict, actor: Principal) -> dict:
        """What was held, by whom and with whose consent. Attendance alone authorizes no contact."""
        held, ended = (usage_review.instant(activity[key]) for key in ("held_at", "ended_at"))
        if ended < held or ended > utc_now():
            raise PlatformError(422, "COMPLIANCE_ACTIVITY_TIME_INVALID")
        if held < usage_review.instant(row["effective_at"]) or any(
                approval_period(row, at) != "in_period" for at in (held, ended)):
            raise PlatformError(409, "COMPLIANCE_ACTIVITY_OUTSIDE_APPROVAL")
        held_on = (ended + TAIPEI).date().isoformat()  # Qualifications expire on a local date.
        if any(item["qualification_valid_until"] is not None and item["qualification_valid_until"] < held_on
               for item in activity["speakers"]):
            raise PlatformError(409, "COMPLIANCE_SPEAKER_NOT_QUALIFIED")
        contacts, asset_id = activity["consent_refs"], activity["consent_evidence_asset_id"]
        # The request schema checks uniqueItems before command_payload trims each reference.
        if len(set(contacts)) != len(contacts):
            raise PlatformError(422, "COMPLIANCE_INVALID_REQUEST", "同一場次的同意聯絡識別碼不得重複。")
        if len(contacts) > activity["attendees"]:
            raise PlatformError(422, "COMPLIANCE_CONSENT_COUNT_INVALID")
        if bool(contacts) != (asset_id is not None):
            raise PlatformError(422, "COMPLIANCE_CONSENT_EVIDENCE_REQUIRED")
        return {"consent_evidence": self.evidence_port.get(actor, asset_id)[0] if asset_id is not None else None}

    def _use(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        body = cmd.payload
        row = _target(state["versions"], body)
        if row["revision"] != state["effective_revision"] or row["state"] != "approved":
            raise PlatformError(409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
        if usage_review.blocked(state):
            raise PlatformError(409, "COMPLIANCE_USAGE_DEVIATION_OPEN")
        declared_in_scope = all(body[field] == row[field] for field in SCOPE_FIELDS)
        period = approval_period(row, utc_now())
        if period == "undeclared":
            raise PlatformError(409, "COMPLIANCE_APPROVAL_UNDECLARED")

        def refuse_outside() -> None:
            # Without the source's own evidence, neither fact can be kept as a deviation.
            if not declared_in_scope:
                raise PlatformError(422, "COMPLIANCE_USE_OUTSIDE_APPROVED_SCOPE")
            if period != "in_period":
                raise PlatformError(409, f"COMPLIANCE_APPROVAL_{period.upper()}")

        if self.usage_source is None:
            refuse_outside()
        scope = row["service_scope"]
        policy_versions = policy.effective_references(self._policy(actor), scope)
        if scope != "existing_services" and len(policy_versions) != len(policy.DOCUMENTS):
            raise PlatformError(409, "COMPLIANCE_POLICY_REVIEW_REQUIRED")
        if body["conversions"] > body["opportunities"]:
            raise PlatformError(422, "COMPLIANCE_CONVERSION_COUNT_INVALID")
        activity = self._activity(row, body["activity"], actor) if "activity" in body else {}
        evidence, _ = self.evidence_port.get(actor, body["evidence_asset_id"])
        approval = row["decisions"][-1]["evidence"]
        if evidence["sha256"] in {row["content_evidence"]["sha256"], approval["sha256"]} or any(
            event["evidence"]["asset_id"] == evidence["asset_id"]
            or event["evidence"]["sha256"] == evidence["sha256"] for event in usage_review.recorded_uses(state)
        ):
            raise PlatformError(409, "COMPLIANCE_USE_EVIDENCE_REUSED")
        # The caller chose this attachment and typed the revision digest. Neither
        # shows what was published, so only the host's own source can settle it.
        comparison = self._compare(row, body, evidence, cmd, actor)
        if comparison.status != usage_review.DEVIATED:
            refuse_outside()
        at = _at()
        use = {key: value for key, value in body.items() if key != "evidence_asset_id"}
        use.update(
            id=str(uuid5(cmd.aggregate_id, f"synthetic-use:{evidence['asset_id']}")),
            source_ref=row["source_ref"], evidence=evidence, approval_evidence=approval, policy_versions=policy_versions,
            used_at=at, actor_id=str(actor.actor_id), mode="synthetic", **activity,
        )
        state.update(updated_at=at, version=cmd.expected_version + 1)
        if comparison.status == usage_review.UNVERIFIED:
            state["uses"].append(use)
            return self._material_result(state, actor, row, "use", use["id"])
        if comparison.status == usage_review.DEVIATED:
            case = usage_review.open_case(state, row, use, comparison, at)
            return self._usage_result(state, actor, "usage_deviation", "deviation_opened", case=case)
        state["uses"].append(use)
        usage_review.record_match(state, use, comparison)
        result = self._material_result(state, actor, row, "use", use["id"])
        return replace(result, response={**result.response, "usage_review": self._usage_view(state, actor)})

    def _compare(self, row: dict, use: dict, evidence: dict, cmd: Command, actor: Principal) -> usage_review.Comparison:
        readback = None if self.usage_source is None else self._read_source(
            "read_usage", actor.tenant_id, cmd.aggregate_id, use["placement_ref"], evidence)
        return usage_review.compare(row, use, readback, actor.tenant_id, cmd.aggregate_id)

    def _usage_result(self, state: dict, actor: Principal, field: str, action: str, **subject) -> HandlerResult:
        # material_changed has no action for a review, and "use" would report a qualified use.
        event = usage_review.changed_event(state, action, **subject)
        response = {**self.material_view(state, actor), "usage_review": self._usage_view(state, actor)}
        return HandlerResult(state, (event,), response, changed_fields=(field,))

    @staticmethod
    def _touch(state: dict, cmd: Command, at: str) -> None:
        state.update(updated_at=at, version=cmd.expected_version + 1)

    def _request_takedown(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        case = usage_review.find_case(state, cmd.payload)
        target = usage_review.find_target(case, cmd.payload)
        at = _at()
        usage_review.request_takedown(target, actor_id=str(actor.actor_id), at=at, reason=cmd.payload["reason"])
        self._touch(state, cmd, at)
        return self._usage_result(
            state, actor, "usage_takedown_request", "takedown_requested", case=case, target=target)

    def _recheck_takedown(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        case = usage_review.find_case(state, cmd.payload)
        target = usage_review.find_target(case, cmd.payload)
        request = usage_review.lookup_request(target)
        # Without a source there is still an original request to ask about. It stays unknown.
        receipt = None if self.usage_source is None else self._read_source("takedown_result", actor.tenant_id, request)
        at = _at()
        usage_review.record_lookup(target, receipt, tenant_id=actor.tenant_id, actor_id=str(actor.actor_id), at=at)
        self._touch(state, cmd, at)
        return self._usage_result(state, actor, "usage_takedown_lookup", "takedown_checked", case=case, target=target)

    def _verify_takedown(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        case = usage_review.find_case(state, cmd.payload)
        target = usage_review.find_target(case, cmd.payload)
        usage_review.require_independent_verifier(state, case, str(actor.actor_id))
        evidence, _ = self.evidence_port.get(actor, cmd.payload["evidence_asset_id"])
        usage_review.require_new_evidence(state, evidence)
        at = _at()
        usage_review.verify_manually(
            target, actor_id=str(actor.actor_id), at=at, stopped_at=cmd.payload["stopped_at"],
            reason=cmd.payload["reason"], evidence=evidence)
        self._touch(state, cmd, at)
        return self._usage_result(state, actor, "usage_takedown_verification", "takedown_verified", case=case, target=target)

    def _escalate_case(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        case = usage_review.find_case(state, cmd.payload)
        at = _at()
        usage_review.escalate_case(state, case, actor_id=str(actor.actor_id), at=at, reason=cmd.payload["reason"])
        self._touch(state, cmd, at)
        return self._usage_result(state, actor, "usage_case_escalation", "case_escalated", case=case)

    def _record_filing(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        asset_id = cmd.payload["receipt_asset_id"]
        receipt = self.evidence_port.get(actor, asset_id)[0] if asset_id is not None else None
        at = _at()
        subject = usage_review.record_filing(state, cmd.payload, actor_id=str(actor.actor_id), at=at, receipt=receipt)
        self._touch(state, cmd, at)
        return self._usage_result(state, actor, "usage_filing", "filing_recorded", **subject)

    def _recheck_use(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        """Read the channel again for one recorded use. The use itself is never rewritten."""
        use = usage_review.find_use(state, cmd.payload)
        if use["revision"] != state["effective_revision"]:
            raise PlatformError(409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED")
        if usage_review.blocked(state):
            raise PlatformError(409, "COMPLIANCE_USAGE_DEVIATION_OPEN")
        row = state["versions"][use["revision"] - 1]
        comparison = self._compare(row, use, use["evidence"], cmd, actor)
        at = _at()
        usage_review.record_check(state, use, comparison, actor_id=str(actor.actor_id), at=at)
        self._touch(state, cmd, at)
        if comparison.status == usage_review.DEVIATED:
            case = usage_review.open_case(state, row, use, comparison, at)
            return self._usage_result(state, actor, "usage_deviation", "deviation_opened", case=case, use_id=use["id"])
        if comparison.status == usage_review.MATCHED:
            usage_review.record_match(state, use, comparison)
        return self._usage_result(state, actor, "usage_check", "use_checked", use_id=use["id"])

    def _confirm_use(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        use = usage_review.find_use(state, cmd.payload)
        usage_review.require_independent_of_use(state, use, str(actor.actor_id))
        evidence, _ = self.evidence_port.get(actor, cmd.payload["evidence_asset_id"])
        at = _at()
        usage_review.confirm_use(
            state, use, actor_id=str(actor.actor_id), at=at, reason=cmd.payload["reason"], evidence=evidence)
        self._touch(state, cmd, at)
        return self._usage_result(state, actor, "usage_confirmation", "use_confirmed", use_id=use["id"])

    def _close_deviation(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        case = usage_review.find_case(state, cmd.payload)
        usage_review.require_independent_reviewer(state, case, str(actor.actor_id))
        usage_review.require_all_stopped(case)
        usage_review.require_filing(state, case["id"])
        evidence, _ = self.evidence_port.get(actor, cmd.payload["evidence_asset_id"])
        at = _at()
        usage_review.close_case(
            state, case, actor_id=str(actor.actor_id), at=at, reason=cmd.payload["reason"], evidence=evidence)
        self._touch(state, cmd, at)
        return self._usage_result(state, actor, "usage_deviation_close", "deviation_closed", case=case)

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

    def _require_preparer(self, actor: Principal, document: str) -> None:
        if not self._prepares(actor, document):
            raise PlatformError(403, "COMPLIANCE_POLICY_DOCUMENT_ROLE_REQUIRED")

    def _optional_evidence(self, actor: Principal, asset_id: str | None) -> dict | None:
        return self.evidence_port.get(actor, asset_id)[0] if asset_id is not None else None

    def _propose(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        state = state if state is not None else policy.baseline()
        body = dict(cmd.payload)
        self._require_preparer(actor, body["document"])
        line = self._policy_line(state, body)
        versions = line["versions"]
        if versions and versions[-1]["state"] == "submitted":
            raise PlatformError(409, "COMPLIANCE_REVIEW_IN_PROGRESS")
        # Keep accepting the legacy text-only proposal for review and return.
        # Do not synthesize optional fields: the receipt binds the original payload.
        if policy.missing_change_source(body) and any(name in body for name in ("applies", "impacts", "effective_from")):
            raise PlatformError(422, "COMPLIANCE_CHANGE_SOURCE_REQUIRED")
        areas = [item["area"] for item in body.get("impacts", ())]
        if len(areas) != len(set(areas)):
            raise PlatformError(422, "COMPLIANCE_IMPACT_DUPLICATED")
        document, _ = self.evidence_port.get(actor, body.pop("document_asset_id"))
        training = self._optional_evidence(actor, body.pop("training_asset_id"))
        filing = self._optional_evidence(actor, body.pop("filing_receipt_asset_id"))
        if not policy.distinct_evidence(document, training, filing):
            raise PlatformError(422, "COMPLIANCE_POLICY_EVIDENCE_REUSED")
        revision = len(versions) + 1
        material = {
            **body, "revision": revision, "document_evidence": document,
            "training_evidence": training, "filing_receipt": filing,
        }
        row = {**material, "revision_sha256": _digest(material), "state": "submitted", "decision": None,
               "created_at": _at(), "created_by": str(actor.actor_id), "effective_at": None}
        if versions and versions[-1]["state"] == "pending_effective":
            # It never took effect. The replacement goes through the whole decision again.
            versions[-1]["state"] = "superseded"
        versions.append(row)
        return self._policy_result(state, cmd, actor, row, "propose")

    @staticmethod
    def _require_assessment(versions: list[dict], row: dict) -> None:
        gaps = policy.assessment_gaps(versions, row)
        if "change_source" in gaps:
            raise PlatformError(409, "COMPLIANCE_CHANGE_SOURCE_REQUIRED")
        if "transition" in gaps:
            raise PlatformError(409, "COMPLIANCE_POLICY_TRANSITION_REQUIRED")
        if gaps:
            raise PlatformError(409, "COMPLIANCE_POLICY_IMPACT_INCOMPLETE")

    def _policy_decide(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        if state is None:
            raise PlatformError(404, "COMPLIANCE_REVISION_NOT_FOUND")
        versions = self._policy_line(state, cmd.payload)["versions"]
        row = _target(versions, cmd.payload)
        _independent(actor, row["created_by"])
        if row is not versions[-1] or row["state"] != "submitted":
            raise PlatformError(409, "COMPLIANCE_SUBMITTED_VERSION_REQUIRED")
        decision = cmd.payload["decision"]
        if decision == "approve":
            self._require_assessment(versions, row)
            if not policy.distinct_evidence(*policy.attachments(row)):
                raise PlatformError(409, "COMPLIANCE_POLICY_PREREQUISITE_MISSING")
        at = _at()
        decision_record = self._decision_evidence(cmd, actor, at)
        # A submission older than the attachment rule may reuse its own attachments; it must stay returnable.
        if not all(policy.distinct_evidence(item, decision_record["evidence"]) for item in policy.attachments(row)):
            raise PlatformError(409, "COMPLIANCE_REVIEW_EVIDENCE_REUSED")
        row["decision"] = decision_record
        if decision == "return":
            row["state"] = "returned"
        elif row.get("applies") is False:
            row["state"] = "not_applicable"
        elif policy.missing_prerequisites(row) or not policy.due(row, utc_now()):
            row["state"] = "pending_effective"
        else:
            self._take_effect(versions, row, at)
        return self._policy_result(state, cmd, actor, row, decision)

    @staticmethod
    def _take_effect(versions: list[dict], row: dict, at: str) -> None:
        for previous in versions:
            if previous["state"] == "approved":
                previous["state"] = "superseded"
        row.update(state="approved", effective_at=at)

    def _pending(self, state, cmd: Command) -> tuple[list[dict], dict]:
        if state is None:
            raise PlatformError(404, "COMPLIANCE_REVISION_NOT_FOUND")
        versions = self._policy_line(state, cmd.payload)["versions"]
        row = _target(versions, cmd.payload)
        if row["state"] != "pending_effective":
            raise PlatformError(409, "COMPLIANCE_POLICY_NOT_PENDING")
        return versions, row

    def _supplement(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        """Supply what the approval is waiting for. The approved revision itself stays as decided."""
        body = cmd.payload
        self._require_preparer(actor, body["document"])
        versions, row = self._pending(state, cmd)
        self._require_assessment(versions, row)
        supplied = {
            "training_evidence": self._optional_evidence(actor, body["training_asset_id"]),
            "filing_receipt": self._optional_evidence(actor, body["filing_receipt_asset_id"]),
        }
        if not any(supplied.values()):
            raise PlatformError(422, "COMPLIANCE_POLICY_EVIDENCE_REQUIRED")
        if any(item is not None and policy.prerequisite(row, name) is not None for name, item in supplied.items()):
            raise PlatformError(409, "COMPLIANCE_POLICY_PREREQUISITE_ALREADY_PRESENT")
        if not policy.distinct_evidence(*policy.attachments(row), row["decision"]["evidence"], *supplied.values()):
            raise PlatformError(422, "COMPLIANCE_POLICY_EVIDENCE_REUSED")
        row.setdefault("supplements", []).append({
            **supplied, "note": body["note"], "actor_id": str(actor.actor_id), "at": _at()})
        return self._policy_result(state, cmd, actor, row, "supplement")

    def _activate(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        versions, row = self._pending(state, cmd)
        if str(actor.actor_id) in _preparers(row):
            raise PlatformError(403, "COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED")
        self._require_assessment(versions, row)
        if not policy.prerequisites_complete(row):
            raise PlatformError(409, "COMPLIANCE_POLICY_PREREQUISITE_MISSING")
        if not policy.due(row, utc_now()):
            raise PlatformError(409, "COMPLIANCE_POLICY_NOT_YET_DUE")
        evidence, _ = self.evidence_port.get(actor, cmd.payload["evidence_asset_id"])
        if not policy.distinct_evidence(*policy.attachments(row), row["decision"]["evidence"], evidence):
            raise PlatformError(409, "COMPLIANCE_REVIEW_EVIDENCE_REUSED")
        at = _at()
        row["activation"] = {"actor_id": str(actor.actor_id), "at": at, "reason": cmd.payload["reason"], "evidence": evidence}
        self._take_effect(versions, row, at)
        return self._policy_result(state, cmd, actor, row, "activate")
