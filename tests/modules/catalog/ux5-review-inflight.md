# UX5-CATALOG-DEV 型錄審查執行期間防重入

原卡 [UX5-CATALOG](../../../docs/ux-v5/coverage.md) 接回 UC-02-A／B／C 的 S02.1、S02.2 操作列。依據為 [UC_02](../../../docs/ux-v5/text/UC_02.txt)、[S02.1](../../../docs/ux-v5/text/S02_1.txt)、[S02.2](../../../docs/ux-v5/text/S02_2.txt) 與 [States §2.2](../../../docs/ux-v5/text/States.txt)。本卡只驗證同一個已掛載工作區、同一筆審查回呼尚未結束時的互斥。**失聯後安全重送、跨分頁或重新掛載後的去重、外部目錄同步及完整 UX5-CATALOG 均未驗收**。原卡與其候選保持原狀。

- 分支 `codex/ux5-catalog-dev`，基準 `origin/dev` 為 `e30995121f12a34a587e9f1f2928d035939f2f3d`。先前 10 例的程式與測試提交為 `33d9a02590e1eb20244966fd1f93f89b7f9932d9`，含證據的提交為 `97291ca8e35db511a7897a9eb90d1c6aa5b0ed22`。11 例驗證提交為 `f1b7c150d84a9d372f2a88709a62671533ff9da8`，含證據的提交為 `72453f5d01fc136098e139041fc98484932a2079`。本輪 12 例驗證提交為 `710d358491687d83848999e528b01ce2b97c61e0`。含此表的完整提交由 `git rev-parse HEAD` 與任務紀錄核對，獨審、CI 及合併另依實際候選記錄。
- [CatalogWorkbench.tsx](../../../apps/admin/src/features/catalog/CatalogWorkbench.tsx) 的 `reviewActions.submit` 取代按鈕直接呼叫。依 `tenant_id` 與記錄 `id` 同步鎖定，版本或順序改變不提前解鎖。React 依快照停用同筆全部按鈕並顯示「審查處理中」。只渲染 `allowed_actions`，卸載清空鎖。沿用現有樣式，未增色彩或版面。
- [PortfolioCatalogScreen.review](../../../apps/admin/src/screens/catalog.tsx) 回傳 Promise，等待提示、證據、[FetchCatalogApi.review](../../../apps/admin/src/features/catalog/api.ts) 與必要的 412 重讀。成功後 `reload()` 排程清單讀取，回呼本身不等待該 GET。錯誤由原畫面處理。元件支援 `void | Promise<void>`，回呼結束或取消不會自行改寫上架狀態。
- [App](../../../apps/admin/src/App.tsx) 依身分與位置掛載畫面。[M05](../../../apps/api/src/modules/catalog/service.py) 依受信任身分、租戶與記錄狀態產生可用動作。沿用 [review_portfolio_catalog](../../../api/openapi.yaml) 的五個 `ReviewAction`、`If-Match`、`Idempotency-Key` 及原因與證據欄位。無 API、角色、資料模型、migration 或 production 設定變更。未執行 PG、瀏覽器、外部整合或部署。

## 驗收對照

下表編號為 [Node 測試](ux5-review-inflight.test.mjs) 的執行順序。JSDOM 掛載正式元件與 `src/main.tsx`，App 僅替換 HTTP 邊界與輸入提示，保留原控制器、授權標頭、上傳及命令組裝。全部為合成資料。

