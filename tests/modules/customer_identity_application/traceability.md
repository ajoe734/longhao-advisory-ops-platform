# M01 實作追蹤

| REQ / UAT | operation / domain | 實際測試 |
|---|---|---|
| REQ-M01-001 / UAT-M01-001 | create_customer, link_external_identity, idempotency/outbox | `test_uat_m01_001_same_external_subject_is_single_customer` |
| REQ-M01-002 / UAT-M01-002 | create_customer, restricted merge candidate | `test_uat_m01_002_equal_email_different_subject_requires_human_review` |
| REQ-M01-003 / UAT-M01-003 | create/get/withdraw_application | `test_uat_m01_003_draft_resume_preserves_id_and_withdraws_without_entitlement` |
| REQ-M01-004 / UAT-M01-004 | get_customer/get_application auth + denied audit | `test_uat_m01_004_cross_customer_reads_hide_existence` |
| REQ-M01-005 / UAT-M01-005 | immutable first touch + touch history | `test_uat_m01_005_later_touch_does_not_replace_first_touch` |
| REQ-M01-006 / UAT-M01-006 | append-only scoped consent | `test_uat_m01_006_consent_withdrawal_is_scoped_and_append_only` |
| REQ-M01-007 / UAT-M01-007 | issuer/audience/nonce proof rejection | `test_uat_m01_007_forged_external_token_creates_nothing` |
| REQ-M01-008 / UAT-M01-008 | maker-checker merge + alias/evidence | `test_uat_m01_008_approved_merge_keeps_alias_and_checker_evidence` |
| REQ-M01-009 / UAT-M01-009 | If-Match CAS + UI conflict state | `test_uat_m01_009_stale_update_is_rejected_and_first_write_remains` |
| REQ-M01-010 / UAT-M01-010 | provider timeout fail-closed | `test_uat_m01_010_provider_timeout_does_not_create_identity` |
| REQ-M01-011 / UAT-M01-011 | no assisted consent/effectiveness impersonation | `test_uat_m01_011_assisted_draft_cannot_impersonate_consent_or_acceptance` |
| REQ-M01-012 / UAT-M01-012 | source degraded vs available-empty | `test_uat_m01_012_degraded_source_is_not_rendered_as_empty` |

額外控制由 `test_contract_worker_http.py` 驗 OpenAPI/event schema 預設值、`GET /applications` 的狀態／客戶篩選與 cursor、401／403／跨 tenant 讀取拒絕、inbox hash/tenant/order、四個 gate record ID 投影、`ownership.assignment_changed` 的 aggregate-version 亂序／重送、`application.company_decided` 未簽署拒絕、`ownership.employee_departed` aggregate_id 檢查、outbox lease/retry/dead-letter/unknown-result lookup、`TaskRunner` lease/redrive guardrails 及 FastAPI router prefix／輸入驗證；`test_security_automation.py` 驗 tenant isolation、identity correction 與最小化 automation；`test_ui_contract.py` 驗八種 UI 狀態及可及性標記。

## GAP-M01-READ-APIS repair evidence

Base: `04bfafc5aae036b1a69e056cdf999f9735e98caa` (`origin/dev` at branch creation); initial anchor: `849617d381d42adcc3ddc72720ace41cbb1cc2fa`; first candidate: `2930f0c0af1d4052e0c65a1207e874cca0517368` (reopened by Antigravity).

| Finding／驗收 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| UI-04 無法讀取 gate 紀錄 ID | `Application.to_api`、`M01EventConsumer`、`Application` OpenAPI/SQL proposal | base 的 `Application.to_api` 不含四個 ID，M01 contract map 只收 M02/M11；修正版由 M02/M03/M04 event 投影 ID，回應四欄均可驗證 | base static probe（無 `list_applications`／gate ID／assignment contract）exit 0；`python3 -m pytest tests/modules/customer_identity_application -q` exit 0，40 passed | M01 不讀取 AML 受限內容；真 M02/M03/M04 provider wiring 為 `NOT_CONNECTED` |
| UI-04 申請佇列不能讀取 | `CustomerIdentityApplicationService.list_applications`、`M01Controller`、`ApplicationPage` OpenAPI | base 沒有 service／route；修正版以 state/customer ID 篩選、ID cursor、固定 as_of，並測 401/403/tenant isolation | 同上；`python3 scripts/validate_contracts.py` exit 0；`python3 scripts/validate_docs.py` exit 0 | shared operation catalog/RBAC/generated client 由 API schema steward 在整合時同步 |
| M11 指派不會回寫 M01 customer owner | `M01EventConsumer._apply` assignment branch、`events/registry.json` | base 未註冊 consumer 且會拒絕 topic；修正版寫入 active owner、released/departure 清空、同 assignment 的舊 aggregate version 不覆寫、重送去重 | 同上；`python3 scripts/validate_sql.py database/proposals/M01/001_customer_identity_application.sql` exit 0（7 files / 2600 top-level statements） | SQL 僅 syntax/proposal validation；未取得受控 PostgreSQL/RLS runtime |

