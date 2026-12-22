# 型錄收件與上架審查 PostgreSQL 儲存提案

母卡為 [UX5-CATALOG](../../../../project/ux-v5-workpackets/UX5-CATALOG.md)，本提案由 UX5-CATALOG-DEV-9 交付。[SQL](catalog-persistence.sql) 仍是提案，未編 migration 號、未部署，也未改 `service.py`、`http.py`、`plugin.py`、OpenAPI 或事件契約。驗證紀錄見 [ux5-postgres-recovery.md](../../../../tests/modules/catalog/ux5-postgres-recovery.md)。

## 裝配

套用順序為全部正式 [migrations](../../../migrations/)、[M05/002](../../M05/002_portfolio_catalog.sql)、本提案。與 M05 [決策收件匣](../decision/persistence-contract.md)及[研究候選](../decision/pantheon-intake-persistence-contract.md)的提案可並存，資料表不重疊。

```python
runtime.catalog_repository = PostgresCatalogRepository(dsn, tenant_id, receipt_retention=receipt_retention)
```

[PostgresCatalogRepository](../../../../apps/api/src/modules/catalog/postgres_repository.py) 在探索模組前注入，`tenant_id` 須與 `DecisionHost` 相同。[M05 註冊](../../../../apps/api/src/modules/pantheon_intake/plugin.py)只檢查 `is_fake`、`atomic`、`read`，不比對租戶。

部署端須先備妥：

- 專屬登入，只屬於 `longhao_m05`。不得是 superuser、BYPASSRLS、CREATEDB、CREATEROLE 或資料表擁有者，每次連線都會重查。
- `core.actor` 內的審查人員與整合身分，見「身分缺口」。
- 核定的收據保留期間。沒有預設值，測試用的七天不是營運政策。

## CatalogStore 對應

| CatalogStore | 儲存位置 | 本提案新增與原因 |
| --- | --- | --- |
| `records` | `catalog.portfolio_snapshot` | `source_snapshot_text` 保存計算雜湊的正規化原文，見下節。 |
| `records[].reviews` | `catalog.portfolio_listing_review` | `review_no` 保存審查順序。`decided_at` 可能相同，不能代表先後。 |
| `external_event_ids`、`external_event_hashes` | 同上快照表 | 由事件 ID 與已存雜湊推導，不另存。 |
| `lineage` | 同上快照表 | 由 `external_portfolio_id` 推導，順序取自新增的 `received_no`。版本新舊仍以 `snapshot_version` 判斷。 |
| `idempotency` | `core.idempotency_record`、`catalog.command_response` | 共用表只放快照 ID 與版本。原回應與原 ETag 放型錄新表。欄位用 `json`，重播的位元組與原回應相同。 |
| `outbox` | `core.outbox` | 既有欄位足夠。只載入 `M05` 的 `portfolio_catalog` 事件。冪等鍵加範圍前綴，見「冪等鍵」。 |
| `audit_events` | `core.audit_event` | 只寫不讀。平台只授予業務模組 INSERT，載入後此清單為空，歷史由稽核角色查閱。 |

## 來源雜湊

`source_snapshot_sha256` 由正規化內容計算，其中 `source_occurred_at` 帶原始時區位移。`17:00+08:00` 與 `09:00Z` 是同一時刻，雜湊卻不同。`timestamptz` 不保留位移，因此不能從它重算。

本提案保存雜湊當時的原文，讀回時由原文還原快照。資料庫以 CHECK 核對三件事：原文的 SHA-256 等於已存雜湊、原文與 002 各 jsonb 欄位相同、原文時間與 `timestamptz` 是同一時刻。

## 交易與拒絕稽核

- 寫入用 READ COMMITTED，先取得租戶級 advisory lock 再載入，更新時比對舊版本。讀取用 REPEATABLE READ 唯讀快照。
- 快照、審查、收據、稽核與 outbox 同一交易提交或回滾。有變動時，提交前在同一交易重新載入並與服務結果比對，不同就回滾。
- `PortfolioCatalogService._deny` 先提交稽核再拋錯，而 `_transition` 會在 `review` 的 `atomic` 尚未結束時呼叫它。此時 repository 以第二條連線提交拒絕稽核，外層命令照常回滾。外層已持有租戶鎖，內層不再取鎖，否則會等待自己直到逾時。
- 內層只准新增稽核。若同時改動業務資料會直接拋錯，不提交。
- 拒絕稽核寫入失敗時回 503，不會變成允許。

