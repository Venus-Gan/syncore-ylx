# 模块历史索引

本目录保存按模块、按月归档的历史条目。历史用于解释当时的变更原因、影响、兼容性与验证结论，不表示当前实现状态；当前阶段、生产 revision 和验证边界统一见[项目当前状态](../status.md)。

## 模块索引

| 模块 | 历史索引 | 已有归档 | 说明 |
| --- | --- | --- | --- |
| `agent-workbench` | [README](agent-workbench/README.md) | [2026-12](agent-workbench/2026-12.md) | 工作台、H1/H2、Provider、恢复与验收 |
| `cli` | [README](cli/README.md) | [2026-12](cli/2026-12.md) | `ylx` CLI 命令与测试入口 |
| `contracts` | [README](contracts/README.md) | [2026-12](contracts/2026-12.md) | 公共契约、生成物与兼容变化 |
| `desktop-local` | [README](desktop-local/README.md) | [2026-12](desktop-local/2026-12.md) | Desktop Shell、Python Host sidecar 与桌面生命周期 |

## 命名与维护

- 模块目录使用模块 ID：`history/<module-id>/`。
- 月度文件使用 `YYYY-MM.md`，单条记录格式见[历史条目模板](../templates/module-history.md)。
- 每个模块目录必须有 `README.md`，列出已归档月份和覆盖范围。
- 原 `docs/modules/<module>/history.md` 只保留兼容指针；旧链接继续有效，新链接使用本目录。
- 历史按时间倒序追加，不因状态变化回写过去条目；跨模块发布摘要仍写入[项目变更记录](../changelog.md)。

## 关联入口

- [文档总地图](../README.md)
- [模块地图](../modules/README.md)
- [项目变更记录](../changelog.md)
