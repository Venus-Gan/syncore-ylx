# Linux 执行输出磁盘存储

仅在 Linux bwrap 路径使用目录 fd、O_NOFOLLOW、flock 和 pread。测试以 tmp_path 构造受管根，检查 POSIX 私有权限、原始二进制分流、配额、短写和 ENOSPC 后关闭与清理。[下载测试](../../../app/backend/tests/test_h3_spool_download.py)另验证授权后的单描述符读取，覆盖符号链接、硬链接、页外篡改和读中替换。其他平台不以普通路径拼接或 Host 执行替代。参见 [H3 规范](../../specs/local-harness/h3-execution-sandbox.md)。
