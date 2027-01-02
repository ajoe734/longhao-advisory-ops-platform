# UX5-DELIVERY-DEV-21 交付歷史、原連結與通知

原卡 UX5-DELIVERY 的 W02、W04。DEV-17、DEV-18 的程式提案已接回正式路徑，舊 patch 退役。
[原驗收紀錄](../../../../tests/modules/legendflow_delivery/ux5-remaining-delivery-flows.md) 保留前後結果、重跑命令與外部缺口。

## 共用契約

`api/build_contracts.py` 的 `list_deliveries` 保留 `service_agent`、`delivery_operator`，只新增
`delivery_supervisor`、`sales`。`GET /deliveries` 增列選填 UUID `publication_id`、`customer_id`、
`check_delivery_id`。單獨的業務角色必須指定會員。查核原連結只允許原客服與交付操作角色。
OpenAPI、操作目錄及 `config/rbac-matrix.csv` 對照 `http.py` 的 `ROUTES` 與服務的角色守門。
`Delivery` 新增九個非必填欄位，既有回執與命令、事件、會員讀取和簽核契約不變。

|欄位|意義|
|---|---|
|`purpose`、`report_version_id`|原服務、行銷、更正通知、撤回通知及對應版本|
|`publication_state`、`correction_publication_id`|發布狀態與更正關聯，兩者可為 null|
|`adoption_status`|限指定業務的本人回報，`unknown`、`adopted` 或 `not_adopted`|
|`link_check_available`、`link_status`|原件可否查核及查核結果。可讀、不可讀、權益不足、撤回、更正、已撤銷、資料變更及暫不可查|
|`link_checked_at`、`entitlement_checked_at`|伺服器查核時間、拒絕派送的對應嘗試完成時間。沒有證據時不填|

### 客服回執與原交付查核

客服由 S08.1 發布清單追蹤交付時，沿用 `GET /deliveries?limit=50`，續頁保留游標與快照，
畫面依發布 ID 篩選。一般客服回執不附 `purpose`、`report_version_id`、`link_check_available`、
`publication_state`、`correction_publication_id`。切換為業務且沒有指定會員時，伺服器仍回原
403 與參考碼，畫面清除前一身分的內容。業務的查詢入口只從本人負責的客戶開啟。

客服選取回執後，按「開啟原交付與連結查核」以原發布及會員重讀，畫面只選取同一筆交付。
交付營運的清單可直接顯示查核入口。指定範圍的客服清單、交付營運清單、主管授權清單與通知
均可含上述五欄。通知及僅有主管授權者不可查核。伺服器允許時，按「查核原報告連結」才送出
`check_delivery_id` 和 `publication_id`，狀態及時間取自同一筆回應，不申請會員票證。

## 宿主設定

在 `apps/api/src/modules/legendflow_delivery/composition.py` 以同一受信任的 repository 和時鐘建立
`ScopedHistoryAuthority(repository, sources, clock)`，注入 `M09Host.history_authority`。
`HistorySources` 的 `ownership` 要供應當下 M10 指派，`self_reports` 要依本人及確切發布和報告版本供應採納，
`supervisor_grant` 要供應伺服器核准範圍。空範圍回零筆。授權缺席或失效拒絕讀取。
每頁重新核對，查採納後再核對一次指派。業務授權有效上限暫設 30 秒，未核定為正式營運政策。

`plugin.SyntheticHistorySources` 限明確的 SyntheticWorld。合成測試讀 `crm/repository.py` 的
`read` 與 `state.ownership`、`member_portfolio/synthetic.py` 的 `owned_contract_ids`、
`member_portfolio/service.py` 的 `lookup_binding`、`member_portfolio_inputs.decisions` 及原會員投組回報，
交由 `member_portfolio/outcomes.py` 的 `evaluate_execution` 驗證。M09 不儲存這些資料。
現有 CRM 記憶體與 SQLite 實作均標為 fake。`contracts_entitlements/plugin.py` 的 binding 與 inputs
無業務專用的本人回報投影，`member_portfolio/service.py` 的 `execution_outcome` 不授予業務此權限。
正式環境仍需由來源模組提供受信任的唯讀介面與主管範圍，禁止借用他人角色。未配置時維持 403。

## 通知儲存及還原

在正式 schema 後先套同目錄 `persistence.sql`，再套 `notice.sql`。原唯一鍵會擋住同一受眾的第二筆訊息。
兩個部分唯一索引保留原服務及行銷的合併唯一性，另按發布、收件人與通知目的限一筆。
通知須關聯原交付且限 LegendFlow。這是已在可拋棄 PG16 驗證的提案，尚未納入現役 migration 或部署。
禁止單獨上線新版 consumer。回退前先停通知寫入並保留所有訊息與回執，已有通知時不可直接恢復舊唯一鍵。

只送已驗證的本人帳戶。外部 adapter 須以通知摘要解析必要文案，不可提供原報告內容或下載權。
同 provider key 查詢須回傳原鍵或可比對的既有 reference。派送、事件消費、回執與人工對帳程序
須共用可持久化、支援 SQLite 鎖的 `XDG_STATE_HOME`，與還原範圍隔離。保留
`longhao/delivery.sqlite3` 直到所有可能重播的備份退役。舊資料移轉、跨主機共用與真實通路契約待 OPS／供應者驗證。
