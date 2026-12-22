# M07 報告簽署狀態持久化契約

UX5-RESEARCH-DEV-11，接回 [UX5-RESEARCH](../../../../project/ux-v5-workpackets/UX5-RESEARCH.md) 的 W05（簽署未知查原筆）。[SQL](report-signature-persistence.sql) 是提案，未套用、未編號，也未改 `plugin.py`、畫面、OpenAPI 或事件。驗證結果見 [ux5-postgres-recovery.md](../../../../tests/modules/report_signature/ux5-postgres-recovery.md)。

## 建構與套用

```python
PostgresReportSignatureRepository(dsn, tenant_id, receipt_retention=timedelta(...))
```

- 套用順序：全部正式 [migrations](../../../migrations/) → [M07/001](../../M07/001_report_signature.sql) → 本提案。缺任一欄位時建構即拒絕。
- 每個 repository 綁定一個租戶，由可信宿主提供。其他租戶的 context 讀不到資料，寫入回 403 `tenant_mismatch`。
- 登入須為 `longhao_m07` 成員，不得是 superuser、BYPASSRLS、CREATEDB、CREATEROLE 或資料表擁有者。每次連線都重新檢查角色、表權限與強制 RLS。
- 保留期間必填且大於零，沒有預設值。測試用七天，不代表營運政策。

## StoreState 對照

「既有」指正式 migration，「001」指 M07/001，「本案」指本提案新增。

| StoreState | 儲存位置 | 補足或推導 |
| --- | --- | --- |
| `reports` | `report.report` | 001：`preceding_report_id`、`correction` 類型。本案：`created_by`、`service_updated_at`。`current_version_id` 由最大版號推導。 |
| `versions` | `report.report_version` | 001：`supersedes_version_id`、`required_review_ids`、`decision_scope`。本案：`created_by`、`source_artifact_ref`、`research_intake_only`、`service_updated_at`。文案、受眾、建議與證據清單只存在被簽的 `bundle_manifest`，不另存一份。`signed_at`、`signature_id`、`signed_file_sha256` 取自簽章列。 |
| `reviews` | `report.review_decision` | 001：`reason_code`。本案：`record_no` 保存寫入順序，凍結前判斷否決是否已解除要用。`approve／request_changes／reject` 對應既有的 `approved／changes_requested／rejected`。 |
| `signature_requests` | `report.signature_request` | 001：`redirect_url`、`last_receipt_id`。本案：`manual_review_flagged_at`、`service_updated_at`。 |
| `signatures` | `report.signature` | 只增不改。撤銷造成的版次加一與更新時間由撤銷列推導，不改簽章證據。 |
| `revocations` | `report.revocation` | 001：`publication_withdrawal_event_id`。`effective_at` 存 `revoked_at`，`revoked_by` 存 `actor_id`。 |
| `superseded_candidates` | 本案 `report.superseded_candidate` | 事件可能早於 M05 資料列，不建跨模組外鍵。 |
| `automation_runs` | 本案 `report.draft_assist_run` | 只接受 `DraftAssistRun`。 |
| `inbox` | 本案 `report.consumer_receipt` | `core.inbox` 必填 `aggregate_version` 等欄位，現行 `InboxReceipt` 沒有。不編造 envelope 內容。 |
| `outbox` | 既有 `core.outbox` | `producer='M07'`。`next_attempt_at` 存 `available_at`，讀回時核對 payload 雜湊。 |
| `idempotency` | 既有 `core.idempotency_record` 加本案 `report.command_response` | 共用表只放 aggregate ID 與版次，含研究內容的原回應留在 M07。 |
| `audit_events` | 既有 `core.audit_event`，另有本案 `report.signature_request_origin` | 見下節。 |

`service_updated_at` 的原因：`core.touch_version()` 會把 `updated_at` 換成資料庫時鐘，但服務回傳與對帳用的是自己的時鐘。

### 唯一不會完整讀回的集合

平台只給 M07 `core.audit_event` 的 INSERT 權限，本案不放寬。所有稽核都會寫入，但 `state.audit_events` 載入時只含「建立簽署請求」成功的那一筆，因為原筆恢復要用它的關聯 ID。其他稽核歷史由授權稽核端查閱。

## 交易與拒絕

- 寫入用 READ COMMITTED，先取得租戶級 advisory lock 再載入，更新時比對舊版次。讀取用 REPEATABLE READ READ ONLY，跨表看到同一時點。
- 業務資料、冪等收據、稽核與 outbox 在同一交易。任何失敗全部回復，沒有記憶體備援。
- 狀態有變動時，提交前在同一交易重新載入並與回呼結果比對，不同就回復。因此改寫凍結內容、跳版、刪列、無時區時間或不合格式的識別碼都不會被默默接受。

| 情況 | 錯誤 | 可重試 |
| --- | --- | --- |
| 連線、角色、權限、鎖逾時或其他資料庫錯誤 | 503 `report_persistence_unavailable` | 是，沿用原鍵 |
| 約束或 trigger 拒絕，例如憑證已撤銷 | 409 `report_persistence_rejected` | 否 |
| 狀態無法無損保存 | 409 `report_state_not_storable` | 否 |
| 其他租戶的資料 | 403 `tenant_mismatch` | 否 |

錯誤訊息不含 DSN、SQL 或資料值。

## 資料庫層保護

既有的凍結、簽章資格、同交易 outbox 與只增不改 trigger 都未修改。本案另加：

- 報告與版本的作者、來源引用及研究收件標記不可改。
- 原簽署請求只有處理狀態、回條、人工對帳標記可前進，provider 交易編號與期限不可改。
- 每個報告版本最多一筆未結案的簽署請求，每個簽章最多一筆撤銷。

## 提升為正式 migration 前要決定的事

1. 新增的 NOT NULL 欄位沒有預設值，表內有列就會失敗。[合成種子](../../../seeds/001_synthetic.sql) 含這些表的資料，且 manifest 缺少文案與受眾欄位，提升時須一併更新。
2. 事件消費與到期對帳以 `00000000-0000-0000-0000-000000000001` 與 `…0002` 寫稽核。兩者須先在 `core.actor` 建為 service 身分，否則外鍵會拒絕整筆交易。
3. 報告、證據、manifest 與簽章檔案都有外鍵到 `core.object_asset`，正式物件儲存 adapter 須在 M07 提交前寫好該列。候選、案件與憑證同理。
4. 收據保留期間與過期清理未定。載入時不排除過期收據。

## 已知限制

- 服務先向 provider 開啟 session 才寫入請求。若該次提交確實失敗，provider 端會留下一個本地沒有紀錄的 session，重試會再開一個。本地仍只有一筆請求，無主 session 的回呼會被拒絕。要消除須改 `service.py`，不在本卡範圍。
- 提交確認遺失時，服務另寫一筆 `denied` 稽核，原因是 `report_persistence_unavailable`。它表示結果未知，不代表命令沒有成立，應以原鍵查回。
- `core.outbox` 的冪等鍵在模組內唯一，不分人員。兩位人員對不同報告用同一個鍵執行會發事件的命令時，後者回 409，須換鍵。
- 每次呼叫載入整個租戶，有變動的寫入載入兩次，且同租戶寫入排隊。物件儲存、資格與利益衝突查詢在持鎖期間執行。容量未量測。
