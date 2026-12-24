# UX5-KPI-DEV-24 正式成本清冊讀取契約與來源隔離

原卡 `UX5-KPI` 保留原交付與外部驗收，母卡及其候選未變更。本卡只新增
`ModuleFacts._statement` 的明確、唯讀來源注入契約，獨審、必要 CI 與合併後
將結果接回母卡 UC-21-H 步驟 02、03、例外 2 及 S21.4 成本或實績不完整的
`service_cost_per_customer` 路徑，入口 `#/crm/funnel`。

## 版本與定位

- 分支 `claude/ux5-kpi-dev-24`，base `origin/dev`。開工 `git fetch origin`
  後 HEAD 與 `origin/dev` 同為 `63402fca29af476ac43fec33a63c9aa09834abe0`。
  `git merge-base --is-ancestor 83027a6b4826dbed5de4aa86513474b6c4ad4454 HEAD`
  退出 0，確認含 `UX5-KPI-DEV-23` 合併。
- 本卡新增 `apps/api/src/modules/analytics/cost_statement_port.py`（明確
  `CostStatementPort` 介面、集中的 `matches` 核對關卡、
  `SyntheticWorldCostStatementPort` 預設 adapter），修改
  `module_facts.py::ModuleFacts.__init__/_statement` 改走該介面，
  `domain.py::CostStatement` docstring 註記正式來源仍待注入，
  `README.md` 同步敘述。新測試
  `tests/modules/analytics/test_ux5_authoritative_cost_statement.py`。
  其餘既有 analytics 測試、`qa/test_ux_v4_analytics.py`、`http.py` 及
  `AnalyticsService` 均未改動。

  **第二輪更新**（接在 Codex 對候選 `5c1f7149e29ff669e9567fc2384f9964f4b10877`
  的首輪退修後，見下方「第二輪退修」一節）：`cost_statement_port.py::matches`
  重寫為集中拒絕空白／非字串版本與不可比較時間；`module_facts.py` 移除
  `cost_statement_source or SyntheticWorldCostStatementPort(world)` 的隱式
  預設（改為 `None`，沒有注入即維持未知）、`_statement` 加上同
  `(tenant, period)` 快照的記憶化、`service_cost_per_customer` 的 M14 分支補
  `or self._absent("M14")`、`economy`/`_ledger` 新增政策核定旗標
  （`policy_approved = isinstance(self.cost_statement_source, SyntheticWorldCostStatementPort)`）
  並據此決定 `close_state` 與是否追加政策缺口。`domain.py::CostStatement`
  docstring 移除「預設」措辭，`README.md` 同步敘述新的無隱式預設、政策核定
  與快照一致性規則。測試新增 13 項（原 17 項擴為 30 項），並更新
  `qa/test_ux_v4_analytics.py::test_module_three_chain_postings_reconcile_to_one_cost_statement`
  與 `tests/modules/analytics/test_ux5_cost_completeness.py::test_module_facts_rejects_missing_labor_before_reconciling_service_members`
  （本卡 write_scopes 既列的兩個「合成正例」檔案）改為明確注入
  `SyntheticWorldCostStatementPort`。

  另外，執行既有完整 `tests/modules/analytics/` 套件後發現
  `tests/modules/analytics/test_ux5_cost_source_evidence.py::test_http_evidence_recovery_permissions_and_tenant_isolation`
  的 `module_data` 模式一節也依賴同一個被移除的隱式預設（透過
  `platform_http.create_app` 的host 內建 `ModuleFacts`，未經任何
  `ModuleFacts(...)` 建構子直接呼叫）。此檔案不在本卡 write_scopes 原始清單，
  但其既有斷言在移除隱式預設後會失敗（見下方「第二輪退修」倒數第二項的
  獨立確認）；比照前兩個已核准檔案的相同手法，改為
  `monkeypatch.setattr(platform_http, "ModuleFacts", ...)` 明確注入
  `SyntheticWorldCostStatementPort`，不放寬任何既有斷言。本節記明此擴充，
  供 Codex／Supervisor 核對是否需要正式更新 write_scopes。

## 缺陷重現：目前 `ModuleFacts` 無法採用注入來源

修改前，`_statement` 只會 `world.modules["M14"].services.get(...)`，建構子
`__init__(self, world, store=None)` 沒有任何注入參數；呼叫端無法指定一個
不經過 `SyntheticWorld` 內部登錄表的唯讀來源。以 base
`63402fca29af476ac43fec33a63c9aa09834abe0` 的 git archive 重現：

```sh
PYTHONPATH=apps/api/src:. python3 -c "
from modules.analytics.module_facts import ModuleFacts
from longhao_platform.app import PlatformRuntime
from longhao_platform.synthetic_world import existing_world

class FakePort:
    def read(self, tenant, period):
        raise AssertionError('not reached')

runtime = PlatformRuntime.bootstrap()
world = existing_world(runtime)
facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=FakePort())
"
```

基準結果：`TypeError: ModuleFacts.__init__() got an unexpected keyword
argument 'cost_statement_source'`。這證實修改前沒有明確注入唯讀清冊來源的
介面；任何來源只能靠直接改寫 `world.modules["M14"].services` 這個內部字典
才能生效。本卡新增 `cost_statement_source` 建構參數與 `CostStatementPort`
後，同一呼叫可成功建構並由該介面的 `read` 供應候選。

## 第二輪退修：五項 finding 的永久重現與修正

Codex 第一輪退修 PR #415（`codex-20261221T201840Z-2bc55859`）對候選
`5c1f7149e29ff669e9567fc2384f9964f4b10877` 提出五項 finding。以下改用
`tests/modules/analytics/test_ux5_authoritative_cost_statement.py` 的永久
pytest 案例逐項重現（不再依賴攔截函式 locals 的臨時 probe），並以
`git stash` 單獨還原 `cost_statement_port.py`／`module_facts.py` 到舊候選
內容、重跑同一組新測試，確認在舊候選下會失敗，修正版下全數通過。

| Finding | 舊候選缺陷 | 重現測試 | 修正 | 舊候選結果 | 修正版結果 |
| --- | --- | --- | --- | --- | --- |
| 1 | `module_facts.py:213` `cost_statement_source or SyntheticWorldCostStatementPort(world)`：未注入與注入 falsy port（`__len__=0`、`read` 回 `None`）均得 synthetic-v1，falsy port 的 `read` 被呼叫 0 次 | `test_no_injected_source_keeps_cost_unknown_without_reading_anything`、`test_an_explicitly_injected_but_falsy_port_is_preserved_and_read_once` | `ModuleFacts.__init__` 的 `cost_statement_source` 不再有 `or` 預設，直接存 `None`；`_statement` 於 `cost_statement_source is None` 時立即回 `None`，不呼叫任何物件 | `test_no_injected_source_...`：`facts.cost_statement_source` 為 `SyntheticWorldCostStatementPort` 而非 `None`（斷言失敗）。`test_an_explicitly_injected_but_falsy_port_...`：`matches` 對 `world-registry` 候選拋 `TypeError`（見 finding 2 的連動） | 2 項皆過；falsy port 被保留（`facts.cost_statement_source is port`）且 `port.calls == 1` |
| 2 | `cost_statement_port.py:40-44` 的 `matches` 僅 `bool(statement.version)`，空白字串 `" "` 視為有效版本；`recorded_at` 為 naive datetime 時 `<=` 比較拋 `TypeError`，未被任何 `try/except` 攔截 | `test_mismatched_or_missing_candidate_keeps_cost_unknown[whitespace-version/non-string-version/incomparable-recorded-at]`、`test_matches_is_the_single_tenant_period_cutoff_version_gate` 同三組、`test_naive_recorded_at_keeps_cost_unknown_across_view_records_and_economy_without_raising` | `matches` 改為先以 `isinstance`／`.strip()` 拒絕空白或非字串版本，再以 `try/except TypeError` 包覆 `recorded_at <= period.as_of` 比較，無法比較時回傳 `False` | 5 項全數失敗：空白／非字串版本被誤判為有效（`matches` 回 `True`，應為 `False`）；naive `recorded_at` 直接在 `_statement`／`view`／`records`／`economy` 呼叫鏈中拋出未攔截的 `TypeError`，測試以例外收場而非斷言失敗 | 全數過；三個讀取入口（`view`→`metric`、`records`、`economy`）對不可比較的 `recorded_at` 都維持未知,不拋例外 |
| 3 | `module_facts.py` 的 `_statement` 在 `metric()`（:268）與 `economy()`（:758）各自獨立呼叫 port，同一租戶／期間的「同一快照」可能讀到不同版本 | `test_one_snapshot_reads_the_port_once_and_never_mixes_a_later_version`（交替回傳 v1/v2/v1 的 port）、`test_a_new_snapshot_recovers_with_a_fresh_read`、`test_summary_and_drilldown_share_the_injected_sources_version_at_one_snapshot` | `ModuleFacts.__init__` 新增 `_statement_snapshot`／`_statement_result`；`_statement` 以 `(tenant, period)` 為鍵做單一欄位記憶化，相同快照直接回快取,不重呼叫 port；快照改變才重讀 | `test_one_snapshot_...`：`overview`／`detail`／`again` 的 `source_version` 不一致（`port-v1` vs `port-v2`）；`test_summary_and_drilldown_...`：`port.calls == 3` 而非 `1` | 全數過；同一快照 `port.calls == 1`（涵蓋 `view`＋`records`＋`economy`＋重讀共 4 次呼叫站），不同 `(tenant, period)` 快照正確重讀（`port.calls == 2`） |
| 4 | `module_facts.py:270`（修正前行號）`statement` 核對通過但 `self._read(tenant, "M14", ...)` 因 `self.world()` 回 `None` 而直接回 `None`，未補 `_absent("M14")`；`service.py:300`（`AnalyticsService._read`）對 `None` 的 `data.samples` 存取拋 `AttributeError` | `test_matching_statement_with_no_m14_world_binding_stays_an_absent_dataset` | `metric()` 的 `service_cost_per_customer` 分支改為 `self._read(...) or self._absent("M14")` | 直接拋 `AttributeError: 'NoneType' object has no attribute 'version'`（在呼叫 `data.version` 時，因為 `facts.metric(...)` 本身已回傳 `None`） | 過；回傳 `Dataset("M14-unavailable", (), ("M14 尚無本租戶的可讀來源。",))`，不拋例外 |
| 5 | `module_facts.py:821-822`（修正前行號）的 `"synthetic_cost_statement" if statement else None`：任何注入來源只要有統計資料就一律標記為 `synthetic_cost_statement`，正式（非測試）來源與合成來源、政策核定與否均無法區分 | `test_economy_withholds_contribution_for_a_non_synthetic_source_without_confirmed_policy`、`test_economy_treats_the_synthetic_world_adapter_as_the_one_policy_approved_test_source` | `economy()` 新增 `policy_approved = isinstance(self.cost_statement_source, SyntheticWorldCostStatementPort)`；`_ledger` 在 `statement` 存在但 `policy_approved` 為否時追加政策缺口，`close_state` 依 `policy_approved` 分為 `synthetic_cost_statement`／`awaiting_policy_approval` | `test_economy_withholds_contribution_...` 失敗：`gaps` 僅含既有的成本完整性缺口，未見政策缺口（`close_state` 仍固定為 `synthetic_cost_statement`） | 過；非 `SyntheticWorldCostStatementPort` 的注入來源一律追加「正式成本來源尚未取得核定分攤政策，淨貢獻維持未知。」缺口、`close_state == "awaiting_policy_approval"`；明確注入 `SyntheticWorldCostStatementPort` 時不追加該缺口、`close_state == "synthetic_cost_statement"` |

