# UX5-MEMBER-DEV-7 會員實績結果的用途授權讀取投影

接回原卡 [UX5-MEMBER](../../../project/ux-v5-workpackets/UX5-MEMBER.md)。讀 UX5-MEMBER-DEV-2
`cd25e5d2`／PR #179 與 UX5-MEMBER-DEV-6 `00ceb9c2`／PR #278 的交付，以及
260042368d5d516d5e514089d90e923645e75b72 的交接。基準觀測為 `origin/dev@c5543a84`。
開工時 `git fetch origin` 見 `origin/dev` 已前進一個不相關 commit
`74193271`（UX5-OPS-DEV-23，PostgreSQL 治理案件隔離還原），未觸及
`apps/api/src/modules/member_portfolio`、`tests/modules/member_portfolio`
或 `database/proposals/ux-v5/member`，已 `git merge origin/dev` 快轉同步。
本卡首輪，無本卡前次退修。查無任何後續交付已提供本投影：`execution_view.py`
在本卡之前不存在，`MemberPortfolioService` 之前也無 `execution_outcome_view`。

## 既有依據

- `outcomes.py` 的 `evaluate_execution` / `ExecutionOutcome` 已判讀自述、可信成交、
  未知、缺費用與更正鏈；`service.py` 的 `execution_outcome(principal, contract_id,
  decision_id, *, purpose)` 經 `_execution_context` 重用 `_record`、`_binding`、
  `_decisions`、`_published_for`，取證前後重查版本，兩個 `ExecutionPurpose`
  （`service`／`internal_business_analysis`）各自獨立授權，互不推導（見
  `test_business_requires_separate_reader_permission_and_never_reuses_reporting`）。
  本卡不改這條既有授權、來源查詢與計算路徑，只加一層只讀投影。
- `contracts_entitlements/plugin.py` 組裝 M02 時未注入 `executions`（`MemberPortfolioService(...)`
  呼叫未帶 `executions=`），`http.py` 也未提供任何 `execution-outcome` 路由；
  本卡新增程式碼同樣不接 HTTP、UI 或正式來源。
- [本庫契約提案](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md)
  第 2 節已列出 S10.2 期望的最小投影欄位（decision_id、adoption_status、
  verified_execution、source_kind、period、net_profit_minor 可空、version、
  correction_reason、受限 evidence_ref 等），本卡依此實作並在該文件補記。

## 首個反例

以下在上述 base（merge 後 HEAD，等同 `74193271`）以 Python 3.12.3 實跑，`exit 0`
（`assert` 成功代表反例重現：缺口確實存在）。重用 DEV-2 的 `case`／`Statements`
合成來源與工作區，對既有 `ExecutionOutcome` 做樸素 `dataclasses.asdict` 序列化，
不經任何允許清單，直接洩漏 `member_id`、`customer_id`、原始對帳單 `fills`。
`execution_outcome` 本身設計為內部唯讀物件，從未保證可安全序列化；本卡之前
沒有任何模組提供該保證。

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
from dataclasses import asdict, replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4
import pytest
from qa import test_ux_v4_member_portfolio as qa
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import utc_now
from modules.member_portfolio.ports import ExecutionAccess, ExecutionRevision, ExecutionTarget, MemberFill, PeriodFacts
from modules.member_portfolio.service import MemberPortfolioService
from modules.member_portfolio.synthetic import SyntheticMemberEligibility
from longhao_platform.bus import CommandBus

