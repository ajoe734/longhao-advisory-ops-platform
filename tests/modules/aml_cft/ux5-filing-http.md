# UX5-AML-DEV-4　受限申報命令與查原 HTTP 驗證

接回 [UX5-AML 工作包](../../../project/ux-v5-workpackets/UX5-AML.md) 的 W04、[S17.3](../../../docs/ux-v5/text/S17_3.txt) 及 UC-17-C-N01、E01、E02。沿用 [DEV-3 服務驗證](ux5-filing-lifecycle.md) 的原稿、核決、意圖及回執。此次交付限 M04 controller 及隔離 HTTP，母卡與其候選維持原狀。

## 版本與範圍

- 在指定 `codex/ux5-aml-dev-4` 工作樹執行 `git fetch origin`。起點 `0a05fdb87438867772d53aba2230ebf1a330bd15`，無已發布同名分支、PR、候選或退修。以 `git merge --ff-only origin/dev` 同步到完整 base `df1652d397051ed001f7c3da324e701fa0c3fecc`，包含 #178 的 `b1ab17fa9f8fc00d6e83dcad00fe3ed95aa36c8f`。DEV-3 原候選為 `c1548be23a0fc2cd7c3f48a0d2f750e3e01475df`。
- [http.py](../../../apps/api/src/modules/aml_cft/http.py) 改 `M04Controller._dispatch`、命令重播標頭、503 相依服務計數與 M04 共用 `_if_match`。未改正式 `ROUTES`。另外三檔是[測試](test_ux5_filing_http.py)、[契約提案](../../../database/proposals/ux-v5/aml/filing-http-contract.md)與本紀錄。未改共享 App、產生器、產生檔、RBAC 或 migration。
- 程式、測試及提案實跑版 `90abedaeef8b82824ff5c683ceb1f2766d885bff`。其後只補本紀錄。最終完整 HEAD 記於本卡 `candidate_sha` 與 PR 本文，應與遠端分支及 PR head 相同。可執行 `git diff --exit-code 90abedaeef8b82824ff5c683ceb1f2766d885bff HEAD -- apps/api/src/modules/aml_cft/http.py tests/modules/aml_cft/test_ux5_filing_http.py database/proposals/ux-v5/aml/filing-http-contract.md` 比對。

## 測試接線與資料來源

`filing` fixture 僅在建立測試 router 期間替換路由表，隨即復原。TestClient 在程序內經 `create_fastapi_router`、[plugin._context_resolver](../../../apps/api/src/modules/aml_cft/plugin.py)、`M04Controller.handle` 呼叫 [AmlCftService](../../../apps/api/src/modules/aml_cft/service.py) 的 `command_aml_filing` 及 `get_aml_filing`。身分來自 `SyntheticAuthenticator` 實例內的合成 Principal。每次重新解析，未替換授權、CAS、冪等、交易、序列化或命令處理。獨立 FastAPI 沒有共享 App 的認證例外轉譯、追蹤及快取 middleware。

[DEV-3 fixture](test_ux5_filing_lifecycle.py) 透過篩檢與命中回呼建案，使用 `InMemoryRepository` 和合成證據。`SyntheticChannel.submit` 先確認意圖已寫入，再模擬受理或回應遺失。`lookup` 記下原租戶、原提交識別。未使用真實個資、案件、通路或憑證。

`send` 逐請求比對追蹤 ID、ETag、重播標頭、HTTP 本文、provider 提交及查原次數、稽核 actor／tenant／action 與 outbox 版本。無業務異動時移除預期的單筆調閱或拒絕稽核後，比對前後完整快照。每個流程另用 `Scenario.check` 比對案件版本、狀態、冪等、回執、受理、clearance 與事件總數。下表從命中建案後 v1 起算，每次業務寫入各新增一筆成功稽核、冪等紀錄及 `aml.case_changed` v1 事件。調閱與拒絕分列。

## 重現與驗證

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、httpx 0.28.1、Node 22.23.5。均在工作樹根目錄執行。

```bash
# T
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_filing_http.py
# F
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_filing_http.py -k 'lost_response or preconditions or invalid_headers'
# H
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/aml_cft/test_contract_worker_http.py
# R
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short qa/test_ux_v4_aml.py tests/modules/aml_cft
# N
node --test --test-concurrency=2 --test-reporter=tap apps/admin/tests/aml-status-export.test.mjs tests/modules/aml_cft/ux5-*.test.mjs
# V
python3 scripts/validate_contracts.py && python3 scripts/validate_docs.py && python3 scripts/validate_sql.py && python3 scripts/check_public_repository.py
```

