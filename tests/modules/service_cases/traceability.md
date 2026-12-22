# M13 實作追蹤

| REQ / UAT | operation / domain | 實際測試 |
|---|---|---|
| REQ-M13-001 / UAT-M13-001 | create_service_case, add_case_interaction, SLA timestamps unchanged | `test_uat_m13_001_cross_channel_case_keeps_single_sla_timeline` |
| REQ-M13-002 / UAT-M13-002 | add_case_interaction idempotency replay | `test_uat_m13_002_duplicate_provider_message_creates_one_interaction` |
| REQ-M13-003 / UAT-M13-003 | get_service_case unlinked-case field masking | `test_uat_m13_003_unverified_case_hides_contract_and_payment_links` |
| REQ-M13-004 / UAT-M13-004 | draft/get draft/approve/send/get response/receive receipt | `test_uat_m13_004_draft_requires_approval_before_send_and_tracks_real_status` |
| REQ-M13-005 / UAT-M13-005 | draft_service_response requires_human + escalate_service_case(analyst) | `test_uat_m13_005_investment_question_routes_to_analyst_not_adhoc_advice` |
| REQ-M13-006 / UAT-M13-006 | escalate_service_case(finance) + no approve/execute method | `test_uat_m13_006_refund_request_cannot_be_approved_or_executed_by_service_agent` |
| REQ-M13-007 / UAT-M13-007 | escalate_service_case(complaint) + SuppressionJobRunner | `test_uat_m13_007_major_complaint_suppresses_marketing_without_blocking_service` |
| REQ-M13-008 / UAT-M13-008 | escalate/assign preserve SLA due dates; clock advance | `test_uat_m13_008_waiting_internal_does_not_reset_sla_clock` |
| REQ-M13-009 / UAT-M13-009 | escalate_service_case(compliance) hides content; draft blocked | `test_uat_m13_009_aml_handoff_does_not_copy_content_into_timeline_or_llm` |
| REQ-M13-010 / UAT-M13-010 | resolve_service_case 422 then success + CaseResolution evidence | `test_uat_m13_010_resolution_requires_evidence_and_keeps_delivery_status_separate` |
| REQ-M13-011 / UAT-M13-011 | reopen_service_case preserves resolution + SLA dates | `test_uat_m13_011_reopen_preserves_original_resolution_history` |
| REQ-M13-012 / UAT-M13-012 | assign/resolve vs ownership.assignment_changed projection | `test_uat_m13_012_case_owner_change_does_not_move_maintenance_ownership` |

| GAP-M13-CASE-TIMELINE | `list_case_interactions` / `list_case_responses`: ordered cursor pages, internal draft/approval/dispatch visibility, customer-safe projections | `test_m13_case_timeline.py` |

## GAP-M13-CASE-TIMELINE 修復與驗證證據

本輪退修基線為 reviewer 退回的候選
`95af0fd9ac59a681cdd74b7bcc3e6795e8bf1a5c`；最終候選 SHA 以同一輪
`ai-status.sh handoff` 的 machine-truth 記錄為準，避免在 Git commit 內嵌
無法自我指涉的 commit SHA。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| UI-27 無法讀取互動／回覆時間軸；需 cursor 分頁與依時間排序 | `service.py`: `list_case_interactions`／`list_case_responses`；`http.py`: `ROUTES`／dispatch；`api/openapi.yaml`: 兩個 GET operation 與 page schema；`test_m13_case_timeline.py`: supervisor 的 response `cursor`／`limit`／固定 `as_of` 分頁 | `origin/dev` 靜態檢索沒有 `list_case_interactions`／`list_case_responses` operation；修正版以正式 `M13Controller.handle` 和 service query 驗證跨通路互動及 draft→approval→dispatch 時序、`limit`／`next_cursor`，且 supervisor 的三頁 response timeline 與 `as_of` 截止頁一致 | `python3 -m pytest tests/modules/service_cases/test_m13_case_timeline.py tests/modules/service_cases/test_m13_contract_worker_http.py -q` → exit 0，21 passed（Python 3.12.3）；完整 module 檢查見下 | 未啟動 UI／browser：本 task 只負責後端和契約，且 VM 禁止啟動 preview/browser server；管理介面由 PR #33 另行整合 |
| F1 security：未授權 non-customer 以存在／不存在 `case_id` 得到 403／404，可枚舉案件 | `service.py`: 兩個 timeline query 在 `_stored_case` 前呼叫 `_authorize_case_timeline_principal`；customer 保持 `_authorize_case_timeline_reader` → `_authorize_case_actor` 的 NotFound 歸屬檢查；`test_m13_case_timeline.py`: `test_timeline_reads_deny_unauthorized_noncustomers_before_case_lookup` | 基線 `95af0fd`：正式 `M13Controller.handle` 對存在 case 回 403、隨機 UUID 回 404（最小重現失敗：`AssertionError: assert 403 == 404`）。修正版：platform_admin、無權 staff、service principal 對兩種 ID 與兩個讀取 endpoint 皆為 403/`forbidden`；customer 與跨 tenant staff 維持 404 | `python3 -m pytest tests/modules/service_cases/test_m13_case_timeline.py -q` → exit 0，5 passed；`python3 -m pytest tests/modules/service_cases -q` → exit 0，50 passed（Python 3.12.3） | 外部 provider 仍為 fake adapter；此修復僅改本平台授權查詢邊界，不宣稱真實串接 |
| 客戶只能讀本人可公開內容；禁止 internal note、草稿／核准證據、跨 tenant／platform admin 越權 | `domain.py`: customer projection；`service.py`: `_authorize_case_timeline_principal`／`_authorize_case_timeline_reader`、customer response filter；`test_m13_case_timeline.py`: 401／403／NotFound 與欄位 deny-list | 舊契約無兩個讀取端點；新測試確認 customer 只能看 inbound/outbound 摘要及 provider `sent` 的精確文字，internal/queued/draft/approval/hash/provider metadata 不回傳；陌生 customer／跨 tenant 為 NotFound，platform_admin／其他無權 non-customer 為存在性無差異的 Forbidden | `python3 -m pytest tests/modules/service_cases -q` → exit 0，50 passed；`python3 scripts/validate_contracts.py` → exit 0，142 operations／203 schemas；`python3 scripts/validate_docs.py` → exit 0 | 外部訊息 provider 仍為 fake adapter；測試驗證 provider-confirmed dispatch state，不宣稱外部實際串接已通過 |

額外控制由 `test_m13_contract_worker_http.py` 驗 16 route、OpenAPI/event schema、consumer
hash/sequence-gap/tenant isolation、outbox 與 response-dispatch worker 的
lease/retry/unknown-result-lookup（含永不落入非合約列舉值 `retry`）、
webhook Idempotency-Key/timestamp/nonce/signature 驗證、router prefix 不重複、
production fake adapter gate；`test_m13_security_automation.py` 驗 tenant isolation、
customer 互動方向限制、錄音同意證據、automation 最小化輸入、AML 案件完全不呼叫
assistant、`contains_new_investment_judgment` 的硬性拒絕核定/送出、
`approved_low_risk_template` 僅限受控 policy service 且排除
complaint/refund/research_question/AML、allowed_actions 不重複對已結案案件
提供 resolve、不對草稿人提供 approve、本模組無退款 approve/execute 方法；
`test_m13_ui_contract.py` 驗三個畫面入口、八種 UI 狀態、未驗證案件隱藏契約/付款連結、
內部筆記分區與送達狀態不冒充已送達。

測試檔名加 `m13_` 前綴（例如 `test_m13_uat.py`）以避免與 M01 等其他模組在
pytest rootdir-relative 匯入模式下的 basename 衝突；跨模組共用的
`case_body`/`create_case`/`draft_body`/`receive_receipt` 等輔助函式改用
`from tests.modules.service_cases.conftest import ...` 完整路徑匯入，取代原本
會撞名的 `from conftest import ...`。

## Reopen 修復證據（候選 `62d914bddbba43d1eab5b565c9e584828e13791c` → 本候選）

