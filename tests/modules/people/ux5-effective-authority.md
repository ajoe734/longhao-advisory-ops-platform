# UX5-PEOPLE-DEV-2 人員資格到期與離職生效的職權一致性

**尚未交審。** People 待辦驗證已有修正。簽署 HTTP 入口仍未傳入報告版本，另有調職後查原的相容性問題。下表保留反例和未驗項。這些是 Codex 的自測紀錄，尚無 Claude2 的候選退修或核准。

## 範圍和接回點

- 母卡 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 的 W01、W03、W04 及 W02 研究迴避。由 `/admin/access` 的 PeopleWorkbench 接回 S19.1、S19.2、S19.3、S21.1。採 [UC-19](../../../docs/ux-v5/text/UC_19.txt) A/B/C 和 [UC-21](../../../docs/ux-v5/text/UC_21.txt) A/B 的生效時間、資格、代理、衝突與工作交接條件。未改母卡、原候選或前次[命令恢復](ux5-command-recovery.md)。
- 分支 `codex/ux5-people-dev-2`，分支點 `b0916bc4386994337d701b884f18cc14f3e58913`。已確認含 `d195250229c5bb19ce0239b116cdea733fce9624`。後續 fetch 到 `8c74b3067b5c540a00cef2fcd553ef8e6147e3b6`，前進部分僅含後台共用元件、測試與設計契約，保留原分支歷史。下列產品與測試 head 為 `330c11642109694c133b81afd304ce9281e3fd91`。尚未鎖定候選。
- 改動為 `apps/api/src/modules/people/{inputs,policy,service}.py`、[正式入口測試](test_ux5_effective_authority.py)與本檔。未改 M07、FOUNDATION、共用契約、現場角色或外部系統。正式 PostgreSQL 仍為提案，未執行 migration。合成 SQLite 由 SQLitePeopleRepository.command 在同一交易保存投影和不可改命令證據。Change.approval_order 只加入投影 JSON，歷史列預設 0，Change.project 不輸出此欄位。舊資料若同刻且沒有順序證據，不推定原授權早於代理。
- 基準覆蓋逐項核對 [qa/test_ux_v4_people.py](../../../qa/test_ux_v4_people.py)。任職與覆核分離、跨租戶、待核、週期複核、重啟與合成示範已有測試。回呼過期案原測到期後一秒，未核對原身分在精確邊界的角色。衝突迴避與改派原測合法接手，範圍代理原測拒絕擴大、跨報告送簽及撤權後的 signing_denial。這次另測相同身分、相同時間、已指派的待辦、跨資源寫入及確切的原鍵重播。

## 逐項證據

以原合成 issuer、PlatformRuntime、FastAPI TestClient、M07 合成報告、People 提案與獨立核准建立資料。People.clock 與 M07 的時鐘同步到終點前 1 微秒及終點，沒有等待真實時間。僅供應商、身分、憑證與證據為合成，讀取中離職一例在真正的研究佇列讀完後推進時鐘。no_business_change 比對拒絕前後的租戶投影、People 命令筆數、M07 版本、簽署請求、簽章、冪等、outbox 與供應商工作階段，另查驗無已驗簽及發布事件。拒絕稽核可保留，歷史回執外洩即使未新增業務資料也算失敗。

