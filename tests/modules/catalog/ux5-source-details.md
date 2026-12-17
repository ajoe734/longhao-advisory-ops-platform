# UX5-CATALOG-DEV-3 選中版本來源與對客揭露詳情

- 原卡：UX5-CATALOG（保留原交付與外部驗收）。本卡為其開發子卡，接回位置：`apps/admin/src/features/catalog/CatalogWorkbench.tsx` 工作台列表「核對詳情」。
- 資料只用既有授權 `PortfolioCatalogRecord`；不新增 API、不改共享 screens／產生檔／外部專案。

## 行為
1. 列表每列「核對詳情」開啟 [PortfolioSourceDetails](../../../apps/admin/src/features/catalog/PortfolioSourceDetails.tsx)：法人、Pool、Agent、來源時間、快照版本與 SHA-256、說明／風險揭露版本、風險與績效驗證、六項來源引用、完整對客說明、既有審查紀錄。
2. 缺漏欄位顯示「未提供／缺少來源」並列出資料不完整；績效未驗證顯示警示。明示來源引用不代表展示授權，不新增核准。
3. 選取綁定當次載入的清單參考；重新載入、身分切換（工作區重掛）、列消失、403／503 一律清除，需重新選取。
4. 保留審查防重入與 SourceRevisionComparison。

## 驗證
`node --test tests/modules/catalog/ux5-source-details.test.mjs`（JSDOM 掛載正式 main.tsx，合成 HTTP）。涵蓋：兩模型切換、缺來源、未驗證績效、重載換版、列消失、403／503 恢復、身分切換、鍵盤原生按鈕。
未執行瀏覽器／dev server（VM 限制）。
