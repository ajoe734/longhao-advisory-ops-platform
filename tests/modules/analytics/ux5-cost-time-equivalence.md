# UX5-KPI-DEV-14 · S21.4 跨頁重複成本紀錄的契約時間等價核對

接回母卡 `UX5-KPI` 的 UI-21 `/crm/funnel` 與 UI-30 `/finance/revenue`，共用 `AnalyticsWorkbench`、`AnalyticsCostEvidence` 與新抽出的 `AnalyticsTime`。保留 `UX5-KPI-DEV-13`（#316，`a5cfc055b8916762ce69f88373920e22eaa3f82f`）與母卡既有候選、實機及外部驗收，未修改原卡或專用工作區內未交接的 subscription 修改。

## 版本與基準

- 基準（`origin/dev`，含 DEV-13）：`a5cfc055b8916762ce69f88373920e22eaa3f82f`
- 工作分支：`antigravity/ux5-kpi-dev-14`
- 修前 App 重現提交（`REPRO_SHA`）：`508969ebec711c7c89d7d094113f0ccca1befb6f`（產品碼仍為基準 `a5cfc055`；前兩次未定稿重現提交為 `02451e88f584d57ecd3d0af29ab487702bb1da18` 與 `3fe0898d283e6f5e9e305f19a093091077dca80b`，僅修正測試等待條件）
- 產品修正提交（`FIX_SHA`）：`410da773cc0fff540740d3acee8a9bd259e7697b`（僅異動 `AnalyticsTime.ts`、`AnalyticsWorkbench.tsx`、`AnalyticsCostEvidence.ts`）
- 含本文的最終候選 SHA 由本卡 handoff、PR head 與同版 CI 記錄。