Reviewer `Antigravity` 的完整 review report：
`/home/hsinping_hung_cctech_support_com/.gemini/antigravity-cli/brain/729bc1e2-ca0a-4ce4-b561-8d86176caf37/m13-review-62d914b.md`。

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| F1 Critical：`dispatch.status="retry"` 違反 OpenAPI/CHECK | `workers/tasks/service_cases/tasks.py` `ResponseDispatchSender._fail`（新增 `retry_status` 參數）、`_lease`（篩選改 `{"queued","unknown"}`）；`domain.py` `DISPATCH_STATES` 本已正確，問題只在 tasks.py 寫入值 | 舊：`get_service_response()` 回 `"retry"`，Draft202012 驗證失敗。新：timeout 非終態轉 `queued`、unresolved unknown 轉 `unknown`，兩者皆在 `ServiceResponse.state` enum 內 | 新增 `test_response_dispatch_never_persists_an_invalid_retry_state`；`python3 -m pytest tests/modules/service_cases -q` exit 0（44 passed，含既有 `test_response_dispatch_worker_lease_bounded_retry_and_queries_unknown_before_resend` 不變） | 未新增獨立的 `unknown`→人工覆核 reconciliation 流程；`unknown` 仍在同一 lease 迴圈內，下次 lease 前才查 `provider.lookup`，與現有 worker 測試行為一致 |
| F2 Critical：`approved_low_risk_template` 繞過 maker-checker | `apps/api/src/modules/service_cases/service.py` `approve_service_response_draft`（新增 `_LOW_RISK_TEMPLATE_APPROVERS`/`_LOW_RISK_TEMPLATE_BLOCKED_CATEGORIES` 限制、`publication_reference_ids` 加 `require_uuid`） | 舊：drafter 以 `approval_mode="approved_low_risk_template"` 自核任意 case（含 complaint）成功 201。新：僅 `service_response_service` 角色可用，且 complaint/refund/research_question 與 `escalated_queue=="compliance"` 一律 Forbidden | 新增 `test_approved_low_risk_template_requires_policy_service_and_blocks_sensitive_categories`；同上 pytest 結果 | 無 |
| F3 Critical：缺 `longhao_platform` 整合、`/api/v1` 雙重 prefix | `apps/api/src/modules/service_cases/http.py` `create_fastapi_router`（移除 `APIRouter(prefix="/api/v1")`） | 舊：若掛載會變 `/api/v1/api/v1/...`。新：`router.prefix==""`，由 `longhao_platform/http.py:90` 的 `include_router(..., prefix="/api/v1")` 統一加一次 | 新增 `test_webhook_router_prefix_is_not_doubled`；`PYTHONPATH=apps/api/src python3 -m longhao_platform.main --check` exit 0，M13 仍為 `missing`/`MODULE_NOT_INTEGRATED`（與全部 14 模組一致） | **未新增 `plugin.py`**：`qa/test_platform_runtime.py::test_manifest_discovery_reports_missing_modules_without_breaking_startup` 斷言全部 14 模組狀態須為 `{"missing"}`；commit `3bac838`（M10 reopen）已明確以相同理由移除 M10 自己的 `plugin.py`，確認目前 repo 慣例是全模組一起延後整合，非 M13 單獨缺漏。已跑 `python3 -m pytest qa/test_platform_runtime.py -q` exit 0（11 passed）確認未破壞此斷言 |
| F4 High：`pytest tests/` collection 衝突 | `tests/modules/service_cases/` 四個檔案 `git mv` 成 `test_m13_*.py`；`from conftest import ...` 改 `from tests.modules.service_cases.conftest import ...`（含函式內 inline import） | 舊：`python3 -m pytest tests/ -q` exit 2（4 個 import file mismatch）。新：exit 0 | `python3 -m pytest tests/ -q` exit 0（73 passed，含 M01 等其他模組不受影響） | 未新增 `tests/__init__.py`／`tests/modules/__init__.py`（超出 M13 write_scope，且非必要：qualified import 已用 PEP 420 namespace package 解析） |
| F5 High：consumer 缺 `support.case_opened`、`new_id()` 重複呼叫、assignment state 誤寫 | `workers/tasks/service_cases/consumer.py` `_CONTRACTS` 加 `support.case_opened`；`_apply` 的 `publication.withdrawn` 分支改單次 `new_id()`；`ownership.assignment_changed` 分支依 state 清空/忽略/寫入 | 舊：consume 自家 `support.case_opened` 丟 `ValidationError`；`publication.withdrawn` 寫入的 dict key 與 `SlaEvent.id` 不同；`released`/`superseded` 都被當 `active` 覆寫。新：三者皆修正 | 新增 `test_consumer_accepts_its_own_self_produced_case_opened_event`、`test_consumer_assignment_state_clears_or_ignores_instead_of_blind_overwrite`、`test_consumer_publication_withdrawn_sla_event_id_matches_dict_key`；同一 pytest 結果 | 無 |
| F6 High：`_case_actions`/`_draft_actions` 與 UI 送出按鈕不可達 | `service.py` `_case_actions`（加 `send_service_response`；`resolve_service_case` 排除條件加 `resolved`）、`_draft_actions`（排除 drafter 自己，除非持有 `service_response_service` 角色）；`AppealRefundPanel.tsx` 送出按鈕移出 `{model.response && ...}` 區塊 | 舊：`_case_actions` 永不含 `send_service_response`；`resolved` 案件仍顯示 `resolve_service_case`；`_draft_actions` 對 drafter 顯示 `approve`；UI 首次送出按鈕不可見。新：四者皆修正 | 新增 `test_case_allowed_actions_offer_send_and_never_offer_resolve_twice`、`test_draft_allowed_actions_never_offer_approve_to_the_drafter`；`test_ui_contract.py` 既有字串斷言不變；同一 pytest 結果 | TSX 變更未跑 `tsc -b`／browser 互動測試：`apps/admin/node_modules` 在本 worktree 不存在、且 VM 限制禁止啟動 dev server／Playwright；需仰賴 hosted CI 的 `contracts-and-documentation`/`database-runtime-and-isolation` job 驗證 build |
| F7(a) Medium：`requires_human` 草稿違反 baseline CHECK | `service.py` `draft_service_response`：requires_human 分支改存 placeholder evidence asset 並填 `content_asset_id`/`content_sha256` | 舊：`ResponseDraft(status="requires_human", content_asset_id=None)` 違反 `0001_domains.sql` CHECK。新：`content_asset_id` 必填 | 於既有 `test_uat_m13_005_investment_question_routes_to_analyst_not_adhoc_advice` 加入 `stored_draft.content_asset_id is not None` 斷言；同一 pytest 結果 | 未跑正式 PG CHECK（非 superuser RLS 執行期）；已用 standalone PostgreSQL 16 套用 `database/proposals/M13/001_service_cases.sql` 確認 DDL/CHECK 語法相容（見下） |
| F7(b) Medium：webhook Idempotency-Key/Timestamp/Nonce/signature 未驗證 | `service.py` `receive_service_response_receipt` 加 `_KEY_RE`/`_WEBHOOK_TS_RE`/`_WEBHOOK_NONCE_RE`/±300s skew/`integration_keys.secret`/HMAC-SHA256 比對/nonce 重放拒絕；`ports.py` 新增 `IntegrationKeyPort`/`FakeIntegrationKeys`；`repository.py` `StoreState.webhook_nonces`；`http.py` 透傳 `raw_body` 並修正 `headers.get("integration-key-id")`→`"x-integration-key-id"`（原碼未加 `X-` 前綴，HTTP 層永遠讀不到此 header）；`database/proposals/M13/001_service_cases.sql` 新增 `support.webhook_nonce` 表 | 舊：僅檢查 `Integration-Key-Id` 非空字串，完全未驗證格式/時效/重放/簽章。新：六項缺失逐一修正並有獨立負向測試 | 新增 `test_receive_service_response_receipt_rejects_bad_webhook_headers`（bad key / bad timestamp / stale timestamp / bad nonce / bad signature / unknown integration key / nonce replay 七個子案例）；同一 pytest 結果；新表已用 standalone PostgreSQL 16 套用成功（`PASS database/proposals/M13/001_service_cases.sql`） | 未接 production HSM/KMS 金鑰管理；`FakeIntegrationKeys` 僅供測試，production 環境會被 `ServiceCaseService.__init__` 的 fake-adapter 守門擋下 |
| F7(c) Medium：`contract-changes.md` 誤稱 `request_refund` 不存在 | `database/proposals/M13/contract-changes.md` 改寫為 M14 cross-module port 邊界說明 | 舊：文件主張 `request_refund` 不存在於 `api/openapi.yaml`，建議 QA 刪除該 operationId。新：確認其存在於 M14（`POST /finance/refunds`，`x-allowed-roles` 含 `service_agent`），說明屬於 `NOT_CONNECTED` 的跨模組 port 邊界，不建議刪除 | `python3 -c "import yaml; ..."` 確認 `request_refund` 於 `api/openapi.yaml` 存在且 `x-module: M14`（見本次對話證據，非自動化測試） | 未修改 `qa/test-catalog.json`（超出 M13 write_scope，交 QA/integration steward 依文件建議調整） |

## Reopen 修復證據（候選 `600623a6a8b198c5c262803dbf25f1b8f09a3756` → 本候選）

Reviewer `Antigravity` 的完整 review report：
`/home/hsinping_hung_cctech_support_com/.gemini/antigravity-cli/brain/709e102c-4926-4680-adc0-e80685dcdccc/m13-review-600623a.md`。

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| F8 High：re-lease `status="unknown"` 時未先 `lookup()` 就直接 `send()`，重複發送客戶訊息 | `workers/tasks/service_cases/tasks.py` `ResponseDispatchSender.run_once`：在 `try: self.provider.send(...)` 之前加入 `dispatch.status == "unknown"` 分支，新增 `_latest_unknown_provider_ref()` 查出該 `(tenant_id, dispatch_id)` 最新 `outcome="unknown"` 的 `ResponseAttempt.provider_request_id`，呼叫 `provider.lookup()`；`"accepted"` 則直接 `_complete()` 並 `continue`（跳過 `send()`），僅 `"not_found"` 才進入既有 `send()` 路徑 | 舊：Run 1 `send()` 丟 `UnknownExternalResult(ref1)` → `lookup(ref1)=="not_found"` → `status="unknown"`；provider 之後非同步 accept `ref1`；Run 2 對 `status="unknown"` 的 dispatch 直接再呼叫一次 `send()`（`sends=2, lookups=1`），重複送出客戶訊息。新：Run 2 改為先 `lookup(ref1)`，發現 `"accepted"` 後直接 `_complete()`，全程 `sends=1, lookups=2`，不重送 | 新增 `test_response_dispatch_worker_does_not_resend_after_delayed_provider_acceptance`（monkeypatch `provider.send`/`provider.lookup` 計數，手動把 `provider.sent[pending_ref]` 設為已 accept 模擬非同步到達）；對修復前程式碼人工移除新增分支重跑該測試確認 `FAILED`（`assert 2 == 1`，重現 F8），還原分支後重跑確認 `PASSED`；`python3 -m pytest tests/modules/service_cases -q` exit 0（45 passed）；`python3 -m pytest tests/ -q` exit 0（74 passed，整個 repo） | 無。(Non-blocking nit 已處理：`database/proposals/M13/001_service_cases.sql:134-135` 註解 `five`/`nine` 已修正為 `six`/`ten`，與實際 6 個 evidentiary 表、10 個 support.* RLS 表一致，純文件註解無需額外測試) |

### 本輪整體回歸（F8 修復後）

- `python3 -m pytest tests/modules/service_cases -q`：exit 0，45 passed（44 既有 + 1 新增）。
- `python3 -m pytest tests/ -q`：exit 0，74 passed（整個 repo，含 M01）。
- `python3 scripts/validate_contracts.py`：`status: passed`，142 ops / 190 schemas / 47 events（worker-only 修復，未變更契約）。
- `python3 scripts/validate_docs.py` / `python3 scripts/validate_sql.py` / `python3 scripts/check_public_repository.py`：全部 PASS。
- `git diff --check HEAD`：無空白字元錯誤。
- `python3 -m pytest qa/test_platform_runtime.py -q`：exit 0，11 passed。
- **NOT_RUN**：`apps/admin` 的 `tsc -b`/`vite build`（本 worktree 無 `node_modules`，VM 限制禁止安裝/啟動開發伺服器驗證 UI）；standalone PostgreSQL DDL 重新套用（本輪僅改一行 SQL 註解，無結構變更，沿用前輪已驗證結果）；PostgreSQL 非 superuser RLS 執行期測試；browser/Playwright 互動驗證。三者皆仰賴既有授權的 hosted CI workflow 對本候選 SHA 重新執行。

## UX5-SERVICE-DEV：Codex 第三輪 reopen 6 項 P1 逐項修復（候選 `57478e1` → 本候選）

本卡原卡為 UX5-SERVICE；本輪只做可獨立驗證的開發，不代行外部操作、不改原卡候選。Codex 三輪
retry 完整文字見 `ai-status.json` 的 `UX5-SERVICE-DEV.worker_outcomes` 對應條目（machine truth，
不複製到本檔）。通知證據（第 1 項）已連續 3 輪未消除；依 AI_COLLABORATION_GUIDE.md §0.7，本輪
先核對 Codex 給出的候選 SHA／重現步驟／實際呼叫路徑，再修正。

