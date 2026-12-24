# UX5-AUDIT-DEV-20 S20.3 缺失展延申請與獨立核定畫面

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) W03 的 `UX5-UC-20-C-E02` 與 [S20.3](../../../docs/ux-v5/text/S20_3.txt)。本卡只實作前端畫面與對應 DOM 測試，將 [DEV-19](ux5-finding-extension-http.md) 的三個既有 HTTP 入口接進 `Workbench.tsx` 與 `Plan.tsx`，未修改後端、OpenAPI、權限表、事件或正式 migration。原卡 `UX5-AUDIT`、再發關聯缺失、正式 migration、1440×900 瀏覽器畫面證據與母卡驗收均由原卡保留。

## 基準與版本範圍

- 基準：`66d522ca89edc8b5c0649b8a9c4c34b106a91537`（`origin/dev`，含 DEV-19 PR #465）。
- 初稿：Antigravity2 的 `antigravity2/ux5-audit-dev-20`，提交 `dabc165cf3f9c3d474ee7b0a8759015ad3803c45`。原提交、作者與尾註未改，舊分支保留。
- 交審分支：Claude 的 `claude/ux5-audit-dev-20`，以合併接回初稿並同步 `origin/dev` 至 `0e4a77bb`。接手時原工作樹已被回收。原執行者最後一次收據記載它停在 `dabc165c`，沒有已追蹤的修改。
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
- **責任人申請（`Workbench.tsx` `AssignmentPanel`）：** `mode="request"`，在缺失為 `open` 或 `returned` 且無待核定申請時顯示「送出展延申請」，欄位與 DEV-19 `AuditFindingExtensionRequest` 一致（`reason`、`interim_controls`、`residual_risk`、`requested_due_on`）。此入口不顯示核定操作。
- **獨立核定（`Plan.tsx` `PlanFindingItem`）：** `mode="decide"`，欄位與 DEV-19 `AuditFindingExtensionDecision` 一致（`decision`: `approve` | `reject`、`note`）。顯示條件見[核定資格](#核定資格的判斷)，其他人只見唯讀歷程與無核定權限提示。
- **回執核對：** `api.ts` `matchesReceipt` 的展延分支不落入最後的 `return true`。它核對計畫、缺失、版本、`policy_status`、原期限、逾期值，以及申請的四個欄位或核定的對象、結果、說明、申請雜湊與有效期限。`FindingExtension.tsx` 的 `saved` 再核對原期限等於畫面上的缺失，且核定的申請雜湊等於核定者讀到的那一筆。任一不符都不顯示成功。
- **回應遺失：** 已入帳的命令重讀後，歷程會變成待核定或已核定，表單依一般條件會消失。`FindingExtension.tsx` 的 `lost` 在有未知請求時保留該表單，以原內容重送時沿用原鍵與原版本。改過的內容仍由 `CommandAttempts` 擋下。
- **雙期限與逾期事實（`FindingDeadline.tsx`）：** 無展延紀錄時維持原輸出，不含「展延」或「有效期限」字樣。有展延紀錄且新期限不同時，同時呈現「原改善期限（UTC）」與「展延後有效期限（UTC）」，並保留 `original_overdue`（含已結案缺失的「原期限已逾期」）；退回或僅待核定時呈現「目前有效期限（UTC）…（沿用原期限）」。
- **待核定政策與樣式：** 畫面顯示 `policy_status: TBD`，未寫死展延次數上限、最長天數或更高層級核決數字；未新增硬編色彩或自訂調色盤，沿用既有語意 HTML 與共用樣式。
- **身分與計畫切換隔離：** `Workbench.tsx` 以 `session.key` 隔離不同 `AuditApi`，`Plan.tsx` 以 `${session.key}:${plan.tenant_id}:${plan.id}:${plan.scope_sha256}` 隔離計畫與身分，切換時卸載 `PlanFindingItem`／`AssignmentPanel` 並清空展延草稿與已讀歷程；`FindingExtension` 卸載時 abort 進行中的 GET。

## 核定資格的判斷

現有後端沒有告訴畫面誰能核定展延。`AuditService._view` 不輸出 `decide_audit_finding_extension`，指定複查者讀到的 `allowed_actions` 是空陣列。DEV-19 記載要等 OpenAPI 發布後才補。初稿只認這個動作名稱，因此接上真實後端時，核定表單不會出現。

本版改用現有回應判斷，以下條件須全部成立：

| 條件 | 對應的伺服器規則 |
| --- | --- |
| 計畫為 `fieldwork` 或 `evidence_ready` | `_decide_extension` 的狀態限制 |
| 計畫有底稿，且 `allowed_actions` 沒有 `create_audit_finding` | `_plan_visibility` 只讓主辦與指定複查者讀到計畫。主辦在上述狀態且有底稿時必有此動作，沒有的就是複查者 |
| `reviewer_id` 不等於 `lead_id` | `_reviewer` |
| `reviewer_id` 不等於缺失的 `owner_id` | `_decide_extension` 禁止責任人核定 |
| `reviewer_id` 不等於該申請的 `actor_id` | 申請人不得自核 |

這只決定畫面是否顯示表單，伺服器仍逐次驗證。**若日後 `_view` 改變主辦的動作規則，此判斷須一併更新。** 契約補上動作名稱後，應改讀該欄位。

## 現有後端回應缺欄

未改後端，也未填假資料。

| 端點 | 缺少欄位 | 目前畫面處理 |
| --- | --- | --- |
| `GET /audit/plans/{plan_id}` | `allowed_actions` 沒有 `decide_audit_finding_extension` | 依上節判斷 |
| `GET /audit/plans/{plan_id}/findings/{finding_id}/extensions` | `allowed_actions`、`tenant_id` | 不讀取不存在的欄位，由伺服器裁決 |
| `GET /audit/workspace` 的 `assignments[]` | 計畫狀態、`effective_due_on`、`pending_id` | 先顯示原期限，查詢後才顯示有效期限與歷程。計畫已報告時仍可能看到申請表單，送出後由伺服器以 409 拒絕並顯示原因 |
| `GET /audit/plans/{plan_id}` 的 `findings[]` | `effective_due_on`、`pending_id` | 同上，查詢後才顯示 |

## 接手複查發現的缺陷

舊版結果是把本版的案例檔放到 `dabc165c` 匯出副本執行。

| 缺陷 | 修正 | 案例 |
| --- | --- | --- |
| 指定複查者在真實後端看不到核定表單。初稿的測資自行加入後端沒有的動作名稱，所以測試通過 | `Plan.tsx` `independentReviewer`、`FindingExtension.tsx` `reviewerId`。移除 `FindingExtensions` 上不存在的 `allowed_actions`，測資改為後端實際回傳的空陣列 | 所有核定案例，舊版敗、本版過。`plan detail hides decision controls for…` 六案涵蓋主辦、責任人、申請人、兼主辦、已報告與無底稿 |
| 命令已入帳但回應遺失，重讀後表單消失，無法以原鍵重試，未知提示也無法解除 | `FindingExtension.tsx` `lost` | `owner can replay a stored request…`、`reviewer can replay a stored decision…`，舊版敗、本版過 |
| 回執的原期限改變，或申請後有效期限提前變動，仍可能顯示成功 | `matchesReceipt`、`saved` | `…rejects changed original deadline…`、`…deadline moved before approval…`，舊版敗、本版過 |
| 核定回執對應到內容不同的申請，只要自身一致就會顯示成功 | `saved` 比對核定者讀到的申請雜湊 | `decision receipt for a request with other…` 兩案，舊版敗、本版過 |
| 送出成功後，工作區尚未重讀完時會短暫提示重新查詢，但展延紀錄其實較新 | 只在展延紀錄較舊時提示 | 無專屬案例，由程式核對 |

核定類案例在舊版都因看不到表單而失敗，不能單獨證明各項修正。因此另在匯出副本逐一拿掉本版的單項檢查，結果如下，其餘案例均通過。

| 拿掉的檢查 | 失敗案例 |
| --- | --- |
| 比對核定者讀到的申請雜湊 | `decision receipt for a request with other…` 兩案 |
| 有未知請求時保留表單 | `…can replay a stored…` 兩案 |
| 申請人不得自核 | `…a reviewer who made the request` |
| 責任人不得核定 | `…a reviewer who is the responsible person` |
| 核定回執的原期限 | `decision receipt rejects changed original deadline…` |

## 驗收對照

案例均在 [ux5-finding-extension-ui.test.mjs](ux5-finding-extension-ui.test.mjs)，以 Vite 建置正式元件後在 jsdom 操作表單。只有網路回應是模擬的。

| 驗收項 | 案例 | 未驗與限制 |
| --- | --- | --- |
| 責任人提出展延，內容與 DEV-19 契約一致 | `owner requests extension…`、`owner does not see extension request form…` | 未經實際代理與瀏覽器 |
| 有權者核准或退回，申請人與無權者看不到操作，拒絕時顯示原因且資料不變 | `reviewer approves…`、`reviewer rejects…`、`plan detail hides decision controls…`、`decision server refusal…`、`reloading extension history on 403…`、兩個 412 案 | 核定資格由現有欄位推得，見上節 |
| 核准後顯示兩個期限與歷程，逾期事實保留，退回沿用原期限 | `reviewer approves…`、`closed finding with late-approved…`、`reviewer rejects…` | 1440×900 畫面由 UX5-AUDIT 保留 |
| 重試沿用原鍵與原版本，回執不符不顯示成功 | `…retries after lost…`、`…can replay a stored…`、`…receipt rejects…`、`decision receipt for a request…` | 同上 |
| 切換身分或計畫清除草稿，遲到回應不寫入 | `identity switch…`、`plan switch…`、`late extension GET…` | 同上 |
| 新案例在 `66d522ca` 失敗，既有測試與 build 通過 | 見下表 | 無 |

另以 `TestClient` 走正式路由，取得主辦、複查者與責任人的真實回應及兩份回執，再餵給同一套畫面。3 案全過：責任人送出申請、複查者核准、主辦只能檢視。這是一次性核對，腳本未提交，只作 `allowed_actions` 與回執格式的佐證。

`ux5-finding-deadline.test.mjs` 只調整一案：不得出現展延文字的斷言改為只看期限列，因為面板現在有查詢按鈕。無展延紀錄時期限列仍不得出現「展延」或「有效期限」。

## 命令與結果

Node 22.23.5。前端測試的受測版本為 `fe150785`，其後只補本頁。admin build 與後端 pytest 在 `8606ddab` 執行，兩版之間只改了一個前端測試檔。候選 SHA、PR 與同版 CI 記於 handoff。

| 命令 | 版本 | 過／敗／略 | 退出碼 |
| --- | --- | --- | --- |
| `node --test tests/modules/audit/ux5-finding-extension-ui.test.mjs` | `66d522ca` 產品 | 0／60／0，缺少展延畫面 | 1 |
| 同上 | `dabc165c` 產品 | 29／31／0 | 1 |
| 同上 | 本版 | **60／0／0** | 0 |
| `node --test tests/modules/audit/ux5-finding-deadline.test.mjs` | 本版 | **38／0／0** | 0 |
| `node --test --test-concurrency=2 tests/modules/audit/*.test.mjs` | 本版 | **249／0／0** | 0 |
| `npm run build --prefix apps/admin` | 本版 | 通過，有既有的 500 kB 警告 | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/audit qa/test_ux_v4_audit.py` | 本版 | **291／0／5** | 0 |
| `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py` | 本版 | 通過 | 各 0 |

後端 5 項略過都是需要授權 hosted runner 的 PostgreSQL 案，包含 `test_postgres_http_extension`，須由同版 CI 實跑。

後端測試共啟動三次。第一次撞到 580 秒上限。第二次中途出現 18 個失敗後，執行程序隨工作階段中斷，沒有留下錯誤內容，**原因未能確認**。當時主機連簡單指令也逾時。第三次完整跑完，沒有失敗，即上表的結果。

未啟動伺服器、瀏覽器或 Docker。

## 接回與回退

合併後回報 UX5-AUDIT 的 `UX5-UC-20-C-E02`。展延次數與天數上限、核決層級維持 **TBD**。再發關聯缺失、正式 migration、1440×900 畫面證據與母卡驗收不在本卡。回退只需還原 5 個前端檔與測試，已提交的展延歷程仍由伺服器保存。
