# UX5-COMPLIANCE-DEV-11　素材清單異常回應與重載

合併後接回 [UX5-COMPLIANCE W01–W04](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md)。本卡修正 S18.1、S18.2 的共用素材清單入口。S18.3 制度工作頁、明細與命令恢復沿用既有流程並納入回歸。未改母卡或其候選。

## 版本與重跑方式

- 分支 `codex/ux5-compliance-dev-11` 從 `origin/dev` 的 `476be57c5fba9fd23e0b05ad5089ed38ca6738f8` 開始。`git merge-base --is-ancestor 5cc4b626b8eb2e3b822e94531dbe2daa2a390409 origin/dev` 退出 0，已包含 DEV-10。
- 修前 `cec2dff500cec05d435bdc59c854e7ff0f003d30` 只新增測試。修正讀取的 `ce5dfbd0c8ff37045d270679bc86f3f90253f143` 通過原三例。擴充測試的 `7f33891c5764f6acb6e855a1fb92b66621c63d0d` 再補未知狀態標籤斷言時重現文字留白。修後程式與測試為 `aec26c94aba1f412e249851895f890256d395e77`。後續只加入本證據檔，最終候選完整 SHA 與同版重跑結果見本卡 handoff 及 PR head。
- Node 22.23.5、npm 10.9.9、TypeScript 7.0.2、Vite 8.3.8、jsdom 26.1.0。工作樹內複製已安裝的 admin 依賴與 `.bin`，使用獨立可寫的 `node_modules/.tmp`、`.vite-temp` 和 `.npm-cache`，未沿用共用建置快取。下列命令從 repo 根目錄執行，測試前先建置對應版本。

| 命令 | 修前 | 修後 |
| --- | --- | --- |
| `npm_config_cache="$PWD/apps/admin/node_modules/.npm-cache" npm --prefix apps/admin run build` | 退出 0，`index-0TLjRc-q.js` | 退出 0，`index-ZIwlZjuL.js`。兩次均執行 `tsc -b && vite build`，Vite 提醒主檔超過 500 kB |
| `node --test tests/modules/compliance/ux5-material-queue-recovery.test.mjs` | 退出 1，1 通過、2 失敗 | 退出 0，20 通過 |
| `node --test tests/modules/compliance/*.test.mjs` | 修前只執行最小重現 | 退出 0，233 通過，含既有 213 例。修後兩組均 0 失敗、0 略過、0 取消、0 todo |

## 正式呼叫與逐項驗證

[回歸測試](ux5-material-queue-recovery.test.mjs) 在 jsdom 由 dist 載入 `/admin/?as=operator#/compliance`。實際經過 App、身分選擇、`authorizedFetch`、`ComplianceScreen`、[Materials](../../../apps/admin/src/features/compliance/Materials.tsx) 與 `ComplianceApi.get`。使用有新增權的合成 marketing 身分、合成 HTTP 回應與讀取身分標頭，草稿案例以 `window.confirm` 模擬取消及確認。每例檢查未捕捉錯誤及所有非 GET 請求，包含附件與收據查詢，20 例均零 POST。

| 觸發情境與測試 | 程式依據及處理 | 修前與修後觀察 |
| --- | --- | --- |
| 缺 items、null 列（2–3） | `Materials` 的 effect 先以 `validQueue` 檢查完整回應，通過才 `setQueue`。故障清除清單並走既有警示 | 修前分別在 `items.length` 讀 undefined、`row.id` 讀 null 拋 TypeError。修後各一次 GET 顯示「無法取得素材清單，請重新載入。」點「重新載入」再一次 GET 顯示草稿 v2、可用 v1 |
| 合法空頁與其他異常初讀（1、4–16） | `QueueView` 核對陣列、可安全選取的 ID、標題、正整數版次、狀態與可編碼游標 | 空頁修前後均顯示「尚無素材。」及新增。假陣列、異常欄位及游標均無空頁提示、新增、列按鈕或下一頁，取得合法回應才恢復操作 |
| 第二頁混入 null、未知狀態（17） | 沿用 `cursor`、`reload` 與回第一頁，`knownState` 僅決定文字 | 不顯示部分成功列。GET 順序為首頁、第二頁、同游標重載、首頁。`future` 原本顯示「後頁素材 · v2 · 」；修後顯示「後頁素材 · v2 · 未知狀態」，按鈕可用。`node --test --test-name-pattern="broken second page" tests/modules/compliance/ux5-material-queue-recovery.test.mjs` 加入標籤斷言後退出 1，修後退出 0 |
| 故障後 401／403（18–19） | `denied`、`forgetAttempts` 與 `restrict` 仍使用原無權分支 | 每例三次清單 GET。拒絕時顯示「目前無權讀取素材」，無表單、新增或選取，獲授權重讀後才恢復 |
| 異常分頁時已有補正輸入（20） | 清單故障保留獨立 `Selected`，重載仍呼叫 `leaveMaterial`，由 `useCommands` 重讀同筆 | 取消保留原輸入且不增加 GET。確認後各讀一次第二頁與明細，空頁與同版草稿可並存。完整回歸另涵蓋 DEV-10 明細失敗恢復、身分切換、原鍵收據與 412 比較 |

## 契約與未驗項

`api/openapi.yaml` 的 `list_compliance_materials`、`ComplianceMaterialQueue` 與 `ComplianceMaterialSummary` 未改。`apps/api/src/modules/compliance/http.py` 的 `principal`、`_read_response` 及 `service.py` 的 `ComplianceService.queue` 仍負責授權、租戶與分頁。畫面相容既有測試省略空值 `effective_revision`／`next_cursor` 的回應，容許新狀態字串，拒絕原型屬性名稱。未變更共用草稿、API、事件、資料庫、migration、外部專案或正式設定。

本機僅驗證建置後 DOM 及合成 HTTP，未啟動服務或執行 PG、真實瀏覽器、外部驗收。Antigravity 同候選獨審、CI 及合併由 candidate lifecycle 追蹤。Windows 三寬、公司核定及合併後的 `operational_acceptance_sha`、`ux_v5_acceptance_report` 留在母卡。
