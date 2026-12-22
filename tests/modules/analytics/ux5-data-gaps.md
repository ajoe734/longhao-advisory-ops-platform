# UX5-KPI-DEV-8｜S21.4 查資料缺口

接回 [UX5-KPI](../../../project/ux-v5-workpackets/UX5-KPI.md) 的 UC-21-H、W01 來源及樣本、W02 完整母體與 W04 成本缺證。承接 [DEV-6 雙期](ux5-period-comparison.md) 和 [DEV-7 群組](ux5-cohort-filter.md)。母卡候選、正式來源接線、改善責任、制度核定及外部驗收均保留。無前輪退修。

## 版本及重現

- 正常 fetch 後 origin/dev 與起點同為 `d4525bf5cbbc57534201f7051b04a41d9986dcd2`。獨立分支 `codex2/ux5-kpi-dev-8`。
- `1d232395d53d517ed7a6cda20eed227d81f812de` 只加入兩例最小重現。原版兩頁均已取得表格，均在「缺少查資料缺口入口」失敗。於該提交以專測命令可重現。
- `8af679f74d1e9d8bbfdfc380950ae3fb51ebe84f` 首次修正雙入口。程式及測試 head 為 `ac55967a552df43b220ddb1b661fa278ad2c445e`，其後只補本文。最終完整 SHA 以本卡 handoff 的 candidate_sha、同分支遠端與 PR head 交叉核對。

## 驗收對照

[正式 App 測試](ux5-data-gaps.test.mjs) 由 Vite 記憶體編譯 src/main.tsx，在 jsdom 操作實際元件。合成身分、健康檢查及 HTTP 回應，逐例核對 analytics 的身分與 GET。App.tsx 按 identity.key 和位置重掛。operations.tsx 的 FunnelScreen 及 SalesFunnel、finance.tsx 的收入頁均掛載同一 AnalyticsWorkbench。

| 觸發情境 | 原始碼與修正 | 驗證結果與限制 |
| --- | --- | --- |
| UI-21 /crm/funnel 與 UI-30 /finance/revenue 無入口 | [AnalyticsWorkbench.Results](../../../apps/admin/src/features/analytics/AnalyticsWorkbench.tsx) 掛載 [AnalyticsDataGaps](../../../apps/admin/src/features/analytics/AnalyticsDataGaps.tsx)，沿用 analytics-controls 與 analytics-periods，原生按鈕控制同頁唯讀區 | 兩例由失敗轉通過。開關不增加請求。keyboard 案驗證展開、關閉鍵焦點、Escape 與返回。jsdom 手動補 Enter 預設 click，真鍵盤與縮放待 Windows |
| 雙期與單側失敗 | PeriodHeading、PeriodGaps 取各期已驗證回應的期間、時區、as_of、metric_version、指標來源版本。失敗僅列查詢期間與狀態 | keyboard 案核對不同來源版本。baseline failed / revoked 分辨 503、403，保留分析期。analysis failure 案無快照時基準不送 |
| 未成熟、樣本不足、來源缺漏、成本不完整 | [AnalyticsComparison.evidence](../../../apps/admin/src/features/analytics/AnalyticsComparison.tsx) 共用 metricState、sampleGap 與首因順序。逐筆保留原 gaps 含同文重複項。依 analytics/service.py summarize，來源問題可使數值皆空，不能逕推樣本少。usePeriod 共用 checkCosts、costConflict 及 summarizeEconomics | keyboard、missing source、authorized finance 案驗證待結果、門檻、零分母、缺版本、成本缺類及下鑽原文。NA 不補零，收合明細即移除該頁缺口。無新增責任人或核准狀態 |
| 權限、清除與過期回應 | indexRows 經 readableGroups 與 cohortView.visible，財務取 can_view_economics，明細僅用目前 selection。未增加 API。沿用 useAnalytics 的 abort、scope 及 Results 查詢輪次 | cohort filtering、baseline、identity switch 案驗證受限列及僅摘要權、篩選與清除、切身分後舊基準即使回覆可讀財務仍不顯示、不追讀 |
| 母體、分母與判決 | populationMatches 仍先核完整母體，difference 使用 evidence.reason，開關只改本地展開狀態 | keyboard 案核對開關前中後比較表、8 / 10 與不可比原因。cohort 案篩選仍保留觀測 6 待結果 3。既有比較與群組套件一併通過 |
| 獨審與同版 CI | 交 Antigravity 審查最終 handoff SHA | 待 reviewer 與 GitHub bus 收錄，未代行 CI、合併或母卡驗收 |

沿用 OpenAPI AnalyticsOverview、AnalyticsMetric、AnalyticsGroup、AnalyticsRecordResult、AnalyticsEconomics。五個變更檔均在本卡範圍。無契約、事件、DB、migration、外部專案或正式環境設定變更。回退僅需撤回前端變更。

## 本機實跑

Node 22.23.5，在工作樹根目錄執行。專測含在全套內。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
node --test tests/modules/analytics/ux5-data-gaps.test.mjs
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
npm run build --prefix apps/admin
git diff --check origin/dev...HEAD
```

| 版本與命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| 1d232395 專測 | 0 | 2 | 0 | 1 |
| 8af679f7 專測 | 2 | 0 | 0 | 0 |
| ac55967a 專測 | 10 | 0 | 0 | 0 |
| ac55967a analytics Node | 154 | 0 | 0 | 0 |
| ac55967a admin build | 成功 | 0 | 0 | 0 |
| ac55967a diff --check | 成功 | 0 | 0 | 0 |

Vite 提示壓縮前的 minified JS 994.04 kB 超過 500 kB。VM 未啟動伺服器、瀏覽器、Docker 或 PG。僅 hosted 環境註冊的瀏覽器案例未列入 Node 數量，無 Windows、截圖、實際供應商或正式帳務驗收。
