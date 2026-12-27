# Matched-Control A/B Test (Keep vs. Cut Ambiguous Prompt Skills)

Use this 2-minute check when a pure-prompt skill feels redundant on a modern frontier model. **Skip** this test for deterministic CLI, API, or private-data tool wrappers—those provide capabilities a bare model cannot guess.

## Control Design (Avoid Confounds)

Do **not** compare `claude --bare` (which strips `CLAUDE.md`, MCPs, hooks, and *all* skills) against a full normal session—otherwise `CLAUDE.md` or an MCP can create a false "Keep" verdict.

Pick one clean matched setup on the **exact same model and reasoning effort**:
- **Matched bare (Claude Code)**: Run both A and B inside `claude --bare`; attach **only** the target `SKILL.md` to Run B.
- **Matched normal (any client)**: Run both A and B in fresh normal sessions, with **only** the target skill disabled/excluded in Run A (avoid telling the model "ignore skill X" in the prompt, which leaves its description in context and contaminates recall).

## Procedure

1. Choose **2–3 realistic prompts** (1 typical task + 1–2 edge cases where the skill claims to prevent mistakes).
2. Run each prompt in Run A (without skill) and Run B (with skill).
3. *(Optional real blinding)* Strip tool headers/timestamps, label outputs `Output 1` / `Output 2` in random order, and judge before revealing labels.
4. Score on 4 axes:
   - **Accuracy & error prevention**: Did B prevent a real mistake A made?
   - **Quality & taste**: Is B genuinely sharper, or stiffer/wordier?
   - **Instruction friction**: Did B fight your intent or trigger unnecessary boilerplate?
   - **Cost & latency**: Was any tiny gain worth the extra startup/context overhead?

## Decision Rule

- **Run A ≥ Run B** → **Quarantine / Delete**. The frontier model has outgrown it.
- **Run B wins only on 1–2 specific traps or checks** → **Upgrade** via [upgrade-playbook.md](upgrade-playbook.md): delete everything else and keep only those winning checks.
- **Run B wins consistently on rare tasks** → **Hibernate** (`skill_diet.py hibernate`) so it costs 0 startup tokens until manually invoked, and trim `description` to `≤160` chars.
