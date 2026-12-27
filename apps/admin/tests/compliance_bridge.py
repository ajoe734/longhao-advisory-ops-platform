"""In-process transport for compliance-usage.test.mjs. No listener and no external service.

The React App sends its real requests to the composed application. What a channel shows, or
reports as stopped, is declared through the synthetic channel of the development world.
"""
import json
import sys

from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app

runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
with TestClient(create_app(runtime)) as client:
    for line in sys.stdin:
        ask = json.loads(line)
        response = client.request(ask["method"], ask["path"], headers=ask["headers"], content=ask.get("body"))
        print(json.dumps({"status": response.status_code, "headers": dict(response.headers), "body": response.text}), flush=True)
