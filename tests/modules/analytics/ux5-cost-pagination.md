# UX5-KPI-DEV-13 · S21.4 跨頁來源成本

接回 UX5-KPI 的 UI-21 `/crm/funnel` 與 UI-30 `/finance/revenue`，共用 AnalyticsWorkbench 的單期與雙期來源核對。保留 DEV-12 #308 與原卡候選。基準與同步時的 origin/dev 均為 `723698e80e39266ba5c0df249bea68774b44b00f`。首輪送審記錄如下，PR #316 退修見末節。

## 版本與重現

- 僅新增測試的 `eb970c1a14134a70f06f8675df44542365b3a4ee` 使用基準產品碼。執行下方 A，退出 1，0 過、2 敗、0 略過。兩入口翻到 offset 20 後都得到 `120 > 100, displayed total 100`。
- 產品修正 `4c97eb27dde871c836d225f7ef4a48fb6bec44e0` 重跑 A，退出 0，2 過、0 敗、0 略過。之後只增加測試與本文。測試定稿 `bb67b66181b3b4e71c0a72b9a2907918e74d7b8a`。含本文的最終完整 SHA 由本卡 handoff、PR head 與同版 CI 記錄。
- `tests/modules/analytics/ux5-cost-pagination.test.mjs` 以 Vite write:false 建置正式 main.tsx，jsdom 操作 App。攔截合成 GET，核對身分、as_of、offset。Python Costs 只替換 MockFacts 輸入，正式 AnalyticsService.view、economics、records 產生五類各 20 元、40 筆各 2.50 元，或 50 筆各 2 元而財務角色只看得到 40 筆。兩種輸出及把第一種兩頁各 20 筆分子改成 3 元的反例，均以 api/openapi.yaml 的 AnalyticsOverview、AnalyticsEconomics、AnalyticsRecordResult 驗證。反例保留互異 ID、客戶與成本來源、時點、版本。矛盾由測試注入，並非宣稱正式服務產生錯帳。

## 逐項證據

| 觸發與驗收 | 正式路徑與行為 | 驗證 |
| --- | --- | --- |
| 兩頁各未超額，合計超額 | apps/admin/src/features/analytics/AnalyticsWorkbench.tsx 的 usePeriod 只把累積 Map 傳給 costConflict。移除可選 page、當頁過濾與當頁小計，無替代入口。DrillRecords 換頁及重試都經 useDrill 驗證。 | A 修前雙敗，修後拒算，隱藏來源，成本顯示破折號、貢獻不可計算，已認列收入保留。 |
| 財務晚到、收合或重訪 | 同目錄 AnalyticsCostEvidence.ts 的 useCostEvidence 在顯示前納入新頁，layout effect 保留已提交的讀取。依 ID 去重，sameRecord 逐欄核對時間、狀態、群組、分子分母與來源。衝突不覆蓋資料。 | A 先後到、來回翻頁、相同 ID 重疊、金額／來源版本／狀態改變及開啟缺口後仍阻擋。 |
| 正負一分、診斷與合法子集 | 只加總 observed 的分與戶數。沿用群組觀測數或 fullParent 的唯一可歸屬觀測條件。授權 total 與 next_offset 不參與完整判定。 | A 100.01 超額、完整 99.99 拒算、群組數未知但父層完整仍拒算。兩者未知、40/50 授權子集與 999 元診斷列均可讀。 |
| 身分、套用、比較與重讀 | Results 各側獨立 usePeriod，以每次授權 GET 解析出的摘要物件隔離。useDrill 先核期間、模式、快照、版本、分層與時間。reload 重建兩側，不把資料寫入導覽記憶。 | A 切換受限身分再切回、同查詢套用、快照差一微秒、來源改版、比較兩側同快照、錯版重試、重新核對成本後再翻頁。 |
| 相容性與驗收界線 | 僅上述兩份前端、專測與本文。未改 DEV-12 測試、API、授權、DB、事件或政策，無 migration 或新增正式設定。記憶體用量隨該次已讀 ID 與來源數增加。 | B–E 驗證本機回歸。Codex 同 SHA 獨審、必要 hosted CI 與合併由候選流程接續。Windows 實機畫面、營運與外部驗收留在母卡，未啟動本機伺服器或外部整合。 |

## 實跑命令

Node v22.23.5，Python 3.12.3，從 repository 根目錄執行。

