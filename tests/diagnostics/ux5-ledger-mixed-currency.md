# UX5-LEDGER-DEV｜收入認列混幣反例

**四次混幣命令都回 HTTP 202，違反異幣集合應原子拒絕的判準。** 同一對排程只變更順序，未稅總額就從 2000 TWD 變為 2000 USD。正式與 dry-run 均建立批次，尚未覆核或過帳。單幣對照四次均正常。本卡只提供[可執行診斷](ux5-ledger-mixed-currency.py)與實測紀錄，產品缺陷仍在。

- 2026-12-16，分支 `codex/ux5-ledger-dev`，同步後的 `origin/dev` 與實際 base 均為 `c80cd53d85c7afd5c504877590446c9b415e410b`。
- 下表實跑的程式 head 為 `f330dbcf4c676e0cdd9e6affb33547d0435e4067`，腳本 SHA-256 為 `798edcf9927e40b50c38d6aea70d8acf135b74e62f69a79f27aa02807472cf56`。交審時以含本紀錄的 PR head 與 `UX5-LEDGER-DEV` 的 `CANDIDATE_SHA` 為準。
- 接回 [UX5-LEDGER W04、UC-15-B／S15.2](../../project/ux-v5-workpackets/UX5-LEDGER.md)。[M14 財會工作台](../../docs/modules/M14-finance_control.md)要求不同幣別不可直接加總。[OpenAPI](../../api/openapi.yaml) 的 `RevenueRun` 只有一組未稅總額和剩餘預收，每個 `Money` 各帶一種幣別。

## 重現與驗收

在儲存庫根目錄使用 Python 3.12、`requirements-dev.txt` 和 `apps/api` 的既有依賴。修復後應重跑**完全相同的兩行命令**，保留各自退出碼。標準輸出逐行列印 JSON，最後一行彙總違規次數。

```bash
python3 -B tests/diagnostics/ux5-ledger-mixed-currency.py --controls-only
python3 -B tests/diagnostics/ux5-ledger-mixed-currency.py
```

| 檢查 | 基準實測 | 修復後判準 |
|---|---|---|
| `--controls-only` | 退出 0，TWD、USD 各兩筆，同幣合計 2000 | 維持退出 0，排除一律拒絕多筆的做法 |
| 完整診斷 | 退出 1，`violations=4` | 退出 0，四次混幣皆明確拒絕且無業務寫入 |
| 初始化或資料無效 | 下方兩次各退出 2 | 保持 2，禁止計為重現或修復成功 |

`probe` 對 202 核對儲存的批次、兩個實際選入 ID、模式、筆數及零例外。缺筆或空批次會以 2 中止。混幣兩筆確實入選即屬違規，無須剛好出現特定金額或順序。對拒絕路徑，現行契約尚未指定專用錯誤碼，診斷要求 400、409 或 422 的問題回應在 `code` 或 `detail` 指明幣別，其他錯誤視為證據不足。依 `_run_command`／`_audit_failure`，只允許新增同租戶、操作人、關聯 ID 及認列動作的一筆 `denied` 稽核。其餘整份 M14 快照必須相同，否則退出 1。

## 正式入口與資料來源

