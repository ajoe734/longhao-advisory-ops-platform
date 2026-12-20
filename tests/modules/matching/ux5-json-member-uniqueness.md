# UX5-MATCH-DEV-8｜匹配命令拒絕重複 JSON 欄名

合併後將這份證據接回 [UX5-MATCH 差異表](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 W01 與 W05，涵蓋 UC-03-A 職員評估與會員選擇的命令及原請求重播。首輪開發，無前次退修。原卡、原候選與外部驗收保持原狀。

## 版本與重現

- `codex/ux5-match-dev-8` 從 `origin/dev` 的 `3c8380334ed236ac75047c9504110754021e7d6f` 開始。`git merge-base --is-ancestor` 確認含 [DEV-6](ux5-validity-snapshot.md) `aca12d3889ba69d48453782b4911bcf1af4f9fd4` 與 [DEV-7](ux5-idempotency-headers.md) `c3b875bfd4f5abeca00826557e67034f647bb051`，兩次均退出 0。
- A `022d137154ebee0f276949124563b0b29a32674a` 只加[原始 HTTP 專測](test_ux5_json_member_uniqueness.py)，保留基準的 `request.json()`。B `375864eb6cf3a59d90b1e71df3e78c7e1d4504f9` 只改 [matching/http.py](../../../apps/api/src/modules/matching/http.py)，以完全相同的 28 項測試比對。
- C `0efde55d15c3a4b698ad6b2554a594782bd30d9d` 只調整測試。24 個重複欄名請求按入口及有無回執共用四次應用初始化，每筆仍單獨檢查派送及全快照。另保留兩項非法本文與兩項合法控制，補未知欄位及一項授權與標頭順序測試，共 9 項。
- C 後僅新增本檔，形成 [PR #285](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/285) 首版 `1637cf26679daf21222324388023135a4492fed6`。下方保留這一版的兩輪 CI 結果，另列同步後的驗證。

## 實際路徑與變更

[OpenAPI](../../../api/openapi.yaml) 的兩個 POST 經 [M03 register 與 _context_resolver](../../../apps/api/src/modules/kyc_suitability/plugin.py) 掛載，租戶及操作者取自已驗證身分。

| 呼叫端與命令 | 身分、資源與本文 |
|---|---|
| [MatchingScreen](../../../apps/admin/src/features/matching/MatchingScreen.tsx) → POST `/api/v1/customers/{customer_id}/portfolio-matching/evaluations` → `evaluate_matching` | `suitability_reviewer` 對路徑客戶操作。`PortfolioMatchingEvaluationRequest` 只含 `action`，允許 `evaluate` 或 `request_clarification`。 |
| [Checkout.chooseModels](../../../apps/admin/src/features/subscriptions/Checkout.tsx) → POST `/api/v1/member/portfolio-matching/selection` → `member_choice` | `member` 僅限本人映射的客戶。`PortfolioMatchingSelectionRequest` 含 `action` 與 `portfolio_refs`。`select` 選 1 至 10 個不重複引用，`decline` 和 `resume` 送空陣列。 |

兩入口共用 HTTP `_command`。角色、單一冪等鍵及版本格式檢查後，對原始 bytes 執行一次 `json.loads`。`object_pairs_hook=_unique_fields` 逐個物件比對解碼後的名稱，在重複值覆蓋前拒絕，不回退至其他解析器。合法選擇陣列的元素檢查維持原規則。

## 驗收對照

[QA scenario](../../../qa/test_ux_v4_matching.py) 以程序內 TestClient 載入正式應用 14 個模組。專測用 `content=` 傳 bytes 並比對實際發送本文。職員對尚無工作區的客戶評估，會員在自動重評完成後選 `model-a`。負向案例用 `wraps` 將呼叫轉交 [MatchingService](../../../apps/api/src/modules/matching/service.py) 原方法。每次比對 [M03 repository.snapshot()](../../../apps/api/src/modules/kyc_suitability/repository.py) 的整份深拷貝，包括全部工作區、版本、評次、交接、釐清、活動、回執、稽核與 outbox。

| 驗收項與專測 | 原始行為 → 修正後觀察 | 驗證與界線 |
|---|---|---|
| 兩入口拒絕重複欄名，`test_duplicate_members_never_dispatch` | A 的 24 筆全進入服務。職員 `request_clarification` 後接 `evaluate` 的新鍵回 200，對調回 409。會員 `portfolio_refs` 以 `model-a` 結尾可重播，換為 `model-b` 結尾回 409。B、C 的同值、異值正反序、`\u0061ction` 與 `portfolio\u005frefs` 均回 422。 | 專測 A/B/C。修正後 `staff_command`、`member_command` 及服務 `_command` 均零呼叫。 |
| 新鍵與已有回執鍵，`assert_invalid_payload` | A 的 12 個新鍵有 11 個寫入，1 個回 409。12 個已有回執鍵有 8 個重播成功，4 個回 409。B、C 全部拒絕，完整快照相等，無 ETag 或 Idempotency-Replayed。 | 專測主矩陣各案使用原始 If-Match。服務先查回執再核對業務版本，故另驗證未派送，避免漏判零寫入的重播。 |
| 非法本文契約，`test_invalid_json_and_non_objects_keep_the_payload_error` | A 的巢狀重複欄位落入 `matching_invalid_action`。B、C 與截斷 JSON、陣列、null 同樣回 `application/problem+json`、422 `matching_invalid_payload`、`請提供 JSON 物件。`，核對完整錯誤含 correlation ID。 | 專測 A/B/C。C 另驗證未知欄名重複。 |
| 首次提交與重播，`test_rejection_preserves_first_commit_and_original_replay` | A 的首筆歧義請求已寫入。B、C 拒絕後可用原鍵合法提交一次，版本加一，職員新增一評次或會員僅新增一交接。新增一筆本人回執、一筆稽核及一筆 `portfolio_matching.action_recorded`。再次拒絕歧義本文後，原文和單一跳脫欄名均可用原鍵原版重播，200、旗標 true、結果及 ETag 相同，全快照不變。 | 專測 A/B/C。比對回執內回應、操作者、客戶及首次 correlation ID。 |
| 授權、冪等鍵與版本，`test_authorization_and_headers_take_precedence_over_duplicate_members` | C 兩入口夾帶重複欄位時仍先拒未登入 401、錯誤角色 403、重複鍵 422、缺版本 428、重複版本 422。 | C 專測與 matching 回歸含 DEV-5、DEV-7，另覆蓋同鍵異文 409 及舊版 412。 |
| 同候選獨審與 CI | Git 作者與提交者沿用工作區預設 `Claude2`，實作提交均標記 `LLM-Agent: codex`。指定 Antigravity2 未參與實作。 | 送審前以 Supervisor release 的 `reviewer_eligible`、`_source_independent` 唯讀預檢 Git 範圍，另查派送容量及 `select_rotation_model`。無可用池時保留候選。獨審、CI 與合併證據分別依原流程記錄。 |

## 實跑紀錄

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5。C 的 matching 回歸已含 9 項專測，與 QA 及 Node 合計 95 項通過、0 失敗、0 略過。每次 pytest 有一則 Starlette TestClient 使用 httpx 的棄用警告。

| 版本 | 命令 | 退出碼 | 通過 / 失敗 / 略過 |
|---|---|---|---|
| A | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/modules/matching/test_ux5_json_member_uniqueness.py` | 1 | 0 / 28 / 0 |
| B | 同一專測命令 | 0 | 28 / 0 / 0 |
| C | 同一專測命令 | 0 | 9 / 0 / 0 |
| C | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/modules/matching` | 0 | 46 / 0 / 0 |
| B、C | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short qa/test_ux_v4_matching.py` | 0 | 各 8 / 0 / 0 |
| B、C | `node --test tests/modules/matching/*.test.mjs` | 0 | 各 41 / 0 / 0 |
| B、C | `python3 -B scripts/validate_contracts.py` | 0 | 各 14 模組、240 操作、407 schemas、64 事件、447 正例與 475 反例，無失敗或略過 |
| C | `git diff --check 3c8380334ed236ac75047c9504110754021e7d6f...HEAD` | 0 | 無空白錯誤 |

## PR #285 同步與補驗

### 舊版 S20.1 封存後重載失敗

回讀 [run 50505724068](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50505724068) 的兩份 ZIP，核對下載摘要、`revisions.txt`、三案的退出碼、收據 SHA-256 與各證據檔摘要。兩輪 checkout、產品和工具均為 `1637cf26679daf21222324388023135a4492fed6`。Chrome 159.0.8154.58 的寬度依序為 1280、1440、1600。

| ux5-uat 工作與證據 | S03.1 匹配 | S20.1 稽核 | S08.1 發布與回執 |
|---|---|---|---|
| [第一次](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50505724068/job/155838699924) · [證據](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50505724068/artifacts/17317016745) | 三寬通過 | 1280 通過，1440、1600 重載失敗，退出 1 | 1600 發布互動失敗，退出 1 |
| [第二次](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50505724068/job/155846835502) · [證據](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50505724068/artifacts/17318143021) | 三寬通過 | 1280、1600 通過，1440 重載失敗，退出 1 | 三寬通過 |

第二次的 `audit/receipt.json` SHA-256 為 `f92bffdf4ecd938ae0325ce2491b0d60622124f98952d782cd8eab256cabf78b`。1440 的 `audit/audit.json` 在第 10 步 `lock` 後記為 `stage=reload`、`http=200`、`failure=interaction`，缺少重讀和三筆原件。舊紀錄無從辨別是哪次 GET 或其本文是否完整。兩輪失敗均保留，歷史根因未確定。

### 同步後的請求身分與本文

在原分支執行 `git fetch origin` 和 `git merge origin/dev`，無衝突，均退出 0。同步提交 D `b02397dcf86add18efcfe2482a89e76ae0d542d9` 的第一父提交為舊版，第二父提交為 [#288](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/288) 的 `a00350476a9df01d964e9d8ed63df8db29396e64`。用 `git merge-base --is-ancestor` 核對舊版、DEV-6、DEV-7 與 #288 均退出 0。相對新版 dev 只差本卡三檔，沿用原匹配實作與測試。

| 觸發情境 | 核對位置及實測 |
|---|---|
| 封存後自動讀取與按鈕重讀同一計畫 | [Workbench](../../../apps/admin/src/features/audit/Workbench.tsx) 的 `savedPlan` 觸發自動 GET，`refresh` 觸發手動 GET。[上游重現](../../e2e/ux5_uat/audit-reload-races.md) 中，舊探測的取消與延遲兩例失敗。D 先執行 `node --test tests/e2e/ux5_uat/audit-reload-races.test.mjs`，13 通過、0 失敗、0 略過、0 取消，退出 0。自動讀取 plan5 取消或晚到時，僅 plan7 進入 probe、parsed，畫面重讀 v6。手動本文失敗時即使舊本文成功，仍顯示錯誤。Node 有 MockTimers 實驗性警告。 |
| 回應標頭已到，本文尚未完成 | [audit.mjs](../../e2e/ux5_uat/audit.mjs) 的 `observe` 等候封存後自動 GET 啟動，再供手動重讀配對。僅接受 `res.request() === request`，等 `response.json()` 完成。`exchange` 核對合成操作者，`verifyReload` 對整份封存與重讀 JSON 作深度相等檢查，驗 v6、`evidence_ready`、樣本順序與禁止再抽樣或封存。上述 13 項含僅收到標頭、原件改動、錯序、版本錯誤與權限恢復的反例。 |

### 匹配回歸與同版 CI

D 在上述專測後依序重跑「實跑紀錄」的 matching Python、QA、Node 和契約命令，版本同 C。46 項（含 9 項欄名專測）、8 項與 41 項共 95 通過、0 失敗、0 略過。契約檢查仍為 14 模組、240 操作、407 schemas、64 事件、447 正例與 475 反例。`git diff --check origin/dev...HEAD` 通過。以上命令均退出 0。

D 後只更新本檔。最終 SHA、同版重跑結果及 hosted run、job、artifact 和收據摘要記在 [PR #285](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/285) 與本卡交接紀錄，避免補寫 SHA 使候選再次改變。核對 [CI](../../../.github/workflows/ci.yml) 的 `revisions.txt`、`audit.exit`、`audit/audit.json` 及 `audit/audit-world.json`。每個寬度須完成 14 步，含第 11 步手動重讀和三次唯讀查看原件。收據可從該 SHA 工作樹離線重驗，`out` 指向解壓目錄，`run_id` 和 `attempt` 取自該次 GitHub Actions 執行。

```bash
sha=$(git rev-parse HEAD)
python3 -B tests/e2e/ux5_uat/receipt.py "$out/audit" --case S20.1 --channel chrome \
  --product-sha "$sha" --tool-sha "$sha" --run-id "ci-${run_id}-${attempt}-audit" \
  --receipt-sha256 "$(awk '/receipt SHA256/ {print $NF}' "$out/audit.log")"
```

此重驗從原始資料重算樣本、鎖與證據包摘要，並核對操作者、步驟、原件與截圖。請求物件配對及完整 JSON 比對在 Chrome 執行期斷言，收據不留授權標頭或整份 GET 本文。單案即使通過，覆蓋仍為 `PARTIAL`，整體驗收為 `NOT_RUN`。

## 尚待驗收

身分、公司核定、Profile、目錄及 M03 記憶體儲存為合成環境。Node 測試以 jsdom 及合成 HTTP 回應涵蓋釐清抽屜、整頁重載、版本衝突與回應遺失。未改畫面、subscriptions、共用契約或資料結構，無 migration 或回填。本機未啟動伺服器、瀏覽器或 Docker，未驗 PostgreSQL、正式資料來源或外部供應商。

期限投影、S03.1 與 S03.2 畫面缺口、UC-03 全流程及營運驗收仍歸原卡，保留 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。本卡須經相同候選 SHA 的獨審及必要 CI，合併結果由 GitHub bus 另記。
