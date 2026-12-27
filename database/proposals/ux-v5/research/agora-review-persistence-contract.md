# M06 研究覆核狀態持久化契約

本提案由 UX5-RESEARCH-DEV-12 交付，接回 [UX5-RESEARCH](../../../../project/ux-v5-workpackets/UX5-RESEARCH.md) 的 W02 與 W06（退修、原請求回執）。[SQL](agora-review-persistence.sql) 是提案，尚未套用也未編號。OpenAPI、事件、`service.py`、`http.py`、`plugin.py` 與正式 migration 均未修改。驗證結果見 [ux5-postgres-recovery.md](../../../../tests/modules/agora_review/ux5-postgres-recovery.md)。

## 建構與套用

```python
PostgresAgoraReviewRepository(dsn, tenant_id, receipt_retention=timedelta(...))
```

- 套用順序：全部正式 [migrations](../../../migrations/) → [M06/001](../../M06/001_agora_review.sql) → 本提案。各只能套用一次，缺任一欄位時建構即拒絕。
- 一個實例只綁定一個租戶。`AgoraReviewService`、`M06EventConsumer`、`AgoraDraftAutomationService`、`OutboxPublisher` 與 `ServantDispatchPublisher` 都沿用原介面。
- DSN、租戶與保留期間由受信啟動端提供，不可取自 HTTP 請求。保留期間必填，測試用的七天不是營運政策。
- 登入帳號須可切換至 `longhao_m06`，且不得為 superuser、具 BYPASSRLS、可建庫或建角色、擁有資料表或資料庫。每次連線都重驗角色、表權限與強制 RLS。

## UX5-RESEARCH 新增的命令

`record_research_step`（退回、回覆、確認解決、接手、不採用）與 `continue_on_replacement`（接續新版來源的案件）沿用既有 `review.case_file` 可變欄位與命令回執，沒有新增資料表或欄位。問題內容與理由存於不可變證據資產，本模組只留資產編號與稽核。一個案件固定對應一個候選，所以新版來源使用另一個案件並互相連結，不改寫原案。

## StoreState 對照

「001」指 M06/001，「本案」指本提案新增。未列出的欄位與資料表欄位同名。

| StoreState | 儲存位置 | 規則 |
| --- | --- | --- |
| `cases` | `review.case_file` | `assignee_id` 存 `analyst_id`。本案補 `artifact_ref`、`content_sha256`、`current_report_version_id`。 |
| `candidates` | 本案 `review.candidate_projection` | M05 事件的最小投影，候選本體仍以 `research.candidate` 為準。 |
| `conversations` | `review.conversation` | 本案補 `kind`、`status`、`allowed_evidence_refs`、`purpose`。 |
| `revisions` | `review.revision_request` | 本案補退修說明全文、結果、嘗試次數與租約。`instruction_asset_id` 與 `base_revision_no` 改為可空，服務沒有這兩個值，不以假值填入。 |
| `revision_results` | `review.revision_result` | 只增不改。完整引用存本案 `artifact_external_ref`，原 `artifact_ref` 保留其 `external_id`。 |
| `automation_runs`、`automation_reviews` | 本案 `review.draft_run`、`review.draft_review` | 只增不改，草稿固定為 `untrusted_draft`。 |
| `inbox` | 本案 `review.event_receipt` | `core.inbox` 必填 schema 版本與 aggregate 類型、版本，現行 `InboxReceipt` 沒有，不代填。 |
| `outbox` | 既有 `core.outbox` | 只載入 `producer='M06'`。`next_attempt_at` 存 `available_at`。 |
| `idempotency` | 既有 `core.idempotency_record` 加本案 `review.command_response` | 共用表各模組可讀，只放資源 ID 與版本。原回應與原 ETag 版本留在 M06。 |
| `webhook_nonces` | 本案 `review.webhook_nonce` | M06 唯一可刪除的表，見下節。 |
| `audit_events` | 既有 `core.audit_event` | M06 只有 INSERT 權限，本案不放寬。讀回時清單為空，只收集當次交易的新事件。 |

