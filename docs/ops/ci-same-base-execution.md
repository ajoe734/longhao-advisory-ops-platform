# CI 切換前後的同基底完整實跑對照

**正式結果為 `MISMATCH`，退出 1。72 組中有 71 組逐案相同，切換前 CRM 跨月案例失敗，母卡第 6 項仍未通過。**

本頁由 `CI-FULL-CHECK-AFTER-REVIEW-20261227-DEV-4` 整理，接回母卡 `CI-FULL-CHECK-AFTER-REVIEW-20261227` 驗收第 6 項。本頁與驗證器都不登錄 `operational_acceptance_sha`。流程說明見 [ci-quick-full-split.md](ci-quick-full-split.md)。

## 比對哪兩個版本

|角色|完整 SHA|說明|
|---|---|---|
|切換前|`2a3368bcf5ddd06321de397378f39c1f663351a5`|固定基底，含 #684、#687|
|切換後|`e923b6f144f85c149770896a265ee995e20171ba`|#672 已審的 head|
|原切換提交|`04403c090d633c0a865cdd1f23fa7d3928461351`|#672 合併到 dev 的 squash 提交|

不能直接拿 `04403c09` 和基底比，因為合併前 dev 已多了其他變更。驗證器把 `04403c09` 自己的增量套到基底的暫存索引，得到的 tree 等於切換後的 tree `00756e2a0b6d17d7c811ef56e56078ba2fed2867`（基底 tree 為 `e59c999c9f4dd0d030322dfbd6ae7c35b465846d`）。兩側只差下列五檔：

|檔案|切換前 blob|切換後 blob|
|---|---|---|
|.github/workflows/ci.yml|`f330f44ea4ba`|`8ab94e856584`|
|docs/ops/ci-quick-full-split.md|`c9949824796f`|`eeb76f3ae9a7`|
|docs/ops/ci-quick-full-split.patch|`717ba0f128cc`|已刪除|
|tests/e2e/ux5_uat/README.md|`e750e82ee781`|`779d5c66dd93`|
|tests/e2e/ux5_uat/test_ci_integration.py|`f4bd146d4481`|`66d9c9d6fc16`|

`ci.yml` 移除 `quick-checks` 與四個工作的事件條件後，兩側的 YAML 內容相同。

## 同基底逐項結果

[切換前 52565725682](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52565725682) 失敗，[切換後 52243763454](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52243763454) 成功。均為 `workflow_dispatch` 第一次執行，各六項工作的 head 與實際 checkout 都符合上表。每格為收集 / 實跑 / 通過 / 略過 / xfail，另列失敗。瀏覽器共用 355 案清單，未選取的案例不算略過。

|完整工作|切換前|切換後|前 / 後 job|
|---|---|---|---|
|contracts-and-documentation（36 組）|7601 / 7601 / 7488 / 0 / 112，失敗 1|7601 / 7601 / 7489 / 0 / 112|162644343435 / 161559010002|
|ux5-uat，pytest|1317 / 1317 / 1317 / 0 / 0|1317 / 1317 / 1317 / 0 / 0|162644343662 / 161559010132|
|ux5-uat，Node|3719 / 3719 / 3719 / 0 / 0|3719 / 3719 / 3719 / 0 / 0|同上|
|ux5-uat，12 份瀏覽器收據|11 通過，1 預期反例失敗|11 通過，1 預期反例失敗|同上|
|database-runtime-and-isolation（19 組、56 檔）|1625 / 1625 / 1625 / 0 / 0|1625 / 1625 / 1625 / 0 / 0|162644343446 / 161559009722|
|ux5-browser-evidence (ubuntu-latest, chrome, refund)|355 / 5 / 5 / 0 / 0|355 / 5 / 5 / 0 / 0|162644343307 / 161559010195|
|ux5-browser-evidence (windows-latest, msedge, refund)|355 / 5 / 5 / 0 / 0|355 / 5 / 5 / 0 / 0|162644342763 / 161559010186|
|ux5-browser-evidence (ubuntu-latest, chrome, diagnostics)|355 / 6 / 6 / 0 / 0|355 / 6 / 6 / 0 / 0|162644343445 / 161559009899|

兩側 pytest 清單共 56 組，在原生工作樹依序收集（Python 3.12.3、pytest 9.2.0）。兩側 PG16 服務與 initdb 都是 160016，JUnit、日誌與清單逐案相符。代管 Linux 使用 Python 3.12.16，Windows 使用 3.12.10，安裝 Node 的工作使用 22.23.5。

## 失敗定位與重現

[前側 job 162644343435](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52565725682/job/162644343435) 的 qa 收集並執行 597 案，596 通過、1 失敗，無 skip 或 xfail。後側 597 案全過。差異是同一案例的 failed 和 passed 兩筆結果。前側模組步驟失敗後，平台自檢、admin build、公開倉庫檢查、十四工作樹派工計畫驗證、空白檢查均略過。這五步不計入 pytest skip。

