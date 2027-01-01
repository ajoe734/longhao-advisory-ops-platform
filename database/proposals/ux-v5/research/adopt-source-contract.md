# BUS-20-04｜研究工作台採用來源的契約增量

> 2026-12-26 更新：UX5-RESEARCH 已把下列 operation 與投影納入 `api/build_contracts.py`，並重新產生 OpenAPI、操作目錄、權限矩陣與合成資料。以下保留提案原文。

接回 UX5-RESEARCH W01/W02、S06.1。API steward 請在 `api/build_contracts.py` 現有 M07 ResearchWorkbench 區段追加下列 operation 和選填投影，再產生 OpenAPI、operation catalog 與消費端。此分支只改本庫研究 router 和內部 admin 消費端。尚未晉升共用契約，嚴格拒絕額外欄位的消費端須一併更新。

## 讀取

沿用 `GET /api/v1/review-cases/{review_case_id}/research-workbench`。無報告且有權的指派分析師可得 `adoption`，缺件時可得 `adoption_blocker` 安全提示。無此投影的舊回應仍可上傳。私人決策收據和模型決策摘要均不能作為 Pantheon 報告正文。

- `digest` 為 M07 canonical_hash 對以下投影計算的 SHA-256，不含 digest 自身及附件 preview。既有工作台 ETag 未涵蓋所有 M05 變更，兩者皆須提交。
- UUID 欄位為 case_id、assignee_id、candidate_id、event_id、asset_id。case_version、candidate_version 為整數。artifact 是 M05 ExternalRef，含原件版本與 checksum_sha256。source 為 M06 ExternalRef。decision 沿用工作台投影或 null。
- available_at、created_at、committed_at 為 UTC 時點，最後一項可為 null。license 是 M05 授權引用。snapshots 依來源、驗證順序列 id 與 sha256。attachments 按原清單列 id、ref、version，讀取時另附已驗證的 UTF-8 preview。附件預覽僅供內部核對，未擴大下載清單。
- ResearchWorkbenchVersion 可含 adoption，提供 risks、audience、confirmed_at、digest，供異人回看原稿確認。正式版當下受眾仍取自 M07 正式範圍。

## 命令

`POST /api/v1/review-cases/{review_case_id}/research-versions/adopt-source`，operationId `adopt_research_source`，M07，analyst，CAS，201 ResearchWorkbench。Authorization、If-Match 與 Idempotency-Key 沿用 upload_research_version。JSON 不允許其他欄位，以下全部必填。

| 欄位 | 限制 |
| --- | --- |
| source_digest | 64 位小寫十六進位 |
| title、risks、audience | 各去前後空白後 1–200 字 |
| instrument | 沿用研究上傳 Instrument，市場及代碼各 1–40 字，類型限 equity、etf、fund、bond、other_approved。已有決策時核對其標的 |
| signal_text | 去前後空白後 1–12000 字 |
| source_confirmed、recommendation_confirmed、risks_confirmed、audience_confirmed | 四個 JSON boolean 均須為 true |

服務端重新核權、驗原件與附件、核對 digest。無正文、檔名、指派人或簽章欄位。成功沿用 create_report 和 create_report_version，引用原 asset、M05 版本、含核對證據的 provenance 及 research_intake_only。無發布事件。回應有 ETag、Idempotency-Replayed。未知結果以相同 actor、案件、原版、內容和鍵查回，尚無回執才按原條件執行。異內容同鍵或來源變更 409，過期 ETag 412，缺前置條件 428，輸入或確認錯誤 422，未授權 401/403 或隱匿 404。版本衝突重讀後重新確認，不將舊勾選移植到新版。

## Steward 與正式環境

- M05/M06 維持候選、證據與指派權威。合成環境的 shared asset 以既有摘要索引並重算位元組。正式接線須由租戶隔離的物件目錄提供不可變原件、附件、驗證快照及即時授權。時序依 M05 可用時間不晚於產生時間及不得來自未來，並查 stale、撤權與最新候選。現有候選無授權截止欄位，待 steward 供應期限與正式鮮度政策，未設定推測的天數。
- 建稿用已啟用真人 analyst 和本人指派，衝突時停用。簽章仍由 M07 與 People 驗當下有效資格和本人意思。沒有把角色、勾選、草稿受眾當成簽署授權。UC06-A 原稿不足的正式補件分派與不採用終態、UC07、BUS-20-03 及託管瀏覽器驗收由母卡接回。
- 沿用 `database/migrations/0001_domains.sql` 的 research.candidate、research.candidate_evidence、report.report_version 與原件引用，無 DDL。合成工作台採程序內鎖與回執，M07 兩個命令各自原子提交。正式持久化須由 data steward 處理跨程序 CAS、建報告至建版間中斷恢復、持久回執與稽核一致性。本次無 PG、外部供應商或正式整合證據。
