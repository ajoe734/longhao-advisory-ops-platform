# UX5-KPI-DEV｜經營分析快照一致與完整性狀態操作 — 證據

- Task: `UX5-KPI-DEV`（development_for `UX5-KPI`）
- 開工基準：首提交 `32de0fd119698a678a475baf97c706ada4f3809b` 的父提交為
  `6ba5bca48f86f4ae4c6807ecbb759c8e29d6aa28`（`git show -s --format='%H %P' 32de0fd` 核對一致）。
- 正式入口：`UI-21` `/crm/funnel`（`apps/admin/src/platform.ts:53,68`、`apps/admin/src/screens/index.ts:49` →
  `FunnelScreen`，`apps/admin/src/screens/operations.tsx:125-129`）。身分不具 `sales_supervisor`／`marketing`
  角色（本卡合成身分 `finance-operator`／`delivery-operator` 皆非）時渲染 `AnalyticsWorkbench`
  （`apps/admin/src/features/analytics/AnalyticsWorkbench.tsx:240-279`）。
- 設計依據：`docs/ux-v5/text/UC_21.txt`（UC-21-H，第 334-377 行）、`docs/ux-v5/text/S21_4.txt`（S21.4 全文）、
  `api/openapi.yaml`（`AnalyticsOverview`/`AnalyticsRecordResult`/`AnalyticsEconomics`，第 29885-30288 行）。
- write_scopes（逐檔，非目錄授權）：`apps/admin/src/features/analytics/AnalyticsWorkbench.tsx`、
  `apps/admin/src/features/analytics/analytics.css`、`tests/modules/analytics/ux5-snapshot-consistency.test.mjs`、
  `tests/modules/analytics/ux5-snapshot-evidence.md`、`apps/admin/src/App.tsx`（本輪未改動，僅經正式 App
  掛載驗證）、`tests/modules/analytics/test_ux5_snapshot_consistency.py`（CI「no tests ran」修正後納入）。
  `tests/modules/analytics/` 目錄內若有本卡以外的新檔，不在本卡授權範圍。
- 本輪基準：
  1. 原候選 `79bdc9777d8f7dc3f5f62bba81a8f0eab12eb19d`（PR #148，整合基準
     `d195250229c5bb19ce0239b116cdea733fce9624`）經 Codex 第一輪獨審 `reopen` 退修
     （`codex-20261215T072113Z-1ec32399`：快照/版本不符、成本未知仍列數字、測試固件不符 OpenAPI）。
  2. 修正後候選 `0e160bec532d011d43b340f23b9b494c16aae548`（整合基準含 `8c74b30`/`b0916bc`/`2f09e20`/
     `3459564`/`884c89b`）經 Codex 第二輪獨審 `reopen` 退修（`codex-20261215T101430Z-12724eff`：分層完整性
     判斷缺口、下鑽分層與回應不符、延遲操作證據不足、evidence.md 目錄授權敘述）。
  3. 修正後候選 `514d3390afad3a368266849f5955f57901c3b4e5`（整合基準
     `ff4ebf14543d1a4a47b88b1948778c2066dab16b`）經 Codex 第三輪獨審 `reopen` 退修
     （`codex-20261215T111547Z-e65ea1a9`：前輪 finding 1 的分層成本缺漏連續兩輪退修未消除、
     DrillRecords 未核對 `record.at`／`sources[].at` 與查詢期間或快照是否一致）。本文件接續記錄
     第三輪兩項 finding 的修正與驗證；UC-21-H/S21.4 逐項對照表沿用前版第一輪結論並補上先前新增的
     步驟 01／04／05 與預測/實現欄位更正（見下表）。

## Codex 第一輪退修 finding 逐項修正（候選 `79bdc977`→`0e160be`）

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、結果與證據位置 | 未解／不適用 |
| --- | --- | --- | --- | --- |
| 1. 回傳快照或版本不符仍混列（`AnalyticsWorkbench.tsx:7-23,74-78,106-126,164-185,230-234` 只帶出 `as_of`，未比對回應） | 新增 `snapshotMismatch()`（`AnalyticsWorkbench.tsx:37-51`），核對子回應 `period.start/end`、`mode`、`metric_version`、`period.as_of` 與請求端一致；`DrillRecords`（`:143-147`）另核對 `metric`/`source_version`。頂層 `metrics` 請求也核對 `period`/`mode`（`:245-246`）。三個 `useAnalytics` 呼叫改傳 `validate` 參數（`:94,106-108`） | 舊版：`recordsPage` 回傳錯配 `as_of`／`source_version` 時正常顯示（`git stash` 暫還原驗證，見下方「可否證性」）。新版：`a drill-down response for the wrong as_of or source_version is rejected, and rereading a consistent response recovers` / `a service-economics response for the wrong mode or metric_version is rejected, and rereading a consistent response recovers` 兩例皆先出現 `role="alert"` 且不顯示錯配資料，點「重試」重讀一致資料後正常顯示 | `node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs`：8/8 pass（見下表） | 無 |
| 2. 成本未知仍列確定數字（`MetricRows:147-156`、`ServiceEconomics:184-185` 直接格式化值，未核對 `state`） | 新增 `trusted(state, value)`（`:55-57`）：`state` 非 `complete`/`partial` 時一律視為不可信，忽略欄位本身是否為 `null`。套用於 `MetricRows` 的指標值／分層值（`:181,184`）及 `ServiceEconomics` 的五類成本、總服務成本、服務貢獻（全體與各鏈，`:218-224`）；`consolidated`/`chains[].flows`（收入）維持不經 `trusted`，因正式 `AnalyticsService.economics()`（`apps/api/src/modules/analytics/service.py:170-183`）本就允許收入獨立於 `state` 保留 | 舊版：`unavailableMetric.value="76543"` 時仍顯示「76,543 元」；`economics.state="unavailable"` 但 `contribution`/`total_cost`/`chains[].total_cost` 非 null 時仍顯示「4,999.99」「800.01」「300」。新版：兩情境皆改顯示「不可計算」或「—」，收入（`consolidated.collected="10200"`）仍正常顯示 | `node --test`：`a partial metric discloses...never shows a number even when one is present`、`a cost-unavailable service-economics response keeps verified revenue visible...` 兩例 pass | 無 |
| 3. 測試未證明所稱情境、固件不符 OpenAPI（`:60-81,139-161,198-218,287-300`；摘要缺 `mode`，`records`/`economics` 缺 `period`/`mode`/`metric_version`/`metric`/`source_version`，`AnalyticsRecord.state` 誤用 `"complete"` 而非 `observed/pending/excluded/diagnostic`） | 重寫全部測試固件：`envelope()`/`recordsPage()`/`economics()` 一律帶出 `period`（含 `as_of`）、`mode`、`metric_version`；`recordsPage()` 另帶 `metric`/`source_version`，record `state` 改 `"observed"`（`ux5-snapshot-consistency.test.mjs:66-105`）。測試 2 改以 `nativeValueSetter` 觸發真實日期輸入變更（`:167-180`），驗證送出期間確實由 `2026-12-01` 變為 `2026-11-01`（`:264`），而非僅切換 `mode` | 固件缺漏在前版因 UI 未核對這些欄位而「意外通過」；本輪固件補齊後，若移除對應驗證邏輯（見「可否證性」突變）測試會失敗，證明固件已具否證力 | `node --test`：全 8 例列於下表；另新增 `tests/modules/analytics/test_ux5_snapshot_consistency.py` 直接呼叫正式 `AnalyticsService`/`MockFacts`（非 UI mock）證明「同 `as_of` 重放一致」「缺一類成本時 `contribution`/`total_cost` 全域轉 `null`、但 `recognized` 收入保留」為真實後端行為，而非前端憑空假設 | CI job 49487464583/152345600830 的根因另見下節；不在本三項 finding 內，獨立記錄修正 |

