import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME / "workflow"))

import orchestrate_helper as h

POLL_SECONDS = 3
AZURE_DESCRIPTION_LIMIT = 4000
TERMINAL_NEEDS = {"done", "blocked", "stopped"}
APPROVAL_GATES = {
    "review-spec": {"verdict": "spec_verdict", "file": "spec.md", "brief": "brief-spec.md"},
    "review-plan": {"verdict": "plan_verdict", "file": "plan.md", "brief": "brief-plan.md"},
    "review-tasks": {"verdict": "tasks_verdict", "file": "tasks.md", "brief": "brief-tasks.md"},
}
RECOMMENDED = "Use your recommended answer for every question."
FIX_FINDINGS = (
    "Resolve every finding in {analyze}. Edit whichever files the findings point at: spec.md, plan.md, "
    "data-model.md, contracts/, tasks.md, checklists/ in {dir}, or .specify/memory/constitution.md. "
    "Under each finding in {analyze}, add a line starting with 'Resolved:' that says how."
)
VERIFY_STEPS = {"require-green", "review-checks"}
USAGE_LIMIT = re.compile(r"hit your .*limit|out of usage credits|usage limit reached|rate limit exceeded", re.IGNORECASE)
STASH_PREFIX = "orchestrate: before "


class Need(Exception):
    def __init__(self, data):
        super().__init__(data.get("message", data.get("need")))
        self.data = data


def blocked(message, fix=None):
    return Need({"need": "blocked", "message": message, "fix": fix or []})


def question(key, prompt, options=None, default=None):
    data = {"need": "question", "key": key, "prompt": prompt}
    if options:
        data["options"] = options
    if default is not None:
        data["default"] = default
    return Need(data)


def settings():
    return h.read_json(HOME / "tools.json")


def progress(message):
    print(message, file=sys.stderr, flush=True)


def run(root, *args, check=False):
    executable = shutil.which(args[0])
    if not executable:
        if check:
            raise blocked(f"{args[0]} is not installed or not on PATH")
        return subprocess.CompletedProcess(args, 127, "", f"{args[0]} not found")
    result = subprocess.run(
        [executable, *args[1:]], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
        input="",
    )
    if check and result.returncode != 0:
        raise blocked(f"{' '.join(args)} failed: {(result.stderr or result.stdout).strip()[-1500:]}")
    return result


def is_ignored(root, path):
    return run(root, "git", "check-ignore", "-q", path).returncode == 0


def ok(root, *args):
    return run(root, *args).returncode == 0


def check_not_self_hosted(root):
    toplevel = h.git(root, "rev-parse", "--show-toplevel", check=False)
    if toplevel and HOME.is_relative_to(Path(toplevel).resolve()):
        raise blocked(
            f"The orchestrator itself is installed in {HOME}, inside this repository. A phase would edit the "
            "running orchestrator. Install it elsewhere (python install.py) and run it from there.",
        )


def check_platform(root, platform):
    if platform == "azure-devops":
        if not shutil.which("az"):
            raise blocked("The Azure CLI (az) is not installed.", ["winget install Microsoft.AzureCLI"])
        if not ok(root, "az", "account", "show", "--output", "none"):
            raise blocked("The Azure CLI is not logged in.", ["az login"])
        if not ok(root, "az", "extension", "show", "--name", "azure-devops", "--output", "none"):
            raise blocked("The azure-devops extension for the Azure CLI is missing.", ["az extension add --name azure-devops"])
        if not ok(root, "az", "repos", "pr", "list", "--top", "1", "--output", "none"):
            raise blocked(
                "The Azure CLI can't reach this repository's pull requests.",
                ["az devops configure --defaults organization=<url> project=<name>"],
            )
    elif platform == "github":
        if not shutil.which("gh"):
            raise blocked("The GitHub CLI (gh) is not installed.", ["winget install GitHub.cli"])
        if not ok(root, "gh", "auth", "status"):
            raise blocked("The GitHub CLI is not logged in.", ["gh auth login"])
        if not ok(root, "gh", "repo", "view", "--json", "name"):
            raise blocked("The GitHub CLI can't see this repository.", ["gh auth status"])


def repo_integration(root):
    options = h.read_json(root / ".specify" / "init-options.json", {}) or {}
    return options.get("integration") or options.get("ai") or ""


def check_executable(tool_id):
    tool = settings()["tools"][tool_id]
    path = shutil.which(tool["executable"])
    if path and Path(path).suffix.lower() in (".cmd", ".bat"):
        raise blocked(
            f"{tool['name']} is installed as {path}, a .cmd shim. Spec Kit passes multi-line prompts to it, "
            "which cmd.exe cuts off at the first line break. Install the native executable instead.",
        )
    return tool_id


