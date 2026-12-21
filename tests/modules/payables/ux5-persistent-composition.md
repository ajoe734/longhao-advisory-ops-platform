# UX5-LEDGER-DEV-7｜應付命令 PostgreSQL 原子儲存與跨程序恢復

原卡 [UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) W03、W05，接回 UC-15-C 步驟 1–2。本卡只做可獨立驗證的開發：把 DEV-3～DEV-6 已交付的 `Payables.execute`/`read`、HTTP 入口換成明確注入的 PostgreSQL 儲存介面，沿用 DEV-4/DEV-6 的 [`payables.sql`](../../../database/proposals/ux-v5/ledger/payables.sql) 提案（仍未晉升中央 migration）。原卡 W03/W05 的正式來源、分攤沖銷、待核、月結控制、支付批次、銀行對帳與整體母卡驗收不在本卡範圍。

## 版本與差異

分支 `claude/ux5-ledger-dev-7`，同步起點與候選 head 均為 `origin/dev@f4b85534a84d0760cf1936073dae018ae07939c1`（`UX5-PROFILE-DEV-10`，含 DEV-3～DEV-6）。`git merge-base --is-ancestor f4b85534a84d0760cf1936073dae018ae07939c1 HEAD` 退出 0。程式與測試 head 為 `9609800b34683fe2bfb116b9c360fa8ff5598ea2`；其後只加入本文件。完整候選 SHA、PR head 與同版 hosted CI 結果以本卡 handoff 與 PR 本文為準。

```
git diff --name-only f4b85534a84d0760cf1936073dae018ae07939c1...9609800b34683fe2bfb116b9c360fa8ff5598ea2
  apps/api/src/modules/payables/composition.py
  apps/api/src/modules/payables/postgres_repository.py   (new)
  apps/api/src/modules/payables/repository.py             (new)
  apps/api/src/modules/payables/service.py
  tests/modules/payables/test_persistent_composition.py   (new)
  tests/modules/payables/test_postgres_recovery.py         (new)
```

未改 `domain.py`、`ports.py`、`http.py`、中央 migration、event registry 或其他模組。

## 實作定位

| 路徑 | 核對位置與責任 |
| --- | --- |
| [repository.py](../../../apps/api/src/modules/payables/repository.py) | `PayablesRepository` Protocol：`execute`/`record_denial`/`aggregate`，即 `Payables.execute`/`read` 與 `CommandBus` 實際呼叫的交易儲存介面。`longhao_platform.store.InMemoryAtomicStore` 本已結構相符；本檔只把既有隱含介面命名出來，不改其行為。 |
| [postgres_repository.py](../../../apps/api/src/modules/payables/postgres_repository.py) | `PostgresRepository`：每次呼叫各自開關一條連線與一個交易，不共用跨呼叫 session（Payables 不需要像 recovery 的 `scope()` 那樣跨呼叫共享連線）。`execute()` 以固定順序取 `(tenant,actor,operation,key)`、`(tenant,aggregate_type,uid)` 兩把 advisory lock 後，查 `core.idempotency_record`（命中則回放，指紋不符回 409），否則用 `finance.payable`/`finance.payable_history` 重建目前 state（含 `previous_reviews` 的自我 JOIN 還原）傳給既有 handler，再把新版 `finance.payable`/`finance.payable_history`、`core.idempotency_record`、`core.audit_event`、`core.outbox` 寫入同一交易。`core.outbox` 的 `(tenant,producer,idempotency_key)` 唯一鍵只靠呼叫端原鍵不足以避免跨操作或跨 actor 碰撞，以 `actor_id:operation:原鍵:版本` 組成穩定事件鍵。 |
| [service.py](../../../apps/api/src/modules/payables/service.py) | `Payables.__init__` 新增 `store: PayablesRepository | None` 關鍵字參數；給定時以 `CommandBus(store)` 取代 `runtime.commands`，否則維持原行為。`execute`/`_handle`/`_transition`/`read` 一行未改——沒有第二套命令路徑、沒有雙寫、沒有影子收據。 |
| [composition.py](../../../apps/api/src/modules/payables/composition.py) | `compose_payables` 新增 `persistence: PostgresConfig | None` 關鍵字參數；給定時延遲匯入 `PostgresRepository(runtime.catalog, persistence)` 並傳入 `Payables(..., store=...)`，否則維持原行為，含既有「同一 runtime 重複組裝即 `DUPLICATE_COMMAND_HANDLER`」與「非合成/production 環境即 `PAYABLE_SYNTHETIC_ONLY`」防呆（兩測試均在既有 `test_commands.py::test_composition_cannot_enable_production_or_auto_register` 覆蓋，本卡未改該測試仍綠燈）。 |
| [test_persistent_composition.py](test_persistent_composition.py) | 單一程序、模組範圍 PostgreSQL cluster，沿用 DEV-4 `test_postgres_proposal.py`／OPS-DEV-22 `test_ux5_governance_persistence.py` 的 `pg_ctl`／socket／`payable_user` 角色手法，透過既有 HTTP 入口與 `compose_payables(persistence=...)` 覆蓋四步命令、補件撤銷送核、同鍵異文、雙連線 CAS、雙連線同鍵競爭、跨租戶隔離、五個寫入點故障回滾。 |
| [test_postgres_recovery.py](test_postgres_recovery.py) | `ProcessPoolExecutor(mp_context=spawn)` 起兩個全新直譯器，證明只有 PostgreSQL 攜帶狀態：記憶體對照組重啟即遺失；持久化版本可在第二程序原樣讀回目前版本、完整歷史，並重播四筆原收據而不再呼叫外部來源、不新增事件或收據。 |

