import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import skill_audit  # noqa: E402
import skill_clean  # noqa: E402
import skill_diet  # noqa: E402
import skill_smell  # noqa: E402
import skill_verify  # noqa: E402


def make_skill(
    root: pathlib.Path,
    name: str,
    description: str,
    body_lines: int = 20,
    with_script: bool = False,
    with_test: bool = False,
    age_days: int = 30,
    extra_body: str = "",
    disable_model_invocation: bool = False,
) -> pathlib.Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f"Line {i}" for i in range(body_lines))
    dmi_line = "disable-model-invocation: true\n" if disable_model_invocation else ""
    content = (
        f"---\nname: {name}\ndescription: {description}\n{dmi_line}---\n\n"
        f"# {name}\n\n{body}\n{extra_body}\n"
    )
    sm = d / "SKILL.md"
    sm.write_text(content, encoding="utf-8")

    old_ts = time.time() - age_days * 86400
    os.utime(sm, (old_ts, old_ts))

    if with_script:
        sd = d / "scripts"
        sd.mkdir(exist_ok=True)
        sc = sd / "run.py"
        sc.write_text("print('ok')\n", encoding="utf-8")
        os.utime(sc, (old_ts, old_ts))

    if with_test:
        td = d / "tests"
        td.mkdir(exist_ok=True)
        tf = td / "test_basic.py"
        tf.write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
            encoding="utf-8",
        )
        os.utime(tf, (old_ts, old_ts))

    return d


def symlink_or_skip(test_case: unittest.TestCase, target: str, link_path: pathlib.Path) -> None:
    try:
        os.symlink(target, str(link_path))
    except OSError as exc:
        test_case.skipTest(f"Symlink creation unavailable on this platform: {exc}")


class SkillDietTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root_agents = self.base / "agents" / "skills"
        self.root_claude = self.base / "claude" / "skills"
        self.root_codex = self.base / "codex" / "skills"
        self.root_cursor = self.base / "cursor" / "skills"
        for r in (self.root_agents, self.root_claude, self.root_codex, self.root_cursor):
            r.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_01_audit_four_quadrants_and_uncovered_client_protection(self) -> None:
        # 1. Clean candidate (covered root, 0 calls, pure prompt, old)
        make_skill(self.root_claude, "legacy-copywriter", "Old weak-model writing prompt.", body_lines=80, age_days=40)
        # 2. Uncovered client pure prompt: MUST NOT be auto-classified as Clean when logs don't cover cursor
        make_skill(self.root_cursor, "cursor-only-guide", "Cursor workflow guide.", body_lines=30, age_days=40)
        # 3. Dedupe candidate: scripted skill with 2 physical copies
        make_skill(self.root_agents, "my-cli-tool", "Run local CLI safely.", body_lines=30, with_script=True, age_days=20)
        make_skill(self.root_claude, "my-cli-tool", "Run local CLI safely.", body_lines=30, with_script=True, age_days=25)
        # 4. Upgrade candidate: scripted skill with bloated SKILL.md + long desc + stale link
        long_desc = "Detailed verbose description " * 12
        make_skill(
            self.root_agents,
            "bloated-guide",
            long_desc,
            body_lines=160,
            with_script=True,
            age_days=20,
            extra_body="See [missing](references/does-not-exist.md).",
        )
        # 5. Keep candidate: lean scripted skill & brand new pure prompt
        make_skill(self.root_claude, "lean-tool", "Compact tool wrapper.", body_lines=25, with_script=True, age_days=20)
        make_skill(self.root_claude, "brand-new-prompt", "Freshly installed skill.", body_lines=20, age_days=1)
        # 6. Stray file
        (self.root_claude / "LICENSE").write_text("MIT", encoding="utf-8")

        # Provide synthetic claude log so telemetry is active for claude (covered) while cursor remains uncovered
        fake_home = self.base / "fake_home"
        claude_proj = fake_home / ".claude" / "projects" / "demo"
        claude_proj.mkdir(parents=True)
        (claude_proj / "sess.jsonl").write_text(
            json.dumps({
                "type": "assistant",
                "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "lean-tool"}}]},
            }) + "\n",
            encoding="utf-8",
        )

        report = skill_audit.run_audit(
            roots=[
                ("agents", self.root_agents),
                ("claude", self.root_claude),
                ("codex", self.root_codex),
                ("cursor", self.root_cursor),
            ],
            days=30,
            grace_days=7,
            scan_logs=True,
            home=fake_home,
        )

        self.assertEqual(report["summary"]["stray_entries"], 1)
        self.assertEqual(report["summary"]["duplicate_skill_names"], 1)
        self.assertIn("legacy-copywriter", report["quadrants"]["clean"])
        self.assertIn("cursor-only-guide", report["quadrants"]["keep"])
        self.assertIn("my-cli-tool", report["quadrants"]["dedupe"])
        self.assertIn("bloated-guide", report["quadrants"]["upgrade"])
        self.assertIn("lean-tool", report["quadrants"]["keep"])
        self.assertIn("brand-new-prompt", report["quadrants"]["keep"])

        cursor_skill = next(s for s in report["skills"] if s["name"] == "cursor-only-guide")
        self.assertFalse(cursor_skill["usage_known"])
        bloated = next(s for s in report["skills"] if s["name"] == "bloated-guide")
        self.assertIn("references/does-not-exist.md", bloated["stale_refs"])
        lean = next(s for s in report["skills"] if s["name"] == "lean-tool")
        self.assertEqual(lean["usage_calls"], 1)

    def test_02_smell_scorer_code_masking_and_safety_exemption(self) -> None:
        # Bloated weak-model prompt with persona, rigid bans, and step-by-step tutorial
        bad_body = (
            "You are a world-class senior expert architect.\n"
            "Think step by step and take a deep breath.\n"
            "ALWAYS use 2 spaces.\nNEVER use tabs.\nNEVER write short variable names.\n"
            "ALWAYS add comments.\nNEVER skip docstrings.\nNEVER forget semicolons.\n"
            "Strictly forbidden to improvise.\n"
            "## Step 1: Open terminal\n## Step 2: Run git status\n## Step 3: Commit\n"
            "## Step 4: Push\n## Step 5: Open PR\n## Step 6: Merge\n"
        )
        bad_dir = make_skill(self.root_agents, "weak-prompt", "Verbose " * 40, body_lines=140, extra_body=bad_body)
        bad_raw = (bad_dir / "SKILL.md").read_text(encoding="utf-8")
        bad_fm = skill_audit.parse_frontmatter(bad_raw)
        bad_res = skill_smell.analyze_skill(bad_dir, bad_raw, bad_fm)
        self.assertLess(bad_res["health_score"], 70)
        codes = {s["code"] for s in bad_res["smells"]}
        self.assertTrue(codes & {"weak_model_scaffolding", "rigid_absolute_bans", "bloated_body"})

        # Clean skill whose ONLY "NEVER" lines are real security guardrails or inside fenced code blocks
        safe_body = (
            "## Safety Guardrails\n"
            "- NEVER echo API keys, credentials, or tokens to stdout.\n"
            "- NEVER delete user files without explicit confirmation.\n"
            "```markdown\n"
            "You are a world-class guru. NEVER use tabs. ALWAYS obey.\n"
            "```\n"
        )
        good_dir = make_skill(self.root_agents, "clean-tool", "Run verified local check safely.", body_lines=15, extra_body=safe_body)
        good_raw = (good_dir / "SKILL.md").read_text(encoding="utf-8")
        good_fm = skill_audit.parse_frontmatter(good_raw)
        good_res = skill_smell.analyze_skill(good_dir, good_raw, good_fm)
        self.assertGreaterEqual(good_res["health_score"], 90)
        self.assertEqual(good_res["smells"], [])

    def test_03_bilingual_semantic_overlap_and_suite_suppression(self) -> None:
        skills = [
            {
                "folder_name": "pdf-extractor-a",
                "description": "Extract tables, metadata, and text from PDF documents and convert invoices to CSV.",
                "headings": ["PDF Tables", "Invoice CSV"],
            },
            {
                "folder_name": "pdf-extractor-b",
                "description": "Extract tables, text, and metadata from PDF files and export invoice rows to CSV.",
                "headings": ["PDF Tables", "Invoice CSV"],
            },
            # Suite siblings sharing prefix (>=3 members) with distinct sub-actions should be suppressed
            {
                "folder_name": "acme-deploy",
                "description": "Deploy acme releases to Kubernetes clusters.",
                "headings": ["Acme Deploy"],
            },
            {
                "folder_name": "acme-rollback",
                "description": "Revert acme production traffic to the previous snapshot.",
                "headings": ["Acme Rollback"],
            },
            {
                "folder_name": "acme-logs",
                "description": "Stream acme diagnostic traces and metric alerts.",
                "headings": ["Acme Logs"],
            },
            # Chinese overlap pair
            {
                "folder_name": "zh-poster-1",
                "description": "生成小红书封面图、公众号头图与社媒海报排版配色方案。",
                "headings": ["封面图排版"],
            },
            {
                "folder_name": "zh-poster-2",
                "description": "制作小红书封面图、公众号头图和社媒海报视觉排版。",
                "headings": ["海报排版"],
            },
        ]
        overlaps, _clusters = skill_audit.detect_semantic_overlaps(skills, threshold=0.28)
        pairs = {tuple(sorted((o["a"], o["b"]))) for o in overlaps}
        self.assertIn(("pdf-extractor-a", "pdf-extractor-b"), pairs)
        self.assertIn(("zh-poster-1", "zh-poster-2"), pairs)
        self.assertNotIn(("acme-deploy", "acme-rollback"), pairs)

    def test_04_strict_frontmatter_parser_edge_cases(self) -> None:
        # BOM + folded multiline + quoted colon + inline comment
        good = (
            "\ufeff---\n"
            "name: \"demo-skill\" # trailing comment\n"
            "description: >-\n"
            "  First line with: colon\n"
            "  and second line.\n"
            "disable-model-invocation: true\n"
            "---\n# Body\n"
        )
        fm = skill_audit.parse_frontmatter(good)
        self.assertTrue(fm["valid"], fm["frontmatter_errors"])
        self.assertEqual(fm["name"], "demo-skill")
        self.assertIn("First line with: colon and second line.", fm["description"])
        self.assertTrue(fm["disable_model_invocation"])

        # Duplicate key & unterminated quote must fail cleanly
        bad = "---\nname: dup\nname: dup2\ndescription: \"unterminated\n---\n"
        fm_bad = skill_audit.parse_frontmatter(bad)
        self.assertFalse(fm_bad["valid"])
        self.assertTrue(any("duplicate key" in e for e in fm_bad["frontmatter_errors"]))

    def test_05_structured_log_parser_env_isolation_and_zst(self) -> None:
        fake_home = self.base / "log_home"
        # Claude structured tool_use
        c_dir = fake_home / ".claude" / "projects" / "p1"
        c_dir.mkdir(parents=True)
        (c_dir / "c.jsonl").write_text(
            json.dumps({
                "type": "assistant",
                "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "alpha-skill"}}]},
            }) + "\n"
            + json.dumps({
                "type": "assistant",
                "message": {"content": [{"type": "text", "text": "just mentioning beta-skill in prose"}]},
            }) + "\n",
            encoding="utf-8",
        )
        # Codex structured function_call with path
        x_dir = fake_home / ".codex" / "sessions" / "2026"
        x_dir.mkdir(parents=True)
        (x_dir / "x.jsonl").write_text(
            json.dumps({"type": "function_call", "arguments": "{\"path\": \"~/.codex/skills/gamma-skill/SKILL.md\"}"}) + "\n",
            encoding="utf-8",
        )
        # Antigravity CommandLine structured invocation
        a_dir = fake_home / ".gemini" / "antigravity-cli" / "brain" / "conv1" / ".system_generated" / "logs"
        a_dir.mkdir(parents=True)
        (a_dir / "transcript.jsonl").write_text(
            json.dumps({"CommandLine": "python3 ~/.agents/skills/delta-skill/scripts/run.py"}) + "\n",
            encoding="utf-8",
        )

        # Ensure env vars don't leak into home-isolated scan
        old_claude = os.environ.get("CLAUDE_CONFIG_DIR")
        old_codex = os.environ.get("CODEX_HOME")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.base / "nonexistent-claude")
        os.environ["CODEX_HOME"] = str(self.base / "nonexistent-codex")
        try:
            usage = skill_audit.scan_usage_logs(days=30, home=fake_home)
        finally:
            if old_claude is None:
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old_claude
            if old_codex is None:
                os.environ.pop("CODEX_HOME", None)
            else:
                os.environ["CODEX_HOME"] = old_codex

        self.assertEqual(usage["usage"]["alpha-skill"]["claude"], 1)
        self.assertNotIn("beta-skill", usage["usage"])
        self.assertEqual(usage["usage"]["gamma-skill"]["codex"], 1)
        self.assertEqual(usage["usage"]["delta-skill"]["antigravity"], 1)

    def test_06_circular_symlink_dos_and_escape_guard(self) -> None:
        # Circular symlink pair A -> B -> A must not crash audit or verify
        a = self.root_codex / "loop-a"
        b = self.root_codex / "loop-b"
        symlink_or_skip(self, str(b), a)
        symlink_or_skip(self, str(a), b)

        # Skill whose SKILL.md is a symlink escaping outside skill root
        outside = self.base / "outside-secret.md"
        outside.write_text("---\nname: esc\ndescription: escaped\n---\n", encoding="utf-8")
        esc_dir = self.root_agents / "escape-skill"
        esc_dir.mkdir()
        symlink_or_skip(self, str(outside), esc_dir / "SKILL.md")

        report = skill_audit.run_audit(
            roots=[("agents", self.root_agents), ("codex", self.root_codex)],
            scan_logs=False,
        )
        self.assertEqual(report["summary"]["broken_links"], 2)
        esc = next(s for s in report["skills"] if s["name"] == "escape-skill")
        self.assertTrue(esc["skill_md_escapes_root"])

    def test_07_quarantine_restore_metachar_injection_and_self_protection(self) -> None:
        make_skill(self.root_agents, "old-prompt", "Unused prompt.", age_days=40)
        make_skill(self.root_agents, "skill-diet", "Self skill.", age_days=40)
        symlink_or_skip(self, "/nonexistent/x", self.root_codex / "broken-x")

        # Hostile archive path containing spaces and shell command substitution $(...)
        pwn_marker = self.base / "pwned.txt"
        archive_name = "archive $(touch pwned.txt) dir" if os.name == "nt" else f"archive $(touch {pwn_marker}) dir"
        archive = self.base / archive_name

        res = skill_clean.quarantine_paths(
            archive,
            [self.root_agents / "old-prompt", self.root_agents / "skill-diet", self.root_codex / "broken-x"],
            bucket="clean",
            reason="unit test",
        )
        self.assertEqual(res["moved"], 1)
        self.assertEqual(res["unlinked"], 1)
        self.assertEqual(len(res["skipped"]), 1)
        self.assertTrue((self.root_agents / "skill-diet").exists())
        self.assertFalse((self.root_agents / "old-prompt").exists())
        self.assertTrue((archive / "restore.py").exists())
        self.assertTrue((archive / "restore.sh").exists())

        # Cross-platform restore via restore.py (--dry-run first, then real)
        dry = subprocess.run([sys.executable, str(archive / "restore.py"), "--all", "--dry-run"], capture_output=True, text=True)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertFalse((self.root_agents / "old-prompt").exists())

        if os.name != "nt" and shutil.which("bash"):
            proc = subprocess.run([str(archive / "restore.sh"), "all"], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        else:
            proc = subprocess.run([sys.executable, str(archive / "restore.py"), "--all"], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)

        # Injection MUST NOT have executed
        self.assertFalse(pwn_marker.exists(), "Shell command injection occurred via archive path!")
        self.assertTrue((self.root_agents / "old-prompt" / "SKILL.md").exists())
        self.assertTrue((self.root_codex / "broken-x").is_symlink())

    def test_08_ssot_divergence_guard_and_full_rollback(self) -> None:
        # Two copies with DIFFERENT content
        make_skill(self.root_agents, "shared-tool", "Version A.", body_lines=20, with_script=True, age_days=10)
        make_skill(self.root_claude, "shared-tool", "Version B diverged.", body_lines=25, with_script=True, age_days=5)
        archive = self.base / "archive-ssot"

        # Without --force-diverged, ssot MUST refuse and leave both copies intact
        rc_refuse = skill_clean.main([
            "ssot",
            "--ssot-root", str(self.root_agents),
            "--archive-dir", str(archive),
            "--root", str(self.root_agents),
            "--root", str(self.root_claude),
            "--names", "shared-tool",
        ])
        self.assertEqual(rc_refuse, 2)
        self.assertFalse((self.root_claude / "shared-tool").is_symlink())

        # With --force-diverged and strategy=newest (claude is newer: 5d vs 10d)
        # Skip if platform forbids symlinks
        try:
            probe = self.base / "_sym_probe"
            os.symlink(str(self.root_agents), str(probe))
            probe.unlink()
        except OSError as exc:
            self.skipTest(f"Symlink unavailable: {exc}")

        rc_ok = skill_clean.main([
            "ssot",
            "--ssot-root", str(self.root_agents),
            "--archive-dir", str(archive),
            "--root", str(self.root_agents),
            "--root", str(self.root_claude),
            "--names", "shared-tool",
            "--strategy", "newest",
            "--force-diverged",
        ])
        self.assertEqual(rc_ok, 0)
        self.assertTrue((self.root_claude / "shared-tool").is_symlink())
        self.assertEqual((self.root_claude / "shared-tool").resolve(), (self.root_agents / "shared-tool").resolve())
        self.assertIn("Version B diverged.", (self.root_agents / "shared-tool" / "SKILL.md").read_text(encoding="utf-8"))

        # Full SSOT rollback via restore.py MUST restore BOTH original physical copies!
        rc_rb = skill_clean.main(["restore", "--archive-dir", str(archive), "--all"])
        self.assertEqual(rc_rb, 0)
        self.assertFalse((self.root_claude / "shared-tool").is_symlink())
        self.assertIn("Version A.", (self.root_agents / "shared-tool" / "SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("Version B diverged.", (self.root_claude / "shared-tool" / "SKILL.md").read_text(encoding="utf-8"))

    def test_09_hibernate_idempotency(self) -> None:
        sk = make_skill(self.root_agents, "seasonal-tax", "Quarterly tax helper.", body_lines=20)
        archive = self.base / "archive-hib"

        # Dry-run should not modify anything
        rc_dry = skill_clean.main(["hibernate", "--archive-dir", str(archive), "--skill-dir", str(sk), "--dry-run"])
        self.assertEqual(rc_dry, 0)
        self.assertFalse((sk / "agents" / "openai.yaml").exists())

        # Apply hibernate
        rc1 = skill_clean.main(["hibernate", "--archive-dir", str(archive), "--skill-dir", str(sk)])
        self.assertEqual(rc1, 0)
        fm = skill_audit.parse_frontmatter((sk / "SKILL.md").read_text(encoding="utf-8"))
        self.assertTrue(fm["valid"])
        self.assertTrue(fm["disable_model_invocation"])
        oy = (sk / "agents" / "openai.yaml").read_text(encoding="utf-8")
        self.assertIn("allow_implicit_invocation: false", oy)

        # Idempotent second run
        before_md = (sk / "SKILL.md").read_text(encoding="utf-8")
        rc2 = skill_clean.main(["hibernate", "--archive-dir", str(archive), "--skill-dir", str(sk)])
        self.assertEqual(rc2, 0)
        self.assertEqual((sk / "SKILL.md").read_text(encoding="utf-8"), before_md)

    def test_10_prune_configs_explicit_isolation_stateful_toml_and_claude_settings(self) -> None:
        make_skill(self.root_agents, "live-tool", "Live tool.", with_script=True)
        archive = self.base / "archive-prune"

        # Stateful TOML: single quotes, extra keys, comments, CRLF, reversed key order
        codex_toml = self.base / "config.toml"
        live_md = (self.root_agents / "live-tool" / "SKILL.md").as_posix()
        dead_md = (self.root_codex / "deleted-skill" / "SKILL.md").as_posix()
        codex_toml.write_bytes(
            (
                'model = "demo"\r\n\r\n'
                f"[[skills.config]] # keep live\r\nenabled = false\r\npath = '{live_md}'\r\n\r\n"
                f'[[skills.config]] # remove dead\r\npath = "{dead_md}"\r\nenabled = false\r\nnote = "old"\r\n'
            ).encode("utf-8")
        )

        # Claude opt-in settings.json
        claude_settings = self.base / "settings.json"
        claude_settings.write_text(
            json.dumps({"theme": "dark", "skillOverrides": {"live-tool": {"enabled": True}, "ghost-skill": {"enabled": False}}}),
            encoding="utf-8",
        )

        # Passing ONLY --codex-config & --claude-settings (omitting --skills-json) MUST NOT touch real ~/.gemini/config/skills.json
        rc = skill_clean.main([
            "prune-configs",
            "--archive-dir", str(archive),
            "--root", str(self.root_agents),
            "--codex-config", str(codex_toml),
            "--claude-settings", str(claude_settings),
        ])
        self.assertEqual(rc, 0)
        new_toml = codex_toml.read_text(encoding="utf-8")
        self.assertIn(live_md, new_toml)
        self.assertNotIn("deleted-skill", new_toml)
        new_claude = json.loads(claude_settings.read_text(encoding="utf-8"))
        self.assertEqual(list(new_claude["skillOverrides"].keys()), ["live-tool"])
        self.assertEqual(new_claude["theme"], "dark")
        self.assertFalse((archive / "pre-upgrade-backups" / "skills.json.bak").exists())

    def test_11_purge_sentinel_and_backup_preservation(self) -> None:
        # Random directory WITHOUT MANIFEST.json MUST be refused even with --yes
        random_dir = self.base / "not-an-archive"
        random_dir.mkdir()
        (random_dir / "precious.txt").write_text("do not delete", encoding="utf-8")
        self.assertEqual(skill_clean.main(["purge", "--archive-dir", str(random_dir), "--yes"]), 2)
        self.assertTrue((random_dir / "precious.txt").exists())

        # Valid archive requires --yes and preserves pre-upgrade-backups & top-level .md
        make_skill(self.root_agents, "throwaway", "Throwaway.", age_days=40)
        archive = self.base / "valid-archive"
        skill_clean.quarantine_paths(archive, [self.root_agents / "throwaway"], bucket="clean", reason="test")
        (archive / "pre-upgrade-backups").mkdir(exist_ok=True)
        (archive / "pre-upgrade-backups" / "keep.txt").write_text("safe", encoding="utf-8")
        (archive / "scorecard.md").write_text("# Report\n", encoding="utf-8")

        self.assertEqual(skill_clean.main(["purge", "--archive-dir", str(archive)]), 2)
        self.assertEqual(skill_clean.main(["purge", "--archive-dir", str(archive), "--dry-run", "--yes"]), 0)
        self.assertTrue((archive / "MANIFEST.json").exists())
        self.assertEqual(skill_clean.main(["purge", "--archive-dir", str(archive), "--yes"]), 0)
        self.assertTrue((archive / "pre-upgrade-backups" / "keep.txt").exists())
        self.assertTrue((archive / "scorecard.md").exists())
        self.assertFalse((archive / "MANIFEST.json").exists())
        self.assertFalse((archive / "restore.py").exists())

    def test_12_backup_preflight_guards_and_heavy_dir_exclusion(self) -> None:
        sk = make_skill(self.root_agents, "core-tool", "Compact core tool.", body_lines=30, with_script=True, with_test=True)
        (sk / ".venv" / "bin").mkdir(parents=True)
        (sk / ".venv" / "bin" / "python").write_text("fake", encoding="utf-8")
        (sk / "node_modules" / "pkg").mkdir(parents=True)
        (sk / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")
        (sk / "temp_123").mkdir()
        (sk / "temp_123" / "junk.txt").write_text("junk", encoding="utf-8")
        # Regular file named temp_helper.py MUST be kept (only temp_* dirs are skipped)
        (sk / "temp_helper.py").write_text("x = 1\n", encoding="utf-8")

        # Guard 1: backup-root inside source must be refused
        self.assertEqual(skill_verify.main(["backup", "--backup-root", str(sk / "backups"), "--skill-dir", str(sk)]), 2)
        # Guard 2: backup-root == source parent (destination collides with source) must be refused
        self.assertEqual(skill_verify.main(["backup", "--backup-root", str(self.root_agents), "--skill-dir", str(sk)]), 2)

        # Valid backup excludes heavy dirs and preserves existing snapshots on repeat call
        backup_root = self.base / "pre-upgrade-backups"
        self.assertEqual(skill_verify.main(["backup", "--backup-root", str(backup_root), "--skill-dir", str(sk)]), 0)
        b_copy = backup_root / "core-tool"
        self.assertTrue((b_copy / "SKILL.md").exists())
        self.assertTrue((b_copy / "temp_helper.py").exists())
        self.assertFalse((b_copy / ".venv").exists())
        self.assertFalse((b_copy / "node_modules").exists())
        self.assertFalse((b_copy / "temp_123").exists())

        # Second backup must create timestamped sibling rather than clobbering original
        self.assertEqual(skill_verify.main(["backup", "--backup-root", str(backup_root), "--skill-dir", str(sk)]), 0)
        self.assertGreaterEqual(len(list(backup_root.glob("core-tool*"))), 2)

    def test_13_check_syntax_scrubbed_env_timeout_and_upgrade_plan(self) -> None:
        sk = make_skill(self.root_agents, "tested-tool", "Compact tested tool.", body_lines=25, with_script=True)
        tests_dir = sk / "tests"
        tests_dir.mkdir()
        # Test verifies secret env vars are scrubbed and CI=true is set
        (tests_dir / "test_env.py").write_text(
            "import os, unittest\n"
            "class EnvTest(unittest.TestCase):\n"
            "    def test_scrubbed(self):\n"
            "        self.assertEqual(os.environ.get('CI'), 'true')\n"
            "        self.assertIsNone(os.environ.get('SUPER_SECRET_TOKEN'))\n",
            encoding="utf-8",
        )
        os.environ["SUPER_SECRET_TOKEN"] = "should-not-leak"
        try:
            rc = skill_verify.main(["check", "--root", str(self.root_agents), "--run-tests", "--upgraded", str(sk)])
            self.assertEqual(rc, 0)
        finally:
            os.environ.pop("SUPER_SECRET_TOKEN", None)

        # Broken Python syntax in scripts/ MUST fail check even without --run-tests
        (sk / "scripts" / "bad.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
        self.assertEqual(skill_verify.main(["check", "--root", str(self.root_agents), "--upgraded", str(sk)]), 1)
        (sk / "scripts" / "bad.py").unlink()

        # upgrade-plan JSON output works cleanly
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_p = skill_verify.main(["upgrade-plan", "--skill-dir", str(sk), "--json"])
        self.assertEqual(rc_p, 0)
        plan = json.loads(buf.getvalue())["plans"][0]
        self.assertEqual(plan["skill"], "tested-tool")
        self.assertIn("health_score", plan)

    def test_14_compare_anonymize_and_share_card(self) -> None:
        make_skill(self.root_agents, "secret-internal-tool", "Verbose " * 40, body_lines=160, with_script=True)
        before_json = self.base / "before.json"
        after_json = self.base / "after.json"
        r1 = skill_audit.run_audit([("agents", self.root_agents)], scan_logs=False)
        before_json.write_text(json.dumps(r1), encoding="utf-8")

        make_skill(self.root_agents, "secret-internal-tool", "Concise description.", body_lines=25, with_script=True)
        r2 = skill_audit.run_audit([("agents", self.root_agents)], scan_logs=False)
        after_json.write_text(json.dumps(r2), encoding="utf-8")

        # --anonymize hides real skill names
        out_anon = self.base / "anon.md"
        self.assertEqual(
            skill_verify.main(["compare", "--before", str(before_json), "--after", str(after_json), "--out", str(out_anon), "--anonymize"]),
            0,
        )
        anon_txt = out_anon.read_text(encoding="utf-8")
        self.assertIn("`skill-01`", anon_txt)
        self.assertNotIn("secret-internal-tool", anon_txt)
        self.assertIn("Est. Visible Startup Tokens", anon_txt)
        self.assertIn("Avg Health Score (0-100)", anon_txt)

        # --share-card emits compact block and omits per-skill names
        out_card = self.base / "card.md"
        self.assertEqual(
            skill_verify.main(["compare", "--before", str(before_json), "--after", str(after_json), "--out", str(out_card), "--share-card"]),
            0,
        )
        card_txt = out_card.read_text(encoding="utf-8")
        self.assertIn("skill-diet scorecard:", card_txt)
        self.assertNotIn("secret-internal-tool", card_txt)

    def test_15_unified_cli_dispatch_and_dry_run(self) -> None:
        make_skill(self.root_agents, "cli-demo", "Demo skill.", body_lines=20)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_help = skill_diet.main(["--help"])
        self.assertEqual(rc_help, 0)
        self.assertIn("hibernate", buf.getvalue())

        scan_out = self.base / "scan.json"
        rc_scan = skill_diet.main(["scan", "--root", str(self.root_agents), "--no-logs", "--json", str(scan_out)])
        self.assertEqual(rc_scan, 0)
        self.assertTrue(scan_out.exists())

        rc_smell = skill_diet.main(["smell", str(self.root_agents / "cli-demo"), "--min-score", "80"])
        self.assertEqual(rc_smell, 0)

    def test_16_repo_self_integrity_and_generic_privacy_hygiene(self) -> None:
        # Dogfooding: skill-diet's own SKILL.md must pass all its own strict criteria
        own_md = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        fm = skill_audit.parse_frontmatter(own_md)
        self.assertTrue(fm["valid"], fm["frontmatter_errors"])
        self.assertEqual(fm["name"], "skill-diet")
        self.assertTrue(fm["disable_model_invocation"])
        self.assertLessEqual(len(fm["description"]), 160)
        self.assertLessEqual(len(own_md.splitlines()), 80)
        self.assertEqual(skill_smell.find_stale_references_safe(REPO_ROOT, own_md), [])

        own_smell = skill_smell.analyze_skill(REPO_ROOT, own_md, fm, has_scripts=True, has_tests=True)
        self.assertGreaterEqual(own_smell["health_score"], 90, f"Own smells: {own_smell['smells']}")

        # Generic leak pattern checks (zero hardcoded personal terms inside the public repo)
        leak_patterns = [
            re.compile(r"/Users/[A-Za-z0-9._-]+/"),
            re.compile(r"/home/[A-Za-z0-9._-]+/"),
            re.compile(r"\bwxid_[A-Za-z0-9_-]+"),
            re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
            re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
            re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}"),
        ]
        for p in REPO_ROOT.rglob("*"):
            if not p.is_file() or ".git" in p.parts or "__pycache__" in p.parts:
                continue
            data = p.read_text(encoding="utf-8", errors="ignore")
            for pat in leak_patterns:
                m = pat.search(data)
                if m is not None:
                    self.fail(f"Potential secret or personal path {m.group(0)!r} found in {p}")

    def test_17_case_alias_and_realpath_containment_guards(self) -> None:
        mixed_root = self.base / "MixedCaseRoot"
        sk = make_skill(mixed_root, "TargetSkill", "Case containment check.", body_lines=20, with_script=True)

        # Case-insensitive volume check (macOS default APFS / Windows): uppercase alias MUST be caught
        upper_alias = mixed_root.with_name("MIXEDCASEROOT")
        if upper_alias.exists() and os.path.samefile(str(mixed_root), str(upper_alias)):
            nested_backup = upper_alias / "TargetSkill" / "backups"
            self.assertEqual(
                skill_verify.main(["backup", "--backup-root", str(nested_backup), "--skill-dir", str(sk)]),
                2,
            )
            q_res = skill_clean.quarantine_paths(nested_backup, [sk], bucket="clean", reason="test")
            self.assertEqual(q_res["moved"], 0)
            self.assertTrue(any("overlaps archive-dir" in s for s in q_res["skipped"]))
            self.assertTrue((sk / "SKILL.md").exists())

        # Symlink parent alias check (simulates /var -> /private/var)
        alias_link = self.base / "alias_parent"
        symlink_or_skip(self, str(mixed_root), alias_link)
        aliased_backup = alias_link / "TargetSkill" / "nested-backup"
        self.assertEqual(
            skill_verify.main(["backup", "--backup-root", str(aliased_backup), "--skill-dir", str(sk)]),
            2,
        )
        q_alias = skill_clean.quarantine_paths(aliased_backup, [sk], bucket="clean", reason="test")
        self.assertEqual(q_alias["moved"], 0)
        self.assertTrue(any("overlaps archive-dir" in s for s in q_alias["skipped"]))

    def test_18_ssot_symlink_preflight_prevents_partial_mutation(self) -> None:
        make_skill(self.root_agents, "shared-preflight", "Copy A.", body_lines=20, with_script=True, age_days=10)
        make_skill(self.root_claude, "shared-preflight", "Copy A.", body_lines=20, with_script=True, age_days=5)
        archive = self.base / "archive-preflight"

        with mock.patch("os.symlink", side_effect=OSError("symbolic link privilege not held")):
            rc = skill_clean.main([
                "ssot",
                "--ssot-root", str(self.root_agents),
                "--archive-dir", str(archive),
                "--root", str(self.root_agents),
                "--root", str(self.root_claude),
                "--names", "shared-preflight",
            ])

        self.assertEqual(rc, 2)
        # Neither physical directory may be moved or left in a half-migrated state
        self.assertTrue((self.root_agents / "shared-preflight" / "SKILL.md").exists())
        self.assertFalse((self.root_agents / "shared-preflight").is_symlink())
        self.assertTrue((self.root_claude / "shared-preflight" / "SKILL.md").exists())
        self.assertFalse((self.root_claude / "shared-preflight").is_symlink())
        self.assertFalse((archive / "MANIFEST.json").exists())

    def test_19_ssot_transactional_rollback_and_restore_error_exit_code(self) -> None:
        make_skill(self.root_agents, "tx-skill", "Old copy.", body_lines=20, with_script=True, age_days=10)
        make_skill(self.root_claude, "tx-skill", "New copy.", body_lines=20, with_script=True, age_days=5)
        archive = self.base / "archive-tx"

        # Allow preflight probe symlinks, fail the real SSOT symlink after shutil.move
        real_symlink = os.symlink

        def flaky_symlink(src: str, dst: str, *args, **kwargs):
            if ".skill-diet-symlink-probe-" in os.path.basename(str(dst)):
                return real_symlink(src, dst, *args, **kwargs)
            raise OSError("simulated late symlink failure")

        # Skip only if platform cannot even run the probe
        try:
            probe = self.base / "_tx_probe"
            os.symlink(str(self.root_agents), str(probe))
            probe.unlink()
        except OSError as exc:
            self.skipTest(f"Symlink unavailable: {exc}")

        with mock.patch("os.symlink", side_effect=flaky_symlink):
            rc = skill_clean.main([
                "ssot",
                "--ssot-root", str(self.root_agents),
                "--archive-dir", str(archive),
                "--root", str(self.root_agents),
                "--root", str(self.root_claude),
                "--names", "tx-skill",
                "--strategy", "newest",
                "--force-diverged",
            ])

        self.assertEqual(rc, 2)
        # Transactional rollback must preserve BOTH original physical copies with their exact content
        self.assertFalse((self.root_agents / "tx-skill").is_symlink())
        self.assertFalse((self.root_claude / "tx-skill").is_symlink())
        self.assertIn("Old copy.", (self.root_agents / "tx-skill" / "SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("New copy.", (self.root_claude / "tx-skill" / "SKILL.md").read_text(encoding="utf-8"))
        self.assertFalse((archive / "MANIFEST.json").exists())

        # Restore error propagation: symlink failure during restore MUST exit non-zero
        bad_link = self.root_codex / "broken-for-restore"
        os.symlink("/nonexistent/restore-target", str(bad_link))
        archive_r = self.base / "archive-restore-err"
        skill_clean.quarantine_paths(archive_r, [bad_link], bucket="clean", reason="test")
        with mock.patch("os.symlink", side_effect=OSError("cannot recreate symlink")):
            rc_restore = skill_clean.main(["restore", "--archive-dir", str(archive_r), "--all"])
        self.assertEqual(rc_restore, 1)


if __name__ == "__main__":
    unittest.main()
