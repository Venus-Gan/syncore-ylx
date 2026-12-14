# Linux 进程身份与回收

Linux bwrap 测试须显式限定平台，不能根据 Windows 的进程号或其他系统的 /proc 推断 Linux 身份。覆盖 PID 复用、pidfd 不可用、独立会话后代、重复关闭与句柄释放。其他平台不开放 Host fallback；参见 [H3 规范](../../specs/local-harness/h3-execution-sandbox.md)。
