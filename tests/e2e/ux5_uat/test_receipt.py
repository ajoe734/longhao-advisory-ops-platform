"""Offline receipt tests use synthetic artifacts and grant no browser credit."""
import json

import pytest

import receipt


def test_real_selection():
    rows = receipt.ledger(receipt.sources())
    assert receipt.select(rows, ["UC-01-A"]) == [
        key for key in rows if key.startswith("UX5-UC-01-A-")
    ]
    assert rows["UX5-UC-11-C-E01"]["kind"] == "exception"
    assert rows["S00.1"]["owner"] == "UX5-FOUNDATION"
    assert "UX5-OPS" in rows["E2E-07"]["owners"]


@pytest.mark.parametrize("screen,owner,command,unmapped", [
    ("S21.2", "UX5-OPS", "recovery", ["UC-21-C", "UC-21-F", "UC-21-G", "S21.3", "E2E-07"]),
    ("S15.1", "UX5-LEDGER", "reconciliation", ["UC-15-A", "S15.3", "E2E-03"]),
    ("S15.2", "UX5-LEDGER", "revenue", ["UC-15-B", "UC-15-F", "S15.3", "E2E-03"]),
    ("S16.2", "UX5-REFUND", "refund", ["UC-16-C", "S16.1", "S16.3", "E2E-05", "E2E-07"]),
    ("S00.2", "UX5-PROFILE", "profile", ["UC-01-A", "S01.1", "S01.2"]),
    ("S18.3", "UX5-COMPLIANCE", "compliance", ["UC-18-C", "S18.1", "S18.2"]),
    ("S17.3", "UX5-AML", "aml", ["UC-17-A", "S17.1", "S17.2"]),
    ("S07.1", "UX5-RESEARCH", "research", ["UC-07-A", "UC-07-B", "UC-07-C", "UC-07-D", "S07.2", "E2E-02"]),
])
def test_probe_requires_same_revision_and_never_selects_the_flow(screen, owner, command, unmapped):
    rows = receipt.ledger(receipt.sources())
    selected = receipt.select(rows, [screen])
    context = dict(product_sha="a" * 40, tool_sha="b" * 40, negative=False, selected=selected)
    with pytest.raises(ValueError, match="same revision"):
        receipt.validate_selection(context, selected)
    assert rows[screen]["owner"] == owner
    assert selected == [screen]
    probe, = receipt.probes(selected)
    assert probe.test_id == f"{command}.mjs::{command}" and probe.world
    assert not receipt.probes(receipt.select(rows, unmapped))


@pytest.mark.parametrize("requested", [
    [], ["UC-01-A", "UX5-UC-01-A-N01"], ["UX5-UC-01-A-E99"], ["S00.1", "S00.1"], ["E2E-08"],
])
def test_reject_bad_selection(requested):
    with pytest.raises(ValueError):
        receipt.select(receipt.ledger(receipt.sources()), requested)


def test_ledger_drift():
    raw = receipt.sources()
    raw[receipt.SOURCES[3]] = raw[receipt.SOURCES[3]].replace(b"### E2E-07 ", b"### E2E-08 ")
    with pytest.raises(ValueError, match="map and plan"):
        receipt.ledger(raw)
    raw = receipt.sources()
    flows = json.loads(raw[receipt.SOURCES[0]])
    flows["flows"][0]["exception_cases"].pop()
    raw[receipt.SOURCES[0]] = json.dumps(flows).encode()
    with pytest.raises(ValueError, match="incomplete"):
        receipt.ledger(raw)
    with pytest.raises(ValueError, match="duplicate JSON"):
        receipt.decode('{"result":"FAIL","result":"PASS"}')


