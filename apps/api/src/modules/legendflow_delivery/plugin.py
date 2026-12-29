"""M09 discovery for a configured host or an explicit SyntheticWorld.

``runtime.m09_host`` and ``runtime.m09_context_resolver`` supply PostgreSQL,
trusted ports and member bindings before discovery (see ``composition``). The
in-memory repository and fake ports exist only behind explicit synthetic
providers in test/development. Every other combination, including a host that
carries any synthetic part, raises before a router is published. There is no
fallback between the two modes.
"""
from __future__ import annotations

from copy import copy
from datetime import datetime
from hashlib import sha256
from typing import Any

from longhao_platform.synthetic_world import SyntheticWorld, world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest
from modules.compliance.gate import CUSTOMER_DISPLAY, SERVICE_ACTIVATION, capability_for_service_code
from modules.decision.research import MEMBER_REVIEW_SCOPE, MODEL_REVIEW_SCOPE, SHARED_DISTRIBUTION_SCOPE
from modules.publication.domain import DependencyUnavailableError as BundleUnavailable
from modules.publication.audience import availability, resolve_signed_audience
from modules.report_signature.domain import ReportVersion, canonical_hash, wire_time
from modules.research.artifacts import shared_asset

from .domain import ActorContext, DependencyUnavailableError
from .http import create_fastapi_router
from .ports import (
    CommonReportAuthority,
    CommonReportGrant,
    EntitlementStatus,
    FakeChannelProofPort,
    FakeChannelSendPort,
    FakeEntitlementPort,
    FakeIntegrationKeyPort,
    FakePublicationPort,
    FakePublicationRecipientPort,
    FakeReportAccessPort,
    PublicationSnapshot,
    ReportEligibility,
)
from .repository import InMemoryRepository
from .service import LegendflowDeliveryService


MODULE_ID = "M09"

#: public placeholder for the synthetic runtime only; a configured host that
#: supplies it is refused.
_SYNTHETIC_HMAC_KEY = b"m09-synthetic-platform-hmac-key-32-bytes-min!!"


class _DispatchBundles:
    """Preserve temporary verification errors across M08's nullable member-read API."""

    def __init__(self, bundles):
        self.bundles = bundles

    def verify(self, *args):
        try:
            return self.bundles.verify(*args)
        except BundleUnavailable as exc:
            raise DependencyUnavailableError("signed bundle temporarily unavailable") from exc


