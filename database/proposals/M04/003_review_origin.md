# M04 複核來源資料庫提案說明（`003_review_origin`）

## 1. 基準、來源與範圍

- **基準（base）**：`origin/dev` `11b71a98245df5eada29bdf0d4fb805ab79a22a2`
- **工作分支**：`antigravity2/ux5-m04-review-origin-proposal-20261227`
- **Task ID**：`UX5-M04-REVIEW-ORIGIN-PROPOSAL-20261227`
- **審查者**：`Codex2`
- **參考原案**：`.artifacts/ux5-verification-1227-08/refund/README.md` 與 `m04-proposal.patch`（原 blob `85c0aab36bd6b66d30592b4bfac2607306924d26`）
- **相關交付線（本卡未套用、未修改、未推定完成）**：
  - `#636`（`UX5-AML-REFUND-PAYMENT-ELIGIBILITY-20261227`，PR head `77b13f284ddddefc37471f939a3c2b35f1663595`）
  - `UX5-REFUND`（M14 退款核准／執行線）
- **本卡寫入範圍（6 檔）**：
  - [`003_review_origin.sql`](003_review_origin.sql)
  - [`003_review_origin_test.sql`](003_review_origin_test.sql)
  - [`003_review_origin.md`](003_review_origin.md)
  - [`tools/m04-review-origin-pg16/run.py`](../../../tools/m04-review-origin-pg16/run.py)
  - [`tools/m04-review-origin-pg16/test_runner.py`](../../../tools/m04-review-origin-pg16/test_runner.py)
  - [`.github/workflows/m04-review-origin-pg16.yml`](../../../.github/workflows/m04-review-origin-pg16.yml)
- **未變更項目**：未修改 `database/migrations/*`、`database/catalog.json`、`database/data-dictionary.md`、`database/tools/verify_database.py`、`apps/api/*`、`tests/modules/aml_cft/*` 或 `.github/workflows/ci.yml`；未套用 `m04-joint.patch`、`m04-scope.patch`、`m04-projection.patch` 或 `.artifacts/ux5-verification-1227-09/m04/639-hosted.patch`；未執行任何真實付款、正式資料庫或外部整合。

> 本檔案位於 `database/proposals/M04/`，屬於**資料契約提案**，**不是**已編號的正式 migration，**不得**代替正式交付。

## 2. 資料契約語義與 ODay 循環缺陷修正

### 2.1 三態來源語義（禁止以時間或申辦最新核定推定）

`aml.case_review_origin(tenant_id, case_id, parent_case_id)` 與 `m04-projection.patch` 保持 100% 欄位與表名相容，並嚴格區分三種狀態：

| 狀態 | 資料庫表現 | 語義 | 退款／放行解讀 |
| --- | --- | --- | --- |
| 明示根案 | 存在資料列且 `parent_case_id IS NULL` | 新建之獨立案件（例如某筆付款的原始轉介案） | 僅此案自身（或其明確複核子鏈）的核決可涵蓋該付款 |
| 明示複核子案 | 存在資料列且 `parent_case_id IS NOT NULL` | 明確承接同租戶、同申辦、同客戶之既有父案 | 沿 `parent_case_id` 向上唯一追溯原案，支援多層複核 |
| 未知歷史來源 | **無**對應資料列（含升級前既有案件） | 歷史關聯未知，**不等於**明示根案 | 不可沿用其他案件核准；無法確認時維持未核定（`pending`／`indeterminate`） |

`parent_case_id` 的外鍵刻意指向 `aml.case_file (tenant_id, id)`，而**不**指向 `aml.case_review_origin`：如此升級後針對舊案件（無 `case_review_origin` 列）建立的明確新複核，仍可合法記錄 `parent_case_id = legacy_case_id`，且不會為舊案件偽造任何歷史來源列（見測試 `RO-05`）。

### 2.2 修正 ODay 雙案循環缺陷

原提案 blob `85c0aab36b` 僅有 `CHECK (parent_case_id IS DISTINCT FROM case_id)`（擋 1 節點自指）與 `BEFORE INSERT` 同租戶／申辦／客戶檢查。ODay 在 PG 16.15 實證：同一租戶與申辦的兩個已建案件可先後寫入 `A -> B` 與 `B -> A`，兩筆皆成功。

本候選 [`003_review_origin.sql`](003_review_origin.sql) 進行以下加固：

