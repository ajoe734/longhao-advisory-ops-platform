"""Development-only projections between module fakes, driven by published events.

A module's fake lookup port (for example M02's application source) stands in
for a read of another module's data. In production that read is a real
adapter over the owning module's store; here each projection copies the
owning module's current record into the downstream fake when the owning
module publishes the corresponding event. Projections never write into the
owning module and never decide anything: they only make already-recorded
facts visible to the next module.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Callable
from uuid import UUID

from longhao_platform.synthetic_world import SyntheticWorld

if TYPE_CHECKING:
    from modules.aml_cft.ports import OriginalPayment
    from modules.contracts_entitlements.domain import ApplicationSnapshot
    from modules.finance_control.closing import OpenLedger
    from modules.kyc_suitability.domain import ServiceAssessment


def _parse(value: str | None) -> datetime | None:
    return None if not value else datetime.fromisoformat(value.replace("Z", "+00:00"))


def _read(world: SyntheticWorld, module_id: str, reader: Callable[[Any], Any]) -> Any:
    binding = world.modules.get(module_id)
    return None if binding is None else binding.repository.read(reader)


# ---------------------------------------------------------------- applications
def _m01_application(world: SyntheticWorld, application_id: str) -> Any:
    return _read(world, "M01", lambda state: state.applications.get((world.tenant_id, application_id)))


def project_application_to_m02(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """M02 reads the application (selections, version, state) it is signing/accepting."""
    application_id = envelope["payload"].get("application_id")
    applications = world.service("M02", "applications")
    if not application_id or applications is None:
        return
    snapshot = current_application_snapshot(world, world.tenant_id, application_id)
    if snapshot is not None:
        applications.register(snapshot)


def current_application_snapshot(world: SyntheticWorld, tenant_id: str, application_id: str) -> ApplicationSnapshot | None:
    """M01 can withdraw a signed application without emitting another application event."""
    if tenant_id != world.tenant_id:
        return None
    application = _m01_application(world, application_id)
    if application is None:
        return None
    from modules.contracts_entitlements.domain import ApplicationSnapshot

    return ApplicationSnapshot(
        id=application.id,
        tenant_id=application.tenant_id,
        version=application.version,
        customer_id=application.customer_id,
        package_version_id=application.package_version_id,
        service_selections=tuple(dict(row) for row in application.service_selections),
        intent=application.intent,
        preceding_contract_id=application.preceding_contract_id,
        state=application.state,
        customer_signature_id=application.customer_signature_id,
    )


def project_revision_to_m02(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """New terms need their own suitability assessment. KYC and AML are about the person and stay."""
    project_application_to_m02(world, envelope)
    gates = world.service("M02", "gates")
    if gates is not None:
        gates.clear_suitability(world.tenant_id, envelope["payload"]["application_id"])


def project_application_to_m04(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """M04 checks which customer an application belongs to before screening it."""
    payload = envelope["payload"]
    applications = world.service("M04", "applications")
    if applications is not None and payload.get("application_id") and payload.get("customer_id"):
        applications.register(world.tenant_id, payload["application_id"], payload["customer_id"])


def project_customer_to_m03(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    customers = world.service("M03", "customers")
    customer_id = envelope["payload"].get("customer_id")
    if customers is None or not customer_id:
        return
    customer = _read(world, "M01", lambda state: state.customers.get((world.tenant_id, customer_id)))
    customers.register(world.tenant_id, customer_id, getattr(customer, "version", 1))


def _application_id_for_kyc_refresh(world: SyntheticWorld, payload: dict[str, Any]) -> str | None:
    """kyc.refresh_required carries customer_id + submission_id, not application_id."""
    customer_id = payload.get("customer_id")
    submission_id = payload.get("submission_id")
    if not customer_id or not submission_id:
        return None

    def reader(state: Any) -> str | None:
        return next(
            (app.id for (tenant, _), app in state.applications.items()
             if tenant == world.tenant_id and app.customer_id == customer_id and app.kyc_submission_id == submission_id),
            None,
        )

    return _read(world, "M01", reader)


def project_signed_application_to_m03(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """M03 starts/continues KYC only for an application the customer has signed.

    Reads the signature off M01's live application record rather than the
    envelope payload, so gate events that carry no signature fields (KYC
    decision/refresh, suitability, business clearance) can also re-sync the
    cached version M03 uses for ETag CAS.
    """
    payload = envelope["payload"]
    applications = world.service("M03", "applications")
    application_id = payload.get("application_id")
    if application_id is None and envelope["event_type"] == "kyc.refresh_required":
        application_id = _application_id_for_kyc_refresh(world, payload)
    if applications is None or not application_id:
        return
    application = _m01_application(world, application_id)
    if application is None or not application.customer_signature_id or application.customer_signed_at is None:
        return
    applications.register(
        world.tenant_id,
        application_id,
        application.customer_id,
        application.customer_signature_id,
        application.customer_signed_at,
        version=application.version,
    )


def project_m01_application_version_to_m02_m03(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """M01 bumps application.version when it consumes a KYC/suitability/clearance
    gate event; M02's cached application snapshot and M03's cached signed
    application must pick up that live version or their next CAS write sees a
    stale ETag.
    """
    payload = envelope["payload"]
    application_id = payload.get("application_id")
    if application_id is None and envelope["event_type"] == "kyc.refresh_required":
        application_id = _application_id_for_kyc_refresh(world, payload)
    if not application_id:
        return
    synthetic_envelope = {"payload": {"application_id": application_id}}
    project_application_to_m02(world, synthetic_envelope)
    project_signed_application_to_m03(world, synthetic_envelope)


def project_registration_recheck(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """M02 re-reads the KYC condition of applications that follow the website check.

    M01 holds an approval back while the latest website data is unchecked and
    lets it count again afterwards. Only an application still in progress
    follows, so a signed contract keeps the gate it was accepted with.
    """
    customer_id = envelope["payload"].get("customer_id")
    gates = world.service("M02", "gates")
    followers = _read(world, "M01", lambda state: [
        (app, state.kyc_status(app)) for (tenant, _), app in state.applications.items()
        if tenant == world.tenant_id and app.customer_id in state.linked_customers(tenant, customer_id)
        and app.kyc_status in {"approved", "refresh_required"} and app.state not in {"accepted", "rejected", "withdrawn"}
    ]) or []
    if gates is None or not followers:
        return
    from modules.contracts_entitlements.ports import KycStatus

    for app, decision in followers:
        gates.set_kyc(world.tenant_id, app.id, KycStatus(
            submission_id=app.kyc_submission_id, decision=decision,
            version=_version_of(world, "M03", "submissions", app.kyc_submission_id),
        ))
        project_m01_application_version_to_m02_m03(world, {
            "event_type": envelope["event_type"], "payload": {"application_id": app.id},
        })


def project_company_decision_to_m03(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """Every company decision bumps application.version in M01, so a case returned
    for correction can only be reassessed once M03 holds that version. Accepting
    also bumps customer.version (prospect/applicant -> active).
    """
    project_signed_application_to_m03(world, envelope)
    application_id = envelope["payload"].get("application_id")
    application = _m01_application(world, application_id) if application_id else None
    if application is None or not application.customer_id:
        return
    project_customer_to_m03(world, {"payload": {"customer_id": application.customer_id}})


def project_employee_departure_to_m03(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """ownership.employee_departed clears the maintenance owner on every M01
    customer that had it, but the payload does not name which customers
    changed; refresh every customer M03 already knows about.
    """
    customers = world.service("M03", "customers")
    if customers is None:
        return
    for customer_id in customers.known_customer_ids(world.tenant_id):
        project_customer_to_m03(world, {"payload": {"customer_id": customer_id}})


def project_consent_as_evidence(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """Downstream modules cite a recorded M01 consent by id as evidence (e-sign, AML/KYC declarations)."""
    payload = envelope["payload"]
    if payload.get("granted") and payload.get("consent_id"):
        world.register_asset(
            f"consent {payload['purpose']} {payload['consent_id']}",
            asset_id=payload["consent_id"],
            customer_id=payload.get("customer_id"),
            classification="customer_confidential",
        )


# -------------------------------------------------------- M02 acceptance gates
def _version_of(world: SyntheticWorld, module_id: str, collection: str, record_id: str) -> int:
    record = _read(world, module_id, lambda state: getattr(state, collection).get((world.tenant_id, record_id)))
    return int(getattr(record, "version", 1) or 1)


def project_kyc_gate(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """M02 re-reads the current KYC decision for the application before acceptance.

    An approval recorded while the website data waits for a check does not count yet.
    """
    payload = envelope["payload"]
    gates = world.service("M02", "gates")
    if gates is None or not payload.get("application_id"):
        return
    from modules.contracts_entitlements.ports import KycStatus

    held = payload["decision"] == "approved" and _read(world, "M01", lambda state: any(
        state.kyc_status(app) == "refresh_required" for (tenant, app_id), app in state.applications.items()
        if (tenant, app_id) == (world.tenant_id, payload["application_id"])
    ))
    gates.set_kyc(world.tenant_id, payload["application_id"], KycStatus(
        submission_id=payload["submission_id"],
        decision="refresh_required" if held else payload["decision"],
        version=_version_of(world, "M03", "submissions", payload["submission_id"]),
    ))


def _suitability_by_service(world: SyntheticWorld, application: Any) -> tuple[dict[str, ServiceAssessment], set[str]]:
    """Use M03's standing assessments for sold services and identify any never assessed.

    Ignore assessments before a revised application's latest customer signature,
    matching M01EventConsumer._assessed_before_revision.
    """
    from modules.kyc_suitability.domain import standing_assessments_by_service

    sold = {row["service_code"].strip().lower() for row in application.service_selections}
    signed = _read(world, "M01", lambda state: [
        row.applied_at for row in state.inbox.values()
        if (row.tenant_id, row.event_type, row.aggregate_id) == (world.tenant_id, "application.customer_signed", application.id)
        and row.result_code == "customer_signature_applied"
    ]) or []
    if application.state == "draft" and signed:
        return {}, set(sold)
    cutoff = max(signed) if len(signed) > 1 else None
    assessments = _read(world, "M03", lambda state: sorted(
        (row for (tenant, _), row in state.assessments.items()
         if tenant == world.tenant_id and row.application_id == application.id
         and (cutoff is None or (row.assessed_at or row.created_at) >= cutoff)),
        key=lambda row: row.version,
    ))
    standing = standing_assessments_by_service(assessments)
    return {code: standing[code] for code in sold & standing.keys()}, sold - standing.keys()


def project_kyc_refresh_to_suitability_gate(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """Mark services whose latest assessment became ``reassessment_due`` without suspending active contracts."""
    gates = world.service("M02", "gates")
    submission_id = envelope["payload"].get("submission_id")
    if gates is None or not submission_id:
        return
    application_id = _read(world, "M03", lambda state: (
        state.submissions[(world.tenant_id, submission_id)].application_id
        if (world.tenant_id, submission_id) in state.submissions else None
    ))
    if not application_id:
        return
    current = gates.suitability_port().current(world.tenant_id, application_id)
    if current is None:
        return
    application = _m01_application(world, application_id)
    if application is None or not application.service_selections:
        return
    decided, _ = _suitability_by_service(world, application)
    due = frozenset(code for code, row in decided.items() if row.status == "reassessment_due")
    if due != current.reassessment_due_services:
        gates.set_suitability(world.tenant_id, application_id, replace(current, reassessment_due_services=due))


def project_suitability_gate(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """A denial stands until that same service is assessed again.

    A combined denial of other services never lifts it, even if the rule found this service suitable. Without a
    denial, a service nobody has assessed leaves the application ``pending``, never ``not_suitable``. An
    assessment that decides none of the services sold here changes nothing, even if theirs are due again.
    ``reassessment_due_services`` blocks new company acceptance without suspending active entitlements.
    """
    payload = envelope["payload"]
    gates = world.service("M02", "gates")
    if gates is None:
        return
    from modules.contracts_entitlements.ports import SuitabilityStatus

    assessment_id, state = payload["assessment_id"], payload["state"]
    denied: frozenset[str] | None = None
    unassessed_set: frozenset[str] = frozenset()
    due: frozenset[str] = frozenset()
    application = _m01_application(world, payload["application_id"])
    if application is not None and application.suitability_assessment_id != payload["assessment_id"]:
        return  # M01 did not take it, for example because the customer has replaced the terms it was about.
    if application is not None and application.service_selections:
        decided, unassessed = _suitability_by_service(world, application)
        if all(item.assessment.id != assessment_id for item in decided.values()):
            return
        denials = [item.assessment for item in decided.values() if item.status == "not_suitable"]
        if denials:
            assessment_id, state = max(denials, key=lambda row: row.version).id, "not_suitable"
        elif unassessed:
            state = "pending"
        elif state == "not_suitable":
            # The joint denial only concerns unsold services. Require positive
            # evidence for every sold service before permitting acceptance.
            statuses = {item.status for item in decided.values()}
            state = "pending"
            if statuses <= {"suitable", "conditional"}:
                state = "conditional" if "conditional" in statuses else "suitable"
        denied = frozenset(code for code, row in decided.items() if row.status == "not_suitable")
        unassessed_set = frozenset(unassessed)
        due = frozenset(code for code, row in decided.items() if row.status == "reassessment_due")
    gates.set_suitability(world.tenant_id, payload["application_id"], SuitabilityStatus(
        assessment_id=assessment_id,
        state=state,
        version=_version_of(world, "M03", "assessments", assessment_id),
        denied_services=denied,
        unassessed_services=unassessed_set,
        reassessment_due_services=due,
    ))


def project_clearance_gate(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    payload = envelope["payload"]
    gates = world.service("M02", "gates")
    if gates is None:
        return
    from modules.contracts_entitlements.ports import ClearanceStatus

    gates.set_clearance(world.tenant_id, payload["application_id"], ClearanceStatus(
        clearance_id=payload["clearance_id"],
        decision=payload["decision"],
        version=_version_of(world, "M04", "clearances", payload["clearance_id"]),
        expires_at=_parse(payload.get("expires_at")),
    ))


class SyntheticOriginalPaymentAccess:
    """Read the original confirmed M14 transaction through the synthetic world."""

    is_fake = True

    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    def confirmed_payment(self, tenant_id: str, payment_id: str) -> OriginalPayment | None:
        from modules.aml_cft.ports import OriginalPayment

        def received(state):
            payment = state.payments.get((tenant_id, payment_id))
            held = any(tenant == tenant_id and row.payment_id == payment_id and row.held_receipt and row.status != "resolved"
                       for (tenant, _), row in state.reconciliation_items.items())
            # A receipt from another payer reached the provider but is not booked until this check clears it.
            return payment if payment is not None and (payment.paid_at is not None or held) else None

        payment = _read(self.world, "M14", received)
        if payment is None or payment.application_id is None:
            return None
        return OriginalPayment(application_id=payment.application_id, customer_id=payment.customer_id)


class SyntheticPayerChecks:
    """Tell M14 only whether the restricted case on a payment ended in clearance."""

    is_fake = True

    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    def cleared(self, tenant_id: str, payment_id: str) -> bool:
        def decided(state):
            case = state.cases.get((tenant_id, state.case_id_by_payment.get((tenant_id, payment_id), "")))
            return case is not None and case.state == "cleared"

        return bool(_read(self.world, "M04", decided))


class SyntheticLedgers:
    """Report to the month close what payables, unpaid approvals and commission runs still have open."""

    is_fake = True

    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    def open_items(self, tenant_id: str, period_start: date, period_end: date) -> list[OpenLedger]:
        from modules.finance_control.closing import OpenLedger

        spending = self.world.modules["M14"].services["spending"]
        found = spending.open_items(UUID(tenant_id), period_start.isoformat(), period_end.isoformat())
        ledgers = [OpenLedger(name, tuple(ids)) for name, ids in found.items()]
        # Without M12 in this process the close keeps naming the ledger as not connected.
        runs = _read(self.world, "M12", lambda state: tuple(
            run.id for (tenant, _), run in state.runs.items()
            if tenant == tenant_id and run.state not in {"exported", "rejected", "failed"}
            and run.period_start < period_end and period_start < run.period_end))
        return ledgers if runs is None else [*ledgers, OpenLedger("commission_payouts", runs)]


def project_payment_condition(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """M02 activates entitlements only once the application's payment condition is met."""
    payload = envelope["payload"]
    payments = world.service("M02", "payments")
    if payments is not None and payload.get("application_id"):
        payments.record_received(world.tenant_id, payload["application_id"], payload["payment_id"])
        subscriptions = world.service("M02", "subscriptions")
        renewed = subscriptions.renewed_periods_paid(world.tenant_id, payload["application_id"], payload["payment_id"]) if subscriptions else ()
        for contract_service_id in renewed:
            payments.set_period(world.tenant_id, contract_service_id, payload["payment_id"])
        if renewed:
            return
        if subscriptions is None or subscriptions.matches_payment(world.tenant_id, payload["application_id"], payload["payment_id"]):
            payments.set_condition(world.tenant_id, payload["application_id"], payload["payment_id"])


