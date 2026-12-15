# UX5-COMPLIANCE-DEV-2｜S18.2 撤回指定素材版本的使用影響

接回 **UX5-COMPLIANCE** 的 UC-18-B 第 2、3 步（W02、W03）。在 `#/compliance` → 廣告與活動素材 → 選取素材 → 撤回核准版，法遵主管可在提交前核對此次影響，提交後仍可查歷史。母卡與既有候選不變。外部撤下、逐通路核驗及完整 UC-18 另驗。

## 基準與定位

- 分支 `codex/ux5-compliance-dev-2` 由 `origin/dev` 的 `ff4ebf14543d1a4a47b88b1948778c2066dab16b` 建立。核對 #142 合併提交 `1b83e503bc39a4fc10c958fd936747ad94381d8d` 的七檔，至分支點無差異。沿用 Materials、Policies、api、forms 與原命令恢復 [Node](ux5-command-recovery.test.mjs)、[HTTP](test_ux5_command_recovery.py) 及[紀錄](ux5-command-recovery.md)。
- 本輪為首次派工，無前輪退修。只改 [Materials.tsx](../../../apps/admin/src/features/compliance/Materials.tsx)，新增 [Node 專項](ux5-withdrawal-impact.test.mjs)、[HTTP 專項](test_ux5_withdrawal_impact.py) 和本文。產品及測試提交為 `a5b9387ff8f660393e1c0784b2f28991977835e0`。含本文的完整候選以同代 handoff 的 `CANDIDATE_SHA` 和 PR head 為準。
- 入口由 `App.tsx` 按身分重掛，`screens/compliance.tsx` 提供登入者綁定的 fetcher。沿用 `Materials → Selected → MaterialDetail.decision(effective, true) → ActionForm`。有效版依 `effective_revision` 取得，操作須有 `withdraw_compliance_material`。只有理由和證據可填。影響清單唯讀，證據沿用 `Asset` 展示識別碼及完整 SHA-256。
- `api/openapi.yaml` 的 `ComplianceMaterialUse` 隨指定素材明細回傳，無獨立素材 ID。由 `forms.tsx` 的 `validRecord` 核對讀取路徑與素材 ID，查原核對租戶與建立者，`withdrawalScope` 再比版次及完整摘要。成本以整數新臺幣分加總，沿用 `money` 格式。跨版本的 `metrics_by_source` 留在全部版本歷史。
- 沿用 `POST /api/v1/compliance/materials/{material_id}/decisions`，以 `If-Match`、`Idempotency-Key` 和原有 `ComplianceMaterialDecision` 送出 `withdraw`。後端 `apps/api/src/modules/compliance/http.py` 和 `service.py` 的 `material_view`、`_target`、`_decide`、`_use` 依租戶、角色、獨立覆核及當前核准版把關。無新增命令、通路狀態、期限、API、事件、資料庫或 migration。程式回退可沿分支流程還原 UI，已記錄的決定及使用不變。

## 逐項驗證

