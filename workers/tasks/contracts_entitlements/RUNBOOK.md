# M02 契約與權限 worker 操作手冊

本手冊只適用本機／測試 provider；不得用來啟動真實客戶通知、金流或 LegendFlow production 存取。

## 告警與判讀

- `m02_outbox_oldest_age_seconds > 30`：先確認 DB 可用、lease 是否過期、worker clock offset，再看 `last_error_code`。禁止更換 idempotency key 盲重送。
- `m02_gate_port_unavailable`：KYC/適合度/AML/付款 port 回 503/retryable 時，`decide_company_acceptance`／`evaluate_entitlements` 必須保持原狀態，不得以逾時推定通過或失敗。
- `m02_inbox_sequence_gap`：保留 retry receipt，待補齊前序事件或由權威來源重建；不可直接把 sequence 標成 applied。
- `m02_entitlement_recheck_dead_letter`：`EntitlementRecheckWorker` 的 job 進 dead_letter 時，人工重驅必填非空原因，並先確認對應 contract 目前狀態與 gate port 快照，避免對已終止或已暫停的 entitlement 盲目重算。
- `company_return_correction` 停在 `dead_letter`：M01 明確拒絕（`last_error_code` 為 M01 代碼），或連續五次結果未知（`company_return_unknown`）。在 M01 確認前，同一客戶的新承接一律被擋。先排除原因，再以 `TaskRunner.redrive` 附原因重驅；`CompanyReturnWorker` 會先以決定編號查 M01 原筆，不會重複要求客戶。不得直接把工作改成 `done`。
- dead letter 一般原則：人工重驅必填非空原因，並確認 provider lookup 顯示先前效果不存在。

## 事件消費邊界

`M02EventConsumer` 只做 inbox 去重、payload hash／schema 檢查與 audit；收到 `kyc.decision_recorded`、`suitability.assessed`、`business_clearance.changed`、`finance.payment_confirmed`、`finance.refund_confirmed` 只會建立一筆 `gate_changed_recheck`／`payment_confirmed_recheck`／`refund_confirmed_recheck` job，不直接改 entitlement 狀態——真正的授權判斷在 `evaluate_entitlements` 執行時，由各自 port 即時重查權威狀態完成（KYC／適合度／AML 任一失效都會把目標狀態降為 `suspended`，不只看付款條件）。`EntitlementRecheckWorker` 以 `TaskRunner.lease(..., kinds={"gate_changed_recheck","payment_confirmed_recheck","refund_confirmed_recheck"})` 只租用自己認得的 job kind，不會把 `refund_review`／`kyc_refresh_pending_review` 等其他 kind 的 job 租走又晾在 `leased`；`refund_confirmed_recheck` 的 job payload 用 `contract_id`（而非 `application_id`）直接定位契約。`kyc.refresh_required` 只建立 `kyc_refresh_pending_review` job 供人工複核，不自動 suspend；`LegendFlow` 或任何下游都不可憑事件自行開通或撤銷權限。

## 服務起始日到期重驗

`DueStartWorker` 找出已付款、權益為 `eligible` 且到達服務起始日的契約，以 `worker-due-start:{entitlement_id}:{version}` 呼叫 `evaluate_entitlements`。KYC、適合度、AML 與公司核定都在當下重查，失效者轉 `suspended` 或維持 `locked`，不會啟用。單筆失敗不影響其他契約，下次執行再試。續約期間不在範圍內：續約的付款條件尚未定案，不得以原付款自動啟用。

## 客戶資料退回送達 M01

公司以 `customer_data` 退回時，決定與 `company_return_correction` 工作在同一交易寫入。`CompanyReturnWorker` 把它交給 M01，由 M01 向客戶提出更正並保留疑點。既有契約與權益不受影響。

## 合成故障恢復演練

1. 將 `LocalEventBus.failure_mode` 設為 `timeout`，對已 accept 的 application 呼叫 `evaluate_entitlements` 使其產生 `contract.effective`／`entitlement.changed` outbox 項目。
2. 執行 `OutboxPublisher.run_once("m02-drill")`；確認 event 為 `retry`、attempt 增加、`contract`／`entitlement` 資料列與 audit 仍存在且未被重覆建立。
3. 將 failure mode 清空並把測試 clock 推進至 `next_attempt_at`，再執行 publisher。
4. 確認同一 event_id 只出現一次、狀態為 `published`，且 `contract.entitlement_decision` 沒有因重試而重覆產生生效決策。
5. 對帳 contract／entitlement／entitlement_decision 數量、audit correlation、outbox payload hash；將演練結果標示為 `FAKE_PROVIDER`。

## 還原後啟動

還原環境先停 publisher、`EntitlementRecheckWorker` 與 `DueStartWorker`，核對 inbox/outbox、contract/entitlement 狀態與各 gate port 快照。只有確認未知結果後才恢復排程；真實 LegendFlow／簽章供應商／KYC／AML／金流連線仍維持 `NOT_CONNECTED`。
