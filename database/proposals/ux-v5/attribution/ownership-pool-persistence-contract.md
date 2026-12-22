# M11 歸屬與公司名單持久化契約提案

UX5-ATTRIBUTION-DEV-11 接回 [UX5-ATTRIBUTION](../../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md)。基準 `ce66a284514d8e95d59e5084e64d71901b612ec5`。交付 [PostgresRepository](../../../../apps/api/src/modules/ownership_pool/postgres_repository.py) 與[增量 SQL](ownership-pool-persistence.sql)。**正式宿主尚未接線，SQL 尚未編號或部署。** 執行證據見[驗收紀錄](../../../../tests/modules/ownership_pool/ux5-postgres-recovery.md)。

套用順序：[0001–0010](../../../migrations/) → [M11/001](../../M11/001_ownership_pool_reason_code_reconciliation.sql) → 本 SQL，各一次。缺 M11/001 時本 SQL 會直接報錯。

## 1　資料對應

沿用正式表，只補缺少的欄位或表。所有表強制 RLS，M11 角色無 DELETE。

| StoreState | 儲存位置 | 本案新增或注意事項 |
| --- | --- | --- |
| `policies` | `ownership.policy_version` | 欄位齊備。`policy_by_code` 由此重建 |
| `assignments` | `ownership.assignment` | 新增 `source_pool_entry_id` 及唯一索引，同一名單最多產生一筆歸屬。`end_state` 來自 M11/001。`current_assignment` 取 `valid_until` 為 null 的列 |
| `pool_entries` | `ownership.pool_entry` | 新增 `state`、`suppressed_reason`、`first_contact_due_at`。`entry_reason` 存於 `reason_code`，兩個舊代碼讀取時轉為新代碼。政策識別與版本經 `assignment_id` 取得 |
| `departures` | 新表 `ownership.employee_departure` | 不可變。外鍵指向員工、人資證據及撤權事件 |
| `evaluations` | 新表 `ownership.pool_evaluation` | 不可變。匯出識別碼尚無對應檔案，不設外鍵 |
| `contracts`、`service_ends` | 新表 `ownership.contract_window`、`contract_service_end` | M02 事件的本地鏡像，不是合約權威。服務結束可能早於合約事件抵達，故分開保存 |
| `jobs` | 新表 `ownership.job` | `core.job_lease` 沒有種類、內容與重試欄位 |
| `outbox` | `core.outbox`，`producer='M11'` | `next_attempt_at` 對應 `available_at`。重驅原因無處可存，另立只增表 `ownership.outbox_redrive`，讀最新一筆 |
| `inbox` | `core.inbox`，`consumer='M11'` | 見下方缺口 |
| `idempotency` | `core.idempotency_record`，限 M11 七個 operationId | `redacted_response` 存 `value`、`aggregate_version`、`error`，重播可還原原回應與 ETag |
| 認領原證 | 新表 `ownership.claim_receipt_evidence` | 原名單、原版本及本文密文 |
| `audit_events` | `core.audit_event` | M11 只有新增權，讀取時此清單一律為空。全部欄位可由稽核角色還原 |
| `automation_runs`、`automation_reviews` | **不保存** | 寫入時整筆拒絕，代碼 `automation_storage_unsupported`，不可重試 |

- **與前案不同**：[認領收據契約 §3](claim-receipt-contract.md) 建議把原證加在 `core.idempotency_record`。該表所有模組角色都能讀，因此改放 M11 專屬表，以外鍵綁定同一收據。
- **inbox 缺口**：`core.inbox.aggregate_version` 必填，但 `InboxReceipt` 沒有此值。目前寫 0，表示未提供。要保存真值，需在 `domain.py` 的 `InboxReceipt` 及 `workers/tasks/ownership_pool/consumer.py` 的 `_receipt` 補 `aggregate_version`、`schema_version`，兩檔不在本卡範圍。去重與順序判斷不使用此值。
- **更新時間**：既有觸發器在每次 UPDATE 以資料庫時間寫入 `updated_at`。命令當下的回應用服務時間，之後重讀會有微小差異。收據重播仍回原值。

## 2　交易與鎖定