1. `PlatformRuntime.bootstrap` 指定 test 和合成提供者，只註冊 [M14 plugin](../../apps/api/src/modules/finance_control/plugin.py)。[Seeder.call](../../apps/api/src/longhao_platform/synthetic_seed.py) 以合成身分透過 `TestClient(create_app(runtime))` 呼叫正式路由，無監聽埠、真實支付或外部會計串接。
2. `paid_invoice` 沿用 [M14 的 _incoming](../modules/finance_control/test_m14_contract_worker_http.py) 與 [conftest](../modules/finance_control/conftest.py) 的 `invoice_body`、`money`、合成稅務對照及認列政策。每筆由 M14 consumer 套用合成 M02 公司接受與契約生效事件，再經 HTTP 建應收（201）、付款意圖（201）及 `payment-adapter` 已付款回呼（202、accepted）。每張應收各有一筆由 `create_invoice` 產生的排程，未稅 1000、稅 50、已付 1050，幣別一致。未直接植入認列結果。
3. 期間為 2026-01-01 至 2026-02-01（不含迄日），截止為 `2026-02-01T00:00:00Z`，政策為 `service_period_straight_line_v1`。每組使用獨立記憶體儲存庫。各次命令前以 `InMemoryRepository.replace_for_test` 還原建置後快照，B/A 只反轉 `service_schedules` 迭代順序，保留所有 ID 與關聯。
4. `finance-operator` 以新冪等鍵呼叫 `POST /api/v1/finance/revenue-runs`，經 [M14Controller](../../apps/api/src/modules/finance_control/http.py) 進入 [FinanceControlService.run_revenue_recognition](../../apps/api/src/modules/finance_control/service.py#L745)。基準在入選迴圈累加未稅額，之後取 `included[0]` 的幣別。HTTP 回應提供狀態與金額，`included_schedule_ids` 取自回應 ID 對應的 [RevenueRun](../../apps/api/src/modules/finance_control/domain.py#L439)，未增加 API 欄位或平行入口。

## 同次完整診斷的觀測值

每列皆為兩筆入選、零例外，輸入順序與實際入選順序相同。重跑時會產生新 UUID。表內剩餘預收直接抄錄 `deferred_remaining`，未就其稅務處理作政策判定。

| 代號 | 幣別 | 實際排程 ID |
|---|---|---|
| T1 | TWD | `c85b147a-4035-4f3f-8a1d-e11af7b97761` |
| T2 | TWD | `d2befbb5-534f-4bf3-8512-b6aab1c7e17c` |
| U1 | USD | `5b3104b2-4f3f-406f-a335-6e3b56d4bc02` |
| U2 | USD | `3e814e75-36c5-45a7-a6b1-6ccbbea093a4` |
| A | TWD | `57315859-7aa8-46a8-83be-990ba078f6f2` |
| B | USD | `ad2d9b8a-ae51-41d6-8526-dee7b350638b` |

| 模式 | 入選順序 | HTTP | 批次狀態 | 未稅總額 | 剩餘預收 | RevenueRun ID |
|---|---|---:|---|---:|---:|---|
| 正式 | T1 → T2 | 202 | `review_pending` | 2000 TWD | 100 TWD | `e0e95d50-2895-4aaf-a671-18a0db4023ce` |
| dry-run | T1 → T2 | 202 | `calculated` | 2000 TWD | 100 TWD | `c792c50a-e696-45b6-8486-bdaf334845b7` |
| 正式 | U1 → U2 | 202 | `review_pending` | 2000 USD | 100 USD | `7b55d5d3-fcfb-4971-bd3d-4f142a918176` |
| dry-run | U1 → U2 | 202 | `calculated` | 2000 USD | 100 USD | `0c4ccf44-c598-46d4-8149-0ce3287d2156` |
| 正式 | A → B | 202 | `review_pending` | 2000 TWD | 100 TWD | `d6fc5f10-f14b-4f7d-aa45-c809b86f380b` |
| 正式 | B → A | 202 | `review_pending` | 2000 USD | 100 USD | `f12aaeb0-3eac-4680-be26-4efcc3460ab8` |
| dry-run | A → B | 202 | `calculated` | 2000 TWD | 100 TWD | `f60802e4-dbca-4e35-8566-a23742880654` |
| dry-run | B → A | 202 | `calculated` | 2000 USD | 100 USD | `73471a9b-5412-4f07-92a9-8f116bcb8745` |

八次命令的寫入增量一致。下表為**每次**的獨立快照，前值包含建置資料的寫入。

| M14 記錄 | 前 | 後 | 增量 |
|---|---:|---:|---:|
| RevenueRun | 0 | 1 | +1 |
| revenue_run_key_index | 0 | 1 | +1 |
| RevenueRecognition | 0 | 0 | 0 |
| Journal | 0 | 0 | 0 |
| JournalLine | 0 | 0 | 0 |
| audit_events | 6 | 7 | +1 success |
| outbox | 2 | 2 | 0 |
| idempotency | 6 | 7 | +1 |

## 負向驗證與回歸

以下刻意停用 site 套件與提前截止日。第二行只調整當次行程的命令輸入，仍走同一 HTTP 入口。

```bash
python3 -B -S tests/diagnostics/ux5-ledger-mixed-currency.py
python3 -B -c 'import runpy, sys; p = runpy.run_path("tests/diagnostics/ux5-ledger-mixed-currency.py"); p["PERIOD"]["cutoff_at"] = "2025-12-31T00:00:00Z"; sys.exit(p["main"]())'
```

第一行缺少 pytest，初始化退出 2。第二行收到 202、`calculated`、0 TWD、`included_schedule_ids=[]`，診斷退出 2。兩者均未計入上述四次缺陷。

| 本機檢查 | 結果 |
|---|---|
| `python3 -B -m pytest -p no:cacheprovider -q tests/modules/finance_control` | 退出 0，41 通過 |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q qa/test_ux_v4_finance.py qa/test_synthetic_world.py` | 退出 0，22 通過，1 則 Starlette TestClient 對 httpx 的棄用警告 |
| `python3 -B scripts/validate_contracts.py` | 退出 0，240 operations、406 schemas、64 event contracts |

上述回歸在 `7e2a8ec96909a5e59df13882317f863652ea4036` 啟動，後續僅整理診斷程式的退出碼處理與本紀錄。未改產品、共享 fixtures、契約、資料庫或 CI。記憶體結果不涵蓋 PostgreSQL 交易或 migration 驗證。本機未跑瀏覽器、Docker、外部供應商及正式環境。

## 交審與母卡

- 候選只含本檔與同名 Python 腳本。由原生 [CI](../../.github/workflows/ci.yml) 依完整 PR 差異選案。此獨立腳本須手動執行，現有模組 pytest 不會收集它。[UX4 audit browser](../../.github/workflows/ux-v4-audit-browser.yml) 的路徑條件未涵蓋這兩檔。最終 head、實跑及略過的工作見同一候選的 PR Checks 與交接紀錄。提交本紀錄時 Claude 獨審及候選 CI 尚待驗證。
- 母卡保留原驗收。待 `service.py` 唯一寫入權交接後，由 W04 在建立批次前原子拒絕異幣，移除跨幣加總採首幣行為，不自行換匯。以本反例補驗，另驗零值、同鍵重試、退款保留額、覆核與過帳，續走獨審及完整 CI。UC-15、畫面、政策、外部會計與端到端驗收仍屬母卡。
