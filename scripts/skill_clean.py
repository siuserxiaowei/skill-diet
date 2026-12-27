#!/usr/bin/env python3
"""Reversible cleanup, SSOT symlink consolidation, config pruning, and restore engine.

Zero third-party dependencies (Python 3.9+ stdlib).
Never hard-deletes live skills during quarantine; always writes MANIFEST.json
and an executable restore.sh script. Permanent deletion requires `purge --yes`.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import stat
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from skill_audit import PROTECTED_SELF, default_roots


def load_manifest(archive_dir: pathlib.Path) -> Dict[str, Any]:
    mf = archive_dir / "MANIFEST.json"
    if mf.exists():
        return json.loads(mf.read_text(encoding="utf-8"))
    return {
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "archive_dir": str(archive_dir),
        "entries": [],
    }


def save_manifest_and_restore(archive_dir: pathlib.Path, manifest: Dict[str, Any]) -> None:
    archive_dir.mkdir(parents=True, exist_ok=True)
    mf = archive_dir / "MANIFEST.json"
    mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    restore_sh = archive_dir / "restore.sh"
    script_body = f"""#!/usr/bin/env bash
set -euo pipefail
ARCHIVE_DIR="{archive_dir}"
TARGET="${{1:-}}"
if [ -z "$TARGET" ]; then
  echo "Usage: $0 all | <skill-name>"
  exit 1
fi
python3 - "$ARCHIVE_DIR" "$TARGET" <<'PY'
import json, os, pathlib, shutil, sys
archive_dir = pathlib.Path(sys.argv[1])
selector = sys.argv[2]
manifest = json.loads((archive_dir / "MANIFEST.json").read_text(encoding="utf-8"))
restored = 0
skipped = 0
for entry in reversed(manifest.get("entries", [])):
    if selector != "all" and entry.get("name") != selector and entry.get("bucket") != selector:
        continue
    orig = pathlib.Path(entry["original_path"])
    if orig.exists() or orig.is_symlink():
        print(f"SKIP (already exists): {{orig}}")
        skipped += 1
        continue
    orig.parent.mkdir(parents=True, exist_ok=True)
    kind = entry.get("kind")
    if kind == "symlink":
        os.symlink(entry["symlink_target"], str(orig))
        restored += 1
    else:
        archived = pathlib.Path(entry["archived_path"])
        if archived.exists():
            shutil.move(str(archived), str(orig))
            restored += 1
        else:
            print(f"MISSING archived payload: {{archived}}")
