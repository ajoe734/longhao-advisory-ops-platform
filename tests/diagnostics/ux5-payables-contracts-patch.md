# UX5-LEDGER-DEV-6 應付契約補丁與隔離驗證

原卡 [UX5-LEDGER](../../project/ux-v5-workpackets/UX5-LEDGER.md) 的 W03／W05，範圍限 UC-15-C 前兩步與 S15.3 的[契約提案](../../database/proposals/ux-v5/ledger/payables-contract.md)。本卡分支 `codex/ux5-ledger-dev-6`，初次交審，沒有相鄰退修候選。

## 基準與重現

`git fetch origin` 後的完整基準為 `0d93cc96779d0b1430e8d750521208b3893d57fe`。以下各版執行 `git merge-base --is-ancestor <SHA> <基準>` 均退出 0。

| 合併版 | 核對位置 |
| --- | --- |
| DEV-3 `8d21e252eaef885c203a5396abc2aa7c4114d7c8` | `apps/api/src/modules/payables/` 的 `composition.compose_payables`、`http.create_router`、`domain.Claim/Verification/Empty`、`ports.Originals`、`service.Payables.execute/_handle/_transition/read` |
| DEV-4 `1660f05b34c68665ce82644360c230beddfaf3d0` | `database/proposals/ux-v5/ledger/payables.sql` 的 `finance.payable`、`finance.payable_history` 與租戶、版本、覆核約束，仍為提案 |
| DEV-5 `06d0491776937cead65fe0070522f4f9b6025ac1` | `apps/admin/src/features/payables/api.ts` 的 `readPayable/decidePayable` 只讀既有案件、核對、送核與核准，工作頁測試經 `tests/modules/payables/ux5-payable-workbench.test.mjs` 組裝 |

基準的 `tests/modules/payables/test_commands.py::proposal` 複製收入事件再附加應付定義，命令、HTTP、PG 測試資料與工作頁橋接均依賴它。乾淨副本用 `Case(PlatformConfig(environment="test"))`、`TestClient(create_app(case.runtime))` 及 `test_http.write(client, case, 0)`，以預期 201 及 (1,1,1,1) 驗證，退出 1。實際為 500 `EVENT_CONTRACT_NOT_REGISTERED`，aggregate、receipt、audit、outbox 筆數 (0,0,0,0)。同版既有 payables 93 通過、契約 240 operations／407 schemas／64 events 及產生器 parity 均退出 0，這些檢查沒有驗到預設目錄的成功寫入。

## 交付與套用

程式與診斷 head `c35393c80ba6258f3fd6523245cdff61bb85ef3f`。之後只補本紀錄。含文件的完整候選 SHA 以 PR 本文與本卡 `candidate_review_handoff` 為準，另核遠端 branch head。三個交付檔為本頁、[隔離診斷](test_ux5_payables_contracts_patch.py) 和 [16 檔補丁](../../project/ux-v5-evidence/UX5-LEDGER/payables-contracts.patch)，補丁 SHA-256 為 `be27113e53f6d5a002b745c7e7d87c28051853b9c8be62ba3c4f6fe8070e2a0a`。

診斷以本地 Git 物件建立臨時副本，detached checkout 完整基準，先確認無變更並實測缺契約。使用 `git apply --index --check --whitespace=error` 後再以相同選項去掉 `--check` 套用，以 index 固定比較點。僅副本變更下列檔案。實際接回前由中央 steward 在整合線核對目標版本，重新驗證契約衝突及遷移相依。

