# 18｜業務與工程決策紀錄

## 1. 使用者已確認

| ID | 已確認內容 | 落點 |
|---|---|---|
| USER-01 | 十四模組全部做完、最大程度平行開發 | scope、AGENTS、parallel plan、14packets |
| USER-02 | LegendFlow客戶UI，Pantheon研究，管理平台為本案核心 | 三方邊界與adapters |
| USER-03 | 先客戶簽署，後KYC/適合度/AML，公司同意後開通 | M02–M04、獨立時間/狀態 |
| USER-04 | Persona可全程產候選，分析師最後修訂覆核簽章 | M05–M07 |
| USER-05 | 分析師簽章核驗後即自動發布 | M07–M09、report.signature_verified |
| USER-06 | 進出/更新訊息重點在對到研究依據 | recommendation series、report links |
| USER-07 | CRM要有續訂、升級、留存的具體業務行動 | M10、source/owner/conversion分離 |
| USER-08 | 自助客戶無業務即行銷/公司；業務離職回公司，新開發者獲後續業務獎金 | M11/M12 |
| USER-09 | 行銷100/50/第三年連續auto25；業務介入30/70；實際未稅服務收入淨退款 | M12與財會來源 |
| USER-10 | 不得修改Pantheon、LegendFlow兩外部專案 | 根AGENTS、adapters、所有packets |

## 2. 可繼續實作、正式啟用前需定案

| ID | 問題／目前明確建議 | 決定owner | 不中斷開發的方法 | 正式啟用門檻 |
|---|---|---|---|---|
| BIZ-CON-01 | 公司承諾/成立/生效條款及先收款文案；p5/p9修訂草案 | 公司法遵/治理 | 狀態與時間分開、versioned模板 | 正式契約/制度版本核定 |
| BIZ-POOL-01 | 斷掉一週解讀為全部付費coverage中斷168h；不是七天沒聯絡 | 營運/業務主管 | 可配置策略、simulation及離職立即移轉 | auto_pool policy approved |
| BIZ-COM-01 | 獎金池總rate未指定，3%僅曾提案 | 經營/財會 | null＋A/B試算fixture | rate與生效日期核定 |
| BIZ-COM-02 | 先30/70後只衰減行銷或整池衰減 | 經營/財會/業務 | 同時支援兩strategy、成本比較 | mode明確選定 |
| BIZ-COM-03 | 業務介入後的未來auto尾隨資格、重啟是否終止 | 經營/行銷/業務 | service lineage＋兩種scenario | 有版本的eligibility規則 |
| BIZ-COM-04 | cohort週年、歸因期限、多人轉換爭議、品質保留/扣回 | 經營/人事/法遵 | 策略參數＋可解釋case review | 制度附件核定 |
| BIZ-FIN-01 | 含稅/未稅定義、憑證、收入期間、科目與四捨五入 | 財會 | 多稅型/服務期fixtures；不得硬除1.05或1.02 | GL/tax/recognition policy approved |
| BIZ-KYC-01 | 問卷版本、服務適合度、refresh及法人受理範圍 | 法遵/審查主管 | versioned問卷與criteria interface | 正式問卷/審查策略核定 |
| BIZ-AML-01 | 名單provider、風險門檻、EDD、監測/申報流程 | AML主管 | restricted adapter fake與例外流程 | provider＋policy＋職責核定 |
| BIZ-RES-01 | 各報告必要覆核、有效期限、Persona pool衝突政策 | 投研/法遵 | policy gates、候選來源分類 | report review policy approved |
| BIZ-SIG-01 | 客戶/分析師簽署證據方式與供應商 | 法遵/資訊 | provider port＋challenge/hash/receipt tests | 方法/供應商驗證與正式設定 |
| OPS-01 | 容量、SLO/RPO/RTO與主機/預算 | 資訊/營運 | NFR文件的工程假設壓測 | 測試證據與採購設定 |
| OPS-02 | 各類保存與銷毀schedule | 法遵/財會/資安 | metadata/hold/cleanup dry-run | schedule核定後才啟刪除 |
| EXT-01 | Pantheon/Agora提供的實際介面與payload | 對接窗口 | 僅本repoadapter/mock/contract | 可取得時本平台sandbox驗證 |
| EXT-02 | LegendFlow身份/session/feed整合 | 對接窗口 | 同上，不改其repo | 可取得時接線驗證 |
| EXT-03 | 金流/訊息/銀行/會計/IdP實際供應商 | 對接窗口 | ports/fakes與mapping | 正式keys和契約確認 |

