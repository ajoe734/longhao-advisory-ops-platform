# UX5-PRICING-DEV-12｜S13.2 從評估路由到唯讀面板

接回 [UX5-PRICING W02、UC-13-B 步驟 1、3、4](../../../project/ux-v5-workpackets/UX5-PRICING.md)。本機 **14 例、16 次實際 GET** 通過，含一次錯版前的成功讀取及一次人工重查。母卡、原候選及外部驗收維持原狀。

## 版本與範圍

- 分支 `codex/ux5-pricing-dev-12`，`git fetch origin` 後的 `origin/dev` 與起點同為 `74193271ac02e968a9fdd27d3146c83d98e98bd5`。首次交審，無前輪退修。核對遠端分支、PR、`git log --all -- tests/modules/pricing` 與 `git grep -nE 'createAssessmentHostRead|assessment_http_bridge|test_ux5_assessment_http' origin/dev -- tests`。最近的 #407 已合併，僅注入合成 HTTP 回應。#400 的路由測試與 #387 的面板測試也各自獨立。未見後續候選完成此串接。
- 實跑程式 head `8e658b1baae0c4853ac714e0ee871ccfcddb671b`，新增 [Python 橋接](assessment_http_bridge.py) 與 [Node 測試](ux5-assessment-runtime-roundtrip.test.mjs)。其後只補本紀錄。完整交審 head 另錄於 PR 與 `handoff.CANDIDATE_SHA`，在候選 checkout 用 `git rev-parse HEAD` 取得，並用 `git diff --exit-code 8e658b1baae0c4853ac714e0ee871ccfcddb671b HEAD -- tests/modules/pricing/assessment_http_bridge.py tests/modules/pricing/ux5-assessment-runtime-roundtrip.test.mjs` 核對兩檔。
- 沿用 [DEV-9 唯讀提案](../../../database/proposals/ux-v5/pricing/assessment-read-contract.md)，未變更產品、共用契約、migration、CI 或既有測試。此路由仍屬宿主注入，未新增 OpenAPI operation。

## 實際呼叫與觀察

[ValueAssessmentPanel.Request](../../../apps/admin/src/features/pricing/ValueAssessmentPanel.tsx) 在 jsdom 掛載，由 [createAssessmentHostRead](../../../apps/admin/src/features/pricing/assessmentHost.ts) 產生請求。`mount.run` 在 React 錯誤處理外核對唯一 GET、無本文、路徑、單一強 If-Match、credentials、快取、重新導向與 AbortSignal。Node 將收到的方法、路徑、標頭經標準輸入送往同一個 Python 子程序。情境名稱只選合成資料，沒有送入 HTTP。

`serve` 重用 [test_ux5_assessment_http](test_ux5_assessment_http.py) 的 `subscription_platform` TestClient、合成身分與 [FakeAuthority、FakeSource](test_ux5_assessment_authority.py)，依該檔的零寫入案例掛載正式路由。由 [create_assessment_router](../../../apps/api/src/modules/pricing/assessment_http.py) 驗身及產生回應，[AssessmentService.read](../../../apps/api/src/modules/pricing/assessment_service.py) 核權、取件並執行 `assess`。標準輸出傳回實際 status、逐項 headers 與 Base64 編碼的原始本文位元組。Node 解碼後直接交給 `Response`，適配讀取後交面板與 [assessmentView](../../../apps/admin/src/features/pricing/assessmentView.ts)。測試另解析相同位元組比對，無重組成功封包、預填結果或改寫標頭。

| 驗收與案例 | 測試位置與實測結果 | 邊界 |
|---|---|---|
| 真實路由與面板消費同次回應 | `run`、`authorized`、`problem` 對照每次回應、適配回傳值及 DOM。全程 no-store，成功 ETag 等於 If-Match，錯誤無 ETag 且 Problem 的 correlation_id 與標頭相同 | 合成登入與上游資料，行程內傳輸 |
| 授權及精度 | `normal`、`precision` 皆在兩次授權查核間取一次來源。顯示來源版本、UTC 時點、未核定政策及 670.0 → 450.0 TWD，差額 -220.0。另驗證負 10⁻¹²⁶ 末位與下降提示 | 僅內部試算，無報價操作 |
| 來源未知與缺項 | `absent` 回 200 與版本標頭，本文只有 unknown 標記，畫面無數字。`incomplete` 顯示模型來源、實績未知，固定費、接洽成本、提案貢獻與差額均為未知，保留原案貢獻，沒有補零 | E02、E03 的唯讀部分 |
| 身分、用途及失權 | `signed-out` 401、`operator` 403、跨租戶及另一承辦 404 均未取來源。取件中撤權及 `other`／`unknown` 用途均回 404。面板統一拒絕且不可重試。另以不同工作階段接到實際 200，面板拒絕顯示 | E01。未使用真實 IdP |
| 錯版與恢復 | 成功後改請求 `read-6`，清空舊資料，412 且未取來源。`outage` 取件拋錯回可重試 503，無來源細節。點「重新載入」才以原版本重新核權、取件，第二筆 correlation ID 不同，回 200 | 沒有啟動網路服務 |
| 零業務寫入 | `serve.records` 在合成有效契約、付款及 SQLite 草稿建立後取基準。每次 GET 後驗證 `runtime.commands.execute` 與報價 `execute` 均未呼叫，報價五表、M01/M02/M10/M12/M14 快照、訂閱、事件、失敗紀錄、稽核與 outbox 全相等 | 造景在量測前完成。未證明正式資料庫行為 |
| 缺相依與契約漂移 | 下方反例皆退出 1，未略過算通過。測試程序等待子程序關閉並核對退出碼 | 無新依賴 |
| 同候選獨審與 CI | 交 Claude 核對 PR head。既有 [ci.yml](../../../.github/workflows/ci.yml) 的 `ux5-uat` 以 `tests/modules/*/ux5-*.test.mjs` 收錄本檔，另有模組 pytest | 交接時獨審、必要 CI 及合併待 lifecycle 記錄 |

