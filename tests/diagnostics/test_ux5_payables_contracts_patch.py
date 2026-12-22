"""Apply the W03/W05 proposal to its pinned tree and exercise the actual generated contracts."""
import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[2]
BASE = "0d93cc96779d0b1430e8d750521208b3893d57fe"
PATCH = ROOT / "project/ux-v5-evidence/UX5-LEDGER/payables-contracts.patch"
EVENT = "finance.payable_changed"
OPS = {"create_payable", "verify_payable", "submit_payable", "approve_payable", "get_payable"}
FILES = {
    "api/build_contracts.py", "api/openapi.yaml", "api/operation-catalog.json", "api/schema-index.json",
    "api/adapter-ports.yaml", "api/database-projection-map.yaml", "config/rbac-matrix.csv", "mocks/fixtures.json",
    "events/registry.json", f"events/schemas/{EVENT}.v1.schema.json", f"events/examples/{EVENT}.v1.json",
    "qa/test-catalog.json", "scripts/validate_contracts.py", "tests/modules/payables/test_commands.py",
    "tests/modules/payables/test_http.py", "tests/modules/payables/ux5-payable-workbench.test.mjs",
}

# New Python processes prevent importing the worker's platform, tests or event registry.
CREATE = """
import json
from pathlib import Path
from fastapi.testclient import TestClient
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from test_commands import Case
from test_http import write

config = PlatformConfig(environment="test")
assert config.event_registry_path == Path.cwd() / "events/registry.json"
case = Case(config)
with TestClient(create_app(case.runtime)) as client:
    reply = write(client, case, 0)
    body = reply.json()
    print(json.dumps([reply.status_code, body.get("code", body.get("status")), case.counts()]))
"""


def run(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LONGHAO_", "GIT_DIR", "GIT_WORK_TREE",
                                                                  "GIT_INDEX_FILE"))}
    env.update(PYTHONDONTWRITEBYTECODE="1", LONGHAO_DECISION_SQLITE_PATH=":memory:",
               PYTHONPATH=os.pathsep.join((".", "apps/api/src", "tests/modules/payables")))
    result = subprocess.run(args, cwd=repo, env=env, text=True, capture_output=True)
    assert result.returncode == 0, f"{args[:2]} exited {result.returncode}\n{result.stdout}\n{result.stderr}"
    return result.stdout.strip()


@pytest.fixture(scope="module")
def patched():
    assert PATCH.read_text().splitlines()[1] == f"base-commit: {BASE}"
    with TemporaryDirectory(prefix="payable-contracts-") as temp:
        repo = Path(temp) / "copy"
        run(ROOT, "git", "clone", "--local", "--shared", "--no-checkout", "--quiet", ROOT, repo)
        run(repo, "git", "checkout", "--quiet", "--detach", BASE)
        assert run(repo, "git", "rev-parse", "HEAD") == BASE
        assert not run(repo, "git", "status", "--porcelain")
        assert json.loads(run(repo, sys.executable, "-c", CREATE)) == [
            500, "EVENT_CONTRACT_NOT_REGISTERED", [0, 0, 0, 0]]
        print(run(repo, sys.executable, "scripts/check_contract_generator_parity.py"))
        run(repo, "git", "apply", "--index", "--check", "--whitespace=error", PATCH)
        run(repo, "git", "apply", "--index", "--whitespace=error", PATCH)
        assert set(run(repo, "git", "diff", "--cached", "--name-only").splitlines()) == FILES
        run(repo, "git", "diff", "--cached", "--check")
        assert json.loads(run(repo, sys.executable, "-c", CREATE)) == [201, "draft", [1, 1, 1, 1]]
        yield repo


def test_official_checks_and_two_clean_regenerations(patched):
    for script in ("check_contract_generator_parity", "validate_contracts", "validate_docs"):
        print(run(patched, sys.executable, f"scripts/{script}.py"))
    for _ in range(2):
        print(run(patched, sys.executable, "api/build_contracts.py"))
        # Compare both runs with the staged patch, including the new schema and example.
        run(patched, "git", "diff", "--exit-code", "--", "api", "events", "mocks")
        assert not run(patched, "git", "ls-files", "--others", "--", "api", "events", "mocks")


def read(repo, path):
    return json.loads((repo / path).read_text())


@pytest.fixture(scope="module")
def spec(patched):
    return yaml.safe_load((patched / "api/openapi.yaml").read_text())


