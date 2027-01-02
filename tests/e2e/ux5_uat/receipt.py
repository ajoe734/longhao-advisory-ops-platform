"""Source-bound UX5 coverage and offline verification. No product acceptance authority."""
import argparse
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from functools import cache
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple
from uuid import NAMESPACE_URL, UUID, uuid5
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
ASSESSMENT_FIELDS = ("id", "tenant_id", "customer_id", "version", "state", "questionnaire_version", "rule_version")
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
            and ids == list(JOURNEYS) and len(rows) == 355, "incomplete ledger")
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
             for name in ("receipt.py", "run.py", "test_runner.py", "journeys.mjs", *(p.script for p in PROBES.values()))}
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
    same_revision: bool = False
    world: bool = False
    fixture: str = "workbench"
    json_prefix: str = ""

    @property
    def evidence_stem(self):
        return self.json_prefix + self.command

    @property
    def command(self):
        return Path(self.script).stem

    @property
    def test_id(self):
        return f"{self.script}::{self.name}"


def probes(selected):
    return [probe for key, probe in PROBES.items() if key in selected]


def active_probes(selected):
    return probes(selected) + ([JOURNEY_PROBE] if journey_nodes(selected) else [])


def validate_selection(context, selected):
    require(not context["negative"] or selected == [SCREEN], "negative requires S00.1 alone")
    require(context.get("selected", selected) == selected, "mixed selection")
    if any(probe.same_revision for probe in active_probes(selected)):
        require(re.fullmatch("[a-f0-9]{40}", context["product_sha"]) and context["product_sha"] == context["tool_sha"]
                and context.get("selected") == selected,
                "probe requires the same revision and selection")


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
    name = f"{probe.evidence_stem}.json"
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
    interrupted = []
    observed_version = None
    for i, check in enumerate(checks):
        require(check["width"] == WIDTHS[i] and type(check["width"]) is int, "unexpected width")
        # revenue.mjs records the exception before viewport metadata is available.
        if code == 1 and probe.command == "revenue" and "failure" in check:
            failure = check["failure"]
            width = check["width"]
            require(check["result"] == "FAIL" and failure in ("timeout", "interaction")
                    and isinstance(check["steps"], list), "invalid revenue interruption")
            image = f"revenue-failure-{width}.png"
            evidence[image] = screenshot(folder, image, width)
            require(check["screenshots"]["failure"] == evidence[image], "wrong interruption screenshot")
            interrupted.append(f'{width} {failure} after {len(check["steps"])} steps')
            continue
        if code == 0 or trace.get("reason") == "completed-count" or "failures" in check:
            require(check["height"] == 900 and check["locale"] == "zh-TW"
                    and check["timezone"] == "Asia/Taipei"
                    and check["brand"] == ("Microsoft Edge" if edge else "Google Chrome")
                    and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", check["version"])
                    and observed_version in (None, check["version"]), "invalid browser observations")
            observed_version = check["version"]
    if interrupted:
        finance_world(folder, context, evidence, "revenue")
        return "BLOCKED", ", ".join(interrupted), evidence
    reason = probe.validate(folder, context, trace, code, evidence)
    require("skip" not in trace and "skipped" not in trace
            and all("skip" not in check and "skipped" not in check for check in checks), "skip marker")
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


def analytics_steps(check):
    """Match exact requests, observations and records to the pinned synthetic December ledger."""
    steps = check["steps"]
    require(isinstance(steps, list) and len(steps) == 10, "missing analytics assertions")
    base = "/api/v1/analytics/"
    metric = "service_cost_per_customer"
    records = f"metrics/{metric}/records"
    finance, service = "finance-operator", "service-agent"
    gap = dict(period_start="2026-11-02", period_end="2026-12-01", mode="module_data")
    mock = dict(period_start="2026-12-01", period_end="2027-01-01", mode="mock_reconciliation")

    def instant(value):
        require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", value),
                "invalid analytics time")
        return datetime.fromisoformat(value)

    gap_time, mock_time, service_time = (steps[i]["period"]["as_of"] for i in (0, 2, 5))
    source_time = "2026-12-02T01:00:00Z"
    require(instant(check["started"]) <= instant(gap_time) < instant(mock_time) < instant(service_time)
            <= instant(check["finished"]) and instant(source_time) <= instant(mock_time),
            "analytics snapshot outside run or out of order")

    def response(actor, path, filters, timestamp, **fields):
        query = dict(filters)
        if path != "metrics":
            query["as_of"] = timestamp
        if path == records:
            query.update(offset="0", group="online_model")
        period = dict(start=filters["period_start"], end=filters["period_end"], timezone="Asia/Taipei", as_of=timestamp)
        return dict(actor=actor, path=base + path, query=query, status=200, period=period,
                    mode=filters["mode"], metric_version="ux4-kpi-v2", **fields)

    def rejection(actor, path, query, **fields):
        return dict(actor=actor, path=base + path, query=query, status=403, code="ANALYTICS_ACCESS_DENIED", **fields)

    version = "mock-three-service-chains-2026-12-v1"
    # Fixed controls from MockFacts.ACTIVE_CUSTOMERS and COSTS, independent of the recorded totals.
    source_ids = ["model-1", "model-2", "shared-study-1", "ai-invoice-1", "data-license-1", "platform-invoice-1"]
    refs = [dict(module="MOCK", resource="active_service_customer" if i < 2 else "cost_input",
                 id=key, at=source_time, version=version, link=None) for i, key in enumerate(source_ids)]
    amounts = dict(numerator="248.35", denominator="2")
    original = dict(id="service-cost-online_model", at=source_time, group="online_model", state="observed",
                    sources=refs, **amounts)
    segment = dict(key="online_model", value="124.175", state="complete", observations=1, pending=0, gaps=[], **amounts)
    summary = dict(id=metric, value=None, numerator=None, denominator=None, snapshot_visible=True)
    segmented = dict(**summary, source_version=version, state="segmented", segment=segment,
                     display="124.175 元", gaps=[], mock_label=1)
    unavailable = "不可計算"
    money_gaps = steps[1]["gaps"]
    require(isinstance(money_gaps, list) and "尚缺同期間成本及有效服務戶清冊。" in money_gaps
            and "五類必要成本尚未完整歸集。" in money_gaps
            and all(isinstance(g, str) and g.strip() for g in money_gaps), "missing finance gap")
    restricted = dict(mock, as_of=service_time)
    expected = [
        response(finance, "metrics", gap, gap_time, **summary, state="unavailable", display=unavailable,
                 source_version="m13-fulfillment-v1", gaps=["尚缺完整成本清冊及可核對的同期有效服務戶。"],
                 gaps_visible=True, mock_label=0, can_drill=True, can_view_economics=True),
        response(finance, "service-economics", gap, gap_time, state="unavailable", close_state=None,
                 gaps=money_gaps, gaps_visible=True, total_cost=None, contribution=None, contributions=[unavailable] * 4),
        response(finance, "metrics", mock, mock_time, **segmented, buttons=4, can_drill=True, can_view_economics=True),
        response(finance, "service-economics", mock, mock_time, state="complete", close_state="mock_closed",
                 gaps=[], gaps_visible=True, total_cost="800.01", contribution="4999.99",
                 contributions=["4,999.99", "351.65", "1,561.67", "3,086.67"]),
        response(finance, records, mock, mock_time, metric=metric, source_version=version, records=[original],
                 total=1, next_offset=None, gaps=[], visible_ids=source_ids, editable=0),
        response(service, "metrics", mock, service_time, **segmented, buttons=0, details=0, detail_requests=0,
                 can_drill=False, can_view_economics=False),
        rejection(service, records, dict(restricted, offset="0", group="online_model")),
        rejection(service, "service-economics", restricted),
        dict(actor="sales", path=base + "metrics", query=mock, status=403,
             message="目前身分無權查看此資料。", tables=0, detail_requests=0),
        rejection("sales", "metrics", mock),
    ]
    for index, (actual, required) in enumerate(zip(steps, expected, strict=True)):
        require(same(actual, required), f"invalid analytics observation {index + 1} at {check['width']}")


def screen_evidence(folder, trace, code, evidence, name, states, extra=(), *, measured=False):
    checks = trace["checks"]
    require(len(checks) == len(WIDTHS)
            and set(trace) == {"binding", "entry", "platform", "os_version", "headed", "checks", "result"},
            f"incomplete {name} trace")
    failures = []
    for check in checks:
        width = check["width"]
        images = check["screenshots"]
        require(isinstance(images, dict) and images.keys() <= states | {"failure"}, f"invalid {name} images")
        for state, sha in images.items():
            path = f"{name}-{state}-{width}.png"
            evidence[path] = screenshot(folder, path, width)
            require(sha == evidence[path], f"{name} screenshot mismatch")
        if check["result"] == "FAIL" and not measured:
            require(code == 1 and check["stage"] and check["failure"] in ("timeout", "interaction"),
                    f"invalid {name} failure")
            failures.append(f"{width} {check['stage']} {check['failure']}")
            continue
        require((check["result"] == "PASS" or measured and check["result"] == "FAIL") and images.keys() == states
                and len(set(images.values())) == len(states) and set(check) == {
            "width", "height", "locale", "timezone", "brand", "version", "result", "steps", "screenshots",
            "before", "after", "started", "finished", "write_requests", "external_requests", *extra,
        }, f"invalid {name} check")
        before = check["before"]
        require(set(before) == {"outbox", "relayed_events", "assets", "pending_retries"}
                and all(type(x) is int and x >= 0 for x in before.values()), f"invalid {name} counters")
    if code and not measured:
        require(failures, f"missing {name} failure")
        return ", ".join(failures)
    return None


def analytics_evidence(folder, context, trace, code, evidence):
    failure = screen_evidence(folder, trace, code, evidence, "analytics",
                              {"gap", "summary", "drill", "restricted", "denied"})
    for check in trace["checks"]:
        if check["result"] == "PASS":
            require(same(check["before"], check["after"])
                    and same([check["write_requests"], check["external_requests"]], [0, 0]),
                    "unexpected analytics side effect")
            analytics_steps(check)
    return failure


# Independent controls for qa.test_ux_v4_matching.catalog with US restricted.
MODELS = (
    ("model-a", "低風險模型", "eligible", "meets_versioned_rules", "符合資格", "符合該次評估規則"),
    ("model-b", "平衡模型", "eligible", "meets_versioned_rules", "符合資格", "符合該次評估規則"),
    ("model-review", "待確認模型", "needs_review", "fixed_offer_unavailable", "需釐清", "固定方案或上架版本待確認"),
    ("model-foreign", "跨境模型", "excluded", "market_restricted", "已排除", "市場受限制"),
    ("model-paused", "已暫停模型", "excluded", "listing_unavailable", "已排除", "型錄未開放新訂閱"),
)


def matching_views(world):
    """Rebuild the stale seed and the only new evaluation from the fixed inputs."""
    subject = world["assessment"]
    customer, assessment = subject["customer_id"], subject["id"]
    require(str(UUID(customer)) == customer and str(UUID(assessment)) == assessment and customer != assessment
            and same(subject, dict(customer_id=customer, id=assessment, tenant_id=TENANT, state="suitable", version=1,
                                   questionnaire_version="m03-suitability-questionnaire-v1",
                                   rule_version="m03-suitability-rule-v1")), "wrong matching subject")
    first = world["commands"][0]["view"]
    require(isinstance(first["history"], list) and len(first["history"]) == 2, "missing matching history")
    old_at, at = first["history"][1]["evaluated_at"], first["evaluated_at"]
    risk = world["risk_at"]
    prior_at, updated_at, risk_at, ready_at = map(datetime.fromisoformat, (old_at, at, risk, world["profile_ready_at"]))
    require(prior_at < ready_at <= updated_at, "wrong matching Profile time")
    if "S09.1" in world["binding"]["selected"]:
        require(risk_at <= prior_at, "shared matching catalog must predate both assessments")
    else:
        require(ready_at <= risk_at <= updated_at, "wrong matching source time")
    rule = "synthetic-match-v1"
    prior = dict(evaluation_version=1, evaluated_at=old_at, state="needs_review", rule_version=rule)
    latest = dict(evaluation_version=2, evaluated_at=at, state="eligible", rule_version=rule)
    common = dict(assessment_ref=assessment, profile_version="1:4:m03-suitability-rule-v1",
                  handoff_id=None, declined=False, clarification_requested=False)
    stale = dict(common, **prior, version=2, stale=True, reason="evaluation_stale", candidates=[], history=[prior],
                 cohort=f"{old_at[:7]}/{rule}")
    offer = dict(offer_version="fixed-v1", service_name="模型研究訂閱", billing_interval="year",
                 amount="1500.00", currency="TWD", term_months=12)
    candidates = [
        dict(portfolio_ref=ref, name=name, state=state, reason=reason, listing_version=1, description_version="desc-1",
             description=("核准的通用說明甲", "核准的通用說明乙")[i] if i < 2 else "通用說明",
             market="US" if ref == "model-foreign" else "TW", risk_level="moderate" if ref == "model-b" else "low",
             risk_as_of=risk, offer=offer if state == "eligible" else None)
        for i, (ref, name, state, reason, _, _) in enumerate(MODELS)]
    current = dict(common, **latest, version=3, stale=False, reason="eligible_listings", candidates=candidates,
                   history=[latest, prior], cohort=f"{at[:7]}/{rule}")
    # The immutable command receipt excludes sale status. Only the live response has it.
    live = dict(current, candidates=[
        dict(row, sale_status="available") if row["state"] == "eligible" else row for row in candidates
    ])
    return stale, current, live


def matching_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "matching-world.json")
    evidence["matching-world.json"] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT, "mixed matching world")
    failure = screen_evidence(folder, trace, code, evidence, "matching",
                              {"result", "reasons", "reload", "denied"}, ("committed",))
    if failure:
        return failure

    before = dict(version=2, runs=1, receipts=0, activity=1, audits=1, outbox=1, handoffs=0, clarifications=0)
    after = dict(before, version=3, runs=2, receipts=1, activity=2, audits=2, outbox=2)
    require(same(world["before"], before) and same(world["counts"], after)
            and all(isinstance(world[key], list) and len(world[key]) == 1 for key in ("commands", "audits", "events")),
            "missing or duplicate matching effects")
    stale, stored, view = matching_views(world)
    subject = world["assessment"]
    reviewer, actor_id = "suitability-reviewer", "3ba11226-c035-595a-a650-055fb80ddeda"
    assessment = f"/api/v1/suitability-assessments/{subject['id']}"
    staff = f"/api/v1/customers/{subject['customer_id']}/portfolio-matching"
    entry = trace["entry"].replace(":id", subject["id"])
    opened = dict(actor=reviewer, method="GET", path=assessment, status=200, etag='"1"', assessment=subject,
                  entry=entry, lookup=subject["customer_id"])
    disabled = dict(disabled=True, reason="尚無新資料、新規則或核定重評事件，暫不需重新評估。")
    display = dict(profile=f"Profile 版本 {view['profile_version']} · 評估 2",
                   fields={"客戶 ID": subject["customer_id"], "目前匹配資料版本": "3",
                           "Profile 版本": view["profile_version"], "適合度評估引用": subject["id"],
                           "評估版本": "2", "規則版本": view["rule_version"]},
                   reevaluation=disabled, drawer_reevaluation=disabled,
                   subscribable=[name for _, name, state, *_ in MODELS if state == "eligible"],
                   visible=[[name, label] for _, name, _, _, label, _ in MODELS],
                   reasons=[[ref, f"{label} · {reason}"] for ref, _, _, _, label, reason in MODELS])
    denied = dict(actor="sales", method="GET", status=403)
    payload = dict(action="evaluate", actor_id=actor_id, purpose="suitability_review",
                   evaluation_version=2, rule_version=view["rule_version"])
    previous = None
    relay_start, relay = world["relay_start"], world["relay"]
    require(type(relay_start) is int and relay_start >= 0 and isinstance(relay, list), "invalid matching relay")
    command, audit, event = (world[key][0] for key in ("commands", "audits", "events"))
    key, correlation = command["key_sha256"], audit["correlation"]
    require(re.fullmatch("[a-f0-9]{64}", key) and str(UUID(correlation)) == correlation, "invalid matching command")
    require(same(command, dict(actor_id=actor_id, mode="staff", key_sha256=key, action=["evaluate"], view=stored))
            and same(audit, dict(correlation=correlation, actor_id=actor_id, action="m03.evaluate_portfolio_matching",
                                 version=3, reason="evaluate", result="succeeded"))
            and same(event, dict(correlation=correlation, sequence=2, version=3,
                                 type="portfolio_matching.action_recorded", payload=payload)),
            "wrong matching original")
    post = dict(actor=reviewer, method="POST", path=staff + "/evaluations", status=200, request={"action": "evaluate"},
                if_match='"2"', etag='"3"', replayed="false", key_sha256=key, correlation=correlation, view=view)
    # Other probes can keep the shared world running after our last viewport.
    # They must never cause a second relay of the same matching command.
    matching = dict(type=event["type"], aggregate="portfolio_matching", correlation=correlation)
    require(relay.count(matching) == 1, "unexpected matching relay")
    evaluated_at = datetime.fromisoformat(view["evaluated_at"])
    previous_end = None
    for i, check in enumerate(trace["checks"]):
        initial = view if i else stale
        read = dict(actor=reviewer, method="GET", path=staff, status=200)
        expected = [
            opened, dict(read, etag=f'"{initial["version"]}"', view=initial),
            *([] if i else [post]),
            display, opened, dict(read, etag='"3"', view=view), display,
            dict(denied, path=assessment, code="forbidden", message="此評估不存在或不在你的授權範圍。",
                 matching_requests=0, cleared=True),
            dict(denied, path=staff, code="matching_staff_required"),
        ]
        require(same(check["steps"], expected), f"invalid matching assertions at {check['width']}")
        baseline = check["before"]
        committed = check["committed"]
        start, end = baseline["relayed_events"], committed["relayed_events"]
        require(type(end) is int and relay_start <= start <= end <= relay_start + len(relay)
                and (same(previous, baseline) and start == end if i else start == relay_start and start < end)
                and same(committed, dict(baseline, relayed_events=end)) and same(check["after"], committed)
                and same([check["write_requests"], check["external_requests"]], [0 if i else 1, 0]),
                "unexpected matching side effect")
        # POST advances the shared synthetic workers. Only independently correlated
        # M09 delivery retries may accompany the one matching event in this interval.
        interval = relay[start - relay_start:end - relay_start]
        require(interval.count(matching) == (0 if i else 1) and all(
            row == matching or (row["type"] == "delivery.status_changed" and row["aggregate"] == "delivery"
                                and str(UUID(row["correlation"])) == row["correlation"] != correlation)
            for row in interval), "unexpected matching relay")
        previous = committed
        start, end = (datetime.fromisoformat(check[key]) for key in ("started", "finished"))
        require(start.tzinfo is not None and end.tzinfo is not None and start <= end,
                "invalid matching interval")
        if previous_end is None:
            require(evaluated_at.tzinfo is not None and start <= evaluated_at <= end,
                    "wrong matching evaluation time")
        else:
            require(previous_end <= start, "out-of-order matching observations")
        previous_end = end
    return None


MEMBER = "070fbe32-6f45-569e-850f-92d727ca8b74"
OTHER_MEMBER = "c2679725-0804-54b9-9665-40b373afcdca"
MEMBER_POLICY = "親帶專屬投組僅使用已授權的會員資料提供建議。執行回報為會員自行提供的證據。"


def member_originals(world):
    """Reconcile the immutable source, live M02 authority, aggregate and two setup transactions."""
    snapshot = world["before"]
    require(same(snapshot, world["after"]), "member state changed during reads")
    authority = snapshot["authority"]
    contract, entitlement = world["contract"], world["entitlement"]
    cid, customer = contract["id"], contract["customer_id"]
    require(same(contract, dict(tenant_id=TENANT, id=cid, customer_id=customer, state="effective",
                                version=2, services=["MEMBER_PORTFOLIO"]))
            and same(entitlement, dict(tenant_id=TENANT, id=authority["entitlement_id"], customer_id=customer,
                                       contract_id=cid, state="active", version=2, service_code="MEMBER_PORTFOLIO",
                                       valid_from=entitlement["valid_from"], valid_until=authority["entitlement_valid_until"])),
            "invalid member contract or entitlement")
    ref = str(uuid5(NAMESPACE_URL, f"longhao:member-portfolio:{TENANT}:{cid}"))
    profile = authority["profile_version"]
    source = snapshot["state"]["portfolio"]
    auth, = snapshot["state"]["authorizations"]
    policy = dict(policy_version="synthetic-member-portfolio-v1", policy_sha256=digest(MEMBER_POLICY.encode()))
    require(type(profile) is int and profile > 0 and same(authority, dict(
        tenant_id=TENANT, contract_id=cid, customer_id=customer, member_id=MEMBER, member_portfolio_ref=ref,
        entitlement_id=entitlement["id"], entitlement_version=entitlement["version"],
        entitlement_valid_until=entitlement["valid_until"], profile_version=profile, authorization_version=1,
        authorization_record_id=auth["id"], authorization_id=auth["analysis_grant_id"],
        agent_ref="synthetic-member-agent-01", source_snapshot_id=world["source_id"],
        source_as_of=source["source_as_of"], source_valid_until=source["source_valid_until"], bound_at=source["bound_at"],
    )), "wrong member authority")
    require(same(auth, dict(**policy, id=auth["id"], member_id=MEMBER, version=1, profile_version=profile,
                            recorded_at=auth["recorded_at"], analysis_grant_id=auth["analysis_grant_id"],
                            scopes=["member_portfolio_analysis"])), "wrong member consent")
    require(same(source, dict(member_portfolio_ref=ref, authorization_id=auth["analysis_grant_id"],
                              profile_version=profile, advisor_id="633175c8-2ba7-5d54-ac72-2989a984b7f5",
                              source_snapshot_id=world["source_id"], source_kind="authorized_member_snapshot",
                              source_ref="synthetic-holdings-17", agent_ref=authority["agent_ref"],
                              investment_condition_ref="synthetic-investment-context-01",
                              source_sha256=digest(b"synthetic holding source"), source_as_of=authority["source_as_of"],
                              source_received_at=source["source_received_at"], bound_at=authority["bound_at"],
                              source_valid_until=authority["source_valid_until"])), "wrong member source")
    require(same(snapshot["state"], dict(authorizations=[auth], portfolio=source, source_history=[source],
                                         adoption_reports=[])) and same(snapshot["version"], 2),
            "wrong member aggregate")
    ids = [cid, customer, entitlement["id"], auth["id"], auth["analysis_grant_id"], world["source_id"]]
    setup = [("set_member_portfolio_authorization", MEMBER, "authorization"),
             ("bind_member_portfolio_source", "23700cca-193b-5e8c-826d-3c93a28fc4d6", "portfolio")]
    for i, ((action, actor, change), command, audit, event) in enumerate(zip(
            setup, snapshot["commands"], snapshot["audits"], snapshot["events"], strict=True), 1):
        ids.extend([event["id"], audit["correlation"]])
        require(same(command, dict(action=action, actor=actor, version=i, events=[event["id"]],
                                   response=dict(contract_id=cid, version=i + 1, adoption_report_id=None)))
                and same(audit, dict(action=action, actor=actor, outcome="success", correlation=audit["correlation"]))
                and same(event, dict(type="member_portfolio.changed", id=event["id"], version=i,
                                     payload=dict(change=change, contract_id=cid), correlation=audit["correlation"])),
                "wrong member setup transaction")
    require(len(set(ids)) == len(ids) and all(isinstance(x, str) and str(UUID(x)) == x for x in ids),
            "invalid member originals")
    summary = dict(contract_id=cid, customer_id=customer, member_portfolio_ref=ref, version=3, status="active")
    view = dict(**summary, **policy, policy_status="TBD", policy_text=MEMBER_POLICY, authorization=auth,
                authorization_history=[auth], portfolio=source, source_history=[source], entitlement_id=entitlement["id"],
                entitlement_valid_until=entitlement["valid_until"], decisions=[], adoption_reports=[],
                allowed_actions=["set_member_portfolio_authorization"])
    return summary, view, policy


def member_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "member-world.json")
    evidence["member-world.json"] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT, "mixed member world")
    failure = screen_evidence(folder, trace, code, evidence, "member", {"list", "initial", "reload", "denied"})
    if failure:
        return failure
    summary, view, policy = member_originals(world)
    auth, source = view["authorization"], view["portfolio"]
    cid = summary["contract_id"]
    base = "/api/v1/member-portfolio-workspaces"
    detail = base + "/" + cid
    withdrawal = base + "/withdrawable-authorizations"
    owner = dict(actor="member-b", actor_id=MEMBER, method="GET", status=200)
    other = dict(actor="member-a", actor_id=OTHER_MEMBER, method="GET")
    purpose = dict(contract_id=cid, version=3, authorization_version=1, scopes=auth["scopes"])
    fields = {"授權用途": "專屬投組分析", "政策版次": policy["policy_version"], "授權版本": "1",
              "授權 Profile 版本": str(auth["profile_version"]), "最近變更": auth["recorded_at"],
              "Member Portfolio reference": summary["member_portfolio_ref"], "Pantheon Agent reference": source["agent_ref"],
              "會員持倉來源": "會員授權來源・" + source["source_ref"], "投資條件引用": source["investment_condition_ref"],
              "資料時點": source["source_as_of"], "來源收件時間": source["source_received_at"],
              "關聯時間": source["bound_at"], "來源效期": source["source_valid_until"]}
    steps = []
    for phase in ("initial", "reload"):
        steps.extend([
            dict(owner, path=base, etag=None, body=dict(items=[summary], next_cursor=None)),
            dict(owner, path=withdrawal, etag=None, body=dict(items=[purpose], next_cursor=None, **policy)),
            dict(phase=phase, entry=trace["entry"], contract=cid, status="專屬投組可使用",
                 grant=f"契約 {cid} · 授權第 1 版 · 專屬投組分析"),
            dict(owner, path=detail, etag='"3"', body=view),
            dict(phase=phase, heading=f"契約 {cid}", status="專屬投組可使用・工作區版本 3",
                 valid_until=view["entitlement_valid_until"], fields=fields, reporting=False),
        ])
    steps.extend([
        dict(other, path=base, status=200, etag=None, body=dict(items=[], next_cursor=None)),
        dict(other, path=withdrawal, status=200, etag=None, body=dict(items=[], next_cursor=None, **policy)),
        dict(other, path=detail, status=404, code="MEMBER_WORKSPACE_NOT_FOUND", empty="目前沒有可檢視的親帶契約。",
             cleared=True, detail_requests=0),
    ])
    instant = datetime.fromisoformat
    previous = instant(source["bound_at"])
    require(instant(world["entitlement"]["valid_from"]) <= instant(auth["recorded_at"])
            <= instant(source["source_received_at"]) <= previous
            and instant(source["source_as_of"]) <= instant(source["source_received_at"]), "invalid member chronology")
    for check in trace["checks"]:
        require(same(check["steps"], steps), f"invalid member assertions at {check['width']}")
        require(same(check["before"], check["after"]) and same(check["before"], trace["checks"][0]["before"])
                and same([check["write_requests"], check["external_requests"]], [0, 0]), "unexpected member side effect")
        end = instant(check["finished"])
        require(previous <= instant(check["started"]) <= end < min(instant(source["source_valid_until"]),
                                                                  instant(view["entitlement_valid_until"])),
                "expired member evidence")
        previous = end
    return None


CATALOG_REFS = {"legal_entity": "法人", "pool": "Pool", "agent": "Agent", "portfolio": "模型",
                "risk_snapshot": "風險快照", "performance_snapshot": "績效快照"}
CATALOG_OPERATOR = "990b3073-6cc1-577a-8540-852be56e0fc4"
CATALOG_SALES = SALES_ACTOR = "3c4e11d4-71ff-5c5f-be11-d4133354d779"


def catalog_originals(world):
    """Recompute M05's canonical source digest and reconcile the two signed intake receipts."""
    facts = dict(records=2, reviews=0, commands=["ingest_portfolio_catalog_snapshot"] * 2,
                 events=["portfolio.catalog_snapshot_received"] * 2, audits=["catalog.ingest_snapshot"] * 2)
    require(world["unchanged"] is True and same(world["before"], facts) and same(world["after"], facts),
            "catalog business state changed")
    rows, identifiers = [], set()
    for original, (version, name) in zip(world["originals"], ((4, "合成平衡模型"), (7, "合成成長模型")), strict=True):
        source, body = original["source"], original["body"]
        for key in (source["external_event_id"], body["id"]):
            require(isinstance(key, str) and str(UUID(key)) == key and key not in identifiers, "invalid catalog original")
            identifiers.add(key)
        sha = digest(json.dumps(source, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
        refs = {kind: dict(kind=kind, system="pantheon", external_id=f"synthetic-{kind}-{version}",
                           version=f"ref-v{version}") for kind in CATALOG_REFS}
        require(same({kind: source[kind]["source_ref"] for kind in refs}, refs)
                and same(source["external_version"], version)
                and source["pool"]["capital_owner"] == "pantheon_investment_company"
                and source["pool"]["member_assets_included"] is False and source["portfolio"]["portfolio_kind"] == "model"
                and source["portfolio"]["display_name"] == name
                and all(source[k]["external_id"] == refs[k]["external_id"] for k in ("portfolio", "pool", "agent"))
                and same(source["client_description"], dict(version=f"description-v{version + 10}",
                         risk_disclosure_version=f"risk-v{version + 20}", text=f"{name}。會員自行決定是否採納。")),
                "wrong catalog source")
        description = source["client_description"]
        expected = dict(id=body["id"], tenant_id=TENANT, version=1, created_at=body["created_at"],
                        updated_at=body["updated_at"], listing_state="pending_product", integrity_codes=[],
                        published_listing_version=None, reviews=[], allowed_actions=[], snapshot_version=version,
                        source_snapshot_sha256=sha, source_refs=refs, portfolio_name=name,
                        portfolio_ref=source["portfolio"]["external_id"], pool_ref=source["pool"]["external_id"],
                        pool_legal_entity_name=source["legal_entity"]["legal_name"], agent_ref=source["agent"]["external_id"],
                        strategy_category=source["portfolio"]["strategy_category"], market=source["portfolio"]["market"],
                        risk_level=source["risk_snapshot"]["risk_level"], risk_as_of=source["risk_snapshot"]["as_of"],
                        source_occurred_at=datetime.fromisoformat(source["source_occurred_at"]).isoformat(
                            timespec="microseconds").replace("+00:00", "Z"),
                        description_version=description["version"], client_description=description["text"],
                        risk_disclosure_version=description["risk_disclosure_version"],
                        display_rights=source["display_rights"],
                        **{"performance_" + k: source["performance_snapshot"][k] for k in
                           ("as_of", "period_start", "period_end", "return_bps", "verified",
                            "fee_basis", "trade_evidence_ref")})
        require(same(original, dict(source=source, body=expected, status=202, etag='"1"')), "different catalog intake")
        rows.append(dict(body, allowed_actions=["product_verified", "request_changes", "pause"]))
    return rows[::-1]  # list_staff orders these two model identifiers descending.


def catalog_fields(row):
    fields = {"模型": f'{row["portfolio_name"]}（{row["portfolio_ref"]}）', "法人": row["pool_legal_entity_name"],
              "Pool": row["pool_ref"], "Agent": row["agent_ref"], "策略類別": row["strategy_category"],
              "市場": row["market"], "上架狀態": "待產品核對", "目前版本": "v1", "已發布上架版本": "目前未上架",
              "來源快照版本": f'v{row["snapshot_version"]}', "來源快照 SHA-256": row["source_snapshot_sha256"],
              "說明版本": row["description_version"], "風險揭露版本": row["risk_disclosure_version"],
              "風險等級": {"moderate": "中", "high": "高"}[row["risk_level"]]}
    for kind, label in CATALOG_REFS.items():
        ref = row["source_refs"][kind]
        fields[label + "來源引用"] = f'pantheon／{kind}／{ref["external_id"]}／版本 {ref["version"]}'
    return fields


def catalog_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "catalog-world.json")
    evidence["catalog-world.json"] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT, "mixed catalog world")
    failure = screen_evidence(folder, trace, code, evidence, "catalog",
                              {"list", "initial", "switch", "refresh", "reload", "denied"})
    if failure:
        return failure
    rows = catalog_originals(world)
    models = [dict(model=r["portfolio_name"] + " · ".join([r["strategy_category"], r["market"], r["portfolio_ref"]]),
                   versions=f'v{r["snapshot_version"]}／目前未上架') for r in rows]
    base = "/api/v1/catalog/portfolios"
    correlations = set()
    audits = iter(world["audits"])
    instant = datetime.fromisoformat
    previous = max(instant(r["updated_at"]) for r in rows)
    for check in trace["checks"]:
        require(same(check["before"], check["after"]) and same(check["before"], trace["checks"][0]["before"])
                and same([check["write_requests"], check["external_requests"]], [0, 0]), "unexpected catalog effects")
        start = instant(check["started"])
        # Browser timestamps have millisecond precision, M05 records microseconds.
        end = instant(check["finished"]) + timedelta(milliseconds=1)
        require(previous <= start < end, "invalid catalog interval")
        require(isinstance(check["steps"], list) and len(check["steps"]) == 17, "missing catalog assertions")
        steps = iter(check["steps"])

        def take():
            step = next(steps, None)
            require(isinstance(step, dict), "missing catalog assertion")
            return step

        def exchange(actual, path, body, etag=None, denied=False):
            correlation = actual["correlation"]
            require(isinstance(correlation, str) and str(UUID(correlation)) == correlation
                    and correlation not in correlations, "replayed catalog HTTP")
            correlations.add(correlation)
            actor, actor_id = ("sales", CATALOG_SALES) if denied else ("product-operator", CATALOG_OPERATOR)
            require(same(actual, dict(actor=actor, actor_id=actor_id, method="GET", path=path, etag=etag,
                                      status=403 if denied else 200, body=body, correlation=correlation)),
                    "wrong catalog HTTP original")

        for phase, index in (("initial", 0), ("switch", 1), ("refresh", 1), ("reload", 0)):
            if phase != "switch":
                # Keep the server's as_of for each real list GET. A switch uses the prior list.
                listing = take()
                at = listing["body"]["as_of"]
                require(max(start, previous) <= instant(at) < end and instant(at) > previous, "stale catalog list")
                previous = instant(at)
                exchange(listing, base, dict(items=rows, as_of=at, total_estimate=2, next_cursor=None))
                require(same(take(), dict(phase=phase, entry=trace["entry"], models=models,
                                          pressed=["false", "false"], cleared=True)), "stale catalog selection")
            row = rows[index]
            exchange(take(), base + "/" + row["id"], row, '"1"')
            require(same(take(), dict(phase=phase, fields=catalog_fields(row), description=row["client_description"],
                                      pressed=["false", "true"] if index else ["true", "false"])),
                    "wrong catalog display")

        for path, operation in ((base, "list"), (base + "/" + rows[0]["id"], "get")):
            refusal = take()
            cid = refusal["body"]["correlation_id"]
            require(isinstance(cid, str) and str(UUID(cid)) == cid, "invalid catalog problem")
            problem = dict(type="https://problems.example.invalid/catalog/forbidden", title="Forbidden",
                           detail="principal is not allowed to access the portfolio catalogue", code="forbidden",
                           instance="urn:longhao:correlation:" + cid, correlation_id=cid, status=403,
                           retryable=False, field_errors=[], current_version=None)
            exchange(refusal, path, problem, denied=True)
            if operation == "list":
                message = "沒有此型錄工作區權限。 追蹤碼：" + cid
            audit = next(audits, None)
            require(audit and previous <= instant(audit["at"]) < end and same(audit, dict(
                tenant=TENANT, actor=CATALOG_SALES, action=f"catalog.{operation}_portfolio_catalog",
                result="denied", record=None, reason="forbidden", at=audit["at"])), "missing catalog denial audit")
            previous = instant(audit["at"])
        require(same(take(), dict(cleared=True, message=message)) and not list(steps), "catalog not cleared")
        previous = instant(check["finished"])
    require(not list(audits), "unexpected catalog audit")
    return None


