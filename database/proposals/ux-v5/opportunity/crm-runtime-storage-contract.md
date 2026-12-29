# M10 業務機會 PostgreSQL 儲存契約

UX5-OPPORTUNITY-DEV-5 交付給 [UX5-OPPORTUNITY](../../../../project/ux-v5-workpackets/UX5-OPPORTUNITY.md) W01–W05 的共同儲存層。以 [宿主補丁](../../../../project/ux-v5-evidence/UX5-OPPORTUNITY/crm-postgres-host.patch)、[SQL 提案](crm-runtime-storage.sql)和[診斷紀錄](../../../../tests/diagnostics/ux5-crm-persistence.md)一起審查。尚未套入主線、編 migration 號或啟用正式供應者。母卡的外部驗收、政策核定及畫面重收維持原分工。

## 安裝與宿主邊界

1. 資料 steward 依序核對正式 numbered migrations、[M10/001](../../M10/001_crm.sql)、[M10/002](../../M10/002_source_policy_recovery.sql)、[來源欄位](source-case-facts.sql)、本補充 SQL。後者可重複套用。前置提案只執行一次。PG16 將 IN 正規化為 ANY，001 搜尋 IN 可能漏掉原限制。補充 SQL 只在已驗證的新版欄位限制存在且含擴充值時，移除指定舊版 kind、decision_status 限制，保留 001 列舉。不得將合成 seed 或測試補值帶進正式資料庫。
2. 在可信宿主建立 `PlatformRuntime` 時先關閉自動 discovery。於 `discover_modules()` 或 `modules.crm.plugin.register(runtime)` 之前，選擇 `runtime.m10_database_url` 或 `runtime.m10_repository`。後者接受 `PostgresRepository` 或其 `for_tenant(tenant_id)` 結果。設定 `runtime.m10_tenant_id` 為宿主授權的租戶 UUID 字串。已綁定的 repository 可提供該值，合成環境只允許 world 的租戶。沒有從 HTTP body、事件或自訂 header 選擇資料庫的入口。
3. 每租戶一組 service、router、consumer 與 worker。PG 宿主用 plugin.PostgresCrmService，繼承 SourceCrmService，保留同一組 API、身分、CAS 及冪等檢查。驗證後的 principal 必須啟用並符合綁定租戶。現有 `atomic(callback)`、`read(callback)` 和 `snapshot()` 不需增加參數。測試宿主透過 `world.bind` 和 `world.add_worker` 接入同一實例。正式排程器須從可信租戶清單逐一建立 `WorklistSweepWorker(service).run_once([tenant])` 與 `M10EventConsumer(bound, service)`，總線發布器也使用該 bound。正式排程、真實 EvidencePort、來源提供者及對外通道仍待宿主配置。現有 plugin 使用 FakeEvidencePort，production 註冊仍會拒絕。不可單靠 DSN 解除此限制。
4. `LONGHAO_M10_STATE_PATH` 僅在 development / test 明確選用 [SqliteRepository](../../../../apps/api/src/modules/crm/repository.py)。保留現有本機重啟及復原演練，包括 `tests/modules/crm/test_ux5_annual_obligation.py`、`test_ux5_opportunity_flows.py`、`scripts/recovery_drill.py` 及 `tests/modules/recovery/test_ux5_restore_drill.py`。完全未指定時沿用記憶體合成路徑。多重設定、空白 DSN、連線或權限錯誤一律拒絕。PG 不讀取或搬移 SQLite pickle，不鏡像另一個 repository。回退需先停寫並依核准備份復原。

## 寫入與讀回

