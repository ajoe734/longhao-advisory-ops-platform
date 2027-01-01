import asyncio
import hashlib
import json
from pathlib import Path
import re
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib

import run_match as rm

PREVIOUS_PRODUCT = "562b9208c53ce31f21b87e36b9c8174ebcdab7f2"  # PR #727


class ProductBindingTests(unittest.TestCase):
    def setUp(self):
        self.sources = {
            name: (rm.HERE / name).read_text(encoding="utf-8")
            for name in ("match.mjs", "test_match.mjs", "README.md")
        }
        workflow = rm.HERE.parents[1] / ".github/workflows/ux5-match-windows.yml"
        self.sources["workflow"] = workflow.read_text(encoding="utf-8")
        # Older receipts, tool commits and reproduction commands belong to DEV-24.
        self.sources["README.md"] = self.sources["README.md"].split("## DEV-24 接回 UX5-MATCH", 1)[0]

    def check_bindings(self, sources, product, catalog):
        self.assertRegex(product, r"^[0-9a-f]{40}$")
        self.assertEqual(catalog, product)
        # These checks run before dependency installation on Windows. Only inspect
        # job-level env blocks, never a postgres service, a checkout or a step.
        workflow = sources["workflow"]
        jobs = re.findall(r"^  (ux5-match-[\w-]+):\n(.*?)(?=^  \S|\Z)", workflow, re.M | re.S)
        pins = []
        for job, block in jobs:
            env = re.findall(r"^    env:\n((?:      .+\n)+)", block, re.M)
            self.assertEqual(len(env), 1, job)
            for key, value in re.findall(r"^      ((?:PRODUCT|CATALOG)_SHA): (.+)$", env[0], re.M):
                pins.append((job, key, value))
        self.assertCountEqual(pins, [
            ("ux5-match-windows", "PRODUCT_SHA", product),
            ("ux5-match-linux-operational", "PRODUCT_SHA", product),
            ("ux5-match-catalog-junction", "PRODUCT_SHA", product),
            ("ux5-match-catalog-junction", "CATALOG_SHA", product),
        ])
        self.assertEqual(re.findall(r'assert\.equal\(binding\.product_sha, "([^"]+)"\)', sources["match.mjs"]), [product])
        self.assertEqual(re.findall(r'const binding = \{ product_sha: "([^"]+)"', sources["test_match.mjs"]), [product])

        current = sources["README.md"]
        self.assertEqual(re.findall(r"（`(PRODUCT_SHA|CATALOG_SHA)`）：`([^`]+)`（(.+)）", current), [
            ("PRODUCT_SHA", product, "PR #756 合併版"), ("CATALOG_SHA", product, "與產品同版"),
        ])
        commands = re.findall(r"run_match\.py (verify[\w-]*) (.*)", current.replace("\\\n", " "))
        self.assertEqual([(cmd, re.findall(r"--(product|catalog)-sha (\S+)", args)) for cmd, args in commands], [
            ("verify", [("product", product)]),
            ("verify-operational", [("product", product)]),
            ("verify-catalog-junction", [("product", product), ("catalog", product)]),
        ])

    def test_current_product_bindings(self):
        self.check_bindings(self.sources, rm.PRODUCT_SHA, rm.CATALOG_SHA)

    def test_each_pin_rejects_previous_and_unrelated_products(self):
        self.check_bindings(self.sources, rm.PRODUCT_SHA, rm.CATALOG_SHA)
        for bad in (PREVIOUS_PRODUCT, "f" * 40):
            for key in ("product", "catalog"):
                pins = dict(product=rm.PRODUCT_SHA, catalog=rm.CATALOG_SHA)
                pins[key] = bad
                with self.subTest(pin=key, bad=bad), self.assertRaises(AssertionError):
                    self.check_bindings(self.sources, **pins)
            for name, count in (("workflow", 4), ("match.mjs", 1), ("test_match.mjs", 1), ("README.md", 6)):
                source = self.sources[name]
                matches = list(re.finditer(rm.PRODUCT_SHA, source))
                self.assertEqual(len(matches), count, name)
                for match in matches:
                    changed = source[:match.start()] + bad + source[match.end():]
                    with self.subTest(file=name, offset=match.start(), bad=bad), self.assertRaises(AssertionError):
                        self.check_bindings({**self.sources, name: changed}, rm.PRODUCT_SHA, rm.CATALOG_SHA)


def make_png(width: int = 1440, height: int = 900) -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes((width * 3 + 1) * height)))
        + chunk(b"IEND", b"")
    )


