"""UX5-MEMBER. Bind two Git checkouts and verify the hosted browser originals offline."""
import argparse
import asyncio
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
from threading import Thread
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zlib

HERE = Path(__file__).resolve().parent
TOOL = HERE.parents[1]
REPO = "ajoe734/longhao-advisory-ops-platform"
PINNED_PRODUCT_SHA = "72ec973a42b4e3a4f9af4533e1ce490bb896a286"
README_REL = "tools/ux5-member-browser/README.md"
LANES = ("linux-chrome", "windows-edge")
TARGETS = {
    "linux-chrome": ("linux", "chrome"),
    "windows-edge": ("windows", "msedge"),
}
RECORD_FIELDS = (
    "工具 SHA（A）",
    "產品 SHA",
    "run",
    "attempt",
    "平台／瀏覽器",
    "收據 SHA-256",
    "產品狀態",
    "verify 退出碼",
    "副作用增量（signatures/publications/sent）",
)
RECORD_HEADS = (
    ["欄位", "值"],
    ["統計", "總數", "通過", "失敗", "未執行"],
    ["案例", "結果", "步驟通過／總數", "第一個失敗"],
    ["畫面", "專屬狀態", "結果", "原圖", "原因"],
)
BROWSER_LABELS = {
    ("linux", "chrome"): "Linux Chrome",
    ("windows", "msedge"): "Windows Edge",
}
MEMBER, OTHER = "member-a", "member-b"
SUP, ADVISOR = "member-portfolio-supervisor", "member-portfolio-advisor"
WORK = "/api/v1/member-portfolio-workspaces/{contract}"
DECISION = WORK + "/decisions/{decision}"
OUTCOME = DECISION + "/execution-outcome"
RESEARCH = "/api/v1/decision-cases/{case}"
SHA = r"[0-9a-f]{40}"
DIGEST = r"[0-9a-f]{64}"
EFFECT_KEYS = ("signatures", "publications", "sent")
XML_PROBLEM_TAGS = frozenset({"failure", "error"})
XML_ALLOWED_TAGS = frozenset({"failure", "error", "system-out", "system-err", "properties"})


def valid_effects(effects):
    return (isinstance(effects, dict)
            and set(effects) == set(EFFECT_KEYS)
            and all(type(effects[k]) is int for k in EFFECT_KEYS))


def check_zero_effects(effects, why="unmeasured or unexpected side effects"):
    require(valid_effects(effects) and all(effects[k] == 0 for k in EFFECT_KEYS), why)


@dataclass(frozen=True)
class Step:
    name: str
    screen: str
    role: str
    path: str = WORK
    method: str = "GET"


def command(name, screen, role, suffix):
    return Step(name, screen, role, WORK + suffix, "POST")


# Independent inventory. A screenshot cannot satisfy a different step, even on the same screen.
W, D, R, T = "S09.1", "S09.2", "S10.1", "S10.2"
grant = command("grant", W, MEMBER, "/authorization")
bind = command("bind", W, SUP, "/portfolio")
active = Step("active", W, MEMBER)
adopt = command("adopt", T, MEMBER, "/decisions/{decision}/adoption-reports")
PLAN = {
    "09-A-N01": [Step("contract", W, "contract-operator"), Step("unmapped", D, SUP),
                 command("create", D, SUP, "/reference-requests"), bind, active],
    "09-A-E01": [Step("insufficient", D, SUP), grant, Step("unmapped", D, SUP)],
    "09-A-E02": [command("lost", W, SUP, "/reference-requests"), Step("pending", D, SUP),
                 command("reconcile", D, SUP, "/reference-requests/{request}/reconcile"), bind, active],
    "09-B-N01": [Step("stale", W, ADVISOR), command("update", W, ADVISOR, "/data-requests"),
                 Step("restricted", D, SUP), bind, active],
    "09-B-E01": [Step("conflict", W, SUP), command("clarify", D, SUP, "/data-requests"),
                 command("resolve", W, SUP, "/portfolio"), active],
    "09-B-E02": [Step("freshBlocked", W, SUP), grant, Step("sourceNeeded", W, SUP), bind, active],
    "09-C-N01": [command("withdraw", W, MEMBER, "/authorization"), Step("withdrawn", D, SUP),
                 Step("remaining", W, "contract-operator"), grant, bind, active],
    "09-C-E01": [command("privacy", W, MEMBER, "/privacy-requests"), Step("retained", W, MEMBER)],
    "09-C-E02": [Step("terminated", W, SUP), Step("noService", W, MEMBER, WORK.rsplit("/", 1)[0])],
    "10-A-N01": [Step("snapshot", R, "analyst", RESEARCH), Step("supported", R, "analyst", RESEARCH),
                 Step("private", T, MEMBER)],
    "10-A-E01": [Step("unsupported", R, "analyst", RESEARCH), Step("revision", R, "analyst", RESEARCH)],
    "10-A-E02": [Step("changed", R, "analyst", RESEARCH), Step("researchDenied", R, OTHER, RESEARCH)],
    "10-B-N01": [Step("deliveryUnknown", T, ADVISOR), Step("stages", T, MEMBER), adopt, Step("unknown", T, MEMBER, OUTCOME),
                 Step("denied", T, OTHER, WORK.rsplit("/", 1)[0]), Step("recovered", T, MEMBER)],
    "10-B-E01": [Step("wrongRecipient", T, MEMBER), Step("denied", T, OTHER, WORK.rsplit("/", 1)[0]),
                 Step("private", T, MEMBER)],
    "10-B-E02": [Step("unread", T, ADVISOR), Step("read", T, ADVISOR)],
    "10-B-E03": [command("selfReport", T, MEMBER, "/decisions/{decision}/adoption-reports"),
                 Step("unverified", T, MEMBER, OUTCOME)],
    "10-C-N01": [Step("verified", T, ADVISOR, OUTCOME),
                 command("difference", T, ADVISOR, "/decisions/{decision}/discrepancies"),
                 Step("commercial", T, ADVISOR, OUTCOME + "?purpose=internal_business_analysis")],
    "10-C-E01": [Step("incomplete", T, ADVISOR, OUTCOME), Step("completed", T, ADVISOR, OUTCOME)],
    "10-C-E02": [Step("service", T, ADVISOR, OUTCOME),
                 Step("purposeDenied", T, ADVISOR, OUTCOME + "?purpose=internal_business_analysis")],
    "10-C-E03": [Step("original", T, ADVISOR, OUTCOME), Step("corrected", T, ADVISOR, OUTCOME)],
}
PLAN = {"UX5-UC-" + key: value for key, value in PLAN.items()}