## Codex 第二輪退修 finding 逐項修正（候選 `0e160be`→本輪新候選）

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、結果與證據位置 | 未解／不適用 |
| --- | --- | --- | --- | --- |
| 1. partial 僅觀察與分層完整性仍有缺口（`MetricRows:181-191` 的 `trusted:55-57` 只看 `group.state`、有值就直接格式化，分層未列狀態或 pending；S03 partial(觀測2待1)／S04 complete(觀測1待0) 顯示同為「100%·分母1」，看不出哪組僅供觀察） | 新增 `completenessNote(state, unit)`（`AnalyticsWorkbench.tsx:59-65`）：`state==="partial"` 時依 `unit` 回傳「暫估」（TWD）或「僅供觀察」（其餘）；`MetricRows` 頂層值（`:192,197`）與每個分層值（`:200-205`）都套用，分層並補上與頂層一致的「觀測 N · 待結果 M」揭露（`:205`），單一共用判斷覆蓋父層與分層，不新增樣本門檻。`trusted()` 本身不變，仍以 `state` 為準（segmented/unavailable 等照舊隱藏數字），保留合法 segmented 完整分層與獨立收入 | 舊版：S03（partial，觀測2·待1）與 S04（complete，觀測1·待0）同為「100%·分母 1」，使用者看不出差異；TWD 分層 `guided_member` partial 時直接顯示「313.33 元」無任何暫估提示。新版：`a partial group discloses its own observed/pending counts and is marked observation-only...` 一例驗證 S03 顯示「100%（僅供觀察）...觀測 2 · 待結果 1」、S04 顯示「100%...觀測 1 · 待結果 0」且不含「僅供觀察」；TWD 分層顯示「313.33 元（暫估）」 | `node --test`：新增第 9 例 pass；另以 `tests/modules/analytics/test_ux5_snapshot_consistency.py::test_one_pending_sample_marks_only_its_own_group_partial_not_a_sibling_group_with_the_same_ratio` 直接用 `AnalyticsService.view()`+ 修改過 `state` 的 `MockFacts` 子類證明「S03 partial(觀測2待1)／S04 complete(觀測1待0) 同為 100%」是真實後端可產生的狀態組合，不是前端臆造的情境 | `service_cost_per_customer` 的分層在 `MissingLabor`（缺人工成本）情境下不會變成 partial/unavailable——這是 `mock_facts.py`/`service.py` 的既有限制，非前端可修，已另以 `test_missing_labor_cost_category_is_invisible_to_the_service_cost_per_customer_groups` 釘住現況並在「未驗範圍」記錄，未在本卡 write_scopes 內修正 |
| 2. 指定分層下鑽卻收到另一分層的回應（沿用 finance-operator／guided_member，`DrillRecords:140-147` 送 `group=guided_member`，但換成同快照同版本的 `online_model` records 仍被接受顯示） | `DrillRecords` 的 `validate` 新增第三項檢查（`AnalyticsWorkbench.tsx:159-160`）：`selected.group !== undefined` 時核對 `value.records` 每筆 `record.group === selected.group`，任一筆不符即拒顯並可重試；未指定分層時（`selected.group === undefined`）略過此檢查，不影響既有未分層下鑽、合法空頁（`records.some` 對空陣列為 `false`）與分頁行為 | 舊版：換成 `online_model` 的 records（`service_cost_per_customer` 情境）仍顯示「共 2 筆授權紀錄」。新版：`a drill-down into one group that answers with another group's records is rejected, and a correctly-scoped reread recovers` 先出現 `role="alert"`「分層與目前查詢的分層不一致」且不顯示錯配紀錄，重試後以正確分層資料復原、無殘留 alert | `node --test`：新增第 10 例 pass；突變移除該檢查後第 10 例即時失敗（見「可否證性」） | 無；未指定分層（測試 1/2/3/4/6）、空頁（測試 4）與分頁控制項不受此檢查影響，仍照既有邏輯運作 |
| 3. 延遲操作與逐項證據仍不足（舊測試 2 先 resolve 兩下鑽才切期間；未覆蓋「實改日期」「同篩選套用刷新」各自在下鑽待決時發生，也未驗新快照的來源 ID／版本／筆數／選取；另查出 `BASE_AS_OF` 註解聲稱「harness 時鐘已固定在 2026-12-15」但 `initialFilters()` 其實讀真實系統時鐘，跨月測試會脫鉤） | 新增兩例（`:535-583`、`:585-620`）：各自在下鑽請求待決（不 resolve）時，一例改用 `setPeriod()` 送出真正不同且跨入 2027-01 的期間（`2026-12-15～2027-01-15`）、另一例在未更動任何篩選下直接「套用」做同篩選刷新；兩例都先確認舊下鑽面板清除、舊請求 `abort()`，新快照（新 `metric_version`／新 `source_version`／新 `total`）就緒後才讓舊回應遲到 resolve，核對未被復原且新快照的來源版本與筆數正確顯示。另修正固件根因：移除誤導註解，改以 `currentModulePeriod()`（與正式 `initialFilters()` 同演算法，讀同一真實系統時鐘）取代寫死的 `"2026-12-01"`/`"2027-01-01"` 作為 `period()` 預設值（`:37-51,86-88`），使固件在任何執行當下（含跨到 2027-01）都與正式預設請求期間一致，不依賴硬編月份 | 舊版：僅驗證「先送出新期間、後 resolve 兩個已完成下鑽」，未驗待決下鑽期間的日期變更與同篩選刷新，也未驗新快照的來源 ID／版本／筆數。獨立一次性腳本（未提交）同時 patch 外層 Node 行程與 jsdom window 各自的 `Intl.DateTimeFormat.prototype.formatToParts`，讓「無參數呼叫」（`initialFilters()`／固件的 `currentModulePeriod()` 都是這種呼叫）回傳固定的 2027-01-15，模擬「執行當下已跨出 2026-12」：舊寫死固件（`"2026-12-01"`/`"2027-01-01"`）回應時，畫面立即出現 `role="alert"`「回傳資料與目前篩選不一致，請重新查詢。」；改良後的動態固件（`currentModulePeriod()`）回應同一假時鐘下計算出的 `2027-01-01`/`2027-02-01`，畫面正常渲染、無 alert（見下方「可否證性」原始輸出）。新版：兩例皆驗證舊下鑽先清除、舊請求先中止，新資料就緒前無殘留舊紀錄，新資料就緒後顯示正確 `metric_version`／`source_version`／`total`，且固件改用動態期間後不受執行日期影響 | `node --test`：新增第 11、12 例 pass（見下表實跑結果，12/12） | 沒有真的切換系統時鐘跑一次 CI（VM 限制，無法啟動帶假時鐘的 CI runner）；上述假時鐘重現是本機一次性腳本（未提交，流程記錄於「可否證性」），不是 CI 證據 |
| 4. evidence.md 目錄授權敘述與逐檔 `write_scopes` 不符 | 本文件頂部新增「write_scopes（逐檔，非目錄授權）」區塊，列出 `write_scopes` 六個檔案全名，移除原先「屬本卡 write_scopes 內 `tests/modules/analytics/` 目錄的新檔案」這種以目錄代表授權的敘述 | 舊版：暗示整個 `tests/modules/analytics/` 目錄都在本卡授權範圍。新版：逐檔列出，並註明目錄內若有本卡以外新檔不在授權內 | 本文件本節（純文件修正，無可執行命令） | 無；`tests/modules/analytics/test_ux5_snapshot_consistency.py` 已確認在 task 的 `write_scopes` 內（見 `ai-status.sh show UX5-KPI-DEV`），非本卡自行擴權 |

## Codex 第三輪退修 finding 逐項修正（候選 `514d3390`→本輪新候選）

第二輪 finding 1（分層完整性）連續兩輪退修未消除：第二輪的修正（`completenessNote`／`trusted`）只處理
「分層自身 `state` 的 partial/complete 差異」，沒有處理「分層自身 `state` 為 complete，但分層所屬的量測
整體（父層 `state`，或同快照另一端點 `economics()` 的成本分攤）已宣告不完整」這一類——這正是本輪 finding 1
A/B 兩個反例指出的缺口。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1A. 分層成本缺漏：父層 `state="unavailable"`（含 `gaps`）已遮蔽父值，但分層仍無條件列出數字，無暫估或不可計算提示（`MetricRows:187-209` 的分層值僅用 `trusted(group.state, group.value)`，未核對父層 `metric.state`） | 新增 `groupCompleteness(metric, group, missingCostCategories)`（`AnalyticsWorkbench.tsx:70-78`）：`metric.state` 為 `unavailable`／`restricted` 時，不論分層自身 `state` 為何，一律回傳 `{state:"unavailable", gaps: 分層自身gaps或回退父層gaps}`；`MetricRows`（`:247-255`）改用此函式的回傳值（而非直接讀 `group.state`/`group.gaps`）餵給 `trusted()`／`completenessNote()`／`Gaps` | 舊版：`service_cost_per_customer` 父層 `state=unavailable、value="76543"`，分層仍顯示「156.665／124.175／238.33 元」無任何提示。新版：`a cost metric whose own state is unavailable masks its groups' numbers too...` 驗證父值與三個分層數字皆不顯示（含正則排除 `76,543`／`156.665`／`124.175`／`238.33`），並顯示父層的「五類必要成本尚未完整歸集。」缺口說明 | `node --test`：新增第 13 例 pass（見下表 17/17）；突變移除 `groupCompleteness` 內容（直接回傳 `group.state/gaps`）後第 13、14 例立即失敗（見「可否證性」） | 本例為 jsdom 合成防禦性測試（父層 unavailable 但分層仍健康並非真實 `AnalyticsService.view()` 會產生的組合——`summarize()` 的 `gaps` 會同時傳入每個分層的 `summarize()`，正常只會讓分層也一併 `unavailable`），僅作為契約允許但未經後端驗證之形狀的防禦測試，已於上欄「舊版重現」註明 |
| 1B. 分層成本缺漏（跨端點）：`service_cost_per_customer` 這個 metric 自身 `state` 仍為 `segmented`（`metric()` 沒有類別完整性檢查，`test_missing_labor_cost_category_is_invisible_to_the_service_cost_per_customer_groups` 已釘住此後端現況），但**同快照**的 `economics()` 回應已顯示「五類必要成本尚未完整歸集」（`allocations` 缺 `labor`），分層仍顯示確定數字 | 1) 把 `ServiceEconomics` 的 `useAnalytics<Economics>` 抓取從該元件內部提升到 `AnalyticsWorkbench`（`:313-330`），讓 `MetricRows` 能在渲染分層前就拿到同快照的 economics 結果；`ServiceEconomics` 改為純展示元件，接收 `result`/`onRetry` props（`:269-271`）。2) 新增 `missingCostCategories`（`:328-330`）：比對 `economicsResult.value.allocations` 的 `category` 集合與 `costLabels` 的五個既定類別，回傳缺少的類別；僅在 `economicsResult.kind==="ready"` 時計算，未授權或未就緒時為 `[]`（不擴權）。3) `groupCompleteness`（`:74-76`）：`metric.unit==="TWD" && group.state==="complete" && missingCostCategories.length>0` 時回傳 `{state:"unavailable", gaps:["五類必要成本尚未完整歸集。"]}`；僅看 `allocations`（成本分攤清單），不看收入／總帳欄位，避免把「僅缺收入」誤判為「缺成本」 | 舊版（同快照兩端點皆查）：`economics()` 缺 `labor`，總計與貢獻已隱藏、收入正常，但 `service_cost_per_customer` 分層仍顯示「114.165／124.175／153.33 元」。新版：`a cost metric's own groups still report complete, but a same-snapshot service-economics response missing a required cost category masks those groups' numbers too` 驗證三個分層數字皆不顯示、收入（`5,800`）仍正常顯示、分層帶出「五類必要成本尚未完整歸集」；另以 `a revenue-only gap in the same-snapshot service-economics response does not mask a cost metric's groups` 驗證：`allocations` 五類皆齊全、僅 `economics.gaps` 帶收入類缺口（`三條服務鏈須各有收入認列證據...`）時，分層數字（`153.33 元`）維持正常顯示，證明判斷確實綁定 `allocations`／成本，不是籠統看 `economics.state` | `node --test`：新增第 14、15 例 pass；突變移除 `groupCompleteness` 的 TWD 分支後第 14 例立即失敗、第 15 例（收入缺口情境）維持 pass（證明兩者判斷確實分離，見「可否證性」） | `service_cost_per_customer` 的 `metric()` 本身仍無類別完整性檢查（`test_missing_labor_cost_category_is_invisible_to_the_service_cost_per_customer_groups` 現況不變，已更新其 docstring 說明「前端現在靠跨端點比對解決使用者可見症狀，後端不對稱本身未改」）；`write_scopes` 不含後端檔案，依指示未改 `mock_facts.py`/`service.py` |
| 2. DrillRecords 未核對 `record.at`／`sources[].at` 與查詢期間或快照是否一致：外層 envelope（`period`/`mode`/`metric_version`/`metric`/`source_version`）全部一致時，`records` 內個別紀錄或其 `sources` 的時間仍可能屬於另一快照或已被新期間排除（`DrillRecords:190-206` 原本只核對外層與 `metric`/`source_version`/`group`，未核對 `record.at`／`source.at`） | 新增 `withinPeriod`／`notAfterSnapshot`／`recordMatchesSnapshot`（`AnalyticsWorkbench.tsx:80-96`），比照後端 `Period.contains`（`domain.py:110-111`：`at<=as_of` 且台北半開期間內）與 `records()` 的 `sources` 篩選（`service.py:131`：僅核對 `at<=as_of`，不比對期間，保留合法早期引用）；`DrillRecords` 的 `validate` 鏈新增第四項檢查（`:200-206`）：任一 `record` 未通過 `recordMatchesSnapshot` 即拒顯並可重試 | 舊版（finance-operator／mock_reconciliation／`[2026-12-01,2027-01-01)`）：A. 外層仍答覆 2026-12-02 02:30Z 的快照，但 `records` 換成 2026-12-11 的兩筆（晚於宣稱的 `as_of`）仍顯示「共 2 筆授權紀錄」；B. 僅把首筆來源換成晚於 `as_of` 的 `source-3` 仍顯示；C. 起始日改為 `2026-12-03`（快照 `2026-12-12`，本應排除 `2026-12-02` 的舊紀錄）但回應仍帶出該筆舊紀錄，仍顯示「共 1 筆授權紀錄」。新版：`a drill-down response for the right snapshot, metric and group but with a record or source timed outside the queried period/snapshot is rejected...` 驗證 A/B 兩情境皆先出現 `role="alert"`「回傳資料含不屬於目前查詢期間或快照的紀錄」且不顯示錯配資料，重試後以合法資料復原；`submitting a narrower period that legitimately has no automatic-reconciliation records rejects a response reusing an earlier, now-excluded period's records...` 驗證 C 情境同樣被拒顯，重試後正確顯示「這個期間沒有可檢視的來源紀錄」（真正空資料，非 alert） | `node --test`：新增第 16、17 例 pass；突變移除 `recordMatchesSnapshot` 檢查後兩例立即失敗（見「可否證性」） | 無；本檢查不影響既有未分層／已分層下鑽、合法空頁（`records.some` 對空陣列為 `false`）與分頁行為（測試 1-12、13-15 全數維持 pass） |

