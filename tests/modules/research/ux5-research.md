# UX5-RESEARCH｜研究檢視、外部編修差異與簽署

對應 [工作包](../../../project/ux-v5-workpackets/UX5-RESEARCH.md) 全部 6 個工作單元、UC-06 與 UC-07 共 8 條子流程、S06.1、S06.2、S07.1、S07.2。設計原文為 `440793a2:docs/ux-v5/`。

差異以 `origin/dev@a09d2b27` 為基準，其中已含 UX5-RESEARCH-DEV-1 至 DEV-17。分支已同步至 `origin/dev@b922c77e`（merge commit `9a85e9f5`，含 UX5-LEDGER、UX5-SUBSCRIPTION、UX5-DELIVERY-DEV-19 #655、UX5-OPPORTUNITY #619）。第十四輪再同步至 `origin/dev@dfaf5237`（merge commit `5d7c1a4b`，無衝突），表中測試編號依該版的 TAP 輸出重排。交審前再同步至 `origin/dev@9a2f92d4`（merge commit `a910e9c1`），只有產生檔 `api/schema-index.json` 衝突，已重建。先前契約檔的衝突以 `api/build_contracts.py` 重建解決，雙方新增或改過的操作與 schema 都沒有遺失。本卡只補差異，沒有重寫上傳、覆核、凍結、簽章、資格查詢或 PostgreSQL 儲存。

## 審查時請先看的行為變更

1. **退修問題會阻擋簽署。** 退回時每個問題各有編號、類別與負責對象。新版不會自動解除問題，須由原提出職務確認已解決。沒有列出問題的舊用戶端，系統以覆核原因建立一個問題；其核可不會解除問題，發布範圍、凍結與簽署都會被擋。
2. **「不予確認」只結束該版本。** 該版不再接受覆核，承辦分析師可以建立新版，或「不採用」結束整案。DEV-17 的 G7 當時解讀為整案終止，本卡依 UC-06-C 步驟 5（由分析師確認或不採用）處理。這也符合已合併的 `qa/test_ux_v4_research.py`，該案例在不予確認後仍上傳新版。
3. **改派會核對利益衝突。** M06 指派前先讀 People 的揭露紀錄，有未解除衝突者回 409。接手人須對目前版本重新確認，才能繼續。
4. **研究主管可以讀取共用研究工作頁。** 原本只能指派，看不到內容。會員專屬研究仍依原授權。
5. **已簽未發布會自動補發一次。** 阻塞原因解除後，系統以原簽署包發布，不需重簽。撤銷、過期或決策已結束者不補發。已建立較新的正式簽署包時，舊包即使仍在 M08 重試佇列也不會首次發布；已發布的舊報告不受影響。
6. **沒有決策事件的 Pantheon 研究可以完成簽署。** 限來源授權可對外再散布者，否則仍回 `RESEARCH_DECISION_SCOPE_REQUIRED`。
7. **會員專屬報告的簽署人只在待簽期間可以讀取固定版本**，不能讀草稿。送簽後版本與整包立即關閉，只能讀自己那一筆的簽署結果；確認未成立而回到待簽時，才重新開放整包供再次確認。每次讀取簽署結果都留稽核。
8. **撤回與過期決策來源關閉研究工作頁與附件讀取（`e4196b60`）。** `source_withdrawn` 與 `source_expired` 一律回 404（即使研究端曾標記 `rejected`）；只有明確不採用（`declined`）的決策保留研究歷史可讀。
9. **不採用與送簽互斥，而且所有路徑用同一個取鎖順序。** 順序是事件轉送、M13、M08、M07、M06、M05，理由與逐路徑做法見 [`decision-decline-contract.md`](../../../database/proposals/ux-v5/research/decision-decline-contract.md)。沒有決策事件的研究也適用。
10. **私密資料檢查規則可以替換，並標示待核定。** 預設仍擋證號、手機、信箱與會員識別碼。會員識別碼不能關閉。

## 子流程差異

「本卡處理」欄空白表示沒有修改。測試檔縮寫見下方。

| 步驟 | 修改前 | 本卡處理 | 證據 |
| --- | --- | --- | --- |
| UC-06-A 1–2 讀報告、決策與來源並判斷 | 需修改：缺方向與理由，狀態、負責人與下一步不明 | 頁首六欄與單一狀態；決策方向與理由；五類重要變更優先列出 | PAGE 1、15 |
| UC-06-A 3 必要覆核 | 需修改：一律固定兩道，沒有政策接點 | 依版本所載政策決定；政策未核定前維持兩道並標示待核定 | E2E `second_review` |
| UC-06-A 4 原稿未改直接簽署 | 需修改：可採用，但沒有決策事件時無法形成簽章包 | 補上從原稿到發布的完整路徑 | E2E `uc06_a_n01` |
| UC-06-A-E01 依據不足 | 缺（G1） | 逐項退回來源；未回覆或未解決時，勾選全部確認也不能採用 | SUB `g1`；PAGE 2 |
| UC-06-B 1–2 下載範圍與紀錄 | 缺（G2） | 逐檔列出用途與可否下載；下載留版本、人員與時間 | SUB `g2`；PAGE 15 |
| UC-06-B 3 上傳並比對基底 | 已符合 | | `ux5-upload-recovery.test.mjs` |
| UC-06-B 4 重要差異 | 需修改（G3） | 納入對客訊號；標示數值、方向、來源、風險、結論 | SUB `g3`；PAGE 15 |
| UC-06-B 5 重新作出結論 | 已符合 | | SUB `b_e02` |
| UC-06-B-E01 私密資料 | 缺（G4） | 共用研究擋下證號、手機、信箱與會員識別碼，只指出位置與種類，不重述內容；格式規則由主機替換，畫面列出規則版本並標示待核定 | SUB `g4`；PAGE 16 |
| UC-06-B-E02 基底過舊 | 已符合 | | SUB `b_e02` |
| UC-06-C 1–4 退修與重驗 | 缺（G5、G6） | 逐項問題、逐項回覆、原提出職務確認 | SUB `g5`、`g6`、`c_n01`；PAGE 3、4 |
| UC-06-C 5 不採用 | 缺（G8） | 不可復原的終態，顯示理由、影響與停止的版本；主管與受派分析師皆經單一 `M05` `_actions`／`act` `decline` 路徑同步結束決策案；與送簽互斥，先完成者成立 | SUB `g8`、`c_e02`、`step5_direct_http_decline`；LOCK；PAGE 7 |
| UC-06-C-E01 補回內容無關 | 需修改 | 再次退回同一問題，不另開問題或案件 | SUB `c_e01`；PAGE 5 |
| UC-06-C-E02 決策失效 | 需修改 | 同 C-5。主管與承辦分析師不採用後兩案同步終止為 `declined`／`next_step=closed`／不再催辦 | SUB `g7`、`c_e02`、`step5_direct_http_decline` |
| UC-06-D 1–2 變更提示與比較 | 需修改（G9） | 列出變動欄位與本文差異；新版來源由原分析師在互相連結的案件接續；決策換版留在原案 | SUB `g9`；E2E `uc06_d_an_adopted`；PAGE 6、12 |
| UC-06-D 3 改派 | 需修改（G11） | 只列可接手者；衝突者拒絕 | SUB `g10`、`g11`；PAGE 8 |
| UC-06-D 4 接手確認 | 缺（G10） | 確認確切版本後才能繼續；舊覆核保留供參考 | SUB `g10`；PAGE 10、11 |
| UC-06-D-E01 無合格人員 | 缺（G11） | 顯示待合格人員，不簽署也不交付 | SUB `g11`、`d_e01`；PAGE 9 |
| UC-07-A 1 整包預覽 | 缺 | 報告全文、決策、對客訊息、三類附件與簽署方式 | E2E `uc07_a_n01`；SIGN 1 |
| UC-07-A 2 本人確認 | 已符合（DEV-7 至 DEV-16） | 加上整包預覽為必要條件 | QUAL 全部；SIGN 4 |
| UC-06-D／07-A、D 回呼中本人新衝突 | 需修改，資格查驗期間本人揭露未納入最後判斷 | 證據讀取後依原請求本人重新查 People，單筆、批次與原事件重驗均隔離 | 第十二輪 `late_signer_conflict` |
| UC-07-A 3–4 自動發布與可讀 | 需修改：後端已有，沒有畫面 | S07.2 分列簽署、可讀、交付三件事實 | E2E `uc07_a_n01`；SIGN 53 |
| UC-07-A-E01 簽前版本改變 | 需修改 | 列出原因與處理人，舊確認失效 | E2E `uc07_a_e01`；SIGN 2 |
| UC-07-B 1–3 待查、查原筆、分流 | 需修改：未知的請求無法得到確定結果 | 查詢原筆並記錄每次結果；確認未成立才回可重試 | E2E `uc07_b_n01`；SIGN 51；PG |
| UC-07-B 建立中與回覆遺失時跨報告重用鍵 | 需修改，第二份可建立 | 預約原子綁鍵，異文拒絕，同文查原筆或重播，異鍵可獨立送另一份 | 第十二輪 `signature_key_reservation`，PG 重啟待驗 |
| UC-07-B 建立途中收到成功回呼、簽章檔暫不可讀 | 需修改，成功事實未保留，之後可能重簽 | 保留原事件待核對，只由建立結果或原筆查詢綁定。互相矛盾時隔離，單筆與批次都不可重簽 | E2E `review_early_success`、`review_evidence_outage`、`repair_original_callback` |
| UC-07-B 建立仍在進行時查無 | 需修改，逾五分鐘的查無會開放重簽 | 建立未結束前一律維持待查，結束後重新查原筆 | E2E `query_during_creation` |
| UC-07-B S07.2 與恢復工作台交錯查原 | 需修改，兩入口各自記錄，互不知情 | 都經 M07 `query_original` 寫入同一份事實，寫入前重核職務 | E2E `review_recovery_lookup`；`test_ux5_signature_recovery_lock.py` |
| UC-07-B/D 供應商或資格服務逾時、連線中斷 | 需修改，原始例外變成 500，批次其餘項目不送 | 轉成待查或暫停的 503，已確認的其餘項目照常送出。到期 worker 略過該筆續查下一筆 | E2E `review_transport_timeout`、`review_qualification_disconnect`；`test_m07_contract_worker_http.py` `skips_requests_when` |
| UC-07-D 批次收據重播 | 需修改，重播會變成最新狀態，新簽資格中斷時無法重播 | 同鍵同文回原收據，異文 409，最新狀態只走查詢 | E2E `review_batch_receipt` |
| UC-07-B 4 重新確認 | 需修改 | 回 S07.1 重讀整包，保留失敗紀錄；S07.2 只供查看，不能勾選或簽署 | E2E `only_a_confirmed_failure`；SIGN 52、58 至 63 |
| UC-07-B-E01 摘要不符 | 需修改：已隔離，沒有畫面 | 顯示核驗不符與處理人，不提供改為成功的操作 | E2E `uc07_b_e01`；SIGN 55 |
| UC-07-C 1–2 阻塞與階段 | 缺 | 原件、發布件、連結、受眾授權分列，並指出原因與處理人 | E2E `uc07_c_n01`；SIGN 54 |
| UC-07-C 3–4 修復後恢復 | 缺：修復後不會補發 | 以原簽署包自動發布一次。建單前依賴中斷重試原事件，送前重試原工作，重新讀取快照與摘要。五次失敗後由主管重驗原件 | E2E `uc07_c_n01`、`retry_readability`、`dispatch_dependency_retry`、`dispatch_definitive_denial`；`test_ux5_dispatch_retry.py` |
| UC-07-C-E01 須改內容 | 已符合 | 補驗證：舊依賴修復後也不恢復 | E2E `uc07_c_e01` |
| UC-07-D 1–4 批次 | 缺 | 逐項檢視、選取、排除並註明理由；固定清單；各項獨立簽署；批次只認自己送出的請求；首次收到、查回與每個重新讀取入口都一起更新單筆、版本與原批次 | E2E `uc07_d_n01`、`uc07_d_a_batch_never_takes`、`uc07_d_a_timed_out_item`、`uc07_d_an_answered_item`；SIGN 6、8 至 48、50、79 至 90；PG |
| UC-07-D-E01 其中一項改變 | 缺 | 整批不送出，只有變動項失去確認 | E2E `uc07_d_n01`；SIGN 7 |
| W05 共同閱讀（BUS-20-02） | 缺：M07 沒有可供 M09 查核的授權 | 覆核前載明來源再散布授權，隨簽署包簽署；撤簽即失效；會員專屬不可開放 | E2E `shared_reading`；PG |

測試檔縮寫：

- **E2E**：`qa/test_ux_v5_research.py`
- **SUB**：`tests/modules/research/test_ux5_review_subflow_behavior.py`，`g1` 至 `g11` 沿用 DEV-17 的缺口編號
- **PAGE**：`tests/modules/research/ux5-research-page.test.mjs`，數字為檔內順序
- **SIGN**：`tests/modules/report_signature/ux5-signing-outcome.test.mjs`，數字為檔內順序
- **QUAL**：`tests/modules/report_signature/ux5-sign-screen-qualification.test.mjs`
- **PG**：`tests/modules/report_signature/test_ux5_postgres_recovery.py`
- **1440**：`apps/admin/tests/research-layout.test.mjs`
- **LOCK**：`tests/modules/research/test_ux5_lock_order.py`

## 畫面狀態差異

| 畫面 | 狀態 | 修改前 | 本卡處理 | 證據 |
| --- | --- | --- | --- | --- |
| S06.1 | 原稿可用 | 需修改，上傳與採用並列 | 採用為主動作，編修區收合並標示選用 | PAGE 2；1440 |
| S06.1 | 來源不足 | 缺 | 列出未解問題與回覆欄 | PAGE 3、14 |
| S06.1 | 需第二覆核 | 需修改 | 指出缺哪一種覆核 | PAGE 1；SUB |
| S06.1 | 版本被更新 | 需修改，覆核意見會遺失 | 保留意見與問題，比較後重新選擇結果 | PAGE 6 |
| S06.1 | 資格／衝突阻擋 | 缺 | 本人看到原因，他人只看到需要改派 | PAGE 8、9、22 |
| S06.2 | 檔案解析失敗、基底版本過舊、無實質變更 | 已符合 | | `ux5-upload-recovery.test.mjs` |
| S06.2 | 私密資料範圍不符 | 缺 | 指出檔案行號與資料種類，保留摘要 | PAGE 16 |
| S07.1 | 準備簽署 | 需修改 | 整包預覽後才能確認 | SIGN 1；1440 |
| S07.1 | 本人驗證失敗 | 已符合 | 重新查詢時保留已選批次 | QUAL |
| S07.1 | 版本已變更 | 已符合 | 批次項目另標示變動項 | QUAL；SIGN 7 |
| S07.1 | 資格／必要覆核不足 | 需修改 | 逐項列缺項與處理人，沒有勾選可略過 | SIGN 2、3 |
| S07.2 | 簽署成功 | 缺 | 保留簽署證據，分列報告可讀與交付。accepted、sent 均為交付中，delivered 才是送達 | SIGN 53、72 至 76；E2E `_check_receipts` |
| S07.2 | 簽署未知 | 缺 | 只查原筆，禁止重簽 | E2E `uc07_b_n01_a_lost_answer`；SIGN 51 |
| S07.2 | 明確失敗／取消 | 缺 | 歷史唯讀，確認失敗後回 S07.1 | E2E `only_a_confirmed_failure`；SIGN 52、58 至 63 |
| S07.2 | 發布阻塞 | 缺 | 已簽未可讀等待依據。無人工發布按鈕。送前重驗達上限後，即使原件恢復可讀也顯示交付失敗，待主管處理 | E2E `revision_restore_reading`；`test_exhausted_preflight_is_visible_and_only_original_can_be_redriven`；SIGN 54、77、78 |

共用狀態：S06.1 掛上他人已修改、退回問題、終態與拒絕存取；S07.2 掛上載入中、載入失敗、需要授權、外部處理中與結果未知。

## 完成條件對應

| 條件 | 證據 |
| --- | --- |
| 原稿未改仍可簽署 | E2E `uc06_a_n01`：簽署的全文與 Pantheon 原稿相同，下載紀錄 0 筆 |
| 產生可比較的新草稿，完整留存舊版本 | SUB `b_e02`、`g3` |
| 退修有具體可解除條件 | SUB `g5`、`c_e01` |
| 不採用不被永遠催辦 | SUB `g8`、`c_e02`、`step5_direct_http_decline`：研究主管與受派分析師不採用後，研究案與決策案皆同步為終態（`declined`／`next_step=closed`／`allowed_actions=[]`） |
| 由具資格且無未解衝突的人確認，未完成前無對客訊號 | SUB `g10`、`g11`、`d_n01` |
| 簽署證據、正式報告與建議唯一可追溯 | E2E `uc07_a_n01` 逐一比對四個識別碼 |
| 不因逾時重複簽署或錯誤發布 | E2E `uc07_b_n01`：請求 1、簽章 1、發布 1 |
| 同內容不要求重簽，只有可讀版本支援交付 | E2E `uc07_c_n01`、`uc07_c_e01` |
| 一次操作覆蓋明確批次，不預先授權未來輸出 | E2E `uc07_d_n01`、`uc07_d_a_batch_never_takes`：另行送出的簽署不會算進本批 |

## 接手與分支

- 送審候選依序為 `36d84557`（PR #609）、`3a8a7664`、`a8756912`、`ae1e002d`、`0606ab59`、`a28486e3`（PR #656，`antigravity/ux5-research`）。
- 原 `antigravity-ux5-research` 工作樹已移除，前任程序因額度用盡退出，`a28486e3` 之後沒有提交或未提交修改。
- `claude/ux5-research` 是 `a28486e3` 的祖先，已快轉至該提交再接續，沒有重設或改寫歷史。新候選由 PR #609 承接，PR #656 與舊候選的失敗紀錄保留。

三次退修逐項狀態：

| 候選 | 退修重點 | 現況 |
| --- | --- | --- |
| `ae1e002d` | 改派後 M05 仍認舊承辦人；M06 已結案但決策案未停 | 已修，本輪重跑通過（SUB `reassigned_analyst` 三例、`not_adopt_recovers`） |
| `0606ab59` | 會員案 503 後無法補結案；待查時決策頁仍可不採用 | 已修，本輪重跑通過（SUB `member_not_adopt_recovers`、`decision_decline_blocked`） |
| `a28486e3` | M05 與 M07 反向取鎖 | 本輪修正，見下方對照表與 LOCK |

## 限制與待核定

- **第二覆核的適用條件**（BIZ-RES-01）未核定。目前每份報告都要專業與法遵覆核，畫面標示待核定。
- **正式簽署方法**（BIZ-SIG-01）未核定。畫面顯示實際使用的供應商程序，並註明不代表 CA 數位簽章效力。代理不得代簽或行使發布權限。
- **私密資料偵測門檻**未核定。預設規則 `synthetic-format-1` 是格式比對，只涵蓋證號、手機、信箱與已知會員識別碼，不能取代人工去識別。研究聯絡信箱也會被擋。
- **整合事故復原與會員簽署查核**的反向取鎖已修正，但只在合成組裝驗證，未涵蓋 PostgreSQL 與正式供應商的網路查詢，見 `decision-decline-contract.md`。
- **重要變更標示是關鍵字提示**，圖表與表格仍須人工對照。
- **簽章供應商查原筆**需要供應商支援以報告版本查詢。不支援時會一直顯示未知，等待供應商回呼。
- **研究營運不是系統角色**。負責對象標為研究營運的問題，由承辦分析師登錄補回結果。
- 工作頁與跨模組讀取只在合成環境組裝。正式環境需要資料管理者提供持久的證據目錄與命令回執。取鎖順序也由合成組裝保證，PostgreSQL 主機須自行提供 `ResearchState.hold`，條件列在 `decision-decline-contract.md`。

## 交付品質對照表（AI_COLLABORATION_GUIDE §0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| PR #609 `contracts-and-documentation` 失敗（會員專屬報告送簽後簽署人仍可讀版本） | `apps/api/src/modules/research/service.py`、`signing.py`、`apps/api/src/modules/report_signature/signing.py`、`SignWorkspace.tsx`（修正於 `ee51c83e`） | PR #609 `36d84557` run `51941099715` job `160591625824`：`tests/e2e/ux4_uat` 2 failed（`test_manual_preserves_replay_scenarios`、`test_revocation_after_lookup`） → `bbb7228b` 通過 | `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux4_uat --tb=short`（exit 0，42 passed, 77 subtests passed，`bbb7228b`） | PR #609 舊候選失敗紀錄保留不覆寫；新候選待 hosted CI 重跑 |
| PR #609 `ux5-uat` 失敗（1440×900 / 1280×800 版面案例假 readiness 缺 `M06`） | `apps/admin/tests/research-layout.test.mjs`（修正於 `7514cdd8`） | PR #609 `36d84557` run `51941099715` job `160591625770`：`not ok 169` / `not ok 170` 失敗 → 測試夾具補 `M06` | `npm run build --prefix apps/admin`（exit 0）；`node --test --test-concurrency=1 ... apps/admin/tests/research-layout.test.mjs`（exit 0，2 skipped `# needs hosted Chrome`，`bbb7228b`） | 本 VM 禁跑 Playwright/Chrome，兩寬度真 Chrome 畫面待新候選 hosted CI `ux5-uat` 實跑 |
| 撤回／過期決策來源仍可讀研究工作頁與附件 | `apps/api/src/modules/research/service.py` `_case_scope`；回歸測試於 `tests/modules/research/test_ux5_review_subflow_behavior.py`（修正於 `e4196b60`） | 原條件 `origin.terminal or case.status == "rejected"` 放行撤回／過期來源 → 僅 `declined` 保留歷史可讀，`source_withdrawn`／`source_expired` 一律 404 | `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/research --tb=short`（exit 0，34 passed）；`tests/modules/decision`（exit 0，169 passed，`bbb7228b`） | 無 |
| 單一路徑收斂（無雙路徑） | `d802523f`：`apps/api/src/modules/research/artifacts.py` `compare` 單一路徑納入 `channel_texts`（`part: "signal" \| "report"`）；`8a47cef3`：`/signing-batches/by-request/{request_key}` 取代無鍵 `GET /signing-batches` | `b5c77790` 端點可達性失敗 → `8a47cef3` 通過；`bbb7228b` 契約與端點皆通過 | `validate_contracts.py`（exit 0，335 ops / 647 schemas / 76 events）；`qa/test_synthetic_identities.py` 等 QA 套件（exit 0，62 passed，`bbb7228b`） | 無 |
| `operational_acceptance_sha`、`ux_v5_acceptance_report` | 須在合併後以實際 merge SHA 驗收 | 尚未執行 | 尚未執行 | 待 Codex 獨審、新候選 hosted CI 全數通過、合併後與 Windows 驗收環境補齊 |
| PR #656 項 `1①`（UC-07-A-E01 舊版仍可簽署／送簽後改版回呼仍成立） | `apps/api/src/modules/report_signature/service.py`（`_signable_version`、`receive_analyst_signature`）；`signing.py`（`signature_status` `can_retry`）；回歸測試 `qa/test_ux_v5_research.py` | `3a8a7664`：`test_uc07_a_e01_a_newer_version_stops_the_old_confirmation` 回 `202`（預期 `409 newer_version`）；`test_uc07_a_e01_a_newer_version_after_submit_quarantines_callback` 回 `'accepted'`（預期 `'quarantined'`） → 修正後兩者與批次 `signing_batch_changed` 皆阻擋，零新簽署／發布 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py qa/test_ux_v4_research.py`（exit 0，除下方測試夾具碰撞外 30 passed） | hosted CI 與真實瀏覽器待補 |
| PR #656 項 `1②`（UC-07-C-E01 實質改版後原未發布依賴仍補發） | `apps/api/src/modules/research/signing.py`（`replaced_package`、`_reading`、`_outcome_blocker`）；`apps/api/src/longhao_platform/synthetic_projections.py`（`recover_signed_publications`）；回歸測試 `qa/test_ux_v5_research.py` | `3a8a7664`：`test_uc07_c_e01_changed_content_needs_its_own_signature_and_the_old_basis_never_returns` 在 `stage=review_required` 清故障並 tick 後 `(1, 1, 1)`（預期 `(1, 1, 0)`） → 修正後立即 `blocked`（`package_replaced`）且 `(1, 1, 0)`；新增 `test_uc07_c_published_history_stays_readable_after_subsequent_draft` 保留已發布歷史可讀 | 同上 `qa/test_ux_v5_research.py`（exit 0）；`tests/modules/research`（exit 0，34 passed） | hosted CI 與真實瀏覽器待補 |
| PR #656 項 `2`（UC-06-D 凍結後改派未接手確認仍可簽署且 UI 連去簽署） | `apps/api/src/modules/research/service.py`（`signing_stop` 移除 `signing or`）；`apps/admin/src/features/research/ResearchPanels.tsx`（`ConfirmContent` 擋 `signing.blocker \|\| value.takeover?.required`）；回歸測試 `qa/test_ux_v5_research.py`、`tests/modules/research/ux5-research-page.test.mjs` | `3a8a7664`：後端 `test_uc06_d_reassignment_after_freeze_blocks_signing_until_takeover_confirmed` 之 `signing-package.blockers` 為 `[]`；前端 `UC-06-D ready_to_sign hides the signing link until takeover is confirmed` 仍渲染「前往簽署」 → 修正後單筆、批次、`people/work-items` 與 UI 皆阻擋，接手確認後恢復可簽 | `qa/test_ux_v5_research.py`（通過）；`node --test --test-concurrency=1 tests/modules/research/ux5-research-page.test.mjs ...`（exit 0，104 passed / 0 failed / 2 skipped Chrome） | 本 VM 禁跑 Playwright/Chrome |
| PR #656 項 `3`（UC-07-D 會員版送簽後從同正文模型版 `/signing-candidates` 仍可見） | `apps/api/src/modules/report_signature/signing.py`（`SigningDesk.candidates` 逐列先驗 `get_report_version`）；回歸測試 `qa/test_ux_v5_research.py` | `3a8a7664`：`test_member_research_is_private_from_download_to_signature` 於送簽後仍從模型版候選清單回傳會員版 ID 與正文 → 修正後送前可見、送後／簽後隱藏、明確失敗重開後可見、本人結果可查 | `qa/test_ux_v5_research.py::test_member_research_is_private_from_download_to_signature`（修測試碰撞後 exit 0，1 passed，16.99s） | hosted CI 待補 |
| PR #656 項 `4A`（UC-07-B-E01 摘要／核驗不符可立即重簽發布） | `apps/api/src/modules/report_signature/service.py`（`quarantine(..., *, isolate=True)` 保留 UC-21-B 離職／資格失效 `isolate=False`）；`signing.py`（`signature_status` 移除 `mismatch` 之 `can_retry`、`_attempt` 僅於 `manual_review_flagged_at is not None` 顯示 `mismatch`）；更新 `test_m07_uat.py`、`test_m07_security_automation.py`、`test_ux5_review_subflow_behavior.py`；PG 測試 `test_ux5_postgres_recovery.py` | `3a8a7664`：`test_uc07_b_e01_a_success_for_other_content_is_isolated` 之 `can_retry` 為 `True`（預期 `False`） → 修正後 `signature_pending`、`mismatch`、`can_retry=False`、`can_query=False`，單筆／批次／`people/work-items` 全擋；同時驗證 `tests/modules/people/test_ux5_subflow_behavior.py::test_departure_during_signing_hands_over_open_work_and_keeps_signed_history` 通過 | 針對性回歸（exit 0）：`test_departure_during_signing_hands_over_open_work_and_keeps_signed_history`（1 passed）、`test_uc07_b_e01_*`（2 passed）、`test_uat_m07_009_*` + PG `test_contradictory_query_and_quarantined_mismatch_survive_restart`（2 passed） | 完整 PG16 CI 待補 |
| PR #656 項 `4B`（UC-07-B-E01 同一筆 `verified→established→failed` 矛盾回執覆蓋成可重試失敗） | `apps/api/src/modules/report_signature/signing.py`（新增 `contradicted()`、`query_original` 保留矛盾並設 `manual_review_flagged_at` 與 `provider_receipt_conflict`、`_attempt` 輸出 `result="conflict"`）；`research/signing.py`（`_outcome_blocker`）；`SigningOutcome.tsx`（`query_conflict`） | `3a8a7664`：`test_uc07_b_e01_contradictory_provider_receipts_stay_isolated` 第二次 `ask` 回 `'failed'`（預期 `'unknown'`） → 修正後保留兩筆回執（`['established', 'conflict']`）、`state='mismatch'`、`can_retry=False`、`can_query=False`、後續回呼 `quarantined` 且跨 PG 重啟一致 | 同上針對性回歸（exit 0）；`test_contradictory_query_and_quarantined_mismatch_survive_restart`（通過） | 完整 PG16 CI 待補 |
| PR #656 項 `5`（UC-07-B 第二筆逾時查錯原筆且共用 `provider_ref`） | `apps/api/src/modules/report_signature/ports.py`（`create_session`/`find_session` 改綁 `signature_request_id`）；`service.py`（`inspect.signature` 傳遞 `signature_request_id`）；`signing.py`（`query_original`/`_ask_provider` 檢查 `known_refs`/`used_refs` 禁共用） | `3a8a7664`：`test_uc07_b_second_attempt_timeout_never_reuses_first_attempt_result` 第二次 `ask` 回 `'cancelled'`（預期 `'not_found'`） → 修正後第二筆回 `'not_found'` 且 `provider_ref=None`，第三筆 `lost_response` 獨立產生新 `provider_ref` | `qa/test_ux_v5_research.py`（通過）；`tests/modules/report_signature/test_ux5_postgres_recovery.py` 補 `_Provider.create_session` 參數後 2 項 PG 測試通過（exit 0） | 外部簽章供應商契約測試待接線 |
| PR #656 項 `6①`（UC-07-D `BatchList` 未顯示副件實際閱讀範圍與具體方向） | `api/build_contracts.py`、`api/openapi.yaml`（`SigningCandidateList` 補 `recommendation_actions`）；`report_signature/service.py`、`signing.py`、`research/http.py`；`types.ts`、`SigningPackage.tsx`（逐項渲染具體方向與實際閱讀範圍／再散布授權） | `3a8a7664`：`UC-07-D batch preview shows each item's own reading scope and direction` 未含 `開放有效會員共同閱讀.*SYN-REDISTRIBUTION-01` → 修正後逐項顯示具體方向與實際閱讀範圍 | `build_contracts.py`、`validate_contracts.py`（exit 0，335 ops / 647 schemas / 76 events）；`node --test --test-concurrency=1 ...`（exit 0，104 passed / 0 failed / 2 skipped） | 本 VM 禁跑 Playwright/Chrome |
| PR #656 項 `6②`（UC-07-D 只留主件時走單筆 `/signature` 丟失 `exclusions`） | `apps/admin/src/features/report_signature/SignWorkspace.tsx`（改 `if (preview?.others.length)`） | `3a8a7664`：`UC-07-D keeps exclusions when only the main item is confirmed` 送往 `/report-versions/.../signature` → 修正後送往 `/signing-batches` 並完整保存 `exclusions: [{ reason_code: "insufficient_data" }]` | `node --test --test-concurrency=1 ...`（exit 0，104 passed / 0 failed / 2 skipped） | 本 VM 禁跑 Playwright/Chrome |
| PR #656 項 `6③`（UC-07-D 主件已 `signature_pending` 時重載消失「查詢原批次」） | `apps/admin/src/features/report_signature/SignWorkspace.tsx`（在 `sent` 畫面保留 `lostBatch` 提示與「查詢原批次」按鈕） | `3a8a7664`：`a lost batch reply survives a reload and is looked up by its original key` 找不到「查詢原批次」按鈕 → 修正後保留 `sessionStorage`、依原鍵查回全批且不重送 | `node --test --test-concurrency=1 ...`（exit 0，104 passed / 0 failed / 2 skipped） | 本 VM 禁跑 Playwright/Chrome |
| PR #656 項 `7`（UC-06-C 步驟 5 分析師不採用後決策案未同步結案） | `apps/api/src/modules/decision/service.py`（單一 `_actions` 與 `act` 路徑放行 `handed_off` 且 `assigned_analyst_id == actor` 之 `decline`，不另建第二條結案路徑）；`apps/api/src/modules/research/service.py`（`_stop_decision` 統一經 `inbox.act` 結案）；測試 `tests/modules/research/test_ux5_review_subflow_behavior.py`（`test_uc06_c_e02_*`、`test_uc06_c_step5_direct_http_decline_on_handed_off_decision`、`test_expired_decision_source_closes_reads_even_after_analyst_not_adopt`） | 修前（`a8756912`）：`POST /not-adopt` 201、`stage=closed`、`closure.decision_state=awaiting_supervisor`、決策 `state=handed_off`、`next_step=continue_research`、`analyst_allowed_actions=["query_source"]`、`decline_timeline_count=0`，直打 `POST /decision-cases/{id}/actions` `decline` 回 `409 DECISION_ACTION_UNAVAILABLE` → 修後：同步結案 `declined`／`next_step=closed`／`allowed_actions=[]`、同鍵重送回同一結果、舊版 412、非負責人 403、業務 403、未接手／未派案 409、結案後不可再凍結／發布且保留原稿歷史與稽核；`qa/test_ux_v5_decision.py` 斷言未改全數通過 | `tests/modules/research`（exit 0，36 passed）；`qa/test_ux_v5_decision.py`（exit 0，53 passed）；`tests/modules/decision`（exit 0，169 passed，含 PG160002 20 cases） | 本機合成身分，外部簽署方法維持 TBD |
| S07.1 簽署前預覽診斷測試 `tests/diagnostics/ux5-sign-screen-preview.test.mjs` | 僅更新 `mount` 內假 HTTP 處理器補上 `/signing-package`、`/signing-candidates`、`/signing-outcome` 與 `/operations/recovery`；**零斷言放寬**（舊版本阻擋、確切文件與本人確認斷言全數保留） | 修前：2 passed / 13 failed（假伺服器不認得新增 GET） → 修後：15 passed / 0 failed | `node --test --test-concurrency=1 tests/diagnostics/ux5-sign-screen-preview.test.mjs`（exit 0，15 passed, 0 failed） | 本 VM 禁跑真實 Chrome |
| UX4-UAT `UC-06.entry`（`45780a12`：覆核清單顯示非本人受派案件） | `api/build_contracts.py`、`api/openapi.yaml`（`list_review_cases` 新增選用 query `assigned_to_me`）；`apps/api/src/modules/agora_review/http.py`（`_bool_query`）；`service.py`（`assigned_to_me` 只回本人受派，且未篩選時 `plain_analyst` 隱藏他人受派、保留未指派以相容 `work_items`／`qa/test_ux_v5_workbench_assignment.py`）；`apps/admin/src/features/agora_review/api.ts`、`apps/admin/src/screens/research.tsx`（`ReviewQueueScreen`）；測試 `tests/modules/agora_review/test_uat.py`（含 PG 重放）、`tests/modules/research/ux5-research-screens.test.mjs` | 修前（`45780a12`）：`/reviews` 顯示 17 筆含 13 筆非本人受派 → 修後：一般分析師開 `/reviews` 送 `assigned_to_me=true` 僅見本人受派案件，後端亦隱藏他人受派；覆核員仍見全租戶案件；非法布林值回 422 | `tests/modules/agora_review`（exit 0，158 passed，含 PG 重放）；`qa/test_ux_v5_workbench_assignment.py`（exit 0，13 passed）；Node `ux5-research-screens.test.mjs`（exit 0，2 passed） | 真實 Windows Edge 複驗待合併後 hosted 執行 |
| UX4-UAT `UC-06.recovered`（`45780a12`：`ReportVersionsScreen.freeze` 送出 `required_review_ids: []` 回 422） | `api/build_contracts.py`、`api/openapi.yaml`（`SigningPackage.reviews[]` 補 `id`）；`apps/api/src/modules/research/signing.py`（輸出 `row.id`）；`apps/admin/src/features/report_signature/types.ts`；`apps/admin/src/screens/research.tsx`（`ReportVersionsScreen.freeze` 在 `required_review_ids` 為空時讀 `/signing-package` 取各覆核類型最新核准 ID，若無核准紀錄則顯示錯誤並阻擋 POST）；測試 `test_uc06_recovered_signing_package_exposes_review_ids_for_freeze`、`ux5-research-screens.test.mjs` | 修前（`45780a12`）：雙覆核核准後點「凍結此版本」送 `required_review_ids: []` 回 422 → 修後：送出各類最新核准 ID 成功凍結為 `ready_to_sign`；無核准時 0 POST 並提示錯誤 | `tests/modules/research`（exit 0，36 passed）；Node `ux5-research-screens.test.mjs`（exit 0，2 passed） | 真實 Windows Edge 複驗待合併後 hosted 執行 |
| PR #656 項 `7` 延伸（`ae1e002d`：UC-06-D 改派後 M05/M06 受派人未同步，及 `not-adopt` 吞掉 M05 `PlatformError` 留下半結案回執） | `apps/api/src/modules/decision/service.py`（新增 `next_step_for`、`bind_current_assignee`、`_current_assignee`，統一 `list_cases`、`_view`、`act`、`_actions` 與 `summary` 採用現行受派人，並在 `handed_off` 轉 `declined` 時寫回現行 `assigned_analyst_id`）；`apps/api/src/longhao_platform/http.py`（組裝時將 M06 即時受派人唯讀查詢綁定至 `runtime.decision_inbox`）；`apps/api/src/modules/research/service.py`（`step` 先執行 `_stop_decision` 不再吞掉 `PlatformError`、改以確定性 `asset_id` 支援同鍵續跑 `_can_resume_not_adopt`，且不再快取半結案 `201`）；測試 `tests/modules/research/test_ux5_review_subflow_behavior.py`（新增 4 案例；更新 `test_expired_decision_source_closes_reads_even_after_analyst_not_adopt` 直接以 M06-only `not_adopted` 驗 `source_expired` → 404） | 修前（`ae1e002d`，4/4 FAIL）：無草稿改派後 M05 `assigned_analyst_id` 仍為舊人 `7f5577ea-...`；有草稿改派後舊人 `allowed_actions` 仍含 `decline`；直打 M05 舊人仍列 `['decline']`；M05 競爭回 `412` 被吞掉而回 `201`（無 `code`） → 修後：兩種情境改派後舊人不可 `decline`（409/403）、新人為現行受派人且可雙案同步結案為 `declined`/`closed`/`[]`、同鍵重送 `Idempotency-Replayed: true`、版本競爭回 `412`／併發 `[201, 412]`、M06 暫時 `503` 後同鍵續跑補結案、M05/M06 稽核各 1 筆、零簽署／零發布，並保留主管權限與未派案限制 | `tests/modules/research`（39 passed + 修正 Sub-case B 斷言後單跑 1 passed = 40/40）；`qa/test_ux_v5_research.py qa/test_ux_v4_research.py qa/test_ux_v5_decision.py qa/test_ux_v5_workbench_assignment.py`（exit 0，97 passed）；`tests/modules/agora_review`（exit 0，158 passed）；`tests/modules/decision`（exit 0，169 passed，含 PG160002 20 cases）；Node 5 套件（exit 0，121 passed）；`validate_contracts` / `validate_docs` / `validate_sql` / `main --check` / `git diff --check b6992408 HEAD` 全 exit 0 | 本機合成身分；hosted CI、真實 Chrome、完整 PG16 CI、外部簽署與合併後 `operational_acceptance_sha` / `ux_v5_acceptance_report` 待補 |
| PR #656 項 `7` 延伸第二輪（`0606ab59`：① 會員案 `not-adopt` 在 M05 `declined` 後 M06 暫時 `503` 無法同鍵續跑；② 簽署待查／已簽時決策入口仍放行 `decline`） | `apps/api/src/modules/research/service.py`（`_scope`/`_case_scope` 支援選用 `not_adopt_resume` 參數、新增 `_member_not_adopt_raw` 僅針對有權原命令且活體 `authorize_research`＋`check_current_source`＋M05 回執 fingerprint 吻合時放行續跑與重播，不放寬一般歷史讀取；`_can_resume_not_adopt` 核對 M05 回執 fingerprint；新增 `_version_states` 統一納入 `signature_id is not None` 之 `"signed"` 並於 `_case_actions`/`_refusal` 共用）；`apps/api/src/modules/decision/service.py`（`DecisionInbox` 新增 `decline_blocker`/`bind_decline_blocker`/`_decline_block`，統一 `_view`/`act`/`_actions` 阻擋 `signature_pending`/`signed` 之 `decline`，含衝突分支與受派人分支，並保留原因訊息）；`apps/api/src/longhao_platform/http.py`（組裝時綁定 M07 唯讀查詢 `_research_decline_block`）；測試 `tests/modules/research/test_ux5_review_subflow_behavior.py`（新增 2 條回歸測試） | 修前（`0606ab59`，2/2 FAIL）：① `test_uc06_c_member_not_adopt_recovers_after_m06_failure_with_strict_isolation` 在 `r_diff_body` 回 `404 RESEARCH_SOURCE_NOT_FOUND`（且如 Codex2 重現，同人同鍵同理由重送亦因 `decision/research_port.py:55-58` 對 `declined` 回 `None` 而回 `404`）；② `test_uc06_c_decision_decline_blocked_when_signature_pending_or_signed_and_allowed_unsigned` 在 `signature_pending` 時 `analyst` `GET /decision-cases/{id}` `allowed_actions` 為 `['query_source', 'decline']` → 修後：① 會員案僅有權原命令可續跑至 `rejected`、兩邊各 1 筆稽核並可重播，一般讀取、不同人、不同鍵與撤權皆維持 `404`，同鍵不同理由回 `409`；② 待查／已簽（含簽後新草稿）主管與分析師皆無 `decline` 且直打回 `409 DECISION_ACTION_UNAVAILABLE`，待查原筆查詢與回呼可完成簽署發布，未簽（凍結待送及確認失敗退回 `ready_to_sign`）皆可正常 `decline` | 針對性 6 條（exit 0，6 passed / 25 deselected / 1 warning，67.88s）；`tests/modules/research`（exit 0，42 passed / 1 warning，751.58s）；`qa/test_ux_v5_research.py qa/test_ux_v4_research.py qa/test_ux_v5_decision.py qa/test_ux_v5_workbench_assignment.py`（exit 0，97 passed / 1 warning，1324.31s）；`tests/modules/decision -k "not postgres"`（exit 0，128 passed / 41 deselected / 1 warning，1403.25s）；Node 5 套件（exit 0，121 passed）；`validate_contracts` / `validate_docs` / `validate_sql` / `main --check` / `git diff --check b6992408 HEAD` 全 exit 0；`write_scopes` 66 檔 0 越界 | 本輪未重跑 `tests/modules/decision` 之 41 條 PG 案例（已用 `-k "not postgres"` 排除）；本機合成身分；hosted CI、真實 Chrome、完整 PG16 CI、外部簽署供應商與合併後 `operational_acceptance_sha` / `ux_v5_acceptance_report` 待補 |
| `a28486e3` 退修：M05 與 M07 反向取鎖，讀取並行逾時 | `decision/service.py` `list_cases`、`get_case`、`act`、`ResearchState`；`decision/research_port.py` `hold_research`、`WorldResearchState`；`longhao_platform/http.py` 移除兩個綁定函式，只留一處組裝 | `a28486e3`：Barrier 交錯下，會員簽署包讀取對單案、會員與模型送簽對單案共 3 例 `TimeoutError: M07 held while waiting for M05`。決策清單沒有逾時，但持有 M05 時取 M06，同樣違反順序 → 修正後 6 例兩筆皆成功，無反向取鎖 | LOCK `test_decision_reads_do_not_block_the_signing_page` | 模型案的簽署包讀取在持有 M07 時不查 M05，沒有可交錯的點，故只測送簽 |
| 不採用與送簽互斥，兩種先後 | 同上；`research/service.py` `step` | 交錯點固定在「決策寫入前」與「簽署請求提交前」。先不採用：不採用成立，送簽回 404 或 409，請求 0、發布 0。先送簽：送簽 202，不採用回 409，M05、M06 稽核 0 筆，原簽署仍可完成 | LOCK `test_not_adopting_first_refuses_the_signature`、`test_signing_first_refuses_not_adopting`，各 4 例（模型／會員 × 決策頁／研究頁） | 無 |
| 本輪自查：沒有決策事件的研究，不採用與送簽可以同時成功 | `research/service.py` `step` | `a28486e3`：不採用 201、送簽 202 同時成立 → 修正後送簽 409，請求 0 | LOCK `test_research_without_a_decision_ends_or_signs_but_never_both` | 無 |
| 本輪自查：同類反向取鎖 | `decision/service.py` `act`（交接時持有 M05 又取事件轉送與 M08）；`research/service.py` `_create_version`、`set_publication_scope`（會員版持有 M07 又取事件轉送） | 以追蹤器記錄全部測試的「持有誰時取誰」：`a28486e3` 在研究與決策測試有 9 對取鎖構成迴圈 → 修正後同組測試 0 對 | LOCK `test_every_research_step_takes_the_modules_in_one_order`；追蹤結果見下方 | 追蹤只涵蓋測試走到的路徑；復原模組另有一組原有迴圈，見「限制」 |
| 本輪自查：G4 規則寫死，沒有標示待核定 | `research/artifacts.py` `PrivacyRules`；`research/service.py`；`api/build_contracts.py` `ResearchWorkbench.privacy_check`；`ResearchForms.tsx` | 修正前規則是模組常數，畫面沒有標示 → 主機可替換格式，畫面列出規則版本與「待核定」 | SUB `g4`；PAGE 15 | 正式門檻待去識別政策核定 |
| `161b0194` 退修 1：批次把同時另行送出的簽署當成本批結果（UC-07-D） | `report_signature/signing.py` `batch_request_id`、`request_batch`、`batch`；`service.py` `request_analyst_signature` 的 `reserve` | `161b0194`：另行簽署與另一批次兩種交錯都回 `[waiting, waiting]`，應為 `[waiting, not_sent]`；PG 同樣重現 → 修正後批次項目的請求編號由批次編號與項次決定，在 `reserve` 交易寫入，讀回只查這個編號 | E2E `uc07_d_a_batch_never_takes`（2 例）、`uc07_d_a_timed_out_item`；PG `test_batch_items_keep_their_own_request_after_a_restart` | 供應商為合成替身 |
| `161b0194` 退修 2：S07.2 重新載入後批次列仍停在等待（UC-07-D） | `SignWorkspace.tsx` `refreshBatch`、`showBatch`、`refresh`；`api.ts` `getSigningBatch` | `161b0194` 畫面加上新案例：5 failed、17 passed → 修正後 22 passed。重新載入結果、查詢原簽署、返回重試都以批次編號讀取，舊回應不覆蓋新結果，讀取失敗會註明並可重試 | SIGN 10 至 14，SIGN 10、11、13、14 都核對送出次數 | 本 VM 禁跑瀏覽器 |
| `79e92531` 退修：S07.2 同一筆簽署在單筆結果與批次列矛盾，三個恢復入口（UC-07-D） | `SignWorkspace.tsx` `refresh`、`outcomeRevision`、`BatchResult` 的 `onReload`；`SigningOutcome.tsx` `revision`、`onRefresh`、`query`。原因是單筆結果與批次各有自己的重新讀取，入口只接到其中一個 | 舊版重現：① 查詢原簽署回 409，單筆明確失敗、批次兩項處理中；② 錯誤面板「重新載入」，單筆已核驗、批次兩項處理中；③「重新載入批次」，批次 `[verified, failed]`、單筆處理中 → 修正後三者一致。`SigningOutcome` 不再自行重讀，S07.2 的入口都走同一個 `refresh`，明細見下方 | SIGN 15 至 23；E2E `uc07_d_an_answered_item`；複核者的記憶體重現由 exit 1（0 / 3）變為 exit 0（3 / 0） | 單筆與批次仍是兩次讀取，其中一個失敗時保留各自的錯誤與重試；本 VM 禁跑瀏覽器 |
| `2ceade3a` 退修：首次收到批次或查回遺失批次時，回呼已結案，批次仍停在舊回執且沒有提示；明確失敗直接出現 S07.1（UC-07-B、UC-07-D） | `SignWorkspace.tsx` `openBatch`、`refreshBatch`、`batchReading`、`confirmedDifference`、`sign`；`SigningOutcome.tsx` `onState`。原因是 `signBatch`、`findBatch` 先重讀頁面才換上新批次，重讀當下沒有批次編號或仍是舊編號 | 舊版重現：兩種入口在已核驗、明確失敗時，批次都是 `[處理中, 處理中]` → 修正後首屏為 `[已核驗, 明確失敗]`、`[明確失敗, 處理中]`，明確失敗先顯示結果與「返回簽署重試」，明細見下方 | SIGN 24 至 44；複核者的記憶體重現，兩種狀態各由 exit 1（0 / 2）變為 exit 0（2 / 0） | 只模擬 HTTP 與身分；本 VM 禁跑瀏覽器，未驗真實供應商 |
| `6b8c6a07` 退修：查詢資格後檢視先前簽署紀錄，歷史頁可以勾選並點擊確認簽署，但沒有送出也沒有提示（UC-07-B、UC-07-D） | `SignWorkspace.tsx` 的 `sent` 分支與「檢視先前簽署紀錄」；`SignatureConfirmation.tsx` `onConfirmSign`；`SigningOutcome.tsx`「返回簽署」。原因是歷史頁沿用 S07.1 的資格，並把空函式當成送簽函式傳入 | 舊版重現：`enabled=true`，POST 仍只有原批次 1 筆 → 修正後 `enabled=false`，沒有勾選欄，頁面說明原因，只能返回 S07.1 重新查詢並確認，明細見下方 | SIGN 53 至 59；複核者的記憶體重現由 exit 1（0 / 1）變為 exit 0（1 / 0） | 只模擬 HTTP 與身分；本 VM 禁跑瀏覽器，未驗真實供應商 |

