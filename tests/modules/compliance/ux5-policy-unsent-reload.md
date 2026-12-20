# UX5-COMPLIANCE-DEV-9 制度重載文字保護

接回 UX5-COMPLIANCE 的 W03／W04、UC-18-C、S18.3。僅涵蓋管理端制度重新載入。母卡、原候選及公司核定狀態均未更動。

- 已 fetch，起點和 origin/dev 同為 `5329e2931eee740b42876590bd46e5bb8f27ad01`。核對所有 refs 的 Policies／forms 歷史及開放 PR，#324 已包含素材切案，#293 已處理未知結果，未見另案實作制度重載。
- 紅燈測試版 `a3229b06f039bb2588d20178e4e0d8a86365515a`，產品碼與起點相同。首個綠燈 `24a07b578d3aef2ad2dc35edd3b50c31afc1b633`。完整程式和測試 head `f7e5a8a314e7303da2764e100b6b26767322d89d`。其後僅加本文，含本文的候選完整 SHA 由 PR head 和同候選 handoff 記錄。
- 正式入口為建置後 App → /compliance → 制度版本 → 展開文件 → 輸入 → 重新載入。新增測試 ux5-policy-unsent-reload.test.mjs 以 JSDOM 操作實際表單，HTTP 用合成資料，confirm 由案例選擇。GET 計數限 /api/v1/compliance/policies，包含初載。另計所有非 GET 的證據上傳及其他寫入。

## 驗收對照

| 觸發 | 正式依據及修正 | 實測觀察 |
|---|---|---|
| 同版重載 | apps/admin/src/features/compliance/Policies.tsx 的 Policies、DocumentLine，沿用 reapply.fields | 修正前同案輸入 `"  修訂\n"`、`"需補件"` 變成 `"原文"`、`""`，GET 2、上傳 0、命令 0。修正後相同計數，保留原輸入、空字串、impact、filing_note。decision 回到 return，document、training、filing、evidence 全空 |
| 取消／只改選項或附件 | 同目錄 forms.tsx 的 leaveEditors 一次檢查所有表單，leaveMaterial 沿用素材呼叫介面 | 取消保留文字、approve 和附件，GET 仍為 1。單改選項或證據也會提示，乾淨表單直接重讀 |
| 查詢與隔離 | forms.tsx 的 ActionForm 和 draftKey 按 fetcher 工作階段、租戶、操作者、服務範圍、文件、操作、總版、文件版、摘要、建立者及狀態分隔。素材沿用 action 和實際 row，移除另推有效版本的分支 | 503 後重試 GET 共 3 次、只提示一次。契約及揭露調換順序、另一服務同名契約首版皆隔離。總版、文件版或摘要改變均不回填 |
| 撤權與身分 | api.ts 的 ComplianceApi.get 核對伺服器投影。Policies 依 canPropose／canDecide 和當前 allowed_actions 掛載。forms.tsx 的 useCommands 依已掛載表單清除失效鍵，observeVersion 清除跨版草稿 | 撤回覆核再授權不復現，保留仍授權提案。403、租戶不符、缺少投影或切換帳號再切回均不恢復。所有新增案例上傳 0、命令 0 |

## 重跑

Node v22.23.5，在各對應 SHA 的獨立工作樹執行。先建置再跑單檔，紅燈單檔退出 1（0 過、1 敗、0 略過），首綠退出 0（1 過、0 敗、0 略過）。

```sh
npm --prefix apps/admin run build
node --test tests/modules/compliance/ux5-policy-unsent-reload.test.mjs
PATH="$ORCH_STATUS_ROOT/.venv/bin:$PATH" node --test --test-concurrency=1 --test-reporter=spec tests/modules/compliance/ux5-*.test.mjs
git diff --check 5329e2931eee740b42876590bd46e5bb8f27ad01
```

完整程式版 build（tsc -b、Vite）、Node 全套及 diff --check 退出 0。Node 182 過、0 敗、0 略過、0 取消。分檔為 policy-unsent-reload 13、unsent-draft-navigation 13、policy-applicability 8、command-recovery 15、receipt-consumer 119、principal-projection 6、withdrawal-impact 8。含未知結果原鍵核對、412 明確重套及失去操作權限的拒絕路徑。Vite 提示既有大型 bundle，另有 Node 實驗性 TypeScript 及 Starlette TestClient 棄用警告。

未改 API、事件、migration、權限配置、視覺樣式或正式環境設定。只在工作階段記憶體保存白名單文字，完整瀏覽器重整、關頁、切換工作區不在本案保存範圍。回退可還原兩個 TSX 後重建，無資料遷移。未另跑 Python 全套、PG、實機瀏覽器或外部服務。VM 未啟動伺服器或容器。Codex 獨審、同候選 CI、merge 依 lifecycle 辦理，Windows 實機及公司正式核准仍由母卡驗收。
