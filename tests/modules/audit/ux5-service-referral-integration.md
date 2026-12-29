# UX5-SERVICE-DEV-22 服務案件轉介整合驗證

本卡接回 UX5-SERVICE 的 UC-14-D 第 6 步、`tests/modules/service_cases/ux5-service-difference-table.md` 第 33、90、101 行及 UX5-AUDIT 的 UC-20-B／C。依據為 `database/proposals/ux-v5/audit/service-referral-contract.md` 第 2 至 8 節。這是供 Claude 獨立審查的工程交付。共用檔僅交補丁，主線尚未套用。母卡的管理守衛、舊 CI、新候選獨審與正式驗收均另行保留。

## 版本與邊界

- 基準 `origin/dev` 為 PR #713 的 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a`。該版有 `ServiceReferralService` 及 37 項領域測試，正式宿主查詢轉介清單和案件摘要均為 404，尚無轉介事件登錄。原有收件、人工判定、即時缺失讀取與命令匯流排繼續使用。
- 先以 `git diff --name-status eae02b94...5ed0c694` 比對 `codex2/ux5-service` 的 `5ed0c694eec6497be54cf2bb48094f27c3968a43`。原候選 16 個差異檔涵蓋兩組服務畫面、畫面測試、驗收工具和差異表，均未搬入本分支。下列疊合驗證只在暫存副本覆蓋其服務元件和對應測試。
- 實作檢查點 `1e828b313dfabb1ee513f8fa8dca194951a5440a`，後續交付文件隨分支 `codex/ux5-service-dev-22` 一起提交。最終候選完整 SHA 由 PR head 和本卡 `CANDIDATE_SHA` 對照，與測試基準、合併 SHA 分列。
- 可直接合併的差異僅有 `apps/api/src/modules/audit/{http,service,service_referral,repository,postgres_repository}.py`、`apps/admin/src/features/audit/{api.ts,Workbench.tsx,Plan.tsx,ServiceReferralPanel.tsx,audit.css}`、`tests/modules/audit/{test_ux5_service_referral.py,test_ux5_service_referral_integration.py,ux5-service-referral-integration.test.mjs,ux5-service-referral-integration.md}` 及下列 SQL 提案和補丁。原卡和外部專案均未改寫。

## 逐項核對

