"""UX5-RESEARCH-DEV-19. One fixed product, two installed Windows browsers, one receipt."""
import argparse
import faulthandler
import multiprocessing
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
from threading import RLock, Thread
from time import monotonic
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
        self.lock = RLock()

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
            if name == "outage":
                # Same isolated scheduler fault as M's test_uc07_c_n01_a_repaired_bundle_store.
                # Only exhaust retries; the real reader and system ticks decide the outcome.
                def exhaust(state):
                    for job in state.jobs.values():
                        job.status, job.last_error_code = "dead_letter", "report_bundle_timeout"
                world.modules["M08"].repository.atomic(exhaust)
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
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                # One TestClient portal per scenario. Keep parallel browser reads out of one another's transactions.
                with fixture.lock:
                    response = fixture.request(self.command, self.path, headers, raw)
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
            except ConnectionError:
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


def png(path, width, height):
    """Read the whole 8-bit raster, including chunk CRCs and scanlines."""
    data = path.read_bytes()
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "PNG signature")
    pos, compressed, stride = 8, bytearray(), 0
    while pos < len(data):
        require(pos + 12 <= len(data), "PNG chunk")
        n, tag = struct.unpack_from(">I4s", data, pos)
        start, stop = pos + 8, pos + 8 + n
        require(stop + 4 <= len(data) and zlib.crc32(data[pos + 4:stop]) == int.from_bytes(data[stop:stop + 4], "big"), "PNG CRC")
        if tag == b"IHDR":
            require(pos == 8 and n == 13, "PNG header")
            w, h, depth, color, *rest = struct.unpack(">IIBBBBB", data[start:stop])
            require((w, h, depth, rest) == (width, height, 8, [0, 0, 0]) and color in (2, 6), f"PNG is not {width}x{height}")
            stride = w * (3 if color == 2 else 4) + 1
        elif tag == b"IDAT":
            compressed.extend(data[start:stop])
        elif tag == b"IEND":
            require(stop + 4 == len(data) and not n, "PNG trailer")
            break
        pos = stop + 4
    else:
        raise ValueError("PNG trailer")
    decoder = zlib.decompressobj()
    pixels = decoder.decompress(bytes(compressed), stride * height + 1)
    require(stride and decoder.eof and not decoder.unused_data and len(pixels) == stride * height
            and all(kind <= 4 for kind in pixels[::stride]), "PNG scanlines")


def plan():
    rows = json.loads(subprocess.check_output(["node", DRIVER, "plan"]))
    require(len(rows) == len({r["id"] for r in rows}) == 51, "inventory")
    require(Counter(r["screen"] for r in rows if r["state"]) ==
            {"S06.1": 5, "S06.2": 4, "S07.1": 4, "S07.2": 4}, "17 states")
    return rows


def initialize(root, meta, specs):
    root.mkdir(exist_ok=False)
    for channel in CHANNELS:
        folder = root / channel
        folder.mkdir()
        for spec in specs:
            (folder / (spec["id"] + ".json")).write_bytes(encoded(dict(
                **meta, channel=channel, id=spec["id"], status="not_run", reason="尚未執行或前序步驟失敗")))
        (folder / "browser.json").write_bytes(encoded(dict(**meta, channel=channel, exit=None, build=None, origins={})))


