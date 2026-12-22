# UX5-AML-DEV-8 受限申報資料結構驗證

接回 [UX5-AML W04、UC-17-C](../../../project/ux-v5-workpackets/UX5-AML.md)。Codex2 實作，Antigravity 獨立審查。基準及同步後的 origin/dev 為 `d9154e4e47fe3d465e3457a5e70848abe08d760b`。本輪為新增提案，舊版無這五表，無前輪退修。實測程式與 SQL 在 `728ee82ac36ed24e7e00b6885759352efb251336`。候選在此基礎只加入本文件，完整 SHA 由 PR head 及 UX5-AML-DEV-8 handoff 的 CANDIDATE_SHA 記錄。審查請比對基準到該 SHA 的全部四檔。獨立審查、同版 CI、合併均待流程回寫。

## 契約與驗收對照

依 [持久化文字提案](../../../database/proposals/ux-v5/aml/filing-lifecycle-contract.md) 實作 [filing-lifecycle.sql](../../../database/proposals/ux-v5/aml/filing-lifecycle.sql)。正式基線為 database/migrations/0001–0004。另需 database/proposals/M04/001_aml_cft.sql 的 case_evidence_link 唯一鍵。驗證也載入 002_ux4_payment_referrals.sql，使用允許 screening_id 為空的案件。全部 DDL 僅在拋棄式叢集執行，正式序號、權限及整合由 data steward 接手。

| 驗收項與依據 | 提案與實測結果 | 尚待接回 |
| --- | --- | --- |
| 0001_domains 的 case_file、actor、object_asset 及 M04/001 | 17 組 FK 皆含 tenant。filing_revision 綁案件、maker 與受限內容。補正須綁同案較早版本及回執。異租戶人員、非受限原件、跨案及半組補正遭拒 | 應用層沿用 filing.py 的 _draft 保留編修補正來源，驗實質變更 |
| 0002_isolation_indexes 的物件不可改寫與 case_file 版本 | filing_evidence 綁案件附件，核對 restricted_aml、key_ref、物件版本及全文摘要。由 1 依序寫入，最終位置 FK 延到交易結束。缺件、缺位、越界、重複、錯版、錯摘要、非本案附件遭拒 | 受控交易讀回 touch_version 結果，依 domain.py 的 FilingDocument.digest 核對原件與順序。KMS 及物件真實性未驗 |
| 0003_business_guards 未提供申報核決，沿用 filing.advance | filing_decision 綁建稿人及文件摘要，留資格與理由原件。拒同人、錯摘要、二次決定。filing_intent 只接 approve、核准摘要及原案件版本，拒退件提交、換鍵重送及跨版重用命令鍵 | 仍須驗歷次申請者、承辦、最新版本、有效資格與 FilingDecision.digest |
| service.py 的 command_aml_filing | filing_receipt 綁原提交、租戶、案件、版次、通路和摘要。拒錯版、異通路、異摘要、未知結果、重複回執及跨提交重用收件識別。回滾回執後原意圖仍在，同案補正可重新核准提交 | 此處以 savepoint 驗交易效果。正式雙交易、並發、查原、重啟與通路驗簽未驗 |
| 0004_database_roles、0001 的 current_tenant_id 與 reject_evidence_mutation | 五表 ENABLE 與 FORCE RLS 僅允許 longhao_m04 的租戶上下文。新表無授權語句。驗證先查一般與 AML 稽核、CRM、客服無讀寫授權，再只在臨時叢集加測試權限。M04 可讀本租戶，異租戶與一般稽核讀零列，跨租戶寫入拒絕，五表更新及刪除均拒絕 | 正式最小權限、可信連線上下文、案件 ABAC、保全與留存政策待驗 |

不讀取或回填 record_filing_reference，不改 business_clearance、legal_hold、核心 migration、正式角色或介面。正式 repository、CAS、冪等、audit/outbox 原子性、中央契約、BIZ-AML-01、真實通路及外部驗收仍由母卡接續。沒有 UI 改動，畫面驗收不適用。停用時保留原意圖、回執及證據，禁止重送。

## 重跑與結果

在專案根目錄使用 Python 3.12.3 與 requirements-dev.txt 的 pglast 8.9、psycopg 3.3.9。隔離入口另需 Linux 的 pgserver 0.1.4，只使用新建暫存目錄及 Unix socket，不接外部 DSN。缺少該環境時 PG/RLS 應記 NOT_RUN。

| 命令 | 結果 |
| --- | --- |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/aml_cft/test_ux5_filing_schema.py --tb=short` | 初跑預期 FK 數誤填 18，核對為 17 後改驗雙端，退出 0，11 passed，涵蓋 32 敘述及 10 組結構負例 |
| `python3 tests/modules/aml_cft/verify_filing_schema.py` | 退出 0，PostgreSQL 16.2 合成鏈、RLS、34 項預期 SQLSTATE、回執及整批 fixture 回滾 PASS |
| `python3 scripts/validate_sql.py` | 退出 0，7 檔 2600 敘述，僅基線語法 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/aml_cft --tb=short` | 退出 0，128 passed，1 項 Starlette TestClient 使用 httpx 的棄用警告 |
