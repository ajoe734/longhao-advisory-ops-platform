# UX5-MATCH-DEV-15｜核對歷史評估的完整時點

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) W02 的評估依據、W03 的無匹配判定與 W04 的歷史結果保存。UI-08 的 S03.1 歷史標籤和 S03.2 唯讀抽屜沿用既有設計。首輪由 Codex 實作，交 Claude 獨審。

## 版本與範圍

- 在指定工作樹 `codex/ux5-match-dev-15` 執行 `git fetch origin`。起點與 `origin/dev` 均為 `f2181da95fbab33b21fe5a2b3558d286ee7cc85c`。以 `git merge-base --is-ancestor` 逐筆確認 DEV 至 DEV-14 的 #129、#173、#183、#238、#244、#246、#274、#285、#307、#335、#346、#398、#412、#421 均已包含。開工時無同名遠端分支、PR 或既有候選。
- 最小反例 `308652262d946187e851435c4bb942fa1645c565`。完整[元件測試](ux5-history-instant-evidence.test.mjs) A 為 `0271728a9c34980c9dd1bd48ea220d2fc43eeae9`，產品碼與起點相同。產品修正 B 為 `ac69dc5b30ed8c2fdc2301c21c94ede88ab1b3a4`，測試與 A 相同。後續僅增加本紀錄。最終候選 SHA 由本卡 handoff 與 PR head 核對。
- 變更限 [ClarificationDrawer.tsx](../../../apps/admin/src/features/matching/ClarificationDrawer.tsx)、上述測試與本文件。未變更共享 screens、樣式、訂閱草稿、API、授權、事件或資料庫。無 migration、回填或新正式設定。

## 正式呼叫路徑與資料界線

[SuitabilityMatchingScreen](../../../apps/admin/src/screens/suitabilityMatching.tsx) 只為 `suitability_reviewer` 掛載 [MatchingScreen](../../../apps/admin/src/features/matching/MatchingScreen.tsx)。`load` 核對指定評次與身分。`historyLabels` 經 `historyLabel` 取得同版歷史按鈕文字，`ClarificationDrawer` 在選定歷史時顯示「觸發規則與疑點」。兩者在 `stale && reason === "evaluation_stale"` 時共用 `originalRunLabel`。

移除明細與歷史列的原字串比較。先確認同評次只有一列、規則版本相同，再用既有 [instantMicros](../../../apps/admin/src/features/analytics/AnalyticsTime.ts) 核對兩端。該函式驗證曆日，以整秒處理偏移，另將小數補足六位，以 BigInt 保留微秒。明細缺值或解析失敗立即拒絕，無效歷史列也無法等於有效瞬間。合資格仍須有候選通過 `supportsEligibility`。

核對其餘入口後，`runKey` 仍只按完整摘要識別同一授權範圍的快取，摘要換寫法時可使其他評次的合資格標籤回到「待查看依據」。所選評次會重新核對。時間格式化、候選欄位可讀性、統計快照與原請求時間各有自己的用途，均未拿毫秒值判定兩筆評估相同。

[staff_view](../../../apps/api/src/modules/matching/http.py) 由 `resolve_context`、`_staff` 和客戶 ID 決定查詢範圍。[MatchingService.get / _view](../../../apps/api/src/modules/matching/service.py) 依租戶、客戶及評次取原 Run，最新評估過期時以歷史列保留原 state。[0008](../../../database/migrations/0008_matching.sql) 的 `kyc.m03_state_revision` 保存 `matching_workspaces` 修訂。評估時點來自 `Run.evaluated_at`，與修訂寫入時間分開。

[OpenAPI](../../../api/openapi.yaml) 的 `PortfolioMatchingStaffView.evaluated_at` 可為 null，`PortfolioMatchingRun.evaluated_at` 必填。兩者的時間字串均引用 UTC Z、最多六位小數的 `id013`。[wire_time](../../../apps/api/src/modules/kyc_suitability/domain.py) 仍輸出 UTC Z 六位小數。帶偏移字串是本卡要求的前端容錯案例，未擴大 API 的合法輸出。結構不合法的投影（如歷史列缺少必填欄位）仍由 `readView` 擋下，使用原讀取失敗與重試流程。

