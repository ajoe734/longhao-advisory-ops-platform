"""G20-04 via the shared middleware and the steward's recovery router inclusion."""
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import PlatformError
from modules.recovery.http import create_router
from test_ux5_governance_composition import OPS, PRIVACY, OWNER, auth, post


class Issuer:
    def authenticate(self, request):
        for persona in PERSONAS_BY_KEY.values():
            if request.headers.get("authorization") == persona.authorization:
                return persona.principal()
        raise PlatformError(401, "AUTHENTICATION_REQUIRED")


def bootstrap(config):
    return PlatformRuntime.bootstrap(replace(config, synthetic_providers=False), authenticator=Issuer())


def mounted(runtime):
    app = create_app(runtime)
    app.include_router(create_router(runtime, None), prefix="/api/v1")
    return TestClient(app)


def test_worldless_mount_denies_without_sources_and_omits_synthetic_workbench():
    runtime = bootstrap(PlatformConfig(environment="test"))
    with mounted(runtime) as client:
        path = f"{PRIVACY}/{uuid4()}"
        assert post(client, path, auth(OWNER), {"action": "receive"}).status_code == 403
        assert client.get(OPS + "/recovery").status_code == 404