修正過程中另外發現並修正兩處既有測試固件的時點缺陷（新檢查上線後才會顯現，與上述兩項 finding 的本質相同——
固件本身的內部一致性沒有先被驗證過）：

- 測試「changing the date while a drill is pending...」（原 `:535-583`）：新期間起於 `2026-12-15`，但沿用
  `BASE_AS_OF`／紀錄 `at` 均為 `2026-12-12`，早於新期間起日，正式 `Period.contains` 不會接受這種組合（即
  Codex 本輪點出的「測試:101-112,535-627 的新期間從 12/15 開始,卻用 12/12 的 as_of、record.at 回 3 筆」）。
  改為新期間 `[2026-12-02, 2027-01-02)`（同樣與 `DEFAULT_PERIOD` 不同、同樣跨月），`BASE_AS_OF`／紀錄 `at`
  落在此期間內，`setPeriod()` 送出的期間與回應期間一致。
- 測試「resubmitting the exact same filters...」（原 `:589-627`）：期間沿用動態 `DEFAULT_PERIOD`（當下真實
  月份），但 `as_of`／紀錄 `at` 用固定的 `STALE_AS_OF`/`BASE_AS_OF`（2026-12）；今天（本輪執行當下）恰好就是
  2026-12，故舊測試巧合通過，但換到任何其他月份執行就會因為新檢查而失敗（`record.at` 落在期間外）。改為
  新增 `DEFAULT_PERIOD_STALE_AS_OF`/`DEFAULT_PERIOD_FRESH_AS_OF`（`:52-59`，皆由 `DEFAULT_PERIOD.start` 推導，
  恆落在 `DEFAULT_PERIOD` 內），依構造正確、不依賴執行當下月份，未另外跑假時鐘腳本重現（與下方「固件期間
  寫死 vs 動態」不同，那是既有歷史章節，本次只在同一原理下修正新發現的個案，以邏輯推導取代重跑假時鐘）。

## 新增 CI 查證：run 49487464583 / job 152345600830（attempt 1）

- 以 `gh run view 49487464583 --job 152345600830 --log-failed` 取得真實失敗步驟（非由步驟名稱推斷）：
  失敗步驟為 `.github/workflows/ci.yml:29-36`「Module test suites」，在逐目錄迴圈跑到
  `tests/modules/analytics/` 時輸出 `no tests ran in 0.01s`，使該次 `pytest` 以非零碼結束，迴圈記
  `status=1`，整個 job 最終 `exit code 1`。
- 實際命令：`python -m pytest -q -p no:cacheprovider "tests/modules/analytics/"`。該目錄原本只有
  `ux5-snapshot-consistency.test.mjs`（Node 測試）與 `ux5-snapshot-evidence.md`，沒有任何 `pytest` 可收集
  的 `test_*.py`，故為真正的「零收集」，不是用於掩蓋其他失敗的推斷。
- 確認是本卡（同目錄）範圍內的問題，非共用根因：`tests/modules/audit/ux5-read-recovery.md:64` 記錄過同一
  CI 模式在 `tests/modules/audit/` 的既有先例，當時由該卡唯一寫入者新增
  `tests/modules/audit/test_ux5_read_recovery.py` 解決；本卡依相同既有模式，在同目錄新增
  `tests/modules/analytics/test_ux5_snapshot_consistency.py`（屬本卡 write_scopes 內 `tests/modules/analytics/`
  目錄的新檔案，未改動其他任務的檔案或目錄）。
- 修正後本機以 `.github/workflows/ci.yml` 相同指令驗證：`PYTHONPATH=.:apps/api/src python3 -m pytest -q
  -p no:cacheprovider tests/modules/analytics/` → `2 passed`（見下表），不再是 `no tests ran`。

## UC-21-H / S21.4 條目逐項對照（延續前版第一輪結論，本輪補步驟 01／04／05 並更正步驟 02 的過度宣稱）

