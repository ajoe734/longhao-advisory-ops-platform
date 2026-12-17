# UX5-COMPLIANCE-DEV-4 法遵命令依原鍵與原始命令指紋唯讀查核收據

原作者 `Antigravity2`，接手修正與交付 `Codex`，指定獨立審查 `Antigravity`。本卡提供 **UX5-COMPLIANCE**（UC-18-A、UC-18-B、UC-18-C、S18.1–S18.3）的記憶體收據唯讀查核，接回既有 [UX5-COMPLIANCE-DEV 查原證據](ux5-command-recovery.md) 與 [契約提案](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md)。原卡及其候選均未變動。PostgreSQL 持久化、新 HTTP 路由、共用 schema／RBAC、整頁恢復接線、瀏覽器與完整 UC-18 驗收留待後續。

## 版本與修改位置

- 隔離工作樹與分支：`antigravity2/ux5-compliance-dev-4`，以 `origin/dev` 為基準同步至 `974b5d0a9ef14f78a93cbdb5c241ab75e040931c`（涵蓋任務規格參考點 `b065469877cd265e05d8e8b2d3a4f18190ab9e37` 至合併提交 `974b5d0a9ef14f78a93cbdb5c241ab75e040931c`）。
- 紅燈重現提交：`5101e3d83dd3a92286efb5332c95c3dedf115d3e`（僅加入重現測試，於未改版 `store.py` / `service.py` 執行 `test_ux5_command_receipts.py` 回傳 exit 1：`AssertionError: InMemoryAtomicStore lacks read-only receipt() lookup`）。
- 產品碼與專項測試錨點提交：`ce4af4adb4ca8546ad2ed15144393033270c5ab9`（實作完成後首次全套通過：專項 8 passed、合集 40 passed）。
- 原分支末筆 `dbd692dbe1c29fb1e84d726744988b34165ca91b` 已普通推送及回讀。指定的 `codex/ux5-compliance-dev-4` 自 `dev` 的 `1a76a03465e084ac821163e8a2211bd7ff3fa3ee` 接手，以 `04ecffa8ef7bae95d637aa0c606003da834dd188` 合併原四筆提交，五個任務檔案與原分支當時完全相同。
- 依任務派工紀錄與提交訊息中的 `LLM-Agent` 核對實作者。共用 Git 作者顯示名稱為 `Claude2`。原生派工資格檢查允許指定審查者，接手時三方帳號指紋相異，未保存指紋值。實際獨審及 CI 結果依最終 PR head 與同一代 `CANDIDATE_SHA` 回執核對。
- 修改與新增檔案（嚴格限於 `write_scopes` 五檔）：
  - [store.py](../../../apps/api/src/longhao_platform/store.py)：抽出共用 `command_fingerprint(command)` 並沿用既有 `_receipts` 與 `_lock` 新增唯讀 `InMemoryAtomicStore.receipt(command, principal, *, aggregate_predicate=...)`，不設第二份收據帳本、不改變 `execute()` 重播契約、不觸發寫入或 handler。
  - [service.py](../../../apps/api/src/modules/compliance/service.py)：`ComplianceService.__init__(..., register_handlers=True)` 支援唯讀掛載、`ComplianceService._current_principal` 與 `ComplianceService.lookup_command_receipt(...)` 先驗證目前角色（含 `runtime.people.access_principal` 當下 HR 狀態）、`actor_type == "human"`、本人、租戶與物件讀取／操作資格，再依 `CREATE`、`REVISE`、`SUBMIT`、`DECIDE`、`USE`、`PROPOSE`、`POLICY_DECIDE` 核對原鍵、`expected_version` 與 `command_fingerprint`；缺證或失敗保持 `{"kind": "unknown"}`，回傳深複本且將 `allowed_actions` 強制清為 `[]`。
  - [test_ux5_command_receipts.py](test_ux5_command_receipts.py)：覆蓋七項命令、失聯、查無、錯物件／錯操作／錯版／異文、跨人／跨租戶／撤權（含即時 HR 離職）、深複本與 `allowed_actions` 隔離、並行讀寫及零增量快照比對。
  - [command-receipt-contract.md](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md)：記錄 `aggregate_id`／`expected_version` 對應、HTTP 路由提案、PG `core.idempotency_record` 擴充建議與 S18.1–S18.3 接回位置。

## 接手時的缺證重現與修正（§0.7）

以下由 Codex 在交審前重現，無前輪獨審退修。命令以文末專項測試加上表內的 `-k` 篩選。只有測試移除合成資料中的證據，查核前後比對完整快照。

