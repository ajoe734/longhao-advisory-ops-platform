"""S04 evidence of one merged product version. Only collect runs hosted Chrome."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import zlib

PRODUCT = "18fa6b77ae42e27f3bc12a7f709d011ba43b42c8"
HERE = Path(__file__).resolve().parent
DRIVER = HERE / "subscription.mjs"
LAYOUT_TEST = "apps/admin/tests/subscription-layout.test.mjs"
SIZES = ((1440, 900), (1280, 800))
CASE = "case matrix, decision drawer and change drawer stay readable and keyboard operable at {}x{}"
# The names passed to check() in the product's own test.
IMAGES = ("S04.1-list", "S04.1", "S04.2", "S04.2-unknown", "S04.2-denied", "S04.1-website-unknown",
          "S04.3-instruction-denied", "S04.3-instruction", "S04.3-rights-unavailable", "S04.3", "S04.3-termination",
          "S04.3-unknown", "S04.3-recovered")
TARGET = dict(os="win32", channel="chrome", sizes=[list(size) for size in SIZES], locale="zh-TW", zone="Asia/Taipei")
OWN = ("run.json", "driver.json", "browser.json", "layout.tap")
STATUSES = ("passed", "failed", "not_run", "tool_error")
# Everything this product is known not to pass, with the exact reason. README.md has the reproduction.
KNOWN_DEFECTS = {"denied": ("failed", "denied：有操作符合 轉派|轉授權角色接手")}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def identity(product, tool, run, attempt):
    require(product == PRODUCT, "product SHA is fixed to " + PRODUCT)
    require(re.fullmatch("[0-9a-f]{40}", tool) and tool != product, "tool SHA")
    require(all(re.fullmatch("[1-9][0-9]*", s) for s in (run, attempt)), "run/attempt")
    return dict(product=product, tool=tool, run=run, attempt=attempt, target=TARGET)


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


def checkouts(meta):
    for folder in ("product", "tool"):
        def git(*args):
            return subprocess.check_output(["git", "-C", folder, *args], text=True).strip()
        require(git("rev-parse", "HEAD") == meta[folder], folder + " checkout")
        require(not git("status", "--porcelain", "--untracked-files=all"), folder + " dirty")
    require(HERE == Path("tool/tools/ux5-subscription-windows").resolve(), "tool location")


def build_digest():
    """The layout test and the state captures have to load one and the same build."""
    dist = Path("product/apps/admin/dist")
    rows = [f"{path.relative_to(dist).as_posix()} {digest(path)}" for path in sorted(dist.rglob("*")) if path.is_file()]
    require("index.html" in {row.split()[0] for row in rows}, "admin build")
    return sha256("\n".join(rows).encode()).hexdigest()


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


def layout_rows(text, code):
    """Judge both sizes of the product's own test from its TAP. A skip is never a pass."""
    errors = []
    points = re.findall(r"^(ok|not ok) \d+ - (.*?)(?: # (SKIP|TODO)\b.*)?$", text, re.M)
    names = [CASE.format(*size) for size in SIZES]
    if not text.startswith("TAP version 13") or [name for _, name, _ in points] != names or not re.search(r"^1\.\.2$", text, re.M):
        errors.append("TAP 缺少或多出測試")
    found = {name: (word, mark) for word, name, mark in points}
    blocks = re.split(r"^# Subtest: ", text, flags=re.M)[1:]
    rows = []
    for (width, height), name in zip(SIZES, names, strict=True):
        word, mark = found.get(name, (None, None))
        block = next((part for part in blocks if part.startswith(name)), "")
        reason = re.search(r"^  error: (.*(?:\n    .*)*)", block, re.M)
        reason = " ".join(reason[1].removeprefix("|-").split()) if reason else ""
        if word is None:
            status, reason = "tool_error", "TAP 沒有此尺寸"
        elif mark:
            status, reason = "not_run", mark
        elif word == "ok":
            status, reason = "passed", ""
        else:
            status = "tool_error" if "browserType.launch" in block else "failed"
        rows.append(dict(size=f"{width}x{height}", test=name, status=status, reason=reason))
    states = [row["status"] for row in rows]
    expected = {"tests": 2, "pass": states.count("passed"), "skipped": states.count("not_run")}
    for key, value in expected.items():
        if re.findall(rf"^# {key} (\d+)$", text, re.M) != [str(value)]:
            errors.append(f"TAP 的 {key} 統計不符")
    if (code == 0) != all(state in ("passed", "not_run") for state in states):
        errors.append(f"TAP 與退出碼 {code} 不符")
    return rows, errors


