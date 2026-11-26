import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "workflow"))

import orchestrate_helper as helper


class RepoTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for command in (
            ["git", "init", "-q", "-b", "main"],
            ["git", "config", "user.name", "test"],
            ["git", "config", "user.email", "test@example.invalid"],
            ["git", "commit", "-q", "--allow-empty", "-m", "init"],
        ):
            subprocess.run(command, cwd=self.root, check=True)
        (self.root / ".specify").mkdir()
        self.feature = self.root / "specs" / "002-thing"
        self.feature.mkdir(parents=True)
        (self.root / ".specify" / "feature.json").write_text(
            json.dumps({"feature_directory": "specs/002-thing"}), encoding="utf-8"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def run_action(self, action, **env):
        return helper.ACTIONS[action](self.root, env)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, check=True).stdout.strip()


class FeatureTests(RepoTestCase):
    def test_creates_branch_and_orchestrator_folder(self):
        result = self.run_action("feature")
        self.assertEqual(result, {"dir": "specs/002-thing", "branch": "002-thing"})
        self.assertEqual(self.git("branch", "--show-current"), "002-thing")
        self.assertTrue((self.feature / "orchestrator").is_dir())

    def test_switches_to_existing_branch(self):
        self.git("branch", "002-thing")
        self.run_action("feature")
        self.assertEqual(self.git("branch", "--show-current"), "002-thing")

    def test_missing_pointer_is_an_error(self):
        (self.root / ".specify" / "feature.json").unlink()
        with self.assertRaises(helper.HelperError):
            self.run_action("feature")


class ConstitutionTests(RepoTestCase):
    def path(self):
        return self.root / ".specify" / "memory" / "constitution.md"

    def test_missing(self):
        self.assertEqual(self.run_action("constitution"), {"status": "missing"})

    def test_template_placeholders(self):
        self.path().parent.mkdir()
        self.path().write_text("# [PROJECT_NAME] Constitution\n", encoding="utf-8")
        self.assertEqual(self.run_action("constitution"), {"status": "template"})

    def test_filled_in(self):
        self.path().parent.mkdir()
        self.path().write_text("# Tempconv Constitution\n\nTests first. Use [x] for done items.\n", encoding="utf-8")
        self.assertEqual(self.run_action("constitution"), {"status": "ok"})


    def test_placeholders_inside_comments_are_ignored(self):
        self.path().parent.mkdir()
        self.path().write_text("<!--\n- [PRINCIPLE_1_NAME] -> I. Pure\n-->\n# Tempconv Constitution\n", encoding="utf-8")
        self.assertEqual(self.run_action("constitution"), {"status": "ok"})


class CommitTests(RepoTestCase):
    def test_commits_everything_except_run_state(self):
        runs = self.root / ".specify" / "workflows" / "runs" / "abc"
        runs.mkdir(parents=True)
        (runs / "state.json").write_text("{}", encoding="utf-8")
        (self.feature / "spec.md").write_text("spec", encoding="utf-8")
        result = self.run_action("commit", ORCH_MESSAGE="Add spec")
        self.assertTrue(result["committed"])
        files = self.git("show", "--name-only", "--format=")
        self.assertIn("specs/002-thing/spec.md", files)
        self.assertNotIn("state.json", files)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "Add spec")

    def test_nothing_to_commit(self):
        self.run_action("commit", ORCH_MESSAGE="first")
        self.assertEqual(self.run_action("commit", ORCH_MESSAGE="again"), {"committed": False})

    def test_message_required(self):
        with self.assertRaises(helper.HelperError):
            self.run_action("commit")


