# UX5 持續開發預覽部署與驗證證據

> **範圍**：本文件只記錄 `DEV-FIX-DB0EC92C33C82A0F` 的回環開發預覽。預覽使用 `development` 模式、合成身分與假供應者。它不代表 `UX5-UAT` 的正式驗收、7 條 E2E、89 條子流程、60 個畫面、完整 CI 或真實外部整合通過。
>
> **目前狀態（2026-12-31T00:42Z）**：`http://127.0.0.1:8181/admin/` 持續存活，版本為 `ba92e17602bb4f66f6f757eb70810345b0fa29fb`；`2026-12-31T00:40:30–00:40:41Z` 唯讀重驗 `verify`、`live`、`stop` 檢查模式與恢復探針全數通過（`PID=282785`、`InvocationID=a52e7ee50c304b20b9ff7eddf63b6157`、`NRestarts=0`）。驗收 1、2、4 經 `Codex` 第三輪獨審核實。驗收 5 恢復檢查缺口已修正並重驗探針（§6.1）。驗收 3 已由 GitHub 代管 Chrome run [`52872320500`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52872320500) 取得 `S00.2`、`S05.1`、`S14.1` 去敏 HAR、Console、截圖共 9 件原件並離線嚴格校驗通過（§4）；**runner 與 VM `127.0.0.1:8181` 為不同執行個體**，兩者僅透過同一 `product_sha`、936 個來源檔及位元組相同的 `index.html`/CSS/JS 摘要比對關聯，不宣稱直接連過 VM `8181`。待 `Codex` 複審全部五項驗收。

## 1. 任務與目前部署

