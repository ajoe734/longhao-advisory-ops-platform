# UX5-UAT-PREP 驗證紀錄

本卡僅交測試工具。基線 `d0fbb4aeed51b87c3357f54eef3190107aad83c9`，規劃 [PR323](https://github.com/ajoe734/longhao-advisory-ops-platform/tree/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5)，沿用 DEV 至 #338 的 17 個局部探測與既有 S00.1 正反例。[原稿 UC-16-C](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-16_Design.md) 對照 [flow](../../reviews/2026-12-15-ux5/flow-acceptance.json)、[CTA](../../reviews/2026-12-15-ux5/screen-acceptance.json)、[E2E-05](../../reviews/2026-12-15-ux5/e2e-acceptance-plan.md)。執行命令及下載路徑見 [runner](../../../tests/e2e/ux5_uat/README.md)。

## EVID20-01 與 EVID20-04

| 工作項 | 原有缺口及修改 | 本輪證據和未驗範圍 |
|---|---|---|
| W01 | run.py 的 build_worlds 共用 UnknownRefund。兩份 UI 觀測封存後 settle_refund 才以原合成 app 操作正式 handler | 產品、工具、設計、run、tenant、來源雜湊同綁。記憶體模式，未驗 PG 與重啟 |
| W02 | 基線選 N01、E01、E2E-05 無可執行 probe。receipt.py 的 apply_refund_chain 需兩畫面、原件與 settlement。逐筆重驗 89/199/60/7 台帳 | test_runner.py::test_refund_chain 測混輪、重複 outbox、追調錯筆、退回錯版、零樣本、缺檔。原有錯版、錯誤摘要、未登錄及失敗分類保留 |
| W03 | .github/workflows/ci.yml 在原 Node/DOM、pytest、Chrome 工作之外新增矩陣 | 各 job 固定 head、不同 run。缺工具退出 2。上傳白名單合成檔，無原始 headers。審查 CI 實際 checkout 以 commands.log 為準 |
| W04 | S00.1 探測 12 筆及故意要求 13 筆，正反例均須重驗。舊版 test_receipt.sample 的 browser.json 首個 check 注入 skipped=1 仍得 PASS 1，995cbee9245bd342af72731bc17c70fdf5fa923e 同輸入拒絕 skip marker | test_receipt.py::test_reject_invalid_observation_before_credit。實機正反例仍待同版 hosted job |
| W05 | Windows Edge 有頭模式與 Chrome 各驗三寬。S16.2 Tab、Enter 查原，S21.2 篩選、開啟、返回、Shift+Tab 更新、重開與重載 | 尚無本候選實機圖片或逐張目視結果，格式樣本不計實機 |

## 同輪路徑與剩餘 CTA

| 原稿步驟 | 正式入口與驗證 | 範圍限制 |
|---|---|---|
| UC-16-C 1、2，N01 | refund.mjs::refund 使用 /admin/?as=finance-operator#/finance/refunds/:id。核准退款由合成製單、異人覆核、執行角色預置。查原退款、重載均見 v6、待確認、原發票及核准證據。sales 403，跨租戶 404 | 只讀階段每寬零寫入。未證明 UI 核准、真銀行查證或「依原案安全重送」成功，缺未執行證明時不得重送 |
| UC-16-C E01 → UC-21-C | recovery.mjs::recovery 使用 /admin/?as=finance-operator#/operations/jobs。查原事件依 correlation 追同一 refund、付款和版本。返回清單再查，無 provider 呼叫與新恢復事件 | 兩正式入口共用原件，未驗跨頁點擊。送核安全恢復須備齊影響證據，執行須有效核准，驗證結案須留根因及影響窗口，三項均未跑 |
| UC-16-C 3、4 與 E02 | run.py::settle_refund 用 payment-adapter 對 /api/v1/webhooks/refunds 回同一事件兩次，accepted、duplicate。v7 財會讀回原回執，500 TWD 借收入貸退款、保留原契約權益 | 未操作 S16.3 確認處置轉回 S16.1/2、授權提交拒付與回執、缺件退回補證、核對結清返差額。E02 未取得通過 |
| E2E-05 1–5 | 合成原款及既有試算、覆核。確認後只加一分錄、一 outbox、一確認事件，provider 提交合計一次。依原認列、批次、受益人與配置快照追調，重送兩次讀同一 ID，再由財會查原 | 聚焦第 4、5 步。雙契約、預收、稅、拒付抵扣、政策 A/B、完整 E 值與正式供應商留 UAT |
| S16.2 退回製單 | run.py::return_for_correction 使用同付款另一張錯額草案。製單人 403、錯誤 If-Match 412，覆核人以 v1 request_changes，製單人重讀 v2 rejected。原出款、分錄與 outbox 不增 | API 層。原草案終止，未證明 UI 修改重核 |

公開契約、資料表、migration、產品程式及外部系統皆未更動。合成政策維持 TBD，無真實付款或通知。

## 執行紀錄與交接

在指定 worktree 以 Python 3.12、Node 22.23.5，設定 `PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:`。下表 pytest 命令均以 `python3 -m pytest -q` 開頭、`--tb=short` 結尾。U 代表 `tests/e2e/ux5_uat`。所有測試均等待結束，無略過。Starlette TestClient 對 httpx 有棄用提示。

| 程式版本 | 命令 | 實際結果 |
|---|---|---|
| 995cbee9245bd342af72731bc17c70fdf5fa923e | `qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py`，另逐檔 `node --check "$module"` 檢查 U 下 mjs | 28 通過，兩項命令退出 0 |
| 995cbee9245bd342af72731bc17c70fdf5fa923e | `$U` | 1165 通過、1 失敗，退出 1。test_revenue.py::test_empty_or_skipped[skip] 收到通用 skip marker，提前蓋過應保留的收入診斷 |
| 99a2a0c4eff8ba6adc524302a4f6c21adb4d5e7b | `$U/test_runner.py::test_candidate_matrix_missing_runtime $U/test_runner.py::test_refund_chain $U/test_receipt.py $U/test_revenue.py::test_empty_or_skipped` | 領域驗證先行，通用 skip 檢查在回傳前執行。61 通過、退出 0 |
| c5260d78b03c1e0e20f207f061cc7c9a9d6b9b99 | `$U/{test_runner.py,test_receipt.py,test_revenue.py::test_empty_or_skipped,test_ci_integration.py::test_one_candidate_job_without_path_routing}` | 92 通過、退出 0，含全選、單案帶入依賴及缺件負例。另 `python3 scripts/validate_docs.py` 與 `git diff --check` 通過。後續僅加本紀錄 |

離線 TestClient 走正式 handler，瀏覽器步驟與 PNG 是格式樣本。VM 禁止啟動服務及真瀏覽器。修正後完整套件、三組矩陣、Chromium 正反例、Edge 三寬鍵盤、原件目視與 Node/DOM 完整工作留同候選 CI 及獨審。CI 未執行項目均 NOT_RUN。

候選完整 SHA 由本紀錄所在提交與 PR head、Supervisor handoff 綁定。獨審 SHA、各 job checkout SHA、合併 SHA、合併後 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 尚待候選流程記錄。驗收 SHA 必須等於本卡合併版。UX5-UAT 另留整合證據。

## PR #358 首輪 CI 退修

基線仍為 `d0fbb4aeed51b87c3357f54eef3190107aad83c9`。[run 50704322277](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50704322277) 的下列 UX5 工作 checkout 舊候選 `c3c4465644f3303628d9d4994376d32b39f60e3e`。下載方式為 `gh run download 50704322277 -p 'ux5-*chrome-*' -p 'ux5-*msedge-*'`，各包查看 commands.log、capture/receipt.json 與同目錄原件。以下舊版結果不移作新候選驗收。

| 觸發情境及原件 | 定位、處置與實際結果 | 尚待驗證 |
|---|---|---|
| W03、W04，job 156460240885、156460241203 | ux5-uat 的 pytest 1172 通過、2 warnings。S00.1 負例確實得到 completed-count FAIL。Chrome refund 同輪 5 筆局部 PASS，run.py 和 receipt.py 退出 0，收據 SHA256 `2d530d3326ddb5f7f0dd74eb8c5d143014c8d427763839cf4361d6f370c520ea` | 仍有 350 筆 NOT_RUN，未取得產品驗收 |
| W02、W03，job 156460241124，diagnostics Chrome | S15.2 在 revenue.mjs 寫入 height 前逾時，receipt.py::browser_evidence 取值失敗，run.py 退出 2，六項全受阻。修正後對 code 1 的中斷另驗 failure PNG、雜湊與同輪 world，該項只列 BLOCKED。以 receipt.report 重播原件得到 4 局部 PASS、1 FAIL、1 BLOCKED、349 NOT_RUN，預期退出 1 | 離線重播僅診斷分類，不重新簽發收據 |
| S07.1，research.json | 三寬 unverified 皆顯示資格有效、啟用簽署且缺拒絕原因。apps/admin/src/screens/research.tsx SignScreen 依 credentialId 非空設定 qualified。保留 research.mjs 的三項失敗 | UX5-RESEARCH W03 修正後需同版重跑。本卡不改簽署元件 |
| S15.2，revenue.json、revenue-failure-1280.png | 三寬完成 list、calculated、posted，讀取 7 次，denied 未寫完，未達第 8 次 denied_detail。1280 圖可見分析和批次拒讀。未證明 timeout 落在哪個 await | 需 Supervisor 協調 tests/e2e/ux5_uat/revenue.mjs 寫入範圍與 hosted 分步追蹤。保留 8 GET 要求 |
| W05，job 156460241249，refund msedge | install 4294963238，舊版丟棄 stderr，未啟動 Edge。run.py::prepare 改由封存的 apps/admin 直接執行 npm 並保留 stderr。未證明舊錯誤根因 | Windows hosted 重跑安裝、三寬及鍵盤。VM 不啟動服務、瀏覽器或 Compose |

### 退修離線驗證

以下沿用上節環境及 U。未改產品、契約或 migration。測試所用 npm 替身只驗工作目錄、錯誤傳遞，不代表安裝成功。

- `python3 -m pytest -q $U/test_receipt.py -k interrupted --tb=short` 在 c3c44656 重現 height 缺失，1 失敗。於 `0053f0fbeb13a469b944ead7c60979b2785717ac` 1 通過。再加入第一寬中斷、第二寬完成情境，75f9866c 重現 version 缺失，1 失敗。
- `python3 -m pytest -q $U/test_runner.py -k install_from --tb=short` 在 0053f0fb 取得替身退出 9，1 失敗。於 `75f9866c68f35361d4be6698a755e95d63a26923` 保留替身退出 42 及 stderr，1 通過。
- `874b75cceb5b928171ceee317ac9f18e36e36593` 依首個完整觀測比對版本。`python3 -m pytest -q $U/test_receipt.py -k 'interrupted or invalid_observation' --tb=short` 9 通過，退出 0。
- `python3 -m pytest -q $U/{test_receipt.py,test_runner.py,test_revenue.py,test_research.py,test_ci_integration.py::test_one_candidate_job_without_path_routing} qa/test_ux_v5_foundation.py tests/e2e/ux4_uat/test_bound_receipts.py --tb=short` 從 75f9866c 開始，期間提交 874b75cc，302 通過、1 失敗、0 skip、1 warning，退出 1。test_unmapped_cli_roundtrip 的驗證子程序因 HEAD 已移動而拒絕 wrong tool checkout。這輪不能作為固定版全綠證據。
- 固定 874b75cc 重跑 `python3 -m pytest -q $U/test_runner.py::test_unmapped_cli_roundtrip $U/test_receipt.py --tb=short`，52 通過、0 skip，退出 0。後續只補本紀錄。新候選 CI、獨審、merge SHA、合併後 operational_acceptance_sha 與 ux_v5_acceptance_report 均待驗。
