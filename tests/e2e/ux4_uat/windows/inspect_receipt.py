"""Offline integrity and Workbench smoke checks only. Never grant UX4-UAT acceptance."""
import argparse
import hashlib
import json
import re
import subprocess
from datetime import date, datetime, timedelta
from uuid import UUID
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
TARGET = "aac0ca10cd5289f4028e986dd6cdf77168df2b08"
COMMANDS = ("node", "npm", "product", "archive", "venv", "dependencies", "admin", "build", "fixture", "browser")
SMOKE = ("WB-retry", "WB-return", "WB-delivery", "WB-denied")
FILES = ("coverage.json", "browser.mjs", "inspect_receipt.py", "run_windows.py", "test_receipt.py", "README.md",
         "scenario_fixture.py", "test_scenario_fixture.py")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def decode(data):
    return json.loads(data, object_pairs_hook=unique)


def tool_revision():
    """Bind all tool files to the trusted checkout, including staged changes."""
    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT, stderr=subprocess.DEVNULL)

    sha = git("rev-parse", "--verify", "HEAD").decode().strip()
    require(re.fullmatch("[0-9a-f]{40}", sha) and sha != TARGET, "invalid tool revision")
    for name in FILES:
        path = HERE / name
        require(path.read_bytes() == git("show", f"{sha}:{path.relative_to(ROOT).as_posix()}"),
                f"uncommitted tool file: {name}")
    return sha


def matrix():
    raw = (HERE / "coverage.json").read_bytes()
    spec = decode(raw)
    m = spec["manual"]
    require(spec["product_sha"] == TARGET and tuple(spec["automatic"]) == SMOKE, "wrong coverage target")
    require(list(m["use_cases"]) == [f"UC-{i:02}" for i in range(1, 22)]
            and list(m["screens"]) == [f"F{i:02}" for i in range(1, 22)]
            and list(m["cross"]) == [f"X{i}" for i in range(1, 11)]
            and len(m["flows"]) == 5 and len(m["kpi"]) == 13 and len(m["interactions"]) == 5
            and m["state_order"] == ["entry", "normal", "exception", "return", "recovered"]
            and list(m["navigation_per_uc"]) == ["index"] + [f"{i:02}" for i in range(1, 11)],
            "incomplete matrix")
    cases = {**m["flows"], **m["screens"], **m["cross"], **m["interactions"]}
    for key, screen in m["screens"].items():
        cases[key] = {**screen, "check": screen["check"] + "。逐驗適用狀態 " + "、".join(m["screen_states"])}
    for uc, row in m["use_cases"].items():
        base = {"frames": row["frames"], "tests": row["tests"]}
        for state, action in zip(m["state_order"], row["states"], strict=True):
            cases[f"{uc}.{state}"] = {**base, "check": action}
        for number, action in m["navigation_per_uc"].items():
            cases[f"{uc}.nav-{number}"] = {**base, "check": action, "prototype": True}
    for name, row in m["kpi"].items():
        cases[f"KPI-{name}"] = {**row, "frames": ["F21"], "path": cases["F21"]["path"], "tests": m["kpi_tests"],
                               "check": m["kpi_check"] + "。參照 " + row["check"]}
    require(len(cases) == 390, "case ID collision")
    for row in [*cases.values(), *spec["automatic"].values()]:
        require(row["check"] and row["tests"] and set(row["tests"]) <= spec["tests"].keys()
                and set(row.get("frames", [])) <= m["screens"].keys(), "invalid mapping")
    return digest(raw), cases


def loopback(origin):
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", origin)
    require(match and 1024 <= int(match[1]) <= 65535, "invalid loopback origin")
    return origin


def results(cases, browser):
    rows = dict.fromkeys((*SMOKE, *cases), "not_run")
    for key in browser["checks"]:
        require(key in SMOKE, "unknown automatic check")
        rows[key] = "passed"
    for item in browser["manual"]:
        key, state = item["id"], item["state"]
        require(key in cases and not cases[key].get("prototype"), "invalid product capture ID")
        require(state in ("captured", "failed", "skipped"), "manual credit forbidden")
        if rows[key] not in ("failed", "skipped"):
            rows[key] = state
    return rows


def check_smoke(checks):
    require(tuple(checks) == SMOKE, "missing or reordered smoke")
    require(checks["WB-retry"] == {"fault": 503, "completed": 12}, "retry evidence")
    back = checks["WB-return"]
    require(set(back) == {"before", "after", "filter", "focus", "keys"}
            and back["keys"] == ["Enter", "Enter"] and back["filter"] == "completed"
            and back["focus"] == "original-row" and type(back["before"]) is int and back["before"] > 500
            and type(back["after"]) is int and abs(back["after"] - back["before"]) <= 2,
            "keyboard return evidence")
    require(checks["WB-delivery"] == {"filter": "unknown_external_result", "target": "original-delivery"}
            and checks["WB-denied"] == {"identity": "member-a", "status": 403}, "delivery or denial evidence")


def check_scenarios(data):
    """Validate synthetic references only. No desktop credit for seed metadata."""
    require(isinstance(data, dict) and set(data) == {"X6", "midnight"}, "scenario keys")
    x6, ledger = data["X6"], data["midnight"]
    require(set(x6) == {"signature", "version"} and set(ledger) == {"dates", "payments", "trials", "approved"},
            "scenario fields")
    ids = [x6["signature"], x6["version"], ledger["approved"]]
    require(isinstance(ledger["dates"], list) and len(ledger["dates"]) == 3, "missing dates")
    day = date.fromisoformat(ledger["dates"][0])
    require(ledger["dates"] == [(day + timedelta(days=i)).isoformat() for i in range(3)], "Taipei dates")
    before, after = (day.isoformat() + t for t in ("T15:59:59Z", "T16:00:00Z"))
    for item, at in zip(ledger["payments"], (before, after, after), strict=True):
        require(set(item) == {"id", "at"} and item["at"] == at, "payment instant")
        ids.append(item["id"])
    cutoffs = (before, after, ledger["dates"][1] + "T00:00:00Z")
    for trial, cutoff, count, total in zip(ledger["trials"], cutoffs, (1, 2, 3),
                                           ("1142.86", "35428.57", "104000"), strict=True):
        require(trial == dict(id=trial["id"], cutoff=cutoff, count=count, total=total)
                and type(trial["count"]) is int, "M14 cutoff trial")
        ids.append(trial["id"])
    require(len(set(ids)) == len(ids) and all(str(UUID(key)) == key for key in ids), "scenario references")


