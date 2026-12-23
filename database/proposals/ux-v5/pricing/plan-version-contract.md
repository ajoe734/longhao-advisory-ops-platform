# UX5-PRICING-DEV-13 服務方案版本契約提案

供 [UX5-PRICING](../../../../project/ux-v5-workpackets/UX5-PRICING.md) W01（S13.1、UC-13-A）接回。基準 `262249deea`。目前只有純規則 [plans.py](../../../../apps/api/src/modules/pricing/plans.py)，沒有儲存、路由、畫面，也沒有任何呼叫端。以下的資料表、角色與接線都是提案，待各負責人審定。[實測紀錄](../../../../tests/modules/pricing/ux5-plan-versions.md)分開列。

## 物件與狀態

一個 `Plan` 保存同一方案的全部版本。`Plan.version` 每次寫入加一，供命令比對。`PlanVersion.number` 只在修訂時加一。舊版在新版生效前仍可售，之後供既有契約引用。

| 狀態 | 條件 | 新報價與新申辦 | 下一步 |
|---|---|---|---|
| `draft` | 未送審。`gaps()` 列出未定欄位及 `approval.fee/cost/capacity/contract` | 拒絕 | `edit` 補同一草案，再 `submit` |
| `pending_approval` | 已送審，內容凍結 | 拒絕 | `decide` 核准或附理由退回 |
| `returned` | 已退回，理由留存 | 拒絕 | `revise` 開下一版 |
| `scheduled` | 已核准，未到生效時刻 | 拒絕此版，前一版照舊 | 到時自動生效 |
| `effective` | 已生效，即時讀數確認依據仍有效且有餘量 | 允許 | `revise` 或暫停 |
| `capacity_insufficient` | 已承接數達上限，或伺服器確認服務超負荷 | 拒絕，顯示候補規則與可承接日期 | 新讀數恢復餘量，或新版本 |
| `suspended` | 有權人附理由暫停 | 拒絕 | 暫停後才核准的新版本，或指名該次暫停與該版的恢復證據 |
| `superseded`、`expired` | 版本失效。後版已生效，或過了截止時刻 | 拒絕 | 已簽契約不受影響。過期的後版不會讓前版復活 |
| `source_unavailable` | 讀數缺漏、過期、屬於別的版本，或依據已到期或撤銷 | 拒絕 | 重取原版本 |

時間區間均為起點含、截止不含，進入物件時固定為 UTC。

## 規則要點

- 未定欄位保留 `None`，程式不補值。金額是固定的十進位字串，沒有百分比公式。成本分人工、共用研究、資料、平台四列，同一來源不能列兩次，共用研究須附分攤依據。
- 四項依據各自綁定當時的內容。改服務內容會使費用、成本、容量依據失效。只改價格只需重新核定費用，`changed_parts` 會回 `("fee",)`，主管據此看出沒有新增服務。
- 依據須在送審、核決與生效日都有效，否則列為缺項。
- 草案的每位編輯者與送審人都不能核決該版。退回後的修訂沿用這份名單。
- 暫停以方案為範圍，指向任一已核准版本即可。暫停前已核准的版本全部停售，包含已排程者。恢復則逐版生效。
- 暫停與恢復不需要容量讀數，來源中斷時仍能停止承接。
- 新的核決、暫停或恢復，簽署時間不得早於 `Plan.updated_at`，否則以 `decision precedes current state` 拒絕，方案維持原狀。晚到的暫停可能漏掉較新版本，暫停入庫前簽的核准也不能解除該次暫停。已入庫的同一決定可照常重送。
- 任何寫入都會推進 `updated_at`，包含編輯草案。暫停若因此被拒，方案仍在售。處理端須明確顯示「尚未暫停」，並請有權人依最新狀態重新簽署，不得代改簽署時間。
- 這項檢查只在 `decide` 寫入時執行。從儲存載入時，`Plan` 只驗證版本次序與證據關係，無法得知每筆決定當時的 `updated_at`。儲存端因此只能保存 `decide` 的結果，不得自行拼接 `controls` 或 `review`。

## 報價命令如何查核有效方案與容量

