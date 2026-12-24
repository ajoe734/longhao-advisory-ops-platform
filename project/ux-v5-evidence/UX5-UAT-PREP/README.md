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

## W02、W03、W05 退修追蹤｜S15.2 切換 sales 後停在第七次 GET

PR #358。舊候選 `ddcf0a12e71c130c2e7139f9b6bcb3e02fb60982` 在 `8a49dffe` 合入 dev `5231007c720ba37ae7da05507a67e74fe66d3ab4`。以下 SHA 依各次 commands.log checkout 記錄。沿用上節 U、PYTHONPATH 與記憶體環境。產品、契約、migration、授權及 receipt.py 驗證規則不變。

| 觸發情境與依據 | 修改及驗證 | 邊界 |
|---|---|---|
| 相鄰 c3c44656、ddcf0a12，runs 50704322277、50707671230 | Chrome 三寬只完成 list、calculated、posted，讀取 7 次，缺 denied_detail。第二輪 job 156470818948 的 receipt SHA256 `318e2093b6e60d6b6915bbc08ef183b65a8d41ce072572b723b6be1d03ba117e`，4 PASS、1 FAIL、1 BLOCKED、349 NOT_RUN | 截圖有兩處拒讀，不能據此推斷等待點 |
| `123da117f9cefa0384fa24bbbb91b9122826c560`，run 50712468791 job 156485846204 | revenue.mjs 的 visit 記錄寬度、階段、操作、結果與毫秒。三寬 denied action、兩次 response、兩次 headers 與 json-0 均完成。json-1 在視窗逾時後才報錯，59467、59550、59494 ms | AnalyticsWorkbench.tsx 的 useAnalytics 遇 403 在讀取本文前拋錯。阻塞點是 Playwright 讀 metrics 本文。未證明瀏覽器內部機制 |
| `c61281ebe5b5720bc7410791eb587793ba7cba14`，[run 50714060340](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50714060340) job 156490971416 | 在切換身分前注入 observeDeniedMetrics，只讀同源 metrics 403 的副本。保留原 response.json()、身分、原件摘要及 DOM 核對。1280/1440/1600 的 json-1 為 0/0/1 ms。各以 Enter 提交已入帳批次 ID，8 GET、0 寫入、0 外連。revenue-world.json 有 24 筆 HTTP、9 筆稽核、unchanged=true。S15.2 PASS | 只涵蓋合成 UI-30 局部讀取。未增請求或放寬八筆要求 |
| 同版 S07.1、整體 CI | diagnostics 收據 `9817c4e9fdfdcb31e37942fade8ee39d928d713304c3623d950d70517ed6e9e2`。run.py 與本機 receipt.py 各退出 1，5 PASS、1 FAIL、0 BLOCKED、349 NOT_RUN。唯一 FAIL 是三寬 unverified-qualification、unverified-enabled、unverified-reason | UX5-RESEARCH W03 仍需修 apps/admin/src/screens/research.tsx 的 SignScreen 資格判定。此卡不改產品或排除診斷 |
| 同版退款、鍵盤與其他 CI | Chrome job 156490971708、Edge job 156490971531 各 5 PASS、350 NOT_RUN，run.py 與 receipt.py 均退出 0。ux5-uat、contracts-and-documentation、database-runtime-and-isolation 成功 | 整體 CI 仍失敗。未合併。後續證據提交的 review、CI、merge SHA、合併後 operational_acceptance_sha 與 ux_v5_acceptance_report 待驗 |

### 離線與 hosted 重驗

- Node 22.23.5、Python 3.12。`python3 -m pytest -q $U/test_runner.py -k denied_stream --tb=short` 用原生 ReadableStream 模擬待讀本文。123da117 無觀測函式時重現 0 次 pull，預期 1，1 敗。修正後直接呼叫正式函式，1 過、35 未選，退出 0。另核對 200、其他路徑、原回應可讀及不重送。瀏覽器等待另由上表實機驗證。
- `node --check $U/revenue.mjs` 退出 0。`python3 -m pytest -q $U/{test_revenue.py,test_runner.py::test_revenue_denied_stream_is_consumed_once,test_receipt.py::test_interrupted_revenue_keeps_other_results} --tb=short` 在 c61281eb 94 過。上節 303 項回歸在 123da117 至 c61281eb 間執行，303 過，未作固定版本證據。固定 c61281eb 重跑上節完整命令含新增案例，304 過、0 skip、1 Starlette 警告，退出 0。
- `gh run download 50714060340 -p 'ux5-diagnostics-chrome-*'` 後將 U 設為該版本 tests/e2e/ux5_uat 絕對路徑，在該 artifact 目錄以 c61281eb 完整 SHA 為 H，執行下列命令。另兩輪同模式換 run 編號可查 commands.log。VM 未啟動服務或瀏覽器。