def resolve_tool(root, explicit, answers, run_tool=""):
    tools = settings()["tools"]
    for candidate in (explicit, run_tool, answers.get("tool")):
        if candidate:
            if candidate not in tools:
                raise blocked(f"Unknown tool {candidate}; use one of {', '.join(tools)}.")
            return check_executable(candidate)
    on_path = [tool_id for tool_id, tool in tools.items() if shutil.which(tool["executable"])]
    if not on_path:
        raise blocked("Neither Claude Code (claude) nor GitHub Copilot CLI (copilot) is on PATH.")
    if len(on_path) == 1:
        return check_executable(on_path[0])
    if repo_integration(root) in on_path:
        return check_executable(repo_integration(root))
    raise question("tool", "Which AI tool should run the steps?", on_path)


def speckit_version(root):
    result = run(root, "specify", "version")
    if result.returncode != 0:
        return None
    match = re.search(r"\b(\d+\.\d+\.\d+)\b", result.stdout)
    return match.group(1) if match else "unknown"


def version_tuple(value):
    return tuple(int(part) for part in re.findall(r"\d+", value or "0")[:3])


def integration_installed(root, integration):
    result = run(root, "specify", "integration", "status", "--json")
    try:
        return integration in json.loads(result.stdout).get("installed_integrations", [])
    except ValueError:
        return False


def default_branch(root):
    result = run(root, "git", "ls-remote", "--symref", "origin", "HEAD", check=True)
    match = re.search(r"^ref:\s+refs/heads/(\S+)\s+HEAD", result.stdout, re.MULTILINE)
    if not match:
        raise blocked("Can't find the default branch of origin.")
    return match.group(1)


def answered(answers, key):
    return key in answers and answers[key] is not None


def yes(value):
    return str(value).strip().lower() in ("y", "yes", "true", "1")


def stash_name(answers):
    return f"{STASH_PREFIX}{(answers.get('request') or '')[:60]}"


def preflight(root, answers, explicit_tool, notes):
    repo = h.action_repo_check(root, {})
    if not repo["repo"]:
        raise blocked("This folder is not a git repository.")
    if repo["platform"] == "none":
        raise blocked("This repository has no origin remote. The orchestrator needs one on Azure DevOps or GitHub.")
    if repo["platform"] == "unsupported":
        raise blocked(f"origin points to {repo['origin']}. Only Azure DevOps and GitHub are supported.")
    if not repo["identity_ok"]:
        raise blocked("git has no user.name or user.email for this repository.", [
            'git config user.name "<your name>"', 'git config user.email "<your email>"',
        ])
    check_not_self_hosted(root)
    if not repo["project_is_toplevel"]:
        notes.append(f"The run works inside {repo['project_root']} only; commits only include that folder.")
    busy = h.busy_runs(root)
    if busy:
        raise blocked(f"Run {busy[0]} is still running in this checkout. Wait for it, or check it with: orchestrate status")
    check_platform(root, repo["platform"])
    tool = resolve_tool(root, explicit_tool, answers)
    integration = h.tool_settings(tool)["integration"]
    pinned = settings()["speckit_version"]
    installed = speckit_version(root)
    install_speckit = False
    if installed != pinned:
        state = "not installed" if installed is None else f"version {installed} is installed"
        if not answered(answers, "install_speckit"):
            raise question("install_speckit", f"Spec Kit {pinned} is pinned but {state}. Install {pinned} now?", ["yes", "no"])
        install_speckit = yes(answers["install_speckit"])
        if not install_speckit and installed is None:
            raise blocked("Spec Kit is required.", [f"uv tool install --force specify-cli=={pinned}"])
        if not install_speckit:
            notes.append(f"Continuing with Spec Kit {installed} instead of the pinned {pinned}.")
    if repo["dirty"]:
        foreign = h.foreign_runs(root, [h.porcelain_path(line) for line in repo["dirty"]])
        if foreign:
            other, folder = next(iter(foreign.items()))
            raise blocked(
                f"Run {other} has uncommitted files in {folder}. They would end up in this run. "
                + h.set_aside_hint(other, folder)
            )
        choice = answers.get("dirty")
        if choice not in ("stash", "carry", "abort"):
            raise question(
                "dirty",
                "The working tree has uncommitted changes:\n" + "\n".join(repo["dirty"][:20])
                + "\nStash them, carry them onto the feature branch (they land in the spec commit), or abort?",
                ["stash", "carry", "abort"],
            )
        if choice == "abort":
            raise Need({"need": "stopped", "message": "Stopped; nothing was changed."})
        if choice == "stash":
            run(root, "git", "stash", "push", "--include-untracked", "-m", stash_name(answers), check=True)
            notes.append("Your changes are stashed; get them back later with: git stash pop")
    elif answers.get("dirty") == "stash" and stash_name(answers) in h.git(root, "stash", "list", "-1", check=False):
        notes.append("Your changes are stashed; get them back later with: git stash pop")
    initialized = (root / ".specify" / "init-options.json").is_file()
    actions = {"tool": tool, "integration": integration, "install_speckit": install_speckit, "notes": notes,
               "platform": repo["platform"]}
    if not initialized:
        if not answered(answers, "init_speckit"):
            raise question("init_speckit", f"Spec Kit is not set up in this repository. Run specify init with the {integration} integration?", ["yes", "no"])
        if not yes(answers["init_speckit"]):
            raise blocked("Spec Kit must be set up in the repository first.")
        actions["init"] = True
    else:
        if not integration_installed(root, integration):
            if not answered(answers, "integration_install"):
                raise question("integration_install", f"The {integration} integration is not installed in this repository. Install it?", ["yes", "no"])
            if not yes(answers["integration_install"]):
                raise blocked(f"The {integration} integration is required.")
            actions["integration_install"] = True
        project_version = (h.read_json(root / ".specify" / "init-options.json", {}) or {}).get("speckit_version", "")
        if version_tuple(project_version) < version_tuple(pinned):
            if not answered(answers, "upgrade"):
                raise question(
                    "upgrade",
                    f"This repository was set up with Spec Kit {project_version or 'unknown'}, older than {pinned}. "
                    "Upgrade it? It keeps the constitution and refuses to overwrite edited files.",
                    ["yes", "no"],
                )
            actions["upgrade"] = yes(answers["upgrade"])
            if not actions["upgrade"]:
                notes.append("Continuing without upgrading; Spec Kit commands may behave differently.")
    constitution = "missing" if not initialized else h.action_constitution(root, {})["status"]
    if constitution != "ok":
        if not answered(answers, "constitution"):
            raise question(
                "constitution",
                "There is no constitution yet. Give input for it (links to docs, rules, conventions), "
                "or leave it empty to let an agent scan the repository and draft one.",
                default="",
            )
        actions["constitution"] = answers["constitution"]
    return actions


