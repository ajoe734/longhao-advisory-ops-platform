# UX5-MATCH-DEV-2 整頁重載與原命令

接回 [UX5-MATCH 工作包](../../../project/ux-v5-workpackets/UX5-MATCH.md) W01、W05，沿用 #129。入口為 UI-08 `/suitability/assessments/:id` 的 S03.1 評估與請求釐清。UC-03-A/B/C、S03.2 完整處置、W02–W04、桌面與合併後外部驗收仍由原卡負責。

- 產品基線為 `dd11fe58e77778240cc093e7c769a619aa285a19`。反例提交 `19cba82ffe724c6e71033ad8531fc5cbed3aa27c` 僅加測試。修正與測試版本為 `0ec8ad6a5957ad4553561f90299b7c47e27821f7`。交審 SHA 見本分支 PR head 與 handoff，後續只加本證據檔。
- 改動為 [MatchingScreen.tsx](../../../apps/admin/src/features/matching/MatchingScreen.tsx)、[重載測試](ux5-document-reload-recovery.test.mjs)、本檔，及下方「正式接線」一節記錄的 [suitabilityMatching.tsx](../../../apps/admin/src/screens/suitabilityMatching.tsx) 單行唯一呼叫端接線。無 API、事件、資料表或 migration 變更，未改設計。
- 正式路徑為 `main.tsx → App → SuitabilityMatchingScreen → MatchingScreen`。測試用 Vite 記憶體打包，每次關閉舊 JSDOM，僅轉移分頁 sessionStorage 字串，重新建立文件、App、授權 fetcher 與模組。僅 HTTP 使用合成回應。另以 Python 測正式合成 runtime 的收據、稽核與 outbox。

## 契約與資料邊界

`shell/drafts.ts` 的 Drafts 是 App 記憶體內未送出表單，換身分或銷毀文件即失效。移除 WeakMap，僅以 sessionStorage 作為同分頁恢復來源。首次 POST 前寫入操作者與客戶路徑範圍、原鍵、時間、動作、CAS 與評估版、狀態，未決期間保存已見最高目前版，412 另記參考碼。沒有保存授權字串、評估回應、Profile、組合、報價或歷史。寫入失敗不送出。關閉分頁或清除儲存後不提供跨裝置恢復。

首輪候選的做法（下方退修紀錄更新此段）為 `App.tsx` 依 identity.key 重掛畫面。共享入口只傳 fetcher，故 `requestScope` 以當次 storedIdentityKey、已掛載的身分選單及 fetchDevIdentities 的 actor_id 和角色交叉核對。這個接法限現有固定租戶合成環境，依賴 shell 的選單結構。正式多租戶接線需由 shell 提供登入主體與租戶範圍。原客戶重新查詢成功才讀取記錄。重播前再經同目標授權 GET，身分或目標不符、讀取失敗或版本倒退均不重播。伺服器 `matching/http.py` 的 _staff、resolve_context 與 `service.py` 的 _command 掌握最終授權與去重。

`evaluate_portfolio_matching` 固定 POST 到原客戶 portfolio-matching/evaluations，原 If-Match、Idempotency-Key 和唯一欄位 action（evaluate 或 request_clarification）由同一序列化程式重建。查詢只讀取目前狀態。明確重播可能首次執行未送達命令。200 須有可讀回應及重播標頭 true 或 false 才解除重播待查，再取目前結果。412 走比較與明確確認。其他不確定重播結果保留原鍵。

## 逐項證據

