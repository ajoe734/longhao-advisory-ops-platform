# UX5-MATCH-DEV-18｜S03.2 受影響契約與不受影響服務的畫面

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 W04 與 UC-03-C，使用 [DEV-17 的唯讀路由](ux5-contract-impact-http.md)。首輪交審，沒有既有退修。母卡、原候選與外部驗收都沒有變動。

## 版本與開工查證

- 分支 `claude2/ux5-match-dev-18`，基準 `origin/dev@31f3981f`，已含 DEV-17 `c555ab8c`。在該版執行 `git grep -n "contract-impact" origin/dev -- apps/admin` 沒有結果，畫面尚未使用這個入口。交審前 dev 前進到 `46a12878`，重查結果相同，新增的兩筆提交屬合規與研究模組。
- A `8150bb17ce1a5f47d4c019992d69509c83e71499` 只加測試。B `4807f2e1801b88bcb51f2d87dbeeb66b1f1d44b5` 為產品與測試的最終內容。之後只新增本檔。
- 最終候選 SHA 記在 handoff 與 PR，請以 `git rev-parse HEAD`、遠端分支與 PR head 三方核對。

## 做了什麼

[MatchingScreen.tsx](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 在授權的評估畫面掛載 [ContractImpactPanel.tsx](../../../apps/admin/src/features/matching/ContractImpactPanel.tsx)。面板以目前評估和它的前一次評估查詢路由，分列受影響契約、不受影響服務、升級申辦與已結束契約，並顯示兩次評估的版本與時間、契約資料時點、來源版本與有效期限。樣式只用既有 class 與共用 StatePanel。

請審查時留意以下選擇：

- **按下才查。** 契約資料由另一個來源授權，所以先載入評估，再由審查人員查詢。既有測試也固定了開啟畫面時的請求次數。
- **拒絕分兩種。** 401、404 與一般 403 代表整個評估都不該再顯示，沿用匹配統計的 `denyView` 清除全部。只有 `matching_contract_access_denied` 是契約來源單獨拒絕，因此只清除契約區，保留評估。
- **30 秒逾時。** 與 `AnalyticsImprovementHttpPort` 相同。沒有回應的請求會變成未知並可重試。
- **回應自相矛盾時整份視為未知。** 例如契約同時列在兩張清單、件數與列數不符，或標為不受影響但結論不是支持。
- **不是最新評估時不顯示清單。** 此時契約是目前的，評估卻已是舊的。最新評估落後來源時則顯示清單並提示需重新評估。

## 驗收對照

專測是 [ux5-contract-impact-panel.test.mjs](ux5-contract-impact-panel.test.mjs)。它用 Vite 在記憶體建置正式 `main.tsx`，在 JSDOM 從 UI-08 的查詢表單操作，只模擬 HTTP。資料都是合成的。

| 驗收項 | 案例序號與結果 |
|---|---|
| 開工核實畫面未使用 DEV-17 入口 | 見上節版本與命令 |
| 新增案例在基準版失敗、修正版通過 | 見下節實跑結果 |
| 分列受影響與不受影響，顯示評估版本與資料時點 | 1、44。並核對契約只出現在自己的清單，面板只有重新查詢一個按鈕，全程只有 GET |
| 來源不完整或讀取失敗時為未知並可重試，不顯示為無影響 | 3–6 為四種未知原因，7–23 為不合契約的 200，24–28 為 503、422、壞 JSON、斷線與逾時，42 為資料在畫面上過期。2 確認只有完整的空來源才顯示 0 件 |
| 401、403、404 時清除契約，舊回應不覆蓋新畫面 | 29–34 為拒絕，35–37 為切換客戶後遲到的 200、403、503，38 為切換身分，39 為查詢期間失去審查角色 |
| 歷史評估不把目前影響當成當時依據 | 40 確認歷史畫面不查詢也不顯示契約，遲到的回應同樣不顯示。41 為評估已不是最新，43 為沒有較早的評估 |
| 既有 matching 前端測試與型別檢查 | 見下節 |
| 獨立審查與同版 CI | 待 Antigravity2 與 hosted CI |

## 實跑結果

Node 22.23.5、Python 3.12。

| 版本 | 命令 | 退出碼 | 通過 / 失敗 / 略過 |
|---|---|---|---|
| 基準 `31f3981f` 加入最終測試 | `node --test tests/modules/matching/ux5-contract-impact-panel.test.mjs` | 1 | 0 / 44 / 0 |
| B | 同上 | 0 | 44 / 0 / 0 |
| 基準 | `node --test tests/modules/matching/*.test.mjs` | 0 | 121 / 0 / 0 |
| B | 同上 | 0 | 165 / 0 / 0 |
| B | `npm --prefix apps/admin run typecheck`、`npm --prefix apps/admin run build` | 各 0 | 通過，build 有既有的 chunk 大小警告 |
| B | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q tests/modules/matching/test_ux5_contract_impact_http.py tests/modules/matching/test_ux5_contract_impact.py` | 0 | 176 / 0 / 0 |
| B | 同上旗標，對象 `tests/modules/matching qa/test_ux_v4_matching.py` | 0 | 267 / 0 / 12。略過的是只在 hosted 執行的 PostgreSQL 多連線案例 |
| 加入本檔後 | `scripts/validate_docs.py`、`scripts/check_public_repository.py`、`git diff --check origin/dev...HEAD` | 各 0 | 通過 |

基準的 44 個失敗都來自面板不存在，不能個別證明每項檢查有效。因此另以十個錯誤實作各改一處重跑專測，每個都有案例失敗：歷史評估照樣查詢、切換後不取消請求、忽略不是最新、不核對身分、拒絕只清契約區、所有 403 都當成來源單獨拒絕、移除逾時、不檢查清單、忽略有效期限、不提示評估落後。

另做一次性核對：由 DEV-17 測試的 `create_app` 組裝取得真實回應，把已知、不完整、無法取得與來源拒絕四種內容交給畫面，都得到對應顯示。只把有效期限改到未來，因為後端測試用固定時鐘。這項核對沒有留在測試檔中。

未啟動伺服器或瀏覽器，沒有桌面版面的實機證據。

## 需其他檔案處理的差異

**抽屜仍有一列舊文字。** [ClarificationDrawer.tsx](../../../apps/admin/src/features/matching/ClarificationDrawer.tsx) 第 187 行固定顯示「契約與既有服務影響：尚未取得」。面板查到結果後，兩處說法會不一致。任務要求移除被取代的文字，但該檔不在本卡寫入範圍，且 [ux5-clarification-drawer.test.mjs](ux5-clarification-drawer.test.mjs) 第 164 行固定要求這一列存在，所以沒有修改。需要的變更是刪除該列，並從該測試的名稱清單移除「契約與既有服務影響」。

## 接回位置與剩餘工作

| 母卡項目 | 本卡覆蓋 | 仍缺 |
|---|---|---|
| UC-03-C 步驟 2 | 比較前後兩次評估，原契約與升級申辦分開顯示 | 桌面驗收 |
| UC-03-C 步驟 4、5 | 只有顯示：歷史評估不套用目前契約，已結束契約註明不恢復效力 | 交付後續工作與恢復命令 |
| UC-03-C-E02 | 升級不符與原契約分列 | 退回業務的流程 |
| W04 | 受影響契約、模型與不受影響服務的顯示 | 真實契約來源 |

正式註冊尚未注入 `ContractLinkPort`，所以實際環境目前一律顯示「契約影響未知，暫時無法取得契約資料」。這項由 SUBSCRIPTION 提供。OpenAPI 與前端產生型別也還沒有這條路由，由 API steward 補登，面板的型別先在元件內依 DEV-17 契約定義。步驟 1 與 3、FOUNDATION 相依及母卡最終驗收全部保留。
