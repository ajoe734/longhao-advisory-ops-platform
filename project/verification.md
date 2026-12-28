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

基準 `dev`：`423b9079a68d6175e3a73fc34d47acb5d93732ae`（PR #650 合併版；候選已同步 `origin/dev` `b6992408`，含 `#654 UX5-CATALOG` 與 `#647 UX5-AUDIT-DEV-22` 獨立 `tools/ux5-audit-browser/` schema；另核交付時的 `origin/dev` `0e49e6dc`（多 `#659`、`#657`），均未更動 `tests/e2e/ux5_uat/receipt.py` 或新增同範圍覆蓋率索引）。設計原稿固定：`e6860703a5c3fa1743d0031928b95c8d03653df6`。本節 §1–§5 由 [tools/ux5-coverage-index/build_index.py](../tools/ux5-coverage-index/build_index.py) `--render-markdown --manifest ...` 與 [coverage-index.json](ux-v5-evidence/UX5-UAT/coverage-index.json)（SHA-256：`71adf8f9a14799d8b3ad169d83e59f5f700bba2905aeb0f9fd7d21132ed48824`）經官方 `receipt.py` 重驗原件後確定性產生，接回母卡 [UX5-UAT](ux-v5-workpackets/UX5-UAT.md)（W01–W05）。

### 四方分離狀態總覽

| 維度 | 狀態 | 具體說明 |
| --- | --- | --- |
| **工程交付（本卡 `UX5-UAT-DEV-24`）** | 待 Codex2 覆審與同版 CI | 已依 Codex2 首輪（`8ba0d149`）、第二輪（`d1f5b917`）與第三輪（`38b86c17`）退修逐項修復並更新 `tools/ux5-coverage-index/{build_index.py,test_index.py,README.md}`、`coverage-index.json` 與本節對照表；未修改 `runner`、`receipt.py`、CI 或產品程式 |
| **合併狀態** | 尚未合併 | 候選分支 `claude/ux5-uat-dev-24`，接續 PR #662 的候選 `d1f5b917`（待覆審與同版完整 CI） |
| **產品驗收（母卡 `UX5-UAT`）** | `NOT_RUN` | 29 筆匯入收據全數為 `coverage=PARTIAL`、`acceptance=NOT_RUN`；`operational_acceptance_sha=null`、`ux_v5_acceptance_report=null`、`parent_acceptance_granted=false`；母卡 23 項 `depends_on` 全部保留 |
| **外部未接線與待核定政策** | `NOT_CONNECTED`／`TBD` | Pantheon、LegendFlow、Agora/Servant 仍為 `NOT_CONNECTED`（僅本地 adapter／合成替身）；公司獎金率、適合度門檻、會計稅率、抽樣與 AML 規則維持 `TBD` |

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

