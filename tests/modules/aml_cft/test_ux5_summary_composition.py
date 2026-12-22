"""UX5-AML-DEV-11. The formal CaseSummaryAutomationService against an unwrapped PostgresRepository."""
from __future__ import annotations

from dataclasses import replace
import multiprocessing

import pytest

from modules.aml_cft.automation import CaseSummaryAutomationService, LocalCaseSummaryAssistant
from modules.aml_cft.domain import ActorContext, DependencyUnavailableError, ForbiddenError, ValidationError
from modules.aml_cft.postgres_repository import PostgresRepository
from modules.aml_cft.repository import Scope
from test_ux5_persistence_recovery import APP, Archive, OFFICER, OTHER, REVIEWER, T, _open, pg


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

    # A fresh repository/connection in-process; test_persisted_run_reads_back_in_an_independent_process
    # below additionally proves this across a real separate OS process.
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


def _read_back_in_subprocess(dsn, folder, case_id, run_id, expected):
    """Runs in a spawned child OS process: its own interpreter, its own PostgreSQL connection."""
    repository = PostgresRepository(dsn, Archive(folder))
    scope = Scope(T, "automation", case_id)
    reread = repository.read(lambda state: state.automation_runs[T, run_id], scope=scope)
    assert reread == expected


def test_persisted_run_reads_back_in_an_independent_process(pg):
    case = _open(pg)
    run = CaseSummaryAutomationService(pg.service().repository, LocalCaseSummaryAssistant()).summarize(OFFICER, case)
    assert run.status == "untrusted_draft"
    assert run.draft.restricted_evidence_count >= 1

    ctx = multiprocessing.get_context("spawn")
    child = ctx.Process(target=_read_back_in_subprocess, args=(pg.dsn, pg.folder, case, run.id, run))
    child.start()
    try:
        child.join(45)
    finally:
        if child.is_alive():
            child.kill()
            child.join()
    assert child.exitcode == 0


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


def test_failure_after_a_pending_write_rolls_back_the_whole_unit_of_work(pg):
    # Unlike the assistant failure above (which never reaches flush()), this fault fires
    # only after core.object_asset and aml.automation_run already hold the uncommitted
    # INSERTs from flush(); a real server-side ROLLBACK, not an untouched table, is what
    # must make the post-failure assertions pass.
    case = _open(pg)
    before_case = pg.service().get_aml_case(OFFICER, case).data
    before_assets = pg.db.execute("SELECT count(*) FROM core.object_asset").fetchone()
    before_outbox = pg.db.execute("SELECT count(*) FROM core.outbox").fetchone()
    pg.db.execute("""
        CREATE FUNCTION public.fixture_automation_fault() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'synthetic deferred automation failure'; END $$;
        CREATE CONSTRAINT TRIGGER fixture_automation_commit_fault AFTER INSERT ON aml.automation_run
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
          EXECUTE FUNCTION public.fixture_automation_fault()
    """)
    automation = CaseSummaryAutomationService(pg.service().repository, LocalCaseSummaryAssistant())
    try:
        with pytest.raises(DependencyUnavailableError):
            automation.summarize(OFFICER, case)
        assert pg.db.execute("SELECT count(*) FROM core.object_asset").fetchone() == before_assets
        assert pg.db.execute("SELECT count(*) FROM aml.automation_run").fetchone() == (0,)
        assert pg.db.execute("SELECT count(*) FROM core.outbox").fetchone() == before_outbox
        assert pg.service().get_aml_case(OFFICER, case).data == before_case
    finally:
        pg.db.execute("DROP TRIGGER fixture_automation_commit_fault ON aml.automation_run")
        pg.db.execute("DROP FUNCTION public.fixture_automation_fault()")

    recovered = CaseSummaryAutomationService(pg.service().repository, LocalCaseSummaryAssistant()).summarize(OFFICER, case)
    assert recovered.status == "untrusted_draft"
    assert pg.db.execute("SELECT count(*) FROM aml.automation_run").fetchone() == (1,)
    assert pg.db.execute("SELECT count(*) FROM core.object_asset").fetchone() == (before_assets[0] + 1,)
