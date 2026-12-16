# UX5-CATALOG-DEV-2 同來源版本比較

本卡接回 [UX5-CATALOG](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 的 UC-02-B、S02.1 來源核對及 S02.2 版本差異（W01／W03 的比較部分）。原卡、既有候選與外部驗收維持原狀。首次交審，指定 Claude2 獨立核對。

## 版次與範圍

- 分支 `codex/ux5-catalog-dev-2` 從 `origin/dev` 的 `be411aefd0caebd9e9190c992f819bed572ead8b` 建立（下稱 B）。`git merge-base --is-ancestor c4bad8932faa6cf531d0c5a56049847be085f443 origin/dev` 退出 0。
- 已讀 `git show c4bad89` 的工作台改動及三份新增檔。以 `git diff --exit-code c4bad89 be411aefd0caebd9e9190c992f819bed572ead8b -- apps/admin/src/features/catalog/CatalogWorkbench.tsx tests/modules/catalog` 核對四檔相同（退出 0）。保留 [行內互斥、拒絕與重查測試](ux5-review-inflight.test.mjs)、[API 競爭測試](test_ux5_review_inflight.py) 及[原驗證紀錄](ux5-review-inflight.md)。工作台的 `reviewActions`、租戶與紀錄 ID 鎖、`onReview` 和 `allowed_actions` 判斷均未改動。
- 掛載反例 `5ed28d21b7ade9d37f566ba724f6143308a04447` → 首次接入 `72d031155eb4c73c6665c3bf610c1cfcd9b375a4` → 擴充案例 `cefa83145313aa2fe4550b3574747effa1d3e294`（下稱 P）→ 實作與測試 head `8bc91f20ed655698cb6d82f7756f343ed5533556`（下稱 H）。收尾只新增本紀錄。候選完整 SHA 見 PR 的 head 與本卡 handoff，須以同一 SHA 核對 CI 與獨審。
- 異動僅 [CatalogWorkbench.tsx](../../../apps/admin/src/features/catalog/CatalogWorkbench.tsx)、[SourceRevisionComparison.tsx](../../../apps/admin/src/features/catalog/SourceRevisionComparison.tsx)、[掛載測試](ux5-source-revision-comparison.test.mjs) 與本檔。未動共用 screen、registry、API、產生器、事件、資料庫或外部專案。無 migration、回填或新增正式環境設定，回退限前端變更。

## 操作與契約

1. 由既有 `#/catalog` 進入。[PortfolioCatalogScreen](../../../apps/admin/src/screens/catalog.tsx) 以 [FetchCatalogApi.list](../../../apps/admin/src/features/catalog/api.ts) 和登入身分讀取 `GET /api/v1/catalog/portfolios`。只使用本次授權回傳的 `PortfolioCatalogPage.items`。沒有另查會員、跨頁推估歷史或呼叫外部服務。[M05 list_staff／history](../../../apps/api/src/modules/catalog/service.py) 依租戶與角色授權，現行清單回傳該租戶快照，`next_cursor` 為空。日後若分頁，只能比較當次載入範圍。
2. 選「基準快照」可單看來源引用、摘要、風險、績效與對客說明。選較新的「比較快照」並按「比較版本」，同一表格並排顯示兩筆，文字標出變更。原本逐列展開的版本與說明改由此處統一呈現。列表仍並列快照和目前上架版，供辨認審查對象。沿用 [VersionDiff 與狀態契約](../../../design/component-contracts.md)、[畫面互動規則](../../../docs/10-ui-ux.md) 和既有 token 樣式。
3. [PortfolioCatalogRecord.to_staff_api](../../../apps/api/src/modules/catalog/domain.py) 的 `tenant_id + portfolio_ref` 對應後端履歷歸屬。[SQL 提案](../../../database/proposals/M05/002_portfolio_catalog.sql) 以租戶、外部模型與快照版本保持唯一。比較另核對 Pool、Agent 識別及法人、Pool、Agent、模型的 Pantheon 引用（system、kind、external_id）。風險與績效引用可逐版更換。依 [OpenAPI](../../../api/openapi.yaml)，`ExternalRef.version` 選填，缺少時不合成版本。排序用正整數 `snapshot_version`，審查 CAS 的 `version` 與現行上架版各自獨立。
4. 風險等級或揭露版本變動優先提示影響待評估。策略、市場、法人名稱、風險時點及績效事實另列更新。名稱、說明內容或說明版次改變且上述欄位不變時，標示僅說明變更。逐版的來源時間、引用、版號與 SHA 仍顯示差異。這些提示不判定重大性，不核准、不重送、不建立會員重評。
5. 換選任一筆就移除比較。每次重新查詢都須重選兩筆，即使 ID 沒變也不沿用。[useViewState](../../../apps/admin/src/shell/runtime.ts) 在載入時清除舊清單並忽略已失效的回應。[App](../../../apps/admin/src/App.tsx) 換身分時重掛工作區。403 清除舊資料，恢復權限後可重新查詢。503 顯示結果未知、追蹤碼與重試。只有成功讀取零筆才顯示空清單。

## 逐項驗證

下表的 N、F、P8 對應下節命令。JSDOM 透過 Vite 記憶體建置掛載正式 `src/main.tsx`，替換 readiness、合成身分與 HTTP 回應。實際點選控制項並核對方法、路徑及合成身分，未替換產品的比較、載入或審查邏輯。

| 觸發與驗收項 | 依據及修改點 | 修前反例 → H 結果 | 證據與邊界 |
| --- | --- | --- | --- |
| 同來源兩筆、名稱改動、單筆證據 | `CatalogWorkbench` → `SourceRevisionComparison`、`Evidence` | B 有兩筆但無比較入口 → 單筆可查證據，改名仍可比，顯示 v1／v2、引用、摘要及兩版文案 | N 的 authorized list、renamed。只用授權清單 |
| 說明與風險分流 | `summary`、`fields` | B 無分類 → 純文案、改名、風險等級、揭露版次、績效變動各有正向驗證。混合修改顯示風險，原有退修權不增加，只有 GET | N 的兩個風險案例及 renamed。無會員處理命令 |
| 同名異源、缺漏、同版與反向版本 | `sameSource`、`incomplete`、`blocked` | B 無阻擋介面。P 加測缺來源事件時間，紀錄尾碼 030 仍可比較 → H 阻擋。跨租戶、異模型、法人、Pool、Agent、缺來源與版號都會清掉舊結果 | N 的 same display name、missing or ambiguous。異常資料以合成 HTTP 回應注入 |
| 重查後舊比較及遲到讀取 | `selection`、`useViewState`、身分切換 | B 無比較可重查 → H 載入時清空，原 ID 換版與換來源都要重選。切換身分後舊查詢完成，現有結果不變 | N 的 reload drops、late reload。無伺服器或瀏覽器啟動 |
| 拒絕、未知與恢復 | `CatalogWorkbench` 的 denied、error、empty | B 的 403 缺查詢恢復入口，503 缺未知提示及追蹤碼 → H 可重讀，503 → 403 → 成功空清單 → 單筆皆清除舊結果 | N 的 HTTP 403、HTTP 503、failed and revoked。僅重查清單 |
| 既有審查互斥與競爭，同版審查與 CI | `reviewActions`、`PortfolioCatalogScreen.review`、M05 `review` | B 已有互斥 → H 同筆連點、交錯審查、412 重查、退修理由重新確認、撤權、舊版新鍵拒絕、同鍵回放通過 | N 原 12 例、F 內型錄 3 例、P8。Claude2 獨審、GitHub Actions 兩項工作與合併由同一候選生命週期另記 |

## 重跑方式與實測結果

2026-12-16，Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0。使用工作樹預置的 admin 相依連結，未提交該連結。兩組舊版重現各用空的暫存目錄，將 `git archive <B 或 P> apps/admin` 與 `git archive <H> tests/modules/catalog/ux5-source-revision-comparison.test.mjs` 解到同目錄，連結已安裝的 `apps/admin/node_modules`，從該副本執行。未切換或重設活躍工作樹。

| 版本 | 命令 | 實測通過／失敗／跳過 | 退出碼 |
| --- | --- | --- | --- |
| B 搭配 H 測試 | `node --test --test-reporter=spec --test-name-pattern='authorized list\|HTTP' tests/modules/catalog/ux5-source-revision-comparison.test.mjs` | 0／3／0，入口、403、503 按預期失敗 | 1 |
| P 搭配 H 測試 | `node --test --test-reporter=spec --test-name-pattern='missing or ambiguous' tests/modules/catalog/ux5-source-revision-comparison.test.mjs` | 0／1／0，缺來源事件時間 | 1 |
| H，N | `node --test --test-reporter=spec tests/modules/catalog/*.test.mjs` | 23／0／0，含新增 11 與既有 12 | 0 |
| H，P8 | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/catalog/ qa/test_ux_v4_catalog.py qa/test_ux_v5_foundation.py::test_catalog_stale_request_changes_is_still_permitted_after_product_review` | 8／0／0，Starlette TestClient 的 httpx 棄用警告 1 則 | 0 |
| H | `npm run build --prefix apps/admin` | tsc 與 Vite 通過，208 模組。主檔 816.43 kB，超過 500 kB 警告門檻 | 0 |
| H，F | `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` | 102／0／0，含型錄 3 例 | 0 |
| H | `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py` | 文件 14 模組、240 操作、224 案例、182 追蹤列。指定公開檔案規則檢查 1,492 檔 | 各 0 |
| H | `git diff --check be411aefd0caebd9e9190c992f819bed572ead8b...HEAD`、`git show --format= --check HEAD` | 無空白錯誤 | 各 0 |

Python 走正式 TestClient、合成身分及來源簽名、本機記憶體 repository。未實跑外部供應商、PG 或瀏覽器。JSDOM 不驗證桌面尺寸、縮放、鍵盤焦點繪製與讀屏效果。受影響契約預覽、實際會員重評、說明新版建立、對外同步、暫停／恢復與完整 S02.1／S02.2 畫面及操作證據仍交原卡 UX5-CATALOG。完整 CI 與獨審結果以 PR 和任務狀態為準。
