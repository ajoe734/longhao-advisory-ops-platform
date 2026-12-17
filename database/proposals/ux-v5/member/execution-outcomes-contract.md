# UX5-MEMBER W04／W05 實績讀取契約提案

來源為 [UX5-MEMBER 工作包](../../../../project/ux-v5-workpackets/UX5-MEMBER.md) 和 [S10.2 設計](../../../../docs/ux-v5/text/S10_2.txt)。UX5-MEMBER-DEV-2 只提供模組內唯讀實作。本提案待 API、資料、授權與 UI steward 協調，尚未啟用外部來源、增設用途、建表或提供新 HTTP 操作。

## 本卡可用的讀取

`MemberPortfolioService.execution_outcome(principal, contract_id, decision_id, *, purpose="service")` 經 `_record`、`_binding`、`_decisions` 和 `_published_for` 重查，必須唯一命中本人已發布版本。讀取期間再次確認來源權限與最新版本，再核對工作區和決策。已停權、非本人、無權顧問、錯契約、撤權及未發布均在取證前拒讀。工作區讀中改版須重查。既有組裝未注入 `executions` 時沒有實績資料。

| 介面或資料 | 依據與限制 |
| --- | --- |
| `ExecutionTarget` | 完整的 `MemberPortfolioBinding` 與 `MemberDecisionReference`。含 tenant、contract、member、customer、portfolio、agent、分析 grant、最新授權紀錄與版、Profile 版、權益 ID／版／效期、快照與綁定時間、決策 ID／時點、研究種類、報告版本、發布 ID／時點及收件客戶。現有 M02 無獨立契約版欄位，以契約 ID 和確切權益版為準。 |
| `ExecutionEvidencePort.access(target, reader_id, purpose)` | 由已驗證來源提供既有權限證明。比對完整 target、讀者、確切目的、有效起訖、撤回時點、來源 ID、最新版本與 SHA-256。無證明、過期、撤回或錯用途時不查明細。合成測試的兩個 purpose 是查詢目的。既有分析與回報 scopes 在本卡作為保守必要條件，兩者合併仍不能核發來源或商業使用權。 |
| `revisions(access)` | 同一來源按版序提供完整快照，各自帶 target、source_id、source_kind、version、evidence_sha256、observed_at、previous_sha256、correction_reason。只接收經來源驗證的本人對帳單 `verified_member_statement`。轉接器須獨立解析歸屬、核驗原件與摘要、查證授權及最新版本，禁止把呼叫者參數複製成背書。模組核對關聯和摘要鏈，未實作對外驗簽。 |
| 成交與撤銷 | 每版 `fills` 帶穩定 UUID 與含時區的 executed_at，另列累積 `cancelled_fill_ids`。成交須在授權和發布後、取得資料前。相同成交去重，衝突、遺失舊成交、未知撤銷、取消後復活、斷鏈或版本倒退均拒用。舊版與當時的實績分開保留，最新資料不足時不沿用舊值。 |
| `PeriodFacts` | 單一對帳期間 start、end、complete、currency、opening_minor、closing_before_costs_minor、net_external_flow_minor、costs_minor、historical_costs_complete。來源須先按有效成交和撤銷調節期初期末總資產、入出金及費用，缺漏用 null。起訖含時區、開始早於結束、涵蓋成交且不晚於來源時點。 |
| `ExecutionOutcome` | 自述時間及採納與實際執行分欄。verified_execution 僅 true 或未知，無成交證據不能歸為未執行。current 取完整鏈最新一版，revisions 留各版依據、有效成交、缺項、方法、損益與相鄰同期間差額。unavailable 區分無提供者、無使用權、提供者暫不可用、無資料、來源異常。商業讀取不帶自述。 |

合成計算口徑 `period_value_before_costs_v1` 限同一 TWD 帳戶期間，以整數最小貨幣單位計。期末**未扣本期費用**總資產減期初總資產、減本期外部淨流入（流出為負）、再減一次本期費用。已扣費市值不得填進費前欄位。只有期間、估值、歷史成本、費用、外部現金流俱全且有有效成交才列期間淨損益。缺值與明確零分開。帳戶期間損益不得逐筆成交或逐項建議累加，也不代表顧問造成的收益。未計報酬率、風險調整或服務歸因。方法、幣別、資料時效及必要 scopes 待權責單位核定。

## 待協調的公開契約及消費者

1. **API steward** 保留既有 `GET /api/v1/member-portfolio-workspaces/{contract_id}` 和 `MemberPortfolioDecision.execution_status` 的 unknown、member_reported。建議另立唯讀 `GET /api/v1/member-portfolio-workspaces/{contract_id}/decisions/{decision_id}/execution-outcome`，固定服務目的。由伺服器驗證讀者與本人發布，請求不得自填 tenant、member、用途證明、成交或損益。未授權用 403／404，讀中版本變更用 409。無可靠來源保持未知且不得洩漏外戶資料。協調 generator、OpenAPI、catalog、RBAC、SDK、合成 fixtures 和正反契約測試後才開放。
2. **S10.2** 由 `MemberPortfolioApi`、`WorkspaceContent` 及 `DecisionCard` 於「檢視實績證據」按需取回最小投影。建議傳 decision_id、publication_id、report_version_id、research_kind、adoption_status、reported_at、reported_execution_at、verified_execution、source_kind、observed_at、period_start/end、currency、method、gaps[]、net_profit_minor（可空）、version、previous_version、change_minor、correction_reason 和受限 evidence_ref。不得直接序列化內部 target、原始明細、用途證明或商業資料。送達、閱讀回執另向 UC-08 查原 delivery。載入、拒讀、無資料、資料不足、來源矛盾、重算與歷史比較需獨立狀態。差異案件與更正命令另走授權、版本、冪等、稽核與 outbox。
3. **UX5-KPI W01／W03、S12.3、S21.4** 與 **UX5-PRICING W02、S13.2** 待接同一個受限內部讀取。由授權 steward 制定角色、個人用途依據及最小化投影，商業端固定 `internal_business_analysis`，不可重用服務結果或擴大現行工作區讀者。由 `analytics/module_facts.py` 的 ModuleFacts 經唯讀 adapter 向 AnalyticsService 供應同期間、同方法、同帳戶去重的版本化摘要，含 as_of、證據參照、期間、來源版、用途證明參照、完整度、缺項和可空淨損益。保留損失樣本與全名單分母。固定報價評估由 PRICING 新工作頁取相同摘要，不以獲利比例計費。缺用途或不完整不產生評分。更正後依來源版標記受影響報表／報價評估重新驗證，保留原決策快照與差異。
4. **M02、資料與平台 steward** 協調 `contracts_entitlements/plugin.py` 注入正式來源、受限查閱稽核及消費端唯讀能力。若需落庫，由資料 steward 核准 tenant／contract／source／version 唯一鍵、前版摘要、不可變更正證據、RLS、目的撤回、保存與刪除政策、遷移及回退。現階段前版由 provider 提供，沒有本地耐久化或歷史快取。待明確權限版本、資料涵蓋窗、對帳及更正事件、提供者固定版本與契約實測後才能接正式來源。母卡仍須完成 UC-09／10、瀏覽器、外部與最終驗收。
