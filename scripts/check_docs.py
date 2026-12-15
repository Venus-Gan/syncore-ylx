#!/usr/bin/env python3
"""仓库文档、目录状态和 ADR 生命周期的轻量检查。"""

from __future__ import annotations

import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK_PATTERN = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
STATUS_PATTERN = re.compile(r"\[(目录|文件|规划|本地)(?::[^\]]+)?\]")
STATUS_FILE = ROOT / "docs/status.md"
MIGRATION_REVISIONS = ROOT / "app/backend/src/migration_revisions.py"
STATUS_HEAD_PATTERN = re.compile(r"^>\s*FUNCTIONAL_HEAD[：:]\s*`?([^`\s]+)`?\s*$", re.MULTILINE | re.IGNORECASE)
ADR_STATUSES = {"proposed", "accepted", "rejected", "deprecated", "superseded"}
PHASE_INDEX = ROOT / "docs/specs/local-harness/README.md"


def markdown_files() -> list[Path]:
    """模板中的链接在复制后才生效，因此不检查模板自身。"""
    files = [ROOT / name for name in ("README.md", "CONTRIBUTING.md", "AGENTS.md")]
    files.extend(path for path in (ROOT / "docs").rglob("*.md") if "templates" not in path.parts)
    return files


def check_markdown_links(failures: list[str]) -> None:
    for source in markdown_files():
        for target in LINK_PATTERN.findall(source.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            clean = target.split("#", 1)[0]
            if clean and not (source.parent / clean).resolve().exists():
                failures.append(f"{source.relative_to(ROOT)}: 链接不存在 -> {target}")


def check_status(failures: list[str]) -> None:
    """状态文件是当前版本事实源，并必须与迁移链的功能 head 一致。"""
    if not STATUS_FILE.is_file():
        failures.append("docs/status.md: 当前状态文件不存在")
        return

    status_text = STATUS_FILE.read_text(encoding="utf-8")
    head_match = STATUS_HEAD_PATTERN.search(status_text)
    if not head_match:
        failures.append("docs/status.md: 缺少 FUNCTIONAL_HEAD 声明")
        return

    migration_text = MIGRATION_REVISIONS.read_text(encoding="utf-8")
    revision_name = re.search(
        r"^FUNCTIONAL_HEAD\s*=\s*(REVISION_[A-Z0-9_]+)\s*$",
        migration_text,
        re.MULTILINE,
    )
    revision_value = (
        re.search(
            rf"^{re.escape(revision_name.group(1))}\s*=\s*\"([^\"]+)\"",
            migration_text,
            re.MULTILINE,
        )
        if revision_name
        else None
    )
    if not revision_value:
        failures.append("app/backend/src/migration_revisions.py: 无法解析 FUNCTIONAL_HEAD")
        return

    declared = head_match.group(1).strip().strip("`")
    expected = revision_value.group(1)
    if declared != expected:
        failures.append(f"docs/status.md: FUNCTIONAL_HEAD={declared} 与迁移链 {expected} 不一致")


def _table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _phase_statuses(status_text: str) -> dict[str, str]:
    """读取 docs/status.md 当前阶段表的 Hn -> 状态。"""
    try:
        block = status_text.split("## 1. 当前阶段", 1)[1].split("\n## ", 1)[0]
    except IndexError:
        return {}
    statuses: dict[str, str] = {}
    for line in block.splitlines():
        if not line.startswith("|"):
            continue
        cells = _table_cells(line)
        if len(cells) < 2:
            continue
        single = re.match(r"^(H\d+)\b", cells[0])
        if single:
            statuses[single.group(1)] = cells[1]
            continue
        span = re.match(r"^H(\d+)\s*[–—-]\s*H(\d+)", cells[0])
        if span:
            for number in range(int(span.group(1)), int(span.group(2)) + 1):
                statuses[f"H{number}"] = cells[1]
    return statuses


def check_phase_spec_consistency(failures: list[str]) -> None:
    """当前阶段表与 spec 索引/正文的实现状态不能互相矛盾。"""
    if not STATUS_FILE.is_file() or not PHASE_INDEX.is_file():
        return
    statuses = _phase_statuses(STATUS_FILE.read_text(encoding="utf-8"))
    rows: dict[str, list[tuple[str, Path]]] = {}
    for line in PHASE_INDEX.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = _table_cells(line)
        if len(cells) < 4 or not re.fullmatch(r"H\d+", cells[0]):
            continue
        link = re.search(r"\[[^\]]+\]\(([^)]+)\)", cells[1])
        if link is None:
            continue
        path = (PHASE_INDEX.parent / link.group(1).split("#", 1)[0]).resolve()
        rows.setdefault(cells[0], []).append((cells[-1], path))

    for phase, phase_status in statuses.items():
        if phase not in rows:
            failures.append(f"docs/specs/local-harness/README.md: 缺少当前阶段 {phase} 的 spec 行")
            continue
        completed = "已完成" in phase_status
        not_started = "未开始" in phase_status
        for state, path in rows[phase]:
            if completed and "未开始" in state:
                failures.append(
                    f"docs/specs/local-harness/README.md: {phase} 当前实现为未开始，"
                    f"但 docs/status.md 该阶段状态为 {phase_status!r}"
                )
            if completed and path.is_file() and "未实施" in metadata(path.read_text(encoding="utf-8"), "状态"):
                failures.append(f"{path.relative_to(ROOT)}: 状态仍含未实施，但 docs/status.md 的 {phase} 已完成")
            if not_started and "未开始" not in state:
                failures.append(
                    f"docs/specs/local-harness/README.md: {phase} 当前实现不是未开始，"
                    f"但 docs/status.md 该阶段状态为 {phase_status!r}"
                )


def check_history_indexes(failures: list[str]) -> None:
    """每个模块历史目录都必须有索引，避免归档后失去入口。"""
    history_dir = ROOT / "docs/history"
    if not history_dir.is_dir():
        failures.append("docs/history: 模块历史目录不存在")
        return
    for module_dir in sorted(path for path in history_dir.iterdir() if path.is_dir()):
        if not (module_dir / "README.md").is_file():
            failures.append(f"{module_dir.relative_to(ROOT)}: 缺少模块历史索引 README.md")


def check_no_machine_paths(failures: list[str]) -> None:
    machine_path = re.compile(r"(?:/home/|/Users/|[A-Za-z]:\\)")
    for source in markdown_files():
        for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            if machine_path.search(line):
                failures.append(f"{source.relative_to(ROOT)}:{number}: 包含本机绝对路径")
            if "项目总体架构与全局约定.md" in line:
                failures.append(f"{source.relative_to(ROOT)}:{number}: 引用了仓库外桌面快照")


def check_readme_tree(failures: list[str]) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    try:
        start = readme.index("```text", readme.index("## 目录树与落地状态"))
        end = readme.index("\n```", start)
    except ValueError:
        failures.append("README.md: 找不到目录树代码块")
        return

    paths: dict[int, Path] = {0: ROOT}
    for line in readme[start:end].splitlines():
        status = STATUS_PATTERN.search(line)
        if not status:
            continue
        content = line[: status.start()].rstrip()
        purpose = line[status.end() :].strip()
        if not purpose:
            failures.append(f"README.md: 目录树条目缺少用途 -> {content}")
        if content.startswith("syncore-ylx/"):
            continue

        match = re.match(r"^((?:│   |    )*)[├└]──\s+(.+)$", content)
        if not match:
            failures.append(f"README.md: 无法解析目录树条目 -> {content}")
            continue
        depth = len(match.group(1)) // 4 + 1
        name = match.group(2).strip().rstrip("/")
        path = paths.get(depth - 1, ROOT) / name
        paths[depth] = path
        for old_depth in list(paths):
            if old_depth > depth:
                del paths[old_depth]

        kind = status.group(1)
        relative = path.relative_to(ROOT)
        if kind == "目录" and not path.is_dir():
            failures.append(f"README.md: [目录] 实际不存在 -> {relative}")
        elif kind == "文件" and (not path.is_file() or path.stat().st_size == 0):
            failures.append(f"README.md: [文件] 不存在或为空 -> {relative}")
        elif kind == "规划" and path.exists():
            failures.append(f"README.md: [规划] 已存在，应更新状态 -> {relative}")


def check_module_paths(failures: list[str]) -> None:
    index = ROOT / "docs/modules/README.md"
    row_pattern = re.compile(r"^\| `([^`]+)` \| [^|]+ \| `([^`]+)` \|")
    for number, line in enumerate(index.read_text(encoding="utf-8").splitlines(), 1):
        match = row_pattern.match(line)
        if match and not (ROOT / match.group(2)).is_dir():
            failures.append(f"模块索引第 {number} 行: 代码路径不存在 -> {match.group(2)}")


def metadata(text: str, field: str) -> str:
    match = re.search(rf"^> {re.escape(field)}：(.+)$", text, re.MULTILINE)
    return match.group(1).strip() if match else ""


def check_adrs(failures: list[str]) -> None:
    adr_dir = ROOT / "docs/adr"
    index = (adr_dir / "README.md").read_text(encoding="utf-8")
    current_index, history_index = index.split("## 历史与被替代决策", 1)
    records: dict[str, dict[str, str | Path]] = {}
    seen_ids: list[str] = []

    for path in sorted(adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md")):
        text = path.read_text(encoding="utf-8")
        adr_id = metadata(text, "ID")
        status = metadata(text, "状态")
        if adr_id:
            seen_ids.append(adr_id)
        if not adr_id or status not in ADR_STATUSES:
            failures.append(f"{path.name}: 缺少合法 ID 或状态")
            continue
        if not path.name.startswith(adr_id.removeprefix("ADR-") + "-"):
            failures.append(f"{path.name}: 文件名与 {adr_id} 不一致")
        if f"]({path.name})" not in index:
            failures.append(f"ADR 索引缺少 {adr_id}")
        if status == "accepted" and f"]({path.name})" not in current_index:
            failures.append(f"{adr_id}: accepted 记录未列入当前有效决策")
        if status == "superseded" and f"]({path.name})" not in history_index:
            failures.append(f"{adr_id}: superseded 记录未列入历史决策")
        records[adr_id] = {
            "path": path,
            "status": status,
            "supersedes": metadata(text, "Supersedes"),
            "superseded_by": metadata(text, "Superseded by"),
        }

    for duplicate, count in Counter(seen_ids).items():
        if count > 1:
            failures.append(f"ADR ID 重复: {duplicate}")

    for adr_id, record in records.items():
        path = record["path"]
        assert isinstance(path, Path)
        supersedes = set(re.findall(r"ADR-\d{4}", str(record["supersedes"])))
        superseded_by = set(re.findall(r"ADR-\d{4}", str(record["superseded_by"])))
        status = record["status"]
        if status == "accepted" and superseded_by:
            failures.append(f"{adr_id}: accepted 记录不应包含 Superseded by")
        if status == "superseded" and not superseded_by:
            failures.append(f"{adr_id}: superseded 记录缺少替代者")
        for old_id in supersedes:
            old = records.get(old_id)
            if not old:
                failures.append(f"{adr_id}: 替代了不存在的 {old_id}")
                continue
            old_backlinks = set(re.findall(r"ADR-\d{4}", str(old["superseded_by"])))
            if adr_id not in old_backlinks or old["status"] != "superseded":
                failures.append(f"{adr_id} 与 {old_id}: 替代状态或双向链接不一致")
        for new_id in superseded_by:
            if new_id not in records:
                failures.append(f"{adr_id}: 替代者不存在 -> {new_id}")


def check_runbooks(failures: list[str]) -> None:
    runbook_dir = ROOT / "docs/runbooks"
    index = (runbook_dir / "README.md").read_text(encoding="utf-8")
    module_index = (ROOT / "docs/modules/README.md").read_text(encoding="utf-8")
    allowed = {"draft", "verified", "stale", "deprecated"}
    for path in sorted(runbook_dir.glob("*.md")):
        if path.name == "README.md":
            continue
        text = path.read_text(encoding="utf-8")
        status = metadata(text, "状态")
        module_id = metadata(text, "所属模块").strip("`")
        if status not in allowed:
            failures.append(f"Runbook {path.name}: 缺少合法状态")
        if not metadata(text, "最后验证"):
            failures.append(f"Runbook {path.name}: 缺少最后验证日期")
        if f"`{module_id}`" not in module_index:
            failures.append(f"Runbook {path.name}: 模块未登记 -> {module_id}")
        index_row = next((line for line in index.splitlines() if f"]({path.name})" in line), None)
        if index_row is None:
            failures.append(f"Runbook 索引缺少 {path.name}")
        elif not re.search(rf"\|\s*{re.escape(status)}\s*\|", index_row):
            failures.append(f"Runbook {path.name}: 索引状态与正文不一致")


def check_local_paths(failures: list[str]) -> None:
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for rule in ("/.local/", "/agent.local", ".archify/"):
        if rule not in ignore:
            failures.append(f".gitignore 缺少本地路径规则: {rule}")
    result = subprocess.run(
        ["git", "ls-files", "--", ".local/", "agent.local", ".archify/"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    if result.stdout.strip():
        failures.append(f"本地路径被 Git 跟踪: {result.stdout.strip()}")


def main() -> int:
    failures: list[str] = []
    check_status(failures)
    check_phase_spec_consistency(failures)
    check_history_indexes(failures)
    check_markdown_links(failures)
    check_no_machine_paths(failures)
    check_readme_tree(failures)
    check_module_paths(failures)
    check_adrs(failures)
    check_runbooks(failures)
    check_local_paths(failures)
    if failures:
        print("文档检查失败：", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print("文档状态、阶段与 Spec、历史索引、链接、目录、模块路径、ADR、Runbook 和本地路径检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