| StoreState | 唯一儲存來源與重建方式 |
|---|---|
| marketing_attributions、opportunities、activities、conversions、work_items、suppressions | 逐列對應 crm.marketing_attribution、opportunity、activity、conversion、work_item、suppression。主鍵為 tenant_id 與 id。業務時間用 business_updated_at 保存，core.touch_version 另記實體更新時間與 CAS 版本。來源提供的母契約放 source_contract_id，同租戶 FK 指向 contract.contract。原服務明細鍵仍指向 contract_service。 |
| conversion_by_contract_service、work_item_by_dedupe | 由 conversion.contract_service_id 與 work_item.dedupe_key 既有租戶唯一鍵重建，提交前比對兩個記憶體索引。claim_history 保存 ClaimRecord。evidence_activity_ids 為歷次引用聯集，qualifying_activity_ids 為核定子集，第一筆對應既有同租戶 FK qualifying_activity_id。original_decision、refund_id 和核定子集保留沖回依據。 |
| source_rules、source_generations | source_rule_version 用 SourceCrmService._source_rule_id 與規則 revision。source_generation 保留批次規則、版本和有序 source_event_ids。重評不重寫舊批次。 |
| source_signal_receipts、source_decisions | source_signal_receipt 和 source_decision 均以來源事件 UUID 作租戶內列 id。保留評估快照、checks、facts、history、annual_receipt、接回與前案。finalized 為 false 時保留 S06 待處理決策，不提前建立完成索引。 |
| source_assignments | source_assignment 引用決策中的 signal 與固定 offer。保留初始 owner、移轉、日期更正、需求與分類更正。source_contact 依機會及 contact_no 追加，同一時間也有順序。 |
| applications、contracts、entitlements、ownership、support_cases、payments、consents、kyc_refresh_due、contract_service_to_contract | 既有提案沒有可承載這些上游鏡像的列。補充的 crm.runtime_projection 只存每個來源物件的型別值，以 tenant_id、collection、object_id 唯一識別。即時授權、付款、權益仍回權威 port 檢查。 |
| automation_runs、automation_reviews | 同一張投影表，以不同 collection 分隔。保存 AutomationRun、ContactDraft、AutomationReview，不使草稿取得派案權。 |
| audit_events | core.audit_event 只追加。redacted_changes 保留 M10 標記、順序、用途、原識別、版本和結果。來源代碼或無資源 UUID 時以該 audit id 作 resource_id。含時區時間按 UTC 編碼，與 timestamptz 讀回一致，再以事件雜湊核對。 |
| outbox、inbox | core.outbox 僅載入 M10 產生的事件，available_at 對應 next_attempt_at。core.inbox 限 M10 收件者。首次收件依同租戶、producer、event_id 查原 outbox，核對事件、聚合、序號與雜湊，取原 schema 和 aggregate_version。無原件則回滾，不能假造版本或將序號當版本。 |
| idempotency | core.idempotency_record 的 operation 加 m10. 前綴。完整 response、error、aggregate_version 僅存在受 RLS 保護的 crm.command_response，FK 接共用收據。回應用 json 保序。保存期未定前 expires_at 為 infinity，未授予刪除權。 |

`storage_codec.py` 僅允許明列的 dataclass、DomainError 子類、日期、含時區時間、tuple 及 JSON 基礎型別。帶標籤的值使用版本 1，記錄及錯誤的鍵集合必須完全相等。新增欄位、型別或格式須更新 diagnostics 的 FIELDS 清單、編解碼、SQL 對應與往返案例。未知內容、鍵與租戶不符、索引不完整時拒絕寫回。巢狀內容以排序鍵的 JSON 編碼比對，區分布林、整數和浮點數。任意 JSON 事實保留原本的資料鍵，不把外部名稱解析成 Python 類別。

## 同一交易的多次更新與核定證據

- work_item 按客戶去重。同一客戶有多份待審申請時，交易內的 _SweepItem 只接受逐次加一。替換物件不能跳版。既有機會同批接回多個來源時，_Unit._advance 核對新增的 crm.opportunity_changed 版本連續、完整。每一步都用前一版做 UPDATE 條件，配合 core.touch_version 逐版遞增。最後一步寫業務欄位，全部事件與狀態一起提交。
- 目前共用 CrmService.decide_conversion 只回傳累積活動，未公開局部變數 qualifying_ids。PG 宿主在同一個 _run_command 回呼保存核定前的候選範圍。_DecisionInputs 只記錄該次指令從 transaction_at 取得的成交時點，重送命中收據時不重查。服務核准後，以相同的 v1 條件核對主管指定活動或原認領清單、機會、業務、owner_since、發生和登錄時間、補登核定、最早已確認交易。保留合格活動的輸入順序並去重。自助成交不留業務核定子集。未提供子集的業務核定、未知政策或變更已核定子集均拒絕。
- 此篩選條件暫時在宿主重述，接回前必須對照實際 service.py 政策。共用檔移交後由服務直接將 qualifying_ids 寫入 Conversion.qualifying_activity_ids，刪除 _DecisionInputs 與 PostgresCrmService 的核定包裝，保留欄位和回歸。已核定的歷史資料須由 steward 從原核定紀錄補值，不能從歷次認領猜測。未補值時拒絕載入有業務歸因的舊列。
- OutboxPublisher 用每次領取的唯一識別與期限核對完成或失敗回寫。有效租約不搶，過期或重試先以 event_id 查詢發布端。accepted 只補記完成，not_found 才送原事件，不明結果依既有退避與上限轉 retry／dead_letter。正式供應者還須支援以事件識別去重及可靠查詢，合成 bus 的結果不保證外部只收一次。