| E2E ID | 流程名稱（對應 `docs/ux-v5/text/E2E.txt`） | 節點數（含局部觀測） | 例外恢復路徑 | 正式入口／探測 | 逐輪局部觀測（含 `run_id`） | 驗收狀態 | 責任任務 |
|---|---|---:|---:|---|---|---|---|
| `E2E-01` | 註冊到可用服務 | 4（0） | 3 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-CATALOG, UX5-FOUNDATION, UX5-LEDGER, UX5-MATCH, UX5-OPS, UX5-PROFILE, UX5-SUBSCRIPTION, UX5-UAT, UX5-UAT-PREP |
| `E2E-02` | Pantheon 決策到會員研究依據及私密建議 | 4（0） | 3 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-CATALOG, UX5-DECISION, UX5-DELIVERY, UX5-FOUNDATION, UX5-KPI, UX5-MATCH, UX5-MEMBER, UX5-OPS, UX5-PEOPLE, UX5-RESEARCH, UX5-UAT, UX5-UAT-PREP |
| `E2E-03` | 商業機會到實現貢獻與獎金 | 4（0） | 3 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-ATTRIBUTION, UX5-BONUS, UX5-FOUNDATION, UX5-KPI, UX5-LEDGER, UX5-MEMBER, UX5-OPPORTUNITY, UX5-PRICING, UX5-SERVICE, UX5-SUBSCRIPTION, UX5-UAT, UX5-UAT-PREP |
| `E2E-04` | 顧問履約與客服同案處理及成本 | 4（0） | 2 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-DELIVERY, UX5-FOUNDATION, UX5-KPI, UX5-LEDGER, UX5-OPPORTUNITY, UX5-REFUND, UX5-RESEARCH, UX5-SERVICE, UX5-UAT, UX5-UAT-PREP |
| `E2E-05` | 終止、退款、拒付與收入獎金追調 | 6（4） | 3 | `run.py::settle_refund` | `f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-refund` chrome PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-msedge-refund` msedge PASS (exec=1,skip=0) | `NOT_RUN` | UX5-BONUS, UX5-FOUNDATION, UX5-KPI, UX5-LEDGER, UX5-OPS, UX5-REFUND, UX5-SUBSCRIPTION, UX5-UAT, UX5-UAT-PREP |
| `E2E-06` | 具體例外、限制、恢復與獨立查核 | 3（0） | 2 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-ATTRIBUTION, UX5-AUDIT, UX5-COMPLIANCE, UX5-FOUNDATION, UX5-OPS, UX5-PEOPLE, UX5-PROFILE, UX5-RESEARCH, UX5-UAT, UX5-UAT-PREP |
| `E2E-07` | 未知結果查原、退回修復與安全恢復 | 3（0） | 2 | `無` | 無（NOT_RUN） | `NOT_RUN` | UX5-AML, UX5-AUDIT, UX5-COMPLIANCE, UX5-DECISION, UX5-DELIVERY, UX5-FOUNDATION, UX5-KPI, UX5-MATCH, UX5-MEMBER, UX5-OPS, UX5-PEOPLE, UX5-PROFILE, UX5-REFUND, UX5-RESEARCH, UX5-SUBSCRIPTION, UX5-UAT, UX5-UAT-PREP |

#### 3.1 七條 E2E 逐節點／雙軸與例外恢復缺件明細

| E2E ID | 軸／編號 | UC 參照 | 節點／例外情境 | 必要斷言／預期行為 | 狀態 | 缺件說明 | 責任任務 |
|---|---|---|---|---|---|---|---|
| `E2E-01` | `main` / `E2E-01-N1` | 外部: LegendFlow, UC-01 | 完整註冊提交與同步檢核 | 收到完整提交建立唯一 Profile v1/v2；網站有資料但未到時由資訊重取原事件，不代上傳。 | `NOT_RUN` | 僅有獨立唯讀探測 S00.2，缺同鏈受控瀏覽器收件與重取原同步事件實跑。 | UX5-PROFILE, UX5-OPS |
| `E2E-01` | `main` / `E2E-01-N2` | UC-01, UC-03 | 核對資料與適配 | 符合必要承接條件；需釐清時客戶更正或專責例外處理後補回重評，無匹配不偽造通過。 | `NOT_RUN` | 僅有獨立 S02.1/S03.1 局部探測，缺 S01.1/S01.2/S03.2 更正重審與同鏈銜接。 | UX5-PROFILE, UX5-CATALOG, UX5-MATCH |
| `E2E-01` | `main` / `E2E-01-N3` | UC-04, UC-15 | 契約、承接與付款 | 客簽先於盡調，公司承接、契約生效、收款與權益狀態獨立呈現；AML 限制與付款未知分別阻擋。 | `NOT_RUN` | S04.1–S04.3 無註冊瀏覽器探測；UX5-LEDGER 對帳與付款確認待整合。 | UX5-SUBSCRIPTION, UX5-AML, UX5-LEDGER |
| `E2E-01` | `main` / `E2E-01-N4` | UC-04 | 啟用該契約權益並回執 | 生效與開通條件均成立才啟用單一契約權益並回執 LegendFlow；失敗不波及同一客戶另一有效契約。 | `NOT_RUN` | 缺同鏈權益同步回執、雙契約隔離與開通副作用計數原件（LegendFlow 未接線）。 | UX5-SUBSCRIPTION, UX5-OPS |
| `E2E-01` | `exception_recovery` / `E2E-01-X1` | — | 網站有資料但後台未同步 | 資訊修復原同步事件並重取，不顯示後台代上傳。 | `NOT_RUN` | 尚無註冊探測與實跑原件。 | UX5-PROFILE, UX5-OPS |
| `E2E-01` | `exception_recovery` / `E2E-01-X2` | — | 需釐清／真內容錯誤更正 | 送網站更正要求、客戶回傳新版、人員比較再核對；原審查不能自套。 | `NOT_RUN` | 尚無逐題差異與更正通知回執實跑原件。 | UX5-PROFILE, UX5-MATCH |
| `E2E-01` | `exception_recovery` / `E2E-01-X3` | — | 付款結果未知、重放回調或條件未成立 | 保留各狀態並阻擋未確認權益啟用；查原筆確保最多一次收款與一次開通，另一有效契約不受損。 | `NOT_RUN` | 尚無付款未知/重放與雙契約隔離瀏覽器原件。 | UX5-SUBSCRIPTION, UX5-LEDGER, UX5-OPS |
| `E2E-02` | `main` / `E2E-02-N1` | 外部: Pantheon, UC-05 | 決策收件、來源校驗與關聯研究 | 同事件同雜湊去重，異雜湊隔離；模型 pool 績效與會員實績分開。 | `NOT_RUN` | S05.1/S05.2 無註冊瀏覽器探測（Pantheon 未接線）。 | UX5-DECISION, UX5-CATALOG |
| `E2E-02` | `main` / `E2E-02-N2` | UC-06 | 報告實質檢視與可選外部編修 | 足以支持建議可採原稿；不足則原案補充或下載／外部編修／上傳並完整比較版差。 | `NOT_RUN` | S06.1/S06.2 無原生下載選檔與差異比較瀏覽器實跑原件。 | UX5-RESEARCH |
| `E2E-02` | `main` / `E2E-02-N3` | UC-07 | 本人確認具體範圍、簽署核驗與自動發布 | 具資格人員核對正文／建議／通路／受眾政策並簽署，簽驗成功自動發布且無二次人工發布。 | `NOT_RUN` | S07.1 僅驗未驗證憑證停用簽署按鈕；缺合格簽署、簽署未知查原與自動發布實跑原件。 | UX5-RESEARCH, UX5-PEOPLE |
| `E2E-02` | `main` / `E2E-02-N4` | UC-08, UC-09, UC-10 | 按有效受眾交付共用完整研究＋私密建議 | 報告可讀後逐會員回執；兩級會員皆可讀共用研究，私密建議與持倉依對象隔離。 | `NOT_RUN` | 僅有獨立 S08.1/S09.1 唯讀探測；缺同鏈交付、共用研究獨立於個別權益與 S10.1/S10.2 採納回報原件。 | UX5-DELIVERY, UX5-MEMBER, UX5-KPI |
| `E2E-02` | `exception_recovery` / `E2E-02-X1` | — | 來源衝突、過期、撤銷或非 UTF-8 編修檔 | 隔離並重驗原案，不得倒填研究時間或借用舊簽。 | `NOT_RUN` | 尚無註冊瀏覽器探測。 | UX5-DECISION, UX5-RESEARCH, UX5-PEOPLE |
| `E2E-02` | `exception_recovery` / `E2E-02-X2` | — | 簽署未知、發布不可讀或交付未知 | 查原簽署／修原發布／查原交付，禁止重簽或重複發送。 | `NOT_RUN` | 尚無簽署／發布／交付副作用計數與恢復瀏覽器原件。 | UX5-RESEARCH, UX5-DELIVERY, UX5-OPS |
| `E2E-02` | `exception_recovery` / `E2E-02-X3` | — | 已發布更正與撤回、單戶撤權 | 形成新版重審重簽，保留歷史與影響通知；一戶撤權不影響他戶。 | `NOT_RUN` | S08.2/S09.2 無註冊瀏覽器探測。 | UX5-DELIVERY, UX5-MEMBER |
| `E2E-03` | `main` / `E2E-03-N1` | UC-11 | 來源事件、條件用途與服務容量檢核 | 符合條件才建唯一商機；不符轉履約／更正或不建商機，自動續約不製造業務任務。 | `NOT_RUN` | S11.1–S11.3 無註冊瀏覽器探測。 | UX5-OPPORTUNITY |
| `E2E-03` | `main` / `E2E-03-N2` | UC-12 | 分派、聯絡與實際需求紀錄 | 保留完整分母（含未聯絡／拒絕／失敗）；認領本身不產生成交或獎金。 | `NOT_RUN` | S12.1–S12.4 無註冊瀏覽器探測。 | UX5-ATTRIBUTION |
| `E2E-03` | `main` / `E2E-03-N3` | UC-13 | 方案或下期固定報價核准與客戶決定 | 只向客戶顯示核准固定費與條件；拒絕或未接受則原服務依原約留存。 | `NOT_RUN` | S13.1–S13.3 無註冊瀏覽器探測。 | UX5-PRICING, UX5-SERVICE |
| `E2E-03` | `main` / `E2E-03-N4` | UC-04, UC-15, UC-21 | 契約成立、收入成本、獎金結算與成熟名單成效 | 同源成熟 cohort 貫穿收入認列、成本、異人覆核獎金與 KPI 下鑽（分母完整）。 | `NOT_RUN` | 缺成熟升級 cohort 共享 fixture（E2E-G06）、S15.3–S15.5 無探測；S15.2/S21.4 僅唯讀局部探測。 | UX5-SUBSCRIPTION, UX5-LEDGER, UX5-BONUS, UX5-KPI |
| `E2E-03` | `exception_recovery` / `E2E-03-X1` | — | 缺資料、授權用途不符、價格／容量未核定 | 標未知或草案，不得假設高獲利或自動漲價。 | `NOT_RUN` | 尚無同鏈瀏覽器探測。 | UX5-OPPORTUNITY, UX5-PRICING, UX5-MEMBER |
| `E2E-03` | `exception_recovery` / `E2E-03-X2` | — | 客戶拒絕報價或搶派／離職歸因爭議 | 原約依原價留存；爭議由異人裁定並保留完整歸屬歷史。 | `NOT_RUN` | 尚無同鏈瀏覽器探測。 | UX5-PRICING, UX5-ATTRIBUTION |
| `E2E-03` | `exception_recovery` / `E2E-03-X3` | — | 退款／拒付影響實現貢獻與獎金追調 | 追調一次且保留原成熟期分母，不刪除失敗戶美化成果。 | `NOT_RUN` | 待 UX5-LEDGER 與完整成熟 cohort 原件。 | UX5-BONUS, UX5-LEDGER, UX5-KPI |
| `E2E-04` | `main` / `E2E-04-N1` | UC-14 | 契約義務到期／客戶來訊分類原問題 | 跨通路重放不重複開案；履約與行政／客服共用同一原問題脈絡。 | `NOT_RUN` | S14.1 無獨立 3 寬探測；S14.2 僅於 f4e9c65b Chrome 含 1440px service_flow。 | UX5-SERVICE |
| `E2E-04` | `main` / `E2E-04-N2` | UC-14 | 專業履約／研究解說與行政子任務分流 | 具資格顧問處理專業、財會／資訊／客服處理子任務；轉派不結案且保留總等待時間。 | `NOT_RUN` | 缺跨部門子任務同輪多角色瀏覽器交接原件。 | UX5-SERVICE, UX5-LEDGER, UX5-REFUND |
| `E2E-04` | `main` / `E2E-04-N3` | UC-06, UC-07, UC-08 | 新的個別投資建議檢視與簽署 | 新個別建議走 UC-06/07 檢視與簽署；既有研究解說直接引用有效研究不增無效站點。 | `NOT_RUN` | 缺 S14.2 銜接 UC-06/07/08 之同鏈原件。 | UX5-RESEARCH, UX5-DELIVERY |
| `E2E-04` | `main` / `E2E-04-N4` | UC-14, UC-15, UC-21 | 對客回覆、可核驗解決結果與必要工時歸集 | 草稿作者不自核對客內容，未解同問題重開；工時與服務義務連結且未核定費率標未知。 | `NOT_RUN` | S14.3 缺 3 寬完整覆蓋與實際費率核定（目前僅暫估成本 1160 TWD 畫面）。 | UX5-SERVICE, UX5-LEDGER, UX5-KPI |
| `E2E-04` | `exception_recovery` / `E2E-04-X1` | — | 未解／同問題重開、投訴迴避與權限遮蔽 | 沿原案時間線重開；原承辦不可自關申訴；受限 AML 原件不進一般客服頁。 | `NOT_RUN` | f4e9c65b service_flow 含局部 1440px 重開／專責遮蔽，缺 3 寬、Edge 同版及多角色申訴迴避原件。 | UX5-SERVICE |
| `E2E-04` | `exception_recovery` / `E2E-04-X2` | — | 對客送達未知或儲存進度版本衝突 | 查原回執不重送；412 保留原狀態並提醒核對新版。 | `NOT_RUN` | f4e9c65b service_flow 含 save_case_progress 412 局部驗證，缺對客送達未知與 3 寬雙瀏覽器原件。 | UX5-SERVICE, UX5-DELIVERY |
| `E2E-05` | `intake` / `E2E-05-N1` | UC-16 | 受理原契約與原款項（區分終止退費／重複收款） | S16.1 明確選定原契約與原款項，區分終止退費、重複款與拒付。 | `NOT_RUN` | S16.1 無註冊瀏覽器探測；缺同客戶雙契約與重複款 UI 選取原件。 | UX5-REFUND, UX5-SUBSCRIPTION |
| `E2E-05` | `axis_1_termination_entitlement` / `E2E-05-A1-N1` | UC-04, UC-16 | 軸一：終止生效日與相應權益停用 | 終止按生效日停止相應契約權益，不等待退款結果；不影響同一客戶其他有效契約。 | `NOT_RUN` | 現有 E2E-05 局部鏈僅測重複款/部分退款保留 active 權益，未驗終止生效停權軸與雙契約隔離。 | UX5-SUBSCRIPTION, UX5-REFUND |
| `E2E-05` | `axis_1_termination_entitlement` / `E2E-05-A1-N2` | UC-16 | 軸一：重複收款維持原有效服務 | 重複款／溢收退回期間與結算後均維持原有效契約與權益 active。 | `PARTIAL_ONLY` | 局部驗證 settlement.json rights 為 active；仍缺 UI 跨頁雙契約對照與終止軸並列畫面。 | UX5-REFUND, UX5-SUBSCRIPTION |
| `E2E-05` | `axis_2_refund_payout_reconciliation` / `E2E-05-A2-N1` | UC-16, UC-15 | 軸二：退費試算、履約會計政策與異人覆核 | 按已履約／未賺取預收／稅費／原發票試算並經 Maker≠Checker 核准；退回保留原狀態。 | `PARTIAL_ONLY` | 局部 validate_return 僅測 API request_changes（403/412/200）；缺 UI 試算/審批與預收未賺收入、稅額拆分原件。 | UX5-REFUND, UX5-LEDGER |
| `E2E-05` | `axis_2_refund_payout_reconciliation` / `E2E-05-A2-N2` | UC-16, UC-21 | 軸二：查原退款／外部出款結果（未知待查不重退） | 逾時維持原鍵與 reconciliation_required，查原確定回執才入帳，不得重送。 | `PARTIAL_ONLY` | 局部驗證合成 submit_calls==1 與回調重播 duplicate；缺跨頁 UI 點擊查原與真金流／PG 持久層。 | UX5-REFUND, UX5-OPS |
| `E2E-05` | `axis_2_refund_payout_reconciliation` / `E2E-05-A2-N3` | UC-15, UC-16, UC-21 | 軸二：對帳、憑證與原獎金追調 | 現金／應收／預收／收入／稅／費／獎金全對帳，負向收入不雙重扣 E，追調重播冪等。 | `PARTIAL_ONLY` | 局部驗證單筆 refund 分錄與獎金追調重播回同 ID；缺多契約、拒付 S16.3、跨月會計政策 A/B 與完整 E 計算。 | UX5-LEDGER, UX5-BONUS, UX5-KPI |
| `E2E-05` | `exception_recovery` / `E2E-05-X1` | — | 已終止但退款結果未知 | 兩軸狀態並存且可見，不得為等退款延後終止或開啟重退。 | `NOT_RUN` | 未驗終止軸與未知退款並列畫面。 | UX5-SUBSCRIPTION, UX5-REFUND, UX5-OPS |
| `E2E-05` | `exception_recovery` / `E2E-05-X2` | — | Maker=Checker、過期版本 412、錯原發票或跨租戶 404 | 拒絕且不改變原結算分錄或出款狀態。 | `PARTIAL_ONLY` | 局部 API validate_return 覆蓋 403/412 與 missing 404；缺 UI 表單與錯原發票／拒付案例。 | UX5-REFUND, UX5-LEDGER |
| `E2E-05` | `exception_recovery` / `E2E-05-X3` | — | 雙回調／重播與明確失敗恢復 | 重播只記一次入帳與一次獎金追調；明確失敗才依權限恢復。 | `PARTIAL_ONLY` | 局部驗證回調重播 duplicate 與追調重播；缺明確失敗重試 UI 與拒付爭議回復。 | UX5-REFUND, UX5-BONUS, UX5-OPS |
| `E2E-06` | `main` / `E2E-06-N1` | UC-17, UC-18, UC-19 | 自動檢核與具體風險／例外判定 | 正常留結果不造多餘待辦；AML 來源故障不等於無風險，金融轉介不等於名單命中。 | `NOT_RUN` | S17.1/S17.2、S18.1/S18.2、S19.2/S19.3 無註冊瀏覽器探測。 | UX5-AML, UX5-COMPLIANCE, UX5-PEOPLE |
| `E2E-06` | `main` / `E2E-06-N2` | UC-17, UC-18, UC-19, UC-21 | 專責處置、影響範圍確認與立即撤權 | 限制範圍與解除條件明確；離職生效立即撤權且會話停用，不等交接完。 | `NOT_RUN` | S21.1/S21.3 無探測；S17.3/S18.3/S19.1 僅唯讀局部探測，缺匯出下載隔離與離職撤權實跑。 | UX5-AML, UX5-COMPLIANCE, UX5-PEOPLE, UX5-OPS |
| `E2E-06` | `main` / `E2E-06-N3` | UC-20 | 獨立抽查、缺失改善與複查關閉 | 母體完整封包抽樣，改善單位不可自關缺失，稽核獨立複查。 | `NOT_RUN` | S20.1 僅涵蓋母體補足與鎖定 3 樣本；S20.2/S20.3 改善與獨立關閉由 UX5-AUDIT-DEV-22 獨立追蹤，不併入本索引。 | UX5-AUDIT, UX5-AUDIT-DEV-22 |
| `E2E-06` | `exception_recovery` / `E2E-06-X1` | — | 未授權角色或跨租戶存取 AML／素材／人事／稽核 | 直接 URL/API 與匯出下載皆拒絕，畫面清除敏感資料。 | `NOT_RUN` | 僅有各自獨立唯讀 403 探測；缺同鏈多角色瀏覽器與匯出下載隔離原件。 | UX5-AML, UX5-COMPLIANCE, UX5-PEOPLE, UX5-AUDIT |
| `E2E-06` | `exception_recovery` / `E2E-06-X2` | — | 查原中途權限撤回、補回／新證據重審 | 立即清除舊敏感詳情，新證據滿足解除條件才恢復並保留歷史。 | `NOT_RUN` | 尚無同鏈瀏覽器探測。 | UX5-OPS, UX5-AML, UX5-PEOPLE |
| `E2E-07` | `main` / `E2E-07-N1` | UC-04, UC-07, UC-08, UC-16, UC-21 | 原動作送出但回覆不明（保留原識別與等待） | 涵蓋簽署、付款、退款、交付、權益同步、網站通知六類副作用；保留原 request/idempotency 識別。 | `NOT_RUN` | 僅有退款唯讀 S16.2/S21.2 局部探測；簽署、付款、交付、權益同步、網站通知與匹配/上傳遺失回應尚無同鏈原件。 | UX5-OPS, UX5-RESEARCH, UX5-SUBSCRIPTION, UX5-REFUND, UX5-DELIVERY, UX5-PROFILE |
| `E2E-07` | `main` / `E2E-07-N2` | UC-21 | 跨頁／重載／交接查詢原筆結果 | 服務重啟或重載後依原件與當前權限查回待決狀態；未知重查不得新增外部呼叫。 | `NOT_RUN` | 缺多程序持久 DB 重啟查原、跨角色交接與焦點不搶回（1280/1440/1600＋實機 Edge）完整原件。 | UX5-OPS, UX5-REFUND, UX5-KPI |
| `E2E-07` | `main` / `E2E-07-N3` | UC-21 | 確定結果分類與安全恢復 | 仍未知維持阻擋；已成功核驗補回；明確未成立才依當下權限修正恢復，並保留累積等待與修復成本。 | `NOT_RUN` | 尚無六類副作用之完整 sent→unknown→queried/success/definitive_failure 原件與 KPI 成本連結。 | UX5-OPS, UX5-REFUND, UX5-RESEARCH, UX5-DELIVERY, UX5-KPI |
| `E2E-07` | `exception_recovery` / `E2E-07-X1` | — | Timeout／408／5xx／查無收據 | 不得當成失敗或換鍵重做；來源視圖未變不證明命令未提交。 | `NOT_RUN` | E2E-G07 持久恢復缺口仍待修。 | UX5-OPS, UX5-MATCH, UX5-RESEARCH |
| `E2E-07` | `exception_recovery` / `E2E-07-X2` | — | 412 新版本比較、403/404 撤權清除與移焦保護 | 保留可用輸入但不自送；撤權清除資料；載入中主動移焦不搶回、原列消失不掉 BODY。 | `NOT_RUN` | 缺完整 3 寬與 Windows Edge 實機焦點／雙容器捲動原件。 | UX5-OPS, UX5-FOUNDATION |

### 4. 89 條正常流程與 199 個原稿例外（逐案例 288 列明細，含 `run_id` 與缺件）

| Case ID | Flow ID | 類型 | 子流程名稱 | 正式入口／探測 | 逐輪觀測（分版分輪含 `run_id`） | 驗收狀態 | 缺件原因 | 責任／追蹤卡 |
|---|---|---|---|---|---|---|---|---|
| `UX5-UC-01-A-N01` | `UC-01-A` | 正常 | 完整註冊資料到達與必要核對 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-A-E01` | `UC-01-A` | 例外 | 完整註冊資料到達與必要核對 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-A-E02` | `UC-01-A` | 例外 | 完整註冊資料到達與必要核對 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-B-N01` | `UC-01-B` | 正常 | 網站有檔案但後台未同步 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-B-E01` | `UC-01-B` | 例外 | 網站有檔案但後台未同步 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-B-E02` | `UC-01-B` | 例外 | 網站有檔案但後台未同步 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-C-N01` | `UC-01-C` | 正常 | 資料不一致更正及重審 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-C-E01` | `UC-01-C` | 例外 | 資料不一致更正及重審 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-C-E02` | `UC-01-C` | 例外 | 資料不一致更正及重審 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-D-N01` | `UC-01-D` | 正常 | 疑似重複註冊與主檔關聯 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-D-E01` | `UC-01-D` | 例外 | 疑似重複註冊與主檔關聯 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-01-D-E02` | `UC-01-D` | 例外 | 疑似重複註冊與主檔關聯 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PROFILE, UX5-UAT |
| `UX5-UC-02-A-N01` | `UC-02-A` | 正常 | 新模型資料核對與核定上架 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-CATALOG, UX5-UAT |
| `UX5-UC-02-A-E01` | `UC-02-A` | 例外 | 新模型資料核對與核定上架 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-CATALOG, UX5-UAT |
| `UX5-UC-02-A-E02` | `UC-02-A` | 例外 | 新模型資料核對與核定上架 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-CATALOG, UX5-UAT |
| `UX5-UC-02-B-N01` | `UC-02-B` | 正常 | 描述更新、風險變動與重新匹配 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-CATALOG, UX5-UAT |
| `UX5-UC-02-B-E01` | `UC-02-B` | 例外 | 描述更新、風險變動與重新匹配 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-CATALOG, UX5-UAT |
| `UX5-UC-02-B-E02` | `UC-02-B` | 例外 | 描述更新、風險變動與重新匹配 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-CATALOG, UX5-UAT |
| `UX5-UC-02-C-N01` | `UC-02-C` | 正常 | 暫停模型與恢復訂閱 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-CATALOG, UX5-UAT |
| `UX5-UC-02-C-E01` | `UC-02-C` | 例外 | 暫停模型與恢復訂閱 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-CATALOG, UX5-UAT |
| `UX5-UC-02-C-E02` | `UC-02-C` | 例外 | 暫停模型與恢復訂閱 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-CATALOG, UX5-UAT |
| `UX5-UC-03-A-N01` | `UC-03-A` | 正常 | 有效資料匹配可訂閱既有組合 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MATCH, UX5-UAT |
| `UX5-UC-03-A-E01` | `UC-03-A` | 例外 | 有效資料匹配可訂閱既有組合 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MATCH, UX5-UAT |
| `UX5-UC-03-A-E02` | `UC-03-A` | 例外 | 有效資料匹配可訂閱既有組合 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MATCH, UX5-UAT |
| `UX5-UC-03-B-N01` | `UC-03-B` | 正常 | 沒有合適組合與事實錯誤更正 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MATCH, UX5-UAT |
| `UX5-UC-03-B-E01` | `UC-03-B` | 例外 | 沒有合適組合與事實錯誤更正 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MATCH, UX5-UAT |
| `UX5-UC-03-B-E02` | `UC-03-B` | 例外 | 沒有合適組合與事實錯誤更正 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MATCH, UX5-UAT |
| `UX5-UC-03-C-N01` | `UC-03-C` | 正常 | 風險與需求變動後的重評 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MATCH, UX5-UAT |
| `UX5-UC-03-C-E01` | `UC-03-C` | 例外 | 風險與需求變動後的重評 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MATCH, UX5-UAT |
| `UX5-UC-03-C-E02` | `UC-03-C` | 例外 | 風險與需求變動後的重評 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MATCH, UX5-UAT |
| `UX5-UC-04-A-N01` | `UC-04-A` | 正常 | 新申辦成立並於約定日期啟用 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-A-E01` | `UC-04-A` | 例外 | 新申辦成立並於約定日期啟用 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-A-E02` | `UC-04-A` | 例外 | 新申辦成立並於約定日期啟用 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-B-N01` | `UC-04-B` | 正常 | 不承接、補正與已付款處理 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-B-E01` | `UC-04-B` | 例外 | 不承接、補正與已付款處理 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-B-E02` | `UC-04-B` | 例外 | 不承接、補正與已付款處理 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-C-N01` | `UC-04-C` | 正常 | 已具權益但網站開通未知或失敗 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-C-E01` | `UC-04-C` | 例外 | 已具權益但網站開通未知或失敗 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-C-E02` | `UC-04-C` | 例外 | 已具權益但網站開通未知或失敗 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-D-N01` | `UC-04-D` | 正常 | 增購、續約與指定契約終止 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-D-E01` | `UC-04-D` | 例外 | 增購、續約與指定契約終止 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-D-E02` | `UC-04-D` | 例外 | 增購、續約與指定契約終止 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-04-D-E03` | `UC-04-D` | 例外 | 增購、續約與指定契約終止 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SUBSCRIPTION, UX5-UAT |
| `UX5-UC-05-A-N01` | `UC-05-A` | 正常 | 新模型決策進入分析師待辦 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DECISION, UX5-UAT |
| `UX5-UC-05-A-E01` | `UC-05-A` | 例外 | 新模型決策進入分析師待辦 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DECISION, UX5-UAT |
| `UX5-UC-05-B-N01` | `UC-05-B` | 正常 | 重送事件與相同編號內容衝突 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DECISION, UX5-UAT |
| `UX5-UC-05-B-E01` | `UC-05-B` | 例外 | 重送事件與相同編號內容衝突 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DECISION, UX5-UAT |
| `UX5-UC-05-C-N01` | `UC-05-C` | 正常 | 來源缺證、過期或撤銷 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DECISION, UX5-UAT |
| `UX5-UC-05-C-E01` | `UC-05-C` | 例外 | 來源缺證、過期或撤銷 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DECISION, UX5-UAT |
| `UX5-UC-05-D-N01` | `UC-05-D` | 正常 | 重用共通研究而不為每位會員重做報告 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DECISION, UX5-UAT |
| `UX5-UC-05-D-E01` | `UC-05-D` | 例外 | 重用共通研究而不為每位會員重做報告 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DECISION, UX5-UAT |
| `UX5-UC-06-A-N01` | `UC-06-A` | 正常 | 原稿不修改，完成實質檢視 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-06-A-E01` | `UC-06-A` | 例外 | 原稿不修改，完成實質檢視 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-06-B-N01` | `UC-06-B` | 正常 | 下載、外部工具編修、上傳及差異確認 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-06-B-E01` | `UC-06-B` | 例外 | 下載、外部工具編修、上傳及差異確認 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-06-B-E02` | `UC-06-B` | 例外 | 下載、外部工具編修、上傳及差異確認 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-06-C-N01` | `UC-06-C` | 正常 | 退回補充、再次覆核與不採用 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-06-C-E01` | `UC-06-C` | 例外 | 退回補充、再次覆核與不採用 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-06-C-E02` | `UC-06-C` | 例外 | 退回補充、再次覆核與不採用 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-06-D-N01` | `UC-06-D` | 正常 | 審查中出現重大新資訊或資格改變 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-06-D-E01` | `UC-06-D` | 例外 | 審查中出現重大新資訊或資格改變 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-07-A-N01` | `UC-07-A` | 正常 | 本人確認成功，自動發布後解除交付依賴 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-07-A-E01` | `UC-07-A` | 例外 | 本人確認成功，自動發布後解除交付依賴 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-07-B-N01` | `UC-07-B` | 正常 | 簽署逾時未知、明確失敗及安全重試 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-07-B-E01` | `UC-07-B` | 例外 | 簽署逾時未知、明確失敗及安全重試 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-07-C-N01` | `UC-07-C` | 正常 | 簽署成功但報告發布或可讀檢查失敗 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-07-C-E01` | `UC-07-C` | 例外 | 簽署成功但報告發布或可讀檢查失敗 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-07-D-N01` | `UC-07-D` | 正常 | 具體批次確認與部分項目排除 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-07-D-E01` | `UC-07-D` | 例外 | 具體批次確認與部分項目排除 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-RESEARCH, UX5-UAT |
| `UX5-UC-08-A-N01` | `UC-08-A` | 正常 | 共用研究發布後，依不同權益交付建議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-A-E01` | `UC-08-A` | 例外 | 共用研究發布後，依不同權益交付建議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-A-E02` | `UC-08-A` | 例外 | 共用研究發布後，依不同權益交付建議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-B-N01` | `UC-08-B` | 正常 | 部分交付失敗或未知，查原筆後恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-B-E01` | `UC-08-B` | 例外 | 部分交付失敗或未知，查原筆後恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-B-E02` | `UC-08-B` | 例外 | 部分交付失敗或未知，查原筆後恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-C-N01` | `UC-08-C` | 正常 | 已發布內容更正、撤回與受影響通知 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-C-E01` | `UC-08-C` | 例外 | 已發布內容更正、撤回與受影響通知 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-C-E02` | `UC-08-C` | 例外 | 已發布內容更正、撤回與受影響通知 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-C-E03` | `UC-08-C` | 例外 | 已發布內容更正、撤回與受影響通知 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-D-N01` | `UC-08-D` | 正常 | 研究下載連結、歷史版本與私密隔離 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-D-E01` | `UC-08-D` | 例外 | 研究下載連結、歷史版本與私密隔離 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-08-D-E02` | `UC-08-D` | 例外 | 研究下載連結、歷史版本與私密隔離 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-DELIVERY, UX5-UAT |
| `UX5-UC-09-A-N01` | `UC-09-A` | 正常 | 有效專屬服務建立資料與 agent 參照 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-09-A-E01` | `UC-09-A` | 例外 | 有效專屬服務建立資料與 agent 參照 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-09-A-E02` | `UC-09-A` | 例外 | 有效專屬服務建立資料與 agent 參照 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-09-B-N01` | `UC-09-B` | 正常 | 持倉資料過期、矛盾與恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-09-B-E01` | `UC-09-B` | 例外 | 持倉資料過期、矛盾與恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-09-B-E02` | `UC-09-B` | 例外 | 持倉資料過期、矛盾與恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-09-C-N01` | `UC-09-C` | 正常 | 撤回資料授權或專屬服務終止 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-09-C-E01` | `UC-09-C` | 例外 | 撤回資料授權或專屬服務終止 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-09-C-E02` | `UC-09-C` | 例外 | 撤回資料授權或專屬服務終止 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-A-N01` | `UC-10-A` | 正常 | 共通研究支撐具體專屬建議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-A-E01` | `UC-10-A` | 例外 | 共通研究支撐具體專屬建議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-A-E02` | `UC-10-A` | 例外 | 共通研究支撐具體專屬建議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-B-N01` | `UC-10-B` | 正常 | 私人交付、會員自主採納與執行回報 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-B-E01` | `UC-10-B` | 例外 | 私人交付、會員自主採納與執行回報 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-B-E02` | `UC-10-B` | 例外 | 私人交付、會員自主採納與執行回報 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-B-E03` | `UC-10-B` | 例外 | 私人交付、會員自主採納與執行回報 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-C-N01` | `UC-10-C` | 正常 | 實際客戶結果、資料更正與內部價值評估 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-C-E01` | `UC-10-C` | 例外 | 實際客戶結果、資料更正與內部價值評估 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-C-E02` | `UC-10-C` | 例外 | 實際客戶結果、資料更正與內部價值評估 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-10-C-E03` | `UC-10-C` | 例外 | 實際客戶結果、資料更正與內部價值評估 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-MEMBER, UX5-UAT |
| `UX5-UC-11-A-N01` | `UC-11-A` | 正常 | S01 留資與 S02 活動後聯絡：先確認用途，再建立機會 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-A-E01` | `UC-11-A` | 例外 | S01 留資與 S02 活動後聯絡：先確認用途，再建立機會 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-A-E02` | `UC-11-A` | 例外 | S01 留資與 S02 活動後聯絡：先確認用途，再建立機會 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-B-N01` | `UC-11-B` | 正常 | S03 線上會員升標準：從實際互動需求建立候選 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-B-E01` | `UC-11-B` | 例外 | S03 線上會員升標準：從實際互動需求建立候選 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-B-E02` | `UC-11-B` | 例外 | S03 線上會員升標準：從實際互動需求建立候選 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-B-E03` | `UC-11-B` | 例外 | S03 線上會員升標準：從實際互動需求建立候選 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-C-N01` | `UC-11-C` | 正常 | S04 標準升親帶：需求、承接能力與適合度一起看 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-C-E01` | `UC-11-C` | 例外 | S04 標準升親帶：需求、承接能力與適合度一起看 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-C-E02` | `UC-11-C` | 例外 | S04 標準升親帶：需求、承接能力與適合度一起看 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-C-E03` | `UC-11-C` | 例外 | S04 標準升親帶：需求、承接能力與適合度一起看 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-D-N01` | `UC-11-D` | 正常 | S05 續約與 S06 年度回顧：同一契約兩種工作目的 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-D-E01` | `UC-11-D` | 例外 | S05 續約與 S06 年度回顧：同一契約兩種工作目的 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-D-E02` | `UC-11-D` | 例外 | S05 續約與 S06 年度回顧：同一契約兩種工作目的 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-D-E03` | `UC-11-D` | 例外 | S05 續約與 S06 年度回顧：同一契約兩種工作目的 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-E-N01` | `UC-11-E` | 正常 | S07 客戶主動要求：服務詢問先分流，再形成商機 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-E-E01` | `UC-11-E` | 例外 | S07 客戶主動要求：服務詢問先分流，再形成商機 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-E-E02` | `UC-11-E` | 例外 | S07 客戶主動要求：服務詢問先分流，再形成商機 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-E-E03` | `UC-11-E` | 例外 | S07 客戶主動要求：服務詢問先分流，再形成商機 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-F-N01` | `UC-11-F` | 正常 | 自動續約正常流、扣款障礙排除與留存分流 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-F-E01` | `UC-11-F` | 例外 | 自動續約正常流、扣款障礙排除與留存分流 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-F-E02` | `UC-11-F` | 例外 | 自動續約正常流、扣款障礙排除與留存分流 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-F-E03` | `UC-11-F` | 例外 | 自動續約正常流、扣款障礙排除與留存分流 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-11-F-E04` | `UC-11-F` | 例外 | 自動續約正常流、扣款障礙排除與留存分流 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPPORTUNITY, UX5-UAT |
| `UX5-UC-12-A-N01` | `UC-12-A` | 正常 | 同來源分層分派與離職交接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-A-E01` | `UC-12-A` | 例外 | 同來源分層分派與離職交接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-A-E02` | `UC-12-A` | 例外 | 同來源分層分派與離職交接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-A-E03` | `UC-12-A` | 例外 | 同來源分層分派與離職交接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-B-N01` | `UC-12-B` | 正常 | 聯絡結果、暫緩與承諾追蹤 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-B-E01` | `UC-12-B` | 例外 | 聯絡結果、暫緩與承諾追蹤 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-B-E02` | `UC-12-B` | 例外 | 聯絡結果、暫緩與承諾追蹤 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-B-E03` | `UC-12-B` | 例外 | 聯絡結果、暫緩與承諾追蹤 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-C-N01` | `UC-12-C` | 正常 | 實際促成歸屬、爭議裁定與退費獎金調整 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-C-E01` | `UC-12-C` | 例外 | 實際促成歸屬、爭議裁定與退費獎金調整 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-C-E02` | `UC-12-C` | 例外 | 實際促成歸屬、爭議裁定與退費獎金調整 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-C-E03` | `UC-12-C` | 例外 | 實際促成歸屬、爭議裁定與退費獎金調整 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-D-N01` | `UC-12-D` | 正常 | 整批客戶績效與事前預期比較 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-D-E01` | `UC-12-D` | 例外 | 整批客戶績效與事前預期比較 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-D-E02` | `UC-12-D` | 例外 | 整批客戶績效與事前預期比較 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-D-E03` | `UC-12-D` | 例外 | 整批客戶績效與事前預期比較 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-E-N01` | `UC-12-E` | 正常 | 規則品質檢討、試算與受控改版 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-E-E01` | `UC-12-E` | 例外 | 規則品質檢討、試算與受控改版 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-E-E02` | `UC-12-E` | 例外 | 規則品質檢討、試算與受控改版 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-E-E03` | `UC-12-E` | 例外 | 規則品質檢討、試算與受控改版 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-F-N01` | `UC-12-F` | 正常 | 公司名單回收、認領與合格再開發 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-F-E01` | `UC-12-F` | 例外 | 公司名單回收、認領與合格再開發 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-F-E02` | `UC-12-F` | 例外 | 公司名單回收、認領與合格再開發 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-F-E03` | `UC-12-F` | 例外 | 公司名單回收、認領與合格再開發 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-F-E04` | `UC-12-F` | 例外 | 公司名單回收、認領與合格再開發 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-12-F-E05` | `UC-12-F` | 例外 | 公司名單回收、認領與合格再開發 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-ATTRIBUTION, UX5-UAT |
| `UX5-UC-13-A-N01` | `UC-13-A` | 正常 | 建立方案、成本驗證與容量核准 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-A-E01` | `UC-13-A` | 例外 | 建立方案、成本驗證與容量核准 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-A-E02` | `UC-13-A` | 例外 | 建立方案、成本驗證與容量核准 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-A-E03` | `UC-13-A` | 例外 | 建立方案、成本驗證與容量核准 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-B-N01` | `UC-13-B` | 正常 | 內部價值評估：同服務下期調價或真實升級 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-B-E01` | `UC-13-B` | 例外 | 內部價值評估：同服務下期調價或真實升級 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-B-E02` | `UC-13-B` | 例外 | 內部價值評估：同服務下期調價或真實升級 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-B-E03` | `UC-13-B` | 例外 | 內部價值評估：同服務下期調價或真實升級 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-C-N01` | `UC-13-C` | 正常 | 固定報價核定、退回與客戶明確同意 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-C-E01` | `UC-13-C` | 例外 | 固定報價核定、退回與客戶明確同意 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-C-E02` | `UC-13-C` | 例外 | 固定報價核定、退回與客戶明確同意 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-C-E03` | `UC-13-C` | 例外 | 固定報價核定、退回與客戶明確同意 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-D-N01` | `UC-13-D` | 正常 | 升級或續約成立：權益、收入、歸屬與成本同步銜接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-D-E01` | `UC-13-D` | 例外 | 升級或續約成立：權益、收入、歸屬與成本同步銜接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-D-E02` | `UC-13-D` | 例外 | 升級或續約成立：權益、收入、歸屬與成本同步銜接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-D-E03` | `UC-13-D` | 例外 | 升級或續約成立：權益、收入、歸屬與成本同步銜接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-E-N01` | `UC-13-E` | 正常 | 拒絕、過期、撤回與保留原價 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-E-E01` | `UC-13-E` | 例外 | 拒絕、過期、撤回與保留原價 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-E-E02` | `UC-13-E` | 例外 | 拒絕、過期、撤回與保留原價 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-13-E-E03` | `UC-13-E` | 例外 | 拒絕、過期、撤回與保留原價 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PRICING, UX5-UAT |
| `UX5-UC-14-A-N01` | `UC-14-A` | 正常 | 契約主動服務：年度回顧與約定顧問會議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-A-E01` | `UC-14-A` | 例外 | 契約主動服務：年度回顧與約定顧問會議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-A-E02` | `UC-14-A` | 例外 | 契約主動服務：年度回顧與約定顧問會議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-A-E03` | `UC-14-A` | 例外 | 契約主動服務：年度回顧與約定顧問會議 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-B-N01` | `UC-14-B` | 正常 | 客戶被動專業提問：原權益履約與新建議分流 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-B-E01` | `UC-14-B` | 例外 | 客戶被動專業提問：原權益履約與新建議分流 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-B-E02` | `UC-14-B` | 例外 | 客戶被動專業提問：原權益履約與新建議分流 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-B-E03` | `UC-14-B` | 例外 | 客戶被動專業提問：原權益履約與新建議分流 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-C-N01` | `UC-14-C` | 正常 | 行政客服：帳務、登入與交付問題共用原案 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-C-E01` | `UC-14-C` | 例外 | 行政客服：帳務、登入與交付問題共用原案 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-C-E02` | `UC-14-C` | 例外 | 行政客服：帳務、登入與交付問題共用原案 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-C-E03` | `UC-14-C` | 例外 | 行政客服：帳務、登入與交付問題共用原案 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-D-N01` | `UC-14-D` | 正常 | 申訴、補救、退款與獨立檢視 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-D-E01` | `UC-14-D` | 例外 | 申訴、補救、退款與獨立檢視 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-D-E02` | `UC-14-D` | 例外 | 申訴、補救、退款與獨立檢視 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-D-E03` | `UC-14-D` | 例外 | 申訴、補救、退款與獨立檢視 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-E-N01` | `UC-14-E` | 正常 | 會員活動履約、後續需求與成本效益 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-E-E01` | `UC-14-E` | 例外 | 會員活動履約、後續需求與成本效益 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-E-E02` | `UC-14-E` | 例外 | 會員活動履約、後續需求與成本效益 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-14-E-E03` | `UC-14-E` | 例外 | 會員活動履約、後續需求與成本效益 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-SERVICE, UX5-UAT |
| `UX5-UC-15-A-N01` | `UC-15-A` | 正常 | 契約應收與金流、銀行三方對帳 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-A-E01` | `UC-15-A` | 例外 | 契約應收與金流、銀行三方對帳 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-A-E02` | `UC-15-A` | 例外 | 契約應收與金流、銀行三方對帳 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-B-N01` | `UC-15-B` | 正常 | 按履約期間認列與憑證調整 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-B-E01` | `UC-15-B` | 例外 | 按履約期間認列與憑證調整 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-B-E02` | `UC-15-B` | 例外 | 按履約期間認列與憑證調整 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-C-N01` | `UC-15-C` | 正常 | 供應商請款、驗收、應付與出款 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-C-E01` | `UC-15-C` | 例外 | 供應商請款、驗收、應付與出款 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-C-E02` | `UC-15-C` | 例外 | 供應商請款、驗收、應付與出款 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-D-N01` | `UC-15-D` | 正常 | 獎金試算、獨立核准、發放及追調 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-D-E01` | `UC-15-D` | 例外 | 獎金試算、獨立核准、發放及追調 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-D-E02` | `UC-15-D` | 例外 | 獎金試算、獨立核准、發放及追調 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-D-E03` | `UC-15-D` | 例外 | 獎金試算、獨立核准、發放及追調 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-E-N01` | `UC-15-E` | 正常 | 預算、費用分攤、資產與營業保證金管理 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-E-E01` | `UC-15-E` | 例外 | 預算、費用分攤、資產與營業保證金管理 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-E-E02` | `UC-15-E` | 例外 | 預算、費用分攤、資產與營業保證金管理 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-F-N01` | `UC-15-F` | 正常 | 月結、會計匯出及關帳後更正 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-F-E01` | `UC-15-F` | 例外 | 月結、會計匯出及關帳後更正 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-F-E02` | `UC-15-F` | 例外 | 月結、會計匯出及關帳後更正 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-G-N01` | `UC-15-G` | 正常 | 獎金政策A/B成本試算、補正與獨立核定 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-G-E01` | `UC-15-G` | 例外 | 獎金政策A/B成本試算、補正與獨立核定 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-G-E02` | `UC-15-G` | 例外 | 獎金政策A/B成本試算、補正與獨立核定 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UX5-UC-15-G-E03` | `UC-15-G` | 例外 | 獎金政策A/B成本試算、補正與獨立核定 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `UX5-UC-16-A-N01` | `UC-16-A` | 正常 | 終止生效、退費核准與款項分開追蹤 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-16-A-E01` | `UC-16-A` | 例外 | 終止生效、退費核准與款項分開追蹤 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-16-A-E02` | `UC-16-A` | 例外 | 終止生效、退費核准與款項分開追蹤 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-16-A-E03` | `UC-16-A` | 例外 | 終止生效、退費核准與款項分開追蹤 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-16-B-N01` | `UC-16-B` | 正常 | 重複扣款或溢收退回且保留原服務 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-16-B-E01` | `UC-16-B` | 例外 | 重複扣款或溢收退回且保留原服務 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-16-B-E02` | `UC-16-B` | 例外 | 重複扣款或溢收退回且保留原服務 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-16-C-N01` | `UC-16-C` | 正常 | 退款結果未知、明確失敗與拒付回覆 | `run.py::settle_refund` | `f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-refund` chrome PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-msedge-refund` msedge PASS (exec=1,skip=0) | `NOT_RUN` | `partial_probe_only_not_full_acceptance`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-16-C-E01` | `UC-16-C` | 例外 | 退款結果未知、明確失敗與拒付回覆 | `run.py::settle_refund` | `f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-refund` chrome PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-msedge-refund` msedge PASS (exec=1,skip=0) | `NOT_RUN` | `partial_probe_only_not_full_acceptance`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-16-C-E02` | `UC-16-C` | 例外 | 退款結果未知、明確失敗與拒付回覆 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-REFUND, UX5-UAT |
| `UX5-UC-17-A-N01` | `UC-17-A` | 正常 | 建立關係與週期／名單更新的自動檢核及例外 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-A-E01` | `UC-17-A` | 例外 | 建立關係與週期／名單更新的自動檢核及例外 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-A-E02` | `UC-17-A` | 例外 | 建立關係與週期／名單更新的自動檢核及例外 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-B-N01` | `UC-17-B` | 正常 | 第三人付款／異常退款的EDD與分層處置 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-B-E01` | `UC-17-B` | 例外 | 第三人付款／異常退款的EDD與分層處置 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-B-E02` | `UC-17-B` | 例外 | 第三人付款／異常退款的EDD與分層處置 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-C-N01` | `UC-17-C` | 正常 | 可疑事項判斷、核決、外部申報及補正 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-C-E01` | `UC-17-C` | 例外 | 可疑事項判斷、核決、外部申報及補正 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-C-E02` | `UC-17-C` | 例外 | 可疑事項判斷、核決、外部申報及補正 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-D-N01` | `UC-17-D` | 正常 | 新證據複核、解除限制與證據留存 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-D-E01` | `UC-17-D` | 例外 | 新證據複核、解除限制與證據留存 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-17-D-E02` | `UC-17-D` | 例外 | 新證據複核、解除限制與證據留存 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AML, UX5-UAT |
| `UX5-UC-18-A-N01` | `UC-18-A` | 正常 | 素材送審、退修與核准版本使用 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-COMPLIANCE, UX5-UAT |
| `UX5-UC-18-A-E01` | `UC-18-A` | 例外 | 素材送審、退修與核准版本使用 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-COMPLIANCE, UX5-UAT |
| `UX5-UC-18-A-E02` | `UC-18-A` | 例外 | 素材送審、退修與核准版本使用 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-COMPLIANCE, UX5-UAT |
| `UX5-UC-18-B-N01` | `UC-18-B` | 正常 | 活動／通路使用證據、申報與撤回 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-COMPLIANCE, UX5-UAT |
| `UX5-UC-18-B-E01` | `UC-18-B` | 例外 | 活動／通路使用證據、申報與撤回 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-COMPLIANCE, UX5-UAT |
| `UX5-UC-18-B-E02` | `UC-18-B` | 例外 | 活動／通路使用證據、申報與撤回 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-COMPLIANCE, UX5-UAT |
| `UX5-UC-18-C-N01` | `UC-18-C` | 正常 | 產品或規範改變引發制度與契約改版 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-COMPLIANCE, UX5-UAT |
| `UX5-UC-18-C-E01` | `UC-18-C` | 例外 | 產品或規範改變引發制度與契約改版 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-COMPLIANCE, UX5-UAT |
| `UX5-UC-18-C-E02` | `UC-18-C` | 例外 | 產品或規範改變引發制度與契約改版 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-COMPLIANCE, UX5-UAT |
| `UX5-UC-19-A-N01` | `UC-19-A` | 正常 | 到職、異動、資格失效與合格代理 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-19-A-E01` | `UC-19-A` | 例外 | 到職、異動、資格失效與合格代理 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-19-A-E02` | `UC-19-A` | 例外 | 到職、異動、資格失效與合格代理 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-19-B-N01` | `UC-19-B` | 正常 | 必要訓練指派、補證與職務缺口 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-19-B-E01` | `UC-19-B` | 例外 | 必要訓練指派、補證與職務缺口 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-19-B-E02` | `UC-19-B` | 例外 | 必要訓練指派、補證與職務缺口 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-19-C-N01` | `UC-19-C` | 正常 | 個人交易申報、利益衝突與研究迴避 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-19-C-E01` | `UC-19-C` | 例外 | 個人交易申報、利益衝突與研究迴避 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-19-C-E02` | `UC-19-C` | 例外 | 個人交易申報、利益衝突與研究迴避 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-20-A-N01` | `UC-20-A` | 正常 | 核定計畫、完整母體與獨立抽樣 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UX5-UC-20-A-E01` | `UC-20-A` | 例外 | 核定計畫、完整母體與獨立抽樣 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UX5-UC-20-A-E02` | `UC-20-A` | 例外 | 核定計畫、完整母體與獨立抽樣 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UX5-UC-20-B-N01` | `UC-20-B` | 正常 | 原證據取用、缺口與查核結論 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UX5-UC-20-B-E01` | `UC-20-B` | 例外 | 原證據取用、缺口與查核結論 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UX5-UC-20-B-E02` | `UC-20-B` | 例外 | 原證據取用、缺口與查核結論 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UX5-UC-20-C-N01` | `UC-20-C` | 正常 | 改善提交、獨立複查、展延與再發 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UX5-UC-20-C-E01` | `UC-20-C` | 例外 | 改善提交、獨立複查、展延與再發 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UX5-UC-20-C-E02` | `UC-20-C` | 例外 | 改善提交、獨立複查、展延與再發 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `UX5-UC-21-A-N01` | `UC-21-A` | 正常 | 到職、調職、代理授權與定期複核 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-21-A-E01` | `UC-21-A` | 例外 | 到職、調職、代理授權與定期複核 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-21-A-E02` | `UC-21-A` | 例外 | 到職、調職、代理授權與定期複核 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-21-B-N01` | `UC-21-B` | 正常 | 離職生效即撤權、會話停用與未完工作交接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-21-B-E01` | `UC-21-B` | 例外 | 離職生效即撤權、會話停用與未完工作交接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-21-B-E02` | `UC-21-B` | 例外 | 離職生效即撤權、會話停用與未完工作交接 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-PEOPLE, UX5-UAT |
| `UX5-UC-21-C-N01` | `UC-21-C` | 正常 | 外部結果未知、版本衝突及安全恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-C-E01` | `UC-21-C` | 例外 | 外部結果未知、版本衝突及安全恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-C-E02` | `UC-21-C` | 例外 | 外部結果未知、版本衝突及安全恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-D-N01` | `UC-21-D` | 正常 | 資安事件圍堵、保全、通報與恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-D-E01` | `UC-21-D` | 例外 | 資安事件圍堵、保全、通報與恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-D-E02` | `UC-21-D` | 例外 | 資安事件圍堵、保全、通報與恢復 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-E-N01` | `UC-21-E` | 正常 | 個資查詢、更正、停止利用或刪除請求 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-E-E01` | `UC-21-E` | 例外 | 個資查詢、更正、停止利用或刪除請求 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-E-E02` | `UC-21-E` | 例外 | 個資查詢、更正、停止利用或刪除請求 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-F-N01` | `UC-21-F` | 正常 | 供應商接入、範圍變更與退出 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-F-E01` | `UC-21-F` | 例外 | 供應商接入、範圍變更與退出 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-F-E02` | `UC-21-F` | 例外 | 供應商接入、範圍變更與退出 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-G-N01` | `UC-21-G` | 正常 | 備份、隔離復原演練與營運恢復驗證 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-G-E01` | `UC-21-G` | 例外 | 備份、隔離復原演練與營運恢復驗證 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-G-E02` | `UC-21-G` | 例外 | 備份、隔離復原演練與營運恢復驗證 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-OPS, UX5-UAT |
| `UX5-UC-21-H-N01` | `UC-21-H` | 正常 | 同口徑經營分析、來源下鑽與改善驗證 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-KPI, UX5-UAT |
| `UX5-UC-21-H-E01` | `UC-21-H` | 例外 | 同口徑經營分析、來源下鑽與改善驗證 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-KPI, UX5-UAT |
| `UX5-UC-21-H-E02` | `UC-21-H` | 例外 | 同口徑經營分析、來源下鑽與改善驗證 | 無 | 無（NOT_RUN） | `NOT_RUN` | `no_registered_official_probe`, `missing_same_integrated_sha_same_run_full_acceptance` | UX5-KPI, UX5-UAT |

