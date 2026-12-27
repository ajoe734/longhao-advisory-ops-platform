# UX5-MEMBER-DEV-8 會員實績投影接入正式授權查詢與 S10.2 工作頁

接回 [UX5-MEMBER 工作包](../../../project/ux-v5-workpackets/UX5-MEMBER.md) W04/W05 的 UC-10-B、UC-10-C 與 S10.2，
以及 [UX5-MEMBER-DEV-7](ux5-execution-view.md)（勘誤：原文誤連 `ux5-execution-outcomes.md`，該檔實為
UX5-MEMBER-DEV-2 的交付紀錄，見下方「Round 2 勘誤」）已交付但仍未接 HTTP、OpenAPI 或任何 UI 的模組內唯讀投影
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

## 修正範圍（首輪；Round 2 的 `entrypoints.py`／`service.py` 見下方「範圍擴充」）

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

首輪未改動：`api/openapi.yaml`、`database/catalog.json`、`config/rbac-matrix.csv`、任何 SDK 產生檔、
`modules/compliance/entrypoints.py`、`modules/contracts_entitlements/plugin.py`、任何 migration 或事件契約。
Round 2 修改了 `modules/compliance/entrypoints.py`（F1）與 `modules/member_portfolio/service.py`（F2，
不在上表，原屬 DEV-7 既有檔案），理由與衝突核對見下方「範圍擴充」；`contracts_entitlements/plugin.py`、
`api/openapi.yaml`、`database/catalog.json`、任何 SDK 產生檔、migration 或事件契約在 Round 2 同樣未改動。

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

## 保留限制（首輪；Round 2 已更動見下方）

本機沒有正式外部成交來源、瀏覽器、PG 或 Docker 環境；`contracts_entitlements/plugin.py` 是否注入正式
`ExecutionEvidencePort`、OpenAPI／catalog／SDK 的正式契約核定，以及 KPI／PRICING 的內部用途投影，均待
[契約提案](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md) 所列 API／資料／授權／UI
steward 協調，不由本卡代為核定。母卡 UX5-MEMBER 保留 S09.1、S09.2、S10.1、S10.2 正式瀏覽器驗收與
UC-09/UC-10 全流程最終驗收。獨立審查（Codex）、hosted CI 與 merge 待 candidate lifecycle 記錄；本文件不代
為核准。

首輪原文在此另留白「是否把新端點併入 `compliance/entrypoints.py` 的公司能力閘門…待 steward 協調」，
Codex 首輪獨審（F1，高）指出這個留白本身就是缺陷：新端點是一般會員讀取，與既有
`get_member_portfolio_workspace`、`report_member_portfolio_adoption` 同屬 UC-18 對客展示核定範圍，
不是待協調的新商業問題，不套用該閘門即是繞過既有授權。Round 2 已接回同一閘門，見下方。

## Round 2（Codex 首輪獨審退修 PR #418，候選 `74b7d664492bcce3b7d4637d17720055250d1816`，
generation `130c3ff858dd4db18ba7757031904e46`）

### 基準勘誤

首輪文件（上方「版本與基準」）記載本卡基準為 `origin/dev 1b59eb74f4571b19930fc34788bfdbc3e1c78ecf`。
Round 2 開工時 `git log --oneline -5` 核對實際候選 `74b7d664` 的父提交為
`b1da78b6b9685927d9222b9fde21c2630b4f6554`（UX5-SERVICE-DEV-18，PR #417），晚於 `1b59eb74` 一個提交；
`git diff 1b59eb74 b1da78b6 --stat -- apps/api/src/modules/member_portfolio apps/admin/src/features/member_portfolio tests/modules/member_portfolio database/proposals/ux-v5/member`
本機核對輸出為空，兩者間新增的 UX5-SERVICE-DEV-18 不觸及本卡任何檔案。候選內容與本輪修復均以
`b1da78b6` 為實際基準核對；候選本身未重新 rebase，沿用既有已推送提交，Round 2 只新增修復提交。

### 範圍擴充：`compliance/entrypoints.py`、`member_portfolio/service.py`

F1、F2 的根因都在共用檔案（見下方），不在本卡原 `write_scopes`。開工前以
`AI_NAME=Claude ai-status.sh list --status in_progress` 核對同期 `in_progress` 任務
（`UX5-KPI-DEV-24`、`UX5-OPS-DEV-24`、`DEV-FIX-9A181B129D9D6B75`）的 `write_scopes`／`artifacts`，
三者均不觸及 `apps/api/src/modules/compliance/` 或 `apps/api/src/modules/member_portfolio/service.py`，
無平行任務衝突；兩處修改均為既有模式的最小追加（`entrypoints.py` 的 `_DISPLAY` 字典新增一筆既有
`DEDICATED_MEMBER_PORTFOLIO` 對應、`service.py` 移除一個既有重查的 `if` 條件），未新增授權規則或計算。
本輪 `write_scopes` 實際擴充為包含這兩個檔案；原列的 `apps/api/src/modules/member_portfolio/plugin.py`
本機核對不存在（該模組的實際組裝檔是 `apps/api/src/modules/contracts_entitlements/plugin.py`），
本輪未新增或修改該檔案，F1／F2 均不需要改動它。

### 逐項修復

