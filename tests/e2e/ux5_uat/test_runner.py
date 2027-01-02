"""Socket-free checks of the real fixture, capture failure paths and browser assertion."""
from importlib import import_module
import json
import os
import socket
import subprocess
import sys
from unittest.mock import patch

import pytest

import receipt
import run


def test_workbench_fixture_without_listener(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.chdir(receipt.ROOT)
    monkeypatch.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
    monkeypatch.syspath_prepend(str(receipt.ROOT))
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        with TestClient(run.build_fixture()) as client:
            status = client.get("/health/ready").json()
            assert (status["status"], status["provider_mode"], status["environment"],
                    status["loaded_modules"]) == ("ready", "synthetic", "test", 14)
            identities = client.get("/internal/platform/dev-identities").json()
            assert identities["tenant_id"] == receipt.TENANT
            actors = {item["key"]: item for item in identities["items"]}
            assert "service_agent" in actors["service-agent"]["roles"]
            assert "platform_admin" in actors["platform-admin"]["roles"]

            def read(path, key):
                result = client.get(path, headers={"Authorization": actors[key]["authorization"]})
                result.raise_for_status()
                return result.json()

            def counters():
                world = read("/internal/platform/world", "platform-admin")
                assert world["tenant_id"] == receipt.TENANT
                return world["relayed_events"], len(read("/internal/platform/outbox", "platform-admin")["items"])

            before = counters()
            rows = read("/api/v1/work-items", "service-agent")["items"]
            ids = {row["work_item_id"] for row in rows if row["status"] == "completed"
                   and row["title"].startswith("合成瀏覽器驗收案件 ")}
            assert len(ids) == 12 and all(key.startswith("support:") for key in ids)
            assert before == counters()


@pytest.mark.parametrize("negative,code", [(False, 0), (True, 1)])
def test_browser_count_assertion_only(negative, code):
    module = (receipt.HERE / "browser.mjs").as_uri()
    script = f'import {{ assertCompleted }} from "{module}"; assertCompleted(12, {json.dumps(negative)});'
    proc = subprocess.run(["node", "--input-type=module", "--eval", script], capture_output=True)
    assert proc.returncode == code
    if negative:
        assert b"ERR_ASSERTION" in proc.stderr and b"completed-count" in proc.stderr


def test_missing_playwright_is_nonzero_without_launch(tmp_path):
    admin = tmp_path / "apps/admin"
    admin.mkdir(parents=True)
    (admin / "package.json").write_bytes((receipt.ROOT / "apps/admin/package.json").read_bytes())
    proc = subprocess.run(["node", receipt.HERE / "browser.mjs", "--preflight"],
                          cwd=tmp_path, capture_output=True, env=run.environment())
    assert proc.returncode == 2 and b"Playwright" in proc.stderr


def test_isolated_environment(monkeypatch):
    monkeypatch.setenv("LONGHAO_ENV", "production")
    monkeypatch.setenv("LONGHAO_TEST_DATABASE_URL", "unused")
    monkeypatch.setenv("NODE_OPTIONS", "unused")
    env = run.environment()
    assert env["LONGHAO_ENV"] == "test" and env["LONGHAO_SYNTHETIC_PROVIDERS"] == "true"
    assert "LONGHAO_TEST_DATABASE_URL" not in env and "NODE_OPTIONS" not in env


@pytest.mark.parametrize("screen", list(receipt.PROBES))
def test_missing_node_is_blocked(tmp_path, monkeypatch, screen):
    monkeypatch.setattr(run.shutil, "which", lambda _: None)
    rows = receipt.ledger(receipt.sources())
    context = dict(product_sha="a" * 40, tool_sha="a" * 40, run_id="fixture", tenant_id=receipt.TENANT,
                   negative=False, channel="chrome")
    output = tmp_path / "blocked"
    assert run.collect(output, context, rows, [screen]) == 2
    recorded = json.loads((output / "receipt.json").read_bytes())
    assert recorded["exit_code"] == 2 and recorded["result"] == "BLOCKED"
    assert recorded["problem"] == "Node and npm required"
    assert recorded["totals"]["PASS"] == 0
    assert all(not case["executed"] and not case["evidence"] for case in recorded["cases"])
    assert [r["case_id"] for r in recorded["cases"] if r["result"] == "BLOCKED"] == [screen]
    assert recorded["acceptance"] == "NOT_RUN" and list(output.iterdir()) == [output / "receipt.json"]
    with pytest.raises(FileExistsError):
        run.collect(output, context, rows, [screen])


def test_unmapped_cli_roundtrip(tmp_path):
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    output = tmp_path / "unmapped"
    options = [output, "--product-sha", head, "--tool-sha", head, "--run-id", "cli-test",
               "--case", "UC-01-A", "--case", "UC-11-A"]

    def invoke(script, *args):
        return subprocess.run([sys.executable, receipt.HERE / script, *args],
                              cwd=tmp_path, capture_output=True, text=True)

    run_result = invoke("run.py", *options)
    assert run_result.returncode == 2 and "BLOCKED" in run_result.stdout, run_result.stderr
    raw = (output / "receipt.json").read_bytes()
    result = json.loads(raw)
    assert result["commands"] == {} and result["totals"]["PASS"] == 0
    assert result["totals"]["BLOCKED"] == len(result["selected"]) > 2
    verify_result = invoke("receipt.py", *options, "--receipt-sha256", receipt.digest(raw))
    assert verify_result.returncode == 2 and "BLOCKED" in verify_result.stdout
    assert "digest mismatch" in invoke("receipt.py", *options, "--receipt-sha256", "0" * 64).stderr


@pytest.mark.parametrize("product,tool", [("short", "a" * 40), ("a" * 40, "0" * 40)])
def test_binding_requires_full_expected_sha(product, tool):
    with pytest.raises(ValueError, match="SHA|checkout"):
        receipt.binding(product, tool, "fixture", "chrome", False)


def browser_pair():
    """Explicit hosted/desktop entry point. Never invoked by offline pytest discovery."""
    args, _, _, selected = receipt.arguments()
    receipt.require(not args.negative and selected == [receipt.SCREEN] and len(args.run_id) <= 71,
                    "supply one S00.1 run prefix of at most 71 characters")
    args.folder.mkdir(parents=True, exist_ok=False)
    runs = [("positive", receipt.SCREEN, 0), ("negative", receipt.SCREEN, 1)]
    # ci.yml supplies UX5_SHA and retains pair/*/{receipt.json,effects-*.json,work-*.png}.
    # Keep the desktop smoke pair unchanged and give the candidate its own S21.2 receipt.
    if "UX5_SHA" in os.environ:
        receipt.require(os.environ["UX5_SHA"] == args.product_sha == args.tool_sha, "wrong hosted candidate")
        runs.append(("recovery", "S21.2", 0))
    for name, screen, expected in runs:
        output = args.folder / name
        options = [output, "--case", screen, "--product-sha", args.product_sha, "--tool-sha", args.tool_sha,
                   "--channel", args.channel, "--run-id", f"{args.run_id}-{name}"]
        if expected:
            options.append("--negative")
        code = subprocess.run([sys.executable, receipt.HERE / "run.py", *options]).returncode
        receipt.require(code == expected, f"{name} runner exited {code}")
        raw = receipt.artifact(output, "receipt.json")
        verify = [sys.executable, receipt.HERE / "receipt.py", *options, "--receipt-sha256", receipt.digest(raw)]
        check = subprocess.run(verify)
        report = receipt.decode(raw)
        receipt.require(check.returncode == report["exit_code"] == expected, f"{name} receipt mismatch")
        probe = next(row for row in report["cases"] if row["case_id"] == screen)
        receipt.require(probe["executed"] == 1 and probe["skipped"] == 0 and
                        probe["result"] == ("FAIL" if expected else "PASS"), "missing smoke result")
        if screen == "S21.2":
            # The same genuine files must fail with a different run pin, for that reason.
            verify[verify.index("--run-id") + 1] = args.run_id + "-positive"
            mixed = subprocess.run(verify, capture_output=True, text=True)
            receipt.require(mixed.returncode == 2 and "mixed browser run or entry" in mixed.stderr,
                            "recovery verifier did not reject the mixed run")
            print("S21.2 verified. Wrong run ID rejected. Coverage remains PARTIAL.")
        if expected:
            receipt.require(probe["reason"] == "completed-count", "negative failed for the wrong reason")
    print("Workbench probe distinguished 12 from 13. UX5 coverage remains PARTIAL.")


if __name__ == "__main__":
    browser_pair()


FAILURE_PROBES = ("service", "people", "refund", "reconciliation", "delivery", "recovery", "aml", "research")


def test_registered_worlds_share_the_capture_contract(tmp_path, monkeypatch):
    from contextlib import contextmanager

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "combined", "chrome", False)
    context["selected"] = list(rows)
    repo, output = tmp_path / "product", tmp_path / "evidence"
    repo.mkdir()
    output.mkdir()
    observed = []
    active = receipt.active_probes(context["selected"])
    names = {p.command for p in active if p.world}
    assert {"people", "delivery", "refund", "reconciliation", "recovery"} <= names and "analytics" not in names
    batches = []

    @contextmanager
    def fixture(root, env, commands):
        batch = {p.name.removesuffix("-binding.json") for p in root.glob("*-binding.json")}
        batches.append(batch)
        assert not (root / "listener.port").exists()
        (root / "listener.port").touch()
        for name in batch:
            assert receipt.decode((root / f"{name}-binding.json").read_bytes()) == context
        yield "offline"
        for name in batch:
            (root / f"{name}-world.json").write_text(name)
        commands["fixture"] = 0

    def dispatch(args, **kwargs):
        probe = active[len(observed)]
        assert args == ["node", receipt.HERE / probe.script, "offline", output]
        assert receipt.decode(kwargs["input"]) == dict(binding=context, entry=probe.entry, widths=receipt.WIDTHS)
        observed.append(probe.command)
        return subprocess.CompletedProcess(args, int(probe.command in failures))

    monkeypatch.setattr(run, "prepare", lambda *args: None)
    monkeypatch.setattr(run, "fixture", fixture)
    monkeypatch.setattr(subprocess, "run", dispatch)
    failures = {"matching", *FAILURE_PROBES}
    commands = {}
    run.capture(repo, output, context, commands)
    assert batches == [names - {"aml", "research", "profile", "compliance", "revenue", "journeys"},
                       {"profile"}, {"aml"}, {"research"}, {"compliance"}, {"revenue"}, {"journeys"}]
    assert observed.index("refund") < observed.index("reconciliation") < observed.index("delivery") < observed.index("recovery")
    assert observed == [p.command for p in active]
    assert len(set(observed)) == len(active)
    assert commands == {**dict.fromkeys(observed, 0), "fixture": 0, **dict.fromkeys(failures, 1)}
    for probe in active:
        if probe.world:
            assert (output / f"{probe.evidence_stem}-world.json").read_text() == probe.command


