# UC-20-C 缺失改善展延契約提案

接回 [UX5-AUDIT W03、UX5-UC-20-C-E02](../../../../project/ux-v5-workpackets/UX5-AUDIT.md) 與 [S20.3](../../../../docs/ux-v5/text/S20_3.txt)。命令與儲存已實作於 [finding_extension.py](../../../../apps/api/src/modules/audit/finding_extension.py)、[AuditService](../../../../apps/api/src/modules/audit/service.py)、[PostgresRepository](../../../../apps/api/src/modules/audit/postgres_repository.py)。HTTP 路由、OpenAPI、事件、權限表、正式 migration 與畫面均未修改，本頁列出待 steward 納入的內容。測試證據見 [ux5-finding-extension.md](../../../../tests/modules/audit/ux5-finding-extension.md)。

## 待核定政策

| 項目 | 狀態 | 目前行為 |
| --- | --- | --- |
| 展延次數上限 | **TBD** | 不設限，也不顯示任何上限數字 |
| 單次與累計最長天數 | **TBD** | 不設限，只要求晚於目前有效期限且不早於當日 |
| 更高層級核決（依嚴重度、次數或天數） | **TBD** | 只有計畫指定的獨立複查者可核定，未推定其他核決人 |
| 逾期的日界與時區 | **TBD** | 沿用既有缺失期限的 UTC 日期，到期日當天仍算期限內 |

讀取投影固定帶 `policy_status: "TBD"`。政策核定前，正式環境不得把核定結果當成符合公司展延政策的證明。

## 命令

兩個命令走既有命令匯流排，aggregate 為 `audit_plan`，沿用預期版本、冪等鍵與稽核紀錄。未知欄位一律回 422 `AUDIT_INVALID_REQUEST`。文字欄位去除空白後不可為空，上限 2000 字。日期只收 `YYYY-MM-DD`。

| 命令 | 執行者 | 欄位 |
| --- | --- | --- |
| `m14.request_audit_finding_extension` | 該缺失的責任人（`control_remediation_owner`） | `finding_id`、`reason` 理由、`interim_controls` 暫時控制、`residual_risk` 殘餘風險、`requested_due_on` 新期限 |
| `m14.decide_audit_finding_extension` | 計畫的 `reviewer_id`（`internal_auditor`），且不得為責任人或主查 | `finding_id`、`extension_id`、`decision`（`approve` 或 `reject`）、`note` 核定說明 |

| 拒絕情境 | 回應 |
| --- | --- |
| 非責任人申請、缺失不存在 | 404 `AUDIT_FINDING_NOT_FOUND`，缺少角色時 403 `AUTHORIZATION_DENIED` |
| 主查核定 | 403 `AUDIT_INDEPENDENT_REVIEW_REQUIRED` |
| 責任人核定 | 缺少角色時 403 `AUTHORIZATION_DENIED`，兼具內稽角色但非計畫人員時 404，若同時是複查者則 403 |
| 其他租戶 | 404 `AUDIT_PLAN_NOT_FOUND`。帶非零預期版本時為 412，與不存在的計畫相同 |
| 計畫不在查核或證據就緒階段、缺失非待改善或已退回 | 409 `AUDIT_FINDING_STATE_CONFLICT` |
| 同一缺失已有待核定申請 | 409 `AUDIT_EXTENSION_PENDING` |
| 新期限早於或等於目前有效期限，或早於當日 | 422 `AUDIT_EXTENSION_DUE_DATE_INVALID` |
| 申請不屬於該缺失／已有決定 | 404 `AUDIT_EXTENSION_NOT_FOUND`／409 `AUDIT_EXTENSION_DECIDED` |
| 同鍵異內容／版本過期 | 409 `IDEMPOTENCY_PAYLOAD_CONFLICT`／412 `STALE_AGGREGATE_VERSION` |

- 「不早於當日」沿用建立缺失時的既有規則，核准時會再檢查一次。等待期間新期限已過的申請只能駁回，再由責任人重提。
- 申請後責任人仍可提交改善，複查者仍可退回或結案。改善待複查時可以核定先前的申請。缺失結案後，未決定的申請留在歷程中，不能再核定，也不影響有效期限。

## 保存內容與逾期事實

展延存於缺失的私有欄位 `extensions`，第一次申請時才建立，舊計畫不需補資料。原 `due_on` 不寫入新值，有效期限取最後一筆核准的 `requested_due_on`，沒有核准時等於 `due_on`。

