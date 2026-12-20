# UX5-PEOPLE-DEV-7 人員切換與未送出草稿

接回 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 的 W01、W02、W03、W05，對應 UC-19-A/B/C、UC-21-A/B 在 S19.1、S19.2、S19.3、S21.1 共用的人員提案與異人核決。正式入口為 `#/admin/access` → `screens/operations.tsx` 的 `AccessScreen` → [PeopleWorkbench.tsx](../../../apps/admin/src/features/people/PeopleWorkbench.tsx)。本卡首輪，沒有前次獨審退修。母卡、原候選、外部驗收與研究待辦流程維持原狀。

## 版本與重現

- 分支 `codex/ux5-people-dev-7`。同步後 base 為 `8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`，工作頁與派工核讀點 `848e0e3baa067b5a76df39090d689dec351228a2` 相同。測試錨點 `7596bede535e8c87cd8b5ec53b755762f5924e80` 只加[專測](ux5-unsent-draft-navigation.test.mjs)，工作頁 blob 仍為 `e8cc5edbba20945b06e9272ab5a83f7fedfb0f06`。原版建置退出 0，專測退出 1，四案皆在實際行為斷言失敗。
- 首次修正建置遇到 TS2352，移除表單事件不必要的型別轉換後，`bb8b63fa450959926526042e686f221aed270ac9` 建置與原四案退出 0。擴充至 `192df40284a0da7637dbaaeeea712d8153108185` 時，13 過、1 敗，見下表案 14。修正 `7e5109d485b09e50c5e893baa3a1c46a8d59c122` 單跑案 14 及案 15–17 皆過。以同一建置加測案 4 的焦點斷言，確認選單重掛會失焦，退出 1。修正後案 4、5 及新增 18、19 皆過。
- 程式與測試 head 為 `60e8a594922a6f0e4cd18899cb4d3a5fc38cd6f2`，工作頁 blob `35474a2a3f04b54f4b65e8456e8e231431952fb8`，專測 blob `4cf8f4ac1821b84d68eff127b73a06ab5dd4a240`。其後只補本檔。最終候選完整 SHA 與重跑結果記於 PR 及同卡 handoff，交 Antigravity 獨審。CI checkout、review、merge 與母卡驗收分開追蹤。

- 交審前再次 fetch，`origin/dev` 前進至 `bf2961901e99f545950107a31eb0cac729142e9d`（#322），只改 M01 註冊清單及其測試，與本卡無重疊。已發布分支維持上述 base。

## 實作與契約

- 依 [共用返回規則](../../../design/component-contracts.md)、[States §2.1](../../../docs/ux-v5/text/States.txt)、[UI-33](../../../docs/10-ui-ux.md) 與 [tokens](../../../design/tokens.json) 沿用原生選單、確認提示、既有表單與狀態文字，無樣式變更。`PeopleContent` 和 `StaffDetail` 在切換人員或異動類型前呼叫同一個 `useStaffDrafts.leave`。取消留在原表單，確認保留可用欄位。「捨棄本表單草稿」只清除該表單。切換類型不卸載核決表單。
- `App` 按登入身分建立 `authorizedFetch` 及 `Drafts`。沿用 [shell/drafts.ts](../../../apps/admin/src/shell/drafts.ts) 的 `useDraft`，一個 People session 一份記憶體草稿。離開整個工作頁使用共用保留／捨棄提示，切換帳號後無法沿用。未送出內容不寫入 URL、Web Storage 或 API。新文件不還原未送出草稿。
- [api.ts](../../../apps/admin/src/features/people/api.ts) 的 `peopleSession`、`validView` 與 `verifyIdentity` 核對授權 GET 的人員、目前操作者、角色與租戶。伺服器 [PeopleService](../../../apps/api/src/modules/people/service.py) 的 `get_staff` 提供 `allowed_changes`、`can_review`、歷史與現行政策。`StaffForm` 只在可操作時掛載，綁人員 ID、版本、政策版本、提案類型或核決原件。`reviewKey` 以原件 ID、版本、種類、提出人、原證據識別及政策識別同一件。`canDecide` 重查狀態、異人與法遵職務。清單消失、撤權、版本或核決對象不符即移除失效草稿。
- `readEdits` 只取變更的原因、日期、職務、課程、期間與標的。證據、資格憑證、關聯 ID、代理人、授權規則及核准／退回決定均不套回。重選範圍仍走 `accessRules`、期限與資源檢查。`propose`、`review` 維持 [PeopleChangeRequest / PeopleChangeDecision](../../../api/openapi.yaml) 和原 `usePeopleCommand` 的 If-Match、冪等鍵及收據核對。原命令保留區與草稿分開，送出後移除該草稿，成功重讀清理該人員舊版。412 只在比較並選擇套回後交回可編輯欄位。
- 只改上述工作頁、專測和本文件。未改共用 screens、shell、subscriptions、API、事件、權限、後端、資料型別或資料庫，無 migration。回退可還原工作頁並重建 admin，不需轉換原命令。

## 逐案結果

