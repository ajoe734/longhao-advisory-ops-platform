"""Synthetic read and handoff adapters over the existing M05, M06, M07 and M08 modules."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from longhao_platform.synthetic_identities import PERSONAS
from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import PlatformError, Principal
from modules.agora_review.domain import ActorContext as ReviewActor, DomainError as ReviewError
from modules.pantheon_intake.domain import ActorContext, DomainError, canonical_hash, wire_time

from .service import DecisionCase

MEMBER_REVIEW_SCOPE = "decision_member_review_only"


class SyntheticResearch:
    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    def _repository(self, module_id: str) -> Any:
        binding = self.world.modules.get(module_id)
        if binding is None:
            raise PlatformError(503, "DECISION_RESEARCH_PENDING", "研究模組暫時無法使用。", retryable=True)
        return binding.repository

    def find_shared(self, case: DecisionCase, now: datetime) -> list[dict[str, Any]]:
        tenant = case.source.tenant_id
        target = case.event["instrument"]
        published = self._repository("M08").read(lambda state: {
            row.report_version_id: row for (tenant_id, _), row in state.publications.items()
            if tenant_id == tenant and row.state == "published" and row.published_at
            and row.published_at <= now < row.valid_until
        })
        m05 = self._repository("M05")
        m07 = self._repository("M07")
        results = m07.read(lambda state: [
            (version, state.reports[(tenant, version.report_id)])
            for (tenant_id, version_id), version in state.versions.items()
            if tenant_id == tenant and version_id in published and version.status == "signed"
            and version.signed_at and version.signed_at <= published[version_id].published_at
            and version.valid_from <= now < version.valid_until
            and version.signature_id == published[version_id].signature_id
            and version.bundle_manifest_sha256 == published[version_id].bundle_manifest_sha256
        ])

        def shared_assets(asset_ids: list[str]) -> bool:
            assets = [self.world.assets.get(asset_id) for asset_id in asset_ids]
            return all(row is not None and row.customer_id is None and
                       row.classification in {"internal", "research_confidential"} for row in assets)

        eligible = []
        for version, report in results:
            if (version.decision_scope or {}).get("portfolio_kind") == "member":
                continue
            if not any(all(ref.get(field) == value for field, value in target.items()) for ref in report.instrument_refs):
                continue
            source = m05.read(lambda state: state.candidates.get((tenant, version.source_candidate_id)))
            if not source or source.license_scope_ref == MEMBER_REVIEW_SCOPE or not source.customer_distribution_allowed or source.status != "ready":
                continue
            if not shared_assets([version.report_asset_id, *version.evidence_snapshot_asset_ids]):
                continue
            publication = published[version.id]
            eligible.append({
                "report_id": report.id, "report_version_id": version.id, "publication_id": publication.id,
                "title": report.title, "version_number": version.version_number,
                "report_content_sha256": version.report_content_sha256, "signed_at": wire_time(version.signed_at),
                "published_at": wire_time(publication.published_at),
            })
        return sorted(eligible, key=lambda row: (row["published_at"], row["report_version_id"]), reverse=True)[:50]

    def handoff(self, case: DecisionCase, correlation_id: str) -> tuple[str, str]:
        tenant = case.source.tenant_id
        intake = self.world.service("M05", "service")
        m06 = self._repository("M06")
        if intake is None:
            raise PlatformError(503, "DECISION_RESEARCH_PENDING", "候選接收暫時無法使用。", retryable=True)
        key = f"decision:{case.id}"
        # Only an opaque digest crosses into the unscoped legacy review queue.
        # The original event, member scope and evidence remain in Decision Inbox.
        asset = self.world.register_asset(
            key, content=case.event["payload_sha256"],
            classification="customer_confidential" if case.source.kind == "member" else "research_confidential",
            customer_id=case.source.owner_ref if case.source.kind == "member" else None,
        )
        integration = ActorContext(
            tenant, case.source.integration_actor_id, frozenset({"pantheon_adapter"}), principal_type="integration",
        )
        worker = next(persona for persona in PERSONAS if persona.key == "research-intake-service")
        validation = ActorContext(tenant, str(worker.id), worker.roles, principal_type="service")
        body = {
            "external_event_id": case.id, "origin": "persona_autonomous",
            "ticket_ref": {"system": "pantheon", "external_id": case.id, "kind": "ticket"},
            "artifact_ref": {"system": "pantheon", "external_id": case.id, "kind": "decision_receipt", "version": "1"},
            "artifact_content_sha256": asset.sha256,
            "evidence_bundle_refs": [
                {"system": "pantheon", "external_id": asset.asset_id, "kind": "decision_receipt",
                 "checksum_sha256": asset.sha256},
            ],
            "source_available_at": case.event["data_at"], "source_created_at": wire_time(case.received_at),
            "data_scope": "research_only", "provenance_snapshot_asset_id": asset.asset_id,
            "license_scope_ref": MEMBER_REVIEW_SCOPE if case.source.kind == "member" else "decision_model_review",
        }
        try:
            candidate = intake.ingest_research_candidate(
                integration, body, idempotency_key=f"{key}:ingest", correlation_id=correlation_id,
            ).data
            validation_result = intake.validate_research_candidate(
                validation, candidate["id"], {
                    "observed_content_sha256": asset.sha256, "evidence_access_confirmed": True,
                    "license_scope_confirmed": True, "source_snapshot_asset_id": asset.asset_id,
                },
                expected_version=candidate["version"], idempotency_key=f"{key}:validate", correlation_id=correlation_id,
            )
            result = validation_result.data
        except DomainError as exc:
            raise PlatformError(503, "DECISION_RESEARCH_PENDING", "候選交接未確認，請重試同一筆操作。", retryable=True) from exc
        self.world.relay()
        review_id = result.get("review_case_id")
        def in_review_queue() -> bool:
            return m06.read(lambda state: (tenant, review_id) in state.cases)

        if result["state"] == "accepted" and validation_result.idempotency_replayed and not in_review_queue():
            # Retry delivery of the already committed M05 event. M06 deduplicates
            # by the original envelope ID and keeps its normal audit trail.
            event = self._repository("M05").read(lambda state: next((
                row for row in state.outbox.values() if row.event_type == "research.candidate_validated"
                and row.tenant_id == tenant and row.aggregate_id == candidate["id"]
                and row.payload.get("validation_result") == "accepted"
            ), None))
            consumer = self.world.modules["M06"].consumer
            if event is not None and consumer is not None:
                try:
                    consumer.consume(event.envelope())
                except Exception as exc:
                    raise PlatformError(503, "DECISION_RESEARCH_PENDING", "覆核接收未確認，請重試同一筆操作。", retryable=True) from exc
        if result["state"] != "accepted" or not in_review_queue():
            raise PlatformError(503, "DECISION_RESEARCH_PENDING", "覆核接收未確認，請重試同一筆操作。", retryable=True)
        return candidate["id"], review_id

    @staticmethod
    def eligible_analysts(case: DecisionCase) -> list[dict[str, str]]:
        return [
            {"actor_id": str(persona.id), "label": persona.label}
            for persona in PERSONAS if "analyst" in persona.roles and case.source.visible_to(persona.principal())
        ]

    def assign(
        self, case: DecisionCase, principal: Principal, analyst_id: str, key: str, correlation_id: str,
    ) -> None:
        tenant = case.source.tenant_id
        m06 = self._repository("M06")
        service = self.world.service("M06", "service")
        review = m06.read(lambda state: state.cases.get((tenant, case.review_case_id)))
        if service is None or review is None:
            raise PlatformError(503, "DECISION_RESEARCH_PENDING", "覆核案件暫時無法取得。", retryable=True)
        if analyst_id not in {row["actor_id"] for row in self.eligible_analysts(case)}:
            raise PlatformError(403, "DECISION_ASSIGNEE_OUT_OF_SCOPE", "選定分析師未獲此投組授權。")
        context = ReviewActor(tenant, str(principal.actor_id), principal.roles)
        try:
            service.assign_review_case(
                context, review.id, {"assignee_id": analyst_id, "reason_code": "decision_inbox_handoff"},
                expected_version=review.version,
                idempotency_key=f"decision-assignment:{canonical_hash((case.id, key))}",
                correlation_id=correlation_id,
            )
        except ReviewError as exc:
            raise PlatformError(exc.status, exc.code, exc.detail, retryable=exc.retryable) from exc
