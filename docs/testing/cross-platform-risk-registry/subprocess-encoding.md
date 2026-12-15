# 子进程输出编码

- **风险**：子进程输出依赖系统默认编码，Windows 为 cp936，中文会 `UnicodeEncodeError`。
- **正确做法**：`subprocess.run(..., encoding="utf-8")`，必要时设置 `PYTHONIOENCODING=utf-8`。
- **状态**：暂为人工核对项；后续可扩展为静态规则（检测 `subprocess` 调用缺少 `encoding`）。H3-S2 真实 adapter 直接读取 bytes，并在模型文本边界显式 UTF-8 解码/忽略非法字节，不依赖系统默认编码；真实 Linux 契约覆盖 stdout/stderr 与截断。
- **历史事故**：PR #6 首轮 ticket09 契约子进程输出中文失败。