| 驗收及觸發情境 | 依據與修正 | 可重跑結果 | 界線 |
|---|---|---|---|
| 提交前缺少目標使用清單 | `WithdrawalImpact` 在既有撤回欄位前呈現目標、位置、時間、通路、來源與成本。`UseEvidence` 共用使用回執、使用及核准附件。 | Node 1「withdraw the effective revision」在 v3 草稿下核對 v2 網站兩筆 NT$12.34、NT$5.67，合計 NT$18.01。提交前零上傳，提交一次附件、一次決定，核對原身分、URL、鍵、版本 10 和完整本文。 | 合成附件，無外部發布。 |
| 其他素材、版次或摘要混入 | `sameRevision` 比較兩欄，`Selected` 按素材重掛。 | Node 1、2 切換同摘要素材，另以同版末碼不同及同摘要異版檢查。只有相符使用進入表單，其他紀錄留在各自歷史。 | 不相符摘要為刻意注入的 HTTP 替身資料。 |
| 撤回後阻擋使用、保留成本及重播 | HTTP `test_withdraw_only_effective_revision_preserve_exposure_and_replay_once` 走正式路由及 `longhao_platform` 的命令匯流排和 store。 | 前版 9,100 分加當版 1,801 分，同來源歷史 10,901 分。v1、v3 和原使用、核准證據及成本保持不變。新使用 409，另一份同摘要素材仍可使用。首次撤回 audit、outbox 各 +1，核對目標與關聯 ID。同鍵重播回原結果，兩組完整紀錄均不變。 | FastAPI TestClient、記憶體 store 及合成 provider，未驗 PostgreSQL。 |
| 內部核准與外部撤下 | `materialState`、`externalNotice` 及既有決定核對條件。 | Node 1、4 核對「內部核准已撤回」及對應版次「外部通路撤下狀態未知」。撤回紀錄與有效狀態矛盾時維持待查。 | 契約無外部撤下回執，使用或核准附件都不能證明外部撤下。 |
| 讀取失敗、零使用、結果未知 | 沿用 `useCommands` 和 `StatePanel`，僅成功取得明細才比對清單。 | Node 3、4 驗 503、缺少使用陣列、只有舊版使用、提交後 503、查原失敗及復原。未知時保留原鍵，無重送。HTTP `test_unused_approval_requires_authorized_supervisor_and_scoped_read` 驗零使用撤回。 | 待查沿用同身分 App 工作階段，查原依決定與證據匹配。 |
| 412、撤權及身分切換 | `describeWithdrawal` 比較當時與當前有效版，沿用 `reapply` 的版本與動作檢查。 | Node 5–8 驗 412 後 2 筆變 3 筆、人工比較後只套回理由、新鍵送新版。換有效版或撤權無法套回，403 清空原件，切換身分忽略遲到讀取。HTTP 驗舊版 412、非有效版與錯摘要 409、越權 403、跨租戶 404。 | 合成角色，正式權限另驗。 |
| 正式入口回歸、獨審與 CI | 下表為本機檢查。指定 Claude 唯讀獨審完整候選。 | 同 SHA 的審查、CI 結果、實際 checkout 及 merge SHA 依候選流程和 GitHub bus 回填。 | 未將本機回歸列為 CI、合併或母卡驗收。 |

## 重現與實跑

Node 22.23.5、Python 3.12.3。由 worktree 根目錄執行。既有 admin 依賴連結缺 jsdom，使用 `npm install --prefix . --no-save --ignore-scripts --no-audit --no-fund --package-lock=false --offline jsdom@26.1.0` 在隔離工作樹補齊，退出 0，未動共用依賴或鎖檔。

舊版重現提交 `14e82c8da77f71ea22298cc8e55bd47c61b111bb` 僅新增兩個 Node 案例。基準建置後執行 `node --test tests/modules/compliance/ux5-withdrawal-impact.test.mjs`，退出 1，0 通過、2 失敗、0 跳過。切換素材後表單未列位置，第二例實際表單文字為「撤回原因合成覆核證據撤回核准版」。`e66189e0911ff0ffe9c759909f8e7f5135012bbb` 重建後兩例皆通過，退出 0。原有 HTTP 行為作正反回歸，未更動伺服器。

| 指令 | 實跑結果 |
|---|---|
| `npm run build --prefix apps/admin` | 退出 0。TypeScript 與 Vite 建置 207 模組，主 JS 超過 500 kB 的既有警告。 |
| `node --test tests/modules/compliance/ux5-withdrawal-impact.test.mjs` | 退出 0，8 通過、0 失敗、0 跳過。 |
| `node --test tests/modules/compliance/*.test.mjs` | 退出 0，23 通過（含上述 8 與前作 15）、0 失敗、0 跳過。 |
| `node --test apps/admin/tests/foundation.test.mjs` | 退出 0，97 通過、0 失敗、0 跳過。 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance/test_ux5_withdrawal_impact.py` | 退出 0，2 通過、0 失敗、0 跳過。 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance/` | 退出 0，4 通過（含上述 2 與前作 2）、0 失敗、0 跳過。 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v4_compliance.py` | 退出 0，13 通過、0 失敗、0 跳過。 |
| `git diff --check ff4ebf14543d1a4a47b88b1948778c2066dab16b..HEAD` | 退出 0。 |

pytest 各次均出現既有 Starlette TestClient 與 httpx 棄用警告。整組本機輸出暫存於 `.artifacts/ux5-withdrawal-impact/<執行 SHA>/`，依序為 `build.log`、`node.log`、`foundation.log`、`module.log`、`qa.log`。建置主檔 `index-LgyrXnVD.js` 的 SHA-256 為 `ea200c0f17c5945024e24daa2cd3436719cb27e4b03f11b66d554f80dddadb16`。

Node 由 `apps/admin/dist/index.html` 載入 App，以 jsdom 操作原生欄位及按鈕，僅替換 HTTP 邊界。依 VM 限制未啟動伺服器、瀏覽器或 Compose，未取得實機版面截圖。母卡保留真實權限、通路收據、申報、公司核定設定、瀏覽器和完整 UC-18 驗收。本輪未外發或撤下任何真實素材。
