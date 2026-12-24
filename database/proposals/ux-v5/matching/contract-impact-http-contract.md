# M03 受影響契約 HTTP 唯讀查詢契約

UX5-MATCH-DEV-17 將 [DEV-16 的投影](../../../../tests/modules/matching/ux5-contract-impact.md)掛上正式路由，接回 [UX5-MATCH](../../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 UC-03-C 差異表。執行證據見[驗收紀錄](../../../../tests/modules/matching/ux5-contract-impact-http.md)。本路由已由 UX5-MATCH 登錄於 OpenAPI，其餘待辦列在文末。

## 請求

`GET /api/v1/customers/{customer_id}/portfolio-matching/contract-impact?previous_version=1&current_version=2`

模組 M03，operation_id 為 `get_portfolio_matching_contract_impact`，實作在 [http.py](../../../../apps/api/src/modules/matching/http.py) 的 `contract_impact`。

| 參數 | 位置 | 格式 |
|---|---|---|
| `customer_id` | 路徑 | 帶連字號的 UUID，不分大小寫 |
| `previous_version` | 查詢，必填一次 | 已保存的評估版本，十進位正整數，最多 18 位，不接受前置零、正負號或空白 |
| `current_version` | 查詢，必填一次 | 同上，且必須大於 `previous_version` |

其他查詢參數一律拒絕。沒有請求本文、If-Match 或冪等鍵。租戶、操作者與角色只取自已驗證的身分，用途由路由固定為 `suitability_review`，與[權限表](../../../../config/rbac-matrix.csv)中既有匹配路由的用途一致。

## 成功回應

HTTP 200，原樣回傳 `MatchingService.contract_impact` 的結果，路由不重算也不改寫。回應沒有 ETag，因為內容取決於兩個評估版本與當時的契約來源，並非單一工作區版本。平台會加上 `Cache-Control: no-store` 與 `X-Correlation-Id`。

| 欄位 | 內容 |
|---|---|
| `customer_id` | 小寫 UUID |
| `previous`、`current` | `evaluation_version`、`evaluated_at`、`state`、`reason`、`rule_version`、`assessment_ref`、`profile_version`。最後兩項可為 null |
| `is_latest`、`stale` | 所選新版是否為最新評估，以及最新評估是否已落後即時來源 |
| `portfolios` | 每列為 `portfolio_ref`、`previous`、`current`、`changed`。新舊兩側各有 `conclusion`、`reason`、`listing_version`、`risk_level`，最後兩項可為 null |
| `status`、`reason` | `known` 時 `reason` 為 null。`unknown` 時為 `unavailable`、`incomplete`、`expired` 或 `unverified` |
| `association_snapshot` | `source_version`、`observed_at`、`valid_until`、`complete`。未知時為 null |
| `affected_contracts`、`unaffected_contracts` | `{items, count}`。每列為 `id`、`version`、`status`、`portfolios` |
| `other_contracts` | `{items, count}`。未使用模型的有效契約，每列為 `id`、`version`、`status`、`service_codes`、`follow_up`。`follow_up` 固定為 `own_terms_review`，兩次評估都不能說明它是否受影響 |
| `ended_contracts` | `{items, count}`。每列為 `id`、`version`、`status`、`portfolio_refs` |
| `upgrade_requests` | `{items, count}`。每列為 `id`、`version`、`preceding_contract_id`、`portfolios` |

契約與升級中的 `portfolios` 每列為 `portfolio_ref`、`previous`、`current`、`affected`、`follow_up`，新舊兩側只有 `conclusion` 與 `reason`。`conclusion` 為 `supported`、`not_supported` 或 `undetermined`。`follow_up` 為 null、`contract_adjustment_review`、`upgrade_not_supported`、`own_terms_review` 或 `awaiting_data`。各值的判定規則見 DEV-16 文件。適合度不合適但規則只否決其他服務時，原契約為 `undetermined / service_not_denied`，後續為 `own_terms_review`。

**使用端必須先看 `status`。** `unknown` 時五個清單都是 null，評估對照 `portfolios` 仍然有效。畫面應顯示未知，不得把 null 當成零件或「無影響」。只有 `known` 且 `count` 為 0 才代表沒有受影響契約。

## 拒絕

錯誤沿用平台的 `application/problem+json`，不含契約識別碼或來源的錯誤內容。

| HTTP | code | 情況 |
|---|---|---|
| 401 | 由平台驗證器決定 | 未登入 |
| 403 | `PRINCIPAL_NOT_ALLOWED` | 身分已停用 |
| 403 | `matching_staff_required` | 會員、服務帳號或沒有適合度審查角色的員工。這項檢查早於任何參數檢查，因此回應不隨客戶是否存在而改變 |
| 403 | `COMPANY_CAPABILITY_NOT_APPROVED` | 該租戶沒有有效的展示核定，或核定在讀取期間撤回 |
| 403 | `matching_contract_access_denied` | 契約來源拒絕這位審查人員 |
| 422 | `matching_invalid_query` | 版本參數缺漏或重複，或含未知參數。這是本路由新增的 code |
| 422 | `matching_invalid_customer` | 客戶 ID 格式錯誤 |
| 422 | `matching_invalid_version` | 版本格式錯誤，或舊版沒有早於新版 |
| 404 | `matching_subject_not_found` | 本租戶沒有這位客戶。客戶屬於他租戶時回應相同 |
| 404 | `matching_evaluation_not_found` | 該客戶沒有所選的評估版本 |

契約來源逾時、斷線或不可用時不回錯誤，而是 200 與 `unknown`。

## 待其他負責人接續

1. **契約已登錄。** `api/build_contracts.py` 將 `known` 與 `unknown` 定義為兩個封閉 schema，產物、權限表與 adapter 清單已同步。
2. **合成環境已接上契約來源。** `SyntheticContractLinks` 讀取 M02 契約與未完成的升級申辦。正式宿主仍須由 SUBSCRIPTION 提供 `ContractLinkPort`，經 `M03Host.contract_links` 注入。來源須每次重新核對租戶、操作者、角色、用途與客戶。無法讀取時應丟出 `DependencyUnavailableError`、`TimeoutError` 或 `ConnectionError`，其他例外不會轉為未知。
3. **S03.2 畫面已接線。** 有契約資料時，審查人可逐件提出續行、限縮新建議或契約調整的建議。

本卡沒有 migration、資料回填、命令或事件。移除該路由即可回復。
