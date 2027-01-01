"""UX5-RESEARCH-DEV-19. One fixed product, two installed Windows browsers, one receipt."""
import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
from threading import Thread
from urllib.parse import urlsplit
import zlib

PRODUCT = "7038daa9aab7cccf21764dd733e3baec71106b9c"
DRIVER = Path(__file__).resolve().with_name("research.mjs")
CHANNELS = ("chrome", "msedge")
DIST = Path("product/apps/admin/dist")
OUT = Path("evidence")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encoded(data):
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON field")
    return result


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def identity(tool, run, attempt):
    require(re.fullmatch("[0-9a-f]{40}", tool) and tool != PRODUCT, "tool SHA")
    require(all(re.fullmatch("[1-9][0-9]*", x) for x in (run, attempt)), "run/attempt")
    return dict(product=PRODUCT, tool=tool, run=run, attempt=attempt)


def checkouts(meta):
    for name in ("tool", "product"):
        def git(*args):
            return subprocess.check_output(["git", "-C", name, *args], text=True).strip()
        require(git("rev-parse", "HEAD") == meta[name] and not git("status", "--porcelain"), name)
    require(DRIVER == Path("tool/tools/ux5-research-windows/research.mjs").resolve(), "driver")
    require((DIST / "index.html").is_file(), "missing build")
    files = [(p.relative_to(DIST).as_posix(), digest(p)) for p in sorted(DIST.rglob("*")) if p.is_file()]
    return sha256(encoded(files)).hexdigest()


class Fixture:
    """A fresh copy of M's own QA host per scenario. No scenario controls on the HTTP port."""

    def __init__(self):
        self.stack = ExitStack()

    def close(self):
        self.stack.close()

    def start(self, group):
        from fastapi.testclient import TestClient
        from longhao_platform.app import PlatformRuntime
        from longhao_platform.contracts import PlatformConfig
        from longhao_platform.http import create_app
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from longhao_platform.synthetic_world import existing_world
        from qa.test_ux_v5_research import Desk, another_decision, decision_handoff, make_case, upload, workspace
        from tests.modules.research.test_ux5_review_subflow_behavior import propose_people_conflict

        self.close()
        self.events, self.controls, self.group = [], [], group
        os.environ["LONGHAO_DECISION_SQLITE_PATH"] = ":memory:"
        runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
        client = self.stack.enter_context(TestClient(create_app(runtime)))
        require(not runtime.readiness()[1]["broken_modules"], "platform readiness")
        world = existing_world(runtime)
        self.desk = desk = Desk(client, world)
        self.people = PERSONAS_BY_KEY
        self.versions = []
        if group in ("original", "source", "transfer", "waiting", "policy"):
            path = make_case(client, world)[0]
            if group == "policy":
                # The same policy port and two alternatives as M's second_review test.
                world.service("M07", "service").requires_compliance_review = lambda report, scope: False
            if group in ("transfer", "waiting"):
                from tests.modules.research.test_ux5_adopt_source import adoption, headers
                before = workspace(client, path)
                adopted = client.post(path + "/research-versions/adopt-source", headers=headers(before), json=adoption(before))
                require(adopted.status_code == 201, "adoption")
                desk.approve(path, adopted.json()["versions"][0])
                for key in (["analyst"] if group == "transfer" else ["analyst", "analyst-2", "analyst-signer"]):
                    propose_people_conflict(client, world, persona=key)
        elif group == "change":
            from qa.test_ux_v4_decision import event_from
            from qa.test_ux_v5_decision import handed_off, review_path
            self.event = event_from(client, "model")
            self.accepted, assigned = handed_off(client, world, self.event)
            path = review_path(assigned)
            draft = upload(client, path, workspace(client, path), "更正前研究", instrument=self.event["instrument"]["instrument_code"])
            desk.approve(path, draft.json()["versions"][0])
        else:
            decision = decision_handoff(client)
            path = "/api/v1/review-cases/" + decision["review_case_id"]
            if group in ("edit", "issues", "end"):
                draft = upload(client, path, workspace(client, path), "來源：年報，目標價 100 元。結論：持有，風險 5%。",
                               instrument=decision["event"]["instrument"]["instrument_code"])
                require(draft.status_code == 201, "draft")
            else:
                decisions = [decision]
                if group == "batch":
                    decisions.extend(another_decision(desk) for _ in range(2))
                self.versions = [desk.ready(row)[1] for row in decisions]
                if group == "batch":
                    self.other_path = "/api/v1/review-cases/" + decisions[-1]["review_case_id"]
        self.path = path
        return self.context()

    def context(self):
        from qa.test_ux_v4_research import workspace
        current = workspace(self.desk.client, self.path, actor="research-supervisor").json()
        return dict(caseId=self.path.split("/")[-1], caseVersion=current["case_version"],
                    versionId=current["report"]["current_version_id"] if current["report"] else None,
                    alternate=str(self.people["analyst-2"].id), versions=[v["id"] for v in self.versions])

    def control(self, name):
        """Only synthetic upstream inputs, other actors' HTTP commands and deterministic system ticks."""
        from qa.test_ux_v5_research import upload, workspace
        from tests.modules.research.test_ux5_review_subflow_behavior import step
        desk, path = self.desk, self.path
        client, world = desk.client, desk.world
        self.controls.append(name)
        if name == "decision-change":
            from qa.test_ux_v5_decision import SUPERVISOR, commit, confirm, isolate, read as decision_read
            newer = {**self.event, "event_version": 2, "rationale": "來源更正後的理由（合成）"}
            confirm(world, newer)
            isolate(client, world, newer)
            commit(client, world, decision_read(client, self.accepted["decision_case_id"], SUPERVISOR),
                   "adopt_version", SUPERVISOR, reason="來源確認新版")
        elif name == "concurrent-edit":
            before = workspace(client, path)
            newer = upload(client, path, before, "合成修訂：來源更正，目標價 110 元。", base=before.json()["report"]["current_version_id"])
            require(newer.status_code == 201, "concurrent edit")
        elif name == "batch-change":
            changed = step(client, self.other_path, "return-to-source", {"issues": [
                dict(category="risk", description="新增匯率風險", responsible_role="analyst")]})
            require(changed.status_code == 201, "concurrent return")
        elif name == "revoke":
            registry = world.service("M07", "qualifications")
            require(registry.is_fake, "fake credential registry only")
            registry._credentials.clear()
        elif name in ("lost_response", "timeout"):
            desk.provider.failure_mode = name
        elif name in ("failed", "verified"):
            desk.provider.failure_mode = None
            session, = desk.provider._sessions
            desk.provider.settle(session, name)
        elif name == "repair":
            world.service("M08", "report_bundles")._failures.clear()
            for _ in range(3):
                world.tick()
        elif name in ("answer", "mismatch", "outage", "batch-answer"):
            versions = self.versions
            if name == "batch-answer":
                batch = next(e for e in self.events if e["path"].endswith("/signing-batches") and e["method"] == "POST")
                ids = [item["report_version_id"] for item in batch["body"]["items"]]
                versions = [next(v for v in versions if v["id"] == key) for key in ids]
                require(len(versions) == 2 and self.versions[-1]["id"] not in ids, "wrong batch")
            else:
                key = next(e["path"].split("/")[-2] for e in reversed(self.events) if e["path"].endswith("/signature"))
                versions = [desk.get("/report-versions/" + key)]
            for index, version in enumerate(versions):
                attempt = desk.get(f"/report-versions/{version['id']}/signing-outcome")["signature"]["attempts"][-1]
                request = dict(id=attempt["signature_request_id"], provider_session_ref=attempt["provider_ref"])
                if name == "outage":
                    world.service("M08", "report_bundles").fail(
                        world.tenant_id, version["id"], version["recommendation_version_ids"][0], "timeout")
                status = desk.answer(version, request, "failed" if index else "verified",
                                     **({"bundle_manifest_sha256": "f" * 64} if name == "mismatch" else {}))
                require(status == ("quarantined" if name == "mismatch" else "accepted"), "callback " + status)
            world.tick()
        else:
            raise ValueError("unknown upstream operation")
        return self.context()

    def request(self, method, url, headers, raw):
        """Forward browser bytes unchanged. Only retain the synthetic research contract, never auth headers."""
        path = urlsplit(url).path
        response = self.desk.client.request(method, url, headers=headers, content=raw)
        if path.startswith(("/api/v1/review-cases/", "/api/v1/report-versions/", "/api/v1/signing-batches",
                            "/api/v1/operations/recovery", "/api/v1/people/work-items")):
            auth = response.request.headers.get("authorization")
            who = next((k for k, v in self.people.items() if v.authorization == auth), None)
            if "application/json" in response.headers.get("content-type", "") or "+json" in response.headers.get("content-type", ""):
                result = response.json()
                if path.endswith("people/work-items") and response.status_code == 200:
                    result = {"signing_qualification": result.get("signing_qualification")}
            else:
                result = {"sha256": sha256(response.content).hexdigest()}
            self.events.append(dict(actor=who, actorId=str(self.people[who].id) if who else None,
                                    method=method, path=path, url=url, body=json.loads(raw) if raw else None,
                                    version=response.request.headers.get("if-match"),
                                    key=response.request.headers.get("idempotency-key"),
                                    correlation=response.request.headers.get("x-correlation-id"),
                                    status=response.status_code, etag=response.headers.get("etag"), result=result))
        return response

    def snapshot(self):
        return dict(http=self.events[:], controls=self.controls[:], counts=list(self.desk.count()),
                    downloads=sum(row.action == "m06.download_research_artifact"
                                  for row in self.desk.world.modules["M06"].repository.snapshot().audit_events))


