#!/usr/bin/env python3
"""验证恢复副本的 API、历史、Artifact、旧 API 消失及真实短对话。"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8766"
ROOT = Path("/home/system/DSHProjet/syncore-ylx")
RESTORE = ROOT / ".e2e-data/h2-real-e4-v2/restore"
OUT = ROOT / ".scratch/h2-expert-migration/e4-v2"
TOKEN = (RESTORE / "local-api-token").read_text(encoding="ascii").strip()
HEADERS = {"x-syncore-token": TOKEN, "Content-Type": "application/json"}


def request(method: str, path: str, body: dict | None = None, timeout: float = 30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            content_type = response.headers.get_content_type()
            return response.status, json.loads(raw) if raw and content_type == "application/json" else raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = raw[:500].decode(errors="replace")
        return exc.code, parsed


def main() -> int:
    health_status, _ = request("GET", "/api/health")
    bootstrap_status, bootstrap = request("GET", "/api/workbench/bootstrap")
    profiles_status, profiles_body = request("GET", "/api/workbench/profiles")
    experts_status, experts = request("GET", "/api/workbench/experts")
    snapshots = {}
    downloads = []
    for conversation_id in ("conversation-default", "conversation-expert"):
        status, snapshot = request("GET", f"/api/workbench/conversations/{conversation_id}/snapshot")
        if status != 200:
            raise RuntimeError(f"snapshot {conversation_id} -> {status}: {snapshot}")
        history = [m for m in snapshot["messages"] if m.get("content") == "历史消息"]
        artifacts = snapshot["artifacts"]
        conversation_downloads = []
        for artifact in artifacts:
            req = urllib.request.Request(
                BASE + f"/api/workbench/artifacts/{artifact['id']}",
                headers={"x-syncore-token": TOKEN},
            )
            with urllib.request.urlopen(req, timeout=30) as response:
                raw = response.read()
            conversation_downloads.append(
                {
                    "id": artifact["id"],
                    "name": artifact["name"],
                    "root_kind": artifact.get("root_kind"),
                    "relative_path": artifact.get("relative_path"),
                    "content_hash": artifact.get("content_hash"),
                    "http_status": response.status,
                    "bytes": len(raw),
                    "text": raw.decode("utf-8", errors="replace")[:100],
                }
            )
        snapshots[conversation_id] = {
            "status": status,
            "owner": snapshot.get("owner"),
            "message_count": len(snapshot["messages"]),
            "historical_message_count": len(history),
            "runs": [
                {"id": run["id"], "status": run["status"], "provider_id": run.get("provider_id"), "model": run.get("model")}
                for run in snapshot["runs"]
            ],
            "artifacts": [
                {"id": item["id"], "name": item["name"], "run_id": item.get("run_id")} for item in artifacts
            ],
            "artifact_downloads": conversation_downloads,
        }
        downloads.extend(conversation_downloads)

    started = time.monotonic()
    run_status, created = request(
        "POST",
        "/api/workbench/conversations/conversation-default/runs",
        {
            "message": "请只回复：RESTORE-E4-OK。不要调用任何工具。",
            "operation_id": "e4-restore-real-001",
        },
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
    status, after = request("GET", "/api/workbench/conversations/conversation-default/snapshot")
    run_messages = [m for m in after["messages"] if m.get("run_id") == run_id]
    result = {
        "health_status": health_status,
        "bootstrap_status": bootstrap_status,
        "workspace_ids": [w["id"] for w in bootstrap.get("workspaces", [])],
        "expert_ids": [e["id"] for e in bootstrap.get("experts", [])],
        "current_workspace_id": bootstrap.get("current_workspace_id"),
        "profiles_status": profiles_status,
        "profiles_body": profiles_body,
        "experts_status": experts_status,
        "experts": [{"id": e["id"], "name": e["name"], "model": e.get("model"), "provider_id": e.get("provider_id")} for e in experts],
        "snapshots": snapshots,
        "artifact_downloads": downloads,
        "restore_real_run": {
            "run_id": run_id,
            "status": last["status"],
            "elapsed_seconds": elapsed,
            "error": last.get("error"),
            "usage": last.get("usage"),
            "assistant_messages": [m.get("content") for m in run_messages if m.get("role") == "assistant"],
        },
        "checks": {
            "bootstrap": bootstrap_status == 200,
            "workspace_history": snapshots["conversation-default"]["historical_message_count"] > 0,
            "expert_history": snapshots["conversation-expert"]["historical_message_count"] > 0,
            "artifact_downloads": all(d["http_status"] == 200 and d["bytes"] > 0 for d in downloads),
            "experts_api": experts_status == 200 and len(experts) == 1,
            "profiles_404": profiles_status == 404,
            "restore_real_run": last["status"] == "succeeded",
        },
    }
    if not all(result["checks"].values()):
        raise RuntimeError(f"restore checks failed: {result['checks']}")
    (OUT / "restore-api-evidence.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