- **時間**：`core.touch_version()` 會把 `updated_at` 改為資料庫時鐘，服務自己的時間另存 `service_updated_at`，重啟後才能讀回同一個值。
- **對話版本**：沿用既有對話時，服務只更新 `last_synced_at`，不增加版本。本案讓這種更新不觸發 `touch_version`，否則重啟後的版本會與已回傳的 ETag 不同。
- **不可變欄位**：候選、內容摘要、退修說明、基底版本與對話範圍由 trigger 保護，寫入後不可改。

## 交易語意

- **寫入**：使用 READ COMMITTED，先取得租戶級 advisory lock 再載入。業務列、收據、稽核與 outbox 在同一交易提交。同租戶寫入依序執行，因此 outbox 序號不會重複。
- **提交前核對**：狀態有變動時，在同一交易重讀並與 callback 結果逐欄比較。刪列、跳版、改寫證據或未對應的欄位都會回滾。
- **讀取**：使用 REPEATABLE READ READ ONLY，各表來自同一快照。
- **開啟對話**：外部呼叫仍在兩次 `atomic` 之間，期間不持有鎖或連線，提交前重新檢查版本。
- **nonce**：以獨立交易記錄，後續命令失敗也不會撤回。保留秒數沿用 `service.py` 的 `_WEBHOOK_NONCE_TTL_SECONDS`，不另設一份。repository 只刪除早於最新 nonce 超過該秒數的列，提早刪除會整筆回滾。
- **失敗稽核**：主交易回滾後，由服務以另一筆交易寫入。資料庫不可用時這筆也無法寫入，呼叫端收到 503。

| 錯誤碼 | 狀態 | 意義 |
| --- | ---: | --- |
| `review_persistence_unavailable` | 503，可重試 | 連線、角色、權限、鎖逾時或資料庫錯誤。結果不明時以原鍵重送查核。 |
| `review_evidence_rejected` | 409 | 外鍵、唯一鍵或 trigger 拒絕，例如引用的資產不存在。 |
| `outbox_idempotency_conflict` | 409 | 另一位人員已用過同一個鍵發出事件，換鍵即可。 |
| `tenant_scope_mismatch` | 403 | 嘗試寫入綁定租戶以外的資料，含稽核與 nonce。 |
| `review_value_not_storable` | 422 | 內容無法存入，例如文字含 NUL 字元。 |
| `review_state_not_persistable` | 500 | 資料列與領域狀態無法無損互轉。 |

訊息不含 DSN、SQL 或資料值。

## 與記憶體版的差異

以下是資料庫既有約束帶來的限制，記憶體版沒有：

- 操作者須先存在於 `core.actor`，包含 Servant 回呼用的服務身分。候選須先存在於 `research.candidate`，回呼引用的逐字稿資產須先存在於 `core.object_asset`。
- 一個候選只能有一個覆核案件。同一 provider 的外部對話 ID 只能對應一筆對話。
- `core.outbox` 的冪等鍵在模組內唯一，不分人員。

## 接回前尚須完成

1. **正式組裝。** `plugin.py` 目前仍使用記憶體 repository 與測試替身。須由受信啟動端依租戶注入本 repository、正式 Servant、差異比對與 webhook 密鑰 adapter。這項由母卡 UX5-RESEARCH 另行接續。
2. **存量回填。** 提案前的列缺少必填值，repository 會以 `review_state_not_persistable` 拒絕該租戶的全部操作。回填須由資料 steward 核定，並在不可變 trigger 建立前完成。
3. **退修說明的可見範圍。** `longhao_m07` 與 `longhao_audit` 依既有授權可讀 `review.revision_request`，因此也能讀到說明全文。提升為正式 migration 前須由 steward 確認。
4. **保留與容量。** 收據過期清理未定，載入時不排除過期收據。每次操作載入整個租戶的覆核資料，寫入時再重讀一次，正式資料量下的延遲與鎖等待尚未量測。
5. **提交確認遺失。** 服務會另寫一筆 `denied` 稽核，原因是 `review_persistence_unavailable`。它表示結果未知，不代表命令沒有成立。
