# UX5-KPI-DEV-4 財務來源的快照截止檢查

在台北期間 `[2026-12-01, 2027-01-01)` 查詢 `2026-12-12T10:20:00Z` 的快照。
保持合成帳務金額、歸屬與業務時間，只把三筆認列的來源時間延後 1 微秒。正式
`AnalyticsService.economics` 修前回傳 `complete`、認列 5800、貢獻 4999.99、明細 24 筆、無缺口。
修後回傳 `unavailable`、認列與貢獻均為 null，三筆不合格原件不進明細，保留其餘 21 筆與收現 10200。
回應同時揭示財務來源缺證與三鏈認列不足。補證或合法推進快照後可重新核對。

## 範圍與版本

接回 [UX5-KPI W01／W04](../../../project/ux-v5-workpackets/UX5-KPI.md)、
[UC-21-H 步驟 2、3 及 E02](../../../docs/ux-v5/text/UC_21.txt)、
[S21.4](../../../docs/ux-v5/text/S21_4.txt) 的財務資料時點、不可計算、來源下鑽與恢復。
本卡只修改 [分析服務](../../../apps/api/src/modules/analytics/service.py)、
[專項測試](test_ux5_ledger_source_cutoff.py) 及本文件。原卡、原候選、訂閱草稿和外部專案均未變動。

| 版本 | 用途 |
| --- | --- |
| `5bc6052808ab6ee6e9b8cd279c5efcc885616d31` | 分支與 PR 差異基準，含 UX5-KPI-DEV-3。後續抓取的 `origin/dev` 為 `53975891cbad6039d579afa69cd00793fef7dad7`，新增 #208 的歸屬改動，分析程式及回歸檔案無差異 |
| `fe5b9b7e23070e013964da9e56e85ea0cd884c4b` | 先提交最小失敗測試。正式服務與基準相同 |
| `a37ce13c4fb102f514e1d149d194782c38f2380a` | 來源檢查初版。原反例通過，UX4 部分服務鏈缺列時錯遮有效認列 |
| `137211bc4a943323d0156d5edcf08e30c2f72018` | 分開處理缺列、明確零元和已入期但缺證的列 |
| `0514d5d8763db0bed9cbca64871ea23c278a9f82` | 先驗來源識別，處理同 ID、不同匯入 ID 與衝突，補邊界測試 |
| `dc13fd37216187953255fa45d5e70de7cf1e68d0` | 完整受測程式與測試 head。後續只提交本文件，候選完整 SHA 記在 PR 本文及本卡 handoff，須與遠端 `codex/ux5-kpi-dev-4` 及 PR head 相符 |

## 呼叫路徑與判定

- `longhao_platform/http.py::create_app` 掛載 `modules/analytics/http.py::analytics_router`。
  GET `/api/v1/analytics/service-economics` 由 `current_principal` 取得登入身分，
  `AnalyticsService._context` 限啟用的人員及 `finance_operator`、`finance_checker`，依身分租戶讀取。
  `ModuleFacts._ledger` 提供模組財務列，`MockFacts.economy` 僅供合成對帳。
- `domain.py::Period.contains` 以 `LedgerRow.at` 選出入期且快照時已發生的列。
  `service.py::_period_ledger` 對入期版本檢查匯入鍵 `(kind, id)` 與來源鍵
  `(kind, module, resource, source.id)`。同一結算單可同時支持入帳淨額和手續費。
  `_ledger_source`、`_valid_ledger_revision` 要求可追溯的識別、版本和含時區的來源時間。
  `Evidence.at <= as_of` 即符合時間條件，來源可早於期間起日。衝突與缺證各自揭示。
- `economics` 依受影響的財務項目與服務鏈抑制金額，歸屬不明時抑制該項目全部分鏈。
  同一文件有矛盾時不選任一版本。其他有效文件仍由 `Evidence.view` 依角色輸出連結。
  沿用既有完整性規則，整份資料有缺口時總體及各鏈成本、貢獻均為 null，合法分攤原件保留。
