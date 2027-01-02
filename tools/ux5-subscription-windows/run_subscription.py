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

PRODUCT = "72ec973a42b4e3a4f9af4533e1ce490bb896a286"
CAPACITY_APP_ID = "00000000-0000-4000-8000-000000000001"
CAPACITY_ROUTE = f"/applications/{CAPACITY_APP_ID}"
CAPACITY_ROLE = "company-acceptor"
CAPACITY_READS = (
    f"/api/v1/subscriptions/applications/{CAPACITY_APP_ID}",
    f"/api/v1/applications/{CAPACITY_APP_ID}/company-acceptance",
)
CAPACITY_PROMISES = ("公司可提供您申辦的服務", "服務自", "服務自約定條件完成後開始", "服務自 2099年2月1日")
CAPACITY_EXCLUSIVE_FORBID = ("公司可提供您申辦的服務", "服務自")
CAPACITY_BLOCKED = "目前無法確認承接，暫不顯示承接通知。"
CAPACITY_CONSENTED = "公司可提供您申辦的服務，服務自 2099年2月1日 上午9:00（臺北） 起。"
CAPACITY_NONE_WARNING = "無法承接。請退回補正重新約定起始，或作成不承接；不可先開通再補足人員。"
CAPACITY_NONE_LABEL = "沒有可行的承接安排"
CAPACITY_LATER_LABEL = "目前無合格容量，客戶已同意較晚起始"
CAPACITY_CONSENT_LABEL = "客戶同意新起始的證據 ID"
CAPACITY_CONSENT_ID = "00000000-0000-4000-8000-000000000062"
CAPACITY_START = "2099-02-01T09:00"
CAPACITY_STEPS = [
    f"以 {CAPACITY_ROLE} 開啟 #{CAPACITY_ROUTE}",
    "等到條件矩陣",
    "按「處理公司承接決定」",
    "等到抽屜",
    "等到「請先選擇決定」",
    "選「確認承接」",
    "填「理由代碼」CAPACITY",
    f"選「{CAPACITY_NONE_LABEL}」",
    "截圖 none",
    f"選「{CAPACITY_LATER_LABEL}」",
    f"填「約定服務起始」{CAPACITY_START}",
    "截圖 later",
    f"填「{CAPACITY_CONSENT_LABEL}」{CAPACITY_CONSENT_ID}",
    "截圖 consented",
]
HERE = Path(__file__).resolve().parent
DRIVER = HERE / "subscription.mjs"
LAYOUT_TEST = "apps/admin/tests/subscription-layout.test.mjs"
SIZES = ((1440, 900), (1280, 800))
CASE = "case matrix, decision drawer and change drawer stay readable and keyboard operable at {}x{}"
# The names passed to check() in the product's own test.
IMAGES = ("S04.1-list", "S04.1", "S04.2", "S04.2-unknown", "S04.2-denied", "S04.1-website-unknown",
          "S04.3-instruction-denied", "S04.3-instruction", "S04.3-rights-unavailable", "S04.3", "S04.3-termination",
          "S04.3-unknown", "S04.3-recovered")
SHOT_LAYOUT_IMAGES = {
    ("website", "matrix"): ("S04.1-website-unknown",),
    ("website", "notice"): ("S04.1-website-unknown",),
    ("denied", "denied"): ("S04.2-denied",),
    ("parallel", "remaining"): ("S04.3-termination",),
}
SHOT_DEDUP_GROUPS = {
    "auto": (("matrix", "summary", "panel"),),
    "payment": (("matrix", "summary", "panel"),),
    "signature": (("matrix",), ("lookup",)),
    "website": (("matrix", "notice"),),
    "outage": (("unavailable",), ("restored",)),
    "undecided": (("reason", "choices"),),
    "changed": (("conflict", "kept"), ("reloaded",)),
    "capacity": (("none",), ("later",), ("consented",)),
    "denied": (("denied",),),
    "consent": (("waiting", "service"), ("cancelled",)),
    "refund": (("timeline",),),
    "upcoming": (("renewal",),),
    "parallel": (("remaining",),),
}
SHOT_GROUP_BY_NAME = {
    (state_id, shot_name): index
    for state_id, groups in SHOT_DEDUP_GROUPS.items()
    for index, group in enumerate(groups, 1)
    for shot_name in group
}
TARGET = dict(os="win32", channel="chrome", sizes=[list(size) for size in SIZES], locale="zh-TW", zone="Asia/Taipei")
OWN = ("run.json", "driver.json", "browser.json", "layout.tap")
STATUSES = ("passed", "failed", "not_run", "tool_error")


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
    expected = {"tests": 2, "pass": states.count("passed"), "skipped": states.count("not_run"),
                "fail": sum(word == "not ok" for word, _, _ in points), "cancelled": 0, "todo": 0}
    for key, value in expected.items():
        if re.findall(rf"^# {key} (\d+)$", text, re.M) != [str(value)]:
            errors.append(f"TAP 的 {key} 統計不符")
    if (code == 0) != all(state in ("passed", "not_run") for state in states):
        errors.append(f"TAP 與退出碼 {code} 不符")
    return rows, errors