```bash
D=tests/modules/analytics
# A
node --test $D/ux5-cost-pagination.test.mjs
# B
NODE_OPTIONS=--max-old-space-size=6144 node --test --test-concurrency=1 $D/ux5-{cost-conservation,snapshot-consistency}.test.mjs
# C
node --test --test-concurrency=1 $D/ux5-{cohort-filter,data-gaps,identity-readiness,navigation-context,navigation-scroll,period-comparison,query-draft}.test.mjs
# D
PYTHONPATH=.:apps/api/src python3 -m pytest -q $D/test_ux5_{cost_completeness,cost_source_evidence,snapshot_consistency}.py
# E
npm --prefix apps/admin run typecheck
git diff --check origin/dev...HEAD
```

| 檢查 | 執行版本 | 結果 |
| --- | --- | --- |
| A | bb67b661，含兩個原反例 | 48 過 |
| B | bb67b661，DEV-12 成本守恆 570 例、快照 75 例 | 645 過 |
| C | 8b76de841c7e63890063bd842ab9080c66329809，與定稿的差異僅 A 的比較按鈕選取及本文 | 105 過 |
| D | 4c97eb27，正式碼與定稿相同 | 33 過，Starlette TestClient 棄用警告 1 |
| E | 4c97eb27 型別、提交後再查差異 | 通過 |

以上定稿結果各退出 0，Node 三批共 798 過，Python 33 過，0 敗、0 略過、0 取消。未計入重複執行。CI 專屬的 Chrome 測試本機未註冊。

過程中 A 在 8b76de84 首次加比較案例時誤按「套用」，47 過、1 敗，退出 1。改按正式「比較同口徑群組」後單項及整檔通過。B 首次預設堆積上限執行時 Node 在成本第 507 例後耗盡記憶體，兩檔共 582 過、1 檔中斷，退出 1。調整記憶體與檔案並行數後整批重跑。D 首次缺 PYTHONPATH，3 檔收集失敗，退出 2。補齊模組路徑後全過。

## PR #316 · Codex 首輪獨審退修

基準 `723698e80e39266ba5c0df249bea68774b44b00f`，退回候選 `08495182315928c4bd1b696831853148f8cde846`。同卡追加以下證據，保留原測試與 DEV-12 歷史。

| 觸發與驗收 | 原始碼依據與修正 | 可重跑結果 |
| --- | --- | --- |
| 客服主管有來源權限但無財務權限 | apps/api/src/modules/analytics/domain.py 的 service_cost_per_customer.detail_roles 包含 service_supervisor，ECON_ROLES 僅財務。service.py 的 AnalyticsService.view 產生 can_drill=true、can_view_economics=false，records 在摘要統計後依角色過濾。原 usePeriod 把整個 costConflict 放在財務成功條件內。 | 下方 F 在修前測試提交 `aa57337bfe4d64e3546f5eb58dc293efb54a232d` 使用退回版產品碼，退出 1，4 過、4 敗、0 略過。兩入口各 20 + 20 筆，120 與 99.99 對完整 guided_member 100 均仍顯示 20 筆，找不到重新核對按鈕。 |
| 超額、完整少一分、持續拒算與安全重讀 | AnalyticsWorkbench.tsx 的 usePeriod 沿用 useCostEvidence.records。checkCosts 回傳 unchecked 時直接比對摘要、群組與互異明細。已授權財務載入中保留待核對狀態。僅已授權且 ready 才傳財務資料，比對鏈別、幣別及分攤來源版本。PeriodDetails 依權限提示重讀。 | F 在 `44a89916dd4e084506f743646a9b05f1eec077b1` 退出 0，8 過、0 敗、0 略過。矛盾時隱藏 2.5 元與來源，查資料缺口仍阻擋。按重新核對成本後再取摘要與兩頁，恢復顯示。 |
| 合法子集及權限隔離 | A 的 samples 使用正式 service-supervisor 身分。50 筆時最後 10 筆限定 finance_operator，只授權 40 筆合計 80。完整性依摘要觀測與可歸屬 ID，未使用末頁或授權 total。 | F 兩入口完整 100 與 40/50 對照修前後皆可讀。所有客服主管案例零 service-economics 請求。矛盾限合成 GET 改分子，兩種反例均經 AnalyticsRecordResult schema 檢查。 |

```bash
# F
node --test --test-name-pattern='service supervisor' tests/modules/analytics/ux5-cost-pagination.test.mjs
# G
(cd apps/admin && node_modules/.bin/tsc --noEmit -p tsconfig.app.json && node_modules/.bin/tsc --noEmit -p tsconfig.node.json)
```

