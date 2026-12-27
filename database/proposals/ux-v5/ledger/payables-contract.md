# UX5-LEDGER-DEV-3｜M14 供應商請款至異人核准的契約提案

[原卡 UX5-LEDGER](../../../../project/ux-v5-workpackets/UX5-LEDGER.md) 的 W03、W05，對應 UC-15-C 步驟 1、2 與 S15.3。[實測紀錄](../../../../tests/modules/payables/ux5-payables.md)。API、事件與 RBAC 已由母卡晉升到中央契約，合成組裝由 `finance_control/plugin.py` 掛載一次，見[差異表](../../../../tests/modules/finance/ux5-ledger-difference.md)。以下保留 DEV-3 當時的提案內容。DEV-8 已將資料表及其授權納入[正式 0009](../../../migrations/0009_payables.sql)，[正式遷移與驗證紀錄](../../../../tests/modules/payables/ux5-payables-migration.md)分列本機和 hosted 結果。

## 唯一接線位置與權威來源

保留 manifest 的 M14 `finance_control`。待 steward 核定後，唯一接線位置為 `apps/api/src/modules/finance_control/plugin.py::register(runtime)` 內既有財會 router 加入之後，由該組裝點呼叫一次 `modules.payables.composition.compose_payables(runtime, source=…)`。共用 `runtime.authenticator`、`runtime.commands` 及其 store。由 `longhao_platform.http.create_app` 加上一次 `/api/v1`。本次沒有修改該 plugin、bootstrap 或 manifest，沒有新增自動 discovery hook。

- 現階段只允許 `development` 或 `test` 且 `synthetic_providers=True`。非合成環境在註冊前即拒絕。預設應用程式沒有本路由。無來源時新命令回 503，讀回已保存快照與重播已提交收據不依賴來源在線。
- `ports.PayableSource.current(tenant_id, voucher_id, acceptance_id)` 只讀同一份本地權威快照。傳入的憑證 ID 必須是租戶內原件的穩定 UUID，來源須先將重傳、掃描、別名及更正歸回原件。供應商身分不同或同版內容漂移不可直接換件。原件消失、跨戶、ID 不符回 404，來源失聯回可重試 503。禁止向外查銀行或在命令內做跨系統寫入。
- `Voucher` 保存供應商 ID／版本、原憑證 ID／版本、期間、類別、成本中心、總額 Money、同幣未稅額與稅額、稅碼、預算及帳戶核實結果。十進位非負字串沿用中央 Money 的 14 位整數、最多 6 位小數，總額為正且等於未稅加稅。成本動因及分攤版缺漏時為 null，不能推算已認列成本。
- `Acceptance` 的 ID、版本、租戶、供應商、原憑證 ID／版本須逐一吻合，且 `accepted` 為布林 true。核對、送核、核准均重讀，最後兩步不得自動換版。預算未通過、帳戶未核實、不同幣、超額、稅額或政策不符均阻止送核與核准。
- `TrialPolicy` 以租戶、核決版本與同幣上限、稅務版本、稅碼及十進位稅率配置。合成試算只接受稅額正好等於未稅乘稅率，不猜稅率或四捨五入。缺政策時可建單與核對，送核及核准回 409。核准仍須與送核留存的整份政策一致。核決金額、稅務及取整須由公司核定，連同 [BIZ-FIN-01](../../../../docs/18-decision-register.md) 交由權責人接回。沒有正式啟用開關。

## API 與 RBAC 晉升

提案資源根路徑為 `/finance/payables`。可信 issuer 與平台有效角色判斷後，僅接受啟用的人員。每筆 POST 需要一個 `Idempotency-Key` 及一個強 `If-Match`。不接受 query、額外欄位、重複 JSON 鍵、指定租戶或自填金額／核實旗標。下表的 ID 為 UUID，來源版次為正整數。

| 方法與相對路徑 | operationId | 角色與條件 | JSON 輸入與成功結果 |
| --- | --- | --- | --- |
| POST 根路徑 | create_payable | finance_operator，If-Match `"0"` | voucher_id、voucher_version、purpose（去首尾空白後 1–240 字），201 draft |
| POST /{payable_id}/verification | verify_payable | finance_operator 原建立人，未核准 | voucher_version、acceptance_id、acceptance_version，200 verified，補件留前版並撤銷先前送核 |
| POST /{payable_id}/submission | submit_payable | finance_operator 原建立人，verified | `{}`，200 submitted，鎖定政策快照 |
| POST /{payable_id}/approval | approve_payable | finance_checker，submitted，與建立人及送核人異人 | `{}`，200 approved，出款未啟動 |
| GET /{payable_id} | get_payable | 同租戶 finance_operator 或 finance_checker | 200 目前版本，找不到或跨租戶 404 |

