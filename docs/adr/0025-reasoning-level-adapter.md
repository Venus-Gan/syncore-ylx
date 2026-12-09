# ADR-0025：以受控 adapter 实现会话级 Reasoning 档位

> ID：ADR-0025
> 状态：accepted
> 范围：agent-workbench
> 日期：2026-12-08
> Supersedes：无
> Superseded by：无

## 背景与问题

Provider 模型已经能声明 `off/minimal/low/medium/high/xhigh/max/ultra` 八档及默认档，但 `octop-harness==1.0.14` 的 `ModelConfig` 只有 `thinking: bool | None`，OpenAI 与 Anthropic 构建器也不会下发统一档位。仅在前端展示档位会造成“UI 有选择、Runtime 没生效”的假实现。

需要同时满足：

1. 三种协议都有明确的请求映射，未声明或不支持的档位显式拒绝，不能静默降级。
2. 会话选择进入不可变 Run 快照，历史恢复不能重新按当前配置推导。
3. 不同档位、不同 Conversation 和不同 Provider 不共享错误的模型实例或参数。
4. 不修改 Octop 全局单例，不把宿主补丁扩散到协议调用方。

## 决策

1. 在 Host 建立独立 `reasoning` adapter：统一校验模型默认档和用户选择，并在单个模型实例上映射 OpenAI Chat `reasoning_effort`、OpenAI Responses `reasoning.effort`、Anthropic `reasoning_effort`；`off` 分别映射为 `none` 和禁用 thinking。
2. Profile、Conversation、Run 增加可空 `reasoning_level`；0015 只新增字段，支持旧库升级和回滚。空值回退 Profile/模型默认档，旧数据行为不变。
3. `reasoning_level` 进入 Runtime config hash 和 Run 快照。档位变化生成独立 Runtime 配置，防止跨会话串档；恢复只读 Run 快照。
4. adapter 只在 Octop 暴露 `model_factory` 时执行；缺少 Provider 配置却请求档位必须失败，不能以旧行为掩盖配置错误。
5. Composer 只展示当前模型声明的档位；切换模型后使用新模型默认档，没有元数据的旧 Provider 继续保留布尔思考模式。

## 备选方案

- **等待 Octop 官方新增字段**：会继续阻塞当前交付，且 Host 的会话、快照和校验仍需自行实现，否决。
- **全局修改共享模型实例**：不同会话可能串档，且破坏取消和恢复语义，否决。
- **只传 `thinking: bool`**：无法表达八档，属于静默降级，否决。
- **把任意上游字段原样透传**：协议形状不同且可能产生不支持请求，改为统一档位校验和协议映射，否决。

## 后果

- 新增 `reasoning.py`、`0015_reasoning_level` 迁移、OpenAPI/TypeScript 字段和 Composer 选择器；这是向后兼容的 additive 变化。
- 模型未返回能力元数据时，用户需要通过 Manual 配置声明支持档位；不能由 Host 编造模型能力。
- `minimal/medium/xhigh/max/ultra` 具有统一契约和协议映射，但是否被具体模型/网关接受仍由真实矩阵决定；当前实测范围为 `off/low/high`。
- 真实外部网络/浏览器工具与 Reasoning 是独立能力，不因本决策自动开放。

## 验证与复审

- adapter 单测覆盖三协议参数和未知档位拒绝；Host 覆盖 config hash、不可变快照、0015 升级/回滚、非法档位 422 和模型切换默认值。
- 真实网关 `off/low/high` 九例均完成正确算术结果；`high` 档三协议均完成真实 `write_file` 审批并生成文件。
- 真实 UI 选档后，新 Run 返回正确结果且持久化 `reasoning_level=high`；全量后端、前端、E2E、生成物与静态检查通过。
- 新增协议或更多档位进入实测时复审映射；不能仅凭枚举存在就宣称具体网关支持。
