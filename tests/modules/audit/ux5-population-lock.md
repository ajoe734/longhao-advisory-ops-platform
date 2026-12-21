# UX5-AUDIT-DEV-5 完整母體與可重現鎖樣

接回 [UX5-AUDIT W01、UC-20-A 步驟 3–4](../../../project/ux-v5-workpackets/UX5-AUDIT.md)。核心及三個 QA 正例已通過本機回歸，最新結果見 O–S。A–N 保留先前定位與各版實跑紀錄。交審前須處理 Git 作者與獨審人重名。母卡與前案候選均未變更。

## 版本與寫入邊界

- 隔離分支 `codex/ux5-audit-dev-5` 開工時 `git fetch origin` 後的 HEAD 與 origin/dev 均為 `c80cd53d85c7afd5c504877590446c9b415e410b`。開始時遠端無同名分支、無 PR。未追蹤的管理端依賴連結不納入提交。
- 依次執行 `git merge-base --is-ancestor <merge_sha> HEAD`、`git show --format='%h %s' --name-only <merge_sha>`，四次祖先核對均退出 0。#139 讀取恢復 `012205cb15a92459995740e787be8ac893ef917a`、#152 取證隔離 `04d320747a56a1eeb82fc38d5c4c4c017d6692f5`、#167 命令隔離 `7c449ec1ecfb033e6c41e6a62f3547ffa99de4eb`、#172 缺失期限 `81accdd8f645d5e932a7a90433bf4104f4efc2bd` 已包含。
- 狀態 CLI 的在辦稽核卡與已登記工作樹的六檔狀態均未見平行寫入。查核 `apps/api/src/modules/audit/http.py::register/mutate`、`longhao_platform/app.py::PlatformRuntime.bootstrap`、`bus.py::CommandBus.execute`、`store.py::InMemoryAtomicStore.execute`。唯一計畫寫入者為 `AuditService` 的已註冊 handler。前端 `Plan.tsx` 依 `allowed_actions` 呼叫樣本與證據包端點。分析模組 `module_facts.py::_audit` 讀現有封包 ID、摘要、時點與樣本順序。
- 三個程式檔為 [evidence.py](../../../apps/api/src/modules/audit/evidence.py)、[population.py](../../../apps/api/src/modules/audit/population.py)、[service.py](../../../apps/api/src/modules/audit/service.py)。其餘三檔為[回歸案例](test_ux5_population_lock.py)、本文件與[資料及契約提案](../../../database/proposals/ux-v5/audit/population-lock-contract.md)。未修改 API、Event、migration、權限矩陣、CI 或外部專案。

## 逐項驗證

