# M07 簽前唯讀查詢提案

UX5-RESEARCH-DEV-8 接回 UX5-RESEARCH W03/W04。此為本庫內部提案，沿用 M07 FastAPI router 與平台身分解析。中央 OpenAPI、RBAC catalog、事件、資料庫與外部介面均未更動。上線前須由契約負責人核定並配置正式資格登錄、People 與報告授權來源。

## 請求

`POST /api/v1/report-versions/{report_version_id}/signing-preview`，路徑為報告版本 UUID。使用 POST 讓憑證識別碼留在 JSON 內，避免 URL 紀錄。只接受 `{"credential_id":"<UUID>"}`，必須帶已閱版本的強 `If-Match`（例如 `"4"`）。無冪等鍵、簽署意圖或呼叫端指定的租戶與人員。從登入 staff 取 tenant、actor 與 analyst_signer 角色，按簽署命令的 report_access 權限解析原案件及會員授權，查詢前後皆驗版本與來源。

## 回應

200 使用 `Cache-Control: no-store`，ETag 為該報告版本的 CAS 標籤，資格僅代表查詢時點，不可快取或充當簽署授權。回應欄位依 admin 的 `SigningPreview`。

- `tenant_id, actor_id, credential_id, report_id, report_version_id, version_number, version` 綁定本人、憑證、報告、版次和 CAS。
- `report_content_sha256, bundle_manifest_sha256, recommendation_version_ids, channels, audience_policy_sha256, required_review_ids` 取自同一凍結版。channels 依序只含 channel、body_sha256 和 recommendation_version_ids。無原文、provider subject、衝突詳情或其他人資格。
- `qualification` 為 valid、invalid 或 unknown。qualifications.verify 必須確認本人、指定憑證及有效期限，People signing_denial 必須對該版本、標的、用途及分類放行。過期、不符或明確拒絕為 invalid。來源缺失、查詢失敗或無法解析資格為 unknown。兩者都阻擋確認。

未登入或角色不符回 401／403，無版本權限或跨租戶隱藏為 404（平台亦可先拒絕）。缺 If-Match 回 428，格式或欄位錯誤回 422，CAS 衝突回 412，來源被取代、狀態不符或查詢期間內容異動回 409。失敗不回傳可用資格。查詢不建立收據、簽署 session、稽核交易、outbox 或發布。

## S07.1 接回

People 工作清單可提供本人候選憑證。以已閱的 Versioned<ReportVersion>、本人 ID、憑證呼叫 FetchM07Api.previewSigning。身分切換、修改憑證、錯誤、版本差異或過時回應應清除確認，重閱差異後重新確認。移除 SignScreen 以非空 ID 推定 qualified 及送出重抓最新版的程式，禁止雙路徑。只以已閱資料的原 ETag、內容與 manifest 摘要、必要覆核及同一憑證送既有 requestSignature。簽署命令仍自行核驗，結果不明沿用原筆恢復。
