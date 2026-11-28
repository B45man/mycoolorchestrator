# mycoolorchestrator

An `/orchestrate` command for Claude Code and GitHub Copilot CLI on Windows. It takes one feature request through GitHub Spec Kit, runs every step in its own fresh agent, stops for your approval after the spec, the plan and the tasks, commits per step and opens a pull request on Azure DevOps or GitHub at the end.

Supported setup, and nothing else: Windows, PowerShell 7 (`pwsh`), git repositories on Azure DevOps or GitHub (github.com).

```powershell
orchestrate start "add kelvin conversions in both directions, rejecting temperatures below absolute zero"
orchestrate status
orchestrate resume <run id>
```

Or from Claude Code / Copilot: `/orchestrate add kelvin conversions ...` and `/orchestrate what's next?`.

## How it works

Three layers:

- **[`orchestrate.py`](orchestrate.py)** is the orchestrator: a script you run in a terminal (`orchestrate`, installed as a PowerShell launcher). It checks the repository and the platform CLI, sets up Spec Kit and the constitution if needed, starts the workflow, shows each gate, takes your answers, runs revise and fix agents on request, and pushes and opens the pull request.
- **[`workflow/orchestrate.yml`](workflow/orchestrate.yml)** is the Spec Kit workflow it runs. Spec Kit's engine starts every agent step headless through `claude -p` or `copilot -p`, so each step has a clean context, and it keeps the run state so a run can be resumed from any later session. [`workflow/orchestrate_helper.py`](workflow/orchestrate_helper.py) does the deterministic steps inside it (branch, commits, checklist sign-off, phases, verify commands).
- **[`skill/SKILL.md`](skill/SKILL.md)** is a thin skill for when you'd rather talk to your AI tool: it calls the same script with `--json` and relays what it asks.

The flow:

1. specify → clarification questions + proposed checklist areas → **you answer**
2. clarify (applies your answers) → checklists → brief → **spec gate** → commit
3. plan (records build/test commands, in PowerShell syntax, in a `verify` block) → brief → **plan gate** → commit
4. tasks → analyze → brief → **tasks gate** → commit
5. For each phase in `tasks.md`: implement → run the verify commands in `pwsh` → up to 2 fix attempts → commit. A phase that keeps failing stops the run with its changes left uncommitted; you can retry, send instructions to a fix agent, or edit a file through a revise agent.
6. converge (review against spec, plan, tasks, constitution and checklists) → implement findings → verify with up to 2 fix attempts, up to 2 rounds → report → commit
7. The script asks once, then pushes and opens the PR with `az repos pr create` or `gh pr create`, depending on where `origin` points.

At each gate a headless agent writes a short brief (`specs/<feature>/orchestrator/brief-*.md`), so the gate shows a summary instead of whole documents. Feedback at a gate goes to a fresh revise agent, which also rewrites the brief. Everything the run produces lives in the target repo under `specs/<feature>/`. The run state lives in `.specify/workflows/runs/` and `.specify/orchestrate/`, both kept out of commits. A new run or resume is refused only while another workflow process is running (or was just started) in the same checkout; a launch lock (`.specify/orchestrate/launch.lock`) around that check keeps two calls from starting at the same moment. Switching to another run, or starting a new one, is refused while files that would move along to the other branch are uncommitted, for example the spec of a run still waiting at its spec gate.

## Install

Requirements: Windows, PowerShell 7, git, [uv](https://docs.astral.sh/uv/), for Azure DevOps repositories the Azure CLI with the `azure-devops` extension (`az extension add --name azure-devops`), for GitHub repositories the GitHub CLI (`gh`), and Claude Code or GitHub Copilot CLI.

```powershell
./install.ps1
```

The installer puts the `orchestrate` launcher in uv's tool folder (already on `PATH` when uv tools work) and writes the skill into `~/.claude/skills` and/or `~/.copilot/skills`, for each tool it finds on `PATH` (or only those passed with `--tools claude,copilot`). It warns about missing prerequisites, and installs the pinned Spec Kit version from [`tools.json`](tools.json) when Spec Kit is missing. Re-run it after `git pull`. `--uninstall` removes the skill from both tools.

| Tool | Status |
|---|---|
| Claude Code | Tested end to end (on Linux, before the Windows-only change) |
| GitHub Copilot CLI | Configured from its docs, not yet run |

## Permissions

Headless agents can't ask for permission. `tools.json` sets the variables Spec Kit passes to the CLI:

- **Claude:** `--permission-mode auto`
- **Copilot:** Spec Kit adds `--yolo` itself.

Change them there if you want something stricter or looser.

## Good to know

- The workflow commits with `git add -A`, so everything that isn't ignored ends up in the commits. Make sure the target repo's `.gitignore` covers build output before the first run.
- Spec Kit's own files (`.specify/`, including the constitution, and `.claude/skills/speckit-*/`) land in the spec commit unless the target repo ignores them. To keep them local, add `.specify/` and `.claude/skills/speckit-*/` to `.gitignore`; the runs then commit only `specs/<feature>/` and the code. This repository does that.
- The verify commands run one line at a time in `pwsh -NoProfile -NonInteractive`. A command that isn't found or times out (15 minutes per command, about 28 minutes for all of them together) stops the run instead of starting fix attempts. Output is captured through a file, so build servers that stay running (MSBuild nodes, compiler servers) don't hold the step open; MSBuild node reuse is switched off for these commands.
- Install the orchestrator outside the repository you run it on. It refuses to run from inside the target repo, because a phase could edit the running orchestrator.
- The plan gate runs the verify commands once on the current code and warns when one already fails there, before any phase depends on it.
- Tasks marked `[manual]` in `tasks.md` (for example testing on another machine) are skipped by the agents, don't count as open, and are listed at the end for you.
- When a verify command keeps failing, the failure shows whether it also fails on a clean checkout of the base branch, which helps separate pre-existing problems from problems in the feature. That clean checkout has no untracked or ignored files (restored packages, `.env`, local config), so compare both logs.
- Copilot has not been run end to end yet. Check its permission behaviour on the first run.
- Claude Code and Copilot must be installed as native executables (`claude.exe`, `copilot.exe`), not as npm `.cmd` shims: Spec Kit hands them multi-line prompts, which cmd.exe cuts off. The orchestrator refuses to start with a `.cmd` shim.

## Development

```powershell
cd tests; uv run --no-project --with pyyaml python -m unittest
```

The tests need git, `pwsh` and Spec Kit on `PATH`. They also run on Linux with PowerShell 7 installed (for example in the `mcr.microsoft.com/powershell` container), which is how they are run from the Bazzite side of the development machine.

- `test_helper.py` covers the helper script.
- `test_driver.py` drives `orchestrate.py` end to end (setup questions, gates, feedback, failure and fix, push to a local bare remote) on the real workflow engine with a fake agent.
- `test_workflow.py` runs the real workflow engine with a fake agent, which checks gates, loops, fix attempts and commits without spending tokens.
- `fixture/` is a tiny project for manual end-to-end runs.

See [PLAN.md](PLAN.md) for the design decisions and [RESEARCH.md](RESEARCH.md) for the facts they're based on.
