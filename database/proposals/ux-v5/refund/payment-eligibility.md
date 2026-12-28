# UX5-REFUND-DEV-5 原付款資格與退款提案

接回 [UX5-REFUND](../../../../project/ux-v5-workpackets/UX5-REFUND.md) 的 UC-16。程式、相容欄位、遷移與測試在 [單一隔離差異](refund-lifecycle.patch) 內。依[重建與驗證紀錄](../../../../tests/modules/refund/ux5-refund-candidate.md)先在空目錄還原，以下路徑均相對於還原樹。現役 M02、M04、M14、契約、核心遷移和外部提供者均未切換。

## 接回責任

|接回者|位置及條件|
|---|---|
|M04 AML|保留 #636 的 `refund_payment_eligibility`。由 `aml_cft/reviews.payment_decision` 從每個 clearance 的案件沿已知父鏈走到底，確認同租戶、客戶、申辦且經過原付款案件。B 獲准不能蓋掉 A 的拒絕。循環、矛盾或無法判定的祖先不放行。|
|M04 與資料治理|#639 的 `database/proposals/M04/003_review_origin.sql` 先在隔離庫驗證。由 `aml_cft/postgres_repository._Unit` 檢查強制 RLS，讀取最小父子投影，新增案件時在同交易寫關聯。舊資料不從最近一次核准猜親屬關係。正式升級前須逐案處理未能追溯的關聯。|
|M14 LEDGER|在正式宿主按租戶綁定 repository 與可信中性資格埠。隔離樹 `longhao_platform/synthetic_projections.bind_refund_eligibility` 僅接合合成世界。未配置來源時禁止出款。套用 LEDGER 補充 schema 後再套本提案 `database/proposals/ux-v5/refund/lifecycle.sql`，再切換讀寫。|
|M02 SUBSCRIPTION|由 `ContractsEntitlementsService.refund_timeline` 回傳指定契約的申請、生效、履約停止時間及其他有效契約數。財會無權透過這個介面讀取簽約原文。G2 未結負債仍由原卡接合。|
|API 與後台|同步核對 `api/build_contracts.py` 及 `api/openapi.yaml` 的可選欄位，審查下列本機提議路由後才提升到共用目錄。UI-29、UX4-15 使用 `FinanceRefundScreen`。|
|財務、法遵及金流提供者|核定版本、金額公式、條款、受款證明、拒付期限與裁決政策後才配置正式服務。外部回覆與支付皆須通過提供者契約測試。|

## 授權與交易

- `finance_control/service.py` 的 `approve_refund` 要求異人、申請與覆核證據、版本及原付款。僅主管決定可支撐有關聯的付款。財會保存中性識別、版本與證據，不將 AML 內文、案件 ID、限制理由或歷史 clearance 傳給畫面。版本 0 只代表取得原付款已驗證且無關聯的回覆。沒有版本的歷史核准需重新覆核。
- `execute_refund` 只允許退款服務，先查原鍵，在實際提交前重驗付款、核准時的 clearance ID 與版本、到期時間、占用與受款證據。查詢失敗、資格不明、拒付或版本漂移均不得送出。原鍵已送但結果未知時只能查原單。僅保留提交標記且取得提供者明確未送出證明才可重試原鍵，空回覆與呼叫端自報均不足。
- `refund_policies` 為可核決版本集合，預設空。試算顯示分配加總與服務日數，金額需通過原收款、發票行、幣別、認列與稅額檢查。合成版本僅用於驗流程，未核定日數基準、比例、捨入與正式爭議金額。畫面維持 TBD。
- 退回與明確失敗都沿用 `POST /finance/refunds/preview` 及 `POST /finance/refunds`，傳 `revision_of` 和 `revision_version`。核對同製單人、同付款與前版後另建待覆核版本。保留舊案收據和歷史，重複修正同一版拒絕。原送核意圖查詢只讀，操作權限由詳情重查。
- 預設只退原筆。本人替代方式只限明確失敗後，由製單人要求 `use_verified_return=true`。使用受信任宿主的 `verified_returns[(tenant, payment, failed_refund)]`，核對原客戶、政策、到期及證據，缺少或更動即拒絕。禁止草稿提供受款人或帳號。單一 `RefundProviderPort.submit` 增加可空證據參照，正式提供者須按原交易及證據解析同一受款人。此處未接真實帳戶。
- 儲存層須保留一個交易內的版本檢查、稽核、冪等收據與相關 outbox。出款先提交原鍵保留標記，再於交易外呼叫提供者。測試用的程序內互斥不能保證跨主機恰一次。正式宿主須提供持久化版本互斥與通路同鍵冪等，崩潰後優先查原鍵。