1. **改為 `AFTER INSERT` 觸發器 `aml.check_review_origin()`**（`SET search_path = pg_catalog`，invoker rights）：
   - 保留 PostgreSQL 標準約束錯誤優先序：RLS `WITH CHECK`（`42501`）→ `CHECK` 自指（`23514`）→ `PRIMARY KEY` 重複（`23505`）→ 複合 `FOREIGN KEY` 跨租戶（`23503`）→ 業務與無環驗證（`23514`）。
   - 因 `AFTER INSERT` 可見同一多列 `INSERT` 陳述句寫入的全部新列，單句 `(A->B), (B->A)` 也會被整句擋下並回滾（見 `RO-10a`/`RO-10b`）。
2. **遞迴祖先檢查（`WITH RECURSIVE ancestry`）**：
   - 從 `NEW.parent_case_id` 向上走訪（含 `visited` 防護），若遇到 `NEW.case_id` 即拋出 `SQLSTATE '23514'`（`cyclic review origin`），完整阻斷：
     - 1 節點自指（`RO-06`）
     - 2 節點循環 `A->B, B->A`（ODay 回歸，`RO-08`）
     - 3 節點／N 節點循環 `P->Q, Q->R, R->P`（`RO-09`）
     - 單句多列循環（`RO-10a`/`RO-10b`）
     - 歷史舊案反向成環 `legacy_child->legacy` 後再插入 `legacy->legacy_child`（`RO-11`）
3. **寫入隔離層級限制與併發序列化鎖（修正 Codex2 PR #639 Finding #1）**：
   - 前版 `614b5b69` 僅加 `pg_advisory_xact_lock`，**無法**刷新 `REPEATABLE READ` 已固定的快照，也不足以阻擋混合 `SERIALIZABLE`／`READ COMMITTED` 的併發反向邊（PostgreSQL SSI 不追蹤 `READ COMMITTED` 寫入）。
   - 本版在 `aml.check_review_origin()` 進入時強制檢查 `pg_catalog.lower(pg_catalog.current_setting('transaction_isolation')) = 'read committed'`，否則立即拋出 `SQLSTATE '25000'`（`aml.case_review_origin writes require READ COMMITTED isolation`），與正式實作 `apps/api/src/modules/aml_cft/postgres_repository.py:73` 的 `SET TRANSACTION ISOLATION LEVEL READ COMMITTED` 一致。`SELECT` 讀取仍允許於任何隔離層級執行（見 `RO-27a`、`RO-27d`）。
   - 在 `READ COMMITTED` 前提下，同 `(tenant_id, application_id)` 寫入前取得 `pg_advisory_xact_lock(hashtextextended('aml.case_review_origin:' || tenant_id || ':' || application_id, 17))`；等待鎖釋放後的後續敘述必取得最新 MVCC 快照執行遞迴祖先檢查，從而避免同層級與混層級的併發成環並保留正常併發鏈。該命名空間與 M04 既有的租戶鎖（seed `4`）及 M11 的客戶鎖分離。
4. **子案須已綁定申辦**：
   - 檢查 `child.application_id IS NOT NULL`；未綁定申辦的舊案件不可寫入明示根案或子案列（`RO-15a`/`RO-15b`）。
5. **同客戶防禦性檢查**：
   - 雖然 `0005` 的 `aml.bind_application()` 已保證同 `(tenant_id, application_id)` 對應同 `customer_id`，`check_review_origin()` 仍保留 `parent_customer_id IS DISTINCT FROM child_customer_id` 檢查作為縱深防禦（`RO-13`）。
6. **補齊基線檢查、部分索引與截斷保護**：
   - 前置 `DO $$` 檢查 `aml.case_payment_referral`、`aml.audit_link` 存在且 `aml.case_review_origin` 不存在，否則拋出 `SQLSTATE '55000'`，防止誤套於未升級或已含提案／正式表的資料庫。
   - 新增部分 FK 索引 `ix_aml_case_review_origin_parent_case_id`。
   - 除 `BEFORE UPDATE OR DELETE` 觸發器 `guard_row` 外，補齊 `BEFORE TRUNCATE` 語句級觸發器 `no_truncate`（均呼叫 `core.reject_evidence_mutation()`）。
   - 最小權限：`REVOKE ALL ... FROM PUBLIC`，僅授予 `longhao_m04` 資料表 `SELECT, INSERT` 與函式 `EXECUTE`；`FORCE ROW LEVEL SECURITY` 且唯一政策 `tenant_isolation` 嚴格限定 `TO longhao_m04`。