def service_digest(exchange):
    return digest(json.dumps(exchange, sort_keys=True, allow_nan=False).encode())


SERVICE_AGENT = "9bcee7e0-5886-55b0-912b-441d98ff7cb9"
SERVICE_BASE = "/api/v1/service-cases"
SERVICE_STAGES = {"review-full", "review-outage", "review-due", "invited", "desk"}
SERVICE_READS = {"queue": "list_service_cases", "detail": "get_service_case",
                 "interactions": "list_case_interactions", "responses": "list_case_responses",
                 "fulfillments": "list_service_fulfillments"}


def service_cases(world):
    facts = dict(commands=dict(create_service_case=15, assign_service_case=13, add_case_interaction=13,
                               resolve_service_case=12, draft_service_response=1, approve_service_response_draft=1,
                               send_service_response=1),
                 cases=15, interactions=13, resolutions=12, dispatches=1, attempts=1, outbox=28)
    require(world["unchanged"] is True and all(same(world[k], facts) for k in ("fixture", "before", "after")),
            "service business effects")
    initial, other = world["cases"]
    source = world["source"]
    ids = [initial["id"], other["id"], *(source[k] for k in ("customer", "contract", "note", "draft", "response"))]
    require(all(isinstance(k, str) and str(UUID(k)) == k for k in ids) and len(set(ids)) == len(ids),
            "mixed service fixture")
    for row, subject, state, version, assignee, contract in (
        (initial, "合成客服受理", "new", 2, None, source["contract"]),
        (other, "帳單與服務期間", "assigned", 3, SERVICE_AGENT, None),
    ):
        expected = dict(tenant_id=TENANT, customer_id=source["customer"], version=version, state=state,
                        subject=subject, assignee_id=assignee, work_queue="support", intake_channel="web",
                        category="billing", priority="normal", linked_contract_id=contract,
                        linked_publication_id=None, linked_refund_id=None)
        require(same({k: row[k] for k in expected}, expected), "wrong service fixture version or identity")
    return initial, other


def service_context(row, held, source):
    """Rebuild what the detail adds to the queue row, and what holds the case open, from the owners' own records."""
    records = source["originals"]
    stamp = lambda at: at and at.replace("+00:00", "Z")
    case, = (r for r in records["cases"] if r["id"] == row["id"])
    waiting = row["id"] == held["id"]
    words, trail = (("請問年費的服務期間從哪一天開始計算？", [("started", "case_opened"), ("assigned", "billing_queue")])
                    if waiting else ("合成客服來源摘要", [("started", "case_opened")]))
    require(case["description"] == words and case["contract_id"] == row["linked_contract_id"]
            and all(case[k] == row[k] for k in ("customer_id", "subject", "category"))
            and not any(case[k] for k in ("payment_id", "publication_id", "delivery_id", "activity_id",
                                          "joined_to_case_id", "original_content_asset_id", "research")),
            "wrong original service case")
    events = sorted((r for r in records["events"] if r["case_id"] == row["id"]), key=lambda r: r["occurred_at"])
    require([(e["action"], e["reason_code"]) for e in events] == trail and not any(
        e[k] for e in events for k in ("target_queue", "restricted", "note", "next_step", "next_step_due_at")),
            "wrong original service events")
    contract, = (r for r in records["contracts"] if r["id"] == source["contract"])
    require(same(contract, dict(id=source["contract"], customer_id=source["customer"], status="effective",
                                terminated_at=None)), "wrong original contract")
    # M14 holds one refund. It was opened for the member's own case and nobody has approved it.
    # The other case has the same customer and contract, but that refund is not its business.
    refund, = records["refunds"]
    require(same(refund, dict(id=refund["id"], case_id=held["id"], customer_id=source["customer"],
                              contract_id=source["contract"], original_payment_id=source["payment"],
                              status="approval_pending")), "wrong original refund")
    related = sorted((r for r in records["cases"] if r["id"] != row["id"] and r["customer_id"] == row["customer_id"]
                      and r["category"] == row["category"]), key=lambda r: r["created_at"], reverse=True)
    require(len(related) == 13 and not any(r["joined_to_case_id"] for r in related), "wrong original related cases")
    context = dict(
        description=words, original_content_asset_id=None, resolutions=[], progress=None, payment=None, delivery=None,
        research=None, activity=None, work_sessions=[],
        events=[dict(action=e["action"], occurred_at=stamp(e["occurred_at"]), actor_id=e["actor_id"], target_queue=None,
                     restricted=False, reason_code=e["reason_code"], note=None, next_step=None, next_step_due_at=None)
                for e in events],
        contract=dict(id=contract["id"], state="effective", ended_at=None) if row["linked_contract_id"] else None,
        refund=dict(id=refund["id"], state="approval_pending") if waiting else None,
        related_cases=[dict(id=r["id"], case_number=r["case_number"], relation="possible_duplicate", subject=r["subject"],
                            state=r["status"], intake_channel=r["intake_channel"], created_at=stamp(r["created_at"]))
                       for r in related])
    return context, "refund_outcome_pending" if waiting else "notice_required"


def taipei_time(at):
    """The words staff read, computed here rather than copied from the page."""
    local = datetime.fromisoformat(at).astimezone(timezone(timedelta(hours=8)))
    part = next(name for hour, name in ((19, "晚上"), (13, "下午"), (12, "中午"), (8, "上午"), (5, "清晨"), (0, "凌晨"))
                if local.hour >= hour)
    return f"{local.year}年{local.month}月{local.day}日 {part}{(local.hour - 1) % 12 + 1}:{local.minute:02}（臺北）"


def service_fields(row, tab, http):
    assignee = row["assignee_id"]
    if tab == "queue":
        return dict(cells=[row["subject"], "網站", "客戶 …" + row["customer_id"][-6:], "帳務", "一般",
                           taipei_time(row["resolution_due_at"]), "承辦 …" + assignee[-6:] if assignee else "未指派", "待受理"])
    version = f'案件版本 v{row["version"]}'
    contract = row["linked_contract_id"]
    state = "已指派" if assignee else "新受理"
    if tab == "work":
        header = [row["subject"], "行政客服與申訴・" + state,
                  f'承辦人 {assignee or "未指派"}・首次回應期限 {taipei_time(row["first_response_due_at"])}']
        if contract:
            header.append("關聯契約 " + contract)
        return dict(header=header, version=version)
    notes = ["尚無互動紀錄。"]
    responses = ["尚無回覆流程紀錄。"]
    if contract:
        note, = http["interactions"]["body"]["items"]
        notes = [f'網站 · 內部筆記 · {taipei_time(note["occurred_at"])}', "內部筆記：核對合成契約期間"]
    else:
        draft, approval, dispatch = http["responses"]["body"]["items"]
        responses = [taipei_time(draft["occurred_at"]) + " · 回覆草稿", "狀態：已起草，待覆核",
                     taipei_time(approval["occurred_at"]) + " · 草稿核定", "核准 · 人工覆核",
                     taipei_time(dispatch["occurred_at"]) + " · 電子郵件回覆", "送達狀態：通路已接受"]
    return dict(header=[row["subject"], f'{row["id"]} · {state} · 優先 一般'], version=version,
                refs=["契約：" + (contract or "（未揭露或未連結）"), "研究引用：（未揭露或未連結）",
                      "退款：（尚未由 M14 確認）"], notes=notes, responses=responses,
                close_disabled=True, reopen_disabled=True)


def service_timeline(row, source, http):
    notes = http["interactions"]["body"]["items"]
    responses = http["responses"]["body"]["items"]
    if row["linked_contract_id"]:
        note, = notes
        require(not responses and note["case_id"] == row["id"] and note["id"] == source["note"]
                and note["tenant_id"] == TENANT and note["recorded_by"] == SERVICE_AGENT
                and note["channel"] == "web" and note["direction"] == "internal"
                and note["summary"] == "核對合成契約期間", "mixed service interaction")
    else:
        draft, approval, dispatch = responses
        require(not notes and [i["record_type"] for i in responses] == ["draft", "approval", "response"]
                and all(i["id"] == i[i["record_type"]]["id"] and i[i["record_type"]]["tenant_id"] == TENANT
                        for i in responses), "mixed service workflow")
        d, a, r = draft["draft"], approval["approval"], dispatch["response"]
        require(d["case_id"] == r["case_id"] == row["id"] and d["state"] == "drafted"
                and d["id"] == a["draft_id"] == r["draft_id"] == source["draft"]
                and r["id"] == source["response"] and a["id"] == r["approval_id"]
                and a["decision"] == "approve" and a["approval_mode"] == "human_reviewed"
                and r["state"] == "accepted" and r["channel"] == "email"
                and r["sent_at"] is None and r["delivered_at"] is None, "mixed service response")


# One 1440x900 walk through S14.1 to S14.3. Each row is what a person must see at that moment: image, stage, actor,
# case, words shown, words that must not appear, buttons that must be off. Written from S14_1/2/3.txt and UC_14.txt.
SERVICE_FLOW = (
    ("schedule-full", "review-full", "service-agent", None, ["顧問已無可約時段", "原承諾仍保留", "容量已滿"], [], ["安排服務"]),
    ("schedule-outage", "review-outage", "service-agent", None, ["到期義務清單未完整載入", "實際到期件數未知"],
     ["目前沒有待安排的到期義務"], []),
    ("schedule-denied", "review-due", "sales", None, ["目前無權查看履約日程"], ["契約年度回顧", "共0筆"], []),
    ("schedule-empty", "desk", "service-agent", None, ["目前沒有待安排的到期義務", "沒有義務時不另建例行關懷"], ["未完整載入"], []),
    ("schedule-due", "review-due", "service-agent", None,
     ["契約年度回顧・待安排", "（改期不會改寫）", "資格有效", "尚無約定紀錄", "有可約時段"], [], ["安排服務"]),
    ("schedule-unknown", "review-due", "service-agent", None, ["結果未知", "安排服務只能沿用原請求確認結果，不會重複建立"],
     ["已約定"], ["安排服務"]),
    ("schedule-booked", "review-due", "service-agent", None, ["契約年度回顧・已約定", "約定・", "已完成0次"], ["結果未知"],
     ["調整約定時間", "記錄客戶未回覆"]),
    ("schedule-unanswered", "invited", "service-agent", None, ["契約年度回顧・客戶未回覆", "已送達，客戶未回覆・", "已完成0次"], [],
     ["調整約定時間"]),
    ("schedule-moved", "invited", "service-agent", None, ["契約年度回顧・已改期", "原因：客戶改約次日", "（改期不會改寫）"], [],
     ["調整約定時間"]),
    ("case-unknown", "desk", "analyst-signer", "question", ["儲存處理（原案v2）結果尚未確認", "請先重讀原案件"],
     ["作業已記錄。", "約定下一步："], ["儲存處理", "結案"]),
    ("case-progress", "desk", "analyst-signer", "question",
     ["作業已記錄。", "約定下一步：回覆風險假設", "原始問題（不可改寫）", "研究報告・有效"], ["結果尚未確認"], ["結案"]),
    ("case-load-failed", "desk", "service-agent", "handed", ["原案未完整載入，無法確認原問題與前次承諾"],
     ["Failedtofetch", "案件版本", "合成登入問題"], []),
    ("case-waiting", "desk", "service-agent", "handed",
     ["交接佇列資訊", "轉交至資訊・理由查登入服務商紀錄", "仍待技術結果，請資訊人員確認原修復任務"], [], ["結案"]),
    ("case-conflict", "desk", "service-agent", "handed",
     ["案件已更新，請核對新版本後再送出。", "約定下一步：等待修復證據"], ["不應覆寫", "作業已記錄。"], ["結案"]),
    ("case-withdrawn", "desk", "service-agent", "withdrawn",
     ["研究已撤回，不能用於新的回覆", "撤回原因來源資料錯誤", "原引用會保留"], [], ["結案"]),
    ("case-restricted", "desk", "service-agent", "restricted", ["此事項由專責人員處理中", "交接佇列專責處理中", "轉交・專責處理中"],
     ["synthetic_sensitive_reason", "合成受限事證", "交接佇列獨立法遵", "轉交至"], ["結案"]),
    ("close-refund", "desk", "compliance-reviewer", "refund", ["退款結果待查，財會查原筆", "仍待退款結果，請財會核對並連結原退款"],
     ["已確認退款"], ["結案"]),
    ("close-time", "desk", "service-agent", "done", ["（來源紀錄）", "與來源不同的理由", "尚無履約紀錄"], [], ["結案"]),
    ("time-corrected", "desk", "service-agent", "done",
     ["15分鐘", "已由校正後紀錄取代，不計入成本", "來源紀錄18分鐘・校正理由：扣除等待轉接三分鐘", "14分鐘",
      "來源紀錄18分鐘・校正理由：再扣除誤計一分鐘", "校正工時"], ["尚無履約紀錄", "結果尚未確認"], ["結案"]),
    ("close-ready", "desk", "service-agent", "done",
     ["14分鐘", "來源紀錄18分鐘・校正理由：再扣除誤計一分鐘", "本輪通知・已送達", "（臺北）・滿意度未知"], ["本案已結案"], ["結案", "重開案件"]),
    ("close-unknown", "desk", "service-agent", "done", ["結果未知", "→目前v5（已結案）", "新版已不提供原操作"], ["沿用原請求重試"], ["結案"]),
    ("closed", "desk", "service-agent", "done", ["本案已結案。", "各次處置結果", "已說明原問題與限制"], ["結果未知"], ["結案", "重開案件"]),
    ("reopened", "desk", "service-agent", "done",
     ["行政客服與申訴・已重開", "重開・理由同一問題再次發生", "帳單期間再次顯示錯誤", "結案・理由已提供服務", "已說明原問題與限制"],
     ["本案已結案。", "same_problem_recurred", "service_provided"], ["結案"]),
    ("close-silent", "desk", "service-agent", "silent", ["本案已結案。", "結案・理由已送達，客戶無回覆（滿意度未知）"], ["customer_no_response"], ["結案"]),
    ("cost-estimated", "desk", "service-supervisor", "served",
     ["暫估成本1160TWD（費用未結，非實際成本）", "預算900", "實際未結"],
     # The analyst did this work. Someone else reading it is never offered a correction.
     ["實際成本1160", "校正工時"], []),
    ("activity", "desk", "service-agent", None, ["已出席・不同意・依現場簽到", "僅保存履約成果，不派銷售案"], ["受理活動後聯絡"], []),
    ("activity-intake", "desk", "service-agent", None, ["已出席・同意後續聯絡・已核對簽到及聯絡意願", "受理活動後聯絡", "建立案件"], [], []),
    ("activity-created", "desk", "service-agent", "follow", ["交流會後續需求", "已同意的活動後聯絡", "會員要求聯絡說明服務內容"], [], []),
)
# The whole path of each command. "source" is the stored work entry that a correction replaces.
SERVICE_PATHS = dict(
    update_annual_review=SERVICE_BASE + "/{id}/annual-review",
    save_case_progress=SERVICE_BASE + "/{id}/progress",
    record_service_fulfillment=SERVICE_BASE + "/{id}/fulfillments",
    correct_fulfillment_time=SERVICE_BASE + "/{id}/fulfillments/{source}/corrections",
    resolve_service_case=SERVICE_BASE + "/{id}/resolution",
    reopen_service_case=SERVICE_BASE + "/{id}/reopen",
    create_service_case=SERVICE_BASE,
    record_activity_attendance="/api/v1/service-activities/{id}/attendance",
)
# Every write the server received: stage, actor, operation, target, version it was based on, status, replay of the row before it.
SERVICE_WRITES = (
    ("review-due", "service-agent", "update_annual_review", "review", 2, 200, False),
    ("review-due", "service-agent", "update_annual_review", "review", 2, 200, True),
    ("invited", "service-agent", "update_annual_review", "invited", 4, 200, False),
    ("invited", "service-agent", "update_annual_review", "invited", 5, 200, False),
    ("desk", "analyst-signer", "save_case_progress", "question", 2, 200, False),
    ("desk", "service-agent", "save_case_progress", "handed", 2, 200, False),
    ("desk", "service-agent", "save_case_progress", "handed", 2, 412, False),
    ("desk", "service-agent", "record_service_fulfillment", "done", 2, 201, False),
    ("desk", "service-agent", "correct_fulfillment_time", "done", 3, 201, False),
    ("desk", "service-agent", "resolve_service_case", "done", 4, 200, False),
    ("desk", "service-agent", "reopen_service_case", "done", 5, 200, False),
    ("desk", "service-agent", "resolve_service_case", "silent", 2, 200, False),
    ("desk", "service-agent", "record_activity_attendance", "activity", 1, 200, False),
    ("desk", "service-agent", "record_activity_attendance", "willing", 1, 200, False),
    ("desk", "service-agent", "create_service_case", "follow", None, 201, False),
)
SERVICE_FAULTS = [["lost", "POST", "/annual-review"], ["dropped", "POST", "/progress"],
                  ["dropped", "GET", "/interactions?limit=25"], ["lost", "POST", "/resolution"]]


def service_outcomes():
    """What M13, M10 and M14 must have stored afterwards. Untouched cases stay exactly as seeded."""
    def case(state, progress=(), resolutions=(), minutes=(), **extra):
        return dict(state=state, progress=list(progress), resolutions=list(resolutions), minutes=list(minutes), **extra)

    def review(status, *steps):
        return dict(cases=1, status=status, due_kept=True, steps=list(map(list, steps)), fulfillments=0, sales_unchanged=True)

    return dict(
        reviews=dict(review=review("scheduled", ("scheduled", None)),
                     invited=review("rescheduled", ("scheduled", None), ("no_response", None), ("rescheduled", "客戶改約次日"))),
        cases=dict(question=case("assigned", ["回覆風險假設"]), handed=case("waiting_internal", ["等待修復證據"]),
                   restricted=case("waiting_internal"), withdrawn=case("new"),
                   refund=case("assigned", refund="reconciliation_required"),
                   done=case("reopened", resolutions=["service_provided"], minutes=[[15, 18, "扣除等待轉接三分鐘"], [14, 18, "再扣除誤計一分鐘"]]),
                   silent=case("resolved", resolutions=["customer_no_response"]),
                   follow=dict(state="new", origin="consented_event_followup", attendance="attended",
                               agreement="granted", customer_matches=True, consent_matches=True),
                   activity=dict(attendance="attended", follow_up="declined", revisions=1, sales_unchanged=True)))


def service_flow(folder, trace, world, evidence):
    require(isinstance(trace, dict) and isinstance(world, dict), "missing service flow")
    if trace["result"] == "FAIL":
        require(trace["stage"] and trace["failure"] in ("timeout", "interaction"), "invalid service flow failure")
        return f'1440 flow {trace["stage"]} {trace["failure"]}'
    start, end = (datetime.fromisoformat(trace[k]) for k in ("started", "finished"))
    require(set(trace) == {"width", "height", "started", "finished", "shots", "faults", "confirms", "external_requests", "result"}
            and same([trace["width"], trace["height"], trace["external_requests"], trace["result"]], [1440, 900, 0, "PASS"])
            and start.utcoffset() is not None and end.utcoffset() is not None and start < end, "invalid service flow")
    # Two confirmations: the first booking and the move. The repeated request must not ask again.
    require(same(trace["faults"], SERVICE_FAULTS) and same(trace["confirms"], 2), "missing service interruption or confirmation")
    ids = world["ids"]
    require([shot["name"] for shot in trace["shots"]] == [row[0] for row in SERVICE_FLOW], "missing service flow screen")
    images = set()
    for shot, (name, stage, actor, case, shown, hidden, off) in zip(trace["shots"], SERVICE_FLOW, strict=True):
        require(set(shot) == {"name", "text", "enabled", "disabled", "entry", "actor", "covered", "overflow", "image"}, f"invalid {name} screen")
        route = "/support" + ("/" + ids["desk"][case] if case else "")
        require(shot["actor"] == actor and shot["entry"] == f"/admin/?as={actor}#{route}", f"wrong {name} entry")
        require(all(words in shot["text"] for words in shown) and not any(words in shot["text"] for words in hidden),
                f"wrong {name} words")
        require(set(off) <= set(shot["disabled"]) and not set(off) & set(shot["enabled"]), f"wrong {name} controls")
        require(same(shot["overflow"], 0), f"{name} is wider than the window")
        require(same(shot["covered"], []), f"{name} covers a neighbouring field")
        path = f"service-{name}-1440.png"
        evidence[path] = screenshot(folder, path, 1440)
        require(shot["image"] == evidence[path] and evidence[path] not in images, f"wrong {name} screenshot")
        images.add(evidence[path])
    # The two stored work entries of the corrected case, in order: its own ID and the entry it replaces.
    records = world.get("time_records")
    require(isinstance(records, list) and len(records) == 2 and all(isinstance(row, list) and len(row) == 2 for row in records),
            "wrong service time records")
    (source, replaces), (entry, corrected) = records
    require(all(isinstance(key, str) and str(UUID(key)) == key for key in (source, entry))
            and source != entry and replaces is None and corrected == source, "wrong service time records")
    keys = {}
    require(len(world["http"]) == len(SERVICE_WRITES), "wrong service flow writes")
    conflicting, refused = world["http"][5:7]
    require(conflicting["etag"] == refused["etag"], "wrong service flow conflict")
    earliest = start
    for i, (row, (stage, actor, operation, target, version, status, replayed)) in enumerate(zip(world["http"], SERVICE_WRITES)):
        case = ids["desk" if stage == "desk" else target]["case" if stage != "desk" else target]
        at = datetime.fromisoformat(row["at"])
        require([row[k] for k in ("stage", "actor", "method", "operation", "status")] == [stage, actor, "POST", operation, status]
                and row["replayed"] is replayed and row["path"] == SERVICE_PATHS[operation].format(id=case, source=source)
                and row["key"] and row["etag"] == (None if version is None else f'"{version}"')
                and at.utcoffset() is not None and earliest <= at <= end, "wrong service flow write")
        earliest = at
        previous = world["http"][i - 1]
        require(row["key"] not in keys if not replayed else keys.get(row["key"]) == i - 1
                and all(row[k] == previous[k] for k in ("path", "etag", "actor")), "wrong service flow replay")
        keys[row["key"]] = i
    require(same({k: world[k] for k in ("reviews", "cases")}, service_outcomes()), "wrong service flow outcome")
    return None


def service_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "service-world.json")
    evidence["service-world.json"] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT, "mixed service world")
    walk = trace.get("flow")
    interrupted = isinstance(walk, dict) and walk["result"] == "FAIL"
    require(not interrupted or code == 1, "browser exit mismatch")
    reads_failed = any(check["result"] == "FAIL" for check in trace["checks"])
    failure = screen_evidence(folder, {k: v for k, v in trace.items() if k != "flow"},
                              code if reads_failed or not interrupted else 0, evidence, "service",
                              {"queue", "initial", "switch", "reload", "denied"})
    if failure:
        return failure
    initial, other = service_cases(world)
    contexts = {row["id"]: service_context(row, other, world["source"]) for row in (initial, other)}
    # The outer HTTP middleware sets its own correlation header. M13's
    # problem ID is independent. Match each App response to the server copy.
    originals = iter(world["http"])
    seen = set()
    audits = []
    pages = {}
    previous = max(datetime.fromisoformat(r["updated_at"]) for r in (initial, other))
    for check in trace["checks"]:
        require(same(check["before"], check["after"]) and same(check["before"], trace["checks"][0]["before"])
                and same([check["write_requests"], check["external_requests"]], [0, 0]), "unexpected service effects")
        start = datetime.fromisoformat(check["started"])
        end = datetime.fromisoformat(check["finished"])
        require(previous <= start < end, "invalid service interval")
        previous = end
        require(isinstance(check["steps"], list), "missing service steps")
        steps = iter(check["steps"])

        def visit(phase, tab, row, refusal=None):
            step = next(steps, None)
            require(isinstance(step, dict) and step["phase"] == phase, "missing service assertion")
            http = step["http"]
            route = trace["entry"]
            if tab == "queue":
                paths = {"queue": SERVICE_BASE + "?limit=25&queue=support"}
            else:
                route += "/" + row["id"]
                base = SERVICE_BASE + "/" + row["id"]
                limit = 25 if tab == "work" else 50
                paths = dict(detail=base, interactions=f"{base}/interactions?limit={limit}",
                             responses=f"{base}/responses?limit={limit}")
                if tab == "work":
                    paths["fulfillments"] = base + "/fulfillments?limit=25"
            require(isinstance(http, dict) and http.keys() == paths.keys(), "missing service HTTP")
            # One concurrent group per user action. Completion order within the group is immaterial.
            batch = {}
            for _ in paths:
                original = next(originals, None)
                require(isinstance(original, dict), "missing service original")
                at = datetime.fromisoformat(original["at"])
                require(start <= at < end + timedelta(milliseconds=1), "stale service original")
                batch[original["correlation"]] = original
            for name, path in paths.items():
                item = http[name]
                cid = item["correlation"]
                require(isinstance(cid, str) and str(UUID(cid)) == cid and cid not in seen and cid in batch
                        and batch[cid]["sha256"] == service_digest(item), "replayed or altered service HTTP")
                seen.add(cid)
                detail = not refusal and name == "detail"
                actor, actor_id = ("sales", SALES_ACTOR) if refusal else ("service-agent", SERVICE_AGENT)
                body = item["body"]
                expected = dict(actor=actor, actor_id=actor_id, method="GET", path=path, body=body,
                                status=403 if refusal else 200, correlation=cid,
                                etag=f'"{row["version"]}"' if detail else None, block=contexts[row["id"]][1] if detail else None)
                require(same(item, expected), "wrong service HTTP identity, route or ETag")
                if refusal:
                    problem = body["correlation_id"]
                    require(isinstance(problem, str) and str(UUID(problem)) == problem and problem not in seen
                            and same(body, dict(type="https://problems.example.invalid/m13/forbidden", title="Forbidden",
                                                status=403, code="forbidden", retryable=False, field_errors=[],
                                                current_version=None, detail="actor cannot read this service workspace",
                                                correlation_id=problem, instance="urn:longhao:correlation:" + problem)),
                            "invalid service denial")
                    seen.add(problem)
                    continue
                audits.append(dict(actor=SERVICE_AGENT, tenant=TENANT, action="m13." + SERVICE_READS[name],
                                   case=None if tab == "queue" else row["id"], result="succeeded",
                                   version=None if tab == "queue" else row["version"]))
                if detail:
                    require("context" not in row and same(body, dict(row, context=contexts[row["id"]][0])),
                            "service detail differs from the originals")
                    continue
                items = body["items"]
                at = datetime.fromisoformat(body["as_of"])
                require(isinstance(items, list) and start <= at <= datetime.fromisoformat(batch[cid]["at"])
                        and same(body, dict(items=items, next_cursor=None, total_estimate=len(items), as_of=body["as_of"])),
                        "invalid service page")
                key = (name, None if name == "queue" else row["id"])
                require(same(pages.setdefault(key, items), items), "changed service timeline or queue")
                if name == "queue":
                    require(len(items) == len({r["id"] for r in items}) == world["fixture"]["cases"]
                            and all(any(same(r, case) for r in items) for case in (initial, other)),
                            "mixed service queue")
                if name == "fulfillments":
                    require(not items, "unexpected service fulfillment")
            if not refusal and tab != "queue":
                service_timeline(row, world["source"], http)
            fields = dict(cleared=True, message=refusal) if refusal else service_fields(row, tab, http)
            require(same(step, dict(phase=phase, entry=route, http=http, **fields)), "wrong service display")

        for phase, row in (("initial", initial), ("switch", other), ("reload", other)):
            if phase != "reload":
                visit("queue-" + phase, "queue", row)
            visit("work-" + phase, "work", row)
            visit(phase, "history", row)
        visit("denied-work", "work", other, "目前身分無權查看此案件，或案件不存在。")
        visit("denied", "history", other, "此案件不存在或尚未完成身份驗證，無法顯示契約／付款細節。")
        visit("denied-queue", "queue", None, "此佇列不在你的授權範圍。")
        require(not list(steps), "unexpected service assertion")
    require(not list(originals) and sorted(map(service_digest, audits)) == sorted(map(service_digest, world["audits"])),
            "unexpected service HTTP or read audits")
    return service_flow(folder, walk, world.get("flow"), evidence)


PEOPLE_BASE = "/api/v1/people/staff"
PEOPLE_HR = "2788005c-13d7-5767-b345-feea8b248ab1"
PEOPLE_SIGNER = "0fac437b-eb5f-59aa-9d16-a77b3dc73c55"
PEOPLE_PHASES = ("initial", "switch", "reload", "reselect", "denied")


def people_view(directory, detail, phase):
    """Reconstruct StaffDetail and the selected option independently of the DOM trace."""
    def local(value):
        if value is None:
            return "—"
        at = datetime.fromisoformat(value).astimezone(timezone(timedelta(hours=8)))
        period = "上午" if at.hour < 12 else "下午"
        return f"{at.year}/{at.month}/{at.day}{period}{at.hour % 12 or 12}:{at.minute:02}:{at.second:02}"

    staff, history, policy = detail["staff"], detail["history"], directory["policy"]
    header = [staff["name"] + "・在職", f'人員ID{staff["staff_id"]}・版本{staff["revision"]}',
              f'有效職務{"、".join(staff["roles"]) or "—"}・複核期限{local(staff["review_due_at"])}']
    if not history:
        header.append("目前沒有已記錄的異動。")
    labels = {"qualification": "資格登錄", "training": "訓練紀錄", "review": "職權定期複核"}
    summaries = [f'{labels[r["kind"]]}・已核准・{local(r["proposed_at"])}' for r in reversed(history)]
    expanded = []
    if history:
        row = history[0 if phase == "switch" else 2]
        expanded = [f'異動編號{row["id"]}・預定生效{local(row["effective_at"])}',
                    f'提出人{row["maker_id"]}・證據{row["evidence_id"]}・{row["reason"]}',
                    f'核決人{row["checker_id"]}・{local(row["decided_at"])}・{row["decision_reason"]}']
        if phase == "switch":
            expanded.extend(["憑證", row["details"]["credential_id"], "有效期限", row["details"]["valid_until"]])
        else:
            expanded.extend(["下次複核", row["details"]["review_due_at"]])
    return dict(policy=f'公司制度{policy["status"]}・合成規則{policy["version"]}。',
                pending=policy["pending_company_decisions"] if phase in ("reload", "reselect") else [],
                options=[[r["staff_id"], r["name"] + "（在職）"] for r in directory["items"]],
                selected=staff["staff_id"], header=header, summaries=summaries, expanded=expanded, forms=0)


def people_originals(world, directory):
    before = world["before"]
    require(set(before) == {"people_commands", "platform_commands", "projection", "outbox"}
            and all(type(before[key]) is int and before[key] >= 0
                    for key in ("people_commands", "platform_commands", "outbox"))
            and before["people_commands"] == 6 and re.fullmatch("[0-9a-f]{64}", before["projection"])
            and same(before, world["after"]) and same(world["writes"], 0), "People command or projection changed")
    policy, rows, history = directory["policy"], directory["items"], world["history"]
    require(isinstance(rows, list) and isinstance(history, list)
            and policy["status"] == "TBD" and policy["mode"] == "synthetic"
            and policy["version"] == "ux4-people-synthetic-v1" and policy["pending_company_decisions"]
            and [r["staff_id"] for r in rows] == world["directory"] == sorted(set(world["directory"]))
            and all(r["employment"] == "active" for r in rows)
            and {PEOPLE_HR, PEOPLE_SIGNER} <= set(world["directory"]), "invalid People directory")
    first = rows[0]
    signer = next(r for r in rows if r["staff_id"] == PEOPLE_SIGNER)
    require(same(first, dict(staff_id="0b292c70-89e6-50dc-8eb8-42f63f2a0bc9", name="客戶作業員", employment="active",
                             roles=["cms_operator"], revision=1, qualification_required=False, review_due_at=None))
            and same(signer, dict(staff_id=PEOPLE_SIGNER, name="簽章分析師", employment="active",
                                  roles=["analyst", "analyst_signer"], revision=7, qualification_required=True,
                                  review_due_at=signer["review_due_at"])), "wrong People subjects")
    require([r["kind"] for r in history] == ["qualification", "training", "review"]
            and len({r["id"] for r in history}) == len({r["evidence_id"] for r in history}) == 3
            and all(r["staff_id"] == PEOPLE_SIGNER and r["state"] == "approved" and same(r["revision"], 2)
                    and r["policy_version"] == policy["version"] and r["checker_id"] == PEOPLE_HR
                    and r["maker_id"] == "f2ef80ac-9cfb-5d42-b712-cab0668c6d2f"
                    and datetime.fromisoformat(r["effective_at"]) <= datetime.fromisoformat(r["proposed_at"])
                    <= datetime.fromisoformat(r["decided_at"]) for r in history), "invalid People approvals")
    qualification, training, review = (r["details"] for r in history)
    require(isinstance(qualification["credential_id"], str) and str(UUID(qualification["credential_id"])) == qualification["credential_id"]
            and training["course_code"] == "analyst_report"
            and qualification["valid_until"] == training["valid_until"] == review["review_due_at"]
            == signer["review_due_at"], "mixed People eligibility")
    return first, signer


