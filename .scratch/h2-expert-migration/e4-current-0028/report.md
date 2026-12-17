# 真实外部 Provider 验收报告（当前 0028）

- 执行时间：2026-12-10 17:21–17:25（Asia/Shanghai）
- 仓库：/home/system/DSHProjet/syncore-ylx，HEAD 2073a77，分支 feat/agent-workbench-h2-expert-migration
- 隔离数据根：.e2e-data/real-provider-0028/data（initialize-empty 到 0018，Host 启动升级到 0028_h2_snapshot_prompt）
- 用户工作区：.e2e-data/real-provider-0028/workspace
- 外部 Provider：https://api.codesonline.dev/v1（OpenAI Chat），模型 deepseek-v4.1-flash
- 凭据：仅进程环境与 SecretStore（file 模式）使用，验收后已删除；测试根内无明文密钥

## 结果

| 检查 | 结果 |
| --- | --- |
| provider_discovery | passed（/v1/models 200） |
| provider_chat | passed（真实补全 200，正文 OK） |
| workspace_run | passed（succeeded，1 次审批，Artifact 1） |
| expert_run | passed（succeeded，scope=expert，Artifact 1） |
| artifact_integrity | passed（下载 200，hash 一致） |
| ownership | passed（Workspace/Expert 所有者字段隔离） |
| snapshot_prompt | passed（system_prompt 非空，prompt_hash 匹配） |
| checkpoint_memory | passed（两 Home 各 3 条 checkpoint） |
| migration | passed（0018→0028） |
| credential_cleanup | passed（凭据已删除） |

## 关键 ID

- Workspace Run：`b5d513114d8a4c01882c2145bf3edf92`（scope=workspace，9ba7ef47…，usage 31,703 tokens）
- Expert Run：`f1dc9f15d39d4ffaa620154255cf7636`（scope=expert，b6232db9…，usage 31,184 tokens）
- Workspace Artifact：`108b06eef9d44780861b8171f471409c`
- Expert Artifact：`9c09012d1ff54032b0841525d162a082`

## 日志关联

`data/logs/workbench.jsonl` 中两次 Run 均有 `run.started` / `run.approval_required` / `run.approval_decided` / `run.first_delta` / `run.completed`，带 `request_id`、`trace_id`、`operation_id`、`run_id`。

## 未覆盖

- OpenAI Responses / Anthropic Messages 协议未在本轮重跑
- Windows / macOS 未验证
- 真实外部网络/浏览器工具副作用未验证
- 生产数据根未执行真实模型 Run（保持只读）
- 真实 Langfuse 未开启

## 证据

- `.e2e-data/real-provider-0028/acceptance-real-provider.json`
- `.e2e-data/real-provider-0028/provider-setup.json`
- `.e2e-data/real-provider-0028/run-workspace.json`
- `.e2e-data/real-provider-0028/run-expert.json`
- `.e2e-data/real-provider-0028/db-evidence.json`
- `.e2e-data/real-provider-0028/workspace/artifacts/e4-0028-workspace.txt`
- `.e2e-data/real-provider-0028/workspace/artifacts/e4-0028-expert.txt`
- `.e2e-data/real-provider-0028/data/logs/workbench.jsonl`