def inspect(folder, receipt_sha256, tool_sha):
    """Verify a closed set of files against the digest supplied out of band."""
    def read(name):
        path = folder / name
        require(not path.is_symlink() and not path.is_junction() and path.is_file(), f"missing/link: {name}")
        return path.read_bytes()

    raw = read("receipt.json")
    require(digest(raw) == receipt_sha256, "receipt digest mismatch")
    run = decode(raw)
    matrix_hash, cases = matrix()
    require(set(run) == {"schema", "product_sha", "target", "tool_sha", "matrix_sha256", "started_utc", "ended_utc",
                         "system", "windows", "node", "python", "edge", "mode", "commands", "outcome", "stage",
                         "origin", "coverage", "browser_sha256", "visual_review_required", "acceptance"},
            "unexpected receipt fields")
    require(run["schema"] == "UX4-UAT-Edge/1" and run["target"] == run["product_sha"] == TARGET,
            "wrong product revision")
    require(re.fullmatch("[0-9a-f]{40}", tool_sha) and tool_sha != TARGET and run["tool_sha"] == tool_sha
            and run["matrix_sha256"] == matrix_hash, "wrong tool or matrix")
    require(run["outcome"] == "smoke_only" and run["stage"] == "closed"
            and run["visual_review_required"] is True and run["acceptance"] == "pending", "incomplete run")
    require(run["system"] == "Windows" and re.fullmatch(r"[1-9]\d*\.\d+\.\d+(\.\d+)?", run["windows"])
            and re.fullmatch(r"[1-9]\d*\.\d+\.\d+\.\d+", run["edge"])
            and re.fullmatch(r"3\.12\.\d+", run["python"]) and re.fullmatch(r"v\d+\.\d+\.\d+", run["node"]),
            "platform or browser evidence")
    require(tuple(map(int, run["node"][1:].split("."))) >= (22, 12, 0), "unsupported Node version")
    start, end = (datetime.fromisoformat(run[k]) for k in ("started_utc", "ended_utc"))
    require(start.utcoffset() == end.utcoffset() == timedelta(0) and start < end, "run times")
    commands = run["commands"]
    require(set(commands) == set(COMMANDS) and all(type(commands[k]) is int and commands[k] == 0 for k in COMMANDS),
            "missing, interrupted or failed command")
    data = read("browser.json")
    require(digest(data) == run["browser_sha256"], "browser digest mismatch")
    evidence = decode(data)
    if run["mode"] == "manual":
        check_scenarios(evidence.pop("scenarios", None))
    require(set(evidence) == {"origin", "edge", "platform", "channel", "viewport", "ready", "outcome",
                              "checks", "manual", "images"} and evidence["platform"] == "win32"
            and evidence["channel"] == "msedge" and evidence["edge"] == run["edge"]
            and evidence["origin"] == loopback(run["origin"]) and evidence["viewport"] == [1440, 900]
            and evidence["ready"] == {"environment": "test", "provider_mode": "synthetic", "loaded_modules": 14}
            and evidence["outcome"] == "finished", "browser incomplete or wrong environment")
    check_smoke(evidence["checks"])
    manual = evidence["manual"]
    require(isinstance(manual, list) and run["mode"] in ("smoke", "manual")
            and (run["mode"] == "manual" or not manual), "invalid manual evidence")
    expected = results(cases, evidence)
    require(run["coverage"] == expected and not {"failed", "skipped"}.intersection(expected.values()),
            "coverage mismatch, failure or skip")
    images = {key + ".png" for key in SMOKE}
    for i, item in enumerate(manual, 1):
        require(set(item) == {"id", "state", "pageY", "tableXY", "focus", "focusVisible"}
                and type(item["focusVisible"]) is bool
                and type(item["pageY"]) is int and item["pageY"] >= 0
                and (item["tableXY"] is None or (isinstance(item["tableXY"], list) and len(item["tableXY"]) == 2
                     and all(type(n) is int for n in item["tableXY"])))
                and re.fullmatch("[A-Z0-9-]{1,32}", item["focus"]), "manual measurement")
        images.add(f"manual-{i}.png")
    require(set(evidence["images"]) == images and {p.name for p in folder.iterdir()} ==
            images | {"receipt.json", "browser.json"}, "unexpected or missing evidence")
    for name in images:
        png = read(name)
        require(digest(png) == evidence["images"][name] and len(png) > 100
                and png.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\x05\xa0\0\0\x03\x84")
                and png.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"), f"image mismatch: {name}")
    return {"smoke_checks": len(SMOKE), "manual_captures": len(manual), "not_run": list(expected.values()).count("not_run"),
            "visual_review_required": True, "acceptance": "pending"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--sha256", required=True, help="trusted receipt.json digest from capture console")
    args = parser.parse_args()
    try:
        print(json.dumps(inspect(args.folder, args.sha256, tool_revision())))
        return 0
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        print("Rejected. Keep original evidence. UX4-UAT pending.", str(exc) if type(exc) is ValueError else type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
