# UX5-RESEARCH-DEV-19 研究覆核與簽署收證

本工具接回 [UX5-RESEARCH W01–06](../../project/ux-v5-workpackets/UX5-RESEARCH.md) 與 [M 的差異表](../../tests/modules/research/ux5-research.md)。產品固定為 #681 合併版 `7038daa9aab7cccf21764dd733e3baec71106b9c`。工具以同庫 PR head 或手動派送 SHA 另記，兩個 checkout、建置摘要、run、attempt 必須一致。開工基準 `5f0687d5f4ccc0529e8927d68167ec2ec7a3a50d` 已含 M。原卡的 `operational_acceptance_sha` 保持原值。

母卡 `.artifacts/ux5-research-acceptance-7038daa9/` 的 SHA256SUMS 校驗 24 份原件成功。該清單 SHA-256 為 `0f3b03d4cce56c3eadcad126c12bac5b092ce9562daa6ed5350c0af24a4a5360`，草稿 acceptance-report.md 為 `94423c7b408f4c9bdc3bb42f68938612d70f0ebe5f199fa6937615123fb3dc3f`。其中兩項畫面測試略過，未列入本次實跑。DEV-15 至 18 的宿主、資格、子流程與訊號比較及 #681 的持久化證據沿用。沒有更動產品、API、事件、migration、共用工具、KPI #792 或原卡候選。

## 逐項核對

依 [UC-06](../../docs/ux-v5/text/UC_06.txt)、[UC-07](../../docs/ux-v5/text/UC_07.txt) 及同目錄四份畫面原稿，`node research.mjs plan` 列出每端 51 個必要檢查點、17 個具名狀態、角色、可見文字及 HTTP 條件。兩端各跑全部，依同一順序逐圖核對。每列 JSON 保留同案截至拍攝時的操作序列，含原鍵、If-Match、案件與版次、回覆、角色、DOM、簽署請求／核驗／發布筆數及 PNG 摘要。GET 與瀏覽器端阻擋沒有新命令鍵。

|流程與差異表對應|檢查點與必要結果|
|---|---|
|06-A 原稿、制度與 E01|source-ready 至 freeze 核對原稿摘要、專業與法遵兩道覆核、範圍另版、鍵盤確認。one-review 驗不需法遵的合成政策。insufficient、supplemented 查退回與重新確認。|
|06-B 編修、E01、E02|download 至 recheck 查實際下載稽核、UTF-8 解碼失敗未送出、私密資料 422、未改 409、基底 412、比較後重送與重新覆核。|
|06-C 補件、E01、E02|return 至 resolved 對回同一問題的五個回合。closed 核對不採用同步停止決策。|
|06-D 變更與 E01|changed、revised 顯示修訂的理由和新版。conflict 至 denied 查主管改派、接手重驗及舊承辦人 404。no-analyst 查無人可接手。|
|07-A 確認與 E01|ready 至 published 核對資格、意思、確切包、202 與可讀。identity、revoked、superseded 至 reconfirm 查未核定憑證、撤權與新版重新確認。|
|07-B 原筆與 E01|unknown 至 recovered 用原 correlation 取請求，依同一 ID 查詢，核驗前仍不可讀。failed、retried 查明確未成立後重試。isolated 查摘要不符。|
|07-C 阻塞與 E01|blocked、repaired 核對同一簽章技術恢復。replaced、replacement 查舊依賴停止與新版另簽。|
|07-D 批次與 E01|select 至 partial 查逐項展開、變動失效、重查資格、兩件送出一件排除、逐件回覆及僅一筆發布。|

## 環境與重驗

[工作流](../../.github/workflows/ux5-research-windows.yml) 只在 hosted Windows 啟動 loopback。正式 dist 由 /admin/ 進入，請求交由 M 的 create_app 與 TestClient，不攔截成功回應。每組全新 test runtime、記憶體資料與合成身分。Fixture 沿用 qa/test_ux_v5_research.py 的 Desk、合成資格與假 provider。額外控制限測試程序，含第二覆核政策接點、其他人的併發 HTTP、合成衝突、假資格撤銷、provider 遺失回覆、M08 假儲存逾時及依 M 案例注入重試耗盡。僅系統 tick 處理合成回呼後的發布。未接真實客戶、正式簽署、對外傳送或核定政策。資料庫、跨程序重啟與真實供應商不在這份瀏覽器收據的證明範圍。

在本目錄用 Node 22、Python 3.12 離線檢查。重驗時使用候選上的工具與原 Actions 日誌 Seal 步驟的摘要。

```sh
node --test test_research.mjs
python -B -m unittest -v test_receipt
python -B run_research.py verify --root "$UNPACKED/evidence" \
  --tool-sha "$HEAD_SHA" --run "$RUN_ID" --attempt "$ATTEMPT" --sha256 "$CONSOLE_SHA256"
```

原件為 `ux5-research-<run>-<attempt>`。從 evidence/report.md 點入各端同名 JSON 與 PNG。收據綁定逐列及報告摘要，工具重讀 PNG、核對完整清單並重跑斷言。退出 0 代表兩端必要列均通過，1 代表失敗或未跑，2 代表收證或重驗錯誤。失敗仍保留完整清單，未跑不得拼接其他輪次。摘要不判斷畫面語意，須由未參與開發的 Claude 依原圖核對繁中 1440×900、文字、遮擋、按鈕及操作結果，一輪列出全部缺陷。產品缺陷以原圖、請求、步驟及 M 交原卡。

