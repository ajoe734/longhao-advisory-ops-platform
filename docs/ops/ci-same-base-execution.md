# CI 切換前後的同基底完整實跑對照

**目前結論是 `INCOMPLETE`：切換後一側已逐案驗證，切換前一側還沒有完整檢查的執行原件，因此不能宣稱兩側實跑相同。** 兩側的程式樹與案例清單已證明只差原切換內容。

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

## 目前的逐項結果

切換後的原件是 [run 52243763454](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52243763454)，事件 `workflow_dispatch`，第 1 次執行。六項工作的 head SHA 和日誌內的實際 checkout 都是 `e923b6f1`。

每格依序是收集、實跑、通過、略過、xfail。

|完整工作|切換前收集|切換前實跑|切換後|切換後 job|
|---|---|---|---|---|
|contracts-and-documentation（36 組）|7601|缺|7601 / 7601 / 7489 / 0 / 112|161559010002|
|ux5-uat，pytest|1317|缺|1317 / 1317 / 1317 / 0 / 0|161559010132|
|ux5-uat，Node|—|缺|3719 / 3719 / 3719 / 0 / 0|161559010132|
|ux5-uat，12 份瀏覽器收據|—|缺|11 份通過，1 份反例如預期失敗|161559010132|
|database-runtime-and-isolation（19 組、56 檔）|1625|缺|1625 / 1625 / 1625 / 0 / 0|161559009722|
|ux5-browser-evidence (ubuntu-latest, chrome, refund)|—|缺|選定 5 案，5 案通過|161559010195|
|ux5-browser-evidence (windows-latest, msedge, refund)|—|缺|選定 5 案，5 案通過|161559010186|
|ux5-browser-evidence (ubuntu-latest, chrome, diagnostics)|—|缺|選定 6 案，6 案通過|161559009899|

- 兩側的 pytest 案例清單完全相同，共 56 組。清單在兩個原生工作樹依序收集，Python 3.12.3、pytest 9.2.0。
- 切換後 72 個分組全部通過驗證。切換前缺件，所以「逐案相同」目前是 0/72。
- PG16 的服務與 initdb 都回報 `server_version_num=160016`。JUnit 的 1625 個案例與收集清單、日誌的 56 列逐檔計數一致。

工具版本與產品版本分開記錄，不列入相同與否的判定。切換後的 Linux 工作使用 Python 3.12.16，Windows 使用 3.12.10。有安裝 Node 的工作都是 22.23.5。映像版本與上傳檔摘要在 `report.json`。

原件放在主工作目錄的 `.artifacts/ci-full-check-after-review-20261227-dev-4-evidence`，不進版控：`report.json` 有每個原件的 SHA-256，`table.md` 是完整的 72 列對照表。`run.json` 取自先前保存的 GitHub 執行清單，是其中該次執行的原始物件。

## 還缺什麼

缺的是 `ci.yml` 在 `2a3368bc` 上的一次 `workflow_dispatch` 完整執行，以及它的原件。這次執行包含 Windows 矩陣與代管 PG16，不能用本機結果代替。

2026-12-29T16:16:58Z 以唯讀 `gh run list` 查詢，基底 SHA 沒有任何 `ci.yml` 執行，`claude2/ci-same-base-before-2a3368bc` 分支也沒有任何執行。同一種查詢能找到切換後的 run 52243763454，所以不是查詢失效。這個遠端分支正好指向基底，可以直接用來觸發，不必再推送；建立者未查明。

觸發屬外部操作，前一輪 worker 的觸發指令遭拒，沒有執行，須由 Supervisor 觸發或明確授權。觸發前再查一次，仍沒有執行才觸發。切換後那次從建立到完成約 51 分鐘。

```bash
sha=2a3368bcf5ddd06321de397378f39c1f663351a5
branch=claude2/ci-same-base-before-2a3368bc
gh run list --commit "$sha" --workflow ci.yml --json databaseId,event,headSha,attempt,status,conclusion
gh workflow run ci.yml --ref "$branch"
```

