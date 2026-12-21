# UX5-PEOPLE-DEV-9｜本人指定版本簽署資格驗證

[UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) W01，接回 [UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md) W03–W05。依 [PR #323 的 BUS-20-03](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/correction-plan.json) 與同版 supervisor-handoff、e2e-acceptance 複核。首輪交審，Codex 實作，Antigravity 獨審。保留母卡與原候選。

## 範圍與版本

- 指定隔離分支 `codex/ux5-people-dev-9`，起點為 DEV-8 / #351 `d0fbb4aeed51b87c3357f54eef3190107aad83c9`。無既有遠端任務分支、PR 或交審候選。執行 `git fetch origin --quiet`、`git merge --ff-only origin/dev` 後實際 base 為 `2418d977bd9a697f5e13ebbe690171310aa4c205`，增量僅 #353。未動既存的 admin 依賴連結。
- A `7119ba33b504be9f23c6e8794d03dc3f1ec8aa4c` 只加最小測試。B `363cc2caa55fc8e8e5e72e51f6a98608f48403ed` 為首次查詢實作。C `e0b4e32d44484c47ff18ae351ed184a119b3abcf` 增加拒絕及恢復測試。
- D `4d05e8e5dbe541c191625b5df5a20a5eb46d68d2` 加入查驗中失效反例。E `d43cdea28dd2eba14c8844cced566b63325bbab6` 重驗指定憑證、報告與資格。F `5629403fb36590d745170315c099835e091402df` 為本輪產品與測試定版，包含登錄回覆不完整、身分與來源被取代案例。G `e7227557f6bbd829531136d3ed27a66e6842aa03` 補[取用方式與契約提案](../../../database/proposals/ux-v5/people/signing-qualification-contract.md)。其後只補證據。完整候選 SHA 見 PR head 及本卡 handoff，另記 review、CI head / checkout、merge 及實際驗收 SHA。
- 修改面為 [http.py](../../../apps/api/src/modules/people/http.py) 的 `list_people_work_items`、[inputs.py](../../../apps/api/src/modules/people/inputs.py) 的 `work_query`、[service.py](../../../apps/api/src/modules/people/service.py) 的 `list_work`、`_signing_check`、`_signing_qualification`、`_qualification_denial`、[policy.py](../../../apps/api/src/modules/people/policy.py) 的 `ResearchQueue`、`ResearchWork`、`StaffState`、`SigningCheck` 與 [integration.py](../../../apps/api/src/modules/people/integration.py) 的 `SyntheticResearchQueue`。另有[實測](test_ux5_signing_qualification.py)、本紀錄與提案，共 8 檔。
- 保留無參數 `GET /api/v1/people/work-items`、`_work_view`、Shell 工作來源、PeopleWorkbench、改派與迴避回執。僅加 `?report_version_id=UUID` 模式。指派 `revision`、報告版號、M07 CAS `version` 及資格期限分開。參照 [0001_domains.sql](../../../database/migrations/0001_domains.sql#L1423) 與 [People 提案](../../../database/proposals/ux-v4/people/001_people_projection.sql)。只讀，沒有資料表、migration、回填、事件或生產設定變更。

## 交付判準與反例

以下測試名均在本卡的 [HTTP 測試檔](test_ux5_signing_qualification.py)，省略 `test_` 前綴。使用 `TestClient(create_app(runtime))`、[原 People fixture](../../../qa/test_ux_v4_people.py)、M05→M07 正式路由、SQLite People journal 和記憶體 M07。以合成身分、證據、假憑證登錄與簽章 provider 測試。會員測試沿 [原研究流程](../../../qa/test_ux_v4_research.py) 停在第一次 POST 前，撤銷個案授權後仍實送拒絕請求。時鐘、登錄故障與外部來源事件可控，未替換授權、HTTP handler 或儲存邏輯。

| 觸發及接回 | 權威與修正 | 實際結果及原件 |
| --- | --- | --- |
| BUS-20-03、UC-19-A-N01，本人查兩份中的一份 | `work_query` 與 `list_work` 分流，`_signing_check` 核定本人。A 只有清單與政策，指定參數被忽略。 | B、F 的 `only_own_verified_credential_for_the_requested_version` 取得該人、該版、CAS、憑證、用途／分類／資源。期限 5 日，工作 30 日。無指派歷史、其他版本或候選。原清單仍為 2 筆。 |
| UC-21-A，錯人、跨戶、未知、手填 | `PeopleAuthenticator`、`_staff_actor`、`_authority_denial`、M07 `_check_access`。只從已驗身分取人與租戶。 | `no_client_claims_other_people_or_tenant_lookup` 驗主管、人資、其他分析師、會員、服務身分與異租戶 403，無登入 401，租戶標頭 400，未知 404，重複或自填 422。新模式不退回整份清單。 |
| UC-19-A-E01、19-B，證明退回、重提、到期 | HR operator 提案，HR supervisor 異人核定。`_role_state` 取已生效證據。 | `unverified_returned_and_expired_require_new_evidence` 待核、退回、缺訓練、缺複核與三項精確到期均核對查詢和 M07 403。補正後重查，原退回含證據、決定仍完整。 |
| 登錄不符、故障及恢復 | `StaffState.valid_credentials` 取候選，再走 M07 同一 `qualifications.verify`。 | `registry_rejection_outage_and_recovery_do_not_create_a_session` 他人、錯用途、過期均阻擋，對照 M07 403。多證僅帶合格一張，登錄 2 小時早於核准 10 日。中斷 503、復原後重查成功。殘缺回覆或錯綁人／證清資料。 |
| 查驗中訓練到期 | D 在登錄回覆跨過到期點，仍回 200 且 qualified 為真。E 改於正向結果前再取 M07 及 People 當下判定，帶入確切 credential ID。 | E、F 的 `expiry_during_registry_lookup_clears_the_preview` 在到期前一微秒有效，到點查詢與 POST 同為 403，無舊憑證。 |
| UC-19-C、21-B，衝突、迴避、改派、撤權、離職 | `_signing_denial` 沿用標的、迴避、指派、原授權人與本人範圍。法遵獨立核准解除。 | `conflict_recusal_and_reassignment_never_lend_a_signature` 申報及迴避只回 work_restricted，M07 各拒 403。歷史保留 assign→recuse→assign。接手人不能用前人憑證，僅本人憑證形成 pending。`other_report_revocation_departure_and_active_reassignment` 跨版、改派他人、原授權被撤和離職均失效，歷史仍可由研究主管核對。 |
| 會員專屬研究 | 合成 adapter 沿用 M07 送簽用的會員授權與來源核對。 | `private_version_requires_the_live_m07_member_signing_grant` 取消該人對該會員 portfolio 的授權後 GET 與 POST 皆 404，恢復後同版重查。 |
| 已閱後狀態變化、原件重播 | [M07](../../../apps/api/src/modules/report_signature/service.py) 的 `request_analyst_signature`、`_idempotency_lookup`、`_signing_denial`、`_verify_qualification` 保留當下重驗。 | `pending_original_replays_once_and_stale_preview_cannot_start_another_session` 兩次 GET 無寫入。舊 CAS 412、錯包 409、同版 202。原鍵原本文取同收據，pending 禁再發起，另鍵舊版 412，僅一筆 session 及一筆 request。 |
| 逾期工作與舊來源 | `SyntheticResearchQueue._work` 取目前版本與 superseded 狀態。 | `work_deadline_never_becomes_a_credential_expiry` 顯示 60 日憑證，工作第 30 日即停。此例只驗 GET，M07 `check_signable` 沒有直接比較報告截止日，提案已列差異。`superseded_candidate_invalidates_the_same_frozen_version` 經實際 M07 consumer 接收及去重合成事件，GET 清資料，POST 409。 |
| 未接線 | `build_people`、`people_router.configured` 維持關閉。 | `no_qualification_when_people_is_not_configured` 關閉合成接線仍為 503，沒有 production 啟用。 |

`no_business_change` 比較 People 投影與命令數、M07 版本、簽署請求、簽章、冪等、outbox、假 provider sessions，並確認無核驗及發布事件。M07 拒絕可保留稽核軌跡。查詢本身不發命令或拿冪等回執授權。

## 可重現命令與結果

工作樹根目錄，Python 3.12、pytest 9.2.0、Node 22.23.5。每行 pytest 參數接在下列前綴後，T 代入測試路徑。各批次有重複覆蓋，分開列計。Starlette 對 TestClient 使用 httpx 有棄用警告。

```sh
T=tests/modules/people/test_ux5_signing_qualification.py
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q --tb=short -rs "$T" --durations=5
```

| 版本 | pytest 參數 | 通過 / 失敗 / 略過 | 退出碼 |
| --- | --- | --- | --- |
| A → B | `"$T"` 最小測試 | 0 / 1 / 0 → 1 / 0 / 0 | 1 → 0 |
| B 載入 | `tests/modules/people --ignore="$T" qa/test_ux_v4_people.py --durations=5` | 90 / 0 / 0，1332.85 秒 | 0 |
| B 產品、C 測試前 7 例 | `"$T" --durations=5`，載入後才追加 3 例 | 7 / 0 / 0 | 0 |
| C | `"$T" -k 'private_version or work_deadline or not_configured'` | 3 / 0 / 0，未選 7 | 0 |
| D → E | `"$T" -k expiry_during` | 0 / 1 / 0 → 1 / 0 / 0，未選 10 | 1 → 0 |
| F | `"$T" --durations=5` | 12 / 0 / 0 | 0 |
| B、G 各一次 | `tests/modules/report_signature` | 每次 56 / 0 / 0 | 0 |
| G | `qa/test_ux_v4_recovery.py qa/test_ux_v4_member_research.py -k 'signature or signing'` | 9 / 0 / 0，未選 12 | 0 |
| G | `tests/modules/people/test_ux5_effective_authority.py::test_departure_precedes_handover_and_successor_uses_own_credential qa/test_ux_v4_people.py::test_trade_conflict_recusal_and_reassignment_change_actual_signer qa/test_ux_v4_people.py::test_eligibility_expires_between_real_signature_request_and_callback` | 5 / 0 / 0 | 0 |

- 90 例為既有 M11 與 QA，於 B 啟動，待該行程結束讀取結果。其後變動限新增查詢及其測試與文件，定版另跑 F、G 所列檢查。完整 90 例未於 F 重跑，同候選整套 CI 待收錄。
- C 執行 `(cd apps/admin && node_modules/.bin/vite build --configLoader runner)` 退出 0，235 模組，主 JS 1,043.56 kB，有 500 kB 提醒。`node --test --test-concurrency=1 --test-reporter=dot tests/modules/people/ux5-*.test.mjs` 退出 0，93 項通過，含 DEV-7 與 DEV-8。jsdom 與合成 fetch 限原 People 前端。後續未改前端。
- G 執行 `PYTHONPATH=.:apps/api/src python3 -B scripts/validate_contracts.py` 退出 0（240 操作、407 schemas、64 事件、447 正例、475 反例）。`PYTHONPATH=.:apps/api/src python3 -B -m longhao_platform.main --check` 退出 0（合成 14 模組載入，缺少及損壞各 0）。`git diff --check 2418d977 HEAD` 退出 0。共用契約檢查僅覆蓋既有規格，尚未收錄新模式。

- 證據提交 `db0795754f01902a95e6b80fafcc3e685e86d846` 執行 `python3 scripts/check_public_repository.py` 退出 0（1893 檔），兩份新增 Markdown 的本機連結與 `git diff --check 2418d977 HEAD` 皆通過。此後僅補本紀錄。

## 接回與未驗

- [#280 原診斷](../../diagnostics/ux5-sign-screen-preview.md) 原作者結果 6 敗、9 過、退出 1，未改診斷或共用畫面。六個反例仍待 RESEARCH 在 UI 接線同版重跑，分別為手填未核驗 ID、單改 CAS / ETag、單改正文摘要、單改整包摘要、單改必要覆核、整包連文案及受眾改版。另保留九項控制例。原 [SignScreen](../../../apps/admin/src/screens/research.tsx) 仍會依非空欄位推算資格及在送簽前重取最新版。由 W03–W05 串 [SignatureConfirmation](../../../apps/admin/src/features/report_signature/SignatureConfirmation.tsx) 的狀態、本人已閱快照、差異、取消、重讀確認與 [signatureRequestRecovery](../../../apps/admin/src/features/report_signature/signatureRequestRecovery.ts) 查原筆。六項不可因沒有 POST 就視為已驗過新版比較。
- [提案](../../../database/proposals/ux-v5/people/signing-qualification-contract.md) 列出 GET 參數、結果、阻擋原因、前端清除條件、封閉 schema 差異、M07 內部唯讀依賴及截止日差異。API steward 待同步 generator、OpenAPI、SDK、catalog 與 fixtures。未啟用 production。無真實申報、通知、簽章、付款或退款，未動外部專案。
- 未跑瀏覽器、產品伺服器、Compose、PG/RLS、正式 IdP、外部撤權與供應商。母卡保留 W01–W05、UC-19-A/B/C、21-A/B、S19.1–3、S21.1、S07.1–2、E2E-02/06/07、制度核定、簽驗後自動發布與可讀性、`operational_acceptance_sha` 與 `ux_v5_acceptance_report`。同候選 Antigravity 獨審、hosted CI、merge 及合併後驗收依原流程另記。
