# 07: H1-G6a API routes 与 application DTO 边界

**What to build:** 现有 HTTP 能力按 Workspace、Provider、Conversation、Run、Artifact 资源内聚组织，路由只处理传输与鉴权边界，业务操作经 application 用例完成，持久化 records 和 runtime 私有细节不再泄漏到路由。

**Blocked by:** 06 H1-G5 RunCoordinator 与 EventJournal/SSE 分离

**Status:** done

- [ ] 全部既有路由按资源拆分到内聚入口并保持原 URL、方法、鉴权、状态码和响应兼容。
- [ ] 业务操作进入 application，用例返回 DTO/领域视图，路由不直接访问 ArtifactRecord、effective_profile 等内部细节。
- [ ] 未引入新的 God application service，调用方 ports 按用例拥有。
- [ ] OpenAPI 重复生成无差异，TypeScript 生成物无差异，相关 API 集成与直接消费者测试通过。
- [ ] 模块 overview、直接依赖、history、契约说明按实际变化同步。
