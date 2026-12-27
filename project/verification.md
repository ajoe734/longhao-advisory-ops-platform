# 本輪規格交付與實際驗證

基準日期：2026-11-22（Asia/Taipei）。本輪完成的是十四模組完整開發規格、資料與介面契約、模擬服務、驗收/協作/維運文件；不宣稱十四模組應用已完成或已在HerdR執行。

## 交付規模

| 項目 | 數量/範圍 |
|---|---|
| 全域設計 | 20份主題文件＋總目錄、9份ADR、制度修訂草案 |
| 單元規格 / HerdR任務包 / Issue替換內容 | 各14份 |
| HTTP API | 142 operations、190 schemas |
| 事件 | 47種、各有schema與合成example |
| 資料庫 | 4 migrations；90張表（89 catalog表＋core.tenant）；1251個catalog欄位 |
| 管理UI設計 | 34個畫面、共用元件契約與tokens |
| 業務驗收 | 168 module UAT＋14跨域E2E＝182；仍為NOT_RUN |

## 已實際執行

| 命令/驗證 | 本輪結果 |
|---|---|
| `python scripts/validate_docs.py` | 14平行工作流、142 API完整對映、182驗收/追蹤與相對連結通過 |
| `python scripts/validate_contracts.py` | 289正向、342反向schema案例通過；refs/security/event/adapter一致性通過 |
| `python scripts/validate_sql.py` | 7份SQL、2600個top-level statements語法通過（不等於RLS） |
| `python -m pytest -q mocks/test_server.py` | 8項HTTP mock測試通過 |
| `python scripts/prepare_worktrees.py --base main` | 正確產生14個獨立branch/worktree計畫，未建立或啟動使用者agent |
| `python scripts/check_public_repository.py` | 指定pattern與檔案類型檢查通過，不當作全面資安/PII保證 |
| `python database/tools/verify_database.py --standalone --report database/verification-report.json` | PostgreSQL16.2實際apply 4 migrations/seed，52個業務constraint assertions通過 |
| 持久outbox→canonical event | 從實際DB讀出report.signature_verified，schema、payload hash與identity/有效期通過 |

詳見[SQL執行證據](../database/verification-report.json)與[DB-event證據](../api/db-event-verification.json)。Mock測試本地環境曾出現外部pytest plugin的deprecation warning，不影響8項通過；不將warning偽報為零警告。

## 正常PostgreSQL/RLS與CI