## 可重跑檢查

在上述程式 head 的工作樹根目錄使用 Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1、Node 22.23.5、Vite 8.3.8、React 19.3.1、jsdom 26.1.0。以下命令各退出 0。

~~~sh
node --test --test-reporter=spec tests/modules/pricing/ux5-assessment-runtime-roundtrip.test.mjs
node --test --test-concurrency=2 --test-reporter=spec tests/modules/pricing/*.test.mjs
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing
python3 -B scripts/validate_contracts.py
git diff --check 74193271ac02e968a9fdd27d3146c83d98e98bd5...HEAD
~~~

- 新檔 14 過、0 敗、0 略。pricing Node 合跑 85 過、0 敗、0 略，已含新檔。
- pricing pytest 263 過、0 敗、32 略。略過全為 `test_ux5_quote_persistence.py` 的 hosted PostgreSQL 16+ 雙連線案例。單行程 SQL 案例有執行。Starlette 提示 httpx TestClient 棄用警告。
- 契約檢查 14 模組、240 operations、407 schemas、64 events，僅驗既有契約。

### 反例與修正

首輪測試錨點 `d91aef3b086654cd9d15a1e2e7ce3e95e1cf38e2` 缺 Python 時雖報 ENOENT，`spawn` 的 120 秒計時器仍留住行程。`ea10ebff8828ac4498c93438b1c1eb9c5aade56e` 改用 `unref` 計時器並於 close 清除。程式 head 重跑下列三項，各自退出 1，依序為立即報 ENOENT、本機找不到 pytest、攔截 jsdom 載入。這些是預期失敗的獨立探針，未計入通過數。

~~~sh
PATH=/nonexistent "$(command -v node)" --test --test-reporter=spec tests/modules/pricing/ux5-assessment-runtime-roundtrip.test.mjs
PYTHONNOUSERSITE=1 node --test --test-reporter=spec tests/modules/pricing/ux5-assessment-runtime-roundtrip.test.mjs
node --input-type=module -e '
import {registerHooks} from "node:module";
registerHooks({resolve(id, context, next) {
  if (id === "jsdom") throw Error("missing jsdom (probe)");
  return next(id, context);
}});
await import("./tests/modules/pricing/ux5-assessment-runtime-roundtrip.test.mjs");
'
~~~

以下兩個探針僅在記憶體改變單一行為。於 `tests/modules/pricing` 分別執行，讀取各管線的 Node 退出碼。後端把 `source_version` 改名時，6 例失敗、8 過、0 略，無法取得 `source-6`。前端移除身分範圍比對時，僅跨工作階段案例報 `expected the denied panel`，1 敗、13 過、0 略。兩次 Node 均退出 1。原始版本同檔 14 過，未發現需回母卡處理的產品缺陷。

~~~sh
python3 -B - <<'PY' | node --input-type=module
import json
from pathlib import Path
driver = """
import inspect, runpy, sys
sys.path.insert(0, 'tests/modules/pricing')
from modules.pricing import assessment_http as api
source = inspect.getsource(api._response)
assert '"source_version":' in source
exec(source.replace('"source_version":', '"sourceVersion":'), vars(api))
runpy.run_path('tests/modules/pricing/assessment_http_bridge.py', run_name='__main__')
"""
test = Path("ux5-assessment-runtime-roundtrip.test.mjs").read_text()
print(test.replace('"tests/modules/pricing/assessment_http_bridge.py"', '"-c", ' + json.dumps(driver)))
PY
sed '/^  root: fileURLToPath(admin), configFile: false,/a\  plugins: [{ name: "probe", transform(code, id) { if (id.endsWith("/ValueAssessmentPanel.tsx")) return code.replace("response.identityScope !== identityScope", "false"); } }],' ux5-assessment-runtime-roundtrip.test.mjs | node --input-type=module
~~~

## 母卡仍須驗收

- 正式宿主組裝、登入與授權來源、可信快照及政策核定尚未驗證。
- UC-04 報價同意接申辦、契約成立與實際款項流程尚未驗證。
- Windows 實機、瀏覽器與 1440×900 畫面尚未驗證。本機未啟動開發伺服器、瀏覽器或 Docker Compose。
