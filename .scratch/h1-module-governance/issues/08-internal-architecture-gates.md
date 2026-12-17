# 08: H1-G6b 内部 AST 门禁、CI 与阶段总验收

**What to build:** 后端内部依赖方向成为可持续执行的工程门禁：存量违规逐项登记且只能收缩，新增跨层依赖在本地 CLI 和 CI 中失败；最终用完整 H1 退出矩阵证明行为等价、执行安全与文档/生成物一致。

**Blocked by:** 03 H1 执行值对象与 FakeExecutionBackend 契约；07 H1-G6a API routes 与 application DTO 边界

**Status:** done

- [ ] 复用现有 AST 检查器建立后端内部策略，合法依赖通过，非法绝对/相对/别名/深层 import 均被识别。
- [ ] application→runtime implementation、api→db_models、runtime→persistence、重复 port、跨 adapter import 等新增依赖被拒绝。
- [ ] legacy 违规逐项列入可收缩基线，不用全局 allow 隐藏，新增违规为 0。
- [ ] ylx test 与 CI 都执行内部检查，正反例和真实仓库扫描通过。
- [ ] H1 全量后端、关键浏览器回归、真实 mock Octop、OpenAPI/TS、Runtime/Store/Fake 契约与文档检查完成；排除项明确记录。
- [ ] 模块索引、overview、history、需求追踪和必要 changelog 如实反映实现状态，不把未运行项写成通过。