舊候選反例重跑（`git stash` 單獨還原 `cost_statement_port.py`、
`module_facts.py` 兩檔到候選 `5c1f7149` 內容，測試檔維持修正版）：
`tests/modules/analytics/test_ux5_authoritative_cost_statement.py`
30 項中 14 敗、16 過，退出 1，64.51 秒；失敗項與上表一一對應（另有
7 項 `test_mismatched_or_missing_candidate_keeps_cost_unknown`／
`test_matches_is_the_single_tenant_period_cutoff_version_gate` 參數化反例
一併失敗，因其共用同一個未修正的 `matches`）。還原修正後同一組測試
30 過、0 敗，退出 0。

## 逐項驗收（第二輪更新）

| 驗收項 | 程式依據 | 新測試 | 結果 |
| --- | --- | --- | --- |
| 成本清冊可經明確注入的唯讀介面取得且正式來源缺件不回落合成資料 | `cost_statement_port.py::CostStatementPort`；`module_facts.py::ModuleFacts.__init__/_statement` 只呼叫 `self.cost_statement_source.read`，`cost_statement_source is None` 時直接回 `None`，不再有 `or SyntheticWorldCostStatementPort(world)` 隱式預設 | `test_no_injected_source_keeps_cost_unknown_without_reading_anything`、`test_an_explicitly_injected_but_falsy_port_is_preserved_and_read_once`、`test_explicit_port_is_read_even_when_the_world_registry_disagrees`、`test_source_failure_keeps_cost_unknown_and_never_falls_back_to_world_registry` | 通過。未注入時 `cost_statement_source` 為 `None` 且不呼叫任何物件；注入但 falsy 的 port 仍被保留並讀取一次；注入來源被優先讀取，即使 world 登錄表另有一筆不同版本的清冊；注入來源拋例外時成本與淨貢獻維持未知，不回落讀該登錄表 |
| 租戶及期間及截至時間及版本不符均拒絕採計並保持成本與淨貢獻未知 | `cost_statement_port.py::matches` 是唯一的租戶／期間／`as_of`／版本核對關卡，對任何來源一致套用；集中拒絕空白或非字串版本，並以 `try/except` 拒絕不可比較的 `recorded_at` | `test_mismatched_or_missing_candidate_keeps_cost_unknown`（9 例，含錯租戶、錯起迄、晚於 as_of、缺版本、空白版本、非字串版本、不可比較時間、無來源）、`test_matches_is_the_single_tenant_period_cutoff_version_gate`（同 9 組反例＋ 1 組正例，共 10 例）、`test_naive_recorded_at_keeps_cost_unknown_across_view_records_and_economy_without_raising` | 通過，20 例全數維持未知或依預期布林值，三個讀取入口（view／records／economy）對不可比較時間皆不拋例外 |
| 同一快照的摘要與下鑽使用一致來源版本且重讀不重複成本 | `module_facts.py::ModuleFacts._statement` 以 `(tenant, period)` 記憶化，`metric()`／`economy()` 共用同一候選；快照改變才重讀 | `test_summary_and_drilldown_share_the_injected_sources_version_at_one_snapshot`、`test_one_snapshot_reads_the_port_once_and_never_mixes_a_later_version`、`test_a_new_snapshot_recovers_with_a_fresh_read` | 通過。摘要、下鑽、economics 與重讀共 4 次呼叫站只讀 1 次 port；交替回傳不同版本的 port 不會在同一快照混入後來的版本；不同 `(tenant, period)` 快照正確重讀（`port.calls` 由 1 增至 2） |
| 合成來源只經明示測試路徑使用且既有成本完整性與截止時間測試維持通過 | `SyntheticWorldCostStatementPort` 是唯一仍讀 `world.modules["M14"].services` 的位置，僅在呼叫端明確建構並注入時使用；`economy()`／`_ledger` 以 `isinstance(self.cost_statement_source, SyntheticWorldCostStatementPort)` 判定是否為已核定政策的測試來源，非此來源一律追加政策缺口、`close_state="awaiting_policy_approval"`，淨貢獻維持未知 | `test_economy_withholds_contribution_for_a_non_synthetic_source_without_confirmed_policy`、`test_economy_treats_the_synthetic_world_adapter_as_the_one_policy_approved_test_source`；既有呼叫端 `qa/test_ux_v4_analytics.py`、`test_ux5_cost_completeness.py`、`test_ux5_cost_source_evidence.py` 改為明確注入 `SyntheticWorldCostStatementPort`（見「版本與定位」的第二輪更新說明） | 通過（見下方可重跑命令與結果）。非合成來源正確追加政策缺口並停採淨貢獻；明確注入合成 adapter 時行為與第一輪一致（`close_state="synthetic_cost_statement"`，三鏈測試仍得 `contribution="103099.99"`） |
| 新候選完成獨立審查與必要 CI並明列正式供應端及宿主注入尚缺的接線 | `apps/api/src/longhao_platform/http.py:163` 的 `create_app` 仍以 `ModuleFacts(lambda: existing_world(runtime), runtime.store)` 建構，未注入任何 `cost_statement_source`——正式 M14 供應端、該處的宿主注入，以及正式政策核定機制，是本卡明確保留、尚未接線的缺口，已記於 `cost_statement_port.py`／`module_facts.py` 的 docstring 與 `README.md` | 不適用（待 Codex 獨審與必要 CI；合併與母卡接回另記） | 待辦：新候選交 Codex 獨立審查，CI 結果由 candidate lifecycle 記錄 |

## 可重跑命令與實跑結果（第二輪更新）

Python 3.12.3、pytest 9.2.0。從倉庫根目錄執行，`export
PYTHONPATH=.:apps/api/src`、`export LONGHAO_DECISION_SQLITE_PATH=:memory:`。

```sh
python3 -B -m pytest -q tests/modules/analytics/test_ux5_authoritative_cost_statement.py
python3 -B -m pytest -q tests/modules/analytics/
python3 -B -m pytest -q qa/test_ux_v4_analytics.py
python3 -B -m pytest -q qa/test_ux_v4_uat.py tests/e2e/ux5_uat/test_analytics.py \
  tests/modules/analytics/test_ux5_improvement_handoff.py tests/modules/analytics/test_ux5_snapshot_consistency.py
```

- 新測試（第一輪 17 項擴為 30 項，含五項 finding 的永久重現）30 過、0 敗、
  0 略過，退出 0（單獨執行 77.75 秒，1 則既有的 Starlette TestClient httpx
  棄用警告，與本卡無關）。
- 既有 `tests/modules/analytics/` 整套（含 `test_ux5_cost_completeness.py`、
  `test_ux5_cost_source_evidence.py`、`test_ux5_source_cutoff.py`、
  `test_ux5_ledger_source_cutoff.py` 等既有成本完整性與截止時間測試，以及
  新測試本身）298 過、0 敗、0 略過，退出 0，248.74 秒。
