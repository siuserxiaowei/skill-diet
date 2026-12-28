#!/usr/bin/env python3
"""Atomic pre-upgrade backup, upgrade-plan, hardened verification & Before/After scorecard.

Zero third-party dependencies (Python 3.9+ stdlib).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import py_compile
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from skill_audit import default_roots, parse_frontmatter, safe_resolve
from skill_clean import _canonical_path, _inside
from skill_smell import build_upgrade_plan, find_stale_references_safe

BACKUP_IGNORE_DIRS = {".venv", "venv", "node_modules", ".git", "__pycache__", ".pytest_cache"}
SAFE_ENV_KEYS = ("PATH", "HOME", "USERPROFILE", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "SYSTEMROOT")


def _ignore_heavy(directory: str, names: List[str]) -> List[str]:
    ignored: List[str] = []
    dp = pathlib.Path(directory)
    for n in names:
        if n == ".DS_Store":
            ignored.append(n)
            continue
        p = dp / n
        if p.is_dir() and (n in BACKUP_IGNORE_DIRS or n.startswith("temp_")):
            ignored.append(n)
    return ignored


def _scrubbed_env() -> Dict[str, str]:
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env["CI"] = "true"
    env["NO_COLOR"] = "1"
    return env


def cmd_backup(args: argparse.Namespace) -> int:
    raw_sources = [pathlib.Path(sd).expanduser() for sd in args.skill_dir]
    sources: List[pathlib.Path] = []
    for raw_s in raw_sources:
        if raw_s.is_symlink():
            print(f"Refusing to back up symlink directly (pass real directory): {raw_s}", file=sys.stderr)
            return 2
        res = safe_resolve(raw_s)
        if not res or not res.is_dir():
            print(f"Skill dir not found or not a directory: {raw_s}", file=sys.stderr)
            return 1
        sources.append(res)

    backup_root = _canonical_path(pathlib.Path(args.backup_root).expanduser())
    # Preflight BEFORE mkdir or copy to prevent self-deletion or recursive self-copy
    for src in sources:
        if backup_root == src or _inside(backup_root, src):
            print(f"Refusing backup: backup-root {backup_root} equals or is inside source {src}", file=sys.stderr)
            return 2
        dst_cand = backup_root / src.name
        if dst_cand == src or _inside(dst_cand, src):
            print(f"Refusing backup: destination {dst_cand} collides with source {src}", file=sys.stderr)
            return 2

    if len({s.name for s in sources}) != len(sources):
        print("Refusing backup: duplicate skill-dir basenames in one call.", file=sys.stderr)
        return 2

    backup_root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(backup_root, 0o700)
    except OSError:
        pass

    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    saved: List[Dict[str, str]] = []
    for src in sources:
        dst = backup_root / src.name
        if dst.exists() or dst.is_symlink():
            dst = backup_root / f"{src.name}.{ts}"
        stage_root = pathlib.Path(tempfile.mkdtemp(prefix=f".stage-{src.name}-", dir=str(backup_root)))
        stage_dst = stage_root / src.name
        try:
            shutil.copytree(src, stage_dst, symlinks=True, ignore=_ignore_heavy)
            os.replace(str(stage_dst), str(dst))
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)
        saved.append({"source": str(src), "backup": str(dst)})

    print(json.dumps({"backed_up": saved}, ensure_ascii=False, indent=2))
    return 0


def cmd_upgrade_plan(args: argparse.Namespace) -> int:
    plans: List[Dict[str, Any]] = []
    for sd_raw in args.skill_dir:
        sd = pathlib.Path(sd_raw).expanduser()
        sm = sd / "SKILL.md"
        if not sm.exists():
            print(f"Missing SKILL.md in {sd}", file=sys.stderr)
            return 1
        raw = sm.read_text(encoding="utf-8", errors="ignore")
        fm = parse_frontmatter(raw)
        has_scripts = (sd / "scripts").is_dir()
        has_tests = (sd / "tests").is_dir()
        plans.append(build_upgrade_plan(sd, fm, raw, has_scripts=has_scripts, has_tests=has_tests))

    if args.json:
        print(json.dumps({"plans": plans}, ensure_ascii=False, indent=2))
        return 0

    for pl in plans:
        print(f"## `{pl['skill']}` — Health {pl['health_score']}/100 ({pl['grade']}) | {pl['lines']} lines | desc {pl['desc_chars']} chars")
        if not pl["smells"]:
            print("- No weak-model smells detected.")
        for sm_item in pl["smells"]:
            print(f"- [-{sm_item['penalty']}] `{sm_item['code']}` ({sm_item['severity']}): {sm_item['detail']} — {sm_item['fix']}")
        if pl["demote_to_references"]:
            print("- Sections recommended to demote into `references/`:")
            for c in pl["demote_to_references"]:
                print(f"  - `{c['section']}` ({c['lines']} lines, {c['span']}) -> `{c['suggested_ref']}`")
        print("")
    return 0


def _static_script_syntax_checks(skill_dir: pathlib.Path) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    scripts_dir = skill_dir / "scripts"
    if not scripts_dir.is_dir():
        return checks
    bash_bin = shutil.which("bash")
    for fp in sorted(scripts_dir.rglob("*")):
        if not fp.is_file() or fp.is_symlink():
            continue
        if fp.suffix == ".py":
            try:
                py_compile.compile(str(fp), doraise=True)
                checks.append({"file": str(fp.relative_to(skill_dir)), "check": "py_compile", "ok": True})
            except py_compile.PyCompileError as exc:
                checks.append({"file": str(fp.relative_to(skill_dir)), "check": "py_compile", "ok": False, "error": str(exc)[:200]})
        elif fp.suffix == ".sh" and bash_bin:
            res = subprocess.run(
                [bash_bin, "-n", str(fp)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=15,
            )
            checks.append({
                "file": str(fp.relative_to(skill_dir)),
                "check": "bash -n",
                "ok": res.returncode == 0,
                "error": (res.stderr or "")[:200] if res.returncode != 0 else "",
            })
    return checks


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
            if p.is_symlink() and safe_resolve(p) is None:
                broken.append(str(p))
                continue
            res = safe_resolve(p)
            if not res or not res.is_dir():
                continue
            sm = res / "SKILL.md"
            if sm.exists():
                fm = parse_frontmatter(sm.read_text(encoding="utf-8", errors="ignore"))
                if not fm["valid"]:
                    bad_frontmatter.append(str(sm))

    upgraded_checks: List[Dict[str, Any]] = []
    all_tests_ok = True
    env = _scrubbed_env()

    for u in args.upgraded or []:
        up = pathlib.Path(u).expanduser()
        res_up = safe_resolve(up)
        item: Dict[str, Any] = {"skill": (res_up.name if res_up else up.name) or up.name, "path": str(up), "ok": True, "errors": [], "syntax_checks": [], "tests": []}
        if not res_up or not res_up.is_dir():
            item["ok"] = False
            item["errors"].append("directory not found")
            upgraded_checks.append(item)
            continue

        sm = res_up / "SKILL.md"
        if not sm.exists():
            item["ok"] = False
            item["errors"].append("missing SKILL.md")
        else:
            txt = sm.read_text(encoding="utf-8", errors="ignore")
            fm = parse_frontmatter(txt)
            if not fm["valid"]:
                item["ok"] = False
                item["errors"].append(f"invalid frontmatter: {fm['frontmatter_errors']}")
            stale = find_stale_references_safe(res_up, txt)
            if stale:
                item["ok"] = False
                item["errors"].append(f"stale references: {stale}")
            plan = build_upgrade_plan(res_up, fm, txt, has_scripts=(res_up / "scripts").is_dir(), has_tests=(res_up / "tests").is_dir())
            item["lines"] = plan["lines"]
            item["desc_chars"] = plan["desc_chars"]
            item["health_score"] = plan["health_score"]
            item["grade"] = plan["grade"]

        # Zero-side-effect syntax checks on bundled scripts
        syn = _static_script_syntax_checks(res_up)
        item["syntax_checks"] = syn
        for sc in syn:
            if not sc["ok"]:
                item["ok"] = False
                item["errors"].append(f"{sc['check']} failed on {sc['file']}: {sc.get('error', '')}")

        if args.run_tests:
            tests_dir = res_up / "tests"
            if tests_dir.is_dir() and any(tests_dir.glob("test_*.py")):
                try:
                    res = subprocess.run(
                        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
                        cwd=str(res_up),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        env=env,
                        stdin=subprocess.DEVNULL,
                        timeout=args.timeout,
                    )
                    ok = res.returncode == 0
                    item["tests"].append({
                        "runner": "python-unittest",
                        "ok": ok,
                        "returncode": res.returncode,
                        "tail": (res.stderr or res.stdout)[-400:] if not ok else "",
                    })
                    if not ok:
                        item["ok"] = False
                        item["errors"].append("python unittest failed")
                        all_tests_ok = False
                except subprocess.TimeoutExpired:
                    item["ok"] = False
                    item["errors"].append(f"python unittest timed out after {args.timeout}s")
                    all_tests_ok = False
            pkg = res_up / "package.json"
            if pkg.exists():
                try:
                    pkg_data = json.loads(pkg.read_text(encoding="utf-8"))
                except Exception as exc:
                    item["ok"] = False
                    item["errors"].append(f"malformed package.json: {exc}")
                    all_tests_ok = False
                    pkg_data = {}
                if "test" in (pkg_data.get("scripts") or {}):
                    npm_bin = shutil.which("npm")
                    if not npm_bin:
                        item["ok"] = False
                        item["errors"].append("package.json has test script but npm is not installed")
                        all_tests_ok = False
                    else:
                        try:
                            res = subprocess.run(
                                [npm_bin, "test"],
                                cwd=str(res_up),
                                capture_output=True,
                                text=True,
                                encoding="utf-8",
                                errors="replace",
                                env=env,
                                stdin=subprocess.DEVNULL,
                                timeout=args.timeout,
                            )
                            ok = res.returncode == 0
                            item["tests"].append({
                                "runner": "npm-test",
                                "ok": ok,
                                "returncode": res.returncode,
                                "tail": (res.stderr or res.stdout)[-400:] if not ok else "",
                            })
                            if not ok:
                                item["ok"] = False
                                item["errors"].append("npm test failed")
                                all_tests_ok = False
                        except subprocess.TimeoutExpired:
                            item["ok"] = False
                            item["errors"].append(f"npm test timed out after {args.timeout}s")
                            all_tests_ok = False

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


def _pct(before: float, after: float) -> str:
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
        ("Est. Visible Startup Tokens", bs.get("est_visible_desc_tokens", 0), as_.get("est_visible_desc_tokens", 0)),
        ("Total SKILL.md Lines", bs["total_skill_md_lines"], as_["total_skill_md_lines"]),
        ("Avg Health Score (0-100)", bs.get("avg_health_score", 0), as_.get("avg_health_score", 0)),
    ]

    md: List[str] = [
        "# skill-diet Before / After Scorecard",
        "",
        "| Metric | Before | After | Change |",
        "|---|---:|---:|---:|",
    ]
    for label, bval, aval in rows:
        bstr = f"{bval:,.1f}" if isinstance(bval, float) else f"{bval:,}"
        astr = f"{aval:,.1f}" if isinstance(aval, float) else f"{aval:,}"
        md.append(f"| {label} | {bstr} | {astr} | {_pct(float(bval), float(aval))} |")

    # Quadrant shifts
    bqc = bs.get("quadrant_counts", {})
    aqc = as_.get("quadrant_counts", {})
    if bqc and aqc:
        md += [
            "",
            f"- Quadrant shifts: Clean `{bqc.get('clean', 0)} → {aqc.get('clean', 0)}` · "
            f"Dedupe `{bqc.get('dedupe', 0)} → {aqc.get('dedupe', 0)}` · "
            f"Upgrade `{bqc.get('upgrade', 0)} → {aqc.get('upgrade', 0)}` · "
            f"Keep `{bqc.get('keep', 0)} → {aqc.get('keep', 0)}`",
        ]

    # Upgraded skills (only skills whose lines, desc_chars, or health_score actually changed)
    b_map = {s["name"]: s for s in before.get("skills", [])}
    a_map = {s["name"]: s for s in after.get("skills", [])}
    changed: List[str] = []
    idx = 0
    for name in sorted(set(b_map) & set(a_map)):
        sb, sa = b_map[name], a_map[name]
        if sb["lines"] != sa["lines"] or sb["desc_chars"] != sa["desc_chars"] or sb.get("health_score") != sa.get("health_score"):
            idx += 1
            display_name = f"skill-{idx:02d}" if args.anonymize else name
            changed.append(
                f"| `{display_name}` | {sb['lines']} → **{sa['lines']}** ({_pct(sb['lines'], sa['lines'])}) | "
                f"{sb['desc_chars']} → **{sa['desc_chars']}** ({_pct(sb['desc_chars'], sa['desc_chars'])}) | "
                f"{sb.get('health_score', '—')} → **{sa.get('health_score', '—')}** |"
            )

    if changed and not args.share_card:
        md += [
            "",
            "## Upgraded Skills",
            "| Skill | SKILL.md Lines | Description Chars | Health |",
            "|---|---|---|---|",
            *changed,
        ]

    if args.share_card:
        md += [
            "",
            "```text",
            f"skill-diet scorecard: {bs['unique_skills']} -> {as_['unique_skills']} skills ({_pct(bs['unique_skills'], as_['unique_skills'])}) | "
            f"copies {bs['total_physical_copies']} -> {as_['total_physical_copies']} | "
            f"broken {bs['broken_links']} -> {as_['broken_links']} | "
            f"desc chars {bs['total_visible_desc_chars']:,} -> {as_['total_visible_desc_chars']:,} ({_pct(bs['total_visible_desc_chars'], as_['total_visible_desc_chars'])}) | "
            f"avg health {bs.get('avg_health_score', 0)} -> {as_.get('avg_health_score', 0)}/100",
            "```",
        ]

    text = "\n".join(md) + "\n"
    if args.out:
        out_p = pathlib.Path(args.out).expanduser()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text, encoding="utf-8")
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        sys.stdout.write(text.encode(sys.stdout.encoding or "ascii", errors="replace").decode(sys.stdout.encoding or "ascii", errors="replace"))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Atomic backup, upgrade-plan, verification & scorecard generator.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("backup", help="Atomic lightweight pre-upgrade backup (excludes .venv/node_modules/.git).")
    p_b.add_argument("--backup-root", required=True)
    p_b.add_argument("--skill-dir", action="append", required=True)
    p_b.set_defaults(func=cmd_backup)

    p_u = sub.add_parser("upgrade-plan", help="Inspect skill smells and section-level references/ demotion plan.")
    p_u.add_argument("--skill-dir", action="append", required=True)
    p_u.add_argument("--json", action="store_true")
    p_u.set_defaults(func=cmd_upgrade_plan)

    p_c = sub.add_parser("check", help="Verify 0 broken symlinks, frontmatter, links, script syntax, and tests.")
    p_c.add_argument("--root", action="append", default=[])
    p_c.add_argument("--upgraded", nargs="*", default=[])
    p_c.add_argument("--run-tests", action="store_true")
    p_c.add_argument("--timeout", type=int, default=60, help="Timeout in seconds per test suite (default: 60).")
    p_c.set_defaults(func=cmd_check)

    p_m = sub.add_parser("compare", help="Generate Before/After Markdown scorecard from two audit JSON files.")
    p_m.add_argument("--before", required=True)
    p_m.add_argument("--after", required=True)
    p_m.add_argument("--out")
    p_m.add_argument("--anonymize", action="store_true", help="Replace skill names with skill-01..N for public sharing.")
    p_m.add_argument("--share-card", action="store_true", help="Include a compact one-line shareable summary block.")
    p_m.set_defaults(func=cmd_compare)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
