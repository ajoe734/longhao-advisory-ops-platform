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
