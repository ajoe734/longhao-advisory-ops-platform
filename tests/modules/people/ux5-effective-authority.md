# UX5-PEOPLE-DEV-2 人員資格到期與離職生效的職權一致性

**開發證據**　同一個合成登入身分在到期前一微秒可操作，抵達生效時點即失去受影響的簽署、代理或待辦權限。已核准的接手人須使用自己的憑證。查原以當前職務與原業務歸屬另行判斷。下列反例均由 Codex 自測發現，尚無 Claude2 的候選退修或核准。

## 範圍和接回點

- 母卡 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 的 W01、W03、W04 及 W02 研究迴避。由 `/admin/access` 的 PeopleWorkbench 接回 S19.1、S19.2、S19.3、S21.1。採 [UC-19](../../../docs/ux-v5/text/UC_19.txt) A/B/C 和 [UC-21](../../../docs/ux-v5/text/UC_21.txt) A/B 的生效時間、資格、代理、衝突與工作交接條件。未改母卡、原候選或前次[命令恢復](ux5-command-recovery.md)。
- 分支 `codex/ux5-people-dev-2`，原分支點 `b0916bc4386994337d701b884f18cc14f3e58913`，含指定的 `d195250229c5bb19ce0239b116cdea733fce9624`。在 `f65f87907b256f68bb1786e8d30e095d2aec6d32` 合入 FOUNDATION 後，與 dev 的共同基底為 `8c74b3067b5c540a00cef2fcd553ef8e6147e3b6`。本輪 fetch 的 dev `0bd333a797af16e0d19bd1d9b5d450f64a239d4f` 另有稽核與還原演練，未改本卡八個檔案。
- 產品與測試 head 為 `61edef576e336322599589faf1e893fed8037e82`。後續僅整理本檔。最終完整候選 SHA 見本卡 handoff 的 `CANDIDATE_SHA` 與 PR head，須獨立核對。
- 改動為 `apps/api/src/modules/people/{inputs,integration,policy,service}.py`、`apps/api/src/modules/recovery/{service,sources}.py`、[正式入口測試](test_ux5_effective_authority.py)與本檔。未改 M07、FOUNDATION、共用契約、現場角色或外部系統。人資異動與研究待辦仍用原 ETag、冪等鍵及錯誤格式。查原維持原 `kind`、`query_original`、`handoff` 與 `actor_role`。
- 正式 PostgreSQL 仍為[提案](../../../database/proposals/ux-v4/people/README.md)，未執行 migration。合成 SQLite 由 `SQLitePeopleRepository.command` 在同一交易保存投影和不可改命令證據。`Change.approval_order` 只加入投影 JSON，歷史列預設 0，`Change.project` 不輸出此欄位。舊資料若同刻且沒有順序證據，不推定原授權早於代理。
- 基準覆蓋逐項核對 [qa/test_ux_v4_people.py](../../../qa/test_ux_v4_people.py)。任職與覆核分離、跨租戶、待核、週期複核、重啟與合成示範已有測試。回呼過期案原測到期後一秒，未核對原身分在精確邊界的角色。衝突迴避與改派原測合法接手，範圍代理原測拒絕擴大、跨報告送簽及撤權後的 signing_denial。這次另測相同身分、相同時間、已指派的待辦、跨資源寫入及確切的原鍵重播。

## 逐項證據

以原合成 issuer、PlatformRuntime、FastAPI TestClient、M07 合成報告、People 提案與獨立核准建立資料。People.clock 與 M07 的時鐘同步到終點前 1 微秒及終點，沒有等待真實時間。僅供應商、身分、憑證與證據為合成，讀取中離職一例在真正的研究佇列讀完後推進時鐘。no_business_change 比對拒絕前後的租戶投影、People 命令筆數、M07 版本、簽署請求、簽章、冪等、outbox 與供應商工作階段，另查驗無已驗簽及發布事件。查原另以 `no_recovery_change` 比對原案版本與歷史、成功稽核、outbox 及儲存層回執鍵。測試在真正的 M07 讀取後、合成供應商回應時或儲存層取回執前推進時鐘，保留原授權、讀取與重播邏輯。讀取與拒絕稽核可保留，歷史回執外洩即使未新增業務資料也算失敗。

