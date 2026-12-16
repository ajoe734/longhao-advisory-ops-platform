# UX5-BONUS-DEV ｜ UC-15-G 同基礎試算診斷

**產品尚未修復。** 從「財會與獎金」進入後，使用者只能逐次試算。一月的兩次請求即使期間和截止時間相同，也可能讀到不同收入或不同促成人。先送出的試算還能覆寫後送出的結果，讓政策欄位與畫面金額分屬不同版本。

本卡只新增 [App 操作與判讀](ux5-bonus-policy-basis.mjs)、[行程內 HTTP 與資料觀察](ux5-bonus-policy-basis.py) 和本紀錄。接回 [UX5-BONUS 工作包](../../project/ux-v5-workpackets/UX5-BONUS.md) W01、W02、W03、W05，重點為 S15.5 的 UC-15-G 步驟 1、2。設計來源為 `e6860703a5c3fa1743d0031928b95c8d03653df6` 的 `docs/ux-v5-originals/package/use_cases/UC-15_Design.md`。產品基準為 `origin/dev` 的 `c80cd53d85c7afd5c504877590446c9b415e410b`。沒有前輪退修或產品修復版。

## 重跑與出口

在儲存庫根目錄使用已安裝的 `requirements-dev.txt`、`apps/api` 與 `apps/admin/package.json` 相依套件。實測 Linux、Python 3.12.3、FastAPI 0.165.0、httpx 0.28.1、Node 22.23.5、Vite 8.3.8、React 19.3.1、jsdom 26.1.0。兩個入口共用同一條路徑。Vite 只在記憶體建置，jsdom 執行正式 `src/main.tsx`，FastAPI TestClient 不開監聽埠。

```bash
probe=tests/diagnostics/ux5-bonus-policy-basis
python3 "$probe.py" --control
node "$probe.mjs" --compare
python3 "$probe.py" --empty
PYTHON=/does/not/exist node "$probe.mjs" --control
```

| 命令 | 實測退出碼 | 判讀 |
|---|---|---|
| `--control` | 0 | 一份草案、一次有效試算、畫面及副作用核對成功 |
| `--compare` 或無參數 | 1 | 實測出下表的產品缺口，最後一行列出各項 finding |
| `--empty` | 3 | 不放入收入，HTTP 仍為 201，零列不能當有效對照 |
| 指定不存在的 Python | 2 | 缺必要執行環境。另以 `PYTHONNOUSERSITE=1` 隔離本機 FastAPI 也得到 2 |

參數、輸入、契約或觀察條件不符用 4，中止判讀。每次都是全新的合成平台。stdout 為 JSON Lines，可用 shell 重新導向保存。每筆含實際送出欄位、回應摘要、政策版本、provider 實讀值、M12 前後差與稽核結果。另記送出順序、送達順序、DOM 選擇與可見列。UUID 在同一輪穩定代換，不輸出授權值、冪等鍵、原始錯誤或身分清單。

## 正式路徑與驗證邊界

