# UX5-SERVICE-DEV-2 履約成本接回提案

供整合、資料、授權及財會 steward 核對。對應 [UX5-SERVICE W05](../../../../project/ux-v5-workpackets/UX5-SERVICE.md)、UC-14-A 步驟 4–5、UC-14-E 步驟 4 與 S14.3「查看成本明細」。M13 已有內部查詢、模組分派與型別化 client，公開 HTTP、資料表與 M14 正式提供端均待核定。

## 權威資料與版本

- M13 的 `record_service_fulfillment` 依 M02 驗證的契約服務及權益寫入原件。`FulfillmentRecord.version` 與 `support.service_fulfilled.aggregate_version` 同源。目前新增原件為第 1 版，沒有工時校正命令。客戶從同租戶的原案取得，服務人員、實際分鐘與發生時間從原件取得。不能由呼叫端覆蓋。
- 擬在 `api/adapter-ports.yaml` 新增 `service_cost_evidence`，owner M14，consumer M13。實作介面見 [FinanceCostPort](../../../../apps/api/src/modules/service_cases/ports.py)。一次唯讀 lookup 以租戶和按 ID 排序的原件引用清單為鍵。每個引用只含 `fulfillment_id, version, contract_service_id, actor_id, occurred_at`。M14 必須回相同租戶與引用、單一幣別、租戶遞增快照版、完整性及下列兩組資料。不得送會談內容、客戶名單或支付命令。
- `LaborRate` 以來源 ID、正整數版、執行人、有效起訖、每分鐘 Decimal 單價及核定旗標組成。以履約時間落在半開區間 `[valid_from, valid_until)` 為準。每名執行人同刻只能有一個適用的核定來源。未核定或缺單價不能當成零。每分鐘計價是本提案的介面單位，仍須由財會核定單價來源與換算。
- `ActivityCost` 每活動一筆合併費用。活動 ID、原費用來源 ID、正整數版、分攤政策版、已核定金額、核定旗標、是否共用同一人工及**完整**的原件 ID／版／非負整數權重。費用排除另以 M13 原件計價的人工。財會負責出席或使用量憑證與去重，僅有邀請名單時不可標記完整。同一原費用不能換活動再歸集。名單、政策、金額或核定狀態更正均須升來源版及快照版。已確認沒有共用費用時回空陣列且 `complete=true`。
- 內部方法 `weighted_largest_remainder_v1` 以百萬分之一貨幣單位計算。先按權重整除，再依餘數由大到小分配尾差，同餘數以原件 ID 升序決定。共用人工須各原件的執行人、發生時間與分鐘一致，整筆人工同法分一次。對帳以同租戶、同快照、同幣別、同來源版的所有份額加總，不能跨版本累加。正式動因、尾差與幣別精度由財會核定，這裡沒有入帳或結算。
- 同版同文重播只計一次。同版異文、同一快照名單或單價矛盾、倒退版本、外租戶原件或無法確認的版本拒絕計算。來源未回資料標示未知。傳輸中斷重新查原件，不能以快取值冒充當前成本。

## 建議的相容讀取契約

新增 `GET /service-cases/{case_id}/costs`，operationId `get_service_costs`；`case_id` 為 UUID，唯一選填查詢 `revision` 為 64 位小寫十六進制 SHA-256。新 operation 單獨註冊，不擴充既有 `ServiceFulfillment`、結案命令、事件或 allowed_actions。由整合 steward 同步產生器、OpenAPI、catalog、schema index、RBAC、路由、fixtures、QA 與 parity 檢查。

1. 可信 staff 身分，沿用 M13 案件讀權及同租戶查核。內部先要求 `service_supervisor` 並具 `service_cost:read`。目前 plugin 沒有傳入此 scope，須先由授權 steward 核定、從可信身分映射及驗證用途。財會人員若沒有案件權限，不藉此擴大可見範圍。每次讀當前或舊版都重驗並記 `m13.get_service_costs`。不得從 body、URL、客戶身分或一般管理角色推得權限。
2. 200 封閉物件。必要欄位為 `case_id, customer_id, method, finance_version, revision, currency, status, gaps, items, total`。無原件或來源時版本及幣別可空，未驗證客戶引用可空。狀態只允許 `actual|unknown`。未知時 total 必為 null，原因為 `no_fulfillment, incomplete_finance_evidence, missing_approved_rate, incomplete_allocation, zero_denominator, ambiguous_work_time` 的子集。
3. items 依原件 ID 排序，每筆含 `fulfillment_id, version, contract_id, contract_service_id, entitlement_id, performed_by, occurred_at, recorded_at, minutes_spent, rate, labor, allocations`。rate 可空或含 `source_id, version, valid_from, valid_until, per_minute`。allocations 每筆含 `activity_id, source_id, version, policy_version, share_labor, amount, weight, denominator, share, basis_sha256`。amount 是原費用，只有 share 可加總。不得顯示其他會員或原件名單。金額採 Money.amount 格式的非負十進位字串，最多 14 位整數與 6 位小數，同一回應共用三碼大寫幣別。時間 UTC。未能核算的 labor、amount 或 share 可空。
4. 401 未認證，403 無讀權，404 案件或歷史版本不可見，409 `cost_source_conflict` 回原始提供端核對，422 案號格式錯誤，503 `dependency_unavailable` 可重查。前端在 S14.3 區隔未知、來源失聯與歷史版本，缺費率或待查工時不自行改寫結案結果。授權測試須驗服務代理、主管、撤權、跨租戶、失聯、修正及舊版。

