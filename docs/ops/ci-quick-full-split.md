# CI 先快後完整的現行流程

[ci.yml](../../.github/workflows/ci.yml) 在審查前只跑快速檢查，獨立審查核准後才對同一個 SHA 跑完整檢查。本頁說明現行做法、切換時的前後對照、尚待驗證的項目與回退方式。

切換由 `UX5-UAT-DEV-25` 完成，接回 `UX5-UAT`，成果供母卡 `CI-FULL-CHECK-AFTER-REVIEW-20261227` 的 Step C 使用。候選 SHA、審查與合併 SHA 以本卡 handoff 和 PR 為準。本頁不登錄任何母卡驗收。

## 哪個事件跑什麼

|事件|執行的工作|檢查對象|
|---|---|---|
|pull_request|只有 `quick-checks`|PR 的 head 完整 SHA，與 PR 的 base 完整 SHA 比對|
|push main|下列六項完整工作|推送的 SHA|
|workflow_dispatch|下列六項完整工作|所選分支當時的 head SHA|

六項完整工作是 `contracts-and-documentation`、`ux5-uat`、`database-runtime-and-isolation`，以及 `ux5-browser-evidence` 的三個矩陣組合。名單在 [ci-check-policy.json](../../config/ci-check-policy.json)，[結構測試](../../tests/e2e/ux5_uat/test_ci_integration.py)會核對它與 ci.yml 一致。

有看板卡的 PR：

1. 作者推送後，`quick-checks` 通過就交審，不等完整檢查。
2. 審查者核准該 SHA 後，派工器以 `workflow_dispatch` 對同一個 SHA 啟動完整檢查。
3. 六項在同一個 SHA 全部成功，派工器才合併。`skipped`、缺項、取消或其他 SHA 的結果都不算通過。

沒有看板卡的 PR 不會自動啟動完整檢查。合併前須在其分支手動執行 `gh workflow run ci.yml --ref <分支>`，再逐項確認六項都在 PR 的 head SHA 成功。GitHub 上的 dev 沒有分支保護（2026-12-27 查詢 API 回 404 Branch not protected，rulesets 為空），所以快檢綠燈時 GitHub 不會阻止合併，須由合併者自行核對。

## 快速檢查不能代替完整檢查

- `quick-checks` 先跑選案程式自己的測試，再由 [run_quick_checks.py](../../scripts/run_quick_checks.py) 檢查空白、文件、契約與前端型別，並執行受影響的模組測試。範圍無法確定時跑全部模組。
- 它不跑 `tests/e2e/ux5_uat`、`qa`、Node 測試、`pg16-module-storage` 與瀏覽器收證。修改 ci.yml 或 UAT 工具時，交審前須在本機執行下方的結構測試。
- 執行選案程式時會移除 `GITHUB_ACTIONS`，代管環境專屬的案例因此可能略過，也不簽發代管收據。這些案例仍在完整檢查中執行，零略過等規則不變。
- 完整檢查現在檢查分支的 head，不再檢查 GitHub 為 PR 產生的合併結果。`contracts-and-documentation` 與 `database-runtime-and-isolation` 先前在 PR 事件檢查的是合併結果，另兩個工作一直都檢查 head。候選落後 dev 時，完整檢查不涵蓋兩者合併後的互動。

## 對其他開啟中 PR 的影響

切換合併後，其他 PR 在審查前也只跑快速檢查。`quick-checks` 執行的是 PR head 內的程式，head 沒有 `scripts/run_quick_checks.py` 時會失敗，不會略過。修復方式是在該分支合併最新 dev 再推送。

2026-12-27 盤點 44 個以 dev 為目標的開啟中 PR：

|head 的選案程式|PR 數|處理|
|---|---|---|
|與 dev 相同，含 #653 修正|8|不需處理|
|只有 #645 舊版，有已知的跨組漏選|4|繼續使用前合併 dev|
|沒有選案程式|32|合併 dev 後快檢才能通過。其中 26 個原本就與 dev 衝突，另外 6 個為 #625、#623、#590、#323、#184、#123|

## 切換前後對照

基底為 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。補丁 SHA-256 為 `510a2a446266a71ab6605e9e12c42871008d2f79d595c1beb405f0f1a0f2a737`，`git apply --check` 通過，兩個來源檔自 `991d0cf8` 以來沒有變動。ci.yml 與結構測試在同一個提交 `5353a9b7fca94c668f23a15c728a82de39a3210f` 切換，內容與補丁套用結果逐位元組相同。

