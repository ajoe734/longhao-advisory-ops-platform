# UX5-AML-DEV-10｜M04 正式資料庫與恢復

接回 [UX5-AML](../../../project/ux-v5-workpackets/UX5-AML.md) W03、W04、W05 的 S17.2／S17.3 儲存，對應 PR #323 `260042368d5d516d5e514089d90e923645e75b72` G20-02。起點 origin/dev `d0fbb4aeed51b87c3357f54eef3190107aad83c9`，包含 #318／DEV-9 `41d531f62959ae2294787298037381fa9c215176`，保留[原判準](ux5-persistence-recovery.md)。未變動母卡、API、事件、畫面、外部專案或正式環境。

## 修改與依據

- [0005](../../../database/migrations/0005_aml_cft.sql) 納入 M04/001 的查核、關聯、聲明與單案授權，002 的例外狀態與付款轉介，以及 filing-lifecycle 的五表、原件檢查、異人核決、證據順序、補正 FK、不可變與 RLS。授權僅給 M04 必要操作。舊 migration 和提案未改。升級及缺件查詢見 [migration-operations](../../../database/migration-operations.md#7-m04-0005) 和 [README](../../../database/README.md)。
- [PostgresRepository](../../../apps/api/src/modules/aml_cft/postgres_repository.py) 的 _check_schema、_Unit.load_screenings/save_screenings、load_cases/save_cases、load/flush 及 save_reliability 對應 [catalog](../../../database/catalog.json) 與 [字典](../../../database/data-dictionary.md)。派送上下文和新欄位互核。案件歸屬經原查核、KYC 與同客戶申請驗證，轉介由原款項 port 提供申請。清除歷史以租戶、申請、版本唯一。過期判定保留真實期限。摘要只存 untrusted_draft 及受限原件參照。
- [build_schema](../../../database/tools/build_schema.py) 核對凍結 SQL 並生成 101 表、1380 欄。新增表的複合約束取自 0005 AST。[verify_database](../../../database/tools/verify_database.py) 在一般 server 跑 [003](../../../database/tests/003_aml_cft.sql)。[P](test_ux5_persistence_recovery.py) 移除額外 proposal 與補權，保留所有原測試。[U](test_ux5_aml_migration.py) 用同一 fixture 增測。每次只用臨時 Unix socket 的合成 PG16.2。archive、通路、身分與外部 ports 為替身。

## 實跑命令與證據

根目錄執行。R 啟動時的正式 SQL、repository、P、U 版 `0cd50009a2dabcbdeb74c91f663906c5f09d7834`。其後 `7511932cffc97717c96815239f9cac4938b8cd97` 更新字典描述與分類，無 runtime 變更。U 的升級測試於 `bb15ea4406e27be46050509c47562cfd5ba5c039` 增加人員與兩筆稽核斷言，另行重跑 U。PR head、遠端及 handoff 的完整 SHA 須相同。核對執行版本可用 `git diff --exit-code bb15ea44 HEAD -- database/migrations database/tests database/tools/verify_database.py apps/api/src/modules/aml_cft 'tests/modules/aml_cft/*.py'`。

```bash
export PYTHONPATH=.:apps/api/src
p=tests/modules/aml_cft
# B
python3 -m pytest -q "$p/test_ux5_persistence_recovery.py" -k persistent_chain --tb=short
# P
python3 -m pytest -q "$p/test_ux5_persistence_recovery.py" -x --tb=short
# U
python3 -m pytest -q -s --tb=short "$p/test_ux5_aml_migration.py" -k 'upgrade or catalog'
# R
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_aml.py tests/modules/aml_cft --durations=5
# V
python3 database/tools/build_schema.py
git diff --exit-code -- database/catalog.json database/data-dictionary.md
python3 database/tools/verify_database.py --standalone
python3 database/tools/verify_database.py --ephemeral
python3 tests/modules/aml_cft/verify_filing_schema.py
python3 scripts/validate_sql.py
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
```

| 觸發／驗收 | 前後結果與原件 | 邊界 |
|---|---|---|
| 正式 DDL 啟動與原回執 | B 在起點只換 P 的正式 fixture，1 敗、9 未選、exit 1，_open → _service → PostgresRepository 無法啟動。加入 0005 與 repository 映射後 P 首輪 10 過、exit 0。persistent_chain 從 draft 到 accepted v5，重播原鍵不再提交。 | 無正式 provider |
| 程序中斷與原子性 | P 的 restart_before/after_remote_acceptance 子程序退出 71／72。前者只 lookup，後者 submit、lookup 各一次，移除一般 TTL 收據後沿原意圖查回並補正。fault_at_commit 兩階段回滾至 v3／v4，檢查 audit、outbox、冪等、意圖、回執，恢復至 v5。two_processes_compete 同版只允許一勝。 | 物件預寫孤件需另對帳 |
| 權限與租戶 | P 的 real_roles_native_plugin 以 fixture_m04 非特權登入。原生 GET /api/v1/aml/cases/{id}/filing aml_officer 200、sales 403、異租戶 404、替換原件 503。M10 及跨租戶寫拒絕。other_state_and_worker_recovery 驗限時內稽、保全、原付款、例外，以及 inbox/outbox。 | 未操作瀏覽器或正式帳戶 |
| 舊版升級與回復 | U 的 upgrade_interrupted_then_retry 在 0004 加合成舊資料，讀鎖觸發 5 秒等鎖逾時，ROLLBACK 保留風險及版本。重試 0.650 秒，原密文、時間、版本保留。缺查核上下文、動作與回執原件列三項缺口，詳情拒讀，零合成回執。首輪 U 去掉 -k，4 過 1 敗 exit 1，重套先報缺舊約束。新增 55000 前置檢查。初版缺測試人員會使稽核 FK 失敗，不能單靠拒讀作證。補齊後 U 2 過、3 未選、exit 0。拒讀詳情及查得空申報歷史共兩筆稽核。 | 未做容量、WAL、備份 PITR 演練 |
| 正常與逾期 | U 的 clearance_history_and_checkpoint 走 start → worker → receive。舊 CHECK 只接受未來期限，新版 1 天樣本 approved，181 天 expired 且人工覆核，原期限與前版保留，非 expired 倒填仍被 003 拒絕。改 provider_ref 後讀取拒絕。 | 效期沿用既有 service 規則 |
| 退回與稽核鏈 | U 的 return_replay_and_chain 用 aml_officer 製稿、aml_supervisor 退回，重播同鍵、重開新稿，保留原理由、零 submit。逐筆由 core.audit_event 重算 canonical_hash，核對 prior_hash 與 aml.audit_link，M04 未增加共用 audit SELECT。 | 0005 以前不虛構鏈結，正式封存驗證交平台 |
| 摘要與字典 | U 的 scoped_summary_storage_and_catalog 綁定 Scope(T, automation, case) 呼叫 CaseSummaryAutomationService，重開 repository 讀回原草稿，異租戶不可見。逐欄比對 PG 的名稱、型別與必填性。 | 測試為既有無 scope 的 assistant 綁定參數。正式宿主尚須傳入可信範圍，未啟用摘要服務 |
| 資料庫與契約 | V 的 standalone 52、一般 server 52+12+10 共 74，含 RLS 與持久化事件檢查。另跑 DEV-8 原提案 34 個預期 SQLSTATE。SQL 語法 9 檔 2712 敘述。契約 240 operations、407 schemas、64 events，以上各 exit 0。 | standalone 無角色驗收，提案結果獨立列計 |
| 模組回歸 | R 共 147 過、0 敗、0 略過，972.20 秒，exit 0。唯一警告為 Starlette TestClient 使用 httpx 的棄用提示。包含 #318 十項及 UX4 QA。啟動後僅補 U 的測試控制、字典文字與交付文件，新增控制已由上述 U 獨立驗證。 | 非全平台 E2E |
| 文件及追溯 | V 重生字典無差異，validate_docs 與 check_public_repository 各 exit 0。 | 公開倉庫檢查僅涵蓋既定規則 |
| 同候選交接 | codex2/ux5-aml-dev-10 → dev，交 Antigravity。候選完整 SHA 以 PR 和 Supervisor handoff 記錄核對。 | 同版獨審、hosted CI、merge 及合併後驗收待原流程回寫 |

正式宿主、M04 專用登入、真實 KMS 與不可變物件、權威身分與業務 ports、摘要 scope 接線、服務容量、外部申報通路與 BIZ-AML-01 由原卡和相應 steward 接續。維持正式通路關閉。未驗正式通知、下游解除限制、付款或退款，未宣告母卡或全平台通過。
