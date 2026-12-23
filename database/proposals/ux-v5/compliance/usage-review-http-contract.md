# UC-18-B 使用審查 HTTP 契約

UX5-COMPLIANCE-DEV-16 接回 [UX5-COMPLIANCE](../../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) 的 S18.2。路由在 [http.py](../../../../apps/api/src/modules/compliance/http.py)，領域規則見[使用比對契約](usage-review-contract.md)，保存與事件見[持久化契約](persistence-contract.md)，實測見[驗收紀錄](../../../../tests/modules/compliance/ux5-usage-review-http.md)。

**路由已掛載，尚未列入 `api/openapi.yaml`，畫面也未接線。** 角色沿用現有名稱，待 RBAC 權責人核定。正式組裝的 PostgreSQL 模式在事件登錄前仍不能保存偏離，見第 5 節。

## 1. 路徑與角色

前綴為 `/api/v1/compliance/materials/{material_id}`。

| 方法與路徑 | operation_id | 角色 | 本文 | 成功 |
| --- | --- | --- | --- | --- |
| POST `/uses`（既有） | `record_compliance_material_use` | marketing | `ComplianceMaterialUseRequest`，未變 | 201，`ComplianceMaterial` |
| GET `/usage-review` | `get_compliance_usage_review` | marketing、compliance_reviewer、compliance_supervisor、internal_auditor | 無 | 200，審查投影 |
| POST `/usage-review/takedowns` | `request_compliance_usage_takedown` | marketing、compliance_reviewer、compliance_supervisor | `case_id`、`target_id`、`reason` | 200，審查投影 |
| POST `/usage-review/takedown-checks` | `recheck_compliance_usage_takedown` | 同上 | `case_id`、`target_id` | 200，審查投影 |
| POST `/usage-review/closures` | `close_compliance_usage_deviation` | compliance_reviewer、compliance_supervisor | `case_id`、`reason`、`evidence_asset_id` | 200，審查投影 |

- 偏離沒有獨立的登錄端點。登錄使用時，服務以受信來源的實際內容與核准版比對，不符即開案。請求不能自稱相符或偏離。
- **`/uses` 判定為偏離時仍回 201**，本文是公開素材，`uses` 不含這一筆，`allowed_actions` 也不再有 `record_compliance_material_use`。呼叫端必須再讀 `/usage-review` 才知道開了案。
- 止用只登記要求，**不會通知任何通路**。
- 結案者不得是素材製作者、使用登錄人、止用提出人或回執所載執行人，即使同時具備覆核角色。

## 2. 審查投影

GET 與三個命令回傳同一結構，欄位由 `usage_review.view` 決定：

| 欄位 | 內容 |
| --- | --- |
| `material_id`、`version` | 素材與聚合版號，與 `ETag` 相同 |
| `new_use_blocked` | 有未結案件時為 true |
| `uses[]` | 所有使用事實，另附 `content_status`（`matched`、`deviated`、`content_unverified`）、`deviation_id`、`match` |
| `deviations[]` | `id`、`state`、`opened_at`、`use`、`approval`（核准版次、摘要、內容雜湊與決定）、`observations`（讀回的實際內容、雜湊與差異）、`readback_reference`、`targets`、`takedown_summary`、`closure` |
| `matched_metrics_by_source` | 只計相符使用的成效 |
| `policy_status` | 申報類型、保存期限、有效期，固定為 `TBD` |

核准原文不在投影內，由 `GET /materials/{material_id}` 的 `versions[]` 取得，兩邊以 `revision_sha256` 對應。

## 3. 標頭