def evaluate(traces):
    result = subprocess.run(["node", DRIVER, "evaluate"], input=encoded(traces), stdout=subprocess.PIPE, check=True)
    rows = json.loads(result.stdout)
    ledger = read(HERE.parents[1] / "project/reviews/2026-12-15-ux5/screen-acceptance.json")
    targets = [(screen["screen_id"], state["state"]) for screen in ledger["screens"]
               if screen["owner_task_id"] == "UX5-SUBSCRIPTION" for state in screen["specific_states"]]
    require(len(targets) == 13 and targets == [(row["screen"], row["state"]) for row in rows], "screen targets")
    return rows


def tool_error(row, reason):
    row.update(status="tool_error", reason="；".join(filter(None, (row["reason"], reason))))


def summarize(root, meta):
    require(read(root / "run.json") == meta, "run/product/tool/target mismatch")
    driver = read(root / "driver.json")
    require(driver["meta"] == meta, "driver binding")
    errors = [driver["error"]] if driver["error"] else []
    if driver["states_exit"] != 0:
        errors.append(f"補拍程式退出碼 {driver['states_exit']}")
    builds = driver["builds"]
    if len(builds) != 3 or len(set(builds)) != 1 or not re.fullmatch("[0-9a-f]{64}", builds[0]):
        errors.append("版面測試與補拍不是同一份建置")
    browser = read(root / "browser.json") if (root / "browser.json").exists() else None
    if browser is None:
        errors.append("缺少瀏覽器紀錄")
    else:
        require(browser["meta"] == meta and browser["os"] == "win32" and browser["channel"] == "chrome"
                and browser["executable"] == "chrome.exe" and re.fullmatch(r"\d+(\.\d+){3}", browser["version"]), "browser target")

    folder = "layout-" + meta["product"]
    files = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        require(not path.is_symlink() and (path.is_file() or name == folder), "file type " + name)
        if path.is_file() and name not in ("receipt.json", "report.md"):
            files[name] = digest(path)

    text = (root / "layout.tap").read_text(encoding="utf-8").replace("\r\n", "\n") if "layout.tap" in files else ""
    layout, faults = layout_rows(text, driver["layout_exit"])
    errors += faults
    owners, claims, images = {}, {}, set()

    def original(name, width, height):
        """None when this file is a sound original unlike any other, or what is wrong with it."""
        images.add(name)
        if name not in files:
            return "缺圖 " + name
        try:
            png(root / name, width, height)
        except (ValueError, struct.error, zlib.error) as exc:
            return f"{name} {exc}"
        if owners.setdefault(files[name], name) != name:
            return f"重複圖 {name} 與 {owners[files[name]]}"
        return None

    for row, (width, height) in zip(layout, SIZES, strict=True):
        row["images"] = []
        for image in IMAGES:
            name = f"{folder}/{image}-{width}.png"
            fault = original(name, width, height)
            sizes = re.findall(rf"^# {re.escape(image)} {width}x{height} page (\d+)/(\d+)$", text, re.M)
            if fault is None and (len(sizes) != 1 or int(sizes[0][0]) > int(sizes[0][1])):
                fault = "TAP 沒有 " + name
            row["images"].append(dict(name=image, file=name, sha256=files.get(name), fault=fault))
            # A failed or skipped test may stop early. Its missing images stay listed as missing.
            if fault and not (row["status"] in ("failed", "not_run") and name not in files):
                errors.append(fault)
                tool_error(row, fault)

    traces = {}
    for name in files:
        if name in OWN or name.endswith(".png"):
            continue
        require(re.fullmatch(r"[a-z]+\.json", name), "unexpected file " + name)
        trace = read(root / name)
        require(trace["meta"] == meta and trace["id"] == name[:-5], "state binding " + name)
        traces[trace["id"]] = trace
    states = evaluate(traces)
    require(set(traces) <= {row["id"] for row in states}, "unknown state")
    for row in states:
        for shot in row["shots"]:
            name = shot["file"]
            shared = name.startswith(folder + "/") and name.endswith("-1440.png")
            fault = "圖名 " + name
            if shared or re.fullmatch(re.escape(row["id"]) + r"-[a-z]+\.png", name):
                fault = original(name, 1440, 900)
                if fault is None and files[name] != shot["sha256"]:
                    fault = "摘要不符 " + name
                elif claims.setdefault(name, row["id"]) != row["id"]:
                    fault = f"{name} 已是 {claims[name]} 的原件"
            if fault:
                errors.append(fault)
                tool_error(row, fault)
        failure = row["id"] + "-failure.png"
        if failure in files:
            images.add(failure)
            row["failure"] = failure
            if row["status"] == "passed":
                errors.append("通過的狀態附有失敗截圖 " + failure)
                tool_error(row, errors[-1])
    if extra := sorted({name for name in files if name.endswith(".png")} - images):
        errors.append("未綁定截圖 " + "、".join(extra))

    counts = {kind: {s: sum(row["status"] == s for row in rows) for s in STATUSES} for kind, rows in (("layout", layout), ("states", states))}
    sound = not errors and not any(count["tool_error"] for count in counts.values())
    verdict = "failed" if any(count["failed"] for count in counts.values()) else \
        "incomplete" if any(count["not_run"] for count in counts.values()) else "passed"
    return dict(meta=meta, tool_check="passed" if sound else "failed",
                product_verdict=verdict if sound else "not_judged",
                browser=browser, build=builds[0] if builds else None, counts=counts, layout=layout, states=states, files=files, errors=errors)


