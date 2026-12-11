# POSIX 权限位断言

- **风险**：直接断言 `stat.S_IMODE(...) == 0o700`；Windows 没有 POSIX mode 位。
- **正确做法**：`POSIX_ONLY` 跳过，或统一走 `assert_private_mode` / `assert_mode`。
- **自动检查**：`scripts/check_cross_platform_paths.py` 检测无守卫的 `st_mode` 断言。
- **历史事故**：PR #6 首轮 5 个权限测试在 Windows 失败。
