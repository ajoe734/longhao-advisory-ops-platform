"""UX5-PEOPLE acceptance: UC-19 / UC-21 against the published OpenAPI contract & RBAC.

Covers:
- OpenAPI Draft202012 schema validation for People endpoints (including access_rules,
  disclosures_redacted/active_conflict_count, and assignee_signing_block)
- RBAC matrix consistency vs OpenAPI x-allowed-roles, 401/403 enforcement
- P0 F1 server-side disclosure redaction (negative + positive + zero-disclosure parity)
- P1 G6 assignee_signing_block (conflict, departure, credential_expiry, and privacy bounds)
- G1 employee self-submission of training proof (no self-approval, no cross-user submit)
- G7 configurable SoD enforcement (PEOPLE_SOD_CONFLICT without inventing TBD policy defaults)
- G8 single-resource scoped revocation vs full-role revocation
- Core UC-19/UC-21 boundaries: G5 disclosure clearance guard, G9 review expiry,
  departure handover keeping signed history, and cross-tenant isolation.

All identities, repositories and providers are synthetic; external IdP remains NOT_CONNECTED.
"""
from __future__ import annotations

import csv
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS, PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, iso
from longhao_platform.synthetic_world import existing_world
from modules.people.policy import AccessPolicy, AccessRule, CLASSIFICATION, POLICY_VERSION, PURPOSE, SIGNING_ROLE
from modules.report_signature.ports import QualifiedCredential
from qa.test_ux_v4_people import (
    CHECKER, HR, PEOPLE, SIGNER, OtherTenant, approved, callback_body, change_work,
    decide, frozen_report, people, propose, report_version, request_signature, signing_ready,
    staff, work,
)
from tests.modules.people.test_ux5_effective_authority import PROXY, SUPERVISOR, at, no_business_change, qualified_proxy, scope
from tests.modules.people.test_ux5_scoped_access import snapshot

ROOT = Path(__file__).resolve().parents[1]
OPENAPI = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))
COMPLIANCE_SUPERVISOR = "compliance-supervisor"
COMPLIANCE_REVIEWER = "compliance-reviewer"
PEOPLE_OPERATIONS = {
    "list_people_staff",
    "get_people_staff",
    "request_people_change",
    "decide_people_change",
    "list_people_work_items",
    "change_people_work_item",
}


def validate_schema(schema_name: str, body: dict) -> dict:
    validator = Draft202012Validator(
        {"$ref": f"#/components/schemas/{schema_name}", "components": OPENAPI["components"]},
        format_checker=FormatChecker(),
    )
    errors = [f"{error.json_path}: {error.message[:200]}" for error in validator.iter_errors(body)]
    assert errors == [], (schema_name, errors)
    return body