def prepare(root, actions):
    pinned = settings()["speckit_version"]
    if actions["install_speckit"]:
        progress(f"Installing Spec Kit {pinned}")
        run(root, "uv", "tool", "install", "--force", f"specify-cli=={pinned}", check=True)
    run(root, "git", "fetch", "origin", check=True)
    base = default_branch(root)
    h.restore_pointer(root)
    run(root, "git", "switch", base, check=True)
    run(root, "git", "pull", "--ff-only", check=True)
    integration = actions["integration"]
    if actions.get("init"):
        progress("Setting up Spec Kit")
        run(root, "specify", "init", "--here", "--force", "--non-interactive", "--ignore-agent-tools",
            "--integration", integration, "--script", "ps", check=True)
        if is_ignored(root, ".specify/"):
            actions["notes"].append("The Spec Kit files are ignored by git and stay local.")
        else:
            actions["notes"].append("The Spec Kit files are committed together with the spec.")
    if actions.get("integration_install"):
        run(root, "specify", "integration", "install", integration, check=True)
    if actions.get("upgrade"):
        run(root, "specify", "integration", "upgrade", integration, check=True)
    if "constitution" in actions:
        progress("Writing the constitution")
        child = run_workflow(root, "constitution", {"guidance": actions["constitution"]}, actions["tool"])
        if child["status"] != "completed":
            raise blocked("The constitution step failed.", child.get("log_tail", []))
        h.clean_constitution(root)
        actions["notes"].append("Constitution written to .specify/memory/constitution.md; review it when you can.")
    return base


def wait(root, process, run_id):
    progress(f"  running (log: {h.relative(root, h.stream_log(root, run_id))})")
    while process.poll() is None:
        time.sleep(POLL_SECONDS)
    return h.run_summary(root, run_id)


def run_workflow(root, name, inputs, tool, parent=None):
    run_id = h.new_run_id()
    all_inputs = {"integration": h.tool_settings(tool)["integration"], **inputs}
    with h.launch_lock(root):
        h.ensure_idle(root)
        if parent:
            h.activate(root, parent)
        process = h.spawn(root, h.workflow_args(name, all_inputs), run_id, tool)
    summary = wait(root, process, run_id)
    if summary["status"] != "completed":
        summary["log_tail"] = h.last_launch_tail(h.stream_log(root, run_id))
    return summary


def tracked_files(root, directory):
    paths = [root / ".specify" / "memory" / "constitution.md"]
    if directory.is_dir():
        paths += [path for path in directory.rglob("*") if path.is_file() and "orchestrator" not in path.relative_to(directory).parts]
    return {h.relative(root, path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths if path.is_file()}


def revise(root, run_id, summary, inputs, tool):
    directory = root / summary["dir"] if summary.get("dir") else root
    before = tracked_files(root, directory)
    child = run_workflow(root, "revise", inputs, tool, parent=run_id)
    if child["status"] != "completed":
        raise blocked("The revise step failed.", child.get("log_tail", []))
    after = tracked_files(root, directory)
    changed = sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))
    if changed:
        return [f"Revise changed: {', '.join(changed)}"]
    return ["Revise changed no spec files."]