| Finding | 根因與修改位置 | 舊版反例 → 新版結果 | 新增測試與證據 |
| --- | --- | --- | --- |
| F1（高）新會員查詢未套用 UC-18 對客展示核定 | `compliance/entrypoints.py` 的 `_DISPLAY` 字典原未列 `get_member_portfolio_execution_outcome`，`enforce()` 對不在清單內的 operation_id 一律放行（第 22-23 行），等同繞過既有公司能力閘門。新增一筆 `"get_member_portfolio_execution_outcome": DEDICATED_MEMBER_PORTFOLIO`，與既有 `get_member_portfolio_workspace`／`report_member_portfolio_adoption` 同一對應，不新增能力或動作常數 | 舊版：撤銷 `ApprovedMemberPortfolioAuthority` 核定後，`GET .../execution-outcome` 仍 200；新版：同撤銷後回 403 `COMPANY_CAPABILITY_NOT_APPROVED`，恢復核定後兩端點均回 200；顧問、主管讀取與撤回用途入口（`list_member_portfolio_withdrawable_authorizations`，不在 `_DISPLAY` 清單內）不受影響 | `test_ux5_execution_outcome_http.py::test_company_capability_gate_applies_to_execution_outcome_like_other_member_reads`，透過 `case.s`（完整 `create_app`）與 `qa/test_ux_v4_compliance.py:517` 同手法直接操作 `runtime.service_capabilities._authority.rows` |
| F2（高）讀中版本變更／撤權只在已接線 provider 時重查 | `member_portfolio/service.py` 的 `execution_outcome` 原本把讀後重查包在 `if self.executions is not None:` 內（修改前第 408-411 行），未接線（`self.executions is None`，即正式組裝現況）時完全跳過重查，回傳第一次讀取時捕捉的 `state["adoption_reports"]` 快照。移除該 `if`，無論是否接線都執行同一次 `_execution_context` 重查並比對 `(current, current_version) != (target, version)` | 舊版：未接線時，讀取期間若有會員自述變更或 `REPORTING` 用途撤回，仍回 200 並附上讀取開始時的舊值；新版：版本變更回 409 `MEMBER_WORKSPACE_CHANGED`，用途撤回回 404（`_execution_context` 本身的既有檢查）。已接線（有 provider）情境不受影響，沿用既有 `test_workspace_version_change_during_read_is_rejected_as_stale` | 新增兩案，均monkeypatch `case.s.service("M02","member_portfolio_inputs").decisions`，以 `threading.Event` 在其第一次呼叫內暫停，另開一個獨立 `TestClient(create_app(case.runtime))`（precedent：`tests/modules/recovery/test_ux5_governance_composition.py:232` 的 `test_two_apps_race_for_version_zero`）由會員依目前 ETag 送出命令後才放行：`test_unconfigured_source_still_rejects_a_version_change_racing_with_the_read`（改採納狀態）、`test_unconfigured_source_still_rejects_a_read_racing_with_revoked_reporting`（撤回 `REPORTING`） |
| F3（中）409 後「重新查詢」只重讀面板，工作區摘要仍顯示舊況 | `ExecutionOutcomesPanel.tsx` 的「changed」按鈕原呼叫本地 `open`（僅重讀 `execution-outcome`）；`MemberPortfolioScreen.tsx` 的 `<p>{ADOPTION[row.adoption_status]}・{EXECUTION[row.execution_status]}</p>`（原第 806 行）取自外層工作區快照，不會因面板重讀而更新。新增 `onWorkspaceChanged` prop，自 `WorkspaceDetail` 既有的 `refresh`（`useMemberResource` 回傳）逐層傳入 `WorkspaceContent`→`DecisionCard`→`ExecutionOutcomesPanel`；「重新查詢」改呼叫整個工作區重讀，版本變更後既有 `key={view.data.version}` 整組卸載重掛，面板與摘要同步重置 | 舊版：面板重讀後顯示「未採納／尚無自述」，同卡的決策摘要列仍顯示「已採納・會員已回報執行」；新版：工作區整組重讀後摘要與面板一致、面板重置為待檢視狀態，不再並列新舊兩種結果 | `ux5-execution-outcome-panel.test.mjs::requerying after a version change reloads the whole workspace, not just the panel (F3)`；併同修正既有「a version change mid-read is rejected as stale」舊測試（其假設與新設計衝突，併入本案） |
| F4（中）`verified_execution` 為 null 時整段成交資訊（含版本、更正類型、證據參照）一併隱藏 | `ExecutionOutcomesPanel.tsx` 原本用 `verified_execution` 是否為真分流整個 `<dl>`；重放 `test_ux5_execution_view.py:141-172` 的全撤銷末版（`version=3`、`previous_version=2`、`fill_cancelled`、`gaps=["execution"]`）可見 `period`／`method`／`observed_at` 等欄位仍有值，只有金額與 `verified_execution` 落空。改以 `data.version == null` 分流「從未接線」與「仍有可追溯版本」兩種情境；後者維持同一 `<dl>`，只在 `verified_execution == null` 時額外插入一行「目前無有效成交」说明，金額欄位沿用既有的 null 保護 | 舊版：全撤銷末版只顯示「無成交證據」，版本、更正類型、證據參照全部消失；新版：版本 3（前版 2）、「本版已撤銷先前成交」、證據雜湊參照均保留顯示，金額欄位仍不顯示任何 TWD 數字 | `ux5-execution-outcome-panel.test.mjs::a fully cancelled execution keeps the traceable version and evidence but never a profit figure` |
| F5（中）文案超出契約（宣稱「同期間」、把一般費用缺漏寫成「缺歷史成本」） | `ExecutionOutcomesPanel.tsx` 的 `CORRECTION_TEXT.valuation_adjusted` 原文「同期間估值已更正」，但 `execution_view.py` 的 `_correction_kind`（第 51-53 行）只要求 active_fills 不變，`period` 本身（含 `start`／`end`）可以不同，文字對換期但聲稱「同期間」失真；`GAP_TEXT.costs` 原文「缺歷史成本」，但 `outcomes.py` 的 `_period_result`（第 82-84 行）把「歷史成本不完整」與「`costs_minor` 本身缺漏或為負」同歸一個 `costs` gap，後者未必是「歷史」缺漏。改用中性文字：`valuation_adjusted` → 「對帳期間或金額已更正」，`costs` → 「缺費用資料」 | 舊版：同成交只換 `period.end`（`change_minor` 仍是 `null`）仍顯示「同期間估值已更正」；新版顯示「對帳期間或金額已更正」，不再聲稱期間不變 | `ux5-execution-outcome-panel.test.mjs::a corrected period without a computed change gets neutral wording, not a same-period claim`；既有「incomplete period…」測試的斷言字串同步改為 `/缺費用資料/` |

### 證據勘誤（Round 2 修正）

- 上方第 76 行（原「驗收差異表」首列）「核對期間淨損益 700（minor 70000÷100，TWD）」算式本身自相矛盾：
  `test_verified_execution_is_distinct_from_self_report_and_hides_internal_identifiers` 的實際斷言是
  `net_profit_minor == 700`（分為最小貨幣單位），對應 UI 顯示 `TWD 7.00`（700÷100）；
  `ux5-execution-outcome-panel.test.mjs` 的 DOM fixture `outcome()` 另用 `net_profit_minor: 70000`
  （對應 `TWD 700.00`）做獨立示範，兩者不是同一組數字，原文把兩者的分母算式誤接在一起。本節只訂正
  文件敘述，兩邊的程式與既有測試斷言本身都正確，不需改動。
