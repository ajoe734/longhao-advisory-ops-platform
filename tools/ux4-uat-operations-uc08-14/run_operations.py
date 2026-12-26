"""Run and verify UX4-UAT UC-08..UC-14 UI operations on hosted Windows Edge.

Delegates shared validation, collection, verification, and README-skip logic
directly to `tools/ux4-uat-operations-windows/run_operations.py` without
duplicating the DEV-7 harness.
"""
from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
from pathlib import Path
import sys
from types import ModuleType

SHARED_RUN_OPERATIONS_PATH = (
    Path(__file__).resolve().parents[1] / "ux4-uat-operations-windows" / "run_operations.py"
)


def _load_shared_ops() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ux4_uat_shared_run_operations", SHARED_RUN_OPERATIONS_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"unable to load shared runner: {SHARED_RUN_OPERATIONS_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


shared_ops = _load_shared_ops()

SCHEMA = shared_ops.SCHEMA
EXPECTED_PRODUCT_SHA = shared_ops.EXPECTED_PRODUCT_SHA
EXPECTED_TOOL_SHA = shared_ops.EXPECTED_TOOL_SHA
EXPECTED_UAT_PR = shared_ops.EXPECTED_UAT_PR
TOTAL_MANUAL_MATRIX_ITEMS = shared_ops.TOTAL_MANUAL_MATRIX_ITEMS
TOTAL_PROTOTYPE_NAV_ITEMS = shared_ops.TOTAL_PROTOTYPE_NAV_ITEMS
STATES = shared_ops.STATES
SETUP_COMMANDS = shared_ops.SETUP_COMMANDS

TASK_ID = "UX4-UAT-DEV-8"
README_REL_PATH = "tools/ux4-uat-operations-uc08-14/README.md"
OPERATIONS_MJS_PATH = Path(__file__).resolve().with_name("operations.mjs")
ITEM_ID_PATTERN = r"UC-(?:0[89]|1[0-4])\.(?:entry|normal|exception|return|recovered)"
FULL_SCOPE = "uc08-uc14"

SCOPES: dict[str, tuple[str, ...]] = {
    "uc08-entry": ("UC-08.entry",),
    "uc08-uc14": tuple(
        f"UC-{uc:02}.{state}" for uc in range(8, 15) for state in STATES
    ),
}

# UC-09.return revokes the original authorization; per manual_matrix.json it MUST
# run after UC-10 (and UC-09 positive/exception reads), and before UC-09.recovered.
EXECUTION_ORDER: tuple[str, ...] = (
    *(f"UC-08.{state}" for state in STATES),
    "UC-09.entry",
    "UC-09.normal",
    "UC-09.exception",
    *(f"UC-10.{state}" for state in STATES),
    *(f"UC-11.{state}" for state in STATES),
    *(f"UC-12.{state}" for state in STATES),
    *(f"UC-13.{state}" for state in STATES),
    *(f"UC-14.{state}" for state in STATES),
    "UC-09.return",
    "UC-09.recovered",
)


def _require_shared_param(fn: object, required: tuple[str, ...], name: str) -> None:
    params = inspect.signature(fn).parameters
    missing = [p for p in required if p not in params]
    if missing:
        raise RuntimeError(
            f"shared tools/ux4-uat-operations-windows/run_operations.py:{name} "
            f"does not yet accept required shared parameters {missing}; "
            "request write_scopes expansion for tools/ux4-uat-operations-windows/run_operations.py "
            "and tools/ux4-uat-operations-windows/operations.mjs"
        )


def validate_operations_data_for_scope(
    ops: object,
    *,
    scope: str,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    folder: Path | None = None,
) -> dict[str, object]:
    shared_ops.require(scope in SCOPES, f"unknown scope: {scope}")
    return shared_ops.validate_operations_data(
        ops,
        expected_ids=SCOPES[scope],
        candidate_sha=candidate_sha,
        product_sha=product_sha,
        uat_pr=uat_pr,
        folder=folder,
    )


def verify_bundle(
    folder: Path,
    receipt_sha256: str,
    *,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str,
    allow_item_failures: bool = False,
) -> dict[str, object]:
    _require_shared_param(shared_ops.verify_bundle, ("scopes",), "verify_bundle")
    return shared_ops.verify_bundle(
        folder,
        receipt_sha256,
        candidate_sha=candidate_sha,
        product_sha=product_sha,
        uat_pr=uat_pr,
        scope=scope,
        allow_item_failures=allow_item_failures,
        scopes=SCOPES,
    )


def collect(
    output: Path,
    tool_root: Path,
    *,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str,
    runner_sha: str | None,
) -> int:
    _require_shared_param(shared_ops.collect, ("scopes", "operations_mjs"), "collect")
    return shared_ops.collect(
        output,
        tool_root,
        candidate_sha=candidate_sha,
        product_sha=product_sha,
        uat_pr=uat_pr,
        scope=scope,
        runner_sha=runner_sha,
        scopes=SCOPES,
        operations_mjs=OPERATIONS_MJS_PATH,
    )


def evaluate_readme_only_skip(
    repo_root: Path,
    *,
    head_sha: str,
    candidate_sha: str,
    product_sha: str,
    uat_pr: int,
    scope: str = FULL_SCOPE,
    event_name: str = "pull_request",
    evidence_sha: str | None = None,
) -> dict[str, object]:
    _require_shared_param(
        shared_ops.evaluate_readme_only_skip,
        ("scopes", "full_scope", "item_id_pattern"),
        "evaluate_readme_only_skip",
    )
    return shared_ops.evaluate_readme_only_skip(
        repo_root,
        head_sha=head_sha,
        candidate_sha=candidate_sha,
        product_sha=product_sha,
        uat_pr=uat_pr,
        scope=scope,
        event_name=event_name,
        readme_rel_path=README_REL_PATH,
        evidence_sha=evidence_sha,
        scopes=SCOPES,
        full_scope=FULL_SCOPE,
        item_id_pattern=ITEM_ID_PATTERN,
    )


def format_skip_summary(
    decision: dict[str, object],
    *,
    scope: str,
    uat_pr: int,
    candidate_sha: str,
    product_sha: str,
) -> str:
    _require_shared_param(
        shared_ops.format_skip_summary,
        ("task_id", "readme_rel_path"),
        "format_skip_summary",
    )
    return shared_ops.format_skip_summary(
        decision,
        scope=scope,
        uat_pr=uat_pr,
        candidate_sha=candidate_sha,
        product_sha=product_sha,
        task_id=TASK_ID,
        readme_rel_path=README_REL_PATH,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--validate-ops",
        type=Path,
        metavar="OPERATIONS_JSON",
        help="validate an operations.json file offline via shared validate_operations_data",
    )
    mode.add_argument("--verify", type=Path, help="verify an operations evidence folder offline")
    mode.add_argument("--output", type=Path, help="new output folder outside checkouts for capture")
    mode.add_argument(
        "--check-skip",
        type=Path,
        metavar="REPO_ROOT",
        help="check whether PR head is a README-only follow-up commit",
    )

    parser.add_argument("--tool-root", type=Path, help="path to pinned tool checkout (capture mode)")
    parser.add_argument("--folder", type=Path, help="optional screenshot directory for --validate-ops")
    parser.add_argument("--candidate-sha", required=True, help="pinned tool commit SHA")
    parser.add_argument("--product-sha", required=True, help="pinned product commit SHA")
    parser.add_argument("--uat-pr", required=True, type=int, help="pinned UX4-UAT PR number")
    parser.add_argument("--scope", choices=sorted(SCOPES), default=FULL_SCOPE)
    parser.add_argument("--runner-sha", help="optional runner commit SHA recorded in receipt")
    parser.add_argument("--sha256", help="trusted Operations Receipt SHA-256 (verify mode)")
    parser.add_argument(
        "--allow-item-failures",
        action="store_true",
        help="verify integrity even when one or more items are recorded as failed",
    )
    parser.add_argument("--head-sha", help="PR head commit SHA (--check-skip mode)")
    parser.add_argument("--event-name", default="pull_request", help="GitHub event name (--check-skip mode)")
    parser.add_argument("--evidence-sha", help="optional explicit Commit A SHA override (--check-skip mode)")
    parser.add_argument("--summary-file", type=Path, help="append Markdown skip summary when skipping")
    args = parser.parse_args()

    if args.validate_ops is not None:
        try:
            shared_ops.check_sha_binding(args.candidate_sha, args.product_sha, args.uat_pr)
            ops_raw = shared_ops.check_regular_file(args.validate_ops.resolve(), args.validate_ops.name)
            ops = shared_ops.decode_json(ops_raw)
            checked = validate_operations_data_for_scope(
                ops,
                scope=args.scope,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                folder=args.folder.resolve() if args.folder is not None else None,
            )
            print(
                json.dumps(
                    {
                        "schema": SCHEMA,
                        "scope": args.scope,
                        "summary": checked["summary"],
                        "item_statuses": checked["item_statuses"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            json.JSONDecodeError,
        ) as exc:
            print(f"Rejected: {exc}", file=sys.stderr)
            return 1

    if args.check_skip is not None:
        if not args.head_sha:
            parser.error("--check-skip requires --head-sha")
        try:
            decision = evaluate_readme_only_skip(
                args.check_skip.resolve(),
                head_sha=args.head_sha,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                scope=args.scope,
                event_name=args.event_name,
                evidence_sha=args.evidence_sha,
            )
            if decision["skip"] is True and args.summary_file is not None:
                summary_md = format_skip_summary(
                    decision,
                    scope=args.scope,
                    uat_pr=args.uat_pr,
                    candidate_sha=args.candidate_sha,
                    product_sha=args.product_sha,
                )
                with args.summary_file.open("a", encoding="utf-8") as fh:
                    fh.write(summary_md)
            print(json.dumps(decision, ensure_ascii=False))
            return 0
        except (
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            json.JSONDecodeError,
        ) as exc:
            print(f"Rejected: {exc}", file=sys.stderr)
            return 1

    if args.verify is not None:
        if not args.sha256:
            parser.error("--verify requires --sha256")
        try:
            result = verify_bundle(
                args.verify.resolve(),
                args.sha256,
                candidate_sha=args.candidate_sha,
                product_sha=args.product_sha,
                uat_pr=args.uat_pr,
                scope=args.scope,
                allow_item_failures=args.allow_item_failures,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0
        except (
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            json.JSONDecodeError,
        ) as exc:
            print(f"Rejected: {exc}", file=sys.stderr)
            return 1

    if args.tool_root is None:
        parser.error("capture mode requires --tool-root")
    try:
        return collect(
            args.output,
            args.tool_root,
            candidate_sha=args.candidate_sha,
            product_sha=args.product_sha,
            uat_pr=args.uat_pr,
            scope=args.scope,
            runner_sha=args.runner_sha,
        )
    except RuntimeError as exc:
        print(f"Blocked: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
