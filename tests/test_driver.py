import builtins
import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import orchestrate as driver
from test_workflow import convert

helper = driver.h
WORKFLOW_NAMES = ["orchestrate", "revise", "fix", "constitution"]


@unittest.skipUnless(shutil.which("specify") and shutil.which("uv") and shutil.which("pwsh"), "needs specify, uv and pwsh")
class DriverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="orchestrate-driver-"))
        self.root = self.tmp / "project"
        shutil.copytree(REPO / "fixture", self.root)
        self.workflow_dir = self.tmp / "workflow"
        self.workflow_dir.mkdir()
        shutil.copy(REPO / "workflow" / "orchestrate_helper.py", self.workflow_dir)
        workflows = {}
        for name in WORKFLOW_NAMES:
            definition = yaml.safe_load((REPO / "workflow" / f"{name}.yml").read_text(encoding="utf-8"))
            definition["steps"] = convert(definition["steps"])
            path = self.workflow_dir / f"{name}.yml"
            path.write_text(yaml.safe_dump(definition, sort_keys=False), encoding="utf-8")
            workflows[name] = path
        remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
        for command in (
            ["git", "init", "-q", "-b", "main"],
            ["git", "config", "user.name", "test"],
            ["git", "config", "user.email", "test@example.invalid"],
            ["git", "add", "-A"],
            ["git", "commit", "-q", "-m", "init"],
            ["git", "remote", "add", "origin", str(remote)],
            ["git", "push", "-q", "-u", "origin", "main"],
        ):
            subprocess.run(command, cwd=self.root, check=True)
        self.prs = []
        self.pr_failures = 0
        patches = [
            mock.patch.dict(helper.WORKFLOWS, workflows),
            mock.patch.object(helper, "platform_of", lambda url: "github"),
            mock.patch.object(driver, "check_platform", lambda root, platform: None),
            mock.patch.object(driver, "create_pr", self.fake_pr),
            mock.patch.object(driver, "POLL_SECONDS", 0.2),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_pr(self, root, platform, run_id, branch, base, title, report_path, dir_link):
        if self.pr_failures:
            self.pr_failures -= 1
            raise driver.blocked("gh pr create failed: network down")
        self.prs.append({"branch": branch, "base": base, "title": title})
        return "https://example.invalid/pr/1"

    def step(self, run_id=None, **answers):
        return driver.step(self.root, run_id, answers, "claude")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, check=True).stdout.strip()

    def agent_log(self):
        return (self.root / "fake-agent.log").read_text(encoding="utf-8").splitlines()

    def start_run(self):
        need = self.step(request="kelvin")
        self.assertEqual((need["need"], need.get("key")), ("question", "init_speckit"), need)
        need = self.step(request="kelvin", init_speckit="yes")
        self.assertEqual((need["need"], need.get("key")), ("question", "constitution"), need)
        need = self.step(request="kelvin", init_speckit="yes", constitution="")
        self.assertEqual(need["need"], "questions", need)
        return need

    def approve_until_finish(self, run_id, need):
        while need["need"] == "approval":
            need = self.step(run_id, verdict="approve")
        return need

    def test_full_run_with_feedback_and_push(self):
        need = self.start_run()
        run_id = need["run_id"]
        self.assertEqual(need["focus"], ["security"])
        self.assertIn("Round results?", need["questions"])
        self.assertEqual(need["assumptions"], "- One repository per page.")
        self.assertIn("constitution", self.agent_log())
        constitution = (self.root / ".specify/memory/constitution.md").read_text(encoding="utf-8")
        self.assertTrue(constitution.startswith("# Tempconv Constitution"), constitution)
        need = self.step(run_id, clarify_answers="1: no rounding")
        self.assertEqual((need["need"], need["gate"]), ("approval", "review-spec"), need)
        self.assertEqual(need["brief"], "Brief for brief-spec")
        self.assertFalse(need["split"], "the copied split instruction is not a split")
        self.assertNotIn("Proposed split", (self.root / "specs/001-kelvin/spec.md").read_text(encoding="utf-8"))
        self.assertEqual(need["constitution"], ".specify/memory/constitution.md")
        self.assertTrue(any(entry.startswith(".specify/memory/") for entry in need["also_committed"]), need)
        need = self.step(run_id, verdict="feedback", feedback="Mention the kelvin symbol")
        self.assertEqual((need["need"], need["gate"]), ("approval", "review-spec"), need)
        self.assertEqual(need["brief"], "Revised brief")
        self.assertEqual(need["notes"], ["Revise changed: specs/001-kelvin/spec.md"])
        spec = (self.root / "specs/001-kelvin/spec.md").read_text(encoding="utf-8")
        self.assertIn("Revised: Mention the kelvin symbol", spec)
        self.assertIn("1: no rounding", spec)
        need = self.step(run_id, verdict="approve")
        self.assertEqual(need["gate"], "review-plan", need)
        self.assertEqual(len(need["verify"]), 1)
        self.assertTrue(need["baseline"]["ok"], need)
        need = self.step(run_id, verdict="approve")
        self.assertEqual(need["gate"], "review-tasks", need)
        self.assertEqual(need["options"], ["approve", "resolve", "feedback", "stop"])
        need = self.step(run_id, verdict="resolve")
        self.assertEqual((need["gate"], need["notes"]), ("review-tasks", ["Revise changed: specs/001-kelvin/tasks.md"]), need)
        self.assertIn("Resolve every finding", (self.root / "specs/001-kelvin/tasks.md").read_text(encoding="utf-8"))
        need = self.approve_until_finish(run_id, need)
        self.assertEqual(need["need"], "finish", need)
        self.assertEqual(need["title"], "Kelvin conversions")
        self.assertEqual(need["manual_tasks"], ["T005 [manual] Try it on a Windows machine"])
        self.assertIn("Implement Phase 2: Core", " ".join(need["commits"]))
        self.assertTrue((self.root / "specs/001-kelvin/checklists/security.md").is_file())
        need = self.step(run_id, push="yes")
        self.assertEqual(need, {"need": "done", "run_id": run_id, "url": "https://example.invalid/pr/1",
                                "message": "Pushed and pull request opened."})
        self.assertEqual(self.prs, [{"branch": "001-kelvin", "base": "main", "title": "Kelvin conversions"}])
        self.assertIn("refs/heads/001-kelvin", self.git("ls-remote", "origin"))
        self.assertEqual(driver.status_need(self.root)["runs"], [])
        self.git("switch", "-q", "main")
        self.git("branch", "-D", "001-kelvin")
        (self.root / "scratch.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.step(run_id)["need"], "done")
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertNotIn("001-kelvin", self.git("branch"))

    def test_declining_push_keeps_the_run_listed(self):
        need = self.start_run()
        run_id = need["run_id"]
        need = self.approve_until_finish(run_id, self.step(run_id, clarify_answers=""))
        need = self.step(run_id, push="no")
        self.assertEqual(need["need"], "done", need)
        runs = driver.status_need(self.root)["runs"]
        self.assertEqual([(run["run_id"], run["waiting_for"]) for run in runs], [(run_id, "push and pull request")])
        self.assertEqual(self.step(run_id)["need"], "finish")
        self.assertEqual(helper.busy_runs(self.root), [], "a finished run must not block a new one")

    def test_failed_phase_fixed_through_fix_workflow(self):
        path = helper.WORKFLOWS["orchestrate"]
        path.write_text(path.read_text(encoding="utf-8").replace("FAKE_STEP: fix-build", "FAKE_STEP: fix-noop"), encoding="utf-8")
        need = self.start_run()
        run_id = need["run_id"]
        need = self.approve_until_finish(run_id, self.step(run_id, clarify_answers=""))
        self.assertEqual((need["need"], need["step"]), ("failure", "require-green"), need)
        self.assertIn("pathlib.Path('broken')", need["failed_command"])
        self.assertTrue(need["log_tail"])
        self.assertEqual((need["on_base"]["checked"], need["on_base"]["fails_on_base"]), (True, False), need)
        need = self.step(run_id, action="fix")
        self.assertEqual(need["need"], "failure")
        self.assertTrue(need["notes"][0].startswith("Invalid answer"), need)
        plan = "specs/001-kelvin/plan.md"
        need = self.step(run_id, action="revise", file=plan, feedback="Keep the verify command")
        self.assertEqual((need["need"], need["step"]), ("failure", "require-green"), need)
        self.assertIn("Revised: Keep the verify command", (self.root / plan).read_text(encoding="utf-8"))
        need = self.step(run_id, action="fix", instructions="Delete the file named broken")
        self.assertEqual(need["need"], "finish", need)
        self.assertIn("fix", self.agent_log())

    def test_pull_request_failure_can_be_retried(self):
        need = self.start_run()
        run_id = need["run_id"]
        self.approve_until_finish(run_id, self.step(run_id, clarify_answers=""))
        self.pr_failures = 1
        need = self.step(run_id, push="yes")
        self.assertEqual(need["need"], "blocked")
        self.assertIn("network down", need["message"])
        self.assertEqual([run["run_id"] for run in driver.status_need(self.root)["runs"]], [run_id])
        need = self.step(run_id)
        self.assertEqual(need["need"], "finish")
        self.assertIn("already pushed", need["notes"][0])
        need = self.step(run_id, push="yes")
        self.assertEqual((need["need"], need["url"]), ("done", "https://example.invalid/pr/1"))
        self.assertEqual(self.step(run_id)["message"], "The pull request is open.")

    def test_invalid_verdict_repeats_the_gate(self):
        need = self.start_run()
        run_id = need["run_id"]
        self.step(run_id, clarify_answers="")
        need = self.step(run_id, verdict="feedback", feedback="  ")
        self.assertEqual((need["need"], need["gate"]), ("approval", "review-spec"))
        self.assertTrue(need["notes"][0].startswith("Invalid answer"))
        self.assertNotIn("revise", self.agent_log())

    def test_failed_resume_launch_is_reported(self):
        need = self.start_run()
        run_id = need["run_id"]
        self.step(run_id, clarify_answers="")
        with mock.patch.object(helper, "resume_args", lambda rid, inputs: ["specify", "workflow", "resume", "no-such-run", "--json"]):
            need = self.step(run_id, verdict="approve")
        self.assertEqual(need["need"], "blocked", need)
        self.assertIn("failed before it changed anything", need["message"])

    def test_interrupted_run_is_recovered_as_failure(self):
        runs = self.root / ".specify" / "workflows" / "runs" / "dead1"
        runs.mkdir(parents=True)
        (runs / "state.json").write_text('{"workflow_id": "orchestrate", "status": "running", "inputs": {}}', encoding="utf-8")
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        helper.save_meta(self.root, "dead1", pid=process.pid, tool="claude")
        (self.root / ".specify" / "orchestrate" / "dead1-stream.log").write_text(
            f"old output\n{helper.SPAWN_MARKER}now\nlast words\n", encoding="utf-8")
        state = runs / "state.json"
        state.write_text(state.read_text(encoding="utf-8").replace('"inputs"', '"current_step_id": "implement", "inputs"'), encoding="utf-8")
        need = self.step("dead1")
        self.assertEqual(need["need"], "failure", need)
        self.assertIn("Interrupted", need["error"])
        self.assertEqual((need["step"], need["log_tail"]), ("implement", ["last words"]))
        self.assertEqual(driver.status_need(self.root)["runs"][0]["waiting_for"], "failed at implement")

    def test_installed_inside_the_target_repo_is_refused(self):
        with mock.patch.object(driver, "HOME", self.root / "tools" / "orchestrator"):
            need = self.step(request="kelvin")
        self.assertEqual(need["need"], "blocked")
        self.assertIn("inside this repository", need["message"])

    def test_a_held_launch_lock_blocks_a_second_launch(self):
        need = self.start_run()
        run_id = need["run_id"]
        self.step(run_id, clarify_answers="")
        with helper.launch_lock(self.root):
            need = self.step(run_id, verdict="approve")
        self.assertEqual(need["need"], "blocked", need)
        self.assertIn("another orchestrate call", need["message"])
        self.assertEqual(self.step(run_id)["gate"], "review-spec")

    def test_stash_is_reported_and_kept(self):
        (self.root / "tempconv.py").write_text("changed\n", encoding="utf-8")
        need = self.step(request="kelvin", dirty="stash")
        self.assertEqual((need["need"], need["key"]), ("question", "init_speckit"))
        self.assertIn("orchestrate: before kelvin", self.git("stash", "list"))
        need = self.step(request="kelvin", dirty="stash", init_speckit="yes", constitution="")
        self.assertEqual(need["need"], "questions", need)
        self.assertIn("git stash pop", " ".join(need["notes"]))

    def test_cmd_shim_is_blocked(self):
        with mock.patch.object(driver.shutil, "which", lambda name: "C:/npm/claude.cmd" if name == "claude" else shutil.which(name)):
            need = self.step(request="kelvin")
        self.assertEqual(need["need"], "blocked")
        self.assertIn(".cmd shim", need["message"])

    def test_dirty_tree_abort_and_busy_run(self):
        (self.root / "tempconv.py").write_text("changed\n", encoding="utf-8")
        need = self.step(request="kelvin")
        self.assertEqual((need["need"], need["key"]), ("question", "dirty"))
        self.assertEqual(self.step(request="kelvin", dirty="abort")["need"], "stopped")
        self.git("checkout", "--", "tempconv.py")
        runs = self.root / ".specify" / "workflows" / "runs" / "busy1"
        runs.mkdir(parents=True)
        (runs / "state.json").write_text('{"workflow_id": "orchestrate", "status": "running"}', encoding="utf-8")
        helper.save_meta(self.root, "busy1", pid=__import__("os").getpid())
        need = self.step(request="kelvin")
        self.assertEqual(need["need"], "blocked")
        self.assertIn("busy1", need["message"])

    def test_another_runs_spec_files_block_a_new_start(self):
        need = self.start_run()
        first = need["run_id"]
        need = self.step(request="second")
        self.assertEqual(need["need"], "blocked", need)
        self.assertIn(first, need["message"])
        self.assertIn("uncommitted files", need["message"])

    def test_answers_are_coerced_to_text(self):
        path = self.tmp / "answers.json"
        path.write_text('{"push": true, "checklist_focus": ["a", "b"], "feedback": 1, "title": null}', encoding="utf-8")
        self.assertEqual(driver.load_answers(str(path)), {"push": "True", "checklist_focus": "a, b", "feedback": "1", "title": None})

    def test_closed_stdin_ends_the_session_cleanly(self):
        def closed(prompt=""):
            raise EOFError
        err = io.StringIO()
        with mock.patch.object(builtins, "input", closed), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err), mock.patch.object(driver.Path, "cwd", lambda: self.root):
            self.assertEqual(driver.main(["--tool", "claude", "start", "kelvin"]), 1)
        self.assertIn("no more input", err.getvalue())

    def test_interactive_session_until_stop(self):
        replies = iter(["y", "", "", "", "s"])
        out = io.StringIO()
        with mock.patch.object(builtins, "input", lambda prompt="": next(replies)), contextlib.redirect_stdout(out):
            code = driver.interactive(self.root, None, {"request": "kelvin"}, "claude")
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("Brief for brief-spec", out.getvalue())
        self.assertIn("stays paused at review-spec", out.getvalue())