### Antigravity reopen repair evidence

Review source: Antigravity reopen of `2930f0c0af1d4052e0c65a1207e874cca0517368`; repair anchor: `1016b539759e6d3d50c3a2425537e28bf0453f2d`. The minimal reproducer was added to the existing M01 contract/worker test and run against the still-unmodified candidate code before the repair: four targeted cases failed as specified below. The same formal controller/consumer paths pass after the repair.

| Finding／驗收 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| F1 `GET /applications?state=` 空列舉被當作空集合 | `CustomerIdentityApplicationService.list_applications`（`service.py`）、`M01Controller._dispatch`；OpenAPI state enum | `2930f0c` 回 200 / `items=[]`；修正版以 `state_filter is not None` 驗列舉，空值與 invented state 都回 422，無效 customer UUID 回 422；亦驗 draft/customer_signed 篩選、sales/customer/platform_admin 403、未登入 401 與跨 tenant 隔離 | pre-fix：`python3 -m pytest tests/modules/customer_identity_application/test_contract_worker_http.py -q -k 'list_applications_filters_pages_and_preserves_read_authorization or rejects_invalid_gate_and_assignment_enums_before_projection or enforces_event_classification_from_published_contract or preserves_newer_assignment_when_an_older_assignment_releases'` → exit 1, 4 failed；post-fix same command → exit 0, 4 passed；Python 3.12.3 / pytest 9.2.0 | 無需 runtime server；controller test 走正式 HTTP adapter，FastAPI mount 另有既有測試 |
| F2 四個 consumer 可寫入不受契約約束的列舉，KYC 壞值拋 raw `KeyError` | `M01EventConsumer._validate_envelope`、`_apply`；event schema 的 KYC decision、suitability state、clearance decision、assignment state | `2930f0c` KYC `decision=bogus` 拋 `KeyError`，其餘壞字串可投影；修正版先以 enum map 驗證，四個壞 payload 都為 `ValidationError(field=payload.<field>)`，inbox/application/customer 均未變動 | 同一 pre-/post-fix command；全模組 `python3 -m pytest tests/modules/customer_identity_application -q` → exit 0, 43 passed（1 upstream Starlette/httpx deprecation warning） | JSON schema payload type/format 的完整 producer-side contract test 仍由事件 registry/CI 驗證；本消費者未讀取 AML 受限內容 |
| F3 先前 assignment 的 late release 清掉後來 active owner | `M01EventConsumer._apply` assignment projection；M11 assignment ID 表示獨立 interval | `2930f0c` A1 released（S1）在 A2 active（S2）後仍清為 null；修正版僅在 payload salesperson 為 null 或等於 current owner 時清除。回歸依序驗 A1 active → superseded、A2 active、late A1 released 保留 S2、A2 departure 清除 S2 | 同一 pre-/post-fix command；修正版 result codes 分別有 superseded ignored、late clear ignored、current departure projected | 未以 PostgreSQL projection runtime 重播；本測試以正式 in-memory repository atomic path 驗證業務邊界 |
| F4 assignment classification 與 published schema 漂移；trace anchor/base 錯誤 | `M01EventConsumer._validate_envelope`；`incoming` test helper；`ownership.assignment_changed.v1.schema.json`（read-only authority）；本 trace artifact | `2930f0c` helper 對所有 ownership events 填 `internal`，M01 也未驗 classification；修正版 helper 對 assignment 填 `customer_confidential`、僅 employee_departed 為 `internal`；consumer 拒絕 assignment=`internal`（`event_schema_invalid`）且不寫 owner | 同一 pre-/post-fix command；`python3 scripts/validate_contracts.py` → exit 0（14 modules / 142 operations / 193 schemas / 47 event contracts）；`python3 scripts/validate_docs.py` → exit 0；`python3 scripts/validate_sql.py database/proposals/M01/001_customer_identity_application.sql` → exit 0（7 files / 2600 statements） | `database/proposals/M01/traceability.md` 不存在；唯一 evidence artifact 是本檔，handoff 必須引用此路徑 |