- 將切換後的 YAML 移除 `quick-checks` 與四個工作層 `if`，整份等於切換前，包括觸發條件、`concurrency`、命令、矩陣順序、逾時與上傳。除此之外只改了一行註解。
- 完整工作內只有外部 fork 的拒絕步驟限定 PR 事件。push main 與手動執行不會來自 fork，`quick-checks` 有相同的拒絕步驟。
- 前後各 56 組收集命令都退出 0，共 10535 列，測試 ID、順序、skip 與 xfail 標記完全相同。兩份清單的 SHA-256 都是 `73a25dce976ddde7fd9e327f0292441073b792b549d2f8dd6c8f401955da2fa8`。
- Node 測試前後都是相同的 141 檔，PG16 的 `TARGETS` 前後都是相同的 56 檔。

下列數字依序為收集的案例數、帶 skip 或 skipif 標記數、帶 xfail 標記數。**這是收集結果，不是執行結果。**破折號表示不是 pytest。

|完整工作（名稱前後一致）|前|後|
|---|---|---|
|contracts-and-documentation|7593 / 2 / 112|7593 / 2 / 112|
|ux5-uat|1317 / 0 / 0|1317 / 0 / 0|
|ux5-browser-evidence (ubuntu-latest, chrome, refund)|—|—|
|ux5-browser-evidence (windows-latest, msedge, refund)|—|—|
|ux5-browser-evidence (ubuntu-latest, chrome, diagnostics)|—|—|
|database-runtime-and-isolation|1625 / 0 / 0|1625 / 0 / 0|

分組明細如下，每組前後相同。`db-` 前綴是 PG16 的 `TARGETS`，單獨的模組名是 `tests/modules` 下的目錄。

|分組|前|後|
|---|---|---|
|agora_review|155 / 0 / 0|155 / 0 / 0|
|aml_cft|245 / 1 / 0|245 / 1 / 0|
|analytics|393 / 0 / 13|393 / 0 / 13|
|audit|342 / 0 / 0|342 / 0 / 0|
|bonus|20 / 0 / 12|20 / 0 / 12|
|catalog|419 / 1 / 0|419 / 1 / 0|
|commissions|36 / 0 / 0|36 / 0 / 0|
|compliance|163 / 0 / 0|163 / 0 / 0|
|contracts_entitlements|49 / 0 / 0|49 / 0 / 0|
|crm|192 / 0 / 0|192 / 0 / 0|
|customer_identity_application|325 / 0 / 0|325 / 0 / 0|
|db-agora_review|103 / 0 / 0|103 / 0 / 0|
|db-aml_cft|46 / 0 / 0|46 / 0 / 0|
|db-audit|82 / 0 / 0|82 / 0 / 0|
|db-catalog|253 / 0 / 0|253 / 0 / 0|
|db-compliance|115 / 0 / 0|115 / 0 / 0|
|db-customer_identity_application|41 / 0 / 0|41 / 0 / 0|
|db-decision|69 / 0 / 0|69 / 0 / 0|
|db-legendflow_delivery|174 / 0 / 0|174 / 0 / 0|
|db-matching|199 / 0 / 0|199 / 0 / 0|
|db-member_portfolio|26 / 0 / 0|26 / 0 / 0|
|db-ownership_pool|46 / 0 / 0|46 / 0 / 0|
|db-pantheon_intake|76 / 0 / 0|76 / 0 / 0|
|db-payables|69 / 0 / 0|69 / 0 / 0|
|db-people|46 / 0 / 0|46 / 0 / 0|
|db-pricing|101 / 0 / 0|101 / 0 / 0|
|db-publication|72 / 0 / 0|72 / 0 / 0|
|db-recovery|40 / 0 / 0|40 / 0 / 0|
|db-report_signature|56 / 0 / 0|56 / 0 / 0|
|db-service_cases|11 / 0 / 0|11 / 0 / 0|
|decision|169 / 0 / 0|169 / 0 / 0|
|finance_control|53 / 0 / 0|53 / 0 / 0|
|kyc_suitability|38 / 0 / 0|38 / 0 / 0|
|legendflow_delivery|419 / 0 / 0|419 / 0 / 0|
|matching|382 / 0 / 0|382 / 0 / 0|
|member_portfolio|150 / 0 / 22|150 / 0 / 22|
|mocks-test_server.py|8 / 0 / 0|8 / 0 / 0|
|ownership_pool|274 / 0 / 0|274 / 0 / 0|
|pantheon_intake|110 / 0 / 0|110 / 0 / 0|
|payables|119 / 0 / 0|119 / 0 / 0|
|people|170 / 0 / 0|170 / 0 / 0|
|pricing|790 / 0 / 3|790 / 0 / 3|
|publication|240 / 0 / 0|240 / 0 / 0|
|qa|597 / 0 / 0|597 / 0 / 0|
|recovery|896 / 0 / 0|896 / 0 / 0|
|refund|40 / 0 / 21|40 / 0 / 21|
|report_signature|127 / 0 / 0|127 / 0 / 0|
|repository_checks|25 / 0 / 0|25 / 0 / 0|
|research|30 / 0 / 10|30 / 0 / 10|
|service_cases|374 / 0 / 0|374 / 0 / 0|
|shell|65 / 0 / 0|65 / 0 / 0|
|tests-e2e-ux4_uat|42 / 0 / 0|42 / 0 / 0|
|tests-e2e-ux5_uat|1317 / 0 / 0|1317 / 0 / 0|
|tests-test_run_module_tests.py|18 / 0 / 0|18 / 0 / 0|
|ux5_ledger|42 / 0 / 31|42 / 0 / 31|
|ux5_subscription|76 / 0 / 0|76 / 0 / 0|

