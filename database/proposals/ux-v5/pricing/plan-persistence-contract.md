# UX5-PRICING-DEV-14 服務方案儲存契約提案

供 [UX5-PRICING](../../../../project/ux-v5-workpackets/UX5-PRICING.md) W01（S13.1、UC-13-A）接回，承接[方案版本契約](plan-version-contract.md)「尚缺的接線」的儲存一列。基準 `origin/dev@16cd38f4`。交付 [plan-versions.sql](plan-versions.sql) 與 [plan_repository.py](../../../../apps/api/src/modules/pricing/plan_repository.py)，[實測紀錄](../../../../tests/modules/pricing/ux5-plan-persistence.md)分開列。資料表、事件與角色仍是提案，正式 migration、事件登錄與 RBAC 都沒有改。目前沒有呼叫端。

## 資料表

| 物件（`contract` schema） | 內容 | 可寫入 |
|---|---|---|
| `service_plan` | 方案主檔與目前版本號，供 CAS。延遲外鍵保證提交時一定有該版的完整狀態 | 新增，更新 `updated_at` |
| `service_plan_history` | 每個命令一列，保存當時的完整 `Plan`：全部版本、成本、四項核定依據、核決與暫停。另存操作人、操作與時間 | 只新增 |
| `service_plan_version` | 送審時凍結的版本摘要與 `(service_code, offer_version)` | 只新增 |
| `service_plan_decision` | 核決、退回、暫停、恢復各一列，以外鍵指向凍結的版本摘要 | 只新增 |

- 後三表用 `core.reject_evidence_mutation()` 擋下 UPDATE 與 DELETE，四表都強制 RLS。
- 追查生效版本的核准：`service_plan_version` 以摘要連到 `action='approve'` 的 `service_plan_decision`，再連到同一 `aggregate_version` 的歷史與操作人。
- `(tenant_id, service_code, offer_version)` 在**送審時**才跨方案占用。草案仍可改名，因此兩份草案可暫時同名，後送審者收到 409 `PLAN_OFFER_VERSION_TAKEN`，改名後可再送。退回的版本仍占用原名，與 `plans.py` 不得重用同名的規則一致。
- 同一核決原件在租戶內只能用一次，另一方案引用時回 409 `PLAN_EVIDENCE_REUSED`。
- 命令鍵使用獨立的部分唯一索引 `uq_pricing_plan_command_key`，在七個方案操作之間以租戶唯一。

### 與報價提案的關係

`quote-lifecycle.sql` 建立 `quote`、`quote_evidence_binding`、`quote_history` 與 `uq_pricing_command_key`。兩份提案的表名、索引名與操作名都不重複，彼此沒有外鍵，各自只授權自己的表，先後套用皆可。報價與方案可使用相同的命令鍵而不互相影響。報價要引用哪一版方案，留待報價端接線時決定。

## 儲存介面

`plans.py` 沒有定義儲存介面，因此在 `plan_repository.py` 定義最小的一組：

| 介面 | 用途 |
|---|---|
| `PlanRepository.read(principal, plan_id)` | 唯讀交易。`load(version=None)` 取回目前或指定的 aggregate 版本，`history()` 列出歷程 |
| `PlanRepository.write(principal, cmd, apply)` | 寫入交易。`apply` 依序呼叫 `load()`、授權、`replay()`、一個 `Plan` 命令、`save(plan, status)` |

操作名為 `create`、`edit`、`revise`、`submit`、`decide`、`suspend`、`resume`，各加後綴 `_service_plan`，`aggregate_type` 為 `service_plan`。`decide` 只收核准與退回。

### 不重寫規則，也不接受拼接

上一張卡指出，`Plan` 載入時無法辨識繞過 `decide` 的資料，因此本層做兩件事：

1. **寫入前**以同一操作人、同一時間，在已存狀態上重跑該 `Plan` 命令。結果與要存的狀態不完全相同就回 409 `PLAN_HISTORY_CONFLICT`。改寫舊版、刪掉暫停、補簽較早的暫停、一次跨兩步都會被擋下。規則仍只在 `plans.py`。
2. **讀回時**把狀態與 `service_plan_version`、`service_plan_decision` 逐筆比對，不一致就回 503，不回傳內容。

因此命令處理端必須以 `str(principal.actor_id)` 作為製單人與送審人。核決證據的 `actor_id` 是否等於呼叫者，由處理端查核。

### 交易與錯誤

- 寫入為 SERIALIZABLE，讀取為 REPEATABLE READ READ ONLY。每次操作獨立連線，失敗時先關閉再重試或回報。
- 鎖序為命令鍵、方案主檔、歷史、版本或核決證據、租戶稽核鏈。序列化失敗與死結最多執行三次，每次都重跑整個 `apply`，包含授權。
- 同一交易寫入歷史、稽核、outbox 與收據。稽核鏈前筆雜湊由平台的 `AuditChain` 提供，M02 無權讀取稽核表。
- 重送已入庫的同一核決並換新鍵時，只留下該鍵的收據，不新增版本或事件。

