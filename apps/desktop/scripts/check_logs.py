"""Linux D0 / staging 共用：只读取本次隔离数据根，不在诊断中输出日志内容。"""

import json
import stat
import sys
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

CONTRACTS = Path(__file__).resolve().parents[3] / "packages/contracts"


def check(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def check_console(path: Path, token: str, marker: str) -> None:
    check(path.is_file() and not path.is_symlink(), "控制台日志异常")
    raw = path.read_bytes()
    check(token.encode() not in raw and marker.encode() not in raw, "控制台包含敏感值")


def read_logs(data: Path, marker: str, captures: Path | None = None) -> dict[str, list[dict]]:
    ids = json.loads((CONTRACTS / "correlation/id.schema.json").read_text())
    validator = Draft202012Validator(
        json.loads((CONTRACTS / "logging/log-event.schema.json").read_text()),
        registry=Registry().with_resource(ids["$id"], Resource.from_contents(ids)),
        format_checker=FormatChecker(),
    )
    directory = data / "logs"
    check(
        not directory.is_symlink() and stat.S_IMODE(directory.stat().st_mode) == 0o700,
        "日志目录非私有",
    )
    token = (data / "local-api-token").read_text().strip()
    check(bool(token), "缺少隔离 token")
    if captures is not None:
        check(captures.is_absolute() and not captures.is_symlink(), "staging 证据目录异常")
        for name in ("initialize.log", "host.stdout.log", "host.stderr.log", "check-host.log"):
            check_console(captures / name, token, marker)
    # D0 仅额外捕获本次验收的 Shell 控制台，业务和运行时不得另建日志。
    for path in data.rglob("*"):
        if path.parent == directory or path.suffix not in {".log", ".jsonl"}:
            continue
        check(path == data / "d0-evidence/shell.log" and captures is None, "发现旁路日志")
        check_console(path, token, marker)
    logs = {"desktop": [], "workbench": []}
    # Host 10 MiB + 最多 5 个备份；Shell 只保留本次启动，不允许旁路 stderr 文件。
    host_files = {"workbench.jsonl", *(f"workbench.jsonl.{n}" for n in range(1, 6))}
    for path in directory.iterdir():
        check(
            path.name in host_files or path.name == "desktop.jsonl",
            "日志所有权或保留数量错误",
        )
        check(
            path.is_file() and not path.is_symlink() and stat.S_IMODE(path.stat().st_mode) == 0o600,
            "日志非私有",
        )
        service = path.name.split(".")[0]
        limit = 10 * 1024 * 1024 if service == "workbench" else 64 * 1024
        check(0 < path.stat().st_size <= limit, "日志为空或超出保留上限")
        for line in path.read_text(encoding="utf-8").splitlines():
            check(
                token not in line and marker not in line,
                "日志包含敏感值",
            )
            event = json.loads(line)
            # 解析后再检查嵌套字段中的 Unicode 转义，避免只匹配 JSON 原文。
            decoded = json.dumps(event, ensure_ascii=False)
            check(token not in decoded and marker not in decoded, "日志包含敏感值")
            check(
                validator.is_valid(event) and event["service"] == service,
                f"{service} 日志违反 Envelope",
            )
            logs[service].append(event)
    check((directory / "workbench.jsonl").is_file(), "缺少 Host 当前日志")
    return logs


def unique(rows: list[dict], name: str, **fields) -> dict:
    matches = [r for r in rows if r["event"] == name and all(r.get(k) == v for k, v in fields.items())]
    check(len(matches) == 1, f"{name} 事件重复、缺失或关联不符")
    return matches[0]


def verify_host(rows: list[dict], expected: dict) -> None:
    unique(rows, "workbench.starting")
    requests = expected["requests"]
    check(len({request["request_id"] for request in requests}) == len(requests), "HTTP 请求标识重复")
    for request in requests:
        event = unique(
            rows,
            "http.request_completed",
            operation_id=request["operation_id"],
            request_id=request["request_id"],
            trace_id=request["trace_id"],
        )
        check(
            all(event["context"][k] == request[k] for k in ("method", "path", "status")),
            "HTTP 日志不符",
        )
    for run in expected["runs"]:
        terminal = run.pop("terminal")
        cancel_id = run.pop("cancel_request_id", None)
        # 同一 Run 的创建、订阅、取消和回读共用操作与追踪链，分别发起 HTTP 请求。
        chain = {
            (req["method"], req["path"]): req["request_id"]
            for req in requests
            if req["operation_id"] == run["operation_id"] and req["trace_id"] == run["trace_id"]
        }
        create = f"/api/workbench/conversations/{run['conversation_id']}/runs"
        resource = f"/api/workbench/runs/{run['run_id']}"
        check(
            chain.get(("POST", create)) == run["request_id"]
            and ("GET", resource + "/events") in chain
            and ("GET", resource) in chain,
            "HTTP 与 Run 关联不符",
        )
        unique(rows, "run.started", **run)
        event = unique(rows, "run." + terminal, **run)
        if terminal == "failed":
            check(
                event.get("error_code") == "RUN_FAILED" and event["level"] == "ERROR",
                "失败语义错误",
            )
        if terminal == "cancelled":
            check(cancel_id and chain.get(("POST", resource + "/cancel")) == cancel_id, "取消请求关联不符")
            run["request_id"] = cancel_id
            unique(rows, "run.cancel_requested", **run)
            # fake 可在宽限期内结束。只有实际超时才核对告警，强制超时由后端阻塞用例覆盖。
            if any(r["event"] == "run.cancel_timeout" and r.get("run_id") == run["run_id"] for r in rows):
                unique(rows, "run.cancel_timeout", level="WARN", **run)


def ready_port(ready: dict) -> int:
    port = ready["context"]["port"]
    check(type(port) is int and 1 <= port <= 65535, "Host 端口无效")
    return port


def print_ready_port(data: Path) -> None:
    # Shell 仍在追加 JSONL。末行尚未写完时留给下次轮询，退出后再完整验收。
    path = data / "logs/desktop.jsonl"
    check(not path.is_symlink() and path.stat().st_size <= 64 * 1024, "Shell 日志异常")
    rows = [json.loads(line) for line in path.read_bytes().split(b"\n")[:-1]]
    if not rows or [r["event"] for r in rows] == ["desktop.host.starting"]:
        return
    ready = unique(rows, "desktop.host.ready", service="desktop")
    print(ready_port(ready))


def verify_desktop(logs: dict[str, list[dict]], mode: str) -> None:
    rows = logs["desktop"]
    expected = ["desktop.host.starting", "desktop.host.ready"]
    if mode == "signal":
        expected.append("desktop.host.cancelled")
    expected.append("desktop.host.stopped")
    check([row["event"] for row in rows] == expected, "Shell 生命周期或保留策略错误")
    started, ready = rows[:2]
    ready_port(ready)
    for row in rows:
        check(
            row["operation_id"] == started["operation_id"] and row["trace_id"] == started["trace_id"],
            "启动链断开",
        )
    health = unique(
        logs["workbench"],
        "http.request_completed",
        operation_id=ready["operation_id"],
        request_id=ready["request_id"],
        trace_id=ready["trace_id"],
    )
    check(
        health["context"] == {"method": "GET", "path": "/api/health", "status": 200},
        "探活关联不符",
    )


if __name__ == "__main__":
    try:
        data_dir, mode, *options = sys.argv[1:]
        check(not options or (mode == "staging" and len(options) == 1), "验收参数错误")
        check(
            Path(data_dir).is_absolute() and mode in {"port", "host", "staging", "window", "signal"},
            "验收参数错误",
        )
        if mode == "port":
            print_ready_port(Path(data_dir))
        else:
            evidence = json.load(sys.stdin)
            marker = evidence["marker"]
            check(isinstance(marker, str) and bool(marker), "缺少本轮敏感标记")
            logs = read_logs(Path(data_dir), marker, Path(options[0]) if options else None)
            verify_host(logs["workbench"], evidence)
            if mode != "host":
                unique(logs["workbench"], "workbench.stopping")
                if mode == "staging":
                    check(not logs["desktop"], "staging 出现 Shell 日志")
                else:
                    verify_desktop(logs, mode)
    except (OSError, KeyError, TypeError, json.JSONDecodeError, UnicodeError):
        sys.exit("日志缺失、字段缺失或格式错误")
    except ValueError as exc:
        sys.exit(str(exc))
