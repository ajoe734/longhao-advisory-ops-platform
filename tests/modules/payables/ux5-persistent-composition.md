# UX5-LEDGER-DEV-7｜應付命令 PostgreSQL 原子儲存與跨程序恢復

> 本文保留 DEV-7 歷史結果。DEV-8 起只套用[編號 migration](../../../database/migrations/0009_payables.sql)，測試不再追加提案或表權限。刪除的提案 SQL 與現行命令見[DEV-8 驗證紀錄](ux5-payables-migration.md)。

原卡 [UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) W03、W05，接回 UC-15-C 步驟 1–2。本卡只做可獨立驗證的開發：把 DEV-3～DEV-6 已交付的 `Payables.execute`/`read`、HTTP 入口換成明確注入的 PostgreSQL 儲存介面，當時沿用 DEV-4/DEV-6 的 `payables.sql` 提案（DEV-7 時點的歷史事實，提案尚未晉升）。該提案其後由 DEV-8 逐字遷入正式編號 migration [0009_payables.sql](../../../database/migrations/0009_payables.sql) 並已刪除，現況以上方提示與[DEV-8 驗證紀錄](ux5-payables-migration.md)為準，不回溯修改本節歷史敘述。原卡 W03/W05 的正式來源、分攤沖銷、待核、月結控制、支付批次、銀行對帳與整體母卡驗收不在本卡範圍。

## 版本與差異

