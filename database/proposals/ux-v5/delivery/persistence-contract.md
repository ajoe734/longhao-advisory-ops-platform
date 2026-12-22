# M09 逐會員交付的 PostgreSQL 提案

本提案接回 [UX5-DELIVERY](../../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 W02、W03、W04。平台探索、重啟與拒絕案例見[驗證紀錄](../../../../tests/modules/legendflow_delivery/ux5-persistent-composition.md)。

## 適用條件

資料 steward 仍負責正式 migration。測試從空白 PostgreSQL 16 資料庫開始，依序套用 `database/migrations/` 的全部 SQL（本版 0001 至 0008），最後套用 [persistence.sql](persistence.sql)。此提案已含舊 M09 提案的 preference、job 與 correction FK，不要疊加兩份提案。未改共用 migration、API、事件 schema 或其他模組的資料表。

現有非空資料庫需另做資料盤點和回填。逐筆核對原 recipient、customer、entitlement、內容與證據資產、provider key、回執、工作與撤回狀態，再驗證外鍵與非空條件。無法對應的歷史資料要隔離查證，不能憑空補 ID、猜測已送達或重送。由 steward 決定正式遷移、備份、切換及還原程序。測試用資料庫可整庫丟棄，沒有對正式資料庫執行升降版。

## 身分與組裝

- 啟動端以私有設定傳入 DSN 給 `configured_repository`，將結果和權威、金鑰、通路及事件 ports 注入 `M09Host`。不得從 HTTP 參數選 backend 或傳入租戶。服務、router、consumer、dispatch worker 及 outbox publisher 共用該 repository。正式模式要求每個使用的 port 明示 `is_fake=False` 並具備對應操作。只允許明示 test 組裝搭配合成 ports。合成平台另保留記憶體測試實作。
- 受信啟動端以 `synthetic_providers=False` 呼叫 `PlatformRuntime.bootstrap(config, authenticator=issuer, discover_modules=False)`，在探索前提供 `runtime.m09_host` 及 `runtime.m09_context_resolver = M09ContextResolver(runtime.authenticator, bindings)`。接著呼叫一次 `runtime.discover_modules()`，確認 M09 載入，再由 `create_app(runtime)` 掛入 HTTP 路由。manifest 會經 `plugin.register` 呼叫 `composition.register_configured(runtime)`，不另行明示掛載。三種環境都要求相同的平台驗證器與正式的 port 檢查。缺件或混用會使 M09 標記為 `broken`，不建立合成服務。重入會拒絕第二個路由。
- 驗證器與會員對應介面均須宣告 `is_fake=False`。每次請求重新驗證 principal 與啟用狀態，僅 human 轉為 staff。會員以 M01 的 `bindings.customer_for(principal)` 在該租戶解析，缺對應即拒絕。webhook 租戶仍取自驗簽後的 key。
- 只有 `test` 或 `development` 明示 `synthetic_providers=True`，且未提供主機或身分解析器，才建立記憶體 repository、合成通路、訂閱及派送工作。單獨注入任一項也會拒絕。正式啟動端仍須提供受信依賴，本卡不自動建立外部連線或變更全平台 readiness。
- 持久化訂閱由排程端呼叫 `host.consumer(tenant_id=trusted_tenant)`，缺少租戶即拒絕建構。事件 envelope 的租戶必須與訂閱相符，才可讀取原件或寫入 inbox。派送與 outbox 的 `run_once` 也須由排程端提供租戶。上游事件來源驗證仍由 broker 接線負責。
- login 須為非 superuser、無 BYPASSRLS、可切換至 `longhao_m09` 的專用角色。每次建立連線均檢查有效權限及強制 RLS，交易內設定角色、時區及 `app.tenant_id`。RLS 防範受信租戶上下文內的跨戶存取，持有 DSN 的任意 SQL 執行者仍可自行設定 GUC，故 DSN 僅交受信主機。缺設定或錯誤角色在啟動時拒絕，連線中斷回 503，無記憶體回落、雙寫或雙讀。
- 預先由身分權威建立同租戶 core.actor，包含申請會員、經辦與主管、consumer 使用的服務 actor，以及由 M09 namespace 與 integration key ID 算出的 webhook 服務 actor。M09 沒有建立這些身分的權限。外部金鑰、加密及輪替均由部署端管理。

## 交易、索引與復原

| 觸發操作 | 交易範圍與復原依據 |
| --- | --- |
| W02 查詢 | `Scope` 從伺服器取得租戶。feed 另依會員及 legendflow 通路過濾，權益即時重查。授權 staff 由現有 deliveries 清單讀取逐人、通路、狀態、權益版本、回執及可用動作。讀取交易用 REPEATABLE READ。feed 在稽核交易重驗期限及主報告、關聯報告撤銷。feed、報告存取、重驅及送出前均用同筆權益的本機投影否決已知失權、過期或歸屬不符。投影不能獨立授權，其他契約的終止不影響本筆。 |
| W03 事件與命令 | READ COMMITTED 寫入先取得租戶級 transaction advisory lock，等候者再讀已提交狀態。命令以租戶、actor、操作、key 和請求雜湊判定回放或 409，版本不符回 412。資料列以舊版本 CAS 更新。事件以 tenant、consumer、producer、event_id 去重。StoredInboxReceipt 隨原筆保存經驗證的 schema_version、aggregate_type、aggregate_version 及 sequence_no。序號比較限同租戶、producer、aggregate_type 與 aggregate_id，避免同 UUID 的合約事件擋住權益撤銷。publication.created 在交易外準備權威資料，交易內再判重並寫 message、job、投影、inbox、audit 和 outbox。對帳及重驅由 _run_command 一次寫入冪等收據和一筆命令稽核。成功保留經驗證的操作原因，拒絕以應用錯誤碼為準。同鍵重播不增加命令稽核。 |
| W03 回執 | 交易內檢查 nonce，再判斷命令與 provider event。相同 nonce 一律拒絕，合法重試用新 nonce。message、receipt、nonce、冪等收據、audit、適用的 outbox 一起提交。失敗全數回滾。可確定的權限拒絕另行稽核。 |
| W03 派送 | 每個 publication、recipient、channel 唯一，provider key 不變。送出前核對完整發布快照，包含有序的關聯報告、建議版本及核定文案。外部查核後再次檢查權益、內容期限、本機撤銷及並行對帳結果。先在 dispatch_job 提交送出意圖與查核時間、權益決策 ID，再呼叫通路。結果、回執或對帳將原查核證據帶回 message，查原筆不會用查詢時間覆蓋它。 |
| W03 原筆恢復 | 通路回 timeout 或 unknown 時，先在同一交易保存原編號、未知狀態、attempt、outbox 並保留租約與送出意圖，提交後才 lookup。即時查詢仍未知且沒有編號時只更新重試工作。逾期工作若仍有 provider_pending 或訊息未知，只查原鍵。人工查詢直接拋 TimeoutError 時回可重試的 HTTP 503，保留原狀態、編號、版本與可重試的命令鍵。人工或自動查詢如回傳異筆編號，即使是拒絕也不能把原筆轉為可重送。未確認結果可進有界重試及死信，明確失敗才允許重送。已成功的訊息不再送出。若程序在收到編號後、提交前停止，仍只靠原鍵查詢。外部恰好一次無法由資料庫保證。 |
| W04 撤回與訂正 | 保存發布版本、簽章、內容雜湊、核准文字、報告清單、撤回、撤銷及訂正連結。撤回取消尚未送出的工作。已送出但結果未知或意圖尚待確認的工作保留查詢原鍵的能力。查詢只用通路及原鍵，不傳收件人或內容。查回受理不恢復會員讀取權，若確認失敗，後續派送仍受撤回及權益檢查阻擋。替代訊息以 replaces_delivery_id 回連舊筆。 |
| 證據與轉送 | append-only attempts、receipts、automation drafts/reviews 及稽核鏈。共用 core.audit_event 和 M09 audit_link 用同一事件 ID。outbox 限 M09 producer，事件序號依 aggregate 累加，已發布狀態可重建。初始事件沿用 dispatch 鍵。後續 worker、對帳及回執的狀態事件採用 `status-changed:{message.id}:{message.version}`，避免不同操作者或整合身分合法重用同一 HTTP 鍵時撞上 (tenant_id, producer, idempotency_key) 唯一約束。既有已提交事件及通路原鍵維持不變。傳輸端仍需依 event_id 去重。 |

## 仍待正式整合

- 提案要求 `delivery.dispatch_job.provider_pending` 為真時同時保存 `pending_authorized_at`、`pending_decision_id`，清除時兩者均為空。既有未決工作如無原始查核證據，應隔離查證，不得以重啟時的權益補寫。M02 現行 port 只提供決策 ID、狀態與期限等資料，`checked_entitlement_version` 仍取自 recipient 快照。正式送出當下的版本須由 M02 提供。

- 權威來源的 publication、recipient、customer、consent、資產外鍵須由實際上游提供。既有 M09 把 report_version_id 作為 rendered_asset_id，測試明示建立對應資產。正式內容物件與報告版本的映射仍須與 M08 和資料 steward 核對。
- 現有 proof port 提供遮罩與路由指紋。提案允許密文及 KMS 引用成對缺省，不將明文寫入資料庫。此差異及正式加密、保留期限、冪等資料清理和稽核封存須另行核定。測試資料無真實個資。投影按租戶及操作載入，寫交易按租戶序列化，仍需正式流量下的容量、鎖等待及保存量評估。
- LegendFlow、LINE、SMS、email、真實報告與權益、broker 及 webhook key store 均未完成 provider contract 驗收。缺查詢或去重能力時保留未知並交對帳。母卡的 FOUNDATION、RESEARCH、Windows、歷史 URL 和外部驗收仍保留。
