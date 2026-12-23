# UX5-COMPLIANCE-DEV-14｜實際使用比對、逐通路止用與異人複驗

接回 **UX5-COMPLIANCE** 的 UC-18-B 第 1 至 3 步（S18.2、W02、W03，例外 E01、E02）。本次只有領域服務，HTTP、畫面、持久化、FOUNDATION 相依、政策核定及 S18 全部驗收仍屬原卡，原卡及其候選未改。接線方式見[契約提案](../../../database/proposals/ux-v5/compliance/usage-review-contract.md)。

## 版本與重現

- 分支 `claude2/ux5-compliance-dev-14`，由 `origin/dev` 的 `aadb679f` 建立。核對 DEV 至 DEV-13，已有撤回影響清單、收據查原及 PostgreSQL 保存，沒有實際內容比對、偏離案件或止用回執。首次派工，無前輪退修。
- 重現提交 `de33e8c7ea0269f8ee6d69e3347ac213bdfbfb63` 有規則模組與案例，`service.py` 仍為舊版：1 敗。申報的核准摘要正確、附件為改寫稿，舊 `_use` 仍寫入 `uses` 並計入成效。
- 程式與測試版本 `6fa20464cc30390a7147e2cb49ceea932e5fc94b`。把此版的 `service.py` 換回 `aadb679f` 版，跑下表前兩列的 7 案：7 敗。改寫稿 1 案與申報核准範圍的 3 案被記為合格使用。申報實際範圍的 3 案回 422，使用事實未留下。換回新版 7 案全過。
- 含本文的候選 SHA 以 handoff 與 PR head 為準。

## 逐項驗證

案例在 [test_ux5_usage_review.py](test_ux5_usage_review.py)，經 `ComplianceService.execute`、正式 CommandBus 與記憶體 store。替身只有受信來源。

| 驗收 | 實作 | 案例與結果 |
| --- | --- | --- |
| 以受信來源的實際內容比對，自填雜湊無效 | `usage_review.compare`、`ComplianceService._use` | `test_rewritten_content_…`、`test_only_the_sources_own_content_makes_a_match`、`test_source_failure_…`：改寫稿開案。本文夾帶內容雜湊回 422。來源故障或回傳不符時 503 且零寫入，原鍵可再試 |
| 不符時保留事實並開案，不計合格與成效 | `open_case`、`_usage_result` | `test_scope_deviation_…` 6 案（通路、受眾、用途，各分申報核准值與實際值）、`test_declared_scope_…`：事實留在案件，`uses` 與成效為空，只有稽核、無事件 |
| 只有活動回執時標示未核對 | `compare`、`view` | `test_receipt_without_current_content_…` 5 案：無資料、只有回執、核准前的兩種截圖、別處位置，皆為 `content_unverified`，不開案 |
| 阻擋新使用，逐通路分列 | `blocked`、`target_status` | `test_each_channel_…`：三通路分列待止用、已止用、未知。新核准版仍受阻，其他素材不受影響，結案後恢復 |
| 缺回執或未知不能結案，重查沿用原請求 | `request_takedown`、`lookup_request`、`record_lookup` | `test_unknown_result_…`：重提 409，多次查詢都用同一 `request_id`，10 種不符回執皆拒絕且狀態不變 |
| 異人複驗 | `require_independent_reviewer` | `test_reviewer_must_be_independent_…`：製作者、登錄人、止用提出人、回執所載執行人皆 403 並留拒絕稽核 |
| 撤回或新版後歷史不變 | 案件快照 | `test_withdrawal_and_new_approval_…`：使用、原核准、案件及成效前後相同 |
| 同鍵、版本、跨租戶 | 原 CommandBus 與 store | `test_replay_versions_and_tenants_…`：四個命令各驗同鍵重播、異文 409、舊版 412、他租戶 404，重播不再讀取來源 |
| 公開契約不變 | `material_view` 移除內部欄位 | `test_mounted_http_…`：開案後 GET 仍符合 `ComplianceMaterial`，HTTP 新使用回 409 |
| PostgreSQL 明確拒絕 | `_require_usage_review_storage` | `test_postgres_mode_refuses_…` 本機通過，其中 `_use` 一段以替身提供政策看板。`test_postgres_refusal_leaves_no_rows_…` 用正式 migration 與交易核對零寫入，只在 hosted CI 執行 |

## 實跑結果

由 worktree 根目錄以 Python 3.12.3 執行。

| 指令 | 結果 |
| --- | --- |
| `PYTHONPATH=.:apps/api/src python -m pytest -q -rs -p no:cacheprovider tests/modules/compliance/test_ux5_usage_review.py` | 22 過、0 敗、1 略過 |
| `PYTHONPATH=.:apps/api/src python -m pytest -q -rs -p no:cacheprovider tests/modules/compliance qa/test_ux_v4_compliance.py` | `6fa20464`：80 過、0 敗、7 略過 |
| 修改前同一指令（`aadb679f`，無本卡案例） | 58 過、0 敗、6 略過 |

略過的皆為需要 hosted 多連線 PostgreSQL 的案例，**本機未驗**，由同版 CI 補足。

## 限制

- 已掛載的 HTTP 服務尚未注入受信來源，所以經 HTTP 登錄的使用目前一律是「內容未核對」，不會自動發現偏離。
- 公開的 `metrics_by_source` 仍含內容未核對的使用，沿用既有契約。只計相符的數字在內部查詢的 `matched_metrics_by_source`。
- 止用要求只登記，不通知任何通路。來源、回執與人員皆為合成。
- 申報類型、保存期限與有效期維持 `TBD`。結案不代表申報完成。