完成後把原件存成下列名稱。切換後一側的原件已依相同格式存好。

```bash
run=<執行編號>
api=repos/ajoe734/longhao-advisory-ops-platform/actions
side=.artifacts/ci-full-check-after-review-20261227-dev-4-evidence/before
mkdir -p "$side/logs" "$side/artifacts"
gh api "$api/runs/$run" > "$side/run.json"
gh api "$api/runs/$run/jobs?filter=all&per_page=100" > "$side/jobs.json"
for job in $(jq -r '.jobs[] | select(.conclusion != "skipped") | .id' "$side/jobs.json"); do
  gh api --allow-escape-sequences "$api/jobs/$job/logs" > "$side/logs/$job.log"
done
gh run download "$run" -D "$side/artifacts"
```

## 重跑驗證

`before/inventory.json` 與 `after/inventory.json` 已存在，補上原件後只需執行第二個指令。第一個指令用來重建清單，`--checkout` 必須是該側 SHA 的乾淨工作樹。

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

- **執行：** 必須是該 SHA 的 `workflow_dispatch`，且是第 1 次執行。重試過的執行不收，要對同一個 SHA 重新觸發。
- **工作：** 名稱須與該側 `ci.yml` 和必要檢查名單一致，不得缺少、重複、略過或失敗。步驟也逐一核對。
- **pytest：** 用進度字元把每個結果對回收集清單，再核對摘要與分組計數。兩側比較案例名稱與結果，總數相同但案例不同也會失敗。
- **Node：** 比較每個測試名稱與結果，並核對 TAP 總數。
- **PG16：** 比對 JUnit、日誌、`TARGETS` 與收集清單，版本須為 16。
- **瀏覽器：** 收據須綁定該 SHA、執行編號與頻道，且收據和截圖的摘要都要相符。

[測試](../../tests/test_verify_ci_same_base.py)以真實 Git 提交、模擬的 GitHub 原件與真實 pytest 執行，共 157 項通過。其中 58 種錯誤分別套用到兩側，12 種缺件分別套用到兩側，都不會得到 `MATCH`。另外拿切換後的真實原件冒充切換前，結果是 `MISMATCH`，退出 1。

## 驗收對照

|驗收項|依據與位置|結果|未驗項與限制|
|---|---|---|---|
|同一完整基底，兩側僅有原切換內容|`compare_trees`|通過，五檔，重建的 tree 相同|無|
|完整工作兩側實跑並逐項對照|`verify`、`table.md`|**未完成**。切換後 72 組通過，兩側清單相同|缺切換前的執行原件|
|瀏覽器矩陣與 PG16 綁定實際版本|`Side.browser_check`、`Side.postgres_group`|**未完成**。切換後通過|同上|
|缺項、錯版、漏跑、失敗不得通過|上述測試|157 passed，退出 0|`ci.yml` 目前沒有工作會執行這個測試檔，本卡不得改 `ci.yml`，須在本機執行|
|沿用已核實實卡與歷史反證|下節|已沿用，未重收|無|
|獨立審查與同版必要 CI|候選流程|尚未交審|待切換前原件補齊|

## 沿用的紀錄與保留的不符合項

- 六張實卡沿用 [ci-quick-full-rollout.md](ci-quick-full-rollout.md)，沒有重收。每次推送平均 57.7 分鐘，改制前 58.7 分鐘，沒有明顯下降。
- 四個歷史 job 的 PG16 檔數以勘誤後的 `files=56` 為準。
- 母卡第 10 項仍不符合：2026-12-27T03:47:30Z 停機換版時有工作中斷的紀錄。歷史不能重演或補簽，由母卡取得具名的治理判定。
- #684 的 run 52181407679 與 #672 的 run 52243763454 計數相同，但依母卡報告，#684 實際 checkout 的 `1e3f7c6f` 與基底差三個派工器檔案。它只是近同基底的歷史參考，不能當作本頁的切換前一側。
