---
name: skill-diet
description: Audit, prune, hibernate, SSOT-dedupe, and refactor bloated Agent Skills for frontier models. Use on request for skill hygiene; not for creating skills.
disable-model-invocation: true
---

# skill-diet

Reversible cleanup, SSOT consolidation, zero-token hibernation, and **Context, Not Control** refactoring for Agent Skill libraries (Python 3.10+ CI-tested, 3.9+ stdlib compat).
Set `DIET="$HOME/.agents/skills/skill-diet/scripts/skill_diet.py"` (or `<this-skill-dir>/scripts/skill_diet.py`), pick a run ID `TS` (e.g. `20261227-1600`), and set `ARCHIVE="$HOME/.skill-diet-archive/$TS"`.

## Workflow (Always Start Read-Only)

1. **Scan (read-only)** — never mutate files during discovery:
   ```bash
   python3 "$DIET" scan --days 30 --json "$ARCHIVE/scan-before.json"
   ```
   Present the 4 quadrants (**Clean**, **Dedupe**, **Upgrade**, **Keep**), per-client startup budgets, health scores (`0–100`), shadowing warnings, and semantic overlap pairs.
   - **Telemetry blind spot**: Usage logs cover Claude Code, Codex (`.jsonl`/`.jsonl.zst`), and Antigravity only—never Cursor, OpenClaw, Windsurf, Roo, OpenCode, or Cline. Never treat `0 calls` alone as proof an uncovered client's skill or seasonal runbook is dead; use [ab-bare-test.md](references/ab-bare-test.md) when unsure.
   - **Triage overlap**: Check `secondary_findings` on `dedupe` skills so bloated duplicates still get upgraded after SSOT consolidation.

2. **Clean, Hibernate & Dedupe (reversible)** — preview with `--dry-run` and require explicit user approval on exact targets before mutating:
   ```bash
   python3 "$DIET" clean --archive-dir "$ARCHIVE" --from-scan "$ARCHIVE/scan-before.json" [--broken] [--stray] [--names <n1> <n2>] [--dry-run]
   python3 "$DIET" hibernate --archive-dir "$ARCHIVE" --skill-dir <path> [--dry-run]
   python3 "$DIET" ssot --ssot-root "$HOME/.agents/skills" --archive-dir "$ARCHIVE" --names <n1> <n2> [--dry-run]
   python3 "$DIET" prune-configs --archive-dir "$ARCHIVE" [--dry-run]
   ```
   - `ssot` picks the newest authored file mtime, preflights symlink capability before moving files, and refuses diverged copies unless `--force-diverged` is passed after diffing.
   - Roll back any quarantined or SSOT-deduped item with `"$ARCHIVE/restore.sh" <name|all>` (or `python3 "$ARCHIVE/restore.py"`). Run `python3 "$DIET" purge --archive-dir "$ARCHIVE" --yes` only on explicit permanent-delete confirmation.

3. **Upgrade (frontier-model refactor)** — read [upgrade-playbook.md](references/upgrade-playbook.md) before editing:
   ```bash
   python3 "$DIET" upgrade-plan --skill-dir <path>
   python3 "$DIET" backup --backup-root "$ARCHIVE/pre-upgrade-backups" --skill-dir <path>
   ```
   Back up first (automatically excludes `.venv`/`node_modules`/`.git`/`temp_*`), tighten `description` to ≤160 chars, demote bulky tables/examples into `references/`, preserve scripts/tests/safety gates, and fix stale paths.

## Mandatory Verification & Scorecard

Propagate identical `--root` flags across `scan`, `ssot`, `prune-configs`, and `check`:
```bash
python3 "$DIET" check --root "$HOME/.agents/skills" --run-tests --upgraded <path1> <path2>
python3 "$DIET" scan --days 30 --json "$ARCHIVE/scan-after.json"
python3 "$DIET" compare --before "$ARCHIVE/scan-before.json" --after "$ARCHIVE/scan-after.json" --out "$ARCHIVE/scorecard.md"
```
If `check` fails, restore from `"$ARCHIVE/pre-upgrade-backups"` and resolve before claiming completion.

## Safety Guardrails

- Never touch credentials (`~/.claude.json`, tokens, `.env`), plugin directories, or project-local skills unless explicitly passed via `--root`.
- Never echo secrets or private rule text; report counts, names, health scores, and paths only.
- `skill-diet` refuses to self-quarantine; multi-client precedence and config rules live in [multi-agent-roots.md](references/multi-agent-roots.md).
