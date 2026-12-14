import runpy
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from longhao_platform.synthetic_seed import Seeder
from longhao_platform.synthetic_world import existing_world
from manual_scenarios import extend, manual_workbench
from scenario_fixture import prepare


@pytest.fixture(scope="module")
def manual():
    records = {}
    script = "apps/admin/tests/serve-workbench.py"
    with patch.dict("os.environ", LONGHAO_ENV="test", LONGHAO_DECISION_SQLITE_PATH=":memory:",
                    LONGHAO_SYNTHETIC_PROVIDERS="true"), patch.object(sys, "argv", [script, "0"]):
        with manual_workbench(records), patch("uvicorn.run") as listen:
            runpy.run_path(script, run_name="__main__")
        app, = listen.call_args.args
        prepare(app)
        with TestClient(app) as client:
            s = Seeder(client, existing_world(app.state.runtime))
            extend(s, records)
            yield s, records


def test_manual(manual):
    s, records = manual
    print(records)
    assert records["tenant"] == s.world.tenant_id