| 觸發與驗收 | 正式修改位置 | 重現與修正結果 | 驗證與限制 |
|---|---|---|---|
| 重載後他人新版 | load、editable、readAttempt | 舊版新評估按鈕錯誤開放，修後保留原鍵並鎖定兩操作 | 新測試 1，HTTP 合成收據僅一筆 |
| 身分、目標、撤權 | requestScope、command | 同選單鍵不同 actor、別客戶、GET 403 均不顯示原鍵，撤權不重播 | 新測試 2，舊測試含 sales 與延遲回應 |
| 舊讀取、查原失敗、證據不足 | load、command | 舊版、相同版、502、503、409、缺標頭與重播 403 不釋放新命令 | 新測試 3，重播逐筆比對整份請求 |
| 412 版本衝突 | status、replaceAttempt、StatePanel | 送出版 4、重播前版 6，重載讀到 5 不可確認。取得 6 後比較確認才可用新鍵 | 新測試 4 |
| 儲存故障、未送達與連點 | command、begin | 配額失敗零 POST。原鍵首次執行釐清後再重載不再待查。開發中舊測試連點曾中斷送出，增加 signal 檢查後通過 | 新測試 5、6 與舊測試 late POST |
| 副作用與回歸 | matching/service.py 的 _command、_record | 同鍵重播不增加 run、收據、audit、outbox。相同資料仍可有已執行命令 | test_ux5_evaluation_recovery.py 及 qa/test_ux_v4_matching.py，合成 runtime |

## 可重跑命令

Node 22.23.5。VM 的共用 node_modules 缺 jsdom，最初載入失敗不計為重現。另在暫存目錄以 npm install --offline --no-save --no-audit --no-fund jsdom@26.1.0 安裝，NODE_PATH 指向該 node_modules。正常安裝 admin 開發相依時可直接執行。

- 反例版本執行 `node --test tests/modules/matching/ux5-document-reload-recovery.test.mjs` 退出 1，斷言 another review must not unlock a fresh command，預期 true 實得 false。
- 修後 `node --test tests/modules/matching/*.test.mjs` 退出 0，新增 6、既有 evaluation recovery 11，共 17 通過，0 跳過。
- `python3 -m pytest -q tests/modules/matching qa/test_ux_v4_matching.py` 退出 0，11 通過，Starlette TestClient 的 httpx 棄用警告一次。Python 路徑全程與基線一致。
- `npm --prefix apps/admin run build` 退出 0，tsc 與 Vite 8.3.8 成功，207 模組，主 JS 超過 500 kB 警告。
- 本 VM 未啟動服務或真實瀏覽器。Claude 同 SHA 獨審、hosted CI、merge 與原卡外部驗收另循候選流程。

## PR #160 第二輪開發紀錄（尚未交審）

Codex 獨審退回的 SHA 為 `0c1ddc19a42340960fca92f7773fbf55ad6c84e7`，base 仍為 `dd11fe58e77778240cc093e7c769a619aa285a19`。在舊產品碼先提交四個反例 `46283b07b0c43d5cce55ec226a9639f916896a23`。R2 修正為 `5276e350823d96898c572840fb4f34d8865e0cfd`，R1 分頁偏好修正為 `fd0ef6a6172221314328cf0c674d03e739f5163c`，再於 `a8176ead75a1fa4b1f3884f3507b6d5d26e8c370` 增測重播前讀取倒退。以下均沿用正式 App、tab、lose，HTTP 為合成資料。

| 退修與驗收 | 原始碼與觸發 | 舊版 → 目前結果 | 檢查與限制 |
|---|---|---|---|
| R1 同鍵換人且名冊矛盾 | App.useDevIdentity 首次取 B，authorizedFetch 使用 B，requestScope 後取 A，兩人選單鍵都是 a | 舊版與目前均暴露 A 原鍵，合成 POST 共 2 筆，預期 1 筆 | R1 stale roster 仍失敗，未證實後端重複落帳 |
| R1 跨分頁偏好、合法恢復 | UI-08 離開再返回，其他分頁改偏好為 sales。MatchingScreen 改在掛載後記下選單鍵，移除 storedIdentityKey | 原本 MATCHING_IDENTITY，現在 A 可以原鍵、原版本與相同本文重播 | R1 another tab、same selector、sales 通過。僅解決偏好變動 |
| R2 衝突比較 | load 的 observeCurrent 更新未決命令 minimumVersion，status 以此限制比較 | v4 重播 412，見 v8 後重載 v7 原可確認，現在維持兩次 v4 POST。取回 v8 並比較確認後才送新鍵 v8 | R2 conflict 通過 |
| R2 未明重播 | load、command 和重播按鈕共同檢查版本，重播前以 replaceAttempt 保存授權讀取版 | v4 未明見 v8 後重載 v6 原送第二筆，現在只有一筆。回到 v8 但重播前讀到 v6 仍阻擋。重播前見 v9 而 POST 503，再重載 v8 仍鎖定 | R2 unknown 通過，原釐清本文、鍵與 If-Match 4 不變。未保存 Profile 或 GET 回應 |