| UC-21-H / S21.4 條目 | 正式入口依據 | 對應測試 |
| --- | --- | --- |
| 步驟 01：選來源、服務、規則版本、期間與成熟 cohort；全名單含成功／拒絕／未接觸／原價續約／流失 | **部分覆蓋、有缺口**：`AnalyticsWorkbench` 的篩選表單只有資料模式／起始日／結束日（`:255-266`），沒有來源／服務／規則版本／成熟 cohort 的獨立選取器，也沒有「全名單」檢視；成熟 cohort 與分層資訊改由查詢結果本身的 `metric.groups`／`gaps` 呈現（查完才看得到，不是查前選）。這是 S21.4 設計與現有 `AnalyticsOverview`／`AnalyticsRecordResult` 契約間的落差，非本輪新缺陷；依 UI Design Contract 不可自行擴充畫面，留待母卡 `UX5-KPI` 或既有畫面規格變更流程處理 | 無（契約未提供對應欄位，無法以現有 `/api/v1/analytics/*` 端點驗證） |
| 步驟 02：分列固定收入／收現／退款、直接成本／共用分攤；**不含**「預測與已實現分開」（見下方更正） | `ServiceEconomics`（`AnalyticsWorkbench.tsx:198-238`）以 `flowLabels`／`costLabels` 分列 `consolidated`／`chains[].flows`／`cost_totals`／`chains[].costs`；成本類欄位另經 `trusted(data.state, ...)` 核對完整性 | `metrics, drill-down and service-economics for one mount share a single snapshot and period`；`a cost-unavailable service-economics response...` |
| 步驟 03：從差異下鑽具體案件及成本 | `MetricRows`→`DrillRecords`（`AnalyticsWorkbench.tsx:136-172`）每筆記錄含 `sources`（module/resource/id/at/version/link）；指定分層下鑽另核對 `record.group` 與所選分層一致 | 同上；及 `switching metrics mid-flight...`、`a drill-down response for the wrong as_of or source_version...`、`a drill-down into one group that answers with another group's records is rejected...` |
| 步驟 04：建立連既有模組的改善措施與觀察期（規則改版／服務容量／研究重用／對帳改善各自有責任人） | **不在本 feature 範圍**：`AnalyticsWorkbench` 是唯讀分析畫面，沒有「指派改善措施」的寫入操作；UC-21-H 本身的「下一角色及交接」已明定此步驟交 `UC-11/12`（規則與業務）、`UC-14`（服務）、`UC-15`（成本）、`UC-06/08`（研究交付）等既有模組負責，「非另建無目的紀錄系統」 | 無（依設計本就不應由本 feature 測試或實作） |
| 步驟 05：成熟後比較同口徑結果與品質（不只看顧問費，也看留存／客訴／退款／淨貢獻） | **部分覆蓋**：單次查詢內已用 `metric_version` 確保同口徑（`snapshotMismatch()`），但「比較觀察期前後兩次查詢結果」沒有內建的前後比對視圖——使用者得自行查詢兩次再手動比較；跨期比較本身不在 `AnalyticsOverview` 契約內 | 單次查詢同口徑：`metrics, drill-down and service-economics for one mount share a single snapshot and period`；跨期比較：無（不在契約內） |
| S21.4 正文：「物件依本案來源帶入」「資料時點」—指標、下鑽、服務經濟須同一快照與期間 | `envelope={period, mode, metric_version}` 由頂層 `result.value` 統一傳給 `DrillRecords`、`ServiceEconomics`（`AnalyticsWorkbench.tsx:273-276`），並經 `snapshotMismatch()` 核對回應本身 | `metrics, drill-down and service-economics for one mount share a single snapshot and period`；兩個快照不符測試；兩個延遲操作（實改日期／同篩選刷新）測試 |
| 例外 1｜分母不成熟／樣本不足 → 僅列觀察，不當可比較排名；不刪失敗名單 | `metric.state === "partial"` 時同時顯示 `value` 與 `observations`／`pending`（`MetricRows`，`AnalyticsWorkbench.tsx:198`），並以 `completenessNote()` 標「僅供觀察」；分層（`group.state`）比照辦理，不再只看父層 | `a partial metric discloses its value with pending/observed counts...`；`a partial group discloses its own observed/pending counts and is marked observation-only...` |
| 例外 2｜成本或合法客戶實績不足 → 顯示暫估／不可計算與缺口，不當零成本或零獲利 | `trusted(state, value)` 一律以 `state` 為準，`state` 非 `complete`/`partial` 時忽略欄位數值（`AnalyticsWorkbench.tsx:55-57`），`ServiceEconomics`／`MetricRows`（含分層）皆套用；`TWD` 單位且 `state==="partial"` 時由 `completenessNote()` 標「暫估」；`gaps` 列出具體缺口 | `a partial metric discloses...never shows a number even when one is present`；`a cost-unavailable service-economics response...`；`a partial group discloses...`（`guided_member` 暫估） |
| S21.4 共用狀態｜權限受限 → 彙總可見、敏感明細不返回，不能匯出繞過 | `useAnalytics` 將 403 轉為訊息「目前身分無權查看此資料」而非顯示資料（`AnalyticsWorkbench.tsx:104-105`） | `permission-denied, a generic read failure and a genuinely empty result stay distinct and each recovers` |
| S21.4 共用狀態｜載入／空／失敗／未知／恢復（§2.2） | `Load<T>` 三態＋`Status` 元件（`AnalyticsWorkbench.tsx:31,120-124`）；快照／版本不符、分層不符與一般讀取錯誤共用同一 `role="alert"`＋重試復原路徑 | `permission-denied...`；快照不符測試；`a drill-down into one group that answers with another group's records is rejected...` |
| 跨子流程｜身分切換須視為新 cohort／新權限，不得延續舊選取 | `App.tsx:204` 畫面容器 `key={`${identity?.key ?? "anonymous"}:${location}`}` 隨身分改變而整個 remount（本輪未修改） | `switching identity mid drill-down remounts the workbench and discards the stale selection and request` |

### 更正：步驟 02／S21.4「預測與已實現分開」不在本輪驗證範圍內

前版聲稱已驗證「預測與已實現分開」，但現行 `AnalyticsEconomics` 契約（`api/openapi.yaml`）與
`ServiceEconomics`（`AnalyticsWorkbench.tsx:198-238`）只有 `consolidated`／`chains[].flows`／`entries`／
`allocations` 等**已實現**帳務欄位，沒有任何「預期貢獻」或「預測」欄位（對照 S21.4 設計稿
`docs/ux-v5/text/S21_4.txt`「預期貢獻／已實現貢獻」欄與「預測不是已認列收入，不能混績效」的要求）。前版用
`entries`/`allocations` 為空陣列時的畫面表現，推論「預測與已實現已分開」，但那只是「沒有已實現帳務可顯示」，
跟「有預測資料且與已實現分開呈現」是兩回事——現有契約根本沒有預測資料可供測試。本輪移除此項過度宣稱，
改列為未驗（見下方「未驗範圍」）。

## 可否證性：突變測試

於隔離修改（修改後立即以 `node --test` 確認指定案例失敗，再以 `Edit` 還原至與本輪候選零 diff，未 commit 突變版本）：

| 突變 | 位置 | 預期失效案例 | 實際結果 |
| --- | --- | --- | --- |
| 移除 `useAnalytics` cleanup 的 `request.abort()`（沿用前版驗證，邏輯未變） | `AnalyticsWorkbench.tsx:115` | 指標中途切換／送出新期間不應留舊下鑽 | 同前版結論（`switching metrics mid-flight...`、`switching identity mid drill-down...` 失敗） |
| `DrillRecords` 移除 `validate` 參數（改回 `useAnalytics<RecordPage>(fetcher, query, retry)`） | `AnalyticsWorkbench.tsx:143-147` | 錯配 `as_of`／`source_version` 的下鑽回應應被拒顯 | `a drill-down response for the wrong as_of or source_version is rejected...` 於 `until(() => find('[role="alert"]')?.textContent.includes("快照時間與目前查詢不一致"))` 逾時失敗（5.6s timeout） |
| `ServiceEconomics` 移除 `validate` 參數 | `AnalyticsWorkbench.tsx:200-202` | 錯配 `mode`／`metric_version` 的經濟回應應被拒顯 | `a service-economics response for the wrong mode or metric_version is rejected...` 同樣逾時失敗 |
| `ServiceEconomics` 的五類成本／總服務成本／服務貢獻改回直接 `amount(data.xxx)`（移除 `trusted`） | `AnalyticsWorkbench.tsx:218-224` | `state="unavailable"` 但欄位非 null 時應顯示「不可計算」而非數字 | `a cost-unavailable service-economics response...` 於 `assert.doesNotMatch(text(), /4,999\.99/)` 失敗，實際文字含「服務貢獻4,999.994,999.99」「總服務成本800.01300」 |
| `MetricRows` 指標值改回 `metric.value === null ? ... : amount(...)`（移除 `trusted`） | `AnalyticsWorkbench.tsx:181` | `unavailableMetric.value="76543"` 時應顯示「不可計算」而非數字 | `a partial metric discloses...` 於 `assert.doesNotMatch(text(), /76,543/)` 失敗，實際文字含「76,543 元」 |
| `DrillRecords` 的 `validate` 移除第三段分層核對（還原成只核對 `metric`/`source_version`） | `AnalyticsWorkbench.tsx:159-160` | 指定 `guided_member` 卻收到 `online_model` 的 records 應被拒顯 | `a drill-down into one group that answers with another group's records is rejected...` 失敗：`assert.doesNotMatch(text(), /共 2 筆授權紀錄/)` 不成立，實際直接顯示「共 2 筆授權紀錄」與 `online_model` 的紀錄 |
| `MetricRows` 的分層移除 `completenessNote`／觀測·待結果揭露（還原成只顯示 `trusted(group.state, group.value)`） | `AnalyticsWorkbench.tsx:200-205` | S03（partial）應標「僅供觀察」且與 S04（complete）的觀測／待結果數不同；`guided_member`（partial，TWD）應標「暫估」 | `a partial group discloses its own observed/pending counts...` 失敗：`s03Segment` 不含「僅供觀察」且 S03/S04 的「觀測/待結果」行都消失，`guidedSegment` 不含「（暫估）」 |
| `groupCompleteness` 改回只回傳 `{state: group.state, gaps: group.gaps}`（本輪，不含父層／跨端點判斷） | `AnalyticsWorkbench.tsx:70-78` | 父層 `unavailable` 時分層應一併遮蔽（第 13 例）；`service_cost_per_customer` 分層在同快照 `economics()` 缺 `labor` 時應遮蔽（第 14 例） | 兩例皆失敗：第 13 例 `assert.doesNotMatch(text(), /156\.665|124\.175|238\.33/)` 不成立（分層數字正常顯示）；第 14 例 `assert.doesNotMatch(text(), /114\.165|124\.175|153\.33/)` 不成立。第 15 例（僅缺收入，`allocations` 齊全）仍 pass，證明本輪修正前就已有「收入缺口不應觸發遮蔽」的正確行為，不是本次新增的假保護 |
| `DrillRecords` 的 `validate` 鏈移除 `recordMatchesSnapshot` 檢查（本輪新增的第四項） | `AnalyticsWorkbench.tsx:200-206` | 外層一致但 `record.at`／`source.at` 晚於 `as_of`（第 16 例）或早於新期間起日（第 17 例）的回應應被拒顯 | 兩例皆失敗：第 16 例兩個子情境（records 換成未來紀錄、單一 source 換成未來來源）皆逾時等不到 `role="alert"`，實際分別顯示「共 2 筆授權紀錄」與含 `source-3` 的紀錄；第 17 例逾時等不到 alert，實際顯示「共 1 筆授權紀錄」（本應排除的舊期間紀錄） |

每次突變後以 `git diff --stat` 確認作用範圍僅該行，還原後再次以 `git diff --stat` 確認淨 diff 為零，才回到標準候選重跑全部 17 例確認皆通過。

### 固件期間寫死 vs 動態（跨月）重現

獨立一次性腳本（未提交，流程如下，供重現）：以 `new JSDOM(...)` 建立視窗後，在 `window.eval(script)` 之前
覆寫 `window.Intl.DateTimeFormat`，讓其 `formatToParts()` 在「無參數呼叫」時固定回傳
`{ year: "2027", month: "1", day: "15" }`（`initialFilters()` 與測試固件的 `currentModulePeriod()` 都是這種
無參數呼叫；有參數的呼叫正常轉呼叫原生實作不受影響）；同時在外層 Node 行程對 `globalThis.Intl.DateTimeFormat`
做同樣覆寫，讓固件自己算出的「動態期間」也站在同一個假「現在」。分別以「寫死 `2026-12-01`/`2027-01-01`」與
「動態 `currentModulePeriod()`」兩種固件回應同一個假時鐘下的 `/metrics` 請求：

