# UX5-KPI-DEV-22 改善提案重掛驗證

母卡 UX5-KPI 接回點為分析期間的 Results → AnalyticsImprovementHandoff → Proposal。沿用現有改善表單、狀態文字與控制項。未更動母卡候選、共用樣式、API、事件或資料庫，無 migration。回退可還原本分支的 UI 變更，但會失去重掛保護。

## 版本與重現

- 基底 origin/dev 為 `8a91663ed7ba2059901a740224499bdc2a97bfb8`。比對既有 ux5-improvement-handoff-ui.test.mjs 後，診斷副本使用 native config loader 和單一重掛案例。執行 `node /tmp/kpi-recovery-check-a1cnefle/tests/modules/analytics/ux5-improvement-handoff-ui.test.mjs` 得到 0 通過、1 失敗，兩次 UUID 不同。
- 正式反例 `bd98bb5fd89e5b866011bfe4bb62665a629f1316` 使用 createImprovementHttpPort，執行 `node tests/modules/analytics/ux5-improvement-remount-recovery.test.mjs` 退出 1，0 通過、1 失敗。舊 Proposal 卸載時遺失 original ref，補填同內容後重新核對產生另一鍵。
- 修正版程式與測試為 `fb0b211dd86c155c5f1f88ed0843e37433066a21`。交審提交只增加本證據檔，完整候選 SHA 見同卡 handoff 與 PR head。Node v22.23.5、Vite build、JSDOM、合成 HTTP 回應，沒有開啟伺服器或瀏覽器。

## 逐項驗證

下列檔案分別位於 apps/admin/src/features/analytics 和 tests/modules/analytics。

| 觸發情境 | 正式行為與修正位置 | 回歸證據 |
| --- | --- | --- |
| 未知後改日期、返回、同來源再開 | AnalyticsImprovementSession.ts 的 improvementSession 依 App 既有 authorizedFetch 隔離記憶體。AnalyticsImprovementHandoff.tsx 的 bind 重建完整來源，Proposal 依相同快照取回唯讀欄位，未提交的 prepared 只留在元件 | ux5-improvement-remount-recovery.test.mjs 驗證六欄、原鍵、完整 POST 本文、無自動提交及核對後未送出草稿清除 |
| pending 卸載與回應交錯 | Attempt.submit 在送出前登記，useSyncExternalStore 讀取該筆結果。finish 檢查目前登記，撤權後忽略晚到回應 | 同檔驗證重掛時無送出及續辦入口、延遲 confirmed 和 unknown、其他版本不顯示確認 |
| 來源、版本與身分隔離 | AnalyticsWorkbench.tsx 的 Results 在查詢或下鑽拒絕時撤銷，停用下鑽時按指標移除。來源包含選取條件、快照、版本、規則、數值與證據。Proposal 送出前檢查 expected_version | 同檔驗證換版、無 port、GET 403、查回 403、換 fetcher。ux5-improvement-handoff-ui.test.mjs 保留 can_drill 撤權與目標換版斷言，增加表單移除檢查 |
| 明示續辦 | 沿用 AnalyticsImprovementHttpPort.ts 的 submit。伺服器 ImprovementHandoff.submit 仍依 principal 重查來源、比對 fingerprint 再 lookup，查無才 execute。記憶體內容不授權 | 同檔核對原鍵與所有欄位，既有 ux5-improvement-http-port.test.mjs 覆蓋 transport 錯誤與回執 |

## 界限

只涵蓋同一授權工作階段的元件重掛，重新載入整頁會失去記憶體。未寫入持久瀏覽器儲存。中央登錄、可信目標版本、M10／M13 真實承接、母卡完整驗收仍保留。外部專案未修改。Antigravity 獨審、同候選 hosted CI、瀏覽器畫面證據及合併由後續流程記錄。

## 本機完整結果

以上述 fb0b211d 程式與測試執行，僅提高重跑程序的 heap 上限，沒有改產品設定。

| 命令 | 退出碼 | 實際結果 |
| --- | --- | --- |
| `node --test --test-concurrency=2 tests/modules/analytics/*.test.mjs` | 1 | 1137 通過、1 失敗、0 跳過。ux5-cost-conservation.test.mjs 在預設約 2 GiB heap 耗盡後 SIGABRT，該檔未跑完 |
| `NODE_OPTIONS=--max-old-space-size=5120 node --test --test-concurrency=4 tests/modules/analytics/*.test.mjs` | 0 | 1200 通過、0 失敗、0 跳過、0 取消，含新檔 9 項與完整成本案例 |
| `npm --prefix apps/admin run build` | 0 | tsc -b 與 Vite 8.3.8 成功，主 JS 1042.63 kB，超過 500 kB 提示門檻 |