def test_people_rbac_matrix_matches_openapi_and_enforces_401_403(people):
    _runtime, seed = people
    with (ROOT / "config/rbac-matrix.csv").open(encoding="utf-8") as source:
        rows = [row for row in csv.DictReader(source) if row["operation_id"] in PEOPLE_OPERATIONS]
    assert {row["operation_id"] for row in rows} == PEOPLE_OPERATIONS

    for row in rows:
        expected_roles = set(row["roles"].split("|"))
        op = OPENAPI["paths"][row["path"]][row["method"].lower()]
        assert set(op["x-allowed-roles"]) == expected_roles, row["operation_id"]
        path = (
            "/api/v1"
            + row["path"]
            .replace("{staff_id}", seed.actor(SIGNER))
            .replace("{change_id}", str(uuid4()))
            .replace("{report_version_id}", str(uuid4()))
        )
        # Unauthenticated requests must be rejected with 401.
        assert seed.client.request(row["method"], path).status_code == 401, row["operation_id"]
        # Personas outside the allowed role set:
        # - decide_people_change, list_people_work_items, change_people_work_item strictly return 403.
        # - /people/staff* gates on actor_type == "human" at the HTTP layer, and enforces per-subject
        #   isolation in the service (404 on GET other, 403 on POST other, self-only on GET list).
        # Note: 4 human roles (product_operator, member_portfolio_advisor, member_portfolio_supervisor,
        # control_remediation_owner) are omitted from PEOPLE_STAFF_ROLES in OpenAPI/config (doc drift).
        for persona in PERSONAS:
            if persona.roles & expected_roles:
                continue
            headers = {"Authorization": persona.authorization}
            if row["method"] == "POST":
                headers["Idempotency-Key"] = str(uuid4())
                headers["If-Match"] = '"1"'
            if row["operation_id"] == "request_people_change":
                payload = {
                    "kind": "departure", "details": {}, "effective_at": iso(seed.now),
                    "reason": "合成授權檢查", "evidence_id": str(uuid4()),
                }
            elif row["operation_id"] == "change_people_work_item":
                payload = {"action": "recuse", "reason": "合成授權檢查", "evidence_id": str(uuid4())}
            elif row["operation_id"] == "decide_people_change":
                payload = {"decision": "approve", "reason": "合成授權檢查"}
            else:
                payload = None
            resp = seed.client.request(row["method"], path, json=payload, headers=headers)
            if row["operation_id"] in {"decide_people_change", "list_people_work_items", "change_people_work_item"} or persona.actor_type != "human":
                assert resp.status_code == 403, (row["operation_id"], persona.key, resp.status_code, resp.text)
            elif row["operation_id"] == "list_people_staff":
                assert resp.status_code == 200 and [item["staff_id"] for item in resp.json()["items"]] == [str(persona.principal().actor_id)]
            elif row["operation_id"] == "get_people_staff":
                assert resp.status_code == 404 and resp.json()["code"] == "PEOPLE_STAFF_NOT_FOUND"
            else:
                assert resp.status_code == 403 and resp.json()["code"] == "PEOPLE_CHANGE_DENIED"


def test_f1_server_side_disclosure_redaction_and_contract_validation(people):
    _runtime, seed = people

    # Zero disclosures: response omits redaction keys for backward compatibility (e.g. S19.1 baseline UAT).
    clean_hr = staff(seed, HR, SIGNER).body
    validate_schema("PeopleStaffDetail", clean_hr)
    assert "disclosures_redacted" not in clean_hr
    assert "active_conflict_count" not in clean_hr
    assert "access_rules" in clean_hr["policy"]
    validate_schema("PeopleStaffList", seed.call(HR, "GET", f"{PEOPLE}/staff").body)

    trade = propose(seed, "trade_declaration", {"period": "2026-11", "instruments": ["TWSE:2330"]}, maker=SIGNER)
    conflict = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2317"]}, maker=SIGNER)
    validate_schema("PeopleChange", trade.body)
    validate_schema("PeopleChange", conflict.body)
    decide(seed, trade, reviewer=COMPLIANCE_SUPERVISOR)
    clearance = propose(seed, "clear_conflict", {"disclosure_id": trade.body["id"]}, maker=COMPLIANCE_REVIEWER)

    # Negative: HR operator and HR supervisor must never receive disclosure/clearance rows or sensitive text.
    for viewer in (HR, CHECKER):
        resp = staff(seed, viewer, SIGNER)
        assert resp.status == 200
        body = validate_schema("PeopleStaffDetail", resp.body)
        assert body["disclosures_redacted"] is True
        assert body["active_conflict_count"] == 2
        assert all(row["kind"] not in {"trade_declaration", "conflict_disclosure", "clear_conflict"} for row in body["history"])
        wire = json.dumps(body, ensure_ascii=False)
        for secret in ("TWSE:2330", "2026-11", "TWSE:2317", trade.body["id"], conflict.body["id"], clearance.body["id"]):
            assert secret not in wire, (viewer, secret)
        if viewer == CHECKER:
            assert "access_rules" not in body["policy"]

    # After clearing the approved trade declaration, HR's redacted active_conflict_count drops from 2 -> 1.
    decide(seed, clearance, reviewer=COMPLIANCE_SUPERVISOR)
    hr_after = validate_schema("PeopleStaffDetail", staff(seed, HR, SIGNER).body)
    assert hr_after["disclosures_redacted"] is True
    assert hr_after["active_conflict_count"] == 1
    assert all(row["kind"] not in {"trade_declaration", "conflict_disclosure", "clear_conflict"} for row in hr_after["history"])

    # Positive: compliance reviewer, compliance supervisor, and self still see all disclosure records.
    for viewer in (COMPLIANCE_REVIEWER, COMPLIANCE_SUPERVISOR, SIGNER):
        body = validate_schema("PeopleStaffDetail", staff(seed, viewer, SIGNER).body)
        assert "disclosures_redacted" not in body
        assert "active_conflict_count" not in body
        kinds = [row["kind"] for row in body["history"]]
        assert kinds == ["trade_declaration", "conflict_disclosure", "clear_conflict"]
        wire = json.dumps(body, ensure_ascii=False)
        assert "TWSE:2330" in wire and "2026-11" in wire and "TWSE:2317" in wire

    # Self-view for HR operator also includes their own self-declared trade.
    hr_self_trade = propose(seed, "trade_declaration", {"period": "2026-10", "instruments": ["TWSE:2454"]}, subject=HR, maker=HR)
    hr_self_body = validate_schema("PeopleStaffDetail", staff(seed, HR, HR).body)
    assert hr_self_trade.body["id"] in [row["id"] for row in hr_self_body["history"]]
    assert "disclosures_redacted" not in hr_self_body


