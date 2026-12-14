"""Verify shell projections and the source contracts consumed by the built App."""
from urllib.parse import parse_qs, urlsplit

from qa.test_ux_v4_catalog import catalog_snapshot, client as catalog_client, ingest, review
from qa.test_ux_v4_finance import platform as finance_platform, refund_body
from longhao_platform.work_items import DEFAULT_SOURCES


def test_waiting_delivery_keeps_request_and_never_invents_a_query_time():
    source = DEFAULT_SOURCES["M09"]
    row = {"id": "synthetic-request", "tenant_id": "synthetic", "state": "queued",
           "updated_at": "2026-12-12T00:00:00Z", "provider_message_ref": None}
    item, = source.project({"items": [row]})
    assert item.correlation_reference == row["id"]
    assert item.status == "waiting_external"
    assert item.public_view().get("last_query_at") is None
    assert item.open_path == "/deliveries?delivery=synthetic-request"


def test_assignee_projection_distinguishes_owner_from_unassigned_label():
    source = DEFAULT_SOURCES["M13"]
    record = {"id": "case", "tenant_id": "synthetic", "assignee_id": "owner"}
    item, = source.project({"items": [record]})
    assert item.public_view("owner")["assigned_to_other"] is False
    other = item.public_view("viewer")
    assert other["assigned_to_other"] is True and other["assignee"] == "owner"
    assert "assigned_actor_id" not in other and "tenant_id" not in other
    record.pop("assignee_id")
    unassigned, = source.project({"items": [record]})
    assert "assigned_to_other" not in unassigned.public_view("viewer")


def test_staff_home_and_authoritative_read_boundaries():
    from fastapi.testclient import TestClient
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

    with TestClient(create_app(PlatformRuntime.bootstrap())) as client:
        def status(actor, path):
            headers = {"Authorization": PERSONAS_BY_KEY[actor].authorization}
            return client.get("/api/v1/" + path, headers=headers).status_code

        for actor, source in [
            ("product-operator", "catalog/portfolios"), ("hr-supervisor", "people/staff"),
            ("audit-finance-owner", "audit/workspace"), ("compliance-supervisor", "catalog/portfolios"),
            ("marketing", "compliance/materials"), ("analyst", "research-candidates"),
        ]:
            assert status(actor, source) == 200
            assert status(actor, "work-items") == 200, actor
            assert status(actor, "aml/cases") == 403
        assert status("analyst", "catalog/portfolios") == 403
        assert status("member-a", "work-items") == 403


def test_reconciliation_projection_keeps_each_source_id():
    rows = [{"id": key, "tenant_id": "synthetic"} for key in ("first", "next")]
    items = DEFAULT_SOURCES["M14"].project({"items": rows})
    assert [item.open_path for item in items] == [
        "/finance/reconciliation?item=first", "/finance/reconciliation?item=next",
    ]


def test_checker_opens_the_projected_source_and_only_gets_human_approval(finance_platform):
    demo, seed = finance_platform

    def read(path):
        return demo.call("finance-checker", "GET", path).body

    rows = [row for row in read("/work-items")["items"] if row["work_item_id"].startswith("finance-reconciliation:")]
    assert rows
    for row in rows:
        route = urlsplit(row["open_path"])
        assert route.path == "/finance/reconciliation"
        item_id, = parse_qs(route.query)["item"]
        assert row["work_item_id"] == "finance-reconciliation:" + item_id
        source = read(f"/finance/reconciliation-items/{item_id}/source")
        assert source["item"]["id"] == item_id

    entry = seed["customers"][0]
    trace = read(f"/finance/payments/{entry['payment_id']}/trace")
    body = refund_body(demo, entry, 90, recognition=trace["recognitions"][0]["recognition_id"], earned=90)
    preview = demo.call("finance-operator", "POST", "/finance/refunds/preview", body).body
    refund = demo.call("finance-operator", "POST", "/finance/refunds",
                       {**body, "preview_sha256": preview["preview_sha256"]}).body
    path = f"/finance/refunds/{refund['id']}/impact"
    impact = read(path)
    assert impact["refund"]["allowed_actions"] == ["approve_refund"]
    assert impact["source"]["payment_id"] == impact["refund"]["original_payment_id"] == entry["payment_id"]
    assert demo.call("finance-operator", "GET", path).body["refund"]["allowed_actions"] == []


def test_catalog_stale_request_changes_is_still_permitted_after_product_review(catalog_client):
    snapshot = catalog_snapshot("00000000-0000-0000-0000-000000000501", source_version=1)
    record_id = ingest(catalog_client, snapshot, "catalog-v1").json()["id"]

    def current():
        return catalog_client.get(f"/api/v1/catalog/portfolios/{record_id}", headers={
            "Authorization": "Bearer synthetic-research-supervisor",
        }).json()

    before = current()
    assert before["version"] == 1 and "request_changes" in before["allowed_actions"]
    assert review(catalog_client, record_id, 1, "product-operator", "product_verified", "product-v1").status_code == 200
    assert review(catalog_client, record_id, 1, "research-supervisor", "request_changes", "stale").status_code == 412
    now = current()
    assert now["version"] == 2 and "request_changes" in now["allowed_actions"]
    assert review(catalog_client, record_id, 2, "research-supervisor", "request_changes", "fresh").status_code == 200