| 標頭 | 規則 |
| --- | --- |
| `If-Match` | 四個 POST 必填，格式為 `"<正整數版號>"`，不接受弱標記、多值或 `*` |
| `Idempotency-Key` | 四個 POST 必填，沿用平台格式。同鍵同文回原結果，且不再查詢來源 |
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
| 409 | `IDEMPOTENCY_PAYLOAD_CONFLICT` | 同鍵異文 |
| 412 | `STALE_AGGREGATE_VERSION` | 版本不是目前版本 |
| 422 | `COMPLIANCE_ETAG_INVALID` | `If-Match` 格式錯誤 |
| 422 | `COMPLIANCE_INVALID_REQUEST`、`COMPLIANCE_REQUIRED_TEXT` | 本文不符契約，含多餘欄位 |
| 428 | `COMPLIANCE_IF_MATCH_REQUIRED`、`IDEMPOTENCY_KEY_REQUIRED` | 缺少標頭，或原鍵格式不符 |
| 503 | `COMPLIANCE_USAGE_SOURCE_UNAVAILABLE`、`COMPLIANCE_USAGE_SOURCE_INVALID` | 來源故障或回傳不符，零寫入，可用原鍵再試 |
| 503 | `COMPLIANCE_USAGE_REVIEW_PERSISTENCE_UNAVAILABLE` | PostgreSQL 模式尚無已登錄事件 |
| 503 | `COMPLIANCE_PERSISTENCE_UNAVAILABLE`、`COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE` | 儲存或附件來源未就緒 |

`/uses` 的其他既有錯誤碼不變。

## 5. 組裝

受信來源由宿主在 `PlatformRuntime` 子類別設定 `compliance_usage_source`，`register` 組裝時讀取一次，請求無法指定。介面為 `usage_review.UsageSourcePort`。未設定時行為與先前相同，使用一律為 `content_unverified`，不會自動發現偏離。

[使用比對契約](usage-review-contract.md)與[持久化契約](persistence-contract.md)原先禁止在 HTTP 服務注入來源，理由是使用命令的回應會多出 `usage_review`。現在 `/uses` 與 `command-receipts:lookup` 都只回公開素材，**這項限制已解除**。同處要求的「先讀取來源再開交易」仍未完成，**注入真實來源前必須處理**。兩份文件不在本卡範圍，未改。

## 6. 後續接線

### 服務與平台

1. **事件**：登錄 `compliance.usage_review_changed`，欄位見[持久化契約](persistence-contract.md#待核定的事件契約)。登錄後正式 PostgreSQL 組裝即可保存偏離，HTTP 不必再改。
2. **收據查原**：`command-receipts:lookup` 對三個新命令及偏離的使用仍回 `unknown`，因為服務沒有對應的歷史比對規則。目前以原鍵重送取得原結果。
3. **可用動作**：審查投影沒有 `allowed_actions`，須由服務依角色、案件狀態及獨立性提供。HTTP 層沒有自行推算。
4. **組裝參數**：`PlatformRuntime.bootstrap` 沒有來源參數，目前需要子類別。

### OpenAPI

在 `api/build_contracts.py` 登錄後重新產生：

- 四個新操作，標籤 M14。三個 POST 設 `cas=True`、`status=200`，事件為 `compliance.usage_review_changed`。
- 請求 `ComplianceUsageTakedownRequest`、`ComplianceUsageTakedownCheck`、`ComplianceUsageClosure`，欄位與長度以 `usage_review.VALIDATORS` 為準，不允許其他欄位。
- 回應 `ComplianceUsageReview`，欄位如第 2 節。
- `record_compliance_material_use` 的摘要須說明偏離時的 201。
- `qa/test-catalog.json` 的 `UAT-UX4-COMPLIANCE-*` 須涵蓋新 `operation_id`，否則 `test_compliance_admin_entry_and_uat_catalog` 會失敗。

### S18.2 畫面

- 登錄使用後，一律重讀 `/usage-review`，不可把 201 顯示為「符合核准」。
- 並列核准原文與 `observations[].content`，標出 `differences`。
- 依 `takedown_summary` 分列待止用、已止用、未知。未知不得顯示為已停止。
- 止用按鈕應寫明只登記要求。結案文字不得表示申報完成。
- 遇 412 重讀後由使用者重新確認。遇 503 或連線中斷，以原鍵與原文重送。
- 在 `allowed_actions` 補上前，畫面以伺服器回應為準，不自行判定獨立性。

## 7. 待核定

申報類型、保存期限、有效期及核決層級由法遵核定，本契約不設數值。止用命令的角色與其他未決事項見[使用比對契約](usage-review-contract.md#6-待核定)。