| Finding（Codex 第三輪 reopen 編號） | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| #1 通知證據（連 3 輪）：UI 對每次結案一律自造 `/interactions`，對只有 `resolve_service_case`（無 `add_case_interaction`）的專責角色（如 compliance_reviewer）會 403，阻擋合法結案 | `apps/admin/src/screens/operations.tsx` `resolve()` 新增 `canLogNotice`（`isAllowed(..., "add_case_interaction")`）分流：可記錄則維持原流程；不可記錄則改引用 `handoff_context_asset_id`（specialist 視角既有欄位）；兩者皆無則明確錯誤訊息並不送出任何請求。後端 `_notice_evidence_block`／`_case_notice_candidates`（`service.py:1662-1713`）維持既有「有候選才比對」設計 —— `qa/test_ux_v4_service.py::test_complaint_opener_cannot_assign_self_or_close_before_independent_review` 與 `tests/modules/service_cases/test_m13_uat.py` 多筆既有案例皆依賴此行為（REVIEWER 在零歷程下引用一般證據結案），不在本卡 write_scope 內的 `qa/test_ux_v4_service.py` 不得破壞，故此為行為邊界而非本輪缺陷 | 舊：`ux5-closure-evidence.test.mjs` 固定 `allowed_actions` 不含 `add_case_interaction` 的情境下 click 結案會打 `/interactions` 導致 403（未覆蓋於舊測試，為本輪新增重現）。新：`add_case_interaction` 可用時維持原行為；不可用但有 `handoff_context_asset_id` 時改引用該證據且不打 `/interactions`；兩者皆無時阻擋並顯示「無法記錄客戶聯繫證據」 | `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` → exit 0，14 passed（新增 2：`resolve cites the case's own handoff evidence...`／`resolve is blocked with a clear message...`，置換原 Node:301-318 周邊正例）；`node --test apps/admin/tests/*.test.mjs` → exit 0，99 passed 無回歸；`npm run build`／`tsc -b` 通過 | dispatch 本身的 `content_asset_id` 仍未經契約暴露（同前輪已知限制），故 service_agent 分支維持既有「記錄真實 outbound interaction」設計；未重新設計結案與通知的原子性（記錄與結案仍是兩次獨立呼叫，失敗時前者副作用不回滾，與前兩輪已接受設計一致） |
| #2 必要義務：`_pending_refund_block`／`_unknown_technical_result_block` 只認案件本身 `category`，未看實際轉交的佇列，且未限制處理結果須晚於本次轉交 | `service.py` `_pending_refund_block`（加 `case.escalated_queue == "finance"`）、`_unknown_technical_result_block`（加 `case.escalated_queue == "technical"`，新增 `_case_queue_escalated_at` 以該佇列最近一次 `escalated` SLA 事件時間為界，只認轉交之後的 dispatch） | 舊：`access` 轉 `technical`／`billing` 轉 `finance` 皆可在無結果下直接結案；技術案若轉交前已有處理過的 dispatch，轉交後不送新回覆也能結案。新：兩類皆正確擋下 `technical_result_pending`／`refund_outcome_pending`；轉交後有新處理結果即恢復正例 | `test_resolve_blocked_for_access_case_escalated_to_technical_with_no_dispatch`、`test_resolve_blocked_for_billing_case_escalated_to_finance_with_no_refund_linked`、`test_resolve_blocked_when_the_only_processed_dispatch_predates_the_technical_escalation`、`test_resolve_allowed_for_access_case_once_a_response_is_processed_after_the_escalation`；`python3 -B -m pytest tests/modules/service_cases qa/test_ux_v4_service.py -q` → exit 0，90 passed | 無 |
| #3 退款歸屬：`workers/tasks/service_cases/consumer.py` 的 `finance.refund_confirmed` 只用共用 `contract_id` 比對，同契約下另一案件的確認退款會覆寫前案已連結退款 | `consumer.py` `_apply` 的 `finance.refund_confirmed` 分支改同時比對 `case.payment_id == payload["original_payment_id"]`，且只在 `case.linked_refund_id` 為 `None` 或等於本次 `refund_id` 時才寫入（不可置換，呼應 `_pending_refund_block` 同一原則） | 舊：同契約兩案件（不同 `payment_id`）皆被同一事件覆寫為同一 `refund_id`。新：各自依自己的 `payment_id` 正確歸屬，互不覆寫 | `test_consumer_refund_confirmation_matches_by_originating_payment_not_just_shared_contract`；同上 pytest 結果 | 未新增 `qa/test_ux_v4_service.py` 層級的端對端事件匯入回歸（該檔不在 write_scope）；`test_m13_contract_worker_http.py` 既有 `test_consumer_deduplicates_checks_hash_and_recovers_sequence_gap` 因測試案件未設 `payment_id` 本就不受影響，已跑過確認無回歸 |
| #4 原筆恢復：webhook 回執從未清除 `last_error_code`，即使回執確實對應到該筆被 dead-letter 的 attempt，`unknown` 阻擋永久卡住 | `service.py` `receive_service_response_receipt.mutate`：套用回執後，比對 `provider_message_ref` 是否等於該 dispatch 任一筆 `response_attempts.provider_request_id`，是則清除 `dispatch.last_error_code`；無關回執（不比對到任何既有 attempt）不清除 | 舊：`ResponseDispatchSender` dead-letter 後，即使 webhook 送達回執對應同一 attempt，`last_error_code` 仍為 `provider_unknown`，`resolve` 永遠 409。新：對應到位後清除，`resolve` 恢復；不相關回執仍擋 | `test_resolve_allowed_after_a_delayed_receipt_matches_the_dead_lettered_attempt`、`test_resolve_stays_blocked_when_the_receipt_does_not_match_the_dead_lettered_attempt`；同上 pytest 結果 | 無 |
| #5 結案類型與重開：(a) `customer_no_response` 用 `>` 比對送達與回覆時間，同一時間戳回覆視為「未回覆」；(b) 送達/回覆未限定本輪（重開後沿用前輪送達結果）；(c) `customer_rejected` 完全未驗證；(d) `reopen_service_case` 驗證 `note`／`evidence_asset_ids` 後即丟棄，只留 `reason_code` | `service.py` `_resolution_claim_block`：送達列表加 `row.created_at >= round_start`、回覆比對改 `>=`、新增 `customer_rejected` 分支（要求本輪至少一筆 inbound interaction，否則 `customer_rejected_unsupported`）；`reopen_service_case` 將驗證後的 `note`／`evidence_ids` 寫入新建的 `SlaEvent`；`domain.py` `SlaEvent` 新增 `note`／`evidence_asset_ids` 欄位（純內部 dataclass，無對應 migration 契約異動） | 舊：同時間戳回覆、前輪送達皆可誤配 `customer_no_response`；`customer_rejected` 零驗證即可存；重開證據驗證後消失。新：四者皆修正，皆有正反例 | `test_resolve_rejects_customer_no_response_when_the_reply_has_the_same_timestamp_as_delivery`、`test_resolve_rejects_customer_no_response_when_the_delivered_response_predates_the_reopen`、`test_resolve_rejects_customer_rejected_without_any_logged_customer_response`、`test_resolve_allowed_for_customer_rejected_once_the_customer_actually_responded`、`test_reopen_persists_note_and_evidence_asset_ids_for_the_reopen_reason`；同上 pytest 結果 | `note`／`evidence_asset_ids` 目前只存於 in-memory `SlaEvent`，未透過任何既有 API 回傳給前端查詢（`reopen_service_case` 回應仍是案件本身，`SlaEvent` 無對外 `to_api`），需要曝露查詢需擴充契約，超出本卡 write_scope，交 Supervisor 核定後續範圍 |
| #6 畫面狀態：412 衝突時結案／重開按鈕仍可送出；重載後沿用舊表單內容；成功後表單未清空；仍待退款／技術結果的提示一律依 `category` 猜測，未區分實際為 `response_outcome_unknown` | `CaseDetail.tsx`：`isConflicted = state.kind === "conflict"` 納入 `resolveAllowed`/`reopenAllowed` 計算；`useEffect` 依案件 `version` 變動重置四個表單欄位（涵蓋成功後與衝突重載後）；`resolveBlockedReason` 新增先檢查 `model.responses.items` 是否有 `state === "unknown"`，有則回報實際原因而非猜測退款/技術 | 舊：412 時按鈕仍啟用；重開成功後舊結案類型殘留且按鈕仍啟用；`unknown` 回覆結果仍顯示「仍待退款結果」。新：三者皆修正 | `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` 14 passed；`node --test apps/admin/tests/*.test.mjs` 99 passed；`tsc -b`/`npm run build` 通過 | 未新增 jsdom 回歸專測「412 重載後表單清空」與「unknown 回覆訊息文案」（既有 14 個 mjs 案例皆通過、無回歸，但本輪未逐條新增對應正向斷言；如需逐項驗證請 Supervisor 核定後續範圍） |

### 本輪整體回歸

- `python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py -q`：exit 0，90 passed（78 既有 + 12 新增）。
- `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs`：exit 0，14 passed（12 既有 + 2 新增；本 worktree 首次 `npm install` 以執行此檔，見下）。
- `node --test apps/admin/tests/*.test.mjs`：exit 0，99 passed，無回歸。
- `cd apps/admin && npm run build`（內含 `tsc -b`）：通過（僅既有 chunk-size 警告）。
- 未變更 `api/openapi.yaml`、`events/schemas/*`、`database/migrations/*`；`domain.py` 新增欄位僅限 in-memory dataclass。
- 未跑 PG、真實 finance_control/messaging provider、完整瀏覽器驗收；外部接線、成本與日程仍由 UX5-SERVICE 原卡續接。
- 本 worktree 先前無 `node_modules`（全新 isolated worktree），本輪執行 `cd apps/admin && npm install` 後才能跑 JS 測試與 build；未違反 VM 限制（僅安裝依賴，未啟動 dev server/browser）。

## UX5-SERVICE-DEV：Codex 四審 reopen 6 項 P1 逐項修復（候選 `3358bdc` → 本候選）

Codex 四審（PR #133）base `21bf0a7973a4a4094f1e2abc85286636cc6a2804`，前輪候選
`57478e16100960eb2464d1c113591fd2c5b5cb49`（三審），本輪基線候選
`3358bdc48dd022ca4cf8ccc71a1db800840f66b1`。四審完整文字見 `ai-status.json` 的
`UX5-SERVICE-DEV.worker_outcomes` 對應條目（machine truth，不複製到本檔）。
依 §0.7「相鄰重現」標記，#1（通知與專責版本）、#3（退款歸屬）、#6（操作狀態）在三審
與四審兩個相鄰獨立 review 都未消除。本輪依序核對四審給出的候選 SHA／重現步驟／實際呼叫
路徑後逐項修正；#2／#4 為新一輪具體重現（非單純重列前輪已修項），一併修正並補回歸。

