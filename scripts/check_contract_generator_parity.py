#!/usr/bin/env python3
"""Guard: regenerating api/build_contracts.py must not discard merged contract work.

Several GAP tasks (GAP-M02-CONTRACT-SERVICES, GAP-M03-SUITABILITY-READ, GAP-M07-M08-VERSION-LINK,
GAP-M11-POOL-POLICY-API, GAP-M01-READ-APIS, GAP-M13-CASE-TIMELINE, GAP-M14-FINANCE-READS) added
operations/schemas/event-registry entries directly to api/openapi.yaml and events/registry.json
without running the generator. docs/18-decision-register.md (ENG-CONTRACT-01) and
support/unblock/GAP-M14-FINANCE-READS/GAP-M14-FINANCE-READS-UNBLOCK-PLANNING-DECISION.md require
that api/build_contracts.py (OPS/S/evt() inputs) stay reconciled with those merged changes before
anyone invokes it again, so a regeneration is additive, not destructive.

This script regenerates every file api/build_contracts.py writes into a scratch copy and compares
it against the committed state. It never writes to the real repository paths. Run it before editing
api/build_contracts.py or api/openapi.yaml, and again before actually running the generator.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
GENERATED_DIRS = ("api", "events", "mocks")


def load_yaml(path):
    return yaml.safe_load(path.read_text())


def load_json(path):
    return json.loads(path.read_text())


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


def run():
    errors = []
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        for rel in GENERATED_DIRS:
            shutil.copytree(ROOT / rel, tmp / rel)
        result = subprocess.run(
            [sys.executable, str(tmp / "api" / "build_contracts.py")],
            capture_output=True,
            text=True,
            cwd=tmp,
        )
        if result.returncode != 0:
            return [
                "api/build_contracts.py failed to run in a scratch copy (exit "
                + str(result.returncode)
                + "):\n"
                + result.stdout
                + result.stderr
            ]

        old_spec = load_yaml(ROOT / "api" / "openapi.yaml")
        new_spec = load_yaml(tmp / "api" / "openapi.yaml")
        if canonical(old_spec) != canonical(new_spec):
            errors.append(
                "api/openapi.yaml would change on regeneration (semantic diff, not just "
                "key ordering) — reconcile api/build_contracts.py's OPS/S inputs with the "
                "committed api/openapi.yaml before running the generator for real."
            )

        old_catalog = {o["operation_id"]: o for o in load_json(ROOT / "api" / "operation-catalog.json")}
        new_catalog = {o["operation_id"]: o for o in load_json(tmp / "api" / "operation-catalog.json")}
        lost_ops = sorted(set(old_catalog) - set(new_catalog))
        if lost_ops:
            errors.append("operations would be discarded from api/operation-catalog.json: " + ", ".join(lost_ops))
        changed_ops = sorted(
            oid for oid in set(old_catalog) & set(new_catalog) if canonical(old_catalog[oid]) != canonical(new_catalog[oid])
        )
        if changed_ops:
            errors.append("operations would change shape in api/operation-catalog.json: " + ", ".join(changed_ops))

        old_schemas = set(load_json(ROOT / "api" / "schema-index.json")["schemas"])
        new_schemas = set(load_json(tmp / "api" / "schema-index.json")["schemas"])
        lost_schemas = sorted(old_schemas - new_schemas)
        if lost_schemas:
            errors.append("schemas would be discarded from api/schema-index.json: " + ", ".join(lost_schemas))

        old_registry = load_json(ROOT / "events" / "registry.json")
        new_registry = load_json(tmp / "events" / "registry.json")
        old_events = {e["event_type"]: e for e in old_registry}
        new_events = {e["event_type"]: e for e in new_registry}
        lost_events = sorted(set(old_events) - set(new_events))
        if lost_events:
            errors.append("events would be discarded from events/registry.json: " + ", ".join(lost_events))
        if canonical(old_registry) != canonical(new_registry):
            errors.append(
                "events/registry.json would change on regeneration (e.g. producer/consumer "
                "subscriptions) — reconcile the evt() calls in api/build_contracts.py first."
            )

        old_fixtures = set(load_json(ROOT / "mocks" / "fixtures.json"))
        new_fixtures = set(load_json(tmp / "mocks" / "fixtures.json"))
        lost_fixtures = sorted(old_fixtures - new_fixtures)
        if lost_fixtures:
            errors.append("fixtures would be discarded from mocks/fixtures.json: " + ", ".join(lost_fixtures))

    return errors


if __name__ == "__main__":
    problems = run()
    if problems:
        print("FAIL contract-generator-parity:")
        for problem in problems:
            print("- " + problem)
        sys.exit(1)
    print(
        "PASS contract-generator-parity: regenerating api/build_contracts.py would not discard "
        "any committed operation, schema, event, or fixture, and api/openapi.yaml stays "
        "semantically unchanged."
    )