WORDS = dict(passed="通過", failed="失敗", not_run="未執行", tool_error="工具錯誤", incomplete="未完成", not_judged="無法判定")


def report(receipt):
    m = receipt["meta"]
    def cell(value):
        return " ".join(str(value).split()).replace("|", "／")
    def total(count):
        return "，".join(f"{WORDS[s]} {count[s]}" for s in STATUSES)
    lines = ["# UX5-SUBSCRIPTION · S04 合併版 Windows Chrome 原件", "",
             f"產品 {m['product']}　工具 {m['tool']}　執行 {m['run']} 第 {m['attempt']} 次", "",
             f"工具檢查：{WORDS[receipt['tool_check']]}　產品判決：{WORDS[receipt['product_verdict']]}", "",
             f"版面測試：{total(receipt['counts']['layout'])}　專屬狀態：{total(receipt['counts']['states'])}", "",
             "回應全為合成資料。本收據不登錄 UX5-SUBSCRIPTION 的任何驗收。", ""]
    lines += ["- " + cell(error) for error in receipt["errors"]]
    lines += ["", "|尺寸|結果|圖|原因|", "|---|---|---|---|"]
    for row in receipt["layout"]:
        links = " ".join(f"[{image['name']}]({image['file']})" if image["sha256"] else image["name"] + "（缺）" for image in row["images"])
        lines.append(f"|{row['size']}|{WORDS[row['status']]}|{links}|{cell(row['reason'])}|")
    lines += ["", "|畫面|狀態|結果|原件|未符合處|", "|---|---|---|---|---|"]
    for row in receipt["states"]:
        links = [f"[{shot['name']}]({shot['file']})" for shot in row["shots"]] + ([f"[失敗畫面]({row['failure']})"] if "failure" in row else [])
        lines.append(f"|{row['screen']}|{row['state']}|{WORDS[row['status']]}|{' '.join(links)}|{cell(row['reason'])}|")
    for row in receipt["states"]:
        if row["status"] == "failed":
            lines += ["", f"重現 {row['screen']} {row['state']}（回應見 {row['id']}.json 的 calls）：", ""]
            lines += [f"{i}. {cell(step)}" for i, step in enumerate(row["steps"], 1)]
    return ("\n".join(lines) + "\n").encode()


def package(root, meta):
    receipt = summarize(root, meta)
    page = report(receipt)
    receipt["report"] = sha256(page).hexdigest()
    return encoded(receipt), page