- `qa/test_ux_v4_analytics.py`（含
  `test_module_three_chain_postings_reconcile_to_one_cost_statement` 的
  `[155959Z]`／`[160000Z]` 兩個參數化案例，改為明確注入後重跑）22 過、
  0 敗、0 略過，退出 0，92.90 秒。
- 其餘引用 `service_cost_per_customer` 或 `ModuleFacts` 但未在上方清單的
  受影響 QA（`qa/test_ux_v4_uat.py`、`tests/e2e/ux5_uat/test_analytics.py`、
  `test_ux5_improvement_handoff.py`、`test_ux5_snapshot_consistency.py`，
  均未建構 `CostStatement`／`ModuleFacts`，故不受本卡影響）105 過、0 敗、
  0 略過，退出 0，62.43 秒。
- 第二輪的五項 finding 重現與修正前後結果，見上方「第二輪退修」表格；
  舊候選（`git stash` 還原）下該 30 項測試 14 敗、16 過，退出 1；修正版下
  30 過、0 敗，退出 0。
- 上一輪「缺陷重現」一節的基準指令在 base
  `63402fca29af476ac43fec33a63c9aa09834abe0` 的 archive 下以
  `TypeError` 退出（非 0），證實修改前的缺陷；本卡程式碼下同一指令
  不再拋出該例外（未重跑，行為未變）。

本卡無 API、事件、資料型別、migration、資料庫寫入、正式設定或外部服務
變更，只修改既有 Python 介面檔與測試檔。未執行瀏覽器、`docker compose`
或正式 PG；`tests/e2e/ux4_uat/windows/` 下的手動 UAT 情境需要真正啟動的
環境，此 VM 依既有限制未啟站驗證，故未重跑——該情境的 `scenario_fixture.py`
同樣依賴已移除的隱式預設（透過 `create_app` 寫入 `world.modules["M14"].services`），
與 `qa/test_ux_v4_analytics.py` 的三鏈測試屬同一類缺口，但因無法在本 VM
執行而未重跑確認，留待下一張能啟動瀏覽器／Windows Edge 環境的卡片處理。
正式 M14 供應端、其宿主注入（`http.py:163`）與正式分攤政策核定機制、與
母卡的完整經營分析驗收仍待後續卡片與母卡處理。

## 第三輪：CI 離線夾具缺口與修正

候選 `66267c5a547dc38ab8ec68d07542f81ecd8217c1` 交 Codex 獨審後，CI run
`50910973445` job `157155275456` 回報失敗。此套件
（`tests/e2e/ux4_uat/windows/`）不需真正啟動瀏覽器或 Windows 桌面——
`test_scenario_fixture.py`／`test_manual_scenarios.py` 經
`build_fixture()` 直接以 `runpy` 在行程內執行
`apps/admin/tests/serve-workbench.py` 並呼叫產出的 ASGI app，不經網路，
故可在本 VM 以一般 `pytest` 離線重現與驗證，不受前述瀏覽器限制。

**重現（修正前，`git stash` 還原 `run_windows.py` 到候選
`66267c5a` 內容）：**

```sh
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q \
  tests/e2e/ux4_uat/windows/test_scenario_fixture.py::test_taipei_periods_and_recognition \
  tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_manual_preserves_replay_scenarios --tb=line
```

結果：2 敗、退出 1，與 CI 逐字相符——兩案例均在
`test_scenario_fixture.py:125` 的 `check_ledger`
斷言 `assert sum(source_cost) == Decimal('900.01')` 得
`AssertionError: assert 0 == Decimal('900.01')`。

**根因：** 本卡第二輪移除 `module_facts.py::ModuleFacts.__init__` 的隱式
`cost_statement_source or SyntheticWorldCostStatementPort(world)` 預設後，
`apps/api/src/longhao_platform/http.py:163`
（`create_app` 內 `ModuleFacts(lambda: existing_world(runtime),
runtime.store)`，**本卡明訂保留、不得修改的正式宿主注入缺口**）
不再取得任何清冊來源，`cost_statement_source` 維持 `None`。
`tests/e2e/ux4_uat/windows/scenario_fixture.py:155-160` 的 `midnight()`
仍直接寫入 `world.modules["M14"].services["analytics_cost_statement"]`，
這個鍵正是 `SyntheticWorldCostStatementPort.read()` 讀取的來源——此測試
夾具本就是合成埠的消費端，只是本卡修正正式隱式回落後，`serve-workbench.py`
啟動的正式 host 不再有任何管道把這筆合成資料接到 `ModuleFacts`。

**修正（`tests/e2e/ux4_uat/windows/run_windows.py::build_fixture`）：**
不改 `http.py`、不恢復正式隱式回落、不變動既有斷言（`900.01` 維持）。
在 `runpy.run_path` 執行 `serve-workbench.py` 期間，以
`unittest.mock.patch.object(ModuleFacts, "__init__", ...)` 暫時包覆
建構子；包覆版只在呼叫端未顯式傳入 `cost_statement_source`
（即 `http.py:163` 這條不可修改的正式呼叫）時，代入
`SyntheticWorldCostStatementPort(world)` 再呼叫原建構子，顯式注入的呼叫
（本卡其餘測試、`qa/test_ux_v4_analytics.py` 等）不受影響、原樣傳遞。
範圍與既有手法（`apps/admin/tests/serve-workbench.py` 對
`world.service('M09','channel_send').send` 的 monkeypatch）一致：只在
這個離線測試夾具的行程內，比照缺件的宿主注入，不碰共享原始碼。

**修正後重現同一組案例：**

```sh
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q tests/e2e/ux4_uat --tb=short
```

42 passed（77 subtests passed），退出 0，162.93 秒；涵蓋前述兩個失敗案例
在內的整套 `tests/e2e/ux4_uat/`（`smoke`／`replay`／`manual` 三種
fixture mode 皆經過，含本卡修改的 `build_fixture()`）。還原修正前
（`git stash` 單獨還原 `run_windows.py`）僅重跑上述兩案例得 2 敗、退出 1，
修正後同一組 42 項整套通過、退出 0。

**write_scopes 範圍擴充申請：**
`tests/e2e/ux4_uat/windows/run_windows.py` 不在本卡原始
`write_scopes` 清單，但其既有斷言（`900.01`）在本卡第二輪移除正式隱式
回落後必然失敗，且修正範圍與第二輪已核准擴充的
`test_ux5_cost_source_evidence.py`（比照 `platform_http.create_app` 內
`ModuleFacts` 的同手法）屬同一類別：修正被本卡移除之隱式預設所破壞的
離線測試呼叫端，不放寬任何既有斷言、不回復正式隱式回落。依本卡既有先例
一併記錄於此，供 Codex／Supervisor 核對是否需要正式更新 `write_scopes`。

**本輪未變動：** `cost_statement_port.py`、`module_facts.py`、
`domain.py`、`README.md` 與前兩輪一致，未再修改；`tests/modules/analytics/`
30 項新測試與既有套件未受影響（本輪只改離線 e2e 測試夾具）。
`http.py:163` 宿主注入、正式 M14 供應端、正式分攤政策核定機制，與母卡的
完整經營分析驗收仍是本卡明確保留、待後續卡片與母卡處理的缺口，未在本輪
變更。

## 第三輪（續）：Codex 第二次獨審的三項 finding

Codex 第二次獨審 `codex-20261221T231349Z-c4906a17`（PR #415，候選
`5954f4f603589094a6bac41eb76fea31e24ba1b5`，base
`1b59eb74f4571b19930fc34788bfdbc3e1c78ecf`）對本卡提出三項 finding，均落在
本輪新增／修正的 `module_facts.py`、`cost_statement_port.py` 本體（不涉前
一節的離線 e2e 夾具）。以下逐項列出舊候選缺陷、重現測試、修正與驗證結果；
三項均已修正並以永久 pytest 案例重現。

