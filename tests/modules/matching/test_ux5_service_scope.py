"""UC-03-C step 5: a suitability conclusion only reaches the services it decides.

The contract here sells two services. It is signed, assessed, accepted and paid through HTTP. Manual
suspension, termination and re-evaluation use the published commands too. Only a lapsed AML clearance is
stated at its synthetic source, because no command withdraws one.
"""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import TAX_CODE, TAX_MAPPING_VERSION, iso
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_compliance import CompanyAuthorityFixture
from qa.test_ux_v4_matching import TwoTenantAuthenticator
from tests.modules.matching.test_ux5_matching_subflow_behavior import HIGH_RISK, RESEARCH, Desk


BOTH = [RESEARCH, HIGH_RISK]


class TwoServiceSeeder(synthetic_seed.Seeder):
    """The standard onboarding, with a package and an application for both services."""

    assessed = BOTH  # What the onboarding's own assessment covers.

    def call(self, persona, method, path, body=None, **kwargs):
        if method == "POST" and path in {"/contract-packages", "/applications"} or path.endswith("/suitability-assessments"):
            body = dict(body)
            if "service_selections" in body:
                row, = body["service_selections"]
                body["service_selections"] = [{**row, "service_code": code} for code in BOTH]
            else:
                body["service_codes"] = self.assessed if "decision" in body else BOTH
        return super().call(persona, method, path, body, **kwargs)


class ServiceDesk(Desk):
    def states(self):
        return {code: state for (_, code), state in self.services().items()}

    def entitlement(self, code=RESEARCH):
        rows = self.read(f"/api/v1/customers/{self.customer}/entitlements", "contract-operator")["items"]
        return next(row for row in rows if row["service_code"] == code)

    def suspend(self, code=RESEARCH, reason="synthetic_manual_hold"):
        """The contract supervisor stops one service by hand."""
        evidence = self.seeder.asset(f"suspension evidence {uuid4()}", content="synthetic suspension evidence")
        row = self.entitlement(code)
        return self.send(f"/api/v1/entitlements/{row['id']}/suspension", {
            "reason_code": reason, "evidence_ref": evidence.asset_id}, version=row["version"], actor="contract-supervisor")

    def evaluate(self):
        """Like ``recheck``, for a contract that may have ended."""
        url = f"/api/v1/contracts/{self.active['contract_id']}"
        response = self.send(url + "/entitlement-evaluations", {
            "cause_event_id": str(uuid4()), "policy_version": "synthetic-recheck-v1",
        }, version=self.read(url, "contract-operator")["version"], actor="entitlement-service")
        assert response.status_code == 202, response.text

    def deny_high_risk(self):
        """The rule denies only the high-risk service of a joint assessment."""
        self.assess(BOTH, "not_suitable", "low")
        self.world.tick()

    def reassess(self, services, risk="medium"):
        self.assess(services, risk=risk)
        self.world.tick()
        self.recheck()


@pytest.fixture
def onboarding():
    authority = CompanyAuthorityFixture()
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), company_approvals=authority,
                                        authenticator=TwoTenantAuthenticator())
    with TestClient(create_app(runtime)) as client:
        seeder = TwoServiceSeeder(client, existing_world(runtime))
        yield seeder, authority, synthetic_seed.seed_configuration(seeder)


def onboard(onboarding):
    seeder, authority, configuration = onboarding
    active = synthetic_seed.onboard_customer(
        seeder, configuration, "member-a", "合成雙服務會員", "+886900008701", stop_after="accepted")
    return ServiceDesk((seeder, authority, configuration, active))


def pay(desk):
    s, contract_id = desk.seeder, desk.active["contract_id"]
    services = s.call("contract-operator", "GET", f"/contracts/{contract_id}").body["services"]
    assert {row["service_code"] for row in services} == set(BOTH)
    invoice = s.call("finance-operator", "POST", "/finance/invoices", {
        "customer_id": desk.customer, "contract_id": contract_id, "invoice_date": s.now.date().isoformat(),
        "due_date": (s.now + timedelta(days=14)).date().isoformat(), "invoice_type": "service",
        "lines": [{"contract_service_id": row["contract_service_id"], "service_code": row["service_code"],
                   "service_period_start": row["service_period_start"][:10], "service_period_end": row["service_period_end"][:10],
                   "quantity": 1, "untaxed_service_amount": {"amount": "34285.71", "currency": "TWD"},
                   "tax_amount": {"amount": "1714.29", "currency": "TWD"}, "tax_code": TAX_CODE,
                   "tax_mapping_version": TAX_MAPPING_VERSION} for row in services],
    }).body["id"]
    receive(desk, {"invoice_id": invoice})


