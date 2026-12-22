# UX5-PROFILE-DEV-10 驗證紀錄

[母卡 UX5-PROFILE](../../../project/ux-v5-workpackets/UX5-PROFILE.md) 接回 W01 收件與原版本、W04 更正通知、W05 既有身分與申辦狀態。沿用 DEV-9 我的工作至 Customer 360 的路徑。原卡、候選、共用 API、migration、CI、外部網站與正式環境均未變更。

- 工作樹 `codex/ux5-profile-dev-10`。同步後基準 `origin/dev@1e18ee78fd9fb03200f274a88034561766178d8d`。DEV-9 PR #366 候選 `e76ff168ef9b5c6596501b76c57eff8b560d9749` 已以 `e7600e849ad9faebd792a4727ea44833315c8f75` 合入，`git merge-base --is-ancestor e7600e849ad9faebd792a4727ea44833315c8f75 HEAD` 退出 0。
- 實作與測試提交 `9cec48bbccd19c4e2c06132660faf38a058aad41`，其後只補兩份說明。最終完整 SHA 依本卡 handoff、遠端分支與 PR head 三者核對。首輪送審，無前一版獨審退修。指定 reviewer 為 Antigravity。
- [repository.py](../../../apps/api/src/modules/customer_identity_application/repository.py) 定義交易範圍、收據與狀態。[postgres_repository.py](../../../apps/api/src/modules/customer_identity_application/postgres_repository.py) 對應實際資料表。[service.py](../../../apps/api/src/modules/customer_identity_application/service.py) 對每個查詢、命令及稽核傳入同戶操作者。[plugin.py](../../../apps/api/src/modules/customer_identity_application/plugin.py) 和 [composition.py](../../../apps/api/src/modules/customer_identity_application/composition.py) 負責註冊及組裝。[consumer.py](../../../workers/tasks/customer_identity_application/consumer.py) 和 [tasks.py](../../../workers/tasks/customer_identity_application/tasks.py) 使用同一交易介面。
- [增量 SQL](../../../database/proposals/ux-v5/profile/customer-identity-persistence.sql) 和[接線契約](../../../database/proposals/ux-v5/profile/customer-identity-persistence-contract.md) 交給資料與平台 steward。舊 M01 三份提案檔、模組 README、test_contract_worker_http.py 保持原樣。主工作樹未切換。

## 舊版最小重現

在上述基準進行，未使用新程式。兩個獨立服務都使用現有合成 fixture，第一個接收原件、讀到 ETag `"1"`。第二個讀同租戶同 ID，在 service.py 的 get_legendflow_registration 拋出 NotFoundError，退出 1。合成入口仍刻意隔離。持久化對照為 P 中的 test_process_restart_preserves_versions_and_exact_receipt。

```bash
D=tests/modules/customer_identity_application
PYTHONPATH=.:apps/api/src:$D python3 - <<'PY'
from conftest import m01,operator
from test_ux5_registration_queue import receive,FIRST
a,b=m01.__wrapped__(),m01.__wrapped__()
receive(a,FIRST)
print('A',a['service'].get_legendflow_registration(operator.__wrapped__(),FIRST).etag)
print('B',b['service'].get_legendflow_registration(operator.__wrapped__(),FIRST).etag)
PY
```

## 逐項結果

P 指 [PostgreSQL 測試](test_ux5_postgres_repository.py)，H 指[宿主測試](test_ux5_persistent_composition.py)。下表的開發中反例出自原工作樹，均在同一功能案例中修正與複驗。

