import json
import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import run_kpi as k


def proposal():
    return dict(selection=dict(k.BASE, metric=k.METRIC, group=k.GROUP, record_id="a"),
                module="M10", **k.OBSERVE)


class Receipt(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.binding = k.binding("chrome", "123-1", "a"*40)
        self.rows = [dict(id=name, binding=self.binding, result="not_run", reason="fixture unavailable",
                          assertions=list(checks)) for name, checks in k.PLAN.items()]

    def test_inventory_is_closed_even_on_failure(self):
        k.inventory(self.rows, self.binding)
        for rows in (self.rows[:-1], self.rows + self.rows[:1], self.rows[::-1]):
            with self.assertRaises(ValueError):
                k.inventory(rows, self.binding)
        for field in ("product", "tool", "round", "channel"):
            rows = copy.deepcopy(self.rows)
            rows[0]["binding"] = dict(self.binding, **{field: "b"*40})
            with self.assertRaises(ValueError):
                k.inventory(rows, self.binding)
        self.rows[0]["assertions"].pop()
        with self.assertRaises(ValueError):
            k.inventory(self.rows, self.binding)

    def test_population(self):
        ids = list("abcdef")
        records = [dict(id=i, denominator="1", sources=[
            dict(module="M10", resource=r, id=i, version="S01@1.1" if r=="source_generation" else "offer-2026.11")
            for r in ("source_assignment", "source_generation")]) for i in ids]
        k.population(records, ids)
        for corrupt in [records[:-1], records[:-1]+records[:1], records+records[:1]]:
            with self.assertRaises(ValueError):
                k.population(corrupt, ids)
        records[0]["sources"][0]["module"] = "MOCK"
        with self.assertRaises(ValueError):
            k.population(records, ids)

    def test_originals(self):
        file = self.root / "E01.png"
        file.write_bytes(b"original")
        manifest = k.files(self.root)
        k.originals(self.root, manifest)
        file.write_bytes(b"replacement")
        with self.assertRaises(ValueError):
            k.originals(self.root, manifest)
        file.unlink()
        with self.assertRaises(ValueError):
            k.originals(self.root, manifest)

    def test_pair(self):
        a = dict(binding=self.binding, profile="ux5_extended", outcomes={"a": "declined"}, observation_ids=["c"])
        b = dict(binding=dict(self.binding, channel="msedge"), profile=a["profile"], outcomes={"b": "declined"}, observation_ids=["d"])
        k.pair(a, b)
        for other in (a, dict(b, outcomes=a["outcomes"]), dict(b, observation_ids=["a"]), dict(b, binding=dict(b["binding"], round="123-2"))):
            with self.assertRaises(ValueError):
                k.pair(a, other)

    def test_replay(self):
        original = dict(lookup=None, path="/api/v1/analytics/improvements/submit", actor="sales-supervisor",
                        body=json.dumps(dict(proposal(), expected_version=1, idempotency_key="test-key-01")),
                        match='"1"', key="test-key-01", lost=True, method="POST", status=200,
                        response=dict(state="confirmed", work_id="test-work"))
        trace = dict(http=[original])
        row = dict(text="已確認改善工作 test-work", before={"count":1}, after={"count":1})
        replay = dict(original, lost=False, lookup="true")
        k.write_evidence("recover", row, [replay], trace, list("abcdef"))
        for key in ("body", "key", "match", "actor"):
            with self.assertRaises(ValueError):
                k.write_evidence("recover", row, [dict(replay, **{key:"changed"})], trace, list("abcdef"))
        with self.assertRaises(ValueError):
            k.write_evidence("recover", dict(row, after={"count":2}), [replay], trace, list("abcdef"))

    def test_writes(self):
        import json
        endpoint = "/api/v1/analytics/"
        confirmed = dict(state="confirmed", work_id="work-1")
        first = dict(lookup=None, step="N01-4", path=endpoint+"improvements/submit", method="POST",
                     actor="sales-supervisor", key="first", match='"1"', status=200,
                     response=confirmed, body=json.dumps(dict(expected_version=1, idempotency_key="first",
                                                            **proposal())))
        trace = dict(http=[first])
        before = dict(outbox=["e"])
        row = dict(text="work-1", before=before, after=dict(outbox=["e","new"]))
        for name in ("dispatch", "conflict", "unknown"):
            request = dict(first, step=name, key=name)
            payload = dict(json.loads(first["body"]), idempotency_key=name)
            evidence = row
            if name == "dispatch":
                request.update(path=endpoint+"data-gaps/dispatch", actor="finance-operator")
                payload = dict(expected_version=1, idempotency_key=name, scope="economics", **k.BASE,
                               module="M14", owner_id="test-owner", gap_summary="補同期成本清冊")
            elif name == "conflict":
                request.update(status=409, response=dict(code="CONFLICT"))
                evidence = dict(row, after=before)
            else:
                request.update(match='"2"', lost=True, response=dict(confirmed, work_id="work-2"))
                payload.update(expected_version=2)
            request.update(body=json.dumps(payload))
            k.write_evidence(name, evidence, [request], trace, list("abcdef"))
            for change in (dict(actor="sales"), dict(key=None), dict(match=None), dict(status=500),
                           dict(lost=name!="unknown"), dict(match='"9"')):
                with self.subTest(name=name, change=change), self.assertRaises(ValueError):
                    k.write_evidence(name, evidence, [dict(request, **change)], trace, list("abcdef"))
            with self.assertRaises(ValueError):
                k.write_evidence(name, dict(evidence, after=row["after"] if name=="conflict" else before),
                                 [request], trace, list("abcdef"))
            bad = dict(scope="forecast") if name=="dispatch" else dict(expected_version=2 if name=="conflict" else 1)
            altered = dict(payload, **bad)
            with self.assertRaises(ValueError):
                k.write_evidence(name, evidence, [dict(request, body=json.dumps(altered),
                                  match=f'"{altered["expected_version"]}"')], trace, list("abcdef"))
        del first["match"]
        with self.assertRaisesRegex(ValueError, "If-Match"):
            k.write_evidence("N01-4", row, [first], trace, list("abcdef"))

    def test_quality_only_in_comparison(self):
        result = "可比較 · 基期 0 → 觀察期 1 · 差額 1"
        row = dict(id="N01-5", text="退款完成時間 留存 客訴 貢獻 " + result, comparison=result)
        self.assertEqual(len(k.missing(row)), 9)
        unknown = result + "\n客訴率 未知\n留存率 未知\n收入、退款、成本與淨服務貢獻未知"
        self.assertEqual(k.missing(dict(row, text=unknown, comparison=unknown)), k.missing(row))
        with self.assertRaises(ValueError):
            k.missing(dict(row, comparison=result+" 留存 客訴 退款 貢獻"))

    def test_denied_requires_distinct_retry(self):
        first = dict(method="GET", path="/api/v1/analytics/metrics", actor="sales", status=403,
                     response=dict(code="ANALYTICS_ACCESS_DENIED"), query=dict(period_start="2026-12-10"),
                     correlation="initial")
        retry = dict(first, correlation="retry")
        k.denial([first, retry])
        for rows in ([first], [first, first], [first, dict(retry, status=200)], [first, dict(retry, actor="sales-supervisor")]):
            with self.assertRaises(ValueError):
                k.denial(rows)


class Record(unittest.TestCase):
    def setUp(self):
        import subprocess
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)

        def git(*args):
            return subprocess.check_output(
                ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", *args],
                cwd=self.repo).decode().strip()

        self.git = git
        git("init", "-q")
        self.path = self.repo / "tools/ux5-kpi-evidence/README.md"
        self.path.parent.mkdir(parents=True)
        self.a = self.commit("baseline")
        self.rows = [[name, "failed" if i == 0 else "not_run" if i == 1 else "passed"]
                     for i, name in enumerate(k.PLAN)]
        self.entries = [dict(k.binding(channel, "123-1", self.a), receipt=digit*64, rows=self.rows)
                        for channel, digit in (("chrome", "1"), ("msedge", "2"))]

    def commit(self, body, newline="\n"):
        self.path.write_bytes(body.replace("\n", newline).encode())
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_readme_followup(self):
        import json
        body = "baseline\n```kpi-record\n" + "\n".join(map(json.dumps, self.entries)) + "\n```\n"
        head = self.commit(body, "\r\n")
        self.assertEqual(k.followup(self.repo, head), self.entries)
        head = self.commit(body + "LF")
        self.assertEqual(k.followup(self.repo, head), self.entries)
        with self.assertRaises(ValueError):
            k.followup(self.repo, self.a)
        (self.repo / "other").write_text("changed")
        self.commit(body)
        (self.repo / "other").unlink()
        head = self.commit(body + "more")
        with self.assertRaises(ValueError):
            k.followup(self.repo, head)

    def test_closed_record(self):
        import json
        left, right = self.entries
        for bad in [dict(right, rows=self.rows[:-1]), dict(right, rows=self.rows + self.rows[:1]),
                    dict(right, rows=[["E01", "skip"], *self.rows[1:]]), left,
                    dict(right, product="c"*40), dict(right, tool="b"*40), dict(right, round="123-2"),
                    dict(right, receipt="abc"), dict(right, extra=1), dict(right, rows={"passed": 16})]:
            with self.assertRaises(ValueError):
                k.parse_record(json.dumps(left) + "\n" + json.dumps(bad))
        lines = "\n".join(map(json.dumps, self.entries))
        for bad in [lines.splitlines()[0], lines + "\n" + lines, lines.replace('{', '{"round":"123-1",', 1)]:
            with self.assertRaises(ValueError):
                k.parse_record(bad)

    def test_original_log_binding(self):
        entry = self.entries[0]
        log = "2026-12-28T22:50:21.6066154Z " + k.record_line(entry)
        k.check_log(log, entry)
        for bad in ["", log + "\n" + log, log.replace("failed", "passed"), log.replace("1"*64, "3"*64)]:
            with self.assertRaises(ValueError):
                k.check_log(bad, entry)