測試準備期間，bdfcb717 的 Python fixture 讀不到 size，退出 1。6673c902 將參數置於 facts 後提早 return，50 筆對照缺失，2 過、6 敗，退出 1。aa57337b 移出迴圈後才採計上述重現。版本同上，Node v22.23.5、Python 3.12.3。

### 本輪回歸與待協調項

產品與專測均為 `44a89916dd4e084506f743646a9b05f1eec077b1`，後續僅更新本文。A 56 過（含 F），C 105 過，D 33 過及 1 則既有 Starlette 棄用警告，E、G 均通過，以上退出 0。B 退出 1，成本守恆 570 過，快照 74 過、1 敗。各批 0 略過、0 取消。未啟動伺服器、瀏覽器或外部整合。原表相容性及驗收界線不變。

唯一失敗為 `tests/modules/analytics/ux5-snapshot-consistency.test.mjs:539–571` 的分層錯誤重試。首讀 online_model 正確拒絕。重試 guided_member 時，544 行完整群組為 1 筆、626.66 元、2 戶，recordsPage 卻給 2 筆互異 observed、各 1 元 1 戶。service.py 的 summarize 以 len(rows) 計算 observations，records 之後才按角色過濾。兩筆已超過群組總觀測數，觸發 costConflict 的 part.rows > expected。568 行要求顯示「共 2 筆授權紀錄」且後續不得有警示，與拒算衝突。舊版因 can_view_economics=false 跳過此核對。

H 僅在記憶體將此例摘要對齊既有兩筆明細並調整 stdin 相對路徑，保留分層錯誤、重試、資料契約與全部斷言。退出 0，75 過、0 敗、0 略過。此定位結果不計入 B。原檔在 write_scopes 外，未修改。請 Supervisor 協調該測試的維護者修正測資或明確核定調整範圍，再重跑 B。保留觀測上限，未交候選，獨審、必要 CI 與合併待續。

```bash
# H
set -o pipefail
sed 's|../../../apps/admin/|./apps/admin/|;s|new URL("../../../",|new URL("./",|;544s/value: "313.33", numerator: "626.66", denominator: "2", observations: 1/value: "1", numerator: "2", denominator: "2", observations: 2/' tests/modules/analytics/ux5-snapshot-consistency.test.mjs | PYTHONDONTWRITEBYTECODE=1 node --input-type=module
```

## PR #316 · 錯群組下鑽後的正確重讀

原 PR head `46d6e6692b042c14ba7d12434dff011d76821e7a` 的 CI [50629720247](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50629720247) 中，ux5-uat 失敗，另兩項通過。Supervisor 擴圍後，同步 origin/dev `dac24ebf229b048770623fa69f708bcbf0e7cbbb`（僅合規變動）。以下修正版為 `08819dac79d212809c34be8708b9cd6bba2e53c4`，後續僅補本文。

| 驗收 | 依據及修正 | 結果 |
| --- | --- | --- |
| 錯群組拒絕與正確重讀 | 僅改 ux5-snapshot-consistency.test.mjs:544 的 groupedMetric。依 summarize 與 recordsPage 的兩筆互異 observed，總額 2 元、2 戶、每戶 1 元、2 筆觀測。保留 usePeriod → costConflict、全部斷言及兩次請求的 guided_member 限制。 | 下方單案在原 head 第 568 行 1 敗，退出 1。修後 1 過，退出 0。首讀 online_model 仍拒絕，正確重讀顯示兩筆並清除警示。 |
| 雙入口、跨頁完整性、授權子集與恢復 | 正式 App 與 A–G 命令同上。F 覆蓋客服主管 120、99.99、100 元及 40/50。補充探測只在記憶體把 short 最末筆 2.49 換為 2.51，沿用相同斷言。 | A 56 過，含 F 獨跑 8 過。補充探測 2 過，兩入口 100.01 元皆拒算，重讀恢復且零財務請求。 |
| 既有回歸 | Node v22.23.5、Python 3.12.3，無正式碼、API、權限、政策、資料庫或設定變動。 | B 645 過（成本 570、快照 75），C 105 過，D 33 過及既有 Starlette 棄用警告 1，E、G 通過。 |

```bash
node --test --test-name-pattern='a drill-down into one group' tests/modules/analytics/ux5-snapshot-consistency.test.mjs
# 補充探測
set -o pipefail
sed 's|../../../apps/admin/|./apps/admin/|;s/short\(.*\)"2.49"/short\1"2.51"/' tests/modules/analytics/ux5-cost-pagination.test.mjs | node --input-type=module --test-name-pattern='service supervisor short'
```

