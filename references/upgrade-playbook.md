# Frontier-Model Skill Upgrade Playbook (Context, Not Control)

Older skills had to micromanage weak models with step-by-step tutorials and shouting bans. On frontier models, that prompt bloat burns startup tokens, causes cross-skill collisions, and caps reasoning and taste.

## 12 Weak-Model Smells to Cut vs. Signal to Keep

| Cut (Weak-Model Bloat) | Keep (Irreplaceable Signal) |
|---|---|
| ALL-CAPS yelling & threats (`CRITICAL: NEVER EVER...`) | Calm invariants + *why* (reserve hard bans for security/data-loss boundaries) |
| Contextless bans without failure modes | Honest preferences + concrete trap (`Prefer X; Y fails on iOS QuickTime`) |
| Generic tutorials the model already knows (`ffmpeg`, git, React basics) | Local CLI flags, private endpoints, environment quirks, compatibility traps |
| Marketing pitches or body-only triggers (`## When to Use` buried in body) | Concise `≤160`-char frontmatter `description` (`≤90` CJK chars): what + when + `not for` |
| Persona & CoT theater (`You are a 10x expert`, `Think step by step`) | Objective task constraints and domain context |
| Prose duplicating a bundled script's logic | Exact invocation command for `scripts/` with low-freedom flags |
| Giant inline examples, word lists, or 15-row templates in `SKILL.md` | One-level `references/*.md` links with clear conditional load cues (`Read X when Y`) |
| Internal contradictions or fights with global `CLAUDE.md`/`AGENTS.md` | Single coherent decision order aligned with user defaults |
| Always-on loading for rare/destructive runbooks | `disable-model-invocation: true` + `agents/openai.yaml` (`allow_implicit_invocation: false`) via `hibernate` |
| Hardcoded personal home paths or single-client paths (`~/.claude/skills/...`) | Portable paths or `$SKILL_DIR` relative references |
| Stale model names or broken relative links | Verified links + current runtime capabilities |
| Missing exit criteria (never states how to prove done) | Deterministic verification command, schema check, or test suite |

### Contrastive Micro-Example

- **Weak-model rule**: `CRITICAL: NEVER use black backgrounds. ALWAYS output exactly 7 sections. You MUST run step 1 before step 2.`
- **Frontier-model context**: `Prefer light or soft-tinted surfaces unless dark contrast is explicitly requested. Run scripts/validate.py before delivering output.`

## Target Shape & Safe Refactor Sequence

1. **Line calibration**: aim for **30–60 lines** on focused skills (up to ~100 lines for multi-mode CLI/safety skills). Signal density beats blind compression.
2. **Pre-edit safety sequence**:
   - If the skill is a pure prompt with unclear value, run [ab-bare-test.md](ab-bare-test.md) first.
   - Check if the target is a symlink or live git repo before editing so you do not dirty an external checkout unexpectedly.
   - Read any bundled `tests/` **before** editing so contract keywords or assertions stay green.
   - Run `skill_diet.py upgrade-plan --skill-dir <path>` and `skill_diet.py backup --backup-root <dir> --skill-dir <path>`.
   - Refactor `SKILL.md`, move large sections into `references/`, then run `skill_diet.py check --run-tests --upgraded <path>`.
