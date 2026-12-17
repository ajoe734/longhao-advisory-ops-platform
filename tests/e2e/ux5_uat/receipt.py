"""Source-bound UX5 coverage and offline verification. No product acceptance authority."""
import argparse
from collections.abc import Callable
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple
from uuid import UUID
from zlib import crc32

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PLAN = ROOT / "project/reviews/2026-12-15-ux5"
SOURCES = ("flow-acceptance.json", "screen-acceptance.json", "e2e-task-map.json", "e2e-acceptance-plan.md")
DESIGN = "e6860703a5c3fa1743d0031928b95c8d03653df6"
FIXTURE = "apps/admin/tests/serve-workbench.py"
TENANT = "3e624789-e990-5c6b-bf39-82de2afce2c8"
SCREEN = "S00.1"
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
            and len(screen["screens"]) == screen["screen_mode_count"] == 60 and PROBES.keys() <= rows.keys()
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
             for name in ("receipt.py", "run.py", "test_runner.py", *(p.script for p in PROBES.values()))}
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


SETUP = ("archive", "install", "build", "playwright", "fixture")


class Probe(NamedTuple):
    script: str
    name: str
    entry: str
    scope: str
    validate: Callable
    population: bool = False

    @property
    def command(self):
        return Path(self.script).stem

    @property
    def test_id(self):
        return f"{self.script}::{self.name}"


def probes(selected):
    return [probe for key, probe in PROBES.items() if key in selected]


def validate_selection(context, selected):
    require(not context["negative"] or selected == [SCREEN], "negative requires S00.1 alone")
    require(context.get("selected", selected) == selected, "mixed selection")
    if any(probe.population for probe in probes(selected)):
        require(context["product_sha"] == context["tool_sha"] and context.get("selected") == selected,
                "audit requires the same revision and selection")


def same(left, right):
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def artifact(folder, name):
    # Only fixed filenames constructed by the verifier, never paths from a receipt.
    path = folder / name
    require(path.is_file() and not path.is_symlink() and path.stat().st_size, f"missing evidence {name}")
    return path.read_bytes()


def screenshot(folder, image, width):
    png = artifact(folder, image)
    require(png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and
            png[16:24] == width.to_bytes(4) + (900).to_bytes(4)
            and png.endswith(b"IEND\xaeB`\x82"), f"invalid screenshot {image}")
    offset = 8
    pixels = 0
    while offset < len(png):
        length = int.from_bytes(png[offset:offset + 4])
        end = offset + 8 + length
        require(end + 4 <= len(png) and crc32(png[offset + 4:end]) == int.from_bytes(png[end:end + 4]),
                f"corrupt screenshot {image}")
        if png[offset + 4:offset + 8] == b"IDAT":
            pixels += length
        offset = end + 4
    require(pixels > 0, f"empty screenshot {image}")
    return digest(png)


def browser_evidence(folder, context, probe, code):
    name = f"{probe.command}.json"
    raw = artifact(folder, name)
    trace = decode(raw)
    evidence = {name: digest(raw)}
    edge = context["channel"] == "msedge"
    require(same(trace["binding"], context) and trace["entry"] == probe.entry, "mixed browser run or entry")
    require(trace["platform"] in ("win32", "darwin", "linux") and trace["os_version"]
            and (not edge or trace["platform"] == "win32") and trace["headed"] is edge,
            "invalid browser platform")
    require((trace["result"], code) in (("PASS", 0), ("FAIL", 1)), "browser exit mismatch")
    checks = trace["checks"]
    require(isinstance(checks, list) and len(checks) <= len(WIDTHS), "invalid checks")
    if code == 0:
        require(not context["negative"] and not trace.get("reason") and len(checks) == len(WIDTHS),
                "incomplete probe")
    for i, check in enumerate(checks):
        require(check["width"] == WIDTHS[i] and type(check["width"]) is int, "unexpected width")
        if code == 0 or trace.get("reason") == "completed-count":
            require(check["height"] == 900 and check["locale"] == "zh-TW"
                    and check["timezone"] == "Asia/Taipei"
                    and check["brand"] == ("Microsoft Edge" if edge else "Google Chrome")
                    and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", check["version"])
                    and check["version"] == checks[0]["version"], "invalid browser observations")
    reason = probe.validate(folder, context, trace, code, evidence)
    return trace["result"], reason, evidence


def workbench_evidence(folder, context, trace, code, evidence):
    checks = trace["checks"]
    reason = trace.get("reason")
    if reason == "completed-count":
        require(checks, "count assertion never reached")
    elif code:
        require(reason == "workbench-interaction", "unknown failure")

    for i, check in enumerate(checks):
        width = WIDTHS[i]
        require(check["role"] == "service-agent" and check["filter"] == "completed"
                and check["search"] == "合成瀏覽器驗收案件", "invalid interaction trace")
        image, effects = f"work-{width}.png", f"effects-{width}.json"
        data = artifact(folder, effects)
        evidence.update({image: screenshot(folder, image, width), effects: digest(data)})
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
    return reason


