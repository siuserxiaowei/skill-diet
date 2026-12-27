#!/usr/bin/env python3
"""Unified CLI entrypoint for skill-diet (Python 3.9+ stdlib, zero dependencies).

Dispatches to skill_audit, skill_smell, skill_clean, and skill_verify while
keeping every underlying script directly runnable too.
"""

from __future__ import annotations

import pathlib
import sys
from typing import Optional, Sequence

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import skill_audit
import skill_clean
import skill_smell
import skill_verify

HELP_TEXT = """skill-diet — Audit, prune, SSOT-dedupe, hibernate, and upgrade Agent Skills.

Usage:
  python3 scripts/skill_diet.py <command> [args...]

Commands:
  scan          Read-only multi-root audit, 30d log usage, smells, overlaps, startup budgets
  smell         Score weak-model prompt smells (0-100 health_score) for one skill directory
  clean         Alias for quarantine (reversible move + MANIFEST.json + restore.py/.sh)
  quarantine    Move confirmed dead skills, broken symlinks, or stray files into archive
  hibernate     Set manual-only invocation (0 startup tokens) without deleting a skill
  ssot          Consolidate multi-root physical duplicates into SSOT symlinks
  prune-configs Remove dangling entries from skills.json, config.toml, or settings.json
  backup        Atomic lightweight pre-upgrade backup (excludes .venv/node_modules/.git)
  upgrade-plan  Show section-by-section references/ demotion plan & smells for a skill
  check         Verify 0 broken symlinks, frontmatter, links, script syntax, and tests
  compare       Generate Before/After Markdown scorecard (supports --anonymize, --share-card)
  restore       Restore quarantined or SSOT-deduped skills from MANIFEST.json
  purge         Permanently delete quarantined junk (requires --yes and MANIFEST.json)

Run `python3 scripts/skill_diet.py <command> --help` for command-specific flags.
"""


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help", "help"}:
        sys.stdout.write(HELP_TEXT)
        return 0

    cmd, rest = args[0], args[1:]
    if cmd == "scan":
        return skill_audit.main(rest)
    if cmd == "smell":
        return skill_smell.main(rest)
    if cmd in {"clean", "quarantine"}:
        return skill_clean.main(["quarantine", *rest])
    if cmd in {"hibernate", "ssot", "prune-configs", "restore", "purge"}:
        return skill_clean.main([cmd, *rest])
    if cmd in {"backup", "upgrade-plan", "check", "compare"}:
        return skill_verify.main([cmd, *rest])

    sys.stderr.write(f"Unknown command: {cmd!r}\n\n{HELP_TEXT}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
