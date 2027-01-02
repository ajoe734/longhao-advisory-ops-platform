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
TARGETS = {
    "linux-chrome": ("linux", "chrome"),
    "windows-edge": ("windows", "msedge"),
}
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
    require(row["effects"] == {"signatures": 0, "publications": 0, "sent": 0} and not row["failures"], case)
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
    effect_rows = [x["effects"] for x in rows.values() if isinstance(x["effects"], dict)]
    effects_total = ({k: sum(e.get(k, 0) for e in effect_rows) for k in ("signatures", "publications", "sent")}
                     if effect_rows else None)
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


def check_product_xml_structure(folder):
    results = ET.parse(folder / "product.xml").findall(".//testcase")
    require(Counter(x.attrib["name"] for x in results) == Counter(f"test_product[{k}]" for k in PLAN),
            "duplicate or missing product case")
    require(not any(child.tag == "skipped" for tc in results for child in tc), "skipped product case")
    return results


def check_product_log(folder):
    results = check_product_xml_structure(folder)
    require(not any(list(x) for x in results), "failed, skipped, duplicate or missing product case")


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
    check_product_xml_structure(folder)
    for case, steps in PLAN.items():
        case_data = read(folder / (case + ".json"))
        require(case_data["binding"] == expected and case_data["case_id"] == case, case)
        require(case_data["status"] in ("passed", "failed"), case)
        sample = case_data["sample"]
        require(sample.get("contract") and sample.get("customer"), "empty sample")
        if case_data.get("effects") is not None:
            require(case_data["effects"] == {"signatures": 0, "publications": 0, "sent": 0}, "unexpected side effects")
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
    require(receipt == report(folder, expected, receipt["product_status"]), "receipt mismatch")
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "bind", "capture", "verify", "inspect"])
    parser.add_argument("folder", type=lambda path: Path(path).resolve())
    parser.add_argument("--product", type=lambda path: Path(path).resolve(), default=Path.cwd())
    for flag, env in (("product-sha", "PRODUCT_SHA"), ("tool-sha", "TOOL_SHA"),
                      ("run", "GITHUB_RUN_ID"), ("attempt", "GITHUB_RUN_ATTEMPT"),
                      ("lane", "LANE"), ("browser", "BROWSER_CHANNEL"), ("platform", "TARGET_PLATFORM")):
        parser.add_argument("--" + flag, default=os.getenv(env, ""))
    args = parser.parse_args()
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
    else:
        verify(folder, b)
        print("Verified synthetic UX5-MEMBER originals", b)


if __name__ == "__main__":
    main()
