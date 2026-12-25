# UX4-UAT 代管 Windows Edge 操作收證（UC-01 至 UC-07）

任務 `UX4-UAT-DEV-7`，成果接回原卡 `UX4-UAT`。**完成本卡不代表原卡 `UX4-UAT` 驗收通過。**

## 固定版本與環境揭露

- 工具基準／PR #120 候選 `C`：`6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`）
- 受測產品合併版 `M`：`7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`）
- 收據格式：`UX4-UAT-Operations-Windows/1`（獨立格式，不冒充既有 `UX4-UAT-Edge/2` `--manual` 收據，也不將 `smoke_only` 改成驗收通過）
- **代管環境揭露**：於 GitHub 代管 Windows Server 虛擬機（`windows-latest`）執行有畫面 Microsoft Edge Stable，僅使用內建合成身分與 `127.0.0.1`。不是實體桌面，沒有人員在場操作。
- 權限僅 `contents: read`，限同庫 PR，所有 actions 固定完整 SHA，不使用 secrets。

## 階段狀態

- 階段一（進行中）：先以 `scope=uc01` 執行 UC-01 五項驗證代管執行管線，確認後再擴展為 `uc01-uc07` 共 35 項。
- 其餘 **124 項**人工矩陣操作與 **231 項**原型導覽仍為 `not_run`。

## 本機檢查（不開瀏覽器、不啟服務）

```sh
node --check tools/ux4-uat-operations-windows/operations.mjs
node --test tools/ux4-uat-operations-windows/test_operations.mjs
python3 -B -m py_compile tools/ux4-uat-operations-windows/run_operations.py
python3 -B -c "import yaml; yaml.safe_load(open('.github/workflows/ux4-uat-operations-windows.yml', encoding='utf-8'))"
git diff --check
python3 -B scripts/check_public_repository.py
```

## 離線核驗指令

```sh
python3 -B tools/ux4-uat-operations-windows/run_operations.py \
  --verify <下載目錄>/evidence \
  --sha256 <主控台 Operations Receipt SHA-256> \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --uat-pr 120 \
  --scope uc01-uc07 \
  --allow-item-failures
```
