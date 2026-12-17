# UX5-CATALOG-DEV-4 型錄審查版本確認與失效恢復

接回 [UX5-CATALOG W02](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 的 S02.2 版本確認。在 `#/catalog` 選一列的審查動作，核對版本後按「確認」加上動作名稱，再沿用原因、證據和命令流程。取消時焦點回到原按鈕。母卡與原候選未改動。

## 版本與範圍

- 專用分支 `codex/ux5-catalog-dev-4`。起點 B 為 `git fetch origin` 後的 `origin/dev`，完整 SHA 為 `8cfff916caca9a332b9e5ccb2a53ab4546bb99fe`。`git merge-base --is-ancestor 8908fc66ada69c349f7e9f17da5798a92b2c0c0b HEAD` 退出 0，包含 DEV-3 的 #216。後續 #205 僅改 recovery 與個資 HTTP 提案，未改寫已推送歷史。
- 修前探針 `1d54244030e250a2560d8c384d178176fbe8fdaa`。初修 `99bce796f052e524cd53eb54b30ba84c77a3695e`。確認與防重入回歸整合至 `95b10069fdfb3da9cf21391ea5755d943325d7ac`。本輪程式與測試受驗版 H 為 `e050f4518f679ee3ad2d1e6c99a381ab2db9aeab`。
- 僅變更 [CatalogWorkbench](../../../apps/admin/src/features/catalog/CatalogWorkbench.tsx)、[CatalogReviewConfirmation](../../../apps/admin/src/features/catalog/CatalogReviewConfirmation.tsx)、[確認測試](ux5-review-confirmation.test.mjs)、[防重入及 App 測試](ux5-review-inflight.test.mjs) 和本檔。共用 foundation 測例的提案留在下方，尚待 Supervisor 依協作規範 §0.7 核對範圍。尚未鎖定候選。交審時完整 SHA、分支和 PR 須以同一 handoff 登記。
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
| 4 獨審與 CI | 由 Antigravity2 對新候選核對作者獨立性並唯讀審查，GitHub bus 對齊同 SHA 必要 CI 與合併 | 本輪僅 Codex 寫入。正式 foundation 測例仍待調整 | F、S。未交審，未執行同版 hosted CI，也未合併或取得外部驗收 |

## 可重現檢查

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
| S | 下方提案在 H 的隔離副本執行完整 foundation | 107／0／0，僅驗證提案，未計入 F | 0 |

## 共用測例待協調

[foundation.test.mjs](../../../apps/admin/tests/foundation.test.mjs#L457) 的 `catalogConflict` 缺租戶、快照與揭露等欄位，直接按列後等待 412。重新套入理由的案例也少了第二次確認。這使「比較與重新套入理由」、「撤權不套回」、「核對不沿用」都無法進入待測流程。[必要 CI](../../../.github/workflows/ci.yml) 會執行此檔。下列提案補合成欄位、明確確認及零副作用斷言，重新套回後等待新版欄位可操作，保留原有比較、拒絕與命令驗證。未設任何可跳過確認的產品路徑。

僅供 Supervisor 核對 `write_scopes`。提案以 B 與 H 皆未變動的共用測例為基礎，尚未套入任務分支。

```diff
--- a/apps/admin/tests/foundation.test.mjs
+++ b/apps/admin/tests/foundation.test.mjs
@@ -457,4 +457,6 @@
 async function catalogConflict(t, action, allowed) {
   const before = { id: "model1", portfolio_ref: "p1", portfolio_name: "合成模型", version: 1,
+    tenant_id: "00000000-0000-0000-0000-000000000010", snapshot_version: 3, source_snapshot_sha256: "a".repeat(64),
+    description_version: "copy-1", risk_disclosure_version: "risk-1", published_listing_version: null,
     listing_state: action === "request_changes" ? "pending_product" : "pending_research",
     integrity_codes: [], source_refs: {}, allowed_actions: [action] };
@@ -475,4 +477,10 @@
   await until(() => find(".catalog-actions button"));
   find(".catalog-actions button").click();
+  const confirm = action === "request_changes" ? "確認退回補正" : "確認研究核對完成";
+  await until(() => button(confirm));
+  assert.equal(commands.length, 0);
+  assert.equal(uploads, 0);
+  assert.equal(defaults.length, 0);
+  button(confirm).click();
   await until(() => button("比較差異"));
   assert.match(find('[data-state="changed"]').textContent, /v1.*v2/);
@@ -494,9 +502,14 @@
   assert.ok(button("重新套入仍有效內容"));
   button("重新套入仍有效內容").click();
-  await until(() => button("退回補正"));
+  await until(() => button("研究核對完成") && button("退回補正"));
   assert.equal(commands.length, 1);
   assert.equal(uploads(), 1);
   assert.equal(defaults.length, 1);
   button("退回補正").click();
+  await until(() => button("確認退回補正"));
+  assert.equal(commands.length, 1);
+  assert.equal(uploads(), 1);
+  assert.equal(defaults.length, 1);
+  button("確認退回補正").click();
   await until(() => commands.length === 2);
   assert.equal(defaults[1], "check_source");
```

S 在 H 建置後從工作樹根目錄執行。差異檔的 SHA-256 為 `c227f8792557b571836460c427e9d8bac806b2a755244bd6297090392925b7a3`。只在暫存副本套用，引用原建置輸出。

```bash
scratch=$(mktemp -d)
git archive "$H" apps/admin | tar -xf - -C "$scratch"
ln -s "$(realpath apps/admin/node_modules)" "$scratch/apps/admin/node_modules"
ln -s "$(realpath apps/admin/dist)" "$scratch/apps/admin/dist"
patch="$scratch/foundation.patch"
sed -n '/^```diff$/,/^```$/{/^```/d;p;}' tests/modules/catalog/ux5-review-confirmation.md > "$patch"
sha256sum "$patch"
git apply --check "$patch"
(cd "$scratch" && git apply "$patch")
node --test --test-reporter=spec "$scratch/apps/admin/tests/foundation.test.mjs"
```

## 接回與未驗項

取得共用測例寫入範圍後，僅更新上述型錄測例，重跑建置、N、P、F。普通推送後核對完整 HEAD、遠端和 PR head，再交 Antigravity2 獨審。以同一候選的必要 CI 和合併證據接回母卡。此處未代行獨審、CI、整合或驗收。

UX5-CATALOG 保留 S02.2 完整服務影響預覽、重大風險重評、新售與既有服務的限制及恢復、對外同步回執和實機驗收。未修改或連線至 Pantheon、LegendFlow、Agora／Servant，未推定對客展示或服務影響已核定。
