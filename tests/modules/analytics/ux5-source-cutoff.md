# UX5-KPI-DEV-3 經營分析拒算快照後來源並保留可追溯缺口

在 `/crm/funnel` 檢視對帳率或同來源升級率時，只要入期樣本缺少必要來源，或任一來源晚於快照，整個指標就顯示「不可計算」。摘要與下鑽都列出「樣本缺少截止前有效來源證據，待核對。」補證後仍按原名單計算，失敗樣本留在分母。

獨審、同版 CI 與合併後，接回 [UX5-KPI-W01](../../../project/ux-v5-workpackets/UX5-KPI.md)、
[UC-21-H 步驟 01–03 和 E01／E02](../../../docs/ux-v5/text/UC_21.txt) 與
[S21.4 資料可比、實績不完整及權限受限](../../../docs/ux-v5/text/S21_4.txt) 的來源判定與恢復部分。
改善措施與觀察期、完整成本與實績提供端、母卡驗收仍由原卡處理。

## 版本與交付範圍

- 核讀基準 `1655fc684ba181d263b225b89002ddeeb2c1ed8e` 至本輪 `git fetch origin` 後的
  `origin/dev` **`5a5aae3d32c4c87e1b01957b1d33c0cb9eb5a917`**，分析模組、分析測試與 UX4 分析 QA 無差異。
  開工時本卡僅有一個 Codex worker。核對原生 in_progress、review 與 integrating，其他活躍卡無重疊寫入範圍。兩個同卡分支均無既有遠端交付、PR 或候選。