| 驗收或觸發 | 原始碼與案例 | 重現與實際結果 | 邊界 |
| --- | --- | --- | --- |
| 命令與受限查詢未轉接 | `_dispatch`、`test_filing_dispatch` | base 程式加重現案 `9b3ba72ed94fc5c50208fdcdda58c96947e28af9`，T 兩例均 422 operation_not_found，exit 1。提案後 `645acf3ce3e6ca9333b13c3a3aa0adf13eeaa35b` 同兩例皆 200，exit 0。GET 空歷史 v1，POST 建稿 v2 | 隔離 router |
| 核決退回、重核、補正 | `filing.advance`、`test_return_reapprove_correct_and_read_original` | `913d6f0e280bb05659c346274fbabf329353895f` T 3 過，exit 0。三版為 returned、correction_required、accepted。10 寫入、1 拒絕、1 調閱、2 提交、0 查原、2 回執。未重新核准拒 409。v11 重播原報仍得 v7 原回執 | 僅合成核准及通路 |
| 非標準 ETag 被當成原版本 | `_if_match`、`test_reject_invalid_headers_and_client_authority`、`test_lost_response_only_replays_original_lookup` | `dc080d6fee083a3a7634a9851383decb99db1479` F 1 過 2 敗，exit 1。`"01"` 建稿與 `"03"` 恢復均誤回 200。依 OpenAPI IfMatch 排除前置零後，`21843be5e0bc9588b84badf7d349ec6568e62e7a` F 3 過、H 22 過，均 exit 0。兩例均回 422，無寫入或查原 | M04 既有操作也共用此格式檢查，實際 CAS 仍在服務 |
| 缺版本、過期、同鍵異文及分工 | `_cas`、`_run_command`、`test_command_preconditions_and_exact_replay` | 428、412 帶現版、409、無權及同人自核 403。2 寫入、7 拒絕、0 提交。原鍵同文只重播一次原結果。偽造欄位、非法命令鍵或標頭的 422 在交易前拒絕，無業務或稽核新增 | T 於實跑版 |
| 受理後失聯 | `filing.contact_provider`、`test_lost_response_only_replays_original_lookup` | 202 pending。GET 不查通路。原鍵異文或換版本、另鍵重送均 409。原鍵查無仍 202，查得原回執才 200，再播直接回讀。4 寫入、3 拒絕、1 調閱、1 提交、2 次查同一原單、1 回執 | T 於實跑版，未驗程序重啟 |
| 身分與撤權 | `_authorize_staff`、`_stored_case`、`test_server_identity_rechecked_before_read_replay_or_lookup` | 已收件及待查各跑一次。另一承辦沿用原鍵不取得原結果。撤權、業務及內稽的 GET／POST 403，跨租戶 404，無版號及申報內容。復權後各累計 4 寫入、9 拒絕、1 調閱、1 提交、1 回執，只有待查者查原 1 次 | T 於實跑版。真 IdP 與資格政策待接 |
| 一般調閱、未發布路由 | `test_default_router_and_time_boxed_audit_grant_do_not_expose_filing` | 預設 M04 router 兩方法皆 404，內稽限時授權可讀一般案件 200，無申報明細，申報 GET 仍 403。4 寫入、1 調閱、1 拒絕、1 提交、0 查原、1 回執 | T 於實跑版。未掛載至共享 App |
| 入口及相依服務 | `test_authenticator_rejects_untrusted_tenant_and_disabled_identity`、`test_unconfigured_filing_channel_reports_its_own_dependency` | 無身分及未知身分 401、停用 403、偽造租戶標頭 400，均在 resolver 拋 PlatformError，0 寫入。另以原本無申報通路服務呼叫 controller 回 503，只有 filing_provider 計數加一，2 寫入、1 拒絕、0 提交 | 前四項檢查例外狀態，未宣稱共享 App 回應格式 |
| 公開契約 | `schemas`、`send` 及提案 YAML | Draft 2020-12 驗實際命令及兩種回應，錯誤沿用已發布 Problem。既有 OpenAPI 無提案路徑。無新增事件或共享契約 | 正式發布與共用 middleware 追蹤 ID 一致性待 steward 整合 |
| 同候選獨審、CI 與合併 | UX5-AML-DEV-4 handoff、PR Checks 及 GitHub bus | 送審時核對本機、遠端分支、PR head、作者與獨立 reviewer 容量。結論以相同 candidate_sha 的 reviewed_sha、完整 CI 及另列的 merge_sha 為準 | 本文件不預填獨審、CI 或合併結果 |

## 回歸結果與未驗項

- `90abedaeef8b82824ff5c683ceb1f2766d885bff` 的 T 11 過，R 99 過（含 T），N 193 過。各 exit 0，0 敗、0 略過。T 與 R 各一則 Starlette TestClient 使用 httpx 的棄用警告。N 為記憶體建置、jsdom 與合成 HTTP 的既有案件操作、證據選擇及中性匯出回歸。
- 同版 V 的契約檢查通過。當時本紀錄尚未建立，文件連結檢查 exit 1，後兩項未執行。補齊後於 `e74d6f08837bcaab014b2851bf0bcd42698fa120` 重跑 V，四項均 exit 0。240 operations、407 schemas、64 event contracts，文件追溯 224 例、182 列，SQL 語法 7 檔 2600 陳述式，公開倉庫定向檢查 1561 檔。提案的三個 schema 另以 `Draft202012Validator.check_schema` 檢查通過，未納入已發布數量。
- 既有 `aml.case_file` 採 `(tenant_id, id)` UUID 主鍵及 integer version，見 [0001](../../../database/migrations/0001_domains.sql)、[0002](../../../database/migrations/0002_isolation_indexes.sql) 的租戶隔離與版本 trigger。[申報持久化提案](../../../database/proposals/ux-v5/aml/filing-lifecycle-contract.md) 尚待 steward。此處沒有 PG 申報表、正式 repository、程序重啟或 RLS 驗收。一般資料庫 CI 也不能替代該驗收。
- 待正式接線的項目包括契約與路由發布、授權資格、可信證據、BIZ-AML-01、通路驗簽及人工證明。現有 `AmlWorkbench`、`EvidenceSelection` 僅處理原案件，S17.3 待核決、退回、待回執、補正、留存及結案畫面待接。VM 未啟動伺服器、瀏覽器或 Compose。本卡無實機畫面、外部申報或母卡驗收，不結束 UX5-AML 或 #4。
