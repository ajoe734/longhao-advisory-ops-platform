# UX5-DECISION-DEV-5 驗證與接回紀錄

本卡是獨立開發卡，不代行 [母卡 UX5-DECISION](../../../project/ux-v5-workpackets/UX5-DECISION.md) 的外部驗收，不改母卡或其既有候選
（#130、#262、#340、#385）。只新增 PostgreSQL repository 與可信宿主裝配，沿既有 `DecisionInbox`／`create_router` 入口接線，
保留母卡 Windows 畫面、外部 provider、正式 migration 與全部既有驗收。

## 版本與變更

- 獨立工作樹 `claude2-ux5-decision-dev-5`，branch `claude2/ux5-decision-dev-5`，base `origin/dev@f4b85534a84d0760cf1936073dae018ae07939c1`
  （DEV-4 #385 之後、PROFILE-DEV-10 #396 同批）。開發期間 `git fetch origin` 後 `git merge origin/dev`，因本卡未曾提交、無任何修改與
  `origin/dev` 新進的 `d2ebc218f5b67be2ef9e2897703c52c2518316e2`（UX5-COMPLIANCE-DEV-12 #397、UX5-MATCH-DEV-12 #398、
  UX5-PRICING-DEV-9 #400）衝突，合併為單純 fast-forward；`git diff --stat` 核對 `apps/api/src/modules/decision/`、
  `tests/modules/decision/`、`database/migrations/`、`database/proposals/M05/` 均無差異。
- 首輪送審，無既有退修。Owner：Claude2；Reviewer：Claude。
- 核對 DEV-2／DEV-3／DEV-4 後的現行 [`repository.py`](../../../apps/api/src/modules/decision/repository.py)、
  [`service.py`](../../../apps/api/src/modules/decision/service.py)、[`http.py`](../../../apps/api/src/modules/decision/http.py)、
  [`synthetic.py`](../../../apps/api/src/modules/decision/synthetic.py)，確認 `source_block`／`source_history`／`conflicts` 查詢欄位
  （`queried_at`／`query_state`／`query_reason`／`authority_sha256`）均晚於
  [`database/proposals/M05/002_decision_inbox.sql`](../../../database/proposals/M05/002_decision_inbox.sql)，該檔缺這些欄位，
  因此本卡 [SQL 提案](../../../database/proposals/ux-v5/decision/persistence.sql) 直接依現行 `_case_to_json`/`_case_from_json`
  推導，不延伸那份過期 schema。
- 新增 [`postgres_repository.py`](../../../apps/api/src/modules/decision/postgres_repository.py)、
  [`composition.py`](../../../apps/api/src/modules/decision/composition.py)、本測試與
  [SQL 提案與契約](../../../database/proposals/ux-v5/decision/persistence-contract.md)。未修改
  `repository.py`、`service.py`、`http.py`、`synthetic.py`、`intake.py`、`source_authority.py`、`member_portfolio.py`，
  也未修改 `pantheon_intake/plugin.py`（正式宿主掛載的接回點，見下方「呼叫端與限制」）。
- H 為[裝配與 HTTP 測試](test_ux5_persistent_composition.py)，P 為[隔離 PostgreSQL 測試](test_ux5_postgres_recovery.py)。
  兩者在本機以 `pgserver`（`~/.local` 使用者 site-packages 已安裝 `pgserver==0.1.4`、`psycopg==3.3.9`、`pytest==9.2.0`、
  `pglast==8.9`，另搭配既有 `/tmp/v` venv 的 `fastapi`/`jsonschema` 等依賴）起停一次性 Unix socket 叢集，依序套用
  `database/migrations/0001..0004` 與本卡 SQL 提案，實際跑出下方「可重跑命令與實際結果」。本卡 write_scopes 不含
  `pantheon_intake/plugin.py`，故未透過 `discover_modules()` 的正式路徑掛載；H 直接以 `DecisionHost.router(runtime)`
  產生既有 `create_router` 的路由並掛上真實 FastAPI app／TestClient，不經任何自建的捷徑路由。

## 原始問題及驗收對照

