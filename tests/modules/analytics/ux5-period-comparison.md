# UX5-KPI-DEV-6 ｜ S21.4 期間對照

接回 [UX5-KPI](../../../project/ux-v5-workpackets/UX5-KPI.md) 的 W01、W02、W04，[UC-21-H](../../../docs/ux-v5/text/UC_21.txt) 步驟 1–3、5 的比較與來源查核，以及 [S21.4](../../../docs/ux-v5/text/S21_4.txt) 的 N01 比較操作、E01 和 E02。可檢視差異，沒有能力排名、因果推論或改善工作寫入。未改母卡、其候選、訂閱草稿或任何外部專案。

## 實際入口與基準

- 分支 `codex/ux5-kpi-dev-6`。開工 `git fetch origin` 後 HEAD、origin/dev 與本次差異基準均為 `3d12389022f686350618fd5f19bc7afb23fd6c5c`。已有指定工作樹，無舊候選、PR 或本卡退修。預置的 apps/admin/node_modules 連結未提交。後續 origin/dev 到 `bc4839f69c130f21815aeb50555676d946c53f7b`，#290 改 M11 歸屬，核對 operations.tsx 的 FunnelScreen 和 SalesFunnel 均未變動。
- 五次交付依序為 [#165 快照、權限與成本勾稽](ux5-snapshot-evidence.md)、[#196 合成清冊缺類](ux5-cost-completeness.md)、[#261 指標原件截止](ux5-source-cutoff.md)、[#287 財務原件截止](ux5-ledger-source-cutoff.md)、[#289 成本原件與登入就緒](ux5-cost-source-evidence.md)。前五次都保留單一期別查詢。本次將其核對流程用於兩個期間。
- [App.tsx](../../../apps/admin/src/App.tsx) 經身分與路徑決定畫面實例，借用同身分的 authorizedFetch。UI-21 `#/crm/funnel` 的 [FunnelScreen、SalesFunnel](../../../apps/admin/src/screens/operations.tsx) 和 UI-30 `#/finance/revenue` 的 [FinanceRevenueScreen](../../../apps/admin/src/screens/finance.tsx) 均傳入原 fetcher，外部 props 不變。兩個入口自動取得相同功能。
- [AnalyticsWorkbench.tsx](../../../apps/admin/src/features/analytics/AnalyticsWorkbench.tsx) 的 Results 呼叫共用 usePeriod、useAnalytics、useDrill。分析起迄必填。選填基準起迄後按「比較同口徑群組」，可「清除基準」後套用單期。變更草稿即移除舊結果。每次套用或摘要重試都重新取分析快照，財務／原件重試仍綁原期。保留原 checkCosts、costConflict 與 ServiceEconomics。
- [AnalyticsComparison.tsx](../../../apps/admin/src/features/analytics/AnalyticsComparison.tsx) 共用 Value、Source、MetricRows 及狀態與金額顯示。兩期表按指標 ID 及完整分層鍵取聯集。每期可依權限展開原件，財會另見各自收入、退款、全部成本、關帳和分攤。差額為分析期減基準期，比率用百分點，時間用分鐘。[analytics.css](../../../apps/admin/src/features/analytics/analytics.css) 沿用後台 token，表格可橫捲，窄版兩期明細改單欄。
- [操作測試](ux5-period-comparison.test.mjs) 及本文件為另外兩個變更檔。程式與測試最後提交為 `9eb6468b69e335f048749b024f7bec88cdc26406`。後續僅本文件。正式候選完整 SHA 取同一 PR 的 head 與 UX5-KPI-DEV-6 的 candidate_sha，另由 CI revisions.txt 核對 checkout。提交本文件的版本不在文件內自引。

## 唯讀契約與可比邊界

依 [OpenAPI](../../../api/openapi.yaml) 的 AnalyticsOverview、AnalyticsRecordResult、AnalyticsEconomics 及 [M14 路由](../../../apps/api/src/modules/analytics/http.py)。僅 GET `/api/v1/analytics/metrics`、`service-economics` 與 `metrics/{metric_id}/records`。參數限 period_start、period_end、mode、as_of 和下鑽使用的 group、offset。由伺服器解析租戶、使用者與職權，can_view_economics、can_drill 分別控制讀取。無新增業務命令、API、事件、資料表或 migration。

- 兩期依 Asia/Taipei 半開日期各 1–366 天。第一份摘要選定 as_of，基準期沿用同一瞬間。各期子查詢再核對自身模式、期間、快照到微秒、metric_version，下鑽另驗指標、source_version、分層和原件截止時間。拒絕的回應不提供子查詢。
- 對期間口徑採保守顯示條件，快照須已涵蓋兩期，天數相同或同數完整曆月才列差額。逐列還須版本、來源、公式、單位、分母定義可核對，狀態完整、無缺口、觀測與分母為正、明確零待結果，且數值與分子分母符合 [decimal_wire](../../../apps/api/src/modules/analytics/domain.py) 的六位小數精度。用 BigInt 表示百萬分之一單位，分攤另以整數分勾稽。缺值顯示「—」或具體原因，保留來源明示的零。
- [AnalyticsService.view、summarize](../../../apps/api/src/modules/analytics/service.py) 判定門檻與缺口。[ModuleFacts._assigned](../../../apps/api/src/modules/analytics/module_facts.py) 逐筆核對核准規則、成熟日及有效指派。只有這個來源提供的同來源升級及規則成功分層才有足夠成熟依據。保留 [cohort_key](../../../apps/api/src/modules/crm/source_policy.py) 的來源、方案與版本、規則號、指派月、客群、活動。逐期核對分層觀測與待結果加總，成熟分母等於該組全部指派，拒絕與未接觸仍在原分母。不同月份鍵不重組。續約、推薦或合成群組無從核定相同成熟條件時只展示原值。
- 現有財務 policy_state 僅允許 TBD。清冊版本、合成關帳及相同幣別均無法證明政策相同，故不列成本或貢獻差額。未改財會計算，按來源分欄保留認列、實收、預收、退款、成本與貢獻，無權或缺少來源時不補值。未新增正式成本提供端、固定報價實績、政策核定或改善責任／觀察期流程。

## 逐項驗證

下表「專測」為本文所連 Node 測試。使用正式 App、表單及 React 行為，jsdom 模擬 DOM，HTTP 邊界提供合成身分和測試回應。UI-30 另以兩筆合成匯入走正式 ModuleFacts._reconciliation、AnalyticsService 及 OpenAPI 驗證。未連真實供應商。

| 觸發條件／驗收 | 程式位置與實際結果 | 執行證據與限制 |
| --- | --- | --- |
| 正式入口只留最後一次查詢 | 基準版依次選 12/1–8、12/8–15，第二次只剩 80%。Results 改為同列 8/10、3/5、+20 個百分點，並列兩份來源與快照 | 首兩例由失敗轉成功。專測 two successive queries、UI-30 另驗 13 項、兩期各三種 schema 及來源連結 |
| 只對可證明的資料計算差額 | periodGap、evidenceGap、populationMatches、matureAssignments。期末前一微秒、不同天數、欄位不明、門檻不足、指派缺筆都停算。剛到台北期末、完整曆月、反向與明確零值可算 | 專測 elapsed、exact Taipei、aligned M10、without regrouping、reordered metrics、complete-looking、placeholder。含 -0.000002 分鐘 |
| 漂移、待結果與無權 | snapshotMismatch 拒絕異模式、日期、時區與快照。difference 標出版本、口徑及待結果，保留原缺口。403 清除該期回應，不帶出受限明細 | 專測 no delta、baseline rejects、pending baseline、403/503。重試取得新快照 |
| 身分、期間、模式及亂序 | Results 按查詢輪次重掛，useAnalytics 取消舊讀取。即使重用 URL 或舊請求忽略取消，延遲成功、失敗及財務拒絕均無法覆寫 | 專測 period edit、identity change、changing mode、late financial denial。斷言 GET 與身分，無業務寫入 |
| 保留分母、來源下鑽與成本 | DrillRecords 各期單獨讀回，保留拒絕及未接觸。財務缺類、分攤不平、403、晚到、版本與分子衝突時停止採信，退款 9,007,199,254,740,993.01 保留至分 | 專測 per-period financial、aligned M10、UI-30，另跑原快照與成本回歸 |
| 同候選獨審、CI 與繁中畫面 | Codex 撰寫。Antigravity 只獨審最終候選。既有 ux5-uat 在同一 checkout 以 Chrome 操作正式表單，另存合成傳輸的正常及版本漂移兩個畫面 | 尚待 hosted 實跑與獨審。VM 未起服務、瀏覽器、Docker 或 PG，未把 DOM 或排隊當畫面驗收 |

## 指令與結果

Python 3.12.3、Node 22.23.5。以下為工作樹根目錄命令，XML 輸出採臨時目錄。測試與建置輸出以本表保留實跑數。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
TMPDIR=$(mktemp -d)
f=tests/modules/analytics/ux5-period-comparison.test.mjs
node --test "$f"
node --test --test-name-pattern='UI-30' "$f"
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics qa/test_ux_v4_analytics.py qa/test_ux_v4_uat.py tests/e2e/ux5_uat/test_analytics.py --junitxml="$TMPDIR/analytics.xml"
npm run build --prefix apps/admin
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
ANALYTICS_TODAY=2027-01-15 node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
git diff --check origin/dev...HEAD
```

| 版本與指令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| 3d123890 加首兩例（保存於 aea25e63），專測，缺基準輸入 | 0 | 2 | 0 | 1 |
| 7fba7369 程式，首兩例 | 2 | 0 | 0 | 0 |
| 7fba7369 加期末等專測，快照差一微秒誤算 | 28 | 1 | 0 | 1 |
| 7488d0b8 程式，含剛到期與不同曆月 | 30 | 0 | 0 | 0 |
| 加財務測試，過早計入初始整月 GET | 36 | 7 | 0 | 1 |
| 25d16751 程式，等待開頁財務完成後再數兩期 GET | 44 | 0 | 0 | 0 |
| 25d16751 加 placeholder、complete-looking、late financial denial 三例，前兩例誤算 | 1 | 2 | 0 | 1 |
| 32d78212 程式，含上列三例 | 47 | 0 | 0 | 0 |
| 9eb6468b 新增 UI-30 窄測 | 1 | 0 | 0 | 0 |
| 7fba73699712e0e0db30f76c7f390cee0e30216b，Python，383.07 秒 | 152 | 0 | 0 | 0 |
| 9eb6468b，Node 全組，44.18 秒 | 133 | 0 | 0 | 0 |
| 9eb6468b，Node 全組含原快照跨月，32.78 秒 | 133 | 0 | 0 | 0 |

- Python 的 XML 有 0 errors、0 failures、0 skipped。分析模組 75、UX4 analytics 22、UX4 UAT 1、S21.4 離線入口及收據 54。其後 Python、契約與後端無差異。Starlette TestClient 使用 httpx 有一則棄用提醒。
- Node 每輪為本專測 48、原快照 75、身分 10。兩輪 TAP 均為 0 cancelled、0 skipped、0 todo。跨月環境值由既有快照測試讀取，新專測明選固定日期。建置使用 32d78212cf02cef2480f5106f804d2bcf1716cc5 的 admin 內容，之後 admin 無異動。tsc 與 Vite 8.3.8 退出 0，Vite 提醒主 JS 983.93 kB 超過 500 kB。差異空白檢查退出 0。
- 同版 GitHub Actions 由 [ci.yml](../../../.github/workflows/ci.yml) 的 ux5-uat 執行。核對 revisions.txt 的 expected 和 checkout、DOM 測試與上傳步驟，取 `ux5-uat-<run_id>-<attempt>` 下的 `pair/analytics-comparison/work-period-{comparable,version}-1440.png` 及 `effects-period.json` 核對 SHA、GET 及零寫入。僅 hosted 額外註冊該測試，1440×900、zh-TW，遮住身分選單，未改 CI 或原 S21.4 收據。既有 `analytics/analytics-*-1440.png` 是單期回歸。此處列出預期取證位置，未在本機宣告通過。
- 原卡的改善工作、外部驗收、合併後 operational_acceptance_sha 與 ux_v5_acceptance_report 仍須原流程處理。獨審、同版 CI 和合併以 candidate lifecycle 實際回寫為準。
