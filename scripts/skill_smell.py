#!/usr/bin/env python3
"""Weak-model prompt smell detector and 0-100 frontier-model health scorer.

Zero third-party dependencies (Python 3.9+ stdlib).
Uses a single-pass Markdown structural parser so fenced code blocks and inline
code never trigger false positives, while exempting genuine safety guardrails.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$")

SAFETY_SECTION_RE = re.compile(r"(safety|guardrail|security|privacy|boundary|边界|安全|护栏|红线)", re.I)
VERIFY_SECTION_RE = re.compile(r"(verif|test|check|validat|gate|验收|校验|测试|核验|自检)", re.I)
BOUNDARY_RE = re.compile(
    r"(\bnot\s+for\b|\bdo\s+not\s+use\b|\bwhen\s+to\s+use\b|\buse\s+when\b|\bscope\b|"
    r"不负责|不用于|适用场景|触发条件|使用边界|仅用于)",
    re.I,
)

# Rigid weak-model prohibition / yelling patterns
RIGID_BAN_RE = re.compile(
    r"(\bNEVER\b|\bALWAYS\b|\bMUST\s+NOT\b|\bDO\s+NOT\s+EVER\b|\bSTRICTLY\s+FORBIDDEN\b|"
    r"\bCRITICAL:\s*YOU\s+MUST\b|绝不[能可允许]|严禁|绝对不[能可准许]|必须严格|禁止任何)",
)
SAFETY_CONTEXT_RE = re.compile(
    r"(secret|token|key|password|credential|private|delete|rm\b|overwrite|mutate|inject|"
    r"exfiltrat|bypass|captcha|sandbox|permission|confirm|backup|quarantine|self-quarantine|"
    r"凭据|密钥|密码|隐私|硬删|删除|覆盖|确认|备份|注入|越权|敏感)",
    re.I,
)
CONDITIONAL_RE = re.compile(r"(\bunless\b|\bprefer\b|\busually\b|\bexcept\b|除非|优先|通常|一般)", re.I)

# Generic tutorial fluff / persona / CoT theater
TUTORIAL_FLUFF_RE = re.compile(
    r"(you are a world-class|10x engineer|take a deep breath|think step by step|"
    r"let's break this down|basic format conversion|step 1:\s*understand the user|"
    r"as an expert ai|你是世界顶级|深呼吸|一步步思考)",
    re.I,
)
DOMAIN_ANCHOR_RE = re.compile(
    r"(`[^`]{2,}`|--[a-z][a-z0-9-]+|scripts/[\w./-]+|references/[\w./-]+|https?://|\.[a-z]{2,4}\b)"
)
HARDCODED_HOME_RE = re.compile(r"(?:/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/|C:\\\\?Users\\\\?[A-Za-z0-9._-]+\\\\?)")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")


def _mask_inline_code(line: str) -> str:
    return INLINE_CODE_RE.sub("`CODE`", line)


def estimate_tokens(text: str) -> int:
    """CJK-aware rough token estimator (CJK ~1.2 tok/char, ASCII ~0.28 tok/char)."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f")
    other = len(text) - cjk
    return max(1, int(round(cjk * 1.2 + other * 0.28)))


