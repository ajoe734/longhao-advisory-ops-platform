# UC-18-B 實際使用比對、止用與複驗契約提案

UX5-COMPLIANCE-DEV-14 接回 [UX5-COMPLIANCE](../../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) 的 UC-18-B、S18.2、W02、W03。領域規則在 [usage_review.py](../../../../apps/api/src/modules/compliance/usage_review.py)，由 [service.py](../../../../apps/api/src/modules/compliance/service.py) 的 `ComplianceService.execute` 呼叫，實測見[驗收紀錄](../../../../tests/modules/compliance/ux5-usage-review.md)。

**已實作的是領域服務與記憶體儲存。** 以下 HTTP、OpenAPI、事件、RBAC 與資料表均為提案，本卡未修改，也未核定。

## 1. 受信來源

由宿主在組裝時以 `ComplianceService(..., usage_source=...)` 注入，請求不能指定來源或其內容。兩個方法都只讀取，沒有送出止用的方法。

| 方法 | 輸入 | 回傳 |
| --- | --- | --- |
| `read_usage` | 租戶、素材、`placement_ref`、使用附件索引 | `UsageReadback`：租戶、素材、來源參照，以及每處的通路、位置、受眾、用途、實際內容、觀察時間。只有活動回執時，`publications` 為空 |
| `takedown_result` | 租戶、原 `request_id`、要求時間、通路、位置 | `TakedownReceipt`：原識別、來源參照、`stopped` 或 `unknown`、停止時間、可選的實際執行人。沒有回執時回 `None` |

- 內容雜湊由服務以讀回的原文重算，與核准版原文逐字比較，不做空白或格式正規化。契約不接受來源或呼叫端提供的內容雜湊。
- 來源拋錯回 503 `COMPLIANCE_USAGE_SOURCE_UNAVAILABLE`。租戶、素材、原請求、通路、位置或時間不符回 503 `COMPLIANCE_USAGE_SOURCE_INVALID`。兩者都不寫入，原鍵可再試。
- 目前 handler 在命令內讀取來源。接 PostgreSQL 時應先讀取再開交易，避免持鎖等待外部。

## 2. 判定與狀態

| 判定 | 條件 | 保存 |
| --- | --- | --- |
| `matched` | 核准後觀察到的每一處內容、通路、受眾、用途都相同，且含本次申報的通路與位置 | 列入 `uses`，另存讀回依據 |
| `deviated` | 核准後觀察到的任一處不同 | 使用事實存入偏離案件。不列入 `uses`，不計成效 |
| `content_unverified` | 無來源、只有活動回執、觀察早於核准，或未見申報位置 | 列入 `uses`，不推定相符或偏離。沒有讀回依據的既有使用一律屬此類 |

- 申報範圍本身超出核准時，若來源證實偏離則留案。否則維持原有的 422 `COMPLIANCE_USE_OUTSIDE_APPROVED_SCOPE`。
- 案件凍結使用事實、核准版摘要與決定、讀回原文。後續命令只加上止用、查詢與結案紀錄。
- 開案期間，同素材任何版次的新使用回 409 `COMPLIANCE_USAGE_DEVIATION_OPEN`。核准新版不解除阻擋。撤回與改版照常。
- 止用以「通路＋位置」逐筆列出：`pending` 待止用、`stopped` 已有停止回執、`unknown` 已提出但無可靠回執。只列有偏離的位置。
- 公開的 `metrics_by_source` 沿用原義，含內容未核對的使用，不含偏離。只計相符使用的數字在 `matched_metrics_by_source`。

## 3. 命令

皆為 `compliance_material` 聚合的命令，沿用 `expected_version`、原鍵與命令指紋。

