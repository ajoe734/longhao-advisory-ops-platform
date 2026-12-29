import asyncio
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib

import run_match as rm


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
                for idx, text in enumerate(spec[row_id]["assertions"]):
                    fname = f"{phase_id}-{row_id}-{idx}.png"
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
            requests = [{"method": "GET", "url": base_url, "status": 200}]
            for w_idx, (suffix, action, outcome) in enumerate(rm.EXPECTED_PHASE_WRITES_FULL[phase_id]):
                if phase_id == "phase_5_impact" and action == "propose_service_handling":
                    body_payload = {
                        "action": action,
                        "reason": "合成續行原服務建議",
                        "contract_id": "contract-b",
                        "handling": "continue",
                    }
                else:
                    body_payload = {"action": action, "reason": "合成"}
                w = {
                    "method": "POST",
                    "url": f"{base_url}{suffix}",
                    "body": json.dumps(body_payload, ensure_ascii=False),
                    "match": '"2"',
                    "key": "portfolio-matching:replay-1" if phase_id == "phase_8_recovery_unknown" else f"portfolio-matching:{phase_id}-{w_idx}",
                }
                if outcome == "FAILED":
                    w["failure"] = "net::ERR_CONNECTION_RESET"
                else:
                    w["status"] = outcome
                    if phase_id == "phase_8_recovery_unknown":
                        w["replayed"] = "true"
                writes.append(w)

            if phase_id == "phase_1_eligible":
                requests.extend(dict(w) for w in writes)
                requests.append({"method": "GET", "url": "http://127.0.0.1:8000/api/v1/customers/c1/available-services", "status": 200})
                requests.append({"method": "GET", "url": "http://127.0.0.1:8000/api/v1/suitability-assessments/a1", "status": 403})
            elif phase_id == "phase_4_source_failure":
                requests.append(dict(writes[0]))
                requests.append({"method": "GET", "url": base_url, "status": 503})
                requests.append({"method": "GET", "url": base_url, "status": 200})
                requests.append(dict(writes[1]))
            elif phase_id == "phase_5_impact":
                requests.append(dict(writes[0]))
                requests.append({"method": "GET", "url": f"{base_url}/contract-impact?previous_version=1&current_version=2", "status": 200})
                requests.append(dict(writes[1]))
                requests.append({"method": "GET", "url": "http://127.0.0.1:8000/api/v1/work-items", "status": 200})
            elif phase_id == "phase_6_upgrade_denied":
                requests.append({"method": "GET", "url": f"{base_url}/clarification", "status": 200})
                requests.append({"method": "GET", "url": f"{base_url}/contract-impact?previous_version=3&current_version=4", "status": 200})
            elif phase_id == "phase_8_recovery_unknown":
                requests.append(dict(writes[0]))
                requests.append({"method": "GET", "url": base_url, "status": 200})
                requests.append({"method": "GET", "url": base_url, "status": 403})
                requests.append({"method": "GET", "url": base_url, "status": 200})
                requests.append({"method": "GET", "url": base_url, "status": 200})
                requests.append(dict(writes[1]))
            else:
                requests.extend(dict(w) for w in writes)

            subject = {
                "id": "a1",
                "customer_id": "c1",
                "tenant_id": rm.TENANT_ID,
                "version": 2,
                "questionnaire_version": "m03-suitability-questionnaire-v1",
                "rule_version": "m03-suitability-rule-v1",
            }
            phase = {
                "id": phase_id,
                "subject": dict(subject),
                "result": "passed",
                "readiness_checked": True,
                "writes": writes,
                "requests": requests,
                "shots": shots,
                "errors": [],
            }
            if phase_id == "phase_8_recovery_unknown":
                w_lost, w_replay = writes[0], writes[1]
                phase["replay_check"] = {
                    "auth_revoked_post_count": 0,
                    "lost": {
                        "url": w_lost["url"],
                        "match": w_lost["match"],
                        "key": w_lost["key"],
                        "body": w_lost["body"],
                        "upstream_status": 200,
                        "upstream_replayed": "false",
                        "failure": w_lost["failure"],
                    },
                    "replay": {
                        "url": w_replay["url"],
                        "match": w_replay["match"],
                        "key": w_replay["key"],
                        "body": w_replay["body"],
                        "status": 200,
                        "replayed": "true",
                    },
                }
            history = {"method": "GET", "url": base_url + "?evaluation_version=1", "status": 200}
            proof = {"version": 1, "before": "d" * 64, "after": "d" * 64}
            if phase_id == "phase_1_eligible":
                requests.insert(2, history)
                requests.extend([dict(requests[0]), dict(history)])
                phase.update(unchanged_disabled=True, filtered=["model-a", "model-b"],
                             pause=dict(proof, stale=False, filtered=["model-b"]),
                             drawer_scroll={"start": {"scroll": 0, "gap": 0}, "end": {"scroll": 100, "gap": 0}})
            if phase_id == "phase_5_impact":
                requests.insert(1, dict(requests[0]))
                requests.insert(-1, history)
                phase.update(history=proof, before_refresh={"writes": 0, "disabled": True, "request_index": 1})
            self.phases.append(phase)
            self.world_phases[phase_id] = self._make_world_phase(phase_id)
        self.limitations = [dict(item) for item in rm.KNOWN_LIMITATIONS]

    def _make_world_phase(self, phase_id: str) -> dict[str, object]:
        subject = {
            "id": "a1",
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
        self.binding["product_sha"] = "f" * 40
        with self.assertRaises(ValueError):
            self._write_and_verify()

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

    def test_positive_full_receipt(self):
        trace = self._write_and_verify()
        self.assertEqual(len(trace["rows"]), 19)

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
        self.phases[0]["requests"][1]["status"] = 500
        with self.assertRaises(ValueError):
            self._write_and_verify()
        self.phases[0]["writes"][0]["status"] = old_status
        self.phases[0]["requests"][1]["status"] = old_status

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
        p8["requests"] = [r for i, r in enumerate(old_reqs8) if i != 2]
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

        # First lookup GET (index 2) customer_id changed c1 -> c2
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"][2]["url"] = p8["requests"][2]["url"].replace("/c1/", "/c2/")
        with self.subTest(case="p8_lookup_wrong_customer"), self.assertRaises(ValueError):
            self._write_and_verify()

        # Revoked GET 403 (index 3) customer_id changed c1 -> c2
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"][3]["url"] = p8["requests"][3]["url"].replace("/c1/", "/c2/")
        with self.subTest(case="p8_revoked_wrong_customer"), self.assertRaises(ValueError):
            self._write_and_verify()

        # Restored GET (index 4) status changed 200 -> 500
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"][4]["status"] = 500
        with self.subTest(case="p8_restored_status_500"), self.assertRaises(ValueError):
            self._write_and_verify()

        # Restored GET (index 4) deleted (leaving only [200, 403, 200])
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"].pop(4)
        with self.subTest(case="p8_restored_deleted"), self.assertRaises(ValueError):
            self._write_and_verify()

        # Swap revoked GET 403 and restored GET 200 (wrong order)
        p8["requests"] = json.loads(json.dumps(orig_reqs8))
        p8["requests"][3], p8["requests"][4] = p8["requests"][4], p8["requests"][3]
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
            (4, "/a1", "/a2", "p1_auth_denied_wrong_assessment"),
            (3, "/c1/", "/c2/", "p1_available_services_wrong_customer"),
        ):
            p1["requests"] = json.loads(json.dumps(orig_reqs1))
            p1["requests"][idx]["url"] = p1["requests"][idx]["url"].replace(old_tok, new_tok)
            with self.subTest(case=label), self.assertRaises(ValueError):
                self._write_and_verify()
        p1["requests"] = orig_reqs1

        p4 = next(p for p in self.phases if p["id"] == "phase_4_source_failure")
        orig_reqs4 = json.loads(json.dumps(p4["requests"]))
        p4["requests"][2]["url"] = p4["requests"][2]["url"].replace("/c1/", "/c2/")
        with self.subTest(case="p4_503_wrong_customer"), self.assertRaises(ValueError):
            self._write_and_verify()
        p4["requests"] = orig_reqs4

        p5 = next(p for p in self.phases if p["id"] == "phase_5_impact")
        orig_reqs5 = json.loads(json.dumps(p5["requests"]))
        p5["requests"][2]["url"] = p5["requests"][2]["url"].replace("/c1/", "/c2/")
        with self.subTest(case="p5_contract_impact_wrong_customer"), self.assertRaises(ValueError):
            self._write_and_verify()
        p5["requests"] = orig_reqs5

        p6 = next(p for p in self.phases if p["id"] == "phase_6_upgrade_denied")
        orig_reqs6 = json.loads(json.dumps(p6["requests"]))
        p6["requests"][1]["url"] = p6["requests"][1]["url"].replace("/c1/", "/c2/")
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
        p8["requests"].insert(4, {
            "method": "PATCH",
            "url": "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching",
            "body": json.dumps({"action": "noop"}, ensure_ascii=False),
            "match": '"2"',
            "key": "portfolio-matching:sneaky-patch",
            "status": 200,
        })
        with self.subTest(case="p8_patch_in_revoked_window"), self.assertRaises(ValueError):
            self._write_and_verify()
        p8["requests"].pop(4)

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
            p5["requests"][4]["body"] = new_body
            with self.subTest(case=f"p5_handling_{label}"), self.assertRaises(ValueError):
                self._write_and_verify()
        p5["writes"][1]["body"] = orig_w1_body
        p5["requests"][4]["body"] = orig_w1_body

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
        p1["requests"] = [
            {"method": "GET", "url": "http://127.0.0.1:8000/api/v1/customers/c1/portfolio-matching", "status": 200},
            dict(p1["writes"][0]),
        ]
        wp1 = {
            "phase_id": "phase_1_eligible",
            "subject": dict(p1["subject"]),
            "extra": {},
            "counts": {"runs": 1},
            "entitlements": [],
        }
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
            "run_id": "op-1",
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
            run_id="op-1",
            attempt="1",
            digest=hashlib.sha256(raw).hexdigest(),
        )

        # A green but unrelated XML must not stand in for the real PG16 suite.
        pg_xml = self.folder / "junit" / "matching_pg16_zero_skip.xml"
        groups[-1]["junit_sha256"] = write_junit(pg_xml, [("fake", "test_one", "passed")])
        groups[-1]["counts"].update(total=1, passed=1)
        incomplete = json.dumps(receipt).encode()
        rpath.write_bytes(incomplete)
        with self.assertRaisesRegex(ValueError, "missing required cases"):
            rm.verify_operational_receipt(
                self.folder, product_sha=rm.PRODUCT_SHA, tool_sha=self.tool_sha,
                run_id="op-1", attempt="1", digest=hashlib.sha256(incomplete).hexdigest(),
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
                run_id="op-1",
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
            "run_id": "cat-1",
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
            run_id="cat-1",
            attempt="1",
            digest=hashlib.sha256(raw).hexdigest(),
        )

        receipt["catalog_product_sha"] = "e" * 40
        raw2 = json.dumps(receipt).encode("utf-8")
        rpath.write_bytes(raw2)
        with self.assertRaises(ValueError):
            rm.verify_catalog_junction_receipt(
                self.folder,
                product_sha=rm.PRODUCT_SHA,
                catalog_sha=rm.CATALOG_SHA,
                tool_sha=self.tool_sha,
                run_id="cat-1",
                attempt="1",
                digest=hashlib.sha256(raw2).hexdigest(),
            )


if __name__ == "__main__":
    unittest.main()
