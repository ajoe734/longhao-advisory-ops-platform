"""The 60-mode table against the current tree: identity, both files, references and the refreshed rows.

qa/test_ux_v5_foundation.py checks quoted labels at the recorded revision. Here only files, components
and routes must still exist today, so a later label change in a domain screen does not fail this suite.
"""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TABLE = ROOT / "project/ux-v5-evidence/UX5-FOUNDATION"
ADMIN = ROOT / "apps/admin/src"
STATUS = {"implemented": "已有", "partial": "部分", "missing": "missing"}
ROWS = json.loads((TABLE / "screen-modes.json").read_text(encoding="utf-8"))["screens"]
BY_ID = {row["screen_id"]: row for row in ROWS}
MARKDOWN = (TABLE / "screen-modes.md").read_text(encoding="utf-8")


def text(value):
    return value.replace("<", "&lt;").replace("|", "\\|") if value else "—"


def named_files(row):
    """Every source file a row names in its own words."""
    words = " ".join([row["mode"] or "", row["entry"] or "", row["gap"], *(o["note"] for o in row["other_routes"])])
    return re.findall(r"[\w./-]+\.(?:tsx?|json|py|md)\b", words)


def exists(name):
    if "/" in name:
        return (ROOT / name).is_file() or (ADMIN / name).is_file()
    return (TABLE / name).is_file() or any(ADMIN.rglob(name))


def test_sixty_unique_modes_match_the_design():
    design = json.loads((ROOT / "project/reviews/2026-12-15-ux5/screen-acceptance.json").read_text(encoding="utf-8"))
    assert len(ROWS) == len(BY_ID) == 60
    assert list(BY_ID) == [screen["screen_id"] for screen in design["screens"]]


def test_markdown_lists_the_same_sixty_rows():
    # Read the published table itself instead of trusting its renderer.
    table = MARKDOWN.split("## 對照表")[1].split("\n## ")[0]
    listed = [re.split(r"(?<!\\)\|", line)[1:-1] for line in table.splitlines() if line.startswith("| S")]
    expected = []
    for row in ROWS:
        route = "missing"
        if row["route"]:
            route = f"`{row['route']}`" + (f"（{row['ui_id']}）" if row["ui_id"] else "")
        expected.append([row["screen_id"], text(row["name"]), row["owner_task_id"], STATUS[row["status"]], route,
                         text(row["mode"]), text(row["entry"])])
    assert [[cell.strip() for cell in line] for line in listed] == expected
    for row in ROWS:
        section = MARKDOWN.split(f"\n### {row['screen_id']} ")[1].split("\n### ")[0]
        assert not row["gap"] or f"- 缺口：{text(row['gap'])}\n" in section, row["screen_id"]
        actions = "；".join(f"{a['design']} → " + (f"「{text(a['control']).strip()}」" if a["control"] else "missing")
                           for a in row["actions"])
        assert f"- 動作：{actions}\n" in section, row["screen_id"]


@pytest.mark.parametrize("row", ROWS, ids=list(BY_ID))
def test_references_exist_in_the_current_tree(row):
    routes = {entry["id"]: entry["path"] for entry in json.loads((ADMIN / "registry.json").read_text(encoding="utf-8"))}
    for place in ([row] if row["route"] else []) + row["other_routes"]:
        assert place["route"] == (routes[place["ui_id"]] if place["ui_id"] else "/work")
    anchors = [anchor for anchor in (row["mode_anchor"], row["entry_anchor"]) if anchor]
    for path in [anchor["file"] for anchor in anchors] + [a["file"] for a in row["actions"] if a["control"]]:
        assert (ROOT / path).is_file(), path
    if row["mode_anchor"]:
        source = (ROOT / row["mode_anchor"]["file"]).read_text(encoding="utf-8")
        assert re.search(rf"\b(?:function|const|class)\s+{re.escape(row['mode_anchor']['symbol'])}\b", source)
    assert [name for name in named_files(row) if not exists(name)] == []


def test_missing_modes_say_so_and_give_the_source_location():
    missing = [row for row in ROWS if row["status"] == "missing"]
    assert [row["screen_id"] for row in missing] == ["S13.1", "S13.2", "S13.3", "S15.3", "S16.3"]
    for row in missing:
        assert row["gap"].startswith("來源位置：") and named_files(row), row["screen_id"]
        assert not any(action["control"] for action in row["actions"]), row["screen_id"]


def test_rows_changed_since_the_first_table_are_refreshed():
    # S00.1 by #454, S02.2 by #482, S03.2 by #464, S20.3 by #478. The first table described the code before them.
    work = BY_ID["S00.1"]
    assert work["status"] == "implemented"
    assert {a["design"]: (a["control"], a["file"]) for a in work["actions"] if a["design"] != "開啟工作"} == {
        action: (action, "apps/admin/src/shell/assignment.tsx") for action in ("接手", "轉派")}
    assert "沒有接手" not in work["gap"]
    for screen_id, component, label in [
        ("S02.2", "features/catalog/CatalogWorkbench.tsx", "查看恢復條件"),
        ("S03.2", "features/matching/ContractImpactPanel.tsx", "查詢受影響契約"),
        ("S20.3", "features/audit/FindingExtension.tsx", "查詢展延紀錄"),
    ]:
        assert label in (ADMIN / component).read_text(encoding="utf-8")
        assert f"「{label}」" in BY_ID[screen_id]["mode"], screen_id
    assert "未接線" not in BY_ID["S02.2"]["gap"]
    assert "沒有展延核定" not in BY_ID["S20.3"]["gap"]
