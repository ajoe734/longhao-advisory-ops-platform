# UX5-KPI-DEV｜經營分析快照一致與完整性狀態操作 — 證據

- Task: `UX5-KPI-DEV`（development_for `UX5-KPI`）
- 正式入口：`UI-21` `/crm/funnel`（`apps/admin/src/platform.ts:53,68`、`apps/admin/src/screens/index.ts:49` →
  `FunnelScreen`，`apps/admin/src/screens/operations.tsx:125-129`）。身分不具 `sales_supervisor`／`marketing`
  角色（本卡合成身分 `finance-operator`／`delivery-operator` 皆非）時渲染 `AnalyticsWorkbench`
  （`apps/admin/src/features/analytics/AnalyticsWorkbench.tsx:201-237`）。
- 設計依據：`docs/ux-v5/text/UC_21.txt`（UC-21-H，第 334-377 行）、
  `docs/ux-v5/text/S21_4.txt`（S21.4 全文）。
- 核對結果：既有 `AnalyticsWorkbench.tsx`／`App.tsx` 已符合下列 UC-21-H/S21.4 條目，本輪未修改產品程式
  （`AnalyticsWorkbench.tsx`、`App.tsx`、`analytics.css` 對 base 的淨 diff為零）。

## UC-21-H / S21.4 條目逐項對照

| UC-21-H / S21.4 條目 | 正式入口依據 | 對應測試 |
| --- | --- | --- |
| 步驟 02：固定收入／收現／退款、直接成本／共用分攤分列，預測與已實現分開 | `ServiceEconomics`（`AnalyticsWorkbench.tsx:164-199`）以 `flowLabels`／`costLabels` 分列 `consolidated`／`chains[].flows`／`cost_totals`／`chains[].costs`，`contribution` 與 `total_cost` 各自保留來源 `entries`／`allocations`（`SourceRef`） | `metrics, drill-down and service-economics for one mount share a single snapshot and period` |
| 步驟 03：從差異下鑽具體案件及成本 | `MetricRows`→`DrillRecords`（`AnalyticsWorkbench.tsx:106-161`）每筆記錄含 `sources`（module/resource/id/at/version/link） | 同上；及 `switching metrics mid-flight...` |
| S21.4 正文：「物件依本案來源帶入」「資料時點」—指標、下鑽、服務經濟須同一快照與期間 | `period.as_of`／`period.start,end`／`metric_version` 經由同一 `filters`／`at` 傳給 `DrillRecords`、`ServiceEconomics`（`AnalyticsWorkbench.tsx:230-234`） | `metrics, drill-down and service-economics for one mount share a single snapshot and period` |
| 例外 1｜分母不成熟／樣本不足 → 僅列觀察，不當可比較排名；不刪失敗名單 | `metric.state === "partial"` 時同時顯示 `value` 與 `observations`／`pending`（`MetricRows`，`AnalyticsWorkbench.tsx:146-148`），不隱藏未完成樣本 | `a partial metric discloses its value with pending/observed counts...` |
| 例外 2｜成本或合法客戶實績不足 → 顯示暫估／不可計算與缺口，不當零成本或零獲利 | `metric.state === "unavailable"` 時 `value` 為 `null`，`MetricRows` 顯示狀態文字而非 0（`AnalyticsWorkbench.tsx:147`），並列 `gaps`（`Gaps`，`AnalyticsWorkbench.tsx:96-98`）；`ServiceEconomics` 的 `close_state`／`gaps` 同理 | `a partial metric discloses its value with pending/observed counts; an unavailable metric never shows a number` |
| S21.4 共用狀態｜權限受限 → 彙總可見、敏感明細不返回，不能匯出繞過 | `useAnalytics` 將 403 轉為訊息「目前身分無權查看此資料」而非顯示資料（`AnalyticsWorkbench.tsx:76-77`） | `permission-denied, a generic read failure and a genuinely empty result stay distinct and each recovers` |
| S21.4 共用狀態｜載入／空／失敗／未知／恢復（§2.2） | `Load<T>` 三態＋`Status` 元件（`AnalyticsWorkbench.tsx:29,90-94`）：載入中（`role="status"`）／失敗可重試（`role="alert"`）／空清單自身文案（非 alert） | `permission-denied, a generic read failure and a genuinely empty result stay distinct and each recovers` |
| 跨子流程｜身分切換須視為新 cohort／新權限，不得延續舊選取 | `App.tsx:204` 畫面容器 `key={`${identity?.key ?? "anonymous"}:${location}`}` 隨身分改變而整個 remount，中止舊 `fetch` 並捨棄 `selection` state | `switching identity mid drill-down remounts the workbench and discards the stale selection and request` |