def _named_controls(shot, kind, label):
    controls = shot.get("controls")
    require(isinstance(controls, list), "missing controls list")
    if kind in ("button", "link"):
        return [ctrl for ctrl in controls if ctrl.get("kind") == kind and ctrl.get("name") == label]
    return [ctrl for ctrl in controls if ctrl.get("kind") == kind and isinstance(ctrl.get("name"), str) and ctrl["name"].startswith(label)]


def _shot_exposed(shot, text):
    texts = shot.get("texts")
    scoped, page = shot.get("text"), shot.get("page")
    if not isinstance(texts, list):
        return False
    rows = [item for item in texts if isinstance(item, dict) and item.get("text") == text]
    return (len(rows) == 1 and rows[0].get("exposed") is True
            and isinstance(scoped, str) and text in scoped
            and isinstance(page, str) and text in page)


def _shot_absent(shot, text):
    scoped, page = shot.get("text"), shot.get("page")
    return (isinstance(scoped, str) and bool(scoped) and text not in scoped
            and isinstance(page, str) and bool(page) and text not in page)


def _shot_exclusive(shot, keep, forbid):
    for field in ("text", "page"):
        value = shot.get(field)
        if not isinstance(value, str) or not value:
            return False
        parts = value.split(keep)
        if len(parts) != 2 or any(phrase in part for phrase in forbid for part in parts):
            return False
    return True


