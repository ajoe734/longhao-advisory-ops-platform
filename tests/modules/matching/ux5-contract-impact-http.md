# UX5-MATCH-DEV-17｜受影響契約的 HTTP 唯讀查詢

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 UC-03-C 差異表，承接 [DEV-16 的投影](ux5-contract-impact.md)。首輪交審，沒有既有退修。母卡、原候選與外部驗收都沒有變動。請求、回應與拒絕格式見[契約說明](../../../database/proposals/ux-v5/matching/contract-impact-http-contract.md)。

## 版本

- 分支 `claude/ux5-match-dev-17`，基準 `origin/dev@6abba3101cc0e71685b43c39a29284e967701f22`，已含 DEV-16 合併版 `1a7e8f65`。
- A `93750e5a497fdbc5224dbe6422e791b62b818816` 只加測試。B `dbba258711123cbdd5bfebfef44ae15426aa744c` 加路由。之後只新增本檔與契約說明。
- 最終候選 SHA 記在 handoff 與 PR，請以 `git rev-parse HEAD`、遠端分支與 PR head 三方核對。

## 做了什麼

開工時 `router_for` 沒有此投影的路由，全庫只有 `service.py`、`service_impact.py` 與 DEV-16 測試、文件提到它。[http.py](../../../apps/api/src/modules/matching/http.py) 新增一條 GET，依序做四件事：

1. 用既有的 `_staff` 核對審查人員角色。這一步早於參數檢查，未授權者得到的回應不隨參數或客戶改變。
2. 確認兩個版本參數各出現一次，且沒有其他參數。
3. 用既有的 `_customer_id` 與 `_positive` 檢查格式。
4. 呼叫 `MatchingService.contract_impact`，原樣回傳結果。

請審查時留意兩處選擇：

- **用途。** 身分解析器給的用途是預設值 `operations`，而契約來源須重新核對用途。路由因此固定帶入 `suitability_review`，與權限表及既有匹配稽核一致。
- **新錯誤碼。** 參數缺漏、重複或未知時回 422 `matching_invalid_query`。格式錯誤仍用既有的 `matching_invalid_version` 與 `matching_invalid_customer`。

## 驗收對照

測試在 [test_ux5_contract_impact_http.py](test_ux5_contract_impact_http.py)。除最後一例外，都由 `PlatformRuntime.bootstrap` 載入 14 個模組，再經 `create_app` 發出請求，兩版評估也由正式的評估路由產生。會員資料、目錄、公司核定與契約來源是合成替身，評估規則、服務、路由與錯誤處理都是正式程式。

| 驗收項 | 測試 |
|---|---|
| 審查人員取得投影，路由不重算 | `test_reviewer_reads_the_projection_and_only_the_unsupported_contract_is_affected` 比對 HTTP 內容與服務直接回傳值。`test_route_returns_the_service_result_unchanged` 以標記值確認原樣轉交 |
| 並行契約只列失去支持的一份 | 上列第一項，合成組裝與 PostgreSQL 宿主各驗一次 |
| 來源缺漏、過期或讀不到時為未知 | `test_unproven_source_is_unknown_and_never_reads_as_no_impact`，九種情況，四個清單都是 null。`test_proven_empty_source_is_the_only_zero` 確認只有證明完整的空集合才回零 |
| 會員、其他角色與跨租戶遭拒 | `test_members_and_other_roles_learn_nothing` 逐一測試所有沒有審查角色的合成身分。`test_other_tenant_cannot_tell_an_existing_customer_from_an_absent_one`、`test_missing_or_disabled_identity_is_refused`、`test_source_denial_does_not_disclose_contracts` |
| 格式錯誤、重複或未知參數 | `test_malformed_customer_is_refused`、`test_malformed_version_is_refused`、`test_missing_repeated_or_unknown_parameter_is_refused`、`test_versions_must_name_two_saved_evaluations_in_order` |
| 不寫入工作區、稽核、命令或事件 | `app` fixture 在每一例前後比對 M03 全部狀態與平台的命令收據、稽核、outbox、inbox，成功與拒絕的請求都包含在內。`test_configured_postgres_host_serves_the_route_without_new_revisions` 另比對 PostgreSQL 全部修訂列 |
| 既有路由與回歸 | 見下方實跑結果 |
| 獨立審查與同版 CI | 待 Claude2 與 hosted CI |

## 實跑結果

Python 3.12.3、pytest 9.2.0。命令都先設 `PYTHONPATH=.:apps/api/src`，測試用 `python3 -B -m pytest -p no:cacheprovider -q -rs --tb=short <對象>`。

| 版本 | 命令對象 | 退出碼 | 通過 / 失敗 / 略過 |
|---|---|---|---|
| A | `tests/modules/matching/test_ux5_contract_impact_http.py` | 1 | 0 / 117 / 0，路由不存在，回 404 |
| B | 同上 | 0 | 117 / 0 / 0，含 PostgreSQL 宿主案例 |
| 基準 | `qa/test_ux_v4_matching.py tests/modules/matching` | 0 | 150 / 0 / 12 |
| B | `tests/modules/matching` | 0 | 259 / 0 / 12 |
| B | `qa/test_module_integration.py qa/test_synthetic_identities.py qa/test_ux_v4_matching.py qa/test_ux_v4_subscriptions.py tests/modules/kyc_suitability` | 0 | 75 / 0 / 0 |
| B | `scripts/validate_contracts.py`、`scripts/check_contract_generator_parity.py`、`-m longhao_platform.main --check` | 各 0 | 240 operations、407 schemas、64 events，14 個模組載入、0 broken |
| 加入文件後 | `scripts/validate_docs.py`、`scripts/check_public_repository.py`、`git diff --check origin/dev...HEAD` | 各 0 | 通過 |

A 的 117 個失敗都來自路由不存在，不能個別證明每項檢查有效。因此另以八個錯誤實作各改一處重跑（不含 PostgreSQL 案例），每個都有測試失敗：略過路由的角色檢查、沿用預設用途、容許重複參數、容許未知參數、放寬版本格式、不檢查客戶 ID、新舊版本對調、把未知清單改成空清單。

略過的 12 項是既有 PostgreSQL 測試，只在 GitHub Actions 執行。本卡的 PostgreSQL 案例在本機以 pgserver 的臨時叢集實跑。

## 接回位置與剩餘工作

合併後在母卡 UC-03-C 差異表的步驟 2 記為「後端查詢已有正式路由，畫面待接」。其餘步驟沒有變動。

1. **契約登錄。** 契約檢查沒有要求登錄，所以本卡沒有被擋下，也沒有修改 `api/build_contracts.py`。OpenAPI、權限表與前端型別目前都沒有這條路由，需由 API steward 補上，內容見契約說明文末。
2. **契約來源。** 正式註冊尚未注入 `ContractLinkPort`，實際環境目前一律回 `unknown / unavailable`。需由 SUBSCRIPTION 提供。
3. **S03.2 畫面、瀏覽器與母卡最終驗收** 另行處理，本卡沒有執行。