| 情境 | 依據與修正範圍 | 重現與修正結果 | 檢查與限制 |
| --- | --- | --- | --- |
| 已核准素材缺建立者、版次摘要或收據事件 ID | `_decide` 和 `_policy_decide` 依版次與建立者做獨立覆核。查核用 `matches_object` 驗當前物件及歷史結果，並確認單一事件 ID。平台共用 `execute` 保留原輸入檢查與重播。 | `3339cf2118a9cdc13cc1ca60c1e4168c11f11231` 逐項移除仍得到三次 `accepted`，`-k missing_decision_evidence` 退出 1。修正 `1ff727a9fff99e7368331c11415ced63532540a8` 三者均為 `unknown`，還原後可查得。 | `-k 'missing_decision_evidence or all_seven'` 2 通過，退出 0。使用正式命令建檔，未驗持久儲存。 |
| 省略任一查核欄位，或停用者呼叫底層查核 | `lookup_command_receipt` 對缺欄維持未知，`InMemoryAtomicStore.receipt` 在物件判斷前拒絕停用者。 | `7c6ed692ab1db35f534379b71d1c1346f7b3c379` 缺欄拋出 TypeError，停用者進入物件判斷，2 失敗，退出 1。修正 `cd884c7cc558cc7eb2e8f50c868a717480b5c3af` 2 通過，退出 0。 | 前後皆用 `-k 'reproduces_read_only_gap or store_receipt_uses'`。目前角色由服務層驗證，尚無外部查核路由。 |

## 原交付驗收條目對照（§0.7）

| 驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 使用正式法遵命令建立收據後可按本人及租戶與完整原命令指紋唯讀查核 | `store.py::command_fingerprint`、`InMemoryAtomicStore.receipt`；`service.py::ComplianceService.lookup_command_receipt` | `5101e3d` 無 `store.receipt` 失敗（exit 1）→ 修正版經正式 HTTP 路線執行 `CREATE`、`REVISE`、`SUBMIT`、`DECIDE`（return/approve/withdraw）、`USE`、`PROPOSE`、`POLICY_DECIDE` 皆可查核為 `accepted` 且指紋一致 | `pytest ... test_ux5_command_receipts.py` 8 passed, 0 failed, exit 0；含 `test_all_seven_compliance_commands_verified_read_only_with_zero_writes` | 僅驗證記憶體 `_receipts` 與 `canonical_command_json` 指紋；未保留原始 HTTP request bytes，亦未實作新 HTTP 端點或 PG 查詢 |
| 錯物件或錯操作或錯版本或異文不得取得成功收據 | `store.py::_lookup_receipt_locked`；`service.py::lookup_command_receipt` | 舊版無法單獨查原（僅能從聚合現狀推測）→ 修正版對錯 `aggregate_id`、錯 `operation`、錯 `expected_version`（含公開制度 ETag、bool、負數）、異文、float、非 JSON 一律回傳 `{"kind": "unknown"}` | 同上 `test_wrong_object_operation_version_or_payload_returns_unknown_without_writes` 通過（exit 0） | JSON 鍵順序因採 canonical JSON 指紋視為等價（已實測並註明 `fingerprint_basis: "canonical_command_json"`）；未主張 HTTP 空白／鍵序原位元組核對 |
| 跨租戶與跨操作者及撤權均不得洩漏原結果 | `service.py::_current_principal`、`lookup_command_receipt`、`can_read_object`；`store.py::_receipts` key | 舊版無查原入口 → 修正版對 `None`（401）、`actor_type="service"`（403）、停用／降階／`internal_auditor`／錯角色（403）、即時 HR 離職（403，含過期舊 `Principal`）、同角色跨操作者及跨租戶（`unknown`）全部隔離 | 同上 `test_cross_actor_cross_tenant_and_role_revocation_deny_without_writes` 通過（exit 0） | 使用 `TestAuthenticator` 與 `PlatformRuntime.bootstrap` 內建 `SQLitePeopleRepository`；真實 IdP／外部 session 另驗 |
| 查無或缺證保持未知且不觸發命令執行 | `service.py::lookup_command_receipt`；`store.py::receipt` | 舊版若重送 `execute()` 會寫入收據／稽核／outbox → 修正版對未提交鍵、409/412 失敗鍵、缺欄／無效格式鍵維持 `unknown` 且 spy 確認 `store.execute` 零呼叫 | 同上 `test_failed_commands_remain_unknown_and_never_execute` 通過（exit 0） | 記憶體單元 spy 驗證未呼叫 `store.execute`；HTTP route 層級尚未新增查原端點 |
| 查核前後業務狀態與原收據及稽核與outbox增量均為零 | `store.py::receipt`（只取 `_lock` 讀取並深拷貝）；`service.py::lookup_command_receipt`（拒絕不寫 `record_denial`） | 舊版依賴 POST 重送有寫入風險 → 修正版以 `_snapshot` 比對 `_aggregates`、`_receipts`、`_audits`、`_outbox`、`_inbox` 全體快照在正負向、撤權與並行讀取前後均零增量 | `test_ux5_command_receipts.py` 全 8 例含 `_assert_zero_delta` 及 `test_concurrent_receipt_reads_and_write_atomicity` 通過（exit 0） | 未含 PostgreSQL RLS / DB 連線或跨程序記憶體測試 |
| 回傳資料無可變參照且歷史結果不得授予目前操作權限 | `store.py::_lookup_receipt_locked`（`copy.deepcopy`）；`service.py::lookup_command_receipt`（`allowed_actions = []`） | 舊版無隔離輸出 → 修正版竄改回傳巢狀欄位與 `store.receipt()` 回傳均不影響底層資料與後續 canonical replay；歷史核准與撤回前收據的 `allowed_actions` 皆為 `[]` | `test_deep_copy_immutability_and_allowed_actions_isolation`、`test_store_receipt_uses_existing_ledger_and_fails_closed_on_corruption` 通過（exit 0） | 畫面 `apps/admin` 接線待依提案實作，本卡未改前端 |
| 同候選完成回歸與獨立審查及完整 CI | 本分支候選提交與 PR | 原版重跑結果見下表，修正後新增第 9 例。最終 SHA、完整命令結果見 PR 與 handoff。 | 由 Antigravity 獨審，GitHub bus 記錄同版 CI 和合併證據。 | 交審時不得推定核准、合併或母卡驗收。 |

