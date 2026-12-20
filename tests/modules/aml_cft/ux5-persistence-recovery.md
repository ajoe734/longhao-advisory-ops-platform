# UX5-AML-DEV-9 受限儲存與恢復

接回 [UX5-AML](../../../project/ux-v5-workpackets/UX5-AML.md) W04、UC-17-C、S17.3 和 W05 的限制保留。起點為 fetch 後的 origin/dev `dac24ebf229b048770623fa69f708bcbf0e7cbbb`，無同分支 PR 或退修。沿用 [DEV-3](ux5-filing-lifecycle.md) 的 `filing.advance`、`AmlCftService._run_command`、提交意圖與回執兩次提交，[DEV-7](ux5-filing-native-entry.md) 的 `plugin.register`、`http.ROUTES` 與逐次授權，以及 [DEV-8](ux5-filing-schema.md) 的受限 FK、RLS、不可變證據與版本。母卡與外部驗收不變。

## 實作前盤點與 data steward 差異

依 database/migrations/0001–0004、database/proposals/M04/001、002 及 [申報 SQL](../../../database/proposals/ux-v5/aml/filing-lifecycle.sql) 逐項核對 repository.StoreState。後三份是提案，尚待編號、回填、授權。以下差異交 steward，沒有變動共用 DDL 或現場角色。

| StoreState 欄位 | 權威表、衍生來源與缺口 |
| --- | --- |
| screenings、screening_request_index | aml.screening 與 kyc.submission 同租戶同客戶連到 application_id。provider 和 provider_request_id 有部分唯一索引。001 補 scope、reason_code、manual_required。仍缺 policy_version text、provider_ref text、restricted_identity_asset_id uuid 同租戶物件 FK、expires_at timestamptz。建議補欄及回填。新 dispatch 在 core.job_lease.checkpoint 用受限原件引用保留請求與結果上下文，不能清掉已結束的 checkpoint。 |
| cases、case_id_by_payment | aml.case_file、case_screening_link、case_evidence_link、case_payment_referral。application_id 由篩檢或轉介反查，opened_at 對應 created_at。maker 從承辦與動作重建。core.legal_hold 是只讀保全權威，寫入由 M14 負責。restricted_notes_ciphertext 舊密文不可覆蓋。歷史孤案需回填同租戶 application_id FK。 |
| case_actions | aml.case_action 的 restricted_detail_ciphertext 需受控加解密，保存理由、note、證據清單、期限、覆核人。歷史無內容不得虛構。 |
| filings、filing_receipts | aml.filing_revision、filing_evidence、filing_decision、filing_intent、filing_receipt。由最後一表按租戶、通路、回執號查重。core.object_asset 僅有 metadata，全文、資格與原回執須由受限物件端供應。禁止以預覽或歷史 action 代替。 |
| declarations、declaration_by_application、read_grants | 001 的 aml.declaration_receipt 與 case_read_grant，以 tenant/application 唯一鍵、case/auditor/期限還原。 |
| clearances、clearance_by_application | aml.business_clearance 逐筆新增，依 application、version 取序。建議同租戶同申請版本唯一約束。過期回呼的 valid_until 早於 decided_at 與 0001 CHECK 衝突，需允許 expired 的歷史期限或另列實際期限，不可偽造核決日。 |
| audit_events | core.audit_event 只准 INSERT。映射 restricted_aml、必要 resource_id、outcome、event_hash。跨事件 prior_hash 需平台提供受限鏈結函式，不能擴大 M04 讀取權。 |
| outbox、inbox | core.outbox 限 producer M04，core.inbox 限 consumer M04。後者須保留 envelope 的 aggregate_type/version、schema_version。outbox 重驅理由由 audit 留存，無獨立 redrive_reason 欄。 |
| idempotency | core.idempotency_record 共用區僅放受限結果定位，按租戶、人員、操作、鍵查回。filing_intent 的 key_sha256、request_sha256 在一般 TTL 後仍需可查原。 |
| jobs | core.job_lease 的 M04 專屬 job_key、worker_id、lease_until、fence_token、checkpoint。建議 steward 限制共用可靠性表按模組讀寫並核定保留期限。 |
| automation_runs | 無對應表。建議 aml.automation_run，以 (tenant_id,id) 主鍵、同租戶 case FK、capability、model/prompt/ruleset_version、source_refs、input_sha256、draft_asset_id、status、created_at、強制 RLS 與不可改寫。automation.py 不在本卡，正式摘要未啟用。 |

另需 Build steward 將 requirements-dev.txt 的 psycopg[binary] 納入正式 API 與 worker 安裝。正式 KMS、不可變物件與核定保留政策、M04 專用連線、有效 actor、資格、外部通路與 BIZ-AML-01 均未以合成測試代行。