## UX5-PROFILE-DEV → UX5-PROFILE 接回表

分支 `codex/ux5-profile-dev` 從 `origin/dev` 的 `56ffbf8e36704c5a142ce68ea2858ad102896ce7` 起步。開始時原卡 backlog、無候選、無其他進行中寫入者。UX4-PROFILE #60 合併版 `46afda9bc2e4f7286f7d98cd592e1222bf7b544e` 與本基準的 M01 feature 和模組測試目錄無差異。後續 dev 的 #125 僅改協作工具。產品與測試版本 `87f9cd3e752708863a2219b2271126d79588fb2b`，含本表的最終候選完整 SHA 見本 PR 與同版 handoff。

### 正式來源與邊界

- `git show 836e09a0a73a1905e7514714733ab2ebaa9c1b68:project/ux-v5-execution.md` 的 UX5-PROFILE。指定 Git 物件實際可讀，依 `git show 440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/text/UC_01.txt` 及同目錄 `S00_2.txt`、`S01_1.txt`、`S01_2.txt`、`States.txt` 核對。視覺沿用 `design/tokens.json`、`design/component-contracts.md`、`docs/10-ui-ux.md`。未驗原始設計渲染。
- 以下編號依實際 `apps/admin/src/registry.json` 與 `screens/index.ts`。UI-01 `/customers` → `CustomerSearchScreen` → UI-02 `/customers/:id` → `Customer360Screen` → `Customer360View` → `RegistrationLookup` → `LegendFlowRegistrationReceipt` → `MergeReview`。UI-03 `/applications` → `SubscriptionApplicationsScreen` → CMS 營運的 `ApplicationScreen` → `ApplicationQueue`。原「查看審查」保留，新增按列開啟客戶 360，經授權查詢原客戶。申請清單不能當成待核對收件清單。
- `screens/onboarding.tsx` 的 `requestCorrection`、`decideMerge` 會先重讀並自行捕捉例外。模組 `api.ts` 的 `Review.submit/observe/write` 串接同一組回呼，核對畫面版本、強 ETag、身分範圍和最新 allowed_actions。未改畫面容器、shell 或共用投影。資料來自 `service.py` 的 `get_customer_360`、`get_legendflow_registration`、`get_customer_merge` 與 `domain.py` 的 `to_api`。最終授權、異人覆核及 CAS 仍由 M01 執行。
- 沿用 GET `/customers/{id}/360`、GET `/legendflow/registrations/{id}`、其下 POST `correction-requests`（requested_fields、reason_code）、GET `/customer-merges/{id}` 與其下 POST `decision`（decision、reason_code）。POST 使用既有 If-Match 及 Idempotency-Key。更正回應型別補齊契約已有的 tenant_id、created_at。API、事件、資料庫、migration、外部專案均無變動，無部署或 PG 實測。合成 provider，LegendFlow 真實接線 NOT_CONNECTED。

### UC-01 逐步差異

「UX4」欄指修改前。缺口與未驗條件由原卡承接。本卡沒有核定新制度、通知期限或自動放行條件。

