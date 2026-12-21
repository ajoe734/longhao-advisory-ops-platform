# UX5-MEMBER-DEV-8 會員實績投影接入正式授權查詢與 S10.2 工作頁

接回 [UX5-MEMBER 工作包](../../../project/ux-v5-workpackets/UX5-MEMBER.md) W04/W05 的 UC-10-B、UC-10-C 與 S10.2，
以及 [UX5-MEMBER-DEV-7](ux5-execution-outcomes.md) 已交付但仍未接 HTTP、OpenAPI 或任何 UI 的模組內唯讀投影
`MemberPortfolioService.execution_outcome_view`。本卡只把該既有投影掛上
[契約提案第 1 點](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md) 建議的那條唯讀路由，
再把既有 `MemberPortfolioScreen` 工作頁接上這條路由；不新增計算、授權路徑或旁路，不改共享產生檔，不代行母卡
UX5-MEMBER 的外部驗收。首輪送審，無本卡前次退修。

## 版本與基準

- 以 `origin/dev 63402fca29af476ac43fec33a63c9aa09834abe0`（UX5-MEMBER-DEV-7 落地後）為已核實基準建立本交付分支，
  開工時 `git fetch origin` 後快轉至 `origin/dev 1b59eb74f4571b19930fc34788bfdbc3e1c78ecf`，兩者間的
  `UX5-LEDGER-DEV-8`、`UX5-DECISION-DEV-6` 均不觸及 `apps/api/src/modules/member_portfolio/`、
  `apps/admin/src/features/member_portfolio/` 或本目錄，`git diff 63402fca 1b59eb74 --stat -- apps/api/src/modules/member_portfolio apps/admin/src/features/member_portfolio tests/modules/member_portfolio database/proposals/ux-v5/member` 在本機確認輸出為空。
- 完整候選 SHA 由本卡 PR 說明及 Supervisor handoff（`CANDIDATE_SHA`/`CANDIDATE_BRANCH`）鎖定；下列差異檢查與命令
  以該基準核對候選內容，不另立平行驗收鍵。

## 首個反例：正式路由沒有查詢入口

在上述基準（`http.py` 尚無本卡新路由）以 Python 3.12.3、既有 QA 合成契約（`qa/test_ux_v4_member_portfolio.py`
的 `scenario`／`workspace`／`consent`／`bind`／`source_for`／`decision_for`）走完授權、來源關聯、決策建立與一次
本人自述回報後，直接對 `GET /api/v1/member-portfolio-workspaces/{contract_id}/decisions/{decision_id}/execution-outcome`
送出請求：

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
import pytest
from qa import test_ux_v4_member_portfolio as qa

