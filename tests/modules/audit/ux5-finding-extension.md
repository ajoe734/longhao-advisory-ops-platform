# UX5-AUDIT-DEV-18 缺失改善展延

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) W03 的 UX5-UC-20-C-E02。只涵蓋申請、獨立核定與保存。HTTP 路由、畫面、公司展延政策、UC-20-C 其餘步驟、UX5-FOUNDATION 與母卡的外部驗收均保留。欄位、拒絕碼與接回點見[契約提案](../../../database/proposals/ux-v5/audit/finding-extension-contract.md)。首次交審，無前輪退修。

## 基準與重現

- 起點為 `origin/dev` 的 `838c2afc`，已含 DEV-17 的 `2d306238`。
- `c0dc09f7` 只加入失敗案例，執行 A 為 **42 敗、1 略**。兩個命令皆為 `COMMAND_NOT_REGISTERED`。
- 同一版直接呼叫 `Transaction.advance` 並帶入 `extension_request`，已有複查的缺失會多存一筆 `kind=review`。因此必須修改 `PostgresRepository`。
- `ede8d4f3` 為實作版，其後只補文件。
- 接手時以合併提交 `c37568ad` 納入 `94f16cb3` 的三筆原提交與 `origin/dev` 的 `6abba310`，無衝突，未改寫歷史。實作與測試內容和 `ede8d4f3` 相同。Claude2 與 Claude 均為本候選的提交者，不得擔任審查者。

## 驗收對照

案例均在 [test_ux5_finding_extension.py](test_ux5_finding_extension.py)，本機結果為 `ede8d4f3`。PG 欄指 `test_postgres_extension_history_and_transactions`，本機略過，須由同候選 CI 實跑。

| 驗收項 | 案例 | 本機 | PG |
| --- | --- | --- | --- |
| 責任人於待改善或已退回時申請，各欄必填 | `test_owner_requests_and_reviewer_approves…[open, returned]`、`test_request_needs_every_field`、`test_request_cannot_omit_a_field` | 過 | 待 CI |
| 只有指定複查者可決定，責任人、主查、其他租戶遭拒 | `test_only_the_owner_requests…`、`test_reviewer_who_also_owns_the_finding_cannot_decide` | 過 | 待 CI |
| 原 `due_on` 不變，另存新期限、核定人、時間與歷程 | `test_owner_requests_and_reviewer_approves…` | 過 | 待 CI |
| 逾期後才核定仍保留逾期事實 | `test_late_approval_keeps_the_overdue_fact`、`test_extension_before_the_deadline…` | 過 | 待 CI |
| 待核定與駁回不改有效期限，不影響改善與複查 | `test_pending_and_rejected_requests…` | 過 | 不適用 |
| 期限未延後或已有待核定申請時拒絕 | `test_new_deadline_must_be_later…`、`test_other_finding_is_independent` | 過 | 不適用 |
| 同鍵重送、異內容、預期版本 | `test_replay_and_expected_version` | 過 | 待 CI，含兩個並行核定只成立一個 |
| 已出具報告或已結案時拒絕，摘要不變 | `test_closed_finding_and_issued_report_are_final` | 過 | 待 CI |
| 儲存重建後讀回，交易失敗無部分寫入 | `test_postgres_projection_never_relabels_an_extension` 只驗 SQL 分派 | 過 | 待 CI，以新程序讀回，並於提交時注入故障後逐列比對六表 |
| 現行 HTTP 回應符合 OpenAPI | `test_published_http_shapes_do_not_expose_unapproved_fields` | 過 | 待 CI |
| 稽核模組與 `qa/test_ux_v4_audit.py` 回歸 | B | 過 | 待 CI |

## 命令與結果

```bash
export PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q -p no:cacheprovider -rs tests/modules/audit/test_ux5_finding_extension.py
# B
python3 -m pytest -q -p no:cacheprovider -rs qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py qa/test_ux_v4_uat.py tests/modules/audit
# C
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/check_public_repository.py
git diff --check origin/dev...HEAD
```

- 修改前的稽核模組與 `qa/test_ux_v4_audit.py`：235 過、3 略，exit 0。
- A：42 過、1 略，exit 0。
- B 於 `ede8d4f3`：**300 過、0 敗、4 略**，exit 0。四項略過都是需要授權 hosted runner 的一般 PostgreSQL 案，包含本卡新增的一項。
- C：加入本頁與契約後執行，四項皆 exit 0。
- 於 `c37568ad` 重跑：A 為 42 過、1 略。B 分兩段執行，`qa` 三檔 29 過，`tests/modules/audit` 271 過、4 略，合計 **300 過、0 敗、4 略**。C 四項通過。各段皆 exit 0，略過項目與前次相同。

## CI 核對方式

CI 的 contracts-and-documentation 會執行 `python -m pytest -q -p no:cacheprovider tests/modules/audit/`。請在同一段輸出核對兩行：`AUDIT_PG_RECEIPT` 的 `candidate_sha` 等於候選且 `result` 為 `passed`，以及 `AUDIT_EXTENSION_PG completed`。後者只在本卡 PG 案的全部斷言通過後印出，缺少這行就不能算已實跑。候選完整 SHA、run 與 attempt 由 handoff 及 PR 記錄。

測試使用合成身分、來源、封存與稽核鏈。逾期案例只替換展延規則的時鐘，不改已存資料。
