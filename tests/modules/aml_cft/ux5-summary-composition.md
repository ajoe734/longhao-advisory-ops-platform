# UX5-AML-DEV-11｜AML 摘要正式服務直接使用持久化 repository 的可信 scope

接回 [UX5-AML](../../../project/ux-v5-workpackets/UX5-AML.md) W04、W05 的摘要路徑限制。原卡保留原交付與外部驗收，本卡只做可獨立驗證的開發，不代行外部操作，不改原卡或其候選。起點為 fetch 後的 origin/dev `d2ebc218f5b67be2ef9e2897703c52c2518316e2`，已包含 [DEV-10](ux5-aml-migration.md) 合併 `1f7751e0f94038a9831d17c37dfd87f02dc2489a`（`aml.automation_run`、`PostgresRepository` 摘要區塊、`Scope(tenant_id, area, case_id, ...)` 契約）。本次只動 `automation.py` 與 `tests/modules/aml_cft` 內列名的測試／本文件，未改路由、事件、UI、migration、角色或正式環境。

## 修改與依據

- [automation.py](../../../apps/api/src/modules/aml_cft/automation.py) 的 `CaseSummaryAutomationService.summarize`：在既有的 `_authorized(context)` 角色檢查與 `require_uuid(case_id)` 驗證之後，直接由已授權 `ActorContext.tenant_id` 與驗證後 `case_id` 建立 `Scope(context.tenant_id, "automation", case_id)`，交給 `self.repository.atomic(build, scope=scope)`。建構子型別改為 `Repository`（`repository.py` 的 Protocol，`InMemoryRepository` 與 `PostgresRepository` 都滿足），不再寫死 `InMemoryRepository`。沒有新增雙路徑、記憶體回退或預設 scope；`InMemoryRepository.atomic` 的 `scope` 參數本來就是可選且忽略，故 `m04` fixture（`InMemoryRepository`）呼叫端不須改動。
- [test_ux5_aml_migration.py](test_ux5_aml_migration.py) 的 `test_scoped_summary_storage_and_catalog`：移除測試邊界上為彌補舊版缺 scope 而寫的 `Scoped` 包裝類別與 `functools.partial` 綁定，改為直接把 `pg.service().repository`（未包裝的 `PostgresRepository`）傳進正式 `CaseSummaryAutomationService`，呼叫路徑與正式宿主一致。
- [test_ux5_summary_composition.py](test_ux5_summary_composition.py)（新增，本輪自 5 案例擴充為 7 案例）：全部用 `pg` fixture 起的隔離合成 PostgreSQL，呼叫正式 `CaseSummaryAutomationService` 搭配未包裝的 `PostgresRepository`，不經任何測試專用綁定：
  1. `test_formal_service_persists_and_reads_back_across_repository_instances`：以一個 repository 實例（一條連線）寫入，另開一個 `pg.service().repository`（同進程內的獨立連線）用 `Scope(T, "automation", case)` 讀回同一筆草稿；核對 `aml.automation_run.status='untrusted_draft'`；核對案件狀態、申報 revisions、clearance 決定在呼叫前後完全不變。此案例只證明「新連線可讀回」，跨行程的證據見第 2 項。
  2. `test_persisted_run_reads_back_in_an_independent_process`（新增，回應第一輪退修）：主行程以正式 `CaseSummaryAutomationService` 寫入一筆 `AutomationRun`；用 `multiprocessing.get_context("spawn")` 開一個真正獨立的子行程（獨立 Python 直譯器、獨立 PostgreSQL 連線），子行程以同一個合成 PG 的 `pg.dsn` 與同一個 `Archive(pg.folder)` 重建未包裝的 `PostgresRepository`，依 `Scope(T, "automation", case)` 按 tenant、case、run id 讀回，`assert reread == expected`（逐欄比對完整 `CaseSummaryDraft` 與 `status="untrusted_draft"`，失敗即子行程以非 0 結束碼結束）；主行程 `child.join(45)` 等待子行程結束並斷言 `child.exitcode == 0`。沿用 `test_ux5_persistence_recovery.py` 既有的 `spawn` 子行程模式，未改動正式接線。
  3. `test_unauthorized_role_cannot_produce_a_summary_or_persist_anything`：`sales` 角色與無 `m04:case_summary` scope 的 `service` principal 皆被 `ForbiddenError` 擋下，`aml.automation_run` 沒有任何列。
  4. `test_cross_tenant_context_cannot_summarize_another_tenants_case`：以 `OTHER` 租戶的 `ActorContext` 對 `T` 租戶的案件呼叫，PostgreSQL session 的 `app.tenant_id` 由 Scope 的 tenant 決定，案件查不到，得到 `ValidationError(code="aml_case_not_found")`，無摘要寫入、案件狀態不變。
  5. `test_case_not_found_raises_validation_error_and_persists_nothing`：合法格式但不存在的 `case_id`，同樣得到 `aml_case_not_found`，確認查核以 id 比對、不是「尚無任何案件」的巧合。
  6. `test_assistant_failure_rolls_back_without_a_partial_automation_run`：assistant 在 `automation.py` 的 `build()` 內、尚未進入 `postgres_repository.py` 的 `flush()` 前就拋出例外，因此 `core.object_asset`／`aml.automation_run` 從未被寫入；核對兩表計數為 0 僅確認「未嘗試寫入」，不是「寫入後回滾」的證據，回滾本身的證據見第 7 項。之後换回 `LocalCaseSummaryAssistant` 正常建立一筆。
  7. `test_failure_after_a_pending_write_rolls_back_the_whole_unit_of_work`（新增，回應第一輪退修）：在 `aml.automation_run` 上建立測試用 `DEFERRABLE INITIALLY DEFERRED` constraint trigger（沿用 `test_ux5_persistence_recovery.py::test_fault_at_commit_rolls_back_business_audit_idempotency_and_outbox` 既有的延遲故障觸發器手法），於 `COMMIT` 時才 `RAISE EXCEPTION`；此時 `flush()` 已先對 `core.object_asset`（草稿資產）與 `aml.automation_run`（摘要列）各自送出未提交的 `INSERT`，故障才發生在兩筆待提交寫入之後。呼叫端得到 `DependencyUnavailableError`（`PostgresRepository._connection` 把 `psycopg.Error` 轉譯後的結果），核對 `core.object_asset`、`aml.automation_run` 計數與故障前完全相同（證明伺服器端 `ROLLBACK` 真的清除了兩筆待提交列，不是「從未寫入」）、`core.outbox` 計數不變、案件業務狀態快照不變；`finally` 移除觸發器與函式後，同一案件可正常重試並新增 1 筆摘要與 1 筆資產。
