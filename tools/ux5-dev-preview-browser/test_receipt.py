"""Offline unit & strict negative tests for run_preview.py."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_preview as rp  # noqa: E402


def make_png(width: int = 1440, height: int = 900, *, blank: bool = False) -> bytes:
    def chunk(name: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(name + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + name + payload + struct.pack(">I", crc)

    row_len = width * 3 + 1
    if blank:
        raw = bytearray(row_len * height)
    else:
        raw = bytearray()
        for y in range(height):
            raw.append(0)  # filter byte = None
            base = y % 251
            row = bytearray(((base + x * 3) % 256 for x in range(width * 3)))
            raw.extend(row)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ReceiptVerifierTests(unittest.TestCase):
    SAMPLE_CID = "b3b7a824-b7f2-4a32-b755-dd76fab04da1"
    ORIGIN = "http://127.0.0.1:43210"
    TOOL_SHA = "1" * 40
    RUN_ID = "999001-1"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.png_bytes = make_png(1440, 900)
        self.trace = self._build_valid_trace(include_favicon_404=False)
        self._write_bundle(self.trace)

    def _har_entry(self, url: str, status: int = 200, *, headers: list[dict] | None = None) -> dict:
        return {
            "request": {"method": "GET", "url": url, "headers": headers or []},
            "response": {"status": status, "headers": [], "content": {"size": 10}},
        }

    def _base_entries(self, api_urls: list[str], *, include_favicon_404: bool) -> list[dict]:
        entries = [
            self._har_entry(f"{self.ORIGIN}/admin/"),
            self._har_entry(f"{self.ORIGIN}/admin/assets/index-DkeVC8xu.js"),
            self._har_entry(f"{self.ORIGIN}/admin/assets/index-C_h7sKW3.css"),
            *(
                self._har_entry(
                    f"{self.ORIGIN}{path}",
                    headers=[{"name": "Authorization", "value": "[REDACTED]"}],
                )
                for path in api_urls
            ),
        ]
        if include_favicon_404:
            entries.append(self._har_entry(f"{self.ORIGIN}/favicon.ico", status=404))
        return entries

    def _build_valid_trace(self, *, include_favicon_404: bool) -> dict:
        specs = {
            "S00.2": {
                "api_urls": ["/api/v1/customers?limit=50", f"/api/v1/customers/{self.SAMPLE_CID}/360"],
                "start_hash": "#/customers",
                "end_hash": f"#/customers/{self.SAMPLE_CID}",
                "customer_id": self.SAMPLE_CID,
                "visible_excerpt": f"客戶 360 合成客戶甲 {self.SAMPLE_CID}",
                "assertions": {"customers_list_status": 200, "customer_360_status": 200},
            },
            "S05.1": {
                "api_urls": ["/api/v1/research-candidates?limit=50", "/api/v1/decision-cases?"],
                "start_hash": "#/research/candidates",
                "end_hash": "#/research/candidates/decision-inbox",
                "visible_excerpt": "決策收件與事件工作頁 待處理事件",
                "assertions": {
                    "research_candidates_status": 200,
                    "decision_cases_status": 200,
                    "item_count": 2,
                    "visible_row_count": 2,
                },
            },
            "S14.1": {
                "api_urls": [
                    "/api/v1/service-cases?limit=25&queue=support",
                    "/api/v1/service-schedule?limit=25&view=unscheduled",
                ],
                "start_hash": "#/support",
                "end_hash": "#/support",
                "visible_excerpt": "目前沒有待安排的到期義務",
                "assertions": {
                    "service_cases_status": 200,
                    "service_schedule_status": 200,
                    "item_count": 0,
                    "source_state": "complete",
                },
            },
        }
        screens = []
        self._hars: dict[str, dict] = {}
        self._consoles: dict[str, str] = {}
        for sid, spec in specs.items():
            har = {"log": {"version": "1.2", "entries": self._base_entries(spec["api_urls"], include_favicon_404=include_favicon_404)}}
            self._hars[sid] = har
            fav_line = (
                f"2026-12-31T00:00:00Z [error] [FAVICON_404_SEPARATED] Failed to load resource: 404 ({self.ORIGIN}/favicon.ico)\n"
                if include_favicon_404
                else ""
            )
            self._consoles[sid] = (
                f"screen={sid}\n"
                "blocking_console_errors=0\n"
                "pageerrors=0\n"
                "request_failures=0\n"
                "blocked_external_requests=0\n"
                f"favicon_requested={'true' if include_favicon_404 else 'false'} "
                f"favicon_status={'404' if include_favicon_404 else 'none'}\n"
                "--- console ---\n"
                f"{fav_line}"
                "--- pageerrors ---\n"
                "--- requestfailed ---\n"
            )
            screens.append(
                {
                    "id": sid,
                    "status": "passed",
                    "viewport": [1440, 900],
                    "locale": "zh-TW",
                    "timezone": "Asia/Taipei",
                    "browser": {"brand": "Google Chrome", "version": "131.0.0.0"},
                    "start_hash": spec["start_hash"],
                    "end_hash": spec["end_hash"],
                    **({"customer_id": spec["customer_id"]} if "customer_id" in spec else {}),
                    "visible_excerpt": spec["visible_excerpt"],
                    "assertions": spec["assertions"],
                    "favicon": {
                        "requested": include_favicon_404,
                        "status": 404 if include_favicon_404 else None,
                        "console_messages": ["Failed to load resource: 404"] if include_favicon_404 else [],
                    },
                    "blocking_console_errors": [],
                    "pageerrors": [],
                    "request_failures": [],
                    "blocked_external_requests": [],
                    "files": {},
                }
            )
        core = {
            rel: {
                "vm_sha256": digest,
                "runner_built_sha256": digest,
                "runner_http_sha256": digest,
                "matches_vm_8181": True,
            }
            for rel, digest in rp.VM_DIST_SHA256.items()
        }
        return {
            "schema": "ux5-dev-preview-browser-receipt/v1",
            "binding": {
                "repository": rp.REPO,
                "product_sha": rp.PINNED_PRODUCT_SHA,
                "tool_sha": self.TOOL_SHA,
                "product_tree": "2" * 40,
                "tool_tree": "3" * 40,
                "tool_files_sha256": "4" * 64,
                "run_id": self.RUN_ID,
                "channel": "chrome",
            },
            "instance_boundary": {
                "same_instance_as_vm_8181": False,
                "direct_vm_8181_verification": False,
                "vm_preview_origin": rp.VM_PREVIEW_ORIGIN,
                "runner_origin": self.ORIGIN,
            },
            "vm_comparison": {
                "vm_product_sha": rp.PINNED_PRODUCT_SHA,
                "vm_inventory_sha256": rp.VM_INVENTORY_SHA256,
                "source_files_matched": rp.VM_SOURCE_COUNT,
                "source_mismatches": 0,
                "core_dist_assets": core,
            },
            "health": {
                "live_status": 200,
                "ready_status": 200,
                "admin_redirect_status": 307,
                "ready": {
                    "status": "ready",
                    "environment": "development",
                    "provider_mode": "synthetic",
                    "module_count": 14,
                    "loaded_modules": 14,
                    "event_contracts": 83,
                    "release_gate_passed": True,
                },
            },
            "seed_summary": {"failures": 0, "requests": 94, "relayed_events": 41},
            "api_negative_checks": {
                "platform_admin_modules_status": 200,
                "sales_modules_status": 403,
                "unauthenticated_customers_status": 401,
            },
            "screens": screens,
        }

    def _write_bundle(self, trace: dict) -> str:
        for screen in trace["screens"]:
            sid = screen["id"]
            har_bytes = (json.dumps(self._hars[sid], ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            con_bytes = self._consoles[sid].encode("utf-8")
            (self.dir / f"{sid}.har").write_bytes(har_bytes)
            (self.dir / f"{sid}.console.txt").write_bytes(con_bytes)
            (self.dir / f"{sid}.png").write_bytes(self.png_bytes)
            screen["files"] = {
                "har": {"path": f"{sid}.har", "bytes": len(har_bytes), "sha256": sha(har_bytes)},
                "console": {"path": f"{sid}.console.txt", "bytes": len(con_bytes), "sha256": sha(con_bytes)},
                "screenshot": {"path": f"{sid}.png", "bytes": len(self.png_bytes), "sha256": sha(self.png_bytes)},
            }
        raw = (json.dumps(trace, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        (self.dir / "receipt.json").write_bytes(raw)
        return sha(raw)

    def _verify(self, receipt_sha: str, **overrides) -> dict:
        params = dict(
            expected_product_sha=rp.PINNED_PRODUCT_SHA,
            expected_tool_sha=self.TOOL_SHA,
            expected_run_id=self.RUN_ID,
            expected_channel="chrome",
            expected_receipt_sha256=receipt_sha,
        )
        params.update(overrides)
        return rp.verify_receipt(self.dir, **params)

    def test_positive_without_favicon_404(self) -> None:
        receipt_sha = self._write_bundle(self.trace)
        result = self._verify(receipt_sha)
        self.assertFalse(result["instance_boundary"]["same_instance_as_vm_8181"])

    def test_positive_with_separated_favicon_404(self) -> None:
        trace = self._build_valid_trace(include_favicon_404=True)
        receipt_sha = self._write_bundle(trace)
        self._verify(receipt_sha)

    def test_sanitize_har_redacts_secrets_and_payloads(self) -> None:
        raw_har = {
            "log": {
                "entries": [
                    {
                        "request": {
                            "url": f"{self.ORIGIN}/api/v1/customers",
                            "headers": [
                                {"name": "Authorization", "value": "Bearer super-secret-token"},
                                {"name": "Cookie", "value": "sid=abc"},
                            ],
                            "cookies": [{"name": "sid", "value": "abc"}],
                            "postData": {"text": "sensitive"},
                        },
                        "response": {
                            "status": 200,
                            "headers": [{"name": "Set-Cookie", "value": "sid=xyz"}],
                            "cookies": [{"name": "sid", "value": "xyz"}],
                            "content": {"size": 4, "text": "body"},
                        },
                    }
                ]
            }
        }
        cleaned, text = rp.sanitize_har(raw_har, ["super-secret-token"])
        entry = cleaned["log"]["entries"][0]
        self.assertEqual(entry["request"]["headers"][0]["value"], "[REDACTED]")
        self.assertEqual(entry["request"]["headers"][1]["value"], "[REDACTED]")
        self.assertEqual(entry["response"]["headers"][0]["value"], "[REDACTED]")
        self.assertNotIn("cookies", entry["request"])
        self.assertNotIn("postData", entry["request"])
        self.assertNotIn("cookies", entry["response"])
        self.assertNotIn("text", entry["response"]["content"])
        self.assertNotIn("super-secret-token", text)

    def test_negative_receipt_sha_mismatch(self) -> None:
        self._write_bundle(self.trace)
        with self.assertRaisesRegex(ValueError, "receipt SHA-256 mismatch"):
            self._verify("0" * 64)

    def test_negative_binding_mismatches(self) -> None:
        receipt_sha = self._write_bundle(self.trace)
        for override, msg in [
            ({"expected_product_sha": "a" * 40}, "product_sha mismatch"),
            ({"expected_tool_sha": "b" * 40}, "tool_sha mismatch"),
            ({"expected_run_id": "999002-1"}, "run_id mismatch"),
            ({"expected_channel": "msedge"}, "channel mismatch"),
        ]:
            with self.subTest(msg=msg), self.assertRaisesRegex(ValueError, msg):
                self._verify(receipt_sha, **override)

    def test_negative_claims_same_instance_as_vm_8181(self) -> None:
        for field in ("same_instance_as_vm_8181", "direct_vm_8181_verification"):
            with self.subTest(field=field):
                trace = copy.deepcopy(self.trace)
                trace["instance_boundary"][field] = True
                receipt_sha = self._write_bundle(trace)
                with self.assertRaisesRegex(ValueError, field):
                    self._verify(receipt_sha)

    def test_negative_vm_comparison_mismatch(self) -> None:
        cases = [
            ("inv", lambda t: t["vm_comparison"].__setitem__("vm_inventory_sha256", "0" * 64), "vm_inventory_sha256"),
            ("src", lambda t: t["vm_comparison"].__setitem__("source_mismatches", 1), "source_mismatches"),
            (
                "js",
                lambda t: t["vm_comparison"]["core_dist_assets"]["apps/admin/dist/assets/index-DkeVC8xu.js"].__setitem__(
                    "runner_http_sha256", "f" * 64
                ),
                "runner_http_sha256",
            ),
        ]
        for label, mutate, msg in cases:
            with self.subTest(label=label):
                trace = copy.deepcopy(self.trace)
                mutate(trace)
                receipt_sha = self._write_bundle(trace)
                with self.assertRaisesRegex(ValueError, msg):
                    self._verify(receipt_sha)

    def test_negative_missing_or_duplicate_screen(self) -> None:
        t1 = copy.deepcopy(self.trace)
        t1["screens"] = t1["screens"][:-1]
        with self.assertRaisesRegex(ValueError, "exact screens"):
            self._verify(self._write_bundle(t1))

        t2 = copy.deepcopy(self.trace)
        t2["screens"].append(copy.deepcopy(t2["screens"][0]))
        with self.assertRaisesRegex(ValueError, "exact screens"):
            self._verify(self._write_bundle(t2))

    def test_negative_missing_file_symlink_and_hash_tamper(self) -> None:
        receipt_sha = self._write_bundle(self.trace)
        png_path = self.dir / "S00.2.png"
        png_path.write_bytes(png_path.read_bytes() + b"x")
        with self.assertRaisesRegex(ValueError, "byte length mismatch|SHA-256 mismatch"):
            self._verify(receipt_sha)

        png_path.unlink()
        with self.assertRaisesRegex(ValueError, "missing or symlink"):
            self._verify(receipt_sha)

        other = self.dir / "other.png"
        other.write_bytes(self.png_bytes)
        png_path.symlink_to(other)
        with self.assertRaisesRegex(ValueError, "missing or symlink"):
            self._verify(receipt_sha)

    def test_negative_invalid_png(self) -> None:
        bad_crc = bytearray(self.png_bytes)
        bad_crc[30] ^= 0xFF
        for label, payload in [
            ("bad_crc", bytes(bad_crc)),
            ("wrong_width", make_png(1280, 900)),
            ("truncated", self.png_bytes[:-20]),
            ("blank", make_png(1440, 900, blank=True)),
        ]:
            with self.subTest(label=label), self.assertRaises(ValueError):
                rp.check_png(payload, (1440, 900))

    def test_negative_unsanitized_har(self) -> None:
        for label, entry in [
            ("bearer", self._har_entry(f"{self.ORIGIN}/api/v1/customers", headers=[{"name": "Authorization", "value": "Bearer abc.def"}])),
            ("cookie", self._har_entry(f"{self.ORIGIN}/api/v1/customers", headers=[{"name": "Cookie", "value": "s=1"}])),
            ("dev_token", self._har_entry(f"{self.ORIGIN}/api/v1/customers", headers=[{"name": "Authorization", "value": "dev-admin-1"}])),
        ]:
            with self.subTest(label=label):
                trace = copy.deepcopy(self.trace)
                self._hars["S00.2"]["log"]["entries"].append(entry)
                receipt_sha = self._write_bundle(trace)
                self._hars["S00.2"]["log"]["entries"].pop()
                with self.assertRaises(ValueError):
                    self._verify(receipt_sha)

    def test_negative_external_origin_in_har(self) -> None:
        self._hars["S00.2"]["log"]["entries"].append(self._har_entry("https://example.com/tracker.js"))
        receipt_sha = self._write_bundle(self.trace)
        with self.assertRaisesRegex(ValueError, "non-runner origin"):
            self._verify(receipt_sha)

    def test_negative_wrong_or_missing_js_asset(self) -> None:
        entries = self._hars["S00.2"]["log"]["entries"]
        for entry in entries:
            if entry["request"]["url"].endswith("index-DkeVC8xu.js"):
                entry["request"]["url"] = f"{self.ORIGIN}/admin/assets/index-uFNxmsBV.js"
        receipt_sha = self._write_bundle(self.trace)
        with self.assertRaisesRegex(ValueError, "missing HTTP 200 for /admin/assets/index-DkeVC8xu.js"):
            self._verify(receipt_sha)

    def test_negative_non_favicon_http_error(self) -> None:
        self._hars["S05.1"]["log"]["entries"].append(self._har_entry(f"{self.ORIGIN}/api/v1/other", status=403))
        receipt_sha = self._write_bundle(self.trace)
        with self.assertRaisesRegex(ValueError, "blocking HTTP 403"):
            self._verify(receipt_sha)

    def test_negative_unseparated_favicon_404(self) -> None:
        self._hars["S00.2"]["log"]["entries"].append(self._har_entry(f"{self.ORIGIN}/favicon.ico", status=404))
        receipt_sha = self._write_bundle(self.trace)
        with self.assertRaisesRegex(ValueError, "not separated in receipt.favicon"):
            self._verify(receipt_sha)

    def test_negative_screen_route_and_api_mismatch(self) -> None:
        # S00.2 UUID mismatch
        t1 = copy.deepcopy(self.trace)
        t1["screens"][0]["end_hash"] = "#/customers/00000000-0000-0000-0000-000000000000"
        with self.assertRaisesRegex(ValueError, "S00.2: wrong end_hash"):
            self._verify(self._write_bundle(t1))

        # S05.1 stuck at candidate queue
        t2 = copy.deepcopy(self.trace)
        t2["screens"][1]["end_hash"] = "#/research/candidates"
        with self.assertRaisesRegex(ValueError, "S05.1: wrong end_hash"):
            self._verify(self._write_bundle(t2))

        # S05.1 wrong decision count
        t3 = copy.deepcopy(self.trace)
        t3["screens"][1]["assertions"]["item_count"] = 1
        with self.assertRaisesRegex(ValueError, "S05.1: item_count != 2"):
            self._verify(self._write_bundle(t3))

        # S14.1 incomplete schedule source
        t4 = copy.deepcopy(self.trace)
        t4["screens"][2]["assertions"]["source_state"] = "unavailable"
        with self.assertRaisesRegex(ValueError, "S14.1: source_state != complete"):
            self._verify(self._write_bundle(t4))

    def test_negative_console_error_and_pageerror(self) -> None:
        # Non-favicon console error in file
        self._consoles["S00.2"] += "2026-12-31T00:00:00Z [error] TypeError: boom\n"
        receipt_sha = self._write_bundle(self.trace)
        with self.assertRaisesRegex(ValueError, "non-favicon console error"):
            self._verify(receipt_sha)

        # Pageerror in receipt
        t2 = copy.deepcopy(self.trace)
        self._consoles["S00.2"] = self._consoles["S00.2"].splitlines()[0] + "\nblocking_console_errors=0\npageerrors=0\nrequest_failures=0\nblocked_external_requests=0\n"
        t2["screens"][0]["pageerrors"] = [{"message": "ReferenceError"}]
        with self.assertRaisesRegex(ValueError, "pageerrors not empty"):
            self._verify(self._write_bundle(t2))

    def test_negative_api_negative_check_regression(self) -> None:
        t1 = copy.deepcopy(self.trace)
        t1["api_negative_checks"]["sales_modules_status"] = 200
        with self.assertRaisesRegex(ValueError, "sales modules != 403"):
            self._verify(self._write_bundle(t1))

        t2 = copy.deepcopy(self.trace)
        t2["api_negative_checks"]["unauthenticated_customers_status"] = 200
        with self.assertRaisesRegex(ValueError, "unauthenticated customers != 401"):
            self._verify(self._write_bundle(t2))

    def test_negative_health_and_seed_regression(self) -> None:
        t1 = copy.deepcopy(self.trace)
        t1["seed_summary"]["failures"] = 1
        with self.assertRaisesRegex(ValueError, "seed failures != 0"):
            self._verify(self._write_bundle(t1))

        t2 = copy.deepcopy(self.trace)
        t2["health"]["ready"]["event_contracts"] = 82
        with self.assertRaisesRegex(ValueError, "event_contracts != 83"):
            self._verify(self._write_bundle(t2))


if __name__ == "__main__":
    unittest.main()