with pytest.MonkeyPatch.context() as patch:
    fixture = qa.scenario.__wrapped__(patch)
    s, runtime, _, entry = next(fixture)
    route = qa.workspace(entry)
    authorized = qa.consent(s, route, s.call(qa.MEMBER, "GET", route).etag)
    bound = qa.bind(s, route, authorized.etag, qa.source_for(s, entry))
    binding = qa.get_binding(s, s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"])
    decision = qa.decision_for(s, binding)
    s.call(qa.MEMBER, "POST", f"{route}/decisions/{decision.id}/adoption-reports", {
        "adoption": "adopted", "executed_at": qa.iso(decision.published_at),
    }, etag=bound.etag)
    exec_path = f"{route}/decisions/{decision.id}/execution-outcome"
    response = s.client.get(f"/api/v1{exec_path}", headers=qa.auth(qa.MEMBER))
    print("status", response.status_code)
    print("body", response.text[:200])
    fixture.close()
PY
```

實跑於基準 `1b59eb74f4571b19930fc34788bfdbc3e1c78ecf`（本卡尚未改動 `http.py` 前，以 `git stash` 暫移本卡新增與修改的
五個檔案後重跑），結果為 `status 404`、`body {"detail":"Not Found"}`——Starlette 的預設「路由不存在」回應，有別於本模組
其餘端點自有的 `PlatformError` JSON 問題文件格式，證明此路徑在正式 router 上確實不存在，而非既有授權或資料檢查拒讀。
`git stash pop` 還原後，同一命令改回 `status 200`，`unavailable` 欄位為 `"no_provider"`（正式組裝未注入任何
`ExecutionEvidencePort`，詳見下方契約表）。

## 修正範圍

| 檔案 | 變更 |
| --- | --- |
| `apps/api/src/modules/member_portfolio/http.py` | 新增 `GET /{contract_id}/decisions/{decision_id}/execution-outcome`。`purpose` 由伺服器端寫死 `"service"`，直接呼叫既有 `service.execution_outcome_view`，不新增查詢、授權或計算路徑。 |
| `apps/admin/src/features/member_portfolio/api.ts` | 新增 `MemberPortfolioApi.executionOutcome(contract, decisionId, signal?)`。 |
| `apps/admin/src/features/member_portfolio/types.ts` | 新增 `ExecutionOutcomeView`／`ExecutionUnavailable`／`ExecutionCorrection` 型別，逐欄對應 `execution_view.project` 的允許清單。 |
| `apps/admin/src/features/member_portfolio/ExecutionOutcomesPanel.tsx` | 新檔。`useExecutionOutcome` 比照既有 `useReportEvidence` 的單一在途查詢、`AbortController` 取消慣例；`ExecutionOutcomesPanel`／`OutcomeFields` 依 [S10.2](../../../docs/ux-v5/text/S10_2.txt) 文案把自述與可信成交分兩段落呈現。 |
| `apps/admin/src/features/member_portfolio/MemberPortfolioScreen.tsx` | `WorkspaceContent` 掛載 `useExecutionOutcome`；`DecisionCard` 按 `publication_id` 與目前可見的 `member_execution_reporting` scope 決定是否顯示「檢視實績證據」按鈕。 |
| `tests/modules/member_portfolio/test_ux5_execution_outcome_http.py` | 新檔。見下方命令 A。 |
| `tests/modules/member_portfolio/ux5-execution-outcome-panel.test.mjs` | 新檔。見下方命令 B。 |
| `database/proposals/ux-v5/member/execution-outcomes-contract.md` | 新增「UX5-MEMBER-DEV-8」小節，記錄本卡對第 1 點建議端點的實作範圍與未決事項。 |

未改動：`api/openapi.yaml`、`database/catalog.json`、`config/rbac-matrix.csv`、任何 SDK 產生檔、
`modules/compliance/entrypoints.py`、`modules/contracts_entitlements/plugin.py`、任何 migration 或事件契約。

## 驗收差異表

| 驗收／觸發情境 | 依據與修改位置 | 舊版重現 → 修正版結果 | 命令與證據 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| 正式工作頁經已驗證身分的 HTTP 查詢呼叫既有 `execution_outcome_view` 並分列自述與可信成交 | `http.py` 新路由直接呼叫既有 `execution_outcome_view`；`ExecutionOutcomesPanel.tsx` 的 `OutcomeFields` 分兩個 `<section>` | 見上「首個反例」：舊版 404 路由不存在。新版 200，自述（`adoption_status`/`execution_status`/`report_id`/`reported_at`/`reported_execution_at`）與可信成交（`verified_execution` 起）互不推導；`test_verified_execution_is_distinct_from_self_report_and_hides_internal_identifiers` 核對期間淨損益 700（minor 70000÷100，TWD），面板測試核對畫面文案「本人自述」「可信成交」分段 | A 全部、B 案 1 | 計算方法與帳戶口徑核定仍待母卡 |
| 跨租戶及錯誤會員或契約不可讀取資料且不得洩漏原始成交識別碼 | 重用既有 `_execution_context`（`_record`/`_binding`/`_decisions`/`_published_for`） | 新路由繼承既有 404 行為；`test_access_control_matches_existing_binding_reporting_and_publication_checks` 逐一核對跨租戶、未綁定會員、未授權顧問、未發布決策、僅有 `member_portfolio_analysis`（無 `member_execution_reporting`）均 404。回應固定鍵集合（`test_verified_execution_...`）不含 `target`/`access`/`revisions`/原始 `fills`，另以原始回應文字核對不含合成 fill UUID、`member_id` 或 grant id | A 全部 | 正式商業角色配置待 steward |
| 撤權及讀取期間版本變更須拒絕舊結果並提供重新查詢 | `service.execution_outcome` 既有讀中重查；前端 `ExecutionOutcomesPanel` 的 409 分支 | `test_workspace_version_change_during_read_is_rejected_as_stale` 以測試用 provider 的 `on_read` 掛鉤在讀取期間送出一筆會改變工作區版本的命令，核對回應 409 `MEMBER_WORKSPACE_CHANGED`，且該筆版本變更只落地一次（非重複套用）。面板測試 `a version change mid-read is rejected as stale` 核對畫面顯示「工作區於查詢期間已變更，請重新查詢」並可按「重新查詢」取得新結果 | A、B 各一案 | 真實撤權時序待母卡瀏覽器驗收 |
| 來源未接線或資料缺漏維持未知且不得產生損益數值 | `outcomes.py`/`execution_view.py` 既有行為；本卡未注入 provider | `test_unconfigured_provider_stays_unknown_and_never_mutates_or_produces_profit` 核對正式組裝（無 provider）固定 `unavailable: "no_provider"` 且全部成交欄位為 `null`/`[]`，並核對讀取前後 aggregate/audit/outbox 快照相等（純讀取零異動）。`test_incomplete_period_withholds_profit_but_keeps_self_report_separate` 另核對缺歷史成本時 `gaps=["costs"]`、`net_profit_minor=None`。面板測試對應核對畫面顯示「實際執行與報酬未知」且不含任何 `TWD \d` 金額字樣 | A 兩案、B 兩案 | 正式來源接線與落庫待 steward |
| 切換會員或身分後遲到回應不得顯示於新工作上下文 | `useExecutionOutcome` 的 `AbortController`，隨 `[api, workspace]` 重置；外層 `WorkspaceDetail`（`key={contract}`）與 `WorkspaceContent`（`key={view.data.version}`）本已整組卸載重掛 | `late response ... after close and reopen／switch contract／switch identity` 三案：刻意讓第一筆查詢延遲到使用者已切換情境之後才回應，核對畫面文字在延遲回應抵達前後完全相等（遲到回應被整段丟棄，而非被新結果覆寫） | B 三案 | 真實多分頁/多裝置時序待瀏覽器驗收 |
| 更正版本與差額可追溯且前端不自行重算損益 | `execution_view.py` 既有 `_correction_kind`／`version`／`previous_version`／`change_minor`；面板原樣顯示 | `test_correction_surfaces_version_and_change_without_any_frontend_recomputation` 以兩版合成鏈核對 `version=2`/`previous_version=1`/`net_profit_minor=-600`/`change_minor=-1300`（9700-10000-200-100=-600，-600-700=-1300，均由後端既有邏輯算出，回應原文不含來源自訂的 `correction_reason` 自由文字）。面板測試核對同一組欄位原樣顯示於畫面，並核對「本版已撤銷先前成交」等分類文字 | A、B 各一案 | 多於兩版的長鏈與落庫保存政策待母卡 |
| 新候選通過模組回歸及正式工作頁測試並取得獨立審查與 CI | 全部變更檔案 | 見下方命令與結果 | C、D、E | 獨審（Codex）、hosted CI 與 merge 待 lifecycle 記錄 |

## 可重跑命令與實際結果

在本次隔離工作樹根目錄執行。Python 3.12.3、pytest（本機安裝版）、Node（本機安裝版）、TypeScript（node_modules
內版本）、Vite（node_modules 內版本）。VM 未啟動服務、瀏覽器或 Docker；以下均為行程內 TestClient／JSDOM。

```bash
# A：本卡新增的 HTTP 測試，以及既有模組回歸（含 DEV-7 的 execution_outcome(_view) 測試、QA 全流程、E2E 回執）
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/member_portfolio/ qa/test_ux_v4_member_portfolio.py tests/e2e/ux4_uat/test_bound_receipts.py --tb=short
# B：本卡新增的面板 DOM 測試，以及既有 admin 端 DOM／client 測試
node --test tests/modules/member_portfolio/ux5-execution-outcome-panel.test.mjs tests/modules/member_portfolio/ux5-report-evidence.test.mjs tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs apps/admin/tests/member-portfolio-client.test.mjs
# C：admin 靜態檢查與正式建置
(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null && node_modules/.bin/tsc --project tsconfig.node.json --noEmit --tsBuildInfoFile /dev/null && node_modules/.bin/vite build)
# D：OpenAPI／catalog／事件契約未變動核對（本卡刻意未改共享產生檔）
python3 scripts/validate_contracts.py
# E：語法檢查
node --check tests/modules/member_portfolio/ux5-execution-outcome-panel.test.mjs
python3 -m py_compile apps/api/src/modules/member_portfolio/http.py tests/modules/member_portfolio/test_ux5_execution_outcome_http.py
```

| 命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| A | 64 | 0 | 0 | 0 |
| B | 135 | 0 | 0 | 0 |
| C | 建置成功（單一 JS chunk 1,079.16 kB，既有警告，未新增） | 0 | 0 | 0 |
| D | `{"status":"passed","modules":14,"operations":240,"schemas":407,"event_contracts":64,"positive_schema_cases":447,"negative_schema_cases":475}`（operations 數與 DEV-7 相同，本卡未新增任何 OpenAPI operation） | 0 | 0 | 0 |
| E | 語法通過 | 0 | 0 | 0 |

A 含本卡新增的 `test_ux5_execution_outcome_http.py`（6 案）、既有 `test_ux5_execution_outcomes.py`／
`test_ux5_authorization_recovery.py`／`test_ux5_execution_view.py`／`test_ux5_http_preconditions.py`／
`test_ux5_source_draft_retention.py`、`qa/test_ux_v4_member_portfolio.py`（4 案）及
`tests/e2e/ux4_uat/test_bound_receipts.py`（3 案），共 64 案、0 失敗，耗時約 321 秒；一則既有 Starlette
TestClient 的 httpx 棄用警告。B 含本卡新增的 `ux5-execution-outcome-panel.test.mjs`（單獨執行 11 案）與既有
`ux5-report-evidence.test.mjs`（22 案）／`ux5-authorization-recovery.test.mjs`（85 案）／
`ux5-source-draft-retention.test.mjs`（14 案）／`member-portfolio-client.test.mjs`（3 案），五檔合計 135 案、
0 失敗（22+85+14+3+11=135，逐檔單獨執行與五檔合併執行的總數一致）。C 的 Vite 建置轉換 236 個模組；既有
「超過 500 kB」提示未因本卡新增而變化（面板文案與型別增量極小，未拆出新 chunk）。

## 保留限制

本機沒有正式外部成交來源、瀏覽器、PG 或 Docker 環境；`contracts_entitlements/plugin.py` 是否注入正式
`ExecutionEvidencePort`、是否把新端點併入 `compliance/entrypoints.py` 的公司能力閘門、OpenAPI／catalog／SDK
的正式契約核定，以及 KPI／PRICING 的內部用途投影，均待
[契約提案](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md) 所列 API／資料／授權／UI
steward 協調，不由本卡代為核定。母卡 UX5-MEMBER 保留 S09.1、S09.2、S10.1、S10.2 正式瀏覽器驗收與
UC-09/UC-10 全流程最終驗收。獨立審查（Codex）、hosted CI 與 merge 待 candidate lifecycle 記錄；本文件不代
為核准。
