"""Run and verify UX4-UAT UC-08..UC-14 UI operations on hosted Windows Edge.

Configures and invokes the single shared CLI and verifier in
`tools/ux4-uat-operations-windows/run_operations.py` with no duplicate logic.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from types import ModuleType

SHARED_RUN_OPERATIONS_PATH = (
    Path(__file__).resolve().parents[1] / "ux4-uat-operations-windows" / "run_operations.py"
)


def _load_shared_ops() -> ModuleType:
    module_name = "ux4_uat_shared_run_operations"
    spec = importlib.util.spec_from_file_location(module_name, SHARED_RUN_OPERATIONS_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"unable to load shared runner: {SHARED_RUN_OPERATIONS_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


shared_ops = _load_shared_ops()

STATES = shared_ops.STATES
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

DEV8_CONFIG = shared_ops.BatchConfig(
    task_id="UX4-UAT-DEV-8",
    description=__doc__ or "",
    scopes=SCOPES,
    full_scope="uc08-uc14",
    operations_mjs=Path(__file__).resolve().with_name("operations.mjs"),
    readme_rel_path="tools/ux4-uat-operations-uc08-14/README.md",
    item_id_pattern=r"UC-(?:0[89]|1[0-4])\.(?:entry|normal|exception|return|recovered)",
    sibling_readme_rel_paths=(
        "tools/ux4-uat-operations-windows/README.md",
        "tools/ux4-uat-remaining-windows/README.md",
    ),
)


if __name__ == "__main__":
    raise SystemExit(shared_ops.run_cli(DEV8_CONFIG))
