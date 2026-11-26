import json
import os
import re
from pathlib import Path

FEATURE = "specs/001-kelvin"

TASKS = """# Tasks

## Phase 1: Setup

- [ ] T001 Create kelvin module

## Phase 2: Core

- [ ] T002 Add kelvin conversions
- [ ] T003 Reject temperatures below absolute zero
"""

PLAN = """# Plan

## Verification commands

```verify
python3 -c "import pathlib,sys; sys.exit(0 if not pathlib.Path('broken').exists() else 1)"
```
"""


def tick_phase(tasks_path, phase):
    lines = tasks_path.read_text(encoding="utf-8").splitlines()
    inside = False
    out = []
    for line in lines:
        if line.startswith("## "):
            inside = line[3:].strip() == phase or phase == "*"
        if inside or phase == "*":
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
    if step == "specify":
        feature.mkdir(parents=True, exist_ok=True)
        (feature / "spec.md").write_text("# Spec\n\nKelvin conversions.\n", encoding="utf-8")
        (root / ".specify" / "feature.json").write_text(json.dumps({"feature_directory": FEATURE}), encoding="utf-8")
    elif step == "clarify-questions":
        (orchestrator / "clarify-questions.md").write_text("1. Round results? Recommended: no\n", encoding="utf-8")
    elif step == "checklist-proposal":
        (orchestrator / "checklist-proposal.md").write_text("security\n", encoding="utf-8")
    elif step == "clarify-encode":
        with (feature / "spec.md").open("a", encoding="utf-8") as handle:
            handle.write("\n## Clarifications\n\n" + args.splitlines()[-1] + "\n")
    elif step == "checklist-generate":
        (feature / "checklists").mkdir(exist_ok=True)
        (feature / "checklists" / "security.md").write_text("- [ ] CHK001 Inputs validated\n", encoding="utf-8")
    elif step == "plan":
        (feature / "plan.md").write_text(PLAN, encoding="utf-8")
    elif step == "tasks":
        (feature / "tasks.md").write_text(TASKS, encoding="utf-8")
    elif step == "analyze":
        (orchestrator / "analyze.md").write_text("No issues.\n", encoding="utf-8")
    elif step == "implement":
        phase = re.search(r"under '([^']+)'", args).group(1)
        tick_phase(feature / "tasks.md", phase)
        (root / f"impl-{phase.split(':')[0].replace(' ', '')}.txt").write_text(phase, encoding="utf-8")
        if phase.startswith("Phase 2"):
            (root / "broken").write_text("x", encoding="utf-8")
    elif step == "fix-build":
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
    elif step == "report":
        (orchestrator / "report.md").write_text("# Report\n", encoding="utf-8")
    else:
        raise SystemExit(f"fake agent has no behaviour for {step}")


if __name__ == "__main__":
    main()
