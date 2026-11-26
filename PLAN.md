# Plan

`/orchestrate <short feature description>` takes one feature request through GitHub Spec Kit. Each step runs in its own agent, and every step passes on what the next one needs. The orchestrator is installed per machine and works in any project and with any supported AI coding tool.

## Supported tools

Claude Code, GitHub Copilot, OpenAI Codex, Gemini CLI, Cursor.

- The orchestrator logic is written once, as tool-independent instructions.
- Per-tool differences are data in one settings file:
  - how to start a subagent (or `none`)
  - where skills and agent definitions are installed
  - how that tool runs a Spec Kit command
  - the `--ai` value for `specify init`
- The install script records which tool each installed copy belongs to.
- Tools without subagents run the steps in-session, one after another. Each step starts from the state and handoff files only.

## Flow

1. **Setup**
   - If Spec Kit is missing: ask, then run `specify init --here --ai <tool>` with the pinned Spec Kit version.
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

## Open questions

- A target repo already has an older Spec Kit than the pinned version: use as is, offer an upgrade, or refuse?
- Lock in `state.json` against two sessions resuming the same run?
- Store the user's answers (PR platform etc.) in `state.json` so a resumed run never asks again?
- Research first: how Codex, Copilot, Gemini CLI and Cursor currently handle skills and subagents.