| 補丁內容 | 與原碼的對應 |
| --- | --- |
| `api/build_contracts.py`、`api/openapi.yaml`、`api/operation-catalog.json`、`api/schema-index.json`、`mocks/fixtures.json` | `op`、`S`、`evt` 單一產生器。封閉的 Claim、Verification、空物件、原件、驗收、試算政策、前版與分狀態回應。Money 限非負十進位字串，缺成本資料為 null。合成範例同原件且核准人不同。 |
| `config/rbac-matrix.csv`、`api/adapter-ports.yaml`、`api/database-projection-map.yaml`、`qa/test-catalog.json` | 同戶有效人員、原建立人、異人條件與合成界線。四個寫入操作讀 `PayableSource.current`，GET 讀保存快照。增加一筆 NOT_RUN 的 UC-15-C 追蹤。原目錄標示 186，實際已有 210 個 module_integration，本次依列數同步為 211。 |
| `scripts/validate_contracts.py` | 首輪專用 header 觸發舊驗證器 `Mutation missing CAS`，退出 1。僅四個應付命令強制檢查專用 If-Match 參數、必填與強版本。其他 CAS 仍須引用原 `IfMatch`，不可接受建單的零版。 |
| `events/registry.json`、`events/schemas/finance.payable_changed.v1.schema.json`、`events/examples/finance.payable_changed.v1.json` | `finance.payable_changed` 1.0.0，M14 → M14 待核／月結投影提案，payable、internal。完整信封、排序與去重索引。payload 只有 status、voucher_version、acceptance_version、simulation_only。草稿驗收版為 null，其餘為正整數。 |
| `tests/modules/payables/` 下的 `test_commands.py`、`test_http.py`、`ux5-payable-workbench.test.mjs` | 移除 `proposal` 與所有呼叫。只從預設 registry 組裝，沿用真實 `EventCatalog.require/validate`。僅負例暫移定義或注入違規事件，保留真實驗證與交易。 |

相對於 `/api/v1/finance/payables`，四個 POST 均強制單一冪等鍵、強 ETag 和 JSON 物件。回應含強 ETag、重播標記及 no-store。GET 無寫入前提。是否可執行由 `Payables.execute` 及當下主體判斷。

| 方法與相對路徑 | 操作、角色及限制 | 實測成功 |
| --- | --- | --- |
| POST 根路徑 | `create_payable`，finance_operator，強版本 `"0"`，憑證 ID、版本及用途 | 201 draft |
| POST /{payable_id}/verification | `verify_payable`，finance_operator 原建立人，憑證版及驗收 ID／版 | 200 verified |
| POST /{payable_id}/submission | `submit_payable`，finance_operator 原建立人，verified、空物件 | 200 submitted |
| POST /{payable_id}/approval | `approve_payable`，finance_checker 有別於建立人和送核人，submitted、空物件 | 200 approved |
| GET /{payable_id} | `get_payable`，同戶 finance_operator 或 finance_checker | 200 當前快照 |

## 指令與逐項驗證

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、PyYAML 6.0.3、jsonschema 4.26.0、openapi-spec-validator 0.9.0、psycopg 3.3.9、pgserver 內附 PostgreSQL 16.2、Node 22.23.5。需具完整基準的 Git checkout、既有 API 及 admin 相依、非 root 的 PostgreSQL 16+ 測試環境。A 由候選根目錄執行，內含 B。C 於套用同一補丁的隔離副本另跑，D 在任務分支執行。

```bash
# A
python3 -B -m pytest -p no:cacheprovider -q -rs -s tests/diagnostics/test_ux5_payables_contracts_patch.py --tb=short
# B
export PYTHONPATH=.:apps/api/src
python3 -B scripts/check_contract_generator_parity.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
for i in 1 2; do
  python3 -B api/build_contracts.py
  git diff --exit-code -- api events mocks
  test -z "$(git ls-files --others -- api events mocks)"
done
python3 -B -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/payables
node --test tests/modules/payables/ux5-payable-workbench.test.mjs
# C
python3 -B -m pytest -q -p no:cacheprovider tests/modules/finance_control --tb=short
python3 -B -m pytest -q -p no:cacheprovider qa/test_event_ordering.py qa/test_platform_runtime.py qa/test_ux_v4_finance.py qa/test_synthetic_world.py --tb=short
python3 -B scripts/validate_sql.py
python3 -B scripts/check_public_repository.py
# D
git diff --check 0d93cc96779d0b1430e8d750521208b3893d57fe...HEAD
python3 -B scripts/check_public_repository.py
python3 -B scripts/validate_docs.py
```

A 六項診斷退出 0，含 B 中的回歸，不重複計數。B、C、D 各命令退出 0。實跑項目無跳過。Starlette 對 TestClient 使用 httpx 發出既有棄用警告。