| 觸發與驗收 | 正式路徑與原件 | 重現與修正版檢查 | 證據與限制 |
| --- | --- | --- | --- |
| 既有 DecisionInbox／create_router 入口注入 PostgreSQL repository 並實跑收件與案件操作 | `DecisionHost.inbox`／`.router` → 既有 `DecisionInbox.__init__(repository=...)`、既有 `http.create_router` | H 的 `test_mounted_host_serves_real_http_backed_by_postgres`：簽章 webhook POST `/api/v1/decision-events` → 202，GET `/api/v1/decision-cases` 列出、GET 單案 ETag `"1"`，POST `/actions` take → 200、ETag `"2"`。`DecisionHost.router` 回傳的就是未改過的 `create_router` 產物；`_validate` 只核對依賴是否可信，不複製任何命令處理。 | H 本機通過。`DecisionIntake` 本身與其內部 `source_authority`／`member_lookup` 協作者無 `is_fake` 宣告（不在本卡 `write_scopes`），composition 只能核對呼叫端傳入 `DecisionIntake` 本尊，無法結構性證明內部協作者非合成，詳見契約文件。 |
| 跨程序讀回保留案件版本及來源衝突與隔離紀錄 | `PostgresDecisionRepository._load`／`_write`，`research.decision_case.state`／`research.decision_source_quarantine.state` | P 的 `test_cross_process_read_preserves_case_version_conflict_and_quarantine`：以 `ProcessPoolExecutor(spawn)` 兩個獨立程序，第一程序收件（`version=1`），第二個獨立程序對同一 `event_id` 送出異雜湊重送，命中既有 `DECISION_HASH_CONFLICT`（409）；第三個獨立讀取與本測試行程各自新建 `PostgresDecisionRepository`，讀到 `version=2`、`conflicts` 恰 1 筆、`query_reason="DECISION_SOURCE_NOT_FOUND"`、案件狀態維持 `received`，三方完全一致。 | H 的 `test_mounted_host_serves_real_http_backed_by_postgres` 另外用「第二個獨立 repository 讀回 HTTP 寫入的狀態」驗證同一結論。未涉及真實 M02／Pantheon 權威來源，`_NullAuthority` 只回答「查無」。 |
| 案件與冪等收據及稽核和 outbox 同交易提交且故障全部回滾 | `PostgresDecisionRepository.atomic`：單一 `with psycopg.connect(...)` 交易內寫入 `research.decision_case`、`core.idempotency_record`、`core.audit_event`、`core.outbox` | P 的 `test_transaction_fault_rolls_back_case_and_audit_together`：直接在 `atomic` 回呼內插入一個與既有案件共用 `event_id` 的偽造案件與對應稽核列，觸發 `research.decision_case` 的 `UNIQUE(tenant_id,event_id)` 違反，整筆交易回滾；回滾後 `repository.snapshot()` 與回滾前的快照完全相等（`DecisionStore.__eq__`），證明偽造案件與其稽核列都沒有殘留。`test_ingest_and_act_through_real_tables` 另外驗證正常路徑下收件與操作確實各自寫入案件、收據、稽核、outbox。 | 本測試用「同鍵衝突」模擬交易故障，非模擬磁碟或網路層級故障；未模擬 PostgreSQL 伺服器崩潰重啟。 |
| 同鍵並行僅一次成功副作用且異內容拒絕及同版本競爭可重現 | `PostgresDecisionRepository.atomic` 的 `pg_advisory_xact_lock`（整戶序列化）＋既有 `service.py` 的 `DECISION_IDEMPOTENCY_CONFLICT`／`DECISION_VERSION_STALE` 判斷 | P 的三個案例，皆以 `ThreadPoolExecutor(2)` ＋ `threading.Barrier` 逼真並行：`test_concurrent_same_key_and_body_has_one_side_effect_and_replays`（同鍵同內容 → 一次 `replayed=False`、一次 `replayed=True`，案件只增版一次）；`test_concurrent_same_key_different_body_rejects_the_mismatch`（同鍵異內容 → 一次成功、一次 `DECISION_IDEMPOTENCY_CONFLICT`，版本只增一次）；`test_concurrent_same_version_different_keys_one_stale`（同版本異鍵 → 一次成功、一次 `DECISION_VERSION_STALE`，版本只增一次）。 | 兩個執行緒各自建立獨立 `PostgresDecisionRepository`／連線，序列化由資料庫 advisory lock 保證，非 Python 層鎖；未測試正式吞吐量或跨機房延遲下的鎖等待行為。 |
| 非特權資料庫角色驗證租戶隔離與撤權並在連線失敗時拒絕回落 | `PostgresDecisionRepository._connection`：`SET LOCAL ROLE longhao_m05`、RLS／權限探測，`research.decision_case`／`research.decision_source_quarantine` 的 `tenant_isolation` policy | P 的 `test_schema_force_rls_and_tenant_isolation_policy`（兩新表 `relrowsecurity`／`relforcerowsecurity` 均為真、各一條 `tenant_isolation` policy）；`test_wrong_module_role_is_rejected_before_any_query`（`longhao_m10` 成員角色連線在建構時即被拒絕）；`test_revoked_privilege_is_rejected_without_fallback`（先 `REVOKE INSERT ON research.decision_case FROM longhao_m05`，建構失敗；`GRANT` 回復後立即可用）；`test_connection_failure_raises_and_never_falls_back`／H 的 `test_bad_dsn_raises_before_any_host_or_router_exists`（不存在的 DSN 在建構時直接 `RuntimeError`，不產生任何 Inbox 或 Router）。H 的跨租戶案例另證：另一租戶的已認證 Principal 讀同一案件得 404。 | 僅驗證撤銷／恢復單一 `INSERT` 權限與錯誤角色成員兩種情境；未窮舉所有欄位層級權限組合。 |
| 同候選獨審與必要 CI 通過並分列 PostgreSQL 實跑及略過項目 | Supervisor candidate lifecycle，`handoff`／`approve` | 待候選交接後由 Reviewer（Claude）核對本文件所列實測 SHA 與結果，GitHub bus 記錄既有 `ci.yml` 的 `contracts-and-documentation`／`database-runtime-and-isolation` 兩個 job 結果。 | 本卡不代行 CI／merge／母卡外部驗收；`ci.yml` 目前不直接執行 `tests/modules/decision/`（沿用既有慣例，見下方命令章節），該套件由 owner 本機或 hosted workflow 另行執行並記錄。 |

