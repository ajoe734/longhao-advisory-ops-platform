"""M02 per-service suitability gate, suspension source, and acceptance readiness tests (UX5-MATCH Stage 2)."""
import pytest

from modules.contracts_entitlements.domain import (
    CONDITION_SUSPENSION,
    SuitabilityStatus,
    ValidationError,
    new_id,
)

from conftest import (
    APPLICATION_A,
    CUSTOMER_ACTOR,
    TENANT,
    accept_application,
    create_approved_package,
    entitlement_service_ctx,
    register_application,
    service_selection,
    set_gates,
    sign_application,
    supervisor_ctx,
    acceptor_ctx,
)


@pytest.fixture
def active_single(m02):
    package, digest = create_approved_package(m02)
    register_application(m02, APPLICATION_A, CUSTOMER_ACTOR, package["id"])
    signature = sign_application(m02, APPLICATION_A, package, digest)[2]
    ids = {"kyc_id": new_id(), "suitability_id": new_id(), "clearance_id": new_id()}
    set_gates(m02, APPLICATION_A, **ids)
    m02["payments"].set_condition(TENANT, APPLICATION_A, "pay-source")
    contract = accept_application(m02, APPLICATION_A, package, signature, **ids).data["contract_id"]

    def evaluate(suitability=None):
        if suitability is not None:
            m02["gates"].set_suitability(TENANT, APPLICATION_A, suitability)
        version = m02["repository"].snapshot().contracts[(TENANT, contract)].version
        m02["service"].evaluate_entitlements(
            entitlement_service_ctx(),
            contract,
            {"cause_event_id": new_id(), "policy_version": "v1"},
            expected_version=version,
            idempotency_key=new_id(),
        )
        return next(row for row in m02["repository"].snapshot().entitlements.values() if row.contract_id == contract)

    assert evaluate().status == "active"
    return evaluate, ids


def test_condition_suspension_sets_and_clears_condition_code(active_single):
    evaluate, ids = active_single
    row = evaluate(SuitabilityStatus(ids["suitability_id"], "not_suitable", 1))
    assert (row.status, row.restriction_codes) == ("suspended", [CONDITION_SUSPENSION])
    row = evaluate(SuitabilityStatus(ids["suitability_id"], "suitable", 2))
    assert (row.status, row.restriction_codes) == ("active", [])


def test_suspension_without_recorded_source_never_resumes(m02, active_single):
    evaluate, ids = active_single
    key = (TENANT, evaluate(SuitabilityStatus(ids["suitability_id"], "not_suitable", 1)).id)
    m02["repository"].atomic(lambda state: state.entitlements[key].restriction_codes.clear())
    assert evaluate(SuitabilityStatus(ids["suitability_id"], "suitable", 2)).status == "suspended"


def test_supervisor_cannot_use_reserved_condition_code(m02, active_single):
    evaluate, _ = active_single
    row, evidence = evaluate(), new_id()
    m02["evidence"].add(TENANT, evidence)
    with pytest.raises(ValidationError):
        m02["service"].suspend_entitlement(
            supervisor_ctx(),
            row.id,
            {"reason_code": CONDITION_SUSPENSION, "evidence_ref": evidence},
            expected_version=row.version,
            idempotency_key=new_id(),
        )
    assert evaluate().status == "active"


def test_manual_hold_after_condition_suspension_is_recorded_and_not_lifted(m02, active_single):
    evaluate, ids = active_single
    suspended = evaluate(SuitabilityStatus(ids["suitability_id"], "not_suitable", 1))
    evidence = new_id()
    m02["evidence"].add(TENANT, evidence)
    held = m02["service"].suspend_entitlement(
        supervisor_ctx(),
        suspended.id,
        {"reason_code": "manual_review_hold", "evidence_ref": evidence},
        expected_version=suspended.version,
        idempotency_key=new_id(),
    ).data
    assert held["version"] == suspended.version + 1
    assert held["last_decision_id"] != suspended.last_decision_id
    assert set(held["restriction_codes"]) == {CONDITION_SUSPENSION, "manual_review_hold"}

    after = evaluate(SuitabilityStatus(ids["suitability_id"], "suitable", 2))
    assert after.status == "suspended"
    assert "manual_review_hold" in after.restriction_codes