修後各命令退出 0，0 敗、0 略過、0 取消。A–G 去重後 Node 806 過、Python 33 過，單案與補充探測另列。新候選的完整 SHA、Codex 獨審與必要 CI 依原卡及 PR 同版紀錄核對。保留母卡 UX5-KPI 的 Windows 與營運驗收。

## PR #316 · 客服主管僅有完整父層金額

Codex 獨審退回 `5da24919adbdc9c1f5989487bb09e80e7528f821`。前輪 `08495182315928c4bd1b696831853148f8cde846` 的完整分組案例保留。本輪在原分支合併 origin/dev `41d531f62959ae2294787298037381fa9c215176`（M04），保留 DEV-12。修前專測 `4a10f13b7916c1ba6dfbef6ecd966e8f148585c6` 沿用退回版 analytics 產品碼。修後 `4c144059452aa4ab259420298f34b331e5645244` 僅改 AnalyticsWorkbench.tsx，後續只補本文。含本文候選 SHA 見本卡 handoff 與 PR head。

```bash
# I，版本與執行目錄同 A
node --test --test-name-pattern='service supervisor parent' tests/modules/analytics/ux5-cost-pagination.test.mjs
```

| 觸發與驗收 | 依據與修正 | 實跑結果 |
| --- | --- | --- |
| UI-21、UI-30 兩頁各 20 筆，完整父層少一分 | ux5-cost-pagination.test.mjs 的 samples 使用 service-supervisor。AnalyticsService.view 通常回 segmented，合成 GET 改以 service.py 的 summarize 彙總同批樣本並清空 groups。Overview、RecordResult 均通過 OpenAPI 驗證。父層 complete、100 元、40 戶、40 筆。39 × 2.50 + 2.49，互異非空 ID、guided_member、observed。 | I 修前退出 1，8 過、2 敗、0 略過。兩入口都在 offset 20 出現 `expected reread, visible rows 20`。空分組且無財務資料時，原 costConflict 只比對上限。 |
| 等值、持續拒算及重讀 | usePeriod → costConflict 保留完整父層的 parentAmount（整數分）。沿用 useCostEvidence 的 Map 和 fullParent，完整覆蓋才要求 observedTotal 等於已知父層金額。財務分攤只作父層上限，不代替父層金額。 | I 修後退出 0，10 過、0 敗、0 略過。99.99、100.01 都隱藏單價、來源及下鑽，查資料缺口後仍阻擋。重新核對成本取得新摘要，再讀兩頁恢復正常。 |
| 合法子集、證據不足與權限 | 同為授權 total 40、末頁 next_offset=null。保留原觀測完整性判斷，未變更權限。 | I 兩入口完整 100、40/50 合計 80、observations=null 合計 99.99 均可讀。客服主管全程零 service-economics 請求。 |
| 前輪回歸與隔離 | 沿用上文 A–E、G。A 含 I、原完整分組、跨頁超額、晚到、重訪去重、診斷、身分及查詢切換。B 含快照錯群組拒絕及重試。 | A 66、B 645、C 105、D 33 過，均退出 0，0 敗、0 略過。D 有 1 則既有 Starlette 棄用警告。E、G 與 git diff --check 通過。 |

本輪未改契約、DB、migration、政策、正式設定或視覺設計。僅在記憶體掛正式 App，未啟動服務、瀏覽器或外部整合。新候選須由 Codex 同版獨審及必要 CI，合併後接回 UX5-KPI 的 Windows 與營運驗收。

## PR #316 · segmented 父層完整覆蓋，但一個 complete 組完全缺席

Codex 獨審退回 `3372633d94ec0443913824e0a266161dc065090f`。保留前兩輪完整分組及無分組 complete 父層案例。dev 仍為 `41d531f62959ae2294787298037381fa9c215176`。修前測試提交 `7789bcc1bc78ee34bfa41799c1187191add92c8c`。

```bash
# J，根目錄，Node v22.23.5、Python 3.12.3
PYTHONDONTWRITEBYTECODE=1 node --test --test-name-pattern='segmented coverage' tests/modules/analytics/ux5-cost-pagination.test.mjs
```

