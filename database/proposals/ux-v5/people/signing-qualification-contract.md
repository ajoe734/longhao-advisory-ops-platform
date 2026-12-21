# 本人簽署資格查詢提案

UX5-PEOPLE-DEV-9 接回 UX5-PEOPLE W01、UX5-RESEARCH W03–W05（BUS-20-03，S07.1 / S07.2）。現有合成宿主已實作，待 API steward 同步正式契約。正式政策與外部接線仍待核定。[驗證紀錄](../../../../tests/modules/people/ux5-signing-qualification.md)

## RESEARCH 如何取用

透過目前登入的 `authorizedFetch`，以已開啟的 M07 `ReportVersion.id` 呼叫下列 GET。只允許一個 UUID，不傳人員、租戶、資格、用途、憑證或標的。呼叫端不得拿工作清單中的 `signing_block: null`、角色清單或任何輸入欄位推定可簽。

```ts
const response = await fetcher(
  `/api/v1/people/work-items?report_version_id=${encodeURIComponent(preview.id)}`,
  { cache: "no-store", signal },
);
```

在目前登入與同一次預覽仍有效時，讀取成功回應頂層的 `signing_qualification`。以下型別描述新增欄位。UUID 為字串，時間為具時區的 RFC 3339。

```ts
type SigningQualification =
  | {
      qualified: true;
      blocking_reason: null;
      tenant_id: string;
      actor_id: string;
      report_version_id: string;
      report_revision: number;
      credential_id: string;
      valid_until: string;
      service_scope: {
        role: "analyst_signer";
        purpose: "analyst_report";
        classification: "research_confidential";
        resource_id: string;
      };
    }
  | {
      qualified: false;
      blocking_reason: "version_unavailable" | "work_restricted" | "credential_unverified";
    };
```

1. 開啟、換人、換版本、重載、返回或重查時先清掉舊憑證、資格與確認狀態。綁定當次登入、請求及預覽，丟棄遲到回應。禁止快取這份資格作為簽署授權。
2. 先驗狀態碼和結構。成功時核對 `actor_id === identity.actor_id`、`tenant_id === preview.tenant_id`、`report_version_id === preview.id`、`service_scope.resource_id === preview.id`、`report_revision === preview.version`、完整簽署範圍和期限。另須有 M07 已授權讀到的 `ready_to_sign` 同版預覽及 `request_analyst_signature` 動作。失配、缺欄、斷線、過期或拒絕即清除，禁止送簽。
3. 只有全數符合時才將 `credential_id` 帶入 `SignatureConfirmation` 的 `signer.credentialId`，將 `qualificationStatus` 設為 `qualified`。其他情況使用 `unknown` 並顯示中性原因。現有 `SigningCredential` 僅有顯示名、憑證 ID 與兩種狀態，期限、範圍及原因需由 RESEARCH 接到原畫面。
4. 確認前重查，憑證、權限或版本變動先停止並重新檢視。保留第一次本人已閱的 M07 ETag、完整報告、建議、文案、受眾、正文與整包摘要及必要覆核集合。比對有差異時重新核對並要求本人確認。禁止拿重查結果靜默替換原件或用本查詢組出新版 ETag。
5. 仍走 `POST /api/v1/report-versions/{id}/signature`。沿原 API 送出本人確認、核驗憑證、原兩摘要及覆核 ID，帶原 If-Match 與該次冪等鍵。未知時走原 `signatureRequestRecovery` 查原請求，不另起簽。已有 pending 不得再發起。成功簽驗後自動發布的流程不變。

## 欄位與拒絕