# Every named screen state has its own required observation in the work packet.
STATES = {
    W: {"運作中": "active", "沒有專屬服務": "terminated", "來源不完整": "sourceNeeded",
        "資料撤回或過期": "stale", "映射待查": "lost"},
    D: {"尚未申請參照": "unmapped", "可啟用": "create", "授權不足": "insufficient",
        "建立結果未知": "pending", "撤回待處理": "withdrawn"},
    R: {"可覆核": "supported", "研究支持不足": "unsupported", "客戶資料已更新": "changed",
        "外部編修回傳": "revision", "權限／資格不足": "researchDenied"},
    T: {"送達未讀": "unread", "會員未提供執行資料": "unknown", "本人自述已採納": "adopt",
        "資料不完整／來源異常": "incomplete", "私人建議權限不符": "denied"},
}


def require(condition, why):
    if not condition:
        raise ValueError(why)


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], text=True).strip()


def checkout(root, expected, product=False):
    require(re.fullmatch(SHA, expected) and git(root, "rev-parse", "HEAD") == expected, "wrong SHA")
    tree = git(root, "rev-parse", "HEAD^{tree}")
    require(git(root, "write-tree") == tree and not git(root, "diff", "--name-only", "HEAD"),
            "dirty tree")
    if product:
        subprocess.run(["git", "-C", root, "merge-base", "--is-ancestor", expected, "origin/dev"], check=True)
    return tree


def resolve_target(lane="", browser="", platform=""):
    if lane:
        require(lane in TARGETS, "browser target")
        target_platform, target_browser = TARGETS[lane]
        require(not browser or browser == target_browser, "browser mismatch")
        require(not platform or platform == target_platform, "platform mismatch")
        return lane, target_platform, target_browser
    if browser or platform:
        matches = [
            (name, p, br) for name, (p, br) in TARGETS.items()
            if (not browser or br == browser) and (not platform or p == platform)
        ]
        require(len(matches) == 1, "browser target")
        return matches[0]
    return "linux-chrome", "linux", "chrome"


def check_binding(b):
    require(b["repository"] == REPO, "repository")
    for key in ("product_sha", "tool_sha", "product_tree", "tool_tree"):
        require(re.fullmatch(SHA, b[key]), key)
    for key in ("run", "attempt"):
        require(re.fullmatch("[1-9][0-9]*", b[key]), key)
    lane = b.get("lane")
    pair = (b.get("platform"), b.get("browser"))
    require(lane in TARGETS and TARGETS[lane] == pair and pair in BROWSER_LABELS, "browser target")


def binding(args):
    lane, platform, browser = resolve_target(args.lane, args.browser, args.platform)
    b = dict(repository=REPO, product_sha=args.product_sha, tool_sha=args.tool_sha,
             product_tree=checkout(args.product, args.product_sha, True),
             tool_tree=checkout(TOOL, args.tool_sha), run=args.run, attempt=args.attempt,
             lane=lane, platform=platform, browser=browser)
    check_binding(b)
    return b


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def read(path):
    require(path.is_file() and not path.is_symlink(), f"missing original {path.name}")
    return json.loads(path.read_text(encoding="utf8"))


def check_png(path, expected):
    require(path.is_file() and not path.is_symlink(), path.name)
    data = path.read_bytes()
    require(digest(data) == expected and data.startswith(b"\x89PNG\r\n\x1a\n"), path.name)
    # Chromium viewport PNG, 8-bit RGB(A), non-interlaced. Check the entire stream, not just IHDR.
    pos, stream, channels = 8, bytearray(), None
    while pos < len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + length
        payload = data[pos + 8:end]
        require(zlib.crc32(data[pos + 4:end]) == struct.unpack_from(">I", data, end)[0], "PNG CRC")
        if pos == 8:
            require(kind == b"IHDR" and length == 13, "PNG header")
            width, height, depth, color, compression, filters, interlace = struct.unpack(">IIBBBBB", payload)
            require((width, height, depth, compression, filters, interlace) == (1440, 900, 8, 0, 0, 0), "viewport")
            channels = {2: 3, 6: 4}[color]
        elif kind == b"IDAT":
            stream.extend(payload)
        pos = end + 4
        if kind == b"IEND":
            require(length == 0 and pos == len(data), "PNG end")
            break
    else:
        raise ValueError("truncated PNG")
    size = (1440 * channels + 1) * 900
    decoder = zlib.decompressobj()
    pixels = decoder.decompress(stream, size + 1)
    require(len(pixels) == size and decoder.eof and not decoder.unused_data
            and max(pixels[::1440 * channels + 1]) <= 4 and len(set(pixels[::83])) > 8, "empty or invalid screenshot")


def check_request(request):
    require(request["correlation"] and re.fullmatch(DIGEST, request["response_sha256"]), "request metadata")
    result = request["result"]
    require(isinstance(result, dict) and result, "empty API sample")
    require(digest(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()) ==
            request["response_sha256"], "result digest")