`qa/test_ux_v4_crm.py:211–261` 的測試用 UTC 現在時間建立六筆指派，推進兩天才處理舊規則的新指派。基底的 `apps/api/src/modules/crm/ux_sources.py:321` 傳入當次生成時間，`source_policy.cohort_key` 透過 `cohort_month` 依 Asia/Taipei 分月。`source_cohorts` 按完整分群鍵彙總。再推進十天查報表不會改寫指派月份。

|隔離程序 UTC 時鐘（取 hosted qa 所在小時）|台北生成日期|規則 1 分母|規則 2 分母|第 261 行|
|---|---|---|---|---|
|2026-12-28 07:00|12/28 → 12/30|12 月 7|12 月 1|1 passed，退出 0|
|2026-12-29 17:00|12/30 → 01/01|12 月 6、1 月 1|1 月 1|1 failed，退出 1|

在切換前完整 SHA 的乾淨原生工作樹中依序執行。只固定測試時鐘和 `plugin.register` 建立 `SyntheticSourceInputs` 時的時鐘，列印原呼叫回應，保留真實生成、分群與斷言。Supervisor 先前退出 130 的嘗試未計入。此反例已由 #735（dev `b989815019f4606d9bb993c9b1b41913a5886f5d`）修正，測試改用固定時鐘，分開驗證月內與跨年期望。固定基底不含該修正，切換前的失敗與 `MISMATCH` 照舊保留。本卡不改 QA、比較版本或重觸發 run。

```bash
for stamp in "28 07" "29 17"; do
  PYTHONPATH=.:apps/api/src python - $stamp <<'PY'
from datetime import datetime, timezone
import sys, pytest
class Fixed(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, int(sys.argv[1]), int(sys.argv[2]), tzinfo=timezone.utc).astimezone(tz)
def pytest_runtest_setup(item):
    import modules.crm.plugin as plugin
    item.module.datetime = Fixed
    plugin.utc_now = lambda: Fixed.now(timezone.utc)
    call = item.module.call
    def trace(*args, **kwargs):
        response = call(*args, **kwargs)
        if args[3].endswith("/cohorts"):
            print([(r["month"], r["rule_number"], r["denominator"], r["success_rate"])
                   for r in response.body["cohorts"]])
        return response
    item.module.call = trace
sys.exit(pytest.main(["-s", "-q", "qa/test_ux_v4_crm.py::test_rule_simulation_independent_approval_and_historic_cohorts", "--tb=short", "-vv"], plugins=[sys.modules[__name__]]))
PY
  echo "$stamp rc=$?"
done
```

## 收件與驗證器回歸

主工作目錄下的 `.artifacts/ci-full-check-after-review-20261227-dev-4-evidence/` 保存原件、`cohorts-28.log`、`cohorts-29.log` 和 `verifier-tests.log`。保留原 inventory 及 after。before 取自 Supervisor 移交的九份檔案，逐一核對 `supervisor-handoff.json`。與同層 `ci-full-check-after-review-20261227-dev-4-incoming-52565725682-1/` 比對，run 和 jobs JSON 等值，六份日誌統一換行並去掉尾端空白後相同。五份 ZIP 按 `artifact-index.json` 的 ID 核對 GitHub SHA-256 後解壓，逐檔比對收件內容。移交清單中的缺件描述保留收件當時狀態。

- 原工具 `1c2e9fcf0dbe0d619346a94e5f011922999d106a` 合入 `5d055e73277277ebc75590af510a9d9583d0ca24`。首次正式 verify 退出 1，`checkpoint.json` 僅報 run failure，0/72 可比。新增失敗與缺件並存測試在舊工具未能找出缺件。
- `60dfb90359c194494b6923e6635cff4b941660f9` 將版本與執行身分核對和結論檢查分開。已綁定的失敗工作繼續讀日誌，保留失敗及缺件。正式 verify 退出 1，71/72 相同，無缺件。`report.json` 含工具版本、原件與各組案例摘要，SHA-256 為 `ae9f3968795d4754421e3f2290ea8ca5d6919edb9b561b3ca8ad4e7cd52bb008`。`table.md` 列出 72 組。
- `python -m pytest -q tests/test_verify_ci_same_base.py --tb=short` 退出 0，原 157 項及新增 1 項全過。模擬原件只供驗證器回歸。未變更產品契約、資料庫、畫面、部署設定或共享工作流程。

## 候選 e5868744 的完整檢查失敗與本次增量

候選 `e586874427dc24adcd49007ed7f6635cbfbb9cc4`（#740）已獲獨審核准，但同版完整檢查 [52642382144](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52642382144) 失敗。六項完整工作中五項成功，只有 [contracts-and-documentation，job 162907142275](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52642382144/job/162907142275) 失敗。

- 34 個模組分組中 33 組退出 0。qa 收集並執行 630 案，629 通過、1 失敗，無 skip 或 xfail。
- 唯一失敗是 `qa/test_ux_v4_crm.py::test_rule_simulation_independent_approval_and_historic_cohorts` 第 261 行：規則 1 預期分母 7，實際拆成 6 和 1。這與上節同屬跨月分組，沒有其他失敗案例。
- 模組步驟失敗後，平台自檢、admin build、公開倉庫檢查、派工計畫驗證、空白檢查均略過，該候選沒有這五步的代管結果。