| 欄位 | 內容 |
| --- | --- |
| 申請 | `id`、`actor_id`、`at`、四個申請欄位、`sha256`、`decision`（待核定為 null） |
| 決定 | `decision`、`note`、`actor_id`、`at`、`request_sha256` |
| 兩者共有的當時事實 | `due_on`、`effective_due_on`、`original_overdue`、`effective_overdue`。決定記錄的是套用該決定之前的期限 |

`AuditService.read_finding_extensions` 供責任人、主查與複查者讀取，回傳計畫版本、缺失狀態、上述四個期限欄位的現況、`pending_id`、`extensions` 與 `policy_status`。未結案以讀取當日計算逾期，已結案以複查通過日計算。因此核准展延後 `effective_overdue` 可為 false，但原期限已過時 `original_overdue` 仍為 true，指標不得把它計為按期。

報告的 `report_sha256` 涵蓋完整缺失，包含展延歷程。已出具的報告不可再申請，摘要不變。現行 HTTP 不公開展延，所以外部無法只靠 `AuditPlanDetail` 重算含展延計畫的摘要，納入契約後才可以。

## PostgreSQL

[0007](../../../migrations/0007_audit.sql) 的 `internal_audit.record.kind` 只允許七種既有類別。展延不冒用 `review` 或 `finding`，因此不新增 record 列。每次命令在同一交易推進 `plan.version`，並寫入該版完整狀態的 `core.object_asset` 引用、`core.audit_event`、`core.outbox` 與 `core.idempotency_record`。版本物件引用拒絕更新與刪除，讀取時核對長度與摘要。交易失敗時，以上各列都不留下，未被引用的封存物件依[儲存契約](runtime-storage-contract.md)處理。

限制：目前無法直接以 SQL 按 record 列查詢展延。migration steward 若需要，請在後續編號檔增加 `extension_request`（parent 為缺失）與 `extension_decision`（parent 為申請）兩種 kind，並同步字典與驗證器。既有展延須由版本快照回填，不得推算。

## 待納入的共用契約

| 接回點 | 內容 |
| --- | --- |
| HTTP 申請 | `POST /audit/plans/{plan_id}/findings/{finding_id}/extensions`，201，須 `Idempotency-Key` 與 `If-Match` |
| HTTP 決定 | `POST /audit/plans/{plan_id}/findings/{finding_id}/extensions/{extension_id}/decision`，200，標頭相同 |
| HTTP 讀取 | `GET /audit/plans/{plan_id}/findings/{finding_id}/extensions`，200，回傳 `read_finding_extensions` 投影 |
| OpenAPI | 新增申請、決定、展延紀錄與投影 schema，兩個命令回傳 `{"extension": 投影}`。ETag 取投影的 `version`。`http.py` 的 `response` 目前只認 `finding` 與 `version`，須一併調整 |
| 權限 | 申請與既有改善提交相同，限責任人並先執行 `check_access(owner=True)`。決定與既有複查相同，限指定複查者。沒有新角色 |
| 事件 | `audit.plan_changed.v1` 的 `action` 沒有展延值。目前以 `finding` 加缺失 ID 表示該缺失有變動，精確動作在稽核紀錄的命令名稱及 `extension_request`、`extension_decision`。目前無消費者。事件 steward 加入這兩個值後，再改 `AuditService._extended` |
| `allowed_actions` | 路由發布後才加入兩個 operation_id |

在上述契約納入前，`AuditPlanDetail`、`AuditFindingReceipt`、`AuditWorkspace` 都會移除 `extensions`，格式與內容維持原樣。

## 畫面接回點

- 責任人：[Workbench.tsx](../../../../apps/admin/src/features/audit/Workbench.tsx) 的指派區，在待改善與已退回時提供申請表單，顯示原期限、目前有效期限、待核定狀態與駁回說明。
- 複查者：[Plan.tsx](../../../../apps/admin/src/features/audit/Plan.tsx) 的缺失區，顯示理由、暫時控制、殘餘風險及完整歷程，再核准或駁回。
- [FindingDeadline.tsx](../../../../apps/admin/src/features/audit/FindingDeadline.tsx) 目前只有原改善期限。加入有效期限時必須同時保留原期限與逾期標示。
- 送出結果不明時沿用既有 CommandAttempts，以原鍵、原本文與原版本重試。

## 再發缺失的銜接條件

結案後再發另立關聯缺失屬下一個交付，本卡未實作。該交付須引用已結案缺失的 ID、結案複查與展延歷程，不得重開或改寫原缺失，也不得把原展延後的期限帶入新缺失。原計畫已出具報告時，新缺失須建在新的計畫中，跨計畫關聯欄位與授權待定。

回退時停用兩個命令即可，已提交的版本快照須保留。舊版程式會把 `extensions` 帶進 `AuditPlanDetail`，已有展延資料時不得直接回退到舊版服務。
