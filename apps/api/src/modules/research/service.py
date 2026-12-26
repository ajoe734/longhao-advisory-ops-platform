"""Frame 05 over existing M06 assignments and immutable M07 report versions."""
from __future__ import annotations

import json
from copy import copy, deepcopy
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from threading import RLock
from typing import Any, Protocol
from uuid import NAMESPACE_URL, uuid4, uuid5

from longhao_platform.synthetic_world import AssetRecord, SyntheticWorld
from longhao_platform.types import PlatformError, Principal, utc_now
from modules.report_signature.domain import ActorContext, DomainError, canonical_hash, wire_time
from modules.publication.domain import ActorContext as PublicationActorContext
from modules.publication.domain import DomainError as PublicationDomainError

from modules.pantheon_intake.domain import external_ref_key
from modules.decision.research import MEMBER_REVIEW_SCOPE, SHARED_DISTRIBUTION_SCOPE
from modules.report_signature.ports import FakeCandidateLineage, FakeReviewCaseDirectory, ObjectAssetPort
from .artifacts import check_file, compare, evidence, metadata, save_file, shared_asset


REVIEW_ROLES = {"professional": "analyst_reviewer", "compliance": "compliance_reviewer"}
READ_ROLES = frozenset({"analyst", *REVIEW_ROLES.values()})
REVIEWABLE = {"draft", "in_review", "changes_requested"}
PROVENANCE = "ux4-research-draft-provenance"
CHECKLIST = "ux4-research-review-checklist"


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


