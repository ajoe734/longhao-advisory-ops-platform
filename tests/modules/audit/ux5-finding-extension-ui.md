# UX5-AUDIT-DEV-20 S20.3 缺失展延申請與獨立核定畫面

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) W03 的 `UX5-UC-20-C-E02` 與 [S20.3](../../../docs/ux-v5/text/S20_3.txt)。本卡只實作前端畫面與對應 DOM 測試，將 [DEV-19](ux5-finding-extension-http.md) 的三個既有 HTTP 入口接進 `Workbench.tsx` 與 `Plan.tsx`，未修改後端、OpenAPI、權限表、事件或正式 migration。原卡 `UX5-AUDIT`、再發關聯缺失、正式 migration、1440×900 瀏覽器畫面證據與母卡驗收均由原卡保留。

## 基準與版本範圍

- 基準：`66d522ca89edc8b5c0649b8a9c4c34b106a91537`（`origin/dev`，含 DEV-19 PR #465）。
- 分支：`antigravity2/ux5-audit-dev-20`。
- 異動檔案（全部位於 `write_scopes`）：
  - `apps/admin/src/features/audit/api.ts`
  - `apps/admin/src/features/audit/FindingDeadline.tsx`
  - `apps/admin/src/features/audit/FindingExtension.tsx`
  - `apps/admin/src/features/audit/Plan.tsx`
  - `apps/admin/src/features/audit/Workbench.tsx`
  - `tests/modules/audit/ux5-finding-deadline.test.mjs`
  - `tests/modules/audit/ux5-finding-extension-ui.test.mjs`
  - `tests/modules/audit/ux5-finding-extension-ui.md`

## 實作與契約對齊

- **沿用既有送出路徑：** `FindingExtension.tsx` 共用 `forms.tsx` 的 `Action`、`UnknownCommands`、`Choice`、`Input`、`Note` 與 `field`，經由 `AuditApi.post`、`CommandAttempts`、`Idempotency-Key` 與 `If-Match` 送出，不另建送出路徑。
- **按需讀取避免影響既有流程：** `GET /api/v1/audit/plans/{plan_id}/findings/{finding_id}/extensions` 只在使用者按下「查詢展延紀錄」／「重新查詢展延」後觸發（與 `SampleEvidence` 相同），不自動在展開 `<details>` 時發送額外 GET。讀取回應先核對 `plan_id`、`finding_id`、`due_on`、`version`、`effective_due_on`、`original_overdue`、`effective_overdue`、`pending_id`、`extensions` 與 `policy_status === "TBD"`，不符或重讀遭拒（403/404）即清除畫面資料。
- **責任人申請（`Workbench.tsx` `AssignmentPanel`）：** `mode="request"`，僅在 `extension.state` 為 `open` 或 `returned`、無待核定申請（`!pending_id`）且未遭可選 `allowed_actions` 排除時顯示「送出展延申請」，欄位與 DEV-19 `AuditFindingExtensionRequest` 一致（`reason`、`interim_controls`、`residual_risk`、`requested_due_on`）。此入口絕不顯示核定操作。
- **獨立核定（`Plan.tsx` `PlanFindingItem`）：** `mode="decide"`，僅在有待核定申請、缺失非 `closed`，且 `plan.allowed_actions` 或可選 `extension.allowed_actions` 明確包含 `decide_audit_finding_extension` 時顯示「送出展延核定」，欄位與 DEV-19 `AuditFindingExtensionDecision` 一致（`decision`: `approve` | `reject`、`note`）。未授權者僅見唯讀歷程與無核定權限提示。
- **嚴格回執核對（`api.ts` `matchesReceipt`）：** 新增 `segment === "findings" && action === "extensions"` 分支，不落入最後的 `return true`。核對 `extension` 包裝、`plan_id`、`finding_id`、`version === expected`、`policy_status === "TBD"`、兩個逾期布林值，以及申請回執的四個請求欄位／`pending_id`／`sha256`、核定回執的 `extension_id`／`pending_id === null`／`decision`／`note`／`request_sha256 === entry.sha256` 與有效期限不變式（核准時 `effective_due_on === requested_due_on`，退回時 `effective_due_on === decision.effective_due_on`）。
- **雙期限與逾期事實（`FindingDeadline.tsx`）：** 無展延紀錄時維持原輸出，不含「展延」或「有效期限」字樣。有展延紀錄且新期限不同時，同時呈現「原改善期限（UTC）」與「展延後有效期限（UTC）」，並保留 `original_overdue`（含已結案缺失的「原期限已逾期」）；退回或僅待核定時呈現「目前有效期限（UTC）…（沿用原期限）」。
- **待核定政策與樣式：** 畫面顯示 `policy_status: TBD`，未寫死展延次數上限、最長天數或更高層級核決數字；未新增硬編色彩或自訂調色盤，沿用既有語意 HTML 與共用樣式。
- **身分與計畫切換隔離：** `Workbench.tsx` 以 `session.key` 隔離不同 `AuditApi`，`Plan.tsx` 以 `${session.key}:${plan.tenant_id}:${plan.id}:${plan.scope_sha256}` 隔離計畫與身分，切換時卸載 `PlanFindingItem`／`AssignmentPanel` 並清空展延草稿與已讀歷程；`FindingExtension` 卸載時 abort 進行中的 GET。