def test_all_selected_share_member_fixture(tmp_path, monkeypatch):
    """Replay HTTP checks in capture order. UI/PNG samples only test the format."""
    from fastapi.testclient import TestClient
    from test_receipt import sample, validate, write_json
    from test_research import unsafe

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    monkeypatch.setattr(sys, "argv", ["run.py", str(tmp_path), "--all", "--product-sha", head,
                                     "--tool-sha", head, "--run-id", "combined"])
    _, context, rows, selected = receipt.arguments()
    active = receipt.probes(selected)
    assert selected == list(rows) and active == list(receipt.PROBES.values())
    # These probes explicitly reject offline format samples as browser evidence.
    browser_required = {"S00.2", "S18.3", "S15.2", *receipt.JOURNEYS}
    blocked = receipt.report(tmp_path, context, rows, selected, {}, "offline")
    for screen in browser_required:
        assert next(r for r in blocked["cases"] if r["case_id"] == screen)["result"] == "BLOCKED"
    selected = [key for key in selected if key not in browser_required]
    context["selected"] = selected
    active = receipt.probes(selected)
    worlds, traces = {}, {}
    monkeypatch.chdir(receipt.ROOT)
    monkeypatch.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
    monkeypatch.syspath_prepend(str(receipt.ROOT))
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        for batch in run.fixture_groups(selected):
            directory = tmp_path / batch[0].fixture
            directory.mkdir()
            for probe in batch:
                if probe.world:
                    write_json(directory / f"{probe.command}-binding.json", context)
            app, fixtures = run.build_worlds(directory)
            worlds.update(fixtures)
            with TestClient(app) as client:
                actors = {row["key"]: row for row in client.get("/internal/platform/dev-identities").json()["items"]}
                for probe in batch:
                    name = probe.command
                    if name == "browser":
                        cases = client.get("/api/v1/work-items", headers={
                            "Authorization": actors["service-agent"]["authorization"],
                        }).json()["items"]
                        assert sum(row["status"] == "completed" and row["title"].startswith("合成瀏覽器驗收案件 ")
                                   for row in cases) == 12
                        continue
                    module = import_module(f"test_{name}")
                    world = fixtures.get(name)
                    checks = []
                    for width in receipt.WIDTHS:
                        if name == "audit":
                            result = module.exercise(client, world, f"合成抽樣 combined {width}")
                            check = module.format_check(width, *result)
                        elif name == "matching":
                            check = module.exercise(client, world, width)
                        else:
                            check = module.exercise(client, actors, world, width)
                        checks.append(check)
                    traces[name] = dict(binding=context, entry=probe.entry, platform="linux", os_version="offline",
                                        headed=False, checks=checks, result="PASS")

    _, _, codes = sample(tmp_path)
    for path in tmp_path.glob("*.json"):
        write_json(path, dict(receipt.decode(path.read_bytes()), binding=context))
    assert worlds["recovery"].refund is worlds["refund"]
    assert worlds["recovery"].world is worlds["refund"].world
    assert worlds["recovery"].provider.submit_calls == ["ux4-finance-" + worlds["refund"].identifier]
    originals = {name: world.evidence(context) for name, world in worlds.items()}
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        write_json(tmp_path / "settlement.json", run.settle_refund(worlds["refund"], context))
    for name, trace in traces.items():
        extra = [originals[name]] if name in originals else []
        import_module(f"test_{name}").artifacts(tmp_path, trace, *extra)
    codes.update({p.command: 0 for p in active})
    report = receipt.report(tmp_path, context, rows, selected, codes)
    passed = (receipt.PROBES.keys() - browser_required) | set(receipt.REFUND_CASES)
    assert {r["case_id"] for r in report["cases"] if r["result"] == "PASS"} == passed
    assert report["totals"] == dict(PASS=len(passed), BLOCKED=len(selected) - len(passed),
                                    FAIL=0, NOT_RUN=len(browser_required))
    assert report["coverage"] == "PARTIAL" and report["acceptance"] == "NOT_RUN"
    checked = validate(tmp_path, context, rows, selected, report)
    assert checked["result"] == "BLOCKED" and checked["exit_code"] == 2
    # A real assertion failure must outrank the unmapped rows even with --all.
    for name in FAILURE_PROBES:
        probe, = [p for p in active if p.command == name]
        path = tmp_path / f"{probe.evidence_stem}.json"
        failed = json.loads(json.dumps(traces[name]))
        failed["result"] = "FAIL"
        if name == "research":
            unsafe(failed["checks"][1])
        elif name == "reconciliation":
            from test_reconciliation import wrong_amount

            wrong_amount(failed["checks"][1])
        else:
            failed["checks"][1].update(result="FAIL", stage="reload", failure="interaction")
        write_json(path, failed)
        failure = receipt.report(tmp_path, context, rows, selected, {**codes, name: 1})
        lost = len(receipt.REFUND_CASES) if name in ("refund", "recovery") else 0
        assert failure["totals"] == dict(report["totals"], FAIL=1, PASS=len(passed) - 1 - lost,
                                         BLOCKED=report["totals"]["BLOCKED"] + lost)
        failed_row, = (row for row in failure["cases"] if row["result"] == "FAIL")
        assert failed_row["test_id"] == f"{name}.mjs::{name}" and failed_row["evidence"]
        assert validate(tmp_path, context, rows, selected, failure)["exit_code"] == 1
        write_json(path, traces[name])
    # Even a self-consistent S21.2 trace must refer to S16.2's original payment.
    recovery_path = tmp_path / "effects-recovery-world.json"
    recovery = json.loads(recovery_path.read_bytes())
    recovery["impact"]["source"]["invoice"]["invoice_number"] = "other"
    write_json(recovery_path, recovery)
    with pytest.raises(ValueError, match="different refund and recovery originals"):
        receipt.report(tmp_path, context, rows, selected, codes)
    write_json(recovery_path, originals["recovery"])
    for command in codes:
        incomplete = dict(codes)
        del incomplete[command]
        with pytest.raises(ValueError, match="missing or failed command"):
            validate(tmp_path, context, rows, selected, dict(report, commands=incomplete))
    for change in (dict(run_id="other"), dict(product_sha="0" * 40), dict(tool_sha="0" * 40)):
        write_json(tmp_path / "matching-world.json", dict(originals["matching"], binding=dict(context, **change)))
        with pytest.raises(ValueError, match="mixed matching world"):
            validate(tmp_path, context, rows, selected, report)
    write_json(tmp_path / "matching-world.json", originals["matching"])
    write_json(tmp_path / "analytics.json", dict(traces["analytics"], binding=dict(context, selected=["S21.4"])))
    with pytest.raises(ValueError, match="mixed browser run"):
        receipt.report(tmp_path, context, rows, selected, codes)


