# Agent 工作台历史

本目录保存 Agent 工作台模块的月度历史。记录范围包括 Workspace/Conversation/Run 主链路、专家双作用域、Provider/Runtime、HITL、A2UI、备份恢复和浏览器验收；当前实现状态见[项目当前状态](../../status.md)。

## 月度归档

| 月份 | 文件 | 主要内容 |
| --- | --- | --- |
| 2026-12 | [2026-12.md](2026-12.md) | H1 治理、H2 F01–F10、迁移与生产升级、原验收与 WorkspaceExpert 版本固定复核、H4-P1 统一实例准入与活动执行身份、H4-P2 有界 SQLite 写 worker 与 SSE 等待语义、Shell 逐调用对账、离线所有者备份与隔离恢复 |

## 维护规则

- 新条目按月追加到对应文件，单条格式见[历史条目模板](../../templates/module-history.md)。
- 历史只记录当时的原因、影响、兼容与验证，不复制当前 head、生产 revision 或下一阶段计划。
- 原 `docs/modules/agent-workbench/history.md` 仅保留兼容指针；新链接使用本目录。
