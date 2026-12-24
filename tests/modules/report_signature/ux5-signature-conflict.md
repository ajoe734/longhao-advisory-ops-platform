# UX5-RESEARCH-DEV-3｜簽署確認遇到版本衝突

接回 [UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md) 的 W04、UC-07、S07.1。這次只修 [SignatureConfirmation](../../../apps/admin/src/features/report_signature/SignatureConfirmation.tsx) 收到衝突或過期狀態時的操作。其他兩個變更檔為 [DOM 測試](ux5-signature-conflict.test.mjs) 和本紀錄。

## 版本與分工

- 分支 `codex/ux5-research-dev-3` 從 `origin/dev` 的 `2d305970c18a23a4fa2324019aa657b93ac8274e` 開始。`git merge-base --is-ancestor 54f8fc9470d5d55bcf98e7c13d3c127e483bc2bc origin/dev` 退出 0，包含 [DEV-2](ux5-signature-request-recovery.md)。開工時沒有同名遠端分支或 PR。查過元件歷史與既有測試，原判斷仍只排除 stale。
- 首次交審，無前輪退修。Supervisor 提供原始碼線索，本輪由 Codex 執行修前重現。原生派工已計入 Codex 一槽，核對執行中與審查中工作的寫入範圍，三檔沒有其他寫入者。Antigravity2 只作同候選獨審，母卡及其候選未動。
- 修前只加單例測試的提交為 `cdc0e8b416326b7f9449f655637cb9fd94eccddc`。初修為 `4c93c2d153e4e2c9e214ce49eddaec1203906e54`。擴充至 12 例的提交為 `0381ac773c3c1bcf791b54a8b3598defc2a68a69`。
- 產品與 14 例測試定版為 `c2f28e203f2d9a113c00eeddce3f86d2caecdb2c`。其後僅新增本檔。完整交審 head 記於 PR 與 Supervisor 的 `CANDIDATE_SHA`，須與本機、遠端分支及 PR head 相同。

## 實作與契約

[types.ts](../../../apps/admin/src/features/report_signature/types.ts) 的 `ViewState<ReportVersion>` 允許 conflict 和 stale 攜帶舊資料。[failedState](../../../apps/admin/src/features/report_signature/viewState.ts) 收到 412、舊值與 current_version 時保留舊值。因此原本的 ready_to_sign、allowed_actions 和 qualified 仍可能同時成立。現在 `mustReload` 先排除非 ready 或仍落後的資料，再核對報告狀態、後端允許的 request_analyst_signature 與簽署者資格。`missingReason` 同時控制可見說明、按鈕的 title、aria-describedby、disabled 和是否綁定 onConfirmSign。

同一次掛載內，`recheck` 保留租戶、報告、版本 ID 和需要追上的資料版本。依 [report.report_version](../../../database/migrations/0001_domains.sql) 與 [ReportVersion](../../../api/openapi.yaml)，currentVersion 對照同一資源的整數 version，畫面版次 version_number 另計。重載經過 loading、錯誤或再次過期時仍保留已知門檻。同報告取得可簽的 ready 後，用有標籤的勾選欄要求本人重新檢視，再由原按鈕單獨確認。換讀取結果、憑證、資格或顯示身分都清除勾選。一般初次 ready 維持原操作。

沿用 [SignScreen](../../../apps/admin/src/screens/research.tsx) 傳入的 state、signer、onReload 和無參數 onConfirmSign。重載只呼叫 onReload。後端 [M07 service](../../../apps/api/src/modules/report_signature/service.py) 的 _version_actions 與 request_analyst_signature 仍負責角色、租戶、版本與資格檢查。未改 API、事件、權限、資料表、樣式、lockfile 或外部專案，無 migration 或資料回滾需求。

## 逐項證據

下表的 DOM 編號依定版測試順序。只有第 1 例用相同測試在修前及初修各跑一次。其餘均為修後回歸。

