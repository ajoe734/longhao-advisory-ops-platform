"""Offline version and evidence checks for UX4-UAT-F10-VALIDATION, PR #118 only."""
import argparse
import hashlib
import json
import math
import struct
import zlib
from datetime import datetime
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOOLS = ("capture.mjs", "verify.py", "test_verify.py", "README.md")
PRODUCT = {
    "pr": 118,
    "candidate": "40f41eb95c88e604cfabe4bcc05daa837fb7dbdd",
    "merge": "07b2ba8bffa8e5efe04810bde2725233ae4b5d59",
    "parent": "023a7f0279880436335ec121d4e6e81297397553",
    "base": "35c14c1d2a38e59d2cd08e549b6ef04e1e72f00d",
    "candidate_tree": "ce811b041b721f1d72b17cb74739f2453036f40a",
    "tree": "58257732ed82db9c00c9a0984511593da5a1c9e9",
}
CHANGES = {
    "apps/admin/src/features/subscriptions/Checkout.tsx",
    "apps/admin/src/screens/common.tsx",
    "apps/admin/tests/subscriptions.mjs",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def git(repo, *args):
    result = subprocess.run(["git", "--no-replace-objects", *args], cwd=repo, timeout=90,
                            env=dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL=""),
                            capture_output=True)
    require(result.returncode == 0, f"missing or invalid local Git objects ({args[0]})")
    return result.stdout.decode("utf-8").rstrip("\n")


