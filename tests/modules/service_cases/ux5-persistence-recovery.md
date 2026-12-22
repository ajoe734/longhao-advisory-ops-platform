# UX5-SERVICE-DEV-19 可重啟交易儲存驗證紀錄

承接 UX5-SERVICE 的持久化工作包；原卡 UX5-SERVICE 保留原交付與外部驗收，本卡不代行其候選或外部操作。
基準為 `f2181da95fbab33b21fe5a2b3558d286ee7cc85c`（含 DEV-18 `b1da78b6b9685927d9222b9fde21c2630b4f6554`），
核對無其他 M13 持久化候選或寫入者；原 owner Codex 於 `0052b8b84d6cc53d217704f3fba3df1afbd08200`
（`codex/ux5-service-dev-19` 分支）只留下隔離反例（`test_process_local_control_loses_the_case_and_receipt`，
證明正式服務在 `InMemoryRepository` 重啟後遺失案件及冪等收據），因 Codex 配額暫停由 Supervisor 轉交
Claude 續作；該分支未合併 dev，本卡在 `claude/ux5-service-dev-19`（同基準）重新收錄該反例並完成實作。

## 實作範圍

- [repository.py](../../../apps/api/src/modules/service_cases/repository.py)：新增 `Scope`（僅
  `tenant_id`）、`Repository` Protocol、`StoredInboxReceipt`（攜帶 `core.inbox` 必要的
  `aggregate_type`/`aggregate_version`/`schema_version`）。`InMemoryRepository` 的 `scope` 參數選填並
  忽略，既有呼叫端（含不在本卡 write_scope 的測試檔）不受影響。
- [storage_codec.py](../../../apps/api/src/modules/service_cases/storage_codec.py)：`FinanceCosts`／
  `AnnualReview` 及其巢狀物件的 JSON-safe 編解碼，金額一律以 `Decimal` 精確字串往返（不經過
  float），時間一律要求帶時區並以微秒精度往返，每個編碼區塊都帶 `schema_version`，解碼遇不支援版本
  拋 `UnsupportedStorageVersion`。獨立測試見
  [test_ux5_storage_codec.py](test_ux5_storage_codec.py)（11 案，純離線，無需資料庫）。
- [postgres_repository.py](../../../apps/api/src/modules/service_cases/postgres_repository.py)：新增
  `PostgresRepository`，比照 `legendflow_delivery.postgres_repository` 的既有手法（逐連線角色／RLS
  檢查、租戶級 advisory lock、CAS 版本更新、`_changed` 差異寫入），覆蓋 `StoreState` 全部欄位：案件
  （含 `annual_review`／`prior_assignees`）、年度回顧業務鍵索引、互動（含 inbound 去重指紋）、履行
  紀錄、UC-14 成本證據四張表、SLA 事件、回覆草稿／核准／發送／嘗試／回條、結案證據、webhook nonce、
  本模組操作性工作佇列、inbox／outbox／idempotency／audit（含本模組雜湊鏈輔助表）。
- [service.py](../../../apps/api/src/modules/service_cases/service.py)：11 處
  `self.repository.atomic(...)` 呼叫點全部補上 `scope=Scope(context.tenant_id)`；建構子型別改為
  `Repository` Protocol。
- [plugin.py](../../../apps/api/src/modules/service_cases/plugin.py)：新增 `_resolve_repository()`
  做明確宿主 repository 注入（`runtime.m13_repository` 或 `runtime.m13_database_url`），缺省時維持
  既有 `InMemoryRepository()` 回落——這不是靜默記憶體回退：`ServiceCaseService.__init__` 既有的
  production fake-adapter 守門（`environment == "production"` 且任一 port `is_fake=True` 即拋
  `RuntimeError`）維持不變，本卡只讓 repository 這一個維度能被換成正式來源，**不宣稱其他 port 已可
  production 啟用**。