def start(root, answers, explicit_tool=None):
    request = (answers.get("request") or "").strip()
    if not request:
        raise blocked("No feature request given.")
    notes = []
    try:
        actions = preflight(root, answers, explicit_tool, notes)
    except Need as stop:
        stop.data["notes"] = notes + stop.data.get("notes", [])
        raise
    try:
        base = prepare(root, actions)
        run_id = h.new_run_id()
        h.save_meta(root, run_id, tool=actions["tool"], platform=actions["platform"],
                    constitution_written="constitution" in actions)
        progress(f"Run {run_id} started")
        inputs = {"integration": actions["integration"], "spec": request, "base_branch": base}
        with h.launch_lock(root):
            h.ensure_idle(root)
            process = h.spawn(root, h.workflow_args("orchestrate", inputs), run_id, actions["tool"])
        wait(root, process, run_id)
        need = advance(root, run_id, {}, actions["tool"])
    except Need as stop:
        stop.data["notes"] = actions["notes"] + stop.data.get("notes", [])
        raise
    except h.HelperError as error:
        raise Need({"need": "blocked", "message": str(error), "fix": [], "notes": actions["notes"]}) from error
    if actions["notes"]:
        need["notes"] = actions["notes"] + need.get("notes", [])
    return need


def resume(root, run_id, inputs, tool):
    with h.launch_lock(root):
        h.ensure_idle(root)
        h.recover_run(root, run_id)
        h.activate(root, run_id)
        before = (h.load_state(root, run_id) or {}).get("updated_at")
        process = h.spawn(root, h.resume_args(run_id, inputs), run_id, tool)
    wait(root, process, run_id)
    if (h.load_state(root, run_id) or {}).get("updated_at") == before:
        raise blocked(f"Resuming run {run_id} failed before it changed anything.", h.last_launch_tail(h.stream_log(root, run_id), 15))


def read_text(path):
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def proposed_focus(text):
    areas = []
    for line in text.splitlines():
        line = line.strip().lstrip("-*0123456789.) ").strip()
        if ":" in line:
            area = line.split(":", 1)[0].strip().strip("*`")
            if area:
                areas.append(area)
    return areas


def section(text, title):
    match = re.search(rf"^(#+)\s+{re.escape(title)}\b.*$", text, re.MULTILINE | re.IGNORECASE)
    if not match:
        return ""
    level = len(match.group(1))
    rest = text[match.end():]
    end = re.search(rf"^#{{1,{level}}}\s", rest, re.MULTILINE)
    return (rest[: end.start()] if end else rest).strip()


def outside_feature(root, directory):
    folder = h.relative(root, directory)
    return [path for path in (h.porcelain_path(line) for line in h.dirty_paths(root, "all")) if not h.inside(path, folder)]


def group_paths(paths, limit=8):
    if len(paths) <= limit:
        return paths
    groups = {}
    for path in paths:
        parts = path.split("/")
        key = "/".join(parts[:2]) + "/" if len(parts) > 2 else path
        groups.setdefault(key, []).append(path)
    return [items[0] if len(items) == 1 else f"{key} ({len(items)} files)" for key, items in groups.items()]


def baseline(root, run_id):
    commands = h.verify_commands(root, {"ORCH_RUN_ID": run_id})
    if not commands:
        return None
    key = hashlib.sha256("\n".join(commands).encode("utf-8")).hexdigest()
    cached = h.load_meta(root, run_id).get("baseline") or {}
    if cached.get("key") == key:
        return cached["result"]
    progress("  checking the verification commands on the current code")
    log_path = h.orchestrate_dir(root) / f"{run_id}-baseline.log"
    with h.launch_lock(root):
        h.ensure_idle(root)
        h.activate(root, run_id)
        result = h.run_verify(root, {}, commands, log_path)
    result.pop("phase", None)
    if not result["ok"]:
        result["log_tail"] = h.tail(log_path, 15)
    h.save_meta(root, run_id, baseline={"key": key, "result": result})
    return result


def gate_need(root, run_id, summary):
    gate = summary.get("gate")
    directory = root / summary["dir"] if summary["dir"] else root
    base = {"run_id": run_id, "gate": gate, "dir": summary["dir"]}
    if gate == "review-questions":
        questions = read_text(directory / "orchestrator" / "clarify-questions.md").strip()
        focus = read_text(directory / "orchestrator" / "checklist-proposal.md")
        return {**base, "need": "questions", "questions": questions, "no_questions": questions.upper() == "NONE",
                "focus": proposed_focus(focus), "focus_text": focus.strip(),
                "assumptions": section(read_text(directory / "spec.md"), "Assumptions")}
    if gate in APPROVAL_GATES:
        info = APPROVAL_GATES[gate]
        need = {**base, "need": "approval", "file": f"{summary['dir']}/{info['file']}",
                "brief": read_text(directory / "orchestrator" / info["brief"]).strip(),
                "options": ["approve", "feedback", "stop"]}
        if gate == "review-spec":
            need["split"] = h.has_proposed_split(read_text(directory / "spec.md"))
            need["also_committed"] = group_paths(outside_feature(root, directory))
            if h.load_meta(root, run_id).get("constitution_written") and not is_ignored(root, ".specify/memory/constitution.md"):
                need["constitution"] = ".specify/memory/constitution.md"
        if gate == "review-plan":
            need["verify"] = h.verify_commands(root, {"ORCH_RUN_ID": run_id})
            need["baseline"] = baseline(root, run_id)
        if gate == "review-tasks":
            need["options"].insert(1, "resolve")
        return need
    return {**base, "need": "blocked", "message": f"Run {run_id} is paused at an unknown step {gate}.", "fix": []}


