# UX5-AML-DEV-6　AML 開發環境申報 adapter 與模組註冊

接回原卡 `UX5-AML`（[UX5-AML 工作包](../../../project/ux-v5-workpackets/UX5-AML.md) 的 W04、UC-17-C-N01／E01／E02 及 [S17.3](../../../docs/ux-v5/text/S17_3.txt)），延續 [DEV-3 生命週期與服務命令](ux5-filing-lifecycle.md) 與 [DEV-4 HTTP 驗證](ux5-filing-http.md)。原卡 `UX5-AML` 保留原交付與外部驗收；本卡只做可獨立驗證的開發，不代行外部操作，不更動 `UX5-AML` 或任何 `PRICING` 任務分工。

## Codex2 接續與本輪驗證（2026-12-20）

- Owner `Codex2`，獨審 `Codex`，交付分支 `codex2/ux5-aml-dev-6`，目標 `dev`。接手時 Supervisor 僅有本卡 worker `codex-20261220T062711Z-6868f7f1` 涉及 M04。原工作樹已無掛載，無法查證移除前的未提交內容。新工作樹僅有既存未追蹤的 `apps/admin/node_modules` 連結，未納入提交。
- `git fetch origin` 後兩個任務分支均無遠端 head 或既有 PR，任務無鎖定候選。指定核對基準至本輪 dev 的 M04 程式、測試均無差異。原分支 `antigravity2/ux5-aml-dev-6` 保留於 `d0dd2f7352d7383ec7ee69fa1835c37ddb53f873`。依 `git rev-parse 76b0d69b^` 更正下方舊 base 的誤植。
- 在指定分支快轉至 dev base `1b7513e52259a4d1c76aeea39d944f785a1fa576` 後，以 `git merge --no-ff antigravity2/ux5-aml-dev-6` 保留原三筆提交。驗證 HEAD `a146333877055b2fd788e9a5453cd1f1bb086878`。與原分支相比，模組程式與測試無差異。其後僅更新本紀錄，完整送審 SHA 以 PR head 與 handoff 核對。
- 下列探針在 dev base 回傳兩個 `None`（exit 0），確認注入缺口仍在。合併後兩處均回傳 `SyntheticFilingProvider`（exit 0）。原卡接回位置與各驗收項的測試名稱見下方對照表。

```bash
VENV_PY="$AI_STATUS_ROOT/.venv/bin/python"
PYTHONPATH=.:apps/api/src "$VENV_PY" -c 'from longhao_platform.app import PlatformRuntime; from longhao_platform.contracts import PlatformConfig; from longhao_platform.synthetic_world import existing_world; w=existing_world(PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True))); print(w.service("M04","service").filing_provider); print(w.service("M04","filing_provider"))'
```

本輪於上述驗證 HEAD 重跑下方相同命令，使用共用虛擬環境。C、F 均包含在 A，未重複加總。每組 pytest 皆有 OpenTelemetry 與 Starlette TestClient 的相依套件棄用警告各一。

| 檢查 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| C 原生組裝、租戶隔離、恢復與拒絕 | 19 | 0 | 0 | 0 |
| F 申報生命週期與 HTTP | 33 | 0 | 0 | 0 |
| A AML 全模組 Python | 114 | 0 | 0 | 0 |
| Q UX4 AML 與平台 runtime | 15 | 0 | 0 | 0 |
| V 契約、文件、SQL 語法、公開倉庫 | 4 | 0 | 0 | 0 |

V 涵蓋 240 個操作、407 個 schema、64 份事件契約及 7 個 SQL 檔的語法。無 migration 或 UI 變更。獨審與 CI 須另核對送審 SHA，外部及部署缺項見文末。

## 原交付基準、範圍與寫入核對