print(f"Done: restored={{restored}}, skipped={{skipped}}")
PY
"""
    restore_sh.write_text(script_body, encoding="utf-8")
    restore_sh.chmod(restore_sh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _unique_dest(base_dir: pathlib.Path, name: str) -> pathlib.Path:
    base_dir.mkdir(parents=True, exist_ok=True)
    cand = base_dir / name
    idx = 1
    while cand.exists() or cand.is_symlink():
        cand = base_dir / f"{name}__{idx}"
        idx += 1
    return cand


def quarantine_paths(
    archive_dir: pathlib.Path,
    paths: Sequence[pathlib.Path],
    bucket: str = "quarantined",
    reason: str = "user confirmed",
) -> Dict[str, Any]:
    manifest = load_manifest(archive_dir)
    moved = 0
    unlinked = 0
    skipped: List[str] = []

    for p in paths:
        if p.name == PROTECTED_SELF:
            skipped.append(f"{p} (refused: protected self)")
            continue
        if not p.exists() and not p.is_symlink():
            skipped.append(f"{p} (not found)")
            continue

        if p.is_symlink():
            target = os.readlink(p)
            p.unlink()
            manifest["entries"].append({
                "name": p.name,
                "bucket": bucket,
                "kind": "symlink",
                "original_path": str(p),
                "symlink_target": target,
                "archived_path": "",
                "reason": reason,
            })
            unlinked += 1
        else:
            dest = _unique_dest(archive_dir / bucket, p.name)
            shutil.move(str(p), str(dest))
            manifest["entries"].append({
                "name": p.name,
                "bucket": bucket,
                "kind": "dir" if dest.is_dir() else "file",
                "original_path": str(p),
                "symlink_target": "",
                "archived_path": str(dest),
                "reason": reason,
            })
            moved += 1

    save_manifest_and_restore(archive_dir, manifest)
    return {"moved": moved, "unlinked": unlinked, "skipped": skipped, "archive_dir": str(archive_dir)}


def cmd_quarantine(args: argparse.Namespace) -> int:
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    targets: List[pathlib.Path] = []

    if args.from_scan:
        scan = json.loads(pathlib.Path(args.from_scan).expanduser().read_text(encoding="utf-8"))
        selected = set(args.names or [])
        if args.broken:
            for b in scan.get("broken_links", []):
                targets.append(pathlib.Path(b["path"]))
        if args.stray:
            for st in scan.get("stray_entries", []):
                targets.append(pathlib.Path(st["path"]))
        if selected:
            for sk in scan.get("skills", []):
                if sk["name"] in selected:
                    for occ in sk.get("occurrences", []):
                        targets.append(pathlib.Path(occ["path"]))
    for t in args.target or []:
        targets.append(pathlib.Path(t).expanduser())

    if not targets:
        print("No matching targets to quarantine.", file=sys.stderr)
        return 1

    res = quarantine_paths(archive_dir, targets, bucket=args.bucket, reason=args.reason)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_ssot(args: argparse.Namespace) -> int:
    ssot_root = pathlib.Path(args.ssot_root).expanduser().resolve()
    ssot_root.mkdir(parents=True, exist_ok=True)
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    manifest = load_manifest(archive_dir)

    if args.root:
        roots = [pathlib.Path(r).expanduser().resolve() for r in args.root]
    else:
        roots = [p.resolve() for _, p in default_roots()]
    if ssot_root not in roots:
        roots.insert(0, ssot_root)

    names = list(args.names)
    consolidated: List[Dict[str, Any]] = []

    for name in names:
        if name == PROTECTED_SELF:
            continue
        existing = [r / name for r in roots if (r / name).exists() and not (r / name).is_symlink()]
        if not existing:
            continue

        # Pick canonical copy: prefer existing ssot_root copy, else newest mtime
        ssot_path = ssot_root / name
        if ssot_path.exists() and not ssot_path.is_symlink():
            canonical = ssot_path
        else:
            existing.sort(key=lambda d: d.stat().st_mtime, reverse=True)
            chosen = existing[0]
            if ssot_path.is_symlink():
                ssot_path.unlink()
            shutil.move(str(chosen), str(ssot_path))
            os.symlink(str(ssot_path), str(chosen))
            canonical = ssot_path

        relinked: List[str] = []
        for r in roots:
            if r == ssot_root:
                continue
            p = r / name
            if p.exists() and not p.is_symlink():
                dest = _unique_dest(archive_dir / "duplicates", f"{r.parent.name}__{name}")
                shutil.move(str(p), str(dest))
                manifest["entries"].append({
                    "name": name,
                    "bucket": "duplicates",
                    "kind": "dir",
                    "original_path": str(p),
                    "symlink_target": "",
                    "archived_path": str(dest),
                    "reason": "SSOT deduplication",
                })
                os.symlink(str(canonical), str(p))
                relinked.append(str(p))

        consolidated.append({"name": name, "ssot": str(canonical), "relinked": relinked})

    save_manifest_and_restore(archive_dir, manifest)
    print(json.dumps({"consolidated": consolidated}, ensure_ascii=False, indent=2))
    return 0


def cmd_prune_configs(args: argparse.Namespace) -> int:
    home = pathlib.Path.home()
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    backup_dir = archive_dir / "pre-upgrade-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Collect existing skill names across roots
    roots = [pathlib.Path(r).expanduser() for r in args.root] if args.root else [p for _, p in default_roots()]
    live_names = set()
    for r in roots:
        if r.exists():
            for p in r.iterdir():
                if not p.name.startswith(".") and (p.exists() or p.is_symlink()):
                    live_names.add(p.name)

    results: Dict[str, Any] = {}

    # 1. Antigravity skills.json
    skills_json = pathlib.Path(args.skills_json).expanduser() if args.skills_json else (home / ".gemini/config/skills.json")
    if skills_json.exists():
        shutil.copy2(skills_json, backup_dir / f"{skills_json.name}.bak")
        cfg = json.loads(skills_json.read_text(encoding="utf-8"))
        old_ex = cfg.get("exclude", [])
        new_ex = [x for x in old_ex if x in live_names]
        cfg["exclude"] = new_ex
        skills_json.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        results["skills_json"] = {"path": str(skills_json), "before": len(old_ex), "after": len(new_ex)}

    # 2. Codex config.toml (handles both ~/.codex/config.toml and $CODEX_HOME/config.toml)
    toml_candidates: List[pathlib.Path] = []
    if args.codex_config:
        toml_candidates = [pathlib.Path(c).expanduser() for c in args.codex_config]
    else:
        p1 = home / ".codex/config.toml"
        if p1.exists():
            toml_candidates.append(p1)
        ch = os.environ.get("CODEX_HOME")
        if ch:
            p2 = pathlib.Path(ch) / "config.toml"
            if p2.exists() and (not p1.exists() or not p2.samefile(p1)):
                toml_candidates.append(p2)

    block_re = re.compile(r'\[\[skills\.config\]\]\npath\s*=\s*"([^"]+)"\nenabled\s*=\s*(true|false)\n*', re.M)
    toml_results = []
    for idx, tp in enumerate(toml_candidates):
        if not tp.exists():
            continue
        shutil.copy2(tp, backup_dir / f"codex_config_{idx}.toml.bak")
        txt = tp.read_text(encoding="utf-8")
        counts = [0, 0]

        def _repl(m: re.Match[str]) -> str:
            if pathlib.Path(m.group(1)).exists():
                counts[1] += 1
                return m.group(0)
            counts[0] += 1
            return ""

        new_txt = re.sub(r"\n{3,}", "\n\n", block_re.sub(_repl, txt))
        tp.write_text(new_txt, encoding="utf-8")
        toml_results.append({"path": str(tp), "removed": counts[0], "kept": counts[1]})

    results["codex_configs"] = toml_results
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    manifest = load_manifest(archive_dir)
    restored = 0
    skipped = 0
    for entry in reversed(manifest.get("entries", [])):
        if not args.all and entry.get("name") != args.name and entry.get("bucket") != args.name:
            continue
        orig = pathlib.Path(entry["original_path"])
        if orig.exists() or orig.is_symlink():
            skipped += 1
            continue
        orig.parent.mkdir(parents=True, exist_ok=True)
        if entry.get("kind") == "symlink":
            os.symlink(entry["symlink_target"], str(orig))
            restored += 1
        else:
            archived = pathlib.Path(entry["archived_path"])
            if archived.exists():
                shutil.move(str(archived), str(orig))
                restored += 1
    print(json.dumps({"restored": restored, "skipped": skipped}, ensure_ascii=False))
    return 0


def cmd_purge(args: argparse.Namespace) -> int:
    if not args.yes:
        print("Refusing to purge without explicit --yes.", file=sys.stderr)
        return 2
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    if not archive_dir.exists():
        print(f"Archive dir not found: {archive_dir}", file=sys.stderr)
        return 1
    preserved = {"pre-upgrade-backups"}
    removed = []
    for p in sorted(archive_dir.iterdir()):
        if p.name in preserved or p.name.endswith(".md") or p.name.endswith(".txt"):
            continue
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink()
        removed.append(p.name)
    print(json.dumps({"purged": removed, "preserved": sorted(preserved)}, ensure_ascii=False))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Reversible Agent Skill cleaner and SSOT manager.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_q = sub.add_parser("quarantine", help="Move confirmed targets into reversible quarantine.")
    p_q.add_argument("--archive-dir", required=True)
    p_q.add_argument("--from-scan", help="Path to skill_audit.py JSON output.")
    p_q.add_argument("--names", nargs="*", help="Skill names from scan to quarantine.")
    p_q.add_argument("--broken", action="store_true", help="Include broken symlinks from scan.")
    p_q.add_argument("--stray", action="store_true", help="Include stray root entries from scan.")
    p_q.add_argument("--target", action="append", default=[], help="Explicit file/dir path to quarantine.")
    p_q.add_argument("--bucket", default="quarantined")
    p_q.add_argument("--reason", default="user confirmed")
    p_q.set_defaults(func=cmd_quarantine)

    p_s = sub.add_parser("ssot", help="Consolidate multi-root physical copies into SSOT symlinks.")
    p_s.add_argument("--ssot-root", required=True)
    p_s.add_argument("--archive-dir", required=True)
    p_s.add_argument("--root", action="append", default=[])
    p_s.add_argument("--names", nargs="+", required=True)
    p_s.set_defaults(func=cmd_ssot)

    p_c = sub.add_parser("prune-configs", help="Remove dangling entries from skills.json and config.toml.")
    p_c.add_argument("--archive-dir", required=True)
    p_c.add_argument("--root", action="append", default=[])
    p_c.add_argument("--skills-json")
    p_c.add_argument("--codex-config", action="append", default=[])
    p_c.set_defaults(func=cmd_prune_configs)

    p_r = sub.add_parser("restore", help="Restore items from quarantine MANIFEST.json.")
    p_r.add_argument("--archive-dir", required=True)
    grp = p_r.add_mutually_exclusive_group(required=True)
    grp.add_argument("--all", action="store_true")
    grp.add_argument("--name")
    p_r.set_defaults(func=cmd_restore)

    p_p = sub.add_parser("purge", help="Permanently delete quarantined junk (preserves pre-upgrade-backups).")
    p_p.add_argument("--archive-dir", required=True)
    p_p.add_argument("--yes", action="store_true")
    p_p.set_defaults(func=cmd_purge)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
