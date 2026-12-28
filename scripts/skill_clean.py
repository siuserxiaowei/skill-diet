#!/usr/bin/env python3
"""Hardened reversible cleanup, SSOT consolidation, hibernate, config pruner & rollback.

Zero third-party dependencies (Python 3.9+ stdlib).
Security invariants:
- No shell-interpolated archive paths in restore.sh (delegates to standalone restore.py)
- Strict path-component validation (--bucket, --names) & self-protection (skill-diet)
- Atomic file writes & per-operation manifest commits
- Explicit-config scoping in prune-configs (never silently edits default configs when
  an explicit config flag is provided)
- Stateful TOML block parser with tomllib validation gate (Python 3.11+)
- Sentinel-guarded purge (requires --yes AND MANIFEST.json in archive-dir)
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import secrets
import shutil
import stat
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from skill_audit import PROTECTED_SELF, SKIP_DIR_NAMES, _tree_fingerprint, default_roots, safe_resolve


def _single_component(val: str) -> bool:
    return bool(val) and val not in {".", ".."} and "\x00" not in val and "/" not in val and "\\" not in val


def _canonical_path(path: pathlib.Path, preserve_leaf_symlink: bool = False) -> pathlib.Path:
    abs_p = pathlib.Path(os.path.abspath(str(path)))
    if preserve_leaf_symlink and abs_p.is_symlink():
        return pathlib.Path(os.path.realpath(str(abs_p.parent))) / abs_p.name
    return pathlib.Path(os.path.realpath(str(abs_p)))


def _is_case_insensitive_ancestor(path: pathlib.Path) -> bool:
    if os.name == "nt":
        return True
    cur = path
    while not os.path.lexists(str(cur)) and cur.parent != cur:
        cur = cur.parent
    for cand in (cur, *cur.parents):
        name = cand.name
        if not name or not any(ch.isalpha() for ch in name):
            continue
        swapped = cand.with_name(name.swapcase())
        if swapped != cand and os.path.lexists(str(swapped)):
            try:
                if os.path.samefile(str(cand), str(swapped)):
                    return True
            except OSError:
                pass
        return False
    return sys.platform == "darwin"


def _inside(child: pathlib.Path, parent: pathlib.Path) -> bool:
    c_real = _canonical_path(child, preserve_leaf_symlink=True)
    p_real = _canonical_path(parent, preserve_leaf_symlink=True)
    if os.path.lexists(str(p_real)):
        for anc in (c_real, *c_real.parents):
            if os.path.lexists(str(anc)):
                try:
                    if os.path.samefile(str(anc), str(p_real)):
                        return True
                except OSError:
                    pass
    c_str = str(c_real)
    p_str = str(p_real)
    if _is_case_insensitive_ancestor(p_real) or _is_case_insensitive_ancestor(c_real):
        c_str = os.path.normcase(c_str).lower()
        p_str = os.path.normcase(p_str).lower()
    try:
        return os.path.commonpath((c_str, p_str)) == p_str
    except ValueError:
        return False


def _preflight_symlink_capability(probe_dir: pathlib.Path, target: pathlib.Path) -> Optional[str]:
    probe_dir.mkdir(parents=True, exist_ok=True)
    probe: Optional[pathlib.Path] = None
    for _ in range(16):
        cand = probe_dir / f".skill-diet-symlink-probe-{os.getpid()}-{secrets.token_hex(6)}"
        if not os.path.lexists(str(cand)):
            probe = cand
            break
    if probe is None:
        return "could not allocate unique symlink probe path"
    created = False
    try:
        os.symlink(str(target), str(probe), target_is_directory=target.is_dir())
        created = True
        return None
    except OSError as exc:
        return str(exc)
    finally:
        if created:
            try:
                probe.unlink()
            except OSError:
                pass


def _ensure_private_dir(path: pathlib.Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _atomic_write_text(path: pathlib.Path, content: str, mode: Optional[int] = None, preserve_newline: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8", newline="" if preserve_newline else None) as f:
        f.write(content)
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    elif path.exists():
        try:
            os.chmod(tmp, stat.S_IMODE(path.stat().st_mode))
        except OSError:
            pass
    os.replace(str(tmp), str(path))


def load_manifest(archive_dir: pathlib.Path) -> Dict[str, Any]:
    mf = archive_dir / "MANIFEST.json"
    if mf.exists():
        return json.loads(mf.read_text(encoding="utf-8"))
    return {
        "schema_version": "0.2.0",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "archive_dir": str(archive_dir),
        "entries": [],
    }


def _restore_py_source() -> str:
    return '''#!/usr/bin/env python3
"""Standalone zero-dependency rollback helper generated by skill-diet."""
import argparse, json, os, pathlib, shutil, sys

def restore_manifest(archive_dir, selector=None, bucket=None, all_items=False, dry_run=False, list_only=False):
    mf = archive_dir / "MANIFEST.json"
    if not mf.exists():
        raise FileNotFoundError(f"MANIFEST.json not found in {archive_dir}")
    manifest = json.loads(mf.read_text(encoding="utf-8"))
    entries = manifest.get("entries", [])
    if list_only:
        return {"entries": [{"name": e.get("name"), "bucket": e.get("bucket"), "kind": e.get("kind"), "original_path": e.get("original_path")} for e in entries]}

    restored, skipped, errors, actions = 0, 0, 0, []
    for entry in reversed(entries):
        if not all_items:
            if selector and entry.get("name") != selector:
                continue
            if bucket and entry.get("bucket") != bucket:
                continue
        orig = pathlib.Path(entry["original_path"])
        kind = entry.get("kind")

        if kind == "ssot_duplicate":
            # Expect a symlink at orig created during SSOT dedupe
            archived = pathlib.Path(entry["archived_path"])
            if not archived.exists():
                skipped += 1
                actions.append({"action": "skip-missing-archive", "path": str(orig)})
                continue
            if orig.exists() and not orig.is_symlink():
                skipped += 1
                actions.append({"action": "skip-live-dir", "path": str(orig)})
                continue
            actions.append({"action": "restore-ssot-duplicate", "path": str(orig)})
            if not dry_run:
                if orig.is_symlink():
                    orig.unlink()
                orig.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(archived), str(orig))
            restored += 1
            continue

        if kind == "ssot_move":
            ssot_dest = pathlib.Path(entry["ssot_path"])
            if not ssot_dest.exists() or ssot_dest.is_symlink():
                skipped += 1
                actions.append({"action": "skip-missing-ssot", "path": str(orig)})
                continue
            if orig.exists() and not orig.is_symlink():
                skipped += 1
                actions.append({"action": "skip-live-dir", "path": str(orig)})
                continue
            actions.append({"action": "restore-ssot-move", "path": str(orig)})
            if not dry_run:
                if orig.is_symlink():
                    orig.unlink()
                orig.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(ssot_dest), str(orig))
            restored += 1
            continue

        if orig.exists() or orig.is_symlink():
            skipped += 1
            actions.append({"action": "skip-exists", "path": str(orig)})
            continue

        if kind == "symlink":
            actions.append({"action": "restore-symlink", "path": str(orig), "target": entry["symlink_target"]})
            if not dry_run:
                orig.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.symlink(entry["symlink_target"], str(orig), target_is_directory=bool(entry.get("symlink_is_dir", False)))
                except OSError as exc:
                    skipped += 1
                    errors += 1
                    actions[-1]["action"] = "error-symlink"
                    actions[-1]["error"] = str(exc)
                    continue
            restored += 1
        else:
            archived = pathlib.Path(entry["archived_path"])
            if not archived.exists():
                skipped += 1
                actions.append({"action": "skip-missing-archive", "path": str(orig)})
                continue
            actions.append({"action": "restore-payload", "path": str(orig)})
            if not dry_run:
                orig.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(archived), str(orig))
            restored += 1

    return {"dry_run": dry_run, "restored": restored, "skipped": skipped, "errors": errors, "actions": actions}

def main():
    p = argparse.ArgumentParser(description="Restore items from skill-diet archive.")
    p.add_argument("target", nargs="?", help="all | <skill-name>")
    p.add_argument("--name", help="Restore a specific skill name")
    p.add_argument("--bucket", help="Restore a specific archive bucket")
    p.add_argument("--all", action="store_true", help="Restore all entries")
    p.add_argument("--list", action="store_true", help="List manifest entries")
    p.add_argument("--dry-run", action="store_true", help="Preview restore actions")
    p.add_argument("--json", action="store_true", help="Output JSON")
    args = p.parse_args()

    archive_dir = pathlib.Path(__file__).resolve().parent
    all_items = args.all or (args.target == "all")
    name = args.name or (args.target if args.target and args.target != "all" else None)
    if not (args.list or all_items or name or args.bucket):
        p.print_help()
        return 1
    res = restore_manifest(archive_dir, selector=name, bucket=args.bucket, all_items=all_items, dry_run=args.dry_run, list_only=args.list)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 1 if res.get("errors", 0) > 0 else 0

if __name__ == "__main__":
    raise SystemExit(main())
'''


def save_manifest_and_restore(archive_dir: pathlib.Path, manifest: Dict[str, Any]) -> None:
    _ensure_private_dir(archive_dir)
    _atomic_write_text(archive_dir / "MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", mode=0o600)

    restore_py = archive_dir / "restore.py"
    _atomic_write_text(restore_py, _restore_py_source(), mode=0o700, preserve_newline=True)

    # Injection-free POSIX wrapper: dynamically resolves own directory, zero path interpolation
    restore_sh = archive_dir / "restore.sh"
    sh_body = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"\n'
        'exec python3 "$SCRIPT_DIR/restore.py" "$@"\n'
    )
    _atomic_write_text(restore_sh, sh_body, mode=0o700, preserve_newline=True)


def _unique_dest(base_dir: pathlib.Path, name: str) -> pathlib.Path:
    base_dir.mkdir(parents=True, exist_ok=True)
    cand = base_dir / name
    idx = 1
    while cand.exists() or cand.is_symlink():
        cand = base_dir / f"{name}__{idx}"
        idx += 1
    return cand


def _is_protected_self(path: pathlib.Path) -> bool:
    if path.name == PROTECTED_SELF:
        return True
    res = safe_resolve(path)
    if res and res.name == PROTECTED_SELF:
        return True
    return False


def _max_authored_mtime(skill_dir: pathlib.Path) -> float:
    best = 0.0
    for root, dirs, files in os.walk(skill_dir, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP_DIR_NAMES and not d.startswith("temp_")]
        rp = pathlib.Path(root)
        for fn in files:
            fp = rp / fn
            if fp.is_symlink():
                continue
            try:
                mt = fp.stat().st_mtime
                if mt > best:
                    best = mt
            except OSError:
                pass
    return best


def quarantine_paths(
    archive_dir: pathlib.Path,
    paths: Sequence[pathlib.Path],
    bucket: str = "quarantined",
    reason: str = "user confirmed",
    dry_run: bool = False,
) -> Dict[str, Any]:
    if not _single_component(bucket):
        raise ValueError(f"Invalid bucket name (must be single path component): {bucket!r}")

    archive_abs = _canonical_path(archive_dir)
    manifest = load_manifest(archive_abs) if not dry_run else {"entries": []}
    moved = 0
    unlinked = 0
    skipped: List[str] = []
    planned: List[Dict[str, str]] = []

    for raw_p in paths:
        p = _canonical_path(raw_p, preserve_leaf_symlink=True)
        if _is_protected_self(p):
            skipped.append(f"{p} (refused: protected self)")
            continue
        if _inside(p, archive_abs) or _inside(archive_abs, p):
            skipped.append(f"{p} (refused: overlaps archive-dir)")
            continue
        if not os.path.lexists(str(p)):
            skipped.append(f"{p} (not found)")
            continue

        if p.is_symlink():
            target = os.readlink(p)
            is_dir_link = p.exists() and p.is_dir()
            planned.append({"action": "unlink-symlink", "path": str(p), "target": target})
            if not dry_run:
                p.unlink()
                manifest["entries"].append({
                    "name": p.name,
                    "bucket": bucket,
                    "kind": "symlink",
                    "original_path": str(p),
                    "symlink_target": target,
                    "symlink_is_dir": is_dir_link,
                    "archived_path": "",
                    "reason": reason,
                })
                save_manifest_and_restore(archive_abs, manifest)
            unlinked += 1
        else:
            dest_preview = archive_abs / bucket / p.name
            planned.append({"action": "move-to-archive", "path": str(p), "dest": str(dest_preview)})
            if not dry_run:
                _ensure_private_dir(archive_abs)
                dest = _unique_dest(archive_abs / bucket, p.name)
                kind = "dir" if p.is_dir() else "file"
                shutil.move(str(p), str(dest))
                manifest["entries"].append({
                    "name": p.name,
                    "bucket": bucket,
                    "kind": kind,
                    "original_path": str(p),
                    "symlink_target": "",
                    "archived_path": str(dest),
                    "reason": reason,
                })
                save_manifest_and_restore(archive_abs, manifest)
            moved += 1

    return {
        "dry_run": dry_run,
        "moved": moved,
        "unlinked": unlinked,
        "skipped": skipped,
        "planned": planned,
        "archive_dir": str(archive_abs),
    }


def cmd_quarantine(args: argparse.Namespace) -> int:
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    targets: List[pathlib.Path] = []

    if args.from_scan:
        scan = json.loads(pathlib.Path(args.from_scan).expanduser().read_text(encoding="utf-8"))
        selected = set(args.names or [])
        for nm in selected:
            if not _single_component(nm):
                print(f"Invalid skill name: {nm!r}", file=sys.stderr)
                return 2
        if args.broken:
            for b in scan.get("broken_links", []):
                targets.append(pathlib.Path(b["path"]))
        if args.stray:
            for st in scan.get("stray_entries", []):
                targets.append(pathlib.Path(st["path"]))
        if args.quadrant:
            for sk in scan.get("skills", []):
                if sk.get("quadrant") == args.quadrant:
                    selected.add(sk["name"])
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

    res = quarantine_paths(archive_dir, targets, bucket=args.bucket, reason=args.reason, dry_run=args.dry_run)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if not args.dry_run and res["moved"] == 0 and res["unlinked"] == 0:
        return 1
    return 0


def cmd_ssot(args: argparse.Namespace) -> int:
    ssot_root = pathlib.Path(args.ssot_root).expanduser().resolve()
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    manifest = load_manifest(archive_dir) if not args.dry_run else {"entries": []}

    roots = [pathlib.Path(r).expanduser().resolve() for r in args.root] if args.root else [p.resolve() for _, p in default_roots()]
    if ssot_root not in roots:
        roots.insert(0, ssot_root)

    for nm in args.names:
        if not _single_component(nm):
            print(f"Invalid skill name (must be bare directory name): {nm!r}", file=sys.stderr)
            return 2

    consolidated: List[Dict[str, Any]] = []
    skipped_diverged: List[Dict[str, Any]] = []
    preflighted_dirs: set[str] = set()

    for name in args.names:
        if name == PROTECTED_SELF:
            continue
        existing = [r / name for r in roots if (r / name).exists() and not (r / name).is_symlink() and ((r / name) / "SKILL.md").exists()]
        if not existing:
            continue

        hashes = {str(p): _tree_fingerprint(p) for p in existing}
        is_diverged = len(set(hashes.values())) > 1
        if is_diverged and not args.force_diverged:
            skipped_diverged.append({
                "name": name,
                "reason": "copies differ in content; inspect diff first or pass --force-diverged",
                "copies": [{"path": str(p), "hash": hashes[str(p)], "mtime": _max_authored_mtime(p)} for p in existing],
            })
            continue

        ssot_path = ssot_root / name
        if args.strategy == "ssot" and ssot_path in existing:
            chosen = ssot_path
        else:
            # Default strategy: newest authored file mtime (prevents silently reverting newer edits)
            existing.sort(key=_max_authored_mtime, reverse=True)
            chosen = existing[0]

        link_parents: List[pathlib.Path] = []
        if chosen != ssot_path:
            link_parents.append(chosen.parent)
        for p in existing:
            if p != chosen and p != ssot_path:
                link_parents.append(p.parent)

        if not args.dry_run and link_parents:
            ssot_root.mkdir(parents=True, exist_ok=True)
            for ldir in link_parents:
                key = str(_canonical_path(ldir))
                if key in preflighted_dirs:
                    continue
                sym_err = _preflight_symlink_capability(ldir, ssot_root)
                if sym_err:
                    print(
                        f"Refusing SSOT consolidation before moving files: symlink creation unavailable in {ldir} ({sym_err}). "
                        "Enable Developer Mode or Administrator privileges on Windows.",
                        file=sys.stderr,
                    )
                    return 2
                preflighted_dirs.add(key)

        relinked: List[str] = []
        if not args.dry_run:
            ssot_root.mkdir(parents=True, exist_ok=True)
            _ensure_private_dir(archive_dir)

        if chosen != ssot_path:
            if not args.dry_run:
                superseded_dest: Optional[pathlib.Path] = None
                old_ssot_link_target: Optional[Tuple[str, bool]] = None
                if ssot_path.exists() and not ssot_path.is_symlink():
                    superseded_dest = _unique_dest(archive_dir / "duplicates", f"ssot_old__{name}")
                    shutil.move(str(ssot_path), str(superseded_dest))
                elif ssot_path.is_symlink():
                    old_ssot_link_target = (os.readlink(ssot_path), ssot_path.exists() and ssot_path.is_dir())
                    ssot_path.unlink()

                try:
                    shutil.move(str(chosen), str(ssot_path))
                except OSError as exc:
                    if superseded_dest is not None and superseded_dest.exists() and not os.path.lexists(str(ssot_path)):
                        shutil.move(str(superseded_dest), str(ssot_path))
                    elif old_ssot_link_target is not None and not os.path.lexists(str(ssot_path)):
                        os.symlink(old_ssot_link_target[0], str(ssot_path), target_is_directory=old_ssot_link_target[1])
                    print(f"SSOT move failed for {chosen}: {exc}", file=sys.stderr)
                    return 2

                try:
                    os.symlink(str(ssot_path), str(chosen), target_is_directory=True)
                except OSError as exc:
                    # Transactional rollback: restore moved directories so no copy is orphaned
                    if ssot_path.exists() and not os.path.lexists(str(chosen)):
                        shutil.move(str(ssot_path), str(chosen))
                    if superseded_dest is not None and superseded_dest.exists() and not os.path.lexists(str(ssot_path)):
                        shutil.move(str(superseded_dest), str(ssot_path))
                    elif old_ssot_link_target is not None and not os.path.lexists(str(ssot_path)):
                        try:
                            os.symlink(old_ssot_link_target[0], str(ssot_path), target_is_directory=old_ssot_link_target[1])
                        except OSError:
                            pass
                    print(f"SSOT symlink failed at {chosen} (rolled back cleanly): {exc}", file=sys.stderr)
                    return 2

                if superseded_dest is not None:
                    manifest["entries"].append({
                        "name": name,
                        "bucket": "duplicates",
                        "kind": "ssot_duplicate",
                        "original_path": str(ssot_path),
                        "archived_path": str(superseded_dest),
                        "reason": "SSOT superseded older copy",
                    })
                manifest["entries"].append({
                    "name": name,
                    "bucket": "duplicates",
                    "kind": "ssot_move",
                    "original_path": str(chosen),
                    "ssot_path": str(ssot_path),
                    "archived_path": "",
                    "reason": "SSOT canonical promotion",
                })
                save_manifest_and_restore(archive_dir, manifest)
            relinked.append(str(chosen))

        for p in existing:
            if p == chosen or p == ssot_path:
                continue
            if not args.dry_run:
                dest = _unique_dest(archive_dir / "duplicates", f"{p.parent.parent.name}__{name}")
                shutil.move(str(p), str(dest))
                try:
                    os.symlink(str(ssot_path), str(p), target_is_directory=True)
                except OSError as exc:
                    if dest.exists() and not os.path.lexists(str(p)):
                        shutil.move(str(dest), str(p))
                    print(f"SSOT symlink failed at {p} (rolled back cleanly): {exc}", file=sys.stderr)
                    return 2
                manifest["entries"].append({
                    "name": name,
                    "bucket": "duplicates",
                    "kind": "ssot_duplicate",
                    "original_path": str(p),
                    "archived_path": str(dest),
                    "reason": "SSOT deduplication",
                })
                save_manifest_and_restore(archive_dir, manifest)
            relinked.append(str(p))

        consolidated.append({
            "name": name,
            "chosen_source": str(chosen),
            "ssot": str(ssot_path),
            "diverged": is_diverged,
            "relinked": relinked,
        })

    print(json.dumps({"dry_run": args.dry_run, "consolidated": consolidated, "skipped_diverged": skipped_diverged}, ensure_ascii=False, indent=2))
    if skipped_diverged and not consolidated:
        return 2
    return 0


def cmd_hibernate(args: argparse.Namespace) -> int:
    """Set disable-model-invocation: true + agents/openai.yaml allow_implicit_invocation: false."""
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    backup_dir = archive_dir / "pre-upgrade-backups"
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    updated: List[Dict[str, Any]] = []

    for sd_raw in args.skill_dir:
        sd = pathlib.Path(sd_raw).expanduser()
        if sd.is_symlink():
            sd = safe_resolve(sd) or sd
        sm = sd / "SKILL.md"
        if not sm.exists():
            print(f"Missing SKILL.md in {sd}", file=sys.stderr)
            return 1
        raw = sm.read_text(encoding="utf-8", errors="ignore")
        if not raw.lstrip("\ufeff").startswith("---"):
            print(f"No YAML frontmatter in {sm}", file=sys.stderr)
            return 1

        # Inject disable-model-invocation: true idempotently
        if re.search(r"^disable-model-invocation\s*:", raw, re.M):
            new_raw = re.sub(r"^disable-model-invocation\s*:.*$", "disable-model-invocation: true", raw, count=1, flags=re.M)
        else:
            new_raw = re.sub(r"(^---\s*\n.*?)(\n---(?:\s*\n|$))", r"\1\ndisable-model-invocation: true\2", raw, count=1, flags=re.S)

        oy = sd / "agents" / "openai.yaml"
        if oy.exists():
            oy_raw = oy.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"allow_implicit_invocation\s*:", oy_raw):
                new_oy = re.sub(r"allow_implicit_invocation\s*:.*$", "allow_implicit_invocation: false", oy_raw, count=1, flags=re.M)
            else:
                new_oy = oy_raw.rstrip() + "\n\npolicy:\n  allow_implicit_invocation: false\n"
        else:
            new_oy = f'interface:\n  display_name: "{sd.name}"\n\npolicy:\n  allow_implicit_invocation: false\n'

        if not args.dry_run:
            _ensure_private_dir(backup_dir)
            shutil.copy2(sm, backup_dir / f"{sd.name}.SKILL.md.{ts}.bak")
            _atomic_write_text(sm, new_raw)
            oy.parent.mkdir(parents=True, exist_ok=True)
            if oy.exists():
                shutil.copy2(oy, backup_dir / f"{sd.name}.openai.yaml.{ts}.bak")
            _atomic_write_text(oy, new_oy)

        updated.append({"skill": sd.name, "skill_md": str(sm), "openai_yaml": str(oy)})

    print(json.dumps({"dry_run": args.dry_run, "hibernated": updated}, ensure_ascii=False, indent=2))
    return 0


def prune_codex_toml_text(text: str) -> Tuple[str, int, int]:
    """Stateful zero-dependency TOML [[skills.config]] block pruner preserving comments & EOL."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)

    # Split into sections starting at any `[` table header line
    blocks: List[List[str]] = []
    current: List[str] = []
    for ln in lines:
        stripped = ln.lstrip()
        if stripped.startswith("[") and not stripped.startswith("#"):
            if current:
                blocks.append(current)
            current = [ln]
        else:
            current.append(ln)
    if current:
        blocks.append(current)

    header_re = re.compile(r"^\s*\[\[\s*skills\.config\s*\]\]\s*(?:#.*)?$")
    path_re = re.compile(r'^\s*path\s*=\s*(?:"((?:[^"\\]|\\.)*)"|\'([^\']*)\')\s*(?:#.*)?$')

    kept_blocks: List[List[str]] = []
    removed = 0
    kept = 0

    for blk in blocks:
        if blk and header_re.match(blk[0]):
            found_path: Optional[str] = None
            for ln in blk[1:]:
                pm = path_re.match(ln)
                if pm:
                    raw_p = pm.group(1) if pm.group(1) is not None else pm.group(2)
                    if pm.group(1) is not None:
                        raw_p = raw_p.replace("\\\\", "\\").replace('\\"', '"')
                    found_path = raw_p
                    break
            if found_path is not None:
                expanded = pathlib.Path(os.path.expanduser(found_path))
                if not expanded.exists():
                    removed += 1
                    continue
                kept += 1
        kept_blocks.append(blk)

    new_text = "".join("".join(b) for b in kept_blocks)
    new_text = re.sub(r"(\r?\n){3,}", newline + newline, new_text)
    return new_text, removed, kept


