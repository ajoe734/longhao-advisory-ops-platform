"""UC-21-E wire boundaries on the isolated privacy router and real command store."""
from contextlib import ExitStack, contextmanager
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from test_ux5_privacy_http import PATH, http  # noqa: F401
from test_ux5_privacy_requests import catalog  # noqa: F401


RECEIVE = b'{"action":"receive"}'
HEADERS = {"Authorization": "token-owner", "If-Match": '"0"', "Idempotency-Key": "wire:key",
           "Content-Type": "application/json"}


@contextmanager
def no_dispatch(http):
    before = http.effects(), http.s.store.audits(), tuple(http.s.source.calls)
    with ExitStack() as stack:
        spies = [stack.enter_context(patch.object(obj, name, wraps=getattr(obj, name)))
                 for obj, names in ((http.s.core, ("execute", "view", "case_view")),
                                    (http.s.source, ("allowed", "read", "lookup"))) for name in names]
        yield
        for spy in spies:
            spy.assert_not_called()
    assert (http.effects(), http.s.store.audits(), tuple(http.s.source.calls)) == before


def rejected(reply, status=422, code="PRIVACY_INPUT_INVALID"):
    assert reply.status_code == status, reply.text
    assert reply.json() == {"title": code, "status": status}
    assert "etag" not in reply.headers and "idempotency-replayed" not in reply.headers


@pytest.mark.parametrize("name,other", [
    ("If-Match", '"0"'), ("If-Match", '"1"'), ("Idempotency-Key", "wire:key"),
    ("Idempotency-Key", "wire:other"), ("Authorization", "token-owner"),
    ("Authorization", "token-checker"), ("Content-Type", "application/json"),
    ("Content-Type", "text/plain"),
])
def test_duplicate_header_never_selects_one_value(http, name, other):
    headers = [*HEADERS.items(), (name.lower(), other)]
    with no_dispatch(http):
        reply = http.client.post(f"{PATH}/{http.uid}/actions", headers=headers, content=RECEIVE)
        if name == "Authorization":
            rejected(reply, 401, "AUTHENTICATION_REQUIRED")
        elif name == "Content-Type":
            rejected(reply)
        else:
            rejected(reply, 422, "PRIVACY_PRECONDITION_INVALID")


@pytest.mark.parametrize("body", [
    b'{"action":"reply","action":"receive"}',
    br'{"action":"receive","\u0061ction":"receive"}',
])
def test_duplicate_action_including_escaped_names(http, body):
    with no_dispatch(http):
        rejected(http.client.post(f"{PATH}/{http.uid}/actions", headers=HEADERS, content=body))


def test_duplicate_operation_cannot_query_a_real_pending_item(http):
    http.approve()
    http.act("owner", "process")
    work, = http.operations()
    uid = work["operation_id"]
    body = '{"action":"lookup","operation_id":"other","operation_id":"' + uid + '"}'
    headers = {**HEADERS, "If-Match": f'"{http.version()}"'}
    with no_dispatch(http):
        rejected(http.client.post(f"{PATH}/{http.uid}/actions", headers=headers, content=body))
    assert http.lookup(work).json()["status"] == "reply_ready"
    assert http.s.source.calls == [(http.s.tenant, http.uid, UUID(uid))]


def fragmented_post(http, chunks, headers=HEADERS):
    # TestClient normally coalesces the upload. Supply ASGI frames to the same
    # isolated app, leaving Request.stream(), middleware and the router intact.
    async def transport(scope, receive, send):
        async def next_frame():
            chunk = chunks.pop(0)
            if chunk is None:
                return {"type": "http.disconnect"}
            return {"type": "http.request", "body": chunk, "more_body": bool(chunks)}

        await http.client.app(scope, next_frame, send)

    return TestClient(transport).post(f"{PATH}/{http.uid}/actions", headers=headers, content=iter(()))


def test_overflow_stops_before_reading_tail(http):
    chunks = [RECEIVE.ljust(1024), b" ", b"unread"]
    with no_dispatch(http):
        rejected(fragmented_post(http, chunks))
        assert chunks == [b"unread"]


def test_exact_limit_includes_the_last_frame(http):
    # Pad outside the JSON token, keeping the closing brace in the final frame.
    chunks = [RECEIVE[:-1].ljust(1023), b"}"]
    reply = fragmented_post(http, chunks)
    assert not chunks and reply.status_code == 200
    assert reply.json()["version"] == 1


def test_disconnect_with_a_complete_json_prefix_does_not_consume_the_key(http):
    http.approve()
    version = http.version()
    headers = {**HEADERS, "If-Match": f'"{version}"'}
    with no_dispatch(http), pytest.raises(ClientDisconnect):
        fragmented_post(http, [b'{"action":"process"}', None], headers)
    first = http.post("owner", {"action": "process"}, key=headers["Idempotency-Key"], version=version)
    assert first.status_code == 200 and first.headers["idempotency-replayed"] == "false"
    before = http.effects()
    replay = http.post("owner", {"action": "process"}, key=headers["Idempotency-Key"], version=version)
    assert replay.json() == first.json() and replay.headers["idempotency-replayed"] == "true"
    assert http.effects() == before and len(http.operations()) == 1
    assert not http.s.source.calls