| 觸發與驗收 | 程式依據 | 舊版重現與修正後結果 | 證據與限制 |
| --- | --- | --- | --- |
| 同筆連點 | submit 在呼叫 onReview 前寫入 ref | 基準延遲 Promise 下兩次 click 呼叫 2 次，App 延遲 POST 時也收到 2 筆 review。修後各 1 次 | 1、6、9，核對一次上傳、路徑、授權、版本、鍵及本文 |
| 同筆互斥 | 同一鎖涵蓋所有可用動作 | 在回呼返回前再點退修、緊接點暫停，只有核准進入回呼。畫面更新後三鍵全停用 | 2、9，沒有新增控制器 |
| 412 讀回期間另點退修 | `PortfolioCatalogScreen.review` 等待 `api.get`，`submit` 持有同筆鎖 | 基準收到第二筆 POST。修後只送一次，詳情讀回前同筆三鍵皆停用，出現 v3／v4 比較。按「重新載入並核對新版」只 GET，顯示已暫停且無可用動作 | 11，模擬 HTTP 412 與延遲 GET。v3 待法遵、v4 決定後的版序依 [M05 初版](../../../apps/api/src/modules/catalog/domain.py) 與 `PortfolioCatalogService.review` 的遞增規則 |
| 不同筆並行 | 鎖不依列序或版本 | 甲等待時乙可退修。乙完成重載且換列後，甲仍鎖定至原請求結束 | 2、7，不同 POST 有不同鍵 |
| 失敗、取消、重載 | 原畫面 ActionError、failedState 與 GET 結果 | 409、上傳 503、取消、讀取 503 後重試 403 均無假核准。成功也要讀回上架狀態才顯示 | 6、8–11，重載只 GET |
| 核准回應未到便手動重載，原列重新出現後點退修 | `useViewState` 重讀清單時移除按鈕，`CatalogWorkbench` 仍按同一租戶與記錄持鎖 | 基準收到 2 筆 POST 審查。修後重讀同一版且三動作仍獲授權，三鍵均停用，總共一次上傳、一次審查。模擬原 POST 斷線後顯示錯誤，仍顯示待法遵核准 | 12，檢查按鍵、提示和 HTTP 順序。此例沒有在斷線後重送，也無法判定伺服器是否已受理 |
| 舊版提示、撤權及卸載 | 提示限定失敗動作與版本，清理 ref | `3174da7e72fbcfb850b34171364957fd20447402` 仍顯示舊警示。修後例外解鎖，換版或撤權隱藏提示，卸載後遲到的拒絕不影響新工作區 | 3–5、7，未將提示當作重送許可 |
| 同候選建置、獨審及 CI | 下列命令及任務紀錄 | 前端與既有型錄回歸通過。模組目錄 pytest 無可收集案例 | 待 Supervisor 核對測試路徑，Claude 獨審與同 SHA CI 尚未通過 |

## 重跑與結果

2026-12-15，Node 22.23.5、npm 10.9.9、Python 3.12.3。用 `git archive` 將指定版本的 `apps/admin` 與上述測試 head 的 .mjs 解到同一個空白暫存目錄，依賴由 `createRequire` 從 admin 套件解析。舊版只連到已安裝的 admin 依賴，不移動工作樹。

- 以本輪測試執行 `node --test --test-reporter=spec --test-name-pattern='same-turn|App holds|412 detail|manual reload' tests/modules/catalog/ux5-review-inflight.test.mjs`。基準四例皆為 `2 !== 1`，exit 1。本輪修正版四例皆通過，exit 0。早期測試提交 `78c4a73acdec3b981b78957860b03984a1432551` 的 admin 與基準相同，亦重現前兩例。提示舊版用 `--test-name-pattern='rejected callbacks'` 重現，exit 1。
- 本輪在未安裝 admin 依賴的隔離工作樹執行下列四步均 exit 0。npm 提示 whatwg-encoding 已棄用，Vite 提醒主檔超過 500 kB。

```sh
npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --no-package-lock --prefer-offline --fetch-retries=1
node --test tests/modules/catalog/ux5-review-inflight.test.mjs  # 12/12
npm run build --prefix apps/admin
node --test --test-name-pattern=catalog apps/admin/tests/foundation.test.mjs  # 3/3
```