這些未定案不要求使用者現在逐項回答才繼續開發；本文件把邊界和影響具體化，使十四模組都能實作。正式支付/公司承諾/監管決策等動作在對應設定未核定時fail closed。

## 3. 工程選定基線

Python3.12、FastAPI、React/TypeScript、PostgreSQL16、私有加密object storage、modular monolith、durable worker、transactional outbox/inbox、module ownership、API/event契約先定、十四worktree。這是本平台技術設計；外部專案不必採相同技術。

### ENG-CONTRACT-01｜M14 發票明細識別碼、會計期間與共用契約漂移（2026-11-28，修訂）

`InvoiceLineCreate` 保持建立帳單的 request schema，不要求 client 提供資料庫識別碼；建立或讀取帳單的 `Invoice.lines[]` 必須由 M14 runtime 回傳既有 `finance.invoice_line.id` 為 `invoice_line_id`。退款的 `allocations[].invoice_line_ref` 只能引用同一 tenant、且屬於 `original_payment` 所對應發票的明細；不得以 `contract_service_id` 或任意 UUID 替代。`AccountingExport` 的 M14 runtime 亦必須在建立、確認回覆及讀取回覆中回傳實際 `period_start`、`period_end`。這些是帳務稽核所需的工程契約，並不核定含稅／未稅、GL、認列期間或退款核准等財會業務政策。

目前不可把 `api/build_contracts.py` 視為可安全重生產的唯一來源。它自 `9020b52` 後未更新；其第 454–456、557、564、566、568 行會覆寫 OpenAPI、catalog、schema index、event schemas/examples、registry 及 fixtures。相對地，`f61ba27`、`04bfafc`、`bc570e2`、`28b67e7`、`dbc5332`、`91cb423` 已直接擴充 `api/openapi.yaml`，其中 M01 另擴充 event registry。此刻 OpenAPI 有 152 operations／204 schemas，舊 catalog/index 僅有 142／190；故不得為 M14 執行該 generator，亦不得以只含 M14 的 generator 輸入覆寫已合併的 GAP 契約。

在後述 generator reconciliation 完成前，採用明確、向下相容的暫時規則：`InvoiceLine.invoice_line_id` 與 `AccountingExport.period_start`／`period_end` 必須保留為 OpenAPI response properties，但**不得**列在 shared OpenAPI 的 `required` 清單。這只允許歷史 synthetic fixture 暫時省略三欄；不放寬 M14 runtime，runtime 與其 module tests 仍必須發出並驗證全部三欄。這個 additive compatibility cut 與先前已直接加入 OpenAPI 的 GAP-M02／GAP-M01 契約方式一致，且不會覆寫 catalog、schema index、fixture 或 event registry。

`GAP-M14-FINANCE-READS` 的具體 unblocked next step 是：在既有 M14 branch 的 `api/openapi.yaml`，僅將上述三個 response 欄位由 `required` 改為 properties-only，保留四個新增讀取 operations／page schemas（`list_refunds`、`list_accounting_exports`、`list_revenue_runs`、`list_period_closes`）及既有角色、tenant、cursor/period 限制；不要執行或修改 `api/build_contracts.py`、catalog、schema index、fixtures、events。接著執行 `python3 scripts/validate_contracts.py` 與 `python3 -m pytest tests/modules/finance_control -q`，並以新 SHA 交審。此 scope 不新增 migration、不改外部系統、也不變更付款／退款規則。

integration coordinator 必須在任何下一次 generator invocation 前，於 machine-truth board 建立並指派一個 API schema steward follow-up，暫稱 `GAP-API-CONTRACT-GENERATOR-RECONCILIATION`。其範圍是把上述六個 GAP PR 與 M14 的 operation/schema/event-registry 變更收斂回 generator inputs，重生產並逐項比較所有受寫入檔案，再移除本段暫時相容例外；該後續工作不是 M14 parent 的阻塞前提。

### ENG-CONTRACT-02｜API 契約產生器對帳完成，解除 ENG-CONTRACT-01 暫時例外（2026-12-01）

