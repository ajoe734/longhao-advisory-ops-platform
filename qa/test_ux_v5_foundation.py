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