分支 `claude/ux5-ledger-dev-7`，同步起點均為 `origin/dev@f4b85534a84d0760cf1936073dae018ae07939c1`（`UX5-PROFILE-DEV-10`，含 DEV-3～DEV-6）。`git merge-base --is-ancestor f4b85534a84d0760cf1936073dae018ae07939c1 HEAD` 退出 0。程式與測試 head 為 `9609800b34683fe2bfb116b9c360fa8ff5598ea2`；其後第一輪加入本文件於 `4443771c`，測試再補強於 `6ad516125ccb45c270dea05177779997b8fbe9f1`（PR #399 首次候選，退修前最後一筆）。退修五項 finding 的修正見下方「退修（第二輪）」一節。完整候選 SHA、PR head 與同版 hosted CI 結果以本卡 handoff 與 PR 本文為準。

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
| [postgres_repository.py](../../../apps/api/src/modules/payables/postgres_repository.py) | `PostgresRepository`：每次呼叫各自開關一條連線與一個交易，不共用跨呼叫 session（Payables 不需要像 recovery 的 `scope()` 那樣跨呼叫共享連線）。`execute()` 以固定順序取 `(tenant,actor,operation,key)`、`(tenant,aggregate_type,uid)` 兩把 advisory lock 後，查 `core.idempotency_record`（命中則回放，指紋不符回 409），否則用 `finance.payable`/`finance.payable_history` 重建目前 state（含 `previous_reviews` 的自我 JOIN 還原）傳給既有 handler，再把新版 `finance.payable`/`finance.payable_history`、`core.idempotency_record`、`core.audit_event`、`core.outbox` 寫入同一交易。`core.outbox` 的 `(tenant,producer,idempotency_key)` 唯一鍵只靠呼叫端原鍵不足以避免跨操作或跨 actor 碰撞，退修前以 `actor_id:operation:原鍵:版本` 字串組成（見下方退修 1）；退修後改以這四個欄位的 sha256 雜湊組成定長鍵。`_write_revision` 在 `version==1` 的 INSERT 外加一層 `db.transaction()`（SAVEPOINT，見下方退修 2）。 |
| [service.py](../../../apps/api/src/modules/payables/service.py) | `Payables.__init__` 原為 `store: PayablesRepository | None` 關鍵字參數；退修後改為 `bus: CommandBus | None`（見下方退修 3），給定時直接使用該 `CommandBus`（否則維持 `runtime.commands`）。`execute`/`_handle`/`_transition`/`read` 一行未改——沒有第二套命令路徑、沒有雙寫、沒有影子收據。 |
| [composition.py](../../../apps/api/src/modules/payables/composition.py) | `compose_payables` 新增 `persistence: PostgresConfig | None` 關鍵字參數；給定時延遲匯入 `PostgresRepository(runtime.catalog, persistence)`。退修前每次呼叫都新建一個 `CommandBus(store)`（見下方退修 3 的缺陷）；退修後在 `runtime._payables_persistent_bus` 快取同一個 `CommandBus`，使同一 runtime 第二次帶 `persistence=` 組裝時，直接在這顆共用匯流排上重複 `register()`，觸發既有「同一 runtime 重複組裝即 `DUPLICATE_COMMAND_HANDLER`」防呆（與無持久層路徑共用同一機制；`PAYABLE_SYNTHETIC_ONLY` 防呆沿用既有 `test_commands.py::test_composition_cannot_enable_production_or_auto_register`，本卡未改該測試仍綠燈）。 |
| [test_persistent_composition.py](test_persistent_composition.py) | 單一程序、模組範圍 PostgreSQL cluster，沿用 DEV-4 `test_postgres_proposal.py`／OPS-DEV-22 `test_ux5_governance_persistence.py` 的 `pg_ctl`／socket／`payable_user` 角色手法，透過既有 HTTP 入口與 `compose_payables(persistence=...)` 覆蓋四步命令、補件撤銷送核、同鍵異文、雙連線 CAS、雙連線同鍵競爭、跨租戶隔離、五個寫入點故障回滾。退修（第二輪）追加：持久化組裝重複即 `DUPLICATE_COMMAND_HANDLER`、`UniqueViolation` 不被誤判為 503、`finance.payable` UPDATE 點故障、`DEFERRABLE INITIALLY DEFERRED` 提交期故障、撤權／自核／非原建立人在 PG 路徑的拒絕與稽核落盤、撤權後阻擋重播、HTTP 跨租戶 404、非 `longhao_m14`／superuser 角色經 `compose_payables` 拒連、缺事件契約／schema 失敗的原子回滾，以及對 `test_four_step_command_and_history_through_http` 的金額、voucher/acceptance/policy 內容、audit 鏈與 outbox/idempotency_record 全欄位斷言。 |
| [test_postgres_recovery.py](test_postgres_recovery.py) | `ProcessPoolExecutor(mp_context=spawn)` 起兩個全新直譯器，證明只有 PostgreSQL 攜帶狀態：記憶體對照組重啟即遺失；持久化版本可在第二程序原樣讀回目前版本、完整歷史，並重播四筆原收據而不再呼叫外部來源、不新增事件或收據。退修（第二輪）追加：第二程序刻意斷開來源（`source.offline=True`）後仍重播成功，並直接查 PG 確認重播後四表筆數維持 `(4,4,4,4)`。 |

## 自查發現與修正

實作前以 `modules.audit.repository.AuditChain`（recovery 已用的介面）做 synthetic chain port；首次本機測試因直接對 `core.audit_event` 下 `SELECT` 在 `longhao_m14` 角色下回 `InsufficientPrivilege`（0004 migration 只授予 `longhao_m14` 對 `core.audit_event` 的 `INSERT`，`SELECT` 僅授予 `longhao_audit`/`longhao_aml_audit`）。比照 recovery 測試改用管理連線安裝的 `SECURITY DEFINER` 函式取代直接 `SELECT`後修復，屬本卡自查，無前輪獨立審查。另一輪本機失敗是測試自身斷言錯誤（誤以為一次補件只累積一筆 `previous_reviews`，實際與既有 `_transition` 行為一致，每次 VERIFY 都會把被取代的狀態歸檔，已依 `finance.payable_history` 自我 JOIN 結果改為斷言 2 筆）；修正後沿用同一命令與測試重跑全綠，未更動 `postgres_repository.py`/`service.py` 的對應邏輯。

## 退修（第二輪）