| Finding | 舊候選缺陷 | 重現測試 | 修正 | 驗證結果 |
| --- | --- | --- | --- | --- |
| 1 | 舊 `_statement()` 只用單一 `_statement_snapshot`／`_statement_result` 欄位記憶化，造訪第二個不同 `(tenant, period)` 會直接淘汰第一個，之後回到第一個快照會重讀 port 並可能拿到不同版本；且無鎖，兩執行緒同時解析同一個尚未快取的快照可各自呼叫 port、各自落在不同版本／結果，因 `http.py:163` 的 `create_app` 整個行程生命週期只建構一個 `ModuleFacts` 並跨請求重用 | `test_interleaved_snapshots_keep_their_own_cached_version`（第 322 行）、`test_concurrent_reads_of_one_snapshot_do_not_race_to_different_versions`（第 346 行，以 `threading.Event` 強制製造競態）、`test_old_snapshots_are_evicted_so_the_cache_does_not_grow_without_bound`（第 393 行） | `module_facts.py:218` `_SNAPSHOT_CACHE_LIMIT = 32`；`__init__`（:238-239）改為 `self._statement_lock = threading.Lock()` 搭配 `self._statement_cache: OrderedDict[tuple[str, Period], CostStatement \| None]`，不再是單一欄位；`_statement`（:736-765）在 `self._statement_lock` 範圍內做「查快取→讀 port→寫回快取」整段的 check-read-insert，並以 `move_to_end`／`popitem(last=False)` 做 LRU，超過 32 筆即淘汰最舊快照 | 還原舊 `module_facts.py`（新 `cost_statement_port.py` 保留）：`PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q tests/modules/analytics/test_ux5_authoritative_cost_statement.py --tb=line`，39 項中 8 敗、31 過，退出 1，此 finding 對應的 3 項全數落在失敗清單中。修正版下同一指令 39 過、0 敗、退出 0，約 98 秒 |
| 2 | `economy()`／`_ledger` 已用 `policy_approved = isinstance(cost_statement_source, SyntheticWorldCostStatementPort)` 擋淨貢獻，但 `metric()` 的 `service_cost_per_customer` 分支（`view()` 摘要、`records()` 下鑽，以及 `improvement_handoff.preview()` 皆會經此分支）沒有同一道閘，未核定政策的正式來源仍會被分攤並對外吐出真實逐戶成本數字 | `test_summary_drilldown_and_economics_all_withhold_allocation_without_confirmed_policy`（第 457 行，同時檢查 `view()`、`records()`、`economy()` 三個入口皆保留未知）、`test_improvement_preview_does_not_treat_an_unapproved_policy_source_as_a_baseline`（第 475 行，檢查 `ImprovementHandoff.preview()` 對未核定來源改拋 `PlatformError("IMPROVEMENT_SOURCE_CHANGED")` 而非把未核定分攤當基準） | `module_facts.py:248` 的 `self.policy_approved = isinstance(cost_statement_source, SyntheticWorldCostStatementPort)` 改在 `__init__` 算一次並下傳；`_unit_cost(state, tenant, period, statement, policy_approved)`（:768-778）在尚未檢查成本類別完整性前，`not policy_approved` 即直接回 `Dataset(version, gaps=(POLICY_GAP,))`（無樣本）；`_ledger`（:827-832）改呼叫同一個 `ModuleFacts._unit_cost(...)` 取得 gaps，不再自行另外 append，三個入口共用同一道閘、同一句訊息：`POLICY_GAP = "正式成本來源尚未取得核定分攤政策，成本與淨貢獻均維持未知。"`（module_facts.py:49，取代原本只涵蓋淨貢獻的「淨貢獻維持未知」措辭） | 還原舊 `module_facts.py` 同一輪跑出的 8 敗中含 `test_summary_drilldown_and_economics_all_withhold_allocation_without_confirmed_policy`；另有三項第二輪既有測試因改走 `FakePort`／`AlternatingPort`（非 `SyntheticWorldCostStatementPort`）而需把預期缺口文字由 `CATEGORY_GAP`（「期間成本來源不完整或相互衝突。」）更新為 `POLICY_GAP`──`test_explicit_port_is_read_even_when_the_world_registry_disagrees`、`test_one_snapshot_reads_the_port_once_and_never_mixes_a_later_version`、`test_summary_and_drilldown_share_the_injected_sources_version_at_one_snapshot`，三項同樣在舊候選重現時失敗。修正版下與 finding 1 同一次 39 過、0 敗、退出 0 的整套結果中一併通過 |
| 3 | `cost_statement_port.py::matches` 未限制 `statement.version` 長度，超過 `api/openapi.yaml` `AnalyticsSource.version` 的 `maxLength: 160`（此值被渲染進的所有欄位中最嚴格的一個；下鑽紀錄 `Evidence.version` 走這條，較寬鬆的頂層 `source_version` 欄位可到 1000）的版本可通過核對關卡，之後才在回應 schema 驗證階段才失敗 | `test_mismatched_or_missing_candidate_keeps_cost_unknown` 參數化清單新增 `"v" * (MAX_VERSION_LENGTH + 1)`（"overlong-version" 案例）；`test_matches_is_the_single_tenant_period_cutoff_version_gate` 新增 160 字元（應為 `True`）與 161 字元（應為 `False`）兩組邊界案例；新增 `test_overlong_version_never_reaches_view_records_or_economy_responses`（第 241 行），確認過長版本不會經 `view`／`records`／`economy` 任何一個入口外洩 | `cost_statement_port.py:34` 新增模組層級常數 `MAX_VERSION_LENGTH = 160`；`matches()`（:48-62）在既有核對條件外加上 `len(statement.version) > MAX_VERSION_LENGTH` 即拒絕 | 還原舊 `cost_statement_port.py`（新 `module_facts.py` 保留）：模組直接 `ImportError: cannot import name 'MAX_VERSION_LENGTH'`，確認舊候選不存在此常數／邏輯。另以獨立腳本在真正啟動的 `PlatformRuntime`／`SyntheticWorld` 租戶與期間下，內嵌重建舊 `matches()` 函式本體（與候選 `5954f4f6` 邏輯相同）直接驗證：對 161 字元版本，舊邏輯回傳 `True`（錯誤接受），新 `matches()` 回傳 `False`（已於上述 39 過整套結果中驗證通過） |

三次還原驗證小結：還原舊 `module_facts.py`（新 `cost_statement_port.py`
保留）執行 `PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -B -m pytest -q
tests/modules/analytics/test_ux5_authoritative_cost_statement.py --tb=line`：
39 項中 8 敗（即上表 finding 1、2 對應的全部 8 項）、31 過，退出 1。還原舊
`cost_statement_port.py`（新 `module_facts.py` 保留）：模組匯入即失敗
（`ImportError: cannot import name 'MAX_VERSION_LENGTH'`），對應 finding 3。
全數還原為修正版後，同一指令 39 過、0 敗、退出 0，約 98 秒。以上還原均透過
`git show stash@{0}:<path> > <path>` 的內容替換完成，未對 git 歷史做任何
破壞性改寫。

修正版下另外重跑既有回歸套件確認未受影響：
`PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B
-m pytest -q tests/modules/analytics/` 307 過、0 敗、退出 0（379.27 秒，含
本次新增與更新的 39 項）；`qa/test_ux_v4_analytics.py`（含三鏈
`test_module_three_chain_postings_reconcile_to_one_cost_statement` 兩個
參數化案例）22 過、0 敗、退出 0（145.06 秒）；
`qa/test_ux_v4_uat.py tests/e2e/ux5_uat/test_analytics.py` 55 過、0 敗、
退出 0（110.62 秒）；離線 e2e `tests/e2e/ux4_uat`（上一節「第三輪」修正的
`build_fixture()` monkeypatch 涵蓋，確認本輪的鎖與快取變更未影響該夾具）
42 過（77 subtests）、0 敗、退出 0（159.14 秒）。

**本輪（續）未變動：** 本次修正僅觸及 `module_facts.py`、
`cost_statement_port.py` 本體與
`tests/modules/analytics/test_ux5_authoritative_cost_statement.py`；
`domain.py`、前一節「第三輪」修正的
`tests/e2e/ux4_uat/windows/run_windows.py` 均未再改動，`README.md` 已同步
更新敘述（版本長度關卡、快照快取上限與並行序列化、三入口停採分攤）。
`http.py:163`（`create_app` 內 `ModuleFacts(lambda: existing_world(runtime),
runtime.store)` 不注入任何 `cost_statement_source`）的正式宿主接線、正式
M14 供應端，以及正式分攤政策核定機制，三者仍是本卡明確保留、本輪同樣未
處理、待後續卡片與母卡接線的缺口。

## 第四輪：Codex 第三次獨審的兩項 finding

Codex 第三次獨審 `codex-20261222T013646Z-fc573ea0`（PR #415，候選
`f8ffb75b78c2cba0136de2a5a537b7b62311bbc8`，merge-base
`1b59eb74f4571b19930fc34788bfdbc3e1c78ecf`）提出兩項 finding。finding 1
與第二次獨審（`c4906a17`）finding 1 觸發條件相同（同一 `(tenant, period)`
快照因快取淘汰而重讀，可能混入不同版本），屬同一缺陷連續第二輪退修；依
`AI_COLLABORATION_GUIDE.md` §0.7，本輪先以下列最小重現與定位邊界，再由原
owner 接續修復單元，不逕行重送原封不動的候選。