def people_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "people-world.json")
    evidence["people-world.json"] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT, "mixed People world")
    failure = screen_evidence(folder, trace, code, evidence, "people", set(PEOPLE_PHASES))
    if failure:
        return failure
    require(all(isinstance(c["steps"], list) and len(c["steps"]) == len(PEOPLE_PHASES)
                and all(isinstance(step, dict) and isinstance(step.get("http"), dict) for step in c["steps"])
                for c in trace["checks"]), "missing People observations")
    directory = trace["checks"][0]["steps"][0]["http"]["list"]["body"]
    first, signer = people_originals(world, directory)
    originals = iter(world["http"])
    refusals = []
    seen = set()
    previous = max(datetime.fromisoformat(r["decided_at"]) for r in world["history"])
    for check in trace["checks"]:
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        require(previous <= start < end < datetime.fromisoformat(signer["review_due_at"])
                and same(check["before"], check["after"]) and same(check["before"], trace["checks"][0]["before"])
                and same([check["write_requests"], check["external_requests"]], [0, 0]), "invalid People interval")
        previous = end
        last = start
        for phase, step in zip(PEOPLE_PHASES, check["steps"], strict=True):
            load = phase in ("initial", "reload")
            denied = phase == "denied"
            row = first if load else signer
            http = step["http"]
            requests = ("list", "detail") if load or denied else ("detail",)
            require(http.keys() == set(requests), "missing People GET")
            expected = dict(phase=phase, entry=trace["entry"], http=http)
            for name in requests:
                item = http[name]
                cid = item["correlation"]
                original = next(originals, None)
                require(isinstance(original, dict) and isinstance(cid, str) and str(UUID(cid)) == cid and cid not in seen
                        and original["correlation"] == cid and original["sha256"] == canonical(item),
                        "replayed or altered People response")
                seen.add(cid)
                at = datetime.fromisoformat(original["at"])
                require(last <= at < end + timedelta(milliseconds=1), "stale People response")
                last = at
                path = PEOPLE_BASE + ("/" + row["staff_id"] if name == "detail" else "")
                etag = None
                if denied:
                    body = dict(type="https://example.invalid/problems/people_staff_required", title="PEOPLE_STAFF_REQUIRED",
                                status=403, code="PEOPLE_STAFF_REQUIRED", retryable=False, correlation_id=cid,
                                detail="此工作區只供有效人員使用。")
                    refusals.append(dict(operation="list_people_staff" if name == "list" else "get_people_staff",
                                         actor=OTHER_MEMBER, correlation=cid, code=body["code"]))
                elif name == "list":
                    body = directory
                else:
                    etag = f'"{row["revision"]}"'
                    body = dict(staff=row, history=[] if load else world["history"], policy=directory["policy"],
                                allowed_changes=[], can_review=True, effective_access=[])
                require(same(item, dict(actor="member-a" if denied else "hr-supervisor",
                                        actor_id=OTHER_MEMBER if denied else PEOPLE_HR, path=path, method="GET",
                                        correlation=cid, status=403 if denied else 200, etag=etag, body=body)),
                        "wrong People actor, version or response")
            if denied:
                expected.update(cleared=True, message="請洽授權人員接手。參考代碼：" + http["list"]["correlation"])
            else:
                if load:
                    expected.update(navigation="navigate" if phase == "initial" else "reload")
                expected.update(view=people_view(directory, http["detail"]["body"], phase))
            require(same(step, expected), "wrong People selection or display")
    # These GETs return correlated HTTP problems. They do not enter the
    # platform command bus, so a new command-denial audit is unexpected too.
    require(same(refusals, world["denied_reads"]), "missing or mixed People refusal")
    require(not list(originals) and world["audits"] == [], "unexpected People HTTP or command audit")
    return None


DELIVERY_PHASES = ("publication", "deliveries", "receipt", "denied", "failed", "retry")
PUBLICATIONS = "/api/v1/publications"
DELIVERIES = "/api/v1/deliveries?limit=50"


def delivery_view(phase, pub, row, problem=None):
    """Derive the six screen observations from the pinned repository records."""
    def local(value):
        at = datetime.fromisoformat(value).astimezone(timezone(timedelta(hours=8)))
        period = "上午" if at.hour < 12 else "下午"
        return f"{at.year}/{at.month}/{at.day}{period}{at.hour % 12 or 12}:{at.minute:02}:{at.second:02}GMT+8"

    if phase == "publication":
        audience = pub["audience"]
        return dict(id=pub["id"], status=["已發布"], audience=["符合1人·停止0"], disabled=[False, True, True],
                    snapshot=[f'發布版本{pub["version"]}', f'報告版本{pub["report_version_id"]}',
                              f'簽署{pub["signature_id"]}', f'快照{pub["audience_snapshot_id"]}',
                              f'{audience["rule_version"]}·{audience["snapshot_sha256"]}'])
    if phase == "denied":
        return dict(records=0, alert=["此區內容需要授權角色", "請洽授權人員接手。參考代碼：" + problem])
    if phase == "failed":
        return dict(records=0, alert=["交付清單載入失敗", "此區資料無法取得。參考代碼：ui_unexpected_error（unknown）", "重新載入"])

    customer = row["customer_id"]
    delivery = f'交付{row["id"]}·v{row["version"]}'
    view = dict(context=["發布" + pub["id"], "共1筆·未知0·失敗0·停止0·受理1·送出0·已送達1·已讀回執0"],
                filter=customer[:8] if phase == "retry" else "",
                table=[pub["id"] + delivery, customer[:8] + "…" + customer[-4:], row["channel"], "已送達",
                       local(row["accepted_at"]), "未提供", local(row["delivered_at"]), "未提供",
                       row["provider_message_ref"], "—", "查看原始回執與對帳"],
                selected="false", header=[], receipts=[], actions=[], reasons=0)
    if phase == "receipt":
        event = row["receipts"][0]
        view.update(selected="true", actions=[["查詢供應商並對帳", True]], header=[
            "逐會員交付與原始證據", f'會員{customer}·{row["channel"]}', f'發布{pub["id"]}·報告版本{pub["report_version_id"]}',
            delivery + "·內容SHA-256" + row["content_sha256"],
            f'權益{row["entitlement_id"]}·快照版本{row["entitlement_version"]}・權益判定{row["last_entitlement_decision_id"]}',
            f'已送達·嘗試紀錄1次（含查詢）・供應商識別碼{row["provider_message_ref"]}·更新{local(row["updated_at"])}',
        ], receipts=[
            "delivered·已套用", f'發生{local(event["occurred_at"])}·收件{local(event["received_at"])}',
            f'回執{event["id"]}·事件{event["event_id"]}', f'原始資產{event["asset_id"]}·SHA-256{event["sha256"]}',
        ])
    return view


def delivery_originals(world):
    before = world["before"]
    require(world["unchanged"] is True and same(world["writes"], 0) and same(before, world["after"])
            and same(before, dict(M08=dict(commands=2, outbox=1), M09=dict(commands=2, outbox=3),
                                  platform=before["platform"]))
            and set(before["platform"]) == {"commands", "outbox"}
            and all(type(v) is int and v >= 0 for v in before["platform"].values()), "unexpected delivery effects")
    pub, row = world["publication"], world["delivery"]
    require(pub["tenant_id"] == row["tenant_id"] == TENANT and row["publication_id"] == pub["id"]
            and pub["state"] == "published" and pub["audience"]["kind"] == "research"
            and pub["audience"]["rule_version"] == "subscription:v1"
            and same([pub["version"], pub["recipient_count"], pub["audience"]["stopped"], pub["allowed_actions"]],
                     [1, 1, 0, []]), "wrong publication version or audience")
    require(same([row[k] for k in ("version", "state", "channel", "entitlement_version", "attempt_count",
                                   "sent_at", "read_at", "read_capability", "last_error_code",
                                   "replaces_delivery_id", "allowed_actions")],
                 [3, "delivered", "legendflow", 2, 1, None, None, "supported", None, None, []])
            and row["provider_message_ref"].startswith("synthetic-" + pub["id"] + ":")
            and isinstance(row["receipts"], list) and len(row["receipts"]) == 1, "wrong delivery or missing receipt")
    event = row["receipts"][0]
    ids = [pub["id"], pub["signature_id"], pub["report_version_id"], pub["audience_snapshot_id"],
           row["id"], row["customer_id"], row["entitlement_id"], row["last_entitlement_decision_id"],
           event["id"], event["asset_id"], event["event_id"]]
    require(all(isinstance(v, str) and str(UUID(v)) == v for v in ids) and len(set(ids)) == len(ids)
            and all(re.fullmatch("[a-f0-9]{64}", v) for v in (
                pub["audience"]["snapshot_sha256"], pub["bundle_manifest_sha256"], row["content_sha256"])),
            "invalid delivery identifiers or digests")
    occurred = datetime.fromisoformat(event["occurred_at"])
    payload = dict(event_id=event["event_id"], delivery_id=row["id"], provider_message_ref=row["provider_message_ref"],
                   provider_status="delivered", provider_occurred_at=occurred.isoformat().replace("+00:00", "Z"),
                   provider_receipt_asset_id=event["asset_id"])
    require(event["applied"] is True and event["state"] == "delivered" and event["sha256"] == canonical(payload)
            and event["occurred_at"] == row["delivered_at"] and event["received_at"] == row["updated_at"]
            and datetime.fromisoformat(pub["published_at"]) <= datetime.fromisoformat(row["accepted_at"])
            <= occurred <= datetime.fromisoformat(event["received_at"]), "wrong delivery callback")
    return pub, row


def delivery_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "delivery-world.json")
    evidence["delivery-world.json"] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT, "mixed delivery world")
    failure = screen_evidence(folder, trace, code, evidence, "delivery", set(DELIVERY_PHASES), ("read_requests",))
    if failure:
        return failure
    pub, row = delivery_originals(world)
    route = trace["entry"].split("#")[0] + "#/deliveries?publication=" + pub["id"]
    originals = iter(world["http"])
    seen = set()
    previous = datetime.fromisoformat(row["updated_at"])
    for check in trace["checks"]:
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        require(previous <= start < end < datetime.fromisoformat(pub["valid_until"])
                and same(check["before"], check["after"]) and same(check["before"], trace["checks"][0]["before"])
                and same([check["read_requests"], check["write_requests"], check["external_requests"]], [6, 0, 0]),
                "invalid delivery interval")
        previous = end
        last = start
        require(isinstance(check["steps"], list) and len(check["steps"]) == len(DELIVERY_PHASES),
                "missing delivery steps")
        for step, phase in zip(check["steps"], DELIVERY_PHASES, strict=True):
            require(isinstance(step, dict) and isinstance(step.get("http"), dict), "missing delivery observation")
            item = step["http"]
            denied = phase == "denied"
            path = {"publication": PUBLICATIONS + "?limit=50", "receipt": PUBLICATIONS + "/" + pub["id"]}.get(
                phase, DELIVERIES)
            request = dict(actor="sales" if denied else "service-agent", actor_id=SALES_ACTOR if denied else SERVICE_AGENT,
                           path=path, method="GET")
            expected = dict(phase=phase, http=request, entry=trace["entry"] if phase == "publication" else route,
                            actor_type="human", roles=["sales" if denied else "service_agent"])
            problem = None
            if phase == "failed":
                # Browser abort, no provider or ASGI response to count.
                request.update(transport="aborted")
            else:
                cid = item["correlation"]
                original = next(originals, None)
                require(isinstance(original, dict) and isinstance(cid, str) and str(UUID(cid)) == cid and cid not in seen
                        and original["correlation"] == cid and original["sha256"] == canonical(item),
                        "missing, replayed or altered delivery HTTP")
                seen.add(cid)
                at = datetime.fromisoformat(original["at"])
                require(last <= at < end + timedelta(milliseconds=1), "stale delivery response")
                body = item["body"]
                etag = None
                if denied:
                    # M09 supplies the displayed reference. Platform middleware sets a separate header.
                    problem = body["correlation_id"]
                    require(isinstance(problem, str) and str(UUID(problem)) == problem and problem not in seen,
                            "invalid delivery refusal reference")
                    seen.add(problem)
                    body = dict(type="https://problems.example.invalid/m09/forbidden", title="Forbidden", status=403,
                                detail="actor is not authorized for this operation", instance="urn:longhao:correlation:" + problem,
                                code="forbidden", correlation_id=problem, retryable=False, field_errors=[], current_version=None)
                elif phase == "receipt":
                    body = pub
                    etag = f'"{pub["version"]}"'
                else:
                    require(last <= datetime.fromisoformat(body["as_of"]) <= at, "stale delivery list")
                    body = dict(items=[pub if phase == "publication" else row], next_cursor=None,
                                total_estimate=1, as_of=body["as_of"])
                last = at
                request.update(status=403 if denied else 200, correlation=cid, etag=etag, body=body)
            if phase in ("denied", "failed"):
                expected.update(cleared=True)
            else:
                expected.update(key="Enter")
                if phase == "deliveries":
                    expected.update(traversal="Tab")
            expected.update(view=delivery_view(phase, pub, row, problem))
            require(same(step, expected), "wrong delivery request, identity, version, keyboard or display")

    audit = dict(actor=SERVICE_AGENT, tenant=TENANT, result="succeeded", subject=None, version=None)
    expected = dict(M08=[dict(audit, action="m08.list_publications"),
                         dict(audit, action="m08.get_publication", subject=pub["id"], version=pub["version"])] * len(WIDTHS),
                    M09=[dict(audit, action="list_deliveries")] * (2 * len(WIDTHS)))
    require(not list(originals) and same(world["audits"], expected), "unexpected delivery HTTP or read audits")
    return None


REFUND_PHASES = ("initial", "lookup", "reload", "denied")
FINANCE_OPERATOR = "21d700ea-4060-54df-a142-90a34fbdd373"
FINANCE_CHECKER = "e5c4b37e-e5f5-557f-a546-c1d709ec0c85"


def refund_view(identifier, body):
    """Reconstruct RefundDetails and its StatePanel from the original M14 response."""
    view = dict(heading=["退款 " + identifier], buttons=[["重查進度", False]], forms=0,
                fields=[], links=[], unknown=[], payment=[])
    if "refund" not in body:
        return dict(view, guidance=[f'操作失敗：{body["code"]}：{body["detail"]}（{body["correlation_id"]}）'])
    row, source = body["refund"], body["source"]
    payment = source["original_payment"]
    contract = row["contract_id"]
    view["buttons"].append(["查詢原筆", False])
    return dict(view,
                fields=["外部結果未知，待查原單", "500 TWD ／ 500 TWD",
                        f'{row["prepared_by"]} ／ {row["approved_by"]}', row["original_payment_id"], "— ／ 待確認",
                        body["customer_request_evidence_id"], "、".join(body["approval_evidence_asset_ids"]), "—", "—"],
                unknown=["結果未知", f'原請求 {identifier}・送出 未提供・負責 {row["prepared_by"]}・最後查詢 未提供',
                         "外部是否已發生尚未確定，確認未成立前不可重送。請查核原付款。"],
                links=[["前往作業與事件查原單", "#/operations/jobs"], [contract, "#/contracts/" + contract]],
                payment=[f'{source["payment_id"]} · paid · {payment["amount"]} {payment["currency"]}'],
                guidance=["請先核對原退款結果，無法在此重複送出。"])


def finance_problem(status, correlation, resource="refund"):
    if status == 403:
        code, title, detail = "forbidden", "Forbidden", "actor role is not permitted for this operation"
    else:
        code, title, detail = "resource_not_found", "Resource Not Found", resource + " was not found"
    return dict(type="https://problems.example.invalid/m14/" + code, title=title, detail=detail, status=status,
                instance="urn:longhao:correlation:" + correlation, correlation_id=correlation, code=code,
                retryable=False, field_errors=[], current_version=None)


def refund_originals(world):
    impact = world["impact"]
    row, source = impact["refund"], impact["source"]
    identifier, payment = row["id"], row["original_payment_id"]
    invoice = source["invoice"]
    ids = [identifier, payment, row["customer_id"], row["contract_id"], invoice["id"],
           impact["customer_request_evidence_id"], *impact["approval_evidence_asset_ids"]]
    require(len(ids) == len(set(ids)) == 7 and all(isinstance(i, str) and str(UUID(i)) == i for i in ids)
            and invoice["tenant_id"] == row["tenant_id"] == TENANT
            and invoice["contract_id"] == row["contract_id"] and invoice["customer_id"] == row["customer_id"]
            and source["payment_id"] == payment and source["payment_state"] == "paid"
            and source["original_payment"] == invoice["total_amount"]
            and source["refunded"] == dict(amount="0", currency="TWD")
            and row["prepared_by"] == FINANCE_OPERATOR and row["approved_by"] == FINANCE_CHECKER
            and row["requested_amount"] == row["approved_amount"] == dict(amount="500", currency="TWD")
            and row["state"] == "reconciliation_required" and same(row["version"], 6)
            and row["allowed_actions"] == [] and row["confirmed_at"] is row["provider_refund_ref"] is None
            and impact["journal"] is impact["provider_receipt_asset_id"] is impact["allocation_snapshot_id"] is None
            and impact["policy_status"] == "TBD" and impact["refund_policy_version"] == "synthetic-finance-ux4",
            "invalid original refund, approval or payment")
    before = world["before"]
    counts = {key: before[key] for key in ("commands", "outbox", "refunds", "journals")}
    expected = dict(counts, id=identifier, original_payment_id=payment, version=row["version"], state=row["state"],
                    key_sha256=digest(("ux4-finance-" + identifier).encode()), submit_calls=1, total_submit_calls=1)
    require(all(type(n) is int and n > 0 for n in counts.values())
            and same(before, expected) and same(world["after"], expected) and world["unchanged"] is True
            and same(world["writes"], 0), "refund changed or provider resubmitted")
    return impact


def finance_world(folder, context, evidence, name):
    path = f"{name}-world.json"
    raw = artifact(folder, path)
    evidence[path] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT
            and context["provider_mode"] == "synthetic" and context["persistence_mode"] == "memory",
            f"mixed {name} world")
    return world


def finance_reference(seen, value):
    require(isinstance(value, str) and str(UUID(value)) == value and value not in seen, "stale finance reference")
    seen.add(value)
    return value


def finance_denials(world, attempts, seen, resource):
    require(len(world["denials"]) == len(attempts), "missing finance refusal")
    for item, (status, path) in zip(world["denials"], attempts, strict=True):
        tenant = item["tenant"]
        other = status == 404
        require((isinstance(tenant, str) and tenant != TENANT and str(UUID(tenant)) == tenant) if other else tenant == TENANT,
                "wrong denial tenant")
        expected = dict(tenant=tenant, method="GET", path=path, actor=FINANCE_OPERATOR if other else SALES_ACTOR,
                        roles=["finance_operator" if other else "sales"], status=status, etag=None,
                        correlation=finance_reference(seen, item["correlation"]),
                        body=finance_problem(status, finance_reference(seen, item["body"]["correlation_id"]), resource))
        require(same(item, expected), "unexpected finance data or refusal")


def refund_evidence(folder, context, trace, code, evidence):
    world = finance_world(folder, context, evidence, "refund")
    # A failed interaction still needs the original refund and both submission counts.
    impact = refund_originals(world)
    failure = screen_evidence(folder, trace, code, evidence, "refund", set(REFUND_PHASES), ("read_requests",))
    if failure:
        return failure
    row = impact["refund"]
    identifier = row["id"]
    route = trace["entry"].replace(":id", identifier)
    base = "/api/v1/finance/refunds/" + identifier
    seen = set()

    finance_denials(world, [(403, base + "/impact"), (404, base), (404, base + "/impact")], seen, "refund")

    originals = iter(world["http"])
    last = datetime.fromisoformat(row["updated_at"])
    for check in trace["checks"]:
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        require(last <= start < end and same(check["before"], check["after"])
                and same(check["before"], trace["checks"][0]["before"])
                and same([check["read_requests"], check["write_requests"], check["external_requests"]], [4, 0, 0])
                and isinstance(check["steps"], list) and len(check["steps"]) == len(REFUND_PHASES),
                "wrong refund interval, requests or steps")
        last = start
        for step, phase in zip(check["steps"], REFUND_PHASES, strict=True):
            original = next(originals, None)
            http = step["http"]
            cid = finance_reference(seen, http["correlation"])
            require(original and original["correlation"] == cid and original["sha256"] == canonical(http),
                    "missing or altered refund HTTP")
            at = datetime.fromisoformat(original["at"])
            require(last <= at < end + timedelta(milliseconds=1), "stale refund HTTP")
            last = at
            denied = phase == "denied"
            body = finance_problem(403, finance_reference(seen, http["body"]["correlation_id"])) if denied else impact
            request = dict(actor="sales" if denied else "finance-operator",
                           actor_id=SALES_ACTOR if denied else FINANCE_OPERATOR, method="GET",
                           path=base if denied else base + "/impact", status=403 if denied else 200,
                           etag=None if denied else f'"{row["version"]}"', correlation=cid, body=body)
            expected = dict(phase=phase, http=request, entry=route, actor_type="human",
                            roles=["sales" if denied else "finance_operator"], view=refund_view(identifier, body))
            if phase in ("initial", "reload"):
                expected["navigation"] = "navigate" if phase == "initial" else "reload"
            if phase == "lookup":
                expected["keys"] = ["Tab", "Enter"]
            require(same(step, expected), "wrong refund identity, request, version or display")
        last = end
    audit = dict(actor=FINANCE_OPERATOR, tenant=TENANT, action="m14.get_refund_impact",
                 result="success", subject=identifier)
    require(not list(originals) and same(world["audits"], [audit] * (3 * len(WIDTHS))),
            "unexpected refund HTTP or read audits")
    return None


RECONCILIATION_PHASES = ("list", "source", "linked", "reload", "denied")
RECONCILIATION_BASE = "/api/v1/finance/reconciliation-items"
RECONCILIATION_LIST = RECONCILIATION_BASE + "?limit=30&state=open"


def reconciliation_view(phase, source, problems):
    """Reconstruct UI-28: the open queue, the three-source detail, the empty payment lookup and both denial alerts."""
    def money(value):
        return value["amount"] + " " + value["currency"]

    item = source["item"]
    denied = phase == "denied"
    alerts = [f'操作失敗：{p["code"]}：{p["detail"]}（{p["correlation_id"]}）' for p in problems]
    lookup = ["查詢", False]
    view = dict(heading=["收款對帳差異"], headers=[], rows=[], title=[], fields=[], sha256=[],
                buttons=[["重新整理", False], ["重查原交易", False], lookup],
                inputs=[["", ""], ["", "open"], ["id", ""]], forms=1, records=0, hidden=0, alerts=alerts, deniedText=None)
    if denied:
        view["deniedText"] = (
            "收款與對帳退款案件收入認列月結與匯出支出與應付獎金調整收款對帳差異"
            "差異類型 全部未配對短溢收與費用第三人付款重複結算時差處理狀態 全部待處理查明中已轉其他流程已結案重新整理"
            + "".join(alerts) + "重查原交易原付款 ID查詢")
        return view
    difference = money(item["difference_amount"])
    view.update(headers=["差異", "應收", "實收", "差額", "日期", "狀態", "負責人", "明細"], records=1,
                rows=[["結算未配對", money(item["expected_amount"]), money(item["actual_amount"]), difference,
                       item["business_date"], "待處理", "財務作業員", "查看來源"]],
                buttons=[["重新整理", False], ["查看來源", False], lookup])
    if phase == "list":
        return view
    line = source["statement_line"]
    return dict(view, records=3, heading=["收款對帳差異", "結算未配對 · 待處理"],
                headers=[*view["headers"], "項目", "契約應收", "金流交易", "銀行結算"],
                buttons=[*view["buttons"][:2], ["查原交易", False], lookup],
                title=[f"差額 {difference}（系統計算） · 負責 財務作業員",
                       f'差異 {item["id"]} · 第 {item["version"]} 版 · 覆核人 尚未覆核',
                       "會計科目與成本中心：無核定對照表，待設定。", "須由匯入人以外的財務覆核員決定。"],
                fields=[["識別", "尚未連到應收", "查無原付款",
                         f'{line["provider"]} · {line["batch_ref"]}金流編號 {line["provider_transaction_ref"]}{line["bank_line_ref"]}'],
                        ["金額", "—未稅 — ／ 稅 —", f'通知實收 {money(item["actual_amount"])}已退款 —',
                         f'總額 {money(line["gross"])}費用 {money(line["fee"])} ／ 淨額 {money(line["net"])}'],
                        ["時點與依據", "—", "尚未確認收款附件 —",
                         f'{line["settlement_date"]}附件 {line["statement_asset_id"]}SHA-256 {line["statement_sha256"]}']],
                sha256=[line["statement_sha256"]])


def reconciliation_original(world, selected):
    """Anchor the browser reads in the workbench's M14 import, item and original attachment."""
    source, batch = world["source"], world["batch"]
    item = source["item"]
    ids = [item["id"], item["settlement_id"], batch["id"], batch["asset"]]
    date = batch["date"]
    require(len(set(ids)) == 4 and all(isinstance(i, str) and str(UUID(i)) == i for i in ids)
            and datetime.fromisoformat(date).date().isoformat() == date
            and batch["ref"] == "settle-" + date.replace("-", "")
            and batch["sha256"] == digest(f"synthetic settlement statement {date}".encode()),
            "invalid settlement batch or attachment")

    def twd(amount):
        return dict(amount=str(amount), currency="TWD")

    row = dict(id=item["id"], tenant_id=TENANT, version=1, created_at=item["created_at"],
               updated_at=item["created_at"], allowed_actions=[], settlement_id=item["settlement_id"],
               payment_id=None, difference_type="unmatched_settlement", expected_amount=twd(0),
               actual_amount=twd(1200), state="open", owner_id=FINANCE_OPERATOR, resolved_by=None,
               difference_amount=twd(1200), business_date=date, owner_role="finance_operator",
               reason_code=None, case_handoff=None)
    line = dict(import_id=batch["id"], provider="synthetic_payment_provider", batch_ref=batch["ref"],
                settlement_date=date, statement_asset_id=batch["asset"], statement_sha256=batch["sha256"],
                provider_transaction_ref="ptx-unknown01", bank_line_ref="bank-line-0002",
                gross=row["actual_amount"], fee=twd(24), net=twd(1176))
    require(same(source, dict(item=row, statement_line=line, original_payment=None, resolution_evidence_asset_id=None)),
            "wrong reconciliation original, version or settlement line")
    before = world["before"]
    counts = {k: before[k] for k in ("commands", "payments", "journals", "outbox",
                                     "platform_commands", "platform_outbox", "platform_audits")}
    prior = int("S16.2" in selected)
    expected = dict(counts, items=1, imports=1, refunds=1 + prior, submit_calls=prior, query_calls=0)
    require(all(type(v) is int and v >= 0 for v in counts.values())
            and all(counts[k] > 0 for k in ("commands", "payments", "journals", "outbox"))
            and same(before, expected) and same(world["after"], expected)
            and world["unchanged"] is True and same(world["writes"], 0),
            "reconciliation business state, audit prefix, outbox or provider changed")
    return source


def reconciliation_reads(step, paths, source, samples, seen, audits, denied_reads, start, end):
    """Validate the two independent GETs without imposing a completion order on them."""
    problems, actions = [], set()
    denied = step["phase"] == "denied"
    for http, target in zip(step["http"], paths, strict=True):
        cid = finance_reference(seen, http["correlation"])
        require(cid in samples and samples[cid][0] == canonical(http), "mixed reconciliation HTTP")
        listing = target == RECONCILIATION_LIST
        action = "list_reconciliation_items" if listing else "get_reconciliation_source"
        etag = None
        if denied:
            body = finance_problem(403, finance_reference(seen, http["body"]["correlation_id"]))
            problems.append(body)
            denied_reads.append(dict(operation=action, actor=SALES_ACTOR, correlation=cid, code="forbidden"))
        else:
            actions.add("m14." + action)
            if listing:
                stamp = http["body"]["as_of"]
                require(start <= datetime.fromisoformat(stamp) <= samples[cid][1], "stale list")
                body = dict(items=[source["item"]], total_estimate=1, next_cursor=None, as_of=stamp)
            else:
                body, etag = source, f'"{source["item"]["version"]}"'
        expected = dict(actor="sales" if denied else "finance-operator",
                        actor_id=SALES_ACTOR if denied else FINANCE_OPERATOR, method="GET",
                        path=target, status=403 if denied else 200, etag=etag, correlation=cid, body=body)
        require(same(http, expected), "wrong reconciliation HTTP, identity or version")
    while actions:
        audit = next(audits, None)
        require(audit and audit["action"] in actions, "unexpected reconciliation read audit")
        action = audit["action"]
        actions.remove(action)
        audit_id = finance_reference(seen, audit["id"])
        # M14 list-level audit records self-reference their event ID.
        subject = audit_id if action == "m14.list_reconciliation_items" else source["item"]["id"]
        require(start <= datetime.fromisoformat(audit["at"]) <= end + timedelta(milliseconds=1)
                and same(audit, dict(id=audit_id, at=audit["at"], actor=FINANCE_OPERATOR, tenant=TENANT,
                                     action=action, result="success", subject=subject)), "wrong reconciliation audit")
    return problems


def reconciliation_evidence(folder, context, trace, code, evidence):
    world = finance_world(folder, context, evidence, "reconciliation")
    source = reconciliation_original(world, context["selected"])
    item = source["item"]
    path = f'{RECONCILIATION_BASE}/{item["id"]}/source'
    queue = RECONCILIATION_LIST
    seen = set()
    finance_denials(world, [(404, path)], seen, "reconciliation item")
    screen_evidence(folder, trace, code, evidence, "reconciliation", set(RECONCILIATION_PHASES),
                    ("read_requests", "failures"), measured=True)
    originals = iter(world["http"])
    audits = iter(world["audits"])
    denied_reads, failures = [], []
    last = datetime.fromisoformat(item["created_at"])
    for check in trace["checks"]:
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        require(last <= start < end and same(check["before"], check["after"])
                and same(check["before"], trace["checks"][0]["before"])
                and check["before"]["assets"] > 0 and check["before"]["relayed_events"] > 0
                and same([check["read_requests"], check["write_requests"], check["external_requests"]], [8, 0, 0])
                and isinstance(check["steps"], list) and len(check["steps"]) == len(RECONCILIATION_PHASES),
                "wrong reconciliation interval, requests or steps")
        last, mismatches = start, []
        for step, phase in zip(check["steps"], RECONCILIATION_PHASES, strict=True):
            paths = {"list": [queue], "source": [path]}.get(phase, [queue, path])
            entry = trace["entry"] + ("?item=" + item["id"] if len(paths) == 2 else "")
            expected = dict(phase=phase, entry=entry, actor_type="human", http=step["http"], view=step["view"],
                            roles=["sales" if phase == "denied" else "finance_operator"])
            if phase in ("list", "reload"):
                expected["navigation"] = "navigate" if phase == "list" else "reload"
            if phase == "source":
                expected["keys"] = ["Tab", "Enter"]
            require(same(step, expected) and isinstance(step["http"], list), "wrong reconciliation role, route or key")
            samples = {}
            for _ in paths:
                record = next(originals, None)
                require(record, "missing reconciliation HTTP")
                at = datetime.fromisoformat(record["at"])
                require(last <= at <= end + timedelta(milliseconds=1), "stale reconciliation HTTP")
                last = at
                samples[record["correlation"]] = (record["sha256"], at)
            problems = reconciliation_reads(step, paths, source, samples, seen, audits, denied_reads, start, end)
            view = reconciliation_view(phase, source, problems)
            require(isinstance(step["view"], dict) and step["view"].keys() == view.keys(),
                    "missing reconciliation observation")
            if not same(step["view"], view):
                mismatches.append(phase)
        require(same(check["failures"], mismatches) and check["result"] == ("FAIL" if mismatches else "PASS"),
                "incorrect reconciliation display verdict")
        failures.extend(f'{check["width"]} {phase}' for phase in mismatches)
        last = end
    require(not list(originals) and not list(audits)
            and sorted(world["denied_reads"], key=canonical) == sorted(denied_reads, key=canonical),
            "extra reconciliation HTTP or audit, or missing refusal")
    require(code == int(bool(failures)), "reconciliation failure or exit code mismatch")
    return ", ".join(failures) or None


REVENUE_BASE = "/api/v1/finance/revenue-runs"
REVENUE_LIST = REVENUE_BASE + "?limit=30"
REVENUE_PHASES = ("list", "calculated", "posted", "denied", "denied_detail")
TAIPEI = timezone(timedelta(hours=8))


def revenue_period(day):
    start = day.replace(day=1)
    return start.isoformat(), (start + timedelta(days=31)).replace(day=1).isoformat()


def revenue_control_cutoff(previous, context):
    """An instant inside the control period that only this capture would choose. It enters the run key and manifest."""
    offset = int(canonical(context)[:16], 16) % (24 * 3600 * 10**6)
    start = datetime.fromisoformat(previous).replace(tzinfo=timezone.utc)
    return (start + timedelta(microseconds=offset)).isoformat(timespec="microseconds").replace("+00:00", "Z")


def revenue_share(world, start, end):
    """UC-15-B: the served days of this month, cumulative and cut to whole TWD, never the collected prepayment."""
    service = world["service"]
    first, last = date.fromisoformat(service["start"]), date.fromisoformat(service["end"])
    low, high = max(first, date.fromisoformat(start)), min(last, date.fromisoformat(end))
    billed = Decimal(service["untaxed"])
    require(service["untaxed"] == "34285.71" and service["collected"] == "36000" and first < last and low < high,
            "wrong revenue service or billed amount")

    def earned(day):
        served = (day - first).days
        return billed if day == last else (billed * served / (last - first).days).to_integral_value(ROUND_DOWN)

    amount = earned(high) - earned(low)
    return low.isoformat(), high.isoformat(), format(amount, "f"), format(billed - amount, "f")


