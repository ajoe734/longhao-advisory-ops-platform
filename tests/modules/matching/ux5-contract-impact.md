# UX5-MATCH-DEV-16｜重評後受影響契約的唯讀投影

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) W04，對應 UC-03-B、UC-03-C 與畫面 S03.1、S03.2。首輪交審，沒有既有退修。母卡、原候選與外部驗收都沒有變動。

## 版本

- 分支 `claude/ux5-match-dev-16`，基準 `origin/dev@356485ad99`。開工前 `git push --dry-run` 退出 0。
- 產品與測試在 `c773d1c46f90ad56e74cbcca1002b672aab6315b`，之後只新增本檔。最終候選 SHA 記在 handoff 與 PR，請以 `git rev-parse HEAD`、遠端分支與 PR head 三方核對。合併 SHA 另記。
- 開工時查過 matching 與 subscriptions，都沒有同等能力。[catalog/service_impact.py](../../../apps/api/src/modules/catalog/service_impact.py) 以單一模型查服務，不看會員的評估版本，本卡只沿用它的未知狀態與完整性判斷。

## 做了什麼

[MatchingService.contract_impact](../../../apps/api/src/modules/matching/service.py) 接收操作者、客戶與兩個已保存的評估版本。它依序檢查審查人員角色、版本先後、租戶的展示核定、客戶與評估是否存在，再讀契約關聯。讀完關聯後會再查一次展示核定。回傳內容有三部分：

- 兩版評估的依據，以及每個組合的新舊結論、上架版本與風險等級。
- 契約清單，分成受影響、不受影響、已終止或到期，另列升級申辦。
- `is_latest` 與 `stale`。前者表示所選新版是否為最新評估，後者表示最新評估是否已落後即時來源。兩者都不改變該版結論。

[service_impact.py](../../../apps/api/src/modules/matching/service_impact.py) 定義唯讀的 `ContractLinkPort` 與純函式投影。結論規則如下：

| 新版評估 | 契約的結論 | 後續 `follow_up` |
|---|---|---|
| 組合合資格 | `supported` | 無，不列為受影響 |
| 市場限制、風險超出範圍、適合度或 KYC 否決 | `not_supported` | `contract_adjustment_review` |
| 資料過期或缺少、來源不可得、該組合沒有被評估 | `undetermined` | `awaiting_data` |
| 目前上架已暫停，或目前方案要求的資格不符 | `undetermined` | `own_terms_review` |

最後一列是判讀上的選擇，請審查時確認。評估只看現在販售的上架與方案，已簽契約不一定適用相同條件，所以契約標為依原條件另行判斷，仍列為受影響。同一情況下的升級申辦要買的就是目前方案，因此標 `not_supported` 與 `upgrade_not_supported`。

受影響與否只看新版結論。舊版就不支持、新版仍不支持的有效契約也會列出，避免漏報。

## 驗收對照

測試都在 [test_ux5_contract_impact.py](test_ux5_contract_impact.py)。它呼叫正式的評估規則、服務與 repository。會員資料、目錄、公司核定與契約關聯是合成來源。

| 驗收項 | 測試 |
|---|---|
| 更正資料或模型風險改版後，取得新舊對照與契約清單 | `test_correction_lists_only_the_contract_whose_portfolio_lost_support`、`test_model_risk_revision_affects_its_contract` |
| 只列不再支持或無法判斷的契約 | 同上第一項、`test_only_the_affected_part_of_a_contract_is_marked`、`test_denial_applies_to_every_contract_in_force` |
| 資料不足標待補資料，不寫成不適合 | `test_missing_evidence_waits_for_data_and_is_not_called_unsuitable`，六種缺件 |
| 升級不符時，原契約另行判斷 | `test_failed_upgrade_leaves_the_original_contract_on_its_own_conclusion`、`test_terms_on_sale_now_do_not_decide_a_contract_already_in_force` |
| 已終止契約不會恢復有效 | `test_recovered_conclusion_never_revives_an_ended_contract`，含終止與到期。暫停中的契約也只照來源狀態回報 |
| 關聯缺漏、過期、不完整或跨租戶時為未知 | `test_unconnected_source_is_unknown_but_the_comparison_remains`、`test_outage_is_unknown_and_never_reuses_rows`、`test_invalid_snapshot_is_unknown`、`test_one_unproven_contract_invalidates_the_whole_list`、`test_unproven_upgrade_invalidates_the_whole_list`、`test_snapshot_for_another_question_is_unknown`。只有證明完整的空集合才回零，見 `test_verified_empty_set_means_zero` |
| 唯讀，不新增稽核或 outbox | `test_projection_writes_nothing` 停用交易寫入後比對整份狀態。PostgreSQL 案例另比對全部 revision 列 |
| 重建 PostgreSQL repository 與服務後結論相同 | `test_rebuilt_postgres_repository_and_service_reach_the_same_conclusion`，使用正式編號 migration 與非特權帳號 |
| 租戶、角色與展示權限 | `test_versions_tenant_role_and_display_are_checked_before_the_source`、`test_source_denial_and_display_withdrawn_during_the_read_disclose_nothing` |
| 獨立審查與同版 CI | 待 Antigravity2 與 hosted CI |