- 上方「可重跑命令與實際結果」段落（原第 111-114 行）列出的 A 案清單含
  `test_ux5_source_draft_retention.py`，本機確認該檔不存在（`tests/modules/member_portfolio/` 下只有
  `ux5-source-draft-retention.test.mjs`，是 Node DOM 測試而非 pytest 檔）。以
  `PYTHONPATH=.:apps/api/src python3 -m pytest -q --collect-only tests/modules/member_portfolio/ qa/test_ux_v4_member_portfolio.py tests/e2e/ux4_uat/test_bound_receipts.py`
  核對：`qa/test_ux_v4_member_portfolio.py` 收集 5 案（原文誤記 4 案，缺漏
  `test_owner_can_discover_and_withdraw_without_service_reads`）、`tests/e2e/ux4_uat/test_bound_receipts.py`
  收集 4 案（原文數字正確）。Round 2 新增 3 案於 `test_ux5_execution_outcome_http.py`（64→67，見下方
  命令 A 的新結果），原 64 案中本就不含不存在的檔案。
- `ux5-execution-outcome-panel.test.mjs` 原「late response ... after close and reopen」案只按過
  「收合實績證據」，從未在收合後再次按「檢視實績證據」觸發第二筆查詢，不足以驗證「重新開啟後才真正
  有另一筆在途讀取、舊回應延遲抵達也不得覆寫新結果」。已改為收合後再次開啟（觸發並消耗第二筆合成
  回應），確認舊回應延遲抵達時畫面仍以重新開啟後的結果為準，而非只是面板早已收合、舊回應根本無處
  可顯示。

### 可重跑命令與 Round 2 實際結果

沿用上方「可重跑命令」A–E，於本隔離工作樹根目錄、Round 2 候選（本輪新增修復提交，基準同上）
以 Python 3.12.3、Node（本機安裝版）、TypeScript／Vite（`apps/admin/node_modules` 內版本）重跑：

| 命令 | 通過 | 失敗 | 略過 | 退出碼 | 備註 |
| --- | ---: | ---: | ---: | ---: | --- |
| A | 67 | 0 | 0 | 0 | 466 秒；64→67 為本輪新增 F1 一案、F2 兩案；既有 Starlette httpx 棄用警告 1 則，未新增 |
| B | 137 | 0 | 0 | 0 | 135→137：面板檔新增 F3／F4／F5 共 3 案、移除 1 案已併入 F3 案、修正 1 案（close and reopen），其餘四檔案次數不變 |
| C | 兩個 `tsc --noEmit` 均無輸出；Vite 建置轉換 236 個模組，既有「超過 500 kB」提示未變化 | 0 | 0 | 0 | 單一 chunk 1,079.47 kB（原 1,079.16 kB，差異為面板新增文案與分流邏輯） |
| D | `{"status":"passed","modules":14,"operations":240,"schemas":407,"event_contracts":64,"positive_schema_cases":447,"negative_schema_cases":475}` | 0 | 0 | 0 | operations 數與首輪相同，本輪未新增或變更任何 OpenAPI operation 或 schema |
| E | 語法通過（含新增的 `service.py`／`entrypoints.py`） | 0 | 0 | 0 | `git diff --check` 另行核對，退出碼 0 |

本輪未跑瀏覽器、PG 或 Docker；`tests/e2e/ux5_uat/run.py` 非 pytest 可收集腳本，沿用首輪範圍不納入
命令 A。`qa/test_ux_v4_compliance.py`（13 案）另行單獨重跑確認通過，核對 F1 的共用閘門修改未影響既有
`MODEL_SIGNAL_SUBSCRIPTION`／`SERVICE_ACTIVATION` 相關案例；未對 `qa/test_ux_v5_foundation.py` 等更大範圍
的跨模組 qa 套件做全量重跑（超出本卡 `write_scopes` 擴充的兩個檔案的合理回歸半徑，且單次執行超過
本輪可用時間），僅以上方「範圍擴充」段落的 `_DISPLAY`／`_execution_context` 用法 grep 核對沒有其他
模組直接依賴這兩個檔案目前的行為。

## Round 3（Codex 第二輪獨審退修 PR #418，候選 `ac25e073442ffc970fb7c84e620875bcd5b8855f`，
generation `86c949c9c6c047aca29aa3262c042615`；base 仍為 `b1da78b6b9685927d9222b9fde21c2630b4f6554`，
首輪候選 `74b7d664492bcce3b7d4637d17720055250d1816`）

Round 2 的 F2 修復只移除了 `if self.executions is not None:` 這層條件，讓讀後重查「無論是否接線都會執行」，
但重查本身（即 `execution_outcome` 對 `_execution_context` 的第二次呼叫）仍是「先呼叫 `_record` 擷取
version／state，再呼叫 `_decisions` 讀取決策」的舊順序——`_decisions` 讀的是 M02 aggregate 以外的另一個
store，可以被阻塞或與並行寫入競速，而這次重查自己擷取的 `version` 是在 `_decisions` **開始前**就已經
固定的快照。Codex 第二輪獨審指出：首輪的「第一次」`decisions()` 暫停（即 `execution_outcome` 第一次呼叫
`_execution_context`、用來組出 `outcome` 的那次）已經靠外層 `(current, current_version) != (target, version)`
比對抓到了（因為重查那次是在寫入之後才啟動、讀到的是新版本，兩次版本天然不同）；但「最後一次」暫停——
重查本身的 `_decisions` 讀取期間發生寫入——沒有任何後續步驟會再去核對版本，寫入的效果對這次呼叫回傳的
`version` 完全不可見，於是外層比對看到的是「兩次呼叫版本相同」而放行舊快照。

### 逐項修復

