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

反向資料由 `MemberInputPort.decisions(tenant_id, member_portfolio_ref)` 提供。該唯讀投影包含決策來源、共用或個別補充報告版本、發布時間和接收會員。只有通過當下 binding 驗證並且已向本人發布的決策可收會員回報。模型成交、建議或傳送回執都無法形成會員執行證據。

合成測試用 `MEMBER_PORTFOLIO` 驗證親帶服務。正式方案代碼、合法授權文件和外部決策／發布接口的部署對應待核定。合成組裝只保存本地關聯、授權與回報，沒有交易操作。