def verify(root, meta, expected):
    """Recompute everything from the originals. The digest has to come from the job log."""
    path = root / "receipt.json"
    require(re.fullmatch("[0-9a-f]{64}", expected) and digest(path) == expected, "console SHA256")
    raw, page = package(root, meta)
    require(path.read_bytes() == raw, "receipt differs from evidence")
    require((root / "report.md").read_bytes() == page, "report digest")
    receipt = read(path)
    print("Tool check", receipt["tool_check"], "· product verdict", receipt["product_verdict"], receipt["counts"])
    for error in receipt["errors"]:
        print("Tool error:", error)
    for row in receipt["layout"] + receipt["states"]:
        print(row.get("size") or row["screen"] + " " + row["state"], row["status"], row["reason"])
    return receipt


def verdict(receipt, known):
    """0 when the product passed, or when known is set and it failed in exactly the registered way."""
    if receipt["tool_check"] != "passed":
        return 2
    found = {row.get("id") or row["size"]: (row["status"], row["reason"])
             for row in receipt["layout"] + receipt["states"] if row["status"] != "passed"}
    if not known:
        return 1 if found else 0
    if found != KNOWN_DEFECTS:
        print("::error::產品結果與已登記的缺陷不同", {key: (KNOWN_DEFECTS.get(key), found.get(key))
              for key in {*KNOWN_DEFECTS, *found} if KNOWN_DEFECTS.get(key) != found.get(key)})
        return 1
    for key, (status, reason) in found.items():
        print(f"::warning::產品判決仍為失敗。已登記的缺陷 {key} {WORDS[status]}：{reason}")
    return 0


def collect(root, meta):
    require(sys.platform == "win32" and os.getenv("GITHUB_ACTIONS") == "true", "hosted Windows only")
    require(meta["run"] == os.environ["GITHUB_RUN_ID"] and meta["attempt"] == os.environ["GITHUB_RUN_ATTEMPT"], "run")
    layout = root / ("layout-" + meta["product"])
    layout.mkdir(parents=True, exist_ok=False)
    (root / "run.json").write_bytes(encoded(meta))
    driver = dict(meta=meta, layout_exit=None, states_exit=None, builds=[], error="")
    try:
        checkouts(meta)
        driver["builds"].append(build_digest())
        env = {name: value for name, value in os.environ.items() if name != "UX5_SHA"}
        with (root / "layout.tap").open("wb") as tap:
            driver["layout_exit"] = subprocess.run(["node", "--test", "--test-reporter=tap", LAYOUT_TEST], cwd="product", stdout=tap,
                                                   env={**env, "SUBSCRIPTION_SCREENSHOTS": str(layout)}, timeout=600).returncode
        driver["builds"].append(build_digest())
        driver["states_exit"] = subprocess.run(["node", DRIVER, "collect", root, layout], cwd="product", timeout=900).returncode
        driver["builds"].append(build_digest())
        checkouts(meta)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        driver["error"] = f"{type(exc).__name__}: {exc}"
    (root / "driver.json").write_bytes(encoded(driver))
    raw, page = package(root, meta)
    (root / "report.md").write_bytes(page)
    (root / "receipt.json").write_bytes(raw)
    expected = sha256(raw).hexdigest()
    print("Receipt SHA256", expected, flush=True)
    return verify(root, meta, expected)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["collect", "verify", "verdict"])
    parser.add_argument("--product-sha", default=PRODUCT)
    parser.add_argument("--tool-sha", required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--output", type=Path, default=Path("evidence"))
    parser.add_argument("--sha256")
    parser.add_argument("--check-known-defects", action="store_true")
    args = parser.parse_args()
    meta = identity(args.product_sha, args.tool_sha, args.run, args.attempt)
    if args.command == "collect":
        receipt = collect(args.output.resolve(), meta)
    else:
        require(args.sha256, "need console SHA256")
        receipt = verify(args.output.resolve(), meta, args.sha256)
    # collect and verify only answer for the tool. verdict also answers for the product.
    if args.command == "verdict":
        return verdict(receipt, args.check_known_defects)
    return 0 if receipt["tool_check"] == "passed" else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("Evidence tool error:", type(exc).__name__, str(exc), file=sys.stderr)
        sys.exit(2)
