# M01 網站收件清單 HTTP 契約提案

UX5-PROFILE-DEV-6 接回 [UX5-PROFILE W01](../../../../project/ux-v5-workpackets/UX5-PROFILE.md) 的 UC-01-A、S00.2／S01.1。**已由 UX5-PROFILE 登錄至 [OpenAPI](../../../../api/openapi.yaml)，並加入人工核對進度等欄位；契約以 OpenAPI 為準，以下保留當時的提案。** [隔離驗證](../../../../tests/modules/customer_identity_application/ux5-registration-queue-http.md)只涵蓋 M01 controller 與測試掛載。保留 [DEV-5 的清單語義](../../../../tests/modules/customer_identity_application/ux5-registration-queue.md)及既有詳情、收件和更正命令。

## 提交給契約維護者的增量

以下為 OpenAPI 3.1 增量，引用[現有共用元件](../../../../api/openapi.yaml)。外部路徑為 `GET /api/v1/legendflow/registrations`。平台只加一次 `/api/v1`。無 path 參數、request body、事件、版本前提或冪等鍵。

```yaml
paths:
  /legendflow/registrations:
    get:
      operationId: list_legendflow_registrations
      summary: 依目前權限列出網站註冊收件最新版本
      tags: [M01]
      security: [{staffBearer: []}]
      x-module: M01
      x-allowed-roles: [cms_operator, cms_supervisor, kyc_reviewer, suitability_reviewer, internal_auditor, platform_admin]
      x-resource-ownership: tenant_and_scope
      x-audit-action: m01.list_legendflow_registrations
      x-idempotency-required: false
      parameters:
        - $ref: '#/components/parameters/CorrelationId'
        - $ref: '#/components/parameters/Cursor'
        - $ref: '#/components/parameters/Limit'
        - in: query
          name: state
          required: false
          schema: &receiptState
            type: string
            enum: [unsubmitted, sync_failed, attachment_unreadable, data_inconsistent, validated]
        - in: query
          name: customer_id
          required: false
          schema: {type: string, format: uuid}
        - in: query
          name: has_open_correction
          required: false
          description: 僅 cms_operator 可用，省略時不篩選，明示 false 時只取無未結要求的收件
          schema: {type: boolean}
      responses:
        '200':
          description: 本租戶符合條件的收件摘要
          headers:
            X-Correlation-Id:
              schema: {type: string, format: uuid}
          content:
            application/json:
              schema: {$ref: '#/components/schemas/LegendFlowRegistrationSummaryPage'}
        '400': {$ref: '#/components/responses/Error400'}
        '401': {$ref: '#/components/responses/Error401'}
        '403': {$ref: '#/components/responses/Error403'}
        '409': {$ref: '#/components/responses/Error409'}
        '422': {$ref: '#/components/responses/Error422'}
        '429': {$ref: '#/components/responses/Error429'}
        '503': {$ref: '#/components/responses/Error503'}
components:
  schemas:
    LegendFlowRegistrationSummary:
      type: object
      additionalProperties: false
      required: [id, customer_id, version, event_id, event_version, answers_version, submission_state, state, occurred_at, created_at]
      properties:
        id: {type: string, format: uuid}
        customer_id: {type: string, format: uuid}
        version: {type: integer, minimum: 1}
        event_id: {type: string, format: uuid}
        event_version: {type: integer, minimum: 1}
        answers_version:
          anyOf: [{type: string, minLength: 1, maxLength: 80}, {type: 'null'}]
        submission_state: {type: string, enum: [unsubmitted, submitted, sync_failed]}
        state: *receiptState
        occurred_at: &utc {type: string, format: date-time, pattern: 'Z$'}
        created_at: *utc
        has_open_correction:
          type: boolean
          description: 每列僅對 cms_operator 必填，對其他讀者必須省略
    LegendFlowRegistrationSummaryPage:
      type: object
      additionalProperties: false
      required: [items, as_of, next_cursor]
      properties:
        items:
          type: array
          maxItems: 200
          items: {$ref: '#/components/schemas/LegendFlowRegistrationSummary'}
        as_of: *utc
        next_cursor:
          anyOf: [{type: string, minLength: 1, maxLength: 1024}, {type: 'null'}]
```

- [api/build_contracts.py](../../../../api/build_contracts.py) 由 steward 比照 `list_applications` 新增 `op`，設定 `auth='staff'`、`status=200`、`req=None`、`cas=False`、`event=None`、`etag=False`、`skip_auto_page=True`、`codes=[400,401,403,409,422,429,503]`。CorrelationId 自動加入，其他五項放 `extra_params`。兩個 schema 均用 `add` 明列欄位，時間沿用 `T`。自動分頁會多收 AsOf，一般 `page` 會多允許 total_estimate，`resource` 會多要求 tenant_id 等詳情欄位。
- 同步 OpenAPI、operation catalog、schema index、mock 正反例、RBAC 矩陣、UAT 對照與 typed client，核對其他產物沒有無關差異。角色同 `get_legendflow_registration`。須另測角色與欄位的條件關係，單靠 schema 無法判定呼叫者權限。此增量不改舊 operation 或事件。

