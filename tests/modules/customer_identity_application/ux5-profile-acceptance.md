# UX5-PROFILE　網站資料核對、更正與客戶 360 驗收對照

依 [工作包](../../../project/ux-v5-workpackets/UX5-PROFILE.md)、[UC_01.txt](../../../docs/ux-v5/text/UC_01.txt) 與 [S00.2](../../../docs/ux-v5/text/S00_2.txt)、[S01.1](../../../docs/ux-v5/text/S01_1.txt)、[S01.2](../../../docs/ux-v5/text/S01_2.txt)。以已合併的 UX4-PROFILE、UX5-PROFILE-DEV 至 DEV-13 為基礎，只補差異。缺口編號沿用 [DEV-11 缺口表](ux5-profile-subflow-behavior.md#缺口)。

**DEV-11 列出的 24 項缺口都已修正，測試中沒有預期失敗。** 還不能視為正式驗收完成，見[未驗與限制](#未驗與限制)。

## PR #623 連結衝突與補件退修

Claude 於 2026-12-26 20:56:47 UTC 退回 `faf750cf562682b65c3bb1d79391e3de8493eb98`。本輪撤回「連結衝突必須零寫入」的判斷。P1 禁止把單一帳號的註冊或重新驗證紀錄當成本人依據。Q1 要求衝突保留待釐清案件，阻擋新承接。兩個條件須同時成立。

開工核對原生派工、工作樹與 PR。`codex/ux5-profile` 和唯一交付線 `origin/claude2/ux5-profile`、[PR #623](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/623) 同為退修 SHA，`404229b47f9ec678bdf53be5a85f4140c8b22cc4` 與 `f971d4cd55286bafa5a2a366c200562a9ce05e72` 仍在歷史中。`8587d72b9f13af5df8b5fad5bbd8de9d677e96e1` 只加測試，產品仍為退修版。`ca38d993a75d08a94681a551df7eaff47ee1a46b` 普通合併 `origin/dev` 的 `11b71a98245df5eada29bdf0d4fb805ab79a22a2`。

| 退修情境 | 正式入口與修正 | 退修版重現 → 修正後觀察 | 回歸與限制 |
| --- | --- | --- | --- |
| Q1 跨客戶連結，原本沒有案件 | `service.py` 的 `link_external_identity` 在驗權、驗證與版本比對後，由 `_identity_hint` 留一案。`_run_command` 同一交易保存拒絕稽核與錯誤收據，提交後回 409 `identity_link_conflict` | 兩筆聯絡資料不同的主檔原本無案，360 的 `pending=false` 且新申辦 201。現在 `pending=true`，操作清單移除 `create_application`，POST 新申辦回 409 `identity_review_pending`。未附獨立依據時核准回 422，提出人自核回 403 | HTTP `d_n01_a_link_conflict_still_needs_identity_evidence`，PG `identity_conflict_error_replay_and_protected_data_failure`，DOM 21。稽核指向案件，錯誤回應不洩露對方或案件編號。沒有目標連結、合併別名、提案陳述或成功連結事件 |
| P1、Q1 已有提示、退回補件、換方向或重送 | `repository.py` 的 `pending_pairs` 以租戶及無序客戶對查未結案，優先選補件後的新提案。`unresolved_identities` 同時供 360、收件、核對、申辦及動作判斷。反向明示連結以 `merge_link_hold` 追加暫停，原版與陳述不變 | 先前同鍵重送產生多筆拒絕稽核。現在同鍵重播原拒絕，換鍵另留稽核，雙向共一案。原 `evidence_requested` 保持待釐清，原覆核紀錄保留。只有合格補件能建立後續提案，異人決定後解除 | HTTP `d_e01_linking_a_sign_up_proof_after_request_changes_*`、`d_e01_every_proposal_and_review_*`，PG `a_stored_link_conflict_*`，DOM 20、22。單純聯絡重複只停新帳號，原客戶仍可申辦 |
| Q2 未建檔的帳號與目標或第三人共用電話、信箱 | 建檔、網站收件和連結共用 `_resolve_identity`。先查同租戶已驗證 subject 與保留主檔，再比對全部聯絡索引。疑似重複帳號單獨建檔，與命中者及指定目標各按客戶對留案 | 原本先連結回 201，後續收件進入目標、同人可核對。現在兩種順序均隔離。只把建立與連結事件發給新主檔，指定錯誤歸戶回 409，核對被擋。第三人可判定為不同客戶，補證並由異人核准後新版才進保留主檔 | HTTP `d_n01_staff_link_and_receipt_keep_shared_accounts_separate` 六案。PG `staff_link_shared_contact_is_atomic_and_keeps_submission_separate` 兩案含重新開啟、跨客戶讀取拒絕、不可刪除與末端收據失敗回滾。全部採合成帳號與檔案 |
| Q2 成功連結與後續聯絡線索 | `_resolve_identity` 維護同一份 HMAC 索引，`postgres_repository.py` 的 `_customers` 只追加該客戶新增的聯絡值及來源驗證引用 | 原本成功連結後，同電話的新帳號沒有提示。現在本人登入、同客戶重送與合成環境無重合的連結仍可用，後續同聯絡資料的其他帳號會立案 | HTTP `d_n01_successful_link_records_contacts_and_replays_on_same_customer`，PG `successful_staff_link_persists_new_contact_for_later_accounts`、`staff_link_without_contact_match_can_require_independent_review`。不回填先前遺漏的歷史聯絡索引 |
| 舊未結提案混有註冊及獨立依據 | `domain.py` 的 `MergeCase.proposal_evidence` 只計整批合格的提案。`propose_customer_merge` 分開判斷已存的附件和有效提案。`MergeReview.tsx` 提示單獨補入 | 原本 GET 依據空白，單獨重送卻回 409 `evidence_already_recorded`。現在原版仍不可核准，單送合格依據回 201，在原案追加陳述、不重複附件、保留舊作者與原件。補件者不得自核 | HTTP `d_e01_legacy_mixed_proposal_*`，PG `legacy_link_proposal_cannot_supply_identity_evidence`。DOM 26 透過正式抽屜提交後由主管查回。任何新混送仍整批拒絕。本人依據類別與外部歸屬核對未核定 |
| `operational_acceptance_sha` | 獨審、同版必要 CI 及原生合併後由新 merge SHA 跑正式自動驗收 | 未登錄 | 候選 SHA 不取代合併版 |
| `ux_v5_acceptance_report` | 同版自動驗收加 14 項 1440×900 繁中瀏覽器分項原件，產品與工具 SHA 分列，保留失敗和未測項 | 未登錄 | Windows 工具由 UX5-PROFILE-DEV-14 處理。未沿用 `8bc15462` 收據 |

### 本輪重現與驗證

正式 HTTP 採 `TestClient(create_app(...))`，不啟動服務。退修版先執行審查人的 `probe_link_variants.py` 與 `probe_legacy_and_link.py`，均退出 0，實際錯誤行為見上表。可在同一產品版的 `git archive` 匯出目錄使用下列已入庫案例重現，不依賴審查人的本機檔案。PG 使用原有 `pgserver` 一次性測試叢集、正式 migrations、合成 seed、M01 與 Profile SQL 提案和 `PostgresRepository`。身分提供者、服務投影、檔案儲存與保護介面為替身。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
T=tests/modules/customer_identity_application
http='a_link_conflict or staff_link_and_receipt or successful_link_records or legacy_mixed or linking_a_sign_up or every_proposal_and_review'
pg='identity_conflict_error or staff_link or stored_link_conflict or legacy_link'
python3 -m pytest -q -p no:cacheprovider --tb=short "$T/test_ux5_profile_subflow_behavior.py" -k "$http"
python3 -m pytest -q -p no:cacheprovider --tb=short "$T/test_ux5_postgres_repository.py" -k "$pg"
```

| 版本與命令 | 通過 / 失敗 / 略過 | 退出碼與說明 |
| --- | --- | --- |
| `faf750cf` 產品配 `8587d72b` 測試，以上 HTTP、PG | 1 / 13 / 0、1 / 6 / 0 | 各 1。本人正例、僅含註冊紀錄的舊案各通過。Q1 少案或收據，Q2 直接生效或漏存線索，舊混合案拒絕補件 |
| `a12252a4aa0a505b95ff17f91207affdeb457364`，兩檔選 `legacy_link or legacy_mixed or every_reason_stays` | 4 / 0 / 0 | 0。含重複有效依據附不同說明仍被拒 |
| `25129e39442e9b07b92f0dbe387883e22150ca1b`，兩檔合跑上述條件 | 12 / 9 / 0 | 1。修正測試將 360 字典誤作 ServiceResponse、深拷貝錯誤收據時比較例外物件識別的問題。改逐欄核對收據與錯誤，另核對暫停與聯絡索引 |
| `25129e39` 產品配 `8435c563` HTTP 測試，及 `8435c563235cf16b22a31200e1f441300524a8c2` PG 測試 | 14 / 0 / 0、8 / 0 / 0 | 各 0。PG 另增關閉無重合員工直連的情境 |

產品驗證版 `37d9dc476eb62cdaff792c880a849bc901f130fd` 已在 [PR #623](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/623) 推送。完整命令沿用下方「前輪執行紀錄」命令區塊，個別結果以下表為準。`b66d37180c1748f0d890df1c69d9bfe8df3e2859` 只新增舊混合提案的 DOM 測試與合成歷史資料。

| 檢查範圍 | 通過 / 失敗 / 略過 | 退出碼與說明 |
| --- | --- | --- |
| `37d9dc47` 再跑 `probe_link_variants.py` | 探針逐項讀值 | 0。Q1 一案、待釐清且申辦 409。Q2 兩種共用電話都回 409，同人核對 409，後續同電話出現提示 |
| `37d9dc47`，`python3 -m pytest -q -p no:cacheprovider -rs --tb=short "$T"` | 325 / 0 / 0 | 0。完整 M01 含真實 PG、歷次退修與 UC-01-A 至 D。耗時 1517.67 秒，兩則相依套件棄用警告。其後只有 DOM 測試、合成資料與文件變更 |
| `37d9dc47`，QA v5 Profile、v4 Profile、v4 AML | 22 / 0 / 0 | 0 |
| `37d9dc47`，型別檢查、建置、M01 Node、Profile DOM | 81 / 0 / 0、25 / 0 / 0 | 各 0。建置提示有大於 500 kB 的區塊 |
| `b66d3718`，Profile DOM | 26 / 0 / 0 | 0。新增舊混合提案單獨補件，核對送出內容、覆核人重開同案及按鈕狀態 |
| `37d9dc47`，公開庫、產生器、文件、契約、SQL 語法、載入、`git diff --check origin/dev..HEAD` | 各通過 | 各 0。2510 檔，555 schemas、295 操作與 fixtures、74 事件，重建零差異。537 正例、553 負例，2819 個 SQL 語句，14 模組載入 |
| `37d9dc47`，本機 `profile-layout.test.mjs` | 0 / 0 / 1 | 0。VM 略過 Chrome，jsdom 只證明行為。候選版 CI、代管版面及核對版本另見 PR |

## PR #623 前輪退修與驗證

Claude 於 2026-12-26 17:17:27 UTC 退回 `c64fe8486cfce90e3129b367619c99dc49ad9305`。前次 F1、F2 已確認修正，F3 要核實際版面。P1 是退回補件後，改走「連結帳號」仍能用註冊驗證紀錄合併兩人。該輪證據保留如下。涉及「連結衝突不留案」的舊結論已撤回，現行行為見文首 Q1。

交接時 [PR #623](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/623) 與遠端 `claude2/ux5-profile` 均為上述 SHA。原工作樹已移除，無執行中的前任寫入者。本機多出 `404229b47f9ec678bdf53be5a85f4140c8b22cc4` 與 `f971d4cd55286bafa5a2a366c200562a9ce05e72`。在指定的 `codex/ux5-profile` 工作樹以 `33150ac0931252c52b739917c7ca84e98e0412c5` 保留兩側歷史，同步 `origin/dev` 的 `cee8d164daae97ce22281425637b6d55ffc498a4`，普通推送回原 PR 分支。已比對 SUBSCRIPTION #607 和 CATALOG #620 的寫入範圍，未修改兩者的契約區段、接線與測試。

### 觸發條件、修正邊界與回歸

| 情境 | 實際路徑與修正 | 舊版與本版驗證 | 仍須確認 |
| --- | --- | --- | --- |
| P1 同電話立案，主管要求補件，承辦改走帳號連結 | `link_external_identity` 沿用未結案件，維持資料庫 `rejected`、API `evidence_requested`。兩個方向都回 409，不把帳號紀錄寫成提案陳述 | `c64fe848` 雙向及無共同聯絡資料三案均誤判有依據。`404229b4`、`f971d4cd` 阻止直接採信。`faf750cf` 撤掉了應保留的系統提示，Q1 已更正 | 保留拒絕稽核、錯誤收據和必要案件。未補件核准回 422，已退回的舊案再核准回 409 |
| 初次提案、補件、混送或覆核附件使用帳號紀錄 | `StoreState.sign_up_proofs` 涵蓋同租戶全部帳號，包括曾併入、撤銷或第三人的帳號。`MergeEvidencePolicy.accepts` 另核對身分提供者的本地來源紀錄，`propose_customer_merge` 與 `decide_customer_merge` 均拒絕混有帳號紀錄的一整批 | `d_e01_every_proposal_and_review_rejects_account_proofs` 覆蓋重新驗證、混送、核准、拒絕及要求補件，回 422 `sign_up_proof_not_evidence`。合格提案後可由另一人核准或拒絕 | 客戶重新驗證單一帳號仍只證明該帳號。網站另交的獨立身分釐清資料可交他人核對。法遵尚未核定文件種類 |
| 舊版已留下 role=proposal 的註冊紀錄 | `MergeCase.identity_evidence_required`、GET、核准採用同一政策。原始理由、提出人、時間與資料庫附件不改，GET 不把該組附件當人員提供的本人依據。`MergeReview.identityEvidence` 不從原始提示推導依據 | PG `legacy_link_proposal_cannot_supply_identity_evidence` 在舊版 GET 誤回 false。修正後核准回 422，補入獨立依據後原提出人與補件人皆不得自核，另一人可核准，原件仍在。畫面用兩個 UC-01-D 案查回 | 已執行的歷史合併不會被自動撤銷 |
| 重播、過期版本、無權限、跨租戶、事件入口 | `_run_command` 依租戶、行為人、操作及鍵讀回，`_cas` 核對版本。`_resolve_identity` 統一比對聯絡線索。`M01EventConsumer._validate_envelope` 排除合併附件 | 同鍵重播不增寫，同鍵換內容 409，過期版本 412，越權 403，跨租戶物件 404。HTTP `no_merge_writes` 與 PG `_no_merge_writes` 比對拒絕前後資料。consumer 非法欄位重送兩次快照相同 | 一般拒絕不寫業務資料。身分連結衝突依 Q1、Q2 原子留案 |
| F1、F2、F3 與其餘 UC-01 | 沿用下方差異表，F1 走正式 M04 篩檢回呼搭配合成資料，F2 檢查確認次數、取消、失聯與草稿，F3 在 1440×900 zh-TW Chrome 核對理由全文及六列內容邊界 | `profile-review.test.mjs` 24 通過，另有 M01 Node 81 通過。Chrome 數據見前輪執行紀錄 | jsdom 不作版面證明。正式 14 項收證待新合併版 |
| `operational_acceptance_sha` | 新候選獨審、CI 及合併後，以新 merge SHA 跑自動驗收 | 未登錄 | 須有新合併版 |
| `ux_v5_acceptance_report` | 使用 UX5-PROFILE-DEV-14 收證工具逐項彙整自動驗收與 14 項瀏覽器證據，分記產品及工具 SHA | 未登錄，不沿用 `8bc15462` 收據 | 須有新合併版與 Windows 環境 |

### 前輪執行紀錄

以 `git archive` 匯出各版，在該目錄用指定測試版本覆蓋同名測試檔。服務、資料庫結構、repository 和 HTTP 路徑都來自各自的產品版本。下表結果依序為通過、失敗、略過，未選取的案例另列。

| 產品與測試版本 | 範圍 | 結果 | 退出碼 |
| --- | --- | --- | --- |
| `c64fe848` 產品 + `f971d4cd` 測試 | 兩個方向及無共用電話 | 0 / 3 / 0，未選 89 | 1 |
| `404229b4`、`f971d4cd` 產品各跑同一組 | 同上 | 各 3 / 0 / 0，未選 89 | 各 0 |
| `f971d4cd` 產品 + `653d390a` 測試 | 加驗拒絕寫入 | 0 / 4 / 0，未選 89 | 1 |
| `653d390a0b688459ef6374161b86fa9a34ebb0ed` | 同上 | 4 / 0 / 0，未選 89 | 0 |
| `f971d4cd` 產品 + `cdbf63c3` PG 測試 | 舊提案誤採信，連結仍新增案件與附件，覆核附件錯誤碼不符 | 0 / 3 / 0，未選 22 | 1 |
| `cdbf63c3bc1af8c536278fe852a732a6acf12e48` | M01 含 PG 正式 migrations、M01 與 Profile proposals | 310 / 0 / 0 | 0 |
| 同上 | QA 之 v5 Profile、v4 Profile、v4 AML | 22 / 0 / 0 | 0 |
| 同上 | 型別檢查、建置、Profile DOM、M01 Node、Chrome 本機 | 建置通過，24 / 0 / 0、81 / 0 / 0、0 / 0 / 1 | 各 0 |
| 同上 | 乾淨匯出公開庫、產生器、文件、契約、SQL 語法、載入、空白檢查 | 2494 檔，529 schemas、281 操作、74 事件、281 fixtures 無漂移，513 正例與 533 負例、2819 SQL 語句、14 模組 | 各 0 |

[代管 Chrome 與 UX5 測試](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51991162700/job/160749495513) 在 `cdbf63c3` 實跑 1440×900、繁體中文。判定理由列寬 497、高 127 像素，全文相符。影響清單六列捲入視窗後都在邊界內。理由與影響表的內容高度及可見高度分別為 205/205、334/334，改回舊 CSS 時各只顯示 118 像素。抽屜內容 530×1200、可見 530×898。該 job 中 Node 3580 通過、0 失敗、0 略過，另有 1185 項 runner 測試通過。[PG16](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51991162700/job/160749495810) 的 M01 正式組裝與 repository 分別實跑 11、25 項，0 失敗、0 略過。這些為同步前的個別 job，未將整輪 CI 計為通過。

工作期間 `origin/dev` 合入 CATALOG #620。交審前再以 `064ee520d8ab2eacd0b35081610c7792275f48c5` 合併 `e72cfeef5146d271e76280a784ae54355ba84c32`。在隔離合併樹核對 parity 後，以 `python3 -B api/build_contracts.py` 重建，工作樹零差異。最終候選以 PR 所列完整 SHA 重跑，另記結果。

命令在工作樹或各自的隔離匯出根目錄執行。第一次查公開庫時單獨匯出的副本缺 Git 索引，改用原索引對應乾淨匯出後才得到上表結果。前次 PG 測試漏匯入合成附件常數，補齊後才列入實跑。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
T=tests/modules/customer_identity_application
pair="linking_a_sign_up_proof_after_request_changes or a_link_conflict_still_needs_identity_evidence"
python3 -m pytest -q --tb=short "$T/test_ux5_profile_subflow_behavior.py" -k "$pair"
python3 -m pytest -q --tb=short "$T/test_ux5_profile_subflow_behavior.py" -k "$pair or every_proposal_and_review"
python3 -m pytest -q --tb=short "$T/test_ux5_postgres_repository.py" -k "legacy_link or stored_link_conflict or shared_contact_needs"
python3 -m pytest -q -p no:cacheprovider -rs --tb=short "$T"
python3 -m pytest -q -p no:cacheprovider -rs --tb=short qa/test_ux_v5_profile.py qa/test_ux_v4_profile.py qa/test_ux_v4_aml.py
npm run typecheck --prefix apps/admin && npm run build --prefix apps/admin
node --test apps/admin/tests/profile-review.test.mjs
node --test apps/admin/tests/profile-layout.test.mjs
node --test "$T"/ux5-*.test.mjs
python3 -B scripts/check_contract_generator_parity.py
tmp=$(mktemp -d)
git archive HEAD | tar -x -C "$tmp"
GIT_DIR="$(git rev-parse --absolute-git-dir)" GIT_WORK_TREE="$tmp" python3 -B "$tmp/scripts/check_public_repository.py"
(cd "$tmp" && python3 -B api/build_contracts.py)
diff -ru "$tmp/api" api && diff -ru "$tmp/events" events && diff -u "$tmp/mocks/fixtures.json" mocks/fixtures.json
python3 -B scripts/validate_docs.py && python3 -B scripts/validate_contracts.py && python3 -B scripts/validate_sql.py
python3 -m longhao_platform.main --check
git diff --check origin/dev..HEAD
```

最終候選 SHA、同版 CI 與交審狀態附在 [PR #623](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/623)。以下保留歷輪退修與當時的結果。

## 合併後驗收退修對照（F1–F3）

審查人對合併版 `8bc154624188388ec47adf48dc0da7a42c115e99` 裁定 reopen，退回 3 項。本節的 F1 至 F3 與[第一輪退修](#第一輪退修對照f1f4)的編號無關。

| 項目 | 修正位置與做法 | `8bc15462` 的結果 | 修正版的證據 |
| --- | --- | --- | --- |
| F1 限制處理中沒有接上正式來源 | [repository.py](../../../apps/api/src/modules/customer_identity_application/repository.py) `StoreState.specialist_handling` 讀客戶與已併入主檔的申辦，`get_customer_360` 只回傳一個是否值。[Customer360.tsx](../../../apps/admin/src/features/customer_identity_application/Customer360.tsx) 顯示「限制處理中・部分申辦事項由專責處理，請聯繫專責單位。」客戶狀態不變 | 360 沒有這個值，畫面沒有提示 | `s00_2_only_an_unreleased_answer_shows_restricted_handling`（possible_match、edd_required、clear）、`s00_2_restricted_handling_ends_with_the_application_and_not_with_a_refusal`、`s00_2_restricted_handling_follows_a_merged_customer`；PG `restricted_handling_is_read_from_the_stored_clearance`；畫面「S00.2: restricted handling」 |
| F2 送出更正要求時多跳草稿詢問 | [LegendFlowRegistrationReceipt.tsx](../../../apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx) `CorrectionForm.submit` 在影響確認之後、送出之前，經 `KeepOpinion` 請核對表單移存草稿，與 `Workspace.reload` 共用同一段程式。共用的 `useDraft` 沒有修改 | 出現兩個視窗 | 畫面「UC-01-C」：marked questions、refusing the impact question、refused、lost answer、unknown result、leaving the page |
| F3 判定抽屜的依據表被壓扁 | [styles.css](../../../apps/admin/src/features/customer_identity_application/styles.css) `.m01-drawer[open]` 的列高改為 `max-content`，表格完整展開，由抽屜捲動 | Edge 截圖中影響清單自己出現直向捲軸 | [profile-layout.test.mjs](../../../apps/admin/tests/profile-layout.test.mjs)，只在 hosted CI 的 Chrome 執行。同案會放回舊的列高規則，確認它就是原因。**本機未執行** |

F1 的後端案例都走正式的 AML 篩檢回呼、案件處理與主管核准路由。回呼前後的 360 只差這個是否值，內容不含結論、審查編號、案件編號與篩檢結果。

原本檢查內部註記的案例用 `confirmations.at(-1)`，取到的是草稿詢問。現在先確認視窗恰好一個，再檢查它是影響確認且不含內部註記。

舊版對照把新案例放進 `8bc15462` 的獨立匯出目錄執行：後端 6 案全部失敗，畫面的 F1、F2 共 6 案失敗，修正版全部通過。「一般離開頁面仍會詢問草稿」在兩版都通過，用來確認沒有改掉原有行為。

「提出更正要求」與「開始核對」之間另加了間距，由同一個版面檢查核對。

```bash
M01=tests/modules/customer_identity_application
python -m pytest -q -p no:cacheprovider $M01 -k "s00_2_only or s00_2_restricted or restricted_handling_is"     # F1
node --test --test-name-pattern='UC-01-C|restricted handling' apps/admin/tests/profile-review.test.mjs           # F1、F2 畫面
npm run build --prefix apps/admin && PROFILE_SCREENSHOTS=<目錄> node --test apps/admin/tests/profile-layout.test.mjs   # F3，限可開瀏覽器的環境
```

## 本人驗證依據退修對照

缺陷出現在 `504b497e` 及更早版本。共用電話或信箱的疑似重複案，在覆核人要求補件後，`identity_evidence_required` 變成 `false`，抽屜把系統引用的註冊驗證紀錄列為「本人驗證依據」。原因是舊的 `contact_hint_only` 以 `reason_code` 判斷案件來源，而要求補件會改寫這個欄位。

| 修正 | 位置 | `504b497e` 的結果 | 修正版的證據 |
| --- | --- | --- | --- |
| 人員的提案紀錄還須通過來源核對。`contact_hint_only` 已移除 | [domain.py](../../../apps/api/src/modules/customer_identity_application/domain.py) `MergeCase.identity_evidence_required`，核准命令與 GET 共用 | 要求補件後為 `false` | `d_e01_asking_for_evidence_does_not_turn_the_hint_into_evidence`（網站與人員建檔，覆核人有無附件，共四種）；PG `a_stored_request_for_evidence_leaves_the_sign_up_proof_a_hint` |
| 帳號註冊或連結時的驗證紀錄不能送作依據，回 422 `sign_up_proof_not_evidence`。兩邊帳號與已併入主檔都適用 | [repository.py](../../../apps/api/src/modules/customer_identity_application/repository.py) `StoreState.sign_up_proofs`，[service.py](../../../apps/api/src/modules/customer_identity_application/service.py) `propose_customer_merge` | 送回同一筆線索即可進入覆核 | 同上兩案，以及 `d_e01_a_sign_up_proof_does_not_open_the_way_on_the_first_case` |
| 抽屜只列人員送出的依據，沒有就顯示「尚未提供」 | [MergeReview.tsx](../../../apps/admin/src/features/customer_identity_application/MergeReview.tsx) `identityEvidence` | 要求補件後列出註冊驗證紀錄的編號 | 畫面「UC-01-D」：要求補件前後、送回線索被拒、合法補入後，以及兼具兩種角色的提出人看不到判定按鈕 |
| 連結另一客戶帳號回 409，保留唯一提示案，沒有提案陳述，不得以註冊紀錄核准合併 | `service.py` 的 `link_external_identity` 與 `_identity_hint` | 缺少合格的提案陳述 | `d_n01_a_link_conflict_still_needs_identity_evidence`、PG `identity_conflict_error_replay_and_protected_data_failure` |

合法補入後，提出人自行核准仍回 403 `maker_checker_violation`，須由另一人核准。同一組新案例在 `504b497e` 的匯出目錄執行，後端 7 案與畫面 1 案全部失敗，修正版全部通過。

PG 案例原本拿另一客戶的註冊驗證紀錄當依據，已改用獨立的證據檔。

```bash
python -m pytest -q -p no:cacheprovider tests/modules/customer_identity_application -k "asking_for_evidence or sign_up_proof or link_conflict or every_proposal_and_review"
node --test --test-name-pattern='UC-01-D' apps/admin/tests/profile-review.test.mjs
```

## 第二輪退修對照（N1–N4）

獨審 `7b637e399b290dc8271e38c4df8c9822657914e6` 確認 F1–F4 已消除，另退回 4 項並請一併判斷 1 項。修正在 `63849d703a0f402e223e125695ac1db8ac75613a`；其中 N2 原可寫明依據後重新核對同版，`e079ba40` 依 Supervisor 裁定改為只能由新版解除。新案例先放進 `7b637e39` 的獨立匯出目錄執行，確認因缺陷失敗，再於修正版執行。

| 項目 | 修正位置與做法 | `7b637e39` 的結果 | 修正版的證據 |
| --- | --- | --- | --- |
| N1 一個人就能合併只有電話相同的客戶 | [service.py](../../../apps/api/src/modules/customer_identity_application/service.py) `decide_customer_merge`：只有聯絡資料提示的案件一律不得核准，覆核人自附的檔案不算。須由另一人先補入依據。命令、GET 的 `identity_evidence_required` 與畫面同用一個判斷，現為 `MergeCase.identity_evidence_required` | 覆核人自附任一檔案即 200 `applied` | `d_e01_an_approval_needs_identity_evidence`（網站與人員建檔兩種，含第三位客戶的附件）；PG `a_shared_contact_needs_evidence_from_someone_other_than_the_reviewer`；畫面 15 |
| N2 取消申辦使疑點消失 | [repository.py](../../../apps/api/src/modules/customer_identity_application/repository.py) `StoreState.open_doubts`：取消只停止向客戶追蹤。未獲答覆的疑點仍使本版不可承接，狀態為 `doubt_unresolved` 並留在我的工作。**只有客戶送新版並完成核對才解除**，承辦可再提更正要求 | 收件回到 `checked`，新申辦契約成立 | `c_e02_a_cancelled_application_does_not_clear_the_doubt_for_the_next_one`（以正式 seed 命令走到公司承接）、`c_e02_the_open_question_leaves_the_effective_contract_alone`、`a_n01_later_doubt_about_a_checked_version_becomes_a_correction`；PG `a_question_left_by_a_cancelled_application_is_persistent_until_it_is_answered`；畫面 12、13 |
| N3 舊版衝突卡住新版 | `service.py` `_keep_conflict`：衝突綁定它實際牴觸的版本，也就是該事件首次送達的版本，以及內容不符的宣稱版本。只有牴觸最新版才暫停。原件照樣保留 | 記成 `kept_version=2`，v2 不能核對 | `a_e01_a_late_conflict_about_an_old_version_does_not_hold_the_new_one`（同事件、同版本，v2 未核對、已核對，共四種）、`a_e01_a_conflict_belongs_to_the_version_it_contradicts`；PG `a_late_conflict_is_stored_with_the_version_it_contradicts`；畫面 14 |
| N4 補入依據的說明沒有保存 | [domain.py](../../../apps/api/src/modules/customer_identity_application/domain.py) `MergeStatement`：每人的理由、依據與時間只追加，GET 的 `statements` 可讀。**同查發現覆核理由與說明也沒有保存，已一併修正。** 沒有新依據的另一段說明回 409，不會默默丟棄 | GET 與狀態都沒有這段文字 | `d_n01_every_reason_stays_readable_with_its_author_and_evidence`；PG 同 N1；畫面 15 |
| 附帶：源檔損壞後同版原檔重送相符 | `service.py` `_source_damage_confirmed`：損壞結論只在檔案仍未通過檢核時有效。原檔到達且相符即可核對，不必再向客戶索件，調查結論留存 | 收件 `validated` 仍不能核對 | `b_e02_the_original_that_arrives_after_all_answers_the_damage_finding` |

```bash
M01=tests/modules/customer_identity_application
python -m pytest -q -p no:cacheprovider $M01 -k "approval_needs or needs_evidence_from"                                          # N1
python -m pytest -q -p no:cacheprovider $M01 -k "later_doubt or cancelled_application or open_question"                          # N2
python -m pytest -q -p no:cacheprovider $M01 -k "late_conflict or conflict_belongs"                                              # N3
python -m pytest -q -p no:cacheprovider $M01 -k "every_reason or needs_evidence_from"                                            # N4
python -m pytest -q -p no:cacheprovider $M01 -k "damage_finding"                                                                 # 附帶
```

以上 15 案在 `7b637e39` 全部失敗，在修正版全部通過，都沒有略過。N2 的同版恢復案例隨裁定移除，所以比前次的 16 案少一案。

畫面共 17 案，在修正版全部通過。畫面 13 驗證 `7b637e39` 沒有的承接退回入口，不列入比較。其餘 16 案在 `7b637e39` 失敗 4 案：12、14、15 是上述缺陷，11 只是狀態文字改變。

為了在舊版執行，匯出目錄的案例只拿掉 `company_returns` 計數欄位與畫面 13，其他不變。

**原本把缺陷當成通過的案例已改寫**：`d_e01_an_approval_needs_identity_evidence` 末段、`a_n01_later_doubt_*` 末段。[test_ux5_recorded_gap_fix.py](test_ux5_recorded_gap_fix.py) 與 PG 的 `applications_touches_withdrawal_consent_and_alias` 原以覆核人自附依據完成合併，現在先由承辦補入依據。

已提出更正要求後，若原檔才以同版到達，要求仍等客戶的新版，因為客戶已收到通知。

## 承接退回更正入口

本卡於 `e079ba40` 提供 M01 端入口。UX5-SUBSCRIPTION 的 #598 已於 `93cdef40` 接上 `CompanyReturnWorker` 與 `M01CustomerData.record`。本卡不改 M02 接線。

| 裁定 | 做法 | 證據 |
| --- | --- | --- |
| 1 由退回決定建立更正要求，記錄申辦、決定與項目 | [service.py](../../../apps/api/src/modules/customer_identity_application/service.py) `request_correction_for_company_return` 保存 `CompanyReturn`，並綁定作成決定時的收件版本 | `c_e02_a_company_return_holds_every_later_application_until_a_new_version_is_checked`、畫面 13 |
| 2 重送不重複，併入未結要求 | 以決定編號去重，命令收據過期後仍有效。項目已有人追問就併入；只有缺的項目才補充送出 | `c_e02_the_same_company_return_asks_the_customer_once`、`c_e02_a_company_return_joins_the_open_request`、`c_e02_a_supplement_waits_until_the_original_request_is_confirmed`；PG `a_company_return_is_persistent_and_asks_once` |
| 3 取消只停止追蹤，疑點保留到新版完成核對 | 與 N2 共用 `StoreState.open_doubts`，同版不能再以說明解除 | 同裁定 1；`c_e02_a_company_return_is_kept_when_the_customer_cannot_be_asked`、`c_e02_a_company_return_waits_for_the_first_registration` |
| 4 其他原因不建立要求，對客不帶 AML 細節 | 只處理 `customer_data`。入口拒收任何說明文字，客戶只收到項目代碼與固定理由 | `c_e02_other_company_returns_ask_the_customer_for_nothing`（五種原因）、`c_e02_a_company_return_is_refused_without_a_trace` |
| 5 與 N2 共用承接判斷 | 都由 `StoreState.registration_unchecked` 決定 | 同裁定 1，退回、取消、再申辦，走到公司承接 |

併入時若原通知尚未確認送達，補充會排隊等待，不會先寄。畫面顯示「通知結果待查」，與承辦手動補充的規則相同。

### 給 UX5-SUBSCRIPTION 的介面

`request_correction_for_company_return(context, application_id, body, *, correlation_id=None)`。這是內部呼叫，沒有 HTTP 路徑。呼叫者須是 `principal_type="service"` 且具 `m01:company_return` scope。

| 欄位 | 必填 | 內容 |
| --- | --- | --- |
| `decision_id` | 是 | M02 決定的 UUID，同時是去重鍵，不必另給 idempotency key |
| `decided_at` | 是 | 決定時間，用來找出當時依據的收件版本 |
| `correction_items` | 是 | M02 的退回項目代碼。含 `customer_data` 才處理 |
| `requested_fields` | 有 `customer_data` 時 | 1 至 20 個待更正項目，須是原件內的題號、檔案或區段 |

| 結果 | 狀態 | 意義 |
| --- | --- | --- |
| `correction_requested` | 202 | 已向客戶提出，或併入 `correction_request_id` |
| `held` | 200 | 已保留疑點但未追問。`held_reason` 為 `no_registration`、`newer_version_received`、`registration_not_submitted`、`source_check_required` 或 `application_closed` |
| `not_applicable` | 200 | 不含 `customer_data`，M01 沒有任何變更 |

| 錯誤碼 | HTTP | 情境 |
| --- | --- | --- |
| `forbidden` | 403 | 不是服務身分或缺 scope |
| `validation_failed` | 422 | 欄位缺漏、格式錯誤或帶入其他欄位 |
| `item_not_in_original` | 422 | 項目不在原件內；原件沒有逐題格式時，只接受檔案與區段 |
| `resource_not_found` | 404 | 找不到申辦 |
| `idempotency_conflict` | 409 | 同一決定已用其他申辦或項目記錄 |

## 第一輪退修對照（F1–F4）

獨審 `6cc87a1cc39165c59887ae0301370acf47818f25` 退回 4 項。新案例先放進該版的獨立匯出目錄執行，確認因缺陷失敗，再於修正版執行。測試名稱省略 `test_`。

| 退修項目 | 修正位置與做法 | `6cc87a1c` 的結果 | 修正版的證據 |
| --- | --- | --- | --- |
| F1 未核對的新版仍可完成公司承接 | [repository.py](../../../apps/api/src/modules/customer_identity_application/repository.py) `StoreState.kyc_status`：M03 的決定原樣保存；客戶最新收件未核對時，對外的 KYC 條件一律是 `refresh_required`。M01 申辦、M02 投影與 360 標示共用同一判斷，`service.py` `_following_check` 在條件改變時更新申辦版本並發事件 | 先改版、後核准：公司承接成功，契約成立。先核准、後改版：核對新版後仍不能恢復 | `c_n01_only_the_checked_latest_version_reaches_company_acceptance`（兩種順序，走完正式 seed 命令至承接）、`c_n01_every_unchecked_receipt_holds_an_application_in_progress`（同步失敗、雜湊不符、更正未結、已核對版本再提更正、主檔合併）；PG `an_accepted_version_is_final_and_only_the_checked_one_lets_an_approval_count` |
| F2 同步調查跨版後卡死 | `service.py` `_hand_over_investigation`：新版到達時，舊調查以 `superseded` 結束、不作結論；新版仍有同步問題時，自動以新事件與檔案接續一筆 | 調查停在舊版，新版沒有可執行的操作 | `b_e02_an_investigation_continues_on_the_version_that_replaced_it`（同步失敗→缺檔、缺檔→缺檔，走到更正要求）、`b_e01_an_investigation_ends_when_the_customer_reopens_the_registration`；PG `an_investigation_is_handed_over_to_the_next_version`；畫面 9 |
| F3 雜湊不符時指示矛盾、按鈕無作用 | `service.py` `_in_question` 為唯一判斷，缺檔、雜湊與大小不符在確認源檔損壞前都不得索件。`LegendFlowRegistrationReceipt.tsx` `sourceIssue` 採同一規則；沒有更正抽屜時，`RegistrationReview.tsx` 停用「帶入更正要求」並說明原因 | 更正要求回 202 並通知客戶；按鈕可按但沒有反應 | `b_n01_a_copy_that_differs_is_investigated_before_the_customer_is_asked`（三種不符）；畫面 6、7、8、10 |
| F4 同版結論三處不一致 | **已核對的版本不能撤回**，命令、操作清單與唯一索引一致。事後疑點改提更正要求，申辦隨即暫停承接。取消申辦後的處理見 N2 | 核對後仍可記錄不接受（201） | `a_n01_a_person_concludes_on_the_version_they_read`、`a_n01_later_doubt_about_a_checked_version_becomes_a_correction`；PG 同 F1；畫面 1 |

UC-01-C 的案例改用可讀、雜湊相符但答案互相矛盾的原件。

產品碼的修正在 `88545501`（F1、F2 及 F3、F4 的命令判斷）與 `315c0dab`（契約、畫面、資料表提案與回歸案例）。各項可單獨執行，環境變數同[驗證](#驗證)：

```bash
M01=tests/modules/customer_identity_application
python -m pytest -q -p no:cacheprovider $M01 -k "c_n01_only_the_checked or c_n01_every_unchecked or an_accepted_version_is_final"          # F1
python -m pytest -q -p no:cacheprovider $M01 -k "an_investigation_continues or an_investigation_ends or an_investigation_is_handed_over"  # F2
python -m pytest -q -p no:cacheprovider $M01 -k "b_n01_a_copy_that_differs"                                                             # F3
python -m pytest -q -p no:cacheprovider $M01 -k "a_person_concludes or later_doubt or an_accepted_version_is_final"                     # F4
```

同一組案例分別在兩版執行：

| 項目 | `6cc87a1c` 的產品碼 | `ac4a5e36` |
| --- | --- | --- |
| F1 | 4 案失敗：公司承接沒有被擋、KYC 條件仍為 `approved` | 4 案通過 |
| F2 | 4 案失敗：舊調查仍為 `open`，新版沒有接續 | 4 案通過 |
| F3 | 3 案失敗：查明前仍列出 `request_legendflow_correction` | 3 案通過 |
| F4 | 3 案失敗：2 案顯示核對後仍可另作結論；PG 案與 F1 共用，先停在 F1 的斷言 | 3 案通過 |
| 畫面 15 案 | 7 案失敗（1、6 至 10、14），8 案通過 | 15 案通過 |

失敗都出自上述行為，沒有環境或 fixture 錯誤，也沒有略過。本節的畫面編號是當輪編號；之後新增畫面 13、14，原 13 至 15 順延為 15 至 17。

### UX4 案例隨 F3 改變

[test_ux_v4_profile.py](../../../qa/test_ux_v4_profile.py) 的 `legendflow_registration_replay_distinguishes_all_exception_states_and_returns_correction_without_overwriting_original_answers` 原本對雜湊不符的收件直接索件，預期 202。這正是 F3 退回的行為：雜湊不符可能只是同步問題，查明前不應要客戶重送。`ac4a5e36` 只改這一案：

1. 直接索件必須回 409 `source_check_required`，且沒有新增更正要求、工作或通知。
2. 經正式 HTTP 入口轉同步調查，由 `platform-admin` 確認源檔損壞。
3. 再索件回 202，之後的原有斷言全部保留。`If-Match` 改用當時讀回的 ETag，不再寫死版本。

同一檔案在修正前的 `1bb6dafa` 是 12 過 1 敗（`assert 409 == 202`），在 `ac4a5e36` 是 13 過。

## 差異表

「原狀」以本卡開工時的 `origin/dev`（已合併 UX4-PROFILE）為準。測試省略 `test_`，未註明者在 [test_ux5_profile_subflow_behavior.py](test_ux5_profile_subflow_behavior.py)；「畫面 n」指 [profile-review.test.mjs](../../../apps/admin/tests/profile-review.test.mjs) 的第 n 案。歷輪紀錄保留當時編號，以下差異表使用本輪編號。

### UC-01 步驟與例外

| 項目 | 原狀 | 本卡結果 | 證據 |
| --- | --- | --- | --- |
| A 1 收件去重 | 需修改 | 同事件同版本一次，分列來源與接收時間。先連結再送件也核對帳號所屬主檔與聲明的客戶編號 | `a_n01_one_complete_submission_becomes_one_checked_receipt`、`d_n01_successful_link_records_contacts_*`、`d_n01_staff_link_and_receipt_*` |
| A 2 機械檢核 | 已符合 | 驗證清單、來源、問卷與授權 | `a_n01_one_complete_submission_becomes_one_checked_receipt` |
| A 3 指定人員完成核對 | 缺（G1） | 結論綁定收件版本，保存審查人、時間與檢核規則版本 | `a_n01_a_person_concludes_on_the_version_they_read`、畫面 1、2 |
| A 4 保存有效 Profile | 缺（G2） | 360 的投資 Profile 列出收件、版本與核對狀態 | `a_n01_the_customer_profile_cites_the_checked_version` |
| A-E01 同事件不同內容 | 需修改（G3） | 被拒內容保留一份並綁定所牴觸的版本。牴觸最新版才暫停核對，可驗證新版到達後恢復 | `a_e01_the_conflict_is_kept_until_a_verifiable_version_arrives`、`a_e01_a_reused_command_key_does_not_hide_the_conflict`、N3 案例 |
| A-E02 核對中收到新版 | 需修改（G4、G5） | 舊版送出回 412，意見留作草稿；新舊逐題比較；進行中申辦在新版核對前不能承接，與 KYC 決定的先後無關 | `a_e02_*` 四案、`c_n01_only_the_checked_latest_version_*`、畫面 3 |
| B 1 查來源證據 | 已符合 | 不變 | `b_n01_a_missing_copy_is_repaired_at_the_source_without_asking_the_customer` |
| B 2 轉同步調查 | 缺（G6） | 從原收件轉同步調查，保留技術工作識別 | `b_n01_a_missing_copy_is_investigated_without_asking_the_customer`、畫面 5 |
| B 3 查修 | 缺（G6） | 附原事件與檔案識別交平台管理員，不含客戶答案 | `b_n01_technical_staff_never_receive_the_answers` |
| B 4 重新驗證後回原位 | 需修改（G7） | 同一版本重新檢核版本、雜湊與大小，相符才解除 | `b_n01_the_same_version_is_checked_again_after_the_repair` |
| B-E01 來源待查 | 需修改（G8、G9） | 查明前不得向客戶索件，含雜湊與大小不符 | `b_e01_*` 四案、畫面 6 至 8 |
| B-E02 源檔損壞 | 需修改（G10） | 與本地缺檔分開；確認損壞後才可要求更正。結論只適用實際查驗的版本，新版自動接續調查；原檔重送相符即可核對 | `b_e02_*` 四案、畫面 9 |
| C 1 標記原答案疑點 | 需修改（G12） | 有逐題格式的原件，伺服器只接受原件內的項目 | `c_n01_only_an_item_of_the_original_answers_can_be_selected`、畫面 11 |
| C 2 補充說明及預覽 | 需修改 | 對客要求與內部意見隔離，沿用未結要求 | `c_e01_the_original_request_can_be_supplemented`、畫面 11 |
| C 3 送出並等待 | 需修改 | 只確認一次，取消不送出，失聯後查原要求 | 畫面 11 至 16 |
| C 4 重審新版 | 已符合 | 比較受影響的原件與答案 | `c_n01_one_request_covers_the_case_until_a_corrected_version_is_verified` |
| C 5 結案或說明不接受 | 缺（G11） | 接受新版時結案；不接受須指定項目與理由，要求維持未結 | `c_n01_accepting_the_corrected_version_closes_the_request` |
| C-E01 只回覆訊息 | 缺（G13、G14） | 列出要求後的客服案件，可在原要求補充說明 | `c_e01_*` 四案、畫面 11 |
| C-E02 取消本次申辦 | 需修改（G15、G16） | 沒有其他進行中申辦時停止更正；未釐清的疑點仍阻擋新承接，直到新版完成核對；取消原因與對客回覆可查 | `c_e02_*`、畫面 17、18 |
| D 1 提示 | 需修改 | 先收件或先連結都比對目標及第三人聯絡資料。待釐清帳號獨立建檔，原收件不外露。成功連結的線索供後續比對 | `d_n01_a_shared_contact_*`、`d_n01_staff_link_and_receipt_*`、`d_n01_successful_link_records_*`、PG `staff_link_shared_contact_*` |
| D 2 身分比對 | 需修改 | 註冊、連結與重新驗證單一帳號的紀錄均不得作合併依據 | `d_e01_every_proposal_and_review_rejects_account_proofs`、畫面 20、21 |
| D 3 提交判定依據 | 需修改（G20） | 聯絡相同或連結衝突均須由核准人以外的人員補入獨立依據。舊混合提案可在原案單獨補送合格依據 | `d_e01_an_approval_needs_identity_evidence`、`d_e01_asking_for_evidence_*`、`d_e01_legacy_mixed_proposal_*`、畫面 20、26 |
| D 4 獨立覆核 | 需修改（G17、G22） | 補入依據的人也不能核准；每人的理由與依據留存可查；列出契約、款項、權益、申辦與授權影響 | `d_n01_the_person_who_added_evidence_cannot_approve_the_pair`、`d_e02_the_review_shows_what_the_merge_affects`、`d_n01_every_reason_stays_readable_*` |
| D 5 關聯後回原核對 | 需修改（G18、G24） | 異人核准後新收件及同客戶重送歸保留客戶，兩邊契約都看得到，舊編號與原件不改寫 | `d_n01_later_submissions_reach_the_surviving_customer`、`d_n01_staff_link_and_receipt_*`、`d_e02_the_merged_contract_stays_visible_on_the_surviving_customer` |
| D-E01 身分待釐清 | 需修改（G21） | 連結衝突 409，無案留一筆，既有案含退回補件都沿用。360 顯示待釐清，操作清單與正式命令一致停止新申辦和核對。補合格依據後交異人決定 | `d_n01_a_link_conflict_*`、`d_e01_the_identity_waits_*`、`d_e01_linking_a_sign_up_proof_*`、畫面 20 至 22 |
| D-E02 契約或資金矛盾 | 已符合（DEV-13） | 不變，影響表標示原因並停用核准 | `d_e02_unassigned_contracts_stop_the_merge` |

### 畫面狀態

| 畫面與專屬狀態 | 原狀 | 本卡結果 |
| --- | --- | --- |
| S00.2 多契約並行 | 已符合 | 每列可依角色開啟原契約 |
| S00.2 限制處理中 | 需修改（原誤判為已符合） | 原本只看客戶主檔狀態，而沒有任何流程會寫入該狀態。現在由申辦的權責單位結論帶出中性提示 |
| S00.2 身份疑似重複 | 缺 | `identity_review.pending` 與新申辦權限一致。單純同聯絡資料不停止原客戶，明示衝突會停止被要求連結的客戶。營運與主管可由 360 直接開案，其他角色不顯示案號。畫面 20 至 22 |
| S00.2 資料過期 | 需修改 | 標示逾覆核日的結論；網站最新資料未核對時，標示不可用於新承接 |
| S01.1 可核對 | 缺 | 逐題原答案、附件、授權、意見及操作列。身分待釐清時不提供完成核對，正式命令也阻擋。畫面 1、2，`d_n01_staff_link_and_receipt_*` |
| S01.1 無待核對項目 | 需修改 | 完成後離開我的工作，清單可切換已完成 |
| S01.1 文件不可讀 | 需修改 | 區分本地缺檔、校驗不符與源檔損壞，索件前須先查明 |
| S01.1 資料版本已更新 | 需修改 | 保留未送出的意見，逐題列出差異 |
| S01.1 權限不足 | 已符合 | 無權角色看不到原答案，操作旁說明條件 |
| S01.2 待送出 | 需修改 | 對客內容與內部註記分開，註記不送出 |
| S01.2 已有未結要求 | 需修改 | 可補充原要求；前一則通知未確認時不可再送 |
| S01.2 客戶回傳新版 | 需修改 | 同 S01.1 的逐題比較 |
| S01.2 身分仍無法確定 | 缺 | 顯示聯絡線索、帳號連結衝突或舊混合提案的補件說明。依據不足停用核准，退回後顯示「身分待釐清」。承辦可單獨補入獨立依據，提出人不能自核。畫面 20 至 22、26 |
| S01.2 通知結果待查 | 已符合 | 不變 |

三個畫面沿用 UX5-FOUNDATION 的 `StatePanel`、`confirmImpact` 與草稿保存。逐題原答案只在按下「開始核對」後讀取，並另留查閱稽核。

## 契約與資料

相對 `11b71a98`，#623 保留先前 `Customer360.specialist_handling` 中性布林欄位和產生器、OpenAPI、fixtures 增量。Q1、Q2 沿用既有 HTTP 與事件契約。只在 M01 SQL 提案的 `registration-review.sql` 新增 `customer.merge_link_hold`。以租戶及案件為鍵，參照同租戶案件及行為人，強制 RLS、只追加，隨原案結論解除阻擋。既有環境須由 steward 核對增量後再部署。M01 本地 `IdentityProviderPort.is_account_proof(tenant_id, asset_id)` 須能離線辨識單一帳號的驗證紀錄，含重新驗證與已失效者。正式主機不接受缺少此能力的介面，合成實作僅供測試。以下列出包含已合併前置工作的累計差異。

- **新增五個 M01 操作**，已同步產生 OpenAPI、操作目錄、schema 索引、mock、RBAC 與 UAT 對照。收件清單由提案轉為正式契約。既有收件詳情的欄位不變。
- **事件**：`customer.profile_updated` 的欄位代碼新增 `website_registration`。M03、M04 目前會忽略此代碼。
- **資料表**：[registration-review.sql](../../../database/proposals/ux-v5/profile/registration-review.sql) 新增七張表與欄位，只提案、未編 migration 號。結論、重新檢核、衝突、承接退回與合併判定理由只能追加。
- **M02 承接條件**：合成環境的投影採用 `StoreState.kyc_status`，與 M01 申辦回應相同。客戶從未由網站送件，或申辦已結束，都不受影響。
- **同步調查**：狀態新增 `superseded`，表示新版到達而未作結論。
- **核對進度**：`review_state` 新增 `doubt_unresolved`，只有契約營運會在清單看到；其他角色顯示 `recheck_required`。工作區新增 `doubts` 與 `company_returns`，提供給可作結論的角色。
- **合併案詳情**新增 `statements`；衝突的 `kept_version` 可為空，表示所指版本從未保存。

## 驗證

以下至「採用的假設」前為前輪交審紀錄。本輪執行結果見文首。

下表是 `c75331db27cdb905ca6d7379186b173d4b6b8516` 的本機完整回歸結果，已合併 `origin/dev` 的 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`（其後僅本文件更新為交審版，無產品碼、契約或測試變更）。環境為 Python 3.12.3、Node v22.23.5，合成資料，未啟動開發伺服器或瀏覽器。

接手核對：確認無其他工作區或現役 worker 持有 `claude2/ux5-profile`，本機 `c75331db` 為 `origin/claude2/ux5-profile`（`9aab55b1`）與 `origin/dev`（`63967ad1`）之共同後代，完整保留原作者 Claude2 歷史；未修改任何 UX5-SUBSCRIPTION 持有之 M01 接線／測試或共用契約檔。`3217a3f8` 已補齊 `Customer360.specialist_handling` 並同步 `api/openapi.yaml`、`mocks/fixtures.json`，唯讀產生器一致性比對無差異。

```bash
# 1. 唯讀公開庫檢查、契約產生器一致性與靜態驗證（前兩項於 git archive HEAD 暫存副本執行）
python3 -B scripts/check_public_repository.py
python3 -B api/build_contracts.py
diff -ru "$TMP_EXPORT/api" api && diff -ru "$TMP_EXPORT/events" events && diff -ru "$TMP_EXPORT/mocks/fixtures.json" mocks/fixtures.json
python3 -B scripts/validate_docs.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_sql.py
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 python3 -m longhao_platform.main --check
git diff --check origin/dev..HEAD

# 2. pytest 回歸
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -p no:cacheprovider -rs -rx tests/modules/customer_identity_application
python3 -m pytest -q -p no:cacheprovider -rs -rx tests/modules/aml_cft
python3 -m pytest -q -p no:cacheprovider -rs -rx qa/test_ux_v5_profile.py qa/test_ux_v4_profile.py qa/test_ux_v4_aml.py
python3 -m pytest -q -p no:cacheprovider -rs -rx qa

# 3. TypeScript 與 Node 測試（未設 GITHUB_ACTIONS 或 PROFILE_SCREENSHOTS）
npm run typecheck --prefix apps/admin
npm run build --prefix apps/admin
node --test apps/admin/tests/profile-review.test.mjs
node --test tests/modules/customer_identity_application/ux5-*.test.mjs
node --test apps/admin/tests/profile-layout.test.mjs
```

| 檢查／範圍 | 退出碼 | 通過 | 失敗 | 略過 | 預期失敗 | 備註 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `check_public_repository.py`（乾淨匯出） | 0 | 2489 檔 | 0 | 0 | 0 | 針對性公開庫檢查；工作樹未追蹤的 `apps/admin/node_modules` symlink 不在匯出與 commit 內 |
| `api/build_contracts.py` 一致性比對 | 0 | 529 schemas / 258 paths / 281 ops / 74 events / 281 fixtures | 0 | 0 | 0 | `api/`、`events/`、`mocks/fixtures.json` 與產生結果完全一致 |
| `validate_docs.py` | 0 | 14 模組 / 281 ops / 241 驗收案例 / 182 trace rows | 0 | 0 | 0 | — |
| `validate_contracts.py` | 0 | 513 正例 / 533 負例 | 0 | 0 | 0 | — |
| `validate_sql.py` | 0 | 14 檔 / 2819 語句 | 0 | 0 | 0 | 僅語法檢查，不含執行期與 RLS |
| `longhao_platform.main --check` | 0 | 14/14 模組載入 | 0 | 0 | 0 | `release_gate_passed: true`（synthetic） |
| `git diff --check origin/dev..HEAD` | 0 | 通過 | 0 | 0 | 0 | — |
| M01 模組全套，含 PostgreSQL | 0 | 304 | 0 | 0 | 0 | 含 `test_ux5_postgres_repository.py`；971.34s（1 warning） |
| M04 AML 模組全套 | 0 | 201 | 0 | 0 | 0 | 909.09s（1 warning） |
| `qa` 目標組合（v5 profile、v4 profile、v4 AML） | 0 | 22 | 0 | 0 | 0 | 含原失敗案例 `one_registration_from_transfer_problem_to_checked_profile`；84.18s |
| `qa` 全套 | 0 | 451 | 0 | 0 | 0 | 3008.17s（1 warning） |
| `npm run typecheck --prefix apps/admin` | 0 | 通過 | 0 | 0 | 0 | `tsc -b` |
| `npm run build --prefix apps/admin` | 0 | 通過 | 0 | 0 | 0 | `tsc -b && vite build`（3.99s） |
| `apps/admin/tests/profile-review.test.mjs` | 0 | 23 | 0 | 0 | 0 | 含 F1、F2 與本人驗證依據畫面回歸 |
| `tests/modules/customer_identity_application/ux5-*.test.mjs` | 0 | 81 | 0 | 0 | 0 | — |
| `apps/admin/tests/profile-layout.test.mjs` | 0 | 0 | 0 | 1 | 0 | `SKIP: needs hosted Chrome`（本 VM 禁開瀏覽器，未執行） |

先前 `d255d794` 的唯一契約缺口（`Customer360.specialist_handling`）已於 `3217a3f8` 補齊並在本輪通過全部驗證。上述完整輸出保存於執行環境暫存紀錄 `/tmp/ux5-profile-verify/{01-parity-and-validators,02-pytest-suites,05-ts-and-node}.log`。本輪交審時 `origin/dev` 已另有無重疊提交（`befc8d46` `AGENTS.md`、`45780a12` `UX4-UAT-DEV-8` 工具與 `project/deliverables.json`），候選維持以 `63967ad1` 為同步基準，待獨審與 hosted CI 結果。

## §0.7 交接證據對照

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| F1：S00.2 限制處理中 | `repository.py` `StoreState.specialist_handling`、`service.py` `get_customer_360`、`Customer360.tsx`、`api/build_contracts.py`、`api/openapi.yaml`、`mocks/fixtures.json`（`3217a3f8`） | `8bc15462` 無此欄位與提示 → `c75331db` 後端與畫面僅回中性布林旗標，不含敏感案情，契約一致 | M01 304/0/0、AML 201/0/0、`qa` 451/0/0、`profile-review.test.mjs` 23/0/0、`api/build_contracts.py` 一致（皆 exit 0，SHA `c75331db`） | 真實 1440×900 Edge 收證待新產品合併後由 UX5-PROFILE-DEV-14 重跑 |
| F2：送出更正要求多跳草稿詢問、取消零寫入與草稿保留 | `LegendFlowRegistrationReceipt.tsx` `CorrectionForm.submit`、`RegistrationReview.tsx` `keep`、`viewState.ts` `KeepOpinion` | `8bc15462` 跳兩次視窗且按取消仍送出 → 影響確認恰好一次且不含內部註記；取消 0 寫入且草稿不變；被拒／失聯／未知保留勾選 | `profile-review.test.mjs` 23/0/0（exit 0，SHA `c75331db`）；詳見「合併後驗收退修對照（F1–F3）」 | 共用 `useDraft` 未改；真實 Edge 互動待 DEV-14 重跑 |
| F3：S01.2 重複身分判定抽屜捲動與按鈕間距 | `styles.css` `.m01-drawer[open]`（`grid-auto-rows: max-content`）與 `.m01-panel > .work-actions ~ .work-actions`、`apps/admin/tests/profile-layout.test.mjs` | `8bc15462` Edge 截圖影響清單被壓扁且兩按鈕相疊 → CSS 已改並新增 Chrome 版面檢查 | 本機 `profile-layout.test.mjs` 0 通過 / 0 失敗 / 1 略過（exit 0，`needs hosted Chrome`，SHA `c75331db`） | **未驗**：本 VM 禁開瀏覽器，須由 hosted CI Chrome 與合併後 DEV-14 Windows Edge 截圖確認 |
| 本人驗證依據修正 | `domain.py` `MergeCase.identity_evidence_required`、`repository.py` `StoreState.sign_up_proofs`、`service.py` `propose_customer_merge` / `decide_customer_merge`、`MergeReview.tsx` | `504b497e` 補件後誤將註冊證明當本人依據 → 僅採人員 `proposal` 紀錄，註冊證明回 `422 sign_up_proof_not_evidence`，同人自核回 `403` | M01 304/0/0（含 PG）、`qa` 目標 22/0/0、`profile-review.test.mjs` 23/0/0（皆 exit 0，SHA `c75331db`） | 合格驗證文件清單待法遵核定；跨檔案系統歸屬仍待核對 |
| UC-01-A～D 差異表、N1–N4／N5 與第一輪 F1–F4、最新已核對版本承接界線、機械檢核與必要審查界線 | 本文件既有「第一輪／第二輪退修對照」「承接退回更正入口」「差異表」；未改 SUBSCRIPTION 持有切面 | 舊版多項退修均已保留回歸，未核對新版／雜湊不符／未結疑點均擋承接，現行必要人工審查保留 | M01 304/0/0、AML 201/0/0、`qa` 451/0/0、M01 Node 81/0/0、`typecheck` / `build` exit 0（SHA `c75331db`） | 完全例外審查未核定，不可視為免除；M02 承接退回接線由 UX5-SUBSCRIPTION 處理 |
| `operational_acceptance_sha` | 不適用（驗收登錄鍵） | 未登錄 | 未呼叫 `record-acceptance` | **缺件**：待新候選獨審、CI 及合併後，以實際 merge SHA 驗收再登錄 |
| `ux_v5_acceptance_report` | 不適用（驗收登錄鍵） | 未登錄 | 未呼叫 `record-acceptance` | **缺件**：待 DEV-14 工具完成後以新產品合併 SHA 重收 14 項瀏覽器證據並彙整同版回歸；產品與工具版本分記；舊 `8bc15462` 12/1/1 收據不得沿用 |

## 採用的假設

以下規格未定，採較保守的做法，請審查：

- **核對結論由 `cms_operator` 或 `kyc_reviewer` 作成。** 這不取代 M03 的 KYC 決定。是否須第二人覆核，畫面標示待核定。
- **「本人驗證依據」** 指系統提示以外、由覆核人以外的人員補入的證據編號。註冊、連結與重新驗證單一帳號的紀錄均不算。其他檔案系統只確認存在，不判斷它屬於哪位客戶，由覆核人核對。哪些文件合格待法遵核定。
- **無聯絡重合時的員工連結尚待具名決議。** 合成環境假設已有可比對的聯絡資料且全部無重合時允許直接連結。正式 `M01Host.allow_unmatched_staff_link` 預設關閉，未核定前走待覆核。缺少可比對資料時也走待覆核。本人登入僅能對本人主檔操作，不能移用其他主檔已綁帳號。
- **首次送件也須核對。** 進行中的申辦只要客戶有網站收件，最新版未核對就不能承接，不限於改版。
- **權責單位已回覆但不是核准，就顯示限制處理中。** 包含待處理、拒絕與逾期，申辦撤回或被拒絕後不再顯示。尚未回覆時不顯示。這是審查人依設計與現有契約採用的假設，畫面不說明原因。
- **核對新版後恢復適用既有 KYC 決定。** M01 只解除自己的暫停，不代替 M03 重評；M03 要求更新時仍須重做。改版後是否一律重做 KYC 待法遵核定，完成核對的確認視窗已寫明此影響。
- **已核對的版本不能撤回。** 若制度要求可撤回，須另定撤回人員與影響範圍。
- **承接退回時沒有可核對的網站收件**，仍保留疑點，客戶在網站送件並完成核對後才恢復承接。
- **原件沒有逐題格式時**，伺服器無法核對更正項目，仍會接受。逐題格式沿用 KYC 的 `QuestionAnswer`，LegendFlow 實際格式待確認。
- 已核對後收到同版不同內容，是否停止承接仍待具名業務決議。本輪不另訂規則。
- 期限、通知文案與網站連結仍未核定，畫面不填示例值。

## 未驗與限制

| 項目 | 狀態 |
| --- | --- |
| 1440×900 實際版面 | 本輪代管 Chrome 跑次與結果見 [PR #623](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/623)，本機 jsdom 只驗互動。合併後以新版產品及 DEV-14 工具重收 14 項 Windows 瀏覽器證據，F1 用正式 AML 篩檢回呼準備合成資料 |
| 正式環境的 M02 承接條件 | repo 尚無正式的 KYC 條件來源。接上時須採用 M01 申辦回應的 `kyc_status`。資料表欄位只保存 M03 的決定，直接讀取會漏掉未核對的收件 |
| 承接退回的 M02 接線 | 基準版已有 M02 內部呼叫與合成組裝，見「承接退回更正入口」。正式環境部署另驗 |
| M03 自動建立重審案 | 未做。需在 `workers/tasks/kyc_suitability/consumer.py` 的 `_RISK_RELEVANT_FIELDS` 加入 `website_registration`，不在本卡範圍 |
| 逐項歸屬決定 | 仍由契約與財務人員以既有命令處理，沒有新增歸屬命令 |
| 客戶訊息對應哪一筆要求 | M13 沒有這個關聯，畫面列出要求之後的客服案件並註明 |
| 建立具體需求 | 只連到既有的客服與業務入口，該兩處表單尚不能帶入客戶 |
| 真實 LegendFlow、正式身分與物件儲存 | 未連線，全部為合成資料 |