| 驗收項 | 觸發與修正／驗證依據 | 結果與界線 |
| --- | --- | --- |
| 1 基準可套用 | A 的 `patched` 對同一個 CREATE probe 比較套用前後，限制 16 個路徑並查 staged diff | 缺契約 500 與四項零筆 → 201 draft 與各一筆。臨時副本在結束時清理。 |
| 2 五項 API、權限與事件 | A 的 `test_only_adds_payables`、`test_client_cannot_supply_authority_or_claim_payment`、`test_generated_payload_is_closed_and_synthetic` 及 B 的 `check_wire` | 比對舊版操作、schema、事件及 fixture，驗五項 RBAC、實際 request／response、強版本、信封與金額。拒絕偽權限欄、已付、負值、非合成、缺欄及狀態與驗收版不符。 |
| 3 正式生成 | B 比較兩次產物與套用當下的 index，含新檔，另查未追蹤產物 | 兩輪均零漂移。245 operations、228 paths、420 schemas、65 events、245 fixtures，契約正例 457、負例 484。文件追蹤 225 案。D 在未套用的任務分支仍為 240 operations、224 案。 |
| 4 原子提交 | B 的 `test_real_router_and_historical_replay` 經 `compose_payables`、`create_app`、`InMemoryAtomicStore.execute`，每步核對版本、狀態、actor、收據鍵與事件 ID、financial 稽核、correlation、序號與完整 payload，GET 前後快照相同 | draft → verified → submitted → approved，ETag 1–4，最後 (1,4,4,4)。全程 `simulation_only=true`、`payment_status=not_initiated`。 |
| 5 失敗與重試 | B 的 `test_missing_contract_rolls_back_and_releases_key` 四步各移除事件定義、`test_approval_schema_rollback_and_original_key_recovery` 注入非合成事件 | 500 時四類資料完整快照不變，恢復後原鍵首次成功。舊版僅在手工目錄上模擬 schema 拒絕。 |
| 5 授權、版本及冪等 | B 的 `test_current_identity_before_receipt_and_tenant_isolation`、`test_recheck_at_approval_and_recover`、`test_spoofing_headers_and_write_shape`、`test_real_router_and_historical_replay`、`test_same_key_different_json_text_is_a_conflict` | 自核及撤權 403 僅追加拒絕稽核，跨戶 404，原件／驗收／政策改版或過期 ETag 412，缺前提 428。來源離線仍能取原收據，未重複寫入。異文含末尾空白回 409。 |
| 6 同版審查與 CI | 指定 Codex 唯一寫入，Claude2 唯讀獨審。以原生來源與帳號池檢查全段作者、提交者及 LLM-Agent，再對照候選與 PR head | 本頁提交時尚待獨審及 GitHub bus 的同版 CI／merge。CI 在未套用補丁的分支跑既有套件，隔離結果需另重跑 A。 |

B 的 Python 共 97 通過，包含命令 40、HTTP 14、DEV-4 提案 PG 43。後者使用全新測試目錄、單使用者模式及私有 Unix socket，涵蓋 RLS、雙連線競爭與故障回滾，沒有 TCP 監聽。工作頁另有 24 通過，以 jsdom 掛載 S15.3、TestClient 行程內橋接，涵蓋既有案件補件、舊版回讀、失聯、撤權清空與無效證據阻擋。C 的財會 53、平台及事件相關 44 通過，中央 SQL 語法 9 檔 2712 句通過。測試身分與 `Source` 合成，未啟動產品、預覽、瀏覽器測試伺服器或 Compose。

## 未執行與接回責任

- 此 PR 只交補丁。尚未晉升中央契約，沒有部署、正式啟用、修改原卡、原候選、外部專案或正式 migration。合成來源不能作公司核決、稅率、取整、成本分攤或供應商核實政策。未執行獨立 HTTP mock 伺服器，該靜態替身預設 CAS 為 `"1"`，本次建單證據使用真正 handler 的 `"0"`。
- W03 由 `finance_control/plugin.py::register` 單點接回正式宿主與權威來源，補核決資格、來源鎖、正式 repository 將狀態／收據／稽核／outbox 同筆 PG 交易保存、復原、分攤沖銷及會計處理。提案 PG 只測資料表，未驗上述交易。S15.3 正式建單、支付批次、異人放行、銀行結果、未知查原指令仍待完成。
- W05 接回待核、缺成本阻塞、控制總額、消費端去重／亂序與月結。未執行真實付款、過帳、計獎、外部串接、完整端到端與指定環境瀏覽器驗收。原卡的 `operational_acceptance_sha`、`ux_v5_acceptance_report` 保留。
