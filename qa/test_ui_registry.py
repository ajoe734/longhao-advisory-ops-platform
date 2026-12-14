from __future__ import annotations

import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_admin_registry_covers_all_contracted_screens_once():
    screens = json.loads((ROOT / "apps/admin/src/registry.json").read_text(encoding="utf-8"))
    legacy = [screen for screen in screens if screen["id"].startswith("UI-")]
    ux_v4 = [screen for screen in screens if screen["id"].startswith("UX4-")]
    assert [screen["id"] for screen in legacy] == [f"UI-{number:02d}" for number in range(1, 35)]
    assert all(re.fullmatch(r"UX4-[0-9]{2}", screen["id"]) for screen in ux_v4)
    assert any(screen["id"] == "UX4-02" and screen["path"] == "/catalog" for screen in ux_v4)
    assert any(screen["id"] == "UX4-17" and screen["path"] == "/compliance" for screen in ux_v4)
    assert len(legacy) + len(ux_v4) == len(screens)
    assert len({screen["id"] for screen in screens}) == len(screens)
    assert len({screen["path"] for screen in screens}) == len(screens)
    assert {screen["moduleId"] for screen in screens} == {
        "M01", "M02", "M03", "M04", "M05", "M06", "M07",
        "M08", "M09", "M10", "M11", "M12", "M13", "M14", "SHARED",
    }
    assert all(screen["path"].startswith("/") for screen in screens)


def test_admin_dependencies_are_exactly_pinned():
    package = json.loads((ROOT / "apps/admin/package.json").read_text(encoding="utf-8"))
    versions = {**package["dependencies"], **package["devDependencies"]}
    assert versions
    assert all(version[0].isdigit() and " " not in version for version in versions.values())


def test_admin_css_uses_the_published_design_tokens():
    tokens = json.loads((ROOT / "design/tokens.json").read_text(encoding="utf-8"))
    css = (ROOT / "apps/admin/src/styles.css").read_text(encoding="utf-8")
    variables = dict(re.findall(r"--color-([a-z]+):\s*(#[0-9A-Fa-f]{6})", css))
    assert {key: value.upper() for key, value in variables.items()} == {
        key: value.upper() for key, value in tokens["colors"].items()
    }
    assert f'--focus-color: {tokens["focus_ring"]["color"]}' in css
    assert f'--focus-width: {tokens["focus_ring"]["width_px"]}px' in css


def test_ux4_gap_admin_read_adapters_use_published_collection_endpoints():
    """The replacement screens must use real collection reads, not a pasted-id gap notice."""
    m01_api = (ROOT / "apps/admin/src/features/customer_identity_application/api.ts").read_text(encoding="utf-8")
    m07_api = (ROOT / "apps/admin/src/features/report_signature/api.ts").read_text(encoding="utf-8")
    m11_api = (ROOT / "apps/admin/src/features/ownership_pool/api.ts").read_text(encoding="utf-8")
    m13_api = (ROOT / "apps/admin/src/features/service_cases/api.ts").read_text(encoding="utf-8")
    m14_api = (ROOT / "apps/admin/src/features/finance_control/api.ts").read_text(encoding="utf-8")

    assert 'listApplications' in m01_api and '"/applications"' in m01_api
    assert 'getReport' in m07_api and 'listReportVersions' in m07_api
    assert '"/ownership/company-pool-policies/current"' in m11_api
    assert '}/interactions`' in m13_api and '}/responses`' in m13_api
    for endpoint in ("/finance/refunds", "/finance/revenue-runs", "/finance/accounting-exports", "/finance/period-closes"):
        assert f'"{endpoint}"' in m14_api


def test_ux4_gap_admin_screens_keep_deep_links_and_authorization_states():
    onboarding = (ROOT / "apps/admin/src/screens/onboarding.tsx").read_text(encoding="utf-8")
    research = (ROOT / "apps/admin/src/screens/research.tsx").read_text(encoding="utf-8")
    operations = (ROOT / "apps/admin/src/screens/operations.tsx").read_text(encoding="utf-8")
    queue = (ROOT / "apps/admin/src/features/customer_identity_application/ApplicationQueue.tsx").read_text(encoding="utf-8")
    finance = (ROOT / "apps/admin/src/features/finance_control/FinanceReadLists.tsx").read_text(encoding="utf-8")

    for source in (onboarding, research, operations):
        assert "ApiGap" not in source
    assert 'navigate(`/applications/${id}`)' in onboarding
    assert 'navigate(`/suitability/assessments/${assessment.id}`)' in onboarding
    assert 'navigate(`/report-versions/${versionId}/sign`)' in research
    assert 'navigate(`/finance/refunds/${refundId}`)' in operations
    for state in ('state.kind === "loading"', 'state.kind === "empty"', 'state.kind === "denied"'):
        assert state in queue
    assert 'state.kind === "denied"' in finance
    assert 'state.kind === "empty"' in finance


def test_ux4_gap_admin_support_timeline_uses_server_filtered_sent_responses():
    screen = (ROOT / "apps/admin/src/screens/operations.tsx").read_text(encoding="utf-8")
    detail = (ROOT / "apps/admin/src/features/service_cases/CaseDetail.tsx").read_text(encoding="utf-8")
    timeline_types = (ROOT / "apps/admin/src/features/service_cases/types.ts").read_text(encoding="utf-8")

    assert "api.listCaseInteractions(id, { limit: 50, cursor: interactionPagination.cursor, asOf: interactionPagination.asOf })" in screen
    assert "api.listCaseResponses(id, { limit: 50, cursor: responsePagination.cursor, asOf: responsePagination.asOf })" in screen
    assert "已送出" in detail and "entry.response.sent_at" in detail
    assert "Customer-safe interaction projections omit internal" in timeline_types


