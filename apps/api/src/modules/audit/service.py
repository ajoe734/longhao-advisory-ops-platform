"""UC-20 plan lifecycle and transactional audit evidence indexes."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4, uuid5

from longhao_platform.bus import HandlerSpec
from longhao_platform.types import Command, HandlerResult, PendingEvent, PlatformError, Principal, utc_now

from . import finding_extension, workpaper_response
from .evidence import AUDITOR, OWNER, M14AuditEvidence, audit_schema, directory, wire_time
from .finding_extension import DECIDE_EXTENSION, DECIDED, REQUEST_EXTENSION, REQUESTED
from .repository import SyntheticPlans
from .population import CAPACITY, digest, lock_selection, select, selection_complete
from .workpaper_response import RESPOND_WORKPAPER, WORKPAPER_RESPONDED

PLAN = "audit_plan"
CREATE = "create_audit_plan"
APPROVE = "approve_audit_plan"
SAMPLE = "sample_audit_evidence"
SEAL = "seal_audit_evidence_pack"
WORKPAPER = "create_audit_workpaper"
FINDING = "create_audit_finding"
REMEDIATE = "submit_audit_remediation"
REVIEW = "review_audit_finding"
REPORT = "issue_audit_report"
# Extensions and workpaper responses stay out of published shapes until OpenAPI admits them.
_FINDING_UNPUBLISHED = {"extensions"}
_WORKPAPER_UNPUBLISHED = {"responses"}
_FINDING_PRIVATE = {"workpaper_id", "created_by", "created_at"} | _FINDING_UNPUBLISHED
_SUMMARY = ("id", "version", "title", "kind", "state", "lead_id", "reviewer_id")


def _assigned(record: dict, actor: Principal) -> bool:
    return (
        actor.enabled and actor.actor_type == "human" and AUDITOR <= actor.roles
        and str(actor.tenant_id) == record["tenant_id"]
        and str(actor.actor_id) in (record["lead_id"], record["reviewer_id"])
    )


def _owns(finding: dict, actor: Principal) -> bool:
    return OWNER <= actor.roles and str(actor.actor_id) == finding["owner_id"]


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


def _owner_view(plan: dict, finding: dict) -> dict:
    return {
        "plan_id": plan["id"], "version": plan["version"],
        **{key: value for key, value in finding.items() if key not in _FINDING_PRIVATE},
    }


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
            CREATE: self._create, APPROVE: self._approve, SAMPLE: self._sample, SEAL: self._seal,
            WORKPAPER: self._workpaper, FINDING: self._finding, REMEDIATE: self._remediate,
            REVIEW: self._review, REPORT: self._report,
            REQUEST_EXTENSION: self._request_extension, DECIDE_EXTENSION: self._decide_extension,
            RESPOND_WORKPAPER: self._respond_workpaper,
        }
        for name, handler in self.commands.items():
            self.bus.register(HandlerSpec(
                f"m14.{name}", PLAN, "M14",
                OWNER if name in {REMEDIATE, REQUEST_EXTENSION, RESPOND_WORKPAPER} else AUDITOR, handler,
            ))

    def _record(self, actor: Principal, plan_id: UUID) -> dict:
        row = self.repository.load(actor.tenant_id, plan_id)
        if row is None:
            raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")
        return row

    def read_plan(self, actor: Principal, plan_id: UUID) -> dict:
        record = self._record(actor, plan_id)
        _plan_visibility(record, actor)
        return self._view(record, actor)

    def check_access(self, actor: Principal, plan_id: UUID, finding_id: UUID | None, *,
                     workpaper_id: UUID | None = None, owner: bool) -> None:
        record = self._record(actor, plan_id)
        if owner:
            if workpaper_id is not None:
                paper = _item(record["workpapers"], str(workpaper_id), "AUDIT_WORKPAPER_NOT_FOUND")
                if not _workpaper_owner_findings(record, paper["id"], actor):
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
        if _workpaper_owner_findings(record, paper["id"], actor):
            return workpaper_response.view(record, paper, actor_id=str(actor.actor_id))
        raise PlatformError(404, "AUDIT_WORKPAPER_NOT_FOUND")

    def read_finding_extensions(self, actor: Principal, plan_id: UUID, finding_id: UUID) -> dict:
        record = self._record(actor, plan_id)
        target = _item(record["findings"], str(finding_id), "AUDIT_FINDING_NOT_FOUND")
        if not (_owns(target, actor) or _assigned(record, actor)):
            raise PlatformError(404, "AUDIT_FINDING_NOT_FOUND")
        return finding_extension.view(record, target)

    def workspace(self, actor: Principal, cursor: UUID | None, limit: int) -> dict:
        visible: list[tuple[UUID, dict]] = []
        for plan_id, plan in self.repository.plans(actor.tenant_id):
            if _assigned(plan, actor) or any(_owns(finding, actor) for finding in plan["findings"]):
                visible.append((plan_id, plan))
        visible_ids = [plan_id for plan_id, _ in visible]
        if cursor is not None and cursor not in visible_ids:
            raise PlatformError(422, "AUDIT_CURSOR_INVALID")
        start = visible_ids.index(cursor) + 1 if cursor is not None else 0
        page = visible[start:start + limit]
        auditing = AUDITOR <= actor.roles
        return {
            "plans": [{key: plan[key] for key in _SUMMARY} for _, plan in page if _assigned(plan, actor)],
            "assignments": [_owner_view(plan, finding) for _, plan in page for finding in plan["findings"] if _owns(finding, actor)],
            "reviewers": self.directory(actor, owners=False) if auditing else [],
            "owners": self.directory(actor, owners=True) if auditing else [],
            "next_cursor": str(page[-1][0]) if start + limit < len(visible) else None,
        }

    def list_sources(self, actor: Principal, plan_id: UUID, cursor: str | None, limit: int, correlation: str) -> dict:
        record = self._record(actor, plan_id)
        _plan_visibility(record, actor)
        if record["approval"] is None:
            raise PlatformError(409, "AUDIT_SCOPE_APPROVAL_REQUIRED")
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
        if status == "fieldwork" and lead:
            actions.append(SEAL if selection_complete(record) else SAMPLE)
        if status in {"fieldwork", "evidence_ready"}:
            if lead and record["samples"]:
                actions.append(WORKPAPER)
            if lead and record["workpapers"]:
                actions.append(FINDING)
            if reviewer and any(item["state"] == "submitted" for item in record["findings"]):
                actions.append(REVIEW)
        if status == "evidence_ready" and lead and self._report_ready(record):
            actions.append(REPORT)
        return {
            **{key: value for key, value in record.items()
               if key not in {"population", "sampling_policy", "sampling", "sample_lock"}},
            "samples": [{key: value for key, value in sample.items() if key != "snapshot"} for sample in record["samples"]],
            "workpapers": [{key: value for key, value in paper.items() if key not in _WORKPAPER_UNPUBLISHED}
                           for paper in record["workpapers"]],
            "findings": [{key: value for key, value in finding.items() if key not in _FINDING_UNPUBLISHED}
                         for finding in record["findings"]],
            "allowed_actions": actions,
        }

    def _complete(self, record: dict, cmd: Command, actor: Principal, action: str, *, focus_id=None, finding=None) -> HandlerResult:
        record.update(version=cmd.expected_version + 1, updated_at=wire_time())
        result = self._view(record, actor) if finding is None else {"finding": _owner_view(record, finding)}
        event = PendingEvent("audit.plan_changed", {"audit_plan_id": record["id"], "focus_id": focus_id, "action": action})
        return HandlerResult(record, (event,), result, changed_fields=(action,))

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

    def _create(self, state, cmd: Command, actor: Principal) -> HandlerResult:
        if state is not None:
            raise PlatformError(409, "AUDIT_PLAN_EXISTS")
        _validate_request(cmd, "AuditPlanRequest")
        body = dict(cmd.payload)
        body["reviewer_id"] = str(UUID(body["reviewer_id"]))
        body["scopes"] = [{**row, "aggregate_id": str(UUID(row["aggregate_id"]))} for row in body["scopes"]]
        if len(body["scopes"]) != len({(row["aggregate_type"], row["aggregate_id"]) for row in body["scopes"]}):
            raise PlatformError(422, "AUDIT_DUPLICATE_REFERENCE")
        if body["period_start"] >= body["period_end"]:
            raise PlatformError(422, "AUDIT_PERIOD_INVALID")
        if body["reviewer_id"] not in {row["id"] for row in self.directory(actor, owners=False)}:
            raise PlatformError(422, "AUDIT_REVIEWER_INVALID")
        at = wire_time()
        scope = {key: body[key] for key in ("period_start", "period_end", "scopes")}
        record = {
            **body, "id": str(cmd.aggregate_id), "tenant_id": str(actor.tenant_id), "lead_id": str(actor.actor_id),
            "created_at": at, "state": "draft", "scope_sha256": digest(scope), "policy_status": "TBD",
            "samples": [], "workpapers": [], "findings": [], "approval": None, "evidence_pack": None, "report": None,
        }
        return self._complete(record, cmd, actor, "create")

    def _approve(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._reviewer(record, actor)
        if record["state"] != "draft":
            raise PlatformError(409, "AUDIT_STATE_CONFLICT")
        _validate_request(cmd, "AuditReason")
        record.update(state="fieldwork", sampling_policy=deepcopy(self.sampling_policy), approval={
            "actor_id": str(actor.actor_id), "at": wire_time(), "scope_sha256": record["scope_sha256"],
            "note": cmd.payload["note"],
        })
        return self._complete(record, cmd, actor, "approve")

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
        if len(record["workpapers"]) >= 500:
            raise PlatformError(409, "AUDIT_REPORT_CAPACITY")
        for ref in cmd.payload["sample_ids"]:
            _item(record["samples"], ref, "AUDIT_SAMPLE_NOT_FOUND")
        paper = {"id": _new_id(cmd), "created_at": wire_time(), "created_by": str(actor.actor_id), **cmd.payload}
        record["workpapers"].append(paper)
        return self._complete(record, cmd, actor, "workpaper", focus_id=paper["id"])

    def _respond_workpaper(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        if not record:
            raise PlatformError(404, "AUDIT_PLAN_NOT_FOUND")
        body = workpaper_response.request_body(cmd.payload)
        paper = _item(record["workpapers"], body["workpaper_id"], "AUDIT_WORKPAPER_NOT_FOUND")
        owned = _workpaper_owner_findings(record, paper["id"], actor)
        if not owned:
            raise PlatformError(404, "AUDIT_WORKPAPER_NOT_FOUND")
        if str(actor.actor_id) in (record["lead_id"], record["reviewer_id"]):
            raise PlatformError(403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
        if record["state"] not in {"fieldwork", "evidence_ready"}:
            raise PlatformError(409, "AUDIT_STATE_CONFLICT")
        if all(finding["state"] == "closed" for finding in owned):
            raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
        workpaper_response.add(
            paper, body, identifier=_new_id(cmd), actor_id=str(actor.actor_id),
            responsible_unit=owned[0]["responsible_unit"],
        )
        done = self._complete(record, cmd, actor, "workpaper", focus_id=paper["id"])
        return replace(
            done,
            response={"workpaper_responses": workpaper_response.view(record, paper, actor_id=str(actor.actor_id))},
            changed_fields=(WORKPAPER_RESPONDED,),
        )

    def _finding(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._lead(record, actor, {"fieldwork", "evidence_ready"})
        if len(record["findings"]) >= 500:
            raise PlatformError(409, "AUDIT_REPORT_CAPACITY")
        body = cmd.payload
        _item(record["workpapers"], body["workpaper_id"], "AUDIT_WORKPAPER_NOT_FOUND")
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
        record["findings"].append(row)
        return self._complete(record, cmd, actor, "finding", focus_id=row["id"])

    def _remediate(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        row = _item(record["findings"], cmd.payload["finding_id"], "AUDIT_FINDING_NOT_FOUND")
        if not _owns(row, actor):
            raise PlatformError(404, "AUDIT_FINDING_NOT_FOUND")
        if record["state"] not in {"fieldwork", "evidence_ready"} or row["state"] not in {"open", "returned"}:
            raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
        submission = {
            "id": _new_id(cmd), "actor_id": str(actor.actor_id), "at": wire_time(),
            "summary": cmd.payload["summary"], "evidence_text": cmd.payload["evidence_text"],
        }
        row["submissions"].append({**submission, "sha256": digest(submission)})
        row["state"] = "submitted"
        return self._complete(record, cmd, actor, "remediate", focus_id=row["id"], finding=row)

    def _review(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._reviewer(record, actor)
        row = _item(record["findings"], cmd.payload["finding_id"], "AUDIT_FINDING_NOT_FOUND")
        if str(actor.actor_id) == row["owner_id"]:
            raise PlatformError(403, "AUDIT_INDEPENDENT_REVIEW_REQUIRED")
        if record["state"] not in {"fieldwork", "evidence_ready"} or row["state"] != "submitted":
            raise PlatformError(409, "AUDIT_FINDING_STATE_CONFLICT")
        body = {key: value for key, value in cmd.payload.items() if key != "finding_id"}
        if row["submissions"][-1]["sha256"] != body["submission_sha256"]:
            raise PlatformError(409, "AUDIT_REMEDIATION_HASH_MISMATCH")
        row["state"] = "closed" if body["decision"] == "close" else "returned"
        row["reviews"].append({**body, "at": wire_time(), "actor_id": str(actor.actor_id)})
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
    def _report_ready(record: dict) -> bool:
        documented = {sample for paper in record["workpapers"] for sample in paper["sample_ids"]}
        return (
            bool(record["evidence_pack"])
            and documented == set(record["evidence_pack"]["sample_ids"])
            and all(finding["state"] == "closed" for finding in record["findings"])
        )

    def _report(self, record, cmd: Command, actor: Principal) -> HandlerResult:
        self._lead(record, actor, {"evidence_ready"})
        if not self._report_ready(record):
            raise PlatformError(409, "AUDIT_REPORT_NOT_READY")
        pack = record["evidence_pack"]
        report = {
            "id": _new_id(cmd), "issued_at": wire_time(), "issued_by": str(actor.actor_id), "audience": "board",
            "scope_sha256": record["scope_sha256"], "evidence_pack_sha256": pack["sha256"],
            "sample_ids": pack["sample_ids"], "workpaper_ids": [row["id"] for row in record["workpapers"]],
            "finding_ids": [row["id"] for row in record["findings"]], "collection_minutes": pack["collection_minutes"],
            "elapsed_seconds": pack["elapsed_seconds"], **cmd.payload,
        }
        record.update(state="reported", report={
            **report, "report_sha256": digest({"report": report, "approval": record["approval"],
                                              "workpapers": record["workpapers"], "findings": record["findings"]}),
        })
        return self._complete(record, cmd, actor, "report", focus_id=report["id"])
