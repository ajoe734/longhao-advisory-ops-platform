# UX5-COMPLIANCE-DEV-4 法遵命令依原鍵與原始命令指紋唯讀查核收據

原作者 `Antigravity2`，接手修正與交付 `Codex`，本輪指定獨立審查 `Codex2`。本卡提供 **UX5-COMPLIANCE**（UC-18-A、UC-18-B、UC-18-C、S18.1–S18.3）的記憶體收據唯讀查核，接回既有 [UX5-COMPLIANCE-DEV 查原證據](ux5-command-recovery.md) 與 [契約提案](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md)。原卡及其候選均未變動。PostgreSQL 持久化、新 HTTP 路由、共用 schema／RBAC、整頁恢復接線、瀏覽器與完整 UC-18 驗收留待後續。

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
| 同候選完成回歸與獨立審查及完整 CI | 本分支候選提交與 PR | 原版重跑結果見下表，歷次退修與回歸見文末。最終 SHA、完整命令結果見 PR 與 handoff。 | 由 Codex2 獨審，GitHub bus 記錄同版 CI 和合併證據。 | 交審時不得推定核准、合併或母卡驗收。 |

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

## Codex2 第一次退修的新增版次驗證（§0.7）

Codex2 於 2026-12-19 22:32 UTC 退回 [PR #214](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/214) 的 `b6d084d853f8a9286384c37192d7e0f60b05ef8d`（基準 `1655fc684ba181d263b225b89002ddeeb2c1ed8e`，generation `040afa3604354e90af7d53a43344415f`）。當時九例通過，但 [契約 §2 步驟 4](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md) 要求缺證維持未知。原查核只確認同一人曾建立任一版，其他版次可能掩蓋原版缺證。

本輪分支 `codex/ux5-compliance-dev-4` 以 `3925dbdac30e2edabc1ac2efdb67ce21da1d1d7d` 正常合併 `dev` 基準 `5bc6052808ab6ee6e9b8cd279c5efcc885616d31`，納入 CI 在候選 checkout 執行的九項新增 UX5 探測。合併前後以 `git diff --quiet` 核對五個任務檔案，退出 0。這些探測不涵蓋 UC-18 全流程。

下表沿用上方專項命令，另加表中篩選參數。重現以 `git archive` 取出舊版或直接執行只增測試的提交。透過 `_commit_http`、正式 `http.py::mutate`、`CommandBus.execute` 與法遵 handler 建檔。只有附件、身分採合成來源。逐次暫改一份或兩份已提交的記憶體資料，查核前後比對聚合、收據、稽核、outbox、inbox 完整快照，還原後重查原鍵。

| 觸發情境 | 依據與修改位置 | 重現與修正結果 | 命令與限制 |
| --- | --- | --- | --- |
| Codex2 指出 CREATE 第 1 版、REVISE 第 2 版及 PROPOSE 指定文件第 1 版缺摘要或建立者 | `service.py::lookup_command_receipt` 先查當下資格，`_matches_appended_revision` 由歷史回應最後一版定位。比對當前同版的版號、本人、原欄位與附件，依 `_revise`、`_propose` 重算摘要。 | `f97c070e1108573563106bfd45f497630c802acf` 僅新增測試，產品碼同退修候選。3 組失敗，退出 1。歷史或當前共六處移除摘要、當前素材兩版與歷史修訂版共三處移除建立者，都誤回 `accepted`。`1b9c1dca29956aa8e688e0ea245986444b773abe` 3 組通過，退出 0。 | `-k appended_revision -vv`。包含錯版、缺列、兩邊摘要同錯、重複制度文件、提案退回後第 2 版及後續改版仍可查原版。比對鎖內取得的深複本，未改平台重播。 |
| 作者補查 CREATE、REVISE 的素材內文遺失或兩邊同遭替換 | `SyntheticWorld.register_asset` 保存 UTF-8 內容摘要。`_matches_appended_revision` 核對兩邊內文，另與凍結的 `content_evidence.sha256` 比對。 | 測試提交 `ccaf8539589980eeff41f88e603569be83eeed18` 沿用 `1b9c1dca` 產品碼，兩組各有五處誤回成功。`d18f2b59e2750063738d9d052176a02aaf583035` 均回 `unknown`。 | 與下一列合跑 `-k 'appended_revision or missing_decision_evidence' -vv`。查核未連線至供應者。 |
| 作者補查核決目標的版號被改為布林值，或建立者換成其他有效 UUID | `matches_object` 嚴格檢查正整數版號、兩份快照建立者和素材歸屬，保留獨立覆核檢查。 | `ccaf8539` 的當前及歷史四處均誤回成功，合跑 3 失敗、1 通過，退出 1。`d18f2b59` 四處皆未知，合跑 4 通過，退出 0。 | 同上。以核准素材測缺證，另以七種正式命令驗證合法查詢、後續撤回與重播。 |

在產品與測試提交 `d18f2b59e2750063738d9d052176a02aaf583035` 執行下列檢查。後續補入本記錄及契約說明。交審以 handoff 的完整 SHA、PR head 及同版檢查結果為準。

| 範圍 | 實際命令 | 結果 |
| --- | --- | --- |
| 收據專項 | 上表專項測試原命令 | 12 通過，0 失敗，0 跳過，退出 0 |
| 法遵與平台命令交易 | 上表合規與平台交易回歸命令加 `--durations=5` | 44 通過（含專項 12 例），0 失敗，0 跳過，退出 0。兩組 pytest 均有上述兩項棄用警告。 |
| 既有法遵畫面 | `npm run build --prefix apps/admin` 及 `node --test --test-concurrency=2 --test-reporter=tap tests/modules/compliance/*.test.mjs` | Node 22.23.5 建置成功，主 JS 超過 500 kB 警告。31 通過，0 失敗，0 跳過，均退出 0。JSDOM 模擬 HTTP，未測新端點或瀏覽器。 |
| 相容性 | 以共用 Python 依次執行 `scripts/validate_contracts.py`、`scripts/validate_docs.py`、`scripts/check_public_repository.py`，再執行上方 Git 檢查 | 全部退出 0。契約 240 個操作、407 個 schema、64 個事件。未改 API、RBAC、事件或 migration。 |

前一代 CI 及開發中提交的結果僅供追溯。本輪需由 Codex2 對新候選獨審，GitHub bus 另記同候選 CI 和合併。PG 收據、整頁恢復與母卡 UC-18 的外部驗收仍待接回。

## Codex2 第二次退修的執行證據（§0.7）

Codex2 於 2026-12-19 23:36 UTC 退回 [PR #214](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/214) 的 `b2094ed1b0845c4d91e02c5f408f3bbb8be42f7c`（generation `4168fbdf3e7f482fa9ebf1bcf73fdbf5`）。前輪新增版次三種命令已通過獨審回歸。本次另四種命令只核對目標版本、摘要及建立者，請求指紋未涵蓋執行結果。分支 `codex/ux5-compliance-dev-4` 與 `dev` 的共同基準仍為 `5bc6052808ab6ee6e9b8cd279c5efcc885616d31`。

### 最小重現與修正邊界

沿用 [專項](test_ux5_command_receipts.py) 的 `committed_commands`，以正式 HTTP 寫入和 `_commit_http` 建立七種命令。取 `DECIDE`、`expected_version=6` 的原核准，只將歷史回應 `versions[2].decisions[0].decision` 改為 `return`，以原人、原鍵、原本文查核。舊版會回 `accepted` 並帶出相反決定。單改當前聚合同樣誤受理。預期兩者都只回 `{"kind":"unknown"}`。

[法遵服務](../../../apps/api/src/modules/compliance/service.py) 的 `lookup_command_receipt` 仍先查當下角色、租戶、物件及獨立核決資格。`InMemoryAtomicStore.receipt` 在同一把鎖內取得當前聚合深複本、核對收據鍵與原命令指紋，再回傳歷史結果深複本。`matches_object` 由歷史回應定位當筆，比對原命令及當前保留的不可變欄位。未改平台鎖、授權、寫入 handler、指紋或重播。附件與登入使用合成來源，查原服務的附件 port 沒有連接供應者。

以下使用上方專項命令加 `-k '<篩選式>' -vv`。新增案例每次查原均由 `_lookup_record` 比對聚合、收據、稽核、outbox、inbox 五份快照，還原測試變動後重查合法收據。

| 觸發情境 | 原始碼依據及修正 | 舊版重現 → 修正版結果 |
| --- | --- | --- |
| Codex2 的 28 個單側缺證或相反結果 | `_submit` 的送審時間與歷史更新時間相同。`_matches_decision` 依 `_decide`、`_policy_decide` 定位該次退回、核准或撤回，核對決定、本人、理由、附件、時間與歷史結果。`_matches_use` 依 `_use` 定位最後追加的使用紀錄，在當前同一位置比對完整資料與唯一使用 ID。 | `273484267df579d0cf69deb8e8a142ac681e0031` 僅改測試，`contradictory_execution or all_seven` 得 1 通過、4 失敗，退出 1。送審 8、素材核決 12、使用 4、制度核決 4 全部誤受理。修正後 28 處均未知，合法七命令仍可查，分組結果見下。 |
| 兩份快照同遭替換，或單側缺少凍結證據 | 比對原命令的操作人、決定、理由、附件 UUID、使用位置與金額。另查 `_matches_asset` 的摘要和標籤、時間、核准附件、來源與模式。 | `346131184b20b6f0ac4d488b468c155369931b22` 只加測試，`bound_to_original_command` 在舊產品碼失敗，退出 1。下列使用紀錄組合重跑時通過。 |
| 多筆使用中，將當前制度引用的第 1 版改成布林值，或兩份快照同時移除必要引用 | `_valid_policy_references` 依 `policy.DOCUMENTS` 核對新服務的四種文件、正整數版號和摘要。每筆保留原引用，無須重查今天有效的制度。 | `bac66f703440d5d2ca8a99a56d8c64eaa309715a` 的 `multiple_uses` 得兩次 `accepted`，1 失敗，退出 1。修正 `497b07999b4f76af62d4381c1d50fd160d19f156` 同命令 1 通過，退出 0。三次使用經契約退回與核准新版後各引用第 1、1、3 版。後續素材改版仍可查原，使用 ID 重複、紀錄換位與布林計數均拒絕，第一筆原鍵重播無增量。 |

- `5c1dde0565289d3ed35f8aa80e48e165866be94a` 執行 `all_seven or (contradictory_execution and not record_compliance_material_use)`，4 通過，退出 0。
- `a525847d56361762be016da4bf7e6128f65d8a6f` 執行 `record_compliance_material_use or bound_to_original_command or all_seven`，3 通過，退出 0。兩次分組均無跳過。

### 交審回歸

產品及測試提交 `497b07999b4f76af62d4381c1d50fd160d19f156`，共用 Python 3.12.3、pytest 9.2.0、Node 22.23.5。下表接續上方「原交付驗收條目對照」，本輪僅補強查原邏輯及證據。

| 驗收範圍 | 命令與結果 | 邊界 |
| --- | --- | --- |
| 七命令、錯物件／操作／版次／本文、跨人跨租戶、撤權、缺證、並行與零寫入、深複本及權限隔離 | 上方「專項測試」命令加 `--durations=5`，18 通過，0 失敗，0 跳過，退出 0 | 含前三種新增版次回歸與本次四種命令。重播測試另走原 POST，查原本身不執行命令。 |
| 法遵與平台、跨模組交易 | 上方「合規與平台交易回歸」命令加 `--durations=5`，50 通過（含專項 18），0 失敗，0 跳過，退出 0 | 兩組均有既有 OpenTelemetry、Starlette TestClient 棄用警告。 |
| 既有畫面失聯、撤回、制度改版與權限狀態 | `npm run build --prefix apps/admin` 及 `node --test --test-concurrency=2 --test-reporter=tap tests/modules/compliance/*.test.mjs`，建置成功，31 通過，0 失敗，0 跳過，均退出 0 | 主 JS 超過 500 kB 警告。JSDOM 與模擬 HTTP，未在 VM 啟動伺服器或瀏覽器。 |
| 契約相容與變更範圍 | 共用 Python 執行 `scripts/validate_contracts.py`、`scripts/validate_docs.py`、`scripts/check_public_repository.py`，以及 `git diff --check origin/dev...HEAD`、24 筆 `git show --format= --check` 均退出 0 | 240 操作、407 schema、64 事件，正例 447、反例 475。未改共用契約、RBAC 或 migration。 |
| 同候選獨審及完整 CI | 文件提交後以 handoff 的完整 SHA 對照 PR head、Codex2 獨審和 GitHub bus 的同代 CI、合併紀錄 | 先前候選或開發中提交的 CI 不計入本次驗收。 |

本卡只驗證記憶體內可相互核對的命令與執行證據。原附件內容、HTTP 原始 bytes、PG 持久收據、新查原路由、整頁恢復、瀏覽器與完整 UC-18 外部驗收均未在此卡驗證。母卡接回位置沿用[契約提案 §4](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md)。

## Codex2 第三次退修的指定版次內容查核（§0.7）

Codex2 於 2026-12-20 00:34 UTC 退回 [PR #214](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/214) 的 `a0c99f48b4c9a399816711e52e182417a6b9777d`（共同基準 `5bc6052808ab6ee6e9b8cd279c5efcc885616d31`，generation `998e998f00524fe3985889424934cddb`）。前兩輪的新增版次、送審、核決與使用紀錄回歸已過。本輪保留這些紀錄與原命令，僅改動命令指向的版次內容。

### 重現與修正邊界

[專項](test_ux5_command_receipts.py) 的 `committed_commands` 用正式 HTTP 路由、`CommandBus.execute`、記憶體交易與原 handler 建立資料，登入及附件採合成來源。取 `DECIDE`、`expected_version=6` 的核准，在 `_receipt_snapshots` 取得的歷史 `versions[2]` 只刪 `content`，保留原鍵、原本文、核准和 `revision_sha256`。`_lookup_record` 原回 `accepted` 並帶出缺少內文的核准。修正後只回 `{"kind":"unknown"}`。每次查核均比較聚合、收據、稽核、outbox、inbox 五份完整快照，還原後再用原鍵查核。

[法遵服務](../../../apps/api/src/modules/compliance/service.py) 的 `lookup_command_receipt.matches_object` 原先比對存下的摘要字串後即檢查執行紀錄。現在與 `_matches_appended_revision` 共用 `_matches_frozen_revision`，由同鎖取得的兩份深複本核對指定版次的凍結欄位及附件，再依 `_revise` 或 `_propose` 重算摘要。只使用該版資料，保留目前身分與物件授權先行、核決獨立性及原有執行紀錄查核。未變更平台 store、寫入 handler、指紋、重播或附件供應者。正式欄位依據為 [OpenAPI](../../../api/openapi.yaml) 的 `ComplianceEvidence`、`ComplianceMaterialVersion`、`CompliancePolicyVersion`。

以下皆使用前述專項命令加 `--disable-warnings` 及表內參數。三個紅燈提交的產品碼與退修候選相同。修正版 `aefdc537a1d968c3081b50c7f0386aa38248acc2` 執行 `-k 'target_revision or multiple_uses or appended_revision or all_seven' --durations=3`，7 通過、0 失敗、0 跳過、13 未選，退出 0。

| 觸發情境 | 重現版本、命令與結果 | 修正與驗證 |
| --- | --- | --- |
| Codex2 的 28 處單側缺失或替換 | `b672aa84681caaf0267f67e0a0a13a6418aa4cd8` 先跑 `-k 'target_revision_content and decide_compliance_material and 6'`，1 失敗。再跑 `-k 'target_revision_content or all_seven' --durations=3`，7 失敗、1 通過，均退出 1。 | `SUBMIT` 2、5，`DECIDE` 3、6、8，`USE` 7 各側移除或替換內文，`POLICY_DECIDE` 1 各側移除文件或替換其雜湊，原均誤受理，現均未知。後續將七組併用一次正式寫入，仍逐筆核對。 |
| 兩側同錯、單側附件身分或標籤改變 | `a5a91a3b14f799148ddbce0c7e2cf384a7e8ed27` 加入兩側與回執案例，再於 `7c251c7da1e953113724c17e50f8b3aacf1446e2` 加入另一版的整份內文和附件。在後者的 `git archive` 副本與前者各跑 `-k 'target_revision or multiple_uses' --durations=3`，皆 3 失敗，退出 1。 | 核對建立時間、素材欄位、UTF-8 內文與附件雜湊、附件 UUID 與標籤。兩邊都換成另一版內文及其相符附件時，重算摘要仍與命令不同。制度逐項換掉提案文字、文件、訓練附件或回執亦回未知。 |
| 明確無送件回執與移除欄位 | 上列 `multiple_uses` 舊版在兩份快照都移除原為 `null` 的 `filing_receipt` 後誤受理。 | 明確 `null` 可核決並查回，缺欄回未知。制度退回、核准取代、素材改版與三次使用仍可依原鍵查，維持當時制度引用和原 POST 重播。 |

### 交審回歸與同步

下表沿用「原交付驗收條目對照」。在 `aefdc537a1d968c3081b50c7f0386aa38248acc2` 使用共用 Python 3.12.3、pytest 9.2.0 與 Node 22.23.5，結果如下。

| 驗收範圍 | 命令與結果 | 邊界 |
| --- | --- | --- |
| 原鍵、本人及租戶、錯操作／物件／版次／異文、撤權、缺證、唯讀與權限隔離 | 上方合規與平台交易回歸命令加 `--disable-warnings --durations=5`，52 通過（含收據專項 20），0 失敗、0 跳過，退出 0，兩項既有棄用警告。 | 包含並行、深複本、禁止未命中重送、歷史 `allowed_actions` 清空與前兩輪退修回歸。 |
| 單側及兩側缺欄的額外記憶體檢查 | `PYTHONPATH=.:apps/api/src .venv/bin/python` 以 `runpy.run_path` 載入專項，取 `platform.__wrapped__`、`committed_commands.__wrapped__` 與 `_lookup_service`。對上述七筆逐一移除歷史列的每個凍結欄位及各附件子欄位，分別作用於當前、歷史、雙側。素材 6 × 45，制度 66，合計 336 次皆未知、還原皆受理、零增量，退出 0。 | 欄位取 `list(rows[1].items())`，排除 `state`、`submitted_at`、`effective_at`、`decision`、`decisions`。用 `MonkeyPatch.context()` 與 `_lookup_record` 逐筆查核。首次探測因直接迭代變動中的字典中止，修正探測後重跑，未列入 pytest 件數。 |
| 既有法遵畫面 | `npm run build --prefix apps/admin`、`node --test --test-concurrency=2 --test-reporter=tap tests/modules/compliance/*.test.mjs`，建置與 31 項測試通過，0 跳過，退出 0。 | 主 JS 超過 500 kB 警告。JSDOM 與合成 HTTP，VM 未啟動伺服器、瀏覽器或容器。 |
| 契約與範圍 | 以共用 Python 執行 `scripts/validate_contracts.py`、`scripts/validate_docs.py`、`scripts/check_public_repository.py`，及上方 Git 差異與逐筆檢查，均退出 0。 | 240 操作、407 schema、64 事件、447 正例、475 反例。無共用契約、RBAC、資料庫或 migration 變更。 |
| 同候選回歸、獨審與完整 CI | 最終提交再跑上述專項與合集、建置與畫面、相容性與 Git 檢查。實際結果及完整 SHA 見同代 handoff，Codex2 依該 SHA 獨審，GitHub bus 記錄同版 CI 與合併。 | 開發中提交和舊候選的檢查均不沿用為新候選核准。 |

[開發中 run 50560684581](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50560684581/job/156010314127) 的 `ux5-uat` checkout 為 `aefdc537`，S20.1 在 1600 寬度重讀時出現 `reload interaction 200`，S08.1 在 1280 寬度出現 `publication interaction`（artifact `17339625101`）。兩者根因尚未確定。工作流程從 PR head 取探測程式，原基準缺少 [#288 的手動 GET 請求與本文核對](../../../tests/e2e/ux5_uat/audit-reload-races.md)。交審前以 `git merge origin/dev` 接回 `c44a74a8701ef60a3271608b1cba25d7db6c3bfe`，分支合併提交 `d26fe966f8a2ff9b42ac9d5c4d9260b41e8b093b`。合併前後五檔 `git diff --exit-code` 退出 0。未自行改寫探測或 CI。

此卡仍只驗記憶體 canonical command。素材附件 UUID、標籤及建立時間未納入素材摘要，僅憑指定版次命令無法辨識兩側同步換成相同合法值的情況。未回查供應者，未驗 HTTP 原始 bytes、PG 收據或外部檔案。新增查詢路由、整頁恢復、瀏覽器與 UC-18 外部驗收保留於母卡，接回位置見[提案 §4](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md)。