| 驗收與觸發 | 依據及修正位置 | 舊版實際行為 → 修正版結果 | 指令與未驗項 |
| --- | --- | --- | --- |
| 資格、課程、定期複核任一到期 | policy.StaffState.effective_roles、service._role_state、_qualification_denial、inputs.parse_details 共用簽署角色與合成課程設定 | 基底三例仍有 analyst_signer。f80d426 到期前可選派、迴避，到期只留 analyst，失去待辦及候選資格，拒絕寫入。只補該項後恢復。330c116 明傳版本可得原拒絕碼 | A、B、F。HTTP 見 G。人資原始職務在尚無任何核驗資料時仍保留目錄顯示，不發給登入身分 |
| 臨時權限及代理範圍 | _can_delegate 同時供核准與生效重查，_covers 比對用途、分類與特定報告。_authority_denial、_can_recuse 用於待辦和操作 | 基底跨報告迴避實收 200 並升版。f80d426 跨案、全域或超過原授權 1 微秒的代理核准均 409，跨案迴避 403，原案可迴避。等期或代理先到期、原人離職／撤權／訓練到期、代理資格到期六例均停止舊待辦，主管仍可核對原承辦 | A、B。原授權僅採直接職務或直接授權 |
| 撤權再授與同時核准 | _can_delegate、_role_state、decide_change 以核准順序區分同刻事件 | 基底再授使舊代理復活。f80d426 分時再授已拒絕。同刻先提新授權、後核代理、撤權、再核新授權，7fc9c11 又見原代理恢復。ca73a85 同刻再授僅恢復本人，新代理須另核 | A、C。正式資料轉換未驗 |
| 離職立即生效，工作交接分軸 | access_principal、_staff_roles、list_work、change_work、_signing_denial | 基底即有合法交接正例。到點原身分停用、清空職權，舊 HTTP 讀寫及送簽 403。授權接手人保留原歷史，不能用原憑證，只能用本人憑證建立合成 pending 請求 | A、B。無真實簽章或發布 |
| 主管離職後仍持有先前解析的身分，或讀取研究待辦期間到點 | People 讀取時、回執前及交易內重查當前職務 | 7fc9c11 舊身分可重取回執，b89e591 讀取期間到點後仍改派 200。227d5d0 兩例均 403，投影與回執不變 | C、D。外部 IdP 撤銷仍由母卡驗收 |
| 雙報告中僅 A 到期，B 仍有效 | change_work 先查 A 的權限，SQLitePeopleRepository.command 找到原鍵時會略過 apply | 基底仍回 A 的迴避回執 200。f80d426 到期前同鍵可查，到期後 403，清單只剩 B，仍可迴避 B | A、D、F。M07 原鍵另列 |
| 同條件重取 A 的簽署回執 | M07 的 _context_resolver → PeopleAuthenticator.authenticate → access_principal。request_analyst_signature 先查原鍵再進 eligibility | 406b714 及 1e122d5 到期後仍回 202。ac6bf12 僅從 POST /api/v1/report-versions/{id}/signature 正規化 UUID。到期前原鍵回 202，到期後標準、大寫、無連字號三種寫法均 403，B 保持有效 | E、F、G。非該路徑不套用，錯誤 UUID 仍由 M07 回 422 |
| 資格缺漏或到期的拒絕碼 | M07 第 525 行先檢查角色。People 驗證入口先按當下生效條件給出具體原因 | f80d426 及 330c116 回 403 forbidden，QA 第 203、331、346 行共五敗。ac6bf12 保留原 `PEOPLE_*` 拒絕碼。仍由 M07 核對指定憑證、衝突、改派及回呼 | B、F、G。未核發替代的登入角色 |
| 調職後原簽署人缺新複核 | qa/test_ux_v4_recovery.py 第 420–425 行，PeopleService.recovery_access、RecoveryWorkbench._authorize、_action_target、RecoverySources.read、lookup | 330c116 他人原案清單實收 403。ef0e6ab 在任原簽署人可查本人原案，缺複核仍不可新送簽。其他簽署人清單 200 空陣列，明細及動作 404，退款 403 | H。授權限定查原，無真實供應商操作 |
| 查原時到達職務或範圍邊界 | _handle_command 在供應商查詢後重新核對原人、報告版本、查詢鍵與職務。_original 在 M07 讀前、讀後重判 | A 到期而 B 仍有效，A 查原與原鍵 404，B 可處理。撤權、離職或轉唯讀，操作及原鍵 403。只有訓練到期，原簽署人仍能查原，送簽 403。c5c0683 在 M07 讀取中離職仍回 200，fc3aafa 改為 403 | H、I。拒絕無新查原紀錄 |
| 等候儲存層回執時離職 | SQLitePeopleRepository.command 與 InMemoryAtomicStore.execute 命中舊鍵會跳過處理函式。PeopleService._command 及 RecoveryWorkbench.act 在拿到重播結果後再驗權 | 41c4926 兩例均回 200。9397f9a 生效前同鍵可讀，生效後兩例均 403，不含 history 或 timeline | J。以時鐘模擬等待，沒有對資料庫做壓力測試 |
| 未受影響的兼任職務 | _role_state 保留驗證器原有其他職務，僅避免把暫時簽署權當作原職 | 8c74b30 AML 兼任案例通過。fc3aafa、41c4926 誤取目錄交集，核決前顯示 in_progress。61edef5 恢復 ready_for_decision，自行處理後仍須他人核決 | K。未改 AML、身分設定或 FOUNDATION 測試 |