```
dynamic (fixed-algorithm) period under fake clock: { start: '2027-01-01', end: '2027-02-01' }
old hardcoded fixture (2026-12-01/2027-01-01) responding under a 2027-01-15 fake clock -> alert: 回傳資料與目前篩選不一致，請重新查詢。重試
fixed dynamic fixture (currentModulePeriod()) responding under the same fake clock -> alert: (none, rendered normally)
```

即：寫死期間的舊固件，在真實（或任何）執行時鐘跨出 2026-12 時會被 UI 自己的 `snapshotMismatch()` 判定為
「篩選不一致」而全數擋下（對應第二輪 finding 3 的「原 8 例會因固件仍假設 12 月而全數失敗」）；改用與正式
`initialFilters()` 同演算法的動態期間後，同一假時鐘下兩邊算出的期間必然一致，不再出現此類失敗。本腳本與
其輸出僅為單次本機重現，未提交至 repo，也不是 CI 證據。

## 實跑命令與結果

| 命令 | 版本 | 結果 | 備註 |
| --- | --- | --- | --- |
| `node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs` | Node v22.23.5 | `tests 17 / pass 17 / fail 0` | 本輪候選；12 例延續自前版（含修正兩處固件時點缺陷，見上節），5 例新增（finding 1A 一例、finding 1B 兩例、finding 2 兩例） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/` | pytest（`~/.local/bin/pytest`） | `4 passed` | 與前版相同（本輪未新增 `.py` 測試，`test_missing_labor_cost_category_is_invisible_to_the_service_cost_per_customer_groups` 僅更新 docstring 說明前端現已跨端點解決使用者可見症狀，斷言與後端現況不變） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_analytics.py tests/modules/analytics/` | 同上 | `26 passed, 1 warning in 100.51s` | 22（`qa/test_ux_v4_analytics.py`）＋4（本卡）；warning 為既有 `httpx`/`starlette` 棄用提示，與本卡無關 |
| `npm run build --prefix apps/admin` | vite 8.3.8 | `✓ built in 613ms`（`tsc -b && vite build` 均成功） | 僅有 chunk size 建議性警告，非錯誤；`tsc -b` 通過確認 `groupCompleteness`／提升後的 `economicsResult`／`ServiceEconomics` 新簽章型別正確 |

`apps/admin` 的 `node_modules` 在本工作樹（worktree 不共用）本輪又缺失 `jsdom`。由於該目錄是指向
canonical 倉庫 `apps/admin/node_modules` 的符號連結（跨工作樹共用），直接 `npm install` 會被 Supervisor
guard 拒絕（避免同時修改其他工作樹共用的依賴）。改以 `tar --exclude='.git' --exclude='node_modules'` 將目前
工作樹（含未提交變更）複製到 `/tmp` 隔離目錄，於該隔離副本內 `npm install --offline`（未新增/變更
`package.json`，本倉庫 `apps/admin` 原無 `package-lock.json`），並以 `diff`／`cmp` 核對隔離副本的原始碼檔案
與本工作樹逐位元組相同後，所有 `node --test`／`npm run build` 均在該隔離副本執行；`PYTHONPATH` pytest 指令
不受 `node_modules` 影響，直接在本工作樹執行。

## 狀態種類區分與安全恢復

- **回傳快照／版本不符**（新增）：`snapshotMismatch()` 核對子回應的 `period`/`mode`/`metric_version`（及下鑽的
  `metric`/`source_version`）與請求端一致；任何一項不符即以 `role="alert"` 拒顯，訊息區分「篩選不一致」／「口徑
  版本已變更」／「快照時間不一致」／「來源版本不一致」四類，點「重試」對同一端點重新查詢，一致資料到達後正常
  顯示且無殘留 alert。
- **成本或指標完整性不足**（新增 `trusted()` 統一判斷）：`state` 非 `complete`/`partial`（即 `unavailable`／
  `restricted`／`segmented`）時，不論欄位本身是否為 `null`，一律視為不可信而不格式化成數字；已驗證收入
  （`consolidated`/`chains[].flows`）則不受此限制，因其可獨立於成本完整性存在（對應正式後端
  `AnalyticsService.economics()` 行為）。
- **快照不符**（延續）：若指標、下鑽、服務經濟分屬不同 `as_of`／期間即違反單一快照假設；測試 1 以
  `assert.equal(seen.economics[0].searchParams.get("as_of"), BASE_AS_OF)` 等斷言鎖定同一快照與期間參數。
- **期間切換期間**（延續，測試 2 本輪改為真實日期變更；本輪另新增「下鑽待決時實改日期」「下鑽待決時同篩選
  刷新」兩情境）：送出新期間或同篩選刷新時，舊下鑽面板先清除、舊請求先中止，新資料就緒前顯示「載入中」而非
  舊資料，新快照就緒後顯示新的 `metric_version`／`source_version`／筆數，遲到的舊回應不會復原。
- **成本缺漏**：`ServiceEconomics`／`unavailableMetric` 以 `gaps` 陣列列出具體缺口文字（如「缺乏來源」「五類必要
  成本尚未完整歸集。」），而非以 0 或空白代替。
- **樣本不足**（本輪擴及分層）：`partial` 狀態的指標與其每個分層都同時揭露各自的 `observations`／`pending`，
  並以 `completenessNote()` 標「僅供觀察」（比例／時間單位）或「暫估」（`TWD` 單位），供使用者判斷是否足以
  視為可比較結果；父層與分層共用同一判斷函式，分層的完整性不再被父層狀態蓋過。
- **指定分層卻收到錯置分層的回應**：`DrillRecords` 核對回應每筆 `record.group` 與所選分層一致，不符即
  以 `role="alert"` 拒顯並可重試；未指定分層、合法空頁與分頁不受影響。
- **分層成本缺漏（本輪新增）**：`groupCompleteness()` 統一判斷分層的有效完整性——父層 `state` 為
  `unavailable`／`restricted` 時，不論分層自身 `state` 為何一律視為 `unavailable`；若分層所屬的 metric 是
  `TWD` 單位且同快照的 `economics()` 回應（已提升至 `AnalyticsWorkbench` 層級抓取，供 `MetricRows` 使用）顯示
  `allocations` 缺少必要成本類別，也視為 `unavailable`。只看 `allocations`（成本分攤清單），不看
  `economics.gaps`／`state` 整體或收入欄位，確保「僅缺收入」不會被誤判為「缺成本」（已以獨立測試驗證兩者
  分離，見上表）。
- **紀錄或來源時間不屬於查詢期間或快照（本輪新增）**：`DrillRecords` 核對每筆 `record.at` 落在台北半開期間內
  且不晚於 `as_of`（比照 `Period.contains`），每筆 `sources[].at` 只核對不晚於 `as_of`（比照後端
  `records()` 的來源篩選，保留合法早期引用）；任一筆不符即以 `role="alert"` 拒顯並可重試，不影響合法空頁
  與分頁。
- **403（權限不足）**：轉譯為「目前身分無權查看此資料」的 `alert`，與下方「讀取故障」文字不同，可重試並正確恢復。
- **讀取故障（一般失敗）**：保留原始錯誤文字（如 `network-down-synthetic`）於 `alert`，與權限不足訊息不同、與空
  清單不同。
- **真正空資料**：`total === 0` 時顯示「這個期間沒有可檢視的來源紀錄」且不是 `role="alert"`，確認空清單不會被
  誤判為錯誤或拒絕。

## 未驗範圍

- 未啟動瀏覽器／`pnpm dev`／Playwright（VM 限制，依派工指示不得啟動預覽／瀏覽器測試伺服器）；上列測試改以
  `jsdom` 掛載正式 bundle 的方式驗證互動，未涵蓋真實瀏覽器算繪與 1440×900 螢幕截圖證據。
- 跨租戶、政策核定、母卡 `UX5-KPI` 的實機與外部驗收不在本卡範圍，沿既有分工保留給原卡與正式稽核流程。
- **UC-21-H 步驟 01**（選來源／服務／規則版本／成熟 cohort、全名單）：現有篩選表單只有資料模式／期間，沒有
  獨立的來源／服務／規則版本／成熟 cohort 選取器與「全名單」檢視；這是 S21.4 設計與現有 `AnalyticsOverview`
  契約間的落差（契約沒有對應欄位可供查詢前篩選），依 UI Design Contract 不可自行擴充畫面，留待母卡
  `UX5-KPI` 或畫面規格變更流程處理，非本卡可修。
- **UC-21-H 步驟 04**（建立連既有模組的改善措施與觀察期）：依 UC-21-H 本身的交接說明，屬 `UC-11/12`／`UC-14`／
  `UC-15`／`UC-06/08` 等既有模組的責任，`AnalyticsWorkbench` 是唯讀分析畫面、不含指派改善措施的寫入操作，
  不在本卡（唯讀分析）範圍內。
- **UC-21-H 步驟 05**（成熟後比較同口徑結果）：目前只驗證單次查詢內部同口徑（`metric_version`／快照一致），
  沒有「比較觀察期前後兩次查詢」的內建對比視圖；跨期比較不在現有 `AnalyticsOverview` 契約內，使用者需自行
  查詢兩次再手動比較，未在本卡範圍內新增對比 UI。
- **步驟 02／S21.4「預測與已實現分開」**：現有 `AnalyticsEconomics` 契約沒有任何「預期貢獻／預測」欄位
  （只有已實現帳務），無法驗證「預測與已實現分開」；前版此項宣稱已移除（見上方「更正」小節）。
