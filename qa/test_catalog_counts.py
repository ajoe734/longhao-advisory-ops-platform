"""Exercise the documentation gate against isolated catalog changes."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def catalog_gate(tmp_path):
    # Keep the real manifest, operation, table, and traceability checks in the run.
    for directory in ("agents", "api", "config", "database", "docs", "project"):
        (tmp_path / directory).symlink_to(ROOT / directory, target_is_directory=True)
    (tmp_path / "scripts").mkdir()
    script = tmp_path / "scripts/validate_docs.py"
    shutil.copyfile(ROOT / "scripts/validate_docs.py", script)
    (tmp_path / "qa").mkdir()
    shutil.copyfile(ROOT / "qa/traceability.csv", tmp_path / "qa/traceability.csv")
    shutil.copyfile(ROOT / "qa/uat.md", tmp_path / "qa/uat.md")
    catalog = tmp_path / "qa/test-catalog.json"

    def validate(data):
        catalog.write_text(json.dumps(data))
        before = catalog.read_bytes()
        result = subprocess.run([sys.executable, script], capture_output=True, text=True)
        assert catalog.read_bytes() == before
        return result

    return json.loads((ROOT / "qa/test-catalog.json").read_text()), validate


@pytest.mark.parametrize("field", ["module_case_count", "end_to_end_case_count"])
@pytest.mark.parametrize("value", [None, -1, "missing", "float"])
def test_invalid_declaration(catalog_gate, field, value):
    data, validate = catalog_gate
    original = data.pop(field)
    if value != "missing":
        data[field] = float(original) if value == "float" else value
    result = validate(data)
    assert result.returncode == 1
    assert field in result.stderr
    data[field] = original
    assert validate(data).returncode == 0


@pytest.mark.parametrize("level", [None, "unknown", []])
def test_invalid_level(catalog_gate, level):
    data, validate = catalog_gate
    case = data["tests"][0]
    case.pop("level")
    if level is not None:
        case["level"] = level
    result = validate(data)
    assert result.returncode == 1
    assert case["id"] in result.stderr and "level" in result.stderr


def test_count_drift_and_recovery(catalog_gate):
    data, validate = catalog_gate
    case = next(t for t in data["tests"] if t["level"] == "module_integration")
    data["tests"].append(dict(case, id="synthetic-extra", level="end_to_end"))
    result = validate(data)
    assert result.returncode == 1
    assert "end_to_end_case_count" in result.stderr
    data["end_to_end_case_count"] += 1
    assert validate(data).returncode == 0

    # A matching total alone must not hide a change of level.
    case["level"] = "end_to_end"
    result = validate(data)
    assert result.returncode == 1
    assert "module_case_count" in result.stderr and "end_to_end_case_count" in result.stderr


def test_missing_tests(catalog_gate):
    data, validate = catalog_gate
    del data["tests"]
    result = validate(data)
    assert result.returncode == 1
    assert "tests must be an array" in result.stderr