- 沿用 [OpenAPI](../../../api/openapi.yaml) 的 `AnalyticsEconomics`、`AnalyticsLedgerEntry` 和
  `AnalyticsSource`。缺口由 `gaps` 說明，`entries` 只列可核對的原件。
  `AnalyticsWorkbench.tsx::ServiceEconomics` 已呈現各欄、`Gaps` 及財務明細，未改前端或新增補算。
  API、事件、權限、資料庫與 migration 均無異動，回退僅需還原本卡服務變更。

## 逐項證據

下表測試名稱取自專項檔，命令、版本與退出碼見下節。舊版對照使用隔離副本，未重設工作樹。

| 觸發或驗收項 | 修改位置與案例 | 原行為與受測版實際結果 | 驗證範圍或限制 |
| --- | --- | --- | --- |
| 認列來源晚 1 微秒 | `economics`、`test_recognition_evidence_one_microsecond_after_snapshot` | 上述 5800／4999.99 轉為 null，三鏈同樣拒算，來源缺口僅列一次 | 最小重現及專項，合成金額 |
| 缺證、欄位不完整、合法零元 | `_ledger_source`、`_valid_ledger_revision`、`test_missing_source_fields`、`test_absent_chain` | 舊版無來源或無時間會拋例外，空識別、版本或無時區可被採信，全無認列會填 0。修後缺證鏈為 null，保留另兩鏈 1800、3400。單純缺列時可核對已入帳 5200，整體不可算貢獻。明載 0 時可算出 4399.99 | 專項。初版缺列回歸由 UX4 M14 案例確認，格式異常 ID 的分組例外另由專項定位 |
| 其他款項、同鏈另有有效列、缺歸屬 | `_period_ledger`、`test_late_document_blocks`、`test_late_unassigned` | 舊版有完整合法列就能混入晚到來源。修後八種款項分別驗證，受影響總額與分鏈均為 null，其餘欄與合法明細逐筆比對。無歸屬的晚到列不讓任何鏈推定該欄金額 | 專項，含金額為 0 的晚到列 |
| 截止、跨時區、歷史憑證 | `Period.contains`、`test_cutoff_and_historical_source`、`test_business_time_excludes` | UTC 等時、+08:00 等時、早 1 微秒、11 月 15 日憑證均可用，明細核對 UTC。舊版改匯入 ID 重播會算成 6400，修後仍為 5800。業務列若期前或在快照後則不參與衝突 | 專項，固定時鐘 |
| 重播、版本與順序 | `_period_ledger`、`test_conflicting_replay`、`test_conflicting_assignment`、`test_one_settlement` | 舊版同 ID 衝突會漏報缺證，別名可重算。修後交換兩版本結果相等，衝突與缺證同列。改金額、版本與歸屬時兩鏈受阻，第三鏈保留。相同重送僅一筆，同結算單的兩個款項均保留 | 專項，無寫入或採用新版的命令 |
| 補證與推進快照 | `economics`、`test_http_cutoff_repair_snapshot_advance_authorization_and_read_only` | 舊 HTTP 在晚到列重播時仍完整。修後舊快照持續不可算，推進 1 微秒或原快照補證後均回到 24 筆明細、5 項分攤、認列 5800、成本 800.01、貢獻 4999.99。再次讀取結果相同 | 專項，FastAPI TestClient，僅替換合成財務輸入及時鐘 |
| 正式 HTTP 權限與唯讀 | 同一 HTTP 案例、`_context`、`Evidence.view` | 經辦與覆核 200，受限連結依角色可見。未登入 401，稽核、行銷及會員 403，偽造租戶 400，無時區及超前快照 422。異租戶沒有本租戶原件和缺證訊息，模組模式無合成回填。M14 狀態、audit、outbox 前後相同 | 正向回應以 `qa/test_ux_v4_analytics.py::read` 驗 OpenAPI。記憶體合成世界 |
| 既有分析、獨審及 CI | analytics、UX4 QA／UAT、jsdom 及 PR checks | 本機結果如下。須由 Codex2 核對同一候選，GitHub bus 收錄同版 CI 及後續合併結果 | 獨審、hosted CI、merge 與母卡外部驗收未在本機完成 |

