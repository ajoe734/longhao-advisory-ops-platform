"""UX5-PROFILE W01. The proposed GET is mounted only in isolated tests."""
from conftest import NOW
from test_ux5_registration_queue import FIRST, receive
from modules.customer_identity_application.domain import wire_time
from modules.customer_identity_application.http import M01Controller


OPERATION = "list_legendflow_registrations"


def test_controller_exposes_existing_queue_without_command_headers(m01, operator):
    service = m01["service"]
    receive(m01, FIRST, state="unsubmitted")
    latest = receive(m01, FIRST, 2)
    expected = service.list_legendflow_registrations(operator).data
    [row] = expected["items"]
    assert (row["id"], row["event_id"], row["version"]) == (FIRST, latest["event_id"], 2)

    result = M01Controller(service).handle(OPERATION, operator)
    assert result.status == 200, result.body
    assert result.body == expected
    assert result.body["as_of"] == wire_time(NOW)
    assert set(result.headers) == {"X-Correlation-Id"}
