# 2026-12-20 治理、會員與財會進度核讀

固定基準：`8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`。本次為唯讀程式核對，未重跑產品、PG 或瀏覽器測試。PR #317/#321 已合併，不能沿用先前待合併狀態。

本段包含 9 項發現；G20-07／08／09 是已有診斷、最新產品仍未修的具體缺陷，不能因診斷 PR 合併而結案。

## G20-01｜M01 收件清單已進正常 router，尚未形成可操作的工作清單

狀態：**MERGED_PARTIAL**；優先：P1。接回：UX5-PROFILE-W01, UX5-PROFILE-W02, UX5-PROFILE-W03, UX5-PROFILE-W04。

PR #321 已合併，GET /legendflow/registrations → M01Controller._list_registrations → service.list_legendflow_registrations，加上 FetchM01Api.listLegendFlowRegistrations 已存在。Customer360Screen 仍以 RegistrationLookup 要求人員輸入註冊收件 UUID；全域 work-items 的 DEFAULT_SOURCES 未包含 M01。新 GET 未納入中央 OpenAPI 與 RBAC。清單 validated 是網站同步資料的狀態，不是人工核對完成。

### 要修正或接續

1. 由 API/RBAC steward 晉升既有 registration-queue-http-contract，更新產生器、OpenAPI、operation catalog、strict response schema、RBAC 及正反 fixture；沿用六角色與條件欄位，不把角色條件抹平。
2. 沿既有 work-item source extension 接收件佇列；清單選取帶 customer_id、registration id、version 進同一 Customer360，進詳情重讀並核對歸屬及版次，取代日常工作必須手輸 UUID 的入口。
3. UI 遇 409 registration_list_changed 丟棄舊頁／游標後重讀；403 換權限清資料、503 保持待查；變更版本使舊待送核對結論失效，草稿可參照但不可默默套新版。
4. 人工核對綁固定 profile 版；更正要求／通知查原筆並回網站補正，不代客上傳，不重做會員註冊前台。

### 正常、例外、退回、恢復驗收

| 路徑 | 必須觀察的結果 |
|---|---|
| 正常 | 合成網站註冊完成事件 → 待核對清單 → 點選進同一客戶原件及逐題答案 → 核對固定版本 → 下游 UC03/04 讀取正式結果；正常入口不要求貼 UUID。 |
| 例外 | 缺原件 503、錯身分 403、清單換版 409 都清除過期選取；不得用空清單或舊件冒充目前資料。 |
| 退回 | 列具體錯誤回網站更正；客戶提交新版本後與原件並排比較，不覆寫原始答案。 |
| 恢復 | 退出後重進可取原更正要求、原通知回執及新資料；通知 unknown 只查原筆不再送，重播事件不重複派核對。 |

**成效指標：** 有效待核對事件漏接數、由清單至完成核對工時、錯版核對及重複更正率；不是後台建檔數。

### 程式與既有證據

