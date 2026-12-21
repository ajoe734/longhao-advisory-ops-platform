# UX5-OPS-DEV-20｜M14 治理組裝與復原條件

接回 [UX5-OPS](../../../../project/ux-v5-workpackets/UX5-OPS.md) W01、W02、W04、W05，G20-04、E2E-07。下列接線供平台維護者核對。正式環境保持關閉。

## 共享 app/http 最小接線

在非合成、非 production 的 bootstrap 明確傳入受信任的身分驗證器。平台組裝端於第一次建立 app 前執行一次下列步驟。供應端須由伺服器配置，請求不得選擇來源。

```python
from modules.recovery.composition import configure_trusted_governance
from modules.recovery.http import create_router

configure_trusted_governance(runtime, sources)
runtime.include_router(create_router(runtime, None))
app = create_app(runtime)
```

[平台 HTTP](../../../../apps/api/src/longhao_platform/http.py) 已為 runtime.routers 套用 /api/v1、共用依賴、correlation、錯誤處理與 no-store。不要再手動 include 同一路由。缺整組來源時略過 configure、仍掛治理路由，已登入的合法格式請求回 403。現有共享入口尚未自動執行上述接線，未掛載時仍為 404。合成環境保留既有 world 分支和 13 條路由，沒有 world 時只組裝十條治理路由。UC-21-C 的三條原筆查詢與交接仍需其原有 world。

## 可信資料責任

- [TrustedGovernanceSources](../../../../apps/api/src/modules/recovery/sources.py) 由各資料 owner 的本地唯讀投影組成。身分驗證器只接收 Authorization。CaseAuthority.resolve 依租戶、人員、aggregate、案號與動作查現職、用途及對該原件的存取。回傳 CaseGrant 須與完整 Principal 相符。不得從請求角色、前端快照或單純登入推導授權。
- committed_version 是獨立權威紀錄的最新已提交版本，須與命令庫一致。只有明確認定未受理的新案可回 0。缺紀錄、同步落後或復原尚未核對時回 None。若把剛清空的 runtime.store 當成權威來源，無法阻止舊命令重新建立案件。投影必須能在命令交易內同步唯讀查詢，避免遠端呼叫或鎖相依。
- 資安須提供 Impact、逐版 Evidence 與原通知 Receipt。個資須提供 Original、身分及範圍佐證、保存依據和原操作 Receipt。供應商須提供 VendorScope、綁定摘要的 Terms 和逐項 ExitReceipt。沿用既有處理器核對原件、版本、主管分權、核准、內容摘要和 operation_id。無觀察值可回 None，故障則回安全錯誤，不能宣稱已交付。
- 本卡不轉換 synthetic 標記。資安與供應商核心仍限定合成原件，可信介面只在 test 允許該類測資。個資來源無此欄位，來源真實性由配置端負責。正式接回須另審核心的真實證據驗證、原件保管、通知及保存政策，並提供持久化原子交易、RLS 和跨程序恢復證據。不可直接移除限制。

## 契約維護者

沿用 [資安 4 條](security-incident-http-contract.md)、[個資 3 條](privacy-http-contract.md)、[供應商 3 條](vendor-http-contract.md) 的路徑、欄位與前提，補 generator、OpenAPI、operation catalog、RBAC 與 fixtures。M14 三項事件依現有提案核准 schema、分類、消費者與正反例。

| event_type | aggregate_type | payload |
| --- | --- | --- |
| operations.security_incident_changed | security_incident | action |
| operations.privacy_request_changed | privacy_request | action、status |
| operations.vendor_governance_changed | vendor_engagement | action、status |

正式 catalog 未晉升前保留三條 500 回滾反例。晉升後用官方 registry 驗證同一交易的 aggregate、receipt、audit 與 outbox 及重播，再接回母卡 UI 和完整 DR。此提案沒有 DDL、migration 或正式啟用設定。