## 重現方式及結果

工作樹根目錄，Python 3.12.3、pytest 9.2.0、Node 22.23.5。下表 T 代表 `tests/modules/people/test_ux5_effective_authority.py`，Q 代表 `qa/test_ux_v4_people.py`。Python 測試使用 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -ra --tb=short`，B 使用 `-rs`。A、G–I、K 的舊版對照採 git archive，其他以表列 Git 版本執行。pytest 有既存 Starlette TestClient / httpx 棄用警告。

| 編號 | 版本與測試參數 | 實際結果 |
| --- | --- | --- |
| A | 將基底模組及 f80d426 的 T 置於獨立暫存目錄，命令如下 | 退出 1，12 敗、1 過。通過的是離職交接正例 |
| B | `f80d42682dcf237019338c28288e946178a76b58`，`tests/modules/people qa/test_ux_v4_people.py` | 退出 1，22 過、5 敗。T 13 過，前卡 HTTP 2 過，Q 7 過、5 敗 |
| C | `7fc9c11706ae5212ccf61d43497d39ab454104b8`，T `-k 'one_clock_tick or departing_supervisor'`。其後 `ca73a85d3cf7f22647a821602683856ba7edda55`，T Q `-k 'one_clock_tick or regrant or scoped_delegation or full_runtime_restart'` | 前者退出 1，2 敗。後者退出 0，4 過。主管另見 D |
| D | `b89e5913c338dab822587e766c6e9b2c4f71bf3c`，T `-k departure_during_research_read`。其後 `227d5d0db655647b3db37e7f990bac108d931c46`，`tests/modules/people -k 'departing_supervisor or departure_during or command_recovery or unrelated_live_grant'` | 前者退出 1，1 敗。後者退出 0，5 過 |
| E | `406b7141c3230a600d8ddadbf4b8b8cff85ab231`，T `-k signature_receipt_visible` | 退出 1，1 敗。已到期的簽署回執仍回 202 |
| F | `330c11642109694c133b81afd304ce9281e3fd91`，T `-k 'existing_identity or expired_receipt_visible'` | 退出 0，4 過，含明傳版本的服務層測試，未證明 M07 HTTP 已接入 |
| G | `1e122d5646df11576a37a05ace68849278e909b0`，T `-k 'only_the_signature_post or signature_receipt_visible'`。接入版本 `ac6bf12e488b8e9f17541b4b07acf4f24195b961` | 舊版退出 1，2 敗。未傳入版本，A 原鍵仍回 202。後續 fc3aafa 的 T、Q 全過 |
| H | ac6bf12，T `-k 'original_signer_can or (signature_recovery and scope_expiry)'`。修正版本 `ef0e6aba1eb1f51a6e014e523217be07bd3d7fea` | 舊版退出 1，2 敗。轉任者清單 403，範圍到期仍回 200。後續 fc3aafa 通過 |
| I | `c5c0683b997defde2b81c7d49b07ada58724cb40`，T `-k original_signer_can`。修正版本 `fc3aafa3f30d0afe319fbb97d0b0c8df44cd1a25` | 舊版退出 1，1 敗。M07 讀取原物件期間離職仍回 200。fc3aafa 通過 |
| J | `41c4926056ad3053e95f977c410e42d4d7a82fe5` → `9397f9a49dc9994bcf5607f554cef0b7a7d8f516`，T `-k waiting_for_command_receipt` | 退出 1，2 敗 → 退出 0，2 過。兩次原鍵都由正式儲存層回傳 replayed |
| K | `qa/test_ux_v5_foundation.py::test_aml_work_tracks_case_actions_and_grants`。按 A 的方式以 8c74b30 的模組搭配該節點，另以 41c4926 執行同一節點。61edef5 執行該節點加 T `-k 'aml_work_tracks or unrelated_live_grant or original_signer_can'` | 8c74b30 退出 0，1 過。41c4926 退出 1，1 敗。61edef5 退出 0，4 過，涵蓋跨案及查原 |

重現 A 時不改動工作樹的已追蹤檔案。

```bash
mkdir -p .artifacts
probe=$(mktemp -d .artifacts/ux5-old-XXXXXX)
git archive b0916bc4386994337d701b884f18cc14f3e58913 apps/api/src/modules | tar -x -C "$probe"
git show f80d42682dcf237019338c28288e946178a76b58:tests/modules/people/test_ux5_effective_authority.py > "$probe/test_ux5_effective_authority.py"
PYTHONPATH="$probe/apps/api/src:.:apps/api/src" python3 -m pytest -q -ra "$probe/test_ux5_effective_authority.py" --tb=short
```

### 既有回歸與環境

- f80d426 執行 `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false --prefer-offline`，退出 0。接著 `npm run build --prefix apps/admin` 退出 0，有主程式大於 500 kB 警告。
- f80d426 和 330c116 均執行 `node --test --test-reporter=spec tests/modules/people/ux5-command-recovery.test.mjs`，各退出 0，28 過、0 跳過。jsdom 掛載 App 並替換 fetch，未啟動伺服器。
- 330c116 執行 `PYTHONPATH=.:apps/api/src python3 scripts/validate_contracts.py`，退出 0，240 個操作、406 個 schema、64 個事件契約。另執行 `python3 scripts/check_public_repository.py` 退出 0。兩者僅為各自範圍內的檢查。
- 資格對照、必要課程及時數、週期、衝突處置與代理制度仍為合成政策 TBD。未執行正式 PG、實機或瀏覽器、真實 IdP、外部撤權、正式簽署或發布。完整人員流程及實機驗收留在母卡。Claude2 同版獨審、完整 hosted CI、合併均待辦。

### 330c116 整組重跑（修正前）

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -ra --tb=short tests/modules/people
PYTHONPATH=.:apps/api/src python3 -m pytest -q -ra --tb=short qa/test_ux_v4_people.py \
  qa/test_ux_v4_recovery.py::test_member_signature_rechecks_binding_grants_and_transfer \
  qa/test_ux_v4_recovery.py::test_signature_transfer_takes_effect_during_lookup \
  qa/test_ux_v4_recovery.py::test_recovery_rechecks_original_permission_after_transfer
```

