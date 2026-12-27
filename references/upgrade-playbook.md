# Frontier-Model Skill Upgrade Playbook (Context, Not Control)

When models were weaker, skills had to micromanage every step, teach standard CLI syntax, and pile up rigid "NEVER do X" rules. On modern frontier models, those bloated prompts backfire: they waste startup context, fight each other, and cap model judgment and taste.

## What to Cut vs. What to Keep

| Cut (Weak-Model Micromanagement) | Keep (Irreplaceable Signal) |
|---|---|
| Generic tutorials the model already knows (e.g., basic `ffmpeg`, React, git, or writing tips) | Local CLI commands, exact flags, private endpoints, and non-obvious compatibility traps |
| Rigid universal bans ("Never use black", "Always write 5 bullets") | Honest context & preferences ("Usually avoid pure black backgrounds unless contrast requires it") |
| Verbose multi-paragraph "When to use" lists duplicating the description | Sharp boundary statement ("Use for X; not for Y") |
| Giant inline examples, word lists, and 18-section templates inside `SKILL.md` | Move bulky references into `references/*.md` and link them on demand |
| Bloated `description` fields (300–900 chars) | Crisp ≤160-char trigger description (what it does + when to invoke) |

## Target Shape for Upgraded Skills

1. **Frontmatter**: `name` matching directory name; `description` ≤ 160 characters (English or Chinese), concrete and unambiguous.
2. **Body length**: aim for **30–60 lines** in `SKILL.md`.
3. **Preserve deterministic assets**: never drop or break `scripts/`, `references/`, `assets/`, `tests/`, or safety guardrails.
4. **Fix path rot**: check every hardcoded path in `SKILL.md` (especially after consolidating into `~/.agents/skills/<name>` or fixing wrong-case paths like `~/.Codex/`).
5. **Verify before declaring done**:
   - Check every relative link in `SKILL.md` resolves to a real file.
   - Run `skill_verify.py check --run-tests --upgraded <dir>` to ensure existing unit tests or CLI `--help` still pass.
   - Check if any unit test asserts specific keywords in `SKILL.md`; keep those contract keywords intact naturally.
