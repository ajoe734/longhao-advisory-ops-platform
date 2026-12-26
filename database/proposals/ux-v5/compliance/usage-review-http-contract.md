# UC-18-B 使用審查 HTTP 契約

UX5-COMPLIANCE-DEV-16 接回 [UX5-COMPLIANCE](../../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) 的 S18.2。路由在 [http.py](../../../../apps/api/src/modules/compliance/http.py)，領域規則見[使用比對契約](usage-review-contract.md)，保存與事件見[持久化契約](persistence-contract.md)，實測見[驗收紀錄](../../../../tests/modules/compliance/ux5-usage-review-http.md)。

**路由已掛載並列入 `api/openapi.yaml`，S18.2 畫面已接線。** 活動支出僅在取得可信分攤時出現。角色沿用現有名稱，待 RBAC 權責人核定。

## 1. 路徑與角色

前綴為 `/api/v1/compliance/materials/{material_id}`。

| 方法與路徑 | operation_id | 角色 | 本文 | 成功 |
| --- | --- | --- | --- | --- |
| POST `/uses`（既有） | `record_compliance_material_use` | marketing | `ComplianceMaterialUseRequest`，未變 | 201，`ComplianceMaterial` |
| GET `/usage-review` | `get_compliance_usage_review` | marketing、compliance_reviewer、compliance_supervisor、internal_auditor | 無 | 200，審查投影 |
| POST `/usage-review/takedowns` | `request_compliance_usage_takedown` | marketing、compliance_reviewer、compliance_supervisor | `case_id`、`target_id`、`reason` | 200，審查投影 |
| POST `/usage-review/takedown-checks` | `recheck_compliance_usage_takedown` | 同上 | `case_id`、`target_id` | 200，審查投影 |
| POST `/usage-review/takedown-verifications` | `verify_compliance_usage_takedown` | compliance_reviewer、compliance_supervisor | `case_id`、`target_id`、`stopped_at`、`reason`、`evidence_asset_id` | 200，審查投影 |
| POST `/usage-review/escalations` | `escalate_compliance_usage_case` | 同上 | `case_id`、`reason` | 200，審查投影 |
| POST `/usage-review/filings` | `record_compliance_usage_filing` | 同上 | `subject_id`、`requirement`、`basis`、`receipt_asset_id` | 200，審查投影 |
| POST `/usage-review/use-checks` | `recheck_compliance_material_use` | marketing、compliance_reviewer、compliance_supervisor | `use_id` | 200，審查投影 |
| POST `/usage-review/confirmations` | `confirm_compliance_material_use` | compliance_reviewer、compliance_supervisor | `use_id`、`reason`、`evidence_asset_id` | 200，審查投影 |
| POST `/usage-review/closures` | `close_compliance_usage_deviation` | compliance_reviewer、compliance_supervisor | `case_id`、`reason`、`evidence_asset_id` | 200，審查投影 |

- 撤回核准沿用既有的 POST `/decisions`。仍在線的位置會在同一命令內列入審查，呼叫端須再讀 `/usage-review`。
- 偏離沒有獨立的登錄端點。登錄使用時，服務以受信來源的實際內容與核准版比對，不符即開案。請求不能自稱相符或偏離。
- **`/uses` 判定為偏離時仍回 201**，本文是公開素材，`uses` 不含這一筆，`allowed_actions` 也不再有 `record_compliance_material_use`。呼叫端必須再讀 `/usage-review` 才知道開了案。
- 止用只登記要求，**不會通知任何通路**。
- 合成通路的 `takedown` 回執必須帶原 `request_id`、`channel` 及 `placement_ref`。同一版位的其他撤回要求仍待各自的回執。
- 結案者不得是素材製作者、使用登錄人、止用提出人或回執所載執行人，即使同時具備覆核角色。

## 2. 審查投影

GET 與八個命令回傳同一結構，欄位由 `usage_review.view` 決定：

| 欄位 | 內容 |
| --- | --- |
| `material_id`、`version` | 素材與聚合版號，與 `ETag` 相同 |
| `new_use_blocked` | 有未結案件時為 true |
| `uses[]` | 所有使用事實，另附 `content_status`（`matched`、`deviated`、`content_unverified`）、`deviation_id`、`match`、`filing`、`checks`、`confirmation` |
| `deviations[]` | `id`、`kind`（`deviation`、`withdrawal`）、`state`、`withdrawal`、`filing`、`escalation`、`opened_at`、`use`、`approval`（核准版次、摘要、內容雜湊與決定）、`observations`（讀回的實際內容、雜湊與差異）、`readback_reference`、`targets`、`takedown_summary`、`closure` |
| `matched_metrics_by_source` | 只計相符使用的成效 |
| `allowed_actions[]` | 目前讀取者可執行的 `action`、`subject_id`、`target_id`，依角色、獨立性與狀態計算。不同讀取者結果不同 |
| `policy_status` | 申報類型、保存期限、有效期，固定為 `TBD` |

