# Research

> Written before the scope was narrowed to Windows, PowerShell 7, Azure DevOps, Claude Code and Copilot (see PLAN.md). The sections on Codex, Gemini CLI, Cursor and Linux paths are kept for reference only.

State of things on 2026-11-26. "Unverified" means the claim comes from third-party guides or a single source and has not been checked against official docs or a real run.

## Spec Kit (v1.4.5, released 2026-11-25)

Releases come every few days (v1.4.1 to v1.4.5 in ten days), so pinning matters.

**Install and version**
- Pinned install: `uv tool install specify-cli --from git+https://github.com/github/spec-kit.git@vX.Y.Z`, or `specify self upgrade --tag vX.Y.Z`. `specify version` reports the installed version.
- On Windows, `specify self upgrade` cannot replace its own uv tool environment. It only prints the command to run afterwards.

**Setup**
- `specify init --here --integration <key>`. The old `--ai` flag is gone, and old CLIs fail against current releases.
- An existing project gets a tool with `specify integration install <key>`. Several integrations can be installed side by side when they are "multi-install safe".
- `specify integration status --json` gives machine-readable status: default integration, installed integrations, modified managed files.

**Commands are skills now.** How they are invoked differs per tool:

| Tool | Integration key | Installed as | Invoke as |
|---|---|---|---|
| Claude Code | `claude` | `.claude/skills/speckit-<cmd>/SKILL.md` | `/speckit-specify` |
| Copilot | `copilot` | `.github/skills/speckit-<cmd>/SKILL.md` (skills mode, the default) | `/speckit-specify` |
| Codex | `codex` | `.agents/skills/speckit-<cmd>/SKILL.md` | `$speckit-specify` |
| Gemini CLI | `gemini` | `.gemini/commands/speckit.<cmd>.toml` | `/speckit.specify` |
| Cursor | `cursor-agent` | `.cursor/skills/speckit-<cmd>/SKILL.md` | `/speckit-specify` |

**Core flow:** constitution → specify → clarify → plan → checklist → tasks → analyze → implement → converge.

New since the design was made:
- `/speckit.converge` checks the implementation against spec, plan and tasks. It only appends missing tasks to `tasks.md`; repeat implement and converge until it reports `Converged`. This is a natural fit for the review/fix loop.
- `/speckit.implement` accepts a scope argument ("implement only the Setup and Foundational phases"). That fits one agent per `tasks.md` phase directly.
- `tasks.md` phases are Setup, Foundational, one per user story, then Polish.
- `/speckit.clarify` asks up to 5 questions per run.
- Custom checklists are reviewer-owned: `[x]` means a human approved that item. `/speckit.implement` asks before proceeding while checklist items are unchecked, so the orchestrator has to get checklist sign-off at a gate.

**Upgrade and the constitution**
- `specify integration upgrade` refreshes managed files. It blocks when you have edited managed files, unless you pass `--force`, and it never touches `.specify/memory/constitution.md`.
- The fallback `specify init --here --force` also preserves an existing constitution in current versions. v0.1.6 overwrote it, so old installs are risky.

**Workflow engine (`specify workflow`).** Spec Kit now has its own orchestrator.
- YAML workflows with step types `command`, `prompt`, `shell`, `gate`, `if`, `switch`, `while`, `do-while`, `fan-out`/`fan-in`, `github` (labels only) and `workflow` (call another workflow).
- Runs have IDs and persisted state (`.specify/workflows/runs/<id>/state.json`), can be resumed, and gates either prompt or pause.
- A gate can take its verdict from an input: `specify workflow resume <id> --input <verdict>=approve`. `on_reject` can abort, skip or retry.
- Agent steps run headless through each tool's CLI, which gives every step a fresh context:
  - Claude: `claude -p`, no permission-bypass flag added.
  - Cursor: `-p --trust --approve-mcps --force`, which bypasses all approvals.
  - Copilot and Codex: support dispatch.
  - Gemini: dispatch not confirmed.
- The bundled `speckit` workflow runs specify → plan → tasks → implement with gates after spec and plan.

## Tools: skills and subagents

| Tool | User-level skills | Subagents | Notes |
|---|---|---|---|
| Claude Code | `~/.claude/skills/` (Windows: `%USERPROFILE%\.claude\skills\`) | Yes: Agent tool, definitions in `~/.claude/agents/` | Subagents cannot start subagents, so the orchestrator must run in the main session |
| Codex | `~/.agents/skills/`, older `~/.codex/skills/` (unverified which is current) | Yes, on by default; custom agents as TOML in `.codex/agents/` | Skills invoked as `$name`; subagents inherit skills |
| Copilot CLI | `~/.copilot/skills/` or `~/.agents/skills/` (unverified) | Yes: built-in general-purpose agent, custom agents in `~/.copilot/agents/` | Subagents get no repo instructions by default; skill access from subagents is reported as unreliable (github/copilot-cli#839) |
| Gemini CLI | `~/.gemini/skills/` or `~/.agents/skills/` (the latter wins) | Yes per DeepWiki (unverified) | |
| Cursor | `~/.cursor/skills/`, also reads `~/.agents/skills/` (unverified) | Unknown | |

`~/.agents/skills/` looks like the emerging shared location (Codex, Copilot, Gemini and Cursor reportedly read it), with Claude Code as the exception. Windows paths for tools other than Claude Code are unverified.

## Locally available on gaming-pc

claude 2.1.332, codex, uv, python 3.15, node, jq. Not installed: specify, copilot, gemini, cursor-agent, pwsh, bats, shellcheck, gh.

## Sources

- Spec Kit README, docs/reference/agentic-sdd.md, docs/integrations/{cli,claude,codex,copilot,gemini,cursor-agent}.md, docs/upgrade.md, docs/installation.md, docs/workflows/overview.md, docs/workflow-steps/types.md (github/spec-kit main, 2026-11-26)
- https://developers.openai.com/codex/subagents
- https://docs.github.com/en/copilot/concepts/customizations/custom-agents
- https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/invoke-custom-agents
- https://github.com/github/copilot-cli/issues/839
- https://geminicli.com/docs/cli/skills/
- https://deepwiki.com/google-gemini/gemini-cli/3.11-agent-skills-and-sub-agents
