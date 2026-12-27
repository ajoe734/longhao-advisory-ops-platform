# M08 發布 worker 操作手冊

本手冊只適用本機／測試 provider；不得用來啟動真實客戶訊息或外部 production 存取。

## 告警與判讀

- `m08_publish_job_dead_letter`：先讀 `job.last_error_code`。`bundle_hash_mismatch` 代表簽後內容與簽署時
  不一致，必須由分析師建新版本覆核簽章，不可直接重驅同一 job。`entitlement_resolution_timeout` 達上限才
  可考慮重驅，先確認 M02 依賴已恢復。
- `m08_publication_expired_blocked`：job 處理時發現 `valid_until` 已過，屬正常攔截（REQ-M08-011），不是
  故障；若頻繁出現代表上游簽章延遲過久，需追查 M07 流程時間，不要放寬 `valid_until` 當修復。
- `m08_outbox_oldest_age_seconds` 過高：先確認 DB 可用、lease 是否過期，再看 `last_error_code`；禁止更換
  idempotency key 或刪除 `SendJournal` 紀錄來盲重送。
- `m08_inbox_sequence_gap`：保留 retry receipt，等待缺的 `report.signature_verified`/`report.signature_revoked`
  序號到達；不可直接把 sequence 標成 applied。

## 還原範圍外發送登記（SendJournal）佈建

1. 新部署首次啟動前，由維運端在**資料庫備份／還原範圍之外**的持久磁碟執行一次：
   ```python
   from pathlib import Path
   from modules.publication.send_journal import SendJournal

   SendJournal.provision(Path("/path/outside-db-restore/m08-send-journal.sqlite3"))
   ```
2. `provision()` 會以 `0o600` 建立 SQLite WAL 檔案並寫入 `m08_journal_meta`、`m08_envelope`、`m08_started`；
   若檔案已存在（含 0-byte 空檔），一律拒絕。
3. 同一租戶的所有 M08 命令寫入端（`PublicationService`）與所有 `OutboxPublisher` worker 必須指向同一份持久檔案。
   Worker 絕不自動建檔或補建缺表。
4. **嚴禁**在資料庫還原時以空白 `SendJournal` 取代原登記檔。

## 發送前查原與三態 lookup 規則

`OutboxPublisher._deliver` 沒有直接重送路徑，也不提供繞過開關：

1. 送出前先於同一交易核對租約並寫入待查標記（`last_error_code = publisher_unknown`）。
2. 在 `SendJournal` 以 `(tenant_id, recommendation_version_id, aggregate_version)` 為業務動作槽位（`action_slot`）
   取得原子 `claim`，同時驗證不可變 `envelope_digest` 與 `identity_digest`（含 `publication_id` 與 `event_type`）。
3. 任何過期租約接手、逾時（含 `local_bus_timeout`）、中斷、異常回執、DB 還原後重跑，一律先呼叫 `lookup(event_id)`：

| lookup 回覆分類 | 判定條件 | Worker 行為 |
| --- | --- | --- |
| `accepted`（已接受） | broker 回覆 `accepted`，且回傳信封／匯流排原件與本事件不可變信封完全相符 | 寫入 `confirmed=1` 並標記 `published`，**不重送** |
| `confirmed_not_sent`（權威確認未送） | broker 權威回覆 `confirmed_not_sent` 且無矛盾信封；登記尚未 `confirmed=1` | 呼叫 `reclaim_for_confirmed_resend` 取得新票據後，**最多再送一次** |
| `unconfirmed`（無法確認） | `not_found`、`unconfirmed`、逾時、例外、空值或格式不符 | **停止重送**；於 `max_attempts` 內僅重複 `lookup`，達上限轉 `dead_letter` 交人工處理 |
| `lookup_unavailable`（查詢不可用） | `LookupUnavailableError`、`NotImplementedError`、`DependencyUnavailableError` 或缺少 `lookup` | **立即停止重送**，轉 `dead_letter` 並保留 `lookup_unavailable` |
| 信封不符／矛盾 | 同 `event_id` 對應不同租戶／版本／本文，或登記已 `confirmed=1` 但 broker 回稱未送 | **立即停止重送**，轉 `dead_letter` 交人工查核 |

## Outbox `last_error_code` 處置表