## 驗證紀錄

PG 案例使用本機 `pgserver` 與正式 schema。簽章供應商、Pantheon 與 LegendFlow 都是合成替身。

### `6b8c6a07` 退修修復驗證（程式版本 `24632fe9`，測試版本 `ce500c0a`，基底 `origin/dev@b922c77e`）

`SignatureConfirmation` 沒有收到送簽函式時只供查看：不論資格為何，都沒有勾選欄，確認簽署停用並說明原因。S07.2 不再傳入送簽函式。

| 情境 | 修正前 | 修正後 | 案例 |
| --- | --- | --- | --- |
| 查到資格後檢視先前紀錄（未勾選、已勾選） | 可勾選並點擊確認簽署，沒有反應 | 唯讀；重新載入結果後仍為唯讀，批次列照常更新 | SIGN 53、54 |
| 資格或整包預覽在歷史頁才回覆 | 歷史頁變成可確認 | 離開 S07.1 時查詢已結束，晚回的結果不採用 | SIGN 55、57 |
| 同上，返回 S07.1 後才回覆 | 不採用 | 不採用，須重新查詢 | SIGN 56、58 |
| 返回簽署重試後合法重簽 | 可送出 | 重新查詢、重讀整包、重新勾選後送出一次 | SIGN 53、54 |
| 從未送簽的報告檢視先前紀錄 | 沒有返回 S07.1 的按鈕 | 顯示尚未送簽，提供「返回簽署」 | SIGN 59 |

最後一列是本輪自查。後端的 `can_retry` 只在原筆確認未成立時為真，未曾送簽時為假，歷史頁改為唯讀後就沒有返回的操作，因此另加按鈕。「返回簽署重試」的條件不變。

每例都核對 POST：歷史頁沒有送出任何請求，重簽只新增一筆。

**修正前**：`6b8c6a07` 產品碼加入新案例，52 passed / 7 failed（SIGN 53 至 59）。SIGN 56、58 在舊版失敗，是因為歷史頁沒有唯讀說明；晚回的結果在舊版返回後本來就不採用。SIGN 55、57 在舊版停在較早的斷言，因此另以同樣步驟實測 `6b8c6a07`：兩種晚回都使歷史頁的確認簽署變成可點擊。

**反向確認**：把空的送簽函式接回去，SIGN 53 至 59 失敗；離開 S07.1 時不結束查詢，SIGN 53、54、55、57、59 失敗；拿掉「返回簽署」，只有 SIGN 59 失敗。

**修正後**

| 檢查／命令 | 版本 | 退出碼 | 通過 / 失敗 / 略過 |
| --- | --- | --- | --- |
| `node --test --test-concurrency=1 tests/modules/research/ux5-*.test.mjs tests/modules/report_signature/ux5-*.test.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs apps/admin/tests/research-layout.test.mjs` | `24632fe9` | 0 | 331 / 0 / 2（需 hosted Chrome） |
| `node --test tests/modules/report_signature/ux5-signing-outcome.test.mjs` | `ce500c0a` | 0 | 59 / 0 / 0 |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py tests/modules/report_signature/test_m07_ui_contract.py` | `24632fe9` | 0 | 35 / 0 / 0 |
| `npm run typecheck --prefix apps/admin`、`npm run build --prefix apps/admin`、`python3 scripts/validate_docs.py` | `24632fe9` | 0 | 通過 |

`ce500c0a` 只在測試加了一項斷言，產品碼與 `24632fe9` 相同。本輪沒有修改後端，未重跑後端各模組與 PostgreSQL。未跑：瀏覽器、真實簽署供應商，以及 `operational_acceptance_sha`、`ux_v5_acceptance_report` 兩項外部驗收。

### `2ceade3a` 退修修復驗證（程式版本 `1a6eb785`，基底 `origin/dev@b922c77e`）

`2ceade3a` 只核對了 S07.2 的重新讀取，沒有涵蓋批次第一次出現在頁面的時候。本輪改以「批次編號或簽署結果何時換上頁面」逐一核對：

| 入口／時機 | 修正前 | 修正後 | 案例 |
| --- | --- | --- | --- |
| 確認簽署後收到批次；查詢原批次 | 顯示回執，不再讀取 | 先換上批次，再依其編號讀取最新結果 | SIGN 24、28、32、36 |
| 上述首次讀取失敗 | 顯示回執，沒有提示 | 標示為先前的結果，可重新載入 | SIGN 25、29、33、37 |
| 回呼落在批次與單筆兩次讀取之間（兩種先後） | 兩邊不一致，沒有提示 | 兩邊不一致時再各讀一次 | SIGN 26、27、30、31、34、35、38、39 |
| 批次讀取尚未回覆 | 沒有提示 | 標示正在更新，以下是先前的結果 | SIGN 40 |
| 檢視先前簽署紀錄 | 只讀單筆 | 單筆、版本、批次 | SIGN 41 |
| 單筆送簽後已明確失敗 | 直接回到 S07.1 | 先顯示結果，再提供重試 | SIGN 44 |

- 主報告在批次內未送出時沒有結果可看，維持在 S07.1（SIGN 42）。
- 單筆與批次的差異也可能是真的，例如另行重簽或簽章已撤銷。同一差異重讀一次後仍在就保留，不以單筆覆寫批次，也不再重讀（SIGN 20、43）。
- 批次案例逐一核對 POST，只有一次批次送出；單筆案例只有一次送簽。
- SIGN 11、12 原本的模擬資料讓單筆與批次長期不一致，已改為前後一致，檢查內容不變。

**修正前**：`2ceade3a` 產品碼加入新案例，32 passed / 20 failed（SIGN 24 至 41、43、44）。SIGN 42 在舊版通過，是防止修正帶入新問題的案例。

**反向確認**：拿掉不一致時的重讀，9 例失敗；拿掉先顯示結果，10 例失敗；一律顯示結果，只有 SIGN 42 失敗；「檢視先前簽署紀錄」不重讀，只有 SIGN 41 失敗。

**修正後（`1a6eb785`）**

| 檢查／命令 | 退出碼 | 通過 / 失敗 / 略過 |
| --- | --- | --- |
| `node --test --test-concurrency=1 tests/modules/research/ux5-*.test.mjs tests/modules/report_signature/ux5-*.test.mjs` | 0 | 309 / 0 / 0 |
| `node --test apps/admin/tests/research-layout.test.mjs` | 0 | 0 / 0 / 2（需 hosted Chrome） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py` | 0 | 30 / 0 / 0（其中 `-k uc07_d` 為 6） |
| `npm run typecheck --prefix apps/admin`、`npm run build --prefix apps/admin`、`python3 scripts/validate_docs.py` | 0 | 通過 |

本輪只改簽署畫面與其測試，沒有重跑後端各模組與 PostgreSQL。未跑：瀏覽器、真實簽署供應商，以及 `operational_acceptance_sha`、`ux_v5_acceptance_report` 兩項外部驗收。

### `79e92531` 退修修復驗證（基底 `origin/dev@b922c77e`）

S07.2 所有重新讀取入口逐一核對：

| 入口 | 修正前讀取 | 修正後讀取 | 案例 |
| --- | --- | --- | --- |
| 重新載入結果 | 單筆、版本、批次 | 同左 | SIGN 10 |
| 查詢原簽署，成功回覆 | 單筆、版本、批次 | 同左 | SIGN 14 |
| 查詢原簽署，409 已有結果 | 只有單筆 | 單筆、版本、批次 | SIGN 15；E2E `uc07_d_an_answered_item` |
| 單筆載入失敗的「重新載入」 | 只有單筆 | 單筆、版本、批次 | SIGN 16、19 |
| 批次更新失敗的「重新載入批次」 | 只有批次 | 單筆、版本、批次 | SIGN 17、18、19 |
| 返回簽署重試、查詢原批次 | 整頁重讀 | 同左 | SIGN 14、9 |

- 在 S07.1（返回重試後）按「重新載入批次」只讀批次。該頁不顯示單筆結果，也不能在確認途中換掉已檢視的版本。
- 查詢原筆的回覆若在簽署人已返回 S07.1 後才到，不再把畫面拉回 S07.2（SIGN 22、23）。`79e92531` 在成功回覆時有這個問題。
- 失敗後另行重簽：單筆顯示新請求，原批次維持原請求的結果（SIGN 20；E2E 同上）。
- 送出次數：SIGN 15 至 21 逐一核對 POST，重新讀取沒有送出簽署。

**修正前**：`79e92531` 產品碼加入新案例，24 passed / 7 failed（SIGN 15 至 19、21、23）。SIGN 20、22 在舊版通過，是防止修正帶入新問題的案例。

**反向確認**：拿掉遲到回覆的檢查，SIGN 22、23 失敗；`refresh` 不停留在 S07.2，共 8 例失敗（含 SIGN 15、18）。

**修正後**

| 檢查／命令 | 退出碼 | 通過 / 失敗 / 略過 |
| --- | --- | --- |
| `node --test --test-concurrency=1 tests/modules/research/ux5-*.test.mjs tests/modules/report_signature/ux5-*.test.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs apps/admin/tests/research-layout.test.mjs` | 0 | 303 / 0 / 2（需 hosted Chrome） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py qa/test_catalog_counts.py` | 0 | 43 / 0 / 0 |
| `npm run typecheck --prefix apps/admin`、`npm run build --prefix apps/admin`、`python3 scripts/validate_docs.py` | 0 | 通過 |

本輪沒有修改後端產品碼、契約或 schema，因此未重跑後端各模組與 PostgreSQL；前一候選的結果見下一節。未跑：瀏覽器與真實簽署供應商。

### `161b0194` 退修修復驗證（基底 `origin/dev@b922c77e`）

**修正前（`161b0194` 產品碼，加入新案例）**

- E2E `uc07_d_a_batch_never_takes` 2 例失敗：批次回 `[waiting, waiting]`。`uc07_d_a_timed_out_item` 通過，用來確認逾時項目原本就算在本批，修正後不得漏掉。
- PG `test_batch_items_keep_their_own_request_after_a_restart` 失敗：`[waiting, waiting, unknown]`，應為 `[waiting, not_sent, unknown]`。
- SIGN 10 至 14 共 5 例失敗。

交錯方式：在供應商 `create_session` 處理第一項時，由第二個 client 送出另一筆簽署，此時第一項已預約、第二項尚未送出。

**修正後**（`PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short`，分組執行）

| 範圍 | 退出碼 | 通過 / 失敗 / 略過 |
| --- | --- | --- |
| `tests/modules/report_signature`（含 PostgreSQL） | 0 | 131 / 0 / 0 |
| `tests/modules/research qa/test_ux_v5_research.py`（含 LOCK 16 例） | 0 | 87 / 0 / 0 |
| `tests/modules/agora_review` | 0 | 158 / 0 / 0 |
| `qa/test_ux_v4_research.py qa/test_catalog_counts.py qa/test_synthetic_identities.py` | 0 | 41 / 0 / 0 |
| `tests/modules/people/test_ux5_subflow_behavior.py` | 0 | 12 / 0 / 0 |
| `tests/e2e/ux4_uat` | 0 | 42 / 0 / 0（另 77 subtests） |
| Node：`tests/modules/research/ux5-*`、`tests/modules/report_signature/ux5-*`、`tests/diagnostics/ux5-sign-screen-preview`、`research-layout` | 0 | 294 / 0 / 2（1440×900 與 1280×800 需 hosted Chrome） |
| `apps/admin` typecheck、build；`validate_contracts`、`validate_docs`、`validate_sql` | 0 | 通過（335 操作、654 schema、76 事件） |

反向確認：拿掉批次的先後檢查，只有 SIGN 11 失敗；拿掉版本的先後檢查，只有 SIGN 12 失敗。

未跑：本機 Chrome、Windows 瀏覽器、外部簽署供應商。hosted CI 以候選 SHA 的結果為準。

### `a28486e3` 退修修復驗證（程式版本 `a5c6aef4`，已同步 `origin/dev@b922c77e`）

候選提交只在 `a5c6aef4` 之後更新本檔與 `decision-decline-contract.md`。

**修正前（`a28486e3`，未改產品碼，加入 LOCK 測試檔）**：18 failed。其中 2 例（模型案簽署包讀取）是案例沒有可交錯的點，已移除，不算重現。其餘 16 例：

- 單案讀取 3 例逾時：`TimeoutError: M07 held while waiting for M05`（會員簽署包、會員送簽、模型送簽）。
- 清單讀取 3 例沒有逾時，因持有 M05 時取 M06 而不合順序。
- 先不採用 4 例：送簽搶先成立，不採用回 409，沒有同時成功。
- 先送簽 4 例與全流程 1 例：結果正確，但持有 M05 時取 M06、M07。
- 沒有決策事件 1 例：不採用 201 與送簽 202 同時成功。

**修正後**，環境變數均為 `PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:`，pytest 參數均為 `-p no:cacheprovider -p tests.modules.research.lock_trace -q --tb=short`：

| 範圍 | 退出碼 | 通過 / 失敗 / 略過 | 取鎖配對 / 構成迴圈 |
| --- | --- | --- | --- |
| `tests/modules/research`（含 LOCK 16 例） | 0 | 58 / 0 / 0 | 97 / 0 |
| `qa/test_ux_v5_research.py qa/test_ux_v4_research.py` | 0 | 31 / 0 / 0 | 97 / 0 |
| `qa/test_ux_v5_decision.py qa/test_ux_v5_workbench_assignment.py` | 0 | 66 / 0 / 0 | 106 / 0 |
| `tests/modules/decision`（含 PostgreSQL 160002） | 0 | 169 / 0 / 0 | 105 / 0 |
| `tests/modules/report_signature` | 0 | 130 / 0 / 0 | 27 / 0 |
| `tests/modules/agora_review` | 0 | 158 / 0 / 0 | 2 / 0 |
| `tests/modules/publication` | 0 | 240 / 0 / 0 | 22 / 0 |
| `tests/e2e/ux4_uat` | 0 | 42 / 0 / 0（另 77 subtests） | 147 / 9，全部經平台儲存與 M07，見「限制」 |

| 其他檢查 | 結果 |
| --- | --- |
| Node：`tests/modules/research/ux5-*`、`tests/modules/report_signature/ux5-*`、`tests/diagnostics/ux5-sign-screen-preview`、`research-layout` | exit 0，289 通過、0 失敗、2 略過（1440×900 與 1280×800 需 hosted Chrome） |
| Node：`tests/modules/decision/ux5-*`、`research-revision-validation` | exit 0，46 通過、0 失敗、0 略過 |
| `validate_contracts`、`validate_docs`、`validate_sql`、`check_contract_generator_parity`、`main --check`、`git diff --check` | 全部 exit 0（335 操作、654 schema、76 事件、14/14 模組載入） |
| `apps/admin` typecheck、build | exit 0 |
| `write_scopes`（對 `origin/dev`） | 70 檔，0 個越界 |

另於較早的 `c541f9c8` 跑過 `legendflow_delivery` 419、`people` 170、`member_portfolio` 128（另 22 個既有 xfail），均 0 失敗。

重現交錯時請用兩個 `TestClient(app)`。簽署頁讀取已改在事件迴圈執行，同一個 client 只會依序處理，不會並行。

未跑：本機 Chrome、Windows 瀏覽器、外部簽署供應商。hosted CI 以候選 SHA 的結果為準。

### PR #656 項 7 延伸第二輪退修修復驗證（於 `0606ab59` 之後）

未修改 `apps/api/src/modules/decision/research_port.py`（維持 `UX5-RESEARCH` 既有 `write_scopes` 內完成）。

- **修正前最小重現（未改產品碼 `0606ab59`，經 `TestClient` 正式路由）**：
  - `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/research/test_ux5_review_subflow_behavior.py -k "member_not_adopt_recovers or decision_decline_blocked"` → exit 1（`2 failed, 29 deselected, 1 warning in 29.25s`）：
    - `test_uc06_c_member_not_adopt_recovers_after_m06_failure_with_strict_isolation`：line 2140 `r_diff_body` 回 `(404, 'RESEARCH_SOURCE_NOT_FOUND')`（預期 `(409, 'RESEARCH_IDEMPOTENCY_CONFLICT')`），因 `research/service.py` 先執行 `_scope` → `_case_scope` → `decision/research_port.py:55-58` 對已 `declined` 回 `None`，無法進入 `_can_resume_not_adopt`（與 Codex2 重現之同鍵重送 `404` 同源）。
    - `test_uc06_c_decision_decline_blocked_when_signature_pending_or_signed_and_allowed_unsigned`：line 2229 在 `signature_pending` 時 `analyst` `GET /decision-cases/{d.id}` 之 `allowed_actions` 為 `['query_source', 'decline']`（未排除 `decline`）。
- **修正後驗證**：

| 檢查／命令 | 退出碼 | 結果（pass / fail / skip） |
| --- | --- | --- |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/research/test_ux5_review_subflow_behavior.py -k "member_not_adopt_recovers or decision_decline_blocked or reassigned_analyst or not_adopt_recovers"` | 0 | 6 passed, 25 deselected, 0 failed, 1 deprecation warning（67.88s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/research` | 0 | 42 passed, 0 failed, 0 skipped, 1 deprecation warning（751.58s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py qa/test_ux_v4_research.py qa/test_ux_v5_decision.py qa/test_ux_v5_workbench_assignment.py` | 0 | 97 passed, 0 failed, 0 skipped, 1 deprecation warning（1324.31s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/decision -k "not postgres"` | 0 | 128 passed, 41 deselected (postgres), 0 failed, 1 deprecation warning（1403.25s） |
| `node --test --test-concurrency=1 tests/modules/research/ux5-research-page.test.mjs tests/modules/research/ux5-research-screens.test.mjs tests/modules/report_signature/ux5-sign-screen-qualification.test.mjs tests/modules/report_signature/ux5-signing-outcome.test.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs` | 0 | 121 passed, 0 failed, 0 skipped（48.58s） |
| `python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_docs.py && python3 -B scripts/validate_sql.py && PYTHONPATH=.:apps/api/src python3 -B -m longhao_platform.main --check && git diff --check b6992408 HEAD` | 0 | PASS（335 ops / 647 schemas / 76 events / 14 SQL files / 2819 statements / 14/14 loaded, `release_gate_passed=true`） |
| `write_scopes` 核對（`git diff --name-only b6992408`） | 0 | 66 個變更檔，0 個越界 |

未跑項：本輪 `tests/modules/decision` 之 41 條 PostgreSQL 案例（`-k "not postgres"` 排除）、hosted CI、真實 Chrome 1440×900 / 1280×800、完整 PG16 CI、外部簽署供應商契約測試，以及合併後 `operational_acceptance_sha` / `ux_v5_acceptance_report`。

### PR #656 項 7 延伸退修修復輪驗證（於 `ae1e002d` 之後）

- **修正前最小重現（未改產品碼 `ae1e002d`，經 `TestClient` 正式路由）**：
  - `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/research/test_ux5_review_subflow_behavior.py -k "uc06_d_reassigned_analyst or not_adopt_recovers_from_decision_failure"` → 首輪 `4 failed`（修正 2 處測試夾具預期後複驗仍全紅）：
    - `test_uc06_d_reassigned_analyst_not_adopt_closes_decision_without_draft`：`sup_view["assigned_analyst_id"]` 維持舊人 `7f5577ea-609b-55cb-917a-88b8471db849`（預期新人 `fe381f94-93d8-5440-b9bb-f65bad9433f3`）。
    - `test_uc06_d_reassigned_analyst_not_adopt_closes_decision_after_draft_and_takeover`：舊人 M05 `allowed_actions` 仍為 `['query_source', 'decline']`。
    - `test_uc06_d_reassigned_analyst_direct_m05_decline_and_supervisor_unassigned_guards`：舊人 M05 `allowed_actions` 仍為 `['decline']`（預期 `[]`）。
    - `test_uc06_c_not_adopt_recovers_from_decision_failure_and_version_race`：`_stop_decision` 吞掉 `412 DECISION_VERSION_STALE`，回傳 `201` 半結案回應（無 `code` 欄位）。
- **修正後驗證**：

| 檢查／命令 | 退出碼 | 結果（pass / fail / skip） |
| --- | --- | --- |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/research` | 1 → 0 | 首輪 39 passed / 1 failed（新測試 Sub-case B 斷言 `workspace.stage != "closed"`，但 M06 仍未結案且 `Scope.closed` 由 M05 `origin.terminal` 推導）；改斷言 M06 實際 `case.status not in {"closed", "rejected"}` → 續跑後 `== "rejected"`，單跑 `test_uc06_c_not_adopt_recovers_from_decision_failure_and_version_race` exit 0（1 passed, 13.94s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py qa/test_ux_v4_research.py qa/test_ux_v5_decision.py qa/test_ux_v5_workbench_assignment.py` | 0 | 97 passed, 0 failed, 0 skipped, 1 deprecation warning（859.91s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/agora_review` | 0 | 158 passed, 0 failed, 0 skipped, 1 deprecation warning（116.62s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/decision` | 0 | 169 passed, 0 failed, 0 skipped, 1 deprecation warning（含 PostgreSQL 160002 20 cases，1267.23s） |
| `node --test --test-concurrency=1 tests/modules/research/ux5-research-page.test.mjs tests/modules/research/ux5-research-screens.test.mjs tests/modules/report_signature/ux5-sign-screen-qualification.test.mjs tests/modules/report_signature/ux5-signing-outcome.test.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs` | 0 | 121 passed, 0 failed, 0 skipped（24.59s） |
| `python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_docs.py && python3 -B scripts/validate_sql.py && PYTHONPATH=.:apps/api/src python3 -B -m longhao_platform.main --check && git diff --check b6992408 HEAD` | 0 | PASS（335 ops / 647 schemas / 76 events / 14 SQL files / 2819 statements / 14/14 loaded, `release_gate_passed=true`） |
| `write_scopes` 核對（`git diff --name-only b6992408`） | 0 | 66 個變更檔，0 個越界 |

未跑項：hosted CI、真實 Chrome 1440×900 / 1280×800、完整 PG16 CI、外部簽署供應商契約測試，以及合併後 `operational_acceptance_sha` / `ux_v5_acceptance_report`。

### PR #656 項 7、UX4-UAT 兩項與診斷測試補齊輪驗證（已同步 `origin/dev@b6992408`，merge commit `8f372913`）

- **修正前重現（`a8756912` 未改產品碼，經 `TestClient` 正式 HTTP 入口）**：
  - `POST /api/v1/review-cases/{id}/not-adopt`：`not_adopt_status=201`、`research_stage="closed"`、`closure_decision_state="awaiting_supervisor"`、`decision_state_after_not_adopt="handed_off"`、`decision_next_step="continue_research"`、`analyst_allowed_actions=["query_source"]`、`supervisor_allowed_actions=["query_source","decline","set_deadline"]`、`decline_timeline_count=0`。
  - 直打 `POST /api/v1/decision-cases/{id}/actions`（`action="decline"`，受派分析師）：`direct_analyst_decline_status=409`、`direct_analyst_decline_code="DECISION_ACTION_UNAVAILABLE"`。
  - `tests/diagnostics/ux5-sign-screen-preview.test.mjs`：2 passed / 13 failed（假伺服器未支援 `/signing-package`、`/signing-candidates`、`/signing-outcome`）。
  - UX4-UAT `45780a12` 記錄：`UC-06.entry` `/reviews` 顯示 17 筆含 13 筆非本人受派；`UC-06.recovered` 凍結送出 `required_review_ids: []` 回 422。
- **修正後驗證**：

| 檢查／命令 | 退出碼 | 結果（pass / fail / skip） |
| --- | --- | --- |
| `python3 api/build_contracts.py && python3 scripts/validate_contracts.py && python3 scripts/validate_docs.py && python3 scripts/validate_sql.py` | 0 | PASS（335 ops / 647 schemas / 76 events / 14 SQL files / 2819 statements） |
| `git diff --check && PYTHONPATH=.:apps/api/src python3 -m longhao_platform.main --check` | 0 | PASS（14/14 loaded, `release_gate_passed=true`） |
| `npm run typecheck --prefix apps/admin && npm run build --prefix apps/admin` | 0 | PASS（820ms） |
| `node --test --test-concurrency=1 tests/diagnostics/ux5-sign-screen-preview.test.mjs` | 0 | 15 passed, 0 failed, 0 skipped（僅補假伺服器路由，零斷言放寬） |
| `node --test --test-concurrency=1 tests/modules/research/ux5-*.test.mjs tests/modules/report_signature/ux5-*.test.mjs apps/admin/tests/research-layout.test.mjs` | 0 | 274 passed, 0 failed, 2 skipped（`# needs hosted Chrome`，含新增 `ux5-research-screens.test.mjs` 2 passed） |
| `node --test --test-concurrency=1 tests/modules/decision/ux5-*.test.mjs` | 0 | 45 passed, 0 failed, 0 skipped |
| `node --test --test-concurrency=1 apps/admin/tests/research-revision-validation.mjs` | 0 | 1 passed, 0 failed, 0 skipped |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py qa/test_ux_v4_research.py` | 0 | 31 passed, 0 failed, 0 skipped（376.74s；涵蓋退修項 1–6 單筆、批次與送出至回呼間版本更新反例） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_decision.py` | 0 | 53 passed, 0 failed, 0 skipped（487.94s；斷言未改） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_workbench_assignment.py` | 0 | 13 passed, 0 failed, 0 skipped（75.48s；斷言未改） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/research` | 0 | 36 passed, 0 failed, 0 skipped（309.00s；含 `test_uc06_c_e02_*`、`test_uc06_c_step5_direct_http_decline_on_handed_off_decision`、`test_uc06_recovered_*`） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/agora_review` | 0 | 158 passed, 0 failed, 0 skipped（189.44s；含 `test_list_review_cases_filters_assigned_to_me_and_hides_colleague_cases` 記憶體與 PG 重放） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/report_signature` | 0 | 130 passed, 0 failed, 0 skipped（193.99s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/decision` | 0 | 169 passed, 0 failed, 0 skipped（1374.46s；含 PostgreSQL 160002 20 cases） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/people/test_ux5_subflow_behavior.py::test_departure_during_signing_hands_over_open_work_and_keeps_signed_history` | 0 | 1 passed, 0 failed, 0 skipped（16.70s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/e2e/ux4_uat/windows/test_scenario_fixture.py::test_revocation_after_lookup tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_manual_preserves_replay_scenarios` | 0 | 2 passed, 0 failed, 0 skipped（260.86s） |

首輪失敗與修正紀錄（均已重跑通過）：
- `tests/modules/agora_review` 首輪 156 passed / 2 failed（新增測試誤寫 `assignee=` 而非 `conftest.assign` 之 `assignee_id=`）→ 修正後全量 158 passed。
- `tests/modules/research` 首輪 35 passed / 1 failed（`test_expired_decision_source_closes_reads_even_after_analyst_not_adopt` 原先依賴分析師 `not-adopt` 不結束決策案；現改由 `research-supervisor` 僅改派 M06 後由 `analyst-2` 執行 `not-adopt`，維持 M05 `handed_off` 再由 `apply_source_notices` 轉 `source_expired`，驗證 `rejected` + `source_expired` 仍回 404，不破壞 `declined` 終態不可覆寫）→ 修正後全量 36 passed。
- `tests/modules/research/ux5-research-screens.test.mjs` 首輪按鈕參考於重繪後失效 → 重新查詢按鈕元素後重跑全套 Node 274 passed / 2 skipped。

### PR #656 退修修復輪驗證（於 `3a8a7664` 之後修復項 1–6；項 7 與診斷檔當時阻擋）

- **修正前重現（`3a8a7664` 未改產品碼）**：
  - `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py`：exit 1，8 failed / 18 passed（精確重現項 `1①` 兩例、`1②`、`2`、`3`、`4A`、`4B`、`5`）。
  - `node --test --test-concurrency=1 tests/modules/research/ux5-research-page.test.mjs tests/modules/report_signature/ux5-signing-outcome.test.mjs`：exit 1，4 failed / 29 passed（精確重現項 `2` UI、`6①`、`6②`、`6③`）。
- **修正後驗證**：

| 檢查／命令 | 退出碼 | 結果（pass / fail / skip） |
| --- | --- | --- |
| `python3 api/build_contracts.py && python3 scripts/validate_contracts.py && python3 scripts/validate_docs.py && python3 scripts/validate_sql.py && git diff --check origin/dev HEAD --` | 0 | PASS（335 ops / 647 schemas / 76 events / 14 SQL files） |
| `PYTHONPATH=.:apps/api/src python3 -m longhao_platform.main --check` | 0 | PASS（14/14 loaded, `release_gate_passed=true`） |
| `git diff --check 5be3f5a4 --` | 0 | PASS（無空白錯誤） |
| `npm run typecheck --prefix apps/admin && npm run build --prefix apps/admin` | 0 | PASS（10.24s） |
| `node --test --test-concurrency=1 tests/modules/research/ux5-research-page.test.mjs tests/modules/report_signature/ux5-sign-screen-qualification.test.mjs tests/modules/report_signature/ux5-signing-outcome.test.mjs apps/admin/tests/research-layout.test.mjs` | 0 | 104 passed, 0 failed, 2 skipped（`# needs hosted Chrome`） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py qa/test_ux_v4_research.py` | 1 → 0 | 首輪 30 passed / 1 failed（新增測試重複呼叫 `decision_handoff(client)`）；改用 `another_decision(desk)` 後該測試單跑 1 passed（16.99s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/research` | 0 | 34 passed, 0 failed, 0 skipped（493.11s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/report_signature` | 1 → 0 | 首輪 128 passed / 2 failed（`_Provider.create_session` 缺 `signature_request_id=None`）；補齊後該 2 項 PG 測試通過（20.11s）；Option A 分流後再驗 `test_uat_m07_009_*` 與 PG `test_contradictory_query_and_quarantined_mismatch_survive_restart` 2 passed（12.61s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/people` | 1 → 0 | 首輪 169 passed / 1 failed（UC-21-B 離職回呼被誤隔離）；採 Option A 分流 `isolate=False` 後該測試單跑 1 passed（26.90s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py::test_uc07_b_e01_a_success_for_other_content_is_isolated qa/test_ux_v5_research.py::test_uc07_b_e01_contradictory_provider_receipts_stay_isolated` | 0 | 2 passed, 0 failed, 0 skipped（24.74s） |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/e2e/ux4_uat/windows/test_scenario_fixture.py::test_revocation_after_lookup tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_manual_preserves_replay_scenarios` | 0 | 2 passed, 0 failed, 0 skipped（308.88s） |

