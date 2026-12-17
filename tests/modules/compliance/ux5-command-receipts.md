# UX5-COMPLIANCE-DEV-4 法遵命令依原鍵與原始命令指紋唯讀查核收據

Owner `Antigravity2`，指定獨立審查 `Antigravity`。本交付為 **UX5-COMPLIANCE**（UC-18-A、UC-18-B、UC-18-C、S18.1–S18.3）之可獨立驗證後端核心實作，接回既有 [UX5-COMPLIANCE-DEV 查原證據](ux5-command-recovery.md) 與 [契約提案](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md)。**原卡 `UX5-COMPLIANCE` 及其既有候選均未變動；本卡僅實作並驗證記憶體收據唯讀查核，PostgreSQL 持久化、新 HTTP 路由、共用 schema／RBAC、整頁恢復接線、瀏覽器與完整 UC-18 驗收仍保留於原卡與後續接線。**

## 版本與修改位置

- 隔離工作樹與分支：`antigravity2/ux5-compliance-dev-4`，以 `origin/dev` 為基準同步至 `974b5d0a9ef14f78a93cbdb5c241ab75e040931c`（涵蓋任務規格參考點 `b065469877cd265e05d8e8b2d3a4f18190ab9e37` 至合併提交 `974b5d0a9ef14f78a93cbdb5c241ab75e040931c`）。
- 紅燈重現提交：`5101e3d83dd3a92286efb5332c95c3dedf115d3e`（僅加入重現測試，於未改版 `store.py` / `service.py` 執行 `test_ux5_command_receipts.py` 回傳 exit 1：`AssertionError: InMemoryAtomicStore lacks read-only receipt() lookup`）。
- 產品碼與專項測試錨點提交：`ce4af4adb4ca8546ad2ed15144393033270c5ab9`（實作完成後首次全套通過：專項 8 passed、合集 40 passed）。
- 最終候選 SHA：以本分支 PR head 與 `ai-status.sh handoff` 之 `CANDIDATE_SHA` 為準；交審前已於最終 `HEAD` 重跑全部驗證。
- 修改與新增檔案（嚴格限於 `write_scopes` 五檔）：
  - [store.py](../../../apps/api/src/longhao_platform/store.py)：抽出共用 `command_fingerprint(command)` 並沿用既有 `_receipts` 與 `_lock` 新增唯讀 `InMemoryAtomicStore.receipt(command, principal, *, aggregate_predicate=...)`，不設第二份收據帳本、不改變 `execute()` 重播契約、不觸發寫入或 handler。
  - [service.py](../../../apps/api/src/modules/compliance/service.py)：`ComplianceService.__init__(..., register_handlers=True)` 支援唯讀掛載、`ComplianceService._current_principal` 與 `ComplianceService.lookup_command_receipt(...)` 先驗證目前角色（含 `runtime.people.access_principal` 當下 HR 狀態）、`actor_type == "human"`、本人、租戶與物件讀取／操作資格，再依 `CREATE`、`REVISE`、`SUBMIT`、`DECIDE`、`USE`、`PROPOSE`、`POLICY_DECIDE` 核對原鍵、`expected_version` 與 `command_fingerprint`；缺證或失敗保持 `{"kind": "unknown"}`，回傳深複本且將 `allowed_actions` 強制清為 `[]`。
  - [test_ux5_command_receipts.py](test_ux5_command_receipts.py)：覆蓋七項命令、失聯、查無、錯物件／錯操作／錯版／異文、跨人／跨租戶／撤權（含即時 HR 離職）、深複本與 `allowed_actions` 隔離、並行讀寫及零增量快照比對。
  - [command-receipt-contract.md](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md)：記錄 `aggregate_id`／`expected_version` 對應、HTTP 路由提案、PG `core.idempotency_record` 擴充建議與 S18.1–S18.3 接回位置。

## 驗收條目對照（§0.7）