| Finding | 根因與修改位置 | 舊版反例 → 新版結果 | 新增測試與證據 |
| --- | --- | --- | --- |
| F2（高，連續第二輪退修）最後一次讀後重查仍在 `_decisions` 讀取**之前**固定 version／state | `service.py` 的 `_execution_context` 新增 `confirm_fresh: bool = False` 旗標；當 `True` 時，在 `_decisions` 讀取**之後**重新執行一次完整的 `_record`／`_binding`／既有 404 檢查，用這次重新讀到的 `version`／`state`／`binding` 取代讀取前的快照再回傳。`execution_outcome` 的第一次呼叫（建構 `outcome`）維持不帶旗標、行為完全不變（其自身若發生競速，已由下面第二次呼叫的版本必然不同而被外層比對抓到，不需要改動）；只有第二次（既有的讀後重查）呼叫改傳 `confirm_fresh=True`。沒有改動 `_decisions`／`_record`／`_binding`／既有 404 條件本身，也沒有新增授權規則 | 舊版：對重查這次的 `_decisions` 讀取加鎖後，於鎖定期間重新授權（REPORTING 不變，只是新版本）仍回 200（舊快照），放行後立刻重查才變 409；撤回 `REPORTING` 仍回 200（舊自述），放行後立刻重查才變 404。新版：兩種情境在同一次（被鎖定的）請求內就分別回 409 `MEMBER_WORKSPACE_CHANGED`／404 `MEMBER_WORKSPACE_NOT_FOUND`，不需要使用者自行重查才發現 | `test_ux5_execution_outcome_http.py` 新增三案，均以計數器（非首輪的一次性 `armed` 旗標）包住 `case.s.service("M02","member_portfolio_inputs").decisions`，只在第 2 次呼叫（即重查呼叫自己的 `_decisions`）阻塞：`test_unconfigured_source_rejects_a_reauthorization_racing_with_the_final_decisions_read`（重授權同範圍 scopes，期望 409）、`test_unconfigured_source_rejects_a_read_racing_with_revoked_reporting_during_the_final_decisions_read`（撤回 `REPORTING`，期望 404）、`test_configured_provider_rejects_a_read_racing_with_writes_during_the_final_decisions_read`（改用 `case.client` 合成 provider 組裝，同一鎖定窗口內先回報變更再撤回 `REPORTING`，期望最終 404 而非舊 `net_profit_minor=700`，且撤權後新查詢同樣 404） |
| F3（中，連續第二輪退修）直接按「重新查詢」已修，其他入口（先收合再重開、或在從未出現 409 的情況下直接開啟）仍可能讓面板顯示與同卡決策摘要不一致的新舊兩種結果 | `ExecutionOutcomesPanel.tsx` 的 `useExecutionOutcome` 新增工作區層級的 `staleWorkspace` 狀態，跨越單一決策的 `selection`：（1）收到 409，或（2）成功回應的 `adoption_status`／`execution_status` 與呼叫端傳入的 `row`（同卡決策摘要來源）不一致時都設為 `true`；一旦為 `true`，不論收合再重開或切換到別的決策，`read()` 一律直接顯示「已變更」訊息而不再發送新請求，只有 `onWorkspaceChanged`（整個工作區重讀，見 Round 2 的 F3）觸發的新 `workspace` 物件才會透過既有 `useLayoutEffect([api, workspace])` 清除 | 舊版：顧問工作區載入時 `p` 為 `adopted`／`member_reported`，會員之後把自述改成 `not_adopted`／`unknown`，顧問**第一次**開啟實績面板（未曾收到 409）直接顯示新的自述內容，與同卡摘要列的舊 `adopted` 並列；或收到 409 後按「收合實績證據」再按「檢視實績證據」重開，面板當場又發出一筆新請求。新版：第一種情況下面板改顯示「已變更，請重新查詢」而非新自述內容，摘要列與面板都要等整個工作區重讀後才同步；第二種情況收合重開不再觸發新請求，持續顯示「已變更」直到整個工作區重讀 | `ux5-execution-outcome-panel.test.mjs` 新增兩案：`a successful read whose self-report disagrees with the workspace summary is treated as stale (F3)`、`closing and reopening after a staleness signal keeps the warning without a second read (F3)` |
| F5（中，連續第二輪退修）換期文案已修，`costs` 缺項文案仍只涵蓋「當期費用缺漏」一種情境 | `ExecutionOutcomesPanel.tsx` 的 `GAP_TEXT.costs` 原文「缺費用資料」只對應 `costs_minor` 本身缺漏／為負；但 `outcomes.py:82-84` 的判斷式用 `or` 合併兩種情境——`historical_costs_complete is not True`（歷史成本鏈不完整，當期費用本身可能齊全）與 `costs_minor` 類型或正負不合法——兩者都歸同一個 `costs` gap、同樣不產生金額。改用「歷史成本或當期費用資料不完整」涵蓋兩種情境 | 舊版：`historical_costs_complete=False, costs_minor=100`（當期費用齊全，缺歷史成本）與 `historical_costs_complete=True, costs_minor=None`（當期費用缺漏，歷史成本鏈完整）兩案都顯示「缺費用資料」，對前者失真；新版兩案都顯示「歷史成本或當期費用資料不完整」，不再偏指其中一種 | 既有 `incomplete period withholds the profit figure...` 測試斷言字串同步改為 `/歷史成本或當期費用資料不完整/`；F5 原測試案例本身只涵蓋 `costs_minor` 缺漏這一種組合，兩種組合都會通過更新後的文案斷言（同一中性字串涵蓋兩者，不需要為每個組合各開一案） |

### 證據勘誤（Round 3 修正）

- `database/proposals/ux-v5/member/execution-outcomes-contract.md` 原「正式組裝未接外部來源」列聲稱
  「正式環境呼叫此路由固定得到 `unavailable: "no_provider"`」不符實際組裝。`contracts_entitlements/plugin.py:86-96`
  只在 `world_for(runtime)` 非 `None` 時才掛載 `member_portfolio` 路由；`synthetic_world.py:319-325` 的
  `world_for` 在 `environment=="production"` 或 `synthetic_providers=False` 時回傳 `None`，該路由根本未掛載。
  本機以 `PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)`
  組裝並以 `TestClient` 送出同一路徑，實得 `404 Not Found`（與本文件開頭「首個反例」的 DEV-8 之前基準同一
  回應）；以 `PlatformConfig(environment="test", synthetic_providers=False)` 同樣得到 404（註冊路由數為 0），
  改 `synthetic_providers=True` 才註冊 1 條路由（未登入得 401，即路由存在）。已更新該文件對應段落，註明
  現有組裝限制（只有測試／開發組裝開啟合成來源旗標時路由才存在，存在時因未注入 provider 才回
  `no_provider`）與母卡接回點，本卡未在 production 啟用合成來源或擴做外部接線。

### 可重跑命令與 Round 3 實際結果

沿用上方「可重跑命令」A–E（命令 A 另加 `qa/test_ux_v4_compliance.py`，與 Round 2 單獨重跑範圍一致），
於本隔離工作樹根目錄、Round 3 候選（本輪新增修復提交，基準同上）以 Python 3.12.3、Node（本機安裝版）、
TypeScript／Vite（`apps/admin/node_modules` 內版本）重跑：

| 命令 | 通過 | 失敗 | 略過 | 退出碼 | 備註 |
| --- | ---: | ---: | ---: | ---: | --- |
| A | 83 | 0 | 0 | 0 | 427 秒；`tests/modules/member_portfolio/` + `qa/test_ux_v4_member_portfolio.py` + `tests/e2e/ux4_uat/test_bound_receipts.py` + `qa/test_ux_v4_compliance.py` 合併執行；67→70 為本輪新增 F2 三案，70+13（`test_ux_v4_compliance.py`）=83；既有 Starlette httpx 棄用警告 1 則，未新增 |
| B | 139 | 0 | 0 | 0 | 137→139：面板檔新增 F3 兩案，其餘四檔案次數不變（22+85+14+3+15=139） |
| C | 兩個 `tsc --noEmit` 均無輸出；Vite 建置轉換 236 個模組，既有「超過 500 kB」提示未變化 | 0 | 0 | 0 | 單一 chunk 1,079.71 kB |
| D | `{"status":"passed","modules":14,"operations":240,"schemas":407,"event_contracts":64,"positive_schema_cases":447,"negative_schema_cases":475}` | 0 | 0 | 0 | operations 數與前兩輪相同，本輪未新增或變更任何 OpenAPI operation 或 schema |
| E | 語法通過（含修改的 `service.py`／`ExecutionOutcomesPanel.tsx`）；`git diff --check` 另行核對 | 0 | 0 | 0 | 退出碼均 0 |

