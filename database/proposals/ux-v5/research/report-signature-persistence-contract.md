# M07 報告簽署狀態持久化契約

UX5-RESEARCH-DEV-11（合併 `9c77d902`）建立儲存層，UX5-RESEARCH-DEV-13 接續補齊 `plugin.py` 正式宿主組裝、worker／consumer 租戶邊界與兩階段簽署請求復原，接回 [UX5-RESEARCH](../../../../project/ux-v5-workpackets/UX5-RESEARCH.md) 的 W05（簽署未知查原筆）。[SQL](report-signature-persistence.sql) 是提案，未套用、未編號，也未改畫面、OpenAPI 或事件。驗證結果見 [ux5-postgres-recovery.md](../../../../tests/modules/report_signature/ux5-postgres-recovery.md)。

## 建構與套用

```python
PostgresReportSignatureRepository(dsn, tenant_id, receipt_retention=timedelta(...))
```

- 套用順序：全部正式 [migrations](../../../migrations/) → [M07/001](../../M07/001_report_signature.sql) → 本提案。缺任一欄位時建構即拒絕。
- 每個 repository 綁定一個租戶，由可信宿主提供。其他租戶的 context 讀不到資料，寫入回 403 `tenant_mismatch`。
- 登入須為 `longhao_m07` 成員，不得是 superuser、BYPASSRLS、CREATEDB、CREATEROLE 或資料表擁有者。每次連線都重新檢查角色、表權限與強制 RLS。
- 保留期間必填且大於零，沒有預設值。測試用七天，不代表營運政策。

## UX5-RESEARCH 新增的兩個命令

`query_original_signature` 與 `request_signing_batch` 沿用既有的 `core.idempotency_record` 加 `report.command_response`，沒有新增資料表或欄位。

- 批次先以內部 `reserve_signing_batch` 保存確認清單，逐項處理後再新增 `request_signing_batch` 保存首次 HTTP 202 的完整結果。兩者的 `aggregate_id` 都是批次編號。相同本人、租戶、鍵及摘要重播原結果，最新狀態由 GET 讀取。僅有預約或舊版清單而無原結果時回 409，須查原批次，不再次派送。各項另有自己的 `report.signature_request`。
- 批次第 n 項的 `report.signature_request.id` 由批次編號與項次以 UUIDv5 決定，在呼叫供應商前的 `reserve` 交易寫入。讀取批次時只查這個編號，不以簽署人、內容摘要或時間推測。因此供應商逾時、沒有冪等收據時仍屬本批（結果未知）；同一人另行送出或由另一批送出的簽署不屬本批，該項顯示 `not_sent`。
- 每次查詢原筆的結果各留一筆原回應，`aggregate_id` 為原簽署請求編號，重啟後仍可列出查詢歷程。
- 查詢輸入必填 `signature_request_id`，與版本共同計算冪等摘要。到期對帳 worker 轉人工及隔離回呼的供應商事實以內部 `signature_provider_observation` 回執按請求保存，包含來源、狀態、時間及回呼證據參照。建立回覆之前的成功事件先留存參照與摘要，回 503 供原鍵重送，待建立結果或原筆查詢確認交易。證據讀取暫時失敗時保留待驗成功，原筆查明後可重驗。重載後仍可辨識矛盾。保留期須涵蓋待查與簽署證據留存需求。
- 共同閱讀條件只存在 `bundle_manifest` 的 `common_reading`，隨簽署包一起簽署，不另存副本。

重啟與跨程序的驗證見 `test_ux5_postgres_recovery.py` 的 `test_batch_and_original_query_survive_a_restart`、`test_batch_items_keep_their_own_request_after_a_restart` 與 `test_common_reading_terms_are_part_of_the_stored_package`。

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
- 原簽署請求在呼叫 provider 前先預約（`provider_transaction_id` 與 `redirect_url` 皆為 NULL），`report.guard_signature_request_origin()` 僅允許兩欄一起回填一次（並附帶 `provider`、`expires_at`），寫入供應商參考後只有處理狀態、回條、人工對帳標記與 `service_updated_at` 可前進。
- 每個報告版本最多一筆未結案的簽署請求，每個簽章最多一筆撤銷。

## 正式宿主組裝與 Worker 租戶隔離（DEV-13）

- [plugin.py](../../../../apps/api/src/modules/report_signature/plugin.py) 依 `M03Host` 模式區分兩種模式，其餘組合（含缺少資料庫設定、混用替身或 `SyntheticAuthenticator`）一律拋出 `RuntimeError`，不掛路由且不退回記憶體儲存：
  - 合成模式：`synthetic_providers is True`、`environment` 為 `test` 或 `development`、`m07_host is None`，並須存在 `SyntheticWorld`。
  - 正式／受信宿主模式：`synthetic_providers is False`、`environment` 為 `test`／`development`／`production`、`type(runtime.m07_host) is M07Host`。`M07Host.validate()` 檢查 `PostgresReportSignatureRepository`、`is_fake is False` 的所有 port（含可選的 `eligibility` 與 `report_access`）、非 `SyntheticAuthenticator` 的驗證器，並實際執行一次資料庫讀取探測。
  - HTTP context resolver 拒絕停用身分（403 `PRINCIPAL_NOT_ALLOWED`），且在受信宿主模式拒絕跨租戶呼叫（403 `TENANT_NOT_SERVED`）。
