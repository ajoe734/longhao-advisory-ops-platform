# UX5-KPI-DEV-11 · S21.4 未套用查詢草稿

接回 UX5-KPI 的 CRM 漏斗與財務收入入口。原卡、原候選及外部驗收維持原範圍。

- 同步基線 `1d1b502e7cd1652322dca321f47746d250980bb8`。執行 `git merge-base --is-ancestor 7007f38838163f1a0b86a7ccd3ada8d0d2bfe14c origin/dev` 退出 0。核讀 DEV-10 的來源焦點、捲動還原與取消規則。`git diff 2d38dddd291c12b2082fd613f8369fd5515fcca6 7007f388 -- apps/admin/src/features/analytics tests/modules/analytics` 無差異。診斷副本僅比對 loader 與 12/09 反例。
- 重現版 `dac86e5ac57f8b56302d5cf5ea7af53e3640f985` 保留基線產品碼。修正版 `cde88ec52074117df6e97388d930a59396824801` 是以下實跑的程式與測試 head。其後只補本文，交審完整 SHA 由 PR head 與 handoff 記錄。
- 正式入口為 screens/operations.tsx 的 FunnelScreen、SalesFunnel 和 screens/finance.tsx 的收入頁。App 以 identity 與 location 重掛畫面，身分切換時更換 authorizedFetch 和 Drafts.Provider 的 Map。AnalyticsViewContext.ts 的 useEntry 沿用入口路徑與 shell/drafts.ts 的 useDraft。僅在記憶體保留欄位，不存回應、授權或驗證結果。

| 觸發情境 | 正式程式與測試依據 | 重現版 → 修正版 |
| --- | --- | --- |
| 已比較後改成 12/09 再返回 | AnalyticsWorkbench.tsx 的 fields 與 ux5-navigation-context.test.mjs | 原本回填 12/08 → 保留 12/09，隱藏舊比較 |
| /crm/funnel、/finance/revenue 切合成模式並修改兩期 | edit、Results 與 ux5-query-draft.test.mjs 雙向返回 | 原本新增 metrics GET → 返回零查詢，對側仍為模組資料。明確套用後逐筆核對兩期 GET 模式及日期，重新進入可還原已套用結果 |
| 分析或基準缺一日、起迄反向 | validRange、submit 與四組反例 | 原本返回重查 → 保留空值或逆序，重送顯示期間錯誤，無查詢 |
| 清除基準、保留後再捨棄 | edit 同步更新兩個空字串，useDraft 卸載提示 | 原本返回重查 → 保留單期草稿，提示選取消即捨棄，返回先前套用的雙期 |
| 取消離開與身分隔離 | useDraft 的 beforeunload、App 身分選單 | 原本未阻止卸載 → 可取消卸載並保留欄位。A、B 各編輯後切換，B 與返回的 A 都只有初始值 |
| 來源、捲動與權限 | restoreDrill、useSourceReturn 與既有 navigation-context、navigation-scroll | 保留來源焦點、新快照、403、受限資料、身分切換中止與模擬捲動測試 |

## 驗證

工作樹根目錄，Node v22.23.5、Python 3.12.3。瀏覽器邊界用 jsdom，載入正式 App，模擬身分、API、確認提示與座標。草稿、導航及捲動套件逐案斷言零非 GET 請求。

| 版本 | 命令 | 通過 / 失敗 / 略過 | 退出碼 |
| --- | --- | --- | --- |
| 重現版 | `node --test tests/modules/analytics/ux5-{navigation-context,query-draft}.test.mjs` | 8 / 9 / 0 | 1 |
| 修正版 | 同上 | 17 / 0 / 0 | 0 |
| 修正版 | `node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs` | 180 / 0 / 0，含草稿 8、導航 9、捲動 9 | 0 |
| 修正版 | `PYTHONPATH=apps/api/src:. python3 -B -m pytest -q -p no:cacheprovider tests/modules/analytics` | 75 / 0 / 0 | 0 |
| 修正版 | `npm run build --prefix apps/admin` | tsc、Vite 通過 | 0 |
| 修正版 | `git diff --check origin/dev...HEAD` | 通過 | 0 |

Starlette TestClient 有一則棄用提醒，Vite 主 JS 1,008.71 kB 超過 500 kB 警示門檻。未改視覺設計、API、事件、授權、DB 或 migration，無新增正式設定。

待 Antigravity 同候選獨審、CI、合併與 UX5-KPI 原卡全部驗收。VM 未啟動服務、瀏覽器或外部整合。Windows 實機仍需核對兩入口日期輸入、原生離開對話框、歷史返回、長頁捲動與焦點。jsdom 僅驗證可取消事件及模擬座標。
