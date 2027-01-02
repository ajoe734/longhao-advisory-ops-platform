# UC-12 CRM 契約增量提案

> 2027-01-02 起由 [contract-integration.md](contract-integration.md) 接續。M10 已移除 `attribution_preview()`，下列欄位由 HTTP 直接提供，「現行公開邊界」一節不再適用。正式契約仍待整合。

UX5-ATTRIBUTION-DEV-16 交回 UX5-ATTRIBUTION，由契約負責人整合至 api/build_contracts.py、OpenAPI、事件與產生型別。以下是本機 M10 服務的輸入與輸出。只有服務層明確呼叫 `attribution_preview()` 才可使用下列增量。此物件共用儲存、時鐘來源、授權、版本檢查、稽核與收據，命令仍會寫入。沒有對應的 HTTP 參數或標頭。沿用原路徑、既有必填欄位及錯誤格式，未列出的欄位不變。未變更正式 migration。

## 現行公開邊界

M10Controller 仍使用原服務。公開命令拒絕 capacity、hypothesis、promise_review、source_pool_entry_id、stop、transfer 與 confirmed_duplicate。原有申辦流程仍按現任歸屬核對，不能用缺少來源欄位規避認領。公開讀取、寫入回應及同鍵重送都不回傳提案欄位。包含巢狀規則試算、活動、個人績效與商機明細。

已確認重複的案件仍按更正後分母計算。現行 reclassified 列舉無法表達 confirmed_duplicate，公開回應該欄為 null，不冒稱為另一種更正。服務層保留分類與原因。公開成功數仍保留原績效，退款調整與淨成功數待新契約接回。正式畫面須等契約負責人發布這些欄位才能顯示完整差異。

## 寫入

租戶、操作者和角色取自已驗證身分。命令使用 Idempotency-Key、追蹤識別與既有稽核。更新另帶 If-Match，缺版本回 428，過期回 412。同鍵同內容重送取原收據。識別碼均為 UUID，時間為帶時區的 ISO 8601。權限不足回 403，格式錯誤回 422，狀態衝突回 409。

| POST 路徑與身分 | 請求與版本 | 成功結果及限制 |
| --- | --- | --- |
| /crm/sources/{source_code}/generations，sales_supervisor | 生效版 revision，{number, capacity?}。capacity 為業務 ID 對非負整數的映射，僅本次有效，傳入時未列者不新增派案。S06 不接受 | 201 {decisions, pending_signal_ids?}。傳容量才回待派訊號 ID 陣列。待派不建商機、不納入已派分母。無效人員拒絕整批 |
| /crm/opportunities/{opportunity_id}/source-case，sales_supervisor | 商機版，{action: transfer, owner_id, reason}，理由 1–500 字 | 200 案件，附 original_owner_id、transfers[] {from,to,reason,actor_id,at}。異人主管轉給不同且可承接者，現任與未結待辦一起改，歷史分派保留 |
| 同上，sales_supervisor | 商機版，{action: reclassify, classification: confirmed_duplicate, reason} | 200 案件及 reclassified。原派與現任不可自審，沿用結案更正流程，保留原分母 |
| 同上，sales | 商機版，{action: record_outcome, outcome: unreachable, next_step}，沿用可選聯絡欄位 | 200 案件含 contact_attempts、attempt_policy=TBD、attempt_limit=null、attempt_cooldown_days=null。只計數，不依未核定門檻自動處置 |
| /crm/opportunities/{opportunity_id}/activities，sales | 商機版，原活動加 promise_review?，值為 supervisor 或 compliance | 201 活動附所選目的地、review_state=pending、review_role=TBD、renewed_consent_required=true。建立或更新待辦，禁止推薦與核准成交。目的地不授予審核權，未實作核定與重新同意的解除命令 |
| /crm/sources/{source_code}/rules，sales_supervisor | draft 用最後版本的 revision，revise 用目標 revision。{action, number, settings, effective_from, data_fields?, hypothesis?}，假設 1–500 字 | 200 規則含 hypothesis。simulate 回 simulation.examples[] {signal_id,before,after}，代表判斷改變，須人工確認誤判。退回版本仍保留，排程不受它限制 |
| 同上，sales_supervisor | 生效版 revision，{action: stop, number, reason?}，理由預設 dispatch_stopped | 200 規則含 stop {reason,actor_id,at}，後續派案 409 dispatch_stopped。舊批不動。後續改版仍須獨立覆核 |
| /crm/opportunities，sales | 新建無舊版，{customer_id,type: reactivation,service_code,reason_code,owner_id,due_at,contract_id?,source_pool_entry_id?} | 201 商機。公司名單須核對 M11 同租戶、客戶、本人、目前有效指派及名單項目，回 source_pool_entry_id、claim_assignment_id。錯誤收據或重複開案拒絕 |
| /crm/conversions/{conversion_id}/decision，sales_supervisor | 成交版，原 approve 格式不變 | 200 成交。一般成交由 M02、M14 核對申辦、契約服務、公司接受、生效、已付及有效權益。無相符交易回 conversion_not_effective。指定促成人須本人事前雙向證據，否則回 422 evidence_insufficient |