### 2.3 歷史資料處理與回滾原則

- **不自動回填**：升級前案件維持「無 `aml.case_review_origin` 列」（未知來源），嚴禁依建立時間、`case_action` 時間戳或申辦層級最新 `aml.business_clearance` 自動推導或回填父子關聯。
- **切換前核對**：正式切換前，由授權 AML 人員逐筆盤點既有未結退款與待決複核鏈。若可依原始憑證佐證且經核准補證，須另走受控稽核程序；若無法證明來源，須對原案取得明確的新核決（`RO-05` 示範針對舊案建立明確新複核子案而不偽造舊案來源列）。
- **回滾限制**：優先 forward-fix。禁止因異常就切回僅看申辦最新核准的舊版判定邏輯，也不得以 `DROP TABLE` 抹除已產生的來源證據；若混版期間缺寫入權限或缺表，未證實之關聯複核維持攔截／未核定。

## 3. 已移除的舊草稿錯誤測試假設

原案 `.artifacts/ux5-verification-1227-08/refund/README.md` 記錄：舊版草稿測試曾錯誤假設「寫入 `aml.case_review_origin` 失敗時，所有資料表（含 `core.audit_event`）筆數完全不變」。

正式 M04 行為（`service.py` `_audit_failure`）是在原業務交易失敗回滾後，**另行記錄一筆獨立的拒絕稽核**。本候選 [`003_review_origin_test.sql`](003_review_origin_test.sql) 已移除該錯誤假設，保留正式語義（`RO-23`～`RO-26`）：

> 範圍聲明（回應 Codex2 PR #639 Finding #2）：`RO-23`～`RO-26` 在 SQL 測試檔中以手寫 `core.audit_event` 列進行交易回滾／重送模擬，且整段 Phase 3 最終執行 `ROLLBACK`，因此**僅屬 SQL 層模擬**；正式 repository `_audit_failure` 獨立交易稽核與跨程序重啟驗證仍留待 `#636` 與 `UX5-REFUND` 原卡完成。

- `aml.case_file`、`aml.case_review_origin`、`aml.case_payment_referral`、`core.outbox`、`core.idempotency_record` 筆數增量皆為 `0`（業務與冪等記錄完整回滾）。
- `core.audit_event` 筆數**恰好 `+1`**，且該筆紀錄符合 `action = 'm04.refer_third_party_payment'`、`outcome = 'denied'`、`classification = 'restricted_aml'`、`redacted_changes->>'result' = 'rejected'`。
- 恢復 `INSERT` 權限後重送同一指令僅建立一筆業務資料、保留既有拒絕稽核（合計 `audit_event +2`）；相同冪等鍵重複重送遭 `23505` 拒絕。

## 4. 提案與正式 migration 的區別及 steward 接入順序

### 4.1 區別對照

| 面向 | 本提案（`database/proposals/M04/003_review_origin.sql`） | 正式 migration（待 Data Steward 配置） |
| --- | --- | --- |
| 路徑與編號 | `database/proposals/M04/003_review_origin.sql`（提案序號，非全域序號） | `database/migrations/0011_*.sql`（見下方編號說明） |
| CI 自動執行 | 不在 `database/tools/verify_database.py` 的 `numbered_migrations()` 與 `scripts/validate_sql.py` 清單中 | 納入 `numbered_migrations()`、`validate_sql.py`、`database-runtime-and-isolation`（PG16） |
| 字典與 catalog | 未修改 `database/catalog.json`、`database/data-dictionary.md` | 須同步更新表、欄位、複合 FK、索引、RLS 政策與 `verify_database.py` catalog 稽核 SQL |
| 正式部署權限 | 僅供拋棄式 PG16 測試環境驗證契約 | 由受控 migration principal 取得互斥鎖、比對 checksum、登錄 migration history 後套用一次 |
| 交付意義 | 資料契約提案與合成 SQL 測試 | 正式 schema 基線，完成後才能進入 M04／M14 正式整合驗收 |

### 4.2 Steward 編號與接回順序

目前 `database/migrations/` 最新正式編號為 `0010_recovery_governance.sql`。建議 Data Steward 分配下一個全域序號 **`0011`**（暫擬 `0011_aml_review_origin.sql`，最終檔名與序號以 Data Steward 分配為準），並依以下順序接回：

