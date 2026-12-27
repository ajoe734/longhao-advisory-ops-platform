"""Hosted UC-20 collector and offline receipt verifier."""
from contextlib import contextmanager
import hashlib
import os
import time
import json
import math
import re
import struct
import zlib
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PRODUCT = "230d4d6cb833e9ed94761f77fda6626f56f34b09"
WIDTHS = [1280, 1440, 1600]


def manifest():
    return parse_manifest((HERE / "README.md").read_text(encoding="utf8"))


def parse_manifest(markdown):
    header = "|列|角色|入口|終態|畫面斷言|"
    table = markdown.split(header, 1)[1].strip().split("\n\n", 1)[0]
    rows = [line.strip("|").split("|") for line in table.splitlines()[1:]]
    require([r[0] for r in rows] == ROWS and all(len(r) == 5 and all(r) for r in rows),
            "missing, duplicate or malformed manifest row")
    return {row[0]: row[4].split(",") for row in rows}


@contextmanager
def fixture_loop(config, platform):
    if platform != "win32":
        yield
        return
    # Uvicorn 0.54 explicitly creates a Proactor loop on Windows. A reset
    # during transport shutdown can strand connections until the fixture dies.
    import asyncio
    from unittest.mock import patch
    with patch.object(config, "get_loop_factory", lambda self: asyncio.SelectorEventLoop):
        yield


def serve():
    import uvicorn
    sys.path.insert(0, str(Path.cwd() / "tests/e2e/ux5_uat"))
    import run

    from dataclasses import replace
    from datetime import datetime
    from uuid import UUID, uuid4
    from fastapi.testclient import TestClient
    from qa.test_ux_v4_audit import internal_asset

    class SuccessOnlyWorld(run.AuditWorld):
        def __init__(self, app, directory):
            super().__init__(app, directory)
            with TestClient(app) as client:
                assets = [internal_asset(client) for _ in range(3 * len(WIDTHS))]
            self.restricted = dict(self.rows[0], id=str(UUID(int=2**128-4)), aggregate_id=str(uuid4()),
                                   classification="aml_restricted", action="m14.synthetic_limited")
            self.inputs = dict(assets=assets, restricted=self.restricted)
            (directory / "audit-inputs.json").write_text(json.dumps(self.inputs), encoding="utf8")

        def list_audit_events(self, context, *, cursor, limit, as_of, correlation_id):
            result = super().list_audit_events(context, cursor=cursor, limit=limit, as_of=as_of,
                                               correlation_id=correlation_id)
            if result.status != 200 or result.data["next_cursor"] is not None:
                return result
            extra = [self.restricted]
            fresh = self.directory / "audit-fresh.json"
            if fresh.exists():
                event = json.loads(fresh.read_bytes())
                if datetime.fromisoformat(event["occurred_at"]) <= as_of:
                    extra.append(dict(self.rows[0], **event))
            rows = result.data["items"] + [r for r in extra if not cursor or r["id"] > cursor]
            rows.sort(key=lambda row: row["id"])
            return replace(result, data={**result.data, "items": rows[:limit],
                                         "next_cursor": rows[limit-1]["id"] if len(rows) > limit else None})

        def evidence(self, binding):
            from modules.audit.service import CREATE, PLAN
            world = super().evidence(binding)
            world["inputs"] = self.inputs
            for event in self.runtime.store.audits(UUID(binding["tenant_id"])):
                if event.action == f"m14.{CREATE}" and event.outcome == "success":
                    state = self.runtime.store.aggregate(UUID(binding["tenant_id"]), PLAN, event.resource_id).state
                    if state["title"].startswith("合成"):
                        world["plans"][state["id"]] = state
            return world

        def available(self):
            # UC-20-A-E01 is an outcome gap, not a two-row sampling capacity error.
            return self.rows if (self.directory / "audit-complete").is_file() else self.rows[:1]

    run.AuditWorld = SuccessOnlyWorld
    with fixture_loop(uvicorn.Config, sys.platform):
        run.serve()