1. 退出 1，18 過、1 敗、0 跳過。新測試 16 過、簽署回執跨案 1 敗。前卡 HTTP 2 過。
2. 退出 1，11 過、6 敗、0 跳過。People 7 過、拒絕碼 5 敗。查原 4 過、調職後查原 1 敗。合計 29 過、7 敗。這一版未交審。

以 A 的基底模組對照六個既有失敗案例。以下指令在 `b0916bc4386994337d701b884f18cc14f3e58913` 的模組上退出 0，6 過、0 跳過，確認這六例由本分支修改引起。

```bash
PYTHONPATH="$probe/apps/api/src:.:apps/api/src" python3 -m pytest -q -ra --tb=short \
  qa/test_ux_v4_people.py::test_periodic_review_expiry_cas_and_idempotent_replies \
  qa/test_ux_v4_people.py::test_m07_baseline_role_needs_all_three_approved_people_records \
  qa/test_ux_v4_people.py::test_eligibility_expires_between_real_signature_request_and_callback \
  qa/test_ux_v4_recovery.py::test_member_signature_rechecks_binding_grants_and_transfer
```

另於 f80d426 跑上述整組第二個命令中的三個 recovery 節點，加上 `qa/test_ux_v5_foundation.py::test_staff_home_and_authoritative_read_boundaries qa/test_ux_v4_shell.py::test_normal_empty_response_and_unauthorized_staff_boundary qa/test_synthetic_identities.py`，退出 1，29 過、同一調職查原 1 敗、0 跳過。未改這些入口或測試。

