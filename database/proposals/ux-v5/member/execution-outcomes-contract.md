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
2. **S10.2** 由 `MemberPortfolioApi`、`WorkspaceContent` 及 `DecisionCard` 於「檢視實績證據」按需取回最小投影。建議傳 decision_id、publication_id、report_version_id、research_kind、adoption_status、reported_at、reported_execution_at、verified_execution、source_kind、observed_at、period_start/end、currency、method、gaps[]、net_profit_minor（可空）、version、previous_version、change_minor、correction_reason 和受限 evidence_ref；`correction_reason` 延續下方 DEV-7 小節定義的安全分類（`fill_cancelled`／`valuation_adjusted`／`other`／`None`），任何未來公開端點都不得改回來源的原始自由文字。不得直接序列化內部 target、原始明細、用途證明或商業資料。送達、閱讀回執另向 UC-08 查原 delivery。載入、拒讀、無資料、資料不足、來源矛盾、重算與歷史比較需獨立狀態。差異案件與更正命令另走授權、版本、冪等、稽核與 outbox。
3. **UX5-KPI W01／W03、S12.3、S21.4** 與 **UX5-PRICING W02、S13.2** 待接同一個受限內部讀取。由授權 steward 制定角色、個人用途依據及最小化投影，商業端固定 `internal_business_analysis`，不可重用服務結果或擴大現行工作區讀者。由 `analytics/module_facts.py` 的 ModuleFacts 經唯讀 adapter 向 AnalyticsService 供應同期間、同方法、同帳戶去重的版本化摘要，含 as_of、證據參照、期間、來源版、用途證明參照、完整度、缺項和可空淨損益。保留損失樣本與全名單分母。固定報價評估由 PRICING 新工作頁取相同摘要，不以獲利比例計費。缺用途或不完整不產生評分。更正後依來源版標記受影響報表／報價評估重新驗證，保留原決策快照與差異。
4. **M02、資料與平台 steward** 協調 `contracts_entitlements/plugin.py` 注入正式來源、受限查閱稽核及消費端唯讀能力。若需落庫，由資料 steward 核准 tenant／contract／source／version 唯一鍵、前版摘要、不可變更正證據、RLS、目的撤回、保存與刪除政策、遷移及回退。現階段前版由 provider 提供，沒有本地耐久化或歷史快取。待明確權限版本、資料涵蓋窗、對帳及更正事件、提供者固定版本與契約實測後才能接正式來源。母卡仍須完成 UC-09／10、瀏覽器、外部與最終驗收。

## UX5-MEMBER-DEV-7 模組內最小投影（本卡新增）

本節補記 UX5-MEMBER-DEV-7 的實作，仍只提供模組內唯讀投影，不改變上述待協調事項的狀態。

`MemberPortfolioService.execution_outcome_view(principal, contract_id, decision_id, *, purpose="service")`
是對既有 `execution_outcome` 的薄封裝：先呼叫既有方法（沿用其授權、來源查詢、取證後重查版本與
`purpose` 判定，未新增任何路徑），再交 `execution_view.project(decision_id, outcome)` 轉為允許清單
字典。`execution_view` 模組不持有 `runtime`、`eligibility`、`inputs` 或 `executions`，無法獨立發動
任何查詢。