| Finding | 舊候選缺陷 | 重現測試 | 修正 | 驗證結果 |
| --- | --- | --- | --- | --- |
| 1 | `module_facts.py:218` 的 `_SNAPSHOT_CACHE_LIMIT = 32` 讓 `_statement_cache` 這個只記「最近 32 個快照」的 LRU 同時扮演「版本核對依據」：一旦某快照的重量級條目被淘汰，`_statement`（舊版 :757 附近的 `candidate = self.cost_statement_source.read(...)`）重讀 port 時沒有任何既定版本可比對，交錯查詢其他快照足以把它擠出快取，之後重讀可能拿到不同版本而被當成同一快照的結果。只調高上限數字無法根本解決——任何固定容量都有可達到的淘汰邊界，Codex 在兩輪 reopen 都以「交錯 32 個以上其他快照後回頭重讀」的手法重現 | `test_eviction_boundary_rejects_a_drifted_re_read_instead_of_silently_mixing_versions`（新增，以 `AlternatingPort(v1, v2)` 先建立 `PERIOD` 快照得 `v1`，再交錯 `_SNAPSHOT_CACHE_LIMIT + 4` 個不相干的其他快照淘汰它，重讀同一 `PERIOD` 時 port 已改答 `v2`）、`test_eviction_boundary_still_recovers_when_the_re_read_matches_the_original_fingerprint`（新增，確認淘汰本身不會永久封鎖一個答案穩定的來源，只有「與先前已解析版本不符」才會被拒） | `ModuleFacts.__init__`（module_facts.py:258）新增 `self._statement_fingerprints: dict[(tenant, period), (version, recorded_at)]`，與 `_statement_cache` 分離、不隨其 LRU 淘汰。`_statement`（module_facts.py:755，核對與寫入在 :780-791）在候選通過 `matches` 之後，若該快照尚無記錄（`known = self._statement_fingerprints.get(snapshot)` 於 :782 為 `None`）即存入其 (版本, 入帳時間) 作為指紋（:784）；若已有記錄但新候選的指紋不符（:785-791），則本次結果改為 `None`（維持未知），不覆寫原記錄。指紋只在候選「成功解析」（非 `None`）時才寫入，來源持續失敗的快照不會被誤鎖，之後成功時仍可正常建立第一個指紋。`_statement_cache` 的 LRU 上限（32）維持不變，只負責界限住 `CostStatement` 本體（`costs` 清單可任意大）的記憶體，不再是唯一的版本核對依據 | 以 `git show HEAD:<path>` 將 `module_facts.py`、`cost_statement_port.py` 兩檔還原到候選 `f8ffb75b`（修正前）內容、測試檔維持本輪新增版本，執行同一條 `pytest` 指令（見下）：46 項中 5 敗、41 過，退出 1，其中 `test_eviction_boundary_rejects_a_drifted_re_read_instead_of_silently_mixing_versions` 得 `AssertionError: assert 'v2' == 'm13-fulfillment-v1'`（`records()` 的下鑽直接吐出了被淘汰重讀出的 `v2`，而非先前已確立的 `v1` 或維持未知），與 Codex 重現描述的「混版」行為一致。還原回修正版後同一指令 46 過、0 敗、退出 0，100.39 秒（還原前 102.31 秒）|
| 2 | `cost_statement_port.py:58-62` 的 `matches` 只檢查 `statement.version` 的長度，未檢查每筆 `CostInput.evidence.version`；`module_facts.py::_unit_cost`（:841 的 `members[chain][invoice.customer_id] = Evidence(..., version)` 及 :847 的 `refs = tuple(members[chain].values()) + tuple(c.evidence for c, split in splits if chain in split)`）把每筆成本的 `evidence.version` 原樣吐進 `records()` 的 `sources[*].version` 與 `economy()` 的分攤證據，可能超過 `api/openapi.yaml` `AnalyticsSource.version` 的 `maxLength: 160`，只在回應 schema 驗證階段才失敗 | `test_matches_bounds_the_length_of_a_cost_evidence_version`（新增，160/161 字元邊界）、`test_matches_leaves_a_blank_or_non_string_cost_evidence_version_to_period_costs`（新增，確認空白／全空白／`None`／非字串版本仍通過 `matches`）、`test_overlong_cost_evidence_version_never_reaches_records_or_economy_responses`（新增，確認 `view`／`records`／`economy` 三入口都不會吐出超長的成本證據版本） | `cost_statement_port.py` 新增 `_overlong_evidence_version(version)` 輔助函式（僅 `isinstance`／長度核對，不含空白檢查），`matches` 除原本檢查 `statement.version`（沿用既有 `_valid_version`，含空白檢查）外，新增 `any(_overlong_evidence_version(cost.evidence.version) for cost in statement.costs)` 一併拒絕，但刻意不在此核對逐筆證據版本是否空白或非字串——理由見下方「本輪自我更正」 | 以 `git show HEAD:<path>` 將兩檔還原到候選 `f8ffb75b`（修正前）內容、測試檔維持本輪最終版本，執行同一條 `pytest` 指令（見下）：48 項中 3 敗、45 過，退出 1，161 字元案例 `assert True is False`、端對端案例 `assert 'explicit-port-v1' == 'm13-fulfillment-v1'`，顯示超長證據版本仍被接受並外洩。還原回修正版後同樣全數通過 |

**本輪自我更正（finding 2 的第一版修正曾造成回歸，已在送審前攔截修正）：**
第一版修正曾讓 `matches` 以與 `statement.version` 相同的 `_valid_version`（含空白、非字串核對）核對每筆 `CostInput.evidence.version`，執行既有完整
`tests/modules/analytics/` 套件時發現造成 1 項回歸失敗：
`test_ux5_cost_source_evidence.py::test_http_evidence_recovery_permissions_and_tenant_isolation`
第 179 行 `assert GAP in economy["gaps"] ...` 得到
`AssertionError`——該測試在第 159 行刻意把 `LABOR.evidence.version` 改成空字串，
目的是驗證 `service.py::period_costs`（:95，`_valid_revision` 核對）對單筆成本
缺少有效來源證據時，回傳**該特定缺口**（`GAP = "成本紀錄缺少截止前有效來源
證據，無法分攤。"`），而非讓整張清冊直接不可用。第一版修正在 `matches` 這個
「整張清冊通過或拒絕」的單一關卡就把空白版本的候選整個拒收，`_statement`
因此回傳 `None`，`_ledger` 改落入 `statement` 不存在時的
`M14_LEDGER_GAP`（"尚缺同期間成本及有效服務戶清冊。"），蓋掉了
`period_costs` 原本更精確的診斷，造成既有測試斷言不符。改為新增專一的
`_overlong_evidence_version`，只在 `matches` 核對長度，空白／非字串一律留給
`period_costs` 以既有機制處理，重跑同一回歸套件後 1 項回歸消失、其餘不受
影響（見下方「本輪額外回歸」）。

還原指令與結果（`git show HEAD:apps/api/src/modules/analytics/{cost_statement_port,module_facts}.py`
覆寫兩檔內容，測試檔維持本輪最終版本，未對 git 歷史做任何破壞性改寫，還原後
立即以相同內容覆寫回修正版）：

```sh
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1 \
  python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short \
  tests/modules/analytics/test_ux5_authoritative_cost_statement.py
```

測試檔本輪新增 9 項，原 39 項擴為 48 項。還原（舊候選 `f8ffb75b`）：
48 項中 3 敗、45 過，退出 1，104.41 秒。修正版：48 過、0 敗，退出 0，
100-105 秒區間（兩次實跑分別為 100.39 秒、104.97 秒）。

## 逐項驗收（第四輪更新）

| 驗收項 | 程式依據 | 新測試 | 結果 |
| --- | --- | --- | --- |
| 同一快照的摘要與下鑽使用一致來源版本且重讀不重複成本（涵蓋快取淘汰邊界） | `module_facts.py::ModuleFacts._statement_fingerprints` 與 `_statement` 的指紋核對（不受 `_statement_cache` LRU 淘汰影響） | `test_eviction_boundary_rejects_a_drifted_re_read_instead_of_silently_mixing_versions`、`test_eviction_boundary_still_recovers_when_the_re_read_matches_the_original_fingerprint` | 通過。交錯淘汰後重讀若與先前已解析版本不符，維持未知（回落 `m13-fulfillment-v1`），不會混入新版本；來源穩定時淘汰後仍可正常重讀同一版本 |
| 租戶及期間及截至時間及版本不符均拒絕採計並保持成本與淨貢獻未知（涵蓋成本憑據版本長度） | `cost_statement_port.py::matches` 的 `_overlong_evidence_version` 核對每筆 `CostInput.evidence.version` 長度，空白／非字串留給 `service.py::period_costs` | `test_matches_bounds_the_length_of_a_cost_evidence_version`、`test_matches_leaves_a_blank_or_non_string_cost_evidence_version_to_period_costs`、`test_overlong_cost_evidence_version_never_reaches_records_or_economy_responses` | 通過。160 字元成本證據版本可採計，161 字元一律拒絕且不經任一入口外洩；空白／全空白／`None`／非字串版本仍通過 `matches`，改由 `period_costs` 以既有精確缺口處理，既有 `test_ux5_cost_source_evidence.py` 整套不受影響 |
| 新候選完成獨立審查與必要 CI並明列正式供應端及宿主注入尚缺的接線 | 同前三輪：`http.py:163` 仍未注入任何 `cost_statement_source` | 不適用（待 Codex 獨審與必要 CI；合併與母卡接回另記） | 待辦：新候選交 Codex 獨立審查，CI 結果由 candidate lifecycle 記錄 |

## 第四輪額外回歸（修正版）

```sh
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1 \
  python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/modules/analytics/
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1 \
  python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short qa/test_ux_v4_analytics.py
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1 \
  python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short qa/test_ux_v4_uat.py tests/e2e/ux5_uat/test_analytics.py
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/e2e/ux4_uat
```

- `tests/modules/analytics/`（含本輪新增與更新的 48 項）316 過、0 敗、
  退出 0，413.70 秒——包含先前因 finding 2 第一版修正而回歸失敗的
  `test_ux5_cost_source_evidence.py::test_http_evidence_recovery_permissions_and_tenant_isolation`，
  確認已隨上述自我更正一併消除，無其餘回歸。
- `qa/test_ux_v4_analytics.py`（含三鏈測試兩個參數化案例）22 過、0 敗，
  退出 0，169.87–180.96 秒（兩次實跑）。
- `qa/test_ux_v4_uat.py tests/e2e/ux5_uat/test_analytics.py` 55 過、0 敗，
  退出 0，109.67 秒。
- 離線 e2e `tests/e2e/ux4_uat`（第三輪 `run_windows.py` monkeypatch 涵蓋）
  42 過（77 subtests）、0 敗，退出 0，252.35–264.72 秒（兩次實跑）。

