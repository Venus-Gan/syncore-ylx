#!/usr/bin/env python3
"""Verify real production history on the restored pre-contract Host."""
from __future__ import annotations
import json, time, urllib.error, urllib.request
from pathlib import Path

ROOT = Path("/home/system/DSHProjet/syncore-ylx")
RESTORE = ROOT / ".e2e-data/prod-actual-restore"
OUT = ROOT / ".scratch/h2-expert-migration/e4-prod-actual"
BASE = "http://127.0.0.1:8766"
TOKEN = (RESTORE / "local-api-token").read_text(encoding="ascii").strip()
HEADERS = {"x-syncore-token": TOKEN, "Content-Type": "application/json"}

def request(method, path, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            ctype = response.headers.get_content_type()
            return response.status, json.loads(raw) if raw and ctype == "application/json" else raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try: body = json.loads(raw)
        except Exception: body = raw[:500].decode(errors="replace")
        return exc.code, body

def main():
    health_status, health = request("GET", "/api/health")
    bootstrap_status, bootstrap = request("GET", "/api/workbench/bootstrap")
    experts_status, experts = request("GET", "/api/workbench/experts")
    profiles_status, profiles_body = request("GET", "/api/workbench/profiles")
    conversation_ids = [c["id"] for c in bootstrap.get("conversations", [])]
    snapshots = {}
    for cid in conversation_ids:
        status, snapshot = request("GET", f"/api/workbench/conversations/{cid}/snapshot")
        snapshots[cid] = {
            "status": status,
            "title": snapshot.get("conversation", {}).get("title"),
            "owner": snapshot.get("owner"),
            "messages": [{"role": m.get("role"), "content": m.get("content")} for m in snapshot.get("messages", [])],
            "runs": [{"id": r["id"], "status": r["status"], "error": r.get("error")} for r in snapshot.get("runs", [])],
            "artifacts": snapshot.get("artifacts", []),
        }
    real_a52 = snapshots.get("a52e9072b74c4366b5c9194d8a5132d8", {})
    checks = {
        "health": health_status == 200,
        "bootstrap": bootstrap_status == 200,
        "three_workspaces": len(bootstrap.get("workspaces", [])) == 3,
        "four_conversations": len(conversation_ids) == 4 and all(v["status"] == 200 for v in snapshots.values()),
        "real_message_readable": any("你好啊，你有什么功能" in (m.get("content") or "") for m in real_a52.get("messages", [])),
        "real_failed_run_readable": any(r["id"] == "2254d38ef4c2439992a4c0e8ee039ce4" and r["status"] == "failed" for r in real_a52.get("runs", [])),
        "zero_experts": experts_status == 200 and experts == [],
        "profiles_404": profiles_status == 404,
    }
    payload = {
        "base": BASE,
        "workspaces": bootstrap.get("workspaces", []),
        "current_workspace_id": bootstrap.get("current_workspace_id"),
        "experts_status": experts_status,
        "experts": experts,
        "profiles_status": profiles_status,
        "profiles_body": profiles_body,
        "conversation_ids": conversation_ids,
        "snapshots": snapshots,
        "checks": checks,
        "optional_real_run": "skipped: production provider_models metadata remains context_window=1/max_output_tokens=0; no real-model run was attempted or needed; controlled real E4 covers model path.",
    }
    (OUT / "precontract-api-evidence.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"checks": checks, "conversation_ids": conversation_ids, "experts": experts, "profiles_status": profiles_status, "counts": {k: len(v.get("messages", [])) for k, v in snapshots.items()}}, ensure_ascii=False, indent=2))
    if not all(checks.values()):
        raise SystemExit(1)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
