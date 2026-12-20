"""M01 registration queue through the unchanged platform composition."""
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from qa.test_ux_v4_profile import auth

URL = "/api/v1/legendflow/registrations"


def test_normal_queue():
    runtime = PlatformRuntime.bootstrap()
    with TestClient(create_app(runtime)) as client:
        response = client.get(URL, headers=auth("cms-operator"))
        assert response.status_code == 200
        assert response.json()["items"] == []
