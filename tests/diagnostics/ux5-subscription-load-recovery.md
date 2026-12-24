# UX5-SUBSCRIPTION-DEV｜首次載入失敗後無法重查

**修前結論**　從正式 App 開啟申辦 A，首次進度 GET 回 503 後，契約作業員與會員都只見錯誤，沒有可操作的重查入口。兩者都停在一次 GET。首次成功時，同一入口可按「重新查詢」取得第二次 200。切案對照中，A 晚回沒有蓋掉 B。

本診斷接回 [UX5-SUBSCRIPTION 的 W01](../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 與 [S04.1「資料載入錯誤」](../../docs/ux-v5/text/S04_1.txt)。原卡、原候選與產品程式均未修改。

## 版本與重跑

- 固定產品基準及開工時的 `origin/dev` 為 `c80cd53d85c7afd5c504877590446c9b415e410b`。核對遠端分支、開啟中的 PR 和原卡，未見同範圍新候選。既有 UX4 訂閱 [#71](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/71) 候選為 `80fa5fd113109afd4089005d0e5730b910e2e4b8`，合併為 `8b10394d6412afa239a148e10d076c04565c6c02`。
- [診斷工具](ux5-subscription-load-recovery.mjs) 的可重現檢查點為 `a69f69d041b0cf44d4b908ced9545c59da97440d`，SHA-256 為 `00be9206bc69ba38346a1fce300d53acfed03fab4ab5364be8157623cd50026f`。下列各模式已在此版本分別執行。
- 含本報告的完整交審 SHA 記在[本分支 PR 報告](https://github.com/ajoe734/longhao-advisory-ops-platform/pulls?q=is%3Apr+head%3Acodex%2Fux5-subscription-dev)及同次 handoff 的 `CANDIDATE_SHA`。診斷每次首行也印出執行時的完整 `head` 與工具 `sha256`。核對時使用乾淨的候選版本，檢查點與合併版各自列帳。

從倉庫根目錄執行。實測 Node 22.23.5、Vite 8.3.8、React 19.3.1、jsdom 26.1.0、Python 3.12.3。沿用 `apps/admin` 的依賴及 `requirements-dev.txt` 的 PyYAML、jsonschema。無需啟動服務。

```bash
probe=tests/diagnostics/ux5-subscription-load-recovery.mjs
git rev-parse HEAD
sha256sum "$probe"
node --check "$probe"
node "$probe" control
node "$probe" recovery
node "$probe" switch
node "$probe" all
```

每條命令獨立看退出碼。省略模式等同 `all`，任一行為失敗仍會繼續跑其餘情境。**0** 代表所選斷言通過，**1** 代表產品行為未符合，**2** 代表工具、掛載或 fixture 有誤，不能當成重現。修正產品後用原命令重跑，四個模式都應退出 0。

## 修前操作證據

兩個合成身分各自從 `/admin/?as=<key>#/applications/<id>` 開新文件。訂閱 GET 路徑為 `/api/v1/subscriptions/applications/<id>`。畫面沒有直接印出申辦 ID，故以回應特有的原契約連結文字和 `#/contracts/<原契約 ID>` 共同辨別顯示案件，另核對當前路由。

| 案件 | 申辦 ID | 原契約 ID |
|---|---|---|
| A | `00000000-0000-4000-8000-000000000001` | `00000000-0000-4000-8000-000000000101` |
| B | `00000000-0000-4000-8000-000000000002` | `00000000-0000-4000-8000-000000000102` |

| 情境 | 每個身分的訂閱 GET | 實際控制項、操作與顯示案件 | 全部 POST | 退出碼 |
|---|---|---|---|---|
| `control` 正常對照 | A 200 → A 200，共 2 次 | 首次顯示 A，按一次「重新查詢」，仍只顯示 A，無訂閱錯誤 | 0 | 0 |
| `recovery` 首次失敗 | A 503，共 1 次 | `subscription_unavailable` 警示，沒有顯示案件，控制項與點擊紀錄均為空。無法觸發第二次 GET | 0 | 1 |
| `switch` 延遲切案 | A、B 各 1 次，B 200 先回、A 200 後回 | 凍結 A 的回應，在同一 App 改 hash 到 B。確認只顯示 B 才放行 A，待畫面更新後仍只顯示 B | 0 | 0 |
| `all` | 每人共 5 次 | 兩個正常對照與兩個切案通過，兩個首次失敗情境均報 `No operable retry after first GET 503` | 0 | 1 |

成功畫面的 `contract-operator` 可重查、開原契約連結，`member-a` 另有「建立契約客簽」與「放棄本次申辦」。只點重查。首次失敗時，工具會尋找可操作的「重新查詢」、「重新載入」或「重試」，若有就真實點擊，要求同一路徑再 GET 一次、回 200、顯示 A 並清除錯誤。出現寫入即失敗。輸出保留逐次請求、回應次序、畫面快照、點擊及 POST 數，不記授權標頭。

每份文件另 GET `/internal/platform/dev-identities` 與 `/health/ready` 各一次。作業員的 `AcceptanceScreen` 每案另 GET `/api/v1/applications/<id>` 和該路徑下的 `/suitability-assessments` 各一次，依 [RBAC](../../config/rbac-matrix.csv) 模擬 403。這兩個相鄰查詢不計入訂閱 GET。會員不掛載此工作台。

**初始化負向對照**　下列命令只在該程序清空合成身分清單。實測顯示 `SETUP / FIXTURE ERROR Identity did not mount`，訂閱 GET 0、POST 0，退出 2。

```bash
node --input-type=module -e '
  const respond = Response.json
  Response.json = (body, init) => respond(body.items ? {items: []} : body, init)
  await import("./tests/diagnostics/ux5-subscription-load-recovery.mjs")
'
```

## 正式呼叫端與最小修正範圍

1. 依既有 [Vite 記憶體測試](../modules/matching/ux5-document-reload-recovery.test.mjs) 以 `write: false` 建置 [main.tsx](../../apps/admin/src/main.tsx)。[App](../../apps/admin/src/App.tsx) 選取身分、建立 `authorizedFetch`，由 `matchScreen` 解析 `/applications/:id`，經 `SCREENS["UI-04"]` 掛載 [SubscriptionApplicationScreen](../../apps/admin/src/screens/subscriptions.tsx)。以身分與案件區隔元件，傳入 `id`、`fetcher`、`member`。只替換 HTTP 回應。
2. [ProgressPanel](../../apps/admin/src/features/subscriptions/ProgressPanel.tsx) 的 effect 清空進度並呼叫 [request](../../apps/admin/src/features/subscriptions/api.ts)。首次 503 只設 `error`，`progress` 仍空，`if (!progress)` 提前返回 `ActionError`，觸發 `setReload` 的按鈕在返回點之後。正常對照證實此按鈕可重查。
3. 原卡修正時，讓初載、失敗、重查與成功共用同一查詢生命週期，移除阻斷恢復的提前返回。讓錯誤狀態能重查，只有具備可信進度時才呈現資料與可用命令。無法確認時勿推論待簽或未付款，已有成功資料時依 S04.1 保留最後成功時點。保留舊請求失效處理、作業員 404 分流及會員限制，同步核對正式呼叫端的 key、切案與切換身分行為。
4. [get_progress](../../apps/api/src/modules/subscriptions/http.py) 驗證身分與角色，[progress](../../apps/api/src/modules/subscriptions/service.py) 依租戶、申辦及會員歸屬取資料。工具先按 [OpenAPI](../../api/openapi.yaml) 驗證 `SubscriptionProgress` 與 `Problem`，再核對合成授權標頭。本次沒有變更 API、事件、資料表、migration、政策、CI 或 lockfile。合成回應只驗前端流程。

## 相關回歸與待驗

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q -p no:cacheprovider --tb=short qa/test_ux_v4_subscriptions.py tests/modules/contracts_entitlements/test_uat.py
npm exec --offline --yes --package=tsx@4.20.6 -- tsx --tsconfig apps/admin/tsconfig.app.json apps/admin/tests/subscriptions.mjs
git diff --check c80cd53d85c7afd5c504877590446c9b415e410b HEAD
```

- 語法、差異檢查及兩組回歸均退出 0。pytest 30 項通過，Starlette TestClient 有一則 httpx 棄用警告。UI-03/04 透過現有 TestClient 測試建立、欄位錯誤與撤回，使用已快取的 tsx。其合成命令與本診斷的零寫入統計分開。
- 產品修正版尚未交付。Claude 獨審、同候選 CI、合併依原流程記錄，作者不代審。現有 CI 未自動執行本診斷，請依上表另核對退出碼。
- 共享檔修復、完整 UC-04、Windows 瀏覽器、外部驗收及合併後驗證仍由原卡處理。本次未啟動服務、瀏覽器、資料庫或外部整合。
