# UC-18 法遵命令與原鍵收據持久化契約

[UX5-COMPLIANCE](../../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) W01–W04 的 DEV-12 增量。沿用[原鍵收據契約](command-receipt-contract.md)及[既有 HTTP 查原入口](../../../../tests/modules/compliance/ux5-receipt-native-http.md)。DEV-13 已將資料表及其授權納入[正式 0006](../../../migrations/0006_compliance.sql)，[正式遷移與驗證紀錄](../../../../tests/modules/compliance/ux5-compliance-migration.md)分列本機和 hosted 結果。

## 組裝與授權

- 宿主以 `PlatformRuntime.bootstrap(ComplianceConfig(..., compliance_storage=PostgresConfig(dsn, chain)))` 注入連線與平台 `AuditChain.lock_prior_hash(db, tenant)`。連線設定不得由請求提供。chain 必須在傳入的交易內鎖定該租戶稽核鏈並取得前筆摘要，不得自行提交。M14 只有稽核新增權，沒有直接查閱整條稽核鏈的權限。
- `ComplianceConfig` 預設關閉合成來源。測試明確設定 `environment="test", synthetic_providers=True` 才可用合成附件執行七命令。關閉時不安裝合成 handler，寫入仍回 503。production 既有禁止合成、真實驗證器與模組完整性要求保留。核定狀態仍逐次取自 `ServiceCapabilityGate`，政策演練不授予正式展示或啟用資格。
- 明確的持久化配置優先於合成開關。註冊、命令、拒絕稽核、素材明細與清單、政策、原鍵查原皆使用模組自有 repository。未提供持久化配置且明確啟用合成來源才使用 `SyntheticRepository`。兩者不互讀、不複寫。無任何來源時仍可查服務閘門，法遵人工作業回 503。錯誤配置拒絕組裝，連線、權限、強制隔離或提交故障回 503，無自動重試。
- 由驗證器提供租戶及本人，People 解析當前有效職務，服務再做角色交集。交易內另查 `core.actor` 同租戶、真人、啟用且未離職。等鎖後重查 People，重播前也要求原操作角色，撤回限主管。素材建立人、核決獨立性、核准範圍、附件及政策引用沿用既有 handler。查原另以現況和歷史版本比對原本人、目標版次及留存證據。

## 交易及讀取

1. 每次使用新連線，拒絕超級使用者、BYPASSRLS 及非 longhao_m14 成員。交易內設定 search_path、longhao_m14 和 app.tenant_id，要求新表、core.actor、idempotency_record、audit_event、outbox 全部 FORCE RLS 且目前連線實際受限。0004 提供 core 既有授權，0006 僅新增 longhao_m14 的 compliance schema USAGE 及 command_revision SELECT、INSERT。
2. 命令在 READ COMMITTED 下依序鎖定租戶內的本人＋操作＋原鍵、政策看板、素材。使用交易級 advisory lock 覆蓋尚無列的首送。素材共用看板讀鎖，政策取獨占鎖，使素材使用引用和當次政策一致。查原與 GET 使用 REPEATABLE READ READ ONLY，同一次查詢中的各項判斷使用同一快照。
3. 先比對唯一的 core.idempotency_record。沿用 command_fingerprint 及驗證後首尾修剪的 canonical_command_json。異文 409，相同有效憑據取原回應、事件和公開狀態碼。查原由呼叫端送回原請求，資料庫保存正規化請求的指紋，無法取回原始 HTTP 位元組。新命令才執行版本比對，衝突 412。政策看板起始為 1，命令 expected_version 為公開 If-Match 減一，持久化版號為 expected_version 加一，公開回應再加一。
4. 已註冊的 CommandBus 和原 handler 每次產生一筆狀態、一個事件。交易依序新增遮罩稽核、經 EventCatalog 驗證的 outbox、core 收據、法遵版本。版本、稽核、事件、收據任一寫入失敗、零列或提交失敗均不回報成功。handler 的 403 在回滾後另記拒絕稽核，不產生成功收據或事件。
5. 事件沿用 compliance.material_changed 或 compliance.policy_changed，sequence_no 等於內部聚合版號。core.outbox 的鍵唯一範圍是租戶與 producer，故採 `compliance:<event_id>` 避免不同本人或操作的相同原鍵碰撞。原鍵只由 core.idempotency_record 管理。redacted_response 僅有類型、物件、內部版本、事件與綁定本人、租戶、操作、鍵、指紋及原回應的摘要。
6. compliance.command_revision 每個命令附加一版，state 保存含歷史的領域狀態，projection 只保存當時額外的回應欄位。與 core 三筆證據均有唯一同租戶外鍵。禁止更新及刪除。清單按首版 ordinal 分頁，以最新版本顯示狀態。POST /command-receipts:lookup 缺證、過期、未完成或不符時只回 unknown，不能靠物件已升版推定成功。查原成功一律清除 allowed_actions，後續動作重新 GET。失效但仍存在的原鍵不得重新執行。

