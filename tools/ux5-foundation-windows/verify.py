"""Verify the UX5-FOUNDATION Windows receipts. Exits non-zero unless every expected result is present and passed.

The expected cases, checks and screenshots are written here on their own, not read from the receipt or from
acceptance.mjs, so a run that drops a case cannot also drop the expectation."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

PRODUCT_SHA = "1dd5415b00526a5533b094454afdfc3aae2bd35b"
BRANDS = {"chrome": "Google Chrome", "msedge": "Microsoft Edge"}
WIDTHS = (1280, 1440, 1600)
HEIGHT = 900
SHA = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"\d+\.\d+\.\d+\.\d+")

ALWAYS = ("completed", "no-page-errors")
COMMAND = (
    "control:start", "form-heading-has-focus", "form-lists-holder-open-work-next-step", "control:cancel",
    "focus-after-cancel", "nothing-sent-before-confirm", "control:confirm", "result", "focus-after-result",
    "commands", "list-shows-holder", "control:dismiss", "focus-after-dismiss", "next-tab-stays-in-workbench",
    "no-overflow:panel", "no-overflow:form", "no-overflow:result",
)
COMMAND_SHOTS = ("panel", "form", "result", "ring-dismiss", "dismissed")

VIEW_ONLY = (("no-assignment-button", "condition-is-stated", "action-bar"), ("panel",))
STATES = ("empty", "failed", "denied", "pending", "unknown", "returned", "recovered", "terminal", "loading")
RING_STOPS = ("service-agent", "sales", "sales-supervisor")

# case id -> (required checks, required screenshots). Every case is required at every width.
CASES = {
    "take-general": (COMMAND, COMMAND_SHOTS),
    "take-pool": (COMMAND + ("control:due",), COMMAND_SHOTS),
    "take-review": (COMMAND, COMMAND_SHOTS),
    "take-long-list": (COMMAND, COMMAND_SHOTS),
    "transfer-complaint": (
        COMMAND + ("control:transfer-target", "control:reason", "taken-by-other-is-stated", "taken-by-other-action"),
        COMMAND_SHOTS),
    "transfer-signing": (
        COMMAND + ("control:transfer-target", "control:reason", "control:evidence-id", "detector:evidence-id",
                   "control:create-evidence"),
        COMMAND_SHOTS + ("evidence-id", "ring-evidence-id", "covered-evidence-id")),
    "race-general": (COMMAND + ("conflict-names-current-holder",), COMMAND_SHOTS),
    "race-pool": (COMMAND + ("conflict-names-current-holder",), COMMAND_SHOTS),
    "lost-applied": (
        COMMAND + ("result-is-unknown", "no-second-command-while-unknown", "control:query", "focus-after-query"),
        COMMAND_SHOTS + ("unknown",)),
    "lost-unsent": (
        COMMAND + ("result-is-unknown", "no-second-command-while-unknown", "query-does-not-resend",
                   "control:query-beside-resend", "detector:query-beside-resend", "control:resend-beside-query",
                   "focus-after-resend"),
        COMMAND_SHOTS + ("unknown", "pair", "ring-query-beside-resend", "covered-query-beside-resend",
                         "ring-resend-beside-query")),
    "pair-investment": (
        COMMAND + ("control:take-over-beside-transfer", "detector:take-over-beside-transfer",
                   "control:transfer-beside-take-over"),
        COMMAND_SHOTS + ("pair", "ring-take-over-beside-transfer", "covered-take-over-beside-transfer",
                         "ring-transfer-beside-take-over")),
    "view-service-agent": VIEW_ONLY,
    "view-service-supervisor": VIEW_ONLY,
    "view-sales-supervisor": VIEW_ONLY,
    "view-marketing": VIEW_ONLY,
    "navigation": (("every-identity-sees-design-entries-in-order", "thirteen-entries-with-screen-numbers",
                    "sixty-screens-once-each"), ("navigation",)),
    "legacy-links": (("every-registered-route-is-listed", "every-listed-route-opens-its-screen",
                      "old-routes-light-up-their-new-entry"), ("legacy-menu", "deep-link")),
    "design-tokens": (("design-tokens-resolve-in-the-page", "body-type"), ("tokens",)),
    "shared-states": (
        ("eleven-states", *(f"state-text:{kind}" for kind in STATES),
         *(f"state-action:{kind}" for kind in ("empty", "failed", "denied", "pending", "unknown", "terminal")),
         "loading-is-busy", "invalid-moves-focus-to-the-field", "reapply-needs-comparison-first",
         "comparison-offers-reapply", "unavailable-action-states-its-condition"),
        ("states-top", "states-changed", "states-bottom")),
    "dangerous-action": (
        ("dangerous-action-lists-its-impact", "refusing-changes-nothing", "confirming-sends-one-command",
         "finished-action-is-no-longer-offered"),
        ("before", "after")),
    "role-worklist": (
        ("every-row-states-source-reason-owner-due-next-step", "one-primary-action", "empty-states-scope-and-time",
         "clear-restores-the-list", "failure-is-not-an-empty-list", "failure-recovers", "unknown-result-names-the-original",
         "unknown-result-action", "waiting-external-forbids-resending", "waiting-external-action"),
        ("worklist", "empty", "failed", "unknown", "waiting-external")),
    "layout": (("viewport", "no-overflow:page"), ("layout",)),
    "focus-ring": (tuple(f"shared-ring:{key}" for key in RING_STOPS), tuple(f"{key}-first-stop" for key in RING_STOPS)),
    "return-suite": (("suite-passes", "suite-screenshots"), (
        "states", "worklist-failed", "return-button", "restored-workbench", "workbench-Shift-Tab", "workbench-PageDown",
        "original-delivery", "long-list-return-focus", "return-refresh-never-focused-cancel",
        "return-refresh-genuinely-focused-survives-tab", "return-complete-then-return",
        "return-waiting-person-without-command", "return-waiting-person-before-return")),
}
# The right column behaves differently at each width.
LAYOUT = {
    1280: (("right-column-becomes-a-drawer", "drawer-opens-by-keyboard", "drawer-closes-with-escape"), ("drawer",)),
    1440: (("three-columns",), ()),
    1600: (("three-columns", "main-area-is-wider-than-at-1440"), ()),
}


def required(case: str, width: int) -> tuple[tuple[str, ...], tuple[str, ...]]:
    checks, shots = CASES[case]
    more_checks, more_shots = LAYOUT[width] if case == "layout" else ((), ())
    return checks + more_checks, shots + more_shots


def png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 45 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR" or b"IEND" not in data[-12:]:
        return None
    return struct.unpack(">II", data[16:24])


def check_run(receipt: dict, channel: str, tool_sha: str, run_id: str, attempt: str) -> list[str]:
    """The run itself: which product, tool, browser, operating system and workflow attempt."""
    problems = []

    def expect(name, actual, expected):
        if actual != expected:
            problems.append(f"{name}: expected {expected!r}, got {actual!r}")

    expect("schema", receipt.get("schema"), 1)
    expect("card", receipt.get("card"), "UX5-FOUNDATION-DEV-5")
    expect("channel", receipt.get("channel"), channel)
    expect("product_sha", receipt.get("product_sha"), PRODUCT_SHA)
    expect("product_changes", receipt.get("product_changes"), "")
    expect("tool_sha", receipt.get("tool_sha"), tool_sha)
    expect("run_id", receipt.get("run_id"), run_id)
    expect("run_attempt", receipt.get("run_attempt"), attempt)
    expect("fatal", receipt.get("fatal"), None)
    expect("widths", receipt.get("widths"), list(WIDTHS))
    system = receipt.get("os") or {}
    expect("os.platform", system.get("platform"), "win32")
    expect("os.runner", system.get("runner"), "github-hosted")
    if not system.get("release") or not system.get("version"):
        problems.append("os: release and version are required")
    browser = receipt.get("browser")
    if not browser:
        return [*problems, "browser: missing, it never started"]
    expect("browser.name", browser.get("name"), BRANDS[channel])
    if not VERSION.fullmatch(str(browser.get("version"))):
        problems.append(f"browser.version: not a full version: {browser.get('version')!r}")
    expect("browser.launched", browser.get("launched"), browser.get("version"))
    expect("browser.headed", browser.get("headed"), True)
    if "Headless" in str(browser.get("user_agent", "Headless")):
        problems.append("browser.user_agent: headless or missing")
    return problems


def check_case(row: dict, folder: Path) -> list[str]:
    where = f"{row['width']} {row['id']}"
    problems = []
    checks, shots = required(row["id"], row["width"])
    if row.get("status") != "pass":
        problems.append(f"{where}: status {row.get('status')!r}")
    recorded = row.get("checks") or []
    for check in recorded:
        if check.get("pass") is not True:
            problems.append(f"{where}: check {check.get('name')} did not pass: {json.dumps(check.get('actual'), ensure_ascii=False)}")
        seen = check.get("actual")
        if isinstance(seen, dict) and set(seen) == {"actual", "expected"} and seen["actual"] != seen["expected"]:
            problems.append(f"{where}: check {check.get('name')} records a different result than expected")
    for name in sorted({*ALWAYS, *checks} - {check.get("name") for check in recorded}):
        problems.append(f"{where}: check {name} is missing")
    pictures = row.get("screenshots") or []
    for name in sorted(set(shots) - {picture.get("name") for picture in pictures}):
        problems.append(f"{where}: screenshot {name} is missing")
    for picture in pictures:
        problems += [f"{where}: {problem}" for problem in check_picture(picture, row["width"], folder)]
    return problems


def check_picture(picture: dict, width: int, folder: Path) -> list[str]:
    file = str(picture.get("file"))
    if Path(file).name != file or not (folder / file).is_file():
        return [f"screenshot file {file} is missing"]
    data = (folder / file).read_bytes()
    if hashlib.sha256(data).hexdigest() != picture.get("sha256"):
        return [f"screenshot file {file} does not match its hash"]
    size = png_size(data)
    if not size or not all(size):
        return [f"screenshot file {file} is not a complete PNG"]
    if picture.get("kind") == "viewport" and size != (width, HEIGHT):
        return [f"screenshot file {file} is {size[0]}x{size[1]}, expected {width}x{HEIGHT}"]
    return []


def verify(folder: Path, channel: str, tool_sha: str, run_id: str, attempt: str) -> tuple[list[str], dict | None]:
    path = folder / "receipt.json"
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [f"receipt: cannot read {path}: {error}"], None
    if not isinstance(receipt, dict):
        return ["receipt: not an object"], None
    problems = check_run(receipt, channel, tool_sha, run_id, attempt)
    rows = receipt.get("cases") or []
    if not rows:
        problems.append("cases: none were run")
    found = [(row.get("width"), row.get("id")) for row in rows]
    expected = [(width, case) for width in WIDTHS for case in CASES]
    problems += [f"case {width} {case} was not run" for width, case in expected if (width, case) not in found]
    problems += [f"case {key[0]} {key[1]} is not expected" for key in dict.fromkeys(found) if key not in expected]
    problems += [f"case {key[0]} {key[1]} appears {found.count(key)} times" for key in dict.fromkeys(found) if found.count(key) > 1]
    for row, key in zip(rows, found):
        if key in expected:
            problems += check_case(row, folder)
    return problems, receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="directory holding <channel>/receipt.json")
    parser.add_argument("--channel", action="append", choices=sorted(BRANDS), help="default: both browsers")
    parser.add_argument("--tool-sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--attempt", required=True)
    options = parser.parse_args(argv)
    if not SHA.fullmatch(options.tool_sha):
        parser.error("--tool-sha must be a full commit SHA")
    failed = False
    for channel in options.channel or sorted(BRANDS):
        folder = options.evidence / channel
        problems, receipt = verify(folder, channel, options.tool_sha, options.run_id, options.attempt)
        for problem in problems:
            print(f"FAIL {channel}: {problem}")
        failed = failed or bool(problems)
        if receipt:
            rows, browser = receipt.get("cases") or [], receipt.get("browser") or {}
            digest = hashlib.sha256((folder / "receipt.json").read_bytes()).hexdigest()
            print(f"{'FAIL' if problems else 'PASS'} {browser.get('name', channel)} {browser.get('version')}: "
                  f"{sum(row.get('status') == 'pass' for row in rows)}/{len(CASES) * len(WIDTHS)} cases, "
                  f"{sum(len(row.get('checks') or []) for row in rows)} checks, "
                  f"{sum(len(row.get('screenshots') or []) for row in rows)} screenshots, "
                  f"product {receipt.get('product_sha')}, tool {receipt.get('tool_sha')}, "
                  f"run {receipt.get('run_id')} attempt {receipt.get('run_attempt')}, receipt sha256 {digest}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
