#!/usr/bin/env python3
"""Read-only multi-root Agent Skill auditor & 4-quadrant triage engine.

Zero third-party dependencies (Python 3.9+ stdlib).
Scans global skill roots across Claude Code, Codex, Antigravity, Cursor,
OpenClaw, and ~/.agents/skills (or custom --root directories), estimates
recent usage from local session logs, and classifies skills into four
actionable quadrants: clean, dedupe, upgrade, and keep.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_EXTS = {".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".go", ".ps1"}
SKIP_DIR_NAMES = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"}
STRAY_FILE_NAMES = {
    "LICENSE", "LICENSE.md", "LICENSE.txt", "LEGAL.md", "README.md",
    "CONTRIBUTING.md", "CHANGELOG.md", "meta.json", "package.json",
}
RUNTIME_PROTECTED_DIRS = {"codex-primary-runtime"}
PROTECTED_SELF = "skill-diet"


def default_roots(home: Optional[pathlib.Path] = None) -> List[Tuple[str, pathlib.Path]]:
    h = home or pathlib.Path.home()
    claude_dir = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR", str(h / ".claude")))
    codex_dir = pathlib.Path(os.environ.get("CODEX_HOME", str(h / ".codex")))

    candidates: List[Tuple[str, pathlib.Path]] = [
        ("agents", h / ".agents" / "skills"),
        ("claude", claude_dir / "skills"),
        ("codex", codex_dir / "skills"),
        ("gemini-cli", h / ".gemini" / "skills"),
        ("gemini-cfg", h / ".gemini" / "config" / "skills"),
        ("cursor", h / ".cursor" / "skills"),
        ("openclaw", h / ".openclaw" / "skills"),
    ]
    # Also include ~/.codex/skills if CODEX_HOME points elsewhere
    default_codex = h / ".codex" / "skills"
    if default_codex.resolve() != (codex_dir / "skills").resolve():
        candidates.append(("codex-default", default_codex))

    seen: set[str] = set()
    result: List[Tuple[str, pathlib.Path]] = []
    for label, p in candidates:
        if p.exists():
            key = str(p.resolve())
            if key not in seen:
                seen.add(key)
                result.append((label, p))
    return result


def parse_frontmatter(text: str) -> Dict[str, Any]:
    """Parse YAML frontmatter name, description, and disable-model-invocation."""
    out: Dict[str, Any] = {
        "valid": False,
        "name": "",
        "description": "",
        "disable_model_invocation": False,
    }
    if not text.startswith("---"):
        return out
    m = re.match(r"^---\s*\n(.*?)\n---(?:\s*\n|$)", text, re.S)
    if not m:
        return out
    fm = m.group(1)
    lines = fm.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        kv = re.match(r"^([a-zA-Z0-9_-]+):\s*(.*)$", line)
        if not kv:
            i += 1
            continue
        key, val = kv.group(1).strip(), kv.group(2).strip()
        if val in {">", ">-", "|", "|-"}:
            buf: List[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith("  ") or lines[i].startswith("\t") or lines[i].strip() == ""):
                buf.append(lines[i].strip())
                i += 1
            val = " ".join(x for x in buf if x).strip()
        else:
            val = val.strip().strip('"').strip("'")
            i += 1
        if key == "name":
            out["name"] = val
        elif key == "description":
            out["description"] = val
        elif key == "disable-model-invocation":
            out["disable_model_invocation"] = val.lower() == "true"
    out["valid"] = bool(out["name"] and out["description"])
    return out


def find_stale_references(skill_dir: pathlib.Path, text: str) -> List[str]:
    """Detect broken relative references/scripts links or obvious missing local paths."""
    stale: List[str] = []
    # Check markdown links to local references/, scripts/, assets/
    for rel in re.findall(r"\]\(((?:references|scripts|assets)/[^)\s#]+)\)", text):
        if not (skill_dir / rel).exists():
            stale.append(rel)
    # Check backticked paths starting with ~/.<client>/skills/
    for m in re.findall(r"(~/\.[A-Za-z0-9._-]+/skills/[A-Za-z0-9._/-]+)", text):
        expanded = pathlib.Path(os.path.expanduser(m))
        if not expanded.exists():
            stale.append(m)
    return sorted(set(stale))


def inspect_skill_dir(target: pathlib.Path) -> Dict[str, Any]:
    skill_md = target / "SKILL.md"
    info: Dict[str, Any] = {
        "has_skill_md": skill_md.exists(),
        "lines": 0,
        "bytes": 0,
        "name": target.name,
        "description": "",
        "desc_chars": 0,
        "frontmatter_valid": False,
        "disable_model_invocation": False,
        "has_scripts": False,
        "has_tests": False,
        "has_references": (target / "references").is_dir(),
        "file_count": 0,
        "mtime": 0.0,
        "mtime_str": "N/A",
        "stale_refs": [],
    }
    if not target.is_dir():
        return info

    mtimes: List[float] = []
    file_count = 0
    for root, dirs, files in os.walk(target):
        dirs[:] = [d for d in dirs if d not in SKIP_DIR_NAMES]
        rp = pathlib.Path(root)
        for fn in files:
            fp = rp / fn
            file_count += 1
            try:
                mtimes.append(fp.stat().st_mtime)
            except OSError:
                pass
            if fp.suffix.lower() in SCRIPT_EXTS:
                if "tests" in fp.parts or fn.startswith("test_") or fn.endswith(".test.js") or fn.endswith(".test.mjs"):
                    info["has_tests"] = True
                else:
                    info["has_scripts"] = True
            if fn.startswith("test_") or "tests" in fp.parts:
                info["has_tests"] = True

    info["file_count"] = file_count
    if mtimes:
        mt = max(mtimes)
        info["mtime"] = mt
        info["mtime_str"] = datetime.fromtimestamp(mt).strftime("%Y-%m-%d")

    if skill_md.exists():
        raw = skill_md.read_text(encoding="utf-8", errors="ignore")
        info["lines"] = raw.count("\n") + 1
        info["bytes"] = len(raw.encode("utf-8"))
        fm = parse_frontmatter(raw)
        info["frontmatter_valid"] = fm["valid"]
        if fm["name"]:
            info["name"] = fm["name"]
        info["description"] = fm["description"]
        info["desc_chars"] = len(fm["description"])
        info["disable_model_invocation"] = fm["disable_model_invocation"]
        info["stale_refs"] = find_stale_references(target, raw)

    return info


def scan_usage_logs(days: int, home: Optional[pathlib.Path] = None, max_files_per_source: int = 350) -> Dict[str, Any]:
    """Infer skill reads over the last N days from Claude Code, Codex, and Antigravity logs.

    Only counts explicit tool-call / file-read mentions of `<skill>/SKILL.md` or
    `"skill": "<name>"` so system-prompt skill indexes are not over-counted.
    """
    h = home or pathlib.Path.home()
    cutoff = time.time() - days * 86400
    counts: Dict[str, Counter[str]] = defaultdict(Counter)
    scanned_files: Dict[str, int] = {}

    claude_root = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR", str(h / ".claude"))) / "projects"
    codex_root = pathlib.Path(os.environ.get("CODEX_HOME", str(h / ".codex"))) / "sessions"
    agy_root = h / ".gemini" / "antigravity-cli" / "brain"

    # Patterns matching actual tool invocations/reads (not generic list dumps)
    skill_tool_re = re.compile(r'"skill"\s*:\s*"([a-zA-Z0-9._-]+)"')
    read_skill_re = re.compile(
        r'(?:"(?:file_path|path|Path|cmd|command)"\s*:\s*"[^"\n]*?/skills/([a-zA-Z0-9._-]+)/SKILL\.md)'
    )

    def _scan(label: str, root: pathlib.Path, pattern: str) -> None:
        if not root.exists():
            scanned_files[label] = 0
            return
        candidates: List[Tuple[float, pathlib.Path]] = []
        for p in root.rglob(pattern):
            try:
                mt = p.stat().st_mtime
                if mt >= cutoff:
                    candidates.append((mt, p))
            except OSError:
                continue
        candidates.sort(key=lambda x: x[0], reverse=True)
        files = [p for _, p in candidates[:max_files_per_source]]
        scanned_files[label] = len(files)
        for fp in files:
            try:
                txt = fp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            found = set(skill_tool_re.findall(txt)) | set(read_skill_re.findall(txt))
            for name in found:
                counts[name][label] += 1

    _scan("claude", claude_root, "*.jsonl")
    _scan("codex", codex_root, "*.jsonl")
    _scan("antigravity", agy_root, "transcript.jsonl")

    usage_map: Dict[str, Dict[str, int]] = {}
    for name, c in counts.items():
        usage_map[name] = dict(c)
    return {"days": days, "scanned_files": scanned_files, "usage": usage_map}


def detect_overlap_clusters(skill_names: Sequence[str]) -> List[Dict[str, Any]]:
    """Group skills sharing common functional prefixes or themes that often collide."""
    theme_patterns = {
        "writing-copy": re.compile(r"(copy|write-|writer|editor|humanizer|advertorial|sponsored|blog|article)", re.I),
        "layout-wechat": re.compile(r"(wechat|gzh|layout|publish-studio|xhs|xiaohongshu)", re.I),
        "seo-marketing": re.compile(r"(^seo|seo-|cro$|marketing|keyword|backlink|competitor)", re.I),
        "design-frontend": re.compile(r"(frontend|design|ui-ux|visual|canvas|theme|polish|poster)", re.I),
        "image-gen": re.compile(r"(image|cover|illustrator|avatar|lux3d)", re.I),
        "video-media": re.compile(r"(video|ffmpeg|remotion|subtitle|film|screen-studio)", re.I),
    }
    clusters: List[Dict[str, Any]] = []
    for theme, pat in theme_patterns.items():
        members = sorted(n for n in skill_names if pat.search(n))
        if len(members) >= 3:
            clusters.append({"theme": theme, "count": len(members), "members": members})

    # Also detect large prefix families (e.g. >= 5 skills sharing prefix-)
    by_prefix: Dict[str, List[str]] = defaultdict(list)
    for n in skill_names:
        if "-" in n:
            pref = n.split("-", 1)[0]
            if len(pref) >= 3:
                by_prefix[pref].append(n)
    for pref, members in sorted(by_prefix.items()):
        if len(members) >= 5:
            clusters.append({"theme": f"prefix:{pref}-*", "count": len(members), "members": sorted(members)})
    return clusters


def run_audit(
    roots: List[Tuple[str, pathlib.Path]],
    days: int = 30,
    grace_days: int = 7,
    line_threshold: int = 120,
    desc_threshold: int = 220,
    scan_logs: bool = True,
    home: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    now = time.time()
    grace_cutoff = now - grace_days * 86400

    usage_info = scan_usage_logs(days=days, home=home) if scan_logs else {
        "days": days, "scanned_files": {}, "usage": {}
    }
    usage_map: Dict[str, Dict[str, int]] = usage_info["usage"]

    broken_links: List[Dict[str, str]] = []
    stray_entries: List[Dict[str, str]] = []
    root_stats: List[Dict[str, Any]] = []

    # Map skill folder name -> list of occurrences across roots
    by_name: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for label, rpath in roots:
        if not rpath.exists():
            continue
        entries = [p for p in sorted(rpath.iterdir()) if not p.name.startswith(".")]
        r_broken = 0
        r_stray = 0
        for p in entries:
            is_link = p.is_symlink()
            if is_link and not p.exists():
                r_broken += 1
                broken_links.append({
                    "root": label,
                    "name": p.name,
                    "path": str(p),
                    "target": os.readlink(p),
                })
                continue

            resolved = p.resolve()
            if p.is_file() or p.name in STRAY_FILE_NAMES:
                r_stray += 1
                stray_entries.append({
                    "root": label,
                    "name": p.name,
                    "path": str(p),
                    "kind": "file" if p.is_file() else "dir",
                })
                continue

            if p.name in RUNTIME_PROTECTED_DIRS:
                continue

            if not (resolved / "SKILL.md").exists():
                r_stray += 1
                stray_entries.append({
                    "root": label,
                    "name": p.name,
                    "path": str(p),
                    "kind": "dir-no-skill-md",
                })
                continue

            by_name[p.name].append({
                "root": label,
                "path": str(p),
                "is_symlink": is_link,
                "resolved": str(resolved),
            })

        root_stats.append({
            "label": label,
            "path": str(rpath),
            "entries": len(entries),
            "broken": r_broken,
            "stray": r_stray,
        })

    skills: List[Dict[str, Any]] = []
    duplicates: List[Dict[str, Any]] = []
    quadrants: Dict[str, List[str]] = {"clean": [], "dedupe": [], "upgrade": [], "keep": []}

    for name, occs in sorted(by_name.items()):
        distinct_real = sorted(set(o["resolved"] for o in occs))
        # Inspect newest resolved copy as representative
        inspected = [(rp, inspect_skill_dir(pathlib.Path(rp))) for rp in distinct_real]
        inspected.sort(key=lambda x: x[1]["mtime"], reverse=True)
        rep_path, meta = inspected[0]

        u_detail = usage_map.get(name, {})
        total_calls = sum(u_detail.values())
        is_recent = meta["mtime"] >= grace_cutoff if meta["mtime"] > 0 else False

        bloat_reasons: List[str] = []
        if meta["lines"] > line_threshold:
            bloat_reasons.append(f"long SKILL.md ({meta['lines']} lines > {line_threshold})")
        if meta["desc_chars"] > desc_threshold:
            bloat_reasons.append(f"verbose description ({meta['desc_chars']} chars > {desc_threshold})")
        if meta["stale_refs"]:
            bloat_reasons.append(f"stale paths ({len(meta['stale_refs'])})")
        if not meta["frontmatter_valid"]:
            bloat_reasons.append("invalid/incomplete frontmatter")

        if len(distinct_real) > 1:
            duplicates.append({
                "name": name,
                "physical_copies": len(distinct_real),
                "paths": distinct_real,
                "roots": [o["root"] for o in occs],
            })

        # 4-Quadrant triage
        if name == PROTECTED_SELF:
            quadrant = "keep"
            reason = "protected self (skill-diet)"
        elif len(distinct_real) > 1 and total_calls == 0 and not meta["has_scripts"] and not is_recent:
            quadrant = "clean"
            reason = f"0 calls in {days}d, pure prompt, {len(distinct_real)} duplicate copies"
        elif total_calls == 0 and not meta["has_scripts"] and not is_recent:
            quadrant = "clean"
            reason = f"0 calls in {days}d, pure prompt (no scripts)"
        elif len(distinct_real) > 1:
            quadrant = "dedupe"
            reason = f"{len(distinct_real)} physical copies across roots -> unify to SSOT"
        elif bloat_reasons and (total_calls > 0 or meta["has_scripts"]):
            quadrant = "upgrade"
            reason = "; ".join(bloat_reasons)
        else:
            quadrant = "keep"
            if is_recent and total_calls == 0:
                reason = f"recently modified (within {grace_days}d grace window)"
            elif meta["has_scripts"]:
                reason = "lean script-backed tool skill"
            else:
                reason = f"active ({total_calls} calls in {days}d) and compact"

        quadrants[quadrant].append(name)
        skills.append({
            "name": name,
            "quadrant": quadrant,
            "reason": reason,
            "representative_path": rep_path,
            "occurrences": occs,
            "physical_copies": len(distinct_real),
            "usage_calls": total_calls,
            "usage_by_agent": u_detail,
            "bloat_reasons": bloat_reasons,
            **meta,
        })

    overlap_clusters = detect_overlap_clusters(list(by_name.keys()))

    total_desc_chars = sum(s["desc_chars"] for s in skills if not s["disable_model_invocation"])
    total_lines = sum(s["lines"] for s in skills)
    total_physical_copies = sum(s["physical_copies"] for s in skills)

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "params": {
            "days": days,
            "grace_days": grace_days,
            "line_threshold": line_threshold,
            "desc_threshold": desc_threshold,
        },
        "summary": {
            "roots_scanned": len(root_stats),
            "unique_skills": len(skills),
            "total_physical_copies": total_physical_copies,
            "duplicate_skill_names": len(duplicates),
            "broken_links": len(broken_links),
            "stray_entries": len(stray_entries),
            "total_visible_desc_chars": total_desc_chars,
            "total_skill_md_lines": total_lines,
            "quadrant_counts": {k: len(v) for k, v in quadrants.items()},
        },
        "roots": root_stats,
        "usage_scan": {
            "days": usage_info["days"],
            "scanned_files": usage_info["scanned_files"],
        },
        "broken_links": broken_links,
        "stray_entries": stray_entries,
        "duplicates": duplicates,
        "overlap_clusters": overlap_clusters,
        "quadrants": quadrants,
        "skills": skills,
    }


def render_markdown(report: Dict[str, Any]) -> str:
    s = report["summary"]
    qc = s["quadrant_counts"]
    lines: List[str] = [
        "# skill-diet Audit Report (Read-Only)",
        "",
        f"- Roots scanned: **{s['roots_scanned']}** | Unique skills: **{s['unique_skills']}** | Physical copies: **{s['total_physical_copies']}** (duplicates: **{s['duplicate_skill_names']}**)",
        f"- Broken symlinks: **{s['broken_links']}** | Stray root entries: **{s['stray_entries']}**",
        f"- Total visible `description` chars: **{s['total_visible_desc_chars']:,}** | Total `SKILL.md` lines: **{s['total_skill_md_lines']:,}**",
        f"- 4-Quadrant triage: **Clean {qc['clean']}** · **Dedupe {qc['dedupe']}** · **Upgrade {qc['upgrade']}** · **Keep {qc['keep']}**",
        "",
        "## Roots",
        "| Root | Path | Entries | Broken | Stray |",
        "|---|---|---:|---:|---:|",
    ]
    for r in report["roots"]:
        lines.append(f"| `{r['label']}` | `{r['path']}` | {r['entries']} | {r['broken']} | {r['stray']} |")

    if report["broken_links"]:
        lines += ["", f"## Broken Symlinks ({len(report['broken_links'])})"]
        for b in report["broken_links"][:30]:
            lines.append(f"- `{b['root']}/{b['name']}` -> `{b['target']}`")

    if report["stray_entries"]:
        lines += ["", f"## Stray Root Entries ({len(report['stray_entries'])})"]
        for st in report["stray_entries"][:20]:
            lines.append(f"- `{st['root']}/{st['name']}` ({st['kind']})")

    if report["duplicates"]:
        lines += ["", f"## Physical Duplicates Across Roots ({len(report['duplicates'])})"]
        for d in report["duplicates"][:25]:
            lines.append(f"- `{d['name']}`: **{d['physical_copies']} copies** in {', '.join(d['roots'])}")

    if report["overlap_clusters"]:
        lines += ["", "## Potential Overlapping Clusters"]
        for c in report["overlap_clusters"]:
            preview = ", ".join(c["members"][:8]) + (" ..." if c["count"] > 8 else "")
            lines.append(f"- **{c['theme']}** ({c['count']}): {preview}")

    by_quad = defaultdict(list)
    for sk in report["skills"]:
        by_quad[sk["quadrant"]].append(sk)

    for qkey, title in [
        ("clean", "Quadrant 1 — Clean Candidates (0-Call Pure Prompts)"),
        ("dedupe", "Quadrant 2 — Dedupe Candidates (Unify to SSOT)"),
        ("upgrade", "Quadrant 3 — Upgrade Candidates (Frontier-Model Refactor)"),
    ]:
        items = by_quad[qkey]
        lines += ["", f"## {title} ({len(items)})"]
        if not items:
            lines.append("- None")
            continue
        lines.append("| Skill | Calls | Lines | Desc Chars | Scripts | Reason |")
        lines.append("|---|---:|---:|---:|---|---|")
        items_sorted = sorted(items, key=lambda x: (-x["desc_chars"], -x["lines"], x["name"]))
        for sk in items_sorted[:40]:
            lines.append(
                f"| `{sk['name']}` | {sk['usage_calls']} | {sk['lines']} | {sk['desc_chars']} | "
                f"{'yes' if sk['has_scripts'] else 'no'} | {sk['reason']} |"
            )
        if len(items_sorted) > 40:
            lines.append(f"- ... and {len(items_sorted) - 40} more (see JSON output)")

    lines += [
        "",
        f"## Quadrant 4 — Keep ({len(by_quad['keep'])})",
        ", ".join(f"`{sk['name']}`" for sk in sorted(by_quad["keep"], key=lambda x: x["name"])) or "None",
    ]
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only multi-root Agent Skill auditor.")
    parser.add_argument("--root", action="append", default=[], help="Explicit skill root directory (repeatable).")
    parser.add_argument("--days", type=int, default=30, help="Lookback window in days for usage logs (default: 30).")
    parser.add_argument("--grace-days", type=int, default=7, help="Grace window in days for newly installed skills.")
    parser.add_argument("--line-threshold", type=int, default=120, help="SKILL.md line threshold for upgrade flag.")
    parser.add_argument("--desc-threshold", type=int, default=220, help="Description char threshold for upgrade flag.")
    parser.add_argument("--no-logs", action="store_true", help="Skip reading local session logs.")
    parser.add_argument("--json", dest="json_out", help="Write full JSON report to this path.")
    args = parser.parse_args(argv)

    if args.root:
        roots = [(f"root-{i+1}", pathlib.Path(r).expanduser()) for i, r in enumerate(args.root)]
    else:
        roots = default_roots()

    report = run_audit(
        roots=roots,
        days=args.days,
        grace_days=args.grace_days,
        line_threshold=args.line_threshold,
        desc_threshold=args.desc_threshold,
        scan_logs=not args.no_logs,
    )

    if args.json_out:
        out_path = pathlib.Path(args.json_out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sys.stdout.write(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
