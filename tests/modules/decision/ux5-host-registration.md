# UX5-DECISION-DEV-6｜UC-05 可信宿主註冊

[母卡 UX5-DECISION](../../../project/ux-v5-workpackets/UX5-DECISION.md) 的 S05.1 收件、S05.2 同案處理與恢復沿用既有入口。本卡範圍是 M05 正式裝配及驗證。依據為 `260042368d5d516d5e514089d90e923645e75b72` 的 [review 與交接](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/supervisor-handoff.md)，以及 [DEV-5 的接回限制](ux5-persistent-composition.md)。本輪未收到獨審退修。

## 版本與改動

- 指定基準 `999f4673c4aa79466354d2403329f5d7c20df850`。隔離分支 `codex/ux5-decision-dev-6` 經 `git fetch origin` 核對，實際 base 為 `63402fca29af476ac43fec33a63c9aa09834abe0`。以 `git merge-base --is-ancestor` 確認含指定基準及 DEV-5 [#404](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/404) 的 merge `0375f1fcc0f7352b6d6becb61078e492afd286b6`。
- 本次產品與測試 head 為 `362fd27053f2277f76c0f2ece7a0b280b32226ff`。後續僅更新兩份文件。含文件的完整 candidate SHA 由 PR 與原生 handoff 核對，獨審與 CI 以該版本為準。Codex 為 owner，Claude 為獨立 reviewer。
- 修改 [pantheon_intake/plugin.py](../../../apps/api/src/modules/pantheon_intake/plugin.py)、[decision/composition.py](../../../apps/api/src/modules/decision/composition.py) 及[持久化契約](../../../database/proposals/ux-v5/decision/persistence-contract.md)。新增 [test_ux5_host_registration.py](test_ux5_host_registration.py) 和本文 `tests/modules/decision/ux5-host-registration.md`。未更動 manifest、OpenAPI、RBAC、事件、核心 migration 或 UI。

## 逐項核驗

下表的案例均位於新增測試，另有註明者除外。直接入口為 `pantheon_intake.plugin.register(runtime)`。裝配沿用 `DecisionHost.router → inbox → DecisionInbox` 與 `decision.http.create_router`。HTTP 測試用 `create_app(runtime)` 及程序內 TestClient。沒有啟動產品伺服器。

| 驗收項 | 原始碼依據與案例 | 實測行為 |
| --- | --- | --- |
| 可信注入、唯一掛載 | `plugin._register`、`register`，`test_m05_registers_decision_once` | 先選模式。正式路徑不得建立三個假依賴或呼叫合成註冊。逐一核對 method、path、operation ID，Decision 4、候選 5、catalog 7 均各一份。再次註冊拋出 `DUPLICATE_ROUTER`，原有 16 條不變。 |
| 缺件及信任失敗 | `DecisionHost._validate`、`require_trusted`，`test_invalid_decision_dependency_mounts_nothing`、`test_missing_or_untrusted_m05_dependencies_fail_before_mount` | 拒絕缺失或錯型宿主、租戶不符、記憶體 Decision 儲存、假驗簽、非同步驗簽、缺少 intake／研究交接／時鐘、未受信任身分、兩個儲存缺件或為假件、錯誤的選用服務關聯埠。無部分掛載、合成世界或 SQLite 回落。 |
| 模組探索 | `PlatformRuntime.discover_modules`，`test_discovery_reports_broken_m05_until_host_is_configured` | 只隔離其餘 13 個 plugin，保留正式 manifest 和 M05 探索。缺宿主時 M05 為 broken，無路由。重新配置後 M05 載入，清單可查。其他 13 個模組仍 missing，整體 readiness 按規則維持 503。 |
| 驗簽、身分、版本、原鍵 | `resolve_pantheon_adapter_context`、`DecisionInbox.ingest/act`，`test_signed_ingress_and_action_receipts_are_scoped` | 同一整合 actor，開發簽章 401，五表筆數均 0。宿主簽章 202，原鍵重送為 duplicate。無版本 428、唯讀覆核者查詢 200 但接手 403，分析師以第 1 版接手至第 2 版。新鍵舊版 412、原鍵異內容 409。異租戶清單為空，詳情及重播 404。停權後兩者 403，復權後重播相同回應，筆數維持 (1,2,1,2,2)。 |
| 斷線及重啟 | `PostgresDecisionRepository`，`test_outage_then_recover_and_replay_in_fresh_process` | 只對本案例的暫存庫關閉新連線。清單、重播及新命令均回 503 `DECISION_PERSISTENCE_UNAVAILABLE`，筆數維持 (1,2,1,2,2)。finally 復原，原鍵補件至第 3 版。另一 spawn PID 重建 runtime、host、repository，經 M05 讀回完整案件及事件，原鍵重播取得第 2 版原回應。筆數 (1,3,2,3,3)，未產生 SQLite 檔。 |
| M05 與 catalog | `_pantheon_resolver`，`test_m05_and_catalog_use_the_same_host_tenant_and_verifier` | 兩條 signed POST 都拒絕開發簽章，正確簽章 202，寫入各自注入的儲存且租戶及 ID 一致。兩個清單可查，異租戶遭拒。Decision 五表保持空白。 |
| 合成模式 | `test_synthetic_is_explicit_and_exclusive` | development、test 均驗證關閉合成又缺宿主時拒絕、合成與宿主並存時拒絕。明示合成才產生兩筆示範案件，三組路由齊全，三個清單均 200。 |

五表筆數順序為案件、共用冪等收據、私有操作回應、稽核、outbox。重用 [DEV-5 的 cluster、pg 與 _counts](test_ux5_postgres_recovery.py)。真實 PostgreSQL 16.2（pgserver 0.1.4 暫存 Unix socket）依序套用 [0001–0008](../../../database/migrations/) 與 [persistence.sql](../../../database/proposals/ux-v5/decision/persistence.sql)，每個 pg 案例使用獨立測試庫。Decision 經非特權登入與正式 repository，管理連線只供 fixture、觀察及斷線注入。未讀外部 DSN。測試身分、來源、研究及另兩個儲存都是合成替身。驗簽沿用 [DEV-5 測試埠](test_ux5_persistent_composition.py)，使用本次程序產生的測試金鑰。供應商信任及其他兩個儲存的耐久性均未驗收。

## 反例與回歸記錄

| 觸發與版本 | 命令及結果 |
| --- | --- |
| 原註冊在生產配置先建假儲存 | `12689e43e173b4003db955294673302e2ab6ce0e` 僅新增反例，執行下方 `check_m05_registration "$H"`，0 通過、1 失敗、0 略過，exit 1。失敗為 `fake M05 repository is forbidden in production`。套用 `1dd0a2e052c0b7d00d0c4cb498d4668235d471aa` 的註冊修改後，同指令 1 通過，exit 0。 |
| 同步呼叫接受 async 驗簽器及缺失時鐘 | `aca51199f9e051c3191cf6985b5eb6d811f6884b` 執行 `check_m05_registration "$H" -k invalid_decision_dependency`，5 通過、2 失敗、0 略過，exit 1，兩項未拋出例外。套用 `388bfd3c6b607b3244324272a6b5702eb591fa60` 的同步檢查後，`check_m05_registration "$H" -k 'invalid_decision_dependency or missing_or_untrusted or registers_decision_once'` 17 通過，exit 0。 |
| catalog 的測試儲存未在註冊時解析 | `8de039f966ca5698bcbd7591c76db7920a7fea64` 的產品版本執行下方 D 組時 106 通過、9 失敗、0 略過，exit 1。提前匯入使 `test_ux5_review_preconditions.py` 的 repository fixture 查不到已收資料，出現 KeyError。將 CatalogRepository 匯入移回合成分支，`check_m05_registration 'tests/modules/catalog/test_ux5_review_preconditions.py::test_invalid_if_match[leading-zero]'` 1 通過，exit 0。`0a942d76db71ce16fe381ca4e728f15485f49483` 重跑 D 組 115 通過，exit 0。既有測試未變更。 |

## 重跑

使用 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、FastAPI 0.165.0 與 Node 22.23.5。於本庫根目錄執行。PG fixture 缺少 pgserver 且無可用 PostgreSQL 16+ 時會明示 skip。合成流程以記憶體 SQLite 隔離，重啟案例自設暫存路徑。

```bash
export PYTHONPATH=.:apps/api/src
H=tests/modules/decision/test_ux5_host_registration.py
check_m05_registration() { LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest -q -ra --tb=short "$@"; }
check_m05_registration tests/modules/decision/test_ux5_shared_research_support.py tests/modules/decision/test_ux5_snapshot_consistency.py  # A
check_m05_registration tests/modules/decision/test_ux5_source_authority.py tests/modules/decision/test_ux5_source_recovery.py  # B
check_m05_registration qa/test_ux_v4_decision.py tests/e2e/ux4_uat/test_decision_receipts.py qa/test_ux_v4_catalog.py  # C
check_m05_registration tests/modules/pantheon_intake tests/modules/catalog  # D
check_m05_registration "$H" tests/modules/decision/test_ux5_persistent_composition.py tests/modules/decision/test_ux5_postgres_recovery.py \
  qa/test_platform_runtime.py qa/test_cross_module_runtime.py qa/test_ui_registry.py mocks/test_server.py qa/test_ux_v5_foundation.py::test_decision_and_pool_workbench_read_boundaries  # E
node --test --test-concurrency=1 tests/modules/decision/*.test.mjs tests/modules/catalog/*.test.mjs  # F
python3 -m py_compile apps/api/src/modules/pantheon_intake/plugin.py apps/api/src/modules/decision/composition.py "$H"
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 -c 'from pathlib import Path; from pglast import parse_sql; print(len(parse_sql(Path("database/proposals/ux-v5/decision/persistence.sql").read_text())))'
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check 63402fca29af476ac43fec33a63c9aa09834abe0...HEAD
```

## 本機結果

| 組別與範圍 | 執行版本 | 通過 | 失敗 | 略過 | exit |
| --- | --- | ---: | ---: | ---: | ---: |
| A 共用研究、快照一致性 | 0a942d76 | 50 | 0 | 0 | 0 |
| B 來源權威、失效恢復 | 0a942d76 | 30 | 0 | 0 | 0 |
| C Decision、模型及會員交付回執、catalog | 0a942d76 | 29 | 0 | 0 | 0 |
| D pantheon_intake 與 catalog | 0a942d76 | 115 | 0 | 0 | 0 |
| E 註冊、DEV-5 裝配及 PG、平台回歸 | 362fd270 | 78 | 0 | 0 | 0 |
| F Decision 與 catalog 元件（jsdom） | 8de039f9 | 96 | 0 | 0 | 0 |

各組採最後一輪結果，Python 合計 302 通過，元件 96 通過。完整 SHA 見反例表及版本段落。A 至 D 在 `0a942d76` 啟動，之後的 `362fd270` 僅補模組探索測試和修正文首註解。F 的前端與元件測試檔未改動。E 包含本卡 23 項（21 項使用 PG fixture，另 2 項合成）、DEV-5 的 24 項及 runtime 等 31 項。測試報告有 Starlette TestClient 的 httpx 棄用警告。

產品與測試版本的 `py_compile`、契約檢查（14 模組、240 operations、407 schemas、64 events）及 SQL 語法檢查（12 檔、2777 敘述）均 exit 0。提案另由 pglast 解析 16 個敘述並在 PG fixture 實際套用。文件版 `a4eb2d914e5831ce10f2cbb0cc3780eb78a3980a` 首次文件檢查 exit 1，指定 12/20 報告不在目前 dev 工作樹。改用固定 commit 連結後，文件檢查（224 案例、182 筆追溯）及公開倉庫檢查均 exit 0。

## 交審與母卡保留事項

由 Claude 就同一候選獨審。GitHub bus 另記 [ci.yml](../../../.github/workflows/ci.yml) 三項 job 的實際 checkout、結果及 merge。contracts-and-documentation 逐一執行模組測試，需核對 Decision 的 hosted PG pass／skip。database-runtime-and-isolation 僅驗正式 migration。ux5-uat 的證據與母卡 Windows 驗收分列。本機結果不代替上述步驟。

合併後接回母卡的 UC-05、E2E-02／07。原 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 待完整驗收。尚缺資料 steward 核定的核心 migration、升降版與既有資料轉換、正式資料庫角色與保留期限、受控部署啟動設定、候選及 catalog 正式儲存、正式身分與權限、M02／Pantheon／Agora 接線和下游冪等驗證。未啟用外部供應商、未執行 Windows 或瀏覽器驗收。無畫面改動與新截圖。