- [consumer.py](../../../workers/tasks/service_cases/consumer.py)／
  [tasks.py](../../../workers/tasks/service_cases/tasks.py)：repository 型別改為 `Repository`，全部
  呼叫點補 `scope=Scope(tenant_id)`；三個 worker 的 `run_once` 新增選填 `tenant_id` 參數（`None` 僅對
  `InMemoryRepository` 有意義；對 `PostgresRepository` 必須提供具體租戶，否則在 `require_uuid` 處拒絕）。
- [persistence.sql](../../../database/proposals/ux-v5/service/persistence.sql)：carry over 既有
  `database/proposals/M13/001_service_cases.sql`（維護人／退款連結／SLA 暫停／升級欄位、
  `case_resolution`、`response_dispatch` lease 欄位、`webhook_nonce`、CAS／append-only trigger、RLS），
  並新增本卡所需：`case_file` 的 `intake_channel`/`subject`/`description`（原網域必填欄位，基線遺漏）
  與其餘身分/回合/年度回顧欄位、`interaction`/`sla_event`/`response_draft`/`response_dispatch` 的缺漏
  欄位、`response_receipt.matched_attempt_id`、年度回顧索引表、履行紀錄表、四張成本證據表、工作佇列表、
  本模組稽核鏈輔助表，以及對應 RLS／trigger／`longhao_m13` 授權。單獨套用本檔即為完整 schema，與舊
  `001_service_cases.sql` 疊加套用也是冪等的。
- [runtime-storage-contract.md](../../../database/proposals/ux-v5/service/runtime-storage-contract.md)：
  完整的身分組裝、交易範圍、復原依據與已知限制說明。

## 第二輪退修（candidate `8b7f76cd98dc5838877e67cb957a63c1fd2fd85d` reviewer Claude2 兩項 finding）

1. **audit outcome 映射誤記**：`postgres_repository.py:597`（舊）`outcome="success" if event.result=="succeeded" else "denied"`
   把 `consumer.py` 的 `_apply()` 回傳碼（`acknowledged_no_projection`／`publication_withdrawal_noted:N`／
   `refund_link_confirmed:N` 等）與 `service.py` 的 `"accepted"`／`"duplicate"` 等良性結果一律誤記為
   `denied`。修正：新增 `_audit_outcome(event)`（同檔案，`save_audit` 之前），只在
   `event.reason_code is not None`（`_run_command`／`_audit_failure` 的錯誤路徑才會帶非 `None` 的
   `reason_code`）或 `event.result in {"rejected", "quarantined"}`（唯一不帶 `reason_code` 的拒絕結果）
   時記 `denied`，其餘一律 `success`；不改 `AuditEvent` dataclass（`domain.py` 不在本卡 write_scope）。
   新增回歸 `test_audit_outcome_reflects_accepted_results_not_the_literal_succeeded_string`：驗證
   `consumer.py` 的良性 `acknowledged_no_projection` 結果記 `outcome='success'`，`quarantined` 回條記
   `outcome='denied'`（PostgreSQL 實跑，直接查 `core.audit_event`）。
2. **ResponseReceipt／annual_review 跨程序讀回未覆蓋**：新增
   `test_new_process_recovers_the_annual_review_association_and_response_receipt`：透過
   `repository.atomic` 直寫一個帶 `AnnualReview` 的案件及完整
   draft／approval／dispatch／attempt／receipt 鏈（同 `postgres_repository.py` 正式 `save_*`/`load_*`
   路徑，非另造資料表；`support.response_approval`/`support.response_dispatch` 的 DB trigger guard
   `0003_business_guards.sql` 全部滿足），重啟後以 `get_annual_review`／`get_service_case` 核對業務鍵
   版本（`contract_id`/`contract_service_id`/`obligation_id`/`cycle_id`/`source_version` 取自內嵌
   `AnnualReview.original`，不經 `case.contract_id` 本身）與全新 `repository.read` 核對 `ResponseReceipt`
   dataclass 完整相等（含 `version`/`matched_attempt_id`）。**未驗項**：`case.contract_id`/
   `contract_service_id` 本身留空——`contract.contract`/`contract.contract_service` 的完整 FK 鏈
   （`customer.application`→`contract.customer_signature`→`contract.contract`，深達
   `core.object_asset`/`core.retention_policy`）不在本卡 write_scope，故未建立真實合約列；該業務鍵改由
   `AnnualReview` 內嵌的 `AnnualReviewObligation` 驗證，已在證據表中明確標示，不宣稱已覆蓋合約關聯本身。

