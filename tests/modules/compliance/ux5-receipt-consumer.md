# UX5-COMPLIANCE-DEV-5 法遵原鍵收據消費端

接回 [UX5-COMPLIANCE 工作包](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) 的 UC-18-A／B／C 和 S18.1–S18.3。入口為 `#/compliance`，沿用正式素材與制度表單和 `StatePanel`。母卡、母卡候選及外部驗收均未異動。

**本輪法遵 DOM 150／150 通過，零略過。** 其中收據專項 119 例。前端核對原鍵、命令及受理證據後，另讀目前授權物件。版本、歸屬、核決與生效狀態都符合才能解除未知。正式 HTTP 與可信身分投影仍待母卡接通。

## 基準與責任

- 分支 `codex/ux5-compliance-dev-5` 由正常同步的 `origin/dev` 建立，原基準 `2f599ef3cc37bb8b40ea926f97188ac4e1de694f`。接回 #289 後的 merge base 為 `803c4849df6377d85bd72237982c73816184b67b`，保留已發布歷史。
- [DEV-4 #214](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/214) 的 `21af4727eeada451f1601af061d8663889d89f18` 與 base 比對 `longhao_platform/store.py`、`modules/compliance/service.py`、[測試](test_ux5_command_receipts.py)、[紀錄](ux5-command-receipts.md)及[收據契約提案](../../../database/proposals/ux-v5/compliance/command-receipt-contract.md) 五檔均無差異。
- 首輪接回 `90644c8607cff3a3149f3f21bb44103be5f5e9fc`，原工作樹與遠端一致，無追蹤檔修改。Supervisor 已納入兩個舊套件。首輪實作與測試 head `b3db6bf204ca4a3ef3bb15f543ce06a9475bc0a1`。各輪補本文後的完整候選 SHA 見 PR head 及本卡 handoff。
- Owner 為 Codex，提交訊息含 `LLM-Agent: codex`。共用 Git 設定的作者與提交者顯示為 Claude2。保留實際歷史，由 Codex2 依最終候選作者、提交訊息與原生准入核對獨審資格。
- 改動在 [api.ts](../../../apps/admin/src/features/compliance/api.ts)、[forms.tsx](../../../apps/admin/src/features/compliance/forms.tsx)、[Materials.tsx](../../../apps/admin/src/features/compliance/Materials.tsx)、[Policies.tsx](../../../apps/admin/src/features/compliance/Policies.tsx)、[收據專項](ux5-receipt-consumer.test.mjs)、[命令恢復](ux5-command-recovery.test.mjs)、[撤回影響](ux5-withdrawal-impact.test.mjs)與本文。無後端、權限、共享畫面、樣式、鎖檔、migration 或設定變更。

## PR #293 同步共用身分載入修正

[舊候選 `f298bd61a912b7146c3c1201c9e9ffe6511670b7`](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/293) 以 `2f599ef3cc37bb8b40ea926f97188ac4e1de694f` 為基準。Codex2 於 2026-12-20 04:56:22 UTC 通過該版獨審。[run 50582989344](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50582989344) 的資料庫與契約文件工作均通過，[ux5-uat 第 17 步](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50582989344/job/156080041554) 在同一 SHA 的 S08.1 失敗，退出 1。該 job 的 Node 與 DOM 測試 1,402 過、零略過。

| 觸發與依據 | 舊版重現 | 同步及驗證 |
|---|---|---|
| S08.1 首次進入發布清單，模組先就緒，工作身分尚未載入 | [artifact 17348628110](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50582989344/artifacts/17348628110) 的 `delivery/delivery.json` 在 1280 寬記錄 `publication interaction`，2 讀、0 寫，未完成第一步。1440、1600 各 6 讀通過。下述比對證實首筆為匿名 401 | `App.tsx` 先掛載 `screens/research.tsx::PublicationScreen`，`useViewState` 呼叫 `FetchM08Api.listPublications`。`authorizedFetch(null)` 沒有使用者身分。[delivery.mjs 的 visit](../../../tests/e2e/ux5_uat/delivery.mjs) 依 URL 取首個回應並檢查所選身分。採用 [#289](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/289) 已整合的身分等待修正，保留原探測及授權要求 |
| [身分回歸](../analytics/ux5-identity-readiness.test.mjs) 使用正式 App、jsdom 與合成 HTTP | 對原基準及舊候選分別執行下列命令，各 0 過、10 敗、0 略過，退出 1。發布清單等待時實際發出未帶身分的 GET，工作清單等待時顯示錯誤的載入狀態。另在兩版控制回應順序，先取得身分僅 1 筆已授權 GET，延後身分則先匿名、再以所選身分讀取 | 舊候選與 `d4525bf5cbbc57534201f7051b04a41d9986dcd2` 的 `git merge-tree --write-tree HEAD origin/dev` 結果 `e7b2aa61976a0bb16ee7685e75eb15f89ffa740c` 匯出後同案 10 過，退出 0。等待期間零業務請求，取得身分後才讀取，拒讀、重試與換人均覆蓋 |

**首筆回應比對。** 下載上述 zip，`delivery/receipt.json` 的 SHA-256 為 `3135689ac9c16a2eefd7f10ecece2f37942b4b8d0f22a458b2ba7303f2cc41a3`，與日誌一致。用 [run.environment()](../../../tests/e2e/ux5_uat/run.py) 和 FastAPI `TestClient(create_app())` 在行程內匿名 GET `/api/v1/publications?limit=50`，得 `401 AUTHENTICATION_REQUIRED`。依 `observe_http` 組合 method、path、status、body，actor、actor_id、etag 為 null。以 `delivery/delivery-world.json` 的 `http[0].correlation` 對齊 correlation 及 body.correlation_id，`receipt.canonical(record)` 等於 `http[0].sha256` 的 `1e7e90a99a8ef9419ec2d774d82d88d2ee4aee9c32daf4abed1340b5f91d03c9`，退出 0。未啟動服務或瀏覽器。

```bash
set -e -o pipefail
testfile=tests/modules/analytics/ux5-identity-readiness.test.mjs
for ref in 2f599ef3cc37bb8b40ea926f97188ac4e1de694f f298bd61a912b7146c3c1201c9e9ffe6511670b7 HEAD; do
  previous=$(mktemp -d)
  git archive "$ref" apps/admin | tar -x -C "$previous"
  ln -s "$PWD/apps/admin/node_modules" "$previous/apps/admin/node_modules"
  mkdir -p "$previous/tests/modules/analytics"
  git show "3d12389022f686350618fd5f19bc7afb23fd6c5c:$testfile" > "$previous/$testfile"
  code=0
  (cd "$previous" && node --test --test-reporter=spec "$testfile") || code=$?
  echo "$ref exit=$code"
  if [ "$ref" = HEAD ]; then test "$code" = 0; else test "$code" = 1; fi
done
```

`ux5-uat` 直接簽出 PR head。為納入上述修正，於任務分支執行 `git merge origin/dev`，新基準 `803c4849df6377d85bd72237982c73816184b67b`，合併提交 `c1c4fbe259a7ab75391000020d66c7d004f96f58`。合併前後核對八個任務檔案完全相同。後續只補本文，與新基準的 PR 差異仍限原八檔。未自行修改共用 App、測試、後端、權限或工作流程。下表為合併提交的本機檢查，最終候選 SHA 由本卡 handoff 與 PR head 對照。

| 命令與環境 | 結果 |
|---|---|
| 用 `git archive` 匯出合併提交的 `apps/admin` 與下列測試，沿用「第二輪退修與驗證」的相依套件、TypeScript 與 Vite 命令。Node 22.23.5，`node --test --test-concurrency=2 --test-reporter=spec apps/admin/tests/foundation.test.mjs tests/modules/analytics/ux5-identity-readiness.test.mjs tests/modules/{compliance,publication,legendflow_delivery}/ux5-*.test.mjs` | 型別、建置均通過，主檔 `index-CLY3rT7S.js` 有大於 500 kB 提示。326 過、0 敗、0 略過，含法遵 150、foundation 107、身分 10、發布與交付 59。均退出 0 |
| 文末法遵 pytest、DEV-4 互通命令，另用相同 Python 3.12.3 與 pytest 參數執行 `tests/e2e/ux5_uat/test_delivery.py::test_delivery_read_boundary tests/e2e/ux5_uat/test_delivery.py::test_mounted_delivery_app` | 舊候選與合併提交分別為法遵 39 過、S08.1 離線 2 過、DEV-4 記憶體收據與當前投影 11／11，零略過，均退出 0。既有 OpenTelemetry、Starlette 棄用及 Node 實驗性型別轉換提示 |
| 文末契約、文件、公開倉庫及 Git 差異檢查 | 均退出 0。240 個操作、407 個 schema、64 個事件。`git diff --exit-code` 核對 DEV-4 五檔與 `21af4727` 一致，身分修正與 `3d123890` 一致，並核對法遵實作與測試和 `f298bd61` 一致 |
| 同候選獨審、CI 及合併 | 新 SHA 交 Codex2 重新獨審，由 GitHub bus 記錄同版 CI 與合併。上述離線結果未驗 Chrome。查原 HTTP、可信身分投影、共享契約、持久化及整頁營運驗收仍交 UX5-COMPLIANCE，見下文「HTTP 模擬範圍與母卡接回」 |

## PR #293 第三輪退修與驗證

Codex2 於 2026-12-20 04:38:54 UTC 退回 [PR #293](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/293) 的 `701540347eeca5e1a7acfbcd7f4fbb4d6b3ad721`。該版已通過前兩輪回歸。這次檢查的 GET 保有原版次與核決，另有狀態矛盾或新增素材缺租戶。Owner 在舊版建置副本用 `head -217 ux5-receipt-consumer.test.mjs` 的 helper 和首例，接獨審兩組 `node --input-type=module` 探測，各 1 過、3 敗，退出 1。修正版各 4 過，退出 0。六個觸發已收進下表的永久 DOM 案例。

本輪沿用 merge base `2f599ef3cc37bb8b40ea926f97188ac4e1de694f`。修改限於 `api.ts`、`forms.tsx`、`ux5-receipt-consumer.test.mjs` 與本文。實作及測試 head 為 `6d46c9b25322565b7be604a05c10d7abb346dc08`，其後僅補本文。最終交審 SHA 見本卡 handoff 與 PR head。

| 觸發與正式依據 | 舊版重現 | 修正位置與新版行為 | 驗證邊界 |
|---|---|---|---|
| 1. `_policy_decide`、`_propose` 的同一公開版，核准變待審，或未核決變退回 | 原鍵消失，顯示確認，`DocumentLine.canDecide` 或 `canPropose` 再次開放 | `api.ts::consistentPolicyStates` 比對目標文件各版核決、獨立覆核人、時間與生效狀態。`retainsPolicy` 要求同版目標狀態與版數不變。後續退回或提案保留先前核准，新核准才取代原版 | `current lifecycle`、`later lifecycle` 及原有 `current policy target`。授權與服務開關只讀 GET |
| 1. `_submit`、`_decide` 的素材送審變草稿、核准變待審、撤回又變核准且恢復指標 | 三例皆誤確認，`MaterialDetail` 重新開放原動作。另可在同一公開版追加完整核決，或只改 `effective_revision` | `consistentMaterialStates` 依送審、核決序列與生效時間驗證狀態，`retainsMaterial` 核對同版狀態、指標、版數及使用筆數。依 `_revise` 允許另立草稿。後續可合法退回、核准、取代、撤回，撤回替代版不會恢復舊核准 | 兩類物件合計 16 個 GET 矛盾案例皆保留原鍵、無可送表單，重新查詢同一命令可恢復。另 6 個後續狀態正例皆過。原有 8 個表單時序涵蓋退回、追加新版及跨版本保留 |
| 1. 歷史快照本身矛盾，草稿帶送審時間、送審已有退回、制度提案已生效 | 前兩例仍發 GET，第三例清掉原鍵 | `materialRevision`、`policyVersions` 在歷史與目前兩端共用狀態檢查。`completeDecision` 核對核決人與建立者相異，並核對原因、UTC 時間與附件。3 例皆在 GET 前維持未知 | 僅驗既有欄位。後端負責驗證當下角色及鎖內收據 |
| 2. `ComplianceMaterial` 必填 `tenant_id`。CREATE 尚無 `original.owner`，查原後同一 ID、建立者與可信標頭，GET 本文卻缺租戶 | 舊版清鍵並確認。未觀察到跨租戶資料外洩 | `forms.tsx::validRecord` 要求素材具備租戶及建立者。`retainsMaterial` 另比對已由 `completeMaterialHistory` 綁定原身分的租戶、ID 與建立者。缺租戶不確認，合法重查恢復。明確跨租戶沿用 `ComplianceApi.get` 拒絕及 `restrict` 清理，重新載入不顯示舊鍵或內文 | `material ownership` 兩例。身分來自合成 GET 投影。所有新案例各有一次原業務 POST，查原未重送、未重傳附件 |

### 第三輪重跑方式與結果

沿用下一節的暫存匯出、型別、建置及 DOM 命令，將 `git archive` 的舊版改為 `701540347eeca5e1a7acfbcd7f4fbb4d6b3ad721`，將 `pattern` 改為下列值。Node 22.23.5、TypeScript 7.0.2、Vite 8.3.8。DOM 掛載實際 App，只替換 HTTP 與 jsdom 缺少的瀏覽器能力。

```bash
pattern='historical lifecycle|current lifecycle|later lifecycle|material ownership'
node --test --test-reporter=spec --test-name-pattern="$pattern" tests/modules/compliance/ux5-receipt-consumer.test.mjs
```

| 版本及檢查 | 實際結果 |
|---|---|
| `d1aa7c54f7411240edcd298ad2bf1852f202d659` 首批 22 例用舊版建置 | 6 過、16 敗，退出 1。16 例都在保留原鍵斷言失敗 |
| `3d4746b4265c0a3a51650f68188bcd2509630c03` 型別、建置、篩選 `current lifecycle\|later lifecycle\|separate current GET\|current GET missing accepted\|highest authorized version` | 41／41，退出 0。此時獨跑 `material ownership` 仍 1 過、1 敗，缺租戶未修，退出 1 |
| `934788adb52edc834174c7745f270d5890f7c521` 型別、建置、篩選 `material ownership\|denial clears\|changing identity\|cross-tenant\|verified identity\|highest authorized version\|separate current GET` | 24／24，當時完整 DOM 252／252。文末 DEV-4 互通命令 11／11，真實記憶體收據及當前投影通過 adapter 驗證。均退出 0 |
| `934788ad` 與 `origin/dev` 的 `31a95834be9a5292f06addfdc91258c7db8b7ce0` 以 `git merge-tree --write-tree HEAD origin/dev` 取得 `3f8fb571b703c50d88126b0d2046cbe0ba73db8e` | 暫存匯出 `apps/admin`、`tests/modules/compliance`，沿用下節型別及建置命令，執行 `node --test --test-concurrency=2 --test-reporter=spec tests/modules/compliance/ux5-*.test.mjs`。145 過、零略過，退出 0。只驗共用登入流程相容性，未合併分支 |
| `6d46c9b2` 補歷史矛盾、自行核准與替代版撤回，以上相同 27 例對兩版跑 | 舊 `index-CqxmJyYY.js` 7 過、20 敗，退出 1。新 `index-D06uw_6l.js` 27 過、0 敗，退出 0。兩版零略過 |
| `6d46c9b2` 完整 DOM 命令 | 收據 119、命令恢復 15、撤回影響 8、制度適用 8、foundation 107，共 257 過，0 敗、0 略過，退出 0。Vite 提示主 JS 大於 500 kB |
| `934788ad` 啟動文末 Python 3.12.3 的 pytest 命令，之後只補 DOM 與本文 | 法遵 39 過、0 敗、0 略過，退出 0。既有 OpenTelemetry 與 Starlette httpx 棄用警告各一。沿用合成身分、記憶體庫及行程內測試，未改 migration 或啟動服務 |
| `fa8056d54f4882b0e2ee0f4c818fdca37028c8d4` 文末三項 Python 契約、文件、公開倉庫檢查及逐筆 Git 差異檢查 | 均退出 0。240 個操作、407 個 schema、64 個事件，查原 HTTP 尚未登錄。PR 八檔在授權內，DEV-4 五檔與 `21af4727` 無差異 |
| 同版獨審與 CI | 舊候選 [run 50581592521](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50581592521/job/156075734678) 的 `ux5-uat` 在 S08.1 Chrome 發布與會員回執步驟失敗。新候選交 Codex2 獨審，CI 與合併由 GitHub bus 收錄。正式 HTTP、可信身分投影、共享契約、持久化與整頁驗收仍由 UX5-COMPLIANCE 接回，詳見本文「HTTP 模擬範圍與母卡接回」 |

## PR #293 第二輪退修與驗證

Codex2 於 2026-12-20 04:18:07 UTC 退回 [PR #293](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/293) 候選 `84c537d12547a7fcdd7bfc252f66dd5ddd2c6dde`。前輪版本倒退與 UTC 日曆回歸已過。獨審在該版 192 例之外加跑首例和兩個探測，1 過、2 敗。下表保留兩個新觸發條件與 owner 延伸檢查。實作與測試 head 為 `9a0617b234469efc01035cbf4752d3e8af943de9`，其後補本檔。完整交審 SHA 由同卡 handoff 與 PR head 核對。

| 觸發與依據 | 舊候選的正式 App 行為 | 修正位置與重跑結果 | 驗收邊界 |
|---|---|---|---|
| 1. PROPOSE 受理看板 v2，GET 仍是 v2，原文件的 `versions` 卻為空。對照 `service.py::_propose`、`policy_view`、`Policies.tsx::canPropose` | `validRecord` 只核對外層陣列。原鍵消失，「建立制度版本並送審」可再操作。PROPOSE、POLICY_DECIDE 的缺版、錯服務、錯文件、重複文件或版次、錯版號、錯摘要、換提案人及換回執共 18 敗 | `api.ts::policyVersions` 依服務及文件找唯一一列，核對版號位置。`policyHistory` 取歷史末版，`retainsPolicy` 按原位置比對建檔人、時間、重算的凍結摘要及既有核決。18 案皆鎖原鍵、不顯示當前動作或啟用狀態。合法退回及追加新版後，以同一鍵可查回 | `forms.tsx::useCommands.load` 在目前 GET 驗證後再核對取消訊號與 attempt，才可解除未知。歷史權限和服務開關不帶回畫面。制度顯示與動作仍由原 `DocumentLine` 及當前 GET 決定 |
| 2. SUBMIT 送出時與當前物件的內容附件皆為 `id(7)`，歷史附件單獨換成 `id(42)`。提案 §2、`_revise` 及 `_matches_frozen_revision` 說明版次摘要未涵蓋 UUID 與標籤 | 舊版僅比版號及摘要，仍發 GET 並清掉原鍵。SUBMIT、DECIDE 核准、DECIDE 撤回、USE 各換一次 UUID 或標籤，共 8 敗 | `Materials.tsx::verifyResult` 在上述路徑共用 `api.ts::retainsMaterialRevision`，從送出時的指定版次比對附件、建立者、時間與已知核決。新傳附件的 `sameEvidence` 也比對標籤。8 案均不發 GET、保留原鍵，恢復原收據才成功。草稿比較與歷史使用篩選仍用 `sameRevision` | 只核對既有欄位，未重傳或回讀檔案。各案業務 POST 一次，SUBMIT 無上傳，其他三案各上傳一次 |
| 延伸核對同一版次的原始證據。依 `_matches_decision`、`_matches_use` 及 `_submit` | 舊版 12 敗。歷史換建立時間、撤回前的核准標籤或同步替換 USE 兩份核准附件仍被接受。GET 缺新增版、換附件、缺送審時間、丟失核准或撤回、缺少使用紀錄或重複使用 ID 也能解除待查 | 前三例在 GET 前擋下。其餘九例由 `AcceptedReceipt.verifyCurrent` 核對原版、已存在的時間與核決序列、使用紀錄位置及 ID 唯一性。異常維持未知，重查原件可恢復。12 例均過 | 只比對指定版次與已知證據，允許追加新核決或版本。伺服器的鎖內比對與即時授權責任不變 |

### 本輪重現與檢查

Node 22.23.5、Vite 8.3.8。工作樹根目錄執行，沿用預置依賴。以下第一段在暫存目錄用舊候選建置正式 App，載入本輪測試。第二段在任務分支核對同一套 46 例及完整回歸。合成 fetch 邊界見下節「HTTP 模擬範圍與母卡接回」。

```bash
pattern='current policy target|frozen material attachment|current GET missing accepted|original material evidence|separate current GET'
(
  set -e -o pipefail
  previous=$(mktemp -d)
  git archive 84c537d12547a7fcdd7bfc252f66dd5ddd2c6dde apps/admin | tar -x -C "$previous"
  ln -s "$PWD/apps/admin/node_modules" "$previous/apps/admin/node_modules"
  mkdir -p "$previous/tests/modules/compliance"
  cp tests/modules/compliance/ux5-receipt-consumer.test.mjs "$previous/tests/modules/compliance/"
  cd "$previous"
  (cd apps/admin && node_modules/.bin/vite build --configLoader native)
  node --test --test-reporter=spec --test-name-pattern="$pattern" tests/modules/compliance/ux5-receipt-consumer.test.mjs
)
(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null && node_modules/.bin/vite build --configLoader native)
node --test --test-reporter=spec --test-name-pattern="$pattern" tests/modules/compliance/ux5-receipt-consumer.test.mjs
node --test --test-concurrency=2 --test-reporter=spec tests/modules/compliance/ux5-*.test.mjs apps/admin/tests/foundation.test.mjs
```

| 版本與命令 | 實際結果 |
|---|---|
| `083835ab32945a188884ed270ae935c045643b8a` 增補首批回歸，仍用舊候選產品。上述 Node 單檔命令的篩選為 `current policy target\|frozen material attachment` | 26 敗，0 過，退出 1。均在保留原鍵斷言失敗 |
| `9341b2e417f0bb76815346a4c41d2a1afb56775a` 制度，`3c397675ee114ebb70045149aa4dba3d52170835` 素材。各重做型別與建置 | 篩選 `current policy target\|highest authorized version\|failed or stale\|separate current GET\|denial clears\|changing identity` 39／39，`frozen material attachment\|frozen evidence\|separate current GET\|contradictory historical` 31／31。當時完整 DOM 218／218，均退出 0 |
| `28ee36a131b7cb3e11cda9669aff649dcdb817e6` 延伸同一檢查，篩選 `current GET missing accepted\|original material evidence\|separate current GET` | 10 過、10 敗，退出 1。建檔時間、制度原核決與八個合法後續狀態已通過。修正 `9a0617b2` 後 20／20，退出 0 |
| 上列兩次建置與相同 46 例。八個合法後續狀態均保留原版，新內容另立新版 | `84c537d1` 的 `index-COG5217E.js` 8 過、38 敗，退出 1。失敗包含誤觸成功後的清單刷新。`9a0617b2` 的 `index-CqxmJyYY.js` 46 過、0 敗，退出 0。兩次均零略過 |
| `9a0617b2` 型別、建置與完整 DOM | 均退出 0。收據 92、命令恢復 15、制度適用 8、撤回影響 8、foundation 107，共 230 過，0 敗，0 略過。Vite 仍提示主 JS 大於 500 kB |
| `dev` 前進至 `1b9bacc79ac6006367554e972e85e7e1a9e218c6`，共用 App 的身分載入有變。用 `git merge-tree --write-tree` 與 `9a0617b2` 產生 `88486491874dcbfadd98d3ce48e036f1f83d421e`，暫存匯出 `apps/admin`、`tests/modules/compliance` 再做上列型別、建置及法遵 DOM | 123 過，0 敗，0 略過，退出 0。未改分支或共享 App。此樹只供相容性檢查，未合併 |
| `9a0617b2` 沿用文末 Python 3.12.3 的 pytest 命令與擴充的 DEV-4 互通檢查 | 法遵 Python 39 過，0 敗，0 略過，退出 0。既有 OpenTelemetry 與 Starlette httpx 棄用警告。11 筆收據及其當前物件均通過，退出 0 |
| `75ecb14e0d6ff4f3fb2cef82c58fec4e3b22e4bf` 文末契約、文件、公開倉庫及逐筆差異檢查 | 全部退出 0。240 個操作、407 個 schema、64 個事件。DEV-4 五檔與 `21af4727` 無差異。這輪只改 `api.ts`、`forms.tsx`、`Materials.tsx`、收據 DOM 與本文，整個 PR 在八檔授權內 |
| 待驗的同版獨審與 CI | 舊候選 [run 50579784810](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50579784810) 的 `ux5-uat` 在 S08.1、1440 寬的發布互動失敗，退出 1。未在本機啟動瀏覽器或伺服器。新候選由 Codex2 獨審，CI、合併由 GitHub bus 記錄。下列母卡四項接線及營運驗收仍待辦 |

## PR #293 首輪退修與驗證

Codex2 獨審 [PR #293](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/293) 首輪候選 `df805a72d808b1e665b1d8dc71875a748b330344`，於本卡 2026-12-20 03:55:40 UTC 的 reopen 記錄兩項退修。原 76 例都過，另加的兩個 DOM 探測均失敗。本輪只改 `forms.tsx`、`api.ts`、`ux5-receipt-consumer.test.mjs` 與本文。沒有變更畫面設計、共享契約或資料庫。

| 退修情境及依據 | 首輪候選重現 | 本輪修正與正式 App 實測 | 限制 |
|---|---|---|---|
| 1. SUBMIT 已讀撤回 v4，查原受理 v2 後 GET 退至核准 v3。原 `useCommands.load` 只比較 `acceptedVersion` | 原鍵消失且重新開放「記錄 v1 合成使用」。制度切回由 v6 退至 v5 也顯示舊的啟用狀態。CREATE 明細已讀 v2 後，查原仍能退至 v1 | `forms.tsx` 的 `Slot.highestVersion` 按身分綁定的 fetcher 與實際資源路徑隔離。通過資格及物件核對的 GET 或直接命令結果才進入 `observeVersion`。查原 GET 同時須達到歷史公開版及已讀最高版。三個倒退案例均保留原鍵，不提供舊操作。重查撤回 v4、制度 v7、CREATE v2 後可確認。各案業務 POST 一次，附件分別 0、3、1 次 | 僅存工作階段記憶體中的版號，無法判斷從未讀到的較新版本。當下授權及版本競爭仍由後端裁決 |
| 1. 不同物件及撤權後的讀取 | 另一素材 v9 不應擋住 CREATE v1。素材及制度先讀至 v6，收據 401 或查後 GET 403 均須清除前次狀態 | CREATE 查原依收據目標 ID 與明細共用版號。另一 ID 的 v9 不影響它。`forgetAttempts` 於撤權清掉原鍵和最高版，重新授權可讀原本較低版。四種拒絕均不洩漏舊結果。普通 404 保留待查 | 同一身分與資源跨重載、換頁有效。整頁重開、跨分頁仍交母卡 |
| 2. `completeHistory` 採信 JS 自動校正的日期。對照 `service.py::_recorded_at` 與提案 §2 | SUBMIT 的 `updated_at` 與 `submitted_at` 同為 `2026-02-30T10:00:00Z`，或制度核准與生效時間同為四月三十一日，舊版都清掉原鍵 | `api.ts` 的 `recorded` 先限定 UTC 整秒或非零六位微秒，再以整秒往返核對日曆。兩案均保持未知，不發 GET。非閏年二月二十九日、24 時、零年、三位小數及全零小數均拒絕。整秒及閏日 `.000001Z`、`.123456Z` 受理。直接呼叫 Python 函式核對 SUBMIT 的九個輸入亦為六拒三收 | 匹配服務實際輸出的 UTC 字串。收據與目前狀態的跨快照核對仍由 DEV-4 服務負責 |

### 重現命令與退出碼

從本工作樹根目錄執行。Node 22.23.5、Vite 8.3.8、Python 3.12.3。沿用正式 App、jsdom 及下述合成 HTTP。首輪產品搭配 `0feff04d96a0af6ccccc870e5969a87218e20a20` 的七例，3 過、4 敗，退出 1。版本修正 `6fa098653a7c13de503ac404f015f0ba730cdf16` 的三例及時間修正 `cf242e3bc4af5459a1fc8208b1d332ed5254a82f` 的四例分別全過，退出 0。兩次皆重新執行下方型別檢查與建置。

加強隔離測試後，實作及測試 head 為 `ca39fe7eadf5fc0d581e126e4d3083bdc3bb0cb9`。下列第一個建置只從 Git 讀取兩個舊產品檔，產物與直接建置退修候選相同（`index-BALckHNC.js`）。其餘產品檔未變。兩次測試執行同一份 13 例。舊版 8 過、5 敗，退出 1。修正版（`index-COG5217E.js`）13 過、0 敗，退出 0，兩次均零略過。

```bash
(cd apps/admin && node --input-type=module -e '
import {build} from "vite";
import {execFileSync} from "node:child_process";
await build({configLoader:"native", plugins:[{name:"previous-candidate", enforce:"pre", load(id){
  if (/\/src\/features\/compliance\/(api\.ts|forms\.tsx)$/.test(id))
    return execFileSync("git", ["show","df805a72:apps/admin/"+id.slice(process.cwd().length+1)], {encoding:"utf8"});
}}]});')
node --test --test-reporter=spec --test-name-pattern="highest authorized version|receipt UTC timestamps|denial clears" tests/modules/compliance/ux5-receipt-consumer.test.mjs
(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null && node_modules/.bin/vite build --configLoader native)
node --test --test-reporter=spec --test-name-pattern="highest authorized version|receipt UTC timestamps|denial clears" tests/modules/compliance/ux5-receipt-consumer.test.mjs
```

| 本輪檢查 | 執行版本及結果 |
|---|---|
| 上列 TypeScript 與 Vite | `ca39fe7e` 退出 0。Vite 仍提示主 JS 超過 500 kB |
| `node --test --test-concurrency=2 --test-reporter=spec tests/modules/compliance/ux5-*.test.mjs` | `ca39fe7e` 85 過，0 敗，0 略過，退出 0。收據 54、命令恢復 15、撤回影響 8、制度適用 8 |
| `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` 及文末 DEV-4 互通 probe | `cf242e3b` 分別 107／107、11／11，退出 0。之後只補收據測試與本文 |
| 沿用文末 `pytest` 命令執行 `tests/modules/compliance/` 與 `qa/test_ux_v4_compliance.py` | `cf242e3b` 啟動，39 過，0 敗，0 略過，退出 0。既有 OpenTelemetry 和 Starlette httpx 棄用警告各一。未改 Python、資料表或 migration |
| 文末三項契約、文件及公開倉庫檢查，另執行 `git diff --check origin/dev...HEAD` 並逐筆 `git show --format= --check` | `d20eda45ffb0f478c755041fc5dc8583b2c5e0a3` 的三項檢查皆退出 0。240 個操作、407 個 schema、64 個事件，查原 HTTP 仍未登錄。全 PR 八檔均在派工範圍內，差異檢查退出 0 |
| 獨審與 CI | 交接後由 Codex2 和 GitHub bus 核對新候選。首輪證據及下列本機結果均不替代同版獨審、CI、合併與母卡營運驗收 |

## 查原條件和驗收對照

下表的 DOM 指 [ux5-receipt-consumer.test.mjs](ux5-receipt-consumer.test.mjs)。首輪由 owner 自行重現的問題保留如下。新增退修與相鄰版本證據見上節。

| 驗收／觸發 | 程式與正式依據 | 舊版 → 實測 | 缺口 |
|---|---|---|---|
| 只有原鍵的完整受理收據才能解除未知。物件相似或新版均不足 | `useCommands` 的一般重讀只更新當前物件。「查詢原筆」才用 `ComplianceApi.lookupReceipt` 核對命令、事件、歷史證據，再讀當前物件 | 紅燈 `fc66b935d4b1807dcd1229315c74909c7ae1fcc1` 沿用 base 產品碼。DOM 首例 SUBMIT 失聯，只有相符 GET 即丟失原鍵，1 敗、退出 1。修正 `a4f67fba3b3c11625bb267dbba2096a4e325457d` 同案通過、退出 0 | 提案端點由合成 fetch 提供 |
| 七命令原鍵、原本文、原版本、制度換算 | `ActionForm` 送出前保存操作、序列化本文、原鍵、送出時間、原始公開版及資源歸屬。`Draft`、`MaterialDetail`、`DocumentLine` 傳入正式 operation 及歷史結果核對函式。指紋沿用 `store.command_fingerprint`，UTF-8、排序緊湊 JSON，平坦欄位含整數與 null | DOM 的八個表單時序含 DECIDE 核准與撤回。CREATE 以原身分及鍵按 `http.py::_MATERIAL_NAMESPACE` 算 UUIDv5，版本 0。REVISE、SUBMIT、DECIDE、USE 沿原 ID 及 If-Match。PROPOSE、POLICY_DECIDE 以租戶作聚合 ID，原 If-Match 1／2 對應命令 0／1，收據聚合版 1／2，歷史公開版 2／3。11 筆 DEV-4 實例另驗互通 | 指紋核對 canonical command，無 HTTP 原始位元組保存主張 |
| 查詢無重送、無上傳 | `lookupReceipt` 僅向提案操作送唯讀 POST，鍵與本文放 JSON。查詢不附業務 Idempotency-Key／If-Match 或自報 actor／tenant。查後只允許授權 GET | 八例皆核對真實 POST 本文、鍵與版號。編輯原表單、再次觸發 submit、重複查詢後業務寫入仍各 1 次。附件 CREATE／REVISE／DECIDE／USE／POLICY_DECIDE 各 1，SUBMIT 0，PROPOSE 3 | 計數為 fake fetch 邊界。未驗查核 HTTP 路由的資料庫增量 |
| 未實作、異文、錯版、缺證、傳輸或查詢失敗 | 僅 200 且 accepted，命令全欄、原指紋、receipt 同一物件與下一聚合版、replayed、單一 UUID 事件、空歷史權限、`policyHistory` 或 `completeMaterialHistory` 與 `verifyResult` 必須一致 | DOM 測 202／404／405／409／412／422／500／501／503、斷線、壞 JSON、unknown、改鍵／異文／錯人／缺事件等，均保留原鍵。探測 `e886c4ecd621f87b9466eb5005a83310716ed61b` 另發現六種歷史缺證仍啟動 GET。補查版次摘要、建立／送審／決定時間、核准證據及文件唯一性，`0f1ace03bb8c075b6ff368a2de239e11a5f8902c` 全 35 過 | 鎖內跨快照一致性及當下角色仍由服務負責 |
| 換身分、撤權與跨租戶隔離 | `App` 按 identity 建立 fetcher 並切換掛載，`slotFor` 以 fetcher 和資源隔離，查詢有 AbortSignal 和原 attempt 比對。401／403 隱藏並清除暫存，未將憑證、命令或回應寫入瀏覽器儲存 | DOM 測收據及 GET 兩個時點換人、401／403、跨租戶、換頁、舊查詢晚回。探測 `2dc770acb3a91e0f038f20456b1af679eee85841` 發現普通 404 隱藏後清掉待查鍵，1 敗 1 過。實作 head 兩例過，404 後再授權仍鎖原鍵 | 缺本人或租戶的可信來源時維持未知，見下節 |
| 歷史受理與目前動作分離 | adapter 交出重讀路徑、公開版及 `verifyCurrent`。`useCommands` 等原目標的授權 GET 成功、保有受理證據且版本不倒退才解除待查。後續動作與 service gates 只取自 GET。命令 412 的 `Conflict` 仍須主動比較才允許套回文字 | DOM 暫扣 GET，確認沒有可送表單或歷史權限。舊版、缺 allowed_actions、傳輸失敗都未開放。新 GET 才依目前權限顯示提案。原 412 比較、撤權、附件清空回歸皆通過 | 尚無整頁恢復 |
| 同一候選獨審與 CI | 原生 candidate lifecycle | 由 Codex2 獨審，GitHub bus 核對相同候選的 CI 和合併。依本卡及 PR 查實際狀態 | 本機檢查不計入獨審、CI 或母卡驗收 |

## 首輪接回與重現

| 觸發情境 | 依據與修正邊界 | 舊版與修正後結果 |
|---|---|---|
| 舊測試等待「查詢原筆」發 GET，或在內容相似時解鎖 | 舊替身未提供身分投影。命令恢復與撤回影響改按「重新載入」，核對核決、制度、使用、撤回、草稿與送審即使完全相符也仍保留原鍵。補正版直接成功，CREATE 與 SUBMIT 兩筆未知並存。保留 412 比較、明確拒絕與成功案例 | `90644c86` 建置後兩檔合跑 14 過、9 敗、0 略過，退出 1。套用該版本文所附差異並加強斷言後，`77068c50dc14f1fb2cf790455f21d263f6454678` 分檔 15／15 與 8／8，當時全套 68／68，均退出 0 |
| 403 後恢復讀取或舊 GET 在換人後才返回 | 對應 `restrict`、`forgetAttempts` 與 `Materials` 的取消讀取。403 後重新授權不帶舊鍵、理由或附件。換人前先確認實際明細請求已送出，回應晚到不顯示原證據 | 上列 9 敗含兩個撤權案例。撤回延遲案例原本只等載入狀態，已補驗 GET 真的發生。兩套件均實跑通過。另由收據專項區分 404 保留鍵及 401／403 清除暫存 |
| 收據指紋相符，歷史版次缺欄、換文、換通路或換訓練證據 | `completeHistory` 經 `frozenMaterial`、`frozenPolicy` 核對內文摘要及凍結欄位。依 `service.py::_revise`、`_propose` 的欄位重算 `_digest`，包含制度附件與可空回執。DOM 正例使用 Python 服務產出的固定版次摘要 | `77068c50` 以掛載 probe 重現，`d59a0a3f599bdfbc5c41da5f42b42f7721a2b4f3` 固定回歸。下表 frozen evidence 涵蓋五個素材／制度情境及三個 USE 情境，合計 8 敗，退出 1。實作 head 同命令 8 過，退出 0 |
| 使用 ID 被替換或制度引用不完整 | 依 `service.py::_use` 由素材與附件 UUID 重算使用 ID 並查唯一性，核對核准證據。依 `_valid_policy_references` 驗既有服務空引用、其他服務四份不同文件的正整數版號與摘要 | 舊版錯誤進入 GET。修正後錯誤 ID、多餘、缺少、重複、錯版及錯摘要均保留未知，不進 GET。四份齊全者可查回並讀取當下權限，業務命令和附件各一次 |

## HTTP 模擬範圍與母卡接回

1. **正式 HTTP 尚未接通。** jsdom 載入 Vite 建置後的正式 App、路由、身分選單、表單與按鈕。fetch 合成 readiness、dev-identities、素材清單／明細、制度看板、附件登錄、失聯的業務 POST，以及提案 `POST /api/v1/compliance/command-receipts:lookup`。jsdom 補用 Node Web Crypto 與 TextEncoder，新增案例固定 UUID 以核對原 ID。未啟動伺服器。將來由平台 steward 經 authenticator、HR、角色與物件資格接回 `ComplianceService.lookup_command_receipt`，禁止 execute fallback。
2. **共享契約與身分來源待登錄。** 共享 `screens/compliance.tsx` 只給素材 canCreate、給制度 actorId，`PolicyBoard` 未含租戶。合成 adapter 在已授權 GET 的回應提供 `X-Actor-Id`、`X-Tenant-Id`，兩者為本地接線假設，現役 API 未提供。缺兩者時不向提案端點送本文，結果保持未知。未以本地選單、可改的儲存鍵或查回收據自身當作身分證明。請 steward 核定安全身分投影、查核操作、no-store、OpenAPI、catalog 及 RBAC。
3. **持久化待辦。** 只有同一身分工作階段的記憶體 attempt。沿用 DEV-4 的 `InMemoryAtomicStore._receipts`。未改 `0001_domains.sql` 的 `core.idempotency_record`，未驗 PG、RLS、跨程序、保存期限或密鑰治理。
4. **整頁及外部驗收待辦。** 母卡接回整頁／跨分頁恢復與清理、真實身分、1280／1440 瀏覽器、UC-18 全流程、E2E-06／07、通路撤下與申報原件、公司核定及合併後同版驗收。無真客戶、真通路或正式制度變更。

## 首輪可重跑檢查與共用互通 probe

Node 22.23.5、Python 3.12.3，從工作樹根目錄執行。沿用預置依賴。表內測試均已結束，未跳過案例。

| 命令 | 實際結果 |
|---|---|
| `(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null && node_modules/.bin/vite build)` | 退出 0。Vite 8.3.8 提示主 JS 超過 500 kB |
| `node --test --test-concurrency=2 --test-reporter=spec tests/modules/compliance/{ux5-command-recovery,ux5-withdrawal-impact}.test.mjs` | `90644c86` 重現 9 敗，退出 1。修正後以 `node --test --test-reporter=spec` 加上各檔路徑分別執行，15 過及 8 過，退出 0 |
| `node --test --test-reporter=spec --test-name-pattern="frozen evidence" tests/modules/compliance/ux5-receipt-consumer.test.mjs` | 修正前 8 敗，退出 1。修正後 8 過，退出 0 |
| `node --test --test-reporter=spec tests/modules/compliance/ux5-receipt-consumer.test.mjs` | 45 過，退出 0。早期測試直接比較掛載中的 DOM 節點與 null，失敗時輸出耗用大量記憶體，一次中止、一次超時。改驗 fieldset 停用後重跑完成 |
| `node --test --test-concurrency=2 --test-reporter=spec tests/modules/compliance/ux5-*.test.mjs` | 76 過、0 敗、0 略過，退出 0。command-recovery 15／15，withdrawal-impact 8／8，policy-applicability 8／8，收據 45／45 |
| `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs` | 107 過，退出 0 |
| `export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:; "$ORCH_STATUS_ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider --tb=short tests/modules/compliance/ qa/test_ux_v4_compliance.py` | 39 過，退出 0。既有 FastAPI OpenTelemetry 和 Starlette httpx 棄用警告。從 `77068c50` 啟動，之後未改 Python |
| 依次以 `"$ORCH_STATUS_ROOT/.venv/bin/python"` 執行 `scripts/validate_contracts.py`、`scripts/validate_docs.py`、`scripts/check_public_repository.py` | 均退出 0。既有 240 個操作、407 個 schema、64 個事件，未新增查原端點 |
| `git diff --check origin/dev...HEAD`，逐筆 `git show --format= --check` | 退出 0 |

以下 probe 用正式合成命令及記憶體查核產出 11 筆結果。首輪檢查請求、指紋與回傳，第二輪另從同一服務讀出當前物件並執行 `verifyCurrent`。兩輪各 11／11，退出 0。重跑首輪舊程式時略去 `verifyCurrent` 這行。以函式替身連接 HTTP 傳輸及表單回呼。正式表單的各命令內容檢查另由 DOM 專項覆蓋。Node 有實驗性 TypeScript 警告。

```bash
set -o pipefail
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src:tests/modules/compliance LONGHAO_DECISION_SQLITE_PATH=:memory: "$ORCH_STATUS_ROOT/.venv/bin/python" -c '
import json, contextlib
import test_ux5_command_receipts as tests
with contextlib.contextmanager(tests.platform.__wrapped__)() as env:
    service = tests._lookup_service(env[1])
    for actor, op, obj, v, key, payload, _ in tests.committed_commands.__wrapped__(env):
        proof = tests._lookup_record(service, (actor, op, obj, v, key, payload, None))
        assert proof["kind"] == "accepted"
        current = service.policies(actor) if op in (tests.PROPOSE, tests.POLICY_DECIDE) else service.material(actor, obj)
        print(json.dumps([payload, proof, current]))
' | node --experimental-transform-types --input-type=module -e '
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {ComplianceApi} from "./apps/admin/src/features/compliance/api.ts";
const rows = readFileSync(0,"utf8").trim().split("\n").map(line=>JSON.parse(line));
for (const [payload,proof,current] of rows) {
 const c=proof.command;
 const policy=c.aggregate_type==="compliance_policy", create=c.operation==="create_compliance_material";
 const adapter=new ComplianceApi(async (url,init)=>{
   if (!init.method) return Response.json({}, {headers:{"X-Tenant-Id":c.tenant_id,"X-Actor-Id":c.actor_id}});
   assert.equal(url,"/api/v1/compliance/command-receipts:lookup");
   assert.deepEqual(JSON.parse(init.body),{operation:c.operation,aggregate_id:c.aggregate_id,expected_version:c.expected_version,idempotency_key:c.idempotency_key,payload});
   return Response.json(proof);
 });
 await adapter.get(policy?"/policies":"/materials");
 const result=await adapter.lookupReceipt({principal:adapter.principal,operation:c.operation,body:JSON.stringify(payload),key:c.idempotency_key,version:create?undefined:c.expected_version+Number(policy),materialId:create||policy?undefined:c.aggregate_id},(view,actor)=>actor===c.actor_id&&view.version===proof.result.version,new AbortController().signal);
 assert.equal(result.kind,"accepted");
 assert.equal(await result.verifyCurrent(current), true);
 console.log(c.operation,payload.decision??"",result.version);
}
assert.equal(rows.length,11);
'
```
