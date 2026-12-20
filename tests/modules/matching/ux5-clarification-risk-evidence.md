# UX5-MATCH-DEV-9｜S03.2 逐項風險事實與匹配原因

接回 [UX5-MATCH W02](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 UI-08 唯讀逐項依據表。沿用 [DEV-3](ux5-clarification-drawer.md) 的正式 App 入口、[S03.2 原稿](../../../docs/ux-v5/source/S03_2.dc.html)、[UI-08](../../../docs/10-ui-ux.md)、[共用契約](../../../design/component-contracts.md)和 [tokens](../../../design/tokens.json)。未改母卡、原候選或樣式。

分支 `codex2/ux5-match-dev-9` 由起查點 `1d1b502e7cd1652322dca321f47746d250980bb8` 快轉至 base `836b57f3bcd03ebf3f521e8d222b61e2e1f938ec`。測試錨點 `57cb14304eaaf824772fdd0e35ff380557de5e26` 保留原產品。修正與測試 head 為 `60f0c2b36c0fc14e93b0da40df2286430748baf8`。其後僅加入本紀錄，候選完整 SHA 記在 PR head 與 handoff。

## 正式路徑與驗收

App → UI-08 SuitabilityMatchingScreen 限 suitability_reviewer → [MatchingScreen](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 的 ready view → [ClarificationDrawer](../../../apps/admin/src/features/matching/ClarificationDrawer.tsx)。沿用 [http.py](../../../apps/api/src/modules/matching/http.py) 的 resolve_context、_staff 及客戶授權。[service.py](../../../apps/api/src/modules/matching/service.py) 的 _view 依指定評次取 run.decision，[rules.py](../../../apps/api/src/modules/matching/rules.py) 的 Candidate.to_api 提供 [PortfolioMatchingCandidate](../../../api/openapi.yaml) 欄位。風險為字串，已知值取自 RISK_ORDER。

| 驗收與觸發 | 修改與正式依據 | [具名案例](ux5-clarification-risk-evidence.test.mjs) 依檔案順序，原版 → 修正 |
|---|---|---|
| 合資格、需釐清、已排除 | marketRisk 共用低、中、高、很高，移除主頁局部映射。每列保留上架、說明、可得方案版本及原因 | 1 舊版 synthetic-c 的 fixed-15 後直接接臺北時點，缺 US／中。修後三列分別核對 US／中、TW／高、JP／很高、時間與原因 |
| 同模型歷史快照 | version 是目前 workspace.version，歷史抽屜隱藏此欄，保留原 Profile、規則及評次 | 2 舊版缺市場級別。修後第 1 次只有 HK／低、old-desc、原排除原因，無目前版或其他列 |
| 未知與缺漏 | resultLabel 僅控制顯示，合資格列須有可識別的風險、時點、版本、方案與原因。總覽須至少有一列支持。保留伺服器命令條件 | 3 舊版仍顯示符合資格。修後 future、constructor、空級別、空市場、壞時點、空說明版、空原因與缺方案均標依據不足 |
| 切客與開關 | 沿用已授權的頁面資料、焦點與 inert 生命週期 | 4 舊版缺同列市場。修後同模型換客只見 KR／低與新時點。兩次客戶 GET，無額外讀寫。既有 DEV-3 另驗關閉、取消、焦點、撤權及延遲回應 |
| 獨審與 CI | 首輪候選交 Codex 原生資格檢查及獨審 | 同 SHA hosted CI、合併待管理器紀錄 |

## 可重跑檢查

Node 22.23.5 以 Vite write:false 載入正式 main.tsx，合成 HTTP 與 JSDOM 缺少的 dialog 原語。Python 使用合成測試資料。以下除原版外均在產品與測試 head 執行。

| 命令 | 退出碼 | 實跑結果 |
|---|---|---|
| `node --test tests/modules/matching/ux5-clarification-risk-evidence.test.mjs` | 1 → 0 | 原版 4 敗、0 過、0 略，修後 4 過、0 敗、0 略。修後第 3 例另含同評次歷史按鈕 |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 45 過、0 敗、0 略，含既有 41 例 |
| `npm --prefix apps/admin run typecheck` | 0 | tsc -b 通過 |
| `PYTHONPATH=.:apps/api/src "$ORCH_STATUS_ROOT/.venv/bin/python" -B -m pytest -p no:cacheprovider -q -ra tests/modules/matching qa/test_ux_v4_matching.py` | 0 | 54 過、0 敗、0 略，343.96 秒。OpenTelemetry 與 Starlette TestClient 棄用警告各一 |
| `git diff --check origin/dev...HEAD` | 0 | 無空白錯誤 |

無 API、事件、資料表、migration、權限或外部專案修改，無回填需求。Profile 期限、專業結論、契約影響仍顯示尚未取得。未啟動伺服器、瀏覽器或外部整合。FOUNDATION 收據、完整 UC-03、桌面視覺與鍵盤證據、正式政策核定仍由母卡驗收。