**本輪未變動：** `domain.py`、`tests/e2e/ux4_uat/windows/run_windows.py`
均未再改動。`README.md` 已同步更新敘述（快照指紋不隨 LRU 淘汰消失、成本
憑據版本長度與頂層版本套用同一條規則，空白／非字串憑據版本仍留給
`period_costs` 處理）。`http.py:163` 正式宿主接線、正式
M14 供應端與正式分攤政策核定機制，三者仍是本卡明確保留、待後續卡片與
母卡接線的缺口，本輪未處理。

## 第五輪：Codex 第四次獨審的一項 finding

Codex 第四次獨審（候選 `7502180882f2067783b0534b86008ff0121ba3b8`，PR #415，
merge-base `1b59eb74f4571b19930fc34788bfdbc3e1c78ecf`）回歸自行重跑確認
（`test_ux5_authoritative_cost_statement.py` 48 過、`tests/modules/analytics/`
全套 316 過、`qa/test_ux_v4_analytics.py` 22 過，均 0 敗退出 0，與本檔前段所載
一致）、CI（50966480493）亦 success。退回一項新 finding——非前三輪已修
finding 的重現，而是第四輪 finding 9 修正本身（`_statement_fingerprints`）
引入的新缺口，屬本卡第一次就此觸發條件退修。

| Finding | 舊候選缺陷 | 重現 | 修正 | 驗證結果 |
| --- | --- | --- | --- | --- |
| 1 | `module_facts.py:258`（候選 `75021808`）新增的 `self._statement_fingerprints` 是沒有 LRU、沒有任何淘汰的普通 `dict`，只在 `_statement`（:782-791）寫入、從不刪除；key 是 `(tenant, period)`，而 `service.py:290` 的 `_context` 在省略 `as_of` 查詢參數時以 `self.clock()`（請求當下時刻）當 `Period.parse` 的 `as_of`，生產環境每個未明確指定 `as_of` 的分析請求都解析出獨一無二的 `Period`——只要該次讀取成功通過 `matches()`，就在 `_statement_fingerprints` 留下壽命等同 `http.py:163` 單一常駐 `ModuleFacts` 實例的永久 entry。`_SNAPSHOT_CACHE_LIMIT`（:218 註解：「an instance that lives for the app's lifetime cannot accumulate an unbounded number of cached snapshots」）要防止的正是這種情況，但該上限只擋 `_statement_cache`，`_statement_fingerprints` 完全不受其約束，等於把第四輪才剛關起來的無界累積換了一個字典重新打開 | 以 `git show HEAD:apps/api/src/modules/analytics/module_facts.py` 將該檔還原到候選 `75021808`（修正前）內容，執行 Codex 附帶的重現腳本（呼叫正式 `ModuleFacts._statement`，非 mock；以 `FakePort(bare_statement(version="stable-v1"))` 對 `PERIOD.start/end` 固定不變、`as_of` 以微秒遞增的 500 個相異 `Period` 連續讀取）：`_statement_cache` 維持 32（受上限約束)，`_statement_fingerprints` 長到 500（與讀取次數線性成長），退出 0，重現與 Codex 描述一致。還原前另以 `pytest -k fingerprints_are_bounded` 跑本輪新增的永久回歸測試，得 `AttributeError: 'ModuleFacts' object has no attribute '_FINGERPRINT_LIMIT'`（修正前的類別沒有此屬性），確認新測試能偵測此退修前狀態 | `module_facts.py` 新增 `_FINGERPRINT_LIMIT = _SNAPSHOT_CACHE_LIMIT * 64`（:234）、`self._statement_fingerprints` 型別由 `dict` 改為 `OrderedDict`（:278）。`_statement`（:775）在候選通過指紋核對後（無論新寫入或與既有記錄比對，:800-812），一律 `move_to_end(snapshot)` 再 `while len(...) > _FINGERPRINT_LIMIT: popitem(last=False)`（:813-816），與 `_statement_cache` 既有的 LRU 淘汰手法一致，但上限刻意遠大於 `_SNAPSHOT_CACHE_LIMIT`——指紋只在「冷解析」（candidate 通過 `matches` 之後）才移動位置，不像主快取每次命中都更新，故同一業務操作仍可能重讀的快照，其指紋要比主快取項目晚非常多次其他快照的冷解析才會淘汰，不致走回第四輪 finding 9 的「淘汰後重讀版本漂移」回頭路；長期（遠超過 `_FINGERPRINT_LIMIT` 次其他快照冷解析）未再被觸及的快照本就不是同一次業務操作的重讀，淘汰其指紋是正確行為而非回歸。`README.md` 同步更正「不隨淘汰消失」的敘述為「獨立、有上限的 LRU，上限遠大於主快取」 | 還原前以上述重現腳本及 `pytest -k fingerprints_are_bounded` 確認退修存在（見前欄）。還原回修正版後：同一重現腳本改為 `_statement_cache=32`、`_statement_fingerprints=2048`（即 `_FINGERPRINT_LIMIT`，不再隨讀取次數線性成長，以 5000 次讀取覆驗仍為 2048）；`test_ux5_authoritative_cost_statement.py` 新增 `test_fingerprints_are_bounded_so_a_long_lived_instance_cannot_accumulate_them_without_limit`（含 `limit > _SNAPSHOT_CACHE_LIMIT` 的斷言）：49 過、0 敗，退出 0，138.30 秒；`tests/modules/analytics/` 全套：316 過、0 敗，退出 0；`qa/test_ux_v4_analytics.py`：22 過、0 敗，退出 0（指令與秒數見下） |

還原與重現指令（`git show HEAD:apps/api/src/modules/analytics/module_facts.py`
覆寫該檔內容，測試檔維持本輪最終版本，未對 git 歷史做任何破壞性改寫，還原後
立即以相同內容覆寫回修正版）：

```sh
PYTHONPATH=.:apps/api/src:tests/modules/analytics LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -c '
from datetime import timedelta
from test_ux5_authoritative_cost_statement import bootstrap, bare_statement, FakePort, TENANT, PERIOD
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.domain import Period
runtime, world = bootstrap()
facts = ModuleFacts(lambda: world, runtime.store, cost_statement_source=FakePort(bare_statement(version="stable-v1")))
for i in range(500):
    facts._statement(TENANT, Period(PERIOD.start, PERIOD.end, PERIOD.as_of + timedelta(microseconds=i)))
print(len(facts._statement_cache), len(facts._statement_fingerprints))'
PYTHONPATH=.:apps/api/src:tests/modules/analytics LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short \
  tests/modules/analytics/test_ux5_authoritative_cost_statement.py -k fingerprints_are_bounded
```

還原（候選 `75021808`）：重現腳本印出 `32 500`；回歸測試
`AttributeError: 'ModuleFacts' object has no attribute '_FINGERPRINT_LIMIT'`，
退出 1。修正版：重現腳本印出 `32 2048`（`_FINGERPRINT_LIMIT`，以 5000 次
讀取覆驗仍為 2048，不再線性成長）；回歸測試 1 過、0 敗，退出 0。

## 逐項驗收（第五輪更新）

| 驗收項 | 程式依據 | 新測試 | 結果 |
| --- | --- | --- | --- |
| 同一快照的摘要與下鑽使用一致來源版本且重讀不重複成本（涵蓋快取與指紋雙重淘汰邊界，不得無界累積） | `module_facts.py::ModuleFacts._FINGERPRINT_LIMIT`、`_statement_fingerprints`（`OrderedDict`）與 `_statement` 的 `move_to_end`／`popitem(last=False)` 淘汰 | `test_fingerprints_are_bounded_so_a_long_lived_instance_cannot_accumulate_them_without_limit`（新增）；既有 `test_eviction_boundary_rejects_a_drifted_re_read_instead_of_silently_mixing_versions`、`test_eviction_boundary_still_recovers_when_the_re_read_matches_the_original_fingerprint`（未改動，驗證指紋淘汰上限遠大於主快取時第四輪保護仍成立） | 通過。5000 次相異快照讀取後 `_statement_cache` 維持 32、`_statement_fingerprints` 維持 `_FINGERPRINT_LIMIT`（2048），不隨讀取次數線性成長；既有兩項淘汰邊界版本漂移測試不受影響，繼續通過（見下方「第五輪回歸」實跑 317 過） |
| 新候選完成獨立審查與必要 CI並明列正式供應端及宿主注入尚缺的接線 | 同前四輪：`http.py:163` 仍未注入任何 `cost_statement_source` | 不適用（待 Codex 獨審與必要 CI；合併與母卡接回另記） | 待辦：新候選交 Codex 獨立審查，CI 結果由 candidate lifecycle 記錄 |

## 第五輪回歸

```sh
PYTHONPATH=.:apps/api/src:tests/modules/analytics LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -m pytest tests/modules/analytics/test_ux5_authoritative_cost_statement.py -q
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -m pytest tests/modules/analytics/ -q --tb=short
LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest qa/test_ux_v4_analytics.py -q --tb=short
```

- `tests/modules/analytics/test_ux5_authoritative_cost_statement.py`（本輪
  新增 1 項、原 48 項擴為 49 項）：49 過、0 敗，退出 0，138.30 秒。
- `tests/modules/analytics/` 全套（本輪新增 1 項、原 316 項擴為 317 項）：
  317 過、0 敗，退出 0，327.28 秒。
