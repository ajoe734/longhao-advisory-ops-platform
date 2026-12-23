# 型錄恢復條件查核契約與恢復命令需求

母卡為 [UX5-CATALOG](../../../../project/ux-v5-workpackets/UX5-CATALOG.md)，由 UX5-CATALOG-DEV-11 交付。第一部分是已實作的唯讀查核。第二部分是恢復命令的需求，尚未核定也未實作，交回母卡安排共用檔的單一寫入者。驗證紀錄見 [ux5-resume-readiness.md](../../../../tests/modules/catalog/ux5-resume-readiness.md)。

## 一、唯讀查核（已實作）

`PortfolioCatalogService.check_resume_readiness` 位於 [service.py](../../../../apps/api/src/modules/catalog/service.py)，判讀由 [resume_readiness.py](../../../../apps/api/src/modules/catalog/resume_readiness.py) 的純函式 `project_resume_readiness` 完成。目前只有服務層方法，沒有 HTTP 路由、畫面或資料表變更。

### 輸入與拒絕

輸入為可信的 `ActorContext`、暫停紀錄的 `record_id`、`expected_version`、`expected_portfolio_ref` 與 `expected_source_snapshot_sha256`。授權與[服務影響預覽](service-impact-http-contract.md)相同：型錄員工角色，加上精確的 `catalog:service_impact:read`。正式的身分解析目前不發這個 scope，接線前正式環境的查詢都會被拒。

| 情況 | 結果 |
| --- | --- |
| 角色或 scope 不符，或關聯來源拒絕 | `ForbiddenError`，新增一筆不含物件 ID 的拒絕稽核 |
| 其他租戶的紀錄 | `NotFoundError` |
| 版本、模型或來源摘要不符 | `StaleVersionError` |
| 所選紀錄不是暫停狀態 | `ConflictError`，代碼 `catalog_listing_not_paused` |
| 上架狀態已改由另一個修訂決定 | `StaleVersionError` |
| 查詢關聯期間，同模型有新收件或審查 | `StaleVersionError`，須重查 |

最近核准版決定模型是否上架，因此只能查它的暫停。模型從未核准時，查最新的暫停修訂。

### 輸出

| 欄位 | 內容 |
| --- | --- |
| `paused_source` | 暫停中的紀錄、版本、來源版本與摘要 |
| `action_source` | 應處理的來源修訂。有比可用來源新的隔離修訂時，指向其中版本最新者。沒有較新修訂或待處理的隔離收件時為 null |
| `conditions` | 下表十項。每項有 `status`、`reason`、`source`、`review`、`pending_role`、`details` |
| `open_conditions`、`restriction_retained` | 尚未滿足的項目，以及是否保留限制 |
| `pending_roles` | 待處理角色，依項目順序，不重複 |
| `service_impact` | 服務影響預覽的原結果，含受影響服務與待簽申辦 |
| `as_of`、`tenant_id`、`portfolio_ref` | 查詢時間與綁定對象 |

`status` 只有 `satisfied`、`unmet`、`unknown`。待核定以 `unknown` 加 `pending_approval` 表示。

| 項目 | 已滿足 | 未滿足 | 未知 |
| --- | --- | --- | --- |
| `pause_release` 暫停解除 | 目前不會出現 | 無 | `release_not_recorded`：附暫停原因、時間與審查紀錄，但系統沒有解除限制的紀錄。`pause_evidence_missing`：暫停紀錄缺失 |
| `current_approval` 最近核准版 | 核准版仍是最新來源 | `newer_source_revision`、`latest_source_quarantined`（應處理的修訂遭隔離）、`never_approved` | 無 |
| `source_recovery` 來源恢復 | 暫停後收到可用的新修訂 | `latest_source_quarantined`，附造成未恢復的隔離修訂與隔離碼 | `no_source_after_pause` |
| `risk_level` 風險等級 | 暫停後的來源與核准版等級相同 | `risk_level_changed`，附兩個等級 | `latest_source_quarantined`、`no_approved_baseline`、`no_source_after_pause` |
| `product_review`、`research_review`、`compliance_review` 各角色複核 | 暫停後已複核應處理的修訂 | `no_review_after_pause`、`review_predates_pause`、`latest_source_quarantined`、`revision_changes_requested`、`revision_paused` | 無 |
| `service_links` 服務關聯 | 關聯證據完整且在有效期內 | 無 | `unavailable`、`expired`、`incomplete`、`unverified` |
| `data_freshness` 資料新鮮度 | 目前不會出現 | 無 | `pending_approval`，只列來源、風險與績效日期 |
| `display_rights` 展示權利 | 目前不會出現 | 無 | `pending_approval` |

### 判讀規則

