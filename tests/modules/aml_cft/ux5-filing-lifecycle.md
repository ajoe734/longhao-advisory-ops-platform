# UX5-AML-DEV-3　受限申報版本核決與原回執恢復

接回 [UX5-AML 工作包](../../../project/ux-v5-workpackets/UX5-AML.md) 的 W04、UC-17-C-N01／E01／E02，以及 W05 的「申報不解除限制」。本卡限 M04 服務命令和合成通路。原卡狀態、候選及 `operational_acceptance_sha`、`ux_v5_acceptance_report` 仍由原流程管理。

## 版本與變更位置

- 指定工作樹分支 `codex/ux5-aml-dev-3`。執行 `git fetch origin`，起點 HEAD、origin/dev 及遠端 dev 均為 `c80cd53d85c7afd5c504877590446c9b415e410b`，已含 #159、#171。初始無此分支的遠端 head、PR、候選或退修。
- 實作與測試固定在 `aedbe91eb9537b5fc447a601bbaaa6f3de61be51`。之後僅補資料提案與本文件。最終候選完整 SHA 記於本卡 handoff 的 `candidate_sha` 及 PR 本文，需與遠端及 PR head 相同。可用 `git diff --exit-code aedbe91eb9537b5fc447a601bbaaa6f3de61be51 HEAD -- apps/api/src/modules/aml_cft tests/modules/aml_cft/test_ux5_filing_lifecycle.py` 比對實跑版。
- [service.py](../../../apps/api/src/modules/aml_cft/service.py) 的 `AmlCftService.command_aml_filing` 是唯一新命令。沿用 `_authorize_staff`、`_stored_case`、`_cas`、`_run_command`、`_audit`、`_emit`。專用查詢 `get_aml_filing` 讀歷次受限原稿、決定、意圖及回執並留稽核。既有 `get_aml_case`、內稽案件調閱、一般狀態、clearance 不增加申報資料。
- [domain.py](../../../apps/api/src/modules/aml_cft/domain.py) 的 `FilingDocument / FilingDecision / FilingIntent / FilingReceipt / FilingRevision` 為不可變紀錄。[filing.py](../../../apps/api/src/modules/aml_cft/filing.py) 的 `advance` 處理版次與核決，`contact_provider` 只允許初次提交或查原。[repository.py](../../../apps/api/src/modules/aml_cft/repository.py) 在既有 `StoreState` 保存案件版本鏈和通路回執唯一索引。
- [ports.py](../../../apps/api/src/modules/aml_cft/ports.py) 增加 `FilingProviderPort.submit / lookup`、`EvidencePort.restricted_sha256`。現有 `plugin.register` 和測試 fixture 仍可不傳 `filing_provider`。測試版只注入合成通路，缺通路時新提交 503，真通路未開放。
- [專項測試](test_ux5_filing_lifecycle.py) 用既有 `m04` fixture、篩檢與命中回呼建立合成案件。只在通路邊界用 `SyntheticChannel`，儲存故障在原 `_emit` 寫完後注入。[持久化提案](../../../database/proposals/ux-v5/aml/filing-lifecycle-contract.md) 交 data steward，未改核心 migration。

## 模組內接線

身分來源為受信 `ActorContext`，正式入口需由 `plugin._context_resolver` 每次重新取得有效員工與租戶。參考既有 `add_aml_case_action` 承辦及 `decide_aml_case` 主管分工，以下只用於合成驗證。沒有新設正式申報權限或代替公司核准。命令參數為 context、案件 ID、本文、`expected_version`、`idempotency_key` 和可選 correlation ID。

| 動作 | 本文及限制 | 寫入後 |
| --- | --- | --- |
| `draft` | aml_officer 傳逐字 `content`、有序 `restricted_evidence_ids`，逐一核對本案及全文摘要 | 新版 draft，先前決定留在原版 |
| `approve / return` | aml_supervisor 傳 `revision`、`document_sha256`、`reason`，排除案件承辦與歷次建稿人 | approved 產生 `approval_sha256`，returned 保留理由並等新稿 |
| `submit` | aml_officer 傳 `revision`、`approval_sha256`，重核文件、案件版本及全文證據。禁止自帶回執或替換本文 | 先提交本地意圖，再出站一次。pending 回 202，只有核對成功的原回執可得 accepted 或 correction_required |
| 原命令恢復 | 同租戶、原提交人仍具權、原鍵、原 If-Match、原本文。原版與通路鎖定，已回存直接回讀，待查只做 lookup | 查無或不符維持 pending。回執另一次原子提交，推進當下案件版，不覆寫歷史動作 |
| `correct` | aml_officer 指定有回執的最新 `correction_of`，附異動後全文及證據 | 建關聯新稿，重核再送。舊稿、舊決定、舊回執均可回讀 |

每次業務寫入同交易新增一筆成功 audit、一筆 `aml.case_changed` v1、冪等收據並推進案件版本。原命令同鍵異文 409。權限、歸屬、CAS 或業務拒絕另留一筆中性拒絕稽核，無業務寫入。純格式錯誤在進交易前拒絕。查詢另記稽核，無 outbox。無狀態改變的同鍵重播不重複副作用。提交意圖的原始 202 與回執交易分開保存，同鍵重播以該版實存回執為準。

## 重現與執行紀錄

Python 3.12.3，pytest 9.2.0，倉庫根目錄執行。表內 T、R 均用下列命令。括號中的舊版結果屬缺口重現，與最終通過數分列。

```bash
# T
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_filing_lifecycle.py
# R
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short qa/test_ux_v4_aml.py tests/modules/aml_cft --ignore=tests/modules/aml_cft/test_ux5_filing_lifecycle.py
```

