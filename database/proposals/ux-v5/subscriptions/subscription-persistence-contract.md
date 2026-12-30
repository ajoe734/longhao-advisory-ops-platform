# UX5-SUBSCRIPTION-DEV-5 申辦綁定與開通同步 PostgreSQL 儲存契約提案

本文件屬 [UX5-SUBSCRIPTION](../../../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 之獨立開發子卡 `UX5-SUBSCRIPTION-DEV-5` 交付物。對應 SQL 提案見 [subscription-persistence.sql](subscription-persistence.sql)，拋棄式 PostgreSQL 16 實跑驗證與證據見 [test_ux5_subscription_persistence.py](../../../../tests/diagnostics/test_ux5_subscription_persistence.py) 與 [ux5-subscription-persistence.md](../../../../tests/diagnostics/ux5-subscription-persistence.md)。

> **範圍與接回邊界**：本案**只驗證儲存結構、約束、觸發器、RLS 與並行交易行為**，未修改 `apps/api/src/modules/subscriptions/`、`PRICING` 檔案、共用畫面、正式 migration 或契約產生檔。本案**不宣稱**現行 `Subscriptions` 服務已具備重啟復原能力；母卡 `UX5-SUBSCRIPTION` 之相依項與最終驗收不變。

## 1. 現行記憶體狀態與資料表逐欄對照

對照 [service.py](../../../../apps/api/src/modules/subscriptions/service.py) 之 `Selection`、`Subscriptions.__init__`、`create`、`progress`、`sync_active`、`_confirm` 與 `retry_activation`（`d9f058cf`），六個字典的鍵、值與不變條件映射如下。程式位置以 symbol 標示，不寫行號。既有事實一律以複合外鍵參照，**不複製第二份事實**。

### 1.1 狀態總覽

| 現行字典（`service.py`） | 記憶體鍵 → 值 | 提案資料表 | 主鍵／唯一鍵 | 既有資料參照（不複製） |
|---|---|---|---|---|
| `self.records` | `(tenant_id, application_id) -> Selection` | `contract.subscription_application` | PK `(tenant_id, application_id)`；部分唯一 `(tenant_id, handoff_id) WHERE handoff_id IS NOT NULL` | `customer.application(tenant_id, id)` 提供 `customer_id`、`package_version_id`、`service_selections`、`preceding_contract_id`、`status`、`version` |
| `self.replaced` | `(tenant_id, application_id) -> (Selection, ...)`，依序為每次改版前的內容 | `contract.subscription_revision`；所有版本由唯讀檢視 `contract.subscription_terms` 讀取，最大 `revision` 為目前版本 | PK `(tenant_id, application_id, revision)`，`revision` 自 2 起連續 | `contract.subscription_application(tenant_id, application_id)`、`contract.package_version(tenant_id, id)`；`customer.application` 只留目前條件，因此每列另存被取代的契約包與服務選擇 |
| `self.handoffs` | `(tenant_id, customer_id, handoff_id) -> application_id` | `contract.subscription_handoff` | PK `(tenant_id, handoff_id)`；UNIQUE `(tenant_id, handoff_id, application_id)`。同一申辦的每個版本各有交接，故不以申辦唯一 | `customer.customer(tenant_id, id)`、`contract.subscription_application(tenant_id, application_id)`；`customer_id` 經觸發器核對與 `customer.application.customer_id` 一致 |
| `self.requests` | `(tenant_id, actor_id, customer_id, key) -> ((plan_id, handoff_id, preceding_contract_id), application_id)` | `contract.subscription_request` | PK `(tenant_id, actor_id, customer_id, idempotency_key)`；UNIQUE `(tenant_id, receipt_id)`；UNIQUE `(tenant_id, actor_id, idempotency_key)` | `core.idempotency_record(tenant_id, id)`（`operation` 為 `create_subscription_application` 或 `revise_subscription_application`）、`core.actor(tenant_id, id)`、`customer.customer(tenant_id, id)`、`contract.subscription_application(tenant_id, application_id)` |
| `self.activations` | `(tenant_id, application_id, entitlement_ids) -> {"state", "command", "submitted_at"?, "last_checked_at", "next_check_at", "escalation_required_at"?, "receipt"?, "backfilled_at"?, "retried_at"?, "not_executed_ref"?}` | `contract.subscription_activation_sync`；其中 `retried_at`、`not_executed_ref` 取自 `contract.subscription_activation_retry` | PK `(tenant_id, application_id, sync_idempotency_key)`；UNIQUE `(tenant_id, application_id, entitlement_ids)` 及 `(tenant_id, sync_idempotency_key)` | `contract.subscription_application(tenant_id, application_id)`；插入時觸發器核對 `contract.contract` 為 `effective` 且每個 `entitlement_id` 屬該契約且為 `active` |
| `self.sync_retries` | `(tenant_id, actor_id, key) -> (tenant_id, application_id, entitlement_ids)` | `contract.subscription_activation_retry` | PK `(tenant_id, actor_id, idempotency_key)`；UNIQUE `(tenant_id, receipt_id)`；UNIQUE `(tenant_id, application_id, not_executed_ref)` | `core.idempotency_record(tenant_id, id)`（`operation = 'retry_subscription_activation'`）、`core.actor(tenant_id, id)`、`contract.subscription_activation_sync(tenant_id, application_id, sync_idempotency_key)` |

### 1.2 `Selection` 逐欄對照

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

> **`terms_sha256` 為何必要**：現行 `Selection` 保存一份凍結副本，`guard_terms` 才能在客戶簽署與公司承接前發現申辦條件已變。改為參照後，若 repository 直接以同一列比對自己，這項檢查會恆為真。因此 repository 組回 `Selection` 時必須先比對摘要，不符即拒絕，不得以現行列值當作原條件。M01 的 `revise_application` 會更新 `service_selections`，因此須與最大 `revision` 的摘要比對，見 2.1.1。

### 1.3 `sync`、回執與重送逐欄對照

| 現行欄位 | 儲存欄位 | 不變條件／資料庫保護 |
|---|---|---|
| 鍵 `(tenant_id, application_id, entitlement_ids)` | 唯一鍵同左，權益 UUID 一律小寫遞增 | 每筆申辦每組權益至多一列；兩個 worker 同時保留送出權時只有一筆成功 |
| `state` | `state` | `pending`（首次查詢無回應）、`unknown` 或 `acknowledged`。`stopped` 是 `_activation` 依權益狀態算出的顯示值，不儲存 |
| `command[0]`（送出的權益） | `entitlement_ids` | 不重複、屬該生效契約且為 `active`，筆數等於 `service_selections`（同 `_active_ids`，部分啟用不得送出）；寫入後不可變 |
| `command[1]`（送出的組合） | `portfolio_refs` | `model_signal` 須等於綁定組合依碼位排序的結果；`standard_member` 恰一筆共用模型；`dedicated_member` 為 `[]`；寫入後不可變 |
| `submitted_at` | `first_submitted_at`、`submission_count` | 首次送出時間，寫入後不可變，重送也不改。先查到回執、從未送出時為空，且 `submission_count = 0`；回執內容不符時停在 `unknown`，同樣保留這個狀態 |
| `last_checked_at` | `last_checked_at` | 僅 `pending` 為空。來源最近一次有回應的時間；查詢失敗時不更新 |
| `next_check_at` | `next_check_at` | 必填，不可往回。可往後移的情況包括首次送出保留、到期查詢（資料庫時鐘已過原定時間）並已升級，或同一交易內有重送列。提早查詢不得延後計畫 |
| `escalation_required_at` | `escalation_required_at` | 首次到期仍未確認時寫入，不得早於原定查詢時間，並須同時排定下次查詢；寫入後不可清除或改寫，重送後仍保留 |
| `backfilled_at` | `backfilled_at` | 只能隨回執轉為 `acknowledged` 時寫入，之後不可改寫。空值表示回執由送出或重送直接取得；從未送出的列必須有值 |
| `retried_at`、`not_executed_ref` | `subscription_activation_retry` 最近一筆 `resent` 的同名欄位 | 兩者必同時存在。現行字典在第二次重送時覆蓋前一次，資料表每次新增一列，前一次證據不會遺失 |
| `sync_retries` 的鍵與值 | `subscription_activation_retry` 的 `actor_id`、`idempotency_key`、`application_id` | 只能新增，不可更新或刪除；收據的 `operation`、`actor_id`、鍵與摘要須相符 |
| `_audit_retry` 的 `result` | `subscription_activation_retry.result` | `resent` 必有 `not_executed_ref`；`receipt_backfilled` 不得有。原因碼與 `correlation_id` 只留在稽核事件，不重複保存 |
| `receipt.application_id` | `receipt_payload` | 須等於本列 `application_id` |
| `receipt.receipt_ref` | `receipt_ref`、`receipt_payload` | 兩者相等 |
| `receipt.entitlement_ids`、`receipt.portfolio_refs` | `receipt_payload` | 與送出內容及順序完全相同 |
| `receipt.received_at` | `receipt_received_at`、`receipt_payload` | 同一時刻且須帶時區 |
| `receipt.adapter` | `adapter_name`、`receipt_payload` | 兩者相等 |

回執缺任一鍵即拒絕；`pending` 和 `unknown` 列不得帶任何回執欄位。`sync_idempotency_key`、`submission_count` 與 `lookup_count` 是持久化新增欄位，現行字典沒有對應值。查詢間隔 `RECHECK_INTERVAL`（合成值 15 分鐘）由服務計算後寫入，資料庫沒有預設值；正式間隔仍為 TBD。

`_active_ids` 的其他條件仍由服務在寫入前判斷，資料庫不重複實作：付款條件為最新、權益在有效期間內、M02 各項把關通過，以及公司已核准該服務啟用。

### 1.4 `progress` 與 `sync_active` 其餘讀取參照

`progress`、`applications` 與 `sync_active` 除上述六表外，其餘狀態均讀自既有權威資料表：`contract.package_version`、`contract.customer_signature`、`contract.acceptance_decision`、`contract.company_acceptance`、`contract.contract`、`contract.contract_service`、`contract.entitlement`、`kyc.submission`、`kyc.suitability_assessment`、`aml.business_clearance`、`finance.payment`。`longhao_m02` 對這些表已有 `SELECT`：`contract` 為其自有 schema，其餘由 `0004_database_roles.sql` 授予。本提案未擴大任何跨域權限。

`matches_payment` 與 `renewed_periods_paid` 另需核對 `finance.invoice` 與 `finance.invoice_line`，`_refund` 與 `_payment` 另需 M14 退款紀錄，但 `longhao_m02` 對這些表**沒有** `SELECT`（`0004` 在 `finance` 只授 `finance.payment`）。現行程式經 M14 repository 讀取付款、發票與退款；接回時須沿用此路徑，不得假設 `longhao_m02` 可直接查詢。本提案不新增這項授權。

## 2. 交易界線、鎖序、冪等與重連恢復

### 2.1 建立申辦綁定（`create`）

`request_sha256` 為正規化 `(plan_id, handoff_id, preceding_contract_id)`（與 `create` 之 `fingerprint` 一致）之 SHA-256 十六進位小寫摘要（不含 `correlation_id`）。

單一交易建議順序（`SET LOCAL search_path = pg_catalog`、`SET LOCAL ROLE longhao_m02`、`SELECT set_config('app.tenant_id', $tenant, true)`）：

1. 確認或先寫入 `core.idempotency_record`（`operation = 'create_subscription_application'`，綁定 `tenant_id`、`actor_id`、`idempotency_key`、`request_sha256`）。
   - 若同鍵收據已存在：以完整鍵 `(tenant_id, actor_id, customer_id, idempotency_key)` 查 `contract.subscription_request`，`customer_id` 取自本次已認證的客戶。
     - 有請求列且 `request_sha256` 相同：讀回該列的 `application_id`（`replayed = true`）。
     - 有請求列但 `request_sha256` 不同：回傳 `409 idempotency_conflict`，不得修改既有列。
     - 收據存在但該客戶沒有請求列：同樣回傳 `409 idempotency_conflict`，不論摘要是否相同，且不得回傳或提及他人的申辦。
   - **不得**只憑 `core.idempotency_record` 摘要相同，就以 `receipt_id` 或 `(tenant_id, actor_id, idempotency_key)` 讀回申辦。摘要不含 `customer_id`，而重播沒有 `INSERT`，唯一鍵與觸發器都不會攔截。
   - 這比現行程式嚴格：現行鍵含 `customer_id`（`create` 之 `request_key`），同一 `actor_id` 可對不同客戶使用同一個鍵。`core.idempotency_record` 的唯一鍵 `(tenant_id, actor_id, operation, idempotency_key)` 不含客戶，因此持久化後不同客戶須使用不同的鍵；`UNIQUE (tenant_id, actor_id, idempotency_key)` 在寫入時維持同一規則。
2. 若本次帶 `handoff_id` 且 `contract.subscription_handoff` 已有 `(tenant_id, handoff_id)`：
   - **先核對客戶**：`subscription_handoff.customer_id` 不等於本次客戶時，立即回傳 `409 match_handoff_unavailable`（與 `_terms` 對非本人交接的回覆相同），不再比對條件，也不得透露該交接已被使用。現行 `handoffs` 鍵含 `customer_id`，他人的交接本來就查不到。
   - 客戶相符後，再核對既有 `customer.application` 與 `contract.subscription_application` 之 `(plan_id, preceding_contract_id)`。
   - 一致則寫入新的 `core.idempotency_record` 與 `contract.subscription_request` 並指向同一 `application_id`（`replayed = true`）。
   - 不一致則拒絕（`409 match_handoff_already_used`）。
   - 若 repository 漏做客戶核對，寫請求列時觸發器仍以 `23514` 拒絕並回滾；這是最後防線，不能取代上述檢查與回覆碼。
3. 透過 M01 既有命令建立或取回 `customer.application`（與本提案跨表時，須於同一資料庫交易完成，或以 `stable_key` 確保可重入）。`longhao_m02` 對該表只有讀取權，寫入仍由 M01 執行。
   - M01 會取回同客戶、同契約包、同意圖的既有草稿。若該申辦已有 `subscription_application`，比對 `(plan_id, handoff_id, preceding_contract_id)`：一致則略過步驟 4、5，只寫請求列；不一致則回傳 `409 subscription_draft_in_progress`。
   - 若尚未綁定，寫入前仍須核對草稿的 `service_selections` 與 `preceding_contract_id` 等於本次條件，並核對每筆組合與服務選擇的 `offer_version` 相同（`_terms`）。資料庫只核對筆數。
4. 寫入 `contract.subscription_application`。
   - **並行交接競爭**：兩條獨立連線同時以同一 `(tenant_id, handoff_id)` 綁定不同 `application_id` 時，`uq_subscription_application_handoff`（與 `subscription_handoff` PK）序列化並只允許一筆成功；另一筆收到 `23505`（`unique_violation`）並回滾整個交易。落敗者須另開交易，從步驟 1 重讀：同鍵走重播，同交接走步驟 2，不得直接當作失敗回覆。
5. 若 `plan_id = 'model_signal'`，寫入 `contract.subscription_handoff`（`fk_subscription_application_handoff` 為 `DEFERRABLE INITIALLY DEFERRED`，若此步省略或失敗，於 `COMMIT` 觸發 `23503` 回滾整筆綁定）。
6. 寫入 `contract.subscription_request`（觸發器核對 `core.idempotency_record` 之 `operation`、`actor_id`、`idempotency_key`、`request_sha256` 及 `customer.application.customer_id` 一致性）。
7. **交易失敗不留部分綁定**：任一步驟拋錯或連線中斷，`core.idempotency_record`、`subscription_application`、`subscription_handoff` 與 `subscription_request` 一併回滾。

#### 2.1.1 原案改版（`revise`）

1. 同一交易內，先由 M01 以目前版本更新 `customer.application`（條件、`draft`、清除簽署與適合度引用），再新增 `subscription_revision`。沒有新交接的 `model_signal` 版本無法提交。
2. 觸發器要求申辦為 `draft`、`revision` 緊接前一版，且被取代的契約包與服務選擇算出的摘要等於前一版 `terms_sha256`。漏存或改寫前版內容會被拒絕。
3. 使用新的模型交接時一併新增 `subscription_handoff`；舊交接保留並仍指向原申辦。
4. 冪等收據的 `operation` 為 `revise_subscription_application`，指紋為 `(application_id, plan_id, handoff_id)`。
5. 並行改版：主鍵只讓一筆成立，落敗者收到 `23505`，應重讀後回 `412`。
6. 讀取端以 `subscription_terms` 最大 `revision` 組回 `Selection`。開通同步的插入觸發器也只核對這一版。

### 2.2 開通同步（`sync_active`）、排程與未知狀態重連

本表故意**不使用** `core.touch_version()`（該共用觸發器要求 `NEW.id`，本表以複合主鍵 `(tenant_id, application_id, sync_idempotency_key)` 識別），改用專屬 `contract.guard_subscription_activation_sync_update()`：

1. **第一次處理**：先以 `lookup()` 查原事件。來源沒有回應時保存 `pending`、完整事件範圍、原鍵及下次查詢時間。送出與已答查詢次數均為零，首次送出和最近回答時間留空。到期未答按步驟 2 升級，不可人工重送。
   - **首次取得回答**：已有 `pending` 列時，下列三種結果都使用完整主鍵、`state = 'pending'` 與 `version = $expected` 條件更新原列。異動前觸發器再次核對生效契約與當期權益。沒有更新到一列時須重讀，不得送出。保留既有升級時間，不得退回 `pending`。
   - **首次送出保留**：僅從 `pending` 轉為 `unknown` 且查無回執時填入 `first_submitted_at`，觸發器將 `submission_count` 設為 1。交易提交後才可送出，並由首次送出時間計算下一次查詢。
   - **已有相符回執**：以 `submission_count = 0`、`backfilled_at = now` 直接寫入 `acknowledged` 列，不送出。
   - **已有回執但內容不符**：以 `submission_count = 0` 寫入 `unknown` 列並排定下次查詢，不送出，由到期升級交人員查明。
   - **沒有回執**：在交易 A 以 `state = 'unknown'`、`submission_count = 1`、`first_submitted_at = now`、`next_check_at` 與租戶內唯一且不可變之 `sync_idempotency_key` 寫入，commit 成功後才呼叫外部 `submit()`。`INSERT` 收到 `23505` 的 worker 沒有送出權，只能查詢。
   - 插入觸發器核對 `contract.contract.status = 'effective'`，且每個 `entitlement_id` 為不重複 UUID、屬該契約且 `status = 'active'`，資料庫時間在有效期間內。
   - **保留後、送出前中斷**：該列仍為 `unknown`，外部可能從未收到。系統只查詢、不自動重送；到期後升級，由人員依 2.3 取得來源證據後重送。
2. **後續查詢**：依當期完整權益集合讀回 `unknown` 列，以完整主鍵及 `version = $expected` 更新，只呼叫 `lookup()`。
   - 來源有回應時更新 `last_checked_at` 並遞增 `lookup_count`（不可遞減）；來源失敗時兩者都不動。
   - 未到 `next_check_at`：不動 `next_check_at`。
   - 已到 `next_check_at` 仍未確認（含來源失敗）：同一次 `UPDATE` 寫入下次時間，`escalation_required_at` 為空時一併寫入。資料庫以自己的時鐘判斷是否到期；應用時鐘較快時會收到 `23514`，下一輪再處理即可。
   - 合成來源以 `(tenant_id, application_id, entitlement_ids)` 查詢、送出、確認未執行。事件編號由 `activation_ref` 以申辦及排序後權益摘要產生。正式 adapter 的冪等鍵仍待外部契約確認。續約時保留舊列與原回執，舊期未知也不重送。只將當期同步列投影至 `self.sync` 供既有讀者使用。
   - `sync_idempotency_key`、`submission_count`、`entitlement_ids`、`portfolio_refs` 不可變：`longhao_m02` 沒有欄位級 `UPDATE`（`42501`），具完整更新權限之主體亦由觸發器拒絕（`23514`）。離開 `pending` 後，觸發器禁止改寫 `first_submitted_at`。
3. **收到回執轉終態（交易 B）**：
   - 核驗回執符合 `application_id`、`receipt_ref`、`adapter`、`entitlement_ids`、`portfolio_refs`、`received_at`（`CHECK` 與觸發器亦驗證鍵值與陣列順序完全一致，缺鍵即拒）後，以 CAS 更新為 `state = 'acknowledged'`。
   - 回執由 `submit()` 直接回傳時 `backfilled_at` 留空；由 `lookup()` 查回時必須填入查回時間。資料庫只能在從未送出時強制這一點，已送出的列由 repository 負責填對。
   - `acknowledged` 為終態：任何再次 `UPDATE` 均由觸發器以 `23514` 拒絕；`DELETE` 由無權限（`42501`）與 `core.reject_evidence_mutation()`（`23514`）雙重拒絕。

### 2.3 人員恢復開通（`retry_activation`）

依 OpenAPI 的 IdempotencyKey 規則，`activation_retry_digest` 將路徑的 `application_id`、命令的 `reason_code` 與 `event_ref`（省略時用 JSON null）組成物件。依鍵名排序、緊湊 JSON、UTF-8、不轉義非 ASCII 字元計算 SHA-256，將小寫十六進位結果存入 `request_sha256`。追蹤用的 correlation ID 不參與摘要。

1. 先核對員工與契約作業員權限，再以 `(tenant_id, actor_id, idempotency_key)` 查 `contract.subscription_activation_retry`。摘要相同才回 `replayed = true`。摘要不同或舊紀錄無法核對時回 `409 idempotency_conflict`，保留原紀錄，禁止再次送出。合成 SQLite v2 可讀 v1，舊保留紀錄沒有原命令摘要，須查詢原開通結果。寫入 v2 後，舊讀取端不支援此格式。
2. 契約或權益失效回 `activation_not_recoverable`。依當期完整權益集合核對，沒有同步列回 `activation_not_submitted`，相符回執已確認回 `activation_already_confirmed`。
3. 在交易外呼叫 `lookup()` 與 `not_executed_ref()`。來源失敗回 `503`，不寫任何資料。
   - 沒有回執也沒有證據：回 `409 activation_result_unknown`。只更新 `last_checked_at` 與 `lookup_count` 並先 commit，不留收據或重送列，原鍵之後仍可使用。
   - **有證據**：在同一交易依序寫入 `core.idempotency_record`、`result = 'resent'` 的重送列、`sync` 列的 `last_checked_at` 與 `next_check_at`，以及稽核事件。commit 成功後才呼叫 `submit()`；其回執另以 2.2 步驟 3 保存，`backfilled_at` 留空。
   - **已有回執**：不符回 `activation_result_unknown`，相符才在同一交易寫入收據、`result = 'receipt_backfilled'` 的列與稽核事件，一併轉為 `acknowledged` 並填 `backfilled_at`。
4. 資料庫保護：
   - 重送列以相同租戶、申辦及 `sync_idempotency_key` 鎖住當期同步列，補登、查詢排程與重送證據只看該列，因此會等待正在保存的回執或另一個重送；取得鎖後若已是 `acknowledged` 即拒絕（`23514`）。
   - 原契約須仍為 `effective`，原送出的每項權益須仍為 `active`，否則拒絕（`23514`），重送不會恢復失效權益。
   - 同鍵並行：收據唯一鍵只讓一筆成立。不同鍵並行：`UNIQUE (tenant_id, application_id, not_executed_ref)` 讓同一份證據只能重送一次。落敗者收到 `23505`，**不得**呼叫 `submit()`，應另開交易從步驟 1 重讀。
   - `resent` 列若沒有在同一交易把 `next_check_at` 排到 `retried_at` 之後，`COMMIT` 時由延遲觸發器拒絕。否則下一輪查詢會以舊請求的到期時間誤升級。
5. **重送保留後、送出前中斷**：與首次送出相同，重送列已成立但外部可能沒收到。原證據已用過，須取得來源新的未執行證據才能再送。
6. 合成服務及資料庫都要求同一申辦每次未執行的證據編號不同。正式來源是否提供逐次唯一的編號，待外部契約確認（TBD）；未確認前不得以固定字串代替。

### 2.4 租戶隔離與最小權限

比照 [decision/persistence.sql](../decision/persistence.sql) 與 [pricing/quote-lifecycle.sql](../pricing/quote-lifecycle.sql)：

- 六張表皆啟用（`subscription_terms` 檢視以呼叫者權限執行，沿用同一政策） `ENABLE ROW LEVEL SECURITY` 與 `FORCE ROW LEVEL SECURITY`，政策比對 `tenant_id = core.current_tenant_id()`（`USING` 與 `WITH CHECK`）。未設定 `app.tenant_id` 時 `SELECT` 固定 0 列、`INSERT` 固定遭 `42501` 拒絕。
- `REVOKE ALL ... FROM PUBLIC`。
- `longhao_m02`：綁定、改版、交接、請求與重送五張表僅 `SELECT, INSERT`；`subscription_activation_sync` 僅 `SELECT, INSERT` 與白名單欄位級 `UPDATE (version, state, lookup_count, first_submitted_at, last_checked_at, next_check_at, escalation_required_at, backfilled_at, receipt_ref, receipt_received_at, adapter_name, receipt_payload, updated_at)`；五張表均**無 DELETE**。
- `longhao_audit`：六張表與檢視僅 `SELECT`。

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
2. **`UX5-SUBSCRIPTION` 實作 repository 替換六個字典**：先於 `apps/api/src/modules/subscriptions/` 實作 `PostgresSubscriptionRepository`（遵循本契約交易、鎖序、CAS、兩階段送出與重送），完整替換 `records`、`requests`、`handoffs`、`sync`、`sync_retries` 五個記憶體字典並補齊服務重啟復原整合測試。
3. **`UX5-SUBSCRIPTION` W05 + `UX5-PRICING` W05 接上報價接受消費**：在上述持久化 repository 上新增報價接受消費命令：
   - 交易內重新呼叫 `QuoteCommands.accepted_for_application` 核對最新狀態、政策與核決／回執證據；
   - 以 `(tenant_id, quote_id, quote_number)` 唯一綁定至單一 `customer.application`，重複消費重讀原申辦，錯版或已過期直接回 `409`；
   - 嚴禁前端回填金額、`accepted` 或另開第二條申辦路徑；
   - 客簽、KYC、適合度、AML、公司承接、收款、契約生效與權益仍各自把關，報價接受本身不建約、不扣款、不開權益。

## 4. 待定項目與回退界線

- `subscription_application.plan_id` 只收現行三種方案。報價可帶其他 `service_code`、價格與 `one_time` 週期，`guard_terms` 也只認固定方案條件。報價申辦要對應既有方案，還是另設來源類型，須由母卡在 §3.2 步驟 3 前決定，再以增量調整約束。
- `core.idempotency_record`、`contract.subscription_request` 與 `contract.subscription_activation_retry` 之收據及證據保存期與清理排程仍待公司政策核定（TBD）；核定前禁止刪除重用。查詢間隔、升級後的處理期限與通知對象同為 TBD。
- 簽署工作階段的重簽標記（`SignatureSession.signs_again`）與客戶資料退回工作（`company_return_correction`）屬 M02 契約模組既有資料，尚無 PostgreSQL repository，不在本提案內。
- 正式環境之 LegendFlow 訂閱開通 adapter、認證與監控告警待外部契約測試通過後啟用；本提案測試僅使用合成資料與 `SyntheticLegendFlow`。
- 若需回退本提案，**僅空白且未使用**之六張新表與相關索引／觸發器可依相反順序撤銷；已寫入申辦綁定、交接或未知同步列者，須保留原鍵與證據對帳後處置。
- 本案未修改任何現役資料庫、未宣告服務已可重啟復原，亦未執行外部部署。