## 可否證性：突變測試

於隔離修改（修改後立即以 `node --test` 確認指定案例失敗，再以 `Edit` 還原至與 base 零 diff，未 commit 突變版本）：

| 突變 | 位置 | 預期失效案例 | 實際結果 |
| --- | --- | --- | --- |
| 移除 `useAnalytics` cleanup 的 `request.abort()`（改為 `() => {}`） | `AnalyticsWorkbench.tsx:85` | 指標中途切換／送出新期間不應留舊下鑽 | `switching metrics mid-flight...` 於斷言 `pending.auto.request.signal.aborted` 失敗；`switching identity mid drill-down...` 於斷言 `pending.records.request.signal.aborted` 失敗。其餘 3 例不受影響 |
| `.screen` 容器 key 移除 identity（改為 `key={location}`） | `App.tsx:204` | 切換身分後舊下鑽與舊請求不應殘留 | `switching identity mid drill-down...` 於斷言 `the old identity's in-flight drill request must be aborted` 失敗。其餘 4 例不受影響 |

兩次突變均先經 `git diff --stat` 確認作用範圍僅該行，還原後再次以 `git diff --stat` 確認淨 diff 為零，才回到標準候選重跑。

## 實跑命令與結果

| 命令 | 版本 | 結果 | 備註 |
| --- | --- | --- | --- |
| `node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs` | Node v22.23.5 | `tests 5 / pass 5 / fail 0` | 對 base（未突變）程式碼 |
| `python3 -m pytest qa/test_ux_v4_analytics.py -q` | pytest（`~/.local/bin/pytest`） | `22 passed, 1 warning in 89.02s` | warning 為既有 `httpx`/`starlette` 棄用提示，與本卡無關 |
| `npm run build --prefix apps/admin` | vite 8.3.8 | `✓ built in 575ms`（`tsc -b && vite build` 均成功） | 僅有 chunk size 建議性警告，非錯誤 |

`apps/admin` 原無 `node_modules`／lockfile；本輪於 `apps/admin` 執行 `npm install` 以取得 `jsdom`／`vite` 等既有
`devDependencies` 供測試與建置使用，未變更 `package.json`，產生的 `package-lock.json` 未加入版本控制（不在
`write_scopes` 內）。

## 狀態種類區分與安全恢復

- **快照不符**：若指標、下鑽、服務經濟分屬不同 `as_of`／期間即違反單一快照假設；測試 1 以
  `assert.equal(seen.economics[0].searchParams.get("as_of"), BASE_AS_OF)` 等斷言鎖定同一快照與期間參數。
- **期間切換期間**：測試 2 送出新期間時，舊下鑽面板先清除、舊請求先中止，新資料就緒前顯示「載入中」而非舊資料
  （`assert.match(text(), /載入中/)`），避免「摘要刷新但子查詢仍持有舊選取」。
- **成本缺漏**：`ServiceEconomics`／`unavailableMetric` 以 `gaps` 陣列列出具體缺口文字（如「缺乏來源」），而非以
  0 或空白代替。
- **樣本不足**：`partial` 狀態的指標同時揭露 `observations`／`pending`，供使用者判斷是否足以視為可比較結果，不
  以單一數值冒充已成熟結果。
- **403（權限不足）**：轉譯為「目前身分無權查看此資料」的 `alert`，與下方「讀取故障」文字不同，可重試並正確恢復
  （測試 4 第二步）。
- **讀取故障（一般失敗）**：保留原始錯誤文字（如 `network-down-synthetic`）於 `alert`，與權限不足訊息不同、與空
  清單不同（測試 4 第一步）。
- **真正空資料**：`total === 0` 時顯示「這個期間沒有可檢視的來源紀錄」且不是 `role="alert"`，確認空清單不會被
  誤判為錯誤或拒絕（測試 4 第三步，`assert.ok(!find('[role="alert"]'))`）。

## 未驗範圍

- 未啟動瀏覽器／`pnpm dev`／Playwright（VM 限制）；上列測試改以 `jsdom` 掛載正式 bundle 的方式驗證互動，未涵蓋
  真實瀏覽器算繪與 1440×900 螢幕截圖證據。
- 跨租戶、政策核定、母卡 `UX5-KPI` 的實機與外部驗收不在本卡範圍，沿既有分工保留給原卡與正式稽核流程。
- `S21.4` 設計稿中「成熟 cohort 觀察期」「改善措施指派」屬管理流程與既有模組（M11/M14 等）責任分工，非
  `AnalyticsWorkbench` UI 本身的呈現缺陷，未在本卡範圍內變更。