## 實跑結果

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9。命令都先設 `PYTHONPATH=.:apps/api/src`，測試用 `python3 -B -m pytest -p no:cacheprovider -q -rs --tb=short <對象>`。

| 版本 | 命令對象 | 退出碼 | 通過 / 失敗 / 略過 |
|---|---|---|---|
| 新測試，無產品實作 | `tests/modules/matching/test_ux5_contract_impact.py` | 2 | 收集失敗，缺 `service_impact` 模組。這只表示能力不存在，行為上的反證見下方錯誤實作檢查 |
| `c773d1c4` | 同上 | 0 | 59 / 0 / 0，含 PostgreSQL 重建案例 |
| 基準 `356485ad` | `tests/modules/matching` | 0 | 83 / 0 / 12 |
| `c773d1c4` | `tests/modules/matching` | 0 | 142 / 0 / 12 |
| `c773d1c4` | `tests/modules/kyc_suitability` | 0 | 34 / 0 / 0 |
| `c773d1c4` | `qa/test_ux_v4_matching.py qa/test_ux_v4_subscriptions.py` | 0 | 13 / 0 / 0 |
| `c773d1c4` | `scripts/validate_contracts.py`、`scripts/check_public_repository.py`、`-m longhao_platform.main --check` | 各 0 | 240 operations、407 schemas、64 events，14 個模組載入、0 broken |
| 加入本檔後 | `scripts/validate_docs.py`、`scripts/check_public_repository.py`、`git diff --check origin/dev...HEAD` | 各 0 | 通過 |

另以 12 個錯誤實作各改一處重跑本檔（不含 PostgreSQL 案例），每個都至少有一項失敗。範圍包含全部契約都列受影響、缺資料寫成不適合、升級條件套到原契約、終止契約恢復、接受過期或不完整的關聯、接受他租戶或他客戶的契約、接受別次查詢的關聯，以及略過角色或展示複查。

略過的 12 項是既有測試，只在 GitHub Actions 執行。本卡的 PostgreSQL 案例在本機以 pgserver 0.1.4 的臨時叢集實跑，hosted 會改用 runner 內建的 PostgreSQL 16 以上版本。請在同版 CI 的 `Module test suites` 確認 matching 群組沒有失敗，也沒有略過。

## UC-03 對應與剩餘工作

| 步驟 | 本卡提供 | 母卡仍缺 |
|---|---|---|
| UC-03-B 步驟 2、4：更正事實後重評 | 更正前後兩版的對照。重評仍走既有的評估命令 | 客戶更正入口、S03.2 逐項釐清與畫面 |
| UC-03-B-E02：原資料是同步失敗 | 標 `undetermined`，不寫成不適合 | 交 UC-01 調查的工作流程 |
| UC-03-C 步驟 1、2：保留舊結論並比較影響 | 新舊條件與受影響契約 | 評估案的建立與指派、S03.2 顯示 |
| UC-03-C 步驟 3：提出續行、限縮或調整 | 只給 `follow_up` 提示，不做決定 | 人員決策、命令與稽核 |
| UC-03-C 步驟 4、5：交付後續與確認恢復 | 指明哪些契約恢復支持。終止契約不列入 | SUBSCRIPTION 與交付模組的承接、恢復命令 |
| UC-03-C-E01、E02：逾期未更新、升級不符 | 受影響範圍，升級與原契約分列 | 對客通知、升級申辦退回 |

接線前要補齊：

1. **契約關聯來源。** 正式註冊沒有注入 port，因此目前一律回 `unknown / unavailable`。SUBSCRIPTION 需實作 `ContractLinkPort.read`，每次重新授權，並提供該客戶全部契約（含已終止）與進行中的升級申辦。現有的 [Subscriptions.records](../../../apps/api/src/modules/subscriptions/service.py) 只在記憶體內，無法證明完整。沒有模型對應的契約要回報為不完整。
2. **HTTP 與畫面。** 需新增讀取路由、OpenAPI 定義、產生的前端型別與 S03.2 畫面。角色檢查目前在服務內，路由仍應套用既有的審查人員檢查與客戶 ID 格式檢查。
3. **政策。** 契約調整、限縮與恢復的核定規則仍待公司決定。

合併後接回母卡 UX5-MATCH 的 W04。母卡的完整 UC-03、桌面、端到端與外部驗收，以及 `operational_acceptance_sha`、`ux_v5_acceptance_report` 都維持未完成。
