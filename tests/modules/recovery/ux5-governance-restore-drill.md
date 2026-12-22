# UX5-OPS-DEV-23｜治理備份、隔離還原與原鍵重播

本卡接回 [UX5-OPS W05](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 UC-21-G、S21.2 演練證據。涵蓋資安事件、個資請求與供應商案件。**合成 PostgreSQL，現行 schema 由正式編號 migration 提供，治理事件仍使用暫存目錄**。演練使用 HTTP TestClient，沒有新增產品畫面、路由或外部操作。母卡與既有候選保留。

> 本文的 SHA 與實測數字屬於 DEV-23。現行載入、授權和查原驗證見 [DEV-24](ux5-governance-migration.md)。原演練入口的提案提示仍適用於暫存事件，並無獨立 SQL 安裝入口。

## 版本與審查

- 專用分支 `codex/ux5-ops-dev-23`。開工時 `HEAD` 與 `git fetch origin` 後的 `origin/dev` 同為 `0375f1fcc0f7352b6d6becb61078e492afd286b6`。當時沒有同範圍開放 PR 或在途候選。修改過同入口的 [DEV-2](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/154) 與 [DEV-3](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/162) 已合併。
- [DEV-22 #395](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/395) 的 candidate 與 reviewed SHA 均為 `31dba5ae47522851982e4f280ab65e678a6b525e`。合併提交 `7bafa35ee6af793308ed72f621426c6fdcfd80ba` 是基準祖先。從此提交到開工基準，治理模組、recovery 測試、演練入口、正式 migration 及 OPS SQL 提案無差異。
- 執行中 [#405](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/405) 新增 0006。DEV-22 的 SCHEMA 會列舉所有 migration，需一起驗證。核對本地與發佈 head 同為 `542270984137abb75945efb488931816c2f9d0d8` 且無 PR、CI 或鎖定候選後，執行 `git merge origin/dev`。同步提交 `587f300b38736b33d8818ecddf3af68c42c9b46e`，交審基準 `999f4673c4aa79466354d2403329f5d7c20df850`。相對此基準只變更本卡四檔。
- 本卡作者 Codex，首次交審，沒有前輪退修。程式與測試定版 `fb3645ae9f88de5be2060803f8e9800848ab6d9e`。除同步基準外，後續只補本文。含本文的完整候選以 PR 本文、遠端 head 及 UX5-OPS-DEV-23 的 `CANDIDATE_SHA` 三方核對，命令見下。請 Antigravity 先核對每筆提交作者、LLM-Agent、Task-ID 與沿用來源，確認獨立性後審同一 SHA。合併提交另記。

## 驗收與控制

| 驗收或觸發 | 呼叫路徑與實際核對 | 證據與限制 |
| --- | --- | --- |
| 原入口與相容性 | [recovery_drill.py](../../../scripts/recovery_drill.py) 的 main、run_drill 分流，三種來源共用 _verify_manifest。原預設 M10 與 People 保留各自 SQLite 流程。 | 基準執行 `python3 -B scripts/recovery_drill.py --source governance` 退出 2。新版在本機拒絕啟動 PG，退出 1 並回報 hosted_postgres_required。M10、People 及 CLI 參數拒絕見 A、B。 |
| 新庫重建與三案讀回 | [helper](../../../scripts/recovery_governance_drill.py) 的 _exercise 透過 [DEV-22 Cases、SyntheticChain](test_ux5_governance_persistence.py)、[issuer、mounted](test_ux5_trusted_governance.py) 與 [proposal_config](test_ux5_governance_composition.py) 注入合成權威、原件及暫存事件目錄。PlatformRuntime.bootstrap 關閉其他模組探索，經 [configure_trusted_governance](../../../apps/api/src/modules/recovery/composition.py)、create_router、create_app 送 HTTP POST、GET。 | A 只跑記憶體情境。H 正向案例在重組後先 GET，比對三案完整查詢結果摘要、版本、六表逐列摘要及筆數。控制檔只用於驗證，沒有補寫目標庫。 |
| 歷史收據與防重 | _submit 送 assess、receive、refresh、submit。新應用依原人、原鍵、原 If-Match 與原文重送，逐筆核對 Idempotency-Replayed 從 false 變 true 且回應完整相等。個資 receive 仍回 v1，GET 維持 v2。收據讀寫只由 [PostgresRepository.execute](../../../apps/api/src/modules/recovery/postgres_repository.py) 負責。 | H 的 _records 關聯同租戶版本、收據、成功 audit 及 pending outbox，核對操作人、動作、鍵、案件、事件、序號、correlation、payload 與零投遞嘗試。重播前後重新讀取。_effects 統計三個 fake 的原結果查詢與資安、供應商額外動作。A 另驗 fake 攔截失敗呼叫。 |
| 損壞、缺件及還原失敗 E01 | _seal 在寫檔前保留本輪 dump 與 controls.json 的 SHA-256。_verified_dump 先驗 manifest，再將已驗的相同位元組交給 pg_restore。 | A 驗變造清單、版本及檔案。H 七項反例涵蓋缺失與損壞兩種檔案、版本錯誤、預先建立目標 recovery 造成實際 schema 衝突，以及 pg_dump 漏掉治理版本列。前五項不進 pg_restore。衝突須回滾 core，缺列須在重播前失敗。全部重讀來源比對。 |
| 跨租戶、重播副作用 E02 | _check_rls 使用非特權角色按 tenant 切換，直接查版本、回執與事件可見筆數。_foreign_reads 用第二租戶的合成身分、相同人員與案件識別、相同權限與版本聲明，讀取三案。 | H 需三次 403、無版本與重播標頭，再核對原租戶的狀態和證據。沒有真實金流、通知、撤權或交付。 |
| 同版 CI 與獨審 | [專項測試](test_ux5_governance_restore_drill.py) 由 [ci.yml](../../../.github/workflows/ci.yml) 的 contracts-and-documentation 逐目錄執行。 | H 的 run、job、checkout、實際筆數與時間見同一候選 PR 本文及日誌。reviewed SHA、CI、merge 由原生命週期記錄。缺少 OPS-23 日誌、未選案或 skip 都須保留缺口。 |

### H 的還原邊界及預期控制值

既有 hosted job 在私有暫存目錄 initdb，只開 Unix socket。每案只對本輪 ops_source 套用[編號 migration](../../../database/migrations/)，包含 0010。來源與還原庫都須通過 GOVERNANCE_SCHEMA_SQL，目標只從備份還原。postgres 架設合成租戶、角色、測試稽核鏈函式並執行備份還原與控制查詢。應用以 recovery_test 登入後切 longhao_m14。pg_dump 使用 custom 格式。完成後封閉來源新連線，保留唯讀核對連線。ops_restored 從 template0 新建，以 pg_restore 單一交易還原。兩庫共用該次叢集角色，並未演練全域角色備份。結束時停掉臨時叢集並刪除暫存目錄。

| 項目 | 正向案例預期值，實測以 H 為準 |
| --- | --- |
| 租戶、人員與三案最新版本 | 2 租戶、6 人員列。資安 v1、個資 v2、供應商 v1 |
| 來源、還原、重播後 | 各 4 版本、4 原鍵收據、4 成功 audit、4 待送 outbox。重播 4 筆，新增 0 筆 |
| 角色隔離與外部呼叫 | 版本、收據、事件各自可見 4／0 筆。五項 fake 計數均為 0 |

## 重跑

使用 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9 與本庫 API。A、B 有重疊。B 的歷史數字排除單程序 PostgreSQL，以下重跑命令已改為包含現行離線案例。H 僅供既有授權工作流執行，不在本機模擬 runner 旗標。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
unset LONGHAO_SYNTHETIC_PEOPLE_DB LONGHAO_M10_STATE_PATH
# A
python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_governance_restore_drill.py
python3 -B scripts/recovery_drill.py
python3 -B scripts/recovery_drill.py --source people
# B
python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery \
  qa/test_ux_v4_recovery.py qa/test_module_integration.py qa/test_synthetic_identities.py \
  qa/test_event_ordering.py qa/test_platform_runtime.py
# B 的同步後四檔回歸
python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_{,people_,governance_}restore_drill.py \
  tests/modules/recovery/test_ux5_governance_persistence.py
# C
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
git diff --check 999f4673c4aa79466354d2403329f5d7c20df850 HEAD
git diff --exit-code fb3645ae9f88de5be2060803f8e9800848ab6d9e HEAD -- scripts/recovery*.py tests/modules/recovery/*.py
git rev-parse HEAD origin/codex/ux5-ops-dev-23
gh pr view codex/ux5-ops-dev-23 --json baseRefName,headRefOid,url
# H 由模組迴圈執行，日誌搜尋 OPS-23
python -m pytest -q -p no:cacheprovider tests/modules/recovery/
```

## 本機證據與保留事項

A 與 B 首次完整回歸均使用上述 `fb3645ae` 程式。H 的結果另依最終候選的 hosted 日誌核對。

- A 專項 19 過、0 敗、8 略過，退出 0。八項為一個 PG 還原重播及七個 PG 拒絕案例。M10 實跑提案金額 TWD 48000.00、inbox 重複 4、outbox 4，People 命令 11、新增 0。這兩份 SQLite 控制總數不列入治理 PG。
- B 在 `fb3645ae` 跑 recovery 與五檔 QA，800 過、0 敗、13 略過、1 排除，退出 0。同步後 `587f300b` 四檔回歸 62 過、0 敗、13 略過、1 排除，退出 0。兩組皆略過本卡 8 項與 DEV-22 多連線 5 項，排除 DEV-22 單程序 1 項。Starlette 提示 TestClient 的 httpx 棄用。最終候選重跑見 PR 本文。
- C 同步前後皆退出 0。共用 SQL 語法從 9 檔 2712 條增到 10 檔 2728 條，契約 14 模組、240 操作、407 schema、64 事件、447 正例、475 反例。文件 224 驗收案例、182 追溯列。公開倉庫及差異檢查通過。
- 本機未啟動 PG、產品、預覽、瀏覽器或 Compose。沒有更動 migration、共用產生檔、現役設定、CI 或外部專案。治理資料表已由 DEV-24 接回。事件晉升、正式來源、權限與稽核鏈接線、S21.2 畫面、跨模組 inbox、金流與交付核帳、文件與簽章復原、正式 RPO/RTO 與完整 DR 仍留 UX5-OPS。此處只量測合成復原點、備份及還原核對時間。
