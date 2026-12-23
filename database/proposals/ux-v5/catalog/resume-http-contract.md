# 型錄恢復訂閱的 HTTP 契約提案

- 母卡：[UX5-CATALOG](../../../../project/ux-v5-workpackets/UX5-CATALOG.md)，對應 UC-02-C 與 S02.2。
- 子卡：`UX5-CATALOG-DEV-13`，基準 `origin/dev@7331a9172a4889f2afbeb2a98c6e69bc5f372ba5`。
- 實作：[http.py](../../../../apps/api/src/modules/catalog/http.py) 的 `CatalogController` 與 `ROUTES`。
- 恢復規則、請求與回應欄位、事件：以 [resume-command-contract.md](resume-command-contract.md) 為準，本文只寫 HTTP 這一層。
- 驗證證據：[ux5-resume-http.md](../../../../tests/modules/catalog/ux5-resume-http.md)。

本次未改 `api/openapi.yaml` 等共用契約檔。登錄前，這兩個入口不在共用契約檢查的範圍內。

## 一、入口

平台掛載於 `/api/v1`。`portfolio_id` 是型錄紀錄 ID，不是模型代號。

| 方法與路徑 | operationId | 呼叫的服務方法 | 用途 |
| --- | --- | --- | --- |
| `GET /catalog/portfolios/{portfolio_id}/resume-readiness` | `check_resume_readiness` | `PortfolioCatalogService.check_resume_readiness` | 列出尚未滿足的恢復條件，不寫入 |
| `POST /catalog/portfolios/{portfolio_id}/resumes` | `resume_portfolio_catalog` | `PortfolioCatalogService.resume` | 依條件恢復所選模型 |

身分、租戶、角色與 scope 只取自可信 resolver。兩個入口都需要 `catalog:service_impact:read`。查詢開放給四種型錄員工角色，恢復只限 `compliance_reviewer` 與 `compliance_supervisor`。

## 二、查詢恢復條件

三個 query 參數都必填，重複或額外參數回 422。

| 參數 | 格式 |
| --- | --- |
| `expected_version` | 1 至 2147483647 的十進位整數，不接受前置零 |
| `expected_portfolio_ref` | 1 至 256 字元，不能全空白 |
| `expected_source_snapshot_sha256` | 64 位小寫十六進位 |

成功回 200，內容見 [resume-readiness-contract.md](resume-readiness-contract.md)，不帶 `ETag`。

送出恢復時，`service_impact_sha256` 要用這次回應的 `service_impact.preview_sha256`。這個摘要綁定查詢者本人，換人送出會得到 412，須由送出者自己重查。

## 三、送出恢復

| 項目 | 要求 | 不符時 |
| --- | --- | --- |
| `If-Match` | 恰好一個強 ETag，例如 `"6"` | 缺少回 428，弱 ETag、`*`、清單或重複回 422，版本不符回 412 |
| `Idempotency-Key` | 恰好一個，8 至 128 字元，限英數與 `.` `_` `:` `-` | 422，欄位為 `Idempotency-Key` |
| body | UTF-8 JSON 物件，任何一層都不得重複欄位 | 422，欄位為 `body` |

body 是 `resume` 命令的欄位，再加上兩個必填的來源綁定：

- `expected_portfolio_ref`
- `expected_source_snapshot_sha256`

空內容、截斷、多餘尾碼、非 UTF-8、`NaN`、單獨的 surrogate 及過深巢狀都算壞 JSON。既有的 `reviews` 與 `intake` 入口仍把無法解析的內容當成空物件，本次未改。

成功回 200，帶新版本的 `ETag` 與 `Idempotency-Replayed: false`。同一人以同鍵、同內容重送時，回傳原收據並標示 `Idempotency-Replayed: true`，欄位順序與空白不影響比對。同鍵但內容、綁定或 `If-Match` 不同時回 409。

## 四、錯誤與表頭

由 controller 產生的回應都帶 `Cache-Control: no-store` 與 `X-Correlation-Id`。錯誤使用既有 `application/problem+json` 格式。未登入由平台 resolver 先行拒絕，不經過 controller。

| HTTP | code | 情境 |
| ---: | --- | --- |
| 403 | `forbidden` | 角色、scope 或服務關聯來源拒絕。訊息不提及模型是否存在，並留一筆不含紀錄 ID 的拒絕稽核 |
| 404 | `resource_not_found` | 不存在或屬於其他租戶，兩者回應相同 |
| 409 | `catalog_listing_not_paused` | 所選紀錄不在暫停狀態 |
| 409 | `catalog_resume_conditions_unmet` | 條件未滿足，`detail` 列出條件與原因 |
| 409 | `catalog_resume_scope_invalid`、`catalog_resume_scope_incomplete` | 恢復範圍含未核對的服務，或漏列有效服務 |
| 409 | `idempotency_payload_mismatch` | 同鍵異內容 |
| 412 | `stale_version` | 版本、模型、來源摘要或服務影響摘要已變 |
| 422 | `validation_failed` | 表頭、query 或 body 格式不符 |
| 428 | `precondition_required` | 缺少 `If-Match` |

其餘服務層錯誤碼見命令契約第四節，HTTP 層原樣轉出。格式檢查有一部分早於授權檢查，所以無權者送出格式錯誤的請求會得到 422。這項檢查不讀型錄，不會透露模型是否存在。

## 五、後續須由各負責人處理

| 項目 | 目前狀況 | 需要的變更 |
| --- | --- | --- |
| 研究主管確認風險 | `confirm_resume_risk` 仍無 HTTP 入口。條件要求這筆確認時，只靠 HTTP 無法完成整個恢復流程 | 新增 `POST /catalog/portfolios/{portfolio_id}/resume-risk-confirmations` |
| 權限 | 正式 resolver 尚未提供 `catalog:service_impact:read`，組裝後的應用對兩個入口都回 403 | 核定發放對象，更新 `config/rbac-matrix.csv` 與 resolver |
| PostgreSQL 儲存 | 儲存層尚不支援恢復審查與兩種收據，見命令契約第六節 | 更新審查動作約束與收據讀取條件 |
| 共用契約 | 兩個 operationId 與 `portfolio.catalog_resumed` 都未登錄 | 更新 `api/build_contracts.py` 及其產出 |
| S02.2 畫面 | 尚未接線 | 先查條件，再以同一人的摘要送出 |

回退時移除這兩條路由即可，沒有 migration 或資料回填。
