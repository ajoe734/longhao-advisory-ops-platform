# UX4-PEOPLE 人員資格與權限

原型 19 從既有 `/admin/access` 進入。職權由人資提出，獨立人員覆核。個人申報由本人提出，法遵主管覆核。涉及研究標的的自我揭露自送出起就限制該標的簽署，直到法遵獨立核准解除。證據只保存已登錄的參照。本機開發資料使用合成身分與證據。

已核准的人員歷史按照生效時間套用。代理與職權均有明確範圍和期限，代理人在自己的資格和訓練都有效時才可署名。研究主管從 M07 的待簽版本查看可改派的承辦人，研究人員可自行迴避。M07 在送簽、提交簽署請求及驗證回呼時讀取 People 當下的判斷，憑證與簽章驗證沿用既有 M07 adapter。

## 合成驗收與待核定制度

合成政策 `ux4-people-synthetic-v1` 依測試記錄的生效日期及有效期限執行。資格與訓練門檻、定期複核及個人交易申報頻率、可代理職權，以及解除利益衝突的公司核決標準皆為 TBD。People 投影、冪等回執、核准與改派證據由合成 SQLite 在同一交易提交。需跨程序重啟保留合成資料時，設定 `LONGHAO_SYNTHETIC_PEOPLE_DB` 指向專用本機資料檔；各測試預設使用獨立暫存資料檔。正式身份目錄、PostgreSQL 遷移、事件分派及公司制度設定待核定與接線。既有 M07 的獨立合成憑證目錄持續負責核驗憑證與簽署人身份。

```bash
PYTHONPATH=apps/api/src:. python -m pytest -q qa/test_ux_v4_people.py
```

## PR #67 覆核修正

| 發現 | 修正 | 驗收證據 |
| --- | --- | --- |
| F1 基線簽署角色可略過資格、訓練與定期複核 | 要求已核准且仍有效的三項紀錄，核對指定憑證、用途、資料分類與資源；實際送簽及驗證回呼均重查 | `test_m07_baseline_role_needs_all_three_approved_people_records`、`test_eligibility_expires_between_real_signature_request_and_callback`、租戶拒絕測試 |
| F2 人員異動、稽核與冪等只存在記憶體 | 租戶投影、不可改命令證據／outbox、冪等回執同一 SQLite 交易提交；另附正式 PostgreSQL/RLS 提案 | `test_people_full_runtime_restart_preserves_approval_work_and_immutable_receipts` |
