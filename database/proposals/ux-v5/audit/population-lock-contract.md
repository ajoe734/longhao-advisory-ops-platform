# UX5-AUDIT-DEV-5 母體證明與鎖樣契約提案

接回 [UX5-AUDIT W01、UC-20-A](../../../../project/ux-v5-workpackets/UX5-AUDIT.md) 與 [S20.1](../../../../docs/ux-v5/text/S20_1.txt)。合成平台使用記憶體交易。持久化宿主使用[稽核交易與恢復契約](runtime-storage-contract.md)及正式編號結構。生產來源與畫面投影仍待 M14 及 API steward 確認。公司抽樣政策為 **TBD**，正式環境未啟用。測試使用合成身分及獨立宣告的假來源。

## 來源與證明

| 邊界 | 實作與待接線條件 |
| --- | --- |
| 既有資料來源 | `FinanceControlService.list_audit_events` 依同租戶、核定時間上限及排他 UUID 游標讀取。每頁先核對 `ServiceResponse.status` 為 200，再依 OpenAPI `AuditEventPage` 檢查。失敗回應即使帶有相符的頁面和清單摘要也要拒絕。UUID 嚴格遞增，續頁游標須是該頁末筆 ID。原始頁含未授權顯示的事件，先檢查進度再過濾。畫面游標只回傳已顯示的 ID。 |
| 核定範圍 | 取命令身分與計畫的租戶，內稽目的為 `internal_audit`。重新核對核定範圍摘要，僅取 `internal`、非遮蔽動作、精確主體類型與 ID、UTC 半開期間內的事件。每頁 `as_of` 必須等於核定時點，事件不可晚於該時點。核定後補登、版本與內容漂移仍須比對清單。 |
| 新增來源 port | `audit_population_manifest(context, *, scope, as_of, correlation_id)`。只傳核定範圍、時點與讀取脈絡。由來源依可稽核的全狀態台帳、水位與版本獨立提供下表宣告。來源端不得接收本地筆數、選中 ID 或摘要再原樣回填。現有 M14 未提供此方法。 |
| 信任與一致性 | 真實 adapter 須驗證供應方、回執完整性與版本有效性，固定對應租戶、分級、時點、範圍與一致快照。缺資料、結果未涵蓋、延遲入帳未排除時回傳不完整或失敗。頁尾、`total_estimate`、本地樣本與清單雜湊都無法自行證明完整。 |
| 權限與保留 | 只有主查可取樣與鎖樣，指定複查可查原件。改善責任人的最小投影不含來源。舊版無抽樣設定也無來源證明的計畫仍可保存單筆原件，沒有鎖樣資格。已存原件、舊封包與報告保持原樣，不倒填證明。 |

受信任來源的回傳物件限以下欄位。來源不得選樣或決定方法。

| 欄位 | 核對規則 |
| --- | --- |
| `tenant_id`、`scope_sha256`、`as_of` | 分別等於計畫租戶、核定範圍摘要、核定 UTC 字串。範圍摘要涵蓋 `period_start`、`period_end`、原核定順序的 `scopes`。 |
| `source_version`、`complete` | 不可空白的來源版本及嚴格布林 true。重取同時點時需保持相同版本。 |
| `outcomes` | 固定排序 `["denied","failed","success"]`，為 M14 事件契約可表達的結果域。現行核心要求實際有成功和失敗，逐一核對核定主體，另計拒絕筆數。業務上的退回、取消、未知等完整狀態映射仍須由相應來源與母卡補定。 |
| `count`、`manifest_sha256` | 只計授權範圍內事件的精確整數筆數及全清單 SHA-256。清單依來源事件 UUID 升序，每項含 `id`、`version`、`outcome`、`source_sha256`。原件摘要沿用 `AuditSourceSnapshot` 的來源欄位，排除擷取時點與摘要本身。 |

所有摘要皆採有序物件鍵、緊密 JSON、UTF-8、保留非 ASCII 字元與陣列順序，沿用既有 Python `digest`。實際合成向量見[交易測試](../../../../tests/modules/audit/test_ux5_population_lock.py)。授權母體事件 UUID 尾數 1、3、6 各有成功、失敗、拒絕一筆，另三筆範圍外資料排除。清單摘要為 `11bfe192f4250f55afb0adac0129452ccad4879d5cb18be989df0943c0b5ecd5`。

