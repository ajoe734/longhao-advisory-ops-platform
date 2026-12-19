"""UC-21-D request contract on DEV-10's isolated TestClient and DEV-9's real core."""
import json
from contextlib import ExitStack, contextmanager
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from modules.recovery.security_incident import COMMAND
from test_ux5_security_incident import catalog  # noqa: F401
from test_ux5_security_incident_http import http  # noqa: F401


HEADERS = {"Authorization": "owner", "If-Match": '"4"', "Idempotency-Key": "wire:original"}
JSON_HEADERS = {**HEADERS, "Content-Type": "application/json"}


@pytest.fixture
def approved(http):
    http.case.approve()
    http.case.grant(http.case.owner, "notice")
    return http


def lookup_body(http):
    return json.dumps({"action": "lookup", "operation_id": http.operation}).encode()


@contextmanager
def no_dispatch(http):
    case = http.case
    before = case.read_snapshot()
    with ExitStack() as stack:
        spies = []
        for target, methods in ((case.core, ("view", "investigation", "approved_notice", "execute")),
                                (case.source, ("allowed", "impact", "evidence", "lookup"))):
            for method in methods:
                spies.append(stack.enter_context(patch.object(target, method, wraps=getattr(target, method))))
        yield
        for spy in spies:
            spy.assert_not_called()
    assert case.read_snapshot() == before
    assert case.source.external_calls == []


def rejected(response):
    assert response.status_code == 422, response.status_code
    assert response.json()["title"] == "INCIDENT_INPUT_INVALID"
    assert "etag" not in response.headers and "idempotency-replayed" not in response.headers
    assert "wire-private" not in response.text


@pytest.mark.parametrize("suffix", ["", "/investigation", "/notices/{operation}", "/actions"])
@pytest.mark.parametrize("query", ["?ignored=wire-private", "?action=lookup&action=", "?%74enant_id", "?&&"])
def test_no_query_on_any_route(approved, suffix, query):
    http = approved
    path = http.path + suffix.format(operation=http.operation) + query
    with no_dispatch(http):
        if suffix == "/actions":
            response = http.client.post(path, headers=JSON_HEADERS, content=lookup_body(http))
        else:
            response = http.client.get(path, headers={"Authorization": "owner"})
        rejected(response)


@pytest.mark.parametrize("types", [
    (), ("",), ("text/plain",), ("application/problem+json",), ("application/jsonp",),
    ("application/json", "application/json"), ("application/json", "text/plain"),
    ("text/plain", "application/json"), ("application/json, application/json",),
    ("application/json; charset=utf-16",), ("application/json; charset=utf8",),
    ("application/json; charset=utf-8; charset=utf-8",),
    ("application/json; charset=utf-8; charset=iso-8859-1",),
    ("application/json; profile=wire-private",), ("application/json; charset=utf-8; other=x",),
    ("application/json;",), ("application/json; charset=",), ('application/json; charset="utf-8',),
])
def test_invalid_media_cannot_observe_an_original(approved, types):
    headers = [*HEADERS.items(), *(("Content-Type", value) for value in types)]
    with no_dispatch(approved):
        rejected(approved.client.post(approved.path + "/actions", headers=headers, content=lookup_body(approved)))


def fragmented_post(http, frames, headers=JSON_HEADERS, query=""):
    # TestClient coalesces upload chunks. Feed only the ASGI request frames here.
    async def transport(scope, receive, send):
        async def next_frame():
            return {"type": "http.request", "body": frames.pop(0), "more_body": bool(frames)}

        await http.client.app(scope, next_frame, send)

    return TestClient(transport).post(http.path + "/actions" + query, headers=headers, content=iter(()))


@pytest.mark.parametrize("headers,query,status", [
    ({}, "?action=lookup", 401), ({**HEADERS, "X-Tenant-Id": "wire-private"}, "?a", 400),
    ({"Authorization": "owner"}, "", 428), ({**HEADERS, "If-Match": "4"}, "", 422),
    (HEADERS, "", 422), ({**HEADERS, "Content-Type": "text/plain"}, "", 422),
    (JSON_HEADERS, "?action=lookup", 422),
])
def test_reject_before_body_read(approved, headers, query, status):
    body = lookup_body(approved)
    frames = [body]
    with no_dispatch(approved):
        response = fragmented_post(approved, frames, headers, query)
        assert response.status_code == status
        assert frames == [body]


@pytest.mark.parametrize("body", [
    b"", b"{", b"\xff", b"null", b"[]", b"[" * 1024,
    b'{"action":"send","action":"contain"}', br'{"action":"contain","\u0061ction":"contain"}',
    b'{"action":"contain","digest":null}', b'{"action":"contain"}{}',
    '{"action":"contain"}'.encode("utf-16"),
])
def test_explicit_json_still_checks_bytes_and_shape(http, body):
    # DEV-10's malformed raw-body cases omit Content-Type and now fail at the header.
    http.case.act("assess")
    http.case.stage("contain", "contained")
    with no_dispatch(http):
        rejected(http.client.post(http.path + "/actions", headers={**JSON_HEADERS, "If-Match": '"1"'}, content=body))


@pytest.mark.parametrize("multiple_frames", [False, True])
def test_overflow_stops_at_1025_without_consuming_key(approved, multiple_frames):
    body = lookup_body(approved)
    frames = [body.ljust(1024), b" "] if multiple_frames else [body.ljust(1025)]
    frames.append(b"unread")
    with no_dispatch(approved):
        rejected(fragmented_post(approved, frames))
        assert frames == [b"unread"]
    retry = approved.client.post(approved.path + "/actions", headers=JSON_HEADERS, content=body)
    assert retry.status_code == 200 and retry.headers["idempotency-replayed"] == "false"
    assert len(approved.case.source.lookups) == 1