def receive(desk, invoice={}):
    """A confirmed card payment. The member may also pay before there is a contract to invoice."""
    s, total = desk.seeder, {"amount": "72000.00", "currency": "TWD"}
    intent = s.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": desk.active["application_id"], **invoice, "amount": total,
        "method": "card", "return_route": "application_progress"}).body["id"]
    receipt = s.asset(f"payment receipt {intent}", content="synthetic card payment receipt")
    s.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": f"ptx-{intent[:8]}", "payment_intent_id": intent,
        "status": "paid", "amount": total, "provider_occurred_at": iso(s.now), "evidence_asset_id": receipt.asset_id,
    }, headers=s.webhook_headers("payment-provider-01"))
    s.world.tick()


@pytest.fixture
def desk(onboarding):
    desk = onboard(onboarding)
    pay(desk)
    assert desk.states() == {RESEARCH: "active", HIGH_RISK: "active"}
    return desk


# ---- the conclusion of each service -----------------------------------------


class AcceptanceDesk(ServiceDesk):
    """The same application while the company still has to accept it."""

    url = property(lambda self: f"/applications/{self.active['application_id']}")

    def accept(self):
        current = self.seeder.http("cms-operator", "GET", self.url)
        return self.seeder.http("company-acceptor", "POST", self.url + "/company-acceptance", {
            **self.request, "suitability_assessment_id": self.assessment}, etag=current.etag, expect=(200, 422))

    def assess(self, services, decision="suitable", risk="medium", **options):
        saved = super().assess(services, decision, risk, **options)
        self.world.tick()
        return saved

    def gate(self):
        return self.suitability().state

    def records(self):
        def of(module, *names):
            return self.world.modules[module].repository.read(lambda state: {name: deepcopy(getattr(state, name)) for name in names})
        return (of("M02", "contracts", "contract_services", "entitlements", "acceptance_decisions", "company_acceptances", "jobs"),
                of("M14", "invoices", "payments", "refund_intents"))

    def refuse(self):
        before = self.records()
        response = self.accept()
        assert (response.status, response.body.get("code")) == (422, "gate_not_satisfied"), response.body
        assert self.records() == before
        return response.body


def accept_after(onboarding, monkeypatch, steps, assessed=BOTH):
    """Stop the onboarding at the company decision, run ``steps``, and finish with an accepted contract."""
    seeder, authority, configuration = onboarding
    seeder.http, reached = seeder.call, []

    def decide(persona, method, path, body=None, **kwargs):
        if not path.endswith("/company-acceptance"):
            return seeder.http(persona, method, path, body, **kwargs)
        monkeypatch.setattr(seeder, "call", seeder.http)
        application = path.split("/")[2]
        desk = AcceptanceDesk((seeder, authority, configuration, {
            "customer_id": seeder.http("cms-operator", "GET", f"/applications/{application}").body["customer_id"],
            "application_id": application, "kyc_submission_id": body["kyc_submission_id"],
            "suitability_assessment_id": body["suitability_assessment_id"]}))
        desk.request = body
        steps(desk)
        reached.append(application)
        return desk.accept()

    monkeypatch.setattr(seeder, "assessed", assessed, raising=False)
    monkeypatch.setattr(seeder, "call", decide)
    accepted = onboard(onboarding)
    assert reached and accepted.active["contract_id"]
    assert set(accepted.states()) == set(BOTH)


