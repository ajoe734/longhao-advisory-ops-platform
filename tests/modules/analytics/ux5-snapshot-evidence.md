# UX5-KPI-DEV｜經營分析快照一致與完整性狀態操作 — 證據

- Task: `UX5-KPI-DEV`（development_for `UX5-KPI`）
- 正式入口：`UI-21` `/crm/funnel`（`apps/admin/src/platform.ts:53,68`、`apps/admin/src/screens/index.ts:49` →
  `FunnelScreen`，`apps/admin/src/screens/operations.tsx:125-129`）。身分不具 `sales_supervisor`／`marketing`
  角色（本卡合成身分 `finance-operator`／`delivery-operator` 皆非）時渲染 `AnalyticsWorkbench`
  （`apps/admin/src/features/analytics/AnalyticsWorkbench.tsx:240-279`）。
- 設計依據：`docs/ux-v5/text/UC_21.txt`（UC-21-H，第 334-377 行）、`docs/ux-v5/text/S21_4.txt`（S21.4 全文）、
  `api/openapi.yaml`（`AnalyticsOverview`/`AnalyticsRecordResult`/`AnalyticsEconomics`，第 29885-30288 行）。
- 本輪基準：原候選 `79bdc9777d8f7dc3f5f62bba81a8f0eab12eb19d`（PR #148，整合基準 `d195250229c5bb19ce0239b116cdea733fce9624`）
  經 Codex 首輪獨審 `reopen` 退修（`codex-20261215T072113Z-1ec32399`）。本文件接續記錄該三項 finding 的修正與驗證；
  UC-21-H/S21.4 逐項對照表沿用前版第一輪結論（見下表），改動範圍限於本次退修指出的差異。

## Codex 退修 finding 逐項修正

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、結果與證據位置 | 未解／不適用 |
| --- | --- | --- | --- | --- |
| 1. 回傳快照或版本不符仍混列（`AnalyticsWorkbench.tsx:7-23,74-78,106-126,164-185,230-234` 只帶出 `as_of`，未比對回應） | 新增 `snapshotMismatch()`（`AnalyticsWorkbench.tsx:37-51`），核對子回應 `period.start/end`、`mode`、`metric_version`、`period.as_of` 與請求端一致；`DrillRecords`（`:143-147`）另核對 `metric`/`source_version`。頂層 `metrics` 請求也核對 `period`/`mode`（`:245-246`）。三個 `useAnalytics` 呼叫改傳 `validate` 參數（`:94,106-108`） | 舊版：`recordsPage` 回傳錯配 `as_of`／`source_version` 時正常顯示（`git stash` 暫還原驗證，見下方「可否證性」）。新版：`a drill-down response for the wrong as_of or source_version is rejected, and rereading a consistent response recovers` / `a service-economics response for the wrong mode or metric_version is rejected, and rereading a consistent response recovers` 兩例皆先出現 `role="alert"` 且不顯示錯配資料，點「重試」重讀一致資料後正常顯示 | `node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs`：8/8 pass（見下表） | 無 |
| 2. 成本未知仍列確定數字（`MetricRows:147-156`、`ServiceEconomics:184-185` 直接格式化值，未核對 `state`） | 新增 `trusted(state, value)`（`:55-57`）：`state` 非 `complete`/`partial` 時一律視為不可信，忽略欄位本身是否為 `null`。套用於 `MetricRows` 的指標值／分層值（`:181,184`）及 `ServiceEconomics` 的五類成本、總服務成本、服務貢獻（全體與各鏈，`:218-224`）；`consolidated`/`chains[].flows`（收入）維持不經 `trusted`，因正式 `AnalyticsService.economics()`（`apps/api/src/modules/analytics/service.py:170-183`）本就允許收入獨立於 `state` 保留 | 舊版：`unavailableMetric.value="76543"` 時仍顯示「76,543 元」；`economics.state="unavailable"` 但 `contribution`/`total_cost`/`chains[].total_cost` 非 null 時仍顯示「4,999.99」「800.01」「300」。新版：兩情境皆改顯示「不可計算」或「—」，收入（`consolidated.collected="10200"`）仍正常顯示 | `node --test`：`a partial metric discloses...never shows a number even when one is present`、`a cost-unavailable service-economics response keeps verified revenue visible...` 兩例 pass | 無 |
| 3. 測試未證明所稱情境、固件不符 OpenAPI（`:60-81,139-161,198-218,287-300`；摘要缺 `mode`，`records`/`economics` 缺 `period`/`mode`/`metric_version`/`metric`/`source_version`，`AnalyticsRecord.state` 誤用 `"complete"` 而非 `observed/pending/excluded/diagnostic`） | 重寫全部測試固件：`envelope()`/`recordsPage()`/`economics()` 一律帶出 `period`（含 `as_of`）、`mode`、`metric_version`；`recordsPage()` 另帶 `metric`/`source_version`，record `state` 改 `"observed"`（`ux5-snapshot-consistency.test.mjs:66-105`）。測試 2 改以 `nativeValueSetter` 觸發真實日期輸入變更（`:167-180`），驗證送出期間確實由 `2026-12-01` 變為 `2026-11-01`（`:264`），而非僅切換 `mode` | 固件缺漏在前版因 UI 未核對這些欄位而「意外通過」；本輪固件補齊後，若移除對應驗證邏輯（見「可否證性」突變）測試會失敗，證明固件已具否證力 | `node --test`：全 8 例列於下表；另新增 `tests/modules/analytics/test_ux5_snapshot_consistency.py` 直接呼叫正式 `AnalyticsService`/`MockFacts`（非 UI mock）證明「同 `as_of` 重放一致」「缺一類成本時 `contribution`/`total_cost` 全域轉 `null`、但 `recognized` 收入保留」為真實後端行為，而非前端憑空假設 | CI job 49487464583/152345600830 的根因另見下節；不在本三項 finding 內，獨立記錄修正 |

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

