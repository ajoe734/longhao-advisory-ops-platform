"""S00.1: run the assignment focus DOM cases against the built admin App in the module suite."""
import re
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).with_name("ux5-assignment-focus.test.mjs")
REPORTED = [
    case.format(action)
    for action in ("接手", "轉派")
    for case in (
        "知道了 keeps focus after {}",
        "查詢原筆 that settles the command keeps focus after {}",
        "以原請求重送 keeps focus and repeats one request after {}",
    )
]


def test_assignment_buttons_keep_keyboard_focus():
    run = subprocess.run(
        ["node", "--test", "--test-reporter=tap", str(SCRIPT)],
        capture_output=True, encoding="utf-8", timeout=300,
    )
    output = run.stdout + run.stderr
    assert run.returncode == 0, output
    passed = re.findall(r"^\s*ok \d+ - (.+)$", run.stdout, re.M)
    assert [case for case in REPORTED if case not in passed] == [], output
    assert re.search(r"^# skipped 0$", run.stdout, re.M), output
    assert re.search(r"^# todo 0$", run.stdout, re.M), output