## 欄位盤點對照

逐一核對 `ServiceCase`/`CaseInteraction`/`SlaEvent`/`ResponseDraft`/`ResponseApproval`/
`ResponseDispatch`/`ResponseAttempt`/`ResponseReceipt`/`CaseResolution`/`Job`/`FulfillmentRecord`
（`domain.py`/`fulfillment.py`）的 dataclass 欄位與 persistence.sql 套用後的實際 DB 欄位，用
`information_schema.columns` 逐表比對（腳本於本機暫存，未納入版本控制）。全部通過；僅存的「額外」欄位
均為刻意設計：`case_file.annual_review`（jsonb 巢狀物件而非逐欄展開）、`interaction.fingerprint`
（inbound 去重用，非網域欄位）、`job.version`（DB 管理的 CAS 版本，`Job` dataclass 本身不帶版本欄位，
由 `_Unit._job_versions` 在交易內私下追蹤）。

## 可重現命令與結果

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 0.1.4（實跑 PostgreSQL 16.2，透過 pgserver 的
disposable 單人模式引擎，非 Docker／非常駐服務）。工作目錄為本工作樹根目錄。

```bash
# 新增測試（純離線編解碼 + 實跑 PostgreSQL 恢復；含第二輪退修新增的 2 案）
python3 -m pytest -q tests/modules/service_cases/test_ux5_storage_codec.py \
  tests/modules/service_cases/test_ux5_persistence_recovery.py --durations=5
# => 21 passed in 15.64s（exit 0；10 項 PostgreSQL 實跑，其餘離線）

# 既有 M13 模組回歸（含上列兩檔）
python3 -m pytest -q tests/modules/service_cases/
# => 306 passed, 1 warning in 114.56s（exit 0；296 為既有回歸，10 為本卡 PostgreSQL 恢復案例
#    （含第二輪新增 2 案），另 11 案編解碼測試計入既有目錄回歸）
```

`test_ux5_persistence_recovery.py` 自建暫存 PostgreSQL 16 叢集（`pgserver`，fallback 原生
`/usr/lib/postgresql/*/bin`；都沒有時 `pytest.fail("NOT RUN: ...")`，非靜默略過），依序套用
`database/migrations/0001..0010` 與本提案 `persistence.sql`，建立非特權角色 `fixture_m13`（成員屬
`longhao_m13`，`NOSUPERUSER NOBYPASSRLS`）與不相關角色 `fixture_unrelated` 驗證角色拒絕。
module-scope 套用一次 schema 與種子資料，每個測試以 `CREATE DATABASE ... TEMPLATE ...` 複製隔離。
未啟動任何 docker compose、瀏覽器、預覽或常駐伺服器；單人模式引擎在測試程序結束即清除暫存資料目錄。

