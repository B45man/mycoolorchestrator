# Plan

`/orchestrate <short feature description>` takes one feature request through GitHub Spec Kit. Each step runs in its own agent, and every step passes on what the next one needs. The orchestrator is installed per machine and works in any project and with any supported AI coding tool.

## Architecture (decided 2026-11-26, after the research spike)

The original design assumed the orchestrator would start subagents itself and keep its own state file. During the spike it turned out that Spec Kit 1.4 ships a workflow engine: YAML steps, gates, loops, persisted and resumable runs, and headless dispatch to each tool's CLI. The design was rebuilt on top of it:

- **`workflow/orchestrate.yml`** is the orchestration: every agent step is a fresh headless agent (`claude -p` or `copilot -p`).
- **`orchestrate.py`** is the orchestrator (decided 2026-11-27): a script that does preparation, gates, gate feedback, failures, status, push and PR, interactively in a terminal or as JSON for the skill. Gate summaries come from headless brief steps in the workflow, so the orchestrator needs no LLM.
- **`skill/SKILL.md`** is a thin wrapper around `orchestrate --json` for talking to it through Claude Code or Copilot.
- **`workflow/orchestrate_helper.py`** does the deterministic work: feature branch, commits, checklist sign-off, phase tracking, verify commands, busy check.
- **`tools.json`** holds the per-tool data for Claude Code and Copilot: Spec Kit integration key, skills folder, headless permission flags.

What changed compared to the decisions below, and why:

- **No own `state.json` or handoff files.** The run state is Spec Kit's `.specify/workflows/runs/<id>/state.json`, which also stores every answer as a run input. Handoff between steps goes through the Spec Kit files themselves plus `specs/<feature>/orchestrator/` (questions, verify log, analysis, report).
- **Helpers are one Python script instead of a bash and a PowerShell copy.** Workflow shell steps run through `cmd.exe` on Windows, so the workflow calls the helper through `uv run python` (uv is already required by Spec Kit). `install.ps1` is a thin wrapper around `install.py` for the same reason.
- **Permissions are not inherited from the session.** Headless agents can't ask, so `tools.json` sets a permission mode per tool.
- **Gate feedback leaves the run paused.** A gate verdict input stays set inside loops, so feedback rounds can't loop inside the workflow. A separate `revise.yml` run applies feedback while the main run waits at its gate.
- **Review is `/speckit.converge`.** It checks the implementation against spec, plan and tasks (plus the constitution and checklists through its arguments) and appends gaps as tasks, which are implemented and verified (with up to 2 fix attempts) in at most 2 rounds.
- **Branches come from the helper.** Core Spec Kit no longer creates git branches, so the helper creates one named after the feature folder.

## Scope (narrowed 2026-11-26)

Windows only, PowerShell 7 (`pwsh`), Azure DevOps and GitHub as the only git hosts and PR platforms (detected from `origin`, so the user is never asked), and Claude Code plus GitHub Copilot CLI as the only tools. Linux support, `install.sh`, the PR platform question and Codex, Gemini CLI and Cursor were dropped. The helper stays a single Python script run through uv (Spec Kit needs uv anyway); the verify commands run in `pwsh`, and process handling uses Windows APIs (`tasklist`, `taskkill`, detached process flags).

## Flow

1. **Setup**
   - If Spec Kit is missing: ask, then run `specify init --here --integration <key>` with the pinned Spec Kit version.
   - Detect the platform from `origin` (Azure DevOps or GitHub, anything else stops) and check that its CLI (`az` with the `azure-devops` extension, or `gh`) is logged in. Stop until it works.
   - If there is no constitution: say so and ask whether the user has input (e.g. documentation links), or an agent should scan the repo and draft one.
2. **Spec**: `/speckit.specify`, then `/speckit.clarify` (the orchestrator relays the questions to the user). An agent proposes checklist domains for `/speckit.checklist`, which the user confirms. **Gate:** spec approval, then commit.
3. **Plan**: `/speckit.plan`. `plan.md` records the project's build, test and lint commands. **Gate:** plan approval, then commit.
4. **Tasks**: `/speckit.tasks`, then `/speckit.analyze`. **Gate:** tasks approval, then commit.
5. **Implement**: one agent per phase in `tasks.md`.
   - After each phase, run the build and test commands from `plan.md`.
   - On failure, a fix agent gets the output, at most 2 attempts.
   - A phase that passes is committed.
   - A phase that still fails stays uncommitted. The run stops as failed and the user is asked what to do (retry, fix with instructions, revise a file, or stop).