| Finding（Codex 四審 reopen 編號） | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| #1 通知與專責版本（連 2 輪相鄰重現）：(a) UI 在記錄通知互動「之前」就呼叫 `resolve_service_case`，若 resolve 因業務規則被拒（如 `customer_no_response_unsupported`），已送出的互動仍留存於案件歷程，客戶可見但案件從未真正結案（違反「拒絕不寫歷程」）；(b) 無 `add_case_interaction` 的專責角色分支（引用 `handoff_context_asset_id`）送出的 If-Match 誤用 `目前版本+1`（沿用需要先記互動時的版本推算），實際未記互動時應仍為目前版本，會造成不必要的 412 | `apps/admin/src/screens/operations.tsx` `resolve()`：改為先建立（或沿用快取）證據資產，直接以**目前顯示版本**呼叫 `resolveCase`；只有在 resolve 實際成功後，才（best-effort，失敗不影響結案結果）呼叫 `addInteraction` 把該證據記錄進案件歷程；移除無條件 `version+1` 的 If-Match 推算，兩分支皆用同一顯示版本 | 舊：`customer_no_response` 類結案被業務規則拒絕（422）後，自造的「已回覆客戶」互動仍留在歷程（MEMBER 可見）；specialist 分支送出 If-Match 版本+1 會對正確版本的案件誤觸 412（舊 Node 測試未驗證 resolve 是否真的成功，未能發現）。新：業務規則拒絕時零互動寫入；specialist 分支以目前顯示版本送出並確認實際以 200 resolved 收尾 | `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` → exit 0，15 passed（新增／改寫：`resolve rejected by a business rule...leaves no notice interaction behind`、`resolve logs...only after resolve succeeds`（含請求順序斷言 notice 必須晚於 resolve）、`resolve cites the case's own handoff evidence...using the version actually displayed`（新增 If-Match／最終狀態斷言）、412 衝突測試改為驗證零互動寫入、重試測試改為模擬 resolve 本身暫時失敗並驗證證據資產與 Idempotency-Key 皆重用）；`node --test apps/admin/tests/*.test.mjs` → exit 0，99 passed 無回歸；`npm run build`/`tsc -b` 通過 | 後端 `_notice_evidence_block`「零候選即不比對」的既有設計邊界（REVIEWER 零歷程引用交接證據結案，`qa/test_ux_v4_service.py` 既有 precedent，不在 write_scope）維持三審決議不變，未重新設計；UI 仍未新增「優先引用本案本輪已存在之送達/互動證據」的額外比對（本輪 repro 的 dispatch=0 情境下不受影響），如需涵蓋留待後續排程 |
| #2 必要工作：`_pending_refund_block`／`_unknown_technical_result_block` 只看案件**目前** `escalated_queue`；案件轉交 finance/technical 後，若再次轉交到 `service_supervisor` 等其他佇列，原必要結果的阻擋會被清空（即使從未產生結果） | `service.py` 新增 `_case_ever_escalated_to(state, case, queue)`：核對本輪（`_case_round_start` 之後）是否曾經轉交過該佇列的 `escalated` SLA 事件，不看目前佇列；`_pending_refund_block`／`_unknown_technical_result_block` 的 category 判斷改用此函式取代 `case.escalated_queue == "..."` | 舊：access 案轉交 technical → 擋下（正確）；再轉交 `service_supervisor` → `resolve_service_case` 又恢復可用，無任何處理結果即可 200 結案。新：再轉交後仍正確擋下 `technical_result_pending` | `test_resolve_stays_blocked_after_the_case_is_re_escalated_to_a_different_queue`；`python3 -B -m pytest tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py -q` → exit 0，103 passed | 無 |
| #3 退款（連 2 輪相鄰重現）：(a) `resolve_service_case` 首次連結退款時只核對 port 回報的 `status`，未核對該退款本身的契約／原款歸屬，不同案件（不同客戶／契約／原款）可連到同一筆退款；(b) 案件已由 consumer 連結退款後，若 resolve 請求省略 `linked_refund_id`，`CaseResolution.linked_refund_id` 會被存成 `null`，遺失已核驗的關聯 | `ports.py` `RefundOutcomePort`／`FakeRefundOutcomes` 新增唯讀 `owner(tenant_id, refund_id) -> (contract_id, payment_id) | None`（測試用 `link()` 登錄）；`service.py` `_pending_refund_block` 首次連結時核對 `case.contract_id`／`case.payment_id` 與 port 回報的 owner 是否一致，不一致則 `refund_ownership_mismatch`；`resolve_service_case` 改用 `effective_refund_id = linked_refund_id or case.linked_refund_id` 建立 `CaseResolution`／更新 `case.linked_refund_id`，不再因請求省略欄位而遺失既有關聯 | 舊：案件 B（不同契約／原款）可用案件 A 的已確認退款 ID 結案成功；省略 `linked_refund_id` 的請求使已連結退款的案件之 `CaseResolution.linked_refund_id` 變 `null`。新：歸屬不符擋下 `refund_ownership_mismatch`；省略欄位時正確保留案件既有關聯 | `test_resolve_blocked_when_the_cited_refund_belongs_to_a_different_case`、`test_resolve_keeps_the_case_s_own_linked_refund_when_the_request_omits_it`；同上 pytest 結果 | `owner()` 僅在案件本身同時具備 `contract_id`／`payment_id` 時核對（與 `consumer.py` 既有歸屬比對條件一致）；未登錄 owner 資訊時維持既有行為（不強制阻擋），對應正式 adapter 尚未串接 finance_control 時的保守預設，交 Supervisor 核定是否需改為預設阻擋 |
| #4 回執：一筆對不上任何 attempt 的「無關回執」（錯誤 `provider_message_ref`）仍會透過 `_apply_receipt` 更動 `dispatch.status`（如誤報 `delivered`）；雖然 `last_error_code` 不會被清除（仍正確擋住結案），但之後一筆**正確**對應到該 dead-letter attempt 的回執（如真實 `failed`）送達時，因 `_apply_receipt` 的「不可從 delivered 降級」規則，該真實結果會被先前無關回執誤留下的 `delivered` 狀態蓋住，造成解除阻擋後仍可能誤存 `customer_no_response` | `service.py` `receive_service_response_receipt.mutate`：計算該 dispatch 是否已有任何 worker attempt（`case_attempts`）與本次回執是否對到其中之一（`ref_matches_attempt`）；只有在「從未有 attempt（沒有可比對對象，維持舊行為）」或「對到正確 attempt」時才呼叫 `_apply_receipt` 更動狀態；`last_error_code` 清除邏輯不變（仍只認比對到的回執） | 舊：無關回執先誤報 `delivered`，之後正確回執報 `failed` 被忽略，`dispatch.status` 停留 `delivered`，可誤存 `customer_no_response`。新：無關回執不再更動狀態；正確回執報 `failed` 後 `dispatch.status` 正確變 `failed`，`customer_no_response` 仍被拒絕（`customer_no_response_unsupported`），但案件本身可用其他結案類型正常結案 | `test_resolve_does_not_treat_the_dispatch_as_delivered_once_a_later_matching_receipt_reports_failure`；同上 pytest 結果 | 無 |
| #5 類型與重開：本輪未再動；§0.7 未將 #5 列入本輪相鄰重現，三審已修復的 `customer_no_response`/`customer_rejected`/reopen note 持久化維持不變。四審新提及的「引用另一筆（失敗）回覆草稿卻借用同案另一筆（送達）回覆滿足 `customer_no_response`」與「reopen 與前輪送達同一時刻（FixedClock 不前進）的邊界」兩點，涉及是否需要把 `customer_no_response` 的送達檢查與**被引用的那筆**證據本身綁定、以及同一時間戳事件排序的更大範圍設計（影響既有多筆正例，風險與本卡其餘項目不對等），本輪未動，留待 Supervisor 核定範圍後續接 | 無變更 | 不適用 | 不適用 | 需 Supervisor 核定「同案多筆回覆時 `customer_no_response` 應綁定哪一筆證據」與「同一時間戳事件排序」兩項的設計範圍，避免影響既有已驗證的三審正反例 |
| #6 操作狀態（連 2 輪相鄰重現）：延遲的 `attachSyntheticEvidence`/`addInteraction` 連點兩次可能在快取尚未寫入前就並發觸發兩次證據建立，以同一 Idempotency-Key 送出內容不同的請求（`idempotency_conflict`） | `operations.tsx` `act()` 新增 `actionInFlight`（`useRef`）互斥鎖：任何一個動作（escalate／resolve／reopen／draft）執行中時，忽略後續點擊，直到前一次 `run()` 完成（成功或失敗）才釋放 | 舊：理論上可並發觸發兩次 `attachSyntheticEvidence`，造成同鍵異文；新：同一時間只有一個動作在飛行中，第二次點擊在動作完成前直接被忽略 | 同 #1 的 Node 回歸（`actionInFlight` 覆蓋於既有全部 resolve/reopen/retry 測試中，15 passed 無回歸） | `onReopen` 回傳 `503`／`DEPENDENCY_OUTCOME_UNKNOWN_QUERY_FIRST` 風格錯誤後「應先查詢相依結果再重試」一節：`reopen_service_case` 目前未定義任何依賴結果查詢的錯誤碼（非本卡既有路徑可重現的具體缺陷），本輪未新增假設性邏輯；若此為未來新增需求，需先在正式契約／流程中定義該錯誤碼與查詢步驟，超出本輪可驗證範圍 |

### 本輪整體回歸

- `python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py -q`：exit 0，103 passed（90 既有 + 4 新增 `test_ux5_closure_evidence.py` + 9 `test_ui_registry.py` 本就涵蓋於既有基線）。
- `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs`：exit 0，15 passed（14 既有，其中 5 筆因行為變更改寫斷言 + 1 筆新增）。
- `node --test apps/admin/tests/*.test.mjs`：exit 0，99 passed，無回歸。
- `cd apps/admin && npm run build`（內含 `tsc -b`）：通過（僅既有 chunk-size 警告）。
- `git diff --check`：無空白字元錯誤。
- 未變更 `api/openapi.yaml`、`events/schemas/*`、`database/migrations/*`；`ports.py` 新增 `owner()` 為既有 `RefundOutcomePort` protocol 的新增方法（module-internal port，非公開 HTTP 契約）。
- 本 worktree 先前無 `node_modules`，本輪沿用上一輪已建立的安裝結果執行 JS 測試與 build；未啟動 dev server／browser，未違反 VM 限制。
- 未跑 PG、真實 finance_control/messaging provider、完整瀏覽器驗收；外部接線、成本與日程仍由 UX5-SERVICE 原卡續接。
- #5 與 #6 的「依賴結果查詢重試」子項維持未解，已在上表「未驗項與具體限制」逐項說明原因與待核定範圍，非聲稱已全部修復。

## UX5-SERVICE-DEV：Codex 五審 reopen 6 項 P1（候選 `0f7f025f` → 本輪，部分修復）

Codex 五審（PR #133）merge-base(origin/dev) `b0916bc4386994337d701b884f18cc14f3e58913`，前輪候選
（四審）`3358bdc48dd022ca4cf8ccc71a1db800840f66b1`，本輪基線候選
`0f7f025f1842c462b89dce6ac9285cb94fd0cf9e`。五審完整文字見 `ai-status.json` 的
`UX5-SERVICE-DEV.worker_outcomes` 對應條目（machine truth，不複製到本檔）。
依 §0.7，六項本輪皆有相鄰重現；Claude2 接手後只完成 #2 一子項與 #3 兩子項的可獨立驗證修復，
其餘維持未解並在下方逐項記錄原因，**未達「六類均通過」門檻，本輪不提交新候選**，以
`ai-status.sh progress` 記錄供原 owner／Supervisor 續接。