| 觸發與驗收 | 正式程式位置 | 修前與修後結果 | 檢查及限制 |
| --- | --- | --- | --- |
| 412 保留可簽資料 | failedState、SignatureConfirmation | version 4、currentVersion 5、已確認資格，按一次原本 disabled=false、sign=1、reload=0。初修及定版 disabled=true、sign=0、reload=0 | A 第 1 例，合成回呼 |
| 衝突與過期時滑鼠、Enter、空白鍵 | mustReload、allowed、onClick | 原已聚焦按鈕轉為停用，簽署 0 次。alert 或 status 提示原因、重載與重新檢視。按重載只增加一次 reload | A 第 2–3 例，JSDOM |
| 重載失敗、持續衝突 | error、recheck、onReload | loading 與 503 無簽署入口。重試後 412 要求版本 6，再經 stale 與版本 5 的 ready，仍阻擋。4 次重載、0 次簽署 | A 第 4 例，父層結果由測試傳入 |
| 取得新版後重新檢視 | showReview、reviewed | 檢查新雜湊、文案和受眾。未勾選或取消勾選均阻擋，勾選本身不送出，再按確認才有 1 次回呼。換憑證、換內容、再衝突皆不沿用確認 | A 第 5–7 例，沒有呼叫供應商 |
| 無權、資格未確認、覆核不足及處理中 | blockedReason、各狀態提前返回 | 初次與重載後均不能勾選繞過。denied、processing、loading、empty 不殘留預覽或可用操作 | A 第 8–9 例，B、C 回歸 |
| 同報告新版、其他報告、正常 ready | recheck 的歸屬、原確認按鈕 | 新版本 ID 獨立計版，仍需重新檢視。其他報告不繼承要求。正常滑鼠、Enter、空白鍵各別操作各回呼 1 次 | A 第 10–14 例 |
| 必要 CI 與獨審 | PR head 與 candidate lifecycle | 交審時待同 SHA 的 Antigravity2 結論及 GitHub CI | 由既有流程記錄，未自行核准或合併 |

## 可重跑檢查

Node 22.23.5、npm 10.9.9、React 19.3.1、jsdom 26.1.0、Vite 8.3.8、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。從隔離工作樹根目錄執行。已移除本工作樹指向共用 node_modules 的連結，未更動連結目標。[admin 安裝規範](../../../apps/admin/README.md) 採 package.json 精確固定版本，庫內無審定 lockfile。第一行安裝退出 0，第二行核對直接相依退出 0。

```sh
npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false
npm ls --prefix apps/admin --depth=0
node --test tests/modules/report_signature/ux5-signature-conflict.test.mjs
node --test tests/modules/report_signature/ux5-signature-request-recovery.test.mjs
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q tests/modules/report_signature --tb=short -rs
npm --prefix apps/admin run typecheck
npm --prefix apps/admin run build
git diff --check 2d305970c18a23a4fa2324019aa657b93ac8274e HEAD
python3 scripts/check_public_repository.py
```

| 命令 | 執行版本 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: | ---: |
| A 衝突 DOM | 修前 cdc0e8b4 | 1 | 0 | 1 | 0 |
| A 衝突 DOM | 初修 4c93c2d1 | 0 | 1 | 0 | 0 |
| A 衝突 DOM | 擴充 0381ac77 | 0 | 12 | 0 | 0 |
| A 衝突 DOM | 定版 c2f28e20 | 0 | 14 | 0 | 0 |
| B 簽署請求恢復 Node | 定版 c2f28e20 | 0 | 12 | 0 | 0 |
| C report_signature pytest | 定版 c2f28e20 | 0 | 56 | 0 | 0 |

定版共 82 過、0 敗、0 略過。typecheck、admin build、diff --check 和公開儲存庫檢查均退出 0。Vite 建置 220 個模組，主 JS 916.85 kB，超過 500 kB 提示門檻。A 用本工作樹的 Vite 載入正式 M07 匯出，以 React DOM 掛載。JSDOM 不會自動把按鍵轉成 click，測試送 keydown、keyup 和 detail=0 的啟用事件，並以正常 ready 的回呼計數核對。僅合成 props、錯誤與回呼，未呼叫真實簽署或發布服務。

## 母卡仍需接回

`SignScreen` 的讀取失敗呼叫 m07Failed 時未傳 previous，簽署失敗另走 setError。此測試只證明正式元件收到指定狀態時的行為，沒有驗證該畫面的端到端 412 路徑。重新檢視的勾選只在元件掛載期間有效。它不會固定送簽快照或驗證資格。

W03–W05 仍需在 research.tsx 寫入範圍衝突解除後，處理 credentialId 非空即顯示 qualified、sign 確認後重新 GET 並代換 ETag／摘要／覆核名單、整包差異與原筆待查接線。BIZ-SIG-01 正式身分、簽署方式與供應商設定仍待核定。未執行本機伺服器、瀏覽器、PostgreSQL、正式簽署、發布或母卡外部驗收。