- 兩入口掛正式 App。SplitCosts 以 shared_research 權重 1999 與 1、其餘四類全歸親帶，各類 20 元。AnalyticsService.view、records 及獲授權時的 economics 產生 GET。39 筆親帶共 40 戶（38 × 2.50 加 4.99）與線上 1 筆 0.01。依 api/openapi.yaml 的 nullable observations 將親帶組計數設 null。另一套 41 筆樣本中，線上限另一角色，授權後親帶 39 × 2.50 加 2.49。兩套 GET 經 OpenAPI 驗證。反例把後者兩頁配給前者摘要，另在記憶體改組計數或金額隔離單一證據。
- J 修前退出 1，18 過、14 敗、0 略過。兩入口客服主管及財務先到均仍見 20 筆，財務晚到前收合仍見總成本 100。正確 39+1、授權 40/41、明示親帶 39 的拒算及重讀均符合預期。
- 定位 apps/api/src/modules/analytics/service.py 的 summarize、view 在 records 依 detail_roles 過濾前計數。AnalyticsWorkbench.tsx 的 usePeriod → useCostEvidence → costConflict 已證明 fullParent，但 byChain 僅有親帶。修正限完整覆蓋時反查 complete 摘要中缺席且有正額或正觀測數的組。沿用 observed、可歸屬、互異 ID 條件，不以財務、授權 total 或末頁推定完整，不補零。

修正提交 `1bfc1f6e101ae87ce4afac8db2fa4abb0b609aca`。只在 costConflict 的 fullParent 成立時巡查缺席完整組，正觀測數或 costCents 確認的正額任一成立即沿用既有衝突狀態。測試定稿 `fc156b22615b8aa8179bc554a99884e56dd3e7ce` 加驗兩組遮蔽、恢復及摘要 GET 次數，之後只補本文。含本文候選 SHA 由本卡 handoff 與 PR #316 head 記錄。

| 觸發與驗收 | 修後結果 |
| --- | --- |
| 缺組與獨立證據 | J 32 過。雙入口雙角色 40/40 少一分拒算。線上觀測未知但有正額也拒算，客服主管另驗零元但有一筆觀測。親帶明示 39 時仍擋。 |
| 財務先到及先收合再到、重讀 | A 定稿含 J。兩組單價均為「成本來源不一致，待核對」，明細與下鑽隱藏，財務成本為破折號、貢獻不可計算、已認列收入保留 5,800。查資料缺口仍拒算，重新核對後第二次摘要 GET、正確兩頁恢復 2.49975 元及 0.01 元。 |
| 正向與權限 | 正確 39+1 和合法授權 40/41 均可讀，財務貢獻 5,700，客服主管零財務請求。A 同時覆蓋前輪超額、重訪、診斷排除、父層、身分與查詢隔離。B 包含快照與錯組重試。 |
| 整體回歸 | 上文 A–E、G 及 J，設 PYTHONDONTWRITEBYTECODE=1。修正提交 A 98、B 645、C 105、D 33 過，定稿再跑 A 98 過。去重後 Node 848、Python 33 過。均退出 0，0 敗、0 略過。D 一則既有 Starlette 棄用警告。E、G 及 git diff --check 通過。 |

本輪無 API、授權、視覺、政策、DB、migration 或正式設定變更。只用記憶體 App 與合成 GET，未啟動伺服器、瀏覽器或外部整合。待 Codex 新候選同版獨審、必要 CI 及合併。Windows 與營運驗收仍由 UX5-KPI 接回。

## PR #316 · 完整覆蓋時已出現的組少一筆、父層少一戶

Codex 獨審退回 `e718e78e1abdade9b3c68024b8fa251af01af699`。前輪 J 的整組缺席已通過，這次另核對組已出現和父層金額相等的情況。保留 DEV-12 與前述原基準。分支與 dev 的共同基準 `41d531f62959ae2294787298037381fa9c215176`。fetch 時 origin/dev 為 `8785c8f0a44722d51cb43800186da33454c21ae5`，新增變更未涉及 analytics，PR 可合併，未改寫或重排歷史。

```bash
# K，根目錄，Node v22.23.5、Python 3.12.3
export PYTHONDONTWRITEBYTECODE=1
node --test --test-name-pattern='exact coverage' tests/modules/analytics/ux5-cost-pagination.test.mjs
```

