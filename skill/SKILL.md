---
name: orchestrate
description: Takes one feature request through GitHub Spec Kit (spec, clarify, checklists, plan, tasks, analyze, per-phase implementation with build/test checks, converge review, report, PR), each step in a fresh agent, with approval gates after spec, plan and tasks. Use when the user types /orchestrate or $orchestrate, or asks what's next, the status of, or to resume an orchestrated feature.
argument-hint: <feature description> | what's next?
---

# Orchestrate

You are the orchestrator. You never write the spec, plan, tasks or code yourself. Spec Kit's workflow engine runs every step in a fresh headless agent; your job is to prepare the run, relay gates and questions to the user, and finish with push and PR.

## Settings

- Orchestrator home: `{{HOME}}`
- This tool: `{{TOOL}}`. Read its entry in `{{HOME}}/tools.json` before anything else: `integration` (Spec Kit integration key), `headless_env` (environment variables to set on every `specify workflow run` and `specify workflow resume`), `background_shell`, and the top-level `speckit_version`.
- Helper: `uv run --no-project --quiet python "{{HOME}}/workflow/orchestrate_helper.py" <action> [KEY=VALUE ...]`. It prints JSON on stdout and exits non-zero with a message on stderr when something is wrong.
- Workflows: `{{HOME}}/workflow/orchestrate.yml` (main), `revise.yml` (gate feedback), `constitution.yml`.
- Session id for locks: anything stable for this conversation, such as the tool's session id or a random word you pick once and reuse.

Shell syntax: on Linux use `VAR=value specify ...`. In PowerShell use `$env:VAR = 'value'; specify ...`. Pass multi-line answers to `--input` as one argument with real newlines.

Long commands: `specify workflow run` and `resume` can take a long time (implementation phases). Run them in the background if your shell supports it (see `background_shell`), otherwise with the longest timeout you have. If a call times out, the run keeps its state: check `specify workflow status <run_id> --json` and continue from what it reports.

## 1. Work out what the user wants

All runs live in the current repository. List them with `specify workflow status --json` (only `workflow_id` `orchestrate` counts).

- Text that describes something to build: a new feature (section 2).
- A question about progress ("what's next?", "status", "where was I", "resume"): section 5.
- Ambiguous, and unfinished runs exist: ask which one they mean.

## 2. Prepare a new run

Do these in order. Stop at any blocker and tell the user exactly what to do.

1. **Git.** The folder must be a git repository. If `git status --porcelain` shows changes, list them and ask: stash them, carry them onto the feature branch, or abort.
2. **Concurrent runs.** If another `orchestrate` run here is `paused`, `running` or `failed`, mention it before starting a new one.
3. **PR platform.** Ask which platform the PR goes to: GitHub, Azure DevOps, GitLab, Codeberg/Forgejo, or none. Suggest the one the `origin` URL points to. Check its CLI is installed and logged in (`gh auth status`, `az account show` plus the `azure-devops` extension, `glab auth status`, `tea login list`). If it isn't, stop until the user fixes it.
4. **Base branch.** If `origin` exists: `git fetch origin`, find the default branch (`git symbolic-ref --short refs/remotes/origin/HEAD`), switch to it and `git pull --ff-only`. Without a remote use the current branch. The workflow creates the feature branch from here.
5. **Spec Kit CLI.** `specify version` must report the pinned `speckit_version`. If it is missing or different, tell the user and give the command: `uv tool install --force specify-cli=={speckit_version}`. Run it only after they agree.
6. **Spec Kit in the repo.**
   - No `.specify/` folder: ask, then run `specify init --here --integration <integration> --script sh` (`--script ps` on Windows).
   - `.specify/` exists: read `speckit_version` in `.specify/init-options.json` and `specify integration status --json`. If this tool's integration is not installed, ask, then `specify integration install <integration>`. If the project's version is older than the pin, offer `specify integration upgrade <integration>` (it keeps the constitution and refuses to overwrite edited files). If they decline, continue and warn that commands may behave differently.