| 條件 | 畫面 | UX4 | 本次差異與接回處 |
|---|---|---|---|
| A1 接收事件、清單與帳號 | S01.1 | 需修改 | 已有去重與版本儲存。收件補 event_id、網站提交與本地接收時間，未提交不推定完成。網站帳號未投影。 |
| A2 自動檢核 | S01.1 | 需修改 | 保留來源狀態、問卷與附件雜湊。加上授權項、檔案可讀性與校驗阻擋，不把自動檢核當成人員覆核。 |
| A3 必要人員檢閱並完成核對 | S01.1 | 缺 | 可檢閱摘要及提出更正。無人工簽核命令、原始答案或制度要求清單，不能代簽。 |
| A4 保存有效 Profile | S01.1 | 缺 | 無核對結論寫入與 UC-03、UC-04 承接投影，不宣告生效。 |
| A 例外 1 同事件不同內容 | S01.1 | 需修改 | 現行 service 拒絕 registration_event_payload_mismatch。衝突原件隔離及來源釐清工作未投影。 |
| A 例外 2 核對時有新版 | S01.1 | 需修改 | 重讀發現不同版或 POST 412 後停用舊動作。保留舊意見供比對，重讀仍舊版只能重查。新判斷須重新選擇。 |
| B1 查來源證據 | S01.1 | 需修改 | 加入原筆查詢、版本、來源原因及雜湊。只能讀收件摘要，不能下載原檔。 |
| B2 轉同步調查 | S01.1 | 缺 | 標明維運責任與恢復條件。缺建立技術子工作的操作。 |
| B3 維運修復原檔 | S01.1 | 缺 | 無維運命令，不提供人工重傳。 |
| B4 系統驗證後恢復 | S01.1 | 需修改 | 原筆重讀顯示可讀新版及比較入口。未驗來源大小、技術工作完成或修復時點。 |
| B 例外 1 來源暫無回覆 | S01.1 | 需修改 | 同步失敗、文件不可讀及 hash 不符停止對客更正。查詢失敗可重查，不顯示零筆。 |
| B 例外 2 確認源檔損壞 | S01.1 → S01.2 | 缺 | 無可區別源檔損壞與本地缺檔的權威欄位，維持來源待查。 |
| C1 選取矛盾欄位 | S01.1 | 需修改 | 移除預填答案及任意欄位輸入。只能選本版實有的問卷版本、附件或授權類別。逐題答案、單一文件更正識別未提供。 |
| C2 原因、方式與對客預覽 | S01.2 | 需修改 | 以現行 reason_code 傳遞原因與可接受方式，預覽送往網站的要求。缺核定通知模板、實際對客連結及跨部門未結單查詢。 |
| C3 送出更正 | S01.2 | 需修改 | 確認影響後只送一次。區分 queued、sent、結果未知，不將排隊當作已聯絡。 |
| C4 回傳比對 | S01.1 | 需修改 | 同筆新舊問卷、附件與授權摘要比對。無逐題差異、歷史版本查詢或受影響結論清單。 |
| C5 重審結案 | S01.1 | 缺 | 無結案命令，收到新版不自動通過。 |
| C 例外 1 僅收到訊息 | S01.2 | 缺 | 無訊息或原案補充操作。重讀同版不解除待查。 |
| C 例外 2 取消本次申辦 | S01.2 → UC-04 | 缺 | 無更正要求到單筆申辦的權威關聯，不代撤其他申辦或契約。 |
| D1 疑似重複提示 | S01.1 | 已符合 | 保留伺服器回傳的待覆核 ID 及人員判斷。共用聯絡資料不自動合併。 |
| D2 比對驗證證據 | S01.2 | 需修改 | 依原收件、客戶、租戶和覆核案核對來源及保留主檔。完整本人證據未投影。 |
| D3 關聯判定與影響 | S01.2 | 需修改 | 保留既有合併核准／拒絕，未預選判定，須理由、確認對象與後果。拒絕合併不等於新建主檔。缺帳號關聯命令及逐項影響表。 |
| D4 獨立覆核 | S01.2 | 需修改 | proposed 且有 decide_customer_merge 才顯示操作，送出前重查，版本變動重判，異人由 service 強制。 |
| D5 回原核對 | S01.1 | 需修改 | 覆核後重查案件與原收件。既有 service 保留 alias，未驗網站關聯及下游權益。 |
| D 例外 1 身分未明 | S01.2 | 需修改 | 提示停止新承接、走本人驗證，可關閉不送出。缺網站驗證工作及承接阻擋投影。 |
| D 例外 2 契約／款項矛盾 | S01.2 | 缺 | 提示交責任人釐清，無權威逐項歸屬／矛盾旗標，無法實作逐項禁合併及受控更正。 |

### 畫面條件差異