@contextmanager
def hosted(fixture):
    """Loopback transport to the mounted ASGI app. No response interception or public control endpoint."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.headers.get("Host") != server.origin.split("//")[1] or self.headers.get("Origin", server.origin) != server.origin:
                return self.send_error(403)
            path = urlsplit(self.path).path
            if path.startswith("/admin/"):
                target = (DIST / (path[7:] or "index.html")).resolve()
                if not target.is_relative_to(DIST.resolve()) or not target.is_file():
                    return self.send_error(404)
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", {".html": "text/html", ".js": "text/javascript", ".css": "text/css",
                                                  ".svg": "image/svg+xml"}.get(target.suffix, "application/octet-stream"))
            elif self.path.startswith(("/health/", "/internal/platform/dev-identities", "/api/v1/")):
                headers = {k: v for k, v in self.headers.items() if k.lower() in
                           ("authorization", "content-type", "if-match", "idempotency-key", "x-correlation-id", "accept")}
                response = fixture.request(self.command, self.path, headers, self.rfile.read(int(self.headers.get("Content-Length", 0))))
                data = response.content
                self.send_response(response.status_code)
                for key in ("content-type", "etag", "x-correlation-id", "content-disposition", "idempotency-replayed"):
                    if key in response.headers:
                        self.send_header(key, response.headers[key])
            else:
                return self.send_error(404)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (ConnectionResetError, BrokenPipeError):
                pass

        do_POST = do_GET

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.origin = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.origin
        finally:
            server.shutdown()
            thread.join()
            fixture.close()