def check_research(row, name, sample):
    request = row["request"]
    result = request["result"]
    visible = row["visible"]
    if name == "researchDenied":
        require(request["status"] == 403 and result["code"] == "DECISION_ACCESS_DENIED"
                and result["correlation_id"] in visible and "請洽授權人員接手" in visible
                and not any(sample[k] in visible + json.dumps(result) for k in ("snapshot", "decision", "customer")),
                "research access denial")
        return
    require(result["id"] == sample["case"] and result["event"]["event_id"] == sample["decision"]
            and result["member_binding"]["customer_id"] == sample["customer"]
            and result["member_binding"]["profile_version"] == sample["profile"], "decision identity")
    if name in ("snapshot", "supported"):
        require(result["member_binding"]["source_snapshot_id"] == sample["snapshot"], "decision snapshot")
    if name == "supported":
        require(any(r["report_version_id"] == sample["shared_report"] and r["support"]["direction"] == "long"
                    for r in result["formal_research"]), "shared research")
    if name in ("unsupported", "changed"):
        query = row["source"]
        check_request(query)
        status = query["result"]
        require(query["path"] == request["path"] + "/source-status" and query["method"] == "GET"
                and query["status"] == 200 and status["decision_case_id"] == sample["case"]
                and status["case_version"] == result["version"], "source query")
        if name == "unsupported":
            require(not result["formal_research"] and "supplement" in result["allowed_actions"]
                    and "方向與本次決策相反" in visible
                    and any(r["report_version_id"] == sample["shared_report"] and "方向與本次決策相反" in r["reasons"]
                            for r in status["excluded_research"]), "excluded research")
        else:
            labels = dict(changed="來源綁定已變更", expired="來源已過期", withdrawn="來源已撤銷")
            state = status["source"]["state"]
            require(state in labels and labels[state] in visible
                    and not {"supplement", "link_research"}.intersection(result["allowed_actions"]), "stale source")
    if name == "revision":
        base, revised = sample["revision_base"], sample["revision_result"]
        require(sample["revision_origin"] == "synthetic_servant_input" and result["review_case_id"] == sample["review"]
                and sample.get("revision_state") == "completed"
                and "修訂狀態：completed" in visible and "重大差異，待人工接受" in visible
                and result["candidate_id"] == base["external_id"]
                and revised["external_id"] == "synthetic-" + sample["revision"]
                and revised["checksum_sha256"] != base["checksum_sha256"] and len(sample["diff_summary"]) == 2
                and all(value and value in visible for value in
                        (base["external_id"], revised["external_id"], *sample["diff_summary"])), "revision comparison")


