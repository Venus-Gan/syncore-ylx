#!/usr/bin/env python3
"""Deterministic production-root manifest: metadata + per-file SHA-256."""
from __future__ import annotations
import hashlib, json, os, stat, sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
out = Path(sys.argv[2]).resolve()
entries = []
agg = hashlib.sha256()
for current, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
    dirnames.sort(); filenames.sort()
    cur = Path(current)
    rel_dir = cur.relative_to(root).as_posix()
    if rel_dir != ".":
        st = cur.lstat()
        entries.append({"path": rel_dir, "type": "dir", "mode": stat.S_IMODE(st.st_mode), "mtime_ns": st.st_mtime_ns})
    for name in filenames + [d for d in dirnames if (cur/d).is_symlink()]:
        p = cur / name
        rel = p.relative_to(root).as_posix()
        st = p.lstat()
        if stat.S_ISLNK(st.st_mode):
            target = os.readlink(p)
            item = {"path": rel, "type": "symlink", "mode": stat.S_IMODE(st.st_mode), "mtime_ns": st.st_mtime_ns, "target": target}
        elif stat.S_ISREG(st.st_mode):
            h = hashlib.sha256()
            with p.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024*1024), b""):
                    h.update(chunk)
            item = {"path": rel, "type": "file", "mode": stat.S_IMODE(st.st_mode), "size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": h.hexdigest()}
        else:
            item = {"path": rel, "type": "other", "mode": stat.S_IMODE(st.st_mode), "mtime_ns": st.st_mtime_ns}
        entries.append(item)
entries.sort(key=lambda e: e["path"])
for e in entries:
    agg.update(json.dumps(e, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    agg.update(b"\n")
st = root.lstat()
payload = {"root": str(root), "root_mtime_ns": st.st_mtime_ns, "entry_count": len(entries), "tree_sha256": agg.hexdigest(), "entries": entries}
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k:v for k,v in payload.items() if k != "entries"}, ensure_ascii=False))