| 畫面與條件 | UX4 | 本次狀態與缺口 |
|---|---|---|
| S00.2 多契約並行 | 需修改 | 按 effective 列提示並行，保留逐列日期、服務數及獨立可見分區。款項與權益受來源投影限制。 |
| S00.2 限制處理中 | 需修改 | blocked 顯示中性提示，沒有載入 AML 原件。 |
| S00.2 身分疑似重複 | 已符合 | 仍依授權收件列待審案。展開後看兩個主檔引用。 |
| S00.2 資料過期 | 需修改 | stale、degraded 和可用零筆分開。列最後成功時間及重讀，缺實際到期影響清單。 |
| S01.1 可核對 | 需修改 | 收件摘要與授權檢閱，無人員完成核對操作。 |
| S01.1 無待核對項目 | 缺 | 只有指定 ID 收件讀取，沒有收件佇列 API。搜尋、申請空集合各自顯示。 |
| S01.1 文件不可讀 | 需修改 | returned 顯示來源待查、責任與解除條件，保留摘要，僅允許查原件。 |
| S01.1 資料版本已更新 | 需修改 | changed 比較前後版，舊草稿只供參考。 |
| S01.1 權限不足 | 需修改 | denied 清除敏感資料，明示重新核對權限。不得以其他客戶或租戶的收件替代。 |
| S01.2 待送出 | 需修改 | 兩種原生 modal 抽屜，使用 invalid、ActionBar、confirmImpact 及同身分版本草稿。 |
| S01.2 已有未結要求 | 缺 | 同一授權 fetcher 的在途與已知收據可鎖定，返回同案不重送。無跨工作階段、其他人或其他分頁的未結單讀取。 |
| S01.2 客戶回傳新版 | 需修改 | 回原收件比較可見版本，舊審查不自動套回。 |
| S01.2 身分仍無法確定 | 需修改 | 待釐清提示、可關閉、無權不顯示判定。正式身分查證待原卡。 |
| S01.2 通知結果待查 | 缺 | pending／unknown 顯示要求 ID 或失聯時的本地原請求鍵與時間。查詢原筆只 GET 收件，無通知回執 GET。不能從收件判斷通知成功、失敗或允許重送。 |

### 修復、負向路徑與驗證證據

`test_ui_contract.py` 由 pytest 啟動 Node 和 jsdom，執行實際 Vite 產物的 App、路由、按鈕、輸入、fetcher 與 M01 API。只替換 HTTP 邊界、捲動與原生確認和 modal 實作。下表的測試名稱是 pytest `-k` 片段。首次重現的 `fb9c7106550b762e6a47ff7a99c85b824ed9b6f0` 僅加入測試，產品與 base 相同。

| 驗收／觸發 | 修改位置及正式判準 | 重現 → 修正 | 仍需核對 |
|---|---|---|---|
| 正式入口與畫面差異 | CustomerSearch、ApplicationQueue、Customer360、styles.css 使用 FOUNDATION 與 tokens。見上表和 `application_queue`、`search_recovery` | `1dcf8dd` 佇列錯誤缺 failed，`b5fadaf` 搜尋失敗不能由共用狀態重試 → `87f9cd3` 實際重試後進同一客戶，過期／失聯不計為零 | Windows 1440×900 繁中排版、原生鍵盤與焦點未驗 |
| 文件不可讀 | LegendFlowRegistrationReceipt.sourceIssue、CorrectionForm。見 `document_unreadable`、`draft_validation` | `fb9c710` 仍可更正 → `1dcf8dd` 原件查詢及新版比較沒有 POST，另驗 checksum、必填定位與關閉草稿 | 無技術調查 API |
| 資料版本已更新 | api.Review、viewState.useReview、MergeReview。見 `version_changed`、`server_412`、`without_visible`、`merge_changed` | `fb9c710` 以 v2 送出舊判斷一次 → `1dcf8dd` 零 POST。另驗真正 POST 412 只送一次，`1f7a572` 舊讀取誤解鎖 → `b5fadaf` 等待新版後比較，舊選擇不帶入 | 僅保留工作階段同案版本摘要 |
| 通知結果待查 | api.Review.write 與 StatePanel unknown／pending。見 `unknown_notification`、`queued_request`、`gateway_failure` | `fb9c710` 斷線只報一般錯誤 → `1dcf8dd` 僅一次 POST，重查只有 GET。`1f7a572` 無 status 欄位的 502 誤判 → `b5fadaf` 依 HTTP 狀態，重查失敗再恢復仍鎖定 | 無跨登入持久鎖與通知回執，待查不推定解除 |
| 撤權、跨客戶、租戶、收件與帳號 | FetchM01Api.readReview、ReceiptContext、MergeReview。見 `receipt_must`、`account_change`、`merge_review`、`authorized_independent`、`server_412` | `1dcf8dd` 錯誤 detail 外顯及無權仍有判定按鈕 → `4b7cb26` 中性錯誤、`1f7a572` 無權無操作。`1f7a572` 送出前換人仍會 POST → `b5fadaf` 零寫入。正向異人拒絕核對 URL、If-Match 與 payload | 真實登入、跨分頁與前後端聯合驗收待原卡 |
| 同候選獨審、CI、合併 | PR head＝handoff CANDIDATE_SHA | 交 Claude2，GitHub bus 收錄同 SHA CI 與另記 merge SHA | 本表不代替獨審、CI、合併或外部驗收 |

