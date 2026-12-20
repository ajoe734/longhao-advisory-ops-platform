# UX5-KPI-DEV-9｜S21.4 來源查核返回

接回 UX5-KPI 的 UI-21 `/crm/funnel` 與 UI-30 `/finance/revenue`。本開發分支為 `codex2/ux5-kpi-dev-9`，base `e9dc3ee762be0d3509bbc578daaa632c4ebd1680` 等於同步時 origin/dev，已確認包含 `0089d72815667a958050b6ddb00697e78948e022`。程式與測試 head 為 `101bb71cf7ac9f591f9289f7bab9bdc56fc5ae53`。交審只再加入本證據檔，完整候選 SHA 由 PR head 與 handoff 記錄。

## 實作與證據

- `apps/admin/src/App.tsx` 的 screen key 隨身分與 location 改變，`authorizedFetch` 隨 identity 重建。`screens/operations.tsx` 的 FunnelScreen、SalesFunnel 和 `screens/finance.tsx` 的營收入口都傳入該 fetcher。共用 shell、screen、外觀與登入流程未改。
- `apps/admin/src/features/analytics/AnalyticsViewContext.ts` 的 useEntry 以該函式作 WeakMap 弱鍵，分入口在記憶體存已套用條件、群組、兩側指標 ID／分層／頁位及來源定位。未寫入 URL、瀏覽器儲存、授權值、結果或舊快照。全頁重載即清除。
- 同目錄 `AnalyticsWorkbench.tsx` 的 Results、usePeriod、SourceRef 使用上述狀態。useAnalytics 以 no-store 重讀。沿用 OpenAPI list_analytics_metrics、list_analytics_metric_records 與 get_analytics_service_economics 的 GET 契約。無 schema、資料庫、migration、角色設定或外部端點變動。
- `tests/modules/analytics/ux5-navigation-context.test.mjs` 用 Vite 記憶體建置正式 main.tsx、jsdom 與合成 HTTP。實際點擊 M14 settlement_import 的 `#/finance/reconciliation`，透過 history.back 返回。身分、權限組合與資料為測試替身，未證明正式 RBAC 配置。jsdom 用 keydown 後的 click 模擬 Enter 預設動作。

| 驗收／觸發 | 修改與判準 | 重現及結果 |
| --- | --- | --- |
| UI-21、UI-30 返回 | AnalyticsWorkbench 初始化採用已套用 query | 9eb78cf1 兩入口四欄從 12/08、12/15、12/01、12/08 變成 12/01、次年 01/01、空、空。9d005e75 兩案恢復原值 |
| 模式、篩選、下鑽 | useEntry 分離入口及未提交草稿，restoreDrill 以新摘要核對 can_drill、版本、群組 | 兩側分別讀取指定群組和對帳來源。模式、來源、方案版本、規則皆恢復，另一入口仍採預設 |
| 撤權、快照 | usePeriod 先重讀分析摘要，基準及明細綁定新 as_of | 等候時無舊資料。403 不讀基準或明細，取消 can_drill 不讀明細。舊快照明細顯示錯誤且無連結 |
| 身分與晚到回應 | useAnalytics 取消已卸載的讀取，WeakMap 隔離登入週期 | A → B → A，延遲明細已 aborted，B 無舊群組及紀錄，切回 A 無舊比較或篩選 |
| 鍵盤返回 | SourceRef 比對期間側、紀錄、來源及連結，useReturnFocus 遇新操作取消 | 同來源恢復焦點，來源替換不誤指，新焦點保留在身分選單 |
| 比較與完整母體 | 沿用 AnalyticsComparison 與 cohortView | 顯示觀測 8、1 / 4、0 個百分點與 8 / 10。既有隱藏群組及分母測試併入全套 |
| 重新核對成本 | 5688c542 重查後自動重開舊下鑽，再點擊時出現載入中 | 101bb71c 的 reload 清除頁內舊選擇，衝突不保留成本下鑽。原失敗的 5 案均於成本專測通過 |
| 獨審及同版 CI | Antigravity 依 handoff 的 SHA 唯讀審查，GitHub bus 收錄 CI 與 merge | 待驗。母卡候選、Windows 瀏覽器鍵盤與版面、政策及完整營運驗收均保留 |

## 重跑紀錄

下列命令從工作樹根目錄執行。另在指定診斷副本執行 `node tests/modules/analytics/ux5-data-gaps.test.mjs`，兩入口 0 過 2 敗。未替換正式既有測試。

```sh
node --test tests/modules/analytics/ux5-navigation-context.test.mjs
node --test --test-name-pattern='cost snapshot:' tests/modules/analytics/ux5-snapshot-consistency.test.mjs
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
PYTHONPATH=apps/api/src:. python3 -B -m pytest -q -p no:cacheprovider tests/modules/analytics
npm run build --prefix apps/admin
git diff --check origin/dev...HEAD
```

| 版本與檢查 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| 9eb78cf1473e6fb072b5b28f4f8db060be1b16b0 返回專測 | 0 | 2 | 0 | 1 |
| 9d005e75 返回專測 | 2 | 0 | 0 | 0 |
| 5688c542a2d4483a1a8e68f662e61063c40e9aeb Node 全套 | 158 | 5 | 0 | 1 |
| 101bb71c 成本專測 | 7 | 0 | 0 | 0 |
| 101bb71c Node 全套（含返回 9 件） | 163 | 0 | 0 | 0 |
| 101bb71c Python analytics | 75 | 0 | 0 | 0 |

101bb71c 的 admin build 與 git diff --check 退出 0。Vite 主 JS 1,008.04 kB 超過 500 kB 提醒門檻，Python 有一則 Starlette TestClient 棄用警告。VM 禁止啟動服務，未跑 Playwright、Windows 或外部實機驗收。