本工作環境無法啟動一般socket server，standalone執行具特權，**不能證明RLS或runtime roles已通過**。正常PostgreSQL16 CI已在[run 45026440882的資料庫job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/45026440882/job/137220397308)通過4份migration、52項業務約束及12項RLS/角色隔離，共64項assertions。此run的文件job因pip cache未指定requirements-dev.txt路徑而在安裝前失敗；已補cache-dependency-path，完整後續結果見[GitHub Actions](https://github.com/ajoe734/longhao-advisory-ops-platform/actions)。不得將單一job通過誤稱整個run通過。

## 不混淆的未完成項

- 182個業務UAT是後續軟體實作驗收，目前全NOT_RUN；契約測試不代表這182項已做完。
- 本平台的應用command handlers、UI、workers、正式provider adapters由十四HerdR任務實作；此文件包包含其完整契約與工作範圍。
- Pantheon、LegendFlow、Agora只預留外部spec/mock/本平台adapter邊界；未修改其repo、PR或部署，真接線為NOT_CONNECTED。
- 獎金率、衰減交互、Pool明確判定及公司正式條款等未定案參數以draft策略隔離，避免擅自啟用。這些不會把全部十四模組變成串行開發。

## 2026-11-23 共用 runtime／UI／QA 實作

基準 `4b9adeb09485386c04d6ce38d789e5058ebe2082` 的 integration worktree 已新增 FastAPI composition root、React/TypeScript 34-screen shell、module plugin discovery、authenticated principal、CAS/idempotency command bus、canonical event schema validation、audit/outbox/inbox reference semantics及 M07→M08→M09 跨模組測試。十四條 module implementation 尚未合併到本 checkout，`longhao-api --check` 因此正確顯示 `degraded`、`0/14 loaded`、`release_gate_passed=false`。

本次實際結果：

| 命令/驗證 | 結果 |
|---|---|
| `PYTHONPATH=apps/api/src python -m pytest -q qa/test_platform_runtime.py qa/test_cross_module_runtime.py qa/test_ui_registry.py` | 15 passed、1 skipped；skip 是 sandbox 無 DNS，無法安裝 FastAPI/httpx 以跑 TestClient，核心／event／UI registry 測試均通過 |
| `PYTHONPATH=apps/api/src python -m longhao_platform.main --check` | PASS；47 event contracts、14 個 module 均為 `MODULE_NOT_INTEGRATED`、無 broken module |
| `python scripts/validate_docs.py` | PASS；14 modules、142 operations、182 acceptance/trace rows |
| `python scripts/validate_contracts.py` | PASS；190 schemas、47 events、289 positive、342 negative cases |
| `python scripts/validate_sql.py` | PASS；7 files、2600 statements |
| `python scripts/check_public_repository.py` | PASS；261 files 的 targeted checks |
| `python -m pytest -q mocks/test_server.py ...` | 環境阻擋；sandbox 禁止建立 loopback socket，既有 8 個 mock HTTP tests 在 setup 出現 `PermissionError`；新增測試仍通過 |
| `python database/tools/verify_database.py --standalone --report /tmp/longhao-database-verification.json` | 環境阻擋；缺 `pgserver`，且 sandbox DNS 不可用，不能安裝 `requirements-db-local.txt` |
| `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund` | 環境阻擋；npm registry 無 DNS，已終止等待，未產生 lockfile、未執行 TypeScript/Vite build |

上述環境阻擋不改寫為 PASS。CI 已加入 editable FastAPI package、共用／跨模組 tests、runtime check 與 React build；目前直接相依 exact pin，但應在可連 registry 的 integration run 產生並審查 `package-lock.json`，再把 `npm install` 收斂成 `npm ci`。外部 Pantheon、LegendFlow、Agora/Servant 仍為 NOT_CONNECTED，未讀寫或修改其 repository／production。

## UX5 全範圍證據索引與驗收缺口對照（UX5-UAT-DEV-24）

基準 `dev`：`423b9079a68d6175e3a73fc34d47acb5d93732ae`（PR #650 合併版；另核最新 `origin/dev` 為 `4723f80c3efa1f89bf23beaeefb47e339814cb12`，含 `#654 UX5-CATALOG` 與 `#647 UX5-AUDIT-DEV-22` 獨立 `tools/ux5-audit-browser/` schema，均未更動 `tests/e2e/ux5_uat/receipt.py` 或新增同範圍覆蓋率索引）。設計原稿固定：`e6860703a5c3fa1743d0031928b95c8d03653df6`。本節由 [tools/ux5-coverage-index/build_index.py](../tools/ux5-coverage-index/build_index.py) 與 [coverage-index.json](ux-v5-evidence/UX5-UAT/coverage-index.json) 確定性產生，接回母卡 [UX5-UAT](ux-v5-workpackets/UX5-UAT.md)（W01–W05）。

### 四方分離狀態總覽

| 維度 | 狀態 | 具體說明 |
| --- | --- | --- |
| **工程交付（本卡 `UX5-UAT-DEV-24`）** | 待 Codex 獨立審查與同版 CI | 已新增 `tools/ux5-coverage-index/{build_index.py,test_index.py,README.md}`、`coverage-index.json` 與本節對照表；未修改 `runner`、`receipt.py`、CI 或產品程式 |
| **合併狀態** | 尚未合併 | 候選分支 `antigravity2/ux5-uat-dev-24`（待 PR 與獨立審查／同版完整 CI） |
| **產品驗收（母卡 `UX5-UAT`）** | `NOT_RUN` | 29 筆匯入收據全數為 `coverage=PARTIAL`、`acceptance=NOT_RUN`；`operational_acceptance_sha=null`、`ux_v5_acceptance_report=null`、`parent_acceptance_granted=false`；母卡 23 項 `depends_on` 全部保留 |
| **外部未接線與待核定政策** | `NOT_CONNECTED`／`TBD` | Pantheon、LegendFlow、Agora/Servant 仍為 `NOT_CONNECTED`（僅本地 adapter／合成替身）；公司獎金率、適合度門檻、會計稅率、抽樣與 AML 規則維持 `TBD` |

> [!NOTE]
> 下方 `UC-16-C` 的局部觀測標記 `f4e9c65b PASS[chrome,chrome,msedge,msedge]` 代表該子流程下 `UX5-UC-16-C-N01` 與 `UX5-UC-16-C-E01` 在 Chrome 與 Windows Edge 各有一筆同版局部 `PASS`；`UX5-UC-16-C-E02` 仍無註冊探測且為 `NOT_RUN`。

### 1. 已匯入並經官方 `receipt.py` 核實之收據（按版本與輪次嚴格分列）

| Product SHA | Tool SHA | Run ID | Channel | Neg | Selected | Exec | Skip | Result | Exit | Receipt SHA-256（前 12 碼） |
|---|---|---|---|---|---:|---:|---:|---|---:|---|
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-positive` | chrome | N | `S00.1` | 1 | 0 | PARTIAL | 0 | `f44026bebe85` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-negative` | chrome | Y | `S00.1` | 1 | 0 | FAIL | 1 | `a7a7a31474f8` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-recovery` | chrome | N | `S21.2` | 1 | 0 | PARTIAL | 0 | `9cc4d7f60246` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-audit` | chrome | N | `S20.1` | 1 | 0 | PARTIAL | 0 | `23774d0d7feb` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-analytics` | chrome | N | `S21.4` | 1 | 0 | PARTIAL | 0 | `17cdf536884f` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-matching` | chrome | N | `S03.1` | 1 | 0 | PARTIAL | 0 | `8cef7b5bf206` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-member` | chrome | N | `S09.1` | 1 | 0 | PARTIAL | 0 | `8207c9e6cbed` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-catalog` | chrome | N | `S02.1` | 1 | 0 | PARTIAL | 0 | `9851d36af18b` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-service` | chrome | N | `S14.2` | 1 | 0 | PARTIAL | 0 | `ddb0ba8f2027` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-people` | chrome | N | `S19.1` | 1 | 0 | PARTIAL | 0 | `7fd2056453ba` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-delivery` | chrome | N | `S08.1` | 1 | 0 | PARTIAL | 0 | `ad0dafff6ecb` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-refund` | chrome | N | `S16.2` | 1 | 0 | PARTIAL | 0 | `41948e5b1e36` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-chrome-refund` | chrome | N | `S16.2, S21.2, UX5-UC-16-C-N01, UX5-UC-16-C-E01, E2E-05` | 5 | 0 | PARTIAL | 0 | `204f8067a9d9` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-msedge-refund` | msedge | N | `S16.2, S21.2, UX5-UC-16-C-N01, UX5-UC-16-C-E01, E2E-05` | 5 | 0 | PARTIAL | 0 | `0b60ee6401ac` |
| `f4e9c65b` | `f4e9c65b` | `ci-52059164556-1-chrome-diagnostics` | chrome | N | `S00.2, S07.1, S15.1, S15.2, S17.3, S18.3` | 6 | 0 | PARTIAL | 0 | `f5e908d435b9` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S00-2` | msedge | N | `S00.2` | 1 | 0 | PARTIAL | 0 | `02e4d4ab8569` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S02-1` | msedge | N | `S02.1` | 1 | 0 | PARTIAL | 0 | `ae05d957210b` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S03-1` | msedge | N | `S03.1` | 1 | 0 | PARTIAL | 0 | `dce06e280e03` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S07-1` | msedge | N | `S07.1` | 1 | 0 | PARTIAL | 0 | `356b7f261a8a` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S08-1` | msedge | N | `S08.1` | 1 | 0 | PARTIAL | 0 | `b604325ee566` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S09-1` | msedge | N | `S09.1` | 1 | 0 | PARTIAL | 0 | `9c68d226ac42` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S14-2` | msedge | N | `S14.2` | 1 | 0 | PARTIAL | 0 | `11791516b1ea` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S15-1` | msedge | N | `S15.1` | 1 | 0 | PARTIAL | 0 | `d84a88a6e497` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S15-2` | msedge | N | `S15.2` | 1 | 0 | PARTIAL | 0 | `d7663b103523` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S17-3` | msedge | N | `S17.3` | 1 | 0 | PARTIAL | 0 | `0a425d8ba504` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S18-3` | msedge | N | `S18.3` | 1 | 0 | PARTIAL | 0 | `84487c4fcf12` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S19-1` | msedge | N | `S19.1` | 1 | 0 | PARTIAL | 0 | `0bb080c284b0` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S20-1` | msedge | N | `S20.1` | 1 | 0 | PARTIAL | 0 | `19eea0534c59` |
| `4a331bb4` | `4a331bb4` | `edge-51761435621-1-S21-4` | msedge | N | `S21.4` | 1 | 0 | PARTIAL | 0 | `a5af02014a99` |

> [!IMPORTANT]
> 以上收據全部屬於 `coverage=PARTIAL`、`acceptance=NOT_RUN` 之合成資料局部探測；不同 `product_sha` 與不同 `run_id` 嚴格分開呈現，不得拼接成同版驗收通過。

### 2. 明確排除之非官方／未通過校驗來源

| 來源 | 類型 | 排除原因 | 是否匯入 |
|---|---|---|---|
| `.artifacts/ux5-profile-dev-14-590-1227/51880396998-1/receipt.json` | `non_official_receipt_schema` | Schema is not UX5-UAT/1 (missing 355-row ledger cases/binding fields); rejected by official receipt.py verifier. | 否 |
| `gh-actions://ajoe734/longhao-advisory-ops-platform/runs/52059164556/job/ux5-uat` | `workflow_summary_and_test_totals` | CI workflow success, pytest totals, Node/DOM totals, and precheck passes are excluded from product acceptance credit. | 否 |
| `gh-actions://ajoe734/longhao-advisory-ops-platform/runs/51757558363/artifacts/ux5-uat-edge-S20.1-51757558363-1` | `historical_blocked_probe_run` | Prior DEV-23 attempt 51757558363 had S20.1 shutdown timeout (exit 2, BLOCKED); kept separate and never stitched with later run 51761435621. | 否 |

### 3. 七條端到端跨部門流程（`E2E-01`–`E2E-07`）

| E2E ID | 流程名稱（對應 `docs/ux-v5/text/E2E.txt`） | 正式入口／探測 | 實測局部觀測（分版分輪） | 驗收狀態 | 責任任務 |
|---|---|---|---|---|---|
| `E2E-01` | 註冊到可用服務 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-CATALOG, UX5-FOUNDATION, UX5-LEDGER, UX5-MATCH, UX5-OPS, UX5-PROFILE, UX5-SUBSCRIPTION, UX5-UAT, UX5-UAT-PREP |
| `E2E-02` | Pantheon 決策到會員研究依據及私密建議 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-CATALOG, UX5-DECISION, UX5-DELIVERY, UX5-FOUNDATION, UX5-KPI, UX5-MATCH, UX5-MEMBER, UX5-OPS, UX5-PEOPLE, UX5-RESEARCH, UX5-UAT, UX5-UAT-PREP |
| `E2E-03` | 商業機會到實現貢獻與獎金 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-ATTRIBUTION, UX5-BONUS, UX5-FOUNDATION, UX5-KPI, UX5-LEDGER, UX5-MEMBER, UX5-OPPORTUNITY, UX5-PRICING, UX5-SERVICE, UX5-SUBSCRIPTION, UX5-UAT, UX5-UAT-PREP |
| `E2E-04` | 顧問履約與客服同案處理及成本 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-DELIVERY, UX5-FOUNDATION, UX5-KPI, UX5-LEDGER, UX5-OPPORTUNITY, UX5-REFUND, UX5-RESEARCH, UX5-SERVICE, UX5-UAT, UX5-UAT-PREP |
| `E2E-05` | 終止、退款、拒付與收入獎金追調 | `run.py::settle_refund` | `f4e9c65b` PASS[chrome,msedge] | `NOT_RUN` | UX5-BONUS, UX5-FOUNDATION, UX5-KPI, UX5-LEDGER, UX5-OPS, UX5-REFUND, UX5-SUBSCRIPTION, UX5-UAT, UX5-UAT-PREP |
| `E2E-06` | 具體例外、限制、恢復與獨立查核 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-ATTRIBUTION, UX5-AUDIT, UX5-COMPLIANCE, UX5-FOUNDATION, UX5-OPS, UX5-PEOPLE, UX5-PROFILE, UX5-RESEARCH, UX5-UAT, UX5-UAT-PREP |
| `E2E-07` | 未知結果查原、退回修復與安全恢復 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-AUDIT, UX5-COMPLIANCE, UX5-DECISION, UX5-DELIVERY, UX5-FOUNDATION, UX5-KPI, UX5-MATCH, UX5-MEMBER, UX5-OPS, UX5-PEOPLE, UX5-PROFILE, UX5-REFUND, UX5-RESEARCH, UX5-SUBSCRIPTION, UX5-UAT, UX5-UAT-PREP |

### 4. 89 條具名子流程與 199 個原稿例外對照表

| Flow ID | 子流程名稱 | 正常案例 ID | 例外案例 ID（共 N 筆） | 正式入口／探測 | 局部觀測（分版分輪） | 驗收狀態 | 責任／追蹤卡 |
|---|---|---|---|---|---|---|---|
| `UC-01-A` | 完整註冊資料到達與必要核對 | `UX5-UC-01-A-N01` | `UX5-UC-01-A-E01`–`UX5-UC-01-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PROFILE, UX5-UAT |
| `UC-01-B` | 網站有檔案但後台未同步 | `UX5-UC-01-B-N01` | `UX5-UC-01-B-E01`–`UX5-UC-01-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PROFILE, UX5-UAT |
| `UC-01-C` | 資料不一致更正及重審 | `UX5-UC-01-C-N01` | `UX5-UC-01-C-E01`–`UX5-UC-01-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PROFILE, UX5-UAT |
| `UC-01-D` | 疑似重複註冊與主檔關聯 | `UX5-UC-01-D-N01` | `UX5-UC-01-D-E01`–`UX5-UC-01-D-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PROFILE, UX5-UAT |
| `UC-02-A` | 新模型資料核對與核定上架 | `UX5-UC-02-A-N01` | `UX5-UC-02-A-E01`–`UX5-UC-02-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-CATALOG, UX5-UAT |
| `UC-02-B` | 描述更新、風險變動與重新匹配 | `UX5-UC-02-B-N01` | `UX5-UC-02-B-E01`–`UX5-UC-02-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-CATALOG, UX5-UAT |
| `UC-02-C` | 暫停模型與恢復訂閱 | `UX5-UC-02-C-N01` | `UX5-UC-02-C-E01`–`UX5-UC-02-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-CATALOG, UX5-UAT |
| `UC-03-A` | 有效資料匹配可訂閱既有組合 | `UX5-UC-03-A-N01` | `UX5-UC-03-A-E01`–`UX5-UC-03-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-MATCH, UX5-UAT |
| `UC-03-B` | 沒有合適組合與事實錯誤更正 | `UX5-UC-03-B-N01` | `UX5-UC-03-B-E01`–`UX5-UC-03-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-MATCH, UX5-UAT |
| `UC-03-C` | 風險與需求變動後的重評 | `UX5-UC-03-C-N01` | `UX5-UC-03-C-E01`–`UX5-UC-03-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-MATCH, UX5-UAT |
| `UC-04-A` | 新申辦成立並於約定日期啟用 | `UX5-UC-04-A-N01` | `UX5-UC-04-A-E01`–`UX5-UC-04-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-SUBSCRIPTION, UX5-UAT |
| `UC-04-B` | 不承接、補正與已付款處理 | `UX5-UC-04-B-N01` | `UX5-UC-04-B-E01`–`UX5-UC-04-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-SUBSCRIPTION, UX5-UAT |
| `UC-04-C` | 已具權益但網站開通未知或失敗 | `UX5-UC-04-C-N01` | `UX5-UC-04-C-E01`–`UX5-UC-04-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-SUBSCRIPTION, UX5-UAT |
| `UC-04-D` | 增購、續約與指定契約終止 | `UX5-UC-04-D-N01` | `UX5-UC-04-D-E01`–`UX5-UC-04-D-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-SUBSCRIPTION, UX5-UAT |
| `UC-05-A` | 新模型決策進入分析師待辦 | `UX5-UC-05-A-N01` | `UX5-UC-05-A-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-DECISION, UX5-UAT |
| `UC-05-B` | 重送事件與相同編號內容衝突 | `UX5-UC-05-B-N01` | `UX5-UC-05-B-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-DECISION, UX5-UAT |
| `UC-05-C` | 來源缺證、過期或撤銷 | `UX5-UC-05-C-N01` | `UX5-UC-05-C-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-DECISION, UX5-UAT |
| `UC-05-D` | 重用共通研究而不為每位會員重做報告 | `UX5-UC-05-D-N01` | `UX5-UC-05-D-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-DECISION, UX5-UAT |
| `UC-06-A` | 原稿不修改，完成實質檢視 | `UX5-UC-06-A-N01` | `UX5-UC-06-A-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-RESEARCH, UX5-UAT |
| `UC-06-B` | 下載、外部工具編修、上傳及差異確認 | `UX5-UC-06-B-N01` | `UX5-UC-06-B-E01`–`UX5-UC-06-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-RESEARCH, UX5-UAT |
| `UC-06-C` | 退回補充、再次覆核與不採用 | `UX5-UC-06-C-N01` | `UX5-UC-06-C-E01`–`UX5-UC-06-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-RESEARCH, UX5-UAT |
| `UC-06-D` | 審查中出現重大新資訊或資格改變 | `UX5-UC-06-D-N01` | `UX5-UC-06-D-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-RESEARCH, UX5-UAT |
| `UC-07-A` | 本人確認成功，自動發布後解除交付依賴 | `UX5-UC-07-A-N01` | `UX5-UC-07-A-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-RESEARCH, UX5-UAT |
| `UC-07-B` | 簽署逾時未知、明確失敗及安全重試 | `UX5-UC-07-B-N01` | `UX5-UC-07-B-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-RESEARCH, UX5-UAT |
| `UC-07-C` | 簽署成功但報告發布或可讀檢查失敗 | `UX5-UC-07-C-N01` | `UX5-UC-07-C-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-RESEARCH, UX5-UAT |
| `UC-07-D` | 具體批次確認與部分項目排除 | `UX5-UC-07-D-N01` | `UX5-UC-07-D-E01`（1） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-RESEARCH, UX5-UAT |
| `UC-08-A` | 共用研究發布後，依不同權益交付建議 | `UX5-UC-08-A-N01` | `UX5-UC-08-A-E01`–`UX5-UC-08-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-DELIVERY, UX5-UAT |
| `UC-08-B` | 部分交付失敗或未知，查原筆後恢復 | `UX5-UC-08-B-N01` | `UX5-UC-08-B-E01`–`UX5-UC-08-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-DELIVERY, UX5-UAT |
| `UC-08-C` | 已發布內容更正、撤回與受影響通知 | `UX5-UC-08-C-N01` | `UX5-UC-08-C-E01`–`UX5-UC-08-C-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-DELIVERY, UX5-UAT |
| `UC-08-D` | 研究下載連結、歷史版本與私密隔離 | `UX5-UC-08-D-N01` | `UX5-UC-08-D-E01`–`UX5-UC-08-D-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-DELIVERY, UX5-UAT |
| `UC-09-A` | 有效專屬服務建立資料與 agent 參照 | `UX5-UC-09-A-N01` | `UX5-UC-09-A-E01`–`UX5-UC-09-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-MEMBER, UX5-UAT |
| `UC-09-B` | 持倉資料過期、矛盾與恢復 | `UX5-UC-09-B-N01` | `UX5-UC-09-B-E01`–`UX5-UC-09-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-MEMBER, UX5-UAT |
| `UC-09-C` | 撤回資料授權或專屬服務終止 | `UX5-UC-09-C-N01` | `UX5-UC-09-C-E01`–`UX5-UC-09-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-MEMBER, UX5-UAT |
| `UC-10-A` | 共通研究支撐具體專屬建議 | `UX5-UC-10-A-N01` | `UX5-UC-10-A-E01`–`UX5-UC-10-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-MEMBER, UX5-UAT |
| `UC-10-B` | 私人交付、會員自主採納與執行回報 | `UX5-UC-10-B-N01` | `UX5-UC-10-B-E01`–`UX5-UC-10-B-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-MEMBER, UX5-UAT |
| `UC-10-C` | 實際客戶結果、資料更正與內部價值評估 | `UX5-UC-10-C-N01` | `UX5-UC-10-C-E01`–`UX5-UC-10-C-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-MEMBER, UX5-UAT |
| `UC-11-A` | S01 留資與 S02 活動後聯絡：先確認用途，再建立機會 | `UX5-UC-11-A-N01` | `UX5-UC-11-A-E01`–`UX5-UC-11-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPPORTUNITY, UX5-UAT |
| `UC-11-B` | S03 線上會員升標準：從實際互動需求建立候選 | `UX5-UC-11-B-N01` | `UX5-UC-11-B-E01`–`UX5-UC-11-B-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPPORTUNITY, UX5-UAT |
| `UC-11-C` | S04 標準升親帶：需求、承接能力與適合度一起看 | `UX5-UC-11-C-N01` | `UX5-UC-11-C-E01`–`UX5-UC-11-C-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPPORTUNITY, UX5-UAT |
| `UC-11-D` | S05 續約與 S06 年度回顧：同一契約兩種工作目的 | `UX5-UC-11-D-N01` | `UX5-UC-11-D-E01`–`UX5-UC-11-D-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPPORTUNITY, UX5-UAT |
| `UC-11-E` | S07 客戶主動要求：服務詢問先分流，再形成商機 | `UX5-UC-11-E-N01` | `UX5-UC-11-E-E01`–`UX5-UC-11-E-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPPORTUNITY, UX5-UAT |
| `UC-11-F` | 自動續約正常流、扣款障礙排除與留存分流 | `UX5-UC-11-F-N01` | `UX5-UC-11-F-E01`–`UX5-UC-11-F-E04`（4） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPPORTUNITY, UX5-UAT |
| `UC-12-A` | 同來源分層分派與離職交接 | `UX5-UC-12-A-N01` | `UX5-UC-12-A-E01`–`UX5-UC-12-A-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-ATTRIBUTION, UX5-UAT |
| `UC-12-B` | 聯絡結果、暫緩與承諾追蹤 | `UX5-UC-12-B-N01` | `UX5-UC-12-B-E01`–`UX5-UC-12-B-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-ATTRIBUTION, UX5-UAT |
| `UC-12-C` | 實際促成歸屬、爭議裁定與退費獎金調整 | `UX5-UC-12-C-N01` | `UX5-UC-12-C-E01`–`UX5-UC-12-C-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-ATTRIBUTION, UX5-UAT |
| `UC-12-D` | 整批客戶績效與事前預期比較 | `UX5-UC-12-D-N01` | `UX5-UC-12-D-E01`–`UX5-UC-12-D-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-ATTRIBUTION, UX5-UAT |
| `UC-12-E` | 規則品質檢討、試算與受控改版 | `UX5-UC-12-E-N01` | `UX5-UC-12-E-E01`–`UX5-UC-12-E-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-ATTRIBUTION, UX5-UAT |
| `UC-12-F` | 公司名單回收、認領與合格再開發 | `UX5-UC-12-F-N01` | `UX5-UC-12-F-E01`–`UX5-UC-12-F-E05`（5） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-ATTRIBUTION, UX5-UAT |
| `UC-13-A` | 建立方案、成本驗證與容量核准 | `UX5-UC-13-A-N01` | `UX5-UC-13-A-E01`–`UX5-UC-13-A-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PRICING, UX5-UAT |
| `UC-13-B` | 內部價值評估：同服務下期調價或真實升級 | `UX5-UC-13-B-N01` | `UX5-UC-13-B-E01`–`UX5-UC-13-B-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PRICING, UX5-UAT |
| `UC-13-C` | 固定報價核定、退回與客戶明確同意 | `UX5-UC-13-C-N01` | `UX5-UC-13-C-E01`–`UX5-UC-13-C-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PRICING, UX5-UAT |
| `UC-13-D` | 升級或續約成立：權益、收入、歸屬與成本同步銜接 | `UX5-UC-13-D-N01` | `UX5-UC-13-D-E01`–`UX5-UC-13-D-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PRICING, UX5-UAT |
| `UC-13-E` | 拒絕、過期、撤回與保留原價 | `UX5-UC-13-E-N01` | `UX5-UC-13-E-E01`–`UX5-UC-13-E-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PRICING, UX5-UAT |
| `UC-14-A` | 契約主動服務：年度回顧與約定顧問會議 | `UX5-UC-14-A-N01` | `UX5-UC-14-A-E01`–`UX5-UC-14-A-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-SERVICE, UX5-UAT |
| `UC-14-B` | 客戶被動專業提問：原權益履約與新建議分流 | `UX5-UC-14-B-N01` | `UX5-UC-14-B-E01`–`UX5-UC-14-B-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-SERVICE, UX5-UAT |
| `UC-14-C` | 行政客服：帳務、登入與交付問題共用原案 | `UX5-UC-14-C-N01` | `UX5-UC-14-C-E01`–`UX5-UC-14-C-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-SERVICE, UX5-UAT |
| `UC-14-D` | 申訴、補救、退款與獨立檢視 | `UX5-UC-14-D-N01` | `UX5-UC-14-D-E01`–`UX5-UC-14-D-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-SERVICE, UX5-UAT |
| `UC-14-E` | 會員活動履約、後續需求與成本效益 | `UX5-UC-14-E-N01` | `UX5-UC-14-E-E01`–`UX5-UC-14-E-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-SERVICE, UX5-UAT |
| `UC-15-A` | 契約應收與金流、銀行三方對帳 | `UX5-UC-15-A-N01` | `UX5-UC-15-A-E01`–`UX5-UC-15-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-LEDGER, UX5-UAT |
| `UC-15-B` | 按履約期間認列與憑證調整 | `UX5-UC-15-B-N01` | `UX5-UC-15-B-E01`–`UX5-UC-15-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-LEDGER, UX5-UAT |
| `UC-15-C` | 供應商請款、驗收、應付與出款 | `UX5-UC-15-C-N01` | `UX5-UC-15-C-E01`–`UX5-UC-15-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-LEDGER, UX5-UAT |
| `UC-15-D` | 獎金試算、獨立核准、發放及追調 | `UX5-UC-15-D-N01` | `UX5-UC-15-D-E01`–`UX5-UC-15-D-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UC-15-E` | 預算、費用分攤、資產與營業保證金管理 | `UX5-UC-15-E-N01` | `UX5-UC-15-E-E01`–`UX5-UC-15-E-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-LEDGER, UX5-UAT |
| `UC-15-F` | 月結、會計匯出及關帳後更正 | `UX5-UC-15-F-N01` | `UX5-UC-15-F-E01`–`UX5-UC-15-F-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-LEDGER, UX5-UAT |
| `UC-15-G` | 獎金政策A/B成本試算、補正與獨立核定 | `UX5-UC-15-G-N01` | `UX5-UC-15-G-E01`–`UX5-UC-15-G-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UC-16-A` | 終止生效、退費核准與款項分開追蹤 | `UX5-UC-16-A-N01` | `UX5-UC-16-A-E01`–`UX5-UC-16-A-E03`（3） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-REFUND, UX5-UAT |
| `UC-16-B` | 重複扣款或溢收退回且保留原服務 | `UX5-UC-16-B-N01` | `UX5-UC-16-B-E01`–`UX5-UC-16-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-REFUND, UX5-UAT |
| `UC-16-C` | 退款結果未知、明確失敗與拒付回覆 | `UX5-UC-16-C-N01` | `UX5-UC-16-C-E01`–`UX5-UC-16-C-E02`（2） | `run.py::settle_refund` | `f4e9c65b` PASS[chrome,chrome,msedge,msedge] | `NOT_RUN` | UX5-REFUND, UX5-UAT |
| `UC-17-A` | 建立關係與週期／名單更新的自動檢核及例外 | `UX5-UC-17-A-N01` | `UX5-UC-17-A-E01`–`UX5-UC-17-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-UAT |
| `UC-17-B` | 第三人付款／異常退款的EDD與分層處置 | `UX5-UC-17-B-N01` | `UX5-UC-17-B-E01`–`UX5-UC-17-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-UAT |
| `UC-17-C` | 可疑事項判斷、核決、外部申報及補正 | `UX5-UC-17-C-N01` | `UX5-UC-17-C-E01`–`UX5-UC-17-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-UAT |
| `UC-17-D` | 新證據複核、解除限制與證據留存 | `UX5-UC-17-D-N01` | `UX5-UC-17-D-E01`–`UX5-UC-17-D-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-UAT |
| `UC-18-A` | 素材送審、退修與核准版本使用 | `UX5-UC-18-A-N01` | `UX5-UC-18-A-E01`–`UX5-UC-18-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-COMPLIANCE, UX5-UAT |
| `UC-18-B` | 活動／通路使用證據、申報與撤回 | `UX5-UC-18-B-N01` | `UX5-UC-18-B-E01`–`UX5-UC-18-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-COMPLIANCE, UX5-UAT |
| `UC-18-C` | 產品或規範改變引發制度與契約改版 | `UX5-UC-18-C-N01` | `UX5-UC-18-C-E01`–`UX5-UC-18-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-COMPLIANCE, UX5-UAT |
| `UC-19-A` | 到職、異動、資格失效與合格代理 | `UX5-UC-19-A-N01` | `UX5-UC-19-A-E01`–`UX5-UC-19-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PEOPLE, UX5-UAT |
| `UC-19-B` | 必要訓練指派、補證與職務缺口 | `UX5-UC-19-B-N01` | `UX5-UC-19-B-E01`–`UX5-UC-19-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PEOPLE, UX5-UAT |
| `UC-19-C` | 個人交易申報、利益衝突與研究迴避 | `UX5-UC-19-C-N01` | `UX5-UC-19-C-E01`–`UX5-UC-19-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PEOPLE, UX5-UAT |
| `UC-20-A` | 核定計畫、完整母體與獨立抽樣 | `UX5-UC-20-A-N01` | `UX5-UC-20-A-E01`–`UX5-UC-20-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UC-20-B` | 原證據取用、缺口與查核結論 | `UX5-UC-20-B-N01` | `UX5-UC-20-B-E01`–`UX5-UC-20-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UC-20-C` | 改善提交、獨立複查、展延與再發 | `UX5-UC-20-C-N01` | `UX5-UC-20-C-E01`–`UX5-UC-20-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UC-21-A` | 到職、調職、代理授權與定期複核 | `UX5-UC-21-A-N01` | `UX5-UC-21-A-E01`–`UX5-UC-21-A-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PEOPLE, UX5-UAT |
| `UC-21-B` | 離職生效即撤權、會話停用與未完工作交接 | `UX5-UC-21-B-N01` | `UX5-UC-21-B-E01`–`UX5-UC-21-B-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-PEOPLE, UX5-UAT |
| `UC-21-C` | 外部結果未知、版本衝突及安全恢復 | `UX5-UC-21-C-N01` | `UX5-UC-21-C-E01`–`UX5-UC-21-C-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPS, UX5-UAT |
| `UC-21-D` | 資安事件圍堵、保全、通報與恢復 | `UX5-UC-21-D-N01` | `UX5-UC-21-D-E01`–`UX5-UC-21-D-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPS, UX5-UAT |
| `UC-21-E` | 個資查詢、更正、停止利用或刪除請求 | `UX5-UC-21-E-N01` | `UX5-UC-21-E-E01`–`UX5-UC-21-E-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPS, UX5-UAT |
| `UC-21-F` | 供應商接入、範圍變更與退出 | `UX5-UC-21-F-N01` | `UX5-UC-21-F-E01`–`UX5-UC-21-F-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPS, UX5-UAT |
| `UC-21-G` | 備份、隔離復原演練與營運恢復驗證 | `UX5-UC-21-G-N01` | `UX5-UC-21-G-E01`–`UX5-UC-21-G-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-OPS, UX5-UAT |
| `UC-21-H` | 同口徑經營分析、來源下鑽與改善驗證 | `UX5-UC-21-H-N01` | `UX5-UC-21-H-E01`–`UX5-UC-21-H-E02`（2） | 無 | 無（NOT_RUN） | `NOT_RUN` | UX5-KPI, UX5-UAT |

### 5. 60 個畫面模式（寬度 1280/1440/1600、鍵盤、11 共用狀態與 Chrome/Edge）

| Screen ID | 畫面名稱 | 候選路由 | 正式探測 | 局部觀測（分版分輪） | 未驗缺口（11 狀態／鍵盤／瀏覽器） | 責任／追蹤卡 |
|---|---|---|---|---|---|---|
| `S00.1` | 我的工作：角色工作清單 | `/work` | `browser.mjs::workbench` | `f4e9c65b` FAIL[chrome(neg)]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-FOUNDATION, UX5-UAT |
| `S00.2` | 客戶 360：同一客戶的工作上下文 | `/customers`, `/customers/:id`, `/applications` | `profile.mjs::profile` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-PROFILE, UX5-UAT |
| `S01.1` | 客戶 360：資料核對模式 | `/customers`, `/customers/:id`, `/applications` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-PROFILE, UX5-UAT |
| `S01.2` | 資料更正要求與重複身分判定抽屜 | `/customers`, `/customers/:id`, `/applications` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-PROFILE, UX5-UAT |
| `S02.1` | 模型目錄詳情與來源核對 | `/catalog` | `catalog.mjs::catalog` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-CATALOG, UX5-UAT |
| `S02.2` | 上架審查與服務影響確認 | `/catalog` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-CATALOG, UX5-UAT |
| `S03.1` | 投資屬性與模型匹配結果 | `/suitability/assessments/:id` | `matching.mjs::matching` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-MATCH, UX5-UAT |
| `S03.2` | 適合度釐清與重大變動處理抽屜 | `/suitability/assessments/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-MATCH, UX5-UAT |
| `S04.1` | 申辦案件：條件與狀態總覽 | `/applications`, `/applications/:id`, `/contracts/:id`, `/entitlements` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-SUBSCRIPTION, UX5-UAT |
| `S04.2` | 公司承接／退回／不承接決定抽屜 | `/applications`, `/applications/:id`, `/contracts/:id`, `/entitlements` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-SUBSCRIPTION, UX5-UAT |
| `S04.3` | 契約變更、續期與終止影響抽屜 | `/applications`, `/applications/:id`, `/contracts/:id`, `/entitlements` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-SUBSCRIPTION, UX5-UAT |
| `S05.1` | 決策收件與事件工作頁 | `/research/candidates?view=decisions`, `/reviews/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-DECISION, UX5-UAT |
| `S05.2` | 來源衝突、缺件與修復詳情 | `/research/candidates?view=decisions`, `/reviews/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-DECISION, UX5-UAT |
| `S06.1` | 研究工作頁：原稿檢視與適用性確認 | `/reviews/:id`, `/reports/:id/versions`, `/report-versions/:id/sign` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-RESEARCH, UX5-UAT |
| `S06.2` | 外部編修、上傳新版本及差異模式 | `/reviews/:id`, `/reports/:id/versions`, `/report-versions/:id/sign` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-RESEARCH, UX5-UAT |
| `S07.1` | 簽署前整包預覽與本人確認 | `/reviews/:id`, `/reports/:id/versions`, `/report-versions/:id/sign` | `research.mjs::research` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-RESEARCH, UX5-UAT |
| `S07.2` | 簽署結果、發布依賴與待查恢復 | `/reviews/:id`, `/reports/:id/versions`, `/report-versions/:id/sign` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-RESEARCH, UX5-UAT |
| `S08.1` | 發布詳情與逐會員交付工作台 | `/deliveries`, `/publications/:id` | `delivery.mjs::delivery` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-DELIVERY, UX5-UAT |
| `S08.2` | 更正／撤回與研究連結查核模式 | `/deliveries`, `/publications/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-DELIVERY, UX5-UAT |
| `S09.1` | 會員專屬組合工作頁 | `/entitlements` | `member.mjs::member` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-MEMBER, UX5-UAT |
| `S09.2` | 專屬服務啟用與授權變更抽屜 | `/entitlements` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-MEMBER, UX5-UAT |
| `S10.1` | 研究工作頁：會員適用性模式 | `/entitlements` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-MEMBER, UX5-UAT |
| `S10.2` | 專屬交付與執行結果分頁 | `/entitlements` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-MEMBER, UX5-UAT |
| `S11.1` | 機會來源清單與篩選說明抽屜 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-OPPORTUNITY, UX5-UAT |
| `S11.2` | 機會詳情與聯絡結果 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-OPPORTUNITY, UX5-UAT |
| `S11.3` | 來源規則與逐筆入選證據 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-OPPORTUNITY, UX5-UAT |
| `S12.1` | 分派與聯絡工作台 | `/crm/worklists`, `/crm/opportunities/:id`, `/crm/funnel`, `/ownership/pool`, `/ownership/transfers` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-ATTRIBUTION, UX5-UAT |
| `S12.2` | 成交歸屬、爭議與獎金連結 | `/crm/worklists`, `/crm/opportunities/:id`, `/crm/funnel`, `/ownership/pool`, `/ownership/transfers` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-ATTRIBUTION, UX5-UAT |
| `S12.3` | 來源績效、客戶貢獻與規則品質 | `/crm/worklists`, `/crm/opportunities/:id`, `/crm/funnel`, `/ownership/pool`, `/ownership/transfers` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-ATTRIBUTION, UX5-UAT |
| `S12.4` | 公司名單、服務涵蓋期間與認領 | `/crm/worklists`, `/crm/opportunities/:id`, `/crm/funnel`, `/ownership/pool`, `/ownership/transfers` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-ATTRIBUTION, UX5-UAT |
| `S13.1` | 服務方案及容量版本 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-PRICING, UX5-UAT |
| `S13.2` | 內部價值評估與固定報價工作頁 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-PRICING, UX5-UAT |
| `S13.3` | 報價核准、客戶決定與申辦銜接 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-PRICING, UX5-UAT |
| `S14.1` | 履約日程與待安排工作 | `/support`, `/support/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-SERVICE, UX5-UAT |
| `S14.2` | 同一案件的服務／客服工作頁 | `/support`, `/support/:id` | `service.mjs::service` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-SERVICE, UX5-UAT |
| `S14.3` | 結案、交付證據與成本確認 | `/support`, `/support/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-SERVICE, UX5-UAT |
| `S15.1` | 收款對帳差異工作頁 | `/finance/reconciliation`, `/finance/revenue`, `/finance/close` | `reconciliation.mjs::reconciliation` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-LEDGER, UX5-UAT |
| `S15.2` | 收入認列、憑證與月結工作頁 | `/finance/reconciliation`, `/finance/revenue`, `/finance/close` | `revenue.mjs::revenue` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-LEDGER, UX5-UAT |
| `S15.3` | 支出、應付、預算與資產工作頁 | `/finance/reconciliation`, `/finance/revenue`, `/finance/close` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-LEDGER, UX5-UAT |
| `S15.4` | 獎金結算與追調工作頁 | `/commissions`, `/commissions/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `S15.5` | 獎金政策試算與核定模式 | `/commissions`, `/commissions/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `S16.1` | 契約終止與退費試算 | `/finance/refunds`, `/finance/refunds/:id`, `/contracts/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-REFUND, UX5-UAT |
| `S16.2` | 退款核准與外部結果 | `/finance/refunds`, `/finance/refunds/:id`, `/contracts/:id` | `refund.mjs::refund` | `f4e9c65b` PASS[chrome,chrome,msedge] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-REFUND, UX5-UAT |
| `S16.3` | 重複收款、拒付與退款後勾稽 | `/finance/refunds`, `/finance/refunds/:id`, `/contracts/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-REFUND, UX5-UAT |
| `S17.1` | AML例外與命中比對工作頁 | `/aml/cases`, `/aml/cases/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-AML, UX5-UAT |
| `S17.2` | EDD調查與關係處置 | `/aml/cases`, `/aml/cases/:id` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-AML, UX5-UAT |
| `S17.3` | 受限申報、留存與後續覆核 | `/aml/cases`, `/aml/cases/:id` | `aml.mjs::aml` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-AML, UX5-UAT |
| `S18.1` | 素材版本與事前審查 | `/compliance` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-COMPLIANCE, UX5-UAT |
| `S18.2` | 實際使用、活動證據與撤回 | `/compliance` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-COMPLIANCE, UX5-UAT |
| `S18.3` | 制度、契約及政策改版影響頁 | `/compliance` | `compliance.mjs::compliance` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-COMPLIANCE, UX5-UAT |
| `S19.1` | 人員資格與職務有效性 | `/admin/access` | `people.mjs::people` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-PEOPLE, UX5-UAT |
| `S19.2` | 訓練指派、完成證明與缺口 | `/admin/access` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-PEOPLE, UX5-UAT |
| `S19.3` | 利益衝突與個人交易受限審查 | `/admin/access` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-PEOPLE, UX5-UAT |
| `S20.1` | 年度稽核計畫與抽樣 | `/audit/evidence` | `audit.mjs::audit` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `S20.2` | 查核底稿與證據索引 | `/audit/evidence` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `S20.3` | 缺失改善、獨立複查與報告 | `/audit/evidence` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `S21.1` | 存取申請、權限定期複核與離職 | `/admin/access` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-PEOPLE, UX5-UAT |
| `S21.2` | 系統營運：整合事故、供應商與備援 | `/operations/jobs` | `recovery.mjs::recovery` | `f4e9c65b` PASS[chrome,chrome,msedge] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-OPS, UX5-UAT |
| `S21.3` | 資安事件與個資權利受理 | `/operations/jobs` | 無 | 無（NOT_RUN） | 尚無註冊瀏覽器探測 | UX5-OPS, UX5-UAT |
| `S21.4` | 經營分析與可追溯成效 | `/crm/funnel` | `analytics.mjs::analytics` | `4a331bb4` PASS[msedge]；`f4e9c65b` PASS[chrome] | 僅局部讀取／操作，缺 11 共用狀態與完整 CTA | UX5-KPI, UX5-UAT |

### 6. 負向安全與副作用計數核對（未知結果、重送、版本衝突、權限不足）

| 控制面向 | 目前可由官方 `receipt.py` 核實的局部原件 | 副作用計數斷言 | 尚未覆蓋的正式入口／缺口 |
| --- | --- | --- | --- |
| **結果未知查原筆** | `S16.2`（`refund_evidence`）、`S21.2`（`recovery_evidence`） | `submit_calls 1 -> 1`、`write_requests == 0`、`external_requests == 0` | 簽署、付款、權益同步與網站通知之 UI 跨重啟查原筆（`E2E-07`） |
| **重送／重播冪等** | `UX5-UC-16-C-N01`、`UX5-UC-16-C-E01`、`E2E-05`（`validate_settlement`）、`S14.2` at `f4e9c65b` Chrome（`service_evidence` + `service_flow`） | 首次回調 `journals +1, outbox +1`；重播 `duplicate` 新增 0 筆分錄與 0 筆 outbox；追調重播回同一 ID；`S14.2` `service_flow` 驗證 `update_annual_review` 冪等重播不重複寫入、`external_requests == 0` | 多契約、預收未賺收入、稅額與拒付抵扣之完整帳務鏈；`S14.2` 僅 `f4e9c65b` Chrome 含 1440px `service_flow`（`4a331bb4` Edge 為唯讀 3 寬） |
| **版本衝突（If-Match／412）** | `S03.1`（`matching_evidence`）、`validate_return`（`UX5-UC-16-C-N01`）、`S14.2` at `f4e9c65b` Chrome（`service_evidence` + `service_flow`） | 過期 If-Match 回 `412 stale_version`，保留原狀態且不產生重複簽署／出款／交付／開通；`S14.2` `service_flow` 驗證 `save_case_progress` 版本衝突回 `412` 並保留原狀態 | 其餘 43 個無探測畫面與 UI 版次差異比較草稿保留 |
| **權限不足與租戶隔離（403／404）** | `S00.2`、`S02.1`、`S03.1`、`S08.1`、`S09.1`、`S14.2`、`S15.1`、`S15.2`、`S16.2`、`S17.3`、`S18.3`、`S19.1`、`S21.4` | 未授權角色回 403 且畫面清除資料；跨租戶回 404；讀取路徑無新增寫入 | 完整匯出／下載隔離、離職撤權即時生效與其他 43 個畫面 |

### 7. 平行分工與母卡保留邊界

- **`UX5-LEDGER`**：財務產品與共享整合測資修正（`S15.*`、`UC-15-*`）。
- **`UX5-AUDIT-DEV-22`**：UC-20 固定產品版（`230d4d6cb833e9ed94761f77fda6626f56f34b09`）雙瀏覽器十二列收證（`S20.*`、`UC-20-*`；`#647` 已併入 `origin/dev` `4723f80c`，使用獨立 `tools/ux5-audit-browser/` schema，不覆蓋 `tests/e2e/ux5_uat/receipt.py`）。
- **`UX5-UAT`**：保留原卡 23 項 `depends_on` 與兩項 `required_acceptance`（`operational_acceptance_sha`、`ux_v5_acceptance_report`）。
- **已排除來源**：`.artifacts/ux5-profile-dev-14-590-1227/51880396998-1/receipt.json` 實測回報 `unsupported or non-official receipt schema: 'UX5-Profile-Windows/1'`，未匯入；PR #650 / run `52059164556` 之 workflow 綠燈、pytest 與 Node/DOM 總數不換算為產品通過；先前 DEV-23 run `51757558363` 的 `S20.1` 關閉逾時（exit 2、`BLOCKED`）保留獨立，不與 `51761435621` 拼接。

### 8. §0.7 交付品質與交接證據表（`UX5-UAT-DEV-24`）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 逐項輸出 89 正常、199 例外、60 畫面、7 E2E（共 355 列） | `tools/ux5-coverage-index/build_index.py::load_ledger` 沿用 `tests/e2e/ux5_uat/receipt.py::ledger` | 新增工具；355 列（89/199/60/7）完整輸出並含案例級 `formal_entry`/`executed_count`/`skipped_count`/`observed_*_shas`/`evidence_locations` 與符合 `RUN_ID_RE` 之 `reproducible_command` | `build_index.py --verify-index project/ux-v5-evidence/UX5-UAT/coverage-index.json`，exit 0；`scripts/validate_docs.py` PASS | 335 列尚無官方註冊探測，維持 `NOT_RUN` |
| 完整 SHA、工具版本、入口、斷言、原件與實跑／略過數 | `build_index.py::PROBE_ASSERTION_SPECS`（含 `S14.2` 3 寬唯讀與 1440px `service_flow` 26 截圖／13 寫入／4 故障注入）與 `verify_and_import_receipt` | 29 筆真實 CI 收據（`f4e9c65b` 15 筆 + `4a331bb4` 14 筆）重新下載並於對應 `tool_sha` 暫存 checkout 實跑 `receipt.py` 驗證通過 | `build_index.py --manifest ... --base-sha 423b9079a68d6175e3a73fc34d47acb5d93732ae --output project/ux-v5-evidence/UX5-UAT/coverage-index.json`，exit 0 | 皆為合成資料局部探測，不含真供應商與 DB 持久層 |
| 負向拒絕（缺列／重複／錯 SHA／改摘要／截短 ID／前綴混淆／略過／缺原件／混輪／跨案掛接／假 PASS／非官方 schema） | `tools/ux5-coverage-index/test_index.py` 與強化後之 `_validate_receipt_prechecks`／`validate_index` | 實跑全部正向與負向案例（含 `by_product_sha` 跨版拼接、跨案掛接、空白 `evidence_files`、`skipped_counted_as_pass`、`NOT_RUN` 誤計 `executed=1`、合法未映射 `BLOCKED` 收據與 CLI `--base-sha`/`--verify-index`/`--render-markdown`） | `pytest -q tools/ux5-coverage-index/test_index.py --tb=short`（45 passed, 0 failed, 0 skipped, exit 0） | 完整 CI 與 Codex 獨審待候選流程完成 |
| 不同版本與輪次分離、不可拼成同版驗收 | `build_index.py::evaluate_same_version_acceptance`、`by_product_sha` | `f4e9c65b` 與 `4a331bb4` 分列，`same_run_complete=false`、`can_stitch_runs_for_acceptance=false` | `coverage-index.json` 與本節 §1 | 同版同輪 355 列完整驗收須等母卡前置全部收斂 |
| 保留母卡相依與正式驗收、缺件指派責任卡 | `build_index.py::load_parent_dependencies`、`delegated_cards_for` | 23 項 `depends_on` 完整保留，`operational_acceptance_sha=null`、`ux_v5_acceptance_report=null` | `coverage-index.json` 與本節 §3–§7 | 不代行母卡外部驗收、不關原卡 |
| 同版必要 CI 與 Codex 獨立審查 | 候選分支 `antigravity2/ux5-uat-dev-24` | 待 PR 建立與交接 | 待 GitHub Actions 與 Codex 獨審紀錄 | 尚未合併 |