def check_capacity_passed(row, trace):
    checks = row["checks"]
    key = row["key"]
    size = row.get("size", "")
    require(isinstance(size, str) and re.fullmatch(r"\d+x\d+", size), "capacity size " + key)
    width, height = map(int, size.split("x"))
    require((width, height) in SIZES and trace.get("size") == size, "capacity size binding " + key)

    shots = trace.get("shots")
    require(checks.get("截圖步驟 none、later、consented") is True
            and isinstance(shots, list) and [shot.get("name") for shot in shots] == ["none", "later", "consented"],
            "capacity shots " + key)
    row_shots = row.get("shots")
    require(isinstance(row_shots, list) and len(row_shots) == 3
            and [(s.get("name"), s.get("file"), s.get("sha256")) for s in row_shots]
            == [(s.get("name"), s.get("file"), s.get("sha256")) for s in shots],
            "capacity shot binding mismatch " + key)
    for shot in shots:
        shot_name = shot["name"]
        require(shot.get("file") == f"{key}-{shot_name}.png",
                f"capacity shot must use own original {key} {shot_name}: {shot.get('file')}")
        require(isinstance(shot.get("sha256"), str) and re.fullmatch("[a-f0-9]{64}", shot["sha256"]),
                f"capacity shot invalid digest {key} {shot_name}")
    require(len({shot["sha256"] for shot in shots}) == 3,
            "capacity shots must have distinct digests " + key)
    calls = trace.get("calls")
    require(checks.get("沒有送出命令") is True and isinstance(calls, list)
            and all(isinstance(call, dict) and call.get("method") == "GET" for call in calls),
            "unexpected write command " + key)
    require(checks.get("沒有頁面錯誤") is True and trace.get("errors") == []
            and not trace.get("mismatch") and trace.get("toolErrors") == [],
            "capacity page error " + key)
    require(checks.get("操作與截圖順序") is True and trace.get("steps") == CAPACITY_STEPS
            and row.get("steps") == CAPACITY_STEPS,
            "capacity steps mismatch " + key)
    api_calls = [call for call in calls if isinstance(call.get("path"), str) and call["path"].startswith("/api/")]
    require(checks.get("只有預期的 API") is True and all(call["path"] in CAPACITY_READS for call in api_calls),
            "capacity unexpected api " + key)
    for path in CAPACITY_READS:
        matched = [call for call in api_calls if call["path"] == path]
        require(checks.get(f"讀取 {path}") is True and len(matched) == 1
                and matched[0].get("method") == "GET" and matched[0].get("status") == 200
                and isinstance(matched[0].get("response"), dict),
                f"capacity api read missing {key} {path}")

    by_name = {shot["name"]: shot for shot in shots}
    for name in ("none", "later", "consented"):
        shot = by_name[name]
        require(checks.get(f"{name}：{width}×{height} zh-TW 臺北時區") is True
                and shot.get("viewport") == [width, height, 1]
                and shot.get("language") == "zh-TW" and shot.get("lang") == "zh-Hant"
                and shot.get("zone") == "Asia/Taipei",
                f"capacity locale/viewport mismatch {key} {name}")
        require(checks.get(f"{name}：操作身分 {CAPACITY_ROLE}") is True and shot.get("role") == CAPACITY_ROLE,
                f"capacity role mismatch {key} {name}")
        require(checks.get(f"{name}：畫面位置 {CAPACITY_ROUTE}") is True and shot.get("route") == CAPACITY_ROUTE,
                f"capacity route mismatch {key} {name}")
        page_width = shot.get("width")
        require(checks.get(f"{name}：頁面沒有水平捲動") is True
                and isinstance(page_width, list) and len(page_width) == 2
                and all(isinstance(v, (int, float)) for v in page_width)
                and 0 < page_width[0] <= page_width[1],
                f"capacity horizontal scroll {key} {name}")

    none = by_name["none"]
    for text, label in (
        (CAPACITY_NONE_WARNING, "none warning"),
        (CAPACITY_NONE_LABEL, "none label"),
        (CAPACITY_BLOCKED, "blocked notice"),
    ):
        require(checks.get(f"none：看得到「{text}」") is True and _shot_exposed(none, text),
                f"capacity {label} missing {key} none")
    for phrase in CAPACITY_PROMISES:
        require(checks.get(f"none：沒有「{phrase}」") is True and _shot_absent(none, phrase),
                f"capacity affirmative promise present {key} none: {phrase}")
    buttons = _named_controls(none, "button", "確認承接")
    require(checks.get("none：停用 button:確認承接") is True and len(buttons) == 1 and buttons[0].get("enabled") is False,
            f"capacity accept button not disabled {key} none")
    for radio_label in ("退回補正", "不承接"):
        radios = _named_controls(none, "radio", radio_label)
        require(checks.get(f"none：可用 radio:{radio_label}") is True
                and len(radios) == 1 and radios[0].get("enabled") is True,
                f"capacity radio {radio_label} not enabled {key} none")
    none_checked = _named_controls(none, "radio", CAPACITY_NONE_LABEL)
    require(checks.get(f"none：已選 radio:{CAPACITY_NONE_LABEL}") is True
            and len(none_checked) == 1 and none_checked[0].get("checked") is True,
            f"capacity radio not checked {key} none")

    later = by_name["later"]
    for text, label in (
        (CAPACITY_CONSENT_LABEL, "consent label"),
        (CAPACITY_LATER_LABEL, "later label"),
        (CAPACITY_BLOCKED, "blocked notice"),
    ):
        require(checks.get(f"later：看得到「{text}」") is True and _shot_exposed(later, text),
                f"capacity {label} missing {key} later")
    for phrase in CAPACITY_PROMISES:
        require(checks.get(f"later：沒有「{phrase}」") is True and _shot_absent(later, phrase),
                f"capacity affirmative promise present {key} later: {phrase}")
    buttons = _named_controls(later, "button", "確認承接")
    require(checks.get("later：停用 button:確認承接") is True and len(buttons) == 1 and buttons[0].get("enabled") is False,
            f"capacity accept button not disabled {key} later")
    consent_inputs = _named_controls(later, "text", CAPACITY_CONSENT_LABEL)
    require(checks.get(f"later：text:{CAPACITY_CONSENT_LABEL} 為「」") is True
            and len(consent_inputs) == 1 and consent_inputs[0].get("value") == "",
            f"capacity later consent not empty {key}")
    later_starts = _named_controls(later, "text", "約定服務起始")
    require(checks.get(f"later：text:約定服務起始 為「{CAPACITY_START}」") is True
            and len(later_starts) == 1 and later_starts[0].get("value") == CAPACITY_START,
            f"capacity later start mismatch {key}")
    later_checked = _named_controls(later, "radio", CAPACITY_LATER_LABEL)
    require(checks.get(f"later：已選 radio:{CAPACITY_LATER_LABEL}") is True
            and len(later_checked) == 1 and later_checked[0].get("checked") is True,
            f"capacity radio not checked {key} later")

    consented = by_name["consented"]
    for text, label in (
        (CAPACITY_CONSENTED, "consented notice"),
        (CAPACITY_CONSENT_LABEL, "consent label"),
    ):
        require(checks.get(f"consented：看得到「{text}」") is True and _shot_exposed(consented, text),
                f"capacity {label} missing {key}")
    require(checks.get(f"consented：沒有「{CAPACITY_BLOCKED}」") is True and _shot_absent(consented, CAPACITY_BLOCKED),
            f"capacity blocked notice leaked into consented {key}")
    exclusive_key = f"consented：沒有額外承諾「{'、'.join(CAPACITY_EXCLUSIVE_FORBID)}」"
    require(checks.get(exclusive_key) is True
            and _shot_exclusive(consented, CAPACITY_CONSENTED, CAPACITY_EXCLUSIVE_FORBID),
            f"capacity extra affirmative promise present {key} consented")
    buttons = _named_controls(consented, "button", "確認承接")
    require(checks.get("consented：可用 button:確認承接") is True and len(buttons) == 1 and buttons[0].get("enabled") is True,
            f"capacity consented accept button not enabled {key}")
    consent_inputs = _named_controls(consented, "text", CAPACITY_CONSENT_LABEL)
    require(checks.get(f"consented：text:{CAPACITY_CONSENT_LABEL} 為「{CAPACITY_CONSENT_ID}」") is True
            and len(consent_inputs) == 1 and consent_inputs[0].get("value") == CAPACITY_CONSENT_ID,
            f"capacity consented evidence mismatch {key}")
    consented_starts = _named_controls(consented, "text", "約定服務起始")
    require(checks.get(f"consented：text:約定服務起始 為「{CAPACITY_START}」") is True
            and len(consented_starts) == 1 and consented_starts[0].get("value") == CAPACITY_START,
            f"capacity consented start mismatch {key}")
    consented_checked = _named_controls(consented, "radio", CAPACITY_LATER_LABEL)
    require(checks.get(f"consented：已選 radio:{CAPACITY_LATER_LABEL}") is True
            and len(consented_checked) == 1 and consented_checked[0].get("checked") is True,
            f"capacity radio not checked {key} consented")


