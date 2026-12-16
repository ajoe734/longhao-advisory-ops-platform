# UX5-MEMBER-DEV-2 會員實績判讀證據

接回原卡 [UX5-MEMBER W04/W05](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的 UC-10-B 步驟 4、UC-10-C 與 S10.2。分支 `codex/ux5-member-dev-2`。開始時 `git fetch origin` 後 HEAD 與 origin/dev 均為 `c80cd53d85c7afd5c504877590446c9b415e410b`。本卡首輪，無本卡前次退修。

## 既有依據

- 舊交付 #163 `83d22cd81be1013c218af01b257b07d2c4ac71a1` 的四檔為 `apps/admin/src/features/member_portfolio/{MemberPortfolioScreen.tsx,api.ts}` 與 `tests/modules/member_portfolio/{test_ux5_authorization_recovery.py,ux5-authorization-recovery.test.mjs}`。WorkspaceDetail 和 WithdrawalPanel 以原命令收據確認結果，DecisionCard 只讀採納及自述。原交付和候選不變。
- `contracts_entitlements/plugin.py` 組裝 M02。SyntheticMemberEligibility 從 M01/M02 取得租戶、身分、Profile、契約及有效權益。MemberInputPort 只供持倉快照與決策，MemberPortfolioBindingReader 對外只供查核 binding。現有授權分析、回報兩種用途不能推導商業權限。
- `member_portfolio/http.py` 的 GET → detail → _record / _binding / _decisions → _decision_view 原先只用 decision_id 找自述。`api/openapi.yaml` 的 MemberPortfolioDecision 關閉額外欄位，execution_status 僅 unknown / member_reported。`database/proposals/ux-v4/member_portfolio/001_member_portfolio.sql` 為提案，履歷有 UUID、版號及自述時間，沒有可信實績表。

## 首個反例

以下在上述 base 根目錄以 Python 3.12.3 實跑，exit 1。用 QA 原本的 in-process HTTP、有效合成契約、授權、持倉、本人發布和一次自述。在既有 inputs 上掛唯讀來源探針，舊介面沒有此消費端。四次 GET 都成功，依序 verified、missing_cost、wrong_member、revoked 均為 member_reported / 版 4，provider_reads 0、distinct_workspaces 1，末行 AssertionError。差異缺在內部判讀能力，公開回應相同本身是相容要求。新版對照由同一情境的內部讀取測試驗證。

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4
import pytest
from qa import test_ux_v4_member_portfolio as qa

with pytest.MonkeyPatch.context() as patch:
    fixture = qa.scenario.__wrapped__(patch)
    s, runtime, _, entry = next(fixture)
    route = qa.workspace(entry)
    auth = qa.consent(s, route, s.call(qa.MEMBER, "GET", route).etag)
    bound = qa.bind(s, route, auth.etag, qa.source_for(s, entry))
    binding = qa.get_binding(s, s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"])
    decision = qa.decision_for(s, binding)
    s.call(qa.MEMBER, "POST", f"{route}/decisions/{decision.id}/adoption-reports",
           {"adoption": "adopted", "executed_at": qa.iso(decision.published_at)}, etag=bound.etag)
    inputs = s.service("M02", "member_portfolio_inputs")
    calls, views = [], []
    full = dict(binding=binding, decision=decision, source="verified_member_statement",
                fill_id=uuid4(), start=decision.published_at, end=datetime.now(timezone.utc),
                opening=10000, closing_before_costs=11000, cash_flow=200, costs=100, revoked=False)
    for name, row in [("verified", full), ("missing_cost", dict(full, costs=None)),
                      ("wrong_member", dict(full, binding=replace(binding, member_id=uuid4()))),
                      ("revoked", dict(full, revoked=True))]:
        inputs.executions = lambda *args: calls.append(args) or row
        view = s.call(qa.ADVISOR, "GET", route).body
        views.append(view)
        print(name, view["decisions"][0]["execution_status"], view["version"])
    fixture.close()
    print("provider_reads", len(calls), "distinct_workspaces", len({str(v) for v in views}))
    assert len({str(v) for v in views}) > 1, "No source distinction through the only existing read"
PY
```
