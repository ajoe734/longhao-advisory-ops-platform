"""UX5-AML-DEV-11. The formal CaseSummaryAutomationService against an unwrapped PostgresRepository."""
from __future__ import annotations

from dataclasses import replace

import pytest

from modules.aml_cft.automation import CaseSummaryAutomationService, LocalCaseSummaryAssistant
from modules.aml_cft.domain import ActorContext, ForbiddenError, ValidationError
from modules.aml_cft.repository import Scope
from test_ux5_persistence_recovery import APP, OFFICER, OTHER, REVIEWER, T, _open, pg


NONEXISTENT_CASE = "99999999-0000-0000-0000-000000000099"


class FailingAssistant:
    """Authorized but synthetically broken draft generator, for rollback evidence."""

    is_fake = True
    model_version = "fixture-failing-v1"
    prompt_version = "fixture-failing-v1"
    ruleset_version = "fixture-failing-v1"

    def summarize(self, case_id, restricted_evidence_ids):
        raise RuntimeError("synthetic assistant failure")


def test_formal_service_persists_and_reads_back_across_repository_instances(pg):
    case = _open(pg)
    before_case = pg.service().get_aml_case(OFFICER, case).data
    before_filing = pg.service().get_aml_filing(OFFICER, case).data["revisions"]
    before_clearance = pg.service().get_business_clearance(
        replace(REVIEWER, roles=frozenset({"company_acceptor"})), APP
    ).data["decision"]

    # The real atomic path: no Scoped wrapper, no partial binding, no in-memory fallback.
    writer_repository = pg.service().repository
    run = CaseSummaryAutomationService(writer_repository, LocalCaseSummaryAssistant()).summarize(OFFICER, case)
    assert run.status == "untrusted_draft"
    assert run.draft.restricted_evidence_count >= 1

    # A fresh repository/connection (a distinct process would open exactly this) reads the same draft back.
    reader_repository = pg.service().repository
    scope = Scope(T, "automation", case)
    reread = reader_repository.read(lambda state: state.automation_runs[T, run.id], scope=scope)
    assert reread == run
    assert pg.db.execute("SELECT status FROM aml.automation_run").fetchone() == ("untrusted_draft",)

    after_case = pg.service().get_aml_case(OFFICER, case).data
    after_filing = pg.service().get_aml_filing(OFFICER, case).data["revisions"]
    after_clearance = pg.service().get_business_clearance(
        replace(REVIEWER, roles=frozenset({"company_acceptor"})), APP
    ).data["decision"]
    assert after_case == before_case
    assert after_filing == before_filing == []
    assert after_clearance == before_clearance


def test_unauthorized_role_cannot_produce_a_summary_or_persist_anything(pg):
    case = _open(pg)
    sales = ActorContext(T, "20000000-0000-0000-0000-000000000009", frozenset({"sales"}), principal_type="staff")
    automation = CaseSummaryAutomationService(pg.service().repository, LocalCaseSummaryAssistant())
    with pytest.raises(ForbiddenError):
        automation.summarize(sales, case)

    unscoped_service = ActorContext(
        T, "20000000-0000-0000-0000-000000000007", frozenset(), principal_type="service",
    )
    with pytest.raises(ForbiddenError):
        automation.summarize(unscoped_service, case)

    assert pg.db.execute("SELECT count(*) FROM aml.automation_run").fetchone() == (0,)
    assert pg.service().get_aml_case(OFFICER, case).data["state"] == "open"


def test_cross_tenant_context_cannot_summarize_another_tenants_case(pg):
    case = _open(pg)
    cross_tenant_officer = replace(OFFICER, tenant_id=OTHER)
    automation = CaseSummaryAutomationService(pg.service().repository, LocalCaseSummaryAssistant())
    with pytest.raises(ValidationError) as denial:
        automation.summarize(cross_tenant_officer, case)
    assert denial.value.code == "aml_case_not_found"

    assert pg.db.execute("SELECT count(*) FROM aml.automation_run").fetchone() == (0,)
    assert pg.service().get_aml_case(OFFICER, case).data["state"] == "open"


def test_case_not_found_raises_validation_error_and_persists_nothing(pg):
    _open(pg)  # an unrelated case exists, to prove lookup is by id, not merely "no case yet"
    automation = CaseSummaryAutomationService(pg.service().repository, LocalCaseSummaryAssistant())
    with pytest.raises(ValidationError) as denial:
        automation.summarize(OFFICER, NONEXISTENT_CASE)
    assert denial.value.code == "aml_case_not_found"
    assert pg.db.execute("SELECT count(*) FROM aml.automation_run").fetchone() == (0,)


def test_assistant_failure_rolls_back_without_a_partial_automation_run(pg):
    case = _open(pg)
    before_case = pg.service().get_aml_case(OFFICER, case).data
    failing = CaseSummaryAutomationService(pg.service().repository, FailingAssistant())
    with pytest.raises(RuntimeError, match="synthetic assistant failure"):
        failing.summarize(OFFICER, case)
    assert pg.db.execute("SELECT count(*) FROM aml.automation_run").fetchone() == (0,)
    assert pg.service().get_aml_case(OFFICER, case).data == before_case

    recovered = CaseSummaryAutomationService(pg.service().repository, LocalCaseSummaryAssistant()).summarize(OFFICER, case)
    assert recovered.status == "untrusted_draft"
    assert pg.db.execute("SELECT count(*) FROM aml.automation_run").fetchone() == (1,)
