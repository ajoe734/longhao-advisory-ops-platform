# M04 受限申報 HTTP 契約提案

UX5-AML-DEV-4 接回 [UX5-AML W04、UC-17-C／S17.3](../../../../project/ux-v5-workpackets/UX5-AML.md)。以下供 API、授權及平台 steward 審查。基線為 DEV-3 [服務](../../../../apps/api/src/modules/aml_cft/service.py)、[申報規則](../../../../apps/api/src/modules/aml_cft/filing.py)與[紀錄型別](../../../../apps/api/src/modules/aml_cft/domain.py)。DEV-7 已由 M04 `ROUTES` 經 `plugin.register` 接入標準應用，見[原生入口驗證](../../../../tests/modules/aml_cft/ux5-filing-native-entry.md)。共用 App、中央 OpenAPI、產生器、RBAC、事件與 migration 未改。

## 模組已掛載、中央待登錄的操作

基底 `/api/v1`，兩者共用 `/aml/cases/{aml_case_id}/filing`，`aml_case_id` 為必填 UUID，無查詢參數。使用 `staffBearer`、`tenant_and_scope`。每次由 `plugin._context_resolver` 經認證器取得當下可用身分，交服務核對員工、角色與同租戶案件。瀏覽器不能指定租戶、操作者、職權、回執或通路。下列角色僅反映現有服務，正式申報資格、職責、留存及通路仍待 BIZ-AML-01 核定。

| 方法及 operationId | 輸入及權限 | 成功回應 |
| --- | --- | --- |
| POST `command_aml_filing` | 必填 JSON `AmlFilingCommand`。必填 `If-Match` 強整數 ETag（案件版本），`Idempotency-Key` 符合 `^[A-Za-z0-9._:-]{8,128}$`。依 action 限定角色 | 200 或待查 202，`AmlFilingSummary`，`Idempotency-Replayed` 為 true 或 false |
| GET `get_aml_filing` | 無本文、無需前置版本或命令鍵。限 aml_officer 或 aml_supervisor，案件調閱授權不含此查詢 | 200 `AmlFilingHistory`。無稿時 revisions 為空陣列。只讀已存歷史並留調閱稽核，不聯絡通路 |

沿用 [OpenAPI](../../../../api/openapi.yaml) 的 CorrelationId、IfMatch、IdempotencyKey、Problem。標準應用一律使用 middleware 產生的 UUID，即使傳入 `X-Correlation-Id` 亦然。成功回傳 JSON、該追蹤 ID 與 `ETag`（引號包住回應頂層 version）。GET 為當前案件版本，POST 重播可為較早版本。錯誤使用 `application/problem+json`。受限回應須禁止快取、一般紀錄及匯出。M04 將 `request.state.correlation_id` 傳入 controller，供稽核、事件及 Problem 使用。共用 middleware 回傳同一 ID 及 `Cache-Control: no-store`。

| action | 權限及欄位語義 | 執行結果 |
| --- | --- | --- |
| draft | aml_officer。content 保留逐字全文。restricted_evidence_ids 依序逐一驗同案、同租戶、受限全文摘要且不得重複 | 新增 draft，保留舊版 |
| return、approve | aml_supervisor，排除案件承辦及歷次建稿人。revision 和 document_sha256 指向最新未決稿，reason 為非空理由 | returned 等新稿，approved 綁核決摘要及案件版本 |
| submit | aml_officer。revision 和 approval_sha256 指向有效核准版本，重核證據 | 先提交意圖，後聯絡通路。無權威回執為 pending，取得回執後為 accepted 或 correction_required |
| correct | aml_officer。correction_of 指向有回執的最新版本，須更動全文或附件 | 另建 draft，保留原回執連結，須重核後才能再提交 |

## OpenAPI 3.1 schema 增量

以下 YAML 可獨立取出驗證合成 HTTP 資料。所有欄位依 required 提供，無值仍保留明列可空的欄位。版次及案件版本皆為正整數，時間由 `wire_time` 輸出 UTC，摘要為小寫 SHA-256。document.evidence 是有序的二元陣列清單，每組依序為資產 UUID、全文摘要。回執識別是通路字串，與本地 submission_id UUID 分開。

