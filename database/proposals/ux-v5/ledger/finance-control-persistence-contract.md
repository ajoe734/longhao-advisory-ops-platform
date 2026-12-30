# M14 財務控制 PostgreSQL 儲存契約

UX5-LEDGER-DEV-9 交付，接回 [UX5-LEDGER](../../../../project/ux-v5-workpackets/UX5-LEDGER.md) W01 至 W05 的正式儲存部分。[補充 SQL](finance-control-persistence.sql) 仍是提案，供資料 steward 審核。[驗證紀錄](../../../../tests/diagnostics/ux5-finance-control-persistence.md)

**M14 已有 PostgreSQL repository，但預設組裝仍用記憶體。** UX5-LEDGER 依本契約實作 [postgres_repository.py](../../../../apps/api/src/modules/finance_control/postgres_repository.py)，由宿主設定 `runtime.m14_host` 時才啟用。[M14/001](../../M14/001_finance_control.sql) 與補充 SQL 仍是提案，尚未編入正式 migration，因此正式環境還不能啟用。[接線驗證](../../../../tests/modules/finance_control/ux5-finance-control-persistence.md)

套用順序為[正式 migrations](../../../migrations/)、M14/001、補充 SQL。缺少 M14/001 時補充 SQL 會中止，整筆回滾。

## StoreState 逐項對應

以 [repository.py](../../../../apps/api/src/modules/finance_control/repository.py) 的 `StoreState` 為準，共 37 項。狀態的意思如下：

- **沿用**：既有表已足夠。
- **沿用＋補充**：既有表加上本次的欄位、索引或附表。
- **補充**：本次新增資料表。
- **推導**：由其他表算出，不另存。
- **不保存**：現行程式沒有使用。