- `qa/test_ux_v4_analytics.py`：22 過、0 敗，退出 0，122.29 秒。

**本輪未變動：** `domain.py`、`cost_statement_port.py`、
`tests/e2e/ux4_uat/windows/run_windows.py` 均未再改動；`http.py` 宿主注入、
正式 M14 供應端與正式政策核定仍是本卡保留缺件，此輪未重新驗證。

## 第六輪：Supervisor reopen 的一項 finding（與第四輪 finding 9 同一觸發行為，在新門檻下重現）

候選 `8addc75f8fc0169fb057743b365e884641b723d3`（PR #415，merge-base
`1b59eb74f4571b19930fc34788bfdbc3e1c78ecf`）獨審，reviewer 已自行重跑確認
（`test_ux5_authoritative_cost_statement.py` 49 過、本機 `/tmp/v` venv，退出
0，101.59 秒）與本檔前段所載一致，但退回一項 finding：第五輪新增的
`_FINGERPRINT_LIMIT` 有上限 LRU（`_statement_fingerprints`）本身的淘汰邊界，
以更高門檻（2048 次其他快照冷解析）重新打開第四輪 finding 9 描述的版本漂移，
不是單純重複計次，而是同一缺陷觸發行為在新機制下的重現。

| Finding | 舊候選缺陷 | 重現 | 修正 | 驗證結果 |
| --- | --- | --- | --- | --- |
| 1 | `module_facts.py:802`（候選 `8addc75f`）`known = self._statement_fingerprints.get(snapshot)` 為 `None` 時，無法區分「此快照從未解析過」與「此快照解析過，但指紋已被 `_FINGERPRINT_LIMIT` 的 LRU 淘汰」——兩者都回傳 `None`，程式碼只走「視為首次解析，直接存入新指紋並接受候選」這條路徑。當同一 `(tenant, period)` 快照兩次讀取之間，有超過 `_FINGERPRINT_LIMIT`（2048）個其他相異快照成功解析並寫入指紋（:818-820 的 LRU 淘汰擠掉原快照的指紋），下次重讀時即被當成首次解析，照單全收來源新答案的版本，等同第四輪 finding 9 的版本漂移在更高門檻下原樣重現，違反驗收項「同一快照的摘要與下鑽使用一致來源版本」。第五輪新增測試 `test_fingerprints_are_bounded_so_a_long_lived_instance_cannot_accumulate_them_without_limit` 只斷言 `len(fingerprints) <= limit`，未驗證淘汰後重讀同一快照是否仍拒絕版本漂移，未覆蓋此 finding | Supervisor 附帶的最小重現腳本（呼叫正式 `ModuleFacts._statement`，非 mock；`AlternatingPort(v1, v2)` 建立 `PERIOD` 快照得 `v1`，再以 `FillerPort`（對任意期間一律回傳可通過 `matches` 的候選）交錯 `_FINGERPRINT_LIMIT + 10` 個相異快照淘汰其指紋，重讀同一 `PERIOD` 時 port 已改答 `v2`）：還原本檔 `module_facts.py` 至候選 `8addc75f`（修正前）內容、測試檔維持本輪新增版本，執行 `pytest -k fingerprint_eviction`：2 項皆敗，`test_fingerprint_eviction_rejects_a_drifted_re_read_instead_of_treating_it_as_a_first_resolution` 得 `AssertionError: assert CostStatement(..., version='v2', ...) is None`，與 Supervisor 重現描述的「漂移未被攔截」一致。還原回修正版後同一指令 2 過、0 敗 | `module_facts.py` 新增 `_evicted_fingerprints`：固定大小（`_EVICTED_FILTER_BITS = 1<<20`，與讀取次數無關）的 Bloom filter，`_mark_fingerprint_evicted`／`_fingerprint_possibly_evicted` 以 4 個 `blake2b` 雜湊位元讀寫。`_statement_fingerprints` 淘汰一筆（:popitem(last=False)）時同步把該快照標記進此 filter。`_statement`（:813-846）在 `known is None` 時先查 `_fingerprint_possibly_evicted(snapshot)`：若判定「可能已淘汰」則本次結果改為 `None`（與版本不符時的拒絕路徑相同），不寫入新指紋；只有 filter 未標記時才視為真正首次解析並存入指紋。此設計採 Supervisor 建議方向之一「evicted 快照重讀一律視為未知而非當成首次解析」：Bloom filter 保證無偽陰性（曾標記過的快照不會事後被判定未標記），只有偽陽性（極少數真正全新的快照被誤判，結果是多一次不必要的未知，不是漂移），因此只會更保守，不會重開缺口。刻意的代價：指紋一旦被淘汰，之後永遠視為未知，即使來源其實穩定不變也不再復原（見下方「逐項驗收」新增測試 `test_fingerprint_eviction_permanently_withholds_even_a_stable_sources_re_read`）——精確區分「漂移」與「穩定後重讀」需要保留已淘汰的確切指紋內容而非只有「鍵是否曾出現」，同樣是無界記憶體，故未採用。`README.md` 同步記錄此有界記憶體與跨淘汰正確性之間的根本張力及選定方向 | 還原前以上述重現腳本及 `pytest -k fingerprint_eviction` 確認退修存在（見前欄，2 敗）。還原回修正版後：同一重現腳本印出 `v1 None False`（`second` 為 `None`，`(TENANT, PERIOD) in facts._statement_fingerprints` 為 `False`），與 Supervisor 描述的「漂移未被攔截」相反，確認已攔截；`pytest -k fingerprint_eviction` 2 過、0 敗，退出 0，13.92 秒 |

還原與重現指令（`git stash push --keep-index -- apps/api/src/modules/analytics/module_facts.py`
暫存本輪 `module_facts.py` 改動、測試檔維持本輪最終版本，確認退修後立即
`git stash pop` 還原，未對 git 歷史做任何破壞性改寫）：

```sh
PYTHONPATH=.:apps/api/src:tests/modules/analytics LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -c '
from datetime import timedelta
from test_ux5_authoritative_cost_statement import bare_statement, TENANT, PERIOD
from modules.analytics.module_facts import ModuleFacts
from modules.analytics.domain import Period, CostStatement
class AlternatingPort:
    def __init__(self,*a): self.answers=list(a); self.calls=0
    def read(self,t,p):
        r=self.answers[self.calls%len(self.answers)]; self.calls+=1; return r
class FillerPort:
    def __init__(self): self.calls=0
    def read(self,t,p):
        self.calls+=1; return CostStatement(t,p.start,p.end,p.as_of,"filler-v1",frozenset(),())
a=bare_statement(version="v1"); b=bare_statement(version="v2")
port=AlternatingPort(a,b)
facts=ModuleFacts(lambda:None,None,cost_statement_source=port)
first=facts._statement(TENANT,PERIOD)
limit=facts._FINGERPRINT_LIMIT
filler=FillerPort(); facts.cost_statement_source=filler
for i in range(limit+10):
    facts._statement(TENANT, Period(PERIOD.start,PERIOD.end,PERIOD.as_of+timedelta(microseconds=i+1)))
facts.cost_statement_source=port
second=facts._statement(TENANT,PERIOD)
print(first.version, second.version if second else None, (TENANT,PERIOD) in facts._statement_fingerprints)
'
PYTHONPATH=.:apps/api/src:tests/modules/analytics LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short \
  tests/modules/analytics/test_ux5_authoritative_cost_statement.py -k fingerprint_eviction
```

還原（候選 `8addc75f`）：重現腳本印出 `v1 v2 False`（版本漂移未被攔截，與
Supervisor finding 描述一致）；回歸測試 2 敗、0 過，退出 1。修正版：重現腳本
印出 `v1 None False`；回歸測試 2 過、0 敗，退出 0。

## 逐項驗收（第六輪更新）

| 驗收項 | 程式依據 | 新測試 | 結果 |
| --- | --- | --- | --- |
| 同一快照的摘要與下鑽使用一致來源版本且重讀不重複成本（涵蓋指紋 LRU 自身的淘汰邊界） | `module_facts.py::ModuleFacts._evicted_fingerprints`（Bloom filter）、`_mark_fingerprint_evicted`、`_fingerprint_possibly_evicted` 與 `_statement` 內 `known is None` 分支的淘汰判定 | `test_fingerprint_eviction_rejects_a_drifted_re_read_instead_of_treating_it_as_a_first_resolution`（新增，重現 Supervisor 最小重現腳本的漂移情境）、`test_fingerprint_eviction_permanently_withholds_even_a_stable_sources_re_read`（新增，記錄並驗證「指紋淘汰後即使來源穩定也不復原」此刻意取捨，與第四輪「快取淘汰但指紋仍在」時可復原的既有測試互補、不衝突） | 通過。指紋被淘汰後的重讀一律視為未知，不論來源新答案是否與淘汰前一致；既有 `test_eviction_boundary_rejects_a_drifted_re_read_instead_of_silently_mixing_versions`、`test_eviction_boundary_still_recovers_when_the_re_read_matches_the_original_fingerprint`、`test_fingerprints_are_bounded_so_a_long_lived_instance_cannot_accumulate_them_without_limit` 三項既有測試不受影響，繼續通過（僅快取淘汰、指紋仍在時的淘汰邊界不在本輪變動範圍） |
| 新候選完成獨立審查與必要 CI並明列正式供應端及宿主注入尚缺的接線 | 同前五輪：`http.py:163` 仍未注入任何 `cost_statement_source` | 不適用（待 Codex／Claude2 獨立審查與必要 CI；合併與母卡接回另記） | 待辦：新候選交 reviewer 獨立審查，CI 結果由 candidate lifecycle 記錄 |