def test_r2_company_acceptance_still_refuses_after_only_the_other_service_is_reassessed(onboarding, monkeypatch):
    """The later assessment says nothing about the denied service, so the denial stands."""
    def steps(desk):
        for services, decision in ((BOTH, "not_suitable"), ([RESEARCH], "suitable")):
            desk.assess(services, decision, "low")
            desk.refuse()
            assert desk.gate() == "not_suitable"
        # Only an assessment of the denied service itself lifts the denial.
        desk.assess([HIGH_RISK])

    accept_after(onboarding, monkeypatch, steps)


@pytest.mark.parametrize("first, missing", [(RESEARCH, HIGH_RISK), (HIGH_RISK, RESEARCH)])
def test_company_acceptance_refuses_until_every_service_has_been_assessed(onboarding, monkeypatch, first, missing):
    """One suitable service says nothing about the other. That is not a denial, and assessing it is enough."""
    def steps(desk):
        receive(desk)
        assert [row.status for row in desk.records()[1]["payments"].values()] == ["paid"]
        desk.refuse()
        assert desk.gate() == "pending"
        desk.assess([missing])
        assert desk.gate() == "suitable"

    accept_after(onboarding, monkeypatch, steps, assessed=[first])


def test_a_denial_and_a_missing_assessment_are_told_apart(onboarding, monkeypatch):
    def steps(desk):
        desk.assess([HIGH_RISK], "not_suitable", "low")
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "not_suitable"
        refusal = desk.refuse()
        assert desk.gate() == "not_suitable"
        assert f"(not suitable: {HIGH_RISK}; not assessed: {RESEARCH})" in refusal["detail"]
        desk.assess([HIGH_RISK])
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "pending"
        desk.refuse()
        assert desk.gate() == "pending"  # RESEARCH_ACCESS has still never been assessed.
        desk.assess([RESEARCH])
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "suitable"

    accept_after(onboarding, monkeypatch, steps, assessed=["another_service"])


def test_a_joint_assessment_that_denies_one_service_has_assessed_the_other(onboarding, monkeypatch):
    def steps(desk):
        desk.assess(BOTH, "not_suitable", "low")
        desk.refuse()
        desk.assess([HIGH_RISK])

    accept_after(onboarding, monkeypatch, steps, assessed=["another_service"])


def test_p9_joint_denial_of_an_unsold_service_does_not_block_acceptance(onboarding, monkeypatch):
    """The first assessment covering either sold service rejects only an unrelated upgrade."""
    monkeypatch.setitem(globals(), "BOTH", [RESEARCH, "another_service"])

    def steps(desk):
        assessment = desk.assess([*BOTH, HIGH_RISK], "not_suitable", "low")
        assert assessment["state"] == "not_suitable"
        gate = desk.suitability()
        assert gate.assessment_id == assessment["id"] and gate.denied_services == frozenset()
        sheet = desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")
        assert sheet["suitability_status"] == "suitable"
        assert gate.ready_for_acceptance() and all(gate.allows(code) for code in BOTH)

    accept_after(onboarding, monkeypatch, steps, assessed=["third_service"])


def test_a_joint_denial_of_one_service_never_lifts_an_earlier_denial_of_the_other(onboarding, monkeypatch):
    """The rule finds RESEARCH_ACCESS suitable, but only an assessment that is not a denial lifts the authorizer's."""
    def steps(desk):
        desk.deny(*BOTH)
        for services, decision, risk in ((BOTH, "not_suitable", "low"), ([HIGH_RISK], "suitable", "medium")):
            desk.assess(services, decision, risk)
            desk.refuse()
            assert desk.gate() == "not_suitable"
        desk.assess([RESEARCH])
        assert desk.gate() == "suitable"

    accept_after(onboarding, monkeypatch, steps)


@pytest.mark.parametrize("reassessed", [[], [RESEARCH]])
def test_n1_company_acceptance_refuses_while_a_service_is_due_for_reassessment(onboarding, monkeypatch, reassessed):
    def steps(desk):
        desk.refresh_kyc()
        if reassessed:
            desk.assess(reassessed)
        due = [code for code in BOTH if code not in reassessed]
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "pending"
        before, response = desk.records(), desk.accept()
        assert response.status == 422, (response.status, response.body.get("state"))
        assert response.body["code"] == "gate_not_satisfied" and desk.records() == before
        assert all(code in response.body["detail"] for code in due), response.body["detail"]
        desk.assess(due)
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "suitable"

    accept_after(onboarding, monkeypatch, steps)


