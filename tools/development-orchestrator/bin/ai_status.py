#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from contextlib import contextmanager, suppress
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, NamedTuple

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

STATUS_AUTHORITY_VERSION = "2026-08-02.v1"
STATUS_AUTHORITY_HANDSHAKE = "ORCH-STATUS-AUTHORITY-003"

ROOT = Path(
    os.environ.get("AI_STATUS_ROOT")
    or os.environ.get("ORCH_STATUS_ROOT")
    or Path(__file__).resolve().parents[3]
).resolve()

_SCRIPT_DIR = Path(__file__).resolve().parent
_TOOL_ROOT = _SCRIPT_DIR.parent
if str(_TOOL_ROOT) not in sys.path:
    sys.path.insert(0, str(_TOOL_ROOT))

from control_plane.usecases.task_board_commands import (  # noqa: E402
    TaskBoardCommandExecutor,
    TaskBoardCommandRuntime,
    _temporary_environ,
)
from control_plane.infra.review_source import _source_independent, task_is_dispatch_eligible_for_agent
from control_plane.domain.task_records import same_engineering_assignment, validate_task_eligibility
from control_plane.domain.worker_lifecycle import is_active_worker
from control_plane.domain.handoff_context import validate_next_text
from control_plane.domain.dispatch_policy import (
    FAILED_EVIDENCE_CI_STATUSES,
    FAILED_EVIDENCE_DELIVERY_FIELDS,
    FAILED_EVIDENCE_DISPATCH_PREFIX,
    FAILED_EVIDENCE_HOLD_FIELDS,
    engineering_continuation,
    current_engineering_continuation,
    development_receipt,
    dependencies_satisfied,
    failed_evidence_continuation_snapshot,
    failed_evidence_dispatch_generation,
    failed_evidence_submission,
    is_failed_evidence_request,
    parse_timestamp,
    pending_acceptance_review,
    reopened_with_new_reviewer,
    resolve_agent_name,
    review_request_snapshot,
    unsettled_failed_evidence_history_entry,
)
from control_plane.infra.task_board_repo import parse_single_object  # noqa: E402
from control_plane.infra.approval_repo import ApprovalRepository
from control_plane.infra.runtime_repo import (
    has_forgotten_runs,
    read_state_document,
    refuse_incomplete_state,
    run_was_dropped,
    runtime_state_lock,
    state_file_existed,
    worker_delivery_unverified,
)
from control_plane.usecases.acceptance_collection_transfer import (  # noqa: E402
    OwnerTransfer,
    _attribute_runs,
    _is_settled_review,
    _may_still_act,
    _named_tasks,
    _source_author_conflict,
    acceptance_review_handover_block,
    acceptance_transfer_block,
    append_log_entry,
    claim_snapshot,
    collection_branch,
    collection_was_transferred,
    delivery_is_merged,
    evidence_of_another_commit,
    guard_acceptance_review_handover,
    guard_acceptance_transfer,
    merge_contains_candidate,
    prepare_owner_transfer,
    prepare_reviewer_handover,
    reviewed_by,
    worked_on_it,
)
from control_plane.usecases.write_scope_transfer import _jsonl_text, _resolve_runtime_guard_paths, _run_lease  # noqa: E402
from control_plane.domain.unblock_resolution import (  # noqa: E402
    MERGED_RUNTIME_ACCEPTANCE_READY,
    merged_acceptance_resume_identity,
    parent_resume_blocker,
)
from control_plane.domain.chair_policy import (  # noqa: E402
    CANDIDATE_CI_RECOVERED,
    CANDIDATE_CI_RECOVERY_IDENTITY_KEYS,
    open_blocker_fingerprint,
)


STATUS_FILE = ROOT / "ai-status.json"
LOG_FILE = ROOT / "ai-activity-log.jsonl"
TASK_ARCHIVE_FILE = ROOT / "ai-task-archive.jsonl"
CURRENT_WORK_FILE = ROOT / "current-work.md"
DASHBOARD_DIR = ROOT / "tools" / "development-orchestrator" / "dashboard"

KNOWN_AGENTS = {
    "Claude": {
        "capability_lane": ["governance-review", "architecture-arbitration", "control-plane"],
        "default_branch": "feat/claude-governance-review",
        "target_workload": 15,
    },
    "Claude2": {
        "capability_lane": ["integration", "api-implementation", "adapter-execution", "acceptance"],
        "default_branch": "feat/claude2-integration-slices",
        "target_workload": 20,
    },
    "Gemini": {
        "capability_lane": ["runtime-packaging", "ci-cd", "infra", "worker-ops"],
        "default_branch": "feat/gemini-runtime-infra",
        "target_workload": 20,
    },
    "Gemini2": {
        "capability_lane": ["runtime-packaging", "ci-cd", "infra", "worker-ops"],
        "default_branch": "feat/gemini2-runtime-infra",
        "target_workload": 20,
    },
    "Codex": {
        "capability_lane": ["contracts", "schema", "state-system", "acceptance"],
        "default_branch": "feat/codex-phase1-architecture",
        "target_workload": 30,
    },
    "Codex2": {
        "capability_lane": ["contracts", "schema", "state-system", "acceptance"],
        "default_branch": "feat/codex2-parallel-worker",
        "target_workload": 15,
    },
    "Copilot": {
        "capability_lane": ["research-ingest", "external-search", "spec-review", "critique"],
        "default_branch": "feat/copilot-spec-critique",
        "target_workload": 15,
    },
    "Pi": {
        "capability_lane": ["api-implementation", "contracts", "schema", "acceptance"],
        "default_branch": "feat/pi-parallel-worker",
        "target_workload": 15,
    },
    "Antigravity": {
        "capability_lane": ["spec-review", "acceptance", "api-implementation", "critique"],
        "default_branch": "feat/antigravity-review",
        "target_workload": 15,
    },
    "Antigravity2": {
        "capability_lane": ["spec-review", "acceptance", "api-implementation", "critique"],
        "default_branch": "feat/antigravity2-review",
        "target_workload": 0,
    },
}

STATUS_LABELS = {
    "backlog": "backlog",
    "todo": "todo",
    "in_progress": "in_progress",
    "review": "review",
    "integrating": "integrating",
    "acceptance": "acceptance",
    "blocked": "blocked",
    "done": "done",
}

VALID_EXECUTION_MODES = {
    "discussion_planning",
    "supervisor_managed_execution",
}

DEPENDENCY_DONE_STATUSES = {"done"}
EXTERNAL_TASK_PREFIXES = {"OC", "RS", "LP", "OSS", "SPIKE"}
FIRST_PROMPT_PRIORITY = [
    "AI_COLLABORATION_GUIDE.md",
    "ai-status.json",
    "current-work.md",
    "SUPERVISOR_OPERATING_MODEL.md",
    "MULTI_LLM_CONSENSUS_WORKFLOW.md",
    "PHASE1_DISCUSSION_ASSIGNMENTS.md",
    "CANONICAL_DOCUMENT_MAP.md",
    "phase1_prd_detailed_v1.md",
    "phase1_system_analysis_v1.md",
    "phase1_service_contracts_v1.md",
    "phase1_migration_plan_v1.md",
]
OPTIONAL_CURRENT_WORK_REFERENCES = (
    ("SUPERVISOR_OPERATING_MODEL.md", "Supervisor operating model"),
    ("MULTI_LLM_CONSENSUS_WORKFLOW.md", "Consensus workflow"),
    ("PHASE1_DISCUSSION_ASSIGNMENTS.md", "Discussion assignments"),
    ("LLM_READOUT_TEMPLATE.md", "Readout template"),
    ("LLM_CROSS_REVIEW_TEMPLATE.md", "Cross-review template"),
    ("PHASE1_CONSENSUS_PACKET_TEMPLATE.md", "Consensus packet template"),
    ("CANONICAL_DOCUMENT_MAP.md", "Canonical map"),
    ("PHASE1_OPEN_QUESTIONS.md", "Open questions"),
)
NON_CANONICAL_LAYER_FILES = {
    "ai-activity-log.jsonl",
    "current-work.md",
    "tools/development-orchestrator/dashboard/index.html",
}
LOG_ENTRY_START_RE = re.compile(r'(?=\{"(?:ts|timestamp)"\s*:)')


def _jsonl_lock_path(path: Path) -> Path:
    return path.with_name(f".{path.name}.lock")


@contextmanager
def _hold_jsonl_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = _jsonl_lock_path(path).open("a+", encoding="utf-8")
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        # What was written stays written. Failing here would report otherwise.
        with suppress(OSError):
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        with suppress(OSError):
            handle.close()


def _append_jsonl_line(path: Path, line: str) -> None:
    """Append one entry as a line of its own, or raise and leave none of it."""
    with _hold_jsonl_lock(path):
        append_log_entry(path, line.encode("utf-8"))


def _normalize_log_entry(entry: dict[str, Any]) -> dict[str, Any]:
    if "ts" not in entry and entry.get("timestamp"):
        entry["ts"] = entry["timestamp"]
    if "message" not in entry and entry.get("summary"):
        entry["message"] = entry["summary"]
    if "type" not in entry and entry.get("action"):
        entry["type"] = entry["action"]
    return entry


def _decode_log_line(line: str) -> list[dict[str, Any]]:
    cleaned = line.replace("\x00", "").strip()
    if not cleaned:
        return []
    try:
        entry = json.loads(cleaned)
        return [_normalize_log_entry(entry)] if isinstance(entry, dict) else []
    except json.JSONDecodeError:
        starts = [match.start() for match in LOG_ENTRY_START_RE.finditer(cleaned)]
        if not starts:
            return []
        starts.append(len(cleaned))
        entries: list[dict[str, Any]] = []
        for index, start in enumerate(starts[:-1]):
            fragment = cleaned[start:starts[index + 1]].strip()
            try:
                entry = json.loads(fragment)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                entries.append(_normalize_log_entry(entry))
        return entries


def default_canonical_document_layers() -> dict[str, list[str]]:
    layers = _project_profile().get("canonical_document_layers")
    if layers:
        return {str(k): [str(x) for x in v] for k, v in layers.items()}
    return {
        "L0 Collaboration": [
            "AI_COLLABORATION_GUIDE.md",
            "ai-status.json",
        ],
        "L1 Product Truth": [
            "phase1_system_analysis_v1.md",
            "docs/02-architecture/phase1-operational-sa-gap-supplement-20260429.md",
            "phase1_prd_detailed_v1.md",
            "phase1_service_contracts_v1.md",
            "phase1_migration_plan_v1.md",
        ],
        "L1.5 Accepted System Design Decisions": [
            "docs/01-decisions/SD-DP-20260422-001-phase1-entry-and-receipt-topology.md",
            "docs/01-decisions/SD-DP-20260422-002-identity-cutover-topology.md",
            "docs/01-decisions/SD-DP-20260422-003-design-truth-supersession-rule.md",
            "docs/01-decisions/SD-DP-20260429-001-plane-separation-auth-matrix.md",
            "docs/02-architecture/phase1-operational-system-design-blueprint-20260429.md",
        ],
        "L2 Execution Rules": [
            "phase1_llm_dev_pack_extracted/phase1_llm_dev_pack/README.md",
            "phase1_llm_dev_pack_extracted/phase1_llm_dev_pack/00_source_of_truth_and_glossary.md",
            "phase1_llm_dev_pack_extracted/phase1_llm_dev_pack/01_decision_tables.md",
            "phase1_llm_dev_pack_extracted/phase1_llm_dev_pack/02_acceptance_scenarios_gherkin.md",
            "phase1_llm_dev_pack_extracted/phase1_llm_dev_pack/03_api_examples_and_error_contracts.md",
            "phase1_llm_dev_pack_extracted/phase1_llm_dev_pack/05_engineering_conventions_and_ai_dev_playbook.md",
            "phase1_db_migration_extracted/README.md",
        ],
    }


def flatten_canonical_document_layers(layers: dict[str, list[str]]) -> list[str]:
    flattened: list[str] = []
    for documents in layers.values():
        for document in documents:
            if document not in flattened:
                flattened.append(document)
    return flattened


def sync_canonical_document_metadata(state: dict[str, Any]) -> None:
    default_layers = default_canonical_document_layers()
    layers = state.get("canonical_document_layers")
    if not isinstance(layers, dict) or not layers:
        layers = default_layers
    else:
        normalized_layers: dict[str, list[str]] = {}
        for key, value in layers.items():
            if isinstance(value, list):
                normalized_layers[str(key)] = [
                    str(item)
                    for item in value
                    if str(item).strip() and str(item) not in NON_CANONICAL_LAYER_FILES
                ]
        if not normalized_layers:
            normalized_layers = default_layers
        merged_layers: dict[str, list[str]] = {}
        for key, documents in default_layers.items():
            merged_layers[key] = list(documents)
            for document in normalized_layers.get(key, []):
                if document not in merged_layers[key]:
                    merged_layers[key].append(document)
        for key, documents in normalized_layers.items():
            if key not in merged_layers:
                merged_layers[key] = list(documents)
        layers = merged_layers
    state["canonical_document_layers"] = layers
    state["canonical_files"] = flatten_canonical_document_layers(layers)


def canonical_file_set(state: dict[str, Any]) -> set[str]:
    sync_canonical_document_metadata(state)
    return {
        str(item)
        for item in state.get("canonical_files", [])
        if str(item).strip()
    }


def canonical_tier_labels(state: dict[str, Any]) -> list[str]:
    sync_canonical_document_metadata(state)
    layers = state.get("canonical_document_layers", {})
    return [f"`{name}`" for name in layers]


def human_join(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"


def build_onboarding_prompt(state: dict[str, Any]) -> str:
    canonical_files = canonical_file_set(state)
    prompt_files = [
        item
        for item in FIRST_PROMPT_PRIORITY
        if item in canonical_files or (ROOT / item).exists()
    ]
    if not prompt_files:
        prompt_files = FIRST_PROMPT_PRIORITY[:3]

    parts = [f"Read {human_join(prompt_files)} first."]
    parts.append("Use current-work.md only as a human summary view.")
    parts.append("Use ai-activity-log.jsonl only when you need recent history.")
    parts.append("Treat generated views as derived from machine-readable state.")
    if state.get("execution_mode") == "discussion_planning":
        discussion_artifacts = state.get("discussion_artifacts", {})
        starter_draft = discussion_artifacts.get(
            "starter_draft",
            "docs/02-architecture/consensus/phase1/starter-draft.md",
        )
        parts.append(
            "Before implementation fan-out, submit a structured readout covering non-negotiables, source of truth, "
            "state machine constraints, open questions, and implementation impact."
        )
        parts.append(
            f"Use {starter_draft} as the shared working draft, "
            "LLM_READOUT_TEMPLATE.md for your readout, and LLM_CROSS_REVIEW_TEMPLATE.md for cited review rounds."
        )
        parts.append("Do not create supervisor tasks until the consensus packet is accepted by the human.")
    else:
        parts.append("Follow the canonical lifecycle backlog/todo -> in_progress -> review -> integrating -> acceptance -> done.")
        parts.append("Use tools/development-orchestrator/bin/ai-status.sh for every state change.")
    return " ".join(parts)


def read_repo_text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def has_required_snippets(path: str, snippets: list[str]) -> tuple[bool, list[str]]:
    full_text = read_repo_text(path)
    missing = [snippet for snippet in snippets if snippet not in full_text]
    return not missing, missing


def build_doc_sync_audit_report(state: dict[str, Any]) -> tuple[bool, list[str]]:
    checks = [
        (
            "Operational execution packet cites both accepted operational supplements",
            "docs/03-runbooks/phase1-operational-blueprint-execution-packet-20260429.md",
            [
                "docs/02-architecture/phase1-operational-sa-gap-supplement-20260429.md",
                "docs/02-architecture/phase1-operational-system-design-blueprint-20260429.md",
            ],
        ),
        (
            "Execution task board records the operational packet -> ai-status materialization path",
            "docs/03-runbooks/execution-next-wave-task-board.md",
            [
                "docs/03-runbooks/phase1-operational-blueprint-execution-packet-20260429.md",
                "materialized into `ai-status.json`",
                "`OPX-ID-*`",
                "`OPX-MD-*`",
                "`OPX-IN-*`",
                "`OPX-DP-*`",
                "`OPX-CM-*`",
                "`OPX-GV-*`",
            ],
        ),
        (
            "Canonical map links the controlled sync path from supplements to packet, task board, and code-backed audit",
            "CANONICAL_DOCUMENT_MAP.md",
            [
                "docs/01-decisions/SD-DP-20260429-001-plane-separation-auth-matrix.md",
                "## 6. Controlled Sync Path",
                "docs/03-runbooks/phase1-operational-blueprint-execution-packet-20260429.md",
                "docs/03-runbooks/execution-next-wave-task-board.md",
                "docs/00-context/current-system-blueprint-alignment-audit-20260421.md",
            ],
        ),
        (
            "Docs index exposes one entry point for truth docs, packets, and audits",
            "docs/README.md",
            [
                "docs/01-decisions/SD-DP-20260429-001-plane-separation-auth-matrix.md",
                "## Decision-To-Backlog Sync Path",
                "CANONICAL_DOCUMENT_MAP.md",
                "docs/03-runbooks/phase1-operational-blueprint-execution-packet-20260429.md",
                "docs/00-context/current-system-blueprint-alignment-audit-20260421.md",
            ],
        ),
    ]

    lines = ["Decision-to-backlog/code-to-doc sync audit"]
    success = True
    for label, path, snippets in checks:
        ok, missing = has_required_snippets(path, snippets)
        if ok:
            lines.append(f"OK   {label} [{path}]")
            continue
        success = False
        lines.append(f"FAIL {label} [{path}]")
        for snippet in missing:
            lines.append(f"  missing: {snippet}")

    sync_canonical_document_metadata(state)
    expected_canonical = {
        "docs/02-architecture/phase1-operational-sa-gap-supplement-20260429.md",
        "docs/02-architecture/phase1-operational-system-design-blueprint-20260429.md",
        "docs/01-decisions/SD-DP-20260429-001-plane-separation-auth-matrix.md",
    }
    canonical_files = canonical_file_set(state)
    missing_canonical = sorted(expected_canonical - canonical_files)
    if missing_canonical:
        success = False
        lines.append("FAIL Canonical document layers are missing operational supplements/decisions in ai-status metadata")
        for path in missing_canonical:
            lines.append(f"  missing: {path}")
    else:
        lines.append("OK   Canonical document layers include the operational supplements and accepted decision layer [ai-status.json]")

    return success, lines


def integration_trunk() -> str:
    """The branch a merged candidate must be reachable from."""
    for name in ("config.local.json", "config.json"):
        path = ROOT / ".orchestrator" / name
        try:
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            branch = ((data.get("github_bus") or {}) if isinstance(data, dict) else {}).get(
                "default_branch"
            )
            if branch:
                return str(branch)
        except (OSError, ValueError):
            continue
    return "dev"


def merge_reachability(commit_hash: str) -> str:
    """Is `commit_hash` reachable from the integration trunk?

    Returns `verified`, `unreachable`, or `unknown`.

    Recording a commit is not the same as landing it. Twenty of fifty recorded
    delivery SHAs were not ancestors of `dev` -- most from squash-merge, which
    rewrites the SHA, but at least one task was `done` with nothing on any
    branch. `git_commit_exists` cannot tell those apart: a commit on a deleted
    branch still exists as an object.

    `unknown` is a real answer and must not be treated as failure. The trunk ref
    is often absent in a worker's worktree, and blocking a completion on a ref
    that was simply never fetched would stall the fleet for a bookkeeping check.
    """
    sha = commit_hash.strip()
    if not sha or sha == "not_applicable":
        return "unknown"
    trunk = integration_trunk()
    for ref in (f"origin/{trunk}", trunk):
        probe = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            cwd=str(ROOT), text=True, capture_output=True,
        )
        if probe.returncode != 0:
            continue
        if not git_commit_exists(sha):
            return "unknown"
        result = subprocess.run(
            ["git", "merge-base", "--is-ancestor", sha, ref],
            cwd=str(ROOT), text=True, capture_output=True,
        )
        return "verified" if result.returncode == 0 else "unreachable"
    return "unknown"


def resolve_full_commit_sha(commit_hash: str) -> str | None:
    """Resolve any commit-ish to its full 40-character SHA, or None.

    `git rev-parse --verify` accepts abbreviations, and for years this module
    only asked it whether the commit existed and then stored whatever string
    the caller happened to pass. On 2026-09-16 a handoff passed a 9-character
    SHA, so `candidate_sha` was recorded as `e343eb582` while GitHub reports
    `headRefOid` as the full 40 characters. Every downstream comparison is an
    exact string equality, so the task's own pull request stopped matching it:
    `candidate_pr_for_task` returned None, and both candidate reconciliation
    and auto-merge skipped the task at `if not number: continue`. It sat in
    `integrating` with an approved candidate and a blank `ci_status` while its
    CI had in fact already run. It was the only one of 166 board tasks whose
    candidate SHA was not full length.

    Exact equality is the right comparison and must stay: it is what makes
    "the reviewed SHA is the merged SHA" provable, and loosening it to a
    prefix match would weaken the lineage guarantee the candidate transaction
    is built on. What was wrong is the write, not the comparison, so the fix
    belongs here, at the point the value enters machine truth.
    """
    text = str(commit_hash or "").strip()
    if not text:
        return None
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{text}^{{commit}}"],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        return None
    resolved = result.stdout.strip()
    return resolved or None


def git_commit_exists(commit_hash: str) -> bool:
    return resolve_full_commit_sha(commit_hash) is not None


def commit_sha_differs(candidate_sha: str, head_sha: str) -> bool:
    """Whether head_sha names a genuinely different commit than candidate_sha.

    The caller acts on a True by invalidating a completed review and clearing
    its evidence, so this answers False whenever the two cannot be compared
    with confidence. An abbreviation on either side, or a commit this clone
    has not fetched, must never be what destroys an approval.
    """
    left = str(candidate_sha or "").strip().lower()
    right = str(head_sha or "").strip().lower()
    if not left or not right or left == right:
        return False
    full_left = resolve_full_commit_sha(left) or left
    full_right = resolve_full_commit_sha(right) or right
    if full_left == full_right:
        return False
    if len(left) != len(right) and (
        full_right.startswith(full_left) or full_left.startswith(full_right)
    ):
        return False
    return True


CANDIDATE_CI_STATUSES = {"queued", "running", "success", "failure", "merge_conflict", "closed"}
# `ci_status` is the merge gate: only a passing full check of the same SHA is `success`.
# These fields show which check the candidate is at.
CANDIDATE_CHECK_FIELDS = {
    "CANDIDATE_QUICK_CHECK_STATUS": "quick_check_status",
    "CANDIDATE_FULL_CHECK_STATUS": "full_check_status",
    "CANDIDATE_FULL_CHECK_URL": "full_check_run_url",
}
CANDIDATE_CHECK_STATUSES = {
    "not_run", "not_started", "requested", "running", "success", "failure", "cancelled", "incomplete", "unknown",
}
LEGACY_INTEGRATION_FIELDS = {
    "integration_status",
    "integration_recorded_at",
    "required_integration_status",
    "required_evidence_fields",
    "merged_ref",
    "commit_hash",
    "commit_subject",
    "commit_agent",
    "commit_reviewer",
    "commit_recorded_at",
    "push_remote",
    "push_branch",
    "push_ref",
    "push_commit",
    "push_recorded_at",
    "dev_deploy_run_url",
    "dev_deploy_sha",
    "dev_deploy_source_ref",
}
RELEASE_ACCEPTANCE_FIELDS = frozenset(
    {
        "dev_deploy_run_url",
        "dev_deploy_sha",
        "operational_acceptance_run_url",
        "operational_acceptance_sha",
        "gap_g1_g8_evidence",
    }
)