- 未新增對外通路、未啟用正式 LLM 服務、只用合成身分與假 assistant。摘要狀態仍為 `untrusted_draft`；案件核決（`decide_aml_case`）、clearance、申報（filing）與對外發布完全未被本卡觸碰，上列測試逐案核對前後快照相同。

## 修改前重現（舊版缺 scope 的失敗）

在套用 `automation.py` 的修正前，暫時把 `test_ux5_aml_migration.py` 的 `test_scoped_summary_storage_and_catalog` 改為直接傳入未包裝的 `pg.service().repository`（即本卡最終的呼叫方式），對照舊版 `automation.py`：

```
$ export PYTHONPATH=.:apps/api/src
$ python3 -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_aml_migration.py -k scoped_summary
F
apps/api/src/modules/aml_cft/automation.py:94: in summarize
    return self.repository.atomic(build)
TypeError: PostgresRepository.atomic() missing 1 required keyword-only argument: 'scope'
1 failed, 4 deselected in 6.32s
```

這與任務指定的重現情境一致：正式 `CaseSummaryAutomationService` 配未包裝 `PostgresRepository`，因為舊版呼叫 `self.repository.atomic(build)` 未傳 `scope`，而 `PostgresRepository.atomic` 的 `scope` 是必要關鍵字參數（`InMemoryRepository.atomic` 的 `scope` 則可選，因此舊版在記憶體測試從未暴露此缺陷）。套用本卡修正後同一測試即通過，見下方實跑證據。

## 實跑命令與證據

根目錄執行，環境 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver（合成 PostgreSQL 16.0.2，臨時 Unix socket 叢集，每個測試各自起停）。本次改動的完整內容以 `git diff --exit-code d2ebc218f5b67be2ef9e2897703c52c2518316e2 HEAD -- apps/api/src/modules/aml_cft/automation.py tests/modules/aml_cft/test_ux5_aml_migration.py tests/modules/aml_cft/test_security_automation.py tests/modules/aml_cft/test_ux5_summary_composition.py tests/modules/aml_cft/ux5-summary-composition.md` 核對；最終完整 head 以 PR 本文、遠端分支與本卡 handoff 的 `CANDIDATE_SHA` 為準。

```bash
export PYTHONPATH=.:apps/api/src
p=tests/modules/aml_cft
# U：既有 migration 測試，含移除 Scoped 包裝後的 scoped_summary_storage_and_catalog
python3 -m pytest -q -rs --tb=short "$p/test_ux5_aml_migration.py"
# S：既有安全/最小化測試（InMemoryRepository 路徑不變）
python3 -m pytest -q -rs --tb=short "$p/test_security_automation.py" "$p/test_uat.py"
# N：新增的正式 PostgresRepository 直連案例
python3 -m pytest -q -rs --tb=short "$p/test_ux5_summary_composition.py"
# R：模組與既有 QA 回歸
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_aml.py tests/modules/aml_cft --durations=5
# V：本卡未動 schema／契約／文件，仍核對無差異
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
```