R1 未解邊界在 `App.tsx` 的 identity 與 fetcher 同源，但 `screens/suitabilityMatching.tsx` 只傳 fetcher。選單不含 actor_id，`shell/runtime.ts` 的 authorizedFetch 沒有公開主體，客戶 GET 成功也無法區分兩位 reviewer。`matching/service.py` 的 _command 收據依 actor_id、mode、key 分開。已依 §0.7 提請 Supervisor 核對擴充 write_scopes，讓入口傳遞既有 props.identity，再於讀取及重播前比對名冊與掛載身分，矛盾時停止恢復。尚未修改共享入口、原卡、API、資料庫或設計。

### 本輪命令與結果

Node 22.23.5、jsdom 26.1.0，Node 測試先設 `export NODE_PATH=/tmp/match-dev2.ufHfjy/node_modules`。

- 46283b0 執行 `node --test --test-name-pattern='^R[12]' tests/modules/matching/ux5-document-reload-recovery.test.mjs` 退出 1，四例全數重現。
- 5276e35 執行 `node --test --test-name-pattern='^R2|412|unchanged' tests/modules/matching/ux5-document-reload-recovery.test.mjs` 退出 0，4 過。
- fd0ef6a 執行 `node --test --test-name-pattern='R1 another|same selector|sales' tests/modules/matching/*.test.mjs` 退出 0，3 過。
- fd0ef6a 和 a8176ea 執行 `node --test tests/modules/matching/*.test.mjs` 均退出 1，20 過、1 失敗、0 跳過，僅 R1 stale roster 失敗。
- fd0ef6a 在 apps/admin 執行 `node_modules/.bin/tsc --noEmit -p tsconfig.app.json && node_modules/.bin/tsc --noEmit -p tsconfig.node.json && node --input-type=module -e 'import {build} from "vite"; await build({build:{write:false}})'` 退出 0，Vite 8.3.8 建置 207 模組。a8176ea 執行 `git diff --check origin/dev HEAD` 退出 0。
- fd0ef6a 啟動 `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q tests/modules/matching qa/test_ux_v4_matching.py`，Python 3.12.3 退出 0，11 過，Starlette TestClient 的 httpx 棄用警告 1 次。執行期間僅增補前端測試與本檔。
- VM 未啟動產品服務、真瀏覽器或外部驗收。本輪仍待 R1 修正、完整回歸、Codex 重新獨審與同 SHA hosted CI，尚未合併。

### R1 補充定位與共享入口協調

基準 `origin/dev dd11fe58e77778240cc093e7c769a619aa285a19`，PR #160 的 `495d499fb642e265096a219923a214256ad41568` 重跑 R1 stale roster 仍失敗。新增測試 `39cf0212b6e42644f5b30e86b61f1a6c633e0598` 沿用同一產品碼。Node 22.23.5、jsdom 26.1.0，沿用上節 NODE_PATH。

| 觸發與驗收 | 原始碼依據 | 實測 | 限制 |
|---|---|---|---|
| R1 首次查詢錯認歸屬，跨身分隔離 | MatchingScreen.load 以 requestScope 的第二份名冊決定 scope，command 將未明命令寫入該 scope | 新例 R1 stale roster on first lookup，B 查詢成功但名冊回 A，實際送出 1 筆合成 POST，503 後重載為 A 出現重播。預期 0 筆且無重播 | 與原 R1 共用身分來源缺陷 |
| R1 原鍵曝光與重播 | App.useDevIdentity → authorizedFetch(identity) → SuitabilityMatchingScreen → MatchingScreen | `node --test tests/modules/matching/*.test.mjs` 退出 1，20 過、上述新例及原 R1 stale roster 共 2 敗、0 跳過。原例仍有 2 筆合成 POST | 尚無可交審修正版，未驗真實副作用 |