def test_ux4_gap_admin_returned_flow_repairs_keep_real_status_pagination_and_report_link():
    """Regression coverage for the returned candidate's three concrete UI failures."""
    onboarding = (ROOT / "apps/admin/src/screens/onboarding.tsx").read_text(encoding="utf-8")
    application_queue = (ROOT / "apps/admin/src/features/customer_identity_application/ApplicationQueue.tsx").read_text(encoding="utf-8")
    acceptance = (ROOT / "apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx").read_text(encoding="utf-8")
    review_workspace = (ROOT / "apps/admin/src/features/agora_review/ReviewCaseWorkspace.tsx").read_text(encoding="utf-8")
    research = (ROOT / "apps/admin/src/screens/research.tsx").read_text(encoding="utf-8")

    # The M01 read projection's accepted timestamp controls the completed case status;
    # it must not be replaced by the former unconditional "no acceptance" message.
    assert "result.value.company_accepted_at" in onboarding
    assert "companyAcceptedAt: application.company_accepted_at" in onboarding
    assert "companyAcceptedAt: string | null" in acceptance
    assert "公司已承接" in acceptance
    assert "尚無公司承諾紀錄" not in onboarding

    # Retain each opaque server cursor so the operator can open page two and return.
    assert "cursorTrail" in onboarding
    assert "api.listApplications({ limit: 50, cursor })" in onboarding
    assert "onNextPage" in application_queue and "page.next_cursor" in application_queue
    assert "onPreviousPage" in application_queue

    # A linked M06 case opens the actual M07 version deep link rather than asking for an ID.
    assert "current_report_version_id" in review_workspace
    assert "onOpenReportVersion" in review_workspace
    assert "navigate(`/report-versions/${reportVersionId}/sign`)" in research


def test_ux4_gap_admin_cursor_collections_can_open_page_two_and_return_to_page_one():
    """All repaired collection reads retain the opaque API cursor; M13/M14 retain as_of too."""
    common = (ROOT / "apps/admin/src/screens/common.tsx").read_text(encoding="utf-8")
    research = (ROOT / "apps/admin/src/screens/research.tsx").read_text(encoding="utf-8")
    report_workbench = (ROOT / "apps/admin/src/features/report_signature/ReportWorkbench.tsx").read_text(encoding="utf-8")
    operations = (ROOT / "apps/admin/src/screens/operations.tsx").read_text(encoding="utf-8")
    case_detail = (ROOT / "apps/admin/src/features/service_cases/CaseDetail.tsx").read_text(encoding="utf-8")
    finance = (ROOT / "apps/admin/src/features/finance_control/FinanceReadLists.tsx").read_text(encoding="utf-8")

    assert "export function useCursorPagination()" in common
    assert "previous: () => setCursorTrail" in common
    assert "snapshotAsOf" in common
    assert "const versionPagination = useCursorPagination()" in research
    assert "api.listReportVersions(id, { limit: 50, cursor: versionPagination.cursor })" in research
    assert "onNextPage={versionPagination.next}" in research
    assert "onPreviousPage={versionPagination.canGoPrevious ? versionPagination.previous : null}" in research
    assert "model.version_page.next_cursor && onNextPage(model.version_page.next_cursor)" in report_workbench

    assert "const interactionPagination = useCursorPagination()" in operations
    assert "const responsePagination = useCursorPagination()" in operations
    assert "cursor: interactionPagination.cursor, asOf: interactionPagination.asOf" in operations
    assert "cursor: responsePagination.cursor, asOf: responsePagination.asOf" in operations
    assert case_detail.count("<TimelinePager") == 2
    assert "onNextPage(page.next_cursor, page.as_of)" in case_detail

    for name in ("refundPagination", "revenuePagination", "exportPagination", "closePagination"):
        assert f"const {name} = useCursorPagination()" in operations
        assert f"cursor: {name}.cursor, asOf: {name}.asOf" in operations
    assert finance.count("<CursorPager") == 4
    assert "onNextPage(page.next_cursor, page.as_of)" in finance


def test_v5_shell_tokens_and_deep_link_groups():
    tokens = json.loads((ROOT / "design/tokens.json").read_text(encoding="utf-8"))
    css = (ROOT / "apps/admin/src/styles.css").read_text(encoding="utf-8")
    variables = dict(re.findall(r"--([a-z0-9-]+):\s*([^;]+);", css))
    for category in ("palette", "spacing", "radius", "layout", "shadow"):
        for key, value in tokens[category].items():
            assert variables[key] == value
    registry = json.loads((ROOT / "apps/admin/src/registry.json").read_text(encoding="utf-8"))
    platform = (ROOT / "apps/admin/src/platform.ts").read_text(encoding="utf-8")
    mapping = dict(re.findall(r'"((?:UI|UX4)-\d+)": "(\w+)"', platform))
    assert set(mapping) == {row["id"] for row in registry}
    groups = {row["path"]: mapping[row["id"]] for row in registry}
    assert groups["/finance/refunds"] == groups["/finance/refunds/:id"] == "finance"
    assert groups["/aml/cases/:id"] == groups["/compliance"] == "aml"
    assert groups["/catalog"] == "portfolio"
    assert groups["/audit/evidence"] == "audit"
