# 所有者备份与恢复的链接能力差异

Windows 的符号链接创建权限可能受开发者模式或本地策略限制。文件系统对文件符号链接、目录符号链接和同卷文件硬链接的支持也各不相同。恢复必须拒绝链接及多链接文件，不能因为测试环境无法构造样本而放宽校验。

[恢复回归](../../../app/backend/tests/test_h4_r3_owner_backup.py)在 `tmp_path` 内逐个构造 `file_link`、`directory_link`、`target_link`、`backup_link`、`extra_link` 和 `hardlink`。仅在创建相应链接时遇到未实现、权限不足或明确不支持的错误才跳过当前参数。其余错误直接失败，其他链接、路径越界、摘要及隔离检查继续执行。

在仓库根执行 `mise exec -- uv run --directory app/backend --no-sync --frozen pytest -rs tests/test_h4_r3_owner_backup.py -k invalid_component`，核对每个跳过原因。支持链接时应确认恢复失败、未发布目标、原件未改动。
