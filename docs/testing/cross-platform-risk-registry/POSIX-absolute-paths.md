# POSIX 绝对路径

- **风险**：测试里用 `Path("/workspace")` 构造路径，Windows 上得到的是当前盘符根，断言全部失效。
- **正确做法**：`tmp_path`、`Path.cwd().anchor`，或由 fixture 注入。
- **自动检查**：`scripts/check_cross_platform_paths.py`（Python 测试）。
- **历史事故**：PR #4 之前多个测试用例在 Windows 变红。