本卡 PR 和 handoff 記錄實跑版本、命令、退出碼與未驗事項。快檢後交獨審，同 SHA 完整 CI 與合併依看板流程。母卡自行依原生入口登錄 `ux_v5_acceptance_report`。工具不代簽、不變更母卡或正式治理決策。

## 首輪原件與修正

[PR #795 首輪 53206497583/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53206497583) 的工具為 `95ae7933b34fcac953f69b90350ea455e9506004`，快檢 53206497461 通過。Windows 收證逾時，收據 `b008cb85e90a2ece051b8e19cc854fc83302015f3789b9ecca6d49e1c9ea79bf`，Chrome 通過 13、失敗 4、未跑 34，Edge 未跑 51。該輪不通過。首輪工作樹的 Git 預設作者為 Claude2，四個保存點的實作者依 LLM-Agent trailer 均為 Codex。

|觸發與原始檔|修正及重新驗證點|
|---|---|
|scope.json 的原稿沒有決策事件，201 後沒有決策事件提示|以實際「已建立含決策與對客範圍的正式版次」及需重新覆核為準，查 scope 回覆與後續整包。|
|supplemented.json 的回覆使來源摘要改變|改驗送出前最後一次 GET 的 digest，並要求補件前後不同。|
|base.json 只有「比較差異」|先按比較，再驗重新套入與實際新基底。|
|return.json 在收合的歷史與當前問題同時命中文字|所有文字只定位可見節點，仍要通過 innerText 與視窗位置檢查。|
|conflict.png 之後無新列，首輪只在結束時寫瀏覽器資訊，重驗報錯|同一建置分組啟動獨立宿主與瀏覽器，兩端並行。逐組先記錄版本與來源，單組逾時保留未跑並繼續，仍以兩端全部 102 列嚴格判決。|

## 第二輪及改派定位

[53213540708/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53213540708) 工具 `f8e091a9d22e41edca7dd5067a8fc1474508ed48`，收據 `aee8796e567a54a36269353a4dc493efcea864aa22176d31d656aba062decc29`。兩端各 48 過、0 敗、3 未跑，離線 verify 退出 1。首輪四項已雙端通過，單組中斷不影響其餘流程。transfer 兩端都在 conflict 後中斷，assign、takeover、denied 不能算通過。

最小重現為 Fixture.start("transfer") 後依次開承辦人與主管工作頁，以主管讀到的 case_version 對 assignment 送分析師乙，再由乙確認 takeover-confirmation，原人重讀。程序內相同正式路由為 200、201、404。Windows 的 console.txt 顯示 80 秒時 HTTP 主機閒置、Python 在等驅動器，尚無證據指向產品。改由實際表單選人與鍵盤送出，等畫面顯示接手需求。實際 HTTP 內容由宿主保留，驅動器不再重讀未使用的 response body。新增測試核對主管實際版本、合格清單、接手人與重讀結果。已用第二輪原件離線重驗全部 96 筆既有通過列及新增的簽署與批次比對，仍嚴格拒絕缺六列的整輪。

## 第三輪及資格查詢定位

[53214709338](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53214709338) 的兩次執行都使用工具 `62e2f8a4fbe97d91cbba494b6bf85e1cb2839d78`。各自離線 verify 退出 1。兩端的 assign、takeover、denied 在兩次都實跑通過。下列兩包各自保留，未合併。

|執行及收據 SHA-256|舊版觸發、證據與修正|
|---|---|
|1　`ba84da5f90c01ee5f13c392a32c9e8ca64b86ffb4ad81eac7c8ce0d77b1fd78d`|Edge 51 過，Chrome 47 過、1 敗、3 未跑。chrome/select.json 首次顯示 ui_unexpected_error，無研究 HTTP 紀錄。以 Fixture.start("batch") 建三件，使用合成 analyst-signer 讀主版本，程序內 3 次 200、未有副作用。第 2 次整輪重跑兩端都通過批次，首次錯誤原因尚未確定。增加 requestfailed 的路徑和錯誤類型以利定位，不重送成功取代失敗。|
|2　`52252e6dbd5e2a16d1a48b73524c592a992fea5dde72d6aedb85edabca7b92fd`|兩端各 50 過、1 敗。retried.json 於原筆已明確失敗後按返回重試，重新讀版為 200，但未觸發下一筆 work-items。SignWorkspace.tsx 的查詢鍵在可操作前就掛載，按鍵可能無效。scenario.check 改等查詢鍵可用、送出鍵盤操作並等指定版本的本人資格 HTTP 200，再驗預覽。|

checkSigning 現在於每次送出後切開紀錄，每筆均需本人兩次成功的資格查詢夾住當次整包預覽。以兩次原件的 58 筆含簽署請求的紀錄試跑此函式，另測缺查詢、挪用前次、錯序、異人和 403。ready 和 reconfirm 的取景移到勾選、合成供應商及實際修訂段落，保留整包內容及摘要斷言。