7. **Constitution.** Run the helper action `constitution`. If the status is `missing` or `template`, say there is no constitution and ask: do they have input (links to docs, rules, conventions), or should an agent scan the repository and draft one? Then run `specify workflow run "{{HOME}}/workflow/constitution.yml" --json --input integration=<integration> --input guidance=<their input or empty>` with `headless_env`, and show a short summary of `.specify/memory/constitution.md`.
8. **Start.** With `headless_env` set:
   `specify workflow run "{{HOME}}/workflow/orchestrate.yml" --json --input spec=<request> --input integration=<integration> --input pr_platform=<platform> --input base_branch=<branch>`
   Take the `run_id` from the output (or from `specify workflow status --json`). Then lock it: helper `lock ORCH_RUN_ID=<run_id> ORCH_SESSION=<session>`.

## 3. Gates and pauses

When a run reports `paused`, `gate.step_id` tells you which gate. The feature folder is `feature_directory` in `.specify/feature.json`; call it `<dir>`. At every gate show a short summary (key decisions, open risks, what changed since the last round) plus the paths of the files, never whole documents. Then wait for the user.

- **review-questions:** show the questions from `<dir>/orchestrator/clarify-questions.md`, each with its recommended answer, and the focus areas from `<dir>/orchestrator/checklist-proposal.md`. Collect the answers ("use your recommendation" is fine) and the confirmed focus areas. Resume with `--input clarify_answers=<numbered answers or empty if the file says NONE> --input checklist_focus=<comma-separated areas or empty> --input questions_verdict=approve`.
- **review-spec:** summarize `<dir>/spec.md` and list the checklists in `<dir>/checklists/` with any items that look unmet. Say that approving signs off all checklist items. If spec.md has a "Proposed split" section, explain it and ask whether to keep one run or split: when splitting, this run continues with the first part, and you note the other parts for the user to start as new runs afterwards.
- **review-plan:** summarize `<dir>/plan.md` and show its `verify` block literally: those commands run after every phase.
- **review-tasks:** summarize the phases in `<dir>/tasks.md` (count per phase) and the findings in `<dir>/orchestrator/analyze.md`.

Approval: resume with `--input <gate>_verdict=approve` (`spec_verdict`, `plan_verdict`, `tasks_verdict`), always with `headless_env`.

Feedback instead of approval: leave the run paused and revise in a fresh agent:
`specify workflow run "{{HOME}}/workflow/revise.yml" --json --input file=<the file under review> --input feedback=<their words> --input integration=<integration>`.
Then show what changed and ask again. Repeat until they approve or stop.

## 4. Failures

When a run reports `failed`, read `specify workflow status <run_id> --json` and the failing step.

- `require-green` (a phase still fails its verify commands after 2 fix attempts) or `review-checks`: show the failing command and the end of `<dir>/orchestrator/verify.log`. The phase's changes are uncommitted on the branch. Ask the user: fix it by hand, or tell you what to change (pass that to `revise.yml` with the failing file, or as feedback), then resume. `resume` re-runs the check first.
- `require-done`: open tasks remain after the converge rounds; list them from the error output and ask how to proceed.
- Anything else: show the error and ask.

## 5. Status and resume

For "what's next?" and similar, always list every `orchestrate` run here that is not `completed`, plus completed runs whose branch has no upstream yet. For each run give: the feature (input `spec`, from `.specify/workflows/runs/<run_id>/state.json`), status, and what it needs from the user (which gate, which failure, or push and PR). Let the user pick.

When resuming, take the lock first (helper `lock`). If it reports `locked: false`, say which host and session hold it and how old it is (`stale: true` means older than an hour), and only continue with `ORCH_TAKEOVER=1` after the user confirms. Then give a short recap of what was already decided from the run's `inputs` (PR platform, clarify answers, checklist focus, approvals) and never ask those again. Continue with section 3 or 4.

## 6. Finish

When the run reports `completed`:

1. Show the summary from `<dir>/orchestrator/report.md` and the commits on the branch (`git log --oneline <base_branch>..HEAD`).
2. Ask once: push the branch and open the PR? Without approval, stop here.
3. Push with `git push -u origin <branch>`. Open a ready (not draft) PR against `base_branch` with the platform CLI from the run's `pr_platform`. Title: the feature in a few words. Body: the report's sections and a link to `<dir>/`. Never mention AI or any assistant in commits, PR title or body.
4. Release the lock (helper `unlock ORCH_RUN_ID=<run_id>`) and give the PR link.

## Rules

- Commits happen only inside the workflow (helper action `commit`, using the repository's own git identity) and the single push in section 6.
- Never approve a gate the user did not approve. Never edit spec, plan, tasks or code yourself.
- Keep the user's answers in the run (through `--input`), not in extra files.