@pytest.mark.parametrize(("case", "expected_assignee_block"), [
    ("conflict", "PEOPLE_INSTRUMENT_CONFLICT"),
    ("departure", "PEOPLE_EMPLOYMENT_INACTIVE"),
    ("credential_expiry", "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"),
])
def test_g6_assignee_signing_block_for_supervisor_without_leaking_to_others(people, case, expected_assignee_block):
    runtime, seed = people
    version, content, _etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"], credential_until=end if case == "credential_expiry" else None)

    # Unassigned work has assignee_signing_block = None.
    unassigned_list = validate_schema("PeopleWorkList", seed.call(SUPERVISOR, "GET", f"{PEOPLE}/work-items").body)
    unassigned = next(row for row in unassigned_list["items"] if row["report_version_id"] == version)
    assert unassigned["assignee_signing_block"] is None

    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    healthy = validate_schema("PeopleWorkItem", work(seed, SUPERVISOR, version))
    assert healthy["signing_block"] == "PEOPLE_ROLE_OUT_OF_SCOPE"
    assert healthy["assignee_signing_block"] is None
    # Non-supervisors never receive assignee_signing_block for another person.
    assert work(seed, SIGNER, version)["assignee_signing_block"] is None

    if case == "conflict":
        propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    elif case == "departure":
        approved(seed, "departure", {})
    else:
        at(runtime, seed, end)

    sup_item = validate_schema("PeopleWorkItem", work(seed, SUPERVISOR, version))
    assert sup_item["signing_block"] == "PEOPLE_ROLE_OUT_OF_SCOPE"
    assert sup_item["assignee_signing_block"] == expected_assignee_block
    # Supervisor never receives disclosure details inside the work item.
    assert "conflict_disclosure" not in json.dumps(sup_item, ensure_ascii=False)

    # Non-supervisor analyst does not see assignee_signing_block for the blocked signer.
    analyst_items = seed.call("analyst", "GET", f"{PEOPLE}/work-items").body["items"]
    assert all(row["assignee_signing_block"] is None for row in analyst_items)


def test_g6_closed_signed_work_omits_assignee_signing_block(people):
    _runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)
    request = request_signature(seed, version, content, etag)
    seed.call("signature-adapter", "POST", "/webhooks/analyst-signatures",
              callback_body(seed, SIGNER, version, request, content),
              headers=seed.webhook_headers("m07-signature-provider", signature="valid"))
    # Even if a later conflict is filed after signing, signed work has no assignee_signing_block.
    propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    signed = validate_schema("PeopleWorkItem", work(seed, SUPERVISOR, version))
    assert signed["state"] == "signed"
    assert signed["assignee_signing_block"] is None


