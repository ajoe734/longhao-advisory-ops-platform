# UX5-PEOPLE-DEV-8 研究待辦未送出草稿

母卡 UX5-PEOPLE 合併後接回 UC-19-C／UC-21-B。此卡只交開發候選，母卡及外部驗收證據保持原狀。

## 版本與重現

- 起點 `8eb6ca212543b766622f2f9ba95eda679b855d2f` 含 DEV-7 `69e218ce144b997665f93e16f69025a1134df43e`。同步 origin/dev 後實測基準為 `94902a37075efab31073bcced7b8c42e54d0339a`。
- Node v22.23.5。原版以 `npm --prefix apps/admin run build` 建置成功（0）。在僅新增測試的 `9bb7889b8c13e7677cce68c69443d953f6d5b4f9` 可重跑 `node --test tests/modules/people/ux5-work-unsent-draft-recovery.test.mjs`。退出 1，唯一案例在第 114 行取得空字串，預期「合成原理由」。修正後同一案例於 `2250a24e` 通過（0）。
- 最終程式與測試版本 `2ec17fdc95a87fdfa36e06bbfc32a7bd96e02929`，後續只加入本證據。完整交審 SHA 由同分支 PR head 與任務 handoff 記錄。
- 測試以 jsdom 執行 dist/index.html 指向的正式 bundle，走 App、AccessScreen、PeopleWorkbench。模擬 fetch 合成身分、名錄、待辦、命令回執及原生確認回答。無真實客戶或外部服務。下表案例依同目錄 `ux5-work-unsent-draft-recovery.test.mjs` 順序，POST 包含人員命令。

## 驗收及修復紀錄

| 情境 | 依據與修正 | 重現與驗證 | 未驗範圍 |
| --- | --- | --- | --- |
| 同頁人員命令成功，研究待辦重掛 | `apps/admin/src/features/people/PeopleWorkbench.tsx` 的 PeopleContent.onRefresh 更新 reloadKey。移至同一 usePeopleDrafts 的 work 分區，WorkRow 即時寫入理由 | 案例 1 原版失敗。修後兩筆換序仍分別恢復、展開，僅人員退回 POST 1，證據及目標空白，只有新候選，sessionStorage 空 | 未測實際排版 |
| 延遲、刷新故障與恢復 | ResearchWork 等 usePeopleQuery 驗證後才掛表單。503 保留記憶體輸入 | 案例 2 等待及故障時無表單，重試成功才恢復，POST 1 | 合成 HTTP |
| 身分、權限、原件、版本 | api.ts 的 peopleSession、validView、verifyIdentity 核對登入與租戶。workDraftKey 含租戶、報告版本 ID、修訂、承辦、政策版與動作集合。拒絕清除，成功重讀剔除失效項 | 案例 3–9 各 POST 1。403、原件消失、撤權、動作改變、換版、政策變更後重給舊資料仍清空。遲到回應不覆寫新身分，切回亦空 | 未實連身分供應端 |
| 412、未知結果 | WorkRow 在 usePeopleCommand 接手後移除未送出理由。既有 CommandStatus 比較後明確套回才沿用仍合格人選，下次重掛只保留理由 | 案例 10–11 各 POST 2（人員及研究各 1）。未選人不送，查詢原筆各 GET 1，沒有重送，另一筆草稿保留。未知結果比對沿革後解鎖 | 無真實後端寫入 |
| 迴避與捨棄 | WorkRow 依 allowed_actions 及 eligible_assignees 驗證，沿用 EvidenceField 與 shell/useDraft | 案例 12 重新輸入證據才可送迴避，無目標欄位，含人員共 POST 2。案例 13 捨棄兩筆僅提示一次，POST 0 | 整頁離開不持久化未送出輸入 |
| DEV-7 及命令回歸 | StaffForm 捨棄依 sameView 及 purpose，比對不再依賴反序列化後的物件參照。改派必填只限可編輯且有候選的單一改派操作 | 本機 `44e9328e` 90/91，捨棄後核決理由重現。修後 `4dca0789` 92/93，未知結果空候選表單必填阻擋既有測試。最終兩項窄測 2/2，整組 93/93 | 待 Antigravity 同 SHA 獨審、hosted CI 及整合 |

## 最終檢查

在上列最終程式版本執行，均退出 0。

- `npm --prefix apps/admin run build` 通過 TypeScript 與 Vite，保留 chunk 大於 500 kB 警告。
- `node --test --test-name-pattern='改派 reload at a newer revision|declining a review switch' tests/modules/people/ux5-{command-recovery,unsent-draft-navigation}.test.mjs` 通過 2 項。
- `node --test tests/modules/people/ux5-*.test.mjs` 通過 93，失敗 0，跳過 0。涵蓋本卡 13 項、DEV-7、命令恢復、整頁重載恢復與範圍授權。

沿用 `apps/api/src/modules/people/service.py` 的 _work_view 回傳權限與候選，沿用 PeopleWorkItem、PeopleWorkAction、If-Match 及原冪等命令通道。未改 API、簽署權限、資料表或部署設定，無 migration。VM 禁止啟動瀏覽器及服務，未跑 PG、實機瀏覽器、外部驗收或發布。