@contextmanager
def fixture(repo, env):
    env.update(PYTHONPATH=os.pathsep.join(map(str, (repo / "apps/api/src", repo))),
               LONGHAO_ADMIN_ROOT=str(repo / "apps/admin/dist"))
    listener = repo / "listener.port"
    require(not listener.exists(), "stale fixture")
    with subprocess.Popen([sys.executable, "-s", "-B", __file__, "_serve"], cwd=repo,
                          env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as server:
        try:
            deadline = time.monotonic() + 120
            while not listener.exists():
                require(server.poll() is None and time.monotonic() < deadline, "fixture startup")
                time.sleep(0.2)
            port = int(listener.read_text(encoding="ascii"))
            require(1024 <= port <= 65535 and server.poll() is None, "invalid listener")
            yield f"http://127.0.0.1:{port}"
            require(server.poll() is None, "fixture exited early")
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
                raise TimeoutError("fixture shutdown exceeded 15 seconds")
        require(server.returncode == 0, f"fixture shutdown exited {server.returncode}")


def collect(repo, output, channel, run_id, tool):
    sys.path.insert(0, str(repo / "tests/e2e/ux5_uat"))
    import run

    binding = dict(product=PRODUCT, tool=tool, channel=channel, run_id=run_id, tenant_id=run.receipt.TENANT)
    output.mkdir(parents=True)
    (repo / "audit-binding.json").write_text(json.dumps(binding), encoding="utf8")
    env = run.environment()
    with fixture(repo, env) as origin:
        result = subprocess.run(["node", HERE / "audit.mjs", origin, output], cwd=repo,
                                input=json.dumps(dict(binding=binding, widths=WIDTHS)), text=True, env=env)
    receipt = output / "receipt.json"
    world = (repo / "audit-world.json").read_bytes()
    (output / "audit-world.json").write_bytes(world)
    trace = json.loads(receipt.read_bytes())
    trace["rows"] = results(trace["checks"])
    trace["world_sha256"] = hashlib.sha256(world).hexdigest()
    receipt.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf8")
    print("Receipt SHA256", hashlib.sha256(receipt.read_bytes()).hexdigest())
    return result.returncode or int(any(r["result"] != "passed" for r in trace["rows"]))


TENANT = "3e624789-e990-5c6b-bf39-82de2afce2c8"
PILOT = "UC-20-A-E01"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def png(data, width):
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "PNG signature")
    offset = 8
    compressed = bytearray()
    while offset < len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + size
        require(end + 4 <= len(data) and zlib.crc32(data[offset+4:end]) ==
                int.from_bytes(data[end:end+4], "big"), "PNG checksum")
        payload = data[offset+8:end]
        if offset == 8:
            require(kind == b"IHDR" and size == 13, "PNG header")
            w, h, depth, color, method, filters, interlace = struct.unpack(">IIBBBBB", payload)
            require((w, h, depth, method, filters, interlace) == (width, 900, 8, 0, 0, 0)
                    and color in (2, 6), "wrong viewport")
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            require(size == 0 and end + 4 == len(data), "PNG tail")
            decoder = zlib.decompressobj()
            length = (width * (3 if color == 2 else 4) + 1) * 900
            pixels = decoder.decompress(compressed, length + 1)
            require(decoder.eof and not decoder.unused_data and len(pixels) == length, "PNG pixels")
            return
        offset = end + 4
    raise ValueError("incomplete PNG")


def screenshot(folder, shot, width, file, expected):
    require(file == shot["file"], "wrong screenshot")
    data = (folder / file).read_bytes()
    require(hashlib.sha256(data).hexdigest() == shot["sha256"], "screenshot digest")
    png(data, width)
    if expected:
        require(shot["visible"] is True and shot["viewport"] == [width, 900], "wrong target")
        require(expected in shot["actual"], "missing visible assertion")
        box = shot["box"]
        x, y, w, h = (box[k] for k in ("x", "y", "width", "height"))
        require(all(math.isfinite(v) for v in (x, y, w, h)) and min(x, y) >= 0
                and min(w, h) > 0 and x+w <= width and y+h <= 900, "target outside screenshot")


