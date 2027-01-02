"""S06.1 and S06.2 over existing M06 assignments and immutable M07 report versions."""
from __future__ import annotations

import json
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import partial
from hashlib import sha256
from threading import RLock
from typing import Any, Protocol
from uuid import NAMESPACE_URL, uuid4, uuid5

from longhao_platform.synthetic_world import AssetRecord, SyntheticWorld
from longhao_platform.types import PlatformError, Principal, utc_now
from modules.agora_review.domain import ActorContext as ReviewActorContext
from modules.agora_review.domain import DomainError as ReviewDomainError
from modules.report_signature.domain import ActorContext, ConflictError, DependencyUnavailableError, DomainError, canonical_hash, wire_time
from modules.publication.domain import ActorContext as PublicationActorContext
from modules.publication.domain import DomainError as PublicationDomainError

from modules.pantheon_intake.domain import external_ref_key
from modules.decision.research import MEMBER_REVIEW_SCOPE, SHARED_DISTRIBUTION_SCOPE
from modules.decision.research_port import hold_research
from modules.report_signature.ports import FakeCandidateLineage, FakeReviewCaseDirectory, ObjectAssetPort
from . import issues as issue_log
from .artifacts import PrivacyRules, check_file, check_private, compare, evidence, metadata, save_file, shared_asset
from .eligibility import ResearchEligibility, instrument_keys


REVIEW_ROLES = {"professional": "analyst_reviewer", "compliance": "compliance_reviewer"}
READ_ROLES = frozenset({"analyst", "research_supervisor", *REVIEW_ROLES.values()})
REVIEWABLE = {"draft", "in_review", "changes_requested"}
M06_STEPS = {
    "return_to_source": "returned", "respond_issues": "responded", "resolve_issues": "issues_resolved",
    "confirm_takeover": "taken_over", "not_adopt": "not_adopted",
}
PROVENANCE = "ux4-research-draft-provenance"
CHECKLIST = "ux4-research-review-checklist"
PUBLICATION_SCOPE = "ux4-research-publication-scope"
TAKEOVER = "ux5-research-takeover"
CLOSURE = "ux5-research-closure"
# M07 commands that must respect what was decided on the research page.
GATED = frozenset({"create_report_version", "record_report_review", "freeze_report_version", "request_analyst_signature", "verify_analyst_signature"})
UNSIGNED = REVIEWABLE | {"ready_to_sign"}


class DecisionReadPort(Protocol):
    def get_case_for_review(self, tenant_id: str, review_case_id: str, *, member_access=None) -> dict[str, Any] | None:
        """Return the authority's published DecisionCase view for this review ID."""
        ...


@dataclass(frozen=True)
class Scope:
    case: Any
    candidate: Any
    decision: dict[str, Any] | None
    source: AssetRecord | None
    customer_id: str | None = None
    # M05's own case, when this research came from a decision. Its end also ends the research.
    origin: Any = None

    @property
    def closed(self) -> bool:
        return self.case.status in {"closed", "rejected"} or bool(self.origin and self.origin.terminal)


@dataclass
class MemberAssets:
    """Command-local M07 object port. Persist the manifest under the same owner."""
    world: SyntheticWorld
    customer_id: str
    store: ObjectAssetPort
    is_fake = True

    def exists(self, tenant_id: str, asset_id: str) -> bool:
        asset = self.world.assets.get(asset_id)
        return bool(tenant_id == self.world.tenant_id and asset and asset.asset_id == asset_id
                    and asset.customer_id == self.customer_id
                    and asset.classification == "customer_confidential"
                    and asset.sha256 == self.store.sha256_of(tenant_id, asset_id)
                    and asset.sha256 == sha256(asset.content.encode()).hexdigest())

    def sha256_of(self, tenant_id: str, asset_id: str) -> str | None:
        return self.store.sha256_of(tenant_id, asset_id) if self.exists(tenant_id, asset_id) else None

    def write(self, tenant_id: str, payload: dict) -> tuple[str, str]:
        if tenant_id != self.world.tenant_id:
            raise PlatformError(403, "RESEARCH_ACCESS_DENIED", "無法寫入其他租戶的簽署包。")
        manifest = self.world.register_asset(
            "ux4-member-manifest", customer_id=self.customer_id, classification="customer_confidential",
            asset_id=str(uuid4()), content=json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                                     separators=(",", ":"), default=str),
        )
        return manifest.asset_id, manifest.sha256


def matches_advice(world: SyntheticWorld, report, advice) -> bool | None:
    """Compare the M08 record with the signed scope. None means its digest is unavailable."""
    if (not advice or advice.tenant_id != report.tenant_id or advice.id not in report.recommendation_version_ids
            or advice.source_candidate_id != report.source_candidate_id or report.id not in advice.supporting_report_version_ids
            or report.evidence_snapshot_asset_ids != report.bundle_manifest.get("evidence_snapshot_asset_ids")):
        return False
    scopes = [asset for key in report.evidence_snapshot_asset_ids
              if (asset := world.assets.get(key)) and asset.label == PUBLICATION_SCOPE]
    if not scopes:
        return not report.supersedes_version_id  # Legacy direct M07 reports have no intake draft.
    if len(scopes) != 1:
        return False
    asset = scopes[0]
    assets = world.service("M07", "service").assets
    digest = assets.sha256_of(report.tenant_id, asset.asset_id)
    if digest is None:
        return None
    if not digest == asset.sha256 == sha256(asset.content.encode()).hexdigest():
        return False
    try:
        terms = json.loads(asset.content)
        return (terms["draft_report_version_id"] == report.supersedes_version_id
                and terms["draft_report_content_sha256"] == report.report_content_sha256
                and terms["recommendation_action"] == advice.action
                and datetime.fromisoformat(terms["valid_from"]) == report.valid_from == advice.valid_from
                and datetime.fromisoformat(terms["valid_until"]) == report.valid_until == advice.valid_until
                and canonical_hash({"tenant_id": report.tenant_id, "content": terms["rationale"]}) == advice.content_sha256)
    except (KeyError, TypeError, ValueError):
        return False