- [App](../../apps/admin/src/App.tsx) 從 `#/work` 取得正式 readiness、開發身分及工作區。以 `commission-operator` 的 `commission_operator` 角色點 `workspaceNavigation` 連結至 `#/commissions`。UI-24 的 [CommissionsScreen](../../apps/admin/src/screens/operations.tsx) 把 `authorizedFetch` 傳入 `FetchM12Api`，再將 `api` 傳給 `CommissionWorkbench`、`PolicyPanel` 和 [PreviewPanel](../../apps/admin/src/features/commissions/PreviewPanel.tsx)。
- 操作「建立政策草案」，從 DOM 讀回每份草案的 ID，再填「執行試算」的政策、日期、截止時間，認列 ID 留空。該區只有「試算」按鈕。沒有建立第二份元件或自製差額畫面。DOM 中的 A、B 由表格實際顯示的 `decay:` 規則軌跡識別，與政策輸入框分開觀察。
- `window.fetch` 將 App 的方法、路徑、標頭及原始請求本文經私有管道轉給 [create_app](../../apps/api/src/longhao_platform/http.py)。[M12 plugin](../../apps/api/src/modules/commissions/plugin.py) 解析身分與 tenant，`M12Controller` 派送 [CommissionService.preview_commissions](../../apps/api/src/modules/commissions/service.py)。只允許必要 GET 與兩個 POST。每個命令檢查試算員身分及獨立冪等鍵，請求與成功回應依 [OpenAPI](../../api/openapi.yaml) 驗證。
- `Probe.observe` 旁錄 [合成 ports](../../apps/api/src/modules/commissions/ports.py) 的實際呼叫與結果。`_compute_lines` 每次重取 M14 認列、M11 年期及維護人、行銷來源和 M10 核准轉換。`calculation.compute_split` 與 `line_snapshot` 照常執行。維護人只在 cohort 觀察，業務獎金的促成人另取自轉換。沒有替換試算、授權或事件邏輯。
- `CommissionRunRequest` 只有一個 `policy_id`。`CommissionPreview` 實收 `preview_id`、`policy_id`、`lines`、`live_payable`、`unapproved_assumptions`、`control_total`。列上的 `basis` 為單筆金額。兩份回應與標頭都缺共同基礎憑證。兩次讀值相同只能說明該輪未漂移。若出現新基礎欄位，須依正式比較契約更新診斷，不能靠欄位名稱推定通過。

## 去識別化實測紀錄

下列為 `ac82467a0547fac721eb00a3eba4753955a1c1f7` 的預設診斷摘要。兩份 `POST /api/v1/commissions/policies` 都回 201。同政策碼、草案狀態、資源 `version=1`，測試率 0.10 只為區別演算法。政策版次由 [StoreState.policies](../../apps/api/src/modules/commissions/repository.py) 依 tenant 與政策 ID 讀回。內容雜湊與建立回應核對，不代表收入或歸屬快照。

| 請求政策代號 | policy_version | allocation_interpretation | policy_sha256 |
|---|---|---|---|
| A | 1 | marketing_decay_only | `4d5a5730d02bf0d6603b457cdfec7c7c623707bab6ec1dee5c66371a47d9e864` |
| B | 2 | whole_pool_decay | `2f787df42493816fe606083754f46f778273a94b7af4c4a816bba1d73b8b3320` |

每次 `POST /api/v1/commissions/previews` 均核對 `period_start=2026-01-01`、`period_end=2026-02-01`（不含）、`revenue_cutoff_at=2026-01-31T15:59:00.000Z`（臺北 23:59）、`recognition_ids=[]`。下表 A、B 對應各自請求與回應的政策 ID。金額為 TWD。初始收入 ref4 於 1 月 15 日認列 10,000，第二年且連續自動續約。原維護人 ref10、行銷 ref8、核准轉換 ref7、促成人 ref9。

| 情境 | A 回應 | B 回應 | 正式畫面與 finding |
|---|---|---|---|
| control | 201，ref3，ref4，池 1,000 | 未送 | 顯示業務 700、試算不可付款 |
| stable | 201，ref11，ref4，行銷／業務／留存 150／700／150 | 201，ref12，ref4，同歸屬，150／350／500 | 先只見 A，再只見 B。無比較動作、並排結果或共用快照 |
| attribution | 201，ref23，ref4，原歸屬 | 201，ref24，仍是 ref4。維護人 ref28、行銷 ref26、核准轉換 ref25、促成人 ref27 | 兩次收入集合及池 1,000 均相同，受領依據已變，畫面只見 B |
| revenue | 201，ref29，還原原歸屬，ref4，池 1,000 | 201，ref30，ref4 加 ref31，池 1,200 | 第二次才加入 1 月 16 日已認列 2,000，無業務轉換。原筆歸屬未變，畫面只見 B 的兩列 |

