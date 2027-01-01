"""Socket-free source controls and hosted-only S21.4 browser evidence."""
from decimal import Decimal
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
PRODUCT = "c0fdbf2e05f36f2b6aa9fe16201359bbd4086915"
EXTENDED = "ux5-analytics-policy-draft-v1+ux5-cost-classification-draft-v1:b889069d"
PROFILES = {"v4_published": "ux4-kpi-v2", "ux5_extended": EXTENDED}
DISABLED = "v4_published 擴充契約未啟用"
CLOCKS = {"early": "2026-12-10T05:00:00Z", "mature": "2026-12-18T06:00:00Z",
          "after": "2026-12-28T06:00:00Z"}
GROUP = "S01／online@offer-2026.11／1／2026-12／初次接觸／合成來源批次"
BASE = dict(start="2026-12-10", end="2026-12-11", as_of=CLOCKS["mature"])
OBSERVE = dict(observe_from="2026-12-19", observe_until="2026-12-20")
METRIC = "rule_conversion_rate"
PLAN = {
    "E01": ["成熟有效樣本未達規則門檻 3 筆。", "觀測 6 · 待結果 6", "不可計算"],
    "N01-1": [GROUP, "觀測 6 · 待結果 0", "成熟有效候選 6", "清除群組篩選"],
    "N01-3": ["共 6 筆授權紀錄", "M10 source_generation", "M10 source_assignment"],
    "N01-4": ["改善提案", "已確認改善工作"],
    "conflict": ["版本或來源不一致，請重新套用查詢。"],
    "unknown": ["結果未知", "以原提案查回並續辦"],
    "recover": ["已確認改善工作"],
    "E02": ["每戶服務成本", "不可計算", "尚缺完整成本清冊及可核對的同期有效服務戶。"],
    "dispatch": ["關閉資料缺口", "服務成本與貢獻", "派補資料來源", "資料責任人 UUID", "已建立補件工作"],
    "control": ["合成對帳情境 · 固定測試資料 · 公司制度待核定", "124.175 元", "已認列收入", "已退款"],
    "cost-drill": ["共 1 筆授權紀錄", "248.35 / 2", "MOCK"],
    "restricted": ["每戶服務成本", "124.175 元"],
    "denied": ["目前身分無權查看此資料。", "重試"],
    "replenished": ["客戶授權實績", "獨立預測", "服務貢獻"],
    "N01-2": ["已認列收入", "實收", "已退款", "共用研究", "履約", "服務貢獻", "客戶授權實績", "獨立預測"],
    "N01-5": ["兩期留存率", "兩期客訴率", "兩期已退款", "兩期淨服務貢獻", "全期間淨服務貢獻差額"],
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def binding(channel, run, tool):
    require(channel in ("chrome", "msedge") and re.fullmatch(r"[1-9][0-9]*-[1-9][0-9]*", run)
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


def observation_wave(ctx):
    from dataclasses import replace
    from datetime import datetime
    from uuid import uuid4
    from modules.crm.synthetic_sources import SyntheticSourceInputs
    from qa.test_ux_v4_crm import generate

    at = datetime.fromisoformat("2026-12-19T04:00:00Z")
    crm = ctx["world"].service("M10", "service")
    feed = SyntheticSourceInputs(ctx["world"], at)
    signals = [replace(sig, id=str(uuid4()), customer_id=str(uuid4()), consent_evidence_id=str(uuid4()))
               for sig in feed.signal_records.values() if sig.source == "S01"]
    feed.signal_records = {sig.id: sig for sig in signals}
    crm.source_inputs = feed
    crm._clock = lambda: at
    decisions = generate(ctx["seeder"], "S01").body["decisions"]
    return [d["opportunity_id"] for d in decisions]


def compare_control(ctx, record_id):
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    from modules.analytics.improvement_handoff import ImprovementHandoff, ImprovementWorkRecord, Selection
    from tests.modules.analytics.test_ux5_remaining_product_gaps import _extended_service

    sales = PERSONAS_BY_KEY["sales-supervisor"].principal()
    service = _extended_service(ctx["runtime"], ctx["world"])
    overview = service.view(sales, BASE["start"], BASE["end"], "module_data", BASE["as_of"])
    metric, = [m for m in overview["metrics"] if m["id"] == METRIC]
    group, = metric["groups"]
    selection = Selection(metric=METRIC, group=GROUP, record_id=record_id, **BASE)
    preview = ImprovementHandoff(service).preview(sales, selection.model_dump())
    work = ImprovementWorkRecord(
        work_id="control", tenant_id=str(sales.tenant_id), module="M10", owner_id=str(sales.actor_id),
        selection=selection, population_digest=preview.population_digest,
        baseline_value=group["value"], baseline_numerator=group["numerator"],
        baseline_denominator=group["denominator"], unit=metric["unit"], metric_version=overview["metric_version"],
        source_version=metric["source_version"], rule_versions=("S01@1.1",), target="0.5", **OBSERVE)

    class WorkPort:
        def read(self, principal, work_id):
            require(principal == sales and work_id == work.work_id, "wrong control work")
            return work

    handoff = ImprovementHandoff(service, work_port=WorkPort())
    request = dict(work_id=work.work_id, as_of=CLOCKS["after"])
    good = handoff.compare(sales, request)
    require(good.comparable and good.state == "comparable", str(good.reasons))
    require(good.baseline.population_digest == preview.population_digest != good.followup.population_digest,
            "comparison population mismatch")
    work = work.model_copy(update=dict(observe_until="2026-12-26"))
    bad = handoff.compare(sales, request)
    require(not bad.comparable and bad.state == "not_comparable" and any("長度" in r for r in bad.reasons),
            "unequal periods accepted")
    print("ImprovementHandoff.compare", good.state, "unequal", bad.state, flush=True)
    return good.model_dump(mode="json")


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
    if phase == "after":
        period = dict(period_start=OBSERVE["observe_from"], period_end=OBSERVE["observe_until"])
        # compare() uses the original as_of, even when read after the observation window.
        data["baseline_economics"] = get("service-economics", "finance-operator", as_of=BASE["as_of"])
        data["baseline_finance"] = get("metrics", "finance-operator", as_of=BASE["as_of"])
        data["observation"] = dict(
            finance=get("metrics", "finance-operator", **period),
            summary=get("metrics", **period),
            records=get("metrics/rule_conversion_rate/records", group=GROUP, offset=0, **period),
            economics=get("service-economics", "finance-operator", **period))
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
    profile = world["profile"]
    require(profile in PROFILES, "unknown contract profile")
    outcomes = world["outcomes"]
    require(sorted(outcomes.values()) == sorted(["refunded", "declined", "unreachable", "application_failed",
                                                "uncontacted", "contacted"]), "wrong assignments")
    ids = world["observation_ids"]
    require(not set(ids).intersection(outcomes), "reused observation")
    for phase in (*CLOCKS, "observation"):
        observation = phase == "observation"
        data = world["after"]["observation"] if observation else world[phase]
        start, end = ((OBSERVE["observe_from"], OBSERVE["observe_until"]) if observation
                      else (BASE["start"], BASE["end"]))
        clock = CLOCKS["after"] if observation else CLOCKS[phase]
        for key in ("summary", "records", "economics"):
            body = data[key]
            require(body["period"] == dict(start=start, end=end, timezone="Asia/Taipei", as_of=clock)
                    and body["metric_version"] == PROFILES[profile] and body["mode"] == "module_data",
                    f"{phase} {key} period/version/mode")
        for field in ("customer_results", "forecast"):
            money = data["economics"]
            require(isinstance(money.get(field), dict) if profile == "ux5_extended" else field not in money,
                    f"{phase} {profile} economics {field}")
        metric, = [m for m in data["summary"]["metrics"] if m["id"] == "rule_conversion_rate"]
        group, = metric["groups"]
        require(metric["unit"] == "ratio" and data["records"]["metric"] == METRIC, "metric")
        require(metric["source_version"] == data["records"]["source_version"] == "m10-source-generation-v1"
                and group["key"] == GROUP and group["observations"] == data["records"]["total"] == 6, phase)
        if phase == "early":
            require(group["pending"] == 6 and group["value"] is None and
                    {r["id"] for r in data["records"]["records"]} == set(outcomes), "immature")
        else:
            require(group["pending"] == 0 and group["numerator"] == "0" and group["denominator"] == "6", phase)
            require(group["state"] == "complete" and group["value"] == "0", "group result")
            rows = data["records"]["records"]
            population(rows, ids if observation else outcomes)
            require(all(r["group"] == GROUP and r["numerator"] == "0" and r["at"][:10] == start
                        for r in rows), "assignment dimension")
    ext = world["mature"]["extended_service_only"]
    for key in ("records", "before_refund"):
        rows = ext[key]["records"]
        population(rows, outcomes)
        expected = {i: "converted" if key == "before_refund" and o == "refunded" else o for i, o in outcomes.items()}
        require({r["id"]: r["outcome"] for r in rows} == expected, key)
    require(all(v["metric_version"] == EXTENDED for v in ext.values()), "extended version")
    cr = ext["economics"]["customer_results"]
    require(cr["value"] is None and not cr["sources"] and cr["state"] != "complete", "unknown replaced")


def write_evidence(name, row, exchanges, trace, outcomes):
    dispatch = name == "dispatch"
    endpoint = "/api/v1/analytics/" + ("data-gaps/dispatch" if dispatch else "improvements/submit")
    request, = [r for r in exchanges if r["path"] == endpoint and r["method"] == "POST"]
    payload = json.loads(request["body"])
    version = payload.get("expected_version")
    require(type(version) is int and version >= 0, "invalid expected_version")
    require(request.get("match") == f'"{version}"', "missing or wrong If-Match")
    require(request.get("key") and request["key"] == payload.get("idempotency_key"), "missing or wrong Idempotency-Key")
    require(request["actor"] == ("finance-operator" if dispatch else "sales-supervisor"), name)
    require(request.get("lost", False) == (name == "unknown"), "unexpected response loss")
    require(request["lookup"] == ("true" if name == "recover" else None), "wrong lookup mode")
    if dispatch:
        require(all(payload.get(k) == v for k, v in BASE.items()), "wrong gap period")
        require(payload.get("scope") == "economics" and payload.get("module") == "M14"
                and payload.get("owner_id") and payload.get("gap_summary") == "補同期成本清冊", "wrong gap")
    else:
        selection = payload.get("selection", {})
        record = selection.get("record_id")
        require(record in outcomes and selection == dict(BASE, metric=METRIC, group=GROUP, record_id=record),
                "wrong improvement selection")
        require(payload.get("module") == "M10" and all(payload.get(k) == v for k, v in OBSERVE.items()),
                "wrong improvement scope")
    if name in ("conflict", "unknown"):
        created, = [r for r in trace["http"] if r["step"] == "N01-4" and r["path"] == endpoint]
        original = json.loads(created["body"])
        require(created["status"] == 200 and created["response"]["state"] == "confirmed"
                and created["actor"] == request["actor"] and created["key"] != request["key"]
                and original["selection"] == payload["selection"], "wrong predecessor")
        if name == "conflict":
            require(version == original["expected_version"] and request["status"] in (409, 412)
                    and row["before"] == row["after"], "stale write")
            return
        require(version > original["expected_version"] and
                request["response"]["work_id"] != created["response"]["work_id"], "target not refreshed")
    result = request["response"]
    require(request["status"] == 200 and result["state"] == "confirmed" and result["work_id"], name)
    if name == "recover":
        first, = [r for r in trace["http"] if r.get("lost")]
        require(all(first.get(k) == request[k] for k in ("path", "actor", "body", "key", "match", "response"))
                and row["before"] == row["after"], "replay differs")
    else:
        require(set(row["after"]["outbox"]) > set(row["before"]["outbox"]), "no observed side effect")
    if name != "unknown":
        require(result["work_id"] in row["text"], "missing work receipt")


def denial(exchanges):
    requests = [r for r in exchanges if r["query"].get("period_start") == "2026-12-10"]
    require(len(requests) == 2 and all(
        r["method"] == "GET" and r["actor"] == "sales" and r["path"] == "/api/v1/analytics/metrics"
        and r["status"] == 403 and r["response"]["code"] == "ANALYTICS_ACCESS_DENIED"
        for r in exchanges), "denial or retry missing")
    require(requests[0]["query"] == requests[1]["query"]
            and requests[0]["correlation"] != requests[1]["correlation"], "wrong retry")


QUALITY = {"complaint_rate": "客訴率", "first_contact_resolution_rate": "一次解決率",
           "obligation_completion_rate": "服務義務完成率", "retention_rate": "留存率"}
FLOWS = {"recognized": "已認列收入", "collected": "實收", "refunded": "已退款", "commission_paid": "已付佣金"}
COSTS = {"direct_cost": "直接成本", "shared_cost": "共同分攤成本", "total_cost": "總成本", "contribution": "淨服務貢獻"}
PERIODS = (("baseline", "基期"), ("followup", "觀察期"))


def visible_lines(text):
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def comparison_missing(text, result):
    lines = visible_lines(text)
    issues = []
    sections = [i for i, line in enumerate(lines) if line.startswith(("基期 · ", "觀察期 · "))]
    for index, (side, label) in enumerate(PERIODS):
        block = []
        if len(sections) == 2 and lines[sections[index]].startswith(label + " · "):
            block = lines[sections[index]:sections[1] if index == 0 else None]
        period = result.get(side) or {}
        ledger = period.get("accounting") or {}
        for metric in ("retention_rate", "complaint_rate"):
            title = QUALITY[metric]
            values = [q for q in period.get("quality") or [] if q["metric"] == metric]
            rows = [line for line in block if line.startswith(title + " ")]
            if (not values or any(not all(q.get(k) for k in ("value", "numerator", "denominator", "source_version")) for q in values) or len(rows) != 1
                    or "未知" in rows[0] or not re.search(r"[0-9]%（", rows[0])):
                issues.append(label + title)
        for field, title in (("refunded", "已退款"), ("contribution", "淨服務貢獻")):
            if not ledger.get(field) or not any(re.search(title + r" -?[0-9,.]+ TWD$", line) for line in block):
                issues.append(label + title)
    if not result.get("contribution_delta") or not any(
            re.match(r"全期間淨服務貢獻差額 -?[0-9,.]+ TWD。", line) for line in lines):
        issues.append("全期間淨服務貢獻差額")
    return issues


def missing(row, result=None):
    text = row["text"]
    if row["id"] == "N01-5":
        text = row["comparison"]
        require(text in row["text"] and (not text or text.startswith("可比較 · 基期")), "wrong comparison scope")
        return comparison_missing(text, result or {})
    return [s for s in PLAN[row["id"]] if s not in text]


def accounting(money):
    from datetime import datetime, timedelta, timezone
    require(money["state"] == "complete" and money["contribution"] is not None
            and money["entries"] and money["allocations"] and money["policy_state"] in ("TBD", "approved"),
            "incomplete accounting")
    entries = set()
    taipei = timezone(timedelta(hours=8))  # Both fixed December 2026 periods
    cutoff = datetime.fromisoformat(money["period"]["as_of"])
    for field in ("entries", "allocations"):
        for row in money[field]:
            source = row["source"]
            require(all(isinstance(source.get(k), str) and source[k].strip()
                        for k in ("module", "id", "resource", "version", "at"))
                    and source["module"] != "MOCK" and (field == "allocations" or source["module"] == "M14"),
                    "wrong accounting source")
            at = datetime.fromisoformat(source["at"])
            require(at.tzinfo and at <= cutoff, "late accounting source")
            if field == "entries":
                day = at.astimezone(taipei).date().isoformat()
                require(money["period"]["start"] <= day < money["period"]["end"], "M14 entry outside period")
                entries.add(source["id"])
    require(Decimal(money["consolidated"]["recognized"]) - Decimal(money["total_cost"])
            == Decimal(money["contribution"]), "wrong contribution")
    return entries


def amount(value, ratio=False):
    # AnalyticsComparison.amount uses integer millionths, grouped in zh-TW.
    require(isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d{1,6})?", value), "invalid amount")
    whole, _, fraction = value.partition(".")
    units = int(whole + fraction.ljust(6, "0")) * (100 if ratio else 1)
    integer, remainder = divmod(abs(units), 1000000)
    return ("-" if units < 0 else "") + f"{integer:,}.{remainder:06}".rstrip("0").rstrip(".") + ("%" if ratio else "")


def finance_screen(row, money):
    table = row["finance_table"]
    require(table in row["text"] and table.startswith("項目\t全體\t"), "wrong finance table")
    values = {"實收": money["consolidated"]["collected"], "已認列收入": money["consolidated"]["recognized"],
              "已退款": money["consolidated"]["refunded"], "直接成本": money["direct_cost"],
              "共同分攤成本": money["shared_cost"], "總服務成本": money["total_cost"], "服務貢獻": money["contribution"]}
    for label, value in values.items():
        cells = [line.split("\t")[1] for line in table.splitlines() if line.startswith(label + "\t")]
        require(cells == [amount(value)], "wrong finance value " + label)


def ledger_digest(tenant, money, statement):
    evidence = dict(tenant=tenant, period=money["period"], version=statement, metric_version=money["metric_version"],
                    entries=money["entries"], allocations=money["allocations"])
    return hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def period_lines(label, period, summary, money, finance, tenant):
    for body in (money, finance):
        require(all(body[key] == summary[key] for key in ("period", "metric_version", "mode")), label + "帳務期間")
    cost, = [m for m in finance["metrics"] if m["id"] == "service_cost_per_customer"]
    statement = cost["source_version"]
    require(statement and statement.strip().lower() not in ("tbd", "unknown", "n/a")
            and money["policy_state"] == "approved" and not money["gaps"] and money["currency"] == "TWD",
            label + "成本清冊或政策")
    ledger = period["accounting"]
    fields = {key: money["consolidated"][key] for key in FLOWS}
    fields.update({key: money[key] for key in COSTS})
    require(ledger == dict(fields, currency="TWD", policy_state="approved", statement_version=statement,
                           gaps=[], evidence_digest=ledger_digest(tenant, money, statement)), label + "帳務來源不符")
    expected = []
    for metric in summary["metrics"]:
        if metric["id"] not in QUALITY:
            continue
        for group in metric["groups"] or [metric]:
            if group["state"] == "complete" and not group["pending"] and not group["gaps"]:
                require(metric["source_version"] and metric["source_version"].strip().lower() not in
                        ("tbd", "unknown", "n/a"), label + "品質來源版本")
                expected.append(dict(metric=metric["id"], group=group.get("key"), source_version=metric["source_version"],
                                     value=group["value"], numerator=group["numerator"], denominator=group["denominator"]))
    require(period["quality"] == expected, label + "品質來源不符")
    lines = [
        f"{label} · {period['start']} 至 {period['end']}（台北，迄日不含）",
        f"快照 {period['as_of']} · 群組 {period['group']} · 分子 / 分母 {amount(period['numerator'])} / {amount(period['denominator'])}",
        f"指標版本 {period['metric_version']} · 來源版本 {period['source_version']} · 規則 {'、'.join(period['rule_versions'])}",
        f"母體 {len(period['record_ids'])} 筆",
        f"全期間三鏈帳務 · 清冊 {statement} · 政策已核定",
    ]
    titles = FLOWS | COSTS
    for keys in (("recognized", "collected", "refunded"), ("direct_cost", "shared_cost", "total_cost"),
                 ("commission_paid", "contribution")):
        lines.append(" · ".join(f"{titles[key]} {amount(ledger[key])} TWD" for key in keys))
    lines.append("帳務證據摘要")
    for key, title in QUALITY.items():
        values = []
        for q in expected:
            if q["metric"] == key:
                amount(q["numerator"])
                amount(q["denominator"])
                require(Decimal(q["denominator"]) > 0, label + title)
                values.append(f"{q['group'] or ''} {amount(q['value'], True)}（{q['numerator']} / {q['denominator']}，來源 {q['source_version']}）".strip())
        lines.append(title + " " + (" ".join(values) or "未知"))
    return lines


def comparison_lines(row, result, world, created, mature):
    base, follow = result["baseline"], result["followup"]
    for period in (base, follow):
        require(re.fullmatch("[0-9a-f]{64}", period.get("population_digest") or ""), "invalid population digest")
    require(base["population_digest"] != follow["population_digest"], "reused population digest")
    for source in [created["response"], json.loads(created["body"])] + [
            r["response"] for r in mature["http"] if r["step"] == "N01-4" and r["status"] == 200
            and r["path"] == "/api/v1/analytics/improvements/preview"]:
        if "population_digest" in source:
            require(source["population_digest"] == base["population_digest"], "different original population")
    data = world["after"]
    obs = data["observation"]
    tenant = row["before"]["tenant"]
    original, = [item for item in mature["rows"] if item["id"] == "N01-4"]
    require(tenant and original["result"] == "passed" and original["after"]["tenant"] == tenant, "comparison tenant")
    require(base["accounting"]["statement_version"] == follow["accounting"]["statement_version"],
            "different cost statements")
    first = period_lines("基期", base, world["mature"]["summary"], data["baseline_economics"],
                         data["baseline_finance"], tenant)
    second = period_lines("觀察期", follow, obs["summary"], obs["economics"], obs["finance"], tenant)
    delta = result["contribution_delta"]
    displayed = amount(delta)
    require(Decimal(delta) == Decimal(obs["economics"]["contribution"]) -
            Decimal(data["baseline_economics"]["contribution"]), "wrong contribution delta")
    return [
        f"工作 {result['work_id']} · 原紀錄 {result['selection']['record_id']} · 來源 全部 · 服務 全部 · 規則篩選 全部",
        f"全期間淨服務貢獻差額 {displayed} TWD。單項指標不能代表整體改善成效。",
        *first, *second,
    ]


def validate_row(root, row, trace, world):
    name = row["id"]
    after = name in ("replenished", "N01-2", "N01-5")
    expected_phase = "after" if after else "early" if name == "E01" else "mature"
    require(trace["phase"] == expected_phase, "wrong step snapshot")
    if name in ("replenished", "N01-2") and world["profile"] == "v4_published":
        require(row["result"] == "failed" and row.get("reason") == DISABLED, name + " " + DISABLED)
    if row["result"] == "not_run":
        return
    images = {"png": name}
    extra = "snapshot" if after else "heading" if name == "N01-3" else None
    if extra and (extra in row or row["result"] == "passed"):
        images[extra] = name + "-" + extra
    for key, stem in images.items():
        png = root / (stem + ".png")
        require(row[key] == digest(png) and png.read_bytes()[:24] ==
                bytes.fromhex("89504e470d0a1a0a0000000d49484452000005a000000384"), "wrong screenshot " + stem)
    comparisons = [r for r in trace["http"] if r["step"] == name and r["path"] == "/api/v1/analytics/improvements/compare"]
    result = comparisons[0].get("response") if comparisons else None
    require(row["missing"] == missing(row, result), "missing assertions")
    if row["result"] != "passed":
        return
    require(not row["missing"] and row["controls"], name)
    exchanges = [r for r in trace["http"] if r["step"] == name]
    phase = trace["phase"]
    data = world[phase]

    def get(actor, path="metrics", status=200, mock=False, **params):
        query = dict(period_start="2026-12-10", period_end="2026-12-11", mode="module_data")
        if mock:
            query.update(period_start="2026-12-01", period_end="2027-01-01", mode="mock_reconciliation")
        if path != "metrics":
            query["as_of"] = CLOCKS[phase]
        hits = [r for r in exchanges if r["method"] == "GET" and r["path"] == "/api/v1/analytics/" + path
                and r["actor"] == actor and r["status"] == status and r["query"] == {**query, **params}]
        require(hits and hits[-1]["correlation"], "missing browser GET " + name)
        return hits[-1]["response"]

    sales, finance = "sales-supervisor", "finance-operator"
    if name in ("E01", "N01-1", "N01-3"):
        require(get(sales) == data["summary"], "different snapshot")
        for field, value in zip(("source", "offer", "rule"), GROUP.split("／")[:3]):
            require(any(k == field and v == value for k, _, v, _ in row["controls"]), field)
        if name == "N01-3":
            page = get(sales, "metrics/rule_conversion_rate/records", group=GROUP, offset="0")
            require(page == data["records"], "wrong drill")
            for record in page["records"]:
                require(all(s["id"] in row["text"] and s["version"] in row["text"]
                            for s in record["sources"]), "invisible source")
    elif name == "E02":
        money = get(finance, "service-economics")
        require(money == data["economics"] and money["state"] == "unavailable" and money["gaps"] and money["contribution"] is None, name)
    elif name == "control":
        money = get(finance, "service-economics", mock=True)
        require(money["total_cost"] == "800.01" and money["contribution"] == "4999.99"
                and money["consolidated"]["recognized"] == "5800" and money["consolidated"]["collected"] == "10200"
                and money["consolidated"]["refunded"] == "300" and len(money["allocations"]) == 5
                and all(r["source"]["module"] == "MOCK" for r in money["entries"] + money["allocations"]), name)
    elif name == "cost-drill":
        page = get(finance, "metrics/service_cost_per_customer/records", mock=True, group="online_model", offset="0")
        detail, = page["records"]
        require(detail["numerator"] == "248.35" and detail["denominator"] == "2"
                and [s["id"] for s in detail["sources"]] == ["model-1", "model-2", "shared-study-1",
                    "ai-invoice-1", "data-license-1", "platform-invoice-1"]
                and all(s["module"] == "MOCK" and s["id"] in row["text"] for s in detail["sources"]), name)
    elif name == "restricted":
        body = get("service-agent", mock=True)
        require(not body["can_view_economics"] and not any(m["can_drill"] for m in body["metrics"]
                if m["id"] == "service_cost_per_customer") and "shared-study-1" not in row["text"], name)
    elif name == "denied":
        denial(exchanges)
        require(get("sales", status=403)["code"] == "ANALYTICS_ACCESS_DENIED" and
                all(r["status"] == 403 for r in exchanges), name)
    elif name in ("N01-4", "dispatch", "conflict", "unknown", "recover"):
        if name == "dispatch":
            require(data["economics"]["state"] == "unavailable" and data["economics"]["gaps"]
                    and data["economics"]["contribution"] is None, "no cost gap")
        return write_evidence(name, row, exchanges, trace, world["outcomes"])
    elif name in ("N01-2", "replenished"):
        money = get(finance, "service-economics")
        require(money == data["economics"] and money["customer_results"]["value"] is None, name)
        accounting(money)
        if name == "N01-2":
            finance_screen(row, money)
    elif name == "N01-5":
        comparison, = comparisons
        mature = read(root / "mature.json")
        created, = [r for r in mature["http"] if r["step"] == "N01-4"
                    and r["path"] == "/api/v1/analytics/improvements/submit" and r["status"] == 200]
        result = comparison["response"]
        original = json.loads(created["body"])["selection"]
        require({key: value for key, value in result["selection"].items() if value is not None} == original,
                "different comparison selection")
        for side, snapshot in (("baseline", world["mature"]), ("followup", data["observation"])):
            period = result[side]
            page = snapshot["records"]
            require(all(period[key] == page["period"][key] for key in ("start", "end", "as_of"))
                    and period["group"] == GROUP and period["rule_versions"] == ["S01@1.1"]
                    and period["metric_version"] == page["metric_version"]
                    and period["source_version"] == page["source_version"]
                    and period["numerator"] == "0" and period["denominator"] == "6"
                    and sorted(period["record_ids"]) == sorted(r["id"] for r in page["records"]),
                    "different comparison population " + side)
        baseline = data["economics"]
        follow = data["observation"]["economics"]
        documents = accounting(follow)
        require(accounting(baseline).isdisjoint(documents)
                and accounting(data["baseline_economics"]).isdisjoint(documents), "reused M14 entry")
        require(baseline["policy_state"] == follow["policy_state"] and baseline["currency"] == follow["currency"]
                and result["policy_state"] == follow["policy_state"], "wrong accounting policy")
        require(get(sales) == data["summary"] and row["before"] == row["after"], "comparison snapshot")
        work = created["response"]["work_id"]
        require(created["actor"] == comparison["actor"] == sales and created["response"]["state"] == "confirmed"
                and comparison["method"] == "POST" and comparison["status"] == 200
                and json.loads(comparison["body"]) == dict(work_id=work, as_of=CLOCKS["after"])
                and result["comparable"] is True and result["state"] == "comparable"
                and result["work_id"] == work and result["as_of"] == CLOCKS["after"]
                and result["metric"] == json.loads(created["body"])["selection"]["metric"] == METRIC
                and result["unit"] == "ratio" and result["baseline_value"] == result["followup_value"] == "0"
                and result["delta"] == "0" and not result["reasons"], name)
        before, after_value, delta = (amount(result[key], True) for key in ("baseline_value", "followup_value", "delta"))
        prefix = f"可比較 · 基期 {before} → 觀察期 {after_value} · 差額 {delta}"
        if result.get("target_met") is not None:
            prefix += " · 指標已達標" if result["target_met"] else " · 指標未達標"
        require(visible_lines(row["comparison"]) == [prefix, *comparison_lines(row, result, world, created, mature)],
                "wrong comparison values")
        return
    else:
        raise ValueError(name)
    require(row["before"] == row["after"] and all(r["method"] == "GET" for r in exchanges), "side effect")


def verify(root, expected, fingerprint):
    try:
        return verify_files(root, expected, fingerprint)
    except KeyError as exc:
        raise ValueError(f"missing evidence field {exc.args[0]}") from exc
    except FileNotFoundError as exc:
        raise ValueError(f"missing evidence file {exc.filename}") from exc


def verify_files(root, expected, fingerprint):
    receipt = root / "receipt.json"
    require(digest(receipt) == fingerprint, "console digest")
    manifest = read(receipt)
    originals(root, manifest["files"])
    require(manifest["binding"] == expected, "wrong candidate or run")
    world = read(root / "world.json")
    require(world["binding"] == expected, "world binding")
    validate_sources(world)
    rows = []
    for phase, clock in CLOCKS.items():
        trace = read(root / (phase + ".json"))
        edge = expected["channel"] == "msedge"
        browser = trace["browser"]
        require(trace["profile"] == world["profile"] and trace["binding"] == expected and trace["clock"] == clock and trace["phase"] == phase
                and trace["platform"] == ("win32" if edge else "linux") and trace["headed"] is edge
                and browser["viewport"] == [1440, 900] and browser["locale"] == "zh-TW"
                and browser["zone"] == "Asia/Taipei" and not trace["errors"]
                and any(b["brand"] == ("Microsoft Edge" if edge else "Google Chrome")
                        and re.fullmatch(r"\d+(\.\d+){3}", b["version"]) for b in browser["brands"]), phase)
        for row in trace["rows"]:
            validate_row(root, row, trace, world)
            rows.append(row)
    inventory(rows, expected)
    require(rows == manifest["rows"], "summary mismatch")
    print("Verified original files and inventory", expected["channel"])
    return world, all(r["result"] == "passed" for r in rows)


def pair(left, right):
    a, b = left["binding"], right["binding"]
    require(a["channel"] == "chrome" and b == dict(a, channel="msedge"), "cross-run pair")
    require(left["profile"] == right["profile"], "different contract profiles")
    left_ids = set(left["outcomes"]).union(left["observation_ids"])
    right_ids = set(right["outcomes"]).union(right["observation_ids"])
    require(left_ids.isdisjoint(right_ids), "reused world")
    require(sorted(left["outcomes"].values()) == sorted(right["outcomes"].values()), "different populations")


def collect(root, expected, offline):
    import time_machine
    with time_machine.travel("2026-12-10T04:00:00Z") as tm:
        ctx = seed()
        world = dict(binding=expected, outcomes=ctx["outcomes"])
        server = None
        try:
            if not offline:
                import uvicorn
                sock = socket.socket()
                sock.bind(("127.0.0.1", 0))
                origin = "http://127.0.0.1:" + str(sock.getsockname()[1])
                server = uvicorn.Server(uvicorn.Config(ctx["app"], log_level="warning", access_log=False))
                thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
                thread.start()
            for phase, clock in CLOCKS.items():
                if phase == "after":
                    tm.move_to("2026-12-19T04:00:00Z", tick=False)
                    world["observation_ids"] = observation_wave(ctx)
                tm.move_to(clock, tick=False)
                if phase == "after" and offline:
                    control = compare_control(ctx, next(iter(world["outcomes"])))
                world[phase] = sources(ctx, phase)
                if phase == "early":
                    version = world[phase]["summary"]["metric_version"]
                    profiles = [p for p, v in PROFILES.items() if v == version]
                    require(profiles, "unknown metric version")
                    world["profile"] = profiles[0]
                    print("Contract profile", world["profile"], version, flush=True)
                if offline:
                    continue
                save(root / "world.json", world)
                spec = dict(python=sys.executable, binding=expected, profile=world["profile"], disabled=DISABLED, phase=phase, clock=clock, origin=origin, folder=str(root), plan=PLAN)
                result = subprocess.run(["node", HERE / "kpi.mjs"], input=json.dumps(spec).encode(), timeout=360)
                print(phase, "browser exit", result.returncode, flush=True)
                require(result.returncode == 0, "browser failure")
            validate_sources(world)
            print("S01 synthetic source controls passed", flush=True)
            if offline and sys.argv[2:] == ["--component"]:
                from qa.test_ux_v4_analytics import auth
                tm.move_to(CLOCKS["mature"], tick=False)
                finance = ctx["client"].get("/api/v1/analytics/metrics", headers=auth("finance-operator"),
                                            params=ctx["period"])
                finance.raise_for_status()
                fixture = dict(world["mature"], finance=finance.json(), comparison=control, python=sys.executable)
                subprocess.run(["node", HERE / "test_kpi.mjs", "--component"],
                               input=json.dumps(fixture).encode(), check=True, timeout=90)
        finally:
            if server:
                server.should_exit = True
                thread.join(15)
                sock.close()


README = "tools/ux5-kpi-evidence/README.md"
PREFIX = "KPI_RECORD "


def record_line(entry):
    return PREFIX + json.dumps(entry, separators=(",", ":"))


def parse_record(body):
    def unique(items):
        require(len(dict(items)) == len(items), "duplicate field")
        return dict(items)

    lines = body.splitlines()
    require(len(lines) == 2, "expected two browser records")
    entries = [json.loads(line, object_pairs_hook=unique) for line in lines]
    for channel, entry in zip(("chrome", "msedge"), entries):
        require(isinstance(entry, dict) and set(entry) == {"channel", "round", "tool", "product", "receipt", "rows"}
                and all(isinstance(v, str) for key, v in entry.items() if key != "rows"), "record schema")
        rows = entry["rows"]
        require(isinstance(rows, list) and len(rows) == len(PLAN), "step count")
        for name, row in zip(PLAN, rows):
            require(isinstance(row, list) and len(row) == 2 and row[0] == name
                    and row[1] in ("passed", "failed", "not_run"), "step mismatch")
        expected = binding(channel, entries[0]["round"], entries[0]["tool"])
        require(entry == dict(expected, receipt=entry["receipt"], rows=rows)
                and re.fullmatch("[a-f0-9]{64}", entry["receipt"]), "record binding")
    require(entries[0]["receipt"] != entries[1]["receipt"], "duplicate receipt")
    return entries


def followup(repo, head):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo).decode().strip()

    require(git("rev-parse", "HEAD") == head, "wrong checkout")
    body = git("show", f"{head}:{README}").replace("\r\n", "\n")
    blocks = re.findall(r"^```kpi-record\n(.*?)\n```$", body, re.M | re.S)
    require(len(blocks) == body.count("```kpi-record") == 1, "expected one record block")
    entries = parse_record(blocks[0])
    base = entries[0]["tool"]
    require(base != head and subprocess.run(["git", "merge-base", "--is-ancestor", base, head],
                                           cwd=repo).returncode == 0, "not a strict ancestor")
    require(git("diff", "--name-only", base, head) == README
            and git("log", "-m", "--format=", "--name-only", f"{base}..{head}", "--", ".",
                    f":(exclude){README}") == "", "changes outside README or empty diff")
    return entries


def check_log(log, entry):
    lines = [line.split(" ", 1)[1] for line in log.splitlines()
             if re.match(r"^\S+Z KPI_RECORD ", line)]
    require(lines == [record_line(entry)], "hosted record mismatch")


def hosted(entries):
    from urllib.request import Request, urlopen
    repo = os.environ["GITHUB_REPOSITORY"]

    def api(path):
        request = Request(f"https://api.github.com/repos/{repo}/actions/{path}")
        request.add_unredirected_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
        with urlopen(request, timeout=30) as response:
            return response.read().decode("utf8", "replace")

    run, attempt = entries[0]["round"].split("-")
    path = f"runs/{run}/attempts/{attempt}"
    meta = json.loads(api(path))
    tool = entries[0]["tool"]
    require(meta["head_sha"] == tool and meta["head_repository"]["full_name"] == repo
            and meta["path"] == ".github/workflows/ux5-kpi-evidence.yml" and meta["event"] == "pull_request"
            and meta["status"] == "completed" and str(meta["id"]) == run
            and str(meta["run_attempt"]) == attempt, "wrong hosted run")
    jobs = json.loads(api(path + "/jobs"))["jobs"]
    require(len(jobs) == 2, "missing hosted jobs")
    for os_name, entry in zip(("ubuntu", "windows"), entries):
        name = f"ux5-kpi-evidence ({os_name}-latest, {entry['channel']})"
        job, = [j for j in jobs if j["name"] == name and j["head_sha"] == tool]
        failed = [step["name"] for step in job["steps"] if step["conclusion"] == "failure"]
        incomplete = any(result != "passed" for _, result in entry["rows"])
        require(failed == (["Verify against console digest"] if incomplete else [])
                and job["conclusion"] == ("failure" if incomplete else "success"), "unexpected job result")
        check_log(api(f"jobs/{job['id']}/logs"), entry)


def decide(head):
    try:
        entries = followup(HERE.parents[1], head)
        hosted(entries)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        print("Full collection required:", error)
        return
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as summary:
        print(f"### README only. No product pass. Original tool {entries[0]['tool']} "
              f"run-attempt {entries[0]['round']}", file=summary)
        for entry in entries:
            for status in ("passed", "failed", "not_run"):
                names = [name for name, result in entry["rows"] if result == status]
                if status != "passed" and names:
                    print(f"::warning::{entry['channel']} {status} ({len(names)}) {', '.join(names)}")
                print(f"- {entry['channel']} {status} ({len(names)}): {', '.join(names)}", file=summary)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as output:
        print("record_only=true", file=output)


def main():
    mode, *args = sys.argv[1:]
    root = Path("kpi-evidence").resolve()
    if mode == "--comparison-missing":
        print(json.dumps(comparison_missing(*json.load(sys.stdin.buffer))))
        return
    if mode == "--decide":
        return decide(*args)
    if mode == "--verify":
        _, complete = verify(root, binding(*args[:3]), args[3])
        rows = read(root / "receipt.json")["rows"]
        line = record_line(dict(binding(*args[:3]), receipt=args[3],
                                rows=[[r["id"], r["result"]] for r in rows]))
        print(line, flush=True)
        # Surface the same synthetic verdict in the PR checks UI. README-only
        # followups still verify the original unannotated log line.
        print("::notice::" + line, flush=True)
        return require(complete, "incomplete UC-21-H")
    if mode == "--pair":
        run, tool, chrome, first, edge, second = args
        left, a = verify(Path(chrome), binding("chrome", run, tool), first)
        right, b = verify(Path(edge), binding("msedge", run, tool), second)
        pair(left, right)
        return require(a and b, "incomplete UC-21-H")
    offline = mode == "--sources"
    require(offline or mode == "--collect", "unknown mode")
    expected = None if offline else binding(*args)
    if not offline:
        require(os.getenv("GITHUB_ACTIONS") == "true", "hosted only")
        for directory, sha in ((HERE, expected["tool"]), (Path.cwd(), PRODUCT)):
            require(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=directory).decode().strip() == sha,
                    "checkout mismatch")
        root.mkdir()
    sys.path[:0] = [str(Path.cwd()), str(Path("apps/api/src").resolve()), str(Path("tests/e2e/ux5_uat").resolve())]
    from run import environment
    env = environment()
    os.environ.clear()
    os.environ.update(env, LONGHAO_ADMIN_ROOT=str(Path("apps/admin/dist").resolve()))
    try:
        collect(root, expected, offline)
    finally:
        if not offline:
            rows = []
            for phase in CLOCKS:
                path = root / (phase + ".json")
                if path.exists():
                    rows.extend(read(path)["rows"])
            for row in rows:
                print(row["id"], row["result"], row.get("reason", ""))
            save(root / "receipt.json", dict(binding=expected, files=files(root), rows=rows))
            print("Receipt SHA256", digest(root / "receipt.json"), flush=True)


if __name__ == "__main__":
    main()