def revenue_originals(world, context, seen):
    """Recompute both manifests from the synthetic service days, policy, cutoffs and exact wire amounts."""
    counts = dict(runs=2, recognitions=1, journals=1, payments=1, refunds=0, commands=6, outbox=2,
                  payables=0, adjustments=0, payout_batches=0, payout_lines=0,
                  platform_commands=0, platform_outbox=0, platform_audits=0)
    require(same(world["before"], counts) and same(world["after"], counts)
            and world["unchanged"] is True and same(world["writes"], 0), "revenue ledger or payment changed")
    for key in ("schedule", "recognition", "journal"):
        finance_reference(seen, world[key])
    rows = world["rows"]
    require(isinstance(rows, list) and len(rows) == 2 and rows[0]["id"] < rows[1]["id"]
            and {row["state"] for row in rows} == {"calculated", "posted"}, "missing revenue runs")
    cutoff = datetime.fromisoformat(world["cutoff"])
    start, end = revenue_period(cutoff.date())
    previous, _ = revenue_period(cutoff.date().replace(day=1) - timedelta(days=1))
    low, high, share, deferred = revenue_share(world, start, end)
    require(world["lines"] == [["deferred_revenue_liability", share, "0"], ["service_revenue", "0", share]],
            "wrong revenue journal lines")
    policy = "service_period_straight_line_v1"
    for row in rows:
        posted = row["state"] == "posted"
        total = share if posted else "0"
        key = dict(period_start=start if posted else previous, period_end=end if posted else start,
                   policy=policy, dry_run=not posted,
                   cutoff_at=world["cutoff"] if posted else revenue_control_cutoff(previous, context))
        entry = f'{world["schedule"]}:{low}:{high}:{Decimal(share).normalize()}'
        manifest = canonical(dict(entries=[entry] if posted else [], excluded=[],
                                  total=str(Decimal(total).normalize()), run_key=canonical(key)))
        expected = dict(id=finance_reference(seen, row["id"]), tenant_id=TENANT, version=2 if posted else 1,
                        state=row["state"], created_at=row["created_at"], allowed_actions=[],
                        updated_at=row["updated_at"] if posted else row["created_at"],
                        period_start=key["period_start"], period_end=key["period_end"],
                        recognition_policy_version=policy, entry_count=int(posted), exception_count=0,
                        recognized_untaxed_total=dict(amount=total, currency="TWD"),
                        deferred_remaining=dict(amount=deferred if posted else "0", currency="TWD"),
                        calculation_manifest_sha256=manifest, journal_ids=[world["journal"]] if posted else [],
                        dry_run=not posted, policy_status="TBD", prepared_by=FINANCE_OPERATOR,
                        approved_by=FINANCE_CHECKER if posted else None, posted_at=row["updated_at"] if posted else None,
                        accounting_date=(date.fromisoformat(end) - timedelta(days=1)).isoformat() if posted else None,
                        adjusts_close_id=None)
        require(same(row, expected) and cutoff <= datetime.fromisoformat(row["created_at"])
                <= datetime.fromisoformat(row["updated_at"]), "wrong revenue original or manifest")
    return {r["state"]: r for r in rows}


def revenue_detail(world, row):
    """A detail adds the service days and billed source behind each entry to its list row."""
    entries = []
    if row["state"] == "posted":
        service = world["service"]
        low, high, share, deferred = revenue_share(world, row["period_start"], row["period_end"])
        entries.append(dict(
            schedule_id=world["schedule"], contract_id=service["contract"], contract_service_id=service["contract_service"],
            invoice_id=service["invoice"], service_period_start=service["start"], service_period_end=service["end"],
            service_ended_on=None, recognized_from=low, recognized_to=high,
            **{name: dict(amount=amount, currency="TWD") for name, amount in dict(
                billed_untaxed=service["untaxed"], amount=share, collected=service["collected"],
                prepayment_remaining=deferred).items()}))
    return dict(row, entries=entries, exceptions=[], superseded=False)


def revenue_view(rows, row, problems, lookup):
    """Reconstruct the entire finance panel and both panels' refusal state from validated GETs."""
    def money(m):
        return m["amount"] + " " + m["currency"]

    def period(r):
        return r["period_start"] + " 至 " + r["period_end"]

    alerts = [f'操作失敗：{p["code"]}：{p["detail"]}（{p["correlation_id"]}）' for p in problems]
    view = dict(heading=["期間收入認列"], buttons=[["查詢", False], ["重新整理", False]],
                inputs=[["id", lookup]], rows=[], fields=[], digest=[], title=[], alerts=alerts, hidden=0,
                economics=["三條服務鏈的收入與成本"], deniedText=None)
    if problems:
        view.update(economics=[], deniedText=(
            "收款與對帳退款案件收入認列月結與匯出支出與應付獎金調整經營分析與單位服務經濟"
            "資料模式已接通的模組資料合成對帳情境分析起始日分析結束日（不含）基準起日基準迄日（不含）套用"
            "依台北時間查詢，每期最長 366 天。基準期間留空可查單期。查資料缺口目前身分無權查看此資料。重試"
            "期間收入認列認列批次 ID查詢重新整理" + "".join(alerts)))
        return view
    for item in rows:
        view["rows"].append(" · ".join([period(item), item["state"], money(item["recognized_untaxed_total"])]))
        view["buttons"].append([period(item), False])
    if row:
        manifest = row["calculation_manifest_sha256"]
        view.update(title=["批次 " + row["id"]], digest=[manifest], fields=[
            " · ".join([row["state"], "政策 " + row["recognition_policy_version"],
                        "未稅認列 " + money(row["recognized_untaxed_total"]),
                        "預收餘額 " + money(row["deferred_remaining"]), f'{row["entry_count"]} 筆']),
            "計算 SHA-256 " + manifest])
        if row["journal_ids"]:
            view["fields"].append("總帳索引 " + "、".join(row["journal_ids"]))
    return view


def revenue_analytics(metrics, economics, world, posted, start, end):
    """The finance view requests the current Taipei month, then economics at the overview cutoff."""
    from urllib.parse import urlencode

    stamp = metrics["period"]["as_of"]
    at = datetime.fromisoformat(stamp)
    first, following = revenue_period(at.astimezone(TAIPEI).date())
    query = urlencode(dict(period_start=first, period_end=following, mode="module_data"))
    envelope = dict(mode="module_data", metric_version="ux4-kpi-v2",
                    period=dict(start=first, end=following, timezone="Asia/Taipei", as_of=stamp))
    require(start <= at <= end and metrics["can_view_economics"] is True
            and isinstance(metrics["metrics"], list) and metrics["metrics"]
            and all(same({k: body[k] for k in envelope}, envelope) for body in (metrics, economics)),
            "wrong revenue analytics snapshot")
    recognized = [e for e in economics["entries"] if e["kind"] == "recognized"]
    when = datetime.fromisoformat(posted["updated_at"])
    expected = dict(kind="recognized", chain="standard_advisory", **posted["recognized_untaxed_total"],
                    source=dict(module="M14", resource="posted_revenue", id=world["recognition"],
                                version=posted["recognition_policy_version"], link="/finance/revenue",
                                at=when.isoformat().replace("+00:00", "Z")))
    in_month = first <= when.astimezone(TAIPEI).date().isoformat() < following
    require(same(recognized, [expected] if in_month else []), "wrong recognized analytics entry")
    base = "/api/v1/analytics/"
    return base + "metrics?" + query, base + "service-economics?" + query + "&" + urlencode(dict(as_of=stamp))


def revenue_observations(world, context, checks):
    seen = set()
    runs = revenue_originals(world, context, seen)
    posted = runs["posted"]
    path = REVENUE_BASE + "/" + posted["id"]
    finance_denials(world, [(404, path)], seen, "revenue run")
    originals = iter(world["http"])
    audits = iter(world["audits"])
    last = datetime.fromisoformat(posted["updated_at"])
    failures = []
    require(len(checks) == len(WIDTHS), "incomplete revenue checks")
    for check in checks:
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        steps = check["steps"]
        require(last <= start < end and same(check["before"], check["after"])
                and same(check["before"], checks[0]["before"])
                and check["before"]["relayed_events"] > 0 and check["before"]["assets"] > 0
                and same([check["read_requests"], check["write_requests"], check["external_requests"]], [8, 0, 0])
                and isinstance(steps, list) and len(steps) == len(REVENUE_PHASES)
                and all(isinstance(s["http"], list) for s in steps)
                and [len(s["http"]) for s in steps] == [3, 1, 1, 2, 1], "wrong revenue interval or requests")
        first = steps[0]["http"]
        metrics, economics = revenue_analytics(first[1]["body"], first[2]["body"], world, posted, start, end)
        paths = {"list": [REVENUE_LIST, metrics, economics], "denied": [REVENUE_LIST, metrics],
                 "calculated": [REVENUE_BASE + "/" + runs["calculated"]["id"]],
                 "posted": [path], "denied_detail": [path]}
        last, problems, mismatches = start, [], []
        for phase, step in zip(REVENUE_PHASES, steps, strict=True):
            denied = phase.startswith("denied")
            row = runs.get(phase)
            lookup = posted["id"] if phase == "denied_detail" else ""
            keys = ["Tab"] * (world["rows"].index(row) + 1) + ["Enter"] if row else ["Enter"] if lookup else []
            expected = dict(phase=phase, http=step["http"], keys=keys, view=step["view"],
                            roles=["sales" if denied else "finance_operator"], actor_type="human")
            require(same(step, expected), "wrong revenue role, phase or keyboard selection")
            # The list and overview can finish in either order. Exhaust each phase before the next.
            samples = {}
            for _ in paths[phase]:
                sample = next(originals, None)
                require(sample, "missing revenue HTTP")
                at = datetime.fromisoformat(sample["at"])
                require(last <= at < end + timedelta(milliseconds=1), "stale revenue HTTP")
                last = at
                samples[sample["correlation"]] = (sample["sha256"], at)
            for http, target in zip(step["http"], paths[phase], strict=True):
                cid = finance_reference(seen, http["correlation"])
                require(cid in samples and samples[cid][0] == canonical(http), "mixed revenue HTTP")
                at = samples[cid][1]
                etag = None
                if target in (metrics, economics):
                    if denied:
                        body = dict(type="https://example.invalid/problems/analytics_access_denied",
                                    title="ANALYTICS_ACCESS_DENIED", code="ANALYTICS_ACCESS_DENIED", status=403,
                                    detail="目前身分無權查看此經營分析資料。", correlation_id=cid, retryable=False)
                    else:
                        body = http["body"]
                        require(datetime.fromisoformat(body["period"]["as_of"]) <= at, "future revenue analytics")
                elif denied:
                    body = finance_problem(403, finance_reference(seen, http["body"]["correlation_id"]))
                    problems.append(body)
                else:
                    audit = next(audits, None)
                    require(audit, "missing revenue read audit")
                    audit_id = finance_reference(seen, audit["id"])
                    action = "m14.get_revenue_run" if row else "m14.list_revenue_runs"
                    require(start <= datetime.fromisoformat(audit["at"]) <= at and same(audit, dict(
                        id=audit_id, at=audit["at"], actor=FINANCE_OPERATOR, tenant=TENANT, action=action,
                        result="success", subject=row["id"] if row else audit_id)), "wrong revenue read audit")
                    if row:
                        body, etag = revenue_detail(world, row), f'"{row["version"]}"'
                    else:
                        stamp = http["body"]["as_of"]
                        require(start <= datetime.fromisoformat(stamp) <= at, "stale revenue list")
                        body = dict(items=world["rows"], next_cursor=None, total_estimate=2, as_of=stamp)
                require(same(http, dict(actor="sales" if denied else "finance-operator",
                                        actor_id=SALES_ACTOR if denied else FINANCE_OPERATOR, method="GET",
                                        path=target, status=403 if denied else 200, etag=etag,
                                        correlation=cid, body=body)), "wrong revenue request, response or role")
            view = revenue_view(world["rows"], row, problems, lookup)
            require(isinstance(step["view"], dict) and step["view"].keys() == view.keys(),
                    "missing revenue observations")
            if not same(step["view"], view):
                mismatches.append(phase)
        require(same(check["failures"], mismatches) and check["result"] == ("FAIL" if mismatches else "PASS"),
                "incorrect revenue display verdict")
        failures.extend(f'{check["width"]} {phase}' for phase in mismatches)
        last = end
    require(not list(originals) and not list(audits), "extra revenue read or audit")
    return failures


def revenue_evidence(folder, context, trace, code, evidence):
    world = finance_world(folder, context, evidence, "revenue")
    screen_evidence(folder, trace, code, evidence, "revenue", set(REVENUE_PHASES),
                    ("read_requests", "failures"), measured=True)
    failures = revenue_observations(world, context, trace["checks"])
    require(code == int(bool(failures)), "revenue exit mismatch")
    require(trace["os_version"] != "offline", "offline samples are not browser evidence")
    for width in WIDTHS:
        for phase in REVENUE_PHASES:
            require(artifact(folder, f"revenue-{phase}-{width}.png")[25] in (2, 6), "expected browser screenshot")
    return ", ".join(failures) or None


RECOVERY_BASE = "/api/v1/operations/recovery"
RECOVERY_IMAGES = {"queue", "empty", "detail", "return", "refresh", "denied"}
RECOVERY_DETAIL = {"detail", "reopen", "reselect"}
RECOVERY_DENIED = {"denied", "denied_detail"}


def recovery_original(world, seen):
    """Rebuild the projection from M14 and the untouched investigation, not the browser."""
    refund = refund_originals(world)["refund"]
    before = world["effects_before"]
    positive = ("signature_requests", "signatures", "deliveries", "delivery_attempts")
    counts = {k: before[k] for k in (*positive, "platform_commands", "platform_audits", "platform_outbox")}
    expected = dict(counts, recovery_commands=0, recovery_cases=0, recovery_events=0,
                    calls=dict(M07_create_session=0, M07_lookup=0, M09_send=0, M09_lookup=0, M14_query=0))
    require(all(type(v) is int and v >= int(k in positive) for k, v in counts.items())
            and same(before, expected) and same(world["effects_after"], expected)
            and world["audits"] == world["denials"] == [] and world["http"],
            "recovery command, provider call or missing observations")
    require(world["provider"] == "synthetic_payment_provider" and len(world["attempts"]) == 2,
            "missing original payment or refund attempts")
    seen.update((refund["id"], refund["original_payment_id"]))
    first, last = world["attempts"]
    for attempt in (first, last):
        finance_reference(seen, attempt["id"])
        finance_reference(seen, attempt["correlation"])
        require(attempt["outcome"] == "success", "invalid execution audit")
    require(datetime.fromisoformat(refund["created_at"]) <= datetime.fromisoformat(first["at"])
            <= datetime.fromisoformat(refund["updated_at"]) <= datetime.fromisoformat(last["at"]),
            "wrong recovery chronology")
    return dict(kind="refund", id=refund["id"], related_id=refund["original_payment_id"],
                domain_state=refund["state"], state="unknown", version=1, provider=world["provider"],
                provider_ref=None, lookup_key_sha256=world["before"]["key_sha256"],
                correlation_id=first["correlation"], started_at=first["at"],
                last_receipt=dict(kind="attempt", ref=last["id"], state=last["outcome"], at=last["at"]),
                last_lookup=None, responsible_role=None, allowed_actions=["query_original"])


def recovery_steps(row):
    kind = RECOVERY_BASE + "?kind=refund"
    unknown = kind + "&state=unknown"
    filtered = unknown + "&q=" + row["correlation_id"]
    detail = RECOVERY_BASE + "/" + row["id"] + "?kind=refund"
    return {
        "queue": RECOVERY_BASE, "kind": kind, "empty": kind + "&state=failed", "unknown": unknown,
        "filter": filtered, "detail": detail, "return": None, "refresh": filtered, "reopen": detail,
        "reload": RECOVERY_BASE, "reselect": detail, "denied": RECOVERY_BASE, "denied_detail": detail,
    }


def recovery_view(phase, row):
    denied = phase in RECOVERY_DENIED
    detail = phase in RECOVERY_DETAIL
    empty = phase == "empty"
    filtered = phase in ("filter", "detail", "return", "refresh", "reopen")
    kind = "refund" if filtered or phase in ("kind", "empty", "unknown") else ""
    state = "failed" if empty else "unknown" if filtered or phase == "unknown" else ""
    identifier = "recovery-refund-" + row["id"]
    return dict(
        title="系統異常與安全恢復中心", queue="異常佇列",
        filters=[kind, state, row["correlation_id"] if filtered else ""],
        counts=[] if denied else ["等待回執0", f"結果未知{int(not empty)}", "已失敗0", "已成功0"],
        rows=[] if denied or empty else [[identifier, str(detail).lower(), "退款 " + row["id"],
                                         row["provider"], "結果未知"]],
        messages=["此身分沒有原業務的恢復權限。"] if denied else ["目前沒有符合條件的案件。"] if empty else [],
        detail=["異常詳情與安全恢復", "退款 · 結果未知 · 原業務狀態 " + row["domain_state"]] if detail else [],
        facts=[row["id"], row["related_id"] + "（開啟業務模組）", row["provider"], "未取得",
               row["lookup_key_sha256"], row["correlation_id"], "尚未查原筆", "待業務人員接手"] if detail else [],
        last_receipt=row["last_receipt"]["ref"] if detail else None,
        links=["#/finance/refunds/" + row["id"]] if detail else [],
        actions=["返回佇列", "查詢原始結果"] if detail else [],
        focus="recovery-detail" if detail else identifier if phase == "return" else None,
        stale=False,
    )


def recovery_response(phase, row, http, at, denied):
    if phase in RECOVERY_DENIED:
        cid = http["correlation"]
        operation = "get_provider_recovery_case" if phase == "denied_detail" else "list_provider_recovery_cases"
        denied.append(dict(operation=operation, actor=SALES_ACTOR, correlation=cid, code="RECOVERY_ACCESS_DENIED"))
        return dict(type="https://example.invalid/problems/recovery_access_denied", title="RECOVERY_ACCESS_DENIED",
                    code="RECOVERY_ACCESS_DENIED", detail="請使用有該業務範圍的工作身分。", status=403,
                    correlation_id=cid, retryable=False)
    empty = phase == "empty"
    detail = phase in RECOVERY_DETAIL
    items = []
    if not empty:
        body = http["body"]
        if not detail:
            require(isinstance(body["items"], list) and len(body["items"]) == 1, "missing recovery sample")
            body = body["items"][0]
        wait = body["wait_seconds"]
        elapsed = (at - datetime.fromisoformat(row["started_at"])).total_seconds()
        require(type(wait) is int and 0 <= wait <= elapsed < wait + 2, "invalid recovery wait")
        if detail:
            return dict(row, wait_seconds=wait, timeline=[])
        items.append(dict(row, wait_seconds=wait))
    return dict(items=items, counts=dict(waiting=0, unknown=len(items), failed=0, succeeded=0, closed=0),
                next_after=None)


def recovery_evidence(folder, context, trace, code, evidence):
    world = finance_world(folder, context, evidence, PROBES["S21.2"].evidence_stem)
    seen, denied = set(), []
    row = recovery_original(world, seen)
    if "S16.2" in context["selected"]:
        refund = decode(artifact(folder, "refund-world.json"))
        require(same(world["impact"], refund["impact"]), "different refund and recovery originals")
    failure = screen_evidence(folder, trace, code, evidence, "work-recovery", RECOVERY_IMAGES, ("read_requests",))
    if failure:
        return failure
    paths = recovery_steps(row)
    originals = iter(world["http"])
    previous = datetime.fromisoformat(row["last_receipt"]["at"])
    keys = {"filter": ["Enter"], "detail": ["Tab", "Enter"], "return": ["Tab", "Enter"],
            "refresh": ["Shift+Tab", "Enter"], "reopen": ["Tab", "Enter"], "reselect": ["Tab", "Enter"]}
    for check in trace["checks"]:
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        require(previous <= start < end and same(check["before"], check["after"])
                and same(check["before"], trace["checks"][0]["before"])
                and check["before"]["assets"] > 0 and check["before"]["relayed_events"] > 0
                and same([check["read_requests"], check["write_requests"], check["external_requests"]],
                         [len(paths) - 1, 0, 0])
                and isinstance(check["steps"], list) and len(check["steps"]) == len(paths),
                "invalid recovery interval, requests or steps")
        previous = start
        for step, (phase, path) in zip(check["steps"], paths.items(), strict=True):
            refusal = phase in RECOVERY_DENIED
            expected = dict(phase=phase, entry=trace["entry"], actor_type="human",
                            roles=["sales" if refusal else "finance_operator"], view=recovery_view(phase, row))
            if phase in ("queue", "reload"):
                expected["navigation"] = "navigate" if phase == "queue" else "reload"
            if phase in keys:
                expected["keys"] = keys[phase]
            if path:
                sample = next(originals, None)
                http = step["http"]
                cid = finance_reference(seen, http["correlation"])
                require(sample and sample["correlation"] == cid and sample["sha256"] == canonical(http),
                        "missing or altered recovery GET")
                at = datetime.fromisoformat(sample["at"])
                require(previous <= at < end + timedelta(milliseconds=1), "stale recovery GET")
                previous = at
                expected["http"] = dict(actor="sales" if refusal else "finance-operator",
                                        actor_id=SALES_ACTOR if refusal else FINANCE_OPERATOR,
                                        method="GET", path=path, status=403 if refusal else 200, correlation=cid,
                                        etag=f'"{row["version"]}"' if phase in RECOVERY_DETAIL else None,
                                        body=recovery_response(phase, row, http, at, denied))
            require(same(step, expected), f"wrong recovery {phase} request, original, version, focus or display")
        previous = end
    require(not list(originals) and same(world["denied_reads"], denied), "unexpected recovery reads or refusals")


RESEARCH_PHASES = ("empty", "unverified")
RESEARCH_BLOCK = "目前簽署者資格未確認，暫不能簽署"


def research_original(world):
    row = world["original"]
    credential = world["credential"]
    ids = [row["id"], row["report_id"], row["source_candidate_id"], credential, *row["required_review_ids"]]
    require(len(ids) == len(set(ids)) == 6 and all(isinstance(i, str) and str(UUID(i)) == i for i in ids)
            and row["tenant_id"] == TENANT and row["state"] == "ready_to_sign"
            and same([row["version_number"], row["version"]], [3, 4]) and row["allowed_actions"] == []
            and row["signed_at"] is row["signature_id"] is row["signed_file_sha256"] is None
            and row["frozen_at"] == row["valid_from"] and row["decision_scope"] is None,
            "wrong pending research version")
    manifest = {k: row[k] for k in ("report_asset_id", "report_content_sha256", "valid_from", "valid_until",
                                     "channel_texts", "audience_policy", "recommendation_version_ids")}
    manifest["evidence_snapshot_asset_ids"] = world["evidence_snapshot_asset_ids"]
    require(len(manifest["evidence_snapshot_asset_ids"]) == 1
            and row["report_content_sha256"] == digest("合成研究，僅供簽署前預覽".encode())
            and canonical(manifest) == row["bundle_manifest_sha256"], "wrong frozen research package")
    counts = dict(id=row["id"], version=4, version_number=3, state="ready_to_sign", original_sha256=canonical(row),
                  known_to_staff=False, credentials=0, people_commands=0, reviews=0, requests=0, signatures=0,
                  sessions=0, verified_reports=0, publications=0, jobs=0, report_commands=0, publication_commands=0,
                  platform_commands=0, report_outbox=0, publication_outbox=0, platform_outbox=0)
    require(same(world["before"], counts) and same(world["after"], counts)
            and same(world["writes"], 0) and world["unchanged"] is True,
            "research repository changed, credential known or command observed")
    return row


def research_step(step, phase, route, row, credential):
    value = credential if phase == "unverified" else ""
    view = step["view"]
    fields = {key: view[key] for key in ("qualification", "disabled", "reason", "description")}
    expected = dict(input=value, edition=f'{row["id"]}（v{row["version_number"]}）',
                    content=row["report_content_sha256"], bundle=row["bundle_manifest_sha256"],
                    signer="簽章分析師", actions=1, action="確認簽署（簽署後自動發布）", **fields)
    require(same(step, dict(phase=phase, entry=route, identity="analyst-signer", reads=1, view=expected))
            and type(view["disabled"]) is bool and isinstance(view["qualification"], str) and view["qualification"]
            and all(view[k] is None or isinstance(view[k], str) for k in ("reason", "description")),
            "wrong research route, input, preview or signing control")
    if view["qualification"] != (value or "（請輸入資格憑證 ID）") + "（資格未確認）":
        yield phase + "-qualification"
    if not view["disabled"]:
        yield phase + "-enabled"
    if view["reason"] != RESEARCH_BLOCK or view["description"] != "sign-blocked":
        yield phase + "-reason"


def research_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "research-world.json")
    evidence["research-world.json"] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT
            and context["provider_mode"] == "synthetic" and context["persistence_mode"] == "memory",
            "mixed research world")
    row = research_original(world)
    # A qualification failure is a completed measurement. Require both images,
    # all HTTP and all counters even when the browser exits 1.
    screen_evidence(folder, trace, code, evidence, "research", set(RESEARCH_PHASES),
                    ("http", "read_requests", "failures"), measured=True)
    audit = dict(actor=PEOPLE_SIGNER, tenant=TENANT, action="m07.get_report_version", result="succeeded",
                 subject=row["id"], version=row["version"])
    require(isinstance(world["http"], list) and len(world["http"]) == len(WIDTHS)
            and same(world["audits"], [audit] * len(WIDTHS)), "missing research reads or unexpected audits")
    route = trace["entry"].replace(":id", row["id"])
    last = datetime.fromisoformat(row["frozen_at"])
    seen, failures = set(), []
    for check, original in zip(trace["checks"], world["http"], strict=True):
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        at = datetime.fromisoformat(original["at"])
        require(last <= start < end < datetime.fromisoformat(row["valid_until"])
                and start <= at < end + timedelta(milliseconds=1)
                and same(check["before"], check["after"]) and same(check["before"], trace["checks"][0]["before"])
                and same([check["read_requests"], check["write_requests"], check["external_requests"]], [1, 0, 0])
                and isinstance(check["steps"], list) and len(check["steps"]) == len(RESEARCH_PHASES),
                "incorrect research interval, command count or steps")
        last = end
        http = check["http"]
        cid = http["correlation"]
        expected = dict(actor="analyst-signer", actor_id=PEOPLE_SIGNER, method="GET",
                        path="/api/v1/report-versions/" + row["id"], status=200, etag=f'"{row["version"]}"',
                        correlation=cid, body=dict(row, allowed_actions=["request_analyst_signature"]))
        require(isinstance(cid, str) and str(UUID(cid)) == cid and cid not in seen and same(http, expected)
                and original["correlation"] == cid and original["sha256"] == canonical(http),
                "wrong research GET, identity, version or original")
        seen.add(cid)
        observed = [reason for phase, step in zip(RESEARCH_PHASES, check["steps"], strict=True)
                    for reason in research_step(step, phase, route, row, world["credential"])]
        require(same(check["failures"], observed) and check["result"] == ("FAIL" if observed else "PASS"),
                "incorrect research qualification verdict")
        failures.extend(f'{check["width"]} {reason}' for reason in observed)
    require(code == int(bool(failures)), "research failure or exit code mismatch")
    return ", ".join(failures) or None


AML_IMAGES = ("latest", "history", "return", "denied")
AML_READS = ("case", "filing", "case", "filing", "case", "case", "filing", "denied-case", "denied-filing")
AML_OFFICER = "cfadbc54-c2a4-5801-9e83-32a33cb72672"
AML_SALES = "3c4e11d4-71ff-5c5f-be11-d4133354d779"


def aml_history(world):
    history = world["history"]
    rows = history["revisions"]
    require(str(UUID(world["id"])) == world["id"] and same(history["version"], 3)
            and isinstance(rows, list) and len(rows) == 2, "wrong AML case or history")
    for i, row in enumerate(rows, 1):
        doc = row["document"]
        require(isinstance(doc["evidence"], list) and len(doc["evidence"]) == 1, "missing AML attachment")
        asset, checksum = doc["evidence"][0]
        require(str(UUID(asset)) == asset and re.fullmatch("[0-9a-f]{64}", checksum)
                and same(doc, dict(tenant_id=TENANT, case_id=world["id"], revision=i, maker_id=AML_OFFICER,
                                   content=f"合成受限申報紀錄 {i}", evidence=rows[0]["document"]["evidence"],
                                   created_at=doc["created_at"], correction_of=None, original_receipt_id=None))
                and same(row, dict(version=i + 1, revision=i, state="draft", document_sha256=canonical(doc),
                                   approval_sha256=None, submission_id=None, receipt=None, document=doc,
                                   decision=None, intent=None, received_at=None)), "invalid AML draft")
    return rows


def aml_steps(identifier, rows):
    def filing(index):
        row = rows[index]
        doc = row["document"]
        labels = [f"第 {r['revision']} 版・待核決" for r in rows]
        return dict(context=f"案件 {identifier}・版本 3", title=labels[index],
                    buttons=[[labels[i], str(i == index).lower()] for i in (1, 0)],
                    maker=f"建稿人 {doc['maker_id']}・{doc['created_at']}", content=doc["content"],
                    digest="全文摘要（SHA-256） " + row["document_sha256"],
                    evidence=["・".join(pair) for pair in doc["evidence"]])

    case = dict(title="案件 " + identifier, open=True, cleared=True)
    denied = dict(alert="無權限檢視此資料，或資料不存在。", open=False, cleared=True)
    for phase, reads, view in (("case", 1, case), ("latest", 2, filing(1)), ("history", 2, filing(0)),
                               ("refresh", 4, filing(1)), ("return", 5, case), ("reload", 6, case),
                               ("reopen", 7, filing(1)), ("denied", 9, denied)):
        yield dict(phase=phase, reads=reads, identity="sales" if phase == "denied" else "aml-officer",
                   entry=PROBES["S17.3"].entry.replace(":id", identifier), view=view,
                   key="Enter" if phase == "return" else None)


def aml_read(world, kind, http, original, audit, seen):
    denied, filing = kind.startswith("denied"), kind.endswith("filing")
    actor, actor_id = ("sales", AML_SALES) if denied else ("aml-officer", AML_OFFICER)
    cid, identifier = http["correlation"], world["id"]
    path = "/api/v1/aml/cases/" + identifier + ("/filing" if filing else "")
    if denied:
        body = dict(type="https://problems.example.invalid/m04/forbidden", title="Forbidden", status=403,
                    detail="staff role is not allowed for this operation" if filing else "actor cannot read this AML case",
                    instance="urn:longhao:correlation:" + cid,
                    code="forbidden", correlation_id=cid, retryable=False, field_errors=[], current_version=None)
    elif filing:
        body = world["history"]
    else:
        body = http["body"]
        require(body["id"] == identifier and body["tenant_id"] == TENANT and same(body["version"], 3)
                and "revisions" not in body, "wrong AML case")
    expected = dict(method="GET", actor=actor, actor_id=actor_id, path=path, status=403 if denied else 200,
                    correlation=cid, etag=None if denied else '"3"', body=body)
    event = dict(correlation=cid, actor=actor_id, tenant=TENANT, subject=None if denied and filing else identifier,
                 action="m04.get_aml_filing" if filing else "m04.get_aml_case",
                 result="rejected" if denied else "succeeded", version=None if denied else 3)
    require(str(UUID(cid)) == cid and cid not in seen and same(http, expected) and same(audit, event)
            and original["correlation"] == cid and original["sha256"] == canonical(http), "wrong AML GET or audit")
    seen.add(cid)


def aml_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "aml-world.json")
    evidence["aml-world.json"] = digest(raw)
    world = decode(raw)
    counts = dict(outbox=4, commands=4, receipts=0, platform_commands=0, platform_outbox=0, submissions=0, lookups=0)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT and context["provider_mode"] == "synthetic"
            and context["persistence_mode"] == "memory" and world["unchanged"] is True and same(world["writes"], 0)
            and same(world["before"], counts) and same(world["after"], counts), "mixed AML world or side effect")
    rows = aml_history(world)
    failure = screen_evidence(folder, trace, code, evidence, "aml", set(AML_IMAGES), ("http", "read_requests"))
    if failure:
        return failure
    seen = set()
    last = datetime.fromisoformat(rows[-1]["document"]["created_at"])
    size = len(AML_READS)
    require(len(world["http"]) == len(world["audits"]) == len(WIDTHS) * size, "missing AML originals")
    for i, check in enumerate(trace["checks"]):
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        require(last <= start < end and same(check["before"], check["after"])
                and same(check["before"], trace["checks"][0]["before"])
                and same([check["read_requests"], check["write_requests"], check["external_requests"]], [size, 0, 0])
                and same(check["steps"], list(aml_steps(world["id"], rows))), "wrong AML observations")
        last = start
        for j, (kind, http) in enumerate(zip(AML_READS, check["http"], strict=True), i * size):
            original = world["http"][j]
            at = datetime.fromisoformat(original["at"])
            require(last <= at < end + timedelta(milliseconds=1), "mixed AML interval")
            aml_read(world, kind, http, original, world["audits"][j], seen)
            last = at
        last = end


PROFILE_IMAGES = {"latest", "other", "return", "denied"}
PROFILE_PHASES = ("customer", "latest", "refresh", "other", "return", "reopen", "switch", "denied")
PROFILE_ACTORS = {"cms-operator": "0b292c70-89e6-50dc-8eb8-42f63f2a0bc9",
                  "finance-operator": "21d700ea-4060-54df-a142-90a34fbdd373"}