下表使用相同的初始收入與原歸屬。503 由收入 provider 的 `timeout` 觸發，實收 `finance_basis_timeout`，沒有試算明細或後續歸屬讀取。遲到案例在 HTTP 已完成時保留第一份回應，等第二份回應的結果或錯誤出現在 DOM 才送達第一份。這是回應反序，未模擬伺服器並行交易。

| 情境 | 送出順序與 HTTP 狀態 | 送達順序 | DOM 變化與最後選擇 |
|---|---|---|---|
| failed-A | A 503 → B 201 | A → B | 錯誤 → 只見 B，選 B |
| failed-B | A 201 → B 503 | A → B | 只見 A → 錯誤，選 B |
| late-A | A 201 → B 201 | B → A | B → A，仍選 B |
| late-B | B 201 → A 201 | A → B | A → B，仍選 A |
| late-failure-A | A 503 → B 201 | B → A | B → 舊錯誤，仍選 B |
| late-failure-B | B 503 → A 201 | A → B | A → 舊錯誤，仍選 A |
| late-success-A | A 201 → B 503 | B → A | 錯誤 → 舊 A，仍選 B |
| late-success-B | B 201 → A 503 | A → B | 錯誤 → 舊 B，仍選 A |

`PreviewPanel.submit` 每次成功都設單一 `ready`，例外也直接更新同一份 state。這裡觀察到單側成功能取代錯誤，現有畫面沒有宣告 A/B 完成的獨立狀態。不能將其中一次 201 計作比較成功。

每筆試算分別在 HTTP 前後讀取 M12 `InMemoryRepository.snapshot()`。23 次中 17 次 201 均為 `live_payable=false`，各新增一筆成功稽核與一筆冪等收據。6 次 503 各新增一筆拒絕稽核，無新收據。全部請求的 runs、entries、adjustments、payout_batches、payout_lines、paid_batches、jobs、outbox 及世界中轉送的 `commission.*` 事件增量均為 0。獨立 `--control` 也有同樣的單次成功證據。未建立正式應付或付款。

## 回歸與原卡修復邊界

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -p no:cacheprovider tests/modules/commissions
python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_finance.py
```

- `9ffec72a93adbfd29644ea2f6ba95b7291344cde` 已重現雙向覆寫。兩目錄合跑誤載 `qa/conftest.py`，收集退出 2。依 CI 分開執行，依序 32、6 通過，均退出 0。後者與診斷有 Starlette TestClient 對 httpx 的棄用警告。`ac82467` 補入舊成功覆寫新失敗、provider 參數對照及已付款批次增量，產品碼未變。
- 原卡應由正式比較動作一次綁定兩個政策版次、期間、截止點、認列金額與集合、年度、連續性和歸因證據。只有兩側完成且共同基礎可驗才呈現可比較的分拆和差額。移除單側完成判定，拒絕過期的成功及錯誤覆寫。同步 `PreviewPanel`、`CommissionWorkbench`、`CommissionsScreen`、`M12Api/FetchM12Api`、型別、HTTP、服務與契約 steward，並由正式入口重跑上述情境。
- 本卡沒有變更 API、事件、RBAC 或 migration。`database/migrations/0001_domains.sql` 的 `commission.policy_version` 將 `policy_version` 與 CAS `version` 分開。觀察的是合成世界，未驗 PostgreSQL 業務持久化、真實 provider、瀏覽器版面或出款。公司參數、共享檔交接、完整 S15.4/S15.5、退款／跨年、核定與外部驗收保留在原卡，含 `operational_acceptance_sha` 和 `ux_v5_acceptance_report`。
- 開發交付仍需同候選 Claude 獨審與完整 CI。最終 SHA、PR、checkout、CI 和 review 狀態依候選交接與 GitHub 紀錄核對。本文件不授予驗收或合併結論。