def _validate_toml_if_supported(text: str) -> Optional[str]:
    try:
        import tomllib  # Python 3.11+
        tomllib.loads(text)
    except ImportError:
        return None
    except Exception as exc:
        return str(exc)
    return None


def cmd_prune_configs(args: argparse.Namespace) -> int:
    home = pathlib.Path.home()
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    backup_dir = archive_dir / "pre-upgrade-backups"
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")

    roots = [pathlib.Path(r).expanduser() for r in args.root] if args.root else [p for _, p in default_roots()]
    live_names: set[str] = set()
    for r in roots:
        if r.exists():
            for p in r.iterdir():
                if not p.name.startswith("."):
                    res = safe_resolve(p)
                    if res and res.is_dir() and (res / "SKILL.md").exists():
                        live_names.add(p.name)

    # CRITICAL FIX: Only auto-discover default host configs when NO explicit config path was given
    explicit_mode = bool(args.skills_json or args.codex_config or args.claude_settings)
    results: Dict[str, Any] = {"dry_run": args.dry_run, "explicit_mode": explicit_mode}

    # 1. Antigravity skills.json
    skills_json: Optional[pathlib.Path] = None
    if args.skills_json:
        skills_json = pathlib.Path(args.skills_json).expanduser()
    elif not explicit_mode:
        cand = home / ".gemini" / "config" / "skills.json"
        if cand.exists():
            skills_json = cand

    if skills_json and skills_json.exists():
        cfg = json.loads(skills_json.read_text(encoding="utf-8"))
        old_ex = cfg.get("exclude", [])
        new_ex = [x for x in old_ex if x in live_names]
        if not args.dry_run and new_ex != old_ex:
            _ensure_private_dir(backup_dir)
            shutil.copy2(skills_json, backup_dir / f"skills.json.{ts}.bak")
            cfg["exclude"] = new_ex
            _atomic_write_text(skills_json, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", mode=0o600)
        results["skills_json"] = {"path": str(skills_json), "before": len(old_ex), "after": len(new_ex), "removed": len(old_ex) - len(new_ex)}

    # 2. Codex config.toml
    toml_candidates: List[pathlib.Path] = []
    if args.codex_config:
        toml_candidates = [pathlib.Path(c).expanduser() for c in args.codex_config]
    elif not explicit_mode:
        p1 = home / ".codex" / "config.toml"
        if p1.exists():
            toml_candidates.append(p1)
        ch = os.environ.get("CODEX_HOME")
        if ch:
            p2 = pathlib.Path(ch) / "config.toml"
            if p2.exists() and (not p1.exists() or not p2.samefile(p1)):
                toml_candidates.append(p2)

    toml_results = []
    for idx, tp in enumerate(toml_candidates):
        if not tp.exists():
            continue
        with tp.open("r", encoding="utf-8", newline="") as f:
            orig_txt = f.read()
        pre_err = _validate_toml_if_supported(orig_txt)
        if pre_err:
            toml_results.append({"path": str(tp), "skipped": f"invalid source TOML: {pre_err}"})
            continue
        new_txt, removed, kept = prune_codex_toml_text(orig_txt)
        post_err = _validate_toml_if_supported(new_txt)
        if post_err:
            toml_results.append({"path": str(tp), "skipped": f"post-edit TOML validation failed: {post_err}"})
            continue
        if not args.dry_run and removed > 0:
            _ensure_private_dir(backup_dir)
            shutil.copy2(tp, backup_dir / f"codex_config_{idx}.{ts}.toml.bak")
            _atomic_write_text(tp, new_txt, preserve_newline=True)
        toml_results.append({"path": str(tp), "removed": removed, "kept": kept})
    results["codex_configs"] = toml_results

    # 3. Opt-in Claude Code settings.json skillOverrides pruning
    if args.claude_settings:
        cs = pathlib.Path(args.claude_settings).expanduser()
        if cs.exists():
            cfg = json.loads(cs.read_text(encoding="utf-8"))
            overrides = cfg.get("skillOverrides")
            if isinstance(overrides, dict):
                old_cnt = len(overrides)
                new_ov = {k: v for k, v in overrides.items() if k in live_names}
                if not args.dry_run and len(new_ov) != old_cnt:
                    _ensure_private_dir(backup_dir)
                    shutil.copy2(cs, backup_dir / f"claude_settings.{ts}.json.bak")
                    cfg["skillOverrides"] = new_ov
                    _atomic_write_text(cs, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", mode=0o600)
                results["claude_settings"] = {"path": str(cs), "before": old_cnt, "after": len(new_ov), "removed": old_cnt - len(new_ov)}

    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    restore_py = archive_dir / "restore.py"
    if not restore_py.exists():
        manifest = load_manifest(archive_dir)
        save_manifest_and_restore(archive_dir, manifest)

    # Execute generated restore.py module directly via import-free namespace
    ns: Dict[str, Any] = {}
    exec(compile(_restore_py_source(), str(restore_py), "exec"), ns)
    res = ns["restore_manifest"](
        archive_dir,
        selector=args.name,
        bucket=args.bucket,
        all_items=args.all,
        dry_run=args.dry_run,
        list_only=args.list,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 1 if res.get("errors", 0) > 0 else 0


def cmd_purge(args: argparse.Namespace) -> int:
    if not args.yes and not args.dry_run:
        print("Refusing to purge without explicit --yes (or use --dry-run to preview).", file=sys.stderr)
        return 2
    archive_dir = pathlib.Path(args.archive_dir).expanduser().resolve()
    if not archive_dir.exists() or not archive_dir.is_dir():
        print(f"Archive dir not found: {archive_dir}", file=sys.stderr)
        return 1
    # Sentinel check prevents wiping arbitrary user directories
    if not (archive_dir / "MANIFEST.json").exists():
        print(f"Refusing to purge {archive_dir}: missing MANIFEST.json sentinel.", file=sys.stderr)
        return 2

    preserved = {"pre-upgrade-backups"}
    removed: List[str] = []
    for p in sorted(archive_dir.iterdir()):
        if p.name in preserved or p.name.endswith((".md", ".txt")):
            continue
        if not args.dry_run:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            else:
                p.unlink()
        removed.append(p.name)
    print(json.dumps({"dry_run": args.dry_run, "purged": removed, "preserved": sorted(preserved)}, ensure_ascii=False, indent=2))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Hardened reversible Agent Skill cleaner, SSOT & hibernate tool.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_q = sub.add_parser("quarantine", help="Move confirmed targets into reversible quarantine.")
    p_q.add_argument("--archive-dir", required=True)
    p_q.add_argument("--from-scan", help="Path to skill_audit.py JSON output.")
    p_q.add_argument("--names", nargs="*", help="Skill names from scan to quarantine.")
    p_q.add_argument("--quadrant", choices=["clean", "dedupe", "upgrade"], help="Quarantine all skills in quadrant.")
    p_q.add_argument("--broken", action="store_true", help="Include broken symlinks from scan.")
    p_q.add_argument("--stray", action="store_true", help="Include stray root entries from scan.")
    p_q.add_argument("--target", action="append", default=[], help="Explicit file/dir path to quarantine.")
    p_q.add_argument("--bucket", default="quarantined")
    p_q.add_argument("--reason", default="user confirmed")
    p_q.add_argument("--dry-run", action="store_true")
    p_q.set_defaults(func=cmd_quarantine)

    p_s = sub.add_parser("ssot", help="Consolidate multi-root physical copies into SSOT symlinks.")
    p_s.add_argument("--ssot-root", required=True)
    p_s.add_argument("--archive-dir", required=True)
    p_s.add_argument("--root", action="append", default=[])
    p_s.add_argument("--names", nargs="+", required=True)
    p_s.add_argument("--strategy", choices=["newest", "ssot"], default="newest")
    p_s.add_argument("--force-diverged", action="store_true", help="Allow SSOT merge even if copies differ in content.")
    p_s.add_argument("--dry-run", action="store_true")
    p_s.set_defaults(func=cmd_ssot)

    p_h = sub.add_parser("hibernate", help="Disable auto-invocation for manual-only low-frequency skills (0 startup tokens).")
    p_h.add_argument("--archive-dir", required=True)
    p_h.add_argument("--skill-dir", action="append", required=True)
    p_h.add_argument("--dry-run", action="store_true")
    p_h.set_defaults(func=cmd_hibernate)

    p_c = sub.add_parser("prune-configs", help="Remove dangling entries from skills.json, config.toml, and optional settings.json.")
    p_c.add_argument("--archive-dir", required=True)
    p_c.add_argument("--root", action="append", default=[])
    p_c.add_argument("--skills-json")
    p_c.add_argument("--codex-config", action="append", default=[])
    p_c.add_argument("--claude-settings", help="Opt-in path to Claude settings.json to prune dangling skillOverrides.")
    p_c.add_argument("--dry-run", action="store_true")
    p_c.set_defaults(func=cmd_prune_configs)

    p_r = sub.add_parser("restore", help="Restore items from quarantine MANIFEST.json.")
    p_r.add_argument("--archive-dir", required=True)
    grp = p_r.add_mutually_exclusive_group(required=True)
    grp.add_argument("--all", action="store_true")
    grp.add_argument("--name")
    grp.add_argument("--bucket")
    grp.add_argument("--list", action="store_true")
    p_r.add_argument("--dry-run", action="store_true")
    p_r.set_defaults(func=cmd_restore)

    p_p = sub.add_parser("purge", help="Permanently delete quarantined junk (requires --yes and MANIFEST.json).")
    p_p.add_argument("--archive-dir", required=True)
    p_p.add_argument("--yes", action="store_true")
    p_p.add_argument("--dry-run", action="store_true")
    p_p.set_defaults(func=cmd_purge)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