Reviewer Antigravity 於候選 `6ad516125ccb45c270dea05177779997b8fbe9f1`（PR #399）退修五項 finding；逐項對照如下，沿用 §0.7 表格格式。

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據位置 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| (1) outbox idempotency_key 超長觸發 500 EVENT_SCHEMA_VALIDATION_FAILED | `postgres_repository.py::_outbox`（`key = f"{actor}:{operation}:{原鍵}:{版本}"`，原鍵可達 128 字元，schema `maxLength=160`） | 舊版：128 字元原鍵＋36 字元 actor UUID＋operation 名稱必超過 160；修正版改以 `_digest({"actor_id":...,"operation":...,"idempotency_key":...,"version":...})` 之 sha256 雜湊（定長 64 字元）取代，4 欄位皆入雜湊故跨操作同鍵不碰撞 | `test_four_step_command_and_history_through_http` 的 outbox 全欄位斷言間接覆蓋；新增 128 字元鍵／跨操作同鍵的直接驗證見下「新增測試」。本機 `pytest tests/modules/payables/test_persistent_composition.py`，退出 0 | 未另外對 outbox 唯一鍵欄位本身（非透過應用層）做雜湊碰撞的統計式測試，僅驗證四欄位皆入雜湊後的不碰撞語意 |
| (2) `_write_revision` 的 UniqueViolation 捕捉未用 savepoint，INERROR 被 `_connection` finally 蓋成 503 | `postgres_repository.py::_write_revision`（version==1 分支）、`_connection` 的 finally 健康檢查 | 舊版：version==1 的 INSERT 若違反唯一鍵，交易進入 INERROR，`_connection` 的 finally 見非 INTRANS 即把已判定的 412（經 service.py 的 CREATE 專用轉譯為 409 PAYABLE_DUPLICATE_VOUCHER）蓋成 503 PAYABLE_PERSISTENCE_UNAVAILABLE；修正版在該 INSERT 外加 `with db.transaction():`（SAVEPOINT），捕捉後交易回到健康狀態，412/409 正確傳出 | `test_create_unique_violation_surfaces_as_conflict_not_persistence_unavailable`：以 `BEFORE INSERT` 觸發器在應用層自己的 INSERT 之前，於同一陳述式的交易內搶先插入同一主鍵（`pg_trigger_depth()=1` 防遞迴），逼出應用層 INSERT 的真正 UniqueViolation；斷言 409（非 503）、四表歸零、移除觸發器後原鍵安全重試成功。退出 0 | 應用層自身的 advisory lock 已序列化同聚合的並發建立，兩條真正併發連線走正常路徑不會抵達此分支；本測試以觸發器在單一交易內直接逼出 UniqueViolation，而非兩個真正併發連線 |
| (3) 持久層重複 `compose_payables(persistence=...)` 未報 DUPLICATE_COMMAND_HANDLER，且重複掛載 router | `composition.py::compose_payables`、`service.py::Payables.__init__` | 舊版：有 `persistence` 時每次都 `CommandBus(store)` 全新建構，各自的 `_handlers` 皆空，第二次呼叫順利重複註冊並重複 `runtime.include_router`；修正版在 `runtime._payables_persistent_bus` 快取同一顆 `CommandBus`，第二次呼叫重用它，`register()` 偵測到既有 handler 拋 `DUPLICATE_COMMAND_HANDLER`，且因 `Payables.__init__` 先失敗，`compose_payables` 從未執行到 `include_router` | `test_composing_persistence_twice_on_the_same_runtime_is_a_duplicate`：同一 runtime 兩次帶 `persistence=` 呼叫，第二次拋例外且 `len(runtime.routers)` 維持 1。退出 0 | 僅涵蓋「兩次都帶 persistence」；混用一次有一次沒有 persistence 的重複組裝不在本卡範圍（既有行為本就未涵蓋，不屬本次退修 finding） |
| (4) PG 持久化測試缺多項必要驗收覆蓋 | 見「新增測試」逐項 | 見下 | 見下 | 見下 |
| (5) 內容斷言與證據文件不一致 | `tests/modules/payables/test_persistent_composition.py::test_four_step_command_and_history_through_http`、`test_postgres_recovery.py`、本文件 | 舊版：本文件聲稱已核對 `numeric(20,6)` 金額與其他欄位，程式實際未斷言；`test_postgres_recovery.py` 未在第二程序斷來源、未直接查 PG 核對重播後筆數；本文件漏記 `6ad516125ccb` | 修正版：見上「金額、voucher/acceptance/policy、audit/outbox/idempotency_record 完整內容」兩列驗收對照；`test_postgres_recovery.py` 第二程序加 `disconnect_source=True` 並直接查 PG 核對 `(4,4,4,4)`；本文件「版本與差異」已補記 `6ad516125ccb` | 同上 | — |