## UC-21-H / S21.4 條目逐項對照（延續前版，條目本身未變）

| UC-21-H / S21.4 條目 | 正式入口依據 | 對應測試 |
| --- | --- | --- |
| 步驟 02：固定收入／收現／退款、直接成本／共用分攤分列，預測與已實現分開 | `ServiceEconomics`（`AnalyticsWorkbench.tsx:198-238`）以 `flowLabels`／`costLabels` 分列 `consolidated`／`chains[].flows`／`cost_totals`／`chains[].costs`；成本類欄位另經 `trusted(data.state, ...)` 核對完整性 | `metrics, drill-down and service-economics for one mount share a single snapshot and period`；`a cost-unavailable service-economics response...` |
| 步驟 03：從差異下鑽具體案件及成本 | `MetricRows`→`DrillRecords`（`AnalyticsWorkbench.tsx:136-172`）每筆記錄含 `sources`（module/resource/id/at/version/link） | 同上；及 `switching metrics mid-flight...`、`a drill-down response for the wrong as_of or source_version...` |
| S21.4 正文：「物件依本案來源帶入」「資料時點」—指標、下鑽、服務經濟須同一快照與期間 | `envelope={period, mode, metric_version}` 由頂層 `result.value` 統一傳給 `DrillRecords`、`ServiceEconomics`（`AnalyticsWorkbench.tsx:273-276`），並經 `snapshotMismatch()` 核對回應本身 | `metrics, drill-down and service-economics for one mount share a single snapshot and period`；兩個新增快照不符測試 |
| 例外 1｜分母不成熟／樣本不足 → 僅列觀察，不當可比較排名；不刪失敗名單 | `metric.state === "partial"` 時同時顯示 `value` 與 `observations`／`pending`（`MetricRows`，`AnalyticsWorkbench.tsx:181-182`） | `a partial metric discloses its value with pending/observed counts...` |
| 例外 2｜成本或合法客戶實績不足 → 顯示暫估／不可計算與缺口，不當零成本或零獲利 | `trusted(state, value)` 一律以 `state` 為準，`state` 非 `complete`/`partial` 時忽略欄位數值（`AnalyticsWorkbench.tsx:55-57`），`ServiceEconomics`／`MetricRows` 皆套用；`gaps` 列出具體缺口 | `a partial metric discloses...never shows a number even when one is present`；`a cost-unavailable service-economics response...` |
| S21.4 共用狀態｜權限受限 → 彙總可見、敏感明細不返回，不能匯出繞過 | `useAnalytics` 將 403 轉為訊息「目前身分無權查看此資料」而非顯示資料（`AnalyticsWorkbench.tsx:104-105`） | `permission-denied, a generic read failure and a genuinely empty result stay distinct and each recovers` |
| S21.4 共用狀態｜載入／空／失敗／未知／恢復（§2.2） | `Load<T>` 三態＋`Status` 元件（`AnalyticsWorkbench.tsx:31,120-124`）；快照／版本不符與一般讀取錯誤共用同一 `role="alert"`＋重試復原路徑 | `permission-denied...`；兩個新增快照不符測試 |
| 跨子流程｜身分切換須視為新 cohort／新權限，不得延續舊選取 | `App.tsx:204` 畫面容器 `key={`${identity?.key ?? "anonymous"}:${location}`}` 隨身分改變而整個 remount（本輪未修改） | `switching identity mid drill-down remounts the workbench and discards the stale selection and request` |

