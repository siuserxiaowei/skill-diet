import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import skill_audit  # noqa: E402
import skill_clean  # noqa: E402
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
) -> pathlib.Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f"Line {i}" for i in range(body_lines))
    content = f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\n{body}\n{extra_body}\n"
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


class SkillDietTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root_agents = self.base / "agents" / "skills"
        self.root_claude = self.base / "claude" / "skills"
        self.root_codex = self.base / "codex" / "skills"
        for r in (self.root_agents, self.root_claude, self.root_codex):
            r.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_audit_four_quadrants_duplicates_broken_and_stray(self) -> None:
        # 1. Clean candidate: 0 calls, pure prompt, old
        make_skill(self.root_agents, "legacy-copywriter", "Old weak-model writing prompt.", body_lines=80, age_days=40)
        # 2. Dedupe candidate: scripted skill with 2 physical copies
        make_skill(self.root_agents, "my-cli-tool", "Run local CLI safely.", body_lines=30, with_script=True, age_days=20)
        make_skill(self.root_claude, "my-cli-tool", "Run local CLI safely.", body_lines=30, with_script=True, age_days=25)
        # 3. Upgrade candidate: scripted skill with bloated SKILL.md + long description + stale link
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
        # 4. Keep candidate: lean scripted skill
        make_skill(self.root_agents, "lean-tool", "Compact tool wrapper.", body_lines=25, with_script=True, age_days=20)
        # 5. Keep candidate: brand new pure prompt inside grace window
        make_skill(self.root_agents, "brand-new-prompt", "Freshly installed skill.", body_lines=20, age_days=1)
        # 6. Broken symlink & stray file
        os.symlink("/nonexistent/dead-target", str(self.root_codex / "dead-link"))
        (self.root_claude / "LICENSE").write_text("MIT", encoding="utf-8")

        report = skill_audit.run_audit(
            roots=[
                ("agents", self.root_agents),
                ("claude", self.root_claude),
                ("codex", self.root_codex),
            ],
            days=30,
            grace_days=7,
            scan_logs=False,
        )

        self.assertEqual(report["summary"]["broken_links"], 1)
        self.assertEqual(report["summary"]["stray_entries"], 1)
        self.assertEqual(report["summary"]["duplicate_skill_names"], 1)
        self.assertIn("legacy-copywriter", report["quadrants"]["clean"])
        self.assertIn("my-cli-tool", report["quadrants"]["dedupe"])
        self.assertIn("bloated-guide", report["quadrants"]["upgrade"])
        self.assertIn("lean-tool", report["quadrants"]["keep"])
        self.assertIn("brand-new-prompt", report["quadrants"]["keep"])

        bloated = next(s for s in report["skills"] if s["name"] == "bloated-guide")
        self.assertIn("references/does-not-exist.md", bloated["stale_refs"])

    def test_quarantine_restore_and_self_protection(self) -> None:
        make_skill(self.root_agents, "old-prompt", "Unused prompt.", age_days=40)
        make_skill(self.root_agents, "skill-diet", "Self skill.", age_days=40)
        os.symlink("/nonexistent/x", str(self.root_codex / "broken-x"))

        archive = self.base / "archive"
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
        self.assertTrue((archive / "restore.sh").exists())

        # Restore via restore.sh
        proc = subprocess.run([str(archive / "restore.sh"), "all"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((self.root_agents / "old-prompt" / "SKILL.md").exists())
        self.assertTrue((self.root_codex / "broken-x").is_symlink())

        # Purge requires --yes and preserves pre-upgrade-backups
        (archive / "pre-upgrade-backups").mkdir(exist_ok=True)
        (archive / "pre-upgrade-backups" / "keep.txt").write_text("safe", encoding="utf-8")
        self.assertEqual(skill_clean.main(["purge", "--archive-dir", str(archive)]), 2)
        self.assertEqual(skill_clean.main(["purge", "--archive-dir", str(archive), "--yes"]), 0)
        self.assertTrue((archive / "pre-upgrade-backups" / "keep.txt").exists())
        self.assertFalse((archive / "restore.sh").exists())

    def test_ssot_dedupe_and_prune_configs(self) -> None:
        make_skill(self.root_agents, "shared-tool", "Shared tool.", with_script=True)
        make_skill(self.root_claude, "shared-tool", "Shared tool old.", with_script=True)
        archive = self.base / "archive-ssot"

        rc = skill_clean.main([
            "ssot",
            "--ssot-root", str(self.root_agents),
            "--archive-dir", str(archive),
            "--root", str(self.root_agents),
            "--root", str(self.root_claude),
            "--names", "shared-tool",
        ])
        self.assertEqual(rc, 0)
        claude_entry = self.root_claude / "shared-tool"
        self.assertTrue(claude_entry.is_symlink())
        self.assertEqual(claude_entry.resolve(), (self.root_agents / "shared-tool").resolve())

        # Test prune-configs for skills.json and config.toml
        skills_json = self.base / "skills.json"
        skills_json.write_text(json.dumps({"exclude": ["shared-tool", "deleted-skill"]}), encoding="utf-8")

        codex_toml = self.base / "config.toml"
        live_md = self.root_agents / "shared-tool" / "SKILL.md"
        dead_md = self.root_codex / "deleted-skill" / "SKILL.md"
        codex_toml.write_text(
            f'model = "demo"\n\n'
            f'[[skills.config]]\npath = "{live_md}"\nenabled = false\n\n'
            f'[[skills.config]]\npath = "{dead_md}"\nenabled = false\n',
            encoding="utf-8",
        )

        rc2 = skill_clean.main([
            "prune-configs",
            "--archive-dir", str(archive),
            "--root", str(self.root_agents),
            "--skills-json", str(skills_json),
            "--codex-config", str(codex_toml),
        ])
        self.assertEqual(rc2, 0)
        self.assertEqual(json.loads(skills_json.read_text(encoding="utf-8"))["exclude"], ["shared-tool"])
        new_toml = codex_toml.read_text(encoding="utf-8")
        self.assertIn(str(live_md), new_toml)
        self.assertNotIn("deleted-skill", new_toml)

    def test_lightweight_backup_verify_and_scorecard(self) -> None:
        sk = make_skill(self.root_agents, "core-tool", "Compact core tool.", body_lines=30, with_script=True, with_test=True)
        # Add heavy dirs that MUST be excluded from backup
        (sk / ".venv" / "bin").mkdir(parents=True)
        (sk / ".venv" / "bin" / "python").write_text("fake", encoding="utf-8")
        (sk / "node_modules" / "pkg").mkdir(parents=True)
        (sk / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")
        (sk / "temp_123").mkdir()
        (sk / "temp_123" / "junk.txt").write_text("junk", encoding="utf-8")

        backup_root = self.base / "pre-upgrade-backups"
        rc_b = skill_verify.main(["backup", "--backup-root", str(backup_root), "--skill-dir", str(sk)])
        self.assertEqual(rc_b, 0)
        b_copy = backup_root / "core-tool"
        self.assertTrue((b_copy / "SKILL.md").exists())
        self.assertFalse((b_copy / ".venv").exists())
        self.assertFalse((b_copy / "node_modules").exists())
        self.assertFalse((b_copy / "temp_123").exists())

        # Run verify check with --run-tests
        rc_c = skill_verify.main(["check", "--root", str(self.root_agents), "--run-tests", "--upgraded", str(sk)])
        self.assertEqual(rc_c, 0)

        # Generate before/after scorecard
        before_json = self.base / "before.json"
        after_json = self.base / "after.json"
        make_skill(self.root_agents, "bloated", "Verbose " * 40, body_lines=180, with_script=True)
        r1 = skill_audit.run_audit([("agents", self.root_agents)], scan_logs=False)
        before_json.write_text(json.dumps(r1), encoding="utf-8")

        # Slim the bloated skill
        make_skill(self.root_agents, "bloated", "Concise description.", body_lines=25, with_script=True)
        r2 = skill_audit.run_audit([("agents", self.root_agents)], scan_logs=False)
        after_json.write_text(json.dumps(r2), encoding="utf-8")

        scorecard_md = self.base / "scorecard.md"
        rc_m = skill_verify.main([
            "compare", "--before", str(before_json), "--after", str(after_json), "--out", str(scorecard_md)
        ])
        self.assertEqual(rc_m, 0)
        txt = scorecard_md.read_text(encoding="utf-8")
        self.assertIn("Before / After Scorecard", txt)
        self.assertIn("`bloated`", txt)

    def test_repo_self_integrity_and_zero_private_leaks(self) -> None:
        # Ensure skill-diet's own SKILL.md is lean and valid
        own_md = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        fm = skill_audit.parse_frontmatter(own_md)
        self.assertTrue(fm["valid"])
        self.assertEqual(fm["name"], "skill-diet")
        self.assertTrue(fm["disable_model_invocation"])
        self.assertLessEqual(own_md.count("\n") + 1, 80)
        self.assertEqual(skill_audit.find_stale_references(REPO_ROOT, own_md), [])

        # Zero private business terms anywhere in repo
        forbidden = ["getgiffgaff", "payforgpt", "wx-cli", "xiaowei-visual", "siuser-voice", "wxid_", "/Users/"]
        for p in REPO_ROOT.rglob("*"):
            if not p.is_file() or ".git" in p.parts or "__pycache__" in p.parts or p.name == "test_skill_diet.py":
                continue
            data = p.read_text(encoding="utf-8", errors="ignore").lower()
            for word in forbidden:
                self.assertNotIn(word.lower(), data, f"Private string {word!r} leaked in {p}")


if __name__ == "__main__":
    unittest.main()
