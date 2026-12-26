"""The synthetic answers behind the S17.1 to S17.3 screen tests follow the published contract."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from qa.test_ux_v4_aml import response_validator, validate_response  # noqa: F401

FIXTURE = Path(__file__).resolve().parents[3] / "apps/admin/tests/aml-fixture.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_screen_fixture_answers_match_the_contract(response_validator):  # noqa: F811
    rows = json.loads(subprocess.run(["node", str(FIXTURE)], check=True, capture_output=True, text=True).stdout)
    assert {row["schema"] for row in rows} == {
        "AmlCasePage", "AmlCase", "AmlScreeningList", "AmlFilingWorkList", "AmlFilingHistory", "AmlCheckStatusList", "Problem"}
    for row in rows:
        validate_response(response_validator, row["schema"], row["body"])
    outside = [row for row in rows if row["role"] == "sales"]
    assert {row["target"] for row in outside if row["status"] == 200} == {"/aml/check-statuses"}