本機另以 `node --input-type=module` 將本檔對應的 .test.mjs 送入 stdin，在 Vite build(write:false) 加入記憶體 pre-transform 做定位。唯一呼叫端 `screens/suitabilityMatching.tsx:9` 試傳 `identity={props.identity}`。MatchingScreen 試用 Pick<ScreenProps, "fetcher" | "identity">，移除 mountedKey 和 identityKey，load 與重播前皆傳 identity 給 requestScope。要求掛載者與新名冊同 key、actor_id、actor_type，兩者都有 suitability_reviewer，矛盾時回 MATCHING_IDENTITY。整頁重載 11 過、0 敗、0 跳過，退出 0。此結果僅驗證修改邊界，未寫入產品碼，不計入正式回歸。無契約、migration 或視覺變更。仍需 Supervisor 解決共享 screens 限制，正式接線後重跑並交 Codex 與 CI。

### R1 名冊隔離續驗，正式 UI-08 尚缺身分傳遞

PR #160，接回 UX5-MATCH W01／W05。merge-base `dd11fe58e77778240cc093e7c769a619aa285a19`。本次 fetch 的 origin/dev `6915181a8ae40968bd425805fc155994533567ae` 仍在 screens/suitabilityMatching.tsx:9 只傳 fetcher，未合入此分支。核對舊版 `8aa87ab2f648b5ca268409ad49e392407d22223b` 後的增量如下。

- `5b8afbf95d98ff7b3e37e4d15192fe213efebcd1` 的 MatchingScreen.requestScope 使用 App 掛載身分，要求重新取得的名冊中相同 key 唯一、actor_id 與 actor_type 相同且仍有 suitability_reviewer。load 和 command 在首次送出及重播前都核對。缺 prop 直接拒絕，無選單或偏好備援。
- `0e1cfb149e52986b329bac7e14c114e85efbc9b8` 增測查詢至 POST 間更換 key、actor_id、actor_type 或撤權。`0f8cd1411119c0794ebea265ad5fb55460169a5a` 增加解構後缺列防護。
- `0f35e32e7f204c433bba3f46c93de5434c671bbe` 沿用上述產品碼，在 ux5-document-reload-recovery.test.mjs 加入空名冊、同鍵兩列且第一列合法，六種變化都驗首次送出、整頁恢復查詢、重播前拒絕與合法身分再取回原鍵。HTTP 合成，逐文件重建 App 與 authorizedFetch。

| 驗收與觸發 | 同一測試集的觀察 | 結論 |
|---|---|---|
| R1 兩向 stale roster、查詢後身分或角色變化 | 下方 old 探針 9 過、8 敗，退出 1。兩向歸屬錯誤仍在，六例首次送出未出現 MATCHING_IDENTITY | 舊版可重現 |
| R1 合法整頁恢復、跨分頁偏好、名冊拒絕、原 POST URL／本文／鍵／If-Match，R2 版本下限 | 下方 wire 探針整頁 17 過、既有 evaluation 11 過，各退出 0。見 v8 後 v7 不可確認衝突、v6 不可解鎖重播，見 v9 後 v8 仍鎖定 | 僅定位，未改共享入口 |
| 正式 App 全回歸 | `node --test tests/modules/matching/*.test.mjs` 退出 1，0 過、28 敗。未取得掛載身分，合法查詢也無法進入結果或送出命令 | R1 未解，正式 R2 與重播契約待重驗，不交審 |

以上 Node 測試均 0 跳過，Node 22.23.5、jsdom 26.1.0。以下從 repo 根目錄重跑定位，僅 Vite 記憶體轉換。old 使用舊 MatchingScreen，wire 只在呼叫端試傳 App 已有的 identity。每次執行各自讀取退出碼。

