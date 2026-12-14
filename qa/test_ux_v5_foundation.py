"""Exercise the registered delivery projection with synthetic provider facts."""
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