class TaskTests(RepoTestCase):
    TASKS = """# Tasks

## Phase 1: Setup

- [X] T001 Done already

## Phase 2: Foundational

- [ ] T002 Open one
- [x] T003 Done

## Phase 3: User Story 1 - Kelvin (Priority: P1)

- [ ] T004 [P] [US1] Open two
"""

    def setUp(self):
        super().setUp()
        (self.feature / "tasks.md").write_text(self.TASKS, encoding="utf-8")

    def test_next_phase_is_first_with_open_tasks(self):
        self.assertEqual(
            self.run_action("next-phase"),
            {"phase": "Phase 2: Foundational", "title": "Phase 2: Foundational", "remaining": 1},
        )

    def test_no_phase_left(self):
        (self.feature / "tasks.md").write_text(self.TASKS.replace("[ ]", "[X]"), encoding="utf-8")
        self.assertEqual(self.run_action("next-phase"), {"phase": "", "title": "", "remaining": 0})

    def test_title_drops_priority_and_emoji(self):
        text = self.TASKS.replace("- [ ] T002", "- [X] T002")
        text = text.replace("Kelvin (Priority: P1)", "Kelvin (Priority: P1) \U0001F3AF MVP")
        (self.feature / "tasks.md").write_text(text, encoding="utf-8")
        self.assertEqual(self.run_action("next-phase")["title"], "Phase 3: User Story 1 - Kelvin MVP")

    def test_convergence_section_counts_as_phase(self):
        text = self.TASKS.replace("[ ]", "[X]") + "\n## Convergence\n\n- [ ] T010 Gap\n"
        (self.feature / "tasks.md").write_text(text, encoding="utf-8")
        self.assertEqual(self.run_action("next-phase")["phase"], "Convergence")

    def test_open_tasks(self):
        result = self.run_action("open-tasks")
        self.assertEqual(result["count"], 2)
        with self.assertRaises(helper.HelperError):
            self.run_action("open-tasks", ORCH_FAIL="1")


class ChecklistTests(RepoTestCase):
    def test_ticks_all_items(self):
        checklists = self.feature / "checklists"
        checklists.mkdir()
        (checklists / "security.md").write_text("- [ ] CHK001 a\n- [x] CHK002 b\n  - [ ] CHK003 c\n", encoding="utf-8")
        self.assertEqual(self.run_action("signoff-checklists"), {"ticked": 2})
        self.assertNotIn("[ ]", (checklists / "security.md").read_text(encoding="utf-8"))

    def test_no_checklists(self):
        self.assertEqual(self.run_action("signoff-checklists"), {"ticked": 0})


class VerifyTests(RepoTestCase):
    def write_plan(self, block):
        (self.feature / "orchestrator").mkdir(exist_ok=True)
        (self.feature / "plan.md").write_text(f"# Plan\n\n```verify\n{block}\n```\n", encoding="utf-8")

    def test_passing_commands(self):
        self.write_plan(f'# comment\n"{sys.executable}" -c "print(1)"')
        result = self.run_action("verify")
        self.assertTrue(result["ok"])

    def test_stops_at_first_failure_and_logs(self):
        self.write_plan(f'"{sys.executable}" -c "import sys; sys.exit(3)"\n"{sys.executable}" -c "print(2)"')
        result = self.run_action("verify")
        self.assertFalse(result["ok"])
        self.assertIn("exit(3)", result["failed_command"])
        log = (self.root / result["log"]).read_text(encoding="utf-8")
        self.assertIn("(exit 3)", log)
        self.assertNotIn("print(2)", log)
        with self.assertRaises(helper.HelperError):
            self.run_action("verify", ORCH_FAIL="1")

    def test_missing_verify_block_fails(self):
        (self.feature / "plan.md").write_text("# Plan\n", encoding="utf-8")
        self.assertFalse(self.run_action("verify")["ok"])


class LockTests(RepoTestCase):
    def test_lock_conflict_and_takeover(self):
        first = self.run_action("lock", ORCH_RUN_ID="r1", ORCH_SESSION="a")
        self.assertTrue(first["locked"])
        again = self.run_action("lock", ORCH_RUN_ID="r1", ORCH_SESSION="a")
        self.assertTrue(again["locked"])
        other = self.run_action("lock", ORCH_RUN_ID="r1", ORCH_SESSION="b")
        self.assertFalse(other["locked"])
        self.assertFalse(other["stale"])
        taken = self.run_action("lock", ORCH_RUN_ID="r1", ORCH_SESSION="b", ORCH_TAKEOVER="1")
        self.assertTrue(taken["locked"])
        self.run_action("unlock", ORCH_RUN_ID="r1")
        self.assertTrue(self.run_action("lock", ORCH_RUN_ID="r1", ORCH_SESSION="a")["locked"])


class CliTests(RepoTestCase):
    def test_cli_arguments_and_exit_codes(self):
        script = Path(helper.__file__)
        ok = subprocess.run([sys.executable, str(script), "constitution"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(json.loads(ok.stdout), {"status": "missing"})
        bad = subprocess.run([sys.executable, str(script), "nope"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        missing = subprocess.run([sys.executable, str(script), "commit"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1)
        with_arg = subprocess.run(
            [sys.executable, str(script), "lock", "ORCH_RUN_ID=r9", "ORCH_SESSION=s"],
            cwd=self.root, capture_output=True, text=True,
        )
        self.assertTrue(json.loads(with_arg.stdout)["locked"])


if __name__ == "__main__":
    unittest.main()