class SyntheticReportEligibility:
    """Read live owner records. Never materialize a second audience or entitlement index."""

    is_fake = True

    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    @staticmethod
    def _signed_report(state, tenant, version_id, now, *, dispatch=False) -> ReportVersion | None:
        report = state.versions.get((tenant, version_id))
        if dispatch and report:
            from modules.research.signing import has_newer_version

            # Use the same snapshot for the signature and replacement checks.
            # Existing member history keeps its own withdrawal rules.
            if has_newer_version(state, report):
                return None
            if report.status == "signed" and now < report.valid_from:
                raise DependencyUnavailableError("report validity period has not started")
        if (not report or (report.tenant_id, report.id) != (tenant, version_id)
                or report.status != "signed" or report.research_intake_only is not False
                or not report.valid_from <= now < report.valid_until
                or (tenant, report.source_candidate_id) in state.superseded_candidates):
            return None
        signature = state.signatures.get((tenant, report.signature_id))
        if (not signature or (signature.tenant_id, signature.id, signature.report_version_id)
                != (tenant, report.signature_id, version_id)
                or signature.content_sha256 != report.report_content_sha256
                or signature.signed_file_sha256 != report.signed_file_sha256
                or signature.bundle_sha256 != report.bundle_manifest_sha256
                or signature.signed_at != report.signed_at or not signature.signed_at <= signature.verified_at <= now
                or any(r.signature_id == signature.id for (t, _), r in state.revocations.items() if t == tenant)):
            return None
        manifest = report.bundle_manifest
        policy = report.audience_policy
        if (canonical_hash(manifest) != signature.bundle_sha256
                or manifest["report_asset_id"] != report.report_asset_id
                or manifest["report_content_sha256"] != signature.content_sha256
                or manifest["valid_from"] != wire_time(report.valid_from)
                or manifest["valid_until"] != wire_time(report.valid_until)
                or manifest.get("decision_scope") != report.decision_scope
                or manifest["channel_texts"] != report.channel_texts
                or not report.recommendation_version_ids
                or manifest["recommendation_version_ids"] != report.recommendation_version_ids
                or not report.evidence_snapshot_asset_ids
                or manifest["evidence_snapshot_asset_ids"] != report.evidence_snapshot_asset_ids
                or manifest["audience_policy"] != policy
                or policy["required_entitlement_state"] != "active"
                or not isinstance(policy["service_codes"], list) or not policy["service_codes"]
                or not all(isinstance(code, str) and code.strip() for code in policy["service_codes"])
                or policy["audience_policy_sha256"] != canonical_hash(
                    {key: value for key, value in policy.items() if key != "audience_policy_sha256"})):
            return None
        return report

    def _decision_current(self, report: ReportVersion, now: datetime, *, dispatch: bool) -> bool:
        """Check the originating Decision without enumerating its subscribers."""
        scope = report.decision_scope
        inbox = self.world.service("M05", "delivery_decisions")
        case = inbox.repository.read(lambda store: store.cases.get(scope["decision_case_id"]))
        if (not case or case.id != scope["decision_case_id"] or case.state != "handed_off"
                or case.conflict_pending or case.candidate_id != report.source_candidate_id
                or (case.source.tenant_id, case.source.kind, case.source.portfolio_ref)
                != (report.tenant_id, scope["portfolio_kind"], scope["portfolio_ref"])
                or case.source.reference() != case.event["portfolio"]
                or (case.event["event_id"], case.event["payload_sha256"], case.event["instrument"])
                != (scope["event_id"], scope["event_sha256"], scope["instrument"])):
            return False
        if case.source_blocked:
            if dispatch and case.source_block["reason_code"] == "DECISION_SOURCE_QUERY_UNKNOWN":
                raise DependencyUnavailableError("decision source query pending")
            return False
        try:
            inbox.intake.verify_payload_hash(case.event)
            inbox.intake.verify_evidence(case.source, case.event)
            return inbox.intake.check_current_source(case.source, case.event, now) is None
        except PlatformError as exc:
            if exc.retryable:
                raise DependencyUnavailableError("decision authority unavailable") from exc
            return False

    def _scope(self, report: ReportVersion, customer: str, now: datetime, *, dispatch: bool) -> str | None:
        """Only unowned research can be shared. A scoped Decision retains its own authority."""
        tenant = report.tenant_id
        source = self.world.modules["M05"].repository.read(
            lambda state: state.candidates.get((tenant, report.source_candidate_id)))
        if (not source or (source.tenant_id, source.id) != (tenant, report.source_candidate_id)
                or source.status != "ready" or source.superseded_by_candidate_id is not None):
            return None
        scope = report.decision_scope
        origin = report.source_artifact_ref
        if scope is None:
            if (origin["kind"] not in {"research_candidate", "report"}
                    or origin["system"] != source.artifact_ref["system"]
                    or origin["external_id"] != source.artifact_ref["external_id"]
                    or source.customer_distribution_allowed is not True
                    or source.license_scope_ref != SHARED_DISTRIBUTION_SCOPE):
                return None
            kind = "research"
        else:
            kind = scope["portfolio_kind"]
            licenses = {"model": MODEL_REVIEW_SCOPE, "member": MEMBER_REVIEW_SCOPE}
            if (kind not in licenses or source.license_scope_ref != licenses[kind]
                    or source.external_event_id != scope["decision_case_id"]
                    or (origin["system"], origin["kind"], origin["external_id"], origin["checksum_sha256"])
                    != ("pantheon", "decision_event", scope["event_id"], scope["event_sha256"])
                    or not self._decision_current(report, now, dispatch=dispatch)):
                return None
        assets = self.world.service("M07", "service").assets
        for asset_id in [report.report_asset_id, *report.evidence_snapshot_asset_ids]:
            asset = self.world.assets.get(asset_id)
            if dispatch and asset is None:
                raise DependencyUnavailableError("signed report asset unavailable")
            if (not asset or asset.asset_id != asset_id or assets.sha256_of(tenant, asset_id) != asset.sha256
                    or asset.sha256 != sha256(asset.content.encode()).hexdigest()
                    or (asset_id == report.report_asset_id and asset.sha256 != report.report_content_sha256)):
                return None
            if kind == "member":
                if asset.customer_id != customer or asset.classification != "customer_confidential":
                    return None
            elif shared_asset(asset, asset.sha256) is None:
                return None
        return kind

    def _common_grant(self, report: ReportVersion, now: datetime) -> CommonReportGrant | None:
        # The legacy M07 bundle only names the signal audience. A reviewed
        # model decision or an unowned asset alone never confers wider rights.
        authority: CommonReportAuthority | None = self.world.service("M07", "common_report_authority")
        if authority is None:
            return None
        grant = authority.current(report.tenant_id, report.id)
        if grant is None:
            return None
        if (not isinstance(grant, CommonReportGrant)
                or not grant.covers(report.tenant_id, report.id, report.signature_id,
                                    report.audience_policy["audience_policy_sha256"], report.report_content_sha256, now)
                or grant.bundle_manifest_sha256 != report.bundle_manifest_sha256
                or grant.source_candidate_id != report.source_candidate_id
                or grant.source_ref_sha256 != canonical_hash(report.source_artifact_ref)
                or grant.evidence_sha256 != tuple(
                    self.world.assets[key].sha256 for key in report.evidence_snapshot_asset_ids)):
            raise ValueError("report authorization mismatch")
        return grant

    def resolve(self, context: ActorContext, report_version_id: str, now: datetime) -> ReportEligibility | None:
        tenant, customer = context.tenant_id, context.customer_id
        if (not customer or tenant != self.world.tenant_id
                or self.world.customer_links.get(context.actor_id) != customer):
            return None
        return self._resolve(tenant, customer, context.actor_id, report_version_id, now)

    def guard_delivery(self, world: SyntheticWorld, event: dict) -> None:
        """Bind the original signal to its report. Never mint a ticket or add recipients."""
        tenant = world.tenant_id
        payload = event["payload"]
        publication_id = payload["publication_id"]
        publications = world.service("M09", "publications")

        def readable(customer: str, entitlement_id: str, now: datetime) -> bool:
            try:
                if (event["producer"], event["tenant_id"], event["aggregate_id"]) != ("M08", tenant, publication_id):
                    return False
                snapshot = publications.get(tenant, publication_id)
                if (snapshot.publication_id, snapshot.report_version_id, snapshot.signature_id) != (
                    publication_id, payload["report_version_id"], payload["signature_id"],
                ):
                    return False
                actor = next((actor for actor, owner in world.customer_links.items() if owner == customer), None)
                if not actor:
                    return False
                proof = self._resolve(tenant, customer, actor, snapshot.report_version_id, now,
                                      signal=snapshot, entitlement_id=entitlement_id)
                if not proof or proof.entitlement.entitlement_id != entitlement_id:
                    return False
                store = world.service("M09", "report_access")

                def matches(report_id, digest):
                    actual = store.content_sha256(tenant, report_id)
                    if actual is None:
                        raise DependencyUnavailableError("report digest unavailable", code="report_digest_missing")
                    return actual == digest

                if not matches(snapshot.report_version_id, proof.content_sha256):
                    return False
                for linked_id in snapshot.report_version_ids:
                    if linked_id != snapshot.report_version_id:
                        linked = self._resolve(tenant, customer, actor, linked_id, now, supporting=True)
                        if not linked or not matches(linked_id, linked.content_sha256):
                            return False
                return True
            except OSError as exc:
                raise DependencyUnavailableError("report lookup unavailable") from exc
            except (LookupError, AttributeError, TypeError, ValueError, RuntimeError):
                return False

        publications.guard_report(tenant, publication_id, readable)

    def _resolve(
        self, tenant: str, customer: str, actor: str, report_version_id: str, now: datetime, *,
        signal: PublicationSnapshot | None = None, entitlement_id: str | None = None, supporting: bool = False,
    ) -> ReportEligibility | None:
        modules = self.world.modules
        member = modules["M01"].repository.read(lambda state: state.customers.get((tenant, customer)))
        if not member or (member.tenant_id, member.id, member.status) != (tenant, customer, "active"):
            return None
        dispatch = signal is not None or supporting
        report = modules["M07"].repository.read(
            lambda state: self._signed_report(state, tenant, report_version_id, now, dispatch=dispatch))
        if report is None:
            return None
        publishing = self.world.service("M08", "service")
        if dispatch:
            # A local facade keeps concurrent member queries and workers unchanged.
            publishing = copy(publishing)
            publishing.report_bundles = _DispatchBundles(publishing.report_bundles)
        kind = self._scope(report, customer, now, dispatch=dispatch)
        if kind is None:
            return None
        ref = report.decision_scope["portfolio_ref"] if report.decision_scope else ""
        publication = publishing.readable_publication(
            report, kind, ref, now, for_publication=signal.publication_id if signal else None,
            recipient=(customer, entitlement_id) if signal else None,
        )
        if publication is None:
            return None
        if signal and (signal.recommendation_version_id != publication.recommendation_version_id
                       or signal.signature_id != report.signature_id
                       or report.id not in signal.report_version_ids
                       or not any(text["channel"] == "legendflow" and signal.recommendation_version_id
                                  in text["recommendation_version_ids"] and text["body"] == signal.approved_text
                                  and text["body_sha256"] == signal.body_sha256 for text in report.channel_texts)):
            return None

        # Member Decisions are always exclusive. A restricted model version
        # still needs the original subscription and signed service code.
        grant = None if kind == "member" else self._common_grant(report, now)
        binding = None
        if report.decision_scope and (grant is None or signal):
            try:
                audience = resolve_signed_audience(self.world, report)
            except PlatformError as exc:
                if exc.retryable:
                    raise DependencyUnavailableError("audience authority unavailable") from exc
                return None
            if not audience or (audience.kind, audience.portfolio_ref) != (kind, ref):
                return None
            binding = next((c for c in audience.candidates if c.eligible and c.customer_id == customer), None)
            if not binding:
                return None

        codes = tuple(report.audience_policy["service_codes"])
        gate = self.world.service("M02", "service").service_capabilities

        def current(state):
            for (owner, key), right in state.entitlements.items():
                if owner != tenant or (right.tenant_id, right.id, right.customer_id) != (tenant, key, customer):
                    continue
                if signal and right.id != entitlement_id:
                    continue
                if grant is not None and not grant.eligible_feature(right.feature_code):
                    continue
                if (grant is None or signal) and right.feature_code not in codes:
                    continue
                if binding and (right.contract_id, right.id, right.version) != (
                    binding.contract_id, binding.entitlement_id, binding.entitlement_version,
                ):
                    continue
                contract = state.contracts.get((tenant, right.contract_id))
                service = state.contract_services.get((tenant, right.contract_service_id))
                decision = state.entitlement_decisions.get((tenant, right.last_decision_id))
                if (not isinstance(right.restriction_codes, list) or availability(right, contract, now)
                        or (contract.tenant_id, contract.id) != (tenant, right.contract_id)
                        or not contract.effective_at or contract.effective_at > now or contract.terminated_at
                        or not service or (service.tenant_id, service.id, service.contract_id, service.service_code)
                        != (tenant, right.contract_service_id, contract.id, right.feature_code)
                        or not service.starts_at <= now < service.ends_at
                        or not decision or (decision.tenant_id, decision.id, decision.contract_id)
                        != (tenant, right.last_decision_id, contract.id) or right.id not in decision.entitlement_ids
                        or decision.decision not in {"grant", "keep"} or decision.decided_at > now):
                    continue
                deadline = min(service.ends_at, publication.valid_until, report.valid_until)
                if grant is not None:
                    deadline = min(deadline, grant.valid_until)
                capability = capability_for_service_code(right.feature_code)
                if capability:
                    approval = gate.verified(tenant, capability)
                    if not approval or not {CUSTOMER_DISPLAY, SERVICE_ACTIVATION} <= approval.permissions:
                        continue
                    deadline = min(deadline, approval.valid_until)
                return ReportEligibility(
                    tenant_id=tenant, actor_id=actor, report_version_id=report.id,
                    publication_id=publication.id, signature_id=report.signature_id,
                    content_sha256=report.report_content_sha256, policy_sha256=report.audience_policy["audience_policy_sha256"],
                    scope=kind, owner_customer_id=customer if kind == "member" else None,
                    service_codes=codes, feature_code=right.feature_code, contract_id=contract.id,
                    entitlement=EntitlementStatus(right.id, customer, right.status, decision.id, right.valid_until),
                    entitlement_version=right.version, valid_until=deadline, common_grant=grant,
                )
            return None

        return modules["M02"].repository.read(current)


