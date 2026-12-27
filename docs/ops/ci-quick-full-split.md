# CI 先快後完整的切換驗證

母卡 `CI-FULL-CHECK-AFTER-REVIEW-20261227` 的 Step C，開發卡 `CI-FULL-CHECK-AFTER-REVIEW-20261227-DEV-2`。同基底為 `991d0cf8cdb4fe0717008e928b6dc0a28cfb1599`。本卡交付選案程式、測試及[待套用的補丁](ci-quick-full-split.patch)。正式 workflow 未改，尚無切換後 GitHub 執行或合併授權。候選 SHA 以本卡 handoff 為準。

## 來源與漏選重播

主工作區 `.artifacts/ux5-catalog-1227-14/quick/` 執行 `sha256sum -c SHA256SUMS --quiet` 成功。
`selection.patch` SHA-256 為 `2d3431de1ff564c5ff32e555a9603180a4704734545f401490a919fd8fc5482f`。
`git diff 55a126b70924dd623a9d7ae74be450e4afa86606 991d0cf8 -- scripts/run_quick_checks.py tests/test_run_quick_checks.py` 無差異，兩個來源 blob 分別是 f5edf249 和 1061c093。
`git apply --check` 通過，只取 selection.patch 的測試，未疊加 after-12.patch。草稿保留舊字串掃描且未處理一般動態匯入，選案實作由 Codex2 重寫。
草稿 README 記載離線提交 `a8ca42fc1f902a9cb07cf513fb3a00e8bf5f5348`，本庫沒有該物件，diff 無作者欄。依 ai-activity-log.jsonl 中母卡的 note 核實，草稿作者為 Codex。2026-12-27 UTC 03:15:10、01:55:33、01:03:22 分別記錄 ux5-catalog-1227-14/quick、ux5-validation-1227-12/quick、ux5-integration-1227-11/ci。Antigravity 在 PR #653 首輪確認未參與草稿及 #645、#653 實作。未採用舊版 a0b1db91 的工作流程或舊收集數。

在 Python 3.12.3 的專案虛擬環境，用下列命令重播。紅燈版 `577d4073af19017e0e20ff29461c7de141f84f8e` 只有測試變更，選案程式與基底相同。

```bash
red=$(mktemp -d)
git archive 577d4073af19017e0e20ff29461c7de141f84f8e | tar -x -C "$red"
(cd "$red" && python -m pytest -q tests/test_run_quick_checks.py -k changed_fixture)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q tests/test_run_quick_checks.py
```

`test_changed_fixture_cannot_leave_a_broken_consumer_green` 在每個新 Git 庫先確認退款通過，再只把帳務 amount 從 1 改為 2。測試執行
`python /path/to/scripts/run_quick_checks.py --base "$base" --candidate HEAD`，Git、CLI、pytest 及 JUnit 為真，文件、契約和 npm 用替身。禁止子程序寫 bytecode，避免第二次提交混入快取。

|退款引用或 tests/modules/__init__.py 轉匯出|舊 CLI 輸出與退出碼|新 CLI 輸出與退出碼|
|---|---|---|
|上層 `from ..ux5_ledger.test_entry import amount`|A，0|B，1|
|跨行 `from tests.modules import (ux5_ledger as ledger,)`|A，0|B，1|
|`from . import ux5_ledger as ledger`|A，0|B，1|
|`from .ux5_ledger.test_entry import amount as total`|A，0|B，1|

- A 為 `reason=direct module tests selected=ux5_ledger skipped_groups=2`，四次皆 `assert 0 == 1`，外層 pytest 退出 1，`4 failed, 18 deselected`。
- B 包含 `changed=1`、`refund exit=1 tests=1`、`assert 2 == 1` 和 `failed: refund`。退修後測試總數與版本見下節。
- `select` 透過 `shared_reference` 和 `imports` 解析相對路徑、別名、套件初始化及遞移共用檔，含字串與 bytes fixture。遇跨組依賴、動態載入、未知匯出或解析錯誤即全選。工具、產品、共用路徑、刪除、改名及失敗彙整仍有原斷言。現有模組含 `__import__` 等用法，保守全選可能使單組變更仍跑 32 組，耗時須由實卡量測。

## PR #653 首輪退修與回歸

Antigravity 審查 `bd5452a2ca47fc8b22c0ac7c6a9948653f0b7dbd`。以下使用修正版 `2dc4ee91bb9d8d8641c04a2ecabaf9ac258ee704` 的測試檔，在隔離目錄重播舊 CLI。本輪開始時的 dev 另用退修版的 34 項測試重播原四例。