## 呼叫端與限制

本模組目前沒有自己的 `plugin.py`／manifest 掛載點；既有開發期裝配由
[`pantheon_intake/plugin.py`](../../../apps/api/src/modules/pantheon_intake/plugin.py) 第 131-133 行
無條件呼叫 `modules.decision.synthetic.register(...)` 間接觸發（該檔本身目前也還是完全合成：固定使用
`InMemoryRepository`、`FakeWebhookSignatureVerifier`，尚未做環境分流）。**正式宿主掛載的精確接回點就是那一處呼叫**：
未來任務需在該檔依環境與受信設定二選一（可仿照 `apps/api/src/modules/customer_identity_application/plugin.py` 的
`M01Host` 模式，或 `apps/api/src/modules/recovery/` 的 governance 模式），呼叫
[`DecisionHost(...).router(runtime)`](../../../apps/api/src/modules/decision/composition.py) 取代目前無條件的合成呼叫。
`pantheon_intake/plugin.py` 不在本卡 `write_scopes`，本卡未觸碰它，也未讓 `PostgresDecisionRepository`／`DecisionHost`
透過 `discover_modules()` 自動掛載；兩者目前只由 H 測試與未來的接回任務直接建構呼叫。

composition 層能結構性核對的信任邊界：`PostgresDecisionRepository` 必須是確切型別（拒絕子類別、`InMemoryDecisionRepository`、
`SQLiteDecisionRepository`）、其 `tenant_id` 必須與 `DecisionHost.tenant_id` 一致、`verifier` 必須宣告 `is_fake is not True`。
composition 層**無法**核對的缺口：`DecisionIntake` 內部的 `source_authority`／`member_lookup`／`evidence_exists` 協作者沒有
`is_fake` 宣告（`intake.py`／`source_authority.py`／`member_portfolio.py` 不在本卡 `write_scopes`），因此一個包著
`synthetic.py` 的 `SyntheticSourceAuthority` 的 `DecisionIntake` 仍會通過 `DecisionHost._validate`；接回任務必須另外保證
傳入的 `DecisionIntake` 使用正式 M02／Pantheon 權威介面，composition 這層不能也沒有聲稱已消除此缺口。

