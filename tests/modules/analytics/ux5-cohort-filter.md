# UX5-KPI-DEV-7｜S21.4 指派群組檢視

接回 [UX5-KPI](../../../project/ux-v5-workpackets/UX5-KPI.md) 的 UC-21-H 步驟 1–2、W01 來源下鑽與 W02 完整指派母體。沿用 [DEV-6](ux5-period-comparison.md) 的兩期查詢。母卡候選、改善工作、成本政策、正式來源與外部驗收均維持原範圍。

## 版本與入口

- 起始 origin/dev 為 `1b9bacc79ac6006367554e972e85e7e1a9e218c6`，已核對包含 #295 `6969e93952db2bc0627cd098080f2f09a8257c5f`。後續 dev 的 `31a95834be9a5292f06addfdc91258c7db8b7ce0` 僅改服務受理及其測試與證據，保留本分支歷史。
- 程式及測試提交 `417ad353fd9f68b978b4cfdecd0949ea1fca25ab`。後續只補本文，完整候選以 UX5-KPI-DEV-7 的 candidate_sha 與 PR head 核對。無前輪退修。
- App.tsx 依 identity.key 與位置重掛畫面，operations.tsx 的 UI-21 /crm/funnel 與 finance.tsx 的 UI-30 /finance/revenue 共用 [AnalyticsWorkbench.Results](../../../apps/admin/src/features/analytics/AnalyticsWorkbench.tsx)。每次套用或重試重建 Results。群組選單在查詢表單外，沿用 analytics-controls。變更群組關閉兩期舊下鑽。
- [AnalyticsCohortFilter.tsx](../../../apps/admin/src/features/analytics/AnalyticsCohortFilter.tsx) 依 crm/source_policy.py 的 cohort_key 與 analytics/module_facts.py 的 _assigned 驗證 module_data、m10-source-generation-v1、同來源升級或規則成功率、來源範圍、方案@版本、正整數規則字串、期內指派月、客群、活動。沿用分層指標的判準。採保守顯示，指派指標須 can_drill 為真且指標及群組均未受限才顯示群組，僅有摘要權保留總體。未知格式提示不可判讀，未選取時保留授權原值。
- [AnalyticsComparison.tsx](../../../apps/admin/src/features/analytics/AnalyticsComparison.tsx) 的 MetricRows 與 AnalyticsComparison 共用 readableGroups 和 view.visible。indexRows 以完整指標執行 populationMatches，difference 先核對原值、期間、成熟度與成本條件，才決定顯示哪些列與儲存格。財務及非指派群組不套用指派條件。原 checkCosts、costConflict 和 useDrill 不變。
- 沿用 OpenAPI AnalyticsMetric、AnalyticsGroup、AnalyticsRecordResult 和原 GET 查詢。沒有新增參數、命令、事件、migration 或正式設定。回退只需撤回前端變更。未改共享契約、訂閱草稿、外部專案或財會計算。

## [正式 App 操作測試](ux5-cohort-filter.test.mjs)

Vite 在記憶體編譯 src/main.tsx，jsdom 操作正式 React 表單，身分和 HTTP 回應為合成資料。每例逐筆核對 GET 與 analytics 請求身分，業務寫入 0 次。篩選及清除亦驗證請求數不變。

| 情境 | 驗證與結果 |
| --- | --- |
| UI-21、UI-30 原本只有分層文字 | 基準加最小測試後，兩頁載入兩組原值仍缺 source 選單。修正後兩頁可交叉選來源、含版本方案及原規則號，無符合時仍見總體，清除恢復。 |
| 不合併鍵與單邊缺組 | UI-30 uses the union 保留四筆不同月、客群、活動的原鍵，僅基準期有的方案仍可選，標出分析期缺組。 |
| 隱藏列缺筆、拒絕、未接觸、待結果 | UI-21 checks even hidden assignments 三例。完整母體 8 筆待 1，成熟群組 1/4，含拒絕、未接觸，另組 1/3 待 1。兩期各以原六欄 group、期間及 as_of 下鑽。即使藏起異常組，觀測或待結果不平仍不列差額。 |
| 無權、格式錯誤與跨身分亂序 | restricted、summary only、unknown keys 與 identity change 覆蓋受限指標、受限群組、錯誤版本、欄數、空白、規則、月份和身分切換。取消後晚到的舊基準不會恢復選項。 |
| 同鍵但基準期版本不明 | 開發提交 `156f066db33029a2a3a731faa0455f1b2b66041a` 加 identical key 案例曾顯示 25% 和下鑽。修正後分別檢查兩格，該格不可判讀，差額保留版本不同的原因。 |
| 獨審及必要 CI | 交由 Antigravity 只審本卡候選，資格與容量由原生流程再核。待同 SHA 審查及 hosted CI。VM 未啟動服務、瀏覽器、PG 或 Docker，未驗證視覺截圖或實際供應商。 |

## 實跑紀錄

Node 22.23.5，工作樹根目錄。首兩例保存在 `1fbde6eb763509a0617db9a454e8964f5be6b8df`。專測已包含於全套數量。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
f=tests/modules/analytics/ux5-cohort-filter.test.mjs
node --test "$f"
node --test --test-name-pattern='identical key' "$f"
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
npm run build --prefix apps/admin
git diff --check origin/dev...HEAD
```

| 版本與命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| 基準加最小專測 | 0 | 2 | 0 | 1 |
| 156f066d 首兩例 | 2 | 0 | 0 | 0 |
| 156f066d 加 identical key 單例 | 0 | 1 | 0 | 1 |
| 417ad353 專測 | 11 | 0 | 0 | 0 |
| 417ad353 analytics Node 全套 | 144 | 0 | 0 | 0 |

417ad353 的 admin build、git diff --check 均退出 0。Vite 提醒主 JS 壓縮前 minified 大小 988.88 kB，超過 500 kB 提示門檻。