```bash
old=bd5452a2ca47fc8b22c0ac7c6a9948653f0b7dbd
fixed=2dc4ee91bb9d8d8641c04a2ecabaf9ac258ee704
dev=5be3f5a444ff74f5df0a9fc0d9a275f8443db629
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
replay_selection() {
  dir=$(mktemp -d)
  git archive "$1" scripts | tar -x -C "$dir"
  git archive "$2" tests/test_run_quick_checks.py | tar -x -C "$dir"
  (cd "$dir" && python -m pytest -q tests/test_run_quick_checks.py -k "$3")
}
replay_selection "$dev" "$old" changed_fixture
replay_selection "$old" "$fixed" dynamic_consumer
python -m pytest -q tests/test_run_quick_checks.py tests/test_run_module_tests.py
```

前兩條重播各退出 1，分別為 `4 failed, 30 deselected` 和 `8 failed, 34 deselected`。十二例都得到 A。新案例先以真實 CLI 核對退款測試通過，僅修改帳務的 test_fixture.py 後，要求 B 且 `selected=finance_control,refund,ux5_ledger skipped_groups=0`。臨時庫以 pytest.ini 指定 tests/modules 為匯入根，僅收集 test_entry.py，讓 runpy 自行載入 test_fixture.py。首次探測未指定收集檔名時，run_module 在基準階段因 pytest 改寫器缺少 get_code 而退出 2，該次不計入重現。

|退修項與 test_dynamic_consumer_cannot_stay_green 參數|scripts/run_quick_checks.py 修正|舊 → 新 CLI|
|---|---|---|
|F1 run-path、run-alias、run-module|imports 遇 runpy、run_path、run_module 或其匯入別名即全選|A → B，3 例|
|F2 importorskip|imports 將 importorskip 視為動態匯入|A → B，1 例|
|F3 short-plugin、computed-plugin|shared_reference 呼叫 uncertain_namespace，組外 pytest_plugins 可能引用掃描範圍外的 helper，含短名與計算值一律全選|A → B，2 例|
|F4 sys-path、path-alias|同函式辨識組外 sys.path、sys 別名及 from sys import path|A → B，2 例|

修正版 `2dc4ee91bb9d8d8641c04a2ecabaf9ac258ee704` 執行第三條命令，選案 42 項與 runner 18 項合計 60 passed（341.63 秒，退出 0，skip 與 xfail 均為 0）。原四例與 F1–F4 八例均核對退款失敗原因，保留工具、共用路徑、解析失敗與直接選組等原有斷言。

## 同基底工作清單

兩個隔離副本取同一 Git archive，只有後者套用補丁。用 PyYAML BaseLoader 將後者移除 quick-checks 與四個已逐一核對的工作層 if，再斷言整份 YAML 等於前者，結果相同。包含 concurrency、所有命令、矩陣順序、上傳及零略過條件。PR 仍只取消同一 PR 的舊執行，push main 和手動執行分別以 run_id 隔離。

|事件|套用前|套用後|
|---|---|---|
|pull_request|下列六項|只有 quick-checks，綁定 base.sha 和 head.sha，完整工作不執行|
|push main|六項|相同六項|
|workflow_dispatch|六項|相同六項|

完整工作各列的名稱前後相同，矩陣按 GitHub 名稱展開。收集欄依序為 pytest item 數、帶 skip 或 skipif 標記數、帶 xfail 標記數，並非執行結果。破折號表示非 pytest。分組明細及逐項核對方式見下。

|工作名稱（前後一致）|完整測試範圍|前|後|
|---|---|---|---|
|contracts-and-documentation|mocks、runner、UX4、32 組模組及 qa，另含文件、契約、SQL、啟動、建置、公開庫、工作樹及空白驗證|6972 / 2 / 120|6972 / 2 / 120|
|ux5-uat|UX5 Python、配對與各畫面探測、Node 五個路徑模式共 138 檔|1294 / 0 / 0|1294 / 0 / 0|
|ux5-browser-evidence (ubuntu-latest, chrome, refund)|S16.2、S21.2、UX5-UC-16-C-N01、UX5-UC-16-C-E01、E2E-05|—|—|
|ux5-browser-evidence (windows-latest, msedge, refund)|同五個退款案例|—|—|
|ux5-browser-evidence (ubuntu-latest, chrome, diagnostics)|S00.2、S07.1、S15.1、S15.2、S17.3、S18.3|—|—|
|database-runtime-and-isolation|verify_database.py、PG16 版本與 TARGETS 的 19 組儲存測試|1609 / 0 / 0|1609 / 0 / 0|

下表使用工作流程的分組，db- 前綴表示 PG16 TARGETS，單獨的模組名表示 tests/modules 下的目錄。重複收集不跨工作加總。

