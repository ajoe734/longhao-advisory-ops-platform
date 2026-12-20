# UX5-KPI-DEV-15｜S21.4 跨頁成本十進位等價

接回 [UX5-KPI](../../../project/ux-v5-workpackets/UX5-KPI.md) UC-21-H、W01／W04 的成本來源下鑽。沿用 [DEV-14](ux5-cost-time-equivalence.md) PR #330 候選 `6ffc164a943871e7be917a7ed6ad73e480fe12dd` 合併後的 Z 時間檢查與重疊頁模型。

- 同步後的 origin/dev 與修前產品碼為 `61b863bc9db24d84da4e044c35e699dfe911f7fd`。
- 初次重現 `b02e06ed39072732e6efc3ebee06d6c4da5e24df` 只加測試。A 退出 1，32 過、36 敗。兩個入口都在 offset 20 誤報補零衝突，且漏報兩頁同為 1e0。
- 第一版 `c6c9ccbc0552766432b303a6c7b433a191a6fcbb` 的 80 例專測由 40 過 40 敗（退出 1）改善至全過（退出 0）。C 為 232 過、2 敗（退出 1），兩入口 `exact coverage finance-operator missing, late true` 在收合再開後，誤把同一空戶數當作兩筆資料衝突。D 152 過、E 成功，均退出 0。首次 B 在 537 例通過後因 VM 記憶體壓力主動中止，檔案級 SIGTERM 1 敗、退出 1，不計入定稿。
- 修後產品與最終測試 head 為 `18b8b993fc3fd2f17043a5c27668abd06db63534`。其後僅補本文件，完整候選 SHA 見本分支 PR 與任務 handoff 的 CANDIDATE_SHA。下表修前對照用相同最終測試檔，另含 sameNull、negativeZero、tooLong、missingCount。

## 修改與驗收

`apps/admin/src/features/analytics/AnalyticsCostEvidence.ts` 的 `sameRecord` 改以 `sameDecimal` 比較兩欄。OpenAPI `AnalyticsRecord` 要求長度至多 120 的字串，摘要可空的型別不代表紀錄可空。沿用 `AnalyticsComparison.isAmount` 與 `domain.py::decimal_wire` 六位精度，限成本非負格式，補齊小數後轉 bigint。非法值不互等。`sameDenominator` 保留兩次均為空字串的缺戶數標記，原列仍觸發 `missingCustomerCount`，不補零也不建立戶數證據。保留首筆原文、ID Map、時間、群組、狀態、來源順序及版本。單筆資料、成本分位及正整數戶數規則仍由既有流程處理。

`tests/modules/analytics/ux5-cost-decimal-equivalence.test.mjs` 以 Vite 記憶體建置正式 main.tsx，在 jsdom 操作 UI-21 /crm/funnel 與 UI-30 /finance/revenue。財務及客服主管均用合成身分、fake GET。正式 AnalyticsService 產生基礎回應，依 OpenAPI 驗證後注入重疊列變體，含刻意違約值。實際經 AnalyticsWorkbench 的 useDrill → useCostEvidence → costConflict 與 disputed 判決。

| 驗收情境與測試 | 基準版 A0 | 修正版 A 與畫面 |
|---|---|---|
| numerator、denominator、both、zero 各交換順序 | 32 例在第二頁誤報 | 32 過。0 → 20 → 0 → 20 → 40，同 ID 僅計一次，40 戶、每戶 2.5 元。零元列由另一列補足總額。財務總成本 100、貢獻 5,700，客服主管無財務 GET |
| missingCount：空分母重讀並補分子尾零 | 8 例誤報 | 8 過。另以 C 加 `--test-name-pattern='exact coverage finance-operator missing, late true'` 單跑原退步兩例，2 過、0 敗、無略過，退出 0 |
| numeratorMicro、denominatorMicro、unsafeInteger | 12 過 | 12 過。差 0.000001 或超過安全整數範圍的相鄰值仍衝突。大數使用 diagnostic 排除合計干擾 |
| nullVsZero、emptyVsZero、sameInvalid、sameNull、negativeZero、tooLong、excessScale、whitespace、numericType | 28 過，兩側同為 1e0 或 null 的 8 例漏報 | 36 過。所有衝突均隱藏明細與單價，財務保留收入 5,800、成本 —、貢獻不可計算。查資料缺口仍封鎖，重新核對成本後確認第二次摘要與授權財務重讀，合法三頁恢復 |
| 時間、分頁、守恆、快照、身分 | 沿用既有測試 | B–D 見下表 |
| 同版獨審與 CI | DEV-14 結果僅供追溯 | 待 Codex 獨審、hosted CI 與合併紀錄。Windows 實機、營運及外部驗收保留母卡 |

## 重跑

Node v22.23.5、Python 3.12.3、npm 10.9.9。從任務工作樹根目錄執行。A0 與 E 使用暫存副本，避免重置工作樹或寫入共用 TypeScript 快取。

