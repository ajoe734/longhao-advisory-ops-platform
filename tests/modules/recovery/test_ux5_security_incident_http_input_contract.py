"""UC-21-D request contract on DEV-10's isolated TestClient and DEV-9's real core."""
import json
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

import pytest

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
