# UX5-PROFILE-DEV-8｜M01 註冊收件清單

接回 [UX5-PROFILE W01](../../../project/ux-v5-workpackets/UX5-PROFILE.md) 的 UC-01-A／E02、S00.2 → S01.1。交付既有 feature 內的唯讀元件與合成互通測試。正式入口與母卡驗收仍待接回。

## 版本與範圍

- 隔離分支 `codex2/ux5-profile-dev-8`，base `8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`。git fetch origin 後核對 HEAD 與 origin/dev 一致，git merge-base --is-ancestor 8785c8f0a44722d51cb43800186da33454c21ae5 HEAD 退出 0。Supervisor state.workers 依本卡讀回唯一 running run `codex-20261220T152845Z-02846d66`，start、progress 後 show 為 in_progress。首筆產出 `31346345b3a63be0eefcef9c2323d0947e550f17`。
- 核對前七份交付。#127 2dadb61e 詳情與版本比較、#140 b2431440 原要求與通知恢復、#144 e68c54ed 合併草稿、#161 f18d0c68 更正草稿沿用原流程。[#185 b0654698 清單服務](ux5-registration-queue.md)、[#207 8cfff916 HTTP](ux5-registration-queue-http.md)、[#321 8785c8f0 標準路由及 client](ux5-registration-queue-router-client.md) 已提供讀取路徑。
- 變更僅 [RegistrationQueue.tsx](../../../apps/admin/src/features/customer_identity_application/RegistrationQueue.tsx)、[index.ts](../../../apps/admin/src/features/customer_identity_application/index.ts)、[DOM 測試](ux5-registration-queue-view.test.mjs) 和本文。實跑產品與測試 head `399da8816ade31e7357b30b4f816919a1a6641fc`，後續僅本文。完整候選 SHA 見本卡 handoff 及 PR head。

## 接回方式

正式 [Customer360Screen](../../../apps/admin/src/screens/onboarding.tsx) 的 RegistrationLookup 目前要求手動輸入收件 ID。後續應以 RegistrationQueue 替換此入口，傳入同一個綁定 authorizedFetch 的 FetchM01Api、每個登入與租戶範圍唯一的非敏感 identityKey，以及當前 customerId。登出時卸載，換帳重建 client 並清空選取、詳情和合併狀態。跨客戶入口先依所選 customer_id 讀取獲授權的客戶 360。

onOpen 接收 LegendFlowRegistrationSummary，取 id、customer_id、version。先確認客戶歸屬，再以原 getLegendFlowRegistration 讀取詳情，沿用 ReceiptContext、LegendFlowRegistrationReceipt 和 S01.2 requestLegendFlowCorrection。版本不符需重新核對，保留原草稿與比較流程。不得新增平行收件流程、由摘要授權更正或把 validated 當成人工核對。返回應在同身分保留篩選與焦點並重驗授權。測試宿主返回時重新掛載清單並驗證新 GET，未實作正式路由返回定位。

## 驗收證據

| 驗收或觸發 | 原始碼與測試定位 | 結果與界線 |
|---|---|---|
| feature 匯出與選列 | index.ts、RegistrationQueue、api.ts 的 FetchM01Api.listLegendFlowRegistrations、types.ts 的 RegistrationQuery、RegistrationPage。J 第 1 案、T | 基線僅有手動入口。實際選第二列，依序查客戶 360、所選詳情，確認事件與問卷雜湊，再返回讀新頁。未提供的更正旗標與 false 分開顯示。 |
| 篩選／分頁／空清單 | Queue 的 first、go、StatePanel。J 第 2 案 | GET 保留 customer_id、has_open_correction=false，前後頁使用原游標，改 state 從首頁開始。成功空頁可清除篩選。 |
| 409、503 | Queue 的 useLayoutEffect、failedState。J 第 3、4、8 案 | 409 清頁並保留篩選重讀首頁一次，持續衝突停止自動重讀。503 顯示參考碼，可重新載入。無舊列操作或假空頁。 |
| 拒絕、撤權、競態 | identityKey、customerId 變更重掛，effect 清理使舊請求失效。J 第 5–8 案 | 首查拒絕、續頁撤權、遲到成功不能覆蓋新拒絕或另一登入，回原身分重新查詢。 |
| 正式 client 與詳情 | J 的 Vite 記憶體建置、JSDOM、authorizedFetch、ReceiptContext。M、F、N | 合成 transport 回傳 Response，核對 GET 路徑、查詢與零業務寫入。未模擬正式 client 或詳情元件。命令回呼未觸發，查閱稽核由既有 M01 測試覆蓋。 |
| 同候選審查與 CI | Antigravity 與 GitHub bus | 交審時待確認同 SHA 獨審、必要 CI、merge。未代行母卡 operational_acceptance_sha、ux_v5_acceptance_report。 |

## 重跑

根目錄，Node 22.23.5、Python 3.12.3。

```bash
export PYTHONPATH=.:apps/api/src
D=tests/modules/customer_identity_application
node --test --test-name-pattern=same-session "$D/ux5-registration-queue-view.test.mjs" # R
node --test "$D/ux5-registration-queue-view.test.mjs" # J
python3 -m pytest -q -rs --tb=short "$D" # M
python3 -m pytest -q -rs --tb=short qa/test_ux_v4_profile.py # F
node --test "$D"/ux5-*.test.mjs # N
(cd apps/admin && node_modules/.bin/tsc -b) # T
python3 scripts/validate_contracts.py # C
```

首輪 J 在 480c1a97 同內容退出 0，7 通過。依共用設計補測同登入更新故障，首次截短輸出另觸發 EPIPE，於 `250b00ca88306bd648751a87482f31f738a19fd8` 重新跑 R 退出 1，0 通過、1 失敗、0 略過。503 缺最後成功摘要。修正 refresh 後只提供舊時點與筆數，403 不呈現。J 在 399da881 同內容退出 0，8 通過。兩次 J 均 0 失敗、0 略過。

399da881 實跑 R 1、M 130、F 13、N 57（含 J 8）通過，皆退出 0、0 失敗、0 略過。M、F 各有一則 Starlette TestClient 棄用警告。T、C 各退出 0。C 核對既有 240 operations、407 schemas、64 events、447 正例、475 反例。中央契約未變，清單 GET 尚待 steward 納管。

無 migration、事件、權限或 production 設定變更。未啟動服務，未做瀏覽器截圖、實際鍵盤焦點、縮放、讀屏、跨程序 PG／RLS 或外部驗收。正式身分、游標金鑰、我的工作分流、逐題原件與人工核對結論仍待母卡及整合流程。LegendFlow 為 NOT_CONNECTED，未修改任何外部專案。
