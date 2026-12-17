# M04 受限申報持久化提案

UX5-AML-DEV-3 接回 [UX5-AML W04、UC-17-C](../../../../project/ux-v5-workpackets/UX5-AML.md)。本卡只在 M04 的 `StoreState` 與 `InMemoryRepository.atomic` 實作。以下交 data steward 排 migration 序號、權限與驗收。未套用 DDL，未驗證 PostgreSQL 或程序重啟後的持久性。BIZ-AML-01 的通路、核決資格、補正及留存政策仍待核定。

## 基線和資料邊界

- [0001_domains.sql](../../../migrations/0001_domains.sql) 的 `aml.case_file` 以 `(tenant_id, id)` 為主鍵，`version integer` 做 CAS。[0002_isolation_indexes.sql](../../../migrations/0002_isolation_indexes.sql) 的 `core.touch_version()` 遞增版本。每筆異動只推進一次，SQL adapter 必須讀回新版本，避免又在應用層加一。
- `aml.case_action` 是不可改寫的案件動作。`record_filing_reference` 只留歷史引用，沒有權威提交鍵、核決摘要或可驗收件證明。禁止回填為已申報，禁止缺少新回執時從舊 action 補成功。保留 [M04 案件證據關聯提案](../../M04/README.md) 的接點。
- 只允許 M04 受控交易寫入。所有新表使用 `tenant_id uuid NOT NULL` 並強制 RLS，以可信交易上下文的 `core.current_tenant_id()` 同時限制讀取和寫入。外鍵一律含 tenant。人員引用 `core.actor`，附件引用 `core.object_asset`，核對案件歸屬、`restricted_aml`、不可變物件版本與全文 SHA-256。禁止以預覽、客戶端自填摘要或單一租戶內任意檔案替代。
- 限制獨立讀取入口、拒絕一般 CRM／客服／搜尋／匯出及泛用稽核帳號。使用企業 KMS、加密物件及核定保留策略。新證據採 append-only、拒絕更新及刪除，遵守 `core.legal_hold`。任何申報狀態都不寫 `aml.business_clearance` 或解除案件保全。

## 建議的新增資料

以下各表前綴為 `aml.`，鍵欄位均非空。令 R 為 `(tenant_id, case_id uuid, revision integer CHECK (revision > 0))`。時間欄位用 `timestamptz`，摘要用 `char(64)` 並檢查小寫十六進位。保留每次寫入的案件版本及時間，以便按原命令讀回。

| 表 | 鍵、資料與約束 |
| --- | --- |
| `filing_revision` | PK R，案件 FK 至 `case_file`。保存 maker、建稿時間、內容加密原件引用、文件摘要。補正的 `correction_of` 小於本版且與原回執引用成對存在，複合 FK 限同案已有回執的版本。編修補正保留此關聯。 |
| `filing_evidence` | PK R 加 `position integer`，FK R，另設 R 加 `asset_id uuid` 唯一。保存物件版本與 SHA-256，至少一筆且順序固定。 |
| `filing_decision` | PK、FK R。保存 `approve / return`、文件摘要、決定者與當時資格證據、理由加密引用、核決時間、核決後案件版本與決定摘要。以複合鍵綁文件摘要並強制 maker 與 reviewer 不同。受控寫入時再查歷次申請者與案件承辦。 |
| `filing_intent` | PK `(tenant_id, submission_id uuid)`、UNIQUE R。只連到核准的 R 與決定摘要。保存通路、提交者、意圖時間、原案件版本、命令鍵摘要與請求摘要。按租戶／提交者／操作／鍵摘要唯一。提交識別由本系統產生，通路必須可依此查原。 |
| `filing_receipt` | PK 與 FK `(tenant_id, submission_id)`。同一通路的收件識別在租戶內唯一。以複合鍵與意圖的 R、通路、核准摘要一致。保存 `accepted / correction_required`、回存時間與受控原始回執引用。不得從未知結果生成此列。 |

模組 `FilingDocument.digest` 使用 UTF-8 的 `canonical_hash`，涵蓋租戶、案件、申報版次、建稿人、UTC 時間、逐字內容、有序證據與補正來源。`FilingDecision.digest` 綁文件摘要、決定、理由、核決人、時間及核決後案件版本。正式實作須固定序列化規格、保存核決當時身分資料，並以受控原件驗證，不以摘要替代原件或通路驗簽。

## 寫入與恢復

1. 每次先檢查有效職權、租戶與案件。鎖定案件及該命令的 `core.idempotency_record`。同鍵比對包含案件、原 If-Match 與完整本文的摘要，異文 409。新操作驗 CAS，未提供 428、過期 412。只允許核決最新草稿。新稿追加版本，原決定不移植。
2. 每次業務異動同一交易寫入受限列、案件版本、`core.audit_event`、`core.outbox` 和冪等記錄。沿用 `aml.case_changed` v1 最小內容與 `aml_restricted` topic，事件鍵只用不透明摘要和一般事件資訊。DB 稽核分級映射為 `restricted_aml`。拒絕另留中性安全稽核，無業務事件。正式 adapter 需對應既有稽核 outcome、不可空 resource_id 及完整性鏈。共用 `redacted_response` 只存定位資訊，敏感結果由受限資料重建。
3. 提交先確保文件、證據、核准摘要和版本仍有效。交易一寫入意圖後必須確認 commit 才能呼叫一次提交。遇到提交前程序終止、回應失聯或 commit 結果不明，先恢復意圖並只查原。意圖與命令對照不得隨一般冪等 TTL 消失。通路不符、查無、無法證明或回執不符皆維持待查，交由專責追查，禁止換鍵重送。
4. 交易二鎖定原意圖並驗回執歸屬。相同回執重入只回原結果，衝突回執拒絕並保留待查。即使案件另有歷史動作，也以原意圖與原版次核對，不改綁最新版。交易二失敗保留交易一。補正要新增關聯稿、重核及獨立提交，原報與原回執不變。

## 上線前與回復

由 data steward 對正式 schema 與 production repository 驗證跨租戶 FK／RLS、職權撤銷、證據改版、並發提交、原回執唯一性、兩段交易中斷與程序重啟、冪等到期、保全及拒絕外洩。確認 provider contract 與人工收件證明流程後才可啟用。回復先停新提交，保留原單查詢與稽核追蹤。已有意圖或收件資料時保留原表，採向前修復及逐筆對帳，禁止因回復重派或刪除原件。
