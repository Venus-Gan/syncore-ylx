# venv 解释器路径

- **风险**：硬编码 `.venv/bin/python`；Windows 的 venv 是 `.venv/Scripts/python.exe`。
- **正确做法**：优先 `sys.executable`；必须定位项目 venv 时按 `process.platform === 'win32'` / `os.name == "nt"` 分支。
- **自动检查**：`scripts/check_cross_platform_paths.py`（Python + TypeScript 测试）。
- **历史事故**：PR #6 的 `precontract.spec.ts` ENOENT。