### 5. 60 個畫面模式（逐畫面寬度、鍵盤、11 共用狀態、Hosted vs 實機 Edge `UX4-UAT` 缺件）

| Screen ID | 畫面名稱 | 候選路由 | 正式探測 | 逐輪觀測（分版分輪含 `run_id`） | 寬度／鍵盤／11 狀態／瀏覽器（Hosted vs 實機）缺件 | 責任／追蹤卡 |
|---|---|---|---|---|---|---|
| `S00.1` | 我的工作：角色工作清單 | `/work` | `browser.mjs::workbench` | `f4e9c65b`/`f4e9c65b` `ci-52059164556-1-negative` chrome(neg) FAIL (exec=1,skip=0) [completed-count]<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-positive` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-FOUNDATION, UX5-UAT |
| `S00.2` | 客戶 360：同一客戶的工作上下文 | `/customers`, `/customers/:id`, `/applications` | `profile.mjs::profile` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S00-2` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-diagnostics` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：缺（無鍵盤斷言）；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PROFILE, UX5-UAT |
| `S01.1` | 客戶 360：資料核對模式 | `/customers`, `/customers/:id`, `/applications` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PROFILE, UX5-UAT |
| `S01.2` | 資料更正要求與重複身分判定抽屜 | `/customers`, `/customers/:id`, `/applications` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PROFILE, UX5-UAT |
| `S02.1` | 模型目錄詳情與來源核對 | `/catalog` | `catalog.mjs::catalog` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S02-1` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-catalog` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(1)，缺完整 Tab／焦點恢復／雙捲動；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-CATALOG, UX5-UAT |
| `S02.2` | 上架審查與服務影響確認 | `/catalog` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-CATALOG, UX5-UAT |
| `S03.1` | 投資屬性與模型匹配結果 | `/suitability/assessments/:id` | `matching.mjs::matching` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S03-1` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-matching` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：缺（無鍵盤斷言）；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-MATCH, UX5-UAT |
| `S03.2` | 適合度釐清與重大變動處理抽屜 | `/suitability/assessments/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-MATCH, UX5-UAT |
| `S04.1` | 申辦案件：條件與狀態總覽 | `/applications`, `/applications/:id`, `/contracts/:id`, `/entitlements` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-SUBSCRIPTION, UX5-UAT |
| `S04.2` | 公司承接／退回／不承接決定抽屜 | `/applications`, `/applications/:id`, `/contracts/:id`, `/entitlements` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-SUBSCRIPTION, UX5-UAT |
| `S04.3` | 契約變更、續期與終止影響抽屜 | `/applications`, `/applications/:id`, `/contracts/:id`, `/entitlements` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-SUBSCRIPTION, UX5-UAT |
| `S05.1` | 決策收件與事件工作頁 | `/research/candidates?view=decisions`, `/reviews/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-DECISION, UX5-UAT |
| `S05.2` | 來源衝突、缺件與修復詳情 | `/research/candidates?view=decisions`, `/reviews/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-DECISION, UX5-UAT |
| `S06.1` | 研究工作頁：原稿檢視與適用性確認 | `/reviews/:id`, `/reports/:id/versions`, `/report-versions/:id/sign` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-RESEARCH, UX5-UAT |
| `S06.2` | 外部編修、上傳新版本及差異模式 | `/reviews/:id`, `/reports/:id/versions`, `/report-versions/:id/sign` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-RESEARCH, UX5-UAT |
| `S07.1` | 簽署前整包預覽與本人確認 | `/reviews/:id`, `/reports/:id/versions`, `/report-versions/:id/sign` | `research.mjs::research` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S07-1` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-diagnostics` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：缺（無鍵盤斷言）；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-RESEARCH, UX5-UAT |
| `S07.2` | 簽署結果、發布依賴與待查恢復 | `/reviews/:id`, `/reports/:id/versions`, `/report-versions/:id/sign` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-RESEARCH, UX5-UAT |
| `S08.1` | 發布詳情與逐會員交付工作台 | `/deliveries`, `/publications/:id` | `delivery.mjs::delivery` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S08-1` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-delivery` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(2)，缺完整 Tab／焦點恢復／雙捲動；狀態：2/11 局部、9/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-DELIVERY, UX5-UAT |
| `S08.2` | 更正／撤回與研究連結查核模式 | `/deliveries`, `/publications/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-DELIVERY, UX5-UAT |
| `S09.1` | 會員專屬組合工作頁 | `/entitlements` | `member.mjs::member` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S09-1` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-member` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(1)，缺完整 Tab／焦點恢復／雙捲動；狀態：2/11 局部、9/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-MEMBER, UX5-UAT |
| `S09.2` | 專屬服務啟用與授權變更抽屜 | `/entitlements` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-MEMBER, UX5-UAT |
| `S10.1` | 研究工作頁：會員適用性模式 | `/entitlements` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-MEMBER, UX5-UAT |
| `S10.2` | 專屬交付與執行結果分頁 | `/entitlements` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-MEMBER, UX5-UAT |
| `S11.1` | 機會來源清單與篩選說明抽屜 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-OPPORTUNITY, UX5-UAT |
| `S11.2` | 機會詳情與聯絡結果 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-OPPORTUNITY, UX5-UAT |
| `S11.3` | 來源規則與逐筆入選證據 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-OPPORTUNITY, UX5-UAT |
| `S12.1` | 分派與聯絡工作台 | `/crm/worklists`, `/crm/opportunities/:id`, `/crm/funnel`, `/ownership/pool`, `/ownership/transfers` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-ATTRIBUTION, UX5-UAT |
| `S12.2` | 成交歸屬、爭議與獎金連結 | `/crm/worklists`, `/crm/opportunities/:id`, `/crm/funnel`, `/ownership/pool`, `/ownership/transfers` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-ATTRIBUTION, UX5-UAT |
| `S12.3` | 來源績效、客戶貢獻與規則品質 | `/crm/worklists`, `/crm/opportunities/:id`, `/crm/funnel`, `/ownership/pool`, `/ownership/transfers` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-ATTRIBUTION, UX5-UAT |
| `S12.4` | 公司名單、服務涵蓋期間與認領 | `/crm/worklists`, `/crm/opportunities/:id`, `/crm/funnel`, `/ownership/pool`, `/ownership/transfers` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-ATTRIBUTION, UX5-UAT |
| `S13.1` | 服務方案及容量版本 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PRICING, UX5-UAT |
| `S13.2` | 內部價值評估與固定報價工作頁 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PRICING, UX5-UAT |
| `S13.3` | 報價核准、客戶決定與申辦銜接 | `/crm/worklists`, `/crm/opportunities/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PRICING, UX5-UAT |
| `S14.1` | 履約日程與待安排工作 | `/support`, `/support/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-SERVICE, UX5-UAT |
| `S14.2` | 同一案件的服務／客服工作頁 | `/support`, `/support/:id` | `service.mjs::service` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S14-2` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-service` chrome PASS (exec=1,skip=0) | 寬度：唯讀 3 寬，service_flow 僅 1440px；鍵盤：僅局部(1)，缺完整 Tab／焦點恢復／雙捲動；狀態：5/11 局部、6/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-SERVICE, UX5-UAT |
| `S14.3` | 結案、交付證據與成本確認 | `/support`, `/support/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-SERVICE, UX5-UAT |
| `S15.1` | 收款對帳差異工作頁 | `/finance/reconciliation`, `/finance/revenue`, `/finance/close` | `reconciliation.mjs::reconciliation` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S15-1` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-diagnostics` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(1)，缺完整 Tab／焦點恢復／雙捲動；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-LEDGER, UX5-UAT |
| `S15.2` | 收入認列、憑證與月結工作頁 | `/finance/reconciliation`, `/finance/revenue`, `/finance/close` | `revenue.mjs::revenue` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S15-2` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-diagnostics` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(2)，缺完整 Tab／焦點恢復／雙捲動；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-LEDGER, UX5-UAT |
| `S15.3` | 支出、應付、預算與資產工作頁 | `/finance/reconciliation`, `/finance/revenue`, `/finance/close` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-LEDGER, UX5-UAT |
| `S15.4` | 獎金結算與追調工作頁 | `/commissions`, `/commissions/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `S15.5` | 獎金政策試算與核定模式 | `/commissions`, `/commissions/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-BONUS, UX5-LEDGER, UX5-UAT |
| `S16.1` | 契約終止與退費試算 | `/finance/refunds`, `/finance/refunds/:id`, `/contracts/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-REFUND, UX5-UAT |
| `S16.2` | 退款核准與外部結果 | `/finance/refunds`, `/finance/refunds/:id`, `/contracts/:id` | `refund.mjs::refund` | `f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-refund` chrome PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-msedge-refund` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-refund` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(1)，缺完整 Tab／焦點恢復／雙捲動；狀態：2/11 局部、9/11 未驗；瀏覽器：已有同版 Chrome＋hosted Edge（局部）；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-REFUND, UX5-UAT |
| `S16.3` | 重複收款、拒付與退款後勾稽 | `/finance/refunds`, `/finance/refunds/:id`, `/contracts/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-REFUND, UX5-UAT |
| `S17.1` | AML例外與命中比對工作頁 | `/aml/cases`, `/aml/cases/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-AML, UX5-UAT |
| `S17.2` | EDD調查與關係處置 | `/aml/cases`, `/aml/cases/:id` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-AML, UX5-UAT |
| `S17.3` | 受限申報、留存與後續覆核 | `/aml/cases`, `/aml/cases/:id` | `aml.mjs::aml` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S17-3` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-diagnostics` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(1)，缺完整 Tab／焦點恢復／雙捲動；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-AML, UX5-UAT |
| `S18.1` | 素材版本與事前審查 | `/compliance` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-COMPLIANCE, UX5-UAT |
| `S18.2` | 實際使用、活動證據與撤回 | `/compliance` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-COMPLIANCE, UX5-UAT |
| `S18.3` | 制度、契約及政策改版影響頁 | `/compliance` | `compliance.mjs::compliance` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S18-3` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-diagnostics` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：缺（無鍵盤斷言）；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-COMPLIANCE, UX5-UAT |
| `S19.1` | 人員資格與職務有效性 | `/admin/access` | `people.mjs::people` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S19-1` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-people` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(1)，缺完整 Tab／焦點恢復／雙捲動；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PEOPLE, UX5-UAT |
| `S19.2` | 訓練指派、完成證明與缺口 | `/admin/access` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PEOPLE, UX5-UAT |
| `S19.3` | 利益衝突與個人交易受限審查 | `/admin/access` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PEOPLE, UX5-UAT |
| `S20.1` | 年度稽核計畫與抽樣 | `/audit/evidence` | `audit.mjs::audit` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S20-1` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-audit` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `S20.2` | 查核底稿與證據索引 | `/audit/evidence` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `S20.3` | 缺失改善、獨立複查與報告 | `/audit/evidence` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-AUDIT, UX5-AUDIT-DEV-22, UX5-UAT |
| `S21.1` | 存取申請、權限定期複核與離職 | `/admin/access` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-PEOPLE, UX5-UAT |
| `S21.2` | 系統營運：整合事故、供應商與備援 | `/operations/jobs` | `recovery.mjs::recovery` | `f4e9c65b`/`f4e9c65b` `ci-52059164556-1-chrome-refund` chrome PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-msedge-refund` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-recovery` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(3)，缺完整 Tab／焦點恢復／雙捲動；狀態：3/11 局部、8/11 未驗；瀏覽器：已有同版 Chrome＋hosted Edge（局部）；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-OPS, UX5-UAT |
| `S21.3` | 資安事件與個資權利受理 | `/operations/jobs` | 無 | 無（NOT_RUN） | 無註冊瀏覽器探測（1280/1440/1600 均未測）；鍵盤：缺（無鍵盤斷言）；狀態：0/11 局部、11/11 未驗；瀏覽器：缺 Chrome 與 hosted Edge；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-OPS, UX5-UAT |
| `S21.4` | 經營分析與可追溯成效 | `/crm/funnel` | `analytics.mjs::analytics` | `4a331bb4`/`4a331bb4` `edge-51761435621-1-S21-4` msedge PASS (exec=1,skip=0)<br>`f4e9c65b`/`f4e9c65b` `ci-52059164556-1-analytics` chrome PASS (exec=1,skip=0) | 寬度：局部 3 寬，缺全狀態／全互動；鍵盤：僅局部(1)，缺完整 Tab／焦點恢復／雙捲動；狀態：1/11 局部、10/11 未驗；瀏覽器：Chrome 與 hosted Edge 分屬不同 SHA，缺同版成對；實機 Edge：未驗（沿用 `tests/e2e/ux4_uat/windows/run_windows.py`／UX4-UAT） | UX5-KPI, UX5-UAT |

### 6. 負向安全與副作用計數核對（按操作、版本、輪次、原件逐項列明）

以下僅採官方 `receipt.py` 在對應 `tool_sha` 實測核對之原件與計數；**缺正式入口、缺副作用計數或未在該輪執行之項目逐類維持「未核實」**。不得將 `PROBE_ASSERTION_SPECS` 靜態定義套用到不同版本或未執行之觀測，亦不得由單一模組狀態碼推定其他模組或四類副作用已覆蓋。

#### 6.1 四類必要副作用 × 四類負向控制覆蓋矩陣

| 副作用類別 | 結果未知 | 重送／重播冪等 | 版本衝突（`If-Match`／412） | 權限不足（403／404） |
| --- | --- | --- | --- | --- |
| **簽署（signing）** | **未核實**（`S07.1` 僅載入 `GET 200` 並停用未驗證憑證之簽署按鈕；無簽署送出／未知查原原件） | **未核實**（無簽署重送原件） | **未核實**（無簽署 412 原件） | **未核實**（`S07.1` 無 403/404 拒絕原件） |
| **出款／退款（payout）** | **局部合成已核（僅限退款）**：`S16.2`／`S21.2`（`f4e9c65b`）`submit_calls 1 -> 1`、`calls.M14_query == 0`；付款／正常收款仍**未核實** | **局部合成已核（僅限退款回調與追調）**：`UX5-UC-16-C-N01`／`E01`／`E2E-05`（`f4e9c65b`）`settlement.json` 首次 `journals +1, outbox +1`，重播 `duplicate` 新增 `0`；正常付款重送仍**未核實** | **僅退款退回補正 API**：`validate_return`（`f4e9c65b` `chrome-refund`／`msedge-refund`）驗 `request_changes` 過期版本 `412`（不變動已結算分錄）；**無法證明簽署／出款／交付／開通四類均未重複** | **局部合成已核（僅限退款查詢）**：`S16.2`（`403`／跨租戶 `404`）、`validate_return`（Maker `403`）、`validate_settlement`（`missing == 404`）；其他出款入口仍**未核實** |
| **交付（delivery）** | **未核實**（`S08.1` 僅有 `GET` 中斷載入失敗與重載恢復，無交付送出未知原件） | **未核實**（無交付重送原件） | **未核實**（無交付 412 原件） | **局部唯讀**：`S08.1` 僅驗 `sales` `GET 403`（無 `404`、無寫入副作用計數） |
| **開通／權益（activation）** | **未核實**（`S04.*` 無註冊探測，LegendFlow 未接線） | **未核實**（無開通重送原件） | **未核實**（無開通 412 原件） | **未核實**（無開通授權／跨租戶原件） |

#### 6.2 實測 HTTP 狀態碼、副作用計數與原件對照表（區分 `f4e9c65b` 與 `4a331bb4`）

| Case／操作 | Product／Tool SHA | Run ID（Channel） | Profile | 實測 HTTP 狀態碼 | 實測計數與斷言範圍 | 原始證據檔 | 未核實邊界 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `S00.1`（正例） | `f4e9c65b`／`f4e9c65b` | `ci-52059164556-1-positive`（chrome） | `standard_partial_probe` | 無（`workbench_evidence` 未驗 HTTP 狀態） | `write_requests==0`，3 寬 `ids`/`outbox`/`relayed_events` 前後一致，12 筆 `support:<uuid>` | `browser.json`, `effects-{1280,1440,1600}.json`, `work-{1280,1440,1600}.png` | 異動、403/404/412、鍵盤、11 狀態 |
| `S00.1`（負例） | `f4e9c65b`／`f4e9c65b` | `ci-52059164556-1-negative`（chrome, neg=Y） | `negative_completed_count` | 無 | trace 僅到達 1280px，預期 13 實得 12（`completed-count` `FAIL`），`write_requests==0` | `browser.json`, `effects-1280.json`, `work-1280.png` | 1440/1600 未執行；不計入局部 PASS |
| `S00.2` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-chrome-diagnostics`（chrome）；`edge-51761435621-1-S00-2`（msedge） | `standard_partial_probe` | `200`, `403`（無 `404`／`412`） | `read_requests==8`, `write_requests==0`, `external_requests==0`，`M01 unchanged==True` | `profile.json`, `profile-world.json` | 404/412、更正寫入、鍵盤 |
| `S02.1` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-catalog`（chrome）；`edge-51761435621-1-S02-1`（msedge） | `standard_partial_probe` | `200`, `403`（無 `404`／`412`） | `write_requests==0`, `external_requests==0`，2 筆拒絕稽核 | `catalog.json`, `catalog-world.json` | 404/412、上架審查寫入 |
| `S03.1`（`matching_evidence`） | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-matching`（chrome）；`edge-51761435621-1-S03-1`（msedge） | `standard_partial_probe` | **`200`, `403`（無 `412`、無 `404`）** | `evaluate POST 200`（配合正確 `If-Match`），每寬 `write_requests==1`, `external_requests==0`, 1 稽核＋1 outbox，`handoffs==0` | `matching.json`, `matching-world.json` | **未測過期 `If-Match` 412 衝突**、未測 404、未測鍵盤 |
| `S07.1` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-chrome-diagnostics`（chrome）；`edge-51761435621-1-S07-1`（msedge） | `standard_partial_probe` | `200`（無 `403`／`404`／`412`） | `write_requests==0`, `external_requests==0`，3 筆讀取稽核，簽署請求 `0` | `research.json`, `research-world.json` | 簽署送出、未知查原、自動發布、403/404/412 |
| `S08.1` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-delivery`（chrome）；`edge-51761435621-1-S08-1`（msedge） | `standard_partial_probe` | `200`, `403`（無 `404`／`412`） | `write_requests==0`, `external_requests==0`，`GET` 中斷後重載恢復 | `delivery.json`, `delivery-world.json` | 交付重送/未知、404/412 |
| `S09.1` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-member`（chrome）；`edge-51761435621-1-S09-1`（msedge） | `standard_partial_probe` | `200`, **`404`（同租戶他戶；無 `403`／`412`）** | `write_requests==0`, `external_requests==0`，`member-a` 回空清單與 `404` | `member.json`, `member-world.json` | 403/412、授權變更寫入 |
| `S14.2`（`4a331bb4` 唯讀） | `4a331bb4`／`4a331bb4` | `edge-51761435621-1-S14-2`（msedge） | `read_only_3width_only` | `200`, `403`（**無 `201`／`412`／`404`**） | `write_requests==0`, `external_requests==0`，僅 3 寬唯讀（**無 `service_flow`**） | `service.json`, `service-world.json`（17 檔） | **無重播與 412 測試**；與 `f4e9c65b` 不同版不可合併 |
| `S14.2`（`f4e9c65b` 含流程） | `f4e9c65b`／`f4e9c65b` | `ci-52059164556-1-service`（chrome） | `read_only_3width_plus_service_flow_1440` | `200`, `201`, `403`, **`412`**（無 `404`） | 唯讀 3 寬 `write_requests==0`；1440px `service_flow`（pre-`423b9079`，無 `SERVICE_PATHS`/時區收緊）含 26 截圖／13 寫入／4 故障注入、`update_annual_review` 重播、`save_case_progress` 過期 `412`、`external_requests==0` | `service.json`, `service-world.json`, `service-*-1440.png`（43 檔） | 僅 1440px 且限客服案件進度；**不證明簽署／出款／交付／開通不重複**；同版無 Edge |
| `S15.1` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-chrome-diagnostics`（chrome）；`edge-51761435621-1-S15-1`（msedge） | `standard_partial_probe` | `200`, `403`, **`404`（跨租戶）** | `write_requests==0`, `external_requests==0`，每寬 6 筆讀取稽核 | `reconciliation.json`, `reconciliation-world.json` | 412、寫入對帳與拒付 |
| `S15.2` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-chrome-diagnostics`（chrome）；`edge-51761435621-1-S15-2`（msedge） | `standard_partial_probe` | `200`, `403`, **`404`（跨租戶）** | `write_requests==0`, `external_requests==0`，每寬 3 筆讀取稽核 | `revenue.json`, `revenue-world.json` | 412、過帳/關帳/更正寫入 |
| `S16.2`（`refund_evidence`） | `f4e9c65b`／`f4e9c65b` | `ci-52059164556-1-refund`（chrome）；`ci-52059164556-1-chrome-refund`（chrome）；`ci-52059164556-1-msedge-refund`（msedge） | `standard_partial_probe` | `200`, `403`, **`404`（跨租戶）** | `submit_calls 1 -> 1`, `write_requests==0`, `external_requests==0`, 9 筆讀取稽核 | `refund.json`, `refund-world.json` | 僅退款唯讀查詢，不含簽署／交付／開通 |
| `S17.3` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-chrome-diagnostics`（chrome）；`edge-51761435621-1-S17-3`（msedge） | `standard_partial_probe` | `200`, `403`（無 `404`／`412`） | `write_requests==0`, `external_requests==0`, `submissions==0`, `lookups==0` | `aml.json`, `aml-world.json` | 404/412、匯出隔離、申報送出 |
| `S18.3` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-chrome-diagnostics`（chrome）；`edge-51761435621-1-S18-3`（msedge） | `standard_partial_probe` | `200`, `403`（無 `404`／`412`） | `read_requests==4`, `write_requests==0`, `external_requests==0` | `compliance.json`, `compliance-world.json` | 404/412、核准改版寫入 |
| `S19.1` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-people`（chrome）；`edge-51761435621-1-S19-1`（msedge） | `standard_partial_probe` | `200`, `403`（無 `404`／`412`） | `write_requests==0`, `external_requests==0`, `people_commands==6` 不變 | `people.json`, `people-world.json` | 404/412、離職撤權即時生效 |
| `S20.1` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-audit`（chrome）；`edge-51761435621-1-S20-1`（msedge） | `standard_partial_probe` | `200`, `201`, `409`（無 `403`／`404`／`412`） | 3 寬各 1 計畫（v1→v6），每計畫 5 筆母體證明，`409 AUDIT_POPULATION_INSUFFICIENT` | `audit.json`, `audit-world.json` | 403/404/412、缺失關閉與報告 |
| `S21.2`（`recovery_evidence`） | `f4e9c65b`／`f4e9c65b` | `ci-52059164556-1-recovery`（chrome）；`ci-52059164556-1-chrome-refund`（chrome）；`ci-52059164556-1-msedge-refund`（msedge） | `standard_partial_probe` | `200`, `403`（無 `404`／`412`） | `write_requests==0`, `external_requests==0`, `calls.M14_query==0`（其餘四種 call 亦 `0`） | `effects-recovery.json`, `effects-recovery-world.json` | 404/412、多程序重啟恢復 |
| `S21.4` | `f4e9c65b`／`f4e9c65b`；`4a331bb4`／`4a331bb4` | `ci-52059164556-1-analytics`（chrome）；`edge-51761435621-1-S21-4`（msedge） | `standard_partial_probe` | `200`, `403`（無 `404`／`412`） | `write_requests==0`, `external_requests==0`, `outbox`/`relayed_events` 不變 | `analytics.json` | 404/412、成熟 cohort 指標 |
| `UX5-UC-16-C-N01`／`E01`／`E2E-05`（`validate_settlement`＋`validate_return`） | `f4e9c65b`／`f4e9c65b` | `ci-52059164556-1-chrome-refund`（chrome）；`ci-52059164556-1-msedge-refund`（msedge） | `standard_partial_probe` | `200`, `403`, **`404`**（`missing==404`）, **`412`**（僅 `validate_return` 退款退回） | `submit_calls==1`；首次回調 `journals +1, outbox +1`，重播 `duplicate` 新增 `0`；獎金追調重播回同 ID；`validate_return` Maker `403`／stale `412`／Checker `200`（不改原結算） | `settlement.json`, `refund.json`, `refund-world.json`, `effects-recovery.json`, `effects-recovery-world.json` | **不證明簽署／交付／開通不重複**；不含終止停權軸、預收/稅額/拒付與 UI 審批 |

### 7. 平行分工與母卡保留邊界

- **`UX5-LEDGER`**：財務產品與共享整合測資修正（`S15.*`、`UC-15-*`）。
- **`UX5-AUDIT-DEV-22`**：UC-20 固定產品版（`230d4d6cb833e9ed94761f77fda6626f56f34b09`）雙瀏覽器十二列收證（`S20.*`、`UC-20-*`；`#647` 已併入 `origin/dev` `4723f80c`，使用獨立 `tools/ux5-audit-browser/` schema，獨立 run `52069524837-1` 兩件各 12 列維持該卡分工，不覆蓋或升格至 `tests/e2e/ux5_uat/receipt.py`）。
- **`UX5-UAT`**：保留原卡 23 項 `depends_on` 與兩項 `required_acceptance`（`operational_acceptance_sha`、`ux_v5_acceptance_report`）。
- **已排除來源**：`.artifacts/ux5-profile-dev-14-590-1227/51880396998-1/receipt.json`（非 `UX5-UAT/1` schema）；PR #650 / run `52059164556` 之 workflow 綠燈、pytest 與 Node/DOM 總數不換算為產品通過；先前 DEV-23 run `51757558363` 的 `S20.1` 關閉逾時（exit 2、`BLOCKED`）保留獨立，不與 `51761435621` 拼接。