@pytest.mark.parametrize("first, second", [(RESEARCH, HIGH_RISK), (HIGH_RISK, RESEARCH)])
def test_n1_p1_separately_assessed_services_all_fall_due_after_kyc_refresh(onboarding, monkeypatch, first, second):
    def steps(desk):
        desk.assess([second])
        receive(desk)
        desk.refresh_kyc()
        assert desk.suitability().reassessment_due_services == {first.lower(), second.lower()}
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "pending"
        refusal = desk.refuse()
        assert first in refusal["detail"] and second in refusal["detail"], refusal["detail"]

        desk.assess([second])
        assert desk.suitability().reassessment_due_services == {first.lower()}
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "pending"
        refusal = desk.refuse()
        assert first in refusal["detail"] and second not in refusal["detail"], refusal["detail"]

        desk.assess([first])
        assert desk.suitability().reassessment_due_services == frozenset()
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "suitable"

    accept_after(onboarding, monkeypatch, steps, assessed=[first])


def scheduled_refresh(desk):
    customer = desk.read(f"/api/v1/customers/{desk.customer}", "cms-operator")
    response = desk.send(f"/api/v1/customers/{desk.customer}/due-diligence-refreshes", {
        "trigger": "scheduled", "reason_code": "periodic_refresh", "form_version": "m03-kyc-form-v1",
        "due_at": iso(desk.now + timedelta(days=30))}, version=customer["version"], actor="kyc-reviewer")
    assert response.status_code == 201, response.text
    desk.world.tick()


def test_n1_p2_refresh_after_single_service_denial_keeps_denial_and_marks_other_due(onboarding, monkeypatch):
    def steps(desk):
        receive(desk)
        desk.assess([HIGH_RISK], "not_suitable", "low")
        scheduled_refresh(desk)

        rows = desk.world.modules["M03"].repository.read(lambda st: sorted(
            (r.version, tuple(r.service_codes), r.status) for (_, _), r in st.assessments.items()
            if r.application_id == desk.active["application_id"]
        ))
        assert len({v for v, _, _ in rows}) == len(rows), rows
        joint = next(r for r in rows if set(r[1]) == set(BOTH))
        denial = next(r for r in rows if r[1] == (HIGH_RISK,))
        assert joint[2] == "reassessment_due" and denial[2] == "not_suitable"
        assert denial[0] > joint[0], rows

        assert desk.suitability().denied_services == {HIGH_RISK.lower()}
        assert desk.suitability().reassessment_due_services == {RESEARCH.lower()}
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "not_suitable"
        refusal = desk.refuse()
        assert HIGH_RISK in refusal["detail"] and RESEARCH in refusal["detail"], refusal["detail"]

        desk.assess([HIGH_RISK])
        assert desk.suitability().denied_services == frozenset()
        assert desk.suitability().reassessment_due_services == {RESEARCH.lower()}
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "pending"
        refusal = desk.refuse()
        assert RESEARCH in refusal["detail"] and HIGH_RISK not in refusal["detail"], refusal["detail"]

        desk.assess([RESEARCH])
        assert desk.suitability().reassessment_due_services == frozenset()
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "suitable"

    accept_after(onboarding, monkeypatch, steps)


def test_n1_p4_unsold_service_assessed_last_does_not_shield_sold_services_on_refresh(onboarding, monkeypatch):
    def steps(desk):
        receive(desk)
        keep = desk.assessment
        desk.assess(["another_service"])
        desk.refresh_kyc()
        desk.assessment = keep
        assert desk.suitability().reassessment_due_services == {RESEARCH.lower(), HIGH_RISK.lower()}
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "pending"
        refusal = desk.refuse()
        assert RESEARCH in refusal["detail"] and HIGH_RISK in refusal["detail"], refusal["detail"]

        desk.assess(BOTH)
        assert desk.suitability().reassessment_due_services == frozenset()
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "suitable"

    accept_after(onboarding, monkeypatch, steps)


