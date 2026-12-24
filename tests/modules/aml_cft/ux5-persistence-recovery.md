# UX5-AML-DEV-9 受限儲存與恢復

接回 [UX5-AML](../../../project/ux-v5-workpackets/UX5-AML.md) W04、UC-17-C、S17.3 和 W05 的限制保留。起點為 fetch 後的 origin/dev `dac24ebf229b048770623fa69f708bcbf0e7cbbb`，無同分支 PR 或退修。沿用 [DEV-3](ux5-filing-lifecycle.md) 的 `filing.advance`、`AmlCftService._run_command`、提交意圖與回執兩次提交，[DEV-7](ux5-filing-native-entry.md) 的 `plugin.register`、`http.ROUTES` 與逐次授權，以及 [DEV-8](ux5-filing-schema.md) 的受限 FK、RLS、不可變證據與版本。母卡與外部驗收不變。

## 實作前盤點與 data steward 差異

依 database/migrations/0001–0004、database/proposals/M04/001、002 及 [申報 SQL](../../../database/proposals/ux-v5/aml/filing-lifecycle.sql) 逐項核對 repository.StoreState。後三份是提案，尚待編號、回填、授權。以下差異交 steward，沒有變動共用 DDL 或現場角色。

| StoreState 欄位 | 權威表、衍生來源與缺口 |
| --- | --- |
| screenings、screening_request_index | aml.screening 與 kyc.submission 同租戶同客戶連到 application_id。provider 和 provider_request_id 有部分唯一索引。001 補 scope、reason_code、manual_required。仍缺 policy_version text、provider_ref text、restricted_identity_asset_id uuid 同租戶物件 FK、expires_at timestamptz。建議補欄及回填。新 dispatch 在 core.job_lease.checkpoint 用受限原件引用保留請求與結果上下文，不能清掉已結束的 checkpoint。 |
| cases、case_id_by_payment | aml.case_file、case_screening_link、case_evidence_link、case_payment_referral。application_id 由篩檢或轉介反查，opened_at 對應 created_at。maker 從承辦與動作重建。core.legal_hold 是只讀保全權威，寫入由 M14 負責。restricted_notes_ciphertext 舊密文不可覆蓋。歷史孤案需回填同租戶 application_id FK。 |
| case_actions | aml.case_action 的 restricted_detail_ciphertext 需受控加解密，保存理由、note、證據清單、期限、覆核人。歷史無內容不得虛構。 |
| filings、filing_receipts | aml.filing_revision、filing_evidence、filing_decision、filing_intent、filing_receipt。由最後一表按租戶、通路、回執號查重。core.object_asset 僅有 metadata，全文、資格與原回執須由受限物件端供應。禁止以預覽或歷史 action 代替。 |
| declarations、declaration_by_application、read_grants | 001 的 aml.declaration_receipt 與 case_read_grant，以 tenant/application 唯一鍵、case/auditor/期限還原。 |
| clearances、clearance_by_application | aml.business_clearance 逐筆新增，依 application、version 取序。建議同租戶同申請版本唯一約束。過期回呼的 valid_until 早於 decided_at 與 0001 CHECK 衝突，需允許 expired 的歷史期限或另列實際期限，不可偽造核決日。 |
| audit_events | core.audit_event 只准 INSERT。映射 restricted_aml、必要 resource_id、outcome、event_hash。跨事件 prior_hash 需平台提供受限鏈結函式，不能擴大 M04 讀取權。 |
| outbox、inbox | core.outbox 限 producer M04，core.inbox 限 consumer M04。後者須保留 envelope 的 aggregate_type/version、schema_version。outbox 重驅理由由 audit 留存，無獨立 redrive_reason 欄。 |
| idempotency | core.idempotency_record 共用區僅放受限結果定位，按租戶、人員、操作、鍵查回。filing_intent 的 key_sha256、request_sha256 在一般 TTL 後仍需可查原。 |
| jobs | core.job_lease 的 M04 專屬 job_key、worker_id、lease_until、fence_token、checkpoint。建議 steward 限制共用可靠性表按模組讀寫並核定保留期限。 |
| automation_runs | 無對應表。建議 aml.automation_run，以 (tenant_id,id) 主鍵、同租戶 case FK、capability、model/prompt/ruleset_version、source_refs、input_sha256、draft_asset_id、status、created_at、強制 RLS 與不可改寫。automation.py 不在本卡，正式摘要未啟用。 |

