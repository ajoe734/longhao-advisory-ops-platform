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

## 修正及驗收對照

產品程式與測試版 `ca8325f36d764b99204a6b536a5e595dc20a871b`。提案版 `1b39a311bb08c812abe74ac51dc3ec689ec9fe93`，`git diff --quiet ca8325f HEAD -- apps/api tests/modules/member_portfolio` 當時 exit 0。最後文件提交的完整候選 SHA 由本分支 PR head 與 Supervisor handoff 記錄，下列命令隨該候選再驗。所有新增案例位於本目錄 `test_ux5_execution_outcomes.py`，使用真實 M02 服務、同一 HTTP 工作區 store、授權與 M01／M02 合成主檔。額外服務實例只隔開命令註冊，Statements 模擬唯讀來源與既有讀者用途證明。

| 驗收／觸發情境 | 依據與修改位置 | 前後結果及測試識別（下方命令 A） | 保留限制 |
| --- | --- | --- | --- |
| UC-10-B 步驟 4、E03，同一自述四來源 | `service.py` 的 detail、_decision_view 和 execution_outcome 共用 `outcomes.py` 的 evaluate_execution | 舊版見上方。新版 `test_same_report_four_sources_keep_public_response_and_store_unchanged` 依序為可信成交及 700、可信成交但缺成本、錯本人無結果、撤權不查明細。四次均保留 member_reported，明細只查三次。HTTP body、ETag、aggregate 全文與版號、audits、outbox 前後相等 | 只驗合成來源，未驗實際交付與閱讀回執 |
| 自述、成交和採納分離 | `ports.py` 的 ExecutionEvidencePort 與 `outcomes.py` 的來源分類 | `test_no_statement_or_unverified_source_never_promotes_self_report` 涵蓋未接、空值、逾時、自述、持倉、模型、pool 與送達。`test_adoption_changes_neither_assert_nor_erase_verified_fills` 改為不採納後公開執行未知，另有可信來源仍可驗證成交 | 無券商操作、無公開第三種狀態 |
| UC-10-C 步驟 1–2、E01，歸屬與完整度 | `ExecutionTarget`、_allowed、_history、_period_result | `test_source_must_match_current_owner_contract_publication_and_versions` 逐欄置換租戶、本人、契約、來源、權益、授權、Profile、決策、報告、發布、收件人或時點後拒用。`test_missing_facts_preserve_execution_only_and_zero_is_explicit` 缺期間、估值、歷史成本、費用或入出金不列精準損益，明示零保留 | 僅合成 TWD 期間淨損益，未算報酬率或服務歸因 |
| UC-09-C、UC-10-C 步驟 5、E02，讀者與用途 | `service.py` 的 _execution_context 重用 _record、_binding、_decisions、_published_for。取證前後重查 | `test_business_requires_separate_reader_permission_and_never_reuses_reporting` 證明無獨立用途不讀、明確合成證明可讀且不帶自述。`test_access_checked_before_source_and_again_after_withdrawal` 拒錯讀者／跨租戶／同客戶異會員／未發布，讀中撤權丟棄結果。僅顯式撤回命令各加一版、一筆 audit、一筆 outbox。`test_partial_withdrawal_regrant_and_suspension_do_not_reenable_old_source` 驗證部分撤回、重授權不追溯、權益停用 | 商業角色核定及 KPI／PRICING 接線待協調 |
| 實作中補測舊指派仍可讀、期間早於許可仍帶原件 | `service.py` 重查 advisor_is_authorized，`outcomes.py` 在回傳歷史前拒用授權前期間 | 產品版 `69ef37eaa360aba985e6e0bf304aab2ab8a25d95` 加入同版測試函式 `test_current_advisor_qualification_required_even_when_assignment_remains`、`test_no_underlying_statement_disclosure_for_period_outside_grant` 後命令 B 兩項失敗，分別未拒讀和只標缺漏。修正版 ca8325f 同命令 2 passed | 只驗合成資格投影 |
| UC-10-C 步驟 3–4、E03，修正與沖銷 | `ExecutionRevision`、_history、AssessedRevision | `test_correction_replays_full_history_and_cancellation_never_resurrects_fills` 同一成交／撤銷去重，重查相等，原 700 → 修正 −400，差額 −1100，全部撤銷後未知。`test_incomplete_or_inconsistent_correction_cannot_reuse_prior_profit` 缺費用保留前版但本版未知，斷鏈／倒序／漏版拒用 | 上游須持久保存完整歷史與驗證原件 |
| 公開相容及同候選交審 | 無 HTTP、OpenAPI、事件、fixture、研究、決策、共享組裝或 migration 修改 | A 以現行 MemberPortfolioWorkspace schema 驗公開回應。C 驗既有恢復與客戶端。D 驗公開契約。PR／handoff 綁定同一 SHA | Claude 獨審、hosted CI、merge、驗收待 lifecycle 記錄，作者不代審 |

