# UX5-CATALOG-DEV-13｜恢復訂閱的 HTTP 入口

- 母卡：[UX5-CATALOG](../../../project/ux-v5-workpackets/UX5-CATALOG.md)。原交付與外部驗收全部保留，本卡未改母卡或其候選。
- 接回位置：[http.py](../../../apps/api/src/modules/catalog/http.py) 的 `check_resume_readiness` 與 `resume_portfolio_catalog` 兩條路由，供 S02.2 畫面使用。
- 契約：[resume-http-contract.md](../../../database/proposals/ux-v5/catalog/resume-http-contract.md)
- 測試：[test_ux5_resume_http.py](test_ux5_resume_http.py)
- Owner / Reviewer：`Claude` / `Claude2`。分支 `claude/ux5-catalog-dev-13`。

## 一、開工查證

基準為 `origin/dev@7331a9172a4889f2afbeb2a98c6e69bc5f372ba5`，已含 `441ac1e8`。該版 `http.py` 沒有任何 `resume` 字樣，`ROUTES` 只有七條既有路由，服務層則已有 `resume` 與 `check_resume_readiness`。

交審前 `origin/dev` 前進到 `66d522ca89edc8b5c0649b8a9c4c34b106a91537`，只動 audit 模組。型錄程式與測試和基準相同，缺口仍在，因此沒有同步。

## 二、版本與結果

| 提交 | 內容 | 新增測試檔的結果 |
| --- | --- | --- |
| `5696fbad` | 只加測試 | 93 敗、1 過，exit 1 |
| `bda26aed` | 接上兩條路由 | 94 過（`e719f24e` 之前的斷言） |
| `e719f24e` | 壞 JSON 必須以 `body` 錯誤拒絕 | 2 敗、92 過，exit 1 |
| `82af173d` | 拒絕空內容與 `NaN`，護欄擴為四種內容 | 97 過，exit 0 |

以 `82af173d` 的測試檔搭配基準 `7331a917` 的產品碼，得到 93 敗、4 過，exit 1。失敗都來自路由不存在（404 或 `ROUTES` 查無）。通過的 4 案是既有 `reviews` 入口的行為護欄，本來就應該在兩版都通過。

`e719f24e` 揭露的兩個落差：空 body 在 controller 被換成空物件，`NaN` 則通過了 JSON 解析。兩者原本也回 422 且無寫入，但原因被報成欄位錯誤。修正只影響新入口。

基準的 404 不能證明各項拒絕檢查有效，因此另在 `82af173d` 的暫存副本逐一拆除檢查。九種全部被測試發現：

| 拆除的檢查 | 失敗案數 |
| --- | ---: |
| 重複 JSON 欄位 | 6 |
| `NaN` | 1 |
| 壞 JSON 改當空物件 | 14 |
| 空 body 改當空物件 | 1 |
| 重複或不合格的 `Idempotency-Key` | 6 |
| `no-store` | 91 |
| `Idempotency-Replayed` | 2 |
| 重複 query 參數 | 1 |
| 來源綁定格式 | 6 |

## 三、驗收對照

下列案例都在 `82af173d` 通過。每個拒絕案例都比對整份 repository 快照，403 只多一筆拒絕稽核。

| 驗收項 | 案例 | 限制 |
| --- | --- | --- |
| 1 開工核實缺口 | 第一節、`test_both_routes_are_registered` | 無 |
| 2 基準失敗、修正通過 | 第二節 | 無 |
| 3 條件不齊或來源、版本已變即拒絕 | `test_unmet_condition_is_named_and_changes_nothing`、`test_unavailable_or_changed_service_links_change_nothing`、`test_wrong_source_binding_changes_nothing`、`test_source_received_after_the_check_blocks_resume`、`test_version_changed_after_the_check_blocks_resume` | 記憶體 repository |
| 4 只恢復指定模型與範圍 | `test_resume_restores_only_the_selected_model_and_scope`、`test_scope_outside_the_verified_services_changes_nothing` | 已終止與退訂的服務列為不可恢復。型錄命令不寫契約模組，跨模組權益未在此驗證 |
| 5 表頭與重複欄位 | `test_if_match_is_required_once_strong_and_current`、`test_idempotency_key_is_required_once_and_well_formed`、`test_malformed_or_duplicate_json_is_refused`、`test_missing_or_unsupported_fields_are_refused` | 無 |
| 6 重送 | `test_same_key_and_content_returns_the_first_receipt_and_writes_once`、`test_same_key_with_other_content_is_refused` | 記憶體 repository |
| 7 無權與跨租戶 | `test_resume_denial_is_the_same_whether_or_not_the_model_exists`、`test_readiness_denial_is_the_same_whether_or_not_the_model_exists`、`test_other_tenant_sees_the_same_answer_as_for_an_unknown_model`、`test_provider_denial_is_not_disclosed`、`test_composed_application_does_not_grant_the_scope_yet` | 身分為合成資料 |
| 8 既有回歸與契約檢查 | 第四節 | 同版 hosted CI 由交審後的流程記錄 |

測試使用正式的 router、controller、service 與記憶體 repository。身分、型錄快照、服務關聯與時鐘是合成資料。

## 四、執行紀錄

在工作樹根目錄以 Python 3.12 執行，受測版本 `82af173d5f03f6ca44f897cbf316561a36b3eb6d`。之後只新增本文件與契約提案。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/catalog/test_ux5_resume_http.py
# 97 passed，exit 0
PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider -ra tests/modules/catalog
# 333 passed，0 failed，0 skipped，exit 0（既有 236 案，含 PostgreSQL 專測，另加新增 97 案）
PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider -ra qa/test_ux_v4_catalog.py
# 6 passed，exit 0
```

`validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py`、`check_contract_generator_parity.py` 與 `python3 -m longhao_platform.main --check` 均 exit 0。契約檢查只涵蓋已登錄的 240 個操作，不含這兩個新入口。

## 五、未驗項與剩餘工作

- **PostgreSQL 恢復**：未在 PostgreSQL 上執行恢復。依 DEV-12 契約，儲存層目前會拒絕並全部回滾，本卡未改也未重測。PostgreSQL 專測驗的是既有收件與審查。
- **風險確認入口**：`confirm_resume_risk` 仍無 HTTP 入口，測試直接呼叫服務方法準備這筆確認。正式使用前須補上。
- **權限**：組裝後的應用目前對兩個入口都回 403，因為正式 resolver 尚未提供所需 scope。
- **其他**：共用契約登錄、S02.2 畫面、真實服務關聯來源、瀏覽器操作，以及母卡的 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`，都留在母卡。
