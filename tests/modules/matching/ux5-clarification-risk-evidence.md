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

## PR #307 首輪獨審退修

Codex 退回的候選為 `2e5b2fa7eb08276fc15aa739a236be0160679838`。本輪 fetch 的 origin/dev 為 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`，新增差異僅在 tests/e2e/ux5_uat，PR 共同基底仍為 `836b57f3bcd03ebf3f521e8d222b61e2e1f938ec`。沿用已發布分支與原 PR。下列版本依序為

- A `a51b3a7165de4aa5d63d778832dfcd313d9df2ac` 僅增加正式 App 反例，產品同退回候選。
- B `d0c21304bfd8f1199abd7da72d2b2105ff230a62` 修正同評次按鈕。
- C `c6fb99c8b5cf9c17384afe84db042bd11546b3d7` 補模型引用檢查與缺值文字斷言。交審版只再更新本紀錄，完整 SHA 以 handoff 與 PR head 為準。

| 觸發與驗收 | 正式呼叫與修正 | 修前 → 修後 |
|---|---|---|
| 目前來源過期，唯一合資格列市場空白或風險 future | service.py 的 _view 用最新 decision 與 live 比較。現況回 needs_review／evaluation_stale，history 保留原狀態。MatchingScreen 歷次按鈕改用 ClarificationDrawer 的 historyLabel，以同評次候選驗證原資格。其他評次仍用各自的摘要 | 案例 5、7 在 A 按鈕誤標符合資格，B、C 均為依據不足。案例 9 證據完整時保留原資格與唯讀警示 |
| 選取舊評次時目前來源過期 | 歷史 GET 保留原 eligible_listings，historyLabel 走原 resultLabel，不再因 stale 略過。抽屜與比較列均使用該次 candidates | 案例 6、8 在 A 按鈕誤標，B、C 通過。案例 10 完整舊評次仍為符合資格。5–10 均核對抽屜只可關閉，現況一次 GET，選歷史再一次 GET |
| 模型引用空字串、純空白、引用與名稱皆空，或混有完整列 | PortfolioMatchingCandidate.portfolio_ref 是未設最短長度的字串。supportsEligibility 要求去空白後有值。抽屜缺值顯示尚未取得。resultLabel 的 some 只採有依據的列 | 案例 11–14 在 A 缺引用列仍合資格。C 主頁與抽屜該列均為依據不足，單筆時兩處總覽與按鈕同步降級，混合時保留完整列及整體資格 |
| 逐列事實、歷史隔離、未知值、切客、焦點和背景隔離 | 沿用前節 App 掛載及 DEV-3 測試，未改開關、查詢、命令、權限或樣式 | 案例 1–4 及既有模組回歸均通過 |

| 命令（Node 22.23.5） | 版本、退出碼與結果 |
|---|---|
| `node --test tests/modules/matching/ux5-clarification-risk-evidence.test.mjs` | A 退出 1，6 過 8 敗 0 略。C 退出 0，14 過 0 敗 0 略 |
| `node --test --test-name-pattern='stale sources' tests/modules/matching/ux5-clarification-risk-evidence.test.mjs` | B 退出 0，6 過 0 敗 0 略 |
| `node --test tests/modules/matching/*.test.mjs` | C 退出 0，55 過 0 敗 0 略 |
| `apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null`，另以 tsconfig.node.json 執行 | C 兩次皆退出 0 |
| `git diff --check origin/dev...HEAD` | C 退出 0 |

本輪只改前端顯示，以合成 HTTP 回應模擬正式服務的現況與歷史欄位。未重跑 Python、獨審者的 TestClient 探測或實機瀏覽器。無 API、資料庫或 migration 變更。新候選的原生資格核對、Codex 獨審和同版 CI 待管理器收錄。母卡外部驗收範圍不變。

## PR #307 第二輪獨審退修｜切換評次

Codex 退回 `e227bebe1f5bce84cec4a6a7082837e08d184ced`（generation `f2e183936f704f4ea84cdb7475088668`）。共同基底 `836b57f3bcd03ebf3f521e8d222b61e2e1f938ec`，本輪 fetch 的 origin/dev 仍為 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`，新增的對帳 UAT 與本卡無交集。沿用原分支，接回 UX5-MATCH W02 的 UI-08 歷次評估。

退回版 MatchingScreen.tsx:393–396 呼叫 ClarificationDrawer.tsx:67–74 的 historyLabel。切走後第 68 行直接採用摘要狀態。apps/api/src/modules/matching/service.py 的 _view 第 341–344 行及 OpenAPI PortfolioMatchingRun 只提供評次、時間、原狀態與規則版，無逐列依據。此次只改歷次按鈕的文字來源。MatchingScreen 的 load 與 command 成功後均以 historyLabels 建立 ready 畫面的標籤。requestScope 核對人員及客戶端點，runKey 核對摘要四欄。只沿用同範圍且仍在清單內的標籤，不保存其他評次的候選列。選取時 historyLabel 重新以該次完整回應判讀，沿用原 stale 邏輯。

- D `67ee693a53cdcdae8dbc03ebb40877dee318aa0d` 只加反例，產品同退回版。
- E `bec348f1fab404579afa832f6ee0a8356af4c224` 修正按鈕。
- F `5ec4498a6d7aae89894eb41a681a0c3ff9ba1ec8` 加入摘要變動對照。交審版僅再更新本紀錄，完整 SHA 見 handoff。

正式 App mount 沿用合成 HTTP、JSDOM 與既有 dialog 原語。案例 15、16 共用兩筆 eligible 摘要，兩次 GET 類型分別回目前第 4 次、歷史第 1 次，均為 eligible_listings、stale=false，每次只有一列。

| 觸發與驗收 | D 修前 | E／F 修後 |
|---|---|---|
| 15 第 1 次市場純空白，選 1 → 回目前 → 選 1 | 第 1 次依據不足 → 符合資格 → 依據不足 | 三步均依據不足，第 4 次保留符合資格。含初查共 4 GET，零命令 |
| 16 第 4 次模型引用空字串，目前 → 選 1 → 回目前 | 第 4 次同樣在中途誤標 | 三步均依據不足，第 1 次保留符合資格。共 3 GET，零命令 |
| 17 未查看、切客與換人 | 首次只見摘要即誤標符合資格，斷言停止 | 摘要顯示待查看依據，讀取完整列後符合資格，切客與換人後均回到中性提示 |
| 18 同評次規則版改變，另有需釐清、無匹配 | F 新增對照 | F 不沿用舊資格，其他狀態原樣呈現 |
| 逐列事實、歷史快照、未知風險、過期唯讀、空白引用及混合列、開關與焦點隔離 | 前輪案例 1–14 保留 | F 及 DEV-3 抽屜回歸通過，無新增查詢、命令或樣式 |

| 命令（Node 22.23.5） | 結果 |
|---|---|
| `node --test tests/modules/matching/ux5-clarification-risk-evidence.test.mjs` | D 退出 1，14 過 3 敗 0 略。E 退出 0，17 過 0 敗 0 略。F 退出 0，18 過 0 敗 0 略 |
| `node --test tests/modules/matching/*.test.mjs` | F 退出 0，59 過 0 敗 0 略 |
| `apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null`，另以 tsconfig.node.json 執行 | F 兩次皆退出 0 |
| `git diff --check origin/dev...HEAD` | F 退出 0 |

無 API、授權、事件或資料庫變更，無 migration 或回填。本輪未跑 Python、TestClient 探測、桌面或外部驗收。原生資格、Codex 獨審、同版 CI 與合併待候選流程，FOUNDATION、完整 UC-03、桌面證據及政策核定留在母卡。

## PR #307 第三輪退修｜指定最新評次後來源過期

Codex 獨審退回 `a0fbb1c4d7c5a3f71fb91b787e459d9384dabda8`（generation `013b42578a0a4391b67eb0a2e1128bc2`）。共同基底仍為 `836b57f3bcd03ebf3f521e8d222b61e2e1f938ec`，fetch 時 origin/dev 為 `8f285fc20206c17a30b2dbddb85ffe47ddc134f4`，新增提交未碰匹配。G 為只加測試的 `7f3e53afc1323dfe2c770d865e60d1786d11ab23`，H 為修正版 `304e525569decc2dd044b76157516f50ccaaf348`。其後僅補本紀錄，候選 SHA 見 handoff。

[service.py](../../../apps/api/src/modules/matching/service.py) 的 _view 在 run is current 且 stale 時遮蓋頂層判斷。MatchingScreen 已傳 historical。ClarificationDrawer 原先一律以 resultLabel 讀取頂層。現在歷史總覽遇 evaluation_stale 且 stale 時與 historyLabel 共用 originalRunLabel，要求同版唯一摘要、評估時點與規則版一致，合資格仍須同次完整列支持。摘要沒有原總原因，僅顯示原狀態。逐列原因沿用原候選。未使用其他評次或先前回應補值。

正式 App 沿用合成 HTTP 與 JSDOM。初查第 4 次，點「第 4 次」後指定 evaluation_version=4，回傳同次快照並覆蓋 stale、state、reason。核對按鈕及抽屜 dl + h3 + p。

| 案例與觸發 | G → H |
|---|---|
| 19 完整列、20 空 portfolio_ref、21 唯一 excluded/risk_outside_profile | 按鈕正確，總覽均誤顯需釐清與來源更新 → 依序符合資格、依據不足、無匹配。21 保留逐列超出有效風險範圍 |
| 22 僅剩其他評次、23 同次規則版不符 | 22 總覽誤顯過期，23 按鈕誤判合格 → 總覽均依據不足，23 按鈕亦依據不足 |
| 5–10 現況及較舊評次對照、1–18 既有回歸 | 現況保留過期警示，較舊評次保留可取得的原原因或依據不足。歷史唯讀、不可新申辦，19–23 各兩次 GET、零命令。逐列、切客換人、焦點與背景隔離回歸通過 |

| Node 22.23.5 命令 | 結果 |
|---|---|
| `node --test tests/modules/matching/ux5-clarification-risk-evidence.test.mjs` | G 退出 1，18 過 5 敗 0 略。H 退出 0，23 過 0 敗 0 略 |
| `node --test tests/modules/matching/*.test.mjs` | H 退出 0，64 過 0 敗 0 略 |
| `apps/admin/node_modules/.bin/tsc -p apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null`，另換 tsconfig.node.json | 中間版 c2a0e081 的 app 退出 1（TS18048），補明確空值防護後 H 兩者均退出 0 |
| `git diff --check origin/dev...HEAD` | H 退出 0 |

本輪無樣式、API、命令、授權、資料庫或生產設定變更，無 migration。未跑 Python、瀏覽器、桌面或外部驗收。UX5-MATCH W02 接回位置不變，獨審、同版 CI、合併待候選流程。