| 情況 | 回應 | 呼叫端處理 |
|---|---|---|
| 同鍵同內容 | 原收據，`replayed=True` | 原收據是當時結果，現況須重新讀取 |
| 同鍵異內容、異人或異操作 | 409 `IDEMPOTENCY_PAYLOAD_CONFLICT` | 換新鍵 |
| 版本已前進 | 412 `STALE_AGGREGATE_VERSION` | 重新讀取。暫停若因此未入庫，須顯示「尚未暫停」並重新簽署 |
| 連線中斷、提交結果未知、重試用盡 | 503 `PLAN_PERSISTENCE_UNAVAILABLE` | **只能以原鍵重試**。換新鍵可能重複寫入 |
| 文字含 NUL 或不成對的代理字元 | 422 `PLAN_CONTENT_NOT_STORABLE` | 修正內容。`plans.py` 接受這類文字，但 PostgreSQL 無法保存 |

### 啟用條件

建構時即連線檢查，之後每筆交易再查一次，不符就回 503，沒有記憶體或 SQLite 備援：

- 登入者不是 superuser、沒有 BYPASSRLS、不是資料表擁有者，且屬於 `longhao_m02`。
- 切換到 `longhao_m02` 後，四張方案表與命令鍵、稽核、outbox 都具備所需權限與強制 RLS。
- 對證據表沒有 UPDATE、DELETE 或 TRUNCATE，對稽核表沒有 SELECT。

最後一項影響合併方式。[0004](../../../migrations/0004_database_roles.sql) 會把 `contract` 下既有的表整批授予 UPDATE。正式 migration 若把這些表建在該段授權之前，須先撤回 UPDATE，否則 repository 拒絕啟用。

## 事件提案

`pricing.service_plan_changed`，producer M02，aggregate_type `service_plan`，schema_version 1.0.0，classification `internal`。每次異動一筆，`sequence_no` 等於 aggregate 版本。payload 只含 `number`、`digest`、`status`，沒有金額、成本或容量。事件尚未登錄，核定前只留在 outbox，不得投遞。

## 套用與回復

- 由資料負責人分配 migration 編號，在 0004 之後整份單次套用。沒有舊資料可回填，`subscriptions` 的示範目錄不得匯入為已核准方案。
- `uq_pricing_plan_command_key` 建在共用的 `core.idempotency_record`，部署前須量測鎖定時間。收據保存期核定前，`expires_at` 使用 `infinity`。
- 回退時先停寫並停止消費事件，保留歷史、命令鍵與待送事件。只有未使用的空表可由負責人撤除。尚未演練正式回復。

## 接回原卡後的下一段

1. 方案命令處理端與 HTTP：權限、`Verified*` 原件查證、命令驗證，以及上表錯誤碼的對應。以暫停命令處理時，須先確認證據的 `action` 是 `suspend`。
2. S13.1 畫面與清單查詢。目前介面一次讀一個方案。
3. 依 `(service_code, offer_version)` 取回方案，供 `QuoteAuthority` 使用。`service_plan_version` 已有唯一索引可查。
4. 即時容量讀數與扣減。這裡只保存容量上限與核定依據，不保存已承接數，也不保留名額。
5. 報價接受的銜接仍等 UX5-SUBSCRIPTION。

## DEV-18 方案入口提案

前述「沒有呼叫端」是 DEV-14 當時的限制。現在 `compose_pricing` 同時取得
`plan_repository` 與 `plan_authority` 才註冊 `create_plan_router`。兩者只提供其一時拒絕組裝。
授權端以當前登入者、方案 UUID 及操作回應 `allowed`，另提供核定依據與條件原件
`content`、本人授權核決 `decision`、即時容量 `availability`。正式銷售的
`QuoteAuthority.plan` 必須指向同租戶同方案儲存與容量來源。不得用另一份價目表替代。

- `GET /api/v1/pricing/plans/{plan_id}` 回狀態版、條件版、摘要、條件、差異、歷程、承接狀態及 ETag。
- `POST /api/v1/pricing/plans/{plan_id}/{operation}` 僅接受 `PLAN_OPERATIONS`。
  create_service_plan、edit_service_plan、revise_service_plan 只傳 `terms_ref`，
  submit_service_plan 傳空物件，decide_service_plan、suspend_service_plan、resume_service_plan
  只傳 `evidence_id`，後三者另需主管權限。建立用 `If-Match: "0"`，後續用當前狀態版。
  每次傳 Idempotency-Key。建立及其重播回 201，其餘成功回 200，回狀態版、條件版、摘要、狀態及重播標頭。
- 保留原訂售與履約區分。暫停不需要即時容量，不中止已成立契約。正式 RBAC、
  方案條件編輯宿主、核決驗證與版本對照由平台整合，這裡不配置正式人員。

GET 不接受 body。已授權但查無方案的非建立操作回 404。送審缺項用
409 PLAN_CHANGE_INVALID 的 detail 列出來源欄位。條件來源讀取失敗回 503。
暫停與恢復依核決原件綁定的已核准版本回傳 number、digest 及 status，
version 仍是整體狀態版。即使另有未核定草案，容量來源亦須提供目標版的讀數，
不符時不可當作可承接。GET 仍以最新版本呈現編輯內容與歷程。
