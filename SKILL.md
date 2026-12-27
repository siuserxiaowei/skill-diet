---
name: skill-diet
description: Audit, prune, deduplicate (SSOT), and upgrade bloated Agent Skills for frontier models across Claude Code, Codex, Antigravity, Cursor, and OpenClaw. Zero-dependency Python stdlib with reversible quarantine and post-upgrade test verification.
disable-model-invocation: true
---

# skill-diet

Slim down overgrown Agent Skill libraries and refactor valuable skills for frontier models (**Context, Not Control**). Zero third-party dependencies (Python 3.9+ stdlib).

Scripts live beside this file (`<skill-dir>/scripts/`):
- `skill_audit.py` — read-only multi-root scanner + 30-day usage + 4-quadrant triage
- `skill_clean.py` — reversible quarantine, `restore.sh`, SSOT symlink unification, stale config pruning, explicit purge
- `skill_verify.py` — lightweight pre-upgrade backup (excludes `.venv`/`node_modules`/`.git`), frontmatter/path/test verification, Before/After scorecard

## Three Modes

1. **Scan (read-only)** — always run first; never mutate files during discovery:
   ```bash
   python3 <skill-dir>/scripts/skill_audit.py --days 30 --json /tmp/skill-diet-before.json
   ```
   Present the 4 quadrants clearly:
   - **Clean**: broken symlinks, root stray files, 0-call pure-prompt skills past the grace window
   - **Dedupe**: multi-root physical copies & overlapping clusters → unify to SSOT (`~/.agents/skills/<name>`)
   - **Upgrade**: active/valuable skills that are bloated (`>120` lines, `>220`-char description, or stale local paths)
   - **Keep**: lean, script-backed, or recently installed skills

2. **Clean (reversible by default)** — require explicit user confirmation on the exact target list before mutating:
   - Quarantine confirmed targets (generates `MANIFEST.json` + `restore.sh`):
     ```bash
     python3 <skill-dir>/scripts/skill_clean.py quarantine --archive-dir ~/.skill-diet-archive/<ts> --from-scan /tmp/skill-diet-before.json --names <name1> <name2>
     ```
   - Consolidate physical duplicates into SSOT symlinks (`~/.agents/skills/<name>`):
     ```bash
     python3 <skill-dir>/scripts/skill_clean.py ssot --ssot-root ~/.agents/skills --archive-dir ~/.skill-diet-archive/<ts> --names <name1> <name2>
     ```
   - Prune dead entries from `skills.json` / `config.toml` (auto-backs up configs first):
     ```bash
     python3 <skill-dir>/scripts/skill_clean.py prune-configs --archive-dir ~/.skill-diet-archive/<ts>
     ```
   - Only run `purge --yes` if the user explicitly asks to permanently delete quarantined junk (keeps `pre-upgrade-backups/`).

3. **Upgrade (frontier-model refactor)** — read [references/upgrade-playbook.md](references/upgrade-playbook.md) before editing any skill:
   - Back up each target first with `skill_verify.py backup` (never copies `.venv`/`node_modules`/`.git`).
   - Trim weak-model lecturing into a crisp 30–60 line `SKILL.md`, move bulky tables/examples to `references/`, tighten `description` to ≤160 chars, preserve all scripts/assets/safety rules, and fix stale paths.
   - For ambiguous pure-prompt skills, offer the 2-minute bare-model test in [references/ab-bare-test.md](references/ab-bare-test.md).

## Mandatory Verification & Scorecard

After clean/upgrade, run verification + fresh scan + scorecard comparison:
```bash
python3 <skill-dir>/scripts/skill_verify.py check --run-tests --upgraded <path1> <path2>
python3 <skill-dir>/scripts/skill_audit.py --days 30 --json /tmp/skill-diet-after.json
python3 <skill-dir>/scripts/skill_verify.py compare --before /tmp/skill-diet-before.json --after /tmp/skill-diet-after.json
```

## Safety Guardrails

- Never touch credentials (`~/.claude.json`, `.env`, tokens), plugin directories, or project-local skills unless explicitly passed via `--root`.
- Never echo secrets or private rule contents in output; report file names, line counts, and metrics only.
- Never self-quarantine `skill-diet`. Multi-client root rules: [references/multi-agent-roots.md](references/multi-agent-roots.md).