與 `991d0cf8` 的舊數字不同，是因為 dev 在這段期間增減了測試，不是切換造成。

### 重跑對照

在專案虛擬環境與本 repo 根目錄執行。`after` 預設為目前提交，合併後可換成合併 SHA。14 列參數含每次收集重建的 UUID，清單中以 `<uuid4>` 表示，其餘內容不變。

```bash
set -eu
base=b922c77ee17be4fad2eca39dbaf1cd60c9a6e480
after=$(git rev-parse HEAD)
tmp=$(mktemp -d)
cat > "$tmp/inventory_plugin.py" <<'PY'
def pytest_collection_finish(session):
    for item in session.items:
        skip = item.get_closest_marker("skip") or item.get_closest_marker("skipif")
        print("ITEM", item.nodeid, "SKIPMARK" if skip else "",
              "XFAILMARK" if item.get_closest_marker("xfail") else "")
PY
cat > "$tmp/inventory.py" <<'PY'
import ast, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
def stable(line):
    keys = ("::test_reject_inconsistent_snapshot[", "::test_reads_recheck_scope_and_identity[",
            "::test_missing_repeated_or_unknown_parameter_is_refused[")
    if any(key in line for key in keys):
        return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", "<uuid4>", line)
    return line
groups = {p.name: [str(p)] for p in Path("tests/modules").iterdir() if p.is_dir()}
for path in ("qa", "mocks/test_server.py", "tests/test_run_module_tests.py",
             "tests/e2e/ux4_uat", "tests/e2e/ux5_uat"):
    groups[path.replace("/", "-")] = [path]
ci = Path(".github/workflows/ci.yml").read_text()
for path in ast.literal_eval(re.search(r"TARGETS = (\[.*?\])", ci, re.S)[1]):
    groups.setdefault("db-" + path.split("/")[2], []).append(path)
def collect(key):
    out = subprocess.check_output([sys.executable, "-B", "-m", "pytest", "--collect-only", "-q",
                                   "-p", "no:cacheprovider", "-p", "inventory_plugin", *groups[key]], text=True)
    return key, [line.rstrip() for line in out.splitlines() if line.startswith("ITEM ")]
with ThreadPoolExecutor(4) as pool:
    for key, items in pool.map(collect, sorted(groups)):
        assert items, key
        skip, xfail = (sum(mark in item for item in items) for mark in (" SKIPMARK", "XFAILMARK"))
        print(f"{key}: {len(items)} / {skip} / {xfail}", file=sys.stderr)
        for item in items:
            print(key, stable(item))
PY
for side in before after; do
  git clone -q --local --no-checkout . "$tmp/$side"
  if [ "$side" = before ]; then sha=$base; else sha=$after; fi
  git -C "$tmp/$side" checkout -q --detach "$sha"
  (cd "$tmp/$side" && PYTHONPATH=".:apps/api/src:$tmp" python -B "$tmp/inventory.py") \
    > "$tmp/$side.list" 2> "$tmp/$side.counts"
done
cmp "$tmp/before.list" "$tmp/after.list"
cmp "$tmp/before.counts" "$tmp/after.counts"
sha256sum "$tmp"/*.list
cd "$tmp"
python - <<'PY'
from pathlib import Path
import yaml
def workflow(root):
    return yaml.load((Path(root) / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
def node_files(root):
    patterns = ("apps/admin/tests/*.test.mjs", "apps/admin/tests/workbench-return-focus.mjs",
                "apps/admin/tests/recovery-return-focus.mjs", "apps/admin/tests/research-revision-validation.mjs",
                "tests/modules/*/ux5-*.test.mjs")
    return sorted(str(p.relative_to(root)) for pattern in patterns for p in Path(root).glob(pattern))
before, after = workflow("before"), workflow("after")
assert after["jobs"].pop("quick-checks")["if"] == "github.event_name == 'pull_request'"
for job in after["jobs"].values():
    assert job.pop("if") == "github.event_name != 'pull_request'"
assert before == after
assert node_files("before") == node_files("after")
print("workflow identical,", len(node_files("before")), "Node files")
PY
```