|分組|前|後|
|---|---|---|
|agora_review|155 / 0 / 0|155 / 0 / 0|
|aml_cft|245 / 1 / 0|245 / 1 / 0|
|analytics|348 / 0 / 21|348 / 0 / 21|
|audit|342 / 0 / 0|342 / 0 / 0|
|bonus|20 / 0 / 12|20 / 0 / 12|
|catalog|399 / 1 / 0|399 / 1 / 0|
|commissions|36 / 0 / 0|36 / 0 / 0|
|compliance|163 / 0 / 0|163 / 0 / 0|
|contracts_entitlements|49 / 0 / 0|49 / 0 / 0|
|crm|77 / 0 / 0|77 / 0 / 0|
|customer_identity_application|325 / 0 / 0|325 / 0 / 0|
|db-agora_review|103 / 0 / 0|103 / 0 / 0|
|db-aml_cft|46 / 0 / 0|46 / 0 / 0|
|db-audit|82 / 0 / 0|82 / 0 / 0|
|db-catalog|253 / 0 / 0|253 / 0 / 0|
|db-compliance|115 / 0 / 0|115 / 0 / 0|
|db-customer_identity_application|41 / 0 / 0|41 / 0 / 0|
|db-decision|69 / 0 / 0|69 / 0 / 0|
|db-legendflow_delivery|174 / 0 / 0|174 / 0 / 0|
|db-matching|197 / 0 / 0|197 / 0 / 0|
|db-member_portfolio|26 / 0 / 0|26 / 0 / 0|
|db-ownership_pool|46 / 0 / 0|46 / 0 / 0|
|db-pantheon_intake|76 / 0 / 0|76 / 0 / 0|
|db-payables|69 / 0 / 0|69 / 0 / 0|
|db-people|46 / 0 / 0|46 / 0 / 0|
|db-pricing|101 / 0 / 0|101 / 0 / 0|
|db-publication|58 / 0 / 0|58 / 0 / 0|
|db-recovery|40 / 0 / 0|40 / 0 / 0|
|db-report_signature|56 / 0 / 0|56 / 0 / 0|
|db-service_cases|11 / 0 / 0|11 / 0 / 0|
|decision|169 / 0 / 0|169 / 0 / 0|
|finance_control|53 / 0 / 0|53 / 0 / 0|
|kyc_suitability|38 / 0 / 0|38 / 0 / 0|
|legendflow_delivery|419 / 0 / 0|419 / 0 / 0|
|matching|380 / 0 / 0|380 / 0 / 0|
|member_portfolio|150 / 0 / 22|150 / 0 / 22|
|mocks-test_server.py|8 / 0 / 0|8 / 0 / 0|
|ownership_pool|274 / 0 / 0|274 / 0 / 0|
|pantheon_intake|110 / 0 / 0|110 / 0 / 0|
|payables|119 / 0 / 0|119 / 0 / 0|
|people|170 / 0 / 0|170 / 0 / 0|
|pricing|620 / 0 / 3|620 / 0 / 3|
|publication|108 / 0 / 0|108 / 0 / 0|
|qa|487 / 0 / 0|487 / 0 / 0|
|recovery|869 / 0 / 0|869 / 0 / 0|
|refund|40 / 0 / 21|40 / 0 / 21|
|report_signature|127 / 0 / 0|127 / 0 / 0|
|repository_checks|25 / 0 / 0|25 / 0 / 0|
|research|30 / 0 / 10|30 / 0 / 10|
|service_cases|374 / 0 / 0|374 / 0 / 0|
|shell|65 / 0 / 0|65 / 0 / 0|
|tests-e2e-ux4_uat|42 / 0 / 0|42 / 0 / 0|
|tests-e2e-ux5_uat|1294 / 0 / 0|1294 / 0 / 0|
|tests-test_run_module_tests.py|18 / 0 / 0|18 / 0 / 0|
|ux5_ledger|42 / 0 / 31|42 / 0 / 31|
|ux5_subscription|76 / 0 / 0|76 / 0 / 0|

兩份清單逐項一致，56 組的測試 ID 與標記串流 SHA-256 均為 `371b024cb9b8ac8a144c177843440ee4d55dbaf999410932c0a9f0598afa857d`。

## 可重跑的逐項對照