核准原文不在投影內，由 `GET /materials/{material_id}` 的 `versions[]` 取得，兩邊以 `revision_sha256` 對應。

### 最新查詢與原命令結果

同一筆使用的 `match` 保存最近一次相符的內容。若最新一次重查無足夠資料，`content_status` 回到 `content_unverified`。S18.2 顯示歷史相符紀錄，暫停確認，並從 `matched_metrics_by_source` 排除該筆。再次讀到相符內容後才恢復。已發現的偏離仍走止用流程。來源故障回 503，不能據此改寫核對結論。

GET 通過原角色、租戶與素材可見性檢查，離開儲存交易後，才由 [HandoffPort](../../../../apps/api/src/modules/compliance/handoffs.py) 讀取以下結果。這些讀取不改寫素材版本、使用成本、申報、事故轉出或原命令收據。要核對最新結果，須重新讀取 GET。

| 資料 | 歸屬與顯示條件 | 未收到資料 |
| --- | --- | --- |
| UC-21 事故受理 | `accepted_incident` 依租戶、素材及轉出編號取得受理。時間須在轉出與查詢之間。顯示既有 `escalation.incident_ref`，不自動結案 | 保留空值與轉出紀錄 |
| UC-15 活動分攤 | `activity_expense` 依租戶、素材、使用編號取得該活動分攤，再比對來源碼。`uses[].expense` 包含 `voucher_id`、正整數 `allocation_version` 與非負整數 `amount_twd_cents`。與登錄成本不同時提示財會核對 | 省略 `expense`，不把缺憑證算作實支零元 |

受信宿主可用 `PlatformRuntime.bootstrap(compliance_handoffs=reader)` 注入獨立的 `HandoffPort`。此入口只讀本地投影，不能建立支出、發送通知或代替 UC-21 受理。組裝時一次選定來源。無資料時保留未核對狀態，錯置、時間不符、金額越界或來源讀取故障（`OSError`）回 503 `COMPLIANCE_HANDOFF_UNAVAILABLE`，兩者都不改查通路宣告。

只有合成環境且未指定獨立讀取來源時，才由合成通路提供測試資料。開發入口限平台管理者宣告。UC-15 的 `payables.ports.Voucher` 有憑證層級的總額及分攤版次，欠缺逐筆使用的來源碼與已確認分攤。UC-21 的 `recovery.security_incident_ports.Impact` 有事故編號及影響版本，欠缺依素材、轉出編號核對的受理時間與收據。兩個正式來源均未接通。

本卡新增的 `ComplianceReviewedUse` 已納入選填的 `expense`。S18.2 讀取該欄位，舊回應仍合法。命令輸入、事件、資料表與權限不變。[回應驗證](../../../../tests/modules/compliance/test_ux5_subflow_behavior.py) 使用 `ComplianceUsageReview` 檢查含分攤的 GET，並比對使用與轉出命令的原收據。

## 3. 標頭

| 標頭 | 規則 |
| --- | --- |
| `If-Match` | 每個 POST 必填，格式為 `"<正整數版號>"`，不接受弱標記、多值或 `*` |
| `Idempotency-Key` | 每個 POST 必填，沿用平台格式。同鍵同文回原結果，且不再查詢來源 |
| `ETag`（回應） | 目前版號，供下一個命令使用 |
| `Idempotency-Replayed`（回應） | 命令回應為 `true` 或 `false` |
| `X-Actor-Id`、`X-Tenant-Id`（回應） | 只在 GET，為已驗證的讀取者 |

## 4. 錯誤碼

依序檢查身分、角色、`If-Match`、JSON、本文、原鍵格式、素材是否存在、原鍵是否已用過、版本，最後才是案件規則。所以同鍵重送不受目前版本影響。

