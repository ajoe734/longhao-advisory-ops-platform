# G18 的交付日誌與還原檢查

UX5-DELIVERY-DEV-18 接回 UX5-DELIVERY W03、W04。基準為 origin/dev 11b71a98245df5eada29bdf0d4fb805ab79a22a2。此處記錄工程重驗，正式還原由 OPS 在合併版隔離重驗。外部驗證遵守 [復原手冊](../../../docs/15-deployment-runbooks.md) 的隔離要求。

## 為什麼要驗原件

1. 保留舊業務備份，先交付一次，再還原備份。若換成可寫的新日誌，舊版把查無記錄當成尚未派送，直接再送一次。
2. 若回到排隊之前重新建單，原通路鍵可以相同但內部訊息 ID 已經改變。單靠訊息 ID 查原日誌也會漏掉前次交付。
3. 對帳命令有回應只代表受理。仍為 queued、unknown、逾時、拒絕、錯鍵、缺少原參照或任何矛盾，均不得據此放行。

## 候選行為

- 新工作由生產端在排入時先預留，代數 -1 表示尚未取得派送權。worker 對缺少預留的舊工作只查回。權益、內容與通路檢查維持原順序。未取得派送權時不向通路送出內容。
- SQLite 使用同一筆即時寫入交易核對訊息、代數與租戶內的通路鍵。新增本機表 provider_guard，欄位為通路鍵摘要、首次取得派送權的訊息摘要及禁止再送標記。沒有修改 PostgreSQL schema、事件或公開 API。新 ID 不能沿用另一個 ID 的派送權。已有受理參照時也要符合原件。
- 日誌無法建立預留時，事件消費者在業務交易回滾後回 retry。先寫日誌而業務提交失敗，可能留下尚未取得派送權的預留。該預留不會佔用通路鍵。復原時需要先停舊 worker，不能混跑新舊寫入者。
- 既有期間的正常通路拒絕仍可依原規則辦理。復原模式碰到的鍵保留禁送狀態，關閉設定不解除，須有原鍵及非空參照。已核實的相同參照可再次確認，不接受異鍵。未知案件留待逐筆對帳。沒有自動解鎖或調降核決要求的入口。

## 首次升級與故障判斷

|啟動時可核對的資料|處理及限制|
|---|---|
|正常新件，可信的原卷及完整寫入歷史|生產端先 reserve。只有相同 ID 有未使用預留且該租戶通路鍵未被其他 ID 取得，才可 claim。正式服務鍵含 publication、recipient、channel，必要通知只走 legendflow，鍵含通知目的。|
|舊 dispatch 或 accepted 表，缺 provider_guard|同一 BEGIN IMMEDIATE 交易新增 provider_guard 及 journal_policy，寫入 legacy_history。重啟、換 ID 或關閉復原模式均不解鎖。僅在下方 F1 離線核准切換後開放新鍵，舊鍵持續只查。|
|排隊前失敗或事件交易回滾|無已提交工作就不會送。未領取的孤立預留不能證明另一 ID 未送，也不阻止成功重試的首個 claim。已 claim 後即使 outbox 回滾也只能查該次結果。|
|有 queued 或舊未嘗試件，空白、無關或無法開啟的卷|缺該筆預留就只查，能寫入時先寫禁送。不可寫時無法保證禁送標記持久，停排程並保持復原模式。事件消費失敗回 retry，不能把 inbox 標完成。|
|舊卷仍有 -1 預留，但實際已送，或業務與日誌皆回退至建單前|本地狀態與新件無法區分。必須在**所有**程序建構前設定 LONGHAO_DELIVERY_LOOKUP_ONLY=1，含重建及對帳。若未設定，普通模式可能重送。既有資料不足以自動偵測此狀況。|
|查無原件、逾時、矛盾拒絕、異鍵或參照不符|維持待查。收到 202 仍須讀回 GET /deliveries 核對會員、通路、原鍵對應交付及受理參照。已受理不能推定送達或已讀。|

## 升級及還原前置條件

- 首次升級前先停新排程並清查舊版未送、逾時及死信。舊版尚未送出的工作沒有預留。舊摘要也無法推回通路鍵。須先完成舊件核對與切換計畫，不可用空白檔自動補登。若無法證明原結果，保留隔離交營運與通路方處理。
- 生產者、事件消費者、復原工具及所有 worker 須共用同一個持久的 XDG_STATE_HOME/longhao/delivery.sqlite3。日誌必須獨立於要還原的業務資料，涵蓋可還原的整段期間並支援一致的 SQLite 鎖。必須在啟動前核對原卷、檔案更新及涵蓋範圍。僅檔案存在或完整性檢查通過無法證明未回退。
- 依手冊先停派送及所有外部動作。在任何還原或重播程序啟動前，為整批復原程序設定 LONGHAO_DELIVERY_LOOKUP_ONLY=1。未設定或 0 為正常模式，其他值均只查回。這個設定由服務建構時讀取。必須逐一核對所有實例。若日誌本身遺失、被回退或出現兩份可寫副本，尤其同時重新建單時，單靠應用程式無從判別全歷史，維持隔離。
- 依 M09 逐頁盤點 queued、未知結果、死信、尚未重建的重播範圍，以及更正和撤回通知。OPS 畫面略過 queued，並不足以證明清查完畢。由授權角色在受控條件下按原鍵核對原件與參照。禁止透過試送來驗證。
- 所有未決案件保留，不因重啟或恢復一般流量而放行。部署維護者須獨立核對保存期、交易鎖、授權流程與回復方案。舊程式不辨識本版預留及禁止標記，不能在還原期間直接回退啟動。