- [service.py](../../../../apps/api/src/modules/report_signature/service.py) 在 `environment == "production"` 時要求所有必要 adapter（及有提供時的 `eligibility`）的 `is_fake is False`。
- [consumer.py](../../../../workers/tasks/report_signature/consumer.py) 與 [tasks.py](../../../../workers/tasks/report_signature/tasks.py) 對非替身 repository 強制要求明確的 `tenant_id` 且須與 `repository.tenant_id` 相符；跨租戶事件、`run_once(tenant_id=...)` 與 `redrive(tenant_id, ...)` 一律回 403 `tenant_mismatch`。記憶體儲存上指定 `tenant_id` 時亦只掃描該租戶。

## 兩階段簽署請求與未知結果保護（DEV-13）

- `request_analyst_signature` 先在預檢通過後以第一階段交易（`reserve`）寫入原 `SignatureRequest`（`provider="pending"`、`provider_transaction_id=NULL`、`redirect_url=NULL`）、將版本推進為 `signature_pending` 並寫入唯一一筆 `m07.request_analyst_signature` 稽核與 `report.signature_request_origin`，之後才呼叫 `signature_provider.create_session()`。
- 同筆預約交易以內部操作 `reserve_analyst_signature` 寫入不可覆寫的收據，按租戶、本人和原鍵保存含報告版本的命令摘要與原請求 ID。建立中、未知及完成後，同鍵異文均回 409 `idempotency_conflict`。
- 第二階段交易（`finalize`）核對預約歸屬、摘要和請求後一次性回填供應商參考並新增公開命令收據（202）。舊版已完成的命令仍可只憑原公開收據重播。
- 若 `create_session()` 逾時或失敗，盡力寫入 `manual_review_flagged_at`、建立結束觀察及 503 收據。重啟後同鍵同文重播已保存結果，僅有預約時回 409 `signature_session_unconfirmed`。待查期間新鍵亦不能重送原版本。舊版未留鍵的未知請求無法反推原鍵，須依原請求對帳。
- 若 `create_session()` 成功但 `finalize` 尚未提交即失敗，原預約列仍留在 PostgreSQL；重啟後查回原請求並阻止再次送簽，`SignatureExpiryReconciler` 看到 `provider_transaction_id` 為空會直接轉人工對帳且不呼叫 `provider.lookup()`，稽核原因為 `provider_session_unconfirmed`。
- 預約列的 `expires_at` 是等候供應商回應的期限（五分鐘），回填時換成供應商的到期時間。期限內 worker 不處理該列，避免把進行中的呼叫誤判為結果未知。
- 供應商參考尚未寫入時收到 callback，回 503 `signature_session_unconfirmed`（可重試），不寫收據、不變更請求，也不重開簽署。回填後以原鍵重送即可正常結案。已轉人工對帳的請求仍回 202 `quarantined`。
- 已轉人工對帳的請求不再佔用 worker 每輪的處理名額。

## 提升為正式 migration 前要決定的事

1. 新增的 NOT NULL 欄位沒有預設值，表內有列就會失敗。[合成種子](../../../seeds/001_synthetic.sql) 含這些表的資料，且 manifest 缺少文案與受眾欄位，提升時須一併更新。
2. 事件消費與到期對帳以 `00000000-0000-0000-0000-000000000001` 與 `…0002` 寫稽核。兩者須先在 `core.actor` 建為 service 身分，否則外鍵會拒絕整筆交易。
3. 報告、證據、manifest 與簽章檔案都有外鍵到 `core.object_asset`，正式物件儲存 adapter 須在 M07 提交前寫好該列。候選、案件與憑證同理。
4. 收據保留期間與過期清理未定。載入時不排除過期收據。

## 已知限制

- 若 `create_session()` 成功但 `finalize` 提交失敗，provider 端會留下本地未收到 `provider_transaction_id` 的 session；但本地已保留預約列並阻擋重簽與自動到期對帳（須人工查證），重啟後不會重複呼叫供應商。
- 供應商明確拒絕開立 session 時也按結果未知處理：port 沒有「確定未開立」的契約，因此保留原請求並轉人工對帳。目前沒有解除人工對帳的命令，該版本須另建新版本才能再送簽。
- `M07Host.eligibility` 與 `report_access` 可省略。省略 `eligibility` 時只驗憑證資格，不查員工任用與利益衝突；正式宿主應提供。
- 提交確認遺失時，服務另寫一筆 `denied` 稽核，原因是 `report_persistence_unavailable`。它表示結果未知，不代表命令沒有成立，應以原鍵查回。
- `core.outbox` 的冪等鍵在模組內唯一，不分人員。兩位人員對不同報告用同一個鍵執行會發事件的命令時，後者回 409，須換鍵。
- 每次呼叫載入整個租戶，有變動的寫入載入兩次，且同租戶寫入排隊。物件儲存、資格與利益衝突查詢在持鎖期間執行。容量未量測。