def write_junit(path: Path, cases: list[tuple[str, str, str]]) -> str:
    suite = ET.Element("testsuite", name="suite", tests=str(len(cases)))
    for cls, name, outcome in cases:
        tc = ET.SubElement(suite, "testcase", classname=cls, name=name)
        if outcome == "failed":
            ET.SubElement(tc, "failure", message="boom")
        elif outcome == "errors":
            ET.SubElement(tc, "error", message="err")
        elif outcome == "skipped":
            ET.SubElement(tc, "skipped", message="skip")
    data = ET.tostring(suite, encoding="utf-8", xml_declaration=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


class FixtureLoopTests(unittest.TestCase):
    def test_windows_selector_loop_scoped_and_linux_unchanged(self):
        class Config:
            def get_loop_factory(self):
                return asyncio.new_event_loop

        cfg = Config()
        with rm.fixture_loop(Config, "linux"):
            self.assertIs(cfg.get_loop_factory(), asyncio.new_event_loop)
        with self.assertRaisesRegex(RuntimeError, "boom"):
            with rm.fixture_loop(Config, "win32"):
                self.assertIs(cfg.get_loop_factory(), asyncio.SelectorEventLoop)
                raise RuntimeError("boom")
        self.assertIs(cfg.get_loop_factory(), asyncio.new_event_loop)


class ManifestTests(unittest.TestCase):
    def test_manifest_valid_and_rejects_missing_or_duplicate(self):
        parsed = rm.manifest()
        self.assertEqual(list(parsed), rm.ROWS)
        self.assertTrue(json.dumps(parsed, ensure_ascii=False))
        doc = (rm.HERE / "README.md").read_text(encoding="utf-8")
        line = next(l for l in doc.splitlines() if l.startswith("|S03.1-eligible|"))
        for bad in (doc.replace(line, ""), doc.replace(line, line + "\n" + line)):
            with self.assertRaises(ValueError):
                rm.parse_manifest(bad)
        bad_empty = doc.replace(line, line.rsplit("|", 2)[0] + "|``|")
        with self.assertRaises(ValueError):
            rm.parse_manifest(bad_empty)

    def test_manifest_rejects_removed_required_assertions(self):
        doc = (rm.HERE / "README.md").read_text(encoding="utf-8")
        for target in (
            "不合適的服務,",
            "leveraged_fx,",
            "逾期未重評 1,",
            "逾期未重評 1,目前匹配結果與原案評估不符",
            "投資期限：要求 至少 12 個月／客戶 尚未回答",
        ):
            with self.subTest(removed=target):
                if target == "逾期未重評 1,目前匹配結果與原案評估不符":
                    bad = doc.replace(target, "逾期未重評 1")
                else:
                    bad = doc.replace(target, "", 1)
                self.assertNotEqual(bad, doc)
                with self.assertRaises(ValueError):
                    rm.parse_manifest(bad)


class ReceiptVerificationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.tool_sha = "a" * 40
        self.png_bytes = make_png(1440, 900)
        self.png_sha = hashlib.sha256(self.png_bytes).hexdigest()
        self.binding = {
            "product_sha": rm.PRODUCT_SHA,
            "tool_sha": self.tool_sha,
            "channel": "msedge",
            "run_id": "ci-123-1",
            "attempt": "1",
            "tenant_id": rm.TENANT_ID,
            "scope": "full",
        }
        self.browser = {
            "brand": "Microsoft Edge",
            "version": "131.0.2903.51",
            "viewport": [1440, 900],
            "locale": "zh-TW",
            "timezone": "Asia/Taipei",
            "lang": "zh-Hant",
        }
        spec = rm.manifest()
        base_url = "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching"
        self.phases = []
        self.world_phases = {}
        for phase_id in rm.PHASES:
            shots = []
            for row_id in rm.ROWS:
                if spec[row_id]["phase"] != phase_id:
                    continue
                drawer_set = spec[row_id]["drawer_assertions"]
                for text in spec[row_id]["assertions"]:
                    fname = f"{phase_id}-{row_id}-{len(shots)}.png"
                    (self.folder / fname).write_bytes(self.png_bytes)
                    is_drawer = text in drawer_set
                    shots.append({
                        "row_id": row_id,
                        "file": fname,
                        "sha256": self.png_sha,
                        "expected": text,
                        "actual": f"畫面顯示：{text}",
                        "lang": "zh-Hant",
                        "visible": True,
                        "viewport": [1440, 900],
                        "horizontal_overflow": False,
                        "drawer_open": is_drawer,
                        "root_inert": is_drawer,
                        "box": {"x": 20, "y": 40, "width": 300, "height": 30},
                    })
            writes = []
            requests = []
            origin = "http://127.0.0.1:8000/api/v1"
            for w_idx, (suffix, action, outcome) in enumerate(rm.EXPECTED_PHASE_WRITES_FULL[phase_id]):
                payload = {"action": action}
                if suffix == "/clarification":
                    payload["reason"] = "合成"
                if action == "propose_service_handling":
                    payload.update(reason="合成續行原服務建議", contract_id="contract-b", handling="continue")
                w = {"method": "POST", "url": base_url + suffix, "match": '"2"',
                     "key": f"portfolio-matching:{phase_id}-{w_idx}"}
                if phase_id == rm.PHASES[-1]:
                    old = w_idx in (0, 3)
                    w.update(key="portfolio-matching:" + ("a" if old else "b"), match='"4"' if old else '"7"')
                    payload["reason"] = "合成未知結果原鍵重播" if old else "合成新版未知結果原鍵重播"
                w["body"] = json.dumps(payload, ensure_ascii=False)
                if outcome == "FAILED":
                    w["failure"] = "net::ERR_CONNECTION_RESET"
                else:
                    w.update(status=outcome, replayed="true" if phase_id == rm.PHASES[-1] else "false")
                writes.append(w)

            world = self._make_world_phase(phase_id)
            self.world_phases[phase_id] = world
            subject = world["subject"]
            newer = dict(subject, id="a2", version=3)
            entries = []
            transitions = world["transitions"] = []
            phase = {"id": phase_id, "subject": dict(subject), "result": "passed", "readiness_checked": True,
                     "writes": writes, "requests": requests, "shots": shots, "errors": [], "entries": entries}
            if phase_id in ("phase_1_eligible", "phase_8_recovery_unknown"):
                phase["denial"] = dict(detail=False, case_controls=False, case_data=False)
            self.phases.append(phase)

            def get(url, status=200, **fields):
                requests.append(dict(method="GET", url=url, status=status, **fields))
                return len(requests) - 1

            def view(ref="a1", version=4, evaluation=3, stale=False):
                return dict(version=version, evaluation_version=evaluation, assessment_ref=ref,
                            stale=stale, state="needs_review" if stale else "no_match")

            def enter(source, target, current, switch=False):
                info = {"id": target["id"], "source": source, "input": "c1",
                        "route": "#/suitability/assessments/" + target["id"], "etag": f'"{target["version"]}"'}
                if source == "reload":
                    info["navigation"] = "reload"
                else:
                    path = "/customers/c1/360"
                    if source == "application":
                        path = "/applications/app1/suitability-assessments"
                        info["position"] = 1
                    info["list"] = get(origin + path, assessment_ids=["a0", target["id"]])
                info["detail"] = get(origin + "/suitability-assessments/" + target["id"], etag=info["etag"], **target)
                info["staff"] = get(base_url, **current)
                if switch:
                    info["switch"] = dict(other="c2", disabled=True, returned="c1", old_actions=0, end=len(requests))
                entries.append(info)

            for shot in shots:
                if shot["expected"] == "原案客戶":
                    target = subject if phase_id == rm.PHASES[0] else newer
                    shot["actual"] = f'原案客戶 c1 · 適合度評估 {target["id"]}（版本 {target["version"]}）'
            initial = view(stale=phase_id == rm.PHASES[0])
            enter("360", subject, initial, phase_id == rm.PHASES[0])
            history = base_url + "?evaluation_version=1"
            proof = {"version": 1, "before": "d" * 64, "after": "d" * 64}
            if phase_id == "phase_1_eligible":
                world["extra"]["other_customer_id"] = "c2"
                enter("application", subject, initial, True)
                get(base_url, **initial)
                writes[0].update(view("a1", 5, 4), state="eligible", match='"4"')
                requests.append(dict(writes[0]))
                get(history)
                get(origin + "/customers/c1/available-services")
                enter("360", subject, view())
                get(origin + "/suitability-assessments/a1", 403)
                enter("360", subject, view())
                get(history)
                transitions.extend([
                    dict(action="member_select", status=200, handoff_id="handoff-old-1", portfolio_refs=["model-a"]),
                    dict(action="pause_model_a"), dict(action="verify_old_handoff_invalidated"),
                    dict(action="member_select", status=200, handoff_id="new", prior_handoff_id="handoff-old-1",
                         portfolio_refs=["model-b"]),
                ])
                phase.update(unchanged_disabled=True, filtered=["model-a", "model-b"],
                             pause=dict(proof, stale=False, filtered=["model-b"]),
                             drawer_scroll={"start": {"scroll": 0, "gap": 0}, "end": {"scroll": 100, "gap": 0}})
            elif phase_id == "phase_4_source_failure":
                requests.append(dict(writes[0]))
                get(base_url, 503)
                get(base_url)
                requests.append(dict(writes[1]))
            elif phase_id == "phase_5_impact":
                phase.update(history=proof, before_refresh={"writes": 0, "disabled": True, "request_index": len(requests)})
                get(base_url)
                requests.append(dict(writes[0]))
                get(base_url + "/contract-impact?previous_version=1&current_version=2")
                requests.append(dict(writes[1]))
                get(history)
                get(origin + "/work-items")
            elif phase_id == "phase_6_upgrade_denied":
                get(base_url + "/clarification")
                get(base_url + "/contract-impact?previous_version=3&current_version=4")
            elif phase_id == "phase_8_recovery_unknown":
                requests.append(dict(writes[0]))
                get(base_url, **view("a1", 5, 3))
                enter("360", newer, view("a2", 7, 5))
                requests.append(dict(writes[1]))
                latest = view("a2", 8, 5)
                get(base_url, **latest)
                get(base_url, 403, correlation_id="synthetic-denial")
                refusal = next(s for s in shots if s["expected"] == "參考代碼：")
                refusal["actual"] = "請洽授權人員接手。參考代碼：synthetic-denial"
                enter("reload", newer, latest)
                get(base_url, **latest)
                requests.append(dict(writes[2]))
                get(base_url, **latest)
                for source in ("360", "reload"):
                    enter(source, subject, latest)
                    get(base_url + "?evaluation_version=3", **view("a1", 8, 3))
                get(base_url, **latest)
                get(base_url + "?evaluation_version=3", **view("a1", 8, 3))
                requests.append(dict(writes[3]))
                phase["pending_keys"] = [[writes[0]["key"], writes[1]["key"]], [writes[0]["key"]], []]
                world.update(commands=[], events=[], audits=[])

                def effects(version, runs, n):
                    return dict(version=version, runs=runs, receipts=n, judgements=n, activity=version-1,
                                audits=version-1, events=version-1)

                for i, (name, version, run) in enumerate([("original_replay", 5, 3), ("replay_check", 8, 5)]):
                    if i:
                        transitions.append(dict(action="second_no_match", replacement=newer))
                    transitions.extend([dict(action="checkpoint", effects=effects(version-1, run, i)),
                                        dict(action="checkpoint", effects=effects(version, run, i+1))])
                    w = writes[i]
                    phase[name] = dict(auth_revoked_post_count=0,
                        lost=dict(w, upstream_status=200, upstream_replayed="false", version=version, evaluation_version=run),
                        replay=dict(writes[3-i], version=version, evaluation_version=run))
                    world["commands"].append(dict(key_sha256=rm.sha256_bytes(w["key"].encode()), mode="judgement",
                        actor_id="reviewer", version=version, evaluation_version=run,
                        action=["confirm_no_match", json.loads(w["body"])["reason"], None, None]))
                    world["audits"].append(dict(actor_id="reviewer", result="succeeded", reason="confirm_no_match", version=version))
                    world["events"].append(dict(sequence=version-1, type="portfolio_matching.action_recorded",
                        action="confirm_no_match", evaluation_version=run, version=version))
                world["effects"] = effects(8, 5, 2)
                world["counts"].update(world["effects"])
                transitions.extend([dict(action="set_revoke_reviewer", revoked=b) for b in (True, False)])
                transitions.append(dict(action="checkpoint", effects=effects(8, 5, 2)))
            else:
                action, idx, outcome = rm.REPLACEMENTS[phase_id]
                transitions.append(dict(action=action, replacement=newer))
                requests.extend(dict(w) for w in writes[:idx])
                changed = view("a2", 7, 4, True)
                get(base_url, **changed)
                phase["blocked"] = dict(changed, old_actions=0, writes=idx, end=len(requests))
                enter("360", newer, changed)
                writes[idx].update(view("a2", 8, 5), state=outcome, match='"7"')
                requests.extend(dict(w) for w in writes[idx:])
        self.limitations = [dict(item) for item in rm.KNOWN_LIMITATIONS]

    def _make_world_phase(self, phase_id: str) -> dict[str, object]:
        subject = {
            "id": "a1",
            "application_id": "app1",
            "customer_id": "c1",
            "tenant_id": rm.TENANT_ID,
            "version": 2,
            "questionnaire_version": "m03-suitability-questionnaire-v1",
            "rule_version": "m03-suitability-rule-v1",
        }
        base_contracts = [
            {"contract_id": "contract-a", "version": 2, "status": "effective"},
            {"contract_id": "contract-b", "version": 2, "status": "effective"},
        ]
        base_entitlements = [
            {"contract_id": "contract-a", "service_code": "RESEARCH_ACCESS", "state": "active", "version": 1},
            {"contract_id": "contract-b", "service_code": "model_signal_subscription", "state": "active", "version": 1},
        ]
        wp: dict[str, object] = {
            "phase_id": phase_id,
            "subject": dict(subject),
            "extra": {},
            "counts": {"runs": 2, "clarifications": 1, "judgements": 3, "receipts": 1, "overdue_notices": 0},
            "contracts": [dict(c) for c in base_contracts],
            "entitlements": [dict(e) for e in base_entitlements],
            "contract_work_items": [],
            "non_contract_operator_handling_items": [],
            "overdue_notices": [],
        }
        if phase_id == "phase_1_eligible":
            wp["extra"] = {
                "old_handoff_id": "handoff-old-1",
                "old_handoff_check": {
                    "old_handoff_id": "handoff-old-1",
                    "member_handoff_id": None,
                    "member_candidates": ["model-b"],
                    "checkout_status": 409,
                    "checkout_code": "match_handoff_unavailable",
                    "select_paused_status": 409,
                    "select_paused_code": "matching_selection_ineligible",
                },
            }
        elif phase_id == "phase_3_no_match":
            wp["extra"] = {"correction_id": "corr-1"}
        elif phase_id == "phase_5_impact":
            wp["extra"] = {
                "model_b_contract_id": "contract-b",
                "contracts_before_proposal": [dict(c) for c in base_contracts],
                "contracts_after_proposal": [dict(c) for c in base_contracts],
                "entitlements_before_proposal": [dict(e) for e in base_entitlements],
                "entitlements_after_proposal": [dict(e) for e in base_entitlements],
            }
            wp["contract_work_items"] = [
                {
                    "work_item_id": "matching-handling:contract-b",
                    "title": "契約處理建議・續行原服務",
                    "reason": "第 2 次評估・合成續行原服務建議",
                }
            ]
        elif phase_id == "phase_6_upgrade_denied":
            wp["extra"] = {"upgrade_application_id": "upgrade-app-1"}
        elif phase_id == "phase_7_overdue":
            wp["counts"]["overdue_notices"] = 1
            wp["overdue_notices"] = [
                {
                    "state": "sent",
                    "suspended_scope": "new_matching_recommendations",
                    "continuing_services": ["RESEARCH_ACCESS"],
                    "policy_status": "TBD",
                }
            ]
            wp["extra"] = {
                "old_handoff_id": "handoff-ov-1",
                "overdue_verification": {
                    "overdue_notices_status": 200,
                    "member_overdue_notices_status": 200,
                    "overdue_notice_count": 1,
                    "notice_state": "sent",
                    "suspended_scope": "new_matching_recommendations",
                    "continuing_services": ["RESEARCH_ACCESS"],
                    "policy_status": "TBD",
                    "member_handoff_id": None,
                    "old_handoff_checkout_status": 409,
                    "old_handoff_checkout_code": "match_handoff_unavailable",
                    "select_paused_status": 409,
                    "select_paused_code": "matching_selection_ineligible",
                },
                "post_renewal_handoff_check": {
                    "old_handoff_id": "handoff-ov-1",
                    "member_handoff_id": None,
                    "member_candidates": ["model-a", "model-b"],
                    "checkout_status": 409,
                    "checkout_code": "match_handoff_unavailable",
                },
            }
        elif phase_id == "phase_8_recovery_unknown":
            wp["counts"] = {"runs": 1, "clarifications": 0, "judgements": 1, "receipts": 1, "overdue_notices": 0}
        return wp

    def _write_and_verify(
        self,
        *,
        rows=None,
        allow_item_failures=False,
        world_phases=None,
        phases=None,
        scope="full",
    ):
        binding = dict(self.binding, scope=scope)
        active_phases = self.phases if phases is None else phases
        active_world_phases = self.world_phases if world_phases is None else world_phases
        world = json.dumps({"binding": binding, "phases": active_world_phases}, ensure_ascii=False).encode("utf-8")
        (self.folder / "match-world.json").write_bytes(world)
        trace = {
            "binding": binding,
            "browser": self.browser,
            "headed": True, "platform": "win32",
            "world_sha256": hashlib.sha256(world).hexdigest(),
            "known_limitations": self.limitations,
            "phases": active_phases,
            "rows": rm.compute_rows(active_phases, scope=scope) if rows is None else rows,
        }
        raw = json.dumps(trace, ensure_ascii=False).encode("utf-8")
        (self.folder / "receipt.json").write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        return rm.verify_receipt(
            self.folder,
            channel="msedge",
            product_sha=binding["product_sha"],
            tool_sha=self.tool_sha,
            run_id="ci-123-1",
            attempt="1",
            digest=digest,
            scope=scope,
            allow_item_failures=allow_item_failures,
        )

    def test_rejects_self_consistent_wrong_product(self):
        for product in (PREVIOUS_PRODUCT, "f" * 40):
            self.binding["product_sha"] = product
            with self.subTest(product=product), self.assertRaisesRegex(ValueError, "wrong product SHA"):
                self._write_and_verify()
            with self.subTest(receipt=product), self.assertRaisesRegex(ValueError, "binding mismatch"):
                rm.verify_receipt(self.folder, channel="msedge", product_sha=rm.PRODUCT_SHA,
                                  tool_sha=self.tool_sha, run_id="ci-123-1", attempt="1",
                                  digest=rm.sha256_file(self.folder / "receipt.json"))

    def test_rejects_missing_or_inconsistent_interaction_evidence(self):
        first, risk = self.phases[0], self.phases[4]
        for obj, key, value in [
            (first, "unchanged_disabled", False), (first["pause"], "stale", True),
            (first["pause"], "filtered", ["model-a", "model-b"]),
            (first["drawer_scroll"]["end"], "scroll", 0), (first["drawer_scroll"]["start"], "gap", 20),
            (risk["history"], "after", "a" * 64), (risk["before_refresh"], "writes", 1),
            (risk, "requests", risk["requests"][1:]), (first, "pause", None),
        ]:
            old = obj[key]
            obj[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self._write_and_verify()
            obj[key] = old

    def test_dev24_rejects_missing_original_and_wrong_assessment(self):
        # DEV-23 accepted a complete-looking trace without either source or the matching reference.
        first = self.phases[0]
        with self.subTest("neither entry"), self.assertRaises(ValueError):
            self._write_and_verify(phases=[dict(first, entries=[]), *self.phases[1:]])
        with self.subTest("wrong matching assessment"), self.assertRaises(ValueError):
            staff = next(r for r in first["requests"] if r["url"].endswith("/portfolio-matching"))
            staff["assessment_ref"] = "other-assessment"
            self._write_and_verify()

    def test_denial_requires_concealed_case_in_both_roles(self):
        for phase in (self.phases[0], self.phases[-1]):
            clean = phase["denial"]
            for bad in (None, {}, *(dict(clean, **{key: True}) for key in clean)):
                phase["denial"] = bad
                with self.subTest(phase=phase["id"], denial=bad), self.assertRaisesRegex(ValueError, "conceal"):
                    rm.verify_requests_for_phase(phase, world_phase=self.world_phases[phase["id"]])
            phase["denial"] = clean

    def test_revoked_abort_requires_http_denial_and_matching_reference(self):
        phase = self.phases[-1]
        denied = next(r for r in phase["requests"] if r.get("status") == 403)
        denied["failure"] = "net::ERR_ABORTED"
        self._write_and_verify()
        lookup = phase["requests"][phase["requests"].index(denied) - 1]
        for obj, key, value in (
            (denied, "failure", "net::ERR_FAILED"), (denied, "status", None), (denied, "status", 200),
            (denied, "correlation_id", None), (denied, "correlation_id", "wrong-reference"),
            (lookup, "failure", "net::ERR_ABORTED"),
        ):
            original = dict(obj)
            obj[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self._write_and_verify()
            obj.clear()
            obj.update(original)

    def test_rejects_wrong_source_switch_replacement_and_recovery(self):
        first, missing, corrected, *_, overdue, recovery = self.phases
        world = self.world_phases[recovery["id"]]
        old, app = first["entries"][:2]
        history = next(r for r in recovery["requests"] if "evaluation_version=" in r["url"])
        for obj, key, bad in (
            (app, "input", ""), (app, "source", "360"), (app, "position", 0),
            (first["requests"][app["detail"]], "etag", '"4"'),
            (old["switch"], "disabled", False), (app["switch"], "old_actions", 1),
            (self.world_phases[first["id"]]["transitions"][-1], "portfolio_refs", ["model-a"]),
            (missing["blocked"], "old_actions", 1), (corrected["blocked"], "assessment_ref", "a1"),
            (overdue["entries"][1], "id", "a1"),
            (self.world_phases[missing["id"]]["transitions"][0]["replacement"], "customer_id", "c2"),
            (recovery["entries"][-1], "source", "360"), (recovery["entries"][2], "navigation", "navigate"), (history, "assessment_ref", "a2"),
            (recovery, "pending_keys", [[], [], []]),
            (recovery["original_replay"]["replay"], "evaluation_version", 5),
            (world["commands"][0], "key_sha256", world["commands"][1]["key_sha256"]),
            (world["effects"], "activity", 8), (world["transitions"][1]["effects"], "judgements", 2),
            (world, "audits", world["audits"] * 2), (world, "events", []),
        ):
            saved = obj[key]
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                obj[key] = bad
                self._write_and_verify()
            obj[key] = saved
        for phase in (missing, corrected, overdue):
            write = next(w for w in phase["writes"] if w["url"].endswith("/evaluations")
                         and json.loads(w["body"])["action"] == "evaluate")
            request = next(r for r in phase["requests"] if r == write)
            for key, bad in (("assessment_ref", "a1"), ("state", "needs_review"), ("match", '"2"'), ("stale", True)):
                saved = write[key]
                write[key] = request[key] = bad
                with self.subTest(phase=phase["id"], key=key), self.assertRaises(ValueError):
                    self._write_and_verify()
                write[key] = request[key] = saved

    def test_missing_png_even_with_complete_metadata(self):
        (self.folder / self.phases[0]["shots"][0]["file"]).unlink()
        with self.assertRaisesRegex(ValueError, "missing screenshot"):
            self._write_and_verify()

    def test_positive_full_receipt(self):
        trace = self._write_and_verify()
        self.assertEqual(len(trace["rows"]), 19)
        self.assertEqual(sum(len(row["evidence"]) for row in trace["rows"]), 74)

    def test_rejects_misfiled_and_reordered_screenshots(self):
        first, recovery = self.phases[0]["shots"], self.phases[-1]["shots"]
        for shots, a, b in ((first, 0, 3), (recovery, 6, 8), (recovery, 0, 2)):
            with self.subTest(phase=shots[0]["row_id"], swap=(a, b)), self.assertRaises(ValueError):
                shots[a], shots[b] = shots[b], shots[a]
                self._write_and_verify()
            shots[a], shots[b] = shots[b], shots[a]

        # Renumbering a swapped pair must not turn the older replay into the newer one.
        a, b = recovery[6], recovery[8]
        recovery[6], recovery[8] = dict(b, file=a["file"]), dict(a, file=b["file"])
        row = rm.compute_rows(self.phases)[-1]
        self.assertEqual(row["result"], "failed")
        self.assertIn(a["file"], row["reason"])
        with self.assertRaises(ValueError):
            self._write_and_verify()
        recovery[6], recovery[8] = a, b

        # Keep contiguous filenames and the same number of switch images in the phase.
        switch = first[5]
        filename = switch["file"].replace("S03.1-eligible", "UC-03-A-N01")
        (self.folder / filename).write_bytes(self.png_bytes)
        first[5] = dict(switch, row_id="UC-03-A-N01", file=filename)
        with self.assertRaises(ValueError):
            self._write_and_verify()
        first[5] = switch

        pending = next(s for s in self.phases[4]["shots"] if s["expected"] == "既有服務待決")
        pending.update(drawer_open=True, root_inert=True)
        with self.assertRaises(ValueError):
            self._write_and_verify()

    def test_browser_round_reports_reject_mixed_or_diagnostic_results(self):
        trace = self._write_and_verify()
        folder = self.folder / "msedge"
        (folder / "evidence").mkdir(parents=True)
        summary = folder / "evidence" / "summary.md"
        verified = folder / "verify.txt"
        expected = rm.browser_summary_md(trace)
        verified.write_bytes(b"Receipt verified OK\r\n")
        for wrong in ("", expected.replace("msedge", "chrome"),
                      expected.replace("ci-123-1", "ci-123-2"), expected.replace("|passed|", "|failed|", 1)):
            with self.subTest(summary=wrong[:40]), self.assertRaisesRegex(ValueError, "msedge summary"):
                summary.write_text(wrong, encoding="utf-8")
                rm.verify_reports(folder, "msedge", trace)
        summary.write_bytes(expected.replace("\n", "\r\n").encode("utf-8"))
        rm.verify_reports(folder, "msedge", trace)
        for result in ("", "Diagnostic only", "Receipt verified OK\nDiagnostic only", "Operational receipt verified OK"):
            with self.subTest(result=result), self.assertRaisesRegex(ValueError, "msedge verification"):
                verified.write_text(result, encoding="utf-8")
                rm.verify_reports(folder, "msedge", trace)

    def test_rejects_bad_shas_binding_and_known_limitations(self):
        bad_cases = [
            (self.binding, "tool_sha", "b" * 40),
            (self.binding, "product_sha", self.tool_sha),
            (self.binding, "run_id", "ci-999-1"),
            (self.binding, "attempt", "2"),
            (self.browser, "brand", "Google Chrome"),
            (self.browser, "viewport", [1280, 900]),
            (self.limitations[0], "status", "passed"),
        ]
        for obj, key, bad_val in bad_cases:
            with self.subTest(key=key):
                old = obj[key]
                obj[key] = bad_val
                with self.assertRaises(ValueError):
                    self._write_and_verify()
                obj[key] = old

    def test_rejects_missing_duplicate_or_tampered_rows(self):
        good_rows = rm.compute_rows(self.phases)
        for bad_rows in (
            good_rows[:-1],
            good_rows + [good_rows[0]],
            [dict(good_rows[0], result="unknown")] + good_rows[1:],
            [dict(good_rows[0], result="not_run")] + good_rows[1:],
        ):
            with self.assertRaises(ValueError):
                self._write_and_verify(rows=bad_rows)

    def test_rejects_bad_shot_and_missing_assertion(self):
        shot = self.phases[0]["shots"][0]
        for obj, key, bad_val in (
            (shot, "sha256", "0" * 64),
            (shot, "visible", False),
            (shot, "horizontal_overflow", True),
            (shot, "actual", "wrong text"),
            (shot["box"], "y", 890),
        ):
            with self.subTest(key=key):
                old = obj[key]
                obj[key] = bad_val
                with self.assertRaises(ValueError):
                    self._write_and_verify()
                obj[key] = old

        # Drawer shot must have inert root.
        drawer_shot = next(s for p in self.phases if p["id"] == "phase_2_missing_data" for s in p["shots"])
        drawer_shot["root_inert"] = False
        with self.assertRaises(ValueError):
            self._write_and_verify()
        drawer_shot["root_inert"] = True

        # Removed required assertion must fail compute_rows / verify.
        removed = self.phases[0]["shots"].pop()
        with self.assertRaises(ValueError):
            self._write_and_verify()
        self.phases[0]["shots"].append(removed)

    def test_rejects_bad_replay_and_revoked_post(self):
        rc = self.phases[-1]["replay_check"]
        rc["auth_revoked_post_count"] = 1
        with self.assertRaises(ValueError):
            self._write_and_verify()
        rc["auth_revoked_post_count"] = 0

        rc["replay"]["key"] = "different"
        with self.assertRaises(ValueError):
            self._write_and_verify()
        rc["replay"]["key"] = rc["lost"]["key"]

    def test_rejects_f2_counterexamples(self):
        # 1. Empty match-world phases
        with self.assertRaises(ValueError):
            self._write_and_verify(world_phases={})

        # 2. phase_5 contract_work_items cleared
        wp5 = self.world_phases["phase_5_impact"]
        old_wi = wp5["contract_work_items"]
        wp5["contract_work_items"] = []
        with self.assertRaises(ValueError):
            self._write_and_verify()
        wp5["contract_work_items"] = old_wi

        # 3. phase_5 contracts changed after proposal or entitlements cleared
        old_after = wp5["extra"]["contracts_after_proposal"]
        wp5["extra"]["contracts_after_proposal"] = [{"contract_id": "contract-b", "version": 9, "status": "terminated"}]
        with self.assertRaises(ValueError):
            self._write_and_verify()
        wp5["extra"]["contracts_after_proposal"] = old_after
        old_ent5 = wp5["entitlements"]
        wp5["entitlements"] = []
        with self.assertRaises(ValueError):
            self._write_and_verify()
        wp5["entitlements"] = old_ent5

        # 4. phase_6 entitlements cleared
        wp6 = self.world_phases["phase_6_upgrade_denied"]
        old_ent6 = wp6["entitlements"]
        wp6["entitlements"] = []
        with self.assertRaises(ValueError):
            self._write_and_verify()
        wp6["entitlements"] = old_ent6

        # 5. phase_7 overdue_notices cleared
        wp7 = self.world_phases["phase_7_overdue"]
        old_notices = wp7["overdue_notices"]
        wp7["overdue_notices"] = []
        with self.assertRaises(ValueError):
            self._write_and_verify()
        wp7["overdue_notices"] = old_notices

        # 6. phase_7 post_renewal_handoff_check missing or status != 409
        old_post = wp7["extra"]["post_renewal_handoff_check"]
        wp7["extra"]["post_renewal_handoff_check"] = {**old_post, "checkout_status": 201}
        with self.assertRaises(ValueError):
            self._write_and_verify()
        del wp7["extra"]["post_renewal_handoff_check"]
        with self.assertRaises(ValueError):
            self._write_and_verify()
        wp7["extra"]["post_renewal_handoff_check"] = old_post

        # 7. phase_1 old_handoff_check missing or status != 409
        wp1 = self.world_phases["phase_1_eligible"]
        old_chk1 = wp1["extra"]["old_handoff_check"]
        wp1["extra"]["old_handoff_check"] = {**old_chk1, "checkout_status": 201}
        with self.assertRaises(ValueError):
            self._write_and_verify()
        del wp1["extra"]["old_handoff_check"]
        with self.assertRaises(ValueError):
            self._write_and_verify()
        wp1["extra"]["old_handoff_check"] = old_chk1

        # 8. All writes deleted
        old_writes0 = self.phases[0]["writes"]
        self.phases[0]["writes"] = []
        with self.assertRaises(ValueError):
            self._write_and_verify()
        self.phases[0]["writes"] = old_writes0

        # 9. Writes status changed to 500
        old_status = self.phases[0]["writes"][0]["status"]
        self.phases[0]["writes"][0]["status"] = 500
        next(r for r in self.phases[0]["requests"] if r["method"] == "POST")["status"] = 500
        with self.assertRaises(ValueError):
            self._write_and_verify()
        self.phases[0]["writes"][0]["status"] = old_status
        next(r for r in self.phases[0]["requests"] if r["method"] == "POST")["status"] = old_status

        # 10. phase_8 extra POST with different key
        p8 = self.phases[-1]
        extra_post = {**p8["writes"][1], "key": "portfolio-matching:extra-key"}
        p8["writes"].append(extra_post)
        p8["requests"].append(extra_post)
        with self.assertRaises(ValueError):
            self._write_and_verify()
        p8["writes"].pop()
        p8["requests"].pop()

        # 11. phase_8 replay_check mismatches writes
        old_w0_key = p8["writes"][0]["key"]
        p8["writes"][0]["key"] = "portfolio-matching:tampered"
        with self.assertRaises(ValueError):
            self._write_and_verify()
        p8["writes"][0]["key"] = old_w0_key

        # 12. Passed phase carries page errors
        self.phases[0]["errors"] = ["ReferenceError: boom"]
        with self.assertRaises(ValueError):
            self._write_and_verify()
        self.phases[0]["errors"] = []

        # 13. Passed phase has readiness_checked = False
        self.phases[0]["readiness_checked"] = False
        with self.assertRaises(ValueError):
            self._write_and_verify()
        self.phases[0]["readiness_checked"] = True

        # 14. S03.2 drawer rows must have drawer_open=True
        for row_id in ("S03.2-clarifiable", "S03.2-rule_conflict", "S03.2-waiting_customer"):
            with self.subTest(drawer_row=row_id):
                shot = next(s for p in self.phases for s in p["shots"] if s["row_id"] == row_id)
                shot["drawer_open"] = False
                with self.assertRaises(ValueError):
                    self._write_and_verify()
                shot["drawer_open"] = True

    def test_rejects_f4_request_counterexamples(self):
        # 15. Missing AUTH-DENIED GET 403
        p1 = self.phases[0]
        old_reqs1 = list(p1["requests"])
        p1["requests"] = [r for r in old_reqs1 if r.get("status") != 403]
        with self.assertRaises(ValueError):
            self._write_and_verify()
        p1["requests"] = old_reqs1

        # 16. Missing source GET 503
        p4 = next(p for p in self.phases if p["id"] == "phase_4_source_failure")
        old_reqs4 = list(p4["requests"])
        p4["requests"] = [r for r in old_reqs4 if r.get("status") != 503]
        with self.assertRaises(ValueError):
            self._write_and_verify()
        p4["requests"] = old_reqs4

        # 17. Missing lookup GET 200 or revoked GET 403 in phase_8
        p8 = self.phases[-1]
        old_reqs8 = list(p8["requests"])
        p8["requests"] = [r for r in old_reqs8 if r.get("status") != 403]
        with self.assertRaises(ValueError):
            self._write_and_verify()
        p8["requests"] = [r for i, r in enumerate(old_reqs8) if i != 8]
        with self.assertRaises(ValueError):
            self._write_and_verify()
        p8["requests"] = old_reqs8

        # 18. Authorization key leaked in requests
        p1["requests"][0]["authorization"] = "Bearer secret"
        with self.assertRaises(ValueError):
            self._write_and_verify()
        del p1["requests"][0]["authorization"]

    def test_rejects_f4_phase8_target_order_steps_and_upstream_replayed(self):
        p8 = self.phases[-1]
        orig_reqs8 = json.loads(json.dumps(p8["requests"]))
        orig_lost = dict(p8["replay_check"]["lost"])

        # New case lookup GET customer_id changed c1 -> c2
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"][8]["url"] = p8["requests"][8]["url"].replace("/c1/", "/c2/")
        with self.subTest(case="p8_lookup_wrong_customer"), self.assertRaises(ValueError):
            self._write_and_verify()

        # Revoked GET 403 customer_id changed c1 -> c2
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"][9]["url"] = p8["requests"][9]["url"].replace("/c1/", "/c2/")
        with self.subTest(case="p8_revoked_wrong_customer"), self.assertRaises(ValueError):
            self._write_and_verify()

        # Restored GET status changed 200 -> 500
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"][11]["status"] = 500
        with self.subTest(case="p8_restored_status_500"), self.assertRaises(ValueError):
            self._write_and_verify()

        # Restored GET deleted (leaving only [200, 403, 200])
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"].pop(11)
        with self.subTest(case="p8_restored_deleted"), self.assertRaises(ValueError):
            self._write_and_verify()

        # Swap revoked GET 403 and restored GET 200 (wrong order)
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"][9], p8["requests"][11] = p8["requests"][11], p8["requests"][9]
        with self.subTest(case="p8_wrong_order"), self.assertRaises(ValueError):
            self._write_and_verify()

        p8["requests"] = orig_reqs8

        # upstream_replayed changed to "true" or deleted
        p8["replay_check"]["lost"] = {**orig_lost, "upstream_replayed": "true"}
        with self.subTest(case="p8_upstream_replayed_true"), self.assertRaises(ValueError):
            self._write_and_verify()
        del p8["replay_check"]["lost"]["upstream_replayed"]
        with self.subTest(case="p8_upstream_replayed_missing"), self.assertRaises(ValueError):
            self._write_and_verify()
        p8["replay_check"]["lost"] = orig_lost

        # Cross-phase GET target mismatches
        p1 = self.phases[0]
        orig_reqs1 = json.loads(json.dumps(p1["requests"]))
        for idx, old_tok, new_tok, label in (
            (13, "/a1", "/a2", "p1_auth_denied_wrong_assessment"),
            (9, "/c1/", "/c2/", "p1_available_services_wrong_customer"),
        ):
            p1["requests"] = json.loads(json.dumps(orig_reqs1))
            p1["requests"][idx]["url"] = p1["requests"][idx]["url"].replace(old_tok, new_tok)
            with self.subTest(case=label), self.assertRaises(ValueError):
                self._write_and_verify()
        p1["requests"] = orig_reqs1

        p4 = next(p for p in self.phases if p["id"] == "phase_4_source_failure")
        orig_reqs4 = json.loads(json.dumps(p4["requests"]))
        p4["requests"][4]["url"] = p4["requests"][4]["url"].replace("/c1/", "/c2/")
        with self.subTest(case="p4_503_wrong_customer"), self.assertRaises(ValueError):
            self._write_and_verify()
        p4["requests"] = orig_reqs4

        p5 = next(p for p in self.phases if p["id"] == "phase_5_impact")
        orig_reqs5 = json.loads(json.dumps(p5["requests"]))
        p5["requests"][5]["url"] = p5["requests"][5]["url"].replace("/c1/", "/c2/")
        with self.subTest(case="p5_contract_impact_wrong_customer"), self.assertRaises(ValueError):
            self._write_and_verify()
        p5["requests"] = orig_reqs5

        p6 = next(p for p in self.phases if p["id"] == "phase_6_upgrade_denied")
        orig_reqs6 = json.loads(json.dumps(p6["requests"]))
        p6["requests"][3]["url"] = p6["requests"][3]["url"].replace("/c1/", "/c2/")
        with self.subTest(case="p6_clarification_wrong_customer"), self.assertRaises(ValueError):
            self._write_and_verify()
        p6["requests"] = orig_reqs6

    def test_rejects_f2_write_request_reconciliation(self):
        p1 = self.phases[0]
        p1["writes"].append(dict(p1["writes"][0]))
        with self.assertRaises(ValueError):
            self._write_and_verify()
        p1["requests"].append(dict(p1["writes"][0]))
        with self.assertRaises(ValueError):
            self._write_and_verify()
        p1["writes"].pop()
        p1["requests"].pop()

        # Append extra POST with different key and status=500 to phase_5.requests
        p5 = next(p for p in self.phases if p["id"] == "phase_5_impact")
        p5["requests"].append({
            "method": "POST",
            "url": "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching/evaluations",
            "body": json.dumps({"action": "evaluate"}, ensure_ascii=False),
            "match": '"3"',
            "key": "portfolio-matching:extra-500",
            "status": 500,
        })
        with self.subTest(case="p5_extra_500_post_in_requests"), self.assertRaises(ValueError):
            self._write_and_verify()
        p5["requests"].pop()

        # Insert PATCH request before phase_8 restored GET (inside revoked window)
        p8 = self.phases[-1]
        p8["requests"].insert(10, {
            "method": "PATCH",
            "url": "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching",
            "body": json.dumps({"action": "noop"}, ensure_ascii=False),
            "match": '"2"',
            "key": "portfolio-matching:sneaky-patch",
            "status": 200,
        })
        with self.subTest(case="p8_patch_in_revoked_window"), self.assertRaises(ValueError):
            self._write_and_verify()
        p8["requests"].pop(10)

    def test_rejects_f1c_overdue_and_phase1_handoff_terminal_fields(self):
        wp7 = self.world_phases["phase_7_overdue"]
        orig_ov = json.loads(json.dumps(wp7["extra"]["overdue_verification"]))
        orig_post = json.loads(json.dumps(wp7["extra"]["post_renewal_handoff_check"]))
        orig_notices = json.loads(json.dumps(wp7["overdue_notices"]))
        orig_counts7 = dict(wp7["counts"])

        for key, val in (
            ("member_overdue_notices_status", 500),
            ("overdue_notice_count", 2),
            ("policy_status", "approved"),
            ("suspended_scope", "other"),
            ("continuing_services", []),
        ):
            wp7["extra"]["overdue_verification"] = {**orig_ov, key: val}
            with self.subTest(case=f"p7_ov_{key}"), self.assertRaises(ValueError):
                self._write_and_verify()

        # Delete member_handoff_id from overdue_verification
        wp7["extra"]["overdue_verification"] = {k: v for k, v in orig_ov.items() if k != "member_handoff_id"}
        with self.subTest(case="p7_ov_missing_member_handoff_id"), self.assertRaises(ValueError):
            self._write_and_verify()
        wp7["extra"]["overdue_verification"] = orig_ov

        # post_renewal_handoff_check.old_handoff_id changed
        wp7["extra"]["post_renewal_handoff_check"] = {**orig_post, "old_handoff_id": "other-handoff"}
        with self.subTest(case="p7_post_wrong_old_handoff_id"), self.assertRaises(ValueError):
            self._write_and_verify()

        # Delete member_handoff_id from post_renewal_handoff_check
        wp7["extra"]["post_renewal_handoff_check"] = {k: v for k, v in orig_post.items() if k != "member_handoff_id"}
        with self.subTest(case="p7_post_missing_member_handoff_id"), self.assertRaises(ValueError):
            self._write_and_verify()
        wp7["extra"]["post_renewal_handoff_check"] = orig_post

        # Duplicate overdue_notices (count 2)
        wp7["overdue_notices"] = orig_notices + [dict(orig_notices[0])]
        wp7["counts"] = {**orig_counts7, "overdue_notices": 2}
        with self.subTest(case="p7_duplicate_overdue_notices"), self.assertRaises(ValueError):
            self._write_and_verify()
        wp7["overdue_notices"] = orig_notices
        wp7["counts"] = orig_counts7

        # phase_1 old_handoff_check missing member_handoff_id or wrong old_handoff_id
        wp1 = self.world_phases["phase_1_eligible"]
        orig_chk1 = json.loads(json.dumps(wp1["extra"]["old_handoff_check"]))
        wp1["extra"]["old_handoff_check"] = {k: v for k, v in orig_chk1.items() if k != "member_handoff_id"}
        with self.subTest(case="p1_missing_member_handoff_id"), self.assertRaises(ValueError):
            self._write_and_verify()
        wp1["extra"]["old_handoff_check"] = {**orig_chk1, "old_handoff_id": "other-old-handoff"}
        with self.subTest(case="p1_wrong_old_handoff_id"), self.assertRaises(ValueError):
            self._write_and_verify()
        wp1["extra"]["old_handoff_check"] = orig_chk1

    def test_rejects_f1d_phase5_contract_target_binding(self):
        wp5 = self.world_phases["phase_5_impact"]
        orig_before_c = json.loads(json.dumps(wp5["extra"]["contracts_before_proposal"]))
        orig_after_c = json.loads(json.dumps(wp5["extra"]["contracts_after_proposal"]))
        orig_final_c = json.loads(json.dumps(wp5["contracts"]))
        orig_before_e = json.loads(json.dumps(wp5["extra"]["entitlements_before_proposal"]))
        orig_after_e = json.loads(json.dumps(wp5["extra"]["entitlements_after_proposal"]))
        orig_final_e = json.loads(json.dumps(wp5["entitlements"]))

        # Remove contract-b from BOTH contracts_before_proposal and contracts_after_proposal
        without_b = [c for c in orig_before_c if c["contract_id"] != "contract-b"]
        wp5["extra"]["contracts_before_proposal"] = without_b
        wp5["extra"]["contracts_after_proposal"] = list(without_b)
        with self.subTest(case="p5_contracts_missing_model_b"), self.assertRaises(ValueError):
            self._write_and_verify()
        wp5["extra"]["contracts_before_proposal"] = orig_before_c
        wp5["extra"]["contracts_after_proposal"] = orig_after_c
        wp5["contracts"] = orig_final_c

        # Mutate propose_service_handling body in BOTH writes[1] and matching requests[4]
        p5 = next(p for p in self.phases if p["id"] == "phase_5_impact")
        orig_w1_body = p5["writes"][1]["body"]
        for label, patch in (
            ("both_other", {"contract_id": "other", "handling": "other"}),
            ("handling_suspend", {"handling": "suspend"}),
            ("contract_wrong", {"contract_id": "contract-a"}),
        ):
            base_body = json.loads(orig_w1_body)
            new_body = json.dumps({**base_body, **patch}, ensure_ascii=False)
            p5["writes"][1]["body"] = new_body
            p5["requests"][6]["body"] = new_body
            with self.subTest(case=f"p5_handling_{label}"), self.assertRaises(ValueError):
                self._write_and_verify()
        p5["writes"][1]["body"] = orig_w1_body
        p5["requests"][6]["body"] = orig_w1_body

        # Rebind model_signal_subscription entitlement contract_id -> contract-a everywhere
        rebound = [
            {**e, "contract_id": "contract-a"} if e["service_code"] == "model_signal_subscription" else dict(e)
            for e in orig_before_e
        ]
        wp5["extra"]["entitlements_before_proposal"] = json.loads(json.dumps(rebound))
        wp5["extra"]["entitlements_after_proposal"] = json.loads(json.dumps(rebound))
        wp5["entitlements"] = json.loads(json.dumps(rebound))
        with self.subTest(case="p5_entitlement_wrong_contract"), self.assertRaises(ValueError):
            self._write_and_verify()
        wp5["extra"]["entitlements_before_proposal"] = orig_before_e
        wp5["extra"]["entitlements_after_proposal"] = orig_after_e
        wp5["entitlements"] = orig_final_e

    def test_pilot_scope_positive_and_negative(self):
        p1 = json.loads(json.dumps(self.phases[0]))
        p1["shots"] = [s for s in p1["shots"] if s["row_id"] == "S03.1-eligible"]
        p1["writes"] = p1["writes"][:1]
        p1["requests"] = p1["requests"][:8]
        p1["entries"] = p1["entries"][:2]
        wp1 = self.world_phases[p1["id"]]
        self._write_and_verify(phases=[p1], world_phases={"phase_1_eligible": wp1}, scope="pilot")

        # Extra write in pilot must fail.
        p1["writes"].append(dict(p1["writes"][0], key="portfolio-matching:extra"))
        p1["requests"].append(dict(p1["writes"][-1]))
        with self.assertRaises(ValueError):
            self._write_and_verify(phases=[p1], world_phases={"phase_1_eligible": wp1}, scope="pilot")

    def test_failed_phase_requires_first_failed_step_and_allows_integrity_check(self):
        self.phases[0]["result"] = "failed"
        self.phases[0]["first_failed_step"] = "S03.1-eligible:evaluate"
        self.phases[0]["error"] = "assertion failed"
        with self.assertRaises(ValueError):
            self._write_and_verify(allow_item_failures=False)
        trace = self._write_and_verify(allow_item_failures=True)
        self.assertEqual(trace["rows"][0]["result"], "failed")
        self.assertEqual(trace["rows"][0]["first_failed_step"], "S03.1-eligible:evaluate")

    def test_png_wrong_dimensions(self):
        with self.assertRaises(ValueError):
            rm.png_check(make_png(1280, 900), 1440, 900)


class OperationalAndCatalogReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        (self.folder / "junit").mkdir()
        (self.folder / "logs").mkdir()
        self.tool_sha = "c" * 40

    def reject_mixed_rounds_and_missing_originals(self, receipt, path, verify, **kwargs):
        def read(**changes):
            raw = json.dumps(dict(receipt, **changes)).encode()
            path.write_bytes(raw)
            verify(self.folder, product_sha=rm.PRODUCT_SHA, tool_sha=self.tool_sha, run_id="ci-123-1", attempt="1",
                   digest=rm.sha256_bytes(raw), **kwargs)

        product = "base_match_product_sha" if kwargs else "product_sha"
        previous = {product: PREVIOUS_PRODUCT}
        if kwargs:
            previous["catalog_product_sha"] = PREVIOUS_PRODUCT
            with self.assertRaisesRegex(ValueError, "catalog_product_sha mismatch"):
                read(catalog_product_sha=PREVIOUS_PRODUCT)
        for changes in (previous, {product: "b" * 40}, {"tool_sha": "c" * 39}, {"run_id": "ci-124-1"},
                        {"attempt": "2"}, {"run_id": "ci-123-2", "attempt": "2"}, {"groups": receipt["groups"][:-1]}):
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                read(**changes)
        for field in ("log_file", "junit_file"):
            original = self.folder / receipt["groups"][0][field]
            data = original.read_bytes()
            original.unlink()
            with self.subTest(missing=field), self.assertRaises(ValueError):
                read()
            original.write_bytes(data)
        read()

    def check_linux_round_reports(self, receipt, kind, filename, marker):
        folder = self.folder / kind
        (folder / "evidence").mkdir(parents=True)
        summary = folder / "evidence" / filename
        verified = folder / "verify.txt"
        expected = rm.linux_summary_md(receipt)
        summary.write_text(expected, encoding="utf-8")
        verified.write_text(marker + "\n", encoding="utf-8")
        rm.verify_reports(folder, kind, receipt)
        for wrong in (expected.replace("ci-123-1", "ci-123-2"), expected.replace(self.tool_sha, "f" * 40),
                      expected.replace("|passed|", "|failed|", 1)):
            with self.subTest(kind=kind, summary=wrong[:40]), self.assertRaisesRegex(ValueError, f"{kind} summary"):
                summary.write_text(wrong, encoding="utf-8")
                rm.verify_reports(folder, kind, receipt)
        summary.write_text(expected, encoding="utf-8")
        for result in ("", "Diagnostic only", "Receipt verified OK"):
            with self.subTest(kind=kind, result=result), self.assertRaisesRegex(ValueError, f"{kind} verification"):
                verified.write_text(result, encoding="utf-8")
                rm.verify_reports(folder, kind, receipt)

    def test_round_requires_all_four_originals_and_consistent_attempt(self):
        with self.assertRaises(ValueError):
            rm.verify_round(self.folder, tool_sha=self.tool_sha, run_id="ci-123-2", attempt="1")
        with self.assertRaises(FileNotFoundError):
            rm.verify_round(self.folder, tool_sha=self.tool_sha, run_id="ci-123-1", attempt="1")

    def test_operational_receipt_positive_and_pg16_skip_rejected(self):
        groups = []
        for name in rm.OPERATIONAL_GROUP_NAMES:
            junit_path = self.folder / "junit" / f"{name}.xml"
            log_path = self.folder / "logs" / f"{name}.log"
            log_bytes = b"ok\n"
            log_path.write_bytes(log_bytes)
            cases = [(name, t, "passed") for t in rm.REQUIRED_CASES.get(name, {"test_one"})]
            jsha = write_junit(junit_path, cases)
            groups.append({
                "name": name,
                "zero_skip_required": name == "matching_pg16_zero_skip",
                "returncode": 0,
                "duration_seconds": 1.0,
                "skipped_cases": [], "missing_required": [],
                "counts": {"total": len(cases), "passed": len(cases), "failed": 0, "errors": 0, "skipped": 0},
                "status": "passed",
                "junit_file": f"junit/{name}.xml",
                "junit_sha256": jsha,
                "log_file": f"logs/{name}.log",
                "log_sha256": hashlib.sha256(log_bytes).hexdigest(),
            })
        receipt = {
            "kind": "operational",
            "product_sha": rm.PRODUCT_SHA,
            "tool_sha": self.tool_sha,
            "run_id": "ci-123-1",
            "attempt": "1",
            "pg_versions": [
                "service server_version_num=160004 version=PostgreSQL 16.4",
                "initdb server_version_num=160004 version=PostgreSQL 16.4",
            ],
            "groups": groups,
        }
        rpath = self.folder / "operational-receipt.json"
        raw = json.dumps(receipt).encode("utf-8")
        rpath.write_bytes(raw)
        rm.verify_operational_receipt(
            self.folder,
            product_sha=rm.PRODUCT_SHA,
            tool_sha=self.tool_sha,
            run_id="ci-123-1",
            attempt="1",
            digest=hashlib.sha256(raw).hexdigest(),
        )

        self.check_linux_round_reports(receipt, "operational", "operational-summary.md", "Operational receipt verified OK")
        self.reject_mixed_rounds_and_missing_originals(receipt, rpath, rm.verify_operational_receipt)
        # Keep every case, recompute the digest and counts and skip exactly one recovery test.
        pg = groups[-1]
        pg_xml = self.folder / pg["junit_file"]
        skipped = "test_restart_preserves_exact_receipts_and_historical_handoff"
        cases = [(pg["name"], name, "skipped" if name == skipped else "passed")
                 for name in rm.REQUIRED_CASES[pg["name"]]]
        pg.update(junit_sha256=write_junit(pg_xml, cases), skipped_cases=[skipped], missing_required=[skipped])
        pg["counts"].update(passed=len(cases)-1, skipped=1)
        rpath.write_text(json.dumps(receipt), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, skipped):
            rm.verify_operational_receipt(self.folder, product_sha=rm.PRODUCT_SHA, tool_sha=self.tool_sha,
                                          run_id="ci-123-1", attempt="1", digest=rm.sha256_file(rpath))
        pg["counts"].update(skipped=0)
        pg.update(skipped_cases=[], missing_required=[])
        # A green but unrelated XML must not stand in for the real PG16 suite.
        pg_xml = self.folder / "junit" / "matching_pg16_zero_skip.xml"
        groups[-1]["junit_sha256"] = write_junit(pg_xml, [("fake", "test_one", "passed")])
        groups[-1]["counts"].update(total=1, passed=1)
        incomplete = json.dumps(receipt).encode()
        rpath.write_bytes(incomplete)
        with self.assertRaisesRegex(ValueError, "missing required cases"):
            rm.verify_operational_receipt(
                self.folder, product_sha=rm.PRODUCT_SHA, tool_sha=self.tool_sha,
                run_id="ci-123-1", attempt="1", digest=hashlib.sha256(incomplete).hexdigest(),
            )

        # Reject skipped test in PG16 group.
        pg_xml = self.folder / "junit" / "matching_pg16_zero_skip.xml"
        jsha = write_junit(pg_xml, [("matching_pg16_zero_skip", "test_one", "skipped")])
        groups[-1]["junit_sha256"] = jsha
        groups[-1]["counts"] = {"total": 1, "passed": 0, "failed": 0, "errors": 0, "skipped": 1}
        raw2 = json.dumps(receipt).encode("utf-8")
        rpath.write_bytes(raw2)
        with self.assertRaises(ValueError):
            rm.verify_operational_receipt(
                self.folder,
                product_sha=rm.PRODUCT_SHA,
                tool_sha=self.tool_sha,
                run_id="ci-123-1",
                attempt="1",
                digest=hashlib.sha256(raw2).hexdigest(),
            )

    def test_catalog_junction_receipt_requires_same_product_and_both_pause_tests(self):
        groups = []
        for name in rm.CATALOG_JUNCTION_GROUP_NAMES:
            junit_path = self.folder / "junit" / f"{name}.xml"
            log_path = self.folder / "logs" / f"{name}.log"
            log_bytes = b"ok\n"
            log_path.write_bytes(log_bytes)
            cases = [(name, t, "passed") for t in rm.REQUIRED_CASES.get(name, {"test_ok"})]
            jsha = write_junit(junit_path, cases)
            groups.append({
                "name": name,
                "zero_skip_required": False,
                "returncode": 0,
                "duration_seconds": 1.0,
                "skipped_cases": [], "missing_required": [],
                "counts": {"total": len(cases), "passed": len(cases), "failed": 0, "errors": 0, "skipped": 0},
                "status": "passed",
                "junit_file": f"junit/{name}.xml",
                "junit_sha256": jsha,
                "log_file": f"logs/{name}.log",
                "log_sha256": hashlib.sha256(log_bytes).hexdigest(),
            })
        receipt = {
            "kind": "catalog_junction",
            "base_match_product_sha": rm.PRODUCT_SHA,
            "catalog_product_sha": rm.CATALOG_SHA,
            "tool_sha": self.tool_sha,
            "run_id": "ci-123-1",
            "attempt": "1",
            "required_pause_cases": {t: "passed" for t in rm.REQUIRED_CATALOG_PAUSE_TESTS},
            "groups": groups,
        }
        rpath = self.folder / "catalog-junction-receipt.json"
        raw = json.dumps(receipt).encode("utf-8")
        rpath.write_bytes(raw)
        rm.verify_catalog_junction_receipt(
            self.folder,
            product_sha=rm.PRODUCT_SHA,
            catalog_sha=rm.CATALOG_SHA,
            tool_sha=self.tool_sha,
            run_id="ci-123-1",
            attempt="1",
            digest=hashlib.sha256(raw).hexdigest(),
        )

        self.check_linux_round_reports(receipt, "catalog", "catalog-junction-summary.md", "Catalog junction receipt verified OK")
        self.reject_mixed_rounds_and_missing_originals(receipt, rpath, rm.verify_catalog_junction_receipt,
                                                       catalog_sha=rm.CATALOG_SHA)
        receipt["catalog_product_sha"] = "e" * 40
        raw2 = json.dumps(receipt).encode("utf-8")
        rpath.write_bytes(raw2)
        with self.assertRaises(ValueError):
            rm.verify_catalog_junction_receipt(
                self.folder,
                product_sha=rm.PRODUCT_SHA,
                catalog_sha=rm.CATALOG_SHA,
                tool_sha=self.tool_sha,
                run_id="ci-123-1",
                attempt="1",
                digest=hashlib.sha256(raw2).hexdigest(),
            )


if __name__ == "__main__":
    unittest.main()