| 觸發條件與驗收 | 入口與修正 | 基準重現及修後結果 | 證據與限制 |
| --- | --- | --- | --- |
| 跨頁成功、失敗、拒絕 | `M14AuditEvidence._rows/page/capture` 固定核定時點和半開期間。範圍摘要與核定紀錄重算一致 | 舊清單呈現三種結果，取樣實際只呼叫一次 UUID 前驅查詢。現在跨三頁掃完 6 筆，授權 3 筆，兩種主體及三種結果均入清單 | A、B、D 的 `test_capture_checks_all_pages_and_binds_the_full_population`。跨租戶、錯類型或主體、AML、遮蔽及期間外事件不入選 |
| 來源中斷、重複記錄、重複或循環游標 | `_page` 驗 M14 契約，`_rows` 驗全頁 UUID 進度和續頁邊界 | 舊取樣 4 案沒偵測到後頁錯誤，清單 3 案未拒絕。新測試在最多三次讀取內拒絕。另測空頁續傳、漏頁、跨頁重複、時點變更、欄位遺失、雜湊異常 | A、B、D 的 `test_bad_continuation_*`、`test_visible_page_*`、`test_inconsistent_provider_*`。來源僅在讀取邊界替換 |
| 完整性與資料不足 | `verify_population` 核對來源獨立宣告、授權範圍、清單、結果與實際主體。缺宣告的既有原件不能升格 | 僅成功、缺主體、錯誤租戶、來源版本空、錯截止、估計筆數、缺失敗結果、抽樣數超出母體都不能鎖定。不能由呼叫端提供證明 | D 的 `test_matching_rows_*`、`test_inadequate_coverage_*`、`test_unattested_source_*`、`test_refuse_insufficient_*`。正式來源未提供宣告 |
| 非空樣本、可重現與鎖版本 | `_approve` 凍結服務設定，`_sample` 驗排名，`_seal` 再查全母體並執行 `lock_selection`。檢查通過才能更新狀態 | 舊版 1 筆即封包。新案例應抽 2 筆時只取 1 筆沒有封包動作，直接命令亦拒絕。分頁大小 2、1、200 與反向擷取得到相同排名 1、6。另組種子抽到 3。選樣版 3、鎖定版 5、封包與報告摘要可回查 | A、B、D 的 `test_nonempty_sample_*`、`test_reproducible_lock_*`、`test_second_draft_policy_*`。範例政策 TBD，不採用預設抽樣率 |
| 選後來源異動或撤回 | `capture` 以同一範圍再掃，`lock_selection` 驗原件、清單摘要與來源版本 | 舊版選中及未選中原件異動、證明失效、來源中斷共 4 案均仍封包。修後皆拒絕。另驗新宣告換版、補登、刪列、換附件不覆寫舊快照。已鎖樣後來源不可讀仍可讀回原件 | A、B、D 的 `test_seal_rechecks_*`、`test_declared_ledger_revision_*`、`test_reproducible_lock_*` |
| 交易、授權及重播 | 實際 `runtime.commands.execute` 及行程內 HTTP 路由。核對聚合全文、稽核、outbox 及回執數 | 來源或完整性失敗時四者增量皆 0。成功封包版本、成功稽核、outbox、回執各 +1。相同鍵重播不再查來源，增量 0。改內容 409、舊版 412、複查者執行 403，另拒絕未指派、停權、服務、跨租戶及責任人 | D 的 `test_only_assigned_*`、`test_http_projection_*`。權限拒絕可追加 denied 安全紀錄，來源調閱日誌獨立。事件不含原件或清單 |
| 完整 CI、獨審與原卡 | 同候選由無實作或作者衝突的指定 reviewer 獨審 | C、D、E 的三項失敗已於 P–Q 修復。完整 CI、獨審及合併狀態以 PR 和本卡同 SHA 紀錄為準 | 不自審、不呼叫 done。UX5-AUDIT 的完整 UC-20、三個畫面、公司政策、合併後驗收均未完成 |

## 命令與結果

從該工作樹根目錄執行，Python 3.12.3、pytest 9.2.0、Node 22.23.5。各組實跑均零略過，子集與重跑不重複計數。HTTP TestClient 有一則 httpx 棄用警告。下列工作提交均非交審候選，含本文件的最新推送 SHA 另存本卡狀態。

| 編號 | 版本與命令 | 通過／失敗／略過，退出碼 |
| --- | --- | --- |
| A | 產品同基準，只有新增測試的 `f3b571b695214cc4787b87d1e66b3cf9659cfbb6`。在修改產品前執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/audit/test_ux5_population_lock.py --tb=short` | 0／13／0，退出 1。一次游標序列不符、12 次未拒絕 |
| B | `b73ce5e6fb5fc438de0a828b9117d588d4847c70` 同 A，再於 `af2312fcc0e906b4df1c752ed7e559eda6da9bbe` 跑擴充案例 | 13／0／0、64／0／0，均退出 0 |
| C | `b73ce5e6fb5fc438de0a828b9117d588d4847c70` 執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/audit/ qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py --tb=short` | 21／3／0，退出 1 |
| D | `380879051b928313381fb67a46786dc1ebfca7a8` 執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/audit/ qa/test_ux_v4_audit.py --tb=short` | 72／1／0，退出 1。新增 64、既有模組 4 全過，QA 4 過 1 敗。新增組含實際應用組裝與指標、報告引用 |
| E | 同 D 版執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py --tb=short` | 0／2／0，退出 1 |
| F | 以基準的 evidence.py、service.py 回放 D、E 的三個失敗案例，完整命令如下 | 3／0／0，退出 0 |
| G | 同 D 版執行 `set -o pipefail; node --test tests/modules/audit/*.test.mjs \| tail -12` | 98／0／0，取消 0，退出 0 |
| H | `af2312fcc0e906b4df1c752ed7e559eda6da9bbe` 執行 `npm run build --prefix apps/admin`，以及 `python3 scripts/validate_contracts.py` | 各退出 0。Vite 主檔 823.75 kB 有體積警告。契約 240 操作、406 schema、64 事件、正例 447、負例 475 |

