# UX5-PRICING-DEV-3 固定報價交易提案

供 [UX5-PRICING W04／W05](../../../../project/ux-v5-workpackets/UX5-PRICING.md) 接回。核讀基準 `2315035d1fb08a8d95e3335b7362685ed96d67fc`。本次只實作 [命令](../../../../apps/api/src/modules/pricing/commands.py) 和 [SQLite 檔案儲存庫](../../../../apps/api/src/modules/pricing/repository.py)，實測見[驗收紀錄](../../../../tests/modules/pricing/ux5-quote-commands.md)。下列 PG 差異交資料與平台負責人審定，未變更共用 migration、事件、角色或外部服務。

## 已實作的交易界線

每次操作獨立開啟、關閉連線。寫入先以 `BEGIN IMMEDIATE` 序列化 SQLite 寫入者，再依伺服器 tenant、quote_id 載入目前版本。核對即時角色及資源歸屬後才查租戶內唯一的命令鍵。指紋含 actor、命令名、aggregate type／id、預期版及排序後的請求欄位，不含追蹤 ID。同鍵異內容拒絕，同內容返回原版、當時結果及原事件 ID。原結果不代表現在仍有同意。

1. `quote_head` 新建時只允許空缺，更新比對 tenant、quote_id、version 且必須恰好影響一列。每次異動追加一列 `quote_history`，保留完整 Quote、該版提案人、條件摘要及原件索引。更新和刪除歷史均由 trigger 阻擋。
2. `Quote.version` 隨狀態異動遞增，`QuoteVersion.number` 僅修訂時遞增。相同租戶和來源操作的同一 evidence_id 不得改綁另一份摘要。同摘要發生回執矛盾由 `Quote.receive` 留下兩份證據。
3. `quote_audit` 寫入遮罩欄位及前筆雜湊，`quote_outbox` 寫入單一待處理異動，`quote_command` 最後保存結果。每步或提交失敗皆回滾。相同證據換新鍵且領域物件未變，只存該鍵的無事件結果。原鍵重播零寫入。
4. 查歷史仍要核對現行歸屬。預覽及申辦重查限定最新列，讀交易涵蓋政策查證與領域判定。上游為唯讀介面，測試用合成原件。正式部署需以一致交易快照或具時效且綁版的證明重新驗證授權，不能在持鎖時對客發送或把網路請求當成同庫原子操作。

## 待審的 PostgreSQL 16 差異

建議由 M02 於 `contract` schema 管理下列專用資料，最終 ownership 由整合協調者確認。依 [0001](../../../migrations/0001_domains.sql) 至 [0004](../../../migrations/0004_database_roles.sql) 慣例，新增表均含 `tenant_id uuid NOT NULL REFERENCES core.tenant(id)`。以下欄位除註明外不可空，所有跨表參照均含 tenant。

| 物件 | 新增欄位、約束和索引 |
|---|---|
| `contract.quote` | `id uuid`、`version integer DEFAULT 1 CHECK(version>0)`、`created_at/updated_at timestamptz DEFAULT clock_timestamp()`。主鍵 (tenant_id,id)。customer_id、opportunity_id、preceding_contract_id 均 uuid，依序複合 FK 至 customer.customer、crm.opportunity、contract.contract 的 (tenant_id,id)。分別建立 tenant 前綴索引。歸屬與前約狀態由授權 port 核對，僅允許更新版本及更新時間。 |
| `contract.quote_history` | `quote_id uuid`、`aggregate_version integer`、`number integer CHECK(number>0 AND number<=aggregate_version)`、`maker_id uuid`、`digest char(64)`、`operation text`、可空 `evidence_id text`、`state jsonb`、`occurred_at timestamptz`。主鍵 (tenant_id,quote_id,aggregate_version)，複合 FK 至 quote 及 core.actor。加索引 (tenant_id,quote_id,number,aggregate_version DESC)。state 保存 UTC 時間、固定小數字串、政策、核決、撤回及回執，不從現行方案回填。 |
| `contract.quote_evidence_binding` | `operation text`、`evidence_id text`、`digest char(64)`，主鍵 (tenant_id,operation,evidence_id)。唯一保留首次綁定，衝突時鎖定並比對 digest，同摘要可追加矛盾證據至 history。解決 PG 多個報價並行時 SQLite 單寫入者所保護的跨版去重。 |
| `core.idempotency_record` | 保留現有 (tenant_id,actor_id,operation,idempotency_key) 唯一鍵。為本組四個新操作增加下列部分唯一索引，避免跨操作或換 actor 重用相同租戶鍵。request_sha256 存命令指紋，redacted_response 存 aggregate_id、version、response 和 event_ids。保存期須覆蓋報價證據重播需求，未核定前不得清除後重用。 |

```sql
CREATE UNIQUE INDEX uq_pricing_command_key
ON core.idempotency_record (tenant_id, idempotency_key)
WHERE operation IN ('create_quote','revise_quote','decide_quote','receive_quote_receipt');
```

- 各新表 ENABLE + FORCE RLS，USING 及 WITH CHECK 都比對 `tenant_id = core.current_tenant_id()`，交易以認證身分 SET LOCAL。quote 用 `core.touch_version()`，history 與 binding 用 `core.reject_evidence_mutation()` 阻擋 UPDATE／DELETE。只授 M02 所需 SELECT、INSERT 和 quote 的 UPDATE(updated_at)，無 DELETE。沿用業務模組唯讀投影查歸屬，不增加跨域寫權。
- 核權後在交易內先保留命令鍵，撞鍵時讀完整結果。鎖目前列並重核版本，新增使用 INSERT ON CONFLICT DO NOTHING，更新用 `UPDATE contract.quote SET updated_at=clock_timestamp() WHERE tenant_id=$1 AND id=$2 AND version=$3 RETURNING version`，交 trigger 遞增。兩者均需一列，否則回滾回 412。鎖序固定為命令鍵、報價、證據綁定、租戶稽核鏈。序列化失敗以原鍵有限重試並重核權。
- 同交易追加 history、`core.audit_event`、`core.outbox` 並完成命令結果。0004 對模組只授稽核 INSERT，請平台提供依租戶取前雜湊並鎖定追加的共用介面，不擴大模組讀權。拒絕行為由未來掛載層記錄安全稽核，不能產生成功事件。
- 提案事件 `pricing.quote_changed`，producer M02、aggregate_type fixed_quote、schema_version 1.0.0、classification personal。每次異動一筆，sequence_no 等於 aggregate_version，使用獨立 pricing 前綴加事件 UUID 作 outbox 鍵。沿用平台 envelope、追蹤 ID 和 payload_sha256，payload 僅含 number、digest、status。尚未登錄事件契約，SQLite pending 列不投遞。UC-04 收到時須依最新狀態、授權及政策重核同一版同意，按租戶、報價、條件版唯一連接原申辦。不得由事件直接建約、扣款或開權益。

## 套用與回復

無既有個別報價表可搬移，不將 `customer.application.service_selections` 或試算倒推為已核准報價。由 steward 分配 migration 編號，確認操作名無衝突與既有鍵無重複，再更新產生器、資料字典、catalog、RLS 和角色測試。正式 PG 需驗兩連線競爭、跨租戶 RLS、綁定競爭、每步故障回滾、重啟與事件重播。回退先停寫及停止消費，保留原件、歷史、命令鍵和待送事件，對帳後再恢復。僅空白未使用的新表與索引可由 steward 依相反順序撤銷。未執行 PG migration 或恢復演練。