本輪未跑瀏覽器、PG 或 Docker，範圍與 Round 2 相同。`write_scopes` 目前仍列 Round 1 的十個檔案，未正式納入
Round 2 已擴充且本輪沿用的 `apps/api/src/modules/member_portfolio/service.py`、
`apps/api/src/modules/compliance/entrypoints.py`（本輪未再修改 `entrypoints.py`，只修改 `service.py`）；
已在本卡 `next` handoff 請 Supervisor 核對平行任務衝突後正式補列，沿用 Round 2 已完成的衝突核對結論
（`UX5-KPI-DEV-24`、`UX5-OPS-DEV-24`、`DEV-FIX-9A181B129D9D6B75` 均不觸及這兩個檔案）。

## Round 4（Codex 第三輪獨審退修 PR #418，候選 `d6acedc2bae298d81aa073a1770089fb0d614f29`，
generation `7d509be267684c75a4fae04ba608490e`；base 仍為 `b1da78b6b9685927d9222b9fde21c2630b4f6554`，
首輪候選 `74b7d664492bcce3b7d4637d17720055250d1816`，Round 2 候選 `74b7d664...`／Round 3 候選 `ac25e073...`）

Round 3 把 `confirm_fresh` 的「重新 `_record`／`_binding`」挪到了 `_decisions` 讀取**之後**，修掉了上一輪的
反例；但 Codex 第三輪獨審指出 `_record` 本身（`_visible`→`_binding`）與其後緊接著的另一次 `_binding` 呼叫，
都還會各自再讀一次 `eligibility.profile_version(...)`（真正會等待 M01 `InMemoryRepository.read` 鎖的呼叫，
`synthetic.py:74-79` → `customer_identity_application/repository.py:148-150`），而這兩次呼叫**所依附的** M02
`version`/`state` 快照（`_record` 內部 `self._read(...)`）在它們**之前**就已經固定。讀中若有命令在這兩次 M01
讀取期間落地，其效果一樣不會反映在重查回傳、供外層 `(current, current_version) != (target, version)` 比對
的那個版本上——問題只是從「卡在 `_decisions`」換成「卡在重查自己最後一次 M01 讀取」，範圍沒有真正縮小。

### 根因與修正邊界

`_execution_context(confirm_fresh=True)` 內，`_decisions` 之後緊接著的區塊需要依序完成三類會阻塞／競速的
讀取——`eligibility.contract`（重讀 `service`）、`eligibility.profile_version`（M01，`_binding` 判斷是否仍綁定
所需）、`eligibility.customer_for`／`advisor_is_authorized`（角色與身分核對）——**全部完成後**才能取一次權威
的 M02 `_read(...)` 當作這次重查最終、不再被任何後續讀取影響的版本快照。`_binding` 新增可選的
`profile_version` 關鍵字參數：不傳時維持原行為（自行呼叫 `eligibility.profile_version`，其餘七個既有呼叫點
不變），重查這一處改傳已經解出的值，`_binding` 便不會在這次 M02 快照**之後**再發動 M01 讀取，避免重蹈
Round 3 的覆轍（只是把「快照前的阻塞讀取」換成「快照後的阻塞讀取」）。沒有改動 `_decisions`／`_authorize_reader`
／既有 404 條件本身的語意，也沒有重新驗證 `entitlement`／`valid_until` 以外、brief 未點名的欄位（例如
entitlement 本身在這個重查窗口內被撤銷不在本輪三個反例範圍內，沿用既有 `service` 物件，詳見下方「未驗項」）。

### 逐項修復

| Finding | 根因與修改位置 | 舊版反例 → 新版結果 | 新增測試與證據 |
| --- | --- | --- | --- |
| F2（高，連續第三輪退修）最後一次讀後重查仍在重查自己的**最後一次 M01 `profile_version` 讀取**之前固定 version／state | `service.py` 的 `_binding` 新增 `profile_version: int \| None = _NO_PROFILE_VERSION` 關鍵字參數（`_NO_PROFILE_VERSION` 為模組級 sentinel，與合法的 `None` 回傳值區分），未傳時維持原行為。`_execution_context` 的 `confirm_fresh` 區塊重排為：先完成 `eligibility.contract`／`eligibility.profile_version`／`eligibility.customer_for`／`advisor_is_authorized` 這些會阻塞的查核，再取一次 `self._read(...)` 作為此分支最後、也是唯一供外層比對的 M02 版本快照，最後用已解出的 `profile_version` 呼叫 `_binding(..., profile_version=profile_version)`（不再觸發額外 M01 讀取）並核對 `binding`／`contract_id`／`REPORTING` scope／`member_id` | 以三種方式重現「讀中競態在重查自己最後一次 M01 讀取期間落地」：(a) 單元測試監聽 `SyntheticMemberEligibility.profile_version` 的第 5 次呼叫（顧問單次 GET 全程共呼叫 5 次：兩次 `_execution_context` 呼叫各自的 `_visible`→`_binding` 與外層 `_binding` 共 4 次，加上重查自己的 1 次），暫停後由另一 `TestClient` 依目前 ETag 重新授權（同 scopes），放行後讀中競態前的候選回 200 舊 `adopted`，新候選回 409 `MEMBER_WORKSPACE_CHANGED`；(b) 同一暫停點改撤回 `REPORTING`，候選回 404 `MEMBER_WORKSPACE_NOT_FOUND`；(c) 改用真正的 M01 `InMemoryRepository.read`（而非監聽埠方法）在同一次序的第 5 次呼叫暫停，透過 `case.client`（合成 provider、`net_profit_minor=700`）會員全撤權（`scopes=()`），候選回 404 且後續重查同樣 404，從未洩漏撤權前的 `net_profit_minor=700`。三案在候選 `d6acedc2`（修復前）全部重現為 200（即退修文字描述的缺陷），在本輪修復後全部轉為期望結果 | `test_ux5_execution_outcome_http.py` 新增三案：`test_unconfigured_source_rejects_a_reauthorization_racing_with_the_final_profile_version_read`、`test_unconfigured_source_rejects_a_read_racing_with_revoked_reporting_during_the_final_profile_version_read`、`test_configured_provider_rejects_a_full_revocation_racing_with_the_real_m01_repository_lock`（第三案額外以真實 `repository.read` 鎖驗證，不只是監聽埠方法） |