def test_per_service_denial_and_reassessment_due_on_active_contract(m02):
    package, digest = create_approved_package(m02)
    register_application(
        m02,
        APPLICATION_A,
        CUSTOMER_ACTOR,
        package["id"],
        selections=[service_selection("RESEARCH_ACCESS"), service_selection("leveraged_fx")],
    )
    signature = sign_application(m02, APPLICATION_A, package, digest)[2]
    ids = {"kyc_id": new_id(), "suitability_id": new_id(), "clearance_id": new_id()}
    set_gates(m02, APPLICATION_A, **ids)
    m02["payments"].set_condition(TENANT, APPLICATION_A, "pay-source")
    contract = accept_application(m02, APPLICATION_A, package, signature, **ids).data["contract_id"]

    def evaluate(suitability=None):
        if suitability is not None:
            m02["gates"].set_suitability(TENANT, APPLICATION_A, suitability)
        version = m02["repository"].snapshot().contracts[(TENANT, contract)].version
        m02["service"].evaluate_entitlements(
            entitlement_service_ctx(),
            contract,
            {"cause_event_id": new_id(), "policy_version": "v1"},
            expected_version=version,
            idempotency_key=new_id(),
        )
        return {
            row.feature_code: row.status
            for row in m02["repository"].snapshot().entitlements.values()
            if row.contract_id == contract
        }

    assert evaluate() == {"RESEARCH_ACCESS": "active", "leveraged_fx": "active"}

    # Denying leveraged_fx alone must keep RESEARCH_ACCESS active.
    assert evaluate(
        SuitabilityStatus(ids["suitability_id"], "not_suitable", 2, denied_services=frozenset({"leveraged_fx"}))
    ) == {"RESEARCH_ACCESS": "active", "leveraged_fx": "suspended"}

    # reassessment_due_services alone must NOT suspend already-active entitlements.
    assert evaluate(
        SuitabilityStatus(
            ids["suitability_id"],
            "suitable",
            3,
            denied_services=frozenset(),
            reassessment_due_services=frozenset({"research_access"}),
        )
    ) == {"RESEARCH_ACCESS": "active", "leveraged_fx": "active"}


def test_acceptance_review_and_refusal_distinguish_denied_unassessed_and_due(m02):
    package, digest = create_approved_package(m02)
    register_application(
        m02,
        APPLICATION_A,
        CUSTOMER_ACTOR,
        package["id"],
        selections=[service_selection("RESEARCH_ACCESS"), service_selection("leveraged_fx")],
    )
    signature = sign_application(m02, APPLICATION_A, package, digest)[2]
    ids = {"kyc_id": new_id(), "suitability_id": new_id(), "clearance_id": new_id()}
    set_gates(m02, APPLICATION_A, **ids)

    # Unassessed service -> review is pending, refusal names the unassessed service.
    m02["gates"].set_suitability(
        TENANT,
        APPLICATION_A,
        SuitabilityStatus(
            ids["suitability_id"], "pending", 2, denied_services=frozenset(), unassessed_services=frozenset({"leveraged_fx"})
        ),
    )
    assert m02["service"].get_company_acceptance_review(acceptor_ctx(), APPLICATION_A).data["suitability_status"] == "pending"
    with pytest.raises(ValidationError) as exc:
        accept_application(m02, APPLICATION_A, package, signature, **ids)
    assert "(not assessed: leveraged_fx)" in exc.value.detail

    # Due service -> review is pending (not 'reassessment_due'), refusal names the due service.
    m02["gates"].set_suitability(
        TENANT,
        APPLICATION_A,
        SuitabilityStatus(
            ids["suitability_id"],
            "suitable",
            3,
            denied_services=frozenset(),
            reassessment_due_services=frozenset({"leveraged_fx"}),
        ),
    )
    assert m02["service"].get_company_acceptance_review(acceptor_ctx(), APPLICATION_A).data["suitability_status"] == "pending"
    with pytest.raises(ValidationError) as exc:
        accept_application(m02, APPLICATION_A, package, signature, **ids)
    assert "(reassessment due: leveraged_fx)" in exc.value.detail

    # Denied + unassessed -> review is not_suitable, refusal names both separately.
    m02["gates"].set_suitability(
        TENANT,
        APPLICATION_A,
        SuitabilityStatus(
            ids["suitability_id"],
            "not_suitable",
            4,
            denied_services=frozenset({"leveraged_fx"}),
            unassessed_services=frozenset({"research_access"}),
        ),
    )
    assert m02["service"].get_company_acceptance_review(acceptor_ctx(), APPLICATION_A).data["suitability_status"] == "not_suitable"
    with pytest.raises(ValidationError) as exc:
        accept_application(m02, APPLICATION_A, package, signature, **ids)
    assert "(not suitable: leveraged_fx; not assessed: RESEARCH_ACCESS)" in exc.value.detail

    # Suitable top-level state with denied_services -> review is not_suitable.
    m02["gates"].set_suitability(
        TENANT,
        APPLICATION_A,
        SuitabilityStatus(
            ids["suitability_id"],
            "suitable",
            5,
            denied_services=frozenset({"leveraged_fx"}),
        ),
    )
    assert m02["service"].get_company_acceptance_review(acceptor_ctx(), APPLICATION_A).data["suitability_status"] == "not_suitable"

    # Suitable top-level state with unassessed_services -> review is pending.
    m02["gates"].set_suitability(
        TENANT,
        APPLICATION_A,
        SuitabilityStatus(
            ids["suitability_id"],
            "suitable",
            6,
            denied_services=frozenset(),
            unassessed_services=frozenset({"leveraged_fx"}),
        ),
    )
    assert m02["service"].get_company_acceptance_review(acceptor_ctx(), APPLICATION_A).data["suitability_status"] == "pending"


def test_unattributed_denial_with_empty_denied_services_suspends_all_services(active_single):
    evaluate, ids = active_single
    status = SuitabilityStatus(ids["suitability_id"], "not_suitable", 2, denied_services=frozenset())
    assert status.allows("RESEARCH_ACCESS") is False
    row = evaluate(status)
    assert (row.status, row.restriction_codes) == ("suspended", [CONDITION_SUSPENSION])