- 修前測試 `3298b822966ae14999c6732f8387c1c63a073d9d`，產品與退修版相同。K 退出 1，30 過、12 敗、0 略過。修正 `5833b853849edbf6720838fad36dce37b8909416` 原樣重跑 K 退出 0，42 過、0 敗、0 略過。
- UI-21、UI-30 在 jsdom 掛正式 App。合成 GET 以 apps/api/src/modules/analytics/service.py 的 AnalyticsService.view、records、economics 和 summarize 產生資料，經 api/openapi.yaml 驗證。summarize 在 records 套用 detail_roles 前加總分母與計算筆數。兩頁同快照 offset 0、20，各 20 筆 observed，ID 非空互異且可歸屬。矛盾在測試配對摘要與明細時注入。
- apps/admin/src/features/analytics/AnalyticsWorkbench.tsx 的 usePeriod → useCostEvidence → costConflict 只在既有 fullParent 成立時新增核等。保留未完整時已知數值上限、診斷排除、摘要物件隔離與重讀機制。未用授權 total、next_offset 或財務回應判斷完整。

| 觸發與驗收 | 原因與修正 | K 修前 → 修後 |
| --- | --- | --- |
| segmented 唯一 complete 親帶組 40 筆、40 戶、99.99 元 | 原先遇到已出現的組就跳過，後續只擋筆數超額。改以每個 complete 組已知 observations 核對實際筆數，缺席仍檢查正額。 | 親帶 38 × 2.50 加 4.99，共 39 筆 40 戶，線上 1 筆 0.01，符合五類 100 元。原先 6 例仍可讀或收合後顯示 100，修後均拒算。40 筆親帶正常可讀。 |
| complete 父層 groups=[]、40 筆、41 戶、16.40 元 | 原先只擋戶數超額。沿用 customerCount，父分母有效且每筆 observed 均有有效戶數才核等。 | 每筆 0.41 元 1 戶，合計 40 戶。原先 6 例仍可讀或收合後顯示 16.4，修後均拒算。正確 40 戶、40/41、父觀測未知、明細分母空字串均保留可讀。 |
| 財務先到、晚到前收合及客服主管 | 雙入口兩角色沿用既有衝突狀態。 | 修後隱藏單價、來源和下鑽，財務保留已認列收入 5,800，總成本為破折號、貢獻不可計算。查資料缺口後仍拒算。重新核對成本發出第二次摘要 GET，再讀兩頁恢復單價及貢獻。客服主管零財務請求。 |

定稿與回歸使用上文 A–E、G 命令，設 PYTHONDONTWRITEBYTECODE=1。以下全部退出 0，0 敗、0 略過、0 取消。

| 驗收項 | 版本與結果 |
| --- | --- |
| 補充已知組數與一分差異 | A 在 `83fe8eb3e46f4c5f6bad97228d6568a7526ef06f` 150 過，定稿 `3f60982a2d20d916ce479ee54a1ec23d41f682fb` 再跑 150 過。含 J 32 例、K 原 42 例與新增 10 例。客服主管親帶 39 筆 100 元另有線上 0.01，雙入口拒算。雙角色明示 39+1 和合法 40/41 可讀。定稿以另一角色專屬親帶樣本驗證 40/41，另由 records 核對兩種替換摘要前後的授權頁內容相同。 |
| 原驗收與 DEV-12 | A 含跨頁上下差一分、持續遮蔽、重訪、診斷、身分、查詢及快照切換。修正提交啟動 B 645、C 105、D 33 過，E、G 及 git diff --check 通過。D 一則既有 Starlette 棄用警告。後續只變動 A 和本文。去重後 Node 900、Python 33 過。 |

本輪僅改 AnalyticsWorkbench.tsx、ux5-cost-pagination.test.mjs 與本文。沿用既有畫面、API、角色、政策與正式設定，無 DB 或 migration 變更。未啟動服務、瀏覽器或外部整合。含本文完整候選 SHA 由 handoff 及 PR #316 記錄。待 Codex 同版獨審、必要 CI、合併，Windows 與營運驗收由 UX5-KPI 接回。

## PR #316 · 完整父層超筆及缺席零元組的正戶數

Codex 獨審退回 `d4feb81b75aa041a4ff2ac97a61482bb5d986e49`。沿用原基準與 DEV-12，共同基準仍為 `41d531f62959ae2294787298037381fa9c215176`。fetch 時 origin/dev 為 `8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`，其新增差異未涉及 analytics，PR 可合併，保留已發布歷史。

```bash
# L，根目錄 Node v22.23.5、Python 3.12.3
export PYTHONDONTWRITEBYTECODE=1
node --test --test-name-pattern='parent excess|zero online' tests/modules/analytics/ux5-cost-pagination.test.mjs
```