## 使用比對與偏離案件

DEV-15 的增量，實測見[驗證紀錄](../../../../tests/modules/compliance/ux5-usage-review-postgres.md)。領域規則見[使用比對契約](usage-review-contract.md)，保存方式與事件欄位以本節為準。

比對依據 `usage_matches`、案件 `usage_deviations`、申報 `usage_filings`、重新核對 `usage_checks` 與確認 `usage_confirmations` 都是素材狀態的一部分，隨素材命令存入同一筆 `command_revision.state`。這些欄位不在公開素材契約內，所以不進 `projection` 與公開回應，回應若帶出這些欄位則拒絕寫入。使用命令的回應另含 `usage_review`，存入 `projection`，供原鍵重送取回原結果。

| 命令結果 | PostgreSQL 模式 |
| --- | --- |
| 使用相符、內容未核對 | 已支援，事件為 `compliance.material_changed` 的 `use` |
| 開立偏離案件、止用、查原、人工核驗、轉事故、申報判斷、重新核對、確認、結案 | 已支援，事件為 `compliance.usage_review_changed` |
| 撤回核准並為仍在線的位置開案 | 已支援，與撤回同一筆命令，事件為 `compliance.material_changed` 的 `withdraw` |

### 事件契約

`command_revision.event_id` 為 NOT NULL，並以外鍵指向 `core.outbox`，每個命令都要有一筆已登錄的事件。`compliance.material_changed` 的 `action` 沒有偏離或止用，用 `use` 代替會誤報為合格使用。因此使用以下事件，定義以 `events/registry.json` 及其 schema 為準：

| 項目 | 內容 |
| --- | --- |
| 名稱、版本 | `compliance.usage_review_changed`、`1.0.0` |
| producer、aggregate_type | `M14`、`compliance_material` |
| classification、consumers | `internal`、無 |
| ordering_key、delivery_semantics、dedup_key | 同 `compliance.material_changed` |

payload 六欄皆必填，不允許其他欄位：

| 欄位 | 型別 | 說明 |
| --- | --- | --- |
| `compliance_material_id` | uuid | 素材 |
| `case_id` | uuid 或 null | 案件。針對單筆使用的核對、申報與確認為 null |
| `use_id` | uuid 或 null | 使用紀錄。案件層級的動作為 null |
| `target_id` | uuid 或 null | 止用位置，開案與結案為 null |
| `request_id` | uuid 或 null | 原止用請求，開案與結案為 null |
| `action` | enum | `deviation_opened`、`takedown_requested`、`takedown_checked`、`takedown_verified`、`case_escalated`、`filing_recorded`、`use_checked`、`use_confirmed`、`deviation_closed` |

事件不含內容原文、原因、附件、人員或通路位置。

- **資料表、授權、RLS**：不需新增。0006 的 `command_revision` 已有 FORCE RLS、同租戶外鍵、禁止更新刪除，以及 longhao_m14 的 SELECT、INSERT。0004 已授權 longhao_m14 寫入 outbox。
- 事件只供內部索引，**不代表已通知通路**。

### 接線前須處理

- 受信來源目前在交易內讀取，會持有原鍵、政策共用鎖及素材鎖。來源過慢時，其他命令等鎖逾 10 秒會回 503。注入真實來源前，應改為先讀取再開交易。

## 遷移與接管

依[升級程序](../../../migration-operations.md)只套用編號 migration。0006 從乾淨的 0005 建立新表。已有 compliance schema 時中止，包含 [v4 提案](../../ux-v4/compliance/001_compliance.sql)、DEV-12 提案及重複套用。不得猜測舊資料歸屬、匯入記憶體資料、另載提案或由測試補權。回退應停用業務寫入並保留所有原鍵和版本，不得切回空白記憶體繼續接單。

合成測試以 infinity 暫存收據，未開放清除。真實附件與加密、稽核鏈權威、事件派送、跨程序 People 權威、正式保存與清理週期（含外鍵留存）、核定政策仍待各權責人接管。測試只驗證交易內事件，未驗外送或母卡外部驗收。