def _refuse_synthetic_parts(runtime: Any) -> None:
    """Reject what the required ports' ``is_fake`` checks in ``composition`` cannot see."""
    from longhao_platform.app import SyntheticAuthenticator

    from .composition import M09Host, require_trusted

    if any(isinstance(getattr(runtime, name, None), SyntheticAuthenticator)
           for name in ("authenticator", "base_authenticator")):
        raise RuntimeError("M09 host requires a verified authenticator")
    host = getattr(runtime, "m09_host", None)
    if type(host) is not M09Host:
        return  # register_configured rejects it
    # HMAC pads short keys with zero bytes, so a zero-padded copy is the same key.
    if isinstance(host.hmac_key, bytes) and host.hmac_key.rstrip(b"\0") == _SYNTHETIC_HMAC_KEY:
        raise RuntimeError("M09 host requires its own HMAC key")
    if host.publisher is not None:
        require_trusted(host.publisher, "publish", "lookup")


def register(runtime: Any) -> None:
    synthetic = (
        getattr(runtime.config, "environment", None) in {"test", "development"}
        and getattr(runtime.config, "synthetic_providers", None) is True
        and getattr(runtime, "m09_host", None) is None
        and getattr(runtime, "m09_context_resolver", None) is None
    )
    if not synthetic:
        from . import composition

        _refuse_synthetic_parts(runtime)
        composition.register_configured(runtime)
        return

    if any(MODULE_ID in getattr(router, "tags", ()) for router in runtime.routers):
        raise RuntimeError("M09 router already registered")
    repository = InMemoryRepository()
    world = world_for(runtime)
    eligibility = SyntheticReportEligibility(world) if world else None
    publications = FakePublicationPort(report_eligibility=eligibility)
    recipients = FakePublicationRecipientPort()
    entitlements = FakeEntitlementPort()
    report_access = FakeReportAccessPort()
    channel_proof = FakeChannelProofPort()
    channel_send = FakeChannelSendPort()
    integration_keys = FakeIntegrationKeyPort()
    service = LegendflowDeliveryService(
        repository,
        publications=publications,
        recipients=recipients,
        entitlements=entitlements,
        report_access=report_access,
        channel_proof=channel_proof,
        channel_send=channel_send,
        integration_keys=integration_keys,
        hmac_key=_SYNTHETIC_HMAC_KEY,
        environment=runtime.config.environment,
    )

    def context_resolver(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if principal.actor_type == "service":
            principal_type = "service"
        elif principal.actor_type == "customer":
            principal_type = "customer"
        else:
            principal_type = "staff"
        return ActorContext(
            tenant_id=str(principal.tenant_id),
            actor_id=str(principal.actor_id),
            roles=principal.roles,
            principal_type=principal_type,
            # A signed-in member acts as the M01 customer its LegendFlow identity is linked to.
            customer_id=(world.customer_for(str(principal.actor_id)) if world is not None else str(principal.actor_id))
            if principal_type == "customer" else None,
        )

    router = create_fastapi_router(service, context_resolver)
    if world is not None:
        # Development only: receive subscribed events and expose fakes to cross-module projections.
        from workers.tasks.legendflow_delivery.consumer import M09EventConsumer

        world.bind(
            MODULE_ID,
            repository,
            consumer=M09EventConsumer(repository, service),
            service=service,
            publications=publications,
            recipients=recipients,
            entitlements=entitlements,
            report_access=report_access,
            channel_proof=channel_proof,
            channel_send=channel_send,
            integration_keys=integration_keys,
        )
        world.on("publication.created", eligibility.guard_delivery, before_consumers=True)
        from workers.tasks.legendflow_delivery.tasks import DispatchWorker

        dispatcher = DispatchWorker(service)
        world.add_worker("M09.dispatch", lambda: dispatcher.run_once("dev-world", world.tenant_id))
    runtime.include_router(router)
