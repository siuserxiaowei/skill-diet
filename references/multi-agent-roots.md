# Multi-Agent Global Skill Roots, Telemetry & Shadowing Rules

Modern AI coding workflows often span multiple clients, leaving duplicated directories, shadowed skills, and dangling config entries.

## Default Global Roots & Telemetry Coverage

| Client | Global Directory | Usage Logs Scanned? | Suppression / Notes |
|---|---|---|---|
| Shared SSOT | `~/.agents/skills` | Via client logs | Recommended Single Source of Truth (SSOT) for shared skills |
| Claude Code | `~/.claude/skills` (or `$CLAUDE_CONFIG_DIR/skills`) | Yes (`*.jsonl`) | `disable-model-invocation: true` in `SKILL.md`; `skillOverrides` in `settings.json` |
| Codex | `~/.codex/skills` + `$CODEX_HOME/skills` | Yes (`.jsonl` & `.jsonl.zst`) | `policy.allow_implicit_invocation: false` in `agents/openai.yaml`; `[[skills.config]]` in `config.toml` |
| Antigravity (CLI) | `~/.gemini/skills`, `~/.gemini/antigravity-cli/skills` | Yes (`transcript.jsonl`) | Overrides `~/.agents/skills` and **bypasses** `skills.json` `exclude` |
| Antigravity (Global) | `~/.gemini/config/skills` | Yes (`transcript.jsonl`) | Governed by `~/.gemini/config/skills.json` (`exclude` array) |
| Cursor | `~/.cursor/skills` | **No** (manual verify) | Global user skills |
| OpenClaw | `~/.openclaw/skills` | **No** (manual verify) | External symlinks may require `allowSymlinkTargets` |
| Windsurf / Roo / OpenCode / Cline | `~/.codeium/windsurf/skills`, `~/.roo/skills`, `~/.config/opencode/skills`, `~/.cline/skills` | **No** (manual verify) | Discovered automatically when present |

## Default Exclusions & Key Operational Traps

1. **Automatically skipped**: hidden dotfiles, `codex-primary-runtime`, `.system`, plugin directories, and project-local skills (unless passed via `--root`).
2. **Telemetry blind spots**: Clients marked **No** above always show `usage_known: false`. Never auto-delete their skills solely from a `0 calls` count; likewise check `truncated` / `.zst` warnings on scanned clients.
3. **Antigravity CLI bypass**: A skill placed in `~/.gemini/skills` loads in CLI sessions even if listed in `~/.gemini/config/skills.json` `exclude`. Move/quarantine it out of `~/.gemini/skills` to disable it.
4. **SSOT divergence safety**: `skill_diet.py ssot` compares tree fingerprints before consolidating and refuses diverged copies unless `--force-diverged` is passed after diffing. Default `--strategy newest` promotes the copy with the newest authored file mtime.
5. **Config pruning isolation**: Passing any explicit config path (`--skills-json`, `--codex-config`, `--claude-settings`) to `prune-configs` scopes the operation strictly to the specified file(s) and never touches other default host configs.
6. **Zero ambient tokens for manual skills**: Set `disable-model-invocation: true` in `SKILL.md` frontmatter **and** `policy.allow_implicit_invocation: false` in `agents/openai.yaml` (automated via `skill_diet.py hibernate`).