## 自查發現與修正

實作前以 `modules.audit.repository.AuditChain`（recovery 已用的介面）做 synthetic chain port；首次本機測試因直接對 `core.audit_event` 下 `SELECT` 在 `longhao_m14` 角色下回 `InsufficientPrivilege`（0004 migration 只授予 `longhao_m14` 對 `core.audit_event` 的 `INSERT`，`SELECT` 僅授予 `longhao_audit`/`longhao_aml_audit`）。比照 recovery 測試改用管理連線安裝的 `SECURITY DEFINER` 函式取代直接 `SELECT`後修復，屬本卡自查，無前輪獨立審查。另一輪本機失敗是測試自身斷言錯誤（誤以為一次補件只累積一筆 `previous_reviews`，實際與既有 `_transition` 行為一致，每次 VERIFY 都會把被取代的狀態歸檔，已依 `finance.payable_history` 自我 JOIN 結果改為斷言 2 筆）；修正後沿用同一命令與測試重跑全綠，未更動 `postgres_repository.py`/`service.py` 的對應邏輯。

## 驗收對照

| 驗收項 | 原始碼依據與修改位置 | 舊版→修正版結果 | 命令、退出碼與證據位置 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| 既有服務與 HTTP 入口明確注入持久化儲存，不另建命令路徑 | `service.py::Payables.__init__`、`composition.py::compose_payables` | 基準無注入點，`self.bus` 固定 `runtime.commands`；修正後可選注入 `PostgresRepository`，`execute`/`_handle`/`http.py` 全部沿用 | `test_persistent_composition.py::test_four_step_command_and_history_through_http` 經 `/api/v1/finance/payables` 全部四步，退出 0 | 僅驗證本機注入；正式宿主接線與 M14 單一掛載點仍留母卡 |
| 每步成功命令的目前版本、不可變歷史、冪等收據、稽核、outbox 同一 PostgreSQL 交易提交 | `postgres_repository.py::PostgresRepository.execute/_audit/_outbox/_write_revision` | 基準無 PG 寫入；修正版四步寫入後以 `xmin` 相等核對四張表同一交易 | 同上測試內 `atomic = ... h.xmin=i.xmin AND i.xmin=o.xmin AND o.xmin=a.xmin`，四筆皆 `True`，退出 0 | 未驗證正式 steward migration 下的鎖與保留政策 |
| 各寫入點與提交失敗均完整回滾，原鍵可安全重試 | `postgres_repository.py::execute` 的單一連線交易邊界 | 基準無持久層可測；修正版對 `core.audit_event`／`core.outbox`／`core.idempotency_record`／`finance.payable`／`finance.payable_history` 五個寫入點逐一注入 `core.synthetic_fault()` 觸發器 | `test_write_failure_at_each_point_rolls_back_and_allows_retry`，五點皆 503 `PAYABLE_PERSISTENCE_UNAVAILABLE` 且計數歸零，移除觸發器後原鍵重試成功並計數為 1，退出 0 | 未模擬連線中斷／網路分區，僅觸發器造成的交易中止 |
| 不同程序重建後可讀回原件與歷史並重播原收據，不重讀來源、不重複產生事件 | `postgres_repository.py::aggregate/_state/execute` | 基準（無持久層）在 `test_memory_composition_loses_everything_across_a_process_boundary` 中第二程序對同一鍵視為全新聚合；修正版第二程序對四步命令全部回放，回應與第一程序逐位元相同，GET 相符，且來源呼叫次數為 0 | `test_two_process_reconstruction_replays_without_resource_rereads`、`test_two_process_reconstruction_reads_current_and_history`，皆用 `ProcessPoolExecutor(spawn)` 起全新直譯器，退出 0 | 未驗證正式背景 worker／outbox dispatcher 重啟，僅命令層讀回與重播 |
| 雙連線競爭、跨租戶隔離、撤權與自核負例通過 | `postgres_repository.py::execute` 的 advisory lock 排序；既有 `service.py::_authorize/_participant` | 基準僅記憶體鎖可測；修正版以兩個真實 PostgreSQL 連線／執行緒驗證 CAS 與同鍵回放，另以獨立租戶與 `payables_pc_unrelated`（屬 `longhao_m12`）驗證 RLS 與 GRANT 隔離 | `test_dual_connection_cas_on_approval`、`test_dual_connection_same_key_competition`、`test_cross_tenant_isolation`，退出 0；撤權／自核負例沿用既有 `test_commands.py`/`test_http.py` 的 `PAYABLE_ACCESS_DENIED`/`PAYABLE_SELF_APPROVAL`/`PAYABLE_MAKER_REQUIRED` 案例，本卡未改動,仍綠燈 | 未另測真正跨程序的雙連線競爭（僅同程序多連線／多執行緒），交由 B 組回歸覆蓋跨程序层面 |
| 保留精確金額字串、`simulation_only`、`not_initiated` 限制 | `postgres_repository.py::_write_revision`（原樣寫入 `result.state["voucher"]` 的 JSON 字串）；`finance.payable` 的 `simulation_only`/`payment_status` CHECK 約束 | 基準無持久層；修正版讀回 `gross_amount`/`untaxed_amount`/`tax_amount` 為 `numeric(20,6)` 且與原始字串勾稽，`simulation_only=true`、`payment_status='not_initiated'` | `test_four_step_command_and_history_through_http` 內對 `finance.payable` 投影欄位的斷言，退出 0 | 未驗證支付批次或正式出款，母卡保留 |
| 同候選取得獨立審查及必要 CI，分列實跑與未跑項目 | 本文件 | — | 見下「命令與結果」；本機未啟動一般後端、產品服務、瀏覽器或 Docker Compose | 交審時由 handoff 補 PR head、CANDIDATE_SHA 與 hosted CI 連結；本卡不代填母卡 `operational_acceptance_sha` |

