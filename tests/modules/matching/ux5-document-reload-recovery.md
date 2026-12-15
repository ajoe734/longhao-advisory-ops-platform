# UX5-MATCH-DEV-2 整頁重載與原命令

接回 [UX5-MATCH 工作包](../../../project/ux-v5-workpackets/UX5-MATCH.md) W01、W05，沿用 #129。入口為 UI-08 `/suitability/assessments/:id` 的 S03.1 評估與請求釐清。UC-03-A/B/C、S03.2 完整處置、W02–W04、桌面與合併後外部驗收仍由原卡負責。

- 產品基線為 `dd11fe58e77778240cc093e7c769a619aa285a19`。反例提交 `19cba82ffe724c6e71033ad8531fc5cbed3aa27c` 僅加測試。修正與測試版本為 `0ec8ad6a5957ad4553561f90299b7c47e27821f7`。交審 SHA 見本分支 PR head 與 handoff，後續只加本證據檔。
- 改動為 [MatchingScreen.tsx](../../../apps/admin/src/features/matching/MatchingScreen.tsx)、[重載測試](ux5-document-reload-recovery.test.mjs) 及本檔。無 API、事件、資料表、migration、共享 screens 或設計變更。
- 正式路徑為 `main.tsx → App → SuitabilityMatchingScreen → MatchingScreen`。測試用 Vite 記憶體打包，每次關閉舊 JSDOM，僅轉移分頁 sessionStorage 字串，重新建立文件、App、授權 fetcher 與模組。僅 HTTP 使用合成回應。另以 Python 測正式合成 runtime 的收據、稽核與 outbox。

## 契約與資料邊界

`shell/drafts.ts` 的 Drafts 是 App 記憶體內未送出表單，換身分或銷毀文件即失效。移除 WeakMap，僅以 sessionStorage 作為同分頁恢復來源。首次 POST 前寫入操作者與客戶路徑範圍、原鍵、時間、動作、CAS 與評估版、狀態，412 另記參考碼及最低比較版本。沒有保存授權字串、評估回應、Profile、組合、報價或歷史。寫入失敗不送出。關閉分頁或清除儲存後不提供跨裝置恢復。

`App.tsx` 依 identity.key 重掛畫面。共享入口只傳 fetcher，故 `requestScope` 以當次 storedIdentityKey、已掛載的身分選單及 fetchDevIdentities 的 actor_id 和角色交叉核對。這個接法限現有固定租戶合成環境，依賴 shell 的選單結構。正式多租戶接線需由 shell 提供登入主體與租戶範圍。原客戶重新查詢成功才讀取記錄。重播前再經同目標授權 GET，身分或目標不符、讀取失敗或版本倒退均不重播。伺服器 `matching/http.py` 的 _staff、resolve_context 與 `service.py` 的 _command 掌握最終授權與去重。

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
