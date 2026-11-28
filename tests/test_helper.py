import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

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
        functions = {**helper.ACTIONS, "constitution": helper.action_constitution, "repo-check": helper.action_repo_check}
        return functions[action](self.root, env)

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


class RepoCheckTests(RepoTestCase):
    def test_platform_from_origin(self):
        cases = {
            "https://dev.azure.com/org/project/_git/repo": "azure-devops",
            "https://org@dev.azure.com/org/project/_git/repo": "azure-devops",
            "git@ssh.dev.azure.com:v3/org/project/repo": "azure-devops",
            "https://org.visualstudio.com/project/_git/repo": "azure-devops",
            "https://github.com/owner/repo.git": "github",
            "git@github.com:owner/repo.git": "github",
            "ssh://git@github.com/owner/repo.git": "github",
            "https://gitlab.com/owner/repo.git": "unsupported",
            "https://notgithub.com/owner/repo.git": "unsupported",
        }
        for url, expected in cases.items():
            self.assertEqual(helper.platform_of(url), expected, url)

    def test_repo_check_reports_platform(self):
        self.assertEqual(self.run_action("repo-check")["platform"], "none")
        self.git("remote", "add", "origin", "https://github.com/owner/repo.git")
        result = self.run_action("repo-check")
        self.assertEqual(result["platform"], "github")
        self.assertTrue(result["identity_ok"])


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
            {
                "phase": "Phase 2: Foundational",
                "title": "Phase 2: Foundational",
                "scope": "the unchecked tasks under the heading 'Phase 2: Foundational' in tasks.md",
                "remaining": 1,
            },
        )

    def test_no_phase_left(self):
        (self.feature / "tasks.md").write_text(self.TASKS.replace("[ ]", "[X]"), encoding="utf-8")
        self.assertEqual(self.run_action("next-phase"), {"phase": "", "title": "", "scope": "", "remaining": 0})

    def test_title_drops_priority_and_emoji(self):
        text = self.TASKS.replace("- [ ] T002", "- [X] T002")
        text = text.replace("Kelvin (Priority: P1)", "Kelvin (Priority: P1) \U0001F3AF MVP")
        (self.feature / "tasks.md").write_text(text, encoding="utf-8")
        self.assertEqual(self.run_action("next-phase")["title"], "Phase 3: User Story 1 - Kelvin MVP")

    def test_convergence_section_counts_as_phase(self):
        text = self.TASKS.replace("[ ]", "[X]") + "\n## Convergence\n\n- [ ] T010 Gap\n"
        (self.feature / "tasks.md").write_text(text, encoding="utf-8")
        self.assertEqual(self.run_action("next-phase")["phase"], "Convergence")

    def test_phase_without_progress_is_an_error(self):
        self.assertEqual(self.run_action("next-phase", ORCH_RUN_ID="r1")["phase"], "Phase 2: Foundational")
        with self.assertRaises(helper.HelperError):
            self.run_action("next-phase", ORCH_RUN_ID="r1")

    def test_progress_within_a_phase_is_fine(self):
        two_open = self.TASKS.replace("- [x] T003", "- [ ] T003")
        (self.feature / "tasks.md").write_text(two_open, encoding="utf-8")
        self.assertEqual(self.run_action("next-phase", ORCH_RUN_ID="r1")["remaining"], 2)
        (self.feature / "tasks.md").write_text(two_open.replace("- [ ] T002", "- [X] T002"), encoding="utf-8")
        self.assertEqual(self.run_action("next-phase", ORCH_RUN_ID="r1")["remaining"], 1)

    def test_unphased_tasks(self):
        (self.feature / "tasks.md").write_text("# Tasks\n\n- [ ] T001 Loose task\n", encoding="utf-8")
        result = self.run_action("next-phase")
        self.assertEqual(result["phase"], "unphased")
        self.assertIn("not under any phase heading", result["scope"])

    def test_open_tasks(self):
        result = self.run_action("open-tasks")
        self.assertEqual(result["count"], 2)
        with self.assertRaises(helper.HelperError):
            self.run_action("open-tasks", ORCH_FAIL="1")

    def test_manual_tasks_are_skipped_and_listed(self):
        text = self.TASKS.replace("[ ] T002", "[X] T002").replace("[ ] T004", "[X] T004")
        text += "\n## Phase 4: Polish\n\n- [ ] T020 [manual] Test on a Windows machine\n"
        (self.feature / "tasks.md").write_text(text, encoding="utf-8")
        self.assertEqual(self.run_action("next-phase")["phase"], "")
        result = self.run_action("open-tasks", ORCH_FAIL="1")
        self.assertEqual((result["count"], result["manual"]), (0, ["T020 [manual] Test on a Windows machine"]))
        self.assertEqual(helper.manual_tasks(self.root, {}), ["T020 [manual] Test on a Windows machine"])