| 狀態 | 代碼 | 情況 |
| --- | --- | --- |
| 400 | `COMPLIANCE_INVALID_JSON` | 本文不是 JSON |
| 401 | `AUTHENTICATION_REQUIRED` | 未驗證 |
| 403 | `AUTHORIZATION_DENIED`、`COMPLIANCE_PRINCIPAL_TYPE_DENIED` | 角色不符、非真人 |
| 403 | `COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED` | 涉案人員自行複驗，另留拒絕稽核 |
| 404 | `COMPLIANCE_MATERIAL_NOT_FOUND` | 不存在或屬其他租戶，兩者回應相同 |
| 404 | `COMPLIANCE_DEVIATION_NOT_FOUND`、`COMPLIANCE_TAKEDOWN_TARGET_NOT_FOUND` | 同租戶素材內查無案件或位置 |
| 409 | `COMPLIANCE_USAGE_DEVIATION_OPEN` | 案件未結，新使用遭拒 |
| 409 | `COMPLIANCE_TAKEDOWN_ALREADY_REQUESTED`、`COMPLIANCE_TAKEDOWN_NOT_REQUESTED`、`COMPLIANCE_TAKEDOWN_ALREADY_CONFIRMED` | 止用順序不符 |
| 409 | `COMPLIANCE_TAKEDOWN_INCOMPLETE`、`COMPLIANCE_DEVIATION_CLOSED`、`COMPLIANCE_REVIEW_EVIDENCE_REUSED` | 不能結案 |
| 409 | `COMPLIANCE_FILING_INCOMPLETE`、`COMPLIANCE_TAKEDOWN_LOOKUP_REQUIRED`、`COMPLIANCE_ESCALATION_NOT_NEEDED`、`COMPLIANCE_CASE_ALREADY_ESCALATED`、`COMPLIANCE_USAGE_CONTENT_UNVERIFIED`、`COMPLIANCE_ACTIVITY_EVIDENCE_MISSING`、`COMPLIANCE_USE_ALREADY_CONFIRMED` | 前置未齊或已完成 |
| 422 | `COMPLIANCE_TAKEDOWN_TIME_INVALID` | 核驗的停止時間早於最後看到上線的時間，或在未來 |
| 409 | `IDEMPOTENCY_PAYLOAD_CONFLICT` | 同鍵異文 |
| 412 | `STALE_AGGREGATE_VERSION` | 版本不是目前版本 |
| 422 | `COMPLIANCE_ETAG_INVALID` | `If-Match` 格式錯誤 |
| 422 | `COMPLIANCE_INVALID_REQUEST`、`COMPLIANCE_REQUIRED_TEXT` | 本文不符契約，含多餘欄位 |
| 428 | `COMPLIANCE_IF_MATCH_REQUIRED`、`IDEMPOTENCY_KEY_REQUIRED` | 缺少標頭，或原鍵格式不符 |
| 503 | `COMPLIANCE_USAGE_SOURCE_UNAVAILABLE`、`COMPLIANCE_USAGE_SOURCE_INVALID` | 來源故障或回傳不符，零寫入，可用原鍵再試 |
| 503 | `COMPLIANCE_PERSISTENCE_UNAVAILABLE`、`COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE` | 儲存或附件來源未就緒 |

`/uses` 的其他既有錯誤碼不變。

## 5. 組裝

受信來源由宿主以 `PlatformRuntime.bootstrap(compliance_usage_source=...)` 提供，`register` 組裝時讀取一次，請求無法指定。介面為 `usage_review.UsageSourcePort`。合成環境未提供時使用 `SyntheticChannel`，只回傳開發端點宣告過的內容，未宣告即為 `content_unverified`。正式組裝沒有預設來源。

來源目前仍在交易內讀取。**注入真實來源前，必須改為先讀取再開交易**，見[持久化契約](persistence-contract.md#接線前須處理)。

## 6. 畫面規則

- 登錄使用後一律重讀 `/usage-review`，不把 201 顯示為「符合核准」。
- 分列待撤回、結果未知、已確認停止。未知不顯示為已停止，讀取失敗不顯示為沒有使用。
- 可用動作只依 `allowed_actions`，畫面不自行判定獨立性。
- 遇 412 重讀比較後由使用者重新確認。結果未知時以原鍵查收據，不重送。

## 7. 待核定

申報類型、保存期限、有效期及核決層級由法遵核定，本契約不設數值。止用命令的角色與其他未決事項見[使用比對契約](usage-review-contract.md#6-待核定)。

申請人在版本上填 `valid_from` 與 `valid_until`，時間採 UTC，起點必須早於終點。兩者都省略只允許保留草稿，須另立新版才能送審。既有缺期間的送審件可退回，不能核准。舊核准仍可供稽核或撤回，不能新增使用或補作確認。核准可早於起點，只有在含起迄兩端的申請期間內才能登錄合格使用。逾期仍在線的通路若有來源證據，按偏離案件追蹤。合成正向案例的日期不作為系統預設。
