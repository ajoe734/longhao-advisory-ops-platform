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
    return {row[0]: row[4].split(",") for line in (HERE / "README.md").read_text(encoding="utf8").splitlines()
            if line.startswith(("|UC-", "|S20.")) for row in [line.strip("|").split("|")]}


def serve():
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
        require(server.returncode == 0, "fixture shutdown")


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
    trace["world_sha256"] = hashlib.sha256(world).hexdigest()
    receipt.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf8")
    print("Receipt SHA256", hashlib.sha256(receipt.read_bytes()).hexdigest())
    return result.returncode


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
    plan = world["plans"][plan_id]
    title = f"合成抽樣 {world['binding']['run_id']} {check['width']}"
    require(plan["title"] == title and plan["lead_id"] == LEAD and plan["tenant_id"] == TENANT
            and plan["reviewer_id"] == plan["approval"]["actor_id"] == REVIEWER
            and plan["version"] == 3 and plan["samples"] == [] and plan["evidence_pack"] is None,
            "unrelated or mutated plan")
    ids = [r["id"] for r in world["originals"]]
    require(len(set(ids)) == 3 and [r["outcome"] for r in world["originals"]] ==
            ["success", "failed", "denied"], "wrong upstream data")
    steps = check["steps"]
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
    writes = check["writes"]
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


def verify(folder, channel, run_id, tool, digest):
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
    checks = trace["checks"]
    require([(c["id"], c["width"]) for c in checks] == [(PILOT, w) for w in WIDTHS], "coverage")
    require(len(world["plans"]) == len(WIDTHS) and set(world["plans"]) == {c["plan_id"] for c in checks}
            and len({c["version"] for c in checks}) == 1, "mixed browser or plans")
    for check in checks:
        width = check["width"]
        require(check["result"] == "passed" and check["brand"] == brand and check["height"] == 900
                and check["version"] and check["locale"] == "zh-TW" and check["timezone"] == "Asia/Taipei",
                "browser or result")
        verify_gap(check, world, trace["origin"])
        for i, (shot, expected) in enumerate(zip(check["shots"], manifest()[PILOT], strict=True)):
            screenshot(folder, shot, width, f"{width}-{i}.png", expected)


if __name__ == "__main__":
    folder = Path("evidence").resolve()
    if sys.argv[1:] == ["_serve"]:
        serve()
    elif sys.argv[1] == "--verify":
        verify(folder, *sys.argv[2:])
    else:
        sys.exit(collect(Path("product").resolve(), folder, *sys.argv[1:]))