Python 3.12.3、pytest 9.2.0、Node v22.23.5、npm 10.9.9、Vite 8.3.8。以 `cd apps/admin && npm install --offline --ignore-scripts --no-audit --no-fund --no-package-lock` 使用已快取套件，退出 0。缺少 admin 依賴時互動案例會明示 skip，需先安裝再驗證。模組與 qa 的 conftest 同名，合跑曾收集失敗（退出 2），以下分開執行。

| 命令 | 版本與實跑結果 |
|---|---|
| `python3 -m pytest tests/modules/customer_identity_application/test_ui_contract.py -q -k 'document_unreadable or version_changed or unknown_notification' --tb=short` | `fb9c710` 退出 1，3 failed → `1dcf8dd` 退出 0，3 passed |
| `python3 -m pytest tests/modules/customer_identity_application/test_ui_contract.py -q -k 'without_visible or account_change or gateway_failure or draft_validation' --tb=short` | `1f7a572` 產品加上述測試，退出 1，3 failed、1 passed → `b5fadaf` 退出 0，4 passed |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/customer_identity_application --tb=short` | `87f9cd3` 退出 0，62 passed，0 skipped，包括 17 個 App 情境 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_profile.py qa/test_ui_registry.py qa/test_ux_v5_foundation.py --tb=short` | `87f9cd3` 退出 0，46 passed，0 skipped。兩個 Python 套件各一次 Starlette/httpx 棄用警告 |
| `npm run build --prefix apps/admin`、`node --test apps/admin/tests/foundation.test.mjs` | `87f9cd3` 各退出 0，207 modules，既有大於 500 kB 的 chunk 警告，95 passed、0 skipped |
| `python3 scripts/validate_contracts.py` | `87f9cd3` 退出 0，240 operations、406 schemas、64 event contracts |

合併後由 UX5-PROFILE 按以上接回點處理 UC-01 全流程、正式來源／通知、1440×900 Windows 實機及原卡的 operational_acceptance_sha、ux_v5_acceptance_report。這次沒有啟動產品、瀏覽器測試服務或 Compose，沒有外部操作、實際通知或原卡驗收寫入。

## UX5-PROFILE-DEV-2 → UX5-PROFILE 交接（UC-01-C，S01.1／S01.2）

專用工作樹分支 `codex/ux5-profile-dev-2` 建立時 `origin/dev` 與 HEAD 同為 `c4bad8932faa6cf531d0c5a56049847be085f443`。已用 `git merge-base --is-ancestor 2dadb61e3369e38799bd83a56ffae95be15f2ca6 HEAD` 確認含前次交付（退出 0）。本卡僅接續上表的未結要求與通知回執缺口。

### M01 契約差異提案（待 DECISION／契約負責人整合）

- 沿用 `get_legendflow_registration`，即 `GET /api/v1/legendflow/registrations/{registration_id}`。提議新增選用 header `X-Include-Open-Corrections`（boolean，預設 false）。明示 true 且通過原讀取授權的 staff `cms_operator` 才附 `open_corrections`。其他收件讀者省略此欄，無收件權限 403，跨租戶 404。授權以伺服器身分及原收件的租戶、客戶和收件 ID 為準。ETag 仍為收件版本。同步入口、未選用的 GET 和 202 的回應形狀不變。
- 在 `LegendFlowRegistration.properties` 加選用欄位如下。項目按建立時間及要求 ID 排序。空陣列表示查無未結要求，省略不代表已結。舊資料無法證明原版次或唯一工作時保留 null，禁止從最新問卷推算。

