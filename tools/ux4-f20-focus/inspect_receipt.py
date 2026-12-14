"""Standalone offline verifier for UX4-UAT-F20-FOCUS-DEV evidence receipts.

Reviewers run this independently of ``run_windows.py``:

    python3 tools/ux4-f20-focus/inspect_receipt.py <evidence_dir>

It never touches git, the network, a browser or a running server - it only
reads ``receipt.json`` and the files beside it. A receipt that passes this
check is internally consistent (every referenced file exists and still
hashes to what the receipt recorded, the product binding is the fixed PR
#117 pair, and the outcome/acceptance fields are not self-contradictory).
That is necessary evidence for review, never sufficient acceptance on its
own: ``acceptance`` is required to always read ``"pending"`` because this
tool must not declare the original UX4-UAT-F20-FOCUS card accepted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

RECEIPT_SCHEMA = "UX4-F20-FOCUS-DEV/1"
FIXED_PR = 117
FIXED_MERGE_SHA = "023a7f0279880436335ec121d4e6e81297397553"
FIXED_CANDIDATE_SHA = "40673a961a5fb30d9df5776b551086196196a374"

REQUIRED_RECEIPT_KEYS = {
    "schema", "tool_version", "tool_sha", "product", "environment", "started_utc",
    "ended_utc", "stage", "outcome", "windows_executed", "checks", "files", "acceptance",
}
REQUIRED_PRODUCT_KEYS = {"merge_sha", "candidate_sha", "uat_pr", "tree", "merge_parent", "common_ancestor", "subject"}
KNOWN_OUTCOMES = {"passed", "failed", "not_executed"}


class ReceiptError(RuntimeError):
    """A receipt is missing, incomplete, inconsistent with its files, or tampered."""


def require(condition, message):
    if not condition:
        raise ReceiptError(message)
    return condition


def sha256_file(path):
    algorithm = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            algorithm.update(chunk)
    return algorithm.hexdigest()


def load_receipt(evidence_dir):
    path = Path(evidence_dir) / "receipt.json"
    require(path.is_file(), f"missing receipt.json under {evidence_dir}")
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReceiptError(f"receipt.json is not valid JSON: {exc}") from exc
    require(isinstance(receipt, dict), "receipt.json must contain a JSON object")
    return receipt


def _verify_product_binding(product, *, strict_fixed_pr):
    require(isinstance(product, dict), "receipt.json product must be an object")
    missing = REQUIRED_PRODUCT_KEYS - product.keys()
    require(not missing, f"receipt.json product missing keys: {sorted(missing)}")
    require(bool(product.get("merge_sha")) and bool(product.get("candidate_sha")),
            "receipt.json product binding is incomplete")
    require(product["merge_sha"] != product["candidate_sha"],
            "receipt.json records an identical merge_sha and candidate_sha; wrong version")
    if strict_fixed_pr:
        require(product.get("uat_pr") == FIXED_PR,
                f"receipt is not bound to the fixed PR #{FIXED_PR}: got {product.get('uat_pr')!r}")
        require(product["merge_sha"] == FIXED_MERGE_SHA,
                f"receipt merge_sha does not match the fixed product M={FIXED_MERGE_SHA}")
        require(product["candidate_sha"] == FIXED_CANDIDATE_SHA,
                f"receipt candidate_sha does not match the fixed candidate C={FIXED_CANDIDATE_SHA}")


def verify_receipt(evidence_dir, *, strict_fixed_pr=True):
    """Verify a receipt is internally consistent and matches the files beside it.

    Raises ReceiptError on: a missing receipt, wrong schema, a product binding
    that is incomplete or (in strict mode) not the fixed PR #117 pair, an
    outcome outside the known states, a ``windows_executed`` flag that
    contradicts ``outcome``, self-declared acceptance, a referenced evidence
    file (screenshot, log, event stream, ...) that is absent, or one whose
    sha256 no longer matches the digest the receipt recorded. Returns the
    parsed receipt on success.
    """
    evidence_dir = Path(evidence_dir)
    receipt = load_receipt(evidence_dir)

    missing_keys = REQUIRED_RECEIPT_KEYS - receipt.keys()
    require(not missing_keys, f"receipt.json missing required keys: {sorted(missing_keys)}")
    require(receipt["schema"] == RECEIPT_SCHEMA, f"unexpected receipt schema {receipt['schema']!r}")

    _verify_product_binding(receipt["product"], strict_fixed_pr=strict_fixed_pr)

    require(receipt["outcome"] in KNOWN_OUTCOMES, f"unknown receipt outcome {receipt['outcome']!r}")
    require(isinstance(receipt["windows_executed"], bool), "windows_executed must be a boolean")
    if not receipt["windows_executed"]:
        require(receipt["outcome"] == "not_executed",
                "a receipt that never ran on Windows must record outcome=not_executed, "
                "not a passed/failed verdict it never earned")
    elif receipt["outcome"] == "not_executed":
        raise ReceiptError("windows_executed=true but outcome=not_executed is self-contradictory")

    require(receipt["acceptance"] == "pending",
            "a tool receipt may never self-declare acceptance; it must stay pending for independent review")

    files = receipt["files"]
    require(isinstance(files, dict) and files, "receipt.json must list at least one evidence file digest")
    for name, expected in files.items():
        require(isinstance(expected, str) and len(expected) == 64,
                f"receipt digest for {name} is not a sha256 hex digest")
        candidate = evidence_dir / name
        require(candidate.is_file(), f"receipt references missing evidence file: {name}")
        actual = sha256_file(candidate)
        require(actual == expected,
                f"evidence file digest mismatch for {name}: receipt says {expected}, file is {actual}")

    if "events.jsonl" in files:
        for lineno, line in enumerate(
                (evidence_dir / "events.jsonl").read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                json.loads(line)
            except json.JSONDecodeError as exc:
                raise ReceiptError(f"events.jsonl:{lineno} is not valid JSON: {exc}") from exc

    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("evidence_dir", help="directory produced by run_windows.py (contains receipt.json)")
    parser.add_argument("--allow-other-pr", action="store_true",
                        help="skip the fixed PR #117 M/C binding check (debugging only)")
    args = parser.parse_args(argv)
    try:
        receipt = verify_receipt(args.evidence_dir, strict_fixed_pr=not args.allow_other_pr)
    except ReceiptError as exc:
        print(f"REJECTED: {exc}", file=sys.stderr)
        return 1
    print(f"OK: outcome={receipt['outcome']} windows_executed={receipt['windows_executed']} "
          f"acceptance={receipt['acceptance']} tool_version={receipt['tool_version']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
