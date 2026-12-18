"""S19.1 real in-process reads. Display samples and PNG fixtures grant no browser credit."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from functools import cache
import json
import os
import socket
import subprocess
import sys
from unittest.mock import patch

import pytest

import receipt
import run
from test_receipt import png, validate, write_json

SCREEN = "S19.1"
ENTRY = "/admin/?as=hr-supervisor#/admin/access"
BASE = "/api/v1/people/staff"
READER = "hr-supervisor"
DENIED = "member-a"
IMAGES = ("initial", "switch", "reload", "reselect", "denied")
COMMANDS = dict.fromkeys((*receipt.SETUP, "people"), 0)
image = cache(png)


@contextmanager
def offline():
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        yield


def test_people_read_boundary():
    from fastapi.testclient import TestClient

    with offline():
        world = run.PeopleWorld(run.build_fixture())
        with TestClient(world) as client:
            actors = {r["key"]: r for r in client.get("/internal/platform/dev-identities").json()["items"]}
            path = BASE + "/" + actors["analyst-signer"]["actor_id"]
            for key in (READER, DENIED):
                headers = {"Authorization": actors[key]["authorization"]}
                listing = client.get(BASE, headers=headers)
                detail = client.get(path, headers=headers)
                if key == READER:
                    assert listing.status_code == detail.status_code == 200
                    assert detail.json()["staff"] in listing.json()["items"]
                    assert detail.headers["etag"] == '"7"'
                    assert detail.json()["history"] == world.history
                else:
                    assert listing.status_code == detail.status_code == 403
                    assert listing.json()["code"] == detail.json()["code"] == "PEOPLE_STAFF_REQUIRED"
            result = world.evidence({})
            assert len(result["http"]) == 4 and result["audits"] == []
            assert result["before"] == result["after"] and result["writes"] == 0
            assert result["before"]["people_commands"] == 6
