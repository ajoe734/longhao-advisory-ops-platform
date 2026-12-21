# UX5-SERVICE-DEV-17 宿主成本來源注入與合成來源隔離

接回 [UX5-SERVICE W05](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 UC-14、S14.3「查看成本明細」。沿用 [DEV-4 合成成本](ux5-cost-composition.md) 與 [DEV-16 年度履約](ux5-crm-annual-lifecycle.md) 的註冊和履約流程。這次只處理 M13 選用哪一個 `FinanceCostPort`。

## 版本與範圍

- 分支 `codex/ux5-service-dev-17`。接手後 `git fetch origin`，HEAD 與 origin/dev 同為 `44e2f7212a1e37fa69c30656f146ee640ffcc0c9`。已含查證基準 `83027a6b4826dbed5de4aa86513474b6c4ad4454` 與 [DEV-16 #376](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/376) 合併 `8f947f83c8fa53eac4fe4d2050394206a043aac1`。兩個基準間 M13 程式與測試無差異。
- 接手時無已發布的 DEV-17 分支、PR、候選或退修。前任 Claude2 本地提交 `6e80a2d7803bc340d377f34f5659a6995b192402` 保留在原分支。沿用其來源選擇，補強 world 綁定。原測試直接替換服務欄位，未驗註冊後的查無和失聯。以下數字均由 Codex 重新執行。
- 重現版 R 為 `9d2d9945f180c05eb5acb03edccbacc8e61bbe4c`，只改兩支測試。修正版 F 為 `531a95569aef2c219cea56a1d39afe8a3b019bb8`，只改 [plugin.py](../../../apps/api/src/modules/service_cases/plugin.py)。其後只補本文。送審 head 見 PR 本文與 handoff 的 `CANDIDATE_SHA`，下方 diff 命令可核對程式與測試完全一致。

## 驗收對照

宿主須在 `plugin.register(runtime)` 前設定 `runtime.finance_costs`。用 [PlatformRuntime](../../../apps/api/src/longhao_platform/app.py) 時可先 `bootstrap(..., discover_modules=False)`，注入後呼叫 `runtime.discover_modules()`。註冊沿用 `annual_review_source` 慣例。只有 `None` 代表缺省。未增加查詢、備援或執行期切換機制。

| 驗收與觸發 | 正式依據及案例 | R → F 結果與證據 | 邊界 |
| --- | --- | --- | --- |
| 明確來源在合成開關開、關時都要保留 | [注入專測](test_ux5_cost_provider_injection.py) 的 `test_register_preserves_host_port`，包住實際 router 建構函式取回 `ServiceCaseService` | A 的四例在 R 開啟時收到合成物件、關閉時收到 None。F 在 development、test 各兩例都收到宿主原物件，即使布林值為假也不替換。合成建構 0 次。開啟時 `world.bind` 綁到該服務與同一來源，關閉時無 world。 | 使用合成 Finance 替身。 |
| 未提供來源及環境限制 | [組裝測試](test_ux5_cost_composition.py) 的 `test_register_exposes…`、`test_disabled…`、`test_production…`、`test_source_requires…` | B 在 R 通過 8 例，F 的 C 全部通過。僅 development/test 有 world 時建構一次，缺省且停用維持 None。production 拒絕合成設定，停用後無論有無指定來源，既有假 adapters 仍阻止註冊，無 world 或路由。 | `is_fake=False` 僅用於拒絕測試，不能證明真實財會已接通。 |
| 查無、失聯及恢復 | A 的 `test_missing_and_offline_host_recover_without_switching_sources` 經模組探索、`recorded_work` 建案記工、[get_service_costs](../../../apps/api/src/modules/service_cases/service.py)、[CostEvidence.query](../../../apps/api/src/modules/service_cases/costs.py) | R 首筆已有報價卻讀到 unknown。F 先讀 77.51，再查無回 unknown 且金額、revision 為空。逾時回可重試 503，指定歷史版仍讀 77.51。恢復後讀到第 2 版 100.01。四次當前查詢均只呼叫同一來源一次，租戶與原件引用相同，合成建構 0 次。 | 只模擬宿主 [FinanceCostPort.lookup](../../../apps/api/src/modules/service_cases/ports.py) 的回應，未替換服務上的來源。 |
| 成本授權、未知結果與副作用 | A、C 及 [HTTP 分派](test_ux5_cost_http.py) 的當前與歷史查詢 | F 撤銷 scope 時拒絕且來源 0 呼叫。A 的履約案例共 4 次成功、2 次拒絕、2 份快照。M13 保留原 1 筆履約、2 筆冪等與 2 筆 outbox。M12/M14 快照不變、退款送出 0 次。C 保留 401/403/404、版本衝突、未知及復原。 | 測試只在合成主管的領域 context 加入 `service_cost:read`，公開 HTTP 與可信身分映射未開通。 |
| 獨審與同版 CI | Antigravity、PR、candidate lifecycle | 待同一候選的獨立結論、必要 CI 與合併記錄。 | 本機回歸不抵外部驗收。 |

## 可重跑檢查

使用 Python 3.12.3、pytest 9.2.0、Node v22.23.5，在各提交的工作樹根目錄執行。A 在 R 退出 1，5 failed，無 setup error。B 在 R 退出 0，8 passed、6 deselected。F 的 A、C、D 全部退出 0，測試沒有失敗或略過。部分 pytest 執行有既有的 Starlette TestClient 使用 httpx 棄用警告。

| F 的檢查 | 通過數 |
| --- | ---: |
| A 注入專測 | 5 |
| C 組裝、成本 HTTP、成本計算、交易，依序各跑一檔 | 14、4、46、13 |
| C M13 全模組，已含上述各檔 | 272 |
| C 服務 QA | 5 |
| D 成本 client、工作頁及渲染驗證 | 32 |

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
check=(python3 -B -m pytest -q --tb=short -rs --runxfail -p no:cacheprovider)
# A 在 R 和 F 分別執行
"${check[@]}" tests/modules/service_cases/test_ux5_cost_provider_injection.py
# B 在 R 執行
"${check[@]}" tests/modules/service_cases/test_ux5_cost_composition.py -k 'register_exposes or disabled_synthetic or production_rejects or source_requires'
# C、D 在 F 執行
set -e
for suite in tests/modules/service_cases/test_ux5_{cost_composition,cost_http,service_costs,cost_transactions}.py tests/modules/service_cases qa/test_ux_v4_service.py; do
  "${check[@]}" "$suite"
done
node --test --test-reporter=spec tests/modules/service_cases/ux5-cost-{http,workbench,render-validation}.test.mjs
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
```

F 的三項腳本均退出 0。契約涵蓋 14 模組、240 操作、407 schemas、64 事件、447 正例及 475 反例。文件檢查追蹤 224 驗收案例、182 列。公開倉庫定向檢查涵蓋 2040 檔。下列版本檢查均退出 0。

```bash
base=44e2f7212a1e37fa69c30656f146ee640ffcc0c9
git merge-base --is-ancestor 83027a6b4826dbed5de4aa86513474b6c4ad4454 "$base"
git merge-base --is-ancestor 8f947f83c8fa53eac4fe4d2050394206a043aac1 "$base"
git diff --exit-code 83027a6b "$base" -- apps/api/src/modules/service_cases tests/modules/service_cases
git diff --exit-code "$base" 9d2d9945 -- apps/api/src
git diff --exit-code 9d2d9945 531a9556 -- tests
git diff --exit-code 531a9556 HEAD -- apps tests/modules/service_cases/*.py
git diff --exit-code "$base" HEAD -- api events database config/rbac-matrix.csv apps/api/src/longhao_platform apps/api/src/modules/finance_control
git diff --check "$base"...HEAD
```

沒有 API、事件、RBAC、M14、資料表或 migration 變更，無資料回滾步驟。行程內 TestClient 使用合成身分及契約，jsdom 使用模擬 HTTP，涵蓋未知、拒絕、失聯及重查。未啟動伺服器、瀏覽器或 Compose。實際財會來源、正式授權、PG、指定實機、FOUNDATION 及母卡 UX5-SERVICE 完整驗收仍保留。