```yaml
open_corrections:
  type: array
  items:
    type: object
    additionalProperties: false
    required: [request, job_id, original_registration_version]
    properties:
      request: { $ref: '#/components/schemas/RegistrationCorrectionRequest' }
      job_id: { anyOf: [{type: string, format: uuid}, {type: 'null'}] }
      original_registration_version: { anyOf: [{type: integer, minimum: 1}, {type: 'null'}] }
```

- `request_legendflow_correction` 仍須 staff `cms_operator`、原收件 If-Match 與 Idempotency-Key。同人同鍵同內容回原 202，異內容 409 `idempotency_conflict`。同收件尚有未結要求時移除建立動作，新鍵或另一承辦建立回 409 `correction_already_open`。沿用既有 409 problem。沒有結案命令，收到新版、工作完成、通知已送出都不結案。
- `RegistrationCorrectionRequest` 沿用原 schema。queued 表示排隊，retry／manual_recovery 表示待查，僅 sent 且有有效 provider_reference 可顯示原通知回執，無法據此認定客戶已讀。未修改共用 OpenAPI、產生器、事件、RBAC 表或 migration。現行收件 schema 禁止額外欄位，選用的回應須待上述差異整合後才符合共用契約。

### 驗證與接回位置

重現版 `0e11dba5cabcaaaed744deed58facf793e7ae4c3` 的產品碼與基準相同。該版在模組內先提交契約差異，再提交 Python 和 Node 反例。修正及測試版 `6bb1e7f18984bb7f0f186096566cccc7e4285995`。最終候選另含本表，以 PR head 及同版 handoff 的完整 SHA 為準。

| 情境／驗收 | 正式路徑與修正 | 重現與回歸 | 尚未涵蓋 |
|---|---|---|---|
| 登出後、另一位合格承辦查原 | M01 `http.py`、`service.py:get_legendflow_registration`、`repository.py:StoreState.open_corrections/correction_job_id`。App 依 `Customer360Screen` → `FetchM01Api.getLegendFlowRegistration` → `LegendFlowRegistrationReceipt` 讀同一授權快照 | 原 POST 202，worker 已有 sent 和回執，換 TestClient 後 GET 200 遺失原要求。新 `test_new_session_reads_original_worker_receipt_on_the_mounted_route` 核對 GET 與原 worker 資料相等。Node 重建 App、另一承辦登入均取回要求 ID、工作 ID 及原回執。舊多筆要求不合併 | 合成登入、程序內 StoreState，未驗正式 IdP、跨服務程序或資料庫持久化 |
| 排隊、失聯和等待查原 | `workers/tasks/customer_identity_application/tasks.py` 的 `LegendFlowCorrectionWorker`、`TaskRunner`、`LegendFlowCorrectionPort.lookup_correction(correction_request_id) -> str 或 None`。首次派送之外，只用原 ID 查已確認回執。缺回執、逾時或租約中斷都不重送，達上限轉人工 | 原通用 runner 可領走工作，空白回執誤標成功，未知結果未受控。新 `test_ambiguous_dispatch_only_looks_up_original_job` 與耗盡測試驗原工作及派送次數。新 UI 僅暫存原命令鍵或 202 識別與時間，重查有紀錄即由伺服器取代，不從新版推斷通知完成 | lookup 僅本地 port 及合成 adapter。外部查詢能力、重試政策、人工回復流程未驗 |
| 角色、租戶及歸屬 | 收件與更正採不同讀取範圍。接收新版時核對已驗證客戶。`api.ts:readReview` 複核每筆要求的租戶、客戶和收件 | 舊 App 未核對內層歸屬。新測試涵蓋未登入、非承辦、同 actor 撤權重播、跨租戶、同客戶不同收件、不同客戶換綁、重查撤權及三種錯置資料。拒絕後無原回執或操作 | 未驗正式 PG/RLS |
| 併發、同鍵及失敗回滾 | `request_legendflow_correction` 在既有 `_run_command` 授權及冪等檢查後，同一交易內查未結、寫要求、工作、稽核及回應。沒有新增事件 | 原併發 202／202 → 202／409。注入稽核故障後完整快照不變。同鍵重播保留原 202，異內容 409，失效版 412。預檢遇到另一承辦已建單零 POST，競爭 409 只讀原筆並保留自己的未送出草稿 | 使用模組 InMemoryRepository 與原工作，未新增 SQL migration |
| 新版仍待人工核對 | `domain.py:RegistrationCorrectionRequest.original_registration_version` 凍結原收件版次，與通知版次、問卷標籤分列。`types.ts:OpenCorrection` 與 `OriginalCorrection` 顯示原要求 | Q-02 到達後仍保留 Q-01 的要求與通知，核對新版只切換比較視圖，無新建、重送或結案 | 人員完成核對、補充與結案命令留原卡 |
| 同候選驗證 | 下表列本機命令。Claude2 唯讀獨審及 GitHub bus 的同 SHA CI、merge 各自留證 | 不以本機通過推定獨審、CI 或合併 | 合併後接回 UX5-PROFILE 的 UC-01-C 與 S01.1／S01.2。完整 UC-01、Windows 實機、正式接線、operational_acceptance_sha 和 ux_v5_acceptance_report 保留 |

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1、Node v22.23.5、npm 10.9.9、Vite 8.3.8。先執行 `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false --prefer-offline`，退出 0。以下從工作樹根目錄設定 `t=tests/modules/customer_identity_application`。Python 與 Node 各自執行，表內成功結果均無 skip。Node 經 Vite 記憶體建置與 jsdom 執行正式 App，只替換 HTTP 邊界和原生視窗功能，缺套件會直接失敗。後端走組裝的 FastAPI TestClient、M01Controller 及原 worker，使用合成身分、證據和供應商。

