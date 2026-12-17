# UX5-CATALOG-DEV-3 選中版本來源與對客揭露詳情

- 母卡：UX5-CATALOG（保留原交付與外部驗收）。本卡為其開發子卡；接回位置：`apps/admin/src/features/catalog/CatalogWorkbench.tsx` 工作台列表「核對詳情」。
- 資料只用既有授權 `PortfolioCatalogRecord`；不新增 API、不改共享 screens／CSS／產生檔／外部專案。
- 本卡 Round 2（處理 2026-12-17T12:37:24Z Antigravity2 對候選 f5df69e 的四項退修）。

## Base / head

- 原候選：`f5df69eb7f7b2c8f24d3d4c20f034457ded26190`（base `97c6a00`）。
- 本機合併：`7fb9f4431aa85b13a1bae8423e88908f58cccf0d`；其後以正常 merge 同步 `origin/dev` = `1a76a03`（UX5-AUDIT-DEV-7），合併後 head 為 `0b222ab48a30c44c54865c3f9fcbf1ad8963788e`（本輪修改前）。已含 `aad6bf1bdf3b96aaee626c69a87e0b4f39b3c690` 為祖先。
- 新候選 head 由 handoff 時 `git rev-parse HEAD` 記錄（見 ai-status worker_outcomes）。

## 行為

1. 「核對詳情」開啟 `PortfolioSourceDetails`：上架狀態、完整性代碼（繁中＋原碼）、目前版本、已發布上架版本、法人、Pool、Agent、模型、策略類別、市場、來源時間、快照版本與 SHA-256、說明／風險揭露版本、風險與績效、六項 pantheon 來源引用、完整對客說明、審查紀錄（繁中動作標籤）。
2. 單一判定路徑 `sourceGaps()`：來源引用須 `system === "pantheon"` 且 kind／external_id 非空；版本須為正整數；必要字串、時間、報酬、雜湊缺漏或無效皆列出。`integrity_codes` 非空另顯示隔離警示。空白字串一律顯示「未提供」。績效未驗證警示保留；明示來源引用不代表展示授權。
3. 選取僅在 `ready` 且該列仍存在於同一清單參考時有效；非 ready（loading／403／503／empty／conflict）立即清除；重按已選按鈕關閉並切換 `aria-pressed`。身分切換由工作區重掛＋ `useViewState` 的 live 旗標隔離遲到回應。
4. 根節點與詳情面板加上既有 `workbench` 類別，使用共享 `.workbench` token（`--control-height` 36px、`--radius-md`、`aria-pressed` 樣式）；未改共享 CSS。
5. 保留審查防重入與 `SourceRevisionComparison`。

## 修前反例 → 修後（正式掛載 `main.tsx` → `/catalog`，JSDOM、合成 HTTP）

於 f5df69e 版元件上執行新測試：`node --test tests/modules/catalog/ux5-source-details.test.mjs` → 14 tests／9 pass／**5 fail**（退出碼 1）：
integrity codes 警示、非 pantheon／無效版本／空白、繁中審查標籤、重按關閉、workbench token 類別。
修後同檔：14 tests／14 pass／0 fail（退出碼 0）。

## §0.7 逐項驗收對照

| 退修項 | 修正 | 測試 |
|---|---|---|
| 1 完整呈現、驗證、未提供、繁中枚舉 | `PortfolioSourceDetails.tsx` `sourceGaps`／rows／review labels | integrity codes…；non-pantheon…；review actions… |
| 2 非 ready 清除、重按關閉、遲到回應 | `CatalogWorkbench.tsx` `if (picked && !selected) setPicked(null)`、toggle | re-pressing…；stale response…；HTTP 403/503；identity switch |
| 3 workbench 樣式與尺寸 | 加 `workbench` 類別；不改 CSS | controls use the shared workbench token styles（驗 CSS 規則與類別；無瀏覽器 computed style，VM 禁止） |
| 4 證據 | 本文件 | — |

## 實測（Node v22.23.5、Python 3.12.3）

| 命令 | 結果 | 退出碼 |
|---|---|---|
| `node --test tests/modules/catalog/*.test.mjs` | 37 tests／37 pass／0 fail／0 skip | 0 |
| `PYTHONPATH=apps/api/src python3 -m pytest tests/modules/catalog -q` | 1 passed | 0 |
| `apps/admin: tsc -b && vite build` | built；僅 chunk 大小警告 | 0 |
| `node --test apps/admin/tests/foundation.test.mjs`（build 後） | 107 tests／107 pass／0 fail／0 skip | 0 |

未跑瀏覽器／dev server／playwright（VM 限制）。實際 computed-style 尺寸需實機驗證。

## 母卡未完成界線

S02.2 服務影響預覽、會員重評、限制及恢復、實機與母卡完整驗收仍待完成；共用 DOM 修復另線交付；舊 CI 失敗未清除、無 CI 豁免；新候選須經 Antigravity2 重審及必要 CI 後方可整合。
