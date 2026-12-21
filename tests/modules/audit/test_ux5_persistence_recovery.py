"""UC-20 HTTP recovery, separate interpreters and a disposable hosted cluster."""
import json
import os
import subprocess
import sys
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from qa.test_ux_v4_audit import ExtendedSyntheticAuth, OWNER, REVIEWER, get, identity, post
from tests.modules.audit.test_ux5_population_lock import ORIGINALS, PERIOD, POLICY, Source


def success(response):
    assert response.status_code in (200, 201), response.text
    return response.json()


def write_plan(client):
    draft = {**PERIOD, "title": "合成稽核", "kind": "project", "objective": "查核全部狀態",
             "reviewer_id": identity(client, REVIEWER)}
    plan = success(post(client, "/plans", draft))
    path = "/plans/" + plan["id"]
    success(post(client, path + "/approval", {"note": "合成核定"}, REVIEWER, version=1))
    for version, row in enumerate(reversed(ORIGINALS[::2]), 2):
        success(post(client, path + "/samples", {
            "source_event_id": row["id"], "selection_reason": "合成選樣", "collection_minutes": 10,
        }, version=version))
    packed = success(post(client, path + "/evidence-pack", {"note": "合成封包"}, version=4))
    paper = {"title": "合成底稿", "procedure": "核對控制紀錄", "conclusion": "發現待補佐證",
             "sample_ids": packed["evidence_pack"]["sample_ids"]}
    recorded = success(post(client, path + "/workpapers", paper, version=5))
    finding = {"title": "需補核決佐證", "description": "請提供合成改善紀錄", "severity": "high",
               "due_on": "2099-01-01", "workpaper_id": recorded["workpapers"][0]["id"],
               "responsible_unit": "finance", "owner_id": identity(client, OWNER)}
    return success(post(client, path + "/findings", finding, version=6))


def process(mode, *args):
    return json.loads(subprocess.check_output([sys.executable, "-m", __name__, mode, *args], text=True))


if __name__ == "__main__":
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=ExtendedSyntheticAuth())
    audit = runtime.commands._handlers["m14.approve_audit_plan"].handler.__self__
    audit.sampling_policy = POLICY
    audit.evidence.service = Source()
    with TestClient(create_app(runtime)) as client:
        if sys.argv[1] == "write":
            print(json.dumps(write_plan(client)))
        else:
            response = get(client, "/plans/" + sys.argv[2])
            print(response.status_code, response.text)
