# UX5-OPS-DEV-18｜從平台入口組裝恢復與治理路由

本卡接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 W01、W02、W04 及 UC-21-C／D／E／F。Antigravity 在 [PR #317](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/317) 首輪指出個資工作台仍期待未掛載的 404。本輪已改驗平台的 401 與拒絕畫面。驗收第 6 項仍待最終候選同 SHA 獨審及 CI。母卡、其候選與外部驗收均未變更。

## 版本與接線

- 隔離分支 `codex/ux5-ops-dev-18`，首輪的 `origin/dev` 為 `dac24ebf229b048770623fa69f708bcbf0e7cbbb`。含 [DEV-17 #269](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/269) 的 `661cd1d00afe7732618e891a7326461ee06e968c`。首輪程式與測試 head 為 `9458ce59b152b659f173363271e57adc17214a44`，首輪僅補本文後交審的 SHA 為 `0002ba9145568f55f7277154571ff5219d7a996b`。
- 本輪從 `e303a4ca8828d23d1177c013248329435185add1` 正常合併 `origin/dev` 的 `41d531f62959ae2294787298037381fa9c215176`，合併提交 `e3d1c5f6ada7100a10bd53514154ac41d1fffed3`。修正後程式與測試為 `b3507cb35e3e733c6068acca18ca4bbe021961af`。之後只更新本文，完整交審 SHA 見 PR head 與 Supervisor handoff 的 `CANDIDATE_SHA`。
- 變更限 [recovery/http.py](../../../apps/api/src/modules/recovery/http.py)、[composition.py](../../../apps/api/src/modules/recovery/composition.py)、[組裝專項](test_ux5_governance_composition.py)、[個資工作台測試](ux5-privacy-workbench.test.mjs) 和本文。[PlatformRuntime.bootstrap](../../../apps/api/src/longhao_platform/app.py) 進入 [create_app](../../../apps/api/src/longhao_platform/http.py) 後沿用現有 `existing_world` 條件及 `/api/v1`。測試不另造應用、不補掛 router。
- `create_router` 使用無前綴父 router，四個子 router 自帶絕對路徑。舊三條維持 `/operations/recovery`。資安四條、個資三條、供應商三條分別在 `/operations/security-incidents`、`/operations/privacy-requests`、`/operations/vendor-engagements`。對應 [S21.3 事件](../../../apps/admin/src/features/recovery/security-incident-api.ts)、[個資](../../../apps/admin/src/features/recovery/privacyApi.ts)、[S21.2 供應商](../../../apps/admin/src/features/recovery/vendor-api.ts) 和 [原筆恢復](../../../apps/admin/src/features/recovery/api.ts)。
- `correlation_middleware` 是唯一匯入 `RECOVERY_PATH` 的呼叫端。其免觸發合成 worker 的共同前綴改為 `/operations`，原筆路徑另由 `PROVIDER_RECOVERY_PATH` 指定。目前該命名空間僅有上述四組。若日後在此新增須推進 worker 的操作，須先由平台維護者改為逐組判斷。專項核對實際路由集合並用其他命名空間 POST 作正控制。
- 伺服器可在 bootstrap 後、第一次 create_app 前呼叫 `configure_governance(runtime, GovernancePorts(...))`。依 [資安](../../../apps/api/src/modules/recovery/security_incident_ports.py)、[個資](../../../apps/api/src/modules/recovery/privacy_ports.py)、[供應商](../../../apps/api/src/modules/recovery/vendor_ports.py) 注入逐案職權、原件、處置證明、條款和收據讀口。每組獨立拒絕不完整的設定，禁止重綁。身分由 `runtime.authenticator` 逐請求驗證。沒有預設授權、預製核准或發送動作。
- `compose_recovery` 在鎖內為每個 runtime 的 `commands` 建立一次 RecoveryWorkbench、SecurityIncidents、PrivacyRequests、VendorGovernance。新建 app 沿用原處理器、store 和收據。保留 [RecoveryWorld](../../e2e/ux5_uat/run.py) 核對的 `runtime._recovery_workbench` 原實例。未改狀態機、handler、共享 app、中介層、契約產生器、API／事件目錄或 migration。

## 缺陷及驗收證據

A 至 F 的命令見下節。以下計數來自合成資料，稽核分成功與拒絕。收據重播、查閱和版本衝突均未追加成功稽核或 outbox。記憶體 store 缺公開命令收據讀口，測試另核對 `_receipts`。合成查回與外部動作分計。

| 情境與驗收 | 原始碼、案例及對照 | 實測結果與界線 |
| --- | --- | --- |
| 正常入口漏掛及誤推進背景作業 | A、B，`create_router`、`test_default_composition`。base 的 OpenAPI 只有舊三條，三組無憑證 GET／POST 皆 404，探針 worker 3 次 | 新入口共 13 條，無重複前綴。十條治理路徑無憑證 401，有身分缺來源 403。三筆命令拒絕稽核，成功／收據／outbox／worker 均 0。另一路徑 POST 仍觸發 worker |
| 缺設定、來源或職權 | B，`_access`、`_Access.allowed`、`incomplete_adapters`、`authority_outage` | 缺收據方法時曾可評估到 v1，職權逾時曾回 500。修正後缺讀口、缺必要方法或授權查詢失敗均 403。各情境三筆拒絕稽核，業務增量 0。關閉合成世界不能設定來源，原共享入口不掛載 |
| 用戶不得補證或指定授權 | B，`client_claims`，沿用 DEV-16／17 及各核心原件比對 | 偽造租戶標頭 400，正文塞租戶、能力、核准、驗證或收據 422，資安查詢及 text/plain 422。此時稽核、收據和 outbox 皆 0。三組合法首筆後撤除原件，GET、原鍵和新鍵皆 404，成功稽核、收據、outbox 各維持 3 |
| 重建、租戶及撤權重試 | B，`rebuild_preserves_receipts`，兩次 create_app | 三組首筆各 v1，核對 actor、案號、事件、伺服器 correlation ID。重建後原鍵原文重播回相同 JSON、ETag、replayed=true，改版同鍵 409。同一人換租戶 GET／POST 403，撤動作權後原鍵 403。成功 3、拒絕 6、收據 3、outbox 3 |
| 並行版本競爭 | B，`two_apps_race`，兩個 app、兩個執行緒、相同 v0 與不同鍵 | 每組各得一次 200、一次 412 STALE_AGGREGATE_VERSION。共 3 筆成功稽核、3 筆收據、3 筆 outbox |
| 資安原通知 | B，`incident_needs_actual_proofs` | 缺圍堵、保全、異人核定任一原證明各回 409。逐項提供合成證明後可查核准摘要。原通知 v5 未知、v6 已送達，修復仍未完成。重建後重播 v5，現況仍 v6。成功／收據／outbox 各 6，查同筆 2 次 |
| 個資受理及收據 | B，`privacy_lookup_requires_bound_original` | 不符原案回執 409，原案確認後 reply_ready。客服讀內案 403，客服投影只回三欄且無完成結果。成功／收據／outbox 各 5，查同筆 2 次，未發回覆 |
| 供應商核定與退出 | B，`vendor_eligibility_and_exit` | 明示異人核定前資格為 false，核定後僅目標版可用。兩項未取證仍 exiting，證明齊備才 exited。成功／收據／outbox 各 5，原項目查回 4 次，無實際撤權或刪除 |
| 正式事件目錄 | B，`official_catalog_cannot_commit`、`InMemoryAtomicStore.execute` | 配齊合成來源但使用原目錄，三組各回 500 EVENT_CONTRACT_NOT_REGISTERED。狀態、稽核、收據、outbox 全部 0。成功案例才用 proposal_config 暫存目錄，重用既有三組 schema fixture 和正式驗證器 |
| 原簽章、投遞及退款 | C、D，[原命令](test_ux5_command_recovery.py)、[UX4 QA](../../../qa/test_ux_v4_recovery.py)、[S21.2 離線測試](../../e2e/ux5_uat/test_recovery.py) | 建立簽章 session、投遞及提交退款各 1 次，查原與交接追加重送皆 0。每次新查原或交接各加 1 筆成功稽核及 outbox。離線 S21.2 計 36 次 HTTP、6 次拒讀，互動階段寫入、稽核與 provider 動作 0，退款提交總數仍 1 |
| 工作頁、獨審與 CI | E、F，見下方驗收第 6 項 | 舊測試逾時已重現。修正後能攔截真正漏掛的 404，個資 23 項及 recovery 101 項全過。最終候選仍須獨審、CI 及合併 |

## 首輪命令與結果

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5、npm 10.9.9。專項包含在整體回歸內，不重複加總。TestClient 有一則 httpx 棄用警告。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=':memory:' PYTHONDONTWRITEBYTECODE=1
base=dac24ebf229b048770623fa69f708bcbf0e7cbbb
tested=9458ce59b152b659f173363271e57adc17214a44
suite=tests/modules/recovery
spec=$suite/test_ux5_governance_composition.py
# A、B 於各列版本執行
python3 -m pytest -q -p no:cacheprovider --tb=short "$spec"
python3 -m pytest -q -p no:cacheprovider --tb=short "$spec" -k 'incomplete or outage or client_claims'
# C、D
python3 -m pytest -q -p no:cacheprovider --tb=short "$suite" qa/test_ux_v4_recovery.py qa/test_module_integration.py qa/test_synthetic_identities.py
python3 -m pytest -q -p no:cacheprovider --tb=short tests/e2e/ux5_uat/test_recovery.py
# E 在封存副本建置，未寫共享 node_modules
tmp=$(mktemp -d)
git archive "$tested" | tar -x -C "$tmp"
cp -a "$(realpath apps/admin/node_modules)" "$tmp/apps/admin/node_modules"
(cd "$tmp" && export TZ=America/New_York && npm --prefix apps/admin run build &&
  node --test --test-concurrency=1 --test-reporter=spec tests/modules/recovery/*.test.mjs)
# F
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
git diff --check "$base" HEAD
git diff --exit-code "$tested" HEAD -- apps/api/src/modules/recovery "$spec"
git diff --exit-code "$base" HEAD -- apps/api/src/longhao_platform apps/admin api events config database .github "$suite/ux5-privacy-workbench.test.mjs"
git diff --exit-code 661cd1d00afe7732618e891a7326461ee06e968c HEAD -- apps/api/src/modules/recovery/security_incident_http.py "$suite/test_ux5_security_incident_http_input_contract.py"
```

| 版本與範圍 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| A `a0eb4b1369328f807fcd53615894e552cf9a89ae`，基底程式加最小專項 | 0 | 1 | 0 | 1 |
| A `b60b26e72d8bb4a6488b399beea68d97044ca12b`，git archive 封存副本，同一專項 | 1 | 0 | 0 | 0 |
| B `5e03baa14557ab15f274331dc7aab0e2975c2b97`，上述 -k，另 4 未選 | 3 | 2 | 0 | 1 |
| B `51f189e432405cff389b25297650886907151197`，同一 -k，另 4 未選 | 5 | 0 | 0 | 0 |
| B tested，完整組裝專項 | 13 | 0 | 0 | 0 |
| C tested，recovery、UX4 QA、模組整合與合成身分 | 744 | 0 | 0 | 0 |
| D tested，S21.2 離線，無監聽埠 | 82 | 0 | 0 | 0 |
| E tested，建置退出 0，Vite 提醒 JS 超過 500 kB，jsdom 結果如下 | 100 | 1 | 0 | 1 |

F 於 tested 通過，退出 0。契約 14 模組、240 操作、407 schema、64 事件、447 正例、475 反例。文件 224 驗收案例、182 追蹤列。公開庫定向檢查 1,813 檔。

## 驗收第 6 項退修｜共享 App 查詢個資原案

Antigravity 於 2026-12-20 對首輪候選 `0002ba9145568f55f7277154571ff5219d7a996b` 執行 `reopen`。四檔審查及後端回歸通過，個資工作台單檔 22 通過、1 失敗，退出 1。[託管 ux5-uat 的 DOM 步驟](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50632740111/job/156235065719) 使用同一 SHA，2,185 通過、1 失敗、0 略過，唯一失敗為第 1,981 項。[同一輪 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50632740111) 的 `contracts-and-documentation`、`database-runtime-and-isolation` 通過，`ux5-uat` 失敗。

[舊版第 213–224 行](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/0002ba9145568f55f7277154571ff5219d7a996b/tests/modules/recovery/ux5-privacy-workbench.test.mjs#L213-L224) 的 `scenario(t, "shared")` 透過行程內 TestClient 呼叫正常 `create_app(PlatformRuntime.bootstrap(config))`。[個資 router 的 context](../../../apps/api/src/modules/recovery/privacy_http.py#L112) 將合成標記 `token-owner` 交給平台驗證，回 401 `AUTHENTICATION_REQUIRED`。[getPrivacy](../../../apps/admin/src/features/recovery/privacyApi.ts) 將錯誤交給 [PrivacyRequestsWorkbench](../../../apps/admin/src/features/recovery/PrivacyRequestsWorkbench.tsx) 的 `deny` 和 `problemText`，清除案號並要求重新登入。第 220 行仍等未掛載的 404 文案，因而逾時。既有供應商案例關閉模組探索，其 404 預期維持原樣。

| 版本與檢查 | 通過 | 失敗 | 略過 | 退出碼及觀察 |
| --- | ---: | ---: | ---: | --- |
| base，原單例 | 1 | 0 | 0 | 0，路由未掛載 |
| 首輪候選，原單例 | 0 | 1 | 0 | 1，第 220 行逾時 |
| 首輪候選，E 全部 recovery jsdom | 100 | 1 | 0 | 1，僅上述單例失敗。建置退出 0 |
| base，提案單例反例 | 0 | 1 | 0 | 1，實際 404，預期 401，可抓到路由漏掛 |
| 首輪候選，標準輸入執行提案與同檔其餘案例 | 23 | 0 | 0 | 0，無效 UUID 零請求。有效 UUID 僅 1 GET、0 POST，401 後案號為空，無明細或受理按鈕 |

Codex 在首輪候選重跑 B 專項 13 通過、C 共 744 通過（含專項）、D 離線 82 通過，均 0 失敗、0 略過、退出 0。F 在首輪候選重跑均退出 0，公開庫檢查 1,814 檔。B、C 各見 TestClient 棄用及 Pydantic 欄位別名警告，D 僅見前者。

首輪另以已知的 `cms-operator` 查無職權原案，403 `PRIVACY_ACCESS_DENIED` 顯示「已無權限」，同樣清除案號且無 POST。健康狀態、身分選單和原清單為合成替身。查詢直接使用平台回應，未啟動服務或瀏覽器。

## 驗收第 6 項修正與重驗

Supervisor 已納入第五檔。核對 `in_progress` 任務後，本卡是這五個檔案的唯一寫入者。`e303a4ca` 的 [CI DOM 步驟](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50635017212/job/156242189265) 仍在同一行失敗，2,185 通過、1 失敗、0 略過。這是首輪退修的重現，未再次交審。

合併 `origin/dev` 後先重現舊測試，再逐行套用[原提案](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e303a4ca8828d23d1177c013248329435185add1/tests/modules/recovery/ux5-governance-composition.md#L95)。[新案例](ux5-privacy-workbench.test.mjs#L213-L232) 沿用 `owner`、原身分選單及 `shared` 的 TestClient。`transport.after` 複製回應給斷言，原回應照常交給工作台。無效 UUID 在前端拒絕，零請求。有效 UUID 僅發一次 `GET /api/v1/operations/privacy-requests/{request_id}`，零 POST。平台回 401 `AUTHENTICATION_REQUIRED` 後顯示「登入已失效，請重新登入。」，案號為空，無明細及「受理原案」按鈕。

已識別但缺逐案職權或撤權仍回 403。[供應商案例](ux5-vendor-workbench.test.mjs#L246) 關閉模組探索，仍驗未掛載的 404。未修改認證、測試身分、App 或任何路由。

### 本輪重驗命令

沿用首輪工具版本、環境變數、B 完整專項、C、D 及 F 三支 Python 腳本。用下列版本取代首輪 `base` 與 `tested`。Node 命令在 E 建置的各版封存副本根目錄執行。三版管理端相同，`base` 反例僅換入 `tested` 的測試檔。新版差異檢查如下。

```bash
base=41d531f62959ae2294787298037381fa9c215176
before=e3d1c5f6ada7100a10bd53514154ac41d1fffed3
tested=b3507cb35e3e733c6068acca18ca4bbe021961af
file=tests/modules/recovery/ux5-privacy-workbench.test.mjs
# before 的原測試
TZ=America/New_York node --test --test-reporter=spec --test-name-pattern='shared App has no privacy route' "$file"
# tested 的單例、同檔及 E。base 反例只執行第一行
TZ=America/New_York node --test --test-reporter=spec --test-name-pattern='shared App rejects' "$file"
TZ=America/New_York node --test --test-reporter=spec "$file"
TZ=America/New_York node --test --test-concurrency=1 --test-reporter=spec tests/modules/recovery/*.test.mjs
# 同一套跨模組 DOM，首次使用預設堆積上限，重跑時才設定 NODE_OPTIONS
NODE_OPTIONS=--max-old-space-size=3328 TZ=UTC node --test --test-concurrency=2 --test-reporter=tap \
  apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs \
  tests/modules/*/ux5-*.test.mjs
# 在工作樹執行離線套件及差異核對
python3 -m pytest -q -p no:cacheprovider --tb=short tests/e2e/ux5_uat
git diff --check "$base"...HEAD
git diff --exit-code "$base" HEAD -- apps/api/src/longhao_platform apps/admin api events config database .github
git diff --exit-code "$tested" HEAD -- . ':(exclude)tests/modules/recovery/ux5-governance-composition.md'
```

### 本輪結果

| 版本與範圍 | 通過 | 失敗 | 略過 | 退出碼與觀察 |
| --- | ---: | ---: | ---: | --- |
| before 原單例 | 0 | 1 | 0 | 1，第 220 行等不到未掛載提示 |
| base 加新單例 | 0 | 1 | 0 | 1，第 225 行實際 404，預期 401 |
| tested 新單例 | 1 | 0 | 0 | 0，拒絕回應、畫面與請求數均符合 |
| tested 個資工作台全檔 | 23 | 0 | 0 | 0，含讀取、送出及重播時撤權 |
| tested E 全部 recovery jsdom | 101 | 0 | 0 | 0，含供應商 404 及拒權案例 |
| tested 跨模組 DOM 首跑 | 2,133 | 1 | 0 | 1，V8 耗盡預設堆積，分析模組單檔中止，未跑完 |
| tested 跨模組 DOM 整套重跑 | 2,184 | 0 | 0 | 0，僅提高該次 Node 程序記憶體上限，無取消或待辦 |
| tested B 組裝專項 | 13 | 0 | 0 | 0，含同 runtime 重建、跨租戶、撤權同鍵與版本競爭 |
| tested C recovery 與三檔 QA | 744 | 0 | 0 | 0，含 B 及三類原筆恢復 |
| tested D S21.2 離線 | 82 | 0 | 0 | 0，無監聽埠 |
| tested 全部 UX5 離線 | 971 | 0 | 0 | 0，含 D。只計入離線測試 |

以上各列有重疊，不相加。跨模組首跑中止於未改動的 `tests/modules/analytics/ux5-cost-conservation.test.mjs`，V8 回報 heap out of memory，SIGABRT。第二次使用相同建置、檔案清單及並行度。VM 未註冊僅在 GitHub Actions 啟用的 S17.3、S21.4 兩項 Chrome 案例。建置退出 0，Vite 提醒 JS 超過 500 kB。pytest 各輪均見 TestClient 的 httpx 棄用警告。

F 退出 0。契約 14 模組、240 操作、407 schema、64 事件、447 正例及 475 反例。文件 224 驗收案例、182 追蹤列。公開庫定向檢查列出 1,817 個路徑，含工作樹既有的未追蹤 `apps/admin/node_modules` 連結，未提交該連結。共享檔與新基底相同，DEV-17 的資安輸入處理及其專項未變。

[檢查點的託管 ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50637657510/job/156250472766) 核對 checkout 為 `b3507cb3`。離線 971 項及 DOM 2,186 項均通過，0 失敗、0 略過，含兩項託管案例、第 1,981 項個資 401 和第 2,040 項供應商 404。最終候選由 Antigravity 獨審，另須同 SHA 的 `contracts-and-documentation`、`database-runtime-and-isolation` 及 `ux5-uat`。合併及母卡驗收另由候選流程記錄。

## 母卡保留項目

- 平台維護者須核對 [資安](../../../database/proposals/ux-v5/ops/security-incident-http-contract.md)、[個資](../../../database/proposals/ux-v5/ops/privacy-http-contract.md)、[供應商](../../../database/proposals/ux-v5/ops/vendor-http-contract.md) 共十條 API、RBAC 及三個 M14 事件。分別為 `operations.security_incident_changed` → `security_incident`（action）、`operations.privacy_request_changed` → `privacy_request` 與 `operations.vendor_governance_changed` → `vendor_engagement`（action、status）。未自行註冊或替換正式目錄。
- 合成 provider 僅讀本地證據和原回執。未接正式職權、身分、原件、核准或供應商 adapter。未核定通知期限、保存與交付政策、條款或退出證明。沒有寄送、實際供應商管理、付款退款或變更外部系統。
- 同 runtime 重建已驗。跨行程持久化重啟、PG、RLS、跨登入恢復及 UC-21-G 完整演練仍待接回。無 schema migration 或 DB rollback 變更。解除本卡程式須由候選流程回退組裝變更。
- VM 未啟動產品服務、瀏覽器測試服務或 Compose。實機、正式環境、母卡 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均未驗收。
