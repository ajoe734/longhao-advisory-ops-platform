# UX5-DELIVERY-DEV-7｜正式研究閱讀與逐人交付

對應 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) W01、W03、W04 與 [PR #323 的 BUS-20-02](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/correction-plan.json)。接回 S08.1、S08.2 的後端及 E2E-02、04、07。Codex 實作，Antigravity 獨審。

- 分支 `codex/ux5-delivery-dev-7`。起點 `origin/dev@d0fbb4aeed51b87c3357f54eef3190107aad83c9`，`git merge-base --is-ancestor 997dcbe2d207b610d2fc7a0678d328cc7abfbad1 HEAD` 退出 0，保留 DEV-6／#279。
- 產品及測試版 `c15ace2f8ed6b2e43df713c10a35d4d68de0f33d`。之後只提交本證據。完整候選以本卡 handoff 的 `candidate_sha`、遠端分支與 PR head 三方核對。獨審 SHA、CI 實際 checkout、merge SHA 及驗收 SHA 分開由既有流程記錄。
- 變更 [M08 service.py](../../../apps/api/src/modules/publication/service.py)、M09 [plugin.py](../../../apps/api/src/modules/legendflow_delivery/plugin.py)、[ports.py](../../../apps/api/src/modules/legendflow_delivery/ports.py)、[service.py](../../../apps/api/src/modules/legendflow_delivery/service.py)、[新 HTTP 回歸](test_ux5_common_report_access.py)及本文件。保留 [既有 40 項資格測試](test_ux5_report_eligibility.py) 原判準。無 OpenAPI、事件、DB、migration、UI 或外部專案變更。回退走原程式版本，無資料轉換。

## 逐項證據

使用測試組態的 PlatformRuntime、FastAPI TestClient、實際模組 router、事件投影與 worker。合成租戶、身分、M02 公司核准來源、資產、決策來源、簽章商、通路及下載代理。M07 額外的共同閱讀回執由測試 provider 提供。M07 既有覆核、凍結、簽驗、M08 自動發布、M09 讀取與簽票判斷均實跑。記憶體 repository，Decision SQLite 使用測試組態。未呼叫真實客戶、通知、金流或申報。

| 驗收與觸發 | 入口、身分與判斷 | 反例、修正及原件證據 |
|---|---|---|
| W01／UC-08-A、D，未訂模型的不同等級會員 | `GET /api/v1/member/reports/{report_version_id}/access`，customerBearer、member／self。M09 `SyntheticReportEligibility.resolve` 查可信身分映射、M01 active、M05 來源、M07 簽署原件，M08 `readable_publication` 比對核驗紀錄、建議、bundle、原受眾及快照摘要。 | A 舊版 403。B、D 的 `test_two_members_without_model_subscription_read_same_body_but_no_signal` 與 `test_research_access_does_not_expand_the_original_delivery` 查同版同 hash。標準 RESEARCH_ACCESS 與親帶 MEMBER_PORTFOLIO 都無原模型收據，模型發布受眾 0、交付 0、feed 空。一般研究原交付只有甲，乙讀取後仍只有甲。 |
| W01，有效權利、失效及恢復 | `_resolve` 與 `LegendflowDeliveryService._report_eligibility` 分別核對回執和當下權利。M02 契約 effective、服務期間、active 權益、限制與決策逐戶重查。模型及親帶另驗公司展示與啟用許可。 | 同一測試的公司來源失聯只拒受影響會員。重查恢復，決策撤回／失聯、共同授權消失或逾時均拒。contract-supervisor 停甲權益後甲 403、乙仍 200。票證最長 120 秒，取各時窗較早者。稽核以 audit_access_id 追到本人、簽章、原政策摘要、權益版本與決策，未把下載 URL 寫入稽核。 |
| W01／UC-08-D-E02，私人配置、持倉與個別補研 | `test_private_portfolio_and_supplement_only_for_current_owner` 經親帶工作區、本人用途授權、持倉快照綁定、Decision、analyst、professional／compliance 覆核、analyst-signer、簽驗回呼至正式發布。 | 甲查乙工作區 404、補研 403、feed 空。乙能讀本人版本。矛盾的共同授權不能提升 member 範圍。乙撤回用途後，原版仍保存、下載拒絕、feed 不再揭露。D、E、F 另驗錯戶、錯來源、Profile、跨租戶與個別投組。 |
| W01，退回分類與來源修復 | `test_inconsistent_grant_blocks_even_the_original_recipient`、`test_return_for_reclassification_or_original_authority_repair`。僅注入 provider 異常讀值，保留原授權判斷。 | 16 組回執不一致與 7 組正文／附件私密、未知、重算摘要的替換附件、缺 M05、bundle 或政策異常。已有交付亦拒絕。逐筆查 403、不洩漏版本或 URL、簽票呼叫 0、同 correlation 的 denied 稽核 1 筆。修復原讀值後重查同一版。實質內容有變動須退回 M07 另版覆核、簽署。 |
| W03／UC-08-A、B，送前發現原 URL 不可讀 | M08 `publication.created` 投影綁定 M09 `guard_delivery`。排隊與送出前重驗原版、簽章、已核定文案、原受眾與當下原權益。共讀不能增加收件人。unknown 繼續查原 provider key。 | C 舊版下載 403 仍呼叫 send 1 次。D 的 `test_broken_version_link_blocks_signal_before_provider_send` 於排隊時或排隊後使摘要不符，send 0、suppressed／report_not_readable、無受理、無 feed。修好只取原版，不自動重發。正常交付的讀取修復也沒有新 send，原 delivery 完整相等。 |
| W04／UC-08-C、D，撤回、更正與舊連結 | compliance-supervisor 呼叫 `POST /api/v1/publications/{id}/withdrawal`。analyst-reviewer 用 `/correction-links` 關聯另一已簽發布。兩者延遲 M09 事件時都先由 M08 否決。 | `_withdraw` 同 If-Match、同 key 呼叫兩次，200 同內容、第二次 replayed、1 個撤回 outbox，事件前後 403。D 的 `test_correction_keeps_exact_history_and_requires_its_own_grant` 核對兩版不同簽章及內容摘要。舊 URL 拒讀，不跳版。甲原 feed 顯示 corrected 與新版關聯，乙不收到建議。新版獨立授權後才可共讀。 |
| 同版審查、CI 與母卡 | 依 candidate lifecycle 對同一 head 交 Antigravity 及 GitHub bus。 | 交接待驗。母卡保留 W01–04、`operational_acceptance_sha`、`ux_v5_acceptance_report` 與原交付全部外部驗收。 |

## 可重跑檢查

Python 3.12.3、pytest 9.2.0、Node v22.23.5。從 repo 根目錄分別執行各模組，避免同名測試與 conftest 衝突。各次含重疊案例，數量分開列。D–H 無失敗或跳過。Python 有 Starlette TestClient 對 httpx 的棄用警告。

| 編號 | 版本、命令 | 實際結果 |
|---|---|---|
| A | `39b980acd722c2473cdc1c424b26e798e6282520` 只新增回執型別及測試，尚未改執行路徑。下方命令 A | 退出 1，2 failed。兩次在 `_read` 期待 200 收到 403／report_access_not_entitled |
| B | `bff4df1c99b320a8dc8333d71bee2cdf90c9c42f` 命令 B | 退出 0，48 passed，含 A 兩反例、原資格 40 項及兩套 receipts |
| C | `2f4e82ec0f1332b2cac4dd8be83394bd420016c5` 命令 C → `a8b0c182a35c8726939c5117aefbc7bbf0d6bff4` 同命令 | 退出 1，1 failed、2 deselected，send 實際 1 次 → 退出 0，1 passed、2 deselected |
| D | 產品及測試版，命令 D | 退出 0，152 passed，含原資格 40 項與本卡 29 項，290.30 秒 |
| E | 產品及測試版，命令 E | 退出 0，30 passed，342.54 秒 |
| F | 產品及測試版，命令 F | 退出 0，5 passed |
| G | 產品及測試版，命令 G | 退出 0，49 passed |
| H | `05aa77ebfa2fb7bccc23965431a319fc0e6f7dcd` 命令 H | 退出 0，27 passed，0 skipped。原 Node／JSDOM 交付恢復回歸 |
| I | 同 H，`python3 scripts/validate_contracts.py` | 退出 0，14 模組、240 operations、407 schemas、64 event contracts、447 正例、475 反例 |
| J | 同 H，`python3 scripts/check_public_repository.py`、`git diff --check d0fbb4ae...HEAD` | 各退出 0，公開庫指定檢查 1889 檔，無空白錯誤 |

```bash
# A
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/legendflow_delivery/test_ux5_common_report_access.py
# B
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/legendflow_delivery/test_ux5_common_report_access.py tests/modules/legendflow_delivery/test_ux5_report_eligibility.py tests/e2e/ux4_uat/test_decision_receipts.py tests/e2e/ux4_uat/test_bound_receipts.py
# C
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/legendflow_delivery/test_ux5_common_report_access.py -k broken_version
# D
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/legendflow_delivery
# E
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/e2e/ux4_uat/test_decision_receipts.py tests/e2e/ux4_uat/test_bound_receipts.py qa/test_ux_v4_delivery.py qa/test_ux_v4_member_research.py qa/test_synthetic_world.py qa/test_ux_v4_recovery.py::test_delivery_query_uses_original_provider_key_and_never_requeues_or_resends
# F
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short qa/test_ux_v4_member_portfolio.py
# G
PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short tests/modules/publication
# H
node --test tests/modules/legendflow_delivery/ux5-partial-recovery.test.mjs tests/modules/legendflow_delivery/ux5-document-reload-recovery.test.mjs
```

## M07 與 steward 接回

1. M07 `create_report_version`／`_validate_audience_policy` 目前凍結交付政策、正文摘要、證據 ID、文案、建議與 Decision 範圍。缺少獨立、可撤回的正式共讀權威。請 UX5-RESEARCH-W05 與契約 steward 在覆核前把「僅共同正文」、會員範圍、來源再散布授權及有序附件摘要納入簽署範圍。簽驗成功後提供唯讀 `CommonReportAuthority.current(tenant_id, report_version_id)`，以簽章及原件核對，修訂須重新審查。此版僅在合成測試注入 M07 `common_report_authority`，未提供可由客戶設定的欄位。
2. 回執對應 M09 `CommonReportGrant`。必須綁 tenant、確切 report version、signature、bundle／正文／受眾 policy 摘要、source candidate、來源引用 canonical hash、按 manifest 順序的證據摘要、有效起訖、`common_research_body`、`active_members` 及明確的 `source_distribution_allowed=true`。模型來源 `decision_model_review` 僅授權原決策覆核，不能推導公開權利。回執另證明經審核正文可供會員閱讀，原始 pool、決策資料、附件與個別建議不對外。缺回執僅按舊受限規則核對，共讀權威失聯或回執矛盾時拒絕共讀。本人專屬件只走原本人授權。M07 實際產製、M05 來源授權供應方與外部核驗仍待接線。
3. M02、平台與 M08/M09 steward 需提供正式會員產品資格清單、正式版即時來源與持久化稽核，並落實 `PublicationPort.report_readable`。本機使用現有標準會員方案、受公司核准門檻管控的模型及親帶服務。獨立單元測試的 FakePublicationPort 可直接註冊合成快照，平台簽驗發布事件另綁即時檢查。真實 LegendFlow 及下載 origin 仍為 NOT_CONNECTED，需在兌票時重查失權、撤銷及原件，另驗外部 provider 契約。
4. 本卡只驗內部 HTTP、worker 與既有離線元件。未跑 PostgreSQL、瀏覽器、正式通知或外部整鏈。更正案例使用兩個經核驗的合成發布，完整從原案退回研究、歷史提示 UI、撤回通知及各通路恢復仍由母卡在整合 SHA 驗收。無新歷史存取政策，權益失效時保留原件及受控查核。未修改 Pantheon、LegendFlow、Agora／Servant。