- 介面與 `InMemoryRepository` 相同：`atomic`、`read`、`snapshot`。一個實例綁定一個租戶。每次呼叫自建連線，無快取、無雙寫、無記憶體退路。
- `read` 用 `REPEATABLE READ READ ONLY` 取得一致快照，callback 的修改不會寫回。
- `atomic` 用 `READ COMMITTED`，先取租戶級交易鎖，再重讀資料並執行 callback。業務資料、outbox、inbox、收據、原證與稽核在同一交易寫入，任何一步失敗全部回滾。
- UPDATE 另比對原版本，未命中一列即回 `StaleVersionError`。`one_current_assignment`、區間重疊觸發器和 `one_claim_per_pool_entry` 是資料庫端的最後防線。
- 併發認領時，後到者等鎖後讀到新版本，得到既有的 412 `stale_version`。帶新版本再送則得 409 `pool_entry_not_available`。
- 等鎖上限 10 秒，逾時回 503。callback 內不可再呼叫同一 repository 的 `atomic`，否則會等到逾時。
- 提交時斷線，結果可能不明。呼叫端以原鍵重送即可取得原收據，或重新執行一次。

資料庫比記憶體版多出的限制，會轉成不含細節的領域錯誤：

| 情況 | 結果 |
| --- | --- |
| 區間起訖相同 | 422 `invalid_interval_order` |
| 客戶、員工或證據不存在 | 409 `ownership_reference_missing` |
| 違反唯一性或既有業務觸發器，例如合約仍有效卻判定中斷、核准者已停用、兩位人資對離職命令用了同一鍵 | 409 `ownership_rule_conflict` |
| 文字含 NUL 等無法儲存的內容 | 422 `validation_failed` |
| 連線、角色、結構、RLS 或加密失敗 | 503 `persistence_unavailable` |

## 3　身分與保護

- 登入帳號須為 `longhao_m11` 成員，且不是 superuser、無 BYPASSRLS、不可建庫或建角色、不擁有資料表。每次連線都檢查，並確認 RLS 生效。
- 跨租戶寫入由 RLS 的 `WITH CHECK` 拒絕。未設定 `app.tenant_id` 時讀不到任何列，也無法寫入。
- 持有 DSN 者可自行設定 `app.tenant_id`，因此 DSN 只能交給受信宿主。
- 錯誤訊息不含 DSN、SQL 或資料值。
- 認領本文經 `ProtectionPort` 加密，介面與 M01 相同。用途字串綁定收據、呼叫者、鍵、請求雜湊、名單及版本。明文不進 jsonb、稽核或 outbox。
- 加密失敗時不提交認領。無法解密或已過期的原證，查原一律回 `unknown`，原鍵重播仍有效。

## 4　尚未接線的正式宿主

1. [plugin.py](../../../../apps/api/src/modules/ownership_pool/plugin.py) 仍建立 `InMemoryRepository`。宿主須依已驗證身分的租戶選用對應實例，並提供 DSN、加密服務與保留期限。缺任一項應拒絕啟動。
2. `OwnershipPoolService` 的 production 檢查只看 `is_fake`。宿主另須拒絕 `repository.synthetic_only` 為真的組合，避免用測試加密上線。
3. `EvidencePort`、`RestrictionPort` 仍是假件，需接正式來源。
4. outbox 發布、工作執行與排程評估須由平台逐租戶執行。
5. 每個租戶的 `core.actor` 須先有系統帳號 `00000000-0000-0000-0000-000000000001`，事件消費與未指派名單以它記錄。客戶與員工列也須先存在。
6. 正式打包須含 psycopg 3。資料 steward 負責 migration 編號、`catalog.json`、資料字典與最終授權。

## 5　待核定

| 項目 | 目前行為 |
| --- | --- |
| 冪等收據保留期限 | 建構時必填，無預設值。到期後不刪除，仍可重播，但不能查原 |
| 認領密文的保留、金鑰輪替與清除 | 未實作。密文列不可修改，換鍵須保留舊金鑰 |
| 離職、評估、重驅與名單歷史的保留 | 不刪除。`evaluation_snapshot` 可能含主管填寫的備註，最長 4000 字 |
| 稽核分級與雜湊鏈 | 一律 `personal`。寫入 `event_hash`，未串 `prior_hash` |
| 容量 | 每次呼叫載入該租戶的 M11 全部資料，同租戶寫入排隊。上線前須量測，並決定 outbox 與收據的封存方式 |

既有資料：M11/001 把已結束的歸屬補為 `released`，本 SQL 把已有認領人的名單補為 `claimed`，兩者都會使該列版本加一。過去的限制狀態無法回推，補為 `available`，認領時仍會即時重查。

回退時先停寫，保留所有新表與收據，由 steward 向前修復。不可退回記憶體版，也不可換鍵重送。
