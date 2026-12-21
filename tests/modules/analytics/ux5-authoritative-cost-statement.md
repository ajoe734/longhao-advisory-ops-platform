# UX5-KPI-DEV-24 正式成本清冊讀取契約與來源隔離

原卡 `UX5-KPI` 保留原交付與外部驗收，母卡及其候選未變更。本卡只新增
`ModuleFacts._statement` 的明確、唯讀來源注入契約，獨審、必要 CI 與合併後
將結果接回母卡 UC-21-H 步驟 02、03、例外 2 及 S21.4 成本或實績不完整的
`service_cost_per_customer` 路徑，入口 `#/crm/funnel`。

## 版本與定位

- 分支 `claude/ux5-kpi-dev-24`，base `origin/dev`。開工 `git fetch origin`
  後 HEAD 與 `origin/dev` 同為 `63402fca29af476ac43fec33a63c9aa09834abe0`。
  `git merge-base --is-ancestor 83027a6b4826dbed5de4aa86513474b6c4ad4454 HEAD`
  退出 0，確認含 `UX5-OPS-DEV-23` 合併。
- 本卡新增 `apps/api/src/modules/analytics/cost_statement_port.py`（明確
  `CostStatementPort` 介面、集中的 `matches` 核對關卡、
  `SyntheticWorldCostStatementPort` 預設 adapter），修改
  `module_facts.py::ModuleFacts.__init__/_statement` 改走該介面，
  `domain.py::CostStatement` docstring 註記正式來源仍待注入，
  `README.md` 同步敘述。新測試
  `tests/modules/analytics/test_ux5_authoritative_cost_statement.py`。
  其餘既有 analytics 測試、`qa/test_ux_v4_analytics.py`、`http.py` 及
  `AnalyticsService` 均未改動。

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

## 逐項驗收

| 驗收項 | 程式依據 | 新測試 | 結果 |
| --- | --- | --- | --- |
| 成本清冊可經明確注入的唯讀介面取得且正式來源缺件不回落合成資料 | `cost_statement_port.py::CostStatementPort`；`module_facts.py::ModuleFacts.__init__/_statement` 只呼叫 `self.cost_statement_source.read`，不再直接讀 `world.modules["M14"].services` | `test_default_source_is_the_synthetic_world_adapter`、`test_explicit_port_is_read_even_when_the_world_registry_disagrees`、`test_source_failure_keeps_cost_unknown_and_never_falls_back_to_world_registry` | 通過。注入來源被優先讀取；即使 world 登錄表另有一筆不同版本的清冊，仍以注入來源為準；注入來源拋例外時成本與淨貢獻維持未知（`source_version=m13-fulfillment-v1`、`gaps=[M13_GAP]`、`state=unavailable`、三值皆 `None`），不回落讀那筆登錄表 |
| 租戶及期間及截至時間及版本不符均拒絕採計並保持成本與淨貢獻未知 | `cost_statement_port.py::matches` 是唯一的租戶／期間／`as_of`／版本核對關卡，對任何來源一致套用 | `test_mismatched_or_missing_candidate_keeps_cost_unknown`（錯租戶、錯起迄各一、晚於 as_of、缺版本、來源回 `None` 共 6 例）、`test_matches_is_the_single_tenant_period_cutoff_version_gate`（同 6 組反例＋ 1 組正例，共 7 例） | 通過，13 例全數維持未知或依預期布林值 |
| 同一快照的摘要與下鑽使用一致來源版本且重讀不重複成本 | `service.py::AnalyticsService.view/records` 共用 `ModuleFacts._statement` 讀出的同一候選 | `test_summary_and_drilldown_share_the_injected_sources_version_at_one_snapshot` | 通過。摘要與下鑽的 `source_version`、`gaps` 相等；同一服務重讀同一快照得到相等結果（無新呼叫、無重複成本） |
| 合成來源只經明示測試路徑使用且既有成本完整性與截止時間測試維持通過 | `SyntheticWorldCostStatementPort` 是唯一仍讀 `world.modules["M14"].services` 的位置，只在呼叫端未注入時作為 dev/test 預設；既有呼叫端（`qa/test_ux_v4_analytics.py`、`test_ux5_cost_completeness.py`、`test_ux5_cost_source_evidence.py`、`test_ux5_renewal_cohort_conflicts.py`、`tests/e2e/ux4_uat/windows/scenario_fixture.py`）未改動，仍直接寫 `world.modules["M14"].services["analytics_cost_statement"]`，經同一預設 adapter 讀回 | 既有 `tests/modules/analytics/` 全套、`qa/test_ux_v4_analytics.py` | 通過（見下方可重跑命令與結果） |
| 新候選完成獨立審查與必要 CI並明列正式供應端及宿主注入尚缺的接線 | `apps/api/src/longhao_platform/http.py:163` 的 `create_app` 仍以 `ModuleFacts(lambda: existing_world(runtime), runtime.store)` 建構，未注入任何 `cost_statement_source`——正式 M14 供應端與該處的宿主注入是本卡明確保留、尚未接線的缺口，已記於 `cost_statement_port.py` 的 docstring 與 `README.md` | 不適用（待 Codex 獨審與必要 CI；合併與母卡接回另記） | 待辦：候選交 Codex 審查，CI 結果由 candidate lifecycle 記錄 |

## 可重跑命令與實跑結果

Python 3.12.3、pytest 9.2.0、Node v22.23.5。從倉庫根目錄執行，`export
PYTHONPATH=.:apps/api/src`。

```sh
python3 -m pytest tests/modules/analytics/test_ux5_authoritative_cost_statement.py -q
python3 -m pytest tests/modules/analytics/ -q
python3 -m pytest qa/test_ux_v4_analytics.py -q
```

- 新測試 17 過、0 敗、0 略過，退出 0（單獨執行 38.90 秒，1 則既有的
  Starlette TestClient httpx 棄用警告，與本卡無關）。
- 既有 `tests/modules/analytics/` 整套（含 `test_ux5_cost_completeness.py`、
  `test_ux5_source_cutoff.py`、`test_ux5_ledger_source_cutoff.py` 等既有
  成本完整性與截止時間測試，以及新測試本身）285 過、0 敗、0 略過，
  退出 0，301.53 秒。
- `qa/test_ux_v4_analytics.py` 22 過、0 敗、0 略過，退出 0，106.39 秒。
- 上方「缺陷重現」一節的基準指令在 base
  `63402fca29af476ac43fec33a63c9aa09834abe0` 的 archive 下以
  `TypeError` 退出（非 0），證實修改前的缺陷；本卡程式碼下同一指令
  不再拋出該例外。

本卡無 API、事件、資料型別、migration、資料庫寫入、正式設定或外部服務
變更，只新增一個純 Python 介面檔與既有檔案的最小修改。未執行瀏覽器、
`docker compose` 或正式 PG；`tests/e2e/ux4_uat/windows/` 下的手動 UAT
情境需要真正啟動的環境，此 VM 依既有限制未啟站驗證，故未重跑。正式 M14
供應端、其宿主注入（`http.py:163`）與母卡的完整經營分析驗收仍待後續卡片
與母卡處理。