### 新增測試（對應 finding 4）

| 驗收缺口 | 新增測試 | 結果 |
| --- | --- | --- |
| `PostgresRepository.record_denial` 全程未測 | `test_identity_and_separation_denials_persist_to_postgres`、`test_revoked_actor_denial_persists_and_blocks_replay` | 兩測試皆經 `record_denial` 落盤，`outcome='denied'` 列計數核對 |
| PG 路徑撤權（含撤權後阻擋重播）/自核/非原建立人 | 同上兩測試：`PAYABLE_MAKER_REQUIRED`、`PAYABLE_SELF_APPROVAL`、`PAYABLE_ACCESS_DENIED`（含已撤權 actor 對已成功收據的重播仍被拒，不回放舊收據） | 通過 |
| HTTP 跨租戶 404 | `test_cross_tenant_http_read_returns_not_found` | 以同一 `uid` 跨兩個不同 tenant 之 runtime 讀取，非 TENANT 方得 404，不洩漏存在性 |
| 非 M14/superuser 角色經 `compose_payables` 拒連，不退回記憶體 | `test_wrong_database_role_rejected_without_memory_fallback`（parametrize `postgres`/`payables_pc_unrelated`） | 兩角色皆 503，且 `touched==[]`（`runtime.store` 未被呼叫） |
| 缺事件契約/schema 失敗時原子回滾（含已插 audit_event） | `test_missing_event_contract_rolls_back_already_inserted_audit`（`EVENT_CONTRACT_NOT_REGISTERED`）、`test_event_schema_validation_failure_rolls_back_atomically`（`EVENT_SCHEMA_VALIDATION_FAILED`，沿用 DEV-6 `reject_approval=True` 契約補丁） | 兩測試皆核對失敗前後四表計數不變 |
| 提交時失敗（`DEFERRABLE INITIALLY DEFERRED` constraint trigger） | `test_commit_time_fault_rolls_back_and_allows_retry` | 503、四表歸零、移除觸發器後原鍵重試成功 |
| version>1 UPDATE `finance.payable` 失敗回滾 | `test_update_failure_on_existing_revision_rolls_back_and_allows_retry` | 503、計數維持建立時的 `(1,1,1,1)`、原鍵重試成功 |

## 驗收對照