```bash
export PYTHONDONTWRITEBYTECODE=1
D=tests/modules/analytics
T=$D/ux5-cost-decimal-equivalence.test.mjs
# A0
dest=$(mktemp -d)
git archive 61b863bc9db24d84da4e044c35e699dfe911f7fd apps/admin | tar -x -C "$dest"
ln -s "$PWD/apps/admin/node_modules" "$dest/apps/admin/node_modules"
mkdir -p "$dest/$D"
cp "$T" "$dest/$T"
node --test "$dest/$T"
# A
node --test "$T"
# B, C, D
export NODE_OPTIONS=--max-old-space-size=6144
node --test "$D/ux5-cost-conservation.test.mjs"
node --test "$D/ux5-cost-pagination.test.mjs"
node --test --test-concurrency=1 "$D/ux5-cost-time-equivalence.test.mjs" "$D/ux5-snapshot-consistency.test.mjs" "$D/ux5-identity-readiness.test.mjs"
# E
unset NODE_OPTIONS
set -e
dest=$(mktemp -d)
git archive HEAD apps/admin | tar -x -C "$dest"
mkdir -p "$dest/apps/admin/node_modules/.tmp"
ln -s "$PWD"/apps/admin/node_modules/{*,.bin} "$dest/apps/admin/node_modules/"
cd "$dest/apps/admin"
npm run build
```

| 檢查 | 通過 | 失敗 | 略過／取消 | 退出碼 |
|---|---:|---:|---:|---:|
| A0 修前 | 40 | 48 | 0／0 | 1 |
| A 修後 | 88 | 0 | 0／0 | 0 |
| B 守恆 | 570 | 0 | 0／0 | 0 |
| C 分頁 | 234 | 0 | 0／0 | 0 |
| D 時間、快照、身分 | 152 | 0 | 0／0 | 0 |
| E admin build | 成功 | 0 | 不適用 | 0 |

定稿 A–D 共 1,044 過。B 有 Starlette TestClient 棄用警告，E 的 Vite 主檔 1,024.60 kB 超過 500 kB 警告線。未變更 API、授權、業務寫入、資料庫、migration 或正式設定。未啟動服務、瀏覽器或 Docker，未驗證實際供應商。僅變更上述 TS、測試與本文件。

## PR #333 首輪獨審退修 F1｜首見分母為 JSON 數字

Codex 在候選 `b52346406f811c5e46bf9ee5f4e4b40f294598d8` 將 numericType 交換頁序後發現 App 卸載。基準仍為 `61b863bc9db24d84da4e044c35e699dfe911f7fd`。本輪重現提交 `138f31b40c8d1243333b056a275c1b8a943c91f5` 只加 numericTypeFirst。修正及測試提交 `536c7688fd38a49bbaa1705ff7f2ff9e6c55845e`，後續僅更新本文件。含證據的完整候選以本輪 handoff 與 PR head 為準。

`api/openapi.yaml` 的 AnalyticsRecord.denominator 必填且為字串。原先 `useCostEvidence` 只在 ID 重複時呼叫 `sameRecord`。offset 0 的 sample-00 若為數字 1，首見即存入 Map，`AnalyticsWorkbench.tsx` 的 `usePeriod → costConflict → customerCount` 會在正則比對後對數字呼叫 replace。現在 `AnalyticsCostEvidence.ts` 在入表前拒絕非字串分母，沿用 evidence.conflict 與 disputed 封鎖計算，不轉型。空字串仍由 missingCustomerCount 處理。

沿用上方版本、合成角色、正式 App 與 fake GET。從根目錄以本輪測試重跑上方 A0–E。另以以下命令核對 F1，窄測不重複計入總數。

```bash
export PYTHONDONTWRITEBYTECODE=1
D=tests/modules/analytics
T=$D/ux5-cost-decimal-equivalence.test.mjs
dest=$(mktemp -d)
git archive b52346406f811c5e46bf9ee5f4e4b40f294598d8 apps/admin | tar -x -C "$dest"
ln -s "$PWD/apps/admin/node_modules" "$dest/apps/admin/node_modules"
mkdir -p "$dest/$D"
cp "$T" "$dest/$T"
node --test --test-name-pattern=numericType "$dest/$T"
node --test --test-name-pattern='numericType|nullVsZero|sameNull|missingCount' "$T"
```

| 項目 | 修前 | 本輪結果 |
|---|---|---|
| F1 雙入口 × 雙角色 | 重現提交執行 `node --test --test-name-pattern=numericType "$T"` 及上述舊候選副本各 4 過 4 敗，退出 1。反向均出現 `TypeError: e.replace is not a function` | 窄測 24 過，退出 0。numericTypeFirst、nullVsZero、sameNull 僅讀 offset 0 即衝突，numericType 讀 0、20 才衝突。缺口檢視後仍拒算，重新核對後合法三頁恢復。missingCount 雙向可讀 |
| A0 → A 十進位與安全重讀 | 36 過、56 敗，退出 1。補零與缺戶數 40 敗，sameInvalid、sameNull、nullVsZero、numericTypeFirst 各 4 敗。nullVsZero 本輪要求首頁即拒算 | 92 過，退出 0。含補零與缺戶數 40 例、最小精度差異與大數 12 例、其他無效或不等值 40 例。財務保留收入並封鎖成本與貢獻，客服主管無財務 GET |
| B、C、D 既有回歸 | 前輪結果見上表 | 守恆 570、分頁 234、時間／快照／身分 152 過，各退出 0。B 有 Starlette 棄用警告 |
| E admin build 與獨審 | 前輪建置見上表 | tsc -b 與 Vite 8.3.8 建置 233 模組，退出 0。主檔 1,024.63 kB 觸發 500 kB 警告。新候選待 Codex 獨審、CI 與合併 |

本輪 A–D 合計 1,048 過、0 敗。所有 Node 批次均 0 取消、0 略過。無 API、DB、migration、授權、業務寫入或正式設定變更。未啟動伺服器、Docker 或瀏覽器，Windows、營運及真實外部驗收仍由 UX5-KPI 接回。
