#!/usr/bin/env python3
"""在 0017 pre-contract Host 上执行两次真实模型 Run；不记录 token/密钥。"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8765"
ROOT = Path("/home/system/DSHProjet/syncore-ylx")
SOURCE = ROOT / ".e2e-data/prod-migration-copy/source"
OUT = ROOT / ".scratch/h2-expert-migration/e4-prod"
TOKEN = (SOURCE / "local-api-token").read_text(encoding="ascii").strip()
HEADERS = {"x-syncore-token": TOKEN, "Content-Type": "application/json"}


def request(method: str, path: str, body: dict | None = None, timeout: float = 30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        raise RuntimeError(f"{method} {path} -> {exc.code}: {raw[:1000].decode(errors='replace')}") from exc


def get_snapshot(conversation_id: str):
    return request("GET", f"/api/workbench/conversations/{conversation_id}/snapshot")[1]


def create_run(conversation_id: str, operation_id: str, message: str) -> str:
    status, body = request(
        "POST",
        f"/api/workbench/conversations/{conversation_id}/runs",
        {"message": message, "operation_id": operation_id},
    )
    if status != 202:
        raise RuntimeError(f"create run status {status}")
    return body["run"]["id"]


def wait_to_terminal(conversation_id: str, run_id: str, started: float, timeout: float = 300):
    approvals = 0
    last_status = None
    while time.monotonic() - started < timeout:
        status, run = request("GET", f"/api/workbench/runs/{run_id}")
        current = run["status"]
        if current != last_status:
            print(f"  run {run_id}: {current} after {time.monotonic()-started:.1f}s", flush=True)
            last_status = current
        if current in {"succeeded", "failed", "cancelled", "interrupted"}:
            return run
        if current == "waiting_for_approval":
            snapshot = get_snapshot(conversation_id)
            approval = snapshot.get("approval") or {}
            approval_id = approval.get("approval_id")
            if not approval_id:
                raise RuntimeError("run waiting for approval but snapshot has no approval_id")
            if approvals >= 1:
                raise RuntimeError("more than one approval requested")
            status_code, approved = request(
                "POST", f"/api/workbench/runs/{run_id}/approval", {"decision": "approve"}
            )
            if status_code != 200:
                raise RuntimeError(f"approval status {status_code}")
            approvals += 1
            print(f"  approved {approval_id} after {time.monotonic()-started:.1f}s", flush=True)
        time.sleep(1.0)
    raise TimeoutError(f"run {run_id} not terminal after {timeout}s; last={last_status}")


def counts(conversation_id: str):
    snapshot = get_snapshot(conversation_id)
    return {
        "messages": len(snapshot.get("messages") or []),
        "runs": len(snapshot.get("runs") or []),
        "artifacts": len(snapshot.get("artifacts") or []),
        "a2ui_messages": len(snapshot.get("a2ui_messages") or []),
        "active_run_id": snapshot.get("active_run_id"),
        "approval": snapshot.get("approval"),
        "last_seq": snapshot.get("last_seq"),
    }


def run_one(conversation_id: str, tag: str, message: str):
    before = counts(conversation_id)
    started = time.monotonic()
    run_id = create_run(conversation_id, f"e4-real-{tag}-001", message)
    print(f"[{tag}] created {run_id}", flush=True)
    run = wait_to_terminal(conversation_id, run_id, started)
    elapsed = round(time.monotonic() - started, 3)
    after = counts(conversation_id)
    snapshot = get_snapshot(conversation_id)
    run_messages = [m for m in snapshot.get("messages") or [] if m.get("run_id") == run_id]
    run_artifacts = [a for a in snapshot.get("artifacts") or [] if a.get("run_id") == run_id]
    downloads = []
    for artifact in run_artifacts:
        req = urllib.request.Request(
            BASE + f"/api/workbench/artifacts/{artifact['id']}", headers={"x-syncore-token": TOKEN}
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read()
        downloads.append(
            {
                "id": artifact["id"],
                "name": artifact["name"],
                "root_kind": artifact.get("root_kind"),
                "relative_path": artifact.get("relative_path"),
                "status": response.status,
                "bytes": len(raw),
                "sha256_expected": artifact.get("content_hash"),
                "text": raw.decode("utf-8", errors="replace")[:200],
            }
        )
    result = {
        "conversation_id": conversation_id,
        "tag": tag,
        "run_id": run_id,
        "status": run["status"],
        "elapsed_seconds": elapsed,
        "error": run.get("error"),
        "before": before,
        "after": after,
        "new_messages": len(run_messages),
        "assistant_messages": [m.get("content", "")[:500] for m in run_messages if m.get("role") == "assistant"],
        "new_artifacts": len(run_artifacts),
        "artifact_downloads": downloads,
        "usage": run.get("usage"),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    return result


def main() -> int:
    if request("GET", "/api/health")[0] != 200:
        raise SystemExit("host not healthy")
    out = []
    short = "请只用一句话回答：H2 真实 E4 已连接。不要调用任何工具。"
    out.append(
        run_one(
            "conversation-default",
            "default",
            "请用 write_file 工具把文本 REAL-E4-DEFAULT 写入相对路径 artifacts/e4-default.txt。"
            "只写一次，不要询问，完成后再用一句话确认。",
        )
    )
    out.append(
        run_one(
            "conversation-expert",
            "expert",
            "请用 write_file 工具把文本 REAL-E4-EXPERT 写入相对路径 artifacts/e4-expert.txt。"
            "只写一次，不要询问，完成后再用一句话确认。",
        )
    )
    (OUT / "real-runs-0017.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