def failure_need(root, run_id, summary):
    failure = summary.get("failure") or {}
    data = failure.get("data") or {}
    need = {"need": "failure", "run_id": run_id, "step": failure.get("step", ""), "error": failure.get("error", ""),
            "stderr": failure.get("stderr", ""), "failed_command": data.get("failed_command", ""),
            "log": data.get("log", ""), "open_tasks": data.get("tasks", [])}
    if need["log"]:
        need["log_tail"] = h.tail(root / need["log"])
    else:
        need["log_tail"] = summary.get("log_tail", [])
    if need["step"] in VERIFY_STEPS and need["failed_command"]:
        need["on_base"] = base_check(root, run_id, summary, need["failed_command"])
    limit = next((line.strip() for line in reversed(need["log_tail"]) if USAGE_LIMIT.search(line)), "")
    if limit:
        need["usage_limit"] = limit
        need["notes"] = [f"The AI tool hit its usage limit ({limit}). Answer retry once it resets; nothing is lost."]
    return need


def base_check(root, run_id, summary, command):
    key = f"{summary.get('updated_at')}|{command}"
    cached = h.load_meta(root, run_id).get("base_check") or {}
    if cached.get("key") == key:
        return cached["result"]
    base = summary.get("base_branch")
    progress(f"  running the failing command on a clean checkout of {base}")
    log_path = h.orchestrate_dir(root) / f"{run_id}-base-check.log"
    outcome = h.verify_on_base(root, base, command, log_path)
    if outcome is None:
        result = {"checked": False}
    elif outcome["ok"]:
        result = {"checked": True, "fails_on_base": False,
                  "meaning": f"The command passes on {base}, so this feature's changes break it."}
    else:
        result = {"checked": True, "fails_on_base": True, "log": outcome["log"],
                  "meaning": f"The command also fails on a clean checkout of {base}, so the problem probably predates this "
                             "feature. That checkout has no untracked or ignored files (packages, .env, local config), "
                             "so compare both logs before blaming the environment."}
    h.save_meta(root, run_id, base_check={"key": key, "result": result})
    return result


def pr_title(root, summary):
    report = read_text(root / summary["dir"] / "orchestrator" / "report.md")
    match = re.search(r"^#\s+(.+)$", report, re.MULTILINE)
    if match:
        return match.group(1).strip()
    return " ".join(summary["spec"].split()[:8])


def finish_need(root, run_id, summary):
    commits = h.git(root, "log", "--format=%h %s", f"{summary['base_branch']}..{summary['branch']}", check=False)
    report = read_text(root / summary["dir"] / "orchestrator" / "report.md").strip()
    return {"need": "finish", "run_id": run_id, "report": report, "commits": commits.splitlines(),
            "title": pr_title(root, summary), "branch": summary["branch"], "base_branch": summary["base_branch"],
            "manual_tasks": h.manual_tasks(root, {"ORCH_RUN_ID": run_id})}


def azure_description(report, link):
    if len(report) <= AZURE_DESCRIPTION_LIMIT:
        return report
    suffix = f"\n\n(Shortened; the full report is in {link})"
    return report[: AZURE_DESCRIPTION_LIMIT - len(suffix)].rstrip() + suffix


def open_pr_url(root, branch):
    result = run(root, "gh", "pr", "view", branch, "--json", "url,state")
    if result.returncode != 0:
        return ""
    try:
        pr = json.loads(result.stdout)
    except ValueError:
        return ""
    return pr.get("url", "") if pr.get("state") == "OPEN" else ""


def create_pr(root, platform, run_id, branch, base, title, report_path, dir_link):
    if platform == "github":
        existing = open_pr_url(root, branch)
        if existing:
            return existing
        result = run(root, "gh", "pr", "create", "--head", branch, "--base", base, "--title", title,
                     "--body-file", str(report_path), check=True)
        lines = result.stdout.strip().splitlines()
        if lines:
            return lines[-1]
        return open_pr_url(root, branch) or f"(pull request created for {branch})"
    work = h.orchestrate_dir(root)
    title_file = work / f"{run_id}-pr-title.txt"
    body_file = work / f"{run_id}-pr-description.md"
    title_file.write_text(title, encoding="utf-8")
    body_file.write_text(azure_description(read_text(report_path), dir_link), encoding="utf-8")
    result = run(root, "az", "repos", "pr", "create", "--source-branch", branch, "--target-branch", base,
                 "--title", f"@{title_file}", "--description", f"@{body_file}", "--output", "json", check=True)
    pr = json.loads(result.stdout)
    return f"{pr['repository']['webUrl']}/pullrequest/{pr['pullRequestId']}"