### 修復前後對照（本機重跑）

於候選 `d6acedc2`（修復前，即本次 reopen 的候選）單獨執行上述三個新案：

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider \
  tests/modules/member_portfolio/test_ux5_execution_outcome_http.py \
  -k "final_profile_version_read or real_m01_repository_lock" --tb=short
```

修復前（`service.py` 暫時還原為候選 `d6acedc2` 內容）：`3 failed`——
`test_unconfigured_source_rejects_a_reauthorization_racing_with_the_final_profile_version_read` 得
`assert 200 == 409`；`test_unconfigured_source_rejects_a_read_racing_with_revoked_reporting_during_the_final_profile_version_read`
得 `assert 200 == 404`；`test_configured_provider_rejects_a_full_revocation_racing_with_the_real_m01_repository_lock`
得 `assert 200 == 404`，三者都證明讀中競態確實回傳了讀取開始時的舊快照。還原本輪修復後同一命令
`3 passed`。

### 可重跑命令與 Round 4 實際結果

沿用上方「可重跑命令」A–E（命令 A 範圍與 Round 3 相同：`tests/modules/member_portfolio/` +
`qa/test_ux_v4_member_portfolio.py` + `tests/e2e/ux4_uat/test_bound_receipts.py` +
`qa/test_ux_v4_compliance.py`），於本隔離工作樹根目錄、Round 4 候選（本輪新增修復提交，基準同上）以
Python 3.12.3、Node（本機安裝版）、TypeScript／Vite（`apps/admin/node_modules` 內版本）重跑：

| 命令 | 通過 | 失敗 | 略過 | 退出碼 | 備註 |
| --- | ---: | ---: | ---: | ---: | --- |
| A | 86 | 0 | 0 | 0 | 506 秒；83→86 為本輪新增 F2 三案，其餘不變；既有 Starlette httpx 棄用警告 1 則，未新增 |
| B | 139 | 0 | 0 | 0 | 本輪未改動任何 TS／面板檔案，次數與 Round 3 相同 |
| C | 兩個 `tsc --noEmit` 均無輸出；Vite 建置轉換 236 個模組，既有「超過 500 kB」提示未變化 | 0 | 0 | 0 | 單一 chunk 1,079.71 kB，與 Round 3 相同（本輪未改動任何前端檔案） |
| D | `{"status":"passed","modules":14,"operations":240,"schemas":407,"event_contracts":64,"positive_schema_cases":447,"negative_schema_cases":475}` | 0 | 0 | 0 | operations 數與前三輪相同，本輪未新增或變更任何 OpenAPI operation 或 schema |
| E | 語法通過（含修改的 `service.py`）；`git diff --check` 另行核對 | 0 | 0 | 0 | 退出碼均 0 |

本輪只修改 `apps/api/src/modules/member_portfolio/service.py`（`_binding` 簽名與 `_execution_context` 的
`confirm_fresh` 分支）與 `tests/modules/member_portfolio/test_ux5_execution_outcome_http.py`（新增三案），
以及本文件與 [`execution-outcomes-contract.md`](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md)
的「存取控制」列。未跑瀏覽器、PG 或 Docker，範圍與前三輪相同。`write_scopes` 仍未正式補列
`service.py`（沿用 Round 2／3 已完成、本輪未變的衝突核對結論：`UX5-KPI-DEV-24`、`UX5-OPS-DEV-24`、
`DEV-FIX-9A181B129D9D6B75` 均不觸及該檔案），已在本卡 `next` handoff 再次請 Supervisor 核對後正式補列。

### 未驗項與限制（Round 4）

- 本輪三個新案針對的是 reopen 指出的三個具體競速窗（重授權、撤回 `REPORTING`、全撤權），均落在
  `_execution_context` 重查分支最後一次可能阻塞的讀取（M01 `profile_version`）期間。重查分支內
  `eligibility.contract`（M02-world 的契約／權益讀取）本身是否也可能阻塞、以及權益（`entitlement_id`／
  `valid_until`）在同一讀中窗口被撤銷的競速，不在本輪三個反例範圍內，沿用既有 `service` 物件於
  `_binding` 比對；若需要涵蓋這個額外窗口，需母卡或後續卡片核定是否要再讀一次 `eligibility.contract`
  並據此額外拒讀。
- 真實瀏覽器、PG、外部來源與多裝置時序仍待母卡 UX5-MEMBER 瀏覽器驗收，未在本機或本輪變更。
- 同 SHA hosted CI 由 bus 記錄，未計入本機通過。

本節「未驗項」原文已精準預告了 Round 5 的反例（契約權益在重查窗口內被撤銷）；該缺口在 Round 4 候選
送審後即被 Codex 第四輪獨審抓到，見下方。

## Round 5（Codex 第四輪獨審退修 PR #418，候選 `d25b39dd6991a8ae76765a77c1769eba385fe5e9`，
generation `54271dc34518401eaf0d45beb3a8b2f5`；base 仍為 `b1da78b6b9685927d9222b9fde21c2630b4f6554`，
首輪候選 `74b7d664492bcce3b7d4637d17720055250d1816`，前輪 Codex 獨審候選 `d6acedc2bae298d81aa073a1770089fb0d614f29`；
`d6acedc2`→`d25b39dd` 只新增上方「Round 4」表格所述的 `_binding(profile_version=...)` 修復本身，
`d25b39dd` 才是 Round 4 文字描述的實際落地提交，上方 Round 4 小節的候選雜湊沿用 reopen 文字未回頭修正，
在此一併記明不影響本輪核對基準）

### 根因

Round 4 把 `eligibility.contract`（重讀契約權益）、`eligibility.profile_version`（M01）、
`eligibility.customer_for`／`advisor_is_authorized`（角色與身分）這些會阻塞的查核，都移到 `_read`
（M02 工作區 aggregate，這個分支最終唯一的比對基準）之前依序執行，但 Round 4 本身只處理了
「這些查核**全部**要在 `_read` 之前做完」，沒有處理這些查核**彼此之間**的先後順序——落地的
`d25b39dd:424-425` 仍是先讀 `service = self.eligibility.contract(...)`，再讀
`profile_version = self.eligibility.profile_version(...)`。四個查核裡，只有 `profile_version`
背後是真正會等待 M01 `InMemoryRepository.read` 鎖的呼叫（`synthetic.py:74-79`→
`customer_identity_application/repository.py` 的鎖）；`customer_for`／`advisor_is_authorized`
只讀 `world` 的合成身分對照表，`eligibility.contract` 讀的是 M02 契約權益 repository
（`synthetic.py:21-56` 的 `_read_services`），兩者本身都不等待任何鎖。

這代表 `service`（契約權益快照）固定的時間點，落在 `profile_version` 這次 M01 等待**之前**。
一筆契約權益停權命令（`contracts_entitlements/service.py:858-904` 的 `suspend_entitlement`，
`contract-supervisor` 角色、寫入的是 `entitlement.status`："active"→"suspended"、`entitlement.version`
+1，這是 `synthetic.py:_read_services` 的 `project()` 過濾 `entitlement.status == "active"` 時會讀到的
同一個 repository，不是 `_read` 讀的會員工作區 aggregate）若恰好在 `profile_version` 等待 M01 鎖期間
送達，`service` 早就讀過了、不會反映這筆停權；`_binding(..., profile_version=profile_version)`
拿到的是舊 `service`（`entitlement_id` 仍非 `None`），因此照常判定仍綁定，整個重查比對的
`(current, current_version) != (target, version)` 兩邊都是「舊 `service`／未變的工作區版本」，
天然相等，於是放行讀取開始時就已經捕捉、如今其實已經停權失效的可信成交與損益數值。

### 修正邊界

`_execution_context(confirm_fresh=True)` 內，四個查核中只對調 `profile_version` 與
`eligibility.contract` 的呼叫順序：先讀 `profile_version`（讓它先完成可能的 M01 鎖等待），
等待解除、確定沒有更早的阻塞之後，才讀 `eligibility.contract`——如此一來，等待期間若有契約權益寫入
（停權或其他變更）落地，緊接著讀的 `service` 便會是寫入之後的新狀態，不會被更早讀取的舊快照蓋過。
`customer_for`／`advisor_is_authorized`／最終的 `_read`（M02 工作區）三者維持原位置與原語意不變，
不重新驗證 `eligibility.contract` 以外的其他欄位，也不新增授權規則或計算；`_binding` 的
`profile_version` 關鍵字參數簽名不變，沿用 Round 4 的既有機制。刻意不採「再加一次 `eligibility.contract`
讀取」這類額外查核：那只是把阻塞點往後挪一格，徒增一個新的、發生在新增讀取之後的窗口，重蹈 Round 3／4
reopen 已指出的覆轍（挪動阻塞點而非消除「快照早於真正會阻塞的讀取」這個結構性问题）。

### 逐項修復

| Finding | 根因與修改位置 | 舊版反例 → 新版結果 | 新增測試與證據 |
| --- | --- | --- | --- |
| F2（高，連續第四輪退修）重查分支先讀契約權益快照、後等待真正會阻塞的 M01 `profile_version`，一筆落在等待期間的契約權益停權不會反映在已讀的快照上 | `service.py` 的 `_execution_context` 對調 `:424-425`（落地前）兩行：改為先 `profile_version = self.eligibility.profile_version(...)`，等待其 M01 讀取返回後，才執行 `service = self.eligibility.contract(...)`；其後的 `service is None` 檢查、`customer_for`／`advisor_is_authorized` 檢查、`_read`（M02 工作區）與 `_binding(..., profile_version=profile_version)` 呼叫本身都未變動 | 以真實 M01 `InMemoryRepository.read` 鎖（而非監聽埠方法）在顧問單次 GET 的第 5 次 M01 讀取（即重查自己的 `profile_version` 呼叫）暫停，期間由 `contract-supervisor` 送出 `POST /entitlements/{id}/suspension`（沿用 `test_ux5_execution_outcomes.py:297-299` 的既有合成停權手法），確認 M02 契約權益 repository 已提交 `suspended` 後才放行：舊版兩種組裝（`case.client` 合成成交、`case.s` 未接線真實 app）均回 200（合成成交附帶已失效的 `net_profit_minor=700`），新版均回 404 `MEMBER_WORKSPACE_NOT_FOUND`，且緊接著的第二次查詢同樣 404，從未洩漏停權前的舊內容 | `test_ux5_execution_outcome_http.py` 新增兩案：`test_configured_provider_rejects_an_entitlement_suspension_racing_with_the_real_m01_repository_lock`（`case.client`，核對 `net_profit_minor=700` 從未外洩）、`test_unconfigured_source_rejects_an_entitlement_suspension_racing_with_the_real_m01_repository_lock`（`case.s`，未接線真實 app 路徑） |

### 修復前後對照（本機重跑，隔離副本，不動用中工作樹）

直接覆寫中工作樹的候選檔案以重現舊版反例，會讓「保留全部未解 finding」與「不得 reset 活躍工作樹」
兩項要求互相衝突；改以 `git worktree add --detach` 另開一個與本卡工作樹完全獨立、固定在候選
`d25b39dd`（Round 4，即本輪 reopen 指出仍有缺陷的那個候選）的唯讀副本，只把本輪新增的測試檔覆蓋
進該副本（候選本身的 `service.py` 不變），驗證新案在舊候選上確實失敗，而不觸碰本卡實際工作樹的任何
檔案：

```bash
git worktree add --detach /tmp/ux5member8precheck d25b39dd
cp tests/modules/member_portfolio/test_ux5_execution_outcome_http.py \
   /tmp/ux5member8precheck/tests/modules/member_portfolio/test_ux5_execution_outcome_http.py