LEAD = "c3601c02-757f-5217-8e71-5f75cebff2e9"
REVIEWER = "f0450806-07e0-5931-b40d-1fd3acd5d570"
GAP = "母體缺少成功或失敗紀錄。請資料責任人核對並補足各類結果。母體缺少結果類型：failed。確認後請按「重新載入」核對計畫。"


def verify_gap(check, world, origin):
    plan_id = check["plan_id"]
    require(plan_id in world["plans"], "unrelated plan")
    plan = world["plans"][plan_id]
    title = f"合成抽樣 {world['binding']['run_id']} {check['width']}"
    require(plan["title"] == title and plan["lead_id"] == LEAD and plan["tenant_id"] == TENANT
            and plan["reviewer_id"] == plan["approval"]["actor_id"] == REVIEWER
            and plan["version"] == 7 and plan["state"] == "evidence_ready",
            "unrelated or mutated plan")
    ids = [r["id"] for r in world["originals"]]
    require(len(set(ids)) == 3 and [r["outcome"] for r in world["originals"]] ==
            ["success", "failed", "denied"], "wrong upstream data")
    steps = check["steps"][:7]
    require([s["action"] for s in steps] == ["create", "approve", "initial", "reject", "unchanged", "record-gap", "basis"]
            and [s["status"] for s in steps] == [201, 200, 200, 409, 200, 201, 200]
            and steps[3]["code"] == "AUDIT_POPULATION_OUTCOME_GAP"
            and steps[3]["source_id"] == steps[2]["ids"][0] and len(steps[2]["ids"]) == 1
            and steps[2]["ids"] == ids[:1] and steps[3]["message"] == GAP
            and [s["actor"] for s in steps] == ["internal-auditor", "audit-reviewer"] + ["internal-auditor"]*5
            and [s.get("version") for s in steps] == [1, 2, None, None, 2, 3, 3]
            and [s.get("expected_version") for s in steps] == [0, 1, None, 2, None, 2, None]
            and steps[4]["samples"] == [] and steps[4]["evidence_pack"] is None, "gap assertions")
    require(steps[5]["missing"] == ["failed"] and steps[6]["gap_id"] == steps[5]["gap_id"]
            and steps[5]["gap_id"], "missing history")
    writes = check["writes"][:4]
    require(len(writes) == 4 and "match" not in writes[0], "write count")
    for req, status, match in zip(writes, [201, 200, 409, 201], [None, '"1"', '"2"', '"2"'], strict=True):
        require(req["status"] == status and req.get("match") == match and req["key"]
                and "failure" not in req and json.loads(req["body"]), "write contract")
    api = origin + "/api/v1/audit/plans"
    base = api + "/" + plan_id
    require([w["url"] for w in writes] == [api, base+"/approval", base+"/samples", base+"/population-gaps"]
            and len({w["key"] for w in writes}) == 4, "wrong endpoint or reused key")
    require(json.loads(writes[3]["body"]) == {"note": "請補足失敗及拒絕事件"}, "gap note")
    create = json.loads(writes[0]["body"])
    require(create["title"] == title and create["reviewer_id"] == REVIEWER and create["kind"] == "annual"
            and all(create[k] == world["scope"][k] for k in ("period_start", "period_end", "scopes")),
            "wrong create request")
    require(json.loads(writes[1]["body"]) == {"note": "合成核定"}, "wrong approval")
    require(all(create[k].strip() for k in ("legal_entity", "sampling_method", "resources",
                                            "schedule", "exclusion_reason")), "planning fields")
    require(json.loads(writes[2]["body"]) == dict(source_event_id=ids[0], collection_minutes=10,
                                                   selection_reason="合成選樣"), "wrong sample")


    recovery = check["steps"][7:]
    require([s["action"] for s in recovery] == ["supplement", "sample", "sample", "sample",
                                                 "recovered-lock", "retained"]
            and all(s["actor"] == "internal-auditor" for s in recovery)
            and [s["status"] for s in recovery] == [200, 201, 201, 201, 200, 200]
            and [s.get("version") for s in recovery] == [None,4,5,6,7,7]
            and recovery[0]["ids"] == ids and recovery[-1]["gap_id"] == steps[5]["gap_id"]
            == plan["population_gaps"][0]["id"] and plan["population_gaps"][0]["missing_outcomes"] == ["failed"]
            and plan["sample_lock"]["lock_version"] == 7, "missing recovered history")
    require([s["source"]["id"] for s in plan["samples"]] == ids and
            [s["id"] for s in plan["samples"]] == plan["evidence_pack"]["sample_ids"]
            == [s["sample_id"] for s in recovery[1:4]], "incomplete recovery")
    require(len(check["writes"]) == 8 and len({w["key"] for w in check["writes"]}) == 8, "recovery count")
    for i, req in enumerate(check["writes"][4:]):
        require(req["match"] == f'"{3+i}"' and req["key"] and "failure" not in req
                and recovery[1+i]["expected_version"] == 3+i and req["status"] == recovery[1+i]["status"]
                and req["url"] == base + ("/samples" if i < 3 else "/evidence-pack"), "recovery write")
        body = json.loads(req["body"])
        require(body["source_event_id"] == ids[i] if i < 3 else body == {"note":"合成缺口已補足"}, "recovery body")