## 第六輪回歸

```sh
PYTHONPATH=.:apps/api/src:tests/modules/analytics LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -m pytest tests/modules/analytics/test_ux5_authoritative_cost_statement.py -q
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -m pytest tests/modules/analytics/ -q --tb=short
LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest qa/test_ux_v4_analytics.py -q --tb=short
```

- `tests/modules/analytics/test_ux5_authoritative_cost_statement.py`（本輪
  新增 2 項、原 49 項擴為 51 項）：51 過、0 敗，退出 0，135.54 秒。
- `tests/modules/analytics/` 全套（本輪新增 2 項、原 317 項擴為 319 項）：
  319 過、0 敗，退出 0，324.84 秒。
- `qa/test_ux_v4_analytics.py`：22 過、0 敗，退出 0，132.15 秒。

**本輪未變動：** `domain.py`、`cost_statement_port.py`、
`tests/e2e/ux4_uat/windows/run_windows.py` 均未再改動；`http.py` 宿主注入、
正式 M14 供應端與正式政策核定仍是本卡保留缺件，此輪未重新驗證。

## 第七輪：Claude2 獨審的一項 finding（第六輪自身修正引入的新缺陷）

候選 `dbded66998f2640e810d6cc9abd3e9358c2d0f30`（PR #415，merge-base
`1b59eb74f4571b19930fc34788bfdbc3e1c78ecf`）獨審，reviewer 已自行重跑確認
（`test_ux5_authoritative_cost_statement.py` 51 過、`tests/modules/analytics/`
全套 319 過、`qa/test_ux_v4_analytics.py` 22 過，均 0 敗，與本檔前段所載一致），
但退回一項新 finding：第六輪自身加入的 `_evicted_fingerprints` Bloom filter
本身無上限的累積，不是前五輪已計次缺陷的重現，而是第六輪修正自身引入的新
缺陷。

| Finding | 舊候選缺陷 | 重現 | 修正 | 驗證結果 |
| --- | --- | --- | --- | --- |
| 1 | `module_facts.py:56-64`（候選 `dbded669`）的 `_evicted_fingerprints` 是固定大小（2^20 bit、4 雜湊）的 Bloom filter，位元只會被 `_mark_fingerprint_evicted` 設定、從未清除；`_FINGERPRINT_LIMIT=2048` 使長駐 `http.py:163` 的單一 `ModuleFacts` 實例在累積成功解析數超過 2048 後，幾乎每多一次成功解析就多一次淘汰（一次 insert 觸發一次 evict），而 README 已認定「多數請求省略 `as_of` 時以目前時刻為值，幾乎每筆請求都是獨一無二的快照」，故淘汰數與長期請求量近乎線性成長。偽陽性率隨累積淘汰數無界上升，不是第六輪程式註解與 commit message 宣稱的「極少數真正全新的快照、偶發」；累積淘汰約 48 萬次後對「從未被此實例解析過的全新快照」誤判率即過半，約 160 萬次後逼近百分之百，屆時 `_statement` 對幾乎所有快照（不分是否曾經解析過）一律回傳 `None`，範圍遠大於已聲明的「指紋被淘汰的那個快照不再復原」 | reviewer 附帶的最小重現（直接呼叫正式 `_snapshot_filter_bits`，非 mock、非重寫雜湊邏輯，對累積淘汰數 50000～2000000 區間逐一量測對全新快照的偽陽性率）：50000→0.0015、100000→0.0085、200000→0.091、300000→0.2225、481000→0.514、600000→0.661、800000→0.829、1000000→0.921、1300000→0.9785、1600000→0.993、2000000→0.9975。另以 `git stash push --keep-index -- apps/api/src/modules/analytics/module_facts.py` 暫存本輪修正、測試檔維持本輪新增版本，於候選 `dbded669`（修正前）內容下執行 `pytest -k evicted_fingerprint_filter`：收集階段即 `ImportError: cannot import name '_EVICTED_FILTER_FALSE_POSITIVE_CEILING'`（修正前的模組沒有此常數），退出 1；同一重現腳本（以 481000 次 `mark` 模擬累積淘汰）印出 `fp-rate at 481000 marks: 0.514`，與 reviewer 實測一致。`git stash pop` 還原，未對 git 歷史做任何破壞性改寫 | `module_facts.py` 新增 `_EVICTED_FILTER_FALSE_POSITIVE_CEILING = 0.001` 與 `_EVICTED_FILTER_RESET_AFTER`（依標準 Bloom filter 偽陽性率公式 `p = (1 - e^(-kn/m))^k` 對固定上限反解 `n` 所得，約 51329）。`_mark_fingerprint_evicted` 在每次標記前檢查：若自上次清空以來的標記數（新增的 `self._evicted_fingerprint_count`）已達 `_EVICTED_FILTER_RESET_AFTER`，即整體清空 `_evicted_fingerprints` 位元陣列並歸零計數，再標記本次淘汰，使偽陽性率在此實例整個生命週期內都維持在上限之下，不隨累積淘汰次數無界上升。此設計選擇 reviewer 列出的三個方向之一（filter 定期 reset，接受版本漂移窗口在 reset 後短暫重開），理由：reset 只影響淘汰已久、要再經過又一輪上限次數其他快照解析才會被下一次清空波及的快照，而未加管理的飽和會波及當下幾乎所有快照（含全新、從未解析過的），範圍遠大於前者。`README.md` 同步更正第六輪「只會讓系統更保守」「極少數真正全新的快照被誤判」的不準確敘述，改為揭露飽和量級與 reset 後的範圍 | 還原前以上述重現確認退修存在（見前欄，收集階段 `ImportError`，`fp-rate at 481000 marks: 0.514`）。還原回修正版後：同一 `pytest -k evicted_fingerprint_filter` 2 過、0 敗，退出 0，4.65 秒；直接呼叫修正後的 `_mark_fingerprint_evicted`／`_fingerprint_possibly_evicted`（非 mock）以 50000～5000000 次標記覆驗，偽陽性率全數落在 0～0.001 區間、`_evicted_fingerprint_count` 全數 ≤ 51329，不再隨累積淘汰數上升 |

## 逐項驗收（第七輪更新）

| 驗收項 | 程式依據 | 新測試 | 結果 |
| --- | --- | --- | --- |
| 同一快照的摘要與下鑽使用一致來源版本且重讀不重複成本（涵蓋 Bloom filter 自身無上限累積導致的飽和） | `module_facts.py::_EVICTED_FILTER_RESET_AFTER`、`_EVICTED_FILTER_FALSE_POSITIVE_CEILING`、`ModuleFacts._evicted_fingerprint_count` 與 `_mark_fingerprint_evicted` 的清空判定 | `test_evicted_fingerprint_filter_stays_bounded_across_many_more_evictions_than_one_reset_cycle`（新增，直接驅動真正的 `_mark_fingerprint_evicted`／`_fingerprint_possibly_evicted` 通過數倍 `_EVICTED_FILTER_RESET_AFTER` 次標記，驗證偽陽性率不隨累積量無界上升）、`test_evicted_fingerprint_filter_reset_forgets_old_marks_not_just_new_ones`（新增，記錄並驗證「清空會連同遺忘淘汰已久的舊標記」此刻意取捨） | 通過。累積淘汰數遠超第六輪候選出現顯著偽陽性所需量級（50 餘萬次）時，偽陽性率仍維持在設定上限（0.1%）附近，不再趨近 100%；既有第六輪兩項測試（僅觸發約 2058 次淘汰，遠低於 reset 門檻）不受影響，繼續通過 |
| 新候選完成獨立審查與必要 CI並明列正式供應端及宿主注入尚缺的接線 | 同前六輪：`http.py:163` 仍未注入任何 `cost_statement_source` | 不適用（待 reviewer 獨立審查與必要 CI；合併與母卡接回另記） | 待辦：新候選交 reviewer 獨立審查，CI 結果由 candidate lifecycle 記錄 |

## 第七輪回歸

```sh
PYTHONPATH=.:apps/api/src:tests/modules/analytics LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -m pytest tests/modules/analytics/test_ux5_authoritative_cost_statement.py -q
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python3 -m pytest tests/modules/analytics/ -q --tb=short
LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -m pytest qa/test_ux_v4_analytics.py -q --tb=short
```

- `tests/modules/analytics/test_ux5_authoritative_cost_statement.py`（本輪
  新增 2 項、原 51 項擴為 53 項）：53 過、0 敗，退出 0，113.90 秒。
- `tests/modules/analytics/` 全套（本輪新增 2 項、原 319 項擴為 321 項）：
  321 過、0 敗，退出 0，308.28 秒。
- `qa/test_ux_v4_analytics.py`：22 過、0 敗，退出 0，109.85 秒。

**本輪未變動：** `domain.py`、`cost_statement_port.py`、
`tests/e2e/ux4_uat/windows/run_windows.py` 均未再改動；`http.py` 宿主注入、
正式 M14 供應端與正式政策核定仍是本卡保留缺件，此輪未重新驗證。