| 命令 | 實跑證據 |
|---|---|
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q "$t/test_ux5_correction_recovery.py" --tb=short -o faulthandler_timeout=45` | `0e11dba` 退出 1，9 failed → `170fec3` 退出 0，9 passed。補歷史資料及人工回復案例後 `6bb1e7f` 退出 0，11 passed |
| `node --test "$t/ux5-correction-recovery.test.mjs"` | `0e11dba` 退出 1，7 failed → `76405a6` 退出 0，7 passed。補失聯即時恢復及 409 競爭後 `6bb1e7f` 退出 0，9 passed |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -vv "$t/test_contract_worker_http.py" --tb=short -o faulthandler_timeout=45 --durations=5` | `2b2ddd4` 整檔退出 0，24 passed，3.41 秒。最慢 `test_wire_responses_validate_against_openapi_1_0` 2.56 秒，路由掛載 0.39 秒，清單授權 0.01 秒。逐案通過至最後一項 `test_company_rejection_keeps_the_customer_an_applicant`，沒有逾時。先前中止的實際停點無從本輪重現，未沿用舊單案結果 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -vv "$t" --tb=short -o faulthandler_timeout=45 --durations=6` | `76405a6` 退出 1，70 passed、1 failed，失聯後查詢原筆與自動 GET 重疊。修正為自動重讀完才提供手動查詢，`2b2ddd4` 前以 `PYTHONPATH=.:apps/api/src python3 -m pytest -q "$t/test_ui_contract.py" -k 'unknown_notification or gateway_failure or queued_request' --tb=short` 驗證 3 passed、17 deselected，退出 0。`6bb1e7f` 整套退出 0，73 passed，53.30 秒 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_profile.py --tb=short -o faulthandler_timeout=60 --durations=3` | `6bb1e7f` 退出 0，13 passed，38.30 秒，其中 seeded_profile_app 初始準備 32.80 秒。使用 TestClient 的套件各有一次 Starlette/httpx 棄用警告 |
| `npm run build --prefix apps/admin` | `6bb1e7f` 退出 0，207 modules，保留大於 500 kB 的 chunk 警告 |
| `python3 scripts/validate_contracts.py`、`python3 scripts/check_public_repository.py` | `6bb1e7f` 皆退出 0。共用基準 240 operations、406 schemas、64 events，不涵蓋選用提案。公開倉庫檢查 1395 檔 |

未啟動產品、預覽或瀏覽器測試服務、Compose，未操作外部專案或實際通知。LegendFlow 仍為 `NOT_CONNECTED`。UX5-PROFILE 的原交付、候選及驗收紀錄未變更。