### 8. §0.7 交付品質與交接證據表（`UX5-UAT-DEV-24`，含 Codex2 首輪退修 `8ba0d149` 逐項對照）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現（`8ba0d149`）→ 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **Codex2 Finding 1（高優先）**：`validate_index` 放行六類改造實跑結論＋同輪錯掛＋CLI 忽略 `--operational-acceptance-sha`＋離線與原件核驗未區分 | `tools/ux5-coverage-index/build_index.py::validate_index`、`_build_by_product_sha`、`_build_case_record`、`_build_gap_summary`、`_validate_obs_matches_case_probe`、`main`；`tools/ux5-coverage-index/test_index.py` | 舊版 `8ba0d149` 實測：(1a) `S00.1` neg `FAIL→PASS` ACCEPTED；(1b) 刪 neg 觀測並同步減計數／刪 location ACCEPTED；(1c) `evidence_files.browser.json` 改 64 個 0 ACCEPTED；(1d) `by_product_sha` 首桶首輪 `skipped_total=99` ACCEPTED；(1e) `with_full_11_states_3_widths_keyboard_verified=60` ACCEPTED；(1f) `S00.1 gap.responsible_tasks=['UX5-LEDGER']` ACCEPTED；CLI `--verify-index ... --operational-acceptance-sha <40個0>` exit 0。→ 修正版：(1a)(1b)(1d)(1e)(1f) 與同輪錯掛（`S00.2`/`S07.1`、`S16.2`/`S21.2`、`S16.2→N01`、`source_ref`/`label`/`verifier`）皆 `ValueError` 拒絕；(1c) `--manifest` 原件重驗 `ValueError`／CLI exit 2，離線 `--structure-only` 回 `originals_verified=false`（不輸出 `valid=true`）；CLI 缺模式旗標或傳 `--operational-acceptance-sha <40個0>` 皆 exit 2；`--index-sha256`、`--base-sha` 實際核對 | 重建 `coverage-index.json`（SHA-256 `03fed831…57abc`）exit 0；`--verify-index ... --manifest ... --index-sha256 ... --base-sha 423b9079…` exit 0（`valid=true, originals_verified=true`）；`--verify-index ... --structure-only` exit 0（`originals_verified=false`）；無模式旗標 exit 2；`--operational-acceptance-sha 0*40` exit 2；`test_codex2_six_tamper_and_cross_case_regressions_on_saved_index`、`test_cli_build_verify_render_and_option_enforcement` | 離線 `--structure-only` 未讀原件，須搭配 `--manifest`＋獨立 pin 才是完整核驗 |
| **Codex2 Finding 2**：`verification.md` 副作用證據超出原件、`PROBE_ASSERTION_SPECS` 靜態定義套給不同版本或未執行觀測 | `build_index.py::PROBE_ASSERTION_SPECS`、`_observation_profile_and_assertions`、`_build_case_record`；`project/verification.md` §6.1–§6.2 | 舊版 `8ba0d149` 將 `S03.1` 歸入 `412`、將 `validate_return`/`service_flow` 敘述成可證明四類均未重複、整組推定 `404`，且未執行探測亦帶靜態斷言。→ 修正版：`S03.1` 明確僅 `[200, 403]`（無 `412`/`404`）；`S14.2` 依 `tool_sha` 與 `evidence_files` 區分 `4a331bb4` `read_only_3width_only`（`[200, 403]`）與 `f4e9c65b` `read_only_3width_plus_service_flow_1440`（`[200, 201, 403, 412]`，pre-`423b9079`）；未執行探測 `verified_assertions=[]`、`side_effect_verification.status="unverified"`；§6.1 逐格列出簽署／出款／交付／開通四類，缺口逐類維持未核實 | `test_finding2_version_scoped_assertions_and_side_effects`；`project/verification.md` §6.1–§6.2 | 簽署／交付／開通與正常付款的負向副作用計數原件仍缺，維持未核實 |
| **Codex2 Finding 3**：缺逐鏈（`E2E-01`–`07` 節點＋`E2E-05` 雙軸）、逐畫面缺件與 `S14.2` 跨版雙瀏覽器誤判；Markdown 合併 `UC-16-C` 與例外範圍 | `build_index.py::JOURNEY_SPECS`、`_build_journey_detail`、`_build_screen_gap_detail`、`_format_obs_cell`、`_format_screen_gap_cell`、`render_markdown_tables` | 舊版 `8ba0d149`：`E2E-01` `journey_detail` 僅 `['name', 'e2e_spec_ref', 'plan_ref', 'owner_task_ids']`；`S14.2` `gap_reasons` 遺漏瀏覽器缺件；Markdown `UC-16-C` 合併成 `PASS[chrome,chrome,msedge,msedge]` 且例外折疊範圍。→ 修正版：7 條 E2E 皆具具體節點與例外恢復缺件（`E2E-05` 明確含 `axis_1_termination_entitlement` 與 `axis_2_refund_payout_reconciliation` 雙軸）；60 畫面皆含 `screen_gap_detail`（寬度／鍵盤／11 狀態／hosted vs 實體 Edge `tests/e2e/ux4_uat/windows/run_windows.py` 入口）；`S14.2` 明確標 `split_sha_chrome_and_hosted_edge_only=true` 及 `service_flow_1440px_only_missing_1280_1600_and_same_sha_edge`；Markdown §3.1 逐節點、§4 逐案例 288 列皆含 `run_id` 與缺件，無手寫註腳 | `test_finding3_e2e_nodes_screen_gaps_and_unmerged_markdown`；`build_index.py --render-markdown ... --manifest ...`（466 行，exit 0） | 14 個畫面 Chrome／hosted Edge 分屬不同 SHA；實體 Windows Edge 尚未經 `UX4-UAT` 入口取證 |
| **Codex2 Finding 4**：`BLOCKED` 零實跑與 `FAIL`／`negative` 被誤計為 `with_verified_partial_observation` 及 `partial_probe_only_not_full_acceptance` | `build_index.py::_classify_observation`、`_build_case_record`、`_build_gap_summary`；`test_index.py` | 舊版 `8ba0d149` 對 `UX5-UC-01-A-N01` `BLOCKED`（`executed=0`）輸出 `cases_with_partial_observation=1`、`by_task['UX5-PROFILE']['with_verified_partial_observation']=1` 且 `gap_reasons` 含 `partial_probe_only_not_full_acceptance`。→ 修正版：`BLOCKED`（`partial_only=false`）、`FAIL`、`negative_fail` 皆不增加 `with_verified_partial_observation`、不標 `partial_probe_only_not_full_acceptance`；保留 `blocked_reasons`／`fail_reasons`／`negative_fail_reasons` 與分列計數 | `test_official_blocked_receipt_on_unmapped_case`、`test_fail_and_negative_obs_separated_from_verified_partial` | 目前 29 筆實跑收據含 1 筆 `negative_expected_fail`（`S00.1`），`BLOCKED` 與非負 `FAIL` 計數為 0（已由真實 `receipt.py` 測試覆蓋） |
| 逐項輸出 89 正常、199 例外、60 畫面、7 E2E（共 355 列） | `build_index.py::load_ledger` 沿用 `receipt.py::ledger` | 355 列（89/199/60/7）完整輸出，含案例級 `formal_entry`／`executed_count`／`skipped_count`／`observation_counts`／`observed_*_shas`／`evidence_locations` 與符合 `RUN_ID_RE` 之 `reproducible_command` | `build_index.py --verify-index ... --manifest ...` exit 0；`scripts/validate_docs.py` | 335 列尚無官方註冊探測，維持 `NOT_RUN` |
| 完整 SHA、工具版本、入口、斷言、原件與實跑／略過數 | `build_index.py::verify_and_import_receipt`、`coverage-index.json` | 29 筆真實 CI 收據（`f4e9c65b` 15 筆 + `4a331bb4` 14 筆）重新下載（29/29 SHA-256 相符）並於各自 `tool_sha` 暫存 checkout 實跑 `receipt.py` 驗證通過 | `build_index.py --manifest ... --base-sha 423b9079a68d6175e3a73fc34d47acb5d93732ae --output project/ux-v5-evidence/UX5-UAT/coverage-index.json` exit 0 | 皆為合成資料局部探測，不含真供應商與 DB 持久層 |
| 不同版本與輪次分離、保留母卡相依與正式驗收 | `build_index.py::evaluate_same_version_acceptance`、`by_product_sha`、`load_parent_dependencies` | `f4e9c65b` 與 `4a331bb4` 分列，`same_run_complete=false`、`can_stitch_runs_for_acceptance=false`；23 項 `depends_on` 保留，`operational_acceptance_sha=null`、`ux_v5_acceptance_report=null` | `coverage-index.json` 與本節 §1、§7 | 同版同輪 355 列完整驗收須等母卡前置全部收斂；不代行母卡驗收 |
| 全套工具單元與負向回歸測試 | `tools/ux5-coverage-index/test_index.py` | 45 → 49 tests（涵蓋六例竄改、同輪錯掛、CLI 旗標、Finding 2/3/4 回歸） | `.venv/bin/python -m pytest -p no:cacheprovider -q tools/ux5-coverage-index/test_index.py --tb=short`（49 passed, 0 failed, 0 skipped, 33.34s, exit 0） | 完整 CI 與 Codex2 獨審待候選提交 |
| 同版必要 CI 與 Codex2 獨立審查 | 首兩輪：`antigravity2/ux5-uat-dev-24`／PR #662；本輪：`claude/ux5-uat-dev-24` | 待提交新候選並交接 | 待 GitHub Actions 與 Codex2 獨審紀錄 | 尚未合併 |