def run_browser(channel, meta, specs, build, group):
    faulthandler.dump_traceback_later(80)
    print(channel, group, "start", flush=True)
    fixture = Fixture()
    folder = OUT / channel
    info = read(folder / "browser.json")
    info.update(build=build)
    seen = set()
    try:
        with hosted(fixture) as origin, subprocess.Popen(
            ["node", DRIVER, "collect", channel, origin, folder, group], text=True, encoding="utf-8",
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        ) as proc:
            for line in proc.stdout:
                msg = json.loads(line)
                op, result = msg.pop("op"), None
                try:
                    if op == "browser":
                        require(msg["channel"] == channel and msg["platform"] == "win32", "browser")
                        require(info.get("version", msg["version"]) == msg["version"], "browser version changed")
                        info.update(msg)
                        info["origins"][group] = origin
                        (folder / "browser.json").write_bytes(encoded(info))
                    elif op == "start":
                        require(msg["group"] == group, "group mismatch")
                        result = fixture.start(group)
                        result.update(origin=origin)
                    elif op == "control":
                        with fixture.lock:
                            result = fixture.control(msg["name"])
                    elif op == "snapshot":
                        with fixture.lock:
                            result = fixture.snapshot()
                    elif op == "row":
                        row = msg["data"]
                        key = row["id"]
                        require(key not in seen and any(s["id"] == key and s["group"] == fixture.group for s in specs), "row")
                        seen.add(key)
                        row.update(meta, channel=channel, build=build, browser=info["version"])
                        (folder / (key + ".json")).write_bytes(encoded(row))
                        print(channel, key, row["status"], row["reason"][:180], flush=True)
                    else:
                        raise ValueError("unrecognized driver command")
                    reply = dict(result=result)
                except Exception as exc:
                    reply = dict(error=f"{type(exc).__name__} {str(exc)[:350]}")
                proc.stdin.write(json.dumps(reply) + "\n")
                proc.stdin.flush()
            info["exit"] = proc.wait() or info["exit"] or 0
    except Exception as exc:
        info["error"] = str(exc)[:350]
        info["exit"] = 2
    finally:
        (folder / "browser.json").write_bytes(encoded(info))
        faulthandler.cancel_dump_traceback_later()


def collect(meta, specs):
    require(sys.platform == "win32" and os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("RUNNER_OS") == "Windows",
            "hosted Windows only")
    require(os.environ["GITHUB_RUN_ID"] == meta["run"] and os.environ["GITHUB_RUN_ATTEMPT"] == meta["attempt"]
            and os.environ["TOOL_SHA"] == meta["tool"], "runtime mismatch")
    build = checkouts(meta)
    sys.path[:0] = [str(Path("product").resolve()), str(Path("product/apps/api/src").resolve())]
    # Isolate both browser AND host per scenario. A stuck handler cannot starve either inventory.
    for group in dict.fromkeys(s["group"] for s in specs):
        workers = {c: multiprocessing.get_context("spawn").Process(
            target=run_browser, args=(c, meta, specs, build, group)) for c in CHANNELS}
        deadline = monotonic() + 115
        for worker in workers.values():
            worker.start()
        for channel, worker in workers.items():
            worker.join(max(0, deadline - monotonic()))
            if worker.is_alive():
                worker.kill()
                worker.join()
            if worker.exitcode:
                path = OUT / channel / "browser.json"
                info = read(path)
                info["exit"] = worker.exitcode
                info.setdefault("interrupted", []).append(group)
                path.write_bytes(encoded(info))
                print(channel, group, "host interrupted", worker.exitcode, flush=True)
    require(checkouts(meta) == build, "product changed during run")


def summarize(root, meta, specs):
    """Recompute the entire review index, including the failed and unexecuted rows."""
    rows, browsers = [], {}
    for channel in CHANNELS:
        folder = root / channel
        browsers[channel] = digest(folder / "browser.json")
        for spec in specs:
            path = folder / (spec["id"] + ".json")
            data = read(path)
            image = path.with_suffix(".png")
            rows.append(dict(**spec, channel=channel, status=data["status"], reason=data["reason"],
                             trace=digest(path), image=digest(image) if image.is_file() else None))
    return dict(**meta, browsers=browsers, rows=rows)


def report(receipt):
    lines = ["# UX5-RESEARCH 合成環境收證", "",
             f"產品 M `{receipt['product']}`　工具 `{receipt['tool']}`",
             f"執行 {receipt['run']}，第 {receipt['attempt']} 次。Windows Chrome 和 Edge，繁中 1440×900。",
             "固定版差異表見 tests/modules/research/ux5-research.md。請逐圖核對同名 JSON 中的實際 HTTP、原鍵、角色、版本與可見內容。",
             "此清單供 Claude 獨審及母卡驗收，不代表正式簽章、供應商接線或公司法遵核定。", ""]
    for channel in CHANNELS:
        rows = [r for r in receipt["rows"] if r["channel"] == channel]
        counts = Counter(row["status"] for row in rows)
        lines.extend([f"## {channel}", "",
                      f"通過 {counts['passed']}，失敗 {counts['failed']}，未跑 {counts['not_run']}", "",
                      "|流程|畫面|狀態或操作|角色|結果|原圖與請求|", "|---|---|---|---|---|---|"])
        for row in rows:
            key = row["id"]
            image = f"[圖]({channel}/{key}.png)" if row["image"] else "無圖"
            lines.append(f"|{row['flow']}|{row['screen']}|{row['state'] or row['expected'][0]}|{row['role']}|"
                         f"{row['status']}|{image} [{key}]({channel}/{key}.json)|")
        lines.append("")
    return "\n".join(lines).encode()