def test_only_adds_payables(patched, spec):
    old = yaml.safe_load(run(patched, "git", "show", "HEAD:api/openapi.yaml"))
    for section in ("paths", "components"):
        for name, value in old[section].items():
            if section == "paths":
                assert spec[section][name] == value
            else:
                assert {k: spec[section][name][k] for k in value} == value
    index = read(patched, "api/schema-index.json")
    assert index["schemas"] == sorted(spec["components"]["schemas"])
    assert index["schema_count"] == len(index["schemas"])
    for path in ("api/operation-catalog.json", "events/registry.json"):
        previous = json.loads(run(patched, "git", "show", "HEAD:" + path))
        current = read(patched, path)
        assert current[:len(previous)] == previous
        assert len(current) - len(previous) == (1 if path == "events/registry.json" else len(OPS))
    old_fixtures = json.loads(run(patched, "git", "show", "HEAD:mocks/fixtures.json"))
    fixtures = read(patched, "mocks/fixtures.json")
    assert {k: fixtures[k] for k in old_fixtures} == old_fixtures
    assert fixtures.keys() - old_fixtures.keys() == OPS
    with (patched / "config/rbac-matrix.csv").open() as source:
        rbac = [r for r in csv.DictReader(source) if r["operation_id"] in OPS]
    assert len(rbac) == 5
    catalog = {r["operation_id"]: r for r in read(patched, "api/operation-catalog.json")}
    for oid in OPS:
        row = next(r for r in rbac if r["operation_id"] == oid)
        op = catalog[oid]
        wire = spec["paths"][op["path"]][op["method"]]
        assert row["module"] == op["module"] == wire["x-module"] == "M14"
        assert row["path"] == op["path"] and row["method"].lower() == op["method"]
        assert row["resource_scope"] == wire["x-resource-ownership"] == "tenant_and_scope"
        roles = ["finance_checker"] if oid == "approve_payable" else ["finance_operator"]
        if oid == "get_payable":
            roles.append("finance_checker")
        assert row["roles"].split("|") == op["roles"] == wire["x-allowed-roles"] == roles
        assert wire["security"] == [{"staffBearer": []}] and wire["x-synthetic-only"] is True
        assert wire["x-idempotency-required"] == op["compare_and_set"] == (oid != "get_payable")
        assert op["emits"] == (None if oid == "get_payable" else EVENT)
        parameters = [spec["components"]["parameters"][p["$ref"].split("/")[-1]] if "$ref" in p else p
                      for p in wire["parameters"]]
        assert not any(p["in"] == "query" for p in parameters)
        required = {p["name"]: p["schema"] for p in parameters if p["in"] == "header" and p["required"]}
        if oid == "get_payable":
            assert not required and "requestBody" not in wire
        else:
            assert set(required) == {"If-Match", "Idempotency-Key"}
            match = Draft202012Validator(required["If-Match"])
            for invalid in ('W/"1"', '*', '"01"', '"1000000000000000000"', '"1", "2"'):
                assert not match.is_valid(invalid)
            assert match.is_valid('"0"') == (oid == "create_payable")
            assert match.is_valid('"1"') == (oid != "create_payable")
            assert {"403", "409", "412", "422", "428", "500", "503"} <= wire["responses"].keys()


def test_client_cannot_supply_authority_or_claim_payment(patched, spec):
    fixtures = read(patched, "mocks/fixtures.json")

    def validator(name):
        return Draft202012Validator({"$ref": "#/components/schemas/" + name, "components": spec["components"]},
                                    format_checker=FormatChecker())

    for op in read(patched, "api/operation-catalog.json"):
        oid = op["operation_id"]
        if oid not in OPS:
            continue
        fixture = fixtures[oid]
        response = validator(op["response"])
        data = fixture["response"]
        response.validate(data)
        for change in ({"payment_status": "paid"}, {"simulation_only": False}, {"status": "paid"},
                       {"voucher": {**data["voucher"], "gross": {"amount": "-1", "currency": "TWD"}}}):
            assert not response.is_valid({**data, **change})
        if oid != "get_payable":
            request = validator(op["request"])
            body = fixture["request"]
            request.validate(body)
            for field in ("tenant_id", "amount", "accepted", "approved_by", "policy", "payment_status"):
                assert not request.is_valid({**body, field: "injected"})
            if oid == "create_payable":
                request.validate({**body, "purpose": " " + "合" * 240 + " "})
                for change in ({"purpose": "   "}, {"purpose": "合" * 241}, {"voucher_version": 0},
                               {"voucher_version": 2**63}, {"voucher_version": True}):
                    assert not request.is_valid({**body, **change})


def test_generated_payload_is_closed_and_synthetic(patched):
    registry = read(patched, "events/registry.json")
    row, = [r for r in registry if r["event_type"] == EVENT]
    assert (row["producer"], row["consumers"], row["aggregate_type"], row["classification"],
            row["schema_version"]) == ("M14", ["M14"], "payable", "internal", "1.0.0")
    validator = Draft202012Validator(read(patched / "events", row["schema"]), format_checker=FormatChecker())
    example = read(patched / "events", row["example"])
    validator.validate(example)
    payload = example["payload"]
    assert set(payload) == {"status", "voucher_version", "acceptance_version", "simulation_only"}
    for key in payload:
        assert not validator.is_valid(dict(example, payload={k: v for k, v in payload.items() if k != key}))
    for change in ({"simulation_only": False}, {"voucher_version": 0}, {"status": "paid"},
                   {"status": "draft", "acceptance_version": 1}, {"status": "verified", "acceptance_version": None},
                   {"status": "approved", "acceptance_version": 0}, {"payment_status": "paid"}):
        assert not validator.is_valid(dict(example, payload={**payload, **change}))


def test_payables_regression(patched):
    print(run(patched, sys.executable, "-m", "pytest", "-q", "--tb=short", "-rs", "-p", "no:cacheprovider",
              "tests/modules/payables"))


def test_workbench(patched):
    modules = ROOT / "apps/admin/node_modules"
    if not shutil.which("node") or not modules.is_dir():
        pytest.skip("Requires Node and the installed apps/admin dependencies for the jsdom bridge")
    (patched / "apps/admin/node_modules").symlink_to(modules.resolve(), target_is_directory=True)
    print(run(patched, "node", "--test", "tests/modules/payables/ux5-payable-workbench.test.mjs"))