| 觸發與驗收 | 程式依據 | 重現與修正後實測 | 命令與版本 | 限制 |
| --- | --- | --- | --- | --- |
| 正式宿主配置與合成隔離 | plugin.register、M01Host、check_worker、PostgresRepository._check_schema | 原入口無條件建記憶體和 fake。新入口以受信設定掛上正式 HTTP，讀到同一 PG 原件和工作清單。缺宿主、模糊旗標、混用、未宣告信任、假件、短鍵、錯誤登入、無 FORCE RLS 或欠缺欄位 UPDATE 權限均拒絕。停權、角色變更、未綁會員 403，換租戶 404。 | H 全部與 P 的 schema、rls。b45a2ac2 加入撤銷 provider_reference 權限反例時 2 過 1 敗，補啟動檢查後 3 過，最終納入 M。 | HostContract 僅模擬受信介面宣告，測試遇外部 IO 就失敗。無真實 IdP、KMS 或 adapter 驗收。 |
| 重啟後原件、版本與關係 | _UnitOfWork._registrations、_customer、_applications、_merges | 舊版反例如上。子程序寫 v1、v2 結束後另一程序查 v2 和原附件，再用舊鍵取 v1 與原 ETag。原版本不能更新。cdea5e3e 加入客戶後續來源斷言時僅讀到首筆，退出 1，修正後三筆依序讀回。同意、撤回、合併證據與歷史 alias 均可重讀。 | P 的 process_restart、applications_touches，最終 M | 原件為同版資產引用與 digest，外部檔案可讀性由合成 port 模擬。 |
| 交易原子性、冪等與故障 | service._run_command、_UnitOfWork.flush、_events、_receipts | 在最後 command_response 注入 CHECK 失敗。第一輪額外留下 1 筆拒絕稽核，另有附件輸出欄位斷言錯誤，退出 1。修正服務及依現行 state 欄位斷言後，十張表新增均為 0。原鍵首次重試才建立 1 客戶、1 稽核、2 事件、1 組收據。業務衝突可原鍵重播，保護端失效回 503。 | 00735c5e 上開發中探針 → b20b75af 兩項通過。P 的 late_receipt、error_replay，最終 M | 未執行備份災復、秘密輪替或實際外部發送。 |
| 跨戶隔離及競爭 | Scope.of、PostgresRepository.atomic、_update、service._cas | 非特權角色無 tenant 時讀不到資料，跨戶寫入被 RLS 拒絕。相同 event、subject、收件及鍵在兩戶獨立。兩連線同鍵只有一次副作用，同版不同鍵競爭得 200、412，改內容 409。不同操作者同鍵各自記錄，事件不碰撞。 | P 的 rls_role、two_connections、process_restart。最初兩項 merge 查詢用錯 operator 角色遭拒，改用既有 supervisor 後 8 過，未放寬授權。最終 M | 同租戶以交易鎖排序，未測正式吞吐量。 |
| Inbox、outbox 與通知回查 | M01EventConsumer.consume、OutboxPublisher、LegendFlowCorrectionWorker | inbox 寫失敗時投影版本不變。併發只一筆 applied，變更 hash 拒絕。缺序先 retry，補齊後原列變 applied。過期租約先查既有回執，舊 worker 無法完成。競爭更正得 202、409，重啟只查原通知，原版仍為 v1。 | P 的 inbox、outbox、competing_corrections，最終 M | 供應商與 broker 為本地合成，無外部 exactly-once 主張。 |
| 同版獨審、CI、合併與母卡 | supervisor candidate lifecycle | 候選交接後由 Antigravity 獨審，GitHub bus 核對同版 CI 與 merge。 | 最終候選見本卡及 PR | 待驗。保留 FOUNDATION、Windows 操作、真實 LegendFlow、UC-01-A 至 D、W01–W05、operational_acceptance_sha 與 ux_v5_acceptance_report。 |

## 驗證命令

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 0.1.4、PostgreSQL 16.2、Node 22.23.5。仿照 M04 隔離測試使用暫存 Unix socket，套用正式 0001–0005、001_synthetic、M01 001 及本卡 SQL。管理連線只負責 fixture、故障和驗證。應用以 fixture_m01 連線，再切至 longhao_m01。FakeIdentityProvider、FakeEvidenceStore、FakeCustomerSources、FixtureVault、LocalEventBus、LocalLegendFlowCorrectionAdapter 均只用合成資料。未讀環境 DSN、未啟動產品或瀏覽器伺服器。

```bash
export PYTHONPATH=.:apps/api/src
D=tests/modules/customer_identity_application
python3 -m pytest -q "$D/test_ux5_persistent_composition.py" "$D/test_ux5_postgres_repository.py" --tb=short
python3 -m pytest -q -rs --tb=short "$D" # M
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_profile.py qa/test_ux_v4_shell.py qa/test_ux_v5_foundation.py # Q
python3 -m pytest -q -rs --tb=short tests/e2e/ux5_uat/test_profile.py # E
node --test --test-concurrency=2 "$D"/ux5-*.test.mjs # N
npm run typecheck --prefix apps/admin
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 -c 'import sys,pglast; print(len(pglast.parse_sql(open(sys.argv[1]).read())))' database/proposals/ux-v5/profile/customer-identity-persistence.sql
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check 1e18ee78fd9fb03200f274a88034561766178d8d..HEAD
```

實作版 `9cec48bbccd19c4e2c06132660faf38a058aad41` 結果如下。所有下列測試均退出 0，無失敗、無略過。Python 套件各有一則既有 Starlette TestClient 使用 httpx 的棄用警告。

| 範圍 | 結果 |
| --- | --- |
| H、P 及 M | 專項 22 過，其中 P 11、H 11。M 完整 155 過，含上述專項。 |
| Q、E、N | Q 46 過、E 53 過、N 81 過。涵蓋 S00.2、S01.1、S01.2 既有工作來源、讀取、拒絕、失效及更正恢復。TestClient 和離線 DOM，未驗實機。 |
| 型別與契約 | typecheck 通過。共用契約 14 模組、240 operations、407 schemas、64 events。共用 SQL 9 檔 2712 statements。另解析本卡提案 18 statements，實際執行與 RLS 證據見 P。 |
| 文件與公開庫 | 最終提交另執行文件、公開庫及 git diff --check，結果隨候選交接。本卡未執行全平台 release gate。 |
