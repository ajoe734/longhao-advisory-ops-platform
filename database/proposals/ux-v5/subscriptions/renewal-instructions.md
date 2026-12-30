# M02 續訂意願與拒絕後購買的儲存提案

[SQL 提案](renewal-instructions.sql)供資料庫負責人審查，基線為編號遷移 0001–0010，可和 [申辦及開通同步提案](subscription-persistence.sql) 並存。對應 [M02 驗收案例 UAT-M02-015](../../../../docs/modules/M02-contracts_entitlements.md)、[契約服務](../../../../apps/api/src/modules/contracts_entitlements/service.py) 的 `record_renewal_instruction` 及 `8f8958fa` 增補的 `create_contract_amendment`。未接入執行中的儲存層，也未分配正式遷移編號。

## 保留意願及原件

| 記憶體狀態 | 持久化方式 |
|---|---|
| `renewal_instructions[tenant_id, evidence_id]` | `contract.renewal_instruction` 每份原件只可追加一次，同一租戶的契約每版至多一筆。保留客戶、操作者、決定、原件時點、登錄時點、服務 ID、摘要及命令完成後的契約版次。 |
| `ContractService.auto_renew` | 沿用 `contract.contract_service.auto_renew`。登記時整期一起更新。新服務預設關閉，禁止直接打開。 |
| `ContractService.renewal_instruction` | `contract.service_renewal_instruction` 依租戶、契約、服務 ID 取最高契約版次。無紀錄回傳 NULL。最新決定為 `authorized` 才可開啟自動續訂。 |
| `AmendmentRecord` 的拒絕後同意書 | `contract.renewal_amendment_consent` 保留新同意書 ID、摘要、受影響的拒絕服務、原拒絕證據、購買前契約版次和變更收據。新服務仍透過既有 `predecessor_service_id` 連回前期。 |

兩個歷史表均強制租戶 RLS，M02 只能讀取及追加。稽核角色可核對關聯與摘要，無法讀取原始回應。其他模組只收到契約事件允許的資料。所有原件以同租戶的 `core.object_asset` 外鍵保存關聯。原件歸屬、用途和內容由來源服務 `evidence.confirms(tenant_id, evidence_id, customer_id, digest)` 核實。物件位元組雜湊與 M02 正規化文件摘要各有用途，不能互換。

## 登記與原鍵重送

依 `f647b421`，同租戶、同契約、排序後完整服務 ID 集合相同時，`requested_at` 不得早於該期已受理的最大原件時點。原件時點相同時依契約版次排序。新一期另算，最早可接受時點為該組最後一項服務的建立時間。每次登記均須在期末前完成，同一意願不可換鍵重複登記。

1. 伺服器先建立租戶與操作者身分，每次重送也須重新驗證 `contract_operator`。依租戶、操作者、操作名稱及原鍵查 `core.idempotency_record`。請求摘要沿用 `canonical_hash({"contract_id": contract_id, **body})`，保留請求陣列原序。相同請求回傳歷史列的原始 200 回應及 `contract_version` ETag，不重做 CAS。摘要不同回 409。未知結果用原操作和原鍵查收據，缺少完整關聯時停止並對帳。
2. 新命令在一個交易內保留原鍵，先鎖契約，核對預期版本，再依服務 UUID 和權益 UUID 順序鎖列。所有新增後繼服務的流程也須先鎖同一契約。M02 重新核對未登記終止、完整鏈及整期一致、審查和專責限制。授權另查核定方案、原條件、開通能力及付款來源，缺少確認即拒絕授權。拒絕續訂仍可保留已付款的服務。
3. 依 M02 的 `renewal_instruction` 文件格式驗原件，涵蓋租戶、契約、客戶、命令前版次、契約包、意願、原件時點、幣別及按 UUID 排序的完整服務條件。儲存經驗證的 `document_sha256`。服務 ID 陣列由觸發器與同租戶、同契約全部末端服務逐一比對，限定相同期別、月繳或年繳、1 至 20 項且無重複。
4. 同一交易準備成功收據、遮罩稽核、`contract.renewal_instruction_recorded` outbox 和原始 Contract 回應。最後插入歷史列，觸發器依命令前版次 CAS 契約並更新整期旗標，沿用 `core.touch_version()`，儲存層不得再遞增版本。任一步失敗都回滾，禁止吞掉唯一鍵衝突後提交其餘資料。競爭失敗先重新查原收據，無收據且契約已改版時回 412。
5. 提交後才發事件，失敗沿用原事件 ID、序號和摘要。只送契約、客戶、服務 ID、意願、期末和登錄時間。M02 驗證正規化 payload 摘要，SQL 核對完整事件內容與收據。平台驗證稽核鏈和操作歸屬，M02 僅以外鍵綁定稽核事件。意願登記不產生新服務、開通、收款、退費或終止。

## 拒絕後另購下一期

依 `8f8958fa`，營運人員代辦續購時，若前期有明示拒絕，須以涵蓋本次所涉拒絕服務的最近一份拒絕原件為基準。M02 將購買前的 `contract_version` 與該原件 ID `after_nonrenewal` 一起納入 `purpose=contract_amendment`、`granted=true` 及本次購買條件的文件摘要。缺件或舊同意書皆拒絕。這個用途的文件不能拿來登記 `renewal_instruction`。

在同一變更交易內，M02 從實際延長的前期服務推導拒絕清單，完成同意書驗證、收據與稽核，於建立後繼服務及遞增契約版本前插入同意關聯。觸發器核對每一項的最近拒絕及變更前版次。儲存層須確保有拒絕時執行此步，SQL 無法從單獨一列服務判斷是否為本人申辦或代辦。新期權益維持鎖定、`auto_renew=false`，意願為 NULL，原期拒絕保留。

## 接回及驗證

- 上線前逐租戶核對既有自動續訂和可追溯原件。不得從舊旗標推造意願。先處理缺件與留存政策，歷史外鍵引用的收據及 outbox 不可按一般到期清除。正式遷移須由負責人編號、排程和驗證。失敗以整筆交易回滾，已有歷史時保留證據並向前修補。
- `core.outbox` 依租戶、發布者及發布鍵唯一。此次事件使用 `renewal-instruction:{contract_id}:{contract_version}`，以已成功寫入的契約版次區分通知。命令收據保留各操作者的原鍵。同一操作者重送相同操作及內容只回原收據，兩位承辦各自使用同名原鍵仍分開查詢。發布鍵若與其他事件衝突，整筆交易回滾。
- 本次以 pglast 解析 38 條 SQL 及 3 個 PL/pgSQL 函式，靜態核對 13 個外鍵目標。未連線資料庫。待 PostgreSQL 16 拋棄式測試涵蓋雙租戶隔離、欄位授權、歷史不可變、直接修改旗標、缺漏或重複服務、重送競爭、每一步故障回滾及重啟重播。另驗證拒絕後舊同意書失敗、新同意書只建立鎖定的新期，以及授權早於契約生效時不出帳。