`GAP-API-CONTRACT-GENERATOR-RECONCILIATION` 已把 `f61ba27`（GAP-M02-CONTRACT-SERVICES）、`04bfafc`（GAP-M03-SUITABILITY-READ）、`bc570e2`（GAP-M07-M08-VERSION-LINK）、`28b67e7`（GAP-M11-POOL-POLICY-API）、`dbc5332`（GAP-M01-READ-APIS）、`91cb423`（GAP-M13-CASE-TIMELINE）及 M14（`2964c4b`、`09a550d`，GAP-M14-FINANCE-READS）直接手改 `api/openapi.yaml`／`events/registry.json` 的全部新增 operation 與 schema，逐項收斂回 `api/build_contracts.py` 的 `OPS`／`S`／`evt()` 輸入：14 個新 operation（`list_applications`、`list_suitability_assessments`、`get_suitability_assessment`、`get_report`、`list_report_versions`、`create_company_pool_policy`、`approve_company_pool_policy`、`get_current_company_pool_policy`、`list_case_interactions`、`list_case_responses`、`list_revenue_runs`、`list_refunds`、`list_accounting_exports`、`list_period_closes`）、20 個新／改 schema（含 `ContractServiceRead`、`SuitabilityAssessmentList`、`ReportVersionPage`、`CompanyPoolPolicyVersion*`、`ApplicationPage`、`CaseInteractionTimeline*`、`CaseResponseTimeline*`、`InvoiceLine`、`PeriodClose`、四個 M14 Page schema），以及 5 個事件的 `M01` consumer 新增。

在暫存複本重新執行 `api/build_contracts.py` 後，逐項比較所有受寫入檔案：`api/openapi.yaml` 語意零差異（舊有 142 operations／190 schemas 不變、新增 14 operations／20 schemas 不丟失，唯一先前差異是 `list_suitability_assessments` 多出不應有的 `ETag` header，已修正）；`api/operation-catalog.json`、`api/schema-index.json`、`mocks/fixtures.json`、`events/registry.json`、`events/schemas/*`、`events/examples/*` 對既有 142 operation／190 schema 零改動，僅新增對應 14 operation／20 schema 項目。因此 `InvoiceLine.invoice_line_id` 與 `AccountingExport.period_start`／`period_end` 的暫時 non-required 例外已解除：三欄恢復列入 `required`，`api/openapi.yaml`、`api/build_contracts.py` 與重生產後的 `mocks/fixtures.json` 同步更新；M14 runtime 本就一律輸出並驗證三欄，此變更只是讓契約追上既有保證。

新增可重跑檢查 `scripts/check_contract_generator_parity.py`：在暫存複本執行 generator 並比較 `api/openapi.yaml`／`api/operation-catalog.json`／`api/schema-index.json`／`events/registry.json`／`mocks/fixtures.json`，任何未來 operation／schema／event／fixture 遺失或 `openapi.yaml` 語意變動都會 fail 並列出項目；往後任何人要再次真正執行 `api/build_contracts.py` 前，應先跑此檢查。

此次對帳同時發現 `scripts/validate_docs.py` 的 UAT 覆蓋與 `config/rbac-matrix.csv` 同步檢查，先前因 `api/operation-catalog.json` 一直是舊 142-operation 版本而從未真正檢查過這 14 個已合併 operation；`config/rbac-matrix.csv` 已依 OpenAPI 的 `x-allowed-roles`／`x-resource-ownership` 機械補上 14 筆。`qa/test-catalog.json` 補上 6 筆 `status: NOT_RUN` 的規劃級 UAT acceptance case（`UAT-M01-013`、`UAT-M03-013`、`UAT-M07-013`、`UAT-M11-013`、`UAT-M13-013`、`UAT-M14-013`），僅依契約已核准的角色／tenant／狀態機行為撰寫 given/when/expected，不代表已執行驗收；實際執行與補齊證據仍屬原 GAP 模組 owner／reviewer 的後續工作。

驗證：`python3 scripts/check_contract_generator_parity.py`、`python3 scripts/validate_contracts.py`（156 operations、210 schemas、47 event contracts）、`python3 scripts/validate_docs.py`（156 operations traced、188 acceptance cases）、`python3 scripts/validate_sql.py` 皆 exit 0；`python3 -m pytest` 對全部 14 個 `tests/modules/*` 目錄逐一執行（finance_control、customer_identity_application、kyc_suitability、report_signature、ownership_pool、service_cases、contracts_entitlements、agora_review、aml_cft、commissions、crm、legendflow_delivery、pantheon_intake、publication）皆 exit 0、zero failure。

## 4. 變更紀錄方式

新決策包含request、理由、owner、影響module/API/schema/UAT、舊新行為與生效日期。已簽/已送/已關帳歷史依原版本保存。業務政策變更不能混在一般bugfix默默改既有計算；外部project修改永遠不在本任務範圍。