class SpecTextTests(RepoTestCase):
    def test_split_needs_a_heading(self):
        self.assertTrue(helper.has_proposed_split("# Spec\n\n## Proposed split\n\n- a\n"))
        self.assertFalse(helper.has_proposed_split("User description: put a section named 'Proposed split' at the top"))

    def test_feature_strips_the_copied_split_instruction(self):
        instruction = "If this request really contains several features, put a '## Proposed split' section."
        spec = self.feature / "spec.md"
        spec.write_text("Input: \"status page If this request\nreally contains several  features, put a '## Proposed split' section.\"\n", encoding="utf-8")
        self.run_action("feature", ORCH_STRIP=instruction)
        self.assertEqual(spec.read_text(encoding="utf-8"), 'Input: "status page"\n')

    def test_constitution_loses_its_sync_impact_report(self):
        path = self.root / ".specify" / "memory" / "constitution.md"
        path.parent.mkdir(parents=True)
        path.write_text("<!--\nSync Impact Report\n- Version 1.0.0\n-->\n# Rules\n<!-- keep -->\n", encoding="utf-8")
        self.assertTrue(helper.clean_constitution(self.root))
        self.assertEqual(path.read_text(encoding="utf-8"), "# Rules\n<!-- keep -->\n")
        self.assertFalse(helper.clean_constitution(self.root))

    def test_dirty_list_keeps_status_columns(self):
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        self.git("add", "a.txt")
        self.git("commit", "-q", "-m", "a")
        (self.root / "a.txt").write_text("b", encoding="utf-8")
        self.assertIn(" M a.txt", self.run_action("repo-check")["dirty"])


class EnvironmentTests(unittest.TestCase):
    def test_verify_env_drops_run_variables(self):
        with mock.patch.dict(os.environ, {"SPECKIT_WORKFLOW_RUN_ID": "abc", "ORCH_FAIL": "1", "KEEP_ME": "x"}):
            env = helper.verify_env()
        self.assertNotIn("SPECKIT_WORKFLOW_RUN_ID", env)
        self.assertNotIn("ORCH_FAIL", env)
        self.assertEqual(env["KEEP_ME"], "x")

    def test_child_env_is_unbuffered_and_carries_the_run_id(self):
        env = helper.child_env("claude", "r1")
        self.assertEqual((env["PYTHONUNBUFFERED"], env["SPECKIT_WORKFLOW_RUN_ID"]), ("1", "r1"))

    def test_session_variables_do_not_reach_child_processes(self):
        session = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s", "CLAUDE_CODE_MESSAGING_TOKEN": "t", "KEEP_ME": "x"}
        with mock.patch.dict(os.environ, session):
            for env in (helper.child_env("claude", "r1"), helper.verify_env()):
                self.assertNotIn("CLAUDECODE", env)
                self.assertNotIn("CLAUDE_CODE_SESSION_ID", env)
                self.assertNotIn("CLAUDE_CODE_MESSAGING_TOKEN", env)
                self.assertEqual(env["KEEP_ME"], "x")


class LogTests(unittest.TestCase):
    def test_tail_starts_at_the_last_launch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "stream.log"
            path.write_text(f"old\n{helper.SPAWN_MARKER}1\nolder\n{helper.SPAWN_MARKER}2\nnew\n", encoding="utf-8")
            self.assertEqual(helper.last_launch_tail(path), ["new"])


class ChecklistTests(RepoTestCase):
    def test_ticks_all_items(self):
        checklists = self.feature / "checklists"
        checklists.mkdir()
        (checklists / "security.md").write_text("- [ ] CHK001 a\n- [x] CHK002 b\n  - [ ] CHK003 c\n", encoding="utf-8")
        self.assertEqual(self.run_action("signoff-checklists"), {"ticked": 2})
        self.assertNotIn("[ ]", (checklists / "security.md").read_text(encoding="utf-8"))

    def test_no_checklists(self):
        self.assertEqual(self.run_action("signoff-checklists"), {"ticked": 0})