## 逐項證據（`AI_COLLABORATION_GUIDE.md` §0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 正式 App 雙入口重現同 ID 跨頁時間小數補零錯誤成本衝突並完成修復 | `apps/admin/src/features/analytics/AnalyticsTime.ts` 新增共用 `validDay`、`instantMicros`、`sameInstant`；`AnalyticsWorkbench.tsx` 改 import `instantMicros`、`validDay` 並移除私有實作；`AnalyticsCostEvidence.ts` 的 `sameRecord` 將 `a.at === b.at` 與 `ref.at === other.at` 改為 `sameInstant(...)`，保留 `!prior` 寫入之原始時間與業務日期。 | `508969eb`（基準產品碼）執行命令 A：退出 1，1 過、46 敗、0 略過。雙入口與雙角色在 `record.at` `.1234Z`/`.123400Z` 與 `source.at` 無小數/`.000000Z` 均於 offset 20 出現錯誤成本衝突；`410da773` 執行命令 A：退出 0，47 過、0 敗、0 略過。 | Node v22.23.5，Python 3.12.3。命令 A（`ux5-cost-time-equivalence.test.mjs`）以 Vite `write: false` 建置正式 `src/main.tsx`，jsdom 掛載 `/crm/funnel` 與 `/finance/revenue`，攔截合成 GET。 | 僅記憶體 jsdom + 合成 GET；未啟動 dev server、Playwright/Chrome 或 Docker（VM 限制）。 |
| 紀錄與來源時間分別及同時採用契約允許的等價 Z 表示時仍可讀且不重複累加 | `AnalyticsCostEvidence.ts` 的 `sameRecord` 透過 `sameInstant` 以 `bigint` 微秒整數比較（不使用截斷微秒的 `Date.parse` 結果判定等價，且任一不可解析回傳 `false`）。`records` Map 仍以 ID 去重並保留原始列。 | 兩入口、財務與客服主管各驗 `recordOnlyForward`、`recordOnlySwapped`、`sourceOnlyForward`、`sourceOnlySwapped`、`bothForward`、`bothSwapped` 共 24 例；依序翻頁 `0 -> 20 -> 0 -> 20 -> 40` 累積全部 40 筆（= 100 元，若重複累加會達 41 筆 / 102.50 元並觸發衝突），並另驗財務晚到。`508969eb` 皆失敗，`410da773` 全過。 | 命令 A 退出 0（47 過、0 敗、0 略過），且所有合成 `Overview`/`Economics`/`RecordResult` 回應皆經 `api/openapi.yaml` `Draft202012Validator` 驗證。 | `AnalyticsWorkbench.tsx` 維持原有顯示格式（`time.format(new Date(...))`），未改 UI 視覺與 API 格式。 |
| 一微秒差異及金額或來源版本改變仍觸發衝突並維持至安全重讀 | `AnalyticsCostEvidence.ts` 的 `sameRecord` 保留 `group`、`state`、`numerator`、`denominator` 與來源 `module`/`resource`/`id`/`version`/`link` 比對，時間改為精確微秒 `sameInstant`；`AnalyticsWorkbench.tsx` 維持 `disputed` 黏著錯誤與 `reload` 重讀機制。 | 兩入口、兩角色驗證 `recordOneMicro`（`.123400Z` vs `.123401Z`）、`sourceOneMicro`（無小數 vs `.000001Z`）、`amountChanged`（2.50 vs 2.49）與 `sourceVersionChanged`：offset 20 皆立即衝突、隱藏明細與單價、財務總成本破折號／貢獻不可計算／保留已認列收入 5,800；客服主管零財務請求。點「查資料缺口」仍維持衝突；換回等價合法資料按「重新核對成本」發出第 2 次 `/metrics`（及財務 `/service-economics`）後恢復。 | 命令 A：`508969eb` 衝突與黏著斷言成立，但在重讀 `bothForward` 時因基準錯誤而失敗；`410da773` 16 例全數通過，退出 0。 | 無新增 API 或 DB 變更；外部 provider 契約測試不屬本卡範圍。 |
| 身分與快照隔離、有效日期、Z-only 契約及既有跨頁成本回歸通過 | `AnalyticsTime.ts` 保留既有 `validDay` 與 `instantMicros` offset 規則（供既有 `ux5-period-comparison.test.mjs:200` 等價 `+08:00` 比較測試）；`api/openapi.yaml` 未修改，持續拒絕 `record.at`／`source.at` 的 `+08:00`。 | 兩入口通過身分切換（`finance-operator -> delivery-operator -> finance-operator`）、期前（`2026-11-30T15:59:59.999999Z`）與快照後一微秒（`record.at`、`source.at`）被 `useDrill` 拒絕且不誤觸發成本衝突、台北午夜邊界等價 Z（`2026-11-30T16:00:00Z` / `.000000Z`）可讀、無效日期 `2026-02-29` 前端擋下且零新增 GET，以及 OpenAPI 負向驗證拒絕 `+08:00`。 | `410da773` 實跑 B–F 全數退出 0，0 敗、0 略過、0 取消；命令 G 確認僅 `AnalyticsTime.ts` 定義時間解析且無殘留 `.at ===`/`.at !==`。 | Python pytest 有 1 則既有 `StarletteDeprecationWarning`；CI 專屬 Chrome 測試本機未執行。 |
| 新候選取得同版獨審與必要 CI 並保留母卡完整驗收 | 待推送分支、開立 PR 至 `dev` 並交 `Codex` 以相同 `CANDIDATE_SHA` 唯讀獨審。 | 待執行。 | 待 hosted CI 與 Codex review 寫入同候選紀錄。 | Windows 實機畫面、營運與所有外部驗收留母卡 `UX5-KPI`。 |

## 實跑命令與結果

Node `v22.23.5`，Python `3.12.3`，於 repository 根目錄執行。

