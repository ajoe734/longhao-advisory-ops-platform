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
        spies = []
        for obj, names in ((http.s.core, ("execute", "view", "case_view")),
                           (http.s.source, ("allowed", "read", "lookup"))):
            for name in names:
                spies.append(stack.enter_context(patch.object(obj, name, wraps=getattr(obj, name))))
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


@pytest.mark.parametrize("name,value", [
    *[("If-Match", v) for v in (None, "", "*", "0", 'W/"0"', '"00"', '"-1"', '"0" ', '"0", "1"', '"1234567890123456789"')],
    *[("Idempotency-Key", v) for v in (None, "", "x" * 7, "x" * 129, "bad key!", "bad/key!", "wire:key,wire:key")],
])
def test_invalid_preconditions_do_not_read_any_frames(http, name, value):
    headers = {**HEADERS, name: value}
    if value is None:
        del headers[name]
    chunks = [RECEIVE]
    with no_dispatch(http):
        reply = fragmented_post(http, chunks, headers)
        if value is None:
            rejected(reply, 428, "PRIVACY_PRECONDITION_REQUIRED")
        else:
            rejected(reply, 422, "PRIVACY_PRECONDITION_INVALID")
        assert chunks == [RECEIVE]


@pytest.mark.parametrize("key", ["a.1_:-Z9", "x" * 128])
def test_valid_key_and_media_type_boundaries(http, key):
    reply = http.post("owner", {"action": "receive"}, key=key, version=0,
                      headers={"Content-Type": 'Application/JSON; charset="UTF-8"'})
    assert reply.status_code == 200 and reply.headers["etag"] == '"1"'
    http.reject("owner", {"action": "refresh"}, 412, "STALE_AGGREGATE_VERSION", version=10**18 - 1)


@pytest.mark.parametrize("suffix,token", [("", "token-owner"), ("/case", "token-service")])
def test_reads_reject_ambiguous_identity_and_query(http, suffix, token):
    http.act("owner", "receive")
    path = f"{PATH}/{http.uid}{suffix}"
    credentials = [("Authorization", token)]
    with no_dispatch(http):
        rejected(http.client.get(path, headers=credentials * 2), 401, "AUTHENTICATION_REQUIRED")
        rejected(http.client.get(path, headers={"Authorization": token + ",token-owner"}),
                 401, "AUTHENTICATION_REQUIRED")
        rejected(http.client.get(path, headers=[*credentials, ("X-Tenant-Id", "")]), 400, "UNTRUSTED_TENANT_HEADER")
        rejected(http.client.get(path + "?tenant_id=ignored", headers=credentials))


@pytest.mark.parametrize("media", [None, "text/plain", "application/json, text/plain",
                                   "application/json; charset=utf-8, text/plain", "application/json; charset=utf-16"])
def test_only_json_with_unambiguous_encoding(http, media):
    headers = {**HEADERS, "Content-Type": media}
    if media is None:
        del headers["Content-Type"]
    with no_dispatch(http):
        rejected(http.client.post(f"{PATH}/{http.uid}/actions", headers=headers, content=RECEIVE))


def test_no_command_fields_in_query_string(http):
    with no_dispatch(http):
        rejected(http.client.post(f"{PATH}/{http.uid}/actions?action=reply", headers=HEADERS, content=RECEIVE))


@pytest.mark.parametrize("body", [
    b'{"action":"reply","action":"receive"}',
    br'{"action":"receive","\u0061ction":"receive"}',
])
def test_duplicate_action_including_escaped_names(http, body):
    with no_dispatch(http):
        rejected(http.client.post(f"{PATH}/{http.uid}/actions", headers=HEADERS, content=body))


@pytest.mark.parametrize("body", [
    b"", b"{", b"\xff", RECEIVE.decode().encode("utf-16"), b"null", b"[]", RECEIVE + RECEIVE,
    b'{"action":"receive","digest":null}', b'{"action":"receive","allowed_actions":[]}',
    b'{"action":"lookup","operation_id":"invalid"}', br'{"action":"lookup","operation_id":"\ud800"}',
    b'{"action":"lookup","operation_id":"00000000000000000000000000000000"}',
    b'{"action":"lookup","operation_id":123}', b'{"action":"approve","revision":1,"digest":false}',
    b'{"action":"approve","revision":1,"digest":"invalid"}',
])
def test_invalid_input_is_rejected_before_authorization_or_receipts(http, body):
    with no_dispatch(http):
        rejected(http.client.post(f"{PATH}/{http.uid}/actions", headers=HEADERS, content=body))


@pytest.mark.parametrize("prefix", [
    '"revision":0,', '"digest":"other",', '"revision":null,', r'"\u0064igest":null,',
])
def test_approval_cannot_select_the_last_matching_target(http, prefix):
    http.act("owner", "receive")
    http.act("maker", "assess")
    target = http.target()
    body = ('{"action":"approve",' + prefix + f'"revision":{target["revision"]},"digest":"{target["digest"]}"}}')
    headers = {**HEADERS, "If-Match": '"2"', "Authorization": "token-checker"}
    with no_dispatch(http):
        rejected(http.client.post(f"{PATH}/{http.uid}/actions", headers=headers, content=body))
    http.act("checker", "approve", **target)


@pytest.mark.parametrize("revision", [None, True, "1", 1.0, 0, -1, 10**18])
def test_approval_revision_is_a_strict_positive_integer(http, revision):
    with no_dispatch(http):
        rejected(http.post("checker", {"action": "approve", "revision": revision, "digest": "a" * 64}))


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


def test_ambiguous_retry_cannot_read_or_replace_an_existing_lookup_receipt(http):
    http.approve()
    http.act("owner", "process")
    work, = http.operations()
    operation = UUID(work["operation_id"])
    http.s.source.receipts[operation] = TimeoutError()
    body = {"action": "lookup", "operation_id": str(operation)}
    headers = {**HEADERS, "If-Match": f'"{http.version()}"'}
    path = f"{PATH}/{http.uid}/actions"
    original = http.client.post(path, headers=headers, json=body)
    assert original.status_code == 200 and original.headers["idempotency-replayed"] == "false"
    before = http.effects()
    with no_dispatch(http):
        ambiguous = [*headers.items(), ("idempotency-key", "wire:other")]
        rejected(http.client.post(path, headers=ambiguous, json=body), 422, "PRIVACY_PRECONDITION_INVALID")
    replay = http.client.post(path, headers=headers, json=body)
    assert replay.status_code == 200 and replay.json() == original.json()
    assert replay.headers["etag"] == original.headers["etag"] == '"5"'
    assert replay.headers["cache-control"] == original.headers["cache-control"] == "no-store"
    assert replay.headers["idempotency-replayed"] == "true"
    assert http.effects() == before
    assert http.s.source.calls == [(http.s.tenant, http.uid, operation)]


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


@pytest.mark.parametrize("frames", [(RECEIVE.ljust(1024), b" "), (RECEIVE.ljust(1025),)])
def test_overflow_stops_before_reading_tail(http, frames):
    chunks = [*frames, b"unread"]
    with no_dispatch(http):
        rejected(fragmented_post(http, chunks))
        assert chunks == [b"unread"]
    retry = http.client.post(f"{PATH}/{http.uid}/actions", headers=HEADERS, content=RECEIVE.ljust(1024))
    assert retry.status_code == 200 and retry.headers["idempotency-replayed"] == "false"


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
