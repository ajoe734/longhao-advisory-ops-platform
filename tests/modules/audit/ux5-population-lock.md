# UX5-AUDIT-DEV-5 完整母體與可重現鎖樣

接回 [UX5-AUDIT W01、UC-20-A 步驟 3–4](../../../project/ux-v5-workpackets/UX5-AUDIT.md)。首次開發，本卡尚無候選或退修。核心及合成來源驗證已有結果，舊 QA 正例有三處待協調。母卡與前案候選均未變更。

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
| 完整 CI、獨審與原卡 | 同候選由 Claude2 獨審 | 未交審。C、D、E、F 顯示舊 QA 須更新合成來源，尚未具備完整 CI 綠燈 | 不自審、不呼叫 done。UX5-AUDIT 的完整 UC-20、三個畫面、公司政策、合併後驗收均未完成 |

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

## 待處理項

1. 三個正例皆使用 `qa/test_ux_v4_audit.py::source_event` 建立單筆成功事件。M14 既有分頁沒有獨立全狀態證明，HTTP 組裝沒有抽樣參數。原基準僅靠非空即可封包。現在 `qa/test_ux_v4_audit.py:153`、`qa/test_ux_v4_analytics.py:348`、`qa/test_ux_v4_uat.py:151` 都收到 409，原預期 200。三個 QA 檔不在授權六檔內，已請 Supervisor 核對寫入範圍。
2. 擴充範圍後，僅在正例測試組裝注入獨立台帳、確認失敗與成功都可見、固定方法參數及對應來源。參照 `test_http_projection_and_retries_with_explicit_synthetic_source`。保留既有權限、複查、指標及報告斷言，勿以放寬封包或改成預期失敗處理。重跑 D、E、G 後才準備候選，核對本機、遠端、PR head，交 Claude2 恢復認證後獨審。
3. 本輪沒有啟動伺服器、瀏覽器或 Compose，未驗正式 PG、正式 HTTP 來源接線、S20.1–S20.3、真實外部母體、完整 CI 或合併後 UAT。原卡保留補件與新快照歷史、補樣新版、法定留存、公司政策及 `operational_acceptance_sha`、`ux_v5_acceptance_report`。