### 簽署、查原與回執反例 G–I

以各版的正式模組及當版測試覆核原始失敗。測試使用現有工作樹的共用平台與 QA helper，這些路徑與三個版本相同。

```bash
set -o pipefail
for rev in 1e122d5 ac6bf12 c5c0683; do
  probe=$(mktemp -d .artifacts/ux5-check-XXXXXX)
  git archive "$rev" apps/api/src/modules tests/modules/people/test_ux5_effective_authority.py | tar -x -C "$probe" || exit 2
  case "$rev" in
    1e122d5) cases="only_the_signature_post or signature_receipt_visible" ;;
    ac6bf12) cases="original_signer_can or (signature_recovery and scope_expiry)" ;;
    c5c0683) cases="original_signer_can" ;;
  esac
  echo "$rev $cases"
  PYTHONPATH="$probe/apps/api/src:.:apps/api/src" python3 -m pytest -q -ra --tb=short "$probe/tests/modules/people/test_ux5_effective_authority.py" -k "$cases"
  echo "$rev exit=$?"
done
```

`RecoveryAccess` 只供查原使用。登入職權仍須具備有效資格、課程和複核。在任原簽署人僅可依原職與有效報告範圍查本人的原交易。M07 仍須核對歸屬、會員授權與原報告。查原命令內部用的 `signature_recovery_owner` 只在驗明原案後交給這筆命令，不寫回身分目錄、登入角色或 API。Analytics 使用原有讀取方式，不取得這項能力。

### 修正過程的整組結果

於 fc3aafa 啟動下列三組獨立 pytest，在後續修正前已載入原程式與原測試。每組 0 跳過。

