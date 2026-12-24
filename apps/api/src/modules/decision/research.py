"""Synthetic read and handoff adapters over the existing M05, M06, M07 and M08 modules."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from typing import Any, Callable

from longhao_platform.synthetic_identities import PERSONAS
from longhao_platform.synthetic_world import AssetRecord, SyntheticWorld
from longhao_platform.types import PlatformError, Principal
from modules.agora_review.domain import ActorContext as ReviewActor, DomainError as ReviewError
from modules.pantheon_intake.domain import ActorContext, DomainError, ResearchCandidate, canonical_hash, wire_time
from modules.publication.domain import NotFoundError, Publication, RecommendationVersion
from modules.publication.ports import ReportBundlePort
from modules.publication.repository import StoreState as PublicationState
from modules.report_signature.domain import AdvisoryReport, ReportVersion, Signature
from modules.report_signature.repository import StoreState as ReportState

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
    if not delta.is_finite():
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
    return value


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


def _valid_bundle_manifest(version: ReportVersion, signature: Signature) -> bool:
    manifest = version.bundle_manifest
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
        and manifest.get("channel_texts") == version.channel_texts
        and manifest.get("recommendation_version_ids") == version.recommendation_version_ids
        and manifest.get("evidence_snapshot_asset_ids") == version.evidence_snapshot_asset_ids
    )


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Ambiguous support evidence")
    return fields


def _invalid_constant(_value: str) -> None:
    raise ValueError("Invalid JSON number")


def _mentions_support_kind(text: str) -> bool:
    # A broken document (including a truncated array) may still contain the
    # ASCII tag as JSON Unicode escapes. Use this hint only for rejection.
    if "\\u" in text:
        text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), text)
    return SUPPORT_SCOPE_KIND in text


def _extract_support_scope(evidence_assets: list[AssetRecord], target: dict[str, Any]) -> dict[str, Any] | None:
    """Extract the single structured support-scope document for ``target``.

    Any malformed JSON tagged as ``SUPPORT_SCOPE_KIND`` or multiple conflicting
    support-scope documents for the same instrument fail closed.
    """
    match = None
    for asset in evidence_assets:
        text = asset.content.strip()
        if not text.startswith("{"):
            if _mentions_support_kind(text):
                return None
            continue
        try:
            doc = json.loads(text, object_pairs_hook=_unique_fields, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            # Duplicate keys can occur before the decoder reaches "kind".
            # Never infer an unrelated attachment from a failed object parse.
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


def _active_window(item: dict[str, Any], now: datetime) -> bool:
    until = _parse_utc(item.get("valid_until"))
    if until is None or now >= until:
        return False
    if "valid_from" not in item:
        return True
    start = _parse_utc(item["valid_from"])
    return start is not None and start <= now


def _supports_decision(
    doc: dict[str, Any], direction: str, decision_type: str, report: AdvisoryReport,
    recommendations: list[RecommendationVersion],
) -> bool:
    if doc.get("direction") != direction:
        return False
    supported = _non_empty_str_list(doc.get("supported_decision_types"))
    if not supported or decision_type not in supported or not set(supported) <= _DECISION_TYPES:
        return False
    if direction == "long":
        if report.report_type == "exit" or _LONG_FORBIDDEN_DECISIONS.intersection(supported):
            return False
        actions = {"entry", "update", "correction"}
    else:
        if _SHORT_FORBIDDEN_DECISIONS.intersection(supported):
            return False
        actions = {"exit", "update", "correction"}
    return all(rec.action in actions for rec in recommendations)


def _current_basis(doc: dict[str, Any], signed_at: datetime, now: datetime) -> bool:
    # Assess current reuse, keeping the original decision and signing times distinct.
    as_of = _parse_utc(doc.get("as_of"))
    if as_of is None or as_of > signed_at or not _active_window(doc, now):
        return False
    assumptions = doc.get("assumptions")
    if not isinstance(assumptions, list) or not assumptions:
        return False
    for item in assumptions:
        if not (
            isinstance(item, dict) and item.get("status") == "active"
            and _non_empty_str(item.get("id")) and _non_empty_str(item.get("statement"))
            and _active_window(item, now)
        ):
            return False
    risks = doc.get("risks")
    return isinstance(risks, list) and bool(risks) and all(
        isinstance(item, dict) and item.get("status") == "disclosed"
        and _non_empty_str(item.get("code")) and _non_empty_str(item.get("summary"))
        for item in risks
    )


def _support_view(doc: dict[str, Any]) -> dict[str, Any]:
    """What the analyst compares with the decision, copied from the signed support evidence."""
    return {
        "direction": doc["direction"], "supported_decision_types": doc["supported_decision_types"],
        "as_of": doc["as_of"], "valid_until": doc["valid_until"],
        "assumptions": [{key: row[key] for key in ("id", "statement", "valid_until")} for row in doc["assumptions"]],
        "risks": [{key: row[key] for key in ("code", "summary")} for row in doc["risks"]],
    }


def _support_gaps(doc: dict[str, Any] | None, direction: str | None, decision_type: str, now: datetime) -> list[str]:
    if doc is None:
        return ["缺少可核驗的支持範圍證據"]
    gaps = []
    if doc.get("direction") != direction:
        gaps.append("方向與本次決策相反")
    elif decision_type not in (_non_empty_str_list(doc.get("supported_decision_types")) or []):
        gaps.append("未支持本次決策類型")
    if not _active_window(doc, now):
        gaps.append("報告依據已逾適用時間")
    assumptions = doc.get("assumptions")
    if not isinstance(assumptions, list) or not assumptions or not all(
        isinstance(row, dict) and row.get("status") == "active" and _active_window(row, now) for row in assumptions
    ):
        gaps.append("重要假設已過期或失效")
    if not doc.get("risks"):
        gaps.append("未揭露風險")
    return gaps


def _supports_audience(
    doc: dict[str, Any], case: DecisionCase, version: ReportVersion,
    source: ResearchCandidate, publication: Publication,
) -> bool:
    basis = doc.get("audience_basis")
    if not isinstance(basis, dict) or basis.get("customer_scope") != "shared":
        return False
    kinds = _non_empty_str_list(basis.get("reusable_for_portfolio_kinds"))
    if not kinds or case.source.kind not in kinds or not set(kinds) <= _REUSABLE_PORTFOLIO_KINDS:
        return False
    codes = _non_empty_str_list(basis.get("service_codes"))
    if not codes or not set(codes) <= set(version.audience_policy["service_codes"]):
        return False
    if basis.get("policy_version") != version.audience_policy["policy_version"]:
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
            or version.source_artifact_ref.get("external_id") != scope.get("event_id")
            or version.source_artifact_ref.get("checksum_sha256") != scope.get("event_sha256")
            or source.external_event_id != scope.get("decision_case_id")
            or source.license_scope_ref != MODEL_REVIEW_SCOPE
            or pub_audience.get("kind") != "model"
            or pub_audience.get("portfolio_ref") != scope.get("portfolio_ref")
            or case.source.kind != "model"
            or case.source.portfolio_ref != scope.get("portfolio_ref")
        ):
            return False
    return True


def _publication_for_target(
    state: PublicationState, bundles: ReportBundlePort, version: ReportVersion,
    target: dict[str, Any], now: datetime, superseded: set[str],
) -> tuple[Publication, list[RecommendationVersion]] | None:
    """Read M08's current publication for each signed recommendation on this instrument."""
    tenant = version.tenant_id
    verified = state.verified_reports.get((tenant, version.id))
    if (
        verified is None or verified.revoked is not False or verified.revocation_id is not None
        or (tenant, version.signature_id) in state.revoked_signatures
        or (verified.tenant_id, verified.report_version_id, verified.signature_id)
        != (tenant, version.id, version.signature_id)
        or verified.report_content_sha256 != version.report_content_sha256
        or verified.bundle_manifest_sha256 != version.bundle_manifest_sha256
        or verified.valid_until != version.valid_until
    ):
        return None

    recommendations = []
    publications = []
    for rec_id in version.recommendation_version_ids:
        rec = state.versions.get((tenant, rec_id))
        if (
            rec is None or (rec.tenant_id, rec.id) != (tenant, rec_id)
            or rec.id in superseded or version.id not in rec.supporting_report_version_ids
            or rec.source_candidate_id != version.source_candidate_id
            or not (rec.valid_from <= now < rec.valid_until)
        ):
            return None
        series = state.series.get((tenant, rec.series_id))
        if series is None or (series.tenant_id, series.id) != (tenant, rec.series_id):
            return None
        if not _instrument_matches(series.instrument_ref, target):
            continue

        pub_id = state.publications_by_version.get((tenant, rec.id))
        pub = state.publications.get((tenant, pub_id))
        if (
            pub is None or pub.state != "published" or pub.published_at is None
            or not (version.signed_at <= verified.verified_at <= pub.published_at <= now < pub.valid_until)
            or (pub.tenant_id, pub.id, pub.recommendation_version_id) != (tenant, pub_id, rec.id)
            or (pub.report_version_id, pub.signature_id) != (version.id, version.signature_id)
            or pub.bundle_manifest_sha256 != version.bundle_manifest_sha256
            or rec.id not in pub.recommendation_version_ids or not isinstance(pub.audience, dict)
        ):
            return None

        # Reuse M08's verified bundle instead of inferring the signed audience
        # or the recommendation digest from the mutable read projection.
        try:
            bundle = bundles.verify(tenant, version.id, rec.id, rec.content_sha256)
        except NotFoundError:
            return None
        audience = bundle.audience
        snapshot = state.snapshots.get((tenant, pub.audience_snapshot_id))
        if (
            not bundle.consistent or bundle.bundle_manifest_sha256 != version.bundle_manifest_sha256
            or bundle.report_content_sha256 != version.report_content_sha256
            or audience is None or audience.policy_sha256 != version.audience_policy["audience_policy_sha256"]
            or (audience.kind, audience.portfolio_ref) != (pub.audience.get("kind"), pub.audience.get("portfolio_ref"))
            or snapshot is None
            or (snapshot.tenant_id, snapshot.id, snapshot.publication_id) != (tenant, pub.audience_snapshot_id, pub.id)
            or snapshot.candidates != audience.candidates
            or not (canonical_hash(asdict(audience)) == snapshot.snapshot_sha256 == pub.audience.get("snapshot_sha256"))
        ):
            return None
        recommendations.append(rec)
        publications.append(pub)
    if not publications:
        return None
    return max(publications, key=lambda pub: (pub.published_at, pub.id)), recommendations