### F 原版回放

只在 Python 程序中載入兩個基準檔案，保留原工作樹與 QA 斷言。

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
import subprocess
import sys
import types
import pytest
import modules.audit

base = "c80cd53d85c7afd5c504877590446c9b415e410b"
for name in ("evidence", "service"):
    path = f"apps/api/src/modules/audit/{name}.py"
    filename = f"{base}:{path}"
    code = subprocess.check_output(["git", "show", filename])
    module = types.ModuleType(f"modules.audit.{name}")
    module.__file__ = filename
    module.__package__ = "modules.audit"
    sys.modules[module.__name__] = module
    setattr(modules.audit, name, module)
    exec(compile(code, filename, "exec"), module.__dict__)
raise SystemExit(pytest.main([
    "-q", "-rs", "-p", "no:cacheprovider", "--tb=short",
    "qa/test_ux_v4_audit.py::test_plan_sample_to_report_and_independent_recheck",
    "qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned",
    "qa/test_ux_v4_uat.py::test_three_contracts_and_scoped_drills",
]))
PY
```

## 第一次續作的定位與驗證

本輪由 Codex 依 §0.7 自測定位，沒有相鄰的獨審候選。接續已推送的 `2be62f846abdd288dd8c122c4267b6e0db45a338`。下列均為工作提交。以 `git fetch origin`、`git rev-parse origin/dev origin/codex/ux5-audit-dev-5 HEAD` 與 `gh pr list --state all --head codex/ux5-audit-dev-5 --json number,state,headRefOid,baseRefName,statusCheckRollup` 核對基準未變、分支同步、無 PR。再次核對前述四個 merge 均為祖先，未改母卡。

| 觸發情境 | 依據、影響及修改 | 舊版重現 → 修後驗證 |
| --- | --- | --- |
| M14 第二頁讀取失敗仍帶有效資料 | `finance_control/service.py::ServiceResponse.status` 與 OpenAPI `list_audit_events` 只有 200 可讀。原 `M14AuditEvidence._page` 僅查內容，403、503 都可繼續到鎖定。現先驗狀態，拒絕時不回清單、不取樣、不封包 | I 組六案從全敗轉為全過，核對 403 不重試、503 可重試，計畫全文、稽核、outbox、回執四項均零增量 |
| 已註冊命令未經 HTTP 欄位檢查 | `AuditService._create/_approve/_sample/_seal` 使用相同的 OpenAPI 契約。核對 `AuditPlanScope`、期間、去重、UUID、工時與理由，避免未列入契約的主體進入計畫。未改共用 schema | J 組九案原為八次接受無效資料、一次 UUID 例外。現在全部拒絕，零業務寫入。錯誤選樣與鎖樣輸入在讀來源前阻擋 |
| 三個舊 QA 正例與 Windows 離線測資 | `test_ux5_population_lock.py::synthetic_control_population` 只在測試執行期間替換該實例的來源及設定。保留 M14 原成功事件及分頁，在最後一頁加入合成失敗。讀頁前凍結兩筆宣告。使用 `synthetic-risk-1`、容量 1，依排名取對應來源。退出後恢復原裝配 | K 驗證合成封包可重讀，下一個未配置計畫仍拒絕鎖樣。L、M 為未修改 QA 的實跑。N 僅驗接法，三檔仍待 Supervisor 擴充範圍 |
| 離線準備入口 | `tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_refs` → `run_windows.build_fixture("manual")` → `manual_scenarios.py:84` → `qa/test_ux_v4_uat.py::seal_audit_sample(client)` | M 在同一處封包收到 409。N 保留該單參數介面，原離線測試通過。此入口攔截 `uvicorn.run`，全程行程內執行，未啟動服務或瀏覽器 |

### 續作命令與退出碼

I、J、K 的 pytest 前綴為 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/audit/test_ux5_population_lock.py`，後接表中參數。D、E、G、H 引用上表命令，D、E 的 `--tb=short` 置於路徑前。各組均零略過，篩選未入組的案例不計入實跑。重跑與子集不相加。