| 觸發／驗收 | 舊版 → 新版結果 | 命令、退出碼與位置 | 未驗項與限制 |
| --- | --- | --- | --- |
| 正式 service + 未包裝 PostgresRepository 缺 scope | 舊版 `self.repository.atomic(build)` 對 `PostgresRepository` 拋 `TypeError: ... missing 1 required keyword-only argument: 'scope'`（見上節重現）；新版在 `_authorized`／`require_uuid` 之後建 `Scope(tenant_id, "automation", case_id)`，同一呼叫改為 1 過 0 敗。 | `python3 -m pytest -q -rs --tb=short "$p/test_ux5_aml_migration.py" -k scoped_summary`，exit 0 | 僅合成 PG16.0.2 叢集，非正式連線池或容量驗收 |
| scope 由已授權 context 與驗證後 case_id 建立 | `test_formal_service_persists_and_reads_back_across_repository_instances` 以一條連線寫入、另一條獨立 `pg.service().repository` 連線以同一 `Scope` 讀回同一筆 `AutomationRun`，欄位全等；`aml.automation_run.status='untrusted_draft'`。 | `python3 -m pytest -q -rs --tb=short "$p/test_ux5_summary_composition.py" -k across_repository_instances`，1 過，exit 0 | 以同進程開新連線；跨行程證據見下一列 |
| 跨程序讀回（第一輪退修項 1） | `test_persisted_run_reads_back_in_an_independent_process`：主行程寫入後，`multiprocessing.get_context("spawn")` 起的子行程以同一 `pg.dsn`／`Archive(pg.folder)` 重建未包裝 `PostgresRepository`，依 tenant／case／run id 讀回並與寫入結果逐欄比對（含完整 `CaseSummaryDraft` 與 `status="untrusted_draft"`），子行程以 `assert` 失敗即非 0 結束碼；主行程 `join(45)` 後核對 `child.exitcode == 0`。 | `python3 -m pytest -q -rs --tb=short "$p/test_ux5_summary_composition.py" -k independent_process`，1 過，exit 0 | 單一子行程、單一讀取；未測多子行程併發讀取同一筆 |
| 移除 migration 測試的 Scoped 包裝並保留原持久化與隔離斷言 | `test_scoped_summary_storage_and_catalog` 的 `Scoped`/`partial` 刪除，呼叫改走正式 `CaseSummaryAutomationService(pg.service().repository, ...)`；原本「同筆讀回」「異租戶不可見」「`aml.automation_run.status`」「catalog 逐欄比對」四項斷言全部原樣保留並通過。 | `python3 -m pytest -q -rs --tb=short "$p/test_ux5_aml_migration.py"`，5 過 0 敗，exit 0 | 無 |
| 未授權角色及跨租戶案件不能產生摘要或改變業務狀態 | `test_unauthorized_role_cannot_produce_a_summary_or_persist_anything`（`sales`、無 scope 的 `service` principal 皆 `ForbiddenError`）、`test_cross_tenant_context_cannot_summarize_another_tenants_case`（`OTHER` 租戶讀不到 `T` 的案件，`ValidationError(aml_case_not_found)`）、`test_case_not_found_raises_validation_error_and_persists_nothing`：三案例後 `aml.automation_run` 均為 0 列，案件 `state` 維持 `open`。既有 `test_security_automation.py::test_minimized_case_summary_automation_cannot_mutate_case_state`（InMemory 層）同時保留並通過。 | `python3 -m pytest -q -rs --tb=short "$p/test_ux5_summary_composition.py" "$p/test_security_automation.py"`，18 過 0 敗，exit 0 | 僅覆蓋本卡新增與既有既定角色／租戶邊界，未新增角色矩陣 |
| 失敗回滾（未進入 flush，僅證明未嘗試寫入） | `test_assistant_failure_rolls_back_without_a_partial_automation_run`：assistant 於 `build()` 內（尚未進入 `flush()`）拋 `RuntimeError`，`aml.automation_run` 計數停在 0；改回 `LocalCaseSummaryAssistant` 後下一次呼叫正常新增 1 列。 | `python3 -m pytest -q -rs --tb=short "$p/test_ux5_summary_composition.py" -k assistant_failure`，1 過，exit 0 | 僅證明「從未寫入」，不是「寫入後回滾」；回滾本身的證據見下一列 |
| 失敗回滾（第一輪退修項 2：已有待提交寫入後才故障） | `test_failure_after_a_pending_write_rolls_back_the_whole_unit_of_work`：在 `aml.automation_run` 建立 `DEFERRABLE INITIALLY DEFERRED` 的 constraint trigger，於 `flush()` 已對 `core.object_asset`、`aml.automation_run` 各自送出未提交 `INSERT` 之後、COMMIT 時才 `RAISE EXCEPTION`；呼叫端得 `DependencyUnavailableError`，核對兩表計數與故障前完全相同（真實 server 端 ROLLBACK，非「從未寫入」）、`core.outbox` 計數不變、案件快照不變；移除觸發器後同案件可正常重試並新增 1 筆摘要、1 筆資產。 | `python3 -m pytest -q -rs --tb=short "$p/test_ux5_summary_composition.py" -k pending_write`，1 過，exit 0 | 僅模擬 COMMIT 階段的 constraint-trigger 故障，未注入真實連線中斷、磁碟或網路故障 |
| 案件核決、clearance、申報及發布不變 | 同一案例內，呼叫摘要前後的 `get_aml_case`、`get_aml_filing().revisions`、`get_business_clearance().decision` 三者快照相等；`CaseSummaryAutomationService` 本身仍不具 `decide_aml_case`／`clear_case` 等方法（既有 `test_minimized_case_summary_automation_cannot_mutate_case_state` 斷言保留）。 | 同上 `test_ux5_summary_composition.py` 第一案例，exit 0 | 未驗對外申報通路或正式發布（本卡未啟用，亦非本卡範圍） |
| 模組與 QA 回歸 R | 本輪（含新增的跨程序讀回與待提交寫入回滾兩案例）共 154 過、0 敗、0 略過，380.31 秒，exit 0。唯一警告為既有 Starlette TestClient／httpx 棄用提示（與本卡無關，DEV-10 文件已記錄同一警告）。 | `python3 -m pytest -q -rs --tb=short qa/test_ux_v4_aml.py tests/modules/aml_cft --durations=5`，exit 0 | 非全平台 E2E，未啟動瀏覽器、預覽或 Docker Compose（VM 限制） |
| 契約／文件／公開倉庫檢查 V | 本卡未改 schema、OpenAPI、事件或角色，三項檢查與基線一致：contracts 240 operations／407 schemas／64 event contracts；docs 14 模組／240 operations／224 acceptance／182 trace rows；public-repository 2041 files（本輪新增 node_modules 外之本文件與測試檔計入計數）。 | 依序執行，均 exit 0 | 僅既定規則範圍內的核對，非全面洩漏掃描 |