[回歸測試](test_ux5_journal_loss.py) 只使用合成通路與隔離狀態。單機 SQLite 測試不能代替 PG 復原、跨主機持久卷、斷電、實際通路查驗或正式驗收。

## DEV-18 可重跑證據

附件位於專案根 .artifacts/ux5-delivery-g18-230d-1227/。sha256sum -c SHA256SUMS 的 11 件均 OK，git bundle verify 通過。git bundle unbundle 只匯入物件，git diff 230d4d6cb833e9ed94761f77fda6626f56f34b09 55a921187bcb16e25c7010b57748226e49bd9833 與 patch 逐位元相符。原件未改。下列為首輪歷史命令，OPS 併發重驗改用下方 F4、F5 修正版。A 指附件絕對路徑，使用專案 venv。探針因內建版本限制，只在任務樹 .artifacts 副本替換基準 SHA，須在乾淨對應版執行。

~~~bash
mkdir -p .artifacts
# 基準使用 g18_restore 和 g18_reconcile，修正版使用 g18_guarded
for f in g18_restore g18_reconcile; do
  sed "s/230d4d6cb833e9ed94761f77fda6626f56f34b09/$(git rev-parse HEAD)/g" "$A/$f.py" > ".artifacts/$f.py"
  python -I -B ".artifacts/$f.py"
done
sed "s/55a921187bcb16e25c7010b57748226e49bd9833/$(git rev-parse HEAD)/g" "$A/g18_guarded.py" > .artifacts/g18_guarded.py
python -I -B .artifacts/g18_guarded.py
~~~

- 基準兩腳本退出 0，成功重現負例。原日誌還原查 1 送 1。空白可寫及重建新 ID 各查 0 送 2，先對帳收到 202 且 queued 各查 1 送 2，先確認原結果及再還原分別查 2 或 3 送 1。計數在 fake 去重前。原草稿 21 案直接跑基準為 20 敗 1 過，含缺少新接口，行為重現以兩腳本為準。
- e75cadf636b31c0b4e101ae76d51b314b02971a3 對照草稿六檔無差異。ports.py 取用日誌預留及鍵防重，service.py 接 _queue_job 及 _lookup，consumer.py 接事件交易回滾，conftest.py 隔離測試卷，test_ux5_journal_loss.py 接實際反例，本檔保留原操作步驟並補正升級分界。現版只有 process_job 呼叫 channel_send.send。
- 草稿新增升級及人工逾時探針 2 敗 3 過，舊表重建送 2 次，遺失後人工查詢逾時再重建誤送 1 次。改為 journal_policy 持久隔離及查前檢查預留，兩者均阻擋。交易提交與事件重試仍走原入口。另 bb9fbdf1 重現舊介面兩次確認只有一次 accepted，現版允許已綁定的相同參照，錯鍵、未綁定及不同參照仍拒絕。
- 4f7c2654bd049344f21ca0585fd4b4a8608b9c9f 重跑 g18_guarded 退出 0。順序 8 程序累計查 7 送 1，該次併發兩程序皆完成呼叫，再重啟共 3 程序查 2 送 1。含原件、逾時、不能開啟、空白、同鍵換 ID、雙重遺失後受控重建。每組重新建立磁碟 SQLite 與獨立 fake 通路帳本，未跨主機。

PG、套件及畫面結果見 [逐案差異](ux5-remaining-delivery-flows.md) DEV-18 節。OPS 在合併版重跑相同探針、比對實際呼叫及原參照，另核對卷覆蓋、保留期、隔離與真實 adapter 契約，未完成前維持停送。

## 首輪退修後的 OPS 操作

### F1 舊卷離線切換

適用於可信完整、從舊版首次升級的原卷。若日誌曾回退、原卷不明或歷史無法逐件對回，禁止使用切換程序。所有程序保留 LONGHAO_DELIVERY_LOOKUP_ONLY=1，未釐清前不准啟用外部動作。舊卷即使零列也不自動解鎖。

1. 停止排程、寫入者、重播及 worker。核對掛載點、卷身分與涵蓋期間，備份業務資料和原卷。以有該卷維護權限的帳號在離線環境設定 XDG_STATE_HOME。執行下列診斷會初始化舊卷的隔離標記。應同時看到 legacy_history 和 lookup_only。只有 lookup_only 可能是新卷或已切換，不能據此推定歷史完整。

~~~bash
export PYTHONPATH=.:apps/api/src LONGHAO_DELIVERY_LOOKUP_ONLY=1
test -s "${XDG_STATE_HOME:?}/longhao/delivery.sqlite3" &&
python -c 'from modules.legendflow_delivery.ports import SendJournal; print(SendJournal().restrictions())'
~~~