## 命令與結果

本機 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9，PostgreSQL 16.2（`pgserver` 內附）。工作樹根目錄執行，未啟動一般後端、產品服務、瀏覽器或 Compose；非特權使用者，各測試各自 `initdb`、私有 Unix socket、無 TCP、清除 `libpq` 環境。

```bash
export PYTHONPATH=.:apps/api/src
# A 既有 DEV-3~DEV-6 回歸（未改動，確認無破壞）
python3 -B -m pytest -q -p no:cacheprovider tests/modules/payables/test_commands.py tests/modules/payables/test_http.py tests/modules/payables/test_postgres_proposal.py --tb=short
# B 本卡新增：單程序持久化組裝與 HTTP 入口
python3 -B -m pytest -q -p no:cacheprovider tests/modules/payables/test_persistent_composition.py --tb=short
# C 本卡新增：跨程序恢復
python3 -B -m pytest -q -p no:cacheprovider tests/modules/payables/test_postgres_recovery.py --tb=short
# D 受影響 M14 回歸
python3 -B -m pytest -q -p no:cacheprovider tests/modules/finance_control --tb=short
python3 -B -m pytest -q -p no:cacheprovider qa/test_platform_runtime.py qa/test_synthetic_world.py --tb=short
# E 中央契約與公開倉庫檢查
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/check_public_repository.py
git diff --check f4b85534a84d0760cf1936073dae018ae07939c1...HEAD
```

| 組別 | 通過 | 失敗 | 略過 | 結果 |
| --- | ---: | ---: | ---: | --- |
| A | 93 | 0 | 0 | 退出 0（命令 40＋HTTP10、PG proposal 43） |
| B | 7 | 0 | 0 | 退出 0 |
| C | 3 | 0 | 0 | 退出 0，含兩個 `ProcessPoolExecutor(spawn)` 子程序測試 |
| D | 53 + 27 | 0 | 0 | 退出 0 |
| E | SQL／契約／公開倉庫／diff | — | — | 各退出 0；SQL 9 檔 2712 陳述（不含提案）；契約 14 模組、240 操作、407 schemas、64 事件，正例 447、負例 475；公開倉庫定向檢查約 2027 檔（含本文件，逐次執行可能因工作樹未追蹤檔案微幅變動） |

A+B+C+D 合計 183 通過、0 失敗、0 略過。H（hosted CI：`.github/workflows/ci.yml` 的 `contracts-and-documentation` → `Module test suites` 對 `tests/modules/payables/` 的既有迴圈）尚未在本機執行；交審時由 PR 本文與 handoff 附最終 SHA、實際 run 連結，Antigravity 獨審與 GitHub bus 收錄的同版 CI、merge 分別核對。

## 未驗範圍與母卡接回

本卡沿用 DEV-4/DEV-6 隔離測試庫（非中央 migration）的 `payables.sql` 提案，未新增重複補丁，未晉升權限或 schema。正式 data steward migration、公司核決政策（[BIZ-FIN-01](../../../docs/18-decision-register.md)）、正式來源接線、S15.3 畫面、支付批次、異人放行、銀行對帳及完整母卡驗收仍交回 [UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) W03/W05 與母卡外部驗收流程，本卡不代填。
