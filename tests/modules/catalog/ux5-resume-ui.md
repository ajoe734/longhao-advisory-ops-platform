# UX5-CATALOG-DEV-14｜型錄工作頁的恢復訂閱操作

- 母卡：[UX5-CATALOG](../../../project/ux-v5-workpackets/UX5-CATALOG.md)。原交付與外部驗收全部保留，本卡未改母卡或其候選。
- 接回位置：母卡 UC-02-C 步驟 4、5 與例外 1、2，以及 S02.1、S02.2 差異表的「恢復訂閱」。畫面在 `#/catalog` 的型錄列與 [CatalogResumePanel](../../../apps/admin/src/features/catalog/CatalogResumePanel.tsx)。
- 契約：[resume-http-contract.md](../../../database/proposals/ux-v5/catalog/resume-http-contract.md)、[resume-command-contract.md](../../../database/proposals/ux-v5/catalog/resume-command-contract.md)、[resume-readiness-contract.md](../../../database/proposals/ux-v5/catalog/resume-readiness-contract.md)
- 測試：[ux5-resume-ui.test.mjs](ux5-resume-ui.test.mjs)
- Owner / Reviewer：`Claude` / `Claude2`。分支 `claude/ux5-catalog-dev-14`。

## 一、開工查證

基準為 `origin/dev@0e4a77bbbf932a572b0f24963d2102c4fdcf366f`，即任務指定的版本。該版後端已有 DEV-13 的兩條恢復路由，`apps/admin/src` 則沒有任何恢復路由的呼叫或恢復訂閱畫面，因此本卡是新增，不是補缺。

交審前 `origin/dev` 前進到 `d1566094`，改動在 audit、compliance 與 opportunity，沒有動到型錄檔案，因此沒有同步。送第二個候選前又前進到 `e4597d3e`，型錄檔案仍無改動，與本分支合併無衝突，同樣沒有同步。

PR203（`a4555f41`）只作差異參考。它改的是來源詳情面板，沒有恢復功能，本卡未取用其內容，也未推送該分支。

## 二、做法

| 位置 | 內容 |
| --- | --- |
| [types.ts](../../../apps/admin/src/features/catalog/types.ts) | 恢復條件、命令、收據與原請求的型別。恢復是獨立命令，沒有加入 `ReviewAction` |
| [api.ts](../../../apps/admin/src/features/catalog/api.ts) | `resumeReadiness` 與 `resume`。回應須和所選紀錄、送出的命令一致才採用。`sentResumes` 依登入身分的 fetcher 保存原請求，離開頁面仍在 |
| [CatalogResumePanel.tsx](../../../apps/admin/src/features/catalog/CatalogResumePanel.tsx) | 條件表、恢復範圍與依據、確認、收據、未完成原因、結果未知 |
| [CatalogWorkbench.tsx](../../../apps/admin/src/features/catalog/CatalogWorkbench.tsx) | 暫停列的入口。沿用既有審查的版本綁定（`reviewBinding`）、選擇序號與同列在途鎖定 |

- 沿用現有樣式類別與共用 `StatePanel`，沒有新增 CSS、色彩或尺寸。
- 畫面不依角色隱藏入口，由伺服器判定權限。`allowed_actions` 不含恢復，不能用來推斷。
- 未改 `catalog/http.py`、`apps/admin/src/screens`、`foundation.test.mjs`。無 API、RBAC、migration 或正式設定變更。

**哪些回應算有結論**：404、409、412、422、428 視為未完成，`idempotency_payload_mismatch` 除外。首次送出的 401、403 也是。重送時的 401、403 仍算結果未知，因為伺服器在查原鍵回執之前就先檢查權限。斷線、5xx、非 JSON 與不符的收據都算結果未知。

## 三、版本與結果

| 提交 | 內容 |
| --- | --- |
| `229c1db9` | 只加測試，重現沒有恢復入口 |
| `d36f0609` | 接上條件、確認與結果未知恢復 |
| `6b99027c`、`f62fcd26` | 補互斥、遲到失敗與離頁案例 |
| `d3710663` | 簡化原請求呈現，產品碼到此為止 |
| `867b24cb` | 第一個候選，只加本文件。同版 CI 失敗，見下節 |
| `c289ddcb` | 修正測試輔助函式的等待競態，只改測試 |
| `821bc308` | 補「連點以原鍵重送只送出一次」，只改測試，**受測版本** |

`d3710663` 的測試檔搭配基準 `0e4a77bb` 的產品碼：0 過、39 敗，exit 1，39 案都停在找不到恢復入口。搭配 `d3710663`：39 過、0 敗、0 跳過，exit 0。

### 第一個候選的 CI 失敗

- **現象**：`867b24cb` 的 [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51420966969/job/158889163534) 為 3269 過、1 敗。失敗案例是 `a lost response before the write…`，錯誤為 `() => !row("model-a")`，停在測試輔助函式 `reload()`。
- **原因**：`reload()` 每 10 毫秒檢查一次，等型錄列消失再出現。清單回得夠快時，載入狀態在兩次檢查之間就結束，測試便等到逾時。這是測試的競態，產品碼沒有改動。
- **修正**：重讀前先扣住清單回應，確認載入狀態出現後才放行，並核對清單只多讀一次。切換身分的輔助函式同樣處理。
- **重現**：讓重讀的清單立即從記憶體回應，各跑 10 次重新載入。`867b24cb` 的輔助函式 10 次全敗，錯誤與 CI 相同，修正版 10 次全過。
- **負載**：4 核心主機、平均負載 8 到 10，同時跑 4 份完整測試，共兩輪 8 份，每份 39 過、0 敗。

