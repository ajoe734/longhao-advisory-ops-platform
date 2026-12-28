# UX5-LEDGER-DEV-11｜固定合併版收證與交回

本卡交 Claude 獨審工具。母卡 UX5-LEDGER 保留 [PR 665](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/665) 與原件。C 為 `24c2c462c7b7e91c04c868c043fe0a3196e3680f`，產品 M 為 `6cedab03d3c9bda14ef764d2d8a70116c26b909a`。工具自 dev `04403c090d633c0a865cdd1f23fa7d3928461351` 分出，精確工具 head 見 PR、handoff 及該輪 checkout.json。Git 未列出母卡工作樹，卡片為 acceptance，未列租約，無法核實已移除工作樹的未提交檔案。未動母卡分支及原件。

## 盤點與判定

對照 [M 差異表](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/6cedab03d3c9bda14ef764d2d8a70116c26b909a/tests/modules/finance/ux5-ledger-difference.md) 及 [設計表](../../project/reviews/2026-12-15-ux5/screen-acceptance.json)。共同入口為 M 的 apps/admin/src/screens/finance.tsx。ledger.mjs 的 bundle 以 Vite 掛載原元件與 styles.css，沿用 expenditure.test.mjs 的 props、ledger_bridge.py、合成身分、TestClient、Desk 和假出款端。Edge 用合成同源攔截，不向銀行或外部網站傳輸。證據限元件與實際 HTTP handler，未測登入或整個 shell。

| 範圍 | M 依據與操作證據 | 失敗判準與限制 |
| --- | --- | --- |
| UC-15-A / S15.1 | Differences，三方短收 50、非覆核員不可決定、原單理由與附件、競爭 412、比較與重套、丟失回應後查詢原筆 | 同一決定兩次 POST 的鍵、版本、本文須一致，版本僅加一。查明中保留原案 |
| UC-15-B / S15.2 | PeriodClose.NewRun、Run，未核定版本拒絕、終止日 1/16、預收沖轉 483 TWD、異人核准入帳或退回 | 政策拒絕後期間數為零。未證明未核定政策可保存試算 |
| UC-15-F / S15.2 | 已關帳補認列、重編第 2 版、外部接收未知、查原匯出、合成回執、待覆核 | accounting-exports 僅一次 POST，重讀同一批次，接收後只留一筆 |
| UC-15-C / S15.3 | Expenditure、PayableWorkbench，待補憑證、舊畫面重請已付原件、原批次連結、製單人不能放行、退回、同鍵恢復、銀行查原 | 重複憑證 409，批次建立丟回應仍一筆。未知出款兩次 inquiry，最終仍只送一次且有 bank-77 |
| UC-15-E / S15.3 | 成本缺使用量、重算 8000 + 4000、異人覆核，預算不足阻擋付款 | 409 PAYMENT_OVER_BUDGET，零批次及零出款。資產與保證金由 spending PG 既有共用案例覆蓋 |

Edge 計畫 44 個觀察點，含三頁載入、成功空清單、故障與重查、必填欄位、sales 拒絕。results.json 的 rows 列 ID、身分、查詢、繁中文字、請求狀態、丟回應、關鍵副作用數和同名 PNG 摘要。failures 保留錯誤，summary 分列實際觀察與設計狀態。states 逐一對應 3 × (4 專屬 + 11 共用)，同一狀態可需多張圖。觀察點通過僅指所列行為，顯示內容及適用性仍須人工對照原設計。

**固定 M 仍有五項 not_run，整體驗證會拒絕。** S15.1 差異與 S15.3 批次各缺撤回或終止入口，S15.2 月結與 S15.3 付款各缺他人改版後的比較與重套入口。S15.3 超預算已有 budget、blocked，但 spending_inbox 固定已驗證帳戶，bridge 缺更換供應商帳戶命令。不可把 PG 帳戶變更測試當作畫面證據。設計適用性未裁定前保留缺件。

## PG16

run_ledger.py 的 SUITES 對應 tests/modules 下列六檔。沿用 tests/modules/audit/verify_population_schema.py 的 binaries、診斷 cluster 的無 TCP 私有目錄、numbered_migrations、正式 M14 補件及各檔正式 repository。無共用 DSN。Linux 以非 root 使用 /usr/lib/postgresql/16/bin。原件含 postgres.txt、commands.log、junit.xml。results.json 列各檔全名與總數，拒絕非零失敗、錯誤、略過、重複、漏項與異名。指紋由 pytest --collect-only -q 各檔名稱排序後以 LF 連接，UUID 參數正規化為 UUID，原始名稱留在 XML。