## 可否證性：突變測試

於隔離修改（修改後立即以 `node --test` 確認指定案例失敗，再以 `Edit` 還原至與本輪候選零 diff，未 commit 突變版本）：

| 突變 | 位置 | 預期失效案例 | 實際結果 |
| --- | --- | --- | --- |
| 移除 `useAnalytics` cleanup 的 `request.abort()`（沿用前版驗證，邏輯未變） | `AnalyticsWorkbench.tsx:115` | 指標中途切換／送出新期間不應留舊下鑽 | 同前版結論（`switching metrics mid-flight...`、`switching identity mid drill-down...` 失敗） |
| `DrillRecords` 移除 `validate` 參數（改回 `useAnalytics<RecordPage>(fetcher, query, retry)`） | `AnalyticsWorkbench.tsx:143-147` | 錯配 `as_of`／`source_version` 的下鑽回應應被拒顯 | `a drill-down response for the wrong as_of or source_version is rejected...` 於 `until(() => find('[role="alert"]')?.textContent.includes("快照時間與目前查詢不一致"))` 逾時失敗（5.6s timeout） |
| `ServiceEconomics` 移除 `validate` 參數 | `AnalyticsWorkbench.tsx:200-202` | 錯配 `mode`／`metric_version` 的經濟回應應被拒顯 | `a service-economics response for the wrong mode or metric_version is rejected...` 同樣逾時失敗 |
| `ServiceEconomics` 的五類成本／總服務成本／服務貢獻改回直接 `amount(data.xxx)`（移除 `trusted`） | `AnalyticsWorkbench.tsx:218-224` | `state="unavailable"` 但欄位非 null 時應顯示「不可計算」而非數字 | `a cost-unavailable service-economics response...` 於 `assert.doesNotMatch(text(), /4,999\.99/)` 失敗，實際文字含「服務貢獻4,999.994,999.99」「總服務成本800.01300」 |
| `MetricRows` 指標值改回 `metric.value === null ? ... : amount(...)`（移除 `trusted`） | `AnalyticsWorkbench.tsx:181` | `unavailableMetric.value="76543"` 時應顯示「不可計算」而非數字 | `a partial metric discloses...` 於 `assert.doesNotMatch(text(), /76,543/)` 失敗，實際文字含「76,543 元」 |

