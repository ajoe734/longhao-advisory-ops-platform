# UX5-COMPLIANCE-DEV-8｜切換素材時保留未送出文字

接回 UX5-COMPLIANCE 的「廣告與活動素材」清單與詳情。原卡及其候選未變更。Codex2 實作，Antigravity 獨審。完整候選 SHA 由本分支 PR head 與本卡 handoff 的 CANDIDATE_SHA 核對。以下為可重跑的程式與測試版本，最後僅追加本驗證文件。

- base 與起始 origin/dev 均為 `8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036`。已核對先前交付 #142 命令恢復、#157 撤回、#176 制度、#214 收據、#293 收據消費端、#310 HTTP、#315 身分投影。
- 紅測 `f93bd867660de29ff0ab12a6620a5babdfde15c2` 僅加測試。基線建置退出 0，執行下方單檔命令退出 1，1 敗、0 過、0 略過。A 輸入含前置空格及換行的「A 草稿」，B 輸入另一份，返回 A 得到「合成內文」。原本 Selected 換 key 卸載原表單，未送出的 DOM 值不在命令紀錄中。
- `4313dd3e6f89accb4bcee7f00f5c8b51a6990a93` 同命令退出 0，1 過、0 敗、0 略過。開發中首次編譯曾遇 TS18048，已處理空選項。
- `758a1debe1d4d84b11d2faecba6c6acbcbc35883` 共用欄位回填，Node 167 過、0 敗、0 略過。程式與測試 head `d2334a038e908ca3b2753bb6eed7131164f5a18e` 再加新增後切換與使用紀錄案例。

## 實作及安全邊界

| 情境 | 修改與驗證依據 |
|---|---|
| 手動換筆、重新載入、新增完成自動切換 | `apps/admin/src/features/compliance/Materials.tsx` 的 Materials.select、reload、CreateMaterial.saved 先檢查 leaveMaterial。確認才暫存及換筆，取消保留原選取和全部輸入。新增成功後取消僅取消換筆，已建立的素材仍在。 |
| 同名欄位、覆核與撤回共用 decisions 路徑 | Draft 和 MaterialDetail 把授權動作與目標版次交給 ActionForm。依實際 action 分開保存，覆核取最新版，撤回和使用取生效版。新增表單沒有既有 aggregate，送審沒有文字，Policies 的表單不參與。 |
| 還原、撤權及版本變動 | `apps/admin/src/features/compliance/forms.tsx` 的 readDraft 比對預設值，僅保存 reapply.fields 中變動的欄位字串。選項和證據會觸發提醒但不暫存。沿用 App 的身分專屬 fetcher 和既有 slotFor 資源路徑，僅在記憶體保存。ComplianceApi.get 驗證投影，observeVersion 在掛載前比對 principal、tenant、建立者、aggregate 版本、allowed_actions、revision 與摘要。403 清空登入範圍，詳情 404 清除該筆草稿，未知命令仍遵循既有規則。 |
| 已送出、結果未知或衝突 | 送出移除該動作的暫存。已有 attempt 時不經草稿路徑保存或套用。ActionForm.run、useCommands、lookupReceipt 和 Conflict 仍負責原鍵、原 payload、查證及 412 明確比較後重套。applyFields 只設定 DOM 值，不呼叫 prepare、上傳或提交。 |

## 具名案例

新檔 `tests/modules/compliance/ux5-unsent-draft-navigation.test.mjs` 載入 dist 的正式 App、身分選單、路由及表單。jsdom 以合成 HTTP 和可控制的原生確認結果取代外部環境。下表 GET 為法遵讀取，含清單和詳情，排除啟動健康檢查及身分目錄。POST 為命令，附件上傳另計。

| 實跑情境 | GET／POST／上傳 | 觀察 |
|---|---|---|
| 補正 A → B → A → B | 5／0／0 | 同欄位隔離，保留空白及換行 |
| 取消與確認覆核 | 4／0／0 | 取消留在 A，確認只回填理由。手動送出後未知，再切 B、A 合計 6／1／1，未重送 |
| 只改決定或證據 | 5／0／0 | 均提示，還原預設後不提示 |
| 同角色換帳號再切回 | 7／0／0 | 兩次皆為原始標題 |
| aggregate 前進、同版摘要改變、建立者改變（各一例） | 各 4／0／0 | 原來源識別碼未被覆蓋 |
| 撤權再授權 | 6／0／0 | 無表單，恢復權限後理由空白 |
| 403 後重載 | 7／0／0 | 拒絕畫面無欄位，其他素材草稿也清除 |
| 同筆覆核及撤回 | 5／0／0 | 兩份理由獨立，證據皆空 |
| 重新載入取消與確認 | 6／0／0 | 保留空字串，改回原值清除 |
| 新增成功取消自動換筆 | 3／1／1 | 僅手動新增一次，仍在 A |
| 使用紀錄 | 5／0／0 | 保留活動位置，證據空白 |

## 重跑命令

從本工作樹根目錄執行，Node v22.23.5。單檔紅綠測試須先建置對應版本。

```sh
npm --prefix apps/admin run typecheck
npm --prefix apps/admin run build
node --test --test-reporter=spec tests/modules/compliance/ux5-unsent-draft-navigation.test.mjs
PATH="$ORCH_STATUS_ROOT/.venv/bin:$PATH" node --test --test-concurrency=1 --test-reporter=spec tests/modules/compliance/ux5-*.test.mjs
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: "$ORCH_STATUS_ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider --tb=short -rA tests/modules/compliance/ qa/test_ux_v4_compliance.py
git diff --check 8a085dbdf43fb7c0a6933cc6457f5d04aaa1d036
```

## 結果及接回條件

- d2334a03 的 typecheck、build、git diff --check 退出 0。單檔 13 過、0 敗、0 略過。完整 Node 命令退出 0，169 過、0 敗、0 略過、0 取消。單檔已包含在總數中。Vite 提示既有大區塊，Node 提示實驗性 TypeScript 轉換。
- 分檔實跑為 command-recovery 15、policy-applicability 8、principal-projection 6、receipt-consumer 119、unsent-draft-navigation 13、withdrawal-impact 8。包含「提交覆核決定 HTTP 412 requires comparison and explicit reapply before a fresh decision」、「提交覆核決定 checks the original key, payload and version before a separate current GET」及「412 cannot restore a withdrawal across lost action rights, and 403 clears all evidence」。
- API、event、schema、資料庫、migration、權限設定與共用 UI 均無變更。回退可還原兩個前端檔案並重建，沒有持久化草稿或資料遷移。僅涵蓋已選素材及重新載入按鈕，不保證瀏覽器重整、關頁或跨工作區保存。未開發新命令或外部介接。
- Antigravity 須獨審同一候選，必要 CI 和 merge 由 candidate lifecycle 記錄。母卡 FOUNDATION、Windows 畫面、真實服務和正式驗收保留，VM 未啟動伺服器、瀏覽器或容器。無 production 設定異動，既有身分投影與正式環境接線仍依母卡驗收。
- Python 回歸於 758a1deb 啟動，後續僅新增兩個 Node 案例與本文，Python 與產品程式無變動。pytest 退出 0，52 過、0 敗、0 略過，359.58 秒。FastAPI OpenTelemetry 與 Starlette TestClient 各一則棄用警告。使用行程內 TestClient 及合成資料，未驗外部 provider。
