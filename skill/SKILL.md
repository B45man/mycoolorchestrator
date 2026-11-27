---
name: orchestrate
description: Takes one feature request through GitHub Spec Kit (spec, clarify, checklists, plan, tasks, analyze, per-phase implementation with build/test checks, converge review, report, Azure DevOps or GitHub PR), each step in a fresh agent, with approval gates after spec, plan and tasks. Use when the user types /orchestrate, or asks what's next, the status of, or to resume an orchestrated feature.
argument-hint: <feature description> | what's next?
---

# Orchestrate

The `orchestrate` script does all the work: checks, Spec Kit setup, running the workflow, revise and fix runs, push and pull request. You relay between it and the user. Never write spec, plan, tasks or code yourself, and never answer or approve anything the user did not.

## Running the script

- Command: `uv run --no-project --quiet python "{{HOME}}/orchestrate.py" <command> --json --tool <claude|copilot> [--answers <file>]`, written as `orchestrate` below. It works the same from PowerShell and from Git Bash. Use `claude` if you are Claude Code, `copilot` if you are GitHub Copilot CLI.
- User text goes only through an answers file: write a JSON object (UTF-8) to a new file in the system temp folder and pass its path as `--answers <file>`. The script deletes the file after reading it.
- A call can take a long time, because agent steps run until the next pause. Run it in the background if your shell can (Claude Code: `run_in_background`) and wait for it to finish.
- Each call prints one JSON object. Its `need` tells you what to do next. Always show its `notes`; a note starting with "Invalid answer" means the same question is back, so ask again.

## Commands

- New feature: answers `{"request": "<the user's words>"}`, then `orchestrate start`.
- "What's next?", status, resume: `orchestrate status`. List each run with its `spec` and `waiting_for`, let the user pick, then `orchestrate next <run_id>` (no answers) to get what it needs.

## What `need` means

- `question` (setup, before a run exists): show `prompt` and `options` and ask. Then run `start` again with all earlier answers plus `{"<key>": "<answer>"}`, including `request`.
- `questions`: show the clarification `questions` with their recommended answers, the spec's `assumptions` (the user can overrule one in an answer), and the proposed checklist `focus` areas. Answer `{"clarify_answers": "<numbered answers, or empty to take every recommendation>", "checklist_focus": "<comma-separated areas, empty for none>"}` with `next <run_id>`. Leave out `checklist_focus` to accept the proposal.
- `approval`: show the `brief`, the `file` path, the `verify` commands literally if present, and explain a proposed `split` if present (approving continues with the first part; the user starts the others later). Also show, when present: `baseline` if its `ok` is false (that verify command already fails on the current code, so it would fail every phase), `constitution` (written for this run and committed with the spec, so the user should read it) and `also_committed` (other files that land in the spec commit). Answer with a verdict from `options`: `{"verdict": "approve"}`, `{"verdict": "feedback", "feedback": "<their words>"}`, `{"verdict": "stop"}`, or at the tasks gate `{"verdict": "resolve"}` to have an agent fix every analysis finding. After feedback or resolve the same gate comes back with a revised brief and a note listing the changed files.
- `failure`: show `step`, `error`, `failed_command`, `open_tasks`, the end of `log_tail`, and `on_base.meaning` when `on_base.checked` is true (whether the failing command also fails on a clean checkout of the base branch), and ask how to proceed. With `usage_limit` the AI tool ran out of usage: tell the user when it resets and suggest retry after that. Answer `{"action": "retry"}`, `{"action": "fix", "instructions": "<their words>"}`, `{"action": "revise", "file": "<path>", "feedback": "<their words>"}` (for example a wrong verify command in plan.md) or `{"action": "stop"}`.
- `finish`: summarize the `report`, list the `commits` and the `manual_tasks` left for the user. Ask once whether to push and open the pull request, suggesting `title`. Answer `{"push": "yes", "title": "<title>"}` or `{"push": "no"}`.
- `done`, `stopped`, `blocked`: show `message`, the `url` and any `fix` commands, then stop.

Keep summaries short. You may read the files in the run's `dir` to answer the user's questions about them.
