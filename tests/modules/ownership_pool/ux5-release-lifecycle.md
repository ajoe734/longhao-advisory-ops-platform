# UX5-ATTRIBUTION-DEV-5 維護歸屬釋出與時間軸讀取恢復

本卡接回 [UX5-ATTRIBUTION](../../../project/ux-v5-execution.md#ux5-attribution-分派成交歸屬來源績效與公司名單) 的 UC-12-A 交接及 UC-12-F 公司名單，落在 UI-23 `/ownership/transfers`。**第二輪退修後 P1–P9、R1/R2 及本機回歸通過**。下文保留兩輪退修與失敗檢查點，最新結果見末節。新候選的獨審、CI 與合併以 PR #290 及本卡同版紀錄為準。母卡及其營運驗收未變。

## 首輪版本與範圍

- 分支 `codex/ux5-attribution-dev-5`，開工同步的 `origin/dev` 為 `c44a74a8701ef60a3271608b1cba25d7db6c3bfe`。已用 `git merge-base --is-ancestor` 確認包含 `53975891cbad6039d579afa69cd00793fef7dad7`。兩版的 `features/ownership_pool`、`screens/operations.tsx` 與 `shell/runtime.ts` 差異為空。派工探針的暫存 revision 標示 `a00350476a9df01d964e9d8ed63df8db29396e64`，三份來源的 Git blob 與指定基準相同。重現採用本分支正式原碼。
- 反例提交 `40ba7a72196be20008299f521d3f404d354b02f2` 僅加入專測。讀取與狀態修正 `983b8f7705d74c591cf2fdf73b852d83bf0a7eae`，非同步鎖與生命週期 `639ec4e127ef16322d283e66fbe47e3dd3d6a018`。完整程式與測試 head 為 `47aa8aa419038b67511a57b7b88584ec9bc58146`。後續僅加入本表，最終候選全長 SHA 及同版重跑見 PR 與本卡 handoff 的 `CANDIDATE_SHA`。
- 寫入範圍為 [MaintenanceTimeline.tsx](../../../apps/admin/src/features/ownership_pool/MaintenanceTimeline.tsx)、[ux5-release-lifecycle.test.mjs](ux5-release-lifecycle.test.mjs) 與本表。沿用 [UI-23](../../../docs/10-ui-ux.md)、[元件契約](../../../design/component-contracts.md)、[tokens](../../../design/tokens.json) 的既有控制項與外觀，採原生按鈕、文字、status 和 alert，無新增樣式。
- 開工時以 Supervisor release 的 `health.collect_lane_summary`、原生派工上限與 active workers 核對。UTC 00:33:02，Codex、Codex2 均啟用且未暫停，分屬不同 provider。Codex 含本卡 2/3，Codex2 3/3，後續獨審由原生排程接手。首輪交審後由 Codex2 退修一次。前四筆提交沿用工作區預設 Git 作者 Claude2，執行者與提交 trailer 均為 Codex，未重寫已推送歷史。

## 正式行為與授權

- [OwnershipTransfersScreen](../../../apps/admin/src/screens/operations.tsx#L229) 的 `selectCustomer` 選定客戶，[useViewState](../../../apps/admin/src/shell/runtime.ts#L74) 讓舊讀取失效。[FetchM11Api](../../../apps/admin/src/features/ownership_pool/api.ts) 執行 `getOwnershipHistory`，由 [failedState](../../../apps/admin/src/features/ownership_pool/viewState.ts) 將 403／404 轉為拒絕，有舊值與目前版本的 412 轉為衝突，其餘讀取錯誤提供重試。
- [MaintenanceAssignment](../../../apps/admin/src/features/ownership_pool/types.ts) 只有 `ready`、`active` 且後端 `allowed_actions` 包含 `release_maintenance_owner` 才可釋出。`ReleaseAction` 透過 `MaintenanceTimeline.release` 先以租戶、客戶、assignment ID 同步上鎖，再等待唯一呼叫端的 `Promise<void | ReleaseCheck>`。鎖內的送出版本用於顯示及 If-Match，換版後原請求仍受保護。回呼結束後依最新資料判斷權限。原列同版直接拒絕時只提供重讀核對，沒有自動重送或推定成功。
- [OpenAPI](../../../api/openapi.yaml#L6900) 與 [M11 服務](../../../apps/api/src/modules/ownership_pool/service.py#L681) 維持原契約。正式頁面送出 `POST /api/v1/ownership/assignments/{id}/release`，帶引號版號、操作冪等鍵與 `{"reason_code":"handoff"}`。由 `_assignment_actions` 提供可用操作，服務端重查可信任身分、主管、租戶、離職、版本及有效區間。釋出不給獎金。
- 核對 `database/migrations/0001_domains.sql` 的 `ownership.assignment` 主鍵 (tenant_id, id) 與正整數版本、`0002_isolation_indexes.sql` 的租戶隔離及版本觸發器、`0003_business_guards.sql` 的 `one_current_assignment`。本卡未變更 API、事件、migration、設定或正式資料。回退整體 UI 修改時應一起還原時間軸與父頁。

## 首輪逐項驗證

A 的編號按專測宣告順序。基準反例執行 `node --test tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs`，在僅加入測試的版本為 0 通過、4 失敗、0 略過、退出 1。下表 A–G 為完整程式與測試 head 的結果，P 獨立列出。

| 觸發情境／驗收 | 原始碼與修正 | 舊版重現 → 修正版結果 | 命令與證據 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| 未完成回呼期間連點、同步重入、換版 | `release` 的 active、pending 和 finally | 連點 2 次 → 1 次。讀取修正後以冒泡事件同步重入仍為 2 次，退出 1 → 1 次。重讀新版仍鎖住，人工下次使用新 ETag | A1、7、15。重入用 A 加 `--test-name-pattern='synchronous reentry'` | 鎖限同一掛載，未提供跨分頁持久化 |
| stale、conflict 唯讀 | `ReleaseAction.allowed` 與兩個重載按鈕 | 沿用舊權限仍可釋出 → 停用釋出，手動重載各 1，命令各 0 | A2、3。讀取修正時 `--test-name-pattern='UI-23\|stale\|conflict\|failed history'` 5 通過，退出 0 | 正式頁面的 POST 412 由父頁攔截，見 P |
| 讀取失敗與重試 | `error` 的 onReload、正式 history GET | 原 0 個按鈕 → 保留錯誤碼及追蹤碼，1 個重試。503 後只重讀原客戶，不讀 Pool、不發 POST。拒絕時隱藏舊資料 | A4–6、9–10 | 合成 HTTP 回應 |
| 完成、失敗、撤權及最新授權 | `ReleaseAction` 依指派及版本隔離提示 | 直接拒絕時可查原時間軸，無原始例外、成功宣告或重送。延遲回應不覆蓋新版或恢復舊授權。released、departure、superseded 均無動作 | A7–10、13、15–16 | `Promise<void>` 無法證明服務端結果 |
| 切客戶、卸載、外部焦點 | 元件清理、列 key、正式頁面讀取 | A、B 請求獨立，回 A 仍鎖定。不同租戶同 ID 不互鎖。舊 GET、卸載後回應與元件拒絕不污染新畫面，外部焦點保留 | A5–7、11–17 | **部分通過**。共享頁面處理延遲 POST 回應時仍有 P 兩項失敗 |
| 既有認領、防重送、M11 與建置 | 原認領核心、工作台、API 及建置後 App | A–G 本機 217 項通過，強制型別檢查與建置通過 | 下表及 PR | Codex2 同 SHA 獨審、必要 CI、合併待候選流程記錄 |

## 首輪可重跑命令

在 repo 根目錄，Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0，沿用已安裝依賴。A 以 Vite、React、jsdom 載入正式元件及畫面。元件案例控制回呼，正式畫面只替換 fetcher。認領恢復使用行程內 FastAPI TestClient 與合成資料。未啟動網路服務。

| 代號 | 命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | --- | --- | --- | --- | --- |
| A | `node --test --test-reporter=spec tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs` | 17 | 0 | 0 | 0 |
| B | `node --test --test-reporter=spec tests/modules/ownership_pool/ux5-claim-recovery.test.mjs` | 14 | 0 | 0 | 0 |
| C | `node --test --test-reporter=spec tests/modules/ownership_pool/ux5-claim-inflight.test.mjs` | 6 | 0 | 0 | 0 |
| D | `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool` | 164 | 0 | 0 | 0 |
| E | `npm run typecheck --prefix apps/admin -- --force` | 通過 | 0 | 不適用 | 0 |
| F | `npm run build --prefix apps/admin` | 通過 | 0 | 不適用 | 0 |
| G | `node --test --test-reporter=spec --test-name-pattern='pool' apps/admin/tests/foundation.test.mjs` | 16 | 0 | 0 | 0 |
| P | 首輪共享頁面跨客戶探針 | 0 | 2 | 0 | 1 |

B、D 有 Starlette TestClient 的 httpx 棄用警告。F 主 JS 974.72 kB，Vite 提示超過 500 kB。未在本機執行瀏覽器、1440×900 截圖、實機鍵盤／讀屏、PostgreSQL 或外部整合。母卡的正式接線、資料持久化、權限工作階段與營運驗收仍待驗證。

## P　PR #290 首輪退修與正式回歸

Codex2 獨審 [PR #290](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/290)，base `c44a74a8701ef60a3271608b1cba25d7db6c3bfe`、候選 `b001eae6596b6e1339cff2f04fb016f8cdcde616`。[首輪 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50561105710) 三項成功，未涵蓋以下手動反例。退修開工於 UTC 01:22:07 用 Supervisor release 的 `health.collect_lane_summary`、`active_worker_agent_counts`、`max_tasks_per_agent_for_lane` 核對，codex、codex2 各 2/3，皆啟用、未暫停且 provider 分開。`origin/dev` 已至 `8e20cb172d8bf4ed6d8c615d2d096b9737156d4f`，僅改 matching，未重寫候選歷史。

原本文件內的 P1、P2 已移入 [專測](ux5-release-lifecycle.test.mjs)，P3 擴充 A16。三項皆從 `transfers` 掛載正式 `OwnershipTransfersScreen`，僅替換 HTTP 回應。反例提交 `1f9d9f9a84b00f0b527b54c4173f4637f43b8d93` 沿用首輪候選的產品碼，執行下列命令，0 通過、3 失敗、0 略過、退出 1。

```bash
node --test --test-reporter=spec --test-name-pattern='^P[123] ' tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs
```

| Finding／驗收項 | 原始碼與觸發情境 | 首輪實際結果 | 修正邊界與預期 |
| --- | --- | --- | --- |
| P1／5 | A 釋出後切 B，A 回 412。[首輪 release](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/b001eae6596b6e1339cff2f04fb016f8cdcde616/apps/admin/src/screens/operations.tsx#L251-L259) 的 catch 呼叫 `setError(describe(failure))` | B 出現 A 的 `stale_version`、`private detail` 和 `old-a` | 過期失敗不得改寫目前頁面，焦點、授權與 B 的顯示不變 |
| P2／5 | A 釋出後切 B，A 回 201。`poolPagination.reset`、`reloadPool`、`reload` 未核對選取 | GET 由 3 變 5，多查 Pool 及 B | 過期成功不得重設分頁或額外讀取。保留 A15 同客戶重讀鎖及成功刷新 |
| P3／2、4 | 同頁 v3 釋出收到 412，`current_version=4`。父頁攔截例外後正常返回，`MaintenanceTimeline.release` 解鎖 | 無自動重送，但按鈕可用、無重載入口。手動再點後兩次 If-Match 均為 `"3"` | 鎖住舊版、提供唯讀重查，只依重新讀取的版本及授權恢復 |

[App](../../../apps/admin/src/App.tsx#L62) 依身分建立 fetcher，畫面 key 含身分及位置。父頁必須在副作用前核對掛載、工作階段、客戶及選取世代，並傳遞目前釋出的衝突或未確認結果。唯一呼叫端在共享檔 `apps/admin/src/screens/operations.tsx`，已請 Supervisor 協調唯一寫入者與範圍。首輪元件通過項與此處的整頁失敗分列。

## 父頁授權前的退修檢查點

R1、R2 在 `d7687daab8e97968cda6a1d43799accc2d30334e` 各失敗一次，退出 1。修正 `f92de8266d64204cc9dcd428315417e04a9a05e6` 將原本跟隨列卸載的提示改為時間軸的 `ReleaseState`。`blocksRelease` 同時用於按鈕與同步鎖，重讀期間不會丟失拒絕的版本。相同命令重跑 2 通過、0 失敗、0 略過、退出 0。R 測試控制回呼的拒絕，不能證明父頁已傳遞例外。

```bash
node --test --test-reporter=spec --test-name-pattern='^R[12] ' tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs
node --test --test-reporter=spec --test-name-pattern='^P[1-6] ' tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs
```

下表對應程式與測試提交 `d65911076faa9bb5ad57ce39dca35a3fd0005b5e`。已用上表 A–G 原命令重跑。A 為 18 通過、6 失敗、0 略過、退出 1。單跑 P 為 0 通過、6 失敗、0 略過、退出 1。B、C、D、G 依序 14、6、164、16 通過，均無失敗或略過，退出 0。E、F 與 `git diff --check origin/dev...HEAD` 均退出 0。B、D 仍有 httpx 棄用警告，F 主 JS 975.68 kB，超過 Vite 預設警告值。

| Finding／驗收項 | 位置與實測結果 | 限制及接續驗證 |
| --- | --- | --- |
| 1、3 | A1、4–7、15、17 通過。同步連點及重入各只送一次，讀取失敗重試僅執行 GET，重讀同客戶期間不解鎖，正常 201 後重查 Pool 與時間軸 | 同一掛載內驗證，無跨分頁承諾 |
| R1／2、4 | 原先直接收到 `M11ApiError` 412 只顯示未知。現在顯示送出 v3、伺服器 v5、錯誤碼與追蹤碼。重讀 v4 仍鎖住，v5 撤權仍停用，v6 有權手動再點才送新版本。A2、3、R1 通過 | P3 仍卡在舊版再點，後續重讀及恢復斷言尚未到達 |
| R2／4 | 原先未知結果在列卸載後遺失。現在重讀失敗、重試讀回 v3 仍不可送，另一客戶及授權 v4 可操作。A8–10、13、R2 通過 | P4 回應遺失時父頁 `catch` 正常返回，舊按鈕仍可用。後續只重查原 history 的斷言尚未到達 |
| P1–P3／2、4、5 | 仍重現上節三項。時間軸收到的回呼均已正常返回，無法辨識衝突或阻止之前的頁面副作用 | 需由父頁丟棄過期回應，將當前例外傳給時間軸。失敗時不得顯示原始 detail |
| P5／5 | A→B→A 後舊 201 仍將 GET 從 4 增至 6。A11、12、14 的元件隔離及 A17 卸載案例通過 | 須比對選取世代，僅比對客戶 ID 不足。同客戶直接重查仍應保留 A15 行為 |
| P6／5 | 同一掛載更新 fetcher 與 identity，選回同客戶後，舊 412 仍顯示 `old-session` 和合成 detail | 直接更新正式畫面的 props。未測真實登入，App 切換身分 key 時另有卸載保護 |
| 6 | 認領及 M11 本機回歸通過。現有提交為開發檢查點 | 尚無新候選獨審、同版綠燈或合併。未啟動本機服務、瀏覽器或資料庫，母卡外部驗收保留 |

## PR #290 父頁修正與再驗

Supervisor 已指定 Codex 唯一寫入 [OwnershipTransfersScreen](../../../apps/admin/src/screens/operations.tsx#L229) 與必要 imports。2026-12-20 01:43:52 UTC 透過 release 的 `health.collect_lane_summary`、`active_worker_agent_counts`、`max_tasks_per_agent_for_lane` 核對兩條工作線均啟用、未暫停，各用 1/3 名額。Codex 持有本卡原分支的執行租約，Codex2 使用獨立 provider，保留原 reviewer。

- 復工時本機、遠端與 PR head 均為 `64201c3303c65164559bc98a152f4cb37d7bb966`。[檢查點 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50565162055/job/156024402155) 第 21 步建置後的 Node/DOM 測試 1301 通過、6 失敗、0 略過，退出 1。讀取 job 日誌確認僅 P3、P1、P2、P4、P5、P6 失敗，對應 TAP 1010、1012、1013、1016、1017、1018。保留 artifact `17340429835`。
- 正常合併 `origin/dev` 的 `8e20cb172d8bf4ed6d8c615d2d096b9737156d4f` 後，`cd06e6fea9a157a8340edeff9a6e3dcd05c0bd38` 的 P1–P6 實跑 0 通過、6 失敗、0 略過，退出 1。命令見上節。父頁修正 `eacf1cfbca19fe9daff5cfa150f962b6dc4b0a1d`，擴充專測 `210a62becc24dbda29ebf5b6bfb5b83dee6519ca`。`MaintenanceTimeline.tsx` 與復工時相同。
- 最新同步的 base 為 `210a146684b0a8039736677f3271baf5b0d871bc`，包含 `53975891cbad6039d579afa69cd00793fef7dad7`。合併後程式與測試 head 為 `8e22fb0247ff7dd1807ab813ee2453551f15042d`。其後僅更新本文件。最終完整 SHA、重跑及 CI 連結見本卡 handoff，舊 CI 不抵新候選。

每次換客戶時，Pool 選取與 ID 查詢共用的 `selectCustomer` 立即建立新選取物件。物件含本次 API 實例與客戶 ID。相同客戶重查保留物件及鎖。`fetcher`、身分 key 或 actor 變更時切換 API，清空選取並卸載舊時間軸。卸載或換工作階段時 `useLayoutEffect` 的清理函式讓舊選取失效。`release` 在送出、回傳失敗、成功刷新前分別檢查物件是否仍相同。移除原本的父頁 `ActionError` 與放行失敗的 `catch`，交由時間軸的 `ReleaseState` 和 `blocksRelease` 處理目前版本。

| Finding／驗收 | 原始碼與舊版重現 | 修正後結果與測試 | 證據範圍 |
| --- | --- | --- | --- |
| P1、P2／5 | `release` 在切 B 後顯示 A 的錯誤或多讀 Pool 及 B | 412 不顯示明細或追蹤碼。201 不刷新。兩案都是 3 GET、1 POST，B 的操作及外部焦點不變 | 正式頁面，合成 HTTP |
| P3、R1／2、4 | 父頁吞掉 412，同一 v3 送兩次 | v3 再點零額外 POST，僅可重載。v4 撤權仍停用，v5 獲授權再手動送出。兩次 If-Match 為 3、5，冪等鍵不同。R1 另驗低於伺服器版本仍鎖定 | P3 走正式頁面，R1 控制元件回呼 |
| P4、R2／3、4 | 連線遺失後舊動作可用 | 重查同版再點仍只有原 POST，兩次重查只讀 history。v4 有權才恢復。R2 另驗重讀失敗及重試不丟鎖 | 無成功宣告或自動重送 |
| P5、補測／1、5 | A→B→A，舊成功使 4 GET 變 6，舊 412 顯示原始錯誤 | 兩案均維持 4 GET、1 POST。等待期間鎖仍在，舊回應不顯示或觸發刷新。A15 同客戶重讀保留鎖，有效 201 刷新 Pool 與時間軸 | A17 另驗卸載、焦點與讀取次數 |
| P6、補測／5 | 換工作階段後仍顯示舊 412，單換身分或 fetcher 仍有舊按鈕 | P6 無舊訊息。另兩案新工作階段須重新選取，兩次手動操作分用不同冪等鍵。舊 201 無法解除新鎖或追加 GET，新請求失聯仍顯示待確認 | 同一掛載更新 props，未驗真人登入 |
| 1–3、6 | 時間軸重入、stale、conflict、讀取錯誤及認領相容性 | A1–7、A15 與 B–G 通過，結果如下 | Codex2 同版獨審與合併由候選流程記錄 |

重跑 A–G 及以下窄範圍命令。新三案以 `git archive cd06e6fea9a157a8340edeff9a6e3dcd05c0bd38` 取舊版 `apps/admin/src` 和 `apps/admin/package.json` 到暫存目錄，沿用已安裝依賴並放入新版同路徑專測。只選 `^UI-23 (discards|isolates)` 得 0 通過、3 失敗、0 略過，退出 1。修正後窄範圍 11 通過、0 失敗、0 略過，退出 0，已包含在 A。

```bash
node --test --test-reporter=spec --test-name-pattern='^P[1-6] |^R[12] |^UI-23 (discards|isolates)' tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs
```

`210a62be` 和 `8e22fb02` 都以首輪所列工具版本重跑。A 27、B 14、C 6、D 164、G 16，共 **227 通過、0 失敗、0 略過**。各命令及 E、F、`python3 scripts/validate_docs.py`、`git diff --check origin/dev...HEAD` 均退出 0。B、D 有 httpx 棄用警告，F 主 JS 975.93 kB，超過 Vite 的 500 kB 警告值。VM 未啟動服務、瀏覽器或 PostgreSQL。未驗跨分頁鎖、正式接線與持久化。母卡的 `operational_acceptance_sha`、`ux_v5_acceptance_report` 待外部營運驗收。

## PR #290 第二輪退修與回到原客戶後的版本限制

Codex2 對 [PR #290](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/290) 的第二輪獨審以 `210a146684b0a8039736677f3271baf5b0d871bc` 為 base，候選為 `80c6d0d0521b4b1513c8e0aaa8d24f0fa23d62bc`。[該版 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50567240112) 通過。P1–P6、R1/R2 原情境已通過，原本 A→B→A 的案例只驗到回應前仍鎖住、回應後未自動重送。P7、P8 新增回應後再按一次的驗證。

- 2026-12-20 02:54:23 UTC 以 Supervisor release 的 `health.collect_lane_summary`、`active_worker_agent_counts`、`max_tasks_per_agent_for_lane` 核對。Codex 含本卡 3/3，Codex2 0/3，兩者啟用、未暫停且 provider 獨立。已確認本分支包含 `53975891cbad6039d579afa69cd00793fef7dad7`。當時 `origin/dev` 的 `2f599ef3cc37bb8b40ea926f97188ac4e1de694f` 僅改 orchestrator，保留原分支歷史。
- [反例檢查點](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50572906558) `82216798f32d1b86bf1d1314831bd8703cf14b64` 僅改[正式專測](ux5-release-lifecycle.test.mjs)。`git diff --exit-code 80c6d0d0 82216798 -- apps/admin/src` 退出 0。從 `git archive 82216798` 取 `apps/admin/src`、`apps/admin/package.json` 和專測，沿用已安裝的 node_modules，重跑下列第一個命令亦重現兩案。Vite 與 jsdom 掛載正式 `OwnershipTransfersScreen`，只以合成 fetcher 控制 HTTP 時序。第二次 POST 若送出便保持未決，避免成功刷新掩蓋重送。
- [修正檢查點](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50573021755) `e656a80e6fff254c0eb7e458006213be23c9833e` 的專測與反例版相同。後續 `dev` 前進至 `997dcbe2d207b610d2fc7a0678d328cc7abfbad1`，發佈模組與本卡無重疊，`git merge-tree --write-tree HEAD origin/dev` 及 PR 均確認無合併衝突。之後僅更新本表。最終完整候選 SHA、同版重跑與 CI 連結見本卡 handoff。兩筆檢查點各自的 CI 只佐證該版。

**定位與修正邊界**　[舊父頁的 release](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/80c6d0d0521b4b1513c8e0aaa8d24f0fa23d62bc/apps/admin/src/screens/operations.tsx#L258-L269) 遇選取物件改變便正常返回，[舊時間軸](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/80c6d0d0521b4b1513c8e0aaa8d24f0fa23d62bc/apps/admin/src/features/ownership_pool/MaintenanceTimeline.tsx#L40-L54) 因而刪除該指派的鎖。現在只有目前選取的成功才會刷新 Pool 與時間軸並正常解鎖。過期 412 僅傳回 `conflict` 和可用的 `current_version`，其他過期回呼傳回 `stale`。`MaintenanceTimeline.release` 在同一掛載的原指派保存 `ReleaseCheck` 與送出版本。`blocksRelease` 禁止同版、舊版及低於衝突版本的操作。沿用 `ReleaseAction` 的授權判斷與唯讀重查，換身分、fetcher 或卸載即隔離舊鎖。只有元件內部回呼型別擴充，M11 HTTP、事件、資料庫、授權規則與樣式均未變更。

| Finding／驗收 | 正式觸發與舊版實測 | 修正版實測 | 驗證與限制 |
| --- | --- | --- | --- |
| P7／2、4、5 | A v3 釋出，切 B 再回 A v3。延遲 412 指示 v4，4 GET，按鈕可用。手動再按使 POST 變 2，兩次 If-Match 均為 3 | 回應後再按仍只有原 POST。重載與檢視差異只查 A，v3 和無權 v4 均停用。有權 v4 手動再按才送新鍵與版本 4 | 下列三命令。無舊錯誤碼、明細、追蹤碼、額外刷新或焦點移動 |
| P8／2、4、5 | 同樣路徑，POST 以 `TypeError("lost")` 拒絕。4 GET，手動再按同樣送出兩筆 v3 | 過期結果提示重新整理，重讀同版及撤權新版均不能送。讀回有權 v4 時共 7 GET、1 POST，第二筆須手動送出 | 同上。未假設失聯時伺服器是否已寫入 |
| P5 擴充、P9／2、4、5 | 舊 201 未刷新但 v3 可再按。另在 B 收到 A 的 412 指示 v5，回 A 讀到 v4 仍可按 | 舊 201 保留 v3 限制，手動只重查 A。B 可用且無 A 的提示，回 A 的 v4 仍鎖住，重讀有權 v5 才恢復 | 下列第二、三命令。P9 驗證伺服器版號高於送出版號加一 |
| 1、3、4、5 | 重入、重試、同客戶重新查詢、卸載、切換身分或 fetcher，沿用前兩節正反例 | A1–A17、P1–P6、R1/R2 及單換工作階段屬性皆過。同客戶有效 201 照常刷新兩處。讀取失敗只重試 GET | A 與下列第三命令。工作階段採合成 props，未驗真人登入或跨分頁 |
| 6 | 認領、M11、建置及 Pool 回歸 | B–G 皆過，數量見下文 | 同 SHA 獨審、必要 CI 和合併由原候選流程記錄。母卡的正式接線、持久化及營運驗收保留 |

```bash
node --test --test-reporter=spec --test-name-pattern='^P[78] ' tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs
node --test --test-reporter=spec --test-name-pattern='^P[5789] ' tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs
node --test --test-reporter=spec --test-name-pattern='^P[1-9] |^R[12] |^UI-23 ' tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs
```

前兩個命令在反例版分別為 0 過 2 敗、0 過 4 敗，均 0 略過、退出 1。修正後三個命令依序為 2、4、16 通過，均 0 失敗、0 略過、退出 0，已計入 A。沿用首輪版本與 A–G 命令，A 29、B 14、C 6、D 164、G 16，共 **229 通過、0 失敗、0 略過**。E 強制型別檢查、F 建置及 `git diff --check origin/dev...HEAD` 均退出 0。B、D 有 Starlette TestClient 的 httpx 棄用警告，F 主 JS 976.22 kB，超過 Vite 的 500 kB 警告值。本機未啟動伺服器、瀏覽器或 PostgreSQL。