## 收款與回執核對

- 同一發票的全額退回以原付款為單位。M14 的 `traceability.retained_capture` 合計已確認的退款，逐發票行比對未稅金額與稅額。試算、送件、核准與執行重查重複款時加入本次申請，尚未確認的其他申請不算實退。預收、可用餘額、認列、分配及服務轉接只看已確認的部分，按最後一筆確認時間檢查保留款已入帳。
- 保留款須同租戶、申辦、客戶、發票、幣別及全額，且為不同交易。`capture_rank` 先選已收款，再選未決拒付（open、answered）。排除 lost、未收及累計已全退。同級先選無占用者，再按付款 ID 排序。占用指尚未確認且 consumes_balance 為真的退款，另扣可用餘額。已確認部分退款計入累計已退金額，不再占用。重複款核准、出款另要求原選取 ID 不變、paid、無爭議鎖且無占用，未決拒付不能用來授權出款。
- 累計全退後，僅重判同發票的首期或續期綁定。所繫付款已全退或失去收款資格才轉接財務選出的保留款，無合格付款才清除該綁定。仍有效的綁定（含未決拒付）不變。退續期款不能改動另一張發票的首期，即使首期已 lost。
- M02 首期沿用 received_refs 與 matches_payment。續期入帳時由 renewed_periods_paid 核對合約、服務行與價格。退款時逐行檢查既有 period_ref，只在原發票內維持已驗證的服務，不新建綁定。未決拒付可維持原服務，不能當成新付款啟用服務。單筆 lost 與退款完成後才 lost 的處理仍待核定。
- 確認、查詢與 webhook 共用 `_available_receipt`。同租戶其他退款已使用的回執不得再入帳。確認缺少有效編號也維持待查，不以本機產生的號碼結清。明確失敗可以沒有回執編號，有編號則一樣檢查歸屬。

## 拒付介面提案

既有簽驗付款通知的 `disputed` 可攜帶 UTC `reply_due_at`。同租戶付款已定位且證據有效時，交易編號、金額或幣別不符也須建立拒付工作項並鎖住出款，通知回 quarantined。一般 paid 或 failed 重送不得當作拒付裁決。已全退的原款保留 refunded 並隔離通知，仍建可回覆工作項，未決拒付收到退款確認仍保留鎖定。

若拒付早於收款，先隔離通知並保存工作項，保留 pending 或 authorized。裁決 won 本身不能產生收款。之後的 paid 可正常入帳和製單，`_verify_terms` 在核准與出款時依同筆付款的拒付紀錄擋下未決或 lost。已開案時，每個不同事件均保留通知、證據與其期限，生效期限只可補空或提前。相同事件與內容重送不追加。

|方法與路徑（/api/v1 下）|主體與請求|結果|
|---|---|---|
|GET /finance/disputes|同租戶 finance_operator 或 finance_checker|items 含 notice_id、payment_id、version、state、reply_due_at、notice_evidence_id、policy_version、can_reply、reply 及結果紀錄。requires_matching 提示差異，reported_amount 保存通知金額，refund_receipts 列本付款已確認的退款、回執及證據參照。補充通知 supplements 留原事件與證據，補空或提前期限，不自動延長。|
|POST /finance/disputes/{payment_id}|If-Match 與 Idempotency-Key 必填。notice_id、action 和 1 至 20 筆 evidence_asset_ids。reply 僅 finance_checker，pending、won、lost 僅 payment_adapter 服務身分。|核對本案與版本，通過授權及證據檢查後按現行設定重綁政策，policy_history 留前後版本、時間與操作者。reply 留下回覆證據，pending 保留未決，won 按已退餘額判斷原款，lost 保留出款鎖。無直接付款副作用。|

`dispute_policy` 預設空。缺政策、缺期限、期限已過、沒有證據或越權不得記錄回覆。未核定時仍保存服務身分提供的結果證據，保持未決及出款鎖，核定後須以新版本命令確認裁決。回覆表示保存已取得的回覆證據，未對外發送。拒付損失分錄、通路正式送達、主管逾期例外及外部裁決仍待具名權責方核定。歷史提案與實測差異見同卡驗證紀錄。