class SyntheticResearch:
    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world
        # M07 signs the ordered asset IDs. Both synthetic stores can change.
        # Pin digests at freeze and require the same bytes at verification.
        self._frozen_evidence: dict[tuple[str, str, str], tuple[str, ...]] = {}
        self._signed_evidence: dict[tuple[str, str, str, str], tuple[str, ...]] = {}
        world.on("report.version_frozen", self._pin_evidence)
        world.on("report.signature_verified", self._pin_evidence)

    def _pin_evidence(self, world: SyntheticWorld, event: dict[str, Any]) -> None:
        tenant = world.tenant_id
        payload = event["payload"]
        version_id = payload["report_version_id"]
        if (event["producer"], event["tenant_id"], event["aggregate_id"]) != ("M07", tenant, version_id):
            return
        version = self._read_repo("M07", lambda state: state.versions.get((tenant, version_id)))
        if (
            version is None or (version.tenant_id, version.id) != (tenant, version_id)
            or version.version != event["aggregate_version"]
            or version.bundle_manifest_sha256 != payload["bundle_manifest_sha256"]
            or canonical_hash(version.bundle_manifest) != version.bundle_manifest_sha256
            or version.bundle_manifest.get("evidence_snapshot_asset_ids") != version.evidence_snapshot_asset_ids
        ):
            return
        key = tenant, version_id, version.bundle_manifest_sha256
        digests = tuple(asset.sha256 for asset in self._shared_evidence(version))
        if event["event_type"] == "report.version_frozen":
            if version.status == "ready_to_sign" and digests:
                self._frozen_evidence.setdefault(key, digests)
        elif version.status == "signed" and version.signature_id == payload["signature_id"]:
            # Consume the freeze once. A late or replayed event cannot establish
            # a missing snapshot from whatever is in the registry at that time.
            frozen = self._frozen_evidence.pop(key, None)
            if frozen and frozen == digests:
                self._signed_evidence.setdefault((*key, version.signature_id), frozen)

    def _shared_asset(self, asset_id: str) -> AssetRecord | None:
        row = self.world.assets.get(asset_id)
        reports = self.world.service("M07", "service")
        if (
            row is None or row.asset_id != asset_id or row.customer_id is not None
            or row.classification not in {"internal", "research_confidential"}
            or reports is None or row.sha256 != reports.assets.sha256_of(self.world.tenant_id, asset_id)
            or row.sha256 != sha256(row.content.encode("utf-8")).hexdigest()
        ):
            return None
        return row

    def _shared_evidence(self, version: ReportVersion) -> list[AssetRecord]:
        evidence = []
        for asset_id in version.evidence_snapshot_asset_ids:
            asset = self._shared_asset(asset_id)
            if asset is None:
                return []
            evidence.append(asset)
        return evidence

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
        if tenant != self.world.tenant_id:
            return []
        target = case.event["instrument"]
        case_data_at = _parse_utc(case.event.get("data_at"))
        case_decided_at = _parse_utc(case.event.get("decided_at"))
        case_dir = _case_direction(case)
        if case_data_at is None or case_decided_at is None or case_dir is None or not (case_data_at <= case_decided_at <= now):
            return []

        def read_m07(state: ReportState) -> list[tuple[ReportVersion, AdvisoryReport]]:
            superseded_versions = {
                row.supersedes_version_id
                for (t, _), row in state.versions.items()
                if t == tenant and row.supersedes_version_id is not None
            }
            revoked_signature_ids = {
                row.signature_id for (t, _), row in state.revocations.items() if t == tenant
            }
            matched = []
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
                if version.decision_scope is not None and (
                    not isinstance(version.decision_scope, dict) or version.decision_scope.get("portfolio_kind") != "model"
                ):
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

        bundles = self.world.service("M08", "report_bundles")
        reports = self.world.service("M07", "service")
        if bundles is None or reports is None:
            raise PlatformError(503, "DECISION_RESEARCH_PENDING", "研究依據暫時無法查核，請稍後重試。", retryable=True)

        def read_m08(state: PublicationState):
            withdrawn = {
                pub.report_version_id for (t, _), pub in state.publications.items()
                if t == tenant and (
                    pub.state in {"withdrawn", "corrected"} or pub.withdrawal_reason_code is not None
                    or pub.correction_publication_id is not None
                )
            }
            superseded = {
                rec.supersedes_version_id for (t, _), rec in state.versions.items()
                if t == tenant and rec.supersedes_version_id is not None
            }
            # Return only matching publications, never a copy of every tenant
            # audience snapshot, recipient or unrelated recommendation.
            matches = {}
            for version, _ in m07_candidates:
                if version.id in withdrawn:
                    continue
                result = _publication_for_target(state, bundles, version, target, now, superseded)
                if result is not None:
                    matches[version.id] = result
            return matches

        publications = self._read_repo("M08", read_m08)
        if not publications:
            return []
        source_ids = {v.source_candidate_id for v, _ in m07_candidates if v.id in publications}
        m05_candidates = self._read_repo(
            "M05", lambda state: {key: state.candidates.get((tenant, key)) for key in source_ids},
        )

        eligible: list[dict[str, Any]] = []
        for version, report in m07_candidates:
            if version.id not in publications:
                continue
            active_publication, target_recs = publications[version.id]
            source = m05_candidates.get(version.source_candidate_id)
            if (
                source is None
                or (source.tenant_id, source.id) != (tenant, version.source_candidate_id)
                or source.status != "ready"
                or source.review_case_id != report.review_case_id
                or source.superseded_by_candidate_id is not None
                or source.license_scope_ref == MEMBER_REVIEW_SCOPE
                or not (source.source_available_at <= source.source_occurred_at <= version.signed_at)
            ):
                continue

            report_asset = self._shared_asset(version.report_asset_id)
            if report_asset is None or report_asset.sha256 != version.report_content_sha256 or not report_asset.content.strip():
                continue
            signed = self._signed_evidence.get((tenant, version.id, version.bundle_manifest_sha256, version.signature_id))
            if not signed:
                continue
            evidence_assets = self._shared_evidence(version)
            if tuple(asset.sha256 for asset in evidence_assets) != signed:
                continue
            doc = _extract_support_scope(evidence_assets, target)
            if (
                doc is None or doc.get("schema_version") != SUPPORT_SCOPE_SCHEMA_VERSION
                or not _supports_decision(doc, case_dir, case.event["decision_type"], report, target_recs)
                or not _current_basis(doc, version.signed_at, now)
                or not _supports_audience(doc, case, version, source, active_publication)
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
                "support": _support_view(doc),
            })
        return sorted(eligible, key=lambda row: (row["published_at"], row["report_version_id"]), reverse=True)[:50]

    def explain_exclusions(self, case: DecisionCase, now: datetime) -> list[dict[str, Any]]:
        """Signed shared reports on the same instrument that ``find_shared`` leaves out, and why.

        The same instrument alone never makes a report usable, so each one names its gap."""
        tenant = case.source.tenant_id
        if tenant != self.world.tenant_id:
            return []
        usable = {row["report_version_id"] for row in self.find_shared(case, now)}
        target = case.event["instrument"]

        def read_m07(state: ReportState) -> list[tuple[ReportVersion, AdvisoryReport, bool]]:
            replaced = {row.supersedes_version_id for (t, _), row in state.versions.items() if t == tenant}
            revoked = {row.signature_id for (t, _), row in state.revocations.items() if t == tenant}
            rows = []
            for (owner, _), version in state.versions.items():
                report = state.reports.get((tenant, version.report_id))
                scope = version.decision_scope
                if (
                    owner != tenant or version.status not in {"signed", "superseded", "withdrawn"} or version.id in usable
                    or version.research_intake_only is not False or report is None
                    # Member research is never disclosed as a candidate, not even as an excluded one.
                    or scope is not None and scope.get("portfolio_kind") != "model"
                    or not any(_instrument_matches(ref, target) for ref in report.instrument_refs)
                ):
                    continue
                current = version.status == "signed" and version.id not in replaced and version.signature_id not in revoked
                rows.append((version, report, current))
            return rows

        found = self._read_repo("M07", read_m07)
        published = self._read_repo("M08", lambda state: {
            row.report_version_id for (t, _), row in state.publications.items() if t == tenant and row.state == "published"
        })
        excluded = []
        for version, report, current in found:
            reasons = []
            if not current:
                reasons.append("報告已撤回或由新版取代")
            elif version.id not in published:
                reasons.append("報告未在發布中")
            if not version.valid_from <= now < version.valid_until:
                reasons.append("報告已逾有效期間")
            reasons.extend(_support_gaps(
                _extract_support_scope(self._shared_evidence(version), target), _case_direction(case),
                case.event["decision_type"], now,
            ))
            excluded.append({
                "report_id": report.id, "report_version_id": version.id, "title": report.title,
                "version_number": version.version_number, "reasons": reasons or ["適用受眾、簽章或證據核驗未通過"],
            })
        return sorted(excluded, key=lambda row: (row["title"], row["version_number"]))[:50]

    def delivery_impact(self, case: DecisionCase) -> dict[str, Any]:
        """Reports signed for this decision, and the publications customers received from them."""
        tenant = case.source.tenant_id
        versions = self._read_repo("M07", lambda state: {
            row.id: (row.signature_id is not None, (row.decision_scope or {}).get("event_sha256"))
            for (t, _), row in state.versions.items()
            if t == tenant and row.source_candidate_id == case.candidate_id and case.candidate_id is not None
            and (row.signature_id is not None or row.status not in {"superseded", "withdrawn"})
        })
        publications = self._read_repo("M08", lambda state: sorted((
            {
                "publication_id": row.id, "report_version_id": row.report_version_id, "state": row.state,
                "recipient_count": row.recipient_count, "event_sha256": versions[row.report_version_id][1],
                "published_at": wire_time(row.published_at) if row.published_at else None,
            }
            for (t, _), row in state.publications.items() if t == tenant and row.report_version_id in versions
        ), key=lambda row: (row["published_at"] or "", row["publication_id"])))
        signed = sum(is_signed for is_signed, _ in versions.values())
        return {
            "state": "affected" if any(row["published_at"] for row in publications) else "none",
            "signed_reports": signed, "unsigned_reports": len(versions) - signed, "publications": publications,
        }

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
            if exc.code in {"event_payload_conflict", "idempotency_conflict"}:
                # An interrupted handoff already opened the candidate on a version since replaced.
                raise PlatformError(409, "DECISION_HANDOFF_VERSION_CONFLICT",
                                    "先前中斷的交接已以被取代的版本建立候選。請不採用本案，並由來源建立新事件。") from exc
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