```bash
python3 "$U/receipt.py" capture --channel chrome --product-sha "$H" --tool-sha "$H" \
  --run-id ci-50714060340-1-chrome-diagnostics --case S00.2 --case S07.1 --case S15.1 \
  --case S15.2 --case S17.3 --case S18.3 \
  --receipt-sha256 9817c4e9fdfdcb31e37942fade8ee39d928d713304c3623d950d70517ed6e9e2
```

## S07.1 消除與六項 hosted 工作全過｜29313a10

退修前候選 `421aa65540c4be08ed55833350c298583f86804d`（run 50718204384，失敗）。`29313a10bd8521e6b748272d90b3eee7e5fd3569` 以一般合併帶入 dev `2c7d5bda`，其中 `4c109891`（#510，UX5-RESEARCH-DEV-16）修正 SignScreen。上文「UX5-RESEARCH W03 仍需修」與「整體 CI 仍失敗」指當時版本，由本節取代。[run 51544359364](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51544359364) 六項工作均成功，各 commands.log 的 checkout 與 expected 同為 29313a10。

| Finding／驗收項 | 原始碼依據 | 舊版 → 本版結果 | job、收據 SHA256 | 未驗項 |
|---|---|---|---|---|
| S07.1，W03 | apps/admin/src/screens/research.tsx 的 SignScreen 改由 querySigningQualification 核定，不再以憑證 ID 非空為合格。421aa655 至 29313a10 的 research.mjs 與 receipt.py 無差異，斷言未放寬 | 三寬 unverified 資格、啟用、原因皆 FAIL → 三寬皆顯示「資格未確認」、簽署停用、原因「目前簽署者資格未確認，暫不能簽署」，各 1 GET、0 寫入、0 外連 | diagnostics 159300735778，`bec0c9fd68ffb7384d7a0f4c00bdcd47a09bea77e964448eb50d43b91bd647e0` | 未探測合格者簽署、發布與簽署未知恢復 |
| S15.2，W02、W03 | revenue.mjs 的 observeDeniedMetrics 與 visit | c61281eb 已過 → 本版三寬各 8 GET，含 denied_detail，0 寫入、0 外連，world 24 筆 HTTP、9 筆稽核、unchanged=true | 同上，6 PASS、0 FAIL、0 BLOCKED、349 NOT_RUN | 僅合成 UI-30 局部讀取 |
| Chrome 同輪退款，W01、W02 | run.py 的 settle_refund、return_for_correction，receipt.py 的 validate_settlement | 5 PASS、350 NOT_RUN。Chrome 159.0.8154.58 三寬 | 159300735534，`afebeddfb40c0d12dea1996d4166aedaa4a77d37f992574b648663d5521f9ca7` | 結算、追調與退回為 API 步驟，未操作 S16.3 |
| Windows Edge，W05 | 同上，win32、headed=true | 5 PASS、350 NOT_RUN。Edge 159.0.4402.55 三寬，S16.2 各 4 GET、S21.2 各 12 GET，均 0 寫入、0 外連。Tab、Enter、Shift+Tab 記於 steps。settlement.json 回調為 accepted、duplicate，兩次皆 journals 2、outbox 3、submit_calls 1，追調 2 筆，退回 403、412、200 | 159300735941，`e61bdc516c083ca61e1b7fd45bb244df92146ea4994ac29b4b6817ee41e78800` | Edge 僅跑退款組，diagnostics 未在 Edge 執行 |
| 正反例與離線回歸，W03、W04 | ci.yml 的 ux5-uat | pytest 1182 過、2 警告。Node/DOM 3418 過、0 失敗、0 略過。S00.1 正例 PASS、退出 0，反例 completed-count FAIL、退出 1 | 159300735868 | 無 |
| 既有回歸 | ci.yml 的 contracts-and-documentation、database-runtime-and-isolation | 兩項成功 | 159300735905、159300736181 | 無 |

三份矩陣收據下載後，以 29313a10 的 receipt.py 與各 job 相同的 case、run-id 及上表 SHA256 在本機重驗，均退出 0。人工目視抽看 Edge 的 refund-lookup 1280、1600 與 work-recovery-return 1440，以及 Chrome 的 research-unverified 1280、revenue-denied 1280，中文字形、鍵盤焦點、停用原因及拒讀文字可見，其餘圖片僅核雜湊與尺寸。VM 未啟動服務或瀏覽器。

```bash
gh run download 51544359364 -R ajoe734/longhao-advisory-ops-platform -p 'ux5-*' -D "$OUT"
```

本節所在提交只改本紀錄。它的 CI、獨審 SHA、merge SHA、合併後 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 待候選流程記錄，不以 29313a10 的結果代填。349／350 列 NOT_RUN 仍屬各領域與 UX5-UAT，本卡不宣告產品通過。