## 選樣與交易

透過 HTTP 與直接經 `CommandBus.execute` 的計畫建立、核定、選樣及封包均按 `AuditPlanRequest`、`AuditReason`、`AuditSamplingRequest` 核對輸入。主體必須在 `AuditPlanScope` 允許清單內，依主體類型與正規化 UUID 去重。選樣理由和鎖定說明不可空白，單筆工時為 1–1440 分鐘。輸入無效時回 422，選樣與封包不查來源。

1. 服務端在計畫核定時凍結設定。提案方法 `sha256-rank-v1` 以每筆的 `{manifest_sha256, seed, id}` 摘要升序排名，同分按 ID 排序，取前 `size` 筆。參數由服務端注入，不用呼叫者指定的 ID 代替排名。有效容量 1 至 500 沿用 `AuditEvidencePack.sample_ids`，超過母體直接拒絕。合成向量的 `synthetic-risk-1`、2 筆選出 1、6，`synthetic-risk-2`、1 筆選出 3。沒有正式預設種子、樣本數或風險門檻。
2. 第一筆取樣將 `population`、`sampling` 與原件同時寫入。保存來源宣告、範圍、清單、結果分布、母體摘要、方法及參數、排名選中的來源和 `selection_version`。再次取樣重讀整份母體，僅接受同版的選中項。拒絕以新快照覆寫舊版。
3. `seal_audit_evidence_pack` 再讀來源並核對全清單、來源版本、方法、參數、命中集合及原件。只有完全相符時寫入 `sample_lock`，包含原選樣依據及 `lock_version = expected_version + 1`。封包摘要涵蓋原封包欄位、依擷取順序的原件摘要與鎖定依據。報告繼續引用封包摘要。多次取樣與鎖定各自遵守原命令版本及冪等語義。
4. 持久化宿主的 `PostgresRepository.execute` 和合成平台的 `InMemoryAtomicStore.execute` 只在 handler 與事件驗證完成後一次提交計畫、成功稽核、outbox 與回執。讀取中斷回 503，無法核實、範圍缺口、結果缺口、資料不足、母體變更、選樣未齊回 409。拒絕時保留先前已提交的樣本與版本，沒有該次業務增量。授權拒絕與 M14 調閱日誌依法保留原行為。正式遠端來源需以快照版本或驗證回執在短交易內複核，避免持有資料庫鎖跨網路等待。

## 交回母卡與 steward

- [0007](../../../migrations/0007_audit.sql) 在同一交易建立稽核計畫、範圍、樣本、紀錄及只追加的母體、選樣、擷取及鎖定紀錄。母體鍵為 `(tenant_id, plan_id, selection_version)`，存核定時點、範圍與摘要、來源回執、來源版本、各結果數、清單物件引用與校驗碼。選樣列以同鍵加排名為主鍵，另設同版來源 ID 唯一，保存事件版本與摘要，方法與參數由同版母體提供。鎖定鍵為 `(tenant_id, plan_id, lock_version)`，外鍵連至選樣版、原樣本及封包紀錄，保留鎖定者、時間與整體摘要。資料表強制租戶 RLS，證據拒絕更新、刪除及截斷。物件 ACL 與法定保留由物件服務另行落實。驗證範圍見[DEV-17](../../../../tests/modules/audit/ux5-audit-migration.md)。
- 既有 `AuditSamplingRequest`、`AuditReason`、`AuditPlanDetail`、`AuditEvidencePack` 及 `audit.plan_changed.v1` 不增欄位。API steward 待補授權母體預覽、缺口及補件歷史、方法與核定資源、選中原件及鎖樣版查詢，另定補樣理由、新版審核與舊版讀取。禁止讓前端提交完整性旗標。舊 QA 封包正例應在測試裝配處提供已宣告的合成台帳和抽樣設定，並核對成功及失敗來源。
- 正式 HTTP 可明確注入持久化提供者。M14 生產來源、外部母體、S20.1 與公司政策仍待驗收。UC-20-B/C、其他畫面、獨立複查與完整合併後驗收仍由 UX5-AUDIT 保留。