- **`service_cost_per_customer` 的 `metric()` 本身在缺成本類別時仍回報分層 `state="complete"`**（後端現況，
  非本卡 `write_scopes` 可修）：`economics()` 端點把「缺一類成本」當成全域缺口並遮蔽總計與各鏈成本，但
  `service_cost_per_customer` 這個 **metric** 自己的 `MockFacts.metric()` 沒有對應的類別完整性檢查，純粹用
  目前存在的成本片段加總，所以在同樣「缺工時」情境下仍回報每個分層 `state="complete"`，只是金額比正常低。
  `test_missing_labor_cost_category_is_invisible_to_the_service_cost_per_customer_groups`
  （`tests/modules/analytics/test_ux5_snapshot_consistency.py`）仍釘住此後端現況不變；但本輪已在前端用
  `groupCompleteness()` 跨端點比對 `economics().allocations` 解決了使用者可見症狀（分層不再顯示確定數字，
  見上方 finding 1B），使用者不會再看到誤導的確定金額。修正後端本身的不對稱仍需改
  `apps/api/src/modules/analytics/mock_facts.py`／`service.py`，不在本卡 `write_scopes` 內，故此條目保留
  在未驗範圍，但其使用者可見後果已不是未驗的；僅後端內部表示法本身的對稱性未修。
- `App.tsx` 本輪僅透過正式 `App` 掛載驗證（identity remount 行為未變、未修改），仍由 FOUNDATION 持有寫入權；
  若未來確需改 `App.tsx`，需先完成逐檔交接。
- 新增的 `tests/modules/analytics/test_ux5_snapshot_consistency.py` 以 `frozen_mock`／`AnalyticsService`+
  `MockFacts` 驗證後端不變量，非涵蓋全部 M14 分析端點；完整後端回歸仍以 `qa/test_ux_v4_analytics.py` 為準。
- 假時鐘跨月重現（第二輪 finding 3）僅以本機一次性腳本驗證，未實際在 CI 上切換系統時鐘跑一次（VM 限制）。
  本輪另修正的「resubmitting the exact same filters...」測試之 `DEFAULT_PERIOD_STALE_AS_OF`／
  `DEFAULT_PERIOD_FRESH_AS_OF`（皆由 `DEFAULT_PERIOD.start` 推導，見上方「本輪新增」說明）未另跑假時鐘腳本
  重現，僅以建構方式（恆落在 `DEFAULT_PERIOD` 內）推導正確性；與既有假時鐘重現的範圍不同，特此註明不是以
  實際切換時鐘驗證過。

## PR #148 第四輪退修後的 Codex2 接續驗證

Codex 第四輪獨審比較 `514d3390afad3a368266849f5955f57901c3b4e5` 與
`5d9443ed01c3344360528a64a4e703882f6b64e1`。後者已修復前輪 #1A、#1B
在有效回應到達後的遮蔽，以及 #2 下鑽分層、時間與重試。前述舊版
`groupCompleteness` 的說明只適用到該候選。這次接手核對唯一執行中的
UX5-KPI-DEV worker 與 Codex2 owner，在指定 worktree 以
`origin/dev dd11fe58e77778240cc093e7c769a619aa285a19` 合併既有 PR 歷史，
整合點 `96548d3a3b2009d97797b648be693130384c6551`。下列修前測試錨點
`0d1fc54f9d05c047e6f321b55baae19b0fcb21d8` 的 AnalyticsWorkbench 與
5d9443e 相同。修後程式與測試為 `f71339bcf310a235760d208bda52cd927b8a8281`，
交審 SHA 由後續證據提交及 handoff 記錄。

### UC-21-H 步驟 01–03 與 S21.4

沿用 `apps/admin/src/features/analytics/AnalyticsWorkbench.tsx`，由真實 App 經
`/crm/funnel` 進入。operations.tsx 與 finance.tsx 的入口均仍只傳 fetcher。
`tests/modules/analytics/ux5-snapshot-consistency.test.mjs` 用合成 HTTP 回應，
成本反例採 module_data 當月、同一 as_of 及相同 URL。金額用於辨識畫面是否誤用，
未做真實帳務對帳。

| Codex 第四輪情境 | 修前反例與修正邊界 | 修後互動 |
| --- | --- | --- |
| #1 相同條件套用 | 第 18 例在 v3 摘要下仍看到 v2 的 4,999.99。useAnalytics 用本次摘要物件識別請求及結果，檢查期間、時區、模式、版本及 as_of | 暫扣第二次成本時顯示成本待核對，舊成本與貢獻消失。缺人工回來後收入 5,800 保留 |
| #2 未核對與缺類 | 第 19–23 例中，即便缺人工仍顯示總額，或無權、503、403、錯快照仍見 153.33 元。checkCosts、metricState、MetricRows、ServiceEconomics 共用成本查核結果 | 無權不預載。失敗與拒絕可區分並重試。即使宣稱 complete 也遮蔽缺類的每戶、總成本、總貢獻和各鏈金額。五類齊全而僅缺收入仍有每戶值。第 9 例改在獲授權且五類齊全時核對 partial 暫估，未授權另驗 |
| #3 來源時間 | 第 24–25 例分別接受晚於快照的 entries、allocations。成本驗證沿用 notAfterSnapshot | 拒用整份回應，重試可見期間前的 ledger 與 labor 來源及完整貢獻 |
| #4 跨月、遲到下鑽 | 於隔離 git archive 用 node --import 將兩個 realm 的 Intl.formatToParts 預設日固定在 2027-01-15，修前第 2、6、10 例也逾時，共 14 過 11 敗，exit 1 | 成功紀錄跟隨查詢月份。改日期與原條件刷新都先開新下鑽再回舊請求，前後在 .analytics-drill 查三筆、逐筆 ID 與 v2。切換身分、空頁與讀取失敗回歸保留 |

### 執行記錄

Node v22.23.5，共用 node_modules 缺 jsdom，將 admin 套件清單複製到暫存目錄
以 npm install --offline 安裝，僅隔離工作樹的依賴連結暫指該處。未改 lockfile。

- `node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs` 修前 17 過 8 敗，exit 1。修後 25/25，exit 0。
- `ANALYTICS_TODAY=2027-01-15 node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs` 同步 Node 與 jsdom 預設日。中途 0399835 尚有第 1 例寫死 2026 年，改為比對完整台北快照後 25/25，exit 0。用修前同一 --import 再驗 25/25，exit 0。
- `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_analytics.py tests/modules/analytics/` 26 passed，exit 0，Starlette TestClient 棄用警告 1 則。
- `npm run build --prefix apps/admin` exit 0，Vite 提示 JS chunk 超過 500 kB。 `git diff --check` 與 `git diff --check origin/dev...HEAD` exit 0。

沿用 API、授權、設計元件與既有樣式，無資料庫或 migration 變更。App.tsx 由 FOUNDATION 管理。
待 Codex 在 PR #148 新 SHA 獨審、同 SHA CI 及正常合併後接回 UX5-KPI。
舊 CI 49536399849 未跑本 Node 專項。VM 禁止開站，1440×900 實機、跨域實績、政策核定與上列母卡其餘驗收仍待辦。

## Codex 第五輪獨審退修與 Codex2 接續驗證

第四輪候選 `5d9443ed01c3344360528a64a4e703882f6b64e1` → 第五輪候選
`d9ff2a397cd61bb41ed70864b4157c1c194f1acf`（PR #148，Codex 2026-12-15 15:31 UTC 退修）。
本輪保留上述歷史，沿用 `codex2/ux5-kpi-dev`。與 dev 共同基準為
`dd11fe58e77778240cc093e7c769a619aa285a19`，本輪 fetch 時 origin/dev 為
`6915181a8ae40968bd425805fc155994533567ae`。原開工 SHA 見文件首段。
本輪受測程式與測試為 `5f7f4c5c9c9e063d7cc8815f548c4806fbc32718`，其後僅補本文件。
原 PR head 分支為 claude/ux5-kpi-dev，另由指定分支送交同 SHA 獨審與 CI。

### 重現、定位及修正範圍

以下以 `F=tests/modules/analytics/ux5-snapshot-consistency.test.mjs` 執行。
各 checkpoint 在指定 worktree 依序提交，重現時保留原受測邏輯。沿用前文 UC-21-H 對照，
正式入口為 App → /crm/funnel → FunnelScreen → AnalyticsWorkbench。
`tests/modules/analytics/test_ux5_snapshot_consistency.py` 的 workbench_fixtures
用 PERSONAS_BY_KEY、AnalyticsService、MockFacts 產生合成資料。Node mount 只替換 HTTP，
所有送往 React 的成功分析回應先經 qa.test_ux_v4_analytics.response_contract 驗證，
任何錯誤同時令套件失敗。語意錯配仍須符合 schema。

| Codex finding 與設計 | 修前定位及命令（均 exit 1） | 修後可觀察行為（下列雙月份均過） |
| --- | --- | --- |
| #4 固件重複缺欄 | 獨審 d9ff2a3 抽驗 75 份，9 份缺 numerator、12 份缺 currency。1803875 執行 `node --test --test-name-pattern='same URL refresh' "$F"` 於第一份 groups[0] 缺 numerator 即拒絕 | costView、costStatement 改沿用正式分組、帳務及分攤資料。獨立負例逐一刪 numerator、entries.currency、allocations.currency，各得一項契約錯誤。未改 schema |
| #1 S21.4 彙總可見 | 7f72b2c 執行 `node --test "$F"` 26 過 2 敗。service-agent、service-supervisor 的合法三組被 checkCosts 誤標權限不足 | metricState 保留摘要並標暫估，顯示 156.665、124.175、238.33 元，兩者財務請求皆 0。只有主管可下鑽並實際讀取。delivery-operator 仍 restricted，明確 403、unavailable 仍遮蔽 |
| #2 UC-21-H 02、例外 2 | 144a303 執行 `node --test --test-name-pattern='service summary\|missing cost blocks' "$F"` 角色 3 過、成本 4 敗。全體 total_cost 缺值仍列 4,999.99，親帶 total_cost 或 costs.labor 缺值各仍列 3,086.67。cost_totals.labor 缺值原已遮數字，缺明確欄位提示 | ServiceEconomics 逐欄核對總額與五類成本，缺值列不可計算，保留 5,800 已認列收入。線上訂閱人工為 0 仍可見 351.65，重讀恢復。無推算或補零。僅缺收入仍見每戶值 |
| #3 UC-21-H 03、S21.4 同時點 | 80c5ea2 執行 `node --test --test-name-pattern='microsecond\|half-open' "$F"` 1 過 4 敗。快照 .123456Z，record、source、recognized entry 及 labor allocation 單獨改 .123457Z 皆誤顯 | instantMicros 供 snapshotMismatch 與 notAfterSnapshot 共用，四例拒顯、同刻重試恢復。台北月初含、下月初不含，合法早期引用仍可見。6c57930 試用 +08:00 回應遭契約拒絕，已獨立為拒絕例。正式 Period 與 wire 驗證台北同刻轉 UTC Z 及晚一微秒 |
| 前輪回歸、例外 1 | d9ff2a3 獨審刷新及恢復 6/6，保留其授權範圍內的行為 | 同網址同版本及換版重讀立即清舊值，換身分後等待舊財務回應實際送達仍不污染。切期間與身分捨棄遲到下鑽，核對來源 ID、版本。樣本不足列觀察或暫估，空資料、拒絕、503、錯快照可區分與重試 |