| 編號 | 版本與命令 | 結果 |
| --- | --- | --- |
| I | `f75f0a0c4c605d8118e02543485c6cc2f864d4c9` → `5dcffa7e945fdbc344daaaade81d40e6412a0765`，`-k failed_page_with_intact_body` | 0 過 6 敗，退出 1 → 6 過 0 敗，退出 0 |
| J | `433e55f58801c7651df34deeabec5fda5842afa6` → `de2e8ec87d52d8ec88de1c9a8e0306a673e0a05b`，`-k command_rejects` | 0 過 9 敗，退出 1 → 9 過 0 敗，退出 0 |
| K | `37eb3929cb66117b7b6bc2d4d7197be7fd24a117`，`-k composed_control` | 1 過 0 敗，退出 0 |
| L | J 修後版跑 D、E、G 與 `python3 scripts/validate_contracts.py` | D 87 過 1 敗，E 0 過 2 敗，均退出 1。G 98 過 0 敗 0 取消、契約 240 操作 406 schema 64 事件 447 正例 475 負例，均退出 0 |
| M | J 修後版跑 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_refs`。K 版跑 `npm run build --prefix apps/admin` 後重跑 D、E、G | 離線案例 0 過、1 準備錯誤，退出 1。建置退出 0，有 823.75 kB 主檔警告。D 88 過 1 敗，含新增 80 與原模組 4 全過、QA 4 過 1 敗。E 0 過 2 敗。D、E 退出 1。G 98 過 0 敗 0 取消，退出 0 |
| N | K 版使用下方行程內探針 | 4 過 0 敗，退出 0。首次缺少下方 PYTHONPATH 的 windows 目錄，找不到 `inspect_receipt`，收集退出 4，不計為產品驗證。補路徑後有 anyio 已載入的 pytest 提示與 TestClient 棄用警告 |

### N 合成測資接法試跑

僅在 Python 行程內為三個正例加入測資上下文，從原模組載入並保留原斷言。稽核第一頁以 `limit=1` 核對原成功事件，另查整份清單核對成功和失敗。使用選中的來源取樣並核對原件。未寫入任何 QA 或 Windows 原檔，正式回歸結果仍以 M 為準。此命令供定位用，擴充範圍後直接修改三個測試的裝配，無須在測試套件內動態改寫程式。

```bash
PYTHONPATH=.:apps/api/src:tests/e2e/ux4_uat/windows python3 - <<'PY'
import inspect
import textwrap
import pytest
from qa import test_ux_v4_audit as audit, test_ux_v4_analytics as analytics, test_ux_v4_uat as uat
from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

def compose(module, fn, plan):
    code = inspect.getsource(fn)
    start = code.index("    plan = ")
    head, body = code[:start], code[start:]
    if module is audit:
        body = body.replace('get(client, path + "/source-events"), 200', 'get(client, path + "/source-events", limit=1), 200')
        body = body.replace("    sample_request = ", """    rows = get(client, path + "/source-events").json()["items"]
    assert [row["outcome"] for row in rows] == ["success", "failed"]
    source = chosen
    sample_request = """)
    else:
        head += f"    draft = {plan}\n"
        body = "    source = chosen\n" + body.replace(plan, "draft")
    code = head + "    with synthetic_control_population(client, draft, source) as chosen:\n" + textwrap.indent(body, "    ")
    module.synthetic_control_population = synthetic_control_population
    exec(compile(code, "<synthetic-probe-" + fn.__name__ + ">", "exec"), vars(module))

