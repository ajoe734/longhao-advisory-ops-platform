# UX5-SUBSCRIPTION-DEV-2｜申辦首次讀取失敗後重查原案

[母卡 W01、W03](../../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 的 S04.1，對應 [#323 的 LOCAL20-01](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/correction-plan.json#L1898-L1966)、同版 [交接規格](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/supervisor-handoff.md) 與 [E2E-01](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/e2e-acceptance.md)。本次驗證申辦進度 GET 的例外恢復。完整 UC-04、外部回執修復和合併後驗收仍由母卡追蹤。

## 來源與版本

- 開工基準 B 為 `8b5056e836665094cd57529adbe88b3df2d575e4`，已用 `git merge-base --is-ancestor` 確認包含 [#187](../../diagnostics/ux5-subscription-load-recovery.md) 的 `f1a83913ca8fbf06055d6e2a60c9ea3d2fd6dfcc`。反例參照 `d0fbb4aeed51b87c3357f54eef3190107aad83c9` 與 B 的面板、診斷、main、App、訂閱畫面、API client 和 OpenAPI 均無差異。修前實跑在 B。
- Supervisor 草稿基準為 `848e0e3baa067b5a76df39090d689dec351228a2`。三檔唯讀取回，複製前後逐檔以 `sha256sum` 和 `cmp` 核對。原工作區未改動。檢查點 D 為 `afa89621d869a5e5001a8a10aa47343a90eb4edd`，證據文件先移除本機家目錄。面板、測試和本文為本卡全部變更。
- 擴充反例 R 為 `22671f621dd655b762eaf6573dd692d90b7ab43c`。產品修正 P 為 `a93bb7a8f2f46d97043749cacfa826085cb95c9f`。回歸版 T 為 `4e74ae858fd89dffab6f3a213b69ff3cd6b08806`，相對 P 只加同會員切案的晚到拒絕案例。最終交審版相對 T 只更新本文。完整候選 SHA 與同版複驗結果見[本分支 PR](https://github.com/ajoe734/longhao-advisory-ops-platform/pulls?q=is%3Apr+head%3Acodex%2Fux5-subscription-dev-2) 及同次 handoff。

| 取回檔案 | 原稿 SHA256 |
|---|---|
| [ProgressPanel.tsx](../../../apps/admin/src/features/subscriptions/ProgressPanel.tsx) | `eb5c8ee8ab77249af966522b6215bb852f9f0b636f35057b0056bc2a7a175722` |
| [ux5-progress-load-recovery.test.mjs](ux5-progress-load-recovery.test.mjs) | `da9863f18e453d815092551fc85277c890266262e387a65d1da79e89844ad107` |
| ux5-progress-load-recovery.md | `ee9bcae92cb81f8f6a157326789e6a85149d3a67bf84d5635cd96827de6c21a4` |

## 正式入口與邊界

[main.tsx](../../../apps/admin/src/main.tsx) → [App](../../../apps/admin/src/App.tsx) 依所選身分建立 `authorizedFetch`，以身分 key 和路由區隔畫面。正式 registry 的 `#/applications/:id` 掛載 UI-04 [SubscriptionApplicationScreen](../../../apps/admin/src/screens/subscriptions.tsx)，以案件 ID 和 actor_id 區隔面板，依 actor_type 傳入 member。作業員另有獨立的 AcceptanceScreen。返回 UI-03 的 `#/applications` 可用 IdLookup 開啟原案。

[request](../../../apps/admin/src/features/subscriptions/api.ts) 不帶 command 時只送 `GET /api/v1/subscriptions/applications/{application_id}`。OpenAPI 的 `get_subscription_progress` 回傳 SubscriptionProgress，版本為正整數。[authorize、get_progress](../../../apps/api/src/modules/subscriptions/http.py) 核角色與租戶，[Subscriptions.progress](../../../apps/api/src/modules/subscriptions/service.py) 核案件與會員歸屬。作業員可讀角色為 contract_operator、company_acceptor、cms_operator，會員限本人。無 API、RBAC、事件、資料庫、migration、政策或外部系統異動。

## 逐項結果

下表的診斷為未修改的 [#187 腳本](../../diagnostics/ux5-subscription-load-recovery.mjs)，案例序號取自 T 的 13 項 TAP。兩種身分為 contract-operator 與 member-a。Vite 在記憶體建置，JSDOM 真實操作元件，以合成 fetch 回應隔離 HTTP。診斷也依 OpenAPI 驗證進度和 Problem 樣本。

| 情境 | 修正位置與行為 | 修前 → 修後證據 | 限制 |
|---|---|---|---|
| 正常與首次 503 | ProgressPanel 以同一 effect 載入、重查。loading 與失敗不掛 LoadedProgress，成功才顯示來源版本及獨立條件 | B 的 control 兩人均 200→200。recovery 均只有一次 GET、空控制項，報 `No operable retry after first GET 503`。T 的 control、recovery 全過。失敗時僅「重新查詢」，點一次同案 503→200，錯誤消失、原契約連結正確。案例 1、5 又驗 503→503→200 | 不推論待簽或未付款 |
| 後續失敗與恢復 | 依案件、會員模式和授權 fetcher 辨識來源。只保留最後成功載入時間、版本和申辦狀態，標示舊資料。時間為前端讀取成功時點，顯示臺北時區 | R 缺載入中提示。T 案例 2、6 從 v2 草稿重查，等待期間無可用命令，兩次 503 顯示相同時點，200 後只見 v3 已承接、權益尚未開通 | 不作為契約生效時間 |
| 403、404 | 拒絕時清除先前結果，顯示 StatePanel denied。作業員 404 讓出訂閱區給原工作台，會員 404 顯示錯誤及查詢入口 | R 把 403 當一般錯誤。T 案例 3、4、7、8 從成功轉拒絕或查無資料，舊摘要、連結和命令清除，保留原 404 分流 | 驗證 UI 分流，授權仍由伺服器負責 |
| 退回、切案、切身分 | effect cleanup 忽略晚回結果，切換來源或重查即卸載先前表單。matchesApplication 核對案件、版本與狀態欄，拒絕版本倒退 | B、T 的 switch 均只顯示 B 案。R 錯案 200 仍出現表單。T 案例 9–12 驗晚到成功、另一案 503 恢復後原案才回 403、錯案／缺欄／無效版本與同角色換人。案例 13 操作 App 側欄回申辦、開原案、重查中切會員，作業員晚回 200 未蓋掉會員的 403 | 未驗實機版面與焦點 |
| 唯讀及副作用 | 重查只更新查詢次數，客簽及放棄仍由各自命令觸發 | T 診斷每人三個情境共 6 次訂閱 GET，全部 POST 0。回歸逐筆核無 body、Idempotency-Key 或 If-Match，未發出建立申辦、契約、付款、簽署或權益寫入。作業員的 M01／M03 相鄰 GET 另計 | HTTP 邊界計數，未量測持久層或外部供應商 |
| 同版審查與接回 | Antigravity 獨審、GitHub CI、merge 依本卡候選流程記錄 | 交審時待驗，保留 UX5-SUBSCRIPTION 的 `operational_acceptance_sha`、`ux_v5_acceptance_report` | UC-04-A–D、S04.1–3、E2E-01／03／05／07 及 Windows Edge 實機仍待母卡整合驗收 |

## 重跑及退出碼

Node 22.23.5、Vite 8.3.8、React 19.3.1、jsdom 26.1.0、TypeScript 7.0.2、Python 3.12.3。在倉庫根目錄執行。原診斷輸出含 head、工具雜湊、逐次請求、畫面快照和點擊，回歸輸出具名 TAP。

```bash
set -eo pipefail
base=8b5056e836665094cd57529adbe88b3df2d575e4
probe=tests/diagnostics/ux5-subscription-load-recovery.mjs
reg=tests/modules/contracts_entitlements/ux5-progress-load-recovery.test.mjs
git rev-parse HEAD
git diff --check "$base" HEAD
sha256sum "$probe" "$reg"
node --check "$reg"
node "$probe" all
node "$reg"
node --test --test-concurrency=2 --test-reporter=tap "$reg"
git show "afa89621:$reg" | (cd tests/modules/contracts_entitlements && node --input-type=module)
apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --tsBuildInfoFile /dev/null
apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.node.json --tsBuildInfoFile /dev/null
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -p no:cacheprovider --tb=short qa/test_ux_v4_subscriptions.py tests/modules/contracts_entitlements/test_uat.py
npm exec --offline --yes --package=tsx@4.20.6 -- tsx --tsconfig apps/admin/tsconfig.app.json apps/admin/tests/subscriptions.mjs
```

| 實跑版本 | 命令及結果 |
|---|---|
| B | 原診斷 all 退出 1，4 過 2 敗。原稿回歸先複製到指定路徑，產品未改，plain Node 退出 1，0 過 3 敗，均等不到重查 |
| D、R | D 原稿回歸退出 0，3 過。R 擴充案例退出 1，6 過 5 敗，分別缺 loading、denied 及錯案防護 |
| P | all 6 過，原稿 3 過，當版回歸 12 過。兩組 tsc、pytest 30 過、UI-03／04 TestClient 和差異檢查均退出 0。Starlette TestClient 有一則既有 httpx 棄用警告。UI 既有建立、格式驗證與撤回流程另外使用合成 POST，未併入唯讀統計 |
| T | 語法和差異檢查退出 0。all 6 過、原稿回歸 3 過、擴充回歸 plain Node 與 node --test 各 13 過，皆退出 0、無略過。原診斷 SHA256 `00be9206bc69ba38346a1fce300d53acfed03fab4ab5364be8157623cd50026f`，擴充回歸 SHA256 `e9751a7597719d205f1bc4818984cc7e1bbd63ea501876a08c07a82973024ac6` |

本機未啟動服務、瀏覽器或 Docker。TestClient 走程序內呼叫。CI 的模組測試 glob 涵蓋新增回歸，原診斷仍需單獨執行。未以本機通過替代 hosted CI、獨審、合併或外部驗收。