在本卡 checkout 的專案虛擬環境執行。實測收集用兩個 Git archive，各組分開執行 `python -B -m pytest --collect-only -q -p no:cacheprovider -p inventory_plugin`，設定 `PYTHONPATH=.:apps/api/src`，每側四組並行。下方改用完整 clone 方便接續收據測試，並循序列印同一清單。每組的檔名按命令參數產生，測試 ID 依收集順序，移除每列末尾空白，以 LF 換行。只在隔離副本建立臨時插件。原始 nodeid 有 14 列參數含隨收集重建的 UUID（payables 和 db-payables 各 4、matching 和 db-matching 各 1、pricing 4）。只在上述三個測試函式的清單輸出以 `<uuid4>` 表示隨機值，保留其餘參數、順序、次數與標記，未改測試。

```bash
set -eu
base=991d0cf8cdb4fe0717008e928b6dc0a28cfb1599
p="$PWD/docs/ops/ci-quick-full-split.patch"
tmp=$(mktemp -d)
for side in before after; do
  git clone -q --local --no-checkout . "$tmp/$side"
  (
    cd "$tmp/$side"
    git checkout -q --detach "$base"
    if [ "$side" = after ]; then
      git apply --check "$p"
      git apply "$p"
      git diff --check
      git apply --reverse --check "$p"
    fi
    cat > inventory_plugin.py <<'PY'
def pytest_collection_finish(session):
    for item in session.items:
        skip = item.get_closest_marker("skip") or item.get_closest_marker("skipif")
        print("ITEM", item.nodeid, "SKIPMARK" if skip else "",
              "XFAILMARK" if item.get_closest_marker("xfail") else "")
PY
    PYTHONPATH=.:apps/api/src python -B - <<'PY' > ../"$side".list
import ast, re, subprocess, sys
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
for key, paths in sorted(groups.items()):
    result = subprocess.check_output([sys.executable, "-B", "-m", "pytest", "--collect-only",
                                      "-q", "-p", "no:cacheprovider", "-p", "inventory_plugin",
                                      *paths], text=True)
    items = [s.rstrip() for s in result.splitlines() if s.startswith("ITEM ")]
    assert items
    for item in items:
        print(key, stable(item))
PY
  )
done
cmp "$tmp/before.list" "$tmp/after.list"
sha256sum "$tmp/"*.list
(cd "$tmp" && python - <<'PY'
from pathlib import Path
import yaml
def workflow(root):
 return yaml.load((Path(root)/'.github/workflows/ci.yml').read_text(),Loader=yaml.BaseLoader)
base,new=workflow('before'),workflow('after')
quick=new['jobs'].pop('quick-checks')
assert quick['if']=="github.event_name == 'pull_request'"
for job in new['jobs'].values():
 assert job.pop('if')=="github.event_name != 'pull_request'"
assert base==new
print('full jobs, triggers and concurrency identical')
def files(root):
 return sorted(str(p.relative_to(root)) for pat in ['apps/admin/tests/*.test.mjs','apps/admin/tests/workbench-return-focus.mjs','apps/admin/tests/recovery-return-focus.mjs','apps/admin/tests/research-revision-validation.mjs','tests/modules/*/ux5-*.test.mjs'] for p in Path(root).glob(pat))
assert files('before')==files('after')
print(len(files('before')), 'Node files')
PY
)
```


## 實跑與未驗項

