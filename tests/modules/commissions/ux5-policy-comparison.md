# S15.5 政策比較驗證紀錄

接回 UX5-BONUS W01、W02、W03、W05，UC-15-G 步驟 1、2。依 260042368d5d516d5e514089d90e923645e75b72 的 correction-plan G20-09、supervisor-handoff 及 e2e-acceptance。開發基底 8b5056e836665094cd57529adbe88b3df2d575e4 含 dfcfe92c。產品與下列回歸在 9e54c140303fe7b641a3612632f01fe39bf72671，969887bf7c88cd546d60a601de9565a826a7a033 僅修正兩個測試檔。其後僅補本文與 database/proposals/ux-v5/bonus/policy-comparison-contract.md。交審完整 SHA 由同 PR head 與 handoff 記錄。

| 驗收／觸發 | 正式位置與行為 | 反例 → 實測結果 | 命令與限制 |
|---|---|---|---|
| 正常、共同收入與促成 | apps/api/src/modules/commissions/service.py 的 preview_commissions、_compare_policies 共用不可變 facts。apps/admin/src/features/commissions/ 的 PreviewPanel.tsx、types.ts、api.ts 顯示雙版本與分拆 | 舊單側重讀會換業務及收入。test_shared_snapshot_and_replay 兩筆同客戶只讀一次收入、一次 cohort、兩次轉換，版本 1、2，池差 20 TWD。HTTP 兩套衰減模式的業務差 -350、公司留存差 +350 | P、J。合成來源，未驗外部 provider |
| 失敗、漂移 | viewState.ts matchesComparison 與 FetchM12Api.comparePolicies 核對 201、鍵值、列、歸因、摘要與非應付 | test_failure_and_recovery、test_empty_mixed_and_duplicate_basis 覆蓋 403、任側 404、缺列、重列、空集合、混幣、503 後 201。改金額、業務、摘要、缺側、202、可付款回應均無比較表 | P、J。回傳欄位異常由傳輸替身注入 |
| 退回與重算 | PreviewPanel.PolicyHeading 顯示草案及未核定假設。_run_command 依 tenant、actor、operation、key 重播 | test_pending_rate_and_new_policy 缺率標示，另版同摘要，原鍵可讀回舊比較。變更年期後新鍵取得新摘要 | P。政策核決及追溯權限仍歸母卡 |
| 亂序與恢復 | PreviewPanel.submit、edit 隔離世代。CommissionWorkbench.tsx 依 operations.tsx 的 fetcher 所綁 API 重掛 | 舊成功晚於新錯誤、舊錯誤晚於新成功都不覆寫。篩選變動清空，重試一列變兩列。新 API 收不到前次結果 | J 在 jsdom 更換 API 實例，未跑瀏覽器登入切換 |
| 不入帳及退款 | 沿用 calculation.compute_split、M14 已扣退款基礎，未變更正式 run 或付款 | 頂層及兩側 live_payable=false。冪等重播後稽核與收據各增一。http_sample 核對 runs、entries、adjustments、payout_batches、payout_lines、jobs、outbox 增量均零。M12-007、009 追原受領人且重送只調整一次 | P、F、J。無 migration、PG 或真實金流 |
| 同版獨審及 CI | Antigravity、GitHub bus | 待核交審 SHA、CI checkout、merge 與 merge 後驗收 | 保留母卡兩個 required_acceptance、完整 S15.4／S15.5、E2E-05 及原七鏈。未驗 hosted browser、無障礙、重啟與全鏈對帳 |

## 重跑

根目錄設定 `export PYTHONPATH=.:apps/api/src`。P、F 合跑曾因兩個 conftest 模組同名收集失敗，分開執行。Node 22.23.5、Vite 8.3.8、Python 3.12。未開伺服器。

- P `python3 -m pytest -q tests/modules/commissions` 退出 0，36 passed。
- F `python3 -m pytest -q qa/test_ux_v4_finance.py` 退出 0，6 passed，Starlette httpx 棄用提醒。
- J `node --test tests/modules/commissions/ux5-policy-comparison.test.mjs` 在 9e54c140 虛擬入口解析失敗，修正後發現 HTTP 樣本秒數與表單分鐘不同。969887bf 固定同一截止並比對完整 request，退出 0，1 passed。test_ux5_policy_comparison.py 以 FastAPI TestClient 取得真實 JSON，jsdom 使用正式 Workbench 與 fetch client，替換傳輸順序。
- `npm --prefix apps/admin run build` 退出 0，235 modules，chunk 大小警告。
- `node tests/diagnostics/ux5-bonus-policy-basis.mjs --control` 退出 0。相同入口 `--compare` 退出 **1**。正式 #/commissions 的 commission_operator 可見「試算 A」及「執行 A/B 並排試算」。舊 post() 固定點第一顆 submit，從未填政策 B 或送 compare_policy_id。兩次單側請求仍有 missing_side_by_side、missing_product_basis_evidence、single_result_after_failure、attribution_drift、revenue_set_drift，未改原診斷。新功能僅在明確選雙政策動作時提供共同基礎，不能拿兩次單側結果比較。
- 舊版 d0fbb4aeed51b87c3357f54eef3190107aad83c9 的 git archive 用同一套 admin 相依。原 --compare 兩次載入工作台逾時（4）。在封存副本 tests/diagnostics 下執行 `sed 's/Date.now() + 30000/Date.now() + 150000/' ux5-bonus-policy-basis.mjs | node --input-type=module - --compare`，僅延長等待，退出 1，重現上列五項另加 missing_comparison_action、late_response_overwrite。這兩項在 9e54c140 的原診斷已消失。
