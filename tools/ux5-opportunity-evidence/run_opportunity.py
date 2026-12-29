"""UC-11 synthetic evidence. Only collect runs the hosted browser."""
import argparse
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import runpy
import struct
import subprocess
import sys
from uuid import uuid4
import zlib

PRODUCT = "9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6"
HERE = Path(__file__).resolve().parent
DRIVER = HERE / "opportunity.mjs"
TARGET = dict(os="win32", channel="msedge", width=1440, height=900, locale="zh-TW", zone="Asia/Taipei")
GAPS = {"F-E01": "UX5-REFUND-DEV-6", "F-E02": "UX5-REFUND-DEV-6", "F-E04": "UX5-SUBSCRIPTION"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def identity(product, tool, run, attempt):
    require(all(re.fullmatch("[0-9a-f]{40}", s) for s in (product, tool)) and product != tool, "product/tool SHA")
    require(all(re.fullmatch("[1-9][0-9]*", s) for s in (run, attempt)), "run/attempt")
    return dict(product=product, tool=tool, run=run, attempt=attempt, target=TARGET)


def checkouts(meta):
    for folder in ("product", "tool"):
        def git(*args):
            return subprocess.check_output(["git", "-C", folder, *args], text=True).strip()
        require(git("rev-parse", "HEAD") == meta[folder], folder + " checkout")
        require(not git("status", "--porcelain", "--untracked-files=all"), folder + " dirty")
    require(HERE == Path("tool/tools/ux5-opportunity-evidence").resolve(), "tool location")


def next_batch(controls, effective):
    """Advance only the fixture clock and deliver a new upstream S01 signal."""
    now = datetime.fromisoformat(effective) + timedelta(hours=1)
    controls.s.service("M10", "service")._clock = lambda: now
    events = controls.inputs.signal_records
    sample = next(row for row in events.values() if row.source == "S01")
    event = replace(sample, id=str(uuid4()), customer_id=str(uuid4()), occurred_at=now,
                    consent_evidence_id=str(uuid4()), campaign="合成新批次")
    events[event.id] = event
    return event.id


def bridge():
    # Reuse the product's UC-11 fixture. Its stdio loop normally serializes
    # response.json(), losing the original bytes. Give it EOF, then use the
    # same composed app with a TestClient that preserves HTTP response text.
    sys.path[:0] = [str(Path.cwd()), str(Path("apps/api/src").resolve())]
    os.environ["LONGHAO_DECISION_SQLITE_PATH"] = ":memory:"
    incoming, sys.stdin = sys.stdin, io.StringIO()
    try:
        fixture = runpy.run_path("apps/admin/tests/opportunity_bridge.py")
    finally:
        sys.stdin = incoming
    with fixture["TestClient"](fixture["client"].app, raise_server_exceptions=False) as client:
        controls = fixture["Controls"](client)
        require(controls.inputs.is_fake, "requires synthetic source provider")
        for line in incoming:
            message = json.loads(line)
            name = message.get("control")
            if name:
                args = message["args"]
                if name == "next_batch":
                    value = next_batch(controls, *args)
                else:
                    require(name in {"member", "feed", "undecided", "stop", "complaint", "solve", "reassess"}, "fixture")
                    value = getattr(controls, name)(*args)
                result = {"value": value}
            else:
                path = message["path"]
                require(path.startswith(("/api/v1/", "/internal/platform/", "/health")) and "://" not in path, "local HTTP")
                response = client.request(message["method"], path, headers=message["headers"],
                                          content=message["body"], follow_redirects=False)
                result = {"status": response.status_code, "raw": response.content.decode("utf-8"),
                          "headers": {k: v for k, v in response.headers.items()
                                      if k in ("etag", "idempotency-replayed", "content-type", "x-correlation-id")}}
            print(json.dumps(result), flush=True)


def unique_object(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "duplicate JSON key")
    return result


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def encoded(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def png(path):
    """Check the actual 8-bit Playwright raster, including chunk CRCs and scanlines."""
    data = path.read_bytes()
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "PNG signature")
    pos, compressed, stride = 8, bytearray(), 0
    while pos < len(data):
        n, tag = struct.unpack_from(">I4s", data, pos)
        start = pos + 8
        end = start + n
        require(end + 4 <= len(data) and zlib.crc32(data[pos+4:end]) == int.from_bytes(data[end:end+4], "big"), "PNG CRC")
        payload = data[start:end]
        if tag == b"IHDR":
            require(pos == 8 and n == 13, "PNG header")
            w, h, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            require((w, h, depth, compression, filtering, interlace) == (1440, 900, 8, 0, 0, 0)
                    and color in (2, 6), "PNG viewport")
            stride = w * (3 if color == 2 else 4) + 1
        elif tag == b"IDAT":
            compressed.extend(payload)
        elif tag == b"IEND":
            require(end + 4 == len(data) and not n, "PNG trailer")
            break
        pos = end + 4
    else:
        raise ValueError("missing PNG trailer")
    decoder = zlib.decompressobj()
    pixels = decoder.decompress(compressed, stride * 900 + 1)
    require(stride and decoder.eof and not decoder.unused_data and len(pixels) == stride * 900
            and all(f <= 4 for f in pixels[::stride]), "PNG scanlines")


def evaluate(traces):
    result = subprocess.run(["node", DRIVER, "evaluate"], input=encoded(traces), stdout=subprocess.PIPE, check=True)
    rows = json.loads(result.stdout)
    ledger = read(HERE.parents[1] / "project/reviews/2026-12-15-ux5/screen-acceptance.json")
    targets = [(s["screen_id"], state["state"]) for s in ledger["screens"]
               if s["owner_task_id"] == "UX5-OPPORTUNITY" for state in s["specific_states"]]
    require(len(targets) == 14 and targets == [(r["screen"], r["state"]) for r in rows], "screen targets")
    return rows


def summarize(root, meta):
    require(read(root / "run.json") == meta, "run/product/tool/target mismatch")
    driver = read(root / "driver.json")
    require(driver["meta"] == meta, "driver binding")
    errors = []
    if driver["exit"] != 0 or driver["error"]:
        errors.append(f"driver exit {driver['exit']} {driver['error']}")
    browser = read(root / "browser.json") if (root / "browser.json").exists() else None
    if not browser:
        errors.append("缺少瀏覽器原件")
    else:
        require(browser["meta"] == meta and browser["os"] == "win32" and browser["executable"] == "msedge.exe"
                and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", browser["version"]), "browser target")
    traces = {}
    files = {}
    for path in sorted(root.iterdir()):
        require(path.is_file() and not path.is_symlink(), "file type")
        if path.name in ("receipt.json", "report.md"):
            continue
        files[path.name] = digest(path)
        if path.name in ("driver.json", "browser.json", "run.json") or path.suffix == ".png":
            continue
        require(path.suffix == ".json", "unexpected file")
        trace = read(path)
        require(trace["meta"] == meta and trace["id"] == path.stem, "state binding " + path.name)
        require("issue" not in trace or (trace["issue"]["kind"] in ("not_run", "failed", "tool_error")
                and trace["issue"]["reason"].strip()), "invalid issue")
        traces[path.stem] = trace
    rows = evaluate(traces)
    require(set(traces) <= {row["id"] for row in rows}, "unknown state")
    seen = set()
    for row in rows:
        name = row["id"]
        row["images"] = []
        trace = traces.get(name)
        if trace is None:
            continue
        row["trace"] = name + ".json"
        for shot in trace["shots"]:
            filename = shot["file"]
            require(re.fullmatch(name + r"-[a-z]+\.png", filename) and filename not in row["images"], "image name")
            row["images"].append(filename)
            try:
                require(files.get(filename) == shot["sha256"] and files[filename] not in seen, "digest/duplicate")
                png(root / filename)
                seen.add(files[filename])
            except (ValueError, struct.error, zlib.error, OSError) as exc:
                fault = f"{filename} {exc}"
                errors.append(fault)
                row.update(status="tool_error", reason=" / ".join(filter(None, (row["reason"], fault))))
        failure = name + "-failure.png"
        if failure in files:
            row["images"].append(failure)
            if row["status"] == "passed":
                errors.append("unexpected failure screenshot " + name)
                row.update(status="tool_error", reason=errors[-1])
    if {f for f in files if f.endswith(".png")} != {f for row in rows for f in row["images"]}:
        errors.append("未綁定截圖")
    counts = {s: sum(row["status"] == s for row in rows) for s in ("passed", "failed", "not_run", "tool_error")}
    return dict(meta=meta, browser=browser, rows=rows, counts=counts, gaps=GAPS, files=files, errors=errors)


def report(receipt):
    m, counts = receipt["meta"], receipt["counts"]
    lines = ["# UX5-OPPORTUNITY · S11 Windows Edge 1440×900 繁中合成原件", "",
             f"產品 {m['product']}　工具 {m['tool']}　執行 {m['run']} 第 {m['attempt']} 次", "",
             f"實跑 {counts['passed'] + counts['failed']}，通過 {counts['passed']}，失敗 {counts['failed']}，"
             f"未執行 {counts['not_run']}，工具錯誤 {counts['tool_error']}。", "",
             "僅供母卡逐圖獨審。未驗 PostgreSQL、實際外部供應者、正式政策或全流程。"
             "F-E01／F-E02 仍交 UX5-REFUND-DEV-6，F-E04 交 UX5-SUBSCRIPTION。", "",
             *receipt["errors"], "", "|畫面|狀態|結果|原件|未滿足條件|", "|---|---|---|---|---|"]
    for row in receipt["rows"]:
        links = ([row["trace"]] if "trace" in row else []) + row["images"]
        originals = " ".join(f"[{f}]({f})" for f in links)
        reason = " ".join(row["reason"].splitlines()).replace("|", "／")
        lines.append(f"|{row['screen']}|{row['state']}|{row['status']}|{originals}|{reason}|")
    lines += ["", "逐項斷言和原件 SHA-256 見 receipt.json。驗證時從同次 Collect 日誌取得摘要。", "",
              "~~~sh", f"python -B tools/ux5-opportunity-evidence/run_opportunity.py verify --output evidence "
              f"--product-sha {m['product']} --tool-sha {m['tool']} --run {m['run']} --attempt {m['attempt']} "
              '--sha256 "$CONSOLE_SHA256"', "~~~", ""]
    return "\n".join(lines).encode()


def package(root, meta):
    receipt = summarize(root, meta)
    page = report(receipt)
    receipt["report"] = sha256(page).hexdigest()
    return encoded(receipt), page


def verify(root, meta, expected):
    path = root / "receipt.json"
    require(re.fullmatch("[0-9a-f]{64}", expected) and digest(path) == expected, "console SHA256")
    raw, page = package(root, meta)
    require(path.read_bytes() == raw, "receipt differs from evidence")
    require((root / "report.md").read_bytes() == page, "report digest")
    receipt = read(path)
    print(receipt["counts"], receipt["errors"])
    for row in receipt["rows"]:
        print(row["screen"], row["state"], row["status"], row["reason"])
    if receipt["errors"] or receipt["counts"]["tool_error"]:
        return 2
    return 0 if receipt["counts"]["passed"] == 14 else 1


def collect(root, meta):
    require(sys.platform == "win32" and os.getenv("GITHUB_ACTIONS") == "true", "hosted Windows only")
    require(meta["run"] == os.environ["GITHUB_RUN_ID"] and meta["attempt"] == os.environ["GITHUB_RUN_ATTEMPT"], "run")
    root.mkdir(parents=True, exist_ok=False)
    (root / "run.json").write_bytes(encoded(meta))
    status, error = None, ""
    try:
        checkouts(meta)
        status = subprocess.run(["node", DRIVER, "collect", root, sys.executable], cwd="product").returncode
        checkouts(meta)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        error = str(exc)
    (root / "driver.json").write_bytes(encoded(dict(meta=meta, exit=status, error=error)))
    raw, page = package(root, meta)
    (root / "report.md").write_bytes(page)
    (root / "receipt.json").write_bytes(raw)
    expected = sha256(raw).hexdigest()
    print("Receipt SHA256", expected, flush=True)
    return verify(root, meta, expected)


def main():
    if sys.argv[1:] == ["bridge"]:
        return bridge()
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["collect", "verify"])
    parser.add_argument("--product-sha", default=PRODUCT)
    parser.add_argument("--tool-sha", required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--output", type=Path, default=Path("evidence"))
    parser.add_argument("--sha256")
    args = parser.parse_args()
    meta = identity(args.product_sha, args.tool_sha, args.run, args.attempt)
    if args.command == "collect":
        return collect(args.output.resolve(), meta)
    require(args.sha256, "need console SHA256")
    return verify(args.output.resolve(), meta, args.sha256)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("Evidence tool error:", type(exc).__name__, str(exc), file=sys.stderr)
        sys.exit(2)
