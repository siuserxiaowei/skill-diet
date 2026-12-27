# 2-Minute Bare-Model A/B Blind Test

When you are unsure whether a pure-prompt skill actually helps a modern frontier model—or is just a "placebo" prompt restricting quality—run a fast A/B check on one real task.

## Steps

1. Pick one real recent prompt you actually care about (e.g., writing an outline, designing a landing page, reviewing code, polishing copy).
2. **Run A (Bare / No Skill)**:
   - Claude Code: start with `claude --bare` (skips all Skills, Hooks, MCPs, and `CLAUDE.md`), or temporarily disable the skill in a fresh session.
   - Codex / Antigravity / Cursor: open a fresh session and explicitly ask it to complete the task directly without reading that skill.
3. **Run B (With Skill)**:
   - Open a fresh session and run the exact same prompt with the target skill active.
4. **Judge blindly on 3 criteria**:
   - Did the skill produce noticeably better accuracy, voice, or taste?
   - Did the skill avoid an error that Run A actually made?
   - Or did Run B feel stiffer, wordier, or slower for zero real gain?

## Decision Rule

- **Run A ≥ Run B** → **Archive / Delete** the skill. The base model has outgrown it.
- **Run B wins on a few specific facts/checks** → **Upgrade** the skill: strip everything else down to just those winning facts, scripts, or verification gates.
- **Run B wins because it wraps real tools/data** → **Keep** (and trim its description if >220 chars).