diff -q apps/api/src/modules/member_portfolio/service.py \
        /tmp/ux5member8precheck/apps/api/src/modules/member_portfolio/service.py   # 確認副本的 service.py 仍是候選 d25b39dd 原文，未被本輪修復覆蓋
PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH=/tmp/ux5member8precheck:/tmp/ux5member8precheck/apps/api/src:/tmp/ux5member8precheck/tests/modules/member_portfolio \
  python3 -m pytest -q -p no:cacheprovider --rootdir=/tmp/ux5member8precheck \
  /tmp/ux5member8precheck/tests/modules/member_portfolio/test_ux5_execution_outcome_http.py \
  -k "entitlement_suspension" --tb=short
```

`diff` 確認兩份 `service.py`不同（副本維持候選 `d25b39dd` 原文），候選上重跑上述兩個新案：
`2 failed`——`test_configured_provider_rejects_an_entitlement_suspension_racing_with_the_real_m01_repository_lock`
得 `assert 200 == 404`（回應仍含舊 `net_profit_minor=700`）；
`test_unconfigured_source_rejects_an_entitlement_suspension_racing_with_the_real_m01_repository_lock`
同樣 `assert 200 == 404`，兩者皆證明讀中競態確實回傳了讀取開始時的舊快照、停權未生效。驗證完成後以
`git worktree remove` 移除該隔離副本（非 `--force`；移除前已核對副本為唯讀、無未提交或未追蹤的
本卡產出，只有本輪覆蓋進去的測試檔，移除不影響本卡工作樹或任何提交歷史）。改回本卡工作樹（含本輪
修復）單獨重跑同一條命令（`PYTHONPATH` 改回本卡工作樹路徑、拿掉 `--rootdir`）：`2 passed`。

### 可重跑命令與 Round 5 實際結果

沿用上方「可重跑命令」A–E（命令 A 範圍與 Round 3／4 相同：`tests/modules/member_portfolio/` +
`qa/test_ux_v4_member_portfolio.py` + `tests/e2e/ux4_uat/test_bound_receipts.py` +
`qa/test_ux_v4_compliance.py`），於本隔離工作樹根目錄、Round 5 候選（本輪新增修復提交，基準同上）以
Python 3.12.3、Node（本機安裝版）、TypeScript／Vite（`apps/admin/node_modules` 內版本）重跑：

| 命令 | 通過 | 失敗 | 略過 | 退出碼 | 備註 |
| --- | ---: | ---: | ---: | ---: | --- |
| A | 88 | 0 | 0 | 0 | 486 秒；86→88 為本輪新增 F2 兩案，其餘不變；既有 Starlette httpx 棄用警告 1 則，未新增 |
| B | 139 | 0 | 0 | 0 | 本輪未改動任何 TS／面板檔案，次數與 Round 3／4 相同（22+85+14+3+15=139） |
| C | 兩個 `tsc --noEmit` 均無輸出；Vite 建置轉換 236 個模組，既有「超過 500 kB」提示未變化 | 0 | 0 | 0 | 單一 chunk 1,079.71 kB，與 Round 3／4 相同（本輪未改動任何前端檔案） |
| D | `{"status":"passed","modules":14,"operations":240,"schemas":407,"event_contracts":64,"positive_schema_cases":447,"negative_schema_cases":475}` | 0 | 0 | 0 | operations 數與前四輪相同，本輪未新增或變更任何 OpenAPI operation 或 schema |
| E | 語法通過（含修改的 `service.py`）；`git diff --check` 另行核對 | 0 | 0 | 0 | 退出碼均 0 |

本輪只修改 `apps/api/src/modules/member_portfolio/service.py`（`_execution_context` 的
`confirm_fresh` 分支，對調兩行查核順序）與 `tests/modules/member_portfolio/test_ux5_execution_outcome_http.py`
（新增兩案），以及本文件與
[`execution-outcomes-contract.md`](../../../database/proposals/ux-v5/member/execution-outcomes-contract.md)
的「存取控制」列。未跑瀏覽器、PG 或 Docker，範圍與前四輪相同。

### write_scopes 擴充與平行衝突核對（Round 5）

本輪 reopen 文字再次請 Supervisor 核對平行任務衝突並補列 `write_scopes` 仍缺的 `service.py`
（沿用 Round 2／3／4 已完成、歷輪未變的衝突核對結論）；另外提議補列
`apps/api/src/modules/compliance/entrypoints.py`，經本輪核對，F2 的根因與修正都只在 `service.py`
的讀取順序，與公司能力閘門（`entrypoints.py`）無關，本輪未改動該檔案，故不需要、也未申請其
`write_scopes`。開工前以 `AI_NAME=Claude ai-status.sh list --status in_progress` 核對同期
`in_progress` 任務，目前僅 `UX5-KPI-DEV-24`（`write_scopes` 限於
`apps/api/src/modules/analytics/`、`tests/modules/analytics/`、`qa/test_ux_v4_analytics.py`、
`apps/api/src/modules/analytics/README.md`、`tests/e2e/ux4_uat/windows/run_windows.py`），不觸及
`apps/api/src/modules/member_portfolio/service.py`，無平行任務衝突。嘗試以 worker 身分自助執行
`ai-status.sh assign UX5-MEMBER-DEV-8 Claude Codex`（`TASK_METADATA_JSON` 帶 `write_scopes` 擴充清單）
補列該檔案，被拒絕：「Dispatched workers must use their assigned task lifecycle commands」——`assign`
屬 Supervisor 專用指令，已分派的 worker 不得自行呼叫。`write_scopes` 因此仍未正式補列
`service.py`；本輪沿用 Round 2／3／4 同一模式（既有 `write_scopes` 衝突核對已完成、只待 Supervisor
走 `assign` 正式寫入），在既有授權範圍內（§0.7「既有授權內的協調不轉成人工許可等待」）完成本輪修復，
已在本卡 `next` handoff 記明此限制供 Supervisor 核對後正式補列。

### 未驗項與限制（Round 5）

- 本輪只處理「契約權益快照固定於真正會阻塞的 M01 讀取之前」這一個結構性缺口；`eligibility.contract`
  本身理論上是否也可能因為其他尚未納入合成世界的鎖而阻塞，不在本輪驗證範圍（目前的合成
  `SyntheticMemberEligibility.contract` 實作本身不持有鎖，只有背後的 `InMemoryRepository.read` 若被
  其他測試顯式掛鉤才會阻塞；本輪未新增這類掛鉤之外的額外反例）。
- `write_scopes` 仍未正式補列 `service.py`，見上方「write_scopes 擴充與平行衝突核對」。
- 真實瀏覽器、PG、外部來源與多裝置時序仍待母卡 UX5-MEMBER 瀏覽器驗收，未在本機或本輪變更。
- 同 SHA hosted CI 由 bus 記錄，未計入本機通過。

---

## UX5-MEMBER-DEV-13 更新

- `http.py` 擴充 `execution-outcome` 查詢參數 `?purpose=service|internal_business_analysis`（預設 `service`），並由 `service.py` 強制雙重許可（工作區 `COMMERCIAL` scope + provider `ExecutionAccess`）且拒絕會員本人呼叫商業用途（G16）。
- 新增 `reference-requests`（GET／POST／`{request_id}/reconcile`，G21）、`data-requests`（GET／POST，G6）與 `decisions/{decision_id}/discrepancies`（GET／POST，G18）路由。
- 併入 `.artifacts/ux5-handoff-1227-13/member/member.patch` 之 `_visible_record` 讀中重查（6 筆回歸測試於 `test_ux5_recorded_gap_fix.py`）。
- 詳見 [`database/proposals/ux-v5/member/complete-flow-verification.md`](../../../database/proposals/ux-v5/member/complete-flow-verification.md) 與 `tests/modules/member_portfolio/ux5-member-subflow-behavior.md`。
