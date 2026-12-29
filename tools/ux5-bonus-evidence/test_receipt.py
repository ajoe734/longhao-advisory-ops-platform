import sys
from copy import deepcopy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import run_bonus as b


@pytest.fixture(scope="module")
def packet(tmp_path_factory):
    out = tmp_path_factory.mktemp("bundle")
    ctx = b.context(b.git("rev-parse", "HEAD"), "42", "1")
    for variant in b.TREES:
        work = tmp_path_factory.mktemp("source") / variant
        b.export(work, variant)
        plan = b.inventory(work)
        assert len(plan["http"]) == (22 if variant == "patched" else 20)
        assert len(b.migrations(work, variant)) == (13 if variant == "patched" else 12)
        for group, names in plan.items():
            folder = out / variant / group
            folder.mkdir(parents=True)
            meta = b.binding(ctx, variant, group)
            (folder / "raw.log").write_text("skipped")
            b.write(folder / "exit.json", dict(**meta, exit=None, reason="skip"))
            for name in names:
                b.write(
                    folder / (name + ".json"), dict(**meta, case=name, absent="skip")
                )
    rows = b.indexed(out, ctx)
    b.write(out / "receipt.json", rows)
    return out, ctx, rows


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "duplicate",
        "run",
        "attempt",
        "tool",
        "product",
        "patch",
        "browser",
        "tree",
        "files",
        "empty",
    ],
)
def test_inventory(packet, fault):
    _out, _ctx, rows = packet
    damaged = deepcopy(rows)
    if fault == "missing":
        damaged.pop()
    elif fault == "duplicate":
        damaged[0] = damaged[-1]
    elif fault == "empty":
        damaged = []
    else:
        damaged[-1][fault] = "wrong"
    with pytest.raises(ValueError):
        b.validate(damaged, rows)


def test_rehash_before_product(packet):
    out, ctx, _rows = packet
    digest = b.sha(out / "receipt.json")
    assert {r["status"] for r in b.verify(out, ctx, digest)} == {"not_run"}
    with pytest.raises(ValueError, match="receipt digest"):
        b.verify(out, ctx, "0" * 64)
    path = out / "patched/chrome/raw.log"
    path.write_text("changed")
    try:
        with pytest.raises(ValueError, match="damaged"):
            b.verify(out, ctx, digest)
    finally:
        path.write_text("skipped")


def test_cross_attempt_raw(packet):
    out, ctx, _ = packet
    file = out / "original/msedge/unknown.json"
    before = b.load(file)
    b.write(file, {**before, "attempt": "2"})
    try:
        with pytest.raises(ValueError, match="mixed"):
            b.indexed(out, ctx)
    finally:
        b.write(file, before)


def test_empty_trace_skip_exception_and_product_failure():
    stages = [
        {"stage": x, "outcome": "passed", "log": ""}
        for x in ["setup", "call", "teardown"]
    ]
    raw = {"requests": [], "stages": stages}
    with pytest.raises(ValueError, match="sample"):
        b.http_status(raw)
    stages[1].update(outcome="skipped")
    assert b.http_status(raw)[0] == "not_run"
    stages[1].update(outcome="failed", log="ModuleNotFoundError")
    assert b.http_status(raw)[0] == "collector_error"
    stages[1].update(log="SpecGap: no lookup")
    assert b.http_status(raw)[0] == "failed"


def test_sql_parse_does_not_establish_concurrency(tmp_path):
    b.write(tmp_path / "exit.json", {"exit": 0})
    (tmp_path / "raw.log").write_text("20 statements")
    row = {
        "group": "postgres",
        "case": "concurrent",
        "observed": {"blocked": False, "count": 1, "loser": "23505", "winner": True},
    }
    assert b.classify(tmp_path, row)[0] == "failed"
    row["observed"]["blocked"] = True
    assert b.classify(tmp_path, row)[0] == "passed"
    row["observed"]["loser"] = "57014"
    assert b.classify(tmp_path, row)[0] == "failed"


def test_gate(packet):
    _, _, inventory = packet
    expected = b.known_defects()
    rows = []
    for item in inventory:
        key = item["variant"], item["group"], item["case"]
        status, detail = expected.get(key, ("passed", "ok"))
        rows.append(dict(**item, status=status, detail=detail))
    assert b.verdict(rows, False) == 1
    assert b.verdict(rows, True) == 0
    with pytest.raises(ValueError, match="94"):
        b.verdict(rows[:-1], True)
    for before, changes, code in [
        ("failed", {"detail": "TimeoutError: different selector"}, 4),
        ("failed", {"status": "passed"}, 4),
        ("not_run", {"status": "failed"}, 4),
        ("passed", {"status": "failed"}, 4),
        ("passed", {"status": "collector_error"}, 2),
    ]:
        damaged = deepcopy(rows)
        next(row for row in damaged if row["status"] == before).update(changes)
        assert b.verdict(damaged, True) == code


def test_cli_rejection(packet, monkeypatch, tmp_path):
    out, ctx, _ = packet
    for folder in (out, tmp_path):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "run_bonus.py",
                "verify",
                str(folder),
                "--tool",
                ctx["tool"],
                "--run",
                "42",
                "--attempt",
                "1",
                "--digest",
                "0" * 64,
                "--check-known-defects",
            ],
        )
        assert b.main() == 3