| 觸發 | 回應與處理 |
| --- | --- |
| 有效 | 200。只提供一張本人憑證。從已核准且未過期的 ID 按 UUID 字串排序，取首張 M07 登錄也核驗有效者。順序僅供合成環境穩定選取，非正式優先制度。 |
| 期限與服務範圍 | `valid_until` 取這張憑證的人資核准及登錄效期較早者，到點失效。這是憑證期限。訓練、複核、授權、委派、迴避及任職可更早阻擋。即使有全域職務，只投影該報告版本、角色、用途及分類，不宣告任何其他服務權。受眾服務代碼仍屬 M07。 |
| 報告狀態不符、已過工作期限、非現行版、來源被取代 | 200，`version_unavailable`。回原版重新檢視，已有請求時查原筆。 |
| 迴避或標的受限 | 200，`work_restricted`。提示「此工作目前受限，請洽權責人員」，不揭露申報或調查細節。 |
| 無符合身分、期限及用途的登錄 | 200，`credential_unverified`。提示「簽署憑證尚未確認」。所有 `qualified: false` 僅有布林與原因。 |
| 未登入、試圖指定租戶、重複／未知查詢欄位、錯誤 UUID | 沿用 problem 回應，分別為 401、400、422、422。 |
| 本人資格、必要訓練、複核失效或未完成 | 403。可依 `PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING`、`PEOPLE_TRAINING_EXPIRED_OR_MISSING`、`PEOPLE_ACCESS_REVIEW_MISSING`、`PEOPLE_ACCESS_REVIEW_EXPIRED` 提示本人重新核對該項。無任職或職權時顯示無權處理。 |
| 未知版本、無 M07 個案權、改派他人 | 404 `PEOPLE_WORK_NOT_FOUND`，不分辨存在性。跨租戶或無職權可先收到 403。 |
| 未配置、人員與 M07 未接通、憑證查驗服務故障 | 503。合成查驗暫不可用為 `PEOPLE_SIGNING_UNAVAILABLE`，依 `retryable` 重查。停用合成服務仍為 `PEOPLE_POLICY_NOT_CONFIGURED`。 |

## 交給 steward 的差異

- 保留 [list_people_work_items](../../../../api/openapi.yaml#L7411) 與既有 RBAC。新增選填 query `report_version_id: string(uuid)`，只出現一次。無參數時仍為正常 `PeopleWorkList`。有參數時保留 `policy`、固定 `items: []`，另回上列結果，永不混入人事沿革、候選人、標的、調查、證據或其他版本。共用 middleware 已設 `Cache-Control: no-store`。
- 目前 [PeopleWorkList](../../../../api/openapi.yaml#L26272) 禁止額外欄位，**未晉升前既有嚴格解析器會拒絕新模式**。請 API steward 同步 generator、OpenAPI、catalog、SDK、正反 fixtures 與角色條件測試。建議用兩種封閉回應的 oneOf，新模式要求 `signing_qualification` 且 items 長度為零。既有 `PeopleWorkItem`、改派／迴避回執、Shell 工作來源、M07 原 request/response 及事件不變。
- `report_revision` 對應 M07 整數 `version`，與 `version_number` 和 People 指派 `revision` 分開。`PeopleWorkItem.expires_at` 來自報告的 `valid_until`，僅控制工作狀態。查詢額外拒絕逾期工作；M07 的 `check_signable` 本身沒有單獨比較這個日期。本卡保留 M07 原有送簽及回呼邏輯，報告時限的命令端一致性由 M07 接回。
- 合成 adapter 在 M07 repository 的 read 內沿用 `ReportSignatureService._check_access(..., "request_analyst_signature", ...)` 的來源及會員簽署授權，經同一 `qualifications.verify` 查驗。查驗後再讀 M07 與 People，重核精確憑證及版本。請 M07 steward 將這個內部授權讀取封裝為公開唯讀 port。獲得個案簽署授權不會賦予報告正文讀權。
- 人員狀態仍由 [SQLitePeopleRepository](../../../../apps/api/src/modules/people/repository.py) 與既有核准記錄取得。只讀，無 migration、回填、回滾 SQL、新權限或新增 production adapter。正式 IdP、PG/RLS、公司訓練及授權政策、資格登錄與 BIZ-SIG-01 仍待接線及核准。