修正方式是在原分支正常合併 dev `b9898150`，合併提交為 `c43d0b149c5d4ad713964f3ba0dfe71685ce99f5`。相對 `e5868744` 只多了 #735 的 `qa/test_ux_v4_crm.py` 和本頁更新，驗證器與其測試沒有變更。與 dev 的差異仍只有本卡三個檔案。

在 `c43d0b149c5d4ad713964f3ba0dfe71685ce99f5` 本機依序執行（Python 3.12.3），輸出存於原件目錄的 `claude-merge-tests.log`：

|檢查|實跑|通過|失敗|略過|退出碼|
|---|---|---|---|---|---|
|`tests/test_verify_ci_same_base.py`|158|158|0|0|0|
|`qa/test_ux_v4_crm.py`，含月內與跨年兩組|8|8|0|0|0|
|`e5868744` 版的原失敗案例，同一份產品碼，2026-12-30 時鐘|1|0|1|0|1|

以原件重跑 `verify` 仍退出 1，`MISMATCH`，71/72 相同，報告 SHA-256 與上節的 `report.json` 相同。原件沒有重收。

## 重跑驗證

`before/inventory.json` 與 `after/inventory.json` 已存在，只需執行第二個指令。第一個指令用來重建清單，`--checkout` 必須是該側 SHA 的乾淨工作樹。

```bash
python scripts/verify_ci_same_base.py inventory --checkout <工作樹> --output <side>/inventory.json
python scripts/verify_ci_same_base.py verify --evidence <原件目錄> --report report.json --table table.md
```

|結果|退出碼|意思|
|---|---|---|
|`MATCH`|0|兩側都通過，72 個分組逐案相同|
|`MISMATCH`|1|版本錯誤、工作失敗或漏跑、重複計數、內容不符|
|`INCOMPLETE`|2|缺原件，其餘沒有發現矛盾|

[驗證器](../../scripts/verify_ci_same_base.py)只讀原件與 Git 提交，不觸發檢查，也不產生收據。三個 SHA 寫死在程式內，不能從命令列換成相近的基底。它核對：

- **執行：** 必須是該 SHA 的 `workflow_dispatch`，且是第 1 次執行。本案不重跑。
- **工作：** 名稱須與該側 `ci.yml` 和必要檢查名單一致，不得缺少、重複、略過或失敗。步驟也逐一核對。
- **pytest：** 用進度字元把每個結果對回收集清單，再核對摘要與分組計數。兩側比較案例名稱與結果，總數相同但案例不同也會失敗。
- **Node：** 比較每個測試名稱與結果，並核對 TAP 總數。
- **PG16：** 比對 JUnit、日誌、`TARGETS` 與收集清單，版本須為 16。
- **瀏覽器：** 收據須綁定該 SHA、執行編號與頻道，且收據和截圖的摘要都要相符。

## 驗收對照

|驗收項|依據與位置|結果|未驗項與限制|
|---|---|---|---|
|同一完整基底，兩側僅有原切換內容|`compare_trees`|通過，五檔，重建的 tree 相同|無|
|完整工作兩側實跑並逐項對照|`verify`、`table.md`|MISMATCH，71/72 相同|前側 qa 失敗，後續五步略過|
|瀏覽器矩陣與 PG16 綁定實際版本|`Side.browser_check`、`Side.postgres_group`|兩側均通過綁定檢查|僅適用於上列 run|
|缺項、錯版、漏跑、失敗不得通過|上述測試|158 passed，退出 0|`ci.yml` 目前沒有工作會執行這個測試檔，本卡不得改 `ci.yml`，須在本機執行|
|沿用已核實實卡與歷史反證|下節|已沿用，未重收|無|
|獨立審查與同版必要 CI|候選流程、#740|`e5868744` 獨審核准，完整 CI 失敗，該候選作廢|新 SHA 須重新通過快檢、Antigravity2 獨審及核准後完整 CI，結果以看板為準|

## 沿用的紀錄與保留的不符合項

- 六張實卡沿用 [ci-quick-full-rollout.md](ci-quick-full-rollout.md)，沒有重收。每次推送平均 57.7 分鐘，改制前 58.7 分鐘，沒有明顯下降。
- 四個歷史 job 的 PG16 檔數以勘誤後的 `files=56` 為準。
- 母卡第 10 項仍不符合：2026-12-27T03:47:30Z 停機換版時有工作中斷的紀錄。歷史不能重演或補簽，由母卡取得具名的治理判定。
- #684 的 run 52181407679 與 #672 的 run 52243763454 計數相同，但依母卡報告，#684 實際 checkout 的 `1e3f7c6f` 與基底差三個派工器檔案。它只是近同基底的歷史參考，不能當作本頁的切換前一側。