| Finding（Codex 五審編號） | 本輪結果 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- | --- |
| #3 退款歸屬子項 (a)(b)：案件缺 `contract_id`/`payment_id` 時 ownership 檢查整段跳過（`case.contract_id and case.payment_id` 為假即不比對）；ownership 只比對 `(contract_id, payment_id)`，不同客戶共用相同契約/原款字串時仍可連結 | 已修復 | `ports.py` `RefundOutcomePort.owner`/`FakeRefundOutcomes.owner`/`.link()` 回傳改為三元組 `(customer_id, contract_id, payment_id)`；`service.py` `_pending_refund_block` 移除 `case.contract_id and case.payment_id` 前置條件（只要 `case.linked_refund_id is None` 就呼叫 `owner()`），比對改用三元組 | 舊：案件完全無 `contract_id`/`payment_id` 時，即使 port 回報該退款已知歸屬（不同客戶/契約/原款），仍 200 成功連結；不同客戶但共用同一組 `contract_id`/`payment_id` 字串亦可互相連結。新：兩者皆擋 `refund_ownership_mismatch` | 新增 `test_resolve_blocked_when_the_case_has_no_contract_or_payment_to_compare_against_a_known_owned_refund`、`test_resolve_blocked_when_the_cited_refund_belongs_to_a_different_customer_despite_shared_contract_and_payment`（並更新既有 `test_resolve_blocked_when_the_cited_refund_belongs_to_a_different_case` 的 `link()` 呼叫簽章）；`python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py -q` → exit 0，107 passed（103 既有 + 4 新增，含 #2 兩筆） | `workers/tasks/service_cases/consumer.py` 的 `finance.refund_confirmed` 事件 payload（`events/schemas/finance.refund_confirmed.v1.schema.json`，非本卡 write_scope）本身不含 `customer_id`，consumer 自動連結路徑仍只能比對 contract/payment，無法比對 customer；manual resolve 路徑（本次修復對象）已可比對 customer。兩不同客戶但共用 contract_id/payment_id 字串、經由事件自動連結（而非手動 resolve 引用）仍可能發生，需擴充事件契約才能在 consumer 端補齊，超出本卡 write_scope，交 Supervisor 核定 |
| #2 必要技術結果子項：`_DISPATCH_PROCESSED_STATES` 含 `"accepted"`（provider 僅確認進入送出佇列，未確認送達）與 `"failed"`（確認失敗，非已處理之回覆），兩者皆被當作技術佇列「必要結果」已滿足，導致僅有 accepted 或僅有 failed 的 dispatch 仍可讓技術案以 `resolved`/`repair_confirmed` 結案 | 已修復 | `service.py` `_DISPATCH_PROCESSED_STATES` 由 `{"accepted","sent","delivered","failed"}` 收斂為 `{"sent","delivered"}`（同時套用於 `_unknown_technical_result_block` 與 `_case_notice_candidates` 兩處既有呼叫點，兩者語意一致：皆要求「實際送達或已送出」才算本輪真正交付） | 舊：技術案唯一 dispatch 僅 `accepted` 或僅 `failed`（無 `sent`/`delivered`）即可 200 結案。新：兩者皆擋 `technical_result_pending` | 新增 `test_resolve_blocked_for_technical_case_whose_only_dispatch_was_merely_accepted`、`test_resolve_blocked_for_technical_case_whose_only_dispatch_confirmed_failed`；同上 pytest 結果 | 本輪只收斂「什麼狀態才算已處理」；#2 另兩子項（`billing→finance/invoice_copy_only` 不應一律要求退款；轉交後已有 `accepted`/`failed` 舊結果但未再補送時「確認後恢復」的時序）未動，見下方未解項 |
| #1 通知證據（連 5 輪未消除）：空歷程時 `_notice_evidence_block` 的候選集為空即完全不比對（任何既有 asset 皆可引用），UI 的 service_agent 分支以摘要文字自造資產、specialist 分支引用 `handoff_context_asset_id`，兩者在首次 resolve 當下皆屬「零候選」情境而被無條件放行 | 未解（已定位，需 Supervisor 核定範圍） | 不適用 | 不適用 | 不適用 | 嘗試收斂「零候選即跳過」為「僅允許引用 `case.escalation_evidence_asset_id`」後，以 `tests/modules/service_cases/test_m13_uat.py`（010/011/012）、`test_m13_contract_worker_http.py`（producer envelope 測試）、`test_m13_security_automation.py`（`test_case_allowed_actions_offer_send_and_never_offer_resolve_twice`）及本卡自身 `test_ux5_closure_evidence.py`（`test_reopen_continues_the_same_case_row_and_replays_on_retry`、`test_resolve_retried_with_the_same_key_and_body_after_a_lost_response_writes_only_once`、`test_resolve_blocked_when_resolve_reuses_a_previous_round_s_notice_evidence` 等）實測，皆依賴「未升級／未記錄任何互動的一般案件仍可用任一既有 asset 結案」此既有基線行為，非僅 qa 測試的 REVIEWER 情境。admin UI 側（`operations.tsx`/`CaseDetail.tsx`）目前也沒有任何「記錄客戶聯繫」的獨立操作入口（唯一寫入互動的路徑是 resolve 流程內部自動產生，且因 `customer_notice_evidence_id` 是 `resolve_service_case` 的必填欄位、`api/openapi.yaml` 不在 write_scope，resolve 與互動記錄無法合併成一次原子呼叫），要「不從摘要或交接自造」且同時保留「拒絕不寫歷程」需要：(a) 擴充公開契約讓 resolve 可原子性引用一次新互動，或 (b) 在 UI 新增獨立的「記錄客戶聯繫」表單並重寫上述全部既有測試的預期行為。兩者皆超出本卡目前 write_scope／單輪可驗證變更範圍，請 Supervisor 核定何者為正確方向（擴充契約 vs. UI 新互動入口 vs. 調整基線測試對「零候選」的既有假設），本輪未動以避免在未決設計下破壞既有已驗證的回歸 |
| #4 回執證據：無任何 worker attempt 的 dispatch（`case_attempts` 為空）收到任一 `provider_message_ref` 的回執仍會透過 `_apply_receipt` 直接套用（視為「無可比對對象，沿用舊行為」），可被無關 ref 的 `delivered` 回執直接推進投影 | 未解（write_scope 外部阻擋，已驗證） | 嘗試改為：`case_attempts` 為空時一律不套用（視同無關回執，僅記錄 receipt 本身，不動 `dispatch.status`/`last_error_code`） | 本機以 `pytest tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py` 重跑，改版後新增 6 項失敗：`test_m13_case_timeline.py::test_response_timeline_exposes_internal_workflow_but_only_sent_content_to_owner`、`test_m13_uat.py::test_uat_m13_004_draft_requires_approval_before_send_and_tracks_real_status`，以及本卡 `test_ux5_closure_evidence.py` 三筆（`test_resolve_allowed_for_technical_case_once_a_response_is_processed`／`test_resolve_allowed_for_access_case_once_a_response_is_processed_after_the_escalation`／`test_resolve_allowed_once_response_was_delivered_with_no_customer_reply`）及 #5 的 `test_resolve_rejects_customer_no_response_when_the_delivered_response_predates_the_reopen`，皆因既有測試在呼叫 `send_service_response` 後「不先跑 `ResponseDispatchSender` worker」就直接 `receive_service_response_receipt` 一個任意字串當 `provider_message_ref`（刻意利用零 attempt 的既有「視同無可比對、沿用舊行為」分支模擬 provider 回執），屬既有測試慣用的模擬手法，非本卡缺陷 | 已改版本未保留（已還原為修復前狀態，確認 `git diff` 乾淨，重跑全套 107 passed）；`tests/modules/service_cases/test_m13_case_timeline.py` 不在本卡 write_scope，無法一併修正其呼叫方式 | 正確修法須同時把 `test_m13_case_timeline.py`（非 write_scope）、`test_m13_uat.py` 及本卡兩個既有測試檔的「直接送任意 ref 回執」改為先跑 `ResponseDispatchSender` 產生真實 attempt 再送對應 ref；因 `test_m13_case_timeline.py` 不在 write_scope 內，本輪無法安全收斂此分支，需 Supervisor 核定擴充 write_scope 或改以其他方式（如改走 `dispatch.provider_message_ref` 比對）後再處理 |
| #5／#6：拒絕、無回覆與重開證據可查性；畫面版本比較與未知查原筆 | 未解（維持四審/五審已知限制） | 不適用 | 不適用 | 不適用 | 同四審章節已記錄之限制：`SlaEvent.note`/`evidence_asset_ids` 無對外查詢契約；`customer_no_response`/`customer_rejected` 的送達/回覆證據綁定與同時間戳排序屬更大範圍設計，需與 #1 一併由 Supervisor 核定範圍後再動，避免在未決設計下重複回歸既有正反例 |

### 本輪整體回歸（僅 #2／#3 子項修復）

- `source /tmp/claude2-ux5-service-dev-venv/bin/activate && PYTHONPATH=apps/api/src:. python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py -q`：exit 0，**107 passed**（103 既有 + 4 新增：#3 兩筆、#2 兩筆）。本 worktree 的共用 `.venv` 缺 `httpx` 等宣告依賴，已另建 `/tmp/claude2-ux5-service-dev-venv` 依 `apps/api/pyproject.toml` 安裝後執行，未修改共用 `.venv`。
- `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs`：exit 0，15 passed，無變動（本輪未改任何 TSX/TS 檔）。
- `node --test apps/admin/tests/*.test.mjs`：exit 0，99 passed，無回歸（本 worktree 原 `node_modules` 缺 `jsdom` 等套件，先 `npm install` 補齊後才能執行）。
- `cd apps/admin && npm run build`（`tsc -b && vite build`）：通過（僅既有 chunk-size 警告）。
- `git diff --check`：無空白字元錯誤。
- 未變更 `api/openapi.yaml`、`events/schemas/*`、`database/migrations/*`、任何 TSX/TS 檔；`ports.py` 的 `owner()` 簽章異動（新增 `customer_id`）為 module-internal port，唯一呼叫端 `service.py`/測試已同步更新。
- 未跑 PG、真實 finance_control/messaging provider、完整瀏覽器驗收；外部接線、成本與日程仍由 UX5-SERVICE 原卡續接。
- **本輪未達六類全過門檻**：#1、#4（部分，write_scope 外阻擋）、#5、#6 維持未解，已於上表逐項記錄原因與待核定範圍；以 `ai-status.sh progress` 交接，不呼叫 `handoff` 鎖定新候選。

## UX5-SERVICE-DEV：#1（連 5 輪）與 #4（連 2 輪）收斂（候選 `22c9e8d`／`0c648e8` → 本輪）

write_scopes 已擴充納入 `operations.tsx`、`domain.py`、`repository.py`、`http.py`、
`consumer.py`、`conftest.py`、`test_m13_contract_worker_http.py`、`test_m13_uat.py`、
`test_m13_security_automation.py`、`test_m13_case_timeline.py`、
`ServiceFulfillmentWorkbench.tsx`、`database/proposals/ux-v5/service/reopen-evidence.md`、
`qa/test_ux_v4_service.py`，解除前兩輪記錄的「寫入範圍外阻擋」。本輪依此直接修復 #1、#4。