6. **Finish**
   - A converge agent reviews the full diff against the spec, constitution and checklists and adds findings as a Convergence phase in `tasks.md`, which is implemented and verified like the other phases.
   - Every task in `tasks.md` is ticked, or flagged with a reason.
   - Final report: what was built, deviations from the plan, open issues, how to test it manually.
   - Ask once, then push and open the PR.

## State and resume

- All output lives in the target repo under `specs/<feature>/`, next to the Spec Kit files; the briefs, questions, verify logs, analysis and report go in `specs/<feature>/orchestrator/`.
- Run state is Spec Kit's own `state.json`; the driver keeps per-run metadata (branch, tool, pid, PR url) in `.specify/orchestrate/<run>.json`. Both are kept out of commits.
- `/orchestrate what's next?` (natural-language intent, confirm if unsure) runs `orchestrate status`, which lists every unfinished run with what it waits for. A run whose state file can't be read is listed as unreadable instead of breaking the list.

## Git

- `specify` picks the feature number and name; the helper's `feature` step creates the branch from the base branch, and refuses when a branch with that name already exists from another run.
- `.specify/feature.json` (Spec Kit's pointer to the active feature) is local state: it is never committed, and the driver rewrites it when switching runs.
- Commits happen per approved gate and per verified implement phase. Push and PR happen after a final confirmation.
- Commits use the target repo's configured git identity. Commit messages and PR bodies never mention AI.

## Other decisions

- Models: every agent inherits the session model.
- Spec Kit version: pinned in this repo and bumped on purpose after testing against the fixture.
- Platform: Windows with PowerShell 7 (see Scope). `install.ps1` detects Claude Code and Copilot and installs into each one.
- Testing: automated tests for the helper scripts, plus a small fixture project for manual end-to-end runs per tool.

## Starting a run

- Uncommitted changes in the working tree: list them and ask whether to stash, carry them onto the feature branch, or abort.
- The feature branch starts from the freshly fetched remote default branch, and the PR targets that branch.
- Target repo has an older Spec Kit than the pinned version: offer an upgrade. If declined, continue with the old version and warn that commands may differ.
- Too big for one run: the spec agent proposes a split and specifies only the first part. The spec gate shows the split; approving continues with the first part, and the user starts the other parts as new runs afterwards. To keep it as one run, give that as feedback at the gate.

## Gates

- A gate shows a short summary (key decisions, open risks, what changed since the last round) plus the path to the full file.
- Feedback instead of approval: a fresh agent revises the document, and any spec file or the constitution the feedback touches, and the gate is shown again, until approved or stopped. The brief is rewritten with what changed, and the gate lists the changed files; gate feedback itself is not stored.
- The questions gate also shows the spec's assumptions. The spec gate shows a constitution written for this run and every other file that lands in the spec commit. The plan brief starts with where the plan departs from the user's answers, and the plan gate warns when a verify command already fails on the current code. The tasks gate offers `resolve`, which has an agent fix every analysis finding.

## Resume and concurrency

- Clarify answers, checklist focus and gate approvals are stored as run inputs in Spec Kit's `state.json`, so a resumed run continues where it stopped and never asks them again.
- Starting, resuming, revise and fix runs and the push are refused while a workflow process is really running in the checkout: its pid is alive and its status is `running`, or it was started less than two minutes ago (before the engine writes its first state). Paused, failed and finished runs never block.
- A launch lock (`.specify/orchestrate/launch.lock`, created atomically with the owner's pid in it) is held around that check and the process start, so two calls can't both pass it. A lock is only taken over when its owner is dead or it is over an hour old, and a caller only ever deletes its own lock.
- Switching to a run's branch is refused while files outside that run's own folder are uncommitted or untracked, because they would move along and land in its commits. For a finished run (nothing left to commit) only tracked changes block. Files that belong to another run always block, and so does starting a new run while another run has uncommitted files; the message says how to commit or stash them. A run whose branch was deleted is never recreated, and a run with an open PR is reported as done without touching the checkout.

## PR and permissions

- Ready (non-draft) PR. Title from the report's first heading, body from the final report (summary, deviations from the plan, open issues, how to test). On Azure DevOps a report over 4000 characters is shortened and links to `specs/<feature>/`.
- Headless agents can't ask for permission, so `tools.json` sets the permission flags per tool (see Architecture).

## Research spike (before the settings file and adapters)

Per tool (Claude Code, Copilot, and the since dropped Codex, Gemini CLI, Cursor), written up as `RESEARCH.md`:

- where user-level skills, agents and commands live, on Linux and on Windows
- whether it can start subagents, and how
- how it runs Spec Kit commands
- headless/non-interactive modes
- permission and approval model

Plus Spec Kit itself: what `specify init --force` overwrites (in particular the constitution) and how to detect the installed version.
