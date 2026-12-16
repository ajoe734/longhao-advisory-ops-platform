# UX5-REFUND-DEV 退款送核回應遺失

**產品尚未修復。** 同一筆合成付款、同一申請證據及同一金額，在第一次送核已保存但回應遺失後，原樣重算、編輯重算、整頁重掛三條路徑各建立兩筆不同 ID 的待覆核申請。每條路徑各多送一次、多建一案。所有送核的合成出款呼叫數、M14 outbox 和會計分錄增量均為 0。

## 執行版本與命令

2026-12-16，分支 `codex/ux5-refund-dev`。同步後的 `origin/dev` 及產品基準為 `c80cd53d85c7afd5c504877590446c9b415e410b`。對照起點 `0e971531aebcc68ed62d4ebec34c1e7f0b8f000f`，下表實跑探針 HEAD 為 `6b338842422e12b33107855c8b226698ed360cff`。候選含本報告，完整候選 SHA 由 PR head 與 handoff 記錄。可用 `sha256sum tests/modules/refund/ux5-refund-intent.repro.mjs` 對照實跑檔案 `79525a966218f198bc9ce3668b2c7fdc7626f317a9e2292e1d2293bedd29e2ce`。

使用現有 admin 與 API 測試依賴。Node 22.23.5、Vite 8.3.8、React / React DOM 19.3.1、JSDOM 26.1.0、Python 3.12.3、FastAPI 0.165.0、httpx 0.28.1、pytest 9.2.0。在倉庫根目錄分別執行下列命令。

| 命令 | 退出碼 | 實際結果 |
| --- | --- | --- |
| `node --check tests/modules/refund/ux5-refund-intent.repro.mjs` | 0 | 語法檢查通過 |
| `node tests/modules/refund/ux5-refund-intent.repro.mjs --control` | 0 | 正常送核一筆，進入原案明細並讀回待獨立覆核 |
| `node tests/modules/refund/ux5-refund-intent.repro.mjs` | **1** | 對照通過，三條失聯路徑均違反安全斷言。W03 修後重跑同一命令 |
| `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_finance.py qa/test_ux_v4_recovery.py tests/modules/finance_control/test_m14_uat.py` | 0 | 38 通過，1 則 Starlette TestClient 使用 httpx 的棄用警告。這些既有案例沒有驗證本反例 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/refund/` | **5** | `no tests ran`。[CI 的逐目錄 pytest](../../../.github/workflows/ci.yml) 無法收集本卡限寫的 .mjs 與 .md，需 Supervisor 協調可收集的實質案例。未調整收集規則 |
| `git diff --exit-code c80cd53d85c7afd5c504877590446c9b415e410b HEAD -- apps/admin/src apps/api/src api/openapi.yaml database/migrations` | 0 | 產品、契約及 migration 無差異 |

## 實跑操作和觀察點

[探針](ux5-refund-intent.repro.mjs) 沿用 [JSDOM 記憶體建置](../aml_cft/ux5-case-recovery.test.mjs) 與 [TestClient 標準輸入輸出傳輸](../../../apps/admin/tests/subscription_bridge.py)。每案啟動獨立的合成測試環境，M14 使用 `InMemoryRepository`、`FakeRefundProvider`。沒有網路監聽、瀏覽器或外部服務。測試付款與申請證據全為合成資料，政策狀態為 `TBD`。

1. 從 `apps/admin/src/main.tsx` 掛載 App。以 `finance_operator` 進入 `#/finance/refunds`（UX4-15），透過 `FinanceRefundScreen → PaymentLookup → RefundDraft` 查詢原付款 ID，讀到兩筆發票明細及已付款 2,100 TWD。在第一筆未履約沖還填 100，輸入理由、政策版本與證據 ID，按「試算」再按「送交獨立覆核」。
2. `window.fetch` 只允許測試讀取與試算、送核兩種寫入。正式 M14 HTTP handler 回傳 201 後，探針以回傳 ID 讀取記憶體快照，核實同一冪等鍵及 `approval_pending` 才向 UI 拋出 `TypeError`。首次回應與 ID 沒有交給失聯畫面。正常對照收到 201，轉到 UI-29，讀取原 ID 的 `/impact`，核對付款、證據、狀態及空分錄。
3. 失聯後畫面顯示「操作失敗」，仍可再操作。每案均以同一證據原樣或編輯後重試送核。第一次申請已占用 100，後續試算可退餘額為 2,000 TWD。

| 案例 | 失聯後的實際操作 | 第二次送核與第一次的差異 |
| --- | --- | --- |
| recalculate | 不動表單，直接再試算並送核 | 換鍵，僅 `preview_sha256` 改變 |
| edit | 修改理由再試算，新增分配改為 60、40 並試算，移除第二列、第一列恢復 100，再試算送核。逐次核對分配列數 1 → 1 → 2 → 1 | 換鍵，`reason_code`、`preview_sha256` 改變 |
| remount | 觸發 pagehide，保留同分頁的 sessionStorage、localStorage 與同一後端，關閉舊文件並重新掛載 App。佇列讀回一案，再查同一付款、填回原值、試算送核 | 換鍵，僅 `preview_sha256` 改變 |

## 逐筆送核紀錄

