"""``longhao_platform.app.PlatformRuntime.discover_modules()`` registration hook.

Wires this module's own fake/synthetic adapters when the platform is running
with synthetic providers (local/development/test). There is no real
LINE/SMS/email/entitlement/publication adapter yet, so in production
``LegendflowDeliveryService``'s own guard raises and module discovery
correctly reports M09 as broken (``MODULE_REGISTRATION_FAILED``) rather than
silently serving member data through synthetic channel/entitlement ports.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from typing import Any

from longhao_platform.synthetic_world import SyntheticWorld, world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest
from modules.compliance.gate import CUSTOMER_DISPLAY, SERVICE_ACTIVATION, capability_for_service_code
from modules.decision.research import MEMBER_REVIEW_SCOPE
from modules.publication.audience import availability, resolve_signed_audience
from modules.publication.domain import Publication
from modules.publication.ports import FrozenAudience
from modules.report_signature.domain import ReportVersion, canonical_hash, wire_time
from modules.research.artifacts import shared_asset

from .domain import ActorContext
from .http import create_fastapi_router
from .ports import (
    EntitlementStatus,
    FakeChannelProofPort,
    FakeChannelSendPort,
    FakeEntitlementPort,
    FakeIntegrationKeyPort,
    FakePublicationPort,
    FakePublicationRecipientPort,
    FakeReportAccessPort,
    ReportEligibility,
)
from .repository import InMemoryRepository
from .service import LegendflowDeliveryService


MODULE_ID = "M09"

#: placeholder key for the synthetic webhook adapter only; never used once a
#: real IntegrationKeyPort/secret store is wired in.
_SYNTHETIC_HMAC_KEY = b"m09-synthetic-platform-hmac-key-32-bytes-min!!"


class SyntheticReportEligibility:
    """Read live owner records. Never materialize a second audience or entitlement index."""

    is_fake = True

    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    @staticmethod
    def _signed_report(state, tenant, version_id, now) -> ReportVersion | None:
        report = state.versions.get((tenant, version_id))
        if (not report or (report.tenant_id, report.id) != (tenant, version_id)
                or report.status != "signed" or report.research_intake_only is not False
                or not report.valid_from <= now < report.valid_until
                or (tenant, report.source_candidate_id) in state.superseded_candidates):
            return None
        signature = state.signatures.get((tenant, report.signature_id))
        if (not signature or (signature.tenant_id, signature.id, signature.report_version_id)
                != (tenant, report.signature_id, version_id)
                or signature.content_sha256 != report.report_content_sha256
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
                or manifest["audience_policy"] != policy
                or policy["required_entitlement_state"] != "active"
                or not isinstance(policy["service_codes"], list)
                or not all(isinstance(code, str) and code.strip() for code in policy["service_codes"])
                or policy["audience_policy_sha256"] != canonical_hash(
                    {key: value for key, value in policy.items() if key != "audience_policy_sha256"})):
            return None
        return report

    @staticmethod
    def _published(state, report: ReportVersion, kind: str, ref: str, now: datetime) -> Publication | None:
        tenant = report.tenant_id
        verified = state.verified_reports.get((tenant, report.id))
        if (not verified or verified.revoked is not False or verified.revocation_id
                or (tenant, report.signature_id) in state.revoked_signatures
                or (verified.tenant_id, verified.report_version_id, verified.signature_id)
                != (tenant, report.id, report.signature_id)
                or verified.report_content_sha256 != report.report_content_sha256
                or verified.bundle_manifest_sha256 != report.bundle_manifest_sha256
                or verified.valid_until != report.valid_until):
            return None
        for recommendation in report.bundle_manifest["recommendation_version_ids"]:
            publication_id = state.publications_by_version.get((tenant, recommendation))
            row = state.publications.get((tenant, publication_id))
            if (not row or row.state != "published" or not row.published_at
                    or not report.signed_at <= verified.verified_at <= row.published_at <= now < row.valid_until
                    or (row.tenant_id, row.id, row.recommendation_version_id) != (tenant, publication_id, recommendation)
                    or (row.report_version_id, row.signature_id) != (report.id, report.signature_id)
                    or row.bundle_manifest_sha256 != report.bundle_manifest_sha256 or not row.audience
                    or (row.audience["kind"], row.audience["portfolio_ref"]) != (kind, ref)):
                continue
            # Verify the original scope digest. Its recipients do not determine who
            # can read the shared version today.
            snapshot = state.snapshots.get((tenant, row.audience_snapshot_id))
            if (not snapshot or (snapshot.tenant_id, snapshot.id, snapshot.publication_id)
                    != (tenant, row.audience_snapshot_id, row.id)):
                continue
            frozen = FrozenAudience(kind, ref, report.audience_policy["audience_policy_sha256"], snapshot.candidates)
            if canonical_hash(asdict(frozen)) == snapshot.snapshot_sha256 == row.audience["snapshot_sha256"]:
                return row
        return None

    def _scope(self, report: ReportVersion, customer: str) -> str | None:
        """Only unowned research can be shared. A scoped Decision retains its own authority."""
        tenant = report.tenant_id
        source = self.world.modules["M05"].repository.read(
            lambda state: state.candidates.get((tenant, report.source_candidate_id)))
        if (not source or (source.tenant_id, source.id) != (tenant, report.source_candidate_id)
                or source.status != "ready"):
            return None
        scope = report.decision_scope
        if scope is None:
            if (report.source_artifact_ref["kind"] == "decision_event"
                    or source.customer_distribution_allowed is not True
                    or source.license_scope_ref != "customer_distribution_licensed"):
                return None
            kind = "research"
        else:
            kind = scope["portfolio_kind"]
            licenses = {"model": "decision_model_review", "member": MEMBER_REVIEW_SCOPE}
            if (kind not in licenses or source.license_scope_ref != licenses[kind]
                    or report.source_artifact_ref["kind"] != "decision_event"):
                return None
        for asset_id in [report.report_asset_id, *report.bundle_manifest["evidence_snapshot_asset_ids"]]:
            asset = self.world.assets.get(asset_id)
            if (not asset or asset.asset_id != asset_id
                    or asset.sha256 != sha256(asset.content.encode()).hexdigest()
                    or (asset_id == report.report_asset_id and asset.sha256 != report.report_content_sha256)):
                return None
            if kind == "member":
                if asset.customer_id != customer or asset.classification != "customer_confidential":
                    return None
            elif shared_asset(asset, asset.sha256) is None:
                return None
        return kind

    def resolve(self, context: ActorContext, report_version_id: str, now: datetime) -> ReportEligibility | None:
        tenant, customer = context.tenant_id, context.customer_id
        if (not customer or tenant != self.world.tenant_id
                or self.world.customer_links.get(context.actor_id) != customer):
            return None
        modules = self.world.modules
        member = modules["M01"].repository.read(lambda state: state.customers.get((tenant, customer)))
        if not member or (member.tenant_id, member.id, member.status) != (tenant, customer, "active"):
            return None
        report = modules["M07"].repository.read(
            lambda state: self._signed_report(state, tenant, report_version_id, now))
        if report is None:
            return None
        kind = self._scope(report, customer)
        if kind is None:
            return None
        ref = report.decision_scope["portfolio_ref"] if report.decision_scope else ""
        publication = modules["M08"].repository.read(lambda state: self._published(state, report, kind, ref, now))
        if publication is None:
            return None

        # Model/member Decisions require a current subscription receipt or exclusive
        # binding in addition to the signed service codes. Neither uses delivery rows.
        binding = None
        if report.decision_scope:
            try:
                audience = resolve_signed_audience(self.world, report)
            except PlatformError:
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
                if (owner != tenant or (right.tenant_id, right.id, right.customer_id) != (tenant, key, customer)
                        or right.feature_code not in codes):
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
                        != (tenant, right.last_decision_id, contract.id) or right.id not in decision.entitlement_ids):
                    continue
                capability = capability_for_service_code(right.feature_code)
                if capability and not all(gate.permits(tenant, capability, permission)
                                          for permission in (CUSTOMER_DISPLAY, SERVICE_ACTIVATION)):
                    continue
                return ReportEligibility(
                    tenant_id=tenant, actor_id=context.actor_id, report_version_id=report.id,
                    publication_id=publication.id, signature_id=report.signature_id,
                    content_sha256=report.report_content_sha256, policy_sha256=report.audience_policy["audience_policy_sha256"],
                    scope=kind, owner_customer_id=customer if kind == "member" else None,
                    service_codes=codes, feature_code=right.feature_code, contract_id=contract.id,
                    entitlement=EntitlementStatus(right.id, customer, right.status, decision.id, right.valid_until),
                    entitlement_version=right.version, valid_until=min(service.ends_at, publication.valid_until, report.valid_until),
                )
            return None

        return modules["M02"].repository.read(current)


def register(runtime: Any) -> None:
    repository = InMemoryRepository()
    world = world_for(runtime)
    publications = FakePublicationPort(report_eligibility=SyntheticReportEligibility(world) if world else None)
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
        from workers.tasks.legendflow_delivery.tasks import DispatchWorker

        dispatcher = DispatchWorker(service)
        world.add_worker("M09.dispatch", lambda: dispatcher.run_once("dev-world", world.tenant_id))
    runtime.include_router(router)