| 情況 | 錯誤 | 可重試 |
| --- | --- | --- |
| 連線、角色、權限、結構、鎖逾時或交易失敗 | 503 `catalog_persistence_unavailable` | 是，沿用原鍵 |
| 命令的操作人未登記於 `core.actor` | 503 `catalog_actor_unregistered` | 登記後沿用原鍵 |
| 約束拒絕，或內容無法存入（例如 NUL 字元、非 UUID 的 `X-Correlation-Id`） | 409 `catalog_persistence_rejected` | 否 |
| 狀態無法無損保存 | 409 `catalog_state_not_storable` | 否 |
| 寫入其他租戶 | 403 `tenant_mismatch` | 否 |

服務原有的錯誤碼不變。錯誤訊息不含 DSN、SQL 或資料值。提交結果不明時以原鍵重送，已提交就重播原回應。

## 冪等鍵

服務把呼叫端的 `Idempotency-Key` 直接當作事件鍵。該鍵只在同一操作人與操作內唯一，`core.outbox` 卻要求在整個 M05 內唯一。若原樣寫入，兩人審查不同組合時使用同一鍵，後者會被資料庫拒絕。

因此存入 `catalog:<20 位雜湊>:<原鍵>`，雜湊取自快照 ID 與事件序號，讀回時移除。前綴 29 字元，加上 OpenAPI 上限 128 字元的鍵，仍在事件契約的 160 字元內。日後若有程式直接從 `core.outbox` 發送，送出的是帶前綴的鍵，去重仍應以 `event_id` 為準。

`core.idempotency_record.operation` 照服務原值保存，審查為 `review_portfolio_catalog:<快照 ID>`，不是單純的 operationId。少了快照 ID 就無法區分不同組合的同鍵命令。

## 資料庫層保護

002 的約束與 trigger 全數保留。本提案另加：

- 三張表強制 RLS。`longhao_m05` 只有查詢與新增權，快照另可更新 `listing_state`、`version`、`updated_at` 三欄。
- 快照其餘欄位不可更新，整列不可刪除，擁有者也受 trigger 限制。原回應不可更新或刪除。審查的只增不改沿用 002。
- 審查與快照的外鍵加上 `tenant_id`。外鍵檢查不受 RLS 限制，002 只用 `id` 參照，會讓一個租戶對另一租戶的快照新增審查列。

## 身分缺口

以下契約不足，本提案不代補身分：

1. **整合身分未登記**：簽章入口的操作人由 [adapter](../../../../apps/api/src/modules/pantheon_intake/adapter.py) 以金鑰 ID 推導為固定 UUID（`uuid5(NAMESPACE_URL, "longhao:pantheon-adapter:<key_id>")`）。`core.actor` 的 `service` 類型可以容納它，但目前沒有任何流程建立該列。部署端須在啟用或輪替金鑰前登記，否則收件回 503 `catalog_actor_unregistered`，不留任何資料。由誰登記、登記依據仍待決定。
2. **會員不在 `core.actor`**：該表只有 `human` 與 `service`。會員誤用員工端點被拒時，稽核的 `actor_id` 留空，原 ID 存入 `redacted_changes.unregistered_actor_id`，與研究候選儲存的做法相同。
3. **拒絕稽核沒有關聯 ID 與資源**：`CatalogAuditEvent` 沒有 `correlation_id`，拒絕時也沒有對象 ID，但兩者在 `core.audit_event` 必填。成功命令取同交易事件的關聯 ID。拒絕則以稽核列自己的 ID 填入，並標示 `correlation_recorded: false`，不可當成請求的關聯 ID。要補齊須改 `service.py`。

## 提升為正式 migration 前要決定的事

- `source_snapshot_text` 與 `review_no` 沒有預設值，表內已有列時本提案會失敗。舊列的原始時區位移無從推得，須由來源重新取得。
- 收據到期清理、合法保留與還原程序未定。載入時不排除過期收據。
- `longhao_audit` 沒有型錄表的讀取權，是否開放由資料 steward 決定。

## 已知限制

- 每次操作載入整個租戶的型錄，有變動的寫入載入兩次，同租戶寫入排隊。拒絕存取也走寫入路徑。容量與鎖等待未量測。
- 命令內的拒絕會短暫使用兩條連線，連線上限須預留。
- repository 不更新 outbox 的發送狀態，發送程式須直接處理 `core.outbox`。目前沒有型錄專用的發送程式。