`Plan.offer(terms, now, availability)` 是新報價與新申辦的共同關卡。它取當下有效版本，逐項比對 `FixedTerms` 的下列欄位。不符時丟出 `PlanBlocked("terms_mismatch", 欄位…)`。

| FixedTerms | 方案版本 |
|---|---|
| service_code、offer_version、package_version_id | 同名欄位，三者共同指向一個版本 |
| service_scope、tax_mapping_version、currency、billing_interval、relationship | 同名欄位，須完全相同 |
| service_start、service_end | 兩者間隔等於 `term_months` |
| amount | 數值相同時 `PlanOffer.fee_matches` 為真 |
| start_condition、withdrawal_condition、valid_from、valid_until | 不比對，沿用原文件審核 |

接線時由原卡修改 [commands.py](../../../../apps/api/src/modules/pricing/commands.py)：

1. 在 `QuoteAuthority` 增加伺服器唯讀方法，依租戶與 `(service_code, offer_version)` 取回 `Plan` 及當次 `VerifiedAvailability`。查無資料或查詢失敗一律拒絕，不得改用 `subscriptions` 的示範目錄。
2. `create_quote`、`revise_quote`、核准型 `decide_quote`、`preview`、`accepted_for_application` 都在取得原件後取一次時間，再呼叫 `offer`。退回、撤回、收取客戶回執與讀取歷史不經此關卡，暫停期間仍可收尾。
3. `fee_matches` 為假時，須另有現行 `VerifiedPolicy` 及涵蓋該金額的核決，否則拒絕。方案核准不等於個別報價授權。
4. `PlanBlocked` 是 `ValueError`，須先於現有的 `except ValueError` 攔截，才能保留 `code` 與 `items`。建議 `source_unavailable` 回 503，其餘回 409。
5. 保存 `PlanOffer` 的版本摘要、`plan_version` 與讀數 ID，提交前在同一交易重查。`offer` 不保留名額。UC-04 建立申辦時須鎖定容量列並扣減，否則兩筆同時申辦會超賣。

已送出的舊版報價遇到方案改版時，`offer` 會拒絕。S13.1 要求依報價有效期與撤銷政策判斷，但撤銷政策尚未核定。原卡取得政策後再決定是否放行，在此之前不得自動接續，也不得刪除原報價。既有契約用 `contracted(摘要)` 取回原版，任何狀態下都可查。

## 尚缺的接線

| 項目 | 內容 | 負責 |
|---|---|---|
| 儲存 | `contract.service_plan`（租戶、plan_id、version CAS）、只增不改的 `service_plan_history`、決定證據綁定。`(tenant_id, service_code, offer_version)` 須跨方案唯一，純規則只能保證同一方案內唯一。RLS、命令鍵、稽核與 outbox 沿用[報價交易提案](quote-transactions.md) | M02、資料與平台 |
| 即時讀數 | 已承接數、超負荷判定、可承接日期、四項依據是否仍有效。須能追到具體契約與核准依據 | M02、服務主管、財會 |
| HTTP | 草案、編輯、送審、核決、暫停、恢復、修訂、清單與歷史。本文只收引用與草案內容，`Verified*` 由伺服器原件建立。須帶版本標頭與命令鍵 | M02、契約負責人 |
| 權限 | 方案維護、核准、暫停、恢復對應到現行 RBAC。恢復是否須與暫停不同人，尚無規定 | 權限負責人 |
| S13.1 畫面 | 清單、八個欄位、缺項、核定人與生效日、候補與可承接日期、三個主要操作與共用狀態 | 原卡 |
| 報價端 | 上節五點，以及 [composition.py](../../../../apps/api/src/modules/pricing/composition.py) 的介面檢查 | 原卡 |
| 訂閱目錄 | `subscriptions/service.py` 的 `PLANS` 仍是示範值，何時改讀核定方案由原卡與 SUBSCRIPTION 決定 | 原卡 |

## 待核定

正式金額、授權帶、容量門檻、超負荷標準、讀數有效時間、候補規則與舊報價撤銷政策都待公司核定。UC-13-A-E03 寫的是以新版本恢復承接。目前容量讀數恢復後同一版即可再售，若公司要求超負荷必須經人確認，主管應同時下暫停，或由原卡改為自動暫停。單位預期貢獻及其與實績的比較未在本次實作。