| 投影欄位 | 來源與限制 |
| --- | --- |
| `decision_id`、`purpose` | 呼叫端既有輸入的原樣回顯，非新查詢 |
| `unavailable` | 原樣回傳 `ExecutionOutcome.unavailable`（`no_provider`／`access_denied`／`provider_unavailable`／`no_source`／`invalid_source`／`None`） |
| `adoption_status`、`execution_status`、`report_id`、`reported_at`、`reported_execution_at` | 會員自述群組，僅 `purpose="service"` 時由既有 `evaluate_execution` 填入；`internal_business_analysis` 時維持 `unknown`／`None`，與可信成交互不推導 |
| `verified_execution`、`source_kind`、`observed_at`、`period_start`、`period_end`、`currency`、`method`、`gaps`、`net_profit_minor`、`change_minor` | 可信成交群組，取自 `ExecutionOutcome.current`（`AssessedRevision`／`ExecutionRevision.period`）；`current` 為 `None`（無資料或拒用）時全數留白，`gaps` 非空時 `net_profit_minor` 恆為 `None`。`period_start`／`period_end` 僅在來源時間帶時區且其 UTC 等效時刻可表示時輸出（`_iso` 對無時區值一律回 `null`，不借主機時區推算；對帶時區但換算 UTC 會溢位 `datetime` 可表示範圍的端點——例如貼近 `9999-12-31` 又帶負時區偏移——同樣回 `null`，不中斷整筆讀取或外洩業務例外以外的錯誤），缺時區、溢位與缺值同樣保留既有 `period` 缺口。`currency` 僅在等於既有合法代碼（目前唯一支援 `TWD`，與 `_period_result` 的 `valuation` 缺口判定同一口徑）時才輸出，否則回 `null`，來源字串不會原樣外流 |
| `version`、`previous_version`、`correction_reason` | `version`／`previous_version` 取自當前版本的 `evidence.version`（版號 > 1 時才填入版號減一，不額外查詢歷史列表）。`correction_reason` **不是**來源的 `evidence.correction_reason` 自由文字，而是 `execution_view.py` 內 `_correction_kind` 僅讀既有 `ExecutionOutcome.revisions`（`outcomes.py` 已產出，不新查詢）對相鄰兩版的結構化欄位比對後的分類：`None`（首版，無更正）、`fill_cancelled`（本版新增撤銷成交，優先於其他分類）、`valuation_adjusted`（相鄰版已去重的 `AssessedRevision.active_fills` 集合相同——忽略排列與重複——且 `evidence.period` 內容變動）或 `other`（成交集合有變，或兩者皆非但確有更正）；來源可自由填寫的 `correction_reason` 文字本身永遠不投影 |
| `evidence_ref` | 當前版本既有的 `evidence_sha256` 內容雜湊參照，不序列化原始對帳單、`fills`、`target` 或 `access` |

未輸出：`target`（含 tenant／member／customer／contract／portfolio／授權／Profile／權益／來源等內部參照）、
`access`（存取證明物件）、`revisions` 原始列表與逐筆 `fills`。驗證見
[`tests/modules/member_portfolio/ux5-execution-view.md`](../../../../tests/modules/member_portfolio/ux5-execution-view.md)：
樸素 `dataclasses.asdict(outcome)` 會洩漏上述內部識別碼與原始成交，本投影逐案確認輸出鍵集合固定且不含這些值。

本投影仍未接 HTTP、OpenAPI 或任何 UI；`contracts_entitlements/plugin.py` 組裝 M02 時未注入
`executions`，`http.py` 無對應路由。待第 1 點的 API steward 公開契約核定後，才建議由該路由直接
呼叫 `execution_outcome_view` 取代自行重新投影。

## UX5-MEMBER-DEV-8 唯讀 HTTP 端點與 S10.2 工作頁面板（本卡新增）

本節補記 UX5-MEMBER-DEV-8 的實作：把上一節已存在、仍未接線的
`execution_outcome_view` 直接掛上第 1 點建議的那條唯讀路由，再把既有工作頁接上這條路由；
不新增計算、授權路徑或旁路，也不改動任何共享產生檔。