def evaluate(traces, meta):
    result = subprocess.run(["node", DRIVER, "evaluate"], input=encoded(dict(traces=traces, meta=meta)), stdout=subprocess.PIPE, check=True)
    rows = json.loads(result.stdout)
    ledger = read(HERE.parents[1] / "project/reviews/2026-12-15-ux5/screen-acceptance.json")
    targets = [(screen["screen_id"], state["state"]) for screen in ledger["screens"]
               if screen["owner_task_id"] == "UX5-SUBSCRIPTION" for state in screen["specific_states"]]
    expected = [(f"{width}x{height}", *target) for width, height in SIZES for target in targets]
    require(len(targets) == 13 and expected == [(row["size"], row["screen"], row["state"]) for row in rows], "screen targets")
    require(len({row["key"] for row in rows}) == len(expected), "duplicate state")
    for row in rows:
        if row["status"] == "passed":
            trace = traces.get(row["key"])
            require(isinstance(trace, dict), "missing trace " + row["key"])
            require(row["steps"] and row["shots"] and row["checks"] and all(v is True for v in row["checks"].values()),
                    "missing state evidence " + row["key"])
            calls = trace.get("calls")
            require(row["checks"].get("沒有送出命令") is True and isinstance(calls, list)
                    and all(call.get("method") == "GET" for call in calls),
                    "unexpected write command " + row["key"])
            if row["id"] == "capacity":
                check_capacity_passed(row, trace)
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
        require(re.fullmatch(r"[a-z]+-[0-9]+\.json", name), "unexpected file " + name)
        trace = read(root / name)
        require(trace["meta"] == meta and any(
            name == f"{trace['id']}-{width}.json" and trace["size"] == f"{width}x{height}" for width, height in SIZES
        ), "state binding " + name)
        traces[name[:-5]] = trace
    states = evaluate(traces, meta)
    require(set(traces) <= {row["key"] for row in states}, "unknown state")
    for row in states:
        width, height = map(int, row["size"].split("x"))
        state_id = row["id"]
        key = row["key"]
        if key in traces and row["status"] == "passed":
            trace_shots = traces[key].get("shots")
            if not isinstance(trace_shots, list) or (
                [(s.get("name"), s.get("file"), s.get("sha256")) for s in row["shots"]]
                != [(s.get("name"), s.get("file"), s.get("sha256")) for s in trace_shots if isinstance(s, dict)]
            ):
                fault = f"截圖清單與觀察不符 {key}"
                errors.append(fault)
                tool_error(row, fault)
        saved_groups = {}
        for shot in row["shots"]:
            shot_name = shot.get("name")
            name = shot.get("file")
            shot_sha = shot.get("sha256")
            if not isinstance(shot_name, str) or not re.fullmatch("[a-z]+", shot_name):
                fault = f"無效步驟名 {shot_name!r}"
            elif not isinstance(name, str) or not name:
                fault = f"缺圖名 {key} {shot_name}"
            elif not isinstance(shot_sha, str) or not re.fullmatch("[a-f0-9]{64}", shot_sha):
                fault = f"無效摘要 {name}"
            else:
                group = SHOT_GROUP_BY_NAME.get((state_id, shot_name))
                allowed_shared = {
                    f"{folder}/{image}-{width}.png"
                    for image in SHOT_LAYOUT_IMAGES.get((state_id, shot_name), ())
                }
                own = name == f"{key}-{shot_name}.png"
                shared = name in allowed_shared
                prior = saved_groups.get(name)
                dedup = group is not None and prior is not None and prior[0] == group
                fault = "圖名 " + name
                if own or shared or dedup:
                    fault = original(name, width, height)
                    if fault is None and files[name] != shot_sha:
                        fault = "摘要不符 " + name
                    elif fault is None and dedup and prior[1] != shot_sha:
                        fault = "重複圖摘要不符 " + name
                    elif fault is None and claims.setdefault(name, key) != key:
                        fault = f"{name} 已是 {claims[name]} 的原件"
                    if fault is None and group is not None:
                        saved_groups.setdefault(name, (group, shot_sha))
                elif prior is not None:
                    fault = f"不相容共圖 {key}:{shot_name} 不可沿用 {name}"
            if fault:
                errors.append(fault)
                tool_error(row, fault)
        failure = key + "-failure.png"
        if failure in files:
            images.add(failure)
            row["failure"] = failure
            try:
                png(root / failure, width, height)
            except (ValueError, struct.error, zlib.error) as exc:
                errors.append(f"{failure} {exc}")
                tool_error(row, errors[-1])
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
    lines += ["", "|尺寸|畫面|狀態|結果|操作及 HTTP|原圖|未符合處|", "|---|---|---|---|---|---|---|"]
    for row in receipt["states"]:
        links = [
            f"[{shot.get('name') or '缺'}]({shot['file']})" if shot.get("file") else f"{shot.get('name') or '缺'}（缺）"
            for shot in row["shots"]
        ] + ([f"[失敗畫面]({row['failure']})"] if "failure" in row else [])
        trace = row["key"] + ".json"
        calls = f"[{trace}]({trace})" if trace in receipt["files"] else "缺"
        lines.append(f"|{row['size']}|{row['screen']}|{row['state']}|{WORDS[row['status']]}|{calls}|{' '.join(links)}|{cell(row['reason'])}|")
    for row in receipt["states"]:
        if row["status"] == "failed":
            lines += ["", f"重現 {row['screen']} {row['state']} {row['size']}（回應見 {row['key']}.json 的 calls）：", ""]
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
        print(row["size"], row.get("screen", "layout"), row.get("state", ""), row["status"], row["reason"])
    return receipt


def verdict(receipt):
    """Use the same strict result for collection, offline verification and the workflow."""
    if receipt["tool_check"] != "passed":
        return 2
    if receipt["product_verdict"] != "passed" or any(
        row["status"] != "passed" for row in receipt["layout"] + receipt["states"]
    ):
        return 1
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
    args = parser.parse_args()
    meta = identity(args.product_sha, args.tool_sha, args.run, args.attempt)
    if args.command == "collect":
        receipt = collect(args.output.resolve(), meta)
    else:
        require(args.sha256, "need console SHA256")
        receipt = verify(args.output.resolve(), meta, args.sha256)
    return verdict(receipt)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("Evidence tool error:", type(exc).__name__, str(exc), file=sys.stderr)
        sys.exit(2)
