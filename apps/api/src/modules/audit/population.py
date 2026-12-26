"""Canonical UC-20 source manifest and deterministic, draft-only sampling rules."""
from __future__ import annotations

import hashlib
import json
from collections import Counter

from longhao_platform.types import PlatformError

OUTCOMES = ("denied", "failed", "success")
CAPACITY = 500  # AuditEvidencePack.sample_ids.maxItems


def digest(value) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()


def approved_scope(plan: dict) -> dict:
    approval = plan.get("approval")
    scope = {key: plan[key] for key in ("period_start", "period_end", "scopes")}
    if not approval or digest(scope) != plan["scope_sha256"] or approval["scope_sha256"] != plan["scope_sha256"]:
        raise PlatformError(409, "AUDIT_SCOPE_APPROVAL_REQUIRED")
    return scope


def verify_population(plan: dict, manifest: list[dict], covered: set[tuple[str, str]], proof: dict) -> dict:
    """Check an independent source declaration, never infer coverage from the page count."""
    scope = approved_scope(plan)
    if isinstance(proof, dict) and proof.get("complete") is False and proof.get("restriction") == "restricted_aml":
        raise PlatformError(409, "AUDIT_RESTRICTED_ACCESS_REQUIRED")
    expected = {
        "tenant_id": plan["tenant_id"], "scope_sha256": plan["scope_sha256"], "as_of": plan["approval"]["at"],
        "count": len(manifest), "manifest_sha256": digest(manifest), "outcomes": list(OUTCOMES),
    }
    if (
        not isinstance(proof, dict)
        or set(proof) != set(expected) | {"source_version", "complete"}
        or proof.get("complete") is not True
        or type(proof.get("count")) is not int
        or not isinstance(proof.get("source_version"), str)
        or not proof["source_version"].strip()
        or any(proof.get(key) != value for key, value in expected.items())
    ):
        raise PlatformError(409, "AUDIT_POPULATION_UNVERIFIED")
    counts = Counter(row["outcome"] for row in manifest)
    if covered != {(row["aggregate_type"], row["aggregate_id"]) for row in scope["scopes"]}:
        raise PlatformError(409, "AUDIT_POPULATION_SCOPE_GAP")
    missing = [outcome for outcome in ("success", "failed") if not counts[outcome]]
    if missing:
        raise PlatformError(409, "AUDIT_POPULATION_OUTCOME_GAP", f"母體缺少結果類型：{'、'.join(missing)}")
    return {
        **expected, "complete": proof["complete"], "source_version": proof["source_version"],
        "scope": scope, "manifest": manifest,
        "outcome_counts": {outcome: counts[outcome] for outcome in OUTCOMES},
    }


def select(snapshot: dict, policy: dict | None) -> list[str]:
    """Rank UUIDs independently of fetch boundaries and the order of capture."""
    if (
        not isinstance(policy, dict) or set(policy) != {"method", "seed", "size"}
        or policy["method"] != "sha256-rank-v1"
        or not isinstance(policy["seed"], str) or not policy["seed"].strip()
        or type(policy["size"]) is not int or not 1 <= policy["size"] <= CAPACITY
    ):
        raise PlatformError(409, "AUDIT_SAMPLING_POLICY_REQUIRED")
    if policy["size"] > len(snapshot["manifest"]):
        raise PlatformError(409, "AUDIT_POPULATION_INSUFFICIENT")

    def rank(source_id: str):
        key = {"manifest_sha256": snapshot["manifest_sha256"], "seed": policy["seed"], "id": source_id}
        return digest(key), source_id

    return sorted((row["id"] for row in snapshot["manifest"]), key=rank)[:policy["size"]]


def selection_complete(plan: dict) -> bool:
    basis = plan.get("sampling")
    if not basis or not plan.get("population"):
        return False
    selected = basis["source_ids"]
    actual = [sample["source"]["id"] for sample in plan["samples"]]
    return bool(actual) and len(actual) == len(selected) and set(actual) == set(selected)


def lock_selection(plan: dict, current: dict, version: int) -> dict:
    if not selection_complete(plan):
        raise PlatformError(409, "AUDIT_SELECTION_INCOMPLETE")
    basis = plan["sampling"]
    expected = select(current, plan["sampling_policy"])
    if (
        plan["population"] != current or basis["population_sha256"] != digest(current)
        or basis["source_ids"] != expected or basis["policy"] != plan["sampling_policy"]
    ):
        raise PlatformError(409, "AUDIT_POPULATION_CHANGED")
    hashes = {row["id"]: row["source_sha256"] for row in current["manifest"]}
    for sample in plan["samples"]:
        original = sample["snapshot"]
        if (
            hashes[sample["source"]["id"]] != sample["source_sha256"]
            or digest(original) != sample["source_sha256"]
            or any(original.get(key) != value for key, value in sample["source"].items())
        ):
            raise PlatformError(409, "AUDIT_SAMPLE_CHANGED")
    return {**basis, "lock_version": version}