def check_history(repo, pins):
    """Pins come from this tool, never from the receipt or the command line."""
    c, m, p, b = (pins[k] for k in ("candidate", "merge", "parent", "base"))
    history = git(repo, "rev-list", "--first-parent", "refs/remotes/origin/dev").splitlines()
    require(m in history and c not in history and b in history[history.index(m) + 1:], "wrong dev history")
    require(git(repo, "show", "-s", "--format=%P", m) == p, "wrong squash parent")
    require(git(repo, "show", "-s", "--format=%s", m).endswith(f" (#{pins['pr']})"), "wrong PR")
    require(git(repo, "merge-base", "--all", c, p) == b, "wrong candidate base")
    for rev, key in ((m, "tree"), (c, "candidate_tree")):
        require(git(repo, "rev-parse", rev + "^{tree}") == pins[key], "wrong tree")

    # #116 and #117 landed on dev after B. Compare both complete transitions,
    # including old/new blob IDs and modes, without path filters or text conversion.
    diff = ("diff-tree", "-r", "-z", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff")
    delta = git(repo, *diff, p, m)
    require(delta == git(repo, *diff, b, c) and set(delta.split("\0")[1::2]) == CHANGES,
            "unexpected integration delta")
    for path in CHANGES:
        for rev in (c, m):
            require(git(repo, "cat-file", "-t", f"{rev}:{path}") == "blob", "missing change")


def verify_binding(repo=ROOT):
    check_history(repo, PRODUCT)
    return PRODUCT.copy()


def tool_revision(expected):
    head = git(ROOT, "rev-parse", "HEAD")
    require(head == expected, "use the full trusted tool SHA at HEAD")
    for name in TOOLS:
        path = HERE / name
        require(not path.is_symlink() and git(ROOT, "hash-object", "--no-filters", str(path)) ==
                git(ROOT, "rev-parse", f"{head}:{path.relative_to(ROOT).as_posix()}"),
                f"tool differs from HEAD: {name}")
    return head


def export_product(dest):
    """Export only the pinned product into a fresh directory, never the tool checkout."""
    sha = verify_binding()["merge"]
    dest.mkdir()
    archive = dest / "product.zip"
    git(ROOT, "archive", "--format=zip", "-o", str(archive), sha)
    with zipfile.ZipFile(archive) as source:
        require(source.comment == sha.encode(), "wrong product archive")
        source.extractall(dest)
    archive.unlink()
    expected = set()
    for row in git(ROOT, "ls-tree", "-rz", sha).rstrip("\0").split("\0"):
        entry, name = row.split("\t", 1)
        mode, kind, oid = entry.split()
        require(kind == "blob" and mode in ("100644", "100755"), "unexpected tree entry")
        data = (dest / name).read_bytes()
        require(hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == oid, "wrong blob")
        expected.add(name)
    require(expected == {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()},
            "incomplete or mixed product")
    return len(expected)


CASES = ("blank", "upgrade", "desk")
ROLES = {"member-a": (200, None), "sales": (403, "subscription_access_denied"),
         "member-b": (404, "subscription_not_found"), "contract-operator": (200, None)}
PATH = "/api/v1/subscriptions/applications"
UNKNOWN = "12345678-1234-4234-8234-123456789abc"
FORMAT = "原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。"
LOOKUP = "請輸入訂閱申辦 ID。"
VIEW = [1440, 900]
SHOTS = ("empty-1", "empty-2", "bad", "invalid", "edited", "moved", "protected", "unknown",
         "problem", "corrected", "draft")
READY = dict(status="ready", environment="test", provider_mode="synthetic", loaded_modules=14)
STAGES = ("binding", "npm", "venv", "dependencies", "packages", "admin", "build", *CASES)


def decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate JSON key")
        return obj

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def exact(actual, expected, label):
    # JSON booleans are not integers. Reject extra fields including skip markers.
    require(json.dumps(actual, sort_keys=True, allow_nan=False) ==
            json.dumps(expected, sort_keys=True, allow_nan=False), label)


def uuid(value):
    require(re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", value), "expected UUID")
    return value


def utc(value):
    require(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", value), "expected UTC timestamp")
    return datetime.fromisoformat(value)


def numbers(values, length):
    return isinstance(values, list) and len(values) == length and all(
        type(x) in (int, float) and math.isfinite(x) for x in values)


def check_png(raw):
    require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "not PNG")
    offset, pixels, channels = 8, bytearray(), None
    while offset < len(raw):
        size, kind = struct.unpack(">I4s", raw[offset:offset + 8])
        end = offset + size + 8
        require(end + 4 <= len(raw) and zlib.crc32(raw[offset + 4:end]) ==
                int.from_bytes(raw[end:end + 4]), "bad PNG chunk")
        block = raw[offset + 8:end]
        if offset == 8:
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", block)
            require(kind == b"IHDR" and [width, height] == VIEW and depth == 8 and color in (2, 6)
                    and not (compression or filtering or interlace), "wrong screenshot format or viewport")
            channels = 3 if color == 2 else 4
        elif kind == b"IDAT":
            pixels.extend(block)
        elif kind == b"IEND":
            require(not size and end + 4 == len(raw) and pixels, "incomplete PNG")
            stride = 1 + VIEW[0] * channels
            decoder = zlib.decompressobj()
            decoded = decoder.decompress(pixels, stride * VIEW[1] + 1)
            require(decoder.eof and not decoder.unused_data and len(decoded) == stride * VIEW[1]
                    and max(decoded[::stride]) <= 4, "invalid PNG scanlines")
            return
        else:
            require(kind[0] & 32, "unknown critical PNG chunk")
        offset = end + 4
    raise ValueError("truncated PNG")


def rectangle(rect, visible):
    require(isinstance(rect, dict) and rect.keys() == {"visible", "box"} and type(rect["visible"]) is bool
            and numbers(rect["box"], 4), "missing geometry")
    x, y, w, h = rect["box"]
    require(w > 0 and h > 0, "empty rectangle")
    if visible:
        require(rect["visible"] and 0 <= x <= VIEW[0] - w and 0 <= y <= VIEW[1] - h,
                "hidden or clipped element")


def check_trace(trace, previous, required):
    observed = []
    for ms, event, target in trace:
        require(numbers([ms], 1) and ms >= previous and
                event in ("focusin", "focusout", "select-all", "Enter", "Tab", "Backspace", "input", "submit")
                and target in ("lookup", "open", "preceding", "submit", "body", "other"), "bad DOM trace")
        observed.append((event, target))
        previous = ms
    require([e for e in observed if e[0] in ("submit", "Enter")] ==
            [e for e in required if e[0] in ("submit", "Enter")], "extra or missing submission")
    cursor = iter(observed)
    require(all(event in cursor for event in required), "missing or reordered DOM events")
    return previous


def check_case(data, name, report):
    roles = ROLES if name == "desk" else {"member-a": ROLES["member-a"]}
    events = data["events"]
    contract = uuid(data["contract"])
    origin = data["origin"]
    require(re.fullmatch(r"http://127\.0\.0\.1:[1-9]\d{3,4}", origin)
            and int(origin.rsplit(":", 1)[1]) <= 65535, "wrong origin")
    require(re.fullmatch(r"3\.12\.\d+", data["python"]) and
            re.fullmatch(r"[1-9]\d*\.\d+\.\d+\.\d+", data["edge"]), "wrong Python or Edge version")
    exact(data, dict(origin=origin, contract=contract, python=data["python"], edge=data["edge"], platform="Windows",
                     run=report["run"], product=PRODUCT["merge"], name=name, ready=READY, state="captured",
                     events=events), f"wrong or incomplete case: {name}")
    require(isinstance(events, list) and events, "no events")
    last_ms, last_dom, last_utc = -1, 0, utc(report["started"])
    position = 0

    def take(event):
        nonlocal last_ms, last_utc, position
        require(position < len(events), f"missing {name}/{event}")
        item = events[position].copy()
        position += 1
        ms, at = item.pop("ms"), utc(item.pop("utc"))
        require(item.pop("event") == event and numbers([ms], 1) and ms > last_ms
                and last_utc <= at <= utc(report["ended"]), f"wrong sequence: {name}/{event}")
        last_ms, last_utc = ms, at
        return item

    def sample(row, value, focus, trace, *, alert=None, disabled=False, handoff=None):
        nonlocal last_dom
        lookup = alert == LOOKUP
        field = "lookup" if lookup else "preceding"
        invalid = lookup or alert == FORMAT
        hint_id = row["hintId"] if lookup else "preceding-contract-error" if invalid else "" if alert else None
        require(not lookup or isinstance(hint_id, str) and hint_id.strip(), "missing lookup description")
        require(numbers(row["scroll"], 2), "missing scroll position")
        last_dom = check_trace(row["trace"], last_dom, trace)
        if focus is None:
            require(row["focus"] in ("body", "preceding", "submit"), "unexpected focus")
        else:
            require(row["focus"] == focus, "wrong focus")
        rectangle(row["focusRect"], focus is not None)
        rectangle(row["fieldRect"], invalid or focus == field)
        if focus == field:
            exact(row["focusRect"], row["fieldRect"], "wrong focused rectangle")
        if alert:
            rectangle(row["hintRect"], invalid)
        selection_text = None if lookup else "可選一個或多個合資格模型。"
        if handoff:
            selection_text = "模型選擇已確認 · " + handoff
        exact(row, dict(trace=row["trace"], viewport=VIEW, hash="#/applications", foreground=True,
                        actor="member-a", field=field, value=value, disabled=disabled, fieldRect=row["fieldRect"],
                        focus=row["focus"], focusRect=row["focusRect"], scroll=row["scroll"], hint=alert,
                        hintRect=row["hintRect"] if alert else None, hintId=hint_id, described=hint_id if invalid else None,
                        invalid="true" if invalid else "false", handoff=selection_text),
              f"field, hint, actor or viewport mismatch at {name}/{position}")

    for step in ("empty-1", "empty-2"):
        sample(take(step), "   ", "lookup", [("Tab", "lookup"), ("focusin", "open"), ("Enter", "open"),
                                              ("submit", "open"), ("focusin", "lookup")], alert=LOOKUP)
    sample(take("bad"), "bad-contract", "preceding", [("input", "lookup"), ("input", "preceding")])
    selection = take("selection")
    handoff = uuid(selection["handoff"])
    require(re.fullmatch(r'"\d+"', selection["ifMatch"]), "missing selection version")
    exact(selection, dict(path="/api/v1/member/portfolio-matching/selection", status=200, actor="member-a",
                          body=dict(action="select", portfolio_refs=["model-a", "model-b"]),
                          ifMatch=selection["ifMatch"], handoff=handoff), "wrong selection")
    keys = set()
    correction = " " + contract + " " if name == "upgrade" else "   "
    for step, value in (("bad", "bad-contract"), ("move", "still-invalid"),
                        ("unknown", " " + UNKNOWN + " "), ("retry", correction)):
        if step != "bad":
            edit = take({"move": "edited", "unknown": "unknown", "retry": "corrected"}[step])
            if step == "move":
                require(not any(kind == "focusin" for _, kind, _ in edit["trace"]), "scripted refocus")
            sample(edit, value, "preceding", [(key, "preceding") for key in ("select-all", "Backspace", "input")],
                   handoff=handoff)
        request = take(step + "-request")
        busy = request.pop("busy")
        sample(busy, value, None, [("Enter", "preceding"), ("submit", "preceding")],
               disabled=True, handoff=handoff)
        key = request["keyHash"]
        require(re.fullmatch("[a-f0-9]{64}", key) and key not in keys, "missing or reused key")
        keys.add(key)
        preceding = value.strip() or None
        exact(request, dict(path=PATH, actor="member-a", keyHash=key,
                            body=dict(plan_id="model_signal", handoff_id=handoff, preceding_contract_id=preceding)),
              "wrong checkout payload")
        if step == "move":
            sample(take("moved"), value, "lookup", [("focusin", "lookup")], disabled=True, handoff=handoff)
        response = take(step + "-response")
        if step in ("bad", "move"):
            exact(response, dict(status=422, loc=["body", "preceding_contract_id"]), "wrong validation response")
            if step == "bad":
                sample(take("invalid"), value, "preceding", [("focusin", "preceding")], alert=FORMAT, handoff=handoff)
            else:
                protected = take("protected")
                require(not any(kind in ("focusin", "focusout") for _, kind, _ in protected["trace"]),
                        "external focus interrupted")
                sample(protected, value, "lookup", [], alert=FORMAT, handoff=handoff)
        elif step == "unknown":
            correlation = uuid(response["correlation"])
            exact(response, dict(status=404, code="preceding_contract_unavailable",
                                 detail="找不到可升級的現有契約。", correlation=correlation), "wrong problem")
            sample(take("problem"), value, None, [], handoff=handoff,
                   alert=f"操作失敗：preceding_contract_unavailable：找不到可升級的現有契約。（{correlation}）")
        else:
            application = uuid(response["id"])
            exact(response, dict(status=201, state="draft", id=application, handoff=handoff, preceding=preceding,
                                 total=dict(amount="2400.00", currency="TWD"), plan="model_signal"), "wrong draft")
    exact(take("draft"), dict(hash="#/applications/" + application, actor="member-a", draft=True, price=True,
                              preceding=preceding, viewport=VIEW, foreground=True), "wrong progress screen")
    for role, (status, code) in roles.items():
        exact(take(role), dict(path=PATH + "/" + application, actor=role, selected=role, status=status,
                               id=application if status == 200 else None, state="draft" if status == 200 else None,
                               code=code, viewport=VIEW, foreground=True), "role isolation or recovery mismatch")
    require(position == len(events), "extra events")
    return contract, handoff, application, keys


def verify_files(folder, checksum, tool, *, source="windows-edge"):
    require(folder.is_dir() and not folder.is_symlink() and not folder.is_junction(), "wrong evidence directory")
    for path in folder.iterdir():
        require(path.is_file() and not path.is_symlink() and not path.is_junction()
                and path.stat().st_nlink == 1 and path.stat().st_size <= 12_000_000, "invalid evidence entry")
    raw = (folder / "receipt.json").read_bytes()
    require(digest(raw) == checksum, "independent SHA-256 mismatch")
    report = decode(raw)
    require(utc(report["started"]) < utc(report["ended"]), "wrong capture interval")
    for key in ("windows", "node", "npm"):
        require(re.fullmatch(r"\d+\.\d+\.\d+", report[key]), f"missing {key} version")
    require(tuple(map(int, report["node"].split("."))) >= (22, 12, 0), "wrong Node version")
    files = report["files"]
    exact(report, dict(schema="UX4-F10/1", source=source, acceptance="pending", visualReviewRequired=True,
                       stage="closed", run=uuid(report["run"]), started=report["started"], ended=report["ended"],
                       product=PRODUCT, blobs=1192, tool=tool, system="win32", windows=report["windows"],
                       node=report["node"], npm=report["npm"], channel="msedge", headless=False, playwright="1.59.1",
                       exits=dict.fromkeys(STAGES, 0), files=files), "wrong version, environment or incomplete capture")
    expected = {name + ".json" for name in CASES}
    for name in CASES:
        roles = ROLES if name == "desk" else ["member-a"]
        expected.update(f"{name}-{step}.png" for step in (*SHOTS, *roles))
    require(files.keys() == expected and {p.name for p in folder.iterdir()} == expected | {"receipt.json"},
            "missing or extra evidence")
    seen, versions = set(), set()
    last = -1
    for name in CASES:
        raw = (folder / (name + ".json")).read_bytes()
        require(digest(raw) == files[name + ".json"], "case digest mismatch")
        case = decode(raw)
        contract, handoff, application, keys = check_case(case, name, report)
        values = {contract, handoff, application, *keys}
        require(len(values) == 7 and not values & seen and case["events"][0]["ms"] > last, "mixed or repeated cases")
        last = case["events"][-1]["ms"]
        seen.update(values)
        versions.add((case["python"], case["edge"]))
    require(len(versions) == 1, "mixed environments")
    for name in sorted(expected):
        if name.endswith(".png"):
            raw = (folder / name).read_bytes()
            require(digest(raw) == files[name], f"digest mismatch: {name}")
            if source == "windows-edge":
                require(b"source\0offline-test-only" not in raw, "test-only screenshot")
            check_png(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="mode", required=True)
    bind = modes.add_parser("bind", allow_abbrev=False)
    bind.add_argument("--tool-sha", required=True)
    bind.add_argument("--export", type=Path)
    check = modes.add_parser("check", allow_abbrev=False)
    check.add_argument("folder", type=Path)
    check.add_argument("--sha256", required=True, help="independently delivered receipt SHA-256")
    check.add_argument("--tool-sha", required=True, help="trusted reviewed tool HEAD")
    options = parser.parse_args()
    try:
        tool = tool_revision(options.tool_sha)
        if options.mode == "bind":
            blobs = export_product(options.export.resolve()) if options.export else None
            print(json.dumps(dict(tool=tool, product=verify_binding(), blobs=blobs)))
        else:
            verify_binding()
            verify_files(options.folder, options.sha256, tool)
            print("PR118 evidence structure verified. 3 cases, 39 screenshots. Visual review and acceptance pending.")
    except (ValueError, TypeError, OSError, LookupError, AttributeError, OverflowError, RecursionError,
            struct.error, zlib.error, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        print("Rejected:", str(exc) if type(exc) is ValueError else type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