| 驗收或觸發情境 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 正式服務及 worker 依賴明確 repository 契約、production 不回落記憶體 | `repository.py`（`Repository`/`Scope`）、`service.py`（`Repository` 型別）、`plugin.py`（`_resolve_repository`） | 舊版：`plugin.py` 無條件建 `InMemoryRepository()`；production 既有 fake-adapter 守門仍會因「其他」port 是 fake 而拒絕（未改變，見 runtime-storage-contract.md 限制說明）。新版：宿主可注入 `m13_repository`/`m13_database_url` 換成 `PostgresRepository`。 | `python3 -m pytest -q tests/modules/service_cases/test_ux5_cost_composition.py::test_production_rejects_fake_adapters_before_binding tests/modules/service_cases/test_ux5_qualification_provider_injection.py::test_falsey_host_is_bound_and_queried` → 既有行為不變，PASS（exit 0，計入上方 304 項回歸） | 其餘 port 的 production 正式來源不在本卡 write_scope |
| 新程序讀回原案件、年度履約關聯、成本來源版本與原收據（含冪等收據與 webhook ResponseReceipt 兩種收據） | `postgres_repository.py`（`load_cases`/`load_annual_review_index`/`load_cost_*`/`load_response_receipts`）、`test_ux5_persistence_recovery.py::test_new_process_recovers_the_case_and_replays_the_idempotency_receipt`、`::test_cost_snapshot_preserves_exact_decimal_amounts_across_restart`、`::test_new_process_recovers_the_annual_review_association_and_response_receipt`（第二輪新增） | 舊版（`test_process_local_control_loses_the_case_and_receipt`）：`InMemoryRepository()` 重啟後 `get_service_case` 拋 `NotFoundError`，冪等收據消失，同鍵重送建出新案件。新版：全新 `PostgresRepository`+`ServiceCaseService` 實例（同 DSN，模擬跨程序）讀回相同案件版本與冪等回放，成本快照的 `Decimal("2.255555")`/`Decimal("100.014999")` 精確往返；第二輪新增案例另外讀回 `AnnualReview` 業務鍵（`contract_id`/`obligation_id`/`cycle_id`/`source_version`）與獨立於冪等收據的 `ResponseReceipt`（`version`/`matched_attempt_id`/業務鍵完整相等）。 | 隨上方 pytest 指令，PASS | 未涵蓋瀏覽器/HTTP 層跨程序重啟；UC-14 完整計算路徑（`CostEvidence.query`）之既有覆蓋見 `test_ux5_cost_transactions.py`/`test_ux5_service_costs.py`；`case.contract_id`/`contract_service_id` 本身留空（見上方第二輪退修說明），未驗證真實合約列的跨程序讀回 |
| 業務狀態、冪等收據、inbox、audit 與 outbox 同交易提交或完整回滾 | `postgres_repository.py::flush`（`save_cases`/`save_idempotency`/`save_inbox`/`save_audit`/`save_outbox` 同一 `_run` 呼叫）、`test_ux5_persistence_recovery.py::test_failed_transaction_leaves_no_partial_commit` | 反例：callback 在記憶體內已標記案件 `triaged` 後拋例外；新讀回（同一租戶、全新連線）仍是原始 `new` 狀態與版本，證明 flush 只在 callback 成功回傳後才執行，中途例外不產生部分提交。 | 同上 pytest 指令，PASS | 未模擬 PostgreSQL 連線中斷於 flush 中途（只驗證應用層例外路徑） |
| audit outcome 正確區分 accepted/denied，不把良性結果誤記為 denied（第二輪新增） | `postgres_repository.py::_audit_outcome`、`save_audit`、`test_ux5_persistence_recovery.py::test_audit_outcome_reflects_accepted_results_not_the_literal_succeeded_string` | 舊版：`consumer.py` 的 `acknowledged_no_projection`（良性）與 `service.py` 的 `quarantined`（實際拒絕）在 `outcome="success" if result=="succeeded" else "denied"` 下都記 `denied`，前者誤記。新版：`acknowledged_no_projection` 記 `outcome='success'`，`quarantined` 仍記 `outcome='denied'`，直接查 `core.audit_event` 核對兩者。 | 隨上方 pytest 指令，PASS | 未逐一覆蓋 `consumer.py`/`service.py` 全部 result 字面值（如 `publication_withdrawal_noted:N`），僅驗證映射函式的判斷邊界（`reason_code`/已知拒絕碼集合），其餘字面值皆落在同一判斷規則內 |
| 跨租戶及撤權及版本競爭與事件重播維持原有拒絕及去重規則 | `test_ux5_persistence_recovery.py::test_cross_tenant_read_is_rejected_after_restart`、`::test_concurrent_writers_only_one_wins_a_stale_version`、`::test_event_replay_is_deduplicated_across_restart`、`::test_unprivileged_role_is_rejected` | 跨租戶讀取異租戶案件拋 `NotFoundError`（RLS `WHERE tenant_id = current_tenant_id()` 生效，非應用層過濾）；兩個獨立寫入者對同一 `expected_version=1` 競爭，一勝一敗 `StaleVersionError`/`ConflictError`；同 `event_id` 重送在全新 consumer+repository 下回 `duplicate`，payload 不同時回 `ConflictError`；`fixture_unrelated`（非 `longhao_m13` 成員）建構 `PostgresRepository` 直接拒絕。 | 同上 pytest 指令，PASS | 未驗證真正併發（兩個 OS 執行緒/程序同時卡在 advisory lock），僅驗證先後寫入下的 CAS 拒絕語意 |
| 序列化保留精確金額及時區與所有業務鍵且拒絕不支援版本 | `storage_codec.py` 全部函式、`test_ux5_storage_codec.py`（11 案） | 純離線編解碼：`Decimal` 往返保持原始小數位數（`"2.255555"`/`"100.014999"`）不經 float；非 UTC 時區輸入正確轉換且微秒精度不失真；`schema_version` 不符時 `UnsupportedStorageVersion`（`FinanceCosts`/`AnnualReview`/idempotency error 三種編碼各驗一次）。 | `python3 -m pytest -q tests/modules/service_cases/test_ux5_storage_codec.py` → 11 passed（exit 0） | 純函式層級驗證；端對端精確度另見上方 cost_snapshot 案例 |
| 離線及 PostgreSQL 實跑與略過分列 | 本文件、`test_ux5_persistence_recovery.py` 的 `binaries()`/`_cluster()` | 本機已確認 `pgserver` 0.1.4 可用（非 docker、非常駐服務），全部 8 案 PostgreSQL 實跑，0 略過。 | 見上方兩段 pytest 指令與各自 exit code | 未在原生 `/usr/lib/postgresql` 工具鏈路徑下重跑（本機僅有 `pgserver` 可用）；CI 環境是否同樣具備 `pgserver` 待同版 CI 確認 |