## 驗收對照

Vite 在記憶體建置正式 `src/main.tsx`，jsdom 掛載 UI-08。僅替代 HTTP、合成身分與 dialog 開關原語。每例輸入合成客戶、查詢、點「第 4 次」、開啟「檢視評估依據」，核對歷史標籤及抽屜結果。僅兩次匹配 GET，第二次帶 `?evaluation_version=4`。抽屜僅有「關閉」，提示當時結果不可供新申辦。

| 觸發與驗收 | 正式入口及測試序號 | A → B 實際結果 |
| --- | --- | --- |
| 同一瞬間 | `originalRunLabel` 兩入口，1–8 | 明細 `2026-12-12T02:20:00Z` 與唯一同規則 `no_match` 列 `2026-12-12T10:20:00+08:00`，兩處「依據不足」→「無匹配」。交換兩端、負偏移跨日、半小時偏移跨閏日、小數補零和六位微秒同樣修復。相同 UTC 前後皆通過。 |
| 不同瞬間與微秒 | 9–12 | 兩版均拒絕不同秒、相同鐘面不同偏移、`.123456Z` 對等秒的 `.123457+08:00`、整秒差一微秒。B 兩處均為「依據不足」。 |
| 缺失、無效 | 13–21 | null 明細與空歷史時間前後均拒絕。兩端同為空字串、壞字串、缺時區、非閏年 2 月 29 日、24 時、無效偏移或七位小數，兩處「無匹配」→「依據不足」。 |
| 唯一列、評次、規則 | 22–24 | 同版兩列即使等價仍均拒絕，缺少所選版本時無該版標籤且抽屜拒絕，換規則仍拒絕。 |
| 候選依據 | `supportsEligibility`，25–26 | 完整候選「依據不足」→「符合資格」。空組合引用仍為「依據不足」。 |
| 抽屜與恢復、同候選審查及 CI | 下表及 GitHub bus | 本機 121 例通過。Claude 獨審、必要 hosted CI 及合併待同候選流程記錄。 |

## 可重跑檢查

Node 22.23.5、npm 10.9.9、React 19.3.1、jsdom 26.1.0、TypeScript 7.0.2、Vite 8.3.8。下列 Node 檢查均無略過、取消或待辦。

| 命令 | 版本與退出碼 | 結果 |
| --- | --- | --- |
| `node --test tests/modules/matching/ux5-history-instant-evidence.test.mjs` | 最小反例 1，A 1，B 0 | 舊版 1 敗，擴充後 11 過 15 敗，修後 26 過 0 敗 |
| `TZ=America/New_York node --test tests/modules/matching/ux5-history-instant-evidence.test.mjs` 及 `TZ=Asia/Taipei` 同命令 | B 各 0 | 各 26 過 0 敗 |
| `node --test tests/modules/matching/*.test.mjs` | B 0 | 121 過 0 敗，含 95 個既有抽屜、風險依據、撤權、整頁重載、原鍵恢復、版本衝突、投影及統計重試案例 |
| `npm --prefix apps/admin run build` | B 0 | `tsc -b` 和 Vite 通過，235 個模組。Vite 提示主 JS 1,073.48 kB 超過 500 kB |
| `git diff --check origin/dev...HEAD` | B 0 | 無空白錯誤 |

本 VM 未啟動伺服器、瀏覽器或 Docker，未執行 PG 或真實外部驗收。母卡、候選、W01–W05、UX5-FOUNDATION 相依、UC-03-A/B/C、Windows 實機及完整驗收均保留。`operational_acceptance_sha` 和 `ux_v5_acceptance_report` 仍由母卡追蹤。