回應帶強 ETag、`payable_id`、`version`、`status`、`purpose`、`created_by`、`submitted_by`、`approved_by`、`voucher`、`acceptance`、`policy`、`previous_reviews`、`simulation_only=true`、`payment_status=not_initiated`。未產生的核對、送核及核准資料為 null。請款 ID 由伺服器以 tenant UUID 為 namespace，對 `m14.payable:<canonical voucher UUID>` 產生 UUIDv5。相同原件異鍵建立回 409 `PAYABLE_DUPLICATE_VOUCHER`，detail 是既有 ID。

命令名為 `m14.<operationId>`。收據以 tenant、actor、操作、鍵隔離，指紋包含 aggregate、預期版與原始 JSON 欄位。重播先重驗目前身分和參與資格，回原版及 `Idempotency-Replayed: true`。同鍵異文 409，CAS 過期或來源改版 412，缺前提 428，未登入 401，無權或自核 403。補件必須明示新的原件版次，再次送核。已核准不可覆寫。

API steward 需同步 `api/build_contracts.py`、`openapi.yaml`、`operation-catalog.json`、`schema-index.json`、`config/rbac-matrix.csv`、`mocks/fixtures.json`、`api/adapter-ports.yaml` 及 `api/database-projection-map.yaml`。正式接線前須補公司核決授權範圍、step-up 與資格快照、受控查閱稽核及歷史版本讀權。

## 事件晉升與交易

事件 steward 須在 `events/registry.json`、`events/schemas/`、`events/examples/` 及產生器晉升 `finance.payable_changed` 1.0.0。producer M14，aggregate_type payable，classification internal，建議 M14 作為待核／月結投影 consumer。沿用完整中央信封，payload 封閉且只允許下列四個必填欄位。

| 欄位 | 合成提案值 |
| --- | --- |
| status | draft / verified / submitted / approved |
| voucher_version | 正整數 |
| acceptance_version | draft 為 null，其他為正整數 |
| simulation_only | 固定 true，消費端禁止正式過帳、計獎或出款 |

每個成功命令交一個 PendingEvent，透過平台 store 的 `EventCatalog.require`、`validate` 完整驗證後，與狀態、financial 稽核、收據一起提交。無官方定義時 `EVENT_CONTRACT_NOT_REGISTERED` 中止交易。只有測試在暫存目錄附加提案，沒有跳過驗證或借用收入事件。正式事件需要另行審核合成隔離和 consumer 去重／亂序處理，不能靠修改旗標啟用。

## 持久化與原卡接回

1. DEV-8 已依[升級程序](../../../migration-operations.md)將本節建議的資料表納入編號 migration。[0009](../../../migrations/0009_payables.sql) 從乾淨的 0007 建立 `finance.payable`（複合主鍵 (tenant_id, id)，唯一 (tenant_id, voucher_id)，版本 CAS、同租戶 actor 與來源引用）及 `finance.payable_history`（不可覆寫的版本證據、numeric(20,6) 金額勾稽及 maker/checker 約束、送核／核准歷史），兩表皆啟用 FORCE RLS。已有 `finance.payable` 時中止，不得猜測舊資料歸屬、匯入記憶體資料、另載提案或由測試補權。
2. 持久化 repository 須讓來源核對與版本鎖、狀態、`core.idempotency_record`、`core.audit_event`、`core.outbox` 在同一交易完成。[0001_domains.sql](../../../migrations/0001_domains.sql) 的收據唯一鍵包含 actor、operation，但 outbox 唯一鍵為 tenant、producer、idempotency_key。記憶體 store 的事件鍵只在原鍵後加序號。PG adapter 須把 actor、operation 與序號納入穩定事件鍵，驗證跨操作同鍵不碰撞，並保留原收據範圍。已依[正式遷移與驗證紀錄](../../../../tests/modules/payables/ux5-payables-migration.md)實跑正式 migration、非 owner 隔離、雙連線競爭、中途故障、重啟讀回、還原與重送。
3. 合併後 W03 接正式來源、S15.3、分攤與沖銷。W05 接待核、缺成本、應付控制總額與月結。仍需付款批次、異人放行、原指令查詢、銀行結果與未知鎖重送。核准沒有支付、總帳或成本認列效力。母卡與外部驗收保留。