## 讀取與事件

- 主管 GET /crm/sources/{source_code} 的 preview[].owner_id 為預計承辦，workloads[] 回 owner_id、open、segments、proposed、proposed_segments。分群欄位是群組對件數的映射。預覽不鎖定人員或容量。
- 同來源 GET cohorts 保留原 comparisons，主管另見 comparison_limits[] {baseline_number,current_number,month,reason: multiple_changes,direct_attribution: false,changed,before,after}。批次與業務統計分列 original_denominator、denominator、successes、refund_adjustments、net_successes，後兩者按件計，非退款金額。
- GET source-case 保留原 conversion、facilitator_id，另列 refund_adjustment {refund_id,conversion_id,at,state: reversed}。底層沖回事件仍送給下游。此投影只記首筆觸發沖回的調整，完整金流以財會為準。
- 沿用 crm.opportunity_changed（轉交、更正、聯絡、承諾送審、開案）、crm.source_generation_recorded（只計已處理項目）、crm.source_rule_changed（revision 遞增）、crm.conversion_decided（含沖回）。不把承諾內容或客訴明細放進事件。既有規則事件只有狀態與版次等摘要，停止時須重讀規則，不能由 approved 推知仍可派案。若要跨模組通知承諾待審、停止理由或更正前後值，須另核事件版本與接收端。
- 接收 ownership.assignment_changed 比對 assignment_id、effective_at，finance.refund_confirmed 取 refund_id。高優先客訴依 M13 投影阻擋開案及聯絡，正式限制來源由 UX5-SERVICE 接回。M11、M02、M14 讀取目前限 SyntheticSourceInputs，正式唯讀介面、持久化與跨模組契約測試待接。

## 離職生效時的權限與派案

M10 對已驗證的員工以目前伺服器時間查同租戶的 M11 離職紀錄。生效當下起拒絕員工讀寫，回 403 forbidden。查歷史清單的 as_of 不改變權限檢查時間，重送命令也要先通過身分與權限檢查。在職者新建商機或設定下一步時，指定已離職承辦回 409 owner_departed。來源批次與轉交沿用合格人員清單。沒有新增請求欄位或事件。這項檢查依賴 SourceInputs.departed，尚未供應該埠的環境無法據此證明已撤權。

## 一般成交的時間與客戶核對

M10 開案時承辦起點為商機建立時間，轉交時自伺服器交接時間起算。活動保留當時承辦起點（內部 owner_since），不得由請求指定。核准時活動人須為指定促成人，發生時間不得早於該次承辦起點或晚於登錄，且必須早於成交。後續轉交不改寫前任既有活動。既有資料若無可證實的承辦期間，不能逕行核准。拒絕只留失敗稽核，不新增成交裁定、收據或事件。正式持久化須保存承辦時點及歷史活動快照，本卡無共用 migration。

交易查詢由合成唯讀介面依同租戶核對 M01 申辦客戶、M02 契約與服務、M14 付款以及 M02 有效權益。核准者不能以請求欄位代替來源確認。這些內部證據不新增對外欄位。