### 本輪執行

Node v22.23.5。共用依賴缺 jsdom，複製 apps/admin/package.json 到暫存目錄，
`npm install --offline --no-audit --no-fund`，僅本工作樹暫用該 node_modules，已還原原連結。

- `node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs` 2026-12，39 過、0 敗、0 跳過，exit 0。
- `ANALYTICS_TODAY=2027-01-15 node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs` 39 過、0 敗、0 跳過，exit 0。
- `npm run build --prefix apps/admin` exit 0，Vite 主 JS 784.57 kB，有超過 500 kB 提示。
- `git diff --check`、`git diff --check origin/dev...HEAD`、`git diff --check d9ff2a3...HEAD` 均 exit 0。
- `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_analytics.py tests/modules/analytics/` 27 passed，exit 0，218.07 秒，Starlette TestClient 棄用警告 1 則。

本輪只改 AnalyticsWorkbench.tsx、上述兩個測試與本文件。App.tsx、樣式、API、後端權限、
資料庫與 migration 均未改。測試使用合成身分，無真實提供者驗收。候選 SHA 以 handoff 和
PR head 為準，待 Codex 獨審、同 SHA CI 與合併。VM 禁止開站，1440×900 實機、
政策核定與完整端對端驗收仍由 UX5-KPI 於 S21.4 接回，沿用前文未完成清單。

## PR #165 第六輪退修與再交審

接續 PR #148 `d9ff2a397cd61bb41ed70864b4157c1c194f1acf`。本輪舊候選
`e7df728d4680936ba6ed2c32923110fc7377cc2a`，與 origin/dev 的共同基準
`dd11fe58e77778240cc093e7c769a619aa285a19`。重新 fetch 的 dev 為
`6915181a8ae40968bd425805fc155994533567ae`，兩筆增量未碰本卡，保留分支歷史。
修正版程式及測試 `79df8f3b818e22757fb7a2b5c7920e32a959a7bd`，以下證據隨後單獨提交。
候選以 handoff、遠端分支與 PR head 一致的完整 SHA 為準。

### 定位與邊界

- 沿用 App → UI-21 /crm/funnel → screens/operations.tsx 的 FunnelScreen →
  AnalyticsWorkbench(fetcher) → ServiceEconomics。screens/finance.tsx 亦共用工作台。
  本輪僅改 `apps/admin/src/features/analytics/AnalyticsWorkbench.tsx`、
  `tests/modules/analytics/ux5-snapshot-consistency.test.mjs`（下稱 F）及本文件。
- serviceView 取 workbench_fixtures 的正式合成身分 finance-operator 和 AnalyticsService +
  MockFacts，mock_reconciliation、台北 [2026-12-01, 2027-01-01)、as_of
  2026-12-12T10:20:00.123456Z。在 HTTP 邊界保留 complete，每個負例只改一處，
  讀取實際表頭對應欄格，再還原並按套用。矛盾回應是受控注入，未主張服務會主動送出。
- api/openapi.yaml AnalyticsEconomics 金額沿用 id129 字串或可空欄位，空白亦可通過 schema。
  apps/api/src/modules/analytics/domain.py 的 decimal_wire 輸出定點十進位。
  service.py 的 economics 要求各鏈明記認列，qa/test_ux_v4_analytics.py 的
  test_source_identity_and_period_control_three_chain_totals 覆蓋移除認列。
  僅依既有 can_view_economics、同一快照的 entries 與 allocations 判斷，不發額外查詢或重算金額。
  沿用原狀態與表格，未變更視覺、API、授權、後端、資料型別或資料庫，無 migration。

### 單變因重現及驗收

先在僅加測試的 `2c9a22e6db3f4f1b2c874f2382f1cf281a140247` 執行
`F=tests/modules/analytics/ux5-snapshot-consistency.test.mjs`、
`node --test --test-name-pattern='contribution evidence' "$F"`，exit 1，10 敗 1 過。
明記零收入的正例原已通過。舊版 Number 將空白解作零，貢獻檢查只擋 null 成本，
沒有檢查已認列收入和來源。

另用 `git archive e7df728` 隔離副本只覆入 79df8f3 的 F，執行
`node --test --test-name-pattern='contribution evidence|blank allocation' "$F"`，
exit 1，13 敗 1 過，以下新增案例在修正版雙月份均過。

| 驗收與定位 | 舊候選觀察 | 修正版行為 |
| --- | --- | --- |
| #1 S21.4 62–65、94–96，isAmount、amount、checkCosts、metricState | total_cost 或 cost_totals.labor 空字串仍列 4,999.99，親帶人工空格或總成本 0x10 仍列 3,086.67，貢獻 NaN 列非數值 | 無效金額顯示「—」，相應貢獻顯示不可計算，狀態提示部分貢獻不可計算。保留線上訂閱人工 0、貢獻 351.65。分攤來源成本或分攤額空白則成本核對失敗，保留認列 5,800 |
| #2 UC-21-H 淨服務貢獻，ServiceEconomics.hasRecognition、contribution | consolidated.recognized 為 null 仍列 4,999.99。親帶 flows.recognized 為 null 或空白、移除認列 entry、金額 Infinity、版本空白均仍列 3,086.67 | 逐欄要求認列金額及可追溯認列紀錄。全體須三鏈皆有來源，親帶缺來源時全體亦拒列。僅缺收入證據時每戶 156.665 元仍在。每例還原後重新套用恢復完整 |
| #2 正向對照 | 明記零收入可列負貢獻 | jsdom 保留 0、-313.33 與全體 1,599.99。另以 PYTHONPATH=.:apps/api/src python3 執行合成 Replay(MockFacts).economy，僅移除親帶 recognized 或改其 amount 為 Decimal('0')，呼叫正式 AnalyticsService.economics，依序得到 unavailable 且兩貢獻皆 None、complete 且兩貢獻為 -313.33 與 1599.99，2/2 exit 0 |
| 快照、隔離、恢復與前輪回歸 | 沿用前輪可重跑案例 | 摘要、下鑽、財務同期間、微秒與來源版本檢查，切換身分與日期、同條件刷新、延遲回應、樣本不足、客服摘要與主管下鑽、403、503、真正空頁與重試皆過 |

### 執行結果

Node v22.23.5，共用依賴缺 jsdom，沿用上輪方式在暫存目錄離線安裝 admin 的 package.json，
已還原本工作樹原有 node_modules 連結。無鎖檔變更。

- `node --test "$F"` 與 `ANALYTICS_TODAY=2027-01-15 node --test "$F"` 各 53 過、0 敗、0 跳過，exit 0。OpenAPI 回應驗證無非預期錯誤。
- `npm run build --prefix apps/admin` 初次 5c1fb92 因索引認列值可能 undefined 出現 TS2345，exit 1。79df8f3 已納入缺鍵處理，重跑 exit 0，主 JS 785.10 kB 有超過 500 kB 提示。
- `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_analytics.py tests/modules/analytics/` 27 passed，exit 0，281.78 秒，Starlette TestClient 棄用警告 1 則。測試自舊版重現期間啟動，本輪未改任何 Python 程式、契約或測試。
- `git diff --check origin/dev...HEAD`、`git diff --check e7df728...HEAD` 均 exit 0。

候選待 Codex 同 SHA 獨審、CI 與合併。VM 禁止開站，未跑實機 1440×900 或外部驗收。
母卡 UX5-KPI 仍由原流程接回 S21.4，政策核定與完整端對端驗收沿用前文未完成項目。

## PR #165 第七輪退修與再交審

Codex 獨審的相鄰候選為第六輪 `e7df728d4680936ba6ed2c32923110fc7377cc2a`、
第七輪 `ab2717b044e1575a1d610484b52c9848c9397856`。本輪共同基準
`dd11fe58e77778240cc093e7c769a619aa285a19`，fetch 後 origin/dev
`6915181a8ae40968bd425805fc155994533567ae`。沿用已發布分支，未改寫歷史。
產品及測試提交 `7e2064a4845109d7d9c28a920fd6bf9dee9cf60f`，其後只補本文件，交審 SHA 以 handoff 為準。

### 正式入口與最小反例

沿用本文開頭 UC-21-H／S21.4 對照。App → /crm/funnel → FunnelScreen → AnalyticsWorkbench，
finance-operator 選 mock_reconciliation，台北 [2026-12-01, 2027-01-01)，截止
`2026-12-12T10:20:00.123456Z`。另查 screens/finance.tsx 共用入口，未改路由或授權。
F 為 `tests/modules/analytics/ux5-snapshot-consistency.test.mjs`，Y 為
`tests/modules/analytics/test_ux5_snapshot_consistency.py`。Y 的 workbench_fixtures
以 Replay(MockFacts) 僅改人工 CostInput 一個欄位，原樣交付 AnalyticsService.view、
economics 與 records(group=guided_member)。F 的 serviceView 在 jsdom 掛載正式 bundle，
攔截 HTTP 並核對 OpenAPI，開啟財務依據，Replay 案另點親帶分層核對 group、as_of。
其餘反例僅改正常 HTTP 回應一處。每案還原為人工單據獨立版本 labor-v7 後按套用。