def candidate_required(task: dict[str, Any]) -> bool:
    return task.get("mutates_canonical") is not False


def required_acceptance(task: dict[str, Any]) -> list[str]:
    values = task.get("required_acceptance") or []
    if not isinstance(values, list):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def merged_review_outstanding(task: dict[str, Any]) -> bool:
    """The assigned reviewer of a merged delivery still owes a decision. Blocking the
    task does not settle it. Anything but a recorded decision counts as outstanding."""
    request = task.get("acceptance_review_request")
    return (
        bool(task.get("merge_sha")) and request is not None and not is_failed_evidence_request(request)
        and not (isinstance(request, dict) and request.get("state") in ("declined", "reopened"))
    )


def merged_delivery_is_fixed(task: dict[str, Any]) -> bool:
    """Only its reviewer can end this merged delivery: with a reopen, or by first settling the review they owe.

    Until then every other route keeps its candidate, merge and evidence, also while it is blocked."""
    return collection_was_transferred(task) or merged_review_outstanding(task)


def acceptance_review_view(task: dict[str, Any]) -> dict[str, Any]:
    """The record an acceptance review is bound to. A blocker changes the status only."""
    if task.get("status") == "blocked" and merged_review_outstanding(task):
        return {**task, "status": "acceptance"}
    return task


def acceptance_complete(task: dict[str, Any]) -> bool:
    evidence = task.get("acceptance_evidence") or {}
    if not isinstance(evidence, dict):
        return False
    return all(str(evidence.get(name) or "").strip() for name in required_acceptance(task))


def validate_task_spec(task: dict[str, Any]) -> None:
    """Reject task records that cannot safely enter the candidate lifecycle."""
    task_id = str(task.get("id") or "<unknown>")
    task_class = str(task.get("task_class") or "implementation").strip().lower()
    acceptance = set(required_acceptance(task))
    if task_class == "release":
        missing = sorted(RELEASE_ACCEPTANCE_FIELDS - acceptance)
        if missing:
            raise SystemExit(
                f"Release task {task_id} must require same-SHA acceptance evidence: {', '.join(missing)}"
            )
    if task_class == "documentation" and task.get("mutates_canonical") is False:
        raise SystemExit(
            f"Documentation task {task_id} edits canonical artifacts and cannot set mutates_canonical=false"
        )


def validate_acceptance_evidence(task: dict[str, Any], evidence: dict[str, Any]) -> None:
    """Ensure deployment and operational evidence describe the merged commit."""
    merge_sha = str(task.get("merge_sha") or "").strip()
    if not merge_sha or merge_sha == "not_applicable":
        return
    combined_evidence = dict(task.get("acceptance_evidence") or {})
    combined_evidence.update(evidence)
    key = evidence_of_another_commit(merge_sha, combined_evidence)
    if key:
        raise SystemExit(
            f"Acceptance evidence {key} must exactly match merge SHA {merge_sha} for {task.get('id')}"
        )


def candidate_is_locked(task: dict[str, Any]) -> bool:
    candidate_sha = str(task.get("candidate_sha") or "").strip()
    return bool(candidate_sha and (candidate_sha == "not_applicable" or git_commit_exists(candidate_sha)))


def candidate_review_handoff_is_current(task: dict[str, Any]) -> bool:
    """CI recovery may restore an owner handoff, never create one.

    New handoffs retain their exact identity independently of bounded worker
    receipts. Legacy candidates (including C073) already have transactional
    owner handoff receipts; a CI failure only completed their routing entries,
    not that same-generation source handoff. An explicit invalidation marker
    must not fall back to those older receipts.
    """
    identity = {key: task.get(key) for key in (
        "owner", "reviewer", "candidate_sha", "candidate_branch", "candidate_generation"
    )}
    if any(not isinstance(value, str) or not value.strip() for value in identity.values()):
        return False
    if identity["owner"] == identity["reviewer"] or task.get("reviewed_sha"):
        return False
    if "candidate_review_handoff" in task:
        return task["candidate_review_handoff"] == identity
    receipts = task.get("worker_outcomes") or {}
    if not isinstance(receipts, dict):
        return False
    return any(
        isinstance(receipt, dict)
        and receipt.get("command") == "handoff"
        and receipt.get("outcome") == "advanced"
        and receipt.get("role") == "owner"
        and receipt.get("agent") == identity["owner"]
        and receipt.get("candidate_sha") == identity["candidate_sha"]
        and receipt.get("candidate_generation") == identity["candidate_generation"]
        for receipt in receipts.values()
    )


def clear_candidate_evidence(task: dict[str, Any], *, preserve_failed_sha: bool = False) -> None:
    request = task.get("acceptance_review_request")
    if is_failed_evidence_request(request) or (
        request is not None and (not isinstance(request, dict) or request.get("state") not in ("declined", "reopened"))
    ):
        # A new candidate cannot inherit pending routing for invalidated source.
        # The original request remains in the append-only activity log.
        task.pop("acceptance_review_request", None)
    if task.get("merge_sha") and task.get("owner_transfer_id"):
        # Development after a transfer stays on the branch of the delivery. Until
        # now its candidate_branch named it. The transfer was one of that delivery.
        task["execution_branch"] = collection_branch(task)
        del task["owner_transfer_id"]
    candidate_sha = task.get("candidate_sha") if preserve_failed_sha else None
    for key in (
        "candidate_sha",
        "candidate_branch",
        "candidate_review_handoff",
        "reviewed_sha",
        "ci_sha",
        "ci_status",
        "ci_run_url",
        *CANDIDATE_CHECK_FIELDS.values(),
        "pr_url",
        "merge_sha",
        "acceptance_evidence",
    ):
        task.pop(key, None)
    if candidate_sha:
        task["candidate_sha"] = candidate_sha


def tracked_dependencies_ready(state: dict[str, Any], task: dict[str, Any], *, final: bool = False) -> bool:
    if not task.get("dependency_tracks"):
        return True
    # Repeated GitHub merge observations must respect the same terminal gate
    # as record-acceptance, even if local evidence happens to be complete.
    target = {**task, "status": "acceptance"} if final else task
    return dependencies_satisfied(target, {t["id"]: t for t in state["tasks"]}, DEPENDENCY_DONE_STATUSES)


def transition_after_merge(state: dict[str, Any], task: dict[str, Any], *, message: str, timestamp: str) -> None:
    validate_completion_handoffs(state, task, message)
    task["last_update"] = timestamp
    task["next"] = message
    task.pop("waiting_for", None)
    mark_blockers_resolved(state, str(task.get("id") or ""))
    mark_handoffs_done(state, str(task.get("id") or ""))
    if (required_acceptance(task) and not acceptance_complete(task)) or not tracked_dependencies_ready(state, task, final=True):
        task["status"] = "acceptance"
        return
    task["status"] = "done"
    # Say whether the recorded delivery actually landed, rather than leaving the
    # claim unqualified. Not a gate: `unknown` means the trunk ref was not
    # available here, which is a normal condition in a worker worktree and no
    # reason to hold up a completion. The scheduled audit reports `unreachable`.
    task["merge_reachability"] = merge_reachability(str(task.get("merge_sha") or ""))
    apply_unblock_parent_resolution(
        state,
        task,
        actor=current_actor("Supervisor"),
        timestamp=timestamp,
        message=message,
    )


def iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def canonical_agent_name(name: str | None) -> str:
    return resolve_agent_name(name, KNOWN_AGENTS)


def transferable_acceptance(task: Any) -> bool:
    """Management asks this under the board lock before it reassigns the owner of a collection."""
    return acceptance_transfer_block(task, canonical_agent_name) is None


def handoverable_acceptance_review(task: Any) -> bool:
    """Preflight check for handing over a pending acceptance review to another reviewer."""
    return acceptance_review_handover_block(task, canonical_agent_name) is None


def current_actor(default: str = "Codex") -> str:
    return canonical_agent_name(os.environ.get("AI_NAME", default))


def _bundle_default_state() -> dict[str, Any]:
    timestamp = iso_now()
    canonical_layers = default_canonical_document_layers()
    return {
        "project": "longhao-advisory-ops-platform",
        "execution_mode": "discussion_planning",
        "consensus_status": "workflow_ready",
        "sprint": "2026-04-10-phase1-multi-llm-consensus",
        "objective": (
            "Run a two-mode supervisor workflow: first discussion and planning over the DRTS Phase 1 specifications, "
            "then supervisor-managed implementation, with automatic re-entry into discussion when execution finds unresolved design issues."
        ),
        "updated_at": timestamp,
        "canonical_document_layers": canonical_layers,
        "canonical_files": flatten_canonical_document_layers(canonical_layers),
        "seed_design_files": [
            "CANONICAL_DOCUMENT_MAP.md",
            "TARGET_ARCHITECTURE.md",
            "ROADMAP.md",
            "DEVELOPMENT_WORKBREAKDOWN.md",
            "PHASE1_DECISION_LEDGER.md",
            "PHASE1_OPEN_QUESTIONS.md",
            "SUPERVISOR_OPERATING_MODEL.md",
            "MULTI_LLM_CONSENSUS_WORKFLOW.md",
            "PHASE1_DISCUSSION_ASSIGNMENTS.md",
            "LLM_READOUT_TEMPLATE.md",
            "LLM_CROSS_REVIEW_TEMPLATE.md",
            "PHASE1_CONSENSUS_PACKET_TEMPLATE.md",
            "docs/02-architecture/consensus/phase1/README.md",
            "docs/02-architecture/consensus/phase1/consensus-packet.md",
        ],
        "discussion_mode": "supervisor_baton_review_loop",
        "discussion_workspace": "docs/02-architecture/consensus/phase1",
        "supervisor_modes": {
            "discussion_planning": {
                "purpose": "Read canonical specs, debate design, converge on planning, and produce an accepted consensus packet.",
                "entry_gate": "system analysis plus design and execution references are available in the repo",
                "exit_gate": "human accepts the consensus packet",
            },
            "supervisor_managed_execution": {
                "purpose": "Assign implementation work to owners and reviewers through the supervisor task lifecycle.",
                "entry_gate": "accepted consensus packet exists",
                "exit_gate": "execution discovers unresolved semantics, conflicting contracts, or wave changes that require renewed discussion",
            },
        },
        "mode_transition_rules": [
            "Supervisor stays running across both modes; only routing policy changes.",
            "discussion_planning -> supervisor_managed_execution after the consensus packet is accepted by the human.",
            "supervisor_managed_execution -> discussion_planning when implementation hits unresolved product semantics, contract conflicts, or major planning drift.",
            "After discussion resolves the issue, the supervisor may resume implementation mode without restarting the control plane.",
        ],
        "discussion_artifacts": {
            "starter_draft": "docs/02-architecture/consensus/phase1/starter-draft.md",
            "baton_log": "docs/02-architecture/consensus/phase1/baton-log.md",
            "supervisor_queue": "docs/02-architecture/consensus/phase1/supervisor-queue.md",
            "review_round_1": "docs/02-architecture/consensus/phase1/review-round-1.md",
            "review_round_2": "docs/02-architecture/consensus/phase1/review-round-2.md",
            "consensus_packet": "docs/02-architecture/consensus/phase1/consensus-packet.md",
        },
        "discussion_loop": {
            "supervisor": "Claude",
            "starter": "Codex",
            "current_owner": "Codex",
            "review_order": ["Claude2", "Gemini", "Gemini2", "Copilot", "Claude"],
            "loop_rule": "Only the current owner edits starter-draft.md. Reviewers write cited feedback. Supervisor advances the baton.",
            "promotion_gate": "human_accepts_consensus_packet",
        },
        "agents": [
            {
                "name": name,
                "capability_lane": meta["capability_lane"],
                "status": "idle",
                "current_task_ids": [],
                "branch": meta["default_branch"],
                "next": f"Produce docs/02-architecture/consensus/phase1/{name.lower()}-readout.md",
                "last_update": None,
            }
            for name, meta in KNOWN_AGENTS.items()
        ],
        "tasks": [],
        "handoffs": [],
        "blockers": [],
        "workload": {name: meta["target_workload"] for name, meta in KNOWN_AGENTS.items()},
        "status_authority_version": STATUS_AUTHORITY_VERSION,
        "status_authority_handshake": STATUS_AUTHORITY_HANDSHAKE,
    }


def _project_profile() -> dict[str, Any]:
    """Project-specific defaults written by orch-installer (config/project-profile.json)."""
    path = Path(__file__).resolve().parents[1] / "config" / "project-profile.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def default_state() -> dict[str, Any]:
    state = _bundle_default_state()
    profile = _project_profile()
    for key in ("project", "execution_mode", "sprint", "objective", "seed_design_files", "discussion_workspace"):
        if key in profile:
            state[key] = profile[key]
    return state


def load_state() -> dict[str, Any]:
    if not STATUS_FILE.exists() or STATUS_FILE.read_text(encoding="utf-8").strip() == "":
        state = default_state()
    else:
        state = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    state = BoardState(state)
    state["status_authority_version"] = STATUS_AUTHORITY_VERSION
    state["status_authority_handshake"] = STATUS_AUTHORITY_HANDSHAKE
    sync_canonical_document_metadata(state)
    normalize_state_agents(state)
    return state


def load_logs() -> list[dict[str, Any]]:
    if not LOG_FILE.exists():
        return []
    logs: list[dict[str, Any]] = []
    # Only LF separates entries: str.splitlines() would also cut inside a JSON string.
    for line_no, line in enumerate(LOG_FILE.read_text(encoding="utf-8", errors="replace").split("\n"), start=1):
        if not line.strip():
            continue
        entries = _decode_log_line(line)
        if entries:
            logs.extend(entries)
            continue
        if line.replace("\x00", "").strip():
            print(
                f"Warning: skipping malformed ai-activity-log.jsonl line {line_no}",
                file=sys.stderr,
            )
    return logs


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_text(content, encoding="utf-8")
        tmp_path.replace(path)
    except BaseException:
        with suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def _retention_keeps() -> dict[str, int]:
    """Resolve status-file retention keep counts from orchestrator config.

    ai_status.py owns every ai-status.json mutation (the worker
    ``ai-status.sh`` CLI invokes it for each transition), so retention is part
    of this canonical transaction. Without it, handoffs/tasks regrow unbounded
    (17.8k handoffs / 8.7 MB by the 2026-05-31 incident) and the file blows
    past the 256 KB cap the chair/coordination worker Read tool enforces,
    re-breaking machine-truth reads. Keeps are read from the orchestrator
    config (config.local.json overrides config.json). See
    feedback_ai_status_handoff_bloat.
    """
    supervisor_cfg: dict[str, Any] = {}
    for name in ("config.json", "config.local.json"):
        path = ROOT / ".orchestrator" / name
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                section = data.get("supervisor") if isinstance(data, dict) else None
                if isinstance(section, dict):
                    supervisor_cfg.update(section)
        except (OSError, ValueError):
            continue
    return {
        "handoffs": int(supervisor_cfg.get("handoff_keep_count", 200)),
        "tasks": int(supervisor_cfg.get("task_keep_count", 150)),
        "blockers": int(supervisor_cfg.get("blocker_keep_count", 100)),
    }


def archive_task_bodies(dropped: list[dict[str, Any]]) -> None:
    """Append the full bodies of pruned done-tasks to ``ai-task-archive.jsonl``
    so completed-task detail (summary/owner/review notes/artifacts) stays
    auditable after the live status file drops them — ``archived_task_ids`` only
    keeps the id. Append-only JSONL + O_APPEND is used deliberately: ai_status.py
    is the dominant, highly concurrent writer (~153k invocations), so a
    read-modify-write of a single JSON object would race and lose records. A task
    is dropped from ``state["tasks"]`` exactly once, so no de-dup is needed here.
    Best-effort: archival must never block or fail a status write."""
    if not dropped:
        return
    stamp = iso_now()
    try:
        with TASK_ARCHIVE_FILE.open("a", encoding="utf-8") as handle:
            for task in dropped:
                if not task.get("id"):
                    continue
                record = dict(task)
                record["_archived_at"] = stamp
                record["_archived_by"] = "ai_status.py"
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def prune_state_for_size(state: dict[str, Any]) -> None:
    """Bound the unbounded audit tails (done handoffs, done tasks, resolved
    blockers) in place as part of the canonical status transaction. Pending
    handoffs and open blockers are never trimmed, and dropped done-task ids are
    recorded in ``archived_task_ids`` (dependency-safe because
    ``dependencies_satisfied`` treats a missing dep as archived/done).
    Dropped done-task bodies are appended to ``ai-task-archive.jsonl`` first so
    their detail stays auditable (see ``archive_task_bodies``)."""
    keeps = _retention_keeps()

    handoffs = state.get("handoffs")
    if isinstance(handoffs, list):
        keep = keeps["handoffs"]
        done = [x for x in handoffs if str(x.get("status") or "").lower() == "done"]
        if len(done) > keep:
            pending = [x for x in handoffs if str(x.get("status") or "").lower() != "done"]
            state["handoffs"] = pending + done[-keep:]

    tasks = state.get("tasks")
    if isinstance(tasks, list):
        keep = keeps["tasks"]
        done = [t for t in tasks if str(t.get("status") or "").lower() == "done"]
        if len(done) > keep:
            dropped = done[:-keep] if keep > 0 else done
            dropped_ids = {t.get("id") for t in dropped if t.get("id")}
            if dropped_ids:
                # A completed upstream becomes an ordinary archived terminal dependency.
                for consumer in tasks:
                    tracks = consumer.get("dependency_tracks")
                    if isinstance(tracks, dict):
                        for key in dropped_ids.intersection(tracks):
                            del tracks[key]
                archive_task_bodies(dropped)
                state["tasks"] = [
                    t
                    for t in tasks
                    if str(t.get("status") or "").lower() != "done" or t.get("id") not in dropped_ids
                ]
                archived = state.setdefault("archived_task_ids", [])
                if isinstance(archived, list):
                    already = set(archived)
                    for tid in (t.get("id") for t in dropped):
                        if tid and tid not in already:
                            archived.append(tid)
                            already.add(tid)

    blockers = state.get("blockers")
    if isinstance(blockers, list):
        keep = keeps["blockers"]
        resolved = [b for b in blockers if str(b.get("status") or "").lower() == "resolved"]
        if len(resolved) > keep:
            dropped = {id(b) for b in (resolved[:-keep] if keep > 0 else resolved)}
            state["blockers"] = [b for b in blockers if id(b) not in dropped]