| 欄位 | 內容 |
| --- | --- |
| Task ID／審查者 | `DEV-FIX-DB0EC92C33C82A0F`／`Codex` |
| 作者 | 原作者 `Antigravity2`（`be80cb28`、`a5737db3`、`931dcaa8`、`ad628a0d`），由 `Claude` 接回至 `bfcfa6c7`，再由 `Antigravity2` 接手完成代管 Chrome 收證工具與證據（`ad45e259` 及本提交），提交歷史全部保留 |
| PR | [#751](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/751)，分支 `antigravity2/dev-fix-db0ec92c33c82a0f` |
| 原卡 | `UX5-UAT`。原卡保留 `operational_acceptance_sha`、`ux_v5_acceptance_report`、7 條 E2E、89 條子流程、60 畫面與負向防重驗收，本卡不改它 |
| 部署版本 | `ba92e17602bb4f66f6f757eb70810345b0fa29fb`（啟動時的最新 `origin/dev`；2026-12-30T22:19Z 重查仍是最新） |
| 入口 | `http://127.0.0.1:8181/admin/`，只監聽回環位址 |
| 從外部瀏覽 | `ssh -N -L 8181:127.0.0.1:8181 <user>@hsinping-system-dev`，再開同一網址 |
| 發布目錄 | `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-ba92e17602bb4f66f6f757eb70810345b0fa29fb` |
| 執行期目錄 | 同名加 `-runtime`：日誌 `logs/ux5-dev-preview.log`，狀態 `state/` |
| 服務 | `longhao-ux5-dev-preview-ba92e176.service`（systemd user 暫態 unit） |
| 啟動 | 2026-12-31 05:28:29 CST，由操作端在使用者同意後執行（本卡 2026-12-30T21:35Z 紀錄）。本輪沒有啟停或重部署 |
| 啟動實例 | `InvocationID=a52e7ee50c304b20b9ff7eddf63b6157`、`MainPID=282785`、`NRestarts=0` |

舊的 `longhao-ux5-dev-preview.service`（`8180`，版本 `8bba80d0`）目錄已被回收，`/admin/` 仍回 `500`。**請勿使用 8180**。它與 `5173`、`8080` 都沒有更動，是否停用 8180 由使用者決定。

## 2. 來源與成品核對

全部以唯讀方式執行，沒有寫入運行中目錄。

| 項目 | 結果 |
| --- | --- |
| 封裝範圍 | `apps/api`、`apps/admin`、`workers`、`project/module-manifest.json`、`events`、`api` |
| 來源檔 | 936 個，路徑與 SHA-256 和 `git archive ba92e176…` 全部相同 |
| 前端成品 | `apps/admin/dist` 4 個檔，`index.html` 引用的 JS、CSS 都存在 |
| 多餘或缺少的檔 | 0。發布目錄共 940 個檔 |
| symlink、`.git`、`.pyc`、`node_modules`、`.local` | 0 |
| Git worktree | 未註冊，不在 `.artifacts/worktrees/auto/` 下，worker 結束時的 worktree 回收不會列到它 |
| 逐檔清單 | 附錄 B，SHA-256 `75577c91467de8bcaf027fecc561108dfa9be7f65fda415fb7cf4f5cc5dc4fb8` |

| 成品（`apps/admin/dist/`） | 大小 | SHA-256 |
| --- | ---: | --- |
| `index.html` | 481 | `d6fe06c938402024987c549373a41445061f18b84a91605d21b37e121ac591e4` |
| `assets/index-C_h7sKW3.css` | 50,157 | `7bc27303656c543d0088a0e75bba0f6df38e360f879ec56f105fdcf46f6ccdee` |
| `assets/index-DkeVC8xu.js` | 1,724,156 | `18ab3d027d2f1572abb092ff02446bc2850fb314d724ceff487179a70cce2565` |
| `assets/index-DkeVC8xu.js.map` | 5,273,502 | `cfc30cbc3658751630c5a6d7de3794186bc5fa0f33ad54ad65f340d87e57d87c` |

**成品與來源同版的依據**：在 `/tmp` 以同一 SHA 另行建置一次（Node `22.23.5`、npm `10.9.9`）。`index.html`、CSS、JS 的 SHA-256 與運行中成品相同。`.map` 不同，逐欄比對後只有 `sources` 內 10 筆 `node_modules` 路徑的前綴不同，`mappings` 與 `sourcesContent` 相同。

**清單尚未安裝**：運行中發布目錄沒有 `RELEASE_MANIFEST.json`，清單只保存在本文件附錄 B。因此不能從發布目錄本身讀到清單，核對時必須使用本文件與上面的固定摘要。

## 3. 服務與 API 實測

執行時間 2026-12-30T22:19Z，約為服務啟動後 51 分鐘。啟動命令已結束，服務的父程序是 systemd user manager。命令為附錄 A 的 `live`，退出碼 0，只送 `GET`。

| 核對 | 結果 |
| --- | --- |
| 服務歸屬 | unit 為 `active/running`，`8181` 的監聽 PID 等於 `MainPID` 282785 |
| 來源與日誌 | `cwd` 是發布目錄，`fd/1` 是執行期日誌，兩者都沒有 `(deleted)` |
| 實際載入版本 | 服務回應的 `/openapi.json`（342 條路徑）與用發布包原始碼在另一行程產生的內容相同 |
| `/admin` | `307`，轉到 `/admin/` |
| `/admin/`、`/admin/index.html` | `200`，內容與清單相同 |
| CSS、JS、`.map` | 皆 `200`，內容與清單相同 |
| `/health/live` | `200`，`alive` |
| `/health/ready` | `200`，`ready`、`development`、`synthetic`、`14/14` 模組、**83** 個事件契約、`release_gate_passed=true` |

| 合成 API（`GET`） | 身分 | 結果 |
| --- | --- | --- |
| `/api/v1/customers?limit=50` | `cms-operator` | `200`，含合成客戶甲、乙 |
| `/api/v1/customers/<甲>/360` | `cms-operator` | `200` |
| `/api/v1/research-candidates?limit=50` | `analyst` | `200`，1 筆 |
| `/api/v1/decision-cases` | `analyst` | `200`，2 筆 |
| `/api/v1/service-cases?limit=25&queue=support` | `service-agent` | `200`，2 筆 |
| `/api/v1/service-schedule?limit=25&view=unscheduled` | `service-agent` | `200`，0 筆。示範資料沒有到期義務，畫面應顯示空清單 |
| `/internal/platform/modules` | `platform-admin` | `200` |
| `/internal/platform/modules` | `sales` | `403`，預期拒絕 |
| `/api/v1/customers?limit=50` | 未登入 | `401`，預期拒絕 |

啟動日誌的示範資料摘要：`requests=94`、`relayed_events=41`、`failures=0`。合成客戶甲的 ID 是 `b3b7a824-b7f2-4a32-b755-dd76fab04da1`。業務資料存在記憶體，服務重啟後會重新播種，ID 會改變。

**沒有讀取程序環境**：舊版 §6.3、§6.5 的腳本會讀 `/proc/<pid>/environ` 全文，已移除。路徑設定改由 unit 定義中列名的 `PYTHONPATH`、`LONGHAO_*` 路徑欄位與 `XDG_STATE_HOME` 核對，都指向上述發布目錄與執行期目錄。

**2026-12-31T00:40:30–00:40:41Z 唯讀重驗**（`Antigravity2`，附錄 A `preview.py` SHA-256 `f79240775b7a27b9ea87f88215328c1ab8ea07788839821ef76800cb2e381104`，未啟停任何服務）：`verify` 退出碼 0（`source=936 dist=4 referenced=2 symlinks=0`），`live` 退出碼 0（`PID=282785`、`InvocationID=a52e7ee50c304b20b9ff7eddf63b6157`、`NRestarts=0`、`openapi equals package source: paths=342`、客戶甲 `b3b7a824-b7f2-4a32-b755-dd76fab04da1` 360/候選 1/決策 2/客服 2/履約 0/管理員 modules `200`/`sales` `403`/未登入 `401`），`stop` 檢查模式（無 `--execute`）退出碼 0，`5173`（`4698`）、`8080`（`4672`）、`8180`（`2721536`）均未變。

## 4. 真實瀏覽器（驗收 3，已由 GitHub 代管 Chrome 取得 9 件原件並離線嚴格校驗；runner ≠ VM `8181`）

### 4.1 執行邊界與版本分列

| 欄位 | 值 |
| --- | --- |
| **產品版本（`product_sha`）** | `ba92e17602bb4f66f6f757eb70810345b0fa29fb`（與 VM `127.0.0.1:8181` 固定部署版相同；`product_tree=c3534f91519a8fc6fa4a8139d2de7ef2ec69d132`） |
| **工具版本（`tool_sha`）** | `ad45e25956d32f37ab88cd6f330c1396e77f1375`（`C1`；`tool_tree=9a2f38e16b7633d4f5fe3aad0a0da3275a96dc79`；本文件提交 `C2` 未更動四支工具／工作流檔） |
| **四支工具／工作流檔清單摘要** | `tool_files_sha256=c0da032caf2e43ceab856d836f21bda1bace254ed29188241164eb9db1e73cc6` |
| **GitHub Actions Run** | [`52872320500`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52872320500)，attempt `1`（`run_id=52872320500-1`，`workflow=.github/workflows/ux5-dev-preview-browser.yml`，結論 `success`，耗時 `1m5s`） |
| **Artifact 名稱與本機交付區** | `ux5-dev-preview-browser-52872320500-1` → 主庫 `.artifacts/ux5-dev-preview-browser-ba92e176/`（不提交進 Git） |
| **Receipt 與 Console 摘要** | `evidence/receipt.json` SHA-256 `3239617eb5363b9aedbf85ce22a400d025ef64ca2b9ee21f9e8bb4441549f458`；`console.txt` SHA-256 `52bd336ec1ef39b040d720bbddc84088b6920ad728863d60ff621abffa151edc` |
| **執行個體邊界** | `same_instance_as_vm_8181=false`、`direct_vm_8181_verification=false`。runner 啟動獨立回環 `http://127.0.0.1:43037`（`ubuntu-24.04`，Google Chrome `158.0.8127.88`，視窗 `1440x900`，`zh-TW`，`Asia/Taipei`，已安裝 `Noto Sans CJK TC`），**不是直接連線 VM `127.0.0.1:8181`** |
| **與 VM `8181` 的版本與資產比對** | 附錄 B 清單 SHA-256 `75577c91467de8bcaf027fecc561108dfa9be7f65fda415fb7cf4f5cc5dc4fb8`；`936/936` 來源檔與 `git archive ba92e176…` 相同（`source_mismatches=0`）；`index.html`、`index-C_h7sKW3.css`、`index-DkeVC8xu.js` 在 VM `8181`、runner 建置成品、runner HTTP 回應三方 SHA-256 **位元組完全相同**（`.map` 因建置目錄前綴不同：VM `cfc30cbc…`、runner `2ce153f124273d2dfd1dd6cdff184fffde6f07675c3321f1a7f8f9fdc0362261`） |
| **runner 預檢、播種與負例** | `/health/live` `200`、`/health/ready` `200`（`development`/`synthetic`/`14/14`/`83` events/`release_gate_passed=true`）、`/admin` `307` → `/admin/`；`--seed demo` `requests=94`、`relayed_events=41`、`failures=0`（客戶甲 `eea751a7-8c1f-4fc1-97fa-59598aee33f9`）；`platform-admin` modules `200`、`sales` modules `403`、未登入 customers `401` |
| **離線嚴格負例驗證** | `tools/ux5-dev-preview-browser/test_receipt.py` 共 `19/19` 通過（含缺畫面/重複畫面、symlink/竄改摘要、壞 PNG/空白圖/錯寬度、未去敏 HAR、外部來源、錯 JS 資產、非 favicon HTTP 4xx、未分列 favicon 404、路由/API/筆數不符、`console.error`/`pageerror`、負向授權退化、seed/契約退化、冒稱同一執行個體等）。本機 `run_preview.py verify` 對下載原件退出碼 `0` |

### 4.2 其他歷史紀錄（不作本輪瀏覽器原件）

| 來源 | 內容 | 可否作為驗收原件 |
| --- | --- | --- |
| 操作端 2026-12-30T21:35Z 紀錄 | 從 Windows 經 SSH 轉送開啟 S00.1、S00.2（合成客戶**乙**）、S05.1（2 筆待處理）、S14.1（合法空清單），API 皆 `200`。唯一的 `403` 來自在客戶頁切換成分析師身分 | 否。操作端摘要未保存 Network、Console 原件 |
| VM `8181` HTTP 核對（§3） | 三個畫面使用的 API 與全部靜態資源皆 `200` | 否。僅證明 VM `8181` 服務與資產，不含瀏覽器載入與導覽 |

### 4.3 三畫面操作步驟與通過條件

每個畫面以全新隔離瀏覽器 context（`serviceWorkers: "block"`，無快取）直接開啟對應起始網址，避免頁面內切換身分產生非預期 `403`。

| 畫面 | 起始網址（接在 `<origin>/admin/` 後） | 操作 | 應到達與應有請求 | 原始碼（`apps/admin/src/`） |
| --- | --- | --- | --- | --- |
| S00.2 客戶 360 | `?as=cms-operator#/customers` | 按合成客戶**甲**列的「開啟」 | `#/customers/<甲>`，`GET /api/v1/customers/<甲>/360` | `features/customer_identity_application/CustomerSearch.tsx:46`、`screens/onboarding.tsx:69–78` |
| S05.1 決策收件 | `?as=analyst#/research/candidates` | 按「投資決策事件佇列」 | `#/research/candidates/decision-inbox`，`GET /api/v1/decision-cases?…`，2 筆 | `screens/research.tsx:122–134`、`features/decision/api.ts:219–225` |
| S14.1 履約日程 | `?as=service-agent#/support` | 按「履約日程」 | 網址不變，`GET /api/v1/service-schedule?limit=25&view=unscheduled`，顯示「目前沒有待安排的到期義務」 | `screens/serviceWorkspace.tsx:24–37`、`features/service/ServiceSchedule.tsx:25–45,63–74` |

通過條件（全由 `tools/ux5-dev-preview-browser/run_preview.py verify` 強制檢查）：

1. HAR 內 JS 是 `index-DkeVC8xu.js`、CSS 是 `index-C_h7sKW3.css`，且不含未去敏 `Authorization`、`Cookie`、`Set-Cookie`、`postData` 或外部來源請求。
2. 上表請求均為 `200`，無失敗的必要資源或非 favicon 的 API `4xx`、`5xx`。
3. Console 無未捕捉例外、`pageerror`、`requestfailed` 或阻斷使用的 `error`。

### 4.4 原件索引（主庫 `.artifacts/ux5-dev-preview-browser-ba92e176/evidence/`）

| 畫面 | 原件與 SHA-256 | 時間與瀏覽器版本 | 載入資產 | 實際請求與狀態碼（HAR 7/7 皆 `200`） | 畫面狀態 | 錯誤判讀 |
| --- | --- | --- | --- | --- | --- | --- |
| `S00.2` | `S00.2.har`（21,650 B）`46101d308e5324c622188916b1db6a414a2c294e2fd9f580c93fee67f0e903bc`<br>`S00.2.console.txt`（300 B）`ec2682d3e772383ddeaff3a5ba5ebbd6dc980846d6719a037a50d5e17620b150`<br>`S00.2.png`（142,402 B）`5bfdd744a0878e9dbffb0484943ceeb3f6d84ab16cec3608c78c76c19ec86b9d` | `2026-12-31T00:41:19.210Z–19.894Z`<br>Google Chrome `158.0.8127.88`（`1440x900`） | `index-DkeVC8xu.js`<br>`index-C_h7sKW3.css` | `/admin/?as=cms-operator` `200`、JS/CSS `200`、`dev-identities` `200`、`/health/ready` `200`、`/api/v1/customers?limit=50` `200`、`/api/v1/customers/eea751a7-8c1f-4fc1-97fa-59598aee33f9/360` `200` | `#/customers/eea751a7-…`；顯示 `UI-02 · M01 Customer 360`、`合成客戶甲` 版本 8 與契約與權益 `effective` 摘要（繁中字型完整） | `blocking_console_errors=0`、`pageerrors=0`、`request_failures=0`、無外部請求、無 `4xx/5xx` |
| `S05.1` | `S05.1.har`（21,484 B）`5c15727073df42515b93f8b9d829504c8d53bcdfd428fd04a82a49fcab6ec67f`<br>`S05.1.console.txt`（300 B）`ce6515af980173f1eb1b61fd25e96caec46d8737c036fc340bba6b00430fd78d`<br>`S05.1.png`（153,278 B）`6d2ef89ad38f3fa8ca75e8e2a3af4638ba08ec13edccf0f538c1433198e91753` | `2026-12-31T00:41:19.895Z–20.402Z`<br>Google Chrome `158.0.8127.88`（`1440x900`） | `index-DkeVC8xu.js`<br>`index-C_h7sKW3.css` | `/admin/?as=analyst` `200`、JS/CSS `200`、`dev-identities` `200`、`/health/ready` `200`、`/api/v1/research-candidates?limit=50` `200`、`/api/v1/decision-cases?` `200` | `#/research/candidates/decision-inbox`；顯示 `決策收件與事件工作頁`、`待分析師處理 2` 與 2 列決策事件（`2317` 會員專屬、`2330` 模型組合） | `blocking_console_errors=0`、`pageerrors=0`、`request_failures=0`、無外部請求、無 `4xx/5xx` |
| `S14.1` | `S14.1.har`（21,860 B）`99e85ac5db738b46b294237ee475e623373be028b93e6b1a265bfe5e193f5990`<br>`S14.1.console.txt`（300 B）`d4c86543547a32cbb1ee53de31249916cac6cbf8ef523e34ffa9edb03ef0832b`<br>`S14.1.png`（91,565 B）`fbb81c4695ecc88ba05f88a6334744736afe25cb5f2263a456b038910a9a32d7` | `2026-12-31T00:41:20.403Z–20.878Z`<br>Google Chrome `158.0.8127.88`（`1440x900`） | `index-DkeVC8xu.js`<br>`index-C_h7sKW3.css` | `/admin/?as=service-agent` `200`、JS/CSS `200`、`dev-identities` `200`、`/health/ready` `200`、`/api/v1/service-cases?limit=25&queue=support` `200`、`/api/v1/service-schedule?limit=25&view=unscheduled` `200` | `#/support`（網址不變）；「履約日程」「待安排」皆選取，顯示 `共 0 筆`、`目前沒有待安排的到期義務`（`source_state=complete`）與安全執行模式 | `blocking_console_errors=0`、`pageerrors=0`、`request_failures=0`、無外部請求、無 `4xx/5xx` |
| `/favicon.ico`（分列） | 不另存原件 | 同上 | — | 直接探測 `GET /favicon.ico` 回 `404`（與 VM `8181` 相同） | 瀏覽器三次載入均**未**請求 `/favicon.ico`（`favicon_requested=false`、`favicon_status=none`） | 非阻斷；`index.html` 未宣告圖示，分列記錄 |

**離線重驗指令**：

```bash
DEST="/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/ux5-dev-preview-browser-ba92e176"
DIGEST=$(sed -n 's/^Receipt SHA256 \([a-f0-9]\{64\}\)\r\{0,1\}$/\1/p' "$DEST/console.txt")
python3 -B tools/ux5-dev-preview-browser/run_preview.py verify \
  --dir "$DEST/evidence" \
  --product-sha ba92e17602bb4f66f6f757eb70810345b0fa29fb \
  --tool-sha ad45e25956d32f37ab88cd6f330c1396e77f1375 \
  --run-id "52872320500-1" --channel chrome \
  --receipt-sha256 "$DIGEST" --vm-doc evidence/ux5-dev-preview.md
```

**限制**：若後續審查或外部操作者要求必須從 Windows 瀏覽器經 SSH 轉送直接對 VM `127.0.0.1:8181` 另行匯出 HAR，本節原件不得冒充該直連收據（見 §8）。

## 5. 退修項目與驗收對照

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 第一、二輪退修：無法瀏覽、版本無從核實 | 發布包與 unit 定義（§1–§3、附錄 A/B） | `8180` 目錄被回收，`/admin/` `500`、資產 `404`（連續兩輪）→ `8181` 改用不受回收的發布目錄，入口與資產 `200` 且摘要相符 | `2026-12-30T23:19–23:20Z` `Codex` 核實；`2026-12-31T00:40:30–41Z` `Antigravity2` 唯讀重驗 `verify`/`live` exit `0`（`preview.py` `f7924077…`） | 無 |
| 第二輪退修：切換與恢復程序的缺口 | 附錄 A `preview.py`（未變更） | 固定摘要未比對、停止失敗被忽略、端點漏查 → 由附錄 A 單一工具處理，任一步不符即停 | `2026-12-31T00:40Z` `stop` 檢查模式 exit `0`；§6 | 停止與恢復未在運行中的 `8181` 上實演（§8） |
| 第三輪退修 2a：埠檢查只認 `127.0.0.1` | 附錄 A `listeners`、`identity`、`stop`、`start`（`bfcfa6c7`） | `38f6821a` 遇 `0.0.0.0`、`*`、`[::]`、`[::1]` 占用 `8181` 仍放行啟動，停止後也誤報已釋放 → 全部拒絕 | `2026-12-31T00:40Z` 重跑 `stop_probe.py`、`start_probe.sh` 皆 `mismatches: 0`；§6.1 | 隔離測試，未動運行中服務 |
| 第三輪退修 2b：恢復可驗甲包、啟動乙包 | 附錄 A `start`、`main`（`bfcfa6c7`） | `38f6821a` 允許 `start --package/--sha` 驗甲啟乙 → 移除該參數，只驗並啟動固定包 | `start_probe.sh` 退出碼 `2` 拒絕、`mismatches: 0; systemd-run called: no`；§6.1 | 同上 |
| 第二、三輪退修：缺真實瀏覽器證據 | 新增 `.github/workflows/ux5-dev-preview-browser.yml`、`tools/ux5-dev-preview-browser/{run_preview.py,preview.mjs,test_receipt.py}`（`ad45e259`） | 只有 `jsdom`、劇本與無原件操作摘要 → 代管 Chrome run `52872320500` 產出 `S00.2`/`S05.1`/`S14.1` 去敏 HAR、Console、截圖共 9 件，全 `200`、0 阻斷錯誤 | `test_receipt.py` `19/19` ok；run `52872320500` `success`（`1m5s`）；本機 `run_preview.py verify` exit `0`（§4.1、§4.4） | **runner ≠ VM `8181`**；未由瀏覽器直連 VM `8181`（由 `product_sha` + 936 檔 + html/css/js 位元組一致關聯） |
| 驗收 1：最新 `dev` SHA、同版建置與啟動 | `ba92e176…` 發布包、OpenAPI、dist 摘要 | 936 檔與 Git 相同，成品可由同一 SHA 重建，服務 OpenAPI（342 路徑）與來源相同 | §2、§3；`2026-12-31T00:40Z` `verify`/`live` exit `0`；run `52872320500` `936/936` 且核心 3 檔位元組相同 | `dev` 之後前進，保留 `8181` 啟動時固定版 |
| 驗收 2：未占用埠、可瀏覽入口、合成 API | `127.0.0.1:8181`、附錄 A `live` | `8181` 專用，入口 `200`，API 正反例符合預期 | §3；`2026-12-31T00:40Z` `live` exit `0`（`5173`/`8080`/`8180` PID 不變） | 瀏覽器直連體驗與本節代管 runner 分列 |
| 驗收 3：實測 UX5 畫面 | `S00.2`、`S05.1`、`S14.1` 真實導覽（`CustomerSearch.tsx:46`、`onboarding.tsx:69–78`、`research.tsx:122–134`、`serviceWorkspace.tsx:24–37`、`ServiceSchedule.tsx:25–45,63–74`） | 缺原件 → 代管 Chrome `158.0.8127.88` 實點操作取得 9 件原件並嚴格驗過，`/favicon.ico` 分列未請求 | run `52872320500`（`tool_sha=ad45e259…`、`product_sha=ba92e176…`）；`.artifacts/ux5-dev-preview-browser-ba92e176/`；§4 | 待 `Codex` 依 §7 判定 runner 同版原件是否足夠（非直連 VM `8181`） |
| 驗收 4：啟動者結束後獨立重連 | `longhao-ux5-dev-preview-ba92e176.service`（`PID=282785`） | `Codex` 於 `2026-12-30T23:19:37–23:20:02Z` 獨立重連核實，`2026-12-31T00:40Z` `Antigravity2` 再次唯讀核實仍存活（`NRestarts=0`） | 本卡第三輪審查紀錄；§3；`00:40Z` `systemctl --user show` | 待 `Codex` 本輪再次重連確認 |
| 驗收 5：SHA、網址、埠、目錄、存活、停止與恢復 | §1、§3、§6、§6.1、附錄 A | 第三輪兩處恢復檢查缺口已修並重驗 | `stop_probe.py`、`start_probe.sh` `mismatches: 0`（`00:40Z`） | 待 `Codex` 複審修正；未實機演練 stop/start |

## 6. 核對、停止與恢復

工具全文在附錄 A。先從本文件取出：

```bash
DOC=evidence/ux5-dev-preview.md
INV=75577c91467de8bcaf027fecc561108dfa9be7f65fda415fb7cf4f5cc5dc4fb8
sed -n '/^<!-- BEGIN preview.py -->$/,/^<!-- END preview.py -->$/p' "$DOC" | sed '1,2d' | head -n -2 > /tmp/preview.py
```

**核對**（唯讀，隨時可執行）：

```bash
python3 -B /tmp/preview.py verify --doc "$DOC" --inventory-sha256 "$INV"
python3 -B /tmp/preview.py live   --doc "$DOC" --inventory-sha256 "$INV"
```

**停止**（只停 `8181` 這個預覽）：不加 `--execute` 時只檢查。InvocationID、PID、埠、目錄或命令列任一不符就拒絕，`8181` 必須只由本服務在 `127.0.0.1` 監聽。停止後會確認任何位址（含 `0.0.0.0`、`*`、`[::]`）都沒有監聽 `8181`，且 `5173`、`8080`、`8180` 的監聽位址與 PID 不變。

```bash
python3 -B /tmp/preview.py stop --invocation-id a52e7ee50c304b20b9ff7eddf63b6157 --pid 282785
# 檢查通過且確定要停，才在同一命令後加 --execute
```

服務若曾自動重啟，PID 會改變。先用 `systemctl --user show longhao-ux5-dev-preview-ba92e176.service -p InvocationID,MainPID` 查明原因，再填新值。

**恢復同一版本**：只驗證並啟動 §1 的固定發布包與版本，不接受 `--package` 或 `--sha`。同時要求 unit 不存在、`8181` 在任何位址都未占用、狀態目錄是新的（名稱格式 `state-2`，固定放在執行期目錄下）。不加 `--execute` 時只印出命令。

```bash
python3 -B /tmp/preview.py start --doc "$DOC" --inventory-sha256 "$INV" --state-name state-2
# 加 --execute 啟動，待埠開啟後執行上面的 live
```

- 程序異常結束時，systemd 會在 3 秒後自動重啟（`Restart=on-failure`）。帳號已開啟 linger，登出不影響服務。
- 主機重開機後，暫態 unit 會消失，需用上述 `start` 恢復。

**`dev` 前進後改版**：`build` 只接受當下的 `origin/dev` 完整 SHA，目標目錄已存在就拒絕。它會建置、移除暫時的 `node_modules` 連結、核對來源，並輸出新清單與摘要。改版時須更新附錄 A 開頭的版本常數與附錄 B。這一步不會更動運行中的版本。

```bash
python3 -B /tmp/preview.py build --sha <origin/dev 完整 SHA> --package <新目錄> --out <清單檔>
```

### 6.1 工具的檢查結果

**運行中服務的唯讀執行**（2026-12-30T23:36–23:37Z，修正後的工具，沒有停止或啟動服務）：

| 案例 | 退出碼 | 結果 |
| --- | ---: | --- |
| `verify`、`live`、`stop`（正確識別，不加 `--execute`） | 0 | 通過，PID、InvocationID、`NRestarts=0` 不變 |
| `start`：服務仍在運行 | 1 | 拒絕 |

`verify` 對錯誤清單摘要與舊 SHA `8bba80d0` 的拒絕，在 23:34Z 用只差 `--state-name` 格式的前一份修正稿執行，皆為退出碼 1。`stop` 填舊 `8180` 識別、`verify` 遇缺 CSS 或 symlink、`build` 遇目標已存在或非最新 SHA 的拒絕，是 `38f6821a` 的結果，本輪沒有重跑。

**隔離正反例**（舊版為 `38f6821a` 的附錄 A）：

- `stop`：對象是測試自建的假預覽（埠 `28181`）與兩個假鄰居程序。搜尋路徑中沒有真的 `systemctl`，假的那支只會終止測試的子程序。`ss` 用真實輸出，再加上注入的監聽行。
- `start`：使用真實清單與發布包（唯讀），`ss`、`systemctl`、`systemd-run` 都是假的。`systemd-run` 從未被呼叫。
- 這些**不是**對 `8181` 的實機演練。

| 案例 | 預期 | 舊版 | 修正版 |
| --- | --- | --- | --- |
| `start`：`127.0.0.1:8181` 已占用 | 拒絕 | 拒絕 | 拒絕 |
| `start`：`0.0.0.0`、`*`、`[::]`、`[::1]` 的 `8181` 已占用 | 拒絕 | **4 例皆放行** | 拒絕 |
| `start`：無占用；只有 `18181`、`81` 與受保護埠被占用 | 放行 | 放行 | 放行 |
| `start`：`ss` 輸出無法解讀 | 拒絕 | **放行** | 拒絕 |
| `start`：`--package` 指向舊版包，或 `--sha` 指向舊版 | 拒絕 | 拒絕 | 拒絕（退出碼 2，不接受該參數） |
| `start`：`--package` 指向內容相同的另一目錄 | 拒絕 | **放行** | 拒絕（退出碼 2） |
| `start`：狀態目錄已存在 | 拒絕 | 拒絕 | 拒絕 |
| `start`：`--state-name ../escape` | 拒絕 | **放行** | 拒絕 |
| `start --execute`：`0.0.0.0:8181` 已占用 | 拒絕 | 未測，會建立目錄 | 拒絕 |
| `stop`：檢查模式、正常停止、`18181` 被占用 | 放行 | 放行 | 放行 |
| `stop`：PID 或 InvocationID 錯誤、停止命令失敗 | 拒絕 | 拒絕 | 拒絕 |
| `stop`：停止後 `127.0.0.1` 仍占用該埠 | 拒絕 | 拒絕 | 拒絕 |
| `stop`：停止後 `0.0.0.0`、`*`、`[::]`、`[::1]` 仍占用該埠 | 拒絕 | **4 例皆誤報已釋放** | 拒絕 |
| `stop`：受保護埠消失 | 拒絕 | 拒絕 | 拒絕 |
| `stop`：受保護埠多出通配監聽 | 拒絕 | **放行** | 拒絕 |

舊版共 12 例不符，修正版 0 例（`start` 14 例、`stop` 13 例）。探針與輸出在主庫 `.artifacts/ux5-dev-preview-recheck-ba92e176/`：

| 檔案 | SHA-256 |
| --- | --- |
| `stop_probe.py` | `b21a8868b2c30593c2d6f867238b6fa38dfac536c8ba4a3afa2968583956850e` |
| `start_probe.sh` | `45aed30649fb347d1481eb1af576d4caaa20f3d3cfc0c524874f5fd6edf26b62` |
| `preview-38f6821a.py`（舊版附錄 A） | `d718df5b3e94026e93b3f6a060dd57ec35b57ac218c9aa66715d7cb97269600d` |
| `preview-new.py`（本版附錄 A） | `f79240775b7a27b9ea87f88215328c1ab8ea07788839821ef76800cb2e381104` |
| `stop-38f6821a.txt`／`stop-new.txt` | `e181da2f652b046127b8df94d1cd66299de952e0981260ac7181f849be82abb6`／`a6d302cf44518484e1ae0ae24ca5d677608d2447b2b024703d10f2ff8249d356` |
| `start-38f6821a.txt`／`start-new.txt` | `25ee115c5dc0ea9b882afe640ea64a5a3745b12e917390cfdfa824b2b0a581d3`／`ab6ec70da4810afbe7897df291d39f350a119541b92774f50935cadd3dcea4b7` |

重跑方式：在該目錄執行 `python3 -B stop_probe.py "$PWD/preview-new.py"` 與 `bash start_probe.sh "$PWD/preview-new.py" <本文件絕對路徑> new`，末行應為 `mismatches: 0`。

**沿用 `38f6821a` 的結果，本輪沒有重跑**：`start` 印出的程式命令與運行中服務的 `ExecStart` 相同（這段程式碼未改）。另在單一行程內以同一個 M05 資料庫連續播種兩次（不開埠），兩次都是 94 個請求、0 失敗、2 筆決策案件。

**2026-12-31T00:40Z 重跑結果**：`stop_probe.py` 輸出 `mismatches: 0`，`start_probe.sh` 輸出 `mismatches: 0; systemd-run called: no`（工具檔 `preview.py` SHA-256 仍為 `f79240775b7a27b9ea87f88215328c1ab8ea07788839821ef76800cb2e381104`）。

## 7. `Codex` 核對清單

1. 確認 PR 差異僅限本卡 `write_scopes` 五檔（`evidence/ux5-dev-preview.md`、`.github/workflows/ux5-dev-preview-browser.yml`、`tools/ux5-dev-preview-browser/{run_preview.py,preview.mjs,test_receipt.py}`），並依 §6 取出工具，SHA-256 應等於 §6.1 的 `preview-new.py`（`f7924077…`）。
2. 獨立重連 VM `127.0.0.1:8181`，執行 `verify`（預期 `source=936 dist=4 referenced=2 symlinks=0`）、`live` 與不加 `--execute` 的 `stop`（預期退出碼 `0`，且 `InvocationID`、`MainPID`、`NRestarts` 仍為 §1 的值，勿停用任何服務）。
3. 以第三輪的最小重現或 §6.1 的探針重驗通配監聽、無占用、受保護埠與異包。
4. 執行 `python3 -B -m unittest discover -s tools/ux5-dev-preview-browser -p 'test_receipt.py' -v`（預期 `19/19` ok），並執行 §4.4 的離線 `run_preview.py verify` 指令核對主庫 `.artifacts/ux5-dev-preview-browser-ba92e176/` 內 9 件原件、`receipt.json` 及 `console.txt` 摘要。
5. 核對 §4.1 的 `product_sha`（`ba92e176…`）與 `tool_sha`（`ad45e259…`）分列、`tool_files_sha256` 一致，並確認文件明確區分 runner 與 VM `8181` 為不同執行個體。一次列完驗收內剩餘問題。

## 8. 未完成事項與明確邊界

| 項目 | 需要誰 | 說明 |
| --- | --- | --- |
| 複審全部五項驗收與新增四檔 | `Codex` | 依 §7 獨立重連 `8181`、核對原件與嚴格負例，並明確判定代管 Chrome 同版證據是否滿足驗收 3 |
| 直連 VM `8181` 的瀏覽器原件（如有額外要求） | 使用者或授權操作端 | 本輪已以 GitHub 代管 Chrome（run `52872320500`）取得 `S00.2`、`S05.1`、`S14.1` 9 件原件並與 VM `8181` 比對 936 來源與 3 核心成品檔完全相同；runner 無法直連 VM `127.0.0.1:8181`，不宣稱直連同一服務 |
| 停止與恢復的實機演練 | 使用者或操作端決定 | 未執行。驗收 5 要求交付方式，沒有要求演練；演練會中斷服務並改變合成資料 ID |
| 舊 `8180` 是否停用 | 使用者 | 本卡不處置；`5173`/`8080`/`8180` 均未更動 |
| `UX5-UAT` 正式驗收義務 | `UX5-UAT` | 本卡不代表 7 條 E2E、89 條子流程、60 畫面、正式 UAT 或真實外部整合通過 |

## 9. 歷史紀錄（`8bba80d0`／`8180`）

> 以下保留前兩輪部署、失敗與離線檢查的原始紀錄，內容描述**當時**的狀態。其中「目前」「本輪」「尚未啟動」等文字，以及 82 個事件契約、927 個來源檔、`8180`、`b04e4b93…` 等數值，都不適用於現在的 `8181`。
>
> 文中引用的 §6.1–§6.5、§7、§8 是 `ad628a0dc56f0dd2198338eacfdb506089296cb9` 版的章節。那些腳本已由附錄 A 取代，請勿再執行，原文可從 PR #751 的該提交查閱。「未取得獲准部署管道」的結論已由使用者 2026-12-30T21:35Z 的同意取代。

### 歷史｜重查無同件與前次交付核對

- **正式看板與執行中服務重查**：第一輪執行 `ai-status.sh list`、`ss -tlnp`、`systemctl --user list-units` 與程序檢查後，確認看板與主機上皆**無**既有 `UX5-DEV-PREVIEW` 或 `127.0.0.1:8180` 預覽服務；因此建立本單一預覽服務（`longhao-ux5-dev-preview.service`），未啟動第二套。本輪修正亦沿用同件與原 PR `#751`，未另起第二套。
- **既有開發交付重查**（皆已合併至 `DEPLOY_SHA` `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 之前，僅採其已交付範圍，不推定完整 CI 或 UAT 通過）：
  - `UX5-UAT-DEV-25`（PR `#672`，`status=done`，`merge_sha=04403c090d633c0a865cdd1f23fa7d3928461351`）
  - `UX5-UAT-DEV-26`（PR `#730`，`status=done`，`merge_sha=287bdc8b1a5fb90ffef316f8f27e7a5f00068a04`）
  - `UX5-UAT-DEV-27`（PR `#735`，`status=done`，`merge_sha=b989815019f4606d9bb993c9b1b41913a5886f5d`）
- **既有未動服務隔離確認（`2026-12-30T16:37:01Z` `ss -tlnp`）**：
  - `127.0.0.1:5173`：Vite `node`（PID `4698`），運行自舊版 `/home/hsinping_hung_cctech_support_com/workspace/longhao-run`（SHA `0e8dfbc693293ac03f42722b1c1437d39ad794b1`），未異動。
  - `127.0.0.1:8080`：`longhao-api`（PID `4672`），同上舊版目錄，未異動。
  - `127.0.0.1:8180`：`python3`（PID `2721536`），本卡第一輪暫態程序，本輪依禁令未啟停、未異動。

### 歷史｜正式獲准部署管道查證（結論：未取得）

本輪唯讀查證下列路徑與主機設定後，確認**目前沒有針對本 VM `127.0.0.1:8180` 管理預覽服務的正式獲准部署管道**，故本輪依禁令不自行啟動或重啟服務：

- `.github/workflows/`：僅為 GitHub Actions hosted runners 工作流程（無法連線本 VM 回環位址 `127.0.0.1:8180`），無部署或預覽服務流程。
- `tools/development-orchestrator/systemd/`：僅管理 supervisor、dashboard、health、claude-keepalive、canonical-root-watch 等開發編排服務，無管理介面預覽單元。
- `systemctl --user list-timers --all`：僅有 `dev-supervisor.timer`、`longhao-native-rollout.timer`、`launchpadlib-cache-clean.timer`，無產品預覽部署計時器或服務定義。
- `docs/15-deployment-runbooks.md` 與 `docs/20-release-handoff.md`：明載正式 provider／IaC 帳戶尚未指定；`infra/compose.dev.yaml` 僅供本平台資料庫測試。

### 歷史｜2.1 版本鏈與 `a5737db3` 缺陷追溯

- **部署目標版本（`DEPLOY_SHA`）**：`8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`（`2026-12-30` 本輪 `git fetch origin dev` 與 `git ls-remote origin refs/heads/dev` 均再次核實為此完整 SHA，未納入任何其他卡未合併候選）。
- **第一輪候選版本（已退修）**：`be80cb2843e2ccbe2d7032539c941d18c0466517`（PR `#751`，父提交為 `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`；`Codex` 於 `2026-12-30T16:22:07Z` 執行第一輪獨審 `reopen` 退修）。
- **前次 checkpoint（`a5737db32683b602b243a9e8762284d57966f83c`）缺陷追溯與已移除項目**：
  1. **舊 §6.3 使用 `git worktree add`**：經核對現役 `.artifacts/releases/orchestrator-63f3b9f670fe11fbe9313ec035e9a399e8ed0bee/tools/development-orchestrator/control_plane/infra/worktree_maintenance.py`，`cleanup_inactive_worker_worktrees` 每 `60s`（`release_interval_seconds=60`）以 `respect_retention=False` 列舉 `git worktree list --porcelain` 中的**全部**已註冊 worktree；`_protected_worktree` 僅保護 canonical checkout、active worker roots、`.artifacts/releases/*` 與 `.orchestrator-session`。因此 `.artifacts/previews/` 下若以 `git worktree add` 建立，仍會被回收。本輪改以固定 SHA `git archive` 建立**不含 `.git`、未註冊為 worktree、非 auto 工作樹子目錄**的獨立發布包。
  2. **舊 §6.3 誤檢查 `longhao_platform.main.ROOT`**：經核對 `apps/api/src/longhao_platform/main.py` 與 `contracts.py:15`，`main` 模組無 `ROOT` 屬性，`ROOT = Path(__file__).resolve().parents[4]` 定義於 `longhao_platform.contracts`。且 `.venv` 含指向 canonical `apps/api/src` 的 editable path，因此必須顯式設定 `PYTHONPATH="$RELEASE_DIR/apps/api/src"` 並同時核對 `longhao_platform.__file__`、`longhao_platform.contracts.ROOT` 與實際 `modules.*` 匯入路徑。本輪已更正並實跑通過（見 §2.3）。
  3. **舊 §6.4 依賴發布目錄 `git HEAD` 驗版**：發布包改採 `git archive`（無 `.git`）後已改用 `RELEASE_MANIFEST.json` 逐檔 SHA-256 清單取代 `git HEAD`（與前次草擬但未產生之 `PREVIEW_MANIFEST.json` 一併取代統一）。
  4. **新增發現（M05 預設寫入 `ROOT/.local`）**：首次離線實跑 `longhao_platform.main --check` 時，因 `apps/api/src/modules/decision/synthetic.py:32` 預設 `DEFAULT_DECISION_DATABASE_PATH = ROOT / ".local" / "longhao" / "m05-decision-inbox.sqlite"`，確實在發布包內建立了 `.local/longhao/m05-decision-inbox.sqlite`（反向印證 `contracts.ROOT` 確為發布包路徑）。本輪已移除該 `.local/` 目錄，並確認該路徑可透過 `LONGHAO_DECISION_SQLITE_PATH` 導向外部可寫狀態目錄，再重跑乾淨離線 `--check` 通過（見 §2.3 與 §6.4）。

### 歷史｜2.2 本輪離線發布包建置、摘要清單與 `git archive` 交叉核對（`2026-12-30T16:35Z–16:37Z`）

- **磁碟容量（建置前）**：`/dev/root` 掛載 `/`，總計 `193G`（`206,900,281,344 B`）、已用 `102G`（`109,113,348,096 B`）、可用 `92G`（`97,770,156,032 B`），使用率 `53%`。
- **發布包容量（建置後）**：`18,976,999 B`（`du -sh` 顯示 `21M`，遠低於可用空間）。
- **建立方式（不含 `.git`、不複製 canonical 工作區未提交檔案／秘密／個資、事前確認目標目錄不存在不覆寫）**：
  ```bash
  git -C /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform \
    archive --format=tar 8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32 -- \
    apps/api apps/admin workers project/module-manifest.json events api \
    | tar -x -C /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
  ```
- **前端建置命令、工具版本與退出碼**：
  - 建置命令：`npm run build --prefix /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32/apps/admin`（`tsc -b && vite build`，暫時掛接 canonical `apps/admin/node_modules` symlink 僅供建置，`trap` 確保建置結束即刻移除；結束後 `find "$RELEASE_DIR" -type l` 輸出為空，`0` 個 symlink，執行期不依賴任何 `node_modules`）。
  - 工具版本：`git 2.43.0`、`node v22.23.5`、`npm 10.9.9`、`tsc 7.0.2`、`vite 8.3.8`、`Python 3.12.3`（venv：`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python3`）。
  - 結果：`BUILD_RC=0`；`294 modules transformed`，`built in 2.78s`（Vite 提示主 JS chunk 大於 500 kB，非錯誤）。
- **發布包檔案權限說明**：受本 worker 環境 umask 影響，解包與產物為目前擁有者 `hsinping_hung_cctech_support_com` 專屬讀寫（如 `-rw-------`）；若後續由不同執行帳戶讀取，需另行授權調整權限。

#### 歷史｜完整前端 `dist` 逐檔清單（共 `4` 檔，`6,946,741 B`，`dist_inventory_sha256`: `198e57e84c97332d256a0ddf3f193f21aca1f6a6b8199631ab78534103ceccab`）

| 相對路徑（`apps/admin/dist/`） | 大小（bytes） | SHA-256（產品 SHA `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`） |
| --- | ---: | --- |
| `apps/admin/dist/index.html` | 481 | `687253f41645ac4f9f853bc687fc284921fd2696c685b2fcbbc07f900ef3e051` |
| `apps/admin/dist/assets/index-DD5yjbf8.css` | 49,908 | `f8211d861c99efac84721145019fea96e1cabdfbd138cd0c9e4841f4981564b2` |
| `apps/admin/dist/assets/index-uFNxmsBV.js` | 1,698,668 | `124ad0c5f03f54420f9edba54214f874a46fc55c82fdec355be05182b80db92e` |
| `apps/admin/dist/assets/index-uFNxmsBV.js.map` | 5,197,684 | `3385d9d6d903a3e3e07d95de3ef605c465081bc4e3259a3b4445308175cc2211` |

> 註：與第一輪（§2.5）相比，`index.html`、`index-DD5yjbf8.css` 與 `index-uFNxmsBV.js` 之位元組數與 SHA-256 **完全一致**；`index-uFNxmsBV.js.map` 為 `5,197,684 B`（第一輪 auto 工作樹為 `5,197,714 B`，差異來自 sourcemap 內路徑長度不同）。

#### 歷史｜來源子樹彙整摘要（共 `927` 檔，`11,856,668 B`，`source_inventory_sha256`: `0f176b6955cd98c4ce03b23561c5fcde05dc2e86b5da6d77d7d484fe971003b8`）

全部 `927` 個來源檔之逐檔相對路徑、大小與 SHA-256 皆完整保存於 `$RELEASE_DIR/RELEASE_MANIFEST.json` 的 `source_files` 陣列，且已與記憶體中重新執行 `git archive` 之輸出完成 **927/927 `(path, bytes, sha256)` 100% 精確比對（exit `0`）**，確認零未提交檔案、秘密或個資外溢。

| 子樹（不含 `apps/admin/dist` 與 `RELEASE_MANIFEST.json`） | 檔案數 | 總位元組數 | `inventory_sha256`（排序後 `path\tbytes\tsha256\n`） |
| --- | ---: | ---: | --- |
| `apps/api` | 345 | 5,553,963 | `c0f616221317f2890529594c76211ddc3b108bf8f2c5e3fa3a64c43a39651a54` |
| `apps/admin`（原始碼） | 345 | 3,415,243 | `441366628ecae0885e76664abc4703d66452e4b074d4097688e028693cd68af8` |
| `workers` | 62 | 463,160 | `11fade415178deccd02b3233f841cd02f6c8c856f693f5b81be5af542e6a9edb` |
| `project`（僅 `module-manifest.json`） | 1 | 9,361 | `54fc363d43aaf443269a343bde3205eb92e28d4abfa6337c4f3ffb2c11897a97` |
| `events` | 166 | 406,482 | `075a227c63b70d0825e0255c7cdd4e5abd672f533bf0f398c0e2b18db96983a3` |
| `api` | 8 | 2,008,459 | `42eabf1431763ff95295b13977ef71c6f7b0e03954d2641893255c32f8b02a27` |

#### 歷史｜關鍵來源與契約檔逐檔摘要

| 相對路徑 | 大小（bytes） | SHA-256 |
| --- | ---: | --- |
| `api/openapi.yaml` | 1,410,563 | `f48a5a85d4eb9078717d24439df3e7355e628098e5130aeb11ba462c0b438916` |
| `apps/admin/index.html` | 371 | `c9c37577cc5fe304fbd5145a0b1a094cdb001ee5fabeac494a7db79c05200f9f` |
| `apps/admin/package.json` | 634 | `ae28db1b7c5e227d0d9ffbf7d0d2bbf0b3ff62b93991545267ef0e52fbd116e0` |
| `apps/admin/vite.config.ts` | 409 | `6cae3e64a184971450cdd5833c8e3fd94d192ff9b823f28d95710299f5f1edfe` |
| `apps/api/src/longhao_platform/app.py` | 11,682 | `aa22dcb36d53c64b37435bae0c8ff4471da8f3e9de967c14ca44f42db46b8afd` |
| `apps/api/src/longhao_platform/contracts.py` | 6,552 | `3b80d2953eed71105f395e57c5bc4895fb40b83d15b4a0ae4d4792cdc0fb94f9` |
| `apps/api/src/longhao_platform/http.py` | 11,857 | `1718dc1aa2653046b7bfdccfddbdaa18dceedcac41a46d8338981ed676cbdf94` |
| `apps/api/src/longhao_platform/main.py` | 2,837 | `c47151d6fe931b4eabc52488107fee4ebb38d4693099e3e76b2fc30f06bcf1ea` |
| `apps/api/src/longhao_platform/synthetic_seed.py` | 50,011 | `ccea9d952eae6f669f15e4315981113184b20b4621e65f1cfda6b7c2dec1c69f` |
| `apps/api/src/longhao_platform/synthetic_world.py` | 14,996 | `8110676ed8a51d5a3d6b573369855d042a2c05c2d39a1377c69f4186acc6b5d7` |
| `events/registry.json` | 47,260 | `d304c983ca8ebc88af68b14f7b2ff6cf62587772174e7c794a187f7251b3bd5a` |
| `project/module-manifest.json` | 9,361 | `37a2d1b223a2fe9e7ae703121c951def78d757cca082ec86b6aef512075efd87` |

### 歷史｜2.3 從發布包實跑 Python 來源定位與離線 `--check`（無監聽埠）

- **Python 來源與 `contracts.ROOT` 定位驗證（`PROBE_EXIT=0`）**：
  - `longhao_platform.__file__`: `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32/apps/api/src/longhao_platform/__init__.py`
  - `longhao_platform.contracts.ROOT`: `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`
  - `modules.customer_identity_application.plugin.__file__`: `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/previews/ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32/apps/api/src/modules/customer_identity_application/plugin.py`
  - `PlatformConfig.from_env()`: `environment='development'`, `bind_host='127.0.0.1'`, `port=8080`, `synthetic_providers=True`, `allow_missing_modules=True`, `manifest_path=.../project/module-manifest.json`, `event_registry_path=.../events/registry.json`, `admin_root=.../apps/admin/dist`（全部位於發布包內；注意 `--check` 不啟動監聽埠）。
- **離線 `longhao_platform.main --check`（無 `--port`、無 `--seed`、不開監聽埠，`CHECK_EXIT=0`）**：
  - 首次實跑（未設 `LONGHAO_DECISION_SQLITE_PATH`）：`CHECK_EXIT=0`，並發現 M05 在發布包內建立 `.local/longhao/m05-decision-inbox.sqlite`（已據此移除 `.local/`）。
  - 乾淨重跑（設 `PYTHONDONTWRITEBYTECODE=1`、顯式 `PYTHONPATH`/`LONGHAO_MODULE_MANIFEST`/`LONGHAO_EVENT_REGISTRY`/`LONGHAO_ADMIN_ROOT`，並以 `LONGHAO_DECISION_SQLITE_PATH` 與 `XDG_STATE_HOME` 導向發布包外暫存目錄）：`CHECK_EXIT=0`，發布包維持 `932` 檔（`927` 來源 + `4` dist + `1` `RELEASE_MANIFEST.json`）、`0` extra、`0` missing、`0` symlinks、`0` `.pyc`/`__pycache__`。
  - 完整 JSON 輸出：

```json
{
  "status": "ready",
  "environment": "development",
  "provider_mode": "synthetic",
  "module_count": 14,
  "loaded_modules": 14,
  "missing_module_count": 0,
  "broken_module_count": 0,
  "event_contracts": 82,
  "release_gate_passed": true,
  "missing_modules": [],
  "broken_modules": [],
  "modules": [
    { "module_id": "M01", "slug": "customer_identity_application", "title": "客戶身分與申請", "status": "loaded", "error_code": null },
    { "module_id": "M02", "slug": "contracts_entitlements", "title": "契約與權限", "status": "loaded", "error_code": null },
    { "module_id": "M03", "slug": "kyc_suitability", "title": "KYC與適合度", "status": "loaded", "error_code": null },
    { "module_id": "M04", "slug": "aml_cft", "title": "AML/CFT", "status": "loaded", "error_code": null },
    { "module_id": "M05", "slug": "pantheon_intake", "title": "Pantheon候選接收", "status": "loaded", "error_code": null },
    { "module_id": "M06", "slug": "agora_review", "title": "Agora研究協作", "status": "loaded", "error_code": null },
    { "module_id": "M07", "slug": "report_signature", "title": "報告覆核與簽章", "status": "loaded", "error_code": null },
    { "module_id": "M08", "slug": "publication", "title": "自動發布", "status": "loaded", "error_code": null },
    { "module_id": "M09", "slug": "legendflow_delivery", "title": "LegendFlow與訊息交付", "status": "loaded", "error_code": null },
    { "module_id": "M10", "slug": "crm", "title": "CRM業務工作清單", "status": "loaded", "error_code": null },
    { "module_id": "M11", "slug": "ownership_pool", "title": "維護歸屬與公司Pool", "status": "loaded", "error_code": null },
    { "module_id": "M12", "slug": "commissions", "title": "獎金與結算", "status": "loaded", "error_code": null },
    { "module_id": "M13", "slug": "service_cases", "title": "客服客訴", "status": "loaded", "error_code": null },
    { "module_id": "M14", "slug": "finance_control", "title": "帳務與內控", "status": "loaded", "error_code": null }
  ]
}
```

### 歷史｜2.4 註冊狀態與正常維護週期後覆核（未自行觸發回收）

- **Git worktree 隔離確認**：`$RELEASE_DIR/.git` 不存在；`git -C /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform worktree list --porcelain` **不包含** `$RELEASE_DIR`；路徑不在 `.artifacts/worktrees/auto/` 之下。
- **正常維護週期觀測（未修改設定、未手動觸發回收）**：
  - 建置前 `worker_workspace_cleanup.last_attempt_at`（`T0`）：`2026-12-30T16:34:37Z`（`checked=12, removed=0, skipped=12, failed=0`）。
  - 發布包 `RELEASE_MANIFEST.json` 建立時間（`created_at_utc`）：`2026-12-30T16:35:55Z`。
  - 建置後最近一次正常排程週期（`T1`）：`2026-12-30T16:36:53Z`（`checked=12, removed=0, skipped=12, failed=0`；`T1 > created_at_utc`）。
  - 註：`scratch_cleanup`（`3600s` 週期，上次 `2026-12-30T16:22:41Z`）僅掃描 `/tmp`，不掃描 `.artifacts/previews/`。
- **維護週期後覆核結果（`2026-12-30T16:36:55Z–16:37:01Z`，exit `0`）**：
  - 目錄存在、`test ! -e "$RELEASE_DIR/.git"` 通過、仍未出現於 `git worktree list --porcelain`。
  - `RELEASE_MANIFEST.json` 大小 `173,590 B`、SHA-256 `b04e4b936cd2395cd03defaa26780028448587b61f3c66dfd9cf7fbb5df6fd04`（未變）。
  - `932/932` 檔案（`927` 來源 + `4` dist + `1` `RELEASE_MANIFEST.json`）逐檔 bytes 與 SHA-256 **100% 一致**，`0` extra、`0` missing、`0` symlinks、`0` `.pyc`/`__pycache__`。
  - `ss -tlnp` 確認監聽埠未變動（`5173` PID `4698`、`8080` PID `4672`、`8180` PID `2721536`），未新增任何監聽埠。

### 歷史｜2.5 第一輪建置與退修確認（歷史紀錄，已因 auto 目錄回收不存在）

- **第一輪建置與啟動記錄（`2026-12-30 23:58 CST`；該 auto 工作樹其後已遭回收）**：
  - Python：`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python3`，`PYTHONPATH=<第一輪 auto 工作樹>/apps/api/src`。
  - 前端建置：`npm run build --prefix apps/admin`，exit `0`（Vite `v8.3.8`，`294 modules transformed`，`4.21s`）：

| 建置產物（第一輪紀錄；現已因目錄回收不存在） | 大小 | SHA-256（第一輪紀錄） |
| --- | ---: | --- |
| `apps/admin/dist/index.html` | 481 B | `687253f41645ac4f9f853bc687fc284921fd2696c685b2fcbbc07f900ef3e051` |
| `apps/admin/dist/assets/index-DD5yjbf8.css` | 49,908 B | `f8211d861c99efac84721145019fea96e1cabdfbd138cd0c9e4841f4981564b2` |
| `apps/admin/dist/assets/index-uFNxmsBV.js` | 1,698,668 B | `124ad0c5f03f54420f9edba54214f874a46fc55c82fdec355be05182b80db92e` |
| `apps/admin/dist/assets/index-uFNxmsBV.js.map` | 5,197,714 B | `ce2d0113ca911e7f927667185341a4d3cf3f50432688e07405417fec699eea02` |

  - 第一輪 API `--check`：exit `0`；`status="ready"`、`14/14`、`82` events、`release_gate_passed=true`。

### 歷史｜3.0 第一輪服務識別

第一輪採用同一個 FastAPI 程序（`PlatformConfig.admin_root`）同時提供建置後 `/admin/` 靜態資產與 `/api/v1/*`、`/health/*`、`/internal/platform/*`，並以 `systemd-run --user` 建立暫態 user unit 保活。

| 項目 | 實際值（本輪未啟停，維持第一輪暫態故障服務） |
| --- | --- |
| Systemd user unit | `longhao-ux5-dev-preview.service`（transient unit，未寫入/修改任何 unit 檔） |
| Invocation ID | `19cbc9ca9ce6413d97423f692074b1e9` |
| 狀態 / 重啟次數 | `ActiveState=active`、`SubState=running`、`NRestarts=0` |
| MainPID | `2721536` |
| 啟動時間 | `Wed 2026-12-30 23:58:16 CST` |
| ControlGroup | `/user.slice/user-805130956.slice/user@805130956.service/app.slice/longhao-ux5-dev-preview.service` |
| 監聽位址與埠 | `127.0.0.1:8180`（僅回環，未對外開放） |
| 入口 URL | `http://127.0.0.1:8180/admin/` |
| SSH 轉送指令 | `ssh -N -L 8180:127.0.0.1:8180 <user>@hsinping-system-dev`（**須待有權管道依 §6.4 啟動並通過 §6.5/§7.2 驗證後，才可提供瀏覽**） |
| Log 檔案（第一輪） | `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f/ux5-dev-preview.log`（**現已 `(deleted)`**） |
| 顯式環境變數（第一輪） | `LONGHAO_ENV=development`、`LONGHAO_SYNTHETIC_PROVIDERS=true`、`LONGHAO_BIND_HOST=127.0.0.1`、`LONGHAO_PORT=8180`、`LONGHAO_ADMIN_ROOT=<auto 工作樹>/apps/admin/dist`、`LONGHAO_MODULE_MANIFEST=<auto 工作樹>/project/module-manifest.json`、`LONGHAO_EVENT_REGISTRY=<auto 工作樹>/events/registry.json`、`PYTHONPATH=<auto 工作樹>/apps/api/src`、`PYTHONUNBUFFERED=1` |

### 歷史｜3.1 獨審退修失敗保存（`Finding #1`：連續兩輪阻斷可瀏覽性及版本核實）

- **第一輪 Codex 獨立重連**：`2026-12-30 16:19–16:21 UTC`（`16:22:07Z` 退修）；**Owner 唯讀覆核**：`2026-12-30 16:22–16:26 UTC`（`2026-12-31 00:22–00:26 CST`）。
- **第二輪 Codex 獨立重連（候選 `931dcaa8f5c3f818112e5d300b999907f45dc2c4`）**：`2026-12-30 16:43–16:45 UTC`（`16:46:45Z` 退修，`codex-20261230T164218Z-b2bcea2d`）。`systemctl --user show longhao-ux5-dev-preview.service` 仍為舊 `InvocationID 19cbc9ca9ce6413d97423f692074b1e9`、`active/running`、`MainPID=2721536`、`NRestarts=0`；`readlink /proc/2721536/cwd` 與 `/proc/2721536/fd/1` 均指向第一輪 auto 工作樹 `(deleted)`。`16:44:33Z` `GET /admin` 為 `307`、`/admin/` 與 `/admin/index.html` 為 `500`、`/admin/assets/` 下 `index-uFNxmsBV.js`、`.map`、`index-DD5yjbf8.css` 均 `404`（HTTP 200 與 SHA-256 比對 `5/5` 失敗，exit `1`）；`16:45:54Z` `curl` 重查 `/admin/` 再得 `500`。舊服務 `/health/live`、`/health/ready` 仍 `200`（`14/14`、`82` events），合成身分 `GET` 正向 `200`、`sales` 讀 `modules` `403`，**僅證明舊記憶體 API 存活，不證明可瀏覽性或新發布包已載入**。
- **程序存活但底層目錄已遭刪除**：
  - `readlink /proc/2721536/cwd` → `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f (deleted)`
  - `readlink /proc/2721536/fd/1` → `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f/ux5-dev-preview.log (deleted)`
  - 原因：worker 結束時自動回收 `.artifacts/worktrees/auto/antigravity2-dev-fix-db0ec92c33c82a0f`；`LONGHAO_ADMIN_ROOT`、`PYTHONPATH`、`LONGHAO_MODULE_MANIFEST`、`LONGHAO_EVENT_REGISTRY` 與 log fd 均指向該會被回收的路徑。
- **程式碼根因核對**：
  - `apps/api/src/longhao_platform/http.py:209-220`：`StaticFiles(directory=assets)` 與 `admin_shell` 的 `FileResponse(candidate)`／`FileResponse(admin_dist / "index.html")` 每次請求都直接讀取磁碟檔案，因此目錄消失後立刻回傳 `404`／`500`。
  - `apps/api/src/longhao_platform/app.py:226-249`：`readiness()` 僅檢查記憶體內的模組載入狀態（`14/14`）與 event contracts（`82`），不檢查靜態資產或磁碟來源目錄是否仍存在。因此 `/health/live` 與 `/health/ready` 即使在 UI 完全不可瀏覽時仍回傳 `200`。
  - `systemd` unit `Description` 僅是啟動當下傳入的文字字串，無法證明目前服務實際載入的磁碟版本與資產雜湊。
- **結論**：程序 `active/running` 與健康端點 `200` **不能**證明管理介面可瀏覽或版本正確；本輪已完成不受 worktree 回收影響之離線發布包（§2.2–§2.4），但**尚未**啟動或切換服務（見 §8）。

### 歷史｜`--seed demo` 第一輪實際摘要（原 `ux5-dev-preview.log` 現已 `(deleted)`，僅留作歷史紀錄）

- `requests`: `94`、`relayed_events`: `41`、`failures`: `0`
- `seeded_customers`:
  - `合成客戶甲`（`stage=effective`，`customer_id=62231204-a08b-40fb-a281-98d395e00864`）
  - `合成客戶乙`（`stage=kyc_submitted`，`customer_id=3665be22-faad-4eb3-ab34-1be38e998c73`）
- `published_research`: `["0f3539f6-ce35-4aa0-aa71-ec583456b583"]`
- `month_close`: `{"recognized": {"amount": "187", "currency": "TWD"}, "commission_state": "calculated"}`
- `service_cases`: `["responded", "opened"]`
- `pending_refund_id`: `3300b4d3-8d3a-43b6-b408-f88ff285decc`
- `accounting_export_id`: `11d66088-5607-4e8d-951b-8228e4b172b2`
- 已知非阻斷警告：`fastapi.testclient` 的 `StarletteDeprecationWarning`（來自 seed 過程使用的 `TestClient`）。

### 歷史｜埠隔離現況證據（`2026-12-30T16:37:01Z` `ss -tlnp`）

- `127.0.0.1:5173`：`node` PID `4698`（未變動）
- `127.0.0.1:8080`：`longhao-api` PID `4672`（未變動）
- `127.0.0.1:8180`：`python3` PID `2721536`（本卡第一輪暫態程序；本輪未啟停，待有權管道依 §6.4 切換，不啟第二套）

### 歷史｜4.1 入口與靜態資源檢查（第一輪成功 vs 退修後連續兩輪失敗現況）

| 路徑 | 第一輪啟動當下（23:58 CST） | Codex 第一輪獨審（16:19–16:21 UTC） | Owner 唯讀覆核（16:22–16:26 UTC） | Codex 第二輪獨審（16:43–16:45 UTC） | 說明 |
| --- | ---: | ---: | ---: | ---: | --- |
| `GET /health/live` | `200` | `200` | `200` | `200` | 僅反映程序存活 |
| `GET /health/ready` | `200` | `200` | `200` | `200` | `app.py:226-249` 未檢查磁碟資產，故仍顯示 `14/14`、`82` events |
| `GET /admin` | `307` | `307`（轉向失敗 `/admin/`） | `307` | `307` | 導向 `/admin/` 後同樣 `500` |
| `GET /admin/` | `200`（SHA-256 `MATCH`） | `500` | `500` | `500`（`16:44:33Z` & `16:45:54Z`） | `admin_shell` 讀不到已刪除 `dist/index.html` |
| `GET /admin/index.html` | `200` | `500` | `500` | `500` | 同上 |
| `GET /admin/assets/index-uFNxmsBV.js` | `200`（SHA-256 `MATCH`） | `404` | `404` | `404` | `StaticFiles` 讀不到已刪除 `dist/assets` |
| `GET /admin/assets/index-DD5yjbf8.css` | `200`（SHA-256 `MATCH`） | `404` | `404` | `404` | 同上 |
| `GET /admin/assets/index-uFNxmsBV.js.map` | `200` | `404` | `404` | `404` | 同上 |
| `GET /internal/platform/dev-identities` | `200`（`64` 個合成身分） | 未重複列數 | 未重打（保留 Codex 已驗結果） | 正向 API 已核對 | `tenant_id=3e624789-e990-5c6b-bf39-82de2afce2c8` |

- 第一輪 §2 資產 hash 探測在 Codex 兩輪獨立重連時均為 **5/5 失敗（exit `1`）**。本輪離線作業未重打服務。

#### 歷史｜第一輪歷史 `jsdom` 紀錄（非瀏覽器驗證，僅保存歷史與標註勘誤）

> 註：以下係第一輪（2026-12-30 23:58 CST，`127.0.0.1:8180` 當下尚有舊目錄時）透過 Node + `jsdom` 執行 `index-uFNxmsBV.js` 之非瀏覽器結果，**不能**取代上述真實瀏覽器實測，且原標註已依 `coverage.md` 勘誤。

| 原紀錄畫面標註（括號為勘誤） | URL 路徑與合成身分 | 第一輪 `jsdom` API 狀態 | 歷史顯示結果摘要 |
| --- | --- | --- | --- |
| `S00.1` 我的工作（管理員） | `/admin/?as=platform-admin#/work` | `dev-identities` / `health/ready` / `work-items` (`200`) | 空工作清單態（`0 項工作・無待辦`） |
| `S00.1` 我的工作（客服） | `/admin/?as=service-agent#/work` | `dev-identities` / `health/ready` / `work-items` (`200`) | `2` 筆服務案件工作項 |
| 原標 `S00.2 / UI-01`（**勘誤：僅為 `UI-01` 搜尋入口，非 `S00.2`**） | `/admin/?as=cms-operator#/customers` | `GET /api/v1/customers?limit=50` (`200`) | 列出 `合成客戶甲`、`合成客戶乙` |
| `S00.2` / `UI-02` 客戶 360 | `/admin/?as=cms-operator#/customers/62231204-a08b-40fb-a281-98d395e00864` | `GET /api/v1/customers/62231204-.../360` (`200`) | 顯示 `合成客戶甲` 版本 `8` |
| `S02.1` / `UX4-02` 模型目錄 | `/admin/?as=product-operator#/catalog` | `GET /api/v1/catalog/portfolios` (`200`) | 空狀態提示（`--seed demo` 未播種型錄） |
| 原標 `S05.1 / UI-11`（**勘誤：僅測 `UI-11` 清單，未點入 `S05.1` `#/research/candidates/decision-inbox`**） | `/admin/?as=analyst#/research/candidates` | `GET /api/v1/research-candidates?limit=50` (`200`) | `1` 筆研究候選 |
| `S08.1` / `UI-18` 通路交付 | `/admin/?as=delivery-operator#/deliveries` | `GET /api/v1/deliveries?limit=50` (`200`) | `1` 筆交付 |
| `S11.1` / `UI-19` CRM 工作清單 | `/admin/?as=sales#/crm/worklists` | `crm/sources/S01` / `crm/worklists?limit=50` (`200`) | `4` 筆工作項 |
| 原標 `S14.1 / UI-26`（**勘誤：僅測預設 `UI-26` 案件佇列 `/service-cases`，未點擊「履約日程」觸發 `/service-schedule`**） | `/admin/?as=service-agent#/support` | `GET /api/v1/service-cases?limit=25&queue=support` (`200`) | `2` 筆客服案件 |
| `S15.1` / `UI-28` 財務對帳 | `/admin/?as=finance-operator#/finance/reconciliation` | `GET /api/v1/finance/reconciliation-items?limit=30&state=open` (`200`) | `1` 筆未配對對帳差異（`1200 TWD`） |

### 歷史｜4.3 直接 API 與負向授權驗證（Codex 第一輪獨審已重查通過，不含 UI）

Codex 於 `2026-12-30 16:19–16:21 UTC` 以正式開發身分重新核對 `127.0.0.1:8180`：
- §4.2–4.3 之 **18 項正向 `GET` 全數 `200`**（包含 `decision-cases`、`finance/refunds/...`、`service-cases/...`、`aml/cases`、`internal/platform/modules`、`outbox`、`world` 等）。
- 負向授權：`GET /internal/platform/modules`（`as=sales`）→ HTTP `403`（如預期拒絕）。
- 另測 `GET /api/v1/service-schedule` → HTTP `200`（空清單）。
- 注意：上述 API 結果係因第一輪 FastAPI 模組仍駐留記憶體而成立，**不涵蓋也不代表 UI 靜態資產、新發布包或瀏覽器可用**。

### 歷史｜4.4 實測發現的缺口與如實記錄

- **已消除（離線層）**：已建立不含 `.git`、未註冊為 worktree、無 symlink／`node_modules` 執行期依賴之 `git archive` 同版離線發布包，完成 `RELEASE_MANIFEST.json` 逐檔摘要、`927/927` `git archive` 比對、`contracts.ROOT` 定位、乾淨離線 `--check` 與正常維護週期後一致性覆核（§2.2–§2.4）。
- **仍保留（阻斷性運行缺口）**：
  - live `127.0.0.1:8180` 仍指向已刪除的第一輪 auto 工作樹，`/admin/` 與 `/admin/index.html` 為 `500`，JS/CSS/map 為 `404`。
  - 未取得正式獲准部署管道（§1），故未執行 §6.3–§6.5 停機／啟動／停止恢復演練與 HTTP／合成 API 實測。
  - 真實瀏覽器未執行（本 VM 無 Chrome/Chromium/Edge，禁跑 Playwright；hosted CI 無法連線本機 `127.0.0.1:8180` 且未涵蓋 `S05.1`／`S14.1`）。
  - `Codex` 尚未於服務重啟後獨立重連確認存活與實際執行版本。
- **資料範圍限制**：`--seed demo` 未播種 `catalog/portfolios`、`aml/cases`、`service-schedule` 到期義務與 `platform-admin` 待辦（皆合法 `200` 空狀態）；除 M05 合成 SQLite（已可由 `LONGHAO_DECISION_SQLITE_PATH` 外置）外，主要業務狀態仍為記憶體內 synthetic providers，重啟會重置。
- **既有舊 `8080`/`5173` 未動**：`longhao-run`（SHA `0e8dfbc6...`）持續隔離保留，未使用該組埠。

### 歷史｜6.6 隔離假輸入拒絕路徑驗證與真實發布包 §6.1 重驗紀錄（`2026-12-30T17:04–17:05Z`）

> **驗證範圍聲明**：以下隔離案例直接從本文件 §6.1、§6.3、§6.4、§6.5 抽出 ` ```bash ` 腳本原碼，在暫存目錄（`mktemp -d`，結束即刪除）以假 `git`／`systemctl`／`ss`／`systemd-run`／`fake-python3` shims、迷你假 Git repo（**未複製**真實發布包）、假 `proc` 目錄與行程內假 HTTP 回應執行；**零實機服務命令、零監聽埠開啟、零發布包副本**。本節僅證明程序拒絕條件與檢查清單一致性，**不代表**線上預覽已啟動、已可瀏覽或已通過運行／瀏覽器驗收。

1. **真實離線發布包唯讀重驗（§6.1 抽出腳本原碼，`LONGHAO_DECISION_SQLITE_PATH=:memory:`）**：
   - 命令：`LONGHAO_DECISION_SQLITE_PATH=:memory: bash "$TMP/s61.sh"`（直接以本文件 §6.1 預設之固定 `EXPECTED_MANIFEST_SHA256=b04e4b936cd2395cd03defaa26780028448587b61f3c66dfd9cf7fbb5df6fd04` 執行）
   - 結果：`REAL_6_1_RC=0`
   - 實際輸出：
     - `PASS manifest & git archive: 927 source, 4 dist, 2 referenced assets, manifest_sha256=b04e4b936cd2395cd03defaa26780028448587b61f3c66dfd9cf7fbb5df6fd04`
     - `OK python source: .../ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32/apps/api/src/longhao_platform/__init__.py contracts.ROOT: .../ux5-8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32`
     - `longhao_platform.main --check`：`status="ready"`、`environment="development"`、`provider_mode="synthetic"`、`14/14` 模組、`82` events、`release_gate_passed=true`。

2. **隔離假輸入正反例矩陣（23/23 通過，exit `0`）**：
   - 除驗證退出碼與預期錯誤訊息子字串外，同時檢查 shim 呼叫紀錄（`$TMP/calls.log`）：`C1`/`C3`/`C4`/`C4b`/`C7` 的 §6.4 **皆未呼叫 `systemd-run`**；`C2a`/`C2b` 的 §6.3 **皆未呼叫 `systemctl --user stop`**。

| 案例 | 目標節 | 預期 RC | 實際 RC | 呼叫約束 | 實際輸出摘要 |
| --- | --- | ---: | ---: | --- | --- |
| `C1` 錯摘要 | §6.1 | `1` | `1` | — | `FAIL: RELEASE_MANIFEST.json sha256 mismatch: actual=eb02dfe7... expected=00000000...` |
| `C1` 錯摘要 | §6.4 | `1` | `1` | 未呼叫 `systemd-run` | `FAIL: RELEASE_MANIFEST.json sha256 mismatch: actual=eb02dfe7... expected=00000000...` |
| `C2a` 錯 `MainPID` | §6.3 | `1` | `1` | 未呼叫 `systemctl --user stop` | `FAIL: MainPID mismatch: actual='9001' expected='9999'` |
| `C2b` 錯 `InvocationID` | §6.3 | `1` | `1` | 未呼叫 `systemctl --user stop` | `FAIL: InvocationID mismatch: actual='inv-aaa' expected='inv-wrong'` |
| `C3` 停止失敗（`stop_rc=1`） | §6.3 | `1` | `1` | 已呼叫 `systemctl --user stop` | `FAIL: systemctl --user stop failed for longhao-ux5-dev-preview.service` |
| `C3` 停止失敗（`stop_rc=1`） | §6.4 | `1` | `1` | 已呼叫 `stop`、未呼叫 `systemd-run` | `FAIL: systemctl --user stop failed for longhao-ux5-dev-preview.service` |
| `C4` 埠 `8180` 仍占用 | §6.3 | `1` | `1` | 已呼叫 `systemctl --user stop` | `FAIL: port 8180 still occupied after stop: [9001]` |
| `C4` 埠 `8180` 仍占用 | §6.4 | `1` | `1` | 未呼叫 `systemd-run` | `FAIL: port 8180 still occupied after stop: [9001]` |
| `C4b` unit `inactive` 但埠仍占用 | §6.4 | `1` | `1` | 未呼叫 `systemd-run` | `FAIL: port 8180 is still occupied; refusing to start: LISTEN ... 127.0.0.1:8180 ... pid=7777` |
| `C5a` `(deleted)` `cwd` | §6.5 | `1` | `1` | — | `FAIL: invalid cwd: actual='.../rel-good (deleted)' expected='.../rel-good'` |
| `C5b` `(deleted)` `fd/1` | §6.5 | `1` | `1` | — | `FAIL: invalid fd/1: actual='.../ux5-dev-preview.log (deleted)' expected='.../ux5-dev-preview.log'` |
| `C6a` 缺引用資產（離線） | §6.1 | `1` | `1` | — | `FAIL: referenced asset missing from dist/manifest: /admin/assets/missing-deadbeef.js` |
| `C6b` 引用資產 `404` | §6.5 | `1` | `1` | — | `FAIL: GET /admin/assets/app.js status=404` |
| `C6c` `/admin/index.html` `500` | §6.5 | `1` | `1` | — | `FAIL: GET /admin/index.html status=500` |
| `C6d` `/admin` `200` 非 `307` | §6.5 | `1` | `1` | — | `FAIL: GET /admin expected 307 -> /admin/, got 200 location=None` |
| `C6e` `/health/live` `503` | §6.5 | `1` | `1` | — | `FAIL: GET /health/live status=503 body=b'{}'` |
| `C6f` `sales` 讀 `modules` `200` 非 `403` | §6.5 | `1` | `1` | — | `FAIL: negative auth GET /internal/platform/modules as sales expected 403, got 200` |
| `C6g` 未認證讀 `customers` `200` 非 `401` | §6.5 | `1` | `1` | — | `FAIL: unauthenticated GET /api/v1/customers?limit=50 expected 401, got 200` |
| `C7` `origin/dev` 已前進 | §6.4 | `1` | `1` | 未呼叫 `systemd-run` | `FAIL: origin/dev advanced (ffff... != 55d23ad7...); rebuild same-SHA bundle and update EXPECTED_MANIFEST_SHA256 first` |
| `CTRL+` 正向對照 | §6.1 | `0` | `0` | — | `{"status": "ready", "loaded_modules": 14, "event_contracts": 82, "release_gate_passed": true}` |
| `CTRL+` 正向對照 | §6.3 | `0` | `0` | 已呼叫 `systemctl --user stop` | `PASS post-stop verification: unit=longhao-ux5-dev-preview.service inactive, port 8180 released, protected={'5173': [4698], '8080': [4672]}` |
| `CTRL+` 正向對照 | §6.4 | `0` | `0` | 已呼叫 `systemd-run` | `PASS port-free gate: 127.0.0.1:8180 is free` |
| `CTRL+` 正向對照 | §6.5 | `0` | `0` | — | `PASS unified checklist: pid=9001 manifest=eb02dfe7... assets=2 customer_a=cust-a-1` |

   - 測試前後真實發布包與 VM 服務唯讀覆核：`RELEASE_MANIFEST.json` 仍為 `b04e4b936cd2395cd03defaa26780028448587b61f3c66dfd9cf7fbb5df6fd04`（`932` 檔、`0` symlink）；`longhao-ux5-dev-preview.service` 仍為 `MainPID=2721536`、`InvocationID=19cbc9ca9ce6413d97423f692074b1e9`、`5173`（PID `4698`）與 `8080`（PID `4672`）完全未動。
   - 註：前兩次測試執行分別捕獲了測試框架自身缺陷（共用 `proc-9001` 目錄與共用 `http-fixture.json` 檔名造成狀態覆蓋），修正為獨立目錄與獨立 fixture 檔名並加入預期錯誤子字串斷言後，以上 `23/23` 全數通過。

## 附錄 A：`preview.py`

<!-- BEGIN preview.py -->
```python
#!/usr/bin/env python3
"""UX5 開發預覽的離線核對、線上唯讀核對、停止與恢復。預設只檢查；stop/start 要加 --execute 才動服務。"""
import argparse, hashlib, io, json, os, re, subprocess, sys, tarfile, urllib.error, urllib.request
from pathlib import Path

REPO = Path("/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform")
SHA = "ba92e17602bb4f66f6f757eb70810345b0fa29fb"
PORT, EVENTS, MODULES = "8181", 83, 14
UNIT = "longhao-ux5-dev-preview-ba92e176.service"
RELEASE = REPO / ".artifacts/previews" / f"ux5-{SHA}"
RUNTIME = Path(f"{RELEASE}-runtime")
LOG = RUNTIME / "logs/ux5-dev-preview.log"
PYTHON = REPO / ".venv/bin/python3"
ARCHIVE = ["apps/api", "apps/admin", "workers", "project/module-manifest.json", "events", "api"]
DIST = "apps/admin/dist/"
PROTECTED = ("5173", "8080", "8180")


def need(ok, message):
    if not ok:
        raise SystemExit(f"FAIL: {message}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def run(*args, **kw):
    return subprocess.check_output([str(a) for a in args], text=True, **kw)


def archive(sha):
    raw = subprocess.check_output(["git", "-C", str(REPO), "archive", "--format=tar", sha, "--", *ARCHIVE])
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        return {m.name: digest(tar.extractfile(m).read()) for m in tar.getmembers() if m.isfile()}


def package(root):
    links = [p for p in root.rglob("*") if p.is_symlink()]
    need(not links, f"symlink in package: {links[:3]}")
    return {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def listing(files):
    return "".join(f"{files[path]}  {path}\n" for path in sorted(files))


def recorded(doc, expected):
    text = Path(doc).read_text(encoding="utf-8")
    body = re.search(r"<!-- BEGIN inventory -->\n+```text\n(.*?)```", text, re.S)
    need(body, "inventory block missing in evidence document")
    need(digest(body[1].encode()) == expected, "inventory digest differs from the pinned value")
    return {path: sha for sha, path in (line.split("  ", 1) for line in body[1].splitlines())}


def verify(args):
    """發布包 = 文件清單 = git archive + dist，且引用資產齊全、無 symlink、不是 worktree。"""
    root = Path(args.package)
    need(root.is_dir() and not (root / ".git").exists(), "package missing or has .git")
    need(f"worktree {root}\n" not in run("git", "-C", REPO, "worktree", "list", "--porcelain"), "package is a worktree")
    source, actual, want = archive(args.sha), package(root), recorded(args.doc, args.inventory_sha256)
    dist = {p: s for p, s in actual.items() if p.startswith(DIST)}
    need(actual == want, f"package differs from inventory: {sorted(set(actual.items()) ^ set(want.items()))[:4]}")
    need({p: s for p, s in actual.items() if p not in dist} == source, "package source differs from git archive")
    refs = set(re.findall(r'/admin/(assets/[^"\'\s>]+)', (root / DIST / "index.html").read_text()))
    need(refs and all(DIST + r in dist for r in refs), "index.html refers to a missing asset")
    print(f"PASS offline: sha={args.sha} source={len(source)} dist={len(dist)} referenced={len(refs)} symlinks=0")


def listeners():
    """各埠的全部監聽者（位址, PID...），含 0.0.0.0、*、[::] 等任何位址；讀不懂的輸出就拒絕。"""
    ports = {}
    for line in run("ss", "-tlnp").splitlines():
        if line.startswith("State"):
            continue
        found = re.match(r"LISTEN\s+\d+\s+\d+\s+(\S+):(\d+)\s", line)
        need(found, f"cannot parse ss output: {line}")
        ports.setdefault(found[2], set()).add((found[1], *sorted(set(re.findall(r"pid=(\d+)", line)))))
    return {port: sorted(owners) for port, owners in ports.items()}


def unit():
    keys = "Id,LoadState,ActiveState,SubState,MainPID,NRestarts,InvocationID,ActiveEnterTimestamp"
    return dict(line.split("=", 1) for line in run("systemctl", "--user", "show", UNIT, "-p", keys).splitlines())


def identity():
    """只讀 unit 屬性、cwd、日誌 fd 與命令列；不讀 /proc/<pid>/environ。"""
    state, ports = unit(), listeners()
    pid = state["MainPID"]
    need((state["ActiveState"], state["SubState"]) == ("active", "running") and pid != "0", f"unit not running: {state}")
    need(ports.get(PORT) == [("127.0.0.1", pid)], f"port {PORT} is not held only by unit PID {pid} on 127.0.0.1: {ports.get(PORT)}")
    for name, want in (("cwd", RELEASE), ("fd/1", LOG)):
        got = os.readlink(f"/proc/{pid}/{name}")
        need(got == str(want), f"{name} is {got}")
    command = Path(f"/proc/{pid}/cmdline").read_bytes().decode().split("\0")[:-1]
    need(command == [str(PYTHON), "-B", "-m", "longhao_platform.main", "--port", PORT, "--seed", "demo"], f"command is {command}")
    return state, {p: ports.get(p) for p in PROTECTED}


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def get(path, auth=None):
    request = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", headers={"Authorization": auth} if auth else {})
    try:
        with urllib.request.build_opener(Stay()).open(request, timeout=15) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def live(args):
    """唯讀：服務歸屬、實際版本、入口、資產、健康端點與合成 API 正反例（只送 GET）。"""
    state, protected = identity()
    print("identity", json.dumps(state, ensure_ascii=False), "protected", json.dumps(protected))
    want = recorded(args.doc, args.inventory_sha256)

    def expect(path, status, who=None):
        code, headers, body = get(path, people[who] if who else None)
        print(f"GET {path} as={who or '-'} -> {code} bytes={len(body)} sha256={digest(body)[:16]}")
        need(code == status, f"GET {path} returned {code}, expected {status}")
        return headers, body

    people = {}
    need(expect("/admin", 307)[0]["location"].endswith("/admin/"), "/admin does not redirect to /admin/")
    for path in ("/admin/", "/admin/index.html"):
        page = expect(path, 200)[1]
        need(digest(page) == want[DIST + "index.html"], f"{path} differs from inventory")
    for path in sorted(p for p in want if p.startswith(DIST + "assets/")):
        need(digest(expect("/admin/" + path[len(DIST):], 200)[1]) == want[path], f"{path} differs from inventory")
    need(json.loads(expect("/health/live", 200)[1])["status"] == "alive", "not alive")
    ready = json.loads(expect("/health/ready", 200)[1])
    got = [ready[k] for k in ("status", "environment", "provider_mode", "loaded_modules", "event_contracts", "release_gate_passed")]
    need(got == ["ready", "development", "synthetic", MODULES, EVENTS, True], f"readiness is {got}")
    # 用發布包原始碼在本行程產生 OpenAPI，與服務實際回應比對，證明載入的就是這一版。
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": f"{RELEASE}/apps/api/src", "PYTHONDONTWRITEBYTECODE": "1",
           "LONGHAO_ENV": "development", "LONGHAO_SYNTHETIC_PROVIDERS": "true", "LONGHAO_DECISION_SQLITE_PATH": ":memory:"}
    code = ("import json;from longhao_platform.app import PlatformRuntime as R;from longhao_platform.contracts import PlatformConfig as C;"
            "from longhao_platform.http import create_app;print(json.dumps(create_app(R.bootstrap(C.from_env())).openapi(),sort_keys=True))")
    offline = json.loads(run(PYTHON, "-B", "-c", code, env=env, cwd=RELEASE).splitlines()[-1])
    need(json.loads(expect("/openapi.json", 200)[1]) == offline, "served OpenAPI differs from package source")
    print(f"openapi equals package source: paths={len(offline['paths'])}")
    people.update((i["key"], i["authorization"]) for i in json.loads(expect("/internal/platform/dev-identities", 200)[1])["items"])
    rows = json.loads(expect("/api/v1/customers?limit=50", 200, "cms-operator")[1])["items"]
    names = {row["display_name"]: row["id"] for row in rows}
    need({"合成客戶甲", "合成客戶乙"} <= set(names), f"synthetic customers missing: {sorted(names)}")
    expect(f"/api/v1/customers/{names['合成客戶甲']}/360", 200, "cms-operator")
    for path, who in (("/api/v1/research-candidates?limit=50", "analyst"), ("/api/v1/decision-cases", "analyst"),
                      ("/api/v1/service-cases?limit=25&queue=support", "service-agent"),
                      ("/api/v1/service-schedule?limit=25&view=unscheduled", "service-agent")):
        print("  items:", len(json.loads(expect(path, 200, who)[1])["items"]))
    expect("/internal/platform/modules", 200, "platform-admin")
    expect("/internal/platform/modules", 403, "sales")
    expect("/api/v1/customers?limit=50", 401)
    print(f"PASS live: {UNIT} pid={state['MainPID']} sha={SHA}")


def stop(args):
    """只停本預覽：InvocationID 與 PID 須等於操作者先記下的值，否則拒絕。"""
    state, before = identity()
    need((state["InvocationID"], state["MainPID"]) == (args.invocation_id, args.pid), f"not the recorded instance: {state}")
    print("PASS pre-stop identity", state["InvocationID"], state["MainPID"], "protected", before)
    if not args.execute:
        return print("check only; nothing stopped")
    subprocess.run(["systemctl", "--user", "stop", UNIT], check=True)
    ports = listeners()
    need(unit()["ActiveState"] != "active" and PORT not in ports, f"still running or port {PORT} still in use")
    need({p: ports.get(p) for p in PROTECTED} == before, "another service changed")
    print(f"PASS stopped {UNIT}; port {PORT} free; protected {before}")


def start(args):
    """只驗證並啟動固定的 RELEASE／SHA，不接受其他發布包。每次用新的狀態目錄，舊狀態保留不覆寫。"""
    need(re.fullmatch(r"state(-\w+)?", args.state_name), "state name must look like state-2")
    verify(argparse.Namespace(package=RELEASE, sha=SHA, doc=args.doc, inventory_sha256=args.inventory_sha256))
    need(unit()["LoadState"] == "not-found", f"{UNIT} still exists")
    before = listeners()
    need(PORT not in before, f"port {PORT} is in use by {before.get(PORT)}")
    state_dir = RUNTIME / args.state_name
    need(not state_dir.exists(), f"{state_dir} already exists")
    env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "PYTHONPATH": f"{RELEASE}/apps/api/src",
           "LONGHAO_ENV": "development", "LONGHAO_SYNTHETIC_PROVIDERS": "true", "LONGHAO_BIND_HOST": "127.0.0.1",
           "LONGHAO_PORT": PORT, "LONGHAO_ADMIN_ROOT": f"{RELEASE}/apps/admin/dist",
           "LONGHAO_MODULE_MANIFEST": f"{RELEASE}/project/module-manifest.json",
           "LONGHAO_EVENT_REGISTRY": f"{RELEASE}/events/registry.json",
           "LONGHAO_DECISION_SQLITE_PATH": f"{state_dir}/m05-decision-inbox.sqlite", "XDG_STATE_HOME": str(state_dir)}
    command = ["systemd-run", "--user", f"--unit={UNIT}", f"--description=Longhao UX5 dev preview (127.0.0.1:{PORT}, SHA {SHA})",
               f"--working-directory={RELEASE}", "--property=Restart=on-failure", "--property=RestartSec=3",
               f"--property=StandardOutput=append:{LOG}", f"--property=StandardError=append:{LOG}",
               *(f"--setenv={k}={v}" for k, v in env.items()),
               str(PYTHON), "-B", "-m", "longhao_platform.main", "--port", PORT, "--seed", "demo"]
    print("\n  ".join(command))
    if not args.execute:
        return print("check only; nothing started")
    state_dir.mkdir()
    LOG.parent.mkdir(exist_ok=True)
    subprocess.run(command, check=True)
    print("started; wait for the port, then run: live")


def build(args):
    """dev 前進後另建新發布包：SHA 必須等於當下 origin/dev，目標已存在就拒絕，不碰運行中目錄。"""
    root = Path(args.package)
    need(re.fullmatch(r"[0-9a-f]{40}", args.sha), "need a full SHA")
    if not args.rebuild_check:
        run("git", "-C", REPO, "fetch", "origin", "dev", stderr=subprocess.STDOUT)
        need(run("git", "-C", REPO, "rev-parse", "origin/dev").strip() == args.sha, "origin/dev moved; use its current SHA")
    need(not root.exists(), f"{root} already exists")
    root.mkdir(parents=True)
    raw = subprocess.check_output(["git", "-C", str(REPO), "archive", "--format=tar", args.sha, "--", *ARCHIVE])
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        tar.extractall(root, filter="data")
    modules = root / "apps/admin/node_modules"
    modules.symlink_to(REPO / "apps/admin/node_modules")
    try:
        subprocess.run(["npm", "run", "build", "--prefix", str(root / "apps/admin")], check=True)
    finally:
        modules.unlink()
    files, source = package(root), archive(args.sha)
    extra = {p for p in files if not p.startswith(DIST)} ^ set(source)
    need(not extra, f"unexpected or missing files after build: {sorted(extra)[:4]}")
    need(all(files[p] == s for p, s in source.items()), "source changed during build")
    text = listing(files)
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"PASS build: source={len(source)} dist={len(files) - len(source)} inventory_sha256={digest(text.encode())}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for action in (verify, live, stop, start, build):
        p = sub.add_parser(action.__name__, help=action.__doc__)
        p.set_defaults(action=action)
        if action in (verify, live, start):
            p.add_argument("--doc", required=True)
            p.add_argument("--inventory-sha256", required=True)
        if action in (verify, build):
            p.add_argument("--sha", default=SHA, required=action is build)
            p.add_argument("--package", default=str(RELEASE), required=action is build)
        if action in (stop, start):
            p.add_argument("--execute", action="store_true")
    sub.choices["stop"].add_argument("--invocation-id", required=True)
    sub.choices["stop"].add_argument("--pid", required=True)
    sub.choices["start"].add_argument("--state-name", required=True)
    sub.choices["build"].add_argument("--out", required=True)
    sub.choices["build"].add_argument("--rebuild-check", action="store_true", help="只供重現舊版，略過最新 dev 檢查")
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    sys.exit(main())
```
<!-- END preview.py -->

## 附錄 B：發布包逐檔清單

格式與 `sha256sum` 相同，共 940 行（936 個來源檔、4 個成品檔）。也可在發布目錄內直接用 `sha256sum -c` 核對。

<!-- BEGIN inventory -->
```text
3d75f4848147bd96669cdc8d709080278f13aaf053c671ea7067efb310b342da  api/README.md
0b4d50930d35608c0d495bf0694ef71865e77628be486a13d7550745fc005843  api/adapter-ports.yaml
a8a77d571e3b2868fe55189807f97de60f93489e94a4c11fdc06cc8b58df90d0  api/build_contracts.py
409518211c4e79db42b4a549f256c6cb857bf8e30b5af171362d524fe9533450  api/database-projection-map.yaml
9c78f2148ac54469496c62b7a66eab18e6e2c33f7c17d9c548346fbd9bfdb926  api/db-event-verification.json
f21367517cda96a76e6dad50f7afcecfe3b029e8c5dba9e8458cb7d5557715f4  api/openapi.yaml
c856d17cf71203383e6d8fae6020d4b3fc1129d60dec297f32cbb3d4c489ac1f  api/operation-catalog.json
24e46e3a699d4207a53263a9117cda400bbcc1095dd7c8d8628e62a2f88f2c57  api/schema-index.json
3ab4a3720221442b521e2ecec2c728f63e6dd06a6c2a5af055072e272373474c  apps/admin/README.md
7bc27303656c543d0088a0e75bba0f6df38e360f879ec56f105fdcf46f6ccdee  apps/admin/dist/assets/index-C_h7sKW3.css
18ab3d027d2f1572abb092ff02446bc2850fb314d724ceff487179a70cce2565  apps/admin/dist/assets/index-DkeVC8xu.js
cfc30cbc3658751630c5a6d7de3794186bc5fa0f33ad54ad65f340d87e57d87c  apps/admin/dist/assets/index-DkeVC8xu.js.map
d6fe06c938402024987c549373a41445061f18b84a91605d21b37e121ac591e4  apps/admin/dist/index.html
c9c37577cc5fe304fbd5145a0b1a094cdb001ee5fabeac494a7db79c05200f9f  apps/admin/index.html
ae28db1b7c5e227d0d9ffbf7d0d2bbf0b3ff62b93991545267ef0e52fbd116e0  apps/admin/package.json
51c2a37d7966cc120aeb4807cef32bd78d66cb50c211a22bf9448878863f45e0  apps/admin/src/App.tsx
8906f88d4a82691df95cfcb7e6e1f79a63316b7bf7000ef20100114ed690f02b  apps/admin/src/features/agora_review/ReviewCaseWorkspace.tsx
6ba746fb5759dcaab202ac0adc1335a9442d9b08ec35e5f7fe43f2a0cdc21378  apps/admin/src/features/agora_review/ReviewQueue.tsx
1e07969c9acbbb2e29aed0ad0aa6360f792cda7c36c81346cbe249a26db4bcf6  apps/admin/src/features/agora_review/RevisionCompare.tsx
af19bdff7d2f9ac93be0c37f15a962dcd261f42becbfccee18833a4ba3ba43cf  apps/admin/src/features/agora_review/RevisionRequestForm.tsx
1443af9460b0e952f34c6600d022e6de1ca5f104365e25c6f742f498515c1948  apps/admin/src/features/agora_review/api.ts
71a26e2d7206bd9477ed505e954342551f8d0f9a5e41a81bd396e042f28b4683  apps/admin/src/features/agora_review/index.ts
5ba5756fda4a32ee40c569b772fc544a431f6ec72bb49dbad0f33e51b6e9fc52  apps/admin/src/features/agora_review/styles.css
42b4f3fb8cf9ea3131d6a0ac71a1415ba22949fa85f4a332d7fa7bbf48fbebbb  apps/admin/src/features/agora_review/types.ts
c34fc1f151b10fe67e0362034f1b0a0c2d00df97daca8cdd0f371037186cfbe8  apps/admin/src/features/agora_review/viewState.ts
d2d4bd5742834674dce7bffb71db32eb06a191a63d3e0f1d9d161ce77ed8e6e4  apps/admin/src/features/aml_cft/AmlWorkbench.tsx
84dbd1217ccabec79d5dddc305c2ce64e0d85fc03309ceb8b62597149330e37d  apps/admin/src/features/aml_cft/CaseForms.tsx
a52367843d12761286a90ad20952389fb41e80c070f60247834332a92e1b7a05  apps/admin/src/features/aml_cft/CasePanels.tsx
c3cfa5e3fee314eca477cf6f1d7e03d8f452ff586fd4fbdc42c5dc4dc0f0bc1a  apps/admin/src/features/aml_cft/CheckStatusPanel.tsx
3d317d1084b54a339ba1455fedbf046be0b7727b71f8f5e8641c4f68e601791e  apps/admin/src/features/aml_cft/ClearanceStatus.tsx
466470438a3ca7746fc4918dc54fb83bcdd155b3f8b5542bcdec8d57381d151b  apps/admin/src/features/aml_cft/EvidenceSelection.tsx
a0dc0f1757d635d4d4cb1948283020bda42d0631e3bfa71441eb586cf82cb3ad  apps/admin/src/features/aml_cft/FilingWorkbench.tsx
0e01ab9df47349d45ca8e32212648b5f198d39eb3f8885f9fdf9ea806383ef2b  apps/admin/src/features/aml_cft/RestrictedLists.tsx
9ae5d77035690d0402ab7f8ad8abc47fadbc450c157cd3238013856327c3b021  apps/admin/src/features/aml_cft/Screens.tsx
b643fba170703b84e16ac37ee98014906d6d9e69838bbd9a73a6ac6aedf0c090  apps/admin/src/features/aml_cft/api.ts
68b023f323ce00c16dc98f1e1810e30dea2f56abb6376fc4d97ee151bfae72c3  apps/admin/src/features/aml_cft/caseDraft.ts
0c8ab253e82c322dc6b26db3d930f0dff99784df9595106833a56a78f2b393a9  apps/admin/src/features/aml_cft/checkStatusExport.ts
af167f284c72b271e62f44f7e5e6d263f388d1cf827d0127cc097961cfaa589b  apps/admin/src/features/aml_cft/index.ts
a520e6183ace0543dcb584e0149197715763ac238cdb796aeb750fc344dec29c  apps/admin/src/features/aml_cft/labels.ts
d0547b1b3688eb8ac60a0390cf25eed6ccafc2ce4d654648ca9dc80f6f675788  apps/admin/src/features/aml_cft/styles.css
271f23127cd19e19b118ab86eff251ca4f37b93d7da0316b45cd1efdfa93a279  apps/admin/src/features/aml_cft/types.ts
55e40729a1ff8a9fe630adf997acd5055b81c791d486e823bed39c5e12a3d51f  apps/admin/src/features/aml_cft/viewState.ts
2e9636db0cf5de64ae0767b755f93383431661d2ee5a05f8bb0bef7fcb77619b  apps/admin/src/features/analytics/AnalyticsCohortFilter.tsx
f76b63e45a023526d7cbca916c1bdf7bbec2b3202e8a414c258dbc14e24c431f  apps/admin/src/features/analytics/AnalyticsComparison.tsx
699f255de72d7a7dbdc36bf18badc1827bfb78609dce7ce22391cda7c7d877cc  apps/admin/src/features/analytics/AnalyticsCostEvidence.ts
93d37db9532f6942b93ad9591a6e836a7186f978bbc56581ed21b987b016c246  apps/admin/src/features/analytics/AnalyticsDataGaps.tsx
62d8bbb03d1d69b28b9e5bda38b574459ade44c183198126963fedf91ba2bf70  apps/admin/src/features/analytics/AnalyticsImprovementHandoff.tsx
e820a6d7684c8d0829d2025f3aaf925c7565cef1cebe949ad55b21a0155ec0b6  apps/admin/src/features/analytics/AnalyticsImprovementHttpPort.ts
fc73d4d3c61bf76e210846b4febef012518785cd1bbf458581fca3cec1652732  apps/admin/src/features/analytics/AnalyticsImprovementSession.ts
9b498d0d53bdb6ddbf55a8e1fea6f2d0e823981e1e526127b418b8e6869e8416  apps/admin/src/features/analytics/AnalyticsTime.ts
de9cf35f48ae4a246f3028b2a1cfff219f2187246620e1667d24ed6ceb25180e  apps/admin/src/features/analytics/AnalyticsViewContext.ts
8121d4edb736775266254d3b52f37e0bb8f7a689ad1d4b3b3fe8cc87463d5ad6  apps/admin/src/features/analytics/AnalyticsWorkbench.tsx
fb26d6f5e287679499af2353bdb45410bd9ed19234598095de790f12c71f90a8  apps/admin/src/features/analytics/analytics.css
a9724714d58870fa7942e235786508aa610d7f7613716e4d96f185bf8e44c8b4  apps/admin/src/features/audit/CommandAttempts.ts
69fbc8880d7d527a143fdc921373d114aacec0a199e92442e01c7ae68b8aae9b  apps/admin/src/features/audit/FindingDeadline.tsx
5c30a8a63058af3f0527a46b5a2d71d2f649069bd28e91a2c3da28cbc698935c  apps/admin/src/features/audit/FindingExtension.tsx
84e647393d8945156a15c4e8c61fd82812186090ba403fc50741101d6e746c73  apps/admin/src/features/audit/Plan.tsx
0b96b1fb6c083f7db5492233ff06ec1c7859727b7dbcfef7b4674a252c6e7bd9  apps/admin/src/features/audit/ServiceReferralPanel.tsx
6602c72f18448ce19d422cadb66f33166644a5497593cc6578a909c05d28f878  apps/admin/src/features/audit/SourceSelection.tsx
d0102c8572a7401d511a0db4c8ff21f53d68e335213ae1bca7b8bab47be67ffe  apps/admin/src/features/audit/Workbench.tsx
f35107029a2e4173ccbaa99fcd7094f1ea8d8bd75e0141f77e1dfba640a3c339  apps/admin/src/features/audit/WorkpaperResponses.tsx
58444c79470136619deb9e0c2b23df1650d0e4d5b3932447a36a9ce331711267  apps/admin/src/features/audit/api.ts
98ccaf861dfd80b569a6cf213061c7837fd755ee934bf52cc45722a5d6b3ec9f  apps/admin/src/features/audit/audit.css
b12a7da891fcc97089ba6a44cc5e3bb0e2be262eae61dd43b54a030eb794837f  apps/admin/src/features/audit/forms.tsx
1fcc7871edfee212241ee11e8c81cc6c511bb78eef5382b6592c570cb48bda25  apps/admin/src/features/catalog/CatalogResumePanel.tsx
7c95f7f6b11a0c5fb4d5a719f5a661595150f418e0e493015e24e7badcc49596  apps/admin/src/features/catalog/CatalogReviewConfirmation.tsx
20c0205044e636230f6f3656fd49fbe9ab95ce20c5dc297bfdf5bc8a82d3bb57  apps/admin/src/features/catalog/CatalogWorkbench.tsx
dfeab38e244fc0132b1cc7ed9e309e8377fab55b8e6b985b1b1f1c88c68f90f6  apps/admin/src/features/catalog/DescriptionRevision.tsx
41a01798500237904b02d9f3e4c6e55e24bfdff382248c9ebf968049bb89d0dd  apps/admin/src/features/catalog/ListingOverview.tsx
e3702d4700d0568d9f8ae71a5c626dce443af0323dbf8fd0c8f7021759c265f3  apps/admin/src/features/catalog/PortfolioSourceDetails.tsx
c7c1baa04d9fd0682ca30037a8ec4be72501749674a0a9a8b3817265819eb108  apps/admin/src/features/catalog/ReviewDecision.tsx
bebda528abc86cd029436e43ed745001e7254d8d6219e26ddda5317c044c940e  apps/admin/src/features/catalog/ServiceDecisions.tsx
074f94983e5c7960612f9d7c9ab9079245d442aeb70f7a0bd2dd751e7e2335f0  apps/admin/src/features/catalog/SourceRevisionComparison.tsx
1d9bce25c84eefbb4b5c67f1f5568f46fb2145822737047439e679b93da26e50  apps/admin/src/features/catalog/UnconfirmedCommand.tsx
a0cc6b8d09ecb1502841e671ca469227d8b017bced841aee38622cfc8de59e91  apps/admin/src/features/catalog/api.ts
5da42001b362e7ad06dd8045bfe6429d6879740995c9f0b83d57443d542931a4  apps/admin/src/features/catalog/index.ts
f0278ec7683c559298c637eace7421b23f8fba1a4b0884cb9377d28982c77257  apps/admin/src/features/catalog/modelStatus.ts
bbf468dbf1a0742aea95e83ee666b96ef38d6566dda061ae6fdf6f37c9f22a0a  apps/admin/src/features/catalog/serviceImpact.tsx
ee67ba565df6311110358513f51251024ccce9585b27b9bffafb4c547b463e86  apps/admin/src/features/catalog/styles.css
79f04ea0460595405906117dcb2a403451fcd0078f7883de11c0d734ddb60e91  apps/admin/src/features/catalog/types.ts
874e5a64d036a21130a86b322511253e37212fa5f181949237cdb984f5035639  apps/admin/src/features/catalog/useFields.tsx
134567cac9d57bb334b2e28c5eb6d362459cc1fc4cb10c77d5f07a996c719fe4  apps/admin/src/features/catalog/viewState.ts
260f45aed14a8a5a082c152902d4523d5739979ed507559c508ed8fd08c2d261  apps/admin/src/features/commissions/AdjustmentPanel.tsx
1b0308a645b4eeafa7470ce42d445e1253a96e52cee2b8fc5f418d285880b3d2  apps/admin/src/features/commissions/CommissionWorkbench.tsx
2705b0307b319886e3ddf3f9bf6b9ec9409cfaecfc93354f9bd4d8246f5baab8  apps/admin/src/features/commissions/EntriesView.tsx
1e4f34c035deb4231135e62f51be0a56accece51db711f5c2d40e7112876aafb  apps/admin/src/features/commissions/PayoutPanel.tsx
fdb91fd6fab56d30793032745174e03d11b15bbeb8594350f1d5cdc904c76502  apps/admin/src/features/commissions/PolicyPanel.tsx
05477cd2ef5f15e18d2a9759c53455776117f90f996dd7e58e0e3645d7266eb9  apps/admin/src/features/commissions/PreviewPanel.tsx
dd1f931f3d45cf845e3e8f7da8a33a74180a4efbd51c83feba9170a83dcfd79d  apps/admin/src/features/commissions/RunPanel.tsx
ca51e9bc1cb5ad748a34f4f485f535f1712ffa86218b833c001c8eb10dc608d1  apps/admin/src/features/commissions/api.ts
cc37c3e280623a4b47820300b2f2b9fe7023f4abcfd2002620a22894830a19b7  apps/admin/src/features/commissions/index.ts
35f6c625020a503a3d632d874931e90abed042ec40e66e9f19e508c29c74cb45  apps/admin/src/features/commissions/styles.css
cb945c4d3dda312f69d787e77f16e5dc267fdbb78611c8277bb25e17d8ef899f  apps/admin/src/features/commissions/types.ts
631ccacc246dbb6a20e9ee3ef5389c1520d0bd3d02cd0d23e03546ee2d700720  apps/admin/src/features/commissions/viewState.ts
5a9dc7b01307ca58eba936a7274a57e5d5f4186a81c1480c4291adffd88dd57f  apps/admin/src/features/compliance/Materials.tsx
1925723ffe3a113f20387d4f1192fa311e88f1f9f4eeb90e76af9fcdb5a96a7c  apps/admin/src/features/compliance/Policies.tsx
2649d1bdd7c5ae5c943cb228941c6b6efe9fb014fbbd8b468a4baa4a676214e1  apps/admin/src/features/compliance/Usage.tsx
46565dd50aa75455b6ce3970eb359cffaf1f3f0b03e134c116372c074b271933  apps/admin/src/features/compliance/api.ts
27320019d1c82192c9cba04280c50afb8efe56457f4a3a6def1513252fc837e9  apps/admin/src/features/compliance/compliance.css
90b14afeb214ba0b0000a3537f3e9841fa56088cc7d2ab3f2f6a75f44ed50624  apps/admin/src/features/compliance/forms.tsx
4042da5a63c971b86ca869dd778ba0143bae148726d07a4cdc03397eab4bfb0d  apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx
8b0d2c2320697d9759bef2684b641235959bb0bca318a89b3df492aa34a1b696  apps/admin/src/features/contracts_entitlements/ContractChangePanel.tsx
c10f9c63118ffe5ce970a6c0f8172d375fa5dcce6122cc512234dcb53a8d0a69  apps/admin/src/features/contracts_entitlements/ContractEntitlementDetail.tsx
5c9e40687b5c2d4f8ea5ef18c70e850c09fbfdc40355e81f605647baba6904d5  apps/admin/src/features/contracts_entitlements/SignaturePanel.tsx
e07bb84f531abd2f3ba15b80f91d314895c2f44a38571df650df9e216a29750c  apps/admin/src/features/contracts_entitlements/acceptanceCommand.ts
6a609e991c059da865ad08c000453baf3cc9351c66216eb56aec23c5abdef9fb  apps/admin/src/features/contracts_entitlements/api.ts
5bc62dd30faa465d5b1e2944c5fbcdc0d59061ded05c4a1075507a5e8d9dcaa0  apps/admin/src/features/contracts_entitlements/commandReservation.ts
5458ad4db0fe3f8862a6d6c42afa9029d3098e34e723298fc4b58a3dfdbce6e4  apps/admin/src/features/contracts_entitlements/contractCommand.ts
3bf8d061bb0ee15c2c39cb7205ba32a079a2c7e1349616cb107a9119e5c5cb7c  apps/admin/src/features/contracts_entitlements/index.ts
94dd6681246aa2e23870d5d12440d0cd2af8ab724428353aa98ad65774dcaf1e  apps/admin/src/features/contracts_entitlements/renewalInstruction.ts
0a61ad9926247c3db3137685ca64e47e5647b848ba2041994c93e2e122d72a32  apps/admin/src/features/contracts_entitlements/styles.css
8a0f329551108ce943292c70dd4d32795b6b29febd35b081deaf33f6419c4c29  apps/admin/src/features/contracts_entitlements/types.ts
230986fe9001b2a36e89d018f28a37172511c324ec260eef390058172e4df5dd  apps/admin/src/features/contracts_entitlements/viewState.ts
3d949da74723a1803b0174bd5b5016a44fb20454181e7b87aa1fde66ec8278fd  apps/admin/src/features/crm/Drawer.tsx
397835f937dfffbf5230c618974b350c522c63278244f80185c6a8270907f08e  apps/admin/src/features/crm/FunnelDashboard.tsx
b215aa218838d456e2878f865dc7a7a7eaf335935821a1d6dd13eb871291c1bd  apps/admin/src/features/crm/OpportunityDetail.tsx
d789aceaa4be9413b364e3f93d82d9127c99b4407e371dc7fc89edc3e07a5cd5  apps/admin/src/features/crm/SalesWorkbench.tsx
ab9e6a56817291897e4d9c0dc649ae8d6193d706abcd425fb948b5a823c5d321  apps/admin/src/features/crm/ScreeningDrawer.tsx
1ac32c8b2adde463a9d19bbf75400d10c0b7d5ef0f264be5b27d4295095ff9ae  apps/admin/src/features/crm/SourceCasePanel.tsx
d3e2817e749b2319930ef445bda335b887bb69556f9caede2644497670b8a7b4  apps/admin/src/features/crm/SourcePerformance.tsx
9fc602708417ac560cc69c820cd4626c1c48dee9394074c24cb9afee0bfb3e39  apps/admin/src/features/crm/SourceRules.tsx
61601aaa6d71c8ae05ca7d3e56997088f91e842aaac1e8949219848b6174f5c3  apps/admin/src/features/crm/SourceStatus.tsx
2fc32b7e2731b916c6e410415efce0c10aa581f5583a37e566a95a81458f5f09  apps/admin/src/features/crm/SourceWorkbench.tsx
283f02121555223fbe140d52bf7b36e2278ab88439c9a454a77301505c4dfa1a  apps/admin/src/features/crm/api.ts
87881fe94d3bfe02626f908867c938c33b2eaa02b3f7b38935a928c2acd328f5  apps/admin/src/features/crm/index.ts
1c6da2226cc8a72905c5f374dea52ee14e32f706c53fe92cee519007fc2d5b38  apps/admin/src/features/crm/sourceApi.ts
98dce4a8c6849918f5d0c40fa6ec0eff9d9c570cb0036978ad47fc8a4188240d  apps/admin/src/features/crm/sourceLabels.ts
f1b434a645e7ad651977da253226766d16a90abd8694d24ac6b8e9f109f6dab8  apps/admin/src/features/crm/styles.css
b6b520a1a4ac339a488986cbe6e631edb83422f9490f03ef9628652701f0dd50  apps/admin/src/features/crm/types.ts
bc6cc3c2c97de2c6fd072bb161a27e43471299c6f406551c88a09d6cee17cee2  apps/admin/src/features/crm/viewState.ts
f4eaf4f727217ad18f1ff96a8582170b8739f9100099dc3d6fea5546a426aef9  apps/admin/src/features/customer_identity_application/ApplicationQueue.tsx
7592c08ac56edab7554aadd7b32a1a34cc481762d6cabd86f8b7a1dc06de1574  apps/admin/src/features/customer_identity_application/ApplicationTimeline.tsx
8752d85ae3839a3753bd500f6af02cea98c4c01bff5e96d4e156dbafc23383cf  apps/admin/src/features/customer_identity_application/Customer360.tsx
f8408f57364b19bf1bc70a4d07e7dd8718f4805da847646e725f9f7dca9be2cc  apps/admin/src/features/customer_identity_application/CustomerSearch.tsx
fe528c09f290ea1fddc900baee336aeda9b1f83f6d6d55e74e27899ea8d6037e  apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx
aa07ab8f437ecfa79813a005c0f1a7e431c85aa3112a0ef7993a90cd1182e23b  apps/admin/src/features/customer_identity_application/MergeReview.tsx
6165543484c0939d6d523d777a040df46ae16daacb23676a593f948183c258b2  apps/admin/src/features/customer_identity_application/RegistrationQueue.tsx
ddf40d3a371a074677dc10e4c85070ab1f071cd61591a1b6c9a07de8a60f2f69  apps/admin/src/features/customer_identity_application/RegistrationReview.tsx
3ecea577fcb21b81450a3f69b6be783439e52761bf65bb41957c57d10a4b18b8  apps/admin/src/features/customer_identity_application/api.ts
b2a586fc311c67a1a13c1db292096a0d22ed0627b1d8b2e5e20d09da474464e9  apps/admin/src/features/customer_identity_application/index.ts
3783b8dca185dde156ac130a1186d08eccb3813008e1a7c73e6f29cd5ba96334  apps/admin/src/features/customer_identity_application/labels.ts
24b5a8bf4972e571879681b4c83b8f0e995c51a82205a3d1cdd47a778bedfc87  apps/admin/src/features/customer_identity_application/styles.css
7548e3040ca1b6feb51781faa31ce4a2518e32545bd726911d163d9f316070b1  apps/admin/src/features/customer_identity_application/types.ts
9c5dc27e85296b7f772c4dbd3acfa58281134ddc4593dd67ff5acf60fefb086b  apps/admin/src/features/customer_identity_application/useCommand.ts
4dcf7a83bcc754b78fc754acf99d66cbbef6a1093f9ad84dd85d9fce9b271fe1  apps/admin/src/features/customer_identity_application/viewState.ts
d9da95b69c8def70a9f10b9a1bb1976ab32ca40873f0685f813657e901a52a36  apps/admin/src/features/decision/DecisionDetails.tsx
f289b31412180719044be9b4e371db049fc984780efeb651c6a2f8af031a4ebf  apps/admin/src/features/decision/DecisionInbox.tsx
9b8f51441cc1b3c4ff45f74082899391b39fda305bbc092d96e50cf267ae7950  apps/admin/src/features/decision/SourceRepair.tsx
8681ff7aafb8a36516a3cb82bb8a6bb400f8c99e15703dc475832c5dcb4b6277  apps/admin/src/features/decision/api.ts
ac215aef5ad032fe0d836507dd62cfbced6fb5b50557ab1d4b15d8f21445e8a3  apps/admin/src/features/decision/styles.css
c5f5a0f5629a06621c3506ee33de97df3d24605463cb214e4a50db1e2cf035e9  apps/admin/src/features/decision/view.ts
d61d31071d0bc15b4dcde7e5c3d060581e549dbbd6b2e64f443868d6114e98b3  apps/admin/src/features/finance/Differences.tsx
92833b57d1ce22ca817330dca6b8a8b6c301ead0465b880d8e5fd0e49fd8f8c8  apps/admin/src/features/finance/Expenditure.tsx
47070059c0658d5e829457a0ad4cb7209e9e749ac82e295e5c53e608ffef8de4  apps/admin/src/features/finance/PeriodClose.tsx
ee485f0dc7fbb55a88ee5fced3bf6ba1554702190a87df04168b650eb54b8eee  apps/admin/src/features/finance/RefundDraft.tsx
8dcc1f2c5e1d5ecead14fc762fe53fd91f3f00798d975515f24a960ad9012a7c  apps/admin/src/features/finance/TraceDetails.tsx
a6f6a54de6c7670242116a2f7fac27b4fa83994d6fdde84c27671d45eb636308  apps/admin/src/features/finance/api.ts
2b70b1f15a5a59d06e016a30d664da493e01a6357f6de3e9aa6bab9eb6e55eb2  apps/admin/src/features/finance/workspace.tsx
0377c2c37d7d105df43827333a59c7d0c1ef338868d273a39d97a63dcb790d57  apps/admin/src/features/finance_control/AuditEvidenceWorkbench.tsx
92d1a93d6f8a29cbd08d2a8e5b1f0917a24ccd9d8c29279d8a9c930ac3d13a71  apps/admin/src/features/finance_control/ControlExceptionQueue.tsx
ebb3927238e158e3e6af1b1d607ff5c8d884900d127f571539ee20e5f6426f99  apps/admin/src/features/finance_control/FinanceReadLists.tsx
9f5e3e21a638a5fa1a1559b8053b973d3744d33bf5375c5738ee908302b7d7e5  apps/admin/src/features/finance_control/FinanceWorkbench.tsx
7f41999cae74f85c36e2d628a9d91c579a1b441bfd69762bc8f2bc55dbbbac30  apps/admin/src/features/finance_control/RefundApproval.tsx
57ff69c27b19fa0903cc998a76d078be4deab6447d01daa457b7fa1dd7842f67  apps/admin/src/features/finance_control/api.ts
4474829f072ffb1522663a301c226ce53918bbb92e72e3d11a18047a74f618a2  apps/admin/src/features/finance_control/index.ts
ddca7abc9ca93cbfd6146fb8c80f8bc66fe404116bac25f61cfffd0d1213da30  apps/admin/src/features/finance_control/styles.css
86b357fafb196b2907e305aa8431577a924f6b389c955e07d7e08458fd425bc0  apps/admin/src/features/finance_control/types.ts
b60dc3b602d1bd9594947c8bc88076a22fc5e5352977d50aa9bf7d979ad1634b  apps/admin/src/features/finance_control/viewState.ts
93dfda68c7ae64293cf4b2aeac87dbdbbffaa77a9fdd737ef87ca0e15e2ae21a  apps/admin/src/features/kyc_suitability/KycWorkbench.tsx
2b5df81f6e104d2e31d77e06b9eeed7b90c36cc46f60be346aacef733576922c  apps/admin/src/features/kyc_suitability/SuitabilityDetail.tsx
36418afab6bed42a243397a677c753add23c85e5ea8c335a5f24a1a5c918e143  apps/admin/src/features/kyc_suitability/api.ts
83711253edb977dad6d253d00144afaa1aa8e1c18b0728ce0ac407b62dff87b2  apps/admin/src/features/kyc_suitability/index.ts
88bb64d7209a9834de2408a4e4a0e84ab36137ae629b7b880203b432eb3cdebb  apps/admin/src/features/kyc_suitability/styles.css
a69487148b3aea9df7eef6b8e61ad340190cdbfd268c8b1fd3173e83295b5417  apps/admin/src/features/kyc_suitability/types.ts
224edb0abe6aac92b82eaaa1181276f5f2d12172f709e29ee0b9172e75dc0bd0  apps/admin/src/features/kyc_suitability/viewState.ts
e21ce5e8706ebbff509125dd0d826a8152ff10336cd0bc3ffe5e473f6279df8b  apps/admin/src/features/legendflow_delivery/DeliveryMonitor.tsx
f0868ee14d3af1ca9233379cd4cd520414860bf97348386ff17dcfa1ffc74f01  apps/admin/src/features/legendflow_delivery/RedriveReconciliation.tsx
d172525f725dcf44248869816fd1a8087a1728c024397241584c035df288c0f1  apps/admin/src/features/legendflow_delivery/api.ts
c9d9513b212ff94c652679f20e194cb5f31da9fabebe76c68ce74e78ae553a29  apps/admin/src/features/legendflow_delivery/index.ts
de515c817ff4f3d02b78913633f4603f32c02c3e77d1095778f1db2b6dfcb83b  apps/admin/src/features/legendflow_delivery/styles.css
3d94903da4e9970444baef45225bcaa8b80ba9a43f2ec24edada549f09685f60  apps/admin/src/features/legendflow_delivery/types.ts
10701608d6329d3e06dad1ab989781a3c868ae4561df637f081c0ea2b800327b  apps/admin/src/features/legendflow_delivery/viewState.ts
1b305e997d6dec6aa3903f553a2279ecbc1b19271428bd552446c678ecc976f0  apps/admin/src/features/matching/AvailableServices.tsx
c9b199e684296fb923bfb3d4b9f42206ee02baa0f17e51338922a6a9accf9525  apps/admin/src/features/matching/ClarificationCase.tsx
776af21d8ab1c87868b2c41b254b13103263de99e4531b9bed6e9f8ef1a3e0ae  apps/admin/src/features/matching/ClarificationDrawer.tsx
b7b3c7dd2ce5b6cd953885503913ee40ae3e8ebf62213812413aef851d8371ed  apps/admin/src/features/matching/ContractImpactPanel.tsx
c85256cf9391615906728cb64b952ce817b4dc73f988d2d63033f56a909c57ec  apps/admin/src/features/matching/CustomerProfileFacts.tsx
7e7e6fe48a16e8b152571d388cba191915dd3e88cfb14dc2f10fa3d814f62282  apps/admin/src/features/matching/MatchingScreen.tsx
4fa38ffba3c5298f4575c4dc0ab5b35794169dff971f402f81878498e1248caa  apps/admin/src/features/matching/judgements.ts
8711af48d24db42a51183471f76aaecf498fd5e5402f7a56d43c653b177a9aba  apps/admin/src/features/member_portfolio/ExecutionOutcomesPanel.tsx
ce9fe2f29518f119bf3c98a0a402d587ccb27e86448801805259d892eb0f9337  apps/admin/src/features/member_portfolio/MemberPortfolioScreen.tsx
5f0382fc2645c8e2545ca677d69b5b467ae41571ffe58573877552c70302be56  apps/admin/src/features/member_portfolio/ReportEvidencePanel.tsx
6a9f2c6345b44bfd9c6564ffc69260acc958bfe1d93957a313c25d54abf1c209  apps/admin/src/features/member_portfolio/api.ts
1f934ec77b8ce2e77ac0c99f4aabab5e5eec90078ea55d806bcc230f2df334e8  apps/admin/src/features/member_portfolio/styles.css
2b3860721735d2c476c91f4a76fe5129ff82a5d5a809010f4829d4127cfd9115  apps/admin/src/features/member_portfolio/types.ts
a25093d960830f706ea557f6bc5a1758180d7937974f98ba12dd1293c0e0dcd5  apps/admin/src/features/ownership_pool/CompanyPoolWorkbench.tsx
00f6492e51fe21d85c0759afa09018f4aa10cba3ec3d96d95d9d0e28ecee7469  apps/admin/src/features/ownership_pool/MaintenanceTimeline.tsx
189015620935ef51271e506086d2f7eda4e287ca16103933318f7178b4e194d4  apps/admin/src/features/ownership_pool/PolicyPreview.tsx
bef56f966db5b7b8631fb2812738d0e0c98f12507ca1606179ff461b12914ca2  apps/admin/src/features/ownership_pool/api.ts
c842e9f1d06647c99a23a242418cda2a9dd07cb19bc6dfadfb570265cf36a812  apps/admin/src/features/ownership_pool/claimRecovery.ts
2728e57746beb33de20993a1d5871bb5c3bb7979ef6a9cf179d3171c27c28c6c  apps/admin/src/features/ownership_pool/index.ts
5b0eeb0a9de98d858a2a1832da128d2406fbd547771c2f309803b6ee99c423cf  apps/admin/src/features/ownership_pool/styles.css
010874d7eff829cf404d6b5575467a2a9da6847b141d0e7b7378e5821fba3858  apps/admin/src/features/ownership_pool/types.ts
185a9583c5e37d9687d5782c954a21456fff8a1c778ba7e35c7d57a02d54b2f2  apps/admin/src/features/ownership_pool/viewState.ts
03d1e4c451a60fb5e43f85759f0dd7cc434a68424455f78615d0f9a00bd8ce53  apps/admin/src/features/pantheon_intake/AdapterHealth.tsx
1784209ca312b3a9e7612922bc1e9c758c8a516a885eea76d03c241066e6d811  apps/admin/src/features/pantheon_intake/CandidateQueue.tsx
47e53dfd83253f80dfa422ed7cd33a0538dc9e6486c5f379b830ffc0c5e4b52a  apps/admin/src/features/pantheon_intake/EvidenceInspector.tsx
35f288b51712e590d7cae22f93f35c64cd7e9ce5ba06c900ad5ad437337a7fa1  apps/admin/src/features/pantheon_intake/api.ts
765bcac06f18281415eb0376cff0f27cc5946bee3eee03a9ff179dd88d25f4eb  apps/admin/src/features/pantheon_intake/index.ts
2b335252114fa1a321f1f8e54b5d811f613213a0c28fd17e841b434e1992fe6c  apps/admin/src/features/pantheon_intake/styles.css
9b8a67e1d63e641ed72f746227d305f5d98e65ef6152afbfccc2142710a3ddf1  apps/admin/src/features/pantheon_intake/types.ts
3577adbfb38744058ef46605a3e1bf31f703480184c391080e6ebb4cd36b2cf1  apps/admin/src/features/pantheon_intake/viewState.ts
f626c6bdd0dd35333a092ed90f820f7df5990945137020c93b55e8119e96182b  apps/admin/src/features/payables/PayableWorkbench.tsx
787922e71edb35ce5b32866f8a3df1a61bae5bf8b056f22c88bd0d151f89e4ba  apps/admin/src/features/payables/api.ts
fbe40f02fd2042a0190dfedf04cad2a7f01366ea6d0c8ed06665030f0b604dc8  apps/admin/src/features/people/PeopleWorkbench.tsx
5bcfbbd3b4894f773729e897b3fc2aa28965585216b3c755f32eff752775e266  apps/admin/src/features/people/Ux5ScreenPanel.tsx
0fb9b21fa2182e88cc80af1e62de8ffc29c866d95aab8cc3466c00fbc9fab0e4  apps/admin/src/features/people/api.ts
cd568cea2daa53178cda70b8d877af0a4e8c19e33c5e28ad0de04555d6ea17fe  apps/admin/src/features/people/styles.css
1dd3c28f7bd4f5e69be97fce1f7e81511e93f63b8ec33471ca525420595ad5e2  apps/admin/src/features/people/ux5State.ts
7e1e7af4c367110942ccc05492d3448d78086b743a71e6fa531a088539e4dc40  apps/admin/src/features/pricing/FixedQuoteWorkbench.tsx
0fd83bf3031ef3be22fc55e95e83604d13d3fa164bfaf7ab50d7a9985fb8acde  apps/admin/src/features/pricing/PricingWorkspace.tsx
185925d8cf6f958fc15486d6cb20a6201be0a25f2898633c1711c22dbd4f1a79  apps/admin/src/features/pricing/ValueAssessmentPanel.tsx
dc17a286f07cf505035d178dbc3a0ac1fcebfa935ea941afa30194ef4a8dc728  apps/admin/src/features/pricing/api.ts
217a18e159af32d766d23236b0a83790ae4aa3f3cbedd6e9b8c0d7e8cd9d8ebb  apps/admin/src/features/pricing/assessmentHost.ts
faa4eb144450167987971e7340b20d93e31a65b5f174f3acad2cb11d81627c7b  apps/admin/src/features/pricing/assessmentView.ts
c38e52f0662e9479dc5825b37b3b29b8372613e970a8c8595fe35f274d2d5149  apps/admin/src/features/publication/CorrectionWorkspace.tsx
2970eea44f31e36d5cc8ef47f25550960f9e4472b759b76c3dd4e86621b04e4a  apps/admin/src/features/publication/PublicationMonitor.tsx
c10eb557de6f4207e6b5c2393166a9077b9f1937ab4c97c9aab6e10579aa88cd  apps/admin/src/features/publication/RecommendationSeriesView.tsx
ab2cf9b5f58b902da30bf3b8deefea6f8cbe1ba3bc3fb8c4ac42d3f0cf8717b8  apps/admin/src/features/publication/api.ts
f27bac29f156df5f7fdeb7c0e19087f7fc1b8b9ff00262fb829c9881882612ac  apps/admin/src/features/publication/index.ts
bab72d9e6f1c42c4e7926990710bd4fa67f7507f7cc8e347dc28e147e0122aad  apps/admin/src/features/publication/styles.css
e59e5109a86cb985cdca815eaf0b2f4c8057249d8b4be8a0f7e5bafea63139ff  apps/admin/src/features/publication/types.ts
aefed3ca95b533db7f6d35a98f340041b44bc6f11d4f624d1ac1a63eac692dd2  apps/admin/src/features/publication/viewState.ts
76f34d37dde2f18025a27e0adfd55efae92e9207f8267c39dbba472a6cf14cc3  apps/admin/src/features/recovery/CaseQueue.tsx
4a29f0e2515d0a19d03214b58a0c105971b105d66309febfc479f483cf5c9466  apps/admin/src/features/recovery/PrivacyRequestsWorkbench.tsx
4953e336397495ffd21aa5c3c1887172beba83bcef242a0232df6c94723473cb  apps/admin/src/features/recovery/RecoveryDrillWorkbench.tsx
600fcc8f0bff33b7d60dcc8cf151d99678bc5cced0c4bc1016f74dd7b9c16284  apps/admin/src/features/recovery/RecoveryWorkbench.tsx
42bccfa9907ed24607f9ff9ea5044d0ed77a9326fef4bffd028c8c9968cf1255  apps/admin/src/features/recovery/Resolution.tsx
0f378ecf7740ae3c6e2f567bfae6acf07df780ecb768340aed556412ee13842d  apps/admin/src/features/recovery/SecurityIncidentWorkbench.tsx
568bb3cfdde248c64d0fa78157ba3a71360f7aab9263e42bf472df1074276f77  apps/admin/src/features/recovery/VendorGovernanceWorkbench.tsx
980c8681c967af023ce1981b2055e76dc1ee6390a856cbc85c29c73810e09cf6  apps/admin/src/features/recovery/api.ts
35671f095673cf28ede1b444fa654ebe8bf7dd00e47aded99376adf6d02232d0  apps/admin/src/features/recovery/drill-api.ts
8cc4ae7a0806bf7a15ca14696059d3afc06984805107a7a8a07f220b15e156be  apps/admin/src/features/recovery/privacyApi.ts
91b5cc403da58dc0ad464094b51c95d001418a7454ea9a8ada6405dc1ad4c8f4  apps/admin/src/features/recovery/security-incident-api.ts
95f5bd0b3db031163542c1efb83be2620fe85e38264ca2af19d95515d1bf17c4  apps/admin/src/features/recovery/styles.css
1fce28f083c41f1b70c05c8d8edc8d4df668a2e5ba05c91db77d2f2b2ec766df  apps/admin/src/features/recovery/vendor-api.ts
b389fe08febdfec38ec67c647b792ba217d8e8d95f6f5a46de4d4f40f0001f0c  apps/admin/src/features/recovery/view.ts
0c3334bf5af1d5095d526d8ef7bebd4154124dc3b2e2c6a8cbf340f34da09a0c  apps/admin/src/features/report_signature/ReportWorkbench.tsx
d73138b2d9d6f96f3f8c3a9693a8706a71812e684dc138d503811dfe2e36e10b  apps/admin/src/features/report_signature/SignatureConfirmation.tsx
ceb70fe8376612460beb5f90d0bc22ff41d57e830ee290e47c64c3ffe7ae201d  apps/admin/src/features/report_signature/SignatureEvidence.tsx
cafe8fceff0ceb607855b03ad82e3d73a094ed3863c2c23ccafcd80d53ada9a5  apps/admin/src/features/report_signature/api.ts
f0287d4ae9f06fa52bbc4c1c0041f05162101393b301656d2d66a163ad1f4bff  apps/admin/src/features/report_signature/index.ts
68868dc553f779014b73531c212c67c1c0fa24b849feb68892c4150e1ff02afb  apps/admin/src/features/report_signature/signatureRequestRecovery.ts
c8b046c6c07cc1d954cf8a5fdc7e110eaf4716c8ea1066163f18bebe670febcb  apps/admin/src/features/report_signature/signingPreviewSession.ts
c26cc3b8c94435aaefb4de34b28c0b4736de9e6752c4c49f360d266009f58bbe  apps/admin/src/features/report_signature/signingQualification.ts
6e404ed373ef69ae9082a405f3c57eb36868ebd3fe2044bbf5f4f8a0abb56f83  apps/admin/src/features/report_signature/styles.css
17d64866001f8fe26f22eff7b835aa6a8096634cc449786872826eb4e4184e68  apps/admin/src/features/report_signature/types.ts
d386ef8a8dcba53c1efc361d7f3c8a2edbed035fef787b1e16821bb76750640b  apps/admin/src/features/report_signature/viewState.ts
869396fbf710b3f6f139ffc61016e93a2ee8cd453b2a06205b2e68beac9b1bf7  apps/admin/src/features/research/ResearchForms.tsx
89424fe375cefbf27da6fa6380fbfc272490a9119ec577aa8b17047d78975170  apps/admin/src/features/research/ResearchWorkbench.tsx
2c4a34d1076e16a9e25fa1f24cb1dc99dba2a7ae21f465d8f19350b5a6724e25  apps/admin/src/features/research/api.ts
d6a4f1b5a5878b524c6dc4f3292d8f255a5fbdd697da3deae7b9e1fbbfccda70  apps/admin/src/features/research/styles.css
3d316f88733707a8c53ca52346fe53acc2dfbbe96ee631bf8f9ef3a5d9d9f2eb  apps/admin/src/features/research/view.ts
882f6716cf3a7c1681e22a1b74b773b3fa6f472274a7fd4e28a122b6a5b9665f  apps/admin/src/features/service/CaseContext.tsx
f2062ad4895d21f2ed15f0af34df549badf5f06ebfb839a773e6fb3a85138229  apps/admin/src/features/service/CaseIntake.tsx
10dfc1f15dbe59f7d6c8de23e25718a84f25ef31613cc98616950ef8c1591eab  apps/admin/src/features/service/CommandNotice.tsx
04f09dc729c22f99b163e4f1129920d445549c20efaa4897e657982cabbec351  apps/admin/src/features/service/ServiceActivities.tsx
02fc854a3eae00b0b3950267d7161e69eecc113e41358c3c2f8ab9b2ee253d60  apps/admin/src/features/service/ServiceCostEvidence.tsx
b50d079c992d6662037969ffda6b74a06108e60b4ebf41fc3526837f082eea58  apps/admin/src/features/service/ServiceFulfillmentWorkbench.tsx
15531e4aa572a4d92b32c925282f67138d9da80f80cff627037e3a88e0cb8c13  apps/admin/src/features/service/ServiceSchedule.tsx
4ac37432a0bf05c2c477b82e8660db7092ddbb743b976ce60e1ce1e41dcba28f  apps/admin/src/features/service/api.ts
4e000153ae4263edd1fa4304b3fee84cd38ebfb6d69feb0dcfa27b88c7b69adc  apps/admin/src/features/service/styles.css
c9c1cdb088de2d000eff4e49a7d3212c1e93a9f735021660e3b86b3147fde5ca  apps/admin/src/features/service/useCommand.ts
62f6449e0073fef5ec3084bc5f13fbde7ab2f276d9271cfe33d821013c49088e  apps/admin/src/features/service_cases/AppealRefundPanel.tsx
87d5bcd6ed551126a77927182917e589c7c6e749ca2590da2ac4bda23cc366e9  apps/admin/src/features/service_cases/CaseDetail.tsx
81904f96c9155e675101c1a362662880ccaa142efaf993a12845f0dd478fff27  apps/admin/src/features/service_cases/ServiceCaseQueue.tsx
75d147d54ff46274e5487157e319a83e2ab0512e2b47bdd45f6d692b43f4358b  apps/admin/src/features/service_cases/api.ts
c828fefe58eb9d10a3766bdbb8842e83e5947ed598e45ac5c92c9d5f2077efdb  apps/admin/src/features/service_cases/index.ts
24bda08e18521d39c5439b834a044a8c80b461d734fc946095c775c22f220479  apps/admin/src/features/service_cases/labels.ts
2908e756f7c6c943f7f1fb83feb33713d8f22792bbc9a77f13507c6eb87ed36b  apps/admin/src/features/service_cases/styles.css
308399b6d8150324c4b2d4f4ca6ed83cb4bc3444a024c49cf74177f76170d445  apps/admin/src/features/service_cases/types.ts
9d78e8f83d1801ac20f41101517c342f3337067c01535ba2729c060a74aea671  apps/admin/src/features/service_cases/viewState.ts
0afea9b76ebe48c31c2b0e434328504270085f7af29d76b802b194d8bbb6b81a  apps/admin/src/features/subscriptions/CaseDrawer.tsx
98f15ab3c2a1b81ce17d5a7406c428e1a3a0c05f5a9a53065de1e17261ddd098  apps/admin/src/features/subscriptions/CaseList.tsx
bd7a3d3e3063187f686a0b70f4c75d959d940f235297b4eb1b68dcb9a60d99f2  apps/admin/src/features/subscriptions/Checkout.tsx
8eb9c0a74428e0552b843c35fe42a2c76c22145808ecffc4171f5a4908200a83  apps/admin/src/features/subscriptions/ProgressPanel.tsx
4e94734b35e163c706cde9ce880b82946af88972e967ba21e4efc6bb560d45c0  apps/admin/src/features/subscriptions/api.ts
fa5dcb112361c0610c82b33c6910c13e55210dd84c972d8ea9dca528520241d9  apps/admin/src/features/subscriptions/refund.ts
91b01ae94bd7925ca43baea41282b9c58f452c833d43887ba86f41fb5631e1f8  apps/admin/src/features/subscriptions/styles.css
1c07610c44fa17c6a03fcb774dec267fb3540d573ab71392a6b0d3ad744356c2  apps/admin/src/features/subscriptions/work.ts
0a2ed26b94a69043dd668d1dc90be42ddd2f398c5ef31c92d28159a08354c8c2  apps/admin/src/main.tsx
d9bb4398aae11e0ca39c6ecca73601c133a29c17238ac8c56aa602ab2fc29bb6  apps/admin/src/platform.ts
56503a35af4e07cdb95acd49480a76375638de9f6b6bfc64ce86e9d62a1483e5  apps/admin/src/registry.json
f8cd7f7bbff9b03051a9958a3d77f4bc36d4c52350fed430154ba14e4f5c17c9  apps/admin/src/screens/audit.tsx
c972ebb034db33b5922eaa86e33847b23cefce20b797dd8fbc500c0710e1ba45  apps/admin/src/screens/candidateDecisions.ts
2de206ace6279576e613c68c63684285ee01000d16660aff95bf50c6a6e3a705  apps/admin/src/screens/catalog.tsx
985d204c46d8021c6615cdc17df1cc07797ec33914e62ab13f748607911598df  apps/admin/src/screens/common.tsx
3bc668b86fac43e3a8de3410271cbf48d976729c5f77a8c95e08e946a98ec9ef  apps/admin/src/screens/compliance.tsx
adf6e3c72a8ee770a5f367af78fc18106aaa98c83f519141d3bb0770fa7b11c1  apps/admin/src/screens/finance.tsx
28d4f33901a8db53cc762fdb8c584a9fc6597b7a1f77fc636c222bc42fea948a  apps/admin/src/screens/index.ts
7276bd92cd61708aad0c2189ec360eecbb7dd60a2566c62dad22c82c7e62a217  apps/admin/src/screens/onboarding.tsx
3d32399c722c19939f7bb8e43cea99b1f552b3a0944ebfdd8fbb4cd81592947d  apps/admin/src/screens/operations.tsx
6a11f7a2928afb4f4d1e94e08b782f56b2bf18360acc8c1ce07e7b61932e7013  apps/admin/src/screens/research.tsx
d24a4a8a241dd2a69b741e8e61f484a229518df3b8b0f0c5439660029ed84884  apps/admin/src/screens/serviceWorkspace.tsx
6873a29e40f3e5629f37ce1fff8d5c5e1ff00ccfbf6b40c2befa6cf86d77adb3  apps/admin/src/screens/subscriptions.tsx
e92ce42d5bd9d9be41d9d32b23814d6607971256228ac899d4bc67d24a522c78  apps/admin/src/screens/suitabilityMatching.tsx
74725f9226a56a9dbbf82cbb80632a3724a79c05916938df7be2b91ebff813c9  apps/admin/src/shell/assignment.tsx
5e9de263577b79336e073bb1ecf5fd0749718ad13cbee5189bde92a836d3a37d  apps/admin/src/shell/drafts.ts
51682ef66d558a3b9151c215232d178879fda3261a106208197fd388e58fca8b  apps/admin/src/shell/runtime.ts
052f2e37557d4e7c9e93c8dabf2e42e4ff9d70d28923c8c6bec0b0782501f2b6  apps/admin/src/shell/states.tsx
3c2831cf38c868f402e0356eb382cd2b7e3304d08fe300635f65bbb42878dbd2  apps/admin/src/shell/workbench.tsx
35e8df08b9687ade5a92fc733b12860b0d9de13c0a2045acbce8a9f83595021e  apps/admin/src/styles.css
65996936fbb042915f7b74a200fcdde7e410f32a669b1ab9597cfaa4b0faddb5  apps/admin/src/vite-env.d.ts
93369eebd43f840507633454b0b9258736cb49cd5fa6e7d0cb33c1582488c77a  apps/admin/tests/aml-fixture.mjs
e0662c9ad64f3ce8dd0923e36face0c82eaec43fd3d77745f477c1c9d3da185f  apps/admin/tests/aml-layout.test.mjs
e197cf9e232866720e11a8637879df5977b1a8a6b7a83fbb8215ff2d258654c9  apps/admin/tests/aml-status-export.test.mjs
58e36ed2e67af9282d9f494dbd555afbdcdd3762a45fb4889aa5c9b98ca5474a  apps/admin/tests/aml-workspace.test.mjs
36b8da9602b2ea47d8432ad2e642cb076245d2dd6645a3ad5b6b4b963628b80d  apps/admin/tests/audit-ux5.test.mjs
d22b67beb8fbb4579b6f4e9bacaf620e925debbb55c514d61864c536a25b1d43  apps/admin/tests/catalog-host.mjs
ebd2474586594f5bfc243599159bcb1955399c0d6a079544a300f0f19669bd16  apps/admin/tests/catalog-layout.test.mjs
5603d76251e9561ff68ae4c2a39e0e596349c598fbf9b7305446b32740f7b60c  apps/admin/tests/catalog-subflows.test.mjs
5cff4ab28365a7c857a24da86d39065a957e44d38ce8eed7794d25580b3a214a  apps/admin/tests/compliance-usage.test.mjs
c1774bc0063594a0c2a20a826a54370080e0a680d077ceeccf76e5a5483ced68  apps/admin/tests/compliance_bridge.py
291e35dc047031f6e679aace7d4d7f91ebae18b328535e91120a57f8e41e6d4f  apps/admin/tests/decision-layout.test.mjs
6fd858fb3ad7077b6b6c87487c59b48df729ee5d4d4bdc0687c57e48046a0645  apps/admin/tests/delivery-monitor-layout.mjs
19e4dad31acca68274d8c941d2c29f4f38860309b621de9e94d6476b4cf0010d  apps/admin/tests/delivery.mjs
70f60b2ed0bd1a79a0dcab321f99b06cf3f9b77441934025cdc77c76d53d5815  apps/admin/tests/expenditure.test.mjs
8eb8637c274a039c4ea8e67a5d4e47098b94d5774d105be2da667317902c8b58  apps/admin/tests/foundation.test.mjs
9956870102504fc210cb86422450c03612a1f9e092784ec9550d5921918adbae  apps/admin/tests/ledger_bridge.py
481763b7d8fb2999158be1d4a615e47b2da214b340376a261e040fc2d2b0afe7  apps/admin/tests/matching-context.test.mjs
306ed48a479d6dd1d144fc116321cc567d112189d0aa7bb7066ee8cc84653c22  apps/admin/tests/matching-desktop.test.mjs
e1e227cdbbea7ffe578f206ebeee436ec0c4c6b634026be7d5ddc17e83a9be66  apps/admin/tests/matching-host.mjs
79ee68e22ed63f4c7bb8a7632ad5299c77073fb466f10d493672f817494e5a09  apps/admin/tests/member-portfolio-client.test.mjs
06799f022f4a0ce2bdfc6b385725a83f050b09c504635b6513d33561409bc7e6  apps/admin/tests/opportunity-host.mjs
602fbfdc2623b115ec4e8735fa51b10943987531fc01c8bc8055f08ff68d315d  apps/admin/tests/opportunity-layout.test.mjs
3e7c35e50a367b441e959fe79ca8b01a4688419b2f6c4f371cfca8026f8a3708  apps/admin/tests/opportunity_bridge.py
d929ce83b27cb13e3d827364eceadb72bc5d5fc55b83f8eb4f4afed211e90751  apps/admin/tests/profile-layout.test.mjs
669cfe6375427bf4d8e40c2efaedfd275d2a8f6e9eddcc6e4880e2dbd856d8f9  apps/admin/tests/profile-review.test.mjs
334864479afb6e7146f0fcc52c330b4aa349bdae8b2535a5741f9fcb4f4e67ab  apps/admin/tests/profile_bridge.py
71469ab4b3af876ce8207bd804e4f0e2e64418f6b95853e231be265d6f42aead  apps/admin/tests/recovery-return-focus.mjs
6ae14ab77431cc4319eb7a5dad77d497062bf821d35f20329625134c74adc8d2  apps/admin/tests/recovery-time.mjs
7eb68357d6063e6f791933ef1ad2ad8bd4f20ee9bf4af1854de26384c8fed7d4  apps/admin/tests/research-revision-validation.mjs
92c8e99ef7621ab0e4e7309da13ae8f2078be8b69bcd8531bc501238634454b0  apps/admin/tests/serve-workbench.py
e7a96b6bce6af4465c00695254263bb2f114798529774c9187d9d4eab9e73fd2  apps/admin/tests/service-flow-dom.mjs
69977e79b05be42b39a836eae0df2f0a4b9126fd91b4b232da15de968dbd8201  apps/admin/tests/service-workspace.test.mjs
08e90a3030ef24ed6b01b336e2a8ec20425b18e68e2ac2737fd30657163801b6  apps/admin/tests/source-opportunity.test.mjs
de603314aff32dd7eaaefd233645c3de93a2ba55269abdfa50c82ada9c4c1b89  apps/admin/tests/state-bundle.mjs
fc879c4aeae94203bfab1652674e5a2ae8f51562758a04ae0d2917249a968e7c  apps/admin/tests/state-fixture.tsx
eac40ab03e63a3f56207a52e073830c185b9a6fd8f4bd1ba64ae979d80012995  apps/admin/tests/subscription-change.test.mjs
322de5a75444986d83c489c640711f0e3f769ac1e542ece16da03d64d76c7f7d  apps/admin/tests/subscription-layout.test.mjs
c43e7fb101fa635ac6af80a6f9a8b4908f7e77dd36c7887ec3e369c32536b388  apps/admin/tests/subscription-states.test.mjs
a169c2541eb58132b0ef2f61abde7c1e5533deb708c831e4e27a682d697d9292  apps/admin/tests/subscription_bridge.py
3c4c4a7b51d7547e4bc7ef61de50a8c204400b2c65142b8a682ef54f2dfd8290  apps/admin/tests/subscriptions.mjs
1c98ad3ff1d32b607e00d6beb2a911e43ae7089071763753bffcc8a8aee9af2c  apps/admin/tests/ux5/UX5-OPS/journeys.mjs
9aff0dc9f475eba5d4708316f2a61b0390052e6646d33713652d501862f1333d  apps/admin/tests/workbench-assignment.test.mjs
0959a10622f485ba1b31a4576083db73816a098c2c1762b340ecef83537461ae  apps/admin/tests/workbench-return-focus.mjs
58fcf4f9da4f3d871d9ce7f25970f3285f93ca8e2da9db5cecfc3561fd8c912c  apps/admin/tests/workbench.e2e.mjs
cb092dcb39a0edba506c99eaab43d132b59a718f42c810c76e159f188ced7ec0  apps/admin/tsconfig.app.json
770b4140bbb581e2dfd9ea9946ffc9c75a1d86ba7d2db5f77c83e37cbdf9d808  apps/admin/tsconfig.json
685349b45d89482766befdd73471ed5a87134df29914b9734cce57819c2e5c2c  apps/admin/tsconfig.node.json
6cae3e64a184971450cdd5833c8e3fd94d192ff9b823f28d95710299f5f1edfe  apps/admin/vite.config.ts
55e7096d9a1ea2df8586c45a4f58bcde20b2c10252d81556fd9d631a45f915e3  apps/api/README.md
7900d448f871247c8e7af5954eadadcb57746b9185f658798b6fde50a3cf04b6  apps/api/pyproject.toml
ee1322f8273aa0349248f6be2b8dc6d8a9ebfa09091ee2d11ec405967d384ece  apps/api/src/longhao_platform/__init__.py
aa22dcb36d53c64b37435bae0c8ff4471da8f3e9de967c14ca44f42db46b8afd  apps/api/src/longhao_platform/app.py
0c1555537a52a95d8f51e2c7f8e979a38f23148e0dbda7f96a5c8b6b18a28dd6  apps/api/src/longhao_platform/bus.py
3b80d2953eed71105f395e57c5bc4895fb40b83d15b4a0ae4d4792cdc0fb94f9  apps/api/src/longhao_platform/contracts.py
08738a96ca223019eb1eb4732d534b8daf214d49fb0704ae7957eca2079553d5  apps/api/src/longhao_platform/event_ordering.py
1718dc1aa2653046b7bfdccfddbdaa18dceedcac41a46d8338981ed676cbdf94  apps/api/src/longhao_platform/http.py
c47151d6fe931b4eabc52488107fee4ebb38d4693099e3e76b2fc30f06bcf1ea  apps/api/src/longhao_platform/main.py
64f38750b75e59683c4624577dcc07e09adb5f07262d01b9b03b88be2dc3fa1f  apps/api/src/longhao_platform/store.py
fbf60b9a8b2030c3600bcae9feaba6d854c30ee2a2a03da107b3de1e2eeca7bc  apps/api/src/longhao_platform/synthetic_identities.py
cb47a0dc2b5bbafbd812bf84f6a9a06e0e60821255e51b92a7977b377213b3bd  apps/api/src/longhao_platform/synthetic_projections.py
ccea9d952eae6f669f15e4315981113184b20b4621e65f1cfda6b7c2dec1c69f  apps/api/src/longhao_platform/synthetic_seed.py
8110676ed8a51d5a3d6b573369855d042a2c05c2d39a1377c69f4186acc6b5d7  apps/api/src/longhao_platform/synthetic_world.py
eaf989dada98b5bb2549688065b77cfb9091c35a7ec4c30ee67ff0822e54909f  apps/api/src/longhao_platform/types.py
adf143e67d68f776e323719ee79d6d315035d9a88c79df1472e3e87324469019  apps/api/src/longhao_platform/work_items.py
52e568993f6f2f9df7b0a0b9a258f58d614aff21d7c9b38184baa9e47d822786  apps/api/src/modules/__init__.py
66b5701c0341d6633605b474820d85b757eafec5364c20c667819f15c4dba195  apps/api/src/modules/agora_review/README.md
46211c04f778722bafda9aabe9c34e91f81aa40181c854df3918d6e90bbc53b6  apps/api/src/modules/agora_review/__init__.py
9d9b1074bfd9d4d2e0998a69915206ced044d07195ed26d693c94810633edb5b  apps/api/src/modules/agora_review/automation.py
443d436f8b73adda31c070ff598b386351aaefc3f34e37a82dd7092f33b3064e  apps/api/src/modules/agora_review/composition.py
af435e76b0d08167a175c95b88a1efebdaaf01f1b6ea514d2e9bd8ce42cb58e7  apps/api/src/modules/agora_review/domain.py
02dad175583ee96377888a147fdd1f459e07e5b9eddc505776347cec5302008f  apps/api/src/modules/agora_review/http.py
cd540835292b325771c2033f3767601294e54f3407043964b4d33bb59fd09f1c  apps/api/src/modules/agora_review/plugin.py
c84ba13b6edd2baeb3ed664ef895d3fba2dec7997ffeab05d79262dd5712a8ef  apps/api/src/modules/agora_review/ports.py
37384bc032f44c9e117ce773c491d4d267dfb06953e7bd2a26795185788f0fe5  apps/api/src/modules/agora_review/postgres_repository.py
281368d11205f3c06885501f2bcd72a6478096cc410021ef9fbdf769e066dd5a  apps/api/src/modules/agora_review/repository.py
22cb055d15fa9d72cee8f8142f2cbf28133b9919d6a0c61d5733f79ead5b936c  apps/api/src/modules/agora_review/service.py
e45385d34af5d22c8af42842a75d784f3b971e9f40e0aa84fda4887b78f5256e  apps/api/src/modules/agora_review/telemetry.py
65abfd4f3cf9509c5395b265b0974187a7edb896f078cbeaa7cca7502a10211d  apps/api/src/modules/aml_cft/README.md
f359ffd26d5a4811c63f5fbda4578e7cf20f678e2d8751cd6858934cebb8a4e1  apps/api/src/modules/aml_cft/__init__.py
32ad88e8be6c8a7ea591c0236f0808876d20009c20055e813a38bc66692badf4  apps/api/src/modules/aml_cft/automation.py
2455b141851cb0cc5584260bc2e59792133d86ea983275bc98e4776a6f0475a7  apps/api/src/modules/aml_cft/domain.py
74fc10628d7a7fbe109ca5532c8cdb16b88480910f891a972f13a7bd337239a3  apps/api/src/modules/aml_cft/filing.py
e522244a5eb23ebf9dbf69c45292665d54c36d5896d1014926779ad56303b05e  apps/api/src/modules/aml_cft/http.py
657ceef6d33343d89d8ef5261d02ff37497f103d67942927c0d9cb8abbae067c  apps/api/src/modules/aml_cft/plugin.py
fa91af476d3c526ac5c8cd6be07f8a3bcb9c3809b5b03720fba329b0e9408ea4  apps/api/src/modules/aml_cft/ports.py
b9a47496d0d7a69f3b4abb7260eea2d8d52f1e3b0ec702e6fc20f18452f25e09  apps/api/src/modules/aml_cft/postgres_repository.py
f8712060b71ec0db0efd90ae962af9aca83d46623e3235a3c724c010e6313361  apps/api/src/modules/aml_cft/repository.py
7ba6ab74a6243d1ae75f616a6eab4afc1ccf51e0e091c813d6c6385ed209c747  apps/api/src/modules/aml_cft/reviews.py
dd5394e6f33c024d907d161c056df816f699933c71560c9c7174c5ba6d76ac5c  apps/api/src/modules/aml_cft/service.py
83f43432bfc6ad98d9b1bc23bb4a608a2e0ac8c122d0484d39ee3f050df15690  apps/api/src/modules/aml_cft/synthetic_filing.py
5e257ac5d4fd633d55c7c96432c99334b58918e5df166bd4f964dc875d8888df  apps/api/src/modules/aml_cft/telemetry.py
a78bc67f75e6ef21d14bd0e3e6ad5873c5da9044e252c1dcdf0957bfaa109475  apps/api/src/modules/analytics/README.md
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  apps/api/src/modules/analytics/__init__.py
10b51f54c403fbed23483a5040a8c00e1bde07ec0ca3b5d33bab6c1e5c4c614a  apps/api/src/modules/analytics/cost_statement_port.py
8d037cd53ad74d5f5758d33132137af74ed5bae108509426ba90934b274fdb6e  apps/api/src/modules/analytics/domain.py
f8592d96bcd53a266d6afc0d1db0e3b1751d6851697fce5093d395d0fdebbeb4  apps/api/src/modules/analytics/http.py
eef82270ea78337ddc0698d4b9bc7603cda78f9bd884613178aee253a4b0acfb  apps/api/src/modules/analytics/improvement_handoff.py
f7fcca2eac73c7d8fbacc39a23e367375fda902354f89d42938403ad7ad2e875  apps/api/src/modules/analytics/mock_facts.py
97c9739a06551abbfbfd0026daeb94d6a307b8736abdaa580c60bd9e67dbed95  apps/api/src/modules/analytics/module_facts.py
c23e6ce457e8b7638a2f8c1693ee241aae1a64accf6b7cc30c4f8da0c2c7ee7d  apps/api/src/modules/analytics/portfolio.py
e3ab91d2339b6bd53a35e9bd92ce70afa477b285d288e46e228d4b7a33729991  apps/api/src/modules/analytics/service.py
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  apps/api/src/modules/audit/__init__.py
985093a9e20e2d5feaad5e603689a065091fde99b67268e98db5357c1d49005e  apps/api/src/modules/audit/access_request.py
8f80a97019f15042cab9cdaafc7110751371a220238ca27fce67b8c9749d23c4  apps/api/src/modules/audit/evidence.py
eb052caa26a1c379c432b87c972673b602208677fd25fe04b9de49804eaa24d7  apps/api/src/modules/audit/finding_extension.py
35bcd9e057b1df159ac67de0fdb961be8afff3cece589d69a7e319fb9a526b26  apps/api/src/modules/audit/http.py
24ad40749a2e710eb83a97320bfbf8f7432baa4989882ebbbcef331631434aa7  apps/api/src/modules/audit/population.py
ab02119fae8675378574934b6acc3c18c72168099d5c0acd5db65f3a16807b50  apps/api/src/modules/audit/postgres_repository.py
bdc106104b7f7a17f54f73359b6827ad13c80a2fd02db2889abb1c65e8a5656b  apps/api/src/modules/audit/repository.py
f98e02c4fcc1f7d3314afde95070ae62e230cc4c5990a938ff30b45c38ca5a1d  apps/api/src/modules/audit/service.py
1292c405fe75b5ec55188a6d343c87866e24db8dcb6d05c4970962deb6460076  apps/api/src/modules/audit/service_referral.py
242cca100630975d8447edfd706db94aa19ee74fd5d4509f6f09ea6c4e7ed561  apps/api/src/modules/audit/workpaper_response.py
cb1df7f750f05c0d4e40a163cc8f645f0776b337a63d1bda1876eb0af912594f  apps/api/src/modules/catalog/__init__.py
f0bc80150bd0590dda349c2598e63c6c1accbaa7acec821e4cf3a8636d8fdc1e  apps/api/src/modules/catalog/composition.py
2e97fc0b2cf77dfa3082a617533cec54b7f3cc9b73e92b2cb4a0124875bb5612  apps/api/src/modules/catalog/decisions.py
341b6fec6d6daa035700a05afdc7a5d2c86071b9c4df8ab4165abba27cc934b5  apps/api/src/modules/catalog/domain.py
3b547d6fecbf257586f903d35ce6b51fe690893c590b475fb2005bc4161eb3f3  apps/api/src/modules/catalog/external_sync.py
7387cb501c5a1dfb4cfe0d933a680390838a4123caf56976e0190f26e2acf03b  apps/api/src/modules/catalog/http.py
eb8d653c7981fa5a26b852805e288912d161a4f776e25fe3d631893ca1c9a3d9  apps/api/src/modules/catalog/identity.py
fa4f54bb056149a0d47e32826adc8ecf9d7333634d9eb8f9d8ab7f0f159a3bae  apps/api/src/modules/catalog/listing.py
ea050928449c54d65ba82c844bad1bacbf00a805fa770b1a0810116e77fd0d5a  apps/api/src/modules/catalog/postgres_repository.py
a9f619be72cde55f3b2fa1d00f8f8f593cdf56f2d7a9111a4bc85686aed65d14  apps/api/src/modules/catalog/repository.py
780d7943faad3e3ae490f19cfa6c33304be8a85e160f5a09e5449f432863552b  apps/api/src/modules/catalog/resume_readiness.py
32205b4460abeece8174c5fdce2f5a8c7e371004db52e77509e92e3d09a79c5b  apps/api/src/modules/catalog/revisions.py
599dbba24e3000791e869c28ed1d4d5b48620067da55fcd999300c35c7f4aef6  apps/api/src/modules/catalog/service.py
9db513dada28df5f2614a924a5f81bdbe237c884c4ddc3e8a4257bb08edb753c  apps/api/src/modules/catalog/service_impact.py
ec2e5120f05b341c4f126b37716d40af3d9a420761a5f0fe3df40d4a7d37db0d  apps/api/src/modules/catalog/synthetic.py
cdeb34c638cb8140b2dcc71b25df3a738d9e3439952462feb902caae6f42925e  apps/api/src/modules/commissions/README.md
214ad437e54286f5378641574cf5a47853ccd4e51de4f576f9b817e37deef2fc  apps/api/src/modules/commissions/__init__.py
d99fd36a2a567f19522e8cecb9e03ef7a782ef749ee0ba4b2fc3b759ee2d0030  apps/api/src/modules/commissions/automation.py
16480419a89a100d156172a9fc14f326d974bce8dd5bc6bf9609487b6d245c18  apps/api/src/modules/commissions/calculation.py
0df0eaf9b1181762b91a566ee6dc5aec5385c3647e996a9ce5a2407e45b9f9b2  apps/api/src/modules/commissions/domain.py
25fdacadaf75a6d3aaac74999dff0cccab61681bc4c1ef50bfe85ee5b97ea2a5  apps/api/src/modules/commissions/http.py
9e0752ba0d40fd428eaa17e007d5dd1984b84606af0a53f046cefb3c81c45707  apps/api/src/modules/commissions/plugin.py
64feb7b0eb0ff70b1d40e30480a9beaab42def4b565a9bf3ce6d76f788c74d15  apps/api/src/modules/commissions/ports.py
526c00d8b4b3ba4ec4968eb0681dacbfe07810b6a3dd56773775dbf727980af2  apps/api/src/modules/commissions/repository.py
267ab2029fcda93b9c0efa9a477c99affedea7cb31f0cfe9537cb2a9caa60e1f  apps/api/src/modules/commissions/service.py
37bc7afd4f67a79710dfb315477b0cf513a1a9600c34092e8a0acbca60a2f3ed  apps/api/src/modules/commissions/telemetry.py
c0df3f076b8630b50bb90700d95e5b5df896fe653ac3207e24bbeeaa54c4704b  apps/api/src/modules/compliance/README.md
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  apps/api/src/modules/compliance/__init__.py
a5f2515c5812141be085bd2219c8cbc5369901b76908109f0fdbc6b4c59f9e05  apps/api/src/modules/compliance/channel.py
39551ff6feed03feb697e41487fdb931ed1ef9b8b426b2fcd0043fcf27fc75eb  apps/api/src/modules/compliance/entrypoints.py
5f0e2db18b1b6cb2ff84d373c13ad5c6910eb10de41194cfdd94a84c03f55763  apps/api/src/modules/compliance/gate.py
a63de6e9a1cb6a5babe8bb79217165aef0fac4e29ff37f03093240fd2e387fde  apps/api/src/modules/compliance/handoffs.py
9532580043e88a9c3f5d86f893a5c32f4268b1d95d2ed3d49daa1cb943a5d097  apps/api/src/modules/compliance/http.py
f9e5cd43ff7c4170b4db7f235f59201bf0249a423f46d92499371ebb899e48ea  apps/api/src/modules/compliance/policy.py
db4c24c4818bd4c902f154912014abb9c6f2ffc8819be2b1e775a803b99b9764  apps/api/src/modules/compliance/postgres_repository.py
2f9a95f7d4f7e1462b460cd1f132a85465c8abb76fa7e363079c3df632df7cb9  apps/api/src/modules/compliance/repository.py
3f8771342c8471d90a015213c5a6d8e474d65e621f5922bfc2510ba10069d4d8  apps/api/src/modules/compliance/service.py
07feb1b4b298536d02a062ce1414521d1664c0124fb27fb08404937d109b8b76  apps/api/src/modules/compliance/usage_review.py
ad13848cac17b966e3600315fe02a841758840d1c967867dc14b5ff57b587cc4  apps/api/src/modules/contracts_entitlements/README.md
d8770ec6b154d99c1cf5c6d4d98d66a2ec3fbbb24002901c4ffc9b398233339b  apps/api/src/modules/contracts_entitlements/__init__.py
cf58797310b6c86088733e34bdef308c026b9caa9ad60b19fc522c79f2ad61e0  apps/api/src/modules/contracts_entitlements/automation.py
058eaf9690e168a318edffb5fe85386af0d175c19d41b7cffc8bed1503c871df  apps/api/src/modules/contracts_entitlements/customer_data.py
a4a4bfc6bd5a1845851c43e5ea7ece1df3a43cf5b5d7bc7ab0653a3b434c03dc  apps/api/src/modules/contracts_entitlements/domain.py
8b42c85c5a76d4394add59c3166ebd4229f83e574ead813cd65c83053943e654  apps/api/src/modules/contracts_entitlements/http.py
cd9684e7f57b780cbadae34fcc126ebeaf0f046996ac96b4769ace3b25839f30  apps/api/src/modules/contracts_entitlements/plugin.py
0df430f222f0a3ff583f5521ed83fc26adbb9cd83507c289e1240a112ef46fd5  apps/api/src/modules/contracts_entitlements/ports.py
90c07c7dfe269992dd3d3a581f9fe5d498fd4593984f27f37718644370f09a76  apps/api/src/modules/contracts_entitlements/repository.py
984706886d0c6bce3dadc349e62fa628eab018595ae1cb9f543841013dd5d02e  apps/api/src/modules/contracts_entitlements/service.py
4eca1ede65b00eadd926033cca99c9236f2487f292b9024dd7f330a846fc6ba0  apps/api/src/modules/contracts_entitlements/telemetry.py
4188de45035d64ff0647e337a3c1d35b36b1ec3d54400cf35b327094b9f12638  apps/api/src/modules/contracts_entitlements/termination_evidence.py
fc11d74e6a8d8f495e0b4de1db6a4103e39433aa59c9f369bb0d05e7a798c8e9  apps/api/src/modules/crm/README.md
e5adee5a541d674a49e574e85edc339615c12ed156cd5935430745d00bdfeff8  apps/api/src/modules/crm/__init__.py
02d78aa6dabdda7741eca295da2b6530608a85e54fbbe35d34cf3b23ebeba6fd  apps/api/src/modules/crm/automation.py
d3fe88b18c64c04c9d634d11c550e1b4c4e2e96cc666de39631f919406dafe4c  apps/api/src/modules/crm/domain.py
fc5b7fc628bf90c4f6b8911af855473eba0cad3431eaa9255b05bba2b7e9f285  apps/api/src/modules/crm/http.py
0335680daf6169be0d2c65ea6f8a192d8fb2d4ffe11ca2a233d163778efea937  apps/api/src/modules/crm/plugin.py
f6f911416e93a75cd38925499de4af646b050866e5139f943b60853f4d3926c7  apps/api/src/modules/crm/ports.py
30e64b0f613940a8f3deb7f888c158934c1f62011540015054a4f34abef8a8b1  apps/api/src/modules/crm/repository.py
1ec9d4e6119f29065260834e279e33ab26585249361d202e0b85e98d16bee636  apps/api/src/modules/crm/service.py
1b06beef6264145893159ff5ebded1ed85f76c05104a4a929f8f91cb4fbf4dea  apps/api/src/modules/crm/source_policy.py
c9752ca2b34e8b5482208121f207280319842d0501068572c8975623a2b6ad02  apps/api/src/modules/crm/synthetic_sources.py
062cb3f23db52d57b564865d0a773526b4f2cfcd602cf81ab9e93cb62da72247  apps/api/src/modules/crm/telemetry.py
60ecddbfeddccc10ccb9af17efe42e1de54becf86fc9d0e8a852d2f053195008  apps/api/src/modules/crm/ux_sources.py
7d5b69d9177c1f742b3d260ffcdb12b2f6827742e0c1d66a0f7d9a395f73c539  apps/api/src/modules/customer_identity_application/README.md
1f5647cf8ecd2f16bd5207cc423349f5295fde75a1ca965251fdea520064511d  apps/api/src/modules/customer_identity_application/__init__.py
e60986978f93e538bf86178eb03d6d99712125611757406b2fa9ee9d93f98029  apps/api/src/modules/customer_identity_application/automation.py
120d345cd171930ff0791a82a134343bed2c4ad56faa0bf06fe5bac585d25991  apps/api/src/modules/customer_identity_application/composition.py
5820640d1c73ab1d4b7a09954e50334c734a905063fc2729adbf6436c6783dc1  apps/api/src/modules/customer_identity_application/domain.py
20934f460b796760b93970079b6b753f48ee83b9dbce192d48ae789a14d69907  apps/api/src/modules/customer_identity_application/http.py
01b232d0173995bc614b020ffb0c8208fe1ff14a14a18d910deb38c50ccee0a4  apps/api/src/modules/customer_identity_application/plugin.py
eb14b33afca3af543f5d71d6213c952af9ac6999f64668f041d98bf7cc21dbca  apps/api/src/modules/customer_identity_application/ports.py
ca2687fb3254e5e26730383e33f09786f4776daa0693c73fe6ada11c0478ffe9  apps/api/src/modules/customer_identity_application/postgres_repository.py
4ada49386aebc5a916f96fbb63716c5a699e2789dcdcea8b09da456e76a79892  apps/api/src/modules/customer_identity_application/repository.py
4bc6efc70357c4a8b771a1eec51d0c286adcdccf501dbfffc6ce6d120ff82024  apps/api/src/modules/customer_identity_application/service.py
db56355f1aa2c88bdc025bbfc4201ce330909b241754d0f4808ebcd0b930c6c3  apps/api/src/modules/customer_identity_application/telemetry.py
79d635eb021467d8580f3429a8f0f981380f7ac6d1289a1ce04f3143a5712547  apps/api/src/modules/customer_identity_application/work_items.py
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  apps/api/src/modules/decision/__init__.py
a8c8883298fafb9fa8b101a3cedb5a52a2184d76e8e533c0bf7075c4734ae716  apps/api/src/modules/decision/composition.py
4856d2be824130ca7caa4fe078c3e2408fde6a690f578d9d85cfbcc5ae8f9245  apps/api/src/modules/decision/http.py
63874308f89776a3433af96ddbd01d8a9902374d1963a48d1de1940e1413346e  apps/api/src/modules/decision/intake.py
df6e786576110de53220ee9e4b0aa643730431042dc9d0f757e2d24a6bf2eddb  apps/api/src/modules/decision/member_portfolio.py
06ce72678b6ba8455b46e96dcac357819acd52d3c606e8ef21928a1fd636ae16  apps/api/src/modules/decision/postgres_repository.py
c2770e8b69fabda40bbbf93d65a324b1d963f67fefb8e0d9ecdcf648fa6b3b52  apps/api/src/modules/decision/repository.py
c312330213126c98853c6eb7e992129bbab0b50a49c40a4c73b03efdb0397917  apps/api/src/modules/decision/research.py
b703887b0dd44b0da8efbb0bbd5c4047d6cc739b0ae483f0f61cfa140389e8c4  apps/api/src/modules/decision/research_port.py
f792e864ad12786d51a31d08272bcf45978a2ae6dbf75ac9a9a16f2efe31ceed  apps/api/src/modules/decision/service.py
3eea90e53bd9a9d7bbe1f78f99adc40c3992a33329404ad5d0dc3bc38415fbb6  apps/api/src/modules/decision/source_authority.py
fddb056722bb3f91eaabe93cedf83da984af4cb946ea1e72d18df500c0edce4c  apps/api/src/modules/decision/synthetic.py
5ecbe7ef3f4813e370aedaa298fb47217f06fc04d724bbe8e6d73834e16ef673  apps/api/src/modules/finance/__init__.py
56cea9fe7c3b19873dc4b5a77049b40c36a1f5a1238f28432474631b313e4131  apps/api/src/modules/finance/composition.py
f91178035b44c960a758249377b983cbb0c45a16e53983b2823e3a1f1dd84196  apps/api/src/modules/finance/domain.py
8efcf6dc3790b3d50e4e88279e6ce35e7b564609b66fb4461f60723e28ef9467  apps/api/src/modules/finance/http.py
130fbafc336d39958dc7da340b2f19a5f807bdccbe51418d8ea7e7c525e8755d  apps/api/src/modules/finance/journal.py
1cc909de4ae5e6b0bdba4d79e2e19b4f4446b6727a0ca7c8e756bafcf15cf68d  apps/api/src/modules/finance/ports.py
e8411356d0d74bf9fd5dc04d7d666b069c8cbc583bf1417ad6ef32b65bf880ae  apps/api/src/modules/finance/postgres_repository.py
0cfa469903536253ffd2c86b98872009436efc9681f542675bb005884fdc1051  apps/api/src/modules/finance/service.py
a3c9f592bc3878a1a568a0b7206f69b496582a19c6141f76850b71053dfca40a  apps/api/src/modules/finance_control/README.md
90902d1e92c2402fa25a90766b3f08584c3fed25c3b73bc7a48225ce08cd3b56  apps/api/src/modules/finance_control/__init__.py
642d889bc411fe35011440ebbfd96ccf29d790a9bb589668e9c0195a6b5c1805  apps/api/src/modules/finance_control/automation.py
7d623b1a687988da8a4e8b052a893d6c4d372c5335947f9c031ae17954283b3e  apps/api/src/modules/finance_control/closing.py
20444c316d35dcf6a61cf453b0c4364a8ee82cea5c243c47dd738340e8b3262b  apps/api/src/modules/finance_control/domain.py
a1d8a5c64c205cc2a9e2850ef9d9ff09381d48066bbb4028dfac6e937d6faf8e  apps/api/src/modules/finance_control/http.py
c7734e64011c5cec65c8160166641a52698af986e262f3593680004d699a0a1d  apps/api/src/modules/finance_control/plugin.py
f42cb59a146f9e74280bf5d6240f9ee2bab72308d63da3a1d3a2b687a0e1cb9e  apps/api/src/modules/finance_control/ports.py
f53fde33714047e5ca001ba550b275aebd2b5c6a8b8e1a3c5871d391d62e2c9d  apps/api/src/modules/finance_control/postgres_repository.py
c3ef22d71532b6bce6eee979da9e19f854f0b7d81557258458950da7558a3ab0  apps/api/src/modules/finance_control/recognition.py
cc2c130e1d90a193d5765606994bf047251a20f4760380d3f4846f4bcfc3a78d  apps/api/src/modules/finance_control/repository.py
8c845a3671f642b50569a3d0cb0f65165fddc31726abf350fe7093b7131dc3a5  apps/api/src/modules/finance_control/service.py
42a7f60adc00fe74fc2a48c6ba42176157ffcbf22cd138469a136435bcf008c6  apps/api/src/modules/finance_control/telemetry.py
31f493e3193fabf2fba4fa654b408daca86ea46f31cd7d4d13cb22d2b96db7f6  apps/api/src/modules/finance_control/traceability.py
f278841672efdc87790c67f4be371e364645683e2890ad009e4507ed58eca984  apps/api/src/modules/kyc_suitability/README.md
fd06d8176c0113f13ddda8c6d249e7403d157b92c1d2872f7544c4de55082c1f  apps/api/src/modules/kyc_suitability/__init__.py
fe11a9f08f774892f6f3322a1f4daf4597b9b581ea3ce25536ca4f0d66d6051a  apps/api/src/modules/kyc_suitability/automation.py
50e68232b4c2027245730962322f9eb076a6c0f6aa4cf21d8fc519ec8d7b2d49  apps/api/src/modules/kyc_suitability/domain.py
24b09b3a56c3ad4050107bd30ba6b82daf09d06069bfe790ec0fe14d05da8827  apps/api/src/modules/kyc_suitability/http.py
8c2f4ccaa813741492d74c70159b795b037da99ac41607d0a6392fc7c4b27583  apps/api/src/modules/kyc_suitability/plugin.py
9b0f84e3f7d4de5daa9e776f9745fac08d2e9af379660e08dbb054835f883837  apps/api/src/modules/kyc_suitability/ports.py
7d84bb3d189fe2f21549f56fd1ff8a66bb467bd3b14a79d2962284da8f6a95ab  apps/api/src/modules/kyc_suitability/postgres_repository.py
cb4b510023277b1e0121d1af9facff7e01a7a1cfaca32b439e3093990e124515  apps/api/src/modules/kyc_suitability/repository.py
08b715ec503e84a231305dc1b3d683f01a78904f2c87bd3a179b65bd7dee1495  apps/api/src/modules/kyc_suitability/service.py
785fa261a4571f6718e5c5ea016acff000ef14594dd40d8460407eedec407937  apps/api/src/modules/kyc_suitability/telemetry.py
1bda780bb97853ff2e50b796c69b2d7905e4a4a24e3173345a5f921d129c6ba4  apps/api/src/modules/legendflow_delivery/README.md
a3e59338f7e0776c41c07eefa32839476d34b5670776a5b9f0639208a9942e2c  apps/api/src/modules/legendflow_delivery/__init__.py
b5b698fe6d3a38babe03b9c3d8ae43aaea2acaa7945658ecda211c5bd7406e75  apps/api/src/modules/legendflow_delivery/automation.py
d8e0c622b0aa32c1974b1de2f1eebcc05382b417269b09697014d85904bbe551  apps/api/src/modules/legendflow_delivery/composition.py
95ca4e3379efd4471d196fad6ff926a87cc42089a2d7d5c1813a55330266996f  apps/api/src/modules/legendflow_delivery/domain.py
2f359be96fef97593d4fd5a9e3ec082137840adfacb23c643f1a0c47429c4f88  apps/api/src/modules/legendflow_delivery/http.py
6109ebf6dc6d3c1c7df3f83d5602c67227c6733867e4be7fe3b4cc2c3168db93  apps/api/src/modules/legendflow_delivery/plugin.py
21cec14a9e2152baefac7b965b4909becaa76029665e806dd47bf707fb264a80  apps/api/src/modules/legendflow_delivery/ports.py
dd99c3da34e4630a7fa748793fd5cc9b4da3d7ea5a5a65622fbb6f38d049c77e  apps/api/src/modules/legendflow_delivery/postgres_repository.py
38b576a1fa14f39093e2b2b927d82d345e8383756db3ce2b57add1734fde0a16  apps/api/src/modules/legendflow_delivery/repository.py
be676bf6c36afc20504fbf0f97bacba73043d83b760c0a1a1aa34556191379a7  apps/api/src/modules/legendflow_delivery/service.py
d820325b71856f855f78a02b1e62b497e69eb0e39eb42b9d60c72c522ad9e4dd  apps/api/src/modules/legendflow_delivery/telemetry.py
9291ba45d0b36e2b70c031b55d6bd3c05c5cf8779afac01375e47ab692e6a096  apps/api/src/modules/matching/README.md
cdc6c571ba942377c851753c96e4f72f9a5eb7ac2b440d1276ea78329c569bb3  apps/api/src/modules/matching/domain.py
857cd5911d3f1c25d58b34350d7fd5ef3964f3c31a95603fb067f0b20d080eea  apps/api/src/modules/matching/http.py
eff63b2020a87e78030c82392f1ff6196b1826559dade518a94df650fddc909c  apps/api/src/modules/matching/overdue_notice.py
39bf62df094dae9d0cce0ad447e506ad6b570dd36b4bf00b392eb4bb4b574188  apps/api/src/modules/matching/rules.py
99702726dbaa951f9a1683f65a77f72bcdfdd3442ee506c07957e8a5c20a247b  apps/api/src/modules/matching/service.py
17ce30c46f964ab8d210bb260f08693480b5dacadd2ae10329e7a3b1ce6ed5dc  apps/api/src/modules/matching/service_impact.py
8b9313a76753f571bef28cc55399498d381e5054e52a2c13d98293f792c9f7e9  apps/api/src/modules/matching/synthetic.py
a0f66a754ab87fb6728dca171d924f621f7b3de08a4ac2163b6b155fa1cfed86  apps/api/src/modules/matching/work_items.py
9952c746499eec9d98c8e1f2b77c910f4fa20e7b4ba3add1182cb3d68c67315e  apps/api/src/modules/member_portfolio/README.md
1d9e5bede9d51a8ee73fb4b5f711b8ae9f49ce172ba969223d781d9415037562  apps/api/src/modules/member_portfolio/__init__.py
4d897a6ef666f6a6db6dd38a4292399f79084e6ca8fb80dced42699a0a6f88b2  apps/api/src/modules/member_portfolio/execution_view.py
d9522ecb1251328015ef023b88aa24391cd3437d68e59d34e576579d3b6f24a8  apps/api/src/modules/member_portfolio/http.py
5afa2afab6f1a9d83eee092fefc935a01b401b3dd4d3fb50cca464be980be268  apps/api/src/modules/member_portfolio/outcomes.py
71dbc67f1479b6c360803eba31e4fbdefd94a74af262da0b7e12697f62c08ce6  apps/api/src/modules/member_portfolio/ports.py
5732020e0fddfe40a7f606ff4e9eee3ba851d5a3c6d1f113752f2d7e90cacee1  apps/api/src/modules/member_portfolio/postgres_repository.py
5a7c52eb9c05916f45d008e43adbab768b705c12d5c8750621a86bd554eba291  apps/api/src/modules/member_portfolio/service.py
e4b91a4a6e55589f84a7a34dbcdc3460fae48a440984c9c2ac479940e0529d82  apps/api/src/modules/member_portfolio/synthetic.py
e16b06345b43fa68c77e4a8677b4413127235e31d9d3fda169a893ad9d36d80b  apps/api/src/modules/ownership_pool/README.md
5280159debbd8d1d45d8d662cf64658bed8c3eaa3c7e45f964509c3743d77d63  apps/api/src/modules/ownership_pool/__init__.py
750b70a801da210779bb7d5d45f3f9ecddcc6d32612f6e9df2a3e96403de6b51  apps/api/src/modules/ownership_pool/automation.py
1effb551d452b4a3122fb924517b16fe5814a8094c050f5a663ef625f582d3cc  apps/api/src/modules/ownership_pool/domain.py
d401fd7df6202580d28415fa2e6c7166ed0f5d4245e44885bd28b692140fa6e4  apps/api/src/modules/ownership_pool/http.py
66755f9890658a25748d614ab38206fbebf853819680bee8b6b410209cfc712f  apps/api/src/modules/ownership_pool/plugin.py
89b2dabee48f6b1fcdf4c94996932ce2e114ee3ffdd1c1ca472ab2aefc86aa4f  apps/api/src/modules/ownership_pool/ports.py
253c529bbf6866ed74109ad22ac4051054ac3631629d9e3b7215faecc7cab834  apps/api/src/modules/ownership_pool/postgres_repository.py
13a2e9cde547713c7fe178430913a65c7a3f276c6b54c0f811f9f576b94cbf16  apps/api/src/modules/ownership_pool/repository.py
0080c18f9b04fbfa4b946dcd68ea0fcdc1305f229770c34fa17030aec84928ad  apps/api/src/modules/ownership_pool/service.py
dc9bce809cf82b03841c6492b8630e33ed7690fce0cc2d661e311d8238e42a9e  apps/api/src/modules/ownership_pool/telemetry.py
b76cabc8a95247dc4bc2e958c7c7e3beb73fc0a7f9584150e77ad9e5472f4790  apps/api/src/modules/pantheon_intake/README.md
c15e135ef7b45a3af7ebf4ccd10b81f634ac12643bca5d90bbf0b39ca46907c6  apps/api/src/modules/pantheon_intake/__init__.py
e62ed61e68eceb2ec0f458db49468fe6e98b9b1781f1a881f3d1c89a873a44fb  apps/api/src/modules/pantheon_intake/adapter.py
f57d8f011e2c54f0f13417a73ba5a779a68ef87f2c0e6353674cbe187a38e14a  apps/api/src/modules/pantheon_intake/automation.py
626b3cb8ec039f2b593785d720a9a770271fb00b16071cf417c0b63ba2e12e8b  apps/api/src/modules/pantheon_intake/domain.py
d8263249f631240c8511e58108f31a1a796b3e0a5d2ed79c48c8d672b113b7c5  apps/api/src/modules/pantheon_intake/http.py
1d8ffb24d344fc39458d8a05d4e8ed1a96d2786f21c47eeb397c9cd33f66e690  apps/api/src/modules/pantheon_intake/plugin.py
c097f8c93db71dfbd022b445dd62c15b3b44ded805200f2ccc223f9f26b2fac4  apps/api/src/modules/pantheon_intake/ports.py
5826d8432b800c57788c26f4d2798e402269223817c76e3a54fe7b94fd30f92b  apps/api/src/modules/pantheon_intake/postgres_repository.py
41e4a0c6b7803e6f153b0fbd42436f9a775264d0f26a8876ecc4843c6727cef8  apps/api/src/modules/pantheon_intake/repository.py
9759e36a1c0efebc1584792415f3af6d529178069bf41c7187c68c6630ceb3f5  apps/api/src/modules/pantheon_intake/service.py
beb44168030d3f889cd4308af25ee49307a61fd55213aa2c47a68ae12971be7a  apps/api/src/modules/pantheon_intake/telemetry.py
da8fec6553fd91fa044bb480e5f0aeee9d79bb37a3579fc5cfaaeb9637ecda06  apps/api/src/modules/payables/__init__.py
8bf58a902c975fcb810f14d8c9028cb0d284dc28098e34fcabb9532dfcb2ba4e  apps/api/src/modules/payables/composition.py
2f97770cca7331603cf897579632883809bbab3cd30d88c02cc14ee3986da433  apps/api/src/modules/payables/domain.py
0da288b89c4147c02d1bf86c85fa1b15afa47c244a1d5cef3242f7efadf99ef5  apps/api/src/modules/payables/http.py
5db93ff4fb6585dabc87dde25069cc43726bb7e7eb92ccad66d3368b44282d3a  apps/api/src/modules/payables/ports.py
2d7468912640fc28da0328e7377bedd43378c6fd78f47125d95983e296fbdf8e  apps/api/src/modules/payables/postgres_repository.py
cfaf6582c0b6b76bbd13aea4b2b367dc418b9bd8c01c00439cf920885f458b5e  apps/api/src/modules/payables/repository.py
932b0c72f76ef71d5498c9433f881fc3ce43746b7645252d9d180f9b7dfff93d  apps/api/src/modules/payables/service.py
3ea9b1dabc4a3dbacbec5fb4abf7e220f978a1831a739ba520d8b69f9c2313e5  apps/api/src/modules/people/README.md
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  apps/api/src/modules/people/__init__.py
adf74e13cb93d53b86be5dc8be3a65ec64f1729df3828a81c00993a5baa87fd9  apps/api/src/modules/people/http.py
bb478b27e6a59b4aa0a7dfccfc4ff0679ccd9378e20530900ad54c267ba5d675  apps/api/src/modules/people/inputs.py
67a1af7c2ebfe5e104e097f9fd082b8b7f342121ab731bcc4907af9eb378c96e  apps/api/src/modules/people/integration.py
bafcb4b610fc0626c02ffaa6640ff5271ea26243ee3a330b5807be892f41cb70  apps/api/src/modules/people/policy.py
ac2b997ce4bd1945acb5af376b92d455c8e19fd9f76f2d7255fe6407c1c5a4b5  apps/api/src/modules/people/postgres_repository.py
b0cce75c8ea2f6a58d885c6c8f822024179a13566c29b43cb29e13b98693dacb  apps/api/src/modules/people/repository.py
36cc6cb03ec1da675157aa0579d52ac7bd75a62b1bc0ff5e2cc86259661aabf6  apps/api/src/modules/people/service.py
b1d5d657edd6eb50569e7a0d6e51ab56bfb6b8f7beb872e740d8f66ad172b17e  apps/api/src/modules/pricing/assessment.py
cc7c49717e625faa8543eb2f6786cc3536f98c35a1580057b4368c4715511685  apps/api/src/modules/pricing/assessment_http.py
9d58252d2414032b12550143065f3eccfd7ac9b1b2df58a05dec4d8169f81380  apps/api/src/modules/pricing/assessment_service.py
a47652a5c3896d885754aaf07e817aad69bea120a0cead1c7864b714a8004e66  apps/api/src/modules/pricing/commands.py
a24f470632707b9178d3fcdf66a2429472864fdb914569c57923205d44eb1a5a  apps/api/src/modules/pricing/composition.py
b364c99530943514deee775e679d2bc8e51ec988ba222e7f2f5274490d3c9edd  apps/api/src/modules/pricing/host.py
9d84d4c4a3d471c7229865a91d6cb90bb6cba60f8bab668725ce359a444346e4  apps/api/src/modules/pricing/http.py
68690a86fa8dea351858cdd1a1ad228565110b86fefcb1e047524f535f2094e7  apps/api/src/modules/pricing/plan_repository.py
34e9b5674a07f62e63e5dc8e26deec0c6a83a27c4366ba2d53f88191b90d1527  apps/api/src/modules/pricing/plans.py
612138c551869a6d379f76fdfc42e4444654e2a75cacd38e1bb0ccc21731ee2e  apps/api/src/modules/pricing/postgres_repository.py
adb7b654d6e02871ee5c2b82a676c5fd50e56027e41eb716e3294e882e794fa9  apps/api/src/modules/pricing/quotes.py
217b5240bbbf118322d3b165637b3359bdf3f403f2ac4ec206e13aaab16a2a1f  apps/api/src/modules/pricing/repository.py
d62fff6c80175cb907b514d1a9f271da4c7d5495c1adf217c3f446f65b0f4442  apps/api/src/modules/profile/__init__.py
f6e1136607ccd96ce7343d0f88d7a4c411b53900f24dd51d9eae254a1580eb4d  apps/api/src/modules/profile/customer_360.py
27c84ecc2ad3e4ec67e88c0c3463db00dfcac7048e7d438536e3e03c3a9562fa  apps/api/src/modules/publication/README.md
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  apps/api/src/modules/publication/__init__.py
414d02a49829c8eef70e478b9e4196fe58c3d9731b67bcd02f6eb66d04c60bf8  apps/api/src/modules/publication/audience.py
b8bdaa68847723fb64db24ee136824cd6ec1675ccac6b740e3674f1cddf7d1b8  apps/api/src/modules/publication/domain.py
1db57194d8ea8aba0cd5d01650880ec05a3ef49184e7448d0d40e5af08140d52  apps/api/src/modules/publication/http.py
175faea598144510e9c2135aea2fb4c97c2166f93da5f86542f8ae223e21b138  apps/api/src/modules/publication/plugin.py
66d4c752555b4f1c522fb6c6597f8a528f39b051b0d356e5cdb3f9ca939c71a4  apps/api/src/modules/publication/ports.py
3af4daf6b9de60dcbea34d9a3f3f98e20086e39bb8f91ba891ca6f388b2a7122  apps/api/src/modules/publication/postgres_repository.py
95426e7b57fb4e541abe97364c3329e8e64abce1e6842ceb3848f7e9889b8b56  apps/api/src/modules/publication/repository.py
8fd9538b734c44989fb00d64679703ecc3bdc9195ee5fb8d8b12d08ce071d77c  apps/api/src/modules/publication/send_journal.py
d9f22d0e997f8a23ff8e24119b5056d5f5bae7e88915967129d7a300b5899be5  apps/api/src/modules/publication/service.py
14c3cd62634f15617cc9ce2c6108ac7711523132f9645010fe2d7252b30e61ee  apps/api/src/modules/publication/telemetry.py
48295a9a1adc607e1710fc7cc222e3a9201c8b941d612a9362dbd114c0d67462  apps/api/src/modules/recovery/__init__.py
bfcefed7127b9312ac14832058d1e3add83f3628d60664455c6310a69d113128  apps/api/src/modules/recovery/cases.py
dceb53f423908024d29b47dc2d4b292bcf57b2864a1b74cf31b500ad9c8d8675  apps/api/src/modules/recovery/composition.py
e71cbd47e8c0e6344ee6e618c8c4eb97edfb8909c09eda74f33bca4444eba8a0  apps/api/src/modules/recovery/drill.py
05ce9e48b637f16785beedba551de564fbe092e9dfe034d08c5d66b8b32309f8  apps/api/src/modules/recovery/drill_http.py
8f6857f08170504e3fa6143a8b3ab78aff76340fbf426a9f24b684553d088d28  apps/api/src/modules/recovery/drill_ports.py
136631cd4ca313bd2754b85f8ac4f7cdf0a3e013bc8ed90a2ff9ac9d1ccb681c  apps/api/src/modules/recovery/drill_postgres_repository.py
d56ceedd9e94173d6282dd91223970383f29db449b4479e232c30b2a8d81df5e  apps/api/src/modules/recovery/drill_repository.py
debc5d7a0a64ea23e2828f2702f7cb889b35269deda84bf48d062bb32a6fe216  apps/api/src/modules/recovery/http.py
4d145b915bae7b580ebe6d41cb0ead85a66ce080856cd747bcc300e737f737e2  apps/api/src/modules/recovery/postgres_repository.py
be6becad96d42844a25c5e675b925f8b858023f5f7a2fc5b3e18aed7f56a7df8  apps/api/src/modules/recovery/privacy.py
7681541aea88f5d81d2c6a82485b4659f537f7c1c5275bc9e11de45e94e84f54  apps/api/src/modules/recovery/privacy_http.py
f06bb5af0538f8d8a493135dc7f03e202f75e2de7c1304da304a2fea2d78888f  apps/api/src/modules/recovery/privacy_ports.py
469b866074ca5c1845343bcdcf4dfdfcc709a3f4c2534e528fed5970a30463cd  apps/api/src/modules/recovery/security_incident.py
bfa06a5c403198d4648a4b194c798da5b7c385bf3f9ac23f768ae4de067bd2a5  apps/api/src/modules/recovery/security_incident_http.py
3dc544a7a66b89a6954c3109df3db3514f4e8f36e6fe1b88c5144018c36ac9f2  apps/api/src/modules/recovery/security_incident_ports.py
4a3badf75898624a470be1fb0c0e74b3b5c2d79883d7f3f328b5bcd8d0e4bde3  apps/api/src/modules/recovery/service.py
03d067f52d57bb95ce4571750173a66ec5be3eed023fd9c5784dbfb7b5089985  apps/api/src/modules/recovery/sources.py
19907da2b2cca2f4bf87203217c917552669380b0edcc2c296687eb62db023f4  apps/api/src/modules/recovery/synthetic.py
8d0324643b461fab1dc7db4f816acebc044e3fcff25a26743bfa6793665207b6  apps/api/src/modules/recovery/synthetic_drill.py
eb1ff7633e32207e13996ea342f7f381abd1eff102b2dd4f2f08507ab8bd11a4  apps/api/src/modules/recovery/vendor.py
75454339cc7d06d9dbaf27d6d374487834c71f7a4236c62f1de4c6daade174f2  apps/api/src/modules/recovery/vendor_http.py
bad3673a99a960160d6a553128be91308d8cf0430dc28f08e96a10935a29c987  apps/api/src/modules/recovery/vendor_ports.py
3b55d8b0c9ec0185ec3879c3ee1913940cf5a5466f9749e2e8b0811f3bc9c56d  apps/api/src/modules/report_signature/README.md
5f21efb71ae275ba390e121f8188041d3419824db26838c6a9817e1dd7759d09  apps/api/src/modules/report_signature/__init__.py
945641635e212a528061d138b50f61b4c7037b39fb6e878a6217f73ee6e6e1df  apps/api/src/modules/report_signature/automation.py
32308a45c0e63c1fbd49f84d3ba969e4a6eeb633a7d9f9539ff5139c0ab7afdc  apps/api/src/modules/report_signature/domain.py
ec9397c150d90d4e5243dca7212e23fc48eaa6a83250f60b28021d0347cf6914  apps/api/src/modules/report_signature/http.py
aff6d6f5818226ad6122372713bda985da2c83474115a6fbe65e0610eacc4372  apps/api/src/modules/report_signature/plugin.py
b251b5616ec40d50ef6d9339d7e60b9e03b32f2c85c889e94524915a2181a1f8  apps/api/src/modules/report_signature/ports.py
349c8f334b1cd5a93cd1e081b0094cbeac0fd80d5ada1a97af8ee9c806b4bee3  apps/api/src/modules/report_signature/postgres_repository.py
711cd184342897115091d73ba4eea043f9bf2e4c3d0e42364095aa39bbeb3d3c  apps/api/src/modules/report_signature/repository.py
dba75704cc24cb674ffbb08a658912bd146de1bbe721177f0bcee69a246fd6e9  apps/api/src/modules/report_signature/service.py
d1a405afd2f98ec25835e4ff403ff738b6f54659e4750710167a00b5922e47c6  apps/api/src/modules/report_signature/telemetry.py
45505fb697d5f861f4fb9658dfc4d2a0af77287d19caf17e7ebef8c58070c001  apps/api/src/modules/research/__init__.py
6c26f244eb6df0da3333a874f34bc37f7b7b573cea73fe70dd8d3699dd86a2df  apps/api/src/modules/research/artifacts.py
47bb0464abd36ee67826feed25d0a4a28d1d3351f5f2b6192f7a4cec7599ad03  apps/api/src/modules/research/http.py
ddc51cd23d577426a9a59483e9c4e7bcd91f0742fd15698148d010a3a4086844  apps/api/src/modules/research/service.py
3f59bfede334ee57587a1657a07bef2c1a6610a616c9a16df70f39ec846feb72  apps/api/src/modules/service_cases/README.md
fff004cb2c189d77fff13e1ef298fbfabf634be1cb4c00c07ecd09535107301e  apps/api/src/modules/service_cases/UX4-SERVICE.md
0cff429bd44cb1d14a0754a0e7c3e49ef4dba74fe99bcceb05f0e23d5bb92bb1  apps/api/src/modules/service_cases/__init__.py
6b9f6d40b308a64aeab7c1635542a886b2b387e7796c70287dc91f1e60560ae2  apps/api/src/modules/service_cases/activities.py
d21c253b3df15d323b2a130b0e54c28219d409a7f38e9a7da5058da2a9e3fedc  apps/api/src/modules/service_cases/activity_commands.py
296cadb91a423766fd7e60f1faf9545e19de6048670418a5637f80bd785fff40  apps/api/src/modules/service_cases/annual_review.py
f6f033077cd508a7e513f58f7bbbf7202933ae509927e2fa48cbafba0017a3d7  apps/api/src/modules/service_cases/automation.py
b12a2b4f98e29c69635834c928d569e7be8cce0d156d070711b81eea0f639407  apps/api/src/modules/service_cases/case_context.py
75b5fe0b7b756e138eeba476f3ff62e33a495168dbd6e080c68d2f00e901fdce  apps/api/src/modules/service_cases/costs.py
9a57695ea9b9cee9f895d231ee01f2755ef1887d2e102b67227f3d33c01bc715  apps/api/src/modules/service_cases/domain.py
282c2e598f5f2be76071edab1ee08c641c0230f12a9f5b2f3e0d382bd3aef859  apps/api/src/modules/service_cases/fulfillment.py
864405d93bad673149b17d3ed46e9f9dd9cebf360c18ad12d4930ee4ff0af76b  apps/api/src/modules/service_cases/http.py
e17f1d3a289fe6a75afbd517de403bc4268d321442b1b7e111cc25738cf7c377  apps/api/src/modules/service_cases/plugin.py
893b42bf6f9d7c9afd980a94926af83eb05a56af1b77a8eecfef834e2fa5e621  apps/api/src/modules/service_cases/ports.py
982487e3129437f275b9a990774de093f2f69bf0ce0e3ecfe6269386dacefed3  apps/api/src/modules/service_cases/postgres_repository.py
626497a26d02f555d32cb863000f224ac1fc155ea7c18da4355d672fd555d237  apps/api/src/modules/service_cases/repository.py
a4fa8307623716dffac987fae6b6def8553087bc9932bed72ea5f4ca8c006279  apps/api/src/modules/service_cases/results.py
e25fc16aeae4d502aa0268ce938f3edc7f16c64cd5a2295e2fe1e34577cef99a  apps/api/src/modules/service_cases/schedule.py
e8ec7ecaefe2b3a49026a01c804974fe20d3acb4fa5620bcd53a75588a0c99e4  apps/api/src/modules/service_cases/service.py
f9799cac7efcb3c373327b1157b5796a7b81e2ba59f01aa905b761fe23c3029e  apps/api/src/modules/service_cases/storage_codec.py
7879876a5a4c1fb793eaca7edba71a6950ef5746234bdc4c6f7f58f8dc7f77db  apps/api/src/modules/service_cases/synthetic_annual_review.py
ee4faa7f8729e807e0753ce9957552cb343bffe99937df9df965bbe6c4352457  apps/api/src/modules/service_cases/synthetic_costs.py
7360d80bd6843e5743b32464ea63cdd32eca45adea7262002ad58bd74c504121  apps/api/src/modules/service_cases/synthetic_fulfillment.py
3a5ad2341cb7eabdc12af5865451c723ae7fedba3b216798e4ae44150fd50d4d  apps/api/src/modules/service_cases/synthetic_sources.py
3930c4d8bdb1c379c094fbc4cfd8d9533926f0e9c85e2e57b520942db8d9cc68  apps/api/src/modules/service_cases/telemetry.py
46051ceaf871204bba43f8c19c0b6f5143888ad5f13a1b547288a727d7b33077  apps/api/src/modules/subscriptions/checkpoint.py
289485b5d754d6bc6b6d786bd9c29f4640f3eec3086ad27b1eabd1074937db75  apps/api/src/modules/subscriptions/http.py
7b01db027134cf7f54f2dc74921d24c83ac1419383c4975f58a02560046bff55  apps/api/src/modules/subscriptions/postgres_repository.py
4b59a7eac045b525b93a55047d2d9b1a6675fb3cd721381408f0437e27cd8634  apps/api/src/modules/subscriptions/service.py
7b885e0f945bc7cbff139a75f178870f779b9355b3ba572df107466aea18f850  events/README.md
51302bd21e8fbeb499790eee582e3b6c8884a071d0d75c8f82a3bcafc4e4a951  events/examples/aml.case_changed.v1.json
c24dfeca860684cf209892c65dce74423a95e7040a3e15f339135717d9ad78bf  events/examples/application.company_decided.v1.json
170071f7490e0570b806714eac19176514f1b1bd5c69006b219ab172602775d6  events/examples/application.created.v1.json
0720027ae9cb3cba92cae183cf43edc453af16fb2057d78814cbc78f3d8e0fd2  events/examples/application.customer_signed.v1.json
36e507865e074b1c5f289bef01d3fa9967042610286b9bc2fcd453d3e36bfd16  events/examples/application.information_requested.v1.json
094025914dccdc6ed5f758ee604b20d317760feb6f7c11fca57204e289ddcc2b  events/examples/application.revised.v1.json
d58ad88c21b8db2f8ae0bcec0c9e8fc47aa843eb1e467b2b9b3704997c025325  events/examples/audit.legal_hold_changed.v1.json
4fd486ed25c22d3bd685f3ad7278029f673a1e8475b6368955595f825a6b707a  events/examples/audit.plan_changed.v1.json
a621c47db6a2f1a4ebc8250e13e55e7a52cc82b3b28cf2fe161c9a167f1b103d  events/examples/business_clearance.changed.v1.json
9c7bff41392df8ef9116997b3bbc1b1434b5a4bb9440bb80d43de2efae127421  events/examples/commission.adjustment_recorded.v1.json
8712dc179c407e9c5458284bfb2f8190ad878d124fd291c65917f33314b3acb5  events/examples/commission.run_approved.v1.json
366ca9fb8748a1c50e0a1813fd5289c2c1aa72a855fcdaa90b6c5f463ff2dab4  events/examples/commission.run_calculated.v1.json
059b67860d762ceba28eaaf33ac6b5b6c5341e3297b60351b20ba40e621b2f2e  events/examples/compliance.material_changed.v1.json
690d1b80648a7a24915c532b134f93a1167c771fd0ef16384896a51caeacaaef  events/examples/compliance.policy_changed.v1.json
b8e8380270083fcd1bacd77b34a966ed33c2a2952500abe267a09d4c1e63241d  events/examples/compliance.usage_review_changed.v1.json
de6495f9a320cc852a24fff43f621e31fb72597224bbe2d38578bfb1513b51de  events/examples/contract.effective.v1.json
133565073787c069a660416b06331d63083c9c82225c8545e263d6d06dc82811  events/examples/contract.renewal_instruction_recorded.v1.json
8576268141d41de5d1fe4db80797a49d31ad17c77c19313345a433148058a3e4  events/examples/contract.service_ended.v1.json
92d9bb601648220b97f6bf8ce873ebd8a8137c3bc9ecf1db67f555dff0af3624  events/examples/contract.terminated.v1.json
acedb51cab5dfbe93f1352ac5e3aab45ff91e8679116f5da0ac1746e61ec0adf  events/examples/crm.conversion_decided.v1.json
cd97148ea10be8375992f41cdba8eeaf927b601851aa713043742a9bae4d1e01  events/examples/crm.opportunity_changed.v1.json
e0d99ba9c4edebed701f3793b4a101c1ef8a6beb0893cd3d5ec8e0142e200e32  events/examples/crm.source_generation_recorded.v1.json
e64829033787792b3056c1a4b797848f58beffb639e32964c02cb0a3ae9db406  events/examples/crm.source_rule_changed.v1.json
be83dc02630f684be76a90fc901a3b84c33e5be0855797e281cabd62216dc530  events/examples/crm.suppression_changed.v1.json
82e4fbb9d5b7b9cac4b0b75fe819c5771afd2a9c5a449797e28f18fa9fe65292  events/examples/customer.consent_changed.v1.json
35567b1100a20599ec71584c7507c56b97b0c27004755f353a4261ec7bfd157d  events/examples/customer.created.v1.json
2e9b641e1cefa1bdf0f23081ad2dcd5f2d77991bd80101e9e262e2b404e63075  events/examples/customer.identity_linked.v1.json
15a9de832b469b349efdb8b3e77d8aafe03b1a2ea58f6df225b69571cdf23361  events/examples/customer.profile_updated.v1.json
0d7ac146dd3e900c0e3d42179c3bd8301dced3ec45f16650e78306500a9549a4  events/examples/decision.case_changed.v1.json
ce6d6c813b061b718f9bf763d629baabed69f0726c63fb6c0e39b5a95599ae75  events/examples/delivery.status_changed.v1.json
fb372d6cd80990e6859e2df8ec431afe3cb9b14e03ad481874879e39a1386f9c  events/examples/entitlement.changed.v1.json
5e8170d91ba2160011057e6132aa225b51c9e01fc95dfcfaf4577ef6106e26c6  events/examples/finance.accounting_export_acknowledged.v1.json
0859b437f0c8ae36527caf9e942695a22213a9f4bf1feebb912a3b315c812d51  events/examples/finance.asset_changed.v1.json
a31279c786a6e321b4270f0731fe24077c0a3be708643d119a68ccdf7d6783dd  events/examples/finance.budget_changed.v1.json
48b92813a22111dc5440aacf32399a3b9ee6574e94318ae64525ab942ffae123  events/examples/finance.cost_allocation_changed.v1.json
75d3a0a46547d79ed447f543eaed52e0b68de2dd900d58da88018a76ed96dbe9  events/examples/finance.deposit_changed.v1.json
123ff9de603aef0dc59d92f9abbc5bb14c02dcc34ae855a0251e5f73966819ed  events/examples/finance.payable_changed.v1.json
00ebd909aae36aa72a64c6e2c740cd661263f72ff195cee6619c746fdf3879a2  events/examples/finance.payment_batch_changed.v1.json
82769ce57f37cab3ccb2aee64257bb780cf131707f3e5312e1e72d83a5509256  events/examples/finance.payment_confirmed.v1.json
a1f74793255fc6ddf01b10070990df206d72dc6462d9b07206e953b968a873a8  events/examples/finance.payment_failed.v1.json
0f91da2c29cfbfe3efd30577e868aec15801414c16ff95e724bf684d767c024e  events/examples/finance.refund_confirmed.v1.json
bf7d7d855656c4b6055f747c3abb1b9abdbed3e80a3be42d7114eaec5ea83e9c  events/examples/finance.revenue_recognized.v1.json
976dac35132393265272d066d28a6b427696cd068e52e8afdabb968c7845093c  events/examples/kyc.decision_recorded.v1.json
8cc47a8ee7fbfa67f1623ad12fa4d84ad3f89f322b3de2a2791ba55b58730d8b  events/examples/kyc.refresh_required.v1.json
233fc1af3322f019f73c8c951b791cc19785a2343ca550877d33b35391335f7a  events/examples/member_portfolio.changed.v1.json
da7a73beb3fcf1f93e0f5a7477a674951b2eb3d453d24f50eadc5f79354b7655  events/examples/operations.privacy_request_changed.v1.json
474303db9b8447a01b0dd4b1daf5498b7fa69fe61975e5759b21463182e9c783  events/examples/operations.recovery_drill_changed.v1.json
78f85bcdf747ccebe8e294eeabee29a01b7fc0c51856b887b03540a6bbfb0159  events/examples/operations.recovery_recorded.v1.json
11515e3cf9a8c3c212e2c52eebb4e56498ee60d949b78561e6131eb13c4cf0e3  events/examples/operations.security_incident_changed.v1.json
dc9edca8d6ce57e6685543e3a7ec1cdfe9feadd035216f1f3cad83e420e73c4c  events/examples/operations.vendor_governance_changed.v1.json
f6d0648eb7c330ee13fe3ee8fd017712b623a1b5a961b3f8432e2a0034019a5f  events/examples/ownership.assignment_changed.v1.json
d8074d91b970db446b656cf09febea9b26b8f7ded1cc8c42267287989a016378  events/examples/ownership.employee_departed.v1.json
4c3e079e619385ebd7333843882d3d95c687ab5887f86e059a58f5f4e69da847  events/examples/ownership.pool_entered.v1.json
a5fe36e5bc55ecc88f7b716b2934cfd18a1b49c0bb0184019653fb9e744240bf  events/examples/portfolio.catalog_approved.v1.json
220d2664a90660ccaf44c99dd3039014f78094a9e93f3d4edeac4bea72dff161  events/examples/portfolio.catalog_changes_requested.v1.json
bdf60d8c602747104ea91c761733d485bb065321eba8f37ea01957ecbc784ed3  events/examples/portfolio.catalog_description_revised.v1.json
eefb1b6cee044bc7346cd24f1722a2cf6ed5f902084d26b6b87f7be3cd618a07  events/examples/portfolio.catalog_paused.v1.json
52cc0765b46b19166b1e5343f0c200edf29e686e705e0c2d13fc7e8583183ae5  events/examples/portfolio.catalog_product_verified.v1.json
5faead6e9a8045bb7c48ac00022f07f1d58966431fe1ae3941f5b2f0700ec18f  events/examples/portfolio.catalog_quarantined.v1.json
bd213a8fea6cf70fde5a49bf85daa1707d4317ddb4a57b98eb48da28cde66e05  events/examples/portfolio.catalog_reassessment_required.v1.json
fad28b79a57ec4297fed65f897b99dcd75ae1595d3882ff26b0a5cdbc3329de2  events/examples/portfolio.catalog_research_verified.v1.json
f7f6f83b1fabc33493fc2766f6212d88d8987a68525e31160f0478c415461a37  events/examples/portfolio.catalog_resumed.v1.json
144a63625e861b83cde18c530993eeb08e9acd60d04bf46ddc5f9b15b0d088ef  events/examples/portfolio.catalog_snapshot_received.v1.json
8732c82e21ad994b7bb455693f2b9602c3a65e730d3398662a8026f493899143  events/examples/portfolio.catalog_sync_recorded.v1.json
0245b38a5b4c9497d79cd5c90c80d273268ba35fb2955dccaf06a50e804e56b7  events/examples/portfolio_matching.action_recorded.v1.json
096d4d09c69c589250f86f5bcccf558712a4ee8cdbc816fc3d0ffb7d058d2fbe  events/examples/portfolio_matching.overdue_notice_recorded.v1.json
873d2c280e2739bdb52ce4641656e3545d36b33a72e833efb6851146ff277505  events/examples/publication.corrected.v1.json
07a0efc33015e477e7200aeb2040a705620a8c9ef3d45d6f44b99522b7771ba9  events/examples/publication.created.v1.json
e3a07f893c8aec4e89a5003d12126166a296a589b39e803b85b156f998490acf  events/examples/publication.withdrawn.v1.json
7a8a502db21c5e155a5f4795ec89b31eae44ac42d776a9e22baca247eec1cf65  events/examples/report.signature_revoked.v1.json
2d218fa88531f7f9f10fa7c9f817e4703754ec5a7664a411e75e5ce72c24f9ec  events/examples/report.signature_verified.v1.json
28dad7e12d3fecf272bf734580ba7140d73ca6686ea5f87d226fc6a78715f465  events/examples/report.version_frozen.v1.json
bb67ddc8748005c2a6434a792cf7887aa49b4ad68fafe8484bb135388bec498e  events/examples/research.candidate_received.v1.json
70b57663c98cb53729e3eec8d6a463a87ccfb01074cb4406c3fcf9913a71bcad  events/examples/research.candidate_superseded.v1.json
da9d7cb0e792b2636613ae16ae92ff1012440ec96ca5bb5ab5d7aa3c084676cf  events/examples/research.candidate_validated.v1.json
45732f3e2b5f2bd6978d3ce0bd4ab016d5bad46d938310d52701a90946177ec5  events/examples/review.revision_received.v1.json
98ba5722355056e054a188f22d0ddd7ffc6ad8a41708b540ca91092a7f83ebc4  events/examples/review.revision_requested.v1.json
f9bb0bca30379fdcc12fbfd8ffe4f95f0a0c09585c8d9940a7a4400099ecc696  events/examples/suitability.assessed.v1.json
96e2b90edeb5bddb19830bf638677bfb426f96de54631270112e20155c63f420  events/examples/support.case_escalated.v1.json
41dc3b1a17444bd479449ad3cc66ac5ed936a1663cf924df6845cc64378434d7  events/examples/support.case_opened.v1.json
2b2aa5af187fcd14dfe3ac45f0771079c5f338e5154719cde3467615849da7d9  events/examples/support.case_resolved.v1.json
5ecd2d8eb5d73de1f67fd1d229df0da657f0ba63d3ed3156d9740e0638a9ff32  events/examples/support.response_status_changed.v1.json
befe1966fdd6406f00c361a463c4e20ce931bd206ccf8f5a3de999e82c461be0  events/examples/support.service_fulfilled.v1.json
32b836b2278d82a0b2f18214b02d0d2fbacb10d6dc0116ee1ce8ccb9352bac13  events/registry.json
ae6e789e17466a032278b30acaea2472b7a60cd4b70fde142abccd93967390fb  events/schemas/aml.case_changed.v1.schema.json
2a5e61355c072fb91b1af631b9925741199aba9e6c853f0a45d1bd90c5eb1fda  events/schemas/application.company_decided.v1.schema.json
aa7008016593d714ac235ea4e2701255ddfcf25217cae78d5ef4e7a47abe4fd1  events/schemas/application.created.v1.schema.json
1b817f0c7545950a85cd1266f2629a66dd1d0c911b60c27ab516e752d4241587  events/schemas/application.customer_signed.v1.schema.json
77268f5f40b65f5a59547f905791b5e75828feaa3a3786e14725c9aa77613339  events/schemas/application.information_requested.v1.schema.json
e618d14abfcb7b9d7f975afa398fd8943b8ed2e3113e015741fd2a05e6026895  events/schemas/application.revised.v1.schema.json
678cf2b0b9dd3e3d5eb9e727bc05fa47ac0efcb59204dad896911d460c084d4b  events/schemas/audit.legal_hold_changed.v1.schema.json
f749e40952a2196d2f548e760f480229e3b9a8ca29b79a3a8023adb8e7244332  events/schemas/audit.plan_changed.v1.schema.json
4e4a09393e6f5f5af362889e9852f832683c0dd87336268d2dd6ae7b9016d2f9  events/schemas/business_clearance.changed.v1.schema.json
85f3351964faee139eeaa0b92e6a62c3d926b9f1fd0e01538ad34e7205b8feed  events/schemas/commission.adjustment_recorded.v1.schema.json
d32ec32840d844de8fcf8ec722a71f7072149a03154c2f2a5ef7ce44a519334f  events/schemas/commission.run_approved.v1.schema.json
889701ff5567f509dc2d2f055718de50214c60d32ca8d9702fa17db3392bc36e  events/schemas/commission.run_calculated.v1.schema.json
e0c2059d56273de237921f83828bebadfb139c2bd91b41b2088b61b71c2dcd73  events/schemas/compliance.material_changed.v1.schema.json
29fb32845f6af1c0a58697802ccfcdaf0a8c9ed588c26d34b7d1d151f59dc04a  events/schemas/compliance.policy_changed.v1.schema.json
b8281273a7e9e3a71cadbc0eebd3d833bfb2386dc58ca2466b22982cb8d89af3  events/schemas/compliance.usage_review_changed.v1.schema.json
5614275adb103c67062266bc409cade1b2e4d41131924de5fac2f4f7af0a0917  events/schemas/contract.effective.v1.schema.json
8ee92465ba9e271f4e51ab7eba4c938f85b233870c1f4f1e0f9799cae72cc533  events/schemas/contract.renewal_instruction_recorded.v1.schema.json
e1c747a669c2a62c3ad763ac806fc89290470e9b0736f8080a163f839c1eaa1a  events/schemas/contract.service_ended.v1.schema.json
7d83e15eeabf7132351ea7d6e8865a07a68e5041d28e1b3f101c9173e8be5caf  events/schemas/contract.terminated.v1.schema.json
2b3e809196e481592eb47241b5299d539aec2caa5db60f45bd1ffff17f44332f  events/schemas/crm.conversion_decided.v1.schema.json
b28d2abc5e2574da3be9042a4b7cfdc165e643a2dd568b88eb903aeccff633a9  events/schemas/crm.opportunity_changed.v1.schema.json
000750388d305f0e426f554b24aeccf041beb641f2d6ed24fb81c7ccdf00ff9c  events/schemas/crm.source_generation_recorded.v1.schema.json
f698dfbbda13870378bebcd469cd1b40288c4684d970d669ad4854c5e065ebf9  events/schemas/crm.source_rule_changed.v1.schema.json
de9f18c2a2b2b6a36ce9d8bb912a4c1ff7e587e2b97b48a56fd3130f2475bfe7  events/schemas/crm.suppression_changed.v1.schema.json
65ffd17e174f9903e6a3608073eb5b7506a5201e34a614f2a027c09fb7b64e14  events/schemas/customer.consent_changed.v1.schema.json
a3439c50d67c8019231d66c5c2a397a027107a6bff10b0963d7577b61230d3ff  events/schemas/customer.created.v1.schema.json
0085cf27ae99474bdd71910fc8cf2b65867cd06f76e7e8fe345accbfe2ad4048  events/schemas/customer.identity_linked.v1.schema.json
17fb6aaa3a6141257561d037fc88adf63a127178ac9078b9a5df7096234ed1af  events/schemas/customer.profile_updated.v1.schema.json
b6e24b30f9b4006512b89e2e5177b1f470fbc77331f1584960cffbe5946259be  events/schemas/decision.case_changed.v1.schema.json
ce0e42e3234f5a5b8bd187245507c5835181f9e7696a6b4aaf95112707712cda  events/schemas/delivery.status_changed.v1.schema.json
1180efbcafaf4abb300a185e74d666d31be60683bd6bb264edab9202af97775f  events/schemas/entitlement.changed.v1.schema.json
302383d295b26e09faa81473884fdd83792434071f5db3ab2d159e83e298ed30  events/schemas/finance.accounting_export_acknowledged.v1.schema.json
56a70965a9c15daa1dd4a5ddddf4e1c2cb6c4bd07a98ddf397c9b1db87898106  events/schemas/finance.asset_changed.v1.schema.json
4f429250b82f5b395ca3d62deb9daf320d9b25dda402f9afd67819d0336b537a  events/schemas/finance.budget_changed.v1.schema.json
0d10ea2521dc87afd12b3268c5a875915a28fd1391453d8cee2136eff5a41506  events/schemas/finance.cost_allocation_changed.v1.schema.json
3843f01c337a9cc6edfb83ba10b5a846f001ed588d44b9287792718849af6818  events/schemas/finance.deposit_changed.v1.schema.json
0a20b84c02ea1782928cfc091710d2549463594326630e2c525649ec1b7b22d3  events/schemas/finance.payable_changed.v1.schema.json
539ec22b65d702f1943c9ef60b50f15c6de85e486ae61434c61493e180f1ae02  events/schemas/finance.payment_batch_changed.v1.schema.json
711559d4f4808b18362f6f134f4a629a1287d3e12ca326529f93a99e7a8ed7c6  events/schemas/finance.payment_confirmed.v1.schema.json
036c4a37b563b61bb076add881c6d4e778e097e50a6d2fd4946f3ced24d2d4e2  events/schemas/finance.payment_failed.v1.schema.json
39a02d474437bfba9dccad4cccac288e227877f17331c76cad560b4eeba9b925  events/schemas/finance.refund_confirmed.v1.schema.json
1e7b80934370129fa8a390edea9b6d9e3c93a962050c860f0a8d334e32d2f2d2  events/schemas/finance.revenue_recognized.v1.schema.json
6684c40b2c087d7fb013c7e81bb41364502b5fe72769447ee9543782679f5d31  events/schemas/kyc.decision_recorded.v1.schema.json
da8078a122bc4941854c7f832752b6f56d95da1d08ddc0b32627c5270d335b1a  events/schemas/kyc.refresh_required.v1.schema.json
42bd396495b2a27e3d62d8f27777f8789cedda0ce687cda69e4f0a4b8c9623ac  events/schemas/member_portfolio.changed.v1.schema.json
0a53502f7a7ebd94b90768487ad0f7863ccd17ad382379c88a7c0829f9bb4ab2  events/schemas/operations.privacy_request_changed.v1.schema.json
19b3c390388559198f6e8ca1cf6dba9e39603c83ad095f0b8b58cc4567f08652  events/schemas/operations.recovery_drill_changed.v1.schema.json
fce44b3f4d95710e395f103e0dedf8f45f844b2bb974c8eff16a24e081d2f060  events/schemas/operations.recovery_recorded.v1.schema.json
770c85a83b6c1fbe985cd2d687b73396564a2cab3c8be2ff9ee8a6743d142071  events/schemas/operations.security_incident_changed.v1.schema.json
d18f120b55378586efae9cb1c753bd73546b65bede049247b0d7aa141e71a658  events/schemas/operations.vendor_governance_changed.v1.schema.json
a3d4c2ef949a526e7f562f45142b04b07e9ed9b1f4289a1ddd7b5d2b28143ff0  events/schemas/ownership.assignment_changed.v1.schema.json
13c21b27c73260537f92d55daa90f610a8a8a15fcf60251b7257093447820cd2  events/schemas/ownership.employee_departed.v1.schema.json
74de9502ae77ee1aa5dc45cf61248668f98bbdcd6abf639c0175ecc470022a3a  events/schemas/ownership.pool_entered.v1.schema.json
c24e5ada7c0d9bcb11f636a62cb113b58cb954c5374f005a6bd4afb2ae2bab62  events/schemas/portfolio.catalog_approved.v1.schema.json
8cbf23689e07804a26c508ee40011fca3b70452fda923c5e2659b698775d2e4e  events/schemas/portfolio.catalog_changes_requested.v1.schema.json
7ff8c845e7b58031ddf1de6316fffef79c0e0af62304e787ab6f000a0f17ec7d  events/schemas/portfolio.catalog_description_revised.v1.schema.json
4d1c3e1e512dd9a1888302edd0793f482a15f72e0bf634863eb86295ac0a44dc  events/schemas/portfolio.catalog_paused.v1.schema.json
5fc7995aa0b06de58b0a84c1cf671f3dd0a6039fee07e6f84fdc41645f5e7388  events/schemas/portfolio.catalog_product_verified.v1.schema.json
23620ac6bc31a18e18cb8373b9a8591891dae695893c423cdc45cd95331ce536  events/schemas/portfolio.catalog_quarantined.v1.schema.json
fff5ba579fc5f27d23db3418e3dbb6e559d4322d7c254fd38422ae14ff86e07b  events/schemas/portfolio.catalog_reassessment_required.v1.schema.json
88b3feb847343b918aca16f7d754d37a0e9a23b498dc621e40f86bc1301873e2  events/schemas/portfolio.catalog_research_verified.v1.schema.json
f2d54638f910188d1dc8a80f7d5c7cf3728af6532262939e1304ffd7f3fd8cfa  events/schemas/portfolio.catalog_resumed.v1.schema.json
ff4c09a47519ab6c5f9d00bc7ce9be23c1a5dc9af86aabaae055b47074d77369  events/schemas/portfolio.catalog_snapshot_received.v1.schema.json
86bbe74f569dcebb0eb1647e40c76048ac639a4e277ad24fa851d56b5fab7333  events/schemas/portfolio.catalog_sync_recorded.v1.schema.json
f71022fce976c88801d9a5c66c1d28391fa59efc3845c6d92c1ce5005a24c592  events/schemas/portfolio_matching.action_recorded.v1.schema.json
8271b7932fa7db2412628d0186a131610f507ecc154f47649798557dd7d2fbde  events/schemas/portfolio_matching.overdue_notice_recorded.v1.schema.json
2400711921ec27cc97596c4bfc0017670d46317d39058d66d47a667bf681953f  events/schemas/publication.corrected.v1.schema.json
3cc1158556fcdc05fa267289b3fe2ce68bf4dc244b0b169f361796b2fd296044  events/schemas/publication.created.v1.schema.json
f4c8efed7589642fabe90e479bca7e60ea1fe0367af93ab51e140ba2a0509f73  events/schemas/publication.withdrawn.v1.schema.json
a00df6cf3ef081b5d83262cf699de0959261b2e2b50b10d6519ff85ffa2875f6  events/schemas/report.signature_revoked.v1.schema.json
44e17b3f197ce2275045b9ea9de4585d376e9a164dfedb31431be335bdbe7867  events/schemas/report.signature_verified.v1.schema.json
f5cc83b98f528998942cd6b510f5836eb8b53a021ccca036726b3f845dd031a0  events/schemas/report.version_frozen.v1.schema.json
648328291f204304555e810b610fccd5c514d6e296c0f32da28dff2c071006e8  events/schemas/research.candidate_received.v1.schema.json
f4d9ef7ccc515b05ea52a24c243e477111bcabb6e6ffea93bf464b5c2ed226f4  events/schemas/research.candidate_superseded.v1.schema.json
747d41a8f06f1ca4fe7cc72ae7b2cb46dc151e18a1e66835f5a861d6dadbfe40  events/schemas/research.candidate_validated.v1.schema.json
c18b3a9bf09da0f82b7b092cac2239dec5519b0cbde9c94e7640a7cb7c4ab866  events/schemas/review.revision_received.v1.schema.json
044cee8d67998799f44243d129fcf34ff414f7fe1a4b6fa12f7b9d083dd345d0  events/schemas/review.revision_requested.v1.schema.json
69c6a7707af7868b89161e9b343658f974704d57dc2b505ec563a1e5436d9f7f  events/schemas/suitability.assessed.v1.schema.json
700854bf50ca12d00cd5c3dc2c4c23a971424b5cf5c277d632d2af2e6900d995  events/schemas/support.case_escalated.v1.schema.json
bfccbe66d162d16ecef7bca83ba99c657e96b463831a4940ef8b4ed1d3e7a81b  events/schemas/support.case_opened.v1.schema.json
9144ad1ad758d9caba9ecc05ac8ed955f25e3ff5b2264bce891bb2fabae37cbd  events/schemas/support.case_resolved.v1.schema.json
af5faf124083f98d292b39b51c681fd63a3e602ab816107beba857d86477ff4f  events/schemas/support.response_status_changed.v1.schema.json
2752286560a435c1a70f0b4eba272b7d8905afda138118d824912ab343fb0c77  events/schemas/support.service_fulfilled.v1.schema.json
37a2d1b223a2fe9e7ae703121c951def78d757cca082ec86b6aef512075efd87  project/module-manifest.json
98e91d37387130b2ea7428b31f6d8f09e17ce7f2c2f6d976130838a4bfe2bb2b  workers/tasks/agora_review/RUNBOOK.md
6890e7ad062c7c00c3c89022faf5518b63c06743ce720077938b8a3c81ab117d  workers/tasks/agora_review/__init__.py
9f4b3d4a059cc2ad96042ba9713aafc514c014b11dca419830c60a079bd8f4b9  workers/tasks/agora_review/consumer.py
da89ff76f7a3e5c38ce8dfec7d3ee2b19e2dcca73d522a93af94d0ce98ca3a0d  workers/tasks/agora_review/tasks.py
9095e9b4608bc6db4efc05f96dafd4e32271ee7d8f44119462263dc670ba2fd4  workers/tasks/aml_cft/RUNBOOK.md
c0e749528ec473ccda566779866bb49049b9efac0308e6344ea6173cbea87c56  workers/tasks/aml_cft/__init__.py
8f8508151157c4a4e51008067fa6865252dc0f9cc00bd86dfe9eeb30ce75c63c  workers/tasks/aml_cft/consumer.py
21c1c792a7d26976512dbdd8604437ffdcc6008f4f5ec2bf47b4658217ba1764  workers/tasks/aml_cft/tasks.py
c6c6620b97251e4fae2260b093f856b01e6b19a9afd7377a853ed26571e6ca26  workers/tasks/catalog/consumer.py
9a82648f35f40a4cd67f5684a7547ef1d852d2fa065ae8f656eab3df79a6454c  workers/tasks/commissions/RUNBOOK.md
2dcbaa9cf484e2c6c99d9622bfc79d50c62fce10e4709461cbc84399bf0cb0da  workers/tasks/commissions/__init__.py
61d7ed25b272b4b14e703b06371b43696451a34236a4170162729eeb76f0c726  workers/tasks/commissions/consumer.py
1f67eeb488893083ff6081e9107f210f1407f1471f1820157b8e5d5dbcfd8d59  workers/tasks/commissions/tasks.py
d2e325ff99e91bf8490dc1ac6710320ff2e91825fde151dcc6264085edeea5fc  workers/tasks/contracts_entitlements/RUNBOOK.md
944c80c311ec80cc4f53189eb400aa9b98a535dcdf6d15e14318aa039fc9b89f  workers/tasks/contracts_entitlements/__init__.py
170a2aefaba632bd596bd9d8171134d41d8a82357e751121a53d0d8b5b87a013  workers/tasks/contracts_entitlements/consumer.py
6e7d292661aa1fe56e201c6672427e662b07609202aef976a3830e67d1bd1450  workers/tasks/contracts_entitlements/tasks.py
96a6ebc2634a0ba4ede6f7860bd774fcae339df8309d9d347893ad11df7fe494  workers/tasks/crm/RUNBOOK.md
37ce21cbe9e4a3a5940d97e6ac8465befd8fc5c29b842b2a8c099074c47036b7  workers/tasks/crm/__init__.py
bd447e73d83f7e7b8d8ad7fd819204f9b4f9e323de9ee5b6ee0388a972ab5b1c  workers/tasks/crm/consumer.py
4af35ca2c1689c0d594fc7d6bc8a1372cf9194acb9efc68482620a0e6ca76988  workers/tasks/crm/tasks.py
f71e06daabf4d6dc4f21e9399dc74bee4482d4eee937a935f57fe1dd1153de0e  workers/tasks/customer_identity_application/RUNBOOK.md
7ee4363de63c248404690972980addb75a0dd22103efaef7d253449f6f9b5b38  workers/tasks/customer_identity_application/__init__.py
a4a124ca984e3e6f0b234ccbf9785d05512dd497ab2ea002899ee773dc458da3  workers/tasks/customer_identity_application/consumer.py
319a13bc8e44381f0de347d874ab3879d01cd5cdc76139c2518e0a1aacb6bcd7  workers/tasks/customer_identity_application/tasks.py
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  workers/tasks/decision/__init__.py
e441cb85bb337b735c0799d6506c83029c1f49091da78e6624799dfb1aa52ee7  workers/tasks/decision/tasks.py
73c0d5853eb2e63dc97ecada90de058bccf60b96b4a5a512724b8704d8ace903  workers/tasks/finance_control/RUNBOOK.md
578738c38fd0e62036ffde9d67641aedd39c039c7fa3c567b4da08665fa7ce1b  workers/tasks/finance_control/__init__.py
3d412e60313a1f6bea48ead6496c006f9d63a6c44e78da857dbc75d14dc235c6  workers/tasks/finance_control/consumer.py
1dd2d50f3504f59f0bcb1e513728eb41b68d769a70891258809a083ab8cad290  workers/tasks/finance_control/tasks.py
8e40696186533957e4abfa4aacd460e04cb4da961d2700d51ec0e424e94adf4d  workers/tasks/kyc_suitability/RUNBOOK.md
ee31980d6e94dfe9b1650c0c9f4b8b6a088dfe2f73c61a90737a1752a743bab6  workers/tasks/kyc_suitability/__init__.py
0a3be6ec69c94bc500bfb97bcedf89b689d38f9cd08b8ca2a9d1177e6d9d0695  workers/tasks/kyc_suitability/consumer.py
df17b32998e0104d4346cf58591c31d098a84f728c523642c6b286a150160a84  workers/tasks/kyc_suitability/tasks.py
a9420676699fafabb68ac78c7f09f8f6568adc678a5cd089ae00c45894fe97fd  workers/tasks/legendflow_delivery/RUNBOOK.md
807a87e8b5aa20c48a1787e0c69f5675978d518a758e0fa68b8331c2dd84e5d7  workers/tasks/legendflow_delivery/__init__.py
65aacbea7df854a062fc8a902df43c85fe9bd8ff2241ae015cbb83fa9c555900  workers/tasks/legendflow_delivery/consumer.py
88a103d01948d0e470b96febf7932c7ab67af4139313d46f957dcb49606ad664  workers/tasks/legendflow_delivery/tasks.py
6d31eb63dbba807edc7b87e667f37a5d4876eac8fc68a671d83ab507800e81bc  workers/tasks/member_portfolio/__init__.py
57379ad1dd5c60098a1df1e592f28f3af1fd5e940b8d039d48b48c2113a732ef  workers/tasks/member_portfolio/consumer.py
44f1f44e8d6eebd5ba58958e41cf614826d9158e748b084ee13536fcb74f7bd9  workers/tasks/member_portfolio/tasks.py
38dc0e7071fe04fb6a3fc11b1d4da6f064cfd347c8bd88aabe0bef3bd2461b35  workers/tasks/ownership_pool/RUNBOOK.md
a74ffa9d359fd655fcdf5defea991954a6d1c8f462a1db845e500c5c8c14b43f  workers/tasks/ownership_pool/__init__.py
621d01b3ff4d0d147a15d577818b5fae5f03a636542e94f6a4571ef0ba9626f4  workers/tasks/ownership_pool/consumer.py
f28e31b97e4423a21c21a4306aa1995eb5423a38fb72ffe75f3e2c30feab7d4b  workers/tasks/ownership_pool/tasks.py
2a3a789ca66b3d498e93f6309ee9dfcfccbf5bec46b97347128ad1465d7be3a1  workers/tasks/pantheon_intake/RUNBOOK.md
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  workers/tasks/pantheon_intake/__init__.py
ec932ef02ceace5e21dc08169641f11625f6d344bb8807af42c2c0d88b7a56a6  workers/tasks/pantheon_intake/consumer.py
db978dc59c20b9275d60d6c71364d70afb1fdfdedc7dd6a40f622800ae0de50c  workers/tasks/pantheon_intake/tasks.py
f46693501e9bc29009f45088bc87abb774ab0d44050c69d88fa9de8c17aaa319  workers/tasks/publication/RUNBOOK.md
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  workers/tasks/publication/__init__.py
3f6830b416c9a7ebfb656349ecfe8da02cb1fe18a2e42784e85aef8c7b751741  workers/tasks/publication/consumer.py
8af947b3cda19ab3dc34ccb6fb0ac21458356e9f210994968a1f0d312f45d3a2  workers/tasks/publication/tasks.py
5bb96979ffc45f4579526b28acd9e77e4fd33af4982743e1a63ab0513104efe6  workers/tasks/report_signature/RUNBOOK.md
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  workers/tasks/report_signature/__init__.py
c1e83ee47dfd7b7b84281f404db592386ceeb296ef90c8cc184b0b806c04e5d9  workers/tasks/report_signature/consumer.py
97aeaa13de42b7ec1ba6be317ec144f490588fe24cd7e09afc596702093c2079  workers/tasks/report_signature/tasks.py
21aa64acd335f8d6dac5f9ca9a387035e3495469781a7576e014a97122d71b1a  workers/tasks/service_cases/RUNBOOK.md
ef678f34ae271dbcc165e1fcedfad293eb3afe82be9d95a866b1808c4afae7dc  workers/tasks/service_cases/__init__.py
6d5dc60d85c9b77bd03ea853f451c7b0c5d0e2b0b0be6ec2647bc97a0ae468ac  workers/tasks/service_cases/consumer.py
8e5de6870d4b2fd1d7ee628f82085a0176469b8b472f8346208c56efc3c6df35  workers/tasks/service_cases/tasks.py
```
<!-- END inventory -->
