# UX5-RESEARCH-DEV-6｜UC-06-A 原稿直接採用

接回 UX5-RESEARCH W01、W02 與 E2E-02。依據為 PR #323 之 260042368d5d516d5e514089d90e923645e75b72、BUS-20-04、S06.1/S06.2。工作分支 `codex2/ux5-research-dev-6` 從 `origin/dev@d0fbb4aeed51b87c3357f54eef3190107aad83c9` 開始，含 DEV-5 `94902a37075efab31073bcced7b8c42e54d0339a`（merge-base --is-ancestor 退出 0）。實作與測試版 `98f335486089c77b49c79058d461f708f8bd7783`。下次只提交本驗證文件，候選完整 SHA 由 PR head 和 handoff 記錄。

## 路徑與證據

- `apps/admin/src/features/research/{ResearchWorkbench.tsx,ResearchForms.tsx,api.ts}` 沿用 `/reviews/:id` 的 actor/case key、panel、表單及原命令處理，未改 SignScreen。原稿與上傳並列。選擇編修後可捨棄返回原稿。提案異動清除勾選。未知時暫停其他建版，查原筆。
- `apps/api/src/modules/research/{artifacts.py,http.py,service.py}` 由 StrictModel、ResearchWorkbench._adoption、upload、_create_version 和 _version 核對並記錄原件。標題、標的、建議、風險與受眾由分析師提供，有決策則核對標的。伺服器直接引用原文資產，未以瀏覽器文字建立原稿。附件與來源快照的 ID、摘要、時點、原件版次、決策、本人、確認及時間存入既有 provenance。M07 manifest 引用該證據。無新 migration。
- `tests/modules/research/{test_ux5_adopt_source.py,ux5-adopt-source.test.mjs}` 使用合成身份和 M05/M06 正式收件、驗證及指派。React 操作用 Vite build、jsdom、ResearchApi 與子程序內 TestClient 串到掛載的 FastAPI 路由。僅傳輸、回應遺失和來源狀態擾動由測試控制，沒有監聽埠。簽署測試的決策使用 decision_mock 唯讀 port，People 走實際合成 maker/checker，憑證與簽署供應商是替身。
- [API 與資料接線提案](../../../database/proposals/ux-v5/research/adopt-source-contract.md) 交 API、M05/M07、data steward，未改共享 OpenAPI、schema 或外部系統。

| 情境 | 正式操作與可重跑觀察 |
| --- | --- |
| N01 原稿首版 | test_adoption 先讀有原文且無報告的案件。指派 analyst 不下載不傳檔，201 取得唯一 draft。asset ID、SHA-256、M05 ExternalRef、provenance 與逐項確認一致。兩筆成功稽核指向 report/version，零草稿 outbox、零發布。analyst-reviewer 要求補證後為 changes_requested，重查原鍵仍取原收據，最新狀態未回滾。 |
| E01 缺件、退回與恢復 | DOM 測試移除驗證快照時無直採按鈕，顯示候選來源連結。復原後按「重新核對來源」顯示原文與附件，未勾選不送出。M05 版次變更而案件 ETag 未變時回 409，重讀清空勾選並使用不同 digest。第二次建立後丟棄回應，查原筆請求 URL、body、鍵及 ETag 一致，201 replay=true，重讀只有一版。 |
| 權限、時點及原件 | test_stale_or_missing_material_requires_fresh_confirmation 驗正文注入、缺標的與假勾選 422、缺前置 428、過期 412、竄改原文／附件／快照、取代與時序錯誤 409，無孤立首版。test_receipt_reauthorizes_before_returning_text 驗他人、管理員、覆核人、改派、附件轉私有及撤權。舊回執未洩漏，授權撤銷後讀取及下載也遭拒。 |
| 簽章隔離 | test_adopted_source_still_needs_exact_reviews_and_signing_authority 驗錯標的 422 與衝突 409。雙覆核後草稿 freeze 仍 409。設定正式範圍後原文不變、manifest 改變、舊覆核不沿用。重做專業及法遵覆核、凍結。缺資格 403、有資格未確認 422、本人確認 202，只建立一筆合成簽署請求，零發布。 |
| W02 與原診斷 | 原上傳測試保留固定基底、差異、無變更、退修、重送、簽後歷史、會員隔離。原 M07 UAT 與防重入等診斷保留。合成簽驗與自動發布另由原 QA 測試覆蓋。 |

## 修正歷程

1. 基準 d0fbb4ae 執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/research/test_ux5_adopt_source.py` 的首個 test_adoption，退出 1，原文可讀但 POST 404。95cb6872 同測試退出 0，201。
2. 0e73d6aa 加覆核投影後 _version 殘留舊 summary 名稱，整體 Python 退出 1（57 過、8 失敗、7 錯誤），DOM 也失敗。079f4c2a 修正，Node 52 過。Python 71 過、1 失敗，原因是新測試誤期望建稿發布事件。核對 M07._run_command、create_report_version 與簽驗路徑後改驗兩筆稽核、零 outbox。fa24649f 三例通過。表單 change 型別轉換曾令 tsc 退出 1，f9e8e40d 改用 matches，重驗通過。
3. 74d363c4 簽署反例同時缺資格及意思，實際資格先擋 403，期望 422 導致退出 1。0849ee68 分開兩條件並補正例，`PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/research/test_ux5_adopt_source.py -k signing_authority --tb=short` 退出 0（1 過、3 未選）。

## 實際驗證與待驗

98f335486089c77b49c79058d461f708f8bd7783 執行以下檢查。

- `(cd apps/admin && node_modules/.bin/tsc -b)` 退出 0。
- `node --test apps/admin/tests/research-revision-validation.mjs tests/modules/research/*.test.mjs tests/modules/report_signature/*.test.mjs` 退出 0，53 過、0 失敗、0 跳過。第 41 例以正式元件向 TestClient 取得 200、200、409、200、201、201、200。
- `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/research/test_ux5_adopt_source.py --tb=short` 退出 0，4 過、0 跳過。Starlette TestClient 的 httpx 棄用警告 1 筆。

整體回歸於 `f9e8e40d7490be7d84c20ff832015b47ee3d0fc3` 啟動，`PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/research qa/test_ux_v4_research.py qa/test_ux_v4_member_research.py tests/modules/report_signature --tb=short` 退出 0，72 過、0 跳過，同一棄用警告 1 筆。其後後端無變更（git diff --quiet f9e8e40d 98f33548 -- apps/api/src/modules/research 退出 0）。新增簽署反例與 UI 補件返回後另驗上述 4 項和 53 項，重疊案例不累加。

VM 未啟動產品、預覽、瀏覽器伺服器或 Docker。jsdom 無實機截圖。真實來源授權期限、PG 持久回執與跨程序原子性、供應商契約、實機瀏覽器、完整補件派工與不採用終態仍待整合。未發布真實內容，未送通知。Antigravity 同候選獨審、CI checkout、merge SHA、合併後端到端與兩個原驗收鍵由 lifecycle 和 UX5-RESEARCH 接續，未以本卡代驗。
