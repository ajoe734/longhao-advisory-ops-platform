# UC-09／UC-10 會員專屬投組

M02 從有效親帶契約和權益提供工作區。會員親自確認用途和版次，主管才能將已驗證的會員資料、Pantheon Agent 引用及顧問關聯到該契約。授權及來源歷次版本保留，會員可以撤回全部用途，或只停用新回報。採納狀態與會員自述的執行證據分開保存。

## UX4-DECISION 唯讀查詢

介面為 `MemberPortfolioBindingPort.lookup_binding(tenant_id: UUID, member_portfolio_ref: UUID) -> MemberPortfolioBinding | None`。合成組裝把唯讀能力放在 `world.service("M02", "member_portfolio_binding")`。

| 欄位 | 授權用途 |
| --- | --- |
| `tenant_id`、`member_portfolio_ref`、`contract_id` | 對到 M02 權威工作區 |
| `member_id`、`customer_id` | 核對真正的會員身分及客戶主檔 |
| `agent_ref` | 核對此會員經驗證及核准關聯的 Pantheon Agent |
| `authorization_id`、`authorization_record_id`、`authorization_version`、`profile_version` | 核對持續有效的分析授權、最新授權證據與授權涵蓋的 Profile |
| `entitlement_id`、`entitlement_version`、`entitlement_valid_until` | 讀取當下有效的親帶權益 |
| `source_snapshot_id`、`source_as_of`、`source_valid_until`、`bound_at` | 核對來源版次及決策時間範圍 |

查不到工作區、租戶不符、授權撤回、Profile 改版、來源失效或權益失效時統一回傳 `None`。消費端應在處理時查詢，並比對來件與權威欄位。回傳物件不可變。

## UX5-MEMBER-DEV-13 新增能力（可配置政策均標 `TBD`）

- **G1**：契約營運／主管（`contract_operator`／`contract_supervisor`）可讀取啟用狀態，回應不含持倉、來源歷史、決策與採納回報。
- **G2**：每個租戶內專屬外部 `agent_ref` 唯一歸屬單一會員；記憶體路徑由 `_agent_lock` + `_ensure_agent_ref_unique` 檢查，PostgreSQL 提案由 `contract.member_portfolio_agent_claim` 主鍵與交易鎖並行防重。
- **G3**：首次未授權時允許會員明示拒絕（`scopes: []`），留下授權版本 1 的紀錄；既有有效授權撤回仍維持零資格查詢。
- **G6 / G18**：提供 `POST /data-requests`（請求會員更新／釐清資料）與 `POST /decisions/{decision_id}/discrepancies`（回報成交或成本差異，不改寫原來源或損益）。
- **G8**：同時點來源內容矛盾時保留兩份原件並轉為 `source_conflict`，立即阻擋新建議；較新對帳快照可恢復且不補發舊建議。
- **G16**：授權用途新增 `internal_business_analysis`（仍須先含 `member_portfolio_analysis`）；`execution_outcome(..., purpose="internal_business_analysis")` 必須同時具備會員商業用途同意與外部商業 grant，缺一即於查詢 provider 前回傳 `access_denied`。
- **G17 / G19**：`execution_view.project` 新增 `member_return_bps`（`return_method_status: "TBD"`）、分欄 `model_reference`／`pool_reference`（不替代本人實績），以及更正版並列的 `original_*`／`previous_*` 欄位（即使期間變更導致 `change_minor` 為 `null`，原版損益仍保留）。
- **G21**：新增 `ExternalReferencePort`、`SyntheticExternalReferenceAdapter` 與 `POST /reference-requests`、`GET /reference-requests`、`POST /reference-requests/{request_id}/reconcile`。回執遺失轉為 `mapping_pending`，鎖定重複建立並僅查原請求；同步建立成功轉為 `reference_confirmed`。
- **G22**：`authorization_required` 狀態下若有較新有效來源，僅回傳 `fresh_source_notice` 元資料（不含持倉且 `usable: false`）。
- **讀後重查**：採納 `.artifacts/ux5-handoff-1227-13/member/member.patch` 之 `_visible_record`，等待 M01 後重查 M02 權益與工作區狀態。
- **Worker**：新增 `workers/tasks/member_portfolio/{consumer.py,tasks.py}`，提供 `publication.created` 決策投影（G12）、撤回後剩餘服務評估佇列與隱私交接參照（G9/G10）、`mapping_pending` 對帳（G21）與過期／矛盾偵測（G7/G8）。

反向資料由 `MemberInputPort.decisions(tenant_id, member_portfolio_ref)` 提供。該唯讀投影包含決策來源、共用或個別補充報告版本、發布時間和接收會員。只有通過當下 binding 驗證並且已向本人發布的決策可收會員回報。模型成交、建議或傳送回執都無法形成會員執行證據。

合成測試用 `MEMBER_PORTFOLIO` 驗證親帶服務。正式方案代碼、合法授權文件和外部決策／發布接口的部署對應待核定。合成組裝只保存本地關聯、授權與回報，沒有交易操作。
