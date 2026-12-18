"""S14.2 socket-free M13 reads. Offline images and display examples confer no UAT credit."""
from collections import Counter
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

SCREEN = "S14.2"
ENTRY = "/admin/?as=service-agent#/support"
BASE = "/api/v1/service-cases"
QUEUE = BASE + "?limit=25&queue=support"
IMAGES = ("queue", "initial", "switch", "reload", "denied")
COMMANDS = dict.fromkeys((*receipt.SETUP, "service"), 0)
image = cache(png)


@contextmanager
def offline():
    with pytest.MonkeyPatch.context() as env, patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        env.chdir(receipt.ROOT)
        env.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
        env.syspath_prepend(str(receipt.ROOT))
        yield


def test_seed_and_authenticated_reads():
    from fastapi.testclient import TestClient

    with offline():
        from qa import test_ux_v4_service as qa

        world = run.ServiceWorld(*run.seeded_workbench())
        with TestClient(world) as client:
            listing = client.get(QUEUE, headers=qa.auth(qa.AGENT))
            assert listing.status_code == 200
            assert [row["version"] for row in world.cases] == [2, 3]
            for row in world.cases:
                assert row in listing.json()["items"]
                path = BASE + "/" + row["id"]
                current = client.get(path, headers=qa.auth(qa.AGENT))
                assert current.status_code == 200 and current.json() == row
                assert current.headers["etag"] == f'"{row["version"]}"'
                refused = client.get(path, headers=qa.auth("sales"))
                assert refused.status_code == 403 and refused.json()["code"] == "forbidden"
        result = world.evidence({})
        assert result["unchanged"] and result["before"] == result["after"]
        assert len(result["http"]) == 5 and len(result["audits"]) == 3
