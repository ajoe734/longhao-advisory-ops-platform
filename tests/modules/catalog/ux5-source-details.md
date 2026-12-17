# UX5-CATALOG-DEV-3 選中版本來源與對客揭露詳情

本卡接回 [UX5-CATALOG W01](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 的 [S02.1 模型目錄詳情與來源核對](../../../docs/ux-v5/text/S02_1.txt)。從 `#/catalog` 清單按「核對詳情」查看當列版本，再按一次或選「關閉詳情」即可收合。換列時直接替換內容。保留母卡原候選與外部驗收。

## 版次與接手

- 原分支 `antigravity/ux5-catalog-dev-3` 從 `97c6a00a93e119031b54fced6e287d331b38e745` 交出 `f5df69eb7f7b2c8f24d3d4c20f034457ded26190`。Antigravity2 於 2026-12-17 12:37:24 UTC 退修四項。原線先後合併 `7fb9f4431aa85b13a1bae8423e88908f58cccf0d`、`0b222ab48a30c44c54865c3f9fcbf1ad8963788e`，同步至 `1a76a03465e084ac821163e8a2211bd7ff3fa3ee`。
- [#203](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/203) 修正版 `a4555f417f4452f9b510393d65c626211defb020` 原交接記錄為詳情 14/14、型錄 37/37、Python 模組 1/1、foundation 107/107、建置成功，均退出 0。[舊 CI 的 ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50058873147/job/154324116878) 失敗，原線本機重跑有 47 個會員案例因 React DOM 載入失敗。未重跑舊 SHA 的完整 CI。
- [會員測試修復 #215](../../../project/ux-v5-evidence/UX5-MEMBER/dom-build-boundary.md) 已合入本次開發基準 `1655fc684ba181d263b225b89002ddeeb2c1ed8e`。Supervisor 指定 `codex/ux5-catalog-dev-3` 及隔離工作樹。核對原生派工後，只有 Codex 正在寫入型錄，原工作樹無執行中的寫入者、舊 `manual_pending` 或待提交的追蹤檔。兩棵樹預置的 `apps/admin/node_modules` 連結均保留在 Git 外。
- 在指定分支正常合入 #203 的 head，得到 `7e28f42332f1ab5ea54513169b8a9568e9ae7848`，再執行 `git merge origin/dev` 回報已同步。原分支和 PR 保留。對 `aad6bf1bdf3b96aaee626c69a87e0b4f39b3c690`、`a4555f4` 和 `1655fc6` 分別執行 `git merge-base --is-ancestor <SHA> HEAD` 均退出 0。
- 選取及樣式測試 `63ac7b70c1fdde072011223e86da09221518fdea` → 歷史版與缺漏資料修正 `a9018384434b48a204ea3d2a4b1a60dd124bda78` → 實作與測試 head `cf8f4bb93842b84800bf7e36359acd6000af8d17`。收尾只更新本文件。審查用完整 SHA、分支、PR 與新 generation 以本卡正式 handoff 為準。

## 資料與操作邊界

[PortfolioCatalogScreen](../../../apps/admin/src/screens/catalog.tsx) 經 [FetchCatalogApi.list](../../../apps/admin/src/features/catalog/api.ts) 讀取 `GET /api/v1/catalog/portfolios`。[M05 list_staff](../../../apps/api/src/modules/catalog/service.py) 核對職務與租戶，`_staff_response` 依同一租戶與模型履歷決定目前上架快照。[to_staff_api](../../../apps/api/src/modules/catalog/domain.py) 提供 [PortfolioCatalogRecord](../../../apps/admin/src/features/catalog/types.ts) 的來源引用、版本和審查紀錄。詳情只讀本次授權清單的選中列，無額外查詢或送審權限。版序分開呈現審查 `version`、來源 `snapshot_version` 與現行 `published_listing_version`。

只改 [CatalogWorkbench](../../../apps/admin/src/features/catalog/CatalogWorkbench.tsx)、[PortfolioSourceDetails](../../../apps/admin/src/features/catalog/PortfolioSourceDetails.tsx)、[DOM 測試](ux5-source-details.test.mjs) 和本檔。沿用 [OpenAPI](../../../api/openapi.yaml) 與 [M05 資料提案](../../../database/proposals/M05/002_portfolio_catalog.sql)，無契約、事件、共享 screen、CSS、產生檔、migration、回填、外部專案或正式設定異動。

## 退修與驗收對照

| 觸發或驗收項 | 正式依據與處理 | 修前 → 修後 | 實測與限制 |
| --- | --- | --- | --- |
| W01 與驗收 1，選中版本 | `CatalogWorkbench` → `PortfolioSourceDetails` | 基準兩列均無入口 → 可切換兩模型，查法人、Pool、Agent、模型、策略、市場、六項來源、時點、雜湊、風險、績效、對客說明全文、說明版號與風險揭露版號、審查人及證據 | 下列基準反例和 N。只收到一次授權清單 GET |
| 退修 1 與驗收 2，來源隔離、缺漏及未驗證績效 | `sourceGaps`、`ref`、`integrityLabel`、`reviewLabel` | `f5df69e` 欄位齊全仍可漏掉隔離警示，非 Pantheon 引用未拒、空白欄及動作原碼未處理 → `a4555f4` 已列原碼和繁中警示，顯示缺漏或「未提供」，動作採繁中 | N。未驗證績效另警示。來源引用和績效驗證都不能證明對客展示權利 |
| 接手補驗，已核准的歷史版 | `_published_record`、`listingLabel`、`publishedVersion` | `a4555f4` 的 v1 已被 v2 取代，清單標示非現行但詳情仍稱已核准上架 → 兩處共用「已核准・非現行上架」，列出 v1 與 v2 | N 的 historical snapshot 和正常現行版。明示 `null` 表示目前未上架 |
| 接手補驗，缺漏與未知 | [風險列舉與必要欄位](../../../api/openapi.yaml)、`sourceGaps` 及清單完整性欄 | `a4555f4` 無效風險未警示，缺少完整性陣列時讀取 length 中斷 → 未知風險、缺漏代碼、上架版及審查紀錄均有提示，空陣列與未回傳分開 | N 的 unsupported risk、missing integrity、explicit null。破損回應為防禦性測例，未放寬 API |
| 退修 2 與驗收 3，非 ready 與切換關閉 | `CatalogWorkbench.picked`、`selected`、`aria-pressed` | `f5df69e` 重按不收合，loading 後交回原陣列會復現詳情 → `a4555f4` 即清除選取。直接掛載同元件依次驗 loading、denied、error、empty、conflict → 同參考 ready | N。另由正式 App 驗同 ID 換版、選中列消失、403/503 及恢復均需重選 |
| 退修 2，舊身分重載遲到 | [App 的工作區 key](../../../apps/admin/src/App.tsx)、[useViewState 的 live 旗標](../../../apps/admin/src/shell/runtime.ts) | 此項原已隔離。先選甲、延遲重載、換身分選乙，等舊回應被讀取後仍只有乙 | N 核對三次 GET 的身分，未改共用載入器 |
| 退修 3，控制項樣式 | 兩處 `.workbench`、[共用規則](../../../apps/admin/src/styles.css)、[設計 token](../../../design/tokens.json) | `f5df69e` 的開啟鍵 min-height 空白 → `a4555f4` 起開關兩鍵皆 36px、圓角 6px，選中和收合各用對應文字色 | N 將 Vite 建置的 CSS 注入 JSDOM，讀取 getComputedStyle 並解析同一份 :root 變數。另驗原生按鈕可聚焦，未驗實機繪製 |
| 退修 4，證據與驗收 4 | 本檔、[防重入](ux5-review-inflight.md)、[來源版本比較](ux5-source-revision-comparison.md) | 保留 `reviewActions.submit` 同租戶與紀錄鎖、`allowed_actions` 及 `SourceRevisionComparison`，追加舊版反例與執行結果 | N 含原 12 項防重入及 11 項比較，另跑 P、F |
| 驗收 5，獨審及 CI | 原生候選流程與 GitHub bus | #203 的失敗保留。接手時角色資格核對允許 Antigravity2，該執行者之前只退修，未參與實作 | 新候選由 Antigravity2 重新核對獨立性及審查。同 SHA 必要 CI、合併另記，不沿用舊結果 |

## 重現與回歸

2026-12-17，Node 22.23.5、npm 10.9.9、React 19.3.1、Vite 8.3.8、JSDOM 26.1.0、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。Vite 記憶體建置正式 `src/main.tsx`，替換 readiness、合成登入身分及 HTTP 回應。同參考復原另用 React 直接掛載正式工作台。Python 走合成簽名與身分、正式 TestClient 路由和記憶體 repository。

每次以新的暫存目錄重現，不切換或重設工作樹。從儲存庫根目錄執行下列命令，將表中的版本填入 `app` 和 `probe`，再於副本執行指定測試。

```bash
t=tests/modules/catalog/ux5-source-details.test.mjs
d=$(mktemp -d)
mkdir -p "$d/tests/modules/catalog"
git archive "$app" apps/admin design/tokens.json | tar -xf - -C "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
git show "$probe:$t" > "$d/$t"
```

| app / probe | 在副本執行的命令 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- |
| 1655fc6 / 63ac7b7 | `node --test --test-name-pattern='selected row shows' "$t"` | 0／1／0，預期兩個入口，實得零 | 1 |
| f5df69e / a4555f4 | `node --test "$t"` | 9／5／0，隔離、引用及空白、動作、切換、樣式 | 1 |
| 7e28f42 / a4555f4 | `node --test "$t"`，同步後型錄與 a4555f4 相同 | 14／0／0 | 0 |
| f5df69e / 63ac7b7 | `timeout 35 node --max-old-space-size=512 --test "$t"` | 9／6／0，另重現原陣列再次顯示舊詳情，樣式驗證改讀實際控制項 | 1 |
| a4555f4 / 63ac7b7 | 同上 | 15／0／0 | 0 |
| a4555f4 / a901838 | `timeout 35 node --max-old-space-size=512 --test --test-name-pattern='historical snapshot\|unsupported risk\|missing integrity' "$t"` | 0／3／0，歷史版、無效風險、完整性陣列缺漏 | 1 |
| a901838 / a901838 | 同一篩選條件執行 `node --test` | 3／0／0 | 0 |

首次舊版探針直接比對 DOM 物件時程序停滯，已終止且不計為缺陷重現。改為斷言元素是否存在後，重跑得上表結果。首次建置 `a901838` 退出 1，風險標籤索引可能回傳 undefined（TS2322）。`cf8f4bb` 使用 Map 查找並顯示未提供，以下驗證採修正版。

| 標記 | 命令 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- |
| N | `node --test tests/modules/catalog/*.test.mjs` | 42／0／0，含詳情 19 項 | 0 |
| P | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/catalog/ qa/test_ux_v4_catalog.py qa/test_ux_v5_foundation.py::test_catalog_stale_request_changes_is_still_permitted_after_product_review` | 8／0／0，Starlette TestClient 的 httpx 棄用警告 1 則 | 0 |
| 建置 | `npm run build --prefix apps/admin` | tsc、Vite 215 模組成功，主檔 869.67 kB，超過 500 kB 警告門檻 | 0 |
| F | `node --test apps/admin/tests/foundation.test.mjs` | 107／0／0 | 0 |
| 會員 | `node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs` | 85／0／0 | 0 |
| DOM | 下列 [ux5-uat.dom](../../../.github/workflows/ci.yml#L117) 命令及三項 TAP 檢查 | 1,024／0／0，待辦 0 | 各 0 |

```bash
set -euo pipefail
RUNNER_TEMP=$(mktemp -d)
node --test --test-concurrency=2 --test-reporter=tap \
  apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs \
  tests/modules/*/ux5-*.test.mjs | tee "$RUNNER_TEMP/ux5.tap"
grep -Exq '# tests [1-9][0-9]*' "$RUNNER_TEMP/ux5.tap"
grep -Fxq '# skipped 0' "$RUNNER_TEMP/ux5.tap"
grep -Fxq '# todo 0' "$RUNNER_TEMP/ux5.tap"
```

## 保留的驗收

未在此 VM 啟動服務、瀏覽器或資料庫，未連接 Pantheon、LegendFlow 或 Agora/Servant。尚待實機確認窄螢幕、200% 縮放、Tab 順序、焦點繪製與讀屏效果。展示權利與費用口徑無獨立欄位，不推定已取得授權。說明新版建立、S02.2 服務影響預覽、會員重評、限制與恢復、實際對外同步及全流程驗收均保留給 UX5-CATALOG。