註：`tests/modules/report_signature` 與 `tests/modules/people` 因同名測試檔不可單次 pytest 合併收集；上述結果係分模組串行執行，Option A 調整後尚未重跑整套 `report_signature`／`people` 全量，僅針對受影響分支重跑通過。

### 當前分支歷史驗證（code SHA `bbb7228b`，已同步 `origin/dev@5be3f5a4`）

| 檢查／命令 | 退出碼 | 結果（pass / fail / skip） |
| --- | --- | --- |
| `python3 scripts/validate_docs.py` | 0 | PASS（14 modules, 335 ops, 257 acceptance cases, 182 trace rows） |
| `python3 scripts/validate_contracts.py` | 0 | PASS（335 ops, 647 schemas, 76 events, 607+ / 613- cases） |
| `python3 scripts/validate_sql.py` | 0 | PASS（14 files, 2819 top-level statements） |
| `python3 -m longhao_platform.main --check` | 0 | PASS（14/14 loaded, release_gate_passed=true） |
| `python3 scripts/prepare_worktrees.py --base HEAD` | 0 | PASS（plan_only, 14 modules） |
| `git diff --check origin/dev HEAD --` | 0 | PASS（無空白錯誤） |
| `python3 scripts/check_public_repository.py` | 1 | **僅**回報工作樹未追蹤的 `apps/admin/node_modules` 絕對 symlink（依規範保留不修改）；無追蹤檔違規 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux4_uat --tb=short` | 0 | 42 passed, 0 failed, 0 skipped, 77 subtests passed（509.25s） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/research --tb=short` | 0 | 34 passed, 0 failed, 0 skipped（516.18s） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/report_signature --tb=short` | 0 | 129 passed, 0 failed, 0 skipped（175.56s） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/agora_review --tb=short` | 0 | 156 passed, 0 failed, 0 skipped（143.66s） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/decision --tb=short` | 0 | 169 passed, 0 failed, 0 skipped（含 PG 160002 20 cases，1499.60s） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/publication --tb=short` | 0 | 108 passed, 0 failed, 0 skipped（218.35s） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/pantheon_intake --tb=short` | 0 | 110 passed, 0 failed, 0 skipped（含 PG 160002 15 cases，143.48s） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/legendflow_delivery --tb=short` | 0 | 419 passed, 0 failed, 0 skipped（726.14s） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q mocks/test_server.py tests/test_run_module_tests.py tests/e2e/ux5_uat --tb=short` | 0 | 1320 passed, 0 failed, 0 skipped（1270.81s） |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v5_research.py qa/test_synthetic_identities.py qa/test_ux_v4_research.py qa/test_catalog_counts.py --tb=short` | 0 | 62 passed, 0 failed, 0 skipped（280.22s） |
| `npm run typecheck --prefix apps/admin` | 0 | PASS |
| `npm run build --prefix apps/admin` | 0 | PASS（1.17s） |
| `node --test --test-concurrency=1 tests/modules/research/ux5-*.test.mjs tests/modules/report_signature/ux5-*.test.mjs apps/admin/tests/research-layout.test.mjs` | 0 | 269 passed, 0 failed, 2 skipped（`# needs hosted Chrome`） |
| `node --test --test-concurrency=1 tests/modules/decision/ux5-*.test.mjs` | 0 | 45 passed, 0 failed, 0 skipped |
| `node --test --test-concurrency=1 apps/admin/tests/research-revision-validation.mjs` | 0 | 1 passed, 0 failed, 0 skipped |

備註：第一次誤輸入不存在檔名 `qa/test_acceptance_catalog.py` 回 exit 4；已改用實際存在的 `qa/test_catalog_counts.py` 重跑通過。

### 歷史紀錄（PR #609 舊候選，保留供追溯）

| 範圍 | 版本 | 結果 |
| --- | --- | --- |
| PR #609 hosted CI `run 51941099715`：`contracts-and-documentation`（job `160591625824`） | `36d84557` | **失敗**：`tests/e2e/ux4_uat` 2 failed（已於 `ee51c83e` 修正） |
| PR #609 hosted CI `run 51941099715`：`ux5-uat`（job `160591625770`） | `36d84557` | **失敗**：`research-layout.test.mjs` 1440×900 / 1280×800 失敗（已於 `7514cdd8` 修正） |
| `qa` 端點可達性案例 | `b5c77790` → `8a47cef3` | 失敗 → 通過（改用 `/signing-batches/by-request/{request_key}`） |

### 重現命令

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -p tests.modules.research.lock_trace tests/modules/research/test_ux5_lock_order.py --tb=short
python3 -m pytest -q tests/e2e/ux4_uat --tb=short
python3 -m pytest -q qa/test_ux_v5_research.py qa/test_synthetic_identities.py qa/test_ux_v4_research.py qa/test_catalog_counts.py --tb=short
for m in research report_signature agora_review decision publication pantheon_intake legendflow_delivery; do
  python3 -m pytest -q tests/modules/$m --tb=short
done
npm run typecheck --prefix apps/admin && npm run build --prefix apps/admin
node --test --test-concurrency=1 tests/modules/research/ux5-*.test.mjs tests/modules/report_signature/ux5-*.test.mjs apps/admin/tests/research-layout.test.mjs
node --test --test-concurrency=1 tests/modules/decision/ux5-*.test.mjs
node --test --test-concurrency=1 apps/admin/tests/research-revision-validation.mjs
```

### 未在本機完成（須以新候選 hosted CI 與外部驗收為準）

- `apps/admin/tests/research-layout.test.mjs` 的 1440×900 與 1280×800 Chrome 實跑（本 VM 禁跑 Playwright/Chrome，須由新候選 hosted CI `ux5-uat` 執行並確認 0 skipped）。
- 完整 33 模組 hosted CI、`database-runtime-and-isolation`（PG16 zero-skip）、`ux5-browser-evidence`。
- 真實 Windows 瀏覽器驗收與合併後 `operational_acceptance_sha`、`ux_v5_acceptance_report`。

### #609 完整檢查退回後的跨模組重現與修正邊界

基線 `origin/dev b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` 已在候選
`bfbc0361b3a775b5fa6f165b7f766cb887a4f48d` 歷史內（左右差異 0/48）。
[完整檢查 52131478795](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52131478795/job/161199262422)
失敗。本機在該候選以合成身分、正式 ASGI 路由及既有 fixture 重現，原檔 5 failed、1 warning，exit 1。

```bash
python3 -m pytest -q --tb=short \
  qa/test_ux_v4_recovery.py::test_member_signature_rechecks_binding_grants_and_transfer \
  qa/test_ux_v5_foundation.py::test_research_assignment_tracks_authorized_case_and_reassignment \
  qa/test_ux_v5_foundation.py::test_research_quarantine_recheck_preserves_authorized_assignment \
  tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering
```

下表供各檔案維護者套用。以 pytest collection hook 在記憶體替換這四個測試函式的輸入與斷言，
保留服務、路由、授權及資料投影。三個檔案均在本卡寫入範圍外，未改動原檔。
套用後用上方命令驗證。

| 觸發情境 | 原始碼依據與失敗 | 試驗的修正與預期 |
| --- | --- | --- |
| 會員簽署恢復後改派 | `qa/test_ux_v4_recovery.py:437` 預期 200，但 `research/eligibility.py::denial` 要求現職 analyst | 首次指派驗 409 與 `body["code"] == "RESEARCH_DUTY_INACTIVE"`。呼叫 `transfer(seed, "analyst-2", ["analyst", "analyst_signer"])`，以原 ETag、新冪等鍵重試得 200。保留改派後 compliance、reviewer 無權恢復、查詢次數及版本斷言。 |
| 改派前後與拒絕後的清單 | `qa/test_ux_v5_foundation.py:434` 假設同事看得到承辦人，拒絕後取列遇 StopIteration。`agora_review/service.py::list_review_cases` 只列一般分析師自己的案件和未指派案件 | 兩輪都驗證同事可讀該候選的 assigned 詳情但不能開對話。工作清單中同事只見 waiting_person、覆核資訊未提供，無 review_case_id 或 assigned_to_other，拒絕後整列消失。本人維持 in_progress。analyst-reviewer 可見指派與 assigned_to_other，未拒絕時 ready_for_decision，拒絕後 waiting_person。 |
| 隔離與解除 | `qa/test_ux_v5_foundation.py:698` 對同事讀取不存在的 review_case_id。`longhao_platform/work_items.py::_research_candidate_items` 只關聯授權清單中的雙向匹配案件 | 兩輪均驗本人及覆核員的指派、狀態與原因。同事仍見候選隔離或 accepted，無覆核狀態、承辦人識別碼、review_case_id 或 assigned_to_other。 |
| 共用 CRM 歷史快照 | `tests/modules/analytics/test_ux5_remaining_product_gaps.py:1396` 缺聯絡時間，`crm/ux_sources.py::_record_contact` 回 422 | interested 補 `contacted_at=iso(t_int)`、`channel="phone"`、`need_summary="合成需求"`。deferred 補 `next_step_due_at=iso(t_def + timedelta(days=7))`。保留所有歷史快照與重排斷言。 |

同 SHA 記憶體試驗 5 passed、1 Starlette 棄用警告，exit 0（30.27s）。這只驗證修正方向。
尚待 Supervisor 協調維護者落盤與重跑 CI。此輪僅補證據，無契約、migration 或正式設定變更。
本機未啟動瀏覽器或資料庫。`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍待合併與環境驗收。

### #609 維護者可套用的測試提案

以 `78cd5bf485e4fa748de6be405177c8757e979ddf` 為基準（相較 #609 僅上節文件），
[ux5-steward.patch](ux5-steward.patch) 保存上述三檔的完整測試差異。
`git apply --check tests/modules/research/ux5-steward.patch` 成功，exit 0。
本輪從生成差異的同一份新原始碼擷取四個測試函式，以 pytest collection hook
替換測試本體，保留原參數化與 fixture。上節五例 5 passed、1 Starlette 棄用警告，
36.55s，exit 0。原檔未改，直接跑原檔仍預期失敗。

維護者取得對應範圍後，在同基準的隔離工作樹執行
`git apply tests/modules/research/ux5-steward.patch`，再執行上節 pytest 命令。
若分工處理，使用 `git apply --include='qa/*' tests/modules/research/ux5-steward.patch`
或 `git apply --include='tests/modules/analytics/*' tests/modules/research/ux5-steward.patch`。
正式納入後移除提案檔並重新驗證。#609 完整檢查仍失敗，未交新候選。

### #609 跨模組阻擋複驗（2026-12-28）

基底 `origin/dev@b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，執行版本
`codex2/ux5-research@2b8c233c26f41b1d9b42731ddf10c786e4d23afa`。
相對 #609 的 `bfbc0361b3a775b5fa6f165b7f766cb887a4f48d` 僅新增提案及證據。
三個受影響測試檔與 dev 一致，仍在本卡範圍外。

| 項目 | 重跑命令與實際結果 |
| --- | --- |
| #609 job 161199262422 | 上節跨模組重現命令原檔 5 failed、1 warning，exit 1。依表序為 409 RESEARCH_DUTY_INACTIVE、承辦人遮蔽及 StopIteration、缺 review_case_id、422 contacted_at。提案仍通過 `git apply --check tests/modules/research/ux5-steward.patch`，exit 0，未套用。 |
| UC-06、UC-07 | `PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short <path>` 每次一個路徑。qa/test_ux_v5_research.py 30 passed、tests/modules/research 58 passed、tests/modules/agora_review 158 passed、tests/modules/report_signature 131 passed，各 exit 0、1 Starlette 棄用警告。首輪合跑因同名 conftest 匯入衝突收集失敗 7 項，exit 2。 |
| S06.1 至 S07.2 | `node --test --test-concurrency=1 tests/modules/research/ux5-*.test.mjs tests/modules/report_signature/ux5-*.test.mjs apps/admin/tests/research-layout.test.mjs` 316 passed、2 skipped，exit 0。1440×900 Chrome 畫面待 hosted 驗證。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 均未完成。待 Supervisor 協調三檔範圍後套用、回歸、新候選快檢及獨立審查。未變更契約、migration、正式設定，未測外部供應端。 |

### #609 退修續接｜兩檔 QA 授權回歸與 KPI 分界

本輪沿用上節的五例重現。起點 `82a5942ec34a1cf1c0283004e30258020339d67d`，
測試提交 `b037f1110eee7a85b2a7cb5c1257fc57e3df0f3b`。僅以
`git apply --include=qa/test_ux_v4_recovery.py --include=qa/test_ux_v5_foundation.py tests/modules/research/ux5-steward.patch`
套用兩檔，exit 0。原提案保留供比對，兩檔增刪行與提案一致。

- `test_member_signature_rechecks_binding_grants_and_transfer` 先驗僅具簽署角色時改派回 409，再補分析師職務，以原版本改派成功，保留改派後的存取拒絕與查詢次數檢查。
- `test_research_assignment_tracks_authorized_case_and_reassignment` 與 `test_research_quarantine_recheck_preserves_authorized_assignment` 分別檢查改派、拒絕、隔離與解除。依授權核對本人及覆核員的承辦人和狀態，同事不見覆核識別資料，拒絕後同事的清單不再列出該案。

#### 唯讀比對 UX5-KPI-DEV-27

`git diff --exit-code b922c77ee17be4fad2eca39dbaf1cd60c9a6e480 b037f1110eee7a85b2a7cb5c1257fc57e3df0f3b -- tests/modules/analytics/test_ux5_remaining_product_gaps.py apps/api/src/modules/crm/ux_sources.py`
exit 0。分析檔兩側 blob 均為 `2dd31fb525e30d876d02ac7eae2989afebd5bae1`。
提案只改 `test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering` 的兩個 M10 請求。
09:10 interested 補當下的 contacted_at、channel 與 need_summary，09:20 deferred 補七日後的 next_step_due_at。
未改 09:15、09:25、09:35 歷史快照或反轉冪等紀錄順序的斷言。這兩處均屬 KPI 卡，未套用。

以 `git archive b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` 匯出主線至空白暫存目錄，
在該目錄以同一 pytest 命令跑下列分析檔的上述單例（檔名後加 `::` 與案例名），
1 failed、1 warning，exit 1。第 1396 行首個 POST 在 `crm/ux_sources.py::_record_contact`
因缺 contacted_at 回 422 validation_failed。後續 deferred 與快照斷言未執行。

#### 本輪回歸

`PYTHONPATH=.:apps/api/src python3 -m pytest -q --tb=short <path>`，每列獨立執行。

| 路徑 | 結果 | exit |
| --- | --- | --- |
| qa/test_ux_v4_recovery.py | 16 passed | 0 |
| qa/test_ux_v5_foundation.py | 29 passed | 0 |
| qa/test_ux_v5_research.py | 30 passed | 0 |
| tests/modules/research | 58 passed | 0 |
| tests/modules/agora_review | 158 passed | 0 |
| tests/modules/report_signature | 131 passed | 0 |
| tests/modules/analytics/test_ux5_remaining_product_gaps.py | 44 passed、1 failed | 1 |

各列 1 個 Starlette 棄用警告，無跳過。分析檔唯一失敗為上述同名案例、同一行、同一欄位的 422，
未發現本卡專屬差異。先前五例中四例已通過，剩餘一例由 UX5-KPI-DEV-27 接續。

`node --test --test-concurrency=1 tests/modules/research/ux5-*.test.mjs tests/modules/report_signature/ux5-*.test.mjs apps/admin/tests/research-layout.test.mjs`
316 passed、2 skipped，exit 0。1440×900 與 1280×800 需 hosted Chrome，本機未啟動瀏覽器。
本輪未改產品、契約、migration 或正式設定，未測真實供應端。
UX5-KPI-DEV-27 尚未合入 dev，待合入後同步、重跑回歸與快檢，再交 Antigravity2 獨審。
`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均未完成。

### #681 完整檢查退回｜CRM 歷史快照的對照試驗

基底 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，候選 `4392779ecab8ccaaf7913ca142753fb4842d9db5`。
[完整檢查](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52162569827/job/161298689696)
的 33 組中只有 analytics 失敗（379 passed、13 xfailed、1 failed，exit 1）。
agora_review 158、research 58、report_signature 131、qa 627 均全數通過。
同 run 的 ux5-uat、database-runtime-and-isolation 及三個 refund／diagnostics 瀏覽器工作成功，
未據此認定四個研究畫面已驗收。

重跑方式：以 `git archive 4392779ecab8ccaaf7913ca142753fb4842d9db5` 解至空白暫存目錄。
設 `f=tests/modules/analytics/test_ux5_remaining_product_gaps.py`，在副本內執行
`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q --tb=short "$f::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering"`。
再從原庫以 `git show "7ec3b57d55bb0f90eb610549975642b4067d397a:$f"` 只替換副本的同名測試檔，重跑相同命令。

| 版本 | 正式呼叫與結果 |
| --- | --- |
| #681 原檔 | 第 1396 行 interested → M10 `ux_sources.py::_record_contact` 拒絕缺 contacted_at，HTTP 422，1 failed，exit 1。 |
| #681 產品碼搭配 #684 測試檔 | interested 帶時間、電話管道與需求，deferred 帶下次聯絡期限。原快照與反序斷言通過，1 passed，exit 0。兩次各 1 個 Starlette 棄用警告。 |

`git diff --exit-code b922c77e 4392779e -- tests/modules/analytics/test_ux5_remaining_product_gaps.py apps/api/src/modules/crm/ux_sources.py apps/api/src/modules/analytics/module_facts.py`
exit 0。沿用 UX5-KPI-DEV-27 修復，未移入其程式或變更驗證、契約、migration、正式設定。
本次只記錄證據。待 #684 修正合入 dev 後同步、回歸、快檢及重新交審。
`operational_acceptance_sha`、`ux_v5_acceptance_report` 仍待驗收，未執行真實外部整合。

### #681 同步後複驗與新候選交接

原候選 `4392779ecab8ccaaf7913ca142753fb4842d9db5`、舊失敗與接手點
`f5773e2e0c69615856875e793d4b8f6bf1ac57a7` 都在歷史中。
正常合併 `origin/dev@2a3368bcf5ddd06321de397378f39c1f663351a5`（含 `a3738cf1`）得
`bfee6f6dd00a1367533cfb10154ea796f2c83161`。與此基底相比 analytics 程式和測試零差異。
本輪僅增加模組測試及證據，無契約、資料庫遷移或正式設定變更。前文的逐步差異及歷次退修表保留。

| 項目 | 本輪核對與結果 | 仍需查證 |
| --- | --- | --- |
| #681 CRM 422、#609 改派與隔離 | 原失敗命令中的歷史快照、會員改派及兩組承辦授權案例在本輪 QA 通過。CRM 修復來自 #684 | 同候選完整 CI |
| UC-06-A | E2E `uc06_a_n01`、`second_review` 通過。原稿不改，依版本政策覆核，合成供應者回傳後自動發布一次 | 第二覆核政策核定 |
| UC-06-B | `ResearchWorkbench.upload`、`download` 走正式 HTTP。原有解析、過舊、無變更、私密內容、差異與重播通過。新增 `test_foreign_base_with_current_etag_preserves_both_cases_and_all_files`，另一案件的有效版本搭配正確 ETag 仍回 409，M07 和檔案清單不變。改回正確基底可用同一鍵成功，逐一下載兩案三份文件核對完整位元組與兩種摘要。新增覆蓋，未發現產品缺陷 | 正式檔案持久化與隱私政策 |
| UC-06-C、D | SUB G1–G11、LOCK、E2E `uc06_d` 通過。退回問題待原職務解除，拒絕版本可再修，不採用結案。新資訊、資格或衝突改變時阻擋舊確認，接手須重看 | 見前文正式主機取鎖條件 |
| UC-07-A、B | E2E `uc07_a`、`uc07_b` 與 SIGN 通過。核對版本、簽署證據和建議連結，逾時只查原筆，明確未成立才可重試，摘要衝突隔離 | BIZ-SIG-01 公司及法遵具名決議、供應者查詢契約 |
| UC-07-C、D | E2E `uc07_c`、`uc07_d` 與 SIGN 通過。阻塞保留簽署，原件恢復後只發布一次，改版不沿用。批次固定項目與排除理由，拒絕混案、重複及欠缺意思確認 | 正式可讀端與供應者未驗 |
| S06.1、S06.2、S07.1、S07.2 | PAGE、QUAL、SIGN 與診斷 DOM 回歸通過，含拒絕、改版與待查。1440 測試新增 `SigningOutcome.query` → `SignWorkspace.refresh`，待查不能重簽，僅可 POST 原版 signature-query，核驗與發布阻塞分列。TAP 標示 UX5_SHA | Chrome zh-TW 1440×900、1280×800 由同 SHA 的 ux5-uat 執行，本機兩項跳過。HTTP 回覆為合成資料，不能代替正式環境 |
| operational_acceptance_sha | 待獨審、CI 與合併後依原生流程收證 | 不以分支 SHA 代填 |
| ux_v5_acceptance_report | 待同版實測及逐項引用，以上為回歸紀錄 | 另列 Windows、正式簽署方法、外部服務與儲存缺件 |

重現時設 `export PYTHONPATH=.:apps/api/src`。以下 Python 測試使用
`python3 -m pytest -q --tb=short`，各目錄分開執行。模組及 QA 組於 `bfee6f6d` 開始收集，
新增測試另跑。各組均有 Starlette TestClient 棄用警告。

| 命令或 pytest 參數 | 版本、結果（均 exit 0） |
| --- | --- |
| `tests/modules/{research,agora_review,report_signature,decision}` 各跑一次 | `bfee6f6d` 依序 58、158、131、169 passed，Decision 包含 PostgreSQL 160002 的 20 例 |
| `tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering qa/test_ux_v{4_recovery,5_foundation,5_research}.py` | `bfee6f6d` 76 passed |
| `tests/modules/research/test_ux5_upload_recovery.py -k foreign` | `5d7f758d` 測試內容，1 passed、3 deselected |
| `tests/modules/research/test_ux5_upload_recovery.py` 加上前述 CRM 單例 | `39e59425fabc1b8f62875b53c62d756c1c9b43fc` 5 passed，與前列重複者不累計 |
| `node --test --test-concurrency=1 tests/modules/{research,report_signature,decision}/ux5-*.test.mjs apps/admin/tests/research-layout.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs` | `5d7f758d` 的 DOM 內容，377 passed、2 skipped。更新 1440 後另跑 `node --check apps/admin/tests/research-layout.test.mjs` 通過及 `node --test apps/admin/tests/research-layout.test.mjs` 2 skipped |
| `python3 scripts/validate_docs.py`、`python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 -m longhao_platform.main --check` | `39e59425` 通過，335 個操作、654 個 schema、76 個事件、14 個 SQL 檔語法、14 個模組載入。未執行正式 migration |