def parse_markdown_structure(raw: str) -> Dict[str, Any]:
    """Single-pass O(N) structural scan of SKILL.md body (skipping frontmatter)."""
    text = raw.lstrip("\ufeff")
    lines = text.splitlines()
    body_start = 0
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                body_start = idx + 1
                break

    sections: List[Dict[str, Any]] = []
    code_blocks: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    prose_lines: List[Tuple[int, str, str]] = []  # (1-based line_no, section_title, text)

    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_start = 0
    current_section = "(intro)"
    current_sec_start = body_start + 1

    def _close_section(end_line: int) -> None:
        if sections:
            sections[-1]["end_line"] = end_line
            sections[-1]["line_count"] = max(0, end_line - sections[-1]["start_line"] + 1)

    i = body_start
    while i < len(lines):
        line = lines[i]
        line_no = i + 1

        fm = FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                fence_start = line_no
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                code_blocks.append({
                    "start_line": fence_start,
                    "end_line": line_no,
                    "lines": line_no - fence_start + 1,
                    "section": current_section,
                })
            i += 1
            continue

        if in_fence:
            i += 1
            continue

        hm = HEADING_RE.match(line)
        if hm:
            _close_section(line_no - 1)
            level = len(hm.group(1))
            title = hm.group(2).strip()
            current_section = title
            current_sec_start = line_no
            sections.append({
                "level": level,
                "title": title,
                "start_line": line_no,
                "end_line": len(lines),
                "line_count": len(lines) - line_no + 1,
            })
            i += 1
            continue

        # Detect Markdown table blocks
        if i + 1 < len(lines) and "|" in line and TABLE_SEP_RE.match(lines[i + 1]):
            t_start = line_no
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                j += 1
            tables.append({
                "start_line": t_start,
                "end_line": j,
                "rows": max(0, j - (i + 2)),
                "section": current_section,
            })
            i = j
            continue

        prose_lines.append((line_no, current_section, line))
        i += 1

    _close_section(len(lines))
    return {
        "total_lines": len(lines),
        "body_start": body_start + 1,
        "sections": sections,
        "code_blocks": code_blocks,
        "tables": tables,
        "prose_lines": prose_lines,
        "headings": [s["title"] for s in sections if s["level"] <= 3],
    }


def find_stale_references_safe(skill_dir: pathlib.Path, raw: str, home: Optional[pathlib.Path] = None) -> List[str]:
    """Check relative references/scripts/assets links & hardcoded homes without traversal oracle."""
    stale: List[str] = []
    try:
        root_real = skill_dir.resolve()
    except OSError:
        return stale

    # Mask fenced code blocks so illustrative code snippets don't create false positives
    struct = parse_markdown_structure(raw)
    prose_text = "\n".join(line for _, _, line in struct["prose_lines"])

    for rel in re.findall(r"\]\(((?:references|scripts|assets)/[^)\s#]+)\)", prose_text):
        clean_rel = rel.split("?", 1)[0].strip()
        if ".." in pathlib.PurePosixPath(clean_rel).parts:
            stale.append(f"traversal:{clean_rel}")
            continue
        cand = skill_dir / clean_rel
        try:
            cand_real = cand.resolve()
            if os.path.commonpath((str(cand_real), str(root_real))) != str(root_real):
                stale.append(f"escape:{clean_rel}")
                continue
        except (OSError, ValueError):
            stale.append(clean_rel)
            continue
        if not cand.exists():
            stale.append(clean_rel)

    # Check ~/.<client>/skills/... references (catches wrong-case like ~/.Codex/skills/...)
    h = home or pathlib.Path.home()
    for m in re.findall(r"(~/\.[A-Za-z0-9._-]+/skills/[A-Za-z0-9._/-]+)", raw):
        if "<" in m or ">" in m:
            continue
        rel_home = m[2:]
        cand = h / rel_home
        if not cand.exists():
            stale.append(m)

    # Flag hardcoded personal home directories
    if HARDCODED_HOME_RE.search(prose_text):
        stale.append("hardcoded-home-path")

    return sorted(set(stale))