| Finding | 已修復 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- | --- |
| #4 回執：無 attempt 或 ref 錯配的回執透過 `_apply_receipt` 直接套用，可被無關 ref 的 `delivered` 回執直接推進投影 | 是 | `service.py` `receive_service_response_receipt.mutate`：移除「`not case_attempts` 即沿用舊行為」分支，改為 `if not ref_matches_attempt:` 一律 `quarantined`（不套用 `_apply_receipt`、不清 `last_error_code`、不 bump `dispatch.version`、不 emit `support.response_status_changed`）；只有確實比對到本筆 dispatch 的某個 `response_attempts.provider_request_id` 才更新投影。同步修正既有測試改用真實 worker 攻擊面：`test_ux5_closure_evidence.py` 新增 `_worker_send` 輔助，`test_m13_uat.py::test_uat_m13_004`、`test_m13_case_timeline.py::test_response_timeline_exposes_internal_workflow_but_only_sent_content_to_owner` 改为先跑 `ResponseDispatchSender` 產生真實 attempt 再送比對 ref 的回執，刪除「直接送任意字串當 ref」的舊假設 | 舊：`test_m13_uat.py` 的 `accepted = receive_receipt(...)` 在零 attempt 的 dispatch 上直接把 `queued` 推成 `accepted`（`mid_state["state"] == "accepted"`）。新：同一情境下該回執被 `quarantined`，不動投影；改為先跑 worker 產生 `accepted` 的真實 attempt，再送比對該 attempt `provider_request_id` 的 `delivered` 回執，才正確推進到 `delivered` | `python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py -q` → exit 0，**107 passed**（既有案例，含本輪改寫的 `test_uat_m13_004`／`test_response_timeline_exposes_internal_workflow_but_only_sent_content_to_owner`，皆沿用既有 attempt-then-receipt 的真實呼叫鏈路，無新增案例數變化） | 無。先前「write_scope 外阻擋」已解除，本輪為完整修法，非權宜設計 |
| #1 通知證據（連 5 輪未消除）：`_notice_evidence_block` 空候選即跳過比對；UI 以摘要文字或交接證據自造通知 | 是 | `service.py` `_notice_evidence_block`：`if candidates and notice_evidence_id not in candidates:` 改為 `if notice_evidence_id not in candidates:`（空候選不再豁免，命令直接拒絕 `customer_notice_mismatch`）。`_case_actions` 新增 `elif ... self._is_assigned_specialist(...)`：案件的受指派專責角色（如 `compliance_reviewer`）現在也會被授予 `add_case_interaction`（原本只有 `service_agent` 角色），`add_case_interaction` 的 mutate 同步放行 `_is_assigned_specialist`。`CaseDetail.tsx` 新增獨立「記錄客戶聯繫」欄位（呼叫既有 `add_case_interaction`，由操作員實際輸入聯繫摘要），`結案` 按鈕改為只能引用 `model.interactions.items` 中本輪最新一筆 outbound 互動的 `content_asset_id`，移除「無法記錄時引用 `handoff_context_asset_id`」的交接證據置換分支；`operations.tsx` 的 `resolve()` 不再呼叫 `attachSyntheticEvidence`／事後補記互動，改為純粹轉送已存在的 `noticeAssetId`；新增 `logContact()` 獨立操作，才是唯一呼叫 `attachSyntheticEvidence`／`addInteraction` 的入口。`qa/test_ux_v4_service.py` 的 REVIEWER 情境改為先以 `add_case_interaction` 記一筆真實 outbound 聯繫，再結案引用該筆（不再直接拿獨立複查證據資產冒充通知）；`test_m13_uat.py`／`test_m13_security_automation.py`／`test_m13_contract_worker_http.py` 的既有 resolve 案例同步補上真實 outbound 互動 | 舊：零歷程案件可直接拿任意既有 asset（含交接證據、憑空造的摘要資產）結案成功。新：零候選一律 `customer_notice_mismatch`；必須先透過獨立 `add_case_interaction`（UI 新「記錄客戶聯繫」欄位，或專責角色的同一既有操作）留下本輪真實記錄，結案才能引用該筆 | `python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py -q` → exit 0，**107 passed**（既有案例改寫成先建立真實 outbound 互動，無新增案例數變化，含 `qa/test_ux_v4_service.py::test_complaint_opener_cannot_assign_self_or_close_before_independent_review`）；`node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` → exit 0，**18 passed**（15 既有重寫 + 3 新增：記錄客戶聯繫的獨立 unit/screen 案例、零候選阻擋訊息、重試資產不churn）；`node --test apps/admin/tests/*.test.mjs` → exit 0，**101 passed**，無回歸；`cd apps/admin && npm run build`（`tsc -b && vite build`）：通過（僅既有 chunk-size 警告） | `ServiceFulfillmentWorkbench.tsx`：既有「客戶通知證據 ID」為操作員手動輸入的原始文字框，本身未自造任何證據，backend 的 `_notice_evidence_block` 收斂已足以擋下不符本輪真實記錄的輸入，本輪未改此檔（無需修改即已受益於後端修復） |

### 本輪整體回歸（#1／#4 全部收斂）

- `source /tmp/claude2-ux5-service-dev-venv/bin/activate && PYTHONPATH=apps/api/src:. python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py -q`：exit 0，**107 passed**。
- `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs`：exit 0，**18 passed**（15 既有 + 3 新增）。
- `node --test apps/admin/tests/*.test.mjs`：exit 0，**101 passed**，無回歸。
- `cd apps/admin && npm run build`（`tsc -b && vite build`）：通過（僅既有 chunk-size 警告，同既有基線）。
- 未變更 `api/openapi.yaml`、`events/schemas/*`、`database/migrations/*`；`service.py`/`CaseDetail.tsx`/`operations.tsx` 的改動皆在既有公開契約欄位內（`add_case_interaction`/`resolve_service_case` 的輸入輸出形狀不變）。
- 新增 `database/proposals/ux-v5/service/reopen-evidence.md`（純文件，範圍提案，非實作）：列出 `SlaEvent.note`/`evidence_asset_ids` 對外查閱的最小欄位、已知消費者（本卡 admin UI、稽核／申訴審查）與兩個相容方案（新 operation vs. 案件投影新欄位），交 Supervisor／現任 steward 核定方向，不涉及 `api/openapi.yaml`／`events/schemas/*` 異動，不與 DECISION-DEV 共寫產生器。
- **仍未解、已記錄具體原因的子項**（非冒充已修復）：
  - #2「`billing→finance/invoice_copy_only` 不應一律要求退款」：`escalate_service_case` 目前把呼叫端送入的業務 `reason_code`（如 `customer_requested_refund`／`invoice_copy_only`）直接丟棄，`SlaEvent.reason_code` 實際存的是 `target_queue` 本身（`service.py:829`，供 `_case_ever_escalated_to` 用「reason_code==queue」判斷「是否曾轉交該佇列」），因此目前架構上無法分辨「轉交財會是為了退款還是其他財會事項」。修正需要新增一個不與「轉交佇列」語意衝突的欄位或改變 `SlaEvent` 的用途，屬於比本輪其餘修復更大範圍的設計變更，risk 與本卡其餘項目不對等，本輪未動，留待 Supervisor 核定範圍。
  - #3「consumer 事件路徑無法比對 customer」：`finance.refund_confirmed` payload 不含 `customer_id`（`events/schemas/finance.refund_confirmed.v1.schema.json`，非本卡 write_scope），manual resolve 路徑已可比對 customer（五審已修復），consumer 自動連結路徑仍有限制，同五審記錄。
  - #5／#6 其餘子項（畫面版本比較、未知查原筆的錯誤訊息精緻化）：維持四審/五審已記錄之限制，本輪未逐一重新檢查，留待下一輪或 Supervisor 核定優先序。
- 未跑 PG、真實 finance_control/messaging provider、完整瀏覽器驗收；外部接線、成本與日程仍由 UX5-SERVICE 原卡續接。

## UX5-SERVICE-DEV：候選 `350a6c1` CI 真正失敗案例定位與範圍內收斂

候選 `350a6c17639919b517edb36fe2f5a183a1a9e3fb` 交 Codex 後，PR #133 的 hosted CI（`run 49560440754` attempt 1、job `152598376802`，步驟
`PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux4_uat --tb=short`）failure，任務被原生流程退回 `in_progress`。以下為本輪實際讀 CI log（`gh run view 49560440754 --log-failed`）與本機重現後的定位，非推定根因。

### 根因（已確認，非猜測）

上一輪 #1 收斂（`_notice_evidence_block`：空候選不再豁免）是正確修法，但 `apps/admin/tests/serve-workbench.py`（FOUNDATION 專屬寫入權，不在本卡 `write_scopes`）的合成瀏覽器驗收種子資料對每個案件都直接引用同一個預先建立的 `notice` 資產當 `customer_notice_evidence_id`，卻從未對該案件記一筆真實 outbound 互動——正是 `_notice_evidence_block` 現在要擋下的「憑空引用無關資產」樣式。`tests/e2e/ux4_uat/windows/run_windows.py:108` 的 `build_fixture()` 在呼叫任何場景準備之前就先 `runpy.run_path("apps/admin/tests/serve-workbench.py")` 做種子，所以兩個分別呼叫 `build_fixture("replay")`／`build_fixture("manual")` 的既有測試檔（`test_scenario_fixture.py`、`test_manual_scenarios.py`）的 fixture setup 都在 `serve-workbench.py:36` 的 `POST .../resolution` 失敗，回 409 `customer_notice_mismatch`。14 項 setup errors（CI 與本機重現一致）即由此單一根因造成，非瀏覽器、網路初始化或本卡其他改動造成。

### 範圍內收斂（已修復、已驗證）

`tests/e2e/ux4_uat/windows/test_scenario_fixture.py` 的 `desktop` fixture 新增 `_log_outbound_notice_before_resolution`：以 `unittest.mock.patch.object(Seeder, "call", ...)` 包住 `build_fixture("replay")` 期間的呼叫，攔截任何 `POST .../resolution` 且帶 `customer_notice_evidence_id` 的請求，在送出前先用同一顆資產對同一案件補一筆真實 `POST .../interactions`（`direction=outbound`），取得新版本後才轉送原本的 resolution 請求——完全在測試自身範圍內還原「先留存真實紀錄才能結案」的業務規則，未修改共用的 `serve-workbench.py`。新增 `test_workbench_seeds_resolve_by_citing_a_real_outbound_contact` 釘選此關聯（案件 `state=="resolved"` 且恰有一筆 `direction=="outbound"` 的互動引用同一資產）。

- `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux4_uat --tb=short`：修前 **26 passed, 14 errors**（CI 與本機一致）→ 修後 **30 passed, 11 errors**（`test_scenario_fixture.py` 的 3 項 setup error 全消，含目標新案例實跑）。
- `PYTHONPATH=apps/api/src:. python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py tests/e2e/ux4_uat -q`：**137 passed, 11 errors**，無其餘回歸。
- `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs`：**18 passed**，未變動（本輪未改任何 TSX/TS 檔）。
- `node --test apps/admin/tests/*.test.mjs`：**101 passed**，無回歸（本 worktree 原缺 `jsdom` 等套件，先 `npm install` 補齊，未變更任何套件版本宣告）。
- `cd apps/admin && npm run build`（`tsc -b && vite build`）：通過（僅既有 chunk-size 警告）。

### 殘留 11 項 setup errors：同一根因，檔案在 write_scope 外

`tests/e2e/ux4_uat/windows/test_manual_scenarios.py` 的 `manual` fixture（`build_fixture("manual")`）與 `test_scenario_fixture.py` 的 `desktop` 結構完全相同，但該檔不在本卡 `write_scopes`，本輪未動。該檔若套用與 `test_scenario_fixture.py` 完全相同的 `_log_outbound_notice_before_resolution` 包法（同樣不改 `serve-workbench.py`），即可比照解除其 11 項 setup error；或由持有 `serve-workbench.py` 寫入權的 FOUNDATION 直接在種子迴圈的 `resolution` 呼叫前補一筆 `POST {route}/interactions`（`direction=outbound`，`content_asset_id=notice.asset_id`）並以其後 `GET {route}` 的新 ETag 送 resolution——兩者皆可在不放寬 `_notice_evidence_block` 的前提下讓 14 項全部消除。請 Supervisor 核對後擇一授權範圍（建議：比照本輪手法擴充 `write_scopes` 納入 `tests/e2e/ux4_uat/windows/test_manual_scenarios.py`，風險最小、不觸共用檔）。

