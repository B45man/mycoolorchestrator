# mycoolorchestrator

An `/orchestrate` command for AI coding tools. It takes one feature request through GitHub Spec Kit, runs every step in its own fresh agent, stops for your approval after the spec, the plan and the tasks, commits per step and opens a PR at the end.

```text
/orchestrate add kelvin conversions in both directions, rejecting temperatures below absolute zero
/orchestrate what's next?
```

## How it works

The orchestration is a Spec Kit workflow, [`workflow/orchestrate.yml`](workflow/orchestrate.yml). Spec Kit's workflow engine runs each agent step headless through your tool's CLI (`claude -p`, `codex exec`, `copilot -p`, ...), so every step starts with a clean context. It also keeps the run's state, which means a run can be resumed from any later session.

1. specify → clarification questions + proposed checklist areas → **you answer**
2. clarify (applies your answers) → checklists → **spec gate** → commit
3. plan (records build/test commands in a `verify` block) → **plan gate** → commit
4. tasks → analyze → **tasks gate** → commit
5. For each phase in `tasks.md`: implement → run the verify commands → up to 2 fix attempts → commit. A phase that keeps failing stops the run with its changes left uncommitted.
6. converge (review against spec, plan, tasks, constitution and checklists) → implement findings, up to 2 rounds → report → commit
7. Back in your session: confirm, then push and open the PR.

The [`skill/SKILL.md`](skill/SKILL.md) skill is the part you talk to. It prepares the run (git state, PR platform CLI, base branch, Spec Kit setup, constitution), relays gates and questions, sends gate feedback to a fresh revise agent, and pushes at the end. Everything the run produces lives in the target repo under `specs/<feature>/`. The run state lives in `.specify/workflows/runs/`, which is kept out of commits.

## Install

Requirements: [uv](https://docs.astral.sh/uv/), git, and at least one supported tool.

```bash
./install.sh            # Linux/macOS
./install.ps1           # Windows PowerShell
```

The installer writes the skill into every supported tool it finds on `PATH` (or only those passed with `--tools claude,codex`). If Spec Kit is missing, it installs the pinned version from [`tools.json`](tools.json). Re-run it after `git pull`. `--uninstall` removes the skill again.

| Tool | Status |
|---|---|
| Claude Code | Tested end to end |
| Codex, Copilot CLI, Gemini CLI, Cursor CLI | Configured from their docs, not yet run |

## Permissions

Headless agents can't ask for permission. Per tool, `tools.json` sets the variables Spec Kit passes to the CLI:

- **Claude:** `--permission-mode auto`
- **Codex:** `-s workspace-write`
- **Gemini:** `--approval-mode auto_edit`
- **Copilot and Cursor:** Spec Kit adds `--yolo` and `--force` itself.

Change them there if you want something stricter or looser.

## Good to know

- The workflow commits with `git add -A`, so everything that isn't ignored ends up in the commits. Make sure the target repo's `.gitignore` covers build output before the first run.
- Only Claude Code has been run end to end. For the other tools, check the permission flags in `tools.json` on the first run.

## Development

```bash
cd tests && uv run --no-project --with pyyaml python -m unittest
```

- `test_helper.py` covers the helper script.
- `test_workflow.py` runs the real workflow engine with a fake agent, which checks gates, loops, fix attempts and commits without spending tokens.
- `fixture/` is a tiny project for manual end-to-end runs.

See [PLAN.md](PLAN.md) for the design decisions and [RESEARCH.md](RESEARCH.md) for the facts they're based on.