compose(audit, audit.test_plan_sample_to_report_and_independent_recheck, "draft")
compose(analytics, analytics.test_audit_pack_must_be_sealed_and_assigned, "plan_body(client, source)")
compose(uat, uat.seal_audit_sample, "audit.plan_body(client, source)")
raise SystemExit(pytest.main([
    "-q", "-rs", "--tb=short", "-p", "no:cacheprovider", "--import-mode=importlib",
    "qa/test_ux_v4_audit.py::test_plan_sample_to_report_and_independent_recheck",
    "qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned",
    "qa/test_ux_v4_uat.py::test_three_contracts_and_scoped_drills",
    "tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_refs",
]))
PY
```

## 第一次續作交接時的待處理項

1. 三個正例皆使用 `qa/test_ux_v4_audit.py::source_event` 建立單筆成功事件。M14 既有分頁沒有獨立全狀態證明，HTTP 組裝沒有抽樣參數。原基準僅靠非空即可封包。現在 `qa/test_ux_v4_audit.py:153`、`qa/test_ux_v4_analytics.py:348`、`qa/test_ux_v4_uat.py:151` 都收到 409，原預期 200。三個 QA 檔不在授權六檔內，已請 Supervisor 核對寫入範圍。
2. 本輪透過狀態 CLI 查在辦卡，並以 `git worktree list --porcelain` 和各工作樹的 `git status --short -- qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py qa/test_ux_v4_uat.py` 核對，未見在辦卡覆蓋該三檔或未提交修改。依 §0.7 仍由 Supervisor 核定範圍。擴充後參照 N，只在三個正例呼叫端明確注入合成台帳與固定參數，保留原權限、複查、指標及報告斷言。維持 `seal_audit_sample(client)` 介面。重跑 D、E、G 與 M 離線案例後才準備候選，核對本機、遠端、PR head，交 Claude2 恢復認證後獨審。
3. 本輪沒有啟動伺服器、瀏覽器或 Compose，未驗正式 PG、正式 HTTP 來源接線、S20.1–S20.3、真實外部母體、完整 CI 或合併後 UAT。原卡保留補件與新快照歷史、補樣新版、法定留存、公司政策及 `operational_acceptance_sha`、`ux_v5_acceptance_report`。

## 三個封包正例與離線測資的正式回歸

Supervisor 擴充原卡寫入範圍後，Codex 接續 `a76cd994b6b2c2f2802c7e2e42e807751c676f70`。執行 `git fetch origin`、`git ls-remote --heads origin dev codex/ux5-audit-dev-5`，本機和遠端一致，基準仍為 `c80cd53d85c7afd5c504877590446c9b415e410b`，無既有 PR 或候選。前述四筆合併均為祖先，核對在辦卡與各工作樹後未見三檔平行修改。保留前六檔的實作，只有測試與本文件追加差異。O–S 為 owner 驗證，尚無獨審退修。

三個正例直接使用 `synthetic_control_population`。合成台帳在讀頁前凍結同一核定範圍的一筆成功、一筆失敗，來源版本為 `synthetic-controls-v1`。核定時凍結 `sha256-rank-v1`、種子 `synthetic-risk-1`、樣本數 1。各入口送出實際排名選中的 ID，經原有 HTTP 路由與已註冊命令取樣及封包。封包後即還原測試實例。未執行 N 的原始碼改寫探針，未更動正式來源門檻、共用契約、migration 或 Windows 工具。

| 觸發情境 | 修改與保留的檢查 | 修前 → 修後 |
| --- | --- | --- |
| [年度計畫、原件及複查](../../../qa/test_ux_v4_audit.py) `test_plan_sample_to_report_and_independent_recheck` | 首頁限 1 筆，確認原成功 ID 和游標。完整清單驗成功、失敗與頁尾。核對選中原件的欄位、結果和摘要，改善責任人看不到原成功及選中 ID。保留報告、複查及 11 次稽核與 outbox 對帳 | O 的第 153 行 409 `AUDIT_POPULATION_UNVERIFIED` → P 封包 200，後續結案及報告通過 |
| [指標讀權](../../../qa/test_ux_v4_analytics.py) `test_audit_pack_must_be_sealed_and_assigned` | 封包前仍為 pending，封包後複查者看到計畫、證據包及分母 1。歷史讀取、責任人、未指派與跨租戶斷言均保留 | O 的第 348 行 409 → Q 封包 200，讀權與時點斷言通過 |
| [UAT](../../../qa/test_ux_v4_uat.py) `seal_audit_sample(client)` | 保留單參數和計畫 ID 回傳。三契約測試及 `manual_scenarios.py` 共用相同準備流程 | O 的第 151 行 409、M 的離線準備錯誤 → Q 封包 200，三契約及離線 `test_refs` 皆通過 |
| 來源失敗、缺證明、換版、授權與重播 | `Plan.effects()` 比對聚合全文、outbox、稽核與回執數。驗證實際命令、失敗頁、舊版非空樣本、HTTP 重播及複查者權限 | P、R 通過。來源或完整性拒絕四項增量均為 0，授權拒絕只允許 denied 稽核。正常封包版本、outbox、成功稽核與回執各 +1，同鍵重播增量 0 |

### O–S 命令與結果

Python 3.12.3、pytest 9.2.0、Node 22.23.5。O 為本輪起點 `a76cd994b6b2c2f2802c7e2e42e807751c676f70`，P–S 程式版為 `409f5e40f065fc63835279a865723a6acc16dde5`。pytest 前綴為 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short`。各組略過 0，有 TestClient 的 httpx 棄用警告，子集不重複累計。