def risk_change(desk):
    from modules.kyc_suitability.domain import canonical_hash

    payload = {
        "customer_id": desk.customer,
        "changed_field_codes": ["beneficial_owner"],
        "profile_evidence_ref": str(uuid4()),
    }
    envelope = {
        "event_id": str(uuid4()),
        "event_type": "customer.profile_updated",
        "schema_version": "1.0.0",
        "tenant_id": desk.world.tenant_id,
        "producer": "M01",
        "aggregate_type": "customer",
        "aggregate_id": desk.customer,
        "aggregate_version": 99,
        "sequence_no": 99,
        "occurred_at": iso(desk.now),
        "emitted_at": iso(desk.now),
        "correlation_id": str(uuid4()),
        "causation_id": None,
        "idempotency_key": f"customer.profile_updated:n1:{uuid4()}",
        "classification": "customer_confidential",
        "payload_sha256": canonical_hash(payload),
        "payload": payload,
    }
    result = desk.world.modules["M03"].consumer.consume(envelope)
    assert result.status == "applied" and result.result_code == "risk_change_refresh_created"
    desk.world.tick()


def test_n1_risk_change_event_marks_every_standing_service_due_and_blocks_acceptance(onboarding, monkeypatch):
    def steps(desk):
        desk.assess([HIGH_RISK])
        receive(desk)
        risk_change(desk)

        rows = desk.world.modules["M03"].repository.read(lambda st: sorted(
            (r.version, tuple(r.service_codes), r.status) for (_, _), r in st.assessments.items()
            if r.application_id == desk.active["application_id"]
        ))
        assert [r[2] for r in rows] == ["reassessment_due", "reassessment_due"], rows
        assert len({r[0] for r in rows}) == 2 and rows[0][0] < rows[1][0], rows
        assert desk.suitability().reassessment_due_services == {RESEARCH.lower(), HIGH_RISK.lower()}
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "pending"
        refusal = desk.refuse()
        assert RESEARCH in refusal["detail"] and HIGH_RISK in refusal["detail"], refusal["detail"]

        desk.assess([HIGH_RISK])
        assert desk.suitability().reassessment_due_services == {RESEARCH.lower()}
        refusal = desk.refuse()
        assert RESEARCH in refusal["detail"] and HIGH_RISK not in refusal["detail"], refusal["detail"]

        desk.assess([RESEARCH])
        assert desk.suitability().reassessment_due_services == frozenset()
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "suitable"

    accept_after(onboarding, monkeypatch, steps, assessed=[RESEARCH])


@pytest.mark.parametrize("refresh, clear_first", [
    (scheduled_refresh, False), (scheduled_refresh, True), (risk_change, False),
])
def test_n1_p6_partial_joint_denial_does_not_exempt_the_other_service(onboarding, monkeypatch, refresh, clear_first):
    def steps(desk):
        desk.assess(BOTH, "not_suitable", "low")
        joint_id = desk.assessment
        if clear_first:
            desk.assess([HIGH_RISK])
        receive(desk)
        refresh(desk)
        assert desk.read(f"/api/v1/suitability-assessments/{joint_id}")["state"] == "not_suitable"
        sheet = f"/api/v1{desk.url}/company-acceptance"
        refusal = desk.refuse()["detail"]
        if clear_first:
            assert desk.suitability().reassessment_due_services == {code.lower() for code in BOTH}
            assert desk.read(sheet, "company-acceptor")["suitability_status"] == "pending"
            assert "reassessment due:" in refusal and all(code in refusal for code in BOTH)
        else:
            assert desk.suitability().denied_services == {HIGH_RISK.lower()}
            assert desk.suitability().reassessment_due_services == {RESEARCH.lower()}
            assert desk.read(sheet, "company-acceptor")["suitability_status"] == "not_suitable"
            assert f"(not suitable: {HIGH_RISK}; reassessment due: {RESEARCH})" in refusal

        desk.assess([HIGH_RISK])
        assert desk.read(sheet, "company-acceptor")["suitability_status"] == "pending"
        assert desk.suitability().reassessment_due_services == {RESEARCH.lower()}
        assert desk.refuse()["detail"].endswith(f"(reassessment due: {RESEARCH})")
        desk.assess([RESEARCH])
        assert desk.read(sheet, "company-acceptor")["suitability_status"] == "suitable"

    accept_after(onboarding, monkeypatch, steps, assessed=["another_service"])