### 實跑命令與結果

```bash
# A
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/member_portfolio/test_ux5_execution_outcomes.py tests/modules/member_portfolio/test_ux5_authorization_recovery.py qa/test_ux_v4_member_portfolio.py tests/e2e/ux4_uat/test_bound_receipts.py --tb=short
# B
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/member_portfolio/test_ux5_execution_outcomes.py -k 'qualification or disclosure' --tb=short
# C
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs apps/admin/tests/member-portfolio-client.test.mjs
# D
python3 scripts/validate_contracts.py
git diff --check c80cd53d85c7afd5c504877590446c9b415e410b HEAD
```

- A 於 ca8325f 啟動，31 passed，0 failed，0 skipped，exit 0，166.32 秒。新增 12、授權恢復 11、UX4 會員 5、bound receipts 3。Starlette TestClient 有一則 httpx 棄用警告。早期分組測試曾因 QA get_binding 需要字串誤傳 UUID 而 1 failed，修正測試後重跑該項 1 passed，已包含在 A。
- B 於上述兩個程式版 exit 1 → 0。可在獨立的 69ef37e checkout 只載入 ca8325f 的測試檔重現。B 已包含在 A。
- C 於 ca8325f，Node v22.23.5，88 passed，0 failed，0 skipped，exit 0。使用 JSDOM 與合成 fetch，未啟動伺服器。
- D 於 1b39a31，兩者 exit 0。14 模組、240 operations、406 schemas、64 event contracts、447 正例及 475 反例。無 DDL 或需回退的 DB 變更，未執行 PG 遷移。

### 接回範圍

改動為 `apps/api/src/modules/member_portfolio/{ports.py,service.py,outcomes.py}`、本目錄測試和本文件，以及[契約與接線提案](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md)。原卡 UX5-MEMBER 保留 UC-09-A/B/C、UC-10-A/B/C 全流程與 E2E-02／03／07，S09.1、S09.2、S10.1、S10.2 正式畫面／瀏覽器、外部提供者契約、目的與計算方法核定、資料保存、消費端整合及最終驗收。本機沒有正式來源、瀏覽器或外部驗收結果。未修改原卡、舊候選或任何外部專案。

---

## UX5-MEMBER-DEV-13 更新

- `outcomes.py` 擴充期間報酬率基點（`member_return_bps`，`return_method_status="TBD"`）、模型／投資公司 pool 分欄參照接口（`BenchmarkReferencePort`，G17）及原版／前版並陳資訊（G19）；缺資料時仍不產生報酬率或損益。
- `service.py` 新增 `_analysis_authorized_at`，僅在連續持有同一 `analysis_grant_id` 且 `ANALYSIS`／`REPORTING` 未中斷時保留起始時間；新增或移除可選 `COMMERCIAL` scope 不破壞既有服務讀取，但撤回 `REPORTING`（`test_partial_withdrawal_regrant_and_suspension_do_not_reenable_old_source`）立即斷鏈重置，絕不回溯正當化舊事實。
- 商業用途強制同時檢查工作區 `COMMERCIAL` 授權與 provider `ExecutionAccess(purpose="internal_business_analysis")`（G16）。