| 變更 | 依據與限制 |
| --- | --- |
| `GET /api/v1/member-portfolio-workspaces/{contract_id}/decisions/{decision_id}/execution-outcome` | `http.py` 新增路由，`purpose` 固定由伺服器端寫死為 `"service"` 後直接呼叫 `MemberPortfolioService.execution_outcome_view`；請求本身無法傳入或覆寫 `purpose`，也無法自填 tenant、member、用途證明。回應即上一節的允許清單字典，逐欄不變。讀取不改變任何 aggregate、audit 或 outbox；本卡新增的 [HTTP 測試](../../../../tests/modules/member_portfolio/test_ux5_execution_outcome_http.py) 對同一候選重跑三次（member／advisor／supervisor）後核對 store、audits、outbox 三者的前後快照完全相等。 |
| 存取控制 | 完全重用既有 `_execution_context`（即 `_record`→`_binding`→`_decisions`→`_published_for`，外加 `REPORTING` scope 與讀中重查）。**Round 2 更動**：首輪未調整 `compliance/entrypoints.py` 的公司能力閘門，留白「是否併入」待 steward 核定；Codex 首輪獨審（F1，高）指出這個留白本身即是缺陷——這條端點是一般會員讀取，與既有 `get_member_portfolio_workspace`、`report_member_portfolio_adoption` 同屬 UC-18 對客展示核定範圍，不是新的商業問題，不套用閘門即是繞過既有授權。Round 2 已在 `_DISPLAY` 字典新增 `"get_member_portfolio_execution_outcome": DEDICATED_MEMBER_PORTFOLIO`，與上述兩者同一對應；`list_member_portfolio_withdrawable_authorizations`（撤回用途入口）與顧問／主管讀取不在 `_DISPLAY` 判定範圍內，維持不受影響。同一輪也把 `MemberPortfolioService.execution_outcome` 的讀後重查從「只在已接線 `executions` provider 時才執行」改為恆定執行（`service.py`），否則未接線時讀中發生的版本變更或用途撤回仍可能回傳讀取開始時捕捉的舊自述快照。兩處修改均為既有模式/既有重查邏輯的最小追加，細節見 [`tests/modules/member_portfolio/ux5-execution-outcome-host.md`](../../../../tests/modules/member_portfolio/ux5-execution-outcome-host.md) 的「Round 2」小節。**Round 3 更動**：讀後重查（`confirm_fresh`）本身仍是「先擷取 M02 version/state，其後才讀 `_decisions`」的順序，`_decisions` 讀取期間的競速不會反映在已擷取的版本上；改為 `_decisions` 讀取**之後**才重新 `_record`／`_binding` 取得這次重查自己的 version/state。**Round 4 更動（本卡）**：Round 3 的修法把「重新 `_record`／`_binding`」放在 `_decisions` 之後沒錯，但 `_record` 內部仍是「先讀 M02 version/state，再透過 `_visible`→`_binding` 讀 M01 `profile_version`」的舊順序，且其後又呼叫一次 `_binding`（兩次 M01 讀取）；M02 的版本快照仍在這兩次 M01 讀取**之前**就已固定，讀中若有寫入落在這兩次 M01 讀取期間，一樣不會反映在比對用的版本上。改為把 `profile_version`／`customer_for`／`advisor_is_authorized`／`eligibility.contract` 這些會讀 M01（或等效外部埠）的查核全部移到最前面執行，執行完才取一次權威 M02 `_read`（這之後不再有任何可能阻塞的讀取），用這次重查自己已解出的 `profile_version` 直接傳給 `_binding`（新增關鍵字參數，預設沿用舊的自行查詢行為，僅這一處重查呼叫傳入既有值），避免 `_binding` 內再次讀 M01。詳見下方「Round 4」小節。**Round 5 更動（本卡）**：Round 4 把 `eligibility.contract`（重讀契約權益）與 `profile_version` 等會阻塞的查核一併移到 `_read` 之前，但兩者之間的**先後順序**本身仍是先讀 `eligibility.contract` 再讀 `profile_version`；`profile_version` 是唯一真正會等待 M01 真實鎖的呼叫，一筆契約權益停權（`contracts_entitlements/service.py` 的 `suspend_entitlement`，寫入的是 `synthetic.py:_read_services` 查詢的 M02 契約權益 repository，不是 `_read` 讀的會員工作區 aggregate）若恰好落在 `profile_version` 等待 M01 鎖期間，就會被已經讀在它前面、尚未反映停權的 `service` 快照漏掉，`_binding` 因而誤判為仍綁定，重查比對的 `version` 又只看工作區版本（未變），整體放行舊的可信成交與損益數值。改為先讀 `profile_version`（讓它先完成可能的 M01 等待），等待期間若有停權落地，之後才讀的 `eligibility.contract` 便會讀到新狀態；`_read`（工作區 aggregate）維持不變、仍是最後一次讀取。詳見下方「Round 5」小節。 |
| 正式組裝未接外部來源 | `contracts_entitlements/plugin.py` 不在本卡 `write_scopes`，本卡未注入任何 `ExecutionEvidencePort`。**Round 2 退修勘誤**：首輪此列聲稱「正式環境呼叫此路由固定得到 `unavailable: "no_provider"`」不符實際組裝——`plugin.py:86-96` 只在 `world_for(runtime)` 非 `None` 時才掛載 `member_portfolio` 路由（含本端點）；`synthetic_world.py:319-325` 的 `world_for` 在 `environment=="production"` 或 `synthetic_providers=False` 時回傳 `None`。本機以 `PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)` 組裝並以 `TestClient` 送出同一路徑，實得 `404 Not Found`（路由未掛載，與本文件開頭「首個反例」的 DEV-8 之前基準同一回應，而非 200 搭配 `no_provider`）；以 `PlatformConfig(environment="test", synthetic_providers=False)` 同樣得到 404（註冊路由數為 0），改 `synthetic_providers=True` 才註冊 1 條路由（未登入得 401，即路由存在）。只有在這個「`synthetic_providers=True`」的測試／開發組裝內，因為本卡仍未注入任何 `ExecutionEvidencePort`，已登入且有效案才會看到 `unavailable: "no_provider"`；自述欄位（`adoption_status`／`execution_status`／`report_id`／`reported_at`／`reported_execution_at`）照常填入，成交群組（`verified_execution` 起到 `evidence_ref` 止）全數為 `null`／`[]`，不產生任何損益數值。正式（production）環境下這條路由本身是否、何時掛載，待 M02／平台 steward 在上一節「待協調的公開契約及消費者」第 1、4 點核定；本卡不得、也未在 production 啟用合成來源或擴大這個組裝邊界。 |
| `apps/admin/.../api.ts` | 新增 `MemberPortfolioApi.executionOutcome(contract, decisionId, signal?)`，固定打上述路徑，不帶 `purpose` 參數；沿用既有 `request()` 的 401/403/其餘非 2xx 分流，409（`MEMBER_WORKSPACE_CHANGED`）走一般分流交呼叫端處理。 |
| `apps/admin/.../ExecutionOutcomesPanel.tsx` | 新檔。`useExecutionOutcome` 比照既有 `useReportEvidence`：同一時間只開一筆查詢，`AbortController` 隨 `[api, workspace]`（fetcher／工作區快照）變動而取消並重置；工作區本身已經在契約切換（`key={contract}`）與版本切換（`key={view.data.version}`）時整組卸載重掛，兩者疊加後任何遲到回應都不會出現在新的會員、身分或工作區上下文。畫面文案對齊 [S10.2](../../../../docs/ux-v5/text/S10_2.txt)：按鈕「檢視實績證據」／「收合實績證據」；本人自述與可信成交分兩個 `<section>`呈現、互不推導；`unavailable` 非空或 `verified_execution` 為 `null` 時顯示「實際執行與報酬未知」字樣（未接來源／尚無來源兩種明確區分文案）；`gaps` 非空時列出中文缺項清單且恆不顯示 `net_profit_minor`；`version`／`previous_version`／`change_minor`／`correction_reason` 原樣顯示，前端不重算；409 顯示「工作區於查詢期間已變更，請重新查詢」並提供重新查詢按鈕。所有顏色與間距沿用既有 `member-fields`／`member-actions`／`StatePanel`，未新增色票或版面。 |
| `MemberPortfolioScreen.tsx` | `WorkspaceContent` 新增 `api` 參數並建立 `outcomes = useExecutionOutcome(api, stale ? null : data, onExpired)`；`canViewOutcome` 需同時滿足未過時、`reportingPending` 未決、且目前可見的 `authorization.scopes` 含 `member_execution_reporting`（僅前端便捷判斷，伺服器仍為唯一權威）；逐一 `DecisionCard` 再疊加 `!!row.publication_id`（無發布即無按鈕）後才掛載面板。 |
| 測試 | [`test_ux5_execution_outcome_http.py`](../../../../tests/modules/member_portfolio/test_ux5_execution_outcome_http.py) 經正式 `create_router` 建置第二個路由（與正式 HTTP app 共用同一 aggregate store，僅另掛測試用 `ExecutionEvidencePort`），覆蓋未接線恆未知且零異動、跨租戶／錯會員／未發布／缺 `REPORTING` 的 404、可信成交與自述分流且零內部識別碼外洩、讀中版本變更的 409、缺資料不產生損益、同鏈兩版更正的版本與差額。[`ux5-execution-outcome-panel.test.mjs`](../../../../tests/modules/member_portfolio/ux5-execution-outcome-panel.test.mjs) 以正式 App 建置覆蓋面板文案、無發布或無用途授權時不掛按鈕、409 重新查詢、403／404 拒讀、以及收合重開／切契約／切身分三種遲到回應情境。 |

