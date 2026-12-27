"""Hosted UC-20 collector and offline receipt verifier."""
import hashlib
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


def collect(repo, output, channel, run_id, tool):
    sys.path.insert(0, str(repo / "tests/e2e/ux5_uat"))
    import run

    binding = dict(product=PRODUCT, tool=tool, channel=channel, run_id=run_id, tenant_id=run.receipt.TENANT)
    output.mkdir(parents=True)
    (repo / "audit-binding.json").write_text(json.dumps(binding), encoding="utf8")
    env = run.environment()
    with run.fixture(repo, env, {}) as origin:
        result = subprocess.run(["node", HERE / "audit.mjs", origin, output], cwd=repo,
                                input=json.dumps(dict(binding=binding, widths=WIDTHS)), text=True, env=env)
    receipt = output / "receipt.json"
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


def verify_gap(check):
    steps = check["steps"]
    require([s["action"] for s in steps] == ["create", "approve", "initial", "reject", "unchanged"]
            and [s["status"] for s in steps] == [201, 200, 200, 409, 200]
            and steps[3]["code"] == "AUDIT_POPULATION_INSUFFICIENT"
            and steps[3]["source_id"] == steps[2]["ids"][0] and len(steps[2]["ids"]) == 2
            and steps[4]["version"] == 2, "gap assertions")
    writes = check["writes"]
    require(len(writes) == 3 and "match" not in writes[0], "write count")
    for req, status, match in zip(writes, [201, 200, 409], [None, '"1"', '"2"'], strict=True):
        require(req["status"] == status and req.get("match") == match and req["key"]
                and "failure" not in req and json.loads(req["body"]), "write contract")
    create = json.loads(writes[0]["body"])
    require(all(create[k].strip() for k in ("legal_entity", "sampling_method", "resources",
                                            "schedule", "exclusion_reason")), "planning fields")
    require(json.loads(writes[2]["body"])["source_event_id"] == steps[3]["source_id"], "wrong sample")


def verify(folder, channel, run_id, tool, digest):
    raw = (folder / "receipt.json").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, "console receipt digest")
    trace = json.loads(raw)
    require(re.fullmatch("[0-9a-f]{40}", tool) and tool != PRODUCT and
            trace["binding"] == dict(product=PRODUCT, tool=tool, channel=channel, run_id=run_id,
                                     tenant_id=TENANT), "wrong run or revision")
    brand = {"chrome": "Google Chrome", "msedge": "Microsoft Edge"}[channel]
    checks = trace["checks"]
    require([(c["id"], c["width"]) for c in checks] == [(PILOT, w) for w in WIDTHS], "coverage")
    for check in checks:
        width = check["width"]
        require(check["result"] == "passed" and check["brand"] == brand and check["height"] == 900
                and check["version"] and check["locale"] == "zh-TW" and check["timezone"] == "Asia/Taipei",
                "browser or result")
        verify_gap(check)
        for i, (shot, expected) in enumerate(zip(check["shots"], manifest()[PILOT], strict=True)):
            screenshot(folder, shot, width, f"{width}-{i}.png", expected)


if __name__ == "__main__":
    folder = Path("evidence").resolve()
    if sys.argv[1] == "--verify":
        verify(folder, *sys.argv[2:])
    else:
        sys.exit(collect(Path("product").resolve(), folder, *sys.argv[1:]))