上表為首輪退修（`8ba0d149` → `d1f5b917`）的紀錄，其中索引摘要 `03fed831…57abc` 與 49 項測試屬 `d1f5b917`；現行數值見 §8.1。

#### 8.1 Codex2 第二輪退修（`d1f5b917`）逐項對照

舊版與新版都以同一批由正式 `receipt.report` 產生的合成收據執行 `build_index` 及 `validate_index(receipt_entries=...)`。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現（`d1f5b917`）→ 修正版結果 | 測試與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **1（高優先）**：所有負例 `FAIL` 都被當成預期的 `completed-count`，並登錄零寫入 | 正式規則：`receipt.py::workbench_evidence` 只在 `completed-count` 時核對筆數與前後計數。修改：`build_index.py::_classify_observation`、`_observation_profile_and_assertions`、`_build_case_record` | `workbench-interaction` 且 `checks=[]`：舊版 `valid=true`，記 `negative_expected_fail`、1 項斷言、3 項副作用計數、1280px。→ 新版記 `negative_unexpected_fail`，斷言 0、副作用 0、寬度 0，另列計數與 `negative_unexpected_fail_reasons`。已到 1280px 才中斷：新版只列 1280px，仍無斷言與副作用。正常 `completed-count`：兩版都保留 1 項斷言與 3 項計數，斷言中的寬度改由 trace 取得 | `test_interaction_failure_claims_only_what_the_trace_reached`（正負例 × 到達 0／1／2／3 寬）、`test_completed_count_negative_keeps_its_verified_count_and_effects` | 目前 29 件原件沒有非預期負例失敗，僅由合成收據覆蓋 |
| **1 的同類問題**：沒有任何副作用計數的 `FAIL` 仍標 `partial_probe_observed` | `_build_case_record` 的 `side_effect_verification` | 舊版狀態為 `partial_probe_observed`；新版在無計數證據時為 `unverified`，仍保留該輪紀錄 | 同上 | 同上 |
| **2**：一般 `FAIL` 固定列出三個寬度 | 正式 trace 的 `checks`；修改：`_width_results`、`_captured_widths`、`_build_screen_gap_detail` | 未開始（`checks=[]`）：舊版列 1280／1440／1600，新版不列。第一寬後中斷：舊版列三寬，新版只列 1280。三寬成功：兩版都列三寬。新版每筆觀測另存 `width_results`；只有 trace 到達且有該寬度畫面原件才列入，其餘寫入 `missing_width_notes` | `test_interaction_failure_claims_only_what_the_trace_reached`、`test_three_width_pass_lists_all_widths`、`test_width_results_follow_each_official_failure_format` | 某寬逾時會使正式校驗器停止核對其他寬度，那些寬度標 `UNVERIFIED`，不沿用 trace 自報的 `PASS`。`S00.1` 的 trace 不記逐寬結果，中斷時同樣標 `UNVERIFIED` |
| **3**：正式 `BLOCKED` 收據遭 `validate_index` 誤拒 | `receipt.py::report`（`problem`）與 `browser_evidence`（`S15.2` 中斷）；修改：`_validate_blocked_probe`、`_validate_width_results`、`validate_index` | 負例 `missing browser`：舊版拒絕（`must be FAIL, got 'BLOCKED'`），新版接受。`S15.2` 於 1280px 逾時：舊版拒絕（`cannot claim evidence_files`），新版接受並保留 `revenue.json`、`revenue-world.json`、`revenue-failure-1280.png` 與原因。兩者 `executed=0`，不計成功、寬度或副作用。負例 `PASS`、多出或缺少的原件、與執行問題不符的原因仍遭拒絕 | `test_blocked_registered_probe_builds_verifies_and_renders`、`test_interrupted_revenue_keeps_evidence_without_credit`，皆走 CLI 的 build、verify、render | `S15.2` 中斷僅由合成收據覆蓋 |
| **3 的同類問題**：只選退款案例、未選兩個畫面時的正式 `BLOCKED` 也遭誤拒 | `receipt.py::refund_chain`；修改：`_validate_obs_matches_case_probe` | 單選 `E2E-05`：舊版拒絕（`refund chain test_id mismatch`），新版接受為 `unmapped`、`executed=0` | `test_blocked_refund_case_with_and_without_its_screens` | 正式 CLI 會自動補齊兩個畫面，此情況只出現在直接匯入的收據 |
| 真實 `BLOCKED` 原件 | DEV-23 run `51757558363` 的 `S20.1`，收據摘要 `d3db5dda…4a420`，與 console 相符 | 在暫存目錄單獨執行 build、verify、render 皆 exit 0：`BLOCKED`、`executed=0`、原因 `fixture shutdown failed` | 結果未寫入 `coverage-index.json`；該來源仍列於 §2 排除清單 | 不與 `51761435621` 拼接 |
| 以 29 件真實原件重建索引 | `coverage-index.json`（SHA-256 `71adf8f9…48824`） | 各案例結果、計數與摘要未變；差異只有新增欄位、負例 profile 名稱、兩則未到達寬度的說明與產生時間。§1–§5 重新產生後逐字相同 | `--manifest ... --base-sha 423b9079…` 的 build、verify、render 皆 exit 0；`--structure-only` exit 0（`originals_verified=false`） | 全數仍為 `PARTIAL`／`NOT_RUN` |
| 工具測試 | `tools/ux5-coverage-index/test_index.py` | 49 → 65 項 | `python3 -m pytest -p no:cacheprovider -q tools/ux5-coverage-index/test_index.py`：65 passed，0 failed，0 skipped，exit 0 | 同版 CI 與獨立審查結果以候選紀錄為準 |

