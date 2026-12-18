"""M13 module dispatch only. No public cost route or identity mapping is installed."""
from dataclasses import replace
from decimal import Decimal
import re
from uuid import uuid4

from modules.service_cases.http import M13Controller
from modules.service_cases.synthetic_costs import SyntheticFinanceCosts
from tests.modules.service_cases.conftest import CUSTOMER_ID_TWO, OTHER_TENANT, create_case
from tests.modules.service_cases.test_ux5_cost_composition import assert_reads, snapshot, work
from tests.modules.service_cases.test_ux5_service_costs import Contracts, reader, record


def assert_problem(response, status, code):
    assert response.status == response.body["status"] == status
    assert response.body["code"] == code
    assert response.body["retryable"] is (status == 503)
    assert response.headers == {
        "Cache-Control": "private, no-store", "Content-Type": "application/problem+json",
        "X-Correlation-Id": response.body["correlation_id"],
    }
    assert response.body["current_version"] is None
    assert set(response.body) == {
        "type", "title", "status", "detail", "instance", "code", "correlation_id",
        "retryable", "field_errors", "current_version",
    }


def test_controller_reads_registered_costs_and_audits_the_request(work):
    world, service, reader, row = work
    world.service("M13", "finance_costs").register(snapshot(row))
    correlation = str(uuid4())
    response = M13Controller(service).handle(
        "get_service_costs", reader, path={"case_id": row.case_id},
        headers={"X-Correlation-Id": correlation},
    )
    assert response.status == 200, response.body
    assert response.headers == {"X-Correlation-Id": correlation, "Cache-Control": "private, no-store"}
    result = response.body
    assert result["case_id"] == row.case_id and result["status"] == "actual"
    assert result["finance_version"] == 1 and re.fullmatch("[0-9a-f]{64}", result["revision"])
    assert result["total"] == "77.51" and result["currency"] == "TWD"
    item, = result["items"]
    assert item["fulfillment_id"] == row.id and item["version"] == row.version
    assert item["labor"] == "67.5" and item["rate"]["per_minute"] == "2.25"
    assert item["allocations"][0]["share"] == "10.01"
    assert_reads(service, ["succeeded"], 1)
    audit = service.repository.snapshot().audit_events[-1]
    assert (audit.correlation_id, audit.actor_id, audit.aggregate_id) == (correlation, reader.actor_id, row.case_id)


def test_current_and_history_ignore_untrusted_grants_and_hide_other_tenants(work):
    world, service, reader, row = work
    world.service("M13", "finance_costs").register(snapshot(row))
    controller = M13Controller(service)
    path = {"case_id": row.case_id}
    actual = controller.handle("get_service_costs", reader, path=path).body
    member = replace(reader, principal_type="customer", customer_id=actual["customer_id"])
    forged = {"scopes": ["service_cost:read"], "roles": ["service_supervisor"], "tenant_id": reader.tenant_id}
    contexts = [
        (None, 401, "authentication_required"),
        (replace(reader, scopes=frozenset()), 403, "forbidden"),
        (replace(reader, roles=frozenset({"service_agent"})), 403, "forbidden"),
        (member, 403, "forbidden"),
        (replace(reader, principal_type="service"), 403, "forbidden"),
        (replace(reader, tenant_id=OTHER_TENANT), 404, "resource_not_found"),
    ]
    for selector in ({}, {"revision": actual["revision"]}):
        for context, status, code in contexts:
            correlation = str(uuid4())
            headers = {
                "X-Correlation-Id": correlation, "X-Scopes": "service_cost:read",
                "X-Roles": "service_supervisor", "X-Tenant-Id": reader.tenant_id,
            }
            before = service.repository.snapshot()
            problems = []
            for target in (path, {"case_id": str(uuid4())}):
                response = controller.handle(
                    "get_service_costs", context, path=target, body=forged, headers=headers,
                    query={**forged, **selector},
                )
                assert_problem(response, status, code)
                problems.append(response.body)
            assert problems[0] == problems[1]
            for value in (row.id, row.case_id, actual["customer_id"], actual["revision"], actual["total"]):
                assert value not in str(problems[0])
            after = service.repository.snapshot()
            assert after == replace(before, audit_events=after.audit_events)
            audits = after.audit_events[len(before.audit_events):]
            if context is None:
                assert not audits  # Rejected by the controller before any service call.
            else:
                assert len(audits) == 2
                for event in audits:
                    assert (event.result, event.reason_code, event.aggregate_id) == ("rejected", code, None)
                    assert (event.correlation_id, event.tenant_id) == (correlation, context.tenant_id)


def test_unknown_outage_conflict_and_offline_history_keep_distinct_results(work):
    world, service, reader, row = work
    source = world.service("M13", "finance_costs")
    controller = M13Controller(service)

    def read(**query):
        response = controller.handle("get_service_costs", reader, path={"case_id": row.case_id}, query=query)
        assert response.headers["Cache-Control"] == "private, no-store"
        return response

    missing = read()
    assert missing.status == 200 and missing.body["status"] == "unknown"
    assert missing.body["revision"] is missing.body["total"] is None
    assert set(missing.body["gaps"]) == {"incomplete_finance_evidence", "missing_approved_rate"}
    assert_reads(service, ["succeeded"], 0)

    facts = snapshot(row)
    source.register(facts)
    first = read().body
    assert first["total"] == "77.51"
    source.set_offline(True)
    assert_problem(read(), 503, "dependency_unavailable")
    assert read(revision=first["revision"]).body == first
    for invalid in ("", "A" * 64, "0" * 64, [first["revision"]]):
        assert_problem(read(revision=invalid), 404, "resource_not_found")
    source.set_offline(False)
    changed = replace(facts.rates[0], per_minute=Decimal("3"))
    source.register(replace(facts, rates=(changed,)))
    assert_problem(read(), 409, "cost_source_conflict")
    source.register(replace(facts, version=2, rates=(replace(changed, version=2),)))
    current = read().body
    assert current["total"] == "100.01" and current["finance_version"] == 2
    assert current["revision"] != first["revision"]
    assert read(revision=first["revision"]).body == first
    results = ["succeeded", "succeeded", "rejected", "succeeded"] + ["rejected"] * 5 + ["succeeded"] * 2
    assert_reads(service, results, 2)


def test_revision_cannot_select_a_different_case_or_override_the_path(m13, agent, reader):
    service = m13["service"]
    service.service_evidence = Contracts()
    service.finance_costs = SyntheticFinanceCosts(environment="test")
    logged = record(service, agent)
    row = service.repository.snapshot().fulfillments[reader.tenant_id, logged["id"]]
    service.finance_costs.register(snapshot(row))
    other = create_case(service, agent, "other-cost-case", customer_id=CUSTOMER_ID_TWO).data
    controller = M13Controller(service)
    original = {"case_id": row.case_id}
    first = controller.handle("get_service_costs", reader, path=original).body
    before = service.repository.snapshot()
    response = controller.handle(
        "get_service_costs", reader, path={"case_id": other["id"]}, body=original,
        query={**original, "revision": first["revision"]},
    )
    assert_problem(response, 404, "resource_not_found")
    assert response.body["detail"] == "cost revision was not found"
    for path in ({}, {"case_id": "bad-id"}):
        invalid = controller.handle("get_service_costs", reader, path=path, body=original)
        assert_problem(invalid, 422, "validation_failed")
        assert invalid.body["field_errors"][0]["field"] == "case_id"
    after = service.repository.snapshot()
    assert after == replace(before, audit_events=after.audit_events)
    assert_reads(service, ["succeeded", "rejected", "rejected", "rejected"], 1)