## 隔離、復原與正式前提

- 連線使用 NOSUPERUSER、NOBYPASSRLS 的 longhao_m10 成員。每次交易設 LOCAL ROLE、pg_catalog search_path、UTC 及交易內 app.tenant_id，檢查 INSERT、必要 SELECT／UPDATE、強制 RLS 和 tenant_isolation。不可將可自行設定 tenant GUC 的資料庫登入交給終端客戶。缺租戶和跨租戶查詢見零列，插入與越界變更由 WITH CHECK 拒絕。
- 共用稽核原為僅寫。為完整往返，提案僅授予指定欄讀權，另以 restrictive SELECT 限制為同租戶 M10 標記、m10. 動作及 internal／personal 分級。仍需平台與資料 steward 核准。不同模組既有事件總線的權限維持原狀。M10 不更新上游業務表。
- 每個寫入交易先拿租戶 advisory lock，在 READ COMMITTED 下取得鎖後才讀。服務先處理收據與版本檢查，repository 僅寫異動列，更新版本化實體時比對舊版本。讀取用 REPEATABLE READ READ ONLY。錯誤或斷線須以上次相同鍵重送。服務捕捉 DomainError 後另開交易記拒絕稽核，不能把它算作原交易的成功事件。
- 現有 callback 需要載入整個租戶，容量與鎖等待仍須用核准資料規模壓測。舊列若缺 due_at、worklist、來源事件順序或新版快照，須先由 steward 核對補值。測試只對已知合成資料補值。正式 actor、M01 客戶、證據、合約明細及 worker 的 service actor 須先存在。現有 conversion 的 converted_at 非空，暫以決定時間或建立時間保存，未核定前不能當成交或獎金依據。
- 正式需求次數、觀察窗口、冷卻期、成熟期仍為 TBD。合成設定不啟用自動派案，不改付款、歸因或分潤權限。

## 共用檔移交

1. 由 Supervisor 先收斂 [SUBSCRIPTION](../../../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 的 M02 契約事件、續約指示與 M10 消費路徑。對 PR #688 每次新 head 重做補丁試套與型別盤點。
2. 鎖定該基準後由資料 steward 排序 SQL、核准角色與補值，宿主和 worker steward 在共用檔移交後套入補丁中的 apps/api/src/modules/crm/{domain,plugin,postgres_repository,storage_codec}.py 及 workers/tasks/crm/tasks.py。保持 service.py、ux_sources.py、source_policy.py、synthetic_sources.py、consumer.py 由原 owner 管理。維持已發布 HTTP、事件及 RBAC 契約。
3. 再接 [ATTRIBUTION](../../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) 的 ownership、移轉、覆核、成交與退款。逐欄對照 owner_since、claim_assignment_id、transfers、promise_review、original_decision 和 refund_id。預覽用 confirmed_duplicate 尚未納入 source-case-facts 的正式分類限制，須另由該卡與 steward 核定後才開放。
4. 五檔落地時移除診斷開頭的 COPY、archive／tar、兩次 git apply、暫存匯入路徑和清理，ROOT 改用 checkout 並驗證實際匯入檔。移除 workflow 的 patch 觸發路徑及套用字樣。SQL 編號後改跑正式 migrations，移除重複套用提案步驟。保留 SHA、PG16、JUnit、失敗與零略過檢查，重跑同版整合及外部驗收。
