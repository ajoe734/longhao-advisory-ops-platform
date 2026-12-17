"""Source-bound UX5 coverage and offline verification. No product acceptance authority."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PLAN = ROOT / "project/reviews/2026-12-15-ux5"
SOURCES = ("flow-acceptance.json", "screen-acceptance.json", "e2e-task-map.json", "e2e-acceptance-plan.md")
DESIGN = "e6860703a5c3fa1743d0031928b95c8d03653df6"
FIXTURE = "apps/admin/tests/serve-workbench.py"
TENANT = "3e624789-e990-5c6b-bf39-82de2afce2c8"
SCREEN = "S00.1"
ENTRY = "/admin/?as=service-agent#/work"
WIDTHS = [1280, 1440, 1600]
AUDIT_POLICY = {"method": "sha256-rank-v1", "seed": "synthetic-ux5", "size": 3}
SOURCE_FIELDS = ("id", "aggregate_type", "aggregate_id", "occurred_at", "action", "outcome", "classification")
SNAPSHOT_FIELDS = (*SOURCE_FIELDS, "actor_id", "correlation_id", "evidence_asset_ids", "before_sha256", "after_sha256")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def decode(raw):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "duplicate JSON key")
        return result

    return json.loads(raw, object_pairs_hook=unique)


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT)


def sources():
    return {name: (PLAN / name).read_bytes() for name in SOURCES}


def ledger(raw):
    """Use case IDs (including the original exception ordinal), never result totals."""
    flow, screen, mapping = (decode(raw[name]) for name in SOURCES[:3])
    require(flow["original_sha"] == screen["original_sha"] == DESIGN, "wrong design revision")
    rows = {}

    def add(key, kind, **metadata):
        require(key and key not in rows, f"duplicate case {key}")
        rows[key] = dict(kind=kind, **metadata)

    for item in flow["flows"]:
        group = item["flow_id"]
        require(item["source_sha"] == DESIGN and re.fullmatch(r"UC-\d\d-[A-Z]", group), "invalid flow")
        metadata = dict(flow_id=group, owner=item["owner_task_id"],
                        steps=[step["screen"] for step in item["expected_steps"]])
        normal = item["normal_case"]["case_id"]
        require(normal == f"UX5-{group}-N01", "normal case mismatch")
        add(normal, "normal", **metadata)
        for ordinal, exception in enumerate(item["exception_cases"], 1):
            key = exception["case_id"]
            require(key == f"UX5-{group}-E{ordinal:02}", "exception mismatch")
            add(key, "exception", **metadata)

    for item in screen["screens"]:
        key = item["screen_id"]
        require(re.fullmatch(r"S\d\d\.\d+", key), "invalid screen")
        add(key, "screen", owner=item["owner_task_id"], name=item["name"])

    sections = re.split(r"^### (E2E-\d\d) ", raw[SOURCES[3]].decode(), flags=re.M)
    ids = sections[1::2]
    require(set(ids) == mapping["journeys"].keys(), "journey map and plan disagree")
    for key, section in zip(ids, sections[2::2], strict=True):
        owners = re.search(r"^\*\*責任任務：\*\* (.+)。$", section, re.M)
        tasks = mapping["journeys"][key]
        require(owners and set(owners[1].split(", ")) | set(mapping["common_support"]) == set(tasks),
                f"{key} responsibilities disagree")
        add(key, "journey", owners=tasks, name=section.splitlines()[0])

    require(len(flow["flows"]) == flow["normal_case_count"] == flow["flow_count"] == 89
            and sum(len(item["exception_cases"]) for item in flow["flows"]) == flow["exception_count"] == 199
            and len(screen["screens"]) == screen["screen_mode_count"] == 60 and SCREEN in rows
            and len(ids) == 7 and len(rows) == 355, "incomplete ledger")
    return rows


def select(rows, requested):
    selected = []
    for key in requested:
        cases = [key] if key in rows else [k for k, row in rows.items() if row.get("flow_id") == key]
        require(cases, f"unknown case or flow {key}")
        require(not set(cases).intersection(selected), f"duplicate selection {key}")
        selected.extend(cases)
    require(selected, "empty selection")
    return selected


def binding(product_sha, tool_sha, run_id, channel, negative):
    """Resolve caller-supplied pins independently of the receipt and current branch name."""
    for sha in (product_sha, tool_sha):
        require(re.fullmatch("[0-9a-f]{40}", sha), "full lowercase SHA required")
    require(git("rev-parse", "HEAD").decode().strip() == tool_sha, "wrong tool checkout")
    require(git("rev-parse", "--verify", product_sha + "^{commit}").decode().strip() == product_sha,
            "wrong product commit")
    require(re.fullmatch("[a-zA-Z0-9_-]{1,80}", run_id), "invalid run ID")
    require(channel in ("chrome", "msedge") and type(negative) is bool, "invalid browser mode")
    raw = sources()
    paths = {HERE / name: (HERE / name).read_bytes()
             for name in ("receipt.py", "browser.mjs", "run.py", "test_runner.py")}
    paths.update({PLAN / name: data for name, data in raw.items()})
    for path, data in paths.items():
        expected = git("show", f"{tool_sha}:{path.relative_to(ROOT).as_posix()}")
        require(not path.is_symlink() and data == expected, f"modified {path.name}")
    fixture = git("show", f"{product_sha}:{FIXTURE}")
    context = dict(product_sha=product_sha, tool_sha=tool_sha, run_id=run_id, tenant_id=TENANT,
                   channel=channel, negative=negative, fixture_sha256=digest(fixture),
                   design_sha=DESIGN, source_sha256={k: digest(v) for k, v in raw.items()},
                   provider_mode="synthetic", persistence_mode="memory")
    return context, ledger(raw)


TEST_ID = "browser.mjs::workbench"
COMMANDS = ("archive", "install", "build", "playwright", "fixture", "browser")


def artifact(folder, name):
    # Only fixed filenames constructed by the verifier, never paths from a receipt.
    path = folder / name
    require(path.is_file() and not path.is_symlink() and path.stat().st_size, f"missing evidence {name}")
    return path.read_bytes()


def browser_evidence(folder, context, code):
    raw = artifact(folder, "browser.json")
    trace = decode(raw)
    evidence = {"browser.json": digest(raw)}
    edge = context["channel"] == "msedge"
    require(trace["binding"] == context and trace["entry"] == ENTRY, "mixed browser run or entry")
    require(trace["platform"] in ("win32", "darwin", "linux") and trace["os_version"]
            and (not edge or trace["platform"] == "win32") and trace["headed"] is edge,
            "invalid browser platform")
    require((trace["result"], code) in (("PASS", 0), ("FAIL", 1)), "browser exit mismatch")
    checks = trace["checks"]
    reason = trace.get("reason")
    require(isinstance(checks, list) and len(checks) <= len(WIDTHS), "invalid checks")
    if code == 0:
        require(not context["negative"] and not reason and len(checks) == len(WIDTHS), "incomplete smoke")
    elif reason == "completed-count":
        require(checks, "count assertion never reached")
    else:
        require(reason == "workbench-interaction", "unknown failure")

    for i, check in enumerate(checks):
        width = WIDTHS[i]
        require(check["width"] == width and check["height"] == 900 and check["locale"] == "zh-TW"
                and check["timezone"] == "Asia/Taipei" and check["role"] == "service-agent"
                and check["filter"] == "completed" and check["search"] == "合成瀏覽器驗收案件"
                and check["brand"] == ("Microsoft Edge" if edge else "Google Chrome")
                and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", check["version"])
                and check["version"] == checks[0]["version"], "invalid interaction trace")

        image, effects = f"work-{width}.png", f"effects-{width}.json"
        png = artifact(folder, image)
        require(png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and
                png[16:24] == width.to_bytes(4) + (900).to_bytes(4)
                and png.endswith(b"IEND\xaeB\x60\x82"), f"invalid screenshot {image}")
        data = artifact(folder, effects)
        evidence.update({image: digest(png), effects: digest(data)})
        side = decode(data)
        expected = 13 if context["negative"] else 12
        require(side["binding"] == context and side["width"] == width and check["expected"] == expected
                and side["screenshot_sha256"] == evidence[image],
                "mixed side effects or assertion")
        if code == 0 or reason == "completed-count":
            ids = check["ids"]
            require(len(ids) == len(set(ids)) == 12 and ids == checks[0]["ids"]
                    and all(re.fullmatch(r"support:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", key)
                            for key in ids),
                    "wrong synthetic records")
            before = side["before"]
            require(before == side["after"] and before["ids"] == ids and type(side["write_requests"]) is int
                    and side["write_requests"] == 0 and all(type(before[k]) is int and before[k] >= 0
                    for k in ("outbox", "relayed_events")), "side effect assertion")
            require((len(ids) == expected) == (code == 0), "count assertion mismatch")
    return trace["result"], reason, evidence


def report(folder, context, rows, selected, commands, problem=None):
    """Rebuild every row from the trusted catalog and the probe's raw observations."""
    require(selected and select(rows, selected) == selected, "invalid selection")
    require(not context["negative"] or selected == [SCREEN], "negative requires S00.1 alone")
    require(set(commands) <= set(COMMANDS) and all(type(c) is int for c in commands.values()),
            "invalid command log")
    if problem:
        require(isinstance(problem, str) and problem.strip(), "missing failure reason")
    elif SCREEN in selected:
        require(set(commands) == set(COMMANDS) and all(commands[k] == 0 for k in COMMANDS[:-1]),
                "missing or failed command")
    else:
        require(not commands, "unexpected commands")

    cases = []
    identity = {k: context[k] for k in ("product_sha", "tool_sha", "run_id", "tenant_id")}
    for key, source in rows.items():
        probe = key == SCREEN
        state, reason, evidence = "NOT_RUN", "not selected", {}
        if key in selected:
            state, reason = "BLOCKED", "no registered browser test"
            if probe:
                if problem:
                    reason = problem
                else:
                    state, reason, evidence = browser_evidence(folder, context, commands["browser"])
        cases.append(dict(case_id=key, source=source, **identity,
                          test_id=TEST_ID if probe else None, entry=ENTRY if probe else None,
                          scope="workbench_smoke" if probe else "unmapped",
                          executed=int(state in ("PASS", "FAIL")), skipped=0, result=state,
                          reason=reason, evidence=evidence))

    totals = {state: sum(row["result"] == state for row in cases)
              for state in ("PASS", "FAIL", "BLOCKED", "NOT_RUN")}
    # The only registered probe covers a small part of S00.1. Never promote it to a screen pass.
    outcome = "FAIL" if totals["FAIL"] else "BLOCKED" if totals["BLOCKED"] else "PARTIAL"
    return dict(schema="UX5-UAT/1", binding=context, selected=selected, commands=commands, problem=problem,
                cases=cases, totals=totals, coverage="PARTIAL", acceptance="NOT_RUN", result=outcome,
                exit_code={"PARTIAL": 0, "FAIL": 1, "BLOCKED": 2}[outcome])