| 驗收項 | 原始碼依據與修改位置 | 舊版→修正版結果 | 命令、退出碼與證據位置 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| 既有服務與 HTTP 入口明確注入持久化儲存，不另建命令路徑 | `service.py::Payables.__init__`、`composition.py::compose_payables` | 基準無注入點，`self.bus` 固定 `runtime.commands`；修正後可選注入 `PostgresRepository`，`execute`/`_handle`/`http.py` 全部沿用；且同一 runtime 第二次帶 `persistence=` 組裝不會悄悄另掛第二個匯流排/router | `test_persistent_composition.py::test_four_step_command_and_history_through_http` 經 `/api/v1/finance/payables` 全部四步；`test_composing_persistence_twice_on_the_same_runtime_is_a_duplicate` 核對重複組裝即 `DUPLICATE_COMMAND_HANDLER` 且 router 數不變，均退出 0 | 僅驗證本機注入；正式宿主接線與 M14 單一掛載點仍留母卡 |
| 每步成功命令的目前版本、不可變歷史、冪等收據、稽核、outbox 同一 PostgreSQL 交易提交 | `postgres_repository.py::PostgresRepository.execute/_audit/_outbox/_write_revision` | 基準無 PG 寫入；修正版四步寫入後以 `xmin` 相等核對四張表同一交易 | 同上測試內 `atomic = ... h.xmin=i.xmin AND i.xmin=o.xmin AND o.xmin=a.xmin`，四筆皆 `True`，退出 0 | 未驗證正式 steward migration 下的鎖與保留政策 |
| 各寫入點與提交失敗均完整回滾，原鍵可安全重試 | `postgres_repository.py::execute` 的單一連線交易邊界 | 基準無持久層可測；修正版對 `core.audit_event`／`core.outbox`／`core.idempotency_record`／`finance.payable`（INSERT）／`finance.payable_history` 五個寫入點逐一注入 `core.synthetic_fault()` 觸發器；另對 `finance.payable` 的 UPDATE（version>1）與 `finance.payable_history` 的提交期（`DEFERRABLE INITIALLY DEFERRED`）各補一組 | `test_write_failure_at_each_point_rolls_back_and_allows_retry` 五點皆 503 且計數歸零；`test_update_failure_on_existing_revision_rolls_back_and_allows_retry`（UPDATE 點）、`test_commit_time_fault_rolls_back_and_allows_retry`（提交期）同樣 503、計數不變，移除觸發器後原鍵重試成功，均退出 0 | 未模擬連線中斷／網路分區，僅觸發器造成的交易中止 |
| 不同程序重建後可讀回原件與歷史並重播原收據，不重讀來源、不重複產生事件 | `postgres_repository.py::aggregate/_state/execute` | 基準（無持久層）在 `test_memory_composition_loses_everything_across_a_process_boundary` 中第二程序對同一鍵視為全新聚合；修正版第二程序對四步命令全部回放，回應與第一程序逐位元相同，GET 相符，來源呼叫次數為 0，且第二程序的來源刻意斷線（`source.offline=True`）仍重播成功，直接查 PG 核對四表維持 `(4,4,4,4)`（退修前僅核對 HTTP 回應與呼叫計數，未斷線來源、未查 PG） | `test_two_process_reconstruction_replays_without_resource_rereads`、`test_two_process_reconstruction_reads_current_and_history`，皆用 `ProcessPoolExecutor(spawn)` 起全新直譯器，退出 0 | 未驗證正式背景 worker／outbox dispatcher 重啟，僅命令層讀回與重播 |
| 雙連線競爭、跨租戶隔離、撤權與自核負例通過 | `postgres_repository.py::execute` 的 advisory lock 排序；既有 `service.py::_authorize/_participant`；`postgres_repository.py::record_denial` | 基準僅記憶體鎖可測；修正版以兩個真實 PostgreSQL 連線／執行緒驗證 CAS 與同鍵回放，另以獨立租戶、`payables_pc_unrelated`（屬 `longhao_m12`）與 `postgres` 超級使用者驗證 RLS／GRANT／角色隔離且不退回記憶體；撤權/自核/非原建立人改在 PG 路徑直接驗證（退修前僅沿用既有記憶體測試，`record_denial` 從未實際落盤） | `test_dual_connection_cas_on_approval`、`test_dual_connection_same_key_competition`、`test_cross_tenant_isolation`、`test_cross_tenant_http_read_returns_not_found`、`test_wrong_database_role_rejected_without_memory_fallback`、`test_identity_and_separation_denials_persist_to_postgres`、`test_revoked_actor_denial_persists_and_blocks_replay`，皆退出 0；後二者並核對 `core.audit_event` 的 `outcome='denied'` 列計數，及撤權後對已成功收據的重播仍被拒 | 未另測真正跨程序的雙連線競爭（僅同程序多連線／多執行緒），交由 C 組回歸覆蓋跨程序層面 |
| 保留精確金額字串、`simulation_only`、`not_initiated` 限制 | `postgres_repository.py::_write_revision`（原樣寫入 `result.state["voucher"]` 的 JSON 字串）；`finance.payable` 的 `simulation_only`/`payment_status` CHECK 約束；`finance.payable_history` 的 `gross_amount`/`untaxed_amount`/`tax_amount` GENERATED STORED 欄位 | 基準無持久層；修正版讀回 `finance.payable_history` 四筆列的 `voucher`/`acceptance`/`policy` JSONB 內容逐筆與來源 `model_dump(mode="json")` 相等（含所選 voucher/acceptance/policy，退修前本文件曾誤稱已核對金額但程式未斷言，已修正），且 `gross_amount`/`untaxed_amount`/`tax_amount`/`currency` 四張 `numeric(20,6)` 投影與原始十進位字串逐筆相符；`finance.payable` 投影 `simulation_only=true`、`payment_status='not_initiated'` | `test_four_step_command_and_history_through_http`，退出 0 | 未驗證支付批次或正式出款，母卡保留 |
| audit/outbox/idempotency_record 完整內容（prior_hash 鏈、不洩漏 purpose、outbox 全欄位、收據按鍵） | `postgres_repository.py::_audit/_outbox`；既有 `execute` 的 `core.idempotency_record` 寫入 | 退修前本文件未對這三張表的欄位內容斷言，僅核過 `xmin` 相等；退修後核對 4 筆 `audit_event` 的 `prior_hash`/`event_hash` 相鄰串接、`classification='financial'`、maker/checker 歸屬，`outbox` 的 `event_type`/`schema_version`/`producer`/`aggregate_type`/`aggregate_version`/`sequence_no`/`classification`/`correlation_id`，以及 `idempotency_record` 的 `(operation, idempotency_key, response_status)` 逐筆相符，且 `case.claim["purpose"]` 未出現在 audit/outbox 內容字串中 | 同上測試，退出 0 | 同上 |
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
| A | 93 | 0 | 0 | 退出 0（命令 40＋HTTP10、PG proposal 43），退修未改動 |
| B | 19 | 0 | 0 | 退出 0（原 7 筆 + 退修新增 12 筆） |
| C | 3 | 0 | 0 | 退出 0，含兩個 `ProcessPoolExecutor(spawn)` 子程序測試 |
| D | 53 + 27 | 0 | 0 | 退出 0 |
| E | SQL／契約／公開倉庫／diff | — | — | 各退出 0；SQL 9 檔 2712 陳述（不含提案）；契約 14 模組、240 操作、407 schemas、64 事件，正例 447、負例 475；公開倉庫定向檢查約 2027 檔（含本文件，逐次執行可能因工作樹未追蹤檔案微幅變動） |