## 重跑與實際結果

在工作樹根目錄使用 Python 3.12.3、pytest 9.2.0 及 Node v22.23.5。
下列第一段把受測版專項檔放到基準的暫存副本，預期退出 1。最小案例另在
`fe5b9b7e` 與 `dc13fd37` 各自的 `git archive` 副本執行，使用各版原有測試檔。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
test_file=tests/modules/analytics/test_ux5_ledger_source_cutoff.py
python3 - "$test_file" <<'PY'
from pathlib import Path
from shutil import copyfile
from subprocess import PIPE, Popen, run
from tempfile import TemporaryDirectory
import sys
test = sys.argv[1]
with TemporaryDirectory() as folder:
    with Popen(["git", "archive", "5bc6052808ab6ee6e9b8cd279c5efcc885616d31"], stdout=PIPE) as archive:
        run(["tar", "-x", "-C", folder], stdin=archive.stdout, check=True)
        assert archive.wait() == 0
    copyfile(test, Path(folder) / test)
    sys.exit(run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test,
                  "--tb=short", "-rfEs"], cwd=folder).returncode)
PY
```

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
test_file=tests/modules/analytics/test_ux5_ledger_source_cutoff.py
python3 -m pytest -q -p no:cacheprovider "$test_file" -k one_microsecond_after_snapshot --tb=short -rs
python3 -m pytest -q -p no:cacheprovider "$test_file" qa/test_ux_v4_analytics.py::test_uses_real_m14_batches_and_refund_evidence_without_guessing_costs --tb=short -rs
python3 -m pytest -q -p no:cacheprovider "$test_file" --tb=short -rs
python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/ qa/test_ux_v4_analytics.py qa/test_ux_v4_uat.py --tb=short -rs
node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
ANALYTICS_TODAY=2027-01-15 node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
python3 scripts/validate_contracts.py
git diff --check 5bc6052808ab6ee6e9b8cd279c5efcc885616d31...HEAD
```

| 版本及檢查 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| `fe5b9b7e` 最小重現 | 0 | 1 | 0 | 1 |
| `5bc60528` 套用 `dc13fd37` 的專項 | 2 | 29 | 0 | 1 |
| `a37ce13c` 原專項與 UX4 M14 窄測 | 1 | 1 | 0 | 1 |
| 修正缺列後的兩例專項與同一 M14 窄測，收於 `137211bc` | 3 | 0 | 0 | 0 |
| `137211bc` 加上來源欄位及重播測試，異常 ID 觸發分組錯誤 | 28 | 1 | 0 | 1 |
| `0514d5d8` 上述專項 | 29 | 0 | 0 | 0 |
| `dc13fd37` 最小重現，另 30 例未選 | 1 | 0 | 0 | 0 |
| `dc13fd37` 專項含正式 HTTP | 31 | 0 | 0 | 0 |
| `dc13fd37` 分析模組及 UX4 分析 QA、UAT，含專項 | 79 | 0 | 0 | 0 |
| `dc13fd37` 當月與跨月畫面回歸 | 各 75 | 0 | 0 | 各 0 |

契約驗證退出 0，涵蓋 240 個操作、407 個 schema、64 份事件契約、447 正例與 475 負例。
差異空白檢查退出 0。Python 回歸耗時 423.45 秒，有一則 Starlette TestClient 使用 httpx 的棄用警告。
畫面回歸使用 jsdom、既有 React 元件與模擬 HTTP，未啟動伺服器、實機瀏覽器或資料庫。
正式成本供應、政策核定、跨模組實機驗收及改善成效仍留在母卡，未代行任何外部操作。
