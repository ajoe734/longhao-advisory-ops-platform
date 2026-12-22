# UX5-MATCH-DEV-3｜S03.2 原評估依據與逐項阻擋原因

本卡接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 W02 與 W03 依據檢視，涵蓋 UC-03-A 的候選解釋及 UC-03-B 的排除與來源失敗區分。依據為 [S03.2 原稿](../../../docs/ux-v5/source/S03_2.dc.html)、[共用元件](../../../design/component-contracts.md)、[tokens](../../../design/tokens.json) 與 [UI-08](../../../docs/10-ui-ux.md)。本次只交開發候選，原卡與既有候選均未修改。

## 版本與接線

- 分支 `codex/ux5-match-dev-3`，起點及同步的 `origin/dev` 為 `c80cd53d85c7afd5c504877590446c9b415e410b`。產品及測試 head 為 `b3c35f578f372aec4cba788407c41ccf66848ee4`。下一筆只加入本檔，最終 candidate SHA 以 PR head 和 Supervisor handoff 的完整值為準。
- [#129](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/129) 合併於 `e30995121f12a34a587e9f1f2928d035939f2f3d`，已提供未知結果、查原筆與 412 比較。[#173](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/173) 合併於本卡起點，已提供 [整頁重載、身分核對與原鍵恢復](ux5-document-reload-recovery.md)。沿用 W01、W05，未建立其他送出、儲存或恢復入口。
- 正式路由 `#/suitability/assessments/:id` 經 `main.tsx → App → SCREENS["UI-08"] → SuitabilityMatchingScreen → MatchingScreen`。App 的同一身分建立 authorizedFetch，身分鍵或路由改變會重掛畫面。入口限 suitability_reviewer，`requestScope` 再核對名冊。伺服器以 [http.py](../../../apps/api/src/modules/matching/http.py) 的 `resolve_context`、`_staff` 和租戶、客戶 UUID 授權。
- 變更限 [MatchingScreen.tsx](../../../apps/admin/src/features/matching/MatchingScreen.tsx)、[ClarificationDrawer.tsx](../../../apps/admin/src/features/matching/ClarificationDrawer.tsx)、[正式 App 掛載測試](ux5-clarification-drawer.test.mjs) 與本檔。未改共用 screens、shell、API、事件、資料表、migration 或外部專案。沒有資料轉換或回填。

## 驗收對照

編號為新增測試檔內的執行順序，均使用下方產品 head 的 Node 命令。新卡首輪尚無獨審退修。

| 驗收／觸發 | 正式依據與修正 | 重現與驗證 | 界線 |
|---|---|---|---|
| UI-08 進入、背景隔離與關閉 | MatchingScreen 僅於 ready 傳入當次 MatchingView。ClarificationDrawer 以原生 showModal、根節點 inert、捲動鎖及焦點復原處理開關 | 1–2。原版已有兩列但無入口。修後一次客戶 GET，開關不另讀寫。關閉或 cancel 後返回原按鈕，保留尚未送出的另一客戶 ID 與捲動值。抽屜客戶取自已讀取的路徑 | 原生鍵盤與視覺仍待桌面驗證 |
| Profile、評估、規則與候選理由 | [service.py](../../../apps/api/src/modules/matching/service.py) 的 _view 與 [rules.py](../../../apps/api/src/modules/matching/rules.py) 的 Candidate.to_api。逐列顯示模型引用、上架版、說明版、可得方案版、風險時點及原因 | 3、8。確認匹配資料版 11、評估版 4、規則 rule-8 各自取值。並列合資格、需釐清及排除。S03.1 保留 Profile／評次摘要、核准說明、風險、狀態和價格，移除取代的明細 | 評估與風險時點標臺北時間，Profile 更新時點和有效期限未提供 |
| 歷史、過期、來源失敗、真正無匹配 | load 核對指定 evaluation_version，歷史與過期抽屜只可關閉。過期時 S03.1 仍可明確啟動新評估 | 4–5。歷史讀到原版規則與排除原因，關閉仍在同一次。有效 suitability_denied、GET 503 與 source_unavailable 分開。統計 503 只影響統計，見 8 | 未以舊版承接新申辦 |
| 更正案、專業判斷及既有服務 | [PortfolioMatchingStaffView](../../../api/openapi.yaml) 只提供 clarification_requested。登記不證明網站已開案 | 3、5、8–9。未取得的欄位標「尚未取得」。無代填、改答案、人工通過或契約處置按鈕。登記後不推定等待客戶或終止服務 | 判斷保存及契約影響仍缺正式資料 |
| 原命令與未決意圖 | 父畫面提供唯一一組按鈕，沿用 command、allowed、readAttempt、observeCurrent、replaceAttempt 及 StatePanel | 6–9。兩個 action 分別連點只送一次，未知時停用兩者，查原件後僅明確重播才有第二次 POST。路徑、本文、If-Match 11 和鍵相同。登記成功僅匹配資料版升至 12。412 展開比較再開關抽屜，不跳過核對 | Python 合成 runtime 另驗同鍵不增評次、收據、稽核或 outbox |
| 撤權、身分、客戶與延遲回應 | 命令拒絕走 denied。統計與明細同經 _staff，MatchingMetrics 對 401／403 呼叫 denyView，只清除發起查詢的 view。卸載會移除 portal、解除隔離 | 10–13。命令 403、開啟中統計 403 均清空。另一審查人員須重新查詢，業務無入口。切客後舊 POST 成功與統計 403 均不影響新抽屜 | 既有 28 例另含 GET 403、延遲歷史、換人、重載及版本下限 |
| 獨審與完整 CI | 本次 PR 及候選交由 Claude 獨立核對 | 尚待同 SHA 獨審與完整 hosted CI，合併另記 | 未自審、未合併、未執行外部驗收 |

## 可重跑證據

Node 22.23.5、jsdom 26.1.0、Python 3.12.3、pytest 9.2.0。Vite 以 write:false 打包正式 main.tsx。測試合成 HTTP 回應及 JSDOM 缺少的 showModal／close 原語，未替換產品查詢、授權比對、命令或焦點邏輯。Python 走 M03 合成 TestClient 與正式 handler，未接外部供應商。

| 產品與測試 head `b3c35f578f372aec4cba788407c41ccf66848ee4` | 退出碼 | 實跑結果 |
|---|---|---|
| `node --test tests/modules/matching/*.test.mjs` | 0 | 41 過、0 敗、0 略。抽屜 13、整頁重載 17、評估恢復 11 |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra tests/modules/matching qa/test_ux_v4_matching.py` | 0 | 11 過、0 敗、0 略。Starlette TestClient 使用 httpx 的棄用警告 1 次 |
| `npm --prefix apps/admin run build` | 0 | tsc -b 與 Vite 8.3.8 完成，210 模組，主 JS 829.49 kB，超過 500 kB 警告 |
| `git diff --check origin/dev...HEAD` | 0 | 無空白錯誤 |

### 反例與開發過程

1. 僅加測試的 `fe82d08dc5e2df983f180f29ba0ba064cc42faa7` 保留基準產品碼。`node --test tests/modules/matching/ux5-clarification-drawer.test.mjs` 退出 1，0 過、1 敗、0 略，斷言 UI-08 must expose the clarification drawer on the authorized matching result。接線後通過。開發中 evaluation-recovery 曾有 10 過、1 敗，主畫面遺漏來源故障說明，已於 `398b218a9947dd74db367bfa263f3acba6a4dae4` 恢復。
2. `5b682c1a7677b8b604f9b1f6a4e93b1bf1ded194` 同一抽屜命令退出 1，11 過、1 敗、0 略。開啟後統計 403 仍殘留原客戶，斷言 drawer must be removed when access ends。此前一次測試在列印 DOM 差異時中止，改用布林斷言後才取得上述完整結果。`a90f661295cad8745f4f56d79357546bfcc089b7` 修正後抽屜 12 過。
3. `a90f661295cad8745f4f56d79357546bfcc089b7` 全 Node 退出 1，39 過、1 敗、0 略。既有 R2 conflict 需要在展開比較前核對 current-8。將規則版留在 412 版本摘要，移除其展開後的重複顯示。`node --test --test-name-pattern='R2 conflict|412' tests/modules/matching/*.test.mjs` 退出 0，5 過。另增登記成功與統計 503 正向案例，最終結果見上表。

## 合併後接回

原卡 UX5-MATCH 保留完整 S03.2 判斷保存、網站更正與解除條件、UC-03-C 逐契約服務影響、正式規則與來源核定、FOUNDATION 及桌面驗收。依 VM 限制未啟動服務、瀏覽器或 Docker，無桌面截圖、鍵盤巡覽、縮放、真實捲動或外部驗收結論。原卡的 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍待合併後驗證。
