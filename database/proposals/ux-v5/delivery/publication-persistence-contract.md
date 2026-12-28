# M08 發布、更正與撤回的 PostgreSQL 提案

本提案由 UX5-DELIVERY-DEV-9 交付，接回 [UX5-DELIVERY](../../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 W04。實跑結果見[驗證紀錄](../../../../tests/modules/publication/ux5-postgres-recovery.md)。OpenAPI、事件 schema、服務規則、`plugin.py` 與正式 migration 均未修改。

## 套用順序

1. `database/migrations/` 全部 SQL（本版 0001 至 0010）。
2. [M08/001_publication.sql](../../M08/001_publication.sql)，已提供 `hold`、依據資產、候選引用、額外支持報告，以及發布指向受眾快照的延後外鍵。
3. [publication-persistence.sql](publication-persistence.sql)，只補 `StoreState` 仍無處可存的結構。

同目錄的 M09 `persistence.sql` 以及 M05、M07 的持久化提案都與本提案互相獨立，在本提案前或後套用都可以。兩份 M08 SQL 各只能套用一次。正式 migration 編號、存量回填、備份與還原由資料 steward 核定。

提案前寫入的列沒有 `service_updated_at` 等必填值。repository 讀到這種列會以 `publication_state_not_persistable` 拒絕該租戶的全部操作，不會代填。因此有存量資料的租戶必須先完成回填，才能切換。

## 建構與接線

```python
PostgresPublicationRepository(
    dsn,
    tenant_id,
    receipt_retention=receipt_retention,
    send_journal_path=journal_file,  # 或傳入已建立的持久 SendJournal 實例
)
```

- 一個實例只綁定一個租戶。`PublicationService`、router、`M08EventConsumer`、`PublicationWorker` 與 `OutboxPublisher` 都沿用原介面，同一租戶的元件注入同一組設定即可。
- `send_journal_path` 必須指向**位於 PostgreSQL 備份與還原範圍之外**的持久 SQLite WAL 檔案，由新部署在首次使用前明確呼叫 `SendJournal.provision(path)` 建立（`0o600`，已存在或空檔一律拒絕）。worker 與服務絕不自動建檔或補建缺表。
- `M08Host.validate()` 強制要求 `PostgresPublicationRepository` 綁定持久版 `SendJournal`（`is_fake is False`），拒絕未配置或合成記憶體版。
- 未傳入 `send_journal_path` / `send_journal` 的 repository 仍可寫入已簽發布或緊急撤回，但 `PublicationService._emit` 會標記 `send_journal_not_configured`，`OutboxPublisher` 拒絕外送並轉 `dead_letter`。
- 本卡（UX5-DELIVERY-DEV-19）**未修改**任何既有 migration 或 `core.outbox` schema。若未來需要將 `SendJournal` 的 `action_slot`、`journal_id` 或查原證據欄位投影至 PostgreSQL 以供營運查詢，須由 API / Data steward 核定新欄位並走正式 migration 提案，不在本卡自行擴大範圍。
- **雙重倒退限制**：若 PostgreSQL 與 `SendJournal` 同時回退到表面一致的較早時間點，本機無法自動偵測已送事實；必須先停用全部 `OutboxPublisher` 並以獨立 broker 紀錄人工對帳，詳見 `workers/tasks/publication/RUNBOOK.md`。
- 查原回覆 `accepted` 必須有完整原始信封支持。若 broker 回執與本機原件同時存在，兩者都必須吻合。回覆 `confirmed_not_sent` 前，broker 須保證先前所有在途、延遲請求永遠不會被接受。查無紀錄或無法排除在途時回 `unconfirmed`，不可補送。broker 仍須跨 worker 依 `event_id` 持久去重並拒絕同 ID 異信封。
- DSN、租戶與收據保留期間由受信啟動端提供，不可取自 HTTP 請求。測試使用的七天不是營運政策。
- 登入帳號須可切換至 `longhao_m08`，且不得為 superuser、具 BYPASSRLS、可建庫或建角色、擁有資料表或資料庫。每次連線都會重驗角色、表權限與強制 RLS。
- 身分權威須先在 `core.actor` 建好同租戶的操作者與服務 actor，包含 `PublicationService._WORKER_ACTOR_ID`。M08 沒有建立身分的權限，缺少時稽核無法寫入，整筆交易會失敗。
- 依據資產須先存在於 `core.object_asset`，報告、簽章、會員、權益與合約也須是同租戶的真實上游列。

## 欄位對應

未列出的欄位與資料表欄位同名。

| `StoreState` 內容 | 儲存位置與規則 |
| --- | --- |
| `series`、`series_by_code` | `recommendation_series`。`latest_version_id` 由最大版號推得。 |
| `versions` | `recommendation_version`，寫入後不可修改。`supporting_report_version_ids` 第一份存 `report_version_id`，其餘依序存 `recommendation_version_support`。建立版本時還不知道受眾規則，所以 `audience_rule_version` 改為可空，實際規則存於快照。 |
| `publications`、`publications_by_version` | `publication`。每則發布只含一個建議版本，多於一個即拒絕。`report_version_id` 由建議版本的主要報告推得。 |
| `correction_publication_id` | 只在替代列存 `correction_of_id`，讀取時反查。連結只能寫一次，且不改變替代列的版本。 |
| `snapshots`、候選名單 | `audience_snapshot` 與新增的 `audience_candidate`。後者依雜湊順序保存全部候選，含被排除者與原因。`reason_summary` 由候選重算。 |
| `recipients` | `recipient`，逐會員保存權益編號、版本與理由，寫入後不可修改。 |
| `verified_reports`、`revoked_signatures`、`entitlements` | 新增 `verified_report`、`revoked_signature`、`entitlement_projection`。這些是 M08 收到的事件投影，不能取代上游權威或作為發布授權。 |
| `jobs` | 新增 `publish_job`，保存租約、重試、死信與重驅理由。 |
| `inbox` | 新增 `event_receipt`。`InboxReceipt` 沒有 `core.inbox` 必填的 schema 版本與 aggregate 類型、版本，本提案不代填。 |
| `idempotency` | `core.idempotency_record` 各模組可讀，只存資源 ID 與版本。完整回應存於 M08 專用的 `command_response`。帶 `error` 的收據會被拒絕，現行服務沒有產生這種收據的路徑。 |
| `outbox` | `core.outbox`，只載入 producer 為 M08 的列，並重驗 payload 雜湊。 |
| `audit_events` | `core.audit_event`。M08 只有新增權限，因此讀回時清單為空，只收集當次交易的新事件。 |

`updated_at` 由既有 trigger 改為資料庫時間，服務自己的時間另存 `service_updated_at`，重啟後的回應才會與原回應一致。

## 交易與錯誤

- **寫入**：使用 READ COMMITTED，先取得租戶級 transaction advisory lock，再讀取已提交狀態並執行 callback。建議序列與發布以舊版本做 CAS 更新。業務列、收據、稽核與 outbox 在同一交易提交。
- **互相參照**：先寫發布，再寫快照。發布指向快照的外鍵延後到提交時檢查，反向外鍵立即檢查。
- **提交前核對**：寫入後在同一交易重讀，與 callback 結果逐欄比較。日後新增但尚未對應的欄位、刪除證據或改寫不可變列都會回滾，不會默默遺失。
- **讀取**：使用 REPEATABLE READ READ ONLY，各表來自同一快照。

| 錯誤碼 | 狀態 | 意義 |
| --- | ---: | --- |
| `publication_persistence_unavailable` | 503，可重試 | 連線、角色、權限或資料庫錯誤。訊息不含 DSN、SQL 或資料內容。提交結果不明時以原鍵重送查核。 |
| `publication_evidence_rejected` | 409 | 外鍵或既有守門規則拒絕，例如簽章已撤銷。 |
| `outbox_idempotency_conflict` | 409 | 另一位操作者已用過同一個鍵。`core.outbox` 對每個 producer 限制鍵唯一，服務則只要求同一操作者內唯一。換一個新鍵即可。 |
| `tenant_scope_mismatch` | 403 | 嘗試對綁定租戶以外的資料寫入，含稽核。 |
| `publication_state_not_persistable` | 500 | 資料庫列與領域狀態無法無損互轉。 |
| `send_journal_*`（worker outbox） | `retry` / `dead_letter` | `SendJournal` 未配置、遺失、缺表、損毀、鎖定（區分 `claim` 前可恢復與 `*_after_claim`）、不可用、票據過時（`send_journal_claim_stale`）、未登記（含寫入當下鎖定與既有 DB 首次上線存量列）、信封不符、與 DB/broker 矛盾（含 DB 已嘗試但 `m08_started` 缺失）或同業務版本槽位衝突；詳見 `workers/tasks/publication/RUNBOOK.md`。 |

## 接回前尚須完成

1. **worker 需隔離單筆拒絕。** `process_publish_job` 若遇到 `publication_evidence_rejected`，`PublicationWorker.run_once` 會中止整批。該工作保留租約，到期後又排在前面，同租戶較晚的發布會一直被擋住。原因若是撤銷事件遲到，事件到達後即恢復；若是其他持續性的資料不符，則不會自行恢復。修正需改 `workers/tasks/publication/tasks.py` 或 `service.py`，將該工作轉為有界重試或死信。此處是發布工作本身的拒絕，與 outbox 查原分開，正式啟用 worker 前必須處理。
2. **正式組裝。** 正式環境須由受信啟動端依租戶透過 `M08Host` 注入本 repository、持久登記檔、正式 ports 與身分對應。
3. **資產寫入。** `create_recommendation_version` 在持有租戶鎖的交易 callback 內呼叫 ContentAssetStore。正式 adapter 須以自己的連線在 `core.object_asset` 建列並先行提交，不可再呼叫同一租戶的 repository，否則會等待自己的鎖。M08 交易隨後失敗時，須清理留下的孤立資產。
4. **資料治理。** 存量回填、收據與私有回應的清理、稽核封存由 steward 核定。
5. **容量。** 每次操作都載入整個租戶的發布資料，寫入時會再重讀一次，且同租戶寫入依序執行。正式資料量下的延遲與鎖等待尚未量測。