@pytest.mark.parametrize("media", [
    "application/json", "application/json;charset=utf-8", 'Application/JSON; CHARSET="UTF-8"',
    ' \tAPPLICATION/JSON \t;\t Charset \t= \t"uTf-8"\t ',
])
def test_exact_limit_commits_one_unknown_observation(approved, media):
    case = approved.case
    operation = UUID(approved.operation)
    case.source.receipts[operation] = TimeoutError()
    _, receipts, audits, events, _, lookups = case.read_snapshot()
    frames = [lookup_body(approved)[:-1].ljust(1023), b"}"]
    with patch.object(case.core, "execute", wraps=case.core.execute) as execute:
        reply = fragmented_post(approved, frames, {**HEADERS, "Content-Type": media})
        execute.assert_called_once()
    assert not frames and reply.status_code == 200
    assert reply.json() == {"action": "lookup", "incident_id": str(case.uid), "version": 5}
    assert reply.headers["etag"] == '"5"' and reply.headers["idempotency-replayed"] == "false"
    assert case.row().version == len(case.history()) == 5
    assert case.history()[-1]["outcome"] == approved.read()["notification"] == "unknown"
    key = (case.tenant, case.owner.actor_id, COMMAND, HEADERS["Idempotency-Key"])
    receipt = case.store._receipts[key]
    assert key not in receipts and case.store._receipts == {**receipts, key: receipt}
    assert case.store.audits()[:-1] == audits and case.store.outbox()[:-1] == events
    audit, event = case.store.audits()[-1], case.store.outbox()[-1]
    assert audit.outcome == "success" and audit.correlation_id == event.correlation_id
    assert receipt.result.version == event.aggregate_version == 5
    assert receipt.result.event_ids == (event.event_id,)
    assert receipt.result.response == event.payload == {"action": "lookup"}
    assert case.source.lookups == [*lookups, (case.tenant, case.uid, operation)]


def test_query_free_reads_recheck_each_grant(approved):
    case = approved.case
    for suffix, grant in (("", "view"), ("/investigation", "investigation"),
                          (f"/notices/{approved.operation}", "notice")):
        before = case.read_snapshot()
        allowed = approved.get(suffix=suffix)
        assert allowed.status_code == 200 and allowed.headers["cache-control"] == "no-store"
        case.source.grants.remove((case.owner, case.uid, grant))
        denied = approved.get(suffix=suffix)
        assert denied.status_code == 403 and denied.json()["title"] == "INCIDENT_ACCESS_DENIED"
        assert case.source.facts.digest not in denied.text and "etag" not in denied.headers
        assert case.read_snapshot() == before


def test_only_valid_independent_approval_reaches_commit(http):
    case = http.case
    case.controls()
    case.grant(case.owner, "approve")
    body = {"action": "approve", "digest": case.source.facts.digest}
    case.stage("approve", "approved", actor_id=case.owner.actor_id)
    before = dict(case.store._receipts)
    http.reject("owner", body, 403, "INCIDENT_INDEPENDENT_APPROVAL_REQUIRED")
    assert case.store._receipts == before
    case.stage("approve", "approved")
    with no_dispatch(http):
        rejected(http.post("checker", body, headers={"Content-Type": "text/plain"}))
    http.act("approve", "checker", digest=body["digest"])
    assert http.read()["approval"] == "approved"
    assert case.history()[-1]["actor_id"] == str(case.checker.actor_id)
    assert len(case.store._receipts) == len(case.store.outbox()) == 4
    assert [audit.outcome for audit in case.store.audits()] == ["success"] * 3 + ["denied", "success"]
    assert case.source.lookups == []


def test_invalid_retry_cannot_reach_or_replace_an_existing_receipt(approved):
    case = approved.case
    operation = UUID(approved.operation)
    case.source.receipts[operation] = TimeoutError()
    url = approved.path + "/actions"
    body = lookup_body(approved)
    first = approved.client.post(url, headers=JSON_HEADERS, content=body)
    assert first.status_code == 200 and first.headers["idempotency-replayed"] == "false"
    assert approved.read()["notification"] == "unknown"
    case.receipt("delivered")
    approved.act("lookup", operation_id=approved.operation)
    assert approved.read()["notification"] == "delivered"
    assert case.source.lookups == [(case.tenant, case.uid, operation)] * 2
    before = case.read_snapshot()
    with no_dispatch(approved):
        rejected(approved.client.post(url + "?action=lookup", headers=JSON_HEADERS, content=body))
        rejected(approved.client.post(url, headers=HEADERS, content=body))
        rejected(approved.client.post(url, headers=[*JSON_HEADERS.items(), ("content-type", "text/plain")],
                                      content=body))
    with patch.object(case.core, "execute", wraps=case.core.execute) as execute:
        replay = approved.client.post(url, headers=JSON_HEADERS, content=body)
        execute.assert_called_once()
    assert replay.status_code == 200 and replay.json() == first.json()
    assert replay.headers["etag"] == first.headers["etag"] == '"5"'
    assert replay.headers["idempotency-replayed"] == "true"
    assert replay.headers["cache-control"] == "no-store"
    assert case.row().version == 6 and case.read_snapshot() == before