本卡未變更：`api/openapi.yaml`、`database/catalog.json`、`config/rbac-matrix.csv`、任何 SDK 產生檔、
`contracts_entitlements/plugin.py`、事件契約，以及上一節列出、仍待
API／資料／授權／UI steward 協調的任何事項（外部來源、KPI／PRICING 內部用途、落庫與保存政策）。
Round 2（Codex 首輪獨審退修）已將「存取控制」列更新為把本端點併入 `compliance/entrypoints.py` 的
既有公司能力閘門，並修正 `member_portfolio/service.py` 讀後重查在未接線來源時的缺口；這兩處不屬於
本節原「本卡未變更」清單，詳見上表與 [host.md](../../../../tests/modules/member_portfolio/ux5-execution-outcome-host.md) 的「Round 2」小節。
上一節「待協調的公開契約及消費者」第 1、3、4 點的狀態不因本卡而變；本卡只是把第 1 點建議的唯讀
端點從「建議」實作為「存在但未經 steward 核定為正式對外契約」的具體路由與畫面，供後續協調與驗收
使用。母卡 UX5-MEMBER 仍保留 S09.1、S09.2、S10.1、S10.2 正式瀏覽器驗收、目的與計算方法核定及最終
UC-09／10 驗收。

---

## UX5-MEMBER-DEV-13 用途隔離、口徑並列與更正版對照擴充