#### 8.2 Codex2 第三輪退修（`38b86c17`，PR #666）逐項對照

第二輪的三項原觸發條件已由 Codex2 確認修復，本輪只處理新增的一項。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現（`38b86c17`）→ 修正版結果 | 測試與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| `S15.2` 中斷的 trace 含略過標記時未遭拒絕 | 正式規則：`receipt.py::browser_evidence` 拒絕頂層或任一 `checks` 項目含 `skip`／`skipped`，但中斷分支先回 `BLOCKED`，未走到該檢查，`report` 又固定寫 `skipped=0`。修改：`build_index.py::_reject_skip_marker`，由 `_import_width_results` 在 trace 摘要核對相符後呼叫；`receipt.py` 未改 | 標記位置（頂層、中斷的 1280px、同輪的 1440px）× 兩個鍵共 6 例：舊版 build 均 exit 0；新版 build、verify、render 均 exit 2，訊息為 `S15.2: skip marker in revenue.json`，且不寫出索引。與正式規則相同，只要有該鍵就拒絕，值為 `false` 亦然 | `test_interrupted_revenue_with_skip_marker_is_rejected`，走 CLI 三種模式；修正前 6 failed，修正後 6 passed | 標記案例僅由合成收據覆蓋，未跑瀏覽器。`--structure-only` 不讀原件，無法發現此標記 |
| 合法 `BLOCKED` 仍可匯入 | 同上 | 無標記的 `S15.2` 中斷、負例 `missing browser` 皆維持 build、verify、render exit 0 | `test_interrupted_revenue_keeps_evidence_without_credit`、`test_blocked_registered_probe_builds_verifies_and_renders` | 同上 |
| 29 件真實原件 | `coverage-index.json`（SHA-256 `71adf8f9…48824`，本輪未改） | 新版 build、verify、render 皆 exit 0；重建結果與現有索引只差產生時間，故保留原檔 | `--manifest manifest-29.json --base-sha 423b9079…`，verify 另帶 `--index-sha256`；355 列、29 輪、2 版、`acceptance=false` | 全數仍為 `PARTIAL`／`NOT_RUN` |
| 工具測試 | `tools/ux5-coverage-index/test_index.py` | 65 → 71 項 | `python3 -m pytest -p no:cacheprovider -q tools/ux5-coverage-index/test_index.py`：71 passed，0 failed，0 skipped，exit 0 | 同版 CI 與獨立審查結果以候選紀錄為準 |