def check_step_metadata(folder, b, case, step):
    key = case + "." + step.name
    row = read(folder / (key + ".json"))
    require(row["binding"] == b and row["case_id"] == case and row["step"] == step.name, key)
    require(row["status"] in ("passed", "failed") and row["kind"] == "browser" and row["screen"] == step.screen, key)
    require(row.get("expectedRole", row.get("role")) == step.role, key)
    require(row["browser"] == b["browser"]
            and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", str(row.get("browser_version", ""))), "browser metadata")
    require(row["viewport"] == [1440, 900] and row["locale"] == "zh-TW", key)
    require(row["image"] == key + ".png", key)
    check_png(folder / row["image"], row["sha256"])
    return row


def check_step(folder, b, case, step, sample):
    key = case + "." + step.name
    row = read(folder / (key + ".json"))
    require(row["binding"] == b and row["case_id"] == case and row["step"] == step.name, key)
    require(row["status"] == "passed" and row["kind"] == "browser" and row["screen"] == step.screen
            and row["role"] == step.role and row["contract"] == sample["contract"], key)
    require(row["browser"] == b["browser"]
            and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", str(row.get("browser_version", ""))), "browser metadata")
    require(row["viewport"] == [1440, 900] and row["locale"] == "zh-TW"
            and row["language"] in ("zh-Hant", "zh-TW") and re.search("[一-鿿]", row["visible"]), key)
    require(row["route"] == ("#/research/candidates/decision-inbox?case=" + sample["case"]
                             if step.screen == R else "#/entitlements"), key)
    request = row["request"]
    check_request(request)
    require(request["method"] == step.method and request["path"] == step.path.format(**sample)
            and request["status"] == (403 if step.name == "researchDenied" else 200), key)
    before, after = row["before"], row["after"]
    require(type(before) is int and before > 0 and type(after) is int, "workspace version")
    result = request["result"]
    if step.path.startswith(DECISION) and step.method == "GET":
        require(result["decision_id"] == sample["decision"], key)
    if step.name in ("unknown", "unverified", "purposeDenied"):
        require(result["unavailable"] == "access_denied" and result["member_return_bps"] is None
                and result["verified_execution"] is None and result["net_profit_minor"] is None, key)
    if step.name in ("noService", "denied"):
        require(result["items"] == [], key)
    if step.name == "noService":
        require(f'契約 {sample["contract"]} · 授權第 {sample["authorization_version"]} 版' in row["withdrawal"], key)
    if step.name == "active" and "09-A-" in case:
        require(result["portfolio"]["agent_ref"] == sample["agent_ref"], "confirmed agent")
    if step.name == "private" and case.endswith("10-A-N01"):
        require(result["portfolio"]["source_snapshot_id"] == sample["snapshot"] and len(result["decisions"]) == 1
                and all(result["decisions"][0][field] == sample[key] for field, key in
                        (("decision_id", "decision"), ("report_version_id", "report"), ("publication_id", "publication"))),
                "private delivery")
    if step.screen != R and step.name not in ("noService", "denied"):
        initial = row["initial"]
        check_request(initial)
        require(initial["method"] == "GET" and initial["path"] == WORK.format(**sample)
                and initial["status"] == 200 and initial["result"]["version"] == before
                and initial["result"]["contract_id"] == sample["contract"]
                and initial["result"]["customer_id"] == sample["customer"], key)
    if step.screen == R:
        check_research(row, step.name, sample)
    if step.method == "POST":
        check_request(row["readback"])
        require(result["contract_id"] == sample["contract"] and result["version"] == after
                and row["readback"]["result"]["contract_id"] == sample["contract"]
                and row["readback"]["result"]["version"] == after, key)
        require(request["if_match"] == f'"{before}"' and re.fullmatch(DIGEST, request["key_sha256"])
                and request["body"] is not None and row["writes"] == 1
                and after == before + (2 if step.name == "create" else 1), key)
        if step.name == "adopt":
            require(request["body"] == {"adoption": "adopted", "executed_at": None}, "adoption")
        require(row["readback"]["path"] == WORK.format(**sample) and row["readback"]["status"] == 200
                and row["readback"]["version"] == after, key)
    else:
        require(row["writes"] == 0 and after == before, key)
    require(row["image"] == key + ".png", key)
    check_png(folder / row["image"], row["sha256"])
    return row


def check_case(folder, b, case):
    row = read(folder / (case + ".json"))
    require(row["binding"] == b and row["case_id"] == case and row["status"] == "passed", case)
    sample = row["sample"]
    require(sample["contract"] and sample["customer"] and sample["version"] > 0, "empty sample")
    require(not sample.get("gap"), "unresolved product precondition")
    if case.endswith(("09-A-N01", "09-A-E02")):
        require(sample["creates"] == 1 and sample["lookups"] == int(case.endswith("E02"))
                and sample["request"], "reference recovery")
    if "UC-10-" in case:
        require(all(sample[k] for k in ("case", "decision", "snapshot")), "empty decision")
    if case.endswith(("10-A-N01", "10-A-E01")):
        require(sample["research_origin"] == "synthetic_research_input" and sample["shared_report"], "research input")
    if case.endswith("10-A-N01"):
        require(sample["origin"] == "synthetic_member_input" and sample["access_origin"] == "synthetic_report_eligibility"
                and sample["report"] and sample["report"] != sample["shared_report"] and sample["publication"]
                and sample["linked_report"] == sample["shared_report"], "private research input")
    if case.endswith(("10-A-N01", "10-B-N01")):
        require(sample["consumer"] is True, "missing publication consumer")
    check_zero_effects(row.get("effects"), f"unmeasured or unexpected side effects: {case}")
    require(not row["failures"], case)
    version = sample["version"]
    keys = set()
    for step in PLAN[case]:
        item = check_step(folder, b, case, step, sample)
        require(item["before"] == version, "mixed workspace versions")
        if step.method == "POST":
            request_key = item["request"]["key_sha256"]
            require(request_key not in keys, "reused command key")
            keys.add(request_key)
        version = item["after"]
    require(version == row["final_version"], case)


def index(folder):
    return {p.name: digest(p.read_bytes()) for p in sorted(folder.iterdir())
            if p.is_file() and p.name != "receipt.json"}


def report(folder, b, product_status):
    rows, screens, flows, step_reasons = {}, {}, {}, {}
    xml_outcomes = _read_xml_outcomes(folder)
    for case, steps in PLAN.items():
        file = folder / (case + ".json")
        status, reason = "not_run", "無產品實測原件"
        case_data = None
        case_gap = None
        effects = None
        if file.exists():
            try:
                case_data = read(file)
                if isinstance(case_data, dict):
                    case_gap = (case_data.get("sample") or {}).get("gap")
                    effects = case_data.get("effects")
                reason = case_gap or "檢查失敗，詳見產品記錄與逐步原件"
                check_case(folder, b, case)
                if xml_outcomes is not None and xml_outcomes.get(case) != "passed":
                    status = "failed"
                    reason = f"product.xml 結果為 {xml_outcomes.get(case)}，與案例檔案矛盾"
                else:
                    status, reason = "passed", None
            except (AttributeError, OSError, ValueError, KeyError, TypeError, struct.error, zlib.error):
                status = "failed"
        actions = []
        first_failure = None
        for step in steps:
            key = case + "." + step.name
            raw = folder / (key + ".json")
            state = "not_run"
            step_reason = case_gap or "尚無實測原件"
            if raw.exists():
                try:
                    raw_data = read(raw)
                    sample = case_data["sample"] if isinstance(case_data, dict) else {}
                    check_step(folder, b, case, step, sample)
                    state, step_reason = "passed", None
                except (AttributeError, OSError, ValueError, KeyError, TypeError, struct.error, zlib.error) as exc:
                    state = "failed"
                    raw_error = raw_data.get("error") if "raw_data" in locals() and isinstance(raw_data, dict) else None
                    step_reason = raw_error or case_gap or f"檢查失敗：{exc}"
            if state == "failed" and first_failure is None:
                first_failure = f"{step.name}: {step_reason}"
            step_reasons[key] = step_reason
            actions.append(dict(step=step.name, role=step.role, screen=step.screen, status=state,
                                reason=step_reason,
                                original=raw.name if raw.exists() else None,
                                image=key + ".png" if (folder / (key + ".png")).exists() else None))
            screens.setdefault(step.screen, {})[key] = state
        if status == "failed":
            if first_failure is None and isinstance(case_data, dict) and case_data.get("failures"):
                first_failure = str(case_data["failures"][0])
            elif first_failure is None and xml_outcomes is not None and xml_outcomes.get(case) != "passed":
                first_failure = f"product.xml: {case} reported {xml_outcomes.get(case)}"
            reason = case_gap or first_failure or "檢查失敗，詳見產品記錄與逐步原件"
        rows[case] = dict(status=status, reason=reason, first_failure=first_failure, effects=effects,
                          steps=actions, original=file.name if file.exists() else None)
        flows.setdefault(case.rsplit("-", 1)[0], {})[case] = status

    def group(items):
        return {key: dict(status="passed" if set(states.values()) == {"passed"} else "not_passed",
                          items=states) for key, states in items.items()}

    screen_report = group(screens)
    for screen, states in STATES.items():
        state_entries = {}
        for state_name, step_name in states.items():
            items = {key: result for key, result in screens[screen].items() if key.endswith("." + step_name)}
            images = [key + ".png" for key in items if (folder / (key + ".png")).exists()]
            if items and set(items.values()) == {"passed"}:
                st_status = "passed"
                st_reason = f"已於實測步驟通過（{'、'.join(items)}）"
            elif "failed" in items.values():
                st_status = "failed"
                bad_key = next(key for key, result in items.items() if result == "failed")
                st_reason = step_reasons.get(bad_key) or "檢查失敗，詳見逐步原件"
            else:
                st_status = "not_run"
                missing_key = next(iter(items), None)
                st_reason = (step_reasons.get(missing_key) if missing_key else None) or "尚無實測原件"
            state_entries[state_name] = dict(status=st_status, reason=st_reason, items=items, images=images)
        screen_report[screen]["states"] = state_entries

    case_counts = Counter(x["status"] for x in rows.values())
    step_counts = Counter(a["status"] for x in rows.values() for a in x["steps"])
    state_counts = Counter(st["status"] for scr in screen_report.values() for st in scr["states"].values())
    effects_total = (
        {k: sum(x["effects"][k] for x in rows.values()) for k in EFFECT_KEYS}
        if all(valid_effects(x["effects"]) for x in rows.values())
        else None
    )
    summary = dict(
        cases=dict(total=len(PLAN), passed=case_counts["passed"],
                   failed=case_counts["failed"], not_run=case_counts["not_run"]),
        steps=dict(total=sum(len(s) for s in PLAN.values()), passed=step_counts["passed"],
                   failed=step_counts["failed"], not_run=step_counts["not_run"]),
        states=dict(total=sum(len(s) for s in STATES.values()), passed=state_counts["passed"],
                    failed=state_counts["failed"], not_run=state_counts["not_run"]),
        effects=effects_total,
    )
    label = BROWSER_LABELS.get((b.get("platform"), b.get("browser")), "Chrome/Edge")
    passed = product_status == "passed" and all(x["status"] == "passed" for x in rows.values())
    return dict(binding=b, task="UX5-MEMBER", environment="test", provider="synthetic",
                scope=f"1440×900 zh-TW {label} 合成操作，正式政策及母卡驗收另核",
                product_status=product_status, result="passed" if passed else "not_passed",
                summary=summary, flows=group(flows), screens=screen_report, cases=rows, originals=index(folder))


def product_xml_outcomes(folder):
    xml_path = folder / "product.xml"
    require(xml_path.is_file() and not xml_path.is_symlink(), "missing original product.xml")
    results = ET.parse(xml_path).findall(".//testcase")
    require(Counter(x.attrib.get("name") for x in results) == Counter(f"test_product[{k}]" for k in PLAN),
            "duplicate or missing product case")
    outcomes = {}
    for tc in results:
        children = list(tc)
        require(not any(child.tag == "skipped" for child in children), "skipped product case")
        require(all(child.tag in XML_ALLOWED_TAGS for child in children), "unexpected product.xml child")
        name = tc.attrib["name"]
        case_id = name[len("test_product["):-1]
        outcomes[case_id] = "failed" if any(child.tag in XML_PROBLEM_TAGS for child in children) else "passed"
    return outcomes


def _read_xml_outcomes(folder):
    xml_path = folder / "product.xml"
    if not xml_path.is_file() or xml_path.is_symlink():
        return None
    try:
        return product_xml_outcomes(folder)
    except (ET.ParseError, OSError, ValueError):
        return None


def check_product_xml_structure(folder):
    xml_path = folder / "product.xml"
    require(xml_path.is_file() and not xml_path.is_symlink(), "missing original product.xml")
    results = ET.parse(xml_path).findall(".//testcase")
    product_xml_outcomes(folder)
    return results


def check_product_log(folder):
    outcomes = product_xml_outcomes(folder)
    require(all(st == "passed" for st in outcomes.values()),
            "failed, skipped, duplicate or missing product case")


def expected_files():
    files = {"binding.json", "product.xml", "product.log", "build.log"}
    for case, steps in PLAN.items():
        files.add(case + ".json")
        files.update(f"{case}.{step.name}.{ext}" for step in steps for ext in ("json", "png"))
    return files


def check_integrity(folder, expected):
    check_binding(expected)
    require(read(folder / "binding.json") == expected, "checkout binding")
    receipt = read(folder / "receipt.json")
    require(receipt["binding"] == expected, "binding mismatch")
    require(receipt["originals"] == index(folder) and all(p.is_file() and not p.is_symlink()
            for p in folder.iterdir()), "changed originals")
    allowed = expected_files()
    present = set(receipt["originals"])
    required_base = {"binding.json", "product.xml", "product.log", "build.log", *(f"{c}.json" for c in PLAN)}
    require(required_base <= present <= allowed and all((folder / f).stat().st_size for f in present),
            "missing or foreign originals")
    xml_outcomes = product_xml_outcomes(folder)
    for case, steps in PLAN.items():
        case_data = read(folder / (case + ".json"))
        require(case_data["binding"] == expected and case_data["case_id"] == case, case)
        require(case_data["status"] in ("passed", "failed"), case)
        require(case_data["status"] == xml_outcomes[case], f"product.xml disagrees with {case}.json")
        sample = case_data["sample"]
        require(sample.get("contract") and sample.get("customer"), "empty sample")
        check_zero_effects(case_data.get("effects"), f"unmeasured or unexpected side effects: {case}")
        for step in steps:
            key = case + "." + step.name
            step_json = folder / (key + ".json")
            step_png = folder / (key + ".png")
            require(step_json.exists() == step_png.exists(), f"unpaired step artifact {key}")
            if step_json.exists():
                check_step_metadata(folder, expected, case, step)
            elif case_data["status"] == "passed":
                raise ValueError(f"missing step artifact {key}")
    for screen, states in STATES.items():
        recorded_states = receipt["screens"][screen]["states"]
        require(set(recorded_states) == set(states), f"missing screen states for {screen}")
        for state_name, entry in recorded_states.items():
            require(entry["status"] in ("passed", "failed", "not_run"), f"invalid state status {state_name}")
            require(isinstance(entry.get("reason"), str) and entry["reason"].strip(), f"missing state reason {state_name}")
    require(receipt["product_status"] in ("passed", "failed"), "product status")
    require((receipt["product_status"] == "passed") == all(st == "passed" for st in xml_outcomes.values()),
            "product_status disagrees with product.xml")
    require(receipt == report(folder, expected, receipt["product_status"]), "receipt mismatch")
    for case in PLAN:
        require(receipt["cases"][case]["status"] == xml_outcomes[case],
                f"receipt disagrees with product.xml for {case}")
    check_zero_effects(receipt["summary"].get("effects"), "unmeasured or unexpected side effects")
    return receipt


def verify(folder, expected):
    receipt = check_integrity(folder, expected)
    require(receipt["result"] == "passed" and receipt["product_status"] == "passed", "not a successful run")
    require(set(receipt["originals"]) == expected_files(), "missing or foreign originals")
    check_product_log(folder)
    require(receipt == report(folder, expected, "passed"), "incomplete browser or product evidence")
    return receipt


def hosted():
    require(os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.getenv("GITHUB_EVENT_NAME") in ("workflow_dispatch", "pull_request")
            and os.getenv("GITHUB_REPOSITORY") == REPO, "hosted run only")


@contextmanager
def fixture_loop(config):
    if sys.platform != "win32":
        yield
        return
    # Uvicorn on Windows defaults to ProactorEventLoop, which can hang during shutdown.
    with patch.object(config, "get_loop_factory", lambda self: asyncio.SelectorEventLoop):
        yield


def capture(app, folder, b, case, sample, steps):
    """Only the product test app listens. Node loads Playwright from that same product checkout."""
    hosted()
    import uvicorn
    with fixture_loop(uvicorn.Config):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(app, access_log=False, lifespan="off"))
            thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                payload = dict(binding=b, case_id=case, sample=sample, steps=[vars(s) for s in steps])
                subprocess.run(["node", str(HERE / "member.mjs"), f"http://127.0.0.1:{sock.getsockname()[1]}", str(folder)],
                               input=json.dumps(payload), text=True, encoding="utf-8", check=True, timeout=155)
            finally:
                server.should_exit = True
                thread.join(10)
                require(not thread.is_alive(), "test listener shutdown")


def run_product(args, b):
    hosted()
    expected_sys = "win32" if b["platform"] == "windows" else "linux"
    require(sys.platform == expected_sys, "runner platform mismatch")
    folder, product = args.folder, args.product
    require(read(folder / "binding.json") == b and not (folder / "product.xml").exists(), "stale run")
    require((product / "apps/admin/dist/index.html").is_file(), "admin build")
    env = dict(os.environ, MEMBER_BROWSER_DIR=str(folder),
               PYTHONPATH=os.pathsep.join(str(product / path) for path in
                                          (".", "apps/api/src", "tests/modules/member_portfolio")))
    status = "failed"
    try:
        with (folder / "product.log").open("x", encoding="utf-8") as log:
            result = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=short", "-ra",
                                     "--junitxml", str(folder / "product.xml"), str(HERE / "test_receipt.py") + "::test_product"],
                                    env=env, cwd=product, stdout=log, stderr=subprocess.STDOUT)
        result.check_returncode()
        check_product_log(folder)
        require(binding(args) == b, "checkout changed")
        status = "passed"
    finally:
        save(folder / "receipt.json", report(folder, b, status))
    verify(folder, b)


