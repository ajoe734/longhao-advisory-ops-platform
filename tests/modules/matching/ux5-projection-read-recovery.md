# UX5-MATCH-DEV-10｜UI-08 匹配投影讀取恢復

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 W01、W02、W05，涵蓋 S03.1 目前與歷史讀取、S03.2 共用投影入口及原請求恢復。沿用 [DEV-9](ux5-clarification-risk-evidence.md) 的顯示判斷，原分支 `codex2/ux5-match-dev-9` 為 `7d5729eed3da1b04cde879658fede76a1c20ef4e`，已由 #307 合入 `499bd658389fab981535ce327860f20e2c9b5293`。

本卡唯一寫入者 Codex2，隔離分支 `codex2/ux5-match-dev-10`。開工時 fetch 後 HEAD 與 origin/dev 同為下列 base，未見本卡既有遠端分支或 PR。

- Base `6f257a06e0b0ba25e59b1c59543700344f019de1` 包含 #307。
- A `70b6ecd437d23ac8fd70a8df4f62e97c03f33803` 僅加測試，產品同 base。
- B `6a50d1b4ec0feffaf81daa129e22d21212b745c9` 為產品與測試 head。其後僅新增本紀錄，完整交審 SHA 由 PR head 及 handoff 記錄。

## 正式路徑與修正

[掛載測試](ux5-projection-read-recovery.test.mjs) 以 Vite write:false 載入正式 main.tsx，在 JSDOM 用合成 suitability_reviewer 進入 `#/suitability/assessments/synthetic-id`，從客戶查詢表單操作。僅模擬 HTTP。授權與資料歸屬沿用 [http.py](../../../apps/api/src/modules/matching/http.py) 的 resolve_context、_staff 及客戶檢查。[service.py](../../../apps/api/src/modules/matching/service.py) 的 _pending、_view 和 [rules.py](../../../apps/api/src/modules/matching/rules.py) 的 Candidate.to_api 對應 [OpenAPI](../../../api/openapi.yaml) PortfolioMatchingStaffView、Candidate、Offer、Run。

[MatchingScreen.tsx](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 的 load、command 重播前查詢及成功回執一律經 readView。從 unknown 檢查必要欄位型別、可空值、正整數、各層狀態與方案週期，再交給 observeCurrent、historyLabels 或清除原請求。此處只檢查投影結構，風險代碼、字串內容與時間顯示仍由既有元件判讀。未更動共用 StatePanel、樣式、命令、權限、契約、事件或資料表，無 migration、回填或新增生產設定。

| 驗收與觸發 | A → B，案例依測試檔順序 | 恢復與副作用 |
|---|---|---|
| 1 候選 null | A 讀 name 拋 TypeError，B 顯示 MATCHING_READ | 重新載入後合成模型顯示依據不足，未知風險、空市場、空說明版與 null 方案仍可讀取 |
| 2–8 歷史 null、缺說明、候選與歷史狀態混用、方案不完整、歷史版本為字串、Profile 版本為物件 | A 僅 2 通過，歷史 null 已由 load 捕捉。B 全過 | 1–8 每例同客戶兩次 GET，失敗時無命令按鈕，零 POST |
| 9–10 重新載入回 401 或 403 | A、B 均通過 | 三次 GET 後拒絕存取，清除舊資料，零 POST |
| 11 選歷史後取得 null 候選 | A 讀 state 崩潰，B 可重試 | 目前一次 GET，兩次歷史 GET 均指定 evaluation_version=1，恢復唯讀，零 POST |
| 12 成功回執 history 含 null，重播前 GET 亦異常 | A 在 historyLabels 前已清除原紀錄，查不到原鍵重播。B 保留未知結果與原鍵 | 查原筆、失敗的重播前查詢與重新載入均未增加 POST。再次明確重播後總計六次 GET、兩次 POST，路徑、鍵、If-Match 4、evaluate 內容相同 |
| 13 版本衝突後讀到壞歷史列 | A、B 均通過 | 保留 412，重試後比較版本 4 與 5，重新評估停用，僅原 POST 一次 |
| 同候選獨審及 CI | 待 Antigravity 開工前從原生入口核對資格、剩餘容量與實際 run | 獨審、hosted CI checkout、merge 與合併後驗收由候選流程另記 |

## 實跑紀錄

| 命令 | 版本與退出碼 | 通過／失敗／略過 |
|---|---|---|
| `node --test tests/modules/matching/ux5-projection-read-recovery.test.mjs` | A 退出 1，B 退出 0 | 4／9／0 → 13／0／0 |
| `node --test tests/modules/matching/*.test.mjs` | B 退出 0 | 77／0／0，含新增 13 例 |
| `npm --prefix apps/admin run build` | B 退出 0 | TypeScript 與 Vite 8.3.8 通過，壓縮後 chunk 超過 500 kB 警告 |
| `git diff --check origin/dev...HEAD` | B 退出 0 | 無空白錯誤 |
| `PYTHONPATH=.:apps/api/src "$ORCH_STATUS_ROOT/.venv/bin/python" -B -m pytest -p no:cacheprovider -q -ra tests/modules/matching qa/test_ux_v4_matching.py` | B 退出 0 | 54／0／0，320.08 秒。OpenTelemetry 與 Starlette TestClient 棄用警告各一 |

Node 22.23.5、Python 3.12。未啟動伺服器、瀏覽器、外部整合或進行桌面驗收。母卡 UC-03、FOUNDATION 收據、正式政策核定與外部驗收全部保留。
