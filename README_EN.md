# skill-diet

> **Audit, prune, deduplicate (SSOT), and upgrade overgrown Agent Skills for modern frontier models.**  
> Zero-dependency Python 3.9+ stdlib toolkit for Claude Code, Codex, Antigravity, Cursor, and OpenClaw.

[中文文档](./README.md)

---

## Why `skill-diet`?

Most skill cleaners only tell you which skills had 0 calls. In the frontier-model era, two deeper problems hurt daily output even more:

1. **Weak-model prompt bloat slows strong models down**: 300-line step-by-step tutorials and rigid "NEVER do X" rules written for older models burn startup tokens and cap modern model reasoning and taste.
2. **Multi-client sprawl & drift**: running Claude Code, Codex, Antigravity, Cursor, and OpenClaw leaves hundreds of duplicated physical copies, broken symlinks, and dangling entries in `skills.json` / `config.toml`.

`skill-diet` closes the full loop: **Read-only Audit → Reversible Cleanup & SSOT Symlinks → Frontier-Model Upgrade → Automated Test Verification & Before/After Scorecard**.

---

## Key Features

- **4-Quadrant Triage (`Clean` / `Dedupe` / `Upgrade` / `Keep`)**: Combines 30-day session usage, script/test hardness, bloat metrics (line count, description length, stale paths), and cross-root duplication.
- **7-Root Discovery + SSOT Consolidation**: Scans `~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills` (`$CODEX_HOME`), `~/.gemini/skills`, `~/.gemini/config/skills`, `~/.cursor/skills`, `~/.openclaw/skills`, or any custom `--root`. Unifies duplicates into `~/.agents/skills/<name>` symlinks and prunes dead config entries.
- **Frontier-Model Upgrade Playbook + Guardrails**: Refactor valuable skills to crisp 30–60 line `SKILL.md` + on-demand `references/` + ≤160-char descriptions. Pre-upgrade backups automatically skip `.venv`, `node_modules`, `.git`, and `temp_*`. Post-upgrade verification checks symlinks, frontmatter, relative paths, and auto-runs bundled `unittest` / `npm test`.
- **Zero Ambient Token Cost**: Ships with `disable-model-invocation: true` and `allow_implicit_invocation: false` so it costs 0 tokens until explicitly invoked.

---

## Install

Requires **Python 3.9+** (standard library only, zero pip packages).

```bash
npx skills add siuserxiaowei/skill-diet -g
```

Or clone manually:

```bash
git clone https://github.com/siuserxiaowei/skill-diet ~/.agents/skills/skill-diet
ln -s ~/.agents/skills/skill-diet ~/.claude/skills/skill-diet
ln -s ~/.agents/skills/skill-diet ~/.codex/skills/skill-diet
```

Invoke manually with `/skill-diet` or run the scripts directly:

```bash
# 1. Read-only audit
python3 scripts/skill_audit.py --days 30 --json /tmp/before.json

# 2. Reversible quarantine + SSOT dedupe + stale config prune
python3 scripts/skill_clean.py quarantine --archive-dir ~/.skill-diet-archive/run1 --from-scan /tmp/before.json --broken --stray --names old-skill
python3 scripts/skill_clean.py ssot --ssot-root ~/.agents/skills --archive-dir ~/.skill-diet-archive/run1 --names shared-tool
python3 scripts/skill_clean.py prune-configs --archive-dir ~/.skill-diet-archive/run1

# 3. Lightweight pre-upgrade backup, post-upgrade check, and Before/After scorecard
python3 scripts/skill_verify.py backup --backup-root ~/.skill-diet-archive/run1/pre-upgrade-backups --skill-dir ~/.agents/skills/core-skill
python3 scripts/skill_verify.py check --run-tests --upgraded ~/.agents/skills/core-skill
python3 scripts/skill_audit.py --days 30 --json /tmp/after.json
python3 scripts/skill_verify.py compare --before /tmp/before.json --after /tmp/after.json
```

---

## Tests

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

## License

[MIT](./LICENSE)