LEAD = "c3601c02-757f-5217-8e71-5f75cebff2e9"
REVIEWER = "f0450806-07e0-5931-b40d-1fd3acd5d570"
GAP = "母體筆數不足以按規則抽樣。請核對來源範圍與抽樣數量。確認後請按「重新載入」核對計畫。"


def canonical(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode())


def audit_plan(check, context, world, proofs):
    """Reconstruct the scoped manifest, ranking and pack digest from original records."""
    plan_id = check["plan_id"]
    plan = world["plans"][plan_id]
    scope = world["scope"]
    approval = plan["approval"]
    require(isinstance(plan_id, str) and str(UUID(plan_id)) == plan_id and plan["title"] == f"合成抽樣 {context['run_id']} {check['width']}"
            and plan["state"] == "evidence_ready" and plan["version"] == 6
            and plan["tenant_id"] == context["tenant_id"] == TENANT and plan["lead_id"] == LEAD
            and plan["reviewer_id"] == approval["actor_id"] == REVIEWER
            and approval["scope_sha256"] == canonical(scope), "invalid approved plan")
    sources = world["originals"]
    ids = [r["id"] for r in sources]
    require(ids == sorted(set(ids)) and [r["outcome"] for r in sources] == ["success", "failed", "denied"],
            "missing or duplicate source")
    manifest = []
    steps = [
        dict(action="create", actor="internal-auditor", status=201, expected_version=0, version=1),
        dict(action="approve", actor="audit-reviewer", status=200, expected_version=1, version=2),
        dict(action="initial", actor="internal-auditor", status=200, ids=ids[:2]),
        dict(action="reject", actor="internal-auditor", status=409, expected_version=2,
             source_id=ids[0], code="AUDIT_POPULATION_INSUFFICIENT", message=GAP),
        dict(action="unchanged", actor="internal-auditor", status=200, version=2),
        dict(action="supplement", actor="internal-auditor", status=200, ids=ids),
    ]
    samples = plan["samples"]
    originals = []
    for i, (row, sample) in enumerate(zip(sources, samples, strict=True)):
        snapshot = {k: row[k] for k in SNAPSHOT_FIELDS}
        sha = canonical(snapshot)
        require(isinstance(row["id"], str) and str(UUID(row["id"])) == row["id"] and row["classification"] == "internal"
                and row["actor_id"] == LEAD and row["aggregate_type"] == "control_exception"
                and scope["scopes"] == [dict(aggregate_type="control_exception", aggregate_id=row["aggregate_id"])]
                and scope["period_start"] <= row["occurred_at"][:10] < scope["period_end"]
                and datetime.fromisoformat(row["occurred_at"]) <= datetime.fromisoformat(approval["at"])
                <= datetime.fromisoformat(sample["captured_at"])
                and type(row["version"]) is int and row["version"] == 1, "invalid source or snapshot time")
        manifest.append(dict(id=row["id"], version=row["version"], outcome=row["outcome"], source_sha256=sha))
        require(isinstance(sample["id"], str) and str(UUID(sample["id"])) == sample["id"] and sample["captured_by"] == LEAD
                and sample["collection_minutes"] == 10 and sample["selection_reason"] == "合成選樣"
                and sample["source_sha256"] == sha and same(sample["snapshot"], snapshot)
                and same(sample["source"], {k: row[k] for k in SOURCE_FIELDS}), "sample differs from original")
        steps.append(dict(action="sample", actor="internal-auditor", status=201, expected_version=i + 2,
                          version=i + 3, source_id=row["id"], sample_id=sample["id"], source_sha256=sha))
        originals.append(dict(action="original", actor="internal-auditor", status=200, sample_id=sample["id"],
                              readonly=True, snapshot=dict(snapshot, source_sha256=sha, captured_at=sample["captured_at"])))

    def declaration(count, revision):
        return dict(complete=True, count=count, source_version=revision, tenant_id=TENANT,
                    as_of=approval["at"], scope_sha256=canonical(scope), manifest_sha256=canonical(manifest[:count]),
                    outcomes=["denied", "failed", "success"])

    full = declaration(3, "synthetic-controls-v2")
    require(same(proofs, [declaration(2, "synthetic-controls-v1")] + [full] * 4), "source proof mismatch")
    population = dict(full, scope=scope, manifest=manifest, outcome_counts={"success": 1, "failed": 1, "denied": 1})
    require(same(plan["population"], population), "population mismatch")

    def rank(key):
        return canonical(dict(id=key, seed=AUDIT_POLICY["seed"], manifest_sha256=full["manifest_sha256"])), key

    lock = dict(policy=AUDIT_POLICY, selection_version=3, lock_version=6,
                population_sha256=canonical(population), source_ids=sorted(ids, key=rank))
    require(same(plan["sample_lock"], lock), "stored lock mismatch")
    pack = dict(plan["evidence_pack"])
    sha = pack.pop("sha256")
    sample_ids = [s["id"] for s in samples]
    require(len(set(sample_ids)) == 3 and pack["sample_ids"] == sample_ids and pack["prepared_by"] == LEAD
            and pack["scope_sha256"] == canonical(scope) and pack["collection_minutes"] == 30
            and sha == canonical(dict(pack=pack, sample_lock=lock, sources=[m["source_sha256"] for m in manifest])),
            "evidence pack mismatch")
    steps.extend([dict(action="lock", actor="internal-auditor", status=200, expected_version=5, version=6),
                  dict(action="reload", actor="internal-auditor", status=200, version=6, pack_sha256=sha)])
    require(same(check["steps"], steps + originals), "missing or mixed audit assertions")