def read_bound(folder, channel, run_id, tool, digest):
    raw = (folder / "receipt.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, "console receipt digest")
    trace = json.loads(raw)
    require(re.fullmatch("[0-9a-f]{40}", tool) and tool != PRODUCT and
            trace["binding"] == dict(product=PRODUCT, tool=tool, channel=channel, run_id=run_id,
                                     tenant_id=TENANT), "wrong run or revision")
    brand = {"chrome": "Google Chrome", "msedge": "Microsoft Edge"}[channel]
    require(trace["platform"] == ("win32" if channel == "msedge" else "linux")
            and trace["headed"] is (channel == "msedge") and trace["os_version"]
            and re.fullmatch(r"http://127[.]0[.]0[.]1:[1-9]\d{3,4}", trace["origin"]), "wrong host")
    data = (folder / "audit-world.json").read_bytes()
    world = json.loads(data)
    require(trace["world_sha256"] == hashlib.sha256(data).hexdigest()
            and world["binding"] == trace["binding"], "mixed fixture")
    return trace, world, brand


PHASES = [PILOT, "change", "field", "normal"]
ROWS = [f"UC-20-{letter}-{case}" for letter in "ABC" for case in ("N01", "E01", "E02")] + [
    "S20.1", "S20.2", "S20.3"]
SOURCES = [[3], [0], [1], [3], [2], [2], [3], [2], [2], [0], [2, 3], [2, 3]]


FLOW = {"field": [ROWS[5], ROWS[4], ROWS[7], ROWS[8]], "normal": [ROWS[0], ROWS[3], ROWS[6], ROWS[11]]}


def results(checks):
    targets = manifest()
    require(list(targets) == ROWS and all(all(row) for row in targets.values()), "invalid manifest")
    # Each screen state belongs to the plan that actually exhibits it.
    screen_phases = {"S20.2": ["normal", "field", "field"],
                     "S20.3": ["field", "field", "normal", "normal"]}
    rows = []
    for name, phases in zip(ROWS, SOURCES, strict=True):
        row = dict(id=name, result="passed", evidence=[])
        for width in WIDTHS:
            subset = [c for c in checks if c["width"] == width and c["id"] in [PHASES[i] for i in phases]]
            skipped = [c for c in subset if c["result"] == "not_run"]
            for check in subset:
                order = FLOW.get(check["id"], [])
                if check["result"] == "failed" and name in order and order.index(name) > order.index(check["active"]):
                    skipped.append(dict(reason=f"缺少 {check['active']} 成功後的計畫資料，停在 {check['stage']}"))
            if skipped:
                require(all(c["reason"].strip() for c in skipped), "missing not_run reason")
                if row["result"] != "failed":
                    row.update(result="not_run", reason=f"{width} {skipped[0]['reason']}")
                row["evidence"].append(dict(width=width, files=[]))
                continue
            files = []
            required = screen_phases.get(name, [PHASES[phases[0]]] * len(targets[name]))
            for text, phase in zip(targets[name], required, strict=True):
                matches = [s["file"] for c in subset if c["id"] == phase
                           for s in c["shots"] if text in s["expected"]]
                if len(matches) != 1:
                    row.update(result="failed", reason=f"{width} 缺少或重複畫面斷言 {text}")
                files.extend(matches)
            for check in subset:
                if check["result"] == "failed" and check["active"] == name:
                    row.update(result="failed", reason=f"{width} {check['id']} {check.get('stage')} 執行失敗")
            row["evidence"].append(dict(width=width, files=files))
        rows.append(row)
    return rows


def coverage(trace):
    checks = trace["checks"]
    require([(c["id"], c["width"]) for c in checks] ==
            [(phase, w) for w in WIDTHS for phase in PHASES], "coverage")
    require(all(c["result"] == "passed" for c in checks), "incomplete browser flow")
    require(trace["rows"] == results(checks) and all(r["result"] == "passed" for r in trace["rows"]),
            "incomplete or mixed rows")


def verify(folder, *args):
    trace, world, brand = read_bound(folder, *args)
    verify_matrix(folder, trace, world, brand)


def verify_matrix(folder, trace, world, brand):
    coverage(trace)
    checks = trace["checks"]
    require(len(world["plans"]) == len(checks) and set(world["plans"]) == {c["plan_id"] for c in checks}
            and len({c["version"] for c in checks}) == 1, "mixed browser or plans")
    for check in checks:
        verify_check(folder, trace, world, brand, check)


def verify_check(folder, trace, world, brand, check):
    if check["id"] == PILOT:
        require(len(check["shots"]) == 6, "missing gap screenshot")
    width = check["width"]
    require(all(req["method"] == "POST" for req in check["writes"]), "write method")
    require(check["result"] == "passed" and check["brand"] == brand and check["height"] == 900
            and check["version"] and check["locale"] == "zh-TW" and check["timezone"] == "Asia/Taipei",
            "browser or result")
    if check["id"] == PILOT:
        verify_gap(check, world, trace["origin"])
    else:
        verify_scenario(check, world, trace["origin"])
    for i, shot in enumerate(check["shots"]):
        screenshot(folder, shot, width, f"{check['id']}-{width}-{i}.png", shot["expected"])


def verify_replay(lost, retry):
    require(lost.get("failure") and "status" not in lost and lost["upstream_status"] == 201
            and retry["status"] == 201 and "failure" not in retry
            and all(lost[k] == retry[k] for k in ("key", "url", "match", "body")), "replay mismatch")


def verify_read(step, action):
    actor = "audit-reviewer" if action == "returned" else "internal-auditor"
    require((step["action"], step["actor"], step["status"]) == (action, actor, 200), action)


def verify_scenario(check, world, origin):
    phase, width = check["id"], check["width"]
    plan = world["plans"][check["plan_id"]]
    require(plan["title"] == f"合成{phase} {world['binding']['run_id']} {width}"
            and plan["tenant_id"] == TENANT and plan["lead_id"] == LEAD
            and plan["reviewer_id"] == plan["approval"]["actor_id"] == REVIEWER
            and plan["approval"]["scope_sha256"] == plan["scope_sha256"], "wrong plan")
    api = origin + "/api/v1/audit/plans"
    base = api + "/" + plan["id"]
    steps = check["steps"]
    writes = check["writes"]
    lead, reviewer, owner = "internal-auditor", "audit-reviewer", "audit-finance-owner"
    commands = iter(writes)
    events = iter(steps)
    keys = set()

    def read(action):
        step = next(events)
        verify_read(step, action)
        return step

    def post(action, path, prior, status=201, actor=lead, *, url=None, version=None):
        req, step = next(commands), next(events)
        require(req["url"] == (url or base + path) and req["key"] and req["key"] not in keys
                and req.get("match") == (f'"{prior}"' if prior else None)
                and req["status"] == status and "failure" not in req, action)
        keys.add(req["key"])
        require((step["action"], step["expected_version"], step["version"], step["status"], step["actor"])
                == (action, prior, version or prior+1, status, actor), action)
        body = json.loads(req["body"])
        require(body and isinstance(body, dict), action)
        return body

    if phase == "change":
        prior = world["plans"][plan["supersedes_plan_id"]]
        require(prior["title"] == f"合成抽樣 {world['binding']['run_id']} {width}" and prior["version"] == 7,
                "wrong predecessor")
        request = post("amend", "", 7, url=api+"/"+prior["id"]+"/amendments", version=1)
        require(request["resource_impact"] == plan["resource_impact"] == "增派一組查核人員"
                and plan["resources"] == "增派查核組", "amendment")
    else:
        request = post("create", "", 0, url=api)
    require(all(request[k] == plan[k] and request[k] for k in (
        "title", "reviewer_id", "period_start", "period_end", "scopes", "legal_entity", "resources",
        "sampling_method", "schedule", "exclusion_reason")), "plan fields")
    require(post("approve", "/approval", 1, 200, reviewer) == {"note":"合成核定"}, "approval")
    if phase == "field":
        access, = plan["access_requests"]
        require(read("hidden")["ids"] == [] and access["state"] == "approve"
                and access["decision"]["request_sha256"] == access["sha256"], "restricted")
        post("申請限目的調閱權限", "/access-requests", 2)
        post("核定調閱申請", "/access-requests/"+access["id"]+"/decision", 3, 200, "compliance-supervisor")
        require(read("authorized")["ids"] == [world["inputs"]["restricted"]["id"]], "grant")
        lost = next(commands)
        verify_replay(lost, writes[5])
        require(lost["match"] == '"4"' and next(events)["action"] == "lost-response"
                and read("read-back")["version"] == 5 and steps[8]["replayed"] is True, "recovery")
        replay = post("replay", "/workpapers", 4)
        paper, = plan["workpapers"]
        require(replay["missing_evidence"] == paper["missing_evidence"] == [
            {"kind":"signature", "status":"not_found"}] and paper["sample_ids"] == [], "missing signature")
        post("回覆底稿", "/workpapers/"+paper["id"]+"/responses", 5, actor=owner)
        require(paper["responses"][0]["evidence_status"] == "original_not_found", "missing reply")
    else:
        ids = [r["id"] for r in world["originals"]]
        require(read("supplement")["ids"] == ids and len(plan["samples"]) == 3, "sources")
        for i, sample in enumerate(plan["samples"]):
            body = post("sample", "/samples", 2+i)
            require(body["source_event_id"] == sample["source"]["id"] == ids[i]
                    and steps[3+i]["sample_id"] == sample["id"]
                    and steps[3+i]["source_sha256"] == sample["source_sha256"], "sample")
        if phase == "normal":
            post("lock", "/evidence-pack", 5, 200)
            require(read("reload")["pack_sha256"] == plan["evidence_pack"]["sha256"], "pack")
            for sample in plan["samples"]:
                step = read("original")
                require(step["readonly"] is True and step["sample_id"] == sample["id"]
                        and step["snapshot"]["source_sha256"] == sample["source_sha256"], "readonly")
            paper, = plan["workpapers"]
            require(post("新增底稿", "/workpapers", 6)["sample_ids"] == paper["sample_ids"]
                    == plan["evidence_pack"]["sample_ids"], "coverage")
    if phase != "change":
        finding = plan["findings"][0]
        path = "/findings/" + finding["id"]
        start = 6 if phase == "field" else 7
        require(post("指派分級缺失", "/findings", start)["workpaper_id"] == finding["workpaper_id"]
                == paper["id"], "finding")
        post("提交改善證據", path+"/remediation", start+1, 200, owner)
        if phase == "field":
            blocked, event = next(commands), next(events)
            require(event["action"] == "提交獨立複查" and event["actor"] == reviewer
                    and event["code"] == "AUDIT_OPERATING_PROOF_REQUIRED" and event["expected_version"] == 8
                    and blocked["url"] == base+path+"/review" and blocked["match"] == '"8"'
                    and event["status"] == blocked["status"] == 409 and "failure" not in blocked
                    and blocked["key"] and blocked["key"] not in keys
                    and json.loads(blocked["body"])["decision"] == "close", "missing proof rejection")
            keys.add(blocked["key"])
        body = post("提交獨立複查", path+"/review", start+2, 200, reviewer)
        review, = finding["reviews"]
        submission, = finding["submissions"]
        require(review["actor_id"] == REVIEWER and submission["actor_id"] == finding["owner_id"]
                and body["submission_sha256"] == submission["sha256"] == review["submission_sha256"], "review")
        if phase == "field":
            require(read("returned")["version"] == 9, "return readback")
            extension, = finding["extensions"]
            require(finding["state"] == "returned" and review["unmet_conditions"] == ["補交新控制期間與附件"]
                    and not submission.get("evidence_asset_ids"), "incomplete proof")
            post("送出展延申請", path+"/extensions", 9, actor=owner)
            post("送出展延核定", path+"/extensions/"+extension["id"]+"/decision", 10, 200, reviewer)
            require(extension["decision"]["decision"] == "approve" and extension["decision"]["actor_id"] == REVIEWER
                    and extension["due_on"] == finding["due_on"] < extension["requested_due_on"], "extension")
        else:
            assets = world["inputs"]["assets"]
            offset = 3 * WIDTHS.index(width)
            require(len(set(assets)) == len(assets) == 9 and submission["evidence_asset_ids"] == [assets[offset]],
                    "distinct evidence assets")
            original, = review["recheck_originals"]
            require(original["captured_by"] == REVIEWER and finding["state"] == "closed"
                    and original["snapshot"]["id"] == body["recheck_sample_ids"][0]
                    and submission["evidence_asset_ids"], "independent close")
            report, = plan["report_history"]
            post("留存董事會報告", "/reports", 10)
            require(len(plan["report_deliveries"]) == 2 and not report.get("interim"), "report")
            for i, stage in enumerate(["sent", "received"]):
                delivery = plan["report_deliveries"][i]
                data = post(["董事會登錄送件", "董事會登錄收件"][i], "/report-deliveries", 11+i)
                require(data["stage"] == delivery["stage"] == stage and delivery["channel"] == "board"
                        and data["report_sha256"] == delivery["report_sha256"] == report["report_sha256"]
                        and data["asset_id"] == delivery["asset_id"] == assets[offset+1+i], "receipt")
            post("建立再發關聯缺失", path+"/recurrence", 13)
            require(plan["findings"][1]["related_finding_id"] == finding["id"]
                    and plan["findings"][1]["state"] == "open", "recurrence")
    require(next(commands, None) is None and next(events, None) is None
            and plan["version"] == {"field":11, "normal":14, "change":5}[phase], "extra command")


if __name__ == "__main__":
    folder = Path("evidence").resolve()
    if sys.argv[1:] == ["_serve"]:
        serve()
    elif sys.argv[1] == "--verify":
        verify(folder, *sys.argv[2:])
    else:
        sys.exit(collect(Path("product").resolve(), folder, *sys.argv[1:]))
