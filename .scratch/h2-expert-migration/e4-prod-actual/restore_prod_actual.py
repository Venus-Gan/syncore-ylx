#!/usr/bin/env python3
"""Restore production 0017 v3 into an isolated dir and relocate all DB paths."""
from __future__ import annotations
import json, os, shutil, sqlite3, sys
from pathlib import Path

ROOT = Path("/home/system/DSHProjet/syncore-ylx")
PROD = Path("/home/system/.syncore-ylx")
RESTORE = ROOT / ".e2e-data/prod-actual-restore"
OUT = ROOT / ".scratch/h2-expert-migration/e4-prod-actual"
sys.path.insert(0, str(ROOT / "app/backend/src"))
from backup import restore_backup  # noqa: E402

def copy_tree(source: Path, target: Path):
    if target.exists():
        raise RuntimeError(f"target exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, symlinks=True)
    os.chmod(target, 0o700)

def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: restore_prod_actual.py <backup-dir>")
    backup_dir = Path(sys.argv[1]).resolve()
    if RESTORE.exists():
        raise SystemExit(f"restore target exists: {RESTORE}")
    restored = restore_backup(backup_dir, target_dir=RESTORE)
    db = RESTORE / "workbench.db"
    os.replace(restored.database_path, db)
    os.chmod(db, 0o600)
    shutil.copy2(PROD / "local-api-token", RESTORE / "local-api-token")
    os.chmod(RESTORE / "local-api-token", 0o600)

    with sqlite3.connect(f"file:{PROD/'workbench.db'}?mode=ro", uri=True) as src:
        workspaces = src.execute("SELECT id, root_path FROM workspaces ORDER BY created_at").fetchall()
        wrcs = src.execute("SELECT id, workspace_id, runtime_home, legacy_agent_home FROM workspace_runtime_configs ORDER BY id").fetchall()
        experts = src.execute("SELECT id, source_workspace_id, agent_home, working_root FROM experts ORDER BY id").fetchall()
        mappings = src.execute("SELECT legacy_profile_id, legacy_agent_home FROM legacy_profile_expert_map ORDER BY legacy_profile_id").fetchall()
        profiles = src.execute("SELECT id, agent_home FROM agent_profiles ORDER BY id").fetchall()

    workspace_roots = {}
    workspace_sources = {}
    for wid, raw in workspaces:
        source = Path(str(raw)).expanduser()
        target = RESTORE / "workspaces" / str(wid)
        if not source.is_dir() or source.is_symlink():
            raise RuntimeError(f"workspace root unsafe: {source}")
        target.mkdir(parents=True, exist_ok=False)
        os.chmod(target, 0o700)
        workspace_roots[str(wid)] = target
        workspace_sources[str(wid)] = source

    home_sources = []
    for _, _, runtime_home, legacy_home in wrcs:
        home_sources.extend([runtime_home, legacy_home])
    for _, _, agent_home, _ in experts:
        home_sources.append(agent_home)
    for _, legacy_home in mappings:
        home_sources.append(legacy_home)
    for _, agent_home in profiles:
        home_sources.append(agent_home)

    path_map = {}
    copied = []
    for raw in home_sources:
        raw_s = str(raw)
        if raw_s in path_map:
            continue
        source = Path(raw_s).expanduser()
        try:
            rel = source.resolve().relative_to(PROD.resolve())
        except ValueError as exc:
            raise RuntimeError(f"home outside production data root: {source}") from exc
        target = RESTORE / rel
        path_map[raw_s] = str(target)
        if target.exists():
            continue
        if source.is_symlink():
            raise RuntimeError(f"home is symlink: {source}")
        if source.is_dir():
            copy_tree(source, target)
            copied.append(str(target))
        elif source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            copied.append(str(target))
        else:
            target.mkdir(parents=True, exist_ok=True)
            os.chmod(target, 0o700)
            copied.append(str(target))

    workspace_path_map = {str(source): str(workspace_roots[wid]) for wid, source in workspace_sources.items()}
    with sqlite3.connect(db) as conn:
        for wid, source in workspace_sources.items():
            conn.execute("UPDATE workspaces SET root_path=? WHERE id=?", (str(workspace_roots[wid]), wid))
        for cid, wid, runtime_home, legacy_home in wrcs:
            conn.execute("UPDATE workspace_runtime_configs SET runtime_home=?, legacy_agent_home=? WHERE id=?",
                         (path_map[str(runtime_home)], path_map[str(legacy_home)], cid))
        for eid, swid, agent_home, _working_root in experts:
            conn.execute("UPDATE experts SET agent_home=?, working_root=? WHERE id=?",
                         (path_map[str(agent_home)], str(workspace_roots[str(swid)]), eid))
        for pid, legacy_home in mappings:
            conn.execute("UPDATE legacy_profile_expert_map SET legacy_agent_home=? WHERE legacy_profile_id=?",
                         (path_map[str(legacy_home)], pid))
        for pid, agent_home in profiles:
            conn.execute("UPDATE agent_profiles SET agent_home=? WHERE id=?", (path_map[str(agent_home)], pid))
        conn.commit()

        forbidden = [(str(PROD), "prefix"), ("/home/system/syncore-workspace", "prefix"), ("/home/system/DSHProjet/home", "prefix"), ("/home/system/DSHProjet", "exact")]
        residual = []
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for table in tables:
            for row in conn.execute(f'PRAGMA table_info("{table}")'):
                column = row[1]
                if str(row[2]).upper() not in {"TEXT", "VARCHAR", "CHAR", "CLOB"}:
                    continue
                for value, mode in forbidden:
                    if mode == "exact":
                        count = conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE CAST("{column}" AS TEXT) = ?', (value,)).fetchone()[0]
                    else:
                        count = conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE instr(CAST("{column}" AS TEXT), ?) > 0', (value,)).fetchone()[0]
                    if count:
                        residual.append({"table": table, "column": column, "value": value, "mode": mode, "rows": count})
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        integrity = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
        counts = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                  for t in ("workspaces", "agent_profiles", "conversations", "messages", "runs", "artifacts", "experts", "workspace_runtime_configs")}
    if residual:
        raise RuntimeError(f"restored DB still has production paths: {residual}")
    payload = {
        "restore_data": str(RESTORE),
        "backup_dir": str(backup_dir),
        "backup_id": restored.manifest["backup_id"],
        "revision": revision,
        "integrity_check": integrity,
        "foreign_key_violations": len(fk),
        "counts": counts,
        "workspace_roots": {k: str(v) for k, v in workspace_roots.items()},
        "workspace_source_roots": {k: str(v) for k, v in workspace_sources.items()},
        "copied_homes": copied,
        "forbidden_path_residual": residual,
        "workspace_content_note": "v3 backup does not include Workspace files; isolated roots created, no production Workspace content copied; artifacts=0.",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "restore-v3-result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