def publish(root, run_id, summary, title):
    branch, base = summary["branch"], summary["base_branch"]
    platform = h.load_meta(root, run_id).get("platform") or h.action_repo_check(root, {})["platform"]
    with h.launch_lock(root):
        h.ensure_idle(root)
        h.activate(root, run_id)
        run(root, "git", "push", "-u", "origin", branch, check=True)
    report_path = root / summary["dir"] / "orchestrator" / "report.md"
    url = create_pr(root, platform, run_id, branch, base, title, report_path, f"{summary['dir']}/")
    h.save_meta(root, run_id, pr_url=url)
    return url


def advance(root, run_id, answers, explicit_tool=None):
    summary = h.run_summary(root, run_id)
    status = summary["status"]
    if status == "unknown":
        raise blocked(f"Run {run_id} not found.", summary.get("log_tail", []))
    check_not_self_hosted(root)
    tool = resolve_tool(root, explicit_tool, {}, summary.get("tool"))
    if status == "completed" and summary.get("pr_url"):
        return {"need": "done", "run_id": run_id, "url": summary["pr_url"], "message": "The pull request is open."}
    if status in ("paused", "completed") and summary.get("branch"):
        with h.launch_lock(root):
            h.ensure_idle(root)
            h.activate(root, run_id, strict=status != "completed")
    if status == "running":
        if summary["alive"]:
            raise blocked(f"Run {run_id} is still running. Check again later with: orchestrate status")
        h.recover_run(root, run_id)
        summary = h.run_summary(root, run_id)
        status = summary["status"]
    if status == "paused":
        need = gate_need(root, run_id, summary)
        if need["need"] == "questions":
            if not answered(answers, "clarify_answers"):
                return need
            clarify = "" if need["no_questions"] else (answers["clarify_answers"].strip() or RECOMMENDED)
            focus = answers.get("checklist_focus")
            focus = ", ".join(need["focus"]) if focus is None else focus
            resume(root, run_id, {"clarify_answers": clarify, "checklist_focus": focus, "questions_verdict": "approve"}, tool)
            return advance(root, run_id, {}, tool)
        if need["need"] == "approval":
            verdict = answers.get("verdict")
            if not verdict:
                return need
            if verdict not in need["options"] or (verdict == "feedback" and not (answers.get("feedback") or "").strip()):
                return invalid(need, f"verdict must be one of {', '.join(need['options'])}, with non-empty feedback for feedback")
            if verdict == "stop":
                return {"need": "stopped", "run_id": run_id, "message": f"Run {run_id} stays paused at {need['gate']}."}
            if verdict in ("feedback", "resolve"):
                gate = APPROVAL_GATES[need["gate"]]
                brief = f"{summary['dir']}/orchestrator/{gate['brief']}"
                feedback = answers.get("feedback", "")
                if verdict == "resolve":
                    feedback = FIX_FINDINGS.format(analyze=f"{summary['dir']}/orchestrator/analyze.md", dir=summary["dir"])
                notes = revise(root, run_id, summary, {"file": need["file"], "feedback": feedback, "brief": brief}, tool)
                need = gate_need(root, run_id, h.run_summary(root, run_id))
                need["notes"] = notes
                return need
            resume(root, run_id, {APPROVAL_GATES[need["gate"]]["verdict"]: "approve"}, tool)
            return advance(root, run_id, {}, tool)
        return need
    if status == "failed":
        action = answers.get("action")
        if not action:
            return failure_need(root, run_id, summary)
        missing = {"fix": ["instructions"], "revise": ["file", "feedback"]}.get(action, [])
        if action not in ("retry", "fix", "revise", "stop") or any(not (answers.get(key) or "").strip() for key in missing):
            return invalid(failure_need(root, run_id, summary), "action must be retry, stop, fix with instructions, or revise with file and feedback")
        if action == "stop":
            return {"need": "stopped", "run_id": run_id, "message": f"Run {run_id} stays failed; resume it later."}
        if action == "fix":
            log = failure_need(root, run_id, summary)["log"]
            child = run_workflow(root, "fix", {"instructions": answers.get("instructions", ""), "log": log}, tool, parent=run_id)
            if child["status"] != "completed":
                raise blocked("The fix step failed.", child.get("log_tail", []))
        if action == "revise":
            revise(root, run_id, summary, {"file": answers.get("file", ""), "feedback": answers.get("feedback", "")}, tool)
        resume(root, run_id, {}, tool)
        return advance(root, run_id, {}, tool)
    if status == "completed":
        if summary.get("pr_url"):
            return {"need": "done", "run_id": run_id, "url": summary["pr_url"], "message": "The pull request is open."}
        if not answered(answers, "push"):
            need = finish_need(root, run_id, summary)
            if summary.get("pushed"):
                need["notes"] = ["The branch is already pushed, but no pull request was opened yet."]
            return need
        if not yes(answers["push"]):
            return {"need": "done", "run_id": run_id, "url": "",
                    "message": f"Not pushed. Branch {summary['branch']} is ready; run orchestrate resume {run_id} to push later."}
        title = (answers.get("title") or "").strip() or pr_title(root, summary)
        url = publish(root, run_id, summary, title)
        return {"need": "done", "run_id": run_id, "url": url, "message": "Pushed and pull request opened."}
    raise blocked(f"Run {run_id} has status {status}.")


