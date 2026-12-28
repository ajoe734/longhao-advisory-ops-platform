"""Socket-free source controls and hosted-only S21.4 browser evidence."""
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRODUCT = "04403c090d633c0a865cdd1f23fa7d3928461351"
EXTENDED = "ux5-analytics-policy-draft-v1+ux5-cost-classification-draft-v1:b889069d"
CLOCKS = {"early": "2026-12-10T05:00:00Z", "mature": "2026-12-18T06:00:00Z",
          "after": "2026-12-28T06:00:00Z"}
GROUP = "S01／online@offer-2026.11／1／2026-12／初次接觸／合成來源批次"
PLAN = {
    "E01": ["成熟有效樣本未達規則門檻 3 筆。", "觀測 6 · 待結果 6", "不可計算"],
    "N01-1": [GROUP, "觀測 6 · 待結果 0", "成熟有效候選 6", "清除群組篩選"],
    "N01-3": ["共 6 筆授權紀錄", "M10 source_generation", "M10 source_assignment"],
    "N01-4": ["改善提案", "已確認改善工作"],
    "conflict": ["版本或來源不一致，請重新套用查詢。"],
    "unknown": ["結果未知", "以原提案查回並續辦"],
    "recover": ["已確認改善工作"],
    "N01-2": ["已認列收入", "實收", "已退款", "共用研究", "履約", "服務貢獻", "客戶授權實績", "獨立預測"],
    "E02": ["每戶服務成本", "不可計算", "尚缺完整成本清冊及可核對的同期有效服務戶。"],
    "dispatch": ["派補資料來源", "資料責任人 UUID"],
    "replenished": ["客戶授權實績", "獨立預測", "服務貢獻"],
    "control": ["合成對帳情境 · 固定測試資料 · 公司制度待核定", "124.175 元", "已認列收入", "已退款"],
    "cost-drill": ["共 1 筆授權紀錄", "248.35 / 2", "MOCK"],
    "restricted": ["每戶服務成本", "124.175 元"],
    "denied": ["目前身分無權查看此資料。", "重試"],
    "N01-5": ["比較觀察期結果", "留存", "客訴", "退款", "貢獻"],
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def binding(channel, run, tool):
    require(channel in ("chrome", "msedge") and re.fullmatch(r"[1-9]\d*-[1-9]\d*", run)
            and re.fullmatch("[a-f0-9]{40}", tool) and tool != PRODUCT, "invalid execution identity")
    return dict(channel=channel, round=run, product=PRODUCT, tool=tool)


def inventory(rows, expected):
    require([r["id"] for r in rows] == list(PLAN), "missing, reordered or duplicate step")
    for row in rows:
        require(row["binding"] == expected and row["assertions"] == PLAN[row["id"]], row["id"])
        require(row["result"] in ("passed", "failed", "not_run"), "invalid result")
        if row["result"] != "passed":
            require(row["reason"].strip(), "missing reason")


def population(records, ids):
    require(len(records) == len(set(ids)) == len(ids) == 6 and {r["id"] for r in records} == set(ids),
            "wrong or duplicate population")
    for row in records:
        require(row["denominator"] == "1", "wrong denominator")
        for name, version in (("source_generation", "S01@1.1"), ("source_assignment", "offer-2026.11")):
            refs = [s for s in row["sources"] if s["resource"] == name]
            require(len(refs) == 1 and refs[0]["module"] == "M10" and refs[0]["version"] == version
                    and refs[0]["id"] and (name != "source_assignment" or refs[0]["id"] == row["id"]),
                    "wrong source " + name)


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(root):
    return {p.name: digest(p) for p in sorted(root.iterdir()) if p.name != "receipt.json"}


def originals(root, manifest):
    require(files(root) == manifest, "originals changed")


class HostClock:
    # DEV-25 accepts a pytest monkeypatch to replace the product constructor.
    # Decline that substitution. All readers use the process test clock instead.
    def setattr(self, module, name, replacement):
        require(module.__name__ == "longhao_platform.http" and name == "AnalyticsService", "unexpected patch")


def seed():
    from tests.modules.analytics.test_ux5_analytics_subflow_behavior import _build_s01_six_outcome_cohort
    ctx = _build_s01_six_outcome_cohort(HostClock())
    config = ctx["runtime"].config
    require(config.environment == "test" and config.synthetic_providers, "synthetic only")
    return ctx


def sources(ctx, phase):
    from qa.test_ux_v4_analytics import auth
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    from tests.modules.analytics.test_ux5_remaining_product_gaps import _extended_service

    def get(path, actor="sales-supervisor", **extra):
        response = ctx["client"].get("/api/v1/analytics/" + path, headers=auth(actor),
                                     params={**ctx["period"], **extra})
        response.raise_for_status()
        return response.json()

    data = dict(summary=get("metrics"), records=get("metrics/rule_conversion_rate/records", group=GROUP, offset=0),
                economics=get("service-economics", "finance-operator"))
    if phase == "mature":
        service = _extended_service(ctx["runtime"], ctx["world"])
        args = ("2026-12-10", "2026-12-11", "module_data")
        sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
        finance = PERSONAS_BY_KEY["finance-operator"].principal()
        data["extended_service_only"] = dict(
            before_refund=service.records(sales, "rule_conversion_rate", *args, "2026-12-18T04:30:00Z", GROUP, 0, 20),
            records=service.records(sales, "rule_conversion_rate", *args, None, GROUP, 0, 20),
            economics=service.economics(finance, *args, None))
    return data


def validate_sources(world):
    outcomes = world["outcomes"]
    require(sorted(outcomes.values()) == sorted(["refunded", "declined", "unreachable", "application_failed",
                                                "uncontacted", "contacted"]), "wrong assignments")
    for phase, clock in CLOCKS.items():
        data = world[phase]
        for key in ("summary", "records", "economics"):
            body = data[key]
            require(body["period"] == dict(start="2026-12-10", end="2026-12-11", timezone="Asia/Taipei", as_of=clock)
                    and body["metric_version"] == "ux4-kpi-v2" and body["mode"] == "module_data", key)
        metric, = [m for m in data["summary"]["metrics"] if m["id"] == "rule_conversion_rate"]
        group, = metric["groups"]
        require(metric["source_version"] == data["records"]["source_version"] == "m10-source-generation-v1"
                and group["key"] == GROUP and group["observations"] == data["records"]["total"] == 6, phase)
        if phase == "early":
            require(group["pending"] == 6 and group["value"] is None and
                    {r["id"] for r in data["records"]["records"]} == set(outcomes), "immature")
        else:
            require(group["pending"] == 0 and group["numerator"] == "0" and group["denominator"] == "6", phase)
            population(data["records"]["records"], outcomes)
    ext = world["mature"]["extended_service_only"]
    for key in ("records", "before_refund"):
        rows = ext[key]["records"]
        population(rows, outcomes)
        expected = {i: "converted" if key == "before_refund" and o == "refunded" else o for i, o in outcomes.items()}
        require({r["id"]: r["outcome"] for r in rows} == expected, key)
    require(all(v["metric_version"] == EXTENDED for v in ext.values()), "extended version")
    cr = ext["economics"]["customer_results"]
    require(cr["value"] is None and not cr["sources"] and cr["state"] != "complete", "unknown replaced")