def test_u1_the_refusal_names_the_service_that_was_never_assessed(onboarding, monkeypatch):
    def steps(desk):
        refusal = str(desk.refuse())
        assert HIGH_RISK in refusal and RESEARCH not in refusal, refusal
        desk.assess([HIGH_RISK])

    accept_after(onboarding, monkeypatch, steps, assessed=[RESEARCH])


def test_pre_revision_assessments_do_not_revive_after_application_revision(onboarding, monkeypatch):
    """After a two-service application is revised and re-signed, assessing one service never revives the other's old assessment."""
    def steps(desk):
        from datetime import timedelta as _td
        from longhao_platform.synthetic_projections import project_revision_to_m02, project_suitability_gate
        from modules.customer_identity_application.repository import ReceivedEvent

        app_id = desk.active["application_id"]
        pre_time = desk.now - _td(minutes=10)
        resign_time = desk.now + _td(minutes=5)

        def mark_pre_and_resign(state):
            state.inbox[(desk.world.tenant_id, "M01", "M02", f"pre-sig-{app_id}")] = ReceivedEvent(
                aggregate_type="application", schema_version="1.0.0", tenant_id=desk.world.tenant_id,
                consumer="M01", producer="M02", event_id=f"pre-sig-{app_id}",
                event_type="application.customer_signed", payload_sha256="0" * 64,
                aggregate_id=app_id, aggregate_version=1, sequence_no=990,
                status="applied", result_code="customer_signature_applied", applied_at=pre_time,
            )
            state.inbox[(desk.world.tenant_id, "M01", "M02", f"new-sig-{app_id}")] = ReceivedEvent(
                aggregate_type="application", schema_version="1.0.0", tenant_id=desk.world.tenant_id,
                consumer="M01", producer="M02", event_id=f"new-sig-{app_id}",
                event_type="application.customer_signed", payload_sha256="1" * 64,
                aggregate_id=app_id, aggregate_version=2, sequence_no=991,
                status="applied", result_code="customer_signature_applied", applied_at=resign_time,
            )

        desk.world.modules["M01"].repository.atomic(mark_pre_and_resign)
        desk.world.modules["M03"].repository.atomic(lambda st: [
            setattr(row, "assessed_at", pre_time) for (t, _), row in st.assessments.items()
            if t == desk.world.tenant_id and row.application_id == app_id
        ])
        project_revision_to_m02(desk.world, {"payload": {"application_id": app_id}})

        desk.assess([RESEARCH])
        # Stamp the post-revision assessment and mirror M01's acceptance of that assessment_id.
        desk.world.modules["M03"].repository.atomic(lambda st: setattr(
            st.assessments[(desk.world.tenant_id, desk.assessment)], "assessed_at", resign_time + _td(minutes=1),
        ))
        desk.world.modules["M01"].repository.atomic(lambda st: setattr(
            st.applications[(desk.world.tenant_id, app_id)], "suitability_assessment_id", desk.assessment,
        ))
        project_suitability_gate(desk.world, {"payload": {
            "application_id": app_id, "assessment_id": desk.assessment, "state": "suitable",
        }})

        sheet = desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")
        assert sheet["suitability_status"] == "pending", sheet
        assert desk.gate() == "pending"
        refusal = desk.refuse()
        assert HIGH_RISK in refusal["detail"] and RESEARCH not in refusal["detail"], refusal["detail"]

        desk.assess([HIGH_RISK])
        desk.world.modules["M03"].repository.atomic(lambda st: setattr(
            st.assessments[(desk.world.tenant_id, desk.assessment)], "assessed_at", resign_time + _td(minutes=2),
        ))
        desk.world.modules["M01"].repository.atomic(lambda st: setattr(
            st.applications[(desk.world.tenant_id, app_id)], "suitability_assessment_id", desk.assessment,
        ))
        project_suitability_gate(desk.world, {"payload": {
            "application_id": app_id, "assessment_id": desk.assessment, "state": "suitable",
        }})
        assert desk.read(f"/api/v1{desk.url}/company-acceptance", "company-acceptor")["suitability_status"] == "suitable"

    accept_after(onboarding, monkeypatch, steps, assessed=BOTH)