## 5. UX v4 產品模型決策（2026-12-11）

| ID | 已確認內容 | 落點／影響 |
|---|---|---|
| USER-11 | 低階線上訂閱服務是訂閱 Pantheon 已存在的標準模型投資組合；會員接收該Portfolio變動訊號及正式研究報告 | docs/ux-v4/01-product-model.md；M05/M07/M08/M09 |
| USER-12 | Pantheon模型Pool是真實資金，但屬另一投資公司法人，不是龍好投顧或會員資金；龍好只保存必要來源、快照及查核引用，不管理該Pool | M05/M08 adapters、資金法人識別、利益衝突及績效分離 |
| USER-13 | 親帶／高階會員有自己的投資組合；Pantheon依該會員條件產生決策訊號，分析師檢視研究並簽署；會員自行決定是否採納並自行向券商下單；Pantheon不代會員下單、不保管會員資金 | docs/ux-v4/01-product-model.md、UC-09/10；無代客下單UI |
| USER-14 | 會員初始KYC／投資屬性、風險及經授權投資紀錄用於匹配既有Portfolio；不得為每位低階會員生成及維護一套新投組 | Portfolio Matching；M03、Portfolio Catalog |
| USER-15 | 正式研究報告為會員共用研究庫，不依會員等級鎖報告；不同服務層級的差異是訊號／組合範圍與實際顧問互動服務 | M07/M08/M09、LegendFlow feed entitlement |
| USER-16 | 分析師需實質檢視相應報告及其支持的決策，得退回、補充或不予確認；簽署綁定確切版本、Decision Event及適用範圍 | M07/M08；不能把簽署設計成形式蓋章 |
| USER-17 | 固定服務方案與核定價格；業務推薦方案，不個別議價；顧問費不依會員投資獲利或損失比例計算 | Service Catalog、CRM、契約、M14財會 |
| USER-18 | 業務機會依來源獨立篩選與派發；同來源、同方案、同規則版本及成熟cohort比較業務成功率；另以整體轉換評估篩選規則品質 | Business Opportunity Center、M10/M11、KPI分析 |
| USER-19 | 升級失敗只結束本次升級機會，客戶保留原有效契約及權益，不視為流失 | CRM狀態機與UAT |

### 5.1 與營業計畫書 v25 的差異處理

v25 原有三層服務及共用研究來源／格式／覆核基礎仍保留。USER-11至USER-19是使用者在2026-12-10至12-11進一步明確化的產品設計。v25部分內容仍描述投資履歷用途、AI不得自動產生個別有價證券買賣或投資組合建議、以及親帶服務原本的互動範圍；因此新增模型Portfolio訊號訂閱及親帶會員專屬Portfolio工作流，正式營運前需由法遵核對並同步修訂營業計畫、內部管理制度、委任契約及對客服務說明。不得在本repo把新增流程標示成v25已核准內容。

### 5.2 法規判斷的事實基礎

本產品設計採用的事實是：會員本人決定是否採納並自行下單；Pantheon不登入會員券商帳戶、不替會員送出訂單、不保管會員資金。依《證券投資信託及顧問法》第4條投顧定義及第5條第10款全權委託定義，是否屬全權委託應以實際是否對受託投資資產作投資判斷並基於該判斷替客戶執行投資／交易為準，不能僅因存在會員專屬Portfolio與投資決策訊號就推定為全權委託。若日後改成平台代會員下單、控制券商帳戶或保管會員資金，必須重新評估業務許可與系統流程。

適用控制仍包括《證券投資顧問事業管理規則》第10條客戶了解評估與契約、第11條合理分析基礎及研究報告保存、第13條禁止代理交易及收益共享／損失分擔。固定訂閱／顧問費與服務內容、費用數額及計算方式應在契約清楚載明。法律摘要不是個案法律意見；正式上線由法遵確認有效法規版本及契約文字。

### 5.3 不應再出現的舊設計

- 不為每位線上訂閱／標準會員生成一個專屬投資組合或Agent。
- 不把Portfolio Matching稱為AI個人化投組生成。
- 不為同一模型Portfolio決策替每位訂閱會員重做一份相同研究報告；共用正式報告、逐會員交付。
- 不把模型資金池績效當成會員實際績效。
- 不把研究報告當成會員等級的付費牆。
- 不建立會員代客下單、券商帳戶操作或資金保管功能。
- 不把升級未成功等同客戶流失或停止原服務。