| 編號 | 命令或 pytest 前綴後的參數 | 實跑與退出碼 |
| --- | --- | --- |
| O | `qa/test_ux_v4_audit.py::test_plan_sample_to_report_and_independent_recheck qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py::test_three_contracts_and_scoped_drills` | 0 過 3 敗，退出 1。三案皆在 `POST /evidence-pack` 預期 200、收到 409 |
| P | D 的 `tests/modules/audit/ qa/test_ux_v4_audit.py`，事先執行 `npm run build --prefix apps/admin` 以涵蓋管理端靜態入口 | 89 過 0 敗，退出 0，含新 80、原模組 4、QA 5。建置於本輪稽核單案修後執行，退出 0，主檔 823.75 kB 體積警告 |
| Q | E 的 `qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py`，另跑 M 的 `tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_refs` | 分別 2 過 0 敗、1 過 0 敗，均退出 0。後者只在本機行程內建立離線資料，未啟動伺服器 |
| R | `tests/modules/audit/test_ux5_population_lock.py -k 'bad_continuation or failed_page_with_intact_body or nonempty_sample or seal_rechecks or matching_rows or inadequate_coverage or unattested_source or declared_ledger_revision or inconsistent_provider or command_rejects or only_assigned or reproducible_lock or http_projection'` | P 的子集 60 過 0 敗，退出 0。另 20 案未選入此子集，均已在 P 實跑 |
| S | G 的 Node 命令，另跑 `python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`、`git diff --check origin/dev...HEAD` | Node 98 過 0 敗 0 取消。各命令退出 0。契約 240 操作、406 schema、64 事件，SQL 語法 7 檔，文件 224 案，公開倉庫 1505 檔 |

### 獨審與未驗範圍

- 以本卡 `ai-status.sh show` 輸出呼叫 Supervisor release `be411aefd0caebd9e9190c992f819bed572ead8b` 的 `control_plane.domain.task_records.validate_task_eligibility` 和 `task_is_dispatch_eligible_for_agent`。本卡無角色限制清單，Codex 與 Claude2 的角色結果皆為 True。這兩項檢查未比對 Git 作者。
- `git log origin/dev..a76cd99 --format='%H %an %cn %b'` 顯示 13 筆作者及提交者均為 Claude2，正文為 `LLM-Agent: codex`、本卡 ID 及 `Reviewer: Claude2`。依指定 anchor 格式分段的尾註，`git interpret-trailers --parse` 只解析末段 Reviewer。原卡三次啟動及 owner 回報都指向 Codex。既有作者與指定 reviewer 重名，已請 Supervisor 於本卡改派，保留全部已推送歷史。新提交只在單次命令使用本倉庫既有 Codex 身分，未改共用 Git 設定。
- 最終提交、遠端、PR head、CI 的實際 checkout 與審查進度由同卡狀態和 PR 記錄。未取得無衝突獨審前不交給原作者或自行核准。正式 HTTP 來源與抽樣設定、外部母體、S20.1–S20.3、公司政策和合併後驗收仍交回 UX5-AUDIT。PG 持久化後續見 [DEV-17](ux5-audit-migration.md)。