## 讀取與錯誤規則

1. 每頁依伺服器驗證的 staff 身分執行 [list_legendflow_registrations](../../../../apps/api/src/modules/customer_identity_application/service.py)。所有 query 名稱大小寫固定，每項最多一次，無空值、陣列或未知鍵。state 是來源檢核狀態。customer_id 限 8-4-4-4-12 十六進位 UUID，僅用於本租戶內篩選。has_open_correction 只接受小寫 `true`／`false`。limit 為無前導零 ASCII 十進位整數 1–200，預設 50。cursor 是服務簽署的非空 ASCII 字串，最長 1024，不另送 `as_of`。
2. 依本租戶每個收件 ID 的最新版本取條件交集，預設五種狀態全列。事件發生時間為 occurred_at，依本地 created_at、id 升冪分頁。首查時間為 as_of，末頁 next_cursor 為 null。續頁可改大小，其他篩選維持原樣。查無符合項或只命中別租戶的客戶一律回 200 空頁。成功含空頁在同一交易新增一筆查閱稽核。無 ETag、Idempotency-Replayed、列數、答案、文件、原要求、核對結論或通知。
3. 錯誤沿用 `application/problem+json` 的 `Problem`。無身分 401，非讀者、撤權或非承辦篩選未結狀態 403。非法參數、竄改游標、跨身分／租戶／用途／可見性／篩選使用游標回 422 `validation_failed`。沒有摘要、列數、原游標或當前版本。M01 的 current_version 為 null。400／429 保留平台請求檢核與限流。
4. 合法游標所涵蓋的有序版本或可見未結旗標變動，即使同時刻也回 409 `registration_list_changed`，丟棄所有舊頁後從首查開始。最新指標缺件、錯租戶或版次不符回 503 `dependency_unavailable`、retryable=true。顯示來源待查，禁止退讀舊版或顯示零筆。

## 核定後接線與驗收

- **平台**　核定後才在 [M01 ROUTES](../../../../apps/api/src/modules/customer_identity_application/http.py) 加入 `("GET", "/legendflow/registrations", "list_legendflow_registrations")`，更新 18 項路由斷言及未掛載測試。沿 [plugin.register / _context_resolver](../../../../apps/api/src/modules/customer_identity_application/plugin.py) → runtime.authenticator → ActorContext，每頁重驗有效角色、用途與租戶。保留 [create_app](../../../../apps/api/src/longhao_platform/http.py) 的服務能力檢查、no-store 與認證錯誤處理。該 middleware 目前另產 correlation ID 並覆蓋回應標頭，合入前須讓服務、稽核、Problem 與回應採同一可信 ID。實測無身分、偽造租戶 header、換帳、撤權與同版問題回應。
- **我的工作**　[work_items.py](../../../../apps/api/src/longhao_platform/work_items.py) 尚無 M01 來源。`_read_source_pages` 續頁固定送 cursor 和 as_of，非成功可能上捲為 503。請為此來源只送游標與原篩選，獨立比對各頁 as_of，保留循環／上限防護，409 重新首查，撤權丟棄已取頁。摘要省略 tenant_id，`WorkItem.tenant_id` 需由與此次授權讀取相同的伺服器 principal 綁定，再走既有隔離檢查。不得以瀏覽器傳值補齊或新增旁路索引。待核對分流、負責人及期限仍須權威規則。
- **Customer360**　[FetchM01Api](../../../../apps/admin/src/features/customer_identity_application/api.ts) 待加清單型別及讀取方法。[Customer360Screen](../../../../apps/admin/src/screens/onboarding.tsx) 現由人員輸入收件 ID。待由我的工作帶入 customer_id、id、version，重讀詳情並比對歸屬與收件版本，再進 S01.1。區分載入、空頁、拒絕、來源異常、409 重載及新版差異。換帳清除舊頁，禁止從 validated 或 answers_version 推定人工核對結果。S01.2 更正仍走原命令。
- **持久化及外部**　無 migration。待資料維護者以正式 repository、PostgreSQL／RLS 驗證來源索引、稽核交易、併發與跨程序續頁，設定正式身分及游標金鑰。LegendFlow 為 `NOT_CONNECTED`。核定前保持一般 router 未掛載，日後回退先停清單入口，不影響單筆與歷史證據。