| 觸發情境與驗收項 | 原始碼與修正位置 | 重現及驗證 | 仍須核對 |
| --- | --- | --- | --- |
| PR #713 僅有領域命令，HTTP 404 | `audit/http.py:register` 與 `AuditService.connect_service_cases` 在原宿主使用同一 M13 實例。僅共用事件契約到位後註冊 7 個內稽操作 | A 的 `test_mounted_routes` 驗證查詢案件、接收、列表、明細、接受、不接受與缺失反查。收件首筆 201，重播 200，ETag、If-Match、冪等及 401／403／404／409／412／422／428 分流。A 的 `test_failures_and_recovery` 驗證停用、失敗、重試與遮罩 | 合併補丁後再驗證正式供應商 |
| 轉交沒有事件級佐證、歷史版本不明、曾產生衍生識別碼 | `SlaEvent.to_api`、`escalate_service_case`、`reopen_service_case` 及 `get_audit_referral_events`。內稽依本人、租戶及用途取得必要事件欄位，案件一般回應不增加佐證權限 | A 的真實轉交、重開、連續轉交、原事件證據與目標佇列衝突案例。未提供版本保留 null，不拿觀測版本或最新交接資產回填。缺 ID、舊來源型別及缺遮罩旗標拒收。來源故障保留既有轉介，候選為 null，不能宣稱沒有缺失 | 歷史資料須先依下節清點 |
| 新事件導致既有消費端拒收，或異動財務狀態 | `workers/tasks/service_referral_events.py` 驗證事件契約，M13 相容舊轉交通知，M14 只確認觀察通知。`audit.service_referral_changed` 與原命令同交易送出，無調查文字 | `e81271a4` 的年度回顧、退款、顧問答覆 3 案全失敗。將通知存入財務 inbox 的中間試驗仍有 1 敗，改成唯讀通知後 3 過。A 驗證新舊格式並拒絕半套識別欄位。重送不自動產生轉介 | 外部訊息系統沒有上線 |
| 服務人員回讀、越權與敏感欄位 | 方案 A 的 `get_audit_referral_status` 先執行原 `get_service_case` 案件權限，再呼叫 `neutral_status`。白名單不含調查、理由、資產、判定人、計畫與缺失 ID，細部進度暫為 null | A 驗證已授權者、未指派專員、停用及跨租戶身分。服務人員無法開啟內稽 API，內稽角色不因轉介而擁有完整案件存取權 | 具名治理決議前保留中性資訊 |
| 原缺失即時狀態與畫面恢復 | `Workbench.tsx`、`ServiceReferralPanel.tsx`、`Plan.tsx` 搭配原 `CommandAttempts`，按本頁計畫讀取未結案缺失，服務側只呼叫案件摘要 | A 的領域測試含多案同一缺失、展延、改善、退回、複查與結案，重播仍呼叫 `AuditService.read_plan`。React 互動含待查恢復、收件、受限不接受、接受遺失回應同鍵重送、反查、競爭保留草稿、切換身分與撤權清除 | DOM 使用實際 React 與行程內 HTTP。沒有啟動瀏覽器伺服器 |
| 多連線、重啟與識別碼切換 | `PostgresRepository.execute`、`Transaction.execute_referral`、`verified_aliases` 及 `save_referral` 延用原 receipt 鎖、計畫鎖和 CAS。`core.idempotency_record` 是正式回執表。每次決策同交易寫歷程、稽核與 outbox | A 離線套用正式編號 migration 及 M13 提案，查核強制 RLS 旗標與 12 項拒絕。`test_postgres_restart` 使用兩條連線競爭收件與判定、提交故障回滾、子行程重播及舊資料對照 | VM 略過多連線，須以同 SHA 的 hosted 執行結果驗收。離線檢查無法證明並行與 RLS 可見性 |
| 同候選 CI、獨審及外部驗收 | 依協作規範第 0.7 節的 owner → Claude → candidate lifecycle 辦理 | 檢查命令與實跑數見下節。初輪未有 Claude 退修項，後續同卡按觸發情境逐項追加 | 快速與完整 CI、審查結論依同 SHA 機器紀錄。母卡外部驗收另計 |

## Claude 首輪退修與接回