1. **Data Steward（共用資料基線）**：
   - 將經審核的提案 SQL 升格為正式編號 migration `0011_*.sql`（移除僅限提案的註記，確認未與提案重疊套用）。
   - 更新 `database/catalog.json`、`database/data-dictionary.md`、`database/README.md`、`database/migration-operations.md`、`database/tools/verify_database.py`（加入強制 RLS、唯一政策、3 個觸發器及最小授權核對）及 `database/tests/003_aml_cft.sql`。
   - 確認 `m04-review-origin` 正式 migration 與現有 `0001`–`0010`、`001_synthetic.sql` 及 `001`–`003` 測試在 hosted PG16 一次通過且無 skip。
2. **M04 `#636`（`UX5-AML-REFUND-PAYMENT-ELIGIBILITY-20261227`）**：
   - **尚未完成**：此提案不代表 `#636` 已通過。
   - 在正式 migration 就緒後，由 `#636` 原交付線依原 `write_scopes` 接入 `m04-scope.patch` 與 `m04-projection.patch`（`postgres_repository.py`、`repository.py`、`reviews.py` 與對應測試），並調整受限投影對 `aml.case_review_origin` 的讀寫與重啟驗證。
   - 在 hosted PG16 實跑 `tests/modules/aml_cft/test_ux5_persistence_recovery.py`（含 `stop/reopen` 與雙付款複核鏈）。
3. **M14 `UX5-REFUND`（退款核准與執行）**：
   - **尚未完成**：此提案不代表 `UX5-REFUND` 已通過。
   - 接回 `#636` 正式中性判定介面，於 `approve_refund` 與 `execute_refund` 雙時點重查原付款資格、版本與效期。
   - 完成同發票雙付款 HTTP `409`/`200`、跨程序實際重啟、併發競爭與 UX5 完整驗收。
4. **龍好 Supervisor 協調**：
   - 依同版 CI 與 `Codex2` 獨立審查結果安排合併與接回原兩卡（`#636`、`UX5-REFUND`），不得以提案 PR 合併取代原兩卡正式驗收或持久化重啟驗證。

## 5. 可重現的 Hosted PG16 驗證入口（受版本控制 Runner 與專用工作流）

> 依 VM 限制，**禁止**在本機啟動 PostgreSQL／`pgserver`／`docker compose`。所有 PG16 驗證均統一透過受版本控制的 [`tools/m04-review-origin-pg16/run.py`](../../../tools/m04-review-origin-pg16/run.py) 與同庫專用 PR 工作流 [`.github/workflows/m04-review-origin-pg16.yml`](../../../.github/workflows/m04-review-origin-pg16.yml) 對**空白拋棄式 `postgres:16` 合成資料庫**執行（`contents: read`、固定 actions SHA、`persist-credentials: false`、無 secrets、不連正式或外部資料庫）。先前 §5 的重複內嵌 SQL／Python 執行流程已移除，改為單一正式入口。

### 5.1 執行與驗收指令

```bash
set -euo pipefail
: "${LONGHAO_TEST_DATABASE_URL:?must point to an EMPTY disposable PostgreSQL 16 database}"
CANDIDATE_SHA="$(git rev-parse HEAD)"
RUN_ID="${GITHUB_RUN_ID:-manual-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_ATTEMPT="${GITHUB_RUN_ATTEMPT:-1}"
EVIDENCE_DIR="${RUNNER_TEMP:-/tmp}/m04-review-origin-pg16"

# 1. 離線回歸：錯版、提案指紋竄改、PG 主版本錯誤、缺階段、混輪、缺少 PERFORM 斷言、
#    缺少 advisory lock 等待證據、缺 log 與失敗退出碼傳遞（不啟用資料庫）
python -B -m unittest -v tools/m04-review-origin-pg16/test_runner.py

# 2. 對空白拋棄式 PG16 執行 8 階段正式驗證（失敗仍保存 commands.log 與 receipt.json 並回傳非零退出碼）
python -B tools/m04-review-origin-pg16/run.py run \
  --dsn-env LONGHAO_TEST_DATABASE_URL \
  --expected-sha "$CANDIDATE_SHA" \
  --run-id "$RUN_ID" \
  --attempt "$RUN_ATTEMPT" \
  --out-dir "$EVIDENCE_DIR"

# 3. 嚴格核驗收據與日誌完整性（拒收錯版、缺階段、混輪、指紋不符及日誌竄改）
python -B tools/m04-review-origin-pg16/run.py verify \
  --evidence-dir "$EVIDENCE_DIR" \
  --expected-sha "$CANDIDATE_SHA" \
  --run-id "$RUN_ID" \
  --attempt "$RUN_ATTEMPT"
```