class ResearchWorkbench:
    def __init__(
        self, world: SyntheticWorld, eligibility: ResearchEligibility | None = None, privacy: PrivacyRules | None = None,
    ) -> None:
        self.world = world
        self.privacy = privacy or PrivacyRules()
        self.eligibility = eligibility or ResearchEligibility(None)
        self._lock = RLock()
        self._member_assets: dict[tuple[str, str], AssetRecord] = {}
        self._pending_views: dict[tuple[str, str, str, str], str] = {}
        self._replays: dict[tuple[str, str, str, str], tuple[str, dict[str, Any], int]] = {}

    @staticmethod
    def _require_staff(principal: Principal) -> None:
        if not principal.enabled or principal.actor_type != "human" or principal.roles.isdisjoint(READ_ROLES):
            raise PlatformError(403, "RESEARCH_ACCESS_DENIED", "需要研究案件的分析或覆核權限。")

    def _binding(self, module: str):
        bound = self.world.modules.get(module)
        if bound is None:
            raise PlatformError(503, "RESEARCH_DEPENDENCY_UNAVAILABLE", "研究來源目前無法讀取。", retryable=True)
        return bound

    def _scope(self, principal: Principal, case_id: str, *, not_adopt_resume: tuple[str, str] | None = None) -> Scope:
        self._require_staff(principal)
        scope = self._case_scope(
            str(principal.tenant_id), str(principal.actor_id), principal.roles, case_id,
            not_adopt_resume=not_adopt_resume,
        )
        if scope.customer_id:
            self._report(scope)  # Validate history before workbench receipt replay.
        return scope

    def _case_scope(self, tenant, actor, roles, case_id, *, signature=False, not_adopt_resume: tuple[str, str] | None = None):
        if tenant != self.world.tenant_id:
            raise self._not_found()
        case = self._binding("M06").repository.read(lambda state: state.cases.get((tenant, case_id)))
        if case is None:
            raise self._not_found()
        professional = "analyst_reviewer" in roles and case.professional_reviewer_id in (None, actor)
        compliance = "compliance_reviewer" in roles
        if not (signature or professional or compliance or "research_supervisor" in roles
                or ("analyst" in roles and case.assignee_id == actor)):
            raise self._not_found()
        candidate = self._binding("M05").repository.read(lambda state: state.candidates.get((tenant, case.candidate_id)))
        if (candidate is None or candidate.tenant_id != tenant or case.tenant_id != tenant or case.id != case_id
                or candidate.id != case.candidate_id or candidate.review_case_id != case.id):
            raise self._not_found()
        if candidate.artifact_ref.get("kind") == "report" and (
                candidate.license_scope_ref != SHARED_DISTRIBUTION_SCOPE or not candidate.customer_distribution_allowed):
            raise self._not_found()
        port: DecisionReadPort | None = self.world.service("M05", "decision_research_read")
        license_scope = candidate.license_scope_ref
        if license_scope == MEMBER_REVIEW_SCOPE:
            if (not port or not case.assignee_id or case.stale or candidate.status != "ready"
                    or candidate.review_case_id != case.id or candidate.tenant_id != tenant
                    or candidate.id != case.candidate_id or case.tenant_id != tenant):
                raise self._not_found()
            try:
                raw = port.get_case_for_review(tenant, case.id, member_access=(actor, case.assignee_id))
            except PlatformError:
                raise self._not_found() from None
            if raw is None and not_adopt_resume is not None:
                raw = self._member_not_adopt_raw(tenant, actor, roles, case, candidate, *not_adopt_resume)
            if not raw or raw["id"] != candidate.external_event_id or raw["event"]["portfolio"]["kind"] != "member":
                raise self._not_found()
            decision = self._decision(tenant, case, license_scope, raw)
            owner = raw["event"]["portfolio"]["owner_ref"]
            source = self.world.assets.get(candidate.snapshot_asset_id)
            if (not owner or not source or source.asset_id != candidate.snapshot_asset_id
                    or source.customer_id != owner or source.classification != "customer_confidential"
                    or source.content != decision["event_sha256"]
                    or not (sha256(source.content.encode()).hexdigest() == source.sha256
                            == case.content_sha256 == candidate.content_sha256)):
                raise self._not_found()
            return Scope(case, candidate, decision, source, owner, self._origin(case))
        raw = port.get_case_for_review(tenant, case.id) if port is not None else None
        origin = self._origin(case)
        if origin and origin.terminal and origin.state != "declined":
            raise self._not_found()
        if raw is None and origin and origin.state == "declined":
            license_scope = ""  # The decision was declined. The research stays readable as history.
        decision = self._decision(tenant, case, license_scope, raw)
        if decision is not None and decision["portfolio_kind"] == "member":
            raise self._not_found()
        source = next((
            asset for key, asset in tuple(self.world.assets.items())
            if key == asset.asset_id and shared_asset(asset, case.content_sha256)
        ), None)
        return Scope(case, candidate, decision, source, None, origin)

    def _member_not_adopt_raw(
        self, tenant: str, actor: str, roles: frozenset[str], case, candidate, command: str, reason: str,
    ) -> dict[str, Any] | None:
        """Allow only the authorized original not-adopt command to reopen scope after M05 declined."""
        if not (("analyst" in roles and case.assignee_id == actor) or "research_supervisor" in roles):
            return None
        inbox = self.world.service("M05", "delivery_decisions")
        origin = self._origin(case)
        if (inbox is None or origin is None or origin.source.tenant_id != tenant
                or origin.source.kind != "member" or origin.state != "declined" or origin.conflict_pending
                or origin.id != candidate.external_event_id or origin.candidate_id != candidate.id
                or origin.review_case_id != case.id or not case.assignee_id
                or origin.assigned_analyst_id != case.assignee_id):
            return None
        now = inbox._clock()
        try:
            inbox.intake.authorize_research(
                origin.source, origin.event, now, actor, case.assignee_id, decision_case_id=origin.id,
            )
            condition = inbox.intake.check_current_source(origin.source, origin.event, now)
        except PlatformError:
            return None
        if condition is not None:
            return None
        receipt_key = (tenant, actor, f"research-decline:{command}")
        receipt = inbox.repository.read(lambda store: store.receipts.get(receipt_key))
        if receipt is None:
            return None
        expected_fingerprint = canonical_hash({"case_id": origin.id, "body": {"action": "decline", "reason": reason}})
        if receipt[0] != expected_fingerprint:
            raise PlatformError(409, "RESEARCH_IDEMPOTENCY_CONFLICT", "冪等鍵已用於其他操作。")
        return deepcopy({
            "id": origin.id, "tenant_id": origin.source.tenant_id,
            "review_case_id": origin.review_case_id, "candidate_id": origin.candidate_id,
            "state": origin.state, "conflict_pending": False,
            "linked_research": origin.linked_research, "event": origin.event,
        })

    def _origin(self, case):
        inbox = self.world.service("M05", "delivery_decisions")
        if inbox is None:
            return None
        return inbox.repository.read(lambda store: next((
            row for row in store.cases.values()
            if row.source.tenant_id == case.tenant_id and row.review_case_id == case.id
        ), None))

    def authorize_report(self, context, operation, case_id, report, versions, request, signer, store):
        """M07 keeps RBAC and CAS. Resolve confidential lineage even for receipts."""
        tenant = context.tenant_id
        ids = [request.get(key) for key in (
            "report_asset_id", "checklist_result_asset_id", "signed_asset_id", "verification_evidence_asset_id",
            "certificate_chain_asset_id", "trusted_timestamp_asset_id", "evidence_asset_id",
        )]
        ids.extend(request.get("evidence_snapshot_asset_ids", []))
        ids = [key for key in ids if key]
        shared = self._binding("M07").services["review_cases"].exists(tenant, case_id)
        if shared:
            case = self._binding("M06").repository.read(lambda state: state.cases.get((tenant, case_id)))
            if not case or (case.tenant_id, case.id) != (tenant, case_id):
                raise self._not_found()
            candidate = self._binding("M05").repository.read(lambda state: state.candidates.get((tenant, case.candidate_id)))
            if (not candidate or candidate.license_scope_ref == MEMBER_REVIEW_SCOPE
                    or request.get("source_candidate_id", case.candidate_id) != case.candidate_id
                    or any(v.source_candidate_id != case.candidate_id for v in versions)
                    or isinstance(store, MemberAssets) or (request.get("decision_scope") or {}).get("portfolio_kind") == "member"
                    or any((v.decision_scope or {}).get("portfolio_kind") == "member" for v in versions)
                    or any(self.world.assets[key].customer_id for key in ids + [v.report_asset_id for v in versions]
                           if key in self.world.assets)):
                raise self._not_found()
            self._gate(operation, case, versions, request, context, candidate, report)
            return

        # A callback retains its authenticated service identity. Only the stored
        # request can identify the grant to revalidate, never callback fields.
        signature = operation in {"request_analyst_signature", "receive_analyst_signature", "verify_analyst_signature", "revoke_signature"}
        if operation == "recover_signature":
            # Only the original signer may use the signing grant. Reviewers
            # must possess their own current member research authorization.
            signature = "analyst_signer" in context.roles and signer == context.actor_id
        elif operation == "get_report_version" and "analyst_signer" in context.roles:
            # A signer reads a member report only while it waits for a signature (S07.1), never a draft.
            # Once it is sent they follow their own request through its outcome (S07.2), not the report.
            signature = any(row.id == request["report_version_id"] and row.status == "ready_to_sign" for row in versions)
        actor = f"m07:{signer or context.actor_id}" if signature else context.actor_id
        scope = self._case_scope(tenant, actor, context.roles, case_id, signature=signature)
        if not scope.customer_id or scope.case.id != case_id:
            raise self._not_found()
        if operation in {"create_report", "create_report_version", "freeze_report_version"} and actor != scope.case.assignee_id:
            raise self._not_found()
        current, history, _ = self._report(scope)
        if report and (not current or current.id != report.id or {v.id for v in versions} != {v.id for v in history}):
            raise self._not_found()
        if operation in {"create_report", "create_report_version", "record_report_review", "replay_report_review"}:
            # Only workbench writes can pin provenance and write an owned manifest.
            if not isinstance(store, MemberAssets) or store.customer_id != scope.customer_id:
                raise self._not_found()
            if any(self.world.assets.get(key) != self._member_assets.get((case_id, key)) for key in ids):
                raise self._not_found()
        if operation == "create_report_version":
            if request["source_candidate_id"] != scope.case.candidate_id:
                raise self._not_found()
            if not request.get("research_intake_only"):
                decision = scope.decision
                expected = {key: decision[key] for key in (
                    "event_id", "event_sha256", "portfolio_kind", "portfolio_ref", "instrument", "data_at", "decided_at",
                )}
                if request.get("decision_scope") != dict(expected, decision_case_id=decision["id"]):
                    raise self._not_found()
        owned = MemberAssets(self.world, scope.customer_id, self._binding("M07").services["service"].assets)
        if any(not owned.exists(tenant, key) for key in ids):
            raise self._not_found()
        self._gate(operation, scope.case, versions, request, context, scope.candidate, report)

    def _gate(self, operation: str, case, versions, request: dict, context, candidate, report) -> None:
        """The same stops for every M07 entry, not only for the buttons on the research page."""
        if operation not in GATED or request.get("research_intake_only"):
            return
        if case.status == "rejected":
            raise ConflictError("本研究已不採用，不能再覆核、凍結或簽署。", code="research_not_adopted")
        target = next((row for row in versions if row.id == request.get("report_version_id", request.get("supersedes_version_id"))), None)
        if operation == "record_report_review":
            if (case.stale or case.status == "closed" or candidate.status != "ready"
                    or candidate.superseded_by_candidate_id):
                raise ConflictError("研究來源已失效，請重新檢視。", code="source_candidate_superseded")
            if not self._reviewer_allowed(case, context.actor_id, request["review_type"], report):
                raise ConflictError("覆核人資格、指派或利益衝突未符合要求。", code="research_reviewer_unavailable")
            if target and self._rejected(target):
                raise ConflictError("此版已不予確認，請由分析師建立新版或不採用。", code="research_version_rejected")
            # Intake drafts have no publication scope yet. Their provenance
            # pins the decision that the reviewer actually saw.
            if target and target.research_intake_only:
                origin = self._origin(case)
                if origin and self._draft_decision(target).get("event_sha256") != origin.event["payload_sha256"]:
                    raise ConflictError("決策來源已採用新版，請以新版重新覆核。", code="decision_version_changed")
            return
        if target and target.research_intake_only and operation == "freeze_report_version":
            return  # M07 refuses an unscoped draft itself.
        if operation == "freeze_report_version" and target:
            if self._invalid_approvals(case, target, request["required_review_ids"]):
                raise ConflictError("覆核人已不適任，請重新覆核。", code="research_reviewer_unavailable")
        stop = self.signing_stop(case, target, signing=operation in {"request_analyst_signature", "verify_analyst_signature"})
        if stop:
            raise ConflictError(stop[1], code=stop[0])

    def _linked_recommendations(self, version) -> bool:
        ids = set(version.recommendation_version_ids)
        if not ids or ids != {key for message in version.channel_texts for key in message["recommendation_version_ids"]}:
            return False

        def linked(state):
            return all(
                (row := state.versions.get((version.tenant_id, key))) is not None
                and (row.tenant_id, row.id, row.source_candidate_id) == (version.tenant_id, key, version.source_candidate_id)
                and matches_advice(self.world, version, row)
                for key in ids
            )

        return self._binding("M08").repository.read(linked)

    def signing_stop(self, case, version, *, signing: bool) -> tuple[str, str] | None:
        """What on the research page still stands between this version and a signature."""
        open_issues = [row for row in issue_log.unresolved(self._issues(case)) if version is None
                       or row["version_number"] is None or row["version_number"] <= version.version_number]
        if open_issues:
            return "research_issues_open", f"仍有 {len(open_issues)} 項退修問題未解決，請回研究頁處理。"
        if version and not version.research_intake_only and not self._linked_recommendations(version):
            return "research_recommendation_missing", "建議版本或報告連結不完整，請回研究頁核對發布範圍。"
        if signing and version and self._invalid_approvals(case, version, version.required_review_ids):
            return "research_reviewer_unavailable", "覆核人已不適任，請重新覆核。"
        if version is None or case.assignee_id is None:
            return None
        if self._takeover(case, version)["required"]:
            return "research_takeover_unconfirmed", "案件已改派，請由接手分析師先重新確認目前版本。"
        if self._denial(case, case.assignee_id, self._instruments(case)):
            return "research_assignee_conflict", "承辦分析師目前不適任本標的，請由研究主管改派。"
        return None

    def _rejected(self, version) -> bool:
        return self._binding("M07").repository.read(lambda state: any(
            row.tenant_id == version.tenant_id and row.report_version_id == version.id and row.decision == "reject"
            for row in state.reviews.values()))

    def _decision(self, tenant: str, case: Any, license_scope: str, raw: dict | None) -> dict[str, Any] | None:
        if raw is None:
            if license_scope == "decision_model_review":
                raise PlatformError(503, "RESEARCH_DECISION_SCOPE_PENDING", "決策來源的唯讀授權尚未接線。", retryable=True)
            return None
        if (raw["tenant_id"], raw["review_case_id"], raw["candidate_id"]) != (tenant, case.id, case.candidate_id):
            raise PlatformError(409, "RESEARCH_DECISION_SCOPE_MISMATCH", "決策案件與研究來源不一致。")
        event, portfolio = raw["event"], raw["event"]["portfolio"]
        linked = raw.get("linked_research")
        return {
            "id": raw["id"], "event_id": event["event_id"], "event_sha256": event["payload_sha256"],
            "portfolio_kind": portfolio["kind"], "portfolio_ref": portfolio["portfolio_ref"],
            "instrument": event["instrument"], "data_at": event["data_at"], "decided_at": event["decided_at"],
            "decision_type": event.get("decision_type"), "rationale": event.get("rationale"),
            "conflict_pending": raw["conflict_pending"],
            "linked_report_version_id": linked["report_version_id"] if linked else None,
        }

    @staticmethod
    def _not_found() -> PlatformError:
        return PlatformError(404, "RESEARCH_SOURCE_NOT_FOUND", "找不到可存取的研究案件或文件。")

    def _report(self, scope: Scope):
        tenant, case_id = scope.case.tenant_id, scope.case.id

        def read(state):
            candidates = [row for row in state.reports.values() if row.tenant_id == tenant and row.review_case_id == case_id]
            report = max(candidates, key=lambda row: (row.created_at, row.id), default=None)
            if report is None:
                return None, [], {}
            versions = sorted(
                (row for row in state.versions.values() if row.tenant_id == tenant and row.report_id == report.id
                 and row.source_candidate_id == scope.case.candidate_id),
                key=lambda row: row.version_number,
            )
            reviews: dict[str, list] = {version.id: [] for version in versions}
            for row in state.reviews.values():
                if row.tenant_id == tenant and row.report_version_id in reviews:
                    reviews[row.report_version_id].append(row)
            return report, versions, reviews

        report, versions, reviews = self._binding("M07").repository.read(read)
        if scope.customer_id:
            for version in versions:
                manifest = self.world.assets.get(version.bundle_manifest_asset_id)
                if (not manifest or manifest.customer_id != scope.customer_id
                        or manifest.classification != "customer_confidential"
                        or manifest.asset_id != version.bundle_manifest_asset_id
                        or not (sha256(manifest.content.encode()).hexdigest() == manifest.sha256
                                == version.bundle_manifest_sha256 == canonical_hash(version.bundle_manifest))):
                    raise self._not_found()
                ids = [version.report_asset_id, *version.evidence_snapshot_asset_ids,
                       *(row.checklist_result_asset_id for row in reviews[version.id])]
                for asset_id in ids:
                    asset = self.world.assets.get(asset_id)
                    if (not asset or asset.customer_id != scope.customer_id
                            or asset != self._member_assets.get((case_id, asset_id))
                            or asset.sha256 != sha256(asset.content.encode()).hexdigest()):
                        raise self._not_found()
                if version.report_content_sha256 != self.world.assets[version.report_asset_id].sha256:
                    raise self._not_found()
        return report, versions, reviews

    def _remember(self, scope: Scope, *assets: AssetRecord) -> None:
        if scope.customer_id:
            for asset in assets:
                self._member_assets[scope.case.id, asset.asset_id] = asset

    def _report_service(self, scope: Scope):
        service = self._binding("M07").services["service"]
        if not scope.customer_id:
            return service
        # Only this authorized command sees these lookup entries. M07 retains
        # its repository, command handlers, audit, outbox and signing authority.
        scoped = copy(service)
        scoped.assets = MemberAssets(self.world, scope.customer_id, service.assets)
        scoped.review_cases = FakeReviewCaseDirectory()
        scoped.candidates = FakeCandidateLineage()
        scoped.review_cases.add(scope.case.tenant_id, scope.case.id)
        scoped.candidates.add(scope.case.tenant_id, scope.case.candidate_id)
        return scoped

    def _available(self, scope: Scope, versions: list) -> dict[str, tuple[AssetRecord, str]]:
        result = {}
        if scope.source is not None:
            result[scope.source.asset_id] = (scope.source, "source-research.txt")
        for version in versions:
            asset = self.world.assets.get(version.report_asset_id)
            if not scope.customer_id:
                asset = shared_asset(asset, version.report_content_sha256)
            if asset is not None:
                name = asset.label if version.research_intake_only else f"report-v{version.version_number}.txt"
                result[asset.asset_id] = (asset, name)
        return result

    @staticmethod
    def _editable(scope: Scope) -> bool:
        return (
            not scope.closed and not scope.case.stale
            and scope.candidate.status == "ready" and not (scope.decision and scope.decision["conflict_pending"])
        )

    # ---- people, issues and history of one case --------------------------

    def _case_instruments(self, case, report=None) -> list[dict[str, Any]]:
        if report is None:
            report = self._binding("M07").repository.read(lambda state: max(
                (row for row in state.reports.values() if row.tenant_id == case.tenant_id and row.review_case_id == case.id),
                key=lambda row: (row.created_at, row.id), default=None))
        origin = self._origin(case)
        return [*(report.instrument_refs if report else []), *([origin.event["instrument"]] if origin else [])]

    def _instruments(self, case, report=None) -> frozenset[str]:
        return instrument_keys(self._case_instruments(case, report))

    def _denial(self, case, actor: str, instruments: frozenset[str], *, writer: bool = True) -> str | None:
        return self.eligibility.denial(case.tenant_id, actor, instruments, utc_now(), writer=writer)

    def assignee_denial(self, case, actor: str) -> str | None:
        """For M06 assignment. A case without a known instrument is checked again when it gets one."""
        return self._denial(case, actor, self._instruments(case))

    def _previous_case(self, case):
        """The case of the source version this one replaced."""
        def read(state):
            candidate = state.candidates.get((case.tenant_id, case.candidate_id))
            return state.candidates.get((case.tenant_id, candidate.supersedes_candidate_id)) if candidate else None

        previous = self._binding("M05").repository.read(read)
        if previous is None or previous.review_case_id is None:
            return None
        return self._binding("M06").repository.read(lambda state: state.cases.get((case.tenant_id, previous.review_case_id)))

    def _issues(self, case) -> list[dict[str, Any]]:
        chain, current = set(), case
        while current is not None and current.id not in chain:
            chain.add(current.id)
            current = self._previous_case(current)
        return issue_log.fold(
            entry for asset in tuple(self.world.assets.values()) if asset.label == issue_log.LABEL
            for record in [json.loads(asset.content)] if record["case_id"] in chain for entry in record["entries"]
        )

    def _record_issues(self, scope: Scope, principal: Principal, entries: list[dict[str, Any]], correlation: str) -> None:
        if entries:
            self._file(scope, principal, issue_log.LABEL, self._signed_entries(principal, entries), str(uuid4()), correlation)

    @staticmethod
    def _signed_entries(principal: Principal, entries: list[dict[str, Any]]) -> dict[str, Any]:
        now = wire_time(utc_now())
        return {"entries": [{**entry, "actor_id": str(principal.actor_id), "at": now} for entry in entries]}

    def _file(self, scope: Scope, principal: Principal, label: str, record: dict[str, Any], asset_id: str, correlation: str) -> None:
        """Keep what a step was based on. Members' research stays under the same owner."""
        self._remember(scope, self.world.register_asset(
            label, asset_id=asset_id, customer_id=scope.customer_id,
            classification="customer_confidential" if scope.customer_id else "research_confidential",
            content=json.dumps({"case_id": scope.case.id, "actor_id": str(principal.actor_id), "correlation_id": correlation,
                                **record}, ensure_ascii=False, sort_keys=True)))

    def _records(self, label: str, case) -> list[dict[str, Any]]:
        return [record for asset in tuple(self.world.assets.values()) if asset.label == label
                for record in [json.loads(asset.content)] if record["case_id"] == case.id]

    def _assignment(self, case):
        # Only successful assignments start a new handover. Answers and other case
        # changes advance the case version without invalidating this confirmation.
        return self._binding("M06").repository.read(lambda state: max((
            row for row in state.idempotency.values()
            if row.tenant_id == case.tenant_id and row.operation == "assign_review_case"
            and not row.error and row.response_value["id"] == case.id
            and row.aggregate_version is not None and row.aggregate_version <= case.version
        ), key=lambda row: row.aggregate_version, default=None))

    def _takeover(self, case, version) -> dict[str, Any]:
        """A new analyst answers for the version in use only after confirming it. Earlier reviews stay as reference."""
        latest = self._assignment(case)
        assignment = latest.aggregate_version if latest else 0
        mine = (version is None or case.assignee_id is None or
                (case.assignee_id == version.created_by and (not latest or latest.completed_at <= version.created_at)))
        confirmed = next((row for row in reversed(self._records(TAKEOVER, case)) if version is not None
                          and row.get("assignment_version") == assignment
                          and row["actor_id"] == case.assignee_id and row["version_id"] == version.id
                          and row["bundle_manifest_sha256"] == version.bundle_manifest_sha256), None)
        return {
            "required": not mine and confirmed is None and version.status in (UNSIGNED | {"signature_pending"}),
            "previous_author_id": None if mine else version.created_by,
            "confirmed_at": confirmed["confirmed_at"] if confirmed else None,
        }

    def _reviewer_allowed(self, case, actor, kind, report=None) -> bool:
        if kind == "professional" and case.professional_reviewer_id not in (None, actor):
            return False
        return not self.eligibility.denial(case.tenant_id, actor, self._instruments(case, report), utc_now(),
                                           writer=False, required_role=REVIEW_ROLES[kind])

    def _invalid_approvals(self, case, version, ids) -> bool:
        approvals = self._binding("M07").repository.read(lambda state: [
            row for key in ids if (row := state.reviews.get((case.tenant_id, key)))
            and row.report_version_id == version.id and row.decision == "approve"])
        return any(not self._reviewer_allowed(case, row.reviewer_id, row.review_type) for row in approvals)

    def _review_types(self, principal: Principal, scope: Scope, version, reviews) -> list[str]:
        actor = str(principal.actor_id)
        if (not self._editable(scope) or version.created_by == actor or version.status not in REVIEWABLE
                or self._source_changes(scope, version)
                or any(row.decision == "reject" for row in reviews)):
            return []
        return [kind for kind, role in REVIEW_ROLES.items() if role in principal.roles
                and self._reviewer_allowed(scope.case, actor, kind)]

    @staticmethod
    def _etag(scope: Scope, report) -> int:
        # Only adopted M05 replacements advance the research basis. A source
        # query or an unfinished decline must not invalidate its own retry.
        replacements = len(scope.origin.superseded_versions) if scope.origin else 0
        return replacements + scope.case.version + (report.version if report is not None else 0)

    def get(self, principal: Principal, case_id: str, selected_id: str | None = None, base_asset_id: str | None = None):
        with self._lock:
            scope = self._scope(principal, case_id)
            return self._view(principal, scope, selected_id, base_asset_id)

    def _adoption(self, principal: Principal, scope: Scope, *, preview=False) -> dict:
        case, candidate, source = scope.case, scope.candidate, scope.source
        tenant = str(principal.tenant_id)
        if "analyst" not in principal.roles or case.assignee_id != str(principal.actor_id):
            raise PlatformError(403, "RESEARCH_AUTHOR_REQUIRED", "請由案件指派的分析師確認。")
        if (scope.customer_id or candidate.producer != "pantheon" or candidate.data_scope != "research_only"
                or not candidate.customer_distribution_allowed or candidate.license_scope_ref != SHARED_DISTRIBUTION_SCOPE):
            raise PlatformError(403, "RESEARCH_LICENSE_REQUIRED", "缺少可採用的原稿授權，請回來源核對。")
        if (not self._editable(scope) or candidate.superseded_by_candidate_id or candidate.validation_failure_codes
                or case.current_report_version_id or case.status not in {"assigned", "reviewing", "changes_requested"}
                or case.artifact_ref.get("checksum_sha256", case.content_sha256) != case.content_sha256
                or case.artifact_ref.get("system") != "pantheon" or case.artifact_ref.get("external_id") != candidate.id
                or case.artifact_ref.get("kind") != "research_candidate" or case.content_sha256 != candidate.content_sha256
                or candidate.artifact_ref.get("system") != "pantheon" or candidate.artifact_ref.get("kind") != "report"
                or candidate.artifact_ref.get("external_id") != candidate.external_candidate_id
                or candidate.artifact_ref.get("version") != str(candidate.external_version)
                or candidate.artifact_ref.get("checksum_sha256", case.content_sha256) != case.content_sha256):
            raise PlatformError(409, "RESEARCH_SOURCE_CHANGED", "案件或來源版次不符，請回來源核對後重新載入。")
        service = self._report_service(scope)
        if not service.review_cases.exists(tenant, case.id) or not service.candidates.exists(tenant, candidate.id):
            raise PlatformError(409, "RESEARCH_REVIEW_NOT_READY", "案件與候選尚未交給正式研究，請回來源核對。")
        if self._denial(case, case.assignee_id, self._instruments(case)):
            raise PlatformError(409, "RESEARCH_ASSIGNEE_BLOCKED", "目前不適任本標的，請由研究主管改派合格分析師。")
        now = utc_now()
        committed = candidate.source_committed_at
        if (not candidate.source_available_at or not candidate.source_occurred_at
                or not candidate.source_available_at <= candidate.source_occurred_at <= now
                or (committed and not candidate.source_occurred_at <= committed <= now)):
            raise PlatformError(409, "RESEARCH_SOURCE_TIME", "來源時點無效，請退回補正。")
        if (not source or not source.content.strip() or not service.assets.exists(tenant, source.asset_id)
                or service.assets.sha256_of(tenant, source.asset_id) not in (None, source.sha256)):
            raise PlatformError(409, "RESEARCH_SOURCE_MISSING", "缺少可核驗的原稿全文，請退回補研究。")
        check_file("source-research.txt", source.content)
        head, rows = self._binding("M05").repository.read(lambda state: (
            state.candidate_lineage_head.get((tenant, candidate.producer, candidate.external_candidate_id)),
            [row for row in state.evidence.values() if row.tenant_id == tenant and row.candidate_id == candidate.id],
        ))
        if head != candidate.id:
            raise PlatformError(409, "RESEARCH_SOURCE_CHANGED", "來源已有新版，請重新檢視。")
        assets = dict(self.world.assets)
        by_hash = {}
        for key, asset in assets.items():
            if key == asset.asset_id and shared_asset(asset, asset.sha256):
                by_hash.setdefault(asset.sha256, asset)
        snapshots = []
        for key in (candidate.snapshot_asset_id, candidate.validated_snapshot_asset_id):
            asset = assets.get(key)
            if not asset or asset.asset_id != key or not shared_asset(asset, asset.sha256):
                raise PlatformError(409, "RESEARCH_SNAPSHOT_MISSING", "來源驗證快照缺漏，請退回補正。")
            snapshots.append({"id": key, "sha256": asset.sha256})
        attachments = []
        evidence = {row.evidence_ref: row for row in rows}
        if not candidate.raw_evidence_refs or len(evidence) != len(candidate.raw_evidence_refs):
            raise PlatformError(409, "RESEARCH_EVIDENCE_MISSING", "來源附件清單不完整，請退回補證。")
        for ref in candidate.raw_evidence_refs:
            row = evidence.pop(external_ref_key(ref), None)
            checksum = ref.get("checksum_sha256")
            file = by_hash.get(checksum)
            if (not row or not file or not file.content.strip() or row.evidence_sha256 != checksum
                    or row.license_scope != candidate.license_scope_ref or row.available_time != candidate.source_available_at
                    or row.event_time != candidate.source_occurred_at or row.snapshot_asset_id not in (None, file.asset_id)):
                raise PlatformError(409, "RESEARCH_EVIDENCE_MISSING", "附件原件、時點或授權不符，請退回補證。")
            attachments.append({"id": file.asset_id, "ref": ref, "version": row.version})
        projection = {
            "case_id": case.id, "case_version": case.version, "assignee_id": case.assignee_id,
            "candidate_id": candidate.id, "candidate_version": candidate.version, "event_id": candidate.external_event_id,
            "artifact": {**candidate.artifact_ref, "checksum_sha256": source.sha256}, "asset_id": source.asset_id,
            "available_at": wire_time(candidate.source_available_at), "created_at": wire_time(candidate.source_occurred_at),
            "committed_at": wire_time(committed) if committed else None, "license": candidate.license_scope_ref,
            "attachments": attachments, "snapshots": snapshots, "decision": scope.decision, "source": case.current_artifact_ref(),
        }
        projection["digest"] = canonical_hash(projection)
        if preview:
            for item in attachments:
                item["preview"] = assets[item["id"]].content
        return projection

    @staticmethod
    def _draft_channel_texts(signal_text: str, reserved_id: str) -> list[dict[str, Any]]:
        return [{
            "channel": "legendflow", "locale": "zh-TW", "body": signal_text,
            "body_sha256": sha256(signal_text.encode("utf-8")).hexdigest(),
            "template_version": "ux4-research-draft", "recommendation_version_ids": [reserved_id],
        }]

    @staticmethod
    def _base_version(scope: Scope, versions: list, selected, base_asset_id: str | None):
        if base_asset_id is None:
            return None
        matching = [row for row in versions if row.report_asset_id == base_asset_id]
        if selected is not None:
            prior_matches = [row for row in matching if row.version_number < selected.version_number]
            if prior_matches:
                return prior_matches[-1]
            if scope.source is not None and base_asset_id == scope.source.asset_id:
                return None
            return matching[-1] if matching else None
        if scope.source is not None and base_asset_id == scope.source.asset_id:
            return None
        return matching[-1] if matching else None

    def _view(self, principal: Principal, scope: Scope, selected_id: str | None = None, base_asset_id: str | None = None):
        report, versions, reviews = self._report(scope)
        assets = self._available(scope, versions)
        current = next((row for row in versions if report and row.id == report.current_version_id), None)
        selected = next((row for row in versions if row.id == selected_id), None) if selected_id else current
        if selected_id is not None and selected is None:
            raise self._not_found()
        preview = assets.get(selected.report_asset_id) if selected is not None else assets.get(
            scope.source.asset_id if scope.source else "",
        )
        base_version = None
        if base_asset_id is None and selected is not None:
            preceding = [row for row in versions if row.version_number < selected.version_number and row.report_asset_id in assets]
            base_version = preceding[-1] if preceding else None
            base_asset_id = base_version.report_asset_id if base_version is not None else (scope.source.asset_id if scope.source else None)
        else:
            base_version = self._base_version(scope, versions, selected, base_asset_id)
        if base_asset_id is not None and base_asset_id not in assets:
            raise self._not_found()
        base = assets.get(base_asset_id)
        issues = self._issues(scope.case)
        pending = issue_log.unresolved(issues)
        takeover = self._takeover(scope.case, current)
        current_reviews = reviews[current.id] if current else []
        value = {
            "review_case_id": scope.case.id, "candidate_id": scope.case.candidate_id, "assignee_id": scope.case.assignee_id,
            "source_ref": scope.case.current_artifact_ref(),
            "source_artifact": metadata(scope.source, "source-research.txt") if scope.source else None,
            "decision": scope.decision, "source_needs_attention": not scope.closed and not self._editable(scope),
            "report": {"id": report.id, "title": report.title, "current_version_id": report.current_version_id} if report else None,
            "versions": [self._version(row, assets, reviews[row.id]) for row in reversed(versions)],
            "selected_version_id": selected.id if selected is not None else None,
            "preview": preview[0].content if preview is not None else None,
            "comparison_base_asset_id": base_asset_id,
            "comparison": compare(
                base[0],
                preview[0],
                before_channel_texts=base_version.channel_texts if base_version is not None else (),
                after_channel_texts=selected.channel_texts if selected is not None else (),
            ) if base and preview else None,
            "allowed_upload": selected is current and self._may_write(principal, scope),
            "allowed_reviews": self._review_types(principal, scope, current, current_reviews) if current and selected == current else [],
            "allowed_publication_scope": bool(
                current and selected == current and current.research_intake_only
                and self._scope_ready_for_publication(principal, scope, current, current_reviews)
            ),
            # For an assignment by a supervisor, who reads the case only here.
            "case_version": scope.case.version,
            "due_at": scope.origin.deadline["due_at"] if scope.origin and scope.origin.deadline else None,
            "open_issues": pending, "resolved_issues": [row for row in issues if row["state"] == "resolved"],
            "download_scope": self._download_scope(scope, versions),
            # A member's own research stays under that member and is not a shared file.
            "privacy_check": None if scope.customer_id else self.privacy.to_api(),
            "source_changes": self._source_changes(scope, current),
            "continued_from": self._continued_from(scope.case),
            "takeover": takeover,
            "eligibility": self._eligibility(principal, scope),
            "review_requirement": self._requirement(scope.case, current, current_reviews),
            "signing": self._signing(principal, scope, current, current_reviews) if selected is current else None,
            "closure": self._closure(scope),
        }
        value["stage"] = self._stage(value, scope, current)
        value["allowed_actions"] = self._case_actions(
            principal, scope, current, value, self._version_states(versions)) if selected is current else []
        if not report and not scope.customer_id:
            try:
                value["adoption"] = self._adoption(principal, scope, preview=True)
            except PlatformError as exc:
                value["adoption_blocker"] = exc.detail
        # The wire contract requires a positive decimal ETag. Historical views use a
        # separate range above any sum of the row versions and adopted replacements.
        etag = self._etag(scope, report)
        return value, etag if selected is current else 10**17 + etag

    def _may_write(self, principal: Principal, scope: Scope) -> bool:
        actor = str(principal.actor_id)
        return (self._editable(scope) and scope.case.assignee_id == actor and "analyst" in principal.roles
                and not self._denial(scope.case, actor, self._instruments(scope.case)))

    def _download_scope(self, scope: Scope, versions: list) -> list[dict[str, Any]]:
        """What may leave the platform for the analyst's own tool, and what stays inside."""
        def row(role, name, asset_id, reason=None):
            return {"role": role, "name": name, "asset_id": asset_id, "downloadable": asset_id is not None, "reason": reason}

        own = "member_private" if scope.customer_id else "common_research"
        shared_source = scope.candidate.customer_distribution_allowed and scope.candidate.license_scope_ref == SHARED_DISTRIBUTION_SCOPE
        rows = [row(own, name, asset.asset_id) for asset, name in self._available(scope, versions).values()
                if not scope.source or asset.asset_id != scope.source.asset_id]
        if scope.source:
            rows.insert(0, row("common_research" if shared_source else "internal_source", "source-research.txt",
                               scope.source.asset_id, None if shared_source else "來源收件摘要，僅供核對原件"))
        attached = scope.origin.event["evidence"] if scope.origin else scope.candidate.raw_evidence_refs
        rows.extend(row("internal_source", f"來源附件 {number}", None, "僅供內部取證，沒有對外或個人工具的使用授權")
                    for number, _ in enumerate(attached, 1))
        linked = scope.decision and scope.decision["linked_report_version_id"]
        if linked:
            rows.append(row("common_research", "引用的正式研究", None, "請由正式研究版次開啟"))
        return rows

    def _draft_decision(self, version) -> dict:
        note = next((row for key in version.evidence_snapshot_asset_ids
                     if (row := self._note(key, PROVENANCE)) is not None), None)
        return (note or {}).get("decision") or {}

    def _source_changes(self, scope: Scope, current) -> dict[str, Any] | None:
        """What changed under the review, so the analyst compares it instead of only being stopped."""
        if scope.case.stale:
            found = self._replacement(scope.case)
            if found is None:
                return {"kind": "candidate", "fields": [], "comparison": None, "continue_case_id": None, "ready": False}
            new, successor = found
            old = scope.candidate
            fields = [
                {"field": name, "before": before, "after": after} for name, before, after in (
                    ("version", str(old.external_version), str(new.external_version)),
                    ("content", old.content_sha256, new.content_sha256),
                    ("data_at", wire_time(old.source_available_at), wire_time(new.source_available_at)),
                    ("created_at", wire_time(old.source_occurred_at), wire_time(new.source_occurred_at)),
                    ("license", old.license_scope_ref, new.license_scope_ref),
                ) if before != after
            ]
            files = [next((asset for asset in tuple(self.world.assets.values()) if shared_asset(asset, digest)), None)
                     for digest in (old.content_sha256, new.content_sha256)]
            return {
                "kind": "candidate", "fields": fields,
                "comparison": compare(*files) if not scope.customer_id and all(files) else None,
                "continue_case_id": successor.id if successor and successor.assignee_id == scope.case.assignee_id else None,
                "ready": bool(successor and new.status == "ready" and successor.assignee_id in (None, scope.case.assignee_id)),
            }
        before, after = self._draft_decision(current) if current else None, scope.decision
        if not before or not after or before["event_sha256"] == after["event_sha256"]:
            return None
        return {
            "kind": "decision", "comparison": None, "continue_case_id": None, "ready": True,
            "fields": [{"field": name, "before": _text(before.get(name)), "after": _text(after.get(name))}
                       for name in ("event_sha256", "decision_type", "rationale", "data_at", "decided_at")
                       if before.get(name) != after.get(name)],
        }

    def _replacement(self, case):
        candidate = self._binding("M05").repository.read(lambda state: (
            lambda old: old and state.candidates.get((case.tenant_id, old.superseded_by_candidate_id))
        )(state.candidates.get((case.tenant_id, case.candidate_id))))
        if candidate is None:
            return None
        return candidate, self._binding("M06").repository.read(lambda state: state.cases.get((case.tenant_id, candidate.review_case_id)))

    def _continued_from(self, case) -> dict[str, Any] | None:
        previous = self._previous_case(case)
        return {"review_case_id": previous.id, "candidate_id": previous.candidate_id} if previous else None

    def _eligibility(self, principal: Principal, scope: Scope) -> dict[str, Any]:
        case, instruments = scope.case, self._instruments(scope.case)
        actor = str(principal.actor_id)
        supervisor = "research_supervisor" in principal.roles
        denial = self._denial(case, case.assignee_id, instruments) if case.assignee_id else None
        available = self.eligibility.analysts(case.tenant_id, instruments, utc_now())
        return {
            "checked": bool(instruments),
            # The reader sees only their own reason. Others get a neutral result.
            "own_denial": self._denial(case, actor, instruments, writer=False),
            "assignee_state": "unassigned" if case.assignee_id is None else "blocked" if denial else "clear",
            "awaiting_qualified_analyst": not scope.closed and (case.assignee_id is None or denial is not None) and not available,
            "available_analysts": available if supervisor else [],
        }

    def _requirement(self, case, version, reviews: list) -> dict[str, Any] | None:
        if version is None:
            return None
        needed = ["professional", *(["compliance"] if version.requires_compliance_review else [])]
        last = {row.review_type: row for row in reviews}
        missing = [kind for kind in needed if kind not in last or last[kind].decision != "approve"
                   or not self._reviewer_allowed(case, last[kind].reviewer_id, kind)]
        return {
            "types": needed, "missing": missing,
            "policy_version": version.review_policy_version,
            # BIZ-RES-01 is pending. Until it is decided every report needs both reviews.
            "policy_status": "pending_approval",
        }

    def _signing(self, principal: Principal, scope: Scope, current, reviews: list) -> dict[str, Any] | None:
        if current is None or current.research_intake_only:
            return None
        stop = self.signing_stop(scope.case, current, signing=current.status == "ready_to_sign")
        if not stop and self._source_changes(scope, current):
            stop = ("decision_version_changed", "來源已更新，請比對新版後重新覆核。")
        ready = (current.status == "in_review" and self._editable(scope) and not stop
                 and not self._requirement(scope.case, current, reviews)["missing"])
        return {
            "report_version_id": current.id, "state": current.status,
            "blocker": {"code": stop[0], "detail": stop[1]} if stop else None,
            "can_freeze": ready and scope.case.assignee_id == str(principal.actor_id) and "analyst" in principal.roles,
        }

    def _closure(self, scope: Scope) -> dict[str, Any] | None:
        records = self._records(CLOSURE, scope.case)
        origin = scope.origin
        if records:
            record = records[-1]
            return {
                "status": "not_adopted", "reason": record["reason"], "actor_id": record["actor_id"],
                "effective_at": record["closed_at"], "stopped_version_ids": record["stopped_version_ids"],
                "decision_case_id": origin.id if origin else None,
                "decision_state": None if origin is None else "stopped" if origin.terminal else "awaiting_supervisor",
            }
        if origin is None or not origin.terminal:
            return None
        last = origin.timeline[-1]
        return {
            "status": "not_adopted" if origin.state == "declined" else "source_ended", "reason": last["reason"],
            "actor_id": last["actor_id"], "effective_at": last["recorded_at"], "stopped_version_ids": [],
            "decision_case_id": origin.id, "decision_state": "stopped",
        }

    @staticmethod
    def _stage(value: dict[str, Any], scope: Scope, current) -> str:
        """The one state S06.1 shows first. A stop outranks progress."""
        if scope.closed:
            return "closed"
        if value["eligibility"]["assignee_state"] == "blocked" or value["eligibility"]["awaiting_qualified_analyst"]:
            return "eligibility_blocked"
        if value["source_needs_attention"] or value["source_changes"]:
            return "source_changed"
        if current is not None and current.status in {"signature_pending", "signed"}:
            return current.status
        if value["takeover"]["required"]:
            return "takeover_required"
        if pending := value["open_issues"]:
            # Answers still need confirmation by the raising duty, including before adoption.
            return "source_insufficient" if issue_log.needs_response(pending) else "review_required"
        if current is None:
            return "original_available"
        if value["review_requirement"]["missing"]:
            return "review_required"
        if current.status == "ready_to_sign":
            return "ready_to_sign"
        return "scope_required" if current.research_intake_only else "ready_to_confirm"

    @staticmethod
    def _version_states(versions: list) -> set[str]:
        states = {row.status for row in versions}
        if any(row.signature_id is not None for row in versions):
            states.add("signed")
        return states

    def _case_actions(self, principal: Principal, scope: Scope, current, value: dict[str, Any], states: set[str]) -> list[str]:
        if not scope.closed and current is not None and current.status == "signature_pending":
            # No edits while a provider session exists. The new assignee may only attest to the pinned version.
            if "research_supervisor" in principal.roles:
                return ["reassign"]
            if value["allowed_upload"] and value["takeover"]["required"] and value["selected_version_id"] == current.id:
                return ["confirm_takeover"]
            return []
        if scope.closed or current is not None and current.status not in UNSIGNED:
            return []
        actor = str(principal.actor_id)
        assigned = "analyst" in principal.roles and scope.case.assignee_id == actor
        writer, raised = value["allowed_upload"], {row["raised_as"] for row in value["open_issues"] if row["state"] == "answered"}
        side = {"analyst"} if writer else {kind for kind, role in REVIEW_ROLES.items() if role in principal.roles}
        return [name for name, allowed in (
            ("return_to_source", writer),
            ("respond_issues", writer and issue_log.needs_response(value["open_issues"])),
            ("resolve_issues", bool(raised & side) and self._editable(scope)
             and (writer or not value["eligibility"]["own_denial"])),
            ("confirm_takeover", writer and value["takeover"]["required"] and value["selected_version_id"] == current.id),
            ("continue_on_source", assigned and scope.case.stale and value["source_changes"]["ready"]),
            # Signed or possibly signed research is withdrawn or corrected from its publication instead.
            ("not_adopt", (assigned or "research_supervisor" in principal.roles) and states.isdisjoint({"signature_pending", "signed"})),
            ("reassign", "research_supervisor" in principal.roles),
        ) if allowed]

    def _version(self, version, assets, reviews):
        file = assets.get(version.report_asset_id)
        provenance = next((
            note for asset_id in version.evidence_snapshot_asset_ids
            if (note := self._note(asset_id, PROVENANCE)) is not None
        ), None)
        return {
            "id": version.id, "version": version.version, "version_number": version.version_number,
            "state": version.status, "created_at": wire_time(version.created_at),
            "author_id": version.created_by, "change_summary": provenance["summary"] if provenance else None,
            **({"adoption": {
                "risks": provenance["confirmation"]["risks"], "audience": provenance["confirmation"]["audience"],
                "confirmed_at": provenance["confirmed_at"], "digest": provenance["adoption"]["digest"],
            }} if provenance and "adoption" in provenance else {}),
            "report_content_sha256": version.report_content_sha256, "bundle_manifest_sha256": version.bundle_manifest_sha256,
            "publication_scope_pending": version.research_intake_only,
            "decision_scope": version.decision_scope,
            "recommendation_version_ids": version.recommendation_version_ids,
            "artifact": metadata(*file) if file else None,
            "channel_texts": version.channel_texts,
            "reviews": [
                {**row.to_api(), "disposition": note["disposition"] if note else None,
                 "note": note["note"] if note else None}
                for row in reviews
                for note in [self._note(row.checklist_result_asset_id, CHECKLIST)]
            ],
        }

    def _note(self, asset_id: str, label: str):
        asset = self.world.assets.get(asset_id)
        return json.loads(asset.content) if asset and asset.label == label else None

    def _scope_ready_for_publication(self, principal: Principal, scope: Scope, version, reviews: list) -> bool:
        # The last word of each review discipline counts, on this exact draft and manifest.
        last = {row.review_type: row.decision for row in reviews
                if row.report_content_sha256 == version.report_content_sha256
                and row.bundle_manifest_sha256 == version.bundle_manifest_sha256}
        return (
            self._may_write(principal, scope) and version.status == "in_review"
            and not self._requirement(scope.case, version, reviews)["missing"] and set(last.values()) == {"approve"}
            and self.signing_stop(scope.case, version, signing=False) is None
            # A replaced decision needs a version written for it.
            and self._source_changes(scope, version) is None
        )

    def download(self, principal: Principal, case_id: str, asset_id: str, correlation: str):
        with self._lock:
            scope = self._scope(principal, case_id)
            _report, versions, _reviews = self._report(scope)
            file = self._available(scope, versions).get(asset_id)
            if file is None:
                raise self._not_found()
            self._review_service().record_artifact_download(self._review_context(principal), case_id, asset_id,
                                                            correlation_id=correlation)
            return file

    def _review_service(self):
        return self._binding("M06").services["service"]

    @staticmethod
    def _review_context(principal: Principal) -> ReviewActorContext:
        return ReviewActorContext(str(principal.tenant_id), str(principal.actor_id), principal.roles, purpose="research_workbench")

    @staticmethod
    def _context(principal: Principal) -> ActorContext:
        return ActorContext(str(principal.tenant_id), str(principal.actor_id), principal.roles, purpose="research_workbench")

    def _replay(self, principal: Principal, operation: str, request_key: str, payload: dict):
        key = (str(principal.tenant_id), str(principal.actor_id), operation, request_key)
        fingerprint = canonical_hash(payload)
        record = self._replays.get(key)
        if (record and record[0] != fingerprint) or self._pending_views.get(key, fingerprint) != fingerprint:
            raise PlatformError(409, "RESEARCH_IDEMPOTENCY_CONFLICT", "冪等鍵已用於其他操作。")
        return key, fingerprint, record

    def _committed_view(self, principal, scope, key, fingerprint, selected_id=None):
        """A committed command may need a fresh authorized read, never a second mutation."""
        replay = key in self._pending_views
        self._pending_views[key] = fingerprint
        try:
            if selected_id is None:
                case = self._binding("M06").repository.read(lambda state: state.cases[scope.case.tenant_id, scope.case.id])
                scope = replace(scope, case=case, origin=self._origin(case))
            value, etag = self._view(principal, scope, selected_id)
        except (OSError, DependencyUnavailableError) as exc:
            raise PlatformError(503, "RESEARCH_RECEIPT_PENDING", "已儲存，請用原操作重新取得結果。", retryable=True) from exc
        self._replays[key] = (fingerprint, deepcopy(value), etag)
        del self._pending_views[key]
        return value, etag, replay

    def upload(self, principal: Principal, case_id: str, body: dict, expected: int, key: str, correlation: str, *, adopt=False):
        with self._lock:
            scope = self._scope(principal, case_id)
            case = scope.case
            if "analyst" not in principal.roles or case.assignee_id != str(principal.actor_id):
                raise PlatformError(403, "RESEARCH_AUTHOR_REQUIRED", "請由案件指派的分析師上傳。")
            adoption = self._adoption(principal, scope) if adopt else None
            if adoption:
                if body["source_digest"] != adoption["digest"]:
                    raise PlatformError(409, "RESEARCH_SOURCE_CHANGED", "來源或附件已更新，請重讀原稿並重新確認。")
                if not all(body[field] is True for field in (
                    "source_confirmed", "recommendation_confirmed", "risks_confirmed", "audience_confirmed",
                )):
                    raise PlatformError(422, "RESEARCH_CONFIRMATION_REQUIRED", "請本人逐項確認來源、建議、風險與受眾。")
            replay_key, fingerprint, prior = self._replay(
                principal, "adopt" if adopt else "upload", key,
                {"case_id": case_id, **body, **({"expected": expected} if adopt else {})},
            )
            report, versions, _reviews = self._report(scope)
            if prior:
                # A receipt contains full text and comparison lines. Recheck its
                # original files against today's case scope before returning it.
                receipt = prior[1]
                available = self._available(scope, versions)
                files = [receipt["source_artifact"], *(row["artifact"] for row in receipt["versions"])]
                if (not report or report.id != receipt["report"]["id"] or case.candidate_id != receipt["candidate_id"]
                        or any(file and file["id"] not in available for file in files)):
                    raise self._not_found()
                return deepcopy(receipt), prior[2], True
            if expected != self._etag(scope, report):
                raise PlatformError(412, "RESEARCH_VERSION_STALE", "研究案件已有更新，請重新載入。")
            if scope.closed:
                raise PlatformError(409, "RESEARCH_CASE_CLOSED", "本研究已結束。新事實請由來源建立新事件，並引用原案。")
            if not self._editable(scope):
                raise PlatformError(409, "RESEARCH_SOURCE_CHANGED", "請先核對來源版本或決策隔離。")
            known = self._case_instruments(case, report) + ([body["instrument"]] if body.get("instrument") else [])
            if self._denial(case, str(principal.actor_id), instrument_keys(known)):
                raise PlatformError(409, "RESEARCH_ASSIGNEE_BLOCKED", "目前不適任本標的，請由研究主管改派合格分析師。")
            issues = self._issues(case)
            if adoption:
                if report:
                    raise PlatformError(409, "RESEARCH_REPORT_EXISTS", "已有報告，請檢視目前版本。")
                body = {**body, "filename": "source-research.txt", "content": scope.source.content,
                        "change_summary": "直接採用原稿"}
            filename, content = body["filename"], body["content"]
            check_file(filename, content)
            if not scope.customer_id:
                check_private(self.privacy, {"文件": content, "對客訊號": body["signal_text"], "修改摘要": body["change_summary"],
                               "標題": body.get("title") or ""}, frozenset(self.world.customer_links.values()))
            closing = issue_log.resolved(issues, body.get("resolved_issue_ids", []), "analyst", "採用原稿時確認已解決", None,
                                         all_required=True) if adoption else []
            answers = issue_log.answered(issues, body.get("issue_responses", []), None)
            current_id = report.current_version_id if report else None
            if current_id != body.get("base_version_id") or current_id and not any(v.id == current_id for v in versions):
                raise PlatformError(409, "RESEARCH_BASE_MISMATCH", "修訂必須基於同一來源的目前版本。")
            if report is None and not (body.get("title") and body.get("instrument")):
                raise PlatformError(422, "RESEARCH_REPORT_METADATA_REQUIRED", "第一版需要報告標題與標的。")
            if scope.decision and body.get("instrument") and any(
                body["instrument"][name] != value for name, value in scope.decision["instrument"].items()
            ):
                raise PlatformError(422, "RESEARCH_INSTRUMENT_MISMATCH", "報告標的與決策來源不符。")
            current = next((v for v in versions if v.id == current_id), None) if current_id else None
            if current is not None:
                current_file = self._available(scope, versions).get(current.report_asset_id)
                if current_file is not None:
                    candidate_asset = AssetRecord(
                        asset_id="", label=filename,
                        sha256=sha256(content.encode("utf-8")).hexdigest(),
                        content=content,
                        classification="customer_confidential" if scope.customer_id else "research_confidential",
                        customer_id=scope.customer_id,
                    )
                    diff = compare(
                        current_file[0],
                        candidate_asset,
                        before_channel_texts=current.channel_texts,
                        after_channel_texts=self._draft_channel_texts(body["signal_text"], ""),
                    )
                    if diff["before_sha256"] == diff["after_sha256"] and diff["change_count"] == 0:
                        raise PlatformError(409, "RESEARCH_UNCHANGED", "文件與訊號未改變。")
            def commit_draft():
                # Re-read assignment and base after acquiring the relay and module locks.
                current_scope = self._scope(principal, case_id)
                current_report, _, _ = self._report(current_scope)
                if (current_scope.case != case or current_report != report
                        or current_scope.decision != scope.decision or expected != self._etag(current_scope, current_report)
                        or current_scope.source != scope.source or not self._editable(current_scope)):
                    raise PlatformError(412, "RESEARCH_VERSION_STALE", "研究案件已有更新，請重新載入。")
                original_assets = set(self.world.assets)
                try:
                    with self._binding("M07").repository.draft_transaction():
                        report_id, version = self._create_version(
                            principal, scope, report, body, fingerprint, correlation, adoption)
                        made = {"version_id": version["id"], "version_number": version["version_number"]}
                        self._record_issues(scope, principal, [{**entry, **made} for entry in (*closing, *answers)], correlation)
                        result = self._view(principal, scope, version["id"])
                        assert result[0]["report"]["id"] == report_id
                        return result
                except Exception as exc:
                    # register_asset uses this same world lock, including writes
                    # that timed out after inserting but before returning the id.
                    for asset_id in self.world.assets.keys() - original_assets:
                        self.world.assets.pop(asset_id)
                        self._member_assets.pop((case_id, asset_id), None)
                    if isinstance(exc, TimeoutError):
                        raise PlatformError(503, "RESEARCH_DRAFT_UNAVAILABLE", "存證中斷，請重試原操作。", retryable=True) from exc
                    raise

            value, etag = hold_research(self.world, commit_draft)
            self._replays[replay_key] = (fingerprint, deepcopy(value), etag)
            return value, etag, False

    def _create_version(
        self, principal: Principal, scope: Scope, report, body: dict,
        fingerprint: str, correlation: str, adoption: dict | None,
    ):
        service = self._report_service(scope)
        context = self._context(principal)
        if not service.review_cases.exists(scope.case.tenant_id, scope.case.id):
            raise PlatformError(409, "RESEARCH_REVIEW_NOT_READY", "原案件尚未交給 M07 正式研究。")
        now = utc_now()
        instrument = body.get("instrument")
        try:
            if report is None:
                current = service.create_report(context, {
                    "review_case_id": scope.case.id, "title": body["title"],
                    "instrument_refs": [instrument], "report_type": "initial",
                }, idempotency_key=f"research-report:{fingerprint}", correlation_id=correlation).data
                report_id, report_version = current["id"], current["version"]
            else:
                report_id, report_version = report.id, report.version

            asset = scope.source if adoption else save_file(self.world, body["filename"], body["content"], scope.customer_id)
            evidence_record = evidence(self.world, PROVENANCE, {
                "review_case_id": scope.case.id, "source_candidate_id": scope.case.candidate_id,
                "source": scope.case.current_artifact_ref(), "decision": scope.decision,
                "base_version_id": body.get("base_version_id"), "summary": body["change_summary"],
                **({"adoption": adoption, "confirmed_at": wire_time(now),
                    "confirmation": {k: v for k, v in body.items() if k not in {"filename", "content", "resolved_issue_ids"}}} if adoption else {}),
                "actor_id": str(principal.actor_id), "correlation_id": correlation,
            }, scope.customer_id)
            self._remember(scope, asset, evidence_record)
            # The reserved ID satisfies the existing M07 draft shape. No M08
            # signal or audience is created until the fully scoped release phase.
            reserved_id = str(uuid4())
            policy = {
                "policy_id": str(uuid4()), "policy_version": "ux4-research-draft",
                "service_codes": ["RESEARCH_DRAFT_ONLY"], "required_entitlement_state": "active",
                "restriction_policy_version": "ux4-research-draft",
            }
            # A member's manifest is registered while M07 commits, so the usual order is taken first.
            version = service.create_report_version(context, report_id, {
                "source_candidate_id": scope.case.candidate_id,
                "source_artifact_ref": adoption["artifact"] if adoption else scope.case.current_artifact_ref(),
                "report_asset_id": asset.asset_id, "report_content_sha256": asset.sha256,
                "evidence_snapshot_asset_ids": [evidence_record.asset_id],
                "recommendation_version_ids": [reserved_id],
                "channel_texts": self._draft_channel_texts(body["signal_text"], reserved_id),
                "audience_policy": {**policy, "audience_policy_sha256": canonical_hash(policy)},
                "valid_from": wire_time(now), "valid_until": wire_time(now + timedelta(days=30)),
                **({"supersedes_version_id": body["base_version_id"]} if body.get("base_version_id") else {}),
            }, expected_version=report_version, idempotency_key=f"research-version:{fingerprint}",
                correlation_id=correlation, research_intake_only=True).data
        except DomainError as exc:
            raise PlatformError(exc.status, exc.code, "M07 未接受報告版本。") from exc
        return report_id, version

    def review(self, principal: Principal, case_id: str, version_id: str, body: dict, expected: int, key: str, correlation: str):
        with self._lock:
            return hold_research(self.world, partial(
                self._review, principal, case_id, version_id, body, expected, key, correlation))

    def _review(self, principal, case_id, version_id, body, expected, key, correlation):
        scope = self._scope(principal, case_id)
        kind = body["review_type"]
        if REVIEW_ROLES[kind] not in principal.roles:
            raise PlatformError(403, "RESEARCH_REVIEW_ROLE_REQUIRED", "請切換到該覆核職務。")
        report, versions, reviews = self._report(scope)
        version = next((row for row in versions if row.id == version_id), None)
        if version is None:
            raise self._not_found()
        if version.created_by == str(principal.actor_id):
            raise PlatformError(403, "RESEARCH_MAKER_CHECKER", "作者不可覆核自己的版本。")
        replay_key, fingerprint, prior = self._replay(
            principal, "review", key, {"case_id": case_id, "report_version_id": version_id, **body},
        )
        if prior:
            return deepcopy(prior[1]), prior[2], True
        if replay_key in self._pending_views:
            return self._committed_view(principal, scope, replay_key, fingerprint, version.id)
        if version.version != expected or report.current_version_id != version.id:
            raise PlatformError(412, "RESEARCH_VERSION_STALE", "報告或覆核版本已更新，請重新載入。")
        if kind not in self._review_types(principal, scope, version, reviews[version.id]):
            raise PlatformError(409, "RESEARCH_REVIEW_UNAVAILABLE", "目前來源、報告狀態或覆核人資格不可覆核。")
        if body["disposition"] == "approve" and not all(body["checklist"].values()):
            raise PlatformError(422, "RESEARCH_CHECKLIST_REQUIRED", "核可前須確認來源、數值和風險。")
        entries = self._review_entries(self._issues(scope.case), body, kind, version)
        checklist = evidence(self.world, CHECKLIST, {
            "case_id": case_id, "version_id": version.id, "manifest_sha256": version.bundle_manifest_sha256,
            "checklist": body["checklist"], "disposition": body["disposition"], "note": body["note"],
            "reviewer_id": str(principal.actor_id), "correlation_id": correlation,
        }, scope.customer_id)
        self._remember(scope, checklist)
        decision = {"approve": "approve", "reject": "reject", "return": "request_changes",
                    "request_evidence": "request_changes"}[body["disposition"]]
        context = self._context(principal)
        review_key = "research-review:" + canonical_hash([case_id, version_id, key])
        issue_asset = str(uuid4())
        try:
            if entries:
                self._file(scope, principal, issue_log.LABEL, self._signed_entries(principal, entries),
                           issue_asset, correlation)
            self._report_service(scope).record_report_review(context, version.id, {
                "review_type": kind, "decision": decision, "reason_code": f"research_{body['disposition']}",
                "report_content_sha256": version.report_content_sha256,
                "bundle_manifest_sha256": version.bundle_manifest_sha256,
                "review_policy_version": version.review_policy_version,
                "checklist_result_asset_id": checklist.asset_id,
            }, expected_version=version.version, idempotency_key=review_key, correlation_id=correlation)
        except Exception as exc:
            receipt_key = (context.tenant_id, context.actor_id, "record_report_review", review_key)
            receipt = self._binding("M07").repository.read(lambda state: state.idempotency.get(receipt_key))
            if not receipt or receipt.error or receipt.response_value.get("checklist_result_asset_id") != checklist.asset_id:
                for asset_id in (issue_asset, checklist.asset_id):
                    self.world.assets.pop(asset_id, None)
                    self._member_assets.pop((case_id, asset_id), None)
                if isinstance(exc, DomainError):
                    raise PlatformError(exc.status, exc.code, "M07 未接受此覆核。") from exc
                if isinstance(exc, TimeoutError):
                    raise PlatformError(503, "RESEARCH_REVIEW_UNAVAILABLE", "暫時無法儲存，請重試原覆核。", retryable=True) from exc
                raise
        return self._committed_view(principal, scope, replay_key, fingerprint, version.id)

    @staticmethod
    def _review_entries(issues: list[dict[str, Any]], body: dict, kind: str, version) -> list[dict[str, Any]]:
        if body["disposition"] == "approve":
            if body.get("issues"):
                raise PlatformError(422, "RESEARCH_ISSUES_OPEN", "核可時不可同時提出退修問題。")
            # A client that does not name the issues cannot close them. They stay open and block the next step.
            return [] if body.get("resolved_issue_ids") is None else issue_log.resolved(
                issues, body["resolved_issue_ids"], kind, body["note"], version, all_required=True)
        if body.get("resolved_issue_ids"):
            raise PlatformError(422, "RESEARCH_ISSUES_OPEN", "退回時請改以新的退修問題或原問題說明。")
        asked = body.get("issues") or [{"category": "other", "description": body["note"], "responsible_role": "analyst"}]
        return issue_log.raised(issues, asked, kind, version)

    # ---- steps that move the case without a new report version ------------

    def step(self, principal: Principal, case_id: str, name: str, body: dict, expected: int, key: str, correlation: str):
        """One return, answer, resolution, takeover or end, with the same receipt rules as every other command."""
        run = partial(self._step, principal, case_id, name, body, expected, key, correlation)
        # Hold the signing reservation and verification locks through both the case CAS and issue filing.
        with self._lock:
            return hold_research(self.world, run)

    def _step(self, principal: Principal, case_id: str, name: str, body: dict, expected: int, key: str, correlation: str):
        with self._lock:
            # The same words may be needed again later in the case, so the caller's key identifies the command.
            command = canonical_hash([case_id, name, key])
            scope = self._scope(
                principal, case_id,
                not_adopt_resume=(command, body["reason"]) if name == "not_adopt" else None,
            )
            replay_key, fingerprint, prior = self._replay(principal, name, key, {"case_id": case_id, **body})
            if prior:
                return deepcopy(prior[1]), prior[2], True
            if replay_key in self._pending_views:
                return self._committed_view(principal, scope, replay_key, fingerprint)
            report, versions, _reviews = self._report(scope)
            if expected != self._etag(scope, report):
                raise PlatformError(412, "RESEARCH_VERSION_STALE", "研究案件已有更新，請重新載入。")
            current = next((row for row in versions if report and row.id == report.current_version_id), None)
            view, _ = self._view(principal, scope)
            states = self._version_states(versions)
            if not (name in view["allowed_actions"] or (
                name == "not_adopt" and self._can_resume_not_adopt(principal, scope, states, command, body["reason"])
            )):
                raise self._refusal(principal, scope, current, states)
            issues, now = self._issues(scope.case), wire_time(utc_now())
            entries, label = [], issue_log.LABEL
            if name == "return_to_source":
                entries = issue_log.raised(issues, body["issues"], "analyst", current)
            elif name == "respond_issues":
                entries = issue_log.answered(issues, body["responses"], None)
            elif name == "resolve_issues":
                side = "analyst" if view["allowed_upload"] else next(
                    kind for kind, role in REVIEW_ROLES.items() if role in principal.roles)
                entries = issue_log.resolved(issues, body["issue_ids"], side, body["note"], current, all_required=False)
            elif name == "confirm_takeover":
                if body["report_version_id"] != current.id:
                    raise PlatformError(412, "RESEARCH_VERSION_STALE", "目前版本已更新，請重新檢視後確認。")
                latest = self._assignment(scope.case)
                label, record = TAKEOVER, {"assignment_version": latest.aggregate_version if latest else 0,
                                           "version_id": current.id, "bundle_manifest_sha256": current.bundle_manifest_sha256,
                                           "note": body["note"], "confirmed_at": now}
            else:
                label, record = CLOSURE, {"reason": body["reason"], "closed_at": now,
                                          "stopped_version_ids": [row.id for row in versions if row.status in UNSIGNED]}
            if label == issue_log.LABEL:
                record = self._signed_entries(principal, entries)
            # Keep the evidence asset id deterministic per command so a retried M06 step replays cleanly.
            asset_id = str(uuid5(NAMESPACE_URL, f"longhao:research-step-asset:{principal.tenant_id}:{principal.actor_id}:{command}"))
            if name == "not_adopt":
                self._stop_decision(principal, scope, body["reason"], command, correlation)
            # The relay and all readers of this case are held by hold_research.
            # Stage all step evidence before committing M06. Discard it on a failed CAS or asset write.
            context = self._review_context(principal)
            step_key = f"research-step:{command}"
            try:
                self._file(scope, principal, label, record, asset_id, correlation)
                self._review_service().record_research_step(
                    context, case_id, M06_STEPS[name], asset_id, expected_version=scope.case.version,
                    idempotency_key=step_key, correlation_id=correlation)
            except Exception as exc:
                # A lost acknowledgement after commit must never erase an open issue.
                receipt_key = (context.tenant_id, context.actor_id, "record_research_step", step_key)
                receipt = self._binding("M06").repository.read(lambda state: state.idempotency.get(receipt_key))
                committed = receipt and not receipt.error and receipt.aggregate_version == scope.case.version + 1
                if not committed:
                    self.world.assets.pop(asset_id, None)
                    self._member_assets.pop((case_id, asset_id), None)
                    if isinstance(exc, ReviewDomainError):
                        raise PlatformError(exc.status, exc.code, "研究案件未接受此操作，請重新載入。") from exc
                    if isinstance(exc, TimeoutError):
                        raise PlatformError(503, "RESEARCH_STEP_UNAVAILABLE", "暫時無法儲存，請重試原操作。", retryable=True) from exc
                    raise
            return self._committed_view(principal, scope, replay_key, fingerprint)

    def _can_resume_not_adopt(
        self, principal: Principal, scope: Scope, states: set[str], command: str, reason: str,
    ) -> bool:
        """Allow retrying the exact same not-adopt command after M05 declined but before M06 closed."""
        if (scope.case.status in {"closed", "rejected"} or scope.origin is None or scope.origin.state != "declined"
                or not states.isdisjoint({"signature_pending", "signed"})):
            return False
        actor = str(principal.actor_id)
        if not (("analyst" in principal.roles and scope.case.assignee_id == actor)
                or "research_supervisor" in principal.roles):
            return False
        inbox = self.world.service("M05", "delivery_decisions")
        if inbox is None:
            return False
        receipt_key = (str(principal.tenant_id), actor, f"research-decline:{command}")
        receipt = inbox.repository.read(lambda store: store.receipts.get(receipt_key))
        if receipt is None:
            return False
        expected_fingerprint = canonical_hash({"case_id": scope.origin.id, "body": {"action": "decline", "reason": reason}})
        if receipt[0] != expected_fingerprint:
            raise PlatformError(409, "RESEARCH_IDEMPOTENCY_CONFLICT", "冪等鍵已用於其他操作。")
        return True

    def _refusal(
        self, principal: Principal, scope: Scope, current, states: frozenset[str] | set[str] = frozenset(),
    ) -> PlatformError:
        if scope.closed:
            return PlatformError(409, "RESEARCH_CASE_CLOSED", "本研究已結束。新事實請由來源建立新事件，並引用原案。")
        if (current is not None and current.status == "signature_pending") or "signature_pending" in states:
            return PlatformError(409, "RESEARCH_SIGNATURE_PENDING", "簽署結果待查，請先查詢原簽署。")
        if (current is not None and current.status not in UNSIGNED) or "signed" in states:
            return PlatformError(409, "RESEARCH_ALREADY_SIGNED", "本版已簽署。需要更正時請上傳新版，或由發布頁辦理撤回與更正。")
        if self._editable(scope) and scope.case.assignee_id != str(principal.actor_id) and "analyst" in principal.roles:
            return PlatformError(403, "RESEARCH_AUTHOR_REQUIRED", "請由案件指派的分析師操作。")
        return PlatformError(409, "RESEARCH_ACTION_UNAVAILABLE", "目前案件狀態或職務不能執行此操作，請重新載入。")

    def _stop_decision(self, principal: Principal, scope: Scope, reason: str, key: str, correlation: str) -> None:
        """End the linked M05 decision before closing M06. Never swallow failures."""
        inbox = self.world.service("M05", "delivery_decisions")
        origin = self._origin(scope.case)
        if inbox is None or origin is None:
            return
        if origin.terminal and origin.state != "declined":
            raise self._not_found()
        inbox.act(
            principal, origin.id, {"action": "decline", "reason": reason},
            scope.origin.version if scope.origin is not None else origin.version,
            f"research-decline:{key}", correlation,
        )

    def continue_on_source(self, principal: Principal, case_id: str, expected: int, key: str, correlation: str) -> dict[str, Any]:
        """Go on with the replacement in the case M06 opened for it. The old case keeps its own history."""
        with self._lock:
            scope = self._scope(principal, case_id)
            report, _versions, _reviews = self._report(scope)
            try:
                done = self._review_service().continue_on_replacement(
                    self._review_context(principal), case_id, idempotency_key=f"research-continue:{key}", correlation_id=correlation,
                ) if expected == self._etag(scope, report) else None
            except ReviewDomainError as exc:
                raise PlatformError(exc.status, exc.code, "新版來源尚未可接續，請重新核對來源。") from exc
            if done is None:
                raise PlatformError(412, "RESEARCH_VERSION_STALE", "研究案件已有更新，請重新載入。")
            return {"review_case_id": done.data["id"], "continued_from": case_id}

    def set_publication_scope(
        self, principal: Principal, case_id: str, version_id: str, body: dict,
        expected: int, key: str, correlation: str,
    ):
        """Turn a substantively reviewed intake draft into a fresh, signable package.

        The draft never becomes signable in place.  This command snapshots the
        exact Decision event/portfolio and caller-confirmed client delivery
        scope into a *new* M07 version, then reserves its M08 recommendation
        version.  Consequently both formal reviewers must review the new
        manifest before an eligible signer can request a signature.
        """
        with self._lock:
            scope = self._scope(principal, case_id)
            report, versions, reviews = self._report(scope)
            version = next((row for row in versions if row.id == version_id), None)
            if report is None or version is None:
                raise self._not_found()
            if "analyst" not in principal.roles or scope.case.assignee_id != str(principal.actor_id):
                raise PlatformError(403, "RESEARCH_AUTHOR_REQUIRED", "請由案件指派的分析師確認發布範圍。")
            replay_key, fingerprint, prior = self._replay(
                principal, "set_publication_scope", key, {"case_id": case_id, "report_version_id": version_id, **body},
            )
            if prior:
                return deepcopy(prior[1]), prior[2], True
            # Equal payloads under different keys cannot share a commit receipt.
            command = canonical_hash({"request_key": key, "fingerprint": fingerprint})
            report_key = f"research-publication-report:{command}"
            if replay_key in self._pending_views:
                # The response may have been lost after M07 committed both links.
                receipt = self._binding("M07").repository.read(lambda state: state.idempotency.get(
                    (*replay_key[:2], "create_report_version", report_key)))
                if receipt and not receipt.error and receipt.response_value["report_id"] == report.id:
                    return self._committed_view(principal, scope, replay_key, fingerprint, receipt.response_value["id"])
            current_draft = report.current_version_id == version.id and version.research_intake_only
            if current_draft and self._source_changes(scope, version):
                raise PlatformError(409, "decision_version_changed", "決策來源已採用新版，請以新版重新覆核。")
            if expected != self._etag(scope, report):
                raise PlatformError(412, "RESEARCH_VERSION_STALE", "研究案件已有更新，請重新載入。")
            if not current_draft:
                raise PlatformError(409, "RESEARCH_SCOPE_VERSION_INVALID", "僅能確認目前的研究草稿發布範圍。")
            if not self._scope_ready_for_publication(principal, scope, version, reviews[version.id]):
                raise PlatformError(409, "RESEARCH_SUBSTANTIVE_REVIEW_REQUIRED", "需完成來源、數值與風險的獨立實質覆核。")
            decision, source = scope.decision, scope.candidate
            # Licensed research can carry advice of its own. Anything else needs the decision it answers.
            if decision is None and not (source.customer_distribution_allowed and source.license_scope_ref == SHARED_DISTRIBUTION_SCOPE
                                         and source.artifact_ref.get("kind") == "report"):
                raise PlatformError(409, "RESEARCH_DECISION_SCOPE_REQUIRED", "沒有可確認的決策事件與投組範圍。")
            if body.get("common_reading") and scope.customer_id:
                raise PlatformError(422, "RESEARCH_COMMON_READING_PRIVATE", "會員專屬研究不可開放共同閱讀。")
            if not scope.customer_id:
                check_private(self.privacy, {"對客訊號": body["signal_text"], "建議理由": body["rationale"]},
                              frozenset(self.world.customer_links.values()))
            if body["action"] != "entry" and not body.get("supersedes_recommendation_version_id"):
                raise PlatformError(422, "RESEARCH_RECOMMENDATION_LINEAGE_REQUIRED", "更新、出場、持有或更正須指定被延續的建議版本。")

            reserved_recommendation_id = str(uuid5(
                NAMESPACE_URL, f"longhao:research-publication:{scope.case.id}:{version.id}:{fingerprint}",
            ))
            policy_base = {
                "policy_id": body["audience_policy"]["policy_id"],
                "policy_version": body["audience_policy"]["policy_version"],
                "service_codes": body["audience_policy"]["service_codes"],
                "required_entitlement_state": "active",
                "restriction_policy_version": body["audience_policy"]["restriction_policy_version"],
            }
            decision_scope = {
                "decision_case_id": decision["id"], "event_id": decision["event_id"],
                "event_sha256": decision["event_sha256"], "portfolio_kind": decision["portfolio_kind"],
                "portfolio_ref": decision["portfolio_ref"], "instrument": decision["instrument"],
                "data_at": decision["data_at"], "decided_at": decision["decided_at"],
            } if decision else None
            origin_ref = {
                "system": "pantheon", "external_id": decision["event_id"], "kind": "decision_event",
                "version": "1", "checksum_sha256": decision["event_sha256"],
            } if decision else {**source.artifact_ref, "checksum_sha256": source.content_sha256}
            instrument = decision["instrument"] if decision else {
                name: report.instrument_refs[0][name] for name in ("market", "instrument_code")}
            scope_evidence_id = str(uuid5(
                NAMESPACE_URL, f"longhao:research-publication-evidence:{scope.case.id}:{version.id}:{fingerprint}",
            ))
            scope_evidence = self.world.register_asset(
                PUBLICATION_SCOPE,
                content=json.dumps({
                    "draft_report_version_id": version.id,
                    "draft_report_content_sha256": version.report_content_sha256,
                    "draft_bundle_manifest_sha256": version.bundle_manifest_sha256,
                    "decision_scope": decision_scope,
                    "client_signal": body["signal_text"], "audience_policy": policy_base,
                    "recommendation_action": body["action"], "rationale": body["rationale"],
                    "valid_from": body["valid_from"], "valid_until": body["valid_until"],
                }, ensure_ascii=False, sort_keys=True),
                classification="customer_confidential" if scope.customer_id else "research_confidential",
                customer_id=scope.customer_id, asset_id=scope_evidence_id,
            )
            self._remember(scope, scope_evidence)
            report_service = self._report_service(scope)
            publication_service = self._binding("M08").services["service"]
            report_context = self._context(principal)
            publication_context = PublicationActorContext(
                str(principal.tenant_id), str(principal.actor_id), principal.roles, purpose="research_publication_scope",
            )

            def link_recommendations(report_version_id: str) -> None:
                recommendation = publication_service.create_recommendation_version(
                    publication_context, series["id"], {
                        "action": body["action"], "rationale": body["rationale"],
                        "client_version_id": reserved_recommendation_id,
                        "supporting_report_version_ids": [report_version_id],
                        "valid_from": body["valid_from"], "valid_until": body["valid_until"],
                        "source_candidate_id": scope.case.candidate_id,
                        **({"supersedes_version_id": body["supersedes_recommendation_version_id"]}
                           if body.get("supersedes_recommendation_version_id") else {}),
                    }, expected_version=series["version"], idempotency_key=f"research-publication-version:{fingerprint}",
                    correlation_id=correlation,
                ).data
                if recommendation["id"] != reserved_recommendation_id:
                    raise PlatformError(503, "RESEARCH_PUBLICATION_LINK_UNCONFIRMED", "發布版本未保留簽章包的建議版次。", retryable=True)

            try:
                series = publication_service.create_recommendation_series(publication_context, {
                    "instrument_ref": {**instrument, "instrument_type": self._report_instrument_type(report)},
                    "strategy_scope_ref": f"{decision['portfolio_kind']}:{decision['portfolio_ref']}" if decision
                    else f"research:{source.external_candidate_id}",
                    "research_origin_ref": origin_ref,
                }, idempotency_key=f"research-publication-series:{fingerprint}", correlation_id=correlation).data
                formal = hold_research(self.world, partial(report_service.create_report_version, report_context, report.id, {
                    "source_candidate_id": scope.case.candidate_id,
                    "source_artifact_ref": origin_ref,
                    **({"decision_scope": decision_scope} if decision_scope else {}),
                    "report_asset_id": version.report_asset_id,
                    "report_content_sha256": version.report_content_sha256,
                    "evidence_snapshot_asset_ids": [*version.evidence_snapshot_asset_ids, scope_evidence.asset_id],
                    "recommendation_version_ids": [reserved_recommendation_id],
                    "channel_texts": [{
                        "channel": "legendflow", "locale": "zh-TW", "body": body["signal_text"],
                        "body_sha256": sha256(body["signal_text"].encode("utf-8")).hexdigest(),
                        "template_version": body["template_version"],
                        "recommendation_version_ids": [reserved_recommendation_id],
                    }],
                    "audience_policy": {**policy_base, "audience_policy_sha256": canonical_hash(policy_base)},
                    **({"common_reading": body["common_reading"]} if body.get("common_reading") else {}),
                    "valid_from": body["valid_from"], "valid_until": body["valid_until"],
                    "supersedes_version_id": version.id,
                }, expected_version=report.version, idempotency_key=report_key, link_recommendations=link_recommendations,
                    correlation_id=correlation)).data
            except (OSError, DependencyUnavailableError) as exc:
                self._pending_views[replay_key] = fingerprint
                raise PlatformError(503, "RESEARCH_PUBLICATION_LINK_UNCONFIRMED", "建議版本待確認，請重試原操作。", retryable=True) from exc
            except (DomainError, PublicationDomainError) as exc:
                raise PlatformError(exc.status, exc.code, "正式發布範圍未被接受。", retryable=exc.retryable) from exc
            # No receipt existed for this attempt. A successful retry just
            # committed the report for the first time.
            self._pending_views.pop(replay_key, None)
            return self._committed_view(principal, scope, replay_key, fingerprint, formal["id"])

    @staticmethod
    def _report_instrument_type(report) -> str:
        return report.instrument_refs[0]["instrument_type"]


def _text(value: Any) -> str | None:
    return None if value is None else str(value)