| 驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 使用正式法遵命令建立收據後可按本人及租戶與完整原命令指紋唯讀查核 | `store.py::command_fingerprint`、`InMemoryAtomicStore.receipt`；`service.py::ComplianceService.lookup_command_receipt` | `5101e3d` 無 `store.receipt` 失敗（exit 1）→ 修正版經正式 HTTP 路線執行 `CREATE`、`REVISE`、`SUBMIT`、`DECIDE`（return/approve/withdraw）、`USE`、`PROPOSE`、`POLICY_DECIDE` 皆可查核為 `accepted` 且指紋一致 | `pytest ... test_ux5_command_receipts.py` 8 passed, 0 failed, exit 0；含 `test_all_seven_compliance_commands_verified_read_only_with_zero_writes` | 僅驗證記憶體 `_receipts` 與 `canonical_command_json` 指紋；未保留原始 HTTP request bytes，亦未實作新 HTTP 端點或 PG 查詢 |
| 錯物件或錯操作或錯版本或異文不得取得成功收據 | `store.py::_lookup_receipt_locked`；`service.py::lookup_command_receipt` | 舊版無法單獨查原（僅能從聚合現狀推測）→ 修正版對錯 `aggregate_id`、錯 `operation`、錯 `expected_version`（含公開制度 ETag、bool、負數）、異文、float、非 JSON 一律回傳 `{"kind": "unknown"}` | 同上 `test_wrong_object_operation_version_or_payload_returns_unknown_without_writes` 通過（exit 0） | JSON 鍵順序因採 canonical JSON 指紋視為等價（已實測並註明 `fingerprint_basis: "canonical_command_json"`）；未主張 HTTP 空白／鍵序原位元組核對 |
| 跨租戶與跨操作者及撤權均不得洩漏原結果 | `service.py::_current_principal`、`lookup_command_receipt`、`can_read_object`；`store.py::_receipts` key | 舊版無查原入口 → 修正版對 `None`（401）、`actor_type="service"`（403）、停用／降階／`internal_auditor`／錯角色（403）、即時 HR 離職（403，含過期舊 `Principal`）、同角色跨操作者及跨租戶（`unknown`）全部隔離 | 同上 `test_cross_actor_cross_tenant_and_role_revocation_deny_without_writes` 通過（exit 0） | 使用 `TestAuthenticator` 與 `PlatformRuntime.bootstrap` 內建 `SQLitePeopleRepository`；真實 IdP／外部 session 另驗 |
| 查無或缺證保持未知且不觸發命令執行 | `service.py::lookup_command_receipt`；`store.py::receipt` | 舊版若重送 `execute()` 會寫入收據／稽核／outbox → 修正版對未提交鍵、409/412 失敗鍵、缺欄／無效格式鍵維持 `unknown` 且 spy 確認 `store.execute` 零呼叫 | 同上 `test_failed_commands_remain_unknown_and_never_execute` 通過（exit 0） | 記憶體單元 spy 驗證未呼叫 `store.execute`；HTTP route 層級尚未新增查原端點 |
| 查核前後業務狀態與原收據及稽核與outbox增量均為零 | `store.py::receipt`（只取 `_lock` 讀取並深拷貝）；`service.py::lookup_command_receipt`（拒絕不寫 `record_denial`） | 舊版依賴 POST 重送有寫入風險 → 修正版以 `_snapshot` 比對 `_aggregates`、`_receipts`、`_audits`、`_outbox`、`_inbox` 全體快照在正負向、撤權與並行讀取前後均零增量 | `test_ux5_command_receipts.py` 全 8 例含 `_assert_zero_delta` 及 `test_concurrent_receipt_reads_and_write_atomicity` 通過（exit 0） | 未含 PostgreSQL RLS / DB 連線或跨程序記憶體測試 |
| 回傳資料無可變參照且歷史結果不得授予目前操作權限 | `store.py::_lookup_receipt_locked`（`copy.deepcopy`）；`service.py::lookup_command_receipt`（`allowed_actions = []`） | 舊版無隔離輸出 → 修正版竄改回傳巢狀欄位與 `store.receipt()` 回傳均不影響底層資料與後續 canonical replay；歷史核准與撤回前收據的 `allowed_actions` 皆為 `[]` | `test_deep_copy_immutability_and_allowed_actions_isolation`、`test_store_receipt_uses_existing_ledger_and_fails_closed_on_corruption` 通過（exit 0） | 畫面 `apps/admin` 接線待依提案實作，本卡未改前端 |
| 同候選完成回歸與獨立審查及完整CI | 本分支候選提交與 PR | `ce4af4a` 與最終 `HEAD` 完成本機專項、合規回歸、平台交易測試、契約檢查與 diff 檢查；待 `Antigravity` 依原生資格獨立審查及 hosted CI 執行 | 見下表本機命令結果；hosted CI 與 PR merge 由 GitHub bus 於 handoff 後記錄 | 若審查工具遇 quota 拒絕依規範停止該池重試；PG、瀏覽器與完整 UC-18 驗收保留 |

## 本機命令與結果

於 worktree 根目錄使用 `.venv/bin/python`（Python 3.12.3、pytest 9.2.0）執行，最終候選 `HEAD` 全數重跑驗證：

| 步驟 | 命令 | 結果 |
| --- | --- | --- |
| 紅燈重現（`5101e3d`） | `PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -p no:cacheprovider tests/modules/compliance/test_ux5_command_receipts.py --tb=short` | 0 passed, 1 failed, exit 1 |
| 專項測試 | `PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -p no:cacheprovider tests/modules/compliance/test_ux5_command_receipts.py --tb=short` | 8 passed, 0 failed, 0 skipped, exit 0 |
| 合規與平台交易回歸 | `PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -p no:cacheprovider tests/modules/compliance/ qa/test_ux_v4_compliance.py qa/test_platform_runtime.py qa/test_cross_module_runtime.py --tb=short` | 40 passed, 0 failed, 0 skipped, exit 0 |
| 契約驗證 | `.venv/bin/python scripts/validate_contracts.py` | 14 modules, 240 operations, 407 schemas, 64 events, pos 447 / neg 475, exit 0 |
| 空白與格式檢查 | `git diff --check 974b5d0a9ef14f78a93cbdb5c241ab75e040931c HEAD` | 無錯誤，exit 0 |

兩組 pytest 均附帶既有 FastAPI OpenTelemetry / Starlette TestClient `httpx` 棄用警告。未執行 `pnpm dev`、`playwright`、`docker compose`、PostgreSQL 或瀏覽器實測。
