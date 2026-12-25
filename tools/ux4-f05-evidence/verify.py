"""Version and evidence checks for UX4-UAT-F05-ENCODING, PR #119 only. Never an acceptance decision."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import zlib

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOOLS = (".github/workflows/ux4-f05-evidence-windows.yml", "tools/ux4-f05-evidence/README.md",
         "tools/ux4-f05-evidence/capture.mjs", "tools/ux4-f05-evidence/test_verify.py",
         "tools/ux4-f05-evidence/verify.py")
PRODUCT = {
    "pr": 119,
    "candidate": "505111d05c5473ad18bb19228a902c55c797fdc2",
    "merge": "7f55abe49da7a4e7d9dd9e32e6c6b44ddb27e4d9",
    "parent": "07b2ba8bffa8e5efe04810bde2725233ae4b5d59",
    "tree": "811a47c68a4b94442afff2050e59da3ee315c6ce",
}
PR_REF = "refs/remotes/origin/pr/119"
NODE = "24.15.0"
JSDOM = "26.1.0"
VIEW = [1440, 900]
READY = dict(status="ready", environment="test", provider_mode="synthetic", loaded_modules=14)

FIELD_ERROR = "無法讀取編修文件。請將檔案另存為 UTF-8 純文字後重新選擇。"
UNCHANGED = "文件與訊號未改變。"
CREATED = "已建立新版草案，可由另一位人員覆核。"
CONTENT = "## 結論\r\n| 配置 | 5% |\r\n估值 120，風險中等。\r\n".encode()
INPUTS = {
    "input-baseline.md": CONTENT,
    "input-invalid.md": b"\xc3\x28",
    "input-valid.md": CONTENT,
    "input-revision.md": "## 結論\r\n| 配置 | 8% |\r\n估值 145，補入流動性風險與證據。\r\n".encode(),
}
SUMMARY = ("建立第一版", "補入流動性風險")
SIGNAL = ("合成訊號：第一版草案", "合成訊號：第二版草案，待覆核")

# Step: POST responses since the previous step, trusted form submissions,
# chosen file, summary, signal.
STEPS = {
    "open": ([], 0, None, "", ""),
    "baseline": ([201], 1, None, "", SIGNAL[0]),
    "selected": ([], 0, "input-invalid.md", SUMMARY[1], SIGNAL[1]),
    "invalid": ([], 1, "input-invalid.md", SUMMARY[1], SIGNAL[1]),
    "replaced": ([], 0, "input-valid.md", SUMMARY[1], SIGNAL[1]),
    "unchanged": ([409], 1, "input-valid.md", SUMMARY[1], SIGNAL[0]),
    "edited": ([], 0, "input-revision.md", SUMMARY[1], SIGNAL[1]),
    "revision": ([201], 1, None, "", SIGNAL[1]),
    "previous": ([], 0, None, None, None),
    "current": ([], 0, None, "", SIGNAL[1]),
}
LEGEND = {"open": "第一版研究", "revision": "基於 v2", "current": "基於 v2"}
COMMANDS = {
    "binding": ["python", "verify.py", "bind"],
    "node-version": ["node", "--version"],
    "npm-version": ["npm", "--version"],
    "install": ["npm", "install", "--no-save", "--no-package-lock", "jsdom@" + JSDOM],
    "regression": ["node", "--test", "tests/research-revision-validation.mjs"],
    "build": ["npm", "run", "build"],
    "venv": None, "python-version": None, "dependencies": None, "packages": None, "fixture": None,
    "binding-after": ["python", "verify.py", "bind"],
}
FILES = {"events.json", "installed.json", "server-access.log", "download-v1.md", "download-v2.md", *INPUTS,
         *(f"{step}.png" for step in STEPS), *(f"log-{stage}.txt" for stage in COMMANDS)}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate JSON key")
        return obj

    return json.loads(raw, object_pairs_hook=unique)


def git(repo, *args):
    result = subprocess.run(["git", "--no-replace-objects", *args], cwd=repo, timeout=120, capture_output=True)
    require(result.returncode == 0, f"git {args[0]} failed")
    return result.stdout.decode("utf-8").strip()


def check_history(repo, pins, pr_ref=PR_REF):
    """Pins come from this tool, never from the receipt or the command line."""
    candidate, merge, parent = pins["candidate"], pins["merge"], pins["parent"]
    require(git(repo, "rev-parse", pr_ref) == candidate, "candidate is not the pull request head")
    history = git(repo, "rev-list", "--first-parent", "refs/remotes/origin/dev").splitlines()
    require(merge in history and candidate not in history, "merge is not on dev")
    require(git(repo, "show", "-s", "--format=%P", merge) == parent, "wrong squash parent")
    require(git(repo, "show", "-s", "--format=%s", merge).endswith(f" (#{pins['pr']})"), "wrong pull request")
    require(git(repo, "rev-parse", merge + "^{tree}") == pins["tree"], "wrong merge tree")
    require(git(repo, "merge-tree", "--write-tree", parent, candidate) == pins["tree"],
            "candidate does not merge to the product tree")


def bind(tool_sha, product=None):
    require(git(ROOT, "rev-parse", "HEAD") == tool_sha, "wrong tool revision")
    require(not git(ROOT, "status", "--porcelain", "--", *TOOLS), "tool files differ from HEAD")
    check_history(ROOT, PRODUCT)
    if product is not None:
        require(git(product, "rev-parse", "HEAD") == PRODUCT["merge"], "wrong product revision")
        require(git(product, "rev-parse", "HEAD^{tree}") == PRODUCT["tree"], "wrong product tree")
        require(not git(product, "status", "--porcelain"), "product checkout is not clean")
    return PRODUCT


def check_png(raw):
    """Decode enough of the image to reject missing, truncated, resized or blank screenshots."""
    require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "not a PNG")
    offset, pixels, stride = 8, bytearray(), None
    while offset < len(raw):
        size, kind = struct.unpack(">I4s", raw[offset:offset + 8])
        end = offset + 8 + size
        require(end + 4 <= len(raw) and zlib.crc32(raw[offset + 4:end]) == int.from_bytes(raw[end:end + 4]),
                "damaged PNG")
        block = raw[offset + 8:end]
        if kind == b"IHDR":
            width, height, depth, color, *_ = struct.unpack(">IIBBBBB", block)
            require([width, height] == VIEW and depth == 8 and color in (2, 6), "wrong screenshot size or format")
            stride = 1 + width * (3 if color == 2 else 4)
        elif kind == b"IDAT":
            pixels += block
        elif kind == b"IEND":
            require(stride is not None and end + 4 == len(raw), "incomplete PNG")
            decoded = zlib.decompress(bytes(pixels))
            require(len(decoded) == stride * VIEW[1], "incomplete PNG")
            require(len({decoded[i:i + stride] for i in range(0, len(decoded), stride)}) > 20, "blank screenshot")
            return
        offset = end + 4
    raise ValueError("truncated PNG")


def check_commands(report, folder):
    rows = report["commands"]
    require([row["stage"] for row in rows] == list(COMMANDS), "missing, extra or reordered command")
    logs = {}
    for row in rows:
        stage = row["stage"]
        require(type(row["exit"]) is int and row["exit"] == 0, f"{stage} did not exit 0")
        require(COMMANDS[stage] is None or row["argv"] == COMMANDS[stage], f"wrong command: {stage}")
        require(stage == "fixture" or "PATH" in {key.upper() for key in row["env"]}
                and "NODE_OPTIONS" not in {key.upper() for key in row["env"]}, f"wrong environment: {stage}")
        require(row["log"] == f"log-{stage}.txt", f"wrong log: {stage}")
        logs[stage] = (folder / row["log"]).read_bytes().decode("utf-8", "replace")
    require(logs["node-version"].strip() == "v" + NODE and report["node"] == NODE, "wrong Node version")
    require(logs["npm-version"].strip() == report["npm"], "wrong npm version")
    require(logs["python-version"].strip() == report["python"] and report["python"].startswith("3.12."),
            "wrong Python version")
    for stage in ("binding", "binding-after"):
        require(decode(logs[stage]) == dict(tool=report["tool_sha"], product=PRODUCT), f"wrong {stage}")
    installed = decode((folder / "installed.json").read_bytes())["packages"]
    require(installed["node_modules/jsdom"]["version"] == JSDOM, "wrong jsdom version")
    require(installed["node_modules/playwright"]["version"] == report["playwright"], "wrong Playwright version")
    # Node prints "# tests 1" or "ℹ tests 1", depending on the reporter.
    counts = dict(re.findall(r"^\S+ (tests|pass|fail|cancelled|skipped|todo) (\d+)\r?$", logs["regression"], re.M))
    require(counts == dict(tests="1", **{"pass": "1"}, fail="0", cancelled="0", skipped="0", todo="0"),
            "the regression did not run exactly one passing case")
    require(re.search(r"built in ", logs["build"]), "missing build result")


def check_requests(events, server_log):
    """Return the POST rows after comparing the browser's record with the server's."""
    http = events["http"]
    require(http and [row["seq"] for row in http] == list(range(1, len(http) + 1)), "wrong request sequence")
    require(all(a["ms"] <= b["ms"] for a, b in zip(http, http[1:])), "wrong request order")
    require({row["method"] for row in http} <= {"GET", "POST"}, "unexpected method")
    served = [decode(line) for line in server_log.decode("utf-8").splitlines()]
    case = "/api/v1/review-cases/" + events["review_case"]

    def key(row):
        return [row["method"], row["path"], row["status"]]

    posts = [row for row in http if row["method"] == "POST"]
    require([key(row) for row in posts] == [row for row in served if row[0] != "GET"],
            "browser and server disagree on POST requests")
    artifacts = case + "/research-artifacts/"
    require([key(row) for row in http if row["path"].startswith(artifacts)] ==
            [row for row in served if row[1].startswith(artifacts)], "browser and server disagree on downloads")
    require(all(row["path"] == case + "/research-versions" and row["actor"] == "analyst" for row in posts),
            "unexpected POST target or actor")
    require(len({row["keyHash"] for row in posts}) == len(posts), "reused idempotency key")
    # The page may read once without an identity while its identity list loads.
    loaded = events["steps"][0]["requests"]
    for row in http:
        if row["path"].startswith(case + "/research-") and (row["method"] != "GET" or row["seq"] > loaded):
            require(row.get("failure") is None and row["actor"] == "analyst", "failed or anonymous research request")
    return posts


def in_view(rect):
    x, y, width, height = rect["box"]
    return rect["visible"] and width > 0 and height > 0 and x >= 0 and y >= 0 \
        and x + width <= VIEW[0] and y + height <= VIEW[1]


def check_steps(events):
    steps = {row["step"]: row for row in events["steps"]}
    require(len(events["steps"]) == len(steps) and list(steps) == list(STEPS), "missing, extra or reordered step")
    http, seen, last = events["http"], 0, -1
    for name, (statuses, submits, file, summary, signal) in STEPS.items():
        row = steps[name]
        require(row["image"] == name + ".png" and row["ms"] > last and row["requests"] >= seen, f"wrong step: {name}")
        # Requests in this step come from the event log, not from a stored count.
        during = [r for r in http if seen < r["seq"] <= row["requests"]]
        require([r["seq"] for r in http if last < r["ms"] <= row["ms"]] == [r["seq"] for r in during],
                f"request times do not match step: {name}")
        actual = [r["status"] for r in during if r["method"] == "POST"]
        require(actual == statuses, f"wrong POST requests at {name}: {actual}")
        seen, last = row["requests"], row["ms"]
        require(row["foreground"] is True and row["viewport"] == VIEW and row["actor"] == "analyst"
                and row["hash"] == "#/reviews/" + events["review_case"], f"wrong page at {name}")
        trace = row["trace"]
        require([trusted for kind, _, trusted in trace if kind == "submit"] == [True] * submits,
                f"wrong form submissions at {name}")
        form = row["form"]
        require((form is None) == (summary is None), f"wrong upload form at {name}")
        if form:
            require(form["disabled"] is False and form["legend"] == LEGEND.get(name, "基於 v1"), f"wrong base at {name}")
            require((form["summary"], form["signal"]) == (summary, signal), f"text was not kept at {name}")
            require((form["files"], form["file"], form["hex"]) ==
                    ((1, file, INPUTS[file].hex()) if file else (0, None, None)), f"wrong selected file at {name}")
        # The product keeps the 409 message until the next submission. See README.
        if name in ("invalid", "unchanged", "edited"):
            alert, = row["alerts"]
            require(in_view(alert["rect"]), f"hidden message at {name}")
            require(alert["field"] is (name == "invalid"), f"message in the wrong place at {name}")
        else:
            require(row["alerts"] == [], f"unexpected message at {name}")
        if name == "invalid":
            require(alert["text"] == FIELD_ERROR, "wrong field message")
            require(form["invalid"] == "true" and alert["id"] and alert["resolved"]
                    and form["described"] == alert["id"], "wrong ARIA relation")
        elif form:
            require(form["invalid"] is None and form["described"] is None, f"stale field error at {name}")
    require(seen == len(http), "requests after the last step")
    return steps


def check_versions(events, posts, steps, folder):
    case = events["review_case"]
    bodies = [decode(row["body"]) for row in posts]
    results = [decode(row["response"]) for row in posts]
    for body, file, summary, signal in zip(bodies, ("input-baseline.md", "input-valid.md", "input-revision.md"),
                                           (SUMMARY[0], SUMMARY[1], SUMMARY[1]), (SIGNAL[0], SIGNAL[0], SIGNAL[1]),
                                           strict=True):
        require(body["filename"] == file and body["content"].encode() == INPUTS[file]
                and (body["change_summary"], body["signal_text"]) == (summary, signal), f"wrong upload body: {file}")
    first, refused, revised = results
    require(refused["code"] == "RESEARCH_UNCHANGED" and refused["detail"] == UNCHANGED, "wrong refusal")
    for step in ("unchanged", "edited"):
        require(steps[step]["alerts"][0]["text"] == f"{UNCHANGED} · {refused['correlation_id']}",
                f"the page does not show the refusal at {step}")
    require(all(row["ifMatch"] == posts[0]["etag"] for row in posts[1:]) and posts[2]["etag"] != posts[0]["etag"],
            "wrong revision precondition")

    v1, = first["versions"]
    v2, kept = revised["versions"]
    require("base_version_id" not in bodies[0] and bodies[1]["base_version_id"] == bodies[2]["base_version_id"] == v1["id"],
            "wrong base version")
    require([v1["version_number"], v2["version_number"]] == [1, 2] and v1["id"] != v2["id"], "no new version")
    reads = [decode(row["response"]) for row in events["http"] if row["method"] == "GET"
             and row["path"].split("?")[0] == f"/api/v1/review-cases/{case}/research-workbench" and row["status"] == 200]
    require(reads and all(row["review_case_id"] == case for row in (first, revised, *reads)), "wrong review case")
    # The complete first version, including state and digests, must be identical in every later read.
    later = [version for read in (revised, *reads) for version in read["versions"] if version["id"] == v1["id"]]
    require(kept == v1 and len(later) > 2 and all(version == v1 for version in later), "the previous version changed")
    require(first["report"]["current_version_id"] == v1["id"] and revised["report"]["current_version_id"] == v2["id"],
            "wrong current version")

    for step, version in (("baseline", v1), ("unchanged", v1), ("revision", v2), ("previous", v1), ("current", v2)):
        row = steps[step]
        require(row["selected"] == version["id"], f"wrong version shown at {step}")
        source = "input-baseline.md" if version is v1 else "input-revision.md"
        require(row["preview"] == INPUTS[source].decode(), f"wrong preview at {step}")
    for step, version in (("previous", v1), ("current", v2)):
        require(steps[step]["digest"] == version["report_content_sha256"], f"wrong digest shown at {step}")
    for step in ("revision", "previous", "current"):
        require([value for value, _ in steps[step]["options"]] == [v2["id"], v1["id"]], f"missing version at {step}")
    require(CREATED in steps["revision"]["notices"], "missing confirmation")

    require([(row["version"], row["file"]) for row in events["downloads"]] ==
            [(v1["id"], "download-v1.md"), (v2["id"], "download-v2.md")], "wrong downloads")
    transfers = [row for row in events["http"] if "/research-artifacts/" in row["path"]]
    require(len(transfers) == 2, "wrong number of downloads")
    for version, name, transfer, source in zip((v1, v2), ("download-v1.md", "download-v2.md"), transfers,
                                               ("input-baseline.md", "input-revision.md")):
        saved = digest((folder / name).read_bytes())
        require(transfer["status"] == 200 and transfer["path"].endswith("/" + version["artifact"]["id"]), "wrong download")
        require(saved == version["artifact"]["sha256"] == version["report_content_sha256"] == transfer["sha256"]
                == digest(INPUTS[source]), f"{name} does not match the recorded digest")
    return [v1["id"], v2["id"]]


def check(folder, checksum, tool_sha, run_id, attempt):
    folder = Path(folder)
    require(folder.is_dir(), "missing evidence directory")
    raw = (folder / "receipt.json").read_bytes()
    require(digest(raw) == checksum, "independent receipt SHA-256 mismatch")
    report = decode(raw)
    require(report["schema"] == "UX4-F05/1" and report["stage"] == "closed" and report["failed_at"] is None
            and report["error"] is None, "incomplete capture")
    require(report["product"] == PRODUCT, "wrong product")
    require(report["tool_sha"] == tool_sha, "wrong tool")
    require((report["run_id"], report["attempt"]) == (run_id, attempt), "wrong run")
    require(report["acceptance"] == "pending" and report["visual_review_required"] is True, "wrong acceptance state")
    require(report["original_task"] == "UX4-UAT-F05-ENCODING", "wrong original task")
    require(report["system"] == "win32" and re.fullmatch(r"10\.0\.\d+", report["windows"])
            and report["windows_name"].startswith("Windows"), "not Windows")
    require(report["channel"] == "msedge" and report["headless"] is False
            and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", report["edge"]), "not headed Edge")
    require(datetime.fromisoformat(report["started"]) < datetime.fromisoformat(report["ended"]), "wrong capture time")

    require(report["files"].keys() == FILES and {path.name for path in folder.iterdir()} == FILES | {"receipt.json"},
            "missing or extra evidence")
    for name, expected in report["files"].items():
        require(digest((folder / name).read_bytes()) == expected, f"digest mismatch: {name}")
    for name, expected in INPUTS.items():
        require((folder / name).read_bytes() == expected, f"wrong input: {name}")
    for step in STEPS:
        check_png((folder / f"{step}.png").read_bytes())

    check_commands(report, folder)
    events = decode((folder / "events.json").read_bytes())
    require(events["ready"] == READY and events["platform"] == "Windows"
            and re.fullmatch(r"http://127\.0\.0\.1:\d{4,5}", events["origin"]), "wrong product environment")
    posts = check_requests(events, (folder / "server-access.log").read_bytes())
    steps = check_steps(events)
    versions = check_versions(events, posts, steps, folder)
    require(report["review_case"] == events["review_case"] and report["versions"] == versions, "wrong receipt IDs")
    require(report["requests"] == [[row[key] for key in ("seq", "method", "path", "status")] for row in events["http"]],
            "wrong receipt requests")
    return report


def summary(report):
    first, second = report["versions"]
    posts = ", ".join(str(status) for _, method, _, status in report["requests"] if method == "POST")
    return "\n".join((
        f"F05 evidence verified: {len(STEPS)} steps, {len(STEPS)} screenshots. Visual review and acceptance pending.",
        f"Review case {report['review_case']}", f"Version 1 {first}", f"Version 2 {second}", f"POST responses {posts}",
        f"Edge {report['edge']}, Windows {report['windows']}, Node {report['node']}, npm {report['npm']}, "
        f"Python {report['python']}, Playwright {report['playwright']}"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="mode", required=True)
    binding = modes.add_parser("bind", allow_abbrev=False, help="check the tool, pull request and product revisions")
    binding.add_argument("--product", type=Path, help="product checkout")
    checking = modes.add_parser("check", allow_abbrev=False, help="check an evidence directory")
    checking.add_argument("folder", type=Path)
    checking.add_argument("--sha256", required=True, help="receipt SHA-256 from the job summary")
    checking.add_argument("--run-id", required=True)
    checking.add_argument("--attempt", required=True)
    for mode in (binding, checking):
        mode.add_argument("--tool-sha", required=True, help="full tool commit")
    args = parser.parse_args(argv)
    try:
        product = bind(args.tool_sha, args.product if args.mode == "bind" else None)
        if args.mode == "bind":
            print(json.dumps(dict(tool=args.tool_sha, product=product)))
        else:
            print(summary(check(args.folder, args.sha256, args.tool_sha, args.run_id, args.attempt)))
    except (ValueError, TypeError, OSError, LookupError, AttributeError, struct.error, zlib.error,
            subprocess.SubprocessError) as error:
        print("Rejected:", str(error) if type(error) is ValueError else f"{type(error).__name__} {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