```bash
export NODE_PATH=/tmp/match-dev2.ufHfjy/node_modules
probe_matching() {
  node --input-type=module - "$1" "$2" <<'JS'
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
const [mode, suite] = process.argv.slice(2);
const old = execFileSync("git", ["show", "8aa87ab2:apps/admin/src/features/matching/MatchingScreen.tsx"], {encoding:"utf8"});
const source = readFileSync("tests/modules/matching/ux5-"+suite+"-recovery.test.mjs","utf8")
  .replace("../../../apps/admin/", "./apps/admin/")
  .replace("root: fileURLToPath(admin),", `plugins:[{name:"probe",enforce:"pre",transform(code,id) {
    if (${JSON.stringify(mode)} === "old") {
      if(id.endsWith("/features/matching/MatchingScreen.tsx")) return ${JSON.stringify(old)};
    } else if(id.endsWith("/screens/suitabilityMatching.tsx")) {
      return code.replace("<MatchingScreen fetcher=", "<MatchingScreen identity={props.identity} fetcher=");
    }
  }}],root: fileURLToPath(admin),`);
execFileSync("node", ["--input-type=module"], {input:source,stdio:["pipe","inherit","inherit"]});
JS
}
probe_matching old document-reload
probe_matching wire document-reload
probe_matching wire evaluation
```

同一 0f35e32 版另跑下列檢查，期間僅追加本文。

- `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q tests/modules/matching qa/test_ux_v4_matching.py` 退出 0，11 過，Starlette TestClient 的 httpx 棄用警告一次。合成 M03 驗原鍵重播只留一次評估、收據、稽核與事件。
- `npm --prefix apps/admin run build` 退出 0，tsc 與 Vite 8.3.8 建置 207 模組，主 JS 超過 500 kB 警告。型別允許省略 identity，建置成功不能證明接線。
- `git diff --check origin/dev...HEAD` 退出 0。未改 API、migration、樣式或正式設定，未執行瀏覽器或外部驗收。待 FOUNDATION 接線合併後同步 dev 並重跑正式檢查，再交 Codex 同 SHA 獨審與 CI。

## 正式接線（Claude 接手）

Supervisor 已核准擴充本卡 `write_scopes` 納入 `apps/admin/src/screens/suitabilityMatching.tsx`。接續 PR #160 分支 `codex2/ux5-match-dev-2` head `04d3a9670a6d08ec3e74f339e966f38d316aa2ae`，merge `origin/dev`（merge-base 不變，無共享檔衝突）。核對 `App.tsx:62` 的 `fetcher = useMemo(() => authorizedFetch(identity), [identity])` 與 `App.tsx:178,206` 傳給 `ScreenView`／`Workbench` 的 `identity` 為同一變數，確認 `SuitabilityMatchingScreen` 的 `props.identity` 與 `props.fetcher` 同源，才將前幾輪僅在記憶體 probe 驗證過的接線寫入正式碼：

```diff
-    {canReview && <MatchingScreen fetcher={props.fetcher} />}
+    {canReview && <MatchingScreen fetcher={props.fetcher} identity={props.identity} />}
```

此為 `suitabilityMatching.tsx` 的唯一變更，未動 `SuitabilityScreen`、其他 screens 或共享契約。

### 正式入口全回歸（取代上一輪 0 過、28 敗的未接線結果）

Node 22.23.5，jsdom 來自 `apps/admin/node_modules`（已安裝，非暫存目錄）。

- `node --test tests/modules/matching/*.test.mjs` 退出 0，28 過、0 敗、0 跳過。涵蓋 R1（同鍵換人、跨分頁偏好、撤權、名冊矛盾）、R2（412 比較、未明重播版本下限）及既有 document-reload／evaluation-recovery 全部案例，沿正式 `main.tsx → App → SuitabilityMatchingScreen → MatchingScreen` 路徑，HTTP 為合成回應。
- `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q tests/modules/matching qa/test_ux_v4_matching.py` 退出 0，11 過，Starlette TestClient 的 httpx 棄用警告 1 次（與既有基線一致）。
- `npm --prefix apps/admin run build` 退出 0，`tsc -b` 與 Vite 8.3.8 建置 209 模組成功（+2 模組為 identity 型別關聯，無新依賴），主 JS 超過 500 kB 既有警告。
- `git diff --check origin/dev...HEAD` 退出 0。

未啟動產品服務、真瀏覽器或外部驗收；本 VM 限制照常。母卡 UX5-MATCH 的 UC-03、桌面與合併後外部驗收仍由原卡負責，本輪不代表功能或驗收通過。新候選交 Codex 依 §0.7 同 SHA 獨審，並重跑完整必要 CI；先前 SHA（`0c1ddc1`、`495d499`、`8aa87ab` 等）的任何綠燈不可沿用於本候選。