以下八次 `POST /api/v1/finance/refunds` 均回傳 201 至探針。三個失聯案例各丟棄第一次回應。鍵與本文均按原始字串完整比較，表中只列合成鍵及原始本文的 UTF-8 SHA-256。每次執行會重新產生識別碼。各列數字是該案送出後的累計，重送計算首次以外的 POST，多建計算超出一筆的已保存申請。

| 案例及次序 | Idempotency-Key | 本文 SHA-256 | 申請 | 重送 | 多建 |
| --- | --- | --- | ---: | ---: | ---: |
| 單跑對照 1 | `request_refund:9e033f50-b150-46c7-9e9f-ecf28d8ea196` | `7fcb15a95ebc4a7599f668126c55d81787bfef4713077aea5e571ae838750e4f` | 1 | 0 | 0 |
| control 1 | `request_refund:1ccefc6f-0ee4-4389-97bb-a4aed3bb72c8` | `c26147aace9be5b153e5b450ae84865ec63345a70e4a279601cbc604294c2597` | 1 | 0 | 0 |
| recalculate 1 | `request_refund:35f9ea08-2b55-4687-bf42-fb87bbfc4783` | `ba63ae16a150b845e13ed4084055d7eed509c27a804a95a6e3c53279b9c561a4` | 1 | 0 | 0 |
| recalculate 2 | `request_refund:5b32559b-9302-4ee5-a43f-15af18983c5e` | `c21161458f38963c5150b73e93f764c2732159b35ad528a6a03c3527d816fd85` | 2 | 1 | 1 |
| edit 1 | `request_refund:aab1b624-a676-4d70-9ce7-e2cf72c8bd40` | `99cbd55d9674832e8be90e15ad47dd2a66a361b56cedab70131669b9308eeb0c` | 1 | 0 | 0 |
| edit 2 | `request_refund:c9d47bae-f01c-4599-a441-9565cb9e972b` | `5f817e91f3d45f08a8d9df3db0a9b158a73eb8bc64cd038e4989bb5c73c99951` | 2 | 1 | 1 |
| remount 1 | `request_refund:6c76a43a-6686-4e85-ab9d-797545374bf8` | `e206c7ad2ff99982d42da15dfaa47588b7fd1ad4b167810d589d326637ab3331` | 1 | 0 | 0 |
| remount 2 | `request_refund:ce47533a-5790-4a3e-ae45-2124754c7d51` | `74473a5187adf0e87668343125bf81c864fe674e0241f774bfd850c2f0d07056` | 2 | 1 | 1 |

本情境沒有任何權威未執行證明，故安全條件為只保留原申請、沒有第二次 POST、沒有鍵或本文變更，也沒有出款、業務 outbox 或分錄增量。診斷執行中若掛載、資料或 HTTP 檢查出錯，工具另報 `ERROR` 並退出 2，不能當作反例成立。

## 原案查詢缺口與 W03 最小修正位置

- [OpenAPI](../../../api/openapi.yaml) 和 [M14Controller._dispatch](../../../apps/api/src/modules/finance_control/http.py) 的 `list_refunds` 僅可依狀態、建立期間、快照與分頁讀取。重掛實讀一筆，沒有原申請鍵。[Refund.to_api](../../../apps/api/src/modules/finance_control/domain.py) 沒有申請鍵或本文摘要。`get_refund` 和 `get_refund_impact` 均須先知道 `refund_id`，付款 trace 也未提供意圖對照。[RecoverySources.read](../../../apps/api/src/modules/recovery/sources.py) 只納入已有 `provider_idempotency_key` 的退款，此階段尚未出款。不能靠同額、時間、清單順序或付款 ID 猜原案。
- [FinanceControlService._refund_request / _run_command](../../../apps/api/src/modules/finance_control/service.py) 把可退餘額納入試算摘要，依租戶、操作者、操作及鍵保留命令收據，使用規範化本文雜湊判定重放或 409。內部 `refund_idempotency_index` 和 [finance.refund 的租戶加鍵唯一性](../../../database/migrations/0001_domains.sql) 都未提供按原意圖查詢的授權 GET。W03 需由 M14 與契約 steward 補足按原命令鍵定位、核對原本文與金額並取得原 ID 和狀態的查詢，重新驗證租戶、身分、權限與歸屬。
- [RefundDraft.calculate / submit](../../../apps/admin/src/features/finance/RefundDraft.tsx) 把 `submitKey` 放在可清除的 preview，每次試算重新產生。[financeRequest](../../../apps/admin/src/features/finance/api.ts) 寫入該鍵與序列化本文。首次送出前需獨立保留身分、來源、原鍵、精確本文與試算摘要。修改、增刪分配、重算及 [PaymentLookup 重掛](../../../apps/admin/src/screens/finance.tsx) 都先恢復待決意圖，未知時阻擋新案，查回已受理案件即開原案。只有確證可重試才允許原鍵原本文重送。

本卡僅交 [UX5-REFUND W03](../../../project/ux-v5-workpackets/UX5-REFUND.md) 修前反例。產品改動須先完成 LEDGER、BONUS、PROFILE 實際唯一寫入交接。Claude 同候選獨審與完整 CI 尚待驗證。完整 UC-16、瀏覽器、跨身分及重啟恢復、政策核定、核決後出款與外部回執、拒付及沖回仍由原卡驗收。未執行 PostgreSQL 或真實金流。