每次突變後以 `git diff --stat` 確認作用範圍僅該行，還原後再次以 `git diff --stat` 確認淨 diff 為零，才回到標準候選重跑全部 8 例確認皆通過。

## 實跑命令與結果

| 命令 | 版本 | 結果 | 備註 |
| --- | --- | --- | --- |
| `node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs` | Node v22.23.5 | `tests 8 / pass 8 / fail 0` | 本輪候選；5 例延續自前版（固件已更新為契約合法），3 例新增 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/analytics/` | pytest（`~/.local/bin/pytest`） | `2 passed` | 新增 `test_ux5_snapshot_consistency.py`；修正 CI「no tests ran」 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_analytics.py` | 同上 | `22 passed, 1 warning in 186.83s` | warning 為既有 `httpx`/`starlette` 棄用提示，與本卡無關 |
| `npm run build --prefix apps/admin` | vite 8.3.8 | `✓ built in 1.32s`（`tsc -b && vite build` 均成功，型別檢查含新 `Envelope.mode`/`RecordPage` 欄位） | 僅有 chunk size 建議性警告，非錯誤 |

`apps/admin` 的 `node_modules` 在本工作樹原本缺失（worktree 不共用）；本輪以 `npm install --prefix apps/admin
--no-package-lock` 重新取得既有 `devDependencies`（`jsdom`/`vite`），未變更 `package.json`，未產生或變更
`package-lock.json`（不在 `write_scopes` 內，且並行 worker 共用 lockfile，改動需避免）。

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
- **期間切換期間**（延續，測試 2 本輪改為真實日期變更）：送出新期間（`2026-12-01→2026-11-01`，非僅切換
  `mode`）時，舊下鑽面板先清除、舊請求先中止，新資料就緒前顯示「載入中」而非舊資料。
- **成本缺漏**：`ServiceEconomics`／`unavailableMetric` 以 `gaps` 陣列列出具體缺口文字（如「缺乏來源」「五類必要
  成本尚未完整歸集。」），而非以 0 或空白代替。
- **樣本不足**：`partial` 狀態的指標同時揭露 `observations`／`pending`，供使用者判斷是否足以視為可比較結果。
- **403（權限不足）**：轉譯為「目前身分無權查看此資料」的 `alert`，與下方「讀取故障」文字不同，可重試並正確恢復。
- **讀取故障（一般失敗）**：保留原始錯誤文字（如 `network-down-synthetic`）於 `alert`，與權限不足訊息不同、與空
  清單不同。
- **真正空資料**：`total === 0` 時顯示「這個期間沒有可檢視的來源紀錄」且不是 `role="alert"`，確認空清單不會被
  誤判為錯誤或拒絕。

## 未驗範圍

- 未啟動瀏覽器／`pnpm dev`／Playwright（VM 限制，依派工指示不得啟動預覽／瀏覽器測試伺服器）；上列測試改以
  `jsdom` 掛載正式 bundle 的方式驗證互動，未涵蓋真實瀏覽器算繪與 1440×900 螢幕截圖證據。
- 跨租戶、政策核定、母卡 `UX5-KPI` 的實機與外部驗收不在本卡範圍，沿既有分工保留給原卡與正式稽核流程。
- `S21.4` 設計稿中「成熟 cohort 觀察期」「改善措施指派」屬管理流程與既有模組（M11/M14 等）責任分工，非
  `AnalyticsWorkbench` UI 本身的呈現缺陷，未在本卡範圍內變更。
- `App.tsx` 本輪僅透過正式 `App` 掛載驗證（identity remount 行為未變、未修改），仍由 FOUNDATION 持有寫入權；
  若未來確需改 `App.tsx`，需先完成逐檔交接。
- 新增的 `tests/modules/analytics/test_ux5_snapshot_consistency.py` 以 `frozen_mock`／`AnalyticsService`+
  `MockFacts` 驗證後端不變量，非涵蓋全部 M14 分析端點；完整後端回歸仍以 `qa/test_ux_v4_analytics.py` 為準。