候選的最後提交只更新本表。完整 SHA、同版 CI 與交接紀錄見 [PR #681](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/681) 及原生候選紀錄。

## PR #681 第 3222d4a8 版獨審退回後的修正（2026-12-28）

基底 `2a3368bcf5ddd06321de397378f39c1f663351a5`，退回候選 `3222d4a89242f3b16f9cb235bc7465f6c523e49e`。
來源為 UX5-RESEARCH dispatch（generation `129b8ed35d8c4f0699c34e38c92a2e71`）所列獨審五項。
程式及測試到 `b87f67bc8f52151ae748573f6ab2ad768a22517d`，後續只補本文件。
交審 SHA 見 [PR #681](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/681) 與同版 handoff。

| 觸發情境 | 修改與邊界 | 退回版 → 修正後的行為 |
| --- | --- | --- |
| 1 UC-07-B 成立後收到失敗回呼 | `apps/api/src/modules/report_signature/service.py` 的 `receive_analyst_signature` 以同租戶與原請求的 `established` 收據裁定 | 舊版 accepted → `1f22be1e` quarantined，S07.2 顯示 mismatch 與 provider_receipt_conflict。後續成功回呼仍隔離，新送簽 409，請求／簽章／發布為 1／0／0。無矛盾時可重新確認送簽 202 |
| 2 UC-07-B 逾期查詢取得舊 pending | `workers/tasks/report_signature/tasks.py` 的 `SignatureExpiryReconciler._reconcile` 在同一交易核對原請求、狀態、到期、人工隔離與成立收據。只計入有實際轉移者 | 成立及矛盾兩種競態原均 expired=1 → `1f22be1e` 均 skipped=1，維持 established 或 mismatch，重送 409、1／0／0。一般逾期 expired=1，允許 202 |
| 3 UC-07-B 單筆回應遺失 | `apps/admin/src/features/report_signature/SignWorkspace.tsx` 的 recover 在 `signatureRequestRecovery.ts` 核對原筆後開啟 S07.2。終態再依原關聯查授權詳情、核對版本並清鎖 | 舊版沒有查詢原簽署按鈕 → `f8ffa53d` 未重整即查原筆，取消後可重新查資格，確認框清空。等待、查詢失敗時保留鎖定，成功後不能重簽 |
| 4 UC-06-C 已有報告且分析師收到補件 | `apps/admin/src/features/research/ResearchPanels.tsx` 的 IssueList 限現行版、可編修且有 resolve_issues 的分析師處理己方 answered 問題。沿用 useStep、If-Match、冪等鍵與後端職務裁定 | 舊版兩個情境均無輸入欄 → `150d6a88` 每題帶原 ID 送 issue-resolutions 或 return-to-source。正式路由驗證無關補件退回同題，跨職務 409、舊版 412、未解送簽 409，確認後 ready_to_sign、送簽 202 |
| 5 UC-07-D 大量候選 | `SigningPackage.tsx` 的 batchScope、BatchList 與 `SignWorkspace.tsx` 的 signBatch 共用同一清單。其他候選至多 20 件時保留既有排除理由。超過時逐項標示本批範圍外，可指定簽署、排除或移出。任一修改須再確認 | 舊版主報告加 21 筆排除 → `57241e18` 起僅主報告、零排除，明選的排除才送 ID 與理由。測 20、21、199 個其他候選、含主報告至多 20 簽及 20 排除、替換其中一筆 |

### 重現、回歸與限制

在對應版本執行下列命令。舊版可用獨立的 git archive 解出退回候選，只覆蓋下列新增案例所屬測試檔，使用相同 admin 依賴。舊版 Python A 有 3 failed、2 passed，舊版 DOM C 分兩次跑（sole eligible 另跑），8 failed、1 passed，失敗均 exit 1。C 使用正式元件、合成 HTTP 及身分。A、B 使用 TestClient 正式路由、記憶體 repository 與假簽章供應商。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
# A、B、C
python3 -B -m pytest -q --tb=short qa/test_ux_v5_research.py -k after_lookup
python3 -B -m pytest -q --tb=short qa/test_ux_v5_research.py -k analyst_adjudicates
node --test --test-name-pattern='analyst adjudicates|single lost|bounded batch' tests/modules/{research/ux5-research-page,report_signature/ux5-signing-outcome}.test.mjs
# 回歸分組執行
python3 -B -m pytest -q --tb=short tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
python3 -B -m pytest -q --tb=short qa/test_ux_v5_research.py
node --test --test-concurrency=2 tests/modules/{research,report_signature,decision}/ux5-*.test.mjs apps/admin/tests/research-layout.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --noEmit)
node --check apps/admin/tests/research-layout.test.mjs
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
git diff --check 2a3368bc HEAD
```

- A 在 `1f22be1e` 5 passed，B 在 `150d6a88` 1 passed，C 在 `b87f67bc` 9 passed。另以臨時 stdin/stdout 將 JSDOM SignScreen 接上 TestClient（`48da3896`），lost_response 503、查回取消 200、重查資格，只有 signature 與 signature-query 各一次，1／0／0，exit 0。
- Python 兩組合跑時同名 conftest 匯入衝突，收集 exit 2。拆開後簽章組 71 passed。QA 組在新增 B 前開始收集，35 passed，B 另列。兩組均在 1f22be1e 的後端程式上執行，exit 0。Starlette TestClient 有棄用警告。
- DOM 首輪 383 passed、1 failed、2 skipped（exit 1）。`ux5-sign-screen-qualification.test.mjs` 原要求留在 S07.1，`21b1b1ac` 更新為檢查 S07.2、原筆鎖與核驗後清理。重跑含最後單筆邊界案例共 386 passed、2 skipped、0 failed。TypeScript、畫面案例語法、契約驗證（335 操作、654 schema、76 事件）、產生器一致性與 diff 檢查均 exit 0。
- `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均待同版正式驗收。VM 禁啟服務與瀏覽器，`apps/admin/tests/research-layout.test.mjs` 的 1440×900、1280×800 繁中 Chrome 案例跳過，已改為實際按送簽並模擬 503 後查詢。未跑 PG、外部供應商、正式發布或復原演練。本輪沿用原 API、事件與資料型別，沒有新增 migration，資料庫仍為提案。正式簽章方法、資格與覆核政策仍待公司及法遵核定。

## PR #681｜64db9d1c 獨審退修（2026-12-28）

本輪依 dispatch `8ca5c8a64a4a470abc5c41638319ae9e` 的完整退修與 `440793a2` 的 UC-06、UC-07、S06.1 至 S07.2 核對。承接上節 `3222d4a8` 的已修回歸。PR 共同基底 `2a3368bcf5ddd06321de397378f39c1f663351a5`，退回候選 `64db9d1c5e6c9b19972ddb4f4d2c534549bcef14`。同步 dev 前的程式及測試到 `236ac523d8248f587fc1f0920f06a2a0618952a1`。正式候選取 [PR #681](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/681) 與同版 handoff。路徑可用 `git diff --name-only 64db9d1c 236ac523` 核對。

### 正式入口重現與邊界

下表後端路徑相對於 `apps/api/src/modules/`，元件相對於 `apps/admin/src/features/`。QA 為 `qa/test_ux_v5_research.py` 的正式 TestClient 路由及記憶體 repository，身分、資料、資格及簽署供應商為合成。數字依序為簽署請求、簽章、發布。DOM 以 JSDOM 載入正式元件並攔截 HTTP，另由 QA 驗證正式路由。

| 獨審觸發情境 | 依據與修正 | 舊版重現 → 修正後回歸 |
| --- | --- | --- |
| 1 UC-06-D 送出後承辦出現標的衝突 | `report_signature/service.py` 的 `receive_analyst_signature` 在建立簽章前以原請求的簽署人和服務身分重查 `research/service.py` 的 `_gate`、`signing_stop`、`_takeover`。待查時主管可改派，接手人限確認現行包 | `test_return_assignee_conflict_before_callback` 原為 accepted。修後衝突、改派未接手兩次回呼均隔離，1／0／0。保留原工作階段和證據參照，確認接手後由供應商再次送達證據並完整重驗，1／1／1 |
| 2 UC-07-A/B 同版重送 B，帶入 A 時間 | `report_signature/service.py` 核對 signed_at 不早於凍結與本次 requested_at，且早於工作階段和報告到期 | `test_return_session_window` 原 accepted → 早於 B 隔離，2／0／0。時窗內簽署，回呼晚到兩小時仍有效，2／1／1 |
| 3a UC-07-B 逾期 worker 查得 verified 後人工查得 failed | `workers/tasks/report_signature/tasks.py` 的 `_reconcile` 與 `report_signature/signing.py` 的 `observe`、`contradicted` 依租戶和原請求合併事實，`postgres_repository.py` 載回內部回執 | `test_return_contradictions[worker]` 原回 failed → unknown、S07.2 mismatch。保留前輪 `after_lookup` 的一般逾期及競態檢查 |
| 3b UC-07-B 取消後同筆成功回呼 | `receive_analyst_signature` 已關閉分支保留相符工作階段的回呼事實。`_signable_version` 拒絕未釐清的矛盾，`research/signing.py` 的 `_blockers` 和 `SigningDesk._blocked` 同步阻擋預覽及候選 | `test_return_contradictions[cancelled]` 原顯示 failed 可重送 → mismatch、禁重送。3a、3b 單筆與獨立批次均 409，1／0／0。無矛盾時重複失敗仍可重試 |
| 4 UC-07-B 舊頁 A 查到新 B | `report_signature/SigningOutcome.tsx` 和 `api.ts` 送顯示的請求 ID，查詢鍵依 ID 保留。`report_signature/http.py` 和 `SigningDesk.query_original` 要求 ID，核對租戶、版、權限與冪等摘要，查詢前及落盤時均定位原筆 | `test_return_stale_query` 原 200 改 B 為 failed → 空命令 422、已取消 A 新查詢 409、跨請求沿用鍵 409，B 仍 waiting。B 本身可查回 failed。同筆重放與 503 重查保留 |
| 5 UC-07-A/D 已到期才預留 | `_signable_version` 與 `request_analyst_signature.reserve` 於初驗及交易內按時鐘核對 valid_until，批次逐項走同一路徑 | `test_return_expired_reservation` 原 202 → 409、零供應商工作階段。`test_return_batch_expires_between_reservations` 首筆後跨過期限，第一筆待查、第二筆 not_sent，只有一個工作階段 |
| 6 UC-06-D 歷史 v1 可確認現行 v2 | `research/ResearchPanels.tsx` 只在所選與現行版一致時掛載 Takeover，`research/service.py` 的 `_case_actions` 同步限縮，保留歷史預覽與比較 | `ux5-research-page.test.mjs` 原歷史頁有接手按鈕 → 無按鈕與輸入欄，切回 v2 後只送 v2 的確認。保留 ETag 與後端目前版本重驗 |

補查 3 的反向競態。worker 或人工查詢開始後另一頁先查回取消，較晚到達的 verified 仍屬原請求。`d456da42` 的 `test_verified_lookup_returning_after_concurrent_cancellation` 兩例失敗（worker skipped、人工丟棄結果）。`93d0971b` 的 `late_success` 保留原筆矛盾，兩例通過且未開第二個工作階段。另在 `6c4eaf23` 確認 S07.1 取消後遇矛盾仍回空 blockers，`236ac523` 補齊預覽及候選。

### 可重跑命令

```bash
export PYTHONPATH=.:apps/api/src
# 329b59c7 只加測試，產品程式與 64db9d1c 相同
python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py -k test_return_
node --test --test-name-pattern='historical version cannot|unknown keeps' tests/modules/{research/ux5-research-page,report_signature/ux5-signing-outcome}.test.mjs
# 補查及回歸
python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/report_signature/test_m07_contract_worker_http.py -k verified_lookup_returning
python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py -k 'return_contradictions and cancelled'
python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/research/test_ux5_review_subflow_behavior.py -k 'uc06_d or signature_pending'
python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py
python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py -k return_batch_expires
python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py -k 'return_stale or return_contradictions or after_lookup or lost_answer or second_attempt_timeout or contradictory_provider'
python3 -B -m pytest -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py -k 'test_return_ or uc07_d_n01 or uc07_a_n01'
node --test --test-concurrency=2 tests/modules/{research,report_signature,decision}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs
node --check apps/admin/tests/research-layout.test.mjs
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --noEmit)
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
python3 -B -m pytest -p no:cacheprovider -q --tb=short --collect-only tests/modules/report_signature/test_ux5_postgres_recovery.py
git diff --check 2a3368bc HEAD
```

### 同步 dev 前的實測紀錄

- `329b59c7` 的 QA 6 failed、2 passed，DOM 2 failed（測試 exit 1）。`c4bc3824` 加上 takeover 正向的 DOM 4 passed。`0d9fd517` 舊頁與第二筆逾時 2 passed，`0ee7d2a7` 到期與時間窗 3 passed，`8337b6a7` 矛盾與前輪競態 8 passed，`f6ddd478` 改派前後 2 passed。
- `f6ddd478` DOM 387 passed、無跳過。研究版面檔僅 node 語法檢查。tsc、契約（335 操作、655 schema、76 事件）、產生器一致性通過。`8694bcbd` QA 全檔當時 44 passed，`97588d03` 增補的批次跨時限 1 passed、研究子流程 9 passed。PG 僅收集 62 例，未啟動資料庫。
- `d456da42` 競態兩例及 `6c4eaf23` 預覽一例均曾 exit 1。`93d0971b` 競態 2 passed、M07 73 passed、查詢組 12 passed。`236ac523` 退修與正常發布、批次組 11 passed。上述通過項均 exit 0，重疊測試未加總。Python 有 Starlette TestClient 棄用警告。

### 同步帳務契約與交審

退修期間 PR 顯示 CONFLICTING，故在新候選鎖定前普通合併 dev。新基底 `6cedab03d3c9bda14ef764d2d8a70116c26b909a`，合併與程式 head `916d1b5b0028c2b8604811e4694a090a738a24d1`，交審再加本文件。

- `api/build_contracts.py` 同時保留 close_key 與 request_key 的格式，執行 `python3 api/build_contracts.py` 重建 OpenAPI、schema-index 與相關產物。合併 `config/rbac-matrix.csv` 兩側權限及 `qa/test-catalog.json` 兩組案例。比對合併兩親的 operation_id、schema 名與驗收 ID 聯集，372 操作、723 schema、263 案例無遺漏。操作和案例每列均與至少一側相同。
- `POST /report-versions/{report_version_id}/signature-query` 現在必填 UUID `signature_request_id`。舊空物件客戶端須同步升級，舊版冪等摘要不可挪到新請求；已更新後台、OpenAPI、操作目錄、合成 fixture、PG 測試及瀏覽器案例。事件格式未因本輪研究調整。沿用現有回執與報告資料型別，無新增 SQL migration，PG 儲存契約補在 `database/proposals/ux-v5/research/report-signature-persistence-contract.md`。
- 合併後重跑上列 M07 73 passed、QA `test_return_ or uc07_d_n01 or uc07_a_n01` 11 passed（34 deselected）、DOM 387 passed（0 skipped）。版面檔語法、tsc、validate_contracts（82 事件，676 正例、681 反例）、check_contract_generator_parity、`python3 scripts/validate_docs.py`、`git diff --check 6cedab03 HEAD` 全部 exit 0。QA 全檔與研究 9 例的結果僅列於同步前。
- `operational_acceptance_sha`、`ux_v5_acceptance_report` 待同候選正式驗收。VM 未跑 Chrome 1440×900、1280×800、PG16 重啟測試、真供應商或正式復原演練。PG16 增加兩例跨重啟矛盾，需 hosted 執行。待公司及法遵核定正式簽署方法、資格、覆核政策與證據保留期。承辦阻擋解除後仍需原供應商再次送達可核驗證據，無人工發布權限。

### PR #681｜UC-07-B 跨程序待簽時間（2026-12-28）

基底 `6cedab03d3c9bda14ef764d2d8a70116c26b909a`，舊候選 `9d599d02fc0e03e99470d5e15926f51087704886`，修正 `2b3ff92fe8ffb2c1f1c97cf6cdbd538cf826a148`。交審提交僅補本紀錄，完整 SHA 見 PR 與 handoff。

| 驗收項 | 依據及修正 | 重現與結果 | 未驗項 |
| --- | --- | --- | --- |
| 原簽署請求跨程序恢復 | `apps/api/src/modules/report_signature/service.py` 的 `request_analyst_signature.reserve` 同步寫報告 updated_at 和請求 created_at。finalize 只推進請求 updated_at。PG 各自讀取 service_updated_at。修正下列測試，以建立時間核對待簽報告，遞增時鐘另驗完成時間較晚。保留全欄位、拒絕重簽、回呼去重及撤銷檢查。 | [PG16 舊版 job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52236260882/job/161535256298) exit 1，61 過、1 敗，報告 .023023Z 與請求 .025025Z 相差 2002 微秒。本機用 m07 記憶體 fixture、take_to_ready_to_sign、_Clock(1) 和正式 request_analyst_signature 重現，舊比對 exit 1，修正後 exit 0，報告與請求建立均 .005005Z，請求更新 .007007Z。 | VM 未啟 PG 或瀏覽器。需新 SHA hosted PG16。未改產品、契約、migration 或畫面。 |
| operational_acceptance_sha | 仍需合併後營運驗收 | 未執行 | 真實外部與復原驗收待辦 |
| ux_v5_acceptance_report | 沿用上方 UC-06、07 與畫面矩陣 | 未產生新報告 | 待同版 hosted 及正式驗收 |

修正提交的命令（Python 3.12，Starlette TestClient 棄用警告）：

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q tests/modules/report_signature --ignore=tests/modules/report_signature/test_ux5_postgres_recovery.py  # exit 0，73 passed
python3 -m pytest -q --collect-only tests/modules/report_signature/test_ux5_postgres_recovery.py  # 62 collected
# hosted PG16 重現
python3 -m pytest -q tests/modules/report_signature/test_ux5_postgres_recovery.py::test_unknown_signature_is_recovered_across_processes_without_a_second_signature
```

## PR #681 獨審退修，回呼早到、補發與歷史檢視（§0.7）

Codex 退回的基準為 `6cedab03d3c9bda14ef764d2d8a70116c26b909a` → `0b5bb49c015f3a632f87666c4657c117b1406595`。本輪沿用上方差異表。程式及測試至 `d1b84729765f9ac5cb68218af4511ef2916f65af`，最後文件提交的完整 SHA 以 PR head 與看板為準。計數依序為請求、簽章、發布件。

| 觸發情境 | 依據及修正位置 | 舊版重現 → 回歸 |
| --- | --- | --- |
| 1. UC-07-B 503 後成功回呼先到，查回同工作階段卻失敗 | M07 `report_signature/service.py` 的 `receive_analyst_signature` 保存待查事件。`signing.py` 的 `observe`、`_facts`、`query_original` 依租戶及原請求留存參照、兩個摘要與證據 ID。僅供應商按原請求查回的參照可綁定。 | `test_manual_evidence_before_query[lost_failed]` 原回 failed。修正後查詢及再查為 unknown，S07.2 顯示 mismatch，單筆和批次 409，(1,0,0)。首次窄測發現重複失敗回呼影響已取消請求，`e1fbe863` 限制已結案時的觀察條件，合法取消、查無、重試均過。 |
| 2. UC-07-B-E01 待找回或 worker 人工對帳期間收到錯摘要 | 同一觀察紀錄比對 M07 固定報告和請求摘要，`contradicted` 持續隔離。重啟沿用 `postgres_repository.py` 讀寫的 `core.idempotency_record` 與 `report.command_response`，未新增 migration。 | lost_bundle 和 worker_content 原回 established。修正後即使再查成功並補送正確回呼也維持 (1,0,0)。兩種合法遲到回呼均 (1,1,1)。PG 新增 `test_manual_callback_survives_restart_before_and_after_lookup` 三例，待 hosted PG16。 |
| 3. UC-07-C／06-D 儲存修復時已失去決策依據 | `research/signing.py` 的 `decision_stop` 核對 M05 案件、來源、候選、事件、標的、投組與 `DecisionResearchPort.stop`。M08 原工作經 `ReplacedPackageGuard.verify`，補發經 `synthetic_projections.recover_signed_publications` 與 `bundle_ready`，S07.2 由 `_reading` 及 `_outcome_blocker` 顯示原因，保留已發布歷史與凍結受眾。 | 舊版撤回、原重試、衝突、採新版皆誤發 (1,1,1)，保留原決策正例過。修正後四例均 (1,1,0)，等待數 1，原因為 decision_ended、decision_conflict 或 decision_version_changed。修復前或後保留原決策皆只交付一次，會員可讀。後者在處置當下已補發，測試改以實際 action 驗證這項副作用。 |
| 4. UC-06-C／D 用歷史 v1 畫面變更 v2 | `research/service.py` 的 `_view` 關閉歷史操作與簽署，歷史 ETag 使用高於兩個 PostgreSQL integer 版次總和的獨立正整數範圍，保留 OpenAPI 格式，`_step` 仍比對現行版。`ResearchPanels.tsx` 的 may 與 `ResearchWorkbench.tsx` 的 current 共同阻擋舊畫面命令。 | 舊 DOM 仍有要求補充和不採用，歷史 ETag 正式 POST 得 201。現行測試確認歷史零命令，直接退回或結案 412，重載現行退回 201 且簽署 409。首次 DOM 整體回歸發現下載舊稿遺失基底，`54cb6a5d` 保留下載來源，回現行必須比較再套入。 |
| operational_acceptance_sha | 待同候選合併與營運驗收 | 尚未取得。 |
| ux_v5_acceptance_report | 待同版繁中四屏 1440×900、1280×800 與正式驗收 | VM 未啟服務、瀏覽器或資料庫。合成身分、來源、簽署商及儲存故障，未驗正式供應商或法遵核定簽署方式。 |

### 命令與結果

Python 3.12，Node 22.23.5。舊版可在隔離副本用上述程式 SHA 的測試檔覆蓋 `0b5bb49c` 後重跑。舊版第一組 3 敗 2 過、第二組 4 敗 1 過、第三組 1 敗、DOM 歷史案例 1 敗，皆 exit 1。歷史與發布重現時 M07 已有本輪觀察紀錄修改，兩處待修產品程式仍與舊版相同。

```bash
export PYTHONPATH=.:apps/api/src
run_research_tests() {
  python3 -B -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider -q --tb=short "$@"
}
run_research_tests qa/test_ux_v5_research.py -k manual_evidence_before_query
run_research_tests qa/test_ux_v5_research.py -k repair_rechecks_decision
run_research_tests qa/test_ux_v5_research.py -k history_cannot
node --test --test-name-pattern='historical preview' tests/modules/research/ux5-research-page.test.mjs
run_research_tests qa/test_ux_v5_research.py -k 'manual_evidence_before_query or repair_rechecks_decision or history_cannot or test_return_ or uc07_b or uc07_c'
run_research_tests qa/test_ux_v5_research.py qa/test_ux_v4_research.py -k 'history_cannot or adjudicates or test_ux_v4_research'
run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
run_research_tests --collect-only tests/modules/report_signature/test_ux5_postgres_recovery.py
run_research_tests tests/modules/agora_review/test_{contract_worker_http,round2_review_regressions,security_automation,uat,ui_contract}.py
run_research_tests tests/modules/research qa/test_ux_v4_recovery.py qa/test_ux_v5_foundation.py qa/test_ux_v5_research.py
node --test --test-concurrency=2 tests/modules/{research,report_signature,decision}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs
node --check apps/admin/tests/research-layout.test.mjs
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --noEmit)
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_docs.py
git diff --check 6cedab03 HEAD
```

- `e1fbe863` 的 M07 73 過、M06 53 過、PG 僅收集 65 例，exit 0。窄測對帳 15 過、發布 9 過。版面測試檔語法通過。
- `54cb6a5d` 的 DOM 388 過，tsc、契約 372 操作／723 schema／82 事件、產生器一致性、文件與差異空白檢查 exit 0。
- 跨模組阻擋來自舊 CI [52238177326](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52238177326)。本機 `54cb6a5d` 執行 `run_research_tests tests/modules/people/test_ux5_subflow_behavior.py -k expired_assignee` 兩敗，`run_research_tests tests/modules/crm/test_ux5_attribution_crm_flows.py -k g14_a_partial_refund` 一敗，皆 exit 1。People 的 at 將 M07 推後五分鐘，`qa/test_ux_v4_people.py:callback_body` 仍取實際時間，簽署早於請求。stdin probe 僅將合成回呼 signed_at 改取 seed.service("M07", "service")._clock()，兩例通過，未放寬產品時間檢查。CRM 以 500 指定首筆認列，退款預覽回 409 refund_allocation_exceeds_source。兩處不在本卡範圍，已請 Supervisor 協調。
- `e1fbe863` 啟動的研究、恢復、基礎與研究 QA 聯測 160 過（574.05 秒）。`d1b84729` 修為數字 ETag 後重跑四項退修及既有簽署例外 31 過，含舊版研究 QA、現行退回及歷史結案防護另 7 過，DOM 388 過，皆 exit 0、0 跳過。Python 僅有 Starlette TestClient 棄用警告。各組有重疊，不相加計數。

## PR #681｜§0.7 People 回呼時鐘與三輪退修交叉驗證

原候選 `4b25ed41907315fe20236898c18da92ec8da79d3`，共同基底 `6cedab03d3c9bda14ef764d2d8a70116c26b909a`。接手時分支、遠端、PR 同版，只有本工作樹的 Codex2 寫入，未追蹤的 apps/admin/node_modules 連結保留。以下增量只動 QA 和本文，產品、契約、migration 均未改。前面各輪的原始反例與修正位置仍適用。

### 四處時鐘核對

- `tests/modules/people/test_ux5_subflow_behavior.py:223` 的 expired_assignee 先用 at 前移五分鐘，再改派並送簽。舊版執行 `PYTHONPATH=apps/api/src:. python3 -m pytest -q tests/modules/people -k expired_assignee --tb=short`，PEOPLE_TRAINING_EXPIRED_OR_MISSING、PEOPLE_INSTRUMENT_CONFLICT 均為 `AssertionError: assert 'quarantined' == 'accepted'`，2 failed, 168 deselected，exit 1。因簽署時間落在替代人請求之前，`qa/test_ux_v4_people.py:callback_body` 只取 M07 service._clock()。同選項用下方 run_research_tests 重驗 2 passed, 168 deselected，exit 0，提交 `ec0d76f090f6b1ec5d5044c505886f8155ee6c4a`。資格失效案例仍先製作回呼再前移時鐘，回呼時重查資格。
- `qa/test_ux_v4_research.py:251` 的 test_research_scope_rebuilds_a_formal_signed_and_auto_published_bundle 在同一個預設時鐘的 platform 送簽及回呼，沒有前移。
- `tests/modules/research/test_ux5_review_subflow_behavior.py` 在 dev:1014、本分支:1370 的 uc06_d_e01 先刻意回填凍結前時間並驗隔離，重新送簽後成功回呼用 utc_now()，未前移 M07。
- `apps/api/src/longhao_platform/synthetic_seed.py:516` 的 publish_research 在預設時鐘連續送簽與回呼。People 的 frozen_report 在送簽前就攔截並離開，前移後另走 callback_body。完整 demo 使用新 fixture。未發現現有呼叫在該行配合前移 M07 的情況，若未來直接在前移宿主執行完整 seed，仍有偏差風險。以上三處保留原碼。
- `apps/api/src/modules/report_signature/service.py:receive_analyst_signature` 仍要求不早於凍結與本次請求、不晚於服務時間、嚴格早於工作階段及報告期限。新增 `qa/test_ux_v5_research.py:test_callback_rejects_out_of_window_signature`。初測三例取值漏租戶鍵，KeyError，改按正式 (tenant_id, request_id) 取值後三例過，未將測試錯誤計作產品重現。

### 交叉順序與退修逐項重驗

數字依序為 M07 signature_requests、signatures、M08 publications 的筆數。Desk.count 讀兩個 repository 的快照。查詢成立仍須驗證回呼。測試名省略 test_ 前綴，人工查詢和 worker 查詢各自走正式入口，供應商為合成。

| 原退修與案例 | 先後順序 | 結果與筆數 |
| --- | --- | --- |
| 3222d4a8 #1 failed_callback_after_lookup | 查成立 → 失敗回呼 → 成功回呼 → 重送 | 矛盾隔離，409，1/0/0。未查成立且只有失敗回呼，重新確認後 2/0/0 |
| 3222d4a8 #2 expiry_after_lookup | worker 取得舊 pending → 人工查成立或成立再失敗 → worker 寫回 | 兩種均跳過，1/0/0。一般逾期可重送，2/0/0 |
| 3222d4a8 #3 uc07_b_n01、single lost | 回應遺失 → 查詢逾時 → 查成立 → 成功回呼 | 原筆 1/0/0 → 1/1/1。查無、失敗或取消後明確重新確認並成功為 2/1/1 |
| 64db9d1c #1 return_assignee_conflict_before_callback | 送簽 → 承辦衝突 → 成功回呼 → 改派未接手再回呼 → 接手確認再回呼 | 前兩次隔離 1/0/0，確認後重驗 1/1/1。People eligibility_expires 在請求後資格失效仍隔離，1/0/0 |
| 64db9d1c #2 return_session_window、out_of_window_signature | A 取消 → B 帶 A 時間，或 B 時窗內簽署但回呼晚兩小時 | 前者 2/0/0，後者 2/1/1。單次送簽前一秒、超前服務一秒、恰到期各 1/0/0 且 signed_at_out_of_window |
| 64db9d1c #3 return_contradictions | worker 查成立 → 人工查失敗，或查取消 → 成功回呼 | 單筆及批次不可再送，1/0/0。取消後重複失敗無矛盾，可確認再送 2/0/0。反向競態由 M07 verified_lookup_returning_after_concurrent_cancellation 的人工及 worker 兩例驗證 |
| 64db9d1c #4 return_stale_query | 取消 A → 送 B → 舊頁查 A、沿用 A 鍵查 B → 正確查 B | 空命令 422，舊筆與錯鍵 409，B 維持等待直到查回失敗，2/0/0 |
| 64db9d1c #5 return_expired_reservation、return_batch_expires | 預留前過期，或批次第一筆後過期 | 0/0/0 或 1/0/0，第二筆未送 |
| 0b5bb49c #1–2 manual_evidence_before_query | 回應遺失 → 先到成功回呼 → 查失敗，或遺失／worker 待查 → 整包／正文摘要錯 → 查成功再補正 | 三種矛盾均持續隔離 1/0/0。兩種相符回呼在找回原筆並重驗後 1/1/1 |
| 0b5bb49c #3 repair_rechecks_decision | 成功回呼 → 儲存阻塞 → 撤回、原重試、衝突或採新版 → 儲存修復 | 四例維持 1/1/0。保留原決策可恢復至 1/1/1 |
| UC-07-D uc07_d_n01_and_e01 | 明列批次及排除 → 冪等重播 → 一成功一失敗 | 2/0/0 → 2/1/1，排除項未送 |

其餘退修逐項對照：3222d4a8 #4 analyst_adjudicates_existing_report 與 analyst adjudicates 驗原問題退回、跨職務拒絕及確認後可簽。#5 bounded batch 驗 20、21、199 個其他候選及替換排除。64db9d1c #6 historical version cannot 驗歷史頁不能接手新版。0b5bb49c #4 history_cannot_return_current_version 與 historical preview 驗歷史頁無命令、舊 ETag 退回或結案均 412，現行退回後不可送簽。

反向補查（`311e992abb3c448c1600add8fb415423151fdaba`）：manual_evidence_before_query 的 lost_failure_first 及 worker_failure_first 分別在回應遺失、worker 轉人工後，讓失敗回呼先於人工成功查詢。兩次查詢仍 unknown，正確成功回呼仍隔離，單筆和批次重送均 409，均為 1/0/0。此組 7 過。

### 候選增量差異與未驗原件

沿用文首逐步差異、例外和畫面狀態表，以下為本次重跑後的判定。「已符合」限合成環境及元件行為。產品程式與原候選相同。

| 範圍 | 判定 | 本輪覆核 |
| --- | --- | --- |
| UC-06-A | 已符合 | DEV-6 直接採用、必要覆核、原稿簽發及 G1 退回來源 |
| UC-06-B | 已符合 | G2 下載稽核、G3 關鍵差異、G4 私密資料阻擋、舊基底與版本保存 |
| UC-06-C | 已符合 | G5–G8 退補、未解問題延續、再覆核、拒絕該版及整案不採用終態 |
| UC-06-D | 已符合 | G9–G11 重大變更、衝突、改派與確認接手。People 測試時鐘原需修改，已修正 |
| UC-07-A | 已符合 | 本人確認、確切版本、簽章與發布各一次、可讀及權限隔離 |
| UC-07-B | 已符合 | 上表雙向矛盾、未知、原筆查詢及安全重試 |
| UC-07-C | 已符合 | 儲存或決策阻塞、恢復不重簽、改版不補發舊包 |
| UC-07-D | 已符合 | 具名批次、排除理由、重播、未送項及部分失敗 |
| S06.1 | 行為已符合，缺 Windows 原件 | 原稿、來源不足、第二覆核、版本更新、資格／衝突 |
| S06.2 | 行為已符合，缺 Windows 原件 | 解析失敗、舊基底、無實質差異、私密範圍不符 |
| S07.1 | 行為已符合，缺 Windows 原件 | 準備、驗證失敗、版本變更、資格／覆核不足 |
| S07.2 | 行為已符合，缺 Windows 原件 | 成功、未知、失敗／取消、發布阻塞與恢復 |

### 本輪命令及實測

Python 3.12 使用前節定義的 run_research_tests，逐路徑分程序執行，PG 測試使用既有 pgserver 0.1.4 的 PostgreSQL 16.2 隔離 fixture、正式 migrations 及各模組 proposals。Node 22.23.5 使用 JSDOM，無瀏覽器伺服器。八組最後結果共 613 過，皆 exit 0，無失敗、錯誤或略過，僅 TestClient 棄用警告。

| run_research_tests 參數 | 執行版 | 過／敗／略過 |
| --- | --- | --- |
| tests/modules/people | ec0d76f0 | 170/0/0 |
| qa/test_ux_v5_people.py | ec0d76f0 | 10/0/0 |
| qa/test_ux_v4_people.py | ec0d76f0 | 12/0/0 |
| qa/test_ux_v5_research.py | 311e992a | 61/0/0 |
| qa/test_ux_v4_research.py | ec0d76f0 | 5/0/0 |
| tests/modules/research | ec0d76f0 | 59/0/0 |
| tests/modules/report_signature | ec0d76f0 | 138/0/0 |
| tests/modules/agora_review | ec0d76f0 | 158/0/0 |

研究 v5 QA 原 ec0d76f0 為 56 過，`8bff50e39f59817a1672c925c8557740d55238e2` 59 過，最終 61 過，不重複加總。ec0d76f0 後僅研究 v5 QA 和本文變更。下列第一行 ec0d76f0 實跑 388/0/0，第二行 311e992a 僅語法檢查，均 exit 0。

```bash
node --test --test-concurrency=2 tests/modules/{research,report_signature,decision}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs
node --check apps/admin/tests/research-layout.test.mjs
```

合併前唯一同步等待項為 UX5-ATTRIBUTION-DEV-17 的 PR #692，未改 CRM。以上為本地提交，未鎖交審 SHA。同步後須核對 PR #681 head 與快速檢查，再由 Codex 一輪列齊發現，核准後同版完整檢查。正式簽署方式、真實供應商、第二覆核適用條件仍 TBD，合成核驗不代表法遵核定。

- `operational_acceptance_sha` 缺。須在本卡合併後以 merge SHA 重跑受影響的營運驗收。
- `ux_v5_acceptance_report` 缺。上述四屏各缺合併版 Windows 繁中 1440×900 與 1280×800 原件。本 VM 未啟動瀏覽器或產品服務，待合併後在 PR 逐項附 SHA 和驗收結果再登錄。

## PR #681，Codex 對 81ce8e17 的四項退修

本輪沿用前面的 UX4 差異表與 S06.1、S06.2、S07.1、S07.2 驗收項。審查基準 dev `640649903569935fa3451967f363dddb0c3f2010`，退回候選 `81ce8e17cd6c4f0ccab8a49a980d0282839a7b00`。本輪最後程式與測試為 `0ce455e0b039337fb9829b879dee459bfd90241a`，交審 SHA 以本節所在提交與同版 handoff 為準。所有筆數依序為 M07 請求、M07 簽章、M08 發布。記憶體測試使用 TestClient、合成帳號、合成供應商與正式命令，故障以中斷存檔、回應、可讀服務或破壞測試庫連結注入。

| 退修觸發與畫面 | 程式依據和修正 | 原版重現 → 修後證據 |
| --- | --- | --- |
| 1　UC06-C、07-A 退修問題未落檔或與送簽交錯 | `research/service.py` 的 `step`、`_step` 用既有 `hold_research` 序列化問題寫入與 M07 預留、核驗。先存問題，再由 M06 檢查承辦人、CAS 與提交。失敗時依租戶、操作者、命令鍵和版本查 M06 收據，未提交才撤銷暫存問題。 | `test_repair_return_retry_and_sign_order` 原鍵原快照 412 → 存檔逾時 503、原 ETag 不變、重送 201。另在 fa9f7df2 注入 M06 提交後遺失回應，原為 503，0ce455e0 核對收據後 201。S06.1 僅有一個未解問題。兩種順序由 `test_repair_concurrent_return` 暫停正式命令並觀察競爭鎖，退修先行送簽 409、0/0/0，送簽先行退修被拒且核驗通過。 |
| 2　UC06-A、07-A/D 前版不存在、M08 寫入中斷或建議缺失 | `research/service.py` 的 `set_publication_scope` 將連結寫入交給 `report_signature/service.py:create_report_version` 在報告提交前呼叫。M08 驗證同系列前版，固定報告與建議 ID 供原操作恢復。`research/http.py` 在 M07 外層持有 M08，`_linked_recommendations` 核對所有建議、來源、通路、租戶和反向報告連結。涵蓋凍結、資格預覽、單筆、`report_signature/signing.py` 候選與批次、回呼核驗。`SignWorkspace.tsx` 比對具體建議和訊息，`research/signing.py:bundle_ready` 檢查完整集合。 | `test_repair_scope_retry` 原 422 或逾時都留兩版 → 保留一版可修正，亦覆蓋 M08 已寫入但回應遺失，恢復後僅一建議、1/1/1。錯連結凍結 409，合法延續通過。`test_repair_missing_link` 原空包無阻擋 → S07.1 顯示阻擋，候選 research_blocked，單筆和批次 409、0/0/0。JSDOM 空包未曾阻擋 → 無法確認。 |
| 3　UC07-B 已隔離的成功回呼原鍵重送 | `report_signature/signing.py:may_reverify` 要求原請求仍待確認、同 session、無矛盾及後續查回成立。`service.py:_run_command` 先驗原鍵與完整請求雜湊，重跑相同核驗流程，原回應維持 quarantined，另存 reverify_analyst_signature 收據與稽核。`postgres_repository.py` 讀取該操作。 | `test_repair_original_callback` 原兩次重送仍 1/0/0 → lookup 單獨仍 1/0/0，原事件、證據、鍵搭配新 webhook 認證重送兩次後 S07.2 verified，僅一筆 accepted、1/1/1。錯摘要持續 mismatch、1/0/0。需實際重送原證據，查詢本身不能發布。 |
| 4　UC07-C 已簽後讀取服務故障 | `research/signing.py:_reading` 處理 M08 與 M09 查讀逾時、依賴不可用，保留既有 `_outcome_blocker` 的處理角色與發布入口。 | `test_repair_reading_outage` 原 TimeoutError 穿透 HTTP → TimeoutError 與 M09 DependencyUnavailableError 均保留 S07.2 verified、原證據、blocked、report_not_readable，恢復後 readable，1/1/1。 |

### 重跑與結果

從本工作樹根目錄執行。舊版 Python 重現用 `c5af1f84cea6c6e26e47f926d5601f7f5226fa83`（81ce8e17 只加案例），UI 重現用 c31a2717 加 000a83d1 的測試檔。各輪案例有重疊，勿加總。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
run_research_tests() {
  python3 -B -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider -q --tb=short "$@"
}
run_research_tests qa/test_ux_v5_research.py -k test_repair
node --test --test-name-pattern='no concrete advice' tests/modules/report_signature/ux5-signing-outcome.test.mjs
run_research_tests qa/test_ux_v5_research.py -k 'repair_return or repair_concurrent' -p tests.modules.research.lock_trace
run_research_tests qa/test_ux_v5_research.py -k 'repair_scope or repair_missing or changed_content_needs' -p tests.modules.research.lock_trace
run_research_tests qa/test_ux_v5_research.py -k repair_original_callback
run_research_tests qa/test_ux_v5_research.py -k repair_reading_outage
run_research_tests qa/test_ux_v5_research.py tests/modules/research/test_ux5_lock_order.py -k '(test_repair and not rechecks_decision) or every_research_step' -p tests.modules.research.lock_trace
run_research_tests qa/test_ux_v5_research.py -k repair_return_retry
run_research_tests qa/test_ux_v5_research.py tests/modules/research/test_ux5_review_subflow_behavior.py -k 'repair_return_retry or repair_concurrent or analyst_adjudicates or return_supplement_rereview or manual_evidence_before_query'
run_research_tests qa/test_ux_v4_research.py qa/test_ux_v4_member_research.py
run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
node --test --test-concurrency=2 tests/modules/{research,report_signature,decision}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs
(cd apps/admin && ./node_modules/.bin/tsc -b)
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_docs.py
git diff --check 81ce8e17
```

- 修前 Python 6 失敗、5 過、56 未選，exit 1，預設 SafeLoader 與 CSafeLoader 結果一致。UI 空包 1 失敗，exit 1。額外 M06 遺失回應案例以 fa9f7df2 程式加 0ce455e0 的測試重現，1 失敗、70 未選，exit 1。
- 窄測依序為 6da3c2a4 三例、c31a2717 四例、74e1b7c7 一例、f800688c 一例，均 exit 0。fa9f7df2 合跑回歸及鎖序 11 過、76 未選，97 組鎖序、0 循環。M07 73 過。000a83d1 Node 389 過，含 S07.1 空包。均無失敗或略過。
- 0ce455e0 的退修、M06 遺失回應、雙向鎖序、問題解除和原筆對帳 12 過、90 未選，UX4 研究與會員權限 10 過，兩組均 exit 0，無失敗或略過。
- TypeScript、文件、契約（372 操作、723 schemas、82 事件）、SQL 語法（14 檔、2819 敘述）、差異空白檢查皆 exit 0。公開 API、事件與資料表無變更，既有 `0001_domains.sql` 的收據唯一鍵包含 operation。未執行 PG、RLS、跨程序重啟或真實外部供應商驗收。M07 與 M08 在此為本地組裝，遺失回應依同一操作恢復，未驗跨庫分散式交易。正式簽署方法及第二覆核政策仍待核定。
- `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均待合併後同版驗收。本 VM 禁止啟動產品及瀏覽器測試服務，未取 1440×900、1280×800 四屏實機證據。JSDOM 只驗互動，完整 CI、合併和驗收由候選流程登錄。

## PR #681｜6041d2cb 獨審後六項退修（2026-12-29）

Codex 獨審基底 `640649903569935fa3451967f363dddb0c3f2010` → `6041d2cba58e5c223495a8ac31b90fdfd3e35bfe`。本輪程式與測試頭為 `1f21019df4288668010e6d23aff12e53bd17564a`，交審 SHA 另見 PR 與同版 handoff。沿用前節 UC-06-A 至 D、UC-07-A 至 D 與四屏差異表。這次只改後端行為及測試。依 440793a2 的 UC-06-C/D、UC-07-A/B/C，問題解除、改派接手、本人核驗與會員可讀分開判斷。以下路徑相對於 `apps/api/src/`，案例都在 `qa/test_ux_v5_research.py`。數量依序為請求／簽章／發布。

| 觸發與畫面 | 程式依據與修正邊界 | 修前 → 修後 |
| --- | --- | --- |
| 1　S06.1 專業覆核退回，問題登錄逾時 | `modules/research/service.py:review/_review` 在 `hold_research` 內先存問題，M07 拒絕時移除暫存。遺失回應查租戶、操作者、操作、鍵及檢查表資產對應的 M07 收據。 | `test_revision_evidence[return]` 原先 500。登錄前中斷留下 changes_requested、零問題、重試 412。修後中斷 503、仍 draft，原鍵可重試。登錄後拋錯也回滾，M07 已提交後拋錯仍回 201，原鍵只見一筆問題。S06.2 新版雙覆核未解題仍擋範圍 409、0/0/0。 |
| 2　S06.1 同題二次退回 | 同一 `_review` 用案件、版本、外層命令鍵產生內層鍵，保留外層內容指紋與 maker/checker。 | `test_revision_evidence[rounds]` 兩輪不同補件、相同退回文字，原第二輪 409 idempotency_conflict → 各輪 201、原鍵 replay=true，原問題回到 open。 |
| 3　S06.1 不採用 | 同檔 `_step` 將 CLOSURE 納入 M06 提交前暫存，沿用 M05 已拒絕時按原命令續辦與簽署互斥。 | `test_revision_evidence[close]` 原先 500、closed 無理由、重試 412 → 503 未結案，原快照及鍵可恢復。提交後回應逾時仍回 201，重放保留唯一理由、時間與停止版本。 |
| 4　S07.2 回呼隔離後改派或改派後隔離 | `modules/report_signature/signing.py:may_reverify` 與原筆查詢每次新查成立推進請求版本。`service.py:_run_command` 以原鍵、請求與該版本分開保存重驗收據，保留原 webhook 回覆，重跑資格、內容與接手檢查。 | `test_revision_reverify_after_takeover` 正常送簽後改派、503 後先查再改派並再次隔離，原兩組均卡 1/0/0 → 接手後未再查或只查仍 1/0/0，新認證原事件原鍵重送兩次只一筆 accepted、1/1/1。既有錯摘要和矛盾隔離案例保留。 |
| 5　S07.2 已發布、會員報告登錄逾時 | `longhao_platform/synthetic_projections.py:project_publication_to_m09/recover_publication_reading` 最後才提供發布快照，避免提早終結交付。tick 針對尚無 M09 收據的原事件，用 M07 簽署與撤銷資料、原件重算摘要、M05 來源、M08 readable_publication 與凍結受眾重驗，交還原 M09 consumer 核對資格及去重。 | `test_revision_restore_reading` 連續五次 tick 故障時 report_not_readable、waiting_basis。原先恢復後仍 403 → 有效會員 200、交付一筆、1/1/1。撤銷或新版取代均 403、零交付。額外損毀原件測試發現只比對資產摘要仍會登錄，修後拒絕登錄及交付。 |
| 6　S07.1 工作清單與送簽並行 | `modules/research/http.py:OrderedResearchQueue.signing_work` 在組裝時套同一 M08 guard，再由既有 People 查 M07，保留即時授權與建議連結查核。未改 People 檔案。 | `test_revision_people_signing_order` 雙 TestClient 同版 GET 和 POST，原 Probe 在 M08 等 M07 逾時，96 組鎖序有 2 條成環 → 200 與 202，無逆序。缺建議連結仍拒絕單筆與批次簽署。 |

### §0.7 重跑證據

在下述提交的獨立檢出執行。使用記憶體 TestClient、合成角色、簽署供應商與會員，僅對指定儲存或回覆注入故障。測試分組有重疊。

```bash
export PYTHONPATH=.:apps/api/src
run_research_tests() {
  python3 -B -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider -q --tb=short "$@"
}
run_research_tests qa/test_ux_v5_research.py -k test_revision_ -p tests.modules.research.lock_trace
run_research_tests qa/test_ux_v5_research.py -k 'revision_restore or revision_reverify'
run_research_tests qa/test_ux_v5_research.py -k 'revision_reverify or repair_original_callback'
run_research_tests qa/test_ux_v5_research.py -k revision_restore -p tests.modules.research.lock_trace
run_research_tests qa/test_ux_v5_research.py -k 'revision_restore and (damaged or replaced)'
run_research_tests qa/test_ux_v5_research.py -k 'test_revision_ or test_repair_' -p tests.modules.research.lock_trace
run_research_tests tests/modules/research qa/test_ux_v{4_recovery,5_foundation,5_research,4_research,4_member_research}.py -p tests.modules.research.lock_trace
run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
run_research_tests tests/modules/agora_review/test_{contract_worker_http,round2_review_regressions,security_automation,uat,ui_contract}.py
run_research_tests qa/test_ux_v4_people.py
run_research_tests tests/modules/legendflow_delivery/test_ux5_{common_report_access,report_eligibility}.py
node --test --test-concurrency=2 tests/modules/{research,report_signature,decision}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs
(cd apps/admin && ./node_modules/.bin/tsc -b)
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_docs.py
git diff --check 6041d2cb
```

- 第 1 組在僅加測試的 3cbf2cd2 四例全敗，exit 1。4f3b4809 四例全過、95 組鎖序零循環，exit 0。另以 `python3 -Bu -` 重跑 return/close，將 outage 的 TimeoutError 移至呼叫 register **之前**，由 workspace 讀 stage、由 M07 repository.snapshot 讀版本狀態。初版探針誤讀畫面 status，KeyError 後停止（143），更正後 6041d2cb 的 service.py 與 1f21019d 分別為 500/412 與 503/201，兩組探針 exit 0。
- 第 2 組在 0d482236 三敗、一個撤銷對照通過，exit 1。第 3 組 29b9a71e 四過，第 4 組 dd20d73d 二過、105 組鎖序零循環，exit 0。第 5 組 e9152d01 取代通過、損毀失敗，exit 1。第 6 組 1f21019d 新舊退修合跑 25 過、56 未選、105 組鎖序零循環，exit 0。
- dd20d73d 分跑 M07 73 過、M06 53 過、People 12 過、M09 69 過、Node 389 過，均 exit 0。TypeScript、契約（372 操作、723 schemas、82 事件）與 SQL 語法（14 檔、2819 敘述）均 exit 0。無 API、事件、DB 欄位與 migration 變更，重驗沿用 core.idempotency_record 及 report.command_response，未驗 PG/RLS 或跨程序故障。
- `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 待同版流程。未啟動 VM 瀏覽器服務，1440×900 四屏、真實供應商及外部交付待驗。回復僅涵蓋本機合成事件、記憶體儲存及同一程序。正式簽署方法、覆核政策仍待核定。完整 CI、獨審與合併由候選流程登錄。
- 第 7 組完整回歸在 dd20d73d 為 193 過，在 1f21019d 含取代與損毀為 195 過。兩次都記錄 120 組鎖序、零循環，exit 0。各有一則 Starlette TestClient 的 httpx 棄用警告，未略過案例。文件與 diff --check 通過。PR #681 的交審頭只再補本節驗證紀錄。

### PR #681 Codex 獨審退修 e78edf5db84789285b70775c9b23d8252ee0fe82

共同基底 640649903569935fa3451967f363dddb0c3f2010。沿用上節 run_research_tests，測試檔 qa/test_ux_v5_research.py。以下是新的觸發點，保留前輪證據。

| 觸發與設計 | 舊版定位與測試 | 修正邊界 |
|---|---|---|
| 1 UC07-C 建單或送前 content_sha256 逾時 | test_retry_readability[1,2] 皆 suppressed，M09 plugin.guard_delivery 將 OSError 當成禁止 | 保留原受眾、原包、送前重驗，暫時失敗可恢復。M09 寫入需 Supervisor 協調 |
| 2 S07.2 尚無送達回執 | revision_restore_reading[None] 的 accepted 被 research/signing._delivery 計為 delivered | 依 M09 訊息及簽章回執區分進行中和送達 |
| 3 UC06-D 改派往返 | retry_assignment[roundtrip,pending]，_takeover 只認人和版本 | M06 本輪改派與接手證據綁定，沿用 signing_stop |
| 4 UC06-D 接手存證中斷 | retry_assignment[takeover]，_step 在 M06 提交後才寫入 | hold_research 下同成敗 |
| 5 UC06-A/B/C 建版中斷 | retry_evidence[provenance,adopt,revise]，upload 在 M07 提交後補問題 | 原稿及回覆與建版一致 |
| 6 UC06-C 回應讀取中斷 | retry_evidence[return,close]，_review、_step 於 _view 後才留下收據 | 原鍵續取，保留授權與版本檢查 |

#### 本輪實測

測試提交 d9cc43756e363b953a290ad63e369a304d29f31f 只增案例及證據，產品碼同 e78edf5d。下列命令沿用本文件 962 行的 PYTHONPATH 與 run_research_tests，目錄為本工作樹根。HTTP 用記憶體 TestClient，僅對指定的讀取或寫入注入逾時。回執由 M09 合成 webhook 驗章，未接觸會員或真實傳送端。

| 項目 | 版本、結果與限制 |
|---|---|
| 1 建單及送前 | d9cc4375 的第 1 組 3 敗（pytest exit 1），含兩筆 suppressed 和下列第 2 項。尚未修改 M09。workers/tasks/legendflow_delivery/consumer.py 的 consume 對 prepare_dispatch 的 DependencyUnavailableError 已有 retry 分支。送前則需 service.py 重試同 job，維持當下資格及內容重驗。不能在 synthetic_projections.py 用已終止的訊息猜測逾時。已請 Supervisor 協調 plugin.py 與 service.py。 |
| 2 送達 | c663fa5a 的 research/signing.py 以 waiting 計 queued、accepted、sent，僅 delivered 算送達。第 3 組 4 過，第 4 組 SignScreen 兩態 2 過，均 exit 0。_check_receipts 核對同一 publication 的唯一訊息、delivered_at 及 sent、delivered 回執。 |
| 3、4 改派 | d9cc4375 第 2 組 8 敗（pytest exit 1，含下列 5、6）。M06 3→4 未留證、改派往返可簽 202、待查回呼 accepted。49c47850 第 5 組 6 過，97 組鎖序零循環。research/service.py 以 M06 成功 assign_review_case 收據的 aggregate_version 識別交接，在 hold_research 下先存證再做 CAS。第 8 組再測凍結、單筆、批次及回呼拒絕。 |
| 5 建版 | d9cc4375 採用時來源存證、解題存證及修訂上傳回覆存證三次 500→412。6bd8ce4e 於 M07 InMemoryRepository.draft_transaction 以既有 copy-on-write 狀態回滾未完成的建版與收據，研究端清理新增的工作區資產。第 6 組 3 過，48 組鎖序零循環。第 8 組核對前後版本與原稿、問題狀態及原鍵 503→201。 |
| 6 回應中斷 | d9cc4375 退回及結案各 500→412。8f5baa17 在 _committed_view 組裝前保留指紋，原鍵重驗授權後重建，無第二次寫入。第 7 組 8 過，48 組鎖序零循環。d81519d0 第 8 組 9 過，95 組鎖序零循環，含換內容 409、過版新鍵 412、原鍵重取 201。第 5–8 組皆 exit 0。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 兩者均待同版驗收。此輪無契約、事件或 migration 變更。沿用 M06 review.command_response；記憶體復原不涵蓋重啟、外部物件存放區清理、PG 或 RLS。VM 禁止啟動服務，未跑 1440×900 瀏覽器或真實供應商。正式簽署方法與覆核政策仍待核定。 |

```bash
run_research_tests qa/test_ux_v5_research.py -k 'retry_readability or (revision_restore and None)'
run_research_tests qa/test_ux_v5_research.py -k 'retry_evidence or retry_assignment'
run_research_tests qa/test_ux_v5_research.py -k 'revision_restore or publication'
node --test --test-name-pattern '依回執' tests/modules/report_signature/ux5-signing-outcome.test.mjs
run_research_tests qa/test_ux_v5_research.py -k 'retry_assignment or reassignment_after or revision_reverify' -p tests.modules.research.lock_trace
run_research_tests qa/test_ux_v5_research.py -k 'retry_evidence and (adopt or provenance or revise)' -p tests.modules.research.lock_trace
run_research_tests qa/test_ux_v5_research.py -k 'retry_evidence or revision_evidence' -p tests.modules.research.lock_trace
run_research_tests qa/test_ux_v5_research.py -k 'retry_evidence or retry_assignment' -p tests.modules.research.lock_trace
```

8f5baa17 依上節分跑 M07 73 過、M06 53 過、People 12 過、M09 69 過、Node 391 過（含 SignScreen 兩態），均 exit 0。另在 apps/admin 執行 ./node_modules/.bin/tsc -p tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null 及 tsconfig.node.json 同參數，均 exit 0。d81519d0f2e2fe9a5493a2647f2e0116c5425c89 僅再加強 QA。validate_contracts.py、validate_docs.py、validate_sql.py 及 git diff --check 64064990 HEAD 均 exit 0，372 操作、723 schemas、82 事件、14 SQL 檔 2819 敘述。以 python3 -B、runpy.run_path('api/build_contracts.py') 攔截 Path.write_text 比對現有 169 份產物全部相同，exit 0。

研究回歸分兩個程序執行，產品及案例同 d81519d0f2e2fe9a5493a2647f2e0116c5425c89，後續僅補文件。兩組各一則 Starlette TestClient 的 httpx 棄用警告，未略過。鎖序依程序計算，未合算。

- `run_research_tests tests/modules/research qa/test_ux_v{4_recovery,5_foundation,4_research,4_member_research}.py -p tests.modules.research.lock_trace` 114 過，119 組鎖序零循環，541.66 秒，exit 0。
- `run_research_tests qa/test_ux_v5_research.py -p tests.modules.research.lock_trace` 90 過、2 敗，105 組鎖序零循環，458.60 秒，exit 1。僅 test_retry_readability[1] 與 [2] 失敗，實際皆為 suppressed，預期 accepted。第 1 項仍待 M09 範圍協調，未交審。

#### 第 1 項補驗，UC-07-C 逾時與拒絕的分界

共同基底沿用 640649903569935fa3451967f363dddb0c3f2010。根目錄沿用上節 run_research_tests。僅修改 qa/test_ux_v5_research.py 與本文件，產品、契約、資料庫與畫面未變。

| 版本與命令 | 結果與限制 |
|---|---|
| 3438b4047eac699ce24ee60562ada4d1917f6796 `run_research_tests qa/test_ux_v5_research.py -k retry_readability` | 2 敗、90 未選，exit 1。兩次皆見 suppressed，預期 accepted。 |
| 1704235d75aa3e0f3e5da5955d64eb43f5c184ef `run_research_tests qa/test_ux_v5_research.py -k 'retry_readability or digest_mismatch_stays_suppressed'` | 2 過、2 敗、90 未選，exit 1。兩個摘要不符案例均維持 report_not_readable、零次送出。兩個逾時案例在 _check_receipts 仍為 suppressed，未能驗到恢復後單次送出與回執。兩輪各有一則 Starlette TestClient 棄用警告。 |

`_check_readability_fault` 在合成報告存取端第一次（建單前無 job）或第二次（送前已有 job）讀取注入單次錯誤，記錄合成通道實際呼叫，送前案例比對 job 與 message ID。推進 M09 測試時鐘 3 秒跨過 _fail_job 首次 2 秒退避，再跑 6 次 tick，未改佇列或強制到期。S07.2 仍須分辨交付等待與已送達。

待 Supervisor 核對並加入 `apps/api/src/modules/legendflow_delivery/plugin.py` 與 `apps/api/src/modules/legendflow_delivery/service.py`。guard_delivery.readable 的 OSError 分支會吞掉 TimeoutError。建單須讓 prepare_dispatch 的暫時失敗進入 M09EventConsumer.consume 的 retry 分支，送前須經 mark_sending 重驗租約後保留同一工作重試，不能將摘要不符的終態重新排程。另需回歸 report_readable 在重新傳送及授權檢查的呼叫端。未交審，operational_acceptance_sha 與 ux_v5_acceptance_report 仍待同版驗收，未執行瀏覽器或外部整合。

#### UC-07-C 第 1 項，逾時後內容變動

在 3c6a282c818149457d1996770274881e4b5d17c8 上新增 qa/test_ux_v5_research.py 的 test_retry_readability_rejects_changed_digest。基底 640649903569935fa3451967f363dddb0c3f2010，測試提交 ba2c957d5a7ba1a118014d522355e7049fcb46d4。沿用前述 run_research_tests，合成存取端在建單或送前逾時一次，之後固定回傳不符的摘要。

`run_research_tests qa/test_ux_v5_research.py -k 'retry_readability or digest_mismatch_stays_suppressed'` 執行 26.88 秒，exit 1，2 過、4 敗、90 未選，一則 Starlette 棄用警告。直接摘要不符兩例過。逾時後內容正確兩例仍被 suppressed。新兩例雖零送出，但跨退避後讀取總次數仍各為 1、2，均停在逾時那次，未重驗變動摘要。修復須同時通過六例。

M09 service.py 的 _check_original_link 已將 DomainError 轉為 unavailable，重新傳送檢核亦捕捉 DomainError 並停止。prepare_dispatch 與送前 mark_sending 仍需區分相依服務逾時與確定拒絕。origin/dev eae02b94f4511613b7f58ab04f462a0bb86a3b3a 自共同基底未變更 M09，UX5-DELIVERY-DEV-20 的可寫範圍未含上述兩檔。待 Supervisor 依 §0.7 核對並擴原卡範圍。本輪僅測試及證據，未改產品、介面、契約或 migration。未執行瀏覽器、PG 或外部供應商驗收。兩項 required_acceptance 仍待同版驗證。

## PR #681 第六輪續修與 UC-07-C 依賴中斷

Codex 獨審來源為 e78edf5db84789285b70775c9b23d8252ee0fe82，續作起點 cdbfea28cc42b171880b2421df3056c44def8484。普通合併 dev eae02b94f4511613b7f58ab04f462a0bb86a3b3a 至 2c7b57b2abd2e690e9fca2ced713d50de21dae5a。下列變更以該合併點為基準，產品與測試止於 63dc5a332c7a39112eb15c30d241d16756b96051。最終候選以 PR head 和 handoff 的完整 SHA 為準。

### 建單、送前、死信與拒絕的分界

- M09 `apps/api/src/modules/legendflow_delivery/plugin.py` 的 `SyntheticReportEligibility.guard_delivery.readable` 每次重新取得快照、簽署證據、會員權益及主／附屬報告摘要。OSError（含逾時與斷線）轉為 DependencyUnavailableError，既有同型錯誤直接外拋。無共讀政策時依原受眾驗證。若有共讀回執卻與簽署包不符，`_common_grant` 以 ValueError 拒絕，不能降級為無政策或重試。
- 同目錄 `service.py` 的 `prepare_dispatch` 在本地交易前完成可交付者的權益、許可及可讀檢查。中斷由 `workers/tasks/legendflow_delivery/consumer.py` 的 `M09EventConsumer.consume` 回 retry，無部分投影、訊息、工作或 applied 收據。M08 凍結的排除名單沒有即時權益投影，直接保留原拒絕原因。
- `process_job.mark_sending` 於外部讀取後再跑 prepare，重驗租約、收據、撤回、撤權與原工作。中斷時以 `_fail_job` 在同一工作退避 2、4、8、16 秒，第五次 dead_letter。無 provider_pending、供應商嘗試或查詢。確知尚未送出而耗盡重試時，訊息與狀態事件同步記為 failed，使 S07.2 顯示異常且既有主管重送可以重驗原件。既有未知送出只查原鍵，未改其處理。
- `_check_original_link` 仍回 unavailable。重送時可讀檢查中斷回 409 report_not_readable，工作、訊息、嘗試、收據、待送與 outbox 不變。成功重送使用新命令鍵，原交付只送一次。
- E2E 使用掛載路由、正式事件消費者與工作程序，合成身分、簽署與通路。附屬案例在合成 M09 快照加入另一份已簽可讀報告，兩份各有獨立簽署與發布，故總數從 1/1/1 到 2/2/2。本次新增的請求、簽章、發布各一筆。未證明外部供應商互通。

### 最小重現與修復紀錄

沿用本文 `run_research_tests` 與 `PYTHONPATH=.:apps/api/src`。以下結果分次執行，重疊案例不加總。M09 原測試一律只讀。

| 觸發與位置 | 版本、命令與結果 |
|---|---|
| 1 建單／送前逾時與摘要改變 | cdbfea28 原始輸出保留於執行機 `/tmp/ux5-cdbfea28-before.log`，SHA-256 `b24dd1d666b4485d685c8632f255a7e8e2313a9ae440b4916ca489a936fdfb00`。下附去識別副本。修前與 abd1f403f7e8ceeb5a1c547feb90aea6fa0d898a 同跑 `run_research_tests qa/test_ux_v5_research.py -k 'retry_readability or digest_mismatch_stays_suppressed'`，2 過 4 敗 exit 1 → 6 過 0 敗 exit 0，各 0 略過、90 未選。 |
| 同類依賴與確定拒絕 | 507d9f3799f3eeb7d39d89938f8409d6c478d59d 以 `-k 'dispatch_dependency_retry or retry_readability or digest_mismatch_stays_suppressed'` 16 過、90 未選。f682935bb94e06be928e97a6d726b551fd600198 加上共讀查詢及拒絕，`-k 'dispatch_definitive_denial or linked or grant'` 11 過、103 未選。皆 E2E、0 敗、0 略過、exit 0。 |
| M09 凍結排除拖住合格者 | e185c7c557ca897f711bcb226c1062ed443fe41d 的 `run_research_tests tests/modules/research/test_ux5_dispatch_retry.py -k already_excluded` 在 current 缺少已排除者權益時 1 敗、12 未選、exit 1。5749a2f14d3f5b15811a5049d00bb157b27d7874 同檔 13 過、exit 0，合格者 accepted，排除者保留 contract_terminated。 |
| 五次中斷後卡在 queued | ceb2dbabaf9472e62ae5834b3a8e1ebceac59d3d 同檔 `-k exhausted` 重送實得 delivery_not_failed，1 敗、13 未選、exit 1。63dc5a33 同檔 14 過、0 敗、0 略過、exit 0，包含五次後 409、恢復後 202、單次送出與簽章回執，另驗同批隔離、租約過期、並行收據、撤回／撤權與快照變更。初建測試時未載入 M09 的 isolated_journal，8 例共用舊鍵導致失敗，改用原 fixture 後 8 過。該次環境錯誤不計為產品重現。 |

<details><summary>cdbfea28 的修前 pytest 輸出（隱去本機帳號並移除行尾空白）</summary>

```text
FF..FF                                                                   [100%]
=================================== FAILURES ===================================
__________________________ test_retry_readability[1] ___________________________
qa/test_ux_v5_research.py:1669: in test_retry_readability
    _check_readability_fault(desk, monkeypatch, failure, timeout=True)
qa/test_ux_v5_research.py:1737: in _check_readability_fault
    _check_receipts(desk, version)
qa/test_ux_v5_research.py:1642: in _check_receipts
    assert row.status == status and bool(row.delivered_at) == delivered
E   AssertionError: assert ('suppressed' == 'accepted'
E
E     - accepted
E     + suppressed)
__________________________ test_retry_readability[2] ___________________________
qa/test_ux_v5_research.py:1669: in test_retry_readability
    _check_readability_fault(desk, monkeypatch, failure, timeout=True)
qa/test_ux_v5_research.py:1737: in _check_readability_fault
    _check_receipts(desk, version)
qa/test_ux_v5_research.py:1642: in _check_receipts
    assert row.status == status and bool(row.delivered_at) == delivered
E   AssertionError: assert ('suppressed' == 'accepted'
E
E     - accepted
E     + suppressed)
_______________ test_retry_readability_rejects_changed_digest[1] _______________
qa/test_ux_v5_research.py:1679: in test_retry_readability_rejects_changed_digest
    _check_readability_fault(desk, monkeypatch, failure, timeout=True, changed_on_retry=True)
qa/test_ux_v5_research.py:1734: in _check_readability_fault
    assert calls > failure, "timeout was treated as final without checking the changed digest"
E   AssertionError: timeout was treated as final without checking the changed digest
E   assert 1 > 1
_______________ test_retry_readability_rejects_changed_digest[2] _______________
qa/test_ux_v5_research.py:1679: in test_retry_readability_rejects_changed_digest
    _check_readability_fault(desk, monkeypatch, failure, timeout=True, changed_on_retry=True)
qa/test_ux_v5_research.py:1734: in _check_readability_fault
    assert calls > failure, "timeout was treated as final without checking the changed digest"
E   AssertionError: timeout was treated as final without checking the changed digest
E   assert 2 > 2
=============================== warnings summary ===============================
../../../../../../.local/lib/python3.12/site-packages/fastapi/testclient.py:1
  ~/.local/lib/python3.12/site-packages/fastapi/testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED qa/test_ux_v5_research.py::test_retry_readability[1] - AssertionError:...
FAILED qa/test_ux_v5_research.py::test_retry_readability[2] - AssertionError:...
FAILED qa/test_ux_v5_research.py::test_retry_readability_rejects_changed_digest[1]
FAILED qa/test_ux_v5_research.py::test_retry_readability_rejects_changed_digest[2]
4 failed, 2 passed, 90 deselected, 1 warning in 29.21s
```

</details>

### 回歸與逐項交審索引

以下皆 exit 0、0 敗、0 略過。每個 Python 全組程序有一則 Starlette TestClient 棄用警告。模組分開執行，避免同名 conftest 與測試檔互相干擾。重跑只計一次，共 Python 1142 過，Node 450 過。

| 執行版本 | 根目錄命令 | 結果與範圍 |
|---|---|---|
| 63dc5a332c7a39112eb15c30d241d16756b96051 | `run_research_tests qa/test_ux_v5_research.py` | 114 過。先前 f682935b 與 5749a2f1 分別加 `-p tests.modules.research.lock_trace` 各 114 過、105 組取鎖順序零循環。 |
| 63dc5a33 | `run_research_tests tests/modules/research` | 73 過，含 14 個 M09 交付案例。abd1f403 尚未新增此檔時 59 過。 |
| 63dc5a33 | `run_research_tests tests/modules/legendflow_delivery` | 419 過。abd1f403 與 5749a2f1 亦各 419 過，涵蓋 redrive、會員權益、共讀、取消、回執與本機隔離 PG fixture。未修改任何該組斷言。 |
| abd1f403f7e8ceeb5a1c547feb90aea6fa0d898a | `run_research_tests tests/modules/agora_review` | 158 過 |
| abd1f403 | `run_research_tests tests/modules/report_signature` | 138 過 |
| abd1f403 | `run_research_tests tests/modules/publication` | 240 過 |
| abd1f403 | `node --test --test-concurrency=2 tests/modules/{research,report_signature,decision,publication,legendflow_delivery}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs` | 450 過，0 取消、0 TODO。採用 Node 與測試 DOM。 |
| e8277ff6 | `git diff --check origin/dev HEAD && python3 -B scripts/validate_docs.py && python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_sql.py` | 文件 14 模組，372 操作、723 schemas、82 事件，SQL 14 檔 2819 敘述。續修未變更契約、事件、資料庫或 migration。 |

| 退修與驗收 | 本輪核對結果 |
|---|---|
| 第 1 項、UC-07-A/C | 前表 6 例、E2E `dispatch_dependency_retry` 的 get、permits、current、report_readable、共讀權威與附屬摘要各兩階段，以及 6 例 `dispatch_definitive_denial` 全過。權益、許可、授權、摘要確定不符皆零送出。另驗新內容需重新簽署、舊依據不復活。 |
| 第 2 項、S07.2 | E2E `revision_restore_reading` 四態及 `_check_receipts` 全過。對照會員讀取與同一發布的 accepted、sent、delivered。持續中斷至死信的案例另核對 failed 與重送。 |
| 第 3、4 項、UC-06-D | `retry_assignment`、`revision_reverify`、`reassignment_after` 全過。改派往返、待查回呼及接手存證中斷不得沿用過期確認。 |
| 第 5、6 項、UC-06-A/B/C | `retry_evidence`、`revision_evidence`、`repair_return`、`repair_concurrent` 全過。涵蓋 81ce8e17、6041d2cb 的未解問題仍能簽發及問題寫入中斷。對照原稿採用、來源與解題存證、回覆後再審、不採用終態與原鍵重取。 |
| UC-06-A/B/D、S06.1、S06.2 | 沿用頁首逐步與狀態差異表。SUB、PAGE、上傳恢復及 E2E `second_review` 通過。方向、數值、來源與政策要求的第二覆核留在同頁。 |
| UC-07-B/D、S07.1、S07.2 | E2E `uc07_b`、`uc07_d`、`uc07_signing_pages` 與 SIGN、QUAL 通過。本人確認、資格、未知查原筆、明確失敗、安全重試、批次範圍及部分排除均照原表重驗。 |
| 畫面與共用規則 | 原表四畫面專屬狀態及權限、載入、錯誤、恢復行為以 Node 和合成 API 驗證。VM 未啟動瀏覽器或預覽服務，缺本候選 1440×900 繁中原圖，待核准後同 SHA hosted 完整檢查。 |
| operational_acceptance_sha | 尚未合併。合併後用 merge SHA 重跑受影響驗收，再由原生流程登錄。 |
| ux_v5_acceptance_report | 待合併後於 #681 附逐項結果與原件索引，獨立複核後登錄。 |

交 Codex 首輪請沿簽署、發布、建單、送前、會員端與 S07.2 一次列全問題及同類反例。續修實作只涉及上述兩個 M09 檔案，測試與證據在 `qa/test_ux_v5_research.py`、`tests/modules/research/test_ux5_dispatch_retry.py` 與本文。另有上游邊界待協調，M08 `publication/service.py:readable_publication` 在內部 `report_bundles.verify` 將其自身 DependencyUnavailableError 與 NotFoundError 都回為 None，M09 無法從 None 推斷中斷。此為靜態核對，已向 Supervisor 提示，未越權修改 M08。具體簽署方法仍待公司及法遵具名核定，正式簽署與通知供應商尚缺實測帳號及合約。

## #681 Codex 退修，ea1cbc626c2333f6785e9893ab1a78694493c6b2（base eae02b94f4511613b7f58ab04f462a0bb86a3b3a）

依 UC-06-D、UC-07-A/C 及 S06.1 至 S07.2 原圖核對。本輪保留前表，以下為原例與修正邊界。

1. M08 timeout 後置換理由或方向，project_signed_report_to_m08 補登覆蓋摘要。初登、補登、簽署及發布須比對 M07 PUBLICATION_SCOPE 與 M08 版本。
2. 交付中斷時上傳新版，舊 relay、送前、死信重送會放行。guard_delivery 須逐次查 replaced_package，保留歷史回執。
3. M08 verify、M05 condition 或 M09 摘要臨時不可用，被當成確定拒絕。M09 須保留原事件或工作鍵。M08 service.py 在 scope 外。
4. 未到 valid_from 被永久取消。建單應留待重驗。
5. S07.2 _delivery 在外部中斷時掩蓋 accepted 至 delivered 及 failed。依既有狀態與回執分列。
6. _reading 遇 ConnectionError 回 500，已發布後未查撤回。保留證據並呈現目前阻塞。
7. M06 改派再回原作者可跳過接手。_takeover 與 signing_stop 須核對本輪指派。
8. M07 提交後丟回覆或讀取逾時，set_publication_scope 原鍵被 ETag 擋下。僅原人原命令得重取已提交結果。

### 第七輪重現及修正證據

範圍為本倉合成平台，TestClient 走正式命令、事件、工作與查詢。以合成來源、簽署、會員與通路代替外部系統。沿用第六輪差異表與本文 966 行的 `run_research_tests`（先 `export PYTHONPATH=.:apps/api/src`）。下表選例均用 `run_research_tests qa/test_ux_v5_research.py -k '選例'`。重現時僅將新增測試套到修正前的產品碼，無重設工作樹。相同測試分組重疊，不加總。

| #681 退修 | 舊版重現（pytest exit 1） | 修改與正反例 |
|---|---|---|
| 1 UC-07-C | 68883a6b，`recovery_rejects_changed` 四案，修復後均 1/1/1 | 2d59b446，`research/service.py::matches_advice` 比對 M07 證據原件、理由的 M08 合成摘要、方向、起訖與版本。套用於 signing_stop、初登與補登 project_signed_report_to_m08、bundle_ready 及 ReplacedPackageGuard.verify。四案均 1/1/0、會員 403、零交付，含 uc07_c_e01、uc07_a 共 8 過。 |
| 2 UC-07-C-E01 | 68883a6b，`dispatch_rechecks_basis` 的 prepare、send 舊訊號各送一次，dead 重送獲 202 | M09 plugin.py::_resolve 對主件及附屬件用同一份 M07 快照檢查簽章與 has_newer_version。建單、送前、原鍵重送皆用 guard_delivery。實質新版擋舊訊號，死信重送 409，舊發布仍有歷史。已送未知維持查原鍵。 |
| 3 UC-07-C | 68883a6b，`dispatch_dependency_retry and (source or bundle or missing)` 八案，建單沒有 retry 或送前 cancelled | _DispatchBundles 僅包裝合成出單當次的 M08 服務副本，在 nullable 查詢內將暫時故障轉回 M09 不可用。M05 retryable 及主附屬摘要 None 同樣留待恢復。實際錯摘要、撤權、無許可仍擋。未改 M08 或正式供應商。 |
| 4 UC-07-A/C | 68883a6b，`dispatch_rechecks_basis and future` 到期後零送出 | _signed_report 對尚未開始的出單回暫不可用。6e00f365 先耗盡 relay，生效前 403，推進合成平台及 M09 時鐘後重驗並送一次。 |
| 5 S07.2 | 68883a6b，`receipts_during` 的 accepted 被改為 waiting_basis。2d59b446 的 Node `--test-name-pattern='while reading is blocked'` 三敗，誤示已解除限制 | SigningView._delivery 先列未知、失敗及回執，另判斷未送工作。SigningOutcome.tsx 依 reading.readable 呈現歷史。實際 accepted、sent、delivered 與死信分開驗，Node 核對三種結果、零 POST。 |
| 6 S07.2 | 68883a6b，`repair_reading_outage` 的 ConnectionError 穿透 GET。來源撤回後仍可讀見 Codex 退修原例 | _reading 改接 OSError 並核 decision_stop，_outcome_blocker 分辨已發布。原件中斷、來源 withdrawn 時保留證據，後者會員 403、交付仍 delivered。首次探針誤取收件匣唯一一筆，改按報告綁定的 decision_case_id 查找，6e00f365 重新通過。 |
| 7 UC-06-D | fb8439a6，`returning_author` 兩案 required=false | _assignment 用成功改派收據的版本及完成時間，_takeover 只豁免本輪撰稿人。回原作者後擋簽、回呼隔離，本輪確認後可簽。共用 signing_stop 仍含凍結、單筆、批次、回呼。 |
| 8 UC-06 至 07 | fb8439a6，`scope_committed` 提交後失聯重試 412，讀取逾時 500 | set_publication_scope 先核案件、角色、指派與原命令指紋。未取回結果時以 M07 同租戶、操作者、命令的提交收據及 _committed_view 重建，原鍵 201 replay、異文 409、不同鍵過版 412，兩版一建議。7、8 加 retry_assignment、repair_scope_retry 在 68883a6b 共 11 過。 |

第 3 項相鄰回歸另發現：6e00f365 的 M09 組 89 過 1 敗（exit 1），`test_link_breaking_after_acceptance_still_blocks_worker_send` 在供應商已拒絕五次、主管重送核准後連結消失時，收到 dead_letter 取代原有 suppressed。f8682336 在 process_job 依既有供應商拒絕代次與 report_digest_missing 保留原重送限制。未改 M09 測試，首次送出前暫缺的原鍵恢復另驗。

### 第七輪可重跑檢查

沿用 966 行函式。以下通過組退出碼 0，無略過。Python TestClient 有 Starlette 棄用警告，`-k` 未選取的案例不計入。舊版反例及已修正的測試設定錯誤另見上表。

| 執行版 | 根目錄命令 | 實際結果 |
|---|---|---|
| 6e00f365 | `run_research_tests qa/test_ux_v5_research.py -k 'dispatch_definitive_denial or retry_readability or digest_mismatch or revision_reverify or uc07_c or retry_assignment or returning_author or scope_committed or repair_scope_retry or repair_reading_outage or receipts_during or recovery_rejects_changed or dispatch_rechecks_basis'` | 39 過，96 未選。含 UC-07-C 技術恢復、實質改版、已發布歷史、確定拒絕與改派回呼。 |
| 3dad581b | `node --test --test-concurrency=2 tests/modules/{research,report_signature,decision,publication,legendflow_delivery}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs` | 453 過，取消及 TODO 各 0。後續未更動前端或 Node 測試。 |
| 6e00f365 | `(cd apps/admin && ./node_modules/.bin/tsc -b) && python3 -B scripts/validate_docs.py && python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_sql.py` | TypeScript、文件 14 模組、372 操作、723 schemas、82 事件、正例 676 反例 681，SQL 14 檔 2819 敘述。 |
| f868233676869136b69ae18543f12c21f8e79361 | `run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py` | M07 73 過。 |
| f8682336 | `run_research_tests tests/modules/agora_review/test_{contract_worker_http,round2_review_regressions,security_automation,uat,ui_contract}.py` | M06 53 過。 |
| f8682336 | `run_research_tests tests/modules/research/test_ux5_dispatch_retry.py tests/modules/legendflow_delivery/test_ux5_{common_report_access,report_eligibility,redrive_preflight}.py` | 90 過，含送出前死信、主管重送、未知查原鍵、會員及共讀隔離。 |
| f8682336 | `run_research_tests qa/test_ux_v5_research.py -k 'dispatch_rechecks_basis or (dispatch_dependency_retry and (source or missing or bundle)) or receipts_during or recovery_rejects_changed or returning_author or scope_committed or repair_reading_outage' -p tests.modules.research.lock_trace` | 八項原例與延伸共 22 過，113 未選，105 組取鎖順序零循環。 |
| ede99ae4 | `run_research_tests tests/modules/research/test_ux5_dispatch_retry.py qa/test_ux_v5_research.py -k 'dispatch or receipts_during or revision_restore_reading' -p tests.modules.research.lock_trace` | 49 過，100 未選，105 組取鎖順序零循環。後續重送分支另以 f8682336 的 90 及 22 例覆驗。 |

`git diff --check origin/dev HEAD` 過。相對 ea1cbc62 本輪無 API、事件、資料庫提案或正式 migration 變更。既有契約沿用，合成平台依賴 M07、M08 與工作頁的記憶體收據，未驗跨程序持久化。未實測正式 PG/RLS、外部供應商或公司核定的本人驗證方法。依 VM 限制未啟動預覽服務，四畫面 1440×900 繁中與完整端到端驗收待同 SHA hosted 執行。沿用本文逐步差異及畫面表，以下兩項保留未驗。

| 驗收鍵 | 待辦 |
|---|---|
| operational_acceptance_sha | 待 Codex 獨立複核、完整 CI、合併及 merge SHA 營運驗收。 |
| ux_v5_acceptance_report | 待同版 hosted 畫面原件與合併後流程結果，交由既有驗收流程登錄。 |

## #681 第八輪 Codex 退修，3202377aa381229683406b06936c8a2c23025b6c

base eae02b94f4511613b7f58ab04f462a0bb86a3b3a，承接 ea1cbc626c2333f6785e9893ab1a78694493c6b2 與上表。沿用本文第 21 行差異表、966 行函式、合成身分及 TestClient。827a62b2 僅加測試，產品碼仍為退修版。以下為修正前定位及限制，未改外部系統。

| 項 | 重現（退出 1） | 呼叫與修正邊界 |
|---|---|---|
| 1 UC-06-D | run_research_tests qa/test_ux_v5_research.py -k 'recorded_interruption or invalidates_old_actions or scope_committed' 8 敗 2 過。adopt_version 更正理由後舊頁 upload、review 仍 201，can_freeze 仍 true | research/service.py 的 _etag 遺漏 M05 已採用換版，_review_types 與 _signing 未比對 _source_changes。僅重新讀取比較後能重建新稿，重審。 |
| 2 UC-07-C，前輪 3 | 同組原件、證據暫缺 cancelled。初次 query_source 探針被 HTTP 自動 tick 先取走，延長 _pause_m09_dispatch 至主管記錄待查，以下重跑亦 cancelled | legendflow_delivery/plugin.py 的 guard_delivery → _resolve → _scope、_decision_current 把已存 DECISION_SOURCE_QUERY_UNKNOWN 及缺件轉成確定拒絕。僅出單主附屬件可暫緩，原事件或工作重驗，不放行錯摘要、改版或撤權。 |
| 3 UC-06→07，前輪 8 | 初次 disconnect 500、dependency 503。放寬首次狀態以看清重送，run_research_tests qa/test_ux_v5_research.py -k 'recorded_interruption and query or scope_committed and disconnect' 2 敗。兩類重送均 412 | research/service.py 的 set_publication_scope 僅 TimeoutError 留 _pending_views。須檢查 M07 提交收據、原租戶本人原鍵指紋，異鍵 412 異文 409，未提交可重試。 |
| 4 UC-06-A/C-E01 | node --test --test-name-pattern='before adopting' tests/modules/research/ux5-research-page.test.mjs 一敗，無對應問題 | ResearchPanels.tsx 的 IssueList 限已有報告，CaseChoices 未送 IssueFields.open。僅列分析師自己提出的未解題，以原 ID 退回。 |
| 5 UC-06-C | run_research_tests tests/modules/research/test_ux5_review_subflow_behavior.py -k unrelated_supplement 一敗，仍 analyst | IssueFields、research/http.py 及 api/build_contracts.py 允許 research_ops。issues.raised 已記錄，fold 漏採 returned 的責任，須保留原回合與重播。 |

### 第八輪修正與驗證

沿用 966 行函式及 PYTHONPATH。下表命令從根目錄執行，通過項 exit 0，沒有略過。Python 測試有一則 Starlette TestClient 棄用警告。分組選例重疊，不累加。產品及測試最後版本為 2c2edd116f2e9a70b5a62ede8bebfb42300adafe，後續只補本表，候選完整 SHA 由 handoff 記錄。

| 項 | 變更與結果 | 可重跑命令 |
|---|---|---|
| 1、3 | 5ad0c35b 先驗 11 過，132 未選。_etag 累計 M05 Case.superseded_versions，避免把一般查詢或未完成的不採用當成換版。舊頁 412，重讀後可建新稿且須重審，舊稿核可 409，不能凍結。M07 提交或回讀遇 OSError、DependencyUnavailableError 留原指紋，503 後可取回 201 replay。 | `run_research_tests qa/test_ux_v5_research.py -k 'invalidates_old_actions or scope_committed or repair_scope_retry or adopted_decision_version'` |
| 3 延伸 | e1a024d2 提交前斷線重試誤示 replay。另案初用過短鍵 422 不採計。94674649 用有效不同鍵提交相同內容後，原未提交鍵誤取 201，單跑 other_commit exit 1。2c2edd11 讓 M07 report_key 包含原鍵及內容指紋，沒有提交收據時首次成功為 false。異鍵已提交後舊鍵 412，異文 409，已提交原鍵 201 true，兩版一建議。12 過，137 未選。 | `run_research_tests qa/test_ux_v5_research.py -k 'scope_committed or repair_scope_retry or invalidates_old_actions'` |
| 2 | 8a3d7d9f 主件及附屬件建單與送前暫缺四案 exit 1，建單無 retry、送前 cancelled。95b43d48 把 dispatch 旗標傳入 _scope 與 _decision_current，僅當已綁定來源查詢待定或簽章包原件、證據暫缺時拋依賴中斷。會員仍須可讀，舊事件或工作恢復後只送一次。7 過，140 未選，105 組鎖序零循環。 | `run_research_tests qa/test_ux_v5_research.py -k 'recorded_interruption or (dispatch_dependency_retry and asset)' -p tests.modules.research.lock_trace` |
| 4、5 | c0fbde3d 原稿補件可在「要求補充」選原題，送出原 ID 與新責任，fold 依 returned 更新當前負責人。API 重讀、重播、未解阻擋與最終採用 2 過，29 未選。JSDOM 真正 ResearchWorkbench 配合模擬 HTTP 21 過。38b0a3d6 補可選欄位保護後再驗整組。 | `run_research_tests tests/modules/research/test_ux5_review_subflow_behavior.py -k 'unrelated_supplement or returns_an_unadopted'`、`node --test tests/modules/research/ux5-research-page.test.mjs` |
| S06、S07 與共用回歸 | 95b43d48 啟動 Node 454 過，取消、TODO 各 0。38b0a3d6 TypeScript 過，後續前端未變。 | `node --test --test-concurrency=2 tests/modules/{research,report_signature,decision,publication,legendflow_delivery}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs`、`(cd apps/admin && ./node_modules/.bin/tsc -b --noEmit)` |
| 契約、資料與文件 | 2c2edd11 文件 14 模組 263 案，372 操作、723 schemas、82 事件，正例 676 反例 681，SQL 14 檔 2819 敘述。相對 3202377a 未改 wire 契約、事件、資料庫提案或正式 migration。 | `python3 -B scripts/validate_docs.py && python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_sql.py`、`git diff --check origin/dev HEAD` |
| 1–5 相鄰回歸 | 95b43d48 收集並執行，52 過 126 未選，105 組鎖序零循環。含撤權、錯摘要、實質新版停送、逾時恢復、接手、不採用中斷。後續原鍵加強另跑上列 12 案及下列 9 案。 | `run_research_tests -p tests.modules.research.lock_trace qa/test_ux_v5_research.py tests/modules/research/test_ux5_review_subflow_behavior.py -k 'dispatch_definitive_denial or digest_mismatch or retry_readability or dispatch_rechecks_basis or revision_restore_reading or (dispatch_dependency_retry and (source or missing or bundle)) or uc06_d or scope_committed or repair_scope_retry or invalidates_old_actions or unrelated_supplement or returns_an_unadopted or not_adopt_recovers'` |
| 2、4、5 最終覆驗 | 2c2edd11，9 過 171 未選，105 組鎖序零循環。 | `run_research_tests -p tests.modules.research.lock_trace qa/test_ux_v5_research.py tests/modules/research/test_ux5_review_subflow_behavior.py -k 'recorded_interruption or (dispatch_dependency_retry and asset) or unrelated_supplement or returns_an_unadopted'` |

本輪增量為 apps/api/src/modules/{research/service.py,research/issues.py,legendflow_delivery/plugin.py}、apps/admin/src/features/research/ResearchPanels.tsx、qa/test_ux_v5_research.py 及 tests/modules/research/{test_ux5_review_subflow_behavior.py,ux5-research-page.test.mjs,ux5-research.md}。使用現有合成來源、記憶體收據、模擬簽章及送達通路。未驗跨程序持久化、PG/RLS、真實外部供應商與公司核定本人驗證設定。本輪是範圍回歸，未全跑 Python 或完整 CI。

| 驗收鍵 | 未驗原因 |
|---|---|
| operational_acceptance_sha | 待 Codex 同 SHA 複核、完整 CI、合併與營運驗收。 |
| ux_v5_acceptance_report | VM 禁止啟動瀏覽器測試服務，待 hosted 驗 S06.1、S06.2、S07.1、S07.2 繁中 1440×900 與端到端流程。 |

## #681 第九輪 Codex 退修，f74fd8c10e6b536d2f1b50cd85e30f767e4ff297

承接第八輪 3202377aa381229683406b06936c8a2c23025b6c，第 21 行差異表與 966 行函式。共同 base eae02b94f4511613b7f58ab04f462a0bb86a3b3a。依 UC-06-D、UC-07-C 先加正式入口探針，使用記憶體 TestClient、合成身分與外部替身。以下為 Codex 獨審定位及本輪修正邊界。

| 項 | 退修版觸發與實際結果 | 核對入口與邊界 |
|---|---|---|
| 1 | M05 第 2 版採用，舊稿確認範圍 412 | research/service.py set_publication_scope 對目前草稿先辨識決策換版 409，保留其他過版 412 與已提交重播 |
| 2 | 研究頁禁止，直接 M07 合規覆核仍 201 | report_signature/service.py record_report_review → DecisionResearchPort.guard，草稿無正式 decision_scope，須核 M05 換版與目標版本 |
| 3 | 舊快照上傳進鎖前換版仍寫入 v2 | research/service.py commit_draft 在 hold_research 內比對原決策及預期 ETag，重讀後才可建版 |
| 4 | 建單已消費、送前 cancelled | legendflow_delivery/plugin.py guard_delivery → _resolve → _scope，主件、附屬件、證據的 M07 ObjectAssetPort.sha256_of 回 None 須重驗，錯值拒絕 |
| 5 | 決策隔離後 retain_original 仍停送 | _decision_current 與 legendflow_delivery/service.py 送前重查須等待裁定，採用新版不得恢復舊件 |
| 6 | 會員 403 時 S07.2 仍可讀 | research/signing.py SigningView._reading 與 M09 共用原件及證據檢查，保留簽署與實際回執 |

### 第九輪重現與修正

退修來源為 PR #681 獨審 generation 55207ac212d84c149d6eaae6153ad98f。沿用 966 行函式，以下在對應提交根目錄執行。b949acfb94dde2141dc428e758db391e6e7e9c90 僅加測試與本表，產品為 f74fd8c1。第一行在該版退出 1，14 敗、6 過、143 未選。其餘為窄範圍重驗，各組有重疊。M05 原測例與斷言未改。

```bash
export PYTHONPATH=.:apps/api/src
q=qa/test_ux_v5_research.py
run_research_tests qa/test_ux_v5_decision.py::test_a_confirmed_version_is_adopted_on_the_same_research_and_the_old_one_is_kept $q -k 'confirmed_version_is_adopted or invalidates_old_actions or recorded_interruption or (dispatch_dependency_retry and gap)'
run_research_tests qa/test_ux_v5_decision.py $q -k 'confirmed_version_is_adopted or invalidates_old_actions'
run_research_tests -p tests.modules.research.lock_trace $q -k '(dispatch_dependency_retry and gap) or (recorded_interruption and not (conflict or adopt))'
run_research_tests -p tests.modules.research.lock_trace $q -k 'recorded_interruption and (conflict or adopt)'
run_research_tests $q -k scope_recheck_gap
```

| 項 | 產品位置與測試結果 | 邊界 |
|---|---|---|
| 1 | research/service.py 的 set_publication_scope 在已提交收據之後，先檢查目前草稿的來源差異。412 改回 409 decision_version_changed，依新決策重審後 201。 | 保留其他舊頁 412、不同鍵及重播測試。 |
| 2 | research/service.py 的 _gate 透過 _draft_decision 比對 M05 目前事件與草稿證據，decision/research_port.py 的 guard 納入 record_report_review。原直接 201 改為 409，原專業覆核仍只有一筆。 | M07 原授權、角色、CAS、拒絕決定保留。 |
| 3 | commit_draft 進鎖後再核決策與 ETag。第二 TestClient 在進鎖前採用新版，原 201 改為 412，只有原稿，重讀比較後可建稿。 | 1–3 窄驗於 8702dc38 提交前啟動，6 過、209 未選，exit 0。提交時保留非決策來源差異檢查，最終覆驗見下。 |
| 4 | research/artifacts.py signed_assets_intact 與 legendflow_delivery/plugin.py _scope 區分無摘要與不符。建單原無 retry，送前 cancelled，修後暫缺留原事件或工作，恢復一次傳送。 | 8cbcca25 與第 6 項合驗 12 過、150 未選，exit 0。測試保留錯值、逾時、附屬報告與證據對照。 |
| 4 延伸 | research/service.py matches_advice 及 research/signing.py ReplacedPackageGuard.verify 的第二次讀取也可能暫缺。dc556b24 初探按 UUID 排序取末件誤取其他證據，未採計。def0d503 改按 publication-scope 標籤定位，建單與送前 2 敗，exit 1。ba4fc46a 改回報 PublicationUnavailable，由 M09 的 _DispatchBundles 傳遞，暫缺及錯值 4 過、168 未選，exit 0。 | 僅測試改以標籤選擇故障目標。無值可重試，錯值仍拒絕。 |
| 5 | legendflow_delivery/plugin.py _decision_current 先比對事件與來源。衝突待裁定時 service.py 的 mark_sending 釋放租約，30 秒後重查，不耗技術失敗次數。原 cancelled，66825c5d 跨 6 次各 60 秒等待，保留原版重驗後只送一次，採用新版 403 零送，2 過、160 未選，exit 0。 | 30 秒為本次內部輪詢間隔，沿用到期、撤權及簽章撤銷檢查。一般依賴故障仍有既有重試上限與救援流程。 |
| 6 | research/signing.py _reading 共用 signed_assets_intact。原稿來源或摘要暫失時已簽仍 verified，會員 403，S07.2 從誤示可讀改為阻塞並指出責任。 | 第 4、5 項皆驗原簽署與傳送。另驗已有真實狀態的合成供應商回執不被阻塞覆蓋。 |

### 跨模組重跑命令

產品最後變更 ba4fc46a8ca1c0c7297c54f79fc36bc62639897d。b4b5465fe59d53b81520596daff0e6dd0efb499c 另加同一直接覆核入口在新稿重新通過的正例。沿用上述 q 與函式。

```bash
run_research_tests -p tests.modules.research.lock_trace qa/test_ux_v5_decision.py $q tests/modules/research/test_ux5_review_subflow_behavior.py -k 'confirmed_version_is_adopted or invalidates_old_actions or adopted_decision_version or original_event or withdrawn_source or after_publication or declined_case or usable_report or excluded_report or reject_blocks_scope or superseded_source or scope_committed or member_research_is_private or receipts_during_read_outage or shared_reading_is_reviewed'
run_research_tests -p tests.modules.research.lock_trace $q -k 'dispatch_rechecks_basis or revision_restore_reading or digest_mismatch or dispatch_definitive_denial or retry_readability or recorded_interruption or (dispatch_dependency_retry and (gap or asset))'
run_research_tests tests/modules/agora_review/test_{contract_worker_http,round2_review_regressions,security_automation,uat,ui_contract}.py
run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
run_research_tests tests/modules/legendflow_delivery/test_ux5_{common_report_access,report_eligibility,redrive_preflight}.py
run_research_tests -p tests.modules.research.lock_trace $q -k 'invalidates_old_actions or test_uc07_b or test_uc07_c_n01 or test_uc06_a_n01 or recovery_rejects_changed_advice'
```

### 第九輪驗收結果與限制

本輪相對 f74fd8c1 的變更為 apps/api/src/modules/{decision/research_port.py,research/{service,artifacts,signing}.py,legendflow_delivery/{plugin,service}.py}、qa/test_ux_v5_research.py 及本文。PR 共同基底仍是 eae02b94f4511613b7f58ab04f462a0bb86a3b3a，本機 fetch 時 origin/dev 為 42f437e2a5eee1d2d60ac67533b2b80d7e1fadfd。未改 API、事件、資料庫提案或正式 migration。後續僅補驗證記錄，完整候選 SHA 以同一 PR 的 handoff 為準。

| 項目 | 執行與結果 |
|---|---|
| 1–3、6 | 上述第一組 ba4fc46a，26 過 230 未選，105 組鎖序零循環。末組 b4b5465f，19 過 153 未選，102 組鎖序零循環。含拒絕舊版及放行新版直接合規覆核、本人簽署待查、決策裁定與原建議內容驗證。 |
| M05 原命令 | 47d414e8，`run_research_tests qa/test_ux_v5_decision.py -k 'original_event or version or withdrawn_source or after_publication or declined_case or usable_report or excluded_report'` 14 過 39 未選。 |
| M06、M07、M09 | ba4fc46a 最初三組併跑，M06 與 M07 同名 conftest 載入衝突，收集 4 錯 exit 2。按上列分程序執行，53、73、76 過。均以合成身分、記憶體與模擬邊界驗證。 |
| S06.1、S06.2、S07.1、S07.2 | 8702dc38 執行第八輪 S06、S07 與共用回歸列的完整 Node 指令與 tsc，454 過、取消與 TODO 各 0，TypeScript 通過。前端本輪無變動。JSDOM 不是實機瀏覽器驗收。 |
| operational_acceptance_sha | 待同一候選獨審、完整 CI、合併及營運驗收。未驗正式 PG/RLS、跨程序復原、外部供應商、真實本人確認與公司簽章政策。 |
| ux_v5_acceptance_report | 待 hosted 1440×900 繁中 Chrome 與完整流程驗收。本 VM 禁止啟動產品、測試伺服器、Playwright 或 Compose。 |
| 4–6 | 上述第二組 ba4fc46a，48 過 124 未選，105 組鎖序零循環。含重驗主件、附屬件、範圍與來源，錯摘要、改版、撤權、待裁定與恢復。 |
| 文件、契約與資料 | 47d414e8 加本文結果，`python3 -B scripts/validate_docs.py && python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_sql.py` 通過。14 模組 263 案，372 操作、723 schemas、82 事件、正例 676 反例 681，14 檔 2819 筆 SQL 語法。 |

通過的本機檢查均退出 0，沒有略過。Python 部分組別出現 Starlette TestClient 棄用警告。各組測試有重疊，不相加。沒有呼叫正式通路或修改外部專案。

## #681 第十輪 Codex 退修，cabfccec2a1925218b232228da5967c1d7c99a1e

承接第九輪 f74fd8c10e6b536d2f1b50cd85e30f767e4ff297，generation 9f3e37a42ae04c8a934828b9f416cd61。共同 base eae02b94f4511613b7f58ab04f462a0bb86a3b3a。依 UC-06-D、UC-07-C 與 S07.2，先在 qa/test_ux_v5_research.py 加正式入口最小回歸。沿用本文 966 行的 run_research_tests，合成身分、記憶體 TestClient、替身簽署與通路。未改外部專案。

| 退修項 | 觸發、舊行為與修正邊界 |
|---|---|
| 1 | test_direct_review_authority 的草稿、正式稿遇法遵衝突仍 201，既有核可仍可凍結。M07 record_report_review 的預檢與提交須用 research 的人員與標的檢查，必要覆核與原回執分開。 |
| 2 | 同測試的來源取代或上傳新稿後舊稿仍可直接覆核。檢查 M07 current_version_id、superseded_candidates、M06 stale 與 M05 來源，不改歷史。 |
| 3 | test_candidate_replacement_at_publication 在 M08 timeout 後取代原稿，原工作仍首次發布。ReplacedPackageGuard.verify 應與復原掃描同核來源。 |
| 4 | 同測試已發布後取代原稿，會員 403 而 SigningView._reading 仍 readable。保留簽署與發布，指出處理人，區別同來源後續草稿。 |
| 5 | test_private_dispatch_pause 在會員決策隔離時原工作 cancelled。M09 permits 應保留待裁定工作，retain_original 後重查。 |
| 6 | 同測試在建單與送前注入會員查詢逾時，原事件 suppressed 或工作 cancelled。synthetic_projections.authorized 須辨識查無與查詢失敗，仍須核准本人、授權版本與權益。 |

### 第十輪重現及分項驗證

7547769586ea5d5801d956865d25de77eeabc256 只增加重現與本文，產品與退修版相同。第一行退出 1，10 敗、3 過、172 未選。四種失效覆核均 201，既有核可在衝突後仍可凍結。發布重試得到 1/1/1，已發布取代後仍顯示可讀。會員決策隔離、送前逾時都 cancelled，建單逾時在恢復後送出 0 次。三種無故障對照皆過。命令分組有重疊，沿用第 966 行的函式。

```bash
export PYTHONPATH=.:apps/api/src
q=qa/test_ux_v5_research.py
run_research_tests $q -k 'direct_review_authority or candidate_replacement_at_publication or private_dispatch_pause'
run_research_tests $q -k 'direct_review_authority or invalidates_old_actions' -p tests.modules.research.lock_trace
run_research_tests $q qa/test_ux_v4_research.py -k 'late_conflict or frozen_conflict or second_review_is_asked or revising_existing_signed_version or asset_and_review_abac'
run_research_tests -p tests.modules.research.lock_trace $q -k 'candidate_replacement_at_publication or uc07_c_n01 or uc06_a_n01 or shared_reading_is_reviewed'
run_research_tests -p tests.modules.research.lock_trace $q tests/modules/legendflow_delivery/test_ux5_delivery_subflow_behavior.py -k 'private_dispatch_pause or private_consent_or_profile_change_stops_private_only'
```

| 退修項 | 修正與證據 | 尚待外部驗證 |
|---|---|---|
| 1、2 | 756956e1b9b03169bbd68ec8fa24bf94232f5cae 第二組 11 過、174 未選，97 組鎖序無循環。report_signature/service.py 的 _check_access 預檢和交易重讀現版及來源，research/service.py 的 _gate 與 _review_types 共用 _reviewer_allowed。eligibility.py 依 People 當前職務、標的與未解除衝突判定。舊稿與衝突均未增核可，新稿仍能核可。原回執保留角色、歸屬與指紋比對。 | PG 併發與隔離。 |
| 1 延伸 | 014c1df75b95b6fe7d88ac138b6a97acfcce7939 第三組 5 過、186 未選。_requirement、freeze、signing_stop 與 research/signing.py 的 package 重核所需覆核。核可後出現衝突，回執仍 201，直接凍結 409。凍結後出現衝突，預覽指出缺法遵，送簽 409，請求、簽署與發布均 0。 | 真實人事資料與本人簽署方式。 |
| 3、4 | 8a9ecb8ea71155f0bf492b4ad9b501879eeda96e 第四組 7 過、179 未選，104 組鎖序無循環。research/artifacts.py 的 candidate_scope 沿用 M09 _scope 的來源與授權條件。research/signing.py 的 source_current 再核 M07 取代紀錄，供 ReplacedPackageGuard、bundle_ready、SigningView 使用。故障消除後取代案 1/1/0，已發布案 1/1/1，兩者會員皆 403，畫面保留 verified、顯示不可讀及分析師責任。對照 200。 | Pantheon、LegendFlow 端點及實機狀態。 |
| 5、6 | 83708cb3cf1ac5f05df55478ca7438e0e7ca02e9 第五組 6 過、194 未選，136 組鎖序無循環。longhao_platform/synthetic_projections.py 的 authorized 與 legendflow_delivery/plugin.py 的 _resolve 共用 _audience。M08 缺會員受眾時以 M05 _decision_current 區別待裁定、查詢故障與明確失效。即使第二次查詢成功也須以原事件或原工作重新取得受眾。service.py 的 _entitled_until 在查不到時不顯示。保留原事件或查詢恢復後只送一次，撤回同意及 Profile 異動仍不送。 | 未接正式投組與通路。 |

### 第十輪跨模組驗證

產品最後提交 83708cb3cf1ac5f05df55478ca7438e0e7ca02e9，以下前四組 Python 及前端以此產品執行。904d60ff27f6ab0f563cd627887538a91421bd3c 再加交易前插入衝突與原工作結果檢查，沿用上方 q 和函式。

```bash
run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
run_research_tests tests/modules/legendflow_delivery/test_ux5_{common_report_access,report_eligibility,redrive_preflight}.py
run_research_tests tests/modules/agora_review/test_{contract_worker_http,round2_review_regressions,security_automation,uat,ui_contract}.py
run_research_tests -p tests.modules.research.lock_trace $q qa/test_ux_v4_member_research.py qa/test_ux_v5_decision.py tests/modules/research/test_ux5_review_subflow_behavior.py -k 'direct_review_authority or candidate_replacement_at_publication or private_dispatch_pause or published_history or recorded_interruption or invalidates_old_actions or test_ux_v4_member_research or confirmed_version_is_adopted or reject_blocks_scope or superseded_source or second_review_is_asked or test_uc07_d_n01 or reassignment_after_freeze'
run_research_tests $q -k 'direct_review_authority or candidate_replacement_at_publication or private_dispatch_pause' -p tests.modules.research.lock_trace
node --test --test-concurrency=2 tests/modules/{research,report_signature,decision,publication,legendflow_delivery}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs
(cd apps/admin && ./node_modules/.bin/tsc -b --noEmit)
python3 -B scripts/validate_docs.py && python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_sql.py
git diff --check eae02b94...HEAD
```

| 項目 | 結果與界線 |
|---|---|
| M07、M09、M06 | 分程序執行上列前三組，各 73、76、53 過。 |
| S06.1、S06.2、S07.1、S07.2 | Node 454 過，取消、略過、TODO 各 0，TypeScript 通過。前端未改，依既有 SigningOutcome 契約顯示來源阻塞與負責人。 |
| 契約與資料 | 文件、契約、SQL 語法通過。14 模組、263 案，372 操作、723 schemas、82 事件，正例 676 反例 681，14 檔 2819 筆 SQL。本輪未變更 API、事件、migration 或資料庫提案。 |
| operational_acceptance_sha | 待同一候選獨審、完整 CI、合併及營運驗收。未測正式 PG/RLS、遠端供應商或真實本人驗證。必要第二覆核與簽署方法仍依既有待核政策。 |
| ux_v5_acceptance_report | 待 hosted 1440×900 繁中 Chrome 與完整流程驗收。VM 禁止啟動產品、預覽、瀏覽器測試伺服器或 Compose。 |
| 前輪與跨模組 | 第四組於 83708cb3 啟動，40 過、235 未選，121 組鎖序無循環。含 M05 新版、會員歸屬與歷史、原版保留及新版採用、後續草稿不影響已發布閱讀、批次與改派。 |
| 六項最終重跑 | 第五組 904d60ff，15 過、172 未選，120 組鎖序無循環。涵蓋最初 13 例、凍結後衝突及預檢後揭露衝突。交易前以實際人事命令新增衝突，覆核 409 且未增筆。原 M08 retry 工作在取代後 dead_letter，既有簽署保留、零傳送。未取代對照原工作 complete，僅送一次。 |

本輪相對 cabfccec 修改 apps/api/src/modules/{report_signature/service,research/{service,eligibility,artifacts,signing},legendflow_delivery/{plugin,service}}.py、apps/api/src/longhao_platform/synthetic_projections.py、qa/test_ux_v5_research.py 及本文。共同基底至候選共 81 檔，差異表見本文第 21 行。後續只補本文，完整 PR head 以此次 handoff 為準。修正後所列本機命令均 exit 0，沒有略過，Python 部分組別有 Starlette TestClient 棄用警告。分組重疊，不合計。未執行完整 CI、實機瀏覽器或外部驗收。

## 第十一輪 PR #681 獨審退修

Codex 針對 base eae02b94f4511613b7f58ab04f462a0bb86a3b3a → 6507a54c7df15f3c65e0721fac004d3d221a18ee，generation bc42c9c33f224989a44cbe893f2e980d。沿用上方差異表、§0.7 的 run_research_tests 和合成 TestClient。五項是新觸發條件。重現提交 bf056970 僅加測試，S06.1 的 DOM 存在斷言另用 cfc32f18 的布林寫法，避免失敗時展開整個 DOM。

```bash
q=qa/test_ux_v5_research.py
run_research_tests "$q" qa/test_ux_v5_foundation.py -k 'repair_original_callback or query_during_creation or frozen_conflict or research_rejection_does_not_stop_or_recall_publication'
node --test --test-name-pattern='frozen compliance|source replacement requires' tests/modules/{research/ux5-research-page,report_signature/ux5-signing-outcome}.test.mjs
```

舊版 Python exit 1，6 敗、4 過。資格逾時有無先查均 failed，建立中第六分鐘有無到期 worker 均 not_found，凍結後覆核衝突仍 ready_to_sign，凍結後拒絕候選停在 signed。Node exit 1，發布前後均承諾原包自動發布。S06.1 初跑輸出 DOM 過大中止，改用布林後獨跑 frozen compliance，1 敗，仍找到簽署連結。下列提交用 git rev-parse 可取完整值，最終候選由 handoff 固定。

| 情境 | 正式路徑與修正邊界 | 修後驗證 |
|---|---|---|
| 1 資格暫缺 | report_signature/service.py receive_analyst_signature 的 hold_success 沿用 observe 保存核驗證據與版本。資格查詢中斷不解除送簽限制，明確失效沿用 UC-21-B。 | cfc32f18 執行 run_research_tests "$q" -k 'repair_original_callback or revision_reverify'，exit 0，6 過。原筆可查、單筆及批次 409，原事件原鍵重驗兩次仍 1/1/1。 |
| 2 建立中查無 | report_signature/service.py 的 _flag_unknown_signature_request 在呼叫以例外結束後才寫入原請求的 create_inconclusive 觀察收據。signing.py query_original 對未綁定且無該收據或查詢中版本已變的查無，回 unavailable／unknown。到期 worker 的人工查核旗標不單獨授予重試。finalize 再驗 pending 和交易識別。 | faa7bb09 執行 run_research_tests "$q" -k 'query_during_creation or only_a_confirmed_failure or expiry_after_lookup'，exit 0，9 過。第 1、6 分鐘及到期 worker 插入均保留原筆，查明後 1/1/1。已結束且查無、失敗、取消仍允許重試。 |
| 3 凍結後法遵衝突 | research/service.py _signing 重驗固定覆核人，_stage 優先回 review_required。ResearchPanels.tsx ConfirmContent 列缺項、處理人與重新載入按鈕，保留其他阻擋。 | be9efc55 執行 run_research_tests "$q" -k frozen_conflict，exit 0，1 過。真 People 路由解除衝突，原紀錄相同、409 恢復 202。node --test tests/modules/research/ux5-research-page.test.mjs 初跑 21 過 1 敗，補回同時改派的說明後 ce27f574 的畫面 22 過，exit 0。 |
| 4 來源取代 | report_signature/SigningOutcome.tsx 按 API blocker.code 分流。來源或內容取代、決策變版或終止保留歷史，提示核對授權與新版覆核。 | ce27f574 執行 node --test tests/modules/report_signature/ux5-signing-outcome.test.mjs，exit 0，74 過。含發布前後取代、技術阻塞與原筆查詢。 |
| 5 凍結後 M05 候選拒絕 | research/artifacts.py candidate_scope 只容許已有驗證快照、唯一失敗碼 rejected、已凍結且有簽署的非決策報告繼續核對授權。M07 取代記錄、M05 取代及撤權、研究不採用與決策終態保留。 | 39a2a681 執行 run_research_tests qa/test_ux_v5_foundation.py -k research_rejection_does_not_stop_or_recall_publication，exit 0，2 過。原斷言未改。 |

### 第十一輪整合回歸

產品及測試最終提交 39a2a681e89d06c881ff755fbfec3ef1f51b0ec1。其後僅更新本驗收文件。範圍相疊，筆數分列。沿用 run_research_tests 與上方 q。

```bash
run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
run_research_tests tests/modules/legendflow_delivery/test_ux5_{common_report_access,report_eligibility,redrive_preflight}.py
run_research_tests -p tests.modules.research.lock_trace "$q" qa/test_ux_v5_foundation.py qa/test_ux_v4_people.py tests/modules/research/test_ux5_review_subflow_behavior.py -k 'repair_original_callback or query_during_creation or direct_review_authority or candidate_replacement_at_publication or research_rejection_does_not_stop_or_recall_publication or only_a_confirmed_failure or eligibility_expires_between or second_review_is_asked or reject_blocks_scope or failed_callback_after_lookup or revision_reverify or expiry_after_lookup'
(cd apps/admin && ./node_modules/.bin/tsc -b --noEmit)
node --test --test-concurrency=2 tests/modules/{research,report_signature,decision,publication,legendflow_delivery}/ux5-*.test.mjs apps/admin/tests/research-revision-validation.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs
python3 -B scripts/validate_docs.py && python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_sql.py
git diff --check eae02b94...HEAD
```

| 項目 | 結果與限制 |
|---|---|
| M07、M09 | 分別 73、76 過，exit 0。Python 提示 Starlette TestClient httpx 棄用。 |
| S06／07 及相鄰畫面 | TypeScript exit 0。Node 457 過，0 略過、取消、TODO，exit 0。使用 Vite、JSDOM 及合成 HTTP。 |
| 契約與資料 | 文件、契約、SQL 語法 exit 0。14 模組、372 操作、723 schemas、82 事件、676 正例、681 反例、14 檔 2819 筆 SQL。本輪沿用 M07 內部觀察收據，無 API、事件、正式 migration 或提案變動。無建立結束證據的舊未綁定請求須查原筆，不能只按逾時重送。 |
| operational_acceptance_sha | 待同候選獨審、完整 CI、合併後營運驗收。本機未驗 PG/RLS、正式身分與外部供應商。簽署方式、必要覆核政策仍待核定。 |
| ux_v5_acceptance_report | 待 hosted 1440×900 繁中 Chrome 及完整流程驗收。依派工限制未啟動開發、預覽、瀏覽器測試伺服器或 Compose。 |
| 跨模組選測 | 35 過、229 未選，exit 0。104 組鎖序無循環。涵蓋原筆重驗、到期、失效交接、第二覆核、研究拒絕、來源取代與純技術恢復、M05 拒絕。未重跑舊候選 380 案全集，該輪跨模組 136 組中 9 組成環的既有風險仍見 decision-decline-contract.md。git diff --check 通過。 |

## 第十二輪 PR #681 獨審退修

Codex 退修基底 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a` → `514104e31993c00166e7c17470877e0931bb4712`，generation `99c58c8aaba44ae7aa82af3522f9c0cf`。兩項均為新觸發條件。以下以請求／簽章／發布為計數順序。原表新增兩列，S06.1、S06.2、S07.1、S07.2 沿用原畫面。本輪產品與測試最後提交 `9f348b56ae0c72adb272eb0437602b1d4b258de3`，其後僅更新本文。候選完整 SHA 由 handoff 固定。

在原產品程式上先加入各列測試再修正，測試與修正同一提交。重現紅燈可在隔離副本取各列舊 SHA，僅換入該列綠燈提交的 `qa/test_ux_v5_research.py`。沿用本文 run_research_tests 函式與根目錄 `export PYTHONPATH=.:apps/api/src`、`q=qa/test_ux_v5_research.py`。各列命令為 `run_research_tests "$q" -k '選例'`。合成身分與供應商，實際掛載 HTTP、People 命令、M07、發布和查詢。第一項插入正式揭露後仍呼叫原資格查驗。第二項用另一個 TestClient 插入送簽，並重載記憶體 repository 快照。

| 選例／觸發 | 正式路徑與修正邊界 | 舊版重現 → 修正後 |
|---|---|---|
| `late_signer_conflict` | apps/api/src/modules/report_signature/service.py 的 receive_analyst_signature 在資格與資產 I/O、研究權限重讀後，依 request.signer_id、原憑證與標的再查 _signing_denial。research/service.py 的承辦與覆核檢查保持獨立。資格來源暫缺保留成功證據待查，確定失效隔離並允許交接。 | 514104e3 exit 1，單筆和批次 accepted，原事件重驗 1/1/1。a3d17340e9c2c9b1e91895b754d09102e5b42a5b exit 0，3 過。單筆與重驗 1/0/0，兩項批次 2/0/0，稽核均指向本人原請求及 PEOPLE_INSTRUMENT_CONFLICT。 |
| `signature_key_reservation` | docs/09-api-events.md §5.2。M07 service.py 的 request_analyst_signature 於預查與 reserve 共用 lookup。預約、摘要、原 ID、版本及稽核一起提交。finalize 查歸屬並禁止覆寫。_flag_unknown_signature_request 留下查原筆依據及 503 收據。postgres_repository.py 的 _COMMANDS 載入內部預約。 | a3d17340 exit 1，建立中、回覆遺失各多收一筆 202，正常 1 過。1ea3a0e11c2a042ec5304bec51bdbcea9e876b7d exit 0，3 過。異文均 409，原筆查成立並回呼後 1/1/1，異鍵第二份才達 2/1/1。 |
| `signature_key_reservation and lost` | 追加核對同文重播。M07 domain.py、service.py、http.py 只在回傳時標記錯誤副本，保留狀態碼、錯誤碼與查原筆提示。 | fd83b85fd75372faa6525bbb0896f97061564b01 加標頭斷言 exit 1，503 缺 Idempotency-Replayed。9f348b56 執行 `late_signer_conflict or signature_key_reservation`，6 過、192 未選，exit 0，202 與 503 重播均帶 true。 |

### 第十二輪回歸與驗收範圍

```bash
run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
run_research_tests -p tests.modules.research.lock_trace qa/test_ux_v5_research.py qa/test_ux_v5_foundation.py qa/test_ux_v4_people.py tests/modules/research/test_ux5_review_subflow_behavior.py -k 'late_signer_conflict or signature_key_reservation or uc07_a or uc07_b or uc07_d or repair_original_callback or query_during_creation or direct_review_authority or candidate_replacement_at_publication or research_rejection_does_not_stop_or_recall_publication or eligibility_expires_between or second_review_is_asked or reject_blocks_scope or failed_callback_after_lookup or revision_reverify or expiry_after_lookup'
run_research_tests qa/test_ux_v5_research.py qa/test_ux_v5_foundation.py -k 'repair_original_callback or query_during_creation or frozen_conflict or research_rejection_does_not_stop_or_recall_publication or uc07_b_n01 or uc07_b_second_attempt or timed_out_item'
node --test --test-name-pattern='frozen compliance|source replacement requires' tests/modules/{research/ux5-research-page,report_signature/ux5-signing-outcome}.test.mjs
run_research_tests --collect-only tests/modules/report_signature/test_ux5_postgres_recovery.py
python3 -B scripts/validate_docs.py && python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_sql.py
git diff --check origin/dev...HEAD
```

| 項目 | 結果、限制與後續 |
|---|---|
| M07、畫面選測 | 9f348b56 M07 73 過，Node 3 過，exit 0。合成 JSDOM 覆蓋凍結覆核衝突與來源取代。Python 有 Starlette TestClient 棄用警告。各組有重疊，不加總。 |
| 持久化 | fd83b85f 僅收集 PG 66 案，包含 tests/modules/report_signature/test_ux5_postgres_recovery.py 的 test_signature_key_reservation_survives_restart，未執行。database/proposals/ux-v5/research/report-signature-persistence-contract.md 記錄預約與結果分開新增。舊版完成收據可重播，舊版未知且未留鍵者無從回填，須原筆對帳。收據保留期須涵蓋待查期。 |
| 契約 | fd83b85f 文件、契約、SQL 語法 exit 0，14 模組 263 案，372 操作、723 schemas、82 事件、676 正例、681 反例、14 檔 2819 筆 SQL。整份 PR 含 API 增量，本輪無 API schema、事件或正式 migration 變更。 |
| operational_acceptance_sha | 待同候選獨審、完整 CI、合併及營運驗收。依協作指南 §0.7，PG／RLS 與正式 runtime 留 hosted 驗。尚無真實供應商證據，簽署方式與覆核政策待核定。 |
| ux_v5_acceptance_report | 待 hosted 1440×900 繁中 Chrome 及完整流程驗收。本機未啟動開發、預覽、瀏覽器測試伺服器或 Compose。 |
| 跨模組與上輪回歸 | fd83b85f 啟動含 lock_trace 的選測，54 過、216 未選，exit 0，104 組鎖序無環。這組載入的是補錯誤回應標頭前的程式。9f348b56 重跑受影響的逾時、待查、批次及前輪案例，16 過、211 未選，exit 0。上輪 385 案全集的 136 組鎖序中 9 組成環，含 recovery/sources.py 與 M07，本次未重跑全集，不能排除風險。 |

### PR #681｜Codex 獨審 f2f0e3ba 退修，原表續記

共同基底 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a`，退修 `f2f0e3ba06e10a66000db7e766b2945e27d2a5f0`，generation `8f7fb368a3314277a9f0d8cc410c3884`。以下為原 owner 的修復檢查點。五項是本輪新觸發，上輪本人衝突與跨報告搶鍵另跑回歸。依 UC-07-B/C/D、S07.1、S07.2、docs/09-api-events.md §5.2。未改畫面、公開 API、事件或正式 migration。

在退修碼上先加 `ae5244b604b60f917ececbddfd955db700f858f8` 的 qa/test_ux_v5_research.py 跑 A，exit 1，12 敗、3 過、198 未選。重現用獨立副本保留舊產品碼，僅換入該版測試。下表簡稱檔案相對 apps/api/src/modules/report_signature/。正式 HTTP、M07、M08 與 recovery，合成身分、簽署供應商與指定依賴故障。reload_signatures 重載記憶體快照，未操作真實客戶或外部服務。計數依序為請求、簽章、發布。

| 觸發與原入口 | 退修版實測 | 修正位置、重載與證據 |
|---|---|---|
| 1 建立途中成功回呼，含建立回覆遺失 | A early 4 敗 2 過。錯摘要後可 accepted 或查得 established，早到成功後負查得 failed | service.py receive_analyst_signature、_run_command、finalize 和 signing.py _facts 保存原事件、交易參照、文件與整包摘要。未綁定回 503 供原鍵重送，僅建立結果或原筆查詢可綁定。矛盾時單筆及批次阻擋 1/0/0，相符後 1/1/1。B 初版 202 後核對舊 PG 測試，C 恢復原 503 並保留觀察。 |
| 2 簽章檔暫不可讀 | A evidence 2 敗，sha256_of 故障回 503 未保留成功 | service.py hold_success 涵蓋 exists 與 sha256_of 暫時故障。保留待驗事實，負查不可重簽，相符後同事件重送兩次只得 1/1/1。 |
| 3 恢復工作台與 S07.2 交錯 | A recovery 2 敗 1 過。成功後查失敗得 failed，先失敗後成功回呼被 accepted | **未解**。../recovery/sources.py RecoverySources.lookup 443–467 直接呼叫 adapter.lookup，../recovery/service.py _handle_command 僅存 investigation。已用 progress 申請 Supervisor 協調 sources.py。應在原授權及版本核對後以原本人、目的、鍵與關聯識別走 SigningDesk.query_original，保留查後人員／會員授權複核，不從 M07 反讀 recovery。須重跑兩方向、相符成功、轉職、撤權及鎖序。 |
| 4 首筆 create_session 拋 TimeoutError | A transport 2 敗，單筆及批次首次 500 | service.py request_analyst_signature 在保存未知收據後把 TimeoutError 轉為相同 503。signing.py request_batch 續送第二筆，重播維持 unknown、waiting 且不再建立。 |
| 5 批次在回呼後重播或新簽資格服務中斷 | A batch 2 敗，重播變 verified 或 503 | signing.py request_batch 先核對身分、鍵及摘要，再驗新簽資格。按本人與租戶另存預約和首次 202，postgres_repository.py _COMMANDS 讀回兩者。相同 POST 原收據，異文 409，GET 才更新。既有舊清單缺原回應或預約尚未完成時只可查原批次，POST 409。見 database/proposals/ux-v5/research/report-signature-persistence-contract.md。 |

下列命令沿用本文 run_research_tests。各組有重疊。

```bash
export PYTHONPATH=.:apps/api/src
q=qa/test_ux_v5_research.py
# A
run_research_tests "$q" -k 'test_review_early or test_review_evidence or test_review_recovery or test_review_transport or test_review_batch'
# B
run_research_tests "$q" -k 'test_review_early or test_review_evidence'
run_research_tests "$q" -k 'test_review_transport'
run_research_tests "$q" -k 'test_review_batch or uc07_d_'
# C
run_research_tests -p tests.modules.research.lock_trace "$q" -k 'test_review_early or test_review_evidence or test_review_transport or test_review_batch or signature_key_reservation or query_during_creation or late_signer_conflict or uc07_b_e01'
run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
run_research_tests --collect-only tests/modules/report_signature/test_ux5_postgres_recovery.py
# D
run_research_tests "$q" -k 'test_review_early or test_review_batch or uc07_d_ or test_review_recovery'
python3 -B scripts/validate_docs.py && python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_sql.py
git diff --check origin/dev...HEAD
```

| 版本／驗收項 | 結果 |
|---|---|
| B | ae5244b6 早到和證據 8 過，82551823 逾時 2 過，9d333295 批次 8 過，各 exit 0。 |
| C 持久化 | cd0d95a7f08d4370606783508cd980773844a548 M07 選測 73 過，PG 只收集 69 案，各 exit 0。補 test_pending_success_survives_restart、既有程序中斷及批次跨重啟測試。PG/RLS 與跨程序執行待 hosted。Python 有 Starlette TestClient 棄用警告。 |
| C 回歸 | cd0d95a7 23 過、190 未選，exit 0。97 組鎖序無環，未覆蓋上輪全組 136 組中的 9 組成環，無法排除風險。 |
| D | e09fe5a6cd9b51c10b53929cdf9549c3c2773fb5，15 過、2 敗、196 未選，exit 1。僅 test_review_recovery_lookup 的 verified-failed、failed-verified 仍失敗，結果同 A。早到、批次原收據、資格中斷、異文、越權及相符成功均過。文件、契約與 SQL 語法 exit 0（372 操作、723 schemas、82 事件、676 正例、681 反例，14 檔 2819 筆 SQL）。git diff --check origin/dev...HEAD 於 95593d11 通過。 |
| operational_acceptance_sha | 未交審。待第 3 項修復、完整回歸、同候選獨審、CI、合併及營運驗收。真供應商、正式設定、簽署方式及覆核政策待驗。 |
| ux_v5_acceptance_report | 待 hosted 1440×900 繁中 Chrome 及完整流程。此 VM 未啟動開發、預覽、瀏覽器測試伺服器或 Compose。 |

### 退修 3 續查（PR #681，Codex 對 f2f0e3ba 的獨審，UC-07-B）

共同基底 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a`。沿用上方 run_research_tests、合成供應商、正式 TestClient 入口與記憶體庫快照重載。未變更產品碼、契約或 migration。

| 版本 | 命令與實際結果 | 尚未通過的條件 |
|---|---|---|
| b00f02b8a15646c0cd7d33330cb354c32b04ddbe | `run_research_tests qa/test_ux_v5_research.py -k test_review_recovery_lookup` exit 1，2 敗、1 過、210 未選 | 恢復頁先查成功，S07.2 回 failed。恢復頁先查失敗，成功回呼卻 accepted。相符成功通過。 |
| 75320c604ff9a8cb686c0b58674c4ebcae6bcbdd | `run_research_tests qa/test_ux_v5_research.py -k test_review_recovery_lookup_after_s07_success` exit 1，1 敗、213 未選 | 反向先在 S07.2 查得 established，重載後恢復頁查得 HTTP 200、last_lookup.state=failed，預期 unknown。後續重載與禁止單筆及批次重簽斷言尚未執行。 |

兩次各有一則 Starlette 棄用警告。恢復頁的 `RecoveryService._plans` 對同版 failed 可列 replay_event，不能把矛盾結果當成確定失敗。斷點在 `apps/api/src/modules/recovery/sources.py` 的 `RecoverySources.lookup` 443–467。該檔待 Supervisor 依 §0.7 核對衝突後擴原卡範圍。保留原簽署者、職務、版本、交易指紋與合成供應商檢查，使用 M07 `SigningDesk.query_original` 的 result 決定觀察值，provider_state 僅用於辨別 unavailable。沿用原鍵與 correlation_id。保留 `recovery/service.py` 查後權限與歸屬核對，避免 M07 反查恢復庫。須覆驗逾時、同鍵重播、權限撤回、相符成功及上述兩入口順序。兩項 acceptance 狀態同上。

#### 兩入口合併重現與接入核對

在 PR #681 的 `ba3017cbc076c9ba08ed936912658e4a4816befd`（共同基底同上），執行 `run_research_tests qa/test_ux_v5_research.py -k test_review_recovery_lookup`，exit 1。3 敗、1 過、210 未選、Starlette 棄用警告 1。第 2931、2948 行兩種入口次序都把成功後的矛盾結果從預期待查判為 failed。第 2950 行先查失敗再收到成功回呼，預期 quarantined 卻 accepted。兩次成功相符通過。

接入時沿用 `RecoveryService._handle_command` 產生的 `ux4-recovery:` 加 64 位摘要（共 77 字元，符合 M07 的 8–128 字元限制）。`SigningDesk.query_original` 會在成功或矛盾時遞增請求版本，明確失敗時會呼叫 `_reopen_for_retry`。查前仍須核對原版本，查後沿用恢復服務重讀職務、報告版本 ID、簽署者與交易指紋的判斷，保留更新後的 revision。不可把簽署加入要求查前後物件完全相同的 LOOKUP_ONLY。須保留 `qa/test_ux_v4_recovery.py::test_signature_transfer_takes_effect_during_lookup` 中途轉職回 403 且不寫恢復紀錄的檢查。本輪僅核對原始碼與重現，未改契約、migration 或產品行為。兩項驗收仍待驗。

#### 退修 3 正向對照（UC-07-B 步驟 3、4）

共同基底 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a`，測試提交 `f56abed85f53c73a43362a036b5967ebfd245ad3`。沿用上述 TestClient 與合成供應商，執行 `run_research_tests qa/test_ux_v5_research.py -k test_review_recovery_lookup`，exit 1，4 敗、2 過、210 未選、Starlette 棄用警告 1。

| 入口與查詢結果 | 重載與重試結果 |
|---|---|
| S07.2 查原筆 failed | 通過。重載後可重試，相同摘要再次本人確認後保留 failed、verified 兩次紀錄，2 筆請求、1 筆簽章、1 次發布。 |
| 恢復頁查同型原筆 failed | 第 2936 行失敗。恢復頁 HTTP 200 且 last_lookup.state=failed，重載後 S07.2 仍 waiting，後續重試斷言未執行。 |
| 相符成功及矛盾結果 | 相符成功通過。第 2961、2978 行仍誤判 failed，第 2980 行仍誤收 accepted。 |

本輪僅新增測試。核對 origin/dev `287bdc8b1a5fb90ffef316f8f27e7a5f00068a04` 的 recovery 模組與測試提交無差異。上節接入位置仍待 Supervisor 擴原卡 write_scopes。未變更產品碼、契約或 migration。operational_acceptance_sha 與 ux_v5_acceptance_report 待驗，未執行瀏覽器、PG 或外部供應商驗收。

#### 退修 3 恢復頁連查與供應端隔離（UC-07-B，PR #681）

共同基底 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a`。在 `ca8c72f3123b8716c9962d55a3ba2c127bf20a34` 接回 cases.patch，提交 `cf0e002b3cbdc24991616c882ffdcccf3810fc3d` 只新增 qa/test_ux_v4_recovery.py 五例。使用合成身分、供應商替身、正式 TestClient 與記憶體快照。沿用上方 run_research_tests 定義。

```bash
run_research_tests qa/test_ux_v5_research.py qa/test_ux_v4_recovery.py -k 'test_review_recovery_lookup or test_signature_transfer_takes_effect_during_lookup or test_signature_recovery_conflict_never_authorizes_replay or test_signature_recovery_does_not_consult_a_different_provider'
# root 指本機主庫，以下為交接包的臨時離線副本
PYTHON="$root/.venv/bin/python" bash "$root/../longhao-follow-1230-32/packet/research/verify.sh" "$PWD" after
```

| 項目 | 分支實測與離線對照 | 邊界 |
|---|---|---|
| 恢復頁與 S07.2、回呼交錯 | cf0e002b 第一條 exit 1，195.81s，9 敗 4 過，224 未選，1 警告。原 4 敗仍在 qa/test_ux_v5_research.py:2936、2961、2978、2980。轉職兩例、直接查失敗後重試及相符成功通過。 | RecoverySources.lookup 直接查 adapter，未共用 M07 查原收據。 |
| 重載後矛盾、供應商不一致 | 新增五例全敗。verified 後 failed 或 rejected 回 failed，cancelled 或 not_found 未標記人工覆核。供應商不同仍送出一次查詢。 | qa/test_ux_v4_recovery.py:812、819、845。必須阻止重送、錯誤簽章和發布。 |
| 單檔提案 | 第二條 exit 0，離線樹 `c8c68a1331638362fe304ed9ab308a3a6deb468f`。腳本執行期間更新，同一組跑兩次，各 13 過、224 未選、2 警告（301.43s、182.76s）。首次用系統 Python 的隔離環境缺 pytest，exit 1，未列為產品測試。 | query.patch SHA256 `69bfb6d4873bbf947e4b0ba95fae8ad701c3f401595bf69f13c81e8e17e65804`。保留授權、版本、交易指紋、合成與供應商核對，以同鍵及 correlation_id 呼叫 SigningDesk.query_original，保留 RecoveryService 查後重讀職務及歸屬。待 Supervisor 協調 apps/api/src/modules/recovery/sources.py 寫入範圍，分支尚無產品修正。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 皆待驗。退修 1、2、4、5 見前表，本輪未重跑。 | 未改契約、migration、畫面。待正式修正後回歸、獨審、同版 CI、合併及 hosted 1440×900 繁中驗收。未驗 PG、真實供應商及正式設定。 |

### 2026-12-30 原件對帳 UC-06.entry、UC-06.recovered（#681，未交審）

主庫 `.artifacts/ux4-uat-acceptance-audit-7253c900/audit-390-report.md` 的受測版
`7253c90065bbc2c5591360c4e25bb14255fe3efa` 未改。共同基底 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a`，
對照 dev `287bdc8b1a5fb90ffef316f8f27e7a5f00068a04` 與起始 PR `3b1dd7f926cead64ac4be550e4bd284bb9db2ef1`。
以下回歸與隔離提案存於 `b2e9c1bc186955ddbe69a574f4b85b588cac7731`，未改產品、契約、migration 或共用畫面。

| 情境 | 程式與檢查 | 實測結果及邊界 |
|---|---|---|
| UC-06.entry | ReviewQueueScreen → FetchM06Api → M06Controller → AgoraReviewService.list_review_cases，tests/modules/agora_review/test_uat.py，apps/admin/tests/research-uc06.mjs | dev 未帶 assigned_to_me，直接給 true 仍取未指派 001，預期本人 003。#681 分頁先按租戶與本人篩選，limit=1 依序 003、005，total 2、1，排除同 actor 異租戶、未指派及同事。保留 analyst 未篩選時可見未指派供認領，analyst_reviewer 可見同租戶全列。 |
| UC-06.recovered | ReportVersionsScreen.freeze → FetchM07Api.getSigningPackage → freezeReportVersion。tests/modules/research/test_ux5_review_subflow_behavior.py 走 TestClient 及 M07 真實凍結檢核 | dev 送空陣列且無核准仍 POST。#681 無核准提示且不送，成功送最新核准、雙摘要、If-Match 與冪等鍵。API 確認簽署包 ID、version、missing_reviews、前後版核准無交集，空、舊版、缺一類、11 筆各 422，同 ETag 雙核准 200 ready_to_sign。 |
| 缺部分覆核、核准缺 ID、包的 report_version_id 或 version 不符 | tests/modules/research/uc06-freeze.patch 含四個重現與隔離修正 | #681 每例仍 POST 一次，這只證明送件，未證明後端接受。隔離修正後各有提示、零 POST。待 Supervisor 移交 research.tsx 後才套用。 |
| 退修 3、operational_acceptance_sha、ux_v5_acceptance_report | 見上節 query.patch 與退修 1/2/4/5 紀錄 | 未重套 cases.patch。仍待 recovery/sources.py 單檔授權及畫面交接，未交審。兩項 acceptance 待驗。合成資料、記憶體及 jsdom 攔截 HTTP，未驗 PG、真實外部服務、正式設定或 hosted 1440×900 瀏覽器。 |

使用主庫 .venv Python 3.12、前述 run_research_tests、Node v22.23.5。API 合跑 exit 0，15 過、30 未選、2 棄用警告。以下隔離重現由分支根目錄開始，測試檔取上述 b2e9c1bc。首次 dev 副本缺 workers 未列為產品結果，補齊後重跑。

```bash
export PYTHONPATH="$PWD/apps/api/src:$PWD"
run_research_tests tests/modules/agora_review/test_uat.py tests/modules/research/test_ux5_review_subflow_behavior.py -k 'test_uat or uc06_recovered'
d=$(mktemp -d)
git archive 287bdc8b apps/admin apps/api workers tests/modules/agora_review | tar -x -C "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
cp tests/modules/agora_review/test_uat.py "$d/tests/modules/agora_review/"
cp apps/admin/tests/research-uc06.mjs "$d/apps/admin/tests/"
(cd "$d" && PYTHONPATH="$PWD/apps/api/src:$PWD" python3 -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/agora_review/test_uat.py -k uc06_entry) # exit 1，1 敗 13 未選
(cd "$d/apps/admin" && node --test tests/research-uc06.mjs) # exit 1，子例 1 過 3 敗
d=$(mktemp -d)
git archive b2e9c1bc apps/admin | tar -x -C "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
(cd "$d/apps/admin" && node --test tests/research-uc06.mjs) # exit 0，4 子例過
patchfile="$PWD/tests/modules/research/uc06-freeze.patch"
(cd "$d" && git apply --include=apps/admin/tests/research-uc06.mjs "$patchfile")
(cd "$d/apps/admin" && node --test tests/research-uc06.mjs) # exit 1，4 過 4 敗
(cd "$d" && git apply --include=apps/admin/src/screens/research.tsx "$patchfile")
(cd "$d/apps/admin" && node --test tests/research-uc06.mjs && node_modules/.bin/tsc -b) # 各 exit 0，8 子例過
```

## UC-06 交接包分段接回與缺欄位回歸（#681，非交審候選）

起點 370da5b82e449cf6296710934caf65c13ade0a08，origin/dev 287bdc8b1a5fb90ffef316f8f27e7a5f00068a04，merge base eae02b94f4511613b7f58ab04f462a0bb86a3b3a。依原卡保留 research.tsx 交接，未動共用畫面。套用 02-freeze.patch、05-team.patch 的兩個 Python 測試及既有 jsdom 案件 fixture。未套 01、03 或混合角色 04。無 API、事件、資料表或 migration 改動。

| 項目 | 正式路徑與證據 | 結果及限制 |
| --- | --- | --- |
| UC-06.entry、recovered | 492361335f494c18c82f6d84923f195e6eb7b36a 的 test_uat.py 與 test_ux5_review_subflow_behavior.py，延伸前節兩例 | API 15 過、30 未選，工作清單 1 過，各 exit 0、兩個棄用警告。改派後舊游標不得看原件，新案不進舊快照。舊 ETag 412、重複等錯誤 422，重讀仍未凍結，同版核准可凍結。 |
| 已閱資料和即時資料同缺租戶、案件或兩種摘要之一 | 5c47c0590ba7eea4e5e02b9baca10db87f0837e4 的 prepareFreeze，以 648c690b 的 research-prepare-freeze.mjs 直接呼叫，模擬兩個 GET。research/signing.py package 提供案件及依政策計算的 missing_reviews，M07 service.py freeze_report_version 負責 CAS、摘要與核准檢查 | 舊版 exit 1，2 過 4 敗，四例皆未拒絕。648c690b260e82a0a8a10438dc2c6cc8791a3d05 加欄位格式檢查，6 過。僅需專業覆核的正例仍可準備送件，過期 ETag 拒絕。ReportWorkbench 已改顯示凍結結果，正式 ReportVersionsScreen 尚未接入 prepareFreeze。 |
| 共用畫面 | 648c690b 執行下列 Node 與 tsc，另在 archive 副本接剩餘兩檔 | 分支 Node 13 過，副本 32 過，均含父測試，兩次 tsc 及 Node 各 exit 0。副本涵蓋換人、翻頁、部分核准、跨案、權限及連點。jsdom 攔截 HTTP，不能證明後端接受或正式瀏覽器驗收。 |
| 退修 3、1/2/4/5、operational_acceptance_sha、ux_v5_acceptance_report | recovery/sources.py 仍直查 adapter，未在 write_scopes。query.patch 在 648c690b git apply --check exit 0，尚未套用。勿重套 cases.patch | 退修 3 沿用前節 9 敗、隔離 13 過。1/2/4/5 前輪修復待整合回歸。未交審。正式 CI、合併、兩項驗收、1440×900、PG 與外部服務未驗。簽署方法仍待核定。 |

主庫 .venv Python 3.12、前述 run_research_tests、Node v22.23.5。畫面移交後只接以下兩次 git apply 所列部分。02 與 05 的其他檔已接回。

```bash
run_research_tests tests/modules/agora_review/test_uat.py tests/modules/research/test_ux5_review_subflow_behavior.py -k 'test_uat or uc06_recovered'
run_research_tests qa/test_ux_v5_workbench_assignment.py::test_review_take_over_needs_both_roles_and_an_empty_case
node --experimental-strip-types --test --test-concurrency=1 --test-reporter=spec apps/admin/tests/research-prepare-freeze.mjs apps/admin/tests/research-uc06.mjs tests/modules/research/ux5-research-screens.test.mjs
(cd apps/admin && node_modules/.bin/tsc -b)
p="$HOME/workspace/longhao-follow-1230-33/packet/research"
set -e
d=$(mktemp -d)
echo "$d"
git archive 648c690b apps/admin tests/modules/research/ux5-research-screens.test.mjs | tar -x -C "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
patchfile="$PWD/tests/modules/research/uc06-freeze.patch"
(cd "$d"
git apply "$patchfile"
git apply --include='apps/admin/*' "$p"/05-team.patch
node --experimental-strip-types --test --test-concurrency=1 --test-reporter=spec apps/admin/tests/research-prepare-freeze.mjs apps/admin/tests/research-uc06.mjs tests/modules/research/ux5-research-screens.test.mjs
cd apps/admin && node_modules/.bin/tsc -b)
```

### #681 快檢 52634136426 與兼任角色（UC-06.entry，未交審）

起點 ec2934739fd930d1e94875ca85c56f77b6799cee，dev 287bdc8b1a5fb90ffef316f8f27e7a5f00068a04，共同基底 eae02b94f4511613b7f58ab04f462a0bb86a3b3a。未改 RBAC 表、公開契約、事件、migration 或外部專案。以下沿用上節 Python 3.12 與 Node 22.23.5。

| 觸發 | 舊版與修正位置 | 驗證與限制 |
| --- | --- | --- |
| [快檢唯一失敗](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52634136426/job/162879712841) | ec293473 的 M06 159 過 1 敗。test_uat.py 的 test_uc06_entry_assignment_and_tenant_precede_pagination 以第一租戶的 consumer 建立外租戶案件，postgres_repository.py 的 _check_tenant 正確拒絕。bc26acd4282e18a1978e86aa2270d23d3aaa79ac 在 tests/modules/agora_review/ 的 conftest.py、test_uat.py、test_ux5_postgres_recovery.py 讓記憶體共用儲存，PG 用同庫分租戶的 _app，補齊 _seed_tenant 的候選 4–6。 | 原斷言及 PG 重放均保留。修正後記憶體 UAT 14 過。下列 b200e67b 正式 repository 與一次性 PG 單例 1 過 60 未選。 |
| 兼任角色列舉同事案件 | 依 config/rbac-matrix.csv 的 list_review_cases 與 longhao_platform/work_items.py 的未篩選查詢，採只有 analyst_reviewer 可跨承辦人列舉的解讀。bc26acd4 加 b200e67b 測試後，M06Controller 兼主管看到同事第 4 案，1 敗 13 未選，exit 1。b200e67b97e271362845f1a835b9ba2c3a3c40b8 的 apps/api/src/modules/agora_review/service.py list_review_cases 在截頁前限制範圍。 | 同例 1 過 13 未選。兼簽署、主管、法遵只見本人及未指派，兼覆核員可列全租戶，四者選本人均只見本人。未調整單案、指派、簽署權限。工作清單 13 過。 |
| 畫面仍待單寫移交 | b200e67b 的隔離副本依前節接 05 後，加下版三組角色，兼主管與法遵兩子例未送 assigned_to_me=true，Node exit 1，24 過 3 敗含父例。 | cc31a4c7cc796063507c404dc98d050d5af15892 的 tests/modules/research/uc06-freeze.patch 整合原提案、05 的畫面及測試、04 的畫面角色條件與三組兼任測試。乾淨副本單套此檔後 Node 35 過，tsc 過。jsdom + 模擬 HTTP。分支正式畫面仍未套用。**取代前節兩次套用指令，移交後只套這份，勿再套 02、04、05。** |

分開執行以下命令。把 M06 與 qa 放同一 pytest 時 conftest 同名造成 5 個收集錯誤，分開後正常。第 1–6 條在 b200e67b，畫面副本在 cc31a4c7。

```bash
run_research_tests tests/modules/agora_review/test_uat.py -k uc06_entry
run_research_tests tests/modules/agora_review/test_ux5_postgres_recovery.py -k uc06_entry
run_research_tests tests/modules/agora_review --ignore=tests/modules/agora_review/test_ux5_postgres_recovery.py --ignore=tests/modules/agora_review/test_ux5_review_postgres_store.py
run_research_tests qa/test_ux_v5_workbench_assignment.py
run_research_tests -p tests.modules.research.lock_trace qa/test_ux_v5_research.py -k 'test_review_early or test_review_evidence or test_review_transport or test_review_batch or signature_key_reservation or query_during_creation or late_signer_conflict or uc07_b_e01'
run_research_tests tests/modules/agora_review/test_ux5_postgres_recovery.py tests/modules/agora_review/test_ux5_review_postgres_store.py
(
set -e
d=$(mktemp -d)
echo "$d"
git archive HEAD apps/admin tests/modules/research/ux5-research-screens.test.mjs | tar -x -C "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
patchfile="$PWD/tests/modules/research/uc06-freeze.patch"
cd "$d"
git apply "$patchfile"
set -o pipefail
node --experimental-strip-types --test --test-concurrency=1 --test-reporter=spec apps/admin/tests/research-prepare-freeze.mjs apps/admin/tests/research-uc06.mjs tests/modules/research/ux5-research-screens.test.mjs |tail -10
cd apps/admin && node_modules/.bin/tsc -b && echo typecheck-pass
)
```

| 項目 | 結果與未驗範圍 |
| --- | --- |
| M06 | 89 過（含 host 測試）及 PG 兩檔 71 過，共 160 過。上述分組均 exit 0，先前單例不重計。 |
| 退修 1、2、4、5 | 23 過、193 未選，exit 0。97 組鎖序未見循環，未排除前表全組風險。M06 第一組、工作清單與簽署各 2 個棄用警告。 |
| 退修 3 | 同前，query.patch 摘要未變，git apply --check 過。待 Supervisor 加入 apps/api/src/modules/recovery/sources.py，只套 query.patch。交錯恢復 9 敗仍未在分支修復。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 待畫面移交、退修 3、整合回歸、同版獨審、CI、合併、營運與 1440×900 繁中驗收。未驗正式供應商、簽署方法及覆核政策。 |

### 2026-12-30 UC-06 換人時停止舊版本讀取，UC-07-B 隔離回歸

#681 起點 0bda4d8186e723bbef37cfc90e813bc008513c61 快檢成功，origin/dev b989815019f4606d9bb993c9b1b41913a5886f5d，merge base eae02b94f4511613b7f58ab04f462a0bb86a3b3a。保留原分支歷史。A 為起點，B 為 9c188a6dc9fc22597841aba997c213ed5f891b7f，C 為 6862067f86d212bb893aa81bfb926328b6fee3df。Node v22.23.5，Python 3.12.3。

| 情境 | 依據及重現 | 結果及限制 |
| --- | --- | --- |
| 凍結前換人 | apps/admin/src/features/report_signature/prepareFreeze.ts 讀完 getReportVersion，先確認嘗試仍有效才讀 getSigningPackage。apps/admin/tests/research-prepare-freeze.mjs 的 C 測試套 A 原函式 exit 1，6 過 1 敗，出現 unexpected package read。 | C 原分支單檔 7 過，六檔 49 過，git diff --check origin/dev...HEAD 過，均 exit 0。正式畫面尚未接此函式。 |
| ReportVersionsScreen | A 隔離套舊 uc06-freeze.patch，加 B 兩個延遲子例，切換 actor 後版本回來仍發出 GET signing-package，無 POST。Node exit 1，27 過 2 敗含父例。 | B 隔離單套新版 tests/modules/research/uc06-freeze.patch，ScopedReportVersions 傳入 pending 比對，換人後舊版本不讀包，舊包回來不 POST。六檔 72 過、tsc -b 過，各 exit 0。jsdom 模擬 HTTP。待單寫移交後只套新版 SHA256 fb174de1986fc15bc45f96512290ad0fe8003e51a98fd9d2ad4d306210958223。 |
| 退修 3 | A 隔離套當時畫面提案與前述 query.patch，RecoverySources.lookup 改用 SigningDesk.query_original。對 #670 9142db4b 的 sources.py 及 #681 各 git apply --check 過，僅證明補丁適用。 | 隔離 13 過、224 未選、2 警告，exit 0，101 組鎖序未見循環。合成 TestClient，未排除全組循環。正式分支仍待 Supervisor 加入 apps/api/src/modules/recovery/sources.py，保留原 9 敗。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 退修 1、2、4、5 沿用上節，未改 API、事件或 migration。 | 仍待兩處接回、整合回歸、獨審、同版 CI、合併、營運及 hosted 1440×900 繁中驗收。未驗真實提供者、PG、正式簽署與覆核政策。 |

以下在各版 git archive 的隔離副本執行，apps/admin/node_modules 連到既有依賴。A 的換人重現先以 B 的提案測試取代 A 提案測試，保留 A 畫面與函式。C 原分支直接執行六檔，不套提案。

```bash
node --experimental-strip-types --test apps/admin/tests/research-prepare-freeze.mjs
# B 隔離畫面
git apply tests/modules/research/uc06-freeze.patch
node --test --test-reporter=spec apps/admin/tests/research-uc06.mjs
node --experimental-strip-types --test --test-concurrency=1 --test-reporter=spec apps/admin/tests/research-{prepare-freeze,revision-validation,uc06}.mjs tests/modules/research/ux5-{research-page,research-screens,upload-recovery}.test.mjs
(cd apps/admin && node_modules/.bin/tsc -b)
# A 的另一份隔離副本，pack 為主庫相對 ../longhao-follow-1230-32/packet
git init -q
git apply tests/modules/research/uc06-freeze.patch "$pack/research/query.patch"
PYTHON="$root/.venv/bin/python" bash "$pack/offline.sh" -p tests.modules.research.lock_trace qa/test_ux_v5_research.py qa/test_ux_v4_recovery.py -k 'test_review_recovery_lookup or test_signature_transfer_takes_effect_during_lookup or test_signature_recovery_conflict_never_authorizes_replay or test_signature_recovery_does_not_consult_a_different_provider'
```

### #681 續查 UC-07-B/D，S07.1 與 S07.2 換人及批次待查

共同基底 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a`，本輪起點 A `08dc4edaa2380988ec57f0e834e97a798f45412c`，修正 B `71eb816646bdac3a6f2d594f33ee1bbc59861e53`，檢查時 origin/dev `c46785262a34146321d0d1c034c6cd40c8be5343`。沿用 Codex 對 f2f0e3ba 的五項退修。以下為新增的恢復情境。

`apps/api/src/modules/report_signature/signing.py` 的 SigningDesk.batch_by_key 依 tenant_id、actor_id、原請求鍵查詢，batch 會再查權限。另一位簽署人查無資料，無法證明原簽署人沒有送出。改動在 `apps/admin/src/features/report_signature/SignWorkspace.tsx` 的 batchStore、signBatch、findBatch。測試在 `tests/modules/report_signature/ux5-signing-outcome.test.mjs`，實際掛載 SignScreen，jsdom 模擬身分及 HTTP。

| 情境 | A 加 B 測試 | B |
| --- | --- | --- |
| 同一分頁同版換人再切回 | 第二人仍可按查詢原批次 | 按 actor_id 與版本分存。原本人可查回原鍵，全程一筆 POST。 |
| 舊版未記名鍵 | 404 刪除原鍵 | 提示切回原公司由原簽署人查詢，查到批次才清除。舊鍵若一直查無，無法自動判定歸屬，維持待查。 |
| 查無報告、只可讀本人結果、換公司、回原公司 | 報告與結果都拒絕時仍可查。前一版測試亦見換公司發出一次請求。 | 前者停用，僅可讀本人結果時保留查詢，404 仍待查。版本租戶不同不送查詢。核對原租戶後 resource_not_found 才可重新確認。 |
| 回覆晚於重開及下一次送件 | 第一筆回覆刪去第二筆待查鍵，重開無查詢按鈕 | 只清除相同請求，重開查回第二鍵。第二筆在模擬明確查無後由使用者重新確認。 |

重現以 A 的 git archive 取 apps/admin，連結相同 node_modules，再放入 B 的測試檔。第一行 A 退出 1，四敗。B 分支整組 354 過，零略過，含上述四例。B 的另一份隔離副本只套前節 fb174de1 畫面提案，151 過，零略過。兩組 tsc -b 與測試均退出 0。過程中 813e2a01 的 tsc 報首項可能不存在，改以非空 tuple 約束。1673d695 單檔 77 過 1 敗，原因為模擬仍允許讀本人結果，B 分開覆蓋完全拒絕和僅可讀本人結果。

```bash
node --test --test-name-pattern='original company|late original receipt|another signer cannot|legacy batch' tests/modules/report_signature/ux5-signing-outcome.test.mjs
# B，分支
(cd apps/admin && node_modules/.bin/tsc -b)
node --experimental-strip-types --test --test-concurrency=1 tests/modules/report_signature/*.mjs tests/modules/research/*.test.mjs apps/admin/tests/research-{prepare-freeze,revision-validation,uc06}.mjs
# B，隔離畫面
git apply tests/modules/research/uc06-freeze.patch
(cd apps/admin && node_modules/.bin/tsc -b)
node --experimental-strip-types --test --test-concurrency=1 apps/admin/tests/research-{prepare-freeze,revision-validation,uc06}.mjs tests/modules/research/ux5-{research-page,research-screens,upload-recovery}.test.mjs tests/modules/report_signature/ux5-signing-outcome.test.mjs
```

#### 退修 1–5 合套回歸與鎖序

A 的獨立 git archive，git init 後無 remote。pack 同前節。query.patch SHA256 `69bfb6d4873bbf947e4b0ba95fae8ad701c3f401595bf69f13c81e8e17e65804`。只在副本執行以下命令。

```bash
git apply tests/modules/research/uc06-freeze.patch "$pack/research/query.patch"
PYTHON="$root/.venv/bin/python" bash "$pack/offline.sh" -p tests.modules.research.lock_trace qa/test_ux_v5_research.py qa/test_ux_v4_recovery.py
```

| 項目 | 結果及限制 |
| --- | --- |
| 退修 1、2、4、5 及 3 的原筆查詢 | 合成 TestClient 整組 237 過、0 略過、2 警告，1054.61 秒，退出 0。退修 3 的原 9 敗僅在套用 query.patch 的副本消除。正式分支的 RecoverySources.lookup 仍待移交。 |
| 鎖序風險 | 133 組中 9 組成環。復原命令 recovery/http.py:135 → recovery/service.py:203 → longhao_platform/store.py:127 → recovery/service.py:220 → recovery/sources.py:206 → report_signature/service.py:1213 先持平台鎖再讀 M07。反向 decision/service.py:591 → decision/research_port.py:36 先持 M07，經 decision/synthetic.py:76 → member_portfolio/service.py:178 讀 store.py:288。另含 M06 與 M05，詳見 decision-decline-contract.md。未觀察到實際死鎖。query.patch 只改 lookup，未解前面的取鎖路徑，需復原模組協調。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 兩項待驗。未修改 API、事件或 migration。未驗 PG 或真實提供者，正式簽署及覆核政策待核定。仍需 research.tsx 單寫移交、recovery/sources.py 擴權、分支整合回歸、同版快檢與獨審、完整 CI、合併及 hosted 1440×900 繁中營運驗收。 |

### #681 續查 S07.1、S07.2 批次收據與更新（UC-07-B/D）

共同基底 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a`，查核時 origin/dev `52625bea487c6f1760f3245864fd912f9da55f18`。A `42d29a0970a302d9a5eba4a4c5261a5ad0d1883b` 快檢 52675185814 成功。B `a530a9bc265104b85aa727c08227ca97c484b549`。承接 Codex 對 f2f0e3ba 的第 5 項，追加檢查瀏覽器如何處理後端原收據。測試於 tests/modules/report_signature/ux5-signing-outcome.test.mjs 掛載 SignScreen，使用 jsdom、合成身分和 HTTP 替身。

| 觸發與正式路徑 | A 加 B 的測試 | B 修改 apps/admin/src/features/report_signature/SignWorkspace.tsx |
| --- | --- | --- |
| apps/api/src/modules/report_signature/signing.py 的 SigningDesk.request_batch.lookup 有預約或舊收據缺狀態時回 409 signing_batch_pending 或 signing_batch_receipt_unavailable | 兩例皆丟失原鍵 | signBatch 留鍵待查，保留既有 signing_batch_changed 可重選流程。 |
| POST 202 缺少勾選的第二件，或 signer_id 不符 | 兩例皆丟失原鍵 | scopeOf 記錄有序版本 ID、排除項及原因，不存憑證與本文。matchesBatch 核對本人、主件、狀態與清單。四例重開後 findBatch 查到別件仍保留原鍵，查到正確清單才移除，各僅一次 POST。舊分頁無清單紀錄時無法比對完整清單。 |
| GET 更新收到別批 ID 或清單被替換 | 首次錯批即未顯示更新失敗 | refreshBatch 比對已開啟批次，兩次錯配保留先前結果並提示更新失敗，正確回覆才更新。 |

A 由 git archive 取 apps/admin、tests/modules/report_signature，連結相同 node_modules，僅換 B 測試。首行 A 退出 1，五敗。B 分支執行第二、三行。隔離副本從 B 取 apps/admin、tests/modules/research、tests/modules/report_signature，連結相同 node_modules，執行最後三行。

```bash
node --test --test-name-pattern='preserves the original batch key|refresh must match' tests/modules/report_signature/ux5-signing-outcome.test.mjs
(cd apps/admin && node_modules/.bin/tsc -b)
node --experimental-strip-types --test --test-concurrency=1 tests/modules/report_signature/*.mjs tests/modules/research/*.test.mjs apps/admin/tests/research-{prepare-freeze,revision-validation,uc06}.mjs
# 僅隔離副本
git apply tests/modules/research/uc06-freeze.patch
(cd apps/admin && node_modules/.bin/tsc -b)
node --experimental-strip-types --test --test-concurrency=1 apps/admin/tests/research-{prepare-freeze,revision-validation,uc06}.mjs tests/modules/research/ux5-{research-page,research-screens,upload-recovery}.test.mjs tests/modules/report_signature/ux5-signing-outcome.test.mjs
```

B 分支 359 過，隔離畫面 156 過，皆 0 敗、0 略過，兩次 Node 與兩次 tsc 退出 0。兩份待移交補丁同前節，B 上合併 git apply --check 退出 0。未改 API、事件、migration。正式畫面待單寫交接，退修 3 仍待 recovery/sources.py 加入 write_scopes，前節分支 9 敗及鎖序風險保留。退修 1、2、4、5 仍需接回後整合回歸。未驗正式提供者、PG 或正式簽署政策。operational_acceptance_sha、ux_v5_acceptance_report 待同版快檢、獨審、完整 CI、合併與 hosted 1440×900 繁中營運驗收。

### #681 UC-07-B/D 同一版本 ID 的簽署包核對（S07.1、S07.2）

延續 Codex 對 f2f0e3ba 退修 5 的批次收據。共同基底 `eae02b94f4511613b7f58ab04f462a0bb86a3b3a`，origin/dev `52625bea487c6f1760f3245864fd912f9da55f18`。A `ca03bbb9b71167aeb0ed919164ad533611effe6f` 加測試為 `122bee8f0b5df75000df17aed3ddbc7403db13f2`。B `e2090e878b10eb1f2aae51c25ab9e505001e3250`，另補相容案例 C `2fbe168da8dc439cded802534c3bdefb69699d3f`。

api/build_contracts.py 的 SigningBatchCreate 和 SigningBatch 共用 SIGNING_ITEM。apps/api/src/modules/report_signature/signing.py 的 SigningDesk._items 排序必要覆核 ID，batch 讀回凍結項目與目前狀態。FetchM07Api.requestSigningBatch、findSigningBatch、getSigningBatch 均讀取此契約。apps/admin/src/features/report_signature/types.ts 補齊 SigningItem，SignWorkspace.tsx 的 scopeOf 和 matchesBatch 在原有本人、順序、排除理由核對外保存並比較版本、兩項摘要和排序後覆核 ID。舊紀錄僅能核對原先保存的欄位。未保存憑證或本文。

| 情境 | A 加測試 → B | 驗證 |
| --- | --- | --- |
| 相同 ID 換版、換本文摘要、換整包摘要、換覆核 ID，或查回另一版本 | 原先清除原鍵 → 保留原鍵，正確回覆才解除，只有一次 POST | 第一行 8 敗 → 8 過 |
| 更新時同一批次少覆核 | 原先覆蓋前次結果 → 顯示更新失敗且可重查 | 第一行另 1 敗 → 1 過。合計退出 1 → 0 |
| 既有分頁只存清單 ID，或後端排序相同覆核 ID | C 另補 2 例皆過，舊清單錯件不清鍵，相同清單能恢復，排序不改送件 | jsdom 掛載 SignScreen，合成身分及模擬 HTTP |

```bash
node --test --test-name-pattern='preserves the original batch key|refresh must match' tests/modules/report_signature/ux5-signing-outcome.test.mjs
(cd apps/admin && node_modules/.bin/tsc -b)
node --experimental-strip-types --test --test-concurrency=1 tests/modules/report_signature/*.mjs tests/modules/research/*.test.mjs apps/admin/tests/research-{prepare-freeze,revision-validation,uc06}.mjs
node --test tests/modules/report_signature/ux5-signing-outcome.test.mjs
```

B 第二、三行退出 0，tsc 通過，Node 363 過、0 敗、0 略過。C 第四行退出 0，89 過、0 敗、0 略過，與第三行重疊。未變動 API、事件或 migration。前節兩補丁 SHA256 不變，C 合併 git apply --check 退出 0，未套入。仍待 Supervisor 協調 research.tsx 單寫與 recovery/sources.py 擴權。退修 3 分支原 9 敗、鎖序 9 組成環及退修 1/2/4/5 整合回歸保留。operational_acceptance_sha、ux_v5_acceptance_report 待驗，尚需同版快檢、獨審、完整 CI、合併及 hosted 1440×900 繁中驗收。本輪未驗 PG、外部供應商或正式簽署政策。

### #681 UC-07-D 步驟 4，S07.2 排除項目回 UC-06

承接 Codex 對 f2f0e3ba 退修 5 的批次回讀。共同基底 eae02b94f4511613b7f58ab04f462a0bb86a3b3a，origin/dev ac3c20d09a1f813f62514fef631be71fffba56de。起點 0f0e57c9426d9e0ed3b0bde512ed0023662cc7e7 的快檢成功，以下為續修檢查點。

api/build_contracts.py 的 SigningBatch.exclusions 只含報告版本 ID 和理由。apps/admin/src/features/report_signature/SignWorkspace.tsx 的 BatchResult 原先只列原因。ExcludedResearch 逐件列出版本與理由，按需經 FetchM07Api.getSigningOutcome 讀取原案。apps/api/src/modules/research/signing.py 的 outcome、_load 由 M07 SigningDesk.signature_status 核對存取權，按租戶與版本取得報告的 review_case_id。核對回傳版本與案號格式後，才提供 registry.json UI-14 的 /reviews/:id 連結。未增加 API、事件、資料欄位或 migration。

| 觸發與版本 | 驗證與結果 |
| --- | --- |
| A 5aecc0519919a4b15a635fdbce7f9d80485fd8f3 僅加重現，B 9f4d4e2033373950d6b65aea84ac5b4025dea120 修正 | 第一行 A 退出 1，兩件排除卻找不到入口。B 退出 0，1 過。403 或其他版本無連結，可重查，正確版本才顯示該案。僅一筆批次 POST。第二行 B 退出 0。 |
| C efaa616110d8c6a3b594b0a71b1f4711222fe3fb 加重開分頁查原批次，沒有候選預覽 | 第三行退出 0，366 過、0 敗、0 略過，含前例。tests/modules/report_signature/ux5-signing-outcome.test.mjs 掛載 SignScreen，jsdom、合成身分與 HTTP 替身。 |
| D 6d48714cee8b616bdfc7a139d266b4ad9d9ddd30 加正式查詢核對 | 第四行退出 0，1 過、215 未選、2 棄用警告。TestClient、合成供應商。覆核未完成與內容改變各回正確案號，均 not_requested，查後請求、簽章、發布維持 2/1/1。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 兩項待驗。未驗 PG、外部供應商或正式簽署政策。需同版快檢、獨審、完整 CI、合併與 hosted 1440×900 繁中營運驗收。 |

```bash
node --test --test-name-pattern='sends exactly the chosen list' tests/modules/report_signature/ux5-signing-outcome.test.mjs
(cd apps/admin && node_modules/.bin/tsc -b)
node --experimental-strip-types --test --test-concurrency=1 tests/modules/report_signature/*.mjs tests/modules/research/*.test.mjs apps/admin/tests/research-{prepare-freeze,revision-validation,uc06}.mjs
PYTHONPATH=.:apps/api/src LONGHAO_ENV=test LONGHAO_SYNTHETIC_PROVIDERS=true LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ../../../../.venv/bin/python -B -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider -q --tb=short qa/test_ux_v5_research.py -k test_uc07_d_n01
```

B 核對兩補丁摘要同前，合併 git apply --check 退出 0。未套用。仍待 Supervisor 移交 research.tsx 單寫、將 recovery/sources.py 加入 write_scopes，並協調平台與 M07 鎖序。保留退修 3 分支原 9 敗、鎖序 133 組中 9 組成環及退修 1、2、4、5 接回後整合回歸。

### #681 退修 3，UC-07-B 同一會員在研究與復原命令的鎖序

Codex 審查 f2f0e3ba06e10a66000db7e766b2945e27d2a5f0。共同基底 eae02b94f4511613b7f58ab04f462a0bb86a3b3a，分支起點 c8adaccd1b90e6b8d415566fbae2165942bb620b。另以 dev b1e6421068af246b2de7612087bde2d06b467571 和該起點做 git merge-tree，無衝突，樹 caea9ce99c82b2e9adbab594f6981a30bb9f7904。dev 的 RecoverySources._publication_lookup 已有異動，保留其版本。以下套件都只套在獨立副本，正式分支僅加入 probe、提案和本節。

| 情境與依據 | 命令結果 |
| --- | --- |
| 原 QA 的 test_member_signature_query_handoff_and_callback 搭配 test_member_research_is_private_from_download_to_signature，合成靜態投組在 decision/synthetic.py 的 SyntheticMemberPortfolioLookup.lookup 先回傳 | 起點加 lock_trace，2 過，102 組、0 成環，退出 0。沒有走到 M02.lookup_binding 的讀鎖。 |
| tests/modules/research/signature_recovery_lock_probe.py 使用 bound_event 建立 M02 綁定，同一 TestClient、同一組實體鎖，經 handed_off、Desk.ready、sign、復原查原筆。ObservedLock 委派原 RLock，依執行緒排除重入 | 95c19ba42f423ae8bd4908417f3b7048ad7563fa 的 probe 在分支產品碼與下列 A 各 1 敗，120 組、9 成環，退出 1。B 1 過，117 組、0 成環，退出 0。觀察到相反取鎖順序，未製造死鎖。 |
| 60a358a3404b394338ff3efab4bbb27127881fea 加入同鍵重播、交接、時間線及 M06 和決策鎖 | A 退出 1，1 敗。平台鎖內再取 M07、M06、inbox，120 組、9 成環。B 退出 0，1 過，117 組、0 成環。重播原收據，時間線只有查詢和交接，請求／簽章／發布 1/0/0。 |
| f905c98e4d1fb7d6959205ad53da58397113513e 的 signature-recovery-order.patch，SHA256 dbfaa996a266e891cc9e952c5099c3bc869199c20c8ef1b3c2a4264f007ef9b4 | B 選測含撤權、調職、矛盾結果、供應商不符及原件重查，23 過、214 未選，105 組、0 成環，退出 0。各次 Python 皆 2 棄用警告。A 的 tsc 和 Node 皆退出 0，390 過、0 敗、0 略過。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 仍待正式接回、整體回歸、同版快檢、獨審、完整 CI、合併及 hosted 1440×900 繁中驗收。未驗 PG、真實供應商及正式簽署政策。無 API、事件、migration 異動。 |

提案僅處理合成環境。longhao_platform/http.py 裝配 WorldResearchState。recovery/service.py 的 RecoveryWorkbench.act 只在簽署命令且已裝配收件匣時，先經 research_state.hold、決策 repository.read，再進 commands.execute。保留命令內授權、版本、稽核、outbox、查後複核與重播複核。SQLiteDecisionRepository.read 內層沿用外層快照。代價是同步合成查詢期間持有上游鎖，可能延後其他命令。RecoverySources._require_synthetic 僅容許假供應商，不能將此做法延伸到外部網路 I/O 或視為 PG 鎖序驗收。未涵蓋繞過 act 的直接命令呼叫。

重跑時在本分支 60a358a3 或其後執行，root 為主庫。A 為整合樹加前述兩個補丁，B 再加鎖序提案。兩版 probe 均明確指定檔案，不在一般 pytest 自動收集內。

```bash
root=$(dirname "$(realpath "$(git rev-parse --git-common-dir)")")
src=$PWD
d=$(mktemp -d)
git archive $(git merge-tree --write-tree b1e6421068af246b2de7612087bde2d06b467571 c8adaccd1b90e6b8d415566fbae2165942bb620b) | tar -x -C "$d"
cp tests/modules/research/signature_recovery_lock_probe.py "$d/tests/modules/research/"
cd "$d"
git init -q
git apply tests/modules/research/uc06-freeze.patch "$root/../longhao-follow-1230-32/packet/research/query.patch"
ln -s "$root/apps/admin/node_modules" apps/admin/node_modules
(cd apps/admin && node_modules/.bin/tsc -b)
node --experimental-strip-types --test --test-concurrency=1 tests/modules/report_signature/*.mjs tests/modules/research/*.test.mjs apps/admin/tests/research-{prepare-freeze,revision-validation,uc06}.mjs
check_recovery_order() {
  PYTHONPATH=.:apps/api/src LONGHAO_ENV=test LONGHAO_SYNTHETIC_PROVIDERS=true LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$root/.venv/bin/python" -B -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider -q --tb=short --disable-warnings -p tests.modules.research.lock_trace "$@"
}
check_recovery_order tests/modules/research/signature_recovery_lock_probe.py  # A 退出 1
git apply "$src/tests/modules/research/signature-recovery-order.patch"
check_recovery_order tests/modules/research/signature_recovery_lock_probe.py  # B
check_recovery_order qa/test_ux_v4_recovery.py qa/test_ux_v5_research.py -k 'signature_recovery or review_recovery or signature_transfer or member_research_grant or member_signature or unknown_signature or signature_receipt or recovery_rechecks_original'
```

請 Supervisor 協調 research.tsx 單寫與 recovery/sources.py、recovery/service.py 兩檔範圍。三補丁在分支合併 git apply --check 退出 0。分支退修 3 原 9 敗仍未消除。退修 1、2、4、5 保留整合回歸，不重套 02、04、05 或 cases.patch。

### #681 退修 3，縮小合成簽署查原筆的持鎖範圍

沿用 Codex 對 f2f0e3ba06e10a66000db7e766b2945e27d2a5f0 的退修，基底 eae02b94f4511613b7f58ab04f462a0bb86a3b3a。A 是 f35048d5f363e1860916c49c5e6cdd5129ed4024，B 是 a67f87bf52c3e7e996f6dcba5b43ce1a7774410a，分別與 dev 8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32 做 merge-tree。以下只在獨立副本套用。B 套後樹 0d502940df49f294cb4722b59ed039bbe6f7590b，已用 cmp 核對兩個產品後端檔、畫面與兩個測試檔和實跑副本逐位元相同。

| 情境 | 實測結果 |
| --- | --- |
| A 用前節三補丁、原 probe 加 qa/test_ux_v4_recovery.py | 22 過，129 組、0 成環，退出 0。原 probe 未記錄查詢當下持鎖。 |
| A 改用 B 的 signature_recovery_lock_probe.py，委派原假供應商 lookup | 1 敗，退出 1，117 組、0 成環。RecoveryWorkbench.act 經 WorldResearchState.hold → hold_research，在查詢當下持 relay、M13、M08、M07、M06、inbox、store。這證實持鎖範圍，未量測其他請求延遲。 |
| B 的 signature-recovery-order.patch 改由 RecoverySources.hold_signature 取 M07 與已裝配的 M06，再由 act 取 inbox、store，未動其他命令 | 同一 probe 1 過，退出 0，117 組、0 成環。原筆查詢只見後四把鎖，重播與交接沒有再查供應商，請求／簽章／發布 1/0/0。仍持鎖呼叫同步假供應商，限 RecoverySources 合成環境，未驗網路 I/O、PG 或繞過 act 的入口。 |
| B 查原、重播、調職撤權、矛盾回覆、供應商不符 | 23 過，214 未選，102 組、0 成環，退出 0。以上四次各 2 警告。僅涵蓋執行到的路徑。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 仍待兩檔擴權與畫面單寫移交、退修 1–5 分支整合回歸、同版快檢、獨審、完整 CI、合併與 hosted 1440×900 繁中驗收。退修 3 分支原 9 敗保留。未改產品、API、事件、migration，未驗正式服務與法遵設定。 |

B 的 tests/modules/research/signature-original-query.patch 取代主庫外 query.patch，只移除補丁空白上下文行的尾空格。兩者套用結果相同。接回只用下列三檔。重現時在 B 用前節的 check_recovery_order 函式與 root 變數，分別在乾淨副本執行。重現 A 時將第一行的 B 換為 A，改用 A 的鎖序提案，查原補丁可沿用 B；先跑原 probe 加 qa/test_ux_v4_recovery.py，再只換入 B 的 probe 單跑。

```bash
B=a67f87bf52c3e7e996f6dcba5b43ce1a7774410a
d=$(mktemp -d)
git archive "$(git merge-tree --write-tree 8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32 "$B")" | tar -x -C "$d"
cd "$d"
git init -q
git apply tests/modules/research/{uc06-freeze,signature-original-query,signature-recovery-order}.patch
check_recovery_order tests/modules/research/signature_recovery_lock_probe.py
check_recovery_order qa/test_ux_v4_recovery.py qa/test_ux_v5_research.py -k 'signature_recovery or review_recovery or signature_transfer or member_research_grant or member_signature or unknown_signature or signature_receipt or recovery_rechecks_original'
```

### #681 退修 3，三補丁合併後整組鎖序回歸（隔離副本）

沿用 Codex 對 f2f0e3ba06e10a66000db7e766b2945e27d2a5f0 的五項退修，merge base 為 eae02b94f4511613b7f58ab04f462a0bb86a3b3a。下列 A 為本機、遠端與 PR 同版，快檢成功、四項完整檢查跳過。與 dev 合成的套用前樹為 434ede2d100b1f345ea80045bc4c395f7a92bfd6。分支只執行 git apply --check，退出 0。

| 觸發 | 原證據與本次結果 |
| --- | --- |
| 3 恢復工作台與 S07.2 交錯、查原與重播 | 分支原 9 敗。先前僅接查原的隔離整組 133 組鎖序中 9 組成環。本次 RecoveryWorkbench.act 經 RecoverySources.hold_signature、lookup 與 SigningDesk.query_original，連同 1、2、4、5 原回歸及新增持鎖 probe，兩份 QA 全檔加 probe 共 238 過、0 敗、0 跳過、2 警告，1103.24 秒，退出 0。130 組中 0 組成環。只涵蓋本次執行路徑，未證明所有併發情境。 |
| UC-06.entry、recovered 及簽署畫面 | ReviewQueueScreen 與 ReportVersionsScreen 接 prepareFreeze 後，tsc -b 及 Node 各退出 0，390 過、0 敗、0 跳過。沿用前節角色、版本改變與缺件重現。jsdom 和模擬 HTTP。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 兩項待驗。Supervisor 2026-12-29T21:44:16Z 原卡指定共用畫面待交接，recovery 兩檔仍缺寫入範圍。正式分支未套用，退修 3 未結案。移交後依下列順序接回，重跑正式分支、同版快檢及獨審，另待完整 CI、合併與 hosted 1440×900 繁中驗收。無 API、事件或 migration 變更。合成 TestClient，未驗 PG、外部供應商或正式簽署政策。 |

從工作樹根目錄使用前節 check_recovery_order 函式，Node v22.23.5。

```bash
root=$(realpath "$(git rev-parse --git-common-dir)/..")
A=24b3dc9aea983f859cab6479ef2f188788992e53
d=$(mktemp -d)
git archive "$(git merge-tree --write-tree 8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32 "$A")" | tar -x -C "$d"
ln -s "$(realpath apps/admin/node_modules)" "$d/apps/admin/node_modules"
cd "$d"
git init -q
git apply tests/modules/research/{uc06-freeze,signature-original-query,signature-recovery-order}.patch
(cd apps/admin && node_modules/.bin/tsc -b)
node --experimental-strip-types --test --test-concurrency=1 tests/modules/report_signature/*.mjs tests/modules/research/*.test.mjs apps/admin/tests/research-{prepare-freeze,revision-validation,uc06}.mjs
check_recovery_order tests/modules/research/signature_recovery_lock_probe.py qa/test_ux_v4_recovery.py qa/test_ux_v5_research.py
```

### #681 同步 dev 後重驗退修 3

PR 原 head 8cac775439c4737da0bb679825c71b233589e0b5 與 dev 5a0b7bcb048a9f1f015ceb3748c8b2c59d013e5e 衝突。合併版 eca0347d2ab68202352c5817427235387ba5d70d 保留雙方 schema 名稱及 UAT ID 聯集，api/schema-index.json 724 個 schema，qa/test-catalog.json 250 個模組案例與 14 個端到端案例。未另改契約或 migration。下列均針對此合併版，使用主庫 .venv。

| 檢查 | 結果 |
| --- | --- |
| python scripts/check_contract_generator_parity.py、python scripts/validate_docs.py、python scripts/validate_contracts.py | 通過，373 個操作、83 個事件契約，正向 679、負向 686。 |
| 正式分支沿用前述 check_recovery_order tests/modules/research/signature_recovery_lock_probe.py | 退出 1，1 敗、2 警告。行 79 的原筆查詢僅持 store，121 組鎖序有 9 組成環，未觀察實際死鎖。原 9 敗仍列未解，本次未跑整組。 |
| 同版 git archive 乾淨副本，沿用前節 git init 及三補丁 git apply，再跑同一 probe | 退出 0，1 過、2 警告，118 組鎖序無環。只驗證合成提供者與執行路徑。 |
| operational_acceptance_sha、ux_v5_acceptance_report | 均待驗。仍待 Supervisor 確認 research.tsx 單寫移交與 recovery/sources.py、service.py 範圍。補丁未接入分支。退修 1–5 整組、獨審、完整 CI、合併與 hosted 1440×900 繁中驗收待辦。 |

### #681 退修 3 接入正式分支，並修正整合後的兩項問題

由 Claude 接續 codex2/ux5-research 的 `778f71d5`。merge `f364ac88` 同步 origin/dev `b2751ba9`，沒有衝突。`e13be10d` 接入三補丁，`8aaada96` 移除補丁檔並把鎖序探針改為正式案例 `test_ux5_signature_recovery_lock.py`，`37090883` 修正整合後發現的問題。沒有改 API、事件、schema 或 migration。

| 觸發 | 修改位置 | 修前 → 修後 |
| --- | --- | --- |
| 退修 3，恢復工作台與 S07.2 查原結果矛盾，含鎖序 | `recovery/sources.py` `lookup` 改走 `SigningDesk.query_original`；`recovery/service.py` `act` 先取 M07、M06、收件匣，再進平台儲存 | `f364ac88`：10 敗 14 過（原 9 敗加鎖序案例），120 組鎖序有 9 組成環。`e13be10d`：同一組 24 過，0 成環 |
| UC-06.recovered 凍結與 UC-06.entry 清單 | `screens/research.tsx` 凍結前以 `prepareFreeze` 核對已檢視的版本與覆核；清單可翻頁，換人即重置 | `research-uc06.mjs` 新案例在舊畫面 24 敗（含父測試）→ 全過 |
| 查詢途中失去職務，M07 仍寫入結果；供應商回覆失敗時還會重新開放簽署 | `signing.py` `query_original` 新增 `recheck`，供應商回覆後、寫入前由恢復工作台重核職務 | `8aaada96` 產品碼：`test_signature_transfer_takes_effect_during_lookup` 6 敗 → 6 過；`test_ux5_effective_authority.py` 的 4 例 → 過 |
| 已失敗的原筆，工作台提供查原，M07 卻回 409 | 同上。恢復工作台可再查失敗原筆：相同失敗不改版本，回覆成功則標記矛盾、待人工核對 | `test_a_failed_signature_can_be_traced_again` 3 敗 → 3 過；`test_ux5_remaining_gap_fix.py` 2 敗 → 過 |
| 查得仍在等待，M07 也留下查詢回執 | 同上。沒有新事實時只留稽核，歷程由恢復工作台保存 | `test_ux5_effective_authority.py` 另外 2 例 → 過 |

後三項由三補丁帶入。先前的隔離驗證沒有跑 `tests/modules/people` 與 `tests/modules/recovery`，所以沒有發現。

pytest 使用主庫 `.venv`、前述 `check_recovery_order` 的參數，環境為合成供應商與記憶體庫：

| 版本 | 範圍 | 通過 / 失敗 / 略過 | 鎖序成環 |
| --- | --- | --- | --- |
| `37090883` | `qa/test_ux_v4_recovery.py qa/test_ux_v5_research.py` | 244 / 0 / 0 | 0 |
| `37090883` | `tests/modules/research` | 74 / 0 / 0 | 0 |
| `37090883` | `tests/modules/report_signature` | 142 / 0 / 0 | 0 |
| `37090883` | `tests/modules/people` | 170 / 0 / 0 | 0 |
| `37090883` | `tests/modules/recovery` | 908 / 0 / 19，另 1 xfail | 76 組中 19 組，見限制 |
| `37090883` | `qa/test_ux_v4_people.py qa/test_ux_v5_foundation.py` | 41 / 0 / 0 | 0 |
| `e13be10d` | `tests/modules/agora_review`、`publication`、`decision`、`legendflow_delivery` | 160、240、169、419，均 0 失敗 0 略過 | 0 |
| `e13be10d` | `qa` 的 decision、workbench_assignment、v4_research、v4_member_research、foundation、v4_people、catalog_counts、synthetic_identities | 153 / 0 / 0 | 0 |
| `e13be10d` | `tests/e2e/ux4_uat` | 42 / 0 / 0，另 77 subtests | 0 |
| `e13be10d` | Node 簽署與研究全組、`tsc -b`；契約產生器比對、`validate_docs`、`validate_contracts`、`validate_sql` | Node 390 / 0 / 0，其餘 exit 0 | |

其餘 25 個模組在 `e13be10d` 的隔離副本執行，副本已換上下節更新後的服務轉介補丁：5137 過、0 失敗、161 略過、39 xfail。略過的案例未計為通過。`tests/modules/refund` 需要完整 Git 歷史，在該副本無法簽出舊提交而失敗 1 例；改在 `50b79ca3` 的正式工作樹執行，21 過、0 失敗、20 xfail。

限制：

- 恢復模組殘留的 19 組成環，起點是恢復演練，以及發布、退款類查原。這些路徑本卡沒有修改，也沒有觀察到實際死鎖。簽署類查原已不在其中。
- S07.2 自己的查原在請求開始時核對職務，查詢途中調職不會重核；上述重核只在恢復工作台。
- 未驗：PostgreSQL、正式供應商、瀏覽器、hosted CI，以及 `operational_acceptance_sha`、`ux_v5_acceptance_report`。

#### 快檢首敗 `test_isolated_host`（未解，需要範圍）

`778f71d5` 與同步後的 `f364ac88` 都失敗，純 origin/dev `b2751ba9` 的 `git apply --check` 通過。`project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch` 以 dev 的產生檔為基準，本分支新增 schema 後就對不上：

| 檔案 | 補丁基準 | 本分支 |
| --- | --- | --- |
| `api/schema-index.json` `schema_count` | 703 → 716 | 724 → 737 |
| `qa/test-catalog.json` `module_case_count` | 246 → 247 | 250 → 251 |
| `api/openapi.yaml` | 帶入錨點 `&id329` | 與本分支的錨點重複，YAML 無法載入 |

只改兩個計數時，補丁可以套用，但內層 39 敗，都是錨點重複。以 `api/build_contracts.py` 重建產生檔後再產生補丁，`test_isolated_host` 在隔離副本 1 過、exit 0。補丁的檔案清單不變，原始碼內容也不變。此檔不在本卡 `write_scopes`，所以分支沒有修改。取得範圍後在乾淨副本執行：

```bash
P=project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch
d=$(mktemp -d); git archive HEAD | tar -x -C "$d"; root=$PWD; cd "$d"
git init -q; git add -A; git -c user.name=x -c user.email=x@invalid commit -qm base
sed -e 's/^-  "schema_count": 703,/-  "schema_count": 724,/' -e 's/^+  "schema_count": 716,/+  "schema_count": 737,/' \
    -e 's/^-  "module_case_count": 246,/-  "module_case_count": 250,/' -e 's/^+  "module_case_count": 247,/+  "module_case_count": 251,/' "$P" > "$d.patch"
git apply "$d.patch"
PYTHONPATH=.:apps/api/src python3 api/build_contracts.py
git add -A; git diff --cached --full-index | sed 's/^ $//' > "$root/$P"
```

其他分支只要新增 schema，也會遇到同樣的失敗。

#### `test_isolated_host` 的建議修法：只改測試檔，不需移交補丁檔

上節要求移交補丁檔。以現行排程器 release `dd00bfc3`（#764）的檢查函式唯讀預檢，移交本卡仍會被拒，原因不只一項：

| 條件 | 目前情形 |
| --- | --- |
| 本卡只能有一條未合併的本地分支 | `claude/ux5-research` 48 筆、`codex2/ux5-research` 250 筆、`antigravity/ux5-research` 35 筆。前後兩條都是 `codex2/ux5-research` 的祖先 |
| 提交者須是現任或 `previous_owners` 內的承辦人 | 看板沒有 `previous_owners`，只承認 Claude。分支上另有 Codex2、Antigravity 的提交 |
| 工作樹須在原分支 | 看板沒有 `execution_branch`，預期為 `claude/ux5-research`，該分支是舊稿 |

改測試檔即可避開。契約、事件與 fixture 不從補丁套用，改在隔離副本執行 `api/build_contracts.py` 重建；`qa/test-catalog.json` 不是產生檔，計數以當時的值加一。補丁檔不變。測試檔 `tests/modules/audit/test_ux5_service_referral_integration.py` 不在本卡 `write_scopes`，查看板時沒有未結卡宣告它，可另開修正卡直接合入 dev。本分支沒有套用下列修改：

```diff
diff --git a/tests/modules/audit/test_ux5_service_referral_integration.py b/tests/modules/audit/test_ux5_service_referral_integration.py
index 6810e43..e125d76 100644
--- a/tests/modules/audit/test_ux5_service_referral_integration.py
+++ b/tests/modules/audit/test_ux5_service_referral_integration.py
@@ -1,6 +1,7 @@
 """Run the shared patch in a disposable copy. All HTTP uses the mounted ASGI app, no listeners."""
 import json
 import os
+import re
 from dataclasses import replace
 from pathlib import Path
 import subprocess
@@ -19,6 +20,9 @@ from qa.test_ux_v4_audit import (
 from tests.modules.audit.test_ux5_population_lock import synthetic_control_population

 PATCH = ROOT / "project/ux-v5-evidence/UX5-SERVICE/audit-referral-integration.patch"
+# api/build_contracts.py rebuilds these, so their diff context must not pin one branch's schemas.
+GENERATED = ("api/openapi.yaml", "api/operation-catalog.json", "api/schema-index.json",
+             "events/registry.json", "events/schemas/*", "events/examples/*", "mocks/fixtures.json")
 PATCHED = hasattr(ServiceCaseService, "get_audit_referral_events")
 REF = "/service-referrals"
 SERVICE = "/api/v1/service-cases"
@@ -34,8 +38,19 @@ if not PATCHED:
         subprocess.run(["git", "archive", "--format=tar", "-o", str(tmp_path / "host.tar"), "HEAD"],
                        check=True, cwd=ROOT)
         subprocess.run(["tar", "-xf", str(tmp_path / "host.tar"), "-C", checkout], check=True)
-        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=checkout, check=True)
-        subprocess.run(["git", "apply", str(PATCH)], cwd=checkout, check=True)
+        # The catalog is not generated: carry the patch's one added module case onto the current count.
+        count = json.loads((checkout / "qa/test-catalog.json").read_text())["module_case_count"]
+        text = PATCH.read_text()
+        for sign, value in (("-", count), ("+", count + 1)):
+            text, found = re.subn(rf'(?m)^\{sign}  "module_case_count": \d+,$', f'{sign}  "module_case_count": {value},', text)
+            assert found == 1
+        portable = tmp_path / "referral.patch"
+        portable.write_text(text)
+        apply = ["git", "apply", *(f"--exclude={name}" for name in GENERATED)]
+        subprocess.run([*apply, "--check", str(portable)], cwd=checkout, check=True)
+        subprocess.run([*apply, str(portable)], cwd=checkout, check=True)
+        subprocess.run([sys.executable, "api/build_contracts.py"], cwd=checkout, check=True,
+                       env=dict(os.environ, PYTHONPATH=os.pathsep.join([str(checkout), str(checkout / "apps/api/src")])))
         assert (checkout / "database/migrations/0011_audit_service_referral.sql").read_bytes() == (
             ROOT / "database/proposals/ux-v5/audit/service-referral-integration.sql").read_bytes()
         dependencies = ROOT / "apps/admin/node_modules"
```

pytest 使用主庫 `.venv`，在 `git archive` 隔離副本執行 `tests/modules/audit/test_ux5_service_referral_integration.py::test_isolated_host`：

| 版本 | 測試檔 | 結果 |
| --- | --- | --- |
| `de08d2a2` | 原檔 | 1 敗，exit 1 |
| `de08d2a2` | 套用修改 | 1 過，exit 0；內層 45 過、1 略過 |
| dev `dd00bfc3` | 套用修改 | 1 過，exit 0；內層 45 過、1 略過 |

略過的是需要授權 hosted runner 的 PostgreSQL 案例，未計為通過。內層包含 `test_mounted_dom`。

在 dev `dd00bfc3` 比較直接套用原補丁與上述做法，產品與契約檔只差 `api/operation-catalog.json`：原補丁因行號漂移，把 `support.case_escalated` 掛到 `assign_service_case`，`scripts/check_contract_generator_parity.py` 失敗；重建後掛在 `escalate_service_case`，檢查通過。原測試沒有檢出這個錯位。

修正合入 dev 後，本分支同步 dev、重跑此案例，快檢通過即可交審。

## #681 第十四輪，同步 dev 後重驗三輪退修

由 Claude 接續 codex2/ux5-research 的 `d130bcf3`。相依的 UX5-KPI-DEV-30 與 DEV-FIX-FE44BBFD88B7AB49 已在 dev。產品修改在 `7c492999`，其後只有同步 dev 的 `a910e9c1` 與本節文件。沒有改 API、事件、schema 或 migration。

### 三輪退修反例

在同步點 `5d7c1a4b` 重跑 `qa/test_ux_v5_research.py` 與 `qa/test_ux_v4_recovery.py` 的下列案例，45 過、0 敗，123 組鎖序 0 成環。`a910e9c1` 整檔重跑時再次全過。

| 退修 | 反例 | 案例數 |
| --- | --- | --- |
| `6507a54c` 五項 | `test_repair_original_callback`、`test_direct_review_authority`、`test_candidate_replacement_at_publication`、`test_query_during_creation`、`test_research_rejection_does_not_stop_or_recall_publication` | 4、8、3、3、2 |
| `514104e3` 1，回呼途中本人新衝突 | `test_late_signer_conflict` | 3 |
| `514104e3` 2，跨報告重用鍵 | `test_signature_key_reservation` | 3 |
| `f2f0e3ba` 1，建立途中收到成功回呼 | `test_review_early_success` | 6 |
| `f2f0e3ba` 2，簽章檔暫時讀不到 | `test_review_evidence_outage` | 2 |
| `f2f0e3ba` 3，兩個查詢入口 | `test_review_recovery_lookup`、`..._after_s07_success`、`..._confirmed_failure_allows_retry`、`test_bound_member_signature_recovery_lock_order` | 3、1、2、1 |
| `f2f0e3ba` 4，供應商逾時 | `test_review_transport_timeout` | 2，`7c492999` 起為 4 |
| `f2f0e3ba` 5，批次收據 | `test_review_batch_receipt` | 2 |

### 同類缺口，`f2f0e3ba` 4 只涵蓋 TimeoutError

舊版為 `a910e9c1` 的隔離副本，把 `report_signature/service.py` 與 `workers/tasks/report_signature/tasks.py` 換回 `5d7c1a4b`。

| 觸發 | 修改位置 | 修前 → 修後 |
| --- | --- | --- |
| 供應商建立時連線中斷 | `service.py` 建立簽署的例外轉換 | `test_review_transport_timeout[*-ConnectionResetError]` 2 敗（500）→ 2 過 |
| 資格服務連線中斷，批次其餘項目不送 | `service.py` `_verify_qualification` 的例外轉換 | `test_review_qualification_disconnect` 2 敗（500）→ 2 過 |
| 到期 worker 查原筆時連線中斷，整輪中止 | `tasks.py` `SignatureExpiryReconciler` | `skips_requests_when...[dropped]` 1 敗 → 1 過 |

### `a910e9c1` 的回歸

pytest 使用主庫 `.venv`，`PYTHONPATH=.:apps/api/src`，合成供應商與記憶體庫。Node 22.23.5。

| 範圍 | 結果 |
| --- | --- |
| `-p tests.modules.research.lock_trace qa/test_ux_v5_research.py qa/test_ux_v4_recovery.py tests/modules/audit/test_ux5_service_referral_integration.py` | 252 過、0 敗、0 略過，131 組鎖序 0 成環，exit 0 |
| `tests/modules/report_signature/test_m07_contract_worker_http.py` | 20 過，exit 0 |
| ci.yml 的整套 Node 與 DOM，`--max-old-space-size=4096` | 4110 例：4094 過、14 略過、1 敗、1 逾時取消，exit 1 |
| 上列未過的兩個檔案原樣單獨重跑 | `commissions/ux5-policy-comparison` 1 過；`pricing/ux5-fixed-quote-workbench` 88 過、1 略過 |
| 契約產生器比對、`validate_contracts`、`validate_docs`、`validate_sql`、公開檢查（乾淨副本） | 均 exit 0 |

兩個未過的檔案與 dev 相同，本卡沒有改動。當時 8 核負載約 20：前者固定等 30 毫秒就讀畫面，在隔離副本改等 1500 毫秒後，同樣負載下通過。後者超過 300 秒上限，單獨重跑整檔 90 秒。

### 尚未驗證

- 本機沒有跑完 `scripts/run_quick_checks.py`，以候選的 hosted 快檢為準。
- 14 個 Node 略過都需要 hosted Chrome，其中 2 例是研究與簽署的 1440×900 與 1280×800 畫面。
- PostgreSQL 與 RLS、完整 CI、合併後的 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。
- 正式簽署供應商。合成供應商的結果不代表正式供應商通過。

## #681 驗收退修 D1–D3（UC-06-C、UC-06-B-E02）

Antigravity2 於 2027-01-02 退回驗收請求 `48239dbdb1754aecb3c5f46d16d2ceda`。前一候選 `e6a2357f287780886eb1893ff7bb010e08d29410` 合併成 `7038daa9aab7cccf21764dd733e3baec71106b9c`。原件來自 [Windows 53216566590 第一次執行](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53216566590)，包括兩端的 `answer`、`irrelevant`、`closed`、`takeover`、`scope`。該批只用來定位舊問題。

### 接回與比對

- 此分支由 `dev@a862e8e7b8a7feaef4324c571fd0a33d3119e39c` 新建。接手時只有 Codex 在本卡執行。原 Claude 工作樹已不在磁碟及工作樹清單，無從確認當時是否有未提交的修改。
- 本地與遠端 `claude/ux5-research` 均保留在 `bfbc0361b3a775b5fa6f165b7f766cb887a4f48d`。因 #681 壓縮合併，`git merge --ff-only bfbc0361` 拒絕快轉，`git merge origin/dev` 已是最新版。以下核對確認原提交已經由 #681 交付，不重播舊提交。

```bash
git merge-base --is-ancestor bfbc0361 e6a2357f
git merge-base --is-ancestor 7038daa9 a862e8e7
test "$(git merge-tree --write-tree 7038daa9^ e6a2357f)" = "$(git rev-parse 7038daa9^{tree})"
git diff --name-only 7038daa9^ 7038daa9 | xargs git diff --exit-code e6a2357f a862e8e7 --
```

以上核對均為 exit 0。合併樹為 `db8ff090bd9d72afdc3f91e68bd6edf8c1509600`，#681 的 89 個檔案在原候選、受驗版與本輪基準一致。

### 逐項證據

原有子流程、例外及畫面差異表見本文開頭。本輪只補下列差異。測試先行提交 `8b617e60edeccfc073c75b5e6b8cbc167bd1708f`（API）及 `a972f552736b3c9657f0b217ae0053023acc5368`（工作頁）都保留原產品碼。產品修正截止 `a805baee93008f6f19db4c0d0f28ec771bc9be30`，Chrome 測試在 `52c951cd56de4db979b680e6a38b1f7b40a9e39c`。最終候選完整 SHA 以 PR head 與同版 handoff 為準。

| 項目 | 原始碼依據和修正 | 修前輸出與修後結果 | 驗證與限制 |
| --- | --- | --- | --- |
| D1，S06.1 退修步驟 3–4 | `56cd02ea` 在 `research/issues.py` 的 `needs_response` 供 `service.py` 的 `_stage`、`_case_actions` 共用。仍有 open 時由承辦分析師回覆。全數 answered 時沿用 review_required。前端 `view.ts` 的 `workStage` 與 `ResearchPanels.tsx` 的 `WorkSummary` 依 open_issues 的 raised_as 列出去重的職務。原有停止、接手及簽署狀態優先。 | A 的兩案原為 source_insufficient。B 的第 24 案重現「來源不足／承辦分析師」，第 4、17、18、23 案顯示一般第二覆核。修後回到專業、法遵或分析師原提出職務。部分回覆仍可補答，全部回覆後不得重送，無權者不可確認，自提可退回同一題。 | A、B、C。原提出職務取自問題紀錄，補件負責對象 responsible_role 不等同確認職務。授權仍由正式服務判定。 |
| D2，S06.1 結案及歷史版 | `f89624a1` 在 `ResearchWorkbench.tsx` 將現行版 ID、closure 與 stage 一起核對，僅未結案的現行版由 `VersionEvidence` 顯示待整合的編修提示。 | B 第 7、20、25、26 案原仍顯示「發布範圍待整合驗證，此版可編修及覆核。」修後皆不顯示，採用原稿所建的現行草稿仍有提示。 | B、C，含單獨 closure、單獨 closed、未解題與終態並存。 |
| D3，S06.1／S06.2 閒置基底 | `a805baee` 在 `ResearchWorkbench` 使用 pinnedBase，首次更動或成功下載才固定，閒置時直接用 current。保留 `UploadForm` 的 ETag 與版本比對。原稿下載的版次 ID 為 null，仍屬已下載。 | B 第 27–29 案原在 issue-responses、takeover-confirmation 後顯示「基底版本過舊 … 基底 v1 ／ 目前 v1」，publication-scope 後為 v1 ／ v2。修後均可送出，實際 If-Match 為 `"12"`，依序送 v1、v1、v2 及對應訊號。 | A、B。已改摘要、已下載目前預覽、原稿或歷史稿仍鎖住舊基底。412 及 RESEARCH_BASE_MISMATCH 須先比較再重新套入，禁止直接覆寫。 |
| operational_acceptance_sha | 需新合併 SHA | 待獨審、完整 CI、合併後在固定版本重驗 | 未登錄。 |
| ux_v5_acceptance_report | 需同版 Chrome、Edge 原件與報告 | 待同版重收並由 Antigravity2 核對全部相關截圖 | 未登錄。舊的 Edge 有 41 張僅經前任 owner 查看。 |

### 可重跑命令

使用 Python 3.12 的專案虛擬環境、Node 22.23.5 及既有 admin 相依套件。A 走掛載的 FastAPI 與合成身分。B 用 JSDOM 執行正式工作頁與用戶端，模擬 HTTP 回覆、原生檔案及儲存下載的瀏覽器邊界。A、B 可在上列測試先行版與修正版分別重跑。

```bash
export PYTHONPATH=.:apps/api/src
run_research_tests() {
  python3 -B -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -p no:cacheprovider -q --tb=short "$@"
}
# A
run_research_tests qa/test_ux_v5_research.py tests/modules/research/test_ux5_review_subflow_behavior.py -k 'answered_issues_return or analyst_adjudicates_existing or analyst_returns_an_unadopted or gap_g5_return or stale_base_conflict'
# B
node --test tests/modules/research/ux5-{research-page,upload-recovery}.test.mjs
# C
node --test --test-name-pattern='reviewer confirms|analyst adjudicates|answered return|earlier source_insufficient|sends the answers|the page opens' tests/modules/research/ux5-research-page.test.mjs
node --test --test-name-pattern='not adopting|historical preview|a stop in|assigned analyst rechecks' tests/modules/research/ux5-{research-page,adopt-source}.test.mjs
# D
run_research_tests -p tests.modules.research.lock_trace qa/test_ux_v5_research.py tests/modules/research/test_ux5_review_subflow_behavior.py tests/modules/research/test_ux5_upload_recovery.py -k 'test_uc06 or test_uc07 or test_analyst_adjudicates or history_cannot or test_ux5_upload_recovery'
# E，分兩個行程
run_research_tests tests/modules/agora_review/test_{contract_worker_http,round2_review_regressions,security_automation,uat,ui_contract,ux5_agora_review_host}.py
run_research_tests tests/modules/report_signature/test_m07_*.py tests/modules/report_signature/test_ux5_signing_preview.py
# F
node --test --test-concurrency=2 tests/modules/research/*.test.mjs tests/modules/report_signature/*.test.mjs tests/diagnostics/ux5-sign-screen-preview.test.mjs apps/admin/tests/research-layout.test.mjs
node --check apps/admin/tests/research-layout.test.mjs
apps/admin/node_modules/.bin/tsc -b apps/admin --noEmit
npm run build --prefix apps/admin
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_sql.py
python3 scripts/validate_docs.py
git diff --check a862e8e7...HEAD
```

| 檢查 | 實際結果 |
| --- | --- |
| A | 原產品碼加 `8b617e60` 的 QA，exit 1，2 敗、3 過、247 未選。兩處均為 `AssertionError: assert 'source_insufficient' == 'review_required'`。修後 `56cd02ea` exit 0，5 過、247 未選。 |
| B | `a972f552` exit 1，32 過、12 敗、0 略過。相同命令在 `a805baee` exit 0，44 過、0 敗、0 略過。失敗序號及文字見上表。 |
| C | `56cd02ea` 的退修頁 7 過，`f89624a1` 的結案、歷史與未結案原稿 5 過，均 exit 0。 |
| D | `56cd02ea` 的後端與 QA，61 過、195 未選，97 組鎖序 0 成環，exit 0。後續只改前端、前端測試與本文。 |
| E | `52c951cd` 初次合跑因兩套同名 conftest 匯入衝突，收集 5 錯，exit 2。依專案慣例分行程後 M06 89 過（含測試套件的拋棄式 PostgreSQL host fixture），M07 74 過，均 exit 0。 |
| F | `52c951cd` 的 Node 378 過、0 敗、2 略過，exit 0。Chrome 1440×900 與 1280×800 僅語法檢查通過，新增回覆後頁首、上傳可用及歷史唯讀檢查待 hosted CI。TypeScript、建置、契約 374 操作、產生器一致性、SQL 語法 14 檔 2819 敘述均 exit 0。Vite 提醒 JS 分塊大於 500 kB。 |

本輪沿用 ResearchWorkbench、ResearchIssue 與既有字串列舉，沒有事件、資料表、migration、授權、簽署或發布變更。保留 #798 的共用檔和交付測試。V1 同租戶可見範圍未核可。正式供應商、BIZ-RES-01 與 BIZ-SIG-01 仍待核定。完整 CI、資料庫隔離及新版雙瀏覽器外部驗收仍待執行。

[會員流程報告 #797](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/797) 的 G5 指向 [UX5-MEMBER 的 UC-10-A-E01／S10.1](../../../project/ux-v5-workpackets/UX5-MEMBER.md)。其失敗位置為決策收件匣的 `DecisionDetails` 未掛載 M06 的 `RevisionCompare`。`ReviewWorkspaceScreen` 的 Servant 投影另有空 revisions，屬不同入口。已回報由 MEMBER 與 DECISION 協調，本輪不更動兩處或代驗 S10.1。
