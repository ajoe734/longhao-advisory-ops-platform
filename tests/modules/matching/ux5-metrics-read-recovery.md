# UX5-MATCH-DEV-11｜匹配統計讀取恢復

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) S03.1 的 UI-08 查詢與 W01、W05 的原請求及授權隔離回歸。保留母卡候選與外部驗收。此卡處理獨立統計 GET，[DEV-10](ux5-projection-read-recovery.md) 的評估投影與命令恢復維持原狀。

## 版本與來源

- 指定 base `476be57c5fba9fd23e0b05ad5089ed38ca6738f8`，已用 git merge-base --is-ancestor 確認包含 #335 `41c725d3706d841fdb08538a49b6f7a9c8e71ad6`。fetch 後 dev 前進至 `98cb588857420bcde82422de078aa3d0b9f27726`，差異僅合規模組。未見既有同名遠端分支、PR 或候選。
- A `cfad2753900c4e967d053cdb634dae2d5c4f19bc` 加入[正式入口專測](ux5-metrics-read-recovery.test.mjs)，產品同 base。B `540d837d34db25cd53bac8b84b1115ed65441fb2` 修改 [MatchingScreen.tsx](../../../apps/admin/src/features/matching/MatchingScreen.tsx)。後續只加本紀錄，完整候選 SHA 見 PR head 與 handoff。
- 分支 `codex2/ux5-match-dev-11` 由 Codex2 實作。A、B 的 Git author 沿用共用設定 Claude2，兩筆 LLM-Agent 皆為 codex2。推送帳號 ajoe734。Antigravity 須先核對實作者與審查帳號獨立性，再審查相同 SHA。

## 正式路徑與驗收

Vite 使用 admin 正式設定及 src/main.tsx 在記憶體建置。JSDOM 由 App → UI-08 SuitabilityMatchingScreen → MatchingScreen 表單查詢 → MatchingMetrics。只在 HTTP 邊界合成身分、健康狀態、投影及統計回應。診斷對照缺 cohort、as_of，正式測試改用完整合法基底並逐項改壞。

[http.py](../../../apps/api/src/modules/matching/http.py) 的 metrics 由 resolve_context、_staff 決定登入租戶與審查權。[service.py](../../../apps/api/src/modules/matching/service.py) 的 metrics 依租戶與 cohort 聚合，分母為零回 null。validMetrics 依 [PortfolioMatchingMetrics](../../../api/openapi.yaml) 核對八個必要欄位、無額外欄、請求群組、UTC 日期時間、非負安全整數及 0–1 或 null 比率。超過 JS 安全整數範圍的計數顯示錯誤以免呈現失真數值。比率沿用來源值，無補零或替代來源。

| 驗收與專測序號 | A 的行為 | B 的行為 |
|---|---|---|
| 1–10 物件、缺欄、負數、小數、非法比率、群組、日期、額外欄位 | 物件觸發 React #31，matching-title 所屬區塊消失。其餘異常仍顯示統計 | 保留查詢與重新整理，局部 StatePanel failed 顯示參考碼，隱藏兩列統計 |
| 11–12 JSON 損壞及 503 | 無重新載入或缺參考碼 | 同區可重試，503 保留 request-503。1–12 均只送一次客戶 GET 及兩次同群組統計 GET，恢復 75%（3／4）與 40%（2／5） |
| 13、18 合法零、空值及切換客戶 | 通過 | 0／4 顯示 0%，兩種 0／0 搭配 null 顯示不可計算。換客戶等待期間清除已顯示統計 |
| 14–15 重試收到 401、403 | 缺重試按鈕 | denyView 清除評估與控制項，顯示無權限 |
| 16–17 同群組切換後舊 200、403 | 通過 | 舊 signal 已取消，延遲成功或拒絕均不覆寫新客戶。全部案例核對 GET 順序，零評估命令 |

## 實跑結果

Node 22.23.5。計數依序為通過／失敗／略過。

| 命令 | 結果 |
|---|---|
| `node --test tests/modules/matching/ux5-metrics-read-recovery.test.mjs` | A 退出 1，4／14／0。B 退出 0，18／0／0 |
| `node --test tests/modules/matching/*.test.mjs` | B 退出 0，95／0／0，含既有 77 例 |
| `npm --prefix apps/admin run typecheck` | B 退出 0，tsc -b 通過 |
| `git diff --check origin/dev...HEAD` | B 退出 0 |

未更改 screens、中央接線、共用樣式、API、資料庫或設定，無 migration 或回填。未執行後端、實機、外部整合或部署。獨立 review、同版必要 CI 及合併由候選流程追蹤，通過後交回母卡。FOUNDATION 與實機驗收仍待原流程執行。
