"""S07.1 package, S07.2 outcome and the shared-reading authority, read from M05 to M09.

Signature, readable report and delivered advice are three separate facts. This module only reports what
each owner recorded and never moves one of them.
"""
from __future__ import annotations

import json
from datetime import datetime
from hashlib import sha256
from typing import Any

from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import PlatformError, Principal, utc_now
from modules.agora_review.domain import wire_time
from modules.legendflow_delivery.domain import DependencyUnavailableError as DeliveryUnavailable
from modules.legendflow_delivery.ports import CommonReportGrant
from modules.publication.domain import DependencyUnavailableError as PublicationUnavailable
from modules.publication.domain import NotFoundError as PublicationNotFound
from modules.report_signature.domain import ActorContext, DomainError, canonical_hash
from modules.report_signature.signing import SigningDesk, unresolved_conflict

from .artifacts import candidate_scope, metadata, signed_assets_intact
from .service import PUBLICATION_SCOPE, ResearchWorkbench, matches_advice

# M08 job results in words a person can act on, and who acts.
PUBLISH_BLOCKS = {
    "bundle_not_registered": ("簽署包尚未取得可發布的受眾", "delivery_operator"),
    "bundle_hash_mismatch": ("發布內容與簽署摘要不符，已隔離", "compliance_reviewer"),
    "audience_scope_mismatch": ("各份依據的受眾不一致", "compliance_reviewer"),
    "supporting_report_signature_revoked": ("依據報告的簽章已撤銷", "compliance_reviewer"),
    "expired_blocked": ("報告或建議已逾有效期限", "analyst"),
}


class CommonReadingAuthority:
    """What M07 signed about reading the report body. Nothing here widens who receives the advice."""

    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    def current(self, tenant_id: str, report_version_id: str) -> CommonReportGrant | None:
        def read(state):
            version = state.versions.get((tenant_id, report_version_id))
            signature = state.signatures.get((tenant_id, version.signature_id)) if version and version.signature_id else None
            if (not signature or version.status != "signed" or canonical_hash(version.bundle_manifest) != signature.bundle_sha256
                    or any(row.signature_id == signature.id for (tenant, _), row in state.revocations.items() if tenant == tenant_id)):
                return None
            return version

        version = self.world.modules["M07"].repository.read(read)
        terms = version.bundle_manifest.get("common_reading") if version else None
        if terms is None:
            return None
        return CommonReportGrant(
            tenant_id=tenant_id, report_version_id=version.id, signature_id=version.signature_id,
            bundle_manifest_sha256=version.bundle_manifest_sha256, content_sha256=version.report_content_sha256,
            policy_sha256=version.audience_policy["audience_policy_sha256"], source_candidate_id=version.source_candidate_id,
            source_ref_sha256=canonical_hash(version.source_artifact_ref), evidence_sha256=tuple(terms["evidence_sha256"]),
            classification=terms["classification"], audience=terms["audience"], source_distribution_allowed=True,
            valid_from=version.signed_at, valid_until=version.valid_until,
        )


