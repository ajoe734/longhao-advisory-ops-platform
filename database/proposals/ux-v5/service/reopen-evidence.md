# UX5-SERVICE-DEV: reopen 原因與證據的對外查閱 — 範圍提案（非實作）

## 背景

`reopen_service_case`（`apps/api/src/modules/service_cases/service.py`）已驗證並持久化呼叫端送出的
`reason_code`／`note`／`evidence_asset_ids` 到 `SlaEvent`（`domain.py`），不再只留
`reason_code` 本身（Codex 第三輪 reopen 已修復，見 `tests/modules/service_cases/traceability.md`
「#5 結案類型與重開」）。

剩餘缺口：這三個欄位目前只存在記憶體內的 `SlaEvent`，**沒有任何既有 API 把它們讀出來**。
`ServiceCase.to_api()`（案件本身的投影）不包含它們；`reopen_service_case`／`resolve_service_case`
的回應本體就是案件本身，不是這筆 SLA 事件；本模組也沒有任何 `GET .../sla-events` 或
`.../reopen-history` 之類的既有 operation。因此 reopen 畫面（`CaseDetail.tsx`）與 admin 其他畫面
目前都查不到「這次重開的具體原因與證據」，只能看到 `reason_code` 曾經被接受過（透過
`allowed_actions`／案件狀態間接推論），查不到實際文字與證據 ID。

## 為什麼不在本卡直接加

- 新增對外查閱需要擴充 `api/openapi.yaml`（新 operation 或既有 `ServiceCase` schema 新欄位）與
  對應的 `api/operation-catalog.json`，兩者都**不在本卡 `write_scopes` 內**。
- `events/schemas/*`（若改用事件供其他模組訂閱重開原因）同樣不在 `write_scopes` 內。
- 這類公開契約異動照 `AI_COLLABORATION_GUIDE.md` §0.7 需要與可能受影響的其他模組（例如稽核、
  客服主管報表）協調之後再一次性設計，不適合在退修單一缺陷的小單元修復中附帶加入；否則會在
  未決設計下引入跨模組耦合。

## 提案：最小欄位與消費者

若之後要開放查閱，建議的最小揭露面：

| 欄位 | 來源 | 用途 |
| --- | --- | --- |
| `reason_code` | `SlaEvent.reason_code`（已存在） | 重開類別（既有 `REOPEN_REASON_CODES` 列舉，見 `CaseDetail.tsx`） |
| `note` | `SlaEvent.note` | 操作員實際填寫的原處置不足說明文字 |
| `evidence_asset_ids` | `SlaEvent.evidence_asset_ids` | 佐證資產 ID 清單（既有 `object_assets` port 驗證存在性） |
| `occurred_at` / `actor_id` | `SlaEvent.occurred_at` / `.actor_id` | 何時、何人執行這次重開 |

已知消費者（目前已確認的需求，而非推測）：

1. **本卡 admin UI**（`CaseDetail.tsx`／`operations.tsx`）：重開後若要在畫面上覆核「上次重開原因」，
   或讓客服主管在重新處理前看到完整的 note／證據，而不只是 `reason_code` 列舉值。
2. **稽核／申訴審查**（`qa/test_ux_v4_service.py` 的獨立複查情境、`test_m13_security_automation.py`
   的 tenant isolation 測試）：若未來需要稽核「重開是否有適當理由與證據」，目前只能從
   `AuditEvent`（只記 `result`／`reason_code`，不含 `note`／`evidence_asset_ids`）或直接讀
   repository 內部狀態，兩者都不是對外契約。

## 相容方案（二擇一，留待 steward 決定）

- **方案 A（新增唯讀 operation）**：新增 `GET /service-cases/{case_id}/reopen-history`，回傳
  `SlaEvent` 中 `action == "reopened"` 的分頁列表（比照既有 `list_case_interactions` 的 cursor
  分頁與角色授權模式）。優點：不改動既有 `ServiceCase` schema，純增量；缺點：需要新 schema
  （`ReopenHistoryPage`／`ReopenHistoryItem`）與對應的 `x-allowed-roles`。
- **方案 B（案件投影新增欄位）**：`ServiceCase.to_api()` 新增
  `last_reopen_note`／`last_reopen_evidence_asset_ids`（只揭露最近一次，不做歷史列表）。優點：
  不需要新 operation，呼叫端讀 `GET /service-cases/{id}` 即可拿到；缺點：只能看最近一次，案件
  多次重開的歷史仍查不到，且需確認既有 `ServiceCase` schema 的 `additionalProperties: false`
  是否允許新增欄位而不破壞既有 consumer 的嚴格驗證。

兩者都是對既有契約的**附加**（additive），不需要與既有欄位的既有語意衝突；唯一需要 steward
核定的是「只要最近一次」（方案 B，實作成本低）還是「需要完整歷史」（方案 A，成本較高但較完整）。

## 不在本提案範圍

- 不與 `DECISION-DEV`／其他任務共用同一套 schema 產生器或共寫同一份契約檔；本文件只列出本卡
  （UX5-SERVICE-DEV）這一個消費者的最小需求，供 steward 彙整多個任務的需求後統一決定。
- 不在本提案內修改 `api/openapi.yaml`／`events/schemas/*`／`api/operation-catalog.json`。
- 不承諾任何實作時程；本文件只是範圍與方案列舉，由 Supervisor／現任 steward 核定後再另開任務。

## 六審後接回範圍（UX5-SERVICE-DEV）

目前走既有 `get_service_case`、`resolve_service_case` 與 `reopen_service_case`。
`api/openapi.yaml` 的 ServiceCase 禁止額外 JSON 欄位，互動清單的安全投影也不提供內容資產。
本機 adapter 在有權結案的詳情 GET 附加下列 response headers，供兩個頁籤讀取同一版本的狀態。
這是待 integration steward 收錄的本地提案。不得向一般客戶開放此投影或將證據 ID 當成下載授權。

| 欄位 | 產生條件 |
| --- | --- |
| `X-Service-Closure-Block` | 原款待查、歸屬不符、技術義務未確認、原發送結果未知、缺通知。一次回傳優先處理的一項。 |
| `X-Service-Notice-Id`、`X-Service-Notice-State`、`X-Service-Notice-At` | 具結案權限且通過前置檢核時，回傳本輪最新有效通知的證據 UUID、sent／delivered／read／offline 與 UTC 時間。未回傳時 UI 停用結案。 |
| `Cache-Control` | 案件詳情回傳 private, no-store。 |

重開說明仍只在記憶體 SLA 歷史中。正式持久化請 data steward 依 `database/migrations/0001_domains.sql` 的
`support.sla_event`、`support.case_file`、`support.interaction`、`support.response_dispatch`、
`support.response_receipt` 與現行關聯約束規劃下列項目。

- 保留原始 `reason_code`，分欄保留交接佇列、重開說明與證據關聯。各表關聯以同一 tenant、case 為界。
- 重開事件 ID 區隔輪次，案件、互動、轉交與發送使用同一輪標識。時間相同的歷史資料若無法確認順序，保留待查。
- 回執須指向該租戶、原回覆的匹配發送嘗試。隔離回執不得在後續查詢自動升格。
- 線下通知及拒絕／撤回須保留原互動與權威核實來源，正式環境須核定觀察期間和非退款交接原因。
  本地合成環境的 1 日觀察窗與 invoice_copy_only 僅為測試設定。
- 以正式 PG repository 驗證同刻重開、並發 CAS、重播、跨租戶隔離、失敗回滾及重啟後證據查閱。
  本卡無 migration，通用資料庫 CI 不涵蓋尚未落地的 M13 欄位與 repository。
