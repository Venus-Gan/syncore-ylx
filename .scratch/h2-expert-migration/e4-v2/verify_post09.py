#!/usr/bin/env python3
"""验证 0018 正常 Host 的历史、Artifact、Expert/Workspace 与旧 API。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8765"
ROOT = Path("/home/system/DSHProjet/syncore-ylx")
SOURCE = ROOT / ".e2e-data/h2-real-e4-v2/source"
OUT = ROOT / ".scratch/h2-expert-migration/e4-v2"
TOKEN = (SOURCE / "local-api-token").read_text(encoding="ascii").strip()
HEADERS = {"x-syncore-token": TOKEN, "Content-Type": "application/json"}


def request(method: str, path: str):
    req = urllib.request.Request(BASE + path, method=method, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read()
            ctype = response.headers.get_content_type()
            return response.status, json.loads(raw) if raw and ctype == "application/json" else raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            body = json.loads(raw)
        except Exception:
            body = raw[:300].decode(errors="replace")
        return exc.code, body


def main() -> int:
    health_status, _ = request("GET", "/api/health")
    bootstrap_status, bootstrap = request("GET", "/api/workbench/bootstrap")
    experts_status, experts = request("GET", "/api/workbench/experts")
    profiles_status, profiles_body = request("GET", "/api/workbench/profiles")
    config_status, config = request("GET", "/api/workbench/workspaces/workspace-e4/runtime-config")
    snapshots = {}
    downloads = []
    for conversation_id in ("conversation-default", "conversation-expert"):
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
            "owner": snapshot.get("owner"),
            "message_count": len(snapshot.get("messages", [])),
            "historical_message_count": sum(1 for m in snapshot.get("messages", []) if m.get("content") == "历史消息"),
            "run_statuses": [r["status"] for r in snapshot.get("runs", [])],
            "artifacts": artifact_rows,
        }
    checks = {
        "health": health_status == 200,
        "bootstrap": bootstrap_status == 200,
        "workspace_history": snapshots["conversation-default"]["historical_message_count"] > 0,
        "expert_history": snapshots["conversation-expert"]["historical_message_count"] > 0,
        "all_runs_succeeded": all(s == "succeeded" for s in sum((v["run_statuses"] for v in snapshots.values()), [])),
        "artifact_downloads": len(downloads) == 4 and all(d["http_status"] == 200 and d["bytes"] > 0 for d in downloads),
        "experts_api": experts_status == 200 and len(experts) == 1,
        "workspace_runtime_config": config_status == 200 and config.get("provider_id") == "test",
        "profiles_404": profiles_status == 404,
    }
    payload = {
        "health_status": health_status,
        "bootstrap_status": bootstrap_status,
        "experts_status": experts_status,
        "experts": [{"id": e["id"], "name": e["name"], "model": e.get("model")} for e in experts],
        "profiles_status": profiles_status,
        "profiles_body": profiles_body,
        "workspace_runtime_config": config,
        "snapshots": snapshots,
        "artifact_downloads": downloads,
        "checks": checks,
    }
    if not all(checks.values()):
        raise RuntimeError(f"post-09 checks failed: {checks}")
    (OUT / "post09-api-evidence.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