原候選 [PR #722](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/722) `693ceeb0de783a56b0cf961d45e09fa7291c0aba` 保留。此次依派工從該提交接續在 `codex2/ux5-service-dev-22`，F1 檢查點 `d65a39fb4e8fa6fdfbc55edd6ee2fe461068b82b`，F2 及完整程式檢查點 `aebc69139db5d56937431f76c37a1309b13f82e6`。候選包含本文件，完整 SHA 以本卡交審及新 PR head 核對。原母卡與共用接線仍待接回。

| 觸發與來源 | 定位與修正 | 重現與驗證 | 未驗項 |
| --- | --- | --- | --- |
| F1 內稽查閱轉交或重開事件後服務統計失效 | 補丁內 `analytics/module_facts.py:M13_READ_ONLY_AUDIT_ACTIONS` 增列 `get_audit_referral_events`。保留 M13 用途授權及成功稽核。兩個回歸案例均列入 `test_isolated_host` 必跑清單 | 舊候選套補丁後，首次查閱令 assigned v2、reopened v5 均退成 `(1, None, None, None)`，兩案失敗。F1 後兩案通過。每次查閱、收件、同鍵重送均新增本人同案同版本成功紀錄，重建結果、客訴率及首次解決率的完整 Dataset 不變。重開案另核對首次解決樣本的案件狀態與分類 | 指標對外開放仍屬分析模組 |
| F2 不存在或他租戶的 accept／reject | `ServiceReferralService._execute_triage_command` 在授權及命令匯流排版本檢查後，僅遇 stale 時以當前租戶重查，查無則依契約 §4.3 回 404。保留同租戶既有資料的 412 和冪等衝突 409 | F1 後正式 ASGI 舊判定以 If-Match 1 跨租戶接受回 412，嚴格斷言失敗。F2 後兩種目標乘兩種動作皆回 `404 AUDIT_SERVICE_REFERRAL_NOT_FOUND`，領域跨租戶零異動與版本拒絕通過 | 本機以記憶體宿主驗證，PG16 另驗 |

分類讀取端核對涵蓋 `_inspect_annual_review_corrections` 與 `_reconstruct_m13_case_at_cutoff` 共用的唯讀集合。互動、發送、履約、年度回顧及首次解決的其他稽核索引只選指定異動。分析以轉交通知交叉核對版本，重開由原命令及 SLA 證據重建。M13 消費轉交，M14 消費轉交與重開，均由 `test_notice_consumers` 檢查新版、缺遮罩及舊版轉交。查閱本身沒有新增通知。

依下方 A 建立隔離副本，以 Python 3.12.3、pytest 9.2.0 執行。舊版重現僅覆蓋新版測試檔。以下使用 `export PYTHONPATH=.:apps/api/src`。

- `python3 -m pytest -q --tb=short tests/modules/audit/test_ux5_service_referral.py -k preserve_service_metrics`，舊版退出 1，F1 退出 0。
- `python3 -m pytest -q --tb=short tests/modules/audit/test_ux5_service_referral_integration.py::test_mounted_routes`，F2 前退出 1。追加 `tests/modules/audit/test_ux5_service_referral.py -k 'mounted_routes or cross_tenant_auditor or stale_version'`，F2 後 3 過，退出 0。
- `python3 -m pytest -q --tb=short tests/modules/analytics -k 'm13 or complaint or first_contact or fcr'`，5 過、2 預期失敗、394 未選，退出 0。G12a／G12b 的既有 strict xfail 涉及預設 v4 指標清單，不計通過。
- 補丁在本分支及 `origin/dev` 的 `7bc0bb7529976f23c37b344bb8d3582cda8e5991` 乾淨副本均通過 `git apply --check`。本輪未更動 SQL、畫面或事件契約。未重跑全平台套件、瀏覽器或真實供應商驗收，原候選 CI 不沿用。
- 在 `aebc6913` 執行 A 的封裝命令加 `-rs`，退出 0。外層 1 過，隔離內層 45 過、1 略過，含上述兩個必跑統計案例、ASGI、通知消費、React DOM、migration 位元組比對與 PG16 清單。僅 `test_postgres_restart` 限 hosted，待新候選完整 CI。

## 可重跑檢查

使用合成身分、測試物件庫、身分目錄及其他外部依賴。命令、ASGI、React、資料表和 repository 均使用專案實作。Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、離線 PostgreSQL 16.2、Node 22.23.5。以下通過項目退出碼均為 0。

**A　隔離副本**。從本卡已提交的 HEAD 執行，`apps/admin/node_modules` 須有既有相依。第一條封裝命令自行建立暫存目錄並核對補丁及測試結果，後續是直接檢查副本時的命令。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -s --tb=short tests/modules/audit/test_ux5_service_referral_integration.py
root=$PWD
host=$(mktemp -d)
git archive HEAD | tar -xf - -C "$host"
cd "$host"
patch=project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch
git apply --check "$patch" && git apply "$patch"
cmp database/migrations/0011_audit_service_referral.sql database/proposals/ux-v5/audit/service-referral-integration.sql
ln -s "$(readlink -f "$root/apps/admin/node_modules")" apps/admin/node_modules
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/check_contract_generator_parity.py
python3 -m pytest -q -rs --tb=short tests/modules/audit/test_ux5_service_referral_integration.py tests/modules/audit/test_ux5_service_referral.py tests/modules/audit/test_ux5_service_referral_postgres.py tests/modules/audit/test_ux5_population_schema.py::test_numbered_audit_tables_and_tenant_keys
node --test --test-concurrency=1 tests/modules/audit/ux5-*.test.mjs
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --noEmit --tsBuildInfoFile "$host/app.tsbuildinfo")
(cd apps/admin && node --test tests/service-workspace.test.mjs)
```

- `1e828b31` 副本的 Python 合計 43 過、0 敗、1 略過，含原領域 37、ASGI 2、事件消費 1、migration 權限 1、React 對 ASGI 1、租戶外鍵 1。最後一項在封裝指令外執行。`test_postgres_restart` 限授權 hosted runner。直接執行 Node 測試 254 過、0 敗、0 略過，與 Python 的畫面測試有交集。TypeScript 通過。
- 基準服務畫面 27 過、0 略過。另建相同副本，在套補丁前由 `git archive 5ed0c694 apps/admin/src/features/service apps/admin/src/features/service_cases apps/admin/tests/service-workspace.test.mjs` 疊合原候選。在此版本 TypeScript 通過、服務畫面 29 過、0 略過，`test_mounted_dom` 1 過。這是元件與 HTTP 互動證據，不是瀏覽器驗收。
- 原補丁 `e81271a4` 新增操作未登記 UAT，舊外鍵盤點不認識 3 張表，兩項退出碼 1。`a8b75310` 起已補登並保留逐表檢驗。`1e828b31` 通過 366 操作追溯、260 驗收案例定義、715 schemas、84 事件、666 正向與 676 反向契約案例、15 SQL 檔案共 2832 陳述、生成器一致性。契約檢查沒有執行業務 UAT。
- `python3 scripts/check_public_repository.py` 在 worker 因預掛的未追蹤絕對符號連結 `apps/admin/node_modules` 退出 1。保留原連結，使用 `git archive HEAD` 的乾淨暫存副本，在加入相依前執行 `git init -q`、`git add -f -- .` 與同一檢查，2716 個檔案通過。`git diff --check eae02b94..HEAD`、`git apply --check` 通過。

**B　模組回歸**。不把外層封裝、內層案例與畫面重跑次數重複相加。

- 套補丁副本執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/service_cases --ignore=tests/modules/service_cases/test_ux5_persistence_recovery.py`。舊補丁 `e81271a4` 退出 1，344 過、15 敗、11 個 setup／teardown 錯誤，指向通知投遞失敗。最新消費端 `a8b75310` 重跑 363 過、0 敗、0 錯誤、0 略過。指定排除原服務 PostgreSQL 復原檔，VM 不啟動服務。
- 未套補丁工作樹執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/audit qa/test_ux_v4_audit.py`。此組在 `a8b75310` 啟動，期間提交 `1e828b31`，365 過、0 敗、21 略過，含 7 個 hosted PG／RLS 案例。最終實作另用上述 A 的乾淨副本核對。原領域內的 14 個 M13 相依案例在未套補丁時略過，全部由 A 在套補丁後再次執行。
- 多連線驗證須由同分支正式 `ci.yml` 的 `contracts-and-documentation` 執行 `python scripts/run_module_tests.py qa`。外層 `test_isolated_host` 讀取子測試 JUnit，在 hosted 執行時 `test_postgres_restart` 未執行或略過即失敗。正式 M13 與 M14 PostgreSQL 連線採各自非特權角色，故障注入使用原 `recovery.cluster`。不要在本 VM 啟動資料庫、預覽、產品或瀏覽器伺服器。

### 首輪 CI 發現與修復

[PR #722](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/722) 初稿 `6ea7e11c464efc299505a791dd12183d94eaac5c` 的 [hosted 執行 52453275310](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52453275310/job/162264276081) 在 UX5 畫面測試中跑完隔離套件 43 過、0 略，含雙連線、回滾、子行程重啟與舊新事件 ID 重播。該 job 的離線清單測試另以退出碼 1 報告整合檔直接引用儲存測試工具而未列入 PG16 清單。舊 SHA 不作為新候選的 CI 結論。

- 最小重現為 `python3 -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py::test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests`，初稿 1 敗。
- `1e119b1dc7500dfc268ba6af7dbb0606bcda004d` 將需要新 migration 的兩個 PostgreSQL 案例獨立放進共用補丁並同步登記。純 HTTP 與 DOM 從 QA 正式 API 建立缺失，不引入儲存測試依賴。保留 CI 原檢查和全部原案例。隔離套件也會驗證套補丁後的 PG16 清單。hosted 要求兩個儲存案例都執行。
- 將上述最小重現與 A 的封裝指令一起重跑，外層 2 過、0 略。隔離副本內層 43 過、0 敗、1 略，增加清單核對，僅多連線限 hosted。新候選完整 CI 與快檢分別依 PR 和 task 的同 SHA 執行紀錄核對。

## 補丁及回退

`project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch` 相對上述 `eae02b94`。須先使用本卡提交的稽核碼及測試，在乾淨隔離副本套用一次。共 31 個路徑，括號內各項為同目錄下的獨立檔案。

- `api/{build_contracts.py,openapi.yaml,operation-catalog.json,schema-index.json}`、`config/rbac-matrix.csv`、`mocks/fixtures.json`、`qa/test-catalog.json`。補登 8 操作驗收案例，保留 `NOT_RUN`。
- `events/registry.json`、`events/examples/{support.case_escalated,support.case_reopened,audit.service_referral_changed}.v1.json`、`events/schemas/{support.case_escalated,support.case_reopened,audit.service_referral_changed}.v1.schema.json`。
- `apps/api/src/modules/analytics/module_facts.py` 由分析模組持有者隨 M13 來源讀取一起接回，避免把稽核查閱視為案件異動。
- `apps/api/src/modules/service_cases/{case_context,domain,http,plugin,postgres_repository,service}.py`、`workers/tasks/{service_cases/consumer.py,finance_control/consumer.py,service_referral_events.py}`。新增通知不代表人工已接收。舊版轉交通知可讀，不能靠 outbox 的 event_id 推算服務事件 ID。升級時先部署相容消費端。
- `apps/admin/src/features/service/{CaseContext.tsx,ServiceFulfillmentWorkbench.tsx,api.ts}`。原案件權限和共用選單保持不變。
- `database/migrations/0011_audit_service_referral.sql` 與 `tests/modules/audit/test_ux5_population_schema.py`。前者逐位元組等於 `database/proposals/ux-v5/audit/service-referral-integration.sql`，只安裝一份。後者明列新增表與不同的租戶外鍵，保留既有表檢查。正式編號由資料庫 steward 確認。
- `tests/modules/audit/test_ux5_service_referral_postgres.py` 和 `.github/workflows/ci.yml`。僅在補丁內新增依賴共用資料表的儲存套件，並在 PG16 的 TARGETS 增列該套件一行。資料庫及 CI 持有者需一併套用。

### 資料核對與切換

1. 基準編號 migration 未包含這三張轉介表，PR #713 的記憶體紀錄無法代表部署環境。停用收件寫入，按租戶盤點既有轉介、原始快照、兩次歷程、回執與來源。備份並核對各筆來源指紋，對既有客製表或無法證明來源的資料停止切換。沒有查閱正式客戶資料。
2. 從乾淨基準依序執行編號 migration，保留 M13 `database/proposals/ux-v5/service/persistence.sql` 的宿主相依。新欄位 `support.sla_event.case_version` 允許 null。先以受控方式載入可驗證的歷史資料，保留舊 ID、首次觀測值、原始指紋、判定與歷程。
3. 每筆 `derived_query_shim` 必須取得同租戶權威原件與正式 `SlaEvent.id` 的逐筆對照。離線管理者將簽核後的對照物件存為同租戶 internal 資產，內容為 `tenant_id, case_id, referral_id, legacy_id, legacy_fingerprint, alias_source_event_id, official_fingerprint` 組成的 JSON 物件，依 `population.digest` 核對 SHA-256。以該資產 ID 寫入 `internal_audit.service_referral_event_alias`。執行角色無權新增或修改對照。禁止用時間、案件名稱、同名人員或現況猜測配對。
4. 按租戶核對舊資料數與對照數相等、無重複、無正式 ID 碰撞、指紋及證明一致。`verified_aliases` 有缺口即擋收件並回待查。以舊新 ID 重播同一請求與新鍵，核對同一 referral_id、初始回執與完整歷程，再開放新件。衍生識別碼產生入口已移除，歷史別名永久保留。沒有正式資料盤點或生產切換聲明。
5. 回退先停用新增路由和命令，保留支援新格式的讀取端，保留所有轉介表、別名、回執、稽核與 outbox。正式部署仍須非特權 RLS 角色、可信 `AuditConfig` 和 M13 adapters、物件保存、雜湊鏈、身分與供應商驗證。重大性門檻、改善期限及治理通報均為 TBD。契約義務來源屬 UX5-SUBSCRIPTION，`operational_acceptance_sha`、`ux_v5_acceptance_report` 屬 UX5-UAT。