class SigningView:
    def __init__(self, world: SyntheticWorld, workbench: ResearchWorkbench) -> None:
        self.world = world
        self.workbench = workbench

    def _read(self, module: str, reader) -> Any:
        binding = self.world.modules.get(module)
        if binding is None:
            raise PlatformError(503, "RESEARCH_DEPENDENCY_UNAVAILABLE", "資料來源目前無法讀取。", retryable=True)
        return binding.repository.read(reader)

    def _load(self, principal: Principal, version_id: str, *, outcome: bool = False):
        service = self.world.service("M07", "service")
        if service is None:
            raise PlatformError(503, "RESEARCH_DEPENDENCY_UNAVAILABLE", "簽署資料目前無法讀取。", retryable=True)
        context = ActorContext(str(principal.tenant_id), str(principal.actor_id), principal.roles, purpose="signing_view")
        try:
            # M07 decides who may read this version, and who may only follow the signature they gave.
            status = SigningDesk(service).signature_status(context, version_id) if outcome else None
            if not outcome:
                service.get_report_version(context, version_id)
        except DomainError as exc:
            raise PlatformError(exc.status, exc.code, "無權限或找不到報告版本。") from exc
        tenant = context.tenant_id
        version, report, reviews = self._read("M07", lambda state: (
            state.versions[tenant, version_id], state.reports[tenant, state.versions[tenant, version_id].report_id],
            [row for (owner, _), row in state.reviews.items() if owner == tenant and row.report_version_id == version_id],
        ))
        case = self._read("M06", lambda state: state.cases.get((tenant, report.review_case_id)))
        return version, report, reviews, case, status

    # ---- S07.1 -----------------------------------------------------------

    def package(self, principal: Principal, version_id: str) -> dict[str, Any]:
        version, report, reviews, case, _ = self._load(principal, version_id)
        tenant, private = version.tenant_id, (version.decision_scope or {}).get("portfolio_kind") == "member"
        text = self._text(version)
        recommendations = self._read("M08", lambda state: [
            state.versions[tenant, key] for key in version.recommendation_version_ids if (tenant, key) in state.versions])
        # M08 keeps only a reference to the reason. The text is in the signed evidence of the publication scope.
        terms = next((json.loads(asset.content) for key in version.evidence_snapshot_asset_ids
                      if (asset := self.world.assets.get(key)) and asset.label == PUBLICATION_SCOPE), {})
        needed = ["professional", *(["compliance"] if version.requires_compliance_review else [])]
        last = {row.review_type: row.decision for row in reviews}
        if case:
            for kind in self.workbench._requirement(case, version, reviews)["missing"]:
                last.pop(kind, None)
        return {
            "report_version_id": version.id, "version": version.version, "version_number": version.version_number,
            "report_id": report.id, "review_case_id": report.review_case_id, "title": report.title,
            "instrument_refs": report.instrument_refs, "state": version.status,
            "report_text": text.content if text else None,
            "decisions": [{
                "recommendation_version_id": row.id, "action": row.action, "rationale": terms.get("rationale"),
                "valid_from": wire_time(row.valid_from), "valid_until": wire_time(row.valid_until),
                "messages": [{"channel": item["channel"], "body": item["body"], "template_version": item["template_version"]}
                             for item in version.channel_texts if row.id in item["recommendation_version_ids"]],
            } for row in recommendations],
            "attachments": self._attachments(version, case, text, private),
            "common_reading": version.bundle_manifest.get("common_reading"),
            "reviews": [{"id": row.id, "review_type": row.review_type, "decision": row.decision, "reviewer_id": row.reviewer_id,
                         "reviewed_at": wire_time(row.reviewed_at)} for row in reviews],
            "missing_reviews": [kind for kind in needed if last.get(kind) != "approve"],
            "blockers": self._blockers(version, report, case, last, needed),
            # BIZ-SIG-01 is pending. The page names the method in use and claims no certificate.
            "signing_method": {"kind": "provider_session", "synthetic": True, "policy_status": "pending_approval"},
        }

    def _text(self, version):
        asset = self.world.assets.get(version.report_asset_id)
        intact = asset and sha256(asset.content.encode("utf-8")).hexdigest() == asset.sha256 == version.report_content_sha256
        return asset if intact else None

    def _attachments(self, version, case, text, private: bool) -> list[dict[str, Any]]:
        """What is published and what only stays inside. A citation never publishes its source."""
        rows = [{
            "role": "member_private" if private else "common_research", "name": "正式研究報告", "published": True,
            "artifact": metadata(text, f"report-v{version.version_number}.txt") if text else None,
        }]
        origin = self.workbench._origin(case) if case else None
        if origin and origin.linked_research:
            rows.append({"role": "common_research", "name": origin.linked_research["title"], "published": True, "artifact": None})
        rows.extend({"role": "internal_source", "name": f"覆核與來源證據 {number}", "published": False, "artifact": None}
                    for number, _ in enumerate(version.evidence_snapshot_asset_ids, 1))
        if origin:
            rows.extend({"role": "internal_source", "name": f"決策來源附件 {number}", "published": False, "artifact": None}
                        for number, _ in enumerate(origin.event["evidence"], 1))
        return rows

    def _blockers(self, version, report, case, last: dict[str, str], needed: list[str]) -> list[dict[str, str]]:
        """Every missing item with the person who handles it. None of them can be ticked away."""
        rows: list[tuple[str, str, str]] = []
        if case is not None and case.status == "rejected":
            rows.append(("research_not_adopted", "本研究已不採用。", "analyst"))
        replaced, conflict = self._read("M07", lambda state: (
            (version.tenant_id, version.source_candidate_id) in state.superseded_candidates,
            unresolved_conflict(state, version),
        ))
        if conflict:
            rows.append(("provider_receipt_conflict", "供應商回覆互相矛盾，請由法遵核對原簽署。查明前不可重簽。", "compliance_reviewer"))
        if replaced:
            rows.append(("source_changed", "來源已有新版，請回研究頁比較。", "analyst"))
        stop = decision_stop(self.world, version)
        if stop:
            rows.append(stop)
        if case is not None and (stopped := self.workbench.signing_stop(case, version, signing=True)):
            rows.append((stopped[0], stopped[1], "analyst"))
        for kind in needed:
            if last.get(kind) != "approve":
                rows.append((f"{kind}_review_missing", "缺專業覆核。" if kind == "professional" else "缺法遵覆核。",
                             "analyst_reviewer" if kind == "professional" else "compliance_reviewer"))
        if report.current_version_id != version.id and version.status not in {"signed", "signature_pending"}:
            rows.append(("newer_version", "已有較新的報告版本，請回研究頁確認要簽署的版本。", "analyst"))
        if version.status in {"draft", "in_review", "changes_requested"} and not rows:
            rows.append(("not_frozen", "內容尚未固定，請由承辦分析師在研究頁確認內容。", "analyst"))
        if version.valid_until <= utc_now():
            rows.append(("expired", "報告已逾有效期限。", "analyst"))
        return [{"code": code, "detail": detail, "owner_role": role} for code, detail, role in rows]

    # ---- S07.2 -----------------------------------------------------------

    def outcome(self, principal: Principal, version_id: str) -> dict[str, Any]:
        version, report, _, case, signature = self._load(principal, version_id, outcome=True)
        now = utc_now()
        reading = self._reading(version, signature, now)
        delivery = self._delivery(version, reading)
        blocker = self._outcome_blocker(version, signature, reading)
        return {
            "report_version_id": version.id, "version_number": version.version_number, "report_id": report.id,
            "review_case_id": report.review_case_id, "title": report.title, "state": version.status,
            "report_content_sha256": version.report_content_sha256, "bundle_manifest_sha256": version.bundle_manifest_sha256,
            "checked_at": wire_time(now), "signature": signature, "reading": reading, "delivery": delivery,
            "blocker": blocker, "timeline": self._timeline(version, signature, reading),
        }

    def _reading(self, version, signature: dict[str, Any], now: datetime) -> dict[str, Any]:
        tenant = version.tenant_id
        publications, jobs = self._read("M08", lambda state: (
            [row for (owner, _), row in state.publications.items() if owner == tenant and row.report_version_id == version.id],
            [row for (owner, _), row in state.jobs.items() if owner == tenant and row.kind == "publish_recommendation_version"
             and row.payload.get("recommendation_version_id") in version.recommendation_version_ids],
        ))
        scope = version.decision_scope
        kind, ref = (scope["portfolio_kind"], scope["portfolio_ref"]) if scope else ("research", "")
        published = {row.recommendation_version_id for row in publications if row.state == "published"}
        readable, linked = False, False
        stale_source = signature["state"] == "verified" and not source_current(self.world, version)
        if signature["state"] == "verified" and published and not stale_source:
            try:
                owner = None
                if kind == "member":
                    inbox = self.world.service("M05", "delivery_decisions")
                    origin = inbox.repository.read(lambda state: state.cases.get(scope["decision_case_id"]))
                    if origin and origin.source.tenant_id == tenant:
                        owner = origin.event["portfolio"]["owner_ref"]
                linked = (not decision_stop(self.world, version)
                          and signed_assets_intact(self.world, version, owner) is True
                          and self.world.service("M08", "service").readable_publication(version, kind, ref, now) is not None)
                stored = self.world.service("M09", "report_access").content_sha256(tenant, version.id)
            except (LookupError, AttributeError, OSError, DeliveryUnavailable, PublicationUnavailable):
                stored = None
            readable = linked and stored == version.report_content_sha256
        text = self._text(version) is not None
        ended = next((row.state for row in publications if row.state in {"withdrawn", "corrected"}), None)
        working = any(row.status in {"pending", "retry", "leased"} for row in jobs)
        if signature["state"] in {"revoked"} or ended:
            state = ended or "withdrawn"
        elif signature["state"] != "verified":
            state = "not_ready"
        elif readable and text and published == set(version.recommendation_version_ids):
            state = "readable"
        elif stale_source or (not published and (replaced_package(self.world, version) or decision_stop(self.world, version))):
            state = "blocked"
        else:
            state = "publishing" if working else "blocked"
        dead = next((row for row in reversed(jobs) if row.status in {"dead_letter", "complete"} and row.result_code not in {
            "published", "already_published"}), None)
        return {
            "state": state, "report_stored": text, "published": bool(published), "readable": readable and text,
            "recipient_count": sum(row.recipient_count for row in publications if row.state == "published"),
            "stopped_count": sum((row.audience or {}).get("stopped", 0) for row in publications if row.state == "published"),
            "published_at": min((wire_time(row.published_at) for row in publications if row.published_at), default=None),
            "publication_ids": sorted(row.id for row in publications),
            "failure_code": (dead.result_code or dead.last_error_code) if dead and state == "blocked" else None,
        }

    def _delivery(self, version, reading: dict[str, Any]) -> dict[str, Any]:
        tenant = version.tenant_id
        by_rec = self._read("M08", lambda state: {
            key: state.publications_by_version.get((tenant, key)) for key in version.recommendation_version_ids})
        rows = self._read("M09", lambda state: [
            (row.publication_id, row.status) for (owner, _), row in state.deliveries.items() if owner == tenant])
        items = []
        for key, publication in by_rec.items():
            states = [status for owner, status in rows if owner == publication] if publication else []
            count = {name: sum(status in group for status in states) for name, group in (
                ("delivered", {"delivered"}), ("unknown", {"unknown"}), ("failed", {"failed"}),
                ("stopped", {"suppressed", "expired"}), ("waiting", {"queued", "accepted", "sent"}))}
            # An outage can pause a queued send, but cannot undo a provider receipt.
            if count["unknown"] or count["failed"]:
                state = "exception"
            elif any(status in {"accepted", "sent"} for status in states):
                state = "in_progress"
            elif count["delivered"]:
                state = "in_progress" if "queued" in states else "delivered"
            elif reading["state"] in {"withdrawn", "corrected"} or (states and count["stopped"] == len(states)):
                state = "stopped"
            elif reading["state"] != "readable":
                state = "waiting_basis"
            elif not states:
                state = "no_recipient" if not reading["recipient_count"] else "in_progress"
            else:
                state = "in_progress"
            items.append({"recommendation_version_id": key, "publication_id": publication, "state": state, **count})
        return {"waiting_count": sum(row["state"] == "waiting_basis" for row in items), "items": items}

    def _outcome_blocker(self, version, signature: dict[str, Any], reading: dict[str, Any]) -> dict[str, Any] | None:
        """Why the advice waits, who handles it and where. The signature itself stays on record."""
        if signature["state"] == "mismatch":
            conflict = any(row.get("reason_code") == "provider_receipt_conflict" for row in signature["attempts"])
            detail = ("供應商前後查詢回執矛盾，已保留原回執並隔離，查明前不可重簽或發布。" if conflict
                      else "供應商回覆與目前報告的摘要或範圍不符，已隔離，不會發布。")
            return {"code": "signature_mismatch", "detail": detail,
                    "owner_role": "compliance_reviewer", "open": "recovery", "target_id": None}
        if signature["evidence"] and not signature["evidence"]["matches_report"]:
            return {"code": "signature_mismatch", "detail": "簽署證據與報告版本不符，已隔離。",
                    "owner_role": "compliance_reviewer", "open": "recovery", "target_id": None}
        if reading["state"] != "blocked":
            return None
        stop = decision_stop(self.world, version)
        if stop:
            stage = "已發布，目前不可讀。" if reading["published"] else "已簽署但未發布。"
            return {"code": stop[0], "detail": f"{stage}{stop[1]}", "owner_role": stop[2],
                    "open": "decision", "target_id": version.decision_scope["decision_case_id"]}
        if not source_current(self.world, version):
            stage = "已發布，目前不可讀。" if reading["published"] else "已簽署但未發布。"
            return {"code": "source_changed", "detail": f"{stage}原稿已更新或授權失效，請回研究頁重新檢視。",
                    "owner_role": "analyst", "open": "publication", "target_id": None}
        if replaced_package(self.world, version):
            return {"code": "package_replaced", "detail": "已有內容不同的新版本，本版保留紀錄，不再發布。", "owner_role": "analyst",
                    "open": "publication", "target_id": None}
        if not reading["report_stored"]:
            return {"code": "report_missing", "detail": "正式報告原件無法讀取或摘要不符。", "owner_role": "delivery_operator",
                    "open": "publication", "target_id": None}
        if reading["published"]:
            return {"code": "report_not_readable", "detail": "已建立發布件，但會員端連結尚不可讀。", "owner_role": "delivery_operator",
                    "open": "publication", "target_id": reading["publication_ids"][0]}
        detail, owner = PUBLISH_BLOCKS.get(reading["failure_code"] or "", ("發布尚未完成，系統會以原簽署包重試", "delivery_operator"))
        return {"code": reading["failure_code"] or "publication_pending", "detail": f"{detail}。", "owner_role": owner,
                "open": "publication", "target_id": None}

    @staticmethod
    def _timeline(version, signature: dict[str, Any], reading: dict[str, Any]) -> list[dict[str, str]]:
        rows = [(wire_time(version.frozen_at), "frozen", None)] if version.frozen_at else []
        for attempt in signature["attempts"]:
            rows.append((attempt["requested_at"], "requested", attempt["signature_request_id"]))
            rows.extend((item["at"], f"{item['kind']}_{item['result']}", attempt["signature_request_id"]) for item in attempt["receipts"])
        if signature["evidence"]:
            rows.append((signature["evidence"]["verified_at"], "verified", signature["evidence"]["signature_id"]))
        if signature["revoked_at"]:
            rows.append((signature["revoked_at"], "revoked", None))
        if reading["published_at"]:
            rows.append((reading["published_at"], "published", reading["publication_ids"][0]))
        return [{"at": at, "event": event, "ref": ref} for at, event, ref in sorted(rows, key=lambda row: row[0])]