def audit_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "audit-world.json")
    evidence["audit-world.json"] = digest(raw)
    world = decode(raw)
    checks = trace["checks"]
    require(same(world["binding"], context) and len(checks) == len(WIDTHS)
            and set(trace) == {"binding", "entry", "platform", "os_version", "headed", "checks", "result"},
            "mixed audit world or incomplete trace")
    failures = []
    for check in checks:
        width = check["width"]
        images = check["screenshots"]
        require(isinstance(images, dict) and images.keys() <= {"gap", "locked", "failure"}, "invalid screenshots")
        for state in images:
            name = f"audit-{state}-{width}.png"
            evidence[name] = screenshot(folder, name, width)
            require(images[state] == evidence[name], "audit screenshot mismatch")
        if check["result"] == "FAIL":
            require(code == 1 and check["stage"] and check["failure"], "invalid audit failure")
            failures.append(f"{width} {check['stage']} {check['failure']}")
        else:
            require(check["result"] == "PASS" and set(images) == {"gap", "locked"}
                    and set(check) == {"width", "height", "locale", "timezone", "brand", "version", "steps",
                                       "screenshots", "plan_id", "result"}, "invalid audit observation")
    if code:
        require(failures, "missing audit failure")
        return ", ".join(failures)
    require(len(world["plans"]) == len(WIDTHS) and set(world["plans"]) == {c["plan_id"] for c in checks}
            and len(world["proofs"]) == 5 * len(WIDTHS), "mixed plans or missing proofs")
    for i, check in enumerate(checks):
        audit_plan(check, context, world, world["proofs"][5 * i:5 * (i + 1)])
    return None


PROBES = {
    SCREEN: Probe("browser.mjs", "workbench", "/admin/?as=service-agent#/work", "workbench_smoke", workbench_evidence),
    "S20.1": Probe("audit.mjs", "audit", "/admin/?as=internal-auditor#/audit/evidence",
                   "audit_population_lock", audit_evidence, population=True),
}


def report(folder, context, rows, selected, commands, problem=None):
    """Rebuild every row from the trusted catalog and the probe's raw observations."""
    require(selected and select(rows, selected) == selected, "invalid selection")
    validate_selection(context, selected)
    active = probes(selected)
    expected = (set(SETUP) | {p.command for p in active}) if active else set()
    require(set(commands) <= expected and all(type(c) is int for c in commands.values()),
            "invalid command log")
    if problem is not None:
        require(isinstance(problem, str) and problem.strip(), "missing failure reason")
    elif active:
        require(set(commands) == expected and all(commands[k] == 0 for k in SETUP),
                "missing or failed command")
    else:
        require(not commands, "unexpected commands")

    cases = []
    identity = {k: context[k] for k in ("product_sha", "tool_sha", "run_id", "tenant_id")}
    for key, source in rows.items():
        probe = PROBES.get(key)
        state, reason, evidence = "NOT_RUN", "not selected", {}
        if key in selected:
            state, reason = "BLOCKED", "no registered browser test"
            if probe:
                if problem:
                    reason = problem
                else:
                    state, reason, evidence = browser_evidence(folder, context, probe, commands[probe.command])
        cases.append(dict(case_id=key, source=source, **identity,
                          test_id=probe.test_id if probe else None, entry=probe.entry if probe else None,
                          scope=probe.scope if probe else "unmapped",
                          executed=int(state in ("PASS", "FAIL")), skipped=0, result=state,
                          reason=reason, evidence=evidence))

    totals = {state: sum(row["result"] == state for row in cases)
              for state in ("PASS", "FAIL", "BLOCKED", "NOT_RUN")}
    # No registered probe grants a complete screen or acceptance pass.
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
    require(same(expected, recorded), "receipt differs from ledger or evidence")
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
    context["selected"] = selected
    validate_selection(context, selected)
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