- L 在測試提交 `4f469cd003f76dea2a754ab98a78339ddd81a218`（產品仍為退修版）退出 1，18 過、18 敗、0 略過。正式 App 雙入口、兩角色、財務先到或晚到前收合。合成 GET 沿 K 的 AnalyticsService 與 OpenAPI 驗證。offset 0、20 各 20 筆，失敗均為未出現重新核對按鈕，未收合仍見 20 筆，財務仍見成本。
- apps/api/src/modules/analytics/service.py 的 summarize 先計 len(rows) 與分母，records 才過濾角色。AnalyticsWorkbench.tsx 的 usePeriod → useCostEvidence → costConflict 取得同摘要下依 ID 去重的 Map。只在這條唯讀路徑修正兩項，沿用既有衝突及重讀機制。
- 完整父層 39 筆 40 戶 16.40 元（38 × 0.41 加 0.82），實讀 40 筆各一戶合計 16.39 或 16.40，12 例漏擋。超筆使 fullParent 為假。需在判斷相等前獨立檢查 complete 父層明示筆數上限，只計 observed。
- segmented 父層 40 筆，兩組 observations 均 null。親帶 100 元 40 戶，線上 0 元 1 戶，實讀 40 筆全為親帶各 2.50 元，6 例漏擋。fullParent 成立但 byChain 沒有線上，需在缺席 complete 組核對有效正戶數。保留戶數未知、真零元戶、授權 40/41。

定稿在 L 的 pattern 末尾加 `|parent 39 plus|count only|known 39`，其餘命令不變。中途 `95fa9690a29e2fe235b6c6c048777e7c7182c7ce` 退出 1，30 過、20 敗。另兩敗是把既有 count only 測資的戶數改成 null，該列顯示「不可計算」，與原案例要驗的遮蔽字樣不符。已還原原案例，另以 zero online unknown 驗證缺值。定稿修前 `79b9fe846cdb5e5788ffef94d09e84621100fede` 退出 1，32 過、18 敗。修正 `110d4c84d572845a42f3a92a3a291f1917fe0f36` 重跑相同命令退出 0，50 過、0 敗。以上均 0 略過。

| 觸發與驗收 | 修正與結果 |
| --- | --- |
| 40/39 超筆，金額相等或少一分 | costConflict 在去重並排除診斷後檢查 complete 父層的非空 observations。12 例全拒算，39 筆加一筆 999 元診斷仍可讀。 |
| 缺席組 0 元但明示 1 戶 | 僅在 fullParent 已成立且 complete 組缺席時，沿用 customerCount 判斷有效正戶數。6 例全拒算。真零元戶的 39+1、授權 40/41、缺戶數與明示組筆數對照均通過。未拿授權 total、末頁或財務推定完整。 |
| 雙入口雙角色及收合後財務晚到 | 第二頁觸發後隱藏單價、來源與下鑽，保留已認列收入 5,800，總成本為破折號、貢獻不可計算。查看缺口仍拒算，重新核對後第二次摘要 GET 與兩頁恢復正確單價及貢獻。客服主管無財務 GET。 |

上文 A–D 均在修正提交啟動，設 PYTHONDONTWRITEBYTECODE=1，之後只補本文。A 190 過（含跨頁超額與少一分、重訪去重、快照／身分／查詢隔離及前輪 J、K），B 645 過（含 DEV-12 成本守恆及快照），C 105 過，D 33 過（既有 Starlette 棄用警告 1）。去重後 Node 940 過、Python 33 過，均退出 0，0 敗、0 略過。G 兩份 tsc 各加 `--incremental false --composite false` 及 `git diff --check origin/dev...HEAD` 退出 0。

本輪僅改 apps/admin/src/features/analytics/AnalyticsWorkbench.tsx、tests/modules/analytics/ux5-cost-pagination.test.mjs 與本文。API、授權、政策、正式設定、畫面設計與 DB 均未改，無 migration。只測記憶體 App 與合成 GET，未啟動服務、瀏覽器或外部整合。完整候選 SHA 見本卡 handoff 與 PR #316。待 Codex 同版獨審、必要 CI 與合併，Windows 實機與營運驗收留原卡 UX5-KPI。

## PR #316 · segmented 父層 39 筆，已列完整組跨頁實讀 40 筆

Codex 獨審退回 `e17fc337ce4469ed2d4e0ed3952dcf5d66ab89a7`。前輪 `d4feb81b75aa041a4ff2ac97a61482bb5d986e49` 的 complete 父層與缺席零元組已由 L 覆蓋。本輪沿用原基準 `723698e80e39266ba5c0df249bea68774b44b00f`、共同基準 `41d531f62959ae2294787298037381fa9c215176`。fetch 時 origin/dev 為 `8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`，新增差異未涉及 analytics，PR 可合併，保留已發布歷史。

