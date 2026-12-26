"""Synthetic in-memory tests for M04 read-only neutral refund_payment_eligibility."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from modules.aml_cft import RefundPaymentEligibility
from modules.aml_cft.domain import (
    ActorContext,
    DependencyUnavailableError,
    ForbiddenError,
    ValidationError,
    wire_time,
)
from modules.aml_cft.ports import (
    FakeApplicationAccess,
    FakeEvidenceStore,
    FakeOriginalPayments,
    FakeScreeningProvider,
    OriginalPayment,
)
from modules.aml_cft.repository import InMemoryRepository
from modules.aml_cft.service import AmlCftService
from conftest import (
    APPLICATION_A,
    APPLICATION_B,
    CUSTOMER_A,
    CUSTOMER_B,
    EVIDENCE_1,
    EVIDENCE_2,
    EVIDENCE_3,
    FixedClock,
    NOW,
    OTHER_TENANT,
    SUBMISSION_A,
    TENANT,
)

APPLICATION_A2 = "30000000-0000-0000-0000-000000000003"
PAYMENT_A1 = "70000000-0000-0000-0000-000000000001"
PAYMENT_A1_UNLINKED = "70000000-0000-0000-0000-000000000002"
PAYMENT_A2_OTHER_SERVICE = "70000000-0000-0000-0000-000000000003"
PAYMENT_B1 = "70000000-0000-0000-0000-000000000004"
PAYMENT_UNKNOWN = "70000000-0000-0000-0000-000000000099"
FINANCE_OP = "20000000-0000-0000-0000-000000000011"
FINANCE_CHECKER = "20000000-0000-0000-0000-000000000012"
REFUND_SVC = "20000000-0000-0000-0000-000000000013"
SECRET_NOTE = "SECRET-RESTRICTED-NOTE-TEXT"
SECRET_FILING = "SECRET-FILING-CONTENT-BODY"
SECRET_RELEASE = "合成解除條件-不應外洩"
SECRET_REASON = "secret_internal_reason_code"
NEUTRAL_KEYS = {
    "tenant_id",
    "original_payment_id",
    "linkage",
    "status",
    "eligible",
    "clearance_id",
    "clearance_version",
    "decided_at",
    "expires_at",
    "checked_at",
    "version_changed",
    "policy_status",
}


def _actor(role: str, principal_type: str = "staff", tenant: str = TENANT, actor_id: str | None = None) -> ActorContext:
    return ActorContext(
        tenant_id=tenant,
        actor_id=actor_id or str(uuid4()),
        roles=frozenset({role}),
        principal_type=principal_type,
        customer_id=CUSTOMER_A if principal_type == "customer" else None,
    )


@pytest.fixture
def env():
    repo = InMemoryRepository()
    provider = FakeScreeningProvider()
    evidence = FakeEvidenceStore()
    for asset, text in (
        (EVIDENCE_1, SECRET_NOTE),
        (EVIDENCE_2, SECRET_FILING),
        (EVIDENCE_3, "synthetic-evidence-3"),
    ):
        evidence.add(TENANT, asset, restricted_preview=text)
    apps = FakeApplicationAccess()
    apps.register(TENANT, APPLICATION_A, CUSTOMER_A)
    apps.register(TENANT, APPLICATION_A2, CUSTOMER_A)  # Same customer, different service
    apps.register(TENANT, APPLICATION_B, CUSTOMER_B)
    payments = FakeOriginalPayments()
    payments.register(TENANT, PAYMENT_A1, APPLICATION_A, CUSTOMER_A)
    payments.register(TENANT, PAYMENT_A1_UNLINKED, APPLICATION_A, CUSTOMER_A)
    payments.register(TENANT, PAYMENT_A2_OTHER_SERVICE, APPLICATION_A2, CUSTOMER_A)
    payments.register(TENANT, PAYMENT_B1, APPLICATION_B, CUSTOMER_B)
    clock = FixedClock(NOW)
    service = AmlCftService(
        repo,
        provider,
        evidence,
        apps,
        original_payments=payments,
        clock=clock,
    )
    return {
        "service": service,
        "repo": repo,
        "provider": provider,
        "evidence": evidence,
        "apps": apps,
        "payments": payments,
        "clock": clock,
        "finance_op": ActorContext(TENANT, FINANCE_OP, frozenset({"finance_operator"}), principal_type="staff"),
        "finance_checker": ActorContext(TENANT, FINANCE_CHECKER, frozenset({"finance_checker"}), principal_type="staff"),
        "refund_service": ActorContext(TENANT, REFUND_SVC, frozenset({"refund_service"}), principal_type="service"),
        "officer": _actor("aml_officer"),
        "supervisor": _actor("aml_supervisor"),
        "adapter": _actor("aml_adapter", principal_type="service"),
    }


def _refer(env, payment_id: str) -> str:
    env["service"].refer_third_party_payment(
        env["finance_op"],
        {"original_payment_id": payment_id},
        idempotency_key=f"refer-{uuid4()}",
    )
    case, = env["service"].list_aml_cases(env["officer"], reference=payment_id).data["items"]
    return case["id"]


def _report_screening(env, application_id: str, customer_id: str, result: str) -> str:
    created = env["service"].start_aml_screening(
        env["officer"],
        {
            "application_id": application_id,
            "customer_id": customer_id,
            "kyc_submission_id": SUBMISSION_A,
            "screening_policy_version": f"policy-{uuid4().hex[:6]}",
            "scope": ["sanctions"],
            "restricted_identity_asset_id": EVIDENCE_1,
            "reason_code": SECRET_REASON,
        },
        idempotency_key=f"screen-{uuid4()}",
    ).data
    now = env["clock"]()
    env["service"].receive_aml_screening(
        env["adapter"],
        {
            "event_id": str(uuid4()),
            "screening_id": created["id"],
            "provider_ref": "synthetic-ref",
            "list_version": "list-v1",
            "screened_at": wire_time(now - timedelta(minutes=1)),
            "result": result,
            "restricted_result_asset_id": EVIDENCE_1,
            "result_sha256": sha256(SECRET_NOTE.encode()).hexdigest(),
        },
        idempotency_key=f"cb-{uuid4()}",
        webhook_timestamp=str(int(now.timestamp())),
        webhook_nonce=uuid4().hex,
        integration_key_id="synthetic-key-1",
    )
    return created["id"]


def _assert_neutral(result: RefundPaymentEligibility, forbidden_tokens: tuple[str, ...] = ()) -> None:
    payload = result.to_dict()
    assert set(payload) == NEUTRAL_KEYS
    assert payload["policy_status"] == "TBD"
    serialized = json.dumps(payload, ensure_ascii=False)
    rendered = repr(result)
    for token in (
        SECRET_NOTE,
        SECRET_FILING,
        SECRET_RELEASE,
        SECRET_REASON,
        "payment_refund",
        "no_filing",
        "case_id",
        "screening_id",
        "risk_level",
        "reason_code",
        "safe_reason_code",
        "restriction_scope",
        "release_conditions",
        "decided_by",
        "case_rejected",
        "case_cleared",
        "review_required",
        "information_requested",
        "screening_clear",
        "manual_required",
        *forbidden_tokens,
    ):
        assert token not in serialized
        assert token not in rendered


@pytest.mark.parametrize(
    ("role", "principal_type"),
    [
        ("sales", "staff"),
        ("service_agent", "staff"),
        ("customer", "customer"),
        ("platform_admin", "staff"),
        ("internal_auditor", "staff"),
        ("compliance_supervisor", "staff"),
        ("company_acceptor", "staff"),
        ("aml_officer", "staff"),
        ("aml_supervisor", "staff"),
        ("aml_adapter", "service"),
        ("finance_checker", "service"),
        ("finance_operator", "service"),
        ("refund_service", "staff"),
    ],
)
def test_unauthorized_actors_are_rejected_without_touching_ports_or_repo(env, role, principal_type):
    class ExplodingPayments:
        is_fake = True

        def confirmed_payment(self, tenant_id, payment_id):
            raise AssertionError("payment port must not be called for unauthorized actors")

    env["service"].original_payments = ExplodingPayments()
    before = env["repo"].snapshot()
    with pytest.raises(ForbiddenError):
        env["service"].refund_payment_eligibility(_actor(role, principal_type), PAYMENT_A1)
    assert env["repo"].snapshot() == before


@pytest.mark.parametrize(
    "kwargs",
    [
        {"original_payment_id": "not-a-uuid"},
        {"original_payment_id": PAYMENT_A1, "expected_clearance_version": 0},
        {"original_payment_id": PAYMENT_A1, "expected_clearance_version": -1},
        {"original_payment_id": PAYMENT_A1, "expected_clearance_version": True},
        {"original_payment_id": PAYMENT_A1, "expected_clearance_version": "1"},
        {"original_payment_id": PAYMENT_A1, "expected_clearance_id": "bad-id"},
        {"original_payment_id": PAYMENT_A1, "correlation_id": "bad-corr"},
    ],
)
def test_invalid_inputs_raise_validation_error(env, kwargs):
    with pytest.raises(ValidationError):
        env["service"].refund_payment_eligibility(env["finance_checker"], **kwargs)


def test_unlinked_vs_indeterminate_and_isolation_of_other_payments_and_services(env):
    case_id = _refer(env, PAYMENT_A1)
    before = env["repo"].snapshot()

    # Allowed roles all see the exact same neutral result.
    for actor in (env["finance_op"], env["finance_checker"], env["refund_service"]):
        linked = env["service"].refund_payment_eligibility(actor, PAYMENT_A1)
        assert (linked.linkage, linked.status, linked.eligible, linked.version_changed) == (
            "linked",
            "pending",
            False,
            False,
        )
        _assert_neutral(linked, (case_id,))

    # Same payment's app (unlinked payment), same customer's other service, and another customer's payment stay unlinked.
    for unrelated in (PAYMENT_A1_UNLINKED, PAYMENT_A2_OTHER_SERVICE, PAYMENT_B1):
        res = env["service"].refund_payment_eligibility(env["finance_checker"], unrelated)
        assert (res.linkage, res.status, res.eligible, res.clearance_id, res.clearance_version) == (
            "unlinked",
            "not_linked",
            True,
            None,
            None,
        )
        _assert_neutral(res, (case_id,))

    # Passing an expected clearance version/id against a confirmed unlinked payment fails closed as version_changed.
    stale_unlinked = env["service"].refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A2_OTHER_SERVICE,
        expected_clearance_version=1,
    )
    assert (stale_unlinked.linkage, stale_unlinked.status, stale_unlinked.eligible, stale_unlinked.version_changed) == (
        "unlinked",
        "version_changed",
        False,
        True,
    )
    _assert_neutral(stale_unlinked, (case_id,))

    # Unknown payment and wrong tenant are indeterminate, never unlinked/eligible.
    unknown = env["service"].refund_payment_eligibility(env["finance_checker"], PAYMENT_UNKNOWN)
    assert (unknown.linkage, unknown.status, unknown.eligible) == ("indeterminate", "indeterminate", False)
    _assert_neutral(unknown, (case_id,))

    for payment_id in (PAYMENT_A1, PAYMENT_A2_OTHER_SERVICE):
        wrong_tenant = env["service"].refund_payment_eligibility(
            _actor("finance_checker", tenant=OTHER_TENANT),
            payment_id,
        )
        assert (wrong_tenant.linkage, wrong_tenant.status, wrong_tenant.eligible) == (
            "indeterminate",
            "indeterminate",
            False,
        )
        assert wrong_tenant.tenant_id == OTHER_TENANT
        _assert_neutral(wrong_tenant, (case_id,))

    # Read-only guarantee: zero state, audit, or outbox mutations.
    assert env["repo"].snapshot() == before


def test_lookup_and_repository_failures_fail_closed_without_leaking_errors(env):
    _refer(env, PAYMENT_A1)
    svc = env["service"]

    # 1. original_payments is None
    svc.original_payments = None
    res = svc.refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (res.linkage, res.status, res.eligible) == ("indeterminate", "indeterminate", False)

    # 2. original_payments raises DependencyUnavailableError
    env["payments"].failure_mode = "unavailable"
    svc.original_payments = env["payments"]
    res = svc.refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (res.linkage, res.status, res.eligible) == ("indeterminate", "indeterminate", False)
    _assert_neutral(res, ("original payment lookup unavailable",))

    # 3. original_payments raises OSError
    class FailingOsPayments:
        is_fake = True

        def confirmed_payment(self, tenant_id, payment_id):
            raise OSError("internal-dsn-secret-123")

    svc.original_payments = FailingOsPayments()
    res = svc.refund_payment_eligibility(env["refund_service"], PAYMENT_A1)
    assert (res.linkage, res.status, res.eligible) == ("indeterminate", "indeterminate", False)
    _assert_neutral(res, ("internal-dsn-secret-123",))

    # 4. application_access raises or customer mismatch
    env["payments"].failure_mode = None
    svc.original_payments = env["payments"]

    class MismatchApps:
        is_fake = True

        def customer_for(self, tenant_id, application_id):
            return CUSTOMER_B

        def application_ids(self, tenant_id):
            return ()

    svc.application_access = MismatchApps()
    res = svc.refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (res.linkage, res.status, res.eligible) == ("indeterminate", "indeterminate", False)

    class FailingApps:
        is_fake = True

        def customer_for(self, tenant_id, application_id):
            raise DependencyUnavailableError("secret-app-port-error")

        def application_ids(self, tenant_id):
            return ()

    svc.application_access = FailingApps()
    res = svc.refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (res.linkage, res.status, res.eligible) == ("indeterminate", "indeterminate", False)
    _assert_neutral(res, ("secret-app-port-error",))

    # 5. repository.read raises DependencyUnavailableError
    svc.application_access = env["apps"]

    class FailingRepo:
        is_fake = True

        def read(self, callback, *, scope):
            raise DependencyUnavailableError("secret-db-fault")

        def atomic(self, callback, *, scope):
            raise AssertionError("refund_payment_eligibility must not call atomic()")

    svc.repository = FailingRepo()
    res = svc.refund_payment_eligibility(env["refund_service"], PAYMENT_A1)
    assert (res.linkage, res.status, res.eligible) == ("indeterminate", "indeterminate", False)
    _assert_neutral(res, ("secret-db-fault",))


def test_full_lifecycle_pending_denied_approved_expired_version_changed_revoked_and_neutrality(env):
    svc = env["service"]
    case_id = _refer(env, PAYMENT_A1)

    # Pending after referral and EDD request
    version = svc.get_aml_case(env["officer"], case_id).data["version"]
    svc.add_aml_case_action(
        env["officer"],
        case_id,
        {
            "action": "request_edd",
            "reason_code": SECRET_REASON,
            "restricted_note_asset_id": EVIDENCE_1,
            "requested_items": ["source_of_funds"],
        },
        expected_version=version,
        idempotency_key=f"edd-{uuid4()}",
    )
    pending = svc.refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (pending.linkage, pending.status, pending.eligible) == ("linked", "pending", False)
    _assert_neutral(pending, (case_id,))

    # Denied with restriction scope, release conditions, filing draft, and no_filing
    version = svc.get_aml_case(env["supervisor"], case_id).data["version"]
    svc.decide_aml_case(
        env["supervisor"],
        case_id,
        {
            "decision": "deny",
            "risk_level": "high",
            "reason_code": SECRET_REASON,
            "restricted_evidence_ids": [EVIDENCE_1],
            "restriction_scope": ["payment_refund"],
            "release_conditions": [SECRET_RELEASE],
        },
        expected_version=version,
        idempotency_key=f"deny-{uuid4()}",
    )
    version = svc.get_aml_case(env["officer"], case_id).data["version"]
    svc.command_aml_filing(
        env["officer"],
        case_id,
        {"action": "draft", "content": SECRET_FILING, "restricted_evidence_ids": [EVIDENCE_1]},
        expected_version=version,
        idempotency_key=f"draft-{uuid4()}",
    )
    version = svc.get_aml_case(env["supervisor"], case_id).data["version"]
    svc.command_aml_filing(
        env["supervisor"],
        case_id,
        {"action": "no_filing", "reason": SECRET_FILING, "restricted_evidence_ids": [EVIDENCE_1]},
        expected_version=version,
        idempotency_key=f"nofiling-{uuid4()}",
    )
    denied = svc.refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (denied.linkage, denied.status, denied.eligible) == ("linked", "denied", False)
    _assert_neutral(denied, (case_id,))

    # Open related review and approve -> two reads succeed with exact clearance version & id
    version = svc.get_aml_case(env["officer"], case_id).data["version"]
    review = svc.add_aml_case_action(
        env["officer"],
        case_id,
        {
            "action": "open_related_review",
            "reason_code": SECRET_REASON,
            "restricted_note_asset_id": EVIDENCE_1,
        },
        expected_version=version,
        idempotency_key=f"review-{uuid4()}",
    ).data
    svc.decide_aml_case(
        env["supervisor"],
        review["id"],
        {
            "decision": "approve",
            "risk_level": "low",
            "reason_code": SECRET_REASON,
            "restricted_evidence_ids": [EVIDENCE_3],
        },
        expected_version=review["version"],
        idempotency_key=f"approve-{uuid4()}",
    )

    read1 = svc.refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (read1.linkage, read1.status, read1.eligible, read1.version_changed) == (
        "linked",
        "approved",
        True,
        False,
    )
    assert read1.clearance_id is not None and read1.clearance_version is not None and read1.expires_at is not None
    _assert_neutral(read1, (case_id, review["id"]))

    read2 = svc.refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A1,
        expected_clearance_version=read1.clearance_version,
        expected_clearance_id=read1.clearance_id,
    )
    assert (read2.linkage, read2.status, read2.eligible, read2.version_changed) == (
        "linked",
        "approved",
        True,
        False,
    )
    assert read2.clearance_id == read1.clearance_id and read2.clearance_version == read1.clearance_version

    # Version changed: a newer clear screening produces a newer approved clearance
    screening_id = _report_screening(env, APPLICATION_A, CUSTOMER_A, "clear")
    stale_ver = svc.refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A1,
        expected_clearance_version=read1.clearance_version,
    )
    assert (stale_ver.linkage, stale_ver.status, stale_ver.eligible, stale_ver.version_changed) == (
        "linked",
        "version_changed",
        False,
        True,
    )
    assert stale_ver.clearance_version == read1.clearance_version + 1
    _assert_neutral(stale_ver, (case_id, review["id"], screening_id))

    stale_id = svc.refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A1,
        expected_clearance_id=read1.clearance_id,
    )
    assert (stale_id.linkage, stale_id.status, stale_id.eligible, stale_id.version_changed) == (
        "linked",
        "version_changed",
        False,
        True,
    )

    refreshed = svc.refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A1,
        expected_clearance_version=stale_ver.clearance_version,
        expected_clearance_id=stale_ver.clearance_id,
    )
    assert (refreshed.linkage, refreshed.status, refreshed.eligible, refreshed.version_changed) == (
        "linked",
        "approved",
        True,
        False,
    )

    # Expired at exact valid_until boundary and after valid_until
    saved_clock = env["clock"].value
    env["clock"].value = refreshed.expires_at
    at_boundary = svc.refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A1,
        expected_clearance_version=refreshed.clearance_version,
    )
    assert (at_boundary.linkage, at_boundary.status, at_boundary.eligible) == ("linked", "expired", False)
    env["clock"].value = refreshed.expires_at + timedelta(seconds=1)
    past_expiry = svc.refund_payment_eligibility(env["refund_service"], PAYMENT_A1)
    assert (past_expiry.linkage, past_expiry.status, past_expiry.eligible) == ("linked", "expired", False)
    env["clock"].value = saved_clock

    # Revoked after approval -> pending (EDD on related review) and denied
    version = svc.get_aml_case(env["officer"], review["id"]).data["version"]
    revoked_review = svc.add_aml_case_action(
        env["officer"],
        review["id"],
        {
            "action": "open_related_review",
            "reason_code": SECRET_REASON,
            "restricted_note_asset_id": EVIDENCE_1,
        },
        expected_version=version,
        idempotency_key=f"rev-review-{uuid4()}",
    ).data
    svc.add_aml_case_action(
        env["officer"],
        revoked_review["id"],
        {
            "action": "request_edd",
            "reason_code": SECRET_REASON,
            "restricted_note_asset_id": EVIDENCE_1,
        },
        expected_version=revoked_review["version"],
        idempotency_key=f"rev-edd-{uuid4()}",
    )
    revoked_pending = svc.refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A1,
        expected_clearance_version=refreshed.clearance_version,
    )
    assert (revoked_pending.linkage, revoked_pending.status, revoked_pending.eligible, revoked_pending.version_changed) == (
        "linked",
        "pending",
        False,
        True,
    )
    _assert_neutral(revoked_pending, (case_id, review["id"], revoked_review["id"]))

    version = svc.get_aml_case(env["supervisor"], revoked_review["id"]).data["version"]
    svc.decide_aml_case(
        env["supervisor"],
        revoked_review["id"],
        {
            "decision": "deny",
            "risk_level": "high",
            "reason_code": SECRET_REASON,
            "restricted_evidence_ids": [EVIDENCE_1],
        },
        expected_version=version,
        idempotency_key=f"rev-deny-{uuid4()}",
    )
    revoked_denied = svc.refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A1,
        expected_clearance_version=refreshed.clearance_version,
    )
    assert (revoked_denied.linkage, revoked_denied.status, revoked_denied.eligible, revoked_denied.version_changed) == (
        "linked",
        "denied",
        False,
        True,
    )
    revoked_denied_plain = svc.refund_payment_eligibility(env["refund_service"], PAYMENT_A1)
    assert (revoked_denied_plain.linkage, revoked_denied_plain.status, revoked_denied_plain.eligible) == (
        "linked",
        "denied",
        False,
    )
    _assert_neutral(revoked_denied, (case_id, review["id"], revoked_review["id"]))

    # Unrelated payment & same customer's other service are completely unaffected.
    other_res = svc.refund_payment_eligibility(env["finance_checker"], PAYMENT_A2_OTHER_SERVICE)
    assert (other_res.linkage, other_res.status, other_res.eligible) == ("unlinked", "not_linked", True)

    # Verify zero mutations across the entire query sequence.
    snapshot_before = env["repo"].snapshot()
    svc.refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    svc.refund_payment_eligibility(env["refund_service"], PAYMENT_A2_OTHER_SERVICE)
    assert env["repo"].snapshot() == snapshot_before


def _approve_payment_for_expiry_check(env) -> tuple[str, RefundPaymentEligibility]:
    case_id = _refer(env, PAYMENT_A1)
    version = env["service"].get_aml_case(env["supervisor"], case_id).data["version"]
    env["service"].decide_aml_case(
        env["supervisor"],
        case_id,
        {
            "decision": "approve",
            "risk_level": "low",
            "reason_code": SECRET_REASON,
            "restricted_evidence_ids": [EVIDENCE_3],
        },
        expected_version=version,
        idempotency_key=f"approve-{uuid4()}",
    )
    first = env["service"].refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (first.linkage, first.status, first.eligible, first.version_changed) == (
        "linked",
        "approved",
        True,
        False,
    )
    assert first.expires_at is not None and first.clearance_id is not None and first.clearance_version is not None
    return case_id, first


def _advance_clock_at_stage(env, delay_stage: str, target_time) -> None:
    if delay_stage == "confirmed_payment":
        orig = env["payments"].confirmed_payment

        def wrapped(tenant_id, payment_id):
            env["clock"].value = target_time
            return orig(tenant_id, payment_id)

        env["payments"].confirmed_payment = wrapped
    elif delay_stage == "customer_for":
        orig = env["apps"].customer_for

        def wrapped(tenant_id, application_id):
            env["clock"].value = target_time
            return orig(tenant_id, application_id)

        env["apps"].customer_for = wrapped
    elif delay_stage == "repository_read":
        orig = env["repo"].read

        def wrapped(callback, *, scope):
            env["clock"].value = target_time
            return orig(callback, scope=scope)

        env["repo"].read = wrapped
    else:
        raise AssertionError(f"unexpected delay_stage: {delay_stage}")


@pytest.mark.parametrize("delay_stage", ["confirmed_payment", "customer_for", "repository_read"])
def test_inflight_expiry_crossing_during_lookup_or_repo_read_rejects_immediately(env, delay_stage):
    case_id, first = _approve_payment_for_expiry_check(env)
    env["clock"].value = first.expires_at - timedelta(seconds=1)
    _advance_clock_at_stage(env, delay_stage, first.expires_at)

    res = env["service"].refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A1,
        expected_clearance_id=first.clearance_id,
        expected_clearance_version=first.clearance_version,
    )
    assert (res.linkage, res.status, res.eligible, res.version_changed) == (
        "linked",
        "expired",
        False,
        False,
    )
    assert res.checked_at == first.expires_at
    assert res.expires_at == first.expires_at
    _assert_neutral(res, (case_id,))


@pytest.mark.parametrize("delay_stage", ["confirmed_payment", "customer_for", "repository_read"])
def test_inflight_clock_advance_before_expiry_remains_approved_with_post_read_checked_at(env, delay_stage):
    case_id, first = _approve_payment_for_expiry_check(env)
    expected_checked_at = first.expires_at - timedelta(seconds=1)
    env["clock"].value = first.expires_at - timedelta(seconds=2)
    _advance_clock_at_stage(env, delay_stage, expected_checked_at)

    res = env["service"].refund_payment_eligibility(
        env["refund_service"],
        PAYMENT_A1,
        expected_clearance_id=first.clearance_id,
        expected_clearance_version=first.clearance_version,
    )
    assert (res.linkage, res.status, res.eligible, res.version_changed) == (
        "linked",
        "approved",
        True,
        False,
    )
    assert res.checked_at == expected_checked_at
    assert res.expires_at == first.expires_at
    _assert_neutral(res, (case_id,))


def test_inflight_port_failure_reports_post_failure_checked_at(env):
    _refer(env, PAYMENT_A1)
    initial_time = NOW
    failure_time = NOW + timedelta(seconds=5)
    env["clock"].value = initial_time

    class SlowFailingPayments:
        is_fake = True

        def confirmed_payment(self, tenant_id, payment_id):
            env["clock"].value = failure_time
            raise DependencyUnavailableError("secret-timeout")

    env["service"].original_payments = SlowFailingPayments()
    res = env["service"].refund_payment_eligibility(env["refund_service"], PAYMENT_A1)
    assert (res.linkage, res.status, res.eligible) == ("indeterminate", "indeterminate", False)
    assert res.checked_at == failure_time
    _assert_neutral(res, ("secret-timeout",))


def _uuid_variant(value: str, style: str) -> str:
    if style == "hex":
        return UUID(value).hex
    if style == "upper":
        return value.upper()
    if style == "braced":
        return f"{{{value}}}"
    raise AssertionError(f"unexpected uuid style: {style}")


@pytest.mark.parametrize("style", ["hex", "upper", "braced"])
def test_actor_context_canonicalizes_uuid_fields(style):
    ctx = ActorContext(
        tenant_id=_uuid_variant(TENANT, style),
        actor_id=_uuid_variant(FINANCE_CHECKER, style),
        roles=frozenset({"customer"}),
        principal_type="customer",
        customer_id=_uuid_variant(CUSTOMER_A, style),
    )
    assert ctx.tenant_id == TENANT
    assert ctx.actor_id == FINANCE_CHECKER
    assert ctx.customer_id == CUSTOMER_A


@pytest.mark.parametrize("style", ["hex", "upper", "braced"])
@pytest.mark.parametrize("normalize_ports", [False, True])
def test_equivalent_tenant_uuid_formats_do_not_bypass_pending_or_denied_linkage(env, style, normalize_ports):
    case_id = _refer(env, PAYMENT_A1)
    seen_payment_calls: list[tuple[str, str]] = []
    seen_app_calls: list[tuple[str, str]] = []
    seen_scopes: list[tuple[str | None, str | None]] = []

    orig_payment = env["payments"].confirmed_payment
    orig_app = env["apps"].customer_for
    orig_read = env["repo"].read

    def spy_payment(tenant, pid):
        seen_payment_calls.append((tenant, pid))
        if normalize_ports:
            return orig_payment(str(UUID(tenant)), str(UUID(pid)))
        return orig_payment(tenant, pid)

    def spy_app(tenant, app_id):
        seen_app_calls.append((tenant, app_id))
        if normalize_ports:
            return orig_app(str(UUID(tenant)), str(UUID(app_id)))
        return orig_app(tenant, app_id)

    def spy_read(callback, *, scope):
        seen_scopes.append((scope.tenant_id, scope.payment_id))
        return orig_read(callback, scope=scope)

    env["payments"].confirmed_payment = spy_payment
    env["apps"].customer_for = spy_app
    env["repo"].read = spy_read

    alt_checker = replace(env["finance_checker"], tenant_id=_uuid_variant(TENANT, style))
    alt_payment = _uuid_variant(PAYMENT_A1, style)
    pending = env["service"].refund_payment_eligibility(alt_checker, alt_payment)
    assert (pending.linkage, pending.status, pending.eligible, pending.version_changed) == (
        "linked",
        "pending",
        False,
        False,
    )
    assert pending.tenant_id == TENANT
    assert pending.original_payment_id == PAYMENT_A1
    _assert_neutral(pending, (case_id,))
    assert seen_payment_calls == [(TENANT, PAYMENT_A1)]
    assert seen_app_calls == [(TENANT, APPLICATION_A)]
    assert seen_scopes == [(TENANT, PAYMENT_A1)]

    # Denied case must also remain linked/denied/False under equivalent tenant UUID strings.
    version = env["service"].get_aml_case(env["supervisor"], case_id).data["version"]
    env["service"].decide_aml_case(
        env["supervisor"],
        case_id,
        {
            "decision": "deny",
            "risk_level": "high",
            "reason_code": SECRET_REASON,
            "restricted_evidence_ids": [EVIDENCE_1],
        },
        expected_version=version,
        idempotency_key=f"deny-{style}-{normalize_ports}",
    )
    denied = env["service"].refund_payment_eligibility(alt_checker, alt_payment)
    assert (denied.linkage, denied.status, denied.eligible, denied.version_changed) == (
        "linked",
        "denied",
        False,
        False,
    )
    assert denied.tenant_id == TENANT
    assert denied.original_payment_id == PAYMENT_A1
    _assert_neutral(denied, (case_id,))

    # Truly unlinked payments remain unlinked/not_linked/True with canonical tenant_id.
    for unrelated in (PAYMENT_A1_UNLINKED, PAYMENT_A2_OTHER_SERVICE):
        res = env["service"].refund_payment_eligibility(alt_checker, _uuid_variant(unrelated, style))
        assert (res.linkage, res.status, res.eligible, res.version_changed) == (
            "unlinked",
            "not_linked",
            True,
            False,
        )
        assert res.tenant_id == TENANT
        assert res.original_payment_id == unrelated
        _assert_neutral(res, (case_id,))

    # Wrong tenant in equivalent format stays indeterminate with canonical OTHER_TENANT.
    wrong_ctx = _actor("finance_checker", tenant=_uuid_variant(OTHER_TENANT, style))
    wrong = env["service"].refund_payment_eligibility(wrong_ctx, alt_payment)
    assert (wrong.linkage, wrong.status, wrong.eligible) == ("indeterminate", "indeterminate", False)
    assert wrong.tenant_id == OTHER_TENANT
    assert wrong.original_payment_id == PAYMENT_A1
    _assert_neutral(wrong, (case_id,))


def test_referral_created_with_equivalent_tenant_uuid_and_approved_recheck_stay_consistent(env):
    alt_op = replace(env["finance_op"], tenant_id=UUID(TENANT).hex)
    env["service"].refer_third_party_payment(
        alt_op,
        {"original_payment_id": UUID(PAYMENT_A1).hex},
        idempotency_key=f"refer-hex-{uuid4()}",
    )
    case, = env["service"].list_aml_cases(env["officer"], reference=PAYMENT_A1).data["items"]
    pending = env["service"].refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (pending.linkage, pending.status, pending.eligible) == ("linked", "pending", False)
    assert pending.tenant_id == TENANT

    env["service"].decide_aml_case(
        env["supervisor"],
        case["id"],
        {
            "decision": "approve",
            "risk_level": "low",
            "reason_code": SECRET_REASON,
            "restricted_evidence_ids": [EVIDENCE_3],
        },
        expected_version=case["version"],
        idempotency_key=f"approve-hex-{uuid4()}",
    )
    first = env["service"].refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (first.linkage, first.status, first.eligible) == ("linked", "approved", True)
    assert first.clearance_id is not None and first.clearance_version is not None

    alt_service = replace(env["refund_service"], tenant_id=TENANT.upper())
    rechecked = env["service"].refund_payment_eligibility(
        alt_service,
        UUID(PAYMENT_A1).hex,
        expected_clearance_id=UUID(first.clearance_id).hex,
        expected_clearance_version=first.clearance_version,
    )
    assert (rechecked.linkage, rechecked.status, rechecked.eligible, rechecked.version_changed) == (
        "linked",
        "approved",
        True,
        False,
    )
    assert rechecked.tenant_id == TENANT
    assert rechecked.original_payment_id == PAYMENT_A1
    assert rechecked.clearance_id == first.clearance_id


def test_duck_typed_context_and_non_canonical_or_malformed_port_ids(env):
    case_id = _refer(env, PAYMENT_A1)
    duck_ctx = SimpleNamespace(
        tenant_id=UUID(TENANT).hex,
        actor_id=FINANCE_CHECKER,
        roles=frozenset({"finance_checker"}),
        principal_type="staff",
    )
    duck_res = env["service"].refund_payment_eligibility(duck_ctx, PAYMENT_A1)
    assert (duck_res.linkage, duck_res.status, duck_res.eligible) == ("linked", "pending", False)
    assert duck_res.tenant_id == TENANT
    _assert_neutral(duck_res, (case_id,))

    # External ports returning non-canonical UUID strings still match linked and unlinked records.
    class VariantIdPayments:
        is_fake = True

        def confirmed_payment(self, tenant_id, payment_id):
            if (tenant_id, payment_id) == (TENANT, PAYMENT_A1):
                return OriginalPayment(application_id=APPLICATION_A.upper(), customer_id=UUID(CUSTOMER_A).hex)
            if (tenant_id, payment_id) == (TENANT, PAYMENT_A2_OTHER_SERVICE):
                return OriginalPayment(application_id=UUID(APPLICATION_A2).hex, customer_id=CUSTOMER_A.upper())
            return None

    class VariantIdApps:
        is_fake = True

        def customer_for(self, tenant_id, application_id):
            if (tenant_id, application_id) in {(TENANT, APPLICATION_A), (TENANT, APPLICATION_A2)}:
                return f"{{{CUSTOMER_A.upper()}}}"
            return None

        def application_ids(self, tenant_id):
            return (APPLICATION_A, APPLICATION_A2)

    env["service"].original_payments = VariantIdPayments()
    env["service"].application_access = VariantIdApps()

    linked = env["service"].refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (linked.linkage, linked.status, linked.eligible) == ("linked", "pending", False)
    unlinked = env["service"].refund_payment_eligibility(env["finance_checker"], PAYMENT_A2_OTHER_SERVICE)
    assert (unlinked.linkage, unlinked.status, unlinked.eligible) == ("unlinked", "not_linked", True)

    # Malformed non-UUID values from external ports fail closed as indeterminate.
    class MalformedPayments:
        is_fake = True

        def confirmed_payment(self, tenant_id, payment_id):
            return OriginalPayment(application_id="not-a-uuid", customer_id=CUSTOMER_A)

    env["service"].original_payments = MalformedPayments()
    bad_pay = env["service"].refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (bad_pay.linkage, bad_pay.status, bad_pay.eligible) == ("indeterminate", "indeterminate", False)

    env["service"].original_payments = VariantIdPayments()

    class MalformedApps:
        is_fake = True

        def customer_for(self, tenant_id, application_id):
            return "not-a-uuid"

        def application_ids(self, tenant_id):
            return ()

    env["service"].application_access = MalformedApps()
    bad_app = env["service"].refund_payment_eligibility(env["finance_checker"], PAYMENT_A1)
    assert (bad_app.linkage, bad_app.status, bad_app.eligible) == ("indeterminate", "indeterminate", False)
