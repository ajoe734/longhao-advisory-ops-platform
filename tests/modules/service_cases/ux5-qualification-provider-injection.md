# UX5-SERVICE-DEV-18｜M13 註冊時保留宿主資格來源

接回 [UX5-SERVICE](../../../project/ux-v5-workpackets/UX5-SERVICE.md) W01／W02，涵蓋 UC-14-A-E02 的顧問資格及 UC-14-B 的專業轉交。S14.1 安排與 S14.2 同案服務共用資格查詢。這次只改 [plugin.py](../../../apps/api/src/modules/service_cases/plugin.py)、[注入測試](test_ux5_qualification_provider_injection.py) 和本文。

## 宿主接線與範圍

宿主可先用 `PlatformRuntime.bootstrap(config, discover_modules=False)`，設定 `runtime.service_qualifications` 為 [ServiceQualificationPort](../../../apps/api/src/modules/service_cases/fulfillment.py)，再呼叫 `runtime.discover_modules()`。直接呼叫 `plugin.register(runtime)` 也要先注入。屬性不存在或值為 `None` 才算未提供。註冊後不重新挑選來源。

[ServiceCaseService._qualified_handlers](../../../apps/api/src/modules/service_cases/service.py) 以布林值判斷來源是否存在，會漏查回傳假值的物件。這次的寫入範圍限於註冊入口，故由 `plugin._RegisteredCaseService` 繼承原服務，僅覆寫這個查詢方法。它以同一次時鐘讀值查詢及檢查有效期，拒用不符能力的列，並沿用年度回顧對連線錯誤的處理。指派、排程、履約、授權、稽核與交易仍走原服務。直接建構基底類別的呼叫端沒有改動。

## 重現與修復版本

