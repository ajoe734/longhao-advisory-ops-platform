# UX5-LEDGER-DEV-12｜收款修正版的財務收證

本卡由 Antigravity2 獨審。開發基準為 `973cfcdad14c338f04eb73b5bb8210e2312fa5e4`，沿用 [#691](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/691) 合併版 `df8def9ecc5064ea043826b59e39dea2831af9ca` 的工具。產品固定為 [#745](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/745) 的合併版本，以下命令用 M 表示。母卡 UX5-LEDGER 保留 [PR 665](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/665)、獨審紀錄與兩項驗收鍵。

## DEV-12 驗收依據

| 驗收項 | 原問題與修正位置 | 驗證與交接 |
| --- | --- | --- |
| 產品版本、同庫 PR | DEV-11 仍固定收款修正前版本，只有手動觸發。工作流、run_ledger.py 的 PRODUCT、test_ledger.mjs 的 fixture 與下方 M 已同步 | 在開發基準執行新 Workflow 測試，版本和分母兩項均失敗。修正後核對版本、觸發範圍、拒絕 fork、唯讀權限、動作 SHA、checkout、命令與原件名稱 |
| PG16 | 舊清單缺收款檔。以 M 的隔離 checkout 重收七檔，見下表 | test_receipt.py --collect 以 pytest 重算每檔數量和指紋。run_ledger.py 的 junit 另從實跑 XML 逐項比對。results.json 的 payment_collection 列出全檔各例結果 |
| S15.1–S15.3 | 依 [設計表](../../project/reviews/2026-12-15-ux5/screen-acceptance.json) 與 M 的 finance.tsx、ledger_bridge.py 和原 TestClient 重演 | ledger.mjs 保留原觀察與行為斷言。失敗時保留首個錯誤及 failed-*.png 和摘要，截圖失敗記 screenshotError。缺漏項不補為通過 |
| 收證與驗收 | 舊 capture 直接執行嚴格驗收，六項缺件使收證也失敗 | seal 以 verifyObservations 驗證完整性，另記驗收未完成。合成完整原件可封存，嚴格 verify 仍退出 1。失敗、略過、錯版、錯誤摘要與竄改操作均被拒 |
| 同輪與獨審 | 證據必須綁同一工具版本、run 和 attempt | 依下方 check-pair 和 pair 交叉核對，實跑結果與日誌摘要記在本卡 PR 及 handoff，避免為寫入該次 run 而改變候選 SHA。獨審後由原流程啟動完整 CI |

## Windows Edge 與設計缺件

Edge 計畫 **61 個觀察點**。results.json 的 rows 列出 ID、身分、查詢、文字範圍、HTTP 摘要、丟失回應、相關副作用與同名 PNG 摘要。failures 保存錯誤，summary 分列觀察與設計狀態。所有觀察均通過時，三頁各 11 個共用及 4 個專屬狀態中，41 項具備對應觀察，**4 項 not_run**。另有 **2 項付款批次操作 not_run**，以 batchGaps 分列。六項缺件均保留，嚴格 verify 不會通過。實跑分母取自同輪原件。

| 缺件 | 確切邊界 |
| --- | --- |
| S15.1 不採用／撤回／終止 | Differences 的退回查明仍在處理中，未見撤回決定入口 |
| S15.2 他人已修改 | CloseWorkspace 未提供關帳版本比較及重套 |
| S15.2 不採用／撤回／終止 | Run 未提供撤回或終止認列批次。契約終止日僅證明認列區間 |
| S15.2 政策待核定 | 缺畫面保存試算，2-policy 只有拒絕證據 |
| S15.3 付款批次版本競爭 | BatchDetail 無比較與重套。應付案件另有 3-compared |
| S15.3 付款批次撤回／終止 | BatchDetail 退回補正仍可重新入批。資產處分、保證金全退只對應各自終態 |

## PG16

run_ledger.py 的 SUITES 對應 tests/modules 下列七檔。沿用 tests/modules/audit/verify_population_schema.py 的 binaries、診斷 cluster 的無 TCP 私有目錄、numbered_migrations、正式 M14 補件及各檔正式 repository。無共用 DSN。Linux 以非 root 使用 /usr/lib/postgresql/16/bin。原件含 postgres.txt、commands.log、junit.xml。results.json 列各檔全名與總數，拒絕非零失敗、錯誤、略過、重複、漏項與異名。指紋由 pytest --collect-only -q 各檔名稱排序後以 LF 連接，UUID 參數正規化為 UUID，原始名稱留在 XML。

| 檔案 | 應收 | 核對 |
| --- | ---: | --- |
| finance/test_ux5_spending_postgres.py | 46 | 跨租戶及跨模組隔離、崩潰後只查原、C/E/F |
| finance_control/test_ux5_postgres_persistence.py | 27 | 重啟重播、查原鍵與交易回滾 |
| finance_control/test_ux5_payment_collection.py | 31 | 正式 HTTP 收款、雙鍵競爭、同鍵重播、遲到實收、重啟 |
| payables/test_payables_migration.py | 4 | 0009 升級、拒絕重裝與錯權限 |
| payables/test_postgres_proposal.py | 43 | 租戶、修訂鏈、雙寫競爭 |
| payables/test_persistent_composition.py | 19 | dual_connection CAS 與同鍵競爭、跨租戶 HTTP 404 |
| payables/test_postgres_recovery.py | 3 | 記憶體負對照、跨程序重建與重播 |

173 是收集分母，含負對照與離線遷移，實跑看 JUnit。未重跑或合計母卡 361 項。

收款檔的 billing 以 memory 與 postgres 分別經正式付款意圖和 webhook handler 測試。unanswered 核對未決再開，partial_capture 核對分次超收，failure_does 核對失敗事件不授權重扣。simultaneous_checkouts 的 False 為異鍵競爭、True 為同鍵重播。late_capture 包含遲到實收與同額錯配。postgres 參數下的 partial_capture、simultaneous_checkouts 與 late_capture_keeps 會呼叫 Collections.restart，立即停止並重啟私有 PG，重接服務。全檔含 11 個記憶體、11 個 PostgreSQL 和 9 個補充案例。

## 本機重驗

工具程式版 `ee8d60db2c490c2207c46e1968ee21667ac22551` 以固定產品的 requirements-dev.txt 與 API 相依套件執行。

在 Node 22.23.5、Python 3.12.3 執行下列檢查。Python 5 過，Node 6 過，無失敗、略過，退出 0。actionlint 1.7.12 和 git diff --check 通過。

```sh
D="$PWD/tools/ux5-ledger-evidence"
python3 -B "$D/test_receipt.py"
node --test "$D/test_ledger.mjs"
actionlint .github/workflows/ux5-ledger-evidence.yml
git diff --check 973cfcdad14c338f04eb73b5bb8210e2312fa5e4
```

以下從同一工具目錄對固定 M 隔離副本操作。Vite 8.3.8 打包 121 模組，--dom 包含上方 Node 六項及一項整體測試，共 7 過，0 敗、0 略過，退出 0。61 個觀察均經 jsdom 和合成 TestClient 重演，含 option、收合文字排除及原件序列核對。jsdom 不驗排版、實際瀏覽器焦點、原生提示語系或截圖，未啟動服務。TestClient 有一則 Starlette 棄用警告。

```sh
M=42933338a2adff7d7d14cc52aeb3ff2252daabf8
P=$(mktemp -d)
git clone --local --no-checkout . "$P"
git -C "$P" checkout --detach "$M"
python3 -B "$D/test_receipt.py" --collect "$P"
ln -s "$(realpath apps/admin/node_modules)" "$P/apps/admin/node_modules"
(
  cd "$P" || exit 1
  export PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
  node "$D/ledger.mjs" bundle
  node "$D/test_ledger.mjs" --dom
)
```

## 同輪離線核對與接回

同庫 PR 以 dev 為目標，只有本工作流與工具目錄的差異會觸發。保留 workflow_dispatch。同輪 PG16、Windows Edge 依序執行，失敗仍上傳。候選取 PR head 完整 SHA，手動執行取 github.sha。禁止混用不同 attempt。

下載同輪 `ledger-pg-<tool_sha>-<run_id>-<attempt>` 與 `ledger-edge-<tool_sha>-<run_id>-<attempt>` 原件至不同目錄，從可信 Actions 日誌分別取得 receipt SHA256。以同一工具 SHA 及 run_id-run_attempt 驗證，勿從待驗檔案自行取得期望摘要。

```sh
python3 -B "$D/run_ledger.py" check-pair "$TOOL_SHA" "$RUN_ID-$ATTEMPT" "$PG_DIR" "$PG_SHA256" "$EDGE_DIR" "$EDGE_SHA256"
python3 -B "$D/run_ledger.py" pair "$TOOL_SHA" "$RUN_ID-$ATTEMPT" "$PG_DIR" "$PG_SHA256" "$EDGE_DIR" "$EDGE_SHA256"
```

check-pair 只在兩份原件均完整且可重驗時退出 0。receipt.json 分列 integrity=complete 與 acceptance=incomplete，Edge 的 not_run 保留上述六項原因。嚴格 pair 須在兩份完整性通過後因六項缺件退出 1。若是摘要、版本或其他驗證失敗，不能以該非零退出碼證明驗收閘門有效。

Antigravity2 第一輪列完所有工具及原件問題，附 run、job、artifact、摘要、分母及缺件。由母卡原負責人接回 operational_acceptance_sha 與 ux_v5_acceptance_report。兩鍵由母卡另行驗收。工具不變更 API、事件、產品、資料庫或驗收狀態。

真實供應商、銀行、金流及會計接收方未驗。核決金額、認列、分攤與獎金政策、付款日程及科目待公司具名核定。

## DEV-11 退修紀錄（歷史）

對照 [M 差異表](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/6cedab03d3c9bda14ef764d2d8a70116c26b909a/tests/modules/finance/ux5-ledger-difference.md) 及 [設計表](../../project/reviews/2026-12-15-ux5/screen-acceptance.json)。共同入口為 M 的 apps/admin/src/screens/finance.tsx。ledger.mjs 的 bundle 以 Vite 掛載原元件與 styles.css，沿用 expenditure.test.mjs 的 props、ledger_bridge.py、合成身分、TestClient、Desk 和假出款端。Edge 用合成同源攔截，不向銀行或外部網站傳輸。證據限元件與實際 HTTP handler，未測登入或整個 shell。

本輪依據為固定 M 的 `apps/admin/src/features/finance/`、`apps/admin/src/features/payables/PayableWorkbench.tsx`、`apps/admin/tests/ledger_bridge.py`、`apps/api/src/modules/{finance,finance_control}/service.py` 及 `tests/modules/ux5_ledger/test_ux5_subflow_behavior.py`。原介面、角色、正式 migration、API 及事件契約均未修改。

| Claude 退修及範圍 | 舊版重現或缺漏 | 本輪工具與可複驗結果 |
| --- | --- | --- |
| 1 · UC-15-A/B/C/F | 直接傳入 behavior，3-returned 409 或僅 GET、3-inquiry 僅 GET、2-returned 無身分且 409、2-restated 僅 GET、2-policy 403 或 422 都誤過。1-conflict 缺重套後版本 | ledger.mjs 的 observationTarget、visibleText、outcome、behavior 及 verifyRows 綁定目標明細或列、操作者、請求路徑與本文、狀態碼和結果。排除選項及未展開內容。退回須同批次 return、200、returned 及零出款。1-conflict 412 後由 1-reapplied 連續保存第 2 版重送、第 3 版查回。七個舊反例均被拒 |
| 2 · UC-15-C | 漏列應付案件版本競爭 | PayableWorkbench 舊版核對 412 STALE_AGGREGATE_VERSION。3-conflict、3-compared 記原版本 1、重查已核對版本 2 和比較後的送核入口。未自動送核 |
| 3 · UC-15-C/E | 只測超預算，漏換帳戶 | run_ledger.py 的 bridge 沿用 M 的 spending_inbox 與 supplier_accounts。核准後換合成帳戶 v2，建批看「核准後帳戶已變更」，再換 v3 放行收到 409 PAYMENT_ACCOUNT_CHANGED，原指令零送出。另測 409 PAYMENT_OVER_BUDGET、零批次及零出款 |
| 4 · UC-15-B | 2-policy 誤把任意錯誤視為通過，states 將拒絕當作已證明試算 | NewRun 送 not-approved 須回 409 recognition_policy_not_approved、零期間。TestClient 已知方法 dry_run=true 為 202 calculated，畫面固定 false，保存試算仍缺 |
| 5 · 三頁表單 | 未送出也符合 input:invalid，缺跨欄操作 | 點送出時以表單 invalid 事件記錄 reason、policy、purpose 的 valueMissing 和 validationMessage，無命令。1-cross 金額不符 409，2-cross 期間倒置 422 validation_failed 且欄位 period_end，3-cross 預算倒置 422 SPENDING_INPUT_INVALID |
| 6 · 原件拒絕 | 舊 Node 四項未攔截七處驗證被移除 | test_ledger.mjs 以完整合成資料及可解碼 1440×900 PNG 先通過 verifyObservations，再逐項破壞並核對錯因。暫存副本每次移除一處再跑 node --test，移除 PNG 摘要、failures、row.status、Windows UA、behavior 呼叫、states 重算時第 3 項失敗，移除設計全過條件時第 2 項失敗。七次均如期退出 1 |
| 7 · UC-15-A | 缺第三人付款 | 1-payer 收中性受限檢核提示、轉介入口與 aml_payer_check，不送外部轉介。另收短收 50 TWD、非覆核員不可決定、回應丟失後同鍵查原，僅增加一版 |
| 7 · UC-15-B/F | 缺製單人不可自核、鎖定與拒收後重送 | 2-self 檢查製單人無 approve_revenue_run、無自核按鈕，2-review 由覆核員讀取。終止 1/16、認列 483 TWD、退回、補認列重編第 2 版。2-export/query/ack 三次查同一匯出、一次送出，2-signed 異人核准並鎖定。獨立 2-rejected/reexport 經 Desk.acknowledge 拒收後原分錄另建匯出 |
| 7 · UC-15-C/E | 缺原指令重送、資產處分及保證金退回 | 3-rail/inquiry/paid 兩次查原，出款一次。3-unexecuted/resent 先確認未執行，附證明後同一指令送出兩次、銀行 bank-2。3-disposed/refunded 展開異動歷史，查外部證明與終態。另測重複憑證 409、原批次、製單人不可放行、同鍵建批恢復、分攤 8000 + 4000 與異人覆核 |

## 前輪紀錄 · PR #691 同步 #692 後的回歸

[舊快檢](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52260643743/job/161613368598) 在工具 `ae5e34e1b9474901f33d685bf9a331d983334b12` 的 G14 撤約後部分退款預覽收到 409。依 [CRM 期間定位](../../tests/modules/crm/ux5-attribution-crm-flows.md)，月底測資可沖回 125 元，低於退款 500 元。正常合併 dev `640649903569935fa3451967f363dddb0c3f2010`（#692），沿用其合成期間修正。同步後 `3510e31e0be52ccbb2e77097cc10d8a7e1d55917` 至前輪 `377ad6cf` 僅更新本文件。產品仍固定 M。

```sh
export PYTHONPATH=apps/api/src:.
python3 -B -m pytest -q tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling
python3 -B -m pytest -q -rs tests/modules/crm
```

Python 3.12.3 單案 1 通過，CRM 全組含該案 235 通過，均 0 失敗、0 略過、退出 0，各有一則 Starlette 棄用警告。上方工具命令重驗 Python 2、Node 22.23.5 共 4 項通過，均 0 失敗、0 略過，Vite 119 模組，三者退出 0。未重跑母卡 361 項。

當時 G14 回歸未解決 F-E01/F-E02。後續重複收款、部分付款後超收與失敗事件的修正已隨 #745 合併。