- 指定隔離分支：`antigravity2/ux5-aml-dev-6`，Owner：`Antigravity2`，Reviewer：`Codex`。
- 核對基準：`2315035d1fb08a8d95e3335b7362685ed96d67fc`。執行 `git fetch origin` 後無遠端同名分支、PR 或等效 `aml_cft` 新交付，以 `git merge --ff-only origin/dev` 同步至完整 base `215caafcb94f0ddf4f4a89be9a989dfe4527f2e2`（僅新增 `recovery` 模組 #232，與 M04 無寫入衝突）。
- 程式與測試固定於 `76b0d69bae6f4963bf7d95448956df468098f8f0`，其後僅補寫本驗收紀錄；原分支尚未發布。可用 `git diff --exit-code 76b0d69bae6f4963bf7d95448956df468098f8f0 HEAD -- apps/api/src/modules/aml_cft tests/modules/aml_cft/test_ux5_filing_composition.py` 驗證程式碼零變動。
- 僅寫入 4 個授權檔案（未改共享 `ROUTES`、`service.py`、`filing.py`、`ports.py`、`domain.py`、`repository.py`、OpenAPI／事件／SQL 生成器、RBAC、身分設定或任何真實 provider）：
  1. [synthetic_filing.py](../../../apps/api/src/modules/aml_cft/synthetic_filing.py)：新增模組所屬 `SyntheticFilingProvider` 與 `synthetic_filing_for(config)`，實作 DEV-3 `FilingProviderPort`（`submit` / `lookup` / `is_fake=True` / `name`），只允許 `environment in {"development", "test"}`。
  2. [plugin.py](../../../apps/api/src/modules/aml_cft/plugin.py)：於既有 `register(runtime)` 注入 `filing_provider = synthetic_filing_for(runtime.config)` 至 `AmlCftService(..., filing_provider=filing_provider)` 與 `world.bind(..., filing_provider=filing_provider)`，不新增替代入口或狀態機；先完成環境檢查再建立 `world_for(runtime)`。
  3. [test_ux5_filing_composition.py](test_ux5_filing_composition.py)：以原生 `PlatformRuntime.bootstrap` / `plugin.register` 取得的 `service`、`repository` 與 `filing_provider` 驗證申報完整流程、失敗重播恢復、跨租戶／矛盾回執阻擋及環境拒絕，無本地 `SyntheticChannel` 或 monkeypatch `ROUTES`。
  4. `tests/modules/aml_cft/ux5-filing-composition.md`：本交付與證據紀錄。
- 既有 `tests/modules/aml_cft/test_ux5_filing_lifecycle.py` 與 `tests/modules/aml_cft/test_ux5_filing_http.py` 屬既有生命週期與隔離 HTTP 回歸，保留未改；未留存被本次組裝測試取代的殘留引用。

## 舊版缺口重現與執行命令

Python 3.12.3（repo `.venv`）、pytest 9.2.0、FastAPI 0.165.0，於工作樹根目錄執行。

```bash
VENV_PY="${VENV_PY:-.venv/bin/python}"

# P: 基準 215caafcb94f0ddf4f4a89be9a989dfe4527f2e2 原生模組註冊缺口探針
PYTHONPATH=.:apps/api/src $VENV_PY -c '...'  # PlatformRuntime.bootstrap(PlatformConfig(environment="test", synthetic_providers=True))

# C: 新增原生模組組裝與合成通路測試
PYTHONPATH=.:apps/api/src $VENV_PY -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_filing_composition.py

# F: 既有申報生命週期與 HTTP 回歸
PYTHONPATH=.:apps/api/src $VENV_PY -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_filing_lifecycle.py tests/modules/aml_cft/test_ux5_filing_http.py

# A: 完整 M04 模組測試套件
PYTHONPATH=.:apps/api/src $VENV_PY -m pytest -q -rs --tb=short tests/modules/aml_cft

# Q: UX4 AML 與 PlatformRuntime 整合回歸
PYTHONPATH=.:apps/api/src $VENV_PY -m pytest -q -rs --tb=short qa/test_ux_v4_aml.py qa/test_platform_runtime.py

# V: 契約、文件連結、SQL 與公開倉庫靜態檢查
$VENV_PY scripts/validate_contracts.py
$VENV_PY scripts/validate_docs.py
$VENV_PY scripts/validate_sql.py
$VENV_PY scripts/check_public_repository.py
```

註：`qa/conftest.py` 與 `tests/modules/aml_cft/conftest.py` 同名 `conftest`，同一 `pytest` 程序先載入 `qa/` 會搶先佔用 `sys.modules["conftest"]`，故 `tests/modules/aml_cft` 與 `qa/` 分開執行以確保各自載入所屬 `conftest.py`。

