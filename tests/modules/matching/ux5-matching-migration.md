# UX5-MATCH-DEV-13｜UC-03 正式安裝及原件查回

接回 [UX5-MATCH W05](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的持久化原請求證據。只變更 M03 安裝、測試及操作文件。S03.1 評估、選擇與歷史查詢和 S03.2 釐清與重評仍走原 API。OpenAPI、事件、RBAC、宿主、前端及其他模組沒有改動。母卡的 UX5-FOUNDATION 相依、Windows、UC-03-A/B/C、E2E-01/02/07、公司政策、外部驗收及兩項 acceptance 保持原狀。

## 版本與重現

- 分支 `codex/ux5-match-dev-13`，起始 `origin/dev` 為 `74193271ac02e968a9fdd27d3146c83d98e98bd5`。起始無同名遠端、PR、舊候選或退修。該版正式檔到 0006，兩次查所有 refs 未見 0008。保留 UX5-AUDIT-DEV-17 的 0007。作者、提交者及 LLM-Agent 為 Codex。Antigravity 只做獨立審查。
- [DEV-12 歷史證據](ux5-persistent-composition.md) 保留 #398 的候選、checkout、合併及舊測試結果。原 [PostgresRepository](../../../apps/api/src/modules/kyc_suitability/postgres_repository.py) 在 `_connection` 以 regclass 查表、角色與 RLS，缺表時建構失敗。[plugin.register](../../../apps/api/src/modules/kyc_suitability/plugin.py) 將同一 repository 交 KYC 與 matching，不得改走記憶體。
- `6b899cdf65c985ff87ac21fd219f338c1851b741` 只移除舊載入並輸出表解析結果，[hosted 探針](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50865210472/job/156997322940) 執行原恢復案例。另在 `5e332f2b4c2491d4ad7fb3286798fd2e6ad1bbbc` 以 PostgreSQL 16.2 單使用者模式執行下方 A，確實出現 `relation "kyc.m03_state_revision" does not exist`，0 過、1 敗、0 略過，退出 1。加入 0008 的 `5820c03eebc60c854ad0c45a2575165cb34d3e01` 同一節點 1 過、0 敗、0 略過，退出 0。
- [0008_matching.sql](../../../database/migrations/0008_matching.sql) 的 SHA-256 為 `e0d99e2bcc21a1345b6590d56c3c7923d6f75f392fb6d2c62b8f4ed00ba728fb`。實體修訂檢查 `77b998be0c01b89194538648cb55eb4df95d3e60`，程式與測試 `db5ac389bc0cc710edb03a75eaa9bcf39b1a288c`。文件提交後以 PR、遠端和本卡 handoff 對照最終 SHA。PR 的模組與資料庫 job 須另讀實際 checkout，UX5 job 依 head 執行。獨審及合併由同一候選的 lifecycle 另記。

## 驗收對照

M 指[遷移測試](test_ux5_matching_migration.py)，P 指[跨程序恢復](test_ux5_postgres_recovery.py)。M 的兩項 offline 案例只驗證 SQL 與中繼資料。其餘 M 四例與 P 八例由 [ci.yml](../../../.github/workflows/ci.yml) 的 contracts-and-documentation → Module test suites → tests/modules/matching/ 在獨立 Unix socket 執行。每例列出名稱、PG 版號與解析到的表。通過數、失敗、略過及 job 連結見同候選 PR 與交接紀錄。合成身分、來源、目錄、訂閱、保護介面、掃描、OCR 與事件接收端不代表正式服務。

| 觸發及驗收 | 依據與修復 | 實際驗證入口及判準 |
| --- | --- | --- |
| 空庫缺表、前序不完整 | P 的 cluster 與 M 共用 [numbered_migrations](../../../database/tools/verify_database.py)。刪除 MATCH 提案 SQL，無啟動建表、雙載入或回退 | A 舊版缺表，修正後驗 FK、policy、FORCE、trigger 與權限。M test_offline_incomplete_baseline_refused 驗 0005 拒裝且無殘表。共用資料庫 job 另驗空庫與 seed |
| 舊正式庫升級 | M test_seeded_numbered_upgrade_preserves_history_and_receipts 從 template0 逐一套用 0008 前正式檔、合成 seed、第二版提交和原收據 | 升級前 repository 拒絕連線。升級後比對 submission、document、assessment、core.idempotency_record 及 outbox 全列與 xmin，新表零列。新命令由實際路由寫入再重播，舊列不變 |
| 舊提案表或重裝 | 0008 在建表前檢查同名物件並以 55000 拒絕，不轉換歸屬。對照基準與新版 CREATE 至 GRANT，去除新增的 guard_row 後逐字相同 | M test_existing_store_refused_without_changing_originals 在正式庫複本分別保留 trigger、只移除這個 trigger 還原 DEV-12 結構。先送 KYC、評估及會員選擇，重裝失敗後 ROLLBACK，比對表 OID、xmin、全部原列、trigger 及原鍵回應 |
| 歷史決策與原命令 | [MatchingService._command、refresh_tracked](../../../apps/api/src/modules/matching/service.py) 依主體與 actor、模式、鍵核對原內容。[KycSuitabilityService._run_command](../../../apps/api/src/modules/kyc_suitability/service.py) 重查授權 | P test_restart_preserves_exact_receipts_and_historical_handoff 關閉首程序後由另一程序查 v1 並原鍵重播。原交接、期限及價格一致，3 稽核、2 事件，實體修訂不增。新 Profile 後工作區修訂 1、2、3 並存，重播不復活關閉交接 |
| 首次競爭、交易回滾 | TenantRepository._run、_load、_append_changes 在同一租戶鎖及交易中提交 | P test_first_write_competition 兩程序同鍵一新一重播，異鍵一成功一 412，僅一組 workspace、稽核及 outbox。test_rollback_after_audit_and_outbox 在寫入前及延遲 commit 故障時回 503 且零列，解除後以原鍵恢復 |
| 跨戶及越權 | 0008 的 USING 與 WITH CHECK 限 longhao_m03，僅 SELECT、INSERT。guard_row 拒改寫、刪除 | M test_forced_tenant_isolation_and_append_only_grants 驗無租戶、異租戶、錯模組、跨戶新增、UPDATE／DELETE／TRUNCATE、管理者改寫、撤銷 FORCE 後新舊連線均拒絕。P test_denied_replays_and_cross_tenant_routes 覆蓋 403、404、409、412 及同鍵異戶正例 |
| 宿主及既有 worker | P test_database_scope_protection_and_host_guards、test_kyc_and_workers_use_same_tenant_store | 不可信注入、錯角色、錯誤保護用途拒絕。故障改為追加用途不符的修訂，保留前版。13 個集合沿用正式 store，簽署事件去重、KYC、掃描、OCR、覆核和發送均由原入口驗證 |
| 發布及獨審 | 同候選 PR、CI、Antigravity 原生獨審及合併 SHA 分列 | 只回填 W05 本範圍。未取得的結論留待原流程，不替母卡或全資料庫簽收 |

## 交給資料 steward 的最小差異（未套用）

本卡沒有修改共用生成器、catalog、字典、驗證器或資料庫總覽。基準生成器止於 0006。以下依 AUDIT-DEV-17 的 `0344db20b12d6bc19dce7b179cf59a986ea35294` 提供增量，待原 steward 在整合版核對後產出。共用契約同步仍缺件。

1. [build_schema.py](../../../database/tools/build_schema.py) 的 `append_m14_tables` 將固定 module、retention 改為預設 M14、audit 的關鍵字參數。既有兩個呼叫不變。在 `apply_audit_catalog(tables)` 後增加下列呼叫，由 0008 解析型別、必要欄位、預設值、FK、PK、identity 與 CHECK。版本及保留分類由 steward 核定並重生 [catalog](../../../database/catalog.json) 和[字典](../../../database/data-dictionary.md)。

```python
append_m14_tables(tables, "0008_matching.sql",
    {"m03_state_revision": "KYC 與匹配工作區、原命令、稽核及事件的逐鍵修訂"},
    {"tenant_id": "組織隔離鍵", "collection": "M03 集合", "key_digest": "完整鍵摘要",
     "revision": "鍵內修訂", "ordinal": "寫入次序", "format_version": "封裝格式版",
     "key_ref": "受管金鑰引用", "ciphertext": "受保護的鍵與值", "recorded_at": "追加時間"},
    module="M03", retention="kyc", personal={"ciphertext"})
```

2. 將 M 的 `MATCHING_SCHEMA_SQL` 移入 verify_database.py，在單使用者及一般連線的 AUDIT_SCHEMA_SQL 後執行，成功才記 matching_schema_metadata。M 改為匯入此常數。numbered_migrations 已自動發現 0008，無需額外載入。共用 README 與 migration-operations 補 0008 順序、前置檢查及[停寫、復原和拒裝程序](../../../database/proposals/ux-v5/matching/persistence-contract.md)。
3. 仍需正式 runner 的互斥鎖與歷史紀錄、受管金鑰及授權來源、容量及保存核定、異地還原與外部整合。此卡無生產部署或業務政策變更。

## 可重跑命令與本機記錄

使用 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pglast 8.9 與 Node 22.23.5。Python 測試各目錄分開執行。A 包含在 B，重跑不累加。TestClient 的 httpx 棄用警告仍在。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
check_cases() { python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$@"; }
# A
check_cases tests/modules/matching/test_ux5_matching_migration.py::test_offline_numbered_migrations
# B
check_cases tests/modules/matching
check_cases tests/modules/kyc_suitability
check_cases qa/test_ux_v4_matching.py qa/test_platform_runtime.py qa/test_synthetic_world.py
# C
node --test --test-concurrency=1 --test-reporter=tap tests/modules/matching/*.test.mjs
# D
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 database/tools/verify_database.py --standalone
python3 -m longhao_platform.main --check
# E
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check 74193271...HEAD
```

- B 自 db5ac389 開始，其後只有文件變更。matching 59 過、0 敗、12 略過（僅限 hosted 的 M 四例及 P 八例），kyc_suitability 34 過、0 敗、0 略過，QA 三檔 35 過、0 敗、0 略過，均退出 0。
- C 在 db5ac389 為 95 過、0 敗、0 略過，退出 0。以記憶體打包及 DOM 驗證，不含 Windows。
- D 在 db5ac389 全部退出 0。240 operations、407 schemas、64 events、447 正例、475 負例。SQL 11 檔、2740 句。PostgreSQL 16.2 單使用者執行 7 份正式 migration、合成 seed、52 項斷言及 1 筆持久事件格式和摘要檢查。未驗多連線與執行期 RLS。合成宿主載入 14 模組、0 broken。
- E 在 `88a58b927771c69ad74923037a62638a5a3eba65` 均退出 0。文件 224 案、182 列，公開倉庫定向檢查 2070 檔。以 `git diff --no-renames --name-only` 比對 live write_scopes，七個路徑相符。全庫 git grep 搜尋匹配舊 SQL 路徑，另查 matching 測試與契約中的舊檔名及載入訊息，均為零命中（grep 退出 1）。其他模組自己的提案不在變更範圍。
- 另以 offline_sql 串接 M 的兩個補樣 INSERT 做診斷。第一次未加單使用者模式所需的 SQL 結束符，語法錯誤，退出 1。補上分隔後退出 0，升級後 2 筆提交、1 筆原收據、0 筆新修訂。正式 hosted 測試逐句呼叫 psycopg，內容與 xmin 比對另由該測試驗證。