- 來源 `antigravity2/ux5-kpi-dev-3` 在 `8cfff916caca9a332b9e5ccb2a53ab4546bb99fe` 上的
  `e29ffdf5fc5f8da26db7a57dc38c5b7ef163e1f7` 保留原提交及作者。指定樹 `codex/ux5-kpi-dev-3`
  先對齊 dev，再以 `0339fa40a0e2b313d018187b73ba94cbbe7a4796` 合入來源。
  以 `git merge-base --is-ancestor <sha> HEAD` 核對原提交、核讀基準、dev、前兩卡
  [#165](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/165) `32222c6cafe688ce9671512ecdc673d97cfb2193`
  及 [#196](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/196) `a4e343f0e6628f6b0badbd5a0cf5ba40dc4f41c0` 均退出 0。
- `fea990064e10c1422f5b281d29b207075b4bd341` 是本輪受測程式與測試提交，補同 ID 重送時的缺口、分組快照推進與唯讀驗證。後續只更新本文件。完整候選 SHA 以 PR head、遠端分支及本卡首次 handoff 三方核對，獨審與 CI 綁定該版。

## 正式路徑與修改位置

`longhao_platform/http.py::create_app` 裝配 `ModuleFacts` 及 `MockFacts`。
`modules/analytics/http.py::analytics_router` 由 `current_principal` 取得身分，GET
`/api/v1/analytics/metrics` 和 `/api/v1/analytics/metrics/{metric_id}/records` 分別呼叫
`AnalyticsService.view`、`records`。兩者沿用 `_context`、`domain.py::DEFINITIONS` 的角色與明細權限，
按登入租戶取資料。原本只在輸出明細時過濾晚到來源，計算時仍採信該樣本。

[service.py](../../../apps/api/src/modules/analytics/service.py) 的 `_read` 先用 `Period.contains`
選出入期樣本。對所有入期版本以 `_valid_sample_evidence` 檢查非空、有時區的來源與
`Evidence.at <= as_of`，不對歷史來源套用樣本期間下限。識別碼衝突、缺證和缺分層先分別檢查，
再與提供端的缺口合併去重。任何一項樣本問題都會阻止整批計算與下鑽，避免刪掉失敗名單。
`records` 只對已通過的樣本套用既有權限與分頁，移除第二次來源截斷。

沿用 OpenAPI 的 `AnalyticsOverview` 與 `AnalyticsRecordResult`。後者用 `gaps`、`records` 和 `total` 表達缺口，
沒有頂層 `state`。`AnalyticsWorkbench.tsx` 既有 `MetricRows`、`trusted` 和 `Gaps` 顯示狀態與原因。
無 UI 補算、共享契約、來源模組、事件或資料庫 migration 變動。

## 逐項驗證

[專項測試](test_ux5_source_cutoff.py) 以 `LocalMetricFacts` 注入單租戶合成資料，在測試中固定時鐘。
使用正式服務、FastAPI TestClient 和 `qa/test_ux_v4_analytics.py::read` 的 OpenAPI 驗證。
台北半開期間為 `[2026-12-01, 2027-01-01)`，快照為 `2026-12-12T10:20:00Z`。
下表的基準、專項、回歸及快照命令與退出碼見下節。

| 驗收或觸發情境 | 原始碼與專項測試名稱片段 | 基準重現與受測版結果 | 證據及限制 |
| --- | --- | --- | --- |
| 快照當下 1/1，唯一來源晚 1 微秒 | `view`、`records`、`test_minimal_counterexample` | 合入前兩入口均為 `complete`、值 `"1"`、無缺口，明細 `observed`、`sources=[]`。修後兩入口相等，摘要 `unavailable`，值、分子與分母為 null，觀測和待結果為 0。明細空頁，兩端缺口和版本一致 | 基準及專項，對帳率 `automatic_reconciliation_rate` |
| 空來源或一早一晚 | `_valid_sample_evidence`、`test_empty_or_partially` | 原均為 `complete`。空集合或同時有早 1 秒、晚 1 微秒兩筆證據，均拒算並揭示缺口 | 專項兩例，無未來來源外洩 |
| 同 ID 衝突掩蓋晚到來源 | `_read`、`test_conflicting_replay` | dev 和合入版均只報衝突。改查去重前所有入期版本，兩種到件順序均同時列衝突與來源缺口。補正為相同重送後僅一筆、1/1 | 本輪 owner 追加重現，窄測及專項 |
| 保留快照邊界、期前來源 | `Period.contains`、`test_boundary_exact` | UTC 與 +08:00 等時、11 月 15 日歷史來源均可下鑽。樣本本身晚 1 微秒則不入期，不影響合法樣本。四例前後均為 1/1 | 基準及專項，核對實際來源時間 |
| 成功 1/1 加缺證失敗 0/1 | `_read`、`test_mixed_valid_success` | 原有完整比率。修後不可計算，沒有只留成功者的 100%。同快照補證或推進 1 微秒均恢復 1/2，明細保留兩筆 | 專項，非分組 |
| 跨分組、缺分組及補證 | `_read`、`test_grouped_metric` | 原 `segmented`。S03 失敗樣本缺證時不公布任何組，S03、S04 舊分組請求皆為 404。缺分組與缺證並存時列兩項。補證或推進快照後 S03 為 1/2、S04 為 1/1，保留 11 月 20 日來源 | 專項，`same_source_upgrade_rate` |
| 角色、租戶與唯讀 | `_context`、`test_role_tenant_isolation` | 原行銷摘要仍見分組。修後行銷可見缺口、下鑽 403。交付人員的財會指標為 restricted 且無缺口、下鑽 403。會員 403，指定租戶 400，無時區的快照 422。異租戶無主租戶資料或缺口。合法讀取、拒算與拒絕後 M10、M14 狀態以及 audit、outbox 均零增量 | 專項及回歸，記憶體合成世界 |
| 快照與畫面回歸 | `ux5-snapshot-consistency.test.mjs`、`AnalyticsWorkbench` | 當月及跨月均通過，包括舊回應、版本不符、權限及資料不完整時的顯示 | 快照兩次，jsdom 與模擬 HTTP，未啟動產品伺服器 |
| 獨審、CI、合併接回 | `ai-status.sh show UX5-KPI-DEV-3` 及 PR checks | 指定 Antigravity 獨審。交接前兩個模型池都在冷卻，保留指定 reviewer，等待原生排程，不重送 | 由 GitHub bus 記錄同版結果及另列 merge SHA。未代行外部驗收、PG 或實機瀏覽器驗收 |

## 可重跑命令與實跑結果

Python 3.12.3、pytest 9.2.0、Node v22.23.5。以安裝倉庫相依的 Python 從工作樹根目錄執行。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
test_file=tests/modules/analytics/test_ux5_source_cutoff.py
# 隔離基準。將受測版測試放入 dev 的暫存副本，保留使用中的工作樹。
python3 - <<'PY'
from tempfile import TemporaryDirectory
from subprocess import run, Popen, PIPE
from shutil import copyfile
from pathlib import Path
import sys
old = "5a5aae3d32c4c87e1b01957b1d33c0cb9eb5a917"
test = "tests/modules/analytics/test_ux5_source_cutoff.py"
with TemporaryDirectory() as folder:
    with Popen(["git","archive",old],stdout=PIPE) as archive:
        run(["tar","-x","-C",folder],stdin=archive.stdout,check=True)
        assert archive.wait() == 0
    copyfile(test, Path(folder)/test)
    sys.exit(run([sys.executable,"-m","pytest","-q","-p","no:cacheprovider",test,"--tb=short","-rs"],cwd=folder).returncode)
PY

# 窄測、專項、分析與 UX4 回歸、當月及跨月快照
python3 -m pytest -q -p no:cacheprovider "$test_file" --tb=short -rs -k conflicting_replay
python3 -m pytest -q -p no:cacheprovider "$test_file" --tb=short -rs
python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/ qa/test_ux_v4_analytics.py --tb=short -rs
node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
ANALYTICS_TODAY=2027-01-15 node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
git diff --check 5a5aae3d32c4c87e1b01957b1d33c0cb9eb5a917...HEAD
```

| 執行版本與範圍 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| 原交付紀錄 `8cfff916` 套用原十例 | 4 | 6 | 0 | 1 |
| 原交付 `e29ffdf5` 的專項／含 UX4 回歸／兩次快照 | 10／46／75／75 | 0 | 0 | 各 0 |
| 本輪 `0339fa40` 原十例重跑 | 10 | 0 | 0 | 0 |
| 本輪 `0339fa40` 加同 ID 窄測，另 10 例未選 | 0 | 1 | 0 | 1 |
| 本輪隔離基準 `5a5aae3d` 套用新版專項 | 4 | 7 | 0 | 1 |
| `fea99006` 同 ID 窄測，另 10 例未選 | 1 | 0 | 0 | 0 |
| `fea99006` 專項 | 11 | 0 | 0 | 0 |
| `fea99006` 分析與 UX4 回歸（包含專項） | 47 | 0 | 0 | 0 |
| `fea99006` 當月／跨月快照 | 75／75 | 0 | 0 | 各 0 |

本輪專項 68.66 秒，含 UX4 回歸 143.74 秒，快照兩次各 32.07 秒與 27.01 秒。差異空白檢查退出 0。
原交付結果保留於 `e29ffdf5` 的同一文件。本輪 Python 套件出現兩則既有棄用警告（OpenTelemetry、Starlette TestClient 使用 httpx）。本機只覆蓋本庫唯讀流程和合成資料。正式來源及政策待母卡驗收。