| 驗收與觸發 | 依據及修正位置 | 舊版實際行為 → 修正版結果 | 指令與未驗項 |
| --- | --- | --- | --- |
| 資格、課程、定期複核任一到期 | policy.StaffState.effective_roles、service._role_state、_qualification_denial、inputs.parse_details 共用簽署角色與合成課程設定 | 基底三例仍有 analyst_signer。f80d426 到期前可選派、迴避，到期只留 analyst，失去待辦及候選資格，拒絕寫入。只補該項後恢復。330c116 明傳版本可得原拒絕碼 | A、B、F。HTTP 問題見下。人資原始職務在尚無任何核驗資料時仍保留目錄顯示，不發給登入身分 |
| 臨時權限及代理範圍 | _can_delegate 同時供核准與生效重查，_covers 比對用途、分類與特定報告。_authority_denial、_can_recuse 用於待辦和操作 | 基底跨報告迴避實收 200 並升版。f80d426 跨案、全域或超過原授權 1 微秒的代理核准均 409，跨案迴避 403，原案可迴避。等期或代理先到期、原人離職／撤權／訓練到期、代理資格到期六例均停止舊待辦，主管仍可核對原承辦 | A、B。原授權僅採直接職務或直接授權 |
| 撤權再授與同時核准 | _can_delegate、_role_state、decide_change 以核准順序區分同刻事件 | 基底再授使舊代理復活。f80d426 分時再授已拒絕。同刻先提新授權、後核代理、撤權、再核新授權，7fc9c11 又見原代理恢復。ca73a85 同刻再授僅恢復本人，新代理須另核 | A、C。正式資料轉換未驗 |
| 離職立即生效，工作交接分軸 | access_principal、_staff_roles、list_work、change_work、_signing_denial | 基底即有合法交接正例。到點原身分停用、清空職權，舊 HTTP 讀寫及送簽 403。授權接手人保留原歷史，不能用原憑證，只能用本人憑證建立合成 pending 請求 | A、B。無真實簽章或發布 |
| 主管離職後仍持有先前解析的身分，或讀取研究待辦期間到點 | People 讀取時、回執前及交易內重查當前職務 | 7fc9c11 舊身分可重取回執，b89e591 讀取期間到點後仍改派 200。227d5d0 兩例均 403，投影與回執不變 | C、D。外部 IdP 撤銷仍由母卡驗收 |
| 雙報告中僅 A 到期，B 仍有效 | change_work 先查 A 的權限，SQLitePeopleRepository.command 找到原鍵時會略過 apply | 基底仍回 A 的迴避回執 200。f80d426 到期前同鍵可查，到期後 403，清單只剩 B，仍可迴避 B | A、D、F。M07 原鍵另列 |
| **未解** 同條件重取 A 的簽署回執 | report_signature/plugin.py 的 _context_resolver → people/integration.py 的 PeopleAuthenticator.authenticate → report_signature/service.py 的 request_analyst_signature | 406b714 到期後仍回原 202。M07 在第 549 行先查原鍵，第 570 行才進 eligibility。330c116 的 access_principal 明傳 signing_resource 時拒絕 A、允許 B，正式入口仍只傳 principal | E、F。需 Supervisor 按 §0.7 增列 people/integration.py 的 authenticate，僅從簽署 POST 路徑傳入該報告版本 |
| **未解** 資格缺漏或到期的拒絕碼 | 同一入口，M07 第 525 行先檢查角色 | f80d426 角色已失效，HTTP 403 但收到 forbidden，原 PEOPLE_* 不再可達。發生在 qa/test_ux_v4_people.py 第 203 行三組、第 331、346 行 | B、F。不得為了回傳原因重新授予簽署職務 |
| **未解** 調職後簽署查原 | qa/test_ux_v4_recovery.py 第 420–425 行，recovery/service.py 的 _authorize 及查原後再次 access_principal | 只轉任 analyst_signer 但未具資格時，舊測試要求無權原案清單 200 空陣列，實收 403。後續原簽署人轉任、缺新複核時仍須查原的案例尚未到達 | 需協調查原與簽署職責的相容方式。未藉缺少資格仍核發通用角色解決 |

## 重現方式及結果