## 驗收對應表（§0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 模組註冊使用既有 FilingProviderPort 與申報命令路徑 | [plugin.py](../../../apps/api/src/modules/aml_cft/plugin.py) `register`、`synthetic_filing_for`、[ports.py](../../../apps/api/src/modules/aml_cft/ports.py) `FilingProviderPort`、[service.py](../../../apps/api/src/modules/aml_cft/service.py) `AmlCftService.command_aml_filing` | 舊版 `215caafc` 執行探針 P：`service.filing_provider` 與 `world.filing_provider` 皆為 `None`，核決後提交拋 `DependencyUnavailableError`（`503 dependency_unavailable`）→ `76b0d69b` 由 `PlatformRuntime.bootstrap` 原生組裝後在 `development` 與 `test` 均注入 `SyntheticFilingProvider`，`draft`→自核 `403 maker_checker_violation`→異人 `approve`→`submit` 得 `200 accepted`，審計與 `aml.case_changed` v1 schema 逐筆相符且無受限外洩 | `C`（exit 0，19 passed, 0 failed, 0 skipped）於 `76b0d69b`；`test_native_registration_injects_synthetic_filing_and_runs_command_lifecycle[development/test]`；`F`（exit 0，33 passed, 0 failed, 0 skipped） | 未發布正式 S17.3 `ROUTES`（`create_app` 回 `404`）；無真實外部通路實作 |
| 合成 adapter 僅供允許的開發及測試環境使用 | [synthetic_filing.py](../../../apps/api/src/modules/aml_cft/synthetic_filing.py) `ALLOWED_ENVIRONMENTS`、`SyntheticFilingProvider.__init__`、`synthetic_filing_for`、[plugin.py](../../../apps/api/src/modules/aml_cft/plugin.py) `register` | 舊版無模組層 `SyntheticFilingProvider` → `76b0d69b` 對 `production`/`staging`/`local`/空白/大寫/`None` 拋 `RuntimeError`；`PlatformConfig(environment="production", synthetic_providers=True)` 拋 `SYNTHETIC_PROVIDER_FORBIDDEN`；`production` + `synthetic_providers=False` 報 M04 `broken`（`MODULE_REGISTRATION_FAILED`）；非 `True` 字串旗標回傳 `None`；`development`/`test` + `synthetic_providers=False` 不注入且提交回 `503 dependency_unavailable`（`filing_provider: 1`）；`is_fake=False` 非真實授權通道在 `test` 被 `AmlCftService` 拒絕 | `C`（exit 0，19 passed, 0 failed, 0 skipped）於 `76b0d69b`；`test_synthetic_filing_rejects_disallowed_environments`、`test_environment_guards_disabled_mode_and_unpublished_routes` | 僅以合成環境配置與記憶體 `PlatformRuntime` 驗證；正式部署環境密鑰與 KMS/HSM 未測 |
| 同租戶原提交查詢可恢復遺失回應且不重複提交 | [synthetic_filing.py](../../../apps/api/src/modules/aml_cft/synthetic_filing.py) `submit`、`lookup`、`receipt_for`、[filing.py](../../../apps/api/src/modules/aml_cft/filing.py) `contact_provider`、[service.py](../../../apps/api/src/modules/aml_cft/service.py) `command_aml_filing` | 舊版未註冊通路無法送出 → `76b0d69b` 以 `failure_mode="lost_response"` 得 `202 pending`（1 次提交、0 次查原），接續 `lookup_unknown` 與 `unavailable` 原鍵重播維持 `202`、改鍵 `409 filing_locked`、異文 `409 idempotency_conflict`，清除故障原鍵重播查原 1 次恢復 `200 accepted`，再重播直接回讀（總計仍 1 提交、3 查原、1 回執）；受理前 `unavailable` 重播只查原不重送；補正鏈與重複 `receipt_id` 拒 `409 duplicate_filing_receipt` | `C`（exit 0，19 passed, 0 failed, 0 skipped）於 `76b0d69b`；`test_lost_response_unknown_lookup_and_same_key_replay_recovery`、`test_outage_before_provider_acceptance_never_resubmits`、`test_correction_chain_and_duplicate_receipt_guard_with_native_adapter` | 僅程序內記憶體 `InMemoryRepository` 與 `SyntheticFilingProvider`；PostgreSQL 持久化表、交易鎖與跨程序重啟恢復待驗 |
| 跨租戶及矛盾回執不得取得或套用其他申報結果 | [synthetic_filing.py](../../../apps/api/src/modules/aml_cft/synthetic_filing.py) `submit`、`lookup`、[service.py](../../../apps/api/src/modules/aml_cft/service.py) `_stored_case`、[filing.py](../../../apps/api/src/modules/aml_cft/filing.py) `contact_provider` | 舊版無註冊合成通路跨租戶組裝案例 → `76b0d69b` 同一個原生註冊服務與 adapter 同時存在兩租戶待查件：跨租戶 `get_aml_filing` 與沿用同 `idempotency_key` 提交皆 `404 resource_not_found`（0 提交、0 查原、僅中性拒絕稽核）；跨租戶 `lookup` 皆 `None`；6 種矛盾回執（異租戶/異通路/異提交識別/異核准摘要/空白收件識別/未知結果）皆維持 `202 pending`、0 回執落盤；adapter 直接輸入衝突或無效摘要拋 `ValueError` | `C`（exit 0，19 passed, 0 failed, 0 skipped）於 `76b0d69b`；`test_cross_tenant_isolation_and_direct_adapter_guards`、`test_contradictory_or_cross_tenant_receipt_never_settles_case` | 僅合成多租戶 `ActorContext`；真實 IdP JWT 與 PostgreSQL RLS 隔離未驗 |
| 正式模組組裝測試覆蓋未知結果與恢復及既有環境拒絕行為 | [test_ux5_filing_composition.py](test_ux5_filing_composition.py) | 舊版缺原生組裝測試 → `76b0d69b` 覆蓋原生 `PlatformRuntime.bootstrap`、`plugin.register`、未知/失聯恢復、同鍵重播、補正、跨租戶、矛盾回執、環境拒絕、`synthetic_providers=False` `503` 及未發布 `/filing` 路由 `404`；並回歸 `tests/modules/aml_cft` 全套與 `qa/test_ux_v4_aml.py`、`qa/test_platform_runtime.py` | `C`（19 passed, 0 skipped）、`F`（33 passed, 0 skipped）、`A`（114 passed, 0 skipped）、`Q`（15 passed, 0 skipped），全部 exit 0 | 另有 `tests/modules/aml_cft/ux5-*.test.mjs` 前端/JSDOM 測試未在本輪重跑（本卡未改前端與 `http.py`） |
| 同候選完成獨立審查與 CI 並保留正式接線及外部驗收缺項 | 本紀錄與 `UX5-AML-DEV-6` `handoff` / PR checks | 待以同一最終 `CANDIDATE_SHA` 提交 `Codex` 獨立審查與 GitHub PR CI；本文件與工作範圍明確保留正式路由、契約與外部驗收缺項 | 靜態驗證 `V` 於最終文件補齊後重跑（exit 0）；同候選測試重跑於 commit 前完成 | `Codex` 審查、`dev` PR CI、合併 SHA 及 `UX5-AML` 母卡外部驗收皆尚未完成（不預填通過） |

## 留給原卡 UX5-AML 及 steward 的未完成項

- 正式 HTTP 路由發布（`apps/api/src/modules/aml_cft/http.py` `ROUTES`）、OpenAPI／operation-catalog／schema-index／RBAC matrix 同步生成與契約一致性（目前 `/api/v1/aml/cases/{aml_case_id}/filing` 在正式 app 仍回 `404`）。
- 角色／申報資格與逐次授權政策、可信證據儲存（含正式摘要檢核）與 `BIZ-AML-01` 政策核定。
- PostgreSQL 申報持久化 schema、正式 repository、跨程序重啟恢復與資料庫 RLS／鎖定驗證。
- 真實外部申報 provider adapter、雙向驗簽／傳輸保護、人工收件證明與外部申報實際結果驗收。
- `S17.3` 前端工作台接線、1440×900 繁中畫面與 Windows 實機瀏覽器驗收；VM 未啟動任何 dev server、Playwright 或 Docker Compose。
- 本 PR 不結束 `UX5-AML` 或 `#4`，母卡原交付、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍維持原流程。
