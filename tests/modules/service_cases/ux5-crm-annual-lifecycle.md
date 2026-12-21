# UX5-SERVICE-DEV-15｜S06 原案首次排程回傳 503

接回 [UX5-SERVICE](../../../project/ux-v5-workpackets/UX5-SERVICE.md) W01（BUS-20-01、UC-14-A、E2E-03）及 W05（G20-05）。依 [PR #323 固定交接](https://github.com/ajoe734/longhao-advisory-ops-platform/tree/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5) 的 supervisor-handoff、correction-plan、task-status 及 e2e-acceptance 保留原卡全部五項工作與 E2E-03/04。

基線 `6a4818de528357b060ed33eddd78bdbdb3074d4d`。分別執行 `git merge-base --is-ancestor 72526deb HEAD` 與 `git merge-base --is-ancestor a9f945c2 HEAD` 均退出 0，包含 #356 `72526deb0ba9479c2fe0ef6746897d83e7ada655` 和 #362 `a9f945c2d7dd306fbdc261352c1fbd0aab16ba5e`。本次只新增此文件與[測試](test_ux5_crm_annual_lifecycle.py)。測試提交 `74c07158da4813939c2106eba47c0dbd4b413b84`，最終文件提交的完整 SHA 由原卡以外的本卡 candidate 與 PR head 核對。

## 重現與定位

在根目錄用合成 TestClient 執行，無監聽服務。沿用 [原診斷](../../diagnostics/ux5-opportunity-source-order.py) 的 scenario、command、readback 及副作用檢查。M10 與 M13 的命令時鐘固定在同一權益到期前 20 日。合成顧問預設資格只涵蓋啟動後 30 日，故用既有資格供應者登錄有效至測試時點後五日的顧問，並由合成時段供應者提供兩日後的空位。未注入年度義務來源或直接建立 M13 案件。

```bash
export PYTHONPATH=.:apps/api/src
file=tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py
python3 -m pytest -q "$file" --runxfail --tb=short
python3 -m pytest -q "$file" -rx --tb=short
python3 -m pytest -q tests/modules/crm/test_ux5_annual_obligation.py tests/modules/service_cases/test_ux5_annual_review.py --tb=short
python3 -m pytest -q qa/test_ux_v4_crm.py qa/test_ux_v4_service.py --tb=short
```

| 檢查 | 本機結果 |
| --- | --- |
| 強制顯示反例 | 退出 1，2 passed、2 failed。兩序皆為 MissingAnnualAuthority，503 dependency_unavailable，annual review authority is unavailable |
| 一般專測 | 退出 0，2 passed、2 xfailed。只接受指定錯碼、訊息、來源缺失且拒絕無副作用。其餘錯誤或排程意外成功均使測試失敗 |
| 既有 CRM 與 M13 年度專測 | 退出 0，21 passed。M13 的獨立義務來源可走至完成 |
| 受影響 QA | 退出 0，12 passed |

各組均有 TestClient 的 httpx 棄用警告，無 skip。以下路徑相對於 `apps/api/src/modules/`。

| 驗收項與測試位置 | 觀測及修正邊界 |
| --- | --- |
| 原案、雙序、原鍵（generate、original） | sales-supervisor 由 POST /api/v1/crm/sources/S06/generations 取得 201。CRM 決策 HTTP 摘要未列完整收據，依租戶與訊號從 M10 repository 的 source_decisions 讀 annual_receipt，比對 M13 義務週期索引、get_annual_review、合約服務列和原期限。原案由 pending 交接 analyst-signer，版本加一。兩來源當下與交接後重播均回原結果 |
| 銷售、佣金及財務（effects、generate） | S05 增一續約及指派，S06 不增商機、指派或行銷歸因。兩者無轉換，M12、M14 業務快照不變。排除讀取與拒絕稽核。HTTP POST 會跑 M10 sweep_worklists，重播允許既有 renewal 工作項按 _upsert_work_item 加一版，仍比對其餘欄位 |
| 跨租戶與撤權（test_original_authorization_and_replay） | 同一 staff 換租戶讀取和排程均 NotFound，改為業務主管排程 Forbidden，撤銷顧問資格後以 completion 提交履約亦 Forbidden。逐次比對四模組，無新增履約、成本、派送或 outbox |
| 首次安排（test_original_schedule） | /service-cases/{case_id}/escalations 成功後，沿用 #356 的 service_cases/http.py M13Controller.handle，帶原案最新 If-Match 與原鍵送 update_annual_review。service_cases/service.py 的 _verify_current_review 進入 annual_review.py verified_obligation，查驗來源為 None，503 前後四模組業務快照相同 |
| 未回、改期、完成、成本及重播 | 首次安排已中斷，以上均未在 S06 原案驗到。crm/synthetic_sources.py 的 receive_annual_review_due 只在 copy(service) 上指定來源，service_cases/plugin.py register 從 runtime 取來源，原服務仍缺。需由產品負責人讓原服務可重新查驗同一 M02 義務，確認時段供應及年度操作路由。未改產品、契約、資料庫或共享 QA |

修復後先重跑反例，移除嚴格預期失敗，沿同案接回 [M13 年度操作](test_ux5_annual_review.py) 的送達回執、未回等待期、改期理由與原到期日、完成證據及原鍵重播。核對單一履約、成本與 M14 來源，缺來源保留未知。禁止以額外建案補鏈。獨審及同版 CI 待 candidate lifecycle 收錄。Windows、畫面、PG、真供應商、正式工時成本及母卡合併版驗收均未執行。

## UX5-SERVICE-DEV-16｜S06 原案履約與相容性阻塞

接回 UX5-SERVICE W01、W04、W05 的 UC-14-A、E2E-03。DEV-15 上述結果保留為舊版證據。本輪 `git fetch origin` 後 HEAD 與 origin/dev 同為 `e1736cf22692877a839b35c8475b97bd029b4a34`，`git merge-base --is-ancestor dc51d6c5cf23f2e67da44f906861bef427582611 HEAD` 退出 0。組裝修正 A 為 `2ef16d8d773269403125ef3265f638705a644223`，補全測試 B 為 `0ad612f50a8d781404c5156d250a268f0fa45b5c`。後續文件提交的完整 head 以本卡狀態記錄為準。

根目錄執行以下命令。專測在基線、A、B 各執行一次。其餘回歸於 A 啟動，排除單獨執行的專測，B 僅改該專測。

```bash
export PYTHONPATH=.:apps/api/src
file=tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py
python3 -m pytest -q "$file" --runxfail --tb=short
python3 -m pytest -q tests/modules/service_cases --ignore="$file" tests/modules/crm/test_ux5_annual_obligation.py qa/test_ux_v4_crm.py qa/test_ux_v4_service.py --tb=short
```

| 驗收項 | 原始碼與觀測 | 版本、退出碼與限制 |
| --- | --- | --- |
| 雙序 S06 原案首次安排 | `service_cases/plugin.py:register` 僅在 development/test 有合成 world 且無明確來源時裝配。`synthetic_annual_review.py:lookup` 每次經 world.service 解析 M10 service.source_inputs.lookup。收件副本已有同一 port，原案後續仍查同一權威，不讀庫、不快取或推導條款。 | 基線專測退出 1，2 passed、2 failed，兩序 MissingAnnualAuthority 503。A 移除 strict xfail 後退出 0，4 passed。B 退出 0，7 passed，無 skip 或 xfail。 |
| 授權、隔離及缺來源 | `test_registration_preserves_source_boundary` 驗明確來源優先及關閉合成供應者。`test_original_authorization_and_replay` 保留跨租戶、錯誤角色及撤權拒絕。`test_original_schedule` 暫停 M10 inputs 或移除 M02 後排程皆 503，四模組業務快照不變，恢復後原鍵 200。 | B 專測退出 0。未替原服務注入年度來源。 |
| 未回、改期及完成 | `delivered_invitation` 經草稿、第二人核准、合成派送及簽署回執，accepted 後另驗 delivered。等待期前拒絕，依合成設定一日後 waiting_customer，無履約或成本。保留初始期限、SLA、原時段、改期理由，第三日由顧問在新時段完成，歷程連回單一履約 ID。 | B 專測退出 0。沿用 TestClient、M13Controller 和原服務，合成資格、時段、時鐘與訊息，不驗畫面或實際邀約文案。 |
| 成本與重播 | 無報價時 unknown，金額及版號為空。沿用測試讀取權限及 SyntheticFinanceCosts 明確登錄該筆 30 分鐘的合成費率與分攤後為 77.51 TWD。先 tick 傳遞原履約，重播排程、未回、改期、履約、成本讀取及 S05/S06，保留一案、一履約、一 fulfilled 事件、一成本快照。M12/M14 不變。 | B 專測退出 0。實際 M14 成本來源未接，未授予正式權限。 |
| M13、CRM 年度及 QA | 第二條 pytest 退出 1，269 passed、1 failed、7 errors。CRM 年度與 CRM QA 無失敗。各次 pytest 皆有 TestClient httpx 棄用警告，無 skip。 | A，以下兩個舊入口仍阻塞。 |
| 同版獨審、CI、合併及母卡 | 尚待範圍協調及回歸後交 Codex。無 API、事件、資料表或 migration 變更。 | 未驗 PG、Windows、完整畫面、外部供應商或母卡合併版。 |

### 需 Supervisor 協調的兩個舊入口

依 [年度操作證據](ux5-annual-review.md)，只有未裝義務來源的隔離合成環境保留手動對照。接回來源後 `service_cases/service.py:260–262 create_service_case` 正確拒絕缺義務與週期的手建年度案。最小重現可在上述環境以 `python3 -m pytest -q tests/modules/service_cases/test_ux5_cost_composition.py::test_unregistered_work_stays_unknown_until_explicit_registration qa/test_ux_v4_service.py::test_dual_queue_keeps_contract_and_contact_consent_bound --tb=short` 執行。整組實跑已包含這兩例。

- `tests/modules/service_cases/test_ux5_cost_composition.py:105–108 work` 以 annual_review 手建成本測資，拋出 ConflictError。該檔四例及引用同 fixture 的 test_ux5_cost_http.py 三例均在 setup 中止。建議改用同一契約服務列的 contract_service 成本測資，維持原成本及權限斷言。
- `qa/test_ux_v4_service.py:92 test_dual_queue_keeps_contract_and_contact_consent_bound` 的 POST /service-cases 實得 409 annual_obligation_required。建議由 QA steward 保留拒絕斷言，改以有效來源建立佇列測資，維持分頁、歸屬及隔離覆蓋。

兩檔均在本卡範圍外。未更動 CRM、共用 QA、上述 fixture 或手動建案防護。需協調上述兩檔後重跑，不能將此檢查點視作可合併候選。

### DEV-16 再派工核對與拒絕路徑

本輪起點 `9a43700ec8c02bac0ccdc865418d31a4cb439572` 與已推送分支一致，origin/dev 仍為上列基線。測試提交 `85a0f5a7f7065aacb7149a7606caed676a19a6ed` 僅擴充原專測。沿用上列 PYTHONPATH 與命令。

| 觸發情境 | 檢查與結果 |
| --- | --- |
| 手建年度案缺義務、週期 | 新增 `test_manual_annual_intake_cannot_replace_s06`，用原診斷 M13 請求經 M13Controller 驗證 409 annual_obligation_required，四模組業務快照不變。獨立情境，未替 S06 補案。 |
| 同一義務查無資料 | 兩序 `test_original_schedule` 僅在此拒絕步驟模擬 M10 lookup 回空，核對唯一呼叫的四項原鍵、409 annual_obligation_missing 與快照不變。原 503 與恢復後 200 仍走原組裝。專測 --runxfail 退出 0，8 passed，無 skip。 |
| 舊入口仍不相容 | 在測試提交執行上節兩例最小重現，退出 1，成本 1 setup error、QA 1 failed，均命中同一手建防護。兩次執行各有 TestClient 棄用警告。整組結果沿用 A，本輪未修改產品碼或重跑整組。 |

兩個入口仍未列入 write_scopes，待 Supervisor 協調後重跑整組。未送獨審或同版 CI。

### DEV-16 同版整組回歸

在 `95eb62f8f5e7a038e8e1bb72aa0f34749bcd4315`（與遠端分支一致，origin/dev 仍為 `e1736cf22692877a839b35c8475b97bd029b4a34`）合併執行專測及原回歸。已核對 dc51d6c5 為祖先，`git diff --check origin/dev...HEAD` 退出 0。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/service_cases tests/modules/crm/test_ux5_annual_obligation.py qa/test_ux_v4_crm.py qa/test_ux_v4_service.py --runxfail --tb=short
```

| 觸發情境 | 同版實跑結果及修正邊界 |
| --- | --- |
| 原案全流程與其餘回歸 | 退出 1，277 passed（含原專測 8 例）、1 failed、7 errors、1 項 TestClient 棄用警告，無跳過。 |
| 成本與雙佇列舊測資 | 上述 work 仍阻斷成本組裝 4 例及 HTTP 3 例。雙佇列仍於手建年度案得到 409。QA 更新時需保留 advisory 共 4 案、兩頁 ID 聯集、獨立 support 案及跨租戶空集合。兩檔仍待 Supervisor 協調，未調整防護或縮減斷言。 |

本輪只更新證據，獨審、同版 CI 與母卡驗收仍待辦。

### DEV-16 擴充測資範圍後的修復與交審

Codex2 接手時本地與遠端均為 `71165e85d38e579f8b1812474dc819baac23a41f`。fetch 後 origin/dev 為 `e1736cf22692877a839b35c8475b97bd029b4a34`，已含 dc51d6c5，merge 回報已同步。Supervisor 已將下列兩個測試檔列入六檔範圍。實作與整組驗證版本為 `72997e6e148b62909b66602c1608de9bb0a50c04`，後續僅補本文件，最終 SHA 由 PR head 與 handoff 對照。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/service_cases/test_ux5_cost_composition.py::test_unregistered_work_stays_unknown_until_explicit_registration qa/test_ux_v4_service.py::test_dual_queue_keeps_contract_and_contact_consent_bound --runxfail --tb=short
PYTHONPATH=.:apps/api/src python3 -m pytest -v tests/modules/service_cases tests/modules/crm/test_ux5_annual_obligation.py qa/test_ux_v4_crm.py qa/test_ux_v4_service.py --runxfail --tb=short
```

| 觸發情境與驗收項 | 依據、修正及實跑結果 |
| --- | --- |
| 成本 setup | 第一條在 71165e85 退出 1，work 於 service.py:262 發生 1 error，另有下列 QA 失敗。test_ux5_cost_composition.py 的 work 改用原契約服務列的 contract_service，保留成本未知、登錄與授權檢查。單跑第一個 nodeid 退出 0，1 passed。 |
| 雙佇列 409 | 71165e85 手建案 1 failed。qa/test_ux_v4_service.py 將 seeder 與預設開戶拆開，僅雙佇列用標準顧問方案。M10 SyntheticSourceInputs.signals 讀取 S06，於訊號時點經 receive_annual_review_due 送 M13，核對同戶、契約、服務列、義務及週期。四筆 advisory、兩頁 ID 聯集、唯一 support、跨租戶空集合與撤回同意拒絕均保留。 |
| 最小回歸 | 中間提交 `e023cd3b6c9e621444b63802edfac247acacd54f` 第一條退出 1，1 passed、1 failed。M13 收件回執無 contract_service_id，改從 signal.obligation 取服務列，回執核對義務及週期。72997e6e 相同內容重跑退出 0，2 passed。 |
| 原案、授權、成本及重播 | 第二條退出 0，285 passed，202.13 秒。service_cases 266（含原案 8、成本組裝 13、成本 HTTP 4），CRM 年度 7、CRM QA 7、service QA 5。雙序首次排程、未回改期原期限、同案完成與成本、同鍵重播、撤權、跨租戶、來源不可用、缺義務手建拒絕及零業務副作用均通過。各次無 skip 或 xfail，均有一項 TestClient httpx 棄用警告。Supervisor 中止的隔離重跑未計入。 |
| 接回 UX5-SERVICE W01／W05 | 未放寬 service.py，未增備援，無 API、事件或 migration 變動。僅合成 TestClient 與既有模組 port。待 Codex 獨審、同版必要 CI 及合併，母卡完整畫面、PG、Windows、正式義務與成本來源、外部供應商及 E2E 驗收保留。 |

### DEV-16｜PR #376 第一次獨審退修

[PR #376](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/376) 的 Codex 獨審基線為 `e1736cf22692877a839b35c8475b97bd029b4a34`，舊候選為 `cdecc6872b776481e23d7a30c2cfdbd03c24fd7d`。修正及驗證提交為 `dc49d1c6c2a978f0f77248e0b6005735a79ca96e`。後續只補本文件，最終候選完整 SHA 見本卡 handoff 與 PR head。fetch 時 origin/dev 的 `1bbf3a821ecec83f333b2ff2574fd7d71099b6e4` 僅新增 audit 測試與證據，保留原 merge base，已核對包含 dc51d6c5。

兩個入口共用 [service QA](../../../qa/test_ux_v4_service.py) 的 `scenario()`。抽出一般 context manager `service_seeder()`，在通過 14 模組 ready 檢查後 yield Seeder。雙佇列的 seeder fixture 保留 S06 方案設定與獨立開戶。預設 scenario 無參數，在同一 TestClient 內開戶並 yield 二元組，呼叫端用完才關閉。

Python 3.12.3、pytest 9.2.0、Node v22.23.5。下表 A–E 依序對應下列命令。前三項在舊版與修正版各跑一次，後兩項舊版數據引自本輪獨審。pytest 各組有一項 TestClient httpx 棄用警告，修正版無 skip、xfail 或失敗。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
python3 -m pytest -p no:cacheprovider -q qa/test_ux_v4_analytics.py::test_fulfillment_is_evidence_without_inventing_labor_rate --runxfail --tb=short
python3 -B -c "from qa.test_ux_v4_service import specialist_projection; specialist_projection()"
node --test --test-reporter=spec tests/modules/service_cases/ux5-closure-evidence.test.mjs
python3 -m pytest -p no:cacheprovider -q qa/test_ux_v4_service.py qa/test_ux_v4_analytics.py::test_renewal_requires_expiry_and_not_just_assignment qa/test_ux_v4_analytics.py::test_fulfillment_is_evidence_without_inventing_labor_rate --runxfail --tb=short
python3 -m pytest -p no:cacheprovider -q tests/modules/service_cases tests/modules/crm/test_ux5_annual_obligation.py qa/test_ux_v4_crm.py qa/test_ux_v4_service.py --runxfail --tb=short
```

| 觸發情境及依據 | 舊候選 → 修正版 |
| --- | --- |
| A．analytics 僅匯入 fulfillment_scenario、fulfillment_schemas | 退出 1，setup 找不到 seeder，未進入成本斷言 → 退出 0，1 passed。實際讀取履約指標，缺單價維持 diagnostic、分母為 0，finance-checker 無資料。 |
| B．specialist_projection 以 contextmanager 呼叫 scenario.__wrapped__ | 退出 1，TypeError 缺 seeder → 退出 0，取得授權 HTTP 投影。 |
| C．ux5-closure-evidence.test.mjs:276 專責結案雙頁籤 | 退出 1，18 passed、1 failed → 退出 0，19 passed。保留互動內容資產遮蔽與動作限制斷言。 |
| D．service QA 與 analytics 續約、履約併跑 | 退出 1，6 passed、1 setup error → 退出 0，7 passed。未改 analytics 或 JS。 |
| E．M13、CRM 年度義務與兩組 QA | 兩版均退出 0，285 passed。修正版 179.38 秒，含 test_ux5_crm_annual_lifecycle.py 8 例，細項如下。 |
| E．原服務及雙序首次排程 | plugin.register 的來源選擇與 SyntheticAnnualReviewSource.lookup 保留。test_registration_preserves_source_boundary 及 test_original_schedule 通過，S05、S06 兩序均由原服務重新查驗義務並排程成功，無 strict xfail。 |
| E．未回、改期、完成、成本與重播 | test_original_schedule 核對原期限與同案歷程，缺成本維持 unknown，登錄後 30 分鐘、77.51。同鍵重播後案件、履約、成本快照及履約事件各一筆。 |
| E．拒絕與副作用 | test_manual_annual_intake_cannot_replace_s06 仍拒絕手建 409。test_original_authorization_and_replay 與 test_original_schedule 保留撤權、跨租戶、缺義務 409、來源不可用 503 及 effects 不變。 |
| 接回 UX5-SERVICE W01／W05 | 本輪只改 service QA 及本文，無 API、事件、migration 或產品行為變更。合成 TestClient 與 jsdom 未涵蓋正式來源、PG、Windows、完整瀏覽器畫面或外部供應商。待新候選 Codex 獨審、同版 CI、合併及母卡驗收。 |
