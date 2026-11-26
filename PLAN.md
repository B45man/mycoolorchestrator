# Plan

`/orchestrate <short feature description>` takes one feature request through GitHub Spec Kit. Each step runs in its own agent, and every step passes on what the next one needs. The orchestrator is installed per machine and works in any project and with any supported AI coding tool.

## Architecture (decided 2026-11-26, after the research spike)

The original design assumed the orchestrator would start subagents itself and keep its own state file. During the spike it turned out that Spec Kit 1.4 ships a workflow engine: YAML steps, gates, loops, persisted and resumable runs, and headless dispatch to each tool's CLI. The design was rebuilt on top of it:

- **`workflow/orchestrate.yml`** is the orchestration: every agent step is a fresh headless agent (`claude -p`, `codex exec`, ...).
- **`skill/SKILL.md`** is the tool-independent conversation layer: preparation, gates, gate feedback, failures, status, push and PR.
- **`workflow/orchestrate_helper.py`** does the deterministic work: feature branch, commits, checklist sign-off, phase tracking, verify commands, locks.
- **`tools.json`** holds the per-tool data: Spec Kit integration key, skills folder, headless permission flags.

What changed compared to the decisions below, and why:

- **No own `state.json` or handoff files.** The run state is Spec Kit's `.specify/workflows/runs/<id>/state.json`, which also stores every answer as a run input. Handoff between steps goes through the Spec Kit files themselves plus `specs/<feature>/orchestrator/` (questions, verify log, analysis, report).
- **Helpers are one Python script instead of a bash and a PowerShell copy.** Workflow shell steps run through `/bin/sh` on Linux and `cmd.exe` on Windows, so the workflow calls the helper through `uv run python` (uv is already required by Spec Kit). The installers `install.sh` / `install.ps1` are thin wrappers around `install.py` for the same reason.
- **Permissions are not inherited from the session.** Headless agents can't ask, so `tools.json` sets a permission mode per tool.
- **Gate feedback leaves the run paused.** A gate verdict input stays set inside loops, so feedback rounds can't loop inside the workflow. A separate `revise.yml` run applies feedback while the main run waits at its gate.
- **Review is `/speckit.converge`.** It checks the implementation against spec, plan and tasks (plus the constitution and checklists through its arguments) and appends gaps as tasks, which are implemented in at most 2 rounds.
- **Branches come from the helper.** Core Spec Kit no longer creates git branches, so the helper creates one named after the feature folder.

## Supported tools

Claude Code, GitHub Copilot, OpenAI Codex, Gemini CLI, Cursor. Only Claude Code has been tested end to end so far; the others are configured from their documentation.

## Flow

1. **Setup**
   - If Spec Kit is missing: ask, then run `specify init --here --integration <key>` with the pinned Spec Kit version.
   - Ask which platform the PR goes to and check that its CLI (`gh`, `az`, `tea`, `glab`) is installed and logged in. Stop until it works.
   - If there is no constitution: say so and ask whether the user has input (e.g. documentation links), or an agent should scan the repo and draft one.
2. **Spec**: `/speckit.specify`, then `/speckit.clarify` (the orchestrator relays the questions to the user). An agent proposes checklist domains for `/speckit.checklist`, which the user confirms. **Gate:** spec approval, then commit.
3. **Plan**: `/speckit.plan`. `plan.md` records the project's build, test and lint commands. **Gate:** plan approval, then commit.
4. **Tasks**: `/speckit.tasks`, then `/speckit.analyze`. **Gate:** tasks approval, then commit.
5. **Implement**: one agent per phase in `tasks.md`.
   - After each phase, run the build and test commands from `plan.md`.
   - On failure, a fix agent gets the output, at most 2 attempts.
   - A phase that passes is committed.
   - A phase that still fails stays uncommitted. The failure goes into the state file and the user is asked what to do.
6. **Finish**
   - A review agent checks the full diff against the spec, constitution and checklists. Findings go to a fix agent, at most 2 rounds.
   - Every task in `tasks.md` is ticked, or flagged with a reason.
   - Final report: what was built, deviations from the plan, open issues, how to test it manually.
   - Ask once, then push and open the PR.

## State and resume

- All output lives in the target repo under `specs/<feature>/`, next to the Spec Kit files.
- `state.json` is written by the helper scripts. `status.md` is generated from it for humans.
- Each step writes a handoff (decisions, files touched, open issues, what the next step needs).
- `/orchestrate what's next?` (natural-language intent, confirm if unsure) lists every unfinished run with its open questions and pending approvals.

## Git

- Spec Kit creates the feature branch.
- Commits happen per approved gate and per verified implement phase. Push and PR happen after a final confirmation.
- Commits use the target repo's configured git identity. Commit messages and PR bodies never mention AI.

## Other decisions

- Models: every agent inherits the session model.
- Spec Kit version: pinned in this repo and bumped on purpose after testing against the fixture.
- Platforms: Linux and Windows. Helper scripts exist in both bash and PowerShell, and `install.sh` / `install.ps1` detect the installed tools and install into each one.
- Testing: automated tests for the helper scripts, plus a small fixture project for manual end-to-end runs per tool.

## Starting a run

- Uncommitted changes in the working tree: list them and ask whether to stash, carry them onto the feature branch, or abort.
- The feature branch starts from the freshly fetched remote default branch, and the PR targets that branch.
- Target repo has an older Spec Kit than the pinned version: offer an upgrade. If declined, continue with the old version and warn that commands may differ.
- Too big for one run: the spec agent proposes a split. At the spec gate the user chooses to split (each part becomes its own run, done one after another) or keep it as one.

## Gates

- A gate shows a short summary (key decisions, open risks, what changed since the last round) plus the path to the full file.
- Feedback instead of approval: a fresh agent revises the document with that feedback and the gate is shown again, until approved or stopped. Each round is stored in the state file.

## Resume and concurrency

- Every answer is stored in `state.json`: PR platform, clarify answers, checklist choices, gate approvals and feedback. A resumed run shows a short recap instead of asking again.
- Soft lock: `state.json` records the active session/machine and its last update. A second session warns and only continues after the user confirms takeover. Stale locks are reported and easy to override.

## PR and permissions

- Ready (non-draft) PR. Body taken from the final report: summary, link to `specs/<feature>/`, deviations from the plan, how to test.
- The orchestrator doesn't change permission modes. Agents inherit whatever the session allows.

## Research spike (before the settings file and adapters)

Per tool (Claude Code, Copilot, Codex, Gemini CLI, Cursor), written up as `RESEARCH.md`:

- where user-level skills, agents and commands live, on Linux and on Windows
- whether it can start subagents, and how
- how it runs Spec Kit commands
- headless/non-interactive modes
- permission and approval model

Plus Spec Kit itself: what `specify init --force` overwrites (in particular the constitution) and how to detect the installed version.