def test_g1_employee_can_self_submit_training_but_cannot_self_approve_or_submit_for_others(people):
    _runtime, seed = people
    self_view = validate_schema("PeopleStaffDetail", staff(seed, SIGNER, SIGNER).body)
    assert "training" in self_view["allowed_changes"]

    training_details = {"course_code": "analyst_report", "valid_until": iso(seed.now + timedelta(days=30))}
    # Cannot view or submit training on behalf of another staff member.
    assert seed.call(SIGNER, "GET", f"{PEOPLE}/staff/{seed.actor(PROXY)}", expect=(404,)).body["code"] == "PEOPLE_STAFF_NOT_FOUND"
    other = seed.call(SIGNER, "POST", f"{PEOPLE}/staff/{seed.actor(PROXY)}/changes", {
        "kind": "training", "details": training_details,
        "effective_at": iso(seed.now - timedelta(minutes=1)),
        "reason": "合成人員制度驗收", "evidence_id": seed.asset(f"other-training-{uuid4()}").asset_id,
    }, etag='"1"', expect=(403,))
    assert other.body["code"] == "PEOPLE_CHANGE_DENIED"

    # Self-submission succeeds (201) and waits for independent verification.
    proof = propose(seed, "training", training_details, subject=SIGNER, maker=SIGNER)
    assert proof.status == 201 and proof.body["state"] == "requested"
    validate_schema("PeopleChange", proof.body)

    # Self-approval is refused; independent checker can return and approve resubmission.
    assert decide(seed, proof, reviewer=CHECKER, outcome="return").body["state"] == "returned"
    resubmitted = propose(seed, "training", training_details, subject=SIGNER, maker=SIGNER)
    assert decide(seed, resubmitted, reviewer=CHECKER, outcome="approve").body["state"] == "approved"

    # HR operator viewing self has no duplicate "training" in allowed_changes.
    hr_self = staff(seed, HR, HR).body
    assert hr_self["allowed_changes"].count("training") == 1
    # An HR supervisor viewing self still cannot approve their own training proof.
    sup_training = propose(seed, "training", training_details, subject=CHECKER, maker=CHECKER)
    assert decide(seed, sup_training, reviewer=CHECKER, expect=(403,)).body["code"] == "PEOPLE_MAKER_CHECKER"


def test_g7_configurable_sod_blocks_conflicting_role_combinations_without_hardcoding_tbd_defaults(people):
    runtime, seed = people
    # Default synthetic policy stays TBD with empty mutually_exclusive_roles.
    assert runtime.people.access_policies[seed.world.tenant_id].mutually_exclusive_roles == ()
    assert staff(seed, HR, SIGNER).body["policy"]["status"] == "TBD"

    # Configure explicit SoD rule on this test instance only.
    sod_policy = AccessPolicy(
        POLICY_VERSION,
        (
            AccessRule(SIGNING_ROLE, PURPOSE, CLASSIFICATION, "report_version", 30 * 86400, delegable=True),
            AccessRule(SIGNING_ROLE, PURPOSE, CLASSIFICATION, "tenant", 30 * 86400, delegable=True),
        ),
        mutually_exclusive_roles=(("analyst", "analyst_reviewer"), ("analyst", "analyst_signer")),
    )
    runtime.people.access_policies[seed.world.tenant_id] = sod_policy

    before = snapshot(runtime.people, seed)
    assert propose(seed, "hire", {"roles": ["analyst", "analyst_reviewer"]}, subject=PROXY, expected=(409,)).body["code"] == "PEOPLE_SOD_CONFLICT"
    assert propose(seed, "transfer", {"roles": ["analyst", "analyst_reviewer"]}, subject=PROXY, expected=(409,)).body["code"] == "PEOPLE_SOD_CONFLICT"
    # PROXY currently has base role "analyst"; granting analyst_signer conflicts via SoD.
    version, _content, _etag = frozen_report(seed)
    assert propose(seed, "grant", scope(version, seed.now + timedelta(days=5)), subject=PROXY, expected=(409,)).body["code"] == "PEOPLE_SOD_CONFLICT"
    assert propose(
        seed, "delegate",
        {**scope(version, seed.now + timedelta(days=5)), "delegator_id": seed.actor(SIGNER)},
        subject=PROXY, expected=(409,),
    ).body["code"] == "PEOPLE_SOD_CONFLICT"
    assert snapshot(runtime.people, seed) == before

    # Valid non-conflicting transfer succeeds.
    assert approved(seed, "transfer", {"roles": ["analyst_reviewer"]}, subject=PROXY).body["state"] == "approved"


