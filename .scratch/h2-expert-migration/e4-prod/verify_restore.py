#!/usr/bin/env python3
"""验证真实 0014 副本恢复后的 6 个 Conversation、4 个 Workspace 与真实短对话。"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8766"
ROOT = Path("/home/system/DSHProjet/syncore-ylx")
RESTORE = ROOT / ".e2e-data/prod-migration-copy/restore"
OUT = ROOT / ".scratch/h2-expert-migration/e4-prod"
TOKEN = (RESTORE / "local-api-token").read_text(encoding="ascii").strip()
HEADERS = {"x-syncore-token": TOKEN, "Content-Type": "application/json"}
REAL_CONVERSATIONS = {
    "a52e9072b74c4366b5c9194d8a5132d8": "你好啊，你有什么功能",
    "312bf1ae1af04994883f7be8ce89b2ae": "新的会话",
    "c4e2c090713a4a1b8fdeca8fe4fd914f": "未命名探索",
    "e8a94a76df0049edb3296c5a14a60116": "新的会话",
}


def request(method: str, path: str, body: dict | None = None, timeout: float = 30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            ctype = response.headers.get_content_type()
            return response.status, json.loads(raw) if raw and ctype == "application/json" else raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            body = json.loads(raw)
        except Exception:
            body = raw[:500].decode(errors="replace")
        return exc.code, body


def main() -> int:
    health_status, _ = request("GET", "/api/health")
    bootstrap_status, bootstrap = request("GET", "/api/workbench/bootstrap")
    experts_status, experts = request("GET", "/api/workbench/experts")
    profiles_status, profiles_body = request("GET", "/api/workbench/profiles")
    conversation_ids = [c["id"] for c in bootstrap.get("conversations", [])]
    snapshots = {}
    downloads = []
    for conversation_id in conversation_ids:
        status, snapshot = request("GET", f"/api/workbench/conversations/{conversation_id}/snapshot")
        artifact_rows = []
        for artifact in snapshot.get("artifacts", []):
            req = urllib.request.Request(
                BASE + f"/api/workbench/artifacts/{artifact['id']}",
                headers={"x-syncore-token": TOKEN},
            )
            with urllib.request.urlopen(req, timeout=30) as response:
                raw = response.read()
            item = {
                "id": artifact["id"],
                "name": artifact["name"],
                "root_kind": artifact.get("root_kind"),
                "http_status": response.status,
                "bytes": len(raw),
                "text": raw.decode("utf-8", errors="replace")[:100],
            }
            artifact_rows.append(item)
            downloads.append(item)
        snapshots[conversation_id] = {
            "status": status,
            "title": snapshot.get("conversation", {}).get("title"),
            "owner": snapshot.get("owner"),
            "message_count": len(snapshot.get("messages", [])),
            "messages": [m.get("content", "")[:120] for m in snapshot.get("messages", [])],
            "runs": [{"id": r["id"], "status": r["status"]} for r in snapshot.get("runs", [])],
            "artifacts": artifact_rows,
        }

    started = time.monotonic()
    run_status, created = request(
        "POST",
        "/api/workbench/conversations/conversation-default/runs",
        {"message": "请只回复：RESTORE-PROD-E4-OK。不要调用任何工具。", "operation_id": "e4-prod-restore-real-001"},
    )
    if run_status != 202:
        raise RuntimeError(f"restore real run create -> {run_status}: {created}")
    run_id = created["run"]["id"]
    last = None
    while time.monotonic() - started < 180:
        status, run = request("GET", f"/api/workbench/runs/{run_id}")
        last = run
        if run["status"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            break
        time.sleep(1)
    else:
        raise TimeoutError(f"restore real run {run_id} did not settle")
    elapsed = round(time.monotonic() - started, 3)
    _, after = request("GET", "/api/workbench/conversations/conversation-default/snapshot")
    run_messages = [m for m in after.get("messages", []) if m.get("run_id") == run_id]

    real_all_present = all(conversation_id in snapshots for conversation_id in REAL_CONVERSATIONS)
    real_a52 = snapshots.get("a52e9072b74c4366b5c9194d8a5132d8", {})
    checks = {
        "health": health_status == 200,
        "bootstrap": bootstrap_status == 200,
        "four_workspaces": len(bootstrap.get("workspaces", [])) == 4,
        "six_conversations": len(conversation_ids) == 6,
        "real_four_conversations_present": real_all_present,
        "real_failed_run_readable": any(r["id"] == "2254d38ef4c2439992a4c0e8ee039ce4" for r in real_a52.get("runs", [])),
        "real_history_message_readable": any("你好啊，你有什么功能" in m for m in real_a52.get("messages", [])),
        "test_workspace_history": any("历史消息" in m for m in snapshots.get("conversation-default", {}).get("messages", [])),
        "test_expert_history": any("历史消息" in m for m in snapshots.get("conversation-expert", {}).get("messages", [])),
        "artifact_downloads": len(downloads) == 4 and all(d["http_status"] == 200 and d["bytes"] > 0 for d in downloads),
        "experts_api": experts_status == 200 and len(experts) == 1,
        "profiles_404": profiles_status == 404,
        "restore_real_run": last["status"] == "succeeded",
    }
    payload = {
        "health_status": health_status,
        "bootstrap_status": bootstrap_status,
        "current_workspace_id": bootstrap.get("current_workspace_id"),
        "workspaces": bootstrap.get("workspaces", []),
        "experts": experts,
        "profiles_status": profiles_status,
        "profiles_body": profiles_body,
        "conversation_ids": conversation_ids,
        "snapshots": snapshots,
        "downloads": downloads,
        "restore_real_run": {
            "run_id": run_id,
            "status": last["status"],
            "elapsed_seconds": elapsed,
            "error": last.get("error"),
            "usage": last.get("usage"),
            "assistant_messages": [m.get("content") for m in run_messages if m.get("role") == "assistant"],
        },
        "checks": checks,
    }
    if not all(checks.values()):
        raise RuntimeError(f"restore checks failed: {checks}")
    (OUT / "restore-api-evidence.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
