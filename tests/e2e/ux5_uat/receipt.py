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
    paths = [HERE / name for name in ("receipt.py", "browser.mjs", "run.py")]
    for path in paths + [PLAN / name for name in SOURCES]:
        expected = git("show", f"{tool_sha}:{path.relative_to(ROOT).as_posix()}")
        require(not path.is_symlink() and path.read_bytes() == expected, f"modified {path.name}")
    fixture = git("show", f"{product_sha}:{FIXTURE}")
    context = dict(product_sha=product_sha, tool_sha=tool_sha, run_id=run_id, tenant_id=TENANT,
                   channel=channel, negative=negative, fixture_sha256=digest(fixture),
                   design_sha=DESIGN, source_sha256={k: digest(v) for k, v in raw.items()},
                   provider_mode="synthetic", persistence_mode="memory")
    return context, ledger(raw)