## 結構測試與反例

```bash
export PYTHONPATH=.:apps/api/src
python -B -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py
python -B -m pytest -q tests/test_run_quick_checks.py
```

Python 3.12.3、pytest 9.2.0，在切換提交 `5353a9b7` 的乾淨 clone 依序執行：

|命令|通過|失敗|略過|xfail|退出碼|
|---|---|---|---|---|---|
|tests/e2e/ux5_uat/test_ci_integration.py|50|0|0|0|0（113.58 秒，2 項棄用警告）|
|tests/test_run_quick_checks.py|42|0|0|0|0（61.06 秒）|

checkout 案例沒有逾時，不需要單獨重跑。逾時設定沒有變動。

另在拋棄式 clone 逐一改壞 ci.yml 或名單，執行 `test_one_candidate_job_without_path_routing`、`test_the_merge_gate_lists_exactly_the_full_check_jobs` 與 `test_only_a_newer_push_to_the_same_pull_request_cancels_a_run`。未改的對照組 3 passed，以下 17 種都退出 1：

|類別|改壞方式|
|---|---|
|名單漏列|新增完整工作、改名資料庫工作、改變矩陣的瀏覽器，名單都不更新。另一例從名單移除資料庫工作|
|完整工作漏跑或多跑|四個完整工作各自移除事件條件（PR 也會執行）。資料庫工作改成只在 push 執行。移除 `workflow_dispatch`|
|失敗被當成通過|資料庫工作加 `continue-on-error`。快檢命令加 `\|\| true`|
|快檢綁錯版本或範圍|快檢移除事件條件、checkout 不指定 head、base 改用分支名、PR 觸發加路徑過濾|
|取消規則|所有事件都取消舊執行|

## 尚待驗證

以下 GitHub 行為在切換版上都還沒有執行紀錄，由母卡收證：

- 核准後派工器對同一 SHA 啟動完整檢查、六項成功後才合併。
- push main 執行六項，以及切換後的取消規則：同一 PR 的新推送只取消舊的快檢，不取消手動或 push main 的完整檢查。
- 三張實卡的紀錄：PR、候選 SHA、快檢 run 與分鐘數、核准時刻、完整 run 與六項結論、合併 SHA，以及切換前後的總執行分鐘數。
- 完整檢查實際的通過、略過與 xfail 數。測試清單相同不能證明執行結果相同。

本 PR 自己的 `quick-checks` 是切換後第一次執行，結果見 PR。開發用的 VM 不啟動產品服務、瀏覽器伺服器或 Compose，因此沒有在本機執行整套模組、PG16、瀏覽器或 Node 測試。`operational_acceptance_sha` 留空。

[branch-strategy.md](branch-strategy.md) 第 4 節仍寫著快速檢查會在第二次變更加入。該檔不在本卡的五檔範圍，切換合併後須由母卡更新這一段。

## 回退

本次切換是單獨一個 PR。需要回退時，從最新 dev 開分支執行：

```bash
git revert <本 PR 的合併 SHA>    # 若為雙親合併提交，加 -m 1
PYTHONPATH=.:apps/api/src python -B -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py
```

- 這會同時還原 ci.yml、結構測試、說明與補丁檔。ci.yml 與結構測試必須一起還原，只還原其中一個會使結構測試失敗。
- 選案程式、`config/ci-check-policy.json` 與派工器都不需要改。派工器仍接受 PR 事件跑完的六項結果。
- 回退 PR 使用還原後的 ci.yml，所以會在 PR 事件直接跑六項。六項成功後再合併。
- 已在拋棄式 clone 還原切換提交，得到與基底相同的 tree，上述兩個結構測試（事件條件與名單）2 passed。只還原 ci.yml 或只還原測試時，結構測試都會失敗。

## 歷史紀錄

選案程式的來源、漏選重播、PR #653 退修，以及以 `991d0cf8` 為基底的舊清單，保留在切換前的版本：

```bash
git show b922c77ee17be4fad2eca39dbaf1cd60c9a6e480:docs/ops/ci-quick-full-split.md
git show b922c77ee17be4fad2eca39dbaf1cd60c9a6e480:docs/ops/ci-quick-full-split.patch
```