| 執行版本 | 命令及結果 | 核對內容 |
| --- | --- | --- |
| 基準 c80cd53d，測試存於 `1fec0238d8016bd60d63732ea9f6630367a34ef3` | T，exit 1，實跑 1，失敗 1，略過 0 | 歷史 action、audit、outbox 各加一，clearance 未變。隨後呼叫正式 service 時發生 AttributeError，缺少 command_aml_filing |
| `f44bed00d6128dd28e91493bd3d4c2aac1a8a2bc` | T，exit 0，1 通過，略過 0 | 同一重現可建第 1 版，無回執 |
| `0b62c80b797a5f2b011b105066d7e50eff645b91` → `59126338ab0c0d25163c8b07555776841d96a1ab` | T 加 `-k events_keep`，exit 1 → 0，兩次各實跑 1，略過 0，另有 16 未選取 | owner 加強事件測試後發現回存時原提交 ID 進入事件冪等鍵。改用分域摘要後，整個 envelope 無該 ID |
| `aedbe91eb9537b5fc447a601bbaaa6f3de61be51` | T，exit 0，22 通過，失敗 0，略過 0。R，exit 0，66 通過，失敗 0，略過 0 | 合計實跑 88。R 有 1 則 Starlette TestClient 使用 httpx 的棄用警告 |
| `d1bc195fe92ea0b0ab71889cf3df7fef18cde5f0` | `python3 scripts/validate_contracts.py`、`python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py` 均 exit 0 | 240 operations、406 schemas、64 event contracts，文件追溯與公開倉庫定向檢查通過 |

## 逐項驗證與未驗界線

下列測試名稱省去 `test_`。除特別註明均為 T 於 aedbe91 的服務測試。計數起點為命中建案後。每一筆寫入的 audit、outbox 及受理數由 `Scenario.check / deny` 或個案快照逐項比對。僅合成 provider 及同一 repository 內重建服務。

| 驗收／觸發 | 依據及案例 | 實際結果及限制 |
| --- | --- | --- |
| 歷史引用隔離 | `add_aml_case_action`、`historical_reference_is_only_a_case_action`、`no_channel_cannot_submit_or_use_legacy_success` | 未設定通路時受理 0。舊 action 只新增歷史，不能令原核准跨案件版有效 |
| 精確文件、異人核決、退回重核 | `advance`、`exact_document_separate_reviewer_and_no_implicit_clearance`、`review_return_revision_cas_and_same_key_changed_body` | 自核 403，缺版本 428、舊版 412、錯版／未核准／同鍵異文 409。退回至第三版重核後累計 8 寫入、7 拒絕、1 受理 |
| 證據與內容變更 | `_evidence`、`full_asset_drift_and_non_case_references`、`caller_cannot_supply_authority_receipt_or_replacement_text` | 同租戶非本案、預覽前 4000 字相同但全文改變、缺摘要與偽造欄位皆阻擋，0 受理 |
| 失聯、重建及查原 | `contact_provider`、`lost_response_unknown_restart_and_only_original_lookup`、`unknown_before_acceptance_and_changed_channel_do_not_resubmit` | 受理後失聯，含歷史引用共 5 寫入、6 拒絕、3 查原、1 受理、1 回執。受理前失聯亦不重送，換通路不查錯件 |
| 無權威回執 | `mismatched_or_unknown_proof_never_settles` 共 6 例 | 租戶、通路、提交識別、核准摘要、空白收件識別、未知結果。每例維持 3 寫入、1 受理、0 回執，查回正確原件才多 1 寫入 |
| 補正鏈與重複回執 | `_draft`、`correction_reapproval_original_history_and_duplicate_receipt` | 原報、補正與補正編修共 3 版。冒用同通路原回執 409，最後 9 寫入、5 拒絕、2 受理、2 回執。重播原命令仍得原回執 |
| 跨租戶、撤權 | `_authorize_staff`、`_stored_case`、`authorization_precedes_replay_read_and_lookup` 共 2 例 | pending 和 accepted 各 13 次拒絕，無受限資料、無額外受理與查原。恢復原權後各自可查原或回讀 |
| 交易回滾及並行 | `_run_command`、`transaction_failure_before_dispatch_or_after_acceptance` 共 2 例、`simultaneous_original_and_lookup_commit_only_one_receipt` | 意圖回滾只留前 2 寫入、0 受理。回執回滾只留前 3 寫入、1 受理。復原及並行各收斂至 4 寫入、1 受理、1 回執。PG 鎖與程序重啟仍待驗 |
| 不解除限制、不擴散 | `_filing_outcome`、`filing_does_not_release_denied_relationship_or_legal_hold`、`events_keep_existing_schema_and_restricted_material_private` | 4 筆案件事件逐筆驗 schema，無 clearance 事件，拒絕往來、保全與原有 pending 各自保留 |
| 獨審及完整 CI | 本卡 Claude、PR head 與 candidate lifecycle | 本文件未記獨審通過、CI 通過或合併。以同一 SHA 的獨立結論及 GitHub bus 為準 |

## 留給原卡及 steward

正式 HTTP、OpenAPI、角色／申報資格、逐次重新授權與正式證據存取、PG、真通路驗簽／人工收件證明及 BIZ-AML-01 皆未接通。既有 `/aml/cases/:id` 的 `AmlWorkbench`、`EvidenceSelection` 僅供原案件工作。[S17.3](../../../docs/ux-v5/text/S17_3.txt) 的核決、待回執、補正、留存、後續監測與受限結案仍待接線。未啟動伺服器、瀏覽器或 Compose。無畫面截圖、真實申報或完整流程驗收。本 PR 不結束 UX5-AML 或 #4。