def analyze_skill(
    skill_dir: pathlib.Path,
    raw: str,
    frontmatter: Dict[str, Any],
    has_scripts: bool = False,
    has_tests: bool = False,
    home: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Return additive 0-100 health_score, A-F grade, and structured smells[]."""
    struct = parse_markdown_structure(raw)
    total_lines = struct["total_lines"]
    desc = frontmatter.get("description", "")
    desc_chars = len(desc)
    desc_tokens = estimate_tokens(desc)
    disable_auto = bool(frontmatter.get("disable_model_invocation", False))

    smells: List[Dict[str, Any]] = []

    # 1. rigid_absolute_bans (max 20)
    rigid_hits: List[int] = []
    for line_no, sec_title, line in struct["prose_lines"]:
        masked = _mask_inline_code(line)
        # Skip quoted meta-examples like "Never use black"
        if '"' in masked and ("example" in masked.lower() or "instead of" in masked.lower() or "比如" in masked):
            continue
        if SAFETY_SECTION_RE.search(sec_title) and SAFETY_CONTEXT_RE.search(masked):
            continue
        if SAFETY_CONTEXT_RE.search(masked):
            continue
        if RIGID_BAN_RE.search(masked) and not CONDITIONAL_RE.search(masked):
            rigid_hits.append(line_no)
    if len(rigid_hits) >= 2:
        pen = min(20, 4 + (len(rigid_hits) - 1) * 3)
        smells.append({
            "code": "rigid_absolute_bans",
            "severity": "high" if pen >= 12 else "medium",
            "penalty": pen,
            "lines": rigid_hits[:8],
            "detail": f"{len(rigid_hits)} non-safety rigid ban/yelling lines",
            "fix": "Replace contextless absolute bans with calm preferences + failure rationale.",
        })

    # 2. generic_tutorial_fluff (max 18)
    fluff_hits: List[int] = []
    anchored_lines = 0
    non_empty_prose = 0
    for line_no, _, line in struct["prose_lines"]:
        s = line.strip()
        if not s:
            continue
        non_empty_prose += 1
        if DOMAIN_ANCHOR_RE.search(s):
            anchored_lines += 1
        if TUTORIAL_FLUFF_RE.search(_mask_inline_code(s)):
            fluff_hits.append(line_no)
    anchor_ratio = (anchored_lines / non_empty_prose) if non_empty_prose else 1.0
    fluff_pen = 0
    if fluff_hits:
        fluff_pen += min(12, len(fluff_hits) * 4)
    if total_lines > 100 and not has_scripts and anchor_ratio < 0.12:
        fluff_pen += 6
    fluff_pen = min(18, fluff_pen)
    if fluff_pen > 0:
        smells.append({
            "code": "generic_tutorial_fluff",
            "severity": "high" if fluff_pen >= 12 else "medium",
            "penalty": fluff_pen,
            "lines": fluff_hits[:6],
            "detail": f"generic tutorial/persona phrases={len(fluff_hits)}, domain_anchor_ratio={anchor_ratio:.2f}",
            "fix": "Cut standard model-known basics; keep only domain-specific facts, scripts, and traps.",
        })

    # 3. oversized_inline_blocks (max 18)
    big_code = [cb for cb in struct["code_blocks"] if cb["lines"] >= 25]
    big_tables = [tb for tb in struct["tables"] if tb["rows"] >= 10]
    size_pen = 0
    if total_lines > 120:
        size_pen += min(10, 3 + (total_lines - 120) // 40 * 2)
    if big_code:
        size_pen += min(5, len(big_code) * 3)
    if big_tables:
        size_pen += min(5, len(big_tables) * 3)
    size_pen = min(18, size_pen)
    if size_pen > 0:
        smells.append({
            "code": "oversized_inline_blocks",
            "severity": "high" if size_pen >= 12 else "medium",
            "penalty": size_pen,
            "lines": [b["start_line"] for b in (big_code + big_tables)[:6]],
            "detail": f"{total_lines} lines, {len(big_code)} large code blocks, {len(big_tables)} large tables",
            "fix": "Keep SKILL.md concise (30-80 lines) and move long recipes/tables into references/.",
        })

    # 4. bloated_description (max 14)
    if not desc:
        smells.append({
            "code": "bloated_description",
            "severity": "high",
            "penalty": 14,
            "lines": [1],
            "detail": "missing frontmatter description",
            "fix": "Add a concise <=160-char trigger description in YAML frontmatter.",
        })
    elif desc_chars > 220 or desc_tokens > 85:
        raw_pen = min(14, 4 + max((desc_chars - 220) // 60, (desc_tokens - 85) // 25) * 2)
        if disable_auto:
            raw_pen = max(2, raw_pen // 2)
        smells.append({
            "code": "bloated_description",
            "severity": "medium" if raw_pen < 10 else "high",
            "penalty": raw_pen,
            "lines": [1],
            "detail": f"description={desc_chars} chars (~{desc_tokens} tokens)",
            "fix": "Tighten frontmatter description to <=160 chars (<=90 CJK chars) stating what + when.",
        })

    # 5. stale_or_broken_links (max 14)
    stale_refs = find_stale_references_safe(skill_dir, raw, home=home)
    if stale_refs:
        pen = min(14, 6 + (len(stale_refs) - 1) * 4)
        smells.append({
            "code": "stale_or_broken_links",
            "severity": "high",
            "penalty": pen,
            "lines": [],
            "detail": f"{len(stale_refs)} broken/stale/hardcoded path(s): {', '.join(stale_refs[:4])}",
            "fix": "Repair broken relative links and remove hardcoded personal home paths.",
        })

    # 6. missing_verification_gate (max 8)
    has_verify_cue = has_tests or any(VERIFY_SECTION_RE.search(s["title"]) for s in struct["sections"]) or bool(
        VERIFY_SECTION_RE.search(raw)
    )
    if total_lines >= 60 and not has_verify_cue:
        smells.append({
            "code": "missing_verification_gate",
            "severity": "low",
            "penalty": 8,
            "lines": [],
            "detail": "no verification/check/test exit criteria detected",
            "fix": "Add a short verification step defining how to prove output is correct.",
        })

    # 7. missing_boundaries (max 8)
    has_boundary = bool(BOUNDARY_RE.search(desc)) or bool(BOUNDARY_RE.search(raw))
    if total_lines >= 40 and not has_boundary:
        smells.append({
            "code": "missing_boundaries",
            "severity": "low",
            "penalty": 8,
            "lines": [],
            "detail": "no explicit trigger boundary or negative scope ('not for ...')",
            "fix": "Add a brief scope/non-goal boundary to prevent trigger collisions.",
        })

    smells.sort(key=lambda x: (-x["penalty"], x["code"]))
    total_penalty = sum(s["penalty"] for s in smells)
    score = max(0, 100 - total_penalty)
    grade = "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 65 else "D" if score >= 50 else "F"

    return {
        "health_score": score,
        "grade": grade,
        "smells": smells,
        "headings": struct["headings"],
        "sections": struct["sections"],
        "stale_refs": stale_refs,
        "desc_tokens_est": desc_tokens,
    }


def build_upgrade_plan(skill_dir: pathlib.Path, frontmatter: Dict[str, Any], raw: str, has_scripts: bool = False, has_tests: bool = False) -> Dict[str, Any]:
    """Produce a concrete section-by-section refactoring plan for a bloated skill."""
    analysis = analyze_skill(skill_dir, raw, frontmatter, has_scripts=has_scripts, has_tests=has_tests)
    demote_candidates = [
        {
            "section": s["title"],
            "lines": s["line_count"],
            "span": f"L{s['start_line']}-L{s['end_line']}",
            "suggested_ref": f"references/{re.sub(r'[^a-z0-9]+', '-', s['title'].lower()).strip('-') or 'details'}.md",
        }
        for s in analysis["sections"]
        if s["line_count"] >= 25
    ]
    return {
        "skill": skill_dir.resolve().name or skill_dir.name,
        "path": str(skill_dir),
        "lines": raw.count("\n") + 1,
        "desc_chars": len(frontmatter.get("description", "")),
        "health_score": analysis["health_score"],
        "grade": analysis["grade"],
        "smells": analysis["smells"],
        "demote_to_references": demote_candidates,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    from skill_audit import parse_frontmatter

    parser = argparse.ArgumentParser(description="Score weak-model prompt smells in a SKILL.md directory.")
    parser.add_argument("skill_dir", help="Path to skill directory containing SKILL.md")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--min-score", type=int, default=0, help="Exit 1 if health_score < min-score")
    args = parser.parse_args(argv)

    sd = pathlib.Path(args.skill_dir).expanduser()
    sm = sd / "SKILL.md"
    if not sm.exists():
        print(f"Missing SKILL.md in {sd}", file=sys.stderr)
        return 1
    raw = sm.read_text(encoding="utf-8", errors="ignore")
    fm = parse_frontmatter(raw)
    plan = build_upgrade_plan(sd, fm, raw)

    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print(f"{plan['skill']}: {plan['health_score']}/100 (Grade {plan['grade']}) | {plan['lines']} lines | desc {plan['desc_chars']} chars")
        for sm_item in plan["smells"]:
            print(f"  [-{sm_item['penalty']:2d}] {sm_item['code']} ({sm_item['severity']}): {sm_item['detail']}")
        if plan["demote_to_references"]:
            print("  Sections to demote to references/:")
            for c in plan["demote_to_references"]:
                print(f"    - {c['section']} ({c['lines']} lines, {c['span']}) -> {c['suggested_ref']}")
    return 1 if plan["health_score"] < args.min_score else 0


if __name__ == "__main__":
    raise SystemExit(main())