- 工作樹執行 `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` 通過 95/95，含上述三例。執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_catalog.py qa/test_ux_v5_foundation.py::test_catalog_stale_request_changes_is_still_permitted_after_product_review` 通過 7/7，Starlette 有一則相依套件棄用警告。兩者均 exit 0，無跳過。
- [CI 模組迴圈](../../../.github/workflows/ci.yml) 對每個目錄各跑一次 pytest。`python3 -m pytest -q -p no:cacheprovider tests/modules/catalog/` 得到 `no tests ran`，exit 5。此卡目前僅允許元件、.mjs、此表。已提請 Supervisor 核對增列 `tests/modules/catalog/test_ux5_review_inflight.py`，未修改工作流程或收集規則。

### M05 同版本互斥補充檢查

沿用 [既有合成身分及 TestClient](../../../qa/test_ux_v4_catalog.py)，在暫存目錄以 pytest 重跑下列案例，1 passed、exit 0，Starlette 有一則棄用警告。正式路由對 v3 核准回 200，三種舊版命令各回 412，原鍵原內容回放回 200，讀回 v4 僅有一次核准。伺服器版本檢查不能證明失聯時前端可安全產生新鍵。此例尚未納入 CI，待 Supervisor 核對範圍後移至上述測試路徑。

```python
"""M05 review commands from the same catalog version, using synthetic staff."""

from uuid import uuid4

from qa.test_ux_v4_catalog import catalog_snapshot, client, ingest, review


def test_only_one_decision_applies_to_the_reviewed_version(client):
    received = ingest(client, catalog_snapshot(str(uuid4()), source_version=1), uuid4().hex)
    assert received.status_code == 202
    record = received.json()["id"]
    assert review(client, record, 1, "product-operator", "product_verified", "product").status_code == 200
    assert review(client, record, 2, "research-supervisor", "research_verified", "research").status_code == 200
    path = f"/api/v1/catalog/portfolios/{record}"
    headers = {"Authorization": "Bearer synthetic-compliance-reviewer"}
    before = client.get(path, headers=headers)
    assert before.status_code == 200 and before.headers["ETag"] == '"3"'
    assert before.json()["listing_state"] == "pending_compliance"
    actions = {"compliance_approved", "request_changes", "pause"}
    assert set(before.json()["allowed_actions"]) == actions

    def decide(action, key):
        return review(client, record, before.json()["version"], "compliance-reviewer", action, key)

    approved = decide("compliance_approved", "approve")
    assert approved.status_code == 200 and approved.headers["Idempotency-Replayed"] == "false"
    for action in sorted(actions):
        stale = decide(action, "new-" + action)
        assert stale.status_code == 412 and stale.json()["code"] == "stale_version"
        assert stale.json()["current_version"] == 4

    replay = decide("compliance_approved", "approve")
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == approved.json()
    current = client.get(path, headers=headers)
    assert current.status_code == 200 and current.headers["ETag"] == '"4"'
    assert current.json()["listing_state"] == "approved"
    assert set(current.json()["allowed_actions"]) == {"request_changes", "pause"}
    assert [row["action"] for row in current.json()["reviews"]] == [
        "product_verified", "research_verified", "compliance_approved",
    ]
```

在 `72453f5d01fc136098e139041fc98484932a2079` 的完整 Git 暫存副本，以 pytest 9.2.0 執行相同模組命令。原目錄收集零例（exit 5），僅在暫存副本加入上述檔案後收集並通過 1 例（exit 0，無跳過）。最初裁切副本未包含 [M05 註冊](../../../apps/api/src/modules/pantheon_intake/plugin.py) 所需的 `workers/`，fixture 初始化失敗（exit 1），不計入產品驗證。以下命令在專案根目錄執行，使用完整副本，結束後自動清除。這只驗證本機收集與案例，尚無 hosted CI 結果。

```sh
python3 - <<'PY'
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

with TemporaryDirectory() as probe:
    archive = run(["git", "archive", "HEAD"], capture_output=True, check=True)
    run(["tar", "-xf", "-", "-C", probe], input=archive.stdout, check=True)
    env = dict(os.environ, PYTHONPATH=str(Path(probe, "apps/api/src")))
    suite = Path(probe, "tests/modules/catalog")
    command = ["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/modules/catalog/"]
    before = run(command, cwd=probe, env=env)
    assert before.returncode == 5, before.returncode
    evidence = (suite / "ux5-review-inflight.md").read_text()
    code = evidence.split("```python\n", 1)[1].split("```", 1)[0]
    (suite / "test_ux5_review_inflight.py").write_text(code)
    run(command, cwd=probe, env=env, check=True)
PY
```
