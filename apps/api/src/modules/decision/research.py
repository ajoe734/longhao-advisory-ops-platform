"""Synthetic read and handoff adapters over the existing M05, M06, M07 and M08 modules."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any, Callable

from longhao_platform.synthetic_identities import PERSONAS
from longhao_platform.synthetic_world import AssetRecord, SyntheticWorld
from longhao_platform.types import PlatformError, Principal
from modules.agora_review.domain import ActorContext as ReviewActor, DomainError as ReviewError
from modules.pantheon_intake.domain import ActorContext, DomainError, canonical_hash, wire_time
from modules.publication.ports import FrozenAudience

from .service import DecisionCase

MEMBER_REVIEW_SCOPE = "decision_member_review_only"
SHARED_DISTRIBUTION_SCOPE = "customer_distribution_licensed"
MODEL_REVIEW_SCOPE = "decision_model_review"
SUPPORT_SCOPE_KIND = "shared_research_support_scope"
SUPPORT_SCOPE_SCHEMA_VERSION = "1.0"

# BIZ-RES-01 is pending. Use only explicit validity windows and risk disclosures
# in this synthetic evidence format. Do not infer a company-wide freshness limit.

_DECISION_TYPES = frozenset({"entry", "increase", "exit", "decrease", "rebalance"})
_LONG_FORBIDDEN_DECISIONS = frozenset({"exit", "decrease"})
_SHORT_FORBIDDEN_DECISIONS = frozenset({"entry", "increase"})
_REUSABLE_PORTFOLIO_KINDS = frozenset({"model", "member"})


def _parse_utc(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _instrument_matches(ref: Any, target: dict[str, Any]) -> bool:
    return (
        isinstance(ref, dict)
        and ref.get("market") == target.get("market")
        and ref.get("instrument_code") == target.get("instrument_code")
    )


def _case_direction(case: DecisionCase) -> str | None:
    target = case.event.get("instrument")
    if not isinstance(target, dict):
        return None
    primary = next((row for row in case.changes if _instrument_matches(row.get("instrument"), target)), None)
    if primary is None:
        return None
    try:
        delta = Decimal(str(primary.get("delta_pct")))
    except (InvalidOperation, ValueError):
        return None
    if delta > 0:
        return "long"
    if delta < 0:
        return "short"
    return None


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _non_empty_str_list(value: Any) -> list[str] | None:
    if not isinstance(value, list) or not value or not all(_non_empty_str(item) for item in value):
        return None
    return list(value)


def _valid_audience_policy(policy: Any) -> bool:
    if not isinstance(policy, dict):
        return False
    if policy.get("required_entitlement_state") != "active":
        return False
    if _non_empty_str_list(policy.get("service_codes")) is None:
        return False
    if not _non_empty_str(policy.get("policy_version")) or not _non_empty_str(policy.get("restriction_policy_version")):
        return False
    digest = policy.get("audience_policy_sha256")
    if not _non_empty_str(digest):
        return False
    material = {key: value for key, value in policy.items() if key != "audience_policy_sha256"}
    return digest == canonical_hash(material)


def _valid_bundle_manifest(version: Any, signature: Any) -> bool:
    manifest = getattr(version, "bundle_manifest", None)
    if not isinstance(manifest, dict):
        return False
    if canonical_hash(manifest) != version.bundle_manifest_sha256 or version.bundle_manifest_sha256 != signature.bundle_sha256:
        return False
    if not version.recommendation_version_ids or not version.evidence_snapshot_asset_ids:
        return False
    return (
        manifest.get("report_asset_id") == version.report_asset_id
        and manifest.get("report_content_sha256") == signature.content_sha256 == version.report_content_sha256
        and manifest.get("valid_from") == wire_time(version.valid_from)
        and manifest.get("valid_until") == wire_time(version.valid_until)
        and manifest.get("decision_scope") == version.decision_scope
        and manifest.get("audience_policy") == version.audience_policy
        and manifest.get("recommendation_version_ids") == sorted(set(version.recommendation_version_ids))
        and manifest.get("evidence_snapshot_asset_ids") == sorted(set(version.evidence_snapshot_asset_ids))
    )


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Ambiguous support evidence")
    return fields


def _invalid_constant(value: str) -> None:
    raise ValueError("Invalid JSON number")


def _extract_support_scope(evidence_assets: list[AssetRecord], target: dict[str, Any]) -> dict[str, Any] | None:
    """Extract the single structured support-scope document for ``target``.

    Any malformed JSON tagged as ``SUPPORT_SCOPE_KIND`` or multiple conflicting
    support-scope documents for the same instrument fail closed.
    """
    match = None
    for asset in evidence_assets:
        text = asset.content.strip()
        if not text.startswith("{") and SUPPORT_SCOPE_KIND not in text:
            continue
        try:
            doc = json.loads(text, object_pairs_hook=_unique_fields, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            if SUPPORT_SCOPE_KIND in text:
                return None
            continue
        if not isinstance(doc, dict):
            return None
        if doc.get("kind") != SUPPORT_SCOPE_KIND:
            continue
        instrument = doc.get("instrument")
        if not isinstance(instrument, dict) or not all(
            _non_empty_str(instrument.get(field)) for field in ("market", "instrument_code")
        ):
            return None
        if _instrument_matches(instrument, target):
            if match is not None:
                return None
            match = doc
    return match


def _support_scope_valid(
    doc: dict[str, Any],
    *,
    case: DecisionCase,
    case_dir: str,
    case_decided_at: datetime,
    now: datetime,
    version: Any,
    report: Any,
    source: Any,
    publication: Any,
    target_recs: list[Any],
) -> bool:
    if doc.get("schema_version") != SUPPORT_SCOPE_SCHEMA_VERSION:
        return False

    # 1. Direction & decision-type alignment
    direction = doc.get("direction")
    if direction != case_dir:
        return False
    supported_types = _non_empty_str_list(doc.get("supported_decision_types"))
    if supported_types is None or not set(supported_types) <= _DECISION_TYPES:
        return False
    if direction == "long" and set(supported_types) & _LONG_FORBIDDEN_DECISIONS:
        return False
    if direction == "short" and set(supported_types) & _SHORT_FORBIDDEN_DECISIONS:
        return False
    decision_type = case.event.get("decision_type")
    if decision_type not in supported_types:
        return False
    if direction == "long" and report.report_type == "exit":
        return False
    for rec in target_recs:
        if rec.action == "hold":
            return False
        if direction == "long" and rec.action == "exit":
            return False
        if direction == "short" and rec.action == "entry":
            return False

    # 2. Key assumptions validity (status + active window)
    assumptions = doc.get("assumptions")
    if not isinstance(assumptions, list) or not assumptions:
        return False
    for item in assumptions:
        if not isinstance(item, dict):
            return False
        if not _non_empty_str(item.get("id")) or not _non_empty_str(item.get("statement")):
            return False
        if item.get("status") != "active":
            return False
        item_until = _parse_utc(item.get("valid_until"))
        if item_until is None or not (now < item_until and case_decided_at < item_until):
            return False
        if "valid_from" in item and item["valid_from"] is not None:
            item_from = _parse_utc(item["valid_from"])
            if item_from is None or not (item_from <= now and item_from < item_until):
                return False

    # 3. Timing & freshness
    as_of = _parse_utc(doc.get("as_of"))
    valid_until = _parse_utc(doc.get("valid_until"))
    if as_of is None or valid_until is None:
        return False
    if not (as_of <= version.signed_at and as_of <= now and as_of < valid_until and now < valid_until and case_decided_at < valid_until):
        return False
    if "valid_from" in doc and doc["valid_from"] is not None:
        valid_from = _parse_utc(doc["valid_from"])
        if valid_from is None or not (valid_from <= now and valid_from < valid_until):
            return False

    # 4. Disclosed risks
    risks = doc.get("risks")
    if not isinstance(risks, list) or not risks:
        return False
    for item in risks:
        if not isinstance(item, dict):
            return False
        if not _non_empty_str(item.get("code")) or not _non_empty_str(item.get("summary")):
            return False
        if item.get("status") != "disclosed":
            return False

    # 5. Audience & portfolio-scope basis
    audience_basis = doc.get("audience_basis")
    if not isinstance(audience_basis, dict) or audience_basis.get("customer_scope") != "shared":
        return False
    reusable_kinds = _non_empty_str_list(audience_basis.get("reusable_for_portfolio_kinds"))
    if reusable_kinds is None or not set(reusable_kinds) <= _REUSABLE_PORTFOLIO_KINDS:
        return False
    if case.source.kind not in reusable_kinds:
        return False
    basis_codes = _non_empty_str_list(audience_basis.get("service_codes"))
    if basis_codes is None or not set(basis_codes) <= set(version.audience_policy["service_codes"]):
        return False
    if audience_basis.get("policy_version") != version.audience_policy["policy_version"]:
        return False

    scope = version.decision_scope
    pub_audience = publication.audience or {}
    if scope is None:
        if (
            version.source_artifact_ref.get("kind") == "decision_event"
            or source.customer_distribution_allowed is not True
            or source.license_scope_ref != SHARED_DISTRIBUTION_SCOPE
            or pub_audience.get("kind") != "research"
            or pub_audience.get("portfolio_ref") != ""
        ):
            return False
    else:
        if not isinstance(scope, dict) or scope.get("portfolio_kind") != "model":
            return False
        if not _instrument_matches(scope.get("instrument"), case.event["instrument"]):
            return False
        scope_data_at = _parse_utc(scope.get("data_at"))
        scope_decided_at = _parse_utc(scope.get("decided_at"))
        if scope_data_at is None or scope_decided_at is None or not (scope_data_at <= scope_decided_at <= version.signed_at):
            return False
        if (
            version.source_artifact_ref.get("kind") != "decision_event"
            or source.license_scope_ref != MODEL_REVIEW_SCOPE
            or pub_audience.get("kind") != "model"
            or pub_audience.get("portfolio_ref") != scope.get("portfolio_ref")
            or case.source.kind != "model"
            or case.source.portfolio_ref != scope.get("portfolio_ref")
        ):
            return False
    return True


class SyntheticResearch:
    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    def _repository(self, module_id: str) -> Any:
        binding = self.world.modules.get(module_id)
        if binding is None:
            raise PlatformError(503, "DECISION_RESEARCH_PENDING", "研究模組暫時無法使用。", retryable=True)
        return binding.repository

    def _read_repo(self, module_id: str, reader: Callable[[Any], Any]) -> Any:
        repo = self._repository(module_id)
        try:
            return repo.read(reader)
        except PlatformError:
            raise
        except Exception as exc:
            raise PlatformError(503, "DECISION_RESEARCH_PENDING", "研究依據暫時無法查核，請稍後重試。", retryable=True) from exc

    def find_shared(self, case: DecisionCase, now: datetime) -> list[dict[str, Any]]:
        """Find published shared research whose verified scope supports ``case`` at ``now``."""
        tenant = case.source.tenant_id
        target = case.event["instrument"]
        case_data_at = _parse_utc(case.event.get("data_at"))
        case_decided_at = _parse_utc(case.event.get("decided_at"))
        case_dir = _case_direction(case)
        if case_data_at is None or case_decided_at is None or case_dir is None or not (case_data_at <= case_decided_at <= now):
            return []

        def read_m07(state: Any) -> list[tuple[Any, Any]]:
            superseded_versions = {
                row.supersedes_version_id
                for (t, _), row in state.versions.items()
                if t == tenant and row.supersedes_version_id is not None
            }
            revoked_signature_ids = {
                row.signature_id for (t, _), row in state.revocations.items() if t == tenant
            }
            matched: list[tuple[Any, Any]] = []
            for (tenant_id, version_id), version in state.versions.items():
                if (
                    tenant_id != tenant
                    or (version.tenant_id, version.id) != (tenant, version_id)
                    or version.status != "signed"
                    or version.research_intake_only is not False
                    or version.signed_at is None
                    or not (version.valid_from <= now < version.valid_until)
                    or (tenant, version.source_candidate_id) in state.superseded_candidates
                    or version.id in superseded_versions
                ):
                    continue
                if (version.decision_scope or {}).get("portfolio_kind") == "member":
                    continue
                report = state.reports.get((tenant, version.report_id))
                if report is None or (report.tenant_id, report.id) != (tenant, version.report_id):
                    continue
                if not any(_instrument_matches(ref, target) for ref in report.instrument_refs):
                    continue
                signature = state.signatures.get((tenant, version.signature_id))
                if (
                    signature is None
                    or (signature.tenant_id, signature.id, signature.report_version_id)
                    != (tenant, version.signature_id, version.id)
                    or signature.id in revoked_signature_ids
                    or signature.signed_at != version.signed_at
                    or not (signature.signed_at <= signature.verified_at <= now)
                ):
                    continue
                if not _valid_audience_policy(version.audience_policy) or not _valid_bundle_manifest(version, signature):
                    continue
                matched.append((version, report))
            return matched

        m07_candidates = self._read_repo("M07", read_m07)
        if not m07_candidates:
            return []

        def read_m08(state: Any) -> dict[str, Any]:
            pubs_by_report: dict[str, list[Any]] = {}
            for (t, _), row in state.publications.items():
                if t == tenant:
                    pubs_by_report.setdefault(row.report_version_id, []).append(row)
            superseded_recs = {
                row.supersedes_version_id
                for (t, _), row in state.versions.items()
                if t == tenant and row.supersedes_version_id is not None
            }
            return {
                "verified": {
                    vid: row for (t, vid), row in state.verified_reports.items() if t == tenant
                },
                "revoked_signatures": {
                    sig_id for (t, sig_id) in state.revoked_signatures if t == tenant
                },
                "pubs_by_report": pubs_by_report,
                "pubs_by_rec": {
                    (t, rec_id): pub_id for (t, rec_id), pub_id in state.publications_by_version.items() if t == tenant
                },
                "pubs_by_id": {
                    pub_id: row for (t, pub_id), row in state.publications.items() if t == tenant
                },
                "snapshots": {
                    snap_id: row for (t, snap_id), row in state.snapshots.items() if t == tenant
                },
                "series": {
                    series_id: row for (t, series_id), row in state.series.items() if t == tenant
                },
                "rec_versions": {
                    rec_id: row for (t, rec_id), row in state.versions.items() if t == tenant
                },
                "superseded_recs": superseded_recs,
            }

        m08 = self._read_repo("M08", read_m08)
        m05_candidates = self._read_repo(
            "M05",
            lambda state: {
                cand_id: row for (t, cand_id), row in state.candidates.items() if t == tenant
            },
        )

        def shared_asset(asset_id: str) -> Any | None:
            row = self.world.assets.get(asset_id)
            if (
                row is None
                or row.asset_id != asset_id
                or row.customer_id is not None
                or row.classification not in {"internal", "research_confidential"}
                or row.sha256 != sha256(row.content.encode("utf-8")).hexdigest()
            ):
                return None
            return row

        eligible: list[dict[str, Any]] = []
        for version, report in m07_candidates:
            verified = m08["verified"].get(version.id)
            if (
                verified is None
                or verified.revoked is not False
                or verified.revocation_id is not None
                or version.signature_id in m08["revoked_signatures"]
                or (verified.tenant_id, verified.report_version_id, verified.signature_id)
                != (tenant, version.id, version.signature_id)
                or verified.report_content_sha256 != version.report_content_sha256
                or verified.bundle_manifest_sha256 != version.bundle_manifest_sha256
                or verified.valid_until != version.valid_until
            ):
                continue

            report_pubs = m08["pubs_by_report"].get(version.id, [])
            if any(
                pub.state in {"withdrawn", "corrected"}
                or pub.withdrawal_reason_code is not None
                or pub.correction_publication_id is not None
                for pub in report_pubs
            ):
                continue

            target_recs: list[Any] = []
            recs_ok = True
            for rec_id in version.recommendation_version_ids:
                rec = m08["rec_versions"].get(rec_id)
                if (
                    rec is None
                    or (rec.tenant_id, rec.id) != (tenant, rec_id)
                    or rec.id in m08["superseded_recs"]
                    or version.id not in rec.supporting_report_version_ids
                    or rec.source_candidate_id != version.source_candidate_id
                    or not (rec.valid_from <= now < rec.valid_until)
                ):
                    recs_ok = False
                    break
                series = m08["series"].get(rec.series_id)
                if series is None or (series.tenant_id, series.id) != (tenant, rec.series_id):
                    recs_ok = False
                    break
                if _instrument_matches(series.instrument_ref, target):
                    target_recs.append(rec)
            if not recs_ok or not target_recs:
                continue

            target_pubs: list[Any] = []
            for rec in target_recs:
                pub_id = m08["pubs_by_rec"].get((tenant, rec.id))
                pub = m08["pubs_by_id"].get(pub_id)
                if (
                    pub is None
                    or pub.state != "published"
                    or pub.published_at is None
                    or not (version.signed_at <= verified.verified_at <= pub.published_at <= now < pub.valid_until)
                    or (pub.tenant_id, pub.id, pub.recommendation_version_id) != (tenant, pub_id, rec.id)
                    or (pub.report_version_id, pub.signature_id) != (version.id, version.signature_id)
                    or pub.bundle_manifest_sha256 != version.bundle_manifest_sha256
                    or rec.id not in pub.recommendation_version_ids
                    or not isinstance(pub.audience, dict)
                ):
                    target_pubs = []
                    break
                snapshot = m08["snapshots"].get(pub.audience_snapshot_id)
                if snapshot is None or (snapshot.tenant_id, snapshot.id, snapshot.publication_id) != (tenant, pub.audience_snapshot_id, pub.id):
                    target_pubs = []
                    break
                frozen = FrozenAudience(
                    pub.audience.get("kind", ""),
                    pub.audience.get("portfolio_ref", ""),
                    version.audience_policy["audience_policy_sha256"],
                    snapshot.candidates,
                )
                if not (canonical_hash(asdict(frozen)) == snapshot.snapshot_sha256 == pub.audience.get("snapshot_sha256")):
                    target_pubs = []
                    break
                target_pubs.append(pub)
            if not target_pubs:
                continue
            active_publication = max(target_pubs, key=lambda pub: (wire_time(pub.published_at), pub.id))

            source = m05_candidates.get(version.source_candidate_id)
            if (
                source is None
                or (source.tenant_id, source.id) != (tenant, version.source_candidate_id)
                or source.status != "ready"
                or source.license_scope_ref == MEMBER_REVIEW_SCOPE
                or not (source.source_available_at <= source.source_occurred_at <= version.signed_at)
            ):
                continue

            report_asset = shared_asset(version.report_asset_id)
            if report_asset is None or report_asset.sha256 != version.report_content_sha256 or not report_asset.content.strip():
                continue
            evidence_assets = [shared_asset(asset_id) for asset_id in version.evidence_snapshot_asset_ids]
            if any(row is None for row in evidence_assets):
                continue

            support_doc = _extract_support_scope(evidence_assets, target)
            if support_doc is None:
                continue
            if not _support_scope_valid(
                support_doc,
                case=case,
                case_dir=case_dir,
                case_decided_at=case_decided_at,
                now=now,
                version=version,
                report=report,
                source=source,
                publication=active_publication,
                target_recs=target_recs,
            ):
                continue

            eligible.append({
                "report_id": report.id,
                "report_version_id": version.id,
                "publication_id": active_publication.id,
                "title": report.title,
                "version_number": version.version_number,
                "report_content_sha256": version.report_content_sha256,
                "signed_at": wire_time(version.signed_at),
                "published_at": wire_time(active_publication.published_at),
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
            "license_scope_ref": MEMBER_REVIEW_SCOPE if case.source.kind == "member" else MODEL_REVIEW_SCOPE,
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
