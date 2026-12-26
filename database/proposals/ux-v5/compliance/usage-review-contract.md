# UC-18-B 實際使用比對、止用與複驗契約提案

UX5-COMPLIANCE-DEV-14 接回 [UX5-COMPLIANCE](../../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) 的 UC-18-B、S18.2、W02、W03。領域規則在 [usage_review.py](../../../../apps/api/src/modules/compliance/usage_review.py)，由 [service.py](../../../../apps/api/src/modules/compliance/service.py) 的 `ComplianceService.execute` 呼叫，實測見[驗收紀錄](../../../../tests/modules/compliance/ux5-usage-review.md)。

**領域服務、HTTP、OpenAPI、事件、記憶體與 PostgreSQL 保存及 S18.2 畫面均已接線。** 角色對應仍是工作假設，待 RBAC 權責人核定。真實通路來源未接線，見第 1 節。

## 1. 受信來源

由宿主在組裝時以 `ComplianceService(..., usage_source=...)` 注入，請求不能指定來源或其內容。兩個方法都只讀取，沒有送出止用的方法。

| 方法 | 輸入 | 回傳 |
| --- | --- | --- |
| `read_usage` | 租戶、素材、`placement_ref`、使用附件索引 | `UsageReadback`：租戶、素材、來源參照，以及每處的通路、位置、受眾、用途、實際內容、觀察時間。只有活動回執時，`publications` 為空 |
| `takedown_result` | 租戶、原 `request_id`、要求時間、通路、位置 | `TakedownReceipt`：原識別、來源參照、`stopped` 或 `unknown`、停止時間、可選的實際執行人。沒有回執時回 `None` |

- 內容雜湊由服務以讀回的原文重算，與核准版原文逐字比較，不做空白或格式正規化。契約不接受來源或呼叫端提供的內容雜湊。
- 來源拋錯回 503 `COMPLIANCE_USAGE_SOURCE_UNAVAILABLE`。租戶、素材、原請求、通路、位置或時間不符回 503 `COMPLIANCE_USAGE_SOURCE_INVALID`。兩者都不寫入，原鍵可再試。
- 目前 handler 在命令內讀取來源，PostgreSQL 模式會持鎖等待外部。注入真實來源前，應改為先讀取再開交易。

## 2. 判定與狀態

| 判定 | 條件 | 保存 |
| --- | --- | --- |
| `matched` | 核准後觀察到的每一處內容、通路、受眾、用途都相同，且含本次申報的通路與位置 | 列入 `uses`，另存讀回依據 |
| `deviated` | 核准後觀察到的任一處不同 | 使用事實存入偏離案件。不列入 `uses`，不計成效 |
| `content_unverified` | 無來源、只有活動回執、觀察早於核准，或未見申報位置 | 列入 `uses`，不推定相符或偏離。沒有讀回依據的既有使用一律屬此類 |

- 申報範圍本身超出核准時，若來源證實偏離則留案。否則維持原有的 422 `COMPLIANCE_USE_OUTSIDE_APPROVED_SCOPE`。
- 案件凍結使用事實、核准版摘要與決定、讀回原文。後續命令只加上止用、查詢與結案紀錄。
- **撤回核准**時，凡最後仍視為在線的位置都列入 `kind=withdrawal` 案件，差異為 `approval_withdrawn`，含先前版次留下的位置。已在該次看到之後確認停止者，以及其他未結案件已追蹤者不重複列入。撤回本身一律成功，不會通知或停止任何通路。沒有在線位置時不開案。
- 開案期間，同素材任何版次的新使用回 409 `COMPLIANCE_USAGE_DEVIATION_OPEN`。核准新版不解除阻擋。撤回與改版照常。
- 止用以「通路＋位置」逐筆列出：`pending` 待止用、`stopped` 已有停止回執、`unknown` 已提出但無可靠回執。偏離案件只列有偏離的位置。
- 公開的 `metrics_by_source` 沿用原義，含內容未核對的使用，不含偏離。只計相符使用的數字在 `matched_metrics_by_source`。

## 3. 命令

皆為 `compliance_material` 聚合的命令，沿用 `expected_version`、原鍵與命令指紋。

| 命令 | 本文 | 目前角色 | 規則 |
| --- | --- | --- | --- |
| `m14.request_compliance_usage_takedown` | `case_id`、`target_id`、`reason` | marketing、compliance_reviewer、compliance_supervisor | 每個位置只有一個固定的 `request_id`。再次提出回 409 `COMPLIANCE_TAKEDOWN_ALREADY_REQUESTED` |
| `m14.recheck_compliance_usage_takedown` | `case_id`、`target_id` | 同上 | 以原 `request_id` 查詢並附加查詢紀錄，不產生新要求 |
| `m14.verify_compliance_usage_takedown` | `case_id`、`target_id`、`stopped_at`、`reason`、`evidence_asset_id` | compliance_reviewer、compliance_supervisor | 至少查過一次原要求且無停止回執。停止時間不得早於最後看到上線的時間。製作、登錄、止用提出人不得核驗 |
| `m14.escalate_compliance_usage_case` | `case_id`、`reason` | 同上 | 查過仍未知，或欠申報回執。本案維持未結，`incident_ref` 待 UC-21 受理 |
| `m14.record_compliance_usage_filing` | `subject_id`、`requirement`、`basis`、`receipt_asset_id` | 同上 | 對一筆使用或案件追加申報判斷。須申報而無回執時為 `receipt_missing` |
| `m14.recheck_compliance_material_use` | `use_id` | marketing、compliance_reviewer、compliance_supervisor | 重新讀取通路。不符即開案，原使用不改寫 |
| `m14.confirm_compliance_material_use` | `use_id`、`reason`、`evidence_asset_id` | compliance_reviewer、compliance_supervisor | 內容相符且申報齊備，由非製作、非登錄者確認 |
| `m14.close_compliance_usage_deviation` | `case_id`、`reason`、`evidence_asset_id` | compliance_reviewer、compliance_supervisor | 全部位置為 `stopped`，否則 409 `COMPLIANCE_TAKEDOWN_INCOMPLETE`。申報未齊回 409 `COMPLIANCE_FILING_INCOMPLETE`。複驗人不得是素材製作者、使用登錄人、止用提出人、核驗人或回執所載執行人，否則 403 |

角色沿用現有名稱，是本卡的工作假設，須由 RBAC 權責人核定。`request_compliance_usage_takedown` 只登記要求，**不會通知任何通路**。實際派送須另行核准。

## 4. 接線

HTTP 見 [HTTP 契約](usage-review-http-contract.md)，保存與事件見[持久化契約的「使用比對與偏離案件」](persistence-contract.md#使用比對與偏離案件)。所有命令及偏離的使用都可由 `command-receipts:lookup` 以原鍵查得當時結果。

## 5. 持久化

各項紀錄是素材狀態的一部分，隨素材命令存入 0006 既有的 `command_revision`，與稽核、outbox 及原鍵收據在同一交易寫入。**不需新增資料表、授權或 RLS。**

## 6. 待核定

申報類型、保存期限與有效期尚無公司核定，查詢固定回 `TBD`，不填值，也不據以放行或清除。結案所需的申報判斷由人逐案記錄依據，**不是公司規則**。

另需決定：比對是否容許格式差異、止用與核驗命令的角色，以及已撤回或被取代版次在事後才發現仍在線上時是否另開案件（目前該使用登錄維持 409，不保留事實）。