def verify(folder, expected_digest, context, rows, selected):
    raw = artifact(folder, "receipt.json")
    require(digest(raw) == expected_digest, "receipt digest mismatch")
    recorded = decode(raw)
    expected = report(folder, context, rows, selected, recorded["commands"], recorded["problem"])
    # A closed comparison also rejects missing/duplicate rows, extra keys, skips and bool-as-int.
    require(json.dumps(expected, sort_keys=True, allow_nan=False) ==
            json.dumps(recorded, sort_keys=True, allow_nan=False), "receipt differs from ledger or evidence")
    return expected


def arguments(offline=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--product-sha", required=True)
    parser.add_argument("--tool-sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--channel", choices=("chrome", "msedge"), default="chrome")
    parser.add_argument("--negative", action="store_true", help="intentionally expect 13 instead of 12")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--case", action="append", help="ledger ID or flow group, repeatable (default S00.1)")
    group.add_argument("--all", action="store_true", help="unmapped cases will block")
    if offline:
        parser.add_argument("--receipt-sha256", required=True)
        parser.add_argument("--require-full", action="store_true", help="reject even successful partial runs")
    args = parser.parse_args()
    context, rows = binding(args.product_sha, args.tool_sha, args.run_id, args.channel, args.negative)
    selected = list(rows) if args.all else select(rows, args.case or [SCREEN])
    require(not args.negative or selected == [SCREEN], "negative requires S00.1 alone")
    return args, context, rows, selected


def main():
    try:
        args, context, rows, selected = arguments(offline=True)
        result = verify(args.folder, args.receipt_sha256, context, rows, selected)
        print(result["result"], result["totals"], "acceptance:", result["acceptance"])
        if args.require_full and result["coverage"] != "FULL":
            return 2
        return result["exit_code"]
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        print("Invalid UX5 evidence:", error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