- [apps/api/src/modules/customer_identity_application/http.py · L15](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/customer_identity_application/http.py#L15-L17)
- [apps/api/src/modules/customer_identity_application/http.py · L100](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/customer_identity_application/http.py#L100-L111)
- [apps/admin/src/features/customer_identity_application/api.ts · L243](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/customer_identity_application/api.ts#L243-L250)
- [apps/admin/src/screens/onboarding.tsx · L34](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/screens/onboarding.tsx#L34-L98)
- [apps/api/src/longhao_platform/work_items.py · L325](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/longhao_platform/work_items.py#L325-L332)
- [database/proposals/ux-v5/profile/registration-queue-http-contract.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/database/proposals/ux-v5/profile/registration-queue-http-contract.md)
- [tests/modules/customer_identity_application/ux5-registration-queue-router-client.md · L46](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/customer_identity_application/ux5-registration-queue-router-client.md#L46-L51)

可重用測試（本輪未執行）：`tests/modules/customer_identity_application/test_ux5_registration_queue_router_client.py`, `tests/modules/customer_identity_application/ux5-registration-queue-client.test.mjs`。

界線：這些測試已存在，本次僅讀碼未執行；原件持久化與正式 LegendFlow 介接另需驗收。

## G20-02｜M04 已有 PostgreSQL 持久化與原提交恢復，正式 DDL 與部署組裝仍有接續工作

狀態：**MERGED_PARTIAL**；優先：P1。接回：UX5-AML-W03, UX5-AML-W04, UX5-AML-W05, UX5-OPS-W02, UX5-OPS-W05。

PR #318 的 PostgresRepository 已實作隔離角色、tenant transaction、CAS、狀態／稽核／outbox 同交易，HTTP 與 worker 都可使用 configured_repository；缺設定會拒絕，不回退記憶體。正式部署仍依賴三份 proposal DDL，database/migrations 目前只有 0001–0004。plugin 讀取 runtime.aml_adapters，但標準 bootstrap 尚未提供此參數；可信宿主組裝、正式套件及權威 ports 需由平台接續。既有跨程序 PG 測試使用合成 archive、身分與 provider，不等於正式通路驗收。

### 要修正或接續

1. Data steward 把 M04/001、002 與 filing-lifecycle.sql 審核晉升編號 migration；沿既有表與受限角色，不讓 worker 另造測試專用正式 schema。逐項處理原文件列出的 screening 欄位、application 歷史關聯、clearance expired CHECK、automation_runs、跨事件稽核鏈與歷史無原件情況。
2. Platform/Build steward 提供受信 API/worker 組裝點及 psycopg 正式依賴；先注入有效 archive/screening/evidence/applications/original_payments，再 discover M04。沿用現有 plugin，不再新增旁路。
3. 正式保存、身分職權、受限物件供應端與歷史回填要有可重跑演練；DB rollback 後的未引用物件由對帳處理，不虛造歷史內容。
4. 新 repository 的同租戶序列化及清單載入量需容量驗收；不能以十項持久化測試通過推定整體吞吐量。

### 正常、例外、退回、恢復驗收

| 路徑 | 必須觀察的結果 |
|---|---|
| 正常 | 在晉升後正式 schema 的隔離測試環境由標準宿主掛載，核決特定版本→原提交意圖→原回執→受限結案，逐筆原件可讀且可追。 |
| 例外 | 缺 DB/角色/原件/必要 ports 即不可用；不得自動換 memory 或把 missing 說成查無命中。 |
| 退回 | 申報退補形成新版本、原申報及核准鏈保留；歷史缺原件標缺口且禁止冒充已復原。 |
| 恢復 | 跨 API/worker 程序退出後以原意圖查回，提交與回執不得重複；故障交易的業務、稽核、outbox、收據一致回滾，重新讀取仍隔離。 |

**成效指標：** 申報可追原件完整率、待查時間、跨程序恢復後重複提交數、失敗回滾一致率；不以申報件數多寡考核。

### 程式與既有證據

- [apps/api/src/modules/aml_cft/postgres_repository.py · L52](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/postgres_repository.py#L52-L131)
- [apps/api/src/modules/aml_cft/repository.py · L98](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/repository.py#L98-L107)
- [apps/api/src/modules/aml_cft/plugin.py · L56](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/plugin.py#L56-L106)
- [apps/api/src/longhao_platform/app.py · L89](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/longhao_platform/app.py#L89-L114)
- [workers/tasks/aml_cft/__init__.py · L27](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/workers/tasks/aml_cft/__init__.py#L27-L34)
- [tests/modules/aml_cft/ux5-persistence-recovery.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/aml_cft/ux5-persistence-recovery.md)
- [database/proposals/ux-v5/aml/filing-lifecycle.sql](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/database/proposals/ux-v5/aml/filing-lifecycle.sql)

可重用測試（本輪未執行）：`tests/modules/aml_cft/test_ux5_persistence_recovery.py`, `tests/modules/aml_cft/verify_filing_schema.py`。

界線：本次未啟動 PG 或重跑測試；PR 文件中的 142/10 計數屬原候選實跑記錄，子集不可重複相加。

## G20-03｜S17.3 已有原生 API／申報生命週期，正式外部申報仍維持核定門檻

狀態：**MERGED_PARTIAL**；優先：P1。接回：UX5-AML-W01, UX5-AML-W02, UX5-AML-W04, UX5-AML-W05。

http.ROUTES 已含 get_aml_filing、command_aml_filing；不能再寫 S17.3 完全沒有。中央 operation catalog 尚未含這兩項。AmlCftService 明確拒絕 production 或非 fake filing_provider；這是 BIZ-AML-01／provider approval 的既有關閉門檻，不可用工程改旗標宣告核定。正常自動檢核與人工例外的分界需持續保留。

### 要修正或接續

1. 依現有 filing API 提案由 steward 同步中央契約、RBAC、產生型別與相容 fixture，保留受限詳情和中性對外摘要分界。
2. 對真 provider／人工申報受控回存做明確 readiness 清單；核定方式及正式申報通路未定時保持關閉，先完成本庫可交付的 adapter 與測試。
3. UC17-D 解除限制確認 downstream 已生效；「專責已核決」和「客戶權益已更新」分開顯示，不因技術恢復自動全部解除。

### 正常、例外、退回、恢復驗收

| 路徑 | 必須觀察的結果 |
|---|---|
| 正常 | 正常檢核自動留存；只有命中、補查或需核決才進專責工作台；核准精確申報版本與受控回執可追。 |
| 例外 | 無回應為 unknown；一般業務、客服、搜尋、匯出只見必要中性服務狀態。 |
| 退回 | 補證與補正分開，每次指定缺漏並保持適用期限來源；新版本重新核准。 |
| 恢復 | 查原申報與原解除事件，重送原核決後核對指定範圍生效；不可解除其他契約限制。 |

**成效指標：** 人工例外占比及原因、到期核查完成率、中性狀態同步時間；不得用少申報或少命中當績效。

### 程式與既有證據

- [apps/api/src/modules/aml_cft/http.py · L168](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/http.py#L168-L177)
- [apps/api/src/modules/aml_cft/service.py · L114](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/service.py#L114-L142)
- [apps/api/src/modules/aml_cft/service.py · L481](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/aml_cft/service.py#L481-L580)
- [database/proposals/ux-v5/aml/filing-http-contract.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/database/proposals/ux-v5/aml/filing-http-contract.md)
- [tests/modules/aml_cft/ux5-filing-native-entry.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/aml_cft/ux5-filing-native-entry.md)

可重用測試（本輪未執行）：`tests/modules/aml_cft/test_ux5_filing_native_entry.py`, `tests/modules/aml_cft/test_ux5_filing_lifecycle.py`。

界線：正式通路與法定政策由既有決策流程核定，本報告不代替法律合規認定。

## G20-04｜OPS 治理入口已合併，中央事件與非合成組裝仍阻塞可用閉環

狀態：**MERGED_PARTIAL**；優先：P0。接回：UX5-OPS-W01, UX5-OPS-W02, UX5-OPS-W04, UX5-OPS-W05。

create_app → create_recovery_router → compose_recovery 掛原恢復3條、資安4條、個資3條、供應商3條。無來源時 _Unavailable.allowed=False，已登入回403，而非預設503。configure_governance 僅允許 synthetic；create_app 只在 existing_world 有值掛此 router。即使配齊受控來源，官方 EventCatalog 尚無三個 changed 事件，合法命令在寫入前回 EVENT_CONTRACT_NOT_REGISTERED 並全部回滾；測試正向使用 proposal catalog。這不能被解讀為正式治理流程已可用。

### 要修正或接續

1. Integration steward 晉升既有十條治理 API、RBAC 與 operations.security_incident_changed、operations.privacy_request_changed、operations.vendor_governance_changed 三事件，保留 action/status/aggregate 的原契約及兼容性。
2. 以官方 catalog 經正常平台入口完成正向命令，逐筆核對 aggregate、audit、receipt、outbox；不得以測試 proposal registry 或直接呼叫 handler 宣告正式接通。
3. 補本庫非合成 runtime 的正式 ports/持久化組裝，逐案職權、原件、核准與原回執由可信來源提供；UI 維持同一工作台。沒有來源保持拒絕，不能為了 demo 預設允許。
4. 保留已合併的同 runtime 重建與 router 實作；追加跨程序及登入恢復，不重做13路由。

### 正常、例外、退回、恢復驗收

| 路徑 | 必須觀察的結果 |
|---|---|
| 正常 | 正式 catalog＋隔離可信 fixture，從實際 UI 依次受理、調查、核准、處置及查原回執；資安、個資、供應商三鏈均有正向且無重複副作用。 |
| 例外 | 缺來源或職權回拒絕且清敏感資料；未核定通知、保全或退出證明不可標完成；官方 catalog 不再因缺這三事件而失敗。 |
| 退回 | 主管退回缺證項，承辦在原案新版本補齊再送，不覆寫前版核准。 |
| 恢復 | 換登入、應用程序重啟後找回原 command/receipt；unknown 只查原筆；逾時或撤權不追加通知／處置；不同客戶及服務範圍不受影響。 |

**成效指標：** 需要處置案件到結案時間、原回執完整率、重複通知/重複處置數、錯誤範圍影響數。

### 程式與既有證據

- [apps/api/src/longhao_platform/http.py · L173](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/longhao_platform/http.py#L173-L184)
- [apps/api/src/modules/recovery/http.py · L55](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/recovery/http.py#L55-L66)
- [apps/api/src/modules/recovery/composition.py · L23](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/recovery/composition.py#L23-L32)
- [apps/api/src/modules/recovery/composition.py · L73](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/recovery/composition.py#L73-L119)
- [tests/modules/recovery/test_ux5_governance_composition.py · L180](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/recovery/test_ux5_governance_composition.py#L180-L187)
- [tests/modules/recovery/ux5-governance-composition.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/recovery/ux5-governance-composition.md)

可重用測試（本輪未執行）：`tests/modules/recovery/test_ux5_governance_composition.py`, `tests/modules/recovery/ux5-privacy-workbench.test.mjs`, `tests/modules/recovery/ux5-security-incident-workbench.test.mjs`, `tests/modules/recovery/ux5-vendor-workbench.test.mjs`。

界線：本次只驗碼與現有測試斷言，未重跑；同 runtime 重建不是跨程序 DR。

## G20-05｜正式支出／應付與成本來源仍缺，服務成本證據及 KPI 顯示已有局部進展

狀態：**IMPLEMENTATION_GAP**；優先：P1。接回：UX5-LEDGER-W03, UX5-LEDGER-W05, UX5-KPI-W03, UX5-KPI-W04, UX5-SERVICE-W05。

M14 已有收款、清算、收入認列、退款及會計匯出；現有 operation catalog 未見支出/供應商應付/付款/成本分攤的正式操作。finance_control.plugin 仍以 InMemoryRepository 和 Fake provider 組裝。成本不是全無程式：service_cases 已有 costs 與 FinanceCostPort，但 plugin 接 SyntheticFinanceCosts；Analytics.ModuleFacts._statement 讀 SyntheticWorld M14.services.analytics_cost_statement，缺時維持 unknown。新增成本頁/跨頁核對不能補足成本提供端。

### 要修正或接續

1. 接回原 UX5-LEDGER W03：在既有財會工作台補支出/應付原件、期間、幣別、稅、費用類別、成本動因及分攤版本；供應商/AI/資料/人工/履約等由正式來源接入，未知保留未知。
2. 由契約/data steward 定義同一來源識別、版次、金額、有效期與最小披露的成本 read port；M13 履約和 KPI 讀財會確認同一來源，不能各自手填成本或複製帳。
3. 正式 repository/UoW、成本認列/沖銷、來源回查、月結完整性由本庫實作，外部帳單/provider 連接另標未連；不能全部歸類外部等待。
4. 保留 existing cost evidence/parsing/conservation；同一來源跨服務分攤總和守恆、稅與未稅口徑一致、來源未完整時貢獻不可計算。

### 正常、例外、退回、恢復驗收

| 路徑 | 必須觀察的結果 |
|---|---|
| 正常 | 核定支出/應付原件→期間成本→分攤→服務案件與三鏈 KPI 同來源下鑽，摘要與明細在同 as_of/version 守恆。 |
| 例外 | 缺成本、來源晚到、部分授權明細或不同口徑顯示各自狀態，不補0、不把合法授權子集誤判帳錯。 |
| 退回 | 退回帳單/分攤依據並保留前版；已關帳更正走核准追調，不回改歷史結算。 |
| 恢復 | 同事件重播、分攤重跑或來源重送不重複費用；跨頁/重登/重啟後同期間總額及已核定版本一致。 |

**成效指標：** 財會確認未稅認列收入減可歸屬費用/佣金的淨貢獻；成本可追溯率、缺件數、關帳阻塞及錯誤分攤重工。

### 程式與既有證據

- [apps/api/src/modules/finance_control/plugin.py · L65](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/plugin.py#L65-L91)
- [apps/api/src/modules/service_cases/plugin.py · L82](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/service_cases/plugin.py#L82-L112)
- [apps/api/src/modules/service_cases/costs.py · L218](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/service_cases/costs.py#L218)
- [apps/api/src/modules/analytics/module_facts.py · L490](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/analytics/module_facts.py#L490-L511)
- [apps/api/src/modules/analytics/module_facts.py · L592](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/analytics/module_facts.py#L592-L613)
- [api/operation-catalog.json](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/api/operation-catalog.json)
- [project/ux-v5-workpackets/UX5-LEDGER.md · L45](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/project/ux-v5-workpackets/UX5-LEDGER.md#L45-L49)

可重用測試（本輪未執行）：`tests/modules/analytics/test_ux5_cost_source_evidence.py`, `tests/modules/analytics/test_ux5_cost_completeness.py`, `tests/modules/analytics/ux5-cost-conservation.test.mjs`。

界線：AP 缺口依實際 operation catalog 與程式搜尋判定；已有成本證據邏輯應重用，不可描述為所有成本都沒做。

## G20-06｜退款與獎金沖回有業務實作，剩正式持久化及同鏈金額驗收

狀態：**MERGED_PARTIAL**；優先：P1。接回：UX5-REFUND-W02, UX5-REFUND-W03, UX5-REFUND-W04, UX5-REFUND-W05, UX5-BONUS-W01, UX5-BONUS-W04, UX5-LEDGER-W04, UX5-OPS-W02。

FinanceControlService 已有先保存原退款識別再查/呼叫 provider 的分段流程、重複回呼去重、earned/unearned/tax 分錄與 finance.refund_confirmed；CommissionService 有 confirmed_refund basis、原 entry＋refund 去重及按原認列比例追調。兩模組 plugin 仍 memory/fake，所以方法內 transaction 不足以證明跨程序持久化與真正出款。

### 要修正或接續

1. 沿原 M14/M12 repository ports 補正式持久化與核定 provider 回執投影；原退款命令、provider key、核准版本、分攤 snapshot 與原獎金 entry 全鏈可查。
2. 把 UC16退款、UC15認列/獎金及UC21恢復用同一已合併版本串驗：實際成功才調帳/追調；unknown 不標付清、不新建第二退款，確認失敗走核准的原意圖恢復。
3. 財會確認 E 取已賺取未稅收入，既有收入已含的退款沖銷不可再扣一次；佣金追回是另一目的的負調整，重播同事件仍只一次。
4. 退款原因區分重複扣款退還與終止指定服務；終止生效與現金完成分開，另一契約保持正常。

### 正常、例外、退回、恢復驗收

| 路徑 | 必須觀察的結果 |
|---|---|
| 正常 | 已生效契約、分期履約認列及獎金→部分退款→原認列/預收/稅分拆→原受領人追調；每個金額及來源識別一致。 |
| 例外 | unknown 僅讀原退款/回執，未獲權威結果不得新鍵重送或付清；未核定政策只能試算。 |
| 退回 | 歸屬爭議回原歸因、政策或金額缺漏退原責任人；補正版本仍連原款與原批次。 |
| 恢復 | 在兩段持久化邊界重啟，原回執查回及重複 webhook/inbox 不多退款、不重扣 E、不重沖獎；另一契約權益不變。 |

**成效指標：** 未解 unknown 金額及天數、重複退款/沖回筆數、原款至財會分錄/獎金調整可追溯率。

### 程式與既有證據

- [apps/api/src/modules/finance_control/service.py · L1267](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/service.py#L1267-L1374)
- [apps/api/src/modules/finance_control/service.py · L1392](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/service.py#L1392-L1490)
- [apps/api/src/modules/finance_control/plugin.py · L65](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/plugin.py#L65-L74)
- [apps/api/src/modules/commissions/service.py · L427](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/commissions/service.py#L427-L475)
- [apps/api/src/modules/commissions/service.py · L479](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/commissions/service.py#L479-L573)
- [apps/api/src/modules/commissions/plugin.py · L65](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/commissions/plugin.py#L65-L89)

可重用測試（本輪未執行）：`tests/modules/finance_control/test_m14_uat.py`, `tests/modules/commissions/test_uat.py`, `qa/test_ux_v4_finance.py`, `qa/test_ux_v4_recovery.py`。

界線：本次未執行付款、退款或產品測試；現有合成流程不等於正式金流接通。

## G20-07｜退款送核回應遺失後仍可換鍵重建申請，PR186 只有診斷

狀態：**CONFIRMED_UNFIXED**；優先：P0。接回：UX5-REFUND-W01, UX5-REFUND-W03, UX5-OPS-W02。

目前 RefundDraft 把 submitKey 存在可清除的 preview 中，每次 calculate 重新產生；submit 失聯只顯示錯誤，沒有獨立待決意圖。正式 API 能依已知原鍵重播，但 list_refunds 無原意圖鍵定位，詳情須先知道 refund_id，RecoverySources 僅涵蓋已有 provider_idempotency_key 的出款。#186 診斷記錄重複的是待覆核申請，並非已觀察到重複出款。該檔目前最後產品變更仍為 #75，缺陷沒有因診斷合併而消失。

### 要修正或接續

1. 把原送核意圖獨立於可編輯試算結果保存，綁操作身分、租戶、原付款、原鍵、精確本文與版次；開始送出即進 pending/unknown，未知結果時不能重新試算後當新案送出。
2. 由 M14 與契約 steward 補受權原意圖查詢，返回可核對原本文/金額/歸屬的原申請識別與狀態；不可依同額、時間或清單排序猜原案。
3. 重算、改欄位、回到付款及整頁重掛都先找回待決意圖；已受理開原案，僅權威確認可重試才按原鍵原文恢復。跟核准後的退款 provider 恢復分開。

### 正常、例外、退回、恢復驗收

| 路徑 | 必須觀察的結果 |
|---|---|
| 正常 | 原退款試算→送交獨立覆核→同一申請詳情，只有一個待覆核案；尚未核准無出款/分錄。 |
| 例外 | 送核回應遺失顯示待查並保留原意圖；變更表單或重算不允許另建案，不把 unknown 當明確失敗。 |
| 退回 | 正式退回後以原案流程補正並重核，原版理由及金額仍可追；不是用新案覆蓋前案。 |
| 恢復 | 原樣重算、編輯重算、整頁重掛三種正常使用者恢復均查回同一申請；換帳不見前帳資料；原鍵原文可重播，改文同鍵拒絕，不增加出款。 |

**成效指標：** 送核結果不明待查時間、同意圖重複待核案數；出款數另列，不能混稱重複退款已發生。

### 程式與既有證據

- [apps/admin/src/features/finance/RefundDraft.tsx · L21](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/finance/RefundDraft.tsx#L21-L81)
- [apps/admin/src/features/finance/RefundDraft.tsx · L91](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/finance/RefundDraft.tsx#L91-L136)
- [apps/api/src/modules/finance_control/service.py · L1157](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/service.py#L1157-L1191)
- [apps/api/src/modules/recovery/sources.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/recovery/sources.py)
- [tests/modules/refund/ux5-refund-intent-reproduction.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/modules/refund/ux5-refund-intent-reproduction.md)

可重用測試（本輪未執行）：`tests/modules/refund/test_refund_intent.py`, `tests/modules/refund/ux5-refund-intent.repro.mjs`。

界線：這是基於現有診斷紀錄及最新程式仍保留相同行為的查核；本輪未重跑診斷。

## G20-08｜收入認列仍跨幣累加後取第一筆幣別，PR191 只有診斷

狀態：**CONFIRMED_UNFIXED**；優先：P0。接回：UX5-LEDGER-W01, UX5-LEDGER-W04, UX5-LEDGER-W05, UX5-BONUS-W01, UX5-KPI-W04。

FinanceControlService.run_revenue_recognition 772–812 入選後直接加總 schedule.untaxed_amount，829–831 以 included[0] 選幣別，834–858 建立單幣 RevenueRun。現行契約只有一組帶幣別金額，不能表達混幣總和。#191 保留四個混幣診斷與單幣對照，產品檔此處仍相同；診斷未覆核或過帳，不能把它誇大成已發生真實錯帳。

### 要修正或接續

1. 沿原 W04 在建立認列批次前驗入選排程幣別；現有單幣契約下異幣集合應原子拒絕，包含 dry-run，回可理解的幣別問題。不得擅自換匯或取首筆幣別。
2. 保留同幣多筆、零值、退款保留額、同鍵重試、覆核及過帳正常路徑；拒絕不建立批次、金額、冪等成功結果或 outbox，只留規定拒絕稽核。
3. 若未來業務要跨幣，另經明確報表/換匯政策及契約設計；本修正不引入未核定匯率。

### 正常、例外、退回、恢復驗收

| 路徑 | 必須觀察的結果 |
|---|---|
| 正常 | TWD 多筆與 USD 多筆各能獨立認列，金額、幣別、排程及未稅基礎一致。 |
| 例外 | 混幣不論輸入順序或 dry-run 都在建批次前拒絕，除拒絕稽核外無業務寫入。 |
| 退回 | 操作者依幣別拆開選案後再試算/送核，原被拒紀錄可追，不造一個看似成功的空批次。 |
| 恢復 | 同鍵/同文恢復與批次覆核重讀保持同一幣別和入選集合；晚到資料或退款保留額異動須重新比較，不能混入舊批次。 |

**成效指標：** 混幣錯誤認列批次為零、來源排程與金額可追溯率；不以批次數代表財會產能。

### 程式與既有證據

- [apps/api/src/modules/finance_control/service.py · L772](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/finance_control/service.py#L772-L858)
- [tests/diagnostics/ux5-ledger-mixed-currency.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-ledger-mixed-currency.md)
- [tests/diagnostics/ux5-ledger-mixed-currency.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-ledger-mixed-currency.py)

可重用測試（本輪未執行）：`tests/diagnostics/ux5-ledger-mixed-currency.py`, `tests/modules/finance_control/test_m14_uat.py`。

界線：本輪未執行完整診斷；以最新靜態 call path 及原候選記錄核實未修。

## G20-09｜獎金政策 A/B 仍無共同基礎，遲到回應仍可覆寫新結果

狀態：**CONFIRMED_UNFIXED**；優先：P1。接回：UX5-BONUS-W01, UX5-BONUS-W02, UX5-BONUS-W03, UX5-BONUS-W05。

PreviewPanel 只有單一 policy_id、單一結果 state；非同步成功與錯誤直接 setState，沒有本次比較/查詢識別。preview_commissions 每次重新 _compute_lines，回應無共同收入/歸因基礎憑證，因此相同期間截止不保證兩次讀到同一集合。#192 診斷保留收入/促成人變動及雙向遲回情境；PreviewPanel 最新產品變更仍 #27，service 最新 #75。不能描述 A/B 比較已完成。

### 要修正或接續

1. 新增既定 S15.5 正式比較動作，一次固定兩個政策版與共同收入集合/金額、期間/截止、年期、連續性、實際促成及歸因證據；由契約 steward 支援同基礎憑證，而非前端同時呼叫兩次單政策 API 就算完成。
2. 在既有 CommissionWorkbench/PreviewPanel 顯示並排分拆與差額；只有兩側皆完成且共同基礎核對成功才可比較，未知與失敗各自可辨。
3. UI 以請求識別和當前身分/篩選隔離遲到成功及錯誤；不讓舊回應覆寫新一輪政策欄與金額。
4. 所有試算保持 live_payable=false；政策核定與實際批次核定仍各自完成，報表中的率只採核定值或明確假設。

### 正常、例外、退回、恢復驗收

| 路徑 | 必須觀察的結果 |
|---|---|
| 正常 | 由正式工作台選 A/B 版本一次比較；收入、促成人及年期共同基礎一致，拆分總和與差額可解釋。 |
| 例外 | 收入或歸因來源改版/缺漏、單側失敗時不顯示完整可比較結論；沒有收入不算有效政策比較。 |
| 退回 | 政策缺參數退制度權責人，新版重跑同案例，舊比較保留，不替公司自行填率。 |
| 恢復 | A/B 回應雙向亂序、舊成功/舊錯誤晚到、重試及換身分後只接受當次結果；共同基礎失效重新建立，正式應付/付款增量始終為零。 |

**成效指標：** 同基礎可解釋的政策比較比例、資料漂移阻擋數、政策改版成本差異；不把試算次數當效益。

### 程式與既有證據

- [apps/admin/src/features/commissions/PreviewPanel.tsx · L16](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/admin/src/features/commissions/PreviewPanel.tsx#L16-L52)
- [apps/api/src/modules/commissions/service.py · L244](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/apps/api/src/modules/commissions/service.py#L244-L266)
- [tests/diagnostics/ux5-bonus-policy-basis.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-bonus-policy-basis.md)
- [tests/diagnostics/ux5-bonus-policy-basis.mjs](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-bonus-policy-basis.mjs)
- [tests/diagnostics/ux5-bonus-policy-basis.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036/tests/diagnostics/ux5-bonus-policy-basis.py)

可重用測試（本輪未執行）：`tests/diagnostics/ux5-bonus-policy-basis.py`, `tests/diagnostics/ux5-bonus-policy-basis.mjs`, `tests/modules/commissions/test_uat.py`。

界線：本輪未重跑 Node/HTTP 診斷；不將 PR192 已合併當產品修好。
