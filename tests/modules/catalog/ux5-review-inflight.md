# UX5-CATALOG-DEV 型錄審查執行期間防重入

原卡 [UX5-CATALOG](../../../docs/ux-v5/coverage.md) 接回 UC-02-A／B／C 的 S02.1、S02.2 操作列。依據為 [UC_02](../../../docs/ux-v5/text/UC_02.txt)、[S02.1](../../../docs/ux-v5/text/S02_1.txt)、[S02.2](../../../docs/ux-v5/text/S02_2.txt) 與 [States §2.2](../../../docs/ux-v5/text/States.txt)。本卡只驗證同一個已掛載工作區、同一筆審查回呼尚未結束時的互斥。**失聯後安全重送、跨分頁或重新掛載後的去重、外部目錄同步及完整 UX5-CATALOG 均未驗收**。原卡與其候選保持原狀。

- 分支 `codex/ux5-catalog-dev` 從 `e30995121f12a34a587e9f1f2928d035939f2f3d` 開始。原三檔提交 `78ae1cc2b8c78b9b3e3138257c93f1dee5c4b824` 與本輪 `origin/dev` 基準 `df9eb85f46c35799d7e7b60aa29a60c7dc42f403` 合併為 `5390e15c1f44a5fa463030c8c855751e38213171`。#134 交付與 #135 公司名單均不計入本卡差異。
- [新增 M05 測試](test_ux5_review_inflight.py) 的提交為 `4b5cd881abdf9631c4dd43ac875a972a619756a1`。本輪沿用原元件及 12 例 Node 測試，僅移入路由案例並更新本表。最終候選完整 SHA 與重驗結果見 UX5-CATALOG-DEV 的 handoff 及 PR head。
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
| 模組目錄沒有 Python 案例 | [CI 模組迴圈](../../../.github/workflows/ci.yml) 逐目錄呼叫 pytest | 原提交及同步後的 `5390e15` 均零例、exit 5。將本表的案例移入 [test_ux5_review_inflight.py](test_ux5_review_inflight.py) 後收集並通過 1 例、exit 0 | 保留原收集規則，未修改 CI |
| 同一版重複核准或改送退修、暫停 | [CatalogController](../../../apps/api/src/modules/catalog/http.py) 解析 If-Match，[PortfolioCatalogService.review](../../../apps/api/src/modules/catalog/service.py) 先查原鍵回執，再比對版本 | 待法遵 v3 允許三動作。核准 200、ETag v4。三種新鍵舊版命令各回 412 `stale_version`、目前 v4。原鍵原內容重播 200，`Idempotency-Replayed` 由 false 變 true，回傳相同內容 | 另 GET 確認 v4 僅可退修或暫停，原產品與研究紀錄仍在，唯一核准的紀錄和法遵身分相符。這是同版依序送件，未驗 PG 併發 |
| 同候選建置、獨審及 CI | 下列命令及候選紀錄 | 本機建置與回歸結果如下 | Claude 獨審、完整 hosted CI 和合併分開由候選流程記錄 |

## 本輪驗證

2026-12-15，Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0。先在無 admin 依賴的工作樹執行 `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --no-package-lock --prefer-offline --fetch-retries=1`，安裝 67 個套件，exit 0。npm 提示 whatwg-encoding 已棄用。

### 重現

用 `git archive <舊版> apps/admin` 和 `git archive 5390e15c1f44a5fa463030c8c855751e38213171 tests/modules/catalog/ux5-review-inflight.test.mjs` 解到同一空目錄，僅連結已安裝的 `apps/admin/node_modules`。在每份副本根目錄執行以下命令，未切換工作樹。

- 原始基準 `e309951` 和同步基準 `df9eb85` 各跑 `node --test --test-reporter=spec --test-name-pattern='same-turn|App holds|412 detail|manual reload' tests/modules/catalog/ux5-review-inflight.test.mjs`。各 4 例皆因 `2 !== 1` 失敗、跳過 0、exit 1。
- 提示舊版 `3174da7e72fbcfb850b34171364957fd20447402` 使用相同命令改為 `--test-name-pattern='rejected callbacks'`。撤銷原動作後仍顯示「無法確認」，失敗 1、跳過 0、exit 1。
- 先前 `72453f5d01fc136098e139041fc98484932a2079` 的暫存探測曾因副本缺少 `workers/` 導致 fixture 初始化錯誤。當時只在完整暫存副本加入案例後通過 1 例，任務分支仍未收錄該檔。原始探測與歷輪提交記錄保留在 `78ae1cc` 的本表歷史中。

### 修正後

在 `4b5cd881abdf9631c4dd43ac875a972a619756a1` 從工作樹根目錄執行。測試組全部零失敗、零跳過。foundation 的型錄 3 例已含在 95 例內。

| 命令 | 實測結果 | 退出碼 |
| --- | --- | --- |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/catalog/` | 1 通過，1 則 Starlette 棄用警告 | 0 |
| `node --test tests/modules/catalog/ux5-review-inflight.test.mjs` | 12 通過，含上述 5 例 | 0 |
| `npm run build --prefix apps/admin` | tsc 與 Vite 通過，207 個模組，主檔 750.27 kB 超過 500 kB 警告門檻 | 0 |
| `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` | 95 通過，含型錄理由重套、撤權與不沿用核對 | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_catalog.py qa/test_ux_v5_foundation.py::test_catalog_stale_request_changes_is_still_permitted_after_product_review` | 7 通過，1 則 Starlette 棄用警告 | 0 |
| `python3 scripts/validate_docs.py` | 14 模組、240 項 API、224 個驗收案例、182 列追蹤。僅核對文件 | 0 |
| `python3 scripts/check_public_repository.py` | 指定規則檢查 1,393 檔 | 0 |
| `git diff --check df9eb85f46c35799d7e7b60aa29a60c7dc42f403...HEAD`、`git show --format= --check HEAD` | 均無空白錯誤 | 各 0 |

### 驗證邊界與接回

- Python 使用 [既有 TestClient 與合成資料](../../../qa/test_ux_v4_catalog.py) 經簽名接收、產品及研究核對到法遵審查。[M05 註冊](../../../apps/api/src/modules/pantheon_intake/plugin.py) 從平台驗證的 principal 取得租戶、員工與角色。使用 [CatalogRepository](../../../apps/api/src/modules/catalog/repository.py) 記憶體替身，未接外部服務。原鍵回放驗證限於此 API，前端在失聯後仍需查明原筆結果。
- [UX5-CATALOG](../../../project/ux-v5-execution.md#ux5-catalog-模型目錄來源核對與上架審查) 接回 S02.1、S02.2 的審查操作列，保留完整 UC-02-A／B／C 差異表、失聯後安全恢復、對外目錄同步、Windows 1440×900 畫面與操作驗收，以及原卡 `operational_acceptance_sha`、`ux_v5_acceptance_report`。本次 JSDOM 未驗證瀏覽器排版。
