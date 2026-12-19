# UX5-MATCH-DEV-8｜匹配命令拒絕重複 JSON 欄名

合併後將這份證據接回 [UX5-MATCH 差異表](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 W01 與 W05，涵蓋 UC-03-A 職員評估與會員選擇的命令及原請求重播。首輪開發，無前次退修。原卡、原候選與外部驗收保持原狀。

## 版本與重現

- `codex/ux5-match-dev-8` 從 `origin/dev` 的 `3c8380334ed236ac75047c9504110754021e7d6f` 開始。`git merge-base --is-ancestor` 確認含 [DEV-6](ux5-validity-snapshot.md) `aca12d3889ba69d48453782b4911bcf1af4f9fd4` 與 [DEV-7](ux5-idempotency-headers.md) `c3b875bfd4f5abeca00826557e67034f647bb051`，兩次均退出 0。
- A `022d137154ebee0f276949124563b0b29a32674a` 只加[原始 HTTP 專測](test_ux5_json_member_uniqueness.py)，保留基準的 `request.json()`。B `375864eb6cf3a59d90b1e71df3e78c7e1d4504f9` 只改 [matching/http.py](../../../apps/api/src/modules/matching/http.py)，以完全相同的 28 項測試比對。
- C `0efde55d15c3a4b698ad6b2554a594782bd30d9d` 只調整測試。24 個重複欄名請求按入口及有無回執共用四次應用初始化，每筆仍單獨檢查派送及全快照。另保留兩項非法本文與兩項合法控制，補未知欄位及一項授權與標頭順序測試，共 9 項。
- C 後僅新增本檔。候選為本檔首次提交的完整 SHA，可用 `git log --diff-filter=A -1 --format=%H -- tests/modules/matching/ux5-json-member-uniqueness.md` 查得。PR 本文與 Supervisor 任務紀錄保存完整候選 SHA，交審前須比對本機、遠端分支和 PR head。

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

## 尚待驗收

身分、公司核定、Profile、目錄及 M03 記憶體儲存為合成環境。Node 測試以 jsdom 及合成 HTTP 回應涵蓋釐清抽屜、整頁重載、版本衝突與回應遺失。未改畫面、subscriptions、共用契約或資料結構，無 migration 或回填。本機未啟動伺服器、瀏覽器或 Docker，未驗 PostgreSQL、正式資料來源或外部供應商。

期限投影、S03.1 與 S03.2 畫面缺口、UC-03 全流程及營運驗收仍歸原卡，保留 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。本卡須經相同候選 SHA 的獨審及必要 CI，合併結果由 GitHub bus 另記。