| 檔案 | 應收 | 核對 |
| --- | ---: | --- |
| finance/test_ux5_spending_postgres.py | 46 | 跨租戶及跨模組隔離、崩潰後只查原、C/E/F |
| finance_control/test_ux5_postgres_persistence.py | 27 | 重啟重播、查原鍵與交易回滾 |
| payables/test_payables_migration.py | 4 | 0009 升級、拒絕重裝與錯權限 |
| payables/test_postgres_proposal.py | 43 | 租戶、修訂鏈、雙寫競爭 |
| payables/test_persistent_composition.py | 19 | dual_connection CAS 與同鍵競爭、跨租戶 HTTP 404 |
| payables/test_postgres_recovery.py | 3 | 記憶體負對照、跨程序重建與重播 |

142 是收集分母，含負對照與離線遷移，實跑看 JUnit。未重跑或合計母卡 361 項。

## 離線結果與接回

本分支 d17c4d41 起建立 PG 驗證，第二次收集發現 proposal 的隨機 UUID，b9b7a2e9 正規化後重收六檔命中 142 個 ID。d7b01e2c 起建立 Edge 工具。b9b7a2e9 以現有 TestClient 合成探針核對四個清單的 sales 403、checker 200，以及重複請款及超預算 409。未啟動伺服器。下列離線命令均退出 0，Python 2 項、Node 4 項，Vite 119 個模組。bundle 需既有 admin 相依套件。最後候選以 PR head 與機器交接紀錄為準。

```sh
D=tools/ux5-ledger-evidence
python3 -B "$D/test_receipt.py"
node --test "$D/test_ledger.mjs"
node "$D/ledger.mjs" bundle
```

1. 同候選快檢後獨審，依原生流程完成必要 CI。經審查的 workflow 可供 dispatch 後由母卡安排單次同庫手動執行。兩個矩陣工作依序執行，失敗仍上傳。禁止拼接重跑的 attempt。
2. 下載同輪 ledger-pg 與 ledger-edge 原件至不同目錄，從可信 Actions 日誌分別取得 receipt SHA256。以同一工具 SHA 及 run_id-run_attempt 驗證，勿從待驗檔案自行取得期望摘要。

```sh
python3 -B "$D/run_ledger.py" pair "$TOOL_SHA" "$RUN_ID-$ATTEMPT" "$PG_DIR" "$PG_SHA256" "$EDGE_DIR" "$EDGE_SHA256"
```

3. 未參與者第一輪列完所有工具及原件問題，附 run、job、artifact、摘要、分母及缺件。由母卡原負責人接回 operational_acceptance_sha 與 ux_v5_acceptance_report。尚無 hosted 原件，兩鍵均未登錄。工具不變更 API、事件、產品、資料庫或驗收狀態。
4. 真實供應商、銀行、金流及會計接收方未驗。核決金額、認列、分攤與獎金政策、付款日程及科目待公司具名核定。

## PR #691 同步 #692 後的回歸

[舊快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52260643743/job/161613368598) 在工具 `ae5e34e1b9474901f33d685bf9a331d983334b12` 的 G14 撤約後部分退款預覽收到 409。依 [CRM 期間定位](../../tests/modules/crm/ux5-attribution-crm-flows.md)，月底測資可沖回 125 元，低於退款 500 元。正常合併 dev `640649903569935fa3451967f363dddb0c3f2010`（#692），沿用其合成期間修正。同步後 `3510e31e0be52ccbb2e77097cc10d8a7e1d55917` 至交審 head 僅更新本文件。產品仍固定 M。

```sh
export PYTHONPATH=apps/api/src:.
python3 -B -m pytest -q tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling
python3 -B -m pytest -q -rs tests/modules/crm
```

Python 3.12.3 單案 1 通過，CRM 全組含該案 235 通過，均 0 失敗、0 略過、退出 0，各有一則 Starlette 棄用警告。上方工具命令重驗 Python 2、Node 22.23.5 共 4 項通過，均 0 失敗、0 略過，Vite 119 模組，三者退出 0。未重跑母卡 361 項。

本輪查詢預設分支的 ux5-ledger-evidence.yml 回傳 HTTP 404。待工具獨審及原生工作流可用後再收同輪 PG16 與 Windows 原件。母卡 F-E01/F-E02 的重複收款、部分付款後超收與失敗後重試仍待裁決。G14 回歸不解除上述問題或五項畫面缺件。