def profile_steps(history, denied_correlation=""):
    row = history["latest"]
    attachment, = row["attachments"]
    for n, phase in enumerate(PROFILE_PHASES, 1):
        detail = phase in ("latest", "refresh", "reopen")
        denied = phase == "denied"
        customer = history["other"] if phase == "other" else row["customer_id"]
        view = dict(customer="合成核對乙" if phase == "other" else "合成核對甲",
                    lookup=row["id"] if detail or denied else "", alert=None)
        if detail:
            view.update(title="客戶 360・資料核對模式", status="已自動檢核・來源版次 2。自動檢核不代表人員覆核或開通服務。",
                        ids=[row["id"], customer, row["event_id"]],
                        summary=[f'問卷 Q-2・雜湊 {row["answer_sha256"]}', "本次未列授權紀錄",
                                 f'附件 {attachment["asset_id"]}・application/pdf・版本 3・可讀・{attachment["sha256"]}',
                                 "已自動檢核 "])
        else:
            view["cleared"] = True
            if denied:
                view["alert"] = "無權限查看此收件，請洽契約營運請洽授權人員接手。參考代碼：" + denied_correlation
        yield dict(phase=phase, reads=n, identity="finance-operator" if phase in ("switch", "denied") else "cms-operator",
                   entry=PROBES["S00.2"].entry.replace(":id", customer), view=view)


def profile_history(world):
    history = world["history"]
    first, row = history["first"], history["latest"]
    attachment, = row["attachments"]
    ids = [world["id"], row["customer_id"], history["other"], first["event_id"], row["event_id"],
           row["answer_snapshot_asset_id"], attachment["asset_id"]]
    require(len(set(ids)) == len(ids) and all(str(UUID(value)) == value for value in ids), "invalid profile IDs")
    for i, item in enumerate((first, row), 1):
        require(item["id"] == world["id"] and item["tenant_id"] == TENANT and item["customer_id"] == row["customer_id"]
                and same([item["version"], item["event_version"]], [i, i]), "wrong registration version")
    require(first["state"] == first["submission_state"] == "unsubmitted" and first["answers_version"] is None
            and first["attachments"] == [] and row["state"] == "validated" and row["submission_state"] == "submitted"
            and row["answers_version"] == "Q-2" and row["answer_sha256"] == digest(b"synthetic asset: profile answers")
            and same(attachment, dict(asset_id=attachment["asset_id"], attachment_version=3, state="readable",
                                      media_type="application/pdf", sha256=digest(b"synthetic asset: profile attachment")))
            and datetime.fromisoformat(first["created_at"]) <= datetime.fromisoformat(row["created_at"]),
            "wrong profile source evidence")
    return history


def profile_read(history, step, http, original, seen):
    actor, cid = step["identity"], http["correlation"]
    denied = step["phase"] == "denied"
    registration = bool(step["view"]["lookup"])
    subject = history["latest"]["id"] if registration else step["entry"].split("/")[-1]
    path = f"/api/v1/legendflow/registrations/{subject}" if registration else f"/api/v1/customers/{subject}/360"
    if denied:
        problem_id = http["body"]["correlation_id"]
        require(str(UUID(problem_id)) == problem_id and problem_id not in seen and original["audit_ids"] == [],
                "wrong M01 refusal")
        seen.add(problem_id)
        body = dict(type="https://problems.example.invalid/m01/forbidden", title="Forbidden", status=403,
                    detail="staff role is not allowed for this operation", instance="urn:longhao:correlation:" + problem_id,
                    code="forbidden", correlation_id=problem_id, retryable=False, field_errors=[], current_version=None)
    elif registration:
        body = dict(history["latest"], allowed_actions=["request_legendflow_correction"], open_corrections=[])
    else:
        body = http["body"]
        customer = body["customer"]
        require(customer["id"] == subject and customer["tenant_id"] == TENANT and same(customer["version"], 1)
                and customer["display_name"] == step["view"]["customer"] and body["sources"], "wrong customer 360")
    version = 2 if registration else 1
    expected = dict(actor=actor, actor_id=PROFILE_ACTORS[actor], correlation=cid, method="GET", path=path,
                    status=403 if denied else 200, etag=None if denied else f'"{version}"', body=body)
    require(str(UUID(cid)) == cid and cid not in seen and same(http, expected)
            and original["correlation"] == cid and original["sha256"] == canonical(http), "wrong M01 GET")
    seen.add(cid)
    if not denied:
        audit_id, = original["audit_ids"]
        require(str(UUID(audit_id)) == audit_id and audit_id not in seen, "wrong M01 audit ID")
        seen.add(audit_id)
        return dict(actor=PROFILE_ACTORS[actor], correlation=audit_id, tenant=TENANT, result="succeeded",
                    subject=subject, version=version,
                    action="m01.get_legendflow_registration" if registration else "m01.get_customer_360")


def profile_observations(world, context, checks):
    counts = dict(customers=2, registrations=3, commands=3, outbox=4, platform_commands=0, platform_outbox=0)
    require(same(world["binding"], context) and context["tenant_id"] == TENANT and context["provider_mode"] == "synthetic"
            and context["persistence_mode"] == "memory" and world["unchanged"] is True and same(world["writes"], 0)
            and same(world["before"], counts) and same(world["after"], counts), "mixed profile world or write")
    history = profile_history(world)
    last = datetime.fromisoformat(history["latest"]["created_at"])
    size = len(PROFILE_PHASES)
    require(len(checks) == len(WIDTHS) and len(world["http"]) == size * len(WIDTHS), "missing profile originals")
    seen, audits = set(), []
    for i, check in enumerate(checks):
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        require(len(check["http"]) == size and last <= start < end and same(check["before"], check["after"])
                and same(check["before"], checks[0]["before"])
                and same([check["read_requests"], check["write_requests"], check["external_requests"]], [size, 0, 0]),
                "wrong profile reads or interval")
        steps = list(profile_steps(history, check["http"][-1]["body"]["correlation_id"]))
        require(same(check["steps"], steps), "wrong profile screen or identity")
        last = start
        for j, (step, http) in enumerate(zip(steps, check["http"], strict=True), i * size):
            original = world["http"][j]
            at = datetime.fromisoformat(original["at"])
            require(last <= at < end + timedelta(milliseconds=1), "mixed profile interval")
            if audit := profile_read(history, step, http, original, seen):
                audits.append(audit)
            last = at
        last = end
    require(same(world["audits"], audits), "wrong M01 read audits")


def profile_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "profile-world.json")
    evidence["profile-world.json"] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context), "mixed profile run")
    failure = screen_evidence(folder, trace, code, evidence, "profile", PROFILE_IMAGES, ("http", "read_requests"))
    if failure:
        return failure
    profile_observations(world, context, trace["checks"])
    require(trace["os_version"] != "offline", "offline samples are not browser evidence")
    for width in WIDTHS:
        for state in PROFILE_IMAGES:
            png = artifact(folder, f"profile-{state}-{width}.png")
            # Chromium emits RGB or RGBA. Reject the grayscale format-test fixtures.
            require(png[25] in (2, 6), "expected browser screenshot")


POLICY_IMAGES = {"scope", "revision", "evidence", "denied"}
POLICY_ACTOR = "fd93c2e1-023b-5aa7-a83c-30af43b1dea1"
POLICY_ASSETS = {"document_asset_id": "", "training_asset_id": " 訓練", "filing_receipt_asset_id": " 回執"}
POLICY_READS = ("materials", "policies", "materials", "policies")


def proposal(context):
    return dict(service_scope="model_signal_subscription", document="contract",
                change_summary="合成契約修訂 " + context["run_id"], applicability="僅適用新訂閱",
                system_impact="保留舊約引用", filing_note="合成送件")


def policy_steps(board, context):
    fields = proposal(context)
    scopes = [fields["service_scope"], "dedicated_member_portfolio"]
    gates = [dict(service_scope=s, company_status="TBD", customer_display_allowed=False,
                  service_activation_allowed=False) for s in scopes]
    require(same(board["service_gates"], dict(items=gates)) and same(board["version"], 2)
            and board["allowed_actions"] == ["propose_compliance_policy"], "wrong company gates or board")
    keys = [(s, d) for s in scopes for d in ("business_plan_v25", "internal_control", "contract", "disclosure")]
    require([(line["service_scope"], line["document"]) for line in board["lines"]] == keys
            and all(line["company_status"] == "TBD" and (i == 2 or line["versions"] == [])
                    for i, line in enumerate(board["lines"])), "wrong policy lines")
    line = board["lines"][2]
    row, = line["versions"]
    assets = []
    ids = set()
    for name, suffix in zip(("document_evidence", "training_evidence", "filing_receipt"),
                            POLICY_ASSETS.values(), strict=True):
        asset = row[name]
        key = asset["asset_id"]
        require(str(UUID(key)) == key and key not in ids and asset["label"].startswith("合成證據 ")
                and asset["sha256"] == digest((fields["change_summary"] + suffix).encode()), "wrong policy asset")
        ids.add(key)
        fields[name] = asset
        assets.append(f'{asset["label"]}（{key}，SHA-256 {asset["sha256"]}）')
    material = dict(fields, revision=1)
    sha = canonical(material)
    require(same(row, dict(material, revision_sha256=sha, created_at=row["created_at"], created_by=POLICY_ACTOR,
                           state="submitted", effective_at=None, decision=None)), "wrong policy revision")
    return [
        dict(actor="compliance-reviewer", empty=True),
        dict(actor="compliance-reviewer", scope="模型組合訊號訂閱", gate="公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉",
             warning="合成核准僅供演練。正式對客顯示與服務啟用須分別核對公司核定結果。",
             document="服務契約 · 公司核定 TBD", current="現行合成適用版 · 尚無核准版本",
             latest=f'最新改版 · v1 · 待法遵覆核 · 尚未生效 · {fields["change_summary"]} · SHA-256 {sha}',
             revision=f"v1 · 待法遵覆核 · 提案人 {POLICY_ACTOR}", created=row["created_at"], checksum="版次 SHA-256 " + sha,
             details={"修訂內容": fields["change_summary"], "適用判斷": fields["applicability"],
                      "制度／契約／系統影響": fields["system_impact"], "版本證據": assets[0], "訓練證據": assets[1],
                      "送件判斷及回執": fields["filing_note"] + assets[2]}),
        dict(actor="sales", denied=True, cleared=True), dict(actor="sales", denied=True, cleared=True),
    ]


def compliance_observations(world, context, checks):
    # Two bootstrap assets and three proposal attachments. Neither GET nor
    # authorization denial appends a command audit in this module.
    counts = dict(commands=1, aggregates=1, audits=1, outbox=1, assets=5)
    require(same(world["unexpected_reads"], 0), "unexpected compliance read")
    require(same(world["binding"], context) and context["tenant_id"] == TENANT and context["provider_mode"] == "synthetic"
            and context["persistence_mode"] == "memory" and world["unchanged"] is True and same(world["writes"], 0)
            and same(world["before"], counts) and same(world["after"], counts), "mixed compliance world or write")
    board = world["board"]
    steps = policy_steps(board, context)
    previous = datetime.fromisoformat(steps[1]["created"])
    require([c["width"] for c in checks] == WIDTHS and len(world["http"]) == len(WIDTHS) * len(POLICY_READS),
            "missing compliance samples")
    originals = iter(world["http"])
    seen = set()
    for check in checks:
        start, end = (datetime.fromisoformat(check[k]) for k in ("started", "finished"))
        require(previous <= start < end and same(check["steps"], steps) and same(check["before"], check["after"])
                and same(check["before"], checks[0]["before"])
                and same(check["before"], dict(assets=5, outbox=1, pending_retries=0, relayed_events=0))
                and same([check["read_requests"], check["write_requests"], check["external_requests"]], [4, 0, 0]),
                "wrong compliance screen, effects or interval")
        previous = start
        for i, (path, http) in enumerate(zip(POLICY_READS, check["http"], strict=True)):
            original = next(originals)
            at = datetime.fromisoformat(original["at"])
            cid = http["correlation"]
            denied = i >= 2
            body = board if i == 1 else dict(items=[], next_cursor=None)
            if denied:
                body = dict(type="https://example.invalid/problems/authorization_denied", title="AUTHORIZATION_DENIED",
                            status=403, code="AUTHORIZATION_DENIED", detail="", correlation_id=cid, retryable=False)
            expected = dict(actor=steps[i]["actor"], actor_id=SALES_ACTOR if denied else POLICY_ACTOR, method="GET",
                            path="/api/v1/compliance/" + path, etag='"2"' if i == 1 else None, correlation=cid,
                            body=body, status=403 if denied else 200)
            require(previous <= at < end + timedelta(milliseconds=1) and str(UUID(cid)) == cid and cid not in seen
                    and same(http, expected) and same(original, dict(at=original["at"], correlation=cid,
                                                                    sha256=canonical(http))), "wrong compliance GET")
            seen.add(cid)
            previous = at
        previous = end


def compliance_evidence(folder, context, trace, code, evidence):
    raw = artifact(folder, "compliance-world.json")
    evidence["compliance-world.json"] = digest(raw)
    world = decode(raw)
    require(same(world["binding"], context), "mixed compliance run")
    failure = screen_evidence(folder, trace, code, evidence, "compliance", POLICY_IMAGES, ("http", "read_requests"))
    if failure:
        return failure
    compliance_observations(world, context, trace["checks"])
    require(trace["os_version"] != "offline", "offline samples are not browser evidence")
    for width in WIDTHS:
        for state in POLICY_IMAGES:
            require(artifact(folder, f"compliance-{state}-{width}.png")[25] in (2, 6), "expected browser screenshot")


PROBES = {
    SCREEN: Probe("browser.mjs", "workbench", "/admin/?as=service-agent#/work", "workbench_smoke", workbench_evidence),
    "S02.1": Probe("catalog.mjs", "catalog", "/admin/?as=product-operator#/catalog",
                   "catalog_source_read", catalog_evidence, same_revision=True, world=True),
    "S03.1": Probe("matching.mjs", "matching", "/admin/?as=suitability-reviewer#/suitability/assessments/:id",
                   "matching_evaluation_reasons", matching_evidence, same_revision=True, world=True),
    "S09.1": Probe("member.mjs", "member", "/admin/?as=member-b#/entitlements",
                   "member_workspace_read", member_evidence, same_revision=True, world=True),
    "S20.1": Probe("audit.mjs", "audit", "/admin/?as=internal-auditor#/audit/evidence",
                   "audit_population_lock", audit_evidence, same_revision=True, world=True),
    "S21.4": Probe("analytics.mjs", "analytics", "/admin/?as=finance-operator#/crm/funnel",
                   "analytics_cost_sources", analytics_evidence, same_revision=True),
    "S14.2": Probe("service.mjs", "service", "/admin/?as=service-agent#/support",
                   "service_case_read", service_evidence, same_revision=True, world=True),
    "S19.1": Probe("people.mjs", "people", "/admin/?as=hr-supervisor#/admin/access",
                   "people_qualification_read", people_evidence, same_revision=True, world=True),
    "S16.2": Probe("refund.mjs", "refund", "/admin/?as=finance-operator#/finance/refunds/:id",
                   "refund_unknown_read", refund_evidence, same_revision=True, world=True),
    "S15.1": Probe("reconciliation.mjs", "reconciliation", "/admin/?as=finance-operator#/finance/reconciliation",
                   "reconciliation_source_read", reconciliation_evidence, same_revision=True, world=True),
    "S08.1": Probe("delivery.mjs", "delivery", "/admin/?as=service-agent#/publications/synthetic-id",
                   "publication_member_receipt_read", delivery_evidence, same_revision=True, world=True),
    "S21.2": Probe("recovery.mjs", "recovery", "/admin/?as=finance-operator#/operations/jobs",
                   "recovery_unknown_read", recovery_evidence, same_revision=True, world=True, json_prefix="effects-"),
    "S00.2": Probe("profile.mjs", "profile", "/admin/?as=cms-operator#/customers/:id",
                   "registration_receipt_read", profile_evidence, same_revision=True, world=True, fixture="profile"),
    "S17.3": Probe("aml.mjs", "aml", "/admin/?as=aml-officer#/aml/cases/:id",
                   "restricted_filing_read", aml_evidence, same_revision=True, world=True, fixture="aml"),
    "S07.1": Probe("research.mjs", "research", "/admin/?as=analyst-signer#/report-versions/:id/sign",
                   "research_pre_sign_qualification", research_evidence, same_revision=True, world=True,
                   fixture="research"),
    "S18.3": Probe("compliance.mjs", "compliance", "/admin/?as=compliance-reviewer#/compliance",
                   "policy_version_read", compliance_evidence, same_revision=True, world=True, fixture="compliance"),
    "S15.2": Probe("revenue.mjs", "revenue", "/admin/?as=finance-operator#/finance/revenue",
                   "revenue_batch_read", revenue_evidence, same_revision=True, world=True, fixture="revenue"),
}


REFUND_CASES = ("UX5-UC-16-C-N01", "UX5-UC-16-C-E01")
REFUND_CHAIN = ("S16.2", "S21.2", *REFUND_CASES)


def refund_chain(selected):
    return all(key in selected for key in REFUND_CHAIN[:2]) and not set(REFUND_CASES).isdisjoint(selected)


def validate_return(data, original, settled):
    pending = data["pending"]
    denied, stale, returned = data["attempts"]
    require(data["decision"] == dict(decision="request_changes", reason_code="incorrect_amount")
            and pending["id"] != original["id"] and pending["state"] == "approval_pending"
            and pending["requested_amount"] == dict(amount="1", currency="TWD")
            and pending["prepared_by"] == FINANCE_OPERATOR and pending["approved_by"] is None
            and same(pending["version"], 1)
            and all(pending[k] == original[k] for k in ("tenant_id", "customer_id", "contract_id", "original_payment_id"))
            and [(a["actor"], a["etag"], a["status"]) for a in data["attempts"]] == [
                (FINANCE_OPERATOR, '"1"', 403), (FINANCE_CHECKER, '"2"', 412), (FINANCE_CHECKER, '"1"', 200)]
            and denied["body"]["code"] == "forbidden" and stale["body"]["code"] == "stale_version"
            and same(stale["body"]["current_version"], 1), "wrong return authority or version")
    expected = dict(pending, version=2, state="rejected", updated_at=returned["body"]["updated_at"])
    require(same(returned["body"], expected) and same(data["readback"], expected)
            and data["etag"] == '"2"' and data["journal"] is None
            and same(data["effects"], dict(settled, refunds=settled["refunds"] + 1, commands=settled["commands"] + 3)),
            "return lost original or changed settlement")


def validate_settlement(data, context, original):
    from decimal import Decimal

    require(set(data) == {"binding", "callback", "samples", "missing", "trace", "posted", "adjustments",
                          "rights", "confirmed", "commission_run", "correction"}, "invalid settlement fields")
    before = original["after"]
    identifier = before["id"]
    row = original["impact"]["refund"]
    amount = row["approved_amount"]
    callback = data["callback"]
    asset = callback["evidence_asset_id"]
    seen = {identifier, before["original_payment_id"]}
    for key in (asset, callback["event_id"], data["commission_run"]):
        finance_reference(seen, key)
    require(same(data["binding"], context) and data["missing"] == 404
            and callback["refund_id"] == identifier and callback["status"] == "confirmed"
            and callback["amount"] == amount and callback["provider_refund_ref"] == "synthetic-refund-" + identifier
            and data["confirmed"] == [identifier], "wrong settlement binding or callback")
    first, replay = data["samples"]
    validate_return(data["correction"], row, replay["effects"])
    impact = first["impact"]
    final = impact["refund"]
    for index, sample in enumerate((first, replay)):
        require(set(sample) == {"response", "effects", "impact", "etag", "audits"}, "invalid callback sample")
        response = sample["response"]
        finance_reference(seen, response["receipt_id"])
        finance_reference(seen, response["correlation_id"])
        expected = dict(before, commands=before["commands"] + index + 1, version=7, state="accounting_adjusted",
                        journals=before["journals"] + 1, outbox=before["outbox"] + 1)
        require(response["event_id"] == callback["event_id"] and response["status"] == ("accepted", "duplicate")[index]
                and same(sample["effects"], expected) and same(sample["impact"], impact) and sample["etag"] == '"7"',
                "wrong callback receipt or replay effects")
    source = impact["source"]
    journal = impact["journal"]
    zero = dict(currency="TWD", amount="0")
    finance_reference(seen, journal["id"])
    finance_reference(seen, impact["allocation_snapshot_id"])
    require(type(first["audits"]) is int and first["audits"] > 0 and replay["audits"] == first["audits"] + 2
            and all(final[k] == row[k] for k in ("id", "tenant_id", "customer_id", "contract_id",
                                                "original_payment_id", "approved_amount", "approved_by"))
            and final["state"] == "accounting_adjusted" and same(final["version"], 7)
            and final["provider_refund_ref"] == callback["provider_refund_ref"]
            and impact["provider_receipt_asset_id"] == asset and source["payment_id"] == before["original_payment_id"]
            and source["payment_state"] == "paid" and source["refunded"] == source["earned_reversed"] == amount
            and journal["source_id"] == identifier and journal["source_type"] == "refund"
            and journal["lines"] == [dict(account_code="service_revenue", debit=amount, credit=zero),
                                     dict(account_code="cash_refunded", debit=zero, credit=amount)]
            and any(r["tenant_id"] == TENANT and r["contract_id"] == row["contract_id"]
                    and r["customer_id"] == row["customer_id"] and r["state"] == "active"
                    for r in data["rights"]["items"]), "wrong original, ledger or entitlement")
    trace, posted = data["trace"], data["posted"]
    recognition = original["impact"]["source"]["recognitions"][0]["recognition_id"]
    require(trace["refund_id"] == identifier and trace["allocation_snapshot_id"] == impact["allocation_snapshot_id"]
            and trace["affected_recognition_ids"] == [recognition] and data["adjustments"]
            and same(posted, dict(trace, items=posted["items"])), "wrong commission source")
    adjustments = iter(data["adjustments"])
    for item, actual in zip(trace["items"], posted["items"], strict=True):
        entry = item["original_entry_id"]
        finance_reference(seen, entry)
        proposed = item["proposed_adjustment"]
        require(item["original_run_id"] == data["commission_run"] and item["recognition_id"] == recognition
                and item["refund_earned_reversal"] == amount and item["adjustment"] is None
                and proposed["currency"] == "TWD" and same(item, dict(actual, adjustment=None)), "wrong award")
        if proposed["amount"] == "0":
            require(actual["adjustment"] is None, "unexpected offset")
            continue
        pair = next(adjustments, None)
        result = actual["adjustment"]
        require(pair and result and re.fullmatch(r"-[0-9]+(?:[.][0-9]+)?", proposed["amount"])
                and Decimal(proposed["amount"]) < 0 and same(pair["replies"], [result, result])
                and pair["request"] == dict(original_entry_id=entry, refund_id=identifier,
                    attributable_recognition_id=recognition, adjustment_amount=proposed,
                    reason_code="synthetic_verified_reversal", evidence_asset_id=asset)
                and result["tenant_id"] == TENANT and result["refund_id"] == identifier
                and result["original_entry_id"] == entry and result["amount"] == proposed
                and result["original_recipient_id"] == item["original_recipient_id"], "wrong or repeated offset")
        finance_reference(seen, result["id"])
    require(list(adjustments) == [], "extra adjustments")


def apply_refund_chain(folder, context, cases, problem):
    by_id = {case["case_id"]: case for case in cases}
    screens = [by_id[k] for k in REFUND_CHAIN[:2]]
    selected = [by_id[k] for k in REFUND_CASES if k in context["selected"]]
    for case in selected:
        case.update(test_id="run.py::settle_refund", scope="partial_refund_chain",
                    entry=screens[0]["entry"], reason=problem or "requires both refund and recovery probes")
    if any(screen["result"] != "PASS" for screen in screens):
        return
    evidence = {k: v for screen in screens for k, v in screen["evidence"].items()}
    raw = artifact(folder, "settlement.json")
    evidence["settlement.json"] = digest(raw)
    original = decode(artifact(folder, "refund-world.json"))
    recovery = decode(artifact(folder, "effects-recovery-world.json"))
    require(same(original["after"], recovery["before"]), "mixed refund and recovery effects")
    validate_settlement(decode(raw), context, original)
    for key, scope in zip(REFUND_CASES, ("confirmed_refund", "unknown_investigation"), strict=True):
        if key not in context["selected"]:
            continue
        by_id[key].update(scope="partial_" + scope,
                          entry=screens[0]["entry"].replace(":id", original["after"]["id"]),
                          executed=1, result="PASS", reason="synthetic partial probe only", evidence=evidence)


