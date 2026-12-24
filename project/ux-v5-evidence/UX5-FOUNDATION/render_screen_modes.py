#!/usr/bin/env python3
"""Render screen-modes.md from screen-modes.json, the only file to edit by hand."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATUS = {"implemented": "已有", "partial": "部分", "missing": "missing"}
STATES = {
    "loading": "初次載入", "empty": "真正空清單", "failed": "載入失敗", "invalid": "必填／跨欄錯誤",
    "denied": "權限不足", "changed": "他人已修改", "pending": "外部處理中", "unknown": "結果未知",
    "returned": "退回補正", "recovered": "恢復完成", "terminal": "不採用／撤回／終止",
}


def cell(value):
    # Quoted code and "<ID>" placeholders must survive as text in Markdown.
    return str(value or "—").replace("<", "&lt;").replace("|", "\\|").replace("\n", " ")


def render(data):
    rows = data["screens"]
    count = {key: sum(row["status"] == key for row in rows) for key in STATUS}
    lines = [
        "# 60 個設計模式的實際 route、mode、入口與 11 種共用狀態", "",
        "由 `render_screen_modes.py` 依 [screen-modes.json](screen-modes.json) 產生，請勿直接修改。", "",
        f"程式核讀版本：`{data['code_sha']}`。共 {len(rows)} 個模式："
        + "、".join(f"{STATUS[key]} {count[key]}" for key in STATUS) + "。", "",
        "- **已有**：核心目的與每個設計動作都有可到達的控制項。",
        "- **部分**：有可到達的畫面，但缺動作、狀態或專用模式，缺口列在各模式。",
        "- **missing**：沒有可到達的模式。導覽上的畫面編號、未掛載的元件及後端 API 都不算。", "",
        "這是靜態核讀，不是操作驗收。", "",
        "## 對照表", "",
        "| 模式 | 名稱 | 負責任務 | 結果 | route | mode | 入口 |", "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        route = "missing"
        if row["route"]:
            route = f"`{row['route']}`" + (f"（{row['ui_id']}）" if row["ui_id"] else "")
        lines.append("| " + " | ".join([
            row["screen_id"], cell(row["name"]), row["owner_task_id"], STATUS[row["status"]],
            route, cell(row["mode"]), cell(row["entry"])]) + " |")
    lines += [
        "", "## 11 種共用狀態適用表", "",
        "「適用」指該模式在設計上需要這種狀態，不代表目前已掛載共用元件。逐格理由見下一節。", "",
        "| 模式 | " + " | ".join(STATES.values()) + " |", "|---" * (len(STATES) + 1) + "|",
    ]
    for row in rows:
        lines.append(f"| {row['screen_id']} | " + " | ".join(
            "適用" if row["states"][key]["applicable"] else "不適用" for key in STATES) + " |")
    lines += ["", "## 逐模式動作、缺口與狀態理由"]
    for row in rows:
        lines += ["", f"### {row['screen_id']} {row['name']}", ""]
        if row["mode_anchor"]:
            anchor, entry = row["mode_anchor"], row["entry_anchor"]
            lines.append(f"- 程式位置：`{anchor['file']}` 的 `{anchor['symbol']}`。入口：`{entry['file']}`")
        for other in row["other_routes"]:
            lines.append(f"- 另見 `{other['route']}`（{other['ui_id'] or '共用外框'}）：{cell(other['note'])}")
        lines.append("- 動作：" + "；".join(
            f"{action['design']} → " + (f"「{cell(action['control']).strip()}」" if action["control"] else "missing")
            for action in row["actions"]))
        if row["gap"]:
            lines.append(f"- 缺口：{cell(row['gap'])}")
        lines += ["", "| 狀態 | 適用 | 理由 |", "|---|---|---|"]
        for key, label in STATES.items():
            state = row["states"][key]
            lines.append(f"| {label} | {'適用' if state['applicable'] else '不適用'} | {cell(state['reason'])} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    source = json.loads((HERE / "screen-modes.json").read_text(encoding="utf-8"))
    (HERE / "screen-modes.md").write_text(render(source), encoding="utf-8")