def test_refund_chain(tmp_path, monkeypatch):
    """Real in-process requests. Browser metadata and PNGs are offline format samples."""
    from fastapi.testclient import TestClient
    from test_receipt import write_json, validate

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    context, rows = receipt.binding(head, head, "refund-chain", "chrome", False)
    selected = context["selected"] = list(receipt.REFUND_CHAIN)
    commands = dict.fromkeys((*receipt.SETUP, "refund", "recovery"), 0)
    monkeypatch.chdir(receipt.ROOT)
    monkeypatch.syspath_prepend(str(receipt.ROOT / "apps/api/src"))
    monkeypatch.syspath_prepend(str(receipt.ROOT))
    with patch.dict(os.environ, run.environment(), clear=True), \
            patch.object(socket.socket, "bind", side_effect=AssertionError("unexpected listener")):
        for probe in receipt.probes(selected):
            write_json(tmp_path / f"{probe.command}-binding.json", context)
        app, worlds = run.build_worlds(tmp_path)
        with TestClient(app) as client:
            actors = {row["key"]: row for row in client.get("/internal/platform/dev-identities").json()["items"]}
            for probe in receipt.probes(selected):
                module = import_module("test_" + probe.command)
                world = worlds[probe.command]
                checks = [module.exercise(client, actors, world, width) for width in receipt.WIDTHS]
                trace = dict(binding=context, entry=probe.entry, platform="linux", os_version="offline",
                             headed=False, checks=checks, result="PASS")
                module.artifacts(tmp_path, trace, world.evidence(context))
        settlement = run.settle_refund(worlds["refund"], context)
    path = tmp_path / "settlement.json"
    assert "Bearer " not in json.dumps(settlement)
    write_json(path, settlement)
    report = receipt.report(tmp_path, context, rows, selected, commands)
    checked = validate(tmp_path, context, rows, selected, report)
    assert checked["exit_code"] == 0 and checked["acceptance"] == "NOT_RUN"
    assert {r["case_id"] for r in checked["cases"] if r["result"] == "PASS"} == set(selected)
    # Two reads and an earned reversal do not prove termination, duplicate
    # collection, chargeback or the other contract's continuing entitlement.
    assert all(r["result"] != "PASS" for r in checked["cases"] if r["case_id"] == "E2E-05")
    extra = [*selected, "E2E-05"]
    with pytest.raises(ValueError):
        receipt.report(tmp_path, dict(context, selected=extra), rows, extra, commands)
    for fault in ("binding", "duplicate", "offset", "return", "skip", "empty", "missing"):
        broken = json.loads(json.dumps(settlement))
        if fault == "binding":
            broken["binding"]["run_id"] = "other"
        elif fault == "duplicate":
            broken["samples"][1]["effects"]["outbox"] += 1
        elif fault == "offset":
            broken["adjustments"][0]["replies"][1]["id"] = "other"
        elif fault == "skip":
            broken["samples"][0]["skipped"] = 1
        elif fault == "return":
            broken["correction"]["attempts"][1]["status"] = 200
        elif fault == "empty":
            broken["samples"] = []
        if fault == "missing":
            path.unlink()
        else:
            write_json(path, broken)
        with pytest.raises(ValueError):
            receipt.report(tmp_path, context, rows, selected, commands)