本輪不涉及五審 #2／#3／#5／#6（已在上節記錄具體未解原因與範圍限制），亦未變更 `api/openapi.yaml`／`events/schemas/*`／`database/migrations/*`。

## UX5-SERVICE-DEV：CI 真正失敗案例確認（候選 `2e4f053` 遠端 run）與五審 #3 consumer 子項續修

`2e4f053` push 後觸發的 hosted CI（`run 49584882362`／job `152686014182`，Specification and
database verification）於 2026-12-15T16:48:48Z 完成，結果 `30 passed, 11 errors`，與本機重現
完全一致：殘留 11 項 setup error 全數在 `tests/e2e/ux4_uat/windows/test_manual_scenarios.py`
（`serve-workbench.py` 同一根因，檔案在本卡 write_scope 外），非新的程式碼缺陷；確認上一輪
記錄的定位正確。待 Supervisor 核定 write_scope 擴充或 FOUNDATION 補種子前，本輪不重複同一
手法（避免與 FOUNDATION 之後的 `operations.tsx` 交付重疊修改共用 fixture 以外的檔案）。

等待期間，續修五審 #3「consumer 自動連結路徑無法比對 customer」一項（上一輪記錄之未解限制，
非 write_scope 外阻擋，可獨立驗證）：`finance.refund_confirmed` 的事件 payload 本身缺
`customer_id`，但不代表 consumer 端無法核對——`ports.py` 既有 `RefundOutcomePort.owner()`
已回傳 `(customer_id, contract_id, payment_id)`，manual resolve 路徑（`_pending_refund_block`）
已使用它核對歸屬；consumer 端此前完全未呼叫此唯讀 port。

| Finding（五審 #3 殘留子項） | 已修復 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- | --- |
| consumer 的 `finance.refund_confirmed` 分支只核對事件 payload 自帶的 `contract_id`/`original_payment_id`，不比對客戶；兩案件共用相同 `contract_id`/`payment_id`（不同客戶）時，同一退款事件會把兩案件都連到同一筆退款，`refund_link_confirmed:2` | 是 | `workers/tasks/service_cases/consumer.py`：`M13EventConsumer.__init__` 新增可選 `refund_outcomes: RefundOutcomePort \| None = None`（未傳入時維持舊行為不變，呼應 `service.py` 的 `refund_outcomes` 既有可選設計、production `plugin.py` 不在 write_scope 維持 `None`）；`_apply` 的 `finance.refund_confirmed` 分支在比對 `contract_id`/`payment_id`/`linked_refund_id` 之後，若 port 已回報該退款的 owner 且與候選案件自己的 `(customer_id, contract_id, payment_id)` 不符，該候選案件被跳過（保留待查，不連結），呼應 `_pending_refund_block` 同一條「缺漏或矛盾即保留待查」規則 | 舊：兩案件（`CUSTOMER_ID`／`CUSTOMER_ID_TWO`）共用同一 `contract_id`/`payment_id` 時，一筆退款事件使 `refund_link_confirmed:2`，兩案件皆被連結（即使其中一案件明顯不是該退款真正的客戶）。新：僅真正歸屬的案件被連結（`refund_link_confirmed:1`），另一案件 `linked_refund_id` 維持 `None`；未指定 port 時（如現行 production module registration）維持舊行為不變，非新限制 | `tests/modules/service_cases/test_ux5_closure_evidence.py` 新增 `test_consumer_holds_back_a_refund_link_when_a_wired_port_reports_a_different_owner`、`test_consumer_links_both_candidates_when_no_ownership_port_is_wired`；`source /tmp/claude2-ux5-service-dev-venv/bin/activate && PYTHONPATH=apps/api/src:. python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py -q` → exit 0，**109 passed**（107 既有 + 2 新增）；同參數加 `tests/e2e/ux4_uat` → **139 passed, 2 warnings, 11 errors**（137 既有 + 2 新增，11 errors 為上述 write_scope 外同根因，無新增）；`node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` → **18 passed**（未變動，本輪未改任何 TSX/TS/mjs 檔）；`node --test apps/admin/tests/*.test.mjs` → **101 passed**，無回歸；`cd apps/admin && npm run build`（`tsc -b && vite build`）：通過（僅既有 chunk-size 警告） | production `plugin.py` 的 `M13EventConsumer(repository)` 呼叫未傳入 `refund_outcomes`（該檔不在 write_scope），故此檢核目前只在測試／未來串接真實 finance_control adapter 時生效，production consumer 路徑的保護仍待 UX5-SERVICE 原卡接線；若同契約/原款的兩案件恰好也共用同一客戶（罕見但非不可能的資料輸入重複），仍可能同時被連結，此為既有「以歸屬核對」設計的已知邊界，非本輪新增限制 |

### 本輪整體回歸

- `source /tmp/claude2-ux5-service-dev-venv/bin/activate && PYTHONPATH=apps/api/src:. python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py tests/e2e/ux4_uat -q`：exit 0，**139 passed, 2 warnings, 11 errors**（11 errors 同根因、write_scope 外，未新增亦未消除）。
- `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs`：**18 passed**，未變動。
- `node --test apps/admin/tests/*.test.mjs`：**101 passed**，無回歸（本 worktree 先前 `node_modules` 缺 `jsdom` 等套件、`dist/` 未建置，先 `npm install` 補齊、`npm run build` 建置後才能執行，未啟動 dev server／browser，未違反 VM 限制）。
- `cd apps/admin && npm run build`：通過（僅既有 chunk-size 警告）。
- `git diff --check`：無空白字元錯誤。
- 未變更 `api/openapi.yaml`／`events/schemas/*`／`database/migrations/*`；`consumer.py` 新增建構子參數為向下相容的可選參數（預設 `None`），`plugin.py`（write_scope 外）現有呼叫不受影響。
- 五審 #1（已於 `350a6c1`／`2e4f053` 收斂）、#2（`billing→finance/invoice_copy_only` 子項）、#4（write_scope 外阻擋）、#5、#6 維持前述已記錄之未解原因，本輪未動；殘留 11 項 `test_manual_scenarios.py` setup error 的 write_scope 擴充或 FOUNDATION 種子修復待 Supervisor 核定，本輪未重複處理。
- 未跑 PG、真實 finance_control／messaging provider、完整瀏覽器驗收；外部接線、成本與日程仍由 UX5-SERVICE 原卡續接。

## UX5-SERVICE-DEV：`apps/admin/tests/serve-workbench.py` 直接收斂殘留 11 項 setup error（候選 `7fe94f4` → 本輪）

Supervisor 核定將 `apps/admin/tests/serve-workbench.py` 納入本卡 `write_scopes`（單檔交接），
解除上一輪記錄之「write_scope 外阻擋」。本輪在根因所在的共用種子檔直接修法，取代
`test_scenario_fixture.py` 原本只在自身範圍內用 `unittest.mock.patch.object(Seeder, "call", ...)`
包一層的權宜收斂；因兩個既有測試檔（`test_scenario_fixture.py`、`test_manual_scenarios.py`）
的 fixture 都經由 `run_windows.build_fixture()` 呼叫同一顆 `serve-workbench.py` 做種子，於根因處
修正可一次解除兩檔的 setup error，無需再個別替 `test_manual_scenarios.py` 擴充 write_scope。

| Finding | 已修復 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- | --- |
| 共用合成種子 `serve-workbench.py` 對每個案件結案時，直接引用同一顆預先建立的 `notice` 資產當 `customer_notice_evidence_id`，從未對該案件記一筆真實 outbound 互動——正是 `_notice_evidence_block`（五審 #1 收斂後）要擋下的「憑空引用無關資產」樣式，導致 `POST .../resolution` 回 409 `customer_notice_mismatch`，兩個共用此種子的測試檔 fixture setup 全部失敗 | 是 | `apps/admin/tests/serve-workbench.py` `main()`：在呼叫 `/resolution` 之前，先以 `service-agent` 對同一案件 `POST {route}/interactions`（`direction=outbound`，`content_asset_id=notice.asset_id`）留下真實紀錄；因該回應的 ETag 是新建互動自己的版本（固定為 1）而非案件版本，另外 `GET {route}` 取得案件更新後的版本，才用該 ETag 送 `/resolution`。`tests/e2e/ux4_uat/windows/test_scenario_fixture.py`：移除整段 `_log_outbound_notice_before_resolution`／`patch.object(Seeder, "call", ...)` 包裝（根因已在共用檔修正，不再需要測試自建的權宜攔截），`desktop` fixture 直接呼叫 `build_fixture("replay")`；對應更新 `test_workbench_seeds_resolve_by_citing_a_real_outbound_contact` 的 docstring 描述新機制位置 | 修前（候選 `7fe94f4`，含上一輪 `test_scenario_fixture.py` 的攔截包裝）：`PYTHONPATH=.:apps/api/src python3 -m pytest tests/e2e/ux4_uat -q` → **30 passed, 11 errors**（全部在 `test_manual_scenarios.py`，與先前兩輪 CI/本機重現一致）。修後：同指令 → **41 passed, 0 errors**（`test_manual_scenarios.py` 與 `test_scenario_fixture.py` 皆零 setup error；`test_scenario_fixture.py` 原本攔截測的 `test_workbench_seeds_resolve_by_citing_a_real_outbound_contact` 仍斷言案件 `state=="resolved"` 且恰有一筆 `outbound` 互動，改用共用檔真實產生的互動後繼續通過） | `PYTHONPATH=.:apps/api/src python3 -m pytest tests/e2e/ux4_uat -q` → exit 0，**41 passed**（77 subtests passed）；`PYTHONPATH=apps/api/src:. python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py tests/e2e/ux4_uat -q` → exit 0，**150 passed**（109 既有單元/契約測試 + 41 e2e，無任何 error/failure，含 77 subtests）；`node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` → **18 passed**，未變動；`cd apps/admin && npm run build`（`tsc -b && vite build`）：通過（僅既有 chunk-size 警告）；`node --test tests/*.test.mjs`（於 `apps/admin`） → **106 passed**，無回歸（本 worktree 需先 `npm run build` 產生 `dist/index.html`，`foundation.test.mjs` 等測試才能掛載，純因全新 isolated worktree 缺建置產物，未違反 VM 限制）；`git diff --check` 無空白字元錯誤 | 未變更 `api/openapi.yaml`／`events/schemas/*`／`database/migrations/*`；本輪只動 `serve-workbench.py`（新增 import `datetime`/`timezone`、`iso`，main() 內插入一次互動與一次 GET）與 `test_scenario_fixture.py`（移除攔截包裝），未改動任何生產業務邏輯；五審 #2（`invoice_copy_only` 子項）／#4（production `plugin.py` 接線）／#5／#6 維持前述已記錄之未解原因與範圍，本輪未動 |