工作樹根目錄，Python 3.12.3、pytest 9.2.0、Node 22.23.5。下表 T 代表 `tests/modules/people/test_ux5_effective_authority.py`，Q 代表 `qa/test_ux_v4_people.py`。Python 測試使用 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -ra --tb=short`，B 使用 `-rs`。除了 A 以外均在表列 Git 版本執行。pytest 有既存 Starlette TestClient / httpx 棄用警告。

| 編號 | 版本與測試參數 | 實際結果 |
| --- | --- | --- |
| A | 將基底模組及 f80d426 的 T 置於獨立暫存目錄，命令如下 | 退出 1，12 敗、1 過。通過的是離職交接正例 |
| B | `f80d42682dcf237019338c28288e946178a76b58`，`tests/modules/people qa/test_ux_v4_people.py` | 退出 1，22 過、5 敗。T 13 過，前卡 HTTP 2 過，Q 7 過、5 敗 |
| C | `7fc9c11706ae5212ccf61d43497d39ab454104b8`，T `-k 'one_clock_tick or departing_supervisor'`。其後 `ca73a85d3cf7f22647a821602683856ba7edda55`，T Q `-k 'one_clock_tick or regrant or scoped_delegation or full_runtime_restart'` | 前者退出 1，2 敗。後者退出 0，4 過。主管另見 D |
| D | `b89e5913c338dab822587e766c6e9b2c4f71bf3c`，T `-k departure_during_research_read`。其後 `227d5d0db655647b3db37e7f990bac108d931c46`，`tests/modules/people -k 'departing_supervisor or departure_during or command_recovery or unrelated_live_grant'` | 前者退出 1，1 敗。後者退出 0，5 過 |
| E | `406b7141c3230a600d8ddadbf4b8b8cff85ab231`，T `-k signature_receipt_visible` | 退出 1，1 敗。已到期的簽署回執仍回 202 |
| F | `330c11642109694c133b81afd304ce9281e3fd91`，T `-k 'existing_identity or expired_receipt_visible'` | 退出 0，4 過，含明傳版本的服務層測試，未證明 M07 HTTP 已接入 |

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

### 330c116 整組重跑

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -ra --tb=short tests/modules/people
PYTHONPATH=.:apps/api/src python3 -m pytest -q -ra --tb=short qa/test_ux_v4_people.py \
  qa/test_ux_v4_recovery.py::test_member_signature_rechecks_binding_grants_and_transfer \
  qa/test_ux_v4_recovery.py::test_signature_transfer_takes_effect_during_lookup \
  qa/test_ux_v4_recovery.py::test_recovery_rechecks_original_permission_after_transfer
```

1. 退出 1，18 過、1 敗、0 跳過。新測試 16 過、簽署回執跨案 1 敗。前卡 HTTP 2 過。
2. 退出 1，11 過、6 敗、0 跳過。People 7 過、拒絕碼 5 敗。查原 4 過、調職後查原 1 敗。合計 29 過、7 敗，尚不可交審。

以 A 的基底模組對照六個既有失敗案例。以下指令在 `b0916bc4386994337d701b884f18cc14f3e58913` 的模組上退出 0，6 過、0 跳過，確認這六例由本分支修改引起。

```bash
PYTHONPATH="$probe/apps/api/src:.:apps/api/src" python3 -m pytest -q -ra --tb=short \
  qa/test_ux_v4_people.py::test_periodic_review_expiry_cas_and_idempotent_replies \
  qa/test_ux_v4_people.py::test_m07_baseline_role_needs_all_three_approved_people_records \
  qa/test_ux_v4_people.py::test_eligibility_expires_between_real_signature_request_and_callback \
  qa/test_ux_v4_recovery.py::test_member_signature_rechecks_binding_grants_and_transfer
```

另於 f80d426 跑上述整組第二個命令中的三個 recovery 節點，加上 `qa/test_ux_v5_foundation.py::test_staff_home_and_authoritative_read_boundaries qa/test_ux_v4_shell.py::test_normal_empty_response_and_unauthorized_staff_boundary qa/test_synthetic_identities.py`，退出 1，29 過、同一調職查原 1 敗、0 跳過。未改這些入口或測試。