### 5.2 Runner 8 階段與收據綁定項目

| 順序 | 階段名稱 | 驗證內容 |
| ---: | --- | --- |
| 1 | `preflight` | 核對 40 碼 `expected_sha` 與實際 checkout SHA 一致、scoped working tree 乾淨、計算 3 份提案檔 SHA-256、驗證目標為空白拋棄式 PostgreSQL 16（`160000 <= server_version_num < 170000`） |
| 2 | `migrations_and_seed` | 依序以獨立新連線（`autocommit=True`、`prepare=False`）執行 `0001`–`0010` 全部正式遷移及 `database/seeds/001_synthetic.sql`，核對每檔結束後連線為 `IDLE` |
| 3 | `baseline_before_proposal` | 執行提案前既有 `001_invariants.sql`、`002_rls_roles.sql`、`003_aml_cft.sql`，分別核對 `52`、`12`、`10` 筆 `ASSERT-PASS` |
| 4 | `apply_proposal` | 套用 `database/proposals/M04/003_review_origin.sql` |
| 5 | `baseline_after_proposal` | 重新執行既有 `001`–`003` 測試，分別核對 `52`、`12`、`10` 筆 `ASSERT-PASS` |
| 6 | `proposal_contract_tests` | 執行 `database/proposals/M04/003_review_origin_test.sql`，嚴格核對全部 **53 個互異 `RO-*` ID**（49 個 `SELECT` + 4 個 `PERFORM`：`RO-23`～`RO-26`；並明標 `ro23_26_scope = "sql_simulation_only"`） |
| 7 | `fresh_connection_lineage_and_isolation` | 開啟全新 `READ COMMITTED` 連線並 `SET LOCAL ROLE longhao_m04`，核對兩筆付款各自 referral、精確 6 條邊集合、`case_a3`（深度 `3`→`case_a`）與 `case_b1`（深度 `1`→`case_b`）根案、舊案無來源列、`T2` 及空租戶皆回傳 `0` 列 |
| 8 | `concurrency_races_c1_c4` | 使用連線層 `isolation_level` 設定並以 `SHOW transaction_isolation` 驗證，於獨立 `app_ro_conc` 實跑 `C1`（雙 `REPEATABLE READ` 拒絕 `25000`）、`C2`（`READ COMMITTED` 反向邊，經獨立觀測連線確認 `pg_locks` + `pg_blocking_pids` 等待 advisory lock 後拋出 `23514`）、`C3`（`READ COMMITTED` 正常鏈，經 advisory lock 等待後保留 3 節點鏈）、`C4`（`READ COMMITTED` vs `SERIALIZABLE` 拒絕 `25000`） |

收據 `receipt.json` 綁定 `candidate_sha`、`checkout_sha`、`scoped_dirty`、三份提案檔 SHA-256、PG16 `server_version_num` 與 `version()`、`run_id`、`run_attempt`、8 階段各自命令／退出碼／時間與 `commands.log` 的 SHA-256。任一階段失敗皆立即記錄錯誤、保存完整 `commands.log` 與失敗收據，並以真實非零退出碼結束。

## 6. 交付證據與未驗項（`AI_COLLABORATION_GUIDE.md` §0.7）

### 6.1 歷史檔案指紋與本版綁定方式

| 版本／候選 SHA | 檔案 | 行數 | `pglast` 頂層敘述數 | SHA-256 |
| --- | --- | ---: | ---: | --- |
| 前版（PR #639 首輪退修基準 `614b5b6914671b1ca00d24ac2ad37c0ce12f7798`） | `database/proposals/M04/003_review_origin.sql` | 135 | 23 | `6ee394ba0cbadd2e31fbf39db798c003c9d4e02d7bcb3d68198b6ea12b8d57be` |
| 前版（PR #639 首輪退修基準 `614b5b6914671b1ca00d24ac2ad37c0ce12f7798`） | `database/proposals/M04/003_review_origin_test.sql` | 975 | 112（46 assertions） | `2acde991fc0c2a2f27e669b0159fed2e9b777613abec85679114a01fb6a7557c` |
| 中間版（修正 Finding #1 `ebe9b5bd7c757d5d0888a6aea29de8133ad763f2`） | `database/proposals/M04/003_review_origin.sql` | 146 | 23 | `5bccb8e828fe453bae25f2f7d0144ebb270d71934344fa55eff21c7c0cd83554` |
| 中間版（修正 Finding #1 `ebe9b5bd7c757d5d0888a6aea29de8133ad763f2`） | `database/proposals/M04/003_review_origin_test.sql` | 1068 | 138（53 assertions：`RO-01`～`RO-27g`） | `724c9d1184f3b3f73f97861684ffd096da43108d3207d961d4142e07d10254a2` |
| 中間版（修正 Finding #1 `ebe9b5bd7c757d5d0888a6aea29de8133ad763f2`） | `database/proposals/M04/003_review_origin.md` | 505 | — | `f3e13d3cc3838296c10acbf494eea7a30c1c42bdce45f25a824eca4848aea547` |

