# UX5-KPI-DEV-5 成本來源證據

接回原卡 UX5-KPI 的 [UC-21-H](../../../docs/ux-v5/text/UC_21.txt) 與
[S21.4](../../../docs/ux-v5/text/S21_4.txt) 服務單位經濟及來源下鑽（/crm/funnel）。
本卡未修改母卡、舊候選或外部專案。正式成本政策仍為 TBD，完整營運驗收未通過。

## 版本與重現

分支 `codex2/ux5-kpi-dev-5`。開工 fetch 後 HEAD 與 origin/dev 都是
`ca89fd8075b9b8302b6e776c6f1e85a732fd9359`。已核對原生 owner 派工與 start，
工作樹只有預置的未追蹤 apps/admin/node_modules 連結，未納入提交。
首次交付，無前輪退修。修正與最小反例為 `1b67872d51eea08b9efc540922013ea593a49385`，
完整程式與專測 head 為 `2cb4db5e18f31748f45dde80280bd5c80374f25d`。
其後只增加本文件，最終 SHA 以 PR head 與原生交接為準。

期間 [2026-12-01, 2027-01-01)，快照 2026-12-12T10:20:00Z。
直接呼叫 AnalyticsService.economics，僅替換 MockFacts 的 labor.evidence.version 為空字串，
基準輸出 complete、4999.99。下列第一條 pytest 在基準加入最小測試後退出 1，
預期 unavailable，實得 complete。修正後第二條退出 0，10 passed。
完整專測第三條退出 0，19 passed。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
t=tests/modules/analytics/test_ux5_cost_source_evidence.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$t"::test_empty_labor_version
python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$t" tests/modules/analytics/test_ux5_cost_completeness.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$t"
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/ qa/test_ux_v4_analytics.py
```

## 驗收對照

以下程式位於 apps/api/src/modules/analytics，測試對照上方 t。
domain.py 的 CostInput.at 選取業務期間，Evidence.at 另驗快照。來源鍵為 module、resource、id。
service.py 的 _source_key 及 _valid_revision 沿用財務驗證，period_costs 在分攤前檢查每筆期間內匯入。
缺證優先於衝突，兩者皆交回空清單及缺口，不讓無效幣別遮蔽獨立帳款。沿用 allocate。

| 觸發與測試 | 修正位置與實測 |
| --- | --- |
| test_empty_labor_version、test_unproven_source、test_missing_document | AnalyticsService.economics 遇空白識別、版本、無文件、時間缺失、無時區或晚一微秒即停止分攤。整體及各鏈成本與貢獻為 null，認列收入保留 5800，三鏈為 600、1800、3400。 |
| test_reversing_disputed_imports | period_costs 檢查同匯入 ID 異文件、異 ID 金額或版本衝突、混入缺證。對調後三個讀取結果相同。 |
| test_cutoff_same_instant | 截止瞬間 UTC 與台北時間重播僅分攤一次。人工 170 與 0 的貢獻各為 4999.99 與 5169.99，下鑽保留有效零成本來源。 |
| test_http_evidence_recovery_permissions_and_tenant_isolation | longhao_platform.http.create_app 及 analytics_router 透過 TestClient 讀 metrics、records、service-economics。MockFacts.metric 與 ModuleFacts._unit_cost 缺證時摘要 unavailable、明細空白、缺口相同。M14 使用合成 CostStatement，先於服務戶核對拒算。恢復 mock 後同快照回復原值。 |
| 同一 HTTP 測試 | finance-operator 成功並驗 OpenAPI 回應，member-a 403、偽造租戶標頭 400、另一租戶財務身分無本戶資料或缺證訊息。前後 M10、M14 repository、audit、outbox 相同。 |

HTTP、event、schema、權限與資料庫結構無變更，無 migration。測試只注入合成來源及身分，
未起服務、未跑瀏覽器或 PG，無畫面修改或真實供應商驗收。Antigravity 獨審、同 SHA 必要 CI 與合併待原生流程記錄。

## 整組回歸

Python 3.12.3 在上述程式 head 執行第四條命令，涵蓋 cost_source_evidence、
cost_completeness、source_cutoff、ledger_source_cutoff、snapshot_consistency 與
qa/test_ux_v4_analytics.py。退出 0，97 passed、0 failed、0 skipped，217.86 秒。
唯一警告為 Starlette TestClient 使用 httpx 的棄用提示。git diff --check 通過。

## PR #289 的 ux5-uat 失敗與隔離試跑

在 `c097b027238a84fa3094d3ca7f8a75092937d219`，GitHub Actions
[run 50555660042 / job 155994383922](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50555660042/job/155994383922)
失敗。以上述 Python 環境執行
`python3 tests/modules/analytics/test_ux5_snapshot_consistency.py </dev/null`
退出 1。pytest 不會執行該檔的 __main__，所以先前 97 passed 未涵蓋這個入口。

`workbench_fixtures` 將 blankVersion、blankId 注入 Replay.economy 的人工成本。
第一個情境在第 162 行就向 AnalyticsService.records 要求已從摘要消失的
guided_member，觸發 404 ANALYTICS_GROUP_NOT_FOUND。既有
test_ux5_cost_completeness.py 已要求失效分層拒絕下鑽。維持正式服務與此斷言。

在同一 SHA 用 Node v22.23.5 的 `node --input-type=module` 從 stdin 載入
ux5-snapshot-consistency.test.mjs，將 import.meta.url 固定為原檔 URI，
將 validator 的 Python 檔案參數換成 `-c` 和記憶體中的同檔內容，僅試改以下兩處：

1. 從 Replay 的變體表移除 blankVersion、blankId，保留 multiCurrency 等其他情境。
2. 在 return fixtures 前各自 deepcopy finance-operator 的 original 回應，挑出
   economics.allocations 中 category 為 labor 的項目，兩份分別把 source.version
   改成單一空格與 source.id 改成空字串。保留完整 overview、records 與 OpenAPI 驗證。

試跑退出 0，75 passed、0 failed、0 skipped。包含空白來源時隱藏成本與貢獻、
保留收入、下鑽原分層及刷新後恢復。此為記憶體診斷，未修改授權外檔案。
待 Supervisor 擴充 write_scopes 後落實，重跑原始 Python 入口、node --test、
pytest 及新 SHA 的 CI。未交審，未合併。

## PR #289 接續修復與兩項 CI 失敗

原分支共同基準仍為 `ca89fd8075b9b8302b6e776c6f1e85a732fd9359`。本輪 fetch 時
origin/dev 為 `c44a74a8701ef60a3271608b1cba25d7db6c3bfe`，未改寫分支。
本機、遠端與 PR 舊 head 均為 `ebfe89190a10fe1276d3600b5af2eb260f16a505`。
[run 50558047228 / job 156001892993](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50558047228/job/156001892993)
的 head、delivery/receipt.json 的 product_sha 和 tool_sha 均為此版本。

### 第 17 步 S08.1 Chrome

下載 [artifact 17337373962](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50558047228/artifacts/17337373962)
核對 delivery/receipt.json SHA256 為
`fd584ae17bb87881f256fc49afc735bd77699f4e211fccdbc1d73722cadcdbc5`，與日誌相同。
delivery.json 顯示 1280、1440 通過，1600 在 publication 階段讀兩次、未記入第一個 step，
截圖為「正在載入發布監控…」。tests/e2e/ux5_uat/delivery.mjs:322 只保存 interaction，
未保留例外堆疊。依下列資料定位第一個不成立的斷言為 visit:161 的
`assert.ok((await request.allHeaders()).authorization === actor.authorization)`。

- 前兩個寬度各有五筆送達 ASGI 的 GET（另一次由瀏覽器中止）。
  delivery-world.json 的 http[10] 是 1600 第一筆，早於 failure 日誌，http[11] 在該日誌後。
- 以 TestClient(create_app(PlatformRuntime.bootstrap())) 匿名 GET
  `/api/v1/publications?limit=50` 得 401 AUTHENTICATION_REQUIRED。依 run.py 的 observe_http
  取 actor、actor_id、etag 均為 null，method 為 GET，path 為上述相對 URL，status 為 401，
  correlation 與回應 body.correlation_id 均用 http[10].correlation。
  receipt.canonical(record) 等於 http[10].sha256
  `46c319ed3f3ce481e26964044a583ea3b66c64515c9caf3362cd4a66b56324d2`（比對退出 0）。
- App.tsx 的 useDevIdentity 非同步載入，moduleReady 可在 identity 仍為 null 時掛載畫面，
  shell/runtime.ts 的 authorizedFetch 此時不加身分。visit:156 依 URL 取首個回應，
  GET 符合第 160 行，匿名請求無法符合第 161 行的 service-agent 身分。
  此為依封存資料還原的啟動時序問題。未修改 S08.1 探針、授權或 App，未在 VM 啟動瀏覽器。

### 第 21 步 KPI DOM

舊版 CI 日誌與本機均顯示 workbench_fixtures:162 的 ANALYTICS_GROUP_NOT_FOUND。
沿用本文件開頭 export 的環境（未設 PYTHONPATH 時無法匯入 qa）。
修復版本 `4c710d8c9ce00c4a9598b470c7a27688b14d23e4` 依上述兩點替換 fixture，
兩份畸形回應各自複製 original。正式服務拒算、test_ux5_cost_completeness.py
的失效分層 404、前端負向斷言與 OpenAPI 驗證均保留。

```bash
python3 tests/modules/analytics/test_ux5_snapshot_consistency.py </dev/null
node --test --test-name-pattern='allocation basis: blank(Version|Id)' tests/modules/analytics/ux5-snapshot-consistency.test.mjs
node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
```

Python 入口由退出 1 變為 0。Node v22.23.5 兩條皆退出 0，具名 2/2，
完整 75/75（第 54、55 項為 blankVersion、blankId），無跳過。

同版 Python 3.12.3 合併執行回歸時中斷（退出 143），拆開重跑如下。
兩組皆退出 0，合計 97 passed、0 failed、0 skipped，僅既有 Starlette 棄用警告。

```bash
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/     # 75 passed, 106.96s
python3 -m pytest -q -p no:cacheprovider --tb=short -rs qa/test_ux_v4_analytics.py  # 22 passed, 151.33s
```

本輪只變更 fixture 及本文件。git diff --check 通過。含文件的 PR head、
必要 CI 及 Antigravity 獨審以原生狀態與 PR #289 同 SHA 記錄為準。

## PR #289 第 17 步身分時序修正（接回 UX5-KPI）

依本輪 Supervisor 擴列的 App 範圍接續
`3b708453ed4576398eb4cdd7a1e75f27429e9c4f`。該版 run 50564124998 /
job 156021127314 第 17 步 S08.1 失敗，artifact 17340224523 的首筆符合匿名 401，
第 21 步 1283/1283 通過。正常合併 dev
`210a146684b0a8039736677f3271baf5b0d871bc` 得
`b8a2e9cf99b6387e19875f01b7bea6446f0fccbf`，App 與原版一致。
以下 JS 測試使用 Node v22.23.5、Vite 打包正式 App、jsdom 及合成 HTTP，
不啟動伺服器。先跑前兩個延遲案例，再補失敗與恢復。

| 情境 | 正式路徑及修復 | 前後實測 |
| --- | --- | --- |
| readiness 先完成，身分回應暫停 | receipt.py S08.1 → App → UI-17 PublicationScreen → FetchM08Api.listPublications。App 統一在身分可用後才掛載，仍保留 moduleReady | b8a2e9cf 首筆 /api/v1/publications?limit=50 授權為 null。19b219cb 起等待期間零讀取 |
| /work 同時序 | shell/workbench.tsx Workbench 的 effect 已有空身分保護。改由 App 在掛載前顯示確認身分 | 舊版零讀取但已顯示「正在載入我的工作」。兩項舊版皆失敗，19b219cb 兩項通過 |
| 503、404、空陣列、空白授權 | useDevIdentity 以 undefined 表示等待，無法解析時 StatePanel 顯示 IDENTITY_UNAVAILABLE，可重試。忽略已取消回應 | 19b219cb 過濾壞列後會誤選 admin，兩頁皆重現。7a755679 改為拒用畸形清單，10/10 通過 |
| 恢復、換人 | shell/runtime.ts 的 authorizedFetch 沿用所選 key 對應的 authorization，未改預設選擇規則、角色政策或 delivery.mjs:156–161 | 兩頁重試等待時仍零業務請求，第一筆即 service-agent，切換後下一筆即 sales |
| 既有會員畫面 | 7a755679 額外要求 actor_id 造成 ux5-source-draft-retention「a newer list」單測退出 1。43b2f981 移除該限制，檢查 key、authorization 與 roles 陣列 | 保留原身分服務與伺服器授權。未改 fixture、API、事件、資料表或 migration |

本輪重跑（沿用文首 export，Python 3.12.3）。程式 head
`43b2f981b05ff5c236039d483c7aff4ed76721ca` 後只補本文件。
自 b8a2e9cf 起 Python 原始碼與測試均未變。

```bash
node --test tests/modules/analytics/ux5-identity-readiness.test.mjs
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/ qa/test_ux_v4_analytics.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/e2e/ux5_uat/test_delivery.py tests/e2e/ux5_uat/test_service.py::test_mounted_service_app
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/e2e/ux5_uat/test_{delivery,service}.py -k mounted
npm run build --prefix apps/admin
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs tests/modules/member_portfolio/ux5-*.test.mjs
```

- build 退出 0，Vite 有大於 500 kB 的 chunk 提示。Node 合併回歸 206/206，退出 0，無跳過，含身分 10、snapshot 75 及會員頁 121。
- 分析及 QA 共 97 passed，退出 0，含成本缺證、完整性、兩組財務截止、snapshot 與 HTTP 隔離。發布及客服組 83 passed，退出 0（7a755679 啟動）。43b2f981 再選兩個 mounted App 測試 2 passed、145 deselected，退出 0。Python 各組無跳過，均有既有 Starlette 棄用提示。
- git diff --check 通過。PR #289 最終 SHA 與 hosted 第 17、21 步由同版 GitHub run 記錄。VM 未執行瀏覽器。送審須待 UX5-DELIVERY-DEV-6 原生交接完成或槽位釋出。獨審、CI、合併、原卡政策與營運驗收均不可由上述本機結果代替。

### 第 21 步既有交付頁無身分恢復

PR #289 `787780a5097768ba4a8aa84ab0979f2fb622d5c1` 的 run 50567974574
通過 contracts、database 及 ux5-uat job 156033049366 第 17 步。第 21 步
1292/1293，唯一失敗 #799，legendflow_delivery/ux5-document-reload-recovery.test.mjs:205。
tab.load 在身分端點回 404 後等待 .screen 內的失敗狀態。舊版提示在容器外，
正式 main.tsx 打包後下列第一條同樣退出 1。修正版
`e7f3a26a9cebd6bcc55d1b907bfcc05d121e5f05` 將等待與錯誤 StatePanel 放在
.screen 內，未掛載業務元件。新專測也限定容器，既有交付測試與探針不變。
原命令轉為 1/1 通過，含未授權時隱藏命令、原身分回來後保留待查命令且沒有重送。

```bash
node --test --test-name-pattern='missing original' tests/modules/legendflow_delivery/ux5-document-reload-recovery.test.mjs
npm run build --prefix apps/admin
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs tests/modules/legendflow_delivery/ux5-*.test.mjs tests/modules/member_portfolio/ux5-*.test.mjs
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/ qa/test_ux_v4_analytics.py tests/e2e/ux5_uat/test_delivery.py::test_mounted_delivery_app tests/e2e/ux5_uat/test_service.py::test_mounted_service_app
```

沿用文首 export。修復後四條皆退出 0，build 成功，Node 233/233，
Python 99/99，零跳過，提示同上。git diff --check 通過。後續僅本文件變更，
新 head 仍須同版重驗 hosted CI 及獨審。
