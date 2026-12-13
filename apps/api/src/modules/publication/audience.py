"""Resolve a verified Decision against tenant-owned subscription receipts."""
from __future__ import annotations

from longhao_platform.types import PlatformError, utc_now
from .domain import canonical_hash
from .ports import AudienceCandidate, FrozenAudience


def resolve_signed_audience(world, report):
    tenant = world.tenant_id
    scope = report.decision_scope
    policy = report.audience_policy
    codes = set(policy["service_codes"])
    inbox = world.service("M05", "delivery_decisions")
    subscriptions = world.service("M02", "subscriptions")
    now = utc_now()
    binding = None
    kind, ref = "research", ""
    if scope:
        if inbox is None:
            return None
        case = inbox.repository.read(lambda store: store.cases.get(scope["decision_case_id"]))
        kind, ref = scope["portfolio_kind"], scope["portfolio_ref"]
        if (case is None or case.state != "handed_off" or case.conflict_pending
                or case.candidate_id != report.source_candidate_id
                or (case.source.tenant_id, case.source.kind, case.source.portfolio_ref) != (tenant, kind, ref)
                or (case.event["event_id"], case.event["payload_sha256"]) != (scope["event_id"], scope["event_sha256"])
                or case.event["instrument"] != scope["instrument"]):
            return None
        if kind == "member":
            binding = case.source.member_binding
            if not binding or binding.customer_id != case.source.owner_ref:
                return None
            try:
                inbox.intake.verify_current_member(case.source, case.event, now)
            except PlatformError:
                return None
    elif report.source_artifact_ref["kind"] == "decision_event":
        return None

    def read(state):
        choices = {}
        for (owner, _), row in state.entitlements.items():
            if owner != tenant or row.feature_code not in codes:
                continue
            contract = state.contracts.get((tenant, row.contract_id))
            if not contract or contract.customer_id != row.customer_id:
                continue
            source_version = contract.id
            if kind == "member":
                if (row.customer_id, row.id) != (binding.customer_id, binding.entitlement_id):
                    continue
                source_version = canonical_hash(binding.versions())
            elif kind == "model":
                key = tenant, contract.application_id
                sync = subscriptions.sync.get(key, {}) if subscriptions else {}
                receipt = sync.get("receipt", {})
                selection = subscriptions.records.get(key) if subscriptions else None
                service = state.contract_services.get((tenant, row.contract_service_id))
                if (not selection or selection.customer_id != row.customer_id
                        or sync.get("state") != "acknowledged" or receipt.get("application_id") != contract.application_id
                        or row.id not in receipt["entitlement_ids"] or ref not in receipt["portfolio_refs"]
                        or not service or service.contract_id != contract.id):
                    continue
                if selection.portfolios and not any(
                    model["portfolio_ref"] == ref and model["offer_version"] == service.features_snapshot["offer_version"]
                    for model in selection.portfolios
                ):
                    continue
                source_version = canonical_hash(receipt)
            elif row.status != "active":
                continue
            reason = availability(row, contract, now)
            if kind == "member" and row.version != binding.entitlement_version:
                reason = "member_binding_changed"
            candidate = AudienceCandidate(row.customer_id, row.id, row.contract_id, row.version,
                                          not reason, reason or "active_entitlement", source_version)
            prior = choices.get(row.customer_id)
            if not prior or (candidate.eligible, row.id) > (prior.eligible, prior.entitlement_id):
                choices[row.customer_id] = candidate
        return tuple(choices[key] for key in sorted(choices))

    rows = world.modules["M02"].repository.read(read)
    return FrozenAudience(kind, ref, policy["audience_policy_sha256"], rows)


def availability(row, contract, now):
    if not contract or contract.status != "effective" or contract.customer_id != row.customer_id:
        return "contract_not_effective"
    if row.status != "active" or row.restriction_codes or not row.valid_from <= now < row.valid_until:
        return "entitlement_not_active"
    return None
