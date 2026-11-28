import json
import os
import re
import sys
from pathlib import Path

FEATURE = "specs/001-kelvin"

TASKS = """# Tasks

## Phase 1: Setup

- [ ] T001 Create kelvin module

## Phase 2: Core

- [ ] T002 Add kelvin conversions
- [ ] T003 Reject temperatures below absolute zero
- [ ] T005 [manual] Try it on a Windows machine
"""

PLAN = """# Plan

## Verification commands

```verify
& "{python}" -c "import pathlib,sys; sys.exit(0 if not pathlib.Path('broken').exists() else 1)"
```
"""


def tick_phase(tasks_path, phase):
    lines = tasks_path.read_text(encoding="utf-8").splitlines()
    inside = False
    out = []
    for line in lines:
        if line.startswith("## "):
            inside = line[3:].strip() == phase or phase == "*"
        if (inside or phase == "*") and "[manual]" not in line:
            line = re.sub(r"^- \[ \]", "- [X]", line)
        out.append(line)
    tasks_path.write_text("\n".join(out) + "\n", encoding="utf-8")


def log(root, step):
    with (root / "fake-agent.log").open("a", encoding="utf-8") as handle:
        handle.write(step + "\n")


def main():
    root = Path.cwd()
    step = os.environ["FAKE_STEP"]
    args = os.environ.get("FAKE_ARGS", "")
    feature = root / FEATURE
    orchestrator = feature / "orchestrator"
    log(root, step)
    if os.environ.get("FAKE_FAIL_STEP") == step:
        raise SystemExit(f"{step} failed on purpose")
    if step == "specify":
        feature.mkdir(parents=True, exist_ok=True)
        request = args.split("\n\n", 1)
        leaked = request[1].replace(" ", "\n", 3) if len(request) > 1 else ""
        (feature / "spec.md").write_text(
            f"# Spec\n\n**Input**: User description: \"{request[0]} {leaked}\"\n\nKelvin conversions.\n\n"
            "## Assumptions\n\n- One repository per page.\n\n## Success Criteria\n\n- Fast.\n",
            encoding="utf-8",
        )
        (root / ".specify" / "feature.json").write_text(json.dumps({"feature_directory": FEATURE}), encoding="utf-8")
    elif step == "clarify-questions":
        (orchestrator / "clarify-questions.md").write_text("1. Round results? Recommended: no\n", encoding="utf-8")
    elif step == "checklist-proposal":
        (orchestrator / "checklist-proposal.md").write_text("security: inputs come from users\n", encoding="utf-8")
    elif step == "clarify-encode":
        with (feature / "spec.md").open("a", encoding="utf-8") as handle:
            handle.write("\n## Clarifications\n\n" + args.splitlines()[-1] + "\n")
    elif step == "checklist-generate":
        (feature / "checklists").mkdir(exist_ok=True)
        (feature / "checklists" / "security.md").write_text("- [ ] CHK001 Inputs validated\n", encoding="utf-8")
    elif step == "plan":
        (feature / "plan.md").write_text(PLAN.replace("{python}", sys.executable), encoding="utf-8")
    elif step == "tasks":
        (feature / "tasks.md").write_text(TASKS, encoding="utf-8")
    elif step == "analyze":
        (orchestrator / "analyze.md").write_text("No issues.\n", encoding="utf-8")
    elif step == "implement":
        phase = re.search(r"under the heading '([^']+)'", args).group(1)
        tick_phase(feature / "tasks.md", phase)
        (root / f"impl-{phase.split(':')[0].replace(' ', '')}.txt").write_text(phase, encoding="utf-8")
        if phase.startswith("Phase 2"):
            (root / "broken").write_text("x", encoding="utf-8")
    elif step in ("fix-build", "review-fix-build"):
        broken = root / "broken"
        if broken.exists():
            broken.unlink()
    elif step == "fix-noop":
        pass
    elif step in ("converge", "last-converge"):
        tasks = feature / "tasks.md"
        if "## Convergence" not in tasks.read_text(encoding="utf-8"):
            with tasks.open("a", encoding="utf-8") as handle:
                handle.write("\n## Convergence\n\n- [ ] T004 Document kelvin range\n")
    elif step == "implement-review":
        tick_phase(feature / "tasks.md", "*")
        if os.environ.get("FAKE_BREAK_REVIEW"):
            (root / "broken").write_text("x", encoding="utf-8")
    elif step == "report":
        (orchestrator / "report.md").write_text("# Kelvin conversions\n\n## Summary\n\n- Kelvin\n", encoding="utf-8")
    elif step.startswith("brief-"):
        (orchestrator / f"{step}.md").write_text(f"Brief for {step}\n", encoding="utf-8")
    elif step == "revise":
        target = re.search(r"reviewed (\S+) and", args).group(1)
        with (root / target).open("a", encoding="utf-8") as handle:
            handle.write("\nRevised: " + args.split("Feedback:\n", 1)[1].strip() + "\n")
        brief = re.search(r"\(([^)]*brief-[^)]*\.md)\)", args)
        if brief:
            (root / brief.group(1)).write_text("Revised brief\n", encoding="utf-8")
    elif step == "fix":
        broken = root / "broken"
        if broken.exists():
            broken.unlink()
    elif step == "constitution":
        path = root / ".specify" / "memory" / "constitution.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<!--\nSync Impact Report\nVersion: 1.0.0\n-->\n# Tempconv Constitution\n\nTests first.\n", encoding="utf-8")
    else:
        raise SystemExit(f"fake agent has no behaviour for {step}")


if __name__ == "__main__":
    main()
