# UX5-KPI-DEV-12｜S21.4 成本分攤核對

接回 UX5-KPI 的 UI-21 與 UI-30 共用工作台。原卡、原候選、正式來源、政策核定和營運驗收維持原流程。Codex2 實作，交 Codex 同 SHA 獨審。

## 版本與範圍

- 指定基準 `836b57f3bcd03ebf3f521e8d222b61e2e1f938ec`。只加反例的 `7b55f6e1a46d015bdabd6b7aabeed0e5cd57b5ff` 保留修前 App。
- 首修 `fa4b4a2564d0a388b4a35f460e443b453cf382a5`，回歸修正 `3dade659542f0d65f69f1a6a1ec71d19ff6f6fe0`，實作及測試定稿 `04c45f6f0bbbfd52b35748f55e75e2278ed07682`。
- 同步 dev `8f285fc20206c17a30b2dbddb85ffe47ddc134f4` 至 `8019c308f2672b6b09746fa59ad86ea317b3727f`，只引入 #306 對帳驗收，之後僅加本文件。完整候選 SHA 由本文件所在提交、PR head 與 handoff 核對，使用 `git log -1 --format=%H -- tests/modules/analytics/ux5-cost-conservation.md`。
- `apps/admin/src/screens/operations.tsx` 與 `finance.tsx` 將 fetcher 傳入 `apps/admin/src/features/analytics/AnalyticsWorkbench.tsx`。沿用 `usePeriod` 的身分、can_view_economics 及快照範圍，沿用資料缺口、來源明細及套用。無新增樣式或操作權限。
- `api/openapi.yaml` 的 AnalyticsEconomics、AnalyticsChainEconomics、AnalyticsAllocation 與 `apps/api/src/modules/analytics/service.py` 的成本投影是核對依據。來源分攤先逐筆守恆，再以 BigInt 分累加。缺少分攤類別、缺欄值、數值矛盾各沿既有狀態處理。無分到某類的鏈可明列零，缺值不補零。只核對，不回填或推導貢獻。無 API、DB、migration、設定或外部系統變更。

## 重跑與結果

Node v22.23.5。下列 A、B、C、D 依序為專測、快照、全套、建置。A 使用 Vite 記憶體打包正式 src/main.tsx 與 jsdom，僅替換 HTTP 邊界為合成 GET。B 與 A 均包含在 C。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
node --test tests/modules/analytics/ux5-cost-conservation.test.mjs
node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
npm run build --prefix apps/admin
git diff --check origin/dev...HEAD
```

| 驗收或觸發情境 | 依據與修改位置 | 實際結果 | 命令與版本 | 限制 |
| --- | --- | --- | --- | --- |
| /crm/funnel、/finance/revenue 每類來源 10，鏈及總表各 999 | verifiedAllocation、checkCosts 取代正分攤存在性檢查 | 修前全體、線上均顯示 4,995，兩例失敗。修後成本為 —、貢獻不可計算，缺口指出全體共用研究，可查 10 元及版本 | A 修前 7b55f6e1 退出 1，定稿 12/12 退出 0 | 合成資料 |
| 單側類別、總計、跨鏈移額、正額顯示零、混合缺值 | checkCosts、summarizeEconomics | 拒算並標示首個矛盾欄位，收入仍顯示。超安全整數一分差也拒算 | A、C 定稿退出 0 | 不核定權重 |
| 多來源、明確零、缺欄、重讀、換身分 | ServiceEconomics、usePeriod | 有效數字保留，缺欄只阻擋相依貢獻。套用後恢復，換身分清除明細與缺口 | A、C 定稿退出 0 | 無真實帳號 |
| 財務 unavailable，獨立成本群組仍有效 | checkCosts、既有 costConflict | 首修把不可用總表的 0 當成群組拒算理由，B 74 過 1 敗。修後財務仍拒算，獨立指標保留，完整報表矛盾時遮蔽成本 KPI | B 首修退出 1，C 定稿退出 0 | 收入缺口不等同缺成本來源 |
| 全套與建置 | differs 接受索引缺值，沿用 isAmount | 3dade659 C 191 過，D 退出 1 TS2345。定稿 C 192 過、0 敗、0 略過，D 通過，Vite 提醒 chunk 超過 500 kB | 定稿 C、D 均退出 0 | 無瀏覽器或 PG 執行 |
| 候選審查及 CI | PR 與 candidate lifecycle | 交接後由 Codex 及 GitHub bus 核對同一 SHA | 以 handoff 為準 | 獨審、CI、合併及母卡外部驗收待辦 |

VM 未啟動服務、瀏覽器或 Compose。未使用擷取函式作驗收。正式成本來源、政策版本 TBD 與營運簽核仍由 UX5-KPI 跟進。
