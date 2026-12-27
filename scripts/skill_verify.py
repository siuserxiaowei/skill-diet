#!/usr/bin/env python3
"""Lightweight pre-upgrade backup, post-upgrade verification, and Before/After scorecard.

Zero third-party dependencies (Python 3.9+ stdlib).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence

from skill_audit import default_roots, find_stale_references, parse_frontmatter

BACKUP_IGNORE_DIRS = {".venv", "venv", "node_modules", ".git", "__pycache__", ".pytest_cache"}


def _ignore_heavy(directory: str, names: List[str]) -> List[str]:
    ignored: List[str] = []
    for n in names:
        if n in BACKUP_IGNORE_DIRS or n.startswith("temp_") or n == ".DS_Store":
            ignored.append(n)
    return ignored


def cmd_backup(args: argparse.Namespace) -> int:
    backup_root = pathlib.Path(args.backup_root).expanduser().resolve()
    backup_root.mkdir(parents=True, exist_ok=True)
    saved: List[Dict[str, str]] = []
    for sd in args.skill_dir:
        src = pathlib.Path(sd).expanduser().resolve()
        if not src.exists():
            print(f"Skill dir not found: {src}", file=sys.stderr)
            return 1
        dst = backup_root / src.name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, symlinks=True, ignore=_ignore_heavy)
        saved.append({"source": str(src), "backup": str(dst)})
    print(json.dumps({"backed_up": saved}, ensure_ascii=False, indent=2))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    roots = [pathlib.Path(r).expanduser() for r in args.root] if args.root else [p for _, p in default_roots()]
    broken: List[str] = []
    bad_frontmatter: List[str] = []

    for r in roots:
        if not r.exists():
            continue
        for p in sorted(r.iterdir()):
            if p.name.startswith("."):
                continue
            if p.is_symlink() and not p.exists():
                broken.append(str(p))
                continue
            res = p.resolve()
            sm = res / "SKILL.md"
            if sm.exists():
                fm = parse_frontmatter(sm.read_text(encoding="utf-8", errors="ignore"))
                if not fm["valid"]:
                    bad_frontmatter.append(str(sm))

    upgraded_checks: List[Dict[str, Any]] = []
    all_tests_ok = True

    for u in args.upgraded or []:
        up = pathlib.Path(u).expanduser().resolve()
        sm = up / "SKILL.md"
        item: Dict[str, Any] = {"skill": up.name, "path": str(up), "ok": True, "errors": [], "tests": []}
        if not sm.exists():
            item["ok"] = False
            item["errors"].append("missing SKILL.md")
        else:
            txt = sm.read_text(encoding="utf-8", errors="ignore")
            fm = parse_frontmatter(txt)
            if not fm["valid"]:
                item["ok"] = False
                item["errors"].append("invalid frontmatter (requires name + description)")
            stale = find_stale_references(up, txt)
            if stale:
                item["ok"] = False
                item["errors"].append(f"stale references: {stale}")
            item["lines"] = txt.count("\n") + 1
            item["desc_chars"] = len(fm["description"])

        if args.run_tests and up.is_dir():
            tests_dir = up / "tests"
            if tests_dir.is_dir() and any(tests_dir.glob("test_*.py")):
                res = subprocess.run(
                    [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
                    cwd=str(up),
                    capture_output=True,
                    text=True,
                )
                ok = res.returncode == 0
                item["tests"].append({"runner": "python-unittest", "ok": ok, "returncode": res.returncode})
                if not ok:
                    item["ok"] = False
                    item["errors"].append("python unittest failed")
                    all_tests_ok = False
            pkg = up / "package.json"
            if pkg.exists():
                try:
                    pkg_data = json.loads(pkg.read_text(encoding="utf-8"))
                    if "test" in (pkg_data.get("scripts") or {}):
                        res = subprocess.run(["npm", "test"], cwd=str(up), capture_output=True, text=True)
                        ok = res.returncode == 0
                        item["tests"].append({"runner": "npm-test", "ok": ok, "returncode": res.returncode})
                        if not ok:
                            item["ok"] = False
                            item["errors"].append("npm test failed")
                            all_tests_ok = False
                except Exception:
                    pass

        upgraded_checks.append(item)

    ok_overall = (len(broken) == 0) and (len(bad_frontmatter) == 0) and all_tests_ok and all(x["ok"] for x in upgraded_checks)
    out = {
        "ok": ok_overall,
        "broken_symlinks": broken,
        "bad_frontmatter": bad_frontmatter,
        "upgraded_checks": upgraded_checks,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok_overall else 1


def _pct(before: int, after: int) -> str:
    if before <= 0:
        return "—"
    delta = ((after - before) / before) * 100.0
    return f"{delta:+.1f}%"


def cmd_compare(args: argparse.Namespace) -> int:
    before = json.loads(pathlib.Path(args.before).expanduser().read_text(encoding="utf-8"))
    after = json.loads(pathlib.Path(args.after).expanduser().read_text(encoding="utf-8"))

    bs = before["summary"]
    as_ = after["summary"]

    rows = [
        ("Unique Skills", bs["unique_skills"], as_["unique_skills"]),
        ("Physical Skill Copies", bs["total_physical_copies"], as_["total_physical_copies"]),
        ("Duplicate Skill Names", bs["duplicate_skill_names"], as_["duplicate_skill_names"]),
        ("Broken Symlinks", bs["broken_links"], as_["broken_links"]),
        ("Stray Root Entries", bs["stray_entries"], as_["stray_entries"]),
        ("Visible Description Chars", bs["total_visible_desc_chars"], as_["total_visible_desc_chars"]),
        ("Total SKILL.md Lines", bs["total_skill_md_lines"], as_["total_skill_md_lines"]),
    ]

    md: List[str] = [
        "# skill-diet Before / After Scorecard",
        "",
        "| Metric | Before | After | Change |",
        "|---|---:|---:|---:|",
    ]
    for label, bval, aval in rows:
        md.append(f"| {label} | {bval:,} | {aval:,} | {_pct(bval, aval)} |")

    # Show per-skill slimming for skills present in both snapshots that changed lines/desc
    b_map = {s["name"]: s for s in before.get("skills", [])}
    a_map = {s["name"]: s for s in after.get("skills", [])}
    changed: List[str] = []
    for name in sorted(set(b_map) & set(a_map)):
        sb, sa = b_map[name], a_map[name]
        if sb["lines"] != sa["lines"] or sb["desc_chars"] != sa["desc_chars"]:
            changed.append(
                f"| `{name}` | {sb['lines']} → **{sa['lines']}** ({_pct(sb['lines'], sa['lines'])}) | "
                f"{sb['desc_chars']} → **{sa['desc_chars']}** ({_pct(sb['desc_chars'], sa['desc_chars'])}) |"
            )
    if changed:
        md += [
            "",
            "## Upgraded Skills",
            "| Skill | SKILL.md Lines | Description Chars |",
            "|---|---|---|",
            *changed,
        ]

    text = "\n".join(md) + "\n"
    if args.out:
        out_p = pathlib.Path(args.out).expanduser()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Pre-upgrade backup, verification, and scorecard generator.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("backup", help="Create lightweight pre-upgrade backups (excludes .venv/node_modules/.git).")
    p_b.add_argument("--backup-root", required=True)
    p_b.add_argument("--skill-dir", action="append", required=True)
    p_b.set_defaults(func=cmd_backup)

    p_c = sub.add_parser("check", help="Verify 0 broken symlinks, valid frontmatter, links, and tests.")
    p_c.add_argument("--root", action="append", default=[])
    p_c.add_argument("--upgraded", nargs="*", default=[])
    p_c.add_argument("--run-tests", action="store_true")
    p_c.set_defaults(func=cmd_check)

    p_m = sub.add_parser("compare", help="Generate Before/After Markdown scorecard from two audit JSON files.")
    p_m.add_argument("--before", required=True)
    p_m.add_argument("--after", required=True)
    p_m.add_argument("--out")
    p_m.set_defaults(func=cmd_compare)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