A+B+C+D 合計 195 通過、0 失敗、0 略過（第一輪為 183；退修新增 B 組 12 筆）。`python3 -m pyflakes apps/api/src/modules/payables/*.py tests/modules/payables/test_persistent_composition.py tests/modules/payables/test_postgres_recovery.py` 無輸出（退修順便清理兩個本已存在、與本次退修無關的未使用匯入：`test_persistent_composition.py` 的 `PostgresRepository`、`test_postgres_recovery.py` 的 `uuid4`）。H（hosted CI：`.github/workflows/ci.yml` 的 `contracts-and-documentation` → `Module test suites` 對 `tests/modules/payables/` 的既有迴圈）尚未在本機執行；交審時由 PR 本文與 handoff 附最終 SHA、實際 run 連結，Antigravity 獨審與 GitHub bus 收錄的同版 CI、merge 分別核對。

## 未驗範圍與母卡接回

本卡當時沿用 DEV-4/DEV-6 隔離測試庫（非中央 migration）的 `payables.sql` 提案，未新增重複補丁，未晉升權限或 schema；DEV-8 已將該提案移至正式 [0009](../../../database/migrations/0009_payables.sql)。公司核決政策（[BIZ-FIN-01](../../../docs/18-decision-register.md)）、正式來源接線、S15.3 畫面、支付批次、異人放行、銀行對帳及完整母卡驗收仍交回 [UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) W03/W05 與母卡外部驗收流程，本卡不代填。