## UX5-SERVICE-DEV-5 模組邊界與接回位置

- [M13Controller.handle](../../../../apps/api/src/modules/service_cases/http.py) 只在模組內分派 `get_service_costs`。傳入既有 `ActorContext`、路徑案號、查詢 `revision` 及關聯 ID，由 [ServiceCaseService.get_service_costs](../../../../apps/api/src/modules/service_cases/service.py) 重新驗權。成功與問題回應均含 `Cache-Control: private, no-store`。無身分在進入服務前拒絕。進入成本授權後的拒絕沿用安全稽核，成功讀取與證據同筆提交。查詢不接受本文或標頭指定的身分、費率或授權。
- [FetchM13Api.getServiceCosts(caseId, revision?)](../../../../apps/admin/src/features/service_cases/api.ts) 沿用同源 GET、`cache: "no-store"` 與 [ServiceCosts](../../../../apps/admin/src/features/service_cases/types.ts)。省略版本查當前，傳入空字串或無效摘要仍查指定版並回 404。歷史版依同租戶、同案、同摘要讀取，不受案件 ETag 影響。缺資料回 `unknown` 及空合計，部分證據仍可有版本。來源失聯以 `M13ApiError.problem` 保留 503 及可重試資訊，不沿用上次合計。
- [驗證範圍](../../../../tests/modules/service_cases/ux5-cost-http.md) 分為正式 controller 搭配合成來源、正式 client 搭配合成回應。尚未註冊公開路由。母卡 UX5-SERVICE 須先接可信權限、正式契約和提供端，經 `ServiceWorkspaceApi.cases` 在 S14.3 接回成本明細，另驗公開 HTTP、瀏覽器及 UC-14。

## 資料 steward 待辦

目前 [support.service_fulfillment](../../ux-v4/service/001_advisory_work.sql) 仍是提案。先落地原表、同租戶外鍵、不可變觸發器及 RLS。新增正整數 version 與 `UNIQUE (tenant_id,id,version)`，原件的歷史不能原地改寫。工時校正另經授權命令、原因、原版引用、CAS、冪等、稽核及 outbox 提案。

- 建議 `support.service_cost_revision` 主鍵 `(tenant_id uuid,case_id uuid,revision char(64))`，同租戶外鍵指向 case_file。另存 `finance_version bigint,method text,currency char(3),workset_sha256 char(64),input_manifest jsonb,observed_at timestamptz`，唯一鍵 `(tenant_id,case_id,finance_version,workset_sha256)`。manifest 為不可變財會快照與政策依據，限受權服務讀取。明細用 `(tenant_id,case_id,revision,fulfillment_id,fulfillment_version)` 關聯原件，複合外鍵驗證同案、租戶及原版。金額用 numeric(20,6)，禁止負值。
- 共用來源另存 `(tenant_id,source_id,source_version)` 唯一摘要與 `(tenant_id,activity_id,source_version)` 唯一對應，份額以來源版和原件 ID 唯一。交易中鎖同租戶財會版本與來源，驗證版本單調、名單一致及份額守恆，再一次提交證據與查詢稽核。重播命中同摘要只增加讀取稽核。啟用 FORCE RLS、最小 grants、禁止更新或刪除舊證據，新增索引及讀回／並發／復原測試。回退先停用新讀取入口並保留證據。
- [DEV-3](../../../../tests/modules/service_cases/ux5-cost-transactions.md) 的記憶體索引可由共用同一 repository 的服務實例讀取。[DEV-4](../../../../tests/modules/service_cases/ux5-cost-composition.md) 在開發與測試環境注入合成財會來源。跨行程一致性、重啟、PG、授權來源、LEDGER-W03 成本提供端與 KPI-W03 同版消費者尚未接線。待核定政策請 steward 回填決策登記。未變更核心 migration 或跨模組資料庫。