def project_confirmed_refund(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """Copy M14 confirmed facts before the owning M02 and M12 consumers recheck."""
    if envelope["tenant_id"] != world.tenant_id:
        return
    payload = envelope["payload"]
    refund = _read(world, "M14", lambda state: state.refunds.get((world.tenant_id, payload["refund_id"])))
    if (refund is None or refund.confirmed_at is None
            or refund.contract_id != payload["contract_id"] or refund.original_payment_id != payload["original_payment_id"]
            or (refund.allocation_snapshot_id is not None and refund.allocation_snapshot_id != payload["allocation_snapshot_id"])):
        return
    from modules.commissions.ports import ConfirmedRefundBasis
    from modules.finance_control.traceability import refunded_on_payment

    commission_basis = world.service("M12", "revenue")
    if commission_basis is not None:
        reversals: dict[str, Decimal] = {}
        for allocation in refund.allocations:
            if allocation.recognition_id is not None and allocation.earned_reversal_amount > 0:
                reversals[allocation.recognition_id] = (
                    reversals.get(allocation.recognition_id, Decimal("0")) + allocation.earned_reversal_amount
                )
        commission_basis.add_confirmed_refund(world.tenant_id, ConfirmedRefundBasis(
            refund.id, payload["allocation_snapshot_id"], refund.currency, tuple(sorted(reversals.items())),
        ))

    payments = world.service("M02", "payments")
    if payments is None:
        return
    def fully_returned(state):
        payment = state.payments.get((world.tenant_id, refund.original_payment_id))
        if payment is not None and refunded_on_payment(state, payment) >= payment.amount:
            return payment
        return None

    payment = _read(world, "M14", fully_returned)
    if (payment is not None and payment.application_id
            and payments.condition_ref(world.tenant_id, payment.application_id) == payment.id):
        payments.set_condition(world.tenant_id, payment.application_id, None)
    if payment is not None:
        payments.clear_periods(world.tenant_id, payment.id)


# ------------------------------------------------- research -> publication
def project_validated_candidate_to_m07(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """M07 only drafts reports for an existing review case and a known candidate lineage."""
    payload = envelope["payload"]
    if payload.get("validation_result") not in (None, "validated", "passed", "accepted"):
        return
    from modules.decision.research import MEMBER_REVIEW_SCOPE

    candidate = _read(world, "M05", lambda state: state.candidates.get((world.tenant_id, payload["candidate_id"])))
    if candidate is not None and candidate.license_scope_ref == MEMBER_REVIEW_SCOPE:
        # UC-05 may queue internal review. Member-scoped M07/M08 handoff needs
        # a scoped audience contract before the report can reach publication.
        return
    review_cases = world.service("M07", "review_cases")
    candidates = world.service("M07", "candidates")
    if review_cases is not None and payload.get("review_case_id"):
        review_cases.add(world.tenant_id, payload["review_case_id"])
    if candidates is not None:
        candidates.add(world.tenant_id, payload["candidate_id"])


def project_signed_report_to_m08(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """Bind the tenant's exact verified package to one immutable subscription cut."""
    from modules.decision.research_port import DecisionResearchPort
    from modules.publication.audience import resolve_signed_audience
    from modules.report_signature.domain import canonical_hash
    from modules.research.service import matches_advice

    payload = envelope["payload"]
    bundles = world.service("M08", "report_bundles")
    report_id = payload["report_version_id"]
    report = _read(world, "M07", lambda state: state.versions.get((world.tenant_id, report_id)))
    if (not bundles or not report or report.status != "signed" or report.signature_id != payload["signature_id"]
            or canonical_hash(report.bundle_manifest) != report.bundle_manifest_sha256
            or report.decision_scope != report.bundle_manifest.get("decision_scope")
            or report.audience_policy != report.bundle_manifest["audience_policy"]
            or report.channel_texts != report.bundle_manifest["channel_texts"]
            or report.recommendation_version_ids != report.bundle_manifest["recommendation_version_ids"]
            or report.bundle_manifest_sha256 != payload["bundle_manifest_sha256"]
            or report.report_content_sha256 != payload["report_content_sha256"]):
        return
    candidate = _read(world, "M05", lambda state: state.candidates.get((world.tenant_id, report.source_candidate_id)))
    if candidate is None or (candidate.license_scope_ref in {"decision_member_review_only", "decision_model_review"}
                             and not report.decision_scope):
        return
    inbox = world.service("M05", "delivery_decisions")
    if report.decision_scope and inbox and DecisionResearchPort(inbox).lost(report.decision_scope["decision_case_id"]):
        return  # The signature stays on record. A decision its source ended is not published.
    audience = resolve_signed_audience(world, report)
    if audience is None:
        return
    versions = _read(world, "M08", lambda state: [
        (v, state.series[t, v.series_id]) for (t, _), v in state.versions.items()
        if t == world.tenant_id and v.id in report.recommendation_version_ids
        and report_id in v.supporting_report_version_ids and report.source_candidate_id == v.source_candidate_id
    ])
    for version, series in versions:
        if not matches_advice(world, report, version):
            continue
        if report.decision_scope and series.strategy_scope_ref != f"{audience.kind}:{audience.portfolio_ref}":
            continue
        if not any(text["channel"] == "legendflow" and version.id in text["recommendation_version_ids"]
                   for text in report.channel_texts):
            continue
        bundles.register(world.tenant_id, report_id, version.id, audience=audience,
                         content_sha256=version.content_sha256, report_content_sha256=report.report_content_sha256,
                         bundle_manifest_sha256=report.bundle_manifest_sha256)


def recover_signed_publications(world: SyntheticWorld) -> int:
    """Publish a signed package once whatever stopped it is repaired. The signature is never asked for again.

    M08 keeps one publication per advice, so a package that already published is left alone. A revoked,
    replaced, expired or ended package stays stopped.
    """
    from longhao_platform.types import utc_now
    from modules.publication.domain import NotFoundError
    from modules.research.signing import bundle_ready, decision_stop, replaced_package

    binding, now = world.modules.get("M08"), utc_now()
    if binding is None or "M07" not in world.modules or world.service("M08", "report_bundles") is None:
        return 0

    def signed(state: Any) -> list[tuple[Any, dict[str, Any]]]:
        revoked = {row.signature_id for (tenant, _), row in state.revocations.items() if tenant == world.tenant_id}
        verified = {row.aggregate_id: row.envelope() for (tenant, _), row in state.outbox.items()
                    if tenant == world.tenant_id and row.event_type == "report.signature_verified"}
        return [(row, verified[row.id]) for (tenant, _), row in state.versions.items()
                if tenant == world.tenant_id and row.status == "signed" and row.id in verified
                and row.signature_id not in revoked and row.valid_until > now
                and (tenant, row.source_candidate_id) not in state.superseded_candidates]

    def stopped(state: Any) -> list[tuple[Any, dict[str, Any]]]:
        """Signature received, nothing published and nothing still working on it."""
        rows = []
        for version, envelope in versions:
            mine = [row for key in version.recommendation_version_ids if (row := state.versions.get((world.tenant_id, key)))]
            working = any(job.status in {"pending", "retry", "leased"} and job.payload.get("recommendation_version_id")
                          in version.recommendation_version_ids for job in state.jobs.values())
            if (mine and not working and (world.tenant_id, version.id) in state.verified_reports
                    and all(row.valid_until > now and (world.tenant_id, row.id) not in state.publications_by_version for row in mine)):
                rows.append((version, envelope))
        return rows

    versions = _read(world, "M07", signed) or []
    repaired = 0
    for version, envelope in _read(world, "M08", stopped) or []:
        if replaced_package(world, version) or decision_stop(world, version):
            continue
        if not bundle_ready(world, version):
            try:
                project_signed_report_to_m08(world, envelope)
            except NotFoundError:
                continue
        if bundle_ready(world, version):
            binding.repository.atomic(lambda state: binding.services["service"].apply_report_signature_verified(
                state, world.tenant_id, envelope["payload"], event_id=envelope["event_id"],
                correlation_id=envelope["correlation_id"]))
            repaired += 1
    return repaired


def _entitlement_status(world: SyntheticWorld, entitlement_id: str) -> Any:
    from modules.legendflow_delivery.ports import EntitlementStatus

    from modules.publication.audience import availability
    from longhao_platform.types import utc_now

    def read(state):
        row = state.entitlements.get((world.tenant_id, entitlement_id))
        return row, state.contracts.get((world.tenant_id, row.contract_id)) if row else None

    row, contract = _read(world, "M02", read)
    if row is None:
        return None
    return EntitlementStatus(entitlement_id=row.id, customer_id=row.customer_id, state=availability(row, contract, utc_now()) or "active",
                             decision_id=row.last_decision_id or row.id, valid_until=row.valid_until)


def project_publication_to_m09(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """Before M09 dispatches: the published snapshot, its recipients and their entitlements."""
    payload = envelope["payload"]
    publications = world.service("M09", "publications")
    if publications is None:
        return
    from modules.legendflow_delivery.ports import PublicationSnapshot, RecipientSnapshot

    publication_id = payload["publication_id"]
    publication, version, recipients = _read(world, "M08", lambda state: (
        state.publications.get((world.tenant_id, publication_id)),
        None,
        [r for (t, _), r in state.recipients.items() if t == world.tenant_id and r.publication_id == publication_id],
    ))
    if publication is None:
        return
    version = _read(world, "M08", lambda state: state.versions.get((world.tenant_id, publication.recommendation_version_id)))
    report = _read(world, "M07", lambda state: state.versions.get((world.tenant_id, publication.report_version_id)))
    texts = list(getattr(report, "channel_texts", None) or [])
    text = next((row for row in texts if row.get("channel") == "legendflow"
                 and version.id in row["recommendation_version_ids"]), None)
    if not text or report.signature_id != publication.signature_id:
        return
    projected = PublicationSnapshot(
        publication_id=publication.id,
        report_version_id=publication.report_version_id,
        signature_id=publication.signature_id,
        recommendation_series_id=version.series_id,
        recommendation_version_id=version.id,
        action=version.action,
        approved_text=text.get("body", ""),
        body_sha256=text.get("body_sha256", ""),
        report_version_ids=tuple(version.supporting_report_version_ids),
        published_at=publication.published_at or publication.created_at,
        valid_until=publication.valid_until,
    )
    if report.decision_scope and report.decision_scope["portfolio_kind"] == "member":
        def authorized(customer_id, entitlement_id):
            return publications.report_eligibility.permits_member(report, customer_id, entitlement_id)

        publications.guard(world.tenant_id, publication_id, authorized)
    from uuid import UUID, uuid5
    snapshot = _read(world, "M08", lambda state: state.snapshots[world.tenant_id, publication.audience_snapshot_id])
    stopped = [
        RecipientSnapshot(str(uuid5(UUID(snapshot.id), c.customer_id)), c.customer_id, c.entitlement_id,
                          c.entitlement_version, c.reason_code, eligible=False)
        for c in snapshot.candidates if not c.eligible
    ]
    world.service("M09", "recipients").set(world.tenant_id, publication_id, stopped + [
        RecipientSnapshot(recipient_id=r.id, customer_id=r.customer_id, entitlement_id=r.entitlement_id,
                          entitlement_version=r.entitlement_version, eligibility_reason=r.eligibility_reason)
        for r in recipients
    ])
    for r in recipients:
        world.service("M09", "entitlements").track(
            world.tenant_id, r.entitlement_id, lambda key=r.entitlement_id: _entitlement_status(world, key),
        )
    if report is not None:
        world.service("M09", "report_access").register(
            world.tenant_id, publication.report_version_id, report.bundle_manifest.get("report_content_sha256", ""))
    # Expose the snapshot last. Until the report store acknowledges the exact digest,
    # prepare_dispatch must return retry instead of permanently suppressing recipients.
    publications.register(world.tenant_id, projected)


def recover_publication_reading(world: SyntheticWorld) -> None:
    """Resume a missing projection even after the relay has exhausted its short retry window."""
    from longhao_platform.types import utc_now
    from modules.legendflow_delivery.plugin import SyntheticReportEligibility
    from modules.legendflow_delivery.domain import DependencyUnavailableError
    from modules.research.signing import decision_stop, replaced_package

    delivery = world.modules.get("M09")
    publishing = world.service("M08", "service")
    if not delivery or not delivery.consumer or not publishing:
        return
    tenant, now = world.tenant_id, utc_now()
    events = [event for event in world.events if event["event_type"] == "publication.created"
              and event["producer"] == "M08" and event["tenant_id"] == tenant]
    if not events:
        return
    pending = delivery.repository.read(lambda state: [
        event for event in events if (tenant, "M09", "M08", event["event_id"]) not in state.inbox
    ])
    for event in pending:
        payload = event["payload"]
        report = _read(world, "M07", lambda state: SyntheticReportEligibility._signed_report(
            state, tenant, payload["report_version_id"], now))
        if (not report or report.signature_id != payload["signature_id"]
                or report.bundle_manifest_sha256 != payload["bundle_manifest_sha256"]
                or replaced_package(world, report) or decision_stop(world, report)):
            continue
        scope = report.decision_scope
        kind, ref = (scope["portfolio_kind"], scope["portfolio_ref"]) if scope else ("research", "")
        publication = publishing.readable_publication(report, kind, ref, now, for_publication=payload["publication_id"])
        asset = world.assets.get(report.report_asset_id)
        if (not publication or publication.audience_snapshot_id != payload["audience_snapshot_id"]
                or not asset or asset.asset_id != report.report_asset_id
                or not sha256(asset.content.encode("utf-8")).hexdigest() == asset.sha256 == report.report_content_sha256):
            continue
        try:
            project_publication_to_m09(world, event)
        except (TimeoutError, DependencyUnavailableError):
            continue
        # The original event and inbox key keep dispatch idempotent. M09 still checks
        # the original recipients, live entitlements and report access before sending.
        delivery.consumer.consume(event)


def project_entitlement_to_m09(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    entitlements = world.service("M09", "entitlements")
    status = _entitlement_status(world, envelope["payload"]["entitlement_id"])
    if entitlements is not None and status is not None:
        entitlements.set(world.tenant_id, status)


# ------------------------------------------------------------- commissions
def _current_owner(world: SyntheticWorld, customer_id: str) -> str | None:
    def reader(state: Any) -> str | None:
        assignment_id = state.current_assignment.get((world.tenant_id, customer_id))
        assignment = state.assignments.get((world.tenant_id, assignment_id)) if assignment_id else None
        return None if assignment is None or assignment.valid_until is not None else assignment.owner_actor_id
    return _read(world, "M11", reader)


def _customer_year(world: SyntheticWorld, customer_id: str) -> int:
    """Years since the customer's first effective contract (M02), starting at 1."""
    def reader(state: Any) -> list[datetime]:
        return [row.effective_at for (tenant, _), row in state.contracts.items()
                if tenant == world.tenant_id and row.customer_id == customer_id and getattr(row, "effective_at", None)]
    starts = _read(world, "M02", reader) or []
    if not starts:
        return 1
    from datetime import timezone
    first = min(starts)
    return max(1, (datetime.now(timezone.utc) - first).days // 365 + 1)


def _set_cohort(world: SyntheticWorld, customer_id: str) -> None:
    ownership = world.service("M12", "ownership")
    if ownership is None or not customer_id:
        return
    from modules.commissions.ports import CohortFact

    customer = _read(world, "M01", lambda state: state.customers.get((world.tenant_id, customer_id)))
    ownership.set(world.tenant_id, CohortFact(
        customer_id=customer_id,
        customer_year=_customer_year(world, customer_id),
        # a first-year customer has not renewed yet; renewal history is not modelled in the dev world
        continuous_auto_renew=False,
        current_owner_id=_current_owner(world, customer_id),
        marketing_attribution_id=getattr(customer, "original_marketing_attribution_id", None),
    ))


def project_recognition_to_m12(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    """M12 reads finance-confirmed revenue, the customer cohort and any approved sales conversion."""
    revenue = world.service("M12", "revenue")
    conversions = world.service("M12", "conversions")
    payload = envelope["payload"]
    if revenue is None or conversions is None:
        return
    recognition = _read(world, "M14", lambda state: state.revenue_recognitions.get((world.tenant_id, payload["recognition_id"])))
    contract = _read(world, "M14", lambda state: state.contracts.get((world.tenant_id, payload["contract_id"])))
    if recognition is None or contract is None or not contract.customer_id or not recognition.commission_eligible:
        return
    from modules.commissions.ports import ConversionFact, RecognitionFact

    revenue.add_recognition(world.tenant_id, RecognitionFact(
        recognition.id, payload["contract_id"], contract.customer_id, recognition.recognized_at,
        recognition.untaxed_amount, recognition.currency,
    ))
    _set_cohort(world, contract.customer_id)
    conversion = _read(world, "M10", lambda state: next(
        (row for (tenant, _), row in state.conversions.items()
         if tenant == world.tenant_id and row.contract_service_id == payload.get("contract_service_id")
         and row.decision_status == "approved" and row.sales_actor_id), None))
    if conversion is not None:
        conversions.set(world.tenant_id, recognition.id, ConversionFact(conversion.id, conversion.sales_actor_id, True))


def project_assignment_to_m12(world: SyntheticWorld, envelope: dict[str, Any]) -> None:
    _set_cohort(world, envelope["payload"].get("customer_id"))


EARLY_PROJECTIONS: dict[str, tuple[Callable[[SyntheticWorld, dict[str, Any]], None], ...]] = {
    "report.signature_verified": (project_signed_report_to_m08,),
    "publication.created": (project_publication_to_m09,),
    "finance.revenue_recognized": (project_recognition_to_m12,),
    "finance.refund_confirmed": (project_confirmed_refund,),
    "ownership.assignment_changed": (project_assignment_to_m12,),
}


PROJECTIONS: dict[str, tuple[Callable[[SyntheticWorld, dict[str, Any]], None], ...]] = {
    "research.candidate_validated": (project_validated_candidate_to_m07,),
    "entitlement.changed": (project_entitlement_to_m09,),
    "finance.payment_confirmed": (project_payment_condition,),
    "kyc.decision_recorded": (project_kyc_gate, project_m01_application_version_to_m02_m03),
    "kyc.refresh_required": (project_kyc_refresh_to_suitability_gate, project_m01_application_version_to_m02_m03),
    "suitability.assessed": (project_suitability_gate, project_m01_application_version_to_m02_m03),
    "business_clearance.changed": (project_clearance_gate, project_m01_application_version_to_m02_m03),
    "customer.consent_changed": (project_consent_as_evidence, project_customer_to_m03),
    "application.created": (project_application_to_m02, project_application_to_m04),
    "application.revised": (project_revision_to_m02,),
    "application.customer_signed": (project_application_to_m02, project_signed_application_to_m03),
    "application.company_decided": (project_application_to_m02, project_company_decision_to_m03),
    "ownership.assignment_changed": (project_customer_to_m03,),
    "ownership.employee_departed": (project_employee_departure_to_m03,),
    "customer.created": (project_customer_to_m03,),
    "customer.profile_updated": (project_customer_to_m03, project_registration_recheck),
}


def install(world: SyntheticWorld) -> None:
    world.add_worker("M09.publication_reading_recovery", lambda: recover_publication_reading(world))
    world.add_worker("M08.signed_publication_recovery", lambda: recover_signed_publications(world))
    for event_type, projections in EARLY_PROJECTIONS.items():
        for projection in projections:
            world.on(event_type, projection, before_consumers=True)
    for event_type, projections in PROJECTIONS.items():
        for projection in projections:
            world.on(event_type, projection)


class SyntheticM14AuditSource:
    """Synthetic M14 read port declaring an authoritative all-outcome audit population manifest.

    Delegates list_audit_events directly to the M14 finance service and delegates
    audit_population_manifest to upstream if provided. This synthetic source is
    never used when synthetic_providers is False.
    """

    _SNAPSHOT_FIELDS = (
        "id", "aggregate_type", "aggregate_id", "occurred_at", "action", "outcome",
        "classification", "actor_id", "correlation_id", "evidence_asset_ids",
        "before_sha256", "after_sha256",
    )

    def __init__(self, world: SyntheticWorld) -> None:
        self.finance = world.service("M14", "service")

    def list_audit_events(self, context, **kwargs):
        return self.finance.list_audit_events(context, **kwargs)

    def audit_population_manifest(self, context, *, scope: dict[str, Any], as_of: datetime, correlation_id: str) -> dict[str, Any]:
        import hashlib
        import json
        from datetime import UTC

        upstream = getattr(self.finance, "audit_population_manifest", None)
        if upstream is not None:
            return upstream(context, scope=scope, as_of=as_of, correlation_id=correlation_id)

        from modules.finance_control.domain import COMPLIANCE_REVIEWER, INTERNAL_AUDITOR, wire_time

        self.finance._authorize(context, {INTERNAL_AUDITOR, COMPLIANCE_REVIEWER})
        subjects = {(row["aggregate_type"], row["aggregate_id"]) for row in scope["scopes"]}
        period_start = scope["period_start"]
        period_end = scope["period_end"]
        allow_restricted = (
            getattr(context, "purpose", None) == "internal_audit_restricted"
            and "compliance_supervisor" in context.roles
        )

        def _digest(value: Any) -> str:
            payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            return hashlib.sha256(payload).hexdigest()

        def read_snapshot(state: Any) -> tuple[list[dict[str, Any]], bool]:
            tenant_events = [item for item in state.audit_events if item.tenant_id == context.tenant_id]
            restricted = False
            selected_rows = []
            for item in sorted(tenant_events, key=lambda row: row.id):
                occurred_utc = item.occurred_at.astimezone(UTC)
                if occurred_utc > as_of:
                    continue
                if not (period_start <= occurred_utc.date().isoformat() < period_end):
                    continue
                if (item.aggregate_type, item.aggregate_id) not in subjects:
                    continue
                if item.action == "restricted":
                    continue
                if item.classification == "aml_restricted" and not allow_restricted:
                    restricted = True
                    continue
                if item.classification == "internal" or (allow_restricted and item.classification == "aml_restricted"):
                    api_row = item.to_api()
                    snapshot = {field: api_row[field] for field in self._SNAPSHOT_FIELDS}
                    selected_rows.append({
                        "id": api_row["id"],
                        "version": api_row["version"],
                        "outcome": api_row["outcome"],
                        "source_sha256": _digest(snapshot),
                    })
            return selected_rows, restricted

        manifest, restricted = self.finance.repository.read(read_snapshot)
        return {
            "source_version": "synthetic-m14-" + _digest(manifest),
            "tenant_id": context.tenant_id,
            "scope_sha256": _digest(scope),
            "as_of": wire_time(as_of),
            "complete": not restricted,
            **({"restriction": "restricted_aml"} if restricted else {}),
            "outcomes": ["denied", "failed", "success"],
            "count": len(manifest),
            "manifest_sha256": _digest(manifest),
        }


class _M05Repositories:
    """SyntheticWorld reads one outbox per module. Keep both M05 writers independent."""

    def __init__(self, intake, catalog):
        self.intake = intake
        self.catalog = catalog

    def read(self, reader):
        from dataclasses import replace

        events = self.catalog.read(lambda state: state.outbox)
        return self.intake.read(lambda state: reader(replace(state, outbox=state.outbox | events)))

    def snapshot(self):
        return self.read(lambda state: state)

    def atomic(self, command):
        # Existing candidate fixtures write through this binding. Catalogue
        # commands always use the separately bound PortfolioCatalogService.
        return self.intake.atomic(command)


def bind_catalog_events(world, registry):
    from workers.tasks.catalog.consumer import CatalogConsumer

    binding = world.modules["M05"]
    repository = binding.services["catalog"].repository
    binding.repository = _M05Repositories(binding.repository, repository)
    binding.consumer = CatalogConsumer(
        registry, world.tenant_id, "M05", binding.consumer, binding.services["catalog_sync"].receive,
    )


class _CatalogSales:
    """Add M05's live sale restriction to M02's existing handoff and contract checks."""

    def __init__(self, catalog, matching, subscriptions, contracts):
        self.catalog = catalog
        self.matching = matching
        self.subscriptions = subscriptions
        self.terms = contracts.subscription_terms_guard
        self.renewal = contracts.subscription_renewal_guard

    def _available(self, tenant_id, portfolios):
        versions = {
            row["portfolio_ref"]: (row["listing_version"], row["description_version"])
            for row in portfolios
        }
        return bool(versions) and len(versions) == len(portfolios) and not self.catalog.blocked_for_sale(tenant_id, versions)

    def subscription_input(self, tenant_id, customer_id, handoff_id):
        handoff = self.matching.subscription_input(tenant_id, customer_id, handoff_id)
        if not handoff or not self._available(tenant_id, handoff["portfolios"]):
            return None
        return handoff

    def _application_available(self, tenant_id, customer_id, application_id):
        # The initial handoff can close during due diligence. Use the fixed
        # selection bound to the application for acceptance and new periods.
        record = self.subscriptions.binding(tenant_id, application_id)
        if record is None or record.handoff_id is None:
            return True  # M02 alone owns legacy contracts and non-model plans.
        return record.customer_id == customer_id and self._available(tenant_id, record.portfolios)

    def guard_terms(self, application, package_id, permission):
        return self.terms(application, package_id, permission) and self._application_available(
            application.tenant_id, application.customer_id, application.id,
        )

    def guard_renewal(self, contract, selections):
        return self.renewal(contract, selections) and self._application_available(
            contract.tenant_id, contract.customer_id, contract.application_id,
        )


def bind_catalog_subscriptions(world: SyntheticWorld) -> None:
    """Install after UC04 has bound its own guards. Rebuilding the app must not stack them."""
    catalog = world.service("M05", "catalog")
    subscriptions = world.service("M02", "subscriptions")
    contracts = world.service("M02", "service")
    if catalog is None or subscriptions is None or contracts is None:
        return
    matching = subscriptions.matching or world.service("M03", "matching")
    if matching is None or isinstance(matching, _CatalogSales):
        return
    sales = _CatalogSales(catalog, matching, subscriptions, contracts)
    subscriptions.matching = sales
    contracts.subscription_terms_guard = sales.guard_terms
    contracts.subscription_renewal_guard = sales.guard_renewal


class _CatalogMatchingInputs:
    """Project a UC-02 batch into the affected subjects' UC-03 input only.

    The existing M03 worker compares effective inputs and owns all writes to
    matching history, audit and outbox. No assessment is made by the relay.
    """

    def __init__(self, world, matching, catalog):
        from threading import RLock

        self.world = world
        self.matching = matching
        self.base = matching.sources
        self.catalog = catalog.repository
        # Check new sales on demand. A pause alone must not change the
        # suitability inputs hashed by M03 or schedule another assessment.
        self.blocked_for_sale = catalog.blocked_for_sale
        self._lock = RLock()
        self._changes = {}

    def __getattr__(self, name):
        # The owner still supplies profiles, website corrections, offers and subscriptions.
        return getattr(self.base, name)

    def _subjects(self, payload):
        tenant = self.world.tenant_id

        def services(state):
            owners = set()
            for key in payload["affected_service_refs"]:
                service = state.contract_services.get((tenant, key))
                contract = service and state.contracts.get((tenant, service.contract_id))
                if not contract:
                    return None
                if contract.status == "effective":
                    owners.add(contract.customer_id)
            return owners

        subjects = _read(self.world, "M02", services)
        if subjects is None:
            return None
        if payload["pending_applications"] == "reassess":
            for key in payload["affected_application_refs"]:
                application = _m01_application(self.world, key)
                if not application:
                    return None
                if application.customer_signed_at is None and application.state not in {"withdrawn", "rejected"}:
                    subjects.add(application.customer_id)
        return subjects

    def receive(self, envelope):
        from longhao_platform.types import PlatformError

        # A schema-valid external envelope alone cannot assign work. Bind the
        # exact event to M05's committed audience before resolving any owner.
        tenant = self.world.tenant_id
        original = self.catalog.read(lambda state: state.outbox.get((tenant, envelope["event_id"])))
        if original is None:
            return None
        if original.envelope() != envelope:
            raise PlatformError(409, "CATALOG_EVENT_SOURCE_MISMATCH")
        payload = original.payload
        subjects = self._subjects(payload)
        if subjects is None:
            return None
        with self._lock:
            for subject in subjects:
                changes = self._changes.setdefault((tenant, subject), {})
                changes[payload["review_id"]] = (
                    _parse(payload["effective_at"]), payload["portfolio_ref"], payload["portfolio_catalog_id"],
                )
        return "catalog_reassessment_scheduled" if subjects else "no_active_subjects"

    def read(self, tenant_id, customer_id):
        from dataclasses import replace
        from modules.catalog.listing import reassessment_revision, sync_receipt

        inputs = self.base.read(tenant_id, customer_id)
        if not inputs.exists or not inputs.listings:
            return inputs
        now = self.matching.clock()
        with self._lock:
            changes = self._changes.get((tenant_id, customer_id), {})
            due: dict[str, set[tuple[str, str]]] = {}
            for review_id, (effective, model, record_id) in changes.items():
                if effective <= now:
                    due.setdefault(model, set()).add((record_id, review_id))
        if not due:
            return inputs

        def current_revisions(state):
            return {
                model: reassessment_revision(
                    [state.records[tenant_id, key] for key in state.lineage[tenant_id, model]], reviews, now,
                )
                for model, reviews in due.items()
            }

        latest = self.catalog.read(current_revisions)

        def updated(listing):
            row = latest.get(listing.portfolio_ref)
            if row is None or row.snapshot_version < listing.listing_version:
                return listing
            snapshot = row.snapshot
            # Never invent an offer or turn an unconfirmed listing into a selection.
            return replace(
                listing, listing_version=row.snapshot_version, name=snapshot["portfolio"]["display_name"],
                market=snapshot["portfolio"]["market"], risk_level=snapshot["risk_snapshot"]["risk_level"],
                risk_as_of=_parse(snapshot["risk_snapshot"]["as_of"]),
                description_version=snapshot["client_description"]["version"],
                description=snapshot["client_description"]["text"],
                state=row.state if sync_receipt(row) == "accepted" else "pending",
            )

        return replace(inputs, listings=tuple(updated(item) for item in inputs.listings))


def bind_catalog_matching(runtime):
    """Bind after discovery, independent of M03/M05 registration order."""
    from longhao_platform.synthetic_world import existing_world
    from workers.tasks.catalog.consumer import CatalogConsumer

    world = existing_world(runtime)
    if world is None:
        return
    matching = world.service("M03", "matching")
    catalog = world.service("M05", "catalog")
    if matching is None or catalog is None:
        return
    binding = world.modules["M03"]
    projection = _CatalogMatchingInputs(world, matching, catalog)
    matching.sources = binding.services["matching_inputs"] = projection
    binding.consumer = CatalogConsumer(registry=runtime.catalog, tenant_id=world.tenant_id, target="M03",
                                       other=binding.consumer, apply=projection.receive)