def _cell(value, limit=240):
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", str(value))
    text = re.sub(r"\s+", " ", text).strip().replace("|", "｜")
    if len(text) > limit:
        text = text[:limit - 1] + "…"
    return text or "-"


def _unquote(cell):
    return cell[1:-1] if len(cell) >= 2 and cell[0] == "`" and cell[-1] == "`" else cell


def _render_table(rows):
    header, *body = rows
    sep = ["---"] * len(header)
    return "\n".join(["| " + " | ".join(row) + " |" for row in (header, sep, *body)])


def record_digest(lane, tables):
    return digest(json.dumps([lane, tables], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def read_tables(lane, body):
    blocks = [b.strip() for b in re.split(r"\n\s*\n", body.strip()) if b.strip()]
    require(len(blocks) == 5 and blocks[0] == f"#### {lane}", f"{lane}: malformed record structure")
    tables = []
    for block in blocks[1:]:
        lines = [line.strip() for line in block.splitlines()]
        require(len(lines) >= 3 and all(line.startswith("|") and line.endswith("|") for line in lines),
                f"{lane}: malformed table")
        parsed = [[cell.strip() for cell in line[1:-1].split("|")] for line in lines]
        width = len(parsed[0])
        require(width >= 2 and all(len(row) == width for row in parsed), f"{lane}: inconsistent table width")
        require(all(re.fullmatch(r":?-{3,}:?", cell) for cell in parsed[1]), f"{lane}: missing table separator")
        tables.append([parsed[0], *parsed[2:]])
    return tables


def read_record(lane, sig, body):
    require(lane in LANES and re.fullmatch(DIGEST, sig), "record header")
    tables = read_tables(lane, body)
    require(record_digest(lane, tables) == sig, f"{lane}: record digest")
    require([t[0] for t in tables] == list(RECORD_HEADS), f"{lane}: table headers")

    field_rows = tables[0][1:]
    require([r[0] for r in field_rows] == list(RECORD_FIELDS), f"{lane}: fields")
    vals = [_unquote(r[1]) for r in field_rows]
    tool_sha, product_sha, run, attempt, platform_browser, receipt_sha, product_status, verify_exit, effects = vals
    require(re.fullmatch(SHA, tool_sha), f"{lane}: tool SHA")
    require(product_sha == PINNED_PRODUCT_SHA, f"{lane}: product SHA")
    require(re.fullmatch(r"[1-9][0-9]*", run) and re.fullmatch(r"[1-9][0-9]*", attempt), f"{lane}: run/attempt")
    require(platform_browser == f"{TARGETS[lane][0]} / {TARGETS[lane][1]}", f"{lane}: platform/browser")
    require(re.fullmatch(DIGEST, receipt_sha), f"{lane}: receipt SHA-256")
    require(product_status in ("passed", "failed"), f"{lane}: product status")
    require(verify_exit in ("0", "1") and (verify_exit == "0") == (product_status == "passed"),
            f"{lane}: verify exit code")
    require(effects == "0 / 0 / 0", f"{lane}: unexpected side effects")

    expected_totals = {
        "案例": len(PLAN),
        "步驟": sum(len(steps) for steps in PLAN.values()),
        "專屬狀態": sum(len(states) for states in STATES.values()),
    }
    count_rows = tables[1][1:]
    require([r[0] for r in count_rows] == list(expected_totals), f"{lane}: count rows")
    counts = {}
    for label, total_s, passed_s, failed_s, not_run_s in count_rows:
        require(all(re.fullmatch(r"\d+", x) for x in (total_s, passed_s, failed_s, not_run_s)),
                f"{lane}: invalid counts")
        total, passed, failed, not_run = map(int, (total_s, passed_s, failed_s, not_run_s))
        require(total == expected_totals[label] and passed + failed + not_run == total, f"{lane}: count sum")
        counts[label] = dict(total=total, passed=passed, failed=failed, not_run=not_run)

    case_rows = tables[2][1:]
    require(len(case_rows) == len(PLAN), f"{lane}: case rows")
    case_counter = Counter()
    step_passed_total = 0
    failed_cases = []
    for (expected_cid, steps), row in zip(PLAN.items(), case_rows):
        cid, status, ratio, first_failure = _unquote(row[0]), row[1], row[2], row[3]
        require(cid == expected_cid and status in ("passed", "failed", "not_run"), f"{lane}: case row {cid}")
        m = re.fullmatch(r"(\d+)/(\d+)", ratio)
        require(m is not None, f"{lane}: step ratio {cid}")
        p, n = int(m.group(1)), int(m.group(2))
        require(n == len(steps) and 0 <= p <= n, f"{lane}: step ratio bounds {cid}")
        if status == "passed":
            require(p == n and first_failure == "-", f"{lane}: passed case mismatch {cid}")
        else:
            require(first_failure.strip() and first_failure.strip() != "-", f"{lane}: missing failure reason {cid}")
            failed_cases.append(dict(id=cid, status=status, reason=first_failure))
        case_counter[status] += 1
        step_passed_total += p

    state_keys = [(scr, st) for scr, mapping in STATES.items() for st in mapping]
    state_rows = tables[3][1:]
    require(len(state_rows) == len(state_keys), f"{lane}: state rows")
    state_counter = Counter()
    failed_states = []
    for (expected_scr, expected_st), row in zip(state_keys, state_rows):
        scr, st_name, status, images, reason = _unquote(row[0]), row[1], row[2], row[3], row[4]
        require(scr == expected_scr and st_name == expected_st, f"{lane}: state key {scr}/{st_name}")
        require(status in ("passed", "failed", "not_run"), f"{lane}: state status {scr}/{st_name}")
        require(reason.strip() and reason.strip() != "-", f"{lane}: missing state reason {scr}/{st_name}")
        if status == "passed":
            require(images.strip() and images.strip() != "-", f"{lane}: missing state images {scr}/{st_name}")
        else:
            failed_states.append(dict(screen=scr, state=st_name, status=status, reason=reason))
        state_counter[status] += 1

    for status in ("passed", "failed", "not_run"):
        require(counts["案例"][status] == case_counter[status], f"{lane}: case tally mismatch")
        require(counts["專屬狀態"][status] == state_counter[status], f"{lane}: state tally mismatch")
    require(counts["步驟"]["passed"] == step_passed_total
            and counts["步驟"]["failed"] + counts["步驟"]["not_run"] == expected_totals["步驟"] - step_passed_total,
            f"{lane}: step tally mismatch")
    all_passed = all(
        counts[k]["failed"] == 0 and counts[k]["not_run"] == 0 for k in ("案例", "步驟", "專屬狀態")
    )
    require((product_status == "passed") == all_passed, f"{lane}: product status disagrees with counts")
    return dict(
        lane=lane,
        tool_sha=tool_sha,
        product_sha=product_sha,
        run=run,
        attempt=attempt,
        receipt_sha256=receipt_sha,
        product_status=product_status,
        verify_exit=verify_exit,
        counts=counts,
        failed_cases=failed_cases,
        failed_states=failed_states,
    )


def build_record(receipt, receipt_sha256):
    b = receipt["binding"]
    check_binding(b)
    lane = b["lane"]
    require(lane in LANES, "record lane")
    require(b["product_sha"] == PINNED_PRODUCT_SHA, "record product SHA")
    require(re.fullmatch(DIGEST, receipt_sha256), "record receipt SHA-256")
    require(receipt["product_status"] in ("passed", "failed"), "record product status")
    check_zero_effects(receipt["summary"].get("effects"), "unmeasured or unexpected side effects")
    for cid in PLAN:
        check_zero_effects(receipt["cases"][cid].get("effects"), f"unmeasured or unexpected side effects: {cid}")

    verify_exit = "0" if receipt["result"] == "passed" else "1"
    fields_table = [
        list(RECORD_HEADS[0]),
        ["工具 SHA（A）", f"`{b['tool_sha']}`"],
        ["產品 SHA", f"`{b['product_sha']}`"],
        ["run", f"`{b['run']}`"],
        ["attempt", f"`{b['attempt']}`"],
        ["平台／瀏覽器", f"`{b['platform']} / {b['browser']}`"],
        ["收據 SHA-256", f"`{receipt_sha256}`"],
        ["產品狀態", f"`{receipt['product_status']}`"],
        ["verify 退出碼", f"`{verify_exit}`"],
        ["副作用增量（signatures/publications/sent）", "`0 / 0 / 0`"],
    ]
    summary = receipt["summary"]
    counts_table = [
        list(RECORD_HEADS[1]),
        *[[label, str(summary[key]["total"]), str(summary[key]["passed"]),
           str(summary[key]["failed"]), str(summary[key]["not_run"])]
          for label, key in (("案例", "cases"), ("步驟", "steps"), ("專屬狀態", "states"))],
    ]
    cases_table = [list(RECORD_HEADS[2])]
    for cid, steps in PLAN.items():
        row = receipt["cases"][cid]
        step_passed = sum(1 for a in row["steps"] if a["status"] == "passed")
        reason = "-" if row["status"] == "passed" else _cell(row.get("first_failure") or row.get("reason") or "未提供原因")
        cases_table.append([f"`{cid}`", row["status"], f"{step_passed}/{len(steps)}", reason])
    states_table = [list(RECORD_HEADS[3])]
    for screen, mapping in STATES.items():
        for state_name in mapping:
            entry = receipt["screens"][screen]["states"][state_name]
            imgs = ", ".join(f"`{img}`" for img in entry.get("images", [])) or "-"
            states_table.append([f"`{screen}`", state_name, entry["status"], imgs, _cell(entry["reason"])])

    tables = [fields_table, counts_table, cases_table, states_table]
    sig = record_digest(lane, tables)
    inner = "\n\n".join([f"#### {lane}", *(_render_table(t) for t in tables)])
    read_record(lane, sig, inner)
    return f"<!-- evidence {lane} {sig} -->\n{inner}\n<!-- /evidence {lane} -->"


def parse_readme(text):
    blocks = re.findall(
        r"^<!-- evidence ([a-z0-9-]+) ([0-9a-f]{64}) -->\s*$(.*?)^<!-- /evidence \1 -->\s*$",
        text,
        re.S | re.M,
    )
    markers = re.findall(r"^<!-- /?evidence\b", text, re.M)
    require(sorted(b[0] for b in blocks) == sorted(LANES) and len(markers) == 4,
            "README needs exactly one record for each lane")
    lanes = {lane: read_record(lane, sig, body) for lane, sig, body in blocks}
    require(all(len({r[k] for r in lanes.values()}) == 1 for k in ("tool_sha", "product_sha", "run", "attempt")),
            "records of different runs")
    require(len({r["receipt_sha256"] for r in lanes.values()}) == len(LANES), "repeated receipt")
    first = lanes[LANES[0]]
    return dict(
        tool_sha=first["tool_sha"],
        product_sha=first["product_sha"],
        run=first["run"],
        attempt=first["attempt"],
        lanes={lane: lanes[lane] for lane in LANES},
    )


def skip_decision(repo, head, event):
    """Skip product collection only on a PR head whose diff from recorded commit A is README-only."""
    def git_run(*args):
        return subprocess.run(["git", "-C", repo, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)

    def out(*args):
        result = git_run(*args)
        require(result.returncode == 0, "git " + " ".join(args) + " failed")
        return result.stdout.decode("utf-8")

    try:
        require(event == "pull_request", f"event {event!r} always collects")
        require(re.fullmatch(SHA, head), "head SHA")
        require(out("rev-parse", "--is-shallow-repository").strip() == "false", "shallow checkout")
        require(out("rev-parse", "HEAD").strip() == head, "checkout is not the head")
        found = parse_readme(out("show", f"{head}:{README_REL}"))
        base = found["tool_sha"]
        require(out("cat-file", "-t", base).strip() == "commit", "recorded SHA is not a commit")
        require(base != head and git_run("merge-base", "--is-ancestor", base, head).returncode == 0,
                "recorded commit is not an ancestor")
        changed = [f for f in out("diff", "--name-only", "--no-renames", "-z", base, head).split("\0") if f]
        require(changed == [README_REL], f"changed since the recorded commit: {changed}")
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        return dict(skip=False, head=head, reason=str(exc))
    return dict(skip=True, head=head, reason="only README changed since the recorded commit", record=found)


def skip_summary(decision):
    found = decision["record"]
    lines = [
        "### UX5 member browser 已略過重複收證",
        "",
        "**略過不算通過。** 本次只改 README，下列是收證提交 A 的原結果。",
        "",
        f"- head（B）：`{decision['head']}`",
        f"- 收證提交（A）：`{found['tool_sha']}`",
        f"- 產品 SHA：`{found['product_sha']}`",
        f"- A 的 run／attempt：`{found['run']}`／`{found['attempt']}`",
        "",
    ]
    for lane, r in found["lanes"].items():
        c = r["counts"]
        lines.append(
            f"- `{lane}`：產品狀態 `{r['product_status']}`，verify 退出碼 `{r['verify_exit']}`，"
            f"收據 SHA-256 `{r['receipt_sha256']}`，"
            f"案例 {c['案例']['passed']}/{c['案例']['failed']}/{c['案例']['not_run']}、"
            f"步驟 {c['步驟']['passed']}/{c['步驟']['failed']}/{c['步驟']['not_run']}、"
            f"專屬狀態 {c['專屬狀態']['passed']}/{c['專屬狀態']['failed']}/{c['專屬狀態']['not_run']}"
        )
        for item in r["failed_cases"]:
            lines.append(f"  - `{item['id']}` {item['status']}：{item['reason']}")
        for item in r["failed_states"]:
            lines.append(f"  - `{item['screen']}` {item['state']} {item['status']}：{item['reason']}")
    return "\n".join(lines) + "\n"


def _append_env_file(var, text):
    target = os.getenv(var, "")
    if target:
        with open(target, "a", encoding="utf-8", newline="\n") as out:
            out.write(text)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "bind", "capture", "verify", "inspect", "record", "check-skip"])
    parser.add_argument("folder", nargs="?", type=lambda path: Path(path).resolve())
    parser.add_argument("--product", type=lambda path: Path(path).resolve(), default=Path.cwd())
    for flag, env in (("product-sha", "PRODUCT_SHA"), ("tool-sha", "TOOL_SHA"),
                      ("run", "GITHUB_RUN_ID"), ("attempt", "GITHUB_RUN_ATTEMPT"),
                      ("lane", "LANE"), ("browser", "BROWSER_CHANNEL"), ("platform", "TARGET_PLATFORM")):
        parser.add_argument("--" + flag, default=os.getenv(env, ""))
    args = parser.parse_args()
    if args.action == "check-skip":
        decision = skip_decision(TOOL, args.tool_sha, os.getenv("GITHUB_EVENT_NAME", ""))
        print(json.dumps(decision, ensure_ascii=False, indent=2))
        if decision["skip"]:
            _append_env_file("GITHUB_STEP_SUMMARY", skip_summary(decision))
        _append_env_file("GITHUB_OUTPUT", f"skip={'true' if decision['skip'] else 'false'}\n")
        return
    require(args.folder is not None, "evidence folder required")
    folder = args.folder
    if args.action == "init":
        lane, platform, browser = resolve_target(args.lane, args.browser, args.platform)
        folder.mkdir()
        requested = dict(repository=REPO, product_sha=args.product_sha, tool_sha=args.tool_sha,
                         run=args.run, attempt=args.attempt, lane=lane, platform=platform, browser=browser)
        save(folder / "receipt.json", report(folder, requested, "not_run"))
        return
    b = binding(args)
    if args.action == "bind":
        require(not (folder / "binding.json").exists(), "reused directory")
        save(folder / "binding.json", b)
        save(folder / "receipt.json", report(folder, b, "not_run"))
    elif args.action == "capture":
        run_product(args, b)
    elif args.action == "inspect":
        receipt = check_integrity(folder, b)
        out = dict(
            verdict="passed" if receipt["result"] == "passed" else "product_failed_integrity_only",
            product_status=receipt["product_status"],
            binding=b,
            summary=receipt["summary"],
            failed_cases={cid: dict(reason=c["reason"], first_failure=c["first_failure"])
                          for cid, c in receipt["cases"].items() if c["status"] != "passed"},
            screen_states={scr: {name: dict(status=st["status"], reason=st["reason"], images=st["images"])
                                 for name, st in info["states"].items()}
                           for scr, info in receipt["screens"].items()},
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.action == "record":
        receipt = check_integrity(folder, b)
        receipt_sha = digest((folder / "receipt.json").read_bytes())
        block = build_record(receipt, receipt_sha)
        print(block)
        _append_env_file("GITHUB_STEP_SUMMARY", f"### {b['lane']} 收證紀錄，原樣貼入 README\n\n````markdown\n{block}\n````\n")
    else:
        verify(folder, b)
        print("Verified synthetic UX5-MEMBER originals", b)


if __name__ == "__main__":
    main()
