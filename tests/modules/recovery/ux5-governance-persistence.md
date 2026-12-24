# UX5-OPS-DEV-22｜治理命令跨程序恢復證據

本卡接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) W02 原鍵查原、W04 三類治理、W05 交易恢復。實作範圍為 UC-21-D/E/F 的後端儲存，對應 S21.3 資安及個資、S21.2 供應商。畫面、正式掛載、跨登入、外送與整體復原演練仍由母卡驗收。

> 本文保留 DEV-22 歷史實測。自 [DEV-24](ux5-governance-migration.md) 起，持久化與還原只載入編號清單，無額外授權。治理事件仍使用暫存目錄。下列舊版結果不計入 DEV-24。

## 版本和責任

- 指定起點 `83027a6b4826dbed5de4aa86513474b6c4ad4454`。在隔離分支 `codex/ux5-ops-dev-22` 核對沒有現存遠端分支、PR、CI 或候選後，以 `git fetch origin` 和 `git merge --ff-only origin/dev` 前進至基準 `1e18ee78fd9fb03200f274a88034561766178d8d`。兩項新增提交只涉及 bonus、ledger。
- [DEV-20 #360](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/360) 由 Codex2 實作，Antigravity 核對 `a3b5b111c6d06da2cc13613a24945f2ba1d574d7`。merge `13ae76ccc6c584826aa32bc585de3eaa32e18a0b` 至本卡基準的 recovery 程式、測試和 ops 提案目錄無差異。[DEV-21 #392](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/392) 由 Codex 實作，Claude2 核對 `737b60b6713e56e625b21742b715b57c72fdbbb8`。merge `553ea5ce4a74186443235e6d977eb1dcacbd7820` 內只有[契約補丁及診斷](../../diagnostics/ux5-governance-events-patch.md)。兩者均為基準祖先，已核對 PR 與各自 task 的 candidate、reviewed、merge SHA。
- 本卡程式、SQL 及測試固定在 `dd1223c64b92bc236a6b3b8a88eda42459637860`，其後只補文件。含本文的完整候選 SHA 以 PR head 與 UX5-OPS-DEV-22 的 CANDIDATE_SHA 同值為準。請 Antigravity 先核對逐筆作者、LLM-Agent、Task-ID、既有來源和獨審資格，保留 UX5-SERVICE-DEV-17 審查安排。本卡初次交審，作者 Codex。CI checkout、reviewed SHA 與 merge SHA 分別核對。

## 實作定位

| 路徑 | 核對位置與責任 |
| --- | --- |
| [composition.py](../../../apps/api/src/modules/recovery/composition.py) | configure_trusted_governance、_Binding、_CaseAccess.allowed、compose_recovery 和三個服務的公開方法。只替換明確配置後的命令與查詢儲存。 |
| [postgres_repository.py](../../../apps/api/src/modules/recovery/postgres_repository.py) | scope、committed_version、aggregate、execute、_audit、_outbox。核對 [audit](../../../apps/api/src/modules/audit/postgres_repository.py)、[AML](../../../apps/api/src/modules/aml_cft/postgres_repository.py)、[平台命令](../../../apps/api/src/longhao_platform/bus.py)、[指紋](../../../apps/api/src/longhao_platform/store.py) 和 core 正式表。未借用其他模組私有交易。 |
| [現行 0010](../../../database/migrations/0010_recovery_governance.sql) 和[契約](../../../database/proposals/ux-v5/ops/governance-persistence-contract.md) | 附加不可變版本、三筆同租戶證據外鍵、FORCE RLS。DEV-22 當時只驗提案，現由 0010 授權。 |
| [專項測試](test_ux5_governance_persistence.py) 和本文 | DEV-20 的 [issuer、NativeSources](test_ux5_trusted_governance.py) 與 [proposal_config](test_ux5_governance_composition.py) 提供合成身分、原件、授權和事件契約。HTTP TestClient 經現有路由、命令核心、EventCatalog。無監聽產品服務，無複製或套用 DEV-21。 |

## 觸發、證據與缺口

| 驗收或觸發 | 舊版、檢查入口與候選預期 | 實際範圍 |
| --- | --- | --- |
| 同案跨程序遺失 | 基準只加測試 `9dda0799759bcfe175eef474fa89d5de0aa56735`，test_memory_restart_loses_state_and_receipts 用兩個 spawn interpreter。首程序 assess、receive、submit 均 200、replayed=false、狀態及回執 v1。第二程序傳相同來源與獨立 v1 權威，三案皆 403、無 replay 標頭、aggregate 與 receipt 均空。 | A 實跑，重現成功。保留為未配置持久化時的對照。 |
| PG 提交和重播 | test_postgres_restart_and_authority 以相同三原件跨程序重送，應取得原回應、相同 GET 和 replayed=true。逐案 JOIN 版本、成功稽核、事件、回執，核對四者 xmin、correlation、角色、payload 和計數。個資升 v2 再取原鍵仍為 v1。 | C 本機略過，待 H。 |
| 失權與隔離 | 同案另驗落後權威、換人、撤權、停用人員、原件讀取中撤權、同鍵異文 409、新鍵舊版 412。test_tenant_isolation_and_database_role 驗證兩租戶同人同案同鍵各自首送、重播、RLS 可見範圍、禁止修改、特權及他模組登入拒絕、撤銷 SELECT、關閉強制 RLS。 | C 本機略過，待 H。 |
| 兩連線競爭 | test_competing_connections 以兩個獨立 app 實例、barrier 和 PG 鎖等待確認兩個 backend。同鍵初建只應一筆提交與一次重播。不同鍵同版 refresh 須一筆 200、一筆 412，sequence_no 為 1、2。 | C 本機略過，待 H。 |
| 交易故障與缺事件 | test_failure_at_each_write_and_commit 對三案分別使 audit、outbox、receipt、revision 寫入及延遲提交失敗，驗證無殘留，原鍵仍能首送。另使更新的 outbox INSERT 被略過，原 v1 可重播。test_unregistered_events_rollback 以原有 64 事件目錄要求三案 500 並回滾成功稽核。 | C 的兩項 PG 測試本機略過，待 H。B 已驗既有記憶體缺約路徑。 |
| 持久化失聯和外部邊界 | test_configured_store_unavailable_never_uses_memory 指向不存在的隔離 socket，十路徑 503、未認證 POST 401、無成功回執或診斷外洩。所有 PG 測試對 runtime.store 的讀取、命令及拒絕紀錄設置失敗探針，監測三類合成來源的額外呼叫。 | C 實跑失聯，未連外。正常 PG 成功後的監測待 H。 |
| DDL 與角色 | 舊版離線案例在全新 initdb 用 PostgreSQL 16.2 單程序套用正式 0001–0005 及提案，驗證強制 RLS 旗標和四項外鍵。初次未開 notice，2 過 1 敗，exit 1。啟用 log_min_messages=notice 後重跑專項 1 過，exit 0。 | C 已驗離線 DDL。單程序 postgres 身分無法證明一般角色隔離。 |
| 獨審及必要 CI | H 須對應完整候選。請核對三個 jobs、五條 PG 案例與該工作流測試結論。 | 交接時待 GitHub bus 與指定 reviewer 紀錄。 |

## 可重跑命令

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9。A 在重現提交執行 C 的專項命令。B 為初次接線回歸。C、D 在程式測試定版執行。檢查組有重疊。

```bash
export PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=.:apps/api/src
T=tests/modules/recovery/test_ux5_governance_persistence.py
# B
python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$T" \
  tests/modules/recovery/test_ux5_trusted_governance.py tests/modules/recovery/test_ux5_governance_composition.py
# C
python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$T"
python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery \
  qa/test_ux_v4_recovery.py qa/test_module_integration.py qa/test_synthetic_identities.py \
  qa/test_event_ordering.py qa/test_platform_runtime.py
# D
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
git diff --check 1e18ee78fd9fb03200f274a88034561766178d8d
git diff --exit-code dd1223c64b92bc236a6b3b8a88eda42459637860 HEAD -- apps/api/src/modules/recovery \
  "$T" database/proposals/ux-v5/ops/
```

H 使用既有 [ci.yml](../../../.github/workflows/ci.yml) 的 contracts-and-documentation 模組迴圈。核對 tests/modules/recovery/ 區段的 OPS-22 節點名稱、PG 版本、migration 訊息和 pytest 結果。五項多連線測試各建一次私有 Unix socket 合成庫。postgres 僅做架設、合成資料、故障注入與核對，另作拒絕特權登入反例。應用以 recovery_test 非特權登入後切 longhao_m14。other_test 只屬 longhao_m10。DEV-22 當時的 database-runtime-and-isolation job 尚無治理 migration。缺 PG16+ 或節點略過須保留缺口。

## 本機結果

| 組別 | 通過 | 失敗 | 略過 | 退出碼與定位 |
| --- | ---: | ---: | ---: | --- |
| A | 1 | 0 | 0 | 0，9.03 秒，僅重現舊行為 |
| B | 27 | 0 | 0 | 0，`2b7416c01f7cb604904f350cf4d637b6383be4a0`，94.48 秒 |
| C 專項 | 3 | 0 | 5 | 0，16.99 秒，含離線 DDL 與斷線 |
| C 完整 recovery 加五檔 QA | 782 | 0 | 5 | 0，232.02 秒，略過相同五項。Starlette 提醒 TestClient 的 httpx 棄用，Pydantic 提醒 mode 別名 |
| D | SQL、契約、文件、公開倉庫、diff | 0 | 0 | 各退出 0。9 檔 2712 條共用 SQL，提案另由 C 執行。14 模組、240 操作、407 schema、64 事件、447 正例及 475 反例。文件 224 驗收案例、182 追溯列 |

本機未啟動一般 PG 服務、產品、預覽、瀏覽器或 Compose。無正式資料、外部權限、付款、退款、通知或實際客戶操作。未驗正式連線池、平台稽核鏈、真實來源與事件晉升，未執行 UI 截圖、備份還原、inbox 重播或金額核對。母卡原候選、E2E-07 和外部驗收保留。