def invalid(need, message):
    need["notes"] = need.get("notes", []) + [f"Invalid answer: {message}."]
    return need


def status_need(root):
    runs = []
    for summary in h.list_runs(root):
        entry = {"run_id": summary["run_id"], "spec": summary["spec"], "status": summary["status"], "branch": summary["branch"]}
        if summary["status"] == "paused":
            entry["waiting_for"] = summary.get("gate")
        elif summary["status"] == "failed":
            entry["waiting_for"] = f"failed at {(summary.get('failure') or {}).get('step') or 'an unknown step'}"
        elif summary["status"] == "completed":
            entry["waiting_for"] = "push and pull request"
        elif summary["status"] == "running":
            entry["waiting_for"] = "running" if summary["alive"] else "interrupted, resume it"
        elif summary["status"] == "unreadable":
            entry["waiting_for"] = "state file unreadable"
            entry["error"] = summary.get("error", "")
        runs.append(entry)
    return {"need": "status", "runs": runs}


def step(root, run_id, answers, tool):
    try:
        return advance(root, run_id, answers, tool) if run_id else start(root, answers, tool)
    except Need as need:
        return need.data
    except h.HelperError as error:
        return {"need": "blocked", "message": str(error), "fix": []}
    except Exception as error:
        return {"need": "blocked", "message": f"Unexpected error: {type(error).__name__}: {error}", "fix": []}


def read_lines(prompt):
    print(prompt)
    lines = []
    while True:
        line = input()
        if not line.strip():
            return "\n".join(lines)
        lines.append(line)


def choose(prompt, options, default=None):
    keys = "/".join(f"[{option[0]}]{option[1:]}" for option in options)
    while True:
        answer = input(f"{prompt} {keys}: ").strip().lower()
        if not answer and default:
            return default
        for option in options:
            if answer in (option, option[0]):
                return option


def show(need):
    for note in need.get("notes", []):
        print(f"Note: {note}")
    kind = need["need"]
    if kind == "blocked":
        print(f"Blocked: {need['message']}")
        for line in need.get("fix", []):
            print(f"  {line}")
    elif kind in ("stopped", "done"):
        print(need.get("message", ""))
        if need.get("url"):
            print(need["url"])
    elif kind == "questions":
        print("\nClarification questions:\n" + need["questions"])
        print("\nProposed checklist focus areas:\n" + need["focus_text"])
        if need.get("assumptions"):
            print("\nAssumptions in the spec (answer a question to change one):\n" + need["assumptions"])
    elif kind == "approval":
        print(f"\n== {need['gate']}: {need['file']} ==\n{need['brief'] or '(no brief written; open the file)'}")
        if need.get("verify"):
            print("\nVerification commands (run in pwsh after every phase):\n  " + "\n  ".join(need["verify"]))
        if need.get("baseline") and not need["baseline"]["ok"]:
            print(f"\nWarning: {need['baseline']['failed_command']} already fails on the current code (log: {need['baseline']['log']}).")
        if need.get("constitution"):
            print(f"\nThe constitution was written for this run and is committed with the spec: {need['constitution']}")
        if need.get("also_committed"):
            print("\nAlso committed with the spec:\n  " + "\n  ".join(need["also_committed"]))
        if need.get("split"):
            print("\nThe spec proposes a split: approving continues with the first part; start the others afterwards.")
    elif kind == "failure":
        print(f"\nFailed at {need['step']}: {need['error']}")
        if need["failed_command"]:
            print(f"Failing command: {need['failed_command']}")
        if need["open_tasks"]:
            print("Open tasks:\n  " + "\n  ".join(need["open_tasks"]))
        if need["log_tail"]:
            print("\n".join(need["log_tail"][-20:]))
        if need.get("usage_limit"):
            print(f"Usage limit: {need['usage_limit']}")
        if (need.get("on_base") or {}).get("checked"):
            print(need["on_base"]["meaning"])
    elif kind == "finish":
        print("\n" + need["report"] + "\n\nCommits:\n  " + "\n  ".join(need["commits"]))
        if need.get("manual_tasks"):
            print("\nManual tasks left for you:\n  " + "\n  ".join(need["manual_tasks"]))
    elif kind == "status":
        if not need["runs"]:
            print("No unfinished runs.")
        for entry in need["runs"]:
            print(f"{entry['run_id']}  {entry['status']:<9}  {entry.get('waiting_for', ''):<28}  {entry['spec'][:60]}")