class OpenPrTests(unittest.TestCase):
    def fake_run(self, stdout, code=0):
        return lambda root, *args, check=False: subprocess.CompletedProcess(args, code, stdout, "")

    def test_only_an_open_pull_request_is_reused(self):
        with mock.patch.object(driver, "run", self.fake_run('{"url": "https://x/pr/1", "state": "OPEN"}')):
            self.assertEqual(driver.open_pr_url(Path("."), "b"), "https://x/pr/1")
        with mock.patch.object(driver, "run", self.fake_run('{"url": "https://x/pr/1", "state": "MERGED"}')):
            self.assertEqual(driver.open_pr_url(Path("."), "b"), "")
        with mock.patch.object(driver, "run", self.fake_run("", 1)):
            self.assertEqual(driver.open_pr_url(Path("."), "b"), "")


class UsageLimitTests(unittest.TestCase):
    def test_usage_limit_in_the_log_is_reported(self):
        summary = {"failure": {"step": "implement", "error": "Command exited with code 1"},
                   "log_tail": ["work", "You've hit your 5-hour limit · resets 5:10pm", "{"]}
        need = driver.failure_need(Path("."), "r1", summary)
        self.assertIn("5-hour limit", need["usage_limit"])
        self.assertIn("retry", need["notes"][0])

    def test_plain_failure_has_no_usage_limit(self):
        need = driver.failure_need(Path("."), "r1", {"failure": {"step": "implement"}, "log_tail": ["boom"]})
        self.assertNotIn("usage_limit", need)


class GroupPathsTests(unittest.TestCase):
    def test_short_lists_stay_as_they_are(self):
        self.assertEqual(driver.group_paths(["a.md", ".specify/x/y.md"]), ["a.md", ".specify/x/y.md"])

    def test_long_lists_are_grouped_by_folder(self):
        paths = [f".claude/skills/s{index}/SKILL.md" for index in range(9)] + [".specify/memory/constitution.md", "README.md"]
        self.assertEqual(driver.group_paths(paths), [".claude/skills/ (9 files)", ".specify/memory/constitution.md", "README.md"])


class AzureDescriptionTests(unittest.TestCase):
    def test_short_report_is_unchanged(self):
        self.assertEqual(driver.azure_description("# T\n\nbody", "specs/x/"), "# T\n\nbody")

    def test_long_report_is_cut_to_the_limit_with_a_link(self):
        text = driver.azure_description("x" * 5000, "specs/x/")
        self.assertEqual(len(text), driver.AZURE_DESCRIPTION_LIMIT)
        self.assertTrue(text.endswith("(Shortened; the full report is in specs/x/)"))


if __name__ == "__main__":
    unittest.main()