## 同版交接

本卡 branch `claude/ux5-service-dev-19`，基準 `f2181da95fbab33b21fe5a2b3558d286ee7cc85c`（含 DEV-18）。
完整 base/head 與 candidate SHA 由 handoff 記錄；reviewer 核對時可用：

```bash
git diff --stat f2181da95fbab33b21fe5a2b3558d286ee7cc85c HEAD -- \
  apps/api/src/modules/service_cases/repository.py \
  apps/api/src/modules/service_cases/postgres_repository.py \
  apps/api/src/modules/service_cases/storage_codec.py \
  apps/api/src/modules/service_cases/service.py \
  apps/api/src/modules/service_cases/plugin.py \
  workers/tasks/service_cases/consumer.py \
  workers/tasks/service_cases/tasks.py \
  database/proposals/ux-v5/service/persistence.sql \
  database/proposals/ux-v5/service/runtime-storage-contract.md \
  tests/modules/service_cases/test_ux5_persistence_recovery.py \
  tests/modules/service_cases/test_ux5_storage_codec.py \
  tests/modules/service_cases/ux5-persistence-recovery.md
```

未改母卡 UX5-SERVICE 或其候選，未宣告已合併或外部驗收；接回位置為 UX5-SERVICE 的 W01/W05。同候選獨審
與 CI 待 reviewer（Claude2）與原生佇列回寫。