```yaml
components:
  schemas:
    AmlFilingCommand:
      oneOf:
        - type: object
          additionalProperties: false
          required: [action, content, restricted_evidence_ids]
          properties:
            action: {const: draft}
            content: &text {type: string, pattern: '\S'}
            restricted_evidence_ids: &refs
              type: array
              minItems: 1
              uniqueItems: true
              items: &uuid {type: string, format: uuid}
        - type: object
          additionalProperties: false
          required: [action, content, restricted_evidence_ids, correction_of]
          properties:
            action: {const: correct}
            content: *text
            restricted_evidence_ids: *refs
            correction_of: &version {type: integer, minimum: 1}
        - type: object
          additionalProperties: false
          required: [action, revision, document_sha256, reason]
          properties:
            action: {enum: [approve, return]}
            revision: *version
            document_sha256: &sha {type: string, pattern: '^[a-f0-9]{64}$'}
            reason: *text
        - type: object
          additionalProperties: false
          required: [action, revision, approval_sha256]
          properties:
            action: {const: submit}
            revision: *version
            approval_sha256: *sha
    AmlFilingSummary:
      type: object
      additionalProperties: false
      required: [version, revision, state, document_sha256, approval_sha256, submission_id, receipt]
      properties: &summary
        version: *version
        revision: *version
        state: {enum: [draft, returned, approved, pending, accepted, correction_required]}
        document_sha256: *sha
        approval_sha256: {anyOf: [*sha, {type: 'null'}]}
        submission_id: {anyOf: [*uuid, {type: 'null'}]}
        receipt:
          type: [object, 'null']
          additionalProperties: false
          required: [tenant_id, submission_id, provider, approval_sha256, receipt_id, outcome]
          properties:
            tenant_id: *uuid
            submission_id: *uuid
            provider: *text
            approval_sha256: *sha
            receipt_id: *text
            outcome: {enum: [accepted, correction_required]}
    AmlFilingHistory:
      type: object
      additionalProperties: false
      required: [version, revisions]
      properties:
        version: *version
        revisions:
          type: array
          items:
            type: object
            additionalProperties: false
            required: [version, revision, state, document_sha256, approval_sha256, submission_id, receipt,
                       document, decision, intent, received_at]
            properties:
              <<: *summary
              document:
                type: object
                additionalProperties: false
                required: [tenant_id, case_id, revision, maker_id, created_at, content, evidence,
                           correction_of, original_receipt_id]
                properties:
                  tenant_id: *uuid
                  case_id: *uuid
                  revision: *version
                  maker_id: *uuid
                  created_at: &time {type: string, format: date-time}
                  content: *text
                  evidence:
                    type: array
                    minItems: 1
                    items:
                      type: array
                      minItems: 2
                      prefixItems: [*uuid, *sha]
                      items: false
                  correction_of: {anyOf: [*version, {type: 'null'}]}
                  original_receipt_id: {anyOf: [*text, {type: 'null'}]}
              decision:
                type: [object, 'null']
                additionalProperties: false
                required: [document_sha256, reviewer_id, decided_at, case_version, decision, reason]
                properties:
                  document_sha256: *sha
                  reviewer_id: *uuid
                  decided_at: *time
                  case_version: *version
                  decision: {enum: [approve, return]}
                  reason: *text
              intent:
                type: [object, 'null']
                additionalProperties: false
                required: [tenant_id, submission_id, provider, approval_sha256, submitted_by, submitted_at]
                properties:
                  tenant_id: *uuid
                  submission_id: *uuid
                  provider: *text
                  approval_sha256: *sha
                  submitted_by: *uuid
                  submitted_at: *time
              received_at: {anyOf: [*time, {type: 'null'}]}
```

`filing.summary` 回傳該申報版最後異動的案件 version。僅 approve 後有 approval_sha256，提交後有 submission_id，已回存才有 receipt。`filing.detail` 逐版加上原稿、決定、意圖、回存時點。decision、intent、received_at 在各自成立前為 null，補正來源及原收件識別成對存在。核決的 case_version 保持核決當下值。不得將明細加入一般案件、clearance、通用稽核、CRM 或搜尋。

## 查原、拒絕與整合條件

- 只允許同租戶原提交人仍具權時，以原案件、原鍵、原 If-Match 和原 submit 本文呼叫同一 POST。新追蹤 ID 不改變請求摘要。待查只以原意圖的租戶、通路及 submission_id 查原。查無、失聯或回執不符維持 202，已回存直接讀回該版，即使後來已補正。不得新增重送、替換回執或以 GET 觸發寫入的操作。
- 401 未認證、403 無權或違反分工、404 同租戶無此案件。409 含同鍵異文或更改原版本、已鎖定、核決不符、無效補正。新鍵舊版回 412 並帶 current_version，缺 If-Match 回 428。異常格式、缺少或無效命令鍵、非法欄位回 422。無通路首次提交回 503。共用入口另保留 400、429。拒絕不回傳原稿或回執。
- 意圖與回執為兩次獨立業務交易。每次成功各寫一筆案件版本、冪等紀錄、稽核及既有 `aml.case_changed` v1 受限事件。調閱、拒絕及無異動重播不產生業務事件。拒絕與格式錯誤的稽核差異見[驗證紀錄](../../../../tests/modules/aml_cft/ux5-filing-http.md)。
- 待 steward 核定後再一併整合產生器、catalog、fixtures、角色矩陣、身分、錯誤及追蹤契約。持久化沿 [DEV-3 提案](filing-lifecycle-contract.md) 驗 PG、RLS、回滾、並行、程序重啟及原鍵壽命。真實通路驗簽、人工收件證明、S17.3 畫面與母卡驗收另行辦理。