@unittest.skipUnless(shutil.which("pwsh"), "verify runs commands in PowerShell 7")
class VerifyTests(RepoTestCase):
    def write_plan(self, block):
        (self.feature / "orchestrator").mkdir(exist_ok=True)
        (self.feature / "plan.md").write_text(f"# Plan\n\n```verify\n{block}\n```\n", encoding="utf-8")

    def test_passing_commands(self):
        self.write_plan(f'# comment\n& "{sys.executable}" -c "print(1)"')
        result = self.run_action("verify")
        self.assertTrue(result["ok"])

    def test_stops_at_first_failure_and_logs(self):
        self.write_plan(f'& "{sys.executable}" -c "import sys; sys.exit(3)"\n& "{sys.executable}" -c "print(2)"')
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
        result = self.run_action("verify")
        self.assertFalse(result["ok"])
        self.assertFalse(result["fixable"])

    def test_powershell_syntax_and_exit_code(self):
        self.write_plan("$x = 2 + 3; if ($x -ne 5) { exit 1 }\nWrite-Output 'done'")
        self.assertTrue(self.run_action("verify")["ok"])

    def test_failing_cmdlet_fails(self):
        self.write_plan("Get-Item does-not-exist.txt")
        result = self.run_action("verify")
        self.assertFalse(result["ok"])
        self.assertTrue(result["fixable"])

    def test_unknown_command_is_not_fixable(self):
        self.write_plan("no-such-build-tool --test")
        result = self.run_action("verify", ORCH_PHASE="Phase 1")
        self.assertFalse(result["ok"])
        self.assertFalse(result["fixable"])
        self.assertEqual(result["phase"], "Phase 1")

    def test_failing_command_is_checked_on_a_clean_base_checkout(self):
        command = f'& "{sys.executable}" -c "import pathlib,sys; sys.exit(1 if pathlib.Path(\'broken\').exists() else 0)"'
        (self.root / "broken").write_text("x", encoding="utf-8")
        log = self.root / ".specify" / "orchestrate" / "base.log"
        self.assertTrue(helper.verify_on_base(self.root, "main", command, log)["ok"])
        self.git("add", "broken")
        self.git("commit", "-q", "-m", "broken")
        self.assertFalse(helper.verify_on_base(self.root, "main", command, log)["ok"])
        self.assertEqual(self.git("worktree", "list").count("\n"), 0)

    @unittest.skipIf(os.name == "nt", "uses sh to leave a background process holding the output")
    def test_background_process_holding_the_output_does_not_block(self):
        self.write_plan("sh -c 'sleep 30 &'")
        started = time.monotonic()
        result = self.run_action("verify", ORCH_VERIFY_TIMEOUT="20")
        self.assertTrue(result["ok"], (self.root / result["log"]).read_text(encoding="utf-8"))
        self.assertLess(time.monotonic() - started, 15)

    def test_commands_share_one_time_budget(self):
        self.write_plan("Start-Sleep -Seconds 1\nStart-Sleep -Seconds 30")
        started = time.monotonic()
        result = self.run_action("verify", ORCH_VERIFY_BUDGET="8")
        self.assertLess(time.monotonic() - started, 15)
        self.assertFalse(result["ok"])
        self.assertFalse(result["fixable"])
        self.assertEqual(result["failed_command"], "Start-Sleep -Seconds 30")
        self.assertIn("(exit 0)", (self.root / result["log"]).read_text(encoding="utf-8"))

    def test_timeout_is_not_fixable(self):
        self.write_plan("Write-Output 'partial output'; Start-Sleep -Seconds 30")
        result = self.run_action("verify", ORCH_VERIFY_TIMEOUT="2")
        self.assertFalse(result["ok"])
        self.assertFalse(result["fixable"])
        self.assertIn("timed out", (self.root / result["log"]).read_text(encoding="utf-8"))
        self.assertIn("partial output", (self.root / result["log"]).read_text(encoding="utf-8"))