def decision_stop(world: SyntheticWorld, version) -> tuple[str, str, str] | None:
    """Check the signed scope against M05 without replacing the frozen audience."""
    from modules.decision.research_port import DecisionResearchPort

    scope = version.decision_scope
    if not scope:
        return None
    inbox = world.service("M05", "delivery_decisions")
    origin = inbox.repository.read(lambda store: store.cases.get(scope["decision_case_id"])) if inbox else None
    if origin is None or origin.source.tenant_id != version.tenant_id:
        return "decision_missing", "查無原決策案件。", "research_supervisor"
    if origin.terminal:
        return "decision_ended", "決策來源已失效或本案不採用。", "analyst"
    if origin.conflict_pending:
        return "decision_conflict", "決策來源有未處置的版本衝突。", "research_supervisor"
    if (origin.state != "handed_off" or origin.candidate_id != version.source_candidate_id
            or (origin.source.kind, origin.source.portfolio_ref) != (scope["portfolio_kind"], scope["portfolio_ref"])
            or origin.event["event_id"] != scope["event_id"] or origin.event["instrument"] != scope["instrument"]
            or origin.event["payload_sha256"] != scope["event_sha256"]):
        return "decision_version_changed", "決策來源已變更，請以現行決策重新覆核。", "analyst"
    if origin.source_blocked:
        return "decision_source_unknown", "決策來源待查。", "research_supervisor"
    stopped = DecisionResearchPort(inbox).stop(origin, inbox._clock())
    if stopped:
        return ("decision_source_unknown" if stopped[2] else "decision_ended", stopped[1], "research_supervisor")
    return None