def save_state(state: dict[str, Any]) -> None:
    prune_state_for_size(state)
    atomic_write_text(STATUS_FILE, json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def append_log(entry: dict[str, Any]) -> None:
    _append_jsonl_line(LOG_FILE, _jsonl_text(entry))


class ContinuationWrite(NamedTuple):
    state_file: Path
    approval_file: Path
    entry: dict[str, Any]
    # The handoff consumes the ruling and replaces the owner's receipt before sync.
    owner_source: dict[str, Any] | None = None


class BoardState(dict):
    """The board of one transaction, and the owner transfer that has to be saved with it.

    The transaction saves that one under the locks of its guards and only then
    writes its log entry, so an abandoned transfer leaves neither.
    """

    owner_transfer: OwnerTransfer | None = None
    # Transient, like owner_transfer. Keep the paths that the command actually checked.
    continuation: ContinuationWrite | None = None


def ensure_agent(name: str) -> dict[str, Any]:
    canonical = canonical_agent_name(name)
    if canonical not in KNOWN_AGENTS:
        raise SystemExit(f"Unknown agent: {name}")
    return KNOWN_AGENTS[canonical]


def get_agent(state: dict[str, Any], name: str) -> dict[str, Any]:
    name = canonical_agent_name(name)
    ensure_agent(name)
    for agent in state["agents"]:
        if agent["name"] == name:
            return agent
    meta = KNOWN_AGENTS[name]
    agent = {
        "name": name,
        "capability_lane": meta["capability_lane"],
        "status": "idle",
        "current_task_ids": [],
        "branch": meta["default_branch"],
        "next": "",
        "last_update": None,
    }
    state["agents"].append(agent)
    return agent


def get_task(state: dict[str, Any], task_id: str) -> dict[str, Any] | None:
    for task in state["tasks"]:
        if task["id"] == task_id:
            return task
    return None


def parse_csv_env(name: str) -> list[str]:
    value = os.environ.get(name, "").strip()
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_delimited_env(name: str, delimiter: str = "||") -> list[str]:
    value = os.environ.get(name, "").strip()
    if not value:
        return []
    return [item.strip() for item in value.split(delimiter) if item.strip()]


def parse_json_env(name: str) -> dict[str, Any]:
    value = os.environ.get(name, "").strip()
    if not value:
        return {}
    payload = json.loads(value)
    if not isinstance(payload, dict):
        raise SystemExit(f"{name} must decode to a JSON object")
    return payload


def parse_bool_env(name: str) -> bool | None:
    value = os.environ.get(name)
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise SystemExit(f"{name} must be a boolean-like string")


ASSIGN_EXPLICIT_SEAT_FIELDS = frozenset({"owner", "reviewer"})
SUPERVISOR_ONLY_METADATA_FIELDS = frozenset({
    "seat_fallbacks",
    "candidate_review_handoff",
    "acceptance_review_request",
    "acceptance_review_history",
    "acceptance_evidence",
    "worker_outcomes",
    "status",
    "candidate_sha",
    "reviewed_sha",
    "ci_sha",
    "ci_status",
    *CANDIDATE_CHECK_FIELDS.values(),
    "merge_sha",
    "candidate_generation",
    "candidate_branch",
})


# What a reviewer approved and the bus merged, with the state and the obligations of its acceptance.
FIXED_DELIVERY_FIELDS = SUPERVISOR_ONLY_METADATA_FIELDS - {"seat_fallbacks"} | {
    "ci_run_url", "pr_url", "execution_branch", "owner_transfer_id", "previous_owners", "acceptance",
    "required_acceptance", "mutates_canonical", "task_class",
}
FAILED_DELIVERY_FIELDS = FIXED_DELIVERY_FIELDS | FAILED_EVIDENCE_DELIVERY_FIELDS


def task_metadata_from_env() -> dict[str, Any]:
    metadata = parse_json_env("TASK_METADATA_JSON")
    if "engineering_continuation" in metadata:
        raise SystemExit("Only a checked Supervisor continuation can authorize engineering work")
    if "dependency_tracks" in metadata:
        raise SystemExit("Use dependency-track to bind a reviewed delivery")
    seat_fields = sorted(ASSIGN_EXPLICIT_SEAT_FIELDS.intersection(metadata))
    if seat_fields:
        raise SystemExit(
            f"Pass owner and reviewer as assign arguments, not TASK_METADATA_JSON: {', '.join(seat_fields)}"
        )
    if current_actor() != "Supervisor":
        protected = sorted(SUPERVISOR_ONLY_METADATA_FIELDS.intersection(metadata))
        if protected:
            raise SystemExit(
                f"Only Supervisor can write protected metadata fields: {', '.join(protected)}"
            )
    explicit_fields = {
        "task_class": os.environ.get("TASK_CLASS", "").strip() or None,
        "helper_parent": os.environ.get("TASK_HELPER_PARENT", "").strip() or None,
        "helper_kind": os.environ.get("TASK_HELPER_KIND", "").strip() or None,
        "auto_created_by": os.environ.get("TASK_AUTO_CREATED_BY", "").strip() or None,
    }
    for key, value in explicit_fields.items():
        if value is not None:
            metadata[key] = value

    for env_name, field_name in (
        ("TASK_AUTO_GENERATED", "auto_generated"),
        ("TASK_MUTATES_CANONICAL", "mutates_canonical"),
    ):
        parsed = parse_bool_env(env_name)
        if parsed is not None:
            metadata[field_name] = parsed

    acceptance = parse_csv_env("TASK_REQUIRED_ACCEPTANCE")
    if acceptance:
        metadata["required_acceptance"] = acceptance

    for field in ("next", "resolved_parent_next"):
        if field in metadata:
            validate_next_text(metadata[field])

    return metadata


def ensure_owner_resume_handoff(
    state: dict[str, Any],
    task: dict[str, Any],
    *,
    from_agent: str,
    timestamp: str,
    message: str,
) -> None:
    owner = canonical_agent_name(task.get("owner"))
    if not owner:
        return
    from_name = canonical_agent_name(from_agent)
    if from_name == owner:
        return
    pending_owner_handoff = next(
        (
            handoff
            for handoff in state.get("handoffs", [])
            if handoff.get("task_id") == task.get("id")
            and handoff.get("to") == owner
            and handoff.get("status") != "done"
        ),
        None,
    )
    if pending_owner_handoff:
        pending_owner_handoff["message"] = message
        return

    state.setdefault("handoffs", []).append(
        {
            "task_id": task.get("id"),
            "from": from_name,
            "to": owner,
            "message": message,
            "status": "pending",
            "created_at": timestamp,
        }
    )


def unblock_parent_resolution_fields(
    state: dict[str, Any],
    task: dict[str, Any],
    message: str,
) -> tuple[dict[str, Any], str, str, str] | None:
    """Resolve and validate only the parent fields this completion would write."""
    if str(task.get("task_class") or "").lower() != "unblock":
        return
    parent_id = str(task.get("helper_parent") or "").strip()
    if not parent_id:
        return
    parent = get_task(state, parent_id)
    if (parent is None or parent.get("status") != "blocked" or parent.get("external_gate")
            or merged_review_outstanding(parent)):
        return None

    resume_status = (
        os.environ.get("PARENT_STATUS", "").strip().lower()
        or str(task.get("resolved_parent_status") or "todo").strip().lower()
    )
    if resume_status not in {"backlog", "todo", "in_progress", "blocked"}:
        raise SystemExit("PARENT_STATUS must be backlog, todo, in_progress, or blocked")
    if resume_status != "blocked" and collection_was_transferred(parent):
        # Its wait is over, but there is nothing to develop. Supervisor restores acceptance.
        return None
    parent_message = (
        os.environ.get("PARENT_NEXT", "").strip()
        or str(task.get("resolved_parent_next") or "").strip()
        or f"Unblock resolution complete via {task.get('id')}: {message}"
    )
    validate_next_text(parent_message)
    parent_waiting_for_raw = (
        os.environ.get("PARENT_WAITING_FOR", "").strip()
        or str(task.get("resolved_parent_waiting_for") or "").strip()
    )
    parent_waiting_for = canonical_agent_name(parent_waiting_for_raw) if parent_waiting_for_raw else ""
    if parent_waiting_for:
        ensure_agent(parent_waiting_for)
    elif resume_status == "blocked":
        parent_waiting_for = canonical_agent_name(parent.get("waiting_for")) or canonical_agent_name(parent.get("owner"))
    return parent, resume_status, parent_message, parent_waiting_for


def validate_completion_handoffs(state: dict[str, Any], task: dict[str, Any], message: str) -> None:
    validate_next_text(message)
    if not required_acceptance(task) or acceptance_complete(task):
        unblock_parent_resolution_fields(state, task, message)


def apply_unblock_parent_resolution(
    state: dict[str, Any],
    task: dict[str, Any],
    *,
    actor: str,
    timestamp: str,
    message: str,
) -> None:
    fields = unblock_parent_resolution_fields(state, task, message)
    if fields is None:
        return
    parent, resume_status, parent_message, parent_waiting_for = fields
    parent_id = str(parent["id"])

    task["resolved_parent_status"] = resume_status
    task["resolved_parent_at"] = timestamp
    task["resolved_parent_next"] = parent_message
    if parent_waiting_for:
        task["resolved_parent_waiting_for"] = parent_waiting_for
    else:
        task.pop("resolved_parent_waiting_for", None)

    parent["status"] = resume_status
    parent["last_update"] = timestamp
    parent["next"] = parent_message
    if parent_waiting_for and resume_status == "blocked":
        parent["waiting_for"] = parent_waiting_for
    else:
        parent.pop("waiting_for", None)

    if resume_status == "blocked":
        state.setdefault("blockers", []).append(
            {
                "task_id": parent_id,
                "owner": canonical_agent_name(parent.get("owner")),
                "waiting_for": parent_waiting_for,
                "message": parent_message,
                "status": "open",
                "created_at": timestamp,
            }
        )
        mark_handoffs_done(state, parent_id)
    else:
        mark_blockers_resolved(state, parent_id)
        mark_handoffs_done(state, parent_id)
        ensure_owner_resume_handoff(
            state,
            parent,
            from_agent=canonical_agent_name(task.get("owner")),
            timestamp=timestamp,
            message=parent_message,
        )
    append_log(
        {
            "ts": timestamp,
            "agent": actor,
            "type": "parent_resume",
            "task_id": parent_id,
            "message": parent_message,
        }
    )


def validate_state(state: dict[str, Any]) -> None:
    sync_canonical_document_metadata(state)
    normalize_state_agents(state)
    for task in state["tasks"]:
        ensure_agent(task["owner"])
        reviewer = canonical_agent_name(task.get("reviewer"))
        if reviewer:
            ensure_agent(reviewer)
        if reviewer and task["owner"] == reviewer:
            raise SystemExit(f"Task {task['id']} has identical owner and reviewer")
        waiting_for = canonical_agent_name(task.get("waiting_for"))
        if waiting_for:
            ensure_agent(waiting_for)

    for blocker in state.get("blockers", []):
        ensure_agent(blocker["owner"])
        ensure_agent(blocker["waiting_for"])

    for handoff in state.get("handoffs", []):
        ensure_agent(handoff["from"])
        ensure_agent(handoff["to"])


def normalize_state_agents(state: dict[str, Any]) -> None:
    for task in state.get("tasks", []):
        task["owner"] = canonical_agent_name(task.get("owner"))
        task["reviewer"] = canonical_agent_name(task.get("reviewer"))
        if task.get("waiting_for"):
            task["waiting_for"] = canonical_agent_name(task.get("waiting_for"))

    for blocker in state.get("blockers", []):
        blocker["owner"] = canonical_agent_name(blocker.get("owner"))
        blocker["waiting_for"] = canonical_agent_name(blocker.get("waiting_for"))

    for handoff in state.get("handoffs", []):
        handoff["from"] = canonical_agent_name(handoff.get("from"))
        handoff["to"] = canonical_agent_name(handoff.get("to"))

    for agent in state.get("agents", []):
        agent["name"] = canonical_agent_name(agent.get("name"))


def recompute_agents(state: dict[str, Any]) -> None:
    deduped_agents: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for agent in state.get("agents", []):
        name = agent.get("name")
        if not name or name not in KNOWN_AGENTS or name in seen_names:
            continue
        deduped_agents.append(agent)
        seen_names.add(name)
    state["agents"] = deduped_agents

    by_owner: dict[str, list[dict[str, Any]]] = {name: [] for name in KNOWN_AGENTS}
    task_map = {task["id"]: task for task in state["tasks"]}
    for task in state["tasks"]:
        if task["owner"] in by_owner:
            by_owner[task["owner"]].append(task)

    for name in KNOWN_AGENTS:
        agent = get_agent(state, name)
        owned = by_owner.get(name, [])
        active = [task for task in owned if task["status"] in {"in_progress", "review", "blocked"}]
        integrating = [task for task in owned if task["status"] in {"integrating", "acceptance"}]
        queued = [task for task in owned if task["status"] in {"todo", "backlog"}]
        ready = [
            task
            for task in queued
            if dependencies_satisfied(task, task_map, DEPENDENCY_DONE_STATUSES)
        ]
        waiting = [task for task in queued if task not in ready]

        if any(task["status"] == "blocked" for task in active):
            agent["status"] = "blocked"
            agent["current_task_ids"] = [task["id"] for task in active]
        elif any(task["status"] == "in_progress" for task in active):
            agent["status"] = "working"
            agent["current_task_ids"] = [task["id"] for task in active]
        elif any(task["status"] == "review" for task in active):
            agent["status"] = "reviewing"
            agent["current_task_ids"] = [task["id"] for task in active]
        elif integrating:
            agent["status"] = "integrating"
            agent["current_task_ids"] = [task["id"] for task in integrating]
        elif ready:
            agent["status"] = "ready"
            agent["current_task_ids"] = [task["id"] for task in ready]
        elif waiting:
            agent["status"] = "waiting"
            agent["current_task_ids"] = [task["id"] for task in waiting[:3]]
        else:
            agent["status"] = "idle"
            agent["current_task_ids"] = []

        current_task_ids = agent.get("current_task_ids", [])
        agent["current_task"] = current_task_ids[0] if current_task_ids else None

        if active:
            latest = sorted(
                active,
                key=lambda task: task.get("last_update") or "",
                reverse=True,
            )[0]
            agent["next"] = latest.get("next", "")
            agent["last_update"] = latest.get("last_update")
        elif integrating:
            agent["next"] = integrating[0].get("next", "")
            agent["last_update"] = integrating[0].get("last_update")
        elif ready:
            agent["next"] = ready[0].get("next", "")
            agent["last_update"] = ready[0].get("last_update")
        elif waiting:
            agent["next"] = waiting[0].get("next", "")
            if not agent.get("last_update"):
                agent["last_update"] = waiting[0].get("last_update")
        elif queued:
            agent["next"] = queued[0].get("next", "")
        else:
            agent["next"] = default_next_for_idle_agent(state, name)
            if not agent.get("last_update"):
                agent["last_update"] = None


def default_next_for_idle_agent(state: dict[str, Any], agent_name: str) -> str:
    execution_mode = str(state.get("execution_mode", "")).strip()
    discussion_loop = state.get("discussion_loop", {}) if isinstance(state.get("discussion_loop"), dict) else {}

    if execution_mode == "discussion_planning":
        return planning_next_for_idle_agent(state, agent_name, discussion_loop)

    if execution_mode == "supervisor_managed_execution":
        execution_defaults = {
            "Claude": "Review incoming implementation slices and route unresolved semantic conflicts back to discussion mode.",
            "Claude2": "Pick the next API or integration slice that is unblocked and ready to implement.",
            "Gemini": "Pick the next infra, rollout, or runtime slice that is ready for execution review.",
            "Gemini2": "Pick the next infra, rollout, or runtime slice that is ready for execution review.",
            "Codex": "Pick the next contracts, schema, or state-system slice that is unblocked and ready to implement.",
            "Copilot": "Critique active implementation slices for contradictions, testing gaps, and weak assumptions.",
        }
        return execution_defaults.get(agent_name, "Wait for the next execution slice.")

    return ""


def planning_next_for_idle_agent(
    state: dict[str, Any],
    agent_name: str,
    discussion_loop: dict[str, Any],
) -> str:
    starter = canonical_agent_name(str(discussion_loop.get("starter", "")).strip())
    supervisor = canonical_agent_name(str(discussion_loop.get("supervisor", "")).strip())
    current_owner = canonical_agent_name(str(discussion_loop.get("current_owner", "")).strip())
    review_order = [
        canonical_agent_name(str(name).strip())
        for name in discussion_loop.get("review_order", [])
        if str(name).strip()
    ]
    workspace = str(state.get("discussion_workspace", "")).strip()
    workspace_label = Path(workspace).name if workspace else "current planning session"

    review_focus = {
        "Claude2": "implementation-boundary review",
        "Gemini": "rollout, infra, and evidence review",
        "Gemini2": "rollout, infra, and evidence review",
        "Copilot": "scope-completeness and critique review",
        "Claude": "final synthesis and architecture arbitration",
    }

    if agent_name == current_owner:
        if agent_name == supervisor:
            return (
                f"CURRENT OWNER - synthesize cited reviews for {workspace_label}, "
                "resolve scope disagreements, and advance the consensus packet."
            )
        focus = review_focus.get(agent_name, "cited review")
        return (
            f"CURRENT OWNER - write the active {focus} for {workspace_label} "
            "and update the current review round."
        )

    if agent_name == starter:
        return (
            f"Starter draft already delivered for {workspace_label}; stay available "
            "for rebuttal, source-of-truth corrections, and synthesis support."
        )

    if agent_name == supervisor:
        owner_label = current_owner or "the active reviewer"
        return (
            f"Monitor {owner_label}'s active baton for {workspace_label}, arbitrate cited disagreements, "
            "and prepare the consensus packet once review quorum converges."
        )

    if agent_name in review_order:
        focus = review_focus.get(agent_name, "cited review")
        if current_owner in review_order:
            current_index = review_order.index(current_owner)
            agent_index = review_order.index(agent_name)
            if agent_index > current_index:
                return (
                    f"Stand by for the {focus} in {workspace_label} after {current_owner} "
                    "finishes the current baton pass."
                )
            if agent_index < current_index:
                return (
                    f"Your primary {focus} pass for {workspace_label} is behind the baton; "
                    "stay available for follow-up challenge, clarification, or synthesis."
                )
        return f"Prepare the next {focus} for {workspace_label}."

    return f"Read the canonical specs and contribute to the next discussion round for {workspace_label}."


def recompute_workload(state: dict[str, Any]) -> None:
    summary: dict[str, dict[str, int]] = {}
    for name in KNOWN_AGENTS:
        summary[name] = {
            "total": 0,
            "active": 0,
            "blocked": 0,
            "done": 0,
            "backlog": 0,
            "review": 0,
            "integrating": 0,
            "acceptance": 0,
            "todo": 0,
        }

    for task in state["tasks"]:
        owner = task["owner"]
        if owner not in summary:
            continue
        bucket = summary[owner]
        bucket["total"] += 1
        bucket[task["status"] if task["status"] in bucket else "todo"] += 1
        if task["status"] in {"in_progress", "review", "blocked"}:
            bucket["active"] += 1

    state["workload"] = {name: KNOWN_AGENTS[name]["target_workload"] for name in KNOWN_AGENTS}
    state["workload_summary"] = summary


def task_delivery_layer(task: dict[str, Any]) -> str:
    explicit = str(task.get("delivery_layer") or "").strip().lower()
    if explicit in {"primary", "project"}:
        return "primary"
    if explicit in {"external", "upstream"}:
        return "external"
    prefix = task["id"].split("-", 1)[0]
    if prefix in EXTERNAL_TASK_PREFIXES:
        return "external"
    return "primary"


def display_candidate_checks(task: dict[str, Any]) -> str:
    """Name the quick and the full check separately; empty before the first reading."""
    if task.get("status") not in {"review", "integrating"}:
        return ""
    return " ".join(
        f"{label}={task[field]}"
        for label, field in (("quick", "quick_check_status"), ("full", "full_check_status")) if task.get(field)
    )


def display_task_title(task: dict[str, Any]) -> str:
    return str(task.get("title") or "")


def write_current_work(state: dict[str, Any], logs: list[dict[str, Any]]) -> None:
    def cell(value: Any) -> str:
        text = "-" if value is None or value == "" else str(value)
        return text.replace("|", "\\|").replace("\n", "<br>")

    def append_layer_table(lines: list[str], tasks: list[dict[str, Any]]) -> None:
        lines.extend(
            [
                "| ID | Phase | Task | Owner | Status | Depends On | 中文說明 |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        if not tasks:
            lines.append("| _(none)_ | - | - | - | - | - | - |")
            return
        for task in tasks:
            depends = ", ".join(f"`{item}`" for item in task.get("depends_on", [])) or "-"
            lines.append(
                "| `{id}` | {phase} | {title} | {owner} | {status} | {depends} | {summary} |".format(
                    id=cell(task["id"]),
                    phase=cell(task["phase"]),
                    title=cell(display_task_title(task)),
                    owner=cell(task["owner"]),
                    status=cell(" ".join(filter(None, (task["status"], display_candidate_checks(task))))),
                    depends=cell(depends),
                    summary=cell(task.get("summary_zh") or "-"),
                )
            )

    current_logs = logs[-20:]
    canonical_files = canonical_file_set(state)
    tier_labels = canonical_tier_labels(state)
    seed_design_files = [str(item) for item in state.get("seed_design_files", []) if str(item).strip()]
    discussion_mode = str(state.get("discussion_mode", "")).strip()
    discussion_workspace = str(state.get("discussion_workspace", "")).strip()
    execution_mode = str(state.get("execution_mode", "")).strip()
    supervisor_modes = state.get("supervisor_modes", {}) if isinstance(state.get("supervisor_modes"), dict) else {}
    mode_transition_rules = state.get("mode_transition_rules", [])
    discussion_loop = state.get("discussion_loop", {}) if isinstance(state.get("discussion_loop"), dict) else {}
    discussion_artifacts = (
        state.get("discussion_artifacts", {}) if isinstance(state.get("discussion_artifacts"), dict) else {}
    )
    active_tasks = [task for task in state["tasks"] if task.get("status") != "done"]
    primary_tasks = [task for task in active_tasks if task_delivery_layer(task) == "primary"]
    external_tasks = [task for task in active_tasks if task_delivery_layer(task) == "external"]
    current_sprint_lines = [
        f"- Sprint: `{state['sprint']}`",
        "- Canonical files: " + ", ".join(f"`{item}`" for item in state["canonical_files"]),
        "- Canonical tiers: " + (", ".join(tier_labels) if tier_labels else "-"),
    ]
    for path, label in OPTIONAL_CURRENT_WORK_REFERENCES:
        if path in canonical_files or path in seed_design_files:
            current_sprint_lines.append(f"- {label}: `{path}`")
    if seed_design_files:
        current_sprint_lines.append("- Seed design files: " + ", ".join(f"`{item}`" for item in seed_design_files))
    if discussion_mode:
        current_sprint_lines.append(f"- Discussion mode: `{discussion_mode}`")
    if execution_mode:
        current_sprint_lines.append(f"- Active supervisor mode: `{execution_mode}`")
    if supervisor_modes:
        current_sprint_lines.append(
            "- Supported supervisor modes: "
            + ", ".join(f"`{name}`" for name in supervisor_modes)
        )
    if discussion_workspace:
        current_sprint_lines.append(f"- Discussion workspace: `{discussion_workspace}`")
    if discussion_loop.get("supervisor"):
        current_sprint_lines.append(f"- Discussion supervisor: `{discussion_loop['supervisor']}`")
    if discussion_loop.get("starter"):
        current_sprint_lines.append(f"- Discussion starter: `{discussion_loop['starter']}`")
    if discussion_loop.get("current_owner"):
        current_sprint_lines.append(f"- Current baton owner: `{discussion_loop['current_owner']}`")
    review_order = discussion_loop.get("review_order")
    if isinstance(review_order, list) and review_order:
        current_sprint_lines.append("- Review order: " + ", ".join(f"`{item}`" for item in review_order))
    if discussion_artifacts:
        current_sprint_lines.append(
            "- Discussion artifacts: "
            + ", ".join(f"`{path}`" for path in discussion_artifacts.values() if str(path).strip())
        )
    if isinstance(mode_transition_rules, list) and mode_transition_rules:
        current_sprint_lines.append("- Mode transitions: " + " | ".join(str(rule) for rule in mode_transition_rules))
    current_sprint_lines.append("- Dashboard: `tools/development-orchestrator/dashboard/index.html`")

    lines: list[str] = [
        "# Current Work",
        "",
        "This file is generated from `ai-status.json` and `ai-activity-log.jsonl`.",
        "Do not treat this file as the machine-readable source of truth.",
        "",
        f"Last updated: {state['updated_at']}",
        "",
        "## Objective",
        "",
        state["objective"],
        "",
        "## Current Sprint",
        "",
        *current_sprint_lines,
        "",
        "## Active Slices",
        "",
    ]

    for agent in state["agents"]:
        next_text = (agent.get("next") or "No active assignment")[:200]
        lines.append(f"- `{agent['name']}`: {', '.join(agent['capability_lane'])}; next: {next_text}")

    lines.extend(
        [
            "",
            "## Delivery Layers",
            "",
            "### Primary Project Work",
            "",
        ]
    )
    append_layer_table(lines, primary_tasks)
    lines.extend(
        [
            "",
            "### External / Upstream Integration Work",
            "",
        ]
    )
    append_layer_table(lines, external_tasks)

    lines.extend(["", "## Task Board (active only)", "", "| ID | Phase | Task | Owner | Status | Depends On |", "|---|---|---|---|---|---|"])

    active_board_tasks = [t for t in state["tasks"] if t.get("status") != "done"]
    for task in active_board_tasks:
        depends = ", ".join(f"`{item}`" for item in task.get("depends_on", [])) or "-"
        lines.append(
            "| `{id}` | {phase} | {title} | {owner} | {status} | {depends} |".format(
                id=cell(task["id"]),
                phase=cell(task["phase"]),
                title=cell(display_task_title(task)),
                owner=cell(task["owner"]),
                status=cell(task["status"]),
                depends=cell(depends),
            )
        )

    lines.extend(["", "## Handoff Queue", "", "| Task | From | To | Message | Status | Created At |", "|---|---|---|---|---|---|"])
    pending_handoffs = [handoff for handoff in state.get("handoffs", []) if handoff.get("status") != "done"]
    if pending_handoffs:
        for handoff in pending_handoffs:
            lines.append(
                f"| `{handoff['task_id']}` | {handoff['from']} | {handoff['to']} | {handoff['message']} | {handoff['status']} | {handoff['created_at']} |"
            )
    else:
        lines.append("| _(none)_ | - | - | - | - | - |")

    lines.extend(["", "## Blockers", "", "| Task | Owner | Waiting For | Message | Status |", "|---|---|---|---|---|"])
    open_blockers = [blocker for blocker in state.get("blockers", []) if blocker.get("status") == "open"]
    if open_blockers:
        for blocker in open_blockers:
            message = blocker.get("message") or blocker.get("reason") or ""
            lines.append(
                f"| `{blocker['task_id']}` | {blocker['owner']} | {blocker['waiting_for']} | {message} | {blocker['status']} |"
            )
    else:
        lines.append("| _(none)_ | - | - | - | - |")

    lines.extend(["", "## Review Notes (active tasks)", "", "| Task | Reviewer | 修正重點 | Review File |", "|---|---|---|---|"])
    review_tasks = [task for task in state["tasks"] if task.get("review_notes_zh") and task.get("status") != "done"]
    if review_tasks:
        for task in review_tasks:
            note_html = "<br>".join(task.get("review_notes_zh", []))
            lines.append(
                f"| `{task['id']}` | {cell(task['reviewer'])} | {cell(note_html)} | {cell(task.get('review_file') or '-')} |"
            )
    else:
        lines.append("| _(none)_ | - | - | - |")

    lines.extend(["", "## Completion Evidence (last 10)", "", "| Task | Commit | Subject | LLM Agent | Reviewer | Recorded At |", "|---|---|---|---|---|---|"])
    completion_tasks = [task for task in state["tasks"] if task.get("status") == "done" and task.get("commit_hash")]
    if completion_tasks:
        for task in completion_tasks[-10:]:
            lines.append(
                "| `{task_id}` | {commit_hash} | {subject} | {agent} | {reviewer} | {recorded_at} |".format(
                    task_id=cell(task["id"]),
                    commit_hash=cell(task.get("commit_hash") or "-"),
                    subject=cell(task.get("commit_subject") or "-"),
                    agent=cell(task.get("commit_agent") or "-"),
                    reviewer=cell(task.get("commit_reviewer") or task.get("reviewer") or "-"),
                    recorded_at=cell(task.get("commit_recorded_at") or "-"),
                )
            )
    else:
        lines.append("| _(none)_ | - | - | - | - | - |")

    lines.extend(["", "## Latest Checkpoints", ""])
    if current_logs:
        for entry in current_logs:
            task_id = f" `{entry['task_id']}`" if entry.get("task_id") else ""
            lines.append(f"- {entry['ts']} {entry['agent']}:{task_id} {entry['message']}")
    else:
        lines.append("- No checkpoints yet.")

    atomic_write_text(CURRENT_WORK_FILE, "\n".join(lines) + "\n")


STALE_DASHBOARD_MIRRORS = (
    "ai-status.json",
    "ai-activity-log.jsonl",
    "current-work.md",
    "orchestrator-state.json",
    "approval-queue.json",
)


def sync_dashboard() -> None:
    """Ensure the dashboard directory exists, and clear the mirrors nobody reads.

    This used to copy five files into dashboard/ on every sync, one of which is
    the activity log -- 42.7 MB, re-copied every ~20s, about 180 GB/day of pure
    write amplification.

    Nothing consumed the copies. bin/dashboard_server.py registers exactly
    these five paths in `live_file_map` and serves each one from its source, so
    the frontend's `./ai-activity-log.jsonl` never reaches the mirror. It is
    also the only supported way to serve this directory: run-dashboard.sh ->
    launch-dashboard.sh -> dashboard_server.py. The copies survived a change
    that made the server read live sources, and kept being written.

    The stale files are removed rather than left in place, so nobody wires a
    plain static server at this directory and silently reads a snapshot from
    whenever the copying stopped.
    """
    DASHBOARD_DIR.mkdir(parents=True, exist_ok=True)
    for name in STALE_DASHBOARD_MIRRORS:
        try:
            (DASHBOARD_DIR / name).unlink()
        except FileNotFoundError:
            continue
        except OSError:
            continue


def sync_task_briefs(state: dict[str, Any]) -> None:
    orchestrator_dir = ROOT / ".orchestrator"
    if not orchestrator_dir.exists():
        return
    from common import ensure_task_brief, load_config

    config = load_config(orchestrator_dir / "config.json")
    for task in state.get("tasks", []):
        if isinstance(task, dict) and task.get("id"):
            ensure_task_brief(config, task=task, status=state, runtime_state=state)


def sync_all(state: dict[str, Any]) -> None:
    sync_canonical_document_metadata(state)
    normalize_state_agents(state)
    validate_state(state)
    normalize_handoffs(state)
    recompute_agents(state)
    recompute_workload(state)
    state["updated_at"] = iso_now()
    pending = getattr(state, "continuation", None)
    if pending is None:
        save_state(state)
    else:
        state_file, approval_file, entry, owner_source = pending
        # Approval and lease writers need not take the board lock. Recheck
        # after Git and board preparation and hold both locks through the save.
        with ApprovalRepository(approval_file).lock(), runtime_state_lock(state_file):
            task = get_task(state, entry["task_id"])
            if owner_source is not None and entry["type"] == "candidate_handoff":
                # The receipt and ruling in the task now describe the replacement handoff.
                archived = task["acceptance_review_history"][-1]
                actual = archived.get("engineering_continuation")
            else:
                actual = current_engineering_continuation(task) if task else None
            if not actual or actual != (owner_source or entry)["engineering_continuation"]:
                raise SystemExit("Engineering continuation changed before save")
            _guard_runtime_continuation_holds(state, owner_source or task, state_file, approval_file)
            # Preserve the ordinary board command's log-before-save order.
            append_log(entry)
            save_state(state)
            state.continuation = None
    sync_task_briefs(state)
    logs = load_logs()
    transfer = getattr(state, "owner_transfer", None)
    write_current_work(state, logs + ([transfer.log_entry] if transfer else []))
    sync_dashboard()


def mark_blockers_resolved(state: dict[str, Any], task_id: str) -> None:
    for blocker in state.get("blockers", []):
        if blocker["task_id"] == task_id and blocker["status"] == "open":
            blocker["status"] = "resolved"
            blocker["resolved_at"] = iso_now()


def mark_handoffs_done(state: dict[str, Any], task_id: str) -> None:
    for handoff in state.get("handoffs", []):
        if handoff["task_id"] == task_id and handoff["status"] != "done":
            handoff["status"] = "done"
            handoff["resolved_at"] = iso_now()


def mark_handoffs_done_for_actor(state: dict[str, Any], task_id: str, actor: str) -> None:
    for handoff in state.get("handoffs", []):
        if handoff["task_id"] == task_id and handoff.get("to") == actor and handoff["status"] != "done":
            handoff["status"] = "done"
            handoff["resolved_at"] = iso_now()


def normalize_handoffs(state: dict[str, Any]) -> None:
    task_map = {task["id"]: task for task in state["tasks"]}
    pending_by_task: dict[str, list[dict[str, Any]]] = {}
    for handoff in state.get("handoffs", []):
        if handoff.get("status") == "done":
            continue
        pending_by_task.setdefault(handoff["task_id"], []).append(handoff)

    for task_id, pending in pending_by_task.items():
        task = task_map.get(task_id)
        if task:
            task_status = task.get("status")
            if task_status in {"in_progress", "integrating", "acceptance", "blocked", "done"}:
                for handoff in pending:
                    handoff["status"] = "done"
                    handoff["resolved_at"] = iso_now()
                continue

        for handoff in pending[:-1]:
            handoff["status"] = "done"
            handoff["resolved_at"] = iso_now()


def command_dependency_track(state: dict[str, Any], args: list[str]) -> None:
    """Bind a single existing edge before dispatch, preserving the final gate."""
    if len(args) != 5 or current_actor() != "Supervisor" or os.environ.get("ORCH_RUN_ID"):
        raise SystemExit("Supervisor: dependency-track <task> <dep> <development|terminal> <merge-sha> <reason>")
    key, dep, track, merge, reason = args
    task = get_task(state, key)
    if (not task or key == dep or dep not in (task.get("depends_on") or [])
            or task.get("status") not in {"backlog", "todo"} or task.get("candidate_sha")
            or task.get("task_class") != "implementation" or not required_acceptance(task)
            or task.get("mutates_canonical") is False or task.get("waiting_for")
            or any(task.get(k) for k in ("external_gate", "non_dispatchable", "dispatch_hold_reason",
                                         "human_required_roles", "operator_hold", "manual_hold"))
            or not reason.strip()):
        raise SystemExit("Requires an existing edge on an unstarted implementation with final acceptance")
    validate_next_text(reason)
    if not isinstance(task.get("dependency_tracks", {}), dict):
        raise SystemExit("Malformed dependency tracks")
    tracks = dict(task.get("dependency_tracks") or {})
    if track == "terminal":
        entry = tracks.get(dep)
        if (not isinstance(entry, dict) or not isinstance(entry.get("receipt"), dict)
                or entry["receipt"].get("merge_sha") != merge):
            raise SystemExit("Expected delivery changed")
        del tracks[dep]
    elif track == "development":
        receipt = development_receipt(get_task(state, dep) or {})
        if not receipt or receipt["merge_sha"] != merge or merge_reachability(merge) != "verified":
            raise SystemExit("Unverified development integration")
        tracks[dep] = {"track": track, "receipt": receipt}
    else:
        raise SystemExit("Unsupported dependency track")
    if tracks == task.get("dependency_tracks", {}):
        return
    task["dependency_tracks"] = tracks
    task["last_update"] = iso_now()
    append_log({"ts": task["last_update"], "agent": "Supervisor", "type": "dependency_track",
                "task_id": key, "dependency": dep, "track": track, "merge_sha": merge, "message": reason})


def reviewer_eligible(task: dict[str, Any], reviewer: str) -> bool:
    """Read-only preflight shared by management and the locked board writer."""
    reviewer = canonical_agent_name(reviewer)
    return (reviewer in KNOWN_AGENTS and
            task_is_dispatch_eligible_for_agent(task, reviewer, "reviewer", root=ROOT))


def _keep_former_owner(task: dict[str, Any], old_owner: str) -> None:
    """The next owner did not do this work alone. Its reviewer has to be independent of everyone who did."""
    previous = list(task.get("previous_owners") or [])
    if old_owner.strip().casefold() not in {str(name).strip().casefold() for name in previous}:
        previous.append(old_owner)
    task["previous_owners"] = previous


def _validate_continuation_seats(task: dict[str, Any]) -> None:
    """Check the seat lists independently of whether this card is ready for a worker."""
    seats = {key: task.get(key) for key in ("owner", "reviewer", "eligible_agents", "eligibility")}
    validate_task_eligibility(seats)
    # The validator checks strict role lists only. A legacy list can also exclude the owner.
    if not task_is_dispatch_eligible_for_agent(seats, seats["owner"], "owner"):
        raise SystemExit("Original owner is outside task eligibility")


def _guard_failed_delivery_assignment(task: dict[str, Any], given: dict[str, Any]) -> None:
    fixed = FAILED_DELIVERY_FIELDS
    if current_actor() != "Supervisor":
        fixed = fixed | {*FAILED_EVIDENCE_HOLD_FIELDS, "gate_status", "human_gate", "waiting_for",
                         "operator_authorization_required", "eligible_agents", "eligibility"}
    # Keep missing fields distinct from null and booleans distinct from numbers.
    changed = sorted(key for key in fixed & given.keys()
                     if key not in task or json.dumps(given[key], sort_keys=True) != json.dumps(task[key], sort_keys=True))
    if changed:
        raise SystemExit(f"assign cannot change {', '.join(changed)} of a failed evidence ruling")


def command_assign(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 3:
        raise SystemExit("Usage: assign <task-id> <owner> <reviewer> [title]")
    task_id, owner, reviewer = args[0], canonical_agent_name(args[1]), canonical_agent_name(args[2])
    title = args[3] if len(args) > 3 else os.environ.get("TASK_TITLE")
    summary_zh = os.environ.get("TASK_SUMMARY_ZH")
    metadata = task_metadata_from_env()
    ensure_agent(owner)
    ensure_agent(reviewer)
    if owner == reviewer:
        raise SystemExit("Reviewer cannot equal owner")

    task = get_task(state, task_id)
    if task and task.get("dependency_tracks"):
        for field in ("depends_on", "task_class", "mutates_canonical", "required_acceptance"):
            if field in metadata and metadata[field] != task.get(field):
                raise SystemExit("Restore terminal dependency tracks before editing the contract")
        if "TASK_DEPENDS_ON" in os.environ and task["depends_on"] != parse_csv_env("TASK_DEPENDS_ON"):
            raise SystemExit("Restore terminal dependency tracks before editing dependencies")
    timestamp = iso_now()
    if task is None:
        task = {
            "id": task_id,
            "title": title,
            "summary_zh": summary_zh,
            "phase": os.environ.get("TASK_PHASE", "Unassigned"),
            "owner": owner,
            "reviewer": reviewer,
            "status": "backlog",
            "depends_on": parse_csv_env("TASK_DEPENDS_ON"),
            "artifacts": parse_csv_env("TASK_ARTIFACTS"),
            "acceptance": parse_csv_env("TASK_ACCEPTANCE"),
            "next": "Assignment created",
            "last_update": timestamp,
            "candidate_lifecycle_version": 1,
        }
        task.update(metadata)
        validate_task_spec(task)
        validate_task_eligibility(task)
        state["tasks"].append(task)
    else:
        old_owner = canonical_agent_name(task.get("owner"))
        old_reviewer = canonical_agent_name(task.get("reviewer"))
        seat_changed = (old_owner != owner) or (old_reviewer != reviewer)
        request = task.get("acceptance_review_request")
        frozen = "engineering_continuation" in task or is_failed_evidence_request(request)
        if seat_changed and frozen:
            raise SystemExit("Cannot change seats on a failed evidence ruling")
        if seat_changed and current_actor() != "Supervisor":
            raise SystemExit("Only Supervisor can change owner or reviewer on an existing task")
        if task.get("status") == "review" and seat_changed:
            raise SystemExit("Use reassign to check the implementation owner and preserve the submitted candidate")
        if task.get("status") == "acceptance" and seat_changed:
            raise SystemExit("Use reassign to transfer an acceptance collection or hand over a pending acceptance review")
        if merged_review_outstanding(task) and seat_changed:
            raise SystemExit(f"{old_reviewer} must settle the pending acceptance review before a seat can change")
        if frozen:
            given = {"acceptance": parse_csv_env("TASK_ACCEPTANCE")} if "TASK_ACCEPTANCE" in os.environ else {}
            _guard_failed_delivery_assignment(task, {**given, **metadata})
        elif merged_delivery_is_fixed(task):
            given = {**({"acceptance": parse_csv_env("TASK_ACCEPTANCE")} if "TASK_ACCEPTANCE" in os.environ else {}), **metadata}
            changed = sorted(key for key in FIXED_DELIVERY_FIELDS & given.keys() if given[key] != task.get(key))
            if changed:
                raise SystemExit(f"assign cannot change {', '.join(changed)} of a merged delivery")
        merged = seat_changed and delivery_is_merged(task)
        if merged and worked_on_it(task, reviewer, canonical_agent_name):
            raise SystemExit(f"{reviewer} worked on this delivery and cannot review it")
        if merged and reviewed_by(task, owner, canonical_agent_name):
            raise SystemExit(f"{owner} reviewed this candidate and cannot collect its evidence")
        task["owner"] = owner
        task["reviewer"] = reviewer
        if title:
            task["title"] = title
        if summary_zh:
            task["summary_zh"] = summary_zh
        for env_name, field_name in (
            ("TASK_DEPENDS_ON", "depends_on"),
            ("TASK_ARTIFACTS", "artifacts"),
            ("TASK_ACCEPTANCE", "acceptance"),
        ):
            if env_name in os.environ:
                task[field_name] = parse_csv_env(env_name)
        if metadata:
            task.update(metadata)
        if merged and owner != old_owner:
            _keep_former_owner(task, old_owner)
        task["last_update"] = timestamp
        task.setdefault("next", "Ownership updated")
        validate_task_spec(task)
        if frozen:
            _validate_continuation_seats(task)
        else:
            task.setdefault("candidate_lifecycle_version", 1)
            validate_task_eligibility(task)

    agent = get_agent(state, owner)
    if os.environ.get("TASK_BRANCH"):
        agent["branch"] = os.environ["TASK_BRANCH"]

    append_log(
        {
            "ts": timestamp,
            "agent": current_actor(),
            "type": "assign",
            "task_id": task_id,
            "message": f"Assigned {task_id} to {owner} with reviewer {reviewer}",
        }
    )


def _worker_worktree_root() -> Path:
    """Where the dispatcher looks for the worktree in which a task continues."""
    from common import load_json

    settings: dict[str, Any] = {}
    for name in ("config.json", "config.local.json"):
        try:
            data = load_json(ROOT / ".orchestrator" / name, default={})
            settings.update((data.get("branch_strategy") or {}).get("worker_worktrees") or {})
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise SystemExit(f"Cannot verify where worktrees are kept: {name}: {exc}") from exc
    if settings.get("enabled", True) is False:
        raise SystemExit("Cannot transfer acceptance: worker worktrees are disabled, so its owner would work in the main checkout")
    # An absolute setting replaces ROOT here.
    return (ROOT / Path(str(settings.get("root") or ".artifacts/worktrees/auto").strip()).expanduser()).resolve()


def _continuation_owner_lease(
    state_file: Path, runtime: dict[str, Any], cards: dict[str, Any], task: dict[str, Any],
) -> Mapping[str, Any] | None:
    """Only the current delivery may work under its own lease, including during launch."""
    run_id = os.environ.get("ORCH_RUN_ID", "").strip()
    if not run_id:
        return None
    standing, name, lease = _run_lease(
        state_file, runtime, run_id, os.environ.get("ORCH_DISPATCH_LEASE_ID", "").strip(), cards,
    )
    if (standing not in {"live", "open"} or runtime.get("workers", {}).get(name) is not lease
            or not is_active_worker(lease)
            or lease["status"].strip().lower() in {"retry_backoff", "waiting_approval", "suspended_approval"}):
        raise SystemExit("The continuation worker is no longer running or is waiting for approval")
    # A pre-ruling worker can have the very same candidate generation.
    metadata = (lease.get("request_snapshot") or {}).get("metadata") or {}
    given = metadata.get("task")
    if (metadata.get("dispatch_role") != "owner" or metadata.get("dispatch_agent") != task["owner"]
            or metadata.get("dispatch_task_id") != task["id"] or not isinstance(given, dict)
            or not same_engineering_assignment(task, given)):
        raise SystemExit("This worker was not dispatched for the current engineering continuation")
    return lease


def _guard_runtime_continuation_holds(
    state: dict[str, Any], task: dict[str, Any], state_file: Path, approval_file: Path,
) -> None:
    task_id = task["id"]

    def read(path: Path, label: str) -> dict[str, Any]:
        try:
            return parse_single_object(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if path == state_file and state_file_existed(state_file, STATUS_FILE):
                raise SystemExit("Cannot verify engineering continuation: runtime state is missing")
            return {}
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Cannot verify {label} before engineering continuation: {exc}") from exc

    runtime = read(state_file, "runtime state")
    try:
        refuse_incomplete_state(state_file, runtime, STATUS_FILE)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Cannot verify runtime leases before engineering continuation: {exc}") from exc
    approvals = read(approval_file, "approval queue")
    maintenance = runtime.get("maintenance", {})
    pruned = maintenance.get("pruned_worker_evidence", {}) if isinstance(maintenance, dict) else None
    # Pauses and approvals can outlive both the worker and its pruned
    # record. The board still names the run and its original reservation.
    receipts = task.get("worker_outcomes", {})
    if not isinstance(receipts, dict) or any(not isinstance(row, dict) for row in receipts.values()):
        raise SystemExit("Malformed worker receipts before engineering continuation")
    records = []
    for group, tracked in ((runtime.get("workers", {}), True), (pruned, False)):
        if not isinstance(group, dict) or any(not isinstance(row, dict) for row in group.values()):
            raise SystemExit("Malformed worker records before engineering continuation")
        records.extend((run, worker, tracked) for run, worker in group.items())

    # Use the same reservation and receipt identity as acceptance transfer.
    # The record naming this card may have been pruned before the live one.
    cards = {row["id"]: row for row in state["tasks"]}
    cards[task_id] = task
    own_lease = _continuation_owner_lease(state_file, runtime, cards, task)
    attributed, runs = _attribute_runs([(run, worker) for run, worker, _ in records], task, cards)
    for (run, worker, tracked), (named, ours, has_receipt) in zip(records, attributed):
        if worker is own_lease or (named is not None and not ours):
            continue
        sources = [task] if named is None or has_receipt or task_id in named else [
            cards.get(name, {}) for name in named or {""}
        ]
        if all(_may_still_act(run, worker, card, tracked=tracked) for card in sources):
            raise SystemExit("Cannot continue engineering handoff while a worker or delivery is outstanding")
        if worker_delivery_unverified(run, worker):
            raise SystemExit("Cannot continue engineering handoff with an unverified worker result")

    for label, rows in (("dispatch pause", runtime.get("dispatch_pauses", [])),
                        ("pending approval", approvals.get("pending", []))):
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise SystemExit(f"Malformed {label} records before engineering continuation")
        for row in rows:
            named = _named_tasks(row, runs)
            # As in guard_idle_runtime, a pending decision can still act on
            # a dropped run. Its original card may differ from the queue row.
            run = str(row.get("worker_run_id") or "").strip()
            if (label == "pending approval" and run and run not in runs
                    and (run_was_dropped(runtime, run) or has_forgotten_runs(runtime))):
                named = None
            if named is None or task_id in named:
                raise SystemExit(f"Task has a {label}; cannot continue engineering handoff")


def _archive_continued_review(task: dict[str, Any], timestamp: str, generation: str, sha: str) -> None:
    """Only a validated replacement handoff retires the decision and the authority to repair."""
    continuation = task.pop("engineering_continuation")
    request = task.pop("acceptance_review_request")
    history = task.setdefault("acceptance_review_history", [])
    if request["state"] == "invalidated":
        # Reconciliation already archived the original decision. Keep that
        # entry and attach the final observation, including any block receipt.
        archived = history[-1]
        archived.update({
            "settled_from_state": "invalidated",
            "settled_observation_seq": request["observation_seq"],
            **{f"settled_{k}": v for k, v in request.items()
               if k.startswith(("invalidated_", "observed_", "system_block_"))},
        })
    else:
        archived = deepcopy(request)
        history.append(archived)
    archived.update({
        "settled_at": timestamp, "settled_by": task["owner"], "settled_via": "handoff",
        "settled_reason": continuation["reason"], "engineering_continuation": continuation,
        "handoff_owner": task["owner"], "handoff_reviewer": task["reviewer"],
        "next_candidate_generation": generation, "next_candidate_sha": sha,
    })


def _message_names_identifier(message: str, identifier: str) -> bool:
    return bool(identifier and re.search(rf"(?<![A-Za-z0-9_]){re.escape(identifier)}(?![A-Za-z0-9_])", message))


def _validate_failed_evidence_continuation(
    state: dict[str, Any],
    task: dict[str, Any],
    *,
    owner: str,
    reviewer: str,
    old_owner: str,
    old_reviewer: str,
    allowed_statuses: tuple[str, ...],
    allow_reviewer_wait_blocker: bool,
    reassign_message: str | None = None,
) -> tuple[dict[str, Any], str, str, tuple[Path, Path]]:
    task_id = str(task.get("id") or "")
    request = task.get("acceptance_review_request")
    if not is_failed_evidence_request(request):
        raise SystemExit("No current failed_evidence request to continue on this task")
    if "engineering_continuation" in task:
        raise SystemExit("Engineering continuation already recorded")
    if os.environ.get("TASK_EVIDENCE_REF", "").strip():
        raise SystemExit("Engineering continuation cannot add evidence")
    if os.environ.get("TASK_REASSIGN_REOPEN") == "1":
        raise SystemExit("Cannot use TASK_REASSIGN_REOPEN=1 when continuing a declined failed_evidence request")

    expected_owner = canonical_agent_name(os.environ.get("TASK_EXPECTED_OWNER"))
    expected_reviewer = canonical_agent_name(os.environ.get("TASK_EXPECTED_REVIEWER"))
    if not expected_owner or not expected_reviewer:
        raise SystemExit("Failed evidence continuation requires TASK_EXPECTED_OWNER and TASK_EXPECTED_REVIEWER")
    if expected_owner != old_owner:
        raise SystemExit(f"{task_id} owner changed before engineering continuation")
    if expected_reviewer != old_reviewer:
        raise SystemExit(f"{task_id} reviewer changed before engineering continuation")

    expected_snapshot = failed_evidence_continuation_snapshot(task, allowed_statuses=allowed_statuses)
    if expected_snapshot is None:
        raise SystemExit("Failed evidence request is not eligible for engineering continuation")
    ruling_reviewer = canonical_agent_name(expected_snapshot.get("resolved_by") or expected_snapshot["reviewer"])
    binding_keys = ("TASK_HANDOFF_FROM", "TASK_HANDOFF_TO", "ACCEPTANCE_REVIEW_SNAPSHOT_JSON")
    if reassign_message is not None and not any(key in os.environ for key in binding_keys):
        # An invalidation can retain both identifiers across different CI observations.
        # Only a current decline can be identified by the message alone.
        if expected_snapshot["state"] != "declined":
            raise SystemExit("Invalidated evidence requires an explicit continuation snapshot")
        if not all(_message_names_identifier(reassign_message, expected_snapshot[key])
                   for key in ("request_id", "candidate_sha")):
            raise SystemExit("Reassign message requires the full current request_id and candidate_sha")
        handoff_from, handoff_to = ruling_reviewer, owner
    else:
        handoff_to = canonical_agent_name(os.environ.get("TASK_HANDOFF_TO"))
        if not handoff_to or handoff_to != owner:
            raise SystemExit("Failed evidence continuation requires TASK_HANDOFF_TO matching the owner")
        handoff_from = canonical_agent_name(os.environ.get("TASK_HANDOFF_FROM"))
        if not handoff_from:
            raise SystemExit("Failed evidence continuation requires TASK_HANDOFF_FROM matching the ruling reviewer")
        if handoff_from != ruling_reviewer:
            raise SystemExit(
                f"TASK_HANDOFF_FROM ({handoff_from}) must match the failed_evidence ruling reviewer ({ruling_reviewer})"
            )
        if not os.environ.get("ACCEPTANCE_REVIEW_SNAPSHOT_JSON", "").strip():
            raise SystemExit("Failed evidence continuation requires ACCEPTANCE_REVIEW_SNAPSHOT_JSON")
        try:
            supplied_snapshot = parse_single_object(os.environ["ACCEPTANCE_REVIEW_SNAPSHOT_JSON"])
        except (ValueError, TypeError) as exc:
            raise SystemExit(f"Invalid ACCEPTANCE_REVIEW_SNAPSHOT_JSON: {exc}") from exc
        # Dict equality alone accepts true and 1.0 for observation 1, or 0 for false.
        if supplied_snapshot != expected_snapshot or any(
            type(supplied_snapshot[key]) is not type(value) for key, value in expected_snapshot.items()
        ):
            raise SystemExit("ACCEPTANCE_REVIEW_SNAPSHOT_JSON must exactly match the current failed_evidence snapshot")
    ensure_agent(handoff_from)
    ensure_agent(handoff_to)

    has_reviewer_wait_blocker = False
    for blocker in state.get("blockers", []) or []:
        if not isinstance(blocker, dict) or blocker.get("task_id") != task_id or blocker.get("status") != "open":
            continue
        if allow_reviewer_wait_blocker and (
            canonical_agent_name(blocker.get("owner")),
            canonical_agent_name(blocker.get("waiting_for")),
        ) == (old_owner, old_reviewer):
            has_reviewer_wait_blocker = True
            continue
        raise SystemExit(f"{task_id} has an open blocker; cannot continue engineering handoff")

    if (
        task.get("status") == "blocked"
        and not has_reviewer_wait_blocker
        and not expected_snapshot.get("system_block_run_id")
    ):
        raise SystemExit(
            f"{task_id} has no verifiable reviewer wait blocker or system-block provenance"
        )

    _require_valid_history_list(task)
    history = task.get("acceptance_review_history", [])
    # An invalidation has exactly one original entry at the end of history.
    # An earlier settlement of that ID cannot be undone by appending a copy.
    earlier = history[:-1] if request["state"] == "invalidated" else history
    if any(is_failed_evidence_request(entry) and entry.get("request_id") == request["request_id"]
           for entry in earlier):
        raise SystemExit("This assessment is already archived")
    if request["state"] == "invalidated":
        previous = unsettled_failed_evidence_history_entry(task)
        # CI can change its observation of the branch. The underlying
        # request, ruling and synchronized observation sequence must agree.
        if (previous is None or previous is not history[-1]
                or previous.get("state") != request["previous_state"]
                or type(previous.get("observation_seq")) is not int
                or any(previous.get(k) != request.get(k) for k in (
                    "request_id", "task_id", "requested_by", "requested_at", "reason", "evidence_ref",
                    "owner", "reviewer", "candidate_sha", "candidate_branch", "candidate_generation",
                    "product_sha", "development_for", "ci_sha", "ci_status", "ci_run_url", "pr_url",
                    "resolved_by", "resolved_at", "resolved_run_id", "resolution", "observation_seq",
                ))):
            raise SystemExit("Invalidated assessment does not match its original history")
    submitted = failed_evidence_submission(task)
    if worked_on_it(submitted, reviewer, canonical_agent_name):
        raise SystemExit("Reviewer conflicts with previous implementation owner")
    if (owner, reviewer) != (old_owner, old_reviewer):
        raise SystemExit("Engineering continuation requires the original owner and reviewer")
    if _source_independent(submitted, reviewer, ROOT) is not True:
        raise SystemExit("Engineering continuation requires an independent reviewer")
    _validate_continuation_seats(task)
    state_file, approval_file, _ = _resolve_runtime_guard_paths(STATUS_FILE, os.environ)
    _guard_runtime_continuation_holds(state, task, state_file, approval_file)
    return expected_snapshot, handoff_from, handoff_to, (state_file, approval_file)


def command_reassign(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 4:
        raise SystemExit("Usage: reassign <task-id> <owner> <reviewer> <message>")
    task_id = args[0]
    owner = canonical_agent_name(args[1])
    reviewer = canonical_agent_name(args[2])
    message = args[3]
    validate_next_text(message)
    actor = current_actor()
    if actor != "Supervisor" or os.environ.get("ORCH_RUN_ID"):
        raise SystemExit("Only Supervisor can reassign a task")
    ensure_agent(owner)
    ensure_agent(reviewer)
    if owner == reviewer:
        raise SystemExit("Reviewer cannot equal owner")
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")

    old_owner = canonical_agent_name(task.get("owner"))
    old_reviewer = canonical_agent_name(task.get("reviewer"))
    _guard_failed_evidence_review(task)
    expected_owner = canonical_agent_name(os.environ.get("TASK_EXPECTED_OWNER"))
    expected_reviewer = canonical_agent_name(os.environ.get("TASK_EXPECTED_REVIEWER"))
    if expected_owner and expected_owner != old_owner:
        raise SystemExit(f"{task_id} owner changed before reassignment")
    if expected_reviewer and expected_reviewer != old_reviewer:
        raise SystemExit(f"{task_id} reviewer changed before reassignment")
    claim = os.environ.get("TASK_CLAIM_SNAPSHOT")
    if claim is not None and claim != claim_snapshot(task):
        raise SystemExit(f"{task_id} changed after the claim snapshot was taken")

    owner_changed = owner != old_owner
    reviewer_changed = reviewer != old_reviewer
    status = str(task.get("status") or "").lower()
    request = task.get("acceptance_review_request")
    transferring_acceptance = status == "acceptance" and not reviewer_changed
    handing_over_acceptance_review = (
        status == "acceptance"
        and not owner_changed
        and reviewer_changed
        and isinstance(request, dict)
        and request.get("state") == "pending"
        and not is_failed_evidence_request(request)
    )
    if owner_changed and not transferring_acceptance and status not in {"backlog", "todo", "in_progress"}:
        raise SystemExit(f"Owner reassignment is not allowed while {task_id} is {status}")
    if (reviewer_changed and not handing_over_acceptance_review
            and status not in {"backlog", "todo", "in_progress", "review"}):
        raise SystemExit(f"Reviewer reassignment is not allowed while {task_id} is {status}")

    supplied_snapshot_raw = os.environ.get("ACCEPTANCE_REVIEW_SNAPSHOT_JSON", "").strip()
    continuing_failed_evidence = not transferring_acceptance and not handing_over_acceptance_review and (
        "engineering_continuation" in task or is_failed_evidence_request(request) or bool(supplied_snapshot_raw)
    )

    handoff_to = ""
    handoff_from = ""
    transfer: OwnerTransfer | None = None

    if transferring_acceptance:
        if not isinstance(state, BoardState):
            raise SystemExit("An acceptance transfer can only be saved by the board transaction")
        guard_acceptance_transfer(
            state, task, owner=owner, reviewer=reviewer,
            merge_status=merge_reachability(str(task.get("merge_sha") or "")), root=ROOT, canonical=canonical_agent_name,
        )
        transfer_entry: dict[str, Any] = {}
        transfer = prepare_owner_transfer(
            deepcopy(dict(state)), deepcopy(task), owner, log_entry=transfer_entry,
            append_log=lambda: append_log(transfer_entry),
            status_file=STATUS_FILE, root=ROOT, worktree_root=_worker_worktree_root(),
        )
        handoff_from, handoff_to = old_owner, owner
    elif handing_over_acceptance_review:
        if not isinstance(state, BoardState):
            raise SystemExit("An acceptance review handover can only be saved by the board transaction")
        guard_acceptance_review_handover(
            state, task, owner=owner, reviewer=reviewer, message=message,
            merge_status=merge_reachability(str(task.get("merge_sha") or "")), root=ROOT, canonical=canonical_agent_name,
        )
        transfer_entry = {}
        transfer = prepare_reviewer_handover(
            deepcopy(dict(state)), deepcopy(task), log_entry=transfer_entry,
            append_log=lambda: append_log(transfer_entry),
            status_file=STATUS_FILE,
        )
        handoff_from, handoff_to = old_reviewer, reviewer
    elif continuing_failed_evidence:
        if not message.strip():
            raise SystemExit("Engineering continuation requires a reason")
        snapshot, handoff_from, handoff_to, guard_paths = _validate_failed_evidence_continuation(
            state,
            task,
            owner=owner,
            reviewer=reviewer,
            old_owner=old_owner,
            old_reviewer=old_reviewer,
            allowed_statuses=("in_progress",),
            allow_reviewer_wait_blocker=False,
            reassign_message=message,
        )
    else:
        # A replay after settlement must not fall through to ordinary reassignment.
        history = task.get("acceptance_review_history")
        if isinstance(history, list) and any(
            is_failed_evidence_request(entry) and entry.get("settled_at")
            and _message_names_identifier(message, str(entry.get("request_id") or ""))
            for entry in history
        ):
            raise SystemExit("Cannot reassign using a settled failed_evidence request")
        handoff_to_raw = os.environ.get("TASK_HANDOFF_TO", "").strip()
        handoff_to = canonical_agent_name(handoff_to_raw) if handoff_to_raw else ""
        if handoff_to:
            ensure_agent(handoff_to)
        handoff_from_raw = os.environ.get("TASK_HANDOFF_FROM", "").strip()
        handoff_from = canonical_agent_name(handoff_from_raw) if handoff_from_raw else (old_reviewer or old_owner)
        if handoff_to:
            ensure_agent(handoff_from)
        # Owner changes during review have already been refused above. Even
        # retaining a reviewer outside the old list requires current proof.
        if status == "review" and reviewer_changed and unsettled_failed_evidence_history_entry(task) is not None:
            raise SystemExit("Cannot rotate reviewer while an unsettled failed_evidence ruling exists for this generation")
        check_review = not owner_changed and (status == "review" or reviewer_changed)
        if check_review and not reviewer_eligible(task, reviewer):
            raise SystemExit("Reviewer conflicts with implementation owner or eligibility")
        validate_task_eligibility({**task, "owner": owner, "reviewer": reviewer}, reviewer_checked=check_review)
        if status == "review" and reviewer_changed and candidate_review_handoff_is_current(task):
            task["candidate_review_handoff"] = {
                "owner": owner, "reviewer": reviewer, "candidate_sha": task["candidate_sha"],
                "candidate_branch": task["candidate_branch"], "candidate_generation": task["candidate_generation"],
            }

    timestamp = iso_now()
    if continuing_failed_evidence:
        task["engineering_continuation"] = engineering_continuation(
            task, snapshot, via="reassign", at=timestamp, reason=message,
        )
    if transferring_acceptance and owner_changed and old_owner:
        _keep_former_owner(task, old_owner)
    if transferring_acceptance:
        # Owners and seconds repeat when a task goes back and forth. This does not. It
        # also tells the dispatcher to continue on the candidate branch. Management
        # reads execution_branch and every *_acceptance_* field as delivery facts.
        task["owner_transfer_id"] = uuid.uuid4().hex
        previous_update = parse_timestamp(task.get("last_update"))
        if previous_update is not None and previous_update >= parse_timestamp(timestamp):
            later = previous_update.astimezone(timezone.utc).replace(microsecond=0) + timedelta(seconds=1)
            timestamp = later.isoformat().replace("+00:00", "Z")
    elif handing_over_acceptance_review:
        handover_at = timestamp
        handover_dt = parse_timestamp(handover_at)
        requested_dt = parse_timestamp(request.get("requested_at"))
        if requested_dt is not None and handover_dt is not None and requested_dt > handover_dt:
            handover_at = str(request["requested_at"])
            handover_dt = requested_dt
        for entry in task.get("seat_fallbacks") or []:
            if isinstance(entry, dict) and entry.get("seat") == "reviewer":
                entry_dt = parse_timestamp(entry.get("at"))
                if entry_dt is not None and handover_dt is not None and entry_dt > handover_dt:
                    handover_at = str(entry["at"])
                    handover_dt = entry_dt
        handover_id = uuid.uuid4().hex
        updated_request = dict(request)
        updated_request["reviewer"] = reviewer
        updated_request.setdefault("original_reviewer", old_reviewer)
        updated_request["handed_over_to"] = reviewer
        updated_request["handed_over_at"] = handover_at
        updated_request["handed_over_by"] = "Supervisor"
        updated_request["handover_id"] = handover_id
        task["acceptance_review_request"] = updated_request
        fallbacks = list(task.get("seat_fallbacks") or [])
        fallbacks.append({
            "at": handover_at,
            "by": "Supervisor",
            "seat": "reviewer",
            "previous": old_reviewer,
            "current": reviewer,
            "cause": message,
            "candidate_sha": task["candidate_sha"],
        })
        task["seat_fallbacks"] = fallbacks
        previous_update = parse_timestamp(task.get("last_update"))
        if previous_update is not None and previous_update >= parse_timestamp(timestamp):
            later = previous_update.astimezone(timezone.utc).replace(microsecond=0) + timedelta(seconds=1)
            timestamp = later.isoformat().replace("+00:00", "Z")

    if not continuing_failed_evidence:
        task["owner"] = owner
        task["reviewer"] = reviewer
        task.setdefault("candidate_lifecycle_version", 1)
        if owner_changed and os.environ.get("TASK_REASSIGN_REOPEN") == "1":
            task["status"] = "todo"
            clear_candidate_evidence(task)
    task["last_update"] = timestamp
    # A claim-bound transfer hands over the current instructions unchanged.
    # Its message stays in the activity log.
    if claim is None or continuing_failed_evidence or not task.get("next"):
        task["next"] = message

    evidence_ref = os.environ.get("TASK_EVIDENCE_REF", "").strip()
    if evidence_ref:
        refs = list(task.get("evidence_refs", []) or [])
        if evidence_ref not in refs:
            refs.append(evidence_ref)
        task["evidence_refs"] = refs

    for handoff in state.get("handoffs", []) or []:
        if handoff.get("task_id") != task_id or handoff.get("status") == "done":
            continue
        target = canonical_agent_name(handoff.get("to"))
        if target in {old_owner, old_reviewer} and target not in {owner, reviewer}:
            handoff["status"] = "done"
            handoff["resolved_at"] = timestamp

    if handoff_to:
        state.setdefault("handoffs", []).append(
            {
                "task_id": task_id,
                "from": handoff_from,
                "to": handoff_to,
                "message": message,
                "status": "pending",
                "created_at": timestamp,
            }
        )
    log_entry: dict[str, Any] = {
        "ts": timestamp,
        "agent": actor,
        "type": "reassign",
        "task_id": task_id,
        "message": message,
        "owner": owner,
        "reviewer": reviewer,
    }
    if continuing_failed_evidence:
        log_entry["engineering_continuation"] = task["engineering_continuation"]
        if isinstance(state, BoardState):
            state.continuation = ContinuationWrite(*guard_paths, log_entry)
            return
    if transfer:
        if transferring_acceptance:
            log_entry.update({
                "previous_owner": old_owner,
                "claim_snapshot": claim,
                **{key: task[key] for key in ("owner_transfer_id", "candidate_sha", "candidate_generation",
                                              "candidate_branch", "merge_sha")},
            })
        else:
            log_entry.update({
                "previous_reviewer": old_reviewer,
                "claim_snapshot": claim,
                "review_handover_id": handover_id,
                "request_id": updated_request["request_id"],
                "original_reviewer": updated_request["original_reviewer"],
                "handed_over_at": handover_at,
                **{key: task[key] for key in ("candidate_sha", "candidate_generation", "candidate_branch", "merge_sha")},
            })
        transfer.log_entry.update(log_entry)
        state.owner_transfer = transfer
        return
    append_log(log_entry)


def command_resume_blocked(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 3:
        raise SystemExit("Usage: resume-blocked <task-id> <status> <message>")
    task_id, resume_status, message = args[0], str(args[1]).strip().lower(), args[2]
    validate_next_text(message)
    actor = current_actor()
    if actor != "Supervisor" or os.environ.get("ORCH_RUN_ID"):
        raise SystemExit("Only Supervisor can resume a blocked task")
    if resume_status not in {"backlog", "todo", "in_progress", "acceptance"}:
        raise SystemExit(f"Unsupported resume status: {resume_status}")
    resume_basis = os.environ.get("TASK_RESUME_BASIS", "").strip()
    merged_acceptance = resume_basis == MERGED_RUNTIME_ACCEPTANCE_READY
    if (resume_status == "acceptance") != merged_acceptance:
        # Acceptance is reachable only for an already merged candidate.
        raise SystemExit(f"Unsupported resume status: {resume_status}")
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    if task.get("status") != "blocked":
        raise SystemExit(f"{task_id} is not blocked")
    if merged_review_outstanding(task):
        raise SystemExit(
            f"{canonical_agent_name(task.get('reviewer'))} must settle the pending acceptance review "
            f"before {task_id} can resume"
        )
    if collection_was_transferred(task) and not merged_acceptance:
        raise SystemExit(
            f"{task_id} is a transferred acceptance collection; restore acceptance with {MERGED_RUNTIME_ACCEPTANCE_READY}, "
            "or ask its reviewer to reopen it for code changes"
        )
    if not resume_basis:
        _guard_failed_evidence_review(task)
    request = task.get("acceptance_review_request")
    supplied_snapshot_raw = os.environ.get("ACCEPTANCE_REVIEW_SNAPSHOT_JSON", "").strip()
    continuing_failed_evidence = not resume_basis and (
        "engineering_continuation" in task or is_failed_evidence_request(request) or bool(supplied_snapshot_raw)
    )
    if (
        not resume_basis
        and not continuing_failed_evidence
        and unsettled_failed_evidence_history_entry(task) is not None
    ):
        raise SystemExit("Failed evidence assessment requires explicit Supervisor engineering continuation snapshot")
    if merged_acceptance:
        validate_merged_acceptance_resume(state, task)
    elif resume_basis:
        # Every check runs before any mutation or log append: a rejected
        # recovery leaves neither board state nor activity-log residue.
        validate_candidate_ci_resume(state, task, resume_status, resume_basis)
    helper_id = os.environ.get("TASK_RESUME_HELPER_ID", "").strip()
    if continuing_failed_evidence:
        if not message.strip():
            raise SystemExit("Engineering continuation requires a reason")
        if helper_id:
            raise SystemExit("Failed evidence continuation cannot use a helper resume")
        if resume_status != "in_progress":
            raise SystemExit("Failed evidence continuation via resume-blocked must resume to in_progress")
        owner = canonical_agent_name(task.get("owner"))
        reviewer = canonical_agent_name(task.get("reviewer"))
        snapshot, handoff_from, handoff_to, guard_paths = _validate_failed_evidence_continuation(
            state,
            task,
            owner=owner,
            reviewer=reviewer,
            old_owner=owner,
            old_reviewer=reviewer,
            allowed_statuses=("blocked",),
            allow_reviewer_wait_blocker=True,
        )
    elif helper_id:
        reason = parent_resume_blocker(state, task, get_task(state, helper_id))
        if reason:
            raise SystemExit(f"Cannot resume {task_id} via {helper_id}: {reason}")
    timestamp = iso_now()
    if continuing_failed_evidence:
        task["engineering_continuation"] = engineering_continuation(
            task, snapshot, via="resume-blocked", at=timestamp, reason=message,
        )
        state.setdefault("handoffs", []).append(
            {
                "task_id": task_id,
                "from": handoff_from,
                "to": handoff_to,
                "message": message,
                "status": "pending",
                "created_at": timestamp,
            }
        )
    task["status"] = resume_status
    task["last_update"] = timestamp
    task["next"] = message
    task.pop("waiting_for", None)
    if not continuing_failed_evidence:
        task.setdefault("candidate_lifecycle_version", 1)
    # For candidate CI recovery this resolves exactly the fingerprinted set,
    # re-read under the same lock above.
    mark_blockers_resolved(state, task_id)
    if merged_acceptance:
        # The phase the merge would have entered had the task not been
        # blocked; candidate, review, CI and merge evidence stay as recorded.
        transition_after_merge(state, task, message=message, timestamp=timestamp)
        if task.get("status") != "acceptance":
            raise SystemExit("Merged acceptance resume did not restore the acceptance phase")
    elif resume_basis:
        # Same locked transaction: restore the retained review route through
        # the canonical reconcile path. No new handoff or owner authoring.
        command_reconcile_candidate(state, [task_id, message])
        if task.get("status") != "review":
            raise SystemExit("Candidate CI recovery did not restore the original review route")
    log_entry: dict[str, Any] = {
        "ts": timestamp,
        "agent": actor,
        "type": "blocked_task_resumed",
        "task_id": task_id,
        "message": message,
        "resume_status": resume_status,
        "helper_task_id": helper_id or None,
        **({"resume_basis": resume_basis, "candidate_sha": task.get("candidate_sha"),
            "candidate_generation": task.get("candidate_generation")} if resume_basis else {}),
        **({"merge_sha": task.get("merge_sha")} if merged_acceptance else {}),
    }
    if continuing_failed_evidence:
        log_entry["engineering_continuation"] = task["engineering_continuation"]
        if isinstance(state, BoardState):
            state.continuation = ContinuationWrite(*guard_paths, log_entry)
            return
    append_log(log_entry)


def _verify_reassigned_repair(state: dict[str, Any], task: dict[str, Any]) -> None:
    """Recheck the reviewed changes against both Git deliveries under the board lock."""
    request = task["acceptance_review_request"]
    reviewer = canonical_agent_name(task["reviewer"])
    if (not _is_settled_review(task, request) or not reviewer_eligible(task, reviewer)
            or worked_on_it(task, reviewer, canonical_agent_name)
            or _source_author_conflict(task, reviewer, ROOT, canonical_agent_name)):
        raise SystemExit("Merged repair requires an independent reviewer")
    if (merge_reachability(task["merge_sha"]) != "verified"
            or not merge_contains_candidate(task, ROOT) or not merge_contains_candidate(request, ROOT)):
        raise SystemExit("Cannot verify the original and replacement merges")
    try:
        def git(*args: str) -> str:
            return subprocess.run(["git", "--no-replace-objects", *args], cwd=ROOT, check=True,
                                  capture_output=True, text=True, timeout=30).stdout

        git("merge-base", "--is-ancestor", request["merge_sha"], task["merge_sha"])
        times = git("show", "-s", "--format=%ct", task["candidate_sha"], task["merge_sha"]).split()
        if len(times) != 2 or min(map(int, times)) <= parse_timestamp(request["resolved_at"]).timestamp():
            raise SystemExit("Both the repair and its merge must follow the reopen decision")
        # A stacked branch can still contain a helper's commits after a separate
        # squash. Only the locked board and Git together can prove that delivery.
        before = f'{request["merge_sha"]}^1'
        history = git("log", "-z", "--format=%H%n%B", f'{before}..{request["candidate_sha"]}')
        verified_helpers: dict[str, str] = {}
        for entry in history.split("\0"):
            commit, _, message = entry.partition("\n")
            agents = re.findall(r"^LLM-Agent:[ \t]*(.+?)\s*$", message, re.I | re.M)
            if not any(canonical_agent_name(name).casefold() == reviewer.casefold() for name in agents):
                continue
            tasks = re.findall(r"^Task-ID:[ \t]*(.+?)\s*$", message, re.I | re.M)
            if len(tasks) != 1 or tasks[0] == task["id"]:
                raise SystemExit("The reviewer worked on the original delivery")
            helper_id = tasks[0]
            if helper_id not in verified_helpers:
                helper = get_task(state, helper_id)
                if (not helper or not all(isinstance(helper.get(key), str) and re.fullmatch("[0-9a-f]{40}", helper[key])
                                          for key in ("candidate_sha", "merge_sha"))
                        or git("merge-base", helper["merge_sha"], before).strip() != helper["merge_sha"]
                        or not merge_contains_candidate(helper, ROOT)):
                    raise SystemExit("The reviewer worked on the original delivery")
                verified_helpers[helper_id] = helper["candidate_sha"]
            if git("merge-base", commit, verified_helpers[helper_id]).strip() != commit:
                raise SystemExit("The reviewer worked on the original delivery")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit("Cannot verify the history of the merged repair") from exc


def validate_merged_acceptance_resume(state: dict[str, Any], task: dict[str, Any]) -> None:
    """Admit a blocked, already merged task back into its acceptance phase.

    Only the structured board record decides: free-text next/messages never
    grant the route. Every check runs before any mutation or log append.
    """
    task_id = str(task.get("id") or "")
    if any(os.environ.get(name, "").strip() for name in (
        "TASK_RESUME_HELPER_ID", "MERGE_SHA", "CANDIDATE_HEAD_SHA", "CANDIDATE_CI_STATUS",
    )):
        raise SystemExit("Merged acceptance resume cannot use a helper or new candidate observations")
    if task.get("external_gate") or (task.get("task_class") == "release" and task.get("mutates_canonical") is False):
        raise SystemExit("Merged acceptance resume cannot resume an external release gate")
    identity = merged_acceptance_resume_identity(task, activity_log=LOG_FILE)
    if identity is None:
        raise SystemExit(
            "Merged acceptance resume requires an independently reviewed, same-SHA green and merged candidate"
        )
    if not required_acceptance(task) or acceptance_complete(task):
        raise SystemExit("Merged acceptance resume requires outstanding required acceptance evidence")
    if parse_json_env("TASK_RESUME_ACCEPTANCE_IDENTITY_JSON") != identity:
        raise SystemExit("Merged candidate identity changed before acceptance resume")
    if reopened_with_new_reviewer(task):
        _verify_reassigned_repair(state, task)
    try:
        observed_depends_on = json.loads(os.environ.get("TASK_RESUME_DEPENDS_ON_JSON", ""))
        done_statuses = set(json.loads(os.environ.get("TASK_RESUME_DEPENDENCY_DONE_STATUSES", "")))
    except (json.JSONDecodeError, TypeError) as exc:
        raise SystemExit("Merged acceptance resume requires the observed dependency snapshot") from exc
    if (
        not isinstance(observed_depends_on, list)
        or list(task.get("depends_on") or []) != observed_depends_on
        or not done_statuses
        or not dependencies_satisfied(task, {str(row.get("id")): row for row in state.get("tasks", [])}, done_statuses)
    ):
        raise SystemExit("Dependencies changed or are no longer complete")
    if any(
        isinstance(row, dict) and row.get("task_class") == "unblock"
        and row.get("helper_parent") == task_id and row.get("status") != "done"
        for row in state.get("tasks", [])
    ):
        raise SystemExit("Merged acceptance resume cannot bypass an unfinished unblock helper")
    fingerprint, open_count = open_blocker_fingerprint(state.get("blockers"), task_id)
    # Legacy zero/single observations bind the whole set by fingerprint.
    # The Supervisor sends the exact count only after verifying each blocker.
    observed_count = os.environ.get("TASK_RESUME_OPEN_BLOCKER_COUNT")
    if (open_count > 1 or observed_count is not None) and observed_count != str(open_count):
        raise SystemExit("Merged acceptance resume requires the exact open blocker count")
    if os.environ.get("TASK_RESUME_BLOCKER_FINGERPRINT", "").strip() != fingerprint:
        raise SystemExit("Open blockers changed after the Supervisor observation")


def validate_candidate_ci_resume(
    state: dict[str, Any], task: dict[str, Any], resume_status: str, resume_basis: str
) -> None:
    task_id = str(task.get("id") or "")
    if resume_basis != CANDIDATE_CI_RECOVERED or resume_status != "in_progress":
        raise SystemExit("Unsupported candidate CI recovery disposition")
    if os.environ.get("TASK_RESUME_HELPER_ID", "").strip() or os.environ.get("MERGE_SHA", "").strip():
        raise SystemExit("Candidate CI recovery cannot use a helper or merge observation")
    if task.get("external_gate") or (task.get("task_class") == "release" and task.get("mutates_canonical") is False):
        raise SystemExit("Candidate CI recovery cannot resume an external release gate")
    identity = {key: task.get(key) for key in CANDIDATE_CI_RECOVERY_IDENTITY_KEYS}
    if any(not isinstance(value, str) or not value.strip() for value in identity.values()):
        raise SystemExit("Candidate CI recovery requires a complete candidate identity")
    if parse_json_env("TASK_RESUME_CANDIDATE_IDENTITY_JSON") != identity:
        raise SystemExit("Candidate identity changed before CI recovery")
    if os.environ.get("TASK_RESUME_CHAIR_PR_URL", "").strip() != identity["pr_url"]:
        raise SystemExit("Bound candidate PR differs from the Chair-observed PR")
    try:
        observed_depends_on = json.loads(os.environ.get("TASK_RESUME_DEPENDS_ON_JSON", ""))
        done_statuses = set(json.loads(os.environ.get("TASK_RESUME_DEPENDENCY_DONE_STATUSES", "")))
    except (json.JSONDecodeError, TypeError) as exc:
        raise SystemExit("Candidate CI recovery requires the observed dependency snapshot") from exc
    if (
        not isinstance(observed_depends_on, list)
        or list(task.get("depends_on") or []) != observed_depends_on
        or not done_statuses
        or not dependencies_satisfied(task, {str(row.get("id")): row for row in state.get("tasks", [])}, done_statuses)
    ):
        raise SystemExit("Dependencies changed or are no longer complete")
    if task.get("merge_sha") or not candidate_review_handoff_is_current(task):
        raise SystemExit("Candidate CI recovery requires the original current owner handoff")
    fingerprint, open_count = open_blocker_fingerprint(state.get("blockers"), task_id)
    if open_count != 1:
        # Never resolve an unrelated co-existing blocker along with the CI one.
        raise SystemExit("Candidate CI recovery requires exactly one open blocker")
    if os.environ.get("TASK_RESUME_BLOCKER_FINGERPRINT", "").strip() != fingerprint:
        raise SystemExit("Open blockers changed after the Chair observation")
    if (
        os.environ.get("CANDIDATE_HEAD_SHA", "").strip() != identity["candidate_sha"]
        or os.environ.get("CANDIDATE_BRANCH", "").strip() != identity["candidate_branch"]
        or os.environ.get("PR_URL", "").strip() != identity["pr_url"]
        # `queued`: every check on the PR passed and only the full check, which
        # starts after approval, is outstanding.
        or os.environ.get("CANDIDATE_CI_STATUS", "").strip().lower() not in {"success", "queued"}
    ):
        raise SystemExit("Candidate CI recovery requires matching successful PR observation")


def _guard_failed_evidence_review(task: dict[str, Any]) -> None:
    request = task.get("acceptance_review_request")
    if is_failed_evidence_request(request) and request.get("state") == "pending":
        raise SystemExit("Await the assigned evidence reviewer. The failed candidate remains frozen")


def _guard_continuation_worker(task: dict[str, Any]) -> None:
    if "engineering_continuation" not in task:
        return
    # The shared worker guard only runs for a named run with a recognized
    # role. Partial dispatch metadata must never turn it into a direct command.
    if any(os.environ.get(key) for key in (
        "ORCH_RUN_ID", "ORCH_DISPATCH_ROLE", "ORCH_DISPATCH_AGENT", "ORCH_DISPATCH_TASK_ID",
        "ORCH_DISPATCH_CANDIDATE_SHA", "ORCH_DISPATCH_CANDIDATE_GENERATION", "ORCH_DISPATCH_LEASE_ID",
    )) and (not os.environ.get("ORCH_RUN_ID", "").strip() or os.environ.get("ORCH_DISPATCH_ROLE") != "owner"):
        raise SystemExit("Engineering continuation requires a bound owner worker")


def _owner_continuation(state: dict[str, Any], task: dict[str, Any]) -> dict[str, Any] | None:
    """A frozen assessment authorizes work only while its Supervisor record still matches."""
    if "engineering_continuation" not in task:
        if (is_failed_evidence_request(task.get("acceptance_review_request"))
                or unsettled_failed_evidence_history_entry(task) is not None):
            raise SystemExit("Failed evidence assessment requires explicit Supervisor engineering handoff")
        return None
    _guard_continuation_worker(task)
    if (not current_engineering_continuation(task)
            or worked_on_it(task, task["reviewer"], canonical_agent_name)
            or any(b.get("task_id") == task["id"] and b.get("status") == "open" for b in state.get("blockers", []))):
        raise SystemExit("Engineering continuation is held or no longer matches its ruling")
    return deepcopy(task)


def _record_owner_action(
    state: dict[str, Any], source: dict[str, Any] | None, entry: dict[str, Any],
) -> None:
    """Defer the activity entry until the runtime holds have been checked under both locks."""
    if source is None:
        append_log(entry)
        return
    if not isinstance(state, BoardState):
        raise SystemExit("Engineering continuation requires a board transaction")
    runtime, approvals, _ = _resolve_runtime_guard_paths(STATUS_FILE, os.environ)
    state.continuation = ContinuationWrite(runtime, approvals, entry, source)


def command_start(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 2:
        raise SystemExit("Usage: start <task-id> <message>")
    task_id, message = args[0], args[1]
    validate_next_text(message)
    actor = current_actor()
    ensure_agent(actor)
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    if task.get("owner") != actor:
        raise SystemExit(f"Only the owner ({task.get('owner')}) can start {task_id}")
    _guard_failed_evidence_review(task)
    continuing = _owner_continuation(state, task)
    if not tracked_dependencies_ready(state, task):
        raise SystemExit("Tracked delivery is no longer ready")
    if delivery_is_merged(task):
        raise SystemExit(
            f"Cannot start {task_id} from {task['status']}; use note/progress for a status report, "
            "record-acceptance for evidence, or an explicit reviewer reopen for code changes"
        )
    timestamp = iso_now()
    if task.get("candidate_sha") and not continuing:
        # Explicit owner work requires a fresh handoff, even at the same SHA.
        task["candidate_review_handoff"] = None
    task["status"] = "in_progress"
    task["last_update"] = timestamp
    task["next"] = message
    mark_handoffs_done_for_actor(state, task_id, actor)
    mark_blockers_resolved(state, task_id)
    _record_owner_action(state, continuing, {
        "ts": timestamp, "agent": actor, "type": "start", "task_id": task_id, "message": message,
    })


def command_progress(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 2:
        raise SystemExit("Usage: progress <task-id> <message>")
    task_id, message = args[0], args[1]
    validate_next_text(message)
    actor = current_actor()
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    if task.get("owner") != actor:
        raise SystemExit(f"Only the owner ({task.get('owner')}) can progress {task_id}")
    continuing = _owner_continuation(state, task) if "engineering_continuation" in task else None
    if task.get("status") != "blocked" and delivery_is_merged(task):
        # Acceptance workers report verification progress without changing the
        # already merged candidate. Reopening implementation is a separate
        # reviewer action; a status report must never discard its provenance.
        command_note(state, args)
        return
    timestamp = iso_now()
    if task["status"] in {"backlog", "todo", "integrating"}:
        if not tracked_dependencies_ready(state, task):
            raise SystemExit("Tracked delivery is no longer ready")
        task["status"] = "in_progress"
        clear_candidate_evidence(task)
    task["last_update"] = timestamp
    task["next"] = message
    mark_handoffs_done_for_actor(state, task_id, actor)
    _record_owner_action(state, continuing, {
        "ts": timestamp, "agent": actor, "type": "progress", "task_id": task_id, "message": message,
    })


def command_note(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 2:
        raise SystemExit("Usage: note <task-id> <message>")
    task_id, message = args[0], args[1]
    validate_next_text(message)
    actor = current_actor()
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    _guard_continuation_worker(task)
    timestamp = iso_now()
    task["last_update"] = timestamp
    task["next"] = message
    append_log({"ts": timestamp, "agent": actor, "type": "note", "task_id": task_id, "message": message})


def _require_valid_history_list(task: dict[str, Any]) -> None:
    if "acceptance_review_history" in task and not isinstance(task.get("acceptance_review_history"), list):
        raise SystemExit("Malformed acceptance_review_history")


def _next_observation_seq(source: dict[str, Any]) -> int:
    prev_seq = source.get("observation_seq")
    return (
        prev_seq if isinstance(prev_seq, int) and not isinstance(prev_seq, bool) and prev_seq >= 1 else 0
    ) + 1


def _sync_history_observation_seq(task: dict[str, Any], request_id: Any, seq: int) -> None:
    history = task.get("acceptance_review_history")
    if isinstance(history, list) and history and isinstance(history[-1], dict):
        if history[-1].get("request_id") == request_id:
            prev = history[-1].get("observation_seq")
            prev_int = prev if isinstance(prev, int) and not isinstance(prev, bool) and prev >= 1 else 0
            history[-1]["observation_seq"] = max(prev_int, seq)


def _has_unrelated_open_blocker(
    state: dict[str, Any], task_id: str, *, owner: str, reviewer: str
) -> bool:
    for blocker in state.get("blockers", []) or []:
        if not isinstance(blocker, dict) or blocker.get("task_id") != task_id or blocker.get("status") != "open":
            continue
        if (
            canonical_agent_name(blocker.get("owner")),
            canonical_agent_name(blocker.get("waiting_for")),
        ) != (owner, reviewer):
            return True
    return False


def _build_invalidated_failed_evidence_request(
    entry: dict[str, Any],
    *,
    timestamp: str,
    actor: str,
    reason: str,
    observation_seq: int,
    observed_head_sha: str | None = None,
    observed_ci_status: Any = None,
    observed_ci_sha: Any = None,
    observed_ci_run_url: Any = None,
    observed_pr_url: Any = None,
    observed_handoff_current: bool | None = None,
    system_block_source: str | None = None,
    system_block_run_id: str | None = None,
) -> dict[str, Any]:
    built = deepcopy(entry)
    for obs_key in (
        "observed_head_sha",
        "observed_ci_status",
        "observed_ci_sha",
        "observed_ci_run_url",
        "observed_pr_url",
        "observed_handoff_current",
        "system_block_source",
        "system_block_run_id",
    ):
        built.pop(obs_key, None)
    built.update({
        "state": "invalidated",
        "previous_state": entry.get("state"),
        "invalidated_at": timestamp,
        "invalidated_by": actor,
        "invalidated_reason": reason,
        "observation_seq": observation_seq,
    })
    if reason == "candidate_head_changed":
        built["observed_head_sha"] = observed_head_sha
    else:
        built.update({
            "observed_ci_status": observed_ci_status,
            "observed_ci_sha": observed_ci_sha,
            "observed_ci_run_url": observed_ci_run_url,
            "observed_pr_url": observed_pr_url,
            "observed_handoff_current": observed_handoff_current,
        })
    if system_block_source and system_block_run_id:
        built["system_block_source"] = system_block_source
        built["system_block_run_id"] = system_block_run_id
    return built


def _has_declined_failed_evidence_in_history(task: dict[str, Any], snapshot: dict[str, str]) -> bool:
    _require_valid_history_list(task)
    history = task.get("acceptance_review_history") or []
    match_keys = (
        "candidate_sha",
        "candidate_generation",
        "product_sha",
        "ci_status",
        "ci_sha",
        "ci_run_url",
        "pr_url",
    )
    return any(
        isinstance(entry, dict)
        and is_failed_evidence_request(entry)
        and entry.get("state") == "declined"
        and all(entry.get(key) == snapshot.get(key) for key in match_keys)
        for entry in history
    )


def _can_replace_invalidated_failed_evidence(
    task: dict[str, Any],
    existing: Any,
    snapshot: dict[str, str],
) -> bool:
    if not is_failed_evidence_request(existing) or existing.get("state") != "invalidated":
        return False
    if _has_declined_failed_evidence_in_history(task, snapshot):
        return False
    if existing.get("previous_state") == "pending":
        return True
    return any(
        existing.get(key) != snapshot.get(key)
        for key in ("ci_status", "ci_sha", "ci_run_url", "pr_url")
    )


def _require_acceptance_review_snapshot(
    task: dict[str, Any], *, allow_invalidated_replacement: bool = False
) -> dict[str, str]:
    try:
        supplied_snapshot = parse_json_env("ACCEPTANCE_REVIEW_SNAPSHOT_JSON")
    except (ValueError, TypeError) as exc:
        raise SystemExit(f"Invalid ACCEPTANCE_REVIEW_SNAPSHOT_JSON: {exc}") from exc
    snapshot = review_request_snapshot(acceptance_review_view(task), supplied_snapshot)
    if snapshot is None:
        raise SystemExit("Review requires a locked acceptance candidate or a current failed evidence handoff")
    if supplied_snapshot != snapshot:
        raise SystemExit("ACCEPTANCE_REVIEW_SNAPSHOT_JSON must exactly match the current original-task snapshot")
    if is_failed_evidence_request(snapshot):
        reviewer = snapshot["reviewer"]
        existing = task.get("acceptance_review_request")
        eligible_task = task
        if (
            allow_invalidated_replacement
            and _can_replace_invalidated_failed_evidence(task, existing, snapshot)
        ):
            eligible_task = {k: v for k, v in task.items() if k != "acceptance_review_request"}
        if (not reviewer_eligible(eligible_task, reviewer) or _source_independent(task, reviewer, ROOT) is not True
                or resolve_full_commit_sha(snapshot["product_sha"]) != snapshot["product_sha"]):
            raise SystemExit("Failed evidence review requires independent attribution and a pinned product commit")
    return snapshot


def command_request_acceptance_review(state: dict[str, Any], args: list[str]) -> None:
    if len(args) != 3 or any(not value.strip() for value in args):
        raise SystemExit("Usage: request-acceptance-review <task-id> <reason> <evidence-ref>")
    task_id, reason, evidence_ref = args
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    actor = current_actor()
    if "engineering_continuation" in task:
        raise SystemExit("Engineering continuation requires a new candidate")
    if actor not in {task.get("owner"), task.get("reviewer"), "Supervisor"}:
        raise SystemExit("Only the owner, reviewer, or Supervisor can request acceptance review")
    snapshot = _require_acceptance_review_snapshot(task, allow_invalidated_replacement=True)
    if is_failed_evidence_request(snapshot):
        if _has_declined_failed_evidence_in_history(task, snapshot):
            raise SystemExit("Review already recorded. Do not replace an existing decision or replay this handoff")
        existing = task.get("acceptance_review_request")
        if existing is not None and not _can_replace_invalidated_failed_evidence(task, existing, snapshot):
            raise SystemExit("Review already recorded. Do not replace an existing decision or replay this handoff")
        for blocker in state.get("blockers", []):
            if (blocker.get("task_id") == task_id and blocker.get("status") == "open"
                    and (blocker.get("owner"), blocker.get("waiting_for")) != (task["owner"], task["reviewer"])):
                raise SystemExit("A different open blocker is holding this task")
    if pending_acceptance_review(acceptance_review_view(task)):
        raise SystemExit("An acceptance review request is already pending; await the assigned reviewer")
    request = {
        **snapshot, "request_id": uuid.uuid4().hex, "state": "pending",
        "requested_by": actor, "requested_at": iso_now(), "reason": reason, "evidence_ref": evidence_ref,
    }
    task["acceptance_review_request"] = request
    append_log({"ts": request["requested_at"], "agent": actor, "type": "acceptance_review_requested",
                "task_id": task_id, "message": reason, "request": dict(request)})


def _require_pending_acceptance_review(task: dict[str, Any], request_id: str) -> dict[str, Any]:
    snapshot = _require_acceptance_review_snapshot(task)
    request = pending_acceptance_review(acceptance_review_view(task))
    if (request is None or request_id != request["request_id"]
            or any(request.get(k) != v for k, v in snapshot.items())):
        raise SystemExit("Acceptance review request changed; discard stale decision")
    return dict(request)


def _resolve_acceptance_review(task: dict[str, Any], request: dict[str, Any], state: str, message: str) -> None:
    resolved = {**request, "state": state, "resolved_by": current_actor(), "resolved_at": iso_now(),
                "resolution": message}
    if is_failed_evidence_request(request):
        resolved["resolved_run_id"] = os.environ.get("ORCH_RUN_ID")
    task["acceptance_review_request"] = resolved
    append_log({"ts": resolved["resolved_at"], "agent": current_actor(), "type": "acceptance_review_resolved",
                "task_id": task["id"], "message": message, "request": dict(resolved)})


def command_decline_acceptance_review(state: dict[str, Any], args: list[str]) -> None:
    if len(args) != 3 or any(not value.strip() for value in args):
        raise SystemExit("Usage: decline-acceptance-review <task-id> <request-id> <message>")
    task = get_task(state, args[0])
    if task is None:
        raise SystemExit(f"Unknown task: {args[0]}")
    if current_actor() != task.get("reviewer") or current_actor() == task.get("owner"):
        raise SystemExit("Only the assigned reviewer can decline acceptance review")
    request = _require_pending_acceptance_review(task, args[1])
    _resolve_acceptance_review(task, request, "declined", args[2])


def command_reopen(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 2:
        raise SystemExit("Usage: reopen <task-id> <message>")
    task_id, message = args[0], args[1]
    validate_next_text(message)
    actor = current_actor()
    ensure_agent(actor)
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    owner = canonical_agent_name(task.get("owner"))
    reviewer = canonical_agent_name(task.get("reviewer"))
    if actor not in {owner, reviewer}:
        raise SystemExit(f"Only the owner ({owner}) or reviewer ({reviewer}) can reopen {task_id}")
    if is_failed_evidence_request(task.get("acceptance_review_request")):
        raise SystemExit("Record findings with decline-acceptance-review. Evidence review cannot reopen the source")
    unsettled = unsettled_failed_evidence_history_entry(task)
    if unsettled is not None and (actor != reviewer or task.get("status") != "review"):
        raise SystemExit("Failed evidence assessment requires explicit Supervisor engineering handoff before reopening")
    if delivery_is_merged(task) and actor != reviewer:
        raise SystemExit(f"Only the reviewer ({reviewer}) can reopen {task_id} from {task['status']}")
    reviewed_sha = os.environ.get("REVIEWED_SHA", "").strip()
    if reviewed_sha and reviewed_sha != str(task.get("candidate_sha") or ""):
        raise SystemExit("REVIEWED_SHA must match the candidate being reopened")
    request = task.get("acceptance_review_request")
    if acceptance_review_view(task).get("status") == "acceptance" and request is not None:
        if not isinstance(request, dict) or request.get("state") not in ("declined", "reopened"):
            request = _require_pending_acceptance_review(task, os.environ.get("ACCEPTANCE_REVIEW_REQUEST_ID", ""))
            _resolve_acceptance_review(task, request, "reopened", message)
    timestamp = iso_now()
    if unsettled is not None:
        new_generation = uuid.uuid4().hex
        unsettled.update({
            "settled_at": timestamp,
            "settled_by": actor,
            "settled_reason": message,
            "settled_via": "reopen",
            "next_candidate_generation": new_generation,
        })
        task["candidate_generation"] = new_generation
    task["status"] = "in_progress"
    clear_candidate_evidence(task)
    task.pop("acceptance_evidence", None)
    task["last_update"] = timestamp
    task["next"] = message
    task.pop("waiting_for", None)
    mark_blockers_resolved(state, task_id)
    mark_handoffs_done(state, task_id)
    if actor == reviewer and owner and owner != reviewer:
        state.setdefault("handoffs", []).append(
            {
                "task_id": task_id,
                "from": reviewer,
                "to": owner,
                "message": message,
                "status": "pending",
                "created_at": timestamp,
            }
        )
    append_log({"ts": timestamp, "agent": actor, "type": "reopen", "task_id": task_id, "message": message})


def command_handoff(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 3:
        raise SystemExit("Usage: handoff <task-id> <to-agent> <message>")
    task_id, to_agent, message = args[0], canonical_agent_name(args[1]), args[2]
    validate_next_text(message)
    actor = current_actor()
    ensure_agent(actor)
    ensure_agent(to_agent)
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    if task.get("owner") != actor:
        raise SystemExit(f"Only the owner ({task.get('owner')}) can hand off {task_id} for review")
    _guard_failed_evidence_review(task)
    continuing = _owner_continuation(state, task)
    if delivery_is_merged(task):
        raise SystemExit(
            f"Cannot hand off {task_id} from {task['status']}: its candidate is already merged. "
            "Use record-acceptance for evidence, or an explicit reviewer reopen for code changes"
        )
    if not tracked_dependencies_ready(state, task):
        raise SystemExit("Tracked delivery is no longer ready")
    if task.get("reviewer") != to_agent:
        raise SystemExit(
            f"{task_id} handoff target must match the assigned reviewer ({task.get('reviewer')}); reassign reviewer first if needed"
        )
    candidate_sha = os.environ.get("CANDIDATE_SHA", "").strip()
    candidate_branch = os.environ.get("CANDIDATE_BRANCH", "").strip()
    if candidate_required(task):
        if not candidate_sha:
            raise SystemExit("handoff requires CANDIDATE_SHA for canonical tasks")
        resolved_sha = resolve_full_commit_sha(candidate_sha)
        if resolved_sha is None:
            raise SystemExit(f"CANDIDATE_SHA does not resolve to a local commit: {candidate_sha}")
        # Store the full SHA, never the abbreviation the caller typed. GitHub
        # reports full SHAs and every downstream check compares exactly.
        candidate_sha = resolved_sha
        if not candidate_branch:
            raise SystemExit("handoff requires CANDIDATE_BRANCH for canonical tasks")
    else:
        candidate_sha = "not_applicable"
        candidate_branch = "not_applicable"

    timestamp = iso_now()
    generation = uuid.uuid4().hex
    handoff = {
        "owner": actor, "reviewer": to_agent, "candidate_sha": candidate_sha,
        "candidate_branch": candidate_branch, "candidate_generation": generation,
    }
    if continuing:
        if candidate_sha == task["acceptance_review_request"]["candidate_sha"]:
            raise SystemExit("Engineering continuation requires a different candidate SHA")
        proposed = {**task, **handoff, "candidate_review_handoff": handoff}
        if _source_independent(proposed, to_agent, ROOT) is not True:
            raise SystemExit("Replacement candidate requires an independent reviewer")
        _archive_continued_review(task, timestamp, generation, candidate_sha)
    clear_candidate_evidence(task)
    task.update(handoff)
    task["candidate_review_handoff"] = handoff
    pr_url = os.environ.get("PR_URL", "").strip()
    if pr_url:
        task["pr_url"] = pr_url
    task["status"] = "review"
    task["last_update"] = timestamp
    task["next"] = message
    mark_handoffs_done_for_actor(state, task_id, actor)
    mark_blockers_resolved(state, task_id)
    state.setdefault("handoffs", []).append(
        {
            "task_id": task_id,
            "from": actor,
            "to": to_agent,
            "message": message,
            "status": "pending",
            "created_at": timestamp,
        }
    )
    _record_owner_action(
        state, continuing,
        {
            "ts": timestamp,
            "agent": actor,
            "type": "candidate_handoff",
            "task_id": task_id,
            "candidate_sha": candidate_sha,
            "message": f"Candidate {candidate_sha[:12]} handed to {to_agent}: {message}",
        }
    )


def command_blocker(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 3:
        raise SystemExit("Usage: blocker <task-id> <message> <waiting-for>")
    task_id, message, waiting_for = args[0], args[1], canonical_agent_name(args[2])
    validate_next_text(message)
    actor = current_actor()
    ensure_agent(actor)
    ensure_agent(waiting_for)
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    if task.get("owner") != actor:
        raise SystemExit(f"Only the owner ({task.get('owner')}) can block {task_id}")
    _guard_failed_evidence_review(task)
    _guard_continuation_worker(task)
    if (
        task.get("acceptance_review_request") is None
        and unsettled_failed_evidence_history_entry(task) is not None
    ):
        raise SystemExit("Failed evidence assessment requires explicit Supervisor engineering handoff before blocking restored review")
    timestamp = iso_now()
    task["status"] = "blocked"
    task["waiting_for"] = waiting_for
    task["last_update"] = timestamp
    task["next"] = message
    mark_handoffs_done_for_actor(state, task_id, actor)
    state.setdefault("blockers", []).append(
        {
            "task_id": task_id,
            "owner": actor,
            "waiting_for": waiting_for,
            "message": message,
            "status": "open",
            "created_at": timestamp,
        }
    )
    append_log({"ts": timestamp, "agent": actor, "type": "blocker", "task_id": task_id, "message": f"Blocked on {waiting_for}: {message}"})


def command_system_block(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 2:
        raise SystemExit("Usage: system-block <task-id> <message>")
    task_id, message = args[0], args[1]
    validate_next_text(message)
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    _guard_failed_evidence_review(task)
    _guard_continuation_worker(task)
    timestamp = iso_now()
    previous_status = str(task.get("status") or "").lower()
    actor = current_actor("Supervisor")
    owner = canonical_agent_name(task.get("owner"))
    reviewer = canonical_agent_name(task.get("reviewer"))
    run_id = os.environ.get("ORCH_RUN_ID", "").strip()
    dispatch_role = os.environ.get("ORCH_DISPATCH_ROLE", "").strip()
    dispatch_agent = canonical_agent_name(os.environ.get("ORCH_DISPATCH_AGENT"))
    dispatch_task_id = os.environ.get("ORCH_DISPATCH_TASK_ID", "").strip()
    dispatch_sha = os.environ.get("ORCH_DISPATCH_CANDIDATE_SHA", "").strip()
    dispatch_gen = os.environ.get("ORCH_DISPATCH_CANDIDATE_GENERATION", "").strip()
    producer = os.environ.get("AI_STATUS_PRODUCER", "").strip()
    is_reviewer_worker_block = (
        previous_status == "review"
        and not task.get("waiting_for")
        and not any(task.get(k) for k in FAILED_EVIDENCE_HOLD_FIELDS)
        and bool(reviewer)
        and reviewer != owner
        and not _has_unrelated_open_blocker(state, task_id, owner=owner, reviewer=reviewer)
        and bool(run_id)
        and dispatch_role == "reviewer"
        and dispatch_agent == reviewer
        and dispatch_task_id == task_id
        and bool(dispatch_sha)
        and dispatch_sha == str(task.get("candidate_sha") or "")
        and bool(dispatch_gen)
        and dispatch_gen == str(task.get("candidate_generation") or "")
        and (
            (actor == "Supervisor" and producer == "worker_result_recovery")
            or actor == reviewer
        )
    )
    system_block_source: str | None = None
    system_block_run_id: str | None = None
    if task.get("acceptance_review_request") is None:
        unsettled = unsettled_failed_evidence_history_entry(task)
        if unsettled is not None and task.get("ci_status") in FAILED_EVIDENCE_CI_STATUSES:
            system_block_source = (
                "worker_result_recovery"
                if (actor == "Supervisor" and producer == "worker_result_recovery")
                else "reviewer_worker"
            ) if is_reviewer_worker_block else None
            system_block_run_id = run_id if is_reviewer_worker_block else None
            next_seq = _next_observation_seq(unsettled)
            unsettled["observation_seq"] = next_seq
            task["acceptance_review_request"] = _build_invalidated_failed_evidence_request(
                unsettled,
                timestamp=timestamp,
                actor="Supervisor" if is_reviewer_worker_block else actor,
                reason="ci_observation_changed",
                observation_seq=next_seq,
                observed_ci_status=task.get("ci_status"),
                observed_ci_sha=task.get("ci_sha"),
                observed_ci_run_url=task.get("ci_run_url"),
                observed_pr_url=task.get("pr_url"),
                observed_handoff_current=candidate_review_handoff_is_current(task),
                system_block_source=system_block_source,
                system_block_run_id=system_block_run_id,
            )
            if is_reviewer_worker_block:
                task["waiting_for"] = reviewer
    task["status"] = "blocked"
    task["next"] = message
    task["last_update"] = timestamp
    evidence_ref = os.environ.get("EVIDENCE_REF", "").strip()
    if evidence_ref:
        refs = list(task.get("evidence_refs") or [])
        if evidence_ref not in refs:
            refs.append(evidence_ref)
        task["evidence_refs"] = refs
    log_entry: dict[str, Any] = {
        "ts": timestamp,
        "agent": actor,
        "type": "system_block",
        "task_id": task_id,
        "message": message,
    }
    if system_block_source and system_block_run_id:
        log_entry.update({
            "waiting_for": reviewer,
            "system_block_source": system_block_source,
            "system_block_run_id": system_block_run_id,
        })
    append_log(log_entry)


def command_done(state: dict[str, Any], args: list[str]) -> None:
    raise SystemExit(
        "done is derived by the candidate lifecycle. Owners hand off a locked candidate; "
        "reviewers approve it; the GitHub bus records same-SHA CI and merge; "
        "record-acceptance supplies any remaining external evidence."
    )


def command_approve(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 2:
        raise SystemExit("Usage: approve <task-id> <message>")
    task_id, message = args[0], args[1]
    validate_next_text(message)
    actor = current_actor()
    ensure_agent(actor)
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    if task.get("reviewer") != actor:
        raise SystemExit(f"Only the reviewer ({task.get('reviewer')}) can approve {task_id}")
    if task.get("status") != "review":
        raise SystemExit(f"{task_id} must be in review before it can move to integrating")
    if not tracked_dependencies_ready(state, task):
        raise SystemExit("Tracked delivery is no longer ready")
    if not candidate_is_locked(task):
        raise SystemExit(f"{task_id} has no locked candidate to approve")

    candidate_sha = str(task.get("candidate_sha") or "")
    reviewed_sha = os.environ.get("REVIEWED_SHA", "").strip() or candidate_sha
    # A reviewer naming the candidate in abbreviated form is naming the same
    # commit, so resolve both before rejecting. What gets recorded is always
    # candidate_sha itself: reviewed_sha has to stay byte-identical to it,
    # because every later gate compares the two with exact equality.
    if reviewed_sha != candidate_sha:
        resolved_reviewed = resolve_full_commit_sha(reviewed_sha)
        resolved_candidate = resolve_full_commit_sha(candidate_sha)
        if (
            resolved_reviewed is None
            or resolved_candidate is None
            or resolved_reviewed != resolved_candidate
        ):
            raise SystemExit("REVIEWED_SHA must exactly match CANDIDATE_SHA")
    reviewed_sha = candidate_sha

    if not candidate_required(task):
        validate_completion_handoffs(state, task, message)

    if not reviewer_eligible(task, actor):
        raise SystemExit("Reviewer is not independent for this candidate")
    timestamp = iso_now()
    unsettled = unsettled_failed_evidence_history_entry(task)
    if unsettled is not None:
        unsettled.update({
            "settled_at": timestamp,
            "settled_by": actor,
            "settled_reason": message,
            "settled_via": "approve",
            "settled_reviewed_sha": reviewed_sha,
        })
    task["reviewed_sha"] = reviewed_sha
    task["last_update"] = timestamp
    task["next"] = message
    task.pop("waiting_for", None)

    review_notes = parse_delimited_env("REVIEW_NOTES_ZH")
    if review_notes:
        task["review_notes_zh"] = review_notes

    review_file = os.environ.get("REVIEW_FILE", "").strip()
    if review_file:
        task["review_file"] = review_file

    mark_blockers_resolved(state, task_id)
    mark_handoffs_done(state, task_id)
    if candidate_required(task):
        task["status"] = "integrating"
    else:
        task["merge_sha"] = "not_applicable"
        transition_after_merge(state, task, message=message, timestamp=timestamp)
    append_log(
        {
            "ts": timestamp,
            "agent": actor,
            "type": "candidate_approved",
            "task_id": task_id,
            "candidate_sha": reviewed_sha,
            "message": message,
        }
    )


def command_reconcile_candidate(state: dict[str, Any], args: list[str]) -> None:
    if not args:
        raise SystemExit("Usage: reconcile-candidate <task-id> [message]")
    task_id = args[0]
    if len(args) > 1:
        validate_next_text(args[1])
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    if task.get("status") == "done":
        return

    candidate_sha = str(task.get("candidate_sha") or "").strip()
    if not candidate_sha or candidate_sha == "not_applicable":
        return
    expected_generation = os.environ.get("EXPECTED_CANDIDATE_GENERATION", "").strip()
    if expected_generation and str(task.get("candidate_generation") or "").strip() != expected_generation:
        return
    if "engineering_continuation" in task:
        # The owner can push the repair before handoff. A bus observation
        # of that branch cannot submit it or restore review of the old SHA.
        return
    if merged_delivery_is_fixed(task):
        # What happens to the branch or pull request after the merge cannot
        # settle the reviewer's decision or drop the delivery it is about.
        return
    head_sha = os.environ.get("CANDIDATE_HEAD_SHA", "").strip()
    ci_status = os.environ.get("CANDIDATE_CI_STATUS", "").strip().lower()
    merge_sha = os.environ.get("MERGE_SHA", "").strip()
    timestamp = iso_now()

    if ci_status and ci_status not in CANDIDATE_CI_STATUSES:
        raise SystemExit(f"CANDIDATE_CI_STATUS must be one of: {', '.join(sorted(CANDIDATE_CI_STATUSES))}")
    observed_checks = {
        field: os.environ.get(name, "").strip() for name, field in CANDIDATE_CHECK_FIELDS.items()
    }
    for field in ("quick_check_status", "full_check_status"):
        if observed_checks[field] and observed_checks[field] not in CANDIDATE_CHECK_STATUSES:
            raise SystemExit(f"{field} must be one of: {', '.join(sorted(CANDIDATE_CHECK_STATUSES))}")
    if head_sha and commit_sha_differs(candidate_sha, head_sha):
        _require_valid_history_list(task)
        existing_req = task.get("acceptance_review_request")
        req_state = existing_req.get("state") if is_failed_evidence_request(existing_req) else None
        preserve_invalidated = is_failed_evidence_request(existing_req) and (
            req_state in ("declined", "invalidated")
            or (req_state == "pending" and task.get("status") != "blocked")
        )
        archived_head: dict[str, Any] | None = None
        invalidated_head_request: dict[str, Any] | None = None
        if preserve_invalidated:
            resolved_head_sha = resolve_full_commit_sha(head_sha) or head_sha
            if req_state in ("declined", "pending"):
                archived_head = {
                    **deepcopy(existing_req),
                    "invalidated_at": timestamp,
                    "invalidated_by": current_actor("Supervisor"),
                    "invalidated_reason": "candidate_head_changed",
                    "observed_head_sha": resolved_head_sha,
                    "observation_seq": 1,
                }
                history = task.get("acceptance_review_history")
                if history is None:
                    task["acceptance_review_history"] = [archived_head]
                else:
                    history.append(archived_head)
                invalidated_head_request = {
                    **deepcopy(archived_head),
                    "state": "invalidated",
                    "previous_state": req_state,
                    "observation_seq": 1,
                }
            else:
                next_seq = _next_observation_seq(existing_req)
                _sync_history_observation_seq(task, existing_req.get("request_id"), next_seq)
                invalidated_head_request = deepcopy(existing_req)
                for obs_key in (
                    "observed_ci_status",
                    "observed_ci_sha",
                    "observed_ci_run_url",
                    "observed_pr_url",
                    "observed_handoff_current",
                ):
                    invalidated_head_request.pop(obs_key, None)
                invalidated_head_request.update({
                    "invalidated_at": timestamp,
                    "invalidated_by": current_actor("Supervisor"),
                    "invalidated_reason": "candidate_head_changed",
                    "observed_head_sha": resolved_head_sha,
                    "observation_seq": next_seq,
                })
        elif existing_req is None:
            unsettled_head = unsettled_failed_evidence_history_entry(task)
            if unsettled_head is not None:
                resolved_head_sha = resolve_full_commit_sha(head_sha) or head_sha
                next_seq = _next_observation_seq(unsettled_head)
                unsettled_head["observation_seq"] = next_seq
                invalidated_head_request = _build_invalidated_failed_evidence_request(
                    unsettled_head,
                    timestamp=timestamp,
                    actor=current_actor("Supervisor"),
                    reason="candidate_head_changed",
                    observation_seq=next_seq,
                    observed_head_sha=resolved_head_sha,
                )
        # Invalidate the source, never a separate hold. The blocker message
        # and waiting_for still describe what must happen before resumption.
        message = "Candidate changed after review; previous review and CI evidence were invalidated."
        if task.get("status") != "blocked":
            task["status"] = "in_progress"
            task["next"] = message
        clear_candidate_evidence(task)
        if invalidated_head_request is not None:
            task["acceptance_review_request"] = invalidated_head_request
        task["last_update"] = timestamp
        mark_handoffs_done(state, task_id)
        append_log(
            {
                "ts": timestamp,
                "agent": current_actor("Supervisor"),
                "type": "candidate_invalidated",
                "task_id": task_id,
                "candidate_sha": candidate_sha,
                "head_sha": head_sha,
                "message": message,
                **(
                    {"invalidated_failed_evidence_request": archived_head}
                    if archived_head is not None
                    else {}
                ),
            }
        )
        return

    same_sha_full = task.get("full_check_status") if task.get("ci_sha") == candidate_sha else ""
    full_check = observed_checks["full_check_status"] or same_sha_full
    if ci_status == "success" and full_check != "success":
        raise SystemExit(f"CI cannot be recorded as success while the full check is {full_check or 'missing'}")

    already_confirmed_same_sha_success = (
        task.get("ci_sha") == candidate_sha
        and task.get("ci_status") == "success"
        and task.get("full_check_status") == "success"
    )
    recording_success = (
        ci_status == "success"
        or observed_checks["full_check_status"] == "success"
    )
    if recording_success and not already_confirmed_same_sha_success:
        if not head_sha:
            raise SystemExit(
                "CANDIDATE_HEAD_SHA is required to record first-time CI or full-check success for the candidate"
            )
        resolved_candidate = resolve_full_commit_sha(candidate_sha) or candidate_sha
        resolved_head = resolve_full_commit_sha(head_sha) or head_sha
        if resolved_head.lower() != resolved_candidate.lower():
            raise SystemExit(
                "CANDIDATE_HEAD_SHA must match candidate_sha to record CI or full-check success"
            )

    observed_branch = os.environ.get("CANDIDATE_BRANCH", "").strip()
    if observed_branch and task.get("candidate_branch") and task["candidate_branch"] != observed_branch:
        raise SystemExit("CANDIDATE_BRANCH must match the frozen handoff branch")

    # Validate completion before copying candidate metadata into the live task.
    # Review/failure updates and incomplete acceptance do not resolve a parent.
    if (
        task.get("status") != "review"
        and ci_status not in {"failure", "merge_conflict", "closed"}
        and merge_sha
        and task.get("reviewed_sha") == candidate_sha
    ):
        effective_ci_sha = candidate_sha if ci_status else task.get("ci_sha")
        if effective_ci_sha != candidate_sha or (ci_status or task.get("ci_status")) != "success":
            raise SystemExit("Cannot record merge without successful CI for the same candidate SHA")
        if full_check != "success":
            raise SystemExit("Cannot record merge without successful full check for the same candidate SHA")
        validate_completion_handoffs(
            state, task,
            args[1] if len(args) > 1 else f"Candidate {candidate_sha[:12]} merged as {merge_sha[:12]}.",
        )

    _require_valid_history_list(task)

    before_observation = {
        **{
            key: task.get(key)
            for key in ("ci_status", "ci_sha", "ci_run_url", "pr_url", "candidate_branch")
        },
        "handoff_current": candidate_review_handoff_is_current(task),
    }
    for env_name, key in (("PR_URL", "pr_url"), ("CANDIDATE_BRANCH", "candidate_branch"), ("CI_RUN_URL", "ci_run_url")):
        value = os.environ.get(env_name, "").strip()
        if value:
            task[key] = value
    if ci_status:
        task["ci_status"] = ci_status
        task["ci_sha"] = candidate_sha
    task.update({field: value for field, value in observed_checks.items() if value})
    if ci_status in {"merge_conflict", "closed"}:
        # Unlike retryable CI, these observations require owner repair.
        # Clear before capturing after_observation so observed_handoff_current
        # always matches the live task record.
        task["candidate_review_handoff"] = None
    after_observation = {
        **{
            key: task.get(key)
            for key in ("ci_status", "ci_sha", "ci_run_url", "pr_url", "candidate_branch")
        },
        "handoff_current": candidate_review_handoff_is_current(task),
    }

    # A failure at another job, run or PR needs an explicit new request.
    # For declined rulings and non-blocked pending routes, archive into history
    # and mark invalidated instead of dropping the route or resuming the author
    # without explicit handoff.
    request = task.get("acceptance_review_request")
    failed_review = is_failed_evidence_request(request)
    invalidated_failed_evidence: dict[str, Any] | None = None
    can_restore_review = (
        task.get("status") != "blocked"
        and task.get("ci_status") in {"queued", "running", "success"}
        and candidate_review_handoff_is_current(task)
    )
    if failed_review:
        req_state = request.get("state")
        ci_drifted_from_request = any(
            request.get(key) != task.get(key)
            for key in ("ci_status", "ci_sha", "ci_run_url", "pr_url")
        )
        if req_state == "pending" and ci_drifted_from_request:
            if task.get("status") == "blocked":
                task.pop("acceptance_review_request")
                failed_review = False
            else:
                invalidated_failed_evidence = {
                    **deepcopy(request),
                    "invalidated_at": timestamp,
                    "invalidated_by": current_actor("Supervisor"),
                    "invalidated_reason": "ci_observation_changed",
                    "observed_ci_status": task.get("ci_status"),
                    "observed_ci_sha": task.get("ci_sha"),
                    "observed_ci_run_url": task.get("ci_run_url"),
                    "observed_pr_url": task.get("pr_url"),
                    "observed_handoff_current": candidate_review_handoff_is_current(task),
                    "observation_seq": 1,
                }
                history = task.get("acceptance_review_history")
                if history is None:
                    task["acceptance_review_history"] = [invalidated_failed_evidence]
                else:
                    history.append(invalidated_failed_evidence)
                if can_restore_review:
                    task.pop("acceptance_review_request")
                    failed_review = False
                else:
                    task["acceptance_review_request"] = {
                        **deepcopy(invalidated_failed_evidence),
                        "state": "invalidated",
                        "previous_state": "pending",
                        "observation_seq": 1,
                    }
        elif req_state == "declined" and ci_drifted_from_request:
            invalidated_failed_evidence = {
                **deepcopy(request),
                "invalidated_at": timestamp,
                "invalidated_by": current_actor("Supervisor"),
                "invalidated_reason": "ci_observation_changed",
                "observed_ci_status": task.get("ci_status"),
                "observed_ci_sha": task.get("ci_sha"),
                "observed_ci_run_url": task.get("ci_run_url"),
                "observed_pr_url": task.get("pr_url"),
                "observed_handoff_current": candidate_review_handoff_is_current(task),
                "observation_seq": 1,
            }
            history = task.get("acceptance_review_history")
            if history is None:
                task["acceptance_review_history"] = [invalidated_failed_evidence]
            else:
                history.append(invalidated_failed_evidence)
            if can_restore_review:
                task.pop("acceptance_review_request")
                failed_review = False
            else:
                task["acceptance_review_request"] = {
                    **deepcopy(invalidated_failed_evidence),
                    "state": "invalidated",
                    "previous_state": "declined",
                    "observation_seq": 1,
                }
        elif req_state == "invalidated":
            if can_restore_review:
                prev_seq = request.get("observation_seq")
                sync_seq = (
                    prev_seq if isinstance(prev_seq, int) and not isinstance(prev_seq, bool) and prev_seq >= 1 else 1
                )
                _sync_history_observation_seq(task, request.get("request_id"), sync_seq)
                task.pop("acceptance_review_request")
                failed_review = False
            elif after_observation != before_observation:
                next_seq = _next_observation_seq(request)
                _sync_history_observation_seq(task, request.get("request_id"), next_seq)
                request.update({
                    "invalidated_at": timestamp,
                    "invalidated_by": current_actor("Supervisor"),
                    "invalidated_reason": "ci_observation_changed",
                    "observed_ci_status": task.get("ci_status"),
                    "observed_ci_sha": task.get("ci_sha"),
                    "observed_ci_run_url": task.get("ci_run_url"),
                    "observed_pr_url": task.get("pr_url"),
                    "observed_handoff_current": candidate_review_handoff_is_current(task),
                    "observation_seq": next_seq,
                })
    elif request is None and not can_restore_review:
        unsettled = unsettled_failed_evidence_history_entry(task)
        if unsettled is not None and task.get("ci_status") in FAILED_EVIDENCE_CI_STATUSES:
            next_seq = _next_observation_seq(unsettled)
            unsettled["observation_seq"] = next_seq
            task["acceptance_review_request"] = _build_invalidated_failed_evidence_request(
                unsettled,
                timestamp=timestamp,
                actor=current_actor("Supervisor"),
                reason="ci_observation_changed",
                observation_seq=next_seq,
                observed_ci_status=task.get("ci_status"),
                observed_ci_sha=task.get("ci_sha"),
                observed_ci_run_url=task.get("ci_run_url"),
                observed_pr_url=task.get("pr_url"),
                observed_handoff_current=candidate_review_handoff_is_current(task),
            )
            failed_review = True
            if task.get("status") != "blocked":
                task["status"] = "in_progress"
                task["last_update"] = timestamp
                task["next"] = (
                    args[1]
                    if len(args) > 1
                    else f"Candidate CI {ci_status or task.get('ci_status')}; owner must repair and hand off a new candidate."
                )
                mark_handoffs_done(state, task_id)

    if task.get("status") == "blocked" or failed_review:
        # Replaying a failed observation cannot resume an explicit blocker
        # or replace the assessor with the author.
        pass
    elif task.get("status") == "review" and ci_status not in {"failure", "merge_conflict", "closed"}:
        task["last_update"] = timestamp
        task["next"] = args[1] if len(args) > 1 else f"Candidate {candidate_sha[:12]} is ready for reviewer evidence."
    elif ci_status in {"failure", "merge_conflict", "closed"}:
        if (
            ci_status == "failure"
            and task.get("status") == "in_progress"
            and task.get("candidate_review_handoff") is None
            and after_observation == before_observation
        ):
            return
        task["status"] = "in_progress"
        if ci_status in {"merge_conflict", "closed"}:
            # Unlike retryable CI, these observations require owner repair.
            task["candidate_review_handoff"] = None
        task["last_update"] = timestamp
        task["next"] = args[1] if len(args) > 1 else f"Candidate CI {ci_status}; owner must repair and hand off a new candidate."
        mark_handoffs_done(state, task_id)
    elif merge_sha:
        if task.get("reviewed_sha") != candidate_sha:
            owner_continuation = (
                task.get("status") == "in_progress" or "candidate_review_handoff" in task
            ) and not candidate_review_handoff_is_current(task)
            task["status"] = "in_progress" if owner_continuation else "review"
            task["last_update"] = timestamp
            task["next"] = (
                f"Merged candidate {candidate_sha[:12]} requires owner continuation and a fresh review handoff."
                if owner_continuation else
                f"Merged candidate {candidate_sha[:12]} still requires independent same-SHA reviewer approval."
            )
            append_log({"ts": timestamp, "agent": current_actor("Supervisor"),
                        "type": "candidate_review_required", "task_id": task_id,
                        "candidate_sha": candidate_sha, "message": task["next"]})
            return
        if task.get("ci_sha") != candidate_sha or task.get("ci_status") != "success":
            raise SystemExit("Cannot record merge without successful CI for the same candidate SHA")
        if task.get("full_check_status") != "success":
            raise SystemExit("Cannot record merge without successful full check for the same candidate SHA")
        task["merge_sha"] = merge_sha
        transition_after_merge(
            state,
            task,
            message=args[1] if len(args) > 1 else f"Candidate {candidate_sha[:12]} merged as {merge_sha[:12]}.",
            timestamp=timestamp,
        )
    elif task.get("status") in {"in_progress", "integrating"} and task.get("reviewed_sha") != candidate_sha:
        # Positive CI is not approval. Restore the original review route only
        # while its owner handoff still describes this exact generation.
        task["status"] = "review" if (
            task.get("ci_status") in {"queued", "running", "success"}
            and candidate_review_handoff_is_current(task)
        ) else "in_progress"
        task["last_update"] = timestamp
        task["next"] = (
            f"Candidate {candidate_sha[:12]} still requires independent same-SHA reviewer approval."
            if task["status"] == "review" else
            f"Candidate {candidate_sha[:12]} requires owner continuation and a fresh review handoff."
        )
    elif task.get("status") in {"in_progress", "integrating"}:
        task["status"] = "integrating"
        task["last_update"] = timestamp
        task["next"] = args[1] if len(args) > 1 else f"Candidate {candidate_sha[:12]} is awaiting same-SHA CI/merge evidence."

    append_log(
        {
            "ts": timestamp,
            "agent": current_actor("Supervisor"),
            "type": "candidate_reconciled",
            "task_id": task_id,
            "candidate_sha": candidate_sha,
            "ci_status": ci_status,
            "merge_sha": merge_sha,
            "message": task.get("next"),
            **(
                {"invalidated_failed_evidence_request": invalidated_failed_evidence}
                if invalidated_failed_evidence is not None
                else {}
            ),
        }
    )


def command_record_acceptance(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 2:
        raise SystemExit("Usage: record-acceptance <task-id> <message>")
    task_id, message = args[0], args[1]
    validate_next_text(message)
    task = get_task(state, task_id)
    if task is None:
        raise SystemExit(f"Unknown task: {task_id}")
    actor = current_actor()
    if actor == "Supervisor" and reopened_with_new_reviewer(task):
        raise SystemExit("Supervisor cannot record acceptance for a reassigned repair")
    allowed = {canonical_agent_name(task.get("owner")), canonical_agent_name(task.get("reviewer")), "Supervisor"}
    if actor not in allowed:
        raise SystemExit(f"Only the owner, reviewer, or Supervisor can record acceptance for {task_id}")
    if task.get("status") != "acceptance":
        raise SystemExit(f"{task_id} is not awaiting acceptance evidence")

    if not tracked_dependencies_ready(state, task, final=True):
        raise SystemExit("Final acceptance requires completed upstream acceptance")
    evidence = parse_json_env("ACCEPTANCE_EVIDENCE_JSON")
    allowed_keys = set(required_acceptance(task))
    unexpected = sorted(set(evidence) - allowed_keys)
    if unexpected:
        raise SystemExit(f"Acceptance evidence is not required for {task_id}: {', '.join(unexpected)}")
    if not evidence:
        raise SystemExit("ACCEPTANCE_EVIDENCE_JSON must include at least one required evidence key")
    validate_acceptance_evidence(task, evidence)
    projected = {**task, "acceptance_evidence": {**(task.get("acceptance_evidence") or {}), **evidence}}
    if merged_review_outstanding(task) and acceptance_complete(projected):
        # A finished task has no request left that its reviewer could decide.
        raise SystemExit(
            f"{canonical_agent_name(task.get('reviewer'))} must settle the pending acceptance review "
            f"before the last evidence can complete {task_id}"
        )
    validate_completion_handoffs(state, projected, message)
    task.setdefault("acceptance_evidence", {}).update(evidence)
    timestamp = iso_now()
    transition_after_merge(state, task, message=message, timestamp=timestamp)
    append_log(
        {
            "ts": timestamp,
            "agent": actor,
            "type": "acceptance_recorded",
            "task_id": task_id,
            "message": message,
        }
    )


def command_migrate_candidate_lifecycle(state: dict[str, Any], _args: list[str]) -> None:
    """One-way conversion of pre-candidate state. It never trusts old approvals."""
    timestamp = iso_now()
    migrated = 0
    for task in state.get("tasks", []):
        if not isinstance(task, dict):
            continue
        if task.get("candidate_lifecycle_version") == 1:
            continue
        legacy_status = str(task.get("status") or "")
        legacy_required = str(task.get("required_integration_status") or "").strip().lower()
        required = required_acceptance(task)
        if legacy_required == "dev_deployed" and "dev_deployed" not in required:
            required.append("dev_deployed")
        for field in task.get("required_evidence_fields") or []:
            name = str(field).strip()
            if name and name not in required:
                required.append(name)
        if required:
            task["required_acceptance"] = required

        legacy_evidence = {
            key: task.get(key)
            for key in required
            if str(task.get(key) or "").strip()
        }
        if legacy_required == "dev_deployed" and all(
            str(task.get(key) or "").strip()
            for key in ("dev_deploy_run_url", "dev_deploy_sha", "dev_deploy_source_ref")
        ):
            legacy_evidence["dev_deployed"] = task.get("dev_deploy_run_url")
        if legacy_evidence:
            task.setdefault("acceptance_evidence", {}).update(legacy_evidence)

        if legacy_status == "review_approved":
            task["status"] = "in_progress"
            task["next"] = "Legacy review approval was not bound to a candidate SHA; owner must hand off a new candidate."
            mark_handoffs_done(state, str(task.get("id") or ""))
        if legacy_status != "done":
            for key in LEGACY_INTEGRATION_FIELDS:
                task.pop(key, None)
        task["candidate_lifecycle_version"] = 1
        task["candidate_lifecycle_migrated_at"] = timestamp
        migrated += 1
    append_log(
        {
            "ts": timestamp,
            "agent": current_actor("Supervisor"),
            "type": "candidate_lifecycle_migrated",
            "message": f"Migrated {migrated} task records to candidate lifecycle v1.",
        }
    )
    print(f"migrate-candidate-lifecycle: migrated {migrated} task record(s)")


CANDIDATE_SHA_FIELDS = ("candidate_sha", "reviewed_sha", "ci_sha", "merge_sha")


def command_normalize_candidate_shas(state: dict[str, Any], args: list[str]) -> None:
    """Rewrite abbreviated commit SHAs on the board to their full 40 characters.

    Repairs records written before `handoff` resolved the value it was given.
    Every gate downstream compares these fields with exact string equality
    against each other and against GitHub's full `headRefOid`, so a short SHA
    silently excludes the task from candidate reconciliation and auto-merge.

    Fields are normalised independently, which preserves the equalities that
    matter: two fields holding the same abbreviation resolve to the same full
    SHA, and two that differed still differ. A value that does not resolve in
    this clone is left exactly as it is rather than guessed at.
    """
    timestamp = iso_now()
    changed: list[str] = []
    for task in state.get("tasks", []) or []:
        if not isinstance(task, dict):
            continue
        task_id = str(task.get("id") or "")
        for field in CANDIDATE_SHA_FIELDS:
            value = str(task.get(field) or "").strip()
            if not value or value == "not_applicable" or len(value) == 40:
                continue
            resolved = resolve_full_commit_sha(value)
            if resolved is None or resolved == value:
                continue
            task[field] = resolved
            changed.append(f"{task_id}.{field}: {value} -> {resolved[:12]}")
            append_log(
                {
                    "ts": timestamp,
                    "agent": current_actor("Supervisor"),
                    "type": "candidate_sha_normalized",
                    "task_id": task_id,
                    "field": field,
                    "message": f"Expanded abbreviated {field} {value} to its full commit SHA.",
                }
            )
    for line in changed:
        print(f"normalize-candidate-shas: {line}")
    print(f"normalize-candidate-shas: normalized {len(changed)} field(s)")


def command_mode(state: dict[str, Any], args: list[str]) -> None:
    if len(args) < 1:
        raise SystemExit("Usage: mode <discussion_planning|supervisor_managed_execution> [message]")
    mode = args[0].strip()
    message = args[1] if len(args) > 1 else f"Switched supervisor mode to {mode}"
    if mode not in VALID_EXECUTION_MODES:
        raise SystemExit(f"Unsupported execution mode: {mode}")

    timestamp = iso_now()
    state["execution_mode"] = mode
    if mode == "supervisor_managed_execution":
        state["consensus_status"] = "accepted"
    else:
        state["consensus_status"] = "workflow_ready"

    append_log(
        {
            "ts": timestamp,
            "agent": current_actor(),
            "type": "mode",
            "message": message,
        }
    )


def command_sync(state: dict[str, Any], _args: list[str]) -> None:
    # Kept as a no-op entrypoint for the periodic supervisor call. Git history
    # is deliberately not a source of truth for task completion.
    return None


def command_prompt(state: dict[str, Any], _args: list[str]) -> None:
    print(build_onboarding_prompt(state))


def command_show(state: dict[str, Any], args: list[str]) -> None:
    """Print ONE task as JSON. Cheap alternative to ``Read ai-status.json``
    (which is ~2 MB and burns ~500K input tokens every time a worker reads
    it). Usage: ``show <TASK-ID>``. With ``--claim-snapshot`` it prints only
    the value that binds a later ``reassign`` to this exact record."""
    if not args:
        raise SystemExit("Usage: show <task-id> [--claim-snapshot]")
    task_id = args[0].strip()
    for task in state.get("tasks", []) or []:
        if str(task.get("id") or "").strip() == task_id:
            print(claim_snapshot(task) if "--claim-snapshot" in args[1:]
                  else json.dumps(task, ensure_ascii=False, indent=2))
            return
    raise SystemExit(f"Task not found: {task_id}")


def command_list(state: dict[str, Any], args: list[str]) -> None:
    """Print compact one-line-per-task summary (id, status, owner, reviewer,
    last_update). Filterable by --status / --owner / --reviewer / --phase to
    keep output small. Usage:

      list                              # all tasks
      list --status in_progress         # only tasks in this status
      list --owner Codex2 --status todo # combine filters
    """
    filters = {}
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("--") and i + 1 < len(args):
            filters[a[2:]] = args[i + 1].strip()
            i += 2
        else:
            i += 1
    tasks = state.get("tasks", []) or []
    rows = []
    for t in tasks:
        if not isinstance(t, dict):
            continue
        if any(str(t.get(k) or "") != v for k, v in filters.items()):
            continue
        rows.append(t)
    for t in rows:
        print(
            "{id:<32s} {status:<16s} owner={owner:<10s} reviewer={reviewer:<10s} {last} {checks}".format(
                id=str(t.get("id") or "")[:32],
                status=str(t.get("status") or "")[:16],
                owner=str(t.get("owner") or "-")[:10],
                reviewer=str(t.get("reviewer") or "-")[:10],
                last=str(t.get("last_update") or "")[:19],
                checks=display_candidate_checks(t),
            ).rstrip()
        )
    if not rows:
        print("(no matches)")


def command_audit(state: dict[str, Any], args: list[str]) -> None:
    audit_name = args[0].strip().lower() if args else "doc-sync"
    if audit_name != "doc-sync":
        raise SystemExit("Usage: audit [doc-sync]")
    success, lines = build_doc_sync_audit_report(state)
    print("\n".join(lines))
    if not success:
        raise SystemExit(1)


def _command_runtime() -> TaskBoardCommandRuntime:
    return TaskBoardCommandRuntime(
        status_file=STATUS_FILE,
        load_state=load_state,
        save_state=save_state,
        sync_all=sync_all,
        read_only_commands={
        "audit": command_audit,
        "prompt": command_prompt,
        "show": command_show,
        "list": command_list,
        },
        mutation_commands={
        "assign": command_assign,
        "dependency-track": command_dependency_track,
        "reassign": command_reassign,
        "resume-blocked": command_resume_blocked,
        "start": command_start,
        "progress": command_progress,
        "note": command_note,
        "reopen": command_reopen,
        "request-acceptance-review": command_request_acceptance_review,
        "decline-acceptance-review": command_decline_acceptance_review,
        "handoff": command_handoff,
        "blocker": command_blocker,
        "system-block": command_system_block,
        "done": command_done,
        "approve": command_approve,
        "reconcile-candidate": command_reconcile_candidate,
        "record-acceptance": command_record_acceptance,
        "migrate-candidate-lifecycle": command_migrate_candidate_lifecycle,
        "normalize-candidate-shas": command_normalize_candidate_shas,
        "mode": command_mode,
        "sync": command_sync,
        },
        append_log=append_log,
    )


class _StatusCommandExecutor(TaskBoardCommandExecutor):
    @staticmethod
    def _guard_worker_command(state: dict[str, Any], command: str, args: list[str]) -> None:
        # Under the board lock, only the exact pending assessment may use
        # the embedded handoff generation for the ordinary reviewer checks.
        key = "ORCH_DISPATCH_CANDIDATE_GENERATION"
        generation = os.environ.get(key, "")
        if generation.startswith(FAILED_EVIDENCE_DISPATCH_PREFIX):
            if (not os.environ.get("ORCH_RUN_ID") or os.environ.get("ORCH_DISPATCH_ROLE") != "reviewer"
                    or command != "decline-acceptance-review" or len(args) != 3):
                raise SystemExit("Evidence workers may only report findings on their assigned request")
            request = pending_acceptance_review(get_task(state, args[0]) or {})
            if (not is_failed_evidence_request(request) or request["request_id"] != args[1]
                    or generation != failed_evidence_dispatch_generation(request)):
                raise SystemExit("Evidence review request changed; discard stale attempt")
            with _temporary_environ({key: request["candidate_generation"]}):
                return TaskBoardCommandExecutor._guard_worker_command(state, command, args)
        if command == "decline-acceptance-review" and args and os.environ.get("ORCH_RUN_ID"):
            task = get_task(state, args[0]) or {}
            if is_failed_evidence_request(task.get("acceptance_review_request")):
                raise SystemExit("This worker was not dispatched for the failed evidence request")
        TaskBoardCommandExecutor._guard_worker_command(state, command, args)
        if args and os.environ.get("ORCH_RUN_ID"):
            task = get_task(state, args[0]) or {}
            if "engineering_continuation" in task:
                _guard_continuation_worker(task)
                if os.environ.get("ORCH_DISPATCH_CANDIDATE_SHA", "") != (task.get("candidate_sha") or ""):
                    raise SystemExit("Engineering candidate changed; discard stale attempt")
                # Start, progress and handoff recheck the lease under the commit locks.
                # Notes and stop reports must also come from this repair, even at the old generation.
                if command in {"note", "blocker", "system-block"}:
                    runtime, _, _ = _resolve_runtime_guard_paths(STATUS_FILE, os.environ)
                    try:
                        leases = read_state_document(runtime) or {}
                    except (OSError, ValueError) as exc:
                        raise SystemExit(f"Cannot verify continuation lease: {exc}") from exc
                    _continuation_owner_lease(runtime, leases, {row["id"]: row for row in state["tasks"]}, task)


def execute_command(command: str, args: list[str]) -> Any:
    return _StatusCommandExecutor(_command_runtime()).execute_with_result(command, args)


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "sync"
    execute_command(command, argv[2:])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
