"""Offline PR #117 provenance and Windows F20 evidence checks."""
import argparse
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOOL_FILES = ("run_windows.py", "browser.mjs", "inspect_receipt.py", "test_runner.py", "README.md")
SCHEMA = "UX4-F20-FOCUS-DEV/3"
PRODUCT = {
    "pr": 117,
    "merge": "023a7f0279880436335ec121d4e6e81297397553",
    "candidate": "40673a961a5fb30d9df5776b551086196196a374",
    "parent": "d44e65115c1b8bce95a7e29d28cd7534896c75b9",
    "base": "35c14c1d2a38e59d2cd08e549b6ef04e1e72f00d",
    "tree": "e3d5c72ffaf12fcceffd01af451ec094bb707750",
    "candidate_tree": "d314e1eaadb8fa663bc4e2464708574986328006",
}
CHANGES = ["apps/admin/src/features/recovery/RecoveryWorkbench.tsx",
           "apps/admin/tests/recovery-return-focus.mjs"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def git(repo, *args):
    # No replacement commits or implicit fetches from partial clones.
    result = subprocess.run(["git", "--no-replace-objects", *args], cwd=repo,
                            env=dict(os.environ, GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1"),
                            capture_output=True, timeout=90)
    require(result.returncode == 0, f"missing or invalid local Git history ({args[0]})")
    return result.stdout.decode("utf-8").strip()


def verify_binding(repo=ROOT, product=PRODUCT):
    require(product == PRODUCT, "wrong PR, commit, tree or parent")
    merge, candidate, parent, base = (product[k] for k in ("merge", "candidate", "parent", "base"))
    for sha in (merge, candidate, parent, base):
        require(git(repo, "cat-file", "-t", sha) == "commit", f"missing commit {sha}")
    history = git(repo, "rev-list", "--first-parent", "refs/remotes/origin/dev").splitlines()
    require(merge in history and candidate not in history, "wrong dev history")
    require(git(repo, "show", "-s", "--format=%P", merge) == parent and
            git(repo, "show", "-s", "--format=%s", merge).endswith(" (#117)") and
            git(repo, "merge-base", candidate, parent) == base, "wrong squash ancestry")
    for sha, tree in ((merge, product["tree"]), (candidate, product["candidate_tree"])):
        require(git(repo, "rev-parse", sha + "^{tree}") == tree, "wrong tree")
    # #116 landed between the branch point and the squash. Compare the entire
    # delta (including old/new blob IDs and modes), not a hand-picked subset.
    diff = ("diff", "--no-ext-diff", "--no-renames", "--raw", "--no-abbrev")
    delta = git(repo, *diff, parent, merge)
    require(delta == git(repo, *diff, base, candidate) and
            [line.split("\t")[-1] for line in delta.splitlines()] == CHANGES, "wrong #117 delta")
    for path in CHANGES:
        for sha in (candidate, merge):
            require(git(repo, "cat-file", "-t", f"{sha}:{path}") == "blob", "missing product blob")
    return dict(product)


def tool_revision():
    sha = git(ROOT, "rev-parse", "HEAD")
    for name in TOOL_FILES:
        path = HERE / name
        require(not path.is_symlink() and git(ROOT, "hash-object", "--no-filters", str(path)) ==
                git(ROOT, "rev-parse", f"{sha}:{path.relative_to(ROOT).as_posix()}"),
                f"uncommitted tool: {name}")
    return sha


ACTIONS = ("vanish", "move", "lookup", "handoff")
IMAGES = {"queue", "move-again", "original-open", "original-close", "second-open", "second-close", "scroll-open", "scroll-close"}
IMAGES.update(f"{name}-{stage}" for name in ACTIONS for stage in ("shift", "ready"))
PAYLOAD = {"browser.json", "events.jsonl", "seed.json", "provider.json"} | {f"{s}.png" for s in IMAGES}
STEPS = ("node", "npm", "venv", "packages", "admin", "build", "browser", "fixture")
WIDTHS = [1440, 800, 480, 390, 360, 320]
# Receipt field inner_scroll. Missing evidence is never a pass for the dual scroll.
INNER_OBSERVED = "observed"
INNER_MISSING = "evidence_missing"


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON fields")
    return obj


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def pair(values):
    return isinstance(values, list) and len(values) == 2 and all(
        type(n) in (int, float) and math.isfinite(n) and n >= 0 for n in values)


def row_id(uid):
    return "recovery-delivery-" + uid


def require_focus(state, kind, tag, expected_id=""):
    focus = state["focus"]
    x, y, w, h = focus["rect"]
    width, height = state["viewport"]
    require((focus["kind"], focus["tag"], focus["id"]) == (kind, tag, expected_id)
            and focus["visible"] is True and focus["ring"] is True
            and w > 0 and h > 0 and 0 <= x <= width - w and 0 <= y <= height - h,
            f"lost, hidden or wrong keyboard focus: {state['event']}")


def check_image(output, state):
    import struct
    import zlib

    name = state["event"] + ".png"
    data = (output / name).read_bytes()
    require(data.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") and
            data[16:24] == struct.pack(">II", *state["viewport"]), f"invalid image: {name}")
    offset = 8
    chunks = []
    while offset < len(data):
        length = int.from_bytes(data[offset:offset + 4])
        end = offset + 8 + length
        require(end + 4 <= len(data) and zlib.crc32(data[offset + 4:end]) == int.from_bytes(data[end:end + 4]),
                f"corrupt image: {name}")
        chunks.append(data[offset + 4:offset + 8])
        offset = end + 4
    require(b"IDAT" in chunks and chunks[-1] == b"IEND", f"incomplete image: {name}")


def events_by_name(output, report):
    events = [json.loads(line, object_pairs_hook=unique)
              for line in (output / "events.jsonl").read_text("utf-8").splitlines()]
    layouts = [e for e in events if e["event"] == "layout"]
    require(0 < len(layouts) <= len(WIDTHS) and
            [e["width"] for e in layouts] == WIDTHS[:len(layouts)] and
            all(pair(e["extent"]) for e in layouts) and
            not any(any(e["extent"]) for e in layouts[:-1]), "invalid layout probes")
    require(any(layouts[-1]["extent"]) or len(layouts) == len(WIDTHS), "unmeasured widths without overflow")
    expected = ["queue"]
    for name in ACTIONS:
        if name == "lookup":
            expected.append("original-open")
        if name == "handoff":
            expected.extend(["original-detail", "original-close", "second-open"])
        expected.extend(f"{name}-{step}" for step in ("enter", "shift", "post", "loading"))
        if name == "move":
            expected.append("move-again")
        expected.append(name + "-ready")
    expected.extend(["second-detail", "second-close", *(["layout"] * len(layouts)), "scroll-open", "scroll-detail", "scroll-close"])
    require([e["event"] for e in events] == expected, "incomplete or reordered events")
    start = datetime.fromisoformat(report["started"]).timestamp()
    finish = datetime.fromisoformat(report["ended"]).timestamp() if "ended" in report else math.inf
    last = -1
    for e in events:
        name = e["event"]
        require(math.isfinite(e["ms"]) and e["ms"] > last and e["utc"].endswith("Z")
                and start - 0.001 <= datetime.fromisoformat(e["utc"]).timestamp() <= finish + 0.001, "invalid event time")
        last = e["ms"]
        if name == "layout" or name.endswith("-post"):
            continue
        width = layouts[-1]["width"] if name.startswith("scroll-") else 1440
        require(e["viewport"] == [width, 900] and e["filters"] == ["delivery", "unknown"]
                and e["query"] == "" and pair(e["outer"]), f"wrong filters or viewport: {name}")
        if name in IMAGES:
            check_image(output, e)
    return {e["event"]: e for e in events}


def verify_actions(seed, browser, audit, events):
    ids = seed["ids"]
    target, recoverable, move = seed["target"], seed["recoverable"], seed["move"]
    require(len(set(ids)) == len(ids) == seed["sends"] == 13 and ids[-3:] == [move, target, recoverable]
            and all(re.fullmatch(r"[0-9a-f-]{36}", uid) for uid in ids)
            and seed["lookups"] >= 1 and events["queue"]["rows"] == ids, "invalid synthetic cohort")
    setup = seed["setup"]
    require(setup["id"] == recoverable and setup["action"] == "query_original" and setup["status"] == 200
            and setup["correlation"], "wrong setup lookup")
    require(audit["ids"] == ids[:-1] and audit["sends"] == seed["sends"] and audit["failures"] == 0
            and audit["lookups"] == [recoverable, move, target], "resend, extra lookup or changed queue")
    posted = browser["posted"]
    require(len(posted) == 4 and len({p["keyHash"] for p in posted}) == 4
            and all(re.fullmatch("[0-9a-f]{64}", p["keyHash"]) for p in posted), "wrong POST count or keys")
    correlations = {setup["correlation"]}
    previous = {}
    for index, name in enumerate(ACTIONS):
        uid = [recoverable, move, target, target][index]
        handoff = name == "handoff"
        action = "handoff" if handoff else "query_original"
        version = 2 if name in ("vanish", "handoff") else 1
        expected = dict(id=uid, action=action, etag=f'"{version}"', keyHash=posted[index]["keyHash"])
        if handoff:
            expected.update(reason="provider_confirmation_required")
        require(posted[index] == expected, f"wrong POST: {name}")
        enter, shift, post, loading, ready = (events[f"{name}-{stage}"]
                                              for stage in ("enter", "shift", "post", "loading", "ready"))
        before = ids if name == "vanish" else ids[:-1]
        require(all(e["detail"] == uid and e["selected"] == row_id(uid) and e["rows"] == before
                    for e in (enter, shift)) and enter["focus"]["kind"] == action, f"wrong trigger: {name}")
        key, tab = shift["keydowns"]
        require(key["key"] == "Enter" and key["shift"] is False and key["from"] == enter["focus"]["id"]
                and key["tag"] == "BUTTON" and tab["key"] == "Tab" and tab["shift"] is True
                and tab["tag"] == "BUTTON" and key["trusted"] is tab["trusted"] is True
                and 0 <= key["ms"] <= tab["ms"], "wrong keyboard sequence")
        active = shift["focus"]["id"]
        require(active in [row_id(i) for i in before], "Shift+Tab missed queue")
        require_focus(shift, "row", "BUTTON", active)
        require(post["status"] == 200 and post["id"] == uid and post["replayed"] == "false"
                and ready["listStatus"] == ready["detailStatus"] == 200, f"wrong response: {name}")
        require(loading["rows"] == [] and loading["focus"]["kind"] == "loading", "queue not held")
        require(ready["rows"] == ids[:-1] and ready["detail"] == uid and ready["id"] == uid and
                ready["version"] == version + 1 and ready["displayed"] is True, f"wrong refreshed detail: {name}")
        if name == "vanish":
            require(active == row_id(recoverable) and ready["selected"] is None, "wrong vanished row")
            require_focus(ready, "heading", "H2")
        else:
            require(ready["selected"] == row_id(uid), "selection lost")
            if name == "move":
                moved = events["move-again"]
                require(moved["rows"] == [] and moved["inner"] is None, "move outside loading")
                require_focus(moved, "search", "INPUT")
                require_focus(ready, "search", "INPUT")
            else:
                require_focus(ready, "row", "BUTTON", active)
        state = "succeeded" if name == "vanish" else "unknown"
        timeline = ready["timeline"]
        trace = timeline[-1][1]
        prefix = [["query_original", setup["correlation"]]] if name == "vanish" else previous.get(uid, [])
        require(trace and trace not in correlations and timeline == prefix + [[action, trace]], "wrong timeline")
        correlations.add(trace)
        previous[uid] = timeline
        require(ready["state"] == ready["observation"] == state and
                ready["lookup"] == (events["lookup-ready"]["lookup"] if handoff else trace) and
                ready["role"] == ("delivery_operator" if handoff else None), "wrong observation or role")
        if name != "lookup":
            case = {"id": uid, "state": state, "role": ready["role"], "timeline": timeline, "lookup": ready["lookup"]}
            require(case == audit["cases"][["recoverable", "move", "target", "target"][index]], "audit mismatch")


def verify_returns(seed, events):
    """Return the inner scroll status, derived only from the measured events."""
    uid = seed["target"]
    # events_by_name keeps the last probe. It is zero only if all six widths are.
    extent = events["layout"]["extent"]
    status = INNER_OBSERVED if any(extent) else INNER_MISSING
    if status == INNER_MISSING:
        require(all(e["inner"] == e["extent"] == [0, 0] for e in events.values() if e.get("rows")),
                "inner scroll contradicts the layout probes")
    for prefix in ("original", "second", "scroll"):
        before, detail, after = (events[prefix + "-" + stage] for stage in ("open", "detail", "close"))
        require(detail["detail"] == uid and detail["selected"] == row_id(uid)
                and detail["focus"]["kind"] == "back", "wrong detail before closing")
        for e in (before, detail, after):
            require(e["rows"] == seed["ids"][:-1], "wrong queue on return")
            if e is not detail:
                require_focus(e, "row", "BUTTON", row_id(uid))
                require(e["selected"] is None and e["detail"] is None, "stale detail")
            require(pair(e["inner"]) and pair(e["extent"]) and e["outer"][1] > 0, "missing scroll evidence")
            if prefix == "scroll" and status == INNER_OBSERVED:
                require(any(e["inner"]) and e["extent"] == extent and
                        all(n <= limit for n, limit in zip(e["inner"], e["extent"])), "no real inner scroll")
        for key in ("inner", "outer"):
            require(all(abs(x - y) <= 1 for x, y in zip(before[key], after[key])), f"{key} scroll not restored")
    return status


def verify_capture(output, report):
    inventory = {p.name for p in output.iterdir()} - {"receipt.json", "manifest.sha256"}
    require(inventory == PAYLOAD, "unexpected or missing capture files")
    env = report["environment"]
    browser = read(output / "browser.json")
    require(report["blobs"] == 1192 and report["exits"] == dict.fromkeys(STEPS, 0)
            and env["system"] == "Windows" and env["os_version"] and re.fullmatch(r"3\.12\.\d+", env["python"])
            and re.fullmatch(r"v\d+\.\d+\.\d+", env["node"]) and
            tuple(map(int, env["node"][1:].split("."))) >= (22, 12, 0)
            and re.fullmatch(r"\d+\.\d+\.\d+", env["npm"]), "wrong environment or commands")
    origin = re.fullmatch(r"http://127\.0\.0\.1:([1-9]\d{3,4})", browser["origin"])
    require(origin and 1024 <= int(origin[1]) <= 65535 and browser["platform"] == "win32"
            and browser["node"] == env["node"] and browser["channel"] == "msedge" and browser["headed"] is True
            and browser["playwright"] == "1.59.1" and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", browser["edge"]),
            "wrong browser")
    events = events_by_name(output, report)
    seed = read(output / "seed.json")
    verify_actions(seed, browser, read(output / "provider.json"), events)
    return verify_returns(seed, events)


def inspect(output, receipt_sha):
    require(output.is_dir() and not output.is_symlink() and not output.is_junction(), "invalid evidence directory")
    paths = list(output.iterdir())
    require(all(p.is_file() and not p.is_symlink() and not p.is_junction() for p in paths), "invalid file")
    raw = (output / "receipt.json").read_bytes()
    require(digest(raw) == receipt_sha, "independent receipt digest mismatch")
    report = json.loads(raw, object_pairs_hook=unique)
    require(report["schema"] == SCHEMA and report["acceptance"] == "pending" and
            report["outcome"] == "smoke_only" and report["windows_executed"] is True and
            report["stage"] == "closed", "not a completed Windows capture")
    require(report["tool_sha"] == tool_revision(), "inspect at the approved tool commit")
    verify_binding(product=report["product"])
    require(datetime.fromisoformat(report["started"]) < datetime.fromisoformat(report["ended"]), "invalid dates")
    require({p.name for p in paths} == PAYLOAD | {"receipt.json", "manifest.sha256"}, "wrong evidence inventory")
    manifest = (output / "manifest.sha256").read_bytes()
    require(digest(manifest) == report["manifest_sha256"], "manifest digest mismatch")
    expected = "".join(f"{digest((output / name).read_bytes())}  {name}\n" for name in sorted(PAYLOAD))
    require(manifest == expected.encode(), "evidence digest mismatch")
    require(report.get("inner_scroll") == verify_capture(output, report), "inner scroll label does not match events")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--sha256", required=True, help="receipt SHA-256 from the independent run log")
    args = parser.parse_args(argv)
    try:
        report = inspect(args.directory, args.sha256)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError,
            subprocess.SubprocessError) as exc:
        print("REJECTED", exc, file=sys.stderr)
        return 1
    print(f"PR #117 smoke_only, inner_scroll={report['inner_scroll']}, visual review required, acceptance=pending",
          report["tool_sha"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