2. 由授權維護者逐一核對所有租戶的完整業務歷史、舊備份、重播範圍、通路對帳及未嘗試工作，含通知、未知件、死信和隔離期間建立的工作。於受控位置保存 UTF-8 JSON 陣列，每列依序為三個非空字串 tenant_id、原 message id、provider_idempotency_key，使用原始精確值。多個 ID 對到同鍵時逐列收錄。未嘗試件可能完全不在舊卷，程式無法自行驗證清冊外的歷史。即使舊表空白也必須經獨立盤點才能核准空陣列。不得將真實清冊加入版本庫。
3. 由獨立核准者以 modules.legendflow_delivery.domain.canonical_hash 對解析後的完整陣列計算摘要，連同卷身分、備份、涵蓋範圍及核准紀錄封存。摘要只校驗清冊一致性，核准權由維護流程控制。將核准值與清冊路徑分別傳入 APPROVED_DIGEST 和 INVENTORY，保持上一步復原設定，僅在停寫的原卷執行一次。

~~~bash
python - "$INVENTORY" "$APPROVED_DIGEST" <<'PY'
import json, sys
from pathlib import Path
from modules.legendflow_delivery.ports import SendJournal
journal = SendJournal()
journal.cutover(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")), sys.argv[2])
print(journal.restrictions())
PY
~~~

4. 僅有 legacy_history 的原卷可切換。交易比對全部 dispatch 與 accepted 雜湊，拒絕漏列或同鍵矛盾參照。所有清冊鍵寫入永久 held，保留原受理參照及 journal_cutover 摘要，最後才解除 legacy_history。失敗保留隔離並調查，禁止刪表、換空卷或混跑舊版。成功仍應看到 lookup_only。確認原件只查、查無仍禁送、跨程序共用同一卷及外部條件核准後，才可在所有新程序建構前將 LONGHAO_DELIVERY_LOOKUP_ONLY 設為 0。診斷應回空 tuple。僅此後可信新件可取得新預留，原鍵換 ID 仍禁送。若發現缺口立即停寫，重新以只查模式隔離，禁止回退覆蓋新歷史。
5. 合成平台使用 InMemoryRepository 和 FakeChannelSendPort 的組合，日誌在記憶體，生命週期與合成服務一致。PG 及下列復原 fixture 使用磁碟日誌。不得用合成平台的成功證明原卷已解除隔離。

### F4、F5 可重跑探針

每次獨立的合成實驗都需新的 XDG_STATE_HOME，實驗內還原、重啟及競爭使用相同原卷。直接跑 OPS 探針時不要沿用前次測試或宿主卷。以下使用專案 venv，A 指向已核對 SHA256SUMS 的正式附件目錄。新腳本只存在任務樹的 .artifacts，原件保持不變。

~~~bash
for i in 1 2; do
  XDG_STATE_HOME=$(mktemp -d) LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=.:apps/api/src \
    python -B -m pytest -p no:cacheprovider -q --tb=short tests/modules/recovery/probe_ux5_open_gaps.py -k test_g18 || exit 1
done
mkdir -p .artifacts
cat > .artifacts/g18.sed <<'SED'
s/start.wait(timeout=20)/start.wait(timeout=120)/
s/process.join(timeout=40)/process.join(timeout=180)/
 /assert result.leased == result.accepted/i\
        if result.lease_lost:\
            assert start is not None and result.leased == result.lease_lost == 1\
            assert message.status == "queued" and not message.attempt_count\
            (folder / phase).write_text("lease_lost", encoding="ascii")\
            return
s/assert all(status in statuses for status in observed)/assert all(status in statuses or (start and status == "lease_lost") for status in observed)/
s/assert all(sum(label == phase for label, _, _ in calls) == 1 for phase in phases)/assert all(sum(label == phase for label, _, _ in calls) == int(status != "lease_lost") for phase, status in zip(phases, observed))/
 /actions = \[action/i\
            lost = observed.count("lease_lost") + sum(row["outcomes"].count("lease_lost") for row in results)\
            expected = (expected[0] - lost, expected[1])
SED
sed -f .artifacts/g18.sed -e "s/55a921187bcb16e25c7010b57748226e49bd9833/$(git rev-parse HEAD)/g" "$A/g18_guarded.py" > .artifacts/g18_guarded.py
for i in 1 2 3 4; do
  python -I -B .artifacts/g18_guarded.py > ".artifacts/guarded$i.json" || exit 1
  jq -c '[.sequential.observations[-1], .concurrent.observations[]]' ".artifacts/guarded$i.json"
done
~~~

併發兩程序都完成通路呼叫時，加一次重啟才是查 2 送 1。若另一程序在 mark_sending 重新檢查時已失去租約，只允許競爭組中該程序仍為 queued、零嘗試且帳本零呼叫，重啟後累計查 1 送 1。兩種情況均須有一個受理、唯一原鍵及一筆通路收據，重啟必須再查回相同參照，日誌身分不變。順序組不允許失去租約。