class CompleteReceipt(unittest.TestCase):
    """Only verifier fixtures. Image headers stand in for files, never browser evidence."""
    @classmethod
    def setUpClass(cls):
        import os
        import sys
        import time_machine
        from unittest.mock import patch
        root = Path(os.environ.get("KPI_PRODUCT_ROOT", k.HERE.parents[1]))
        sys.path[:0] = [str(root), str(root/"apps/api/src"), str(root/"tests/e2e/ux5_uat")]
        from run import environment
        with patch.dict(os.environ, environment(), clear=True):
            from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
            from longhao_platform.types import utc_now
            from modules.analytics.domain import DEFAULT_POLICY, UX5_EXTENDED_POLICY
            from tests.modules.analytics import test_ux5_remaining_product_gaps as gaps

            finance = PERSONAS_BY_KEY["finance-operator"].principal()
            cls.outputs = {}
            for start, end in ((k.BASE["start"], k.BASE["end"]),
                               (k.OBSERVE["observe_from"], k.OBSERVE["observe_until"])):
                with time_machine.travel(start+"T04:00:00Z") as tm:
                    runtime, _, client, world, seeder = gaps.subflow._make_runtime_and_seeder(None)
                    at = utc_now()
                    services, _, _ = gaps.subflow._seed_three_chain_postings(seeder, world, at)
                    period = dict(period_start=start, period_end=end)
                    gaps._seed_cost_statement(world, services, period, at, "cost-"+start)
                    port = gaps.SyntheticWorldCostStatementPort(lambda: world)
                    tm.move_to(k.CLOCKS["after"], tick=False)
                    for policy in (DEFAULT_POLICY, UX5_EXTENDED_POLICY):
                        for phase, clock in k.CLOCKS.items():
                            if start != k.BASE["start"] and phase != "after":
                                continue
                            service = gaps._extended_service(runtime, world, policy=policy,
                                cost_port=port if phase == "after" else None)
                            cls.outputs[policy.contract_profile, start, phase] = service.economics(
                                finance, start, end, "module_data", clock)
                    client.close()

    def setUp(self):
        self.build("ux5_extended")

    def build(self, profile, edge=False):
        self.profile = profile
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.binding = k.binding("msedge" if edge else "chrome", "123-1", "a"*40)
        self.api = "/api/v1/analytics/"
        self.traces = {phase: dict(profile=self.profile, phase=phase, clock=clock, binding=self.binding, platform="linux",
            headed=False, errors=[], browser=dict(viewport=[1440, 900], locale="zh-TW", zone="Asia/Taipei",
            brands=[dict(brand="Google Chrome", version="1.2.3.4")]), http=[], rows=[])
            for phase, clock in k.CLOCKS.items()}
        if edge:
            for trace in self.traces.values():
                trace.update(platform="win32", headed=True)
                trace["browser"]["brands"][0]["brand"] = "Microsoft Edge"
        ids = "ABCDEFGHIJKL" if edge else "abcdefghijkl"
        outcomes = dict(zip(ids[:6], ["refunded", "declined", "unreachable", "application_failed",
                                      "uncontacted", "contacted"]))
        self.world = dict(binding=self.binding, profile=self.profile, outcomes=outcomes, observation_ids=list(ids[6:]))
        for phase in k.CLOCKS:
            self.world[phase] = self.snapshot(phase, outcomes)
        self.world["after"]["observation"] = self.snapshot("after", self.world["observation_ids"], True)
        rows = self.world["mature"]["records"]["records"]
        self.world["mature"]["extended_service_only"] = dict(
            records=dict(metric_version=k.EXTENDED, records=[dict(r, outcome=outcomes[r["id"]]) for r in rows]),
            before_refund=dict(metric_version=k.EXTENDED, records=[
                dict(r, outcome="converted" if r["id"] == ids[0] else outcomes[r["id"]]) for r in rows]),
            economics=self.outputs["ux5_extended", k.BASE["start"], "mature"])
        # Synthetic complete comparison only. The pinned role cannot obtain this combined evidence.
        data = self.world["after"]
        data["economics"]["policy_state"] = "approved"
        data["baseline_economics"] = copy.deepcopy(data["economics"])
        data["baseline_economics"]["period"] = self.world["mature"]["summary"]["period"]
        for snapshot, money, container, key in (
                (self.world["mature"], data["baseline_economics"], data, "baseline_finance"),
                (data["observation"], data["observation"]["economics"], data["observation"], "finance")):
            money.update(policy_state="approved", direct_cost="360", shared_cost="540.01")
            money["consolidated"]["commission_paid"] = "0"
            container[key] = dict(snapshot["summary"], metrics=[dict(id="service_cost_per_customer", source_version="cost-v1")])
            for metric, value, numerator in (("complaint_rate", "0.1", "1"), ("retention_rate", "0.8", "8")):
                snapshot["summary"]["metrics"].append(dict(id=metric, value=value, numerator=numerator,
                    denominator="10", state="complete", pending=0, gaps=[], groups=[], source_version="quality-v1"))
        self.posts = {}
        for name in k.PLAN:
            self.step(name)

    def snapshot(self, phase, ids, observation=False):
        early = phase == "early"
        start, end = ("2026-12-19", "2026-12-20") if observation else ("2026-12-10", "2026-12-11")
        money = copy.deepcopy(self.outputs[self.profile, start, phase])
        env = dict(period=dict(start=start, end=end, timezone="Asia/Taipei", as_of=k.CLOCKS[phase]),
                   metric_version=money["metric_version"], mode="module_data")
        source = "m10-source-generation-v1"
        group = dict(key=k.GROUP, observations=6, pending=6 if early else 0, state="complete",
                     value=None if early else "0", numerator="0", denominator="6")
        metric = dict(id=k.METRIC, groups=[group], source_version=source, unit="ratio")
        rows = [dict(id=i, at=start+"T04:00:00Z", group=k.GROUP, numerator="0", denominator="1", sources=[
            dict(module="M10", resource="source_generation", id=start, version="S01@1.1"),
            dict(module="M10", resource="source_assignment", id=i, version="offer-2026.11")]) for i in ids]
        return dict(summary=dict(env, metrics=[metric]), economics=money,
                    records=dict(env, records=rows, source_version=source, metric=k.METRIC, total=6))

    def step(self, name):
        phase = "early" if name == "E01" else "after" if name in ("replenished","N01-2","N01-5") else "mature"
        trace = self.traces[phase]
        data = self.world[phase]
        sales, finance = "sales-supervisor", "finance-operator"
        controls = [[key, "", val, False] for key, val in zip(("source","offer","rule"), k.GROUP.split("／"))]
        row = dict(id=name, binding=self.binding, result="passed", assertions=k.PLAN[name],
                   text=" ".join(k.PLAN[name]), missing=[], controls=controls, before=dict(outbox=[], tenant="test"), after=dict(outbox=[], tenant="test"))
        trace["rows"].append(row)

        def image(key, suffix):
            path = self.root / (name+suffix+".png")
            path.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d49484452000005a000000384")+name.encode())
            row[key] = k.digest(path)

        def get(response, actor=sales, path="metrics", mock=False, status=200, **params):
            query = dict(period_start="2026-12-10", period_end="2026-12-11", mode="module_data", **params)
            if mock:
                query.update(period_start="2026-12-01", period_end="2027-01-01", mode="mock_reconciliation")
            if path != "metrics":
                query["as_of"] = k.CLOCKS[phase]
            trace["http"].append(dict(step=name, actor=actor, path=self.api+path, method="GET", query=query,
                correlation=str(len(trace["http"])), status=status, response=copy.deepcopy(response)))

        image("png", "")
        if phase == "after":
            image("snapshot", "-snapshot")
        if name in ("E01","N01-1","N01-3","N01-5"):
            get(data["summary"])
        if name == "N01-3":
            image("heading", "-heading")
            get(data["records"], sales, "metrics/rule_conversion_rate/records", group=k.GROUP, offset="0")
            for record in data["records"]["records"]:
                for ref in record["sources"]:
                    row["text"] += " "+ref["id"]+" "+ref["version"]
        elif name in ("E02","replenished","N01-2"):
            get(data["economics"], finance, "service-economics")
            if name == "N01-2" and self.profile == "ux5_extended":
                money = data["economics"]
                values = [("實收", "109,200"), ("已認列收入", "104,000"), ("已退款", "0"),
                          ("直接成本", money["direct_cost"]), ("共同分攤成本", money["shared_cost"]),
                          ("總服務成本", "900.01"), ("服務貢獻", "103,099.99")]
                row["finance_table"] = "項目\t全體\t各鏈" + "".join(f"\n{key}\t{value}" for key, value in values)
                row["text"] += "\n" + row["finance_table"]
            if phase == "after" and self.profile == "v4_published":
                row.update(result="failed", reason=k.DISABLED, text="服務貢獻")
                row["missing"] = k.missing(row)
        elif name == "control":
            mock = dict(source=dict(module="MOCK"))
            get(dict(total_cost="800.01", contribution="4999.99", entries=[mock], allocations=[mock]*5,
                     consolidated=dict(recognized="5800", collected="10200", refunded="300")),
                finance, "service-economics", True)
        elif name == "cost-drill":
            ids = ["model-1","model-2","shared-study-1","ai-invoice-1","data-license-1","platform-invoice-1"]
            row["text"] += " ".join(ids)
            get(dict(records=[dict(numerator="248.35", denominator="2", sources=[dict(module="MOCK", id=i) for i in ids])]),
                finance, "metrics/service_cost_per_customer/records", True, group="online_model", offset="0")
        elif name == "restricted":
            get(dict(can_view_economics=False, metrics=[dict(id="service_cost_per_customer", can_drill=False)]),
                "service-agent", mock=True)
        elif name == "denied":
            for _ in range(2):
                get(dict(code="ANALYTICS_ACCESS_DENIED"), "sales", status=403)
        elif name in ("N01-4","conflict","unknown","recover","dispatch","N01-5"):
            key = "unknown" if name == "recover" else name
            version = 2 if key == "unknown" else 1
            path = "improvements/submit"
            payload = dict(proposal(), expected_version=version, idempotency_key=key)
            payload["selection"]["record_id"] = next(iter(self.world["outcomes"]))
            result = dict(state="confirmed", work_id="work-"+key)
            if name == "N01-4":
                result["population_digest"] = "a"*64
            if name == "dispatch":
                path = "data-gaps/dispatch"
                payload = dict(k.BASE, scope="economics", module="M14", owner_id="owner",
                               gap_summary="補同期成本清冊", expected_version=1, idempotency_key=key)
            if name == "N01-5":
                path = "improvements/compare"
                payload = dict(work_id="work-N01-4", as_of=k.CLOCKS["after"])
                result = dict(payload, state="comparable", comparable=True, metric=k.METRIC, unit="ratio",
                              baseline_value="0", followup_value="0", delta="0", reasons=[])
                result["selection"] = json.loads(self.posts["N01-4"]["body"])["selection"]
                result["policy_state"] = "approved"
                result["contribution_delta"] = "0"
                lines = ["可比較 · 基期 0% → 觀察期 0% · 差額 0%",
                         f"工作 work-N01-4 · 原紀錄 {result['selection']['record_id']} · 來源 全部 · 服務 全部 · 規則篩選 全部",
                         "全期間淨服務貢獻差額 0 TWD。單項指標不能代表整體改善成效。"]
                for side, label, snapshot, money in (
                        ("baseline", "基期", self.world["mature"], data["baseline_economics"]),
                        ("followup", "觀察期", data["observation"], data["observation"]["economics"])):
                    page = snapshot["records"]
                    quality = [dict(metric=m["id"], group=None, value=m["value"], numerator=m["numerator"],
                                    denominator="10", source_version="quality-v1") for m in snapshot["summary"]["metrics"][1:]]
                    ledger = dict(currency="TWD", recognized="104000", collected="109200", refunded="0",
                                  commission_paid="0", direct_cost="360", shared_cost="540.01", total_cost="900.01",
                                  contribution="103099.99", policy_state="approved", statement_version="cost-v1", gaps=[],
                                  evidence_digest=k.ledger_digest("test", money, "cost-v1"))
                    result[side] = dict(page["period"], group=k.GROUP, rule_versions=["S01@1.1"],
                                        metric_version=page["metric_version"], source_version=page["source_version"],
                                        quality=quality, accounting=ledger, population_digest=("a" if side=="baseline" else "b")*64,
                                        numerator="0", denominator="6", record_ids=[r["id"] for r in page["records"]])
                    period = page["period"]
                    lines.extend([
                        f"{label} · {period['start']} 至 {period['end']}（台北，迄日不含）",
                        f"快照 {period['as_of']} · 群組 {k.GROUP} · 分子 / 分母 0 / 6",
                        f"指標版本 {page['metric_version']} · 來源版本 {page['source_version']} · 規則 S01@1.1",
                        "母體 6 筆", "全期間三鏈帳務 · 清冊 cost-v1 · 政策已核定",
                        "已認列收入 104,000 TWD · 實收 109,200 TWD · 已退款 0 TWD",
                        "直接成本 360 TWD · 共同分攤成本 540.01 TWD · 總成本 900.01 TWD",
                        "已付佣金 0 TWD · 淨服務貢獻 103,099.99 TWD", "帳務證據摘要",
                        "客訴率 10%（1 / 10，來源 quality-v1）", "一次解決率 未知", "服務義務完成率 未知",
                        "留存率 80%（8 / 10，來源 quality-v1）"])
                row["comparison"] = row["text"] = "\n".join(lines)
            if name in ("dispatch","N01-4","unknown"):
                row["after"]["outbox"].append(key)
            if name == "conflict":
                result = dict(code="CONFLICT")
            elif name != "unknown":
                row["text"] += " "+result["work_id"]
            self.posts[name] = dict(step=name, method="POST", path=self.api+path, actor=finance if name=="dispatch" else sales,
                key=key, match=f'"{version}"', body=json.dumps(payload), status=409 if name=="conflict" else 200,
                lost=name=="unknown", lookup="true" if name=="recover" else None, response=result)
            trace["http"].append(self.posts[name])

    def seal(self):
        k.save(self.root/"world.json", self.world)
        for phase, trace in self.traces.items():
            k.save(self.root/(phase+".json"), trace)
        path = self.root/"receipt.json"
        k.save(path, dict(binding=self.binding, files=k.files(self.root),
                          rows=[row for trace in self.traces.values() for row in trace["rows"]]))
        return k.digest(path)

    def verify(self):
        return k.verify(self.root, self.binding, self.seal())[1]

    def test_pair_cli(self):
        import sys
        from unittest.mock import patch

        chrome, digest = self.root, self.seal()
        self.build("ux5_extended", edge=True)

        def check():
            args = ["run_kpi.py", "--pair", "123-1", "a"*40, str(chrome), digest, str(self.root), self.seal()]
            with patch.object(sys, "argv", args):
                k.main()

        check()
        for field, value in (("product", "04403c090d633c0a865cdd1f23fa7d3928461351"),
                             ("tool", "b"*40), ("round", "124-1"), ("round", "123-2")):
            with self.subTest(field=field, value=value), patch.dict(self.binding, {field:value}):
                with self.assertRaisesRegex(ValueError, "wrong candidate or run"):
                    check()
        with patch.dict(self.traces["after"], binding=dict(self.binding, round="123-2")):
            with self.assertRaisesRegex(ValueError, "after"):
                check()
        for image in ("E01.png", "N01-3-heading.png", "N01-5-snapshot.png"):
            path = self.root/image
            content = path.read_bytes()
            path.unlink()
            with self.assertRaisesRegex(ValueError, "missing evidence file"):
                check()
            path.write_bytes(content)

    def test_published(self):
        self.build("v4_published")
        self.assertIs(self.verify(), False)
        for row in self.traces["after"]["rows"][:2]:
            self.reject(row, result="passed")
            self.reject(row, reason="unknown")
        self.reject(self.world["early"]["economics"], customer_results={})

    def test_profiles(self):
        self.reject(self.world["mature"]["summary"], metric_version="ux4-kpi-v2")
        self.reject(self.traces["early"], profile="v4_published")
        for field in ("customer_results", "forecast", "snapshot", "png"):
            obj = self.world["after"]["economics"] if field in ("customer_results", "forecast") else self.traces["after"]["rows"][1]
            value = obj.pop(field)
            with self.assertRaisesRegex(ValueError, field):
                self.verify()
            obj[field] = value

    def test_complete(self):
        self.assertEqual(len(k.PLAN), 16)
        self.assertIs(self.verify(), True)

    def reject(self, obj, **changes):
        original = obj.copy()
        with self.subTest(change=changes):
            try:
                obj.update(changes)
                with self.assertRaises(ValueError):
                    self.verify()
            finally:
                obj.clear()
                obj.update(original)

    def test_write_scopes(self):
        self.reject(self.posts["recover"], lookup=None)
        self.reject(self.posts["unknown"], lookup="true")
        for step in ("dispatch","N01-4"):
            post = self.posts[step]
            body = json.loads(post["body"])
            for key in k.BASE:
                changed = copy.deepcopy(body)
                (changed if step == "dispatch" else changed["selection"])[key] = k.BASE[key].replace("2026","2025")
                self.reject(post, body=json.dumps(changed))
        for key, value in (("metric","renewal_rate"), ("group","S05"), ("record_id","g")):
            self.reject(post, body=json.dumps(dict(body, selection=dict(body["selection"], **{key:value}))))
        for key in ("module","observe_from","observe_until"):
            self.reject(post, body=json.dumps(dict(body, **{key:"M13" if key=="module" else "2026-12-26"})))

    def test_visible_values(self):
        _, finance, compare = self.traces["after"]["rows"]
        for label in ("基期", "觀察期", "差額"):
            bad = compare["comparison"].replace(label+" 0%", label+" 99%")
            self.reject(compare, text=bad, comparison=bad)
        self.reject(finance, text=" ".join(k.PLAN["N01-2"]), finance_table="")
        for value in ("104,000", "900.01", "103,099.99"):
            self.reject(finance, text=finance["text"].replace(value, "1"),
                        finance_table=finance["finance_table"].replace(value, "1"))

    def test_entry_periods(self):
        baseline = self.world["after"]["economics"]
        follow = self.world["after"]["observation"]["economics"]
        self.reject(follow, entries=baseline["entries"], allocations=baseline["allocations"])
        ref = follow["entries"][0]["source"]
        self.reject(ref, id=baseline["entries"][0]["source"]["id"])
        self.reject(ref, at="2026-12-19T16:00:00Z")
        self.reject(ref, at="2026-12-18T15:59:59Z")

    def test_comparison_evidence(self):
        from unittest.mock import patch
        row = self.traces["after"]["rows"][-1]
        result = self.posts["N01-5"]["response"]
        unknown = row["comparison"].replace("10%（1 / 10，來源 quality-v1）", "未知").replace(
            "80%（8 / 10，來源 quality-v1）", "未知").replace("0 TWD", "未知").replace("103,099.99 TWD", "未知")
        empty = dict(result, contribution_delta=None)
        for side in ("baseline", "followup"):
            empty[side] = dict(result[side], quality=[], accounting=None)
        self.assertEqual(len(k.comparison_missing(unknown, empty)), 9)
        for variant in (empty, dict(empty, contribution_delta="-99999"),
                        dict(empty, baseline=dict(empty["baseline"], quality=[
                            dict(result["baseline"]["quality"][0], value="0.9", numerator="9")]))):
            with patch.dict(self.posts["N01-5"], response=variant):
                self.reject(row, comparison=unknown, text=unknown)
        for a, b in (("0 / 6", "5 / 9"), ("10%", "90%"), ("已退款 0", "已退款 5"),
                     ("差額 0 TWD", "差額 -99,999 TWD"), ("2026-12-19", "2026-12-20"),
                     ("S01@1.1", "S01@2.1"), ("quality-v1", "quality-v2"), ("103,099.99", "未知")):
            bad = row["comparison"].replace(a, b)
            self.reject(row, comparison=bad, text=bad)
        self.reject(result, contribution_delta="-99999")
        with patch.dict(result, contribution_delta="-99999"):
            bad = row["comparison"].replace("差額 0 TWD", "差額 -99,999 TWD")
            self.reject(row, text=bad, comparison=bad)
        with patch.dict(result["baseline"]["quality"][0], value="0.9", numerator="9"):
            bad = row["comparison"].replace("10%（1 /", "90%（9 /", 1)
            self.reject(row, text=bad, comparison=bad)
        self.reject(result["followup"], population_digest="a"*64)
        self.reject(self.posts["N01-4"]["response"], population_digest="c"*64)
        for side in ("baseline", "followup"):
            period = result[side]
            for change in (dict(population_digest="bad"), dict(population_digest=None), dict(quality=[]), dict(accounting=None)):
                self.reject(period, **change)
            self.reject(period["quality"][0], value="0.9")
            self.reject(period["quality"][1], value=None)
            self.reject(period["accounting"], refunded=None)
            self.reject(period["accounting"], contribution="100")
        self.reject(self.world["mature"]["summary"]["metrics"][1], value="0.9")
        self.reject(self.world["after"]["baseline_economics"]["consolidated"], refunded="9")

    def test_comparison(self):
        post = self.posts["N01-5"]
        self.reject(post, actor="finance-operator")
        self.reject(post["response"]["selection"], record_id="b")
        for side in ("baseline", "followup"):
            self.reject(post["response"][side], record_ids=list("abcdef") if side == "followup" else list("ghijkl"))
            self.reject(post["response"][side], rule_versions=["S01@2.1"])
        created = self.posts["N01-4"]
        wrong = json.loads(created["body"])
        wrong["selection"].update(metric="renewal_rate", group="S05")
        post["response"]["metric"] = "renewal_rate"
        self.reject(created, body=json.dumps(wrong))
        post["response"]["metric"] = k.METRIC
        old = dict(json.loads(post["body"]), as_of=k.CLOCKS["mature"])
        self.reject(post, body=json.dumps(old), response=dict(post["response"], **old))
        for key, value in (("metric","renewal_rate"), ("unit","TWD"), ("as_of",k.CLOCKS["mature"]),
                           ("work_id","other"), ("followup_value","1"), ("policy_state","TBD")):
            self.reject(post["response"], **{key:value})
        obs = self.world["after"]["observation"]
        self.reject(obs["records"], metric_version="other")
        self.reject(obs["records"], source_version="other")
        self.reject(obs["records"]["records"][0], id="a")
        self.reject(obs["records"]["records"][0]["sources"][0], version="S01@2.1")
        self.reject(obs["economics"], policy_state="TBD")
        for key in ("entries","allocations"):
            self.reject(obs["economics"][key][0]["source"], module="MOCK")
            self.reject(obs["economics"][key][0]["source"], version="")
            self.reject(obs["economics"][key][0]["source"], at="2027-01-01T00:00:00Z")
