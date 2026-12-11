# Domain docs

本仓库按单一 bounded context 使用以下既有事实源，不创建第二份根级 GLOSSARY：

- 术语：[docs/glossary.md](../glossary.md)，新增或改变领域含义时同步修改。
- 架构决策：[docs/adr/](../adr/)，只读取与当前改动相关的 ADR。
- 当前阶段和验证边界：[docs/status.md](../status.md)。

Issue、重构建议、测试名和界面文案使用 glossary 的规范术语。若代码与 ADR 冲突，先显式记录冲突，不静默覆盖。

术语层级：产品品牌为“云灵汐”；功能模块为“Agent 工作台/工作台”；本地架构与阶段为“本地 Harness”；Python 业务进程为“Host”；上游 Agent 内核为“octop-harness”；Tauri 原生外壳为“Desktop Shell/桌面壳”。