## 可重跑命令與實際結果

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pglast 8.9、pgserver 0.1.4、fastapi 0.165.0、Node 未使用（本卡無前端變更）。
以下命令均在本工作樹根目錄、`PYTHONPATH=/home/hsinping_hung_cctech_support_com/.local/lib/python3.12/site-packages:.:apps/api/src`
（`pgserver`／`pglast` 裝在使用者 site-packages，其餘依賴在既有 `/tmp/v` venv）下用該 venv 的 `python3 -m pytest` 執行；
實作完成後只跑一次，無前一輪失敗重跑。

| 命令 | 實跑與退出碼 |
| --- | --- |
| `python3 -m pytest -q tests/modules/decision/test_ux5_postgres_recovery.py --tb=short` | 10 通過、0 失敗、0 略過，退出 0（12.95s，真實 PostgreSQL 16 叢集） |
| `python3 -m pytest -q tests/modules/decision/test_ux5_persistent_composition.py --tb=short` | 4 通過、0 失敗、0 略過，退出 0（15.34s，真實 PostgreSQL 16 叢集） |
| `python3 -m pytest -q tests/modules/decision --tb=short`（整個模組，含既有 DEV-2/3/4 SQLite 測試） | 94 通過、0 失敗、0 略過，退出 0（412.00s，含兩個新 PostgreSQL 測試檔與既有全部既有測試） |
| `python3 -m pytest -q qa/test_ux_v4_decision.py --tb=short`（既有合成路由回歸，確認本卡未改動 synthetic 路徑） | 21 通過、0 失敗、0 略過，退出 0（164.50s） |
| `python3 -m pytest -q qa/test_platform_runtime.py qa/test_cross_module_runtime.py qa/test_ui_registry.py mocks/test_server.py tests/modules/pantheon_intake/test_uat.py "qa/test_ux_v5_foundation.py::test_decision_and_pool_workbench_read_boundaries" --tb=short` | 47 通過、0 失敗、0 略過，退出 0（13.38s） |
| `python3 scripts/validate_contracts.py` | `{"status": "passed", "modules": 14, "operations": 240, "schemas": 407, "event_contracts": 64, ...}`，退出 0；未變更任何契約 |
| `python3 scripts/validate_sql.py` | `PASS SQL syntax: 9 files, 2712 top-level statements`，退出 0（本卡 SQL 在 `database/proposals/`，此腳本按慣例只檢查 `migrations/seeds/tests`，未涵蓋） |
| `python3 -c "import pglast; print(len(pglast.parse_sql(open('database/proposals/ux-v5/decision/persistence.sql').read())))"` | `11`，可解析，無語法錯誤 |
| `python3 scripts/validate_docs.py` | 初次執行回報本文件連結缺漏（文件尚未建立），本文件建立後需重跑確認；最終候選提交前會與 git diff --check 一併重跑，結果隨 handoff 記錄 |

本機未執行：`ci.yml` 現行 `contracts-and-documentation`／`database-runtime-and-isolation` 兩個 hosted job（含 Node 建置、
`database/tools/verify_database.py` 對正式 migration 跑 RLS／角色斷言）；這兩項按慣例由 PR 觸發的既有 GitHub bus 執行，
本卡 handoff 後待讀回結果，不在本機重跑冒充 hosted 證據。`tests/modules/decision/` 目前不在 `ci.yml` 的 pytest 行內
（沿用既有慣例，該套件向來由 owner 本機或 hosted workflow 另行執行），故上表 P／H 的 10＋4 筆 PostgreSQL 實跑結果是本卡
唯一的持久化層執行證據，未經 hosted CI 之外的其他環境重複驗證。