def test_g8_single_resource_revoke_removes_only_target_grant_and_full_revoke_removes_all(people):
    runtime, seed = people
    version_a, content_a, etag_a = frozen_report(seed, instrument="2330", title="合成報告 A")
    version_b, content_b, etag_b = frozen_report(seed, instrument="0050", title="合成報告 B")
    cred = qualified_proxy(seed)
    grant_a = approved(seed, "grant", scope(version_a, seed.now + timedelta(days=10)), subject=PROXY).body
    grant_b = approved(seed, "grant", scope(version_b, seed.now + timedelta(days=10)), subject=PROXY).body
    assert set(staff(seed, HR, PROXY).body["effective_access"]) == {grant_a["id"], grant_b["id"]}

    # Scoped revoke targets only version_a; version_b stays effective and signable.
    scoped_revoke = approved(seed, "revoke", {"role": SIGNING_ROLE, "resource_id": version_a}, subject=PROXY)
    validate_schema("PeopleChange", scoped_revoke.body)
    assert staff(seed, HR, PROXY).body["effective_access"] == [grant_b["id"]]
    assert request_signature(seed, version_a, {**content_a, "credential_id": cred}, etag_a,
                             actor=PROXY, expected=(403,)).body["code"] == "PEOPLE_ROLE_OUT_OF_SCOPE"
    assert work(seed, PROXY, version_b)["signing_block"] is None

    # Full revoke without resource_id clears all remaining grants for the role.
    approved(seed, "revoke", {"role": SIGNING_ROLE}, subject=PROXY)
    assert staff(seed, HR, PROXY).body["effective_access"] == []
    assert runtime.people.signing_denial(
        seed.world.tenant_id, seed.actor(PROXY), version_b, ("TWSE:0050",),
        cred, PURPOSE, CLASSIFICATION, runtime.people.clock(),
    ) == "PEOPLE_ROLE_OUT_OF_SCOPE"


def test_core_lifecycle_g5_g9_departure_and_cross_tenant_isolation(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"], review_until=end)
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)

    # G5: premature clear_conflict refused without changing conflict state.
    disclosure = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    clearance = propose(seed, "clear_conflict", {"disclosure_id": disclosure.body["id"]}, maker=COMPLIANCE_REVIEWER)
    with no_business_change(runtime, seed, version):
        assert decide(seed, clearance, reviewer=COMPLIANCE_SUPERVISOR, expect=(409,)).body["code"] == "PEOPLE_DISCLOSURE_NOT_RESOLVED"
    decide(seed, disclosure, reviewer=COMPLIANCE_SUPERVISOR)
    decide(seed, clearance, reviewer=COMPLIANCE_SUPERVISOR)

    # G9: review expiry halts temporary grant access immediately.
    qualified_proxy(seed, review_until=end)
    grant = approved(seed, "grant", scope(version, seed.now + timedelta(days=2)), subject=PROXY).body
    assert staff(seed, HR, PROXY).body["effective_access"] == [grant["id"]]
    at(runtime, seed, end)
    assert staff(seed, HR, PROXY).body["effective_access"] == []

    # Departure blocks old session immediately; cross-tenant callers get 404.
    approved(seed, "departure", {}, subject=SIGNER)
    seed.call(SIGNER, "GET", f"{PEOPLE}/work-items", expect=(403,))
    assert report_version(seed, version).body["state"] == "ready_to_sign"
    assert seed.client.get(
        f"/api/v1{PEOPLE}/staff/{seed.actor(SIGNER)}",
        headers={"Authorization": "Bearer synthetic-other-hr-supervisor"},
    ).status_code == 404
    assert seed.client.get(
        f"/api/v1{PEOPLE}/work-items",
        headers={"Authorization": "Bearer synthetic-other-research-supervisor"},
    ).json()["items"] == []