```bash
D=tests/modules/analytics
# A: 時間等價專測
PYTHONDONTWRITEBYTECODE=1 node --test $D/ux5-cost-time-equivalence.test.mjs
# B: DEV-13 跨頁成本累積核對
PYTHONDONTWRITEBYTECODE=1 node --test $D/ux5-cost-pagination.test.mjs
# C: 成本守恆與快照一致性
PYTHONDONTWRITEBYTECODE=1 NODE_OPTIONS=--max-old-space-size=6144 node --test --test-concurrency=1 \
  $D/ux5-cost-conservation.test.mjs $D/ux5-snapshot-consistency.test.mjs
# D: 群組篩選、資料缺口、身分就緒、導航返回與捲動、期間比較、草稿保存
PYTHONDONTWRITEBYTECODE=1 node --test --test-concurrency=1 \
  $D/ux5-cohort-filter.test.mjs $D/ux5-data-gaps.test.mjs $D/ux5-identity-readiness.test.mjs \
  $D/ux5-navigation-context.test.mjs $D/ux5-navigation-scroll.test.mjs \
  $D/ux5-period-comparison.test.mjs $D/ux5-query-draft.test.mjs
# E: Python analytics 回歸
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q \
  $D/test_ux5_cost_completeness.py $D/test_ux5_cost_source_evidence.py \
  $D/test_ux5_snapshot_consistency.py $D/test_ux5_source_cutoff.py \
  $D/test_ux5_ledger_source_cutoff.py
# F: TypeScript 型別檢查（避免寫入共用 node_modules/.tmp）
(cd apps/admin && node_modules/.bin/tsc --noEmit --incremental false --composite false -p tsconfig.app.json && node_modules/.bin/tsc --noEmit --incremental false --composite false -p tsconfig.node.json)
# G: 靜態確認無殘留私有解析或字串時間等值判定
grep -n "instantMicros\|validDay\|sameInstant\|\.at\s*===\|\.at\s*!==" \
  apps/admin/src/features/analytics/AnalyticsTime.ts \
  apps/admin/src/features/analytics/AnalyticsWorkbench.tsx \
  apps/admin/src/features/analytics/AnalyticsCostEvidence.ts
```

| 批次 | 版本 | 退出碼 | 實跑結果（pass / fail / cancelled / skipped） | 耗時／備註 |
| --- | --- | --- | --- | --- |
| A（修前重現） | `508969eb`（基準產品碼 `a5cfc055`） | 1 | 1 / 46 / 0 / 0 | 18.2s；OpenAPI 負向契約通過，46 項全因等價 Z 字串比較誤衝突失敗 |
| A（修後） | `410da773` | 0 | 47 / 0 / 0 / 0 | 31.2s |
| B | `410da773` | 0 | 234 / 0 / 0 / 0 | 137.3s |
| C | `410da773` | 0 | 645 / 0 / 0 / 0 | 219.6s（成本守恆 + 快照一致性） |
| D | `410da773` | 0 | 105 / 0 / 0 / 0 | 72.3s（7 檔） |
| E | `410da773` | 0 | 75 / 0 / 0 / 0 | 131.8s；1 則既有 `StarletteDeprecationWarning` |
| F | `410da773` | 0 | `tsc` app + node 通過 | 無錯誤 |
| G | `410da773` | 0 | 通過 | `validDay`/`instantMicros`/`sameInstant` 僅定義於 `AnalyticsTime.ts`，無 `.at ===`/`.at !==` |

`410da773` 定稿去重合計：**Node 1,031 過、Python 75 過，0 敗、0 取消、0 略過**。修前重現另有兩次未定稿執行（`02451e88` 與 `3fe0898d`）僅用於校正測試等待條件，未計入上述統計。

## 相容性與未變更項目

- 僅變更 `write_scopes` 指定 5 檔：`AnalyticsTime.ts`、`AnalyticsWorkbench.tsx`、`AnalyticsCostEvidence.ts`、`ux5-cost-time-equivalence.test.mjs`、`ux5-cost-time-equivalence.md`。
- 無 API、OpenAPI、授權、政策、DB、migration、正式設定、CSS 或視覺設計變更。
- 未啟動產品開發伺服器、瀏覽器測試伺服器或 Docker Compose。
