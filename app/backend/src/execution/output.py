"""执行适配器共享的双流输出预览，与原始 spool 预算相互独立。"""

from dataclasses import dataclass

from domain.execution import PREVIEW_TRUNCATION_MARKER, OutputPolicy


@dataclass(frozen=True)
class OutputPreview:
    stdout: str
    stderr: str
    stdout_omitted: int
    stderr_omitted: int
    combined: str


def bounded_preview(raw: bytes, limit: int) -> tuple[str, int]:
    """返回 UTF-8 首尾和省略的原始字节数，标记占预算但不算原始内容。"""
    if len(raw) <= limit:
        text = raw.decode(errors="ignore")
        return text, len(raw) - len(text.encode())
    # 小窗口优先保留实际内容，避免标记挤掉首尾。
    marker = PREVIEW_TRUNCATION_MARKER if limit >= len(PREVIEW_TRUNCATION_MARKER) + 2 else ""
    available = limit - len(marker)
    head = (available + 1) // 2
    tail = available - head
    prefix = raw[:head].decode(errors="ignore")
    suffix = raw[-tail:].decode(errors="ignore") if tail else ""
    return prefix + marker + suffix, len(raw) - len(prefix.encode()) - len(suffix.encode())


def preview_pair(stdout: bytes, stderr: bytes, policy: OutputPolicy) -> OutputPreview:
    """均分总预算，短流未使用的份额让给另一流。输入可为各流的首尾窗口。"""
    total = policy.preview_bytes_total
    per_stream = policy.preview_bytes_per_stream
    stdout_limit = min(per_stream, len(stdout), max((total + 1) // 2, total - len(stderr)))
    stderr_limit = min(per_stream, total - stdout_limit)
    out, out_omitted = bounded_preview(stdout, stdout_limit)
    err, err_omitted = bounded_preview(stderr, stderr_limit)
    # 兼容合并视图，分隔符只占剩余空间，不能因此丢弃内容或误报截断。
    separator = "\n" if out and err and len(out.encode()) + len(err.encode()) < total else ""
    return OutputPreview(out, err, out_omitted, err_omitted, out + separator + err)
