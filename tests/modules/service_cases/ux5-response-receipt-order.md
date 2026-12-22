# UX5-SERVICE-DEV-11 原回執查閱次序

接回 UX5-SERVICE W03，S14.2 同案工作頁的「回覆草稿、覆核與回執」。本卡只交付原回執讀取。基準 origin/dev `ff3b132b9d6fb83592fd5278dd82937ce17d72d3` 已含 DEV-10 合併 `31a95834be9a5292f06addfdc91258c7db8b7ce0`。修前測試提交 `0eaffcf2d7977ccd4a3ac416f28648e3aa93df18`，修後程式與測試提交 `0a6fdd35e7079abeb9fff67a831e5114b2a23b79`。交審候選為後接本證據的提交，完整 SHA 以 UX5-SERVICE-DEV-11 handoff 及 PR head 核對。

## 觸發與修正

- 正式路徑由 ServiceWorkspaceCaseScreen 進入 apps/admin/src/features/service/ServiceFulfillmentWorkbench.tsx。原 ResponseFlow 每列按鈕各自 await 後直接寫 receipt 或清空並寫 receiptError。修前兩例均先確認 B 已送達，A 後到成功或 403 均使「應保留 B 回執」失敗。
- 每列共用 lookupReceipt。點擊即以待決狀態取代前筆結果或錯誤，顯示回覆 ID。只有最新序號可寫入成功或失敗，同一 ID 重查也分開。失敗後可用原按鈕再查。沿用 CaseWorkbench 的 fetcher 登入識別與 caseId key，卸載時使舊序號失效。
- tests/modules/service_cases/ux5-response-receipt-order.test.mjs 用 Vite、React、JSDOM 實掛正式工作頁，僅替換 fetch。合成兩筆 delivered 回覆，核對按鈕、GET 路徑與畫面。測到兩種反序、待決清空與 403 重試、同筆重查、切案再返回、換登入、卸載再掛，以及拒絕不同回覆、案件或租戶各一例。
- 沿用 service_cases/api.ts 的 getResponse 與 service_cases/types.ts 的 ServiceResponse，GET /api/v1/service-responses/{id}，以案件 id、tenant_id 及點選的回覆 id 核對。未變更 API、事件、授權、命令恢復或資料模型，無 migration。合成查閱只發 GET，無真實訊息、覆核或發布。

## 實跑紀錄

在倉庫根目錄設定 `D=tests/modules/service_cases`。Node v22.23.5。修前使用上列測試提交，修後使用上列程式提交。

| 版本與命令 | exit | 通過 | 失敗 | 略過 |
|---|---:|---:|---:|---:|
| 修前 `node --test --test-name-pattern='B succeeds before' $D/ux5-response-receipt-order.test.mjs` | 1 | 0 | 2 | 0 |
| 修後 `node --test $D/ux5-response-receipt-order.test.mjs` | 0 | 10 | 0 | 0 |
| 修後 `node --test $D/ux5-workspace-command-recovery.test.mjs` | 0 | 20 | 0 | 0 |
| 修後 `node --test $D/ux5-intake-command-recovery.test.mjs` | 0 | 18 | 0 | 0 |
| 修後 `node --test $D/ux5-closure-evidence.test.mjs` | 0 | 19 | 0 | 0 |
| 修後 `python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider $D/test_ux5_closure_evidence.py` | 0 | 66 | 0 | 0 |
| 修後 `npm --prefix apps/admin run build` | 0 | 建置成功，Vite 提示 chunk 超過 500 kB | 0 | 不適用 |

工作頁與受理回歸保留未知命令原鍵重送。未啟動伺服器、瀏覽器或外部 provider。無新增生產設定。Antigravity 原生資格檢查、同候選獨審、CI、合併及接回待 lifecycle 記錄。年度義務分流、三寬實機、真實送達與完整營運驗收仍由母卡保留。
