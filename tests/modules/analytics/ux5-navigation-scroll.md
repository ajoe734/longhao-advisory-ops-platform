# UX5-KPI-DEV-10｜S21.4 來源下鑽返回

接回母卡 UX5-KPI 的 UC-21-H「同口徑經營分析、來源下鑽與改善驗證」。依據為 project/ux-v5-workpackets/UX5-KPI.md 與 docs/ux-v5/text/S21_4.txt。母卡候選、Windows 與完整營運驗收保留。

## 版本與重現

- 分支 `codex2/ux5-kpi-dev-10`，base 為 origin/dev 的 DEV-9 合併 `1b7513e52259a4d1c76aeea39d944f785a1fa576`。
- 對照 Supervisor 診斷副本與正式九案，差異為 native config loader 與兩個模擬捲動案例。沿用既有合成 GET fixture，在新檔獨立跑正式 App 和 history.back()，未改原測試。首次舊版執行在輸出 DOM 物件差異時中止，改用布林焦點斷言重跑。
- `7100f6d09b694e56af077bfa81419e1ae7da8139` 只加八案，產品仍為 base。兩入口各自預期 620、實得 0，主動捲動後焦點被搶回，縮短頁面未捲至新底部。
- `048e56ecb32e0c72b5eec89790a65aef4e7444ea` 修正前述四項。`7eb296c4e3bd37c14da233e6ae752d283fe0561d` 補財務折疊案及避免舊效果清掉新點擊。最後一筆只補本紀錄，完整候選 SHA 由 handoff 與 PR head 核對。

## 驗收對照

| 觸發情境 | 正式依據與修正位置 | 結果及限制 |
| --- | --- | --- |
| /crm/funnel 與 /finance/revenue 下鑽後返回 | screens/operations.tsx、finance.tsx 掛載 AnalyticsWorkbench。SourceRef 在一般同頁導覽時把欄位、紀錄、來源識別、版本、連結和 scrollY 存入原 View | 兩入口 0 → 620，保留兩組日期、來源、方案、規則與兩欄下鑽。無新增排序或視覺控制項 |
| 來源先到，另一欄未到 | AnalyticsWorkbench.tsx 的 Results、layoutSettled 等待已啟用的摘要、下鑽和財務讀取。AnalyticsViewContext.ts 的 useSourceReturn 取代 useReturnFocus 和子元件移焦效果 | 延遲期間零次捲動，完成後一次。單期財務來源先展開 details 再還原 490。縮短時限制到 105 |
| 捲動、移焦及後續操作 | 等待時監聽捲動、鍵盤、指標、觸控和 focusin，取消或卸載即移除。命中才以 preventScroll 移焦 | 等待時捲至 93 或移至身分選單均保留，完成後捲至 80 再改篩選未重播 |
| 來源替換、撤權、A→B→A | App.tsx 依身分重建 authorizedFetch 及畫面。useEntry 沿用 fetcher 與入口隔離。restoreDrill 重新核對可讀來源，只有新畫面匹配的連結可取得 ref | 替代來源、403、切換身分未套回舊位置，舊九案另涵蓋受限摘要、錯誤快照及中止讀取 |
| 同候選獨審與 CI | Antigravity 與 GitHub bus 依 handoff SHA 核對 | 待交接後收錄。未合併、未做 Windows 實機及外部驗收 |

## 重跑

在工作樹根目錄，Node v22.23.5。新測試使用 jsdom、合成身分、模擬 API 與視窗座標。未啟動服務，沒有真實瀏覽器排版、截圖或歷史捲動時序證據。Windows 實機需在兩入口用長頁與縮短頁逐一核對返回可見位置、鍵盤焦點及載入中手動操作。

| 版本 | 命令 | 通過 / 失敗 / 略過 | 退出碼 |
| --- | --- | --- | --- |
| base | `node --test tests/modules/analytics/ux5-navigation-context.test.mjs` | 9 / 0 / 0 | 0 |
| 7100f6d0 | `node --test tests/modules/analytics/ux5-navigation-scroll.test.mjs` | 4 / 4 / 0 | 1 |
| 048e56ec | `node --test tests/modules/analytics/ux5-navigation-{scroll,context}.test.mjs` | 17 / 0 / 0 | 0 |
| 7eb296c4 | `node --test tests/modules/analytics/ux5-navigation-scroll.test.mjs` | 9 / 0 / 0 | 0 |
| 7eb296c4 | `node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs` | 172 / 0 / 0，含兩組導航各九案 | 0 |
| 7eb296c4 | `PYTHONPATH=apps/api/src:. python3 -B -m pytest -q -p no:cacheprovider tests/modules/analytics` | 75 / 0 / 0 | 0 |
| 7eb296c4 | `npm run build --prefix apps/admin` | tsc、Vite 通過 | 0 |
| 7eb296c4 | `git diff --check origin/dev...HEAD` | 通過 | 0 |

Python 有一則 Starlette TestClient 棄用提醒，Vite 主 JS 1,008.56 kB 超過 500 kB 提醒門檻。各檢查分別 wait 取得退出碼，最後 grep 搜尋失敗案無匹配回傳 1。無 API、事件、資料庫或 migration 變更，不需新增正式設定。未改共用 UI、瀏覽器全域歷史設定或外部專案。