另需 Build steward 將 requirements-dev.txt 的 psycopg[binary] 納入正式 API 與 worker 安裝。正式 KMS、不可變物件與核定保留政策、M04 專用連線、有效 actor、資格、外部通路與 BIZ-AML-01 均未以合成測試代行。

## 實作範圍與限制

- [repository.py](../../../apps/api/src/modules/aml_cft/repository.py) 定義 Scope、Repository、RestrictedArchive 和 configured_repository。[plugin.py](../../../apps/api/src/modules/aml_cft/plugin.py) 由受信組裝端取得 AmlAdapters。正式設定只建 [PostgresRepository](../../../apps/api/src/modules/aml_cft/postgres_repository.py)，缺 DSN、archive、必要 ports、權限、RLS 或表時不掛載。平台 discovery 捕捉例外並標示 broken，readiness 503，未改共用進程的退出行為。開發環境的 SyntheticWorld／SyntheticAuthenticator 及 test fixture 保留記憶體測試。只要指定 PG 組態，失敗就拒絕。
- [service.py](../../../apps/api/src/modules/aml_cft/service.py) 每次從 ActorContext 帶入租戶，原生申報路徑沿用 DEV-7。_run_command 傳入人員、操作、鍵及申報案件。_Unit.load_filings 按證據順序重建原稿及各版決定，核對原件與摘要。load_command 依寫入時的版本重建原回應，提交時另核對不可改寫的意圖。_Unit.flush 在同次交易寫入關聯、案件、冪等、稽核及事件。核心表只放定位或合約最小摘要。正式通路仍由原有 BIZ-AML-01 防護關閉。
- _run 每次用新連線、交易內角色和租戶，採租戶級交易 advisory lock 保護首次寫入與序號。案件列 FOR UPDATE，UPDATE 附 tenant、id、舊版，再比對 touch_version 回傳。此版會序列化同租戶操作。一般案件清單與部分 worker 仍載入租戶內多筆領域狀態，未做吞吐量驗收。申報內容限目的案件，拒絕稽核、一般狀態及 outbox 不載入申報原件。受限物件由 archive 預寫，DB 回滾後無已提交的物件引用，物件端孤件仍需對帳。
- [worker 組裝](../../../workers/tasks/aml_cft/__init__.py)、[consumer.py](../../../workers/tasks/aml_cft/consumer.py) 與 [tasks.py](../../../workers/tasks/aml_cft/tasks.py) 共用正式 repository。訂閱綁定租戶，租約每輪有獨立識別，發送後儲存錯誤不當作 provider timeout。重跑與核對方式見 [RUNBOOK](../../../workers/tasks/aml_cft/RUNBOOK.md)。
- 未改路由、OpenAPI、事件、UI、CI、共用 migration 或正式權限。中央 filing 契約仍循 DEV-7 提案。既有無 checkpoint 的已結束篩檢僅能恢復表內欄位，待派送但缺上下文、未掛申請案件、缺歷史動作密文等會拒絕相關操作。保全只讀，automation_runs、舊 notes 解密、過期回呼 CHECK 差異、跨筆稽核鏈、正式金鑰與對外驗證仍待上述 steward 或母卡。沒有宣告全案歷史還原或正式上線。

## 可重現證據

實跑程式及測試版 `b95fa002aea63b982c2bd3dcff7a62944bbd95a8`，其後僅補操作手冊及本紀錄。最終完整 head 由本卡 handoff 和 PR 本文記錄，請比對 PR head、遠端分支與 candidate_sha。下列 P、R、V 在指定工作樹根目錄，使用 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 0.1.4、PostgreSQL 16.2。

```bash
export PYTHONPATH=.:apps/api/src
p=tests/modules/aml_cft/test_ux5_persistence_recovery.py
# P
python3 -m pytest -q -rs --tb=short "$p"
# R（含 P）
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_aml.py tests/modules/aml_cft --durations=5
# V
python3 tests/modules/aml_cft/verify_filing_schema.py
python3 scripts/validate_sql.py
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
```

[專項測試](test_ux5_persistence_recovery.py) 自建暫存 Unix socket 叢集，依序套用正式 migration、001_synthetic.sql 及三份原提案。臨時管理連線僅負責 fixture、故障、驗證及測試角色。應用以 fixture_m04 非特權登入，SET LOCAL ROLE longhao_m04。Channel、Archive、身份與其他外部 ports 為合成。多程序採 spawn，僅共用隔離 PG 與合成物件端。未啟動產品、瀏覽器、預覽或 Compose。

