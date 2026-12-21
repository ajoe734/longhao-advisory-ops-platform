"""M03 registration and startup boundaries. No server or real identities."""
from dataclasses import replace
from multiprocessing import get_context
from uuid import UUID

from fastapi.testclient import TestClient
import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION
from modules.kyc_suitability import plugin
from modules.matching.domain import Inputs
from qa.test_ux_v4_matching import CompanyAuthorityFixture, REVIEWER, auth

CUSTOMER = str(UUID(int=501))
STAFF = f"/api/v1/customers/{CUSTOMER}/portfolio-matching"


def _synthetic_probe(pipe):
    """Fixed external projection, actual M03 registration, routes and repository."""
    authority = CompanyAuthorityFixture()
    authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False,
                                        company_approvals=authority)
    plugin.register(runtime)
    world = existing_world(runtime)
    service = world.service("M03", "matching")
    service.sources.read = lambda tenant, customer: Inputs(customer == CUSTOMER, None, None, None)
    with TestClient(create_app(runtime)) as client:
        history = client.get(STAFF + "?evaluation_version=1", headers=auth(REVIEWER))
        response = client.post(STAFF + "/evaluations", json={"action": "evaluate"},
                               headers=auth(REVIEWER) | {"If-Match": '"1"', "Idempotency-Key": "original-1"})
        assert response.status_code == 200, response.text
        workspace = service.repository.snapshot().matching_workspaces[world.tenant_id, CUSTOMER]
        pipe.send((history.status_code, response.headers["Idempotency-Replayed"], len(workspace.runs),
                   len(workspace.receipts), response.json()["evaluated_at"]))


def test_explicit_synthetic_world_is_process_local():
    ctx = get_context("spawn")
    observations = []
    for _ in range(2):
        receive, send = ctx.Pipe(duplex=False)
        process = ctx.Process(target=_synthetic_probe, args=(send,))
        process.start()
        send.close()
        process.join(30)
        assert process.exitcode == 0
        observations.append(receive.recv())
        receive.close()
    first, second = observations
    print("synthetic restart", first, second)
    assert first[:4] == second[:4] == (404, "false", 1, 1)
    assert first[-1] != second[-1]


@pytest.mark.parametrize("env", ["test", "development", "production"])
def test_non_synthetic_registration_requires_host(env):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=False),
                                        discover_modules=False)
    runtime.config = replace(runtime.config, environment=env, allow_missing_modules=False)
    with pytest.raises(RuntimeError, match="M03.*host"):
        plugin.register(runtime)
    assert not runtime.routers and existing_world(runtime) is None