- 退修後補丁在 991d0cf8 與 5be3f5a4 各以臨時索引執行 `git read-tree <ref>`、`git apply --cached --check`、正套、反向檢查、反套及 `git diff --cached --exit-code <ref>`，均退出 0。兩版套用後的 workflow 與 UAT blob 均與 991d0cf8 的隔離測試提交相同。隔離提交僅供本機測試，重建時須在完整 clone 將套用結果提交，讓收據測試讀到兩份檔案。
- 本輪只在原補丁的名單測試加入 `assert set(policy["quick_checks"]) <= set(names)`，確保設定內每個快速工作都有對應工作。重新比對 YAML 和 138 個 Node 檔相同，兩側 `python -B -m pytest --collect-only -q -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py` 各收集 50 個相同 ID。隔離提交 `f20f3254be4667b97dae9dcd39f2e94806a72bbc` 設定 `GITHUB_ACTIONS=true PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH=.:apps/api/src` 執行下方兩條 pytest 命令，必要名單 1 passed，全檔 50 passed、2 項棄用警告（374.41 秒），均退出 0，skip 與 xfail 均為 0。
- 以下是首輪補丁 `bd3991070a7727bc56a174f2cfd26d074e47264ea50d2ecdc5e51d0b30a80173` 的紀錄。本輪未重新收集其餘未變動的測試。
- 前後各 56 組收集命令均退出 0，清單對照通過。模組分組包含同名測試檔，必須分程序。PG16 依 workflow 內 56 個 TARGETS 按模組分組。
- 下列 UAT 命令在原 workflow 及套用版執行。原版 50 passed，跳過 0，xfail 0，退出 0。套用版在完整本機 clone 從基底套用並建立隔離提交，必要名單 1 passed，退出 0。整份首次 49 passed、1 failed，checkout 測試的 pair 子程序逾時 30 秒，退出 1。同一提交用 `python -B -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py::test_checkout_and_pair_across_tool_product_and_mixed_commits` 重跑 1 passed，退出 0。同版完整重跑 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH=.:apps/api/src python -B -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py`，50 passed、跳過 0、xfail 0、2 項棄用警告，退出 0。
- 另一次早期試跑的 archive 只將兩個差異檔納入 Git，43 passed、6 errors（git show 無 receipt.py）、1 failed（PG16 替身逾時 60 秒），退出 1。已改以完整 clone 核對。未調整逾時或略過規則。
- 執行期間 dev 前進至 `5be3f5a444ff74f5df0a9fc0d9a275f8443db629`，補丁的兩個來源檔沒有漂移，臨時索引 `git read-tree` 後 `git apply --cached --check` 通過。該版有新增 recovery 測試，不沿用本表數字，母卡切換前須在實際新基底重新比對。
- 未執行整套代管模組、PG、瀏覽器、Node 或 GitHub Actions。除上述實跑外，**執行期 skip、xfail 及通過數均未量測**。完整測試收集相同無法證明執行期結果相同。此 VM 不起產品服務、瀏覽器伺服器或 Compose。UAT 結構案例用模擬收據及替身驗證失敗、略過和缺檔處理，不提供真實 E2E 驗收。

## 套用、驗證及單獨回退

1. 本開發卡合併後，把合併版本、補丁雜湊、審查結果與剩餘條件交回母卡 Step C。維持 #633 的派工器門檻，核實現役含 3f31a4c2、核准後觸發及同 SHA 必要名單檢查。另請維運核實 rollout、merged_recovery 與 followup 不會把 skipped 視為完成。
2. 母卡取得 UX4-UAT、UX5-UAT 的 ci.yml 單一寫入交接後，在最新 dev 專用分支核對基底漂移。先確認選案程式與測試已合併，再按下列方式套用。兩檔必須一起變更。補丁 SHA-256 為 `510a2a446266a71ab6605e9e12c42871008d2f79d595c1beb405f0f1a0f2a737`。

```bash
patch=docs/ops/ci-quick-full-split.patch
sha256sum "$patch"
git apply --check "$patch" && git apply "$patch"
git diff --check
export PYTHONPATH=.:apps/api/src
python -B -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py::test_the_merge_gate_lists_exactly_the_full_check_jobs
python -B -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py
git apply --reverse --check "$patch"
```

3. `test_one_candidate_job_without_path_routing` 原先禁止 ux5-uat 的所有工作層 if。補丁改為逐一要求完整工作只有精確的非 PR 條件，快檢只有 PR 條件，並檢查觸發集合、候選 checkout、命令及必要名單。保留無路徑分流、無 needs、無容錯和 UAT 步驟限制。測試名稱與收集數不變。
4. PR 的 quick-checks 用 ubuntu-24.04、PG16 工具及既有離線模組模式。僅快檢 CLI 子程序移除 GITHUB_ACTIONS，不冒用 GITHUB_JOB。這使既有 hosted-only fixture 走本機分支，可能略過代管專屬案例，亦不簽發代管 audit receipt。原因是 recovery 的 governance persistence、migration、restore drill 限 `contracts-and-documentation`，其他工作下 ops subflow 要求 PG16，audit 代管 PR 收據另需合併提交綁定。完整工作保留原環境、演練、PG16 零略過、UAT 和 Windows 收證。快速結果不能抵免任何完整工作。
5. 母卡用獨立 PR 送審。核准後 workflow_dispatch 必須對同一 head SHA 實跑，六項皆 completed/success 才能合併。無卡 PR 須手動觸發。切換前取消補丁可用 `git apply --reverse "$patch"`，切換後另開 PR `git revert <只含切換的合併提交>`（雙親合併指定 `-m 1`），同時還原 workflow 與 UAT 斷言。保留選案修正和派工器門檻，重驗 PR 六項。
6. 待母卡補齊手動、push main、取消規則及三張真實卡紀錄。逐卡列出 PR、候選 SHA、快速 run 與分鐘、核准時刻、唯一同版完整 run 與六項結論、合併 SHA、切換前後總執行分鐘、JUnit 與 TAP 的實際收集／略過／xfail。以上 GitHub 行為尚未在套用版實跑，`operational_acceptance_sha` 留空。此卡不改服務、現役設定、資料庫 schema 或畫面。