Node v22.23.5、Python 3.12.3。共用連結缺 jsdom，以 admin/package.json 在暫存目錄
`npm install --offline --no-audit --no-fund`，兩版本使用同一份依賴。舊版以
`git archive ab2717b` 解出，僅覆入新版 F、Y，兩檔 cmp 相同。
`node --test --test-name-pattern='allocation basis|currency comparison|revenue-only gap' "$F"`
舊版 1 過、13 敗，exit 1。初稿 eaa9704 把重播資料誤當登入身分導致 12 例初始化失敗，
26d45e1 修正後重現 11 敗、1 過，3a7ab9c 聚焦 12 過。最終增加親帶下鑽與兩個金額對照後重新驗證。

| 觸發／驗收 | 原始碼依據與修正邊界 | 舊版 → 新版預期及核對位置 |
| --- | --- | --- |
| 分攤來源 ID 空、版本空白 | AnalyticsWorkbench.tsx 的 traceable、validAllocation、ServiceEconomics 共用來源核對，明細指出缺失欄位 | 原全體 4,999.99 → 全體及親帶拒算，保留獨立收入 5,800。F 的 allocation basis |
| 空分攤、漏親帶、重複鏈、零份額、少一分、170 全列標準會員 | service.py allocate 及 AnalyticsAllocation。checkCosts 檢查正整數權重、非空且不重複的鏈、來源與份額分幣守恆、非零成本有同類同鏈正份額。不推導權重或產生替代金額 | 原全體 4,999.99 → 人工和總成本留空，貢獻、每戶明示分攤缺口。合法重讀保留線上零人工、親帶 3,086.67、每戶 156.665 |
| 人工 USD、認列 USD 或空字串、頂層 null、正式多幣別拒算 | Economics 讀既有 currency，ledgerCurrencyMatches 和 checkCosts 核對 TWD、各分錄及分攤。metricState 與財務表共用結果，明細列原幣別 | 正式多幣別原仍列親帶 156.665 元，其餘四案原列全體 4,999.99 → 提示幣別缺口並拒算。F 的 currency comparison |
| 僅缺收入、僅缺人工、樣本不足與前輪認列證據 | F 改用真實分攤，僅缺收入仍可核對每戶成本。保留 partial、分母、空白金額、明記零收入負貢獻測試 | 既有 cost、partial、contribution evidence 組及合法重讀 |
| 期間、快照、來源、角色切換、延遲、拒絕、失敗及空資料 | 沿用 snapshotMismatch、DrillRecords、useAnalytics 與正式入口測試 | F 全套含微秒、重試、刷新和分層。未增加請求或放寬權限 |

分攤無法核對時，沿用整份成本清冊拒算的做法，收入獨立核對。未改 API、後端、資料庫、
CSS 或共用設計，無 migration、匯兌或外部操作。

### 本輪驗證結果

- `node --test "$F"` 與 `ANALYTICS_TODAY=2027-01-15 node --test "$F"` 各 66 過、0 敗、0 跳過，exit 0，含上表全部 13 個反例與恢復，OpenAPI 無非預期錯誤。
- `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_analytics.py tests/modules/analytics/` 27 過，exit 0，247.65 秒，Starlette TestClient 棄用警告 1 則。此輪在初版重現時啟動，後續 Python 修改只涉及腳本用 workbench_fixtures，最終版本由兩次 Node 全套實際呼叫。
- `npm run build --prefix apps/admin` exit 0，主 JS 786.39 kB，Vite 提示超過 500 kB。已還原原有 node_modules 連結。
- `git diff --check origin/dev...HEAD` 與 `git diff --check ab2717b...HEAD` 均 exit 0。

待 Codex 同 SHA 獨審、hosted CI 與合併。VM 禁止開站，未跑實機 1440×900、外部或完整端對端驗收。
母卡 UX5-KPI 仍由原流程接回 S21.4，制度核定等未決事項沿用前文。

## PR #165 第八輪退修與再交審

沿用上節 F、Y、正式入口、角色、台北期間、截止時間及 UC-21-H／S21.4 對照。
Codex 獨審相鄰候選為第七輪 `ab2717b044e1575a1d610484b52c9848c9397856` 與
第八輪 `6b55e5093959d4ad69bfaa5795c3018eacdad4b8`。共同基準
`dd11fe58e77778240cc093e7c769a619aa285a19`，fetch 時 origin/dev 為
`6915181a8ae40968bd425805fc155994533567ae`。本輪修正及測試
`d0a8ff12d84f1b37db58cdb98ebc8241730f4e73`，後續只補本節，交審 SHA 以 handoff 為準。

### 定位與重現

第七輪的分攤完整性已通過，這次每份回應分別合法。原 AnalyticsWorkbench 的 snapshotMismatch
比對外層，DrillRecords 只比對清冊版本是否相等，checkCosts 只查財務內部。依
apps/api/src/modules/analytics 下 service.py 的 period_costs、view、records、economics，
mock_facts.py 和 module_facts.py 的每鏈一筆成本樣本，分子是該鏈成本。單據識別由
module、resource、id 組成。清冊版本與單據版本各自獨立。OpenAPI AnalyticsOverview
允許指標 source_version 為 null，AnalyticsRecordResult 的字串也容許空白。

先在 `git archive 6b55e50` 隔離副本覆入測試提交
`bf5fdf55bb470fbc6170fd1a7acf414414d507e8` 的 F、Y。共用連結缺 jsdom，副本執行
`npm install --offline --prefix apps/admin`，exit 0。Node v22.23.5 執行
`node --test --test-name-pattern='cost snapshot|blank dataset' "$F"`，舊版 1 過 6 敗，exit 1。
五項沒有成本衝突提示，一項沒有版本缺漏提示。只修跨回應時 6 過 1 敗，空白版本仍失敗。
62637a9 兩月份各 73 過 1 敗，新增對照誤用手寫標題「自動對帳率」，28e343b 依
domain.py 改用正式「對帳自動匹配率」並補跨模組同 ID，兩月份各 75 過。最後讓 React
清單與比對共用 sourceKey，避免同 ID 不同模組的來源互相覆蓋。

| 觸發與驗收 | 正式行為和修正範圍 | 舊版與修正後驗證 |
| --- | --- | --- |
| UC-21-H 02–03 同金額、同單據不同版本 | Y 的 original、otherVersion 沿用 AnalyticsService。F 的 cost snapshot 只換 records 或延遲舊 economics，點親帶分層與財務依據 | 原並列兩版仍完整。useDrill 將已授權頁交給 costConflict，任一方晚到都提示待核對，隱藏錯配下鑽與成本貢獻，保留收入 5,800。查詢恰三次 |
| 同版本不同金額、僅摘要舊 | Y 的 revised 將人工 170 改 190，與 otherVersion 同為 labor-v7。分別換一份舊回應 | 原混列 313.33 與 323.33。完整分層按鏈以分核對摘要分子、已觀測下鑽分子與可用總成本。按重新核對成本並重開下鑽得 323.33 / 2、貢獻 3,076.67。未推算貢獻 |
| 清冊與下鑽版本空白 | F 的 blank dataset 分別讓兩者同空白及只讓下鑽空白。metricState、MetricRows、useDrill 分開處理 | 原相等即放行。缺版本指標隱藏值和入口，保留對帳按鈕。套用恢復 313.33 / 2。單獨下鑽缺版本拒顯，可局部重試。restricted 的 null 仍為權限不足 |
| S21.4 狀態、隔離與恢復 | useAnalytics 按選取、摘要與 fetcher 隔離，衝突綁定該次摘要。只核對可取得資料 | F 全套含跨身分、期間、同網址刷新、不同單據版本、無權、503、空頁、部分樣本、缺收入保留每戶成本及前輪分攤反例 |

### M14 補充重播

在副本以 Python 呼叫 qa/test_ux_v4_analytics.py 的
test_module_three_chain_postings_reconcile_to_one_cost_statement(15,59,59)，包裝 existing_world
保留 M14 services，於 read 首次回傳 metrics 後固定 as_of，仍以原 read 和 TestClient
取三端點，結束前還原清冊。台北 [2026-12-14, 2026-12-18)，module_data，
`2026-12-15T18:46:00.681782Z`。A 原清冊、B 只換 labor 300 → 330 和 v1 → labor-v7、
第三組只換 A 的 CostStatement.version 為單一空格。九份 API 回應通過原 schema 核對。
臨時 probe.mjs 以 F 的 mount、setPeriod、guidedDrill 延遲財務到下鑽先呈現，空白組直接查摘要。
A、B 整組分別為 300 / 1、310 / 1，空白組無成本下鑽。只換 B 的摘要或下鑽為 A、
只換 A 的財務為 B，三案均拒顯且重讀 B 恢復 310 / 1。臨時合成資料與探針未納入版本庫。

### 最終檢查與接回

隔離副本的 F、Y、AnalyticsWorkbench.tsx、analytics.css、App.tsx 均以 cmp 比對相同。

- `node --test "$F"` 和 `ANALYTICS_TODAY=2027-01-15 node --test "$F"` 各 75 過、0 敗、0 跳過，exit 0，無非預期 OpenAPI 錯誤。
- `node --test --test-name-pattern='M14 replay|blank dataset|matching IDs|cost snapshot' tests/modules/analytics/probe.mjs` 15 過、0 敗、0 跳過，exit 0。
- `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_analytics.py tests/modules/analytics/` 27 過、0 敗、0 跳過，exit 0，Starlette TestClient 棄用警告一則。於新增 Replay 後執行，其後 Python 無變更。
- `npm run build --prefix apps/admin` exit 0，主 JS 787.67 kB，Vite 提醒超過 500 kB。
- `git diff --check origin/dev...HEAD` 和 `git diff --check 6b55e50...HEAD` 均 exit 0。

本輪只動原 feature、F、Y 和本文件。無 schema、授權、migration、後端、設計樣式或正式設定變更。
未核定制度沿用前文。待 Codex 同 SHA 獨審、hosted CI、合併。VM 禁開站，未做實機
1440×900 或外部驗收，由母卡 UX5-KPI 原流程接回 S21.4。
