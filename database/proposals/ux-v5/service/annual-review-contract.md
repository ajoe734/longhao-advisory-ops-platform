# M13 契約年度回顧義務接線提案

UX5-SERVICE-DEV-14 接回 BUS-20-01、UX5-SERVICE-W01、UC-11-D 與 UC-14-A。M13 的接收、查詢及安排命令已可在行程內呼叫。M02 生產者、M10 分流、API／事件目錄、正式身分映射與資料庫變更均待各 steward 審核。原始依據為 [PR #323 的 BUS-20-01](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/correction-plan.json)。[實測與未驗範圍](../../../../tests/modules/service_cases/ux5-annual-review.md)另列。

## M02 原件與 M10 轉送

1. M02 依生效契約內明訂的年度服務列發布到期事實。現有 `ContractServiceRead` 只有服務代碼、期間、金額及狀態，不能由這些欄位、會員等級、銷售 offer、行銷同意或 M10 合成的到期前 30 日推定義務。年度週期由 M02 給定，不從受理或改期日計算。
2. 在 discovery 之前由宿主注入 `runtime.annual_review_source` 及 `runtime.review_availability`，經 [plugin.register](../../../../apps/api/src/modules/service_cases/plugin.py) 傳入同一個 `ServiceCaseService`。前者實作 [AnnualReviewSource.lookup](../../../../apps/api/src/modules/service_cases/annual_review.py)，輸入四個 UUID 字串 `tenant_id, contract_id, obligation_id, cycle_id`。回傳該鍵現行的 `AnnualReviewObligation` 或無義務的 `None`。來源同步失敗應拋依賴錯誤或逾時，不能回空。後者查指定租戶、原案、顧問、時段的可用性，現有合成測試僅驗可用性查詢，未做跨案容量預約。
3. 原件含上述四鍵、正整數 `version`、`customer_id, contract_service_id, entitlement_id` 三個 UUID，及有時區的 `valid_from, due_at, valid_until`。契約期間採左閉右開。M13 在到期與當前時間分別以 `ServiceEvidencePort.contracted_service` 查同租戶、客戶、契約、服務列及權益。無義務、未到期、期間已結束或權益不符均不建案。日期相互矛盾或不同於通知時回 409 `annual_dates_require_clarification`。契約營運校正後由來源重評。M13 不接受業務代填日期。
4. 事件提案 `contract.annual_review_due` 由 M02 發出，分類 `customer_confidential`。M10 可直接轉送原事件。可信轉接器須核 producer、租戶、schema、摘要與服務身分，再將原事件 ID、原件版和關聯 ID 傳入命令。M13 使用的內部操作如下，尚無公開 HTTP 路由或新 RBAC 授權。

| 操作 | 角色與輸入 | 結果 |
|---|---|---|
| `receive_annual_review_due` | 僅經授權的 service principal，提案 scope `annual_review:ingest`。本文恰含 `event_id, contract_id, obligation_id, cycle_id` 四個 UUID 及 `due_at` 時戳。expected_version 為權威義務版。 | 新建 201、同義務 200。回 `case_id, version, event_id, obligation_id, cycle_id, source_version, initial_due_at`。version 是原案版本，不回人員、內部紀錄或費率。 |
| `get_annual_review` | 原案 ID，同租戶客服、主管或現任合格承辦。 | 原案版本、承辦、狀態、開案原件與初始到期、來源更正及安排歷程。無權查跨租戶原案回 404。 |
| `update_annual_review` | 同租戶 service_agent 或 service_supervisor，以案件版做 CAS。安排送 `scheduled, appointment_at`，改期送 `rescheduled, appointment_at, reason`，未回送 `no_response, notice_id`。首欄均為 action。 | 200 回同案最新歷程。改期須有原因及合格顧問可用時段，未回要核原案送達回條、回覆及已設定觀察窗。未回不結案、不計完成。 |

合成呼叫範例使用 [專項測試](../../../../tests/modules/service_cases/test_ux5_annual_review.py) 的 `event(fact)` 與 `relay(tenant)`。實際服務端從可信宿主取得 context，租戶與授權不從本文或自訂標頭讀取。

```python
result = service.receive_annual_review_due(
    context, body, expected_version=source_version,
    idempotency_key=original_command_key, correlation_id=correlation_id,
)
case_id = result.data["case_id"]
```

`M13Controller.handle` 內部分派接受相同操作，以 `If-Match` 強整數 ETag 傳 expected_version，以 `Idempotency-Key` 傳原鍵。結果未知以同一身分、鍵、版本與本文重試，查原收據後由受權人讀現況。失權不得重播。相同命令鍵換本文或同事件改內容回 409，錯版回 412，缺版回 428，依賴未接或逾時回 503。不將失敗當作已完成接收。相同義務的新事件仍要查核 M02。原件變更須更高版、相同客戶、服務列及權益，且權威原件帶有 `correction_reason`。以新事件及新命令登錄更正，保留初始日期、原承辦和舊時段，拒絕同版變更與倒退。

## M13 原案與相容性

- 讀回沿用 `GET /service-cases?queue=advisory`、`GET /service-cases/{case_id}`。類別 contract、來源 annual_review、狀態 new，既有 channel 列舉沿用 web，來源事件另存，不造客戶來訊。客服 SLA 與契約時限分開。S14.1 日程須另取上述原案投影。已接義務來源時，手動 `POST /service-cases` 選 annual_review 回 409，前端需改為查原案。既有未掛來源的開發／測試 fake 手動對照只保留舊受理，缺四鍵不得當作 S06 成果。同線舊案待分類時，正式事件回 `annual_review_unclassified`，防止第二案。
- 走原 `/escalations` 交具投資服務資格的 analyst，`/assignment` 由主管轉交。原 `/fulfillments` 只允許目前具資格的承辦在有效安排下登錄。只有 `review_completed` 連回本次工時原件並完成一次義務。研究解釋仍核授權發布版。結案要另有有效告知證據，明確拒絕走 `/resolution` 的 `customer_rejected`，重開走 `/reopen`。未送達、未回及拒絕分列。實際成本按 [財會證據](cost-evidence-contract.md) 與原 fulfillment ID 查，缺費率仍未知。
- 不改公開 OpenAPI、事件 schema、RBAC、共用 migration。沿用 `support.case_opened`、`support.case_escalated`、`support.service_fulfilled`、`support.case_resolved` v1。開案 causation_id 指原事件。改期、未回及來源更正屬本地歷程，存同筆交易與稽核，未新增未登錄的對外事件。沒有通知、續約、商機或佣金命令。

## OPPORTUNITY 與 KPI 接回位置

[SourceCrmService.generate_source](../../../../apps/api/src/modules/crm/ux_sources.py) 目前仍讀銷售名單，[SOURCE_CONDITIONS](../../../../apps/api/src/modules/crm/source_policy.py) 仍將 S06 導向 renewal。由 UX5-OPPORTUNITY-W02 在讀取 assignees、`_evaluate` 的 offer 及 `_unclosed_target` 之前分流。S06 不呼叫 `_assign`。M10 要保留原批次、訊號、規則版、決策收據與關聯 case_id，透過 durable outbox／轉接器交 M13。未知先查原件，不跨庫雙寫。S05 另按人工續訂資格判斷，S07 等另有新需求才以新需求事件唯一化，連回原服務案。須改正舊 CRM／analytics 斷言，重跑 [#189 雙順序診斷](../../../../tests/diagnostics/ux5-opportunity-source-order.md)，兩序均須一份履約、一筆獨立 S05、零 S06 指派、零因履約產生的轉換及佣金。

歷史資料先按租戶、來源事件及規則版匯出唯讀對照，保留原 assignment、opportunity、conversion、commission 與會計交易 ID。以可追版本的分類表記錄原件摘要、分類、理由、審核人、時間及前版。建議分類如下。

| 情境 | 處理與驗收 |
|---|---|
| 只有履約訊號，無另項銷售證據 | 標記誤派或被 S05 擋下，排除銷售分母。查 M02 四鍵及原 M13 案，已存在則映射，缺案且仍應履約才按正式入口補送。 |
| 另有合格人工續訂或新需求原件 | 保留銷售與服務兩條關聯，分別按 S05／S07 和 UC-14 判定，不以履約作成交證據。 |
| 已成交、已計獎、已入帳或歸屬矛盾 | 保留事實，交財會、獎金與稽核核對。若需調整走原核准與沖銷流程，不刪交易或直接重算歷史。 |
| 舊人工年度案無週期、多案、缺原件或日期不一致 | 暫列待釐清，不按同客戶猜合併。由契約營運核原約並由資料 steward 在原案補映射，保留對照、處理理由與失敗清單。 |

分批先試算，按租戶比對四鍵唯一數、未分類數、人工續訂分母、履約完成／拒絕數以及各幣交易、佣金和退款控制總額。相同批次重跑無增量。KPI-W02/W06 按分類版本分開兩類指標。未執行歷史回填。

## Data steward 提案與復原

現行 [0001_domains.sql](../../../migrations/0001_domains.sql) 的 `support.case_file` 只有案件主鍵與案件號唯一性，[0002_isolation_indexes.sql](../../../migrations/0002_isolation_indexes.sql) 已有案件 RLS 與版本觸發器。[履約表與服務列](../../ux-v4/service/001_advisory_work.sql) 仍為提案。建議另由 steward 編號晉升以下增量。

- `support.annual_review` 以四個 uuid 作主鍵，`UNIQUE (tenant_id, case_id)` 及同租戶案件外鍵。保留來源事件、義務版本、原客戶／服務列／權益、原始期間和到期日 timestamptz。驗正整數版本及期間。僅以新增歷程保存來源修正，禁止更新初始到期。
- `support.annual_review_step` 按租戶、原案及案件版唯一，保存人員、動作、原因、登錄時點、約定時點及告知／履約原件同案引用。每案只允許一筆 completed。來源修正另存同四鍵、來源版和事件，保留原因。新表強制 tenant RLS，歷程禁止更新／刪除。
- 同一交易鎖定來源與案件版，四鍵唯一索引仲裁競爭。失敗回滾案件、SLA、映射、inbox、命令收據、稽核與 outbox。唯一衝突要讀回原案比對，不能只吞錯。上線前用正式 migration、非 superuser、多連線、跨租戶及 API／worker 重啟重送核對原案、原回執、歷程和事件總數。回復先停新消費，保留已寫入原件與收據，核對後重驅。現有測試只涵蓋共用記憶體 repository。
