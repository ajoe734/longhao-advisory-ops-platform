"""Hosted UC-03 collector, Linux PG16 operational runner, catalog-junction runner, and offline receipt verifiers."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4
import xml.etree.ElementTree as ET
import zlib

HERE = Path(__file__).resolve().parent
PRODUCT_SHA = "ec5beb8e535639738e1f5df523523993758eb2ae"
CATALOG_SHA = PRODUCT_SHA
TENANT_ID = "3e624789-e990-5c6b-bf39-82de2afce2c8"
VIEWPORT = (1440, 900)
VALID_STATUSES = ("passed", "failed", "not_run")
VALID_CHANNELS = {"chrome": "Google Chrome", "msedge": "Microsoft Edge"}
BROWSER_VERIFIED = "Receipt verified OK"
OPERATIONAL_VERIFIED = "Operational receipt verified OK"
CATALOG_VERIFIED = "Catalog junction receipt verified OK"
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
SAFE_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+\.png$")
ORIGIN_RE = re.compile(r"^http://127\.0\.0\.1:[1-9]\d{3,4}$")

ROWS = [
    "S03.1-eligible",
    "UC-03-A-N01",
    "AUTH-DENIED",
    "S03.1-stale",
    "UC-03-A-E01",
    "S03.2-clarifiable",
    "UC-03-A-E02",
    "S03.1-no_match",
    "S03.2-rule_conflict",
    "UC-03-B-E01",
    "S03.2-waiting_customer",
    "UC-03-B-N01",
    "UC-03-B-E02",
    "S03.1-source_unavailable",
    "S03.2-existing_service_pending",
    "UC-03-C-N01",
    "UC-03-C-E02",
    "UC-03-C-E01",
    "RECOVERY-UNKNOWN",
]

ROW_SPECS: dict[str, dict[str, object]] = {
    "S03.1-eligible": {
        "phase": "phase_1_eligible",
        "assertions": (
            "開啟適合度評估", "原案客戶", "客戶 ID 與原案不符。",
            "查看評估", "原案客戶", "客戶 ID 與原案不符。",
            "符合資格", "模型組合比較", "尚無新資料、新規則或核定重評事件，暫不需重新評估。",
        ),
        "drawer_assertions": frozenset(),
    },
    "UC-03-A-N01": {
        "phase": "phase_1_eligible",
        "assertions": (
            "僅列出符合資格且目前可訂閱的組合。最終選擇由會員在網站決定，選擇時會再次驗證。",
            "符合資格 · 符合該次評估規則",
            "適合度釐清與重大變動處理",
            "有可申辦的既有組合",
            "最終選擇由會員在網站決定，業務不能解除限制。",
        ),
        "drawer_assertions": frozenset({"符合資格 · 符合該次評估規則", "適合度釐清與重大變動處理"}),
    },
    "AUTH-DENIED": {
        "phase": "phase_1_eligible",
        "assertions": ("此評估不存在或不在你的授權範圍。",),
        "drawer_assertions": frozenset(),
    },
    "S03.1-stale": {
        "phase": "phase_5_impact",
        "assertions": ("結果已過期", "此結果不可供新申辦，請先核對目前評估。"),
        "drawer_assertions": frozenset(),
    },
    "UC-03-A-E01": {
        "phase": "phase_1_eligible",
        "assertions": ("目前不可訂閱", "平衡模型", "model-b", "符合資格 · 符合該次評估規則"),
        "drawer_assertions": frozenset({"model-b", "符合資格 · 符合該次評估規則"}),
    },
    "S03.2-clarifiable": {
        "phase": "phase_2_missing_data",
        "assertions": ("可釐清", "投資期限：要求 至少 12 個月／客戶 尚未回答"),
        "drawer_assertions": frozenset({"可釐清", "投資期限：要求 至少 12 個月／客戶 尚未回答"}),
    },
    "UC-03-A-E02": {
        "phase": "phase_2_missing_data",
        "assertions": ("需釐清 · 客戶尚未提供投資期限", "已登記釐清。", "目前匹配結果與原案評估不符，無法送出。", "開啟適合度評估", "原案客戶", "符合資格"),
        "drawer_assertions": frozenset({"需釐清 · 客戶尚未提供投資期限"}),
    },
    "S03.1-no_match": {
        "phase": "phase_3_no_match",
        "assertions": ("目前無可提供的合適組合", "無匹配原因 投資期限短於模型要求 1 人"),
        "drawer_assertions": frozenset(),
    },
    "S03.2-rule_conflict": {
        "phase": "phase_3_no_match",
        "assertions": ("判斷與規則衝突",),
        "drawer_assertions": frozenset({"判斷與規則衝突"}),
    },
    "UC-03-B-E01": {
        "phase": "phase_3_no_match",
        "assertions": ("已保存：提出產品或規則檢討。規則結果與契約不變。",),
        "drawer_assertions": frozenset(),
    },
    "S03.2-waiting_customer": {
        "phase": "phase_3_no_match",
        "assertions": ("等待客戶", "項目 answers_version · 客戶尚未回覆"),
        "drawer_assertions": frozenset({"等待客戶", "項目 answers_version · 客戶尚未回覆"}),
    },
    "UC-03-B-N01": {
        "phase": "phase_3_no_match",
        "assertions": ("已回覆待重評", "目前匹配結果與原案評估不符，無法送出。", "開啟適合度評估", "原案客戶", "目前無可提供的合適組合", "已確認無可提供方案"),
        "drawer_assertions": frozenset({"已回覆待重評", "已確認無可提供方案"}),
    },
    "UC-03-B-E02": {
        "phase": "phase_4_source_failure",
        "assertions": ("暫時無法評估 · 型錄或固定方案來源暫不可用", "0／0", "100%（1／1）"),
        "drawer_assertions": frozenset(),
    },
    "S03.1-source_unavailable": {
        "phase": "phase_4_source_failure",
        "assertions": ("暫時無法評估", "此區資料無法取得", "舊結果已過期，不可供新申辦"),
        "drawer_assertions": frozenset(),
    },
    "S03.2-existing_service_pending": {
        "phase": "phase_5_impact",
        "assertions": ("既有服務待決", "受影響契約 1 件"),
        "drawer_assertions": frozenset(),
    },
    "UC-03-C-N01": {
        "phase": "phase_5_impact",
        "assertions": (
            "已保存：既有服務處理建議。規則結果與契約不變。",
            "歷史評估 · 唯讀",
            "契約處理建議・續行原服務",
            "合成續行原服務建議",
        ),
        "drawer_assertions": frozenset(),
    },
    "UC-03-C-E02": {
        "phase": "phase_6_upgrade_denied",
        "assertions": (
            "無匹配 · 適合度未通過，停止推薦",
            "不合適的服務",
            "leveraged_fx",
            "升級申辦不符合，原契約另行判斷",
            "未使用模型的契約 1 件，依原契約條件另行判斷。",
            "生效中 · RESEARCH_ACCESS",
        ),
        "drawer_assertions": frozenset({"無匹配 · 適合度未通過，停止推薦", "不合適的服務", "leveraged_fx"}),
    },
    "UC-03-C-E01": {
        "phase": "phase_7_overdue",
        "assertions": ("需釐清 · 投資屬性已到期或資料不足", "逾期未重評 1", "目前匹配結果與原案評估不符，無法送出。", "開啟適合度評估", "原案客戶", "符合資格"),
        "drawer_assertions": frozenset({"需釐清 · 投資屬性已到期或資料不足"}),
    },
    "RECOVERY-UNKNOWN": {
        "phase": "phase_8_recovery_unknown",
        "assertions": (
            "結果未知",
            "目前資料無法確認原請求結果。若原請求未送達，重播將執行原操作。",
            "結果未知",
            "目前資料無法確認原請求結果。若原請求未送達，重播將執行原操作。",
            "無權限或找不到評估",
            "參考代碼：",
            "已保存：確認無可提供方案。規則結果與契約不變。",
            "以送出時的版本核對收據，不會套用到新評估。",
            "已核對原命令收據（確認無可提供方案），未再次執行。",
        ),
        "drawer_assertions": frozenset(),
    },
}

EXPECTED_PHASE_WRITES_FULL: dict[str, tuple[tuple[str, str, int | str], ...]] = {
    "phase_1_eligible": (("/evaluations", "evaluate", 200),),
    "phase_2_missing_data": (("/evaluations", "request_clarification", 200), ("/evaluations", "evaluate", 200)),
    "phase_3_no_match": (
        ("/clarification", "explain", 200),
        ("/clarification", "propose_rule_review", 200),
        ("/evaluations", "evaluate", 200),
        ("/clarification", "confirm_no_match", 200),
    ),
    "phase_4_source_failure": (("/clarification", "report_source_failure", 200), ("/evaluations", "evaluate", 200)),
    "phase_5_impact": (("/evaluations", "evaluate", 200), ("/clarification", "propose_service_handling", 200)),
    "phase_6_upgrade_denied": (),
    "phase_7_overdue": (("/evaluations", "evaluate", 200),),
    "phase_8_recovery_unknown": (
        ("/clarification", "confirm_no_match", "FAILED"),
        ("/clarification", "confirm_no_match", "FAILED"),
        ("/clarification", "confirm_no_match", 200),
        ("/clarification", "confirm_no_match", 200),
    ),
}

EXPECTED_PHASE_WRITES_PILOT: dict[str, tuple[tuple[str, str, int | str], ...]] = {
    "phase_1_eligible": (("/evaluations", "evaluate", 200),),
}

PHASES = [
    "phase_1_eligible",
    "phase_2_missing_data",
    "phase_3_no_match",
    "phase_4_source_failure",
    "phase_5_impact",
    "phase_6_upgrade_denied",
    "phase_7_overdue",
    "phase_8_recovery_unknown",
]

KNOWN_LIMITATIONS = [
    {
        "id": "policy_pending_approval",
        "status": "known_limitation_not_passed",
        "summary": "門檻、重評週期與人工覆核範圍待具名業務核定。",
    },
    {
        "id": "product_restrictions_no_source",
        "status": "known_limitation_not_passed",
        "summary": "產品限制目前沒有資料來源（僅列出市場限制）。",
    },
    {
        "id": "clarification_no_attachments",
        "status": "known_limitation_not_passed",
        "summary": "釐清說明僅能填寫文字，不能附證據檔。",
    },
    {
        "id": "overdue_notice_channel_unconnected",
        "status": "known_limitation_not_passed",
        "summary": "逾期通知僅有合成紀錄與查詢端點，正式外部通知通道、對客範本與期限為 TBD 未接通。",
    },
]

OPERATIONAL_GROUP_NAMES = [
    "matching",
    "kyc_suitability_core",
    "kyc_suitability_worker_http",
    "contracts_entitlements_core",
    "contracts_entitlements_worker_http",
    "ux5_subscription",
    "qa_matching_related",
    "ux5_uat_matching_offline",
    "matching_pg16_zero_skip",
]

CATALOG_JUNCTION_GROUP_NAMES = [
    "catalog_sales",
    "catalog_subflow",
    "qa_catalog",
    "matching_a_e01",
]

REQUIRED_CATALOG_PAUSE_TESTS = [
    "test_catalog_pause_prevents_new_subscription_after_selection",
    "test_catalog_pause_after_checkout_blocks_starting_signature",
    "test_catalog_pause_preserves_active_addon_and_checks_the_next_period_again",
]


REQUIRED_CASES = {
    "matching": {
        "test_staff_reads_and_replays_check_sale_without_changing_the_evaluation",
        "test_clarification_receipt_before_profile_completion_cannot_write_to_later_run",
        "test_original_receipt_after_assessment_change_never_writes_to_new_case[evaluate]",
        "test_original_receipt_after_assessment_change_never_writes_to_new_case[request_clarification]",
        "test_original_receipt_after_assessment_change_never_writes_to_new_case[confirm_no_match]",
    },
    "matching_a_e01": {"test_a_e01_a_pause_during_evaluation_keeps_the_other_model_and_voids_the_old_choice"},
    "catalog_sales": set(REQUIRED_CATALOG_PAUSE_TESTS),
    "matching_pg16_zero_skip": {
        "test_rebuilt_postgres_repository_and_service_reach_the_same_conclusion",
        "test_configured_postgres_host_serves_the_route_without_new_revisions",
        "test_seeded_numbered_upgrade_preserves_history_and_receipts[template0]",
        "test_existing_store_refused_without_changing_originals[dev12]",
        "test_existing_store_refused_without_changing_originals[reinstall]",
        "test_forced_tenant_isolation_and_append_only_grants",
        "test_service_suspension_reasons_proposal_rls_and_grants",
        "test_restart_preserves_exact_receipts_and_historical_handoff",
        "test_first_write_competition[True]",
        "test_first_write_competition[False]",
        "test_rollback_after_audit_and_outbox[before_insert]",
        "test_rollback_after_audit_and_outbox[commit]",
        "test_denied_replays_and_cross_tenant_routes",
        "test_database_scope_protection_and_host_guards",
        "test_kyc_and_workers_use_same_tenant_store",
    },
}


def missing_cases(group, details):
    return sorted(REQUIRED_CASES.get(group, set()) - {c["name"] for c in details if c["outcome"] == "passed"})


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def manifest() -> dict[str, dict[str, object]]:
    return parse_manifest((HERE / "README.md").read_text(encoding="utf-8"))


def parse_manifest(markdown: str) -> dict[str, dict[str, object]]:
    header = "|列|階段|角色|入口與操作|終態|必要畫面斷言|"
    require(header in markdown, "manifest header missing")
    table = markdown.split(header, 1)[1].strip().split("\n\n", 1)[0]
    lines = table.splitlines()
    require(len(lines) >= 2 and lines[0].startswith("|---"), "manifest separator missing")
    rows = [line.strip("|").split("|") for line in lines[1:]]
    require(
        all(len(r) == 6 and all(cell.strip() for cell in r) for r in rows),
        "malformed manifest row",
    )
    row_ids = [r[0].strip() for r in rows]
    require(len(row_ids) == len(set(row_ids)), "duplicate manifest row")
    require(row_ids == ROWS, f"missing or unexpected manifest rows: {row_ids}")
    parsed: dict[str, dict[str, object]] = {}
    for row in rows:
        row_id, phase, role, entry, terminal, raw_assertions = [c.strip() for c in row]
        require(phase in PHASES, f"unknown phase {phase} for {row_id}")
        raw_assert = raw_assertions.strip("`").strip()
        assertions = [part.strip() for part in raw_assert.split(",") if part.strip()]
        require(bool(assertions), f"empty assertions for {row_id}")
        expected_spec = ROW_SPECS[row_id]
        require(phase == expected_spec["phase"], f"manifest phase mismatch for {row_id}: {phase}")
        require(
            tuple(assertions) == expected_spec["assertions"],
            f"manifest required assertions mismatch for {row_id}: {assertions}",
        )
        parsed[row_id] = {
            "phase": phase,
            "role": role,
            "entry": entry,
            "terminal": terminal,
            "assertions": assertions,
            "drawer_assertions": sorted(expected_spec["drawer_assertions"]),
        }
    return parsed


def png_check(data: bytes, width: int = 1440, height: int = 900) -> None:
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), "PNG signature")
    offset = 8
    compressed = bytearray()
    color = None
    while offset < len(data):
        require(offset + 8 <= len(data), "truncated PNG chunk header")
        size, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + size
        require(
            end + 4 <= len(data)
            and (zlib.crc32(data[offset + 4 : end]) & 0xFFFFFFFF)
            == int.from_bytes(data[end : end + 4], "big"),
            "PNG checksum",
        )
        payload = data[offset + 8 : end]
        if offset == 8:
            require(kind == b"IHDR" and size == 13, "PNG header")
            w, h, depth, color, method, filters, interlace = struct.unpack(">IIBBBBB", payload)
            require(
                (w, h, depth, method, filters, interlace) == (width, height, 8, 0, 0, 0)
                and color in (2, 6),
                f"wrong viewport {w}x{h}",
            )
        elif kind == b"IDAT":
            compressed.extend(payload)
        elif kind == b"IEND":
            require(size == 0 and end + 4 == len(data) and color is not None, "PNG tail")
            decoder = zlib.decompressobj()
            length = (width * (3 if color == 2 else 4) + 1) * height
            pixels = decoder.decompress(compressed, length + 1)
            require(decoder.eof and not decoder.unused_data and len(pixels) == length, "PNG pixels")
            return
        offset = end + 4
    raise ValueError("incomplete PNG")


@contextmanager
def fixture_loop(config, platform: str):
    if platform != "win32":
        yield
        return
    import asyncio
    from unittest.mock import patch

    with patch.object(config, "get_loop_factory", lambda self: asyncio.SelectorEventLoop):
        yield


def _clean_env() -> dict[str, str]:
    keep = {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "PROGRAMDATA",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "HOMEDRIVE",
        "HOMEPATH",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "HOME",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(
        LONGHAO_ENV="test",
        LONGHAO_SYNTHETIC_PROVIDERS="true",
        LONGHAO_ALLOW_MISSING_MODULES="false",
        LONGHAO_BIND_HOST="127.0.0.1",
        LONGHAO_DECISION_SQLITE_PATH=":memory:",
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        GIT_TERMINAL_PROMPT="0",
        PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1",
    )
    return env


def _iso_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _serve_main(runtime_dir: Path, product_dir: Path, token: str) -> None:
    import uvicorn
    from fastapi.testclient import TestClient

    product_str = str(product_dir)
    for entry in (str(product_dir / "apps/api/src"), product_str):
        if entry not in sys.path:
            sys.path.insert(0, entry)

    from longhao_platform import synthetic_seed as seed
    from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
    from longhao_platform.http import create_app
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    from longhao_platform.synthetic_seed import _consent, iso
    from longhao_platform.synthetic_world import existing_world
    from modules.compliance.gate import (
        CUSTOMER_DISPLAY,
        MODEL_SIGNAL_SUBSCRIPTION,
        SERVICE_ACTIVATION,
    )
    from modules.contracts_entitlements.domain import wire_time
    from modules.kyc_suitability.domain import ActorContext
    from modules.matching.domain import Listing, Offer
    from qa.test_ux_v4_compliance import CompanyAuthorityFixture
    from qa.test_ux_v4_matching import catalog as base_catalog, matching_snapshot, read_assessment, ready_profile
    from qa.test_ux_v4_profile import _asset, _registration
    from qa.test_ux_v4_subscriptions import APPLICATIONS, check_and_accept, model_checkout, pay, prepare_catalog, sign
    from tests.modules.matching.test_ux5_matching_subflow_behavior import RESEARCH, HIGH_RISK, horizon, review_kyc

    class RevocableAuthenticator(SyntheticAuthenticator):
        def __init__(self) -> None:
            super().__init__()
            self.revoked_keys: set[str] = set()

        def authenticate(self, request):
            principal = super().authenticate(request)
            auth_header = request.headers.get("authorization", "")
            for key in self.revoked_keys:
                persona = PERSONAS_BY_KEY.get(key)
                if persona and auth_header == persona.authorization:
                    return replace(principal, enabled=False)
            return principal

    def subject_of(data):
        return {key: data[key] for key in (
            "id", "customer_id", "application_id", "tenant_id", "version", "questionnaire_version", "rule_version",
        )}

    def build_phase_app(phase_id: str) -> dict[str, object]:
        authority = CompanyAuthorityFixture()
        authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
        authenticator = RevocableAuthenticator()
        runtime = PlatformRuntime.bootstrap(authenticator=authenticator, company_approvals=authority)
        app = create_app(runtime)
        world = existing_world(runtime)
        with TestClient(app) as client:
            readiness = client.get("/health/ready")
            require(readiness.status_code == 200 and readiness.json()["loaded_modules"] == 14, "runtime not ready")
            summary = seed.seed_app(app, runtime)
            require(not summary["failures"], f"seed failures: {summary['failures']}")
            customer = summary["customers"][0]
            seeder = seed.Seeder(client, world)
            inputs = world.service("M03", "matching_inputs")
            matching_svc = world.service("M03", "matching")
            original_read = inputs.read
            state = {
                "phase_id": phase_id,
                "app": app,
                "runtime": runtime,
                "world": world,
                "authority": authority,
                "authenticator": authenticator,
                "summary": summary,
                "customer": customer,
                "customer_id": customer["customer_id"],
                "assessment_id": customer["suitability_assessment_id"],
                "application_id": customer["application_id"],
                "kyc_submission_id": customer["kyc_submission_id"],
                "contract_id": customer["contract_id"],
                "inputs": inputs,
                "original_read": original_read,
                "source_timeout": False,
                "matching": matching_svc,
                "now": seeder.now,
                "transitions": [],
                "extra": {},
            }

            def auth(persona: str) -> dict[str, str]:
                return {"Authorization": PERSONAS_BY_KEY[persona].authorization}

            def send(persona: str, method: str, path: str, body=None, *, version=None, key=None):
                headers = auth(persona) | {"Idempotency-Key": key or str(uuid4())}
                if version is not None:
                    headers["If-Match"] = f'"{version}"'
                if method == "GET":
                    return client.get(path, headers=auth(persona))
                return client.post(path, headers=headers, json=body)

            def assess(services, *, decision="suitable", risk="medium", answers=(), days=180,
                       due_delta: timedelta | None = None, application=None, kyc=None, now_ref=None):
                ref_now = now_ref or state["now"]
                app_id = application or state["application_id"]
                url = f"/api/v1/applications/{app_id}"
                app_res = send("cms-operator", "GET", url)
                require(app_res.status_code == 200, app_res.text)
                due_at = ref_now + (due_delta if due_delta is not None else timedelta(days=days))
                body = {
                    "kyc_submission_id": kyc or state["kyc_submission_id"],
                    "service_codes": list(services),
                    "decision": decision,
                    "questionnaire_version": "m03-suitability-questionnaire-v1",
                    "rule_version": "m03-suitability-rule-v1",
                    "answers": [
                        {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": [risk]},
                        {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"},
                        *answers,
                    ],
                    "conditions": [],
                    "reason_code": "synthetic_review",
                    "next_review_due_at": iso(due_at),
                }
                res = send("suitability-reviewer", "POST", url + "/suitability-assessments", body,
                           version=app_res.json()["version"])
                if res.status_code == 412:
                    res = send("suitability-reviewer", "POST", url + "/suitability-assessments", body,
                               version=res.json()["current_version"])
                require(res.status_code == 201, res.text)
                state["assessment_id"] = res.json()["id"]
                return res.json()

            def set_facts(*, risks=("low", "moderate"), markets=("US",)):
                row = send("suitability-reviewer", "GET", f"/api/v1/suitability-assessments/{state['assessment_id']}")
                require(row.status_code == 200, row.text)
                data = row.json()
                inputs.set_profile_facts(
                    state["customer_id"],
                    data["id"],
                    data["version"],
                    allowed_risks=risks,
                    restricted_markets=markets,
                )
                return data

            def make_catalog(risk_at=None, model_refs=None, **overrides):
                at = risk_at or datetime.now(UTC)
                listings, offers = base_catalog(summary, at)
                if model_refs is not None:
                    wanted = set(model_refs)
                    listings = tuple(row for row in listings if row.portfolio_ref in wanted)
                    offers = tuple(row for row in offers if row.portfolio_ref in wanted)
                if overrides:
                    listings = tuple(replace(row, **overrides) for row in listings)
                return listings, offers

            if phase_id == "phase_1_eligible":
                assess([RESEARCH], answers=horizon("24", "low", "moderate"))
                set_facts(risks=("low", "moderate"), markets=("US",))
                listings, offers = make_catalog()
                listings = tuple(
                    replace(row, min_horizon_months=12, liquidity_needs=frozenset({"low", "medium"}))
                    if row.portfolio_ref == "model-b" else row
                    for row in listings
                )
                inputs.set_catalog(listings, offers)
                state["extra"]["catalog_risk_at"] = _iso_utc(listings[0].risk_as_of)

            elif phase_id == "phase_2_missing_data":
                assess([RESEARCH], answers=())
                set_facts(risks=("low", "moderate"), markets=("US",))
                listings, offers = make_catalog(
                    model_refs=["model-a"],
                    min_horizon_months=12,
                    liquidity_needs=frozenset({"low", "medium"}),
                )
                inputs.set_catalog(listings, offers)
                world.tick()

            elif phase_id == "phase_3_no_match":
                assess([RESEARCH], answers=horizon("3", "high", "low"))
                set_facts(risks=("low", "moderate"), markets=("US",))
                listings, offers = make_catalog(
                    model_refs=["model-a"],
                    min_horizon_months=12,
                    liquidity_needs=frozenset({"low", "medium"}),
                )
                inputs.set_catalog(listings, offers)
                world.tick()

            elif phase_id == "phase_4_source_failure":
                assess([RESEARCH], answers=horizon("24", "low", "low"))
                set_facts(risks=("low", "moderate"), markets=("US",))
                inputs.set_catalog((), ())
                world.tick()

            elif phase_id == "phase_5_impact":
                assess([RESEARCH, MODEL_SIGNAL_SUBSCRIPTION], answers=horizon("24", "low", "moderate"))
                customer["suitability_assessment_id"] = state["assessment_id"]
                plat = (seeder, authority, summary["configuration"], customer)
                upgrade = model_checkout(plat, ["model-b"])
                contract_id = check_and_accept(seeder, state["customer_id"], upgrade)
                pay(seeder, state["customer_id"], contract_id, upgrade["application_id"], "1200.00")
                world.tick()
                # Ensure the latest assessment has profile facts and tick for evaluation #1 (model-b supported).
                latest_assessment = seeder.call(
                    "suitability-reviewer",
                    "GET",
                    f"/applications/{upgrade['application_id']}/suitability-assessments",
                )
                if latest_assessment.status == 200 and latest_assessment.body.get("items"):
                    state["assessment_id"] = latest_assessment.body["items"][-1]["id"]
                set_facts(risks=("low", "moderate"), markets=("US",))
                world.tick()
                state["extra"]["model_b_application_id"] = upgrade["application_id"]
                state["extra"]["model_b_contract_id"] = contract_id

            elif phase_id == "phase_6_upgrade_denied":
                assess([RESEARCH, MODEL_SIGNAL_SUBSCRIPTION], answers=horizon("24", "low", "moderate"))
                customer["suitability_assessment_id"] = state["assessment_id"]
                plat = (seeder, authority, summary["configuration"], customer)
                upgrade = model_checkout(plat, ["model-b"])
                application = upgrade["application_id"]
                signature = sign(seeder, state["customer_id"], upgrade)

                class _DeskLike:
                    def __init__(self) -> None:
                        self.seeder = seeder
                        self.customer = state["customer_id"]
                        self.now = seeder.now

                kyc_id = review_kyc(_DeskLike(), application, signature)
                original_assessment = send(
                    "suitability-reviewer", "GET", f"/api/v1/suitability-assessments/{state['assessment_id']}"
                ).json()
                state["extra"]["original_assessment_id"] = original_assessment["id"]
                state["extra"]["upgrade_application_id"] = application
                assess(
                    [MODEL_SIGNAL_SUBSCRIPTION, HIGH_RISK],
                    decision="not_suitable",
                    risk="low",
                    application=application,
                    kyc=kyc_id,
                )
                world.tick()

            elif phase_id == "phase_7_overdue":
                assess([RESEARCH, MODEL_SIGNAL_SUBSCRIPTION], answers=horizon("24", "low", "low"), due_delta=timedelta(hours=2))
                set_facts(risks=("low", "moderate"), markets=("US",))
                a_row = send("suitability-reviewer", "GET", f"/api/v1/suitability-assessments/{state['assessment_id']}").json()
                due_at = datetime.fromisoformat(a_row["next_review_due_at"].replace("Z", "+00:00"))
                eval_base = due_at - timedelta(hours=1)
                state["extra"]["eval_base"] = _iso_utc(eval_base)
                state["extra"]["due_at"] = _iso_utc(due_at)
                matching_svc.clock = lambda t=eval_base: t
                listings, offers = base_catalog(summary, eval_base)
                offers = tuple(
                    replace(o, valid_from=eval_base - timedelta(days=1), valid_until=eval_base + timedelta(days=30))
                    for o in offers
                )
                inputs.set_catalog(listings, offers)
                world.tick()
                m_view = send("member-a", "GET", "/api/v1/member/portfolio-matching")
                require(m_view.status_code == 200, m_view.text)
                sel = send(
                    "member-a",
                    "POST",
                    "/api/v1/member/portfolio-matching/selection",
                    {"action": "select", "portfolio_refs": ["model-a"]},
                    version=m_view.json()["version"],
                )
                require(sel.status_code == 200, sel.text)
                state["extra"]["old_handoff_id"] = sel.json()["handoff_id"]

            elif phase_id == "phase_8_recovery_unknown":
                assess([RESEARCH], answers=horizon("3", "high", "low"))
                set_facts(risks=("low", "moderate"), markets=("US",))
                listings, offers = make_catalog(
                    model_refs=["model-a"],
                    min_horizon_months=12,
                    liquidity_needs=frozenset({"low", "medium"}),
                )
                inputs.set_catalog(listings, offers)
                world.tick()
            else:
                raise ValueError(f"unknown phase: {phase_id}")

            # Refresh subject metadata after phase setup.
            final_assessment = send(
                "suitability-reviewer", "GET", f"/api/v1/suitability-assessments/{state['assessment_id']}"
            ).json()
            state["subject"] = subject_of(final_assessment)
            if phase_id == "phase_1_eligible":
                state["extra"]["other_customer_id"] = summary["customers"][1]["customer_id"]
            return state

    def read_m02_contracts_and_entitlements(state: dict[str, object]) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
        world = state["world"]
        m02 = world.modules.get("M02")
        if m02 is None:
            return [], []
        contracts = m02.repository.read(
            lambda st: sorted(
                [
                    {
                        "contract_id": row.id,
                        "version": row.version,
                        "status": row.status,
                    }
                    for (owner, _), row in st.contracts.items()
                    if owner == world.tenant_id and row.customer_id == state["customer_id"]
                ],
                key=lambda r: r["contract_id"],
            )
        )
        entitlements = m02.repository.read(
            lambda st: sorted(
                [
                    {
                        "contract_id": row.contract_id,
                        "service_code": row.feature_code,
                        "state": row.status,
                        "version": row.version,
                    }
                    for (owner, _), row in st.entitlements.items()
                    if owner == world.tenant_id and row.customer_id == state["customer_id"]
                ],
                key=lambda r: (r["contract_id"], r["service_code"]),
            )
        )
        return contracts, entitlements

    def read_work_items(client: TestClient, *, contract_id: str | None = None) -> tuple[list[dict[str, object]], list[dict[str, object]], list[dict[str, object]]]:
        contract_work_items: list[dict[str, object]] = []
        cms_work_items: list[dict[str, object]] = []
        non_contract_operator_handling_items: list[dict[str, object]] = []
        for actor_key, bucket in (("contract-operator", contract_work_items), ("cms-operator", cms_work_items)):
            res = client.get(
                "/api/v1/work-items",
                headers={"Authorization": PERSONAS_BY_KEY[actor_key].authorization},
            )
            if res.status_code == 200:
                bucket.extend(
                    [row for row in res.json().get("items", []) if row.get("source") == "適合度釐清"]
                )
        for actor_key in ("suitability-reviewer", "cms-operator", "sales"):
            res = client.get(
                "/api/v1/work-items",
                headers={"Authorization": PERSONAS_BY_KEY[actor_key].authorization},
            )
            if res.status_code == 200:
                for row in res.json().get("items", []):
                    wid = str(row.get("work_item_id", ""))
                    if wid.startswith("matching-handling:") and (contract_id is None or wid == f"matching-handling:{contract_id}"):
                        non_contract_operator_handling_items.append({"actor": actor_key, "work_item_id": wid})
        return contract_work_items, cms_work_items, non_contract_operator_handling_items

    def check_old_handoff_invalidated(send, state: dict[str, object], *, check_select_paused: bool = False) -> dict[str, object]:
        old_handoff_id = str(state["extra"].get("old_handoff_id") or "")
        require(bool(old_handoff_id), "missing old_handoff_id")
        m_view = send("member-a", "GET", "/api/v1/member/portfolio-matching")
        require(m_view.status_code == 200, m_view.text)
        m_body = m_view.json()
        chk = send(
            "member-a",
            "POST",
            "/api/v1" + APPLICATIONS,
            {
                "plan_id": "model_signal",
                "handoff_id": old_handoff_id,
                "preceding_contract_id": state["contract_id"],
            },
        )
        def _problem_code(res) -> str | None:
            ctype = res.headers.get("content-type", "").lower()
            if "json" not in ctype:
                return None
            data = res.json()
            return data.get("code") if isinstance(data, dict) else None

        out: dict[str, object] = {
            "old_handoff_id": old_handoff_id,
            "member_handoff_id": m_body.get("handoff_id"),
            "member_candidates": [row["portfolio_ref"] for row in m_body.get("candidates", [])],
            "checkout_status": chk.status_code,
            "checkout_code": _problem_code(chk),
        }
        if check_select_paused:
            sel = send(
                "member-a",
                "POST",
                "/api/v1/member/portfolio-matching/selection",
                {"action": "select", "portfolio_refs": ["model-a"]},
                version=m_body["version"],
            )
            out["select_paused_status"] = sel.status_code
            out["select_paused_code"] = _problem_code(sel)
        return out

    def apply_transition(state: dict[str, object], action: str, payload: dict[str, object]) -> dict[str, object]:
        world = state["world"]
        inputs = state["inputs"]
        summary = state["summary"]
        matching_svc = state["matching"]
        authenticator = state["authenticator"]
        customer_id = state["customer_id"]
        app = state["app"]
        result: dict[str, object] = {"action": action}

        with TestClient(app) as client:
            def auth(persona: str) -> dict[str, str]:
                return {"Authorization": PERSONAS_BY_KEY[persona].authorization}

            def send(persona: str, method: str, path: str, body=None, *, version=None):
                headers = auth(persona) | {"Idempotency-Key": str(uuid4())}
                if version is not None:
                    headers["If-Match"] = f'"{version}"'
                if method == "GET":
                    return client.get(path, headers=auth(persona))
                return client.post(path, headers=headers, json=body)

            def assess_latest(answers, days=180):
                url = f"/api/v1/applications/{state['application_id']}"
                app_res = send("cms-operator", "GET", url)
                require(app_res.status_code == 200, app_res.text)
                body = {
                    "kyc_submission_id": state["kyc_submission_id"],
                    "service_codes": [RESEARCH],
                    "decision": "suitable",
                    "questionnaire_version": "m03-suitability-questionnaire-v1",
                    "rule_version": "m03-suitability-rule-v1",
                    "answers": [
                        {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]},
                        {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"},
                        *answers,
                    ],
                    "conditions": [],
                    "reason_code": "synthetic_review",
                    "next_review_due_at": iso(state["now"] + timedelta(days=days)),
                }
                res = send("suitability-reviewer", "POST", url + "/suitability-assessments", body,
                           version=app_res.json()["version"])
                if res.status_code == 412:
                    res = send("suitability-reviewer", "POST", url + "/suitability-assessments", body,
                               version=res.json()["current_version"])
                require(res.status_code == 201, res.text)
                data = res.json()
                state["assessment_id"] = data["id"]
                inputs.set_profile_facts(
                    customer_id,
                    data["id"],
                    data["version"],
                    allowed_risks={"low", "moderate"},
                    restricted_markets={"US"},
                )
                result["replacement"] = subject_of(data)
                return data

            if action == "member_select":
                refs = list(payload.get("portfolio_refs") or ["model-a"])
                m_view = send("member-a", "GET", "/api/v1/member/portfolio-matching")
                require(m_view.status_code == 200, m_view.text)
                sel = send(
                    "member-a",
                    "POST",
                    "/api/v1/member/portfolio-matching/selection",
                    {"action": "select", "portfolio_refs": refs},
                    version=m_view.json()["version"],
                )
                require(sel.status_code == 200, sel.text)
                if "old_handoff_id" in state["extra"]:
                    require(refs == ["model-b"], "must reselect the remaining model")
                    result["prior_handoff_id"] = state["extra"]["old_handoff_id"]
                else:
                    state["extra"]["old_handoff_id"] = sel.json()["handoff_id"]
                result["status"] = sel.status_code
                result["handoff_id"] = sel.json()["handoff_id"]
                result["portfolio_refs"] = refs

            elif action == "verify_old_handoff_invalidated":
                target = str(payload.get("target") or "old_handoff_check")
                check_result = check_old_handoff_invalidated(
                    send,
                    state,
                    check_select_paused=bool(payload.get("check_select_paused", False)),
                )
                state["extra"][target] = check_result
                result.update(check_result)

            elif action == "snapshot_contracts":
                label = str(payload.get("label") or "").strip()
                contracts, entitlements = read_m02_contracts_and_entitlements(state)
                contract_work_items, _, non_contract_operator_handling_items = read_work_items(client)
                if label:
                    state["extra"][f"contracts_{label}"] = contracts
                    state["extra"][f"entitlements_{label}"] = entitlements
                result["contracts"] = contracts
                result["entitlements"] = entitlements
                result["contract_work_items"] = contract_work_items
                result["non_contract_operator_handling_items"] = non_contract_operator_handling_items

            elif action == "pause_model_a":
                # Synthetic M05 sale restriction only. Changing the evaluated listing
                # itself would invalidate the assessment and exercise a different path.
                original = inputs.blocked_for_sale

                def block_sale(tenant, versions):
                    blocked = original(tenant, versions)
                    if tenant == world.tenant_id and "model-a" in versions:
                        return blocked | frozenset({"model-a"})
                    return blocked

                inputs.blocked_for_sale = block_sale
                result["paused"] = "model-a"

            elif action == "provide_horizon":
                data = assess_latest(horizon("24", "low", "low"))
                result["assessment_id"] = data["id"]

            elif action == "open_website_correction":
                receipt_id = str(uuid4())
                proof, = [row.asset_id for row in world.assets.values() if row.label == "member-a legendflow identity proof"]
                reg_res = send(
                    "legendflow-adapter",
                    "POST",
                    "/api/v1/webhooks/legendflow/registrations",
                    _registration(
                        receipt_id,
                        1,
                        "submitted",
                        proof_ref=proof,
                        customer_id=customer_id,
                        answer=_asset(client, customer_id, "合成問卷甲", "合成答案甲"),
                        attachment=_asset(client, customer_id, "合成附件甲", "合成附件甲"),
                    ),
                )
                require(reg_res.status_code == 202, reg_res.text)
                corr_res = send(
                    "cms-operator",
                    "POST",
                    f"/api/v1/legendflow/registrations/{receipt_id}/correction-requests",
                    {"requested_fields": ["answers_version"], "reason_code": "請回網站更正合成項目"},
                    version=reg_res.json()["version"],
                )
                require(corr_res.status_code == 202, corr_res.text)
                state["extra"]["correction_receipt_id"] = receipt_id
                state["extra"]["correction_id"] = corr_res.json()["id"]
                result["correction_id"] = corr_res.json()["id"]
                result["receipt_id"] = receipt_id

            elif action == "customer_reply_correction":
                receipt_id = state["extra"]["correction_receipt_id"]
                proof, = [row.asset_id for row in world.assets.values() if row.label == "member-a legendflow identity proof"]
                reg_res = send(
                    "legendflow-adapter",
                    "POST",
                    "/api/v1/webhooks/legendflow/registrations",
                    _registration(
                        receipt_id,
                        2,
                        "submitted",
                        proof_ref=proof,
                        customer_id=customer_id,
                        answer=_asset(client, customer_id, "合成問卷乙", "合成答案乙"),
                        attachment=_asset(client, customer_id, "合成附件乙", "合成附件乙"),
                    ),
                )
                require(reg_res.status_code == 202, reg_res.text)
                world.tick()
                result["replied_receipt_id"] = receipt_id

            elif action == "assess_still_short":
                data = assess_latest(horizon("6", "high", "low"))
                result["assessment_id"] = data["id"]

            elif action == "second_no_match":
                # Let the real worker finish the second run before its separate judgement.
                assess_latest(horizon("6", "high", "low"))
                world.tick()

            elif action == "checkpoint":
                result["effects"] = snapshot_phase(state)["effects"]

            elif action == "set_source_timeout":
                enabled = bool(payload.get("enabled", True))
                state["source_timeout"] = enabled
                if enabled:
                    def _timeout(*args, **kwargs):
                        raise TimeoutError("synthetic source timeout")
                    inputs.read = _timeout
                else:
                    inputs.read = state["original_read"]
                result["source_timeout"] = enabled

            elif action == "restore_catalog":
                inputs.read = state["original_read"]
                state["source_timeout"] = False
                listings, offers = base_catalog(summary, datetime.now(UTC))
                inputs.set_catalog(
                    tuple(row for row in listings if row.portfolio_ref == "model-a"),
                    tuple(row for row in offers if row.portfolio_ref == "model-a"),
                )
                result["restored"] = ["model-a"]

            elif action == "raise_model_b_risk":
                cur = inputs.read(world.tenant_id, customer_id)
                inputs.set_catalog(
                    [
                        replace(row, listing_version=row.listing_version + 1, risk_level="high")
                        if row.portfolio_ref == "model-b" else row
                        for row in cur.listings
                    ],
                    [
                        replace(row, listing_version=row.listing_version + 1)
                        if row.portfolio_ref == "model-b" else row
                        for row in cur.offers
                    ],
                )
                result["revised"] = "model-b"

            elif action == "advance_overdue":
                due_at = datetime.fromisoformat(state["extra"]["due_at"].replace("Z", "+00:00"))
                overdue_at = due_at + timedelta(hours=1)
                matching_svc.clock = lambda t=overdue_at: t
                result["clock"] = _iso_utc(overdue_at)

            elif action == "run_overdue_tick":
                world.tick()
                notices_res = send("suitability-reviewer", "GET", f"/api/v1/customers/{customer_id}/portfolio-matching/overdue-notices")
                member_notices_res = send("member-a", "GET", "/api/v1/member/portfolio-matching/overdue-notices")
                notices = notices_res.json().get("notices", []) if notices_res.status_code == 200 else []
                first = notices[0] if notices else {}
                handoff_check = check_old_handoff_invalidated(send, state, check_select_paused=True)
                verification = {
                    "overdue_notices_status": notices_res.status_code,
                    "member_overdue_notices_status": member_notices_res.status_code,
                    "overdue_notice_count": len(notices),
                    "notice_state": first.get("state"),
                    "suspended_scope": first.get("suspended_scope"),
                    "continuing_services": list(first.get("continuing_services", [])),
                    "policy_status": first.get("policy_status"),
                    "member_handoff_id": handoff_check["member_handoff_id"],
                    "old_handoff_checkout_status": handoff_check["checkout_status"],
                    "old_handoff_checkout_code": handoff_check["checkout_code"],
                    "select_paused_status": handoff_check.get("select_paused_status"),
                    "select_paused_code": handoff_check.get("select_paused_code"),
                }
                state["extra"]["overdue_verification"] = verification
                result.update(verification)

            elif action == "renew_overdue_profile":
                due_at = datetime.fromisoformat(state["extra"]["due_at"].replace("Z", "+00:00"))
                renewed_clock = due_at + timedelta(hours=2)
                matching_svc.clock = lambda t=renewed_clock: t
                data = assess_latest(horizon("24", "low", "low"), days=300)
                cur = inputs.read(world.tenant_id, customer_id)
                inputs.set_catalog(
                    [replace(row, risk_as_of=renewed_clock) for row in cur.listings],
                    [replace(row, valid_until=renewed_clock + timedelta(days=30)) for row in cur.offers],
                )
                result["assessment_id"] = data["id"]

            elif action == "set_revoke_reviewer":
                revoked = bool(payload.get("revoked", True))
                if revoked:
                    authenticator.revoked_keys.add("suitability-reviewer")
                else:
                    authenticator.revoked_keys.discard("suitability-reviewer")
                result["revoked"] = revoked

            else:
                raise ValueError(f"unknown harness transition: {action}")

        state["transitions"].append(result)
        return result

    def snapshot_phase(state: dict[str, object]) -> dict[str, object]:
        world = state["world"]
        customer = state["customer"]
        workspace, audits, events = matching_snapshot(world, customer)
        commands = [
            {
                "actor_id": actor,
                "mode": mode,
                "key_sha256": sha256_bytes(key.encode("utf-8")),
                "action": list(cmd_payload),
                "version": view.get("version"),
                "evaluation_version": view.get("evaluation_version"),
            }
            for (actor, mode, key), (cmd_payload, view) in workspace.receipts.items()
        ]
        contracts, entitlements = read_m02_contracts_and_entitlements(state)
        with TestClient(state["app"]) as client:
            contract_work_items, matching_work, non_contract_operator_handling_items = read_work_items(client)
        notices = [
            {
                "state": row.state,
                "suspended_scope": row.suspended_scope,
                "continuing_services": list(row.continuing_services),
                "policy_status": row.policy_status,
            }
            for row in workspace.overdue_notices
        ]
        return {
            "phase_id": state["phase_id"],
            "subject": state["subject"],
            "extra": state["extra"],
            "transitions": list(state["transitions"]),
            "counts": {
                "version": workspace.version,
                "runs": len(workspace.runs),
                "activity": len(workspace.activity),
                "receipts": len(workspace.receipts),
                "judgements": len(workspace.judgements),
                "clarifications": len(workspace.clarifications),
                "overdue_notices": len(workspace.overdue_notices),
            },
            "commands": commands,
            "effects": {
                "activity": len(workspace.activity), "receipts": len(workspace.receipts),
                "judgements": len(workspace.judgements), "audits": len(audits), "events": len(events),
                "version": workspace.version, "runs": len(workspace.runs),
            },
            "contracts": contracts,
            "entitlements": entitlements,
            "contract_work_items": contract_work_items,
            "cms_work_items": matching_work,
            "non_contract_operator_handling_items": non_contract_operator_handling_items,
            "overdue_notices": notices,
            "audits": [
                {
                    "actor_id": a.actor_id,
                    "action": a.action,
                    "version": a.aggregate_version,
                    "reason": a.reason_code,
                    "result": a.result,
                }
                for a in audits
                if a.purpose == "suitability_review"
            ],
            "events": [
                {
                    "sequence": e.sequence_no,
                    "version": e.aggregate_version,
                    "type": e.event_type,
                    "action": e.payload["action"],
                    "evaluation_version": e.payload["evaluation_version"],
                }
                for e in events
                if e.payload.get("purpose") == "suitability_review"
            ],
        }

    phases_world: dict[str, dict[str, object]] = {}
    current_state: list[dict[str, object] | None] = [None]
    state_lock = threading.Lock()

    class PhaseDispatcher:
        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                with state_lock:
                    cur = current_state[0]
                if cur is not None:
                    await cur["app"](scope, receive, send)
                return
            path = scope.get("path", "")
            if path.startswith("/__harness/"):
                headers = {k.lower().decode("latin1"): v.decode("latin1") for k, v in scope.get("headers", [])}
                if not secrets.compare_digest(headers.get("x-harness-token", ""), token):
                    body = json.dumps({"error": "forbidden"}).encode("utf-8")
                    await send({
                        "type": "http.response.start",
                        "status": 403,
                        "headers": [(b"content-type", b"application/json")],
                    })
                    await send({"type": "http.response.body", "body": body})
                    return
                chunks = []
                while True:
                    message = await receive()
                    chunks.append(message.get("body", b""))
                    if not message.get("more_body", False):
                        break
                payload = json.loads(b"".join(chunks) or b"{}")
                action = path.removeprefix("/__harness/")
                try:
                    with state_lock:
                        if action == "reset":
                            if current_state[0] is not None:
                                phases_world[current_state[0]["phase_id"]] = snapshot_phase(current_state[0])
                            phase_id = payload["phase_id"]
                            cur = build_phase_app(phase_id)
                            current_state[0] = cur
                            resp_data = {"phase_id": phase_id, "subject": cur["subject"], "extra": cur["extra"]}
                        elif action == "transition":
                            require(current_state[0] is not None, "no active phase")
                            resp_data = apply_transition(current_state[0], payload["action"], payload)
                        elif action == "snapshot":
                            require(current_state[0] is not None, "no active phase")
                            resp_data = snapshot_phase(current_state[0])
                        else:
                            raise ValueError(f"unknown harness endpoint: {action}")
                    status, body = 200, json.dumps(resp_data, ensure_ascii=False).encode("utf-8")
                except Exception as exc:
                    status, body = 500, json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False).encode("utf-8")
                await send({
                    "type": "http.response.start",
                    "status": status,
                    "headers": [(b"content-type", b"application/json")],
                })
                await send({"type": "http.response.body", "body": body})
                return

            with state_lock:
                cur = current_state[0]
            if cur is None:
                body = json.dumps({"error": "no active phase"}).encode("utf-8")
                await send({
                    "type": "http.response.start",
                    "status": 503,
                    "headers": [(b"content-type", b"application/json")],
                })
                await send({"type": "http.response.body", "body": body})
                return
            await cur["app"](scope, receive, send)

    runtime_dir.mkdir(parents=True, exist_ok=True)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(PhaseDispatcher(), host="127.0.0.1", port=0, log_config=None)
        with fixture_loop(uvicorn.Config, sys.platform):
            server = uvicorn.Server(config)

            def stop_on_eof():
                os.read(0, 1)
                server.should_exit = True

            threading.Thread(target=stop_on_eof, daemon=True).start()
            port_tmp = runtime_dir / "listener.tmp"
            port_tmp.write_text(str(sock.getsockname()[1]), encoding="ascii")
            port_tmp.replace(runtime_dir / "listener.port")
            server.run(sockets=[sock])

    with state_lock:
        if current_state[0] is not None:
            phases_world[current_state[0]["phase_id"]] = snapshot_phase(current_state[0])
    binding_path = runtime_dir / "match-binding.json"
    binding = json.loads(binding_path.read_text(encoding="utf-8")) if binding_path.is_file() else {}
    world_out = {"binding": binding, "phases": phases_world}
    (runtime_dir / "match-world.json").write_text(json.dumps(world_out, ensure_ascii=False, indent=2), encoding="utf-8")


@contextmanager
def fixture(product_dir: Path, runtime_dir: Path, env: dict[str, str], token: str):
    runtime_dir.mkdir(parents=True, exist_ok=True)
    env = {
        **env,
        "PYTHONPATH": os.pathsep.join((str(product_dir / "apps/api/src"), str(product_dir))),
        "LONGHAO_ADMIN_ROOT": str(product_dir / "apps/admin/dist"),
        "UX5_MATCH_HARNESS_TOKEN": token,
    }
    listener = runtime_dir / "listener.port"
    require(not listener.exists(), "stale fixture listener.port")
    with subprocess.Popen(
        [sys.executable, "-s", "-B", str(Path(__file__).resolve()), "_serve", str(runtime_dir), str(product_dir)],
        cwd=str(product_dir),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
    ) as server:
        try:
            deadline = time.monotonic() + 120
            while not listener.exists():
                require(server.poll() is None and time.monotonic() < deadline, "fixture startup failed")
                time.sleep(0.2)
            port = int(listener.read_text(encoding="ascii"))
            require(1024 <= port <= 65535 and server.poll() is None, "invalid listener port")
            yield f"http://127.0.0.1:{port}"
            require(server.poll() is None, "fixture exited early")
        finally:
            if server.stdin is not None:
                server.stdin.close()
            try:
                server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
                raise TimeoutError("fixture shutdown exceeded 20 seconds")
        require(server.returncode == 0, f"fixture shutdown exited {server.returncode}")


def compute_rows(phases: list[dict[str, object]], scope: str = "full") -> list[dict[str, object]]:
    spec = manifest()
    by_phase = {p["id"]: p for p in phases}
    target_rows = ["S03.1-eligible"] if scope == "pilot" else ROWS
    rows: list[dict[str, object]] = []
    for row_id in target_rows:
        info = spec[row_id]
        phase_id = str(info["phase"])
        phase = by_phase.get(phase_id)
        if phase is None:
            rows.append({
                "id": row_id,
                "phase": phase_id,
                "result": "not_run",
                "reason": f"階段 {phase_id} 未執行",
                "evidence": [],
            })
            continue
        shots = phase.get("shots", [])
        matching_shots = [s for s in shots if s.get("row_id") == row_id]
        files = [s["file"] for s in matching_shots]
        if phase.get("result") == "not_run":
            reason = str(phase.get("reason") or f"階段 {phase_id} 未執行").strip()
            require(bool(reason), f"empty not_run reason for {row_id}")
            rows.append({
                "id": row_id,
                "phase": phase_id,
                "result": "not_run",
                "reason": reason,
                "evidence": files,
            })
            continue
        # Repeated labels are distinct observations (both entries and both pending commands).
        expected = info["assertions"]
        mismatch = ""
        for index, text in enumerate(expected):
            drawer = text in info["drawer_assertions"]
            if index >= len(matching_shots):
                mismatch = f"缺少第 {index + 1} 張畫面「{text}」"
                break
            shot = matching_shots[index]
            if shot.get("expected") != text or text not in str(shot.get("actual", "")):
                mismatch = f"{shot['file']} 應顯示「{text}」"
                break
            if shot.get("drawer_open") is not drawer or shot.get("root_inert") is not drawer:
                mismatch = f"{shot['file']} 的抽屜或背景操作狀態不符"
                break
        if not mismatch and len(matching_shots) > len(expected):
            mismatch = f"多餘的畫面 {files[len(expected)]}"
        row_result = phase.get("row_results", {}).get(row_id)
        if row_result == "failed":
            first_step = str(phase.get("first_failed_step") or phase.get("stage") or row_id)
            rows.append({
                "id": row_id,
                "phase": phase_id,
                "result": "failed",
                "first_failed_step": first_step,
                "reason": str(phase.get("error") or f"{first_step} 失敗"),
                "evidence": files,
            })
        elif mismatch:
            rows.append({
                "id": row_id,
                "phase": phase_id,
                "result": "failed",
                "first_failed_step": str(phase.get("first_failed_step") or phase.get("stage") or f"{row_id}:missing_assertion"),
                "reason": mismatch,
                "evidence": files,
            })
        elif phase.get("result") == "passed":
            rows.append({
                "id": row_id,
                "phase": phase_id,
                "result": "passed",
                "evidence": files,
            })
        else:
            first_step = str(phase.get("first_failed_step") or phase.get("stage") or row_id)
            rows.append({
                "id": row_id,
                "phase": phase_id,
                "result": "failed",
                "first_failed_step": first_step,
                "reason": str(phase.get("error") or f"階段 {phase_id} 失敗"),
                "evidence": files,
            })
    return rows


def verify_shot(output: Path, shot: dict[str, object], width: int = 1440, height: int = 900) -> None:
    file_name = str(shot.get("file", ""))
    require(bool(SAFE_FILE_RE.match(file_name)), f"unsafe screenshot name: {file_name}")
    path = output / file_name
    require(path.is_file(), f"missing screenshot: {file_name}")
    data = path.read_bytes()
    require(sha256_bytes(data) == shot.get("sha256"), f"screenshot sha256 mismatch: {file_name}")
    png_check(data, width, height)
    require(shot.get("lang") == "zh-Hant", f"wrong document language: {file_name}")
    require(shot.get("visible") is True, f"target not visible: {file_name}")
    require(shot.get("horizontal_overflow") is False, f"horizontal overflow in {file_name}")
    require(shot.get("viewport") == [width, height], f"wrong viewport metadata: {file_name}")
    expected = str(shot.get("expected", ""))
    actual = str(shot.get("actual", ""))
    require(bool(expected) and expected in actual, f"missing visible assertion '{expected}' in {file_name}")
    box = shot.get("box") or {}
    x, y, w, h = (float(box[k]) for k in ("x", "y", "width", "height"))
    require(
        all(math.isfinite(v) for v in (x, y, w, h))
        and x >= -1
        and y >= -1
        and w > 0
        and h > 0
        and x + w <= width + 1
        and y + h <= height + 1,
        f"target outside viewport in {file_name}: {box}",
    )
    if shot.get("drawer_open") is True:
        require(shot.get("root_inert") is True, f"drawer open without inert root: {file_name}")


def _split_api_url(url: object) -> tuple[str, str]:
    text = str(url or "")
    parts = urlsplit(text)
    origin = f"{parts.scheme}://{parts.netloc}"
    require(bool(ORIGIN_RE.match(origin)), f"unexpected origin in url: {text}")
    require(parts.path.startswith("/api/v1/"), f"unexpected api path in url: {text}")
    return origin, parts.path


def _is_exact_int(val: object, expected: int) -> bool:
    return type(val) is int and val == expected


def _require_explicit_null(mapping: dict[str, object], key: str, msg: str) -> None:
    require(key in mapping and mapping[key] is None, msg)


def _require_subject(phase: dict[str, object], world_phase: dict[str, object] | None = None) -> tuple[str, str]:
    subject = phase.get("subject")
    require(isinstance(subject, dict), f"{phase.get('id')} missing subject object")
    if world_phase is not None:
        w_subject = world_phase.get("subject")
        require(isinstance(w_subject, dict), f"world {phase.get('id')} missing subject object")
        require(subject == w_subject, f"{phase.get('id')} subject mismatch between receipt and world")
    require(subject.get("tenant_id") == TENANT_ID, f"{phase.get('id')} subject tenant_id mismatch")
    customer_id = subject.get("customer_id")
    assessment_id = subject.get("id")
    require(isinstance(customer_id, str) and bool(customer_id.strip()), f"{phase.get('id')} missing subject customer_id")
    require(isinstance(assessment_id, str) and bool(assessment_id.strip()), f"{phase.get('id')} missing subject assessment id")
    require(subject.get("application_id") and _positive(subject.get("version")), "invalid original application or version")
    return customer_id, assessment_id


def verify_writes_for_phase(
    phase: dict[str, object],
    scope: str = "full",
    world_phase: dict[str, object] | None = None,
) -> None:
    writes = phase.get("writes", [])
    require(isinstance(writes, list), "writes must be list")
    for idx, req in enumerate(writes):
        require(isinstance(req, dict), f"{phase['id']} write[{idx}] must be object")
        require("authorization" not in req, f"{phase['id']} write[{idx}] must not contain authorization")
        require(req.get("method") == "POST", f"{phase['id']} write[{idx}] must be POST")
        _split_api_url(req.get("url"))
        require(bool(req.get("key")), f"{phase['id']} write[{idx}] missing Idempotency-Key")
        require(bool(req.get("match")), f"{phase['id']} write[{idx}] missing If-Match")
        require(bool(req.get("body")), f"{phase['id']} write[{idx}] missing body")
        parsed = json.loads(str(req["body"]))
        require(isinstance(parsed, dict) and bool(parsed), f"{phase['id']} write[{idx}] invalid JSON body")
        if "failure" not in req:
            require(type(req.get("status")) is int, f"{phase['id']} write[{idx}] missing HTTP status")

    if phase.get("result") != "passed":
        return

    customer_id, _ = _require_subject(phase, world_phase)
    staff_path = f"/api/v1/customers/{customer_id}/portfolio-matching"

    expected_map = EXPECTED_PHASE_WRITES_PILOT if scope == "pilot" else EXPECTED_PHASE_WRITES_FULL
    expected = expected_map[str(phase["id"])]
    require(
        len(writes) == len(expected),
        f"{phase['id']} write count mismatch: got {len(writes)}, expected {len(expected)}",
    )
    for idx, (req, (suffix, exp_action, exp_outcome)) in enumerate(zip(writes, expected, strict=True)):
        _, path = _split_api_url(req.get("url"))
        require(
            path == f"{staff_path}{suffix}",
            f"{phase['id']} write[{idx}] path must be {staff_path}{suffix}: {req.get('url')}",
        )
        parsed = json.loads(str(req["body"]))
        action = parsed.get("action")
        require(
            action == exp_action,
            f"{phase['id']} write[{idx}] action mismatch: got {action}, expected {exp_action}",
        )
        if phase["id"] == "phase_5_impact" and exp_action == "propose_service_handling":
            require(isinstance(world_phase, dict), "phase_5_impact requires world_phase for handling contract binding")
            model_b_contract_id = (world_phase.get("extra") or {}).get("model_b_contract_id")
            require(isinstance(model_b_contract_id, str) and bool(model_b_contract_id.strip()), "phase_5_impact missing model_b_contract_id")
            require(
                parsed.get("contract_id") == model_b_contract_id,
                f"phase_5_impact write[{idx}] contract_id mismatch: {parsed.get('contract_id')} != {model_b_contract_id}",
            )
            require(
                parsed.get("handling") == "continue",
                f"phase_5_impact write[{idx}] handling mismatch: {parsed.get('handling')}",
            )
            require(
                parsed.get("reason") == "合成續行原服務建議",
                f"phase_5_impact write[{idx}] reason mismatch: {parsed.get('reason')}",
            )
        if exp_outcome == "FAILED":
            require(bool(str(req.get("failure", "")).strip()), f"{phase['id']} write[{idx}] must record failure")
            require("status" not in req, f"{phase['id']} write[{idx}] failed request must not have HTTP status")
        else:
            require("failure" not in req, f"{phase['id']} write[{idx}] must not record failure")
            require(
                _is_exact_int(req.get("status"), int(exp_outcome)),
                f"{phase['id']} write[{idx}] status mismatch: got {req.get('status')}, expected {exp_outcome}",
            )

    if phase["id"] != "phase_8_recovery_unknown":
        keys = [str(w["key"]) for w in writes]
        require(len(keys) == len(set(keys)), f"{phase['id']} writes must use distinct Idempotency-Keys")
        require(all(w.get("replayed") != "true" for w in writes), f"{phase['id']} non-replay write must not be replayed=true")

        return

    for name, w_lost, w_replay in (("original_replay", writes[0], writes[3]), ("replay_check", writes[1], writes[2])):
        replay = phase.get(name)
        require(isinstance(replay, dict), "phase_8_recovery_unknown missing replay_check")
        require(_is_exact_int(replay.get("auth_revoked_post_count"), 0), "POST sent while reviewer permission revoked")
        lost = replay.get("lost")
        retried = replay.get("replay")
        require(isinstance(lost, dict) and isinstance(retried, dict), "missing lost/replay records")
        require(
            bool(str(lost.get("failure", "")).strip()) and _is_exact_int(lost.get("upstream_status"), 200),
            "lost request must commit upstream",
        )
        require(
            lost.get("upstream_replayed") == "false",
            "lost request must be fresh upstream commit (upstream_replayed=false)",
        )
        require(
            _split_api_url(lost.get("url"))[1] == f"{staff_path}/clarification",
            "replay_check.lost.url must target subject clarification endpoint",
        )
        require(
            _is_exact_int(retried.get("status"), 200) and retried.get("replayed") == "true",
            "replay must return 200 replayed=true",
        )
        for field in ("url", "match", "key", "body"):
            require(bool(lost.get(field)) and lost.get(field) == retried.get(field), f"replay mismatch on {field}")
        for field in ("url", "match", "key", "body", "failure"):
            require(lost.get(field) == w_lost.get(field), f"replay_check.lost.{field} mismatches lost POST")
        for field in ("url", "match", "key", "body", "status", "replayed"):
            require(retried.get(field) == w_replay.get(field), f"replay_check.replay.{field} mismatches replay POST")


REPLACEMENTS = {
    "phase_2_missing_data": ("provide_horizon", 1, "eligible"),
    "phase_3_no_match": ("assess_still_short", 2, "no_match"),
    "phase_7_overdue": ("renew_overdue_profile", 0, "eligible"),
    "phase_8_recovery_unknown": ("second_no_match", None, "no_match"),
}


def _positive(value):
    return type(value) is int and value > 0


def _view(row):
    return {k: row.get(k) for k in ("version", "evaluation_version", "assessment_ref", "state", "stale")}


def verify_entries(phase, world, origin, scope):
    pid, initial, requests = phase["id"], phase["subject"], phase["requests"]
    customer = initial["customer_id"]
    staff = f"{origin}/api/v1/customers/{customer}/portfolio-matching"
    writes = [i for i, r in enumerate(requests) if r["method"] != "GET"]
    replacements = [t for t in world.get("transitions", []) if "replacement" in t]
    require(len(replacements) == int(pid in REPLACEMENTS), f"{pid} unexpected replacement count")
    latest = initial
    if replacements:
        action, write, outcome = REPLACEMENTS[pid]
        transition, = replacements
        latest = transition["replacement"]
        require(transition.get("action") == action and isinstance(latest, dict)
                and latest.get("id") and latest["id"] != initial["id"]
                and all(latest.get(k) == initial[k] for k in ("tenant_id", "customer_id", "application_id"))
                and _positive(latest.get("version")) and latest["version"] > initial["version"],
                f"{pid} wrong replacement")
    plan = [("360", initial)]
    if pid == PHASES[0]:
        plan.append(("application", initial))
        if scope == "full":
            plan.extend([("360", initial), ("360", initial)])
    elif pid == PHASES[-1]:
        plan.extend([("360", latest), ("reload", latest), ("360", initial), ("reload", initial)])
    elif replacements:
        plan.append(("360", latest))
    entries = phase.get("entries")
    require(isinstance(entries, list) and len(entries) == len(plan), f"{pid} missing entry")

    def read(index, url, after):
        require(type(index) is int and after < index < len(requests), f"{pid} read order")
        req = requests[index]
        require(req["method"] == "GET" and req["url"] == url and req.get("status") == 200
                and not req.get("failure"), f"{pid} expected GET {url}")
        return req

    end = -1
    for pos, ((source, target), entry) in enumerate(zip(plan, entries, strict=True)):
        aid = target["id"]
        require(entry.get("source") == source and entry.get("id") == aid
                and entry.get("route") == "#/suitability/assessments/" + aid
                and entry.get("input") == customer, f"{pid} automatic customer/route mismatch")
        if source == "reload":
            require(entry.get("navigation") == "reload", "full document reload required")
        else:
            path = (f"applications/{target['application_id']}/suitability-assessments" if source == "application"
                    else f"customers/{customer}/360")
            row = read(entry.get("list"), origin + "/api/v1/" + path, end)
            ids = row.get("assessment_ids")
            require(isinstance(ids, list) and ids.count(aid) == 1, f"{pid} missing original in {source}")
            if source == "application":
                require(_is_exact_int(entry.get("position"), ids.index(aid)), "wrong application history row")
            end = entry["list"]
        detail = read(entry.get("detail"), origin + "/api/v1/suitability-assessments/" + aid, end)
        require(all(detail.get(k) == target.get(k) and target.get(k) for k in
                    ("id", "customer_id", "application_id", "tenant_id", "version", "rule_version", "questionnaire_version"))
                and detail.get("etag") == entry.get("etag") == f'"{target["version"]}"', f"{pid} wrong detail")
        match = read(entry.get("staff"), staff, entry["detail"])
        active = latest if pid == PHASES[-1] and pos >= 3 else target
        require(match.get("assessment_ref") == active["id"] and _positive(match.get("version"))
                and _positive(match.get("evaluation_version")), f"{pid} wrong assessment_ref or version")
        end = entry["staff"]
        if pid == PHASES[0] and pos < 2:
            other = world["extra"].get("other_customer_id")
            switch = entry.get("switch") or {}
            require(other and other != customer and switch.get("other") == other and switch.get("disabled") is True
                    and _is_exact_int(switch.get("old_actions"), 0) and switch.get("returned") == customer
                    and type(switch.get("end")) is int and end < switch["end"] <= writes[0]
                    and not any(r["url"] == staff for r in requests[end+1:switch["end"]]), "unsafe customer switch")
            end = switch["end"] - 1

    if pid == PHASES[0]:
        again = [r for r in requests[entries[1]["switch"]["end"]:writes[0]] if r["url"] == staff]
        require(len(again) == 1 and again[0].get("status") == 200 and not again[0].get("failure")
                and _view(again[0]) == _view(requests[entries[0]["staff"]]) == _view(requests[entries[1]["staff"]]),
                "must query the original again before writing")
        before, result = again[0], requests[writes[0]]
        require(sum(s["expected"] == "客戶 ID 與原案不符。" for s in phase["shots"]) == 2, "missing switch image")
        outcome = "eligible"
    elif pid in REPLACEMENTS and pid != PHASES[-1]:
        blocked = phase.get("blocked") or {}
        stop = blocked.get("end")
        require(type(stop) is int and entries[0]["staff"] < stop <= entries[1]["list"] < end < writes[write]
                and _is_exact_int(blocked.get("writes"), write)
                and sum(i < stop for i in writes) == write and _is_exact_int(blocked.get("old_actions"), 0),
                f"{pid} old case not blocked")
        after = writes[write-1] if write else entries[0]["staff"]
        old = [r for r in requests[after+1:stop] if r["url"] == staff]
        before, result = requests[end], requests[writes[write]]
        require(old and old[-1].get("status") == 200 and not old[-1].get("failure")
                and _view(old[-1]) == _view(blocked) == _view(before)
                and before["evaluation_version"] > requests[entries[0]["staff"]]["evaluation_version"],
                f"{pid} failed replacement refresh")
    else:
        return latest
    require(before.get("stale") is True and result.get("match") == f'"{before["version"]}"'
            and result.get("assessment_ref") == latest["id"] and result.get("state") == outcome
            and result.get("stale") is False and result.get("version") == before["version"] + 1
            and result.get("evaluation_version") == before["evaluation_version"] + 1, f"{pid} wrong reevaluation")
    expected = [initial, initial] if pid == PHASES[0] else [latest]
    labels = [s["actual"] for s in phase["shots"] if s["expected"] == "原案客戶"]
    require(labels == [f'原案客戶 {customer} · 適合度評估 {x["id"]}（版本 {x["version"]}）' for x in expected],
            "missing or mismatched original case image")
    return latest


def verify_recovery(phase, world, latest, staff, posts):
    reqs, entries = phase["requests"], phase["entries"]
    a, b, replay_b, replay_a = posts
    require(entries[0]["staff"] < a < entries[1]["list"] < entries[1]["staff"] < b
            < entries[2]["detail"] < entries[2]["staff"] < replay_b < entries[3]["list"]
            < entries[4]["staff"] < replay_a, "reload/POST order")
    first, second = reqs[entries[0]["staff"]], reqs[entries[1]["staff"]]
    old = phase["subject"]["id"]
    history = staff + "?evaluation_version=" + str(first["evaluation_version"])
    require(first["evaluation_version"] < second["evaluation_version"] and reqs[a]["key"] != reqs[b]["key"],
            "second operation requires a distinct run and key")
    require(phase.get("pending_keys") == [sorted([reqs[a]["key"], reqs[b]["key"]]), [reqs[a]["key"]], []],
            "pending command isolation")
    for text in ("結果未知", "目前資料無法確認原請求結果。若原請求未送達，重播將執行原操作。"):
        require(sum(s["expected"] == text for s in phase["shots"]) == 2, "missing per-command lookup image")

    def reads(start, stop, expected):
        rows = [r for r in reqs[start:stop] if _split_api_url(r["url"])[1].endswith("/portfolio-matching")]
        require([(r["url"], r.get("status")) for r in rows] == expected, "incorrect recovery GETs")
        for r in rows:
            if r["status"] != 200:
                continue
            view = first if r["url"] == history or start == a + 1 else second
            require(not r.get("failure") and r.get("assessment_ref") == view["assessment_ref"]
                    and r.get("evaluation_version") == view["evaluation_version"]
                    and r.get("version") == (first if start == a + 1 else second)["version"] + 1,
                    "wrong original, history or workspace version")

    current, prior = (staff, 200), (history, 200)
    reads(a+1, entries[1]["list"], [current])
    reads(b+1, replay_b, [current, (staff, 403), current, current])
    for r in reqs[b+1:replay_b]:
        require(r["method"] == "GET", "write during recovery lookup")
        if r["url"] == staff and r.get("status") == 403:
            # Chromium can cancel the unread body after the UI has rendered the 403 headers.
            reference = r.get("correlation_id")
            labels = [s["actual"] for s in phase["shots"]
                      if s["row_id"] == "RECOVERY-UNKNOWN" and s["expected"] == "參考代碼："]
            require(r.get("failure") in (None, "net::ERR_ABORTED") and isinstance(reference, str)
                    and reference.strip() and labels == [f"請洽授權人員接手。參考代碼：{reference}"],
                    "unconfirmed recovery denial")
        else:
            require(r.get("status") == 200 and not r.get("failure"), "failed recovery lookup")
    reads(replay_b+1, entries[3]["list"], [current])
    reads(entries[3]["staff"], entries[4]["detail"], [current, prior])
    reads(entries[4]["staff"], replay_a, [current, prior, current, prior])
    require(first["assessment_ref"] == old and second["assessment_ref"] == latest["id"], "wrong recovery source")

    transitions = world.get("transitions", [])
    require([r.get("action") for r in transitions] == [
        "checkpoint", "checkpoint", "second_no_match", "checkpoint", "checkpoint",
        "set_revoke_reviewer", "set_revoke_reviewer", "checkpoint",
    ] and transitions[5].get("revoked") is True and transitions[6].get("revoked") is False,
        "missing revoke/restore checkpoints")
    snapshots = [t.get("effects") for t in transitions if t["action"] == "checkpoint"]
    require(all(isinstance(s, dict) and set(s) == {"runs", "activity", "receipts", "judgements", "version", "audits", "events"}
                and all(type(v) is int and v >= 0 for v in s.values()) for s in snapshots), "missing effect counts")
    require(snapshots[3] == snapshots[4] == world.get("effects")
            and all(world["counts"].get(k) == snapshots[4][k] for k in ("activity", "runs", "version", "receipts", "judgements")),
            "replay duplicated side effects")
    require(all(len(world.get(k, [])) == 2 for k in ("commands", "audits", "events")), "missing or duplicated command evidence")
    for i, (name, view, idx, reason) in enumerate([
        ("original_replay", first, a, "合成未知結果原鍵重播"),
        ("replay_check", second, b, "合成新版未知結果原鍵重播"),
    ]):
        before, after = snapshots[i*2:i*2+2]
        require(all(after[k] == value + int(k != "runs") for k, value in before.items())
                and before["receipts"] == before["judgements"] == i and before["version"] == view["version"]
                and before["runs"] == view["evaluation_version"], "wrong committed side effects")
        post = reqs[idx]
        require(post["url"] == staff + "/clarification", "replay endpoint mismatch")
        require(post["match"] == f'"{view["version"]}"' and json.loads(post["body"]) == {
            "action": "confirm_no_match", "reason": reason}, "wrong original judgement")
        for item in ("lost", "replay"):
            receipt = phase[name][item]
            require(receipt.get("version") == after["version"] and receipt.get("evaluation_version") == after["runs"],
                    "wrong returned receipt")
        cmd = world["commands"][i]
        audit, event = world["audits"][i], world["events"][i]
        require(cmd.get("key_sha256") == sha256_bytes(post["key"].encode()) and cmd.get("mode") == "judgement"
                and cmd.get("action") == ["confirm_no_match", reason, None, None]
                and cmd.get("version") == audit.get("version") == event.get("version") == after["version"]
                and cmd.get("evaluation_version") == event.get("evaluation_version") == after["runs"]
                and cmd.get("actor_id") and cmd["actor_id"] == audit.get("actor_id") == world["commands"][0]["actor_id"]
                and audit.get("result") == "succeeded" and audit.get("reason") == event.get("action") == "confirm_no_match"
                and event.get("type") == "portfolio_matching.action_recorded" and event.get("sequence") == after["activity"],
                "original command, audit or outbox mismatch")


def verify_requests_for_phase(
    phase: dict[str, object],
    scope: str = "full",
    world_phase: dict[str, object] | None = None,
) -> None:
    reqs = phase.get("requests")
    require(isinstance(reqs, list), f"{phase['id']} requests must be list")
    for idx, req in enumerate(reqs):
        require(isinstance(req, dict), f"{phase['id']} request[{idx}] must be object")
        require("authorization" not in req, f"{phase['id']} request[{idx}] must not contain authorization")
        require(
            req.get("method") in {"GET", "POST", "PUT", "PATCH", "DELETE"},
            f"{phase['id']} request[{idx}] invalid method: {req.get('method')}",
        )
        _split_api_url(req.get("url"))
        has_status = type(req.get("status")) is int
        has_failure = bool(str(req.get("failure", "")).strip())
        require(has_status or has_failure, f"{phase['id']} request[{idx}] missing status and failure")

    writes = phase.get("writes", [])
    non_get_reqs = [r for r in reqs if r.get("method") != "GET"]
    require(
        len(non_get_reqs) == len(writes),
        f"{phase['id']} non-GET request count ({len(non_get_reqs)}) != writes count ({len(writes)})",
    )
    for idx, (r, w) in enumerate(zip(non_get_reqs, writes, strict=True)):
        require(r == w, f"{phase['id']} non-GET request[{idx}] mismatches write[{idx}]")

    if phase.get("result") != "passed":
        return

    require(bool(reqs), f"{phase['id']} passed phase missing requests")
    origins = {_split_api_url(r.get("url"))[0] for r in reqs}
    require(len(origins) == 1, f"{phase['id']} requests must share one origin: {origins}")
    origin = next(iter(origins))

    customer_id, assessment_id = _require_subject(phase, world_phase)
    latest = verify_entries(phase, world_phase, origin, scope)
    for idx, req in enumerate(reqs):
        _, path = _split_api_url(req.get("url"))
        if path.startswith("/api/v1/customers/"):
            parts = path.split("/")
            require(
                len(parts) >= 5 and parts[4] == customer_id,
                f"{phase['id']} request[{idx}] targets wrong customer: {req.get('url')}",
            )
        elif path.startswith("/api/v1/suitability-assessments/"):
            parts = path.split("/")
            require(
                len(parts) == 5 and parts[4] in {assessment_id, latest["id"]},
                f"{phase['id']} request[{idx}] targets wrong assessment: {req.get('url')}",
            )

    staff_path = f"/api/v1/customers/{customer_id}/portfolio-matching"
    staff_url = f"{origin}{staff_path}"
    clarification_path = f"{staff_path}/clarification"
    contract_impact_path = f"{staff_path}/contract-impact"
    available_services_path = f"/api/v1/customers/{customer_id}/available-services"
    assessment_path = f"/api/v1/suitability-assessments/{assessment_id}"

    require(
        any(
            r.get("method") == "GET"
            and r.get("url") == staff_url
            and _is_exact_int(r.get("status"), 200)
            and not r.get("failure")
            for r in reqs
        ),
        f"{phase['id']} missing subject portfolio-matching GET 200",
    )

    non_get_indices = [i for i, r in enumerate(reqs) if r.get("method") != "GET"]
    pid = str(phase["id"])
    if scope == "full" and pid in {"phase_1_eligible", "phase_8_recovery_unknown"}:
        denial = phase.get("denial")
        require(isinstance(denial, dict) and all(denial.get(key) is False for key in
                ("detail", "case_controls", "case_data")), f"{pid} missing proof of case concealment on denial")
    if pid == "phase_1_eligible":
        require(phase.get("unchanged_disabled") is True, "unchanged evaluation must be disabled")
    if scope == "full" and pid in {"phase_1_eligible", "phase_5_impact"}:
        pause = pid == "phase_1_eligible"
        proof = phase.get("pause" if pause else "history") or {}
        version = proof.get("version")
        require(type(version) is int and version > 0, "missing historical version")
        require(SHA64_RE.fullmatch(str(proof.get("before"))) and proof["before"] == proof.get("after"),
                "historical evidence changed or missing")
        reads = [i for i, r in enumerate(reqs) if r["method"] == "GET" and r.get("status") == 200
                 and r["url"] == f"{staff_url}?evaluation_version={version}"]
        if pause:
            require(len(reads) == 2 and any(r["url"] == staff_url and r.get("status") == 200
                    and r["method"] == "GET" for r in reqs[reads[0]+1:reads[1]]), "missing pause reread")
            require(phase.get("filtered") == ["model-a", "model-b"] and proof.get("filtered") == ["model-b"]
                    and proof.get("stale") is False, "incorrect sale filter or stale result")
            scroll = phase.get("drawer_scroll") or {}
            start, end = scroll.get("start", {}), scroll.get("end", {})
            require(_is_exact_int(start.get("scroll"), 0) and type(end.get("scroll")) in (int, float)
                    and end["scroll"] > 0 and all(type(point.get("gap")) in (int, float)
                    and abs(point["gap"]) <= 1 for point in (start, end)), "drawer header scroll missing or clipped")
        else:
            check = phase.get("before_refresh") or {}
            index = check.get("request_index")
            require(check.get("disabled") is True and _is_exact_int(check.get("writes"), 0)
                    and type(index) is int and 0 < index < non_get_indices[0]
                    and any(r["url"] == staff_url and r.get("status") == 200 for r in reqs[:index])
                    and any(r["url"] == staff_url and r.get("status") == 200 for r in reqs[index:non_get_indices[0]]),
                    "missing risk refresh before first write")
            require(len(reads) == 1 and reads[0] > non_get_indices[-1], "missing post-proposal history")
    if pid == "phase_1_eligible" and scope == "full":
        require(
            any(
                r.get("method") == "GET"
                and _split_api_url(r.get("url"))[1] == assessment_path
                and _is_exact_int(r.get("status"), 403)
                for r in reqs
            ),
            "phase_1_eligible missing subject AUTH-DENIED GET 403",
        )
        require(
            any(
                r.get("method") == "GET"
                and _split_api_url(r.get("url"))[1] == available_services_path
                and _is_exact_int(r.get("status"), 200)
                and not r.get("failure")
                for r in reqs
            ),
            "phase_1_eligible missing subject available-services GET 200",
        )
    elif pid == "phase_4_source_failure":
        idx_w0, idx_w1 = non_get_indices
        idx_503 = next(
            (
                i for i in range(idx_w0 + 1, idx_w1)
                if reqs[i].get("method") == "GET"
                and reqs[i].get("url") == staff_url
                and _is_exact_int(reqs[i].get("status"), 503)
            ),
            None,
        )
        require(idx_503 is not None, "phase_4_source_failure missing subject source GET 503")
        require(
            any(
                reqs[i].get("method") == "GET"
                and reqs[i].get("url") == staff_url
                and _is_exact_int(reqs[i].get("status"), 200)
                and not reqs[i].get("failure")
                for i in range(idx_503 + 1, idx_w1)
            ),
            "phase_4_source_failure missing subject recovery GET 200 after 503",
        )
    elif pid == "phase_5_impact":
        idx_w0, idx_w1 = non_get_indices
        require(
            any(
                reqs[i].get("method") == "GET"
                and _split_api_url(reqs[i].get("url"))[1] == contract_impact_path
                and _is_exact_int(reqs[i].get("status"), 200)
                and not reqs[i].get("failure")
                for i in range(idx_w0 + 1, idx_w1)
            ),
            "phase_5_impact missing subject contract-impact GET 200",
        )
        require(
            any(
                reqs[i].get("method") == "GET"
                and _split_api_url(reqs[i].get("url"))[1] == "/api/v1/work-items"
                and _is_exact_int(reqs[i].get("status"), 200)
                and not reqs[i].get("failure")
                for i in range(idx_w1 + 1, len(reqs))
            ),
            "phase_5_impact missing contract-operator work-items GET 200",
        )
    elif pid == "phase_6_upgrade_denied":
        require(
            any(
                r.get("method") == "GET"
                and _split_api_url(r.get("url"))[1] == clarification_path
                and _is_exact_int(r.get("status"), 200)
                and not r.get("failure")
                for r in reqs
            ),
            "phase_6_upgrade_denied missing subject clarification GET 200",
        )
        require(
            any(
                r.get("method") == "GET"
                and _split_api_url(r.get("url"))[1] == contract_impact_path
                and _is_exact_int(r.get("status"), 200)
                and not r.get("failure")
                for r in reqs
            ),
            "phase_6_upgrade_denied missing subject contract-impact GET 200",
        )
    elif pid == "phase_8_recovery_unknown":
        verify_recovery(phase, world_phase, latest, staff_url, non_get_indices)


def verify_world_for_phase(phase_id: str, world_phase: object, scope: str = "full") -> None:
    require(isinstance(world_phase, dict), f"world missing phase object for {phase_id}")
    require(world_phase.get("phase_id") == phase_id, f"world phase_id mismatch for {phase_id}")
    extra = world_phase.get("extra") or {}
    counts = world_phase.get("counts") or {}
    entitlements = world_phase.get("entitlements") or []

    if phase_id == "phase_1_eligible" and scope == "full":
        steps = world_phase.get("transitions", [])
        require([r.get("action") for r in steps] == ["member_select", "pause_model_a",
                "verify_old_handoff_invalidated", "member_select"], "missing member reselection")
        old_handoff_id = extra.get("old_handoff_id")
        require(steps[0].get("handoff_id") == old_handoff_id == steps[3].get("prior_handoff_id")
                and steps[0].get("portfolio_refs") == ["model-a"] and steps[3].get("portfolio_refs") == ["model-b"]
                and steps[3].get("handoff_id") and steps[3]["handoff_id"] != old_handoff_id
                and steps[0].get("status") == steps[3].get("status") == 200, "invalid member reselection")
        require(isinstance(old_handoff_id, str) and bool(old_handoff_id.strip()), "phase_1_eligible missing old_handoff_id")
        chk = extra.get("old_handoff_check")
        require(isinstance(chk, dict), "phase_1_eligible missing old_handoff_check")
        require(chk.get("old_handoff_id") == old_handoff_id, "phase_1_eligible old_handoff_check id mismatch")
        _require_explicit_null(chk, "member_handoff_id", "phase_1_eligible old handoff must be explicitly null")
        require(chk.get("member_candidates") == ["model-b"], "phase_1_eligible must keep only model-b candidate")
        require(_is_exact_int(chk.get("checkout_status"), 409), "phase_1_eligible old handoff checkout must return 409")
        require(chk.get("checkout_code") == "match_handoff_unavailable", "phase_1_eligible old handoff code mismatch")
        require(_is_exact_int(chk.get("select_paused_status"), 409), "phase_1_eligible paused selection must return 409")
        require(chk.get("select_paused_code") == "matching_selection_ineligible", "phase_1_eligible paused selection code mismatch")
    elif phase_id == "phase_2_missing_data":
        require(int(counts.get("runs", 0)) >= 2, "phase_2_missing_data requires >= 2 runs")
        require(int(counts.get("clarifications", 0)) >= 1, "phase_2_missing_data requires >= 1 clarification")
    elif phase_id == "phase_3_no_match":
        require(int(counts.get("judgements", 0)) >= 3, "phase_3_no_match requires >= 3 judgements")
        require(bool(extra.get("correction_id")), "phase_3_no_match missing correction_id")
    elif phase_id == "phase_4_source_failure":
        require(int(counts.get("judgements", 0)) >= 1, "phase_4_source_failure requires >= 1 judgement")
    elif phase_id == "phase_5_impact":
        model_b_contract_id = extra.get("model_b_contract_id")
        require(isinstance(model_b_contract_id, str) and bool(model_b_contract_id.strip()), "phase_5_impact missing model_b_contract_id")
        work_items = world_phase.get("contract_work_items") or []
        target_wid = f"matching-handling:{model_b_contract_id}"
        require(
            any(
                isinstance(item, dict)
                and item.get("work_item_id") == target_wid
                and "續行原服務" in str(item.get("title", ""))
                and "合成續行原服務建議" in str(item.get("reason", ""))
                for item in work_items
            ),
            "phase_5_impact missing contract-operator handling work item",
        )
        require(
            world_phase.get("non_contract_operator_handling_items") == [],
            "phase_5_impact handling item leaked to non-contract operator",
        )
        before_c = extra.get("contracts_before_proposal")
        after_c = extra.get("contracts_after_proposal")
        final_c = world_phase.get("contracts")
        require(isinstance(before_c, list) and bool(before_c) and before_c == after_c, "phase_5_impact contracts changed or missing")
        require(isinstance(final_c, list) and final_c == after_c, "phase_5_impact final contracts differ from after_proposal snapshot")
        require(
            any(
                isinstance(c, dict)
                and c.get("contract_id") == model_b_contract_id
                and c.get("status") == "effective"
                for c in before_c
            ),
            "phase_5_impact contracts snapshot missing effective model_b_contract_id",
        )
        before_e = extra.get("entitlements_before_proposal")
        after_e = extra.get("entitlements_after_proposal")
        require(isinstance(before_e, list) and bool(before_e) and before_e == after_e, "phase_5_impact entitlements changed or missing")
        require(isinstance(entitlements, list) and entitlements == after_e, "phase_5_impact final entitlements differ from after_proposal snapshot")
        codes = {row.get("service_code"): row.get("state") for row in entitlements if isinstance(row, dict)}
        require(
            any(isinstance(r, dict) and r.get("service_code") == "RESEARCH_ACCESS" and r.get("state") == "active" for r in entitlements),
            f"phase_5_impact RESEARCH_ACCESS must be active: {codes}",
        )
        require(
            any(
                isinstance(r, dict)
                and r.get("contract_id") == model_b_contract_id
                and r.get("service_code") == "model_signal_subscription"
                and r.get("state") == "active"
                for r in entitlements
            ),
            f"phase_5_impact model_signal_subscription must be active on {model_b_contract_id}: {codes}",
        )
    elif phase_id == "phase_6_upgrade_denied":
        require(bool(extra.get("upgrade_application_id")), "phase_6_upgrade_denied missing upgrade_application_id")
        require(isinstance(entitlements, list) and bool(entitlements), "phase_6_upgrade_denied missing entitlements")
        research_rows = [r for r in entitlements if isinstance(r, dict) and r.get("service_code") == "RESEARCH_ACCESS"]
        require(bool(research_rows) and all(r.get("state") == "active" for r in research_rows), "phase_6_upgrade_denied RESEARCH_ACCESS must remain active")
    elif phase_id == "phase_7_overdue":
        old_handoff_id = extra.get("old_handoff_id")
        require(isinstance(old_handoff_id, str) and bool(old_handoff_id.strip()), "phase_7_overdue missing old_handoff_id")
        require(_is_exact_int(counts.get("overdue_notices"), 1), "phase_7_overdue counts.overdue_notices must be 1")
        notices = world_phase.get("overdue_notices")
        require(isinstance(notices, list) and len(notices) == 1 and isinstance(notices[0], dict), "phase_7_overdue requires exactly 1 overdue notice")
        first = notices[0]
        require(first.get("state") == "sent", "phase_7_overdue notice state must be sent")
        require(first.get("suspended_scope") == "new_matching_recommendations", "phase_7_overdue notice suspended_scope mismatch")
        first_services = first.get("continuing_services")
        require(isinstance(first_services, list) and "RESEARCH_ACCESS" in first_services, "phase_7_overdue notice missing RESEARCH_ACCESS")
        require(first.get("policy_status") == "TBD", "phase_7_overdue notice policy_status must be TBD")
        ov = extra.get("overdue_verification")
        require(isinstance(ov, dict), "phase_7_overdue missing overdue_verification")
        require(_is_exact_int(ov.get("overdue_notices_status"), 200), "phase_7_overdue notices endpoint status must be 200")
        require(_is_exact_int(ov.get("member_overdue_notices_status"), 200), "phase_7_overdue member notices endpoint status must be 200")
        require(_is_exact_int(ov.get("overdue_notice_count"), 1), "phase_7_overdue notice count must be 1")
        require(ov.get("notice_state") == "sent" and ov.get("notice_state") == first.get("state"), "phase_7_overdue verification notice_state mismatch")
        require(ov.get("suspended_scope") == "new_matching_recommendations" and ov.get("suspended_scope") == first.get("suspended_scope"), "phase_7_overdue verification suspended_scope mismatch")
        require(
            isinstance(ov.get("continuing_services"), list)
            and ov.get("continuing_services") == first_services
            and "RESEARCH_ACCESS" in ov.get("continuing_services"),
            "phase_7_overdue verification continuing_services mismatch",
        )
        require(ov.get("policy_status") == "TBD" and ov.get("policy_status") == first.get("policy_status"), "phase_7_overdue verification policy_status mismatch")
        _require_explicit_null(ov, "member_handoff_id", "phase_7_overdue old handoff must be explicitly null")
        require(_is_exact_int(ov.get("old_handoff_checkout_status"), 409), "phase_7_overdue old handoff checkout must return 409")
        require(ov.get("old_handoff_checkout_code") == "match_handoff_unavailable", "phase_7_overdue old handoff code mismatch")
        require(_is_exact_int(ov.get("select_paused_status"), 409), "phase_7_overdue select_paused_status must return 409")
        require(ov.get("select_paused_code") == "matching_selection_ineligible", "phase_7_overdue select_paused_code mismatch")
        post = extra.get("post_renewal_handoff_check")
        require(isinstance(post, dict), "phase_7_overdue missing post_renewal_handoff_check")
        require(post.get("old_handoff_id") == old_handoff_id, "phase_7_overdue post-renewal old_handoff_id mismatch")
        _require_explicit_null(post, "member_handoff_id", "phase_7_overdue post-renewal handoff must be explicitly null")
        require(_is_exact_int(post.get("checkout_status"), 409), "phase_7_overdue post-renewal checkout must return 409")
        require(post.get("checkout_code") == "match_handoff_unavailable", "phase_7_overdue post-renewal checkout code mismatch")
        post_candidates = post.get("member_candidates")
        require(
            isinstance(post_candidates, list) and "model-a" in post_candidates and "model-b" in post_candidates,
            "phase_7_overdue post-renewal member_candidates missing model-a/model-b",
        )
        require(
            any(isinstance(r, dict) and r.get("service_code") == "RESEARCH_ACCESS" and r.get("state") == "active" for r in entitlements),
            "phase_7_overdue RESEARCH_ACCESS must remain active",
        )
    elif phase_id == "phase_8_recovery_unknown":
        require(counts.get("receipts") == 2, "phase_8_recovery_unknown requires two receipts")
        require(counts.get("judgements") == 2, "phase_8_recovery_unknown requires two judgements")


def verify_limitations(items: object) -> None:
    require(isinstance(items, list), "known_limitations must be list")
    require(items == KNOWN_LIMITATIONS, "known_limitations mismatch")


def verify_run(run_id, attempt):
    match = re.fullmatch(r"ci-([1-9][0-9]*)-([1-9][0-9]*)", str(run_id))
    require(match and match[2] == str(attempt), "run/attempt mismatch")
    return match[1]


def read_bound_receipt(
    output: Path,
    *,
    channel: str,
    product_sha: str,
    tool_sha: str,
    run_id: str,
    attempt: str,
    digest: str,
    scope: str = "full",
) -> tuple[dict[str, object], dict[str, object]]:
    verify_run(run_id, attempt)
    require(scope in {"full", "pilot"}, "unknown scope")
    require(channel in VALID_CHANNELS, f"unsupported channel: {channel}")
    require(product_sha == PRODUCT_SHA, "wrong product SHA")
    require(bool(SHA40_RE.fullmatch(tool_sha)), "invalid tool_sha")
    require(product_sha != tool_sha, "tool_sha must differ from product_sha")
    require(bool(SHA64_RE.fullmatch(digest)), "invalid receipt sha256")
    raw = (output / "receipt.json").read_bytes()
    require(sha256_bytes(raw) == digest, "console receipt sha256 mismatch")
    trace = json.loads(raw)
    binding = trace.get("binding") or {}
    expected_binding = {
        "product_sha": product_sha,
        "tool_sha": tool_sha,
        "channel": channel,
        "run_id": run_id,
        "attempt": str(attempt),
        "tenant_id": TENANT_ID,
        "scope": scope,
    }
    require(binding == expected_binding, f"binding mismatch: {binding} != {expected_binding}")
    require(trace.get("platform") == "win32" and trace.get("headed") is True, "expected headed Windows")
    browser = trace.get("browser") or {}
    require(browser.get("brand") == VALID_CHANNELS[channel], f"wrong browser brand: {browser}")
    require(bool(str(browser.get("version", "")).strip()), "missing browser version")
    require(browser.get("viewport") == list(VIEWPORT), f"wrong browser viewport: {browser}")
    require(browser.get("locale") == "zh-TW", f"wrong locale: {browser}")
    require(browser.get("timezone") == "Asia/Taipei", f"wrong timezone: {browser}")
    require(browser.get("lang") == "zh-Hant", f"wrong html lang: {browser}")
    world_raw = (output / "match-world.json").read_bytes()
    require(sha256_bytes(world_raw) == trace.get("world_sha256"), "match-world.json sha256 mismatch")
    world = json.loads(world_raw)
    require(world.get("binding") == expected_binding, "match-world.json binding mismatch")
    return trace, world


def verify_receipt(
    output: Path,
    *,
    channel: str,
    product_sha: str,
    tool_sha: str,
    run_id: str,
    attempt: str,
    digest: str,
    scope: str = "full",
    allow_item_failures: bool = False,
) -> dict[str, object]:
    trace, world = read_bound_receipt(
        output,
        channel=channel,
        product_sha=product_sha,
        tool_sha=tool_sha,
        run_id=run_id,
        attempt=attempt,
        digest=digest,
        scope=scope,
    )
    verify_limitations(trace.get("known_limitations"))
    phases = trace.get("phases")
    require(isinstance(phases, list) and bool(phases), "phases missing")
    expected_phases = ["phase_1_eligible"] if scope == "pilot" else PHASES
    require([p.get("id") for p in phases] == expected_phases, "phase list mismatch")
    world_phases = world.get("phases")
    require(isinstance(world_phases, dict) and set(world_phases) == set(expected_phases), "match-world.json phase mismatch")
    rows = trace.get("rows")
    require(isinstance(rows, list), "rows must be list")
    expected_rows = ["S03.1-eligible"] if scope == "pilot" else ROWS
    row_ids = [r.get("id") for r in rows]
    require(len(row_ids) == len(set(row_ids)), "duplicate row in receipt")
    require(row_ids == expected_rows, f"row list mismatch: {row_ids}")
    for row in rows:
        status = row.get("result")
        require(status in VALID_STATUSES, f"invalid status for {row.get('id')}: {status}")
        if status == "not_run":
            require(bool(str(row.get("reason", "")).strip()), f"not_run row missing reason: {row.get('id')}")
        if status == "failed":
            require(bool(str(row.get("first_failed_step", "")).strip()), f"failed row missing first_failed_step: {row.get('id')}")
    recomputed = compute_rows(phases, scope=scope)
    require(rows == recomputed, "rows do not match recomputed phase results")

    seen_files = set()
    for phase in phases:
        pid = str(phase.get("id"))
        require(pid in world_phases, f"match-world.json missing phase: {pid}")
        if phase.get("result") == "passed":
            require(phase.get("readiness_checked") is True, f"passed phase missing readiness_checked: {pid}")
            errors = phase.get("errors")
            require(isinstance(errors, list) and len(errors) == 0, f"passed phase has page errors: {pid}: {errors}")
            _require_subject(phase, world_phases[pid])
            verify_world_for_phase(pid, world_phases[pid], scope=scope)
        verify_writes_for_phase(phase, scope=scope, world_phase=world_phases[pid])
        verify_requests_for_phase(phase, scope=scope, world_phase=world_phases[pid])
        for index, shot in enumerate(phase.get("shots", [])):
            name, row = shot.get("file", ""), shot.get("row_id")
            require(row in expected_rows and ROW_SPECS[row]["phase"] == pid, "unexpected screenshot row")
            require(name not in seen_files and name == f"{pid}-{row}-{index}.png", "mixed or duplicate image")
            seen_files.add(name)
            verify_shot(output, shot)
        if phase.get("result") == "passed":
            require(bool(phase.get("shots")), f"passed phase missing screenshots: {pid}")
            for row_id in expected_rows:
                spec = ROW_SPECS[row_id]
                if spec["phase"] != pid:
                    continue
                for text in spec["drawer_assertions"]:
                    require(
                        any(
                            s.get("row_id") == row_id
                            and text == s.get("expected")
                            and text in str(s.get("actual", ""))
                            and s.get("drawer_open") is True
                            and s.get("root_inert") is True
                            for s in phase.get("shots", [])
                        ),
                        f"{row_id} drawer assertion '{text}' missing drawer_open/root_inert",
                    )

    if not allow_item_failures:
        failed_or_missing = [r["id"] for r in rows if r["result"] != "passed"]
        require(not failed_or_missing, f"non-passed rows: {failed_or_missing}")
    return trace


def browser_summary_md(trace: dict[str, object]) -> str:
    binding = trace["binding"]
    browser = trace.get("browser", {})
    lines = [
        f"# UX5-MATCH Windows 收證摘要（{binding['channel']}）",
        "",
        f"- Product SHA: `{binding['product_sha']}`",
        f"- Tool SHA: `{binding['tool_sha']}`",
        f"- Run / Attempt: `{binding['run_id']}` / `{binding['attempt']}`",
        f"- Scope: `{binding['scope']}`",
        f"- Browser: `{browser.get('brand', 'unknown')}` `{browser.get('version', 'unknown')}` ({browser.get('viewport')})",
        f"- World SHA-256: `{trace.get('world_sha256')}`",
        "",
        "|列|階段|結果|截圖數|備註 / 第一失敗步驟|",
        "|---|---|---|---|---|",
    ]
    for row in trace["rows"]:
        note = row.get("first_failed_step") or row.get("reason") or ""
        lines.append(f"|{row['id']}|{row['phase']}|{row['result']}|{len(row.get('evidence', []))}|{note}|")
    lines.extend(["", "## 已知限制（未列為通過）", ""])
    for item in trace["known_limitations"]:
        lines.append(f"- `{item['id']}`（`{item['status']}`）：{item['summary']}")
    return "\n".join(lines) + "\n"


def collect_cmd(args: argparse.Namespace) -> int:
    output = args.output.resolve()
    runtime_dir = args.runtime_dir.resolve()
    product_dir = args.product_dir.resolve()
    require(not output.exists(), f"output already exists: {output}")
    output.mkdir(parents=True)
    if runtime_dir.exists():
        shutil.rmtree(runtime_dir)
    runtime_dir.mkdir(parents=True)
    token = secrets.token_urlsafe(32)
    binding = {
        "product_sha": args.product_sha,
        "tool_sha": args.tool_sha,
        "channel": args.channel,
        "run_id": args.run_id,
        "attempt": str(args.attempt),
        "tenant_id": TENANT_ID,
        "scope": args.scope,
    }
    (runtime_dir / "match-binding.json").write_text(json.dumps(binding, ensure_ascii=False), encoding="utf-8")
    env = _clean_env()
    with fixture(product_dir, runtime_dir, env, token) as origin:
        proc = subprocess.run(
            ["node", str(HERE / "match.mjs"), origin, str(output)],
            cwd=str(product_dir),
            input=json.dumps({"binding": binding, "token": token, "manifest": manifest()}),
            text=True,
            env=env,
            encoding="utf-8",
        )
    world_src = runtime_dir / "match-world.json"
    require(world_src.is_file(), "match-world.json missing after fixture shutdown")
    world_bytes = world_src.read_bytes()
    (output / "match-world.json").write_bytes(world_bytes)
    receipt_path = output / "receipt.json"
    trace = json.loads(receipt_path.read_bytes()) if receipt_path.is_file() else {"binding": binding, "browser": {}, "phases": []}
    trace["binding"] = binding
    trace["world_sha256"] = sha256_bytes(world_bytes)
    trace["known_limitations"] = KNOWN_LIMITATIONS
    trace["rows"] = compute_rows(trace.get("phases", []), scope=args.scope)
    receipt_path.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "summary.md").write_text(browser_summary_md(trace), encoding="utf-8")
    digest = sha256_file(receipt_path)
    print(f"Receipt SHA256 {digest}", flush=True)
    has_failure = any(r["result"] != "passed" for r in trace["rows"])
    return proc.returncode or (1 if has_failure else 0)


def parse_junit(xml_path: Path) -> tuple[dict[str, int], list[dict[str, str]]]:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    cases = list(root.iter("testcase"))
    counts = {"total": len(cases), "passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    details: list[dict[str, str]] = []
    for case in cases:
        name = case.attrib.get("name", "")
        classname = case.attrib.get("classname", "")
        if case.find("failure") is not None:
            outcome = "failed"
            counts["failed"] += 1
        elif case.find("error") is not None:
            outcome = "errors"
            counts["errors"] += 1
        elif case.find("skipped") is not None:
            outcome = "skipped"
            counts["skipped"] += 1
        else:
            outcome = "passed"
            counts["passed"] += 1
        details.append({"classname": classname, "name": name, "outcome": outcome})
    return counts, details


def _run_pytest_groups(
    product_dir: Path,
    output: Path,
    groups: list[tuple[str, list[str], list[str], bool]],
    *,
    env_extra: dict[str, str] | None = None,
) -> tuple[list[dict[str, object]], dict[str, list[dict[str, str]]]]:
    output.mkdir(parents=True, exist_ok=True)
    junit_dir = output / "junit"
    log_dir = output / "logs"
    junit_dir.mkdir(exist_ok=True)
    log_dir.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join((str(product_dir / "apps/api/src"), str(product_dir))),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUTF8": "1",
        **(env_extra or {}),
    }
    def _run_one(item: tuple[str, list[str], list[str], bool]) -> tuple[dict[str, object], list[dict[str, str]]]:
        name, targets, options, zero_skip = item
        xml_path = junit_dir / f"{name}.xml"
        log_path = log_dir / f"{name}.log"
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            *options,
            f"--junitxml={xml_path}",
            *targets,
        ]
        print(f"[group] start {name}", flush=True)
        started = time.monotonic()
        with log_path.open("wb") as fh:
            proc = subprocess.run(
                cmd,
                cwd=str(product_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=fh,
                stderr=subprocess.STDOUT,
            )
        duration = round(time.monotonic() - started, 2)
        if xml_path.is_file():
            counts, details = parse_junit(xml_path)
            junit_sha = sha256_file(xml_path)
        else:
            counts = {"total": 0, "passed": 0, "failed": 0, "errors": 1, "skipped": 0}
            details = []
            junit_sha = ""
        ok = (
            proc.returncode == 0
            and not missing_cases(name, details)
            and counts["passed"] > 0
            and counts["failed"] == 0
            and counts["errors"] == 0
            and (not zero_skip or counts["skipped"] == 0)
        )
        status = "passed" if ok else "failed"
        print(
            f"[group] end {name} status={status} exit={proc.returncode} "
            f"passed={counts['passed']} failed={counts['failed']} "
            f"errors={counts['errors']} skipped={counts['skipped']} ({duration}s)",
            flush=True,
        )
        record = {
            "name": name,
            "targets": targets,
            "options": options,
            "zero_skip_required": zero_skip,
            "returncode": proc.returncode,
            "duration_seconds": duration,
            "missing_required": missing_cases(name, details),
            "skipped_cases": [c["name"] for c in details if c["outcome"] == "skipped"],
            "counts": counts,
            "status": status,
            "junit_file": f"junit/{name}.xml",
            "junit_sha256": junit_sha,
            "log_file": f"logs/{name}.log",
            "log_sha256": sha256_file(log_path),
        }
        return record, details

    records: list[dict[str, object]] = []
    all_cases: dict[str, list[dict[str, str]]] = {}
    max_workers = max(1, min(4, len(groups), os.cpu_count() or 2))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for record, details in pool.map(_run_one, groups):
            records.append(record)
            all_cases[str(record["name"])] = details
    return records, all_cases


def linux_summary_md(receipt: dict[str, object]) -> str:
    operational = receipt["kind"] == "operational"
    if operational:
        lines = [
            "# UX5-MATCH Linux 營運回歸與 PG16 摘要", "",
            f"- Product SHA: `{receipt['product_sha']}`",
        ]
    else:
        require(receipt["kind"] == "catalog_junction", "unknown Linux receipt kind")
        lines = [
            "# UX5-MATCH × UX5-CATALOG 停售接合摘要", "",
            f"- Base Match Product SHA: `{receipt['base_match_product_sha']}`",
            f"- Catalog Junction Product SHA: `{receipt['catalog_product_sha']}`",
        ]
    lines.extend([
        f"- Tool SHA: `{receipt['tool_sha']}`",
        f"- Run / Attempt: `{receipt['run_id']}` / `{receipt['attempt']}`",
    ])
    if operational:
        lines.append(f"- PostgreSQL: `{'; '.join(receipt['pg_versions']) or 'unknown'}`")
    lines.extend([
        "",
        "|組別|狀態|exit|通過|失敗|錯誤|略過|秒數|",
        "|---|---|---|---|---|---|---|---|",
    ])
    for g in receipt["groups"]:
        c = g["counts"]
        lines.append(f"|{g['name']}|{g['status']}|{g['returncode']}|{c['passed']}|{c['failed']}|{c['errors']}|{c['skipped']}|{g['duration_seconds']}|")
    if not operational:
        lines.extend(["", "## 必驗停售接合案例", ""])
        for name in REQUIRED_CATALOG_PAUSE_TESTS:
            lines.append(f"- `{name}`: `{receipt['required_pause_cases'].get(name, 'missing')}`")
    return "\n".join(lines) + "\n"


def operational_cmd(args: argparse.Namespace) -> int:
    product_dir = args.product_dir.resolve()
    output = args.output.resolve()
    pg_version_file = Path(args.pg_version_file) if args.pg_version_file else None
    pg_versions = pg_version_file.read_text(encoding="utf-8").strip().splitlines() if pg_version_file and pg_version_file.is_file() else []

    groups = [
        ("matching", ["tests/modules/matching"], ["--import-mode=importlib", "--rootdir=."], False),
        ("kyc_suitability_core", ["tests/modules/kyc_suitability/test_uat.py"], [], False),
        ("kyc_suitability_worker_http", ["tests/modules/kyc_suitability/test_contract_worker_http.py"], [], False),
        ("contracts_entitlements_core", ["tests/modules/contracts_entitlements/test_uat.py", "tests/modules/contracts_entitlements/test_ux5_matching_service_scope.py"], [], False),
        ("contracts_entitlements_worker_http", ["tests/modules/contracts_entitlements/test_contract_worker_http.py"], [], False),
        ("ux5_subscription", ["tests/modules/ux5_subscription"], ["--import-mode=importlib", "--rootdir=."], False),
        (
            "qa_matching_related",
            [
                "qa/test_ux_v4_matching.py",
                "qa/test_ux_v5_matching.py",
                "qa/test_ux_v4_subscriptions.py",
                "qa/test_ux_v5_subscriptions.py",
                "qa/test_ux_v4_shell.py",
                "qa/test_ux_v5_workbench_assignment.py",
                "qa/test_ux_v5_catalog.py",
            ],
            ["--import-mode=importlib", "--rootdir=."],
            False,
        ),
        ("ux5_uat_matching_offline", ["tests/e2e/ux5_uat/test_matching.py"], [], False),
        (
            "matching_pg16_zero_skip",
            [
                "tests/modules/matching/test_ux5_contract_impact.py",
                "tests/modules/matching/test_ux5_contract_impact_http.py",
                "tests/modules/matching/test_ux5_matching_migration.py",
                "tests/modules/matching/test_ux5_postgres_recovery.py",
            ],
            ["--import-mode=importlib", "--rootdir=."],
            True,
        ),
    ]
    records, _ = _run_pytest_groups(product_dir, output, groups)
    receipt = {
        "kind": "operational",
        "product_sha": args.product_sha,
        "tool_sha": args.tool_sha,
        "run_id": args.run_id,
        "attempt": str(args.attempt),
        "pg_versions": pg_versions,
        "groups": records,
    }
    receipt_path = output / "operational-receipt.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "operational-summary.md").write_text(linux_summary_md(receipt), encoding="utf-8")
    digest = sha256_file(receipt_path)
    print(f"Operational Receipt SHA256 {digest}", flush=True)
    return 0 if all(g["status"] == "passed" for g in records) else 1


def verify_operational_receipt(
    output: Path,
    *,
    product_sha: str,
    tool_sha: str,
    run_id: str,
    attempt: str,
    digest: str,
    allow_failures: bool = False,
) -> dict[str, object]:
    require(product_sha == PRODUCT_SHA, "wrong product SHA")
    verify_run(run_id, attempt)
    require(bool(SHA40_RE.fullmatch(product_sha)) and bool(SHA40_RE.fullmatch(tool_sha)), "invalid SHA")
    require(product_sha != tool_sha, "tool_sha must differ from product_sha")
    raw = (output / "operational-receipt.json").read_bytes()
    require(sha256_bytes(raw) == digest, "operational receipt sha256 mismatch")
    data = json.loads(raw)
    require(data.get("kind") == "operational", "wrong receipt kind")
    require(data.get("product_sha") == product_sha, "product_sha mismatch")
    require(data.get("tool_sha") == tool_sha, "tool_sha mismatch")
    require(data.get("run_id") == run_id and str(data.get("attempt")) == str(attempt), "run mismatch")
    pg_versions = data.get("pg_versions") or []
    require(
        len(pg_versions) == 2 and all(re.match(rf"^{role} server_version_num=16[0-9]{{4}} version=PostgreSQL 16\.", line)
                                      for role, line in zip(("service", "initdb"), pg_versions)),
        f"PostgreSQL 16 versions not verified: {pg_versions}",
    )
    groups = data.get("groups") or []
    require([g.get("name") for g in groups] == OPERATIONAL_GROUP_NAMES, "operational groups mismatch")
    for g in groups:
        require(g.get("junit_file") == f"junit/{g['name']}.xml" and g.get("log_file") == f"logs/{g['name']}.log",
                "group evidence path mismatch")
        xml_path = output / g["junit_file"]
        log_path = output / g["log_file"]
        require(xml_path.is_file() and sha256_file(xml_path) == g["junit_sha256"], f"junit digest mismatch: {g['name']}")
        require(log_path.is_file() and sha256_file(log_path) == g["log_sha256"], f"log digest mismatch: {g['name']}")
        counts, details = parse_junit(xml_path)
        if not allow_failures:
            missing = missing_cases(g["name"], details)
            require(not missing, f"missing required cases: {missing}")
            require(g["returncode"] == 0 and counts["passed"] > 0
                    and not counts["failed"] and not counts["errors"], f"failed or empty group: {g['name']}")
        require(g.get("skipped_cases") == [c["name"] for c in details if c["outcome"] == "skipped"]
                and g.get("missing_required") == missing_cases(g["name"], details), "case inventory mismatch")
        require(counts == g["counts"], f"junit count mismatch: {g['name']}")
        if g["name"] == "matching_pg16_zero_skip":
            require(g.get("zero_skip_required") is True, "PG16 group must enforce zero skip")
            if not allow_failures:
                require(counts["skipped"] == 0 and counts["passed"] > 0, "PG16 group must have zero skips and >0 passed")
    if not allow_failures:
        failed = [g["name"] for g in groups if g["status"] != "passed"]
        require(not failed, f"failed operational groups: {failed}")
    return data


def catalog_junction_cmd(args: argparse.Namespace) -> int:
    catalog_dir = args.catalog_dir.resolve()
    output = args.output.resolve()
    groups = [
        ("catalog_sales", ["tests/modules/catalog/test_ux5_catalog_sales.py"], ["--import-mode=importlib", "--rootdir=."], False),
        ("catalog_subflow", ["tests/modules/catalog/test_ux5_catalog_subflow_behavior.py"], ["--import-mode=importlib", "--rootdir=."], False),
        ("qa_catalog", ["qa/test_ux_v5_catalog.py"], ["--import-mode=importlib", "--rootdir=."], False),
        ("matching_a_e01", ["tests/modules/matching/test_ux5_matching_subflow_behavior.py"], ["--import-mode=importlib", "--rootdir=.", "-k", "a_e01"], False),
    ]
    records, all_cases = _run_pytest_groups(catalog_dir, output, groups)
    pause_outcomes = {
        case["name"]: case["outcome"]
        for case in all_cases.get("catalog_sales", [])
        if case["name"] in REQUIRED_CATALOG_PAUSE_TESTS
    }
    receipt = {
        "kind": "catalog_junction",
        "base_match_product_sha": args.product_sha,
        "catalog_product_sha": args.catalog_sha,
        "tool_sha": args.tool_sha,
        "run_id": args.run_id,
        "attempt": str(args.attempt),
        "required_pause_cases": pause_outcomes,
        "groups": records,
    }
    receipt_path = output / "catalog-junction-receipt.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "catalog-junction-summary.md").write_text(linux_summary_md(receipt), encoding="utf-8")
    digest = sha256_file(receipt_path)
    print(f"Catalog Junction Receipt SHA256 {digest}", flush=True)
    ok = (
        all(g["status"] == "passed" for g in records)
        and all(pause_outcomes.get(name) == "passed" for name in REQUIRED_CATALOG_PAUSE_TESTS)
    )
    return 0 if ok else 1


def verify_catalog_junction_receipt(
    output: Path,
    *,
    product_sha: str,
    catalog_sha: str,
    tool_sha: str,
    run_id: str,
    attempt: str,
    digest: str,
    allow_failures: bool = False,
) -> dict[str, object]:
    verify_run(run_id, attempt)
    require(product_sha == catalog_sha == PRODUCT_SHA, "wrong junction SHA")
    for val in (product_sha, catalog_sha, tool_sha):
        require(bool(SHA40_RE.fullmatch(val)), "invalid SHA")
    require(tool_sha not in {product_sha, catalog_sha}, "tool_sha must differ from product SHAs")
    raw = (output / "catalog-junction-receipt.json").read_bytes()
    require(sha256_bytes(raw) == digest, "catalog junction receipt sha256 mismatch")
    data = json.loads(raw)
    require(data.get("kind") == "catalog_junction", "wrong receipt kind")
    require(data.get("base_match_product_sha") == product_sha, "base_match_product_sha mismatch")
    require(data.get("catalog_product_sha") == catalog_sha, "catalog_product_sha mismatch")
    require(data.get("tool_sha") == tool_sha, "tool_sha mismatch")
    require(data.get("run_id") == run_id and str(data.get("attempt")) == str(attempt), "run mismatch")
    groups = data.get("groups") or []
    require([g.get("name") for g in groups] == CATALOG_JUNCTION_GROUP_NAMES, "catalog junction groups mismatch")
    all_cases: dict[str, list[dict[str, str]]] = {}
    for g in groups:
        require(g.get("junit_file") == f"junit/{g['name']}.xml" and g.get("log_file") == f"logs/{g['name']}.log",
                "group evidence path mismatch")
        xml_path = output / g["junit_file"]
        log_path = output / g["log_file"]
        require(xml_path.is_file() and sha256_file(xml_path) == g["junit_sha256"], f"junit digest mismatch: {g['name']}")
        require(log_path.is_file() and sha256_file(log_path) == g["log_sha256"], f"log digest mismatch: {g['name']}")
        counts, details = parse_junit(xml_path)
        if not allow_failures:
            missing = missing_cases(g["name"], details)
            require(not missing, f"missing required cases: {missing}")
            require(g["returncode"] == 0 and counts["passed"] > 0
                    and not counts["failed"] and not counts["errors"], f"failed or empty group: {g['name']}")
        require(g.get("skipped_cases") == [c["name"] for c in details if c["outcome"] == "skipped"]
                and g.get("missing_required") == missing_cases(g["name"], details), "case inventory mismatch")
        require(counts == g["counts"], f"junit count mismatch: {g['name']}")
        all_cases[g["name"]] = details
    pause_outcomes = {
        case["name"]: case["outcome"]
        for case in all_cases.get("catalog_sales", [])
        if case["name"] in REQUIRED_CATALOG_PAUSE_TESTS
    }
    require(pause_outcomes == data.get("required_pause_cases"), "required_pause_cases mismatch")
    if not allow_failures:
        require(all(g["status"] == "passed" for g in groups), "failed catalog junction groups")
        require(
            all(pause_outcomes.get(name) == "passed" for name in REQUIRED_CATALOG_PAUSE_TESTS),
            f"pause tests not passed: {pause_outcomes}",
        )
    return data


def verify_reports(folder: Path, kind: str, receipt: dict[str, object]) -> None:
    """Compare hosted reports with the verified receipt, allowing Windows line endings."""
    if kind in VALID_CHANNELS:
        name, marker = "summary.md", BROWSER_VERIFIED
        expected = browser_summary_md(receipt)
    else:
        name, marker = {
            "operational": ("operational-summary.md", OPERATIONAL_VERIFIED),
            "catalog": ("catalog-junction-summary.md", CATALOG_VERIFIED),
        }[kind]
        expected = linux_summary_md(receipt)
    summary = folder / "evidence" / name
    verified = folder / "verify.txt"
    require(summary.is_file() and summary.read_text(encoding="utf-8") == expected,
            f"{kind} summary missing or inconsistent with receipt")
    require(verified.is_file() and verified.read_text(encoding="utf-8").splitlines() == [marker],
            f"{kind} verification missing or unsuccessful")


def verify_round(root: Path, *, tool_sha: str, run_id: str, attempt: str):
    """Read the original four artifact folders downloaded for a single hosted run."""
    number = verify_run(run_id, attempt)
    common = dict(product_sha=PRODUCT_SHA, tool_sha=tool_sha, run_id=run_id, attempt=attempt)
    for kind, prefix in (("chrome", ""), ("msedge", ""), ("operational", "Operational "), ("catalog", "Catalog Junction ")):
        folder = root / f"ux5-match-{kind}-{number}-{attempt}"
        output = folder / "evidence"
        console = (folder / "console.txt").read_text(encoding="utf-8")
        digests = re.findall(rf"^{prefix}Receipt SHA256 ([0-9a-f]{{64}})$", console, re.M)
        require(len(digests) == 1, f"{kind} missing or duplicate console digest")
        digest, = digests
        if kind in VALID_CHANNELS:
            receipt = verify_receipt(output, channel=kind, digest=digest, **common)
            stats = f"{len(receipt['rows'])} rows, {sum(len(p['shots']) for p in receipt['phases'])} images"
        else:
            if kind == "operational":
                receipt = verify_operational_receipt(output, digest=digest, **common)
                versions = (folder / "pg-version.txt").read_text(encoding="utf-8").splitlines()
                require(versions == receipt["pg_versions"], "PG versions differ from hosted probe")
            else:
                receipt = verify_catalog_junction_receipt(output, catalog_sha=CATALOG_SHA, digest=digest, **common)
            stats = ", ".join(f"{g['name']} {g['counts']['passed']} passed/{g['counts']['skipped']} skipped"
                              for g in receipt["groups"])
        verify_reports(folder, kind, receipt)
        print(f"{kind} {digest} {stats}")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) >= 3 and argv[0] == "_serve":
        token = os.environ.get("UX5_MATCH_HARNESS_TOKEN", "")
        require(bool(token), "missing harness token")
        _serve_main(Path(argv[1]).resolve(), Path(argv[2]).resolve(), token)
        return 0

    parser = argparse.ArgumentParser(description="UX5-MATCH Windows/Linux evidence tool")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_collect = sub.add_parser("collect")
    p_collect.add_argument("--product-dir", type=Path, required=True)
    p_collect.add_argument("--runtime-dir", type=Path, required=True)
    p_collect.add_argument("--output", type=Path, required=True)
    p_collect.add_argument("--channel", choices=sorted(VALID_CHANNELS), required=True)
    p_collect.add_argument("--product-sha", default=PRODUCT_SHA)
    p_collect.add_argument("--tool-sha", required=True)
    p_collect.add_argument("--run-id", required=True)
    p_collect.add_argument("--attempt", required=True)
    p_collect.add_argument("--scope", choices=("pilot", "full"), default="full")

    p_round = sub.add_parser("verify-round")
    p_round.add_argument("--output", type=Path, required=True)
    p_round.add_argument("--tool-sha", required=True)
    p_round.add_argument("--run-id", required=True)
    p_round.add_argument("--attempt", required=True)

    p_verify = sub.add_parser("verify")
    p_verify.add_argument("--output", type=Path, required=True)
    p_verify.add_argument("--channel", choices=sorted(VALID_CHANNELS), required=True)
    p_verify.add_argument("--product-sha", default=PRODUCT_SHA)
    p_verify.add_argument("--tool-sha", required=True)
    p_verify.add_argument("--run-id", required=True)
    p_verify.add_argument("--attempt", required=True)
    p_verify.add_argument("--scope", choices=("pilot", "full"), default="full")
    p_verify.add_argument("--sha256", required=True)
    p_verify.add_argument("--allow-item-failures", action="store_true")

    p_op = sub.add_parser("operational")
    p_op.add_argument("--product-dir", type=Path, required=True)
    p_op.add_argument("--output", type=Path, required=True)
    p_op.add_argument("--product-sha", default=PRODUCT_SHA)
    p_op.add_argument("--tool-sha", required=True)
    p_op.add_argument("--run-id", required=True)
    p_op.add_argument("--attempt", required=True)
    p_op.add_argument("--pg-version-file", default="")

    p_vop = sub.add_parser("verify-operational")
    p_vop.add_argument("--output", type=Path, required=True)
    p_vop.add_argument("--product-sha", default=PRODUCT_SHA)
    p_vop.add_argument("--tool-sha", required=True)
    p_vop.add_argument("--run-id", required=True)
    p_vop.add_argument("--attempt", required=True)
    p_vop.add_argument("--sha256", required=True)
    p_vop.add_argument("--allow-failures", action="store_true")

    p_cat = sub.add_parser("catalog-junction")
    p_cat.add_argument("--catalog-dir", type=Path, required=True)
    p_cat.add_argument("--output", type=Path, required=True)
    p_cat.add_argument("--product-sha", default=PRODUCT_SHA)
    p_cat.add_argument("--catalog-sha", default=CATALOG_SHA)
    p_cat.add_argument("--tool-sha", required=True)
    p_cat.add_argument("--run-id", required=True)
    p_cat.add_argument("--attempt", required=True)

    p_vcat = sub.add_parser("verify-catalog-junction")
    p_vcat.add_argument("--output", type=Path, required=True)
    p_vcat.add_argument("--product-sha", default=PRODUCT_SHA)
    p_vcat.add_argument("--catalog-sha", default=CATALOG_SHA)
    p_vcat.add_argument("--tool-sha", required=True)
    p_vcat.add_argument("--run-id", required=True)
    p_vcat.add_argument("--attempt", required=True)
    p_vcat.add_argument("--sha256", required=True)
    p_vcat.add_argument("--allow-failures", action="store_true")

    args = parser.parse_args(argv)
    verify_run(args.run_id, args.attempt)
    if hasattr(args, "product_sha"):
        require(args.product_sha == getattr(args, "catalog_sha", PRODUCT_SHA) == PRODUCT_SHA, "wrong product SHA")
        require(SHA40_RE.fullmatch(args.tool_sha) and args.tool_sha != PRODUCT_SHA, "wrong tool SHA")
    if args.cmd == "verify-round":
        verify_round(args.output.resolve(), tool_sha=args.tool_sha, run_id=args.run_id, attempt=args.attempt)
        return 0
    if args.cmd == "collect":
        return collect_cmd(args)
    if args.cmd == "verify":
        verify_receipt(
            args.output.resolve(),
            channel=args.channel,
            product_sha=args.product_sha,
            tool_sha=args.tool_sha,
            run_id=args.run_id,
            attempt=args.attempt,
            digest=args.sha256,
            scope=args.scope,
            allow_item_failures=args.allow_item_failures,
        )
        print("Diagnostic only" if args.allow_item_failures or args.scope == "pilot" else BROWSER_VERIFIED)
        return 0
    if args.cmd == "operational":
        return operational_cmd(args)
    if args.cmd == "verify-operational":
        verify_operational_receipt(
            args.output.resolve(),
            product_sha=args.product_sha,
            tool_sha=args.tool_sha,
            run_id=args.run_id,
            attempt=args.attempt,
            digest=args.sha256,
            allow_failures=args.allow_failures,
        )
        print("Diagnostic only" if args.allow_failures else OPERATIONAL_VERIFIED)
        return 0
    if args.cmd == "catalog-junction":
        return catalog_junction_cmd(args)
    if args.cmd == "verify-catalog-junction":
        verify_catalog_junction_receipt(
            args.output.resolve(),
            product_sha=args.product_sha,
            catalog_sha=args.catalog_sha,
            tool_sha=args.tool_sha,
            run_id=args.run_id,
            attempt=args.attempt,
            digest=args.sha256,
            allow_failures=args.allow_failures,
        )
        print("Diagnostic only" if args.allow_failures else CATALOG_VERIFIED)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