with pytest.MonkeyPatch.context() as patch:
    fixture = qa.scenario.__wrapped__(patch)
    s, runtime, _, entry = next(fixture)
    route = qa.workspace(entry)
    auth = qa.consent(s, route, s.call(qa.MEMBER, "GET", route).etag)
    bound = qa.bind(s, route, auth.etag, qa.source_for(s, entry))
    binding = qa.get_binding(s, s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"])
    decision = qa.decision_for(s, binding)
    reader = PERSONAS_BY_KEY[qa.ADVISOR].principal()
    target = ExecutionTarget(binding, decision)
    now = utc_now()
    grant = ExecutionAccess(uuid4(), target, reader.actor_id, "service", binding.bound_at,
                             now + timedelta(hours=1), None, uuid4(), 1, "a" * 64)
    row = ExecutionRevision(target, grant.source_id, "verified_member_statement", 1, "a" * 64, now,
                             (MemberFill(uuid4(), decision.published_at),), (),
                             PeriodFacts(decision.published_at, now, True, "TWD", 10000, 11000, 200, 100, True))

    class P:
        def access(self, t, r, p): return grant
        def revisions(self, a): return (row,)

    service = MemberPortfolioService(
        SimpleNamespace(store=runtime.store, commands=CommandBus(runtime.store)),
        SyntheticMemberEligibility(s.world), s.service("M02", "member_portfolio_inputs"), executions=P(),
    )
    outcome = service.execution_outcome(reader, binding.contract_id, decision.id)
    naive = asdict(outcome)
    leaked = []
    if str(binding.member_id) in str(naive): leaked.append("member_id present")
    if str(binding.customer_id) in str(naive): leaked.append("customer_id present")
    if "fills" in str(naive): leaked.append("raw fills present")
    print("naive top-level keys:", sorted(naive.keys()))
    print("leaked internal identifiers:", leaked)
    assert leaked, "Expected the naive serialization to leak internal identifiers/raw evidence"
    fixture.close()
PY
```

結果：`naive top-level keys` 含 `access`、`revisions`，`leaked internal identifiers`
為 `['member_id present', 'customer_id present', 'raw fills present']`，`exit 0`。

## 修正及驗收對照

產品程式版（測試一併提交）見本分支 PR head；本機 `git diff --quiet`
基準為合併後的 `74193271`。所有新增案例位於本目錄
`test_ux5_execution_view.py`，重用 `test_ux5_execution_outcomes.py` 的 `case`／
`Statements` 固定裝置（同一 HTTP 工作區 store、授權與 M01／M02 合成主檔），
不另建授權、來源查詢或計算路徑。

| 驗收項（task brief Acceptance） | 依據與修改位置 | 舊／新結果與測試識別 | 保留限制 |
| --- | --- | --- | --- |
| 投影沿既有 `execution_outcome` 授權及讀後版本重核取得結果 | `service.py` 新增 `execution_outcome_view` 僅呼叫既有 `execution_outcome` 再轉 `execution_view.project`，無新查詢 | `test_naive_serialization_leaks_identifiers_that_the_projection_must_not` 重現樸素序列化洩漏；`test_projection_matches_existing_execution_outcome_authorization_and_recheck` 證明投影與 `execution_outcome` 結果一致，且呼叫成本（provider 查詢次數）與單次 `execution_outcome` 呼叫相同，無額外路徑 | 僅驗合成來源與既有授權，未驗正式來源或瀏覽器 |
| 自述與可信成交分列且資料不足不生成獲利值 | `execution_view.project` 把 `adoption_status`／`execution_status`／`report_id`／`reported_at`／`reported_execution_at`（自述）與 `verified_execution`／`source_kind`／`net_profit_minor`／`gaps`（可信成交）列為互不覆寫的獨立欄位 | `test_self_report_and_verified_dealing_are_disjoint_and_gaps_withhold_profit` 證明改為不採納後自述翻轉但可信成交不受影響；缺成本仍可信但 `net_profit_minor` 為 `None` 且 `gaps` 含 `costs` | 合成計算口徑同 DEV-2，未算報酬率或服務歸因 |
| 服務用途與內部商業分析用途不得互相推導授權 | 沿用 `service.py` 既有 `_execution_context`／`evaluate_execution` 的目的匹配；投影層不新增判斷 | `test_business_purpose_never_carries_self_report_and_cannot_reuse_service_grant` 證明服務用途的授權不可被商業用途借用、反之亦然，且商業投影不帶 `adoption_status`／`report_id`／自述時間 | 商業角色核定、KPI／PRICING 接線仍待協調（契約提案第 3 點） |
| 覆蓋錯會員、錯租戶、撤權、來源不可用與讀取期間版本改變 | `_execution_context`、`_allowed`、`evaluate_execution` 既有檢查；投影層原樣轉傳例外或 `unavailable` | `test_wrong_member_wrong_tenant_and_revocation_are_covered` 覆蓋錯租戶 404、跨顧問 404、他會員 404、停用 403、撤權後 `access_denied`；`test_source_unavailable_surfaces_as_provider_unavailable_not_an_error` 覆蓋來源逾時 `provider_unavailable`；`test_version_change_during_read_is_rejected_not_silently_projected` 覆蓋讀取期間授權改版 | 僅驗合成 provider 例外與既有工作區命令，未驗正式來源斷線 |
| 更正版本可追溯且輸出不洩漏未授權原始資料 | `execution_view.project` 的 `version`／`previous_version`／`change_minor`／`correction_reason`／`evidence_ref`（既有 `evidence_sha256` 參照，非原始對帳單） | `test_correction_chain_is_traceable_and_cancellation_withholds_profit` 驗證一版→二版（修正）→三版（全數撤銷）的 `version`/`previous_version`/`change_minor` 鏈與撤銷後 `net_profit_minor` 轉 `None`；`test_projection_never_includes_raw_identifiers_or_statement_fields` 逐案核對輸出鍵集合固定且不含會員／客戶／投組參照、原始成交 UUID 或存取證明 ID | 上游持久化、正式 RLS 與保存政策仍待資料 steward 核定（契約提案第 4 點） |
| 同候選通過獨審及必要 CI 並記錄全部實跑與略過 | 無 HTTP、OpenAPI、事件、fixture、研究、決策、共享組裝或 subscriptions 草稿修改 | 下方命令 A／B／C／D 記錄全部實跑與 exit code；C／D 為既有公開契約與 DOM 測試的零迴歸確認（略過：無瀏覽器、無正式 PG、無外部 provider） | Antigravity 獨審、hosted CI、merge、驗收待 lifecycle 記錄，作者不代審 |

### 實跑命令與結果

```bash
# A：本卡新增投影測試
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/member_portfolio/test_ux5_execution_view.py --tb=short
# B：本卡 + 既有 DEV-2 判讀 + QA 會員合成 + E2E 綁定回執，零迴歸
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/member_portfolio/ qa/test_ux_v4_member_portfolio.py tests/e2e/ux4_uat/test_bound_receipts.py --tb=short
# C：既有 DOM 恢復測試（無 HTTP/UI 改動，確認零迴歸）
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs tests/modules/member_portfolio/ux5-report-evidence.test.mjs tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs
# D：公開契約驗證（本卡未動 OpenAPI/事件）
python3 scripts/validate_contracts.py
```

- A：`exit 0`，9 passed，0 failed，0 skipped，約 63 秒。
- B：`exit 0`，44 passed，0 failed，0 skipped，318.56 秒（含本目錄全部既有
  member_portfolio 測試、QA 會員合成工作區及 E2E 綁定回執），證明本卡未影響
  既有公開回應與回執。Starlette TestClient 有一則 httpx 棄用警告（既有已知項，
  非本卡新增）。
- C：`exit 0`，Node v22.23.5，121 passed，0 failed，0 skipped，10.16 秒。使用
  JSDOM 與合成 fetch，未啟動伺服器；確認本卡未改動 DOM 消費端。
- D：`exit 0`，14 模組、240 operations、407 schemas、64 event contracts、447
  正例及 475 反例（既有計數，與 DEV-2 文件記錄的基準一致，差異屬 trunk 其他
  卡的既有變動，非本卡新增）。本卡未修改任何 OpenAPI、event catalog 或
  generator 輸入。

## 接回範圍

改動為 `apps/api/src/modules/member_portfolio/{execution_view.py,service.py}`、
本目錄新增測試、本文件，以及[契約與接線提案](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md)
的補記段落。原卡 UX5-MEMBER 保留 UC-09／UC-10 全流程、E2E、S09.1、S09.2、
S10.1、S10.2 正式畫面／瀏覽器、外部提供者契約、目的與計算方法核定、資料
保存、消費端整合及最終驗收。本機沒有正式來源、瀏覽器或外部驗收結果。
未修改原卡、舊候選、共享產生器、既有公開回應、其他卡檔案或本專用工作區
`subscriptions` 草稿。
