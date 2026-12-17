# UX5-CATALOG-DEV-4 型錄審查版本確認與失效恢復

接回 [UX5-CATALOG W02](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 的 S02.2 版本確認。在 `#/catalog` 選一列的審查動作，核對版本後按「確認」加上動作名稱，再沿用原因、證據和命令流程。取消時焦點回到原按鈕。母卡與原候選未改動。

## 版本與範圍

- 專用分支 `codex/ux5-catalog-dev-4`。起點 B 為 `git fetch origin` 後的 `origin/dev`，完整 SHA 為 `8cfff916caca9a332b9e5ccb2a53ab4546bb99fe`。`git merge-base --is-ancestor 8908fc66ada69c349f7e9f17da5798a92b2c0c0b HEAD` 退出 0，包含 DEV-3 的 #216。後續 #205 僅改 recovery 與個資 HTTP 提案，未改寫已推送歷史。
- 修前探針 `1d54244030e250a2560d8c384d178176fbe8fdaa`。初修 `99bce796f052e524cd53eb54b30ba84c77a3695e`。確認與防重入回歸整合至 `95b10069fdfb3da9cf21391ea5755d943325d7ac`。首輪程式與測試受驗版 H 為 `e050f4518f679ee3ad2d1e6c99a381ab2db9aeab`。
- 僅變更 [CatalogWorkbench](../../../apps/admin/src/features/catalog/CatalogWorkbench.tsx)、[CatalogReviewConfirmation](../../../apps/admin/src/features/catalog/CatalogReviewConfirmation.tsx)、[確認測試](ux5-review-confirmation.test.mjs)、[防重入及 App 測試](ux5-review-inflight.test.mjs)、[foundation 的型錄測例](../../../apps/admin/tests/foundation.test.mjs#L457) 和本檔。
- 沿用 [設計 token](../../../design/tokens.json)、[元件契約](../../../design/component-contracts.md) 與 [UI 規格 §2、§6](../../../docs/10-ui-ux.md)。同頁使用共用面板、明細和操作鍵樣式，未改 CSS 或共用元件。

## 呼叫端與資料權責

[App](../../../apps/admin/src/App.tsx) 以身分與位置作為工作區 key。[PortfolioCatalogScreen](../../../apps/admin/src/screens/catalog.tsx) 透過 `useViewState` 與 [FetchCatalogApi.list](../../../apps/admin/src/features/catalog/api.ts) 取得當次授權清單。[PortfolioCatalogService](../../../apps/api/src/modules/catalog/service.py) 的 `list_staff`、`_staff_response`、`_allowed_actions` 與 [to_staff_api](../../../apps/api/src/modules/catalog/domain.py) 提供租戶內的紀錄、狀態與可用動作。確認面板唯讀，沿用 [PortfolioCatalogRecord 與 ReviewAction](../../../apps/admin/src/features/catalog/types.ts)，僅辨認產品核對、研究核對、法遵核准、退回補正、暫停上架五種現有動作。未由角色或狀態推導權限。

`CatalogWorkbench.confirm` 再取本次清單中的原列，核對版本和動作後才呼叫 `onReview(record, action)`。原 `PortfolioCatalogScreen.review` 仍負責暫停影響確認、原因、合成證據、錯誤和 412 重讀。[review_portfolio_catalog](../../../api/openapi.yaml) 仍送 `If-Match` 的審查版本、`Idempotency-Key` 和 `action/reason_code/evidence_ref`。伺服器的 `review`、`_transition` 和 `repository.atomic` 負責授權、預期版本、冪等、稽核與 outbox。無 API、事件、RBAC、資料型別、migration、回填或正式設定異動。[M05 SQL](../../../database/proposals/M05/002_portfolio_catalog.sql) 仍為提案，未執行 PG。

## 驗收與缺陷定位

| 驗收／觸發 | 正式位置與修正 | 反例及結果 | 證據與限制 |
| --- | --- | --- | --- |
| 1 按列直接送審 | `reviewActions` 只選擇動作，`CatalogReviewConfirmation` 展示名稱、代號、紀錄 ID、審查版、來源快照版與完整 SHA-256、說明版、風險揭露版、目前狀態和預定動作 | B 選第二列即進入回呼 1 次。H 選擇 0 次，明確確認只送該列及該動作 1 次 | R、N 的 `a row action`、`each server action`。五種動作都經確認，未推算受影響會員 |
| 1 資料不完整或無效 | `reviewBinding` 核對正整數、非空文字、列舉及 64 位十六進位字串 | 95b1006 的正規表示式會轉換單元素陣列而誤放行。H 拒絕非字串 SHA、缺漏版本、不支援的動作或狀態 | R、N 的 `incomplete version`。破損回應僅供防禦性測試 |
| 2 取消、換列與重載 | `dismiss` 同步使舊按鈕失效，`currentReview` 檢查清單和原列參考，也檢查按下當刻的欄位值 | B 無確認可取消。H 同一回合取消／重載／改選後按舊鍵皆零命令。清單換成相同內容、同陣列換列、原地換租戶／ID／版號／摘要／狀態／動作也失效 | N 的 `only the latest`、`reload immediately`、`confirm rechecks`、`all non-ready`。loading、empty、denied、error、conflict 復原同一陣列也不重現 |
| 2 身分切換及撤權 | App 身分切換重新掛載，工作台僅保留本次授權的選擇 | H 同 ID 同版本切身分，舊鍵觸發原因與命令皆 0 次。新身分重新確認才有 1 次上傳和 1 次審查。403 復權後清單唯讀，只有 GET | N 的 `App isolates`、`App reload invalidates`、`in-place revocation`。合成身分，未接正式 IdP |
| 3 連點、互斥與取消 | 先消耗確認，再以租戶和 ID 持有原鎖。保留獨立列並行、卸載清理和失敗提示 | H 同回合雙擊確認只執行一次，證據上傳及 412 查原期間同列仍鎖。確認前取消連原因提示都不開，既有暫停影響確認或原因提示取消皆零寫入 | N 的防重入 16 例含原 12 例。P 以正式 API 檢查舊版 412 和原鍵回放 |
| 3 未知、重讀與衝突 | 沿用 `ActionError`、`failedState` 和比較流程 | H 斷線後舊鍵失效，重查只增加 GET。409、上傳 503、重讀 503／403 均無假成功。412 只套回仍可用的理由，重選後顯示審查 v4 與快照 v2，確認才帶新鍵、新證據與 v4 | N 的 `App manual reload`、`App 412` 等。回呼型別為 void 或 Promise<void>，畫面捕捉的失聯不提供受理證明。未驗跨分頁去重或外部回執 |
| 4 詳情、比較、控制項 | 沿用 `PortfolioSourceDetails` 和 `SourceRevisionComparison`，確認面板聚焦標題，取消回到入口 | H 既有詳情 19 例、比較 11 例皆通過。從建置 CSS 核對兩鍵高度與圓角對應 token | N 在 JSDOM 檢查 DOM 和焦點，未驗實機排版、縮放、Tab 順序或讀屏 |
| 3、4 共用型錄衝突流程 | `catalogConflict` 與理由重套測例補版本資料，兩次都按下確認才進入既有流程 | H 的 F 為 104／3／0。原分支接回後先重現三例逾時，修正後 F 為 107／0／0 | 下方 T、F。JSDOM 掛載正式建置的 App，HTTP、身分與原因提示使用替身 |
| 4 獨審與 CI | Antigravity2 核對作者獨立性並唯讀審查，GitHub bus 對齊同 SHA 必要 CI 與合併 | 交審前的角色和提交核對見下方 | 獨審、必要 CI 與合併結果以本次候選紀錄為準，未取得外部驗收 |

## 首輪可重現檢查

2026-12-18（台北），Node 22.23.5、npm 10.9.9、TypeScript 7.0.2、Vite 8.3.8、React 19.3.1、JSDOM 26.1.0、Python 3.12.3、pytest 9.2.0。Vite 記憶體建置正式元件與 App，替換父層回呼或 HTTP、合成身分與輸入提示。Python 經合成簽名、TestClient、正式路由與記憶體 repository。未啟動產品服務、瀏覽器、Docker 或外部系統。

R 在改動產品碼前執行 `node --test tests/modules/catalog/ux5-review-confirmation.test.mjs`，B 加 1d54244 探針得到 `1 !== 0`，通過／失敗／略過為 0／1／0，退出 1。初修 99bce79 執行相同測例 1／0／0，退出 0。亦用 H 的最終測試重現，於工作樹根目錄用以下方式取隔離副本，兩個舊版各 0／1／0、退出 1。H 的相同兩例共 2／0／0、退出 0。

```bash
H=e050f4518f679ee3ad2d1e6c99a381ab2db9aeab
t=tests/modules/catalog/ux5-review-confirmation.test.mjs
for app in 8cfff916caca9a332b9e5ccb2a53ab4546bb99fe 95b10069fdfb3da9cf21391ea5755d943325d7ac; do
  d=$(mktemp -d)
  git archive "$app" apps/admin design/tokens.json | tar -xf - -C "$d"
  ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
  mkdir -p "$d/tests/modules/catalog"
  git show "$H:$t" > "$d/$t"
  name='^a row action'
  if [[ $app = 95b* ]]; then name='^incomplete version'; fi
  (cd "$d" && node --test --test-reporter=spec --test-name-pattern="$name" "$t")
done
node --test --test-reporter=spec --test-name-pattern='^a row action|^incomplete version' "$t"
```

初版 CSS 測試未匯入 `App.tsx` 使用的共用樣式，8／1／0，補入後 9／0／0。中間版 `f7bb08887ecb51cc5dcfb8c7dd611b7760854227` 第一次 N 為 54／1／0。412 比較收合時舊列可能先短暫掛載，測試改為等新版上架狀態再點，保留新版本與副作用斷言。95b1006 的 `--test-name-pattern='App 412'` 單例連跑三次皆 1／0／0，N 為 55／0／0。

| 標記 | H 實際命令 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- |
| 建置 | `npm run build --prefix apps/admin` | tsc 與 Vite 成功，216 個模組。主檔 873.28 kB，超過 500 kB 提示門檻 | 0 |
| N | `node --test --test-reporter=spec tests/modules/catalog/*.test.mjs` | 55／0／0，含 9 例確認、16 例防重入及 App、19 例詳情、11 例比較 | 0 |
| P | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q -ra -p no:cacheprovider tests/modules/catalog/ qa/test_ux_v4_catalog.py qa/test_ux_v5_foundation.py` | 31／0／0，Starlette TestClient 的 httpx 棄用警告 1 則 | 0 |
| F | `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` | **104／3／0**，三例均在 `catalogConflict` 第 477 行等待「比較差異」逾時 | 1 |
| S | [原提案](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/974786bb48ac38c76fd10a76fbbb675ee825de0e/tests/modules/catalog/ux5-review-confirmation.md) 在 H 的隔離副本執行完整 foundation | 107／0／0，僅驗證提案，未計入 F | 0 |

## 正式分支的共用測例修復與回歸

2026-12-18（台北）由 Codex 接回已推送的 `974786bb48ac38c76fd10a76fbbb675ee825de0e`。接手時無追蹤檔修改，既有 `apps/admin/node_modules` 連結留在 Git 外。已讀回新增的 foundation 寫入範圍、`in_progress`、原分支工作樹與 owner 接手回執。當時無此分支的 PR 或鎖定候選。

- `git fetch origin` 後的 base 為 `25935ac0972df5abb41a4a05fb4514b514a3db3f`。以 `git merge origin/dev` 同步得 `ad57725b4fa26ee1e53ff316ab72d3d09272ea2e`，無衝突。接回點與 base 的共用測例 blob 均為 `c18ee8af77d385a30a4c4fef8619aadc3e77add8`。
- 修後受驗 HEAD 為 `59c1fbb7a7e04412e4bbc4265e51e8833f274280`。原提案 SHA-256 為 `c227f8792557b571836460c427e9d8bac806b2a755244bd6297090392925b7a3`。核對摘要後直接套用至本分支，僅改共用檔兩處邏輯，保留其他測例。相對接回點，產品碼與型錄專屬測試均無變更。
- 原因為 `catalogConflict` 缺少租戶、快照版與摘要、說明及揭露版本，導致 `reviewBinding` 停用按鈕。舊流程也未按確認鍵就等待 412。補齊資料與未上架的 `null` 後，依動作選「確認退回補正」或「確認研究核對完成」。確認前審查命令、證據上傳、原因提示各 **0** 次。仍驗證 v1 → v2 比較、重載鍵樣式、撤權後不能套回及核對結果不可沿用。
- `catalog compares, restores only the reason and requires a fresh explicit review` 在套回後等新版特有的「研究核對完成」和「退回補正」同時出現，避免點到短暫重掛的舊列。重選退回補正後到再次確認前，三項計數各維持 **1**。確認後僅沿用 `check_source` 理由，第二筆帶 `If-Match: "2"` 和新證據 `proof2`。

| 檢查 | 正式工作樹命令 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- |
| 修前重現 | 接回點先跑 `npm run build --prefix apps/admin` 再跑下列 T | 建置成功。三例均在原第 477 行等待「比較差異」逾時，0／3／0 | 0、1 |
| T | `node --test --test-reporter=spec --test-name-pattern='^catalog ' apps/admin/tests/foundation.test.mjs` | 補入兩處修改後 3／0／0 | 0 |
| 建置 | `npm run build --prefix apps/admin` | 216 模組，主檔 873.28 kB，Vite 提示超過 500 kB | 0 |
| N | `node --test --test-reporter=spec tests/modules/catalog/*.test.mjs` | 55／0／0，含確認 9、防重入與 App 16、詳情 19、比較 11 | 0 |
| P | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q -ra -p no:cacheprovider tests/modules/catalog/ qa/test_ux_v4_catalog.py qa/test_ux_v5_foundation.py` | 31／0／0，Starlette TestClient 的 httpx 棄用警告 1 則 | 0 |
| F | `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` | 107／0／0，含 T 三例，全檔未套篩選 | 0 |
| 差異 | `git diff --check origin/dev...HEAD` | 無空白錯誤 | 0 |

T 為 F 的子集。N、P、F 合計 193 例。額外盤點 `npm list --prefix apps/admin --depth=0` 時預置連結環境回報 `ELSPROBLEMS`，含額外套件及缺少 Playwright。已直接核對 TypeScript、Vite、React、JSDOM 的版本與 manifest 一致。本機未啟動瀏覽器，未更動共用依賴。

## 獨立審查與接回

以本次 Supervisor release 的 `validate_task_eligibility` 與 `task_is_dispatch_eligible_for_agent` 核對 Codex 與 Antigravity2 的指定角色，均符合資格。`git log --format='%H %an %cn' origin/dev..HEAD` 顯示各非合併提交的作者與提交者均為 Codex。同步提交 `ad57725` 沿用共用 Git 預設 Claude2，任務標記為 `LLM-Agent: codex`，`git show --cc --format= ad57725` 無合併解衝突內容。保留該歷史。未見 Antigravity2 參與本卡實作。

交審版僅再更新本驗收文件。完整候選 SHA、遠端分支、PR head 和同版重跑結果記於 PR 與原任務 handoff。由 Antigravity2 重新核對該版並獨審，必要 CI 依 [ci.yml](../../../.github/workflows/ci.yml) 的 `contracts-and-documentation`、`ux5-uat`、`database-runtime-and-isolation` 實際結果收錄。合併 SHA 另計。

UX5-CATALOG 保留 S02.2 完整服務影響預覽、重大風險重評、新售與既有服務的限制及恢復、對外同步回執和實機驗收。未修改或連線至 Pantheon、LegendFlow、Agora／Servant，未推定對客展示或服務影響已核定。
