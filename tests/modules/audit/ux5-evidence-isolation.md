# UX5-AUDIT-DEV-2 稽核詳情的來源選樣與原證據

合併後接回 [UX5-AUDIT](../../../project/ux-v5-execution.md#ux5-audit-稽核計畫抽樣查核底稿與缺失改善) 的 UI-32 `/audit/evidence` →「稽核計畫與改善」。本卡處理 [UC-20](../../../docs/ux-v5/text/UC_20.txt) 的 S20.1 來源分頁與 S20.2 唯讀取證。沿用 [UI 契約](../../../docs/10-ui-ux.md)、[共用狀態](../../../design/component-contracts.md) 及 [tokens](../../../design/tokens.json)，未變更樣式或新增畫面。

## 版本與重現

分支 `codex/ux5-audit-dev-2`，與 `origin/dev` 的共同基準為 `b0916bc4386994337d701b884f18cc14f3e58913`。已用 `git merge-base --is-ancestor` 確認包含 `012205cb15a92459995740e787be8ac893ef917a`，退出 0。下表的 A 案號依 [元件測試](ux5-evidence-isolation.test.mjs) 執行順序。各版略過 0 案。

| 版本 | 完整 SHA | 同組 18 案實跑結果 |
| --- | --- | --- |
| 先加測試，管理端與基準相同 | `c9f69855b4e34944381a28483c54d55f58ff93ad` | 4 過、14 敗，退出 1。僅 6–8、17 通過 |
| 計畫、身分與來源分頁隔離 | `de22e8d239680a2a3af5ede2025f1e7b1b987257` | 9 過、9 敗，退出 1。1–3、15–16 轉綠，4–5、9–14、18 仍失敗 |
| 原證據請求與快照隔離 | `d711b2f9dc9ef99ed92629e71ee4c63902f69120` | 18 過，退出 0 |
| 程式及測試 head，加入 HTTP 回歸 | `5b8f9defb532e6cf4dffa5fee898a5978b27f853` | A 全過，另跑 B–F，見下表 |

四個已推送的 checkpoint 沿用了工作樹的 Git 作者名稱 Claude2，提交內的 `LLM-Agent: codex` 與任務 owner 均為 Codex。保留發布歷史。這些提交不代表 Claude2 的審查。其後僅補本表，最終完整 SHA 見本卡 handoff 的 `CANDIDATE_SHA` 及對應 PR head。

### 同組回放

從工作樹根目錄執行。依序以表中前三個 SHA 設定 `REV`，只在 Vite 載入時換回該版 [Plan.tsx](../../../apps/admin/src/features/audit/Plan.tsx)。三版與程式 head 使用相同測試，管理端差異僅該檔。未切換或重設工作樹。

```bash
(
  cd tests/modules/audit || exit 1
  export REV=c9f69855b4e34944381a28483c54d55f58ff93ad
  sed '/root, configFile: false/a\  plugins: [{ name: "audit-replay", enforce: "pre", load(file) { if (file === join(root, "src/features/audit/Plan.tsx")) return require("node:child_process").execFileSync("git", ["show", process.env.REV + ":apps/admin/src/features/audit/Plan.tsx"], { encoding: "utf8" }); } }],' ux5-evidence-isolation.test.mjs | node --input-type=module
)
```

## 缺陷與驗收對照

[App](../../../apps/admin/src/App.tsx) 依身分建立 `authorizedFetch`。[AuditPlanScreen](../../../apps/admin/src/screens/audit.tsx) 依 fetcher 建立 [AuditApi](../../../apps/admin/src/features/audit/api.ts)。[AuditSession](../../../apps/admin/src/features/audit/Workbench.tsx) 傳入 api、plan、owners、onSave，既有入口已依計畫 ID 掛載詳情。A 用 React、jsdom 與 Vite 直接重用同一個正式 `PlanDetail`，讓子元件自身的隔離可被測到。只替換 fetch，以可控 Promise 讓取消後的請求仍能回應。表中的跨身分與換計畫重現限定在此掛載方式。

| 觸發情境 | 修前行為 | 修改位置及修後結果 | 證據 |
| --- | --- | --- | --- |
| 換計畫、同計畫換 API、第二頁未回即返首頁 | 遲到成功把選項 20、21 換成 32。遲到失敗原已忽略 | `SourceSelection` 原 effect 的成功、失敗都檢查該次 signal。排除已選樣的 11，選項仍為 20、21，顯示文字與表單 FormData 都指向 21，無舊錯誤 | A 1–3、6–8 |
| 第二頁已取證並輸入理由後換身分或計畫 | 舊快照仍在 DOM | `PlanDetail` 以 API 工作階段、計畫 ID 與範圍雜湊重建詳情。清除游標、理由與快照，只請求新首頁 | A 15–16 |
| 同樣本 ID 換身分，舊證據成功或失敗遲到 | 新身分未點閱即出現舊快照或警示 | `SampleEvidence` 卸載時取消，舊回應無效。新身分沒有選樣動作時不讀來源，手動讀取成功才顯示原件 | A 4、9 |
| 換計畫或替換同 ID 樣本時仍在讀取 | 舊載入狀態阻擋新讀取，尚未送出第二次 GET 即失敗 | 樣本鍵包含樣本 ID、來源 ID 和來源雜湊。新計畫的 403 不受舊成功或失敗影響，替換樣本後舊成功無法提早解除新讀取的等待 | A 5、10–11 |
| 成功後重讀收到 403、404 或傳輸失敗 | 拒讀後仍有快照，等待期間也保留舊原件 | `SampleEvidence.load` 起讀即替換整份讀取狀態，清除原件的關聯 ID、附件引用和前後雜湊。只保留計畫本身可見的樣本索引。拒讀顯示本次錯誤，重試只 GET 同計畫同樣本，另一筆證據和來源選項不變 | A 12–14 |
| 第二頁來源失敗後重試，或讀取中卸載 | 原本已可重試來源。卸載時原證據未傳取消信號 | `next(cursor)` 只重查原游標，成功且已全數選樣才顯示無可選事件。卸載取消兩種讀取。每次核對請求方法、完整路徑與多餘呼叫，未觸發 onSave 或 POST | A 17–18 |
| 指定內稽、改善指派、跨租戶及受限來源 | 既有伺服器契約回歸，無授權變更 | 正式 HTTP 路由、M14 來源、雜湊與兩份業務 outbox 見下節 | B、D、F |
| 同版獨審、完整 CI 與合併 | 首次交審，無前輪退修 | Claude2 獨審及 [CI](../../../.github/workflows/ci.yml) 均須匹配 handoff SHA。合併 SHA 由 GitHub bus 另記 | 交接時待驗 |

`rg -n 'source-events|/samples/.*evidence|\.then\(setSource\)|setSnapshot\(' apps/admin/src/features/audit` 只命中 Plan.tsx 的兩個 GET。原無條件更新已移除。仍以 `plan.allowed_actions` 的 `sample_audit_evidence` 控制選樣表單，沿用 [Action、Choice](../../../apps/admin/src/features/audit/forms.tsx) 和原命令版本、冪等鍵。API、事件、RBAC、資料型別及儲存均未改動，無 migration 或新設定。可單獨回退本卡的詳情修改。

## HTTP 與原件核對

[新增的 Python 測試](test_ux5_evidence_isolation.py) 沿用 [UX4 fixtures](../../../qa/test_ux_v4_audit.py)，以 `PlatformRuntime.bootstrap`、`create_app` 和行程內 TestClient 執行正式路由。使用合成身分、合成 M14 事件與記憶體儲存。按 [OpenAPI](../../../api/openapi.yaml) 驗證回應結構、版本 ETag 及錯誤關聯 ID。兩個 GET 位於 `/api/v1/audit/plans/{plan_id}` 下。

- [http.actor](../../../apps/api/src/modules/audit/http.py) 核對人員及角色。[AuditService](../../../apps/api/src/modules/audit/service.py) 的 `_record`、`_plan_visibility` 核對租戶及指定主辦／複查。兩人重讀 `/source-events` 首頁與續頁結果一致，只有主辦能選樣。跨計畫取同樣本回 404 `AUDIT_SAMPLE_NOT_FOUND`。
- 已有缺失指派的財會責任人可見本人改善事項，讀來源及原件均回 403 `AUTHORIZATION_DENIED`。跨租戶和同租戶未受派內稽均回 404 `AUDIT_PLAN_NOT_FOUND`。工作區與拒絕回應未洩露樣本、來源、雜湊或附件 ID。
- [M14AuditEvidence.page、capture](../../../apps/api/src/modules/audit/evidence.py) 依核定時點、主體、期間及分級過濾。同一主體的 `internal` 可取，`aml_restricted` 不列出，雙角色選取仍回 404 `AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE`。以受限事件 ID 當樣本 ID 取證回 404。
- `check_original` 取 M14 原事件的 12 欄，將鍵排序後以無多餘空白的 UTF-8 JSON 重算 SHA-256。核對 `AuditSample` 及 `/samples/{sample_id}/evidence` 回傳的 `AuditSourceSnapshot` 雜湊，逐欄比對原件與擷取時間。計畫明細不內嵌快照。每案建立合成資料後，`business_outboxes` 比較各組 GET 前後平台與 M14 的業務 outbox 快照，均相等。存取稽核另計。

## 命令與分母

在程式及測試 head 執行，Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0。A、B 已含於 C、D，合計 C、D、F 實跑 **42 案，42 過、0 敗、0 略過**。回放另計。

| 代碼 | 工作樹根目錄命令 | 結果 |
| --- | --- | --- |
| A | `node --test tests/modules/audit/ux5-evidence-isolation.test.mjs` | 18/18，退出 0 |
| B | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/audit/test_ux5_evidence_isolation.py` | 3/3，退出 0 |
| C | `node --test tests/modules/audit/*.test.mjs` | 33/33，含前次 Workbench 15 案，退出 0 |
| D | `PYTHONPATH=.:apps/api/src python3 -m pytest -v -rs -p no:cacheprovider tests/modules/audit/` | 4/4，含前次工作區游標及明細 1 案，退出 0 |
| E | `npm run build --prefix apps/admin` | tsc -b 與 Vite 通過，退出 0。主 JS 778.90 kB，超過 500 kB 警告 |
| F | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v4_audit.py` | E 後執行，含 /admin/ bundle、版本、冪等、異人複查與分級，5/5，退出 0 |

B、D、F 有 Starlette TestClient 的 httpx 棄用警告。以下前次交付差異檢查退出 0，四檔相同。

```bash
git diff --exit-code 012205cb15a92459995740e787be8ac893ef917a HEAD -- apps/admin/src/features/audit/Workbench.tsx tests/modules/audit/{ux5-read-recovery.test.mjs,test_ux5_read_recovery.py,ux5-read-recovery.md}
```

## 接回原卡與未驗項

延續[前次差異表](ux5-read-recovery.md)。S20.1 仍需完整母體、缺漏核對及可重現抽樣。S20.2 仍需跨流程原件時間線、缺口保留及限目的授權恢復。S20.3 的新樣本獨立複查、展延、再發與報告仍由原卡驗收。抽樣方法、風險等級、改善期限與申報日程依核定計畫，維持 TBD。

未修改母卡或其候選。VM 未啟服務、瀏覽器或 Compose，未跑 PostgreSQL、外部串接或 1440×900 繁中實機驗收。原卡保留同版負向權限、結果未知、恢復與截圖證據。DOM 與行程內 HTTP 結果僅涵蓋上述情境。