本節補記 `UX5-MEMBER-DEV-13` 於模組內完成之可配置實作（所有未核定業務參數仍標 `TBD`，不代表核准上線）：

- **G16 用途隔離**：`GET .../execution-outcome?purpose=service|internal_business_analysis` 預設 `service`；`internal_business_analysis` 拒絕會員本人呼叫（403 `MEMBER_PURPOSE_FORBIDDEN`），且在呼叫 provider 前強制檢查工作區 `authorization.scopes` 含 `internal_business_analysis`（否則 `access_denied`、provider 零讀取）及獨立 provider `ExecutionAccess`。
- **G17 多口徑分欄**：新增 `member_return_bps`（可空、`return_method_status="TBD"`）、`model_reference` 與 `pool_reference`（經唯讀 `BenchmarkReferencePort`），與本人實績分欄呈現且互不替代。
- **G19 原版與更正版並列**：新增 `original_version`、`original_net_profit_minor`、`original_period_start`、`original_period_end`、`previous_net_profit_minor`、`previous_period_start`、`previous_period_end`；期間改變時不計算偽造差額，缺成本／入出金／成交時報酬率與淨損益皆保持 `null`。
- **G15 合成轉接**：`SyntheticExecutionEvidenceAdapter` 僅在顯式註冊測試／開發資料時回應；未註冊情境嚴格維持 `no_source`／未知，跨領域接合差異集中於 [`complete-flow.patch`](complete-flow.patch) 並記於 [`complete-flow-verification.md`](complete-flow-verification.md)。