## 第一輪退修與本輪回應

Codex 於候選 `8edf7d938a21cd775c01ac066b058742c65deb88` 的獨立審查指出兩項驗證缺口（詳見本卡 handoff 第一輪 `next`）：

1. **跨程序讀回**：原 `test_formal_service_persists_and_reads_back_across_repository_instances` 的 writer 與 reader 同在一個 Python 程序內，只是換一條連線，不是真正的跨程序。本輪新增 `test_persisted_run_reads_back_in_an_independent_process`，以 `multiprocessing.get_context("spawn")` 啟動真正獨立的子行程讀回並比對，見上表「跨程序讀回（第一輪退修項 1）」列。
2. **失敗回滾**：原 `test_assistant_failure_rolls_back_without_a_partial_automation_run` 的 assistant 在 `automation.py` 的 `build()` 內、尚未進入 `postgres_repository.py` 的 `flush()` 前就拋錯，因此「計數為 0」的斷言在交易回滾正確與否皆會通過，不構成回滾證據。本輪新增 `test_failure_after_a_pending_write_rolls_back_the_whole_unit_of_work`，在 `flush()` 已對 `core.object_asset`、`aml.automation_run` 送出未提交 `INSERT` 之後才以 constraint trigger 觸發故障，核對兩表確實被伺服器端 `ROLLBACK` 清空，見上表「失敗回滾（第一輪退修項 2）」列。

兩項均只新增測試夾具與本文件，未改動 `automation.py`、`postgres_repository.py`、migration 或對外通路；候選 SHA 待本輪 commit 後更新於本卡 handoff 的 `CANDIDATE_SHA`。

## 交接

正式 LLM 摘要 service 接線、production 啟用判斷、對外申報通路、母卡 UX5-AML 的 W04/W05 業務驗收與人工核決流程，均由原卡與相應 steward 延續；本卡不代行、不新增這些能力。候選由 Claude 實作、Codex 核查本候選作者獨立性後審查，同版 hosted CI 待回寫；完整 base/head 比對見本卡 handoff 的 `CANDIDATE_SHA`、`CANDIDATE_BRANCH` 與 PR 本文。合併後接回 [UX5-AML](../../../project/ux-v5-workpackets/UX5-AML.md) W04、W05，不視為完整 AML 交付或外部驗收。
