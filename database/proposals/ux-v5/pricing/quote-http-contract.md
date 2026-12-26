# UX5-PRICING-DEV-4 固定報價 HTTP 契約提案

[UX5-PRICING W04／W05](../../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 S13.3 接回點。基準 `4de886ba6d58b46d3ca6f31f047a6c380a0c81aa`。[create_quote_router](../../../../apps/api/src/modules/pricing/http.py) 僅由[隔離測試](../../../../tests/modules/pricing/test_ux5_quote_http.py) 掛載。[實跑證據](../../../../tests/modules/pricing/ux5-quote-http.md)與 [DEV-3 交易提案](quote-transactions.md) 分開核對。下列路徑、識別碼格式和錯誤契約待整合負責人審定。

## 路徑與資料歸屬

共同路徑為 `/api/v1/pricing/quotes/{quote_id}`。識別碼採小寫連字號 UUID。建立時沿用同一個預先配置的 ID 以便重試，正式編號來源及其與機會的綁定需由伺服器提供。路徑值不授權任何人。所有操作重新呼叫 `runtime.authenticator.authenticate`。以下角色為 [QuoteCommands](../../../../apps/api/src/modules/pricing/commands.py) 現行最小要求，另查啟用狀態、身分類別與當下資源授權。

| 方法及後綴 | operation_id | 角色 | 必填輸入 | 成功 |
|---|---|---|---|---|
| POST 根路徑 | `create_quote` | sales，本人負責 | `If-Match: "0"`，opportunity_id、terms_ref | 201 |
| POST /revisions | `revise_quote` | sales，本人負責 | 最新版標頭，terms_ref | 200 |
| POST /decisions | `decide_quote` | sales_supervisor，異人核決 | 最新版標頭，evidence_id | 200 |
| POST /receipts | `receive_quote_receipt` | legendflow_adapter，限服務身分 | 最新版標頭，evidence_id | 200 |
| GET 根路徑 | `read_quote` | sales 限本人負責，或 sales_supervisor | 可選單一 query `version`，省略讀最新 | 200 |
| GET /preview | `preview_quote` | contract_operator | 只查目前可對客條件 | 200 |
| GET /acceptance | `check_accepted_quote` | contract_operator | 最新版標頭，重驗目前同意 | 200 |

- 最新版標頭為一個強 `If-Match`，例如 `"2"`。版本和歷史查詢只接受十進位 1 至 2147483647，無前導零。建立特例 `"0"` 表示尚無報價。每次 POST 另需唯一的 `Idempotency-Key` 標頭，使用平台的 `[A-Za-z0-9._:-]{8,128}`。
- POST 僅收 UTF-8 JSON 物件，單一 `application/json` 媒體類型，最多 1024 bytes。欄位恰為上表列出的引用，各值滿足 `[A-Za-z0-9._:-]{1,128}`。重複鍵、缺鍵、多鍵、null、數字、角色、金額、決定、verified 及內嵌原件均拒絕。GET 不收本文。除歷史版外不收查詢參數。
- 路由固定映射到 `Command(name, "fixed_quote", ...)`，僅呼叫 `QuoteCommands.execute`。伺服器產生追蹤 UUID。租戶內鍵綁定 actor、操作、目標、預期版與引用，追蹤 ID 不入指紋。授權重查在重播之前。原鍵同內容回原結果，回執可已過期，不能憑此啟動申辦。
- `QuoteAuthority` 注入命令層。正式組裝需查操作用途、機會、客戶、原約、核定文件、現行政策、容量、核決權和回執原件。缺少可用服務端來源時傳 `commands=None`，已認證請求回 503。現行政策查無核定時仍依 DEV-3 僅供試算。不得預設核准或從請求建立 Verified 物件。/receipts 為本平台內部服務操作，外部驗簽、送達文件及本人決定須另由可信 adapter 核對。
- **DEV-17 補充（G12 期間銜接提示）**：`QuoteScope` 新增選填 `preceding_service_end: date | datetime | None = None`，須由伺服器自可信的 M02 有效契約（`service_windows` 最晚 `ends_at`）提供，拒絕呼叫端於請求本文自報。具時區 `datetime` 正規化為 UTC 日曆日（對齊 `contracts_entitlements` 半開區間 `[starts_at, ends_at)`），naive `datetime` 與非日期型別拒絕。`commands.py` 與 `quotes.py` 統一透過 `assess_period_conflict` 計算，未核定前不新增硬性核准禁令。

## 回應與錯誤

- 寫入回 `quote_id, version, number, digest, status` 及 `Idempotency-Replayed`。version 是報價狀態版，number 是固定條件版。寫入與內部讀取回傳狀態版 ETag。歷史回 `quote_id, version, number, digest, review, reason, withdrawn, receipts`，若為 `replace`／`next_term` 且與原約迄日重疊、留空窗或來源不可得（`status != "aligned"`），另帶選填 `period_conflict` 物件：`{status: "overlap"|"break"|"unknown", relationship: "replace"|"next_term", preceding_service_end: date|null, service_start: date, affected_start: date|null, affected_end: date|null, affected_days: int|null, fee_impact: "pending_approval"}`。`parallel` 與正確銜接（`aligned`）省略該欄以避免誤報。review 與 reason 可空，receipts 僅列觀察結果。此內部投影不得用於送客。
- 預覽僅回 `QuoteCommands.preview` 的 `quote_id, version, service_code, service_scope, fixed_price, billing_interval, relationship, service_start, service_end, start_condition, withdrawal_condition, valid_from, valid_until`。fixed_price 為十進位字串 amount 及 currency。這裡 version 是條件版，無狀態版 ETag。有效時間沿用領域 UTC ISO 8601（+00:00），正式登錄時需與平台 Z 格式對齊。對客文案仍需上游核定。
- 接受重查只回 `quote_id, version, accepted`，後者取決於 `accepted_for_application` 是否有當前證據。回應不含核決、回執原件或可消耗憑證。這項查詢不保留權益或費用。
- 沿用共享 `PlatformError` → Problem，回應 `Cache-Control: no-store`、`X-Correlation-Id`。自報 tenant 由既有認證器拒絕（合成環境 400），未認證或重複 Authorization 401，角色、職責分離或未驗原件 403，不可見 404。鍵衝突、過期／錯版原件、預覽不可用 409，CAS 過時 412，媒體類型不符 415，格式或引用不符 422，缺必要標頭 428。未知回執依既有命令記為 unknown，須查原件。

## 交整合負責人接線

1. 在 [app.py](../../../../apps/api/src/longhao_platform/app.py) 的 runtime／M02 組裝處提供正式權威與持久化實作。經 `runtime.include_router` 登錄一次，由 [http.py](../../../../apps/api/src/longhao_platform/http.py) 的 `create_app` 掛 `/api/v1`，沿用 capability gate、追蹤及錯誤處理。核對開發 middleware 對非讀取請求的 `world.tick()`，勿因查證推進無關工作。現有 `install_subscriptions` 保留原職責。
2. 在 [api/build_contracts.py](../../../../api/build_contracts.py) 的 M02 訂閱區新增上表七個 op 及封閉 schema，四個 POST 設 CAS、冪等，/receipts 使用 serviceBearer，其餘 staffBearer。建立專用 `If-Match` 零版參數，調整產生器的 CAS 參數選擇，避免重複或放寬其他操作。/acceptance 另列必填 IfMatch，/preview 設 etag=False。補局部 415 Problem 及相應負例，避免改變其他操作預設錯誤集合。同步重建 OpenAPI、operation-catalog、schema-index、fixtures，交叉核對 RBAC、投影、adapter ports、事件 registry 與 SDK。
3. 依 DEV-3 提案先驗正式 PG migration、租戶 RLS、CAS、鍵唯一性、audit／outbox 同交易、故障回滾和復原，再登錄及消費 `pricing.quote_changed`。目前 SQLite 僅留 pending，未投遞。
4. 由 UC-04 在建立或連接原申辦的交易內，重新取得目前報價、核定文件、客戶同意與前約歸屬，按租戶、報價、條件版唯一消費。核對 `Subscriptions.create`、`_terms`、`guard_terms`，不得讓前端回填 accepted、金額或另開第二條申辦路徑。客簽、盡調、公司承接、款項、契約生效及權益仍各自把關。接回 S13.3 及 accepted_quote → effective_contract → earned_revenue → contribution 追蹤。
5. 本增量未掛載、未改正式契約、資料表或外部專案。回退時移除隔離掛載與本轉接層，保留既有原件、報價歷史、鍵與待送事件。實際角色、授權帶、時效、服務容量、前約處置和對客內容均待核定。

## DEV-18 定價增量提案

以下補充原投影。共用 OpenAPI、事件、RBAC、註冊與 migration 尚待 steward 整合。

- 內部 GET 增加即時 status、changes、delivery_requested、clarifications。
  changes 列相對上版固定條件的差異欄位。退回後不接受原條件重新提交。
  拒絕另列 customer_reason，null 表示未提供。reason 專供內部核決。
  舊版或逾期的已驗證接受原件保留在澄清紀錄，回覆仍為拒絕，禁止將原件改綁新版。
- POST `/api/v1/pricing/quotes/{quote_id}/send` 使用最新狀態版 If-Match、
  Idempotency-Key 與單一 digest，由 contract_operator 和即時原案授權共同把關。
  以現行 VerifiedPolicy 的版本、適用服務及有效期間重查。未核定只能內部試算。
  200 delivery_requested 表示已記錄送出請求。M02 outbox 消費者以原版本及授權身份
  呼叫 `delivery_request`，送前重驗方案、容量與預覽。只給 adapter 固定文件、收件者與
  去重摘要。已登記嘗試後只可 lookup，未知時禁止另送。原始事件仍須由服務身分以
  /receipts 查驗後登錄。未接上 LegendFlow 或啟用外部傳送。
- 來源端需提供 `sale_rights(scope, terms)`，回傳當前 CRM 可聯絡決定及有效契約的服務代碼集合。
  相同服務不能並行新增。跨業務同客戶同服務若已有拒絕，需有權威端明確解除的
  `QuoteScope.cleared_refusals` 原件識別才可再提案，預設空集合。不得由 HTTP 指定。
- UC-04 透過 `subscription_progress` 以租戶、客戶、原機會、報價 ID 及 digest
  解析申辦，再用 `progress(tenant, application_id, customer=...)` 查詢。
  已接受的 /acceptance 可增加 application_conditions 與 contract_impact。
  內部 GET 顯示未成立條件，已撤回另列契約影響。未接線時保留既有接受查詢，
  查無申辦標 application，資料不符或讀取失敗標 unknown。不可由回應創建契約、
  帳款或權益。G9、G10、G15 分別待 SUBSCRIPTION、LEDGER、OPPORTUNITY 完成交付。
- `quote-lifecycle.sql` 是新庫提案。既有庫須由 steward 在切換前擴充操作檢查及唯一索引，
  建立 pricing_journal、RLS 和不可變更保護。journal 依租戶、資源、種類及版本追加，
  保留原件與去重指紋。PG 同交易寫 core.audit_event 和 core.outbox，事件
  pricing.assessment、pricing.clarification、pricing.delivery 僅含識別、版本與追蹤資訊。
  發送請求沿用 pricing.quote_changed。未登錄正式事件或套用正式 migration。

同一業務授權檢查適用於預覽及接受查詢。sale_rights 只接受布林值與 frozenset 服務代碼，
cleared_refusals 是 frozenset 原件識別。舊版、已撤回或過期的接受原件經驗證後回 409，
另存首次核准的狀態版及收到時的報價版，不推進報價。原傳送若已有預約紀錄，
recover 依該紀錄的狀態版查原 digest，即使之後已有回執也不再次傳送。

PG journal 限正版本、三種事件、64 位小寫十六進位指紋及同租戶 actor。
零列保留結果重新開啟交易，最多三次。SQLite 合成庫依種類分開版本索引，
同交易寫入 journal、quote_audit、quote_outbox。需新建本機合成測試庫，
既有測試檔不會自動變更 schema。此提案不遷移任何正式資料。