需要業務或資料 steward 決定的部分，在說明欄標為待核定，並彙整於[待核定](#待核定)。

### 業務資料

| 集合 | 狀態 | 資料表 | 說明 |
| --- | --- | --- | --- |
| `invoices` | 沿用＋補充 | `finance.invoice`、`finance.invoice_line` | 補 `invoice_type`。`paid_amount` 由已收款的 `finance.payment` 加總。必填的 `tax_profile_ref` 沒有來源欄位，取值待核定。 |
| `payments` | 沿用＋補充 | `finance.payment` | 補 `capture_evidence_asset_id` 與 `provider_intent_ref`。收款確認會換掉供應商參照，但結算檔仍可能使用原參照。 |
| `settlements` | 沿用＋補充 | `finance.settlement` | 補 `source_line` 原始行，以及同一供應商交易只能結算一次的唯一索引。原約束的鍵含批次號，換一個批次就能重複入帳。 |
| `settlement_imports` | 補充 | `finance.settlement_import` | 原本沒有資料表。同一供應商、批次號與檔案摘要只能匯入一次，被退回的檔案可重送。 |
| `reconciliation_items` | 沿用＋補充 | `finance.reconciliation_item` | 補 `owner_id`、`source_line`、`resolution_evidence_asset_id`。`source_type` 填 `settlement_import` 或 `payment_callback`，`source_ref` 填項目 ID。 |
| `service_schedules` | 沿用＋補充 | `finance.service_schedule` | 補 `invoice_line_id`，發票與幣別由發票行取得。日期存為 UTC 零時。 |
| `revenue_runs` | 沿用 | `finance.revenue_run` | 入選與例外排程存 M14/001 的 `calculation_detail`。`journal_ids` 由分錄來源推導。 |
| `revenue_recognitions` | 沿用 | `finance.revenue_recognition` | 批次須先改為 `posted`，才能寫入認列。 |
| `refunds` | 沿用＋補充 | `finance.refund`、`finance.refund_allocation` | 補試算摘要、分配快照、核准證據與供應商回執。分配補 `allocation_no`，因為兩筆分配可指向同一發票行，只靠 `invoice_line_ref` 無法還原。 |
| `refund_intents` | 補充 | `finance.refund_intent` | 見[退款意圖](#退款意圖)。 |
| `journals` | 沿用 | `finance.journal`、`finance.journal_line` | 依序寫入草稿、明細、過帳。已過帳的分錄不接受新明細。科目代碼照原樣保存，對照表待核定。 |
| `accounting_exports` | 沿用＋補充 | `finance.accounting_export` | 補 `currency` 與 `export_format`。 |
| `control_exceptions` | 沿用＋補充 | `finance.control_exception` | 補 `created_by`。 |
| `legal_holds` | 沿用＋補充 | `core.legal_hold`、`finance.legal_hold_case`、`finance.legal_hold_subject` | `core.legal_hold` 仍是生效依據，每個對象一列，解除時另加一列。它沒有授權證據、複核期限與分組，這些存新表。 |
| `evidence_exports` | 補充 | `finance.evidence_export` | 原本沒有資料表。清單存 `manifest`。 |
| `contracts` | 補充 | `finance.contract_snapshot` | 收入認列依 M14 已消費的契約事件判斷，須與 inbox 收據一起提交。直接讀 `contract.contract` 會得到尚未消費的狀態，也沒有終止時間與退款評估旗標。 |
| `approved_commission_runs` | 補充 | `finance.commission_notice` | M14 沒有 `commission.calculation_run` 的讀取權。同一批次的新事件覆寫舊內容，與現行程式相同。 |
| `commission_adjustment_receipts` | 補充 | `finance.commission_notice` | `commission.adjustment` 沒有退款 ID 與原受領人。 |
| `automation_runs` | 沿用＋補充 | `finance.reconciliation_automation_run` | M14/001 沒有授權 `longhao_m14`，本次補上。必填的 `requested_by` 沒有來源欄位。 |
| `automation_reviews` | 沿用＋補充 | `finance.reconciliation_automation_review` | 同樣補上授權。 |

### 收據、事件與工作

| 集合 | 狀態 | 資料表 | 說明 |
| --- | --- | --- | --- |
| `webhook_receipts` | 補充 | `finance.provider_callback_receipt` | `core.inbox` 必填 schema 版本、aggregate 版本與序號，供應商回呼沒有這些值。 |
| `inbox` | 沿用 | `core.inbox` | 從同租戶原事件補齊 schema 與聚合類型，核對聚合版本。 |
| `period_closes` | 補充 | `finance.period_close` | 按期別追加核准版本，保留原控制摘要與揭露。 |
| `period_corrections` | 補充 | `finance.period_correction` | 以原關帳版本及認列為依據，依版本更新更正申請。 |
| `renewal_notices` | 補充 | `finance.renewal_notice` | 每筆已套用的 M02 意願與收件紀錄一起追加。允許先於契約生效，不觸發扣款。缺件或契約版本不符時阻擋讀取，既有收件須先依原事件補齊。 |
| `outbox` | 沿用 | `core.outbox` | `next_attempt_at` 對應 `available_at`。 |
| `idempotency` | 沿用＋補充 | `core.idempotency_record`、`finance.command_response` | 共用表所有模組都可讀，只存定位資訊與狀態碼。原回應與原錯誤存 M14 私有表，用 `json` 保留欄位順序。`expires_at` 必填，保存期限待核定。 |
| `audit_events` | 沿用 | `core.audit_event` | M14 只能新增，不能讀取。`failed` 對應 `error`。分級對應待核定。 |
| `jobs` | 補充 | `finance.control_job` | `core.job_lease` 只有租約，沒有內容、重試次數與人工重啟原因。 |
| `control_exceptions_counter` | 不保存 | 無 | 沒有任何程式讀寫。 |

### 索引

這些集合都由唯一約束取代，不另存。

| 集合 | 狀態 | 唯一約束 | 說明 |
| --- | --- | --- | --- |
| `invoice_number_index` | 推導 | `finance.invoice (invoice_number)` | 既有。 |
| `payment_provider_index` | 推導 | `finance.payment (provider, provider_transaction_id)`、`(provider, provider_intent_ref)` | 後者為本次新增。查找時兩者都要比對。 |
| `settlement_provider_index` | 推導 | `finance.settlement (source_line ->> 'provider_transaction_ref')` | 本次新增。範圍與現行索引相同，不分供應商。 |
| `revenue_run_key_index` | 推導 | `finance.revenue_run (run_key)` | 既有。 |
| `recognition_key_index` | 推導 | `finance.revenue_recognition (recognition_key)` | 既有。 |
| `refund_idempotency_index` | 推導 | `finance.refund (idempotency_key)` | 既有。 |
| `journal_number_index` | 推導 | `finance.journal (journal_number)` | 既有。 |
| `journal_source_index` | 推導 | `finance.journal (source_type, source_id)` | 既有。 |
| `export_hash_index` | 推導 | `finance.accounting_export (destination, export_sha256)` | 既有。 |
| `exported_journal_index` | 推導 | `finance.accounting_export_journal (journal_id)` | 本次新增附表。`journal_ids` 是 JSON 陣列，擋不住兩筆匯出同時納入同一分錄。前一筆匯出失敗後才能改掛。 |

以上約束都含 `tenant_id`。

## 退款意圖

依[原意圖契約](../refund/original-intent-contract.md)保存，API 不變。

- 每租戶每個請求鍵一列，保存製單人、付款與原文。原文為 `text`，不重新序列化。資料庫自行計算 SHA-256 核對摘要，也核對原文內的付款 ID。
- 狀態只能由 `prepared` 改為 `accepted` 或 `returned` 一次，其他欄位不可改。
- 改為 `accepted` 時，必須已有同鍵退款，且付款、製單人與試算摘要都相同。改為 `returned` 時不可有同鍵退款。
- 已保留的鍵若用於退款，同一交易必須消耗該意圖，否則提交時整筆拒絕。因此順序是先寫退款，再更新意圖。
- 保留與使用同一鍵時會取得同一把交易鎖，兩個連線互相看不到對方未提交的資料時仍會擋下。

## 供應商冪等鍵與未知結果

- `provider_idempotency_key` 寫入後不可更改或清空，同租戶不可用於另一筆退款。
- `submitted` 與 `reconciliation_required` 必須有這個鍵。沒有鍵就無法向供應商查原筆。
- 送出供應商前先提交鍵與 `submitted`，呼叫期間不持有交易。這是現行 `execute_refund` 的流程。

## 金額

金額欄位皆為 `numeric(20,6)`，與 API 的 14 位整數加 6 位小數一致，幣別另存。

**超過六位小數時，PostgreSQL 會直接四捨五入，不報錯，CHECK 也擋不到。** API 輸入已限制六位，但結算檔解析介面回傳任意 `Decimal`。repository 在寫入前拒絕超出精度的金額，整筆回滾。捨入政策屬 BIZ-FIN-01，待核定。

## 隔離與權限

- 十一張新表都強制 RLS，讀寫都限目前租戶。未設定租戶時讀不到也寫不進。
- 只授權 `longhao_m14`，沒有 DELETE。`provider_callback_receipt`、`legal_hold_subject`、`command_response` 只能新增。
- `longhao_audit` 沒有新表的讀取權。退款意圖原文與命令回應含客戶及金額資料，是否開放待核定。
- 既有表的新欄位沿用原授權。M02 可讀 `finance.payment`，M12 可讀 `finance.refund`、`finance.refund_allocation` 與 `finance.service_schedule`，因此也讀得到新欄位。

## 服務與資料庫的差異

| 差異 | 原服務（記憶體） | 資料庫 | 現在的作法 |
| --- | --- | --- | --- |
| 重複匯入同一檔 | 每次建立新匯入，各行列為 `duplicate` | 拒絕第二次 | PostgreSQL 組裝回 409 `settlement_already_imported`，不產生假差異。尚未回傳原匯入 |
| 版本 | 退款確認時一次加二，分錄固定為 1，發票收款時不加 | 每次 UPDATE 加一 | 退款分兩次 UPDATE。分錄過帳後為 2。發票以資料庫版本為準 |
| 更新時間 | 服務時鐘 | 觸發器覆寫為資料庫時間 | 以讀回值為準 |
| 沒有發票的付款意圖 | 產生替代客戶 ID | 外鍵拒絕 | 由 `customer.application` 取真實客戶，查無申請則 422 |
| 會計匯出檔 | 只產生 UUID，沒有檔案 | 須先登記 `core.object_asset` | 宿主的 `ExportFilePort` 先存檔並登記，再建立匯出 |
| 同服務同起日的兩筆排程 | 接受 | 既有唯一約束拒絕 | 遞增 `schedule_version`，兩種組裝相同 |
| 不同人使用同一冪等鍵 | 收據以人員區分，可各自成功 | outbox 事件鍵在 M14 內唯一，會衝突 | 事件鍵改為命令鍵、aggregate 與序號的雜湊，兩種組裝相同 |
| 讀取稽核 | 稽核查詢與證據匯出讀 `audit_events` | M14 無讀取權 | 回 503 `audit_reader_unavailable`，**待稽核角色提供讀取** |
| 自動化草稿的提出人 | 紀錄沒有此欄 | `requested_by` 必填 | 記錄呼叫者，兩種組裝相同 |
| 事件來源 | 不檢查 | inbox 需要原事件的欄位 | 找不到原事件回 503，內容不符回 409 |

其他要求：

- 退款、意圖、收據、稽核與 outbox 必須在同一交易提交。交易使用 READ COMMITTED，等到鎖之後才讀取。
- 人員、契約、客戶與證據須先存在於各自的正式表，否則外鍵會拒絕。
- 舊資料沒有來源的新欄位允許空值。repository 讀到 `invoice_line_id`、`allocation_no`、`currency` 等空值時應拒絕，不可補猜。
- 法定保留須同時寫入 `core.legal_hold` 與新表。資料庫不檢查兩邊的對象內容是否一致。
- 退款與意圖的寫入順序為先寫退款、再更新意圖，已依此實作。

## 待核定

| 項目 | 決定者 | 目前作法 |
| --- | --- | --- |
| 會計科目對照、收入認列政策、稅務設定與捨入（BIZ-FIN-01） | 財會 | 照服務傳入值保存，不設預設值 |
| 退款核決金額與分級 | 財會 | 資料庫只要求製單與核准不同人 |
| 一筆付款可否對應多筆結算 | 財會 | 允許。現行程式只在人工配對時拒絕 |
| 供應商交易編號是否應分供應商去重 | 財會與金流窗口 | 沿用現行索引，不分供應商 |
| 收據、退款意圖原文與證據的保存期限及清理（OPS-02） | 法遵、財會、資安 | 不設期限，也沒有刪除權限 |
| 稽核分級對應 | 資料 steward、法遵 | 測試以 `customer_confidential` 對 `financial`、`aml_restricted` 對 `restricted_aml` |
| `longhao_audit` 是否可讀新表 | 資料 steward、稽核 | 未授權 |
| migration 編號、catalog 與資料字典 | 資料 steward | 未更新 |