| 參數 | 退出碼 | 結果 |
| --- | --- | --- |
| `tests/modules/people qa/test_ux_v4_people.py` | 0 | 38 過，含當時的 T 24 例、原命令恢復 2 例與 Q 12 例 |
| `tests/modules/recovery qa/test_ux_v4_recovery.py` | 0 | 19 過 |
| `qa/test_ux_v5_foundation.py qa/test_ux_v4_shell.py qa/test_synthetic_identities.py` | 1 | 55 過、1 敗。失敗為 K，未改原案例 |

重跑前端時，工作樹原有的 `apps/admin/node_modules` 連結缺 jsdom。使用 fc3aafa 的獨立檔案副本安裝及測試，沒有更動共用套件。安裝、建置、People 與 Recovery 各退出 0。建置有主程式大於 500 kB 警告。People 28 過、Recovery 18 過，均 0 跳過。從 fc3aafa 到 61edef5 的前端與兩份測試差異為空。jsdom 測試掛載真實 App，替換 fetch，未啟動伺服器。

```bash
set -eo pipefail
mkdir -p .artifacts
checkdir=$(mktemp -d .artifacts/ux5-admin-XXXXXX)
echo "$checkdir"
git archive fc3aafa apps/admin tests/modules/{people,recovery}/ux5-command-recovery.test.mjs | tar -x -C "$checkdir"
cd "$checkdir"
npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false --prefer-offline
npm run build --prefix apps/admin
for module in people recovery; do
  node --test --test-reporter=spec tests/modules/$module/ux5-command-recovery.test.mjs
done
```

## 交審版本回歸

產品和測試均取自 `61edef576e336322599589faf1e893fed8037e82`。以下每列使用上文的 pytest 指令前綴，分開執行，計數不含修正前或窄測的重複案例。

| pytest 參數 | 退出碼 | 通過 | 失敗 | 跳過 |
| --- | --- | --- | --- | --- |
| `tests/modules/people qa/test_ux_v4_people.py` | 0 | 40 | 0 | 0 |
| `tests/modules/recovery qa/test_ux_v4_recovery.py` | 0 | 19 | 0 | 0 |
| `qa/test_ux_v5_foundation.py qa/test_ux_v4_shell.py qa/test_synthetic_identities.py` | 0 | 56 | 0 | 0 |
| `tests/modules/report_signature` | 0 | 56 | 0 | 0 |
| `qa/test_ux_v4_member_research.py qa/test_ux_v4_research.py qa/test_ux_v4_service.py qa/test_ux_v4_analytics.py::test_unknown_repeated_lookup_counts_one_episode qa/test_ux_v4_analytics.py::test_recovery_callback_is_required_for_unknown_duration` | 0 | 17 | 0 | 0 |

- 五組共 188 過。People 一組涵蓋本卡 26 例、原命令恢復 2 例與 Q 12 例。先前將最後兩列合成一個 pytest 命令時，M07 的三個檔案匯入到 QA 的同名 `conftest.py`，收集階段退出 2。隨後依 CI 模組隔離方式分開實跑，結果列於表中。
- 以上述前端指令將 `git archive` 的版本替換為 `61edef5` 重跑。安裝、建置、兩組 jsdom 均退出 0，28 + 18 過，0 敗，0 跳過，仍有套件棄用與主程式大小警告。
- `PYTHONPATH=.:apps/api/src python3 scripts/validate_contracts.py` 退出 0，14 模組、240 操作、406 schemas、64 事件契約、447 正例及 475 反例。`python3 scripts/check_public_repository.py` 退出 0，檢查 1466 檔。補記證據的 `fbe2a004edd812cf41b2c3f65ec8c18708dd413b` 執行 `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py` 和 `git diff --check 8c74b30...HEAD` 均退出 0。

本卡的本機驗證止於上述合成環境。資格、訓練時數及週期等制度仍待核定。Claude2 獨審、完整 hosted CI 與合併由同版候選流程記錄。外部 IdP、正式資料庫、實機瀏覽器、人員全流程及跨系統撤權證據接回 UX5-PEOPLE。