### 拆除檢查

基準的失敗只能證明入口不存在，不能證明各項保護有效。因此另在 `d3710663` 的副本逐一拆除保護，每次跑完整 39 案。16 種全部被測試發現，未修改的對照副本為 39 過。

| 拆除的保護 | 失敗案數 |
| --- | ---: |
| 重送沿用原鍵 | 9 |
| 送出前保存原請求 | 22 |
| 原請求在離頁後保留 | 3 |
| 原請求依身分隔離 | 2 |
| 同列在途鎖定 | 1（`821bc308` 為 3） |
| 收據與命令比對 | 4 |
| 條件回應與紀錄比對 | 8 |
| 不明回應視為結果未知 | 9 |
| 重送遇 403 仍為未知 | 1 |
| 遲到的失敗不得蓋掉收據 | 1 |
| 遲到的條件查詢作廢 | 1 |
| 換模型時重建面板 | 1 |
| 條件不齊時不提供表單 | 1 |
| `If-Match` | 19 |
| 服務關聯證據過期時不送出 | 1 |
| 有效期限以台北時間解讀 | 1 |

表中數字取自 `d3710663`。測試改動後，在 `821bc308` 重跑受影響的四項：離頁後保留、依身分隔離、遲到的失敗，失敗案數不變，在途鎖定增為 3 案。原本的測試只涵蓋首次送出的連點，漏了重送。只拆除「處理中」判斷時，現在有 2 案失敗。其餘 12 項沒有重跑。

## 四、驗收對照

下列案例都在 `821bc308` 通過。

| 驗收項 | 案例（測試名稱） | 限制 |
| --- | --- | --- |
| 1 查看條件並依 DEV-13 契約送出 | `a paused model lists its open conditions…`、`resume sends the DEV-13 contract once…`、`a model that was never approved…`、`missing evidence or an undecided service…` | 核對路徑、query、完整 body、`If-Match`、冪等鍵與寫入筆數 |
| 2 可辨識的原因，且不顯示已恢復 | `newer version`、`newer source`、`newer quarantine`、`changed links`、`links down` 各一案，另有 `missing permission is named…`、`a refused command keeps the entered evidence…`、八個 `a check naming…` 與 `link evidence that expires…` | 拒絕由正式服務產生。八個不符的條件回應由測試改寫 |
| 3 結果未知時保留原請求與原鍵 | `a lost response after／before the write…`、六個 `…leaves the result unknown…`、`a permission error on the resend…`、`a resend the server refuses…`、`leaving the page during a command…`、`a pending command stays locked…` | 每次重送都比對原鍵，伺服器恢復紀錄與事件最多各一筆。限同一次登入，見第六節 |
| 4 切換模型或身分後的遲到回應 | `a late check for the previous model…`、`a late receipt for the previous model…`、三個 `…for the previous identity…` | 比對切換後的畫面 HTML 完全不變。模型切換後只更新原模型那一列 |
| 5 全部實跑、建置、候選 SHA | 第五節 | 候選完整 SHA 見 handoff 與 PR head。它只比 `821bc308` 多本文件的更新 |

測試掛載正式建置的 App，請求轉給 DEV-13 的正式 router、controller 與 service。身分、型錄快照、服務關聯與記憶體 repository 是合成的，斷線與 5xx 也由測試製造。

## 五、執行紀錄

在工作樹根目錄執行，Node 22.23.5、npm 10.9.9、Python 3.12.3，受測版本 `821bc308cd0dc577fddce34cfea1c6be3980bafb`。新測試需要 `python3` 已安裝 `requirements-dev.txt`。

| 命令 | 通過／失敗／跳過 | 退出碼 |
| --- | --- | ---: |
| `node --test tests/modules/catalog/ux5-resume-ui.test.mjs` | 39／0／0 | 0 |
| `node --test tests/modules/catalog/*.test.mjs` | 111／0／0（新增 39，既有 72） | 0 |
| `npm run build --prefix apps/admin` | 成功，239 個模組。有主檔超過 500 kB 的提示 | 0 |
| `node --test apps/admin/tests/*.test.mjs` | 142／0／1 | 0 |
| `node --test apps/admin/tests/workbench-return-focus.mjs apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs` | 36／0／0 | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider -ra tests/modules/catalog` | 333／0／0 | 0 |

跳過的一案是既有的 Chrome 瀏覽器測試，它需要 hosted 環境，本機不能執行。

## 六、未驗項與剩餘工作

- **重新整理或切換身分會失去原鍵**：原請求只存在記憶體，屬於當次登入。之後畫面會重新從條件開始。原請求若已生效，型錄版本已前進，舊版 `If-Match` 會被拒絕，不會產生第二筆。
- **重送被拒時，原請求可能仍在處理**：這時畫面顯示「未完成恢復」，但較慢的原請求仍可能隨後生效。重新載入型錄可看到實際狀態，仍不會有第二筆。此情境未測。
- **風險確認沒有入口**：`confirm_resume_risk` 沒有 HTTP 路由，測試直接呼叫服務方法準備這筆確認。補上前，需要此確認的模型無法只靠畫面完成恢復。
- **權限尚未發放**：正式 resolver 未提供 `catalog:service_impact:read`，組裝後的應用目前對兩個入口都回 403，畫面會顯示權限不足。
- **PostgreSQL**：儲存層尚不支援恢復，見 DEV-13 契約第五節。本卡只驗記憶體 repository。
- **畫面證據**：JSDOM 不驗排版。1440×900 截圖、實機鍵盤與讀屏、FOUNDATION 相依、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 都留在母卡。