本版未變更 `003_review_origin.sql` 與 `003_review_origin_test.sql`（沿用上表 `5bccb8e8...` 與 `724c9d11...`）。為避免取得收據後再編輯 Markdown 改變候選 `HEAD` SHA，**本版最終候選完整 SHA、三份提案檔（含本文件）實測 SHA-256、PG16 版本、`run_id`/`run_attempt` 與 8 階段結果**均由 `.github/workflows/m04-review-origin-pg16.yml` 在執行時寫入 artifact（`m04-review-origin-pg16-<run_id>-<attempt>` 內之 `receipt.json` 與 `commands.log`），並於交接時原件附註於 PR #639 與 `ai-status.sh handoff`。

### 6.2 驗收對應表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **Codex2 PR #639 Finding #1**：`pg_advisory_xact_lock` 無法刷新 `REPEATABLE READ` 快照，併發反向邊 `A->B` 與 `B->A` 可雙提交 | `database/proposals/M04/003_review_origin.sql`（`aml.check_review_origin()` 入口拒絕非 `READ COMMITTED` 寫入，拋出 `SQLSTATE '25000'`，對齊 `apps/api/src/modules/aml_cft/postgres_repository.py:73`）；`003_review_origin_test.sql`（Phase 1–3 `READ COMMITTED`、Phase 4 `RO-27a`～`RO-27g`）；`tools/m04-review-origin-pg16/run.py` `concurrency_races_c1_c4`（`C1`～`C4`） | `614b5b69`：靜態重現雙 `REPEATABLE READ` 可雙提交；`ebe9b5bd` 起強制拒絕非 `READ COMMITTED` 寫入並保留 `SELECT`；本版收斂為受版本控制 runner 與 `pg_locks`/`pg_blocking_pids` 等待觀測 | 本機離線 `test_runner.py` 與 `pglast` 通過；同候選 hosted PG16 `receipt.json`／`commands.log` 於推送後由 `.github/workflows/m04-review-origin-pg16.yml` 產出並附於 PR #639 | 正式 `postgres_repository.py` 整合路徑與重啟驗證留原 `#636`／`UX5-REFUND` |
| **Codex2 PR #639 Finding #2**：PG16 未實跑；`ci.yml:439` 與 `verify_database.py:311` 未執行提案；新連線需核對每筆付款父鏈；`RO-23`～`RO-26` 屬 SQL 模擬 | `tools/m04-review-origin-pg16/run.py`（8 階段正式入口＋`verify` 收據核驗）；`tools/m04-review-origin-pg16/test_runner.py`（錯版／缺階段／混輪／缺 `PERFORM` 斷言／缺 log／失敗退出碼回歸）；`.github/workflows/m04-review-origin-pg16.yml`（專用同庫拋棄式 `postgres:16` PR 工作流）；本文件 §3（明標 `RO-23`～`RO-26` 僅 SQL 模擬） | `614b5b69`：無正式 runner 且 Step 5 僅查總數；`ebe9b5bd`：備妥內嵌腳本但未在 hosted PG16 實跑；本版：單一正式 runner、專用工作流、完整收據與負向回歸，推送後直接以同候選 SHA 實跑 hosted PG16 | 本機離線測試見 §6.3；hosted PG16 run URL、artifact 與 `run.py verify` 結果於 PR #639 交接時附原件 | **不改變共用 `ci.yml` 與 `verify_database.py`**；`RO-23`～`RO-26` 維持 SQL 模擬標示，正式 `_audit_failure` 與重啟仍留原卡 |
| ODay 雙案循環缺陷（`A->B`、`B->A` 均成功）與多節點／多列／歷史反指循環 | `database/proposals/M04/003_review_origin.sql`（`AFTER INSERT` + `WITH RECURSIVE`）；`003_review_origin_test.sql`（`RO-06`～`RO-11`） | 原 blob `85c0aab36b` 僅有 1 節點 `CHECK`；現行提案補齊遞迴祖先檢查與多列可見性 | 由同候選 hosted PG16 `proposal_contract_tests`（53 項）實跑驗證 | 已納入 hosted PG16 正式入口 |
| 明示根案 vs 未知歷史、同票雙付款與多層複核、跨租戶／申辦／客戶、未綁定舊案 | `003_review_origin.sql`；`003_review_origin_test.sql`（`RO-01`～`RO-05`、`RO-12`～`RO-15`）；`run.py` `fresh_connection_lineage_and_isolation` | 沿用 `m04-projection.patch` 欄位與三態語義；新連線精確核對兩筆付款父鏈、根案與 6 條邊集合 | 由同候選 hosted PG16 `fresh_connection_lineage_and_isolation` 實跑驗證 | `#636` 投影接線另待正式卡 |
| 不可變、FORCE RLS、最小權限、SQL 層回滾／重送模擬 | `003_review_origin.sql`（`FORCE RLS`、`guard_row`、`no_truncate`、`REVOKE/GRANT`）；`003_review_origin_test.sql`（`RO-16`～`RO-26`） | 保留 `no_truncate` 與最小授權；明標 `RO-23`～`RO-26` 為手寫稽核列 SQL 模擬 | 由同候選 hosted PG16 `proposal_contract_tests`（含 4 個 `PERFORM` 斷言）實跑驗證 | 正式 repository `_audit_failure` 與重啟留原 `#636`／`UX5-REFUND` |
| 提案與正式 migration 區別、steward 編號（`0011`）與接回順序 | 本文件 §2–§5 | 文件核對不適用舊版重現 | `scripts/validate_docs.py` 與 `test_runner.py` 靜態契約核對 | `#636`、`UX5-REFUND` 均**未完成／未驗** |

