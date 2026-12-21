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