## 原分支接手重跑與候選檢查命令

接手工作區使用 `git archive` 分別取出原紅燈及 `dbd692d`，在各自根目錄執行。表內的 `.venv/bin/python` 指共用的 `"$ORCH_STATUS_ROOT/.venv/bin/python"`（Python 3.12.3、pytest 9.2.0）。原版結果如下。最終候選在指定工作樹重跑專項、合集、契約和 `git diff --check origin/dev...HEAD`，並對 `git rev-list origin/dev..HEAD` 每筆執行 `git show --format= --check`。

| 步驟 | 命令 | 結果 |
| --- | --- | --- |
| 紅燈重現（`5101e3d`） | `PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -p no:cacheprovider tests/modules/compliance/test_ux5_command_receipts.py --tb=short` | 0 passed, 1 failed, exit 1 |
| 專項測試 | `PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -p no:cacheprovider tests/modules/compliance/test_ux5_command_receipts.py --tb=short` | 8 passed, 0 failed, 0 skipped, exit 0 |
| 合規與平台交易回歸 | `PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -p no:cacheprovider tests/modules/compliance/ qa/test_ux_v4_compliance.py qa/test_platform_runtime.py qa/test_cross_module_runtime.py --tb=short` | 40 passed, 0 failed, 0 skipped, exit 0 |
| 契約驗證 | `.venv/bin/python scripts/validate_contracts.py` | 14 modules, 240 operations, 407 schemas, 64 events, pos 447 / neg 475, exit 0 |
| 空白與格式檢查 | `git diff --check 974b5d0a9ef14f78a93cbdb5c241ab75e040931c HEAD` | 無錯誤，exit 0 |

兩組 pytest 均附帶既有 FastAPI OpenTelemetry / Starlette TestClient `httpx` 棄用警告。未執行 `pnpm dev`、`playwright`、`docker compose`、PostgreSQL 或瀏覽器實測。

## PR #214 的接手驗證與基準同步

在 `3525a9231bede6ae908d4823f584f2468d3603da` 重跑上表專項 9 通過，合規與平台合集 41 通過（含專項），均為 0 失敗、0 跳過、退出 0。契約計數與上表相同。`python scripts/validate_docs.py`、`python scripts/check_public_repository.py`、`git diff --check origin/dev...HEAD` 與對 10 筆提交逐筆執行的 `git show --format= --check` 均退出 0。

| 情境 | 版本、來源與實測 | 修正邊界與再驗 |
| --- | --- | --- |
| [首次 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50063963240) 的 UX5 Node 測試載入會員投組 App 失敗 | 契約文件與資料庫工作通過。UX5 的 1005 例中 958 通過，47 例因 ESM 無法 `require("react")` 失敗。基準 `1a76a03` 與 `3525a92` 分別執行 `node --test --test-reporter=tap tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs` 都是 38 通過、47 失敗、0 跳過、退出 1。 | 由 [PR #215](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/215) 統一修正 `rolldownOptions.external`。在本分支以 `git merge origin/dev` 納入 `1655fc684ba181d263b225b89002ddeeb2c1ed8e`，合併提交 `946c5d4221a325b1016e58814d81c112697e32dc` 同命令 85 通過、0 跳過、退出 0。 |

同步未改法遵實作及案例。以 [PR #214](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/214) 及 handoff 的最終 SHA 查閱同步後本機重跑、完整 CI 與獨審紀錄。合併後的母卡驗收另計。