| 命令 | 本文 | 目前角色 | 規則 |
| --- | --- | --- | --- |
| `m14.request_compliance_usage_takedown` | `case_id`、`target_id`、`reason` | marketing、compliance_reviewer、compliance_supervisor | 每個位置只有一個固定的 `request_id`。再次提出回 409 `COMPLIANCE_TAKEDOWN_ALREADY_REQUESTED` |
| `m14.recheck_compliance_usage_takedown` | `case_id`、`target_id` | 同上 | 以原 `request_id` 查詢並附加查詢紀錄，不產生新要求 |
| `m14.close_compliance_usage_deviation` | `case_id`、`reason`、`evidence_asset_id` | compliance_reviewer、compliance_supervisor | 全部位置為 `stopped`，否則 409 `COMPLIANCE_TAKEDOWN_INCOMPLETE`。複驗人不得是素材製作者、使用登錄人、止用提出人或回執所載執行人，否則 403 |

角色沿用現有名稱，是本卡的工作假設，須由 RBAC 權責人核定。`request_compliance_usage_takedown` 只登記要求，**不會通知任何通路**。實際派送須另行核准。

## 4. 建議的接線

1. **HTTP／OpenAPI**：新增 `GET /compliance/materials/{material_id}/usage-review`，以及三個命令的 POST，沿用 `If-Match` 與 `Idempotency-Key`。查詢欄位以 `ComplianceService.material_usage` 的輸出為準。`record_compliance_material_use` 的回應需能表示 `usage_review`，或固定只回公開素材再另查。未決定前不可在已掛載的 HTTP 服務注入 `usage_source`，否則回應會多出契約外欄位。
2. **收據查原**：目前 `command-receipts:lookup` 對三個新命令及偏離的使用命令回 `unknown`。可用原鍵重送取得原結果。接線時須補上各自的歷史比對規則。
3. **事件**：現有 `compliance.material_changed` 的 `action` 沒有偏離或止用。以 `use` 發送會誤報為合格使用，所以目前只寫稽核、不發事件。建議新增 `compliance.usage_review_changed`，內容限 `compliance_material_id`、`case_id`、`target_id`（可空）、`action`（`deviation_opened`、`takedown_requested`、`takedown_checked`、`deviation_closed`）與 `request_id`（可空）。不含內容原文。
4. **PostgreSQL**：見下節。

## 5. 持久化

`PostgresRepository` 目前要求每命令恰有一個事件，且狀態須全部出現在公開回應，無法保存案件。因此 PostgreSQL 模式回 503 `COMPLIANCE_USAGE_REVIEW_PERSISTENCE_UNAVAILABLE`：三個新命令在連線前拒絕，判定為相符或偏離的使用在交易內拒絕並回滾。內容未核對的使用照原方式保存。

提案在 `compliance` schema 新增下列資料表，沿用 `command_revision` 的 FORCE RLS、同租戶外鍵、禁止更新刪除，以及 longhao_m14 只有 SELECT、INSERT 的授權。

| 表 | 主要欄位 | 唯一約束 |
| --- | --- | --- |
| `usage_match` | 租戶、素材、`use_id`、讀回參照、觀察資料、命令版本 | 租戶＋`use_id` |
| `usage_deviation` | 租戶、`case_id`、素材、使用事實、核准快照、讀回原文、開案命令版本 | 租戶＋`case_id`；租戶＋`use_id` |
| `usage_takedown_target` | 租戶、`target_id`、`case_id`、通路、位置、差異、最後觀察時間 | 租戶＋`case_id`＋通路＋位置 |
| `usage_takedown_request` | 租戶、`request_id`、`target_id`、提出人、時間、原因 | 租戶＋`target_id` |
| `usage_takedown_lookup` | 租戶、`request_id`、查詢人、時間、結果、來源參照、停止時間、執行人 | 每個 `request_id` 至多一筆 `stopped` |
| `usage_deviation_closure` | 租戶、`case_id`、複驗人、時間、原因、附件 | 租戶＋`case_id` |

各列須與素材的 `command_revision`、稽核、outbox 及原鍵收據在同一交易寫入。素材的 advisory lock 可同時保護開案阻擋與新使用。

## 6. 待核定

申報類型、保存期限與有效期尚無公司核定，查詢固定回 `TBD`，不填值，也不據以放行或清除。結案只代表止用與複驗完成，**不代表申報完成**。

另需決定：比對是否容許格式差異、止用命令的角色、內容未核對的使用能否補核對，以及已撤回或被取代版次仍在線上時是否另開案件（目前該使用登錄維持 409，不保留事實）。
