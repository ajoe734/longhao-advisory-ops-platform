"""Collect and independently verify UX5-CATALOG synthetic evidence. No product imports."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET

PRODUCT = "313f3a1fdd0eb69b8635773cbe96caff33ff767c"
TOOL = Path(__file__).resolve().parent
LAYOUT = "S02.1 / S02.2 at 1440×900 zh-TW — approval, risk reassessment and scoped recovery"
BROWSERS = {"chrome": "Google Chrome", "msedge": "Microsoft Edge"}
ROOT = "/api/v1/catalog/portfolios"
SERVICE = "00000000-0000-0000-0000-000000000001"
ENDED = "00000000-0000-0000-0000-000000000004"

# The first phrase is scrolled into view. The remaining assertions refer to the same rendered panel.
TEXT = {
    "approval": {
        "pending-review": ["待審", "待核定版本 v1", "產品營運", "必要資料齊備"],
        "denied": ["權限不足，只顯示審查摘要", "待研究主管決定", "選擇退回修正", "選擇評估暫停影響"],
        "denied-return": ["具體退修項目", "確認退回修正", "取消"],
        "denied-pause": ["待交付建議 0 件", "新訂閱處理", "既有訂閱處理", "確認限制範圍", "取消"],
        "approvable": ["可審查", "核對差異與影響後決定", "選擇核定此版本", "選擇退回修正", "待法遵核准"],
        "approved-summary": ["已核准上架", "上架審查與服務影響確認", "description-v1", "model-a"],
        "sync-unknown": ["結果未知，對外目錄尚無回執", "目錄核定已保存，外部是否更新待查", "查原目錄同步", "不會重建核定版本"],
        "sync-accepted": ["對外目錄已接收；會員可見", "description-v1"],
    },
    "evidence": {
        "source-unverified": ["來源未驗證", "展示權利依據、績效費用口徑、績效交易證據", "禁止送審"],
        "repaired": ["已核准上架", "model-a", "v2／"],
    },
    "returned": {
        "returned": ["第二段缺少來源依據", "建立說明新版", "產品營運"],
        "revised": ["更正用字", "說明第 2 版", "pantheon-pool-model-a", "description-v1b"],
        "reapproved": ["已核准上架", "description-v1b", "pantheon-pool-model-a"],
    },
    "material": {
        "risk": ["有 4 個欄位需要修正", "系統比對為重大變更", "待簽申辦 1 件", "待交付建議 1 件"],
        "risk-approved": ["已核准上架", "v2／", "model-a"],
    },
    "copy": {
        "correction": ["說明修正", "description-v1b", "更正用字"],
        "corrected": ["已核准上架", "description-v1b", "pantheon-pool-model-a"],
    },
    "pending": {
        "paused-plan": ["暫停新訂閱", "待人工評估", "歷史版本仍可查"],
        "recheck": ["暫停後須由研究主管重新核對", "原限制仍有效"],
        "pending-plan": ["有 4 個欄位需要修正", "此模型目前限制中", "既有訂閱處理"],
        "plan-approved": ["已核准上架", "v2／", "model-a"],
    },
    "recovery": {
        "new-subscriptions-limited": ["暫停新訂閱", "待人工評估", "沒有終止全部契約", "歷史版本仍可查"],
        "limited": ["尚未滿足恢復條件，暫停限制仍在"],
        "still-paused": ["已暫停", "model-a"],
        "resumed": ["恢復完成", "既有服務 1 件 " + SERVICE, ENDED + "（契約已終止）", "過時訊號不補發"],
    },
    "change": {"source-changed": ["送審後來源已變更", "本版不能核定", "比對來源與展示權利", "原審查理由保留"]},
    "unavailable": {"performance-unavailable": ["來源資料載入失敗", "最後可靠時點 2026/12/19 下午4:00:00", "不以零報酬或零持倉代替"]},
    "access": {
        "outsider": ["沒有此型錄工作區權限", "權限恢復後重新查詢"],
        "unscoped": ["無法檢視服務影響，請確認權限及紀錄", "服務影響預覽"],
    },
}
# Each row requires a real UI trace and specific full-page originals from the unmodified target test.
ROWS = {
    "UC-02-A-N01": ("approval", ["S02.1-source", "S02.2-denied", "S02.1-sync-unknown"]),
    "UC-02-A-E01": ("evidence", ["S02.1-quarantined", "S02.2-quarantined", "S02.1-repaired"]),
    "UC-02-A-E02": ("returned", ["S02.2-returned-schedule"]),
    "UC-02-B-N01": ("material", ["S02.2-risk"]),
    "UC-02-B-E01": ("copy", ["S02.2-copy-1", "S02.1-copy-1", "S02.2-copy-2", "S02.1-copy-2", "S02.2-scheduled-correction"]),
    "UC-02-B-E02": ("pending", ["S02.1-recheck", "S02.2-recheck"]),
    "UC-02-C-N01": ("recovery", ["S02.2-limited", "S02.2-resumed"]),
    "UC-02-C-E01": ("recovery", ["S02.2-limited"]),
    "UC-02-C-E02": ("recovery", ["S02.2-resumed", "S02.2-no-active-services"]),
}
STATES = {
    "S02.1 待審": ("approval", ["pending-review"]),
    "S02.1 資料暫不可得": ("unavailable", ["performance-unavailable"]),
    "S02.1 來源未驗證": ("evidence", ["source-unverified"]),
    "S02.1 暫停新訂閱": ("recovery", ["new-subscriptions-limited"]),
    "S02.2 可核定": ("approval", ["approvable"]),
    "S02.2 來源改變": ("change", ["source-changed"]),
    "S02.2 權限不足": ("approval", ["denied", "denied-return", "denied-pause"]),
    "S02.2 同步未知": ("approval", ["approved-summary", "sync-unknown", "sync-accepted"]),
}
MAIN = sorted({label for _, labels in ROWS.values() for label in labels})
SUBMIT = ("product", "product_verified", 200)
RESEARCH = ("research", "research_verified", 200)
APPROVE = ("compliance", "compliance_approved", 200)
PAUSE = ("supervisor", "pause", 200)
COPY = ("product", "description-revisions", 201)
LOOKUP = ("compliance", "sync-checks", 200)
DECISIONS = [SUBMIT, RESEARCH, APPROVE]
WRITES = {
    "approval": [SUBMIT, ("product", "compliance_approved", 403), RESEARCH, APPROVE, LOOKUP, LOOKUP],
    "evidence": DECISIONS,
    "returned": [SUBMIT, ("research", "request_changes", 200), COPY] + DECISIONS,
    "material": DECISIONS,
    "copy": [COPY] + DECISIONS,
    "pending": [SUBMIT, RESEARCH, PAUSE, RESEARCH, APPROVE],
    "recovery": [PAUSE, ("research", "resume-risk-confirmations", 200), ("supervisor", "resumes", 200)],
    "change": [SUBMIT, ("research", "research_verified", 409)],
    "access": [], "unavailable": [],
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def identity(channel, run, attempt, tool):
    require(re.fullmatch(r"[0-9a-f]{40}", tool) and tool != PRODUCT, "tool SHA")
    require(all(re.fullmatch("[1-9][0-9]*", n) for n in (run, attempt)), "run/attempt")
    return dict(channel=channel, run=run, attempt=attempt, tool=tool, product=PRODUCT)


def checkouts(meta):
    for folder in ("tool", "product"):
        def git(*args):
            return subprocess.check_output(["git", "-C", folder, *args], text=True).strip()
        actual = git("rev-parse", "HEAD")
        print(folder, actual, flush=True)
        require(actual == meta[folder], folder + " SHA")
        require(not git("status", "--porcelain", "--untracked-files=all"), folder + " dirty")


def image_hash(root, label, full=False):
    path = root / (label + ".png")
    data = path.read_bytes()
    require(data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR" and data[-8:-4] == b"IEND", label)
    width, height = (int.from_bytes(data[n:n+4], "big") for n in (16, 20))
    require(width == 1440 and (height >= 900 if full else height == 900), f"{label} {width}x{height}")
    return sha256(data).hexdigest()


def check_approval(calls, shots):
    submit, refusal, research, approve, first, last = [c for c in calls if c["method"] == "POST"]
    pending = submit["response"]
    path = ROOT + "/" + pending["id"]
    denied = shots["denied"]
    require(denied["controls"] == dict(row=["退回修正", "評估暫停影響"],
                                       review=["選擇退回修正", "選擇評估暫停影響"], approvals=0)
            and "核定此版本" not in denied["text"], "denied approval entry")
    require(calls.index(submit) < denied["after"] <= shots["denied-return"]["after"]
            < shots["denied-pause"]["after"] <= calls.index(refusal), "denied steps")
    visible = calls[denied["after"] - 1]
    require(visible["method"] == "GET" and visible["role"] == "product" and visible["path"] == ROOT
            and visible["response"]["items"] == [pending], "denied reload")
    require(pending["listing_state"] == "pending_research"
            and pending["allowed_actions"] == ["request_changes", "pause"]
            and [r["action"] for r in pending["reviews"]] == ["product_verified"], "denied allowed_actions")
    preview = calls[shots["denied-pause"]["after"] - 1]
    require(preview["role"] == "product" and preview["method"] == "GET" and preview["status"] == 200
            and preview["path"].startswith(path + "/service-impact?")
            and preview["response"]["status"] == "known"
            and preview["response"]["pending_deliveries"]["count"] == 0, "denied pause preview")
    require(submit["path"] == refusal["path"] == research["path"] == approve["path"] == path + "/reviews"
            and refusal["version"] == research["version"] == f'"{pending["version"]}"'
            and refusal["response"]["code"] == "forbidden", "product approval refusal")
    authorized = calls[shots["approvable"]["after"] - 1]
    require(authorized["role"] == "compliance" and authorized["path"] == ROOT
            and authorized["method"] == "GET", "approvable reload")
    record = authorized["response"]["items"][0]
    original = approve["response"]
    require(record["id"] == pending["id"] and record["listing_state"] == "pending_compliance"
            and "compliance_approved" in record["allowed_actions"]
            and approve["version"] == f'"{record["version"]}"'
            and record["reviews"] == research["response"]["reviews"] == original["reviews"][:-1]
            and [(r["role"], r["action"]) for r in original["reviews"]] == [
                ("product_operator", "product_verified"), ("research_supervisor", "research_verified"),
                ("compliance_reviewer", "compliance_approved")]
            and original["listing_state"] == "approved", "authorized approval")
    require(first["path"] == last["path"] == path + "/sync-checks"
            and first["version"] == last["version"] == f'"{original["version"]}"'
            and first["body"] == last["body"] == {}, "original lookup")
    for call, result, reason in ((first, "unknown", "no_receipt"), (last, "accepted", None)):
        response = call["response"]
        require(response["sync_check"] == {"result": result, "reason": reason}
                and response["customer_visible"] is (result == "accepted")
                and [r["id"] for r in response["reviews"] if r["action"] == "compliance_approved"]
                == [original["reviews"][-1]["id"]], "sync decision")


def check_requests(name, calls, shots):
    require(calls and all(c["path"].startswith(ROOT) and c["method"] in ("GET", "POST") for c in calls), name)
    posts = [c for c in calls if c["method"] == "POST"]
    actions = []
    for c in posts:
        match = re.fullmatch(ROOT + r"/([0-9a-f-]{36})/([a-z-]+)", c["path"])
        require(match and c["key"] and re.fullmatch(r'"[1-9]\d*"', c["version"]), name + " command")
        route = match[2]
        actions.append((c["role"], c["body"]["action"] if route == "reviews" else route, c["status"]))
        if c["status"] == 200:
            require(c["response"]["id"] == match[1], name + " response record")
    require(actions == WRITES[name] and len({c["key"] for c in posts}) == len(posts), name + " sequence")
    gets = [c for c in calls if c["method"] == "GET"]
    require(any(c["path"] == ROOT and c["status"] == 200 for c in gets), name + " list")
    failures = [(c["role"], c["path"].split("?")[0].split("/")[-1], c["status"]) for c in gets if c["status"] != 200]
    require(failures == ([("outsider", "portfolios", 403), ("unscoped", "service-impact", 403)]
                         if name == "access" else []), name + " access")
    if name == "approval":
        check_approval(calls, shots)
    elif name in ("change", "evidence"):
        lists = [c for c in gets if c["path"] == ROOT]
        require(len(lists) >= 2 and {row["snapshot_version"] for row in lists[-1]["response"]["items"]} == {1, 2},
                "missing source reload")
        if name == "change":
            require(posts[-1]["response"]["code"] == "catalog_source_changed" and calls[-1] == lists[-1],
                    "source conflict")
        else:
            require(lists[0]["response"]["items"][0]["listing_state"] == "quarantined"
                    and posts[-1]["response"]["snapshot_version"] == 2, "corrected source")
    elif name in ("material", "pending"):
        body = posts[-1]["body"]
        plan = body["treatment_plan"]
        require(plan["existing_services"] == "manual_review" and plan["pending_applications"] == "reassess"
                and plan["contract_basis_ref"] and plan["notification_plan_ref"], "risk plan")
        if name == "pending":
            require(body["resumed_service_refs"] == [] and body["excluded_service_refs"] == [
                {"service_ref": SERVICE, "reason": "pending_individual_review"}], "pending decision")
    elif name in ("returned", "copy"):
        require(posts[-1]["response"]["description_version"] == "description-v1b"
                and "treatment_plan" not in posts[-1]["body"], "description revision")
    elif name == "recovery":
        pause, risk, resume = posts
        summary = resume["response"]["resume_summary"]
        require(len({c["response"]["id"] for c in posts}) == 1
                and pause["body"]["pause_scope"]["new_subscriptions"] == "pause"
                and pause["body"]["pause_scope"]["existing_services"] == "manual_review"
                and risk["response"]["listing_state"] == "paused"
                and resume["body"]["resumed_service_refs"] == summary["resumed_service_refs"] == [SERVICE]
                and summary["resume_scope"]["replay_stale_signals"] is False
                and any(x["service_ref"] == ENDED and x["reason"] == "contract_terminated"
                        for x in summary["non_resumable_services"]), "limited recovery")


def check_trace(root, meta, name):
    data = read(root / (name + ".json"))
    require(data["run"] == meta and data["name"] == name, name + " round")
    require(data["status"] == "passed" and not data["errors"], data.get("failure", name))
    require([s["label"] for s in data["shots"]] == list(TEXT[name]), name + " checkpoints")
    for s in data["shots"]:
        label = s["label"]
        expected = TEXT[name][label]
        require(s["phrases"] == expected and all(p in s["text"] for p in expected), label + " assertions")
        require(s["facts"] == [1440, 900, "zh-TW"] and 0 < s["after"] <= len(data["calls"]), label + " screen")
        require(s["sha256"] == image_hash(root, label), label + " PNG digest")
    check_requests(name, data["calls"], {s["label"]: s for s in data["shots"]})


def check_tap(text, expected, exit_code):
    """Attribute a failing case only when the entire TAP and exit agree."""
    lines = text.splitlines()
    cases = [line for line in lines if re.match(r"^(?:not )?ok \d+", line)]
    failures = {}
    for i, (name, title) in enumerate(expected.items(), 1):
        ok = f"ok {i} - {title}"
        line = cases[i - 1] if i <= len(cases) else "missing " + ok
        if line == "not " + ok:
            block = text.split(line, 1)[1].split("# Subtest:", 1)[0]
            error = re.search(r"^\s*error: *(?:[|>][-+]?\s+)?([^\r\n]+)", block, re.M)
            # Node's location is the test declaration. Prefer the failing stack frame.
            source = re.search(r"(?:catalog-layout\.test|catalog)\.mjs:\d+:\d+", block.split("stack:", 1)[-1])
            failures[name] = " · ".join(filter(None, [line, error and error[1], source and source[0]]))
        else:
            require(line == ok, "TAP case " + line)
    first = next(iter(failures.values()), "")
    prefix = first + " · " if first else ""
    require(len(cases) == len(expected) and [s for s in lines if s.startswith("1..")] == [f"1..{len(expected)}"],
            prefix + "TAP plan")
    for key, count in dict(tests=len(expected), pass_=len(expected) - len(failures),
                           fail=len(failures), skipped=0, cancelled=0, todo=0).items():
        key = key.rstrip("_")
        require([line for line in lines if line.startswith("# " + key + " ")] == [f"# {key} {count}"],
                prefix + "TAP " + key)
    require(exit_code == (1 if failures else 0), prefix + f"exit {exit_code}")
    return failures


def check_browser(root, meta, kind):
    data = read(root / (kind + "-browser.json"))
    actual = data["actual"]
    channel = meta["channel"]
    require(data["run"] == meta and actual["name"] == BROWSERS[channel] and actual["executable"] == channel + ".exe"
            and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", actual["version"]), kind + " browser")
    tap = "catalog.tap" if kind == "layout" else "supplement.tap"
    marker = f'# {kind} {actual["name"]} {actual["version"]} {meta["round"]}'
    require((root / tap).read_text(encoding="utf8").splitlines().count(marker) == 1, kind + " TAP round")
    return actual


EVIDENCE_ERRORS = (ValueError, OSError, KeyError, IndexError, TypeError)


def check_main(root, meta, text):
    requests = read(root / "layout-requests.json")
    require(requests["run"] == meta and requests["calls"] and
            all(200 <= c["status"] < 300 for c in requests["calls"]), "layout requests")
    require(sum(c["path"].endswith("/sync-checks") for c in requests["calls"]) == 4, "layout lookups")
    failures = {}
    for label in MAIN:
        try:
            require(text.count(f"{PRODUCT} {label} 1440×900 zh-TW page/screen ") == 1, label + " TAP")
            require(image_hash(root, label, full=True) == requests["hashes"][label + ".png"], label + " layout digest")
        except EVIDENCE_ERRORS as exc:
            failures[label] = str(exc)
    return failures


def results(root, meta, exits):
    # All nine flows depend on one indivisible layout case. Only its individual
    # originals and the named supplement tests have finer-grained ownership.
    errors, browsers = {}, {}
    suites = {"layout": ("catalog.tap", {"layout": LAYOUT}),
              "supplement": ("supplement.tap", {name: "catalog " + name for name in TEXT})}
    for kind, (filename, expected) in suites.items():
        try:
            text = (root / filename).read_text(encoding="utf8")
            failures = check_tap(text, expected, exits[kind])
            for key, reason in failures.items():
                errors[key] = ("failed", f"{filename} · {reason}")
            browsers[kind] = check_browser(root, meta, kind)
            if kind == "layout" and not failures:
                for label, reason in check_main(root, meta, text).items():
                    errors[label] = ("failed", f"catalog.tap · {label} · {reason}")
        except EVIDENCE_ERRORS as exc:
            errors.setdefault(kind, ("failed", f"{filename} · {exc}"))
    if len(browsers) == 2 and browsers["layout"] != browsers["supplement"]:
        errors["supplement"] = ("failed", "mixed browsers")
    for name in TEXT:
        if name in errors:
            continue
        if not (root / (name + ".json")).exists():
            errors[name] = ("not_run", f"缺 {name} 的 catalog-host 操作資料，見 supplement.tap")
            continue
        try:
            check_trace(root, meta, name)
        except EVIDENCE_ERRORS as exc:
            errors[name] = ("failed", str(exc))

    def row(key, name, labels, *, flow):
        groups = [name, "access"] if key == "S02.2 權限不足" else [name]
        files = [g + ".json" for g in groups]
        images = list(labels)
        if flow:
            images.extend(TEXT[name])
        if "access" in groups:
            images.extend(TEXT["access"])
        dependencies = (["layout", *labels] if flow else []) + ["supplement", *groups]
        status, reason = next((errors[g] for g in dependencies if g in errors), ("passed", ""))
        return dict(id=key, status=status, reason=reason, traces=files, images=[s + ".png" for s in images])

    return dict(run=meta, exit=exits, browser=browsers.get("layout"),
                errors=[f"{key} · {reason}" for key, (_, reason) in errors.items()],
                rows=[row(key, *value, flow=True) for key, value in ROWS.items()],
                states=[row(key, *value, flow=False) for key, value in STATES.items()])


def inventory(root):
    return {p.name: digest(p) for p in sorted(root.iterdir()) if p.name != "receipt.json" and p.is_file()}


def verify(root, expected, console):
    path = root / "receipt.json"
    require(digest(path) == console, "console digest")
    receipt = read(path)
    meta = receipt["run"]
    require(re.fullmatch("[a-f0-9]{32}", meta["round"]) and meta == {**expected, "round": meta["round"]}, "round")
    require(receipt["files"] == inventory(root), "originals changed")
    require(receipt["exit"] == {"layout": 0, "supplement": 0} and not receipt["errors"], "failed run")
    result = results(root, meta, receipt["exit"])
    require(not result["errors"], str(result["errors"]))
    require(all(row["status"] == "passed" for row in result["rows"] + result["states"]), "incomplete results")
    require(receipt == dict(result, files=receipt["files"]), "receipt mismatch")
    require((root / "report.md").read_text(encoding="utf8") == report(root, result), "report mismatch")
    print("Verified", expected, receipt["browser"], "9 flows, 8 states", flush=True)


def execute(cmd, log, env, timeout):
    print("product>", *cmd, flush=True)
    with log.open("xb") as stream:
        try:
            result = subprocess.run(cmd, cwd="product", env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
            code = result.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            stream.write(str(exc).encode())
            code = 1
    print(log.read_text(encoding="utf8", errors="replace"), flush=True)
    return code


def report(root, receipt):
    lines = ["# UX5-CATALOG 合成行為收證", "", str(receipt["run"]), "", str(receipt.get("browser")), "",
             "[主案](catalog.tap) · [主案請求](layout-requests.json) · [補測](supplement.tap)", "",
             "passed 僅表示該列的合成操作與必要證據通過檢查。畫面待處理，交回 UX5-CATALOG 複核。"
             "正式身分、真實供應商與公司政策未驗。", ""]
    if receipt["errors"]:
        lines.extend(["## 首個失敗步驟", "", receipt["errors"][0], "",
                      "重跑同庫 PR 的 ux5-catalog-windows.yml 全部工作，核對相同工具與產品 SHA。"
                      "Collect 步驟由 run_catalog.py 依序執行 apps/admin/tests/catalog-layout.test.mjs "
                      "和 tools/ux5-catalog-windows/catalog.mjs。保留原輪次，勿拼接證據。", ""])
    lines.extend(["## 固定產品的畫面差異與合成限制", "",
                  "首輪 52388679387/1 兩端均觀察到以下問題。本輪須獨立核對原圖與操作紀錄。", "",
                  "- S02_2.txt 權限不足要求只顯示審查摘要。denied.png 和 S02.2-denied.png 的提示下仍有"
                  "「選擇退回修正」「選擇評估暫停影響」。不能據提示判定唯讀。核對 approval.json、"
                  "denied-return.png 和 denied-pause.png。兩項操作開啟後取消，另以產品營運身分測試"
                  "核定拒絕（預期 403），研究核對後由法遵核定（預期 200）。",
                  "- unscoped.png 的服務影響預覽和中欄說明重疊，提示在 x 約 712 遮擋兩個下拉箭頭。"
                  "risk.png、pending-plan.png、S02.2-risk.png 也有跨欄現象。請複核三欄表單與預覽的交界。",
                  "- 主案全頁與 outsider.png 頁首顯示 undefined/14。catalog-host.mjs 合成的 /health/ready "
                  "缺少 App.tsx 讀取的 loaded_modules，無法據此判定平台就緒。", "",
                  "## 合成行為結果", "", "|流程或狀態|結果|證據|原因|", "|---|---|---|---|"])
    for row in receipt["rows"] + receipt["states"]:
        links = " ".join(f"[{p}]({p})" for p in row["traces"] + row["images"] if (root / p).is_file())
        reason = row["reason"].splitlines()[0].replace("|", "\\|") if row["reason"] else ""
        lines.append(f'|{row["id"]}|{row["status"]}|{links}|{reason}|')
    if receipt["errors"]:
        lines.extend(["", "## 失敗與缺件", ""])
        lines.extend("- " + error for error in receipt["errors"])
    return "\n".join(lines) + "\n"


def collect(root, expected):
    require(sys.platform == "win32", "hosted Windows required")
    meta = {**expected, "round": uuid.uuid4().hex}
    env = dict(os.environ, CATALOG_SCREENSHOTS=str(root.parent.resolve()), CATALOG_RUN=json.dumps(meta),
               CATALOG_TEXT=json.dumps(TEXT, ensure_ascii=False))
    node = ["node", "--test", "--test-reporter=tap"]
    driver = TOOL / "catalog.mjs"
    layout = execute([*node, "--import=" + driver.as_uri(), "apps/admin/tests/catalog-layout.test.mjs"],
                     root / "catalog.tap", env, 300)
    supplement = execute([*node, str(driver)], root / "supplement.tap", env, 1000)
    receipt = results(root, meta, dict(layout=layout, supplement=supplement))
    try:
        checkouts(meta)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        reason = f"checkout · {exc}"
        receipt["errors"].append(reason)
        for row in receipt["rows"] + receipt["states"]:
            if row["status"] == "passed":
                row.update(status="failed", reason=reason)
    for row in receipt["rows"] + receipt["states"]:
        print(row["id"], row["status"], row["reason"])
    (root / "report.md").write_text(report(root, receipt), encoding="utf8")
    receipt["files"] = inventory(root)
    dump(root / "receipt.json", receipt)
    console = digest(root / "receipt.json")
    print("Receipt SHA256", console, flush=True)
    verify(root, expected, console)


def counts(cases):
    skipped = sum(c.find("skipped") is not None for c in cases)
    failed = sum(any(c.find(s) is not None for s in ("failure", "error")) for c in cases)
    return dict(passed=len(cases) - skipped - failed, failed=failed, skipped=skipped)


def regression(root, expected):
    require(sys.platform == "linux", "hosted Linux required")
    env = dict(os.environ, PYTHONPATH=".:apps/api/src")
    groups = {}
    exits = {}
    for name, target in (("qa", "qa/test_ux_v5_catalog.py"), ("catalog", "tests/modules/catalog")):
        xml = root / (name + ".xml")
        cmd = [sys.executable, "-m", "pytest", "-q", "--tb=short", target, "--junitxml", str(xml.resolve())]
        exits[name] = execute(cmd, root / (name + ".txt"), env, 1200)
        if not xml.is_file():
            exits[name] = 1
            continue
        cases = ET.parse(xml).findall(".//testcase")
        groups[name] = counts(cases)
        filters = ({"composition": r"test_composed_", "permissions": r"scope|revocation"} if name == "qa" else
                   {"recovery": "resume|recovery", "pg16": "postgres", "pg16_host": "test_ux5_postgres_host",
                    "pg16_recovery": "test_ux5_postgres_recovery", "pg16_resume": "test_ux5_resume.*postgres"})
        for key, pattern in filters.items():
            groups[key] = counts([case for case in cases if re.search(pattern, case.get("classname", "") + "." + case.get("name", ""))])
    versions = re.findall(r"cases executed on PostgreSQL (\d+)", (root / "catalog.txt").read_text())
    dom = ["node", "--test", "--test-reporter=tap", "--test-concurrency=2", "apps/admin/tests/catalog-subflows.test.mjs",
           *sorted(str(p.relative_to("product")) for p in Path("product/tests/modules/catalog").glob("ux5-*.test.mjs"))]
    exits["dom"] = execute(dom, root / "dom.tap", env, 300)
    output = (root / "dom.tap").read_text(encoding="utf8")
    groups["dom"] = {key: int(m[1]) if (m := re.search(rf"^# {label} (\d+)$", output, re.M)) else -1
                     for key, label in (("passed", "pass"), ("failed", "fail"), ("skipped", "skipped"))}
    print(json.dumps(groups, indent=2), "PostgreSQL", versions, flush=True)
    dump(root / "regression.json", dict(run=expected, groups=groups, exit=exits, postgres=versions, files=inventory(root)))
    print("Regression SHA256", digest(root / "regression.json"))
    checkouts(expected)
    require(versions and all(v.startswith("16") and len(v) == 6 for v in versions), "PG16 not observed")
    require(not any(exits.values()) and all(g["passed"] > 0 and g["failed"] == g["skipped"] == 0
                                            for g in groups.values()), "product regression")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("channel", choices=[*BROWSERS, "linux"])
    parser.add_argument("run")
    parser.add_argument("attempt")
    parser.add_argument("tool")
    parser.add_argument("--verify", metavar="CONSOLE_SHA256")
    args = parser.parse_args()
    expected = identity(args.channel, args.run, args.attempt, args.tool)
    root = Path("evidence") / PRODUCT
    if args.verify is not None:
        return verify(root, expected, args.verify)
    require(os.environ.get("GITHUB_ACTIONS") == "true", "collection only on hosted workflow")
    checkouts(expected)
    root.mkdir(parents=True, exist_ok=False)
    if args.channel == "linux":
        regression(root, expected)
    else:
        collect(root, expected)


if __name__ == "__main__":
    main()