def report(folder, context, rows, selected, commands, problem=None):
    """Rebuild every row from the trusted catalog and the probe's raw observations."""
    require(selected and select(rows, selected) == selected, "invalid selection")
    validate_selection(context, selected)
    active = active_probes(selected)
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

    if refund_chain(selected):
        apply_refund_chain(folder, context, cases, problem)
    journeys = [row for row in cases if row["case_id"] in JOURNEYS]
    if journey_nodes(selected):
        apply_journeys(folder, context, journeys, commands, problem)
    totals = {state: sum(row["result"] == state for row in cases)
              for state in ("PASS", "FAIL", "BLOCKED", "NOT_RUN")}
    # No registered probe grants a complete screen or acceptance pass.
    outcome = "FAIL" if totals["FAIL"] else "BLOCKED" if totals["BLOCKED"] else "PARTIAL"
    return dict(schema="UX5-UAT/1", binding=context, selected=selected, commands=commands, problem=problem,
                cases=cases, totals=totals, coverage="PARTIAL",
                journeys={row["case_id"]: row["result"] for row in journeys}, acceptance="NOT_RUN", result=outcome,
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
    if not set(REFUND_CASES).isdisjoint(selected):
        selected.extend(key for key in REFUND_CHAIN[:2] if key not in selected)
    if journey_nodes(selected):
        design = "docs/ux-v5/text/E2E.txt"
        expected = git("show", f"{args.tool_sha}:{design}")
        require((ROOT / design).read_bytes() == expected and not (ROOT / design).is_symlink(), "modified journey design")
        context["journey_design_sha256"] = digest(expected)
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



# UX5-UAT W02. Each ordered operation is run only once even when several
# journeys need its originals. A screen probe never supplies a journey node.
JOURNEYS = {
    "E2E-01": ("registration", "subscription", "matching", "isolation", "screening", "control"),
    "E2E-02": ("registration", "subscription", "matching", "isolation", "research", "signature", "delivery",
               "common_access", "correction", "withdrawal"),
    "E2E-03": ("registration", "opportunity", "subscription", "revenue", "matching", "isolation", "refund", "contribution"),
    "E2E-04": ("registration", "subscription", "matching", "isolation", "advice_request", "research", "signature",
               "delivery", "annual", "service", "advisory", "complaint"),
    "E2E-05": ("registration", "opportunity", "subscription", "duplicate_charge", "revenue", "matching",
               "isolation", "refund", "termination", "dispute"),
    "E2E-06": ("registration", "subscription", "matching", "isolation", "research", "signature", "delivery",
               "screening", "control", "material", "departure", "audit"),
    "E2E-07": ("registration", "opportunity", "subscription", "revenue", "matching", "isolation", "research", "signature",
               "delivery", "refund", "non_submission"),
}
def tenant_reads(ids):
    return (("cms-operator", f'/customers/{ids["customer"]}/360'),
            ("contract-operator", f'/contracts/{ids["contract"]}'),
            ("finance-operator", f'/finance/payments/{ids["payment"]}/trace'))


# Ordered role and method for every exchange, including denied and replayed
# commands. Successful rows default to 2xx. Each exception pins the actual
# rejection status and problem code at its position in the operation.
def get(actor, status=None, code=None):
    return ("GET", actor, status, code)


def post(actor, status=None, code=None):
    return ("POST", actor, status, code)


def recovery_rows(writer, reader, denied="sales"):
    return (get(reader), post(denied, 403, "forbidden"), post(writer, 412, "stale_version"),
            get(reader), post(writer), get(reader), post(writer), get(reader))


def subscription_rows(member):
    progress = (get(member),) if member == "member-a" else ()
    return (
        post(member), get("cms-operator"), post("cms-operator"), get("cms-operator"), post(member),
        post("signature-adapter"), *progress, get("cms-operator"),
        post(member), post(member), get("cms-operator"), post("cms-operator"), post(member),
        post("kyc-reviewer"), get("cms-operator"), post("suitability-reviewer"), get("cms-operator"),
        post("cms-operator"), post(member), post("aml-officer"), post("aml-adapter"), get("cms-operator"),
        post("company-acceptor"), *progress, get("contract-operator"),
        post("finance-operator"), post("finance-operator"),
    )


REVISION_ROWS = (
    get("analyst"), post("analyst"), post("analyst-reviewer"), post("compliance-reviewer"), post("analyst"),
    post("analyst-reviewer"), post("compliance-reviewer"), get("analyst"), post("analyst"),
    get("analyst-signer"), post("analyst-signer"),
)
REFUND_EXECUTION = (
    post("finance-operator"), post("finance-operator"), post("finance-checker"), get("refund-service"),
    get("finance-operator"), get("finance-checker"), post("refund-service"), get("finance-operator"),
    post("refund-service"),
)
REFUND_CALLBACKS = (
    post("payment-adapter"), get("finance-checker"), post("payment-adapter"), get("finance-checker"),
)
HTTP_PLAN = {
    "registration": (
        get("entitlement-service"), post("contract-operator"), post("compliance-reviewer"),
        post("contract-operator"), post("compliance-reviewer"), post("cms-operator"),
        post("legendflow-adapter"), post("cms-operator"), post("legendflow-adapter"), get("cms-operator"),
        post("legendflow-adapter"), get("cms-operator"), get("cms-operator"), post("cms-operator"),
        post("cms-operator"), post("legendflow-adapter"), *recovery_rows("cms-operator", "cms-operator"),
        get("cms-operator"),
    ),
    "opportunity": (
        get("sales-supervisor"), post("sales-supervisor"), get("sales-supervisor"), get("sales-supervisor"),
        get("declined_seller"), post("declined_seller"), get("declined_seller"), get("seller"),
        post("seller", 409, "need_confirmation_required"), *recovery_rows("seller", "seller", "service-agent"),
        get("seller"), post("seller"), post("seller"), get("seller", 404, None),
    ),
    "subscription": (
        *subscription_rows("member-a"), post("finance-operator", 409, "invoice_payment_unresolved"),
        get("finance-operator"), get("foreign-finance-operator", 404, "resource_not_found"), get("member-a"),
        post("payment-adapter"), post("payment-adapter"), get("member-a"),
        get("sales", 403, "subscription_access_denied"), get("contract-operator"), get("contract-operator"),
        get("finance-operator"), post("finance-operator", 409, "invoice_not_payable"),
    ),
    "duplicate_charge": (
        post("finance-operator"), post("finance-operator", 409, "duplicate_payment_unverified"),
        get("finance-checker"), get("contract-operator"),
    ),
    "revenue": (
        post("sales-supervisor"), post("sales-supervisor-2"), get("sales-supervisor"),
        post("commission-operator"), post("commission-approver"), get("seller"), post("seller"),
        post("sales-supervisor"), post("sales-supervisor"), get("sales-supervisor"), get("sales-supervisor"),
        post("finance-operator"), post("finance-checker"), post("commission-operator"),
        get("commission-approver"), post("commission-approver"), post("payroll-operator"),
        get("finance-checker"), get("commission-operator"), get("finance-operator"),
    ),
    "matching": (
        get("analyst"), get("analyst"), get("suitability-reviewer"), get("member-a"),
        post("member-a", 409, "matching_selection_ineligible"), get("contract-operator"), get("member-a"),
        post("member-a"), get("member-a"), post("member-a"), *subscription_rows("member-a"), get("member-a"),
        post("payment-adapter"), get("member-a"), get("member-a"), post("payment-adapter"), get("member-a"),
        get("sales", 403, "subscription_access_denied"), get("contract-operator"), get("contract-operator"),
        get("finance-operator"), get("cms-operator"),
    ),
    "isolation": (
        get("cms-operator"), get("foreign-cms-operator", 404, "resource_not_found"), get("contract-operator"),
        get("foreign-contract-operator", 404, "resource_not_found"), get("finance-operator"),
        get("foreign-finance-operator", 404, "resource_not_found"),
    ),
    "advice_request": (
        post("service-agent"), get("service-agent"), post("service-agent"),
        post("analyst-signer", 403, "case_fulfillment_not_authorized"), get("service-agent"),
        post("analyst-signer", 422, "validation_failed"), get("service-agent"), post("service-agent"),
        post("service-agent-2", 409, "draft_not_ready"), get("service-agent"),
    ),
    "research": (
        post("signed-webhook"), get("analyst"), post("analyst"), post("analyst"), get("research-supervisor"),
        post("research-supervisor"), post("signed-webhook"), get("hr-operator"), post("hr-operator"),
        post("hr-supervisor"), get("hr-operator"), post("hr-operator"), post("hr-supervisor"),
        get("hr-operator"), post("hr-operator"), post("hr-supervisor"), get("analyst"), get("analyst"),
        post("analyst"), get("analyst"), post("analyst"), post("analyst-reviewer"),
        post("signed-webhook", 409, "DECISION_HASH_CONFLICT"), get("research-supervisor"),
        get("research-supervisor"), post("analyst", 403, "DECISION_SUPERVISOR_REQUIRED"),
        get("research-supervisor"), post("research-supervisor"), get("analyst"),
        post("analyst", 409, "RESEARCH_UNCHANGED"), post("analyst"),
        post("analyst", 412, "RESEARCH_VERSION_STALE"), get("analyst-reviewer"), post("analyst-reviewer"),
        get("compliance-reviewer"), post("compliance-reviewer"), post("analyst"), post("analyst-reviewer"),
        post("compliance-reviewer"), get("analyst"), *recovery_rows("analyst", "analyst"),
        get("analyst-signer"),
    ),
    "signature": (
        post("analyst-signer", 503, "signature_provider_timeout"), get("analyst-signer"),
        post("analyst-signer"), get("analyst-signer"), post("analyst-signer"), post("analyst-signer"),
        get("analyst-signer"), post("signature-adapter"), get("analyst-signer"), get("service-agent"),
    ),
    "delivery": (
        get("delivery-operator"), get("delivery-operator"), post("delivery-operator"),
        post("delivery-operator"), get("delivery-operator"), post("delivery-operator"),
        post("delivery-operator"), get("delivery-operator"), get("delivery-operator"), post("signed-webhook"),
        get("delivery-operator"), post("signed-webhook"), get("analyst-signer"), get("member-a"),
        get("member-a"), get("member-b", 403, "report_access_not_entitled"),
    ),
    "annual": (
        get("contract-operator"), get("sales-supervisor"), post("sales-supervisor"), get("service-agent"),
        get("service-agent"), post("service-agent"), get("service-agent"), get("service-agent"),
        post("service-agent"), get("service-agent"), post("analyst-signer"), get("service-agent"),
        post("service-agent"), get("service-agent"), post("analyst-signer"), get("service-agent"),
        get("sales-supervisor"), post("sales-supervisor"), get("service-agent"),
    ),
    "common_access": (
        post("cms-operator"), *subscription_rows("member-b"), post("payment-adapter"), get("contract-operator"),
        get("member-b", 403, "report_access_not_entitled"), get("member-a"), get("member-a"), get("member-b"),
        get("member-b"), get("member-b", 403, "report_access_not_entitled"), get("member-a"),
        get("delivery-operator"),
    ),
    "service": (
        post("member-a"), *recovery_rows("service-supervisor", "service-agent"), get("service-agent"),
        post("service-agent"), get("service-agent"), post("service-agent"), get("service-agent"),
        post("service-agent"), get("service-agent"), post("service-agent"), post("service-agent-2"),
        get("service-agent"), post("service-agent"), get("service-agent"), post("service-messaging-adapter"),
        get("service-agent"), get("service-agent"), post("service-agent", 409, "technical_result_pending"),
        get("service-agent"), post("service-agent"), get("service-agent"), post("member-a"),
        get("service-agent"), post("service-agent"), get("service-agent"), post("service-agent"),
        post("service-agent-2"), get("service-agent"), post("service-agent"), get("service-agent"),
        post("service-messaging-adapter"), get("service-agent"), get("service-agent"),
        post("service-agent", 409, "technical_result_pending"), get("service-agent"), post("service-agent"),
        get("service-agent"), get("service-supervisor"),
    ),
    "advisory": (
        get("service-agent"), post("analyst-signer"), get("service-supervisor"), get("service-supervisor"),
        get("service-agent"), post("service-agent"), get("service-agent"), post("analyst-signer"),
        get("service-agent"),
    ),
    "complaint": (
        post("member-a"), get("service-agent"), post("service-agent"), get("service-agent"),
        post("service-agent"), post("service-agent-2"), get("service-agent"), post("service-agent"),
        get("service-agent"), get("service-agent"),
        post("service-agent", 403, "case_resolution_not_authorized"),
        post("service-supervisor", 409, "customer_notice_mismatch"), post("service-messaging-adapter"),
        get("service-agent"), post("service-supervisor"), get("service-agent"),
    ),
    "correction": (
        *REVISION_ROWS, post("signature-adapter"), get("analyst-signer"), get("analyst"),
        post("analyst", 403, "forbidden"), post("analyst-reviewer"), get("analyst"), get("delivery-operator"),
        get("member-a"), get("member-a", 403, "report_access_not_entitled"), get("member-a"),
    ),
    "withdrawal": (
        get("analyst"), post("analyst", 403, "forbidden"), post("compliance-supervisor"), get("analyst"),
        post("compliance-supervisor"), get("analyst"), get("delivery-operator"),
        get("member-a", 403, "report_access_not_entitled"), get("member-a"),
        get("member-b", 403, "report_access_not_entitled"), get("member-b"),
    ),
    "screening": (
        get("sales"), post("aml-officer"), post("aml-officer"), post("aml-adapter"), get("company-acceptor"),
        get("sales"), post("aml-adapter"), get("company-acceptor"), get("sales"), post("aml-officer"),
        post("aml-adapter"), get("company-acceptor"), get("sales"),
    ),
    "control": (
        post("finance-operator"), get("aml-officer"), get("sales", 403, "forbidden"),
        get("foreign-aml-supervisor", 404, "resource_not_found"), get("aml-supervisor"), post("aml-officer"),
        get("aml-supervisor"), post("aml-supervisor"), get("aml-supervisor"), post("aml-officer"),
        get("aml-supervisor"), post("aml-supervisor"), get("aml-supervisor"),
        *recovery_rows("aml-officer", "aml-supervisor"), get("aml-supervisor"), post("aml-officer"),
        get("aml-supervisor"), post("aml-supervisor"), get("aml-supervisor"), get("aml-supervisor"),
    ),
    "refund": (
        get("finance-operator"), post("finance-operator", 409, "refund_amount_exceeds_payment"),
        post("finance-operator", 422, "refund_contract_mismatch"), get("finance-operator"), *REFUND_EXECUTION,
        get("finance-operator"), get("finance-operator"), post("finance-operator"), get("finance-operator"),
        get("commission-operator", 404, "resource_not_found"), *REFUND_CALLBACKS, get("commission-operator"),
        *((post("commission-operator"),) * 4),  # Two adjustments, each replayed once.
        get("finance-checker"), get("contract-operator"), post("finance-operator"),
        post("finance-operator"), post("finance-operator", 403, "forbidden"),
        post("finance-checker", 412, "stale_version"), post("finance-checker"), get("finance-operator"),
        get("finance-operator"),
    ),
    "contribution": (
        get("sales-supervisor"), get("sales-supervisor"), get("marketing", 403, "ANALYTICS_ACCESS_DENIED"),
        get("sales-supervisor"), get("sales-supervisor"),
    ),
    "non_submission": (
        post("finance-operator"), post("finance-operator"), post("finance-checker"),
        post("refund-service", 503, "refund_provider_timeout"), get("finance-operator"),
        post("refund-service", 409, "provider_idempotency_key_mismatch"), get("finance-operator"),
        post("refund-service"), get("finance-operator"), post("refund-service"), get("finance-operator"),
    ),
    "termination": (
        get("contract-operator"), get("contract-operator"),
        *recovery_rows("contract-operator", "contract-operator"), get("contract-operator"), *REFUND_EXECUTION,
        get("contract-operator"), *REFUND_CALLBACKS, get("contract-operator"),
    ),
    "dispute": (
        post("finance-operator"), post("finance-operator", 409, "duplicate_payment_unverified"),
        post("payment-adapter"), post("payment-adapter"), get("finance-checker"), get("contract-operator"),
    ),
    "material": (
        post("marketing"), post("marketing", 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED"), post("marketing"),
        post("compliance-reviewer"), post("marketing"), post("marketing"), post("compliance-reviewer"),
        post("marketing", 409, "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED"), post("marketing"), post("marketing"),
        get("marketing"), get("entitlement-service"), get("member-a", 403, "AUTHORIZATION_DENIED"),
    ),
    "departure": (
        *REVISION_ROWS, get("hr-maker-checker"), post("hr-maker-checker"),
        post("hr-maker-checker", 403, "PEOPLE_MAKER_CHECKER"), post("hr-supervisor"), get("hr-operator"),
        get("hr-operator"), post("hr-operator"), post("hr-supervisor"), get("hr-operator"),
        get("analyst-signer", 403, "PEOPLE_STAFF_REQUIRED"), post("signature-adapter"),
        post("analyst-signer", 403, "PRINCIPAL_NOT_ALLOWED"), get("analyst"),
    ),
    "audit": (
        post("internal-auditor"), get("internal-auditor"), post("internal-auditor"), post("audit-reviewer"),
        post("internal-auditor"), post("internal-auditor"), post("internal-auditor"), post("internal-auditor"),
        post("audit-finance-owner"), post("audit-reviewer"), post("audit-finance-owner"),
        post("audit-finance-owner"), get("internal-auditor"),
        post("audit-finance-owner", 403, "AUTHORIZATION_DENIED"), post("audit-reviewer"),
        get("internal-auditor"),
    ),
}
NODE_ORDER = tuple(HTTP_PLAN)
JOURNEY_PROBE = Probe("journeys.mjs", "journeys", "/admin/", "journey", None,
                      same_revision=True, world=True, fixture="journeys")


def journey_nodes(selected):
    needed = {name for key in selected for name in JOURNEYS.get(key, ())}
    return [name for name in NODE_ORDER if name in needed]


def journey_views(selected, ids):
    views = {}
    for key, actor, route, path, field in (
        ("E2E-01", "cms-operator", "/customers/{}", "/customers/{}/360", "customer"),
        # UI-17 requires :id. routeParam treats the shell’s synthetic-id as the list, like S08.1.
        ("E2E-02", "service-agent", "/publications/synthetic-id", "/publications?limit=50", "publication"),
        ("E2E-03", "sales-supervisor", "/crm/opportunities/{}", "/crm/opportunities/{}/source-case", "opportunity"),
        ("E2E-04", "service-agent", "/support/{}", "/service-cases/{}", "case"),
        ("E2E-05", "finance-operator", "/finance/refunds/{}", "/finance/refunds/{}/impact", "full_refund"),
        ("E2E-06", "aml-officer", "/aml/cases/{}", "/aml/cases/{}", "aml"),
        ("E2E-07", "finance-operator", "/operations/jobs", "/operations/recovery", "refund"),
    ):
        if key in selected and field in ids:
            ref = ids[field]
            views[key] = dict(actor=actor, entry=f"/admin/?as={actor}#" + route.format(ref),
                              path="/api/v1" + path.format(ref), ref=ref)
    return views


# For each lost response, require the actual command and both independent
# readbacks. The exact replay is at the HTTP boundary, not at the provider.
CHALLENGES = {
    "registration": ("cms-operator", "/legendflow/registrations/{registration}/reviews",
                     "/legendflow/registrations/{registration}/review", "M01", 0),
    "opportunity": (None, "/crm/opportunities/{opportunity}/source-case",
                    "/crm/opportunities/{opportunity}/source-case", "M10", 1),
    "research": ("analyst", "/report-versions/{report}/freeze", "/report-versions/{report}", "M07", 1),
    "service": ("service-supervisor", "/service-cases/{case}/assignment", "/service-cases/{case}", "M13", 0),
    "control": ("aml-officer", "/aml/cases/{aml}/actions", "/aml/cases/{aml}", "M04", 1),
    "termination": ("contract-operator", "/contracts/{second}/termination", "/contracts/{second}", "M02", 3),
}


def replay_pair(sent, replay):
    require(sent["key"] and sent["replay"] == "false" and replay["replay"] == "true"
            and all(same(sent[k], replay[k]) for k in ("actor", "path", "key", "version", "request", "status", "body"))
            and 200 <= sent["status"] < 300, "changed command or missing replay receipt")


def validate_challenge(name, node, ids):
    recovery = node["recovery"]
    index = recovery["start"]
    actor, path, read, module, emitted = CHALLENGES[name]
    first, denied, stale, reread, sent, recovered, replay, final = node["http"][index:index + 8]
    require(all(row["method"] == "GET" and row["path"] == read.format(**ids) and row["status"] == 200
                and row["actor"] == first["actor"] for row in (first, reread, recovered, final))
            and all(row["method"] == "POST" and row["path"] == path.format(**ids) and row["request"] == sent["request"]
                    for row in (denied, stale, sent, replay))
            and denied["actor"] != sent["actor"] == stale["actor"]
            and (sent["actor"] == actor if actor else sent["actor"] in ("sales", "sales-2"))
            and (denied["status"], stale["status"]) == (403, 412)
            and (denied["body"]["code"], stale["body"]["code"]) == ("forbidden", "stale_version")
            and first["etag"] == reread["etag"] == denied["version"] == sent["version"] != stale["version"]
            and stale["body"]["current_version"] == int(sent["version"].strip('"'))
            and len({denied["key"], stale["key"], sent["key"]}) == 3
            and same(first["body"], reread["body"]) and same(recovered["body"], final["body"])
            and recovered["etag"] == final["etag"], f"{name} rejection, version or readback")
    replay_pair(sent, replay)
    before, refused, conflict, committed, after = recovery["samples"]
    for counts in recovery["samples"]:
        require(counts.keys() == node["before"].keys() and all(
                type(v) is int and node["before"][k] <= v <= node["after"][k]
                for k, v in counts.items() if k != "provider")
                and counts["provider"] == node["before"]["provider"], "unbound recovery counters")
    require(before["events"] == first["events"] == reread["events"] and
            after["events"] == sent["events"] == final["events"], "unbound recovery timeline")

    def effects(row):
        return {k: v for k, v in row.items() if not k.endswith(".audit_events")}

    expected = effects(before)
    expected["events"] += emitted
    expected[module + ".outbox"] += emitted
    if name == "control":
        expected["M04.cases"] += 1
    require(all(same(effects(before), effects(row)) for row in (refused, conflict))
            and all(same(effects(row), expected) for row in (committed, after))
            and after[module + ".audit_events"] > before[module + ".audit_events"],
            f"{name} non-unique side effects")
    return sent, final["body"]


# The synthetic host starts empty. Keep the capture fields and the receipt's
# required schema together. Every module contributes its audit and outbox totals.
JOURNEY_RECORDS = {
    "M01": ("applications",), "M02": ("contracts", "entitlements"), "M03": (),
    "M04": ("cases",), "M05": (), "M06": (), "M07": ("signature_requests", "signatures"),
    "M08": ("publications",), "M09": ("deliveries", "attempts", "receipts", "jobs"),
    "M10": ("opportunities", "conversions"), "M11": (),
    "M12": ("runs", "entries", "adjustments", "payout_batches", "payout_lines"),
    "M13": ("cases", "fulfillments", "case_resolutions"),
    "M14": ("payments", "refunds", "journals", "revenue_runs", "revenue_recognitions", "invoices"),
}
JOURNEY_COUNTERS = {"events", "provider", "channel_sends"} | {
    module + "." + field for module, fields in JOURNEY_RECORDS.items()
    for field in (*fields, "audit_events", "outbox")
}


def effects(audits, records=None, **emissions):
    """Only declared increments are legal. One outbox row per producer event."""
    counts = {module + ".audit_events": count for module, count in audits.items()}
    counts.update(records or {})
    events = {}
    for producer, kinds in emissions.items():
        counts[producer + ".outbox"] = sum(kinds.values())
        events.update({(producer, kind): count for kind, count in kinds.items()})
    counts["events"] = sum(events.values())
    return counts, events


CUSTOMER_EVENTS = {"customer.created": 1, "customer.identity_linked": 1}
CHECKOUT_RECORDS = {"M01.applications": 1, "M02.contracts": 1, "M02.entitlements": 1,
                    "M14.invoices": 1, "M14.payments": 1}
CHECKOUT_AUDITS = dict(M01=16, M02=12, M03=7, M04=6, M08=1, M09=4, M10=9, M11=1, M14=8)
CHECKOUT_EVENTS = dict(
    M01={"application.created": 1, "customer.consent_changed": 3},
    M02={"application.customer_signed": 1, "application.company_decided": 1, "contract.effective": 1,
         "entitlement.changed": 1},
    M03={"kyc.decision_recorded": 1, "suitability.assessed": 1, "portfolio_matching.action_recorded": 1},
    M04={"business_clearance.changed": 1}, M14={"finance.payment_confirmed": 1})
COMMON_AUDITS = dict(CHECKOUT_AUDITS, M01=17, M02=11, M09=13, M10=10, M13=1, M14=3)
COMMON_EVENTS = dict(CHECKOUT_EVENTS, M01={**CUSTOMER_EVENTS, **CHECKOUT_EVENTS["M01"]})
SIGNED_RECORDS = {"M07.signature_requests": 1, "M07.signatures": 1, "M08.publications": 1}
REFUND_RECORDS = {"M14.refunds": 1, "M14.journals": 1, "provider": 1}
REFUND_EVENT = {"finance.refund_confirmed": 1}
# The revenue node installs the approved M11 pool policy before onboarding
# member-b. Only that selection produces the additional assignment and pool entry.
COMMON_WITH_POOL = effects(
    dict(COMMON_AUDITS, M01=18, M10=12, M12=1, M13=2), CHECKOUT_RECORDS,
    M11={"ownership.assignment_changed": 1, "ownership.pool_entered": 1}, **COMMON_EVENTS)

NODE_EFFECTS = {
    "registration": effects(dict(M01=18, M02=4, M09=1, M10=1, M13=1), M01=CUSTOMER_EVENTS),
    "opportunity": effects(dict(M10=18), {"M10.opportunities": 6},
                           M10={"crm.opportunity_changed": 9, "crm.source_generation_recorded": 1}),
    "subscription": effects(CHECKOUT_AUDITS, CHECKOUT_RECORDS, **CHECKOUT_EVENTS),
    "duplicate_charge": effects(dict(M02=1, M14=3)),
    "revenue": effects(
        dict(M01=1, M10=5, M11=4, M12=11, M13=1, M14=4),
        {"M10.conversions": 1, "M12.runs": 1, "M12.entries": 3, "M12.payout_batches": 1,
         "M12.payout_lines": 2, "M14.revenue_runs": 1, "M14.revenue_recognitions": 1, "M14.journals": 1},
        M10={"crm.opportunity_changed": 1, "crm.conversion_decided": 1},
        M11={"ownership.assignment_changed": 1}, M14={"finance.revenue_recognized": 1},
        M12={"commission.run_calculated": 1, "commission.run_approved": 1}),
    "matching": effects(dict(CHECKOUT_AUDITS, M01=17, M02=13, M03=12, M14=5), CHECKOUT_RECORDS,
                        **dict(CHECKOUT_EVENTS, M03={**CHECKOUT_EVENTS["M03"], "portfolio_matching.action_recorded": 5})),
    "isolation": effects(dict(M01=1, M02=1, M14=1)),
    "advice_request": effects(dict(M10=1, M13=12), {"M13.cases": 1},
                              M13={"support.case_opened": 1, "support.case_escalated": 1}),
    "research": effects(dict(M05=3, M06=3, M07=17, M08=2), M07={"report.version_frozen": 1},
                        M05={"research.candidate_received": 1, "research.candidate_validated": 1}),
    "signature": effects(
        dict(M07=9, M08=5, M09=1, M13=2),
        {**SIGNED_RECORDS, "M09.deliveries": 1, "M09.attempts": 1, "M09.jobs": 1, "channel_sends": 1},
        M07={"report.signature_verified": 1}, M08={"publication.created": 1}, M09={"delivery.status_changed": 2}),
    "delivery": effects(dict(M07=1, M08=3, M09=10, M13=3), {"M09.attempts": 2, "M09.receipts": 2},
                        M09={"delivery.status_changed": 3}),
    "annual": effects(dict(M02=1, M10=6, M13=18), {"M13.cases": 1, "M13.fulfillments": 1, "M13.case_resolutions": 1},
                      M10={"crm.source_generation_recorded": 2},
                      M13={"support.case_opened": 1, "support.case_escalated": 1, "support.service_fulfilled": 1,
                           "support.case_resolved": 1}),
    "common_access": effects(COMMON_AUDITS, CHECKOUT_RECORDS, **COMMON_EVENTS),
    "service": effects(dict(M10=3, M13=51), {"M13.cases": 1, "M13.case_resolutions": 2},
                       M13={"support.case_opened": 1, "support.case_escalated": 2,
                            "support.response_status_changed": 4, "support.case_resolved": 2}),
    "advisory": effects(dict(M10=1, M13=10), {"M13.fulfillments": 1, "M13.case_resolutions": 1},
                        M13={"support.service_fulfilled": 1, "support.case_resolved": 1}),
    "complaint": effects(dict(M10=2, M13=20), {"M13.cases": 1, "M13.case_resolutions": 1},
                         M13={"support.case_opened": 1, "support.case_escalated": 1,
                              "support.response_status_changed": 2, "support.case_resolved": 1}),
    "correction": effects(
        dict(M07=12, M08=12, M09=6, M13=5),
        {**SIGNED_RECORDS, "M09.deliveries": 2, "M09.attempts": 2, "M09.jobs": 2, "channel_sends": 2},
        M07={"report.version_frozen": 1, "report.signature_verified": 1},
        M08={"publication.created": 1, "publication.corrected": 1}, M09={"delivery.status_changed": 4}),
    "withdrawal": effects(dict(M08=5, M09=6, M13=1), M08={"publication.withdrawn": 1}),
    "screening": effects(dict(M01=2, M02=4, M04=16, M08=2, M09=2, M10=2),
                         M02={"entitlement.changed": 2}, M04={"business_clearance.changed": 2}),
    "control": effects(dict(M01=4, M02=8, M04=34, M08=2, M09=2, M10=2), {"M04.cases": 2},
                       M02={"entitlement.changed": 2}, M04={"aml.case_changed": 8, "business_clearance.changed": 4}),
    "refund": effects(dict(M02=3, M10=1, M12=7, M13=1, M14=24),
                      {**REFUND_RECORDS, "M14.refunds": 2, "M12.adjustments": 2},
                      M14=REFUND_EVENT, M12={"commission.adjustment_recorded": 2}),
    "contribution": effects({}),
    "non_submission": effects(dict(M02=2, M10=1, M12=1, M13=1, M14=10), REFUND_RECORDS, M14=REFUND_EVENT),
    "termination": effects(dict(M02=13, M08=1, M09=2, M10=4, M11=2, M12=1, M13=1, M14=13), REFUND_RECORDS,
                           M02={"contract.service_ended": 1, "entitlement.changed": 1, "contract.terminated": 1},
                           M14=REFUND_EVENT),
    "dispute": effects(dict(M02=1, M14=5)),
    "material": effects({}),
    "departure": effects(dict(M07=13, M08=2), {"M07.signature_requests": 1}, M07={"report.version_frozen": 1}),
    "audit": effects(dict(M14=9)),
}


@cache
def journey_registry(sha):
    """Use the producer contracts from the pinned product, including during offline replay."""
    return {row["event_type"]: row for row in decode(git("show", f"{sha}:events/registry.json"))}


# Same aggregate aliases as scripts/validate_contracts.py, plus M13 fulfillment.
EVENT_SUBJECT = {
    "kyc_submission": "submission_id", "suitability_assessment": "assessment_id",
    "aml_case": "case_id", "business_clearance": "clearance_id", "research_candidate": "candidate_id",
    "maintenance_assignment": "assignment_id", "commission_run": "run_id",
    "commission_adjustment": "adjustment_id", "service_case": "case_id", "service_response": "response_id",
    "service_fulfillment": "fulfillment_id", "revenue_recognition": "recognition_id",
}

COMMAND_SUFFIX = {
    "kyc.decision_recorded": "decision-recorded", "suitability.assessed": "assessed",
    "report.version_frozen": "version-frozen", "report.signature_verified": "signature-verified",
    "publication.corrected": "corrected", "publication.withdrawn": "withdrawn",
    "commission.run_approved": "run-approved", "commission.adjustment_recorded": "adjustment-recorded",
    "support.case_opened": "case-opened", "support.case_escalated": "case-escalated",
    "support.case_resolved": "case-resolved", "support.service_fulfilled": "fulfilled",
}


class JourneyEvidence:
    """Recompute joins from the HTTP transcript, not a submitted pass flag."""

    def __init__(self, context, world):
        self.context, self.world = context, world
        self.ids, self.nodes = world["ids"], world["nodes"]
        require(same(context, world["binding"]) and context["tenant_id"] == TENANT
                and context["provider_mode"] == "synthetic" and context["persistence_mode"] == "memory"
                and list(self.nodes) == journey_nodes(context["selected"]), "mixed journey or missing node")
        require(len(set(self.ids.values())) == len(self.ids) and all(
            str(UUID(value)) == value for key, value in self.ids.items() if key != "portfolio"), "invalid journey subjects")
        previous, seen = None, set()
        for name, node in self.nodes.items():
            require("skipped" not in node and "skip" not in node and "result" not in node,
                    "journey node with submitted status")
            require(node["digest"] == canonical([context, name, {k: v for k, v in node.items() if k != "digest"}]),
                    f"{name} digest mismatch")
            before, after = node["before"], node["after"]
            require(before.keys() == after.keys() == JOURNEY_COUNTERS
                    and (same(previous, before) if previous is not None else not any(before.values()))
                    and isinstance(before["provider"], list) and isinstance(after["provider"], list)
                    and after["provider"][:len(before["provider"])] == before["provider"]
                    and all(isinstance(key, str) and key for key in after["provider"])
                    and len(set(after["provider"])) == len(after["provider"])
                    and all(type(after[k]) is int and type(before[k]) is int and after[k] >= before[k] >= 0
                            for k in before if k != "provider"), "inconsistent journey counters")
            previous = after
            cursor = before["events"]
            for row in node["http"]:
                require(set(row) == {"method", "actor", "path", "key", "version", "request", "status", "correlation",
                                     "etag", "replay", "body", "events"}
                        and row["actor"] and row["path"].startswith("/") and type(row["status"]) is int
                        and (row["method"] == "GET" and row["key"] is None and row["request"] is None
                             or row["method"] == "POST" and row["key"] and isinstance(row["request"], dict))
                        and row["correlation"] not in seen and str(UUID(row["correlation"])) == row["correlation"]
                        and cursor <= row["events"] <= after["events"], "invalid journey exchange")
                cursor = row["events"]
                seen.add(row["correlation"])
        events = world["events"]
        require(type(world["failures"]) is int and world["failures"] >= 0
                and len(events) == previous["events"] == len({e["event_id"] for e in events})
                and all(e["tenant_id"] == TENANT and e["aggregate_id"] and e["aggregate_version"] > 0
                        and e["correlation_id"] for e in events), "missing, mixed or duplicate events")
        self.registry = journey_registry(context["product_sha"])
        self.outbox = world.get("outbox")
        require(isinstance(self.outbox, dict) and self.outbox.keys() == JOURNEY_RECORDS.keys()
                and all(isinstance(records, dict) and len(records) == previous[module + ".outbox"]
                        for module, records in self.outbox.items()),
                "incomplete producer outbox")

    def rows(self, path, method=None):
        return [r for r in self.node["http"] if r["path"] == path and (not method or r["method"] == method)]

    def one(self, path, method="GET"):
        row, = self.rows(path, method)
        require(200 <= row["status"] < 300, "unexpected response " + path)
        return row

    def event(self, kind, **fields):
        entries = self.world["events"][self.node["before"]["events"]:self.node["after"]["events"]]
        match, = [row for row in entries if row["event_type"] == kind
                  and all(row["payload"].get(k) == v for k, v in fields.items())]
        return match

    def delta(self, name):
        counts, expected = (COMMON_WITH_POOL if name == "common_access" and "revenue" in self.nodes
                            else NODE_EFFECTS[name])
        before, after = self.node["before"], self.node["after"]
        for key in JOURNEY_COUNTERS:
            if key == "provider":
                # Each permitted provider append also has to match its HTTP
                # execution key in refund_effects() or non_submission().
                actual = len(after[key]) - len(before[key])
            else:
                actual = after[key] - before[key]
            require(actual == counts.get(key, 0), f"wrong effect count {key}: {actual}")
        events = self.world["events"][before["events"]:after["events"]]
        require(Counter((e["producer"], e["event_type"]) for e in events) == expected,
                "wrong producer or event multiplicity")
        require(len(events) == len({(e["event_type"], e["aggregate_id"], e["aggregate_version"]) for e in events}),
                "repeated business event")

    def check_events(self, name):
        events = self.world["events"]
        cursor = self.node["before"]["events"]
        # Producers have separate outboxes. M01 and M02 both emit for the same application.
        def stream(e):
            return e["producer"], e["aggregate_type"], e["aggregate_id"]

        positions = Counter(stream(e) for e in events[:cursor])
        keys = {(e["producer"], e["idempotency_key"]) for e in events[:cursor]}
        for row in self.node["http"]:
            end = row["events"]
            require(type(end) is int, "invalid event position")
            for event in events[cursor:end]:
                kind, producer = event["event_type"], event["producer"]
                contract = self.registry[kind]
                subject, aggregate = event["aggregate_id"], event["aggregate_type"]
                payload = event["payload"]
                if aggregate == "portfolio_matching":
                    # M03 keys its workspace by customer, omitted from the activity payload.
                    expected = self.ids["reader" if name == "common_access" else "customer"]
                else:
                    expected = payload[EVENT_SUBJECT.get(aggregate, aggregate + "_id")]
                positions[stream(event)] += 1
                key = (producer, event["idempotency_key"])
                require(all(event[k] == contract[k] for k in
                            ("schema_version", "producer", "aggregate_type", "classification"))
                        and all(str(UUID(event[k])) == event[k] for k in ("event_id", "aggregate_id", "correlation_id"))
                        and subject == expected and event["payload_sha256"] == canonical(payload)
                        and type(event["aggregate_version"]) is int
                        and same(event["sequence_no"], positions[stream(event)])
                        and isinstance(key[1], str) and key[1] and key not in keys
                        and self.outbox[producer].get(event["event_id"]) == canonical(event),
                        "invalid outbox event " + kind)
                keys.add(key)
                require(200 <= row["status"] < 300 and row["replay"] != "true"
                        and (row["method"] == "POST" or kind == "portfolio_matching.action_recorded"),
                        "effect on a read, rejection or replay")
                self.event_origin(name, event, row)
            cursor = end
        require(cursor == self.node["after"]["events"], "events without a triggering exchange")

    def event_origin(self, name, event, row):
        """Bind emitted facts to their command, callback or upstream fact within this node."""
        kind, producer, payload = event["event_type"], event["producer"], event["payload"]
        subject, key, cause = event["aggregate_id"], event["idempotency_key"], event["causation_id"]
        request, body, command = row["request"], row["body"], row["key"]
        customer = self.ids["reader" if name == "common_access" else "customer"]
        if "customer_id" in payload and kind != "crm.opportunity_changed":
            require(payload["customer_id"] == customer, "wrong event customer " + kind)

        if kind == "support.case_opened" and name == "annual":
            signal, = body["decisions"]
            require(cause == signal["signal_id"] and key == f"annual-{cause}:case-opened", "wrong annual intake")
        elif kind in COMMAND_SUFFIX:
            require(key == f"{command}:{COMMAND_SUFFIX[kind]}" and cause is None
                    and (subject == request["report_version_id"] if kind == "report.signature_verified"
                         else subject == body["id"]), "wrong command origin " + kind)
        elif kind == "application.created":
            require(event["correlation_id"] == row["correlation"] and subject == body["application_id"]
                    and body["package_version_id"] == payload["package_version_id"], "wrong application origin")
        elif producer == "M02":
            require(key == f'm02:{event["aggregate_type"]}:{subject}:{event["sequence_no"]}', "wrong contract event key")
        elif producer == "M04":
            require(key == f"{command}:{kind}:{subject}" and event["correlation_id"] == row["correlation"],
                    "wrong screening origin")
        elif producer == "M05":
            require(subject == body["candidate_id"] and event["correlation_id"] == row["correlation"]
                    and body["id"] == self.ids["decision"], "wrong decision intake")
        elif kind == "publication.created":
            signature = self.event("report.signature_verified", report_version_id=payload["report_version_id"])
            require(cause == signature["event_id"] and event["correlation_id"] == signature["correlation_id"]
                    and all(payload[k] == signature["payload"][k] for k in
                            ("signature_id", "bundle_manifest_sha256", "valid_until")), "wrong publication origin")
        elif kind == "delivery.status_changed":
            if payload["state"] == "queued":
                trigger = "publication.created" if row["path"] == "/webhooks/analyst-signatures" else "publication.corrected"
                publication = self.event(trigger, publication_id=payload["publication_id"])
                require(cause == publication["event_id"] and event["correlation_id"] == publication["correlation_id"],
                        "wrong delivery origin")
            else:
                require(cause is None and key == f'status-changed:{subject}:{event["aggregate_version"]}',
                        "wrong delivery transition")
        elif kind == "crm.opportunity_changed":
            if "decisions" in body:
                original, = [item for item in body["decisions"] if item["opportunity_id"] == subject]
                state, owner = original["opportunity_state"], original["owner_id"]
            elif "opportunity" in body:
                original = body["opportunity"]
                require(original["id"] == subject, "wrong updated opportunity")
                state, owner = original["state"], original["owner_id"]
            else:
                original = body
                require(original["opportunity_id"] == subject and original["state"] == "approved", "missing conversion")
                state, owner = "converted", original["approved_salesperson_id"]
            require(payload["customer_id"] == original["customer_id"] and payload["state"] == state
                    and payload["owner_id"] == owner, "wrong CRM decision source")
        elif producer == "M11" and name == "common_access":
            contract = self.event("contract.effective", customer_id=customer)
            require(cause == contract["event_id"] and event["correlation_id"] == contract["correlation_id"],
                    "wrong pool entry origin")
        elif kind == "support.response_status_changed":
            if payload["state"] == "queued":
                suffix = "response-queued"
                require(subject == body["id"] and payload["case_id"] == body["case_id"], "wrong response case")
            else:
                suffix = "receipt-" + request["event_id"]
                self.event(kind, response_id=subject, case_id=payload["case_id"], state="queued")
            require(key == f"{command}:{suffix}", "wrong response origin")
        elif producer == "M14":
            suffix = {"finance.payment_confirmed": "payment-confirmed", "finance.refund_confirmed": "refund-confirmed",
                      "finance.revenue_recognized": subject}[kind]
            require(key == canonical([f"{command}:{suffix}", subject, event["sequence_no"]]),
                    "wrong financial event key")

        if kind in ("delivery.status_changed", "support.response_status_changed"):
            if payload["state"] in ("sent", "delivered"):
                field = "delivery_id" if kind == "delivery.status_changed" else "response_id"
                require(payload["receipt_id"] == body["receipt_id"] and payload["state"] == request["provider_status"]
                        and subject == request[field] and body["event_id"] == request["event_id"]
                        and event["correlation_id"] == body["correlation_id"], "wrong delivery receipt")
            else:
                require(payload["receipt_id"] is None, "receipt before delivery")

    def check_http(self, name):
        plan = HTTP_PLAN[name]
        rows = self.node["http"]
        require(len(rows) == len(plan), "missing or extra HTTP exchange")
        roles = {}
        if name in ("opportunity", "revenue"):
            # qa.test_ux_v4_crm.actor_for looks up both owners as the supervisor.
            cases = self.nodes["opportunity"]["http"]
            sellers = {SALES_ACTOR: "sales", "e6627c56-0449-5187-9c95-457cba8f8698": "sales-2"}
            for index, role in ((2, "seller"), (3, "declined_seller")):
                original = cases[index]["body"]["opportunity"]
                require(cases[index]["path"] == f'/crm/opportunities/{original["id"]}/source-case'
                        and (original["id"] == self.ids["opportunity"]) == (role == "seller"), "wrong sales case")
                roles[role] = sellers[original["owner_id"]]
        for index, (row, (method, actor, status, code)) in enumerate(zip(rows, plan, strict=True)):
            body = row["body"]
            label = f"{name} HTTP[{index}]"
            require(row["method"] == method and row["actor"] == roles.get(actor, actor)
                    and body.get("tenant_id", TENANT) == TENANT, label + " wrong method, actor or tenant")
            if status is None:
                require(200 <= row["status"] < 300, label + " expected success")
            elif code is None:
                # The unmounted pricing route is a FastAPI 404 without a problem
                # code. A mounted workspace must return 200 with its own quote.
                require(name == "opportunity" and row["path"] == f'/pricing/workspaces/{self.ids["opportunity"]}'
                        and (row["status"] == 200 or row["status"] == status and body == {"detail": "Not Found"}),
                        label + " unexpected pricing response")
            else:
                require(row["status"] == body.get("status") == status and body.get("code") == code,
                        label + " wrong rejection status or code")

    def check(self, name):
        self.node = self.nodes[name]
        self.delta(name)
        self.check_http(name)
        self.check_events(name)
        if name in CHALLENGES:
            self.sent, self.final = validate_challenge(name, self.node, self.ids)
        if name in ("matching", "subscription"):
            self.checkout(name == "matching")
        else:
            getattr(self, name)()

    def registration(self):
        rid = self.ids["registration"]
        missing, waiting, restored, revision = self.rows("/webhooks/legendflow/registrations")
        versions = (restored, revision)
        view = self.final
        opened = self.one(f"/legendflow/registrations/{rid}/sync-investigations", "POST")["body"]
        resolved, = view["investigations"]
        original, = missing["request"]["attachments"]
        require(missing["request"] == waiting["request"] == restored["request"]
                and all(r["actor"] == "legendflow-adapter" and r["status"] == 202
                        and r["body"]["state"] == "attachment_unreadable" for r in (missing, waiting))
                and opened["source_event_id"] == restored["request"]["event_id"]
                and opened["id"] == resolved["id"] and resolved["state"] == "repaired"
                and restored["body"]["state"] == "validated"
                and restored["body"]["attachments"][0]["state"] == "readable"
                and all(restored["body"]["attachments"][0][k] == original[k] for k in ("asset_id", "sha256")),
                "missing original attachment recovery")
        require(view["customer_id"] == self.ids["customer"] == self.one("/customers", "POST")["body"]["id"]
                and view["registration_id"] == rid and view["review_state"] == "checked"
                and [r["conclusion"] for r in view["reviews"]] == ["not_accepted", "accepted"]
                and [r["resolution"] for r in view["corrections"]] == ["resolved"]
                and self.sent["body"]["id"] == view["reviews"][-1]["id"]
                and self.one(f"/legendflow/registrations/{rid}/correction-requests", "POST")["version"] == '"1"',
                "profile return or correction missing")
        for version, row in enumerate(versions, 1):
            source, = [r for r in view["versions"] if r["event_version"] == version]
            request = row["request"]
            require(row["actor"] == "legendflow-adapter" and row["status"] == 202
                    and request["registration_id"] == rid and request["event_version"] == version
                    and source["customer_id"] == request["customer_id"] == self.ids["customer"]
                    and all(source[k] == request[k] for k in ("event_id", "answer_sha256", "answer_snapshot_asset_id")),
                    "wrong registration version")
        require(len(versions) == len(view["versions"]) == 2, "missing profile version")

    def checkout(self, model):
        customer = self.ids["customer"]
        contract = self.ids["second" if model else "contract"]
        payment = self.ids["other_payment" if model else "payment"]
        initial = self.one("/subscriptions/applications", "POST")
        app = initial["body"]["application_id"]
        if model:
            denied, selection, replay = self.rows("/member/portfolio-matching/selection")
            unavailable, available, readback = self.rows("/member/portfolio-matching")
            replay_pair(selection, replay)
            require(unavailable["body"]["state"] == "no_match" and unavailable["body"]["candidates"] == []
                    and denied["status"] == 409 and denied["body"]["code"] == "matching_selection_ineligible"
                    and denied["version"] == unavailable["etag"] and available["etag"] == selection["version"]
                    and readback["body"]["handoff_id"] == selection["body"]["handoff_id"]
                    and readback["events"] == replay["events"]
                    and self.rights() == [{self.ids["contract"]: "active"},
                                          {self.ids["contract"]: "active", contract: "active"}],
                    "failed upgrade changed rights or matching replay")
            require(selection["body"]["handoff_id"] == initial["request"]["handoff_id"]
                    and selection["request"]["portfolio_refs"] == [self.ids["portfolio"]]
                    and initial["request"]["preceding_contract_id"] == self.ids["contract"], "wrong matching handoff")
        else:
            require(app == self.ids["application"], "wrong application")
        progress = self.rows("/subscriptions/applications/" + app)
        signed, accepted, pending, *waiting, active, denied = [r["body"] for r in progress]
        rights = active["entitlement"]["active_ids"]
        right, = rights
        sync = active["legendflow"]["receipt"]
        decision = self.one(f"/applications/{app}/company-acceptance", "POST")
        signature = signed["customer_signature"]["id"]
        initiated = self.one(f"/applications/{app}/customer-signature", "POST")
        signed_hook = self.one("/webhooks/customer-signatures", "POST")
        submission = self.one(f"/applications/{app}/kyc-submissions", "POST")
        kyc = self.one(f'/kyc-submissions/{submission["body"]["id"]}/decision', "POST")
        fit = self.one(f"/applications/{app}/suitability-assessments", "POST")
        screening = self.one("/aml/screenings", "POST")
        cleared = self.one("/webhooks/aml-screenings", "POST")
        sequence = [self.node["http"].index(row) for row in
                    (initiated, signed_hook, submission, kyc, fit, screening, cleared, decision)]
        require(sequence == sorted(sequence)
                and signed_hook["request"]["application_id"] == app and initiated["body"]["subject_id"] == customer
                and signed_hook["request"]["provider_session_ref"] == initiated["body"]["provider_session_ref"]
                and signed_hook["request"]["package_version_id"] == initiated["request"]["package_version_id"]
                == decision["request"]["package_version_id"]
                and signed_hook["request"]["result"] == "signed" and signed_hook["actor"] == "signature-adapter"
                and submission["request"]["customer_signature_id"] == signature
                and kyc["actor"] == "kyc-reviewer" and kyc["body"]["state"] == "approved"
                and kyc["body"]["id"] == fit["request"]["kyc_submission_id"] == screening["request"]["kyc_submission_id"]
                == decision["request"]["kyc_submission_id"]
                and fit["body"]["id"] == decision["request"]["suitability_assessment_id"]
                and fit["body"]["state"] == "suitable" and fit["actor"] == "suitability-reviewer"
                and all(r["body"]["application_id"] == app and r["body"]["customer_id"] == customer
                        for r in (submission, kyc, fit, screening))
                and cleared["actor"] == "aml-adapter" and cleared["request"]["result"] == "clear"
                and cleared["request"]["screening_id"] == screening["body"]["id"]
                and cleared["body"]["status"] == signed_hook["body"]["status"] == "accepted",
                "signature, KYC, suitability or AML evidence")
        self.event("kyc.decision_recorded", submission_id=kyc["body"]["id"], application_id=app, decision="approved")
        self.event("suitability.assessed", assessment_id=fit["body"]["id"], application_id=app, state="suitable")
        self.event("business_clearance.changed", clearance_id=decision["request"]["business_clearance_id"],
                   application_id=app, decision="approved")
        self.event("application.company_decided", application_id=app, contract_id=contract, decision="accept")
        self.event("application.customer_signed", application_id=app, customer_signature_id=signature)
        require(signed["customer_signature"]["state"] == "verified" and signed["company_acceptance"] == "pending"
                and signed["contract_id"] is None and decision["request"]["customer_signature_id"] == signature
                and decision["actor"] == "company-acceptor" and decision["body"]["contract_id"] == contract
                and accepted["company_acceptance"] == "accepted" and accepted["contract_id"] == contract
                and all(not r["entitlement"]["active_ids"] for r in (signed, accepted, pending))
                and pending["payment"] == dict(state="pending", id=payment)
                and active["payment"] == dict(state="confirmed", id=payment) and active["contract_state"] == "effective"
                and active["contract_id"] == contract and active["entitlement"]["state"] == "active"
                and len(waiting) == (2 if model else 0) and all(r["legendflow"] == dict(state="unknown", receipt=None)
                and r["entitlement"]["active_ids"] == rights for r in waiting)
                and active["legendflow"]["state"] == "acknowledged" and sync["application_id"] == app
                and sync["entitlement_ids"] == rights and sync["receipt_ref"]
                and (not model or sync["portfolio_refs"] == [self.ids["portfolio"]])
                and self.node["activations"] == [[TENANT, app, rights]]
                and progress[-1]["status"] == denied["status"] == 403, "wrong signature, approval, payment or activation")
        self.event("contract.effective", contract_id=contract, customer_id=customer)
        self.event("entitlement.changed", contract_id=contract, customer_id=customer, entitlement_id=right, state="active")
        intents = self.rows("/finance/payment-intents")
        traces = self.rows(f"/finance/payments/{payment}/trace")
        if model:
            require(len(traces) == len(intents) == 1, "duplicate model payment")
        else:
            pending_trace, foreign, _ = traces
            created, unresolved, paid = intents
            require(unresolved["status"] == paid["status"] == 409
                    and unresolved["body"]["code"] == "invoice_payment_unresolved"
                    and payment in unresolved["body"]["detail"] and paid["body"]["code"] == "invoice_not_payable"
                    and unresolved["request"] == created["request"] == paid["request"]
                    and len({r["key"] for r in intents}) == 3
                    and pending_trace["body"]["payment_id"] == payment
                    and pending_trace["body"]["payment_state"] == "pending"
                    and pending_trace["actor"] == "finance-operator", "unresolved payment")
            self.verify_foreign(foreign, "finance-operator", pending_trace["path"])
        trace = traces[-1]["body"]
        inv = trace["invoice"]
        self.callbacks("payments", "finance.payment_confirmed", payment_id=payment, invoice_id=inv["id"], application_id=app)
        require(trace["payment_id"] == payment and trace["application_id"] == app and trace["payment_state"] == "paid"
                and inv["contract_id"] == contract and inv["customer_id"] == customer
                and intents[0]["body"]["id"] == payment and intents[0]["request"]["invoice_id"] == inv["id"]
                and intents[0]["request"]["application_id"] == app
                and self.one("/finance/invoices", "POST")["body"]["id"] == inv["id"]
                and Decimal(trace["original_payment"]["amount"]) == Decimal(active["fixed_total"]["amount"]),
                "wrong original payment")

    def callbacks(self, route, event, **fields):
        first, second = self.rows("/webhooks/" + route)
        require(first["request"] == second["request"] and [r["body"]["status"] for r in (first, second)] ==
                ["accepted", "duplicate"] and first["body"]["receipt_id"] != second["body"]["receipt_id"]
                and all(r["actor"] == "payment-adapter" and r["status"] == 202
                        and r["body"]["event_id"] == first["request"]["event_id"] for r in (first, second))
                and self.event(event, **fields)["correlation_id"] == first["body"]["correlation_id"],
                "wrong callback or duplicate effect")

    def opportunity(self):
        oid = self.ids["opportunity"]
        workspace, = self.rows("/pricing/workspaces/" + oid, "GET")
        require(workspace["actor"] in ("sales", "sales-2") and workspace["status"] in (200, 404),
                "wrong pricing subject")
        generation = self.one("/crm/sources/S01/generations", "POST")
        source, = [r for r in generation["body"]["decisions"] if r["opportunity_id"] == oid]
        declined, = [r for r in self.node["http"] if (r["request"] or {}).get("action") == "close_failed"]
        original = self.rows(declined["path"], "GET")[-1]["body"]
        refused = original["opportunity"]["id"]
        require(declined["status"] == 200 and declined["request"]["outcome"] == original["outcome"] ==
                original["failure_reason"] == "declined" and original["opportunity"]["state"] == "lost"
                and refused != oid and refused in [r["opportunity_id"] for r in generation["body"]["decisions"]]
                and not original["conversion"], "missing declined opportunity")
        rows = self.rows(f"/crm/opportunities/{oid}/source-case", "POST")
        require(source["customer_id"] == self.ids["customer"] and self.final["need_confirmed"]
                and rows[0]["status"] == 409 and rows[0]["body"]["code"] == "need_confirmation_required"
                and rows[-1]["body"]["offer"]["status"] == "approved"
                and self.one(f"/crm/opportunities/{oid}/activities", "POST")["body"]["id"] == self.ids["activity"],
                "missing need, source or approved offer")

    def revenue(self):
        oid, payment = self.ids["opportunity"], self.ids["payment"]
        claim = self.one(f"/crm/opportunities/{oid}/conversion-claims", "POST")
        source = self.one(f"/crm/opportunities/{oid}/source-case")["body"]
        cohort, = self.one("/crm/sources/S01/cohorts")["body"]["cohorts"]
        generated, = [r for r in self.nodes["opportunity"]["http"] if r["path"].endswith("/generations")]
        require(set(cohort["opportunity_ids"]) ==
                {r["opportunity_id"] for r in generated["body"]["decisions"] if r["opportunity_id"]},
                "removed failure or mixed cohort")
        assignment = self.one(f'/customers/{self.ids["customer"]}/maintenance-assignments', "POST")
        run = self.ids["commission"]
        award = self.rows("/commissions/runs/" + run)[-1]["body"]
        trace = self.one(f"/finance/payments/{payment}/trace")["body"]
        earned, = trace["recognitions"]
        # M10 publishes the claimed service as contract_id. M14 carries both references.
        self.event("crm.conversion_decided", conversion_id=claim["body"]["id"], decision="approved",
                   contract_id=earned["contract_service_id"], approved_salesperson_id=source["facilitator_id"])
        approval = self.one(f'/finance/revenue-runs/{earned["run_id"]}/approval', "POST")["body"]
        journal, = approval["journal_ids"]
        self.event("finance.revenue_recognized", recognition_id=earned["recognition_id"], contract_id=self.ids["contract"],
                   contract_service_id=earned["contract_service_id"], posted_journal_id=journal,
                   policy_version=approval["recognition_policy_version"])
        self.event("commission.run_approved", run_id=run)
        require(claim["request"]["finance_transaction_ref"] == trace["payment_id"] == payment
                and claim["request"]["application_id"] == self.ids["application"]
                and claim["request"]["contract_id"] == earned["contract_service_id"]
                and claim["request"]["sales_activity_ids"] == [self.ids["activity"]]
                and source["conversion_progress"] == dict(accepted=True, paid=True, active=True)
                and source["facilitator_id"] == assignment["request"]["salesperson_id"]
                and oid in cohort["opportunity_ids"] and len(set(cohort["opportunity_ids"])) == cohort["denominator"]
                == cohort["sample"] == cohort["assigned"] == 6 and cohort["successes"] == 1
                and cohort["success_rate"] == 1 / 6 and cohort["immature"] == 0
                and self.one("/finance/revenue-runs", "POST")["body"]["id"] == earned["run_id"]
                and award["id"] == run and award["state"] == "approved" and award["prepared_by"] != award["approved_by"]
                and award["basis_total"] == earned["original_untaxed"] and Decimal(award["basis_total"]["amount"]) > 0
                and self.one("/commissions/payout-batches", "POST")["request"]["approved_run_ids"] == [run],
                "wrong mature cohort, conversion, recognition or award")

    def contribution(self):
        early, mature, refusal, drill, after = self.node["http"]
        require(all(r["method"] == "GET" and r["actor"] == "sales-supervisor" and r["status"] == 200
                    for r in (early, mature, drill, after)) and refusal["actor"] == "marketing"
                and refusal["status"] == 403 and refusal["body"]["code"] == "ANALYTICS_ACCESS_DENIED"
                and refusal["path"] == drill["path"]
                and drill["path"].startswith("/analytics/metrics/rule_conversion_rate/records?")
                and all(r["path"].startswith("/analytics/metrics?") for r in (early, mature))
                and drill["body"]["mode"] == "module_data" and not drill["body"]["gaps"]
                and drill["body"]["period"] == mature["body"]["period"], "missing KPI originals")

        def group(row):
            rate, = [m for m in row["body"]["metrics"] if m["id"] == "rule_conversion_rate"]
            value, = rate["groups"]
            return value

        pending, actual = group(early), group(mature)
        source = self.nodes["revenue"]["http"]
        cohort, = next(r for r in source if r["path"] == "/crm/sources/S01/cohorts")["body"]["cohorts"]
        conversion, = [r for r in source if r["path"].endswith("/conversion-claims")]
        records = drill["body"]["records"]
        links = {"/crm/opportunities/" + oid for oid in cohort["opportunity_ids"]}
        win, = [r for r in records if r["numerator"] == "1"]
        require(pending["pending"] == 6 and pending["value"] is None and pending["key"] == actual["key"]
                and actual["state"] == "complete" and actual["numerator"] == "1" and actual["denominator"] == "6"
                and actual["value"] == "0.166667" and actual["pending"] == 0
                and len(records) == len({r["id"] for r in records}) == drill["body"]["total"] == 6
                and {r["sources"][1]["link"] for r in records} == links
                and all(r["denominator"] == "1" and r["numerator"] in ("0", "1") and r["group"] == actual["key"]
                        and r["sources"][0]["resource"] == "source_generation"
                        and r["sources"][1]["resource"] == "source_assignment"
                        and r["sources"][1]["id"] == r["id"] for r in records)
                and win["sources"][2]["resource"] == "approved_conversion"
                and win["sources"][2]["id"] == conversion["body"]["id"]
                and after["path"] == win["sources"][1]["link"] + "/source-case"
                and after["body"]["opportunity"]["id"] == self.ids["opportunity"]
                and after["body"]["conversion_progress"] == dict(accepted=True, paid=True, active=True),
                "wrong maturity, attribution or denominator after refund")

    def advice_request(self):
        case = self.one("/service-cases", "POST")["body"]
        path = "/service-cases/" + self.ids["advice_case"]
        denied, unavailable = self.rows(path + "/fulfillments")
        draft = self.one(path + "/response-drafts", "POST")["body"]
        refused, = self.rows(f'/service-response-drafts/{draft["id"]}/approval')
        require(case["id"] == self.ids["advice_case"] == draft["case_id"] and case["customer_id"] == self.ids["customer"]
                and case["linked_contract_id"] == self.ids["second"]
                and denied["status"] == 403 and denied["body"]["code"] == "case_fulfillment_not_authorized"
                and unavailable["status"] == 422 and unavailable["body"]["code"] == "validation_failed"
                and draft["state"] == "requires_human" and draft["contains_new_investment_judgment"] is True
                and draft["send_authorized"] is False and refused["status"] == 409
                and refused["body"]["code"] == "draft_not_ready" and self.rows(path)[-1]["body"]["state"] == "assigned",
                "unqualified advice or dispatch before publication")

    def research(self):
        incoming, repeat, conflict = self.rows("/decision-events")
        decision = self.ids["decision"]
        actions = self.rows(f"/decision-cases/{decision}/actions")
        assigned = actions[2]["body"]
        adopted = actions[-1]["body"]
        path = "/review-cases/" + assigned["review_case_id"]
        work = self.rows(path + "/research-workbench")
        source = work[0]["body"]["source_artifact"]
        self.event("research.candidate_received", candidate_id=assigned["candidate_id"], external_event_id=decision,
                   artifact_content_sha256=source["sha256"])
        self.event("research.candidate_validated", candidate_id=assigned["candidate_id"],
                   review_case_id=assigned["review_case_id"], artifact_content_sha256=source["sha256"])
        downloaded = self.one(path + "/research-artifacts/" + source["id"])["body"]
        first, replay, unchanged, revised, stale = self.rows(path + "/research-versions")
        replay_pair(first, replay)
        revision, prior = revised["body"]["versions"]
        diff = revised["body"]["comparison"]
        resolved, = work[-1]["body"]["resolved_issues"]
        require(conflict["status"] == 409 and conflict["body"]["code"] == "DECISION_HASH_CONFLICT"
                and incoming["request"]["event_id"] == conflict["request"]["event_id"]
                and incoming["request"]["payload_sha256"] != conflict["request"]["payload_sha256"]
                and actions[-2]["status"] == 403 and actions[-1]["actor"] == "research-supervisor"
                and adopted["event"] == conflict["request"] and adopted["id"] == decision
                and adopted["review_case_id"] == assigned["review_case_id"]
                and adopted["superseded_versions"][0]["event"] == assigned["event"]
                and downloaded["attachment"] and downloaded["size"] > 0 and downloaded["sha256"] == source["sha256"]
                and prior["id"] == first["body"]["versions"][0]["id"] == revised["request"]["base_version_id"]
                and prior["reviews"][-1]["disposition"] == "return"
                and unchanged["body"]["code"] == "RESEARCH_UNCHANGED" and stale["status"] == 412
                and diff["before_sha256"] == prior["artifact"]["sha256"] == digest(first["request"]["content"].encode())
                and diff["after_sha256"] == revision["artifact"]["sha256"] == digest(revised["request"]["content"].encode())
                and diff["change_count"] > 0 and not diff["truncated"] and not work[-1]["body"]["open_issues"]
                and revised["request"]["issue_responses"][0]["issue_id"] == resolved["id"]
                and work[-1]["body"]["decision"]["event_sha256"] == adopted["event"]["payload_sha256"],
                "incomplete research return, version adoption or comparison")
        frozen = self.final
        scope = work[-1]["body"]["versions"][0]["decision_scope"]
        require(scope["event_sha256"] == adopted["event"]["payload_sha256"]
                and scope["decision_case_id"] == decision and scope["portfolio_ref"] == self.ids["portfolio"]
                and scope["event_id"] == conflict["request"]["event_id"]
                and work[-1]["body"]["versions"][0]["id"] == frozen["id"], "stale decision scope")
        package = self.one(f'/report-versions/{self.ids["report"]}/signing-package')["body"]
        require(incoming["request"] == repeat["request"] and incoming["body"]["status"] == "accepted"
                and repeat["body"] == dict(incoming["body"], status="duplicate")
                and repeat["body"]["decision_case_id"] == assigned["id"] == decision
                and assigned["event"]["event_id"] == incoming["request"]["event_id"]
                and incoming["request"]["portfolio"]["portfolio_ref"] == self.ids["portfolio"]
                and [r["request"]["action"] for r in actions] ==
                ["take", "supplement", "assign_research", "adopt_version", "adopt_version"]
                and package["review_case_id"] == assigned["review_case_id"]
                and frozen["source_candidate_id"] == assigned["candidate_id"]
                and frozen["id"] == package["report_version_id"] == self.ids["report"]
                and frozen["state"] == package["state"] == "ready_to_sign"
                and self.sent["body"]["bundle_manifest_sha256"] == frozen["bundle_manifest_sha256"]
                and package["decisions"][0]["messages"][0]["body"] == frozen["channel_texts"][0]["body"]
                and len([r for r in self.node["http"] if r["path"].endswith("/review")
                         and r["actor"] in ("analyst-reviewer", "compliance-reviewer")]) == 5,
                "wrong decision, review scope or report")
        self.event("report.version_frozen", report_version_id=frozen["id"],
                   bundle_manifest_sha256=frozen["bundle_manifest_sha256"])

    def signature(self):
        report, pub = self.ids["report"], self.ids["publication"]
        path = "/report-versions/" + report
        original, = self.rows(path + "/signature")
        queries = self.rows(path + "/signature-query")
        replay_pair(queries[1], queries[2])
        outcomes = [r["body"] for r in self.rows(path + "/signing-outcome")]
        callback = self.one("/webhooks/analyst-signatures", "POST")
        publication = self.one("/publications/" + pub)["body"]
        signature = self.event("report.signature_verified", report_version_id=report)
        published = self.event("publication.created", report_version_id=report, publication_id=pub)
        self.publication_origin(signature, published, callback, publication)
        queued = self.event("delivery.status_changed", publication_id=pub, state="queued")
        require(queued["idempotency_key"] == "dispatch:" + self.node["sends"][0], "wrong channel dispatch key")
        frozen = self.nodes["research"]["http"][-2]["body"]
        for k in ("report_content_sha256", "bundle_manifest_sha256"):
            require(frozen[k] == original["request"][k] == callback["request"][k] == signature["payload"][k]
                    == outcomes[-1][k], "stale signature")
        request = callback["request"]["signature_request_id"]
        require(original["actor"] == "analyst-signer" and original["status"] == 503
                and original["body"]["code"] == "signature_provider_timeout"
                and original["request"]["signing_intent_confirmed"] is True
                and [row["body"]["result"] for row in queries] == ["unknown", "established", "established"]
                and all(row["request"]["signature_request_id"] == request for row in queries)
                and all(len(row["signature"]["attempts"]) == 1
                        and row["signature"]["attempts"][0]["signature_request_id"] == request for row in outcomes)
                and [row["signature"]["state"] for row in outcomes] == ["unknown", "unknown", "established", "verified"]
                and [row["reading"]["state"] for row in outcomes] == ["not_ready"] * 3 + ["readable"]
                and callback["body"]["status"] == "accepted" and callback["request"]["report_version_id"] == report
                and callback["body"]["correlation_id"] == signature["correlation_id"] == published["correlation_id"]
                and signature["event_id"] == publication["created_from_signature_event_id"]
                and signature["payload"]["signature_id"] == published["payload"]["signature_id"] == publication["signature_id"]
                and publication["report_version_id"] == report and publication["id"] == pub
                and publication["bundle_manifest_sha256"] == frozen["bundle_manifest_sha256"]
                and publication["state"] == "published" and publication["recipient_count"] == 1
                and len(self.node["sends"]) == 1, "wrong signature, publication or dispatch")

    def publication_origin(self, signature, published, callback, publication):
        signed = signature["payload"]
        require(callback["request"]["event_id"] == callback["body"]["event_id"]
                and all(signed[k] == callback["request"][k] for k in
                        ("report_version_id", "report_content_sha256", "bundle_manifest_sha256", "signed_file_sha256"))
                and signature["event_id"] == publication["created_from_signature_event_id"]
                and published["aggregate_id"] == publication["id"]
                and all(published["payload"][k] == publication[k] for k in
                        ("report_version_id", "signature_id", "bundle_manifest_sha256", "audience_snapshot_id", "valid_until")),
                "wrong signed publication snapshot")

    def delivery(self):
        identifier, report, pub = self.ids["delivery"], self.ids["report"], self.ids["publication"]
        path = f"/operations/recovery/{identifier}"
        lookups = self.rows(path + "/actions?kind=delivery")
        replay_pair(lookups[2], lookups[3])
        snapshots = [r["body"] for r in self.rows(path + "?kind=delivery")]
        key, = self.nodes["signature"]["sends"]
        delivered, = self.one(f"/report-versions/{report}/signing-outcome")["body"]["delivery"]["items"]
        feed, = self.one("/member/feed")["body"]["items"]
        access, denied = self.rows(f"/member/reports/{report}/access")
        messages = [r["body"]["items"][0] for r in self.rows("/deliveries")]
        for state in ("accepted", "sent", "delivered"):
            self.event("delivery.status_changed", delivery_id=identifier, publication_id=pub, state=state)
        require([r["request"]["action"] for r in lookups] == ["query_original", "handoff", "query_original", "query_original"]
                and [r["state"] for r in snapshots] == ["unknown", "unknown", "succeeded"]
                and all(r["lookup_key_sha256"] == digest(key.encode()) and r["related_id"] == pub
                        and r["id"] == identifier for r in snapshots)
                and [r["state"] for r in messages] == ["unknown", "accepted", "sent"]
                and all(r["customer_id"] == self.ids["customer"] and r["id"] == identifier and r["publication_id"] == pub
                        and r["content_sha256"] == feed["body_sha256"] for r in messages)
                and messages[0]["attempt_count"] == 1 and delivered["delivered"] == 1
                and delivered["state"] == "delivered" and delivered["publication_id"] == feed["publication_id"] == pub
                and delivered["recommendation_version_id"] == feed["recommendation_version_id"]
                and access["actor"] == "member-a" and access["body"]["report_version_id"] == report
                and access["body"]["content_sha256"] == self.nodes["signature"]["http"][0]["request"]["report_content_sha256"]
                and feed["report_version_ids"] == [report] and denied["actor"] == "member-b"
                and denied["status"] in (403, 404) and "content_sha256" not in denied["body"], "wrong recipient or basis")

    def annual(self):
        first, later = self.rows("/crm/sources/S06/generations", "POST")
        source, = first["body"]["decisions"]
        queue, _ = self.rows("/service-cases?queue=advisory")
        case, = [r for r in queue["body"]["items"] if r["service_origin"] == "annual_review"]
        path = "/service-cases/" + case["id"]
        opened, booked, closed = [r["body"] for r in self.rows(path + "/annual-review")]
        self.event("support.case_opened", case_id=case["id"], customer_id=self.ids["customer"])
        work = self.one(path + "/fulfillments", "POST")["body"]
        require(source["reason"] == "annual_review_received" and source["opportunity_id"] is None
                and source["signal_id"] == opened["event_id"] and source["customer_id"] == self.ids["customer"]
                and source["current_contract_id"] == work["contract_id"] == opened["contract_id"] == self.ids["contract"]
                and opened["contract_service_id"] == work["contract_service_id"]
                and [r["status"] for r in (opened, booked, closed)] == ["pending", "scheduled", "completed"]
                and all(opened[k] == booked[k] == closed[k] for k in
                        ("case_id", "cycle_id", "obligation_id", "initial_due_at", "event_id"))
                and closed["case_state"] == "resolved" and closed["history"][-1]["fulfillment_id"] == work["id"]
                and work["minutes_spent"] == 30 and work["outcome"] == "review_completed"
                and later["body"]["decisions"] == [], "annual review duplicated or treated as a sale")

    def common_access(self):
        reader, report = self.ids["reader"], self.ids["report"]
        right, = self.one(f"/customers/{reader}/entitlements")["body"]["items"]
        denied, a, b, withdrawn, current = self.rows(f"/member/reports/{report}/access")
        first, second = self.rows("/member/feed")
        delivered, = self.one("/deliveries")["body"]["items"]
        publish = self.nodes["signature"]["http"][0]["request"]
        require(reader == self.one("/customers", "POST")["body"]["id"] == right["customer_id"] != self.ids["customer"]
                and right["state"] == "active" and right["service_code"] == "RESEARCH_ACCESS"
                and right["contract_id"] == self.one("/finance/invoices", "POST")["request"]["contract_id"]
                and a["actor"] == current["actor"] == first["actor"] == "member-a"
                and denied["actor"] == b["actor"] == withdrawn["actor"] == second["actor"] == "member-b"
                and all(r["status"] == 403 and r["body"]["code"] == "report_access_not_entitled"
                        and "content_sha256" not in r["body"] for r in (denied, withdrawn))
                and all(r["status"] == 200 and r["body"]["report_version_id"] == report
                        and r["body"]["content_sha256"] == publish["report_content_sha256"] for r in (a, b, current))
                and len({r["body"]["audit_access_id"] for r in (a, b, current)}) == 3
                and first["body"]["items"][0]["publication_id"] == self.ids["publication"]
                and second["status"] == 200 and second["body"]["items"] == []
                and delivered["id"] == self.ids["delivery"] and delivered["customer_id"] == self.ids["customer"]
                and delivered["state"] == "delivered", "shared reading confused with private delivery")

    def service(self):
        case = self.ids["case"]
        path = "/service-cases/" + case
        opened = self.one("/service-cases", "POST")["body"]
        done = self.rows(path)[-1]["body"]
        interactions = self.rows(path + "/interactions")
        responses = self.rows(path + "/responses")
        require(opened["id"] == case and opened["customer_id"] == self.ids["customer"]
                and opened["linked_contract_id"] == self.ids["contract"]
                and self.final["assignee_id"] == self.sent["request"]["assignee_id"]
                and len(interactions) == 2 and interactions[0]["body"]["id"] == interactions[1]["body"]["id"]
                and [r["status"] for r in self.rows(path + "/resolution")] == [409, 200, 409, 200]
                and self.one(path + "/reopen", "POST")["body"]["state"] == "reopened"
                and done["state"] == "resolved" and len(responses) == 2
                and all(opened[k] == done[k] for k in ("id", "created_at", "first_response_due_at", "resolution_due_at")),
                "lost original case or reset deadline")
        for response, callback in zip(responses, self.rows("/webhooks/service-response-receipts"), strict=True):
            draft = response["request"]["draft_id"]
            approval = self.one(f"/service-response-drafts/{draft}/approval", "POST")
            reply = response["body"]
            require(approval["actor"] == "service-agent-2" and response["actor"] == "service-agent"
                    and approval["body"]["id"] == reply["approval_id"] and reply["draft_id"] == draft
                    and approval["body"]["draft_content_sha256"] == reply["content_sha256"]
                    and reply["case_id"] == case and callback["request"]["response_id"] == reply["id"]
                    and [r["body"]["state"] for r in self.rows("/service-responses/" + reply["id"])] ==
                    ["accepted", "delivered"], "unapproved or unconfirmed response")

    def advisory(self):
        case = self.nodes["advice_request"]["http"][0]["body"]
        path = "/service-cases/" + case["id"]
        work = self.one(path + "/fulfillments", "POST")["body"]
        final = self.rows(path)[-1]["body"]
        require(final["id"] == work["case_id"] == self.ids["advice_case"]
                and final["state"] == self.one(path + "/resolution", "POST")["body"]["state"] == "resolved"
                and all(final[k] == case[k] for k in ("created_at", "resolution_due_at", "linked_contract_id")),
                "adviser detached from original case")
        missing, actual = [r["body"] for r in self.rows(path + "/costs")]
        item, = actual["items"]
        share, = item["allocations"]
        require(case["customer_id"] == actual["customer_id"] == self.ids["customer"]
                and work["contract_id"] == item["contract_id"] == self.ids["second"]
                and work["contract_service_id"] == item["contract_service_id"]
                and work["publication_id"] == self.ids["publication"] and work["report_version_id"] == self.ids["report"]
                and work["id"] == item["fulfillment_id"] and work["minutes_spent"] == item["minutes_spent"] == 35
                and missing["status"] == "unknown" and missing["total"] is None
                and actual["status"] == "actual" and actual["total"] == "1070" and item["labor"] == "70"
                and share["share"] == "1000" and share["policy_version"] == "synthetic-policy-v1",
                "wrong fulfillment, missing rate or double allocation")

    def screening(self):
        app = self.ids["application"]
        attempts = self.rows("/aml/screenings", "POST")
        first, failure, fresh = attempts
        replies = self.rows("/webhooks/aml-screenings", "POST")
        clearances = self.rows(f"/applications/{app}/business-clearance")
        neutral = self.rows(f"/aml/check-statuses?application_id={app}")
        require(all(r["actor"] == "aml-officer" and r["request"]["application_id"] == app
                    and r["request"]["customer_id"] == self.ids["customer"] for r in attempts)
                and [r["request"]["screening_id"] for r in replies] ==
                [r["body"]["id"] for r in (failure, first, fresh)]
                and [r["request"]["result"] for r in replies] == ["error", "clear", "clear"]
                and all(r["actor"] == "aml-adapter" and r["body"]["status"] == "accepted" for r in replies)
                and [r["body"]["decision"] for r in clearances] == ["pending", "pending", "approved"]
                and clearances[0]["body"]["id"] == clearances[1]["body"]["id"]
                and clearances[0]["body"]["version"] == clearances[1]["body"]["version"] ==
                clearances[2]["body"]["version"] - 1
                and clearances[2]["body"]["policy_version"] == fresh["request"]["screening_policy_version"]
                and all(r["actor"] == "sales" and set(r["body"]) == {"items", "next_cursor", "allowed_actions"}
                        for r in neutral)
                and [r["body"]["items"] for r in neutral] == [[dict(application_id=app, status=state)]
                        for state in ("approved", "pending", "pending", "approved")],
                "screening failure or stale clearance leaked through")

    def complaint(self):
        opened = self.one("/service-cases", "POST")["body"]
        path = "/service-cases/" + opened["id"]
        author, premature, resolved = self.rows(path + "/resolution")
        final = self.rows(path)[-1]["body"]
        reply = self.one(path + "/responses", "POST")
        notice = self.one("/webhooks/service-response-receipts", "POST")
        require(opened["category"] == "complaint" and opened["customer_id"] == self.ids["customer"]
                and opened["linked_contract_id"] == self.ids["contract"]
                and author["actor"] == reply["actor"] == "service-agent" and author["status"] == 403
                and author["body"]["code"] == "case_resolution_not_authorized"
                and premature["actor"] == resolved["actor"] == "service-supervisor" and premature["status"] == 409
                and premature["body"]["code"] == "customer_notice_mismatch"
                and author["request"] == premature["request"] != resolved["request"]
                and notice["request"]["response_id"] == reply["body"]["id"]
                and self.node["http"].index(premature) < self.node["http"].index(notice) < self.node["http"].index(resolved)
                and resolved["body"]["state"] == final["state"] == "resolved"
                and final["id"] == opened["id"] and final["resolution_due_at"] == opened["resolution_due_at"],
                "complaint closed by author or without notice")

    def revised_scope(self):
        prior, revised, *reviews = self.node["http"][:8]
        frozen, package, sent = self.node["http"][8:11]
        version = frozen["body"]
        base = prior["body"]["versions"][0]
        callback = self.one("/webhooks/analyst-signatures", "POST")
        require(prior["body"]["review_case_id"] == package["body"]["review_case_id"]
                and base["id"] == revised["request"]["base_version_id"] != version["id"]
                and base["id"] in (self.ids["report"], self.ids.get("corrected_report"))
                and [r["actor"] for r in reviews if r["path"].endswith("/review")] ==
                ["analyst-reviewer", "compliance-reviewer"] * 2
                and all(r["status"] == 201 and r["request"]["disposition"] == "approve"
                        for r in reviews if r["path"].endswith("/review"))
                and frozen["path"] == "/report-versions/" + version["id"] + "/freeze"
                and version["state"] == "ready_to_sign" and version["decision_scope"]["decision_case_id"] == self.ids["decision"]
                and package["body"]["report_version_id"] == callback["request"]["report_version_id"] == version["id"]
                and sent["path"] == "/report-versions/" + version["id"] + "/signature"
                and sent["actor"] == "analyst-signer" and sent["status"] == 202
                and sent["body"]["id"] == callback["request"]["signature_request_id"]
                and sent["body"]["provider_session_ref"] == callback["request"]["provider_session_ref"]
                and all(version[k] == sent["request"][k] == callback["request"][k] != base[k]
                        for k in ("report_content_sha256", "bundle_manifest_sha256")),
                "reused an earlier review, signature or version")
        return version, callback

    def correction(self):
        version, callback = self.revised_scope()
        pub, new = self.ids["publication"], self.ids["replacement"]
        denied, linked = self.rows("/publications/" + pub + "/correction-links")
        deliveries = self.one("/deliveries")["body"]["items"]
        notice, = [r for r in deliveries if r["publication_id"] == pub and r["id"] != self.ids["delivery"]]
        replacement, = [r for r in deliveries if r["publication_id"] == new]
        original = self.one(f'/member/reports/{version["id"]}/access')["body"]
        old, = self.rows(f'/member/reports/{self.ids["report"]}/access')
        signature = self.event("report.signature_verified", report_version_id=version["id"])
        published = self.event("publication.created", publication_id=new, report_version_id=version["id"])
        # The next node reads the new publication before requesting its withdrawal.
        self.publication_origin(signature, published, callback, self.nodes["withdrawal"]["http"][0]["body"])
        for message in (notice, replacement):
            for state in ("queued", "accepted"):
                self.event("delivery.status_changed", publication_id=message["publication_id"],
                           delivery_id=message["id"], state=state)
        self.event("publication.corrected", publication_id=pub, replacement_publication_id=new,
                   replacement_report_version_id=version["id"])
        require(version["id"] == self.ids["corrected_report"] and callback["body"]["status"] == "accepted"
                and published["correlation_id"] == signature["correlation_id"] == callback["body"]["correlation_id"]
                and denied["actor"] == "analyst" and denied["status"] == 403 and denied["request"] == linked["request"]
                and linked["actor"] == "analyst-reviewer" and linked["body"]["state"] == "corrected"
                and linked["body"]["correction_publication_id"] == new
                and all(r["replaces_delivery_id"] == self.ids["delivery"] and r["customer_id"] == self.ids["customer"]
                        for r in (notice, replacement))
                and old["status"] == 403 and original["content_sha256"] == version["report_content_sha256"],
                "correction notification, signature or access")

    def withdrawal(self):
        path = "/publications/" + self.ids["replacement"]
        prior, read, final = self.rows(path)
        denied, original, repeated = self.rows(path + "/withdrawal")
        replay_pair(original, repeated)
        deliveries = self.one("/deliveries")["body"]["items"]
        delivered, = [item for item in deliveries if item["id"] == self.ids["delivery"]]
        access = self.rows(f'/member/reports/{self.ids["corrected_report"]}/access')
        feeds = self.rows("/member/feed")
        require(prior["body"]["state"] == "published" and denied["actor"] == "analyst" and denied["status"] == 403
                and original["actor"] == "compliance-supervisor" and original["version"] == prior["etag"]
                and original["request"] == denied["request"] and original["request"]["notify_recipients"] is True
                and read["body"]["state"] == final["body"]["state"] == "withdrawn"
                and read["body"]["version"] == final["body"]["version"] == prior["body"]["version"] + 1
                and delivered["state"] == "delivered" and delivered["publication_id"] == self.ids["publication"]
                and [r["actor"] for r in access] == [r["actor"] for r in feeds] == ["member-a", "member-b"]
                and all(r["status"] == 403 and r["body"]["code"] == "report_access_not_entitled" for r in access)
                and all(r["status"] == 200 for r in feeds) and not feeds[1]["body"]["items"]
                and [(r["publication_id"], r["state"]) for r in feeds[0]["body"]["items"]]
                == [(self.ids["publication"], "corrected")],
                "withdrawal erased history or left access open")
        self.event("publication.withdrawn", publication_id=self.ids["replacement"])

    def verify_foreign(self, row, actor, path):
        body = row["body"]
        require(row["actor"] == "foreign-" + actor and row["method"] == "GET" and row["path"] == path
                and row["status"] == body["status"] == 404 and body["code"] == "resource_not_found"
                and body["instance"] == "urn:longhao:correlation:" + str(UUID(body["correlation_id"]))
                and body["current_version"] is None
                and body["field_errors"] == [] and row["etag"] is None
                and set(body) == {"type", "title", "status", "detail", "instance", "code", "correlation_id",
                                  "retryable", "field_errors", "current_version"}
                and not any(v in json.dumps(body) for v in self.ids.values()), "foreign tenant disclosure")

    def isolation(self):
        rows = self.node["http"]
        for (actor, path), local, foreign in zip(tenant_reads(self.ids), rows[::2], rows[1::2], strict=True):
            require(local["actor"] == actor and local["path"] == path and local["method"] == "GET"
                    and local["status"] == 200, "missing authorized read")
            self.verify_foreign(foreign, actor, path)
        customer, contract, payment = [r["body"] for r in rows[::2]]
        require(customer["customer"]["id"] == contract["customer_id"] == payment["invoice"]["customer_id"]
                == self.ids["customer"] and customer["customer"]["tenant_id"] == TENANT
                and contract["id"] == payment["invoice"]["contract_id"] == self.ids["contract"]
                and payment["payment_id"] == self.ids["payment"] and payment["payment_state"] == "paid"
                and contract["application_id"] == payment["application_id"] == self.ids["application"],
                "unrelated protected records")
        require(all(same(self.node["after"][k], v) for k, v in self.node["before"].items()
                    if not k.endswith(".audit_events")), "read changed business state")

    def control(self):
        identifier = self.ids["aml"]
        case = "/aml/cases/" + identifier
        self.verify_foreign(self.rows(case)[1], "aml-supervisor", case)
        original = self.rows(case)[-1]["body"]
        review = self.sent["body"]["id"]
        released = self.rows("/aml/cases/" + review)[-1]["body"]
        require(self.one("/aml/payment-referrals", "POST")["request"]["original_payment_id"] == self.ids["payment"]
                and self.rows(case)[0]["status"] == 403
                and original["customer_id"] == self.ids["customer"] and original["application_id"] == self.ids["application"]
                and original["triggers"] == ["payment_exception"] and original["state"] == "rejected"
                and [r["request"]["decision"] for r in self.rows(case + "/decision")] == ["request_information", "deny"]
                and released["original_decision"]["case_id"] == identifier != review and released["state"] == "cleared"
                and released["original_decision"]["release_conditions"] and released["original_decision"]["decision"] == "deny"
                and self.one(f"/aml/cases/{review}/decision", "POST")["actor"] == "aml-supervisor",
                "wrong referral, restriction or release")

    def refund_effects(self, identifier, payment, contract):
        path = "/finance/refunds/" + identifier
        first, check = self.rows(path + "/execution")
        key = first["request"]["provider_idempotency_key"]
        approvals = self.one(path + "/approval", "POST")
        require(first["actor"] == check["actor"] == "refund-service" and approvals["actor"] == "finance-checker"
                and first["request"]["original_payment_id"] == payment
                and check["request"]["provider_idempotency_key"] == key
                and all(r["body"]["state"] == "reconciliation_required" for r in (first, check))
                and self.node["after"]["provider"] == [*self.node["before"]["provider"], key],
                "changed provider key or repeated submission")
        self.callbacks("refunds", "finance.refund_confirmed", refund_id=identifier, contract_id=contract,
                       original_payment_id=payment)
        impact, replay = [r["body"] for r in self.rows(path + "/impact")[-2:]]
        confirmed = self.event("finance.refund_confirmed", refund_id=identifier,
                               allocation_snapshot_id=impact["allocation_snapshot_id"])
        require(confirmed["aggregate_version"] == impact["refund"]["version"]
                and same(impact, replay) and impact["refund"]["id"] == identifier
                and impact["refund"]["original_payment_id"] == payment and impact["refund"]["contract_id"] == contract
                and impact["refund"]["customer_id"] == self.ids["customer"] and impact["journal"]["source_id"] == identifier,
                "wrong refund receipt or journal")
        return impact

    def refund(self):
        original, settlement = self.node["original"], self.node["settlement"]
        validate_settlement(settlement, self.context, original)
        identifier = self.ids["refund"]
        require(len(settlement["adjustments"]) == NODE_EFFECTS["refund"][0]["M12.adjustments"],
                "missing commission adjustment")
        for pair in settlement["adjustments"]:
            posted = pair["replies"][0]
            self.event("commission.adjustment_recorded", adjustment_id=posted["id"], refund_id=identifier,
                       original_entry_id=posted["original_entry_id"], original_recipient_id=posted["original_recipient_id"])
        impact = self.refund_effects(identifier, self.ids["payment"], self.ids["contract"])
        status = self.rows(f"/operations/recovery/{identifier}?kind=refund")
        require([r["body"]["state"] for r in status] == ["unknown", "unknown", "succeeded"]
                and all(r["body"]["lookup_key_sha256"] == original["after"]["key_sha256"] for r in status)
                and same(impact, settlement["samples"][0]["impact"]) and settlement["commission_run"] == self.ids["commission"]
                and same(self.rows(f"/commissions/refunds/{identifier}/trace")[-1]["body"], settlement["posted"])
                and [r["body"]["code"] for r in self.rows("/finance/refunds/preview")[:2]] ==
                ["refund_amount_exceeds_payment", "refund_contract_mismatch"], "wrong settlement or recovery")

    def rights(self):
        return [{r["contract_id"]: r["state"] for r in row["body"]["items"]}
                for row in self.rows(f'/customers/{self.ids["customer"]}/entitlements')]

    def non_submission(self):
        preview, made, approved, timeout, unknown, wrong, pending, paid, posted, again, final = self.node["http"]
        identifier = made["body"]["id"]
        path = "/finance/refunds/" + identifier
        key, amount = "absent-" + identifier, dict(amount="2", currency="TWD")
        ids = self.ids
        require([r["status"] for r in self.node["http"]] == [200, 201, 200, 503, 200, 409, 200, 202, 200, 202, 200]
                and preview["path"] == "/finance/refunds/preview" and made["path"] == "/finance/refunds"
                and made["request"] == dict(preview["request"], preview_sha256=preview["body"]["preview_sha256"])
                and all(r["actor"] == "finance-operator" for r in (preview, made, unknown, pending, posted, final))
                and approved["path"] == path + "/approval" and approved["actor"] == "finance-checker"
                and approved["request"]["decision"] == "approve" and approved["version"] == made["etag"] == '"1"'
                and approved["etag"] == timeout["version"] == '"2"' and unknown["path"] == path
                and unknown["etag"] == wrong["version"] == paid["version"] == pending["etag"] == '"3"'
                and [r["body"]["state"] for r in (made, approved, unknown, paid)] ==
                ["approval_pending", "approved", "submitted", "accounting_adjusted"]
                and all(r["body"]["id"] == identifier for r in (approved, unknown, paid))
                and all(r["customer_id"] == ids["customer"] and r["contract_id"] == ids["contract"]
                        and r["original_payment_id"] == ids["payment"] and r["requested_amount"] == amount
                        for r in (made["request"], made["body"], approved["body"], unknown["body"], paid["body"])),
                "unbound submission or approval")
        require(all(r["path"] == path + "/execution" and r["actor"] == "refund-service"
                    for r in (timeout, wrong, paid, again))
                and timeout["body"]["code"] == "refund_provider_timeout"
                and timeout["key"] == key == paid["key"] and timeout["request"] == dict(
                    approval_record_id=identifier, original_payment_id=ids["payment"],
                    provider_idempotency_key=key, last_provider_status="not_submitted")
                and wrong["request"]["provider_idempotency_key"] != key
                and wrong["body"]["code"] == "provider_idempotency_key_mismatch"
                and self.node["queries"] == [dict(key=key, result=None), dict(key=key, result="not_submitted")]
                and paid["request"] == dict(timeout["request"], last_provider_status="confirmed_absent"),
                "missing provider confirmation or changed recovery key")
        replay_pair(paid, again)
        event = self.event("finance.refund_confirmed", refund_id=identifier, contract_id=ids["contract"],
                           original_payment_id=ids["payment"], allocation_snapshot_id=posted["body"]["allocation_snapshot_id"])
        journal = posted["body"]["journal"]
        require(all(r["method"] == "GET" and r["path"] == path + "/impact" for r in (pending, posted, final))
                and pending["body"]["journal"] is None and same(pending["body"]["refund"], unknown["body"])
                and same(posted["body"]["refund"], paid["body"]) and same(posted["body"], final["body"])
                and paid["body"]["version"] == event["aggregate_version"]
                and journal["source_id"] == identifier == event["aggregate_id"]
                and sum(Decimal(line["debit"]["amount"]) for line in journal["lines"]) ==
                sum(Decimal(line["credit"]["amount"]) for line in journal["lines"]) == 2,
                "incorrect recovery readback")
        before, after = self.node["before"], self.node["after"]
        prior = {**before, "M14.refunds": before["M14.refunds"] + 1}
        require(key not in before["provider"] and after["provider"] == [*before["provider"], key],
                "unexpected provider submissions")
        for actual, expected in zip(self.node["samples"], (prior, prior, after, after), strict=True):
            require(actual.keys() == expected.keys() and all(same(actual[k], v) for k, v in expected.items()
                    if not k.endswith(".audit_events")), "unexpected recovery side effects")

    def termination(self):
        other, contract = self.ids["contract"], self.ids["second"]
        prior = {other: "active", contract: "active"}
        ended = {other: "active", contract: "revoked"}
        self.event("contract.terminated", customer_id=self.ids["customer"], contract_id=contract)
        identifier = self.ids["full_refund"]
        impact = self.refund_effects(identifier, self.ids["other_payment"], contract)
        lines = impact["journal"]["lines"]
        require(self.rights() == [prior, ended, ended] and self.final["state"] == "terminated"
                and self.rows(f"/contracts/{contract}")[-1]["body"]["state"] == "terminated"
                and impact["source"]["payment_state"] == "refunded"
                and Decimal(impact["source"]["earned_reversed"]["amount"]) == 0
                and [r["account_code"] for r in lines] == ["unearned_prepayment_liability", "tax_payable", "cash_refunded"]
                and sum(Decimal(r["debit"]["amount"]) for r in lines) ==
                sum(Decimal(r["credit"]["amount"]) for r in lines) ==
                Decimal(self.rows("/webhooks/refunds")[0]["request"]["amount"]["amount"]) == 1200,
                "termination changed unrelated rights or unbalanced refund")

    def check_duplicate_request(self, *, full):
        payment = self.ids["payment"]
        trace_path = f"/finance/payments/{payment}/trace"
        source, = [row["body"] for row in self.nodes["subscription"]["http"]
                   if row["path"] == trace_path and row["body"].get("payment_state") == "paid"]
        invoice = source["invoice"]
        line, = invoice["lines"]
        preview, rejected = self.node["http"][:2]
        draft, result = preview["request"], preview["body"]
        zero = dict(amount="0", currency="TWD")
        amount = invoice["total_amount"] if full else dict(amount="1", currency="TWD")
        allocation = dict(invoice_line_ref=line["invoice_line_id"], recognition_id=None,
                          unearned_amount=line["untaxed_service_amount"] if full else amount,
                          earned_reversal_amount=zero, tax_adjustment_amount=line["tax_amount"] if full else zero)
        require(preview["path"] == "/finance/refunds/preview" and rejected["path"] == "/finance/refunds"
                and preview["key"] != rejected["key"] and draft["reason_code"] == "duplicate_charge"
                and draft["customer_id"] == result["customer_id"] == self.ids["customer"]
                and draft["contract_id"] == result["contract_id"] == self.ids["contract"]
                and draft["original_payment_id"] == result["original_payment_id"] == payment
                and result["invoice_id"] == invoice["id"] and result["invoice_number"] == source["invoice_number"]
                and draft["requested_amount"] == result["requested_amount"] == amount
                and draft["allocations"] == result["allocations"] == [allocation]
                and draft["calculation_policy_version"] == result["calculation_policy_version"]
                and result["preview_sha256"] == canonical({k: v for k, v in result.items() if k != "preview_sha256"})
                and rejected["request"] == dict(draft, preview_sha256=result["preview_sha256"]),
                "wrong duplicate payment, allocation or preview")
        if full:
            rights = f'/customers/{self.ids["customer"]}/entitlements'
            prior, = [r["body"]["items"] for r in self.nodes["subscription"]["http"] if r["path"] == rights]
            require(source["original_payment"] == result["available_payment_amount"] == amount
                    and source["refunded"] == zero and source["recognitions"] == []
                    and same(self.one(trace_path)["body"], source)
                    and len(prior) == 1 and prior[0]["state"] == "active"
                    and prior[0]["contract_id"] == self.ids["contract"] and prior[0]["customer_id"] == self.ids["customer"]
                    and same(self.one(rights)["body"]["items"], prior),
                    "duplicate check changed original payment or service")

    def duplicate_charge(self):
        self.check_duplicate_request(full=True)

    def dispute(self):
        self.check_duplicate_request(full=False)
        payment = self.ids["payment"]
        first, again = self.rows("/webhooks/payments")
        require(first["request"] == again["request"] and first["request"]["payment_intent_id"] == payment
                and first["request"]["status"] == "disputed" and first["body"]["status"] == "accepted"
                and again["body"]["status"] == "duplicate"
                and self.one(f"/finance/payments/{payment}/trace")["body"]["payment_state"] == "disputed"
                and self.rights() == [{self.ids["contract"]: "active", self.ids["second"]: "revoked"}],
                "duplicate or dispute changed service")

    def material(self):
        initial = self.nodes["registration"]["http"][0]
        allowed, denied = self.rows("/compliance/service-gates")
        require(initial["path"] == allowed["path"] and initial["body"]["items"]
                and all(v["company_status"] == "TBD" and not v["customer_display_allowed"]
                        and not v["service_activation_allowed"] for v in initial["body"]["items"])
                and allowed["actor"] == "entitlement-service" and allowed["status"] == 200
                and {v["service_scope"] for v in initial["body"]["items"]} ==
                {v["service_scope"] for v in allowed["body"]["items"] if v["company_status"] == "approved"}
                and denied["actor"] == "member-a" and denied["status"] == 403, "invalid company gate")
        original = self.one("/compliance/materials", "POST")["body"]
        path = "/compliance/materials/" + original["id"]
        final = self.one(path)["body"]
        past, current = final["versions"]
        decisions = self.rows(path + "/decisions")
        unapproved, old, sent, again = self.rows(path + "/uses")
        replay_pair(sent, again)
        use, = final["uses"]
        require([r["request"]["decision"] for r in decisions] == ["return", "approve"]
                and all(r["actor"] == "compliance-reviewer" and r["status"] == 200 for r in decisions)
                and all(r["status"] == 409 and r["body"]["code"] == "COMPLIANCE_EFFECTIVE_VERSION_REQUIRED"
                        and r["request"]["revision_sha256"] == past["revision_sha256"] for r in (unapproved, old))
                and past["state"] == "returned" and current["state"] == "approved"
                and final["effective_revision"] == use["revision"] == 2
                and use["revision_sha256"] == current["revision_sha256"] == sent["request"]["revision_sha256"]
                and use["source_ref"] == "campaign:" + self.ids["payment"], "unapproved material or repeated use")

    def departure(self):
        version, callback = self.revised_scope()
        prior, submit, refused, returned, interim, _, proposal, decision, result, denied = self.node["http"][11:21]
        retry, final = self.node["http"][-2:]
        require(callback["body"]["status"] == "quarantined" and retry["status"] == 403
                and retry["body"]["code"] == "PRINCIPAL_NOT_ALLOWED" and retry["actor"] == "analyst-signer"
                and final["body"]["id"] == version["id"] and final["body"]["state"] == "ready_to_sign"
                and final["body"]["signature_id"] is None, "departed signer retained authority")
        original, actual = prior["body"]["staff"], result["body"]["staff"]
        change = decision["body"]
        require(submit["request"]["kind"] == proposal["request"]["kind"] == change["kind"] == "departure"
                and refused["status"] == denied["status"] == 403 and refused["body"]["code"] == "PEOPLE_MAKER_CHECKER"
                and returned["body"]["state"] == "returned" and returned["body"]["id"] == submit["body"]["id"]
                and original["employment"] == interim["body"]["staff"]["employment"] == "active"
                and proposal["body"]["id"] == change["id"] and change["state"] == "approved"
                and change["maker_id"] != change["checker_id"] and decision["actor"] == "hr-supervisor"
                and change["staff_id"] == actual["staff_id"] == original["staff_id"]
                and change["effective_at"] <= change["decided_at"] and actual["employment"] == "departed"
                and denied["actor"] == "analyst-signer" and denied["body"]["code"] == "PEOPLE_STAFF_REQUIRED",
                "departure, effective time or authorization")

    def audit(self):
        control = self.one("/audit/control-exceptions", "POST")
        plan = self.one("/audit/plans", "POST")
        path = "/audit/plans/" + plan["body"]["id"]
        final = self.one(path)["body"]
        finding, = final["findings"]
        review = self.rows(path + "/findings/" + finding["id"] + "/review")
        require(control["request"]["description"].endswith(self.ids["payment"])
                and plan["request"]["scopes"][0]["aggregate_id"] == control["body"]["id"]
                and final["samples"] and final["workpapers"] and finding["state"] == "closed"
                and [r["status"] for r in review] == [200, 403, 200]
                and [r["actor"] for r in review] == ["audit-reviewer", "audit-finance-owner", "audit-reviewer"]
                and [r["decision"] for r in finding["reviews"]] == ["return", "close"]
                and finding["reviews"][0]["unmet_conditions"] and finding["reviews"][-1]["recheck_sample_ids"]
                and len(finding["submissions"]) == 2 and all(
                    row["submission_sha256"] == submission["sha256"]
                    for row, submission in zip(finding["reviews"], finding["submissions"], strict=True)),
                "missing independent recheck")


def journey_checks(context, world):
    """Compute violations at capture and again offline. A changed finding is invalid evidence."""
    source = JourneyEvidence(context, world)
    violations = {}
    for name, node in source.nodes.items():
        if "failure" in node:
            error = node["failure"]
            violations[name] = f'{error["kind"]} at {error["source"]}:{error["line"]}'
        else:
            try:
                source.check(name)
            except (KeyError, IndexError, TypeError, ValueError, AttributeError, ArithmeticError) as error:
                violations[name] = str(error) or type(error).__name__
    return violations


def journey_subject(key, body, ref, world):
    """Use the resource fields. A UUID appearing in unrelated text proves nothing."""
    ids = world["ids"]
    if key == "E2E-01":
        return body["customer"]["id"] == ids["customer"] == ref and body["customer"]["tenant_id"] == TENANT
    if key == "E2E-02":
        publication, = [r for r in body["items"] if r["id"] == ref]
        replacement, = [r for r in body["items"] if r["id"] == ids["replacement"]]
        return (publication["report_version_id"] == ids["report"] and publication["state"] == "corrected"
                and publication["correction_publication_id"] == replacement["id"]
                and replacement["report_version_id"] == ids["corrected_report"] and replacement["state"] == "withdrawn"
                and publication["tenant_id"] == TENANT)
    if key == "E2E-05":
        refund = body["refund"]
        return (refund["id"] == body["journal"]["source_id"] == ref and refund["contract_id"] == ids["second"]
                and refund["customer_id"] == ids["customer"] and refund["original_payment_id"] == ids["other_payment"])
    if key == "E2E-07":
        entry, = [r for r in body["items"] if r["id"] == ref]
        return entry["kind"] == "refund" and entry["state"] == "succeeded"
    if key == "E2E-03":
        record = body["opportunity"]
        # E2E-05 disputes this payment *after* the E2E-03 drilldown. The
        # browser must show the resulting change without rewriting the award.
        nodes = world["nodes"]
        paid = "dispute" not in nodes
        claim = nodes["contribution"]["http"][-1]["body"]["conversion"]
        linked = (record["state"] == "converted" and body["conversion"]["id"] == claim["id"]
                  and body["conversion"]["state"] == "approved"
                  and body["conversion"]["finance_transaction_ref"] == ids["payment"]
                  and body["conversion_progress"] == dict(accepted=True, paid=paid, active=paid)
                  and (paid or nodes["dispute"]["http"][-2]["body"]["payment_state"] == "disputed"))
    elif key == "E2E-04":
        record = body
        linked = record["linked_contract_id"] == ids["contract"] and record["state"] == "resolved"
    else:
        record = body
        linked = record["application_id"] == ids["application"] and record["state"] == "rejected"
    return linked and record["id"] == ref and record["customer_id"] == ids["customer"] and record["tenant_id"] == TENANT


def journey_text(key, body, ref):
    if key == "E2E-01":
        return body["customer"]["display_name"]
    if key == "E2E-02":
        original, = [row for row in body["items"] if row["id"] == ref]
        return "報告版本 " + original["report_version_id"]
    if key == "E2E-03":
        return "成交已由契約與歸屬覆核確認。"
    if key == "E2E-04":
        return body["subject"]
    return {"E2E-05": "退款 ", "E2E-06": "案件 ", "E2E-07": ""}[key] + ref


def journey_browser(folder, context, world, evidence, code):
    raw = artifact(folder, "journeys.json")
    trace = decode(raw)
    evidence["journeys.json"] = digest(raw)
    edge = context["channel"] == "msedge"
    views = journey_views(context["selected"], world["ids"])
    require(same(trace["binding"], context) and trace["platform"] in ("linux", "darwin", "win32")
            and trace["os_version"] and trace["headed"] is edge and (not edge or trace["platform"] == "win32")
            and list(trace["journeys"]) == list(views), "wrong journey browser run")
    failures, seen, version = {}, set(), None
    originals = {r["correlation"]: r["sha256"] for r in world["browser"]}
    require(len(originals) == len(world["browser"]), "duplicate browser observations")
    for key, view in views.items():
        check = trace["journeys"][key]
        require(same(check["view"], view) and "skip" not in check and "skipped" not in check, "wrong journey view")
        if "failure" in check:
            require(check["failure"] in ("timeout", "interaction"), "invalid browser interruption")
            failures[key] = check["failure"]
            continue
        require(same(check["errors"], 0), "journey browser errors")
        phases = ((w, p) for w in WIDTHS for p in ("navigate", "reload"))
        for (width, phase), step in zip(phases, check["steps"], strict=True):
            http = step["http"]
            correlation = http["correlation"]
            name = f"{key}-{width}-{phase}.png"
            evidence[name] = screenshot(folder, name, width)
            require(correlation not in seen and originals.get(correlation) == canonical(http)
                    and http["actor"] == view["actor"] and http["method"] == "GET" and http["path"] == view["path"]
                    and http["status"] == 200 and journey_subject(key, http["body"], view["ref"], world)
                    and step["rendered"] == journey_text(key, http["body"], view["ref"])
                    and step["entry"] == view["entry"] and step["navigation"] == step["phase"] == phase
                    and step["focus"] not in ("", "BODY") and step["sha256"] == evidence[name]
                    and step["width"] == width and step["height"] == 900 and step["locale"] == "zh-TW"
                    and step["timezone"] == "Asia/Taipei" and step["brand"] == ("Microsoft Edge" if edge else "Google Chrome")
                    and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", step["version"]) and version in (None, step["version"])
                    and "skip" not in step and "skipped" not in step, "mixed browser original or reload")
            version = step["version"]
            seen.add(correlation)
    require(code == int(bool(failures)), "journey browser exit mismatch")
    return failures


def apply_journeys(folder, context, cases, commands, problem):
    selected = [r for r in cases if r["case_id"] in context["selected"]]
    for case in selected:
        key = case["case_id"]
        case.update(test_id="journeys.mjs::" + key, scope="journey", reason=problem or "awaiting originals",
                    nodes=[dict(name=name, result="NOT_RUN") for name in JOURNEYS[key]])
    if problem and not (folder / "journeys-world.json").is_file():
        return
    raw = artifact(folder, "journeys-world.json")
    world = decode(raw)
    evidence = {"journeys-world.json": digest(raw)}
    violations = journey_checks(context, world)
    require(same(violations, world["violations"]), "journey validation differs from capture")
    failures = {} if problem else journey_browser(folder, context, world, evidence, commands["journeys"])
    views = journey_views(context["selected"], world["ids"])
    for case in selected:
        key = case["case_id"]
        failed = []
        for row in case["nodes"]:
            name = row["name"]
            node = world["nodes"][name]
            row.update(result="PASS", exchanges=len(node["http"]), sha256=node["digest"],
                       before=node["before"], after=node["after"])
            if name in violations:
                row.update(result="FAIL" if node["http"] else "BLOCKED", reason=violations[name])
                if node["http"]:
                    failed.append(name + " " + violations[name])
            elif name == "duplicate_charge" and node["http"][1]["body"]["code"] == "duplicate_payment_unverified":
                row.update(result="BLOCKED", reason="UX5-REFUND: no historical double capture through the synthetic HTTP provider")
        require(key in views or any(n["result"] != "PASS" for n in case["nodes"]), "missing browser subject")
        if world["failures"]:
            failed.append("synthetic event relay failed")
        # The synthetic host and browser were ready before visit(). Missing
        # a required response or target in an attempted step is a failure.
        if key in failures:
            failed.append("browser " + failures[key])
        blockers = [n["reason"] for n in case["nodes"] if n["result"] == "BLOCKED"]
        if problem:
            blockers.append(problem)
        if key == "E2E-03" and "opportunity" not in violations:
            workspace = world["nodes"]["opportunity"]["http"][-1]
            if workspace["status"] == 404 or not workspace["body"].get("quote"):
                blockers.append(f"UX5-PRICING: no authoritative quote at {workspace['path']} ({workspace['status']})")
        if key == "E2E-07" and context["persistence_mode"] == "memory":
            blockers.append("UX5-OPS: memory fixture cannot prove cross-process restart or outstanding website notices")
        result = "FAIL" if failed else "BLOCKED" if blockers else "PASS"
        case["blockers"] = blockers
        case.update(entry=views.get(key, {}).get("entry"), result=result, executed=int(result != "BLOCKED"),
                    reason=", ".join(failed + blockers) or "synthetic journey verified",
                    evidence={k: v for k, v in evidence.items() if k.startswith(("journeys", key))})


if __name__ == "__main__":
    sys.exit(main())