| 錯誤碼 | 狀態 | 原因與處置 |
| --- | --- | --- |
| `publisher_unknown` | `retry` / `dead_letter` | 結果未知或查無確證。人工向 broker 核對原 `event_id` 與信封；確認已收則補回執，未明不得重送。 |
| `publisher_not_accepted` | `retry` / `dead_letter` | broker 明確回傳 `rejected`。查明拒絕原因（格式／權限／內容），確認未入列才安排處置；不視同 `publisher_unknown`。 |
| `local_bus_timeout` | `retry` / `dead_letter` | 傳輸逾時不代表未送。保留占用標記，後續僅查原件，不盲重送。 |
| `lookup_unavailable` | `dead_letter` | 查詢端點不可用或未實作。恢復查詢服務後再依原 `event_id` 查核，禁止直接重送。 |
| `lookup_envelope_mismatch` | `dead_letter` | broker 對同一 `event_id` 回傳不同租戶／版本／本文。視同跨界或衝突事故，停送調查。 |
| `lookup_broker_contradiction` | `dead_letter` | broker 回稱 `confirmed_not_sent` 但匯流排內已存該事件信封。停送核對 broker 一致性。 |
| `send_journal_not_configured` | `dead_letter` | `PostgresPublicationRepository` 未配置持久 `SendJournal`（撤回／更正仍可寫入 DB，但禁止外送）。補齊配置並人工盤點。 |
| `send_journal_missing` | `dead_letter` | 登記檔遺失或無法存取。停止全部 worker，尋回原備份卷；禁止重建空檔冒充。 |
| `send_journal_table_missing` | `dead_letter` | 登記檔為空或缺少 `m08_journal_meta` / `m08_envelope` / `m08_started`。停止全部 worker，禁止自動補表。 |
| `send_journal_corrupted` | `dead_letter` | SQLite 檔損毀或 `schema_version` 不符。停止全部 worker，從權威來源與完整卷復原比對。 |
| `send_journal_locked` | `retry` / `dead_letter` | 登記檔長時間被鎖定（如備份或異常程序持有寫鎖）。解除鎖定競爭後恢復。 |
| `send_journal_unavailable` | `retry` / `dead_letter` | 磁碟或 I/O 異常導致登記不可讀寫。修復儲存後恢復。 |
| `send_journal_unreserved` | `dead_letter` | DB 存在 outbox 事件但登記中無對應 `m08_envelope`（例如還原後誤掛空登記或舊資料未盤點）。停送人工核對。 |
| `send_journal_envelope_mismatch` | `dead_letter` | 還原後的 outbox 信封內容／租戶／版本／類型與登記不符。停送調查資料篡改或還原錯誤。 |
| `send_journal_db_contradiction` | `dead_letter` | DB 缺少對應 publication 或登記列與 DB 狀態矛盾。停送人工查核。 |
| `send_journal_action_conflict` | `dead_letter` | 同一 `(tenant_id, recommendation_version_id, aggregate_version)` 已被另一 `event_id` 占用（例如還原後重建事件 ID，或更正後回退再撤回）。停送查核原事件與業務決策。 |
| `send_journal_broker_contradiction` | `dead_letter` | `SendJournal` 已記錄 `confirmed=1`，但 broker 回稱 `confirmed_not_sent`。停送排查 broker 遺失或回退。 |

## 還原後啟動與雙重倒退邊界

### 僅還原資料庫（`SendJournal` 保持原卷）

1. 還原前先停用所有 M08 `OutboxPublisher` worker。
2. 確認 `SendJournal` 指向**未回退**的原持久卷，並核對 `m08_journal_meta`、`m08_envelope`、`m08_started` 完整。
3. 啟動 worker 後：
   - 同 `event_id` 的已發事件會走 `lookup_only` 並補回執收斂，不會重送。
   - 重建出的新 `publication_id`／`event_id` 若對應同一個 `(tenant_id, recommendation_version_id, aggregate_version)`，會因 `send_journal_action_conflict` 自動停送轉 `dead_letter`。

### 雙重倒退（DB 與 `SendJournal` 同時回退）

若 PostgreSQL 與 `SendJournal` **同時**被還原至較早且彼此表面一致的時間點（或已使用的占用列單獨遺失），本機登記**無法自動偵測**先前是否已經送出。此時：

1. **必須立即停止全部 M08 `OutboxPublisher` worker**，嚴禁直接啟動排程。
2. 由維運與合規人工從外部 broker／下游接收端的獨立權威紀錄，逐筆比對還原點之後所有發布、更正與撤回事件。
3. 未完成外部對帳前不得解除停送；確認真實未送且完成稽核簽核後，才可恢復受控處理。
4. 本手冊不涵蓋真實外部 LegendFlow／M09 還原驗證；真實 M07/M02/M09 介接維持 `NOT_CONNECTED`。

## 合成故障恢復演練

1. 建立 series／version，註冊 `FakeReportBundleRegistry` 一致的 bundle，consume
   `report.signature_verified`。
2. 將 `FakeEntitlementAudienceRegistry.failure_mode` 設為 `timeout`，執行
   `PublicationWorker.run_once("m08-drill")`；確認 job 為 `retry`，`publication.publication` 未建立。
3. 重複呼叫 `PublicationService.process_publish_job` 到 `attempt_count` 達上限，確認 job 轉
   `dead_letter`，且沒有半成品 publication／recipient 留下。
4. 清空 failure mode 後用 `PublicationWorker.redrive(tenant_id, job_id, actor, reason)` 重驅（`actor` 須帶
   `compliance_supervisor` 角色，否則 403；重驅與拒絕皆記 audit）；若 `valid_until` 已過，確認結果是
   `expired_blocked` 而非重新發送。
5. 對帳 recommendation_version／publication／audience_snapshot／recipient 數量、audit correlation、
   outbox payload hash 與 `SendJournal` 狀態；將演練結果標示為 `FAKE_PROVIDER`。