def source_current(world: SyntheticWorld, version) -> bool:
    """A replacement source invalidates reading too. A later draft alone does not."""
    key = (version.tenant_id, version.source_candidate_id)
    return (world.modules["M07"].repository.read(lambda state: key not in state.superseded_candidates)
            and candidate_scope(world, version) is not None)


def replaced_package(world: SyntheticWorld, version) -> bool:
    """A later revision answers for this research now. Repairing the old one must not release it."""
    return world.modules["M07"].repository.read(lambda state: has_newer_version(state, version))


def has_newer_version(state, version) -> bool:
    return any(row.tenant_id == version.tenant_id and row.report_id == version.report_id
               and row.version_number > version.version_number and row.status != "withdrawn"
               for row in state.versions.values())


class ReplacedPackageGuard:
    """M08's bundle check, refusing a first publication of a package that was replaced before it went out.

    A report that is already published keeps its own withdrawal and correction rules."""

    is_fake = True

    def __init__(self, world: SyntheticWorld, bundles: Any) -> None:
        self._world, self._bundles = world, bundles

    def __getattr__(self, name: str) -> Any:
        return getattr(self._bundles, name)

    def verify(self, tenant_id: str, report_version_id: str, recommendation_version_id: str, expected_content_sha256: str):
        version = self._world.modules["M07"].repository.read(lambda state: state.versions.get((tenant_id, report_version_id)))
        published, advice = self._world.modules["M08"].repository.read(lambda state: (
            (tenant_id, recommendation_version_id) in state.publications_by_version,
            state.versions.get((tenant_id, recommendation_version_id))))
        if version is not None:
            matches = matches_advice(self._world, version, advice)
            if matches is None:
                raise PublicationUnavailable("signed scope digest unavailable")
            if not matches:
                raise PublicationNotFound("advice differs from the signed scope")
        if version is not None and not published and (
                not source_current(self._world, version) or replaced_package(self._world, version)
                or decision_stop(self._world, version)):
            raise PublicationNotFound("the signed package is no longer eligible for publication")
        return self._bundles.verify(tenant_id, report_version_id, recommendation_version_id, expected_content_sha256)


def bundle_ready(world: SyntheticWorld, version) -> bool:
    """The signed package may still go out and is registered for every advice in it, with the digests that were signed."""
    if not source_current(world, version) or replaced_package(world, version) or decision_stop(world, version):
        return False
    bundles, tenant = world.service("M08", "report_bundles"), version.tenant_id
    content = world.modules["M08"].repository.read(lambda state: {
        key: row.content_sha256 for key in version.recommendation_version_ids
        if (row := state.versions.get((tenant, key))) and matches_advice(world, version, row)})
    if bundles is None or not content or set(content) != set(version.recommendation_version_ids):
        return False
    try:
        found = [bundles.verify(tenant, version.id, key, digest) for key, digest in content.items()]
    except (PublicationNotFound, PublicationUnavailable):
        return False
    return all(row.consistent and row.bundle_manifest_sha256 == version.bundle_manifest_sha256
               and row.report_content_sha256 == version.report_content_sha256 for row in found)
