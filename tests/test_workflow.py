import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = REPO / "workflow" / "orchestrate.yml"
FAKE = Path(__file__).resolve().parent / "fake_agent.py"
VERDICTS = ["questions_verdict", "spec_verdict", "plan_verdict", "tasks_verdict"]


def convert(steps):
    converted = []
    for step in steps:
        kind = step.get("type", "command")
        if kind in ("command", "prompt"):
            args = step.get("prompt") or step.get("input", {}).get("args", "")
            converted.append({
                "id": step["id"],
                "type": "shell",
                "env": {"FAKE_STEP": step["id"], "FAKE_ARGS": args},
                "run": f'"{sys.executable}" "{FAKE}"',
            })
            continue
        step = dict(step)
        for key in ("steps", "then", "else"):
            if key in step:
                step[key] = convert(step[key])
        converted.append(step)
    return converted


def specify(root, *args):
    return subprocess.run(["specify", "workflow", *args], cwd=root, capture_output=True, text=True)


@unittest.skipUnless(shutil.which("specify") and shutil.which("uv"), "needs specify and uv")
class WorkflowFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="orchestrate-flow-"))
        self.root = self.tmp / "project"
        shutil.copytree(REPO / "fixture", self.root)
        definition = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        definition["steps"] = convert(definition["steps"])
        workflow_dir = self.tmp / "workflow"
        workflow_dir.mkdir()
        shutil.copy(REPO / "workflow" / "orchestrate_helper.py", workflow_dir)
        self.workflow = workflow_dir / "orchestrate.yml"
        self.workflow.write_text(yaml.safe_dump(definition, sort_keys=False), encoding="utf-8")
        for command in (
            ["git", "init", "-q", "-b", "main"],
            ["git", "config", "user.name", "test"],
            ["git", "config", "user.email", "test@example.invalid"],
            ["git", "add", "-A"],
            ["git", "commit", "-q", "-m", "init"],
        ):
            subprocess.run(command, cwd=self.root, check=True)
        (self.root / ".specify").mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_workflow(self, *inputs):
        args = ["run", str(self.workflow), "--json", "--input", "spec=kelvin"]
        for item in inputs:
            args += ["--input", item]
        return specify(self.root, *args)

    def git_log(self):
        out = subprocess.run(["git", "log", "--format=%s"], cwd=self.root, capture_output=True, text=True, check=True)
        return out.stdout.splitlines()

    def agent_log(self):
        return (self.root / "fake-agent.log").read_text(encoding="utf-8").splitlines()

    def test_full_run_with_preapproved_gates(self):
        result = self.run_workflow(
            "clarify_answers=Q1: no rounding",
            "checklist_focus=security",
            *[f"{name}=approve" for name in VERDICTS],
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.git_log(), [
            "Add implementation report for 001-kelvin",
            "Address review findings for 001-kelvin",
            "Implement Phase 2: Core",
            "Implement Phase 1: Setup",
            "Add tasks for 001-kelvin",
            "Add plan for 001-kelvin",
            "Add spec for 001-kelvin",
            "init",
        ])
        branch = subprocess.run(["git", "branch", "--show-current"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(branch.stdout.strip(), "001-kelvin")
        steps = self.agent_log()
        self.assertEqual(steps.count("fix-build"), 1)
        self.assertEqual(steps.count("implement"), 2)
        self.assertIn("implement-review", steps)
        checklist = (self.root / "specs/001-kelvin/checklists/security.md").read_text(encoding="utf-8")
        self.assertIn("- [x] CHK001", checklist)
        spec = (self.root / "specs/001-kelvin/spec.md").read_text(encoding="utf-8")
        self.assertIn("Q1: no rounding", spec)
        tracked = subprocess.run(["git", "ls-files"], cwd=self.root, capture_output=True, text=True).stdout
        self.assertNotIn(".specify/workflows/runs", tracked)

    def test_pauses_at_first_gate_and_resumes(self):
        result = self.run_workflow()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        state = json.loads(result.stdout)
        self.assertEqual(state["status"], "paused")
        self.assertEqual(self.agent_log(), ["specify", "clarify-questions", "checklist-proposal"])
        resumed = specify(self.root, "resume", state["run_id"], "--json", "--input", "questions_verdict=approve")
        self.assertEqual(json.loads(resumed.stdout)["status"], "paused", resumed.stdout + resumed.stderr)
        self.assertNotIn("clarify-encode", self.agent_log())
        self.assertNotIn("checklist-generate", self.agent_log())
        self.assertEqual(self.git_log(), ["init"])

    def test_review_findings_get_fix_attempts(self):
        text = self.workflow.read_text(encoding="utf-8")
        text = re.sub(r"^( +)FAKE_STEP: implement-review$", r"\g<0>\n\1FAKE_BREAK_REVIEW: '1'", text, flags=re.M)
        self.workflow.write_text(text, encoding="utf-8")
        result = self.run_workflow(*[f"{name}=approve" for name in VERDICTS])
        self.assertEqual(json.loads(result.stdout)["status"], "completed", result.stdout + result.stderr)
        self.assertEqual(self.agent_log().count("review-fix-build"), 1)
        self.assertIn("Address review findings for 001-kelvin", self.git_log())

    def test_persistent_build_failure_fails_the_run(self):
        text = self.workflow.read_text(encoding="utf-8")
        self.workflow.write_text(text.replace("FAKE_STEP: fix-build", "FAKE_STEP: fix-noop"), encoding="utf-8")
        result = self.run_workflow(*[f"{name}=approve" for name in VERDICTS])
        self.assertNotEqual(json.loads(result.stdout or "{}").get("status"), "completed", result.stdout + result.stderr)
        self.assertIn("Implement Phase 1: Setup", self.git_log())
        self.assertNotIn("Implement Phase 2: Core", self.git_log())
        self.assertEqual(self.agent_log().count("fix-noop"), 2)
        run_id = json.loads(result.stdout)["run_id"]
        (self.root / "broken").unlink()
        resumed = specify(self.root, "resume", run_id, "--json")
        self.assertEqual(json.loads(resumed.stdout)["status"], "completed", resumed.stdout + resumed.stderr)
        self.assertEqual(self.agent_log().count("fix-noop"), 2)
        self.assertIn("Implement Phase 2: Core", self.git_log())


if __name__ == "__main__":
    unittest.main()