### 本輪整體回歸

- `PYTHONPATH=apps/api/src:. python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py tests/e2e/ux4_uat -q`：exit 0，**150 passed, 1 warning, 77 subtests passed**（0 errors，11 項殘留 setup error 本輪全部消除）。
- `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs`：exit 0，**18 passed**，未變動。
- `node --test tests/*.test.mjs`（`apps/admin`）：exit 0，**106 passed**，無回歸。
- `cd apps/admin && npm run build`：通過（僅既有 chunk-size 警告）。
- `git diff --check`：無空白字元錯誤。
- 未變更任何公開契約或 migration。此前待 Supervisor 核定之「擴充 write_scope 納入 `test_manual_scenarios.py` 或由 FOUNDATION 補種子」事項已由「擴充 write_scope 納入 `serve-workbench.py` 本身、owner 直接在根因修正」解決，不再需要個別處理 `test_manual_scenarios.py`。
- 五審 #2（`invoice_copy_only` 子項）、#4（production `plugin.py` 接線）、#5、#6 維持前述已記錄之未解原因，本輪未動；未跑 PG、真實 finance_control／messaging provider、完整瀏覽器驗收；外部接線、成本與日程仍由 UX5-SERVICE 原卡續接。

## UX5-SERVICE-DEV 六審接手與驗證（2026-12-17）

原卡 UX5-SERVICE、其候選與外部驗收未變更。原生 dispatch `codex-20261217T024514Z-83427629`
的 owner 為 Codex。本次 generation `62ea5c1e401d4628be5ae0689fc199fe` 僅此 worker 在途。
前任沒有掛載中的同卡工作樹，Claude 本機、遠端及 [PR #133](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/133) 一致。
指定隔離分支 `codex/ux5-service-dev` 原先已在 fetch 後的 `origin/dev`，普通 merge 保留兩個 parent。

| 版本 | SHA |
| --- | --- |
| 本輪 dev base | `c80cd53d85c7afd5c504877590446c9b415e410b` |
| 六審原稿 | `85f90563ff11050bb86ae3ec53de3c625de216dd` |
| 合併後修前基線 | `c22fa7ef7b5ec2ca8b1b08dc144a842167d86380` |
| 修後產品及測試 | `e4a7613f7b5feaf01b3c3d68ff30fb9b9ac2c4f5` |

六輪 Codex 獨審退修可在本卡 `worker_outcomes` 的六筆 `reopen` 核對。依序為
`e0ed00c178903a7d3bb93894b22f9ed8f07230c9`、
`1a0f5b7a49f01c1dff3820bfe6cd84b8d31d5895`、
`57478e16100960eb2464d1c113591fd2c5b5cb49`、
`3358bdc48dd022ca4cf8ccc71a1db800840f66b1`、
`0f7f025f1842c462b89dce6ac9285cb94fd0cf9e`、
`85f90563ff11050bb86ae3ec53de3c625de216dd`。
最新完整退修為 `codex-20261216T060856Z-af84eac1`。接手實作後 Codex 不審本候選。
依 UC_14 C、D，S14_3 30–53、60–90，States 33–48，以及 OpenAPI、RBAC 的 M13 操作限制逐項追蹤如下。

### 缺陷重現與修正邊界

下表 Python 專項基準命令為
`PYTHONPATH=apps/api/src:. python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases/test_ux5_closure_evidence.py -q --tb=short`。
各列列出篩選條件。修前失敗均為 exit 1，修後通過均為 exit 0。舊案仍保留於原 commit。
`_unchanged`／`_writes` 比對前後所有案件版本、狀態、退款連結、CaseResolution、SLA、outbox 與兩個命令成功稽核。
拒絕稽核及可重查 inbox 不算業務成功。測試走正式命令、M13Controller、worker、consumer 或 TestClient。

| Finding／驗收項 | 原始碼與原因 | 修前 → 修後與證據 | 仍待驗證 |
| --- | --- | --- | --- |
| #3 原退款不可換案、換客戶或換筆 | `ports.verified_refund` 在一次唯讀 lookup 比對原案、客戶、契約、原款和結算狀態。原本 consumer 缺 port、首次無 owner 及歷史已連結均跳過核對。現在 plugin 將同一份合成結果註冊給 service 及 consumer。 | `aeabc620714a82ff3f66374ca4374a072bf48d0a` 用 `-k sixth_review`，event、first、omitted 3 failed。原事件誤套用，另兩例誤結案。修至 `34a60838664b788b1c7f6cba6a833b48650e3b1d` 加 qa/test_ux_v4_service.py 並用 `-k 'refund or shared_payment'`，20 passed、34 deselected。補正後同事件 retry 只連一案，省略 ID 仍保存實際核驗 ID。另補未知、失敗、對帳中及拒絕與確認事件矛盾的回復測試。 | M14 真實查詢 port、重試調度與 PG inbox。 |
| #2 必要義務與一般後續 | `escalate_service_case` 分開保存 target_queue、reason_code。原本 sent 取代技術處置、finance 一律當退款。現在 `_handoffs`、`_refund_result`、`_unknown_technical_result_block` 依任務核對，改派不解除。 | 在 `34a6083` 加 `-k 'sixth_review_technical or sixth_review_invoice'` 兩例，送出登入說明即誤結案、發票副本誤擋。修至 `16ad0f2cbd1d4f31c27cc61473e94802d78db44f` 用 `-k 'technical or escalation or invoice or refund'`，25 passed、26 deselected。非關鍵 follow_up_due_at 保留。另在 `53f61ea` 加 `-k 'reopened_repair or finance_claims'`，重開修復 1 failed、4 passed。改以本輪重開事件查修復，實際完成才恢復。 | 真技術提供者、非退款原因清單核定。 |
| #1 專責權限、通知、空白處置 | 原本 `add_case_interaction` 擴權且任何 email/outbound 皆可作證。現依 OpenAPI 8283 與 RBAC 只允許客服記錄對外互動。獨立核實的電話／現場證據須含同意。詳情 GET 依權限投影本輪證據，安全互動仍無內容資產。摘要去空白後必填。 | `ad8e979a4e64f3044cfac3ba61370ba980629c29` 用 `-k 'sixth_review and not (shared_payment or technical or invoice)'` 共 7 failed，含 blank、self_report 及下兩列。修至 `15a38e0c3dfc05d31867f7d5b13d76aa4cea0d0b` 模組 108 passed。qa/test_ux_v4_service.py 加 Windows test_scenario_fixture.py，9 passed。專責自行記錄 403，客服登未聯繫仍 409，核實後專責成功。 | 真線下核實、投影契約收錄。 |
| #4 原筆回執 | `receive_service_response_receipt` 對應原發送與嘗試，隔離無嘗試、錯 ref 與時間矛盾。先前拒絕有效回執卻接受草稿。現 `_case_notices` 僅引用匹配證據。 | 同上 7 例的 matched_receipt[1/3] 及 wrong_dispatch。worker unknown 仍擋，原筆 delivered 復原。不用 A 的送達替 B 的 sent 報無回覆，B 補原筆回執並滿足觀察窗後成功。 | 真通路與回執來源。 |
| #5 類型與同案重開 | `_validate_claim` 驗實際送達、觀察期間及同刻以後來訊。拒絕、撤回需有獨立確認的客戶決定。重開事件 ID 區隔同刻輪次，保留原案、處置及說明。 | 同上 7 例的 agreement、old_delivery。客戶同意不能記拒絕，重開不沿用舊回執。另測未配置及 5 分鐘觀察窗、明確拒絕、退款拒絕。 | 觀察窗尚待核定，合成世界 1 日，單元測試另注入 0、5 分鐘及未配置。 |
| #6 回應遺失、衝突與實際送出 | 舊畫面自行產生通知、依輸入換鍵、依類別猜阻擋原因。兩頁籤共用 `CaseDecision`，以同登入 fetcher 和案號保存未確認的版本、內容、鍵。GET 後重驗版本、動作、原證據；新版比較後重填。 | `2477bb10964e2f02ed9400be788ae5af793da41a` 用 `node --test --test-name-pattern='lost ' tests/modules/service_cases/ux5-closure-evidence.test.mjs`，兩命令各 2 POST，2 failed。修至 `ffd9872b8f4ed5a7de237ef023e173d9784d2cad`，雙頁籤測試 `ad1f2e87f4d5e264cd231f483cf0a8e522d35f75` 17 passed。最終 19 passed，含真 TestClient 專責 GET、回應遺失僅 1 POST、失敗查詢與證據變更停用重送。 | jsdom 模擬傳輸，未執行瀏覽器。命令只留於同次登入的記憶體，整頁重載不持久保存內容。 |
| 授權、版本、冪等、稽核一致 | `_run_command` 回傳舊結果前須先核對當前授權及 If-Match 存在。原本同一帳號撤權後可取得成功重播。 | `7726f4a403002b0cc0e4acd69ff62318aa766fc6` 專項 2 failed、59 passed，修至 `53f61ea68d35a594db1bdeba5933ca7a5f124625` 61 passed。兩命令驗 403／428／412／409、同文 200 保留 ETag，成功稽核各一次、單一結案事件與單一重開 SLA。 | 合成身分與記憶體交易，PG 並發及復原仍待驗。 |

### 最終本機回歸

Python 3.12.3，Node v22.23.5。下表均為 exit 0，無失敗或略過。
聯合回歸自 `86490b787afadcac47f1a5f231b73fc07fda102b` 啟動，
至 `e4a7613f7b5feaf01b3c3d68ff30fb9b9ac2c4f5` 僅變動 CaseDetail 與 Node 專項，
前端全部以後者重建再跑。最後文件提交的完整 SHA 由 PR 與本卡同一候選紀錄核對。

| 命令 | 結果 |
| --- | --- |
| `PYTHONPATH=apps/api/src:. python3 -B -m pytest -p no:cacheprovider tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py tests/e2e/ux4_uat -q --tb=short` | 171 passed，77 subtests passed，307 秒。Starlette TestClient 的 httpx 相容性警告 1 項。 |
| `npm run build --prefix apps/admin` | tsc、Vite 209 modules 成功，保留既有超過 500 kB 的 chunk 警告。 |
| `node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` | 19 passed，含再查失敗或通知更換時撤銷原重試權限。 |
| `node --test apps/admin/tests/*.test.mjs` | 111 passed。初次未建置 dist 時 5 passed、106 failed，建置後完整重跑。 |
| `git diff --check origin/dev...HEAD` | 無空白錯誤。 |

[PR #133 曾失敗的 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/49560440754)
之 `tests/e2e/ux4_uat` 已包含於聯合回歸。新 PR 的同 SHA 完整 CI 與該步驟結果由 GitHub run 及原任務追蹤。
兩頁籤以 jsdom、合成提供者和行程內 TestClient 驗證。未知請求鎖限於同登入的記憶體，
整頁重載後需重查案件。此 VM 未啟動伺服器、瀏覽器或 Compose。未變更共用契約或核心 migration。
授權投影、PG 持久化與正式參數見 [同案重開提案](../../../database/proposals/ux-v5/service/reopen-evidence.md)。
UX5-SERVICE 仍需 PG、真實提供者、瀏覽器、成本及日程驗收。獨審與整合狀態依本卡的候選紀錄。