- 來源新舊沿用 `_source_order`，核准版沿用 `_latest_approval`。收件先後只用來找最後收到的來源，順序取自沿革清單，PostgreSQL 為 `received_no`。
- 先看有沒有比最新可用來源更新的隔離修訂，有多筆時取版本最新者。只要存在，來源恢復與最近核准版都未滿足，風險等級未知，`action_source` 指向該修訂。暫停前或暫停後收到都一樣。
- 之後送達的舊版本，不論遭隔離或可用，都不會取代上述修訂。舊版本即使完成複核也不算數。收到更新的可用修訂後才解除。
- 沒有上述修訂時，再看最後收到的來源。它在暫停後收到且遭隔離，就視為來源未恢復，包括較晚送達的舊版本。此時若已有較新的可用修訂，`action_source` 仍指向該可用修訂。
- 暫停前收到、且比可用來源舊的隔離來源，審查人員當時已經知道，不再重提。
- 隔離來源不能證明風險等級，因此回未知，也不顯示它的等級。
- 風險等級改變後，即使研究已複核仍維持未滿足，待處理角色由研究轉為法遵。會員重評方案屬於 W03。
- 風險等級「已滿足」只表示等級未變，研究是否確認看 `research_review`。
- 服務關聯「已滿足」只表示關聯清單可信。契約是否仍有效、是否已退訂，仍須逐件確認。

模型暫停期間，法遵核准、暫停解除與兩項待核定政策都不會滿足，所以結果必定保留限制。全部項目滿足也不等於授權恢復。

## 二、恢復命令需求（未核定）

### 現況

`_transition` 沒有離開 `paused` 的路徑，暫停紀錄也不能再複核。目前重新上架的唯一方式，是收到新的來源修訂，並重新完成產品、研究與法遵三段審查。來源未變、只需解除限制時，系統沒有辦法記錄。

### 所需欄位

建議在 `PortfolioCatalogReviewRequest.action` 增加 `resume`，沿用 `If-Match`、`Idempotency-Key`、`reason_code`、`evidence_ref`，並增加：

| 欄位 | 用途 |
| --- | --- |
| `pause_review_id` | 指明解除哪一筆暫停 |
| `source_record_id`、`source_snapshot_sha256` | 恢復所依據的來源。執行時重新比對，來源已變即拒絕 |
| `review_ids` | 暫停後的產品與研究複核 |
| `resume_scope` | 新訂閱與既有服務分開決定 |
| `service_impact_sha256` | 核定時所見的服務關聯摘要，執行時重查 |
| `excluded_service_refs` | 已終止或退訂、不得恢復的服務與申辦引用 |
| `policy_decision_refs` | 新鮮度期限與展示權利的核定依據 |

命令須在同一筆交易內重做本查核，不能以先前的查詢結果代替。拒絕條件至少包括：來源遭隔離、已有較新修訂、風險變動未處理、關聯未知、政策未核定。

若要在來源不變時恢復，還須能在暫停期間記錄產品與研究複核。可以另設動作，或允許暫停紀錄接受複核但不改變上架狀態，由母卡選定。

### 事件與消費者

建議新增 `portfolio.catalog_resumed`，由 M05 發出。內容沿用現有型錄事件欄位，另加 `pause_review_id`、`resume_scope` 與 `source_snapshot_sha256`，不放會員資料。

| 消費者 | 收到後 | 不得 |
| --- | --- | --- |
| M05 | 更新可訂閱目錄 | 以舊核准取代新修訂 |
| M02 契約與權限 | 逐件重查契約與權益 | 重啟已終止或退訂的服務、恢復收費 |
| M03 適合度 | 風險變動時依 W03 交接重評 | 只因恢復就建立全員工單 |
| M08 發布、M09 交付 | 只處理恢復後的新內容 | 補發暫停期間的訊號 |

現有 `portfolio.catalog_paused` 只登錄 M05 為消費者。其他模組要依恢復行動，須先決定它們如何得知暫停。

### 相容性

| 共用檔 | 影響 |
| --- | --- |
| `api/build_contracts.py` 與產生的 OpenAPI、事件及範例 | `PortfolioCatalogReviewRequest.action` 與 `CatalogReviewRecord.action` 都是封閉列舉。舊用戶端讀到含 `resume` 的審查歷史會驗證失敗，須先更新讀取端，再開放寫入 |
| 事件登錄 | 依[事件規範](../../../../docs/09-api-events.md)採明確版本，新增欄位也會被舊驗證器拒絕，升版期間須保留兩版測試 |
| [M05/002](../../M05/002_portfolio_catalog.sql) | `portfolio_listing_review.action` 的 CHECK 須增加新值。新增的關聯欄位對舊審查列須可為空 |
| `config/rbac-matrix.csv` | 原稿由研究／產品主管確認恢復，現行型錄角色沒有產品主管。須核定由誰恢復、是否須由不同人員核可 |
| `service.py`、`postgres_repository.py` | 增加狀態轉移，並保存與讀回新欄位。舊收據照原內容重播 |
| `types.ts`、`CatalogWorkbench.tsx`、`PortfolioSourceDetails.tsx`、`catalog.tsx` | 增加動作與中文名稱。未更新的畫面不得送出 `resume` |
| 本查核的 HTTP 路由 | 須登錄 GET 路由、回應結構與 `no-store`，並核定 `catalog:service_impact:read` 的發放 |

風險更版後暫停新推薦與重評交接（W03）仍由母卡處理。
