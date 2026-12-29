"""UC-20 plan lifecycle and transactional audit evidence indexes."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4, uuid5

from longhao_platform.bus import HandlerSpec
from longhao_platform.types import Command, HandlerResult, PendingEvent, PlatformError, Principal, utc_now

from . import access_request, finding_extension, workpaper_response
from .access_request import ACCESS_DECIDED, ACCESS_REQUESTED, APPROVER, DECIDE_ACCESS, REQUEST_ACCESS
from .evidence import AUDITOR, OWNER, M14AuditEvidence, audit_schema, directory, wire_time
from .finding_extension import DECIDE_EXTENSION, DECIDED, REQUEST_EXTENSION, REQUESTED
from .repository import SyntheticPlans
from .population import CAPACITY, digest, lock_selection, select, selection_complete
from .workpaper_response import RESPOND_WORKPAPER, WORKPAPER_RESPONDED

PLAN = "audit_plan"
PLAN_DETAILS = ("legal_entity", "sampling_method", "resources", "schedule", "exclusion_reason")
CREATE = "create_audit_plan"
REVISE = "revise_audit_plan"
APPROVE = "approve_audit_plan"
RECORD_GAP = "record_audit_population_gap"
SAMPLE = "sample_audit_evidence"
SEAL = "seal_audit_evidence_pack"
WORKPAPER = "create_audit_workpaper"
FINDING = "create_audit_finding"
REMEDIATE = "submit_audit_remediation"
REVIEW = "review_audit_finding"
REPORT = "issue_audit_report"
DELIVERY = "record_audit_report_delivery"
POPULATION_GAP_RECORDED = "population_gap"
# Workpaper responses stay out of AuditWorkpaper until queried from their dedicated route.
_WORKPAPER_UNPUBLISHED = {"responses"}
_FINDING_PRIVATE = {"workpaper_id", "created_by", "created_at"}
_SUMMARY = ("id", "version", "title", "kind", "state", "lead_id", "reviewer_id")
_GAP_CODES = frozenset({
    "AUDIT_POPULATION_OUTCOME_GAP",
    "AUDIT_POPULATION_SCOPE_GAP",
    "AUDIT_POPULATION_INSUFFICIENT",
    "AUDIT_POPULATION_UNVERIFIED",
})


def _assigned(record: dict, actor: Principal) -> bool:
    return (
        actor.enabled and actor.actor_type == "human" and AUDITOR <= actor.roles
        and str(actor.tenant_id) == record["tenant_id"]
        and str(actor.actor_id) in (record["lead_id"], record["reviewer_id"])
    )


def _owns(finding: dict, actor: Principal) -> bool:
    return OWNER <= actor.roles and str(actor.actor_id) == finding["owner_id"]


def _requested_from(paper: dict, actor: Principal) -> bool:
    return OWNER <= actor.roles and paper.get("requested_owner_id") == str(actor.actor_id)


def _workpaper_owner_findings(record: dict, workpaper_id: str, actor: Principal) -> list[dict]:
    return [
        finding for finding in record["findings"]
        if finding["workpaper_id"] == workpaper_id and _owns(finding, actor)
    ]


def _item(records: list[dict], identifier: str, code: str) -> dict:
    match = next((row for row in records if row["id"] == identifier), None)
    if match is None:
        raise PlatformError(404, code)
    return match


def _new_id(cmd: Command) -> str:
    return str(uuid5(cmd.aggregate_id, f"{cmd.name}:{cmd.idempotency_key}"))


def _validate_request(cmd: Command, schema: str) -> None:
    # Registered commands also run without the HTTP request parser.
    body = dict(cmd.payload)
    if not audit_schema(schema).is_valid(body) or any(
        isinstance(value, str) and not value.strip() for value in body.values()
    ):
        raise PlatformError(422, "AUDIT_INVALID_REQUEST")


def _plan_visibility(record: dict, actor: Principal) -> None:
    if not record or not _assigned(record, actor):
        raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")


def _public_reviews(finding: dict, *, owner: bool = False) -> list[dict]:
    private = {"recheck_originals"}
    if owner:
        private.add("recheck_sample_ids")
    return [{key: value for key, value in review.items() if key not in private}
            for review in finding["reviews"]]


def _owner_view(plan: dict, finding: dict) -> dict:
    paper = _item(plan["workpapers"], finding["workpaper_id"], "AUDIT_WORKPAPER_NOT_FOUND")
    return {
        "plan_id": plan["id"], "version": plan["version"],
        **({"response_workpaper_id": paper["id"],
            "requested_evidence": [item["kind"] for item in paper["missing_evidence"]]}
           if paper.get("missing_evidence") else {}),
        **{key: value for key, value in finding.items() if key not in _FINDING_PRIVATE},
        "reviews": _public_reviews(finding, owner=True),
        **finding_extension.summary(finding),
    }


def _plan_finding_view(finding: dict) -> dict:
    return {**finding, "reviews": _public_reviews(finding), **finding_extension.summary(finding)}


def _required_roles(name: str):
    if name in {REMEDIATE, REQUEST_EXTENSION, RESPOND_WORKPAPER}:
        return OWNER
    if name == DECIDE_ACCESS:
        return APPROVER
    return AUDITOR


def _nonblank_strings(items) -> list[str]:
    cleaned = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        cleaned.append(item.strip())
    return cleaned


class AuditService:
    def __init__(self, runtime, evidence: M14AuditEvidence, *, sampling_policy: dict | None = None,
                 repository=None, staff_directory=None):
        if repository is None:
            if not runtime.config.synthetic_providers:
                raise PlatformError(503, "AUDIT_PROVIDER_UNAVAILABLE")
            repository = SyntheticPlans(runtime)
            staff_directory = directory
        self.repository = repository
        self.bus = repository.bus
        self.directory = staff_directory
        self.evidence = evidence
        self.sampling_policy = sampling_policy
        self.commands = {
            CREATE: self._create, REVISE: self._revise, APPROVE: self._approve,
            RECORD_GAP: self._record_population_gap,
            SAMPLE: self._sample, SEAL: self._seal,
            WORKPAPER: self._workpaper, FINDING: self._finding, REMEDIATE: self._remediate,
            REVIEW: self._review, REPORT: self._report, DELIVERY: self._delivery,
            REQUEST_EXTENSION: self._request_extension, DECIDE_EXTENSION: self._decide_extension,
            RESPOND_WORKPAPER: self._respond_workpaper,
            REQUEST_ACCESS: self._request_access, DECIDE_ACCESS: self._decide_access,
        }
        for name, handler in self.commands.items():
            self.bus.register(HandlerSpec(
                f"m14.{name}", PLAN, "M14", _required_roles(name), handler,
            ))

    def connect_service_cases(self, cases):
        from .service_referral import M13ServiceCaseQueryAdapter, ServiceReferralService

        referrals = ServiceReferralService(self, M13ServiceCaseQueryAdapter(cases))
        cases.audit_referral_status = referrals.neutral_status
        return referrals

    def _record(self, actor: Principal, plan_id: UUID) -> dict:
        row = self.repository.load(actor.tenant_id, plan_id)
        if row is None:
            raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")
        return row

    def read_plan(self, actor: Principal, plan_id: UUID) -> dict:
        record = self._record(actor, plan_id)
        _plan_visibility(record, actor)
        return self._view(record, actor)

    def read_population(self, actor: Principal, plan_id: UUID) -> dict:
        record = self._record(actor, plan_id)
        _plan_visibility(record, actor)
        return {
            "plan_id": record["id"],
            "version": record["version"],
            "state": record["state"],
            "policy_status": record["policy_status"],
            "population": record.get("population"),
            "sample_lock": record.get("sample_lock"),
            "population_gaps": record.get("population_gaps", []),
        }

    def read_access_requests(self, actor: Principal, plan_id: UUID) -> dict:
        record = self._record(actor, plan_id)
        is_approver = (
            actor.enabled and actor.actor_type == "human"
            and APPROVER <= actor.roles and str(actor.tenant_id) == record["tenant_id"]
        )
        if not (_assigned(record, actor) or is_approver):
            raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")
        return access_request.view(record)

    def check_access(self, actor: Principal, plan_id: UUID, finding_id: UUID | None, *,
                     workpaper_id: UUID | None = None, owner: bool, approver: bool = False) -> None:
        record = self._record(actor, plan_id)
        if approver:
            if not (actor.enabled and actor.actor_type == "human" and APPROVER <= actor.roles
                    and str(actor.tenant_id) == record["tenant_id"]):
                raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")
            return
        if owner:
            if workpaper_id is not None:
                paper = _item(record["workpapers"], str(workpaper_id), "AUDIT_WORKPAPER_NOT_FOUND")
                if not _requested_from(paper, actor) and not _workpaper_owner_findings(record, paper["id"], actor):
                    raise PlatformError(404, "AUDIT_WORKPAPER_NOT_FOUND")
                return
            target = _item(record["findings"], str(finding_id), "AUDIT_FINDING_NOT_FOUND")
            if not _owns(target, actor):
                raise PlatformError(404, "AUDIT_FINDING_NOT_FOUND")
        else:
            _plan_visibility(record, actor)

    def read_workpaper_responses(self, actor: Principal, plan_id: UUID, workpaper_id: UUID) -> dict:
        record = self._record(actor, plan_id)
        paper = _item(record["workpapers"], str(workpaper_id), "AUDIT_WORKPAPER_NOT_FOUND")
        if _assigned(record, actor):
            return workpaper_response.view(record, paper)
        if _requested_from(paper, actor) or _workpaper_owner_findings(record, paper["id"], actor):
            return workpaper_response.view(record, paper, actor_id=str(actor.actor_id))
        raise PlatformError(404, "AUDIT_WORKPAPER_NOT_FOUND")

    def read_finding_extensions(self, actor: Principal, plan_id: UUID, finding_id: UUID) -> dict:
        record = self._record(actor, plan_id)
        target = _item(record["findings"], str(finding_id), "AUDIT_FINDING_NOT_FOUND")
        if not (_owns(target, actor) or _assigned(record, actor)):
            raise PlatformError(404, "AUDIT_FINDING_NOT_FOUND")
        return finding_extension.view(record, target)

    def workspace(self, actor: Principal, cursor: UUID | None, limit: int) -> dict:
        def pending(plan):
            if not (actor.enabled and actor.actor_type == "human" and APPROVER <= actor.roles
                    and str(actor.tenant_id) == plan["tenant_id"]
                    and str(actor.actor_id) not in (plan["lead_id"], plan["reviewer_id"])
                    and plan["state"] in {"fieldwork", "evidence_ready"}):
                return []
            return [row for row in plan.get("access_requests", ())
                    if row["state"] == "pending" and row["applicant_id"] != str(actor.actor_id)]

        def evidence_requests(plan):
            if plan["state"] not in {"fieldwork", "evidence_ready"}:
                return []
            return [{"plan_id": plan["id"], "version": plan["version"], "response_workpaper_id": paper["id"],
                     "requested_evidence": [item["kind"] for item in paper["missing_evidence"]]}
                    for paper in plan["workpapers"] if _requested_from(paper, actor)
                    and not _workpaper_owner_findings(plan, paper["id"], actor)
                    and not any(row["actor_id"] == str(actor.actor_id) for row in paper.get("responses", ()))]

        visible: list[tuple[UUID, dict]] = []
        for plan_id, plan in self.repository.plans(actor.tenant_id):
            if (pending(plan) or _assigned(plan, actor) or evidence_requests(plan)
                    or any(_owns(finding, actor) for finding in plan["findings"])):
                visible.append((plan_id, plan))
        visible_ids = [plan_id for plan_id, _ in visible]
        if cursor is not None and cursor not in visible_ids:
            raise PlatformError(422, "AUDIT_CURSOR_INVALID")
        start = visible_ids.index(cursor) + 1 if cursor is not None else 0
        page = visible[start:start + limit]
        inbox = [{"plan_id": plan["id"], "version": plan["version"], "access_requests": entries}
                 for _, plan in page if (entries := pending(plan))]
        requests = [entry for _, plan in page for entry in evidence_requests(plan)]
        auditing = AUDITOR <= actor.roles
        return {
            **({"evidence_requests": requests} if requests else {}),
            **({"access_inbox": inbox} if inbox else {}),
            "plans": [{key: plan[key] for key in _SUMMARY} for _, plan in page if _assigned(plan, actor)],
            "assignments": [_owner_view(plan, finding) for _, plan in page for finding in plan["findings"] if _owns(finding, actor)],
            "reviewers": self.directory(actor, owners=False) if auditing else [],
            "owners": self.directory(actor, owners=True) if auditing else [],
            "next_cursor": str(page[-1][0]) if start + limit < len(visible) else None,
        }

    def list_sources(self, actor: Principal, plan_id: UUID, cursor: str | None, limit: int, correlation: str,
                     recheck_finding_id: UUID | None = None) -> dict:
        record = self._record(actor, plan_id)
        _plan_visibility(record, actor)
        if record["approval"] is None:
            raise PlatformError(409, "AUDIT_SCOPE_APPROVAL_REQUIRED")
        if recheck_finding_id is not None:
            finding = self._review_target(record, actor, str(recheck_finding_id))
            return self.evidence.page(actor, record, cursor, limit, correlation, restricted_review=finding)
        return self.evidence.page(actor, record, cursor, limit, correlation)

    def read_evidence(self, actor: Principal, plan_id: UUID, sample_id: UUID, correlation: str | None = None) -> dict:
        record = self._record(actor, plan_id)
        _plan_visibility(record, actor)
        sample = _item(record["samples"], str(sample_id), "AUDIT_SAMPLE_NOT_FOUND")
        self.evidence.require_source_access(actor, record, sample["snapshot"], correlation or str(uuid4()))
        return {**sample["snapshot"], "source_sha256": sample["source_sha256"], "captured_at": sample["captured_at"]}

    def _view(self, record: dict, actor: Principal) -> dict:
        actions = []
        lead = str(actor.actor_id) == record["lead_id"]
        reviewer = str(actor.actor_id) == record["reviewer_id"]
        status = record["state"]
        if status == "draft" and reviewer:
            actions.append(APPROVE)
        if status == "draft" and lead:
            actions.append(REVISE)
        if status == "fieldwork" and lead:
            actions.append(SEAL if selection_complete(record) else SAMPLE)
        if status in {"fieldwork", "evidence_ready"}:
            if lead:
                actions.append(WORKPAPER)
            if lead and record["workpapers"]:
                actions.append(FINDING)
            if reviewer and any(item["state"] == "submitted" for item in record["findings"]):
                actions.append(REVIEW)
        if lead and (record.get("report") or record.get("report_history")):
            actions.append(DELIVERY)
        if status == "reported" and lead and record["findings"]:
            actions.append("create_audit_recurrence_finding")
        if status == "evidence_ready" and lead and self._report_ready(record, interim=True):
            actions.append(REPORT)
        body = {
            **{key: value for key, value in record.items()
               if key not in {"population", "sampling_policy", "sampling", "sample_lock",
                              "approval_returns", "population_gaps", "access_requests"}},
            "samples": [{key: value for key, value in sample.items() if key != "snapshot"} for sample in record["samples"]],
            "workpapers": [{key: value for key, value in paper.items() if key not in _WORKPAPER_UNPUBLISHED}
                           for paper in record["workpapers"]],
            "findings": [_plan_finding_view(finding) for finding in record["findings"]],
            "allowed_actions": actions,
        }
        for optional_key in ("approval_returns", "population_gaps", "access_requests"):
            if record.get(optional_key):
                body[optional_key] = record[optional_key]
        return body

    def _complete(self, record: dict, cmd: Command, actor: Principal, action: str, *,
                  focus_id=None, finding=None, change: str | None = None) -> HandlerResult:
        record.update(version=cmd.expected_version + 1, updated_at=wire_time())
        result = self._view(record, actor) if finding is None else {"finding": _owner_view(record, finding)}
        event = PendingEvent("audit.plan_changed", {"audit_plan_id": record["id"], "focus_id": focus_id, "action": action})
        return HandlerResult(record, (event,), result, changed_fields=(change or action,))

    @staticmethod
    def _lead(record: dict, actor: Principal, states: set[str]) -> None:
        _plan_visibility(record, actor)
        if str(actor.actor_id) != record["lead_id"]:
            raise PlatformError(403, "AUDIT_LEAD_REQUIRED")
        if record["state"] not in states:
            raise PlatformError(409, "AUDIT_STATE_CONFLICT")

    @staticmethod
    def _reviewer(record: dict, actor: Principal) -> None:
        _plan_visibility(record, actor)
        if str(actor.actor_id) != record["reviewer_id"] or str(actor.actor_id) == record["lead_id"]:
            raise PlatformError(403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")

    def _normalize_plan_body(self, payload, actor: Principal) -> dict:
        body = dict(payload)
        body["reviewer_id"] = str(UUID(body["reviewer_id"]))
        body["scopes"] = [{**row, "aggregate_id": str(UUID(row["aggregate_id"]))} for row in body["scopes"]]
        if len(body["scopes"]) != len({(row["aggregate_type"], row["aggregate_id"]) for row in body["scopes"]}):
            raise PlatformError(422, "AUDIT_DUPLICATE_REFERENCE")
        if body["period_start"] >= body["period_end"]:
            raise PlatformError(422, "AUDIT_PERIOD_INVALID")
        if body["reviewer_id"] not in {row["id"] for row in self.directory(actor, owners=False)}:
            raise PlatformError(422, "AUDIT_REVIEWER_INVALID")
        if "supersedes_plan_id" in body:
            impact = body.get("resource_impact")
            if not isinstance(impact, str) or not impact.strip():
                raise PlatformError(422, "AUDIT_INVALID_REQUEST")
            prior_id = str(UUID(body["supersedes_plan_id"]))
            prior = self._record(actor, UUID(prior_id))
            _plan_visibility(prior, actor)
            body["supersedes_plan_id"] = prior_id
            body["resource_impact"] = impact.strip()
        elif "resource_impact" in body:
            body["resource_impact"] = body["resource_impact"].strip()
        return body

    def _create(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        if state is not None:
            raise PlatformError(409, "AUDIT_PLAN_EXISTS")
        # The bus returns committed receipts before invoking this handler.
        if "_prior_version" in cmd.payload:
            payload = dict(cmd.payload)
            expected = payload.pop("_prior_version")
            prior = self._record(actor, UUID(payload["supersedes_plan_id"]))
            self._lead(prior, actor, {"fieldwork", "evidence_ready", "reported"})
            if expected != prior["version"]:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
            cmd = replace(cmd, payload=payload)
        _validate_request(cmd, "AuditPlanRequest")
        body = self._normalize_plan_body(cmd.payload, actor)
        at = wire_time()
        scope = {key: body[key] for key in ("period_start", "period_end", "scopes")}
        record = {
            **body, "id": str(cmd.aggregate_id), "tenant_id": str(actor.tenant_id), "lead_id": str(actor.actor_id),
            "created_at": at, "state": "draft", "scope_sha256": digest(scope), "policy_status": "TBD",
            "samples": [], "workpapers": [], "findings": [], "approval": None, "evidence_pack": None, "report": None,
        }
        return self._complete(record, cmd, actor, "create")

    def _revise(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._lead(record, actor, {"draft"})
        _validate_request(cmd, "AuditPlanRequest")
        body = self._normalize_plan_body(cmd.payload, actor)
        scope = {key: body[key] for key in ("period_start", "period_end", "scopes")}
        for key in ("kind", "title", "objective", "period_start", "period_end", "scopes", "reviewer_id",
                    "supersedes_plan_id", "resource_impact", *PLAN_DETAILS):
            if key in body:
                record[key] = body[key]
        record["scope_sha256"] = digest(scope)
        return self._complete(record, cmd, actor, "create", change="plan_revise")

    def _approve(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._reviewer(record, actor)
        if record["state"] != "draft":
            raise PlatformError(409, "AUDIT_STATE_CONFLICT")
        _validate_request(cmd, "AuditPlanApprovalRequest")
        decision = cmd.payload.get("decision", "approve")
        if decision == "return":
            entry = {
                "id": _new_id(cmd), "actor_id": str(actor.actor_id), "at": wire_time(),
                "scope_sha256": record["scope_sha256"], "note": cmd.payload["note"],
            }
            record.setdefault("approval_returns", []).append(entry)
            return self._complete(record, cmd, actor, "return", focus_id=entry["id"], change="plan_return")
        if not all(record.get(key, "").strip() for key in PLAN_DETAILS):
            raise PlatformError(409, "AUDIT_PLAN_DETAILS_REQUIRED")
        record.update(state="fieldwork", sampling_policy=deepcopy(self.sampling_policy), approval={
            "actor_id": str(actor.actor_id), "at": wire_time(), "scope_sha256": record["scope_sha256"],
            "note": cmd.payload["note"],
        })
        return self._complete(record, cmd, actor, "approve")

    def _record_population_gap(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._lead(record, actor, {"fieldwork"})
        _validate_request(cmd, "AuditPopulationGapRequest")
        gap_code = None
        source_version = None
        try:
            _, current = self.evidence.capture(actor, record, None, str(cmd.correlation_id))
            if current is None:
                gap_code = "AUDIT_POPULATION_UNVERIFIED"
            else:
                source_version = current.get("source_version")
                select(current, record.get("sampling_policy"))
        except PlatformError as error:
            if error.code not in _GAP_CODES:
                raise
            gap_code = error.code
        if gap_code is None:
            raise PlatformError(409, "AUDIT_POPULATION_COMPLETE")
        counts: Counter[str] = Counter()
        covered = set()
        for row in self.evidence._rows(actor, record, None, str(cmd.correlation_id)):
            covered.add((row["aggregate_type"], row["aggregate_id"]))
            counts[row["outcome"]] += 1
        missing = [outcome for outcome in ("success", "failed") if not counts[outcome]]
        entry_data = {
            "id": _new_id(cmd),
            "at": wire_time(),
            "actor_id": str(actor.actor_id),
            "code": gap_code,
            "missing_outcomes": missing,
            "missing_scopes": [scope for scope in record["scopes"]
                               if (scope["aggregate_type"], scope["aggregate_id"]) not in covered],
            "outcome_counts": dict(sorted(counts.items())),
            "source_version": source_version,
            "note": cmd.payload["note"].strip(),
        }
        record.setdefault("population_gaps", []).append({**entry_data, "sha256": digest(entry_data)})
        return self._complete(record, cmd, actor, "sample", focus_id=entry_data["id"], change=POPULATION_GAP_RECORDED)

    def _request_access(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._lead(record, actor, {"fieldwork", "evidence_ready"})
        body = access_request.request_body(cmd.payload)
        entry = access_request.add(record, body, identifier=_new_id(cmd), applicant_id=str(actor.actor_id))
        done = self._complete(record, cmd, actor, "approve", focus_id=entry["id"], change=ACCESS_REQUESTED)
        return done

    def _decide_access(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        if not record:
            raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")
        body = access_request.decision_body(cmd.payload)
        entry = access_request.decide(record, body, actor=actor)
        done = self._complete(record, cmd, actor, "approve", focus_id=entry["id"], change=ACCESS_DECIDED)
        return replace(done, response=access_request.view(record))

    def _sample(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._lead(record, actor, {"fieldwork"})
        _validate_request(cmd, "AuditSamplingRequest")
        source_id = UUID(cmd.payload["source_event_id"])
        if any(sample["source"]["id"] == str(source_id) for sample in record["samples"]):
            raise PlatformError(409, "AUDIT_SAMPLE_EXISTS")
        if len(record["samples"]) >= CAPACITY:
            raise PlatformError(409, "AUDIT_EVIDENCE_PACK_CAPACITY")
        snapshot, current = self.evidence.capture(actor, record, source_id, str(cmd.correlation_id))
        if current is not None:
            if record["samples"] and record.get("population") != current:
                raise PlatformError(409, "AUDIT_POPULATION_CHANGED")
            policy = record.get("sampling_policy")
            selected = select(current, policy)
            if str(source_id) not in selected:
                raise PlatformError(409, "AUDIT_SOURCE_NOT_SELECTED")
            if not record["samples"]:
                record["population"] = current
                record["sampling"] = {
                    "policy": policy, "source_ids": selected, "population_sha256": digest(current),
                    "selection_version": cmd.expected_version + 1,
                }
        elif record.get("sampling_policy") is not None or record.get("population"):
            raise PlatformError(409, "AUDIT_POPULATION_UNVERIFIED")
        # Only an unconfigured v4 plan can retain a standalone original.
        # It has no selection basis, cannot acquire one retroactively and cannot seal.
        sample = {
            "id": _new_id(cmd), "source": {key: snapshot[key] for key in (
                "id", "aggregate_type", "aggregate_id", "occurred_at", "action", "outcome", "classification",
            )},
            "snapshot": snapshot, "source_sha256": digest(snapshot), "captured_by": str(actor.actor_id),
            "captured_at": wire_time(), "selection_reason": cmd.payload["selection_reason"],
            "collection_minutes": cmd.payload["collection_minutes"],
        }
        record["samples"].append(sample)
        return self._complete(record, cmd, actor, "sample", focus_id=sample["id"])

    def _seal(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._lead(record, actor, {"fieldwork"})
        _validate_request(cmd, "AuditReason")
        if not record["samples"]:
            raise PlatformError(409, "AUDIT_SAMPLE_REQUIRED")
        if not record.get("population"):
            raise PlatformError(409, "AUDIT_POPULATION_UNVERIFIED")
        _, current = self.evidence.capture(actor, record, None, str(cmd.correlation_id))
        if current is None:
            raise PlatformError(409, "AUDIT_POPULATION_UNVERIFIED")
        sample_lock = lock_selection(record, current, cmd.expected_version + 1)
        samples = record["samples"]
        ready = utc_now()
        duration = ready - datetime.fromisoformat(record["created_at"])
        pack = {
            "scope_sha256": record["scope_sha256"], "sample_ids": [row["id"] for row in samples],
            "ready_at": wire_time(ready), "prepared_by": str(actor.actor_id),
            "collection_minutes": sum(row["collection_minutes"] for row in samples),
            "elapsed_seconds": max(0, duration.days * 86400 + duration.seconds), "note": cmd.payload["note"],
        }
        record.update(state="evidence_ready", sample_lock=sample_lock, evidence_pack={
            **pack, "sha256": digest({"pack": pack, "sources": [row["source_sha256"] for row in samples],
                                      "sample_lock": sample_lock}),
        })
        return self._complete(record, cmd, actor, "seal")

    def _workpaper(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._lead(record, actor, {"fieldwork", "evidence_ready"})
        _validate_request(cmd, "AuditWorkpaperRequest")
        if len(record["workpapers"]) >= 500:
            raise PlatformError(409, "AUDIT_REPORT_CAPACITY")
        body = dict(cmd.payload)
        if not body.get("sample_ids") and not body.get("missing_evidence"):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        for ref in body["sample_ids"]:
            _item(record["samples"], ref, "AUDIT_SAMPLE_NOT_FOUND")
        if "missing_evidence" in body:
            cleaned_missing = []
            for item in body["missing_evidence"]:
                kind = item["kind"].strip()
                if not kind:
                    raise PlatformError(422, "AUDIT_INVALID_REQUEST")
                entry = {"kind": kind, "status": item["status"]}
                if "note" in item:
                    note = item["note"].strip()
                    if not note:
                        raise PlatformError(422, "AUDIT_INVALID_REQUEST")
                    entry["note"] = note
                cleaned_missing.append(entry)
            body["missing_evidence"] = cleaned_missing
        if "requested_owner_id" in body:
            owners = {row["id"]: row["responsible_unit"] for row in self.directory(actor, owners=True)
                      if row["id"] not in (record["reviewer_id"], record["lead_id"])}
            owner = str(UUID(body["requested_owner_id"]))
            if owner not in owners or not body.get("missing_evidence"):
                raise PlatformError(422, "AUDIT_REMEDIATION_ASSIGNMENT_INVALID")
            body.update(requested_owner_id=owner, requested_unit=owners[owner])
        if "limitations" in body:
            body["limitations"] = body["limitations"].strip()
        paper = {"id": _new_id(cmd), "created_at": wire_time(), "created_by": str(actor.actor_id), **body}
        record["workpapers"].append(paper)
        return self._complete(record, cmd, actor, "workpaper", focus_id=paper["id"])

    def _respond_workpaper(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        if not record:
            raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")
        body = workpaper_response.request_body(cmd.payload)
        paper = _item(record["workpapers"], body["workpaper_id"], "AUDIT_WORKPAPER_NOT_FOUND")
        owned = _workpaper_owner_findings(record, paper["id"], actor)
        if not owned and not _requested_from(paper, actor):
            raise PlatformError(404, "AUDIT_WORKPAPER_NOT_FOUND")
        if str(actor.actor_id) in (record["lead_id"], record["reviewer_id"]):
            raise PlatformError(403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
        if record["state"] not in {"fieldwork", "evidence_ready"}:
            raise PlatformError(409, "AUDIT_STATE_CONFLICT")
        if owned and all(finding["state"] == "closed" for finding in owned):
            raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
        workpaper_response.add(
            paper, body, identifier=_new_id(cmd), actor_id=str(actor.actor_id),
            responsible_unit=owned[0]["responsible_unit"] if owned else paper["requested_unit"],
        )
        done = self._complete(record, cmd, actor, "workpaper", focus_id=paper["id"])
        return replace(
            done,
            response={"workpaper_responses": workpaper_response.view(record, paper, actor_id=str(actor.actor_id))},
            changed_fields=(WORKPAPER_RESPONDED,),
        )

    def _finding(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        states = {"fieldwork", "evidence_ready"}
        if "related_finding_id" in cmd.payload:
            states.add("reported")
        self._lead(record, actor, states)
        _validate_request(cmd, "AuditFindingRequest")
        if len(record["findings"]) >= 500:
            raise PlatformError(409, "AUDIT_REPORT_CAPACITY")
        body = dict(cmd.payload)
        _item(record["workpapers"], body["workpaper_id"], "AUDIT_WORKPAPER_NOT_FOUND")
        if "related_plan_id" in body and "related_finding_id" not in body:
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        if "related_finding_id" in body:
            related_id = str(UUID(body["related_finding_id"]))
            source_plan = record
            if "related_plan_id" in body:
                source_plan = self._record(actor, UUID(body["related_plan_id"]))
                _plan_visibility(source_plan, actor)
                body["related_plan_id"] = source_plan["id"]
            prior = _item(source_plan["findings"], related_id, "AUDIT_FINDING_NOT_FOUND")
            if prior["state"] != "closed":
                raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
            body["related_finding_id"] = related_id
        if body["due_on"] < utc_now().date().isoformat():
            raise PlatformError(422, "AUDIT_REMEDIATION_DUE_DATE_INVALID")
        if (body["owner_id"], body["responsible_unit"]) not in {
            (row["id"], row["responsible_unit"]) for row in self.directory(actor, owners=True)
            if row["id"] != record["reviewer_id"]
        }:
            raise PlatformError(422, "AUDIT_REMEDIATION_ASSIGNMENT_INVALID")
        row = {
            **body, "id": _new_id(cmd), "created_at": wire_time(), "created_by": str(actor.actor_id),
            "state": "open", "submissions": [], "reviews": [],
        }
        if record["state"] == "reported":
            record.setdefault("report_history", []).append(record["report"])
            record.update(state="evidence_ready", report=None)
        record["findings"].append(row)
        return self._complete(record, cmd, actor, "finding", focus_id=row["id"])

    def _remediate(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        row = _item(record["findings"], cmd.payload["finding_id"], "AUDIT_FINDING_NOT_FOUND")
        if not _owns(row, actor):
            raise PlatformError(404, "AUDIT_FINDING_NOT_FOUND")
        if record["state"] not in {"fieldwork", "evidence_ready"} or row["state"] not in {"open", "returned"}:
            raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
        raw = {key: value for key, value in cmd.payload.items() if key != "finding_id"}
        if not audit_schema("AuditRemediationRequest").is_valid(raw):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        summary = raw["summary"].strip()
        evidence_text = raw["evidence_text"].strip()
        if not summary or not evidence_text:
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        submission = {
            "id": _new_id(cmd), "actor_id": str(actor.actor_id), "at": wire_time(),
            "summary": summary, "evidence_text": evidence_text,
        }
        if "root_cause" in raw:
            root_cause = raw["root_cause"].strip()
            if not root_cause:
                raise PlatformError(422, "AUDIT_INVALID_REQUEST")
            submission["root_cause"] = root_cause
        if "corrective_actions" in raw:
            submission["corrective_actions"] = _nonblank_strings(raw["corrective_actions"])
        if "evidence_asset_ids" in raw:
            submission["evidence_asset_ids"] = [str(UUID(asset_id)) for asset_id in raw["evidence_asset_ids"]]
            ids = submission["evidence_asset_ids"]
            if ids and (len(set(ids)) != len(ids) or not self.repository.has_assets(actor.tenant_id, ids)):
                raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        if "control_period_start" in raw:
            submission["control_period_start"] = raw["control_period_start"]
        if "control_period_end" in raw:
            submission["control_period_end"] = raw["control_period_end"]
        earliest, latest = row["created_at"][:10], submission["at"][:10]
        if not earliest <= raw.get("control_period_start", earliest) <= raw.get("control_period_end", latest) <= latest:
            raise PlatformError(422, "AUDIT_INVALID_REQUEST",
                                "控制運作期間須依序填寫，限缺失建立日至提交當日（UTC）。")
        row["submissions"].append({**submission, "sha256": digest(submission)})
        row["state"] = "submitted"
        return self._complete(record, cmd, actor, "remediate", focus_id=row["id"], finding=row)

    def _review_target(self, record: dict, actor: Principal, finding_id: str) -> dict:
        self._reviewer(record, actor)
        row = _item(record["findings"], finding_id, "AUDIT_FINDING_NOT_FOUND")
        if str(actor.actor_id) == row["owner_id"]:
            raise PlatformError(403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
        if record["state"] not in {"fieldwork", "evidence_ready"} or row["state"] != "submitted":
            raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
        return row

    def _review(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        row = self._review_target(record, actor, cmd.payload["finding_id"])
        body = {key: value for key, value in cmd.payload.items() if key != "finding_id"}
        if not audit_schema("AuditFindingReview").is_valid(body) or not body["note"].strip():
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        latest = row["submissions"][-1]
        if latest["sha256"] != body["submission_sha256"]:
            raise PlatformError(409, "AUDIT_REMEDIATION_HASH_MISMATCH")
        if body["decision"] == "close":
            if body.get("unmet_conditions"):
                raise PlatformError(422, "AUDIT_INVALID_REQUEST")
            if not all(latest.get(key) for key in (
                "root_cause", "corrective_actions", "control_period_start", "control_period_end", "evidence_asset_ids"
            )) or not self.repository.has_assets(actor.tenant_id, latest["evidence_asset_ids"]):
                raise PlatformError(
                    409, "AUDIT_OPERATING_PROOF_REQUIRED",
                    "請核對根因、改善措施、控制期間及有效運作證明，複查不得結案，請退回並列出未滿足條件。",
                )
            if not body.get("recheck_sample_ids"):
                raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        elif not body.get("unmet_conditions") or body.get("recheck_sample_ids"):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        review_entry = {
            "decision": body["decision"],
            "submission_sha256": body["submission_sha256"],
            "note": body["note"].strip(),
            "at": wire_time(),
            "actor_id": str(actor.actor_id),
        }
        if "unmet_conditions" in body:
            review_entry["unmet_conditions"] = _nonblank_strings(body["unmet_conditions"])
        if "recheck_sample_ids" in body:
            review_entry["recheck_sample_ids"] = [str(UUID(sid)) for sid in body["recheck_sample_ids"]]
            ids = review_entry["recheck_sample_ids"]
            originals = {key for item in record["samples"] for key in (item["id"], item["source"]["id"])}
            if len(set(ids)) != len(ids) or originals.intersection(ids):
                raise PlatformError(422, "AUDIT_INVALID_REQUEST")
            if ids:
                review_entry["recheck_originals"] = self.evidence.recheck(
                    actor, record, row, ids, str(cmd.correlation_id),
                )
                review_entry["at"] = wire_time()
        row["state"] = "closed" if body["decision"] == "close" else "returned"
        row["reviews"].append(review_entry)
        return self._complete(record, cmd, actor, body["decision"], focus_id=row["id"])

    def _extended(self, record, cmd: Command, actor: Principal, row: dict, change: str) -> HandlerResult:
        # The published event only says that this finding changed. The audit entry names the command.
        done = self._complete(record, cmd, actor, "finding", focus_id=row["id"])
        return replace(done, response={"extension": finding_extension.view(record, row)}, changed_fields=(change,))

    def _request_extension(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        if not record:
            raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")
        body = finding_extension.request_body(cmd.payload)
        row = _item(record["findings"], body["finding_id"], "AUDIT_FINDING_NOT_FOUND")
        if not _owns(row, actor):
            raise PlatformError(404, "AUDIT_FINDING_NOT_FOUND")
        if record["state"] not in {"fieldwork", "evidence_ready"}:
            raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
        finding_extension.request(row, body, identifier=_new_id(cmd), actor_id=str(actor.actor_id))
        return self._extended(record, cmd, actor, row, REQUESTED)

    def _decide_extension(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._reviewer(record, actor)
        body = finding_extension.decision_body(cmd.payload)
        row = _item(record["findings"], body["finding_id"], "AUDIT_FINDING_NOT_FOUND")
        if str(actor.actor_id) == row["owner_id"]:
            raise PlatformError(403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
        if record["state"] not in {"fieldwork", "evidence_ready"}:
            raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
        finding_extension.decide(row, body, actor_id=str(actor.actor_id))
        return self._extended(record, cmd, actor, row, DECIDED)

    @staticmethod
    def _report_ready(record: dict, *, interim=False) -> bool:
        documented = {sample for paper in record["workpapers"] for sample in paper["sample_ids"]}
        return (
            bool(record["evidence_pack"])
            and documented == set(record["evidence_pack"]["sample_ids"])
            and (interim or all(finding["state"] == "closed" for finding in record["findings"]))
        )

    @staticmethod
    def _rate(numerator: int, denominator: int) -> str | None:
        if denominator <= 0:
            return None
        return str((Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.0001")))

    def _report(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._lead(record, actor, {"evidence_ready"})
        _validate_request(cmd, "AuditReportRequest")
        interim = cmd.payload.get("interim", False)
        if not self._report_ready(record, interim=interim):
            raise PlatformError(409, "AUDIT_REPORT_NOT_READY")
        pack = record["evidence_pack"]
        findings = record["findings"]
        summaries = [finding_extension.summary(row) for row in findings]
        total = len(findings)
        overdue_count = sum(1 for item in summaries if item["original_overdue"])
        extended_count = sum(1 for row, item in zip(findings, summaries) if item["effective_due_on"] != row["due_on"])
        start = cmd.payload.get("due_start", record["period_start"])
        end = cmd.payload.get("due_end", record["period_end"])
        if start >= end or ("due_start" in cmd.payload) != ("due_end" in cmd.payload):
            raise PlatformError(422, "AUDIT_PERIOD_INVALID")
        due = [(row, item) for row, item in zip(findings, summaries) if start <= row["due_on"] < end]
        on_time_closed_count = sum(1 for row, item in due if row["state"] == "closed" and not item["original_overdue"])
        recurrence_count = sum(1 for row in findings if row.get("related_finding_id"))
        residual_high_risk_count = sum(
            1 for row in findings if row["state"] != "closed" and row["severity"] in {"high", "critical"}
        )
        report = {
            "id": _new_id(cmd), "issued_at": wire_time(), "issued_by": str(actor.actor_id), "audience": "board",
            "scope_sha256": record["scope_sha256"], "evidence_pack_sha256": pack["sha256"],
            "sample_ids": pack["sample_ids"], "workpaper_ids": [row["id"] for row in record["workpapers"]],
            "finding_ids": [row["id"] for row in findings], "collection_minutes": pack["collection_minutes"],
            "elapsed_seconds": pack["elapsed_seconds"],
            "overdue_count": overdue_count,
            "extended_count": extended_count,
            "on_time_closed_count": on_time_closed_count,
            "due_start": start, "due_end": end, "due_count": len(due),
            "on_time_rate": self._rate(on_time_closed_count, len(due)),
            "recurrence_count": recurrence_count,
            "recurrence_rate": self._rate(recurrence_count, total),
            "residual_high_risk_count": residual_high_risk_count,
            "policy_status": "TBD",
            **cmd.payload,
        }
        report["report_sha256"] = digest({"report": report, "approval": record["approval"],
                                           "workpapers": record["workpapers"], "findings": record["findings"]})
        if interim:
            record.setdefault("report_history", []).append(report)
        else:
            record.update(state="reported", report=report)
        return self._complete(record, cmd, actor, "report", focus_id=report["id"])

    def _delivery(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        """Record supplied dispatch/receipt evidence, without making an external call."""
        self._lead(record, actor, {"evidence_ready", "reported"})
        _validate_request(cmd, "AuditReportDeliveryRequest")
        body = dict(cmd.payload)
        reports = list(record.get("report_history", ()))
        if record.get("report"):
            reports.append(record["report"])
        target = _item(reports, body["report_id"], "AUDIT_REPORT_NOT_FOUND")
        if target["report_sha256"] != body["report_sha256"]:
            raise PlatformError(409, "AUDIT_REPORT_HASH_MISMATCH")
        entries = record.setdefault("report_deliveries", [])
        prior = [entry for entry in entries if entry["report_id"] == target["id"]
                 and entry["channel"] == body["channel"]]
        if [entry["stage"] for entry in prior] != ([] if body["stage"] == "sent" else ["sent"]):
            raise PlatformError(409, "AUDIT_DELIVERY_SEQUENCE_INVALID")
        if any(entry["asset_id"] == body["asset_id"] for entry in prior) or not self.repository.has_assets(
            actor.tenant_id, [body["asset_id"]]
        ):
            raise PlatformError(422, "AUDIT_INVALID_REQUEST")
        row = {**body, "id": _new_id(cmd), "actor_id": str(actor.actor_id), "at": wire_time()}
        entries.append({**row, "sha256": digest(row)})
        return self._complete(record, cmd, actor, "report", focus_id=row["id"], change="report_delivery")