## 現有 `66d522ca` 後端回應缺欄（未改後端、未填假資料）

| 端點 | 缺少欄位 | 目前畫面處理 |
| --- | --- | --- |
| `GET /audit/plans/{plan_id}`（`AuditPlanDetail`） | `allowed_actions` 尚未輸出 `"decide_audit_finding_extension"`（DEV-19 已延後至 OpenAPI 契約更新） | Fail-closed：只有 `plan.allowed_actions` 或 `extension.allowed_actions` 明確包含 `"decide_audit_finding_extension"` 時才顯示核定表單；不依角色或缺少主辦動作自行推測 |
| `GET /audit/plans/{plan_id}/findings/{finding_id}/extensions` | 未含 `allowed_actions`、`tenant_id` | 讀取時不偽造權限陣列，申請端沿用入口責任人範圍並由伺服器最終裁決；核定端採 fail-closed |
| `GET /audit/workspace`（`assignments[]`）與 `GET /audit/plans/{plan_id}`（`findings[]`） | 移除 `extensions`，未帶 `effective_due_on`、`pending_id`（`assignments[]` 亦未帶 `plan_state`） | 首次讀取僅顯示原期限，使用者按「查詢展延紀錄」後才載入並顯示有效期限、待核定與完整歷程；`extension.version !== version` 時提示重查 |