def seal(root, meta, specs):
    receipt = summarize(root, meta, specs)
    (root / "report.md").write_bytes(report(receipt))
    receipt["report"] = digest(root / "report.md")
    (root / "receipt.json").write_bytes(encoded(receipt))
    return digest(root / "receipt.json")


def verify(root, meta, specs, checksum):
    path = root / "receipt.json"
    require(re.fullmatch("[a-f0-9]{64}", checksum) and checksum == digest(path), "console SHA256")
    receipt = read(path)
    computed = summarize(root, meta, specs)
    require(report(computed) == (root / "report.md").read_bytes(), "report")
    require(receipt == dict(computed, report=digest(root / "report.md")), "inventory, row order or hash")
    files = {"receipt.json", "report.md"}
    build, failed = None, False
    for channel in CHANNELS:
        folder = root / channel
        info = read(folder / "browser.json")
        files.add(f"{channel}/browser.json")
        identity_fields = dict(**meta, channel=channel)
        require(all(info[k] == v for k, v in identity_fields.items()), "browser identity")
        traces, cases, pictures = [], {}, set()
        if info["exit"] != 0:
            failed = True
        for spec in specs:
            key = spec["id"]
            data = read(folder / (key + ".json"))
            files.add(f"{channel}/{key}.json")
            require(all(data[k] == v for k, v in dict(**identity_fields, id=key).items()), "row identity")
            status = data["status"]
            require(status in ("passed", "failed", "not_run"), "status")
            traces.append(data)
            if status != "passed":
                failed = True
                require(data["reason"], "missing failure reason")
            if status == "not_run":
                require("file" not in data and "http" not in data, "not_run contains capture")
                continue
            require(re.fullmatch("[0-9a-f]{64}", info["build"]) and info["platform"] == "win32"
                    and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", info["version"])
                    and re.fullmatch(r"http://127\.0\.0\.1:\d+", info["origins"][spec["group"]]), "Windows browser record")
            build = build or info["build"]
            require(data["build"] == info["build"] == build and data["browser"] == info["version"]
                    and data["origin"] == info["origins"][spec["group"]], "mixed build/browser")
            require(data["file"] == key + ".png", "wrong image name")
            image = folder / data["file"]
            files.add(f"{channel}/{image.name}")
            require(data["image"] == digest(image), "image digest")
            png(image, 1440, 900)
            if status == "passed":
                require(not data["reason"] and not data["errors"] and data["image"] not in pictures, "invalid pass")
                pictures.add(data["image"])
                group = spec["group"]
                previous = cases.get(group)
                if previous:
                    require(previous["caseId"] == data["caseId"] and
                            data["http"][:len(previous["http"])] == previous["http"], "case or HTTP discontinuity")
                cases[group] = data
        # Re-evaluate the same assertions against the archived DOM / actual handler results.
        subprocess.run(["node", DRIVER, "audit"], input=encoded(traces), check=True)
    require(files == {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}, "unexpected evidence")
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("init", "collect", "seal", "verify"))
    parser.add_argument("--root", type=Path, default=OUT)
    parser.add_argument("--tool-sha", required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--sha256", default="")
    args = parser.parse_args()
    meta = identity(args.tool_sha, args.run, args.attempt)
    specs = plan()
    if args.action == "init":
        initialize(args.root, meta, specs)
        return 0
    if args.action == "verify":
        return verify(args.root, meta, specs, args.sha256)
    if args.action == "collect":
        require(args.root == OUT, "collection directory")
        collect(meta, specs)
    checksum = seal(args.root, meta, specs)
    print("Receipt SHA256", checksum, flush=True)
    return verify(args.root, meta, specs, checksum)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(type(error).__name__, str(error)[:600], file=sys.stderr)
        sys.exit(2)