class ResearchWorkbench:
    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world
        self._lock = RLock()
        self._member_assets: dict[tuple[str, str], AssetRecord] = {}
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

    def _scope(self, principal: Principal, case_id: str) -> Scope:
        self._require_staff(principal)
        scope = self._case_scope(str(principal.tenant_id), str(principal.actor_id), principal.roles, case_id)
        if scope.customer_id:
            self._report(scope)  # Validate history before workbench receipt replay.
        return scope

    def _case_scope(self, tenant, actor, roles, case_id, *, signature=False):
        if tenant != self.world.tenant_id:
            raise self._not_found()
        case = self._binding("M06").repository.read(lambda state: state.cases.get((tenant, case_id)))
        if case is None:
            raise self._not_found()
        professional = "analyst_reviewer" in roles and case.professional_reviewer_id in (None, actor)
        compliance = "compliance_reviewer" in roles
        if not (signature or professional or compliance or ("analyst" in roles and case.assignee_id == actor)):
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
            return Scope(case, candidate, decision, source, owner)
        raw = port.get_case_for_review(tenant, case.id) if port is not None else None
        decision = self._decision(tenant, case, license_scope, raw)
        if decision is not None and decision["portfolio_kind"] == "member":
            raise self._not_found()
        source = next((
            asset for key, asset in tuple(self.world.assets.items())
            if key == asset.asset_id and shared_asset(asset, case.content_sha256)
        ), None)
        return Scope(case, candidate, decision, source)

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
            return

        # A callback retains its authenticated service identity. Only the stored
        # request can identify the grant to revalidate, never callback fields.
        signature = operation in {"request_analyst_signature", "receive_analyst_signature", "revoke_signature"}
        if operation == "recover_signature":
            # Only the original signer may use the signing grant. Reviewers
            # must possess their own current member research authorization.
            signature = "analyst_signer" in context.roles and signer == context.actor_id
        actor = f"m07:{signer or context.actor_id}" if signature else context.actor_id
        scope = self._case_scope(tenant, actor, context.roles, case_id, signature=signature)
        if not scope.customer_id or scope.case.id != case_id:
            raise self._not_found()
        if operation in {"create_report", "create_report_version", "freeze_report_version"} and actor != scope.case.assignee_id:
            raise self._not_found()
        current, history, _ = self._report(scope)
        if report and (not current or current.id != report.id or {v.id for v in versions} != {v.id for v in history}):
            raise self._not_found()
        if operation in {"create_report", "create_report_version", "record_report_review"}:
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
            scope.case.status not in {"closed", "rejected"} and not scope.case.stale
            and scope.candidate.status == "ready" and not (scope.decision and scope.decision["conflict_pending"])
        )

    def _review_types(self, principal: Principal, scope: Scope, version) -> list[str]:
        actor = str(principal.actor_id)
        if not self._editable(scope) or version.created_by == actor or version.status not in REVIEWABLE:
            return []
        return [kind for kind, role in REVIEW_ROLES.items() if role in principal.roles
                and (kind != "professional" or scope.case.professional_reviewer_id in (None, actor))]

    @staticmethod
    def _etag(scope: Scope, report) -> int:
        return scope.case.version + (report.version if report is not None else 0)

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
        value = {
            "review_case_id": scope.case.id, "candidate_id": scope.case.candidate_id, "assignee_id": scope.case.assignee_id,
            "source_ref": scope.case.current_artifact_ref(),
            "source_artifact": metadata(scope.source, "source-research.txt") if scope.source else None,
            "decision": scope.decision, "source_needs_attention": not self._editable(scope),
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
            "allowed_upload": self._editable(scope) and scope.case.assignee_id == str(principal.actor_id) and "analyst" in principal.roles,
            "allowed_reviews": self._review_types(principal, scope, current) if current and selected == current else [],
            "allowed_publication_scope": bool(
                current and selected == current and current.research_intake_only
                and self._scope_ready_for_publication(principal, scope, current, reviews[current.id])
            ),
        }
        if not report and not scope.customer_id:
            try:
                value["adoption"] = self._adoption(principal, scope, preview=True)
            except PlatformError as exc:
                value["adoption_blocker"] = exc.detail
        return value, self._etag(scope, report)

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
        if (
            "analyst" not in principal.roles or scope.case.assignee_id != str(principal.actor_id)
            or not self._editable(scope) or version.status != "in_review"
        ):
            return False
        approved = {
            row.review_type for row in reviews
            if row.decision == "approve"
            and row.report_content_sha256 == version.report_content_sha256
            and row.bundle_manifest_sha256 == version.bundle_manifest_sha256
        }
        if not {"professional", "compliance"}.issubset(approved):
            return False
        # A prior return/rejection is material unless a later approval by the
        # same review discipline re-verified this exact draft and manifest.
        for index, row in enumerate(reviews):
            if row.decision not in {"request_changes", "reject"}:
                continue
            if not any(
                later.review_type == row.review_type and later.decision == "approve"
                and later.report_content_sha256 == version.report_content_sha256
                and later.bundle_manifest_sha256 == version.bundle_manifest_sha256
                for later in reviews[index + 1:]
            ):
                return False
        return True

    def download(self, principal: Principal, case_id: str, asset_id: str):
        with self._lock:
            scope = self._scope(principal, case_id)
            _report, versions, _reviews = self._report(scope)
            file = self._available(scope, versions).get(asset_id)
            if file is None:
                raise self._not_found()
            return file

    @staticmethod
    def _context(principal: Principal) -> ActorContext:
        return ActorContext(str(principal.tenant_id), str(principal.actor_id), principal.roles, purpose="research_workbench")

    def _replay(self, principal: Principal, operation: str, request_key: str, payload: dict):
        key = (str(principal.tenant_id), str(principal.actor_id), operation, request_key)
        fingerprint = canonical_hash(payload)
        record = self._replays.get(key)
        if record and record[0] != fingerprint:
            raise PlatformError(409, "RESEARCH_IDEMPOTENCY_CONFLICT", "冪等鍵已用於其他操作。")
        return key, fingerprint, record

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
            if not self._editable(scope):
                raise PlatformError(409, "RESEARCH_SOURCE_CHANGED", "請先核對來源版本或決策隔離。")
            if adoption:
                if report:
                    raise PlatformError(409, "RESEARCH_REPORT_EXISTS", "已有報告，請檢視目前版本。")
                body = {**body, "filename": "source-research.txt", "content": scope.source.content,
                        "change_summary": "直接採用原稿"}
            filename, content = body["filename"], body["content"]
            check_file(filename, content)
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
            report_id, version = self._create_version(principal, scope, report, body, fingerprint, correlation, adoption)
            value, etag = self._view(principal, scope, version["id"])
            assert value["report"]["id"] == report_id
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
                    "confirmation": {k: v for k, v in body.items() if k not in {"filename", "content"}}} if adoption else {}),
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
            scope = self._scope(principal, case_id)
            kind = body["review_type"]
            if REVIEW_ROLES[kind] not in principal.roles:
                raise PlatformError(403, "RESEARCH_REVIEW_ROLE_REQUIRED", "請切換到該覆核職務。")
            report, versions, _reviews = self._report(scope)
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
            if version.version != expected or report.current_version_id != version.id:
                raise PlatformError(412, "RESEARCH_VERSION_STALE", "報告或覆核版本已更新，請重新載入。")
            if kind not in self._review_types(principal, scope, version):
                raise PlatformError(409, "RESEARCH_REVIEW_UNAVAILABLE", "目前來源或報告狀態不可覆核。")
            if body["disposition"] == "approve" and not all(body["checklist"].values()):
                raise PlatformError(422, "RESEARCH_CHECKLIST_REQUIRED", "核可前須確認來源、數值和風險。")
            checklist = evidence(self.world, CHECKLIST, {
                "case_id": case_id, "version_id": version.id, "manifest_sha256": version.bundle_manifest_sha256,
                "checklist": body["checklist"], "disposition": body["disposition"], "note": body["note"],
                "reviewer_id": str(principal.actor_id), "correlation_id": correlation,
            }, scope.customer_id)
            self._remember(scope, checklist)
            decision = {"approve": "approve", "reject": "reject", "return": "request_changes",
                        "request_evidence": "request_changes"}[body["disposition"]]
            try:
                self._report_service(scope).record_report_review(self._context(principal), version.id, {
                    "review_type": kind, "decision": decision, "reason_code": f"research_{body['disposition']}",
                    "report_content_sha256": version.report_content_sha256,
                    "bundle_manifest_sha256": version.bundle_manifest_sha256,
                    "review_policy_version": version.review_policy_version,
                    "checklist_result_asset_id": checklist.asset_id,
                }, expected_version=version.version, idempotency_key=f"research-review:{fingerprint}", correlation_id=correlation)
            except DomainError as exc:
                raise PlatformError(exc.status, exc.code, "M07 未接受此覆核。") from exc
            value, etag = self._view(principal, scope, version.id)
            self._replays[replay_key] = (fingerprint, deepcopy(value), etag)
            return value, etag, False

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
            if expected != self._etag(scope, report):
                raise PlatformError(412, "RESEARCH_VERSION_STALE", "研究案件已有更新，請重新載入。")
            if report.current_version_id != version.id or not version.research_intake_only:
                raise PlatformError(409, "RESEARCH_SCOPE_VERSION_INVALID", "僅能確認目前的研究草稿發布範圍。")
            if not self._scope_ready_for_publication(principal, scope, version, reviews[version.id]):
                raise PlatformError(409, "RESEARCH_SUBSTANTIVE_REVIEW_REQUIRED", "需完成來源、數值與風險的獨立實質覆核。")
            if scope.decision is None:
                raise PlatformError(409, "RESEARCH_DECISION_SCOPE_REQUIRED", "沒有可確認的決策事件與投組範圍。")
            if body["action"] != "entry" and not body.get("supersedes_recommendation_version_id"):
                raise PlatformError(422, "RESEARCH_RECOMMENDATION_LINEAGE_REQUIRED", "更新、出場、持有或更正須指定被延續的建議版本。")

            decision = scope.decision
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
            }
            scope_evidence_id = str(uuid5(
                NAMESPACE_URL, f"longhao:research-publication-evidence:{scope.case.id}:{version.id}:{fingerprint}",
            ))
            scope_evidence = self.world.register_asset(
                "ux4-research-publication-scope",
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
            try:
                series = publication_service.create_recommendation_series(publication_context, {
                    "instrument_ref": {**decision["instrument"], "instrument_type": self._report_instrument_type(report)},
                    "strategy_scope_ref": f"{decision['portfolio_kind']}:{decision['portfolio_ref']}",
                    "research_origin_ref": {
                        "system": "pantheon", "external_id": decision["event_id"], "kind": "decision_event",
                        "version": "1", "checksum_sha256": decision["event_sha256"],
                    },
                }, idempotency_key=f"research-publication-series:{fingerprint}", correlation_id=correlation).data
                formal = report_service.create_report_version(report_context, report.id, {
                    "source_candidate_id": scope.case.candidate_id,
                    "source_artifact_ref": {
                        "system": "pantheon", "external_id": decision["event_id"], "kind": "decision_event",
                        "version": "1", "checksum_sha256": decision["event_sha256"],
                    },
                    "decision_scope": decision_scope,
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
                    "valid_from": body["valid_from"], "valid_until": body["valid_until"],
                    "supersedes_version_id": version.id,
                }, expected_version=report.version, idempotency_key=f"research-publication-report:{fingerprint}",
                    correlation_id=correlation).data
                recommendation = publication_service.create_recommendation_version(
                    publication_context, series["id"], {
                        "action": body["action"], "rationale": body["rationale"],
                        "client_version_id": reserved_recommendation_id,
                        "supporting_report_version_ids": [formal["id"]],
                        "valid_from": body["valid_from"], "valid_until": body["valid_until"],
                        "source_candidate_id": scope.case.candidate_id,
                        **({"supersedes_version_id": body["supersedes_recommendation_version_id"]}
                           if body.get("supersedes_recommendation_version_id") else {}),
                    }, expected_version=series["version"], idempotency_key=f"research-publication-version:{fingerprint}",
                    correlation_id=correlation,
                ).data
            except (DomainError, PublicationDomainError) as exc:
                raise PlatformError(exc.status, exc.code, "正式發布範圍未被接受。", retryable=exc.retryable) from exc
            if recommendation["id"] != reserved_recommendation_id:
                raise PlatformError(503, "RESEARCH_PUBLICATION_LINK_UNCONFIRMED", "發布版本未保留簽章包的建議版次。", retryable=True)
            value, etag = self._view(principal, scope, formal["id"])
            self._replays[replay_key] = (fingerprint, deepcopy(value), etag)
            return value, etag, False

    @staticmethod
    def _report_instrument_type(report) -> str:
        return report.instrument_refs[0]["instrument_type"]