@pytest.mark.parametrize("suite,channel", [("refund", "chrome"), ("refund", "msedge"), ("diagnostics", "chrome")])
def test_candidate_matrix_missing_runtime(tmp_path, suite, channel):
    """Run the real workflow step with only Git on PATH. No browser or server may start."""
    import shutil
    import yaml

    ci = yaml.load((receipt.ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    job = ci["jobs"]["ux5-browser-evidence"]
    step, = [step for step in job["steps"] if step.get("shell") == "python"]
    assert any(row["suite"] == suite and row["channel"] == channel for row in job["strategy"]["matrix"]["include"])
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    (tmp_path / "git").symlink_to(shutil.which("git"))
    env = dict(os.environ, PATH=str(tmp_path), RUNNER_TEMP=str(tmp_path), UX5_CHANNEL=channel,
               UX5_SUITE=suite, UX5_SHA=head, GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1")
    result = subprocess.run([sys.executable, "-c", step["run"]], cwd=receipt.ROOT, env=env, timeout=30)
    assert result.returncode == 2
    root = tmp_path / "ux5-browser"
    report = receipt.decode((root / "capture/receipt.json").read_bytes())
    expected = (*receipt.REFUND_CHAIN, "E2E-05") if suite == "refund" else ("S00.2", "S07.1", "S15.1", "S15.2", "S17.3", "S18.3")
    assert report["selected"] == list(expected) and report["totals"]["BLOCKED"] == len(expected)
    assert report["binding"]["product_sha"] == report["binding"]["tool_sha"] == head
    assert report["binding"]["channel"] == channel
    assert report["problem"] == ("visible Edge requires Windows" if channel == "msedge" else "Node and npm required")
    assert "run.py exit 2" in (root / "commands.log").read_text()


@pytest.mark.parametrize("channel", ["chrome", "msedge"])
@pytest.mark.parametrize("cases", [receipt.REFUND_CHAIN, tuple(receipt.JOURNEYS)], ids=["refund", "journeys"])
def test_separate_capture_and_verify_without_runtime(tmp_path, channel, cases):
    """Exercise both selections independently, even on a nonzero capture."""
    import shutil

    head = receipt.git("rev-parse", "HEAD").decode().strip()
    (tmp_path / "git").symlink_to(shutil.which("git"))
    env = dict(run.environment(), PATH=str(tmp_path))
    folder = tmp_path / "capture"
    args = [folder, "--channel", channel, "--product-sha", head, "--tool-sha", head, "--run-id", "offline"]
    for case in cases:
        args.extend(["--case", case])

    def invoke(script, *extra):
        result = subprocess.run([sys.executable, receipt.HERE / script, *args, *extra],
                                cwd=receipt.ROOT, env=env, capture_output=True, text=True, timeout=30)
        assert result.returncode == 2 and result.stdout.startswith("BLOCKED"), result.stderr
        return result.stdout

    pin = invoke("run.py").split("receipt SHA256 ")[1].strip()
    raw = (folder / "receipt.json").read_bytes()
    assert receipt.digest(raw) == pin
    invoke("receipt.py", "--receipt-sha256", pin)
    report = receipt.decode(raw)
    assert report["selected"] == list(cases) and report["totals"]["BLOCKED"] == len(cases)
    assert report["journeys"] == {key: "BLOCKED" if key in cases else "NOT_RUN" for key in receipt.JOURNEYS}
    assert report["acceptance"] == "NOT_RUN" and report["exit_code"] == 2


@pytest.mark.parametrize("case", receipt.REFUND_CASES)
def test_business_case_cli_dependencies(case, monkeypatch, tmp_path):
    head = receipt.git("rev-parse", "HEAD").decode().strip()
    monkeypatch.setattr(sys, "argv", ["run.py", str(tmp_path), "--case", case, "--product-sha", head,
                                     "--tool-sha", head, "--run-id", "individual"])
    _, context, rows, selected = receipt.arguments()
    assert selected == [case, "S16.2", "S21.2"]
    report = receipt.report(tmp_path, context, rows, selected, {}, "missing browser")
    assert report["exit_code"] == 2
    cases = {row["case_id"]: row for row in report["cases"]}
    assert cases[case]["test_id"] == "run.py::settle_refund"
    assert cases[case]["reason"] == "missing browser" and cases[case]["result"] == "BLOCKED"
    assert all(cases[k]["result"] == "NOT_RUN" for k in receipt.REFUND_CASES if k != case)


def test_install_from_exported_admin_preserves_npm_error(tmp_path, capfd):
    """Real git archive and process boundary, no package downloads or listeners."""
    repo = tmp_path / "export with spaces"
    repo.mkdir()
    npm = tmp_path / "npm"
    npm.write_text('#!/bin/sh\n[ -f package.json ] && [ "$1" = install ] || exit 9\n'
                   'echo "npm error code ENOENT" >&2\nexit 42\n')
    npm.chmod(0o755)
    env = run.environment()
    env["PATH"] = str(tmp_path) + os.pathsep + env["PATH"]
    context = dict(channel="chrome", product_sha=receipt.git("rev-parse", "HEAD").decode().strip(),
                   fixture_sha256=receipt.digest((receipt.ROOT / receipt.FIXTURE).read_bytes()))
    commands = {}
    with pytest.raises(ValueError, match="install exited 42"):
        run.prepare(repo, context, commands, env)
    assert commands == {"archive": 0, "install": 42}
    assert "npm error code ENOENT" in capfd.readouterr().err


def test_revenue_denied_stream_is_consumed_once():
    """Model a body that cannot finish until a reader pulls, without a listener."""
    script = r"""
import assert from "node:assert/strict";
import * as probe from "./tests/e2e/ux5_uat/revenue.mjs";
const metrics = "/api/v1/analytics/metrics";
const origin = "https://example.invalid";
globalThis.location = new URL(origin);
for (const [path, status, drain] of [
  [metrics + "?mode=module_data", 403, true],
  [metrics, 200, false],
  [metrics + "/other", 403, false],
  ["/api/v1/finance/revenue-runs", 403, false],
]) {
  let pulls = 0, requests = 0;
  const stream = new ReadableStream({
    pull(controller) {
      pulls++;
      controller.enqueue(new TextEncoder().encode('{"sample":1}'));
      controller.close();
    },
  }, {highWaterMark: 0});
  const original = new Response(stream, {status});
  Object.defineProperty(original, "url", {value: origin + path});
  const init = {headers: {Authorization: "synthetic-only"}};
  globalThis.fetch = async (url, options) => {
    requests++;
    assert.equal(url, path);
    assert.equal(options, init);
    return original;
  };
  probe.observeDeniedMetrics(metrics);
  const result = await fetch(path, init);
  assert.equal(result, original);
  assert.equal(result.bodyUsed, false);
  assert.equal(pulls, Number(drain), "analytics 403 stream left unread or unrelated body consumed");
  assert.deepEqual(await result.json(), {sample: 1});
  assert.equal(requests, 1);
  assert.equal(pulls, 1);
}
"""
    proc = subprocess.run(["node", "--input-type=module", "--eval", script], cwd=receipt.ROOT,
                          capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    assert not proc.stdout and not proc.stderr