- B 為開工時最新 `origin/dev` 的 `63402fca29af476ac43fec33a63c9aa09834abe0`，含 [DEV-17 #403](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/403) 的 `562dfe35b553d5d7b2696754a527e67bd256e4e9`。原生派工為 Codex owner、Claude reviewer。僅本工作樹有活動執行，前任本地分支與 B 同版，無待接回差異、已發布分支、PR、退修或候選。
- R 為 `477e11ed90cad5404ed038247b1e5a4124107af3`，把 Supervisor 的空名單診斷寫入正式測試，產品碼同 B。A 退出 1，1 failed，服務收到 `FakeServiceQualifications`。
- M 為 `666665959661a0412f44d117e419fe589a855dec`，保留宿主並限制合成建構。該版 A 退出 1，4 failed、7 passed。四組布林值為假的來源都已綁定，但查不到它的有效顧問。
- T 為 `48e2c625e3cab5d68949373b1eab043a9fe866f2`，產品碼同 M，含完整 13 例。把 T 的測試放入 B 的獨立匯出目錄，A 退出 1，11 failed、2 passed。直接在 T 跑 A 退出 1，6 failed、7 passed。兩次都無 setup error。
- F 為 `b69b8d80029e667e27d5629d9c22cfde0a954317`，只改 T 的註冊服務，完整 A 退出 0，13 passed。其後僅補本文。分支 `codex/ux5-service-dev-18` 的送審 head 以 PR 與 handoff 的完整 `CANDIDATE_SHA` 為準。可用下列 diff 驗證 F 與候選的產品碼及測試相同。

## 驗收對照

| 驗收情境 | 依據及測試入口 | 重現與修正版結果 | 未驗範圍 |
| --- | --- | --- | --- |
| 宿主來源、合成開關、同一物件 | A 的 `test_falsey_host_is_bound_and_queried` 包住實際 router 取回服務，並用 `get_service_case` 查詢 | B 在開啟時換成假件，關閉時丟失來源。T 查不到有資格的顧問。F 在 development、test 各開關一次，均只列宿主新增的顧問，假件建構 0 次。有 world 時 `world.bind` 與服務共用原物件。 | 合成身分，未接 PEOPLE。 |
| 無來源、環境防線 | A 的 `test_only_synthetic_mode_seeds_an_absent_directory`、`test_production_never_constructs_a_synthetic_directory` | B 在停用或 production 仍先建假件。F 僅 development/test 且 [world_for](../../../apps/api/src/longhao_platform/synthetic_world.py) 啟用時建一次，投資 1 人、獨立申訴 2 人。停用時保持 None。production 禁止開啟合成，停用後有無宿主均由其餘假 adapter 的既有防線拒絕，無路由或 world。 | 沒有啟用 production。 |
| 空名單、錯租戶、過期與錯能力 | A 的 `test_ineligible_host_directory_does_not_offer_synthetic_analysts` 及 `test_assignment_and_fulfillment_recheck_the_same_host_after_recovery` | B 允許空名單直接轉交合成顧問。T 把到期及錯能力兩列都列入選項。F 選項為空，空名單轉交、僅他租戶有資格、到期當刻指派都回 403 `case_assignee_not_eligible`。 | `QualifiedHandler` 無租戶欄位。核對每次呼叫帶正確租戶、能力、時間，供應端仍須依租戶隔離資料。 |
| 故障、恢復與撤權後重播 | 同一 A 案例走 `escalate_service_case`、`assign_service_case`、`record_service_fulfillment`、`_run_command` 及 [InMemoryRepository.atomic](../../../apps/api/src/modules/service_cases/repository.py) | T 的指派逾時拋出原始 TimeoutError。F 將逾時轉為可重試 503，保留來源的 DependencyUnavailableError。恢復後原鍵指派，讀回宿主憑證。失效列、撤權及成功後再撤權重播均回 403 `case_fulfillment_not_authorized`。恢復後原鍵履約 201，合法重播同一回條。 | 測試用目錄、合成 M02 契約及固定時鐘，未測真實網路或 PG。 |
| 年度回顧、履約資格、成本注入 | C 包括 [年度回顧](test_ux5_annual_review.py)、[CRM 年度流程](test_ux5_crm_annual_lifecycle.py)、[成本注入](test_ux5_cost_provider_injection.py) 和 [服務 QA](../../../qa/test_ux_v4_service.py) | 回歸數量及結果見下方。 | 行程內測試，沒有畫面變更。 |
| 同版獨審、CI 及接回 | Claude 查核候選，GitHub bus 記錄 [CI](../../../.github/workflows/ci.yml) 與合併 | 送審時待對應同一 head 的 reviewer、CI 與 merge 證據。 | 保留母卡 `operational_acceptance_sha`、`ux_v5_acceptance_report`、實際供應端、指定實機及完整 UC-14／E2E。 |

每次命令拒絕都由 `rejected` 檢查錯誤代碼和可重試性，從讀回的快照移除單筆對應的拒絕稽核，再比較整個儲存狀態。案件、指派、版本、SLA、履約、成本、工作、冪等回條及 outbox 均不變。成功履約及重播共新增 1 筆履約、1 張回條、1 個 `support.service_fulfilled` 事件，事件指向該筆履約。

## 可重跑檢查

Python 3.12.3、pytest 9.2.0。在對應版本的工作樹根目錄執行。A 的基準重跑使用暫存目錄，未覆寫工作樹或 Supervisor 的匯出目錄。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
check=(python3 -B -m pytest -q --tb=short -rs --runxfail -p no:cacheprovider)
testfile=tests/modules/service_cases/test_ux5_qualification_provider_injection.py
# A
"${check[@]}" "$testfile"

# B 的產品碼搭配完整測試，預期退出 1
python3 -B - "$testfile" "${check[@]}" <<'PY'
import pathlib, subprocess, sys, tempfile
base = '63402fca29af476ac43fec33a63c9aa09834abe0'
probe = '48e2c625e3cab5d68949373b1eab043a9fe866f2'
test = sys.argv[1]
with tempfile.TemporaryDirectory(prefix='ux5-service-dev18-base-') as root:
    archive = subprocess.check_output(['git', 'archive', base])
    subprocess.run(['tar', '-x', '-C', root], input=archive, check=True)
    pathlib.Path(root, test).write_bytes(subprocess.check_output(['git', 'show', f'{probe}:{test}']))
    sys.exit(subprocess.call([*sys.argv[2:], test], cwd=root))
PY

# C
"${check[@]}" tests/modules/service_cases tests/modules/crm/test_ux5_annual_obligation.py qa/test_ux_v4_service.py
# D
"${check[@]}" tests/e2e/ux5_uat/test_service.py::test_seed_and_authenticated_reads
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
```

F 的 C 退出 0，297 passed，耗時 308.63 秒，無失敗或略過。以相同參數加 `--collect-only` 核對 297 例。M13 共 285 例，含 A 的 13 例、年度回顧 14 例、CRM 年度流程 8 例及 DEV-17 成本注入 5 例。另有 CRM 年度義務 7 例及服務 QA 5 例，含具資格顧問履約、已發布研究與申訴獨立性。

D 的 S14.2 讀取測試退出 0，1 passed。用行程內 TestClient 讀取清單和兩件原案，核對 ETag、無權角色 403 和狀態不變。無實機或瀏覽器驗收。契約和文件檢查均退出 0，涵蓋 240 項操作、407 schemas、64 事件、447 正例、475 反例與 224 項驗收案例追蹤。pytest 有 Starlette TestClient 使用 httpx 的既有棄用警告。

```bash
base=63402fca29af476ac43fec33a63c9aa09834abe0
git merge-base --is-ancestor 562dfe35b553d5d7b2696754a527e67bd256e4e9 "$base"
git diff --exit-code "$base" 477e11ed -- apps/api/src
git diff --exit-code 66666595 48e2c625 -- apps/api/src
git diff --exit-code 48e2c625 b69b8d80 -- tests
git diff --exit-code b69b8d80 HEAD -- apps tests/modules/service_cases/*.py
git diff --exit-code "$base" HEAD -- api events database config/rbac-matrix.csv apps/api/src/longhao_platform
git diff --check "$base"...HEAD
```

版本與差異檢查退出 0。含本文的公開倉庫定向檢查退出 0，檢查 2,079 個路徑。無 HTTP、事件、RBAC、共用平台、資料表或 migration 變更，無資料回滾步驟。未啟動伺服器或 Compose，未變更 PEOPLE、外部專案、正式權限或母卡。

PR 需核對 `contracts-and-documentation`、`ux5-uat`、`database-runtime-and-isolation`。其中 `ux5-uat` 會另行比對實際 checkout 和 PR head。以 GitHub 的 run、checkout 與候選紀錄核對版本，合併 SHA 另記。
