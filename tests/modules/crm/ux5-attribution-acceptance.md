# UX5-ATTRIBUTION｜UC-12 與 S12.1–S12.4 差異表

對照基準為 dev `46c7db2c47` 已合併的 UX4-CRM 與 DEV-11 至 DEV-17、BONUS-DEV-10。設計來源為 `440793a2:docs/ux-v5/`。缺口另對照 [DEV-18 PR #799](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/799) 在 `72ec973a` 取得的 Windows 逐列原件。

狀態分三種：**符合**為基準已有且本次只引用；**已補**為基準缺少或需修改、本次完成；**未滿足**為仍缺，列出原因。全部測試使用合成身分、合成來源與行程內 TestClient 或 jsdom，不代表真實外部服務、PostgreSQL 或瀏覽器驗收。

測試縮寫：B 為 `tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py`，Q 為 `qa/test_ux_v5_attribution.py`，S 為 `apps/admin/tests/attribution.test.mjs`，R 為 `apps/admin/tests/source-opportunity.test.mjs`，C 為 `tests/modules/crm/test_ux5_opportunity_flows.py`，A 為 `tests/modules/crm/test_ux5_attribution_crm_flows.py`。

## 交審前必須解除

| 項目 | 現況 |
| --- | --- |
| 正式契約 | `api/build_contracts.py`、`api/openapi.yaml`、`api/operation-catalog.json`、`config/rbac-matrix.csv` 由 UX5-DELIVERY-DEV-21（PR #798）持有，本卡未修改也未執行產生器。增量見 [contract-integration.md](../../../database/proposals/ux-v5/attribution/contract-integration.md)，尚未產生或驗證 |
| 因此未通過的測試 | 對照已發布契約的 74 案失敗，訊息均為 Additional properties。QA 73 案（`qa/test_ux_v5_opportunity.py` 72、Q 1），公司名單 1 案（g23）。這些案例停在第一個契約錯誤，之後的斷言尚未驗到，整合後須重跑。不放寬、不略過 |
| 範圍外的兩行斷言 | `tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py:202` 與 `qa/test_ux_v4_crm.py` 的 test_revoked_consent_blocks_outreach_on_existing_assignment 完整比對 allowed_actions 為 close_failed，現在多一項 request_correction。兩檔不在本卡 write_scopes，未修改，待 Supervisor 協調 |
| 瀏覽器 | 本 VM 不得啟動瀏覽器。`apps/admin/tests/attribution-layout.test.mjs` 為 1440×900 zh-TW 版本，在本機會略過，尚無執行結果 |

## 本機回歸

版本 `14208044`，Python 3.12、Node 22.23.5，各套件分開執行，無略過。其後只改文件。

| 命令參數 | 退出碼 | 結果 |
| --- | --- | --- |
| tests/modules/crm（含 S11、S12 jsdom） | 0 | 296 通過 |
| tests/modules/ownership_pool | 1 | 276 通過、1 失敗（契約） |
| qa 的 v4_crm、v5_opportunity、v5_attribution、v4_uat、synthetic_world | 1 | 70 通過、74 失敗（契約 73、範圍外斷言 1） |
| tests/diagnostics 的 opportunity_subflow_exceptions、bonus_refund_chain | 1 | 23 通過、1 失敗（範圍外斷言） |
| tests/modules/bonus | 0 | 15 通過、6 xfailed |
| tests/modules/analytics | 0 | 404 通過、13 xfailed |

重現方式：`PYTHONPATH=apps/api/src:. python -m pytest -q <路徑>`，畫面測試另設 `PYTHON` 為同一直譯器。

## 子流程

| 步驟／例外 | 狀態 | 處理與證據 |
| --- | --- | --- |
| A-1 選來源、規則與候選批次 | 已補 | 預覽前列出各業務進行中與預計新增、客群分布。Q a_capacity、S S12.1 previews |
| A-2 預覽各業務承接數 | 已補 | 同上。預覽不寫入 |
| A-3 確認分派 | 符合 | B a_n01。本次另顯示指派日、成熟日與不計獎說明 |
| A-4 接手並查看未完成工作 | 已補 | 原案列未完事項、承辦與維護人。Q a_a_departed_owner |
| A-5 需要時轉交 | 已補 | 正式入口 transfer，異人主管核准。原指派、分母、績效不變。Q、S S12.1 hands |
| A-E01 承辦離職 | 已補 | 離職即 403。主管見待轉交清單並指定接手人。Q、S 同上 |
| A-E02 容量不足 | 已補 | 逐次上限，餘數留待派並以同批次續派。Q a_capacity、S S12.1 previews |
| A-E03 重複名單事後發現 | 已補 | 新增申請、異人核准、駁回。核准前分母不變，前後數字均保留。已結束的案件不得藉更正移出。Q a_a_duplicate、S S12.1 hands |
| B-1 至 B-3 查看、記錄、選擇下一步 | 符合 | B b 系列、R S11.2 |
| B-4 只為未完行動建待辦 | 已補 | 未完事項與約定時間顯示於原案。Q a_a_departed_owner |
| B-5 累積到原 cohort | 已補 | 整批結果分布含未聯絡、未接通、拒絕。Q d_the_whole_batch |
| B-E01 停止聯絡 | 符合 | B b_e01。停止原因與必要通知的分別由 M13 抑制紀錄保存 |
| B-E02 承諾超出服務 | 已補 | 送審、退回、更正、核定、重新同意後才可報價。Q b_a_promise。指定法遵者因審核窗口未核定維持待審 |
| B-E03 未接通多次 | 已補 | 顯示次數。上限與冷卻期未核定，顯示 TBD，不自動暫緩。C g08_g09 |
| C-1 帶入正式契約及財會條件 | 已補 | 由 M01、M02、M14 列出正式交易與尚缺條件。Q c_a_claim、c_an_unanswered_payment |
| C-2 提出歸因與事前證據 | 已補 | 只能選取正式交易與本案活動，畫面不再手填編號。S S12.2 claims |
| C-3 確認或要求補證 | 已補 | 指明缺件退回。只能補既有紀錄，成交後補述不算證據。Q c_a_claim |
| C-4 歸屬生效 | 符合 | B c_n01。本次分列維護、承辦、促成、受領四種角色 |
| C-5 正式基礎試算獎金 | 符合 | B c_n01、BONUS-DEV-10。本次只連結進度，金額留在 M12 |
| C-E01 兩位業務主張 | 已補 | 各自主張與證據並列、爭議凍結。B c_e01、S S12.2 lists。拆分政策未核定，維持單一促成人 |
| C-E02 付款結果未知 | 符合 | B c_e02。本次於提出前即列出缺少的條件 |
| C-E03 退款或撤約 | 已補 | 原交易、退款金額、獎金進度並列。B c_e03、Q c_a_refund、S S12.2 shows |
| D-1 同來源成熟批次 | 已補 | 原分母、更正排除、有效分母、成熟日。Q d、S S12.3 tells |
| D-2 原預期與實際分布 | 部分 | 分布已補。降價留存沒有資料來源，畫面明示無法判定。事前預期未核定，不計算達成差 |
| D-3 下鑽單戶 | 部分 | 實收、認列、退款分列。成本與貢獻未結算，顯示未知，不填零。完整成本見同頁經營分析（UX5-KPI） |
| D-4 判斷差異來源 | 已補 | 五類差異附筆數與負責人。客戶拒絕是否因價格須逐案核對，不由系統推定 |
| D-5 形成改善工作 | 符合 | 沿用同頁經營分析的改善提案（UX5-KPI），不另建第二套 |
| D-E01 成本未結算 | 已補 | 標為暫估，收入與現金各自呈現 |
| D-E02 客戶實績缺漏 | 已補 | 標為未知，不以模型或投組報酬代替 |
| D-E03 樣本小或客群不同 | 符合 | B d_e03。本次補不可排名與拆分建議 |
| E-1 比較同來源業務 | 符合 | 版本比較沿用。本次補先看來源、價格、季節、容量的提示 |
| E-2 抽查命中與排除 | 符合 | R S11.3、S11.1 排除說明 |
| E-3 建立新規則草案 | 已補 | 改版假設必填並保存。R S11.3 |
| E-4 試算 | 已補 | 列出判斷改變的候選，標示只是描述差異 |
| E-5 核定未來版本 | 符合 | B e 系列 |
| E-E01 多重變動 | 已補 | 列出同時變動的條件，標示不可直接歸因。A g18 |
| E-E02 誤判增加 | 符合 | R S11.3 抽樣不合格 |
| E-E03 嚴重誤派 | 已補 | 停止新派案、保留已派名單，並以前一核定版本建立回復草稿。Q e、S S12.3 stops |
| F-1 辨識公司歸屬原因 | 已補 | 五種視圖分開自助、仍有涵蓋、待再開發、受限、已認領。Q f_the_list、S S12.4 separates |
| F-2 合併全部 coverage | 已補 | 列出各契約期間與合併結果。同上 |
| F-3 政策版本與中斷起點 | 已補 | 主管可預演（基準為 403）。寬限、hold、復訂顯示 TBD |
| F-4 先查限制與聯絡依據 | 已補 | 只顯示中性限制，不帶案件或原因。Q f_the_list、f_only_the_claimant |
| F-5 認領並開具體機會 | 已補 | 認領後由同一列開案，帶名單與認領依據。S S12.4 separates |
| F-6 執行真實訪談 | 符合 | B f_n01 |
| F-7 確認後續轉換歸屬 | 符合 | B f_n01。由 S12.2 同一面板處理 |
| F-E01 另一年費仍有效 | 已補 | B f_e01、Q f_the_list |
| F-E02 中斷政策未核定 | 已補 | 草案只能模擬，正式回收回 422，畫面沒有確認按鈕。Q f_a_draft_policy |
| F-E03 受限待處理 | 已補 | 解除後重新判斷。Q f_the_list |
| F-E04 同時認領或新服務 | 已補 | 敗方得到更新提示且不覆寫。S S12.4 separates |
| F-E05 認領後未促成 | 已補 | 顯示獎金基礎未成立。S S12.4 separates |

## 畫面操作與專屬狀態

| 畫面 | 操作 | 專屬狀態 |
| --- | --- | --- |
| S12.1 | 預覽分派、確認分派、申請轉交、記錄聯絡結果均可操作 | 待分派、無可用承辦、轉交中、分母更正申請、讀取失敗均有畫面測試 |
| S12.2 | 提交歸因、退回補證、確認歸屬可操作。查看獎金明細依 M12 角色顯示連結 | 待確認交易、爭議中、補證中、已生效後退費、裁定權限不足、計獎政策未核定均有畫面測試 |
| S12.3 | 下鑽整批名單、比較規則版本、提出規則修訂可操作 | 正常成熟、尚未成熟、資料缺漏、不同來源合計有畫面測試。樣本不足由 B d_e03 驗證資料，畫面文字未單獨測試 |
| S12.4 | 預覽回收候選、確認政策內回收、認領再開發、查看既有機會可操作 | 有效自助、受限待處理、認領衝突有畫面測試。模擬候選與仍有年費涵蓋由 Q 及既有 `ux5-pool-policy-lifecycle.test.mjs` 驗證 |

## 需要審查者判斷的行為變更

1. `evaluate_company_pool` 增加業務主管。基準為 403，因此 S12.4 的預演按鈕無法使用。主管正式回收必須指名客戶，且仍受核定政策與即時服務、限制檢查約束。全體掃描仍限 ownership_service。
2. 績效名單以原指派承辦為準，轉交後不改寫。機會清單另列目前承辦。
3. 建立規則草稿時，畫面必填改版假設。API 為選填，以相容既有呼叫。

## 未滿足與待核定

| 項目 | 原因與接回 |
| --- | --- |
| 觀察期、品質門檻、未接通上限、冷卻期、容量標準 | 公司未核定，一律顯示 TBD 或由主管逐次決定 |
| 獎金率、拆分、扣回 | BIZ-COM-01 與財務確認未完成。畫面禁止視為可付款 |
| 法遵承諾審核窗口 | 角色未核定，維持待審 |
| 事前預期貢獻、降價留存、客戶投資實績 | 沒有核定快照或資料來源，顯示未知 |
| 未派滯留時間、實質接觸率、承諾準時完成率、再開發率、誤回收率 | 本次未新增指標，屬經營分析口徑，需由 UX5-KPI 確認是否納入 |
| 分派演算法版本 | 批次事件沒有此欄位，未留存 |
| 活動與重新同意的證據 | 仍需填證據檔案編號，沒有可引用的訊息來源介面 |
| PostgreSQL | M10 新欄位（補證要求、承諾步驟、分母更正）沒有正式 migration，正式持久化待後續安排 |
| E2E-03、E2E-06、operational_acceptance_sha、ux_v5_acceptance_report | 合併後另行取得 |