| 驗收或觸發 | 依據與驗證結果 | 未驗或限制 |
| --- | --- | --- |
| 正式設定與啟動拒絕 | 基線產品碼加 `cf6b0e362fa5d6370a9c877058792acd16d8433a` 的 P，1 敗 exit 1，只報拒假件。改後 P 的 production_requires_explicit_postgres 明示 DSN。real_roles_native_plugin_and_missing_storage 拒 migration 帳號、其他模組、缺 archive、撤銷 INSERT，原生 TestClient 載入同案回執，替換原件 503。 | 正式宿主需提供可信 ports。未使用正式憑證或連線。 |
| 原鍵重播與歷史 | `49fec71275412aefbfbf89e7dac2c38960d9a5ed` 套用 df243b66 的 P，1 過 1 敗 exit 1。讀全部欄位遇 infinity 轉換失敗。_Unit.load_command 只讀必要欄位，`df243b66c6134c5533f7dedbecc18af565251478` 的 P 2 過 exit 0。最終 persistent_chain 另驗舊稿回放、新鍵舊版、撤權及錯誤收據定位。 | 一般收據目前不自動清除，TTL 由隔離 admin 模擬。 |
| 提交前後程序退出 | P 的 restart_before_remote_acceptance 在原意圖提交後退出 71，未送件，重啟只 lookup 並留 202。restart_after_remote_acceptance 在合成收件後退出 72，移除一般提交收據後再開獨立程序核對原意圖、逐字全文、理由、原回執。補正保留舊版，總計 submit 1、lookup 1。 | 無真實申報、簽章驗證或人工收件。 |
| 兩段交易原子性 | P 的 fault_at_commit 兩例用拋棄叢集 deferred constraint trigger 於 outbox 寫完後中斷 commit。意圖失敗停 v3，意圖與回執 0/0，成功稽核、事件及冪等各 2。回執失敗停 v4，1/0，各 3。復原均 v5，1/1，各 4。計數排除建案、讀取和拒絕稽核。 | 故障只注入隔離測試 DB。 |
| 版本、角色及租戶 | P 的 two_processes_compete 用 barrier 同版寫不同稿，1 勝、1 個 StaleVersionError，重播不重寫。原生 GET 有權 200、sales 403、異租戶 404。待查的跨租戶與撤權讀寫皆拒絕，不額外聯絡通路。RLS 本租戶見 1 筆、異租戶 0 筆、跨租戶寫及 M10 讀拒絕。 | 未更動正式帳號。 |
| 其他資料與 worker | P 的 other_state_and_worker_recovery、declaration_has_its_own_cas_and_receipt 核對篩檢、異人覆核、案件證據順序、授權、轉介、保全、clearance、聲明更新重播、6 筆事件發送、M07 不動、inbox gap 恢復及去重。 | 未驗真 broker、KMS 或歷史回填。 |
| 既有內稽流程回歸 | 首輪 R 移除 --durations=5 並加 `--ignore="$p"`，131 過 1 敗 exit 1。46ec2589 起 grant_case_read 多算一次既有 fixture 稽核。改由 PG 新增授權同交易記錄，保留既有 fixture 行為。`8fc47ee2ce9af9e2a04fdef619ebd623511aaa6a` 跑 P 加 test_ux5_filing_http.py 並以 `-k 'case_and_time_boxed or persistent_chain'`，2 過、15 未選、exit 0。 | 其他回歸見 R。 |
| SQL 與共用契約 V | 各 exit 0。DEV-8 驗證器回報 PG 160002、34 個預期 SQLSTATE、RLS 及回滾 PASS。SQL 語法 7 檔 2600 敘述，240 operations、407 schemas、64 event contracts。文件追溯、公開倉庫定向檢查通過。 | 非全域安全或外部驗收。 |
| 模組與 PG 回歸 R | `b95fa002aea63b982c2bd3dcff7a62944bbd95a8` 執行 286.46 秒，142 過、0 敗、0 略過，exit 0。含 P 的十項與 QA UX4 四項。唯一警告是 Starlette TestClient 使用 httpx 的棄用提示。 | 未執行瀏覽器或完整平台 E2E，無 UI 改動。 |
| 同版交接 | 原分支 `codex/ux5-aml-dev-9` 交 Antigravity。以 `git diff --exit-code b95fa002aea63b982c2bd3dcff7a62944bbd95a8 HEAD -- apps/api/src/modules/aml_cft 'workers/tasks/aml_cft/*.py' tests/modules/aml_cft/test_ux5_persistence_recovery.py` 核對實跑內容。 | 同候選獨審及 CI 待原生佇列回寫。合併後由 UX5-AML 接回 W04 與 W05。未改母卡、未宣告已合併或外部驗收。 |
