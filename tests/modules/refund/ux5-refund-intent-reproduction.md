# UX5-REFUND-DEV 退款送核回應遺失

**產品尚未修復。** 同一筆合成付款、同一申請證據及同一金額，在第一次送核已保存但回應遺失後，原樣重算、編輯重算、整頁重掛三條路徑各建立兩筆不同 ID 的待覆核申請。每條路徑各多送一次、多建一案。所有送核的合成出款呼叫數、M14 outbox 和會計分錄增量均為 0。

## 執行版本與命令

2026-12-16，分支 `codex/ux5-refund-dev`。執行 `git fetch origin` 及 `git merge --no-edit origin/dev`，結果為 `Already up to date.`。產品基準與 PR base 為 `c80cd53d85c7afd5c504877590446c9b415e410b`。

- 前候選 `0fcc322fb1174afc45706908cf55e4fafb95380a` 的 [PR #186 舊失敗 job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49799714338/job/153428379056) 在逐目錄 pytest 步驟記錄 `tests/modules/refund/ → no tests ran`。本機以表中第一條命令重現退出 5。Supervisor 擴充範圍後只增加 [HTTP 測試](test_refund_intent.py) 並更新本報告，保留原 [Node 探針](ux5-refund-intent.repro.mjs) 與 [CI 收集規則](../../../.github/workflows/ci.yml)。
- 檢查點 `73c202418ce5cf5b2a095de9616c9f50eb091d15` 指定 `PYTHONPATH=.:apps/api/src` 時 1 通過。直接執行第一條命令退出 2，VM 的 editable 安裝指向另一工作樹，缺少 `longhao_platform.synthetic_identities`。測試改從目前工作樹的 `apps/api/src` 匯入，並加驗平台 outbox。
- 本輪測試程式 HEAD 為 `6444cc678ec9364cd05ce239c7c440a8b9fd2b25`。含報告的候選以 [PR #186](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/186) 與交接記錄的完整 SHA 為準。於候選執行 `git diff --exit-code 6444cc678ec9364cd05ce239c7c440a8b9fd2b25 HEAD -- tests/modules/refund/*.py tests/modules/refund/*.mjs` 可核對兩檔與實跑版本一致。

沿用 admin 與 API 測試依賴。Node 22.23.5、Vite 8.3.8、React / React DOM 19.3.1、JSDOM 26.1.0、Python 3.12.3、FastAPI 0.165.0、httpx 0.28.1、pytest 9.2.0。在工作樹根目錄分別執行下列命令。兩組 pytest 各有 1 則 Starlette TestClient 使用 httpx 的棄用警告，沒有跳過案例。

| 命令 | 退出碼 | 實際結果 |
| --- | --- | --- |
| `python3 -m pytest -q -p no:cacheprovider tests/modules/refund/` | 0 | 1 通過，首次申請、原鍵重播與改文衝突見下表 |
| `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_finance.py qa/test_ux_v4_recovery.py tests/modules/finance_control/test_m14_uat.py` | 0 | 38 通過，涵蓋既有財會、恢復與 M14 回歸 |
| `node --check tests/modules/refund/ux5-refund-intent.repro.mjs` | 0 | 語法檢查通過 |
| `node tests/modules/refund/ux5-refund-intent.repro.mjs --control` | 0 | 正常送核一筆，進入原案明細並讀回待獨立覆核 |
| `node tests/modules/refund/ux5-refund-intent.repro.mjs` | **1** | 對照通過，三條失聯路徑均違反安全斷言。W03 修後重跑同一命令 |
| `git diff --exit-code c80cd53d85c7afd5c504877590446c9b415e410b HEAD -- apps/admin/src apps/api/src api/openapi.yaml database/migrations .github/workflows` | 0 | 產品、契約、migration 及 CI 無差異 |

## 原鍵 HTTP 對照

`test_request_refund_replays_original_and_rejects_changed_body` 以正式 [create_app](../../../apps/api/src/longhao_platform/http.py)、記憶體 TestClient、[Seeder 與 onboard_customer](../../../apps/api/src/longhao_platform/synthetic_seed.py) 建立合成已付款契約。沿用 [refund_body](../../../qa/test_ux_v4_finance.py) 產生 100 TWD 未履約分配，透過 `finance-operator` 身分送出試算，將回傳的 `preview_sha256` 加入本文。三次 POST 使用同一 `request_refund` 鍵。第二次使用首次序列化的原始位元組，第三次只改 `reason_code`。

| POST /api/v1/finance/refunds | HTTP 與回執 | 已保存案件 | 出款呼叫 | M14／平台 outbox 增量 | 分錄增量 |
| --- | --- | --- | ---: | --- | ---: |
| 首次 | 201，`Idempotency-Replayed: false` | 1，原付款與鍵相符，`approval_pending` | 0 | 0／0 | 0 |
| 原鍵原文 | 201，`Idempotency-Replayed: true` | 1，同 ID、完整回應及案件快照相同 | 0 | 0／0 | 0 |
| 原鍵改理由 | 409，`idempotency_conflict` | 1，原案件快照未變 | 0 | 0／0 | 0 |

以試算前的 [M14 快照](../../../apps/api/src/modules/finance_control/repository.py) 和 [平台 outbox](../../../apps/api/src/longhao_platform/store.py) 為基準，逐次比較完整 outbox 與分錄，檢查 [FakeRefundProvider.submit_calls](../../../apps/api/src/modules/finance_control/ports.py) 維持空白。這組對照驗證後端對**已知原鍵**的處理。畫面在回應遺失後能否保留該鍵，由下列探針另驗。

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
| 單跑對照 1 | `request_refund:19a4f9c3-b77b-477d-afa2-61b034a4bd6a` | `6c085e09b71fcdbeebd2d55a7646daa5634c42bc6ef5873faf218ab71a10f461` | 1 | 0 | 0 |
| control 1 | `request_refund:4a3449fd-a237-4049-bda5-f7d59a151945` | `59b3069115540a99d7ad0df710db60179373d084dbe150b0a2a4799a0df178f4` | 1 | 0 | 0 |
| recalculate 1 | `request_refund:5e3af34c-3eac-4d13-ae4f-3cd5e284d656` | `6c524d9587c3aba1647fb6f21c0014303b5493de1dfea410275d29c2a75cbc1c` | 1 | 0 | 0 |
| recalculate 2 | `request_refund:e90bae8a-1f55-4c89-baba-a88a85ca651b` | `c9d15bfc1525c3ce70ad04ad109eb98aec615d9e3f1c9486d845255e0ac3275c` | 2 | 1 | 1 |
| edit 1 | `request_refund:7caa4351-34a3-49f2-99bf-6a1f384a3955` | `fd7d0a733f1ef13cf6722a4a2e5cff1beaf1b01b411e9e5bb87c55896648386b` | 1 | 0 | 0 |
| edit 2 | `request_refund:203e3ee8-2f3e-4b51-8a2e-ee90c4d3a50e` | `6daebc2a679f1f4cb165dff2d38aa59b93f7830271352859528280929be4916c` | 2 | 1 | 1 |
| remount 1 | `request_refund:a59d0590-8dcf-4e57-b61d-6bc42aa9ac12` | `e07e0ae536710fb83cb5c2f420f0310323bfc0f240870468c271870e970da634` | 1 | 0 | 0 |
| remount 2 | `request_refund:535cb881-d54b-47a1-93d4-ab2a6087b4d7` | `4ee1d2347de942b174fda4fbdf265883a022ec41fa6003b903c26169c1d6cb5f` | 2 | 1 | 1 |

本情境沒有任何權威未執行證明，故安全條件為只保留原申請、沒有第二次 POST、沒有鍵或本文變更，也沒有出款、業務 outbox 或分錄增量。診斷執行中若掛載、資料或 HTTP 檢查出錯，工具另報 `ERROR` 並退出 2，不能當作反例成立。

## 原案查詢缺口與 W03 最小修正位置

- [OpenAPI](../../../api/openapi.yaml) 和 [M14Controller._dispatch](../../../apps/api/src/modules/finance_control/http.py) 的 `list_refunds` 僅可依狀態、建立期間、快照與分頁讀取。重掛實讀一筆，沒有原申請鍵。[Refund.to_api](../../../apps/api/src/modules/finance_control/domain.py) 沒有申請鍵或本文摘要。`get_refund` 和 `get_refund_impact` 均須先知道 `refund_id`，付款 trace 也未提供意圖對照。[RecoverySources.read](../../../apps/api/src/modules/recovery/sources.py) 只納入已有 `provider_idempotency_key` 的退款，此階段尚未出款。不能靠同額、時間、清單順序或付款 ID 猜原案。
- [FinanceControlService._refund_request / _run_command](../../../apps/api/src/modules/finance_control/service.py) 把可退餘額納入試算摘要，依租戶、操作者、操作及鍵保留命令收據，使用規範化本文雜湊判定重放或 409。內部 `refund_idempotency_index` 和 [finance.refund 的租戶加鍵唯一性](../../../database/migrations/0001_domains.sql) 都未提供按原意圖查詢的授權 GET。W03 需由 M14 與契約 steward 補足按原命令鍵定位、核對原本文與金額並取得原 ID 和狀態的查詢，重新驗證租戶、身分、權限與歸屬。
- [RefundDraft.calculate / submit](../../../apps/admin/src/features/finance/RefundDraft.tsx) 把 `submitKey` 放在可清除的 preview，每次試算重新產生。[financeRequest](../../../apps/admin/src/features/finance/api.ts) 寫入該鍵與序列化本文。首次送出前需獨立保留身分、來源、原鍵、精確本文與試算摘要。修改、增刪分配、重算及 [PaymentLookup 重掛](../../../apps/admin/src/screens/finance.tsx) 都先恢復待決意圖，未知時阻擋新案，查回已受理案件即開原案。只有確證可重試才允許原鍵原本文重送。

本卡僅交 [UX5-REFUND W03](../../../project/ux-v5-workpackets/UX5-REFUND.md) 修前反例。產品改動須先完成 LEDGER、BONUS、PROFILE 實際唯一寫入交接。交接後由 Claude 獨審，額度未恢復時保留待審。完整 CI 須在同候選重跑 `contracts-and-documentation` 和 `database-runtime-and-isolation`，結果與實際 checkout 以 PR 的 Actions 紀錄及候選流程為準。完整 UC-16、瀏覽器、跨身分及重啟恢復、政策核定、核決後出款與外部回執、拒付及沖回仍由原卡驗收。本機未執行 PostgreSQL、瀏覽器或真實金流，CI 的資料庫驗證也不能代替退款流程的外部驗收。
