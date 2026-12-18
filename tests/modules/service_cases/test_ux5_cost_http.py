"""M13 module dispatch only. No public cost route or identity mapping is installed."""
import re
from uuid import uuid4

from modules.service_cases.http import M13Controller
from tests.modules.service_cases.test_ux5_cost_composition import assert_reads, snapshot, work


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
