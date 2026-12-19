# UX5-SERVICE-DEV-4 履約成本合成來源

接回 [UX5-SERVICE W05](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 UC-14、S14.3 成本確認。此卡只交付 M13 合成環境的內部讀取。原卡保留正式財會提供端、身分授權、畫面、營運與外部驗收。

## 版本與寫入範圍

- 分支 `codex/ux5-service-dev-4`，起點 `dev` 的 `9706a1e6ac300397512a05b7b155590e4ce4aa40`。開工時無本卡遠端分支、PR、既有候選或退修。核對活動任務、工作樹與開啟的 PR，未見其他活動寫入者。舊 PR #66 的 plugin 早於結案修正，無合成成本接線。UX4-SERVICE 已經 #74 交付。
- [DEV-2 #199](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/199) 與 [DEV-3 #204](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/204) 的合併提交均在本次基準。重查 `gh pr view 204 --json state,headRefOid,baseRefName,mergeCommit` 得到 `MERGED`、目標 `dev`，下方祖先與檔案比對均退出 0。沒有重套交易修正。
- 原生重現提交 `0cb4a0a8edf51c9e546bb1d01e1bbb167dd78d02`，初次注入 `b223bfdc978670501869f9cc91921c33b25f6f73`，版本檢查 `2af61eeb71ad2d776b93a64680b85449bbf0e8fe`。程式與[專項測試](test_ux5_cost_composition.py) 固定於 `0b2b9b3eaca2c768c78afb1d77c9d8c2add18157`，之後只加本文。完整候選 SHA 以 PR head 和 handoff 的 `CANDIDATE_SHA` 核對。

## 合成場景接法

[plugin.register](../../../apps/api/src/modules/service_cases/plugin.py) 在 `world_for(runtime)` 啟用時，將同一個 [SyntheticFinanceCosts](../../../apps/api/src/modules/service_cases/synthetic_costs.py) 傳給 `ServiceCaseService(finance_costs=...)` 並綁到 M13。合成場景可用以下呼叫。輸入 `facts` 是明確建立的 [FinanceCosts](../../../apps/api/src/modules/service_cases/ports.py)，`targets` 取自同租戶同案、依 ID 排序的 [FulfillmentRecord.cost_ref()](../../../apps/api/src/modules/service_cases/fulfillment.py)。測試檔的 `work` 和 `snapshot` 提供可執行範例。

```python
source = world.service("M13", "finance_costs")
source.register(facts)
service = world.service("M13", "service")
result = service.get_service_costs(reader, case_id).data
```

每組租戶與完整原件引用只保留當前合成回應。`lookup` 查無登錄即回 `None`。`set_offline(True)` 模擬逾時，`set_offline(False)` 恢復。費率、分攤、版本衝突與歷史重算沿用 [CostEvidence.query](../../../apps/api/src/modules/service_cases/costs.py)，證據和稽核沿用 [InMemoryRepository.atomic](../../../apps/api/src/modules/service_cases/repository.py)。合成來源沒有定價、核准、記帳或出款操作。

## 逐項驗證

完整場景從 `PlatformRuntime.bootstrap` 發現模組，以行程內 TestClient 和既有 `Seeder` 辦理合成會員契約與權益。從註冊取得 [ServiceCaseService](../../../apps/api/src/modules/service_cases/service.py)，執行建案、`record_service_fulfillment`、`get_service_costs`，沒有替換成本或履約 adapter。下表均對應同一專項測試與下節命令。

| 驗收或觸發 | 來源與案例 | 修前與本次結果 | 限制 |
| --- | --- | --- | --- |
| 原生註冊與已知成本 | `plugin.register`、`test_register_exposes…`、`test_unregistered_work…` | 基準兩個環境都讀到 `None`，實際履約後查詢拋 503。接線後 `is_fake=True`，未登錄回 unknown、無版本。登錄後 30 分鐘 × 2.25 加分攤 10.01，合計 77.51 TWD。重讀仍只有 1 份快照、3 筆讀取稽核。 | 價格與政策版限測試資料。 |
| 環境與授權 | `PlatformConfig`、`_context_resolver`、`test_disabled…`、`test_production…`、`test_source_requires…` | 限 development 和 test。關閉合成開關時，以包住實際 router 建構函式的 spy 確認服務未注入來源。production 啟用假件被配置拒絕，停用後原有 M13 拒絕仍生效，沒有掛載路由。 | production 測試只傳入未使用的 authenticator 替身。合成主管經原解析器沒有成本 scope，僅在測試 domain context 加入 `service_cost:read`。 |
| 缺費率、分攤不完整 | `FinanceCostPort.lookup`、`test_registered_gaps…` | 無費率時人工為空，分攤金額及完整性缺漏時份額為空。兩次皆 unknown、total 為空，保留兩版輸入。 | 未推定核定單價或分攤政策。 |
| 租戶與原件隔離 | `_key`、`test_tenant_and_entire…`、`test_non_integer_versions…` | 同引用外租戶、不同原件 ID、版、服務項、執行人、時間或多一筆原件均不命中。分攤原件版錯誤回 409，修正可查。初版 Python 會將 True、1.0 當版本 1，現登錄與查詢都拒絕，原件保留。 | 既有 [財會讀取提案](../../../database/proposals/ux-v5/service/cost-evidence-contract.md) 的五欄引用。 |
| 失聯、恢復與查詢副作用 | `test_outage_rechecks…`、`work`、`assert_reads` | 當前與歷史撤權均 403，跨租戶均 404。失聯當前回可重試 503，歷史仍可讀。恢復後讀新版 100.01，舊版仍為 77.51。共 4 次成功、5 次拒絕、2 份快照。每組場景均核對原 2 筆冪等、2 筆 outbox、1 筆履約、0 個 job 不變。M13 僅允許四組成本索引與查詢稽核變動，M12、M14 整份狀態不變，退款送出 0 次。 | 驗證合成狀態無新增應付、出款或其他業務命令，未驗正式總帳或銀行。 |
| 同候選回歸、獨審及 CI | 下節、PR 與 candidate lifecycle | 本地回歸結果如下。交 Antigravity2 獨審，同 SHA 的完整 hosted CI、合併結果由 GitHub bus 收錄。 | 本文未授予審查、CI、合併或原卡驗收結論。 |

## 舊版重現

直接探測基準時，服務及 world 的 `finance_costs` 皆為 `None`，非空斷言退出 1。初次測試 3 例失敗，首次注入後同 3 例通過。以下用最終測試檔在暫存目錄重跑兩組反例。依序為 3 失敗、10 未選及 2 失敗、11 未選，各 0 略過、pytest 退出 1。外層核對預期退出碼後退出 0。

```bash
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B - <<'PY'
import subprocess, sys, tempfile
from pathlib import Path
tests = "0b2b9b3eaca2c768c78afb1d77c9d8c2add18157"
file = "tests/modules/service_cases/test_ux5_cost_composition.py"
for rev, selected in [
    ("9706a1e6ac300397512a05b7b155590e4ce4aa40", "register_exposes or unregistered_work"),
    ("b223bfdc978670501869f9cc91921c33b25f6f73", "non_integer_versions"),
]:
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["tar", "-x", "-C", folder], input=subprocess.check_output(["git", "archive", rev]), check=True)
        Path(folder, file).write_bytes(subprocess.check_output(["git", "show", f"{tests}:{file}"]))
        status = subprocess.call([sys.executable, "-B", "-m", "pytest", "-q", "--tb=short", "-rs",
                                  "-p", "no:cacheprovider", file, "-k", selected], cwd=folder)
        print(rev, "pytest exit", status, flush=True)
        assert status == 1
PY
```

## 本機回歸

在 `0b2b9b3eaca2c768c78afb1d77c9d8c2add18157` 以 Python 3.12.3、pytest 9.2.0 和 Node v22.23.5 執行。下列各命令均退出 0，測試均 0 失敗、0 略過。TestClient 有 Starlette 對 httpx 的棄用警告。M13 總數已含四項專項。

| 測試 | 通過數 |
| --- | ---: |
| 新註冊與合成來源 | 13 |
| 既有成本 | 46 |
| 成本交易 | 13 |
| 結案證據 | 66 |
| M13 全模組 | 188 |
| UC-14 與 UI 註冊 QA | 14 |
| 結案畫面 jsdom，含歷史、重開、412 與失聯恢復 | 19 |

```bash
set -e
for suite in tests/modules/service_cases/test_ux5_{cost_composition,service_costs,cost_transactions,closure_evidence}.py tests/modules/service_cases; do
  printf '\n%s\n' "$suite"
  PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider "$suite"
  printf 'exit 0\n'
done
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_service.py qa/test_ui_registry.py
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
base=9706a1e6ac300397512a05b7b155590e4ce4aa40
git merge-base --is-ancestor df1652d397051ed001f7c3da324e701fa0c3fecc "$base"
git merge-base --is-ancestor a62f8988e126e653e978344244cdc4d07148708d "$base"
git diff --exit-code 422a47bbcef2917aa4a26f229d040e7e785d9f35 HEAD -- apps/api/src/modules/service_cases/{costs,service,repository}.py tests/modules/service_cases/test_ux5_cost_transactions.py
git diff --exit-code "$base" HEAD -- api events database/migrations config/rbac-matrix.csv apps/api/src/longhao_platform apps/api/src/modules/service_cases/{costs,service,repository,ports,fulfillment,http}.py
git diff --check "$base"...HEAD
```

契約檢查涵蓋 240 個操作、407 個 schema、64 個事件、447 個正例及 475 個反例，文件檢查追蹤 224 個驗收案例。公開倉庫定向檢查通過。既有 `ServiceFulfillment`、`support.service_fulfilled` 1.0.0、HTTP、RBAC 和 migration 無變動。未執行 PG、瀏覽器或外部財會測試。未新增成本畫面、正式路由或身分權限。
