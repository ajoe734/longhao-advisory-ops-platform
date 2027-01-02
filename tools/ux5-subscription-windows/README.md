# UX5-SUBSCRIPTION-DEV-10 · S04 雙尺寸 Windows Chrome 收證

受測產品固定為 [#794 合併版](https://github.com/ajoe734/longhao-advisory-ops-platform/commit/72ec973a42b4e3a4f9af4533e1ce490bb896a286) `72ec973a42b4e3a4f9af4533e1ce490bb896a286`（M）。[工作流](../../.github/workflows/ux5-subscription-windows.yml) 分開 checkout 產品和工具。工具取同庫 PR 的 head 或手動派送的完整 SHA。每次執行分列產品、工具、run 和 attempt，核對兩個工作樹的 HEAD 與乾淨狀態，並在版面測試前後、補拍後核對同一份建置摘要。

接回 [UX5-SUBSCRIPTION 工作包](../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 和[母卡 §11.84](../../tests/modules/ux5_subscription/ux5-subflow-behavior.md)。工具候選、同輪 Windows 原件、退出碼及快檢結果見本卡 PR 與 handoff。審查時以該候選和該次執行的原件為準。原卡分工仍須核對 M 並正式登錄 `operational_acceptance_sha`、`ux_v5_acceptance_report`，本卡不代登錄。

## 如何判讀

`collect`、`verify`、`verdict` 使用相同判決。任一尺寸的失敗或未執行都會使工作流失敗。工作流在收證失敗後仍重驗收據、檢查 checkout、上傳全部已產生的檔案，最後再執行判決。

|退出碼|判定|
|---|---|
|0|工具檢查通過，原版面測試兩案與專屬狀態 26 列全部通過|
|1|產品有 `failed`，或有 `not_run`（包括略過、缺少整個狀態）。兩者並存時總判決為 `failed`，逐列保留各自分類|
|2|工具或原件有誤，例如混版、缺圖、錯誤摘要、無法重算或 TAP 自相矛盾。不得據此判定產品通過|

先看產物 `ux5-subscription-chrome-<run>-<attempt>` 的 `evidence/report.md`，再按尺寸、狀態核對下列檔案。

- `revisions.txt`、`console.txt`、`verify.txt` 位於產物根目錄。收據摘要另取自同一輪 Actions 的 Collect 日誌。
- `evidence/receipt.json` 含兩種判決、失敗原因、步驟、逐項斷言、逐圖及各原件 SHA-256。`run.json`、`driver.json`、`browser.json` 記錄執行身分、建置、退出碼與瀏覽器。
- `evidence/layout.tap` 與 `layout-<M>/` 來自未改動的[產品測試](../../apps/admin/tests/subscription-layout.test.mjs)。1440×900、1280×800 各 13 張 PNG，另驗鍵盤操作、焦點、轉派成功與 403、412、503、斷線查回。原測試若中途失敗，保留 TAP 及已產生的圖並列出缺件。
- `evidence/<狀態>-<寬度>.json` 各有 `steps`、`calls`、`shots` 和錯誤。記錄瀏覽器實際 API 方法、路徑、請求內容、HTTP 狀態和回應 JSON，排除授權標頭與身分目錄。圖名為 `<狀態>-<寬度>-<步驟>.png`。僅在語意相容的同尺寸版面圖（`denied -> S04.2-denied`、`website -> S04.1-website-unknown`、`parallel -> S04.3-termination`）或無操作介入的同一截圖階段位元相同時，才按摘要指向原圖。兩個狀態不能共用一張圖；`capacity` 三步（`none`、`later`、`consented`）必須各自持有獨立原圖與不同摘要。等待逾時留下失敗畫面及最後操作，繼續下一案。

## 每個尺寸的 13 個專屬狀態

依[畫面清單](../../project/reviews/2026-12-15-ux5/screen-acceptance.json)的 `specific_states` 順序，每案在新瀏覽器情境操作。兩種尺寸各有 27 個截圖步驟，逐步核對角色、路徑、可見文字、控制項、視窗、`zh-TW`、`zh-Hant`、`Asia/Taipei`。原版面測試使用繁中頁面情境，原生日期欄依 Chrome 介面語言顯示。補拍另設瀏覽器語言為繁中。

|畫面|狀態與檔名前綴|必要觀察|
|---|---|---|
|S04.1|正常自動推進 `auto`|無阻塞，等待服務起始，到期自動重驗，無手動通過鈕|
|S04.1|款項待查 `payment`|只有財會收款阻塞，帶原款項 ID，提示勿再付款，不揭露 AML 原因|
|S04.1|簽署結果未知 `signature`|查原簽署事件、最後查詢時間，查明前不能重簽|
|S04.1|前台未開通 `website`|內部權益有效，網站待查原回執，無須再簽或付款|
|S04.1|資料載入錯誤 `outage`|同一申辦由 200 轉 503 再恢復 200，錯誤時保留最後成功時點|
|S04.2|待決定 `undecided`|待決原因、三種選擇，未選不能送出|
|S04.2|客戶更新條件 `changed`|版本 7 轉 10，保留草稿，重載前禁止送出|
|S04.2|暫無合格容量 `capacity`|沒有可行安排與較晚起始空同意證據時均顯示「目前無法確認承接，暫不顯示承接通知。」、禁止「公司可提供您申辦的服務」等肯定承諾且停用承接鈕；填妥未來起始與同意證據後顯示完整起始通知且按鈕可用；三步零 POST|
|S04.2|無權限 `denied`|等待原案 GET 200 和「轉授權角色接手」可用，無決定權，財會不得替代承接|
|S04.3|等待客戶同意 `consent`|新費用尚未生效，原服務有效，可取消新價|
|S04.3|終止已生效，退款待查 `refund`|權益截止，退款可查，沒有恢復服務操作|
|S04.3|續約尚未開始 `upcoming`|舊期間與新期間各自顯示日期、使用及等待狀態|
|S04.3|原契約仍並行 `parallel`|單約終止仍保留另一契約的有效權益|

## 離線重驗

使用 Node 22.23.5、Python 3.12、`PyYAML==6.0.3`、`jsonschema==4.26.0`。下列檢查不啟動瀏覽器或服務。在工具 checkout 根目錄執行。如有獨立產品 checkout，將 `PRODUCT_ROOT` 設為 M 的絕對路徑。

```sh
cd tools/ux5-subscription-windows
node --check subscription.mjs
node --test test_subscription.mjs
python3 -B -m unittest -v test_receipt
```

瀏覽器僅由託管 Windows 工作流執行。同庫對 dev 的 PR 改動本目錄或工作流會自動觸發，也可在 Actions 手動派送。獨立重驗時，在同一工具 SHA 的儲存庫根目錄，從該輪 Actions 記錄取得 `TOOL`、`RUN`、`ATTEMPT` 和 Collect 印出的 `Receipt SHA256`（`DIGEST`）。下載時只選該輪產物，另核對 GitHub 回報的 ZIP 摘要。

```sh
M=72ec973a42b4e3a4f9af4533e1ce490bb896a286
test "$(git rev-parse HEAD)" = "$TOOL" || exit 2
OUT=$(mktemp -d)
gh run download "$RUN" -n "ux5-subscription-chrome-$RUN-$ATTEMPT" -D "$OUT"
python3 -B tools/ux5-subscription-windows/run_subscription.py verdict \
  --output "$OUT/evidence" --product-sha "$M" --tool-sha "$TOOL" \
  --run "$RUN" --attempt "$ATTEMPT" --sha256 "$DIGEST"
```

## 修復及證據對照

接續 DEV-9 合併 `5f0687d5f4ccc0529e8927d68167ec2ec7a3a50d` 與產品 #794 合併 `72ec973a42b4e3a4f9af4533e1ce490bb896a286`（M）。下表的離線案例驗工具邏輯，Windows 結果另由同候選原件確認。

|觸發情境|依據與修正|離線重驗|
|---|---|---|
|固定產品仍指向 #782|工作流、`run_subscription.py`、`subscription.mjs` 一次改綁 M=`72ec973a42b4e3a4f9af4533e1ce490bb896a286`，不保留舊版備用路徑；分列產品與工具完整 SHA|JS 與 Python 均拒絕 `23ea2716f75d9005f353707b8cdbd6fbc7df1f28`、跨版目錄、錯工具 SHA 與混輪 run/attempt|
|S04.2 容量 `none` 與 `later`（空同意證據）誤顯示肯定服務承諾或 `consented` 預覽不符／並存額外承諾|`subscription.mjs` 的 `capacity` 與 `judge` 在 `none`/`later` 要求可見「目前無法確認承接，暫不顯示承接通知。」並同時於抽屜範圍 `text` 與整頁 `page` 禁止「公司可提供您申辦的服務」、「服務自」等肯定承諾，按鈕停用；所有 `want.texts` 須在 `texts[]` 唯一採樣為 `exposed: true` 且同時出現在 `text` 與 `page`；`consented` 額外啟用 `exclusive` 排他檢查，禁止並存第二則起始承諾，並驗證完整起始通知、同意證據與可用按鈕；三步零 POST。`run_subscription.py` 的 `_shot_exposed`、`_shot_exclusive`、`check_capacity_passed` 獨立複核全部 49 項必要斷言與原始觀察（含三步 radio 選中、`none` 警示、`退回補正`/`不承接` radio 可用、環境、步驟、API 與零寫入）|JS 與 Python 重放 #782 缺陷、保留 `texts[]` 但竄改 `text`/`page` 阻擋或起始日期、並存額外起始承諾、破壞 `consented` 正例、POST 副作用及逐項刪除 49 個斷言鍵與原觀察竄改均拒收|
|舊收據 12 過 1 敗仍獲放行|工作流與 `run_subscription.py` 的 `identity`、`main`、`verdict` 統一嚴格判決|歷史收據重現。新模擬包只有轉派缺失或容量缺陷時三入口均退出 1，見 `test_all_commands_return_strict_exit_codes` 與容量回歸案例|
|抽屜出現時仍在載入|M 的 `SubscriptionApplicationScreen` 延遲掛載 `AcceptanceScreen`，經 `useAcceptanceTransfer` 和 `StatePanel` 顯示操作。`subscription.mjs` 的 `operations` 先監聽正確申辦的 company-acceptance，再點擊，等 GET 200 及按鈕可用才截圖|JS 驗等待順序、錯誤方法、狀態、路徑、按鈕缺失或停用。Python 重算兩尺寸 HTTP 與操作紀錄|
|JS `evaluate` 與 Python `summarize` 原圖引用缺乏綁定／語意相容性、錯狀態版面圖或容量三步互用|`subscription.mjs` 以 `shot.layout` 白名單（僅 `denied -> S04.2-denied`、`website -> S04.1-website-unknown`、`parallel -> S04.3-termination`）及由 `operations(id)` 推導的 `shotGroups`（`capacity` 為 `{ none: 1, later: 2, consented: 3 }`）同時約束 `capture.take` 與 `evaluate`，並核對 `name`/`file`/`sha256` 格式、跨狀態獨佔與跨檔摘要唯一（`owners`）。`run_subscription.py` 獨立定義 `SHOT_LAYOUT_IMAGES`、`SHOT_DEDUP_GROUPS`/`SHOT_GROUP_BY_NAME`，於 `summarize` 核對語意相容性、同階段去重與 `row["shots"]`/`trace["shots"]` 一致性，於 `check_capacity_passed` 強制容量三步各自使用獨立原檔與三個不同 SHA-256；`report` 防禦缺/無效 `name`/`file`/`sha256`|JS 與 Python 重現 Codex2 二審兩組最小負例（`capacity-{1280,1440}` `consented` 改指 `S04.3-termination-{w}.png` 或互用 `none` 原圖並排除原 consented PNG）及互用/跨階段/重複位元/錯版面圖均拒收（`tool_error`／exit 2）；保留合法 `denied` 版面共圖及 `undecided`/`changed` 同階段合法去重；`undecided` 不可搶用 `S04.2-denied`；`Contract` 驗證 JS/Python 相容對照一致|

### DEV-9 歷史原件

保留 [run 53187262766，attempt 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53187262766)，Chrome 159.0.8154.59。產品 `23ea2716f75d9005f353707b8cdbd6fbc7df1f28`，工具 `9667b6c758a3484f2decf06940d9a659a22a784e`。產物 `ux5-subscription-chrome-53187262766-1`（18419933012，保留 90 天）。

- ZIP SHA-256 為 `07660a9e7e6d5deb9f9a9a176775cd895608e91e9b44edba051b1a704a9d2b33`。
- 收據 SHA-256 為 `be850f5e682882b720f759c1c3c90f0f9f7cad9b00316b2831647f7bb8d16b8e`。
- 該輪收齊 #782 雙尺寸 26 列，但 `capacity-{1280,1440}.json` 的 `none` 與 `later`（同意證據空白）在舊工具未檢查承諾文字的情況下仍含「公司可提供您申辦的服務」肯定承諾。以本卡工具重驗舊產物因產品版本不符退出 2；以新版 `judge` 複核舊 `capacity` 兩尺寸原件時，`none`/`later` 因缺少阻擋文案且含肯定承諾而判敗，`consented` 舊 `text` 雖含完整起始通知與可用承接鈕，但因舊 `texts` 僅採樣短字串而同樣判敗（證明未採樣斷言不可放行）。歷史結果不轉算至 M。

### DEV-8 歷史原件

保留 [run 53121526555，attempt 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53121526555)，Chrome 159.0.8154.59。產品 `18fa6b77ae42e27f3bc12a7f709d011ba43b42c8`，工具 `e25562631ca2e31356bdfcb3aa6e18abac967a5a`。產物 `ux5-subscription-chrome-53121526555-1`（18393079854，保留 90 天）。

- ZIP SHA-256 為 `8bc55e259233effcfdf672098470d481acaf9bc12c59b8e54b8d2296b071e18d`。
- 收據 SHA-256 為 `de1cda46df97b04f25f4b9d226d063385c46f87150ef87791ed1973c2c7c9d73`。
- 本輪下載重核兩個摘要。舊產品版面兩案通過，專屬狀態僅 1440×900，12 過、1 敗、0 未跑。契約營運開啟 S04.2 只有關閉按鈕。以基底工具和原參數重跑，舊工作流末步退出 0，舊嚴格判決退出 1。修正 `7120a3b317dbb4809cb5da415a4b8b7dba6d603e` 的 `verdict` 讀取原收據回 1，整包以 M 重驗因版本不符退出 2。歷史結果不轉算至 M。
- DEV-8 合併候選的另一輪 [53150370415／1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53150370415) 亦綁舊產品，工具 `1c8b07a660576d803bdfd2c22b83e0dd1db87f47`，產物 18406590355。兩輪各自留存。

本工具只改收證工作流和此目錄，沒有契約或 migration 變更。操作使用合成身分和瀏覽器攔截回應，補拍不送出命令。結果不涵蓋真實後端、正式公司政策、職務目錄、網站或 provider 接線。退款僅觀察 S04.3 既有畫面，退款寫入及 G2 由 UX5-REFUND 負責。

### DEV-9 第一輪工具錯誤與修正

[53186776388／1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53186776388) 綁工具 `7b9ab690675d14d9ec3b3e7f6c112c171c451174`。版面兩案通過，26 列補拍因 `observeState` 呼叫 `capture` 漏傳 `dist` 而無法開頁。三入口均退出 2，產物 18419418818 保留失敗原件，產品無法判定。以 `node --test --test-name-pattern='loads the supplied build' test_subscription.mjs` 在瀏覽器邊界使用替身，實際經過兩個函式與路由。修前重現 `ReferenceError: dist is not defined` 退出 1，補傳同一建置路徑後兩尺寸均取對 index.html，退出 0。後續 Windows 需整輪重收。
