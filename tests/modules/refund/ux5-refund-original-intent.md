# UX5-REFUND-DEV-2｜初次送核失聯與原案查回

G20-07，UX5-REFUND-W01／W03，UC-16-A 的送核及 UC-16-C 的原件查回原則。對照 [#186 原診斷](ux5-refund-intent-reproduction.md) 與 [原工作包](../../../project/ux-v5-workpackets/UX5-REFUND.md)。本次只處理送交獨立覆核，核准後的金流結果仍由既有 provider 流程處理。

## 版本與重現

- PR #323 規劃依據為 `260042368d5d516d5e514089d90e923645e75b72` 的 `project/reviews/2026-12-20-ux5/{correction-plan.json,supervisor-handoff.md,e2e-acceptance.md}`。反例基準 `d0fbb4aeed51b87c3357f54eef3190107aad83c9` 到本次 base 之間，原診斷、退款畫面、M14 HTTP／domain／repository 無差異。以 Python AST 比較 M14 service 的類別方法，差異限於 `_revenue_currency`、`run_revenue_recognition`、`approve_revenue_run`。
- 分支 `codex/ux5-refund-dev-2`。實跑修前版本為 `5231007c720ba37ae7da05507a67e74fe66d3ab4`，當時的 origin/dev，含 #186 `bbbd2067b658798a8cd82ff486baef4c0c508f5a` 及已交接的 #363 `1b4380feaa84c32ed03d2bb547fa9b77ef24613c`。
- 實跑修後產品與測試為 `cf096d96567615f0ac57446e22832c0a8c7b6e72`。本證據及 [steward 提案](../../../database/proposals/ux-v5/refund/original-intent-contract.md) 隨後加入。候選用 PR head 及 handoff 的完整 SHA 核對；在候選執行 `git diff --exit-code cf096d96567615f0ac57446e22832c0a8c7b6e72 HEAD -- apps/ tests/modules/refund/*.py tests/modules/refund/*.mjs` 可確認相同程式與測試。
- 環境為 Node 22.23.5、Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1。Vite 記憶體建置正式 App，JSDOM 透過標準輸入輸出接 FastAPI TestClient。只用合成身分、付款與證據，M14 使用 InMemoryRepository 及 FakeRefundProvider。瀏覽器儲存延續在測試中以拷貝同來源紀錄模擬。無網路監聽。

### #186 同一探針的實跑觀察

`node tests/modules/refund/ux5-refund-intent.repro.mjs` 修前退出 1，修後退出 0。下表每格為送核 POST 數／保存案數。失聯發生在正式 M14 已保存、201 回應交給畫面前。各案的出款呼叫、M14 outbox 與 journal 增量皆為 0。

| 情境 | 修前 | 修後 | 修前第二筆差異 | 修後原文 SHA-256 前 16 碼 |
| --- | --- | --- | --- | --- |
| control | 1／1 | 1／1 | 無 | bf617c4f6063312c |
| recalculate | 2／2 | 1／1 | 新鍵、新試算摘要 | f8be0154ad3fec8e |
| edit | 2／2 | 1／1 | 新鍵、新理由、新試算摘要 | 35562c2adb6f179e |
| remount | 2／2 | 1／1 | 新鍵、新試算摘要 | aa6ab558a04affa3 |

修後失聯鎖定欄位、增刪分配及試算，提供「查詢原筆」。重掛重新查同付款時直接讀原意圖。原探針容許停在明確待查狀態，故另外以新 App 測試驗證 GET、回到相同 ID 的明細及原證據。

## 逐項驗證

| Finding／驗收 | 正式入口及修改 | 實跑結果與證據 | 邊界 |
| --- | --- | --- | --- |
| W01 正常與重播 | `#/finance/refunds` → FinanceRefundScreen → PaymentLookup → [RefundDraft](../../../apps/admin/src/features/finance/RefundDraft.tsx) → `#/finance/refunds/:id` | 正常收到 201，原付款、契約、金額、分配及申請證據可核，顯示待獨立覆核。HTTP 第一次及原鍵原文重播同 ID，成功 audit 只有一筆，改文與僅增空白均 409。見 `test_request_refund_replays_original_and_rejects_changed_body`、`test_bound_intent_replay_current_state_and_missing_receipt`。 | 尚未核准，沒有出款或分錄。政策標示 TBD。 |
| W03 失聯、重算、改欄、回付款與重掛 | [api.ts](../../../apps/admin/src/features/finance/api.ts) 的 refundSlot、readPendingRefund、lookupRefundIntent 及 RefundDraft 的 submit／query。送核前先寫原鍵、摘要及時間。 | [App 測試](ux5-refund-original-intent.test.mjs) 的 lost 201 案驗 404 後仍鎖定，重掛讀同一案、同一證據，1 次試算、1 次送核。storage failure 案驗瀏覽器寫入失敗時 0 次送核。 | 未決指標依伺服器提供的租戶、actor、付款範圍分隔，沒有原文或憑證。 |
| 身分、付款、版本與同額分案 | [M14Controller](../../../apps/api/src/modules/finance_control/http.py) 走既有 plugin 的 principal，[FinanceControlService](../../../apps/api/src/modules/finance_control/service.py) 依 _original_intent、_matches_refund、get_refund_intent 比對。 | `test_lookup_requires_current_maker_tenant_payment_key_and_digest` 驗 401、403、異人／跨戶／異款／錯鍵／錯摘要 404、缺欄 422，拒絕不回本文或 ID。App 的 late response 案驗換人後遲到回應不導頁，切回原製單人重查原款成功。刻意送交另一同額不同證據的合法申請，原鍵仍回第一案。 | 權限內的財會清單仍依原角色可讀。清單沒有送核鍵，查回不依清單順序或同額比對。 |
| 退回、查無、未決 | [RefundIntent](../../../apps/api/src/modules/finance_control/domain.py) 與 [StoreState](../../../apps/api/src/modules/finance_control/repository.py) 同交易保存原意圖、收據、索引與稽核。 | `test_stale_source_returns_original_refusal_even_if_response_is_lost` 與 App 的 stale preview 案驗另一申請先占餘額，原提交 409，GET 確認退回後才能改稿，重新試算餘額為 950 TWD，未自動送件。另驗獨立覆核 request_changes 後查回原 ID 的 rejected v2，移除成功收據後只回 unknown，原鍵不能另建。 | 製單衝突的補正與已受理後覆核退回分開。完整覆核後同案補版重核仍屬母卡。 |
| 授權恢復及副作用 | M14 的 _refund_request／_run_command 在讀重播前核對精確位元組，[OriginalRefundDetails](../../../apps/admin/src/features/finance/TraceDetails.tsx) 顯示原試算。 | App 的 unconsumed server reservation 案在傳輸送達前中斷。查回本文遭增加一個空白時繼續待查，取得完整原件後人工恢復。兩次傳輸同鍵同位元組，僅一次進入伺服器建案。每次回覆核對成功 audit ID 與案件集合、M14／平台 outbox、journal、provider。 | 未消耗保留紀錄須與同鍵無收據及無退款索引同時成立。單純查無不提供重送。 |
| 同版交接 | [原 HTTP 回歸與新增案例](test_refund_intent.py)、App 測試及下列命令 | PR head、Antigravity 獨審、CI 實際 checkout 與 merge 由原 candidate lifecycle 分別記錄。 | 不以本機檢查代填獨審、CI 或合併後驗收。 |

## 實跑命令與結果

以下在上述修後產品與測試版的工作樹根目錄執行。Python 回歸先執行 `export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src`。每組 pytest 各一則 Starlette TestClient 使用 httpx 的棄用警告。各組有重疊，不相加為獨立案例數。

| 命令 | 退出碼 | 觀察 |
| --- | --- | --- |
| `node tests/modules/refund/ux5-refund-intent.repro.mjs --control` | 0 | 1 案，1 次送核，原 ID 明細及申請證據相符 |
| `node tests/modules/refund/ux5-refund-intent.repro.mjs` | 0 | control、recalculate、edit、remount 全通過 |
| `node --test tests/modules/refund/ux5-refund-original-intent.test.mjs` | 0 | 5 個子情境及上層測試共 6 pass，0 skip、0 todo |
| `pytest tests/modules/refund -q -p no:cacheprovider` | 0 | 4 pass，另以不加 PYTHONPATH 的同命令加 `--tb=short` 驗過收集及執行 |
| `python3 -m pytest -q -p no:cacheprovider tests/modules/finance_control` | 0 | 53 pass，含 #363 的認列與退款保留額檢查 |
| `python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_finance.py qa/test_ux_v4_recovery.py tests/modules/finance_control/test_m14_uat.py` | 0 | 38 pass，含 `test_refund_timeout_queries_same_key_without_resubmitting_and_accounts_once`，核准後原 provider key 只出款呼叫一次，重複回調一筆分錄 |
| `python3 -m pytest -q -p no:cacheprovider qa/test_module_integration.py` | 0 | 5 pass，含 14 模組組裝與路由 |
| `(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null)` | 0 | 型別檢查通過 |
| `python3 -B scripts/validate_contracts.py` | 0 | 14 模組、240 operations、407 schemas、64 events，正例 447、反例 475。只核共用契約基線 |
| `git diff --exit-code 5231007c HEAD -- api/ database/migrations config/rbac-matrix.csv tests/modules/refund/{ux5-refund-intent.repro.mjs,ux5-refund-intent-reproduction.md}` | 0 | 未改共享契約、migration、舊診斷及其證據 |
| `git diff --check 5231007c HEAD` | 0 | 無空白錯誤 |

### 過程中的失敗與修正

- 初版新測試在量測開始後另建立第二筆付款，`python3 -B -m pytest -q -p no:cacheprovider tests/modules/refund --tb=short` 退出 1。將兩筆入款都置於開始快照前，保留完整 outbox 比對，重跑 4 過。
- `6b9d97326bd7fa754da0f8e239962253cf56190a` 跑舊探針重掛時短暫顯示停用的空表單，退出 2。改為重掛查詢期間僅呈現原款及查詢狀態，`e0e760f236dbe6869c4cf3df58cd410a152376bd` 和上列產品版均退出 0。未改舊判準。
- 在 `0383dc3db0b9579c740c9e3c0d5b1a7c5f9ecb4c` 直接用 pytest 收集找不到 qa，退出 2。測試指定本工作樹 API 與根目錄，兩種 pytest 入口均可執行。另外將整個 M14 目錄排在 qa 前合跑會誤匯入 qa/conftest.py，退出 2。依 CI 逐目錄跑 M14，再依原工作包順序跑財會、恢復與 M14 UAT，並另跑組裝測試，結果如上。

## 保留驗收

母卡 `UX5-REFUND` 仍待整合版的 `operational_acceptance_sha` 及 `ux_v5_acceptance_report`。本機未執行正式 PG migration、雙連線競爭、跨程序復原、Windows Edge 實機／各寬度截圖、真實金流或外部串接。VM 禁止開服務、瀏覽器測試伺服器和 Compose。合成記憶體模式不提供跨程序持久性，瀏覽器指標需同來源保留。正式資料保存、政策與授權設定待 steward 和業務核定。完整 UC-16-A/B/C、S16.1–3、E2E-04/05/07 的終止、退回重核、拒付、收入與佣金追調、其他契約隔離及合併後驗收均保留。