## 驗收與證據對照（§0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現（`66d522ca`）→ 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 責任人在「我的缺失改善」按需查詢並送出展延（`open`／`returned`），`submitted`／`closed` 不顯示申請表單，政策顯示 `TBD` | `Workbench.tsx` `AssignmentPanel`、`FindingExtension.tsx`（`mode="request"`）、`api.ts` | `66d522ca`：50/50 失敗（缺少「查詢展延紀錄」按鈕）→ 候選版通過 | `node --test tests/modules/audit/ux5-finding-extension-ui.test.mjs`：紅燈 0 過/50 敗/0 略（exit 1）→ 綠燈 50 過/0 敗/0 略（exit 0）；Node v22.23.5 | 後端 OpenAPI 尚未登錄展延 schema，實機代理與瀏覽器未驗 |
| 有權核定者在計畫頁核准或退回；主辦／無權／申請人看不到核定操作；伺服器拒絕顯示中文原因與 `correlation_id` 且不改畫面；重讀 403 清除舊資料 | `Plan.tsx` `PlanFindingItem`、`FindingExtension.tsx`（`mode="decide"`）、`api.ts` `problems` | `66d522ca`：失敗 → 候選版通過（涵蓋 403/404/409/422/412 與重讀 403） | 同上 DOM 測試全過（exit 0） | `66d522ca` 尚未在 `allowed_actions` 輸出 `decide_audit_finding_extension`，實機顯示核定表單待契約維護者補欄 |
| 核准後同時顯示原期限、新期限與完整歷程，保留已發生逾期事實（含已結案）；退回後沿用原期限並可再申請 | `FindingDeadline.tsx`、`FindingExtension.tsx` `ExtensionHistory` | `66d522ca`：失敗 → 候選版通過 | 同上 + `ux5-finding-deadline.test.mjs` 38 過/0 敗/0 略（exit 0） | `1440×900` 視覺排版與實機瀏覽器由 `UX5-AUDIT` 保留 |
| 回應遺失（transport / invalid JSON）後重試沿用同一 `Idempotency-Key` 與原 `If-Match` 版本；修改內容被擋下；`matchesReceipt` 拒絕 21 種不符回執與錯配 GET | `api.ts` `matchesReceipt`、`CommandAttempts.ts`、`FindingExtension.tsx` | `66d522ca`：失敗 → 候選版通過 | 同上 DOM 測試（含 `Idempotency-Replayed: true` 保留新版 v13 紀錄）全過（exit 0） | DOM 測試以可控 `fetch` 模擬網路邊界，不含真實 TLS/代理 |
| 切換身分或計畫清除草稿與已讀歷程；遲到 GET/POST（成功與失敗）不寫入目前畫面 | `Workbench.tsx` `session.key`、`Plan.tsx` `section key`、`FindingExtension.tsx` `AbortController` | `66d522ca`：失敗 → 候選版通過 | 同上 DOM 測試全過（exit 0） | 同上 |
| 既有 audit 前端測試、deadline 調整案例與 admin build 通過且目標案例零略過 | `tests/modules/audit/ux5-finding-deadline.test.mjs` 第 121–128 行（僅將「無展延紀錄不得出現展延文字」收斂至期限列） | `ux5-finding-deadline.test.mjs` 調整後 38/38 過，無展延紀錄斷言仍成立 | `node --test tests/modules/audit/*.test.mjs`：239 過/0 敗/0 略（exit 0）；`npm run build --prefix apps/admin`：exit 0（TypeScript + Vite v8.3.8） | 既有 `dist/` 產出含超過 500 kB chunk 警告（非本次錯誤） |
| 後端 DEV-19 HTTP 契約未被更動 | 未改 `apps/api/**` | 基準與候選後端檔相同 | `PYTHONPATH=.:apps/api/src /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/pytest -q -rs -p no:cacheprovider tests/modules/audit/test_ux5_finding_extension_http.py qa/test_ux_v4_audit.py`：20 過/0 敗/1 略（exit 0，2 則既有 deprecation warning） | 1 略過為 `test_postgres_http_extension`（需授權 hosted runner PostgreSQL） |

## 實跑命令彙整

- 紅燈重現（基準 `66d522ca`）：`node --test tests/modules/audit/ux5-finding-extension-ui.test.mjs` → `50 tests, 0 pass, 50 fail, 0 skip`（exit 1）
- 目標 UI 測試：`node --test tests/modules/audit/ux5-finding-extension-ui.test.mjs` → `50 tests, 50 pass, 0 fail, 0 skip`（exit 0）
- 期限測試：`node --test tests/modules/audit/ux5-finding-deadline.test.mjs` → `38 tests, 38 pass, 0 fail, 0 skip`（exit 0）
- 全部稽核前端測試：`node --test tests/modules/audit/*.test.mjs` → `239 tests, 239 pass, 0 fail, 0 skip`（exit 0）
- Admin 建置：`npm run build --prefix apps/admin` → exit 0
- 後端契約回歸：`PYTHONPATH=.:apps/api/src /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/pytest -q -rs -p no:cacheprovider tests/modules/audit/test_ux5_finding_extension_http.py qa/test_ux_v4_audit.py` → `20 passed, 1 skipped`（exit 0）
- 環境限制：依 VM 規範未啟動 dev server、Playwright、瀏覽器或 Docker Compose。
