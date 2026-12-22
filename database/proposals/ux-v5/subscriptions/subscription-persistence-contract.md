# UX5-SUBSCRIPTION-DEV-5 申辦綁定與開通同步 PostgreSQL 儲存契約提案

本文件屬 [UX5-SUBSCRIPTION](../../../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 之獨立開發子卡 `UX5-SUBSCRIPTION-DEV-5` 交付物。對應 SQL 提案見 [subscription-persistence.sql](subscription-persistence.sql)，拋棄式 PostgreSQL 16 實跑驗證與證據見 [test_ux5_subscription_persistence.py](../../../../tests/diagnostics/test_ux5_subscription_persistence.py) 與 [ux5-subscription-persistence.md](../../../../tests/diagnostics/ux5-subscription-persistence.md)。

> **範圍與接回邊界**：本案**只驗證儲存結構、約束、觸發器、RLS 與並行交易行為**，未修改 `apps/api/src/modules/subscriptions/`、`PRICING` 檔案、共用畫面、正式 migration 或契約產生檔。本案**不宣稱**現行 `Subscriptions` 服務已具備重啟復原能力；母卡 `UX5-SUBSCRIPTION` 之相依項與最終驗收不變。

## 1. 現行記憶體狀態與資料表逐欄對照

對照 [service.py](../../../../apps/api/src/modules/subscriptions/service.py) 之 `Selection`（L55–L70）、`Subscriptions.__init__`（L107–L110）、`create`（L183–L228）、`progress`（L286–L336）與 `sync_active`（L370–L395），四個字典的鍵、值與不變條件映射如下。既有事實一律以複合外鍵參照，**不複製第二份事實**。

### 1.1 四類狀態總覽

| 現行字典（`service.py`） | 記憶體鍵 → 值 | 提案資料表 | 主鍵／唯一鍵 | 既有資料參照（不複製） |
|---|---|---|---|---|
| `self.records`（L107） | `(tenant_id, application_id) -> Selection` | `contract.subscription_application` | PK `(tenant_id, application_id)`；部分唯一 `(tenant_id, handoff_id) WHERE handoff_id IS NOT NULL` | `customer.application(tenant_id, id)` 提供 `customer_id`、`package_version_id`、`service_selections`、`preceding_contract_id`、`status`、`version` |
| `self.handoffs`（L109） | `(tenant_id, customer_id, handoff_id) -> application_id` | `contract.subscription_handoff` | PK `(tenant_id, handoff_id)`；UNIQUE `(tenant_id, application_id)`；UNIQUE `(tenant_id, handoff_id, application_id)` | `customer.customer(tenant_id, id)`、`contract.subscription_application(tenant_id, application_id)`；`customer_id` 經觸發器核對與 `customer.application.customer_id` 一致 |
| `self.requests`（L108） | `(tenant_id, actor_id, customer_id, key) -> ((plan_id, handoff_id, preceding_contract_id), application_id)` | `contract.subscription_request` | PK `(tenant_id, actor_id, customer_id, idempotency_key)`；UNIQUE `(tenant_id, receipt_id)`；UNIQUE `(tenant_id, actor_id, idempotency_key)` | `core.idempotency_record(tenant_id, id)`（`operation = 'create_subscription_application'`）、`core.actor(tenant_id, id)`、`customer.customer(tenant_id, id)`、`contract.subscription_application(tenant_id, application_id)` |
| `self.sync`（L110） | `(tenant_id, application_id) -> {"state": "unknown"\|"acknowledged", "receipt"?: dict}` | `contract.subscription_activation_sync` | PK `(tenant_id, application_id)`；UNIQUE `(tenant_id, sync_idempotency_key)` | `contract.subscription_application(tenant_id, application_id)`；插入時觸發器核對 `contract.contract` 為 `effective` 且每個 `entitlement_id` 屬該契約且為 `active` |

### 1.2 `Selection`（L55–L70）逐欄對照

| `Selection` 欄位 | 型別／來源 | 儲存位置 | 不變條件／資料庫保護 |
|---|---|---|---|
| `tenant_id` | `str`（UUID） | `contract.subscription_application.tenant_id`（及 `customer.application.tenant_id`） | `NOT NULL REFERENCES core.tenant(id)`，RLS `USING` / `WITH CHECK` |
| `customer_id` | `str`（UUID） | **不複製**；讀自 `customer.application.customer_id` | `subscription_handoff` / `subscription_request` 插入時觸發器核對一致 |
| `application_id` | `str`（UUID） | `contract.subscription_application.application_id` | FK 至 `customer.application(tenant_id, id)`，不可更新或刪除 |
| `plan_id` | `Literal['model_signal','standard_member','dedicated_member']` | `contract.subscription_application.plan_id` | `CHECK (plan_id IN (...))` |
| `package_version_id` | `str`（UUID） | **不複製**；讀自 `customer.application.package_version_id` | 由 M01/M02 `customer.application` 外鍵指向 `contract.package_version` |
| `selections` | `tuple[dict, ...]` | **不複製**；讀自 `customer.application.service_selections` | 插入時觸發器驗證陣列長度：`model_signal` 與 `portfolios` 同長；其他方案固定 1 筆 |
| `portfolios` | `tuple[dict, ...]` | `contract.subscription_application.portfolios`（`jsonb`） | `model_signal` 限 1–10 筆，每筆須含非空字串 `portfolio_ref`、`description_version`、`offer_version` 及正整數 `listing_version`（`matching/domain.py` 之 `Listing.listing_version: int`），缺欄即拒，且 `portfolio_ref` 不重複；非 `model_signal` 固定 `'[]'::jsonb` |
| `handoff_id` | `str \| None` | `contract.subscription_application.handoff_id` + `contract.subscription_handoff.handoff_id` | `(plan_id = 'model_signal') = (handoff_id IS NOT NULL)`；`DEFERRABLE INITIALLY DEFERRED` FK 保證 `model_signal` 無法在缺少交接列時提交 |
| `evaluation_version` | `int \| None` | `contract.subscription_application.evaluation_version` + `contract.subscription_handoff.evaluation_version` | `(handoff_id IS NOT NULL) = (evaluation_version IS NOT NULL)`；正整數；兩表一致 |
| `preceding_contract_id` | `str \| None` | **不複製**；讀自 `customer.application.preceding_contract_id` | 由 M01 外鍵指向 `contract.contract` |
| 綁定當下條件不變（`guard_terms` 以凍結的 `selections`、`package_version_id` 比對現行申辦） | 不變條件 | `contract.subscription_application.terms_sha256` | 觸發器由 `customer.application` 之契約包、服務選擇、前約計算，忽略呼叫端傳入值；讀取端以 `contract.subscription_terms_sha256(...)` 重算比對 |
| `total`（`@property`） | `Decimal` | **不儲存**；由 `service_selections` 即時加總 | 避免衍生值與原始價金失同步 |

> **`terms_sha256` 為何必要**：現行 `Selection` 保存一份凍結副本，`guard_terms` 才能在客戶簽署與公司承接前發現申辦條件已變。改為參照後，若 repository 直接以同一列比對自己，這項檢查會恆為真。因此 repository 組回 `Selection` 時必須先比對摘要，不符即拒絕，不得以現行列值當作原條件。M01 目前沒有修改 `service_selections` 的命令，但 `customer.application` 在資料庫層仍可更新。

### 1.3 `sync` 與回執逐欄對照

| 現行欄位 | 儲存欄位 | 不變條件／資料庫保護 |
|---|---|---|
| 鍵 `(tenant_id, application_id)` | PK `(tenant_id, application_id)` | 每筆申辦至多一列；兩個 worker 同時保留送出權時只有一筆成功 |
| `state` | `state` | `unknown` 或 `acknowledged`；現行空值（`pending`）以沒有列表示 |
| `active`（送出的權益） | `entitlement_ids` | 不重複、屬該生效契約且為 `active`，筆數等於 `service_selections`（同 `_active_ids`，部分啟用不得送出） |
| `portfolios`（送出的組合） | `portfolio_refs` | `model_signal` 須等於綁定組合依碼位排序的結果；`standard_member` 恰一筆共用模型；`dedicated_member` 為 `[]` |
| `receipt.application_id` | `receipt_payload` | 須等於本列 `application_id` |
| `receipt.receipt_ref` | `receipt_ref`、`receipt_payload` | 兩者相等 |
| `receipt.entitlement_ids`、`receipt.portfolio_refs` | `receipt_payload` | 與送出內容及順序完全相同 |
| `receipt.received_at` | `receipt_received_at`、`receipt_payload` | 同一時刻且須帶時區 |
| `receipt.adapter` | `adapter_name`、`receipt_payload` | 兩者相等 |

回執缺任一鍵即拒絕；`unknown` 列不得帶任何回執欄位。`sync_idempotency_key`、`submission_count`、`lookup_count` 與各時間欄是持久化新增欄位，現行字典沒有對應值。

`_active_ids` 的其他條件仍由服務在寫入前判斷，資料庫不重複實作：付款條件為最新、權益在有效期間內、M02 各項把關通過，以及公司已核准該服務啟用。

### 1.4 `progress` 與 `sync_active` 其餘讀取參照

`progress`（L286–L336）與 `sync_active`（L370–L395）除上述四表外，其餘狀態均讀自既有權威資料表：`contract.package_version`、`contract.customer_signature`、`contract.acceptance_decision`、`contract.company_acceptance`、`contract.contract`、`contract.contract_service`、`contract.entitlement`、`kyc.submission`、`kyc.suitability_assessment`、`aml.business_clearance`、`finance.payment`。`longhao_m02` 對這些表已有 `SELECT`：`contract` 為其自有 schema，其餘由 `0004_database_roles.sql` 授予。本提案未擴大任何跨域權限。

`matches_payment`（L397–L416）另需核對 `finance.invoice` 與 `finance.invoice_line`，但 `longhao_m02` 對這兩表**沒有** `SELECT`（`0004` 在 `finance` 只授 `finance.payment`）。現行程式經 M14 repository 讀取付款與發票；接回時須沿用此路徑，不得假設 `longhao_m02` 可直接查詢。本提案不新增這項授權。

## 2. 交易界線、鎖序、冪等與重連恢復

### 2.1 建立申辦綁定（`create`）

`request_sha256` 為正規化 `(plan_id, handoff_id, preceding_contract_id)`（與 `service.py:185` 之 `fingerprint` 一致）之 SHA-256 十六進位小寫摘要（不含 `correlation_id`）。

單一交易建議順序（`SET LOCAL search_path = pg_catalog`、`SET LOCAL ROLE longhao_m02`、`SELECT set_config('app.tenant_id', $tenant, true)`）：

1. 確認或先寫入 `core.idempotency_record`（`operation = 'create_subscription_application'`，綁定 `tenant_id`、`actor_id`、`idempotency_key`、`request_sha256`）。
   - 若同鍵收據已存在：以完整鍵 `(tenant_id, actor_id, customer_id, idempotency_key)` 查 `contract.subscription_request`，`customer_id` 取自本次已認證的客戶。
     - 有請求列且 `request_sha256` 相同：讀回該列的 `application_id`（`replayed = true`）。
     - 有請求列但 `request_sha256` 不同：回傳 `409 idempotency_conflict`，不得修改既有列。
     - 收據存在但該客戶沒有請求列：同樣回傳 `409 idempotency_conflict`，不論摘要是否相同，且不得回傳或提及他人的申辦。
   - **不得**只憑 `core.idempotency_record` 摘要相同，就以 `receipt_id` 或 `(tenant_id, actor_id, idempotency_key)` 讀回申辦。摘要不含 `customer_id`，而重播沒有 `INSERT`，唯一鍵與觸發器都不會攔截。
   - 這比現行程式嚴格：現行鍵含 `customer_id`（`service.py:186`），同一 `actor_id` 可對不同客戶使用同一個鍵。`core.idempotency_record` 的唯一鍵 `(tenant_id, actor_id, operation, idempotency_key)` 不含客戶，因此持久化後不同客戶須使用不同的鍵；`UNIQUE (tenant_id, actor_id, idempotency_key)` 在寫入時維持同一規則。
2. 若本次帶 `handoff_id` 且 `contract.subscription_handoff` 已有 `(tenant_id, handoff_id)`：
   - **先核對客戶**：`subscription_handoff.customer_id` 不等於本次客戶時，立即回傳 `409 match_handoff_unavailable`（與 `_terms` 對非本人交接的回覆相同，`service.py:167–168`），不再比對條件，也不得透露該交接已被使用。現行 `handoffs` 鍵含 `customer_id`，他人的交接本來就查不到。
   - 客戶相符後，再核對既有 `customer.application` 與 `contract.subscription_application` 之 `(plan_id, preceding_contract_id)`。
   - 一致則依 `service.py:193–199` 寫入新的 `core.idempotency_record` 與 `contract.subscription_request` 並指向同一 `application_id`（`replayed = true`）。
   - 不一致則拒絕（`409 match_handoff_already_used`）。
   - 若 repository 漏做客戶核對，寫請求列時觸發器仍以 `23514` 拒絕並回滾；這是最後防線，不能取代上述檢查與回覆碼。
3. 透過 M01 既有命令建立或取回 `customer.application`（與本提案跨表時，須於同一資料庫交易完成，或以 `stable_key` 確保可重入）。`longhao_m02` 對該表只有讀取權，寫入仍由 M01 執行。
   - M01 會取回同客戶、同契約包、同意圖的既有草稿。若該申辦已有 `subscription_application`，比對 `(plan_id, handoff_id, preceding_contract_id)`：一致則略過步驟 4、5，只寫請求列；不一致則回傳 `409 subscription_draft_in_progress`（`service.py:214–217`）。
   - 若尚未綁定，寫入前仍須核對草稿的 `service_selections` 與 `preceding_contract_id` 等於本次條件（`service.py:219–221`），並核對每筆組合與服務選擇的 `offer_version` 相同（`_terms`，`service.py:175–180`）。資料庫只核對筆數。
4. 寫入 `contract.subscription_application`。
   - **並行交接競爭**：兩條獨立連線同時以同一 `(tenant_id, handoff_id)` 綁定不同 `application_id` 時，`uq_subscription_application_handoff`（與 `subscription_handoff` PK）序列化並只允許一筆成功；另一筆收到 `23505`（`unique_violation`）並回滾整個交易。落敗者須另開交易，從步驟 1 重讀：同鍵走重播，同交接走步驟 2，不得直接當作失敗回覆。
5. 若 `plan_id = 'model_signal'`，寫入 `contract.subscription_handoff`（`fk_subscription_application_handoff` 為 `DEFERRABLE INITIALLY DEFERRED`，若此步省略或失敗，於 `COMMIT` 觸發 `23503` 回滾整筆綁定）。
6. 寫入 `contract.subscription_request`（觸發器核對 `core.idempotency_record` 之 `operation`、`actor_id`、`idempotency_key`、`request_sha256` 及 `customer.application.customer_id` 一致性）。
7. **交易失敗不留部分綁定**：任一步驟拋錯或連線中斷，`core.idempotency_record`、`subscription_application`、`subscription_handoff` 與 `subscription_request` 一併回滾。

### 2.2 開通同步（`sync_active`）兩階段與未知狀態重連

本表故意**不使用** `core.touch_version()`（該共用觸發器要求 `NEW.id`，本表以複合主鍵 `(tenant_id, application_id)` 識別），改用專屬 `contract.guard_subscription_activation_sync_update()`：

1. **首次送出前（交易 A，commit 後才呼叫外部）**：
   - 以 `state = 'unknown'`、`submission_count = 1`、`first_submitted_at = now` 與租戶內唯一且不可變之 `sync_idempotency_key` 寫入 `contract.subscription_activation_sync`。
   - 插入觸發器核對 `contract.contract.status = 'effective'`，且每個 `entitlement_id` 為不重複 UUID、屬該契約且 `status = 'active'`。
   - Commit 成功後才呼叫外部 LegendFlow `submit()`（避免外部已收到但本地未記錄）。`INSERT` 收到 `23505` 的 worker 沒有送出權，只能查詢。
   - **保留後、送出前中斷**：該列仍為 `unknown`，外部可能從未收到。這與現行 `sync_active` 相同，系統只查詢、不自動重送；持續查無回執時須由人員與 LegendFlow 對帳，本提案不提供重送開關。
2. **結果未知後重連恢復（`lookup` 階段）**：
   - 服務重連後讀回 `state = 'unknown'` 列，取得原 `sync_idempotency_key` 與 `submission_count = 1`。
   - 現行 port 的 `lookup(tenant_id, application_id)` 以這兩個值為鍵，尚無 `sync_idempotency_key` 參數。母卡接入時，該鍵須能對應同一 `(tenant_id, application_id)`；正式 adapter 接受哪一種鍵，待外部契約確認。
   - **禁止第二次送出**：第二筆 `INSERT` 被 `PRIMARY KEY (tenant_id, application_id)` 與 `UNIQUE (tenant_id, sync_idempotency_key)`（`23505`）阻擋；對 `sync_idempotency_key`、`submission_count`、`entitlement_ids`、`portfolio_refs`、`first_submitted_at` 的 `UPDATE` 對 `longhao_m02` 由欄位級 `GRANT`（`42501`）阻擋，對具完整更新權限之主體亦由 `guard_subscription_activation_sync_update()`（`23514`）阻擋。
   - Worker 只能以原鍵呼叫 `lookup()`，並以 CAS `WHERE version = $expected` 更新 `lookup_count`（不可遞減）與 `last_checked_at`。
3. **收到回執轉終態（交易 B）**：
   - 核驗回執符合 `application_id`、`receipt_ref`、`adapter`、`entitlement_ids`、`portfolio_refs`、`received_at`（`CHECK` 與觸發器亦驗證鍵值與陣列順序完全一致，缺鍵即拒）後，以 CAS `WHERE version = $expected` 更新為 `state = 'acknowledged'`。
   - 進入 `acknowledged` 後為終態不可變：任何再次 `UPDATE` 均由觸發器以 `23514` 拒絕；`DELETE` 由無權限（`42501`）與 `core.reject_evidence_mutation()`（`23514`）雙重拒絕。

### 2.3 租戶隔離與最小權限

比照 [decision/persistence.sql](../decision/persistence.sql) 與 [pricing/quote-lifecycle.sql](../pricing/quote-lifecycle.sql)：

- 四張表皆啟用 `ENABLE ROW LEVEL SECURITY` 與 `FORCE ROW LEVEL SECURITY`，政策比對 `tenant_id = core.current_tenant_id()`（`USING` 與 `WITH CHECK`）。未設定 `app.tenant_id` 時 `SELECT` 固定 0 列、`INSERT` 固定遭 `42501` 拒絕。
- `REVOKE ALL ... FROM PUBLIC`。
- `longhao_m02`：三張綁定／請求／交接表僅 `SELECT, INSERT`；`subscription_activation_sync` 僅 `SELECT, INSERT` 與白名單欄位級 `UPDATE (version, state, lookup_count, last_checked_at, receipt_ref, receipt_received_at, adapter_name, receipt_payload, updated_at)`；四張表均**無 DELETE**。
- `longhao_audit`：四張表僅 `SELECT`。

## 3. UX5-PRICING 報價接受與申辦的交接欄位及後續寫入順序

對照 [quote-lifecycle.sql](../pricing/quote-lifecycle.sql)、[quote-transactions.md](../pricing/quote-transactions.md)、[quote-http-contract.md](../pricing/quote-http-contract.md) 與 [quotes.py](../../../../apps/api/src/modules/pricing/quotes.py)（`AcceptedQuote`、`QuoteVersion`、`FixedTerms`、`VerifiedReview`、`VerifiedReceipt`）。

### 3.1 交接欄位對照表

| `UX5-PRICING` 來源欄位 | 型別 | 交接至 `UX5-SUBSCRIPTION` 之對應／用途 | 權威來源與核對規則 |
|---|---|---|---|
| `snapshot.tenant_id` | `uuid` | `customer.application.tenant_id`、`subscription_application.tenant_id` | 伺服器認證租戶，禁用請求本文自報 |
| `snapshot.quote_id` | `uuid` | 後續 `subscription_quote_handoff.quote_id`（參照 `contract.quote(tenant_id, id)`） | 同一租戶＋報價＋條件版唯一消費 |
| `Quote.version`（`aggregate_version`） | `integer` | `quote_aggregate_version`（CAS 核對 `contract.quote.version`） | 須經 `QuoteCommands.accepted_for_application(expected_version, now, policy)` 即時重查 |
| `snapshot.number` | `integer` | `quote_number` | 固定條件版號，與 `quote_history(tenant_id, quote_id, aggregate_version)` 一致 |
| `snapshot.digest` | `char(64)` | `quote_digest` | 鎖定客戶、商機、政策與所有固定條件；須等於 `quote_history.digest` |
| `snapshot.customer_id` | `uuid` | `customer.application.customer_id` | 須與當前申辦會員一致 |
| `snapshot.opportunity_id` | `uuid` | 溯源鍵（不複製到 `subscription_application`） | 參照 `crm.opportunity(tenant_id, id)` |
| `snapshot.preceding_contract_id` | `uuid` | `customer.application.preceding_contract_id` | 參照 `contract.contract(tenant_id, id)`，核對原約歸屬 |
| `terms.relationship` | `'parallel'\|'replace'\|'next_term'` | 決定契約關係（並行／取代／下期切換），不直接覆蓋原約 | 仍須客戶同意與生效日檢核 |
| `terms.package_version_id` | `uuid` | `customer.application.package_version_id` | 核對同租戶已核准契約包 |
| `terms.service_scope` | `text` | 契約服務範圍說明；`service_selections` 沒有此欄 | 須與報價版本一致，不得以方案預設文字取代 |
| `terms.service_code` / `offer_version` / `tax_mapping_version` | `text` | `customer.application.service_selections[0]` | 由服務端組裝，禁止前端回填 |
| `terms.amount` / `currency` / `billing_interval` | `numeric(string)` / `ISO-4217` / `month\|year\|one_time` | `service_selections[0].quoted_price`、`billing_interval` | 固定金額十進位字串，不以投資獲利百分比計費 |
| `terms.service_start` / `service_end` | `date` | 契約服務期間約束輸入 | 檢核與原約是否有空窗或重疊 |
| `terms.start_condition` / `withdrawal_condition` | `text` | 契約說明與撤回條件引用 | 須與對客預覽版一致 |
| `terms.valid_from` / `valid_until` | `timestamptz`（UTC） | 報價有效期重查 | 過期或尚未生效不得消費 |
| `snapshot.policy`（`version`, `evidence_id`） | `VerifiedPolicy`（不可為 `None`） | 現行政策有效性重查 | `None` 代表僅內部試算，禁止進入正式申辦 |
| `approval.evidence_id` | `text` | `contract.quote_evidence_binding`（`operation='decide_quote'`） | 核決人異人核准證據，僅引用 ID |
| `consent.evidence_id` | `text` | `contract.quote_evidence_binding`（`operation='receive_quote_receipt'`） | 客戶明確 `accepted` 回執，不含 `read`/`delivered`/`unknown` |
| `approval.quote_digest`、`consent.quote_digest`、`consent.approval_id` | `char(64)` / `text` | 不另存；消費時核對 | 兩份摘要須等於 `snapshot.digest`，回執須指向同一筆核准 |

> **為何本提案 SQL 尚未宣告對 `contract.quote` 之 FK**：`database/proposals/ux-v5/pricing/quote-lifecycle.sql` 仍屬未編號提案，且本卡明定不得修改 `PRICING` 檔案。待 steward 為兩份提案分配正式 migration 編號後，應以獨立增量新增 `contract.subscription_quote_handoff(tenant_id, quote_id, quote_number, quote_aggregate_version, quote_digest, application_id, approval_evidence_id, consent_evidence_id, ...)`，設 `PRIMARY KEY (tenant_id, quote_id, quote_number)`、`UNIQUE (tenant_id, application_id)` 及複合 FK 指向 `contract.quote_history(tenant_id, quote_id, aggregate_version)` 與 `contract.subscription_application(tenant_id, application_id)`。

### 3.2 `apps/api/src/modules/subscriptions/` 後續寫入順序

為避免 `UX5-SUBSCRIPTION` 與 `UX5-PRICING` 同時改寫 `subscriptions` 聚合造成衝突，合併後請依下列嚴格順序執行：

1. **Steward 正式化 migration**：確認 `quote-lifecycle.sql` 與 `subscription-persistence.sql` 無物件／索引衝突（本卡測試已於同一拋棄式 PG16 庫驗證並存套用），分配正式編號並補齊 `contract.subscription_quote_handoff` 連結表。
2. **`UX5-SUBSCRIPTION` 實作 repository 替換四個字典**：先於 `apps/api/src/modules/subscriptions/` 實作 `PostgresSubscriptionRepository`（遵循本契約交易、鎖序、CAS 與 `unknown -> acknowledged` 兩階段送出），完整替換 `records`、`requests`、`handoffs`、`sync` 四個記憶體字典並補齊服務重啟復原整合測試。
3. **`UX5-SUBSCRIPTION` W05 + `UX5-PRICING` W05 接上報價接受消費**：在上述持久化 repository 上新增報價接受消費命令：
   - 交易內重新呼叫 `QuoteCommands.accepted_for_application` 核對最新狀態、政策與核決／回執證據；
   - 以 `(tenant_id, quote_id, quote_number)` 唯一綁定至單一 `customer.application`，重複消費重讀原申辦，錯版或已過期直接回 `409`；
   - 嚴禁前端回填金額、`accepted` 或另開第二條申辦路徑；
   - 客簽、KYC、適合度、AML、公司承接、收款、契約生效與權益仍各自把關，報價接受本身不建約、不扣款、不開權益。

## 4. 待定項目與回退界線

- `subscription_application.plan_id` 只收現行三種方案。報價可帶其他 `service_code`、價格與 `one_time` 週期，`guard_terms` 也只認固定方案條件。報價申辦要對應既有方案，還是另設來源類型，須由母卡在 §3.2 步驟 3 前決定，再以增量調整約束。
- `core.idempotency_record` 與 `contract.subscription_request` 之收據保存期與清理排程仍待公司政策核定（TBD）；核定前禁止刪除重用。
- 正式環境之 LegendFlow 訂閱開通 adapter、認證與監控告警待外部契約測試通過後啟用；本提案測試僅使用合成資料與 `SyntheticLegendFlow`。
- 若需回退本提案，**僅空白且未使用**之四張新表與相關索引／觸發器可依相反順序撤銷；已寫入申辦綁定、交接或未知同步列者，須保留原鍵與證據對帳後處置。
- 本案未修改任何現役資料庫、未宣告服務已可重啟復原，亦未執行外部部署。