def png(width, shade=0):
    """Generate a blank PNG in memory for file integrity tests, never retained as UAT evidence."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, 900, 8, 0, 0, 0, 0)
    pixels = zlib.compress((b"\0" + bytes([shade]) * width) * 900)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


def write_json(path, obj):
    raw = json.dumps(obj).encode()
    path.write_bytes(raw)
    return receipt.digest(raw)


def sample(folder, *, negative=False, channel="chrome"):
    from uuid import UUID

    raw = receipt.sources()
    rows = receipt.ledger(raw)
    binding = dict(product_sha="a" * 40, tool_sha="b" * 40, run_id="offline", tenant_id=receipt.TENANT,
                   channel=channel, negative=negative, source_sha256={k: receipt.digest(v) for k, v in raw.items()})
    edge = channel == "msedge"
    ids = [f"support:{UUID(int=i)}" for i in range(12)]
    snapshot = dict(ids=ids, relayed_events=18, outbox=3)
    trace = dict(binding=binding, entry=receipt.PROBES["S00.1"].entry, platform="win32" if edge else "linux",
                 os_version="test", headed=edge, checks=[], result="PASS")
    commands = dict.fromkeys((*receipt.SETUP, "browser"), 0)
    for width in receipt.WIDTHS:
        image = png(width)
        (folder / f"work-{width}.png").write_bytes(image)
        write_json(folder / f"effects-{width}.json", dict(binding=binding, width=width,
                   screenshot_sha256=receipt.digest(image),
                   before=snapshot, after=snapshot, write_requests=0))
        trace["checks"].append(dict(width=width, height=900, locale="zh-TW", timezone="Asia/Taipei",
                                    brand="Microsoft Edge" if edge else "Google Chrome", version="133.0.1.2",
                                    role="service-agent", filter="completed", search="合成瀏覽器驗收案件",
                                    ids=ids, expected=13 if negative else 12))
        if negative:
            trace.update(result="FAIL", reason="completed-count")
            commands["browser"] = 1
            break
    write_json(folder / "browser.json", trace)
    return binding, rows, commands


def validate(folder, binding, rows, selected, report):
    sha = write_json(folder / "receipt.json", report)
    return receipt.verify(folder, sha, binding, rows, selected)


@pytest.mark.parametrize("channel", ["chrome", "msedge"])
@pytest.mark.parametrize("negative", [True, False])
def test_partial_and_negative(tmp_path, channel, negative):
    binding, rows, commands = sample(tmp_path, negative=negative, channel=channel)
    selected = ["S00.1"]
    report = receipt.report(tmp_path, binding, rows, selected, commands)
    checked = validate(tmp_path, binding, rows, selected, report)
    assert checked["coverage"] == "PARTIAL" and checked["acceptance"] == "NOT_RUN"
    assert checked["result"] == ("FAIL" if negative else "PARTIAL")
    assert checked["exit_code"] == int(negative)
    assert checked["totals"]["NOT_RUN"] == 354
    assert checked["totals"]["FAIL" if negative else "PASS"] == 1


@pytest.mark.parametrize("fault", [
    "product_sha", "tool_sha", "tenant_id", "run_id", "source_sha256", "unknown", "duplicate", "empty",
    "omitted", "skip", "executed", "test_id", "entry", "evidence", "source", "full", "failed_build", "exit",
])
def test_reject_corrupted_receipt_even_with_new_digest(tmp_path, fault):
    binding, rows, commands = sample(tmp_path)
    selected = ["S00.1"]
    report = receipt.report(tmp_path, binding, rows, selected, commands)
    cases = report["cases"]
    probe = next(row for row in cases if row["case_id"] == "S00.1")
    if fault in binding:
        report["binding"] = {**binding, fault: "0" * 40}
    elif fault == "unknown":
        cases[-1]["case_id"] = "E2E-99"
    elif fault == "duplicate":
        cases[1] = cases[0]
    elif fault == "empty":
        report.update(selected=[], cases=[], totals={})
    elif fault == "omitted":
        cases.pop()
    elif fault == "skip":
        probe.update(skipped=1, executed=0)
    elif fault == "executed":
        probe["executed"] = 0
    elif fault == "full":
        report.update(coverage="FULL", result="PASS")
    elif fault == "failed_build":
        commands["build"] = 1
    elif fault == "exit":
        commands["browser"] = 1
    else:
        probe[fault] = None
    with pytest.raises(ValueError):
        validate(tmp_path, binding, rows, selected, report)


@pytest.mark.parametrize("name", ["work-1440.png", "effects-1600.json", "browser.json"])
def test_missing_or_corrupt_artifact(tmp_path, name):
    binding, rows, commands = sample(tmp_path)
    report = receipt.report(tmp_path, binding, rows, ["S00.1"], commands)
    path = tmp_path / name
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError):
        validate(tmp_path, binding, rows, ["S00.1"], report)
    path.unlink()
    with pytest.raises(ValueError, match="missing evidence"):
        validate(tmp_path, binding, rows, ["S00.1"], report)


@pytest.mark.parametrize("fault", ["mixed", "mutated", "writes", "non_windows", "width", "count", "image", "skip"])
def test_reject_invalid_observation_before_credit(tmp_path, fault):
    binding, rows, commands = sample(tmp_path, channel="msedge")
    path = tmp_path / ("browser.json" if fault in ("non_windows", "width", "count", "skip") else "effects-1280.json")
    data = json.loads(path.read_bytes())
    if fault == "mixed":
        data["binding"]["run_id"] = "different-run"
    if fault == "image":
        data["screenshot_sha256"] = "0" * 64
    if fault == "mutated":
        data["after"]["outbox"] += 1
    if fault == "writes":
        data["write_requests"] = 1
    if fault == "skip":
        data["checks"][0]["skipped"] = 1
    if fault == "non_windows":
        data["platform"] = "linux"
    if fault == "width":
        data["checks"].pop()
    if fault == "count":
        data["checks"][0]["ids"].pop()
    write_json(path, data)
    with pytest.raises(ValueError):
        receipt.report(tmp_path, binding, rows, ["S00.1"], commands)


def test_all_unmapped_block_even_if_probe_passes(tmp_path):
    binding, rows, commands = sample(tmp_path)
    unmapped = rows.keys() - receipt.PROBES.keys() - receipt.JOURNEYS.keys()
    selected = [receipt.SCREEN, *sorted(unmapped)]
    report = receipt.report(tmp_path, binding, rows, selected, commands)
    assert report["totals"] == {"PASS": 1, "FAIL": 0, "BLOCKED": len(unmapped),
                                "NOT_RUN": len(receipt.PROBES) + len(receipt.JOURNEYS) - 1}
    assert report["exit_code"] == 2 and report["result"] == "BLOCKED"


def test_registry_and_negative_mode(monkeypatch):
    import sys

    rows = receipt.ledger(receipt.sources())
    assert rows["S02.1"]["owner"] == "UX5-CATALOG"
    assert rows["S03.1"]["owner"] == "UX5-MATCH"
    assert rows["S08.1"]["owner"] == "UX5-DELIVERY"
    assert rows["S09.1"]["owner"] == "UX5-MEMBER"
    assert rows["S14.2"]["owner"] == "UX5-SERVICE"
    assert rows["S19.1"]["owner"] == "UX5-PEOPLE"
    assert rows["S20.1"]["owner"] == "UX5-AUDIT"
    assert rows["S21.4"]["owner"] == "UX5-KPI"
    active = receipt.probes(list(rows))
    assert len({p.command for p in active}) == len(active) == len(receipt.PROBES)
    for key, probe in receipt.PROBES.items():
        assert probe.test_id == f"{probe.command}.mjs::{probe.command if key != receipt.SCREEN else 'workbench'}"
        assert (receipt.HERE / probe.script).is_file()
    assert receipt.probes(["S19.1"])[0].test_id == "people.mjs::people"
    assert receipt.probes(["S08.1"])[0].test_id == "delivery.mjs::delivery"
    unmapped = ["S08.2", "UC-08-A", "UC-08-B", "UC-08-C", "UC-08-D", "E2E-02", "E2E-07",
                "S19.2", "S19.3", "UC-19-A", "S14.1", "S14.3", "UC-14-A", "S02.2", "UC-02-A", "S09.2", "UC-09-A", "S03.2", "UC-03-A",
                "UX5-UC-20-A-N01", "S20.2", "UC-21-H"]
    assert receipt.probes(receipt.select(rows, unmapped)) == []
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    args = ["run.py", "unused", "--product-sha", head, "--tool-sha", head, "--run-id", "negative"]
    for key in receipt.PROBES.keys() - {receipt.SCREEN}:
        for extra in ([], ["--case", "S00.1"]):
            monkeypatch.setattr(sys, "argv", [*args, "--negative", "--case", key, *extra])
            with pytest.raises(ValueError, match="negative requires S00.1 alone"):
                receipt.arguments()


def test_interrupted_revenue_keeps_other_results(tmp_path):
    binding, rows, commands = sample(tmp_path)
    selected = receipt.select(rows, ["S00.1", "S15.2"])
    binding.update(tool_sha=binding["product_sha"], selected=selected,
                   provider_mode="synthetic", persistence_mode="memory")
    for path in tmp_path.glob("*.json"):
        write_json(path, dict(json.loads(path.read_text()), binding=binding))
    commands["revenue"] = 1
    write_json(tmp_path / "revenue-world.json", dict(binding=binding))
    image = png(1280)
    (tmp_path / "revenue-failure-1280.png").write_bytes(image)
    check = dict(width=1280, steps=[{}, {}, {}], failures=[], result="FAIL",
                 failure="timeout", screenshots={"failure": receipt.digest(image)})
    trace = dict(binding=binding, entry=receipt.PROBES["S15.2"].entry, platform="linux",
                 os_version="test", headed=False, checks=[check], result="FAIL")
    # A later viewport may finish normally even if the first one timed out.
    trace["checks"].append(dict(width=1440, height=900, locale="zh-TW", timezone="Asia/Taipei",
                                brand="Google Chrome", version="133.0.1.2", failures=[], result="PASS"))
    write_json(tmp_path / "revenue.json", trace)
    data = receipt.report(tmp_path, binding, rows, selected, commands)
    assert validate(tmp_path, binding, rows, selected, data)["exit_code"] == 2
    assert data["totals"] == dict(PASS=1, FAIL=0, BLOCKED=1, NOT_RUN=353)
    row = next(case for case in data["cases"] if case["case_id"] == "S15.2")
    assert row["reason"] == "1280 timeout after 3 steps"
    assert row["executed"] == 0
    (tmp_path / "revenue-failure-1280.png").unlink()
    with pytest.raises(ValueError, match="missing evidence"):
        validate(tmp_path, binding, rows, selected, data)