### 6.3 本機離線檢查範圍（執行於推送候選前）

- `tools/m04-review-origin-pg16/test_runner.py`（`unittest` 與 `pytest`）：驗證有效收據、錯版 SHA、提案檔指紋竄改、PG15/17/18 拒絕、非空庫拒絕、混輪 `run_id`/`run_attempt`/`candidate_sha`、缺／重複／亂序／失敗階段、基線計數錯誤、缺少 4 個 `PERFORM` 斷言、新連線換鏈／洩漏、C1–C4 缺 advisory lock 等待或錯誤 SQLSTATE、缺／空／竄改／穿越 `commands.log`、真實非零失敗退出碼傳遞及靜態契約一致性（不啟用 DB）。
- YAML 解析 `.github/workflows/m04-review-origin-pg16.yml` 與 `pglast.parse_sql` 檢查提案 SQL 與 `run.py` SQL 字面值。
- `scripts/validate_docs.py`、`scripts/validate_contracts.py`、`scripts/validate_sql.py`（註：`validate_sql.py` 未掃描 `proposals/`）、`git diff --check` 與 6 檔範圍衛生掃描（工作樹另存在非本卡既有未追蹤 symlink `apps/admin/node_modules`，未更動）。
- 實際命令退出碼、hosted PG16 run ID／attempt／artifact 與 `run.py verify` 輸出均附於 PR #639 交接留言，避免事後改檔使候選 SHA 偏移。

### 6.4 明確保留於原交付線的未驗項

1. **跨程序資料庫重啟、`#636` 投影接線與正式 `_audit_failure` 獨立稽核（NOT RUN）**：屬 `#636`（`UX5-AML-REFUND-PAYMENT-ELIGIBILITY-20261227`）與 Data Steward 接入正式 `0011` migration 後的驗收範圍。
2. **`UX5-REFUND` HTTP 雙付款、出款防重複、真實通路與帳務勾稽（NOT RUN）**：屬原 `UX5-REFUND` 卡範圍。
3. **共用 CI 納入正式 migration**：本卡僅建立提案專用工作流 `.github/workflows/m04-review-origin-pg16.yml`，未修改 `.github/workflows/ci.yml` 或 `database/tools/verify_database.py`；正式升格須由 Data Steward 依 §4.2 執行。