def ask(need):
    kind = need["need"]
    if kind == "question":
        if need.get("options"):
            return {need["key"]: choose(need["prompt"], need["options"])}
        return {need["key"]: read_lines(need["prompt"] + " (end with an empty line)")}
    if kind == "questions":
        answers = {"clarify_answers": ""}
        if not need["no_questions"]:
            answers["clarify_answers"] = read_lines("Your answers, e.g. '2: no rounding' (empty line = take every recommendation):")
        focus = input(f"Checklist focus areas [{', '.join(need['focus'])}] (Enter = accept, '-' = none, or type a list): ").strip()
        answers["checklist_focus"] = None if not focus else ("" if focus == "-" else focus)
        if answers["checklist_focus"] is None:
            del answers["checklist_focus"]
        return answers
    if kind == "approval":
        verdict = choose("Approve?", need["options"])
        if verdict == "feedback":
            return {"verdict": "feedback", "feedback": read_lines("Your feedback (end with an empty line):")}
        return {"verdict": verdict}
    if kind == "failure":
        action = choose("What now?", ["retry", "fix", "edit", "stop"])
        if action == "fix":
            return {"action": "fix", "instructions": read_lines("What should the fix agent change? (end with an empty line)")}
        if action == "edit":
            file = input("Which file (e.g. specs/001-x/plan.md)? ").strip()
            return {"action": "revise", "file": file, "feedback": read_lines("What should change? (end with an empty line)")}
        return {"action": action}
    if kind == "finish":
        if choose("Push the branch and open the pull request?", ["yes", "no"], default="no") == "no":
            return {"push": "no"}
        title = input(f"Title [{need['title']}]: ").strip()
        return {"push": "yes", "title": title or need["title"]}
    return {}


def interactive(root, run_id, answers, tool):
    need = step(root, run_id, answers, tool)
    while True:
        show(need)
        if need["need"] in TERMINAL_NEEDS or need["need"] == "status":
            return 0 if need["need"] != "blocked" else 1
        reply = ask(need)
        if need.get("run_id"):
            run_id, answers = need["run_id"], reply
        else:
            answers = {**answers, **reply}
        need = step(root, run_id, answers, tool)


def load_answers(path):
    if not path:
        return {}
    file = Path(path)
    try:
        data = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise blocked(f"Can't read the answers file {file}: {error}") from error
    file.unlink(missing_ok=True)
    if not isinstance(data, dict):
        raise blocked("The answers file must contain a JSON object.")
    return {key: answer_text(value) for key, value in data.items()}


def answer_text(value):
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="orchestrate", description="Take one feature request through Spec Kit, with approval gates.")
    parser.add_argument("--json", action="store_true", help="non-interactive: print what the run needs as JSON and exit")
    parser.add_argument("--answers", help="JSON file with answers; read and then deleted")
    parser.add_argument("--tool", choices=sorted(settings()["tools"]), help="AI tool that runs the steps")
    parser.add_argument("command", nargs="?", default="status", choices=["start", "next", "resume", "status"])
    parser.add_argument("value", nargs="?", help="the feature request for start, or the run id for next/resume")
    args = parser.parse_args(argv)
    if os.name == "nt" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    root = Path.cwd().resolve()
    run_id = None
    try:
        answers = load_answers(args.answers)
        if args.command == "start":
            if args.value:
                answers.setdefault("request", args.value)
        elif args.command in ("next", "resume"):
            run_id = args.value
            if not run_id:
                runs = h.list_runs(root)
                if len(runs) != 1:
                    raise blocked("Give a run id; see: orchestrate status")
                run_id = runs[0]["run_id"]
    except Need as stop:
        if args.json:
            print(json.dumps(stop.data))
        else:
            show(stop.data)
        return 0 if args.json else 1
    try:
        if args.command == "status":
            need = status_need(root)
            if args.json:
                print(json.dumps(need))
                return 0
            show(need)
            return 0
        if args.json:
            print(json.dumps(step(root, run_id, answers, args.tool)))
            return 0
        return interactive(root, run_id, answers, args.tool)
    except h.HelperError as error:
        need = {"need": "blocked", "message": str(error), "fix": []}
        if args.json:
            print(json.dumps(need))
            return 0
        show(need)
        return 1
    except EOFError:
        print("\nStopped: no more input.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped. A workflow that was running keeps going in the background; see: orchestrate status", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