class BusyTests(RepoTestCase):
    def write_state(self, run_id, status, pid):
        runs = self.root / ".specify" / "workflows" / "runs" / run_id
        runs.mkdir(parents=True)
        (runs / "state.json").write_text(json.dumps({"workflow_id": "orchestrate", "status": status}), encoding="utf-8")
        helper.save_meta(self.root, run_id, pid=pid)

    def dead_pid(self):
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        return process.pid

    def test_running_with_live_process_is_busy(self):
        self.write_state("r1", "running", os.getpid())
        self.assertEqual(helper.busy_runs(self.root), ["r1"])
        self.assertEqual(helper.busy_runs(self.root, ignore={"r1"}), [])

    def test_paused_and_completed_runs_do_not_block(self):
        self.write_state("r1", "paused", os.getpid())
        self.write_state("r2", "completed", os.getpid())
        self.assertEqual(helper.busy_runs(self.root), [])

    def test_dead_running_run_is_recovered_as_failed(self):
        self.write_state("r1", "running", self.dead_pid())
        self.assertEqual(helper.busy_runs(self.root), [])
        self.assertTrue(helper.recover_run(self.root, "r1"))
        self.assertEqual(helper.load_state(self.root, "r1")["status"], "failed")

    def test_interrupted_run_reports_the_step_it_was_on(self):
        self.write_state("r1", "running", self.dead_pid())
        state_path = self.root / ".specify" / "workflows" / "runs" / "r1" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["current_step_id"] = "implement"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        helper.recover_run(self.root, "r1")
        self.assertEqual(helper.run_summary(self.root, "r1")["failure"]["step"], "implement")

    def test_launch_lock_is_exclusive_and_stale_locks_are_taken(self):
        with helper.launch_lock(self.root):
            with self.assertRaises(helper.HelperError):
                with helper.launch_lock(self.root):
                    pass
        helper.lock_path(self.root).write_text(str(self.dead_pid()), encoding="utf-8")
        with helper.launch_lock(self.root):
            self.assertTrue(helper.lock_path(self.root).is_file())
        self.assertFalse(helper.lock_path(self.root).exists())

    def test_freshly_spawned_run_is_busy_before_it_writes_state(self):
        helper.save_meta(self.root, "r1", pid=os.getpid(), spawned_at=time.time())
        self.assertEqual(helper.busy_runs(self.root), ["r1"])
        self.write_state("r2", "paused", os.getpid())
        helper.save_meta(self.root, "r2", spawned_at=time.time())
        self.assertEqual(helper.busy_runs(self.root), ["r1", "r2"])
        helper.save_meta(self.root, "r1", spawned_at=time.time() - helper.SPAWN_GRACE_SECONDS - 1)
        self.assertEqual(helper.busy_runs(self.root), ["r2"])

    def test_unreadable_state_does_not_break_listing_or_launching(self):
        self.write_state("r1", "paused", self.dead_pid())
        helper.save_meta(self.root, "r1", tool="claude")
        (self.root / ".specify" / "workflows" / "runs" / "r1" / "state.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(helper.busy_runs(self.root), [])
        runs = helper.list_runs(self.root)
        self.assertEqual([(run["run_id"], run["status"]) for run in runs], [("r1", "unreadable")])

    def test_empty_lock_file_counts_as_held(self):
        helper.lock_path(self.root).parent.mkdir(parents=True, exist_ok=True)
        helper.lock_path(self.root).write_text("", encoding="utf-8")
        with self.assertRaises(helper.HelperError):
            with helper.launch_lock(self.root):
                pass
        self.assertTrue(helper.lock_path(self.root).is_file())

    def test_releasing_never_deletes_a_lock_taken_by_someone_else(self):
        with helper.launch_lock(self.root):
            helper.lock_path(self.root).unlink()
            helper.lock_path(self.root).write_text("other", encoding="utf-8")
        self.assertEqual(helper.lock_path(self.root).read_text(encoding="utf-8"), "other")
        self.assertEqual(list(helper.lock_path(self.root).parent.glob("*.tmp")), [])

    def test_an_old_lock_is_taken_over_without_leftovers(self):
        path = helper.lock_path(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(os.getpid()), encoding="utf-8")
        old = time.time() - helper.LOCK_STALE_SECONDS - 1
        os.utime(path, (old, old))
        with helper.launch_lock(self.root):
            pass
        self.assertFalse(path.exists())
        self.assertEqual(list(path.parent.glob("launch.*")), [])

    def test_ensure_idle(self):
        self.write_state("r1", "running", os.getpid())
        with self.assertRaises(helper.HelperError):
            helper.ensure_idle(self.root)
        helper.ensure_idle(self.root, ignore={"r1"})

    def test_live_running_run_is_not_recovered(self):
        self.write_state("r1", "running", os.getpid())
        with self.assertRaises(helper.HelperError):
            helper.recover_run(self.root, "r1")


class BranchTests(RepoTestCase):
    def test_commit_refuses_other_branch(self):
        self.run_action("feature", ORCH_RUN_ID="r1")
        self.git("switch", "-q", "main")
        (self.feature / "spec.md").write_text("spec", encoding="utf-8")
        with self.assertRaises(helper.HelperError):
            self.run_action("commit", ORCH_RUN_ID="r1", ORCH_MESSAGE="Add spec")

    def test_activate_restores_branch_and_pointer(self):
        self.run_action("feature", ORCH_RUN_ID="r1")
        self.git("switch", "-q", "main")
        (self.root / ".specify" / "feature.json").write_text('{"feature_directory": "specs/other"}', encoding="utf-8")
        self.assertTrue(helper.activate(self.root, "r1"))
        self.assertEqual(self.git("branch", "--show-current"), "002-thing")
        pointer = json.loads((self.root / ".specify" / "feature.json").read_text(encoding="utf-8"))
        self.assertEqual(pointer["feature_directory"], "specs/002-thing")


    def test_activate_refuses_to_carry_changes_to_another_branch(self):
        (self.root / "tracked.txt").write_text("a", encoding="utf-8")
        self.git("add", "tracked.txt")
        self.git("commit", "-q", "-m", "tracked")
        self.run_action("feature", ORCH_RUN_ID="r1")
        self.git("switch", "-q", "main")
        (self.root / "tracked.txt").write_text("changed", encoding="utf-8")
        with self.assertRaises(helper.HelperError):
            helper.activate(self.root, "r1")
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_activate_refuses_while_untracked_files_would_move_along(self):
        self.run_action("feature", ORCH_RUN_ID="r1")
        self.git("switch", "-q", "main")
        other = self.root / "specs" / "003-other"
        other.mkdir(parents=True)
        (other / "spec.md").write_text("other run's spec", encoding="utf-8")
        with self.assertRaises(helper.HelperError) as caught:
            helper.activate(self.root, "r1")
        self.assertIn("specs/", str(caught.exception))
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_pointer_is_written_like_spec_kit_and_never_committed(self):
        self.run_action("feature", ORCH_RUN_ID="r1")
        helper.activate(self.root, "r1")
        pointer = self.root / ".specify" / "feature.json"
        self.assertEqual(pointer.read_text(encoding="utf-8"), '{"feature_directory": "specs/002-thing"}\n')
        (self.feature / "spec.md").write_text("spec", encoding="utf-8")
        self.run_action("commit", ORCH_RUN_ID="r1", ORCH_MESSAGE="Add spec")
        self.assertNotIn(".specify/feature.json", self.git("show", "--name-only", "--format=", "HEAD"))
        self.assertEqual(helper.dirty_paths(self.root), [])

    def test_tracked_pointer_does_not_block_switching(self):
        self.git("add", "-f", ".specify/feature.json")
        self.git("commit", "-q", "-m", "old pointer")
        self.run_action("feature", ORCH_RUN_ID="r1")
        self.git("switch", "-q", "main")
        (self.root / ".specify" / "feature.json").write_text('{"feature_directory": "specs/x"}', encoding="utf-8")
        self.assertTrue(helper.activate(self.root, "r1"))
        self.assertEqual(self.git("branch", "--show-current"), "002-thing")

    def test_tracked_pointer_is_left_out_of_commits(self):
        self.git("add", "-f", ".specify/feature.json")
        self.git("commit", "-q", "-m", "old pointer")
        self.run_action("feature", ORCH_RUN_ID="r1")
        (self.root / ".specify" / "feature.json").write_text('{"feature_directory": "specs/elsewhere"}\n', encoding="utf-8")
        (self.feature / "spec.md").write_text("spec", encoding="utf-8")
        self.run_action("commit", ORCH_RUN_ID="r1", ORCH_MESSAGE="Add spec")
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "specs/002-thing/spec.md")

    def test_own_untracked_files_do_not_block_switching_back(self):
        self.run_action("feature", ORCH_RUN_ID="r1")
        (self.feature / "plan.md").write_text("plan", encoding="utf-8")
        self.git("switch", "-q", "main")
        self.assertTrue(helper.activate(self.root, "r1"))
        self.assertEqual(self.git("branch", "--show-current"), "002-thing")

    def test_unrelated_untracked_files_block_only_strict_switches(self):
        self.run_action("feature", ORCH_RUN_ID="r1")
        self.git("switch", "-q", "main")
        (self.root / "scratch.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(helper.HelperError):
            helper.activate(self.root, "r1")
        self.assertTrue(helper.activate(self.root, "r1", strict=False))

    def test_another_runs_files_block_even_when_tracked_and_modified(self):
        other = self.root / "specs" / "001-other"
        other.mkdir(parents=True)
        (other / "tasks.md").write_text("- [ ] T001", encoding="utf-8")
        self.git("add", "specs/001-other/tasks.md")
        self.git("commit", "-q", "-m", "other")
        helper.save_meta(self.root, "r0", dir="specs/001-other", branch="001-other")
        self.run_action("feature", ORCH_RUN_ID="r1")
        self.git("switch", "-q", "main")
        (other / "tasks.md").write_text("- [x] T001", encoding="utf-8")
        with self.assertRaises(helper.HelperError) as caught:
            helper.activate(self.root, "r1", strict=False)
        self.assertIn("r0", str(caught.exception))
        self.assertEqual(helper.foreign_runs(self.root, ["specs/001-other/tasks.md"]), {"r0": "specs/001-other"})

    def test_missing_branch_is_not_recreated(self):
        self.run_action("feature", ORCH_RUN_ID="r1")
        self.git("switch", "-q", "main")
        self.git("branch", "-D", "002-thing")
        with self.assertRaises(helper.HelperError):
            helper.activate(self.root, "r1")
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertNotIn("002-thing", self.git("branch"))

    def test_dirty_paths_are_relative_to_a_subfolder_project(self):
        project = self.root / "sub"
        (project / "specs" / "001-a").mkdir(parents=True)
        (project / "README.md").write_text("x", encoding="utf-8")
        self.git("add", "sub/README.md")
        self.git("commit", "-q", "-m", "sub")
        (project / "specs" / "001-a" / "spec.md").write_text("spec", encoding="utf-8")
        self.assertEqual(helper.dirty_paths(project), ["?? specs/"])
        self.assertEqual(helper.dirty_paths(project, "all"), ["?? specs/001-a/spec.md"])

    def test_feature_refuses_a_branch_left_by_another_run(self):
        self.git("branch", "002-thing")
        with self.assertRaises(helper.HelperError):
            self.run_action("feature", ORCH_RUN_ID="r2")
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_feature_branch_starts_from_base(self):
        self.git("switch", "-q", "-c", "elsewhere")
        self.git("commit", "-q", "--allow-empty", "-m", "not on main")
        self.run_action("feature", ORCH_BASE="main")
        self.assertEqual(self.git("log", "-1", "--format=%s"), "init")


class CliTests(RepoTestCase):
    def test_cli_arguments_and_exit_codes(self):
        script = Path(helper.__file__)
        ok = subprocess.run([sys.executable, str(script), "signoff-checklists"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(json.loads(ok.stdout), {"ticked": 0})
        bad = subprocess.run([sys.executable, str(script), "nope"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        missing = subprocess.run([sys.executable, str(script), "commit"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1)
        (self.root / "a.txt").write_text("a\n", encoding="utf-8")
        with_arg = subprocess.run(
            [sys.executable, str(script), "commit", "ORCH_MESSAGE=Empty"],
            cwd=self.root, capture_output=True, text=True,
        )
        self.assertEqual(json.loads(with_arg.stdout), {"committed": True, "sha": self.git("rev-parse", "--short", "HEAD")})
        self.assertNotIn(".specify/feature.json", self.git("show", "--name-only", "--format=", "HEAD"))


if __name__ == "__main__":
    unittest.main()
