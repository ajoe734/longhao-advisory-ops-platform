# UX5-SERVICE-DEV-7　M13 JSON 請求契約

本卡接回 [UX5-SERVICE](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 UC-14。S14.1 履約登錄、S14.2 受理與交接、S14.3 結案、通知回執與重開都沿用 M13 的命令入口。成本明細仍只在模組內查詢。本次未調整畫面、外部操作或母卡候選。

## 版本與範圍

- 分支 `codex/ux5-service-dev-7` 從 `origin/dev` 的 `661cd1d00afe7732618e891a7326461ee06e968c` 起步。開工時無本卡遠端分支、PR、候選或退修。核對活動任務的 `write_scopes`、工作樹、Git 歷史及開放 PR，無其他現行寫入者或等效修正。#208 的 http.py 與 base 同一 blob，#66 的舊版已包含在 #74，#133 未涉及本卡三檔。
- `812796cff50de36ff65dc6706c435947b3ea72fb` 僅加入重現測試。產品碼與 base 相同。下方 A 跑出 22 失敗、1 通過、0 略過，退出 1。
- `73042e2406bf0af03114ce3018cd3c9efd6f8321` 修改 [http.py](../../../apps/api/src/modules/service_cases/http.py)。同一批 23 例加原有 HTTP 和 worker 16 例，B 共 39 通過、0 失敗、0 略過，退出 0。
- 程式與[測試](test_ux5_json_request_contract.py) head 為 `e4045cec87956003a39752b6735e6e0f916aefc3`。之後只補本文。含本文的完整候選 SHA 由本分支 PR 和 `handoff` 的 `CANDIDATE_SHA` 記錄，獨審與 hosted CI 須對應同一 SHA。
- 開工時已 fetch 並與 dev 同步。交接前再次 fetch，dev 前進至 `486551f6cbcbf2e9f0916309c412581778b88d5f`。#270 僅改 people 模組與其測試，與本卡無交集。遠端分支與本機一致，當時尚無 PR、候選或 CI。保留原分支基準及已推送歷史。

## 契約與驗收

[OpenAPI 1.0.0](../../../api/openapi.yaml) 的 11 個 M13 POST 均要求 `application/json` 物件，`Error400` 用於語法問題，`Error422` 用於資料或業務規則不符。7 個 GET 無請求本文。正式接線為 [plugin.register](../../../apps/api/src/modules/service_cases/plugin.py) 的 `_context_resolver` 和 `create_fastapi_router`。身分、角色與租戶沿用認證結果。測試將原 router 掛到行程內 FastAPI 的 `/api/v1`，以合成 context 和包住原 [ServiceCaseService](../../../apps/api/src/modules/service_cases/service.py) 的 Mock 計數。資料比較使用 [InMemoryRepository.snapshot](../../../apps/api/src/modules/service_cases/repository.py) 的完整 StoreState。

| 觸發與驗收 | 正式呼叫與對應測試 | 舊版及修正版實測 |
| --- | --- | --- |
| 空本文、空白、截斷 JSON、無效編碼、NaN | `create_fastapi_router.endpoint` → `M13Controller.handle` → `_decode_json`，`test_invalid_json_stops_before_command` | A 的 5 例都回 422。B/C 改為 400 `invalid_json`，不回顯本文。僅讀一次原始位元組，僅解碼一次。解碼例外走原有 DomainError 回應與遙測。 |
| 非物件根值與 controller 直接呼叫 | `handle` 在 `_dispatch` 前檢查，`test_non_object_stops_before_command`、`test_controller_rejects_non_object_without_coercion` | A 的 9 個 HTTP、8 個直呼案例失敗。舊版將假值當空物件或把其他值交給業務方法。B/C 的 null、布林、數字、字串及陣列一律 422 `validation_failed`，直呼字串或 bytes 也不代為轉換。 |
| 合法 JSON 空物件 | `test_empty_object_still_reaches_field_validation` → `create_service_case` → `_body` | A/B/C 均呼叫一次，保留缺欄位 422，第一個 field 為 `category`。沒有寫入。 |
| 所有命令的問題格式與副作用 | C 的 `test_all_object_commands_return_contract_problems_without_writes` 逐條核對 ROUTES 與 OpenAPI，預先建案再送兩種錯誤 | 11 × 2 次拒絕均符合 Problem schema、`application/problem+json` 和關聯 ID，無 ETag 或重播標頭。業務呼叫 0 次，逐次快照完全相等，案件、稽核、冪等收據、回執、nonce、工作與 outbox 均無增量。 |
| 認證優先與讀取例外 | C 的 `test_authentication_precedes_read_and_validation`、`test_stream_failure_is_not_a_json_error_or_empty_object` | 非同步 resolver 無身分時回 401，未讀本文。直呼也先拒絕未認證。模擬 Request 讀取失敗時原例外向上傳遞，不轉成空物件或解碼錯誤。 |
| 有效命令、重播、讀回與版本競爭 | C 的 `test_create_replay_read_and_stale_assignment` → `_run_command`、`_cas` | 建案 201、ETag 1，原鍵重播同一回應且標頭從 false 變 true，保留 1 案、1 冪等收據、1 outbox。GET 忽略非法本文，回 200 及 private, no-store。主管以版本 9 指派回 412 `stale_version` 和目前版本 1，只新增 1 筆拒絕稽核。 |
| Webhook 原始位元組與簽章 | C 的 `test_webhook_verifies_exact_bytes_before_receipt` → `receive_service_response_receipt` → `_webhook_signature` | 合成草稿經核准、LocalMessagingProvider 產生 attempt。簽署有縮排與尾端換行的本文，只去掉換行即 403，快照不變。原文同簽章回 202 accepted，新增 1 回執、1 nonce、1 outbox，派送狀態變 delivered。原 nonce 重播 409，快照不變。 |
| 成本讀取與原入口 | C/D 含 `test_ux5_cost_http.py`、`test_m13_contract_worker_http.py` | 成本 4 例涵蓋讀取、隔離、歷史與失聯，保留 private, no-store。既有 16 例包含路由對照、webhook 標頭及簽章。未新增公開成本路由。 |

## 實跑命令與結果

使用 Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、jsonschema 4.26.0、PyYAML 6.0.3。各版在該提交執行，A 為預期失敗。TestClient 有一則 Starlette 對 httpx 的棄用警告。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
# A　重現提交
git diff --exit-code 661cd1d00afe7732618e891a7326461ee06e968c 812796cff50de36ff65dc6706c435947b3ea72fb -- apps
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/service_cases/test_ux5_json_request_contract.py
# B　修正提交
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/service_cases/test_ux5_json_request_contract.py tests/modules/service_cases/test_m13_contract_worker_http.py
# C　程式與測試 head 的 HTTP 專項
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/service_cases/test_ux5_json_request_contract.py tests/modules/service_cases/test_m13_contract_worker_http.py tests/modules/service_cases/test_ux5_cost_http.py
# D　完整 M13
python3 -B -m pytest --tb=short -rs -p no:cacheprovider tests/modules/service_cases
# E　母卡工作包指定的行程內 QA 與 UAT 測試
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_service.py tests/modules/service_cases/test_m13_uat.py
# F　契約、公開倉庫與差異檢查
python3 -B scripts/validate_contracts.py
python3 -B scripts/check_public_repository.py
git diff --exit-code 661cd1d00afe7732618e891a7326461ee06e968c HEAD -- api events database config/rbac-matrix.csv apps/api/src/longhao_platform apps/api/src/modules/service_cases ':!apps/api/src/modules/service_cases/http.py'
git diff --check 661cd1d00afe7732618e891a7326461ee06e968c...HEAD
```

C、D、E、F 均退出 0。C 為 48 通過（新測試 28、原 HTTP 與 worker 16、成本 4），D 為 220 通過，E 為 17 通過（QA 5、M13 UAT 12）。三組各 0 失敗、0 略過，範圍重疊不累加。F 涵蓋 14 模組、240 個操作、407 個 schema、64 個事件、447 個正例、475 個反例，公開倉庫定向檢查及 Git 差異檢查通過。

## 交接與未驗範圍

- 本卡由 Antigravity2 對同一候選獨審。獨審、必要 CI 與合併待 candidate lifecycle 記錄。未以本機結果抵充。
- 本次只更動 M13 HTTP、合成測試與本文。共享 App、路由登錄、OpenAPI、事件、RBAC、供應商及資料庫無差異，無 migration 及生產設定變更。未跑 PG、瀏覽器、真實身分或通路。未啟動服務、傳訊或修改外部專案。
- UC-14-A 至 E、S14.1 至 S14.3 畫面、E2E-03/04、外部整合及營運驗收仍由 UX5-SERVICE 保留。母卡的 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均未填報。
