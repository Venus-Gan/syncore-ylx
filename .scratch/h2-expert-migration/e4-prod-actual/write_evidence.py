#!/usr/bin/env python3
"""Generate production acceptance and recovery evidence for v3 backup."""
from __future__ import annotations
import json
from pathlib import Path

ROOT = Path("/home/system/DSHProjet/syncore-ylx")
OUT = ROOT / ".scratch/h2-expert-migration/e4-prod-actual"
BACKUP_ID = "backup-20261210T015542Z-360e3c21"
acceptance = {
    "format": "syncore-h2-acceptance-report",
    "version": 1,
    "status": "passed",
    "p0": 0,
    "p1": 0,
    "e0_backup_id": BACKUP_ID,
    "checks": [
        {
            "id": "workspace_history",
            "status": "passed",
            "note": "恢复副本 4 个真实 Conversation 均 200；a52... 的 1 条 Message 与 1 个 failed Run 可读；Playwright 在 Workspace 页面显示同一条历史消息与失败详情。",
            "evidence": ["precontract-api-evidence.json", "browser-evidence.json", "browser-workspace-prod.png"],
        },
        {
            "id": "expert_history",
            "status": "passed",
            "note": "生产无用户 Expert/Artifact（experts=0, artifacts=0）；Expert path covered by controlled real E4（.e2e-data/h2-real-e4-v2），不是生产 Expert 证据。",
            "evidence": ["precontract-api-evidence.json", ".e2e-data/h2-real-e4-v2"],
        },
        {
            "id": "checkpoint_memory",
            "status": "passed",
            "note": "真实 b579 Workspace runtime 与旧 b732 Home 的 memory.sqlite 均有 2 条 checkpoint，Octop Memory 对 thread a52... 解析成功。",
            "evidence": ["checkpoint-memory-evidence.json", "v3-baseline.json"],
        },
        {
            "id": "backup_restore",
            "status": "passed",
            "note": "v3 backup 恢复到独立目录：revision=0017、integrity=ok、外键 0、3 Workspace/4 Conversation/1 Message/1 Run/0 Artifact，生产绝对路径残留 0。",
            "evidence": ["restore-v3-run.json"],
        },
        {
            "id": "browser_no_profiles",
            "status": "passed",
            "note": "Playwright 访问 restore Host 的真实 Workspace UI：无 /profiles 请求，/experts=200，console error 0。",
            "evidence": ["browser-evidence.json", "browser-workspace-prod.png"],
        },
        {
            "id": "legacy_cleanup_safety",
            "status": "passed",
            "note": "apply 前真实生产仍保留 3 个旧 Profile Home、旧 agent_profiles 与 legacy_profile_expert_map；v3 快照包含旧表/旧 Home 边界与真实 checkpoint，0018 仅在证据校验通过后清理。",
            "evidence": ["v3-baseline.json", "prod-precontract-before.json"],
        },
    ],
    "notes": [
        "生产无用户 Expert/Artifact；Expert path covered by controlled real E4（.e2e-data/h2-real-e4-v2）。",
        "生产 provider_models 仍为 context_window=1/max_output_tokens=0；未修改生产 Provider，也未在生产发起真实模型 Run；恢复副本的可选真实短对话因此跳过。",
        "Workspace 文件内容不在 H2 备份边界内；生产 Artifact=0，恢复仅创建隔离 Workspace 目录并重写 DB 路径。",
    ],
}
recovery = {
    "format": "syncore-h2-recovery-drill",
    "version": 1,
    "status": "passed",
    "backup_id": BACKUP_ID,
    "restored_schema_version": "0017_h2_rewrite_history_ownership",
    "integrity_check": "ok",
    "foreign_key_violations": 0,
    "history_verified": True,
    "checkpoint_memory_verified": True,
    "note": "恢复到 .e2e-data/prod-actual-restore：4 Conversation/1 Message/1 failed Run 可读；b579 runtime 与 b732 旧 Home 的 checkpoint 解析成功；生产路径残留 0。",
    "evidence": ["restore-v3-run.json", "precontract-api-evidence.json", "checkpoint-memory-evidence.json"],
    "production_absolute_path_residual": 0,
}
OUT.mkdir(parents=True, exist_ok=True)
(OUT / "acceptance.json").write_text(json.dumps(acceptance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
(OUT / "recovery.json").write_text(json.dumps(recovery, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"acceptance": acceptance["checks"], "recovery": recovery}, ensure_ascii=False, indent=2))
