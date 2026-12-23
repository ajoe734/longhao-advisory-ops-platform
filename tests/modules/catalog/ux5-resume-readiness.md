# UX5-CATALOG-DEV-11｜型錄暫停後恢復條件的唯讀查核

母卡 [UX5-CATALOG](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 的交付、相依與外部驗收不變。本卡提供 UC-02-C 步驟 4 的服務層查核：暫停中的模型還缺哪些恢復條件。它不恢復上架、不補發訊號，也不重啟服務。輸出欄位、原因代碼與恢復命令需求見[契約說明](../../../database/proposals/ux-v5/catalog/resume-readiness-contract.md)。

## 版本與範圍

- 基準為 `origin/dev@ea499d74`，已含 DEV-10 的 `6abba310`。
- 首版候選 `5b5451f8` 經獨審退修一項（F1）。修正版受測的產品碼與測試為 `27a30c2f`，後續提交只改文件。候選完整 SHA 以 PR head 與 handoff 為準。Claude 為 owner，Claude2 獨審。
- 開工時核對過 `service.py`、`http.py`、`postgres_repository.py` 與 DEV-8 至 DEV-10 的交付，沒有等價查核。
- 新增 [resume_readiness.py](../../../apps/api/src/modules/catalog/resume_readiness.py)，並在 [service.py](../../../apps/api/src/modules/catalog/service.py) 加入 `check_resume_readiness`。服務影響預覽的授權、版本比對、最新來源與關聯查詢抽成內部函式，兩個查詢共用，預覽行為不變。

## 重現

提交 `7fa42715` 只有測試，產品碼與基準相同。模型核准上架後暫停，既有詳情只顯示 `paused` 與空的可用動作。查詢恢復條件時失敗：`'PortfolioCatalogService' object has no attribute 'check_resume_readiness'`。這是功能缺漏的重現，不是既有行為錯誤。`dfb08e3d` 的同名案例通過。

## 退修 F1：較新的隔離修訂被之後送達的舊版本蓋掉

首版只判讀最後一筆收件。更早收到、版本更新且仍遭隔離的修訂會從結果中消失，應處理的版本因此指錯。修正後由 `check_resume_readiness` 以 `_source_order` 找出高於最新可用來源的最新隔離修訂，交給 `project_resume_readiness` 優先判讀。

提交 `d7e4fb22` 只加測試，產品碼與退修候選相同，新增 5 案均失敗，原有 39 案通過。提交 `f7c7e7bb` 修正後 44 案全部通過。下表的 v7 績效未經驗證而遭隔離，核准版為 v5。

| 情境 | 案例 | 退修候選 | 修正版 |
| --- | --- | --- | --- |
| A：v7 隔離、v4 遲到，之後才暫停 | `test_late_receipt_does_not_hide_*` | 核准版仍為已滿足，`action_source` 為 null | 核准版與來源恢復均未滿足，指向 v7 |
| B：暫停後 v7 隔離、v4 遲到 | `test_late_receipt_after_the_pause_*` | 指向 v4 | 指向 v7。再收到隔離的 v6 仍指 v7，收到隔離的 v9 後改指 v9 |
| C：暫停後 v7 隔離、v6 遲到但可用 | `test_usable_but_older_receipt_*` | 來源恢復與風險等級均為已滿足，指向 v6 | 指向 v7。v6 完成產品與研究複核後也不變 |
| 解除：C 之後收到可用的 v8 | `test_newer_usable_revision_*` | 在 C 的步驟即失敗 | 來源恢復，指向 v8，舊核准仍不沿用 |
| C 的 PostgreSQL 版，另建服務讀取 | `test_postgresql_store_keeps_*` | 指向 v6 | 指向 v7，六張表筆數不變 |

原有判讀不變：只有舊版本遲到時仍指該版本，已有較新可用修訂時仍指可用修訂，暫停前已知的舊隔離不重提。

## 逐項驗收

案例均在[測試檔](test_ux5_resume_readiness.py)，走正式的收件與審查命令。

| 驗收項 | 案例 | 結果 |
| --- | --- | --- |
| 逐項條件分為已滿足、未滿足、未知，附來源版本與審查依據 | `test_paused_listing_reports_*`、`test_recovered_source_with_reviews_*` | 十項條件各附來源紀錄、版本與摘要，有審查者附原審查紀錄。 |
| 風險已變或暫停後尚無研究複核時保留限制，列出待處理角色 | `test_recovered_source_does_not_clear_*`、`test_same_risk_still_needs_*`、`test_revision_received_and_reviewed_before_*` | 來源顯示已恢復，風險仍未滿足。待處理角色先是研究主管，研究複核後轉為法遵。暫停前的複核不算。 |
| 最後收到的來源遭隔離或已有較新修訂時，不沿用舊核准，並指出版本 | `test_quarantined_receipt_*`、`test_quarantine_that_preceded_*`、`test_late_older_receipt_*`、`test_reviews_of_a_returned_*`，以及 F1 表列 5 案 | 舊核准為未滿足，`action_source` 指向應處理的修訂。較新的隔離修訂不會被之後送達的舊版本取代，收到更新的可用修訂後才解除。 |
| 關聯缺漏、過期或不完整時回未知 | `test_unproven_service_links_*`（6 案）、`test_missing_port_*` | 一律未知，不顯示部分件數或供應端錯誤。經證實的零件與未知分開。 |
| 期限與展示權利標為待核定 | `test_policy_without_approval_*` | 來源日期相隔十年，結果仍是 `pending_approval`，只列日期。 |
| 查詢不改變任何狀態，模型互不影響 | `test_reading_changes_nothing_*`、`test_postgresql_store_*`（2 案） | 記憶體版整份資料相同，PostgreSQL 六張表筆數相同。模型 B 換版與隔離後，模型 A 的結果不變。 |
| 跨租戶、無權角色與過期版本均遭拒 | `test_unauthorized_callers_*`（5 案）、`test_provider_denial_*`、`test_other_tenant_*`、`test_outdated_or_wrong_*`（6 案）、`test_only_the_pause_*`、`test_change_during_*`（3 案） | 全部拒絕。無權者只留下一筆拒絕稽核，關聯來源未被呼叫。查詢期間有新收件或審查時要求重查。 |
| 既有型錄專測與 QA 同候選通過 | 見「重跑與結果」 | 168 案通過，0 失敗，0 略過。 |

## 與 UC-02-C 的差異

| 原流程 | 本卡已供應 | 仍缺 |
| --- | --- | --- |
| 步驟 4：來源恢復後確認資料新鮮度、風險及展示權利，不得僅因連線恢復就恢復全部服務 | 來源恢復、風險等級、三個角色的複核與服務關聯分開判讀。收到新來源不會解除其他項目 | 新鮮度期限與展示權利的核定依據、解除限制的紀錄、來源未變時的複核方式、恢復命令、HTTP 路由與 S02.2 畫面 |
| E01：來源恢復但風險仍未釐清 | 來源與風險分列，等級改變或尚無研究複核時指出待處理角色 | 只能比對風險等級，等級不變但風險內容改變時須由研究判斷。必要審查通過後按範圍恢復、受影響會員重評（W03） |
| E02：契約已終止或會員已退訂 | 列出受影響服務與待簽申辦的引用，關聯不可信時回未知 | 關聯資料沒有終止或退訂狀態，也沒有「不可恢復」標示與排除名單。須由契約模組提供 |

## 破壞測試

在 `27a30c2f` 的 `git archive` 副本中逐一破壞後重跑本檔（不含 2 個 PostgreSQL 案例，未破壞時 42 案通過），每次都還原：

| 破壞 | 失敗案例數 |
| --- | ---: |
| 暫停前的收件也算恢復 | 3 |
| 暫停前的複核也算數 | 2 |
| 忽略全部隔離收件 | 8 |
| 只看最後收件，不找較新的隔離修訂（F1） | 4 |
| 多筆較新的隔離修訂取最早收到者 | 1 |
| 比可用來源舊的隔離也當成較新 | 4 |
| 暫停後遲到的隔離收件不列為未恢復 | 1 |
| 重提暫停前已知的舊隔離 | 1 |
| 不看較新修訂 | 5 |
| 忽略風險等級差異 | 1 |
| 採用隔離來源的風險等級 | 5 |
| 退回或暫停的修訂仍計複核 | 2 |
| 關聯未知也算滿足 | 8 |
| 新鮮度自行判為滿足 | 3 |
| 最新可用版直接取最後收件 | 3 |
| 不核對版本 | 4 |
| 省略查詢後重讀 | 3 |
| 省略 scope 檢查 | 2 |
| 接受不決定上架狀態的暫停 | 3 |

收件時的隔離規則保證可用修訂依版本遞增，所以「在可用修訂中取最後收件」與現行做法結果相同，不列為破壞。

## 重跑與結果

環境為 Python 3.12.3。PostgreSQL 案例使用 pgserver 的暫存叢集（16.2），未讀取外部 DSN。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/catalog/test_ux5_resume_readiness.py
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/catalog qa/test_ux_v4_catalog.py
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/check_public_repository.py
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 開工前指定回歸（`ea499d74`） | 124 | 0 | 0 |
| 本版指定回歸（`27a30c2f`） | 168 | 0 | 0 |
| 其中本卡新增 | 44 | 0 | 0 |

四支檢查程式均退出 0。本檔沿用 DEV-9 的建庫 fixture，因此會另印一行 `UX5-CATALOG-DEV-9: 2 cases`。

## 接回母卡

合併後在 UX5-CATALOG 的 W04 差異表記錄：步驟 4 已有服務層查核，接回位置為 `PortfolioCatalogService.check_resume_readiness`。引用本文、契約說明與 merge SHA。恢復命令與 W03 由母卡安排。

## 未驗項目

- 同版託管 CI、獨審與 merge 由原流程收錄。
- 服務關聯是測試替身，正式的跨模組來源尚未提供。正式身分也尚未發放所需 scope。
- 沒有 HTTP 路由與畫面，因此未做瀏覽器驗收。母卡的 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍須另行完成。
