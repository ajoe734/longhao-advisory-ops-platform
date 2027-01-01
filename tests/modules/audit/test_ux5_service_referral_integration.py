"""Run the shared patch in a disposable copy. All HTTP uses the mounted ASGI app, no listeners."""
import json
import os
import re
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from types import SimpleNamespace

import pytest
import yaml

from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
from modules.service_cases.service import ServiceCaseService
from qa.test_ux_v4_audit import (
    LEAD, OWNER, PREFIX, approve_plan, auth, checked, get, identity, plan_body, platform, post, schemas, source_event,
)
from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

PATCH = ROOT / "project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch"
# api/build_contracts.py rebuilds these, so their diff context must not pin one branch's schemas.
GENERATED_CONTRACT_PATHS = (
    "api/openapi.yaml",
    "api/operation-catalog.json",
    "api/schema-index.json",
    "events/registry.json",
    "events/schemas/*",
    "events/examples/*",
    "mocks/fixtures.json",
)
PATCHED = hasattr(ServiceCaseService, "get_audit_referral_events")
REF = "/service-referrals"
SERVICE = "/api/v1/service-cases"


if not PATCHED:
    def _portable_referral_patch(patch_text: str, current_module_case_count: int) -> tuple[str, int]:
        if isinstance(current_module_case_count, bool) or not isinstance(current_module_case_count, int) or current_module_case_count < 0:
            raise ValueError("current_module_case_count must be a non-negative integer")
        headers = list(re.finditer(r"(?m)^diff --git a/(.+?) b/(.+?)$", patch_text))
        catalog_sections = []
        for idx, match in enumerate(headers):
            if match.group(1) == "qa/test-catalog.json" and match.group(2) == "qa/test-catalog.json":
                end = headers[idx + 1].start() if idx + 1 < len(headers) else len(patch_text)
                catalog_sections.append((match.start(), end, patch_text[match.start():end]))
        if len(catalog_sections) != 1:
            raise ValueError(f"expected exactly 1 qa/test-catalog.json patch section, found {len(catalog_sections)}")
        start, end, section = catalog_sections[0]
        removed = re.findall(r'(?m)^-  "module_case_count": (\d+),$', section)
        added = re.findall(r'(?m)^\+  "module_case_count": (\d+),$', section)
        if len(removed) != 1 or len(added) != 1:
            raise ValueError(
                f"expected exactly 1 removed and 1 added module_case_count line in qa/test-catalog.json, "
                f"found removed={len(removed)}, added={len(added)}"
            )
        pair_pattern = r'(?m)^-  "module_case_count": (\d+),\n\+  "module_case_count": (\d+),$'
        pairs = list(re.finditer(pair_pattern, section))
        if len(pairs) != 1:
            raise ValueError(
                f"expected exactly 1 adjacent module_case_count replacement pair in qa/test-catalog.json, found {len(pairs)}"
            )
        patch_old, patch_new = int(pairs[0].group(1)), int(pairs[0].group(2))
        delta = patch_new - patch_old
        added_cases = len(re.findall(r'(?m)^\+      "level": "module_integration",$', section))
        if delta <= 0 or delta != added_cases:
            raise ValueError(
                f"qa/test-catalog.json module_case_count delta {delta} does not match added module_integration cases {added_cases}"
            )
        replacement = (
            f'-  "module_case_count": {current_module_case_count},\n'
            f'+  "module_case_count": {current_module_case_count + delta},'
        )
        updated_section, replaced = re.subn(pair_pattern, replacement, section)
        if replaced != 1:
            raise ValueError(f"expected to rewrite 1 module_case_count pair, rewrote {replaced}")
        return patch_text[:start] + updated_section + patch_text[end:], delta


    def _verify_rebuilt_contracts(checkout: Path) -> None:
        catalog = json.loads((checkout / "api/operation-catalog.json").read_text(encoding="utf-8"))
        ops = {row["operation_id"]: row for row in catalog}
        assert ops["escalate_service_case"]["emits"] == "support.case_escalated"
        assert ops["assign_service_case"]["emits"] is None
        assert ops["reopen_service_case"]["emits"] == "support.case_reopened"
        assert [oid for oid, row in ops.items() if row.get("emits") == "support.case_escalated"] == ["escalate_service_case"]
        assert [oid for oid, row in ops.items() if row.get("emits") == "support.case_reopened"] == ["reopen_service_case"]
        for oid in ("receive_audit_service_referral", "accept_audit_service_referral", "reject_audit_service_referral"):
            assert ops[oid]["emits"] == "audit.service_referral_changed"

        spec = yaml.safe_load((checkout / "api/openapi.yaml").read_text(encoding="utf-8"))
        assert "AuditServiceReferral" in spec["components"]["schemas"]
        assert "ServiceAuditReferralStatus" in spec["components"]["schemas"]

        schema_index = json.loads((checkout / "api/schema-index.json").read_text(encoding="utf-8"))
        assert schema_index["schema_count"] == len(schema_index["schemas"])
        assert "AuditServiceReferral" in schema_index["schemas"]
        assert "ServiceAuditReferralStatus" in schema_index["schemas"]

        registry = json.loads((checkout / "events/registry.json").read_text(encoding="utf-8"))
        events = {row["event_type"]: row for row in registry}
        for event_type in ("support.case_escalated", "support.case_reopened", "audit.service_referral_changed"):
            assert event_type in events, f"missing event in registry: {event_type}"
            ev = events[event_type]
            assert isinstance(json.loads((checkout / "events" / ev["schema"]).read_text(encoding="utf-8")), dict)
            assert isinstance(json.loads((checkout / "events" / ev["example"]).read_text(encoding="utf-8")), dict)
        assert {"M13", "M14"}.issubset(set(events["support.case_escalated"]["consumers"]))
        assert "M14" in events["support.case_reopened"]["consumers"]


    def _apply_referral_patch_and_rebuild_contracts(checkout: Path, work_dir: Path, patch_path: Path = PATCH) -> int:
        before_catalog = json.loads((checkout / "qa/test-catalog.json").read_text(encoding="utf-8"))
        before_count = before_catalog["module_case_count"]
        before_ids = {row["id"] for row in before_catalog["tests"]}
        portable_text, delta = _portable_referral_patch(patch_path.read_text(encoding="utf-8"), before_count)
        portable = work_dir / "referral.patch"
        portable.write_text(portable_text, encoding="utf-8")
        apply_cmd = ["git", "apply", *(f"--exclude={pattern}" for pattern in GENERATED_CONTRACT_PATHS)]
        subprocess.run([*apply_cmd, "--check", str(portable)], cwd=checkout, check=True)
        subprocess.run([*apply_cmd, str(portable)], cwd=checkout, check=True)
        after_catalog = json.loads((checkout / "qa/test-catalog.json").read_text(encoding="utf-8"))
        assert after_catalog["module_case_count"] == before_count + delta
        actual_mod_cases = sum(1 for row in after_catalog["tests"] if row.get("level") == "module_integration")
        assert actual_mod_cases == after_catalog["module_case_count"]
        added_ids = {row["id"] for row in after_catalog["tests"]} - before_ids
        assert "UAT-UX5-SERVICE-REFERRAL" in added_ids
        host_env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(checkout), str(checkout / "apps/api/src")]))
        subprocess.run([sys.executable, str(checkout / "api/build_contracts.py")], cwd=checkout, env=host_env, check=True)
        subprocess.run([sys.executable, str(checkout / "scripts/check_contract_generator_parity.py")],
                       cwd=checkout, env=host_env, check=True)
        _verify_rebuilt_contracts(checkout)
        return delta


    def _assert_required_junit_cases(junit_xml: Path, *, hosted_ci: bool, has_admin_deps: bool) -> None:
        from xml.etree import ElementTree

        cases = {row.attrib["name"]: row for row in ElementTree.parse(junit_xml).iter("testcase")}
        required = [
            "test_mounted_routes",
            "test_failures_and_recovery",
            "test_notice_consumers",
            "test_referral_reads_preserve_service_metrics[escalated]",
            "test_referral_reads_preserve_service_metrics[reopened]",
            "test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests",
        ]
        if hosted_ci:
            required.extend(["test_referral_migration", "test_postgres_restart"])
        if has_admin_deps:
            required.append("test_mounted_dom")
        for name in required:
            assert name in cases, f"missing required case: {name}"
            assert cases[name].find("skipped") is None, f"required case skipped: {name}"
            assert cases[name].find("failure") is None and cases[name].find("error") is None, (
                f"required case failed: {name}"
            )


    def test_isolated_host(tmp_path):
        assert not os.environ.get("REFERRAL_PATCH_APPLIED"), "missing M13 registration in patched host"
        # Copy tracked files only. Never modify another owner's checkout.
        checkout = tmp_path / "host"
        checkout.mkdir()
        subprocess.run(["git", "archive", "--format=tar", "-o", str(tmp_path / "host.tar"), "HEAD"],
                       check=True, cwd=ROOT)
        subprocess.run(["tar", "-xf", str(tmp_path / "host.tar"), "-C", checkout], check=True)
        _apply_referral_patch_and_rebuild_contracts(checkout, tmp_path)
        assert (checkout / "database/migrations/0011_audit_service_referral.sql").read_bytes() == (
            ROOT / "database/proposals/ux-v5/audit/service-referral-integration.sql").read_bytes()
        dependencies = ROOT / "apps/admin/node_modules"
        if dependencies.is_dir():
            (checkout / "apps/admin/node_modules").symlink_to(dependencies.resolve(), target_is_directory=True)
        env = dict(os.environ, REFERRAL_PATCH_APPLIED="1", PYTHONPATH=os.pathsep.join([str(checkout), str(checkout / "apps/api/src")]))
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "--tb=short", "--junitxml=referrals.xml",
                        "tests/modules/audit/test_ux5_service_referral.py",
                        "tests/modules/audit/test_ux5_service_referral_integration.py",
                        "tests/modules/audit/test_ux5_service_referral_postgres.py",
                        "tests/e2e/ux5_uat/test_ci_integration.py::"
                        "test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests"],
                       env=env, cwd=checkout, check=True)
        _assert_required_junit_cases(
            checkout / "referrals.xml",
            hosted_ci=os.environ.get("GITHUB_ACTIONS") == "true",
            has_admin_deps=dependencies.is_dir(),
        )


    def test_portable_referral_patch_rejects_structural_mismatches():
        other_section = (
            "diff --git a/other/file.json b/other/file.json\n"
            "--- a/other/file.json\n"
            "+++ b/other/file.json\n"
            "@@ -1,2 +1,2 @@\n"
            '-  "module_case_count": 99,\n'
            '+  "module_case_count": 100,\n'
        )
        valid_catalog = (
            "diff --git a/qa/test-catalog.json b/qa/test-catalog.json\n"
            "--- a/qa/test-catalog.json\n"
            "+++ b/qa/test-catalog.json\n"
            "@@ -2,4 +2,6 @@\n"
            '-  "module_case_count": 246,\n'
            '+  "module_case_count": 247,\n'
            '+      "level": "module_integration",\n'
        )
        valid_patch = other_section + valid_catalog
        for drifted in (250, 305):
            updated, delta = _portable_referral_patch(valid_patch, drifted)
            assert delta == 1
            assert other_section in updated
            assert f'-  "module_case_count": {drifted},\n+  "module_case_count": {drifted + 1},' in updated

        with pytest.raises(ValueError):
            _portable_referral_patch(other_section, 250)
        with pytest.raises(ValueError):
            _portable_referral_patch(valid_catalog + valid_catalog, 250)
        with pytest.raises(ValueError):
            _portable_referral_patch(valid_catalog.replace('-  "module_case_count": 246,\n', ""), 250)
        with pytest.raises(ValueError):
            _portable_referral_patch(valid_catalog.replace('+  "module_case_count": 247,\n', ""), 250)
        with pytest.raises(ValueError):
            _portable_referral_patch(
                valid_catalog.replace(
                    '-  "module_case_count": 246,\n',
                    '-  "module_case_count": 245,\n-  "module_case_count": 246,\n',
                ),
                250,
            )
        with pytest.raises(ValueError):
            _portable_referral_patch(
                valid_catalog.replace(
                    '+  "module_case_count": 247,\n',
                    '+  "module_case_count": 247,\n+  "module_case_count": 248,\n',
                ),
                250,
            )
        with pytest.raises(ValueError):
            _portable_referral_patch(
                valid_catalog.replace(
                    '-  "module_case_count": 246,\n+  "module_case_count": 247,\n',
                    '-  "module_case_count": 246,\n   "end_to_end_case_count": 14,\n+  "module_case_count": 247,\n',
                ),
                250,
            )
        with pytest.raises(ValueError):
            _portable_referral_patch(valid_catalog.replace('+  "module_case_count": 247,', '+  "module_case_count": 246,'), 250)
        with pytest.raises(ValueError):
            _portable_referral_patch(valid_catalog.replace('+  "module_case_count": 247,', '+  "module_case_count": 248,'), 250)
        for bad_count in (True, -1, "246"):
            with pytest.raises(ValueError):
                _portable_referral_patch(valid_catalog, bad_count)


    def test_isolated_host_rebuilds_contracts_across_schema_and_catalog_drift(tmp_path):
        checkout = tmp_path / "drift-host"
        checkout.mkdir()
        subprocess.run(["git", "archive", "--format=tar", "-o", str(tmp_path / "drift.tar"), "HEAD"],
                       check=True, cwd=ROOT)
        subprocess.run(["tar", "-xf", str(tmp_path / "drift.tar"), "-C", checkout], check=True)
        builder_path = checkout / "api/build_contracts.py"
        builder_text = builder_path.read_text(encoding="utf-8")
        anchor = "# A receivable balance may reach zero.\n"
        assert builder_text.count(anchor) == 1
        drift_block = (
            "drift_shared_note = string(maxlen=40)\n"
            "add('SyntheticDriftProbe', {'note': drift_shared_note, 'alt_note': drift_shared_note})\n"
            "add('SyntheticDriftSummary', {'note': drift_shared_note})\n"
        )
        builder_path.write_text(builder_text.replace(anchor, drift_block + anchor, 1), encoding="utf-8")
        host_env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(checkout), str(checkout / "apps/api/src")]))
        subprocess.run([sys.executable, str(builder_path)], cwd=checkout, env=host_env, check=True)

        catalog_path = checkout / "qa/test-catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        before_count = catalog["module_case_count"]
        drift_ids = [f"UAT-SYNTHETIC-DRIFT-{i}" for i in range(4)]
        for case_id in drift_ids:
            catalog["tests"].append({"id": case_id, "level": "module_integration"})
        catalog["module_case_count"] = before_count + len(drift_ids)
        catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        naive = subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=checkout, capture_output=True, text=True)
        assert naive.returncode != 0

        delta = _apply_referral_patch_and_rebuild_contracts(checkout, tmp_path)
        assert delta == 1
        rebuilt_catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        assert rebuilt_catalog["module_case_count"] == before_count + len(drift_ids) + delta
        rebuilt_ids = {row["id"] for row in rebuilt_catalog["tests"]}
        assert set(drift_ids).issubset(rebuilt_ids)
        assert "UAT-UX5-SERVICE-REFERRAL" in rebuilt_ids

        schema_index = json.loads((checkout / "api/schema-index.json").read_text(encoding="utf-8"))
        assert schema_index["schema_count"] == len(schema_index["schemas"])
        assert {"SyntheticDriftProbe", "SyntheticDriftSummary", "AuditServiceReferral", "ServiceAuditReferralStatus"}.issubset(
            set(schema_index["schemas"])
        )

        op_catalog_path = checkout / "api/operation-catalog.json"
        op_catalog = json.loads(op_catalog_path.read_text(encoding="utf-8"))
        by_oid = {row["operation_id"]: row for row in op_catalog}
        by_oid["assign_service_case"]["emits"] = "support.case_escalated"
        by_oid["escalate_service_case"]["emits"] = None
        op_catalog_path.write_text(json.dumps(op_catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        with pytest.raises(AssertionError):
            _verify_rebuilt_contracts(checkout)
        parity = subprocess.run([sys.executable, str(checkout / "scripts/check_contract_generator_parity.py")],
                                cwd=checkout, env=host_env, capture_output=True, text=True)
        assert parity.returncode != 0


    def test_required_junit_cases_rejects_skipped_or_missing_cases(tmp_path):
        core = [
            "test_mounted_routes",
            "test_failures_and_recovery",
            "test_notice_consumers",
            "test_referral_reads_preserve_service_metrics[escalated]",
            "test_referral_reads_preserve_service_metrics[reopened]",
            "test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests",
        ]

        def write_xml(filename: str, statuses: dict[str, str]) -> Path:
            lines = ['<testsuite tests="' + str(len(statuses)) + '">']
            for name, status in statuses.items():
                if status == "passed":
                    lines.append(f'<testcase name="{name}" />')
                else:
                    lines.append(f'<testcase name="{name}"><{status} /></testcase>')
            lines.append("</testsuite>")
            target = tmp_path / filename
            target.write_text("\n".join(lines), encoding="utf-8")
            return target

        base = {name: "passed" for name in core}
        local_xml = write_xml("local.xml", {
            **base,
            "test_mounted_dom": "passed",
            "test_referral_migration": "passed",
            "test_postgres_restart": "skipped",
        })
        _assert_required_junit_cases(local_xml, hosted_ci=False, has_admin_deps=True)

        with pytest.raises(AssertionError, match="test_postgres_restart"):
            _assert_required_junit_cases(local_xml, hosted_ci=True, has_admin_deps=True)

        dom_skipped = write_xml("dom_skipped.xml", {**base, "test_mounted_dom": "skipped"})
        with pytest.raises(AssertionError, match="test_mounted_dom"):
            _assert_required_junit_cases(dom_skipped, hosted_ci=False, has_admin_deps=True)

        dom_missing = write_xml("dom_missing.xml", dict(base))
        with pytest.raises(AssertionError, match="test_mounted_dom"):
            _assert_required_junit_cases(dom_missing, hosted_ci=False, has_admin_deps=True)

        core_skipped = write_xml("core_skipped.xml", {**base, "test_mounted_routes": "skipped"})
        with pytest.raises(AssertionError, match="test_mounted_routes"):
            _assert_required_junit_cases(core_skipped, hosted_ci=False, has_admin_deps=False)

        core_missing = write_xml("core_missing.xml", {k: v for k, v in base.items() if k != "test_mounted_routes"})
        with pytest.raises(AssertionError, match="test_mounted_routes"):
            _assert_required_junit_cases(core_missing, hosted_ci=False, has_admin_deps=False)


def service_event(client, *, restricted=False, asset=None):
    service = client.app.state.runtime.service_case_service
    if asset is None:
        asset = service.object_assets.store(str(SYNTHETIC_TENANT_ID), "合成轉交佐證")
    else:
        service.object_assets.add(str(SYNTHETIC_TENANT_ID), asset)
    headers = {**auth("service-agent"), "Idempotency-Key": str(uuid4())}
    created = client.post(SERVICE, headers=headers, json={
        "intake_channel": "email", "category": "billing", "subject": "合成服務",
        "description": "合成服務測試", "priority": "urgent", "original_content_asset_id": asset,
    })
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    escalated = client.post(f"{SERVICE}/{cid}/escalations", headers={
        **headers, "Idempotency-Key": str(uuid4()), "If-Match": '"1"',
    }, json={"target_queue": "compliance" if restricted else "technical", "reason_code": "test_reason",
             "due_at": "2099-01-01T00:00:00Z", "minimum_necessary_context_asset_id": asset})
    assert escalated.status_code == 200, escalated.text
    detail = client.get(f"{SERVICE}/{cid}", headers=headers).json()
    event = next(row for row in detail["context"]["events"] if row["action"] == "escalated")
    assert event["case_version"] == 2 and event["evidence_asset_ids"] == []
    return {"case_id": cid, "source_event_id": event["id"]}, asset


def status_path(payload):
    return f"{SERVICE}/{payload['case_id']}/audit-referral-status"


def inspect_path(payload):
    return f"/service-cases/{payload['case_id']}/referrals"


@pytest.fixture
def case(platform, schemas):  # noqa: F811
    """Create an eligible finding entirely through the existing UC-20 endpoints."""

    client, runtime = platform
    source = source_event(client)
    draft = plan_body(client, source)
    with synthetic_control_population(client, draft, source, selected_outcome="success") as chosen:
        path, _ = approve_plan(client, draft, LEAD, schemas)
        plan = checked(post(client, path + "/samples", {
            "source_event_id": chosen["id"], "selection_reason": "合成選樣", "collection_minutes": 5,
        }, version=2), 201, schemas, "AuditPlanDetail")
    plan = checked(post(client, path + "/workpapers", {
        "title": "合成底稿", "procedure": "核對控制紀錄", "conclusion": "待補佐證",
        "sample_ids": [plan["samples"][0]["id"]],
    }, version=3), 201, schemas, "AuditPlanDetail")
    plan = checked(post(client, path + "/findings", {
        "title": "需補核決佐證", "description": "請提供合成改善紀錄", "severity": "high", "due_on": "2099-01-01",
        "workpaper_id": plan["workpapers"][0]["id"], "responsible_unit": "finance",
        "owner_id": identity(client, OWNER),
    }, version=4), 201, schemas, "AuditPlanDetail")
    return SimpleNamespace(client=client, runtime=runtime, plan=path, finding=plan["findings"][0]["id"], published=plan)


def mounted_routes(case, schemas):
    client = case.client
    assert get(client, "/workspace").json()["service_referral_tenant_id"] == str(SYNTHETIC_TENANT_ID)
    assert "service_referral_tenant_id" not in get(client, "/workspace", "audit-service-owner").json()
    payload, asset = service_event(client)
    info = checked(get(client, inspect_path(payload)), 200, schemas, "AuditServiceCaseInspection")
    candidate, = info["candidates"]
    assert candidate["source_event_id"] == payload["source_event_id"] and candidate["evidence_asset_ids"] == [asset]
    assert client.get(PREFIX + REF).status_code == 401
    assert client.post(PREFIX + REF, headers=auth("internal-auditor"), json=payload).status_code == 428
    assert post(client, REF, {**payload, "reason_code": "forged"}).status_code == 422
    first = checked(post(client, REF, payload, key="receive-one"), 201, schemas, "AuditServiceReferral")
    path = REF + "/" + first["id"]
    assert first["state"] == "pending_triage" and get(client, path).headers["ETag"] == '"1"'
    assert get(client, REF, state="pending_triage", case_id=payload["case_id"]).json()["items"] == [first]
    command = {"plan_id": case.published["id"], "finding_id": case.finding, "materiality_rationale": "合成重大性判定"}
    assert post(client, path + "/accept", command).status_code == 428
    assert post(client, path + "/accept", command, version=2).status_code == 412
    assert post(client, path + "/accept", {**command, "plan_id": str(uuid4())}, version=1).status_code == 404
    accepted = checked(post(client, path + "/accept", command, version=1, key="accept-one"),
                       200, schemas, "AuditServiceReferral")
    assert accepted["finding_status"]["finding_state"] == "open"
    finding_path = f"{case.plan}/findings/{case.finding}/service-referrals"
    assert checked(get(client, finding_path), 200, schemas, "AuditFindingReferralList")["referrals"] == [accepted]
    for key in ("receive-one", "receive-two"):
        replay = post(client, REF, payload, key=key)
        assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == first and get(client, path).json() == accepted
    assert post(client, path + "/reject", {"rejection_reason": "晚到"}, version=2).status_code == 409
    neutral = checked(client.get(status_path(payload), headers=auth("service-agent")),
                      200, schemas, "ServiceAuditReferralStatus")
    assert neutral["items"][0]["state"] == "linked_finding"
    assert not any(value in str(neutral) for value in (*command.values(), asset, "test_reason"))
    assert client.get(status_path(payload), headers=auth("analyst")).status_code == 404
    assert client.get(status_path(payload), headers=auth("internal-auditor")).status_code == 403
    for url in (REF, path, inspect_path(payload), finding_path):
        for role in ("service-agent", "service-supervisor", "audit-service"):
            assert get(client, url, role).status_code == 403
    for url, body in ((REF, payload), (path + "/accept", command), (path + "/reject", {"rejection_reason": "測試"})):
        assert post(client, url, body, "service-agent", version=1).status_code == 403
    assert get(client, path, "outside-tenant").status_code == 404
    assert get(client, REF, "outside-tenant").json()["items"] == []
    assert get(client, inspect_path(payload), "outside-tenant").status_code == 404
    assert post(client, REF, payload, "outside-tenant").status_code == 404
    for target, actor in ((path, "outside-tenant"), (f"{REF}/{uuid4()}", LEAD)):
        for action, body in (("accept", command), ("reject", {"rejection_reason": "測試"})):
            missing = post(client, f"{target}/{action}", body, actor, version=1)
            assert missing.status_code == 404, missing.text
            assert missing.json()["code"] == "AUDIT_SERVICE_REFERRAL_NOT_FOUND"


def failures_and_recovery(platform, monkeypatch):
    client, runtime = platform
    payload, asset = service_event(client, restricted=True)
    info = get(client, inspect_path(payload)).json()
    assert info["candidates"][0]["restricted"] and asset not in str(info) and "test_reason" not in str(info)
    row = checked(post(client, REF, payload, key="restricted-key"), 201, None)
    path = REF + "/" + row["id"]
    source = runtime.service_case_service
    previous = source.get_audit_referral_events

    def timeout(*args, **kwargs):
        raise TimeoutError()

    with monkeypatch.context() as m:
        m.setattr(source, "get_audit_referral_events", timeout)
        unknown = get(client, inspect_path(payload)).json()
        assert unknown["source_status"] == "pending_verification" and unknown["candidates"] is None
        assert unknown["referrals"] == [row] and unknown["no_finding_confirmed"] is False
        assert post(client, REF, payload, key="restricted-key").status_code == 504
    assert source.get_audit_referral_events == previous
    assert get(client, inspect_path(payload)).json()["source_status"] == "available"
    rejection = {"rejection_reason": "合成受限調查文字"}
    rejected = checked(post(client, path + "/reject", rejection, version=1, key="reject-one"), 200, None)
    assert rejected["state"] == "rejected" and len(rejected["history"]) == 2
    assert post(client, path + "/reject", rejection, version=1, key="reject-one").json() == rejected
    assert post(client, path + "/reject", {"rejection_reason": "異動"}, version=1, key="reject-one").status_code == 409
    status = client.get(status_path(payload), headers=auth("service-supervisor")).json()
    assert status["items"][0]["neutral_status"] == "restricted_rejected"
    events = [e for e in runtime.store.outbox() if e.event_type == "audit.service_referral_changed"]
    assert [e.payload["action"] for e in events] == ["receive", "reject"]
    for value in (asset, "合成受限調查文字", "test_reason"):
        assert value not in str([rejected, get(client, REF).json(), status, events])
    authenticate = runtime.authenticator.authenticate
    monkeypatch.setattr(runtime.authenticator, "authenticate", lambda req: replace(authenticate(req), enabled=False))
    assert get(client, path).status_code == 403
    assert post(client, REF, payload, key="restricted-key").status_code == 403
    assert client.get(status_path(payload), headers=auth("service-agent")).status_code == 403


if PATCHED:
    test_mounted_routes = mounted_routes
    test_failures_and_recovery = failures_and_recovery

    def test_notice_consumers():
        from modules.finance_control.domain import ValidationError as FinanceError
        from modules.service_cases.domain import ValidationError as ServiceError, canonical_hash
        from workers.tasks.finance_control.consumer import M14EventConsumer
        from workers.tasks.service_cases.consumer import M13EventConsumer

        for action in ("escalated", "reopened"):
            event = json.loads((ROOT / f"events/examples/support.case_{action}.v1.json").read_text())
            consumers = [(M14EventConsumer, FinanceError)]
            if action == "escalated":
                consumers.append((M13EventConsumer, ServiceError))
            for consumer, error in consumers:
                consumer._validate_envelope(event)
                incomplete = dict(event["payload"])
                del incomplete["restricted"]
                with pytest.raises(error):
                    consumer._validate_envelope(dict(event, payload=incomplete, payload_sha256=canonical_hash(incomplete)))
                if action == "escalated":
                    original = {key: incomplete[key] for key in ("case_id", "target_queue", "due_at")}
                    consumer._validate_envelope(dict(event, payload=original, payload_sha256=canonical_hash(original)))


def mounted_dom(case):
    """Pipe actual component fetches to this fixture's ASGI transport, without a browser server."""
    from unittest.mock import patch

    if not (ROOT / "apps/admin/node_modules/jsdom").is_dir():
        pytest.skip("admin dependencies absent")
    client = case.client
    normal, _ = service_event(client)
    restricted, _ = service_event(client, restricted=True)
    stale, _ = service_event(client)
    script = Path(__file__).with_name("ux5-service-referral-integration.test.mjs")
    with subprocess.Popen(["node", str(script), "--asgi"], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        print(json.dumps([normal, restricted, stale, case.published["id"], case.finding]), file=proc.stdin, flush=True)
        for line in proc.stdout:
            request = json.loads(line)
            headers = {**auth(request["actor"]), **request["headers"]}
            path = request["path"]
            assert path.startswith("/api/v1/")
            if request["fault"] == "race":
                # Another real, committed decision wins before the stale submit.
                assert post(client, path.removeprefix(PREFIX), {"rejection_reason": "另一筆判定"}, version=1).status_code == 200
            if request["fault"] == "timeout":
                with patch.object(case.runtime.service_case_service, "get_audit_referral_events", side_effect=TimeoutError):
                    response = client.get(path, headers=headers)
            else:
                response = client.request(request["method"], path, headers=headers, content=request.get("body"))
            print(json.dumps([response.status_code, dict(response.headers), response.json()]),
                  file=proc.stdin, flush=True)
        assert proc.wait(timeout=30) == 0


if PATCHED:
    test_mounted_dom = mounted_dom