### 定位與修正邊界

- apps/api/src/modules/analytics/service.py 的 summarize、AnalyticsService.view 先計算父層 len(rows)，分組時保留該數。records 才按角色過濾。api/openapi.yaml 的 AnalyticsGroup.observations 允許 null。
- apps/admin/src/features/analytics/AnalyticsWorkbench.tsx 的 usePeriod 經 AnalyticsCostEvidence.ts 的 useCostEvidence 取得依 ID 去重的同摘要紀錄。costConflict 原先只在 complete 檢查父層上限，40 與 39 不等使 fullParent 為假，親帶組又無明示筆數，金額與戶數未超出便漏擋。
- 僅修改 costConflict。當 segmented 有明示父筆數且 observed 總筆數超界，按摘要所列 complete 組鍵集合核對跨組筆數上限。排除診斷，未列或不可用組不納入此上限。沿用原本完整性與相等檢查，不以授權 total、末頁、財務或本次列組計數推定完整。

### 可重跑的正式 App 對照

```bash
# M，根目錄 Bash、Node v22.23.5、Python 3.12.3
PYTHONDONTWRITEBYTECODE=1 node --test --test-name-pattern='segmented limit' tests/modules/analytics/ux5-cost-pagination.test.mjs
```

tests/modules/analytics/ux5-cost-pagination.test.mjs 只在合成 Facts 與 GET 配對製造差異。merge_guided 將兩筆親帶合為同額兩戶，正式 view 產生 39 筆母體，再隱去親帶組筆數。records 取原 40 筆，少一分版只調一筆親帶。沿用上文 OpenAPI 驗證與 jsdom，兩入口、兩角色、offset 0 和 20 各 20 筆，ID 非空互異。

| 觸發 | 修前 → 修後 |
| --- | --- |
| 單組親帶 39 筆 40 戶 16.40 元 | 40 筆共 16.40 或 16.39。原先 12 例漏擋，修後均拒算。 |
| 親帶 38 筆、線上 1 筆 | 實讀親帶 39 加線上 1，共 100 或 99.99。原先 12 例漏擋，修後均拒算。 |
| 財務先到或晚到前收合、客服主管 | 原先仍見 20 筆或收合後仍見 16.4／100。修後隱藏單價、明細與下鑽，收入保留 5,800，總成本顯示破折號，貢獻不可計算。查看缺口仍拒算，重新核對後第二次摘要 GET、兩頁可讀，貢獻恢復 5,783.6／5,700。客服主管零財務 GET。 |
| 合法對照 | 單組與跨組 40/40、40/41，單組 39 加 999 元診斷，20 例均可讀。 |

M 的兩次初測 `0f184361c1c547ac69f399b1338912c0b6cdaf38` 與 `ac03b44f0c2e5187bc56ef57727701065e21ab6a` 各退出 1，16 過、28 敗。除漏擋外，先後各有 4 例測試預期誤差，已改按摘要單價檢查 41 戶、扣除授權外線上 0.01 元。定稿 `c0db2d7067169aef88c72620d44e0acca0874b65` 仍用退修版產品碼，退出 1，20 過、24 敗，均缺少重新核對。修正 `cbaeb8a4fae8344c5cb337b62de1321ca3d7eef5` 同命令退出 0，44 過、0 敗。各次 0 略過、0 取消。

### 本輪回歸與交接

A–D、G 在 `cbaeb8a4fae8344c5cb337b62de1321ca3d7eef5` 啟動，之後只補本文。沿用上文命令，設 PYTHONDONTWRITEBYTECODE=1，G 兩份 tsc 各加 `--incremental false --composite false`。A 234 過（含 M、L、重訪去重、上下差一分、身分／查詢／快照切換），B 645 過（含 DEV-12 incomplete summary 缺組、unavailable 與快照），C 105 過，D 33 過（既有 Starlette 棄用警告 1）。不重計 M，共 Node 984、Python 33 過，0 敗、0 略過、0 取消。A–D、兩份 G 及 `git diff --check origin/dev...HEAD` 均退出 0。

本輪僅改 AnalyticsWorkbench.tsx、ux5-cost-pagination.test.mjs 與本文。無 API、授權、DB、migration、政策、正式設定或畫面設計變更。未啟動服務、瀏覽器或外部串接。含本文完整候選 SHA 見本卡 handoff 與 PR #316。待 Codex 同版獨審、必要 CI、合併，Windows 與營運驗收留 UX5-KPI。
