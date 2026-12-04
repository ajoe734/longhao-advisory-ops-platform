"""In-browser backend for the Longhao admin demo.

Runs the real Longhao modular monolith (FastAPI app, 14 modules, synthetic
providers) inside Pyodide. Each request from the admin UI is passed to the
ASGI app directly; nothing leaves the browser. Development identities and
synthetic data only.
"""
import asyncio
import io
import json
import os
import sys
import zipfile

REPO = "/repo"


def install(zip_bytes: bytes) -> None:
    zipfile.ZipFile(io.BytesIO(bytes(zip_bytes))).extractall(REPO)
    sys.path.insert(0, f"{REPO}/apps/api/src")
    sys.path.insert(0, REPO)
    os.environ["LONGHAO_ENV"] = "development"


# --- Pyodide has no threads: run "threadpool" work inline --------------------
def _patch_threads() -> None:
    import anyio.to_thread

    async def run_sync(func, *args, abandon_on_cancel=False, cancellable=None, limiter=None):
        return func(*args)

    anyio.to_thread.run_sync = run_sync


# --- A tiny private event loop so requests can be served synchronously -------
class _NullSelector:
    def select(self, timeout=None):
        return []

    def close(self):
        pass


class _SyncLoop(asyncio.base_events.BaseEventLoop):
    def __init__(self):
        super().__init__()
        self._selector = _NullSelector()

    def _process_events(self, event_list):
        pass

    def _write_to_self(self):
        pass


_loop = None


def run_sync(coro):
    global _loop
    if _loop is None:
        _loop = _SyncLoop()
    saved = asyncio.events._get_running_loop()
    asyncio.events._set_running_loop(None)
    try:
        return _loop.run_until_complete(coro)
    finally:
        asyncio.events._set_running_loop(saved)


# --- ASGI bridge ----------------------------------------------------------------
app = None
runtime = None


async def _asgi(method: str, url: str, headers: list, body: bytes):
    path, _, query = url.partition("?")
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method.upper(), "scheme": "https", "path": path, "raw_path": path.encode(),
        "query_string": query.encode(), "root_path": "",
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers],
        "client": ("127.0.0.1", 0), "server": ("demo.local", 443),
    }
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    out = {"status": 500, "headers": [], "body": bytearray()}

    async def send(message):
        if message["type"] == "http.response.start":
            out["status"] = message["status"]
            out["headers"] = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in message.get("headers", [])]
        elif message["type"] == "http.response.body":
            out["body"].extend(message.get("body", b""))

    await app(scope, receive, send)
    return out


def handle(method: str, url: str, headers_json: str, body: str) -> str:
    """Called from the page's fetch shim. Returns JSON {status, headers, body}."""
    headers = json.loads(headers_json)
    raw = (body or "").encode("utf-8")
    out = run_sync(_asgi(method, url, headers, raw))
    return json.dumps({"status": out["status"], "headers": out["headers"],
                       "body": out["body"].decode("utf-8", "replace")})


class _Headers(dict):
    def __init__(self, pairs):
        super().__init__((k.lower(), v) for k, v in pairs)

    def get(self, key, default=None):
        return super().get(key.lower(), default)

    def __getitem__(self, key):
        return super().__getitem__(key.lower())

    def __contains__(self, key):
        return super().__contains__(key.lower())


class _Response:
    def __init__(self, out):
        self.status_code = out["status"]
        self.headers = _Headers(out["headers"])
        self.text = out["body"].decode("utf-8", "replace")

    def json(self):
        return json.loads(self.text)


class _SeedClient:
    """The subset of TestClient that the synthetic seed uses."""

    def request(self, method, url, content=None, json=None, headers=None):
        import json as _json
        hdrs = dict(headers or {})
        if content is not None:
            raw = content if isinstance(content, bytes) else str(content).encode()
        elif json is not None:
            raw = _json.dumps(json).encode()
            hdrs.setdefault("Content-Type", "application/json")
        else:
            raw = b""
        return _Response(run_sync(_asgi(method, url, list(hdrs.items()), raw)))


def boot() -> str:
    global app, runtime
    _patch_threads()
    from longhao_platform.app import PlatformRuntime
    from longhao_platform.contracts import PlatformConfig
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_seed import existing_world, run

    runtime = PlatformRuntime.bootstrap(PlatformConfig.from_env())
    app = create_app(runtime)
    summary = run(_SeedClient(), existing_world(runtime))
    return json.dumps({
        "customers": [{k: r.get(k) for k in ("display_name", "stage", "customer_id")} for r in summary["customers"]],
        "research": [r.get("publication_id") for r in summary["research"]],
        "service_cases": [r.get("stage") for r in summary["service_cases"]],
        "pending_refund_id": summary["finance"]["refund_id"],
        "accounting_export_id": summary["finance"]["accounting_export_id"],
        "requests": summary["requests"],
        "relayed_events": summary["relayed_events"],
        "failures": len(summary["failures"]),
    }, ensure_ascii=False, default=str)
