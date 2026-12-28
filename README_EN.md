# skill-diet

[![CI](https://github.com/siuserxiaowei/skill-diet/actions/workflows/ci.yml/badge.svg)](https://github.com/siuserxiaowei/skill-diet/actions/workflows/ci.yml)
![Python 3.10+ (3.9 compat)](https://img.shields.io/badge/python-3.10%2B%20%283.9%20compat%29-blue)
![Zero Dependencies](https://img.shields.io/badge/dependencies-0%20%28stdlib%20only%29-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

> **Audit, prune, hibernate, SSOT-dedupe, and refactor overgrown Agent Skills for modern frontier models.**  
> Zero-dependency Python 3.10+ (CI-tested, 3.9+ stdlib compat) toolkit across 12 global Agent Skill roots, closing the full loop: **Read-only Audit → Reversible Cleanup / Hibernate / SSOT → Frontier-Model Refactor → Automated Verification & Scorecard**.

[中文文档](./README.md)

---

## Why `skill-diet`?

Most cleanup scripts only report "0 calls in 30 days." In the frontier-model era, three deeper issues degrade daily quality and burn context:

1. **Startup context tax & shadowing**: Hundreds of verbose skill descriptions load on every session and quietly shadow each other across client directories.
2. **Weak-model prompt bloat holds strong models back**: 200–400 line tutorials and rigid `"NEVER / ALWAYS"` rules written for older models waste tokens and cap frontier reasoning and taste.
3. **Multi-client drift**: Using Claude Code, Codex, Antigravity, Cursor, Windsurf, or OpenClaw leaves drifted physical duplicates, broken symlinks, and stale entries in `skills.json` / `config.toml`.

`skill-diet` combines **0–100 weak-model smell scoring**, **bilingual EN/ZH semantic overlap detection**, **honest telemetry blind-spot protection**, **zero-token hibernation**, and **fully reversible operations** into one zero-dependency CLI.

---

## Key Features (v0.2.0)

1. **4-Quadrant Triage (`Clean` / `Dedupe` / `Upgrade` / `Keep`) + Telemetry Blind-Spot Guard**
   - Streams 30-day session logs from Claude Code, Codex (`.jsonl` and `.jsonl.zst`), and Antigravity using structured tool-invocation matching.
   - **Honest telemetry scope**: Clients without a local log parser (Cursor, OpenClaw, Windsurf, Roo, OpenCode, Cline) are explicitly marked `usage_known: false` and are **never** confidently classified as dead `Clean` solely from `0 calls`.
2. **12 Global Roots + Per-Client Startup Budgets & Shadowing Warnings**
   - Auto-discovers `~/.agents/skills`, `~/.claude/skills` (`$CLAUDE_CONFIG_DIR`), `~/.codex/skills` (`$CODEX_HOME`), `~/.gemini/skills`, `~/.gemini/config/skills`, `~/.gemini/antigravity-cli/skills`, `~/.cursor/skills`, `~/.openclaw/skills`, `~/.codeium/windsurf/skills`, `~/.roo/skills`, `~/.config/opencode/skills`, and `~/.cline/skills` (plus custom `--root`).
   - Reports per-client visible `description` chars, estimated startup tokens, and cross-root shadowing conflicts.
3. **Weak-Model Smell Scorer (`skill_smell.py`) + Bilingual Semantic Overlap Engine**
   - Additive 0–100 `health_score` detecting 7 EN/ZH weak-model prompt smells while masking fenced/inline code blocks and exempting real safety guardrails.
   - Zero-dependency EN/ZH TF-IDF cosine + IDF-Jaccard detector surfaces competing trigger descriptions while suppressing benign suite siblings.
4. **Reversible Cleanup + Zero-Token Hibernation (`hibernate`) + Diverged-Copy Guard**
   - Every mutating command supports `--dry-run`. Quarantines write `MANIFEST.json`, cross-platform `restore.py`, and injection-safe `restore.sh` (supporting rollback of both quarantines and SSOT consolidation).
   - `hibernate` switches low-frequency seasonal skills to manual-only (`disable-model-invocation: true` + `agents/openai.yaml`), cutting startup tokens to 0 without deleting files.
   - `ssot` compares directory fingerprints and refuses to merge diverged copies unless `--force-diverged` is passed after diffing.
5. **Frontier Refactoring Playbook + Atomic Backups + Hardened Verification**
   - `upgrade-plan` recommends exact sections to demote into `references/`. `backup` performs atomic copies excluding `.venv`, `node_modules`, `.git`, and `temp_*` directories.
   - `check --run-tests` verifies 0 broken symlinks, frontmatter, safe relative links, static script syntax (`py_compile` / `bash -n`), and runs bundled `unittest` / `npm test` in a scrubbed environment with `--timeout`.
   - `compare` generates a Before/After Markdown scorecard with `--anonymize` and `--share-card` for safe public sharing.

---

## Examples (100% Synthetic)

### 1. First 60 Seconds — Read-Only Scan

```text
# skill-diet Audit Report (Read-Only)
- Roots scanned: **4** | Unique skills: **38** | Physical copies: **51** (duplicates: **11**)
- Broken symlinks: **3** | Stray root entries: **2**
- Visible `description` chars: **8,420** (~2,105 est. tokens) | Total `SKILL.md` lines: **3,140** | Avg health: **74.2/100**
- Telemetry coverage: claude (124 files), codex (48 files), antigravity (19 files) | Uncovered roots: cursor
- 4-Quadrant triage: **Clean 10** · **Dedupe 11** · **Upgrade 5** · **Keep 12**
```

### 2. Core Thesis in Action — Context, Not Control

```diff
--- a/example-cli-wrapper/SKILL.md  (186 lines, 340-char description, health 48/100)
+++ b/example-cli-wrapper/SKILL.md  (38 lines, 128-char description, health 96/100)
@@ -1,4 +1,4 @@
 ---
 name: example-cli-wrapper
-description: Use this comprehensive skill whenever you need to run example-cli, format outputs, debug JSON errors, remember bash quoting rules, or follow 12 mandatory steps. Always read everything carefully.
+description: Run example-cli queries safely, handle non-obvious pagination flags, and verify output schemas. Use for example-cli tasks only.
 ---
-## Basic Bash & JSON Rules (110 lines removed — frontier models already know this)
-## NEVER do X / ALWAYS do Y (38 lines removed — rigid bans hurt edge-case judgment)
+## Commands & Non-Obvious Traps (kept — irreplaceable local signal)
+- Requires `--json --cursor` for >100 rows; default table output truncates silently.
+- Reads token from `EXAMPLE_CLI_TOKEN`; never echo secrets into logs.
+- Full schema examples: [references/schemas.md](references/schemas.md)
```

### 3. SSOT Consolidation Layout

```text
BEFORE (3 drifted physical copies):
  ~/.agents/skills/my-cli-tool/     (v2, edited yesterday)
  ~/.claude/skills/my-cli-tool/     (v1, stale copy)
  ~/.codex/skills/my-cli-tool/      (v1, stale copy)

AFTER (1 SSOT + symlinks):
  ~/.agents/skills/my-cli-tool/     (Single Source of Truth)
  ~/.claude/skills/my-cli-tool  -> ~/.agents/skills/my-cli-tool
  ~/.codex/skills/my-cli-tool   -> ~/.agents/skills/my-cli-tool
```

---

## Install

Requires **Python 3.10+** (zero third-party packages; code remains Python 3.9+ compatible). `npx skills` requires Node.js 18+; manual `git clone` needs no Node runtime at all.

### Option 1: Global install via `npx skills` (Recommended)

```bash
npx skills add siuserxiaowei/skill-diet -g
```

### Option 2: Manual `git clone` (Zero Node required)

```bash
git clone https://github.com/siuserxiaowei/skill-diet ~/.agents/skills/skill-diet
ln -s ~/.agents/skills/skill-diet ~/.claude/skills/skill-diet
ln -s ~/.agents/skills/skill-diet ~/.codex/skills/skill-diet
```

> **Zero Ambient Token Cost**: Ships with `disable-model-invocation: true` (honored by Claude Code and compatible clients) and `allow_implicit_invocation: false` in `agents/openai.yaml` (honored by Codex). Invoke explicitly via `/skill-diet` (or `$skill-diet` in Codex), or run the standalone CLI below.

---

## Unified CLI Usage (`scripts/skill_diet.py`)

> Every underlying module (`skill_audit.py`, `skill_smell.py`, `skill_clean.py`, `skill_verify.py`) can also be invoked directly. On Windows, replace `python3` with `python` (or `py -3`).

```bash
DIET="$HOME/.agents/skills/skill-diet/scripts/skill_diet.py"
ARCHIVE="$HOME/.skill-diet-archive/$(date +%Y%m%d)"
```

### 1. Read-Only Audit & Single-Skill Smell Score

```bash
# Multi-root read-only audit (JSON written with 0600 permissions)
python3 "$DIET" scan --days 30 --json "$ARCHIVE/scan-before.json"

# Score weak-model prompt smells (0-100) for one skill
python3 "$DIET" smell "$HOME/.agents/skills/my-core-skill"
```

### 2. Reversible Cleanup, Hibernation, SSOT & Config Pruning

```bash
# Preview with --dry-run, then run without --dry-run to quarantine (generates restore.py & restore.sh)
python3 "$DIET" clean --archive-dir "$ARCHIVE" --from-scan "$ARCHIVE/scan-before.json" \
  --broken --stray --names legacy-copywriter old-demo --dry-run

# Hibernate a low-frequency skill (0 startup tokens, keeps all files)
python3 "$DIET" hibernate --archive-dir "$ARCHIVE" --skill-dir "$HOME/.agents/skills/seasonal-runbook"

# Consolidate duplicates into ~/.agents/skills symlinks (preflights symlink capability; refuses diverged copies unless --force-diverged)
python3 "$DIET" ssot --ssot-root "$HOME/.agents/skills" --archive-dir "$ARCHIVE" --names my-cli-tool

# Prune dangling entries in skills.json / config.toml (opt-in --claude-settings; never touches omitted configs)
python3 "$DIET" prune-configs --archive-dir "$ARCHIVE"

# Roll back any quarantined or SSOT-deduped item (macOS / Linux / Windows)
python3 "$ARCHIVE/restore.py" --list
python3 "$ARCHIVE/restore.py" --name legacy-copywriter
python3 "$ARCHIVE/restore.py" --all
# On macOS / Linux you can also run: "$ARCHIVE/restore.sh" all

# Permanently reclaim archive space (requires MANIFEST.json sentinel + --yes; keeps pre-upgrade-backups & top-level .md/.txt)
python3 "$DIET" purge --archive-dir "$ARCHIVE" --yes
```

### 3. Upgrade Plan, Atomic Backup, Verification & Scorecard

```bash
# Inspect smells & section-by-section references/ demotion suggestions
python3 "$DIET" upgrade-plan --skill-dir "$HOME/.agents/skills/my-core-skill"

# Atomic pre-upgrade backup (skips .venv / node_modules / .git / temp_*; never clobbers prior snapshots)
python3 "$DIET" backup --backup-root "$ARCHIVE/pre-upgrade-backups" --skill-dir "$HOME/.agents/skills/my-core-skill"

# Post-upgrade verification (pass --root for deterministic scoping; checks 0 broken symlinks, frontmatter, links, py_compile/bash -n, scrubbed tests)
python3 "$DIET" check --root "$HOME/.agents/skills" --run-tests --timeout 60 --upgraded "$HOME/.agents/skills/my-core-skill"

# Rescan and generate Before/After scorecard (use --anonymize & --share-card for public sharing)
python3 "$DIET" scan --days 30 --json "$ARCHIVE/scan-after.json"
python3 "$DIET" compare --before "$ARCHIVE/scan-before.json" --after "$ARCHIVE/scan-after.json" \
  --out "$ARCHIVE/scorecard.md" --anonymize --share-card
```

---

## Sample Scorecard (Synthetic — Matches `compare` Output)

| Metric | Before | After | Change |
|---|---:|---:|---:|
| Unique Skills | 140 | **62** | **-55.7%** |
| Physical Skill Copies | 218 | **62** | **-71.6%** |
| Duplicate Skill Names | 46 | **0** | **-100.0%** |
| Broken Symlinks | 9 | **0** | **-100.0%** |
| Stray Root Entries | 4 | **0** | **-100.0%** |
| Visible Description Chars | 24,800 | **8,120** | **-67.3%** |
| Est. Visible Startup Tokens | 6,200 | **2,030** | **-67.3%** |
| Total SKILL.md Lines | 11,420 | **3,180** | **-72.2%** |
| Avg Health Score (0-100) | 61.4 | **91.8** | **+49.5%** |

- Quadrant shifts: Clean `58 → 0` · Dedupe `32 → 0` · Upgrade `8 → 0` · Keep `42 → 62`

---

## Deep-Dive References

- [Frontier-Model Upgrade Playbook (12 Smells & Contrastive Examples)](./references/upgrade-playbook.md)
- [Matched-Control A/B Test Protocol](./references/ab-bare-test.md)
- [12-Root Precedence, Telemetry Coverage Matrix & Traps](./references/multi-agent-roots.md)

---

## Cross-Platform & Safety Boundaries

- **Cross-Platform**: Auditing, hibernation, backups, verification, and `restore.py` work natively on macOS, Linux, and Windows (continuously tested in CI across Linux Python 3.10–3.13 + macOS + Windows; code remains Python 3.9+ compatible; `tomllib` validation activates automatically on Python 3.11+). Symlink creation for `ssot` on Windows requires Developer Mode or Administrator privileges (preflighted safely before moving any files).
- **Privacy & Least Privilege**: Archive directories are created `0700`, audit JSON & manifests `0600`, and common secret patterns are redacted. Avoid sharing raw `scan-*.json` files; use `compare --anonymize --share-card` when posting results publicly.
- **Hard Boundaries**: Never touches `~/.claude.json`, `.env`, credentials, plugin directories, or project-local skills unless passed explicitly via `--root`. Refuses to self-quarantine (`skill-diet`) and skips runtime dirs (`codex-primary-runtime`, `.system`).
- **Note on `--run-tests`**: Only run `check --run-tests` on skills you trust; tests execute in a scrubbed environment with an enforced timeout.

## Tests

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

## License

[MIT](./LICENSE)
