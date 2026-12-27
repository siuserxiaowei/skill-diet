# Multi-Agent Global Skill Roots & Configs

Many AI coding tools install skills into their own directories, causing silent physical duplication and drift across clients.

## Default Global Roots Scanned by `skill-diet`

| Client | Global Directory | Notes |
|---|---|---|
| Shared / SSOT | `~/.agents/skills` | Recommended Single Source of Truth (SSOT) for cross-agent skills |
| Claude Code | `~/.claude/skills` (or `$CLAUDE_CONFIG_DIR/skills`) | Supports `disable-model-invocation: true` in frontmatter |
| Codex | `~/.codex/skills` (or `$CODEX_HOME/skills`) | Disabled skills tracked via `[[skills.config]]` in `config.toml` |
| Antigravity (CLI) | `~/.gemini/skills` | Loaded by CLI; **not** governed by `~/.gemini/config/skills.json` exclude list |
| Antigravity (Global) | `~/.gemini/config/skills` | Governed by `~/.gemini/config/skills.json` (`exclude` array) |
| Cursor | `~/.cursor/skills` | Global user skills |
| OpenClaw | `~/.openclaw/skills` | Global user skills |

## Recommended Layout (SSOT)

1. Store the single real directory of every shared skill in `~/.agents/skills/<name>`.
2. Symlink from client-specific directories (`~/.claude/skills/<name>`, `~/.codex/skills/<name>`, etc.) only for clients that need it.
3. Keep `skill-diet` itself with `disable-model-invocation: true` and `allow_implicit_invocation: false` so it costs **0 startup tokens** until explicitly invoked.
4. After deleting or archiving skills, run `skill_clean.py prune-configs` to remove dangling entries from `~/.gemini/config/skills.json` and `config.toml`.
