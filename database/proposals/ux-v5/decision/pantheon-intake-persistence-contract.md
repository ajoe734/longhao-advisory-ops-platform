# M05 研究候選收件 PostgreSQL 儲存提案

母卡為 [UX5-DECISION](../../../../project/ux-v5-workpackets/UX5-DECISION.md)，本提案由 UX5-DECISION-DEV-7 交付。[SQL](pantheon-intake-persistence.sql) 仍是提案，未改共用 migration、正式設定、OpenAPI 或事件契約。決策收件匣的儲存見[另一份契約](persistence-contract.md)，兩者資料表互不重疊。驗證紀錄見 [ux5-postgres-recovery.md](../../../../tests/modules/pantheon_intake/ux5-postgres-recovery.md)。

## 裝配

套用順序為[正式 migrations](../../../migrations/)、[M05/001](../../M05/001_pantheon_intake.sql)、本提案。缺少 M05/001 時本提案會中止。

```python
runtime.pantheon_repository = PostgresPantheonRepository(dsn, tenant_id, receipt_retention=receipt_retention)
```

[PostgresPantheonRepository](../../../../apps/api/src/modules/pantheon_intake/postgres_repository.py) 在探索模組前注入，`tenant_id` 須與 `DecisionHost` 相同。[M05 註冊](../../../../apps/api/src/modules/pantheon_intake/plugin.py)只檢查 `is_fake` 與 `atomic`、`read`，不比對這個租戶。租戶不一致時 repository 會以 403 拒絕寫入與清單查詢，單筆查詢回 404。合成模式不接受注入，行為不變。

正式掛載前，部署端須備妥：

- 專屬登入，只屬於 `longhao_m05`，不是資料表或資料庫擁有者，也沒有特權。
- `core.actor` 內的整合、員工、驗證服務與事件消費 actor。事件消費固定使用 `00000000-0000-0000-0000-000000000001`。未登記的 actor 無法完成任何成功操作。
- `core.object_asset` 內的來源快照。快照未登記時收件回 422 `snapshot_asset_not_found`，不留候選或收據，登記後可用原鍵重送。
- 核定的收據保留期間。測試用的七天不是營運政策。
- 既有 `research.candidate` 資料的回填。缺少必要欄位的舊列會使該租戶整體回 503，不會略過或補猜。

## StoreState 對應

| StoreState | 儲存位置 | 本提案新增與原因 |
| --- | --- | --- |
| `candidates` | `research.candidate` | M05/001 之外新增 `state_updated_at`、`last_active_state` 及三個退回欄位。`updated_at` 會被 `core.touch_version` 改成資料庫時間，所以服務時間另存。完整 `artifact_ref` 與 `raw_evidence_refs` 存入既有 `lineage`，原文字欄 `artifact_ref` 存可讀鍵值。 |
| `evidence` | `research.candidate_evidence` | 既有欄位足夠。 |
| `candidates_by_event`、`candidate_event_fingerprints` | `research.candidate_source_event` | 新表。同內容可由多個來源事件指向同一候選，候選列只能存第一個事件。 |
| `candidate_lineage_head` | 不另存 | 由非 `superseded` 的候選推導，寫入時核對一致。M05/001 的唯一索引保證每個來源只有一筆。 |
| `idempotency` | `core.idempotency_record`、`research.candidate_command_response` | 共用表只存定位資訊或錯誤代碼。含研究內容的原回應與原錯誤存 M05 私有新表。 |
| `outbox` | `core.outbox` | 既有欄位足夠，`next_attempt_at` 對應 `available_at`。只載入 `M05` 的 `research_candidate` 事件。 |
| `inbox` | `core.inbox` | `InboxReceipt` 沒有 schema 版本、aggregate 類型與版本，三者取自同租戶 outbox 的原事件。找不到原事件或內容不符就拒絕。 |
| `jobs` | `research.intake_job` | 新表。`core.job_lease` 只有排程租約，沒有 payload、重試與人工重啟欄位。 |
| `automation_runs`、`safety_receipts` | `research.candidate_automation_run`、`research.intake_safety_receipt` | 新表，既有資料表沒有對應。 |
| `audit_events` | `core.audit_event` | 只寫不讀。平台只授予業務模組 INSERT，所以載入後此清單為空，歷史由稽核角色查閱。 |

五張新表都強制 RLS。`research.intake_job` 可更新，其餘四張只能新增。M06、M07 與 `longhao_audit` 沒有新表的讀取權，是否開放由資料 steward 決定。候選的來源事實另由 `m05_fixed_source_facts` 觸發器鎖定。

## 無法保存時明確拒絕

每列寫入後以 `RETURNING` 讀回，與服務產生的紀錄逐欄比對。不同就整筆回滾並回 422 `persistence_state_not_storable`。涵蓋未對應的欄位、刪除既有紀錄、改動來源事實、版本未遞增一號、NUL 字元與超出整數範圍的版本。`StoreState` 新增集合而未對應時，建構即失敗。

以下行為與記憶體版不同：

- `core.outbox` 的冪等鍵在 M05 內唯一，收據鍵則以 actor 和操作區分。不同 actor 對不同候選使用同一鍵會產生相同事件鍵，因此回 409 `idempotency_conflict`，請呼叫端換新鍵。
- 工作 ID 必須是 UUID，與現行程式產生的值一致。
- 退回時引用的 `rejection_evidence_asset_ids` 照原樣保存，不查證是否存在。

## 交易與失效

每次操作使用獨立連線與交易，逐次核對登入、角色、權限、強制 RLS 與租戶。寫入以租戶範圍的 advisory lock 串行，取得鎖後才讀取。讀取使用 REPEATABLE READ 唯讀快照。候選、證據、事件對應、收據、稽核與 outbox 一起提交或一起回滾。

連線、角色、權限、結構或交易失敗時回 503 `persistence_unavailable`，可重試，不含驅動診斷，也不退回記憶體。服務會在另一筆交易記錄失敗命令，`outcome` 為 `error`。資料庫仍不可用時這筆稽核也無法寫入。提交結果不明時請用原鍵重送。原命令若已提交會重播原結果，此時失敗稽核與成功稽核可能並存，以收據為準。

被拒絕的 actor 若未登記於 `core.actor`，稽核的 `actor_id` 留空，原 ID 存入 `redacted_changes.unregistered_actor_id`。這能保留 403 與拒絕紀錄。

## 已知限制

- 每次操作載入整個租戶的候選、事件、收據與工作，包含查詢，因為查詢也寫稽核。正式容量與鎖等待尚未量測。
- 現行 HTTP 遙測把所有 503 計為 `pantheon_source` 失敗，資料庫中斷也會計入。修正需改 `http.py`，不在本卡範圍。
- 收據到期清理、合法保留、既有資料回填與還原程序待資料 steward 核定。