以 jsdom 掛載 Vite 建置的正式 App，操作表單、鍵盤焦點、帳號選單和 hash 路由。僅替換 fetch 以及對原生確認提示的回答。案號依專測 TAP 順序。數字依序為 People GET、業務 POST、合成證據建立次數，排除 readiness 與身分清單 GET。每案以 `t.diagnostic` 列出計數並斷言業務寫入和證據次數。

| 案 | 觸發與核對位置 | 原版或中間反例 → 程式與測試 head 實測 | GET / POST / 證據 |
| --- | --- | --- | --- |
| 1 | `PeopleContent` 甲→乙→甲 | 原版理由空白且零提示 → 甲的理由、時間、兩個職務還原，乙空白，證據重填 | 4 / 0 / 0 |
| 2 | 人員選單取消 | 原版仍讀乙共 3 GET → 同一張甲表單、理由與證據原值，未讀乙 | 2 / 0 / 0 |
| 3 | `reviewKey` 雙核決加提案 | 原版第一筆理由空白 → 甲兩筆、乙一筆與提案互不覆蓋，每次切人只提示一次 | 5 / 0 / 0 |
| 4 | `StaffForm` 調職、訓練 | 原版訓練帶入調職理由 → 取消留在原類型，確認後分開還原，鍵盤焦點留在選單 | 4 / 0 / 0 |
| 5–6 | 個別捨棄與快速切換 | 取消保留原核決。捨棄提案不清核決。乙的 GET 忽略 abort 遲到仍不能改甲 | 6、4 / 0 / 0 |
| 7–8 | 資格、代理與操作撤回 | 憑證、證據、代理人、範圍與報告 ID 未沿用，禁代理後選項消失。撤權後同版重新授權也無原稿 | 8、6 / 0 / 0 |
| 9–10 | 版本與原件核對 | 人員或政策換版清除。原件版次、證據改變不套回，本人提出或已退回無核決表單 | 各 6 / 0 / 0 |
| 11–12 | 403、租戶改變 | 拒絕後無名錄或表單，再以原租戶進入時甲乙皆無舊稿 | 各 7 / 0 / 0 |
| 13 | 帳號切換再切回 | 同人員同版也無前次登入的草稿，兩次共用離頁提示均選保留 | 6 / 0 / 0 |
| 14 | 同頁 hash 重掛 | 中間版本新頁先讀、舊頁後保存，返回為空 → 掛載後接回共用草稿，保留與捨棄各過一次 | 6 / 0 / 0 |
| 15 | 主動送出提案後 503 | 重填新證據才送。切人後仍鎖原筆，sessionStorage 原鍵與整份序列化內容完全相同 | 7 / 1 / 0 |
| 16 | 主動退回及成功收據 | 只送指定原件、版本、退回和該筆理由。成功後即使再讀舊快照也無原稿 | 8 / 1 / 0 |
| 17 | 明確拒絕 422 | 切回保留待修理由，證據空白，未重送 | 4 / 1 / 0 |
| 18 | 只填證據、復原預設值 | 只有證據也提示須重填，取消保留，確認後清空。預設課程與已清空欄位無多餘提示 | 5 / 0 / 0 |
| 19 | 核決 412 | 切回仍需比較，明確套回後才恢復原因，未自動核准或重送 | 7 / 1 / 0 |
| 候選獨審與 CI | PR head 和 handoff 同一 SHA | 待 Antigravity 與 GitHub bus 紀錄，未計入本機結果 | 不適用 |

## 可重跑驗證

工作樹根目錄，Node 22.23.5、npm 10.9.9、React 19.3.1、jsdom 26.1.0、TypeScript 7.0.2、Vite 8.3.8。使用 worker 預置的 admin 相依。舊版重現可在上列測試錨點的獨立工作樹依序建置和跑專測。程式與測試 head 的命令均退出 0。

```bash
git diff --check 8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036 HEAD
node --check tests/modules/people/ux5-unsent-draft-navigation.test.mjs
npm --prefix apps/admin run build
node --test tests/modules/people/ux5-unsent-draft-navigation.test.mjs
node --test tests/modules/people/ux5-command-recovery.test.mjs
node --test tests/modules/people/ux5-document-reload-recovery.test.mjs
node --test tests/modules/people/ux5-scoped-access.test.mjs
```

- 專測 19/19，合計 108 次 People GET，4 次使用者明確送出，取消與恢復均零寫入，全部合成證據請求 0 次。既有命令恢復 28/28、整頁重載 26/26、授權範圍 7/7，共 80 過，失敗、取消、略過、待辦各 0。
- admin 建置成功，Vite 提醒壓縮後主 JS 超過 500 kB。未改分包或建置設定。
- 本機使用合成身分與模擬 HTTP，無真實資料或外部寫入。VM 禁止啟動伺服器和瀏覽器測試，未做實機鍵盤、畫面截圖、跨瀏覽器、DB、外部 IdP 或實際撤權驗收。母卡仍保留實機、公司政策核定、外部接線與完整 E2E。