@pytest.mark.parametrize("services", [["another_service"], [RESEARCH]])
def test_a_contract_in_force_stays_active_when_only_part_of_it_is_reassessed_after_a_kyc_refresh(desk, services):
    running = desk.states()
    desk.refresh_kyc()
    desk.reassess(services)
    assert desk.states() == running == {RESEARCH: "active", HIGH_RISK: "active"}


def test_q1_a_denial_of_one_service_leaves_the_other_one_active(desk):
    desk.deny_high_risk()
    desk.recheck()
    states = desk.states()
    assert states[HIGH_RISK] == "suspended"
    assert states[RESEARCH] == "active", states


def test_r2_reassessing_one_service_never_lifts_the_denial_of_the_other(desk):
    desk.deny(*BOTH)
    assert set(desk.states().values()) == {"suspended"}
    desk.reassess([RESEARCH])
    states = desk.states()
    assert states[HIGH_RISK] == "suspended"
    assert states[RESEARCH] == "active", states
    desk.reassess([HIGH_RISK])
    assert set(desk.states().values()) == {"active"}


# ---- what may resume ---------------------------------------------------------


def test_g16_a_service_resumes_only_once_every_other_condition_is_met(desk):
    desk.deny(*BOTH)
    gates, subject = desk.world.service("M02", "gates"), (desk.world.tenant_id, desk.active["application_id"])
    clearance = gates.clearance_port().current(*subject)
    gates.set_clearance(*subject, replace(clearance, expires_at=desk.now - timedelta(days=1)))
    desk.reassess(BOTH)
    assert set(desk.states().values()) == {"suspended"}
    gates.set_clearance(*subject, clearance)
    desk.recheck()
    states = desk.states()
    assert set(states.values()) == {"active"}, states
    assert all(desk.entitlement(code)["restriction_codes"] == [] for code in BOTH)


def test_a_manual_suspension_before_the_denial_is_not_lifted_by_a_later_suitable_assessment(desk):
    assert desk.suspend().status_code == 200
    desk.deny(*BOTH)
    desk.reassess(BOTH)
    row = desk.entitlement()
    assert (row["state"], row["restriction_codes"]) == ("suspended", ["synthetic_manual_hold"])


def test_r1_a_manual_suspension_after_the_denial_keeps_its_reason_and_is_not_lifted(desk):
    desk.deny(*BOTH)
    before = desk.entitlement()
    assert desk.suspend().status_code == 200
    row = desk.entitlement()
    assert "synthetic_manual_hold" in row["restriction_codes"], row["restriction_codes"]
    assert row["version"] == before["version"] + 1 and row["last_decision_id"] != before["last_decision_id"]
    desk.reassess(BOTH)
    assert desk.states() == {RESEARCH: "suspended", HIGH_RISK: "active"}
    assert "synthetic_manual_hold" in desk.entitlement()["restriction_codes"]


def test_r1_supervisor_cannot_manually_suspend_with_reserved_condition_code(desk):
    response = desk.suspend(reason="condition_not_met")
    assert response.status_code == 422, response.text
    assert desk.states() == {RESEARCH: "active", HIGH_RISK: "active"}


def test_a_terminated_contract_never_resumes(desk):
    desk.deny(*BOTH)
    ended = desk.terminate_active_contract()
    assert ended.status_code == 200, ended.text
    desk.assess(BOTH)
    desk.world.tick()
    desk.evaluate()
    assert set(desk.states().values()) == {"revoked"}


def test_an_ended_service_period_never_resumes(desk, monkeypatch):
    desk.deny(*BOTH)
    ended = desk.now + timedelta(days=400)
    monkeypatch.setattr(desk.world.service("M02", "service"), "_clock", lambda: ended)
    desk.reassess(BOTH)
    assert not {"active", "eligible"} & set(desk.states().values())
