"""Exercise #97's Workbench entrypoint without opening any socket."""
from decimal import Decimal
import runpy
import sys
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient
import pytest

from longhao_platform.synthetic_seed import Seeder
from longhao_platform.synthetic_world import existing_world
from qa.test_ux_v4_recovery import act, get, signature_list
from inspect_receipt import check_scenarios
from scenario_fixture import prepare


@pytest.fixture(scope="module")
def desktop():
    script = "apps/admin/tests/serve-workbench.py"
    with patch.dict("os.environ", LONGHAO_ENV="test", LONGHAO_DECISION_SQLITE_PATH=":memory:",
                    LONGHAO_SYNTHETIC_PROVIDERS="true"), patch.object(sys, "argv", [script, "0"]):
        with patch("uvicorn.run") as listen:
            runpy.run_path(script, run_name="__main__")
        app, = listen.call_args.args
        plan = prepare(app)
        check_scenarios(plan)
        with TestClient(app) as client:
            yield Seeder(client, existing_world(app.state.runtime)), plan


def test_workbench_survives_extra_seeds(desktop):
    s, _ = desktop
    work = s.call("service-agent", "GET", "/work-items").body["items"]
    assert sum(row["status"] == "completed" and "合成瀏覽器驗收案件 " in str(row) for row in work) == 12
    item, = s.call("delivery-operator", "GET", "/work-items").body["items"]
    assert item["status"] == "unknown_external_result" and item["safe_recovery"] == "查詢原交付"
    s.call("member-a", "GET", "/work-items", expect=(403,))


def test_revocation_after_lookup(desktop):
    s, plan = desktop
    client, actor = s.client, "compliance-reviewer"
    uid = plan["X6"]["signature"]
    version = "/report-versions/" + plan["X6"]["version"]
    s.call("analyst-signer", "GET", version, expect=(404,))
    s.call(actor, "GET", version)
    item, = signature_list(client, uid, actor)
    assert item["state"] == "unknown"
    pending = get(client, "signature", uid, actor)
    assert pending.json()["related_id"] == plan["X6"]["version"]
    assert "query_original" in pending.json()["allowed_actions"]
    provider = s.service("M07", "signature_provider")
    runtime = client.app.state.runtime
    tenant, resource = UUID(s.world.tenant_id), UUID(uid)

    def committed():
        return (runtime.store.aggregate(tenant, "provider_recovery", resource),
                [row for row in runtime.store.outbox(tenant) if row.aggregate_id == resource],
                s.world.modules["M07"].repository.snapshot().signatures)

    prior = committed()
    assert prior[0] and prior[1]
    assert get(client, "signature", uid, "member-a").status_code == 403
    with patch.object(provider, "lookup", wraps=provider.lookup) as lookup:
        assert act(client, "signature", pending, "analyst-reviewer").status_code == 403
        lookup.assert_not_called()
        for _ in range(2):
            denied = act(client, "signature", pending, actor, key="x6-replay")
            assert denied.status_code == 404 and uid not in denied.text and "last_lookup" not in denied.text
        lookup.assert_called_once_with(pending.json()["provider_ref"])
    assert committed() == prior
    assert signature_list(client, uid, actor) == []
    assert get(client, "signature", uid, actor).status_code == 404
    s.call(actor, "GET", version, expect=(404,))
    assert get(client, "signature", uid, "analyst-reviewer").json()["timeline"] == pending.json()["timeline"]
    kpi = "/analytics/metrics/unknown_resolution_time/records"
    s.call(actor, "GET", kpi, expect=(403,))
    assert uid in {r["id"] for r in s.call("analyst-reviewer", "GET", kpi).body["records"]}


def test_taipei_periods_and_recognition(desktop):
    s, plan = desktop
    data = plan["midnight"]
    first, second, end = data["dates"]

    def ledger(a, b):
        return s.call("finance-operator", "GET", "/analytics/service-economics?mode=module_data"
                      f"&period_start={a}&period_end={b}").body

    payments = data["payments"]
    for start, stop, expected, total in ((first, second, payments[:1], "1200"),
                                          (second, end, payments[1:], "108000"),
                                          (first, end, payments, "109200")):
        book = ledger(start, stop)
        assert book["consolidated"]["collected"] == total
        rows = [row["source"] for row in book["entries"] if row["kind"] == "collected"]
        assert sorted((r["id"], r["at"]) for r in rows) == sorted((p["id"], p["at"]) for p in expected)
    assert payments[0]["at"] == first + "T15:59:59Z"
    assert payments[1]["at"] == payments[2]["at"] == first + "T16:00:00Z"
    assert book["contribution"] is None
    assert sum(Decimal(a["source_cost"]) for a in book["allocations"]) == Decimal("900.01")
    for run, count, total in zip(data["trials"] + [{"id": data["approved"]}], (1, 2, 3, 3),
                                 ("1142.86", "35428.57", "104000", "104000"), strict=True):
        path = "/finance/revenue-runs/" + run["id"]
        row = s.call("finance-operator", "GET", path).body
        assert row["tenant_id"] == s.world.tenant_id
        assert row["entry_count"] == count and row["recognized_untaxed_total"]["amount"] == total
        assert row["state"] == ("calculated" if "cutoff" in run else "posted")
        s.call("member-a", "GET", path, expect=(403,))
